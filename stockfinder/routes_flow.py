"""Smart-money and earnings endpoints (/api/flow/*). Auto-included by server.py.

Read-only: the payoff tool is arithmetic on option prices and places nothing."""
from __future__ import annotations

import asyncio
import re
from datetime import date

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .engine import earnings_lab, flow, options_lab

router = APIRouter()
_TICKER = re.compile(r"[A-Z][A-Z0-9]{0,5}([.-][A-Z]{1,2})?")


def _err(msg: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"error": msg}, status_code=code)


def _ticker(raw: str) -> str | None:
    tk = raw.strip().upper().lstrip("$")
    return tk if _TICKER.fullmatch(tk) else None


def _day(raw: str | None) -> str | None:
    """A real ISO date, None when blank. Raises ValueError otherwise."""
    return date.fromisoformat(raw).isoformat() if raw else None


BAD_TICKER = "That doesn't look like a ticker."
BAD_DATE = "Dates should look like 2026-12-31."


@router.get("/api/flow/options/{ticker}")
async def api_options(ticker: str, expiry: str | None = None):
    tk = _ticker(ticker)
    if not tk:
        return _err(BAD_TICKER)
    try:
        exp = _day(expiry)
    except ValueError:
        return _err(BAD_DATE)
    return await asyncio.to_thread(options_lab.analyse, tk, exp)


@router.post("/api/flow/payoff")
async def api_payoff(request: Request):
    try:
        b = await request.json()
    except Exception:
        b = None
    if not isinstance(b, dict):
        return _err("Send the position as JSON.")
    try:
        return await asyncio.to_thread(options_lab.payoff, b.get("spot"), b.get("legs"), b.get("days"), b.get("iv"),
                                       b.get("hv"), b.get("rate"), b.get("q"), b.get("forward_days"), b.get("iv_shift"))
    except options_lab.LabError as e:
        return _err(str(e))


@router.get("/api/flow/insiders")
async def api_insiders():
    return await asyncio.to_thread(flow.insiders)


@router.get("/api/flow/insiders/{ticker}")
async def api_insider_company(ticker: str):
    tk = _ticker(ticker)
    return await asyncio.to_thread(flow.insider_company, tk) if tk else _err(BAD_TICKER)


@router.get("/api/flow/congress")
async def api_congress():
    return await asyncio.to_thread(flow.congress)


@router.get("/api/flow/confluence")
async def api_confluence():
    return await asyncio.to_thread(flow.confluence)


@router.get("/api/flow/earnings")
async def api_season():
    return await asyncio.to_thread(earnings_lab.season)


@router.get("/api/flow/earnings/{ticker}")
async def api_dossier(ticker: str, date: str | None = None, when: str = ""):
    tk = _ticker(ticker)
    if not tk:
        return _err(BAD_TICKER)
    try:
        day = _day(date)
    except ValueError:
        return _err(BAD_DATE)
    return await asyncio.to_thread(earnings_lab.dossier, tk, day, when if when in ("BMO", "AMC") else "")
