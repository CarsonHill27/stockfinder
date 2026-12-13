"""Investing-mode endpoints (/api/invest/...). Auto-included by server.py.

Long-term, lot-based tracking only — nothing here places orders."""
from __future__ import annotations

import asyncio
from typing import Any, Callable

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .engine import investing as inv

router = APIRouter()


def _err(msg: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"error": msg}, status_code=code)


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except Exception:
        return {}
    return b if isinstance(b, dict) else {}


def _qf():
    if inv._demo_mode():
        from .seed import demo_invest
        demo_invest.seed_if_empty()
    return inv.quote_fn_for_app()


async def _run(fn: Callable[[], Any]):
    try:
        return await asyncio.to_thread(fn)
    except inv.InvestError as e:
        return _err(str(e))


@router.get("/api/invest/summary")
async def api_invest_summary():
    return await _run(lambda: inv.summary(_qf()))


@router.post("/api/invest/lot")
async def api_invest_lot(request: Request):
    b = await _body(request)
    res = await _run(lambda: inv.add_lot(b.get("account"), b.get("ticker"), b.get("shares"), b.get("price"),
                                         b.get("date"), b.get("note") or "", _qf()))
    if isinstance(res, JSONResponse):
        return res
    return {"ok": True, **res}


@router.delete("/api/invest/lot/{lot_id}")
async def api_invest_lot_delete(lot_id: int):
    res = await _run(lambda: inv.delete_lot(lot_id))
    return res if isinstance(res, JSONResponse) else {"ok": True}


def _sale_kw(b: dict) -> dict:
    return {"account": b.get("account"), "ticker": b.get("ticker"), "shares": b.get("shares"),
            "price": b.get("price"), "date_": b.get("date"), "method": b.get("method") or "fifo",
            "lots": b.get("lots")}


@router.post("/api/invest/sell/preview")
async def api_invest_sell_preview(request: Request):
    b = await _body(request)
    return await _run(lambda: inv.preview_sale(**_sale_kw(b), quote_fn=_qf()))


@router.post("/api/invest/sell")
async def api_invest_sell(request: Request):
    b = await _body(request)
    res = await _run(lambda: inv.sell(**_sale_kw(b), quote_fn=_qf()))
    if isinstance(res, JSONResponse):
        return res
    return {"ok": True, **res}


@router.get("/api/invest/settings")
async def api_invest_settings():
    return await _run(inv.settings)


@router.post("/api/invest/settings")
async def api_invest_settings_save(request: Request):
    b = await _body(request)
    res = await _run(lambda: inv.save_settings(b))
    if isinstance(res, JSONResponse):
        return res
    return {"ok": True, "settings": res}


@router.get("/api/invest/dca")
async def api_invest_dca(amount: str | None = None, frequency: str | None = None, start: str | None = None):
    return await _run(lambda: inv.dca_plan(_qf(), amount, frequency, start))


@router.get("/api/invest/rebalance")
async def api_invest_rebalance(cash: str | None = None):
    return await _run(lambda: inv.rebalance_plan(_qf(), cash))
