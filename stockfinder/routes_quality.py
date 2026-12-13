"""Quality layer API: Investor score per ticker and a leaderboard of the latest scan."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse

router = APIRouter()


def _demo() -> bool:
    from . import server
    return bool(server.DEMO_MODE)


def _rows() -> list[dict]:
    try:
        from . import server
        return list(server._latest_rows() or [])
    except Exception:
        return []


def _ticker_payload(tk: str) -> dict:
    from .config import CONFIG
    from .engine import quality
    row = next((r for r in _rows() if r.get("ticker") == tk), None)
    out = quality.get(tk, demo=_demo(), row=row)
    out["signal"] = ({k: row.get(k) for k in ("rating", "score", "is_degen", "rating_capped")}
                     if row else None)
    out["config"] = {k: CONFIG.get("quality", {}).get(k) for k in
                     ("enabled", "gate_buzz", "min_quality_for_buy", "min_market_cap", "min_dollar_volume")}
    out["demo"] = _demo()
    return out


@router.get("/api/quality/{ticker}")
async def api_quality_ticker(ticker: str):
    tk = (ticker or "").upper().strip().lstrip("$")
    if not tk or len(tk) > 12 or not all(c.isalnum() or c in ".-^=" for c in tk):
        return JSONResponse({"error": "bad ticker"}, 400)
    try:
        return await asyncio.to_thread(_ticker_payload, tk)
    except Exception as e:   # pragma: no cover - defensive
        return JSONResponse({"error": str(e)}, 400)


def _board() -> dict:
    from .config import CONFIG
    from .engine import quality
    demo = _demo()
    rows = _rows()
    out = []
    for r in rows:
        q = r.get("quality")
        if not isinstance(q, dict):    # older scan saved before the quality layer
            if demo:
                q = quality.compact(quality.get(r.get("ticker", ""), demo=True, row=r)["quality"])
            else:                      # live: cached fundamentals only — never hit the network here
                from .sources import quality_data
                f = {**quality._fallback(r), **(quality_data.cached(r.get("ticker", "")) or {})}
                q = quality.compact(quality.score(f))
        out.append({"ticker": r.get("ticker"), "name": r.get("name"), "rating": r.get("rating"),
                    "score": r.get("score"), "is_degen": bool(r.get("is_degen")),
                    "quality_score": q.get("score"), "grade": q.get("grade"),
                    "summary": q.get("summary"), "flags": q.get("flags") or [],
                    "pillars": q.get("pillars") or {}, "coverage": q.get("coverage"),
                    "rating_capped": r.get("rating_capped")})
    out.sort(key=lambda x: (x["quality_score"] is None, -(x["quality_score"] or 0), -(x["score"] or 0)))
    grades = {g: 0 for g in ("A", "B", "C", "D", "F")}
    for x in out:
        if x["grade"] in grades:
            grades[x["grade"]] += 1
    return {"rows": out, "count": len(out), "graded": sum(grades.values()), "grades": grades,
            "capped": [x for x in out if x["rating_capped"]],
            "config": {k: CONFIG.get("quality", {}).get(k) for k in
                       ("enabled", "gate_buzz", "min_quality_for_buy")},
            "demo": demo}


@router.get("/api/quality")
async def api_quality_board():
    try:
        return await asyncio.to_thread(_board)
    except Exception as e:   # pragma: no cover - defensive
        return JSONResponse({"error": str(e)}, 400)
