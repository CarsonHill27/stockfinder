"""Ticker chart endpoints: bars + indicators, history stats, and the user's own
events as chart layers. Read-only."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from .engine import charting

router = APIRouter()


async def _run(fn, ticker: str):
    tk = charting.clean_ticker(ticker)
    if not tk:
        return JSONResponse({"error": "That doesn't look like a ticker symbol."}, status_code=400)
    return await asyncio.to_thread(fn, tk)


@router.get("/api/chart/{ticker}")
async def api_chart(ticker: str):
    return await _run(charting.chart, ticker)


@router.get("/api/chart/{ticker}/stats")
async def api_chart_stats(ticker: str):
    return await _run(charting.stats, ticker)


@router.get("/api/chart/{ticker}/layers")
async def api_chart_layers(ticker: str):
    return await _run(charting.layers, ticker)
