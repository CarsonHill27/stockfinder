"""Decision-journal endpoints (/api/journal/...). Auto-included by server.py."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .engine import journal

router = APIRouter()


def _err(msg: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"error": msg}, status_code=code)


def _demo() -> bool:
    from stockfinder import server
    return bool(getattr(server, "DEMO_MODE", False))


def _qf():
    from .engine import quotes
    return quotes.quote_fn_for_app()


def _prep() -> None:
    """Seed the demo journal once (demo mode only); live mode purges demo rows."""
    journal.init_tables()
    if _demo():
        try:
            journal.seed_demo_if_empty(_qf())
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
    except journal.JournalError as e:
        return _err(str(e), 404 if "not found" in str(e) else 400)


@router.get("/api/journal/entries")
async def api_entries(status: str | None = None, ticker: str | None = None, account: str | None = None):
    def go():
        _prep()
        return {"entries": journal.list_entries(status or None, ticker or None, account or None),
                "due": journal.due_entries()}
    return await _run(go)


@router.get("/api/journal/entries/{eid}")
async def api_entry(eid: int):
    return await _run(lambda: {"entry": journal.get_entry(eid)})


@router.post("/api/journal/entries")
async def api_create(request: Request):
    b = await _body(request)
    return await _run(lambda: {"ok": True, "entry": journal.create_entry(b, _qf())})


async def _update(eid: int, request: Request):
    b = await _body(request)
    return await _run(lambda: {"ok": True, "entry": journal.update_entry(eid, b)})


@router.patch("/api/journal/entries/{eid}")
async def api_patch(eid: int, request: Request):
    return await _update(eid, request)


@router.post("/api/journal/entries/{eid}")
async def api_post_update(eid: int, request: Request):
    return await _update(eid, request)


@router.post("/api/journal/entries/{eid}/close")
async def api_close(eid: int, request: Request):
    b = await _body(request)
    return await _run(lambda: {"ok": True, "entry": journal.close_entry(eid, b.get("exit_price"), _qf())})


@router.post("/api/journal/entries/{eid}/review")
async def api_review(eid: int, request: Request):
    b = await _body(request)

    def go():
        e = journal.review_entry(eid, _qf(), journal.closes_fn_for_app(),
                                 lesson=b.get("lesson"), plan_followed=b.get("plan_followed"))
        return {"ok": True, "entry": e, "grades": e.get("outcome")}
    return await _run(go)


@router.delete("/api/journal/entries/{eid}")
async def api_delete(eid: int):
    return await _run(lambda: {"ok": journal.delete_entry(eid)})


@router.get("/api/journal/stats")
async def api_stats():
    def go():
        _prep()
        return journal.stats()
    return await _run(go)


@router.get("/api/journal/checklist")
async def api_checklist(ticker: str | None = None):
    def go():
        journal.init_tables()
        out: dict[str, Any] = {"items": journal.checklist_def()}
        if ticker:
            out["context"] = journal.plan_context(ticker, _qf())
        return out
    return await _run(go)


@router.post("/api/journal/bear/{ticker}")
async def api_bear(ticker: str):
    def go():
        fund = None
        if not _demo():
            def fund():
                from .sources import yahoo_plus
                return yahoo_plus.fundamentals(ticker.upper())
        return journal.bear_case(ticker, _qf(), fund)
    return await _run(go)
