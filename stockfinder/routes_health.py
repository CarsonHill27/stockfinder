"""Data health endpoints (/api/health/*). Auto-included by server.py."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from .engine import data_health

router = APIRouter()


def _err(msg: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"error": msg}, status_code=code)


@router.get("/api/health/sources")
async def health_sources(history: int = 12):
    try:
        n = max(3, min(int(history), 40))
        return await asyncio.to_thread(data_health.sources, n)
    except Exception as e:  # never 500 the dashboard chip
        return _err(f"Couldn't build data health: {e}")


@router.get("/api/health/scan/{scan_id}")
async def health_scan(scan_id: int):
    try:
        res = await asyncio.to_thread(data_health.scan, scan_id)
    except Exception as e:
        return _err(f"Couldn't build the scan breakdown: {e}")
    if res is None:
        return _err(f"Scan {scan_id} not found (or it used demo data).", 404)
    return res
