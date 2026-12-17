"""Desk tools endpoints (/api/desk/*): ticker comparison and signal streaks.
Auto-included by server.py. Read-only — nothing here writes user data."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from .engine import desk

router = APIRouter()


@router.get("/api/desk/compare")
async def api_desk_compare(tickers: str = "", range: str = "3mo"):  # noqa: A002 - query name
    try:
        tks = desk.clean_tickers(tickers)
        rng = (range or "3mo").lower()
        if rng not in desk.RANGES:
            raise desk.DeskError(f"Unknown range “{range}”. Pick one of 1mo, 3mo, 6mo, 1y or 5y.")
    except desk.DeskError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return await asyncio.to_thread(desk.compare_cached, tks, rng)


@router.get("/api/desk/streaks")
async def api_desk_streaks():
    return await asyncio.to_thread(desk.streaks)


@router.get("/api/desk/streaks/{ticker}")
async def api_desk_streak(ticker: str):
    d = await asyncio.to_thread(desk.streaks)
    return {"as_of": d.get("as_of"), "streak": d["tickers"].get(ticker.upper().strip())}
