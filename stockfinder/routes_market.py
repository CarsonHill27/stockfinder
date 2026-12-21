"""Market lab endpoints (/api/market/*): regime, morning brief, rotation graph, map,
sector drill-down, compare and crypto. Auto-included by server.py."""
from __future__ import annotations

import asyncio
from typing import Any, Callable

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .engine import market_lab as lab
from .engine.desk import DeskError

router = APIRouter()


async def _run(fn: Callable[..., Any], *a: Any, **k: Any):
    try:
        return await asyncio.to_thread(fn, *a, **k)
    except (lab.LabError, DeskError) as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@router.get("/api/market/regime")
async def api_regime():
    def go():
        res = {k: v for k, v in lab.regime().items() if k != "daily"}
        return {**res, "scan_breadth": lab.scan_breadth(lab._rows())}
    return await _run(go)


@router.get("/api/market/rrg")
async def api_rrg():
    return await _run(lab.rrg)


@router.get("/api/market/map")
async def api_map(mode: str = "sectors"):
    return await _run(lab.market_map, mode)


@router.get("/api/market/sector/{etf}")
async def api_sector(etf: str):
    return await _run(lab.sector_detail, etf)


@router.get("/api/market/peers/{ticker}")
async def api_peers(ticker: str):
    return await _run(lab.peers, ticker)


@router.get("/api/market/brief")
async def api_brief():
    return await _run(lab.brief)


@router.post("/api/market/brief/visit")
async def api_brief_visit(request: Request):
    """Remembers when the brief was last seen; {"reset": true} marks it as read."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    return await _run(lab.visit, reset=bool(isinstance(body, dict) and body.get("reset") is True))


@router.get("/api/market/compare")
async def api_compare(tickers: str = "", range: str = "1y", win: str = "63"):  # noqa: A002 - query name
    if not win.isdigit():
        return JSONResponse({"error": "The window must be 21, 63 or 126 days."}, status_code=400)
    return await _run(lab.compare, tickers[:200], (range or "1y").lower(), int(win))


@router.get("/api/market/crypto")
async def api_crypto_lab():
    return await _run(lab.crypto_lab)
