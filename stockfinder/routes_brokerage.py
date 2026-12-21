"""Linked brokerage accounts (/api/brokerage/...). Auto-included by server.py.

Read-only by design: these routes read accounts, positions and balances and
never expose an order or trade endpoint. Key values are only ever reported as
booleans ("set" / "not set").
"""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Request, UploadFile
from fastapi.responses import JSONResponse

from .engine import brokerage as bk

router = APIRouter()
MAX_CSV_BYTES = 5 * 1024 * 1024


def _err(msg: str, code: int = 400, hint: str = "") -> JSONResponse:
    return JSONResponse({"error": msg, **({"hint": hint} if hint else {})}, status_code=code)


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except Exception:
        return {}
    return b if isinstance(b, dict) else {}


def _ensure_demo() -> None:
    if bk._demo_mode():
        from .seed import demo_brokerage
        demo_brokerage.seed_if_empty()


def _summary() -> dict:
    _ensure_demo()
    return bk.summary()


@router.on_event("startup")
def _purge_on_start() -> None:
    try:
        bk.purge_demo_if_live()
        _ensure_demo()          # demo mode: seed the sample accounts up front so the dashboard has a book
    except Exception:
        pass


@router.get("/api/brokerage")
async def api_brokerage() -> dict:
    return await asyncio.to_thread(_summary)


@router.post("/api/brokerage/sync")
async def api_brokerage_sync(request: Request, wait: bool = False, provider: str | None = None):
    """Starts a background read of every configured provider (or one). The
    UI polls GET /api/brokerage while `syncing` is true. ?wait=1 blocks."""
    if bk._demo_mode():
        return {"ok": False, "started": False,
                "error": "Demo mode shows sample accounts. Syncing is off until the app runs live."}
    provs = [provider] if provider else None
    if provider and provider not in bk.API_PROVIDERS:
        return _err("Only SnapTrade and Alpaca can sync. For Fidelity CSV, import a fresh download.")
    if wait:
        res = await asyncio.to_thread(lambda: bk.sync_all(providers=provs, quote_fn=bk._app_quote_fn()))
        return res
    return bk.start_background_sync(provs, bk._app_quote_fn())


@router.post("/api/brokerage/import-csv")
async def api_brokerage_import(file: UploadFile):
    data = await file.read(MAX_CSV_BYTES + 1)
    if len(data) > MAX_CSV_BYTES:
        return _err("That file is over 5 MB, and a positions CSV is usually a few KB. Check you picked the right file.")
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover — latin-1 always decodes
        return _err("Couldn't read that file as text.")
    try:
        qf = None if bk._demo_mode() else bk._app_quote_fn()
        return await asyncio.to_thread(lambda: bk.import_csv(text, quote_fn=qf, demo=bk._demo_mode()))
    except bk.BrokerError as e:
        return _err(str(e))


@router.post("/api/brokerage/disconnect/{provider}")
async def api_brokerage_disconnect(provider: str):
    try:
        return await asyncio.to_thread(lambda: bk.disconnect(provider))
    except bk.BrokerError as e:
        return _err(str(e), 404)


@router.post("/api/brokerage/settings")
async def api_brokerage_settings(request: Request):
    b = await _body(request)
    try:
        res = await asyncio.to_thread(lambda: bk.save_settings(b))
    except bk.BrokerError as e:
        return _err(str(e))
    s = await asyncio.to_thread(bk.summary)
    return {**res, "providers": s["providers"], "settings": s["settings"]}


# The pre-v3 Portfolio button posts here; it now runs the Alpaca provider.
@router.post("/api/alpaca/sync")
async def api_alpaca_sync() -> dict[str, Any]:
    if bk._demo_mode():
        return {"ok": False, "error": "Demo mode: syncing is off until the app runs live."}
    res = await asyncio.to_thread(lambda: bk.sync_provider("alpaca", quote_fn=bk._app_quote_fn()))
    return res
