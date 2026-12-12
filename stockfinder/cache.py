"""Stale-while-revalidate cache: answer instantly, refresh in the background.

Most slow screens in StockFinder are slow because they wait on the network
(Yahoo, Nasdaq, SEC, CoinGecko…) *while you're looking at a spinner*. This
cache flips that around:

  * **Fresh hit** (younger than `ttl`): returned immediately.
  * **Stale hit**: the old value is returned immediately AND a background
    thread fetches a new one, so the next visit is fresh. One refresh per key
    at a time, no matter how many requests arrive.
  * **Miss**: computed synchronously (the only time you wait).

Values can also be persisted to the SQLite `kv` table, so even the very first
screen after launching the app paints from the last session's data.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable

from . import db

_mem: dict[str, tuple[float, Any]] = {}
_lock = threading.Lock()
_inflight: set[str] = set()


def _refresh(key: str, fn: Callable[[], Any], persist: bool) -> Any:
    try:
        val = fn()
    except Exception:
        with _lock:
            _inflight.discard(key)
        raise
    with _lock:
        _mem[key] = (time.time(), val)
        _inflight.discard(key)
    if persist and val:
        try:
            db.kv_set("swr:" + key, {"t": time.time(), "v": val})
        except Exception:
            pass
    return val


def get(key: str, ttl: float, fn: Callable[[], Any], persist: bool = False) -> Any:
    now = time.time()
    with _lock:
        hit = _mem.get(key)
    if hit is None and persist:
        try:
            saved = db.kv_get("swr:" + key)
            if saved and "v" in saved:
                hit = (float(saved.get("t", 0)), saved["v"])
                with _lock:
                    _mem[key] = hit
        except Exception:
            hit = None
    if hit is None:
        with _lock:
            _inflight.add(key)
        return _refresh(key, fn, persist)
    ts, val = hit
    if now - ts > ttl:
        with _lock:
            start = key not in _inflight
            if start:
                _inflight.add(key)
        if start:
            threading.Thread(target=lambda: _safe(_refresh, key, fn, persist),
                             daemon=True, name=f"swr:{key}").start()
    return val


def warm(key: str, ttl: float, fn: Callable[[], Any], persist: bool = False) -> None:
    """Fetch now if missing or stale (used by the background pre-warmer)."""
    with _lock:
        hit = _mem.get(key)
    if hit is None or time.time() - hit[0] > ttl:
        _safe(_refresh, key, fn, persist)


def invalidate(*prefixes: str) -> None:
    """Mark entries stale (kept for instant answers, refreshed on next read)."""
    with _lock:
        for k in list(_mem):
            if not prefixes or any(k.startswith(p) for p in prefixes):
                _mem[k] = (0.0, _mem[k][1])


def _safe(f, *a):
    try:
        return f(*a)
    except Exception:
        return None
