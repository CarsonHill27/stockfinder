"""/api/movers — overnight & gap movers (extended-hours moves + gap at the open).

Wire up in server.py:  `from .routes_movers import router as movers_router;
app.include_router(movers_router)`.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from . import cache
from .engine import gaps

router = APIRouter()


def _demo() -> bool:
    from . import server  # lazy: avoids a circular import
    return bool(server.DEMO_MODE)


@router.get("/api/movers")
async def api_movers() -> dict:
    demo = _demo()
    return await asyncio.to_thread(
        cache.get, gaps.cache_key(demo), gaps.CACHE_TTL, lambda: gaps.payload(demo))


def _one(ticker: str, demo: bool) -> dict | None:
    tk = ticker.upper().strip()
    # already in the list? (cheap, and consistent with what the table shows)
    try:
        listed = cache.get(gaps.cache_key(demo), gaps.CACHE_TTL, lambda: gaps.payload(demo))
        for r in listed.get("rows") or []:
            if r.get("ticker") == tk:
                return r
    except Exception:
        pass
    grp = dict(gaps.collect_universe()).get(tk, "signal")
    rows = gaps.compute_rows([(tk, grp)], demo)
    return rows[0] if rows else None


@router.get("/api/movers/{ticker}")
async def api_mover(ticker: str):
    demo = _demo()
    key = gaps.cache_key(demo) + ":" + ticker.upper()
    row = await asyncio.to_thread(cache.get, key, gaps.CACHE_TTL, lambda: _one(ticker, demo))
    if not row:
        return JSONResponse({"error": f"no extended-hours data for {ticker.upper()}"},
                            status_code=404)
    return row
