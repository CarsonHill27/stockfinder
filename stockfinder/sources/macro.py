"""Market pulse: indexes, rates, volatility, sectors, crypto and the Fear & Greed index.

All free. Indexes/sectors reuse the Yahoo chart endpoint StockFinder already
uses for quotes, so this adds no new failure mode — just more symbols.
"""
from __future__ import annotations

from typing import Any

from . import market
from .http import TTLCache, get_json

INDEXES = [
    ("^GSPC", "S&P 500"), ("^IXIC", "Nasdaq"), ("^DJI", "Dow"), ("^RUT", "Russell 2000"),
    ("^VIX", "VIX"), ("^TNX", "10Y yield"), ("DX-Y.NYB", "Dollar"),
    ("CL=F", "Crude oil"), ("GC=F", "Gold"), ("BTC-USD", "Bitcoin"),
]
SECTORS = [
    ("XLK", "Tech"), ("XLC", "Comms"), ("XLY", "Discretionary"), ("XLF", "Financials"),
    ("XLV", "Health"), ("XLI", "Industrials"), ("XLE", "Energy"), ("XLB", "Materials"),
    ("XLU", "Utilities"), ("XLP", "Staples"), ("XLRE", "Real estate"),
    ("SMH", "Semis"), ("IWM", "Small caps"), ("ARKK", "Spec growth"), ("IBIT", "Bitcoin ETF"),
]
_FG_URL = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"
_cache = TTLCache(300)


def parse_fear_greed(payload: Any) -> dict[str, Any] | None:
    fg = (payload or {}).get("fear_and_greed") if isinstance(payload, dict) else None
    if not isinstance(fg, dict) or fg.get("score") is None:
        return None
    def r(k):
        v = fg.get(k)
        return round(float(v), 1) if isinstance(v, (int, float)) else None
    return {"score": r("score"), "rating": (fg.get("rating") or "").title(),
            "prev_close": r("previous_close"), "week_ago": r("previous_1_week"),
            "month_ago": r("previous_1_month"), "year_ago": r("previous_1_year")}


def fear_greed() -> dict[str, Any] | None:
    hit = _cache.get("fg")
    if hit is not None:
        return hit
    data = get_json(_FG_URL, headers={"Referer": "https://www.cnn.com/",
                                      "Origin": "https://www.cnn.com"})
    res = parse_fear_greed(data)
    if res:
        _cache.put("fg", res)
    return res


def _tiles(symbols: list[tuple[str, str]]) -> list[dict[str, Any]]:
    quotes = market.quotes([s for s, _ in symbols])
    out = []
    for sym, label in symbols:
        q = quotes.get(sym.upper()) or {}
        out.append({"symbol": sym, "label": label, "price": q.get("price"),
                    "day": q.get("day_change_pct"), "w1": q.get("chg_5d"),
                    "m1": q.get("chg_1mo"), "m3": q.get("chg_3mo"),
                    "spark": (q.get("spark") or [])[-30:]})
    return out


def regime(tiles: list[dict], fg: dict | None) -> dict[str, Any]:
    """One-line read of the tape so the dashboard can say "risk-on" or not."""
    by = {t["symbol"]: t for t in tiles}
    spx = by.get("^GSPC", {}).get("m1")
    vix = by.get("^VIX", {}).get("price")
    rut = by.get("^RUT", {}).get("m1")
    pts = 0
    notes = []
    if spx is not None:
        pts += 1 if spx > 0 else -1
        notes.append(f"S&P {spx:+.1f}% 1M")
    if vix is not None:
        pts += 1 if vix < 18 else -1 if vix > 25 else 0
        notes.append(f"VIX {vix:.1f}")
    if rut is not None and spx is not None:
        pts += 1 if rut > spx else 0   # small caps leading = speculative appetite
    if fg and fg.get("score") is not None:
        pts += 1 if fg["score"] >= 55 else -1 if fg["score"] <= 35 else 0
        notes.append(f"F&G {fg['score']:.0f}")
    label = "Risk-on" if pts >= 2 else "Risk-off" if pts <= -2 else "Mixed"
    return {"label": label, "points": pts, "notes": notes}


def pulse() -> dict[str, Any]:
    hit = _cache.get("pulse")
    if hit is not None:
        return hit
    idx = _tiles(INDEXES)
    sec = _tiles(SECTORS)
    fg = fear_greed()
    res = {"indexes": idx, "sectors": sec, "fear_greed": fg, "regime": regime(idx, fg)}
    return _cache.put("pulse", res)
