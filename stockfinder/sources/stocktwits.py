"""StockTwits ingestion — a social feed built entirely around tickers.

Worth having alongside Reddit for two reasons: every message is already tagged
with the symbols it refers to (no extraction guesswork), and many carry an
explicit Bullish/Bearish label from the author, which is a far cleaner sentiment
signal than inferring tone from prose.

No API key for the public endpoints. StockTwits rate-limits unauthenticated
callers, so everything here fails soft — a blocked or throttled request returns
nothing rather than breaking the scan.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import requests

_BASE = "https://api.stocktwits.com/api/2"
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")


def _get(path: str, params: dict | None = None) -> dict | None:
    try:
        r = requests.get(f"{_BASE}{path}", headers={"User-Agent": _UA},
                         params=params or {}, timeout=12)
        if r.status_code != 200:
            return None
        return r.json()
    except Exception:
        return None


def trending_symbols(limit: int = 30) -> list[str]:
    """Symbols StockTwits currently considers trending."""
    data = _get("/trending/symbols.json", {"limit": limit})
    if not data:
        return []
    return [s.get("symbol", "").upper()
            for s in data.get("symbols", []) if s.get("symbol")][:limit]


def _norm(msg: dict, symbol: str) -> dict[str, Any]:
    body = msg.get("body", "") or ""
    ent = msg.get("entities") or {}
    basic = ((ent.get("sentiment") or {}) or {}).get("basic")
    # Symbols the message is actually tagged with — no extraction needed.
    tagged = [s.get("symbol", "").upper()
              for s in (msg.get("symbols") or []) if s.get("symbol")]
    return {
        "kind": "stocktwit",
        "sub": "stocktwits",
        "title": "",
        "text": body,
        "score": int((msg.get("likes") or {}).get("total", 0) or 0),
        "num_comments": 0,
        "url": f"https://stocktwits.com/message/{msg.get('id')}" if msg.get("id") else "",
        "created": 0.0,
        "flair": basic or "",
        # StockTwits-specific extras used by the scanner
        "explicit_sentiment": basic,          # 'Bullish' | 'Bearish' | None
        "tagged_symbols": tagged or [symbol.upper()],
    }


def symbol_stream(symbol: str, limit: int = 30) -> list[dict[str, Any]]:
    data = _get(f"/streams/symbol/{symbol}.json", {"limit": min(30, limit)})
    if not data:
        return []
    return [_norm(m, symbol) for m in data.get("messages", [])]


def fetch(symbols: list[str] | None = None, include_trending: bool = True,
          per_symbol: int = 30, max_workers: int = 5) -> tuple[list[dict], list[str]]:
    """Return (messages, trending_symbols).

    Pulls the trending list, then the message stream for each symbol — trending
    plus anything the caller already cares about (e.g. your holdings).
    """
    trending = trending_symbols() if include_trending else []
    targets: list[str] = []
    for s in list(trending) + list(symbols or []):
        s = s.upper()
        if s and s not in targets:
            targets.append(s)
    if not targets:
        return [], trending

    messages: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        for res in pool.map(lambda s: symbol_stream(s, per_symbol), targets):
            if res:
                messages.extend(res)
    return messages, trending
