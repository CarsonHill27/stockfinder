"""Screener, score explanation, similar setups, buzz and degen depth (/api/screen/*).
Auto-included by server.py. The only thing written is your own saved screens."""
from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from . import db
from .engine import buzzlab, explain, screener, setups

router = APIRouter()
_TICKER = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,9}$")


def _err(msg: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"error": msg}, status_code=code)


def _state() -> tuple[list[dict], bool, str]:
    """(every scored row, made from demo data?, a stamp that changes with each scan)."""
    from . import server
    from .engine import jobs
    rows = server._latest_rows()
    latest = db.latest_scan("full")
    summ = (jobs.runner.result or {}).get("summary")
    if summ is None and latest:
        try:
            summ = json.loads(latest["scan"].get("summary") or "{}")
        except ValueError:
            summ = {}
    demo = bool(server.DEMO_MODE or (summ or {}).get("used_demo"))
    # the scan clock is part of the stamp because a scan may run without being stored
    stamp = f"{(latest or {}).get('scan', {}).get('id')}:{jobs.runner.state.get('finished')}"
    return rows, demo, stamp


def _find(rows: list[dict], tk: str) -> dict | None:
    return next((r for r in rows if r.get("ticker") == tk), None)


def _clean(ticker: str) -> str | None:
    tk = (ticker or "").upper().strip()
    return tk if _TICKER.match(tk) else None


_memo: dict[str, tuple[str, float, Any]] = {}
_locks: dict[str, threading.Lock] = {}


def _per_scan(name: str, stamp: str, fn, ok=lambda v: True) -> Any:
    """One cached result per name, rebuilt when a new scan lands or after 30
    minutes (one minute when `ok` says prices were missing from it). The lock stops two open panels from doing the same work twice."""
    stamp = f"{db.DB_PATH}|{stamp}"
    with _locks.setdefault(name, threading.Lock()):
        hit = _memo.get(name)
        if hit and hit[0] == stamp and time.time() - hit[1] < 1800:
            return hit[2]
        if len(_memo) > 300:
            _memo.clear()
        val = fn()
        _memo[name] = (stamp, time.time() - (0 if ok(val) else 1740), val)
        return val


# ------------------------------------------------------------- screener ----
@router.get("/api/screen/fields")
async def api_fields():
    def go():
        rows, _, _ = _state()
        return screener.catalogue(rows, screener.context())
    return {"fields": await asyncio.to_thread(go), "presets": screener.PRESETS, "max_len": screener.MAX_LEN}


@router.get("/api/screen/run")
async def api_run(q: str = ""):
    def go():
        rows, demo, _ = _state()
        prev, ran = None, None
        if not demo:
            _, prev, ran = screener.last_scans()
        out = screener.run(q, rows, prev=prev or None)
        return {**out, "demo": demo, "since": ran if prev else None}
    try:
        return await asyncio.to_thread(go)
    except screener.ScreenError as e:
        # 200: half-typed text is normal while someone is typing, not a failed request
        return {"ok": False, "error": e.as_dict()}


@router.get("/api/screen/saved")
async def api_saved():
    def go():
        rows, _, _ = _state()
        ctx = screener.context()
        return {"saved": screener.counts(screener.saved(), rows, ctx), "presets": screener.counts(screener.PRESETS, rows, ctx)}
    return await asyncio.to_thread(go)


@router.post("/api/screen/saved")
async def api_save(request: Request):
    try:
        b = await request.json()
    except Exception:
        b = None
    if not isinstance(b, dict):
        return _err("Send a name and a screen.")
    try:
        return {"ok": True, "screen": await asyncio.to_thread(screener.save, b.get("name"), b.get("q"), b.get("id"))}
    except screener.ScreenError as e:
        return _err(e.msg)


@router.delete("/api/screen/saved/{sid}")
async def api_delete(sid: str):
    if not await asyncio.to_thread(screener.delete, sid):
        return _err("That screen no longer exists.", 404)
    return {"ok": True}


# ------------------------------------------------------- one ticker's score ---
@router.get("/api/screen/explain/{ticker}")
async def api_explain(ticker: str):
    tk = _clean(ticker)
    if not tk:
        return _err("That doesn't look like a ticker.")

    def go():
        rows, demo, _ = _state()
        row = _find(rows, tk)
        if not row:
            return {"ok": False, "ticker": tk, "reason": f"{tk} wasn't in the last scan, so it has no score to explain."}
        prev = setups.demo_previous(row, rows) if demo else explain.previous_row(row)
        d = explain.explain(row, prev, max((r.get("mentions") or 0 for r in rows), default=0) or None)
        if not d:
            return {"ok": False, "ticker": tk, "reason": "This row was stored without its component scores."}
        return {"ok": True, "demo": demo, **d}
    return await asyncio.to_thread(go)


@router.get("/api/screen/similar/{ticker}")
async def api_similar(ticker: str):
    tk = _clean(ticker)
    if not tk:
        return _err("That doesn't look like a ticker.")

    def go():
        rows, demo, stamp = _state()
        row = _find(rows, tk)
        if not row:
            return {"ok": False, "demo": demo, "reason": f"{tk} wasn't in the last scan, so there's no profile to compare."}
        return _per_scan(f"similar:{demo}:{tk}", stamp, lambda: setups.similar(row, rows, demo),
                         ok=lambda v: not v["ok"] or any(h["n"] for h in v["horizons"]))
    return await asyncio.to_thread(go)


# -------------------------------------------------------------- buzz, degen ---
@router.get("/api/screen/buzz")
async def api_buzz():
    def go():
        rows, demo, stamp = _state()
        return _per_scan(f"buzz:{demo}", stamp, lambda: buzzlab.buzz(rows, demo))
    return await asyncio.to_thread(go)


@router.get("/api/screen/degen")
async def api_degen():
    def go():
        rows, demo, stamp = _state()
        return _per_scan(f"degen:{demo}", stamp, lambda: buzzlab.degen_lab(rows, demo),
                         ok=lambda v: v["names"] or not v["items"])
    return await asyncio.to_thread(go)
