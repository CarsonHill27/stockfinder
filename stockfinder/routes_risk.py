"""Risk-management endpoints (/api/risk/*): settings, position size calculator,
exposure / concentration, pre-trade check and ATR. Auto-included by server.py.

Everything is advisory — nothing here places or blocks an order."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .engine import risk

router = APIRouter()


def _err(msg: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"error": msg}, status_code=code)


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except Exception:
        return {}
    return b if isinstance(b, dict) else {}


def _opt(v: Any, name: str) -> float | None:
    if v is None or v == "":
        return None
    f = risk._num(v)
    if f is None:
        raise risk.RiskError(f"{name} must be a number.")
    return f


@router.get("/api/risk/settings")
async def api_risk_settings():
    return {"settings": risk.settings(),
            "ranges": {k: {"min": lo, "max": hi} for k, (lo, hi) in risk.SETTING_RANGES.items()}}


@router.post("/api/risk/settings")
async def api_risk_settings_save(request: Request):
    from . import config
    b = await _body(request)
    try:
        clean = risk.clean_settings(b)
    except risk.RiskError as e:
        return _err(str(e))
    if clean:
        await asyncio.to_thread(config.save_user_config, {"risk": clean})
    return {"ok": True, "settings": risk.settings()}


def _sizing(b: dict) -> dict:
    cfg = risk.settings()
    tk = risk._clean_ticker(b["ticker"]) if b.get("ticker") else None
    entry = _opt(b.get("entry"), "Entry price")
    stop = _opt(b.get("stop"), "Stop price")
    account = _opt(b.get("account"), "Account size")
    risk_pct = _opt(b.get("risk_pct"), "Risk per trade %")
    max_pos = _opt(b.get("max_position_pct"), "Max position %")
    source = "paper" if b.get("source") == "paper" else "portfolio"

    if tk and entry is None:
        try:
            q = risk._default_quote_fn("portfolio")(tk) or {}
            entry = risk._num(q.get("price"))
        except Exception:
            entry = None
    atr_info = None
    if tk:
        atr_info = risk.atr_info(tk, entry)
        if entry is None:
            entry = atr_info.get("last_close")
        if stop is None:
            stop = atr_info.get("suggested_stop")
    if entry is None:
        raise risk.RiskError("Enter an entry price (or a ticker with a live quote).")
    if stop is None:
        raise risk.RiskError("Enter a stop price — there's not enough price history to suggest one.")

    basis, note = "input", None
    if account is None:
        if source == "paper":
            book = risk._positions("paper", None)
            account, basis, note = book["account"], "paper_equity", "Paper account equity."
        elif cfg["account_size"] > 0:
            account, basis = cfg["account_size"], "setting"
        else:
            book = risk._positions("portfolio", None)
            account = book["account"]
            basis = "portfolio_value"
            note = ("No account size set — using your holdings' market value. "
                    "Set your real account size in the risk settings.")
    if not account or account <= 0:
        raise risk.RiskError("Set your account size first (Portfolio → Exposure → settings).")

    out = risk.size(account, entry, stop,
                    risk_pct if risk_pct is not None else cfg["risk_per_trade_pct"],
                    max_pos if max_pos is not None else cfg["max_position_pct"],
                    atr=(atr_info or {}).get("atr"))
    out.update(ticker=tk, account_basis=basis, account_note=note, atr_info=atr_info, source=source)
    if tk and out.get("dollars") and b.get("check", True):
        try:
            out["check"] = risk.check_trade(tk, out["dollars"], source)
        except Exception as e:      # the check is a bonus — never fail sizing over it
            out["check"] = {"error": str(e)}
    return out


@router.post("/api/risk/size")
async def api_risk_size(request: Request):
    b = await _body(request)
    try:
        return await asyncio.to_thread(_sizing, b)
    except risk.RiskError as e:
        return _err(str(e))


@router.get("/api/risk/size")
async def api_risk_size_get(request: Request):
    """Same as POST /api/risk/size, as a GET so the UI can recalc on every
    keystroke without wiping the app's client-side cache (POSTs clear it)."""
    b: dict[str, Any] = dict(request.query_params)
    if "check" in b:
        b["check"] = b["check"].lower() not in ("0", "false", "no", "off")
    try:
        return await asyncio.to_thread(_sizing, b)
    except risk.RiskError as e:
        return _err(str(e))


@router.get("/api/risk/exposure")
async def api_risk_exposure(source: str = "portfolio"):
    if source not in ("portfolio", "paper"):
        return _err("source must be portfolio or paper.")
    return await asyncio.to_thread(risk.exposure, source)


@router.post("/api/risk/check")
async def api_risk_check(request: Request):
    b = await _body(request)
    try:
        dollars = _opt(b.get("dollars"), "Amount")
        if dollars is None:
            raise risk.RiskError("Enter a dollar amount above $0.")
        source = b.get("source") or "portfolio"
        if source not in ("portfolio", "paper"):
            raise risk.RiskError("source must be portfolio or paper.")
        return await asyncio.to_thread(risk.check_trade, b.get("ticker"), dollars, source)
    except risk.RiskError as e:
        return _err(str(e))


@router.get("/api/risk/check")
async def api_risk_check_get(ticker: str = "", dollars: str = "", source: str = "portfolio"):
    """GET twin of POST /api/risk/check (read-only; keeps the UI cache intact)."""
    try:
        amt = _opt(dollars, "Amount")
        if amt is None:
            raise risk.RiskError("Enter a dollar amount above $0.")
        if source not in ("portfolio", "paper"):
            raise risk.RiskError("source must be portfolio or paper.")
        return await asyncio.to_thread(risk.check_trade, ticker, amt, source)
    except risk.RiskError as e:
        return _err(str(e))


@router.get("/api/risk/atr/{ticker}")
async def api_risk_atr(ticker: str, entry: float | None = None):
    try:
        return await asyncio.to_thread(risk.atr_info, ticker, entry)
    except risk.RiskError as e:
        return _err(str(e))
