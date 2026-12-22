"""Alert rules, the alert inbox and the watchlist desk (/api/rules, /api/alerts/*, /api/watchdesk)."""
from __future__ import annotations

import asyncio
from typing import Any, Callable

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .engine import rules, watchdesk

router = APIRouter()


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except Exception:
        return {}
    return b if isinstance(b, dict) else {}


async def _run(fn: Callable, *a: Any):
    try:
        return await asyncio.to_thread(fn, *a)
    except rules.RuleError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    except OverflowError:               # an id too big for SQLite
        return JSONResponse({"error": "Not found."}, status_code=404)


# ------------------------------------------------------------------- rules --
@router.get("/api/rules")
async def api_rules():
    return await _run(rules.listing)


@router.get("/api/rules/meta")
async def api_rules_meta():
    return await _run(rules.meta)


@router.post("/api/rules")
async def api_rules_create(request: Request):
    b = await _body(request)
    return await _run(lambda: {"ok": True, "rule": rules.create(b)})


@router.post("/api/rules/describe")
async def api_rules_describe(request: Request):
    b = await _body(request)

    def go():
        r = rules.clean(b)
        return {"sentence": rules.sentence(r), "name": r["name"]}
    return await _run(go)


@router.post("/api/rules/test")
async def api_rules_test(request: Request):
    return await _run(rules.probe, await _body(request))


@router.post("/api/rules/backtest")
async def api_rules_backtest(request: Request):
    b = await _body(request)
    years = b.get("years", 1)
    return await _run(rules.backtest, b.get("rule"), years if isinstance(years, int) else 0)


@router.get("/api/rules/ticker/{ticker}")
async def api_rules_ticker(ticker: str):
    return await _run(lambda: rules.for_ticker(rules.clean_ticker(ticker)))


@router.post("/api/rules/{rid:int}")
async def api_rules_update(rid: int, request: Request):
    b = await _body(request)
    return await _run(lambda: {"ok": True, "rule": rules.update(rid, b)})


@router.post("/api/rules/{rid:int}/{do}")
async def api_rules_action(rid: int, do: str, request: Request):
    b = await _body(request)
    return await _run(lambda: {"ok": True, "rule": rules.action(rid, do, b.get("hours"))})


@router.delete("/api/rules/{rid:int}")
async def api_rules_delete(rid: int):
    return await _run(lambda: {"ok": True, "rule": rules.delete(rid)})


# ------------------------------------------------------------------- inbox --
@router.get("/api/alerts/inbox")
async def api_alerts_inbox(days: int = 30):
    return await _run(rules.inbox, max(1, min(days, 3650)))


@router.get("/api/alerts/quality")
async def api_alerts_quality():
    return await _run(rules.quality)


@router.post("/api/alerts/bulk")
async def api_alerts_bulk(request: Request):
    return await _run(rules.bulk, await _body(request))


# --------------------------------------------------------------- watchlist --
@router.get("/api/watchdesk")
async def api_watchdesk():
    return await _run(watchdesk.payload)


@router.get("/api/watchdesk/archive")
async def api_watchdesk_archive():
    return await _run(watchdesk.archive_view)


@router.post("/api/watchdesk/{do}")
async def api_watchdesk_do(do: str, request: Request):
    fn = {"update": watchdesk.update, "bulk": watchdesk.bulk_add, "group": watchdesk.save_group, "group_delete": watchdesk.delete_group,
          "member": watchdesk.set_member, "archive": watchdesk.archive, "restore": watchdesk.restore, "reason": watchdesk.set_reason}.get(do)
    if fn is None:
        return JSONResponse({"error": "Unknown action."}, status_code=404)
    return await _run(fn, await _body(request))
