"""Paper-trading endpoints (/api/paper*). Included by server.py via
``app.include_router(routes_paper.router)``."""
from __future__ import annotations

import asyncio
import math
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from . import db
from .engine import paper

router = APIRouter()

_RATINGS = ("Strong Buy", "Buy")
_BOOL_KEYS = ("enabled", "allow_degen", "exit_on_downgrade", "regular_hours_only")
# key -> (type, min, max)
_NUM_KEYS: dict[str, tuple[type, float, float]] = {
    "min_score": (float, 0, 100),
    "position_usd": (float, 1, 1e9),
    "max_positions": (int, 1, 100),
    "take_profit_pct": (float, 0, 1000),
    "stop_loss_pct": (float, 0, 100),
    "max_hold_days": (int, 0, 3650),
}


def _err(msg: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"error": msg}, status_code=code)


def _demo() -> bool:
    from stockfinder import server
    return bool(getattr(server, "DEMO_MODE", False))


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except Exception:
        return {}
    return b if isinstance(b, dict) else {}


def _opt_num(v: Any, name: str) -> float | None:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        raise paper.PaperError(f"{name} must be a number.")
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise paper.PaperError(f"{name} must be a number.")
    if not math.isfinite(f):
        raise paper.PaperError(f"{name} must be a number.")
    return f


def _as_bool(v: Any, key: str) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and v in (0, 1):
        return bool(v)
    if isinstance(v, str) and v.strip().lower() in ("true", "false", "1", "0", "yes", "no", "on", "off"):
        return v.strip().lower() in ("true", "1", "yes", "on")
    raise paper.PaperError(f"{key} must be true or false.")


def clean_auto(patch: dict) -> dict:
    """Validate + coerce a partial paper.auto dict. Unknown keys are ignored."""
    out: dict[str, Any] = {}
    for k in _BOOL_KEYS:
        if k in patch:
            out[k] = _as_bool(patch[k], k)
    for k, (typ, lo, hi) in _NUM_KEYS.items():
        if k not in patch:
            continue
        f = _opt_num(patch[k], k)
        if f is None:
            raise paper.PaperError(f"{k} is required to be a number.")
        if typ is int:
            if f != int(f):
                raise paper.PaperError(f"{k} must be a whole number.")
            f = int(f)
        if not lo <= f <= hi:
            raise paper.PaperError(f"{k} must be between {lo:g} and {hi:g}.")
        out[k] = f
    if "ratings" in patch:
        r = patch["ratings"]
        if isinstance(r, str):
            r = [r]
        if not isinstance(r, list) or not r or not all(isinstance(x, str) for x in r):
            raise paper.PaperError("ratings must be a non-empty list.")
        bad = [x for x in r if x not in _RATINGS]
        if bad:
            raise paper.PaperError(f"ratings can only include {', '.join(_RATINGS)}.")
        out["ratings"] = [x for x in _RATINGS if x in r]     # dedupe, stable order
    return out


@router.get("/api/paper")
async def api_paper():
    def go():
        qf = paper.quote_fn_for_app()
        if _demo():
            from .seed import demo_paper
            demo_paper.seed_if_empty(qf)
        return paper.state(qf)
    return await asyncio.to_thread(go)


@router.post("/api/paper/trade")
async def api_paper_trade(request: Request):
    b = await _body(request)
    try:
        dollars = _opt_num(b.get("dollars"), "dollars")
        shares = _opt_num(b.get("shares"), "shares")
        res = await asyncio.to_thread(
            paper.trade, b.get("ticker"), b.get("side"), paper.quote_fn_for_app(),
            dollars, shares, "manual", str(b.get("reason") or "")[:200])
    except paper.PaperError as e:
        return _err(str(e))
    out: dict[str, Any] = {"ok": True, "trade": res["trade"]}
    if res.get("note"):
        out["note"] = res["note"]
    return out


@router.post("/api/paper/reset")
async def api_paper_reset(request: Request):
    b = await _body(request)
    try:
        cash = _opt_num(b.get("starting_cash"), "starting_cash")
        await asyncio.to_thread(paper.reset, cash, paper.quote_fn_for_app())
    except paper.PaperError as e:
        return _err(str(e))
    return {"ok": True}


@router.post("/api/paper/auto")
async def api_paper_auto(request: Request):
    from . import config
    b = await _body(request)
    try:
        clean = clean_auto(b)
    except paper.PaperError as e:
        return _err(str(e))
    if clean:
        await asyncio.to_thread(config.save_user_config, {"paper": {"auto": clean}})
    return {"ok": True, "auto": dict(config.CONFIG.get("paper", {}).get("auto", {}))}


@router.post("/api/paper/run-auto")
async def api_paper_run_auto():
    def go():
        latest = db.latest_scan()
        if not latest or not latest.get("rows"):
            raise paper.PaperError("No scan results yet — run a scan first.")
        return paper.run_auto(latest, paper.quote_fn_for_app(), force=True)
    try:
        actions = await asyncio.to_thread(go)
    except paper.PaperError as e:
        return _err(str(e))
    return {"ok": True, "actions": actions}
