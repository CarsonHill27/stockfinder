"""Ticker story endpoints (/api/story/...). Auto-included by server.py."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .engine import story

router = APIRouter()


@router.get("/api/story/{ticker}")
async def api_story(ticker: str) -> dict:
    try:
        return await asyncio.to_thread(story.build, ticker)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@router.post("/api/story/event")
async def api_story_event(request: Request) -> dict:
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        return JSONResponse({"error": "Send a JSON object with ticker and kind."}, status_code=400)
    tk = story.clean_ticker(body.get("ticker"))
    kind = str(body.get("kind") or "")
    if not tk or kind not in story.CLIENT_KINDS:
        return JSONResponse({"error": "Unknown ticker or event kind."}, status_code=400)
    await asyncio.to_thread(story.log_event, tk, kind, str(body.get("detail") or "")[:200])
    return {"ok": True}
