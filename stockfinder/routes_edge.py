"""Edge lab and trade lab endpoints (/api/edge/*). Everything here reads and
analyses; the only writes are your own tags and weekly notes. Auto-included by server.py."""
from __future__ import annotations

import asyncio
import math
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .engine import edge, journal, trade_lab

router = APIRouter()


def _err(msg: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"error": msg}, status_code=code)


async def _run(fn, *a) -> Any:
    try:
        return await asyncio.to_thread(fn, *a)
    except (trade_lab.LabError, journal.JournalError) as e:
        return _err(str(e), 404 if "not found" in str(e) else 400)
    except OverflowError:               # an id too big for SQLite
        return _err("Not found.", 404)


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except Exception:
        return {}
    return b if isinstance(b, dict) else {}


def _num(v: Any, name: str, lo: float, hi: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise trade_lab.LabError(f"{name} must be a number.") from None
    if not math.isfinite(f) or not lo <= f <= hi:
        raise trade_lab.LabError(f"{name} must be between {lo:g} and {hi:g}.")
    return f


def _prep() -> None:
    from .routes_journal import _prep as seed
    seed()


@router.get("/api/edge/study")
async def api_study():
    return await _run(edge.get_part, "study")


@router.get("/api/edge/exits")
async def api_exits():
    return await _run(edge.get_part, "exits")


@router.get("/api/edge/calls")
async def api_calls():
    return await _run(edge.get_part, "calls")


@router.get("/api/edge/exit")
async def api_exit(hold: str = "10", stop_kind: str = "none", stop: str = "0", target: str = "0"):
    def go():
        if stop_kind not in ("none", "pct", "atr", "trail"):
            raise trade_lab.LabError("stop_kind must be none, pct, atr or trail.")
        h = _num(hold, "Days held", 1, 20)
        amt = 0.0 if stop_kind == "none" else _num(stop, "Stop", 0.1, 20 if stop_kind == "atr" else 90)
        return edge.custom_exit(int(h), stop_kind, amt, _num(target or 0, "Target", 0, 500))
    return await _run(go)


@router.get("/api/edge/trades")
async def api_trades():
    def go():
        _prep()
        return trade_lab.summary(trade_lab.trades())
    return await _run(go)


@router.get("/api/edge/replay/{eid}")
async def api_replay(eid: int):
    return await _run(trade_lab.replay, eid)


@router.get("/api/edge/tags")
async def api_tags():
    return await _run(trade_lab.tags)


@router.post("/api/edge/tags")
async def api_tag_add(request: Request):
    b = await _body(request)
    return await _run(lambda: {"ok": True, "tag": trade_lab.add_tag(str(b.get("kind")), b.get("label")), "tags": trade_lab.tags()})


@router.delete("/api/edge/tags/{kind}/{tid}")
async def api_tag_remove(kind: str, tid: str):
    def go():
        trade_lab.remove_tag(kind, tid)
        return {"ok": True, "tags": trade_lab.tags()}
    return await _run(go)


@router.get("/api/edge/weeks")
async def api_weeks():
    def go():
        _prep()
        return {"weeks": trade_lab.weeks()}
    return await _run(go)


@router.get("/api/edge/week/{week}")
async def api_week(week: str):
    def go():
        from .engine import quotes
        _prep()
        return trade_lab.week_review(trade_lab.clean_week(week), None, quotes.quote_fn_for_app())
    return await _run(go)


@router.post("/api/edge/week/{week}")
async def api_week_save(week: str, request: Request):
    b = await _body(request)
    return await _run(lambda: {"ok": True, "review": trade_lab.save_week(trade_lab.clean_week(week), b)})


@router.get("/api/edge/odds")
async def api_odds(ticker: str = "", entry: str = "", target: str = "", stop: str = "", horizon: str = "30"):
    def go():
        from .engine import bars
        tk = ticker.strip().upper()
        if not journal._TICKER_RE.match(tk):
            raise trade_lab.LabError("Enter a valid ticker.")
        e, t, s = (_num(v, n, 1e-6, 1e7) for v, n in ((entry, "Entry"), (target, "Target"), (stop, "Stop")))
        h = int(_num(horizon or 30, "Horizon", 1, 730))
        hist = bars.get(tk, "5y")
        if not hist:
            return {"ticker": tk, "n": 0, "enough": False, "note": f"No price history for {tk} right now."}
        return {"ticker": tk, "demo": bars._demo_mode(), **trade_lab.odds(hist, e, t, s, h)}
    return await _run(go)
