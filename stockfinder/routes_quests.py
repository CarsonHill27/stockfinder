"""Quests endpoints (/api/quests). Auto-included by server.py.

GET  /api/quests        quest log + adventurer level (read-only, nothing recorded)
POST /api/quests/sync   merge client-only progress (guides read, flashcards known,
                        pages visited), record completions, return ``new`` ones once
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request

from .engine import quests

router = APIRouter()


def _qfn():
    try:
        from stockfinder import server
        return server._qfn()
    except Exception:
        return None


@router.get("/api/quests")
async def api_quests():
    return await asyncio.to_thread(quests.summary, _qfn(), None, False)


@router.post("/api/quests/sync")
async def api_sync(request: Request):
    try:
        b = await request.json()
    except Exception:
        b = {}
    client = b if isinstance(b, dict) else {}
    return await asyncio.to_thread(quests.summary, _qfn(), client, True)
