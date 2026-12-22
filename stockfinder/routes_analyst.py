""""Ask the desk" endpoints (/api/desk/...). Auto-included by server.py.

POST /api/desk/ask answers as JSON, or — with {"stream": true} — as Server-Sent
Events: ``meta`` (thread + sources) → many ``delta`` (text) → ``done`` (the saved
message) or ``error``.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .engine import analyst

router = APIRouter()


def _err(msg: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"error": msg}, status_code=code)


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except Exception:
        return {}
    return b if isinstance(b, dict) else {}


async def _run(fn, *a, **kw) -> Any:
    try:
        return await asyncio.to_thread(fn, *a, **kw)
    except analyst.AnalystError as e:
        return _err(str(e), 404 if "not found" in str(e) else 400)


@router.get("/api/desk/status")
async def api_status():
    return analyst.status()


@router.get("/api/desk/context")
async def api_context(q: str = ""):
    """What the desk would see for a question (no model call) — for the right rail."""
    def go():
        ctx = analyst.gather(q or "")
        return {"sources": ctx["sources"], "tickers": ctx["tickers"], "chars": ctx["chars"]}
    return await _run(go)


@router.get("/api/desk/threads")
async def api_threads():
    return await _run(lambda: {"threads": analyst.list_threads()})


@router.post("/api/desk/threads")
async def api_create(request: Request):
    b = await _body(request)
    return await _run(lambda: {"ok": True, "thread": analyst.create_thread(b.get("title"))})


@router.get("/api/desk/threads/{tid}")
async def api_thread(tid: int):
    return await _run(lambda: {"thread": analyst.get_thread(tid)})


async def _rename(tid: int, request: Request):
    b = await _body(request)
    return await _run(lambda: {"ok": True, "thread": analyst.rename_thread(tid, b.get("title"))})


@router.patch("/api/desk/threads/{tid}")
async def api_rename(tid: int, request: Request):
    return await _rename(tid, request)


@router.post("/api/desk/threads/{tid}/rename")
async def api_rename_post(tid: int, request: Request):
    return await _rename(tid, request)


@router.delete("/api/desk/threads/{tid}")
async def api_delete(tid: int):
    return await _run(lambda: {"ok": analyst.delete_thread(tid)})


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


@router.post("/api/desk/ask")
async def api_ask(request: Request):
    b = await _body(request)
    if not b.get("stream") or analyst.local_model() or not analyst.configured():
        # Local chat and demo answers use the JSON response path.
        res = await asyncio.to_thread(analyst.ask, b.get("question"), b.get("thread_id"))
        if not res.get("ok") and "thread_id" not in res:
            return _err(res.get("error") or "The desk couldn't answer.")
        return res
    try:
        prep = await asyncio.to_thread(analyst.prepare, b.get("question"), b.get("thread_id"))
    except analyst.AnalystError as e:
        return _err(str(e), 404 if "not found" in str(e) else 400)

    def gen():
        tid = prep["thread"]["id"]
        yield _sse("meta", {"thread_id": tid, "title": prep["thread"].get("title"),
                            "user": prep["user"], "sources": prep["context"]["sources"]})
        text = ""
        for ev in analyst.stream_claude(prep["messages"]):
            if "delta" in ev:
                text += ev["delta"]
                yield _sse("delta", {"text": ev["delta"]})
            elif "error" in ev:
                if text.strip():   # keep what arrived, flagged as cut off
                    msg = analyst.finish(prep, text + "\n\n_(answer cut off: " + ev["error"] + ")_",
                                         analyst.model_name())
                    yield _sse("done", {"thread_id": tid, "answer": msg})
                else:
                    analyst.drop_message(prep["user"]["id"])
                    yield _sse("error", {"thread_id": tid, "error": ev["error"]})
                return
        if not text.strip():
            analyst.drop_message(prep["user"]["id"])
            yield _sse("error", {"thread_id": tid, "error": "Anthropic returned an empty answer. Try again."})
            return
        msg = analyst.finish(prep, text, analyst.model_name())
        yield _sse("done", {"thread_id": tid, "answer": msg})

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
