"""ApeWisdom — free Reddit + 4chan mention leaderboard (no key, no auth).

Why it's here: Reddit increasingly throttles/blocks anonymous JSON scraping. ApeWisdom
already counts mentions across dozens of subs every hour, and it ships the count
from 24h ago too — so we get a *velocity* signal even on the very first scan,
before StockFinder has any history of its own.

Endpoint: https://apewisdom.io/api/v1.0/filter/{filter}/page/{n}
filters: all-stocks, all-crypto, wallstreetbets, stocks, investing, 4chan, SPACs …
"""
from __future__ import annotations

from typing import Any

from .http import TTLCache, get_json

_URL = "https://apewisdom.io/api/v1.0/filter/{flt}/page/{page}"
_cache = TTLCache(900)


def parse(payload: Any) -> list[dict[str, Any]]:
    rows = []
    for r in (payload or {}).get("results", []) if isinstance(payload, dict) else []:
        tk = str(r.get("ticker") or "").upper().strip()
        if not tk:
            continue
        def _i(k):
            try:
                return int(r.get(k) or 0)
            except (TypeError, ValueError):
                return 0
        m, m24 = _i("mentions"), _i("mentions_24h_ago")
        rk, rk24 = _i("rank"), _i("rank_24h_ago")
        rows.append({
            "ticker": tk.replace(".X", ""),   # crypto comes as BTC.X
            "name": r.get("name") or "",
            "rank": rk, "rank_24h_ago": rk24 or None,
            "mentions": m, "mentions_24h_ago": m24,
            "upvotes": _i("upvotes"),
            "mention_change_pct": round((m / m24 - 1) * 100, 1) if m24 else None,
            "rank_change": (rk24 - rk) if rk24 else None,
        })
    return rows


def trending(flt: str = "all-stocks", pages: int = 2) -> list[dict[str, Any]]:
    key = f"{flt}:{pages}"
    hit = _cache.get(key)
    if hit is not None:
        return hit
    out: list[dict] = []
    for p in range(1, pages + 1):
        rows = parse(get_json(_URL.format(flt=flt, page=p), timeout=12))
        if not rows:
            break
        out.extend(rows)
    return _cache.put(key, out) if out else out
