"""Crypto corner: CoinGecko trending + ApeWisdom crypto mentions. Free, no key."""
from __future__ import annotations

from typing import Any

from . import apewisdom
from .http import TTLCache, get_json

_TRENDING = "https://api.coingecko.com/api/v3/search/trending"
_MARKETS = "https://api.coingecko.com/api/v3/coins/markets"
_cache = TTLCache(600)


def parse_trending(payload: Any) -> list[dict[str, Any]]:
    out = []
    for c in (payload or {}).get("coins", []) if isinstance(payload, dict) else []:
        it = c.get("item") or {}
        data = it.get("data") or {}
        chg = (data.get("price_change_percentage_24h") or {}).get("usd")
        out.append({"id": it.get("id"), "symbol": (it.get("symbol") or "").upper(),
                    "name": it.get("name"), "rank": it.get("market_cap_rank"),
                    "price": data.get("price"), "change_24h": chg,
                    "thumb": it.get("thumb")})
    return out


def snapshot() -> dict[str, Any]:
    hit = _cache.get("snap")
    if hit is not None:
        return hit
    trending = parse_trending(get_json(_TRENDING))
    majors = get_json(_MARKETS, params={"vs_currency": "usd", "order": "market_cap_desc",
                                        "per_page": 20, "page": 1,
                                        "price_change_percentage": "24h,7d"}) or []
    top = [{"symbol": (m.get("symbol") or "").upper(), "name": m.get("name"),
            "price": m.get("current_price"), "change_24h": m.get("price_change_percentage_24h"),
            "change_7d": m.get("price_change_percentage_7d_in_currency"),
            "market_cap": m.get("market_cap"), "image": m.get("image"),
            "ath": m.get("ath"), "ath_change_pct": m.get("ath_change_percentage"),
            "ath_date": (m.get("ath_date") or "")[:10] or None}
           for m in majors if isinstance(m, dict)]
    buzz = apewisdom.trending("all-crypto", pages=1)[:25]
    res = {"trending": trending, "majors": top, "reddit_buzz": buzz}
    if trending or top or buzz:
        _cache.put("snap", res)
    return res
