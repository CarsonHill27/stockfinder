"""Idea pipeline, trade inbox and Today (/api/pipeline, /api/today). Auto-included by server.py.

GET  /api/pipeline                       the board: stages, cards (one per ticker), inbox
GET  /api/pipeline/stage/{ticker}        {"ticker", "stage"} (stage is null if never touched)
POST /api/pipeline/pin                   {ticker, on}
POST /api/pipeline/drop                  {ticker} — off the watchlist and off the board
POST /api/pipeline/log-buy               {ticker, shares, price, plan_id?} — records a buy you made by hand
POST /api/pipeline/inbox/{id}/link       {plan_id}
POST /api/pipeline/inbox/{id}/unplanned
POST /api/pipeline/inbox/{id}/review
POST /api/pipeline/inbox/{id}/dismiss
GET  /api/today                          prioritised "what needs you" list
"""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .engine import pipeline

router = APIRouter()


def _qf():
    try:
        from .engine import quotes
        return quotes.quote_fn_for_app()
    except Exception:
        return None


def _rows():
    try:
        from stockfinder import server
        return server._latest_rows()
    except Exception:
        return None


def _earnings():
    try:
        from stockfinder import server
        return server._earnings_cal(False, 7)
    except Exception:
        return None


def _prep_journal() -> None:
    try:
        from .routes_journal import _prep
        _prep()
    except Exception:
        pass


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except Exception:
        return {}
    return b if isinstance(b, dict) else {}


async def _run(fn, *a, **kw) -> Any:
    try:
        return await asyncio.to_thread(fn, *a, **kw)
    except pipeline.PipelineError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    except ValueError as e:          # journal errors are user-facing too
        return JSONResponse({"error": str(e)}, status_code=400)


@router.get("/api/pipeline")
async def api_pipeline():
    def go():
        _prep_journal()
        return pipeline.board(_qf(), _rows())
    return await _run(go)


@router.get("/api/pipeline/stage/{ticker}")
async def api_stage(ticker: str):
    return await _run(lambda: {"ticker": ticker.upper(), "stage": pipeline.stage_of(ticker, _qf())})


@router.post("/api/pipeline/pin")
async def api_pin(request: Request):
    b = await _body(request)
    return await _run(lambda: {"ok": True, "pins": pipeline.pin(str(b.get("ticker") or ""), bool(b.get("on", True)))})


@router.post("/api/pipeline/drop")
async def api_drop(request: Request):
    b = await _body(request)
    return await _run(pipeline.drop, str(b.get("ticker") or ""))


@router.post("/api/pipeline/log-buy")
async def api_log_buy(request: Request):
    b = await _body(request)
    return await _run(pipeline.log_buy, b.get("ticker"), b.get("shares"), b.get("price"), b.get("plan_id"))


@router.post("/api/pipeline/inbox/{eid}/link")
async def api_link(eid: int, request: Request):
    b = await _body(request)
    return await _run(pipeline.link_plan, eid, b.get("plan_id") or 0)


@router.post("/api/pipeline/inbox/{eid}/unplanned")
async def api_unplanned(eid: int):
    return await _run(lambda: pipeline.log_unplanned(eid, _qf()))


@router.post("/api/pipeline/inbox/{eid}/review")
async def api_review(eid: int):
    return await _run(lambda: pipeline.review_sale(eid, _qf()))


@router.post("/api/pipeline/inbox/{eid}/dismiss")
async def api_dismiss(eid: int):
    return await _run(pipeline.dismiss, eid)


@router.get("/api/today")
async def api_today():
    def go():
        _prep_journal()
        return pipeline.today(_qf(), _earnings(), _rows())
    return await _run(go)
