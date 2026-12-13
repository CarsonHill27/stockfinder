"""Strategy report card endpoints (/api/report/*). Auto-included by server.py."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from .engine import report_card

router = APIRouter()


def _err(msg: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"error": msg}, status_code=code)


@router.get("/api/report/card")
async def api_report_card():
    try:
        return await asyncio.to_thread(report_card.get_report)
    except Exception as e:      # the UI shows .error
        return _err(f"Couldn't build the report card: {e}", 500)


@router.post("/api/report/refresh")
async def api_report_refresh():
    try:
        return await asyncio.to_thread(report_card.get_report, True)
    except Exception as e:
        return _err(f"Couldn't rebuild the report card: {e}", 500)
