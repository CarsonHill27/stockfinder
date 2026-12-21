"""Portfolio analytics (/api/book/*): performance, risk, stress tests, what-if
trades, sell rules and long-term planning. Read-only toward brokers; the one
write saves your own alert rules."""
from __future__ import annotations

import asyncio
import re
from typing import Any, Callable

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .engine import book, book_plan, risk
from .engine.investing import InvestError

router = APIRouter(prefix="/api/book")


async def _run(fn: Callable[[], Any]) -> Any:
    try:
        return await asyncio.to_thread(fn)
    except (book.BookError, risk.RiskError, InvestError) as e:
        return JSONResponse({"error": str(e)}, status_code=400)


def _f(v: Any, name: str, default: float | None = None, lo: float = -1e12, hi: float = 1e12) -> float | None:
    if v is None or v == "":
        return default
    f = risk._num(v)
    if f is None:
        raise book.BookError(f"{name} should be a number.")
    if not lo <= f <= hi:
        raise book.BookError(f"{name} should be between {lo:g} and {hi:g}.")
    return f


@router.get("/holdings")
async def api_holdings():
    return await _run(book.holdings)


@router.get("/exposure")
async def api_exposure():
    return await _run(book.exposure)


@router.get("/performance")
async def api_performance(range: str = "1y"):
    return await _run(lambda: book.performance(range))


@router.get("/risk")
async def api_risk(look: str = "252"):
    return await _run(lambda: book.risk_report(int(_f(look, "Lookback", 252))))


@router.get("/stress")
async def api_stress():
    return await _run(book.stress)


@router.get("/shock")
async def api_shock(spy: str = "", sector: str = "", sector_pct: str = "", ticker: str = "", ticker_pct: str = ""):
    return await _run(lambda: book.shock(
        _f(spy, "Market move", 0, -100, 100), sector or None, _f(sector_pct, "Sector move", 0, -100, 100),
        risk._clean_ticker(ticker) if ticker else None, _f(ticker_pct, "Holding move", 0, -100, 100)))


@router.get("/whatif")
async def api_whatif(action: str = "add", ticker: str = "", dollars: str = "", shares: str = "", other: str = ""):
    return await _run(lambda: book.whatif(action, ticker, _f(dollars, "Amount"), _f(shares, "Shares"), other or None))


@router.get("/diversifiers")
async def api_diversifiers(weight: str = "5"):
    return await _run(lambda: book.diversifiers(_f(weight, "Weight", 5, 1, 25)))


@router.get("/rules/preview")
async def api_rules_preview(method: str = "atr", amount: str = "2", scope: str = "unprotected", ids: str = "",
                            target_r: str = ""):
    return await _run(lambda: book.preview_rules(
        method, _f(amount, "Distance", 2), scope,
        [int(x) for x in re.findall(r"-?\d{1,12}", ids)][:500], _f(target_r, "Target")))


@router.post("/rules/apply")
async def api_rules_apply(request: Request):
    try:
        b = await request.json()
    except Exception:
        b = {}
    changes = b.get("changes") if isinstance(b, dict) else None
    res = await _run(lambda: book.apply_rules(changes))
    return res if isinstance(res, JSONResponse) else {"ok": True, "saved": res}


@router.get("/projection")
async def api_projection(request: Request):
    q = request.query_params
    return await _run(lambda: book_plan.projection(
        {k: _f(q.get(k), k.replace("_pct", "").capitalize()) for k in book_plan.LIMITS}, q.get("method") or "lognormal",
        q.get("real") in ("1", "true")))


@router.get("/fees")
async def api_fees(start: str = "", monthly: str = "", years: str = "", growth: str = "", fee_a: str = "", fee_b: str = ""):
    return await _run(lambda: book_plan.fee_drag(
        _f(start, "Balance", 0), _f(monthly, "Monthly", 0), int(_f(years, "Years", 25)), _f(growth, "Return", 7),
        _f(fee_a, "Fee A", 0.05), _f(fee_b, "Fee B", 0.75)))


@router.get("/harvest")
async def api_harvest(short: str = "", long: str = ""):
    return await _run(lambda: book_plan.harvest(_f(short, "Short-term rate", 24), _f(long, "Long-term rate", 15)))
