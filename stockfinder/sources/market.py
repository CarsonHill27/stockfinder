"""Market data. Prices, momentum, fundamentals, volume — no API key required.

Primary path is Yahoo's public JSON chart endpoint via `requests`, parsed with the
standard library. That is deliberate: the obvious choice, yfinance, drags in pandas
and numpy, which are large compiled packages with no wheel for brand-new Python
releases — on Python 3.14 pip falls back to building them from source and the
install dies unless you have Visual Studio C++ build tools installed. Talking to
the same endpoint yfinance uses keeps StockFinder pure-Python, so it installs on
any Python 3.10+ in seconds and packages into a far smaller executable.

If yfinance *is* installed it is used opportunistically to enrich quotes with
market cap and float, which the chart endpoint doesn't expose. Everything degrades
gracefully: no network, or a bad symbol, returns None rather than raising.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from ..config import CONFIG

# Quotes are cached with a TTL, not forever. A plain lru_cache froze prices for
# the lifetime of the server process, so portfolio values and day-change never
# updated and price-based alerts stopped reflecting reality.
_CACHE_TTL = 300.0  # seconds
_cache: dict[str, tuple[float, Any]] = {}
_cache_lock = threading.Lock()

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")
_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}"


def _cache_get(key: str):
    with _cache_lock:
        hit = _cache.get(key)
        if hit and (time.time() - hit[0]) < _CACHE_TTL:
            return hit[1]
    return None


def _cache_put(key: str, value: Any) -> None:
    with _cache_lock:
        _cache[key] = (time.time(), value)


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def quote(ticker: str, use_cache: bool = True) -> dict[str, Any] | None:
    """Latest price + basic stats for a single ticker (cached for 5 minutes)."""
    key = ticker.upper()
    if use_cache:
        cached = _cache_get(key)
        if cached is not None:
            return cached
    result = _fetch_quote(ticker)
    if result is not None:
        _cache_put(key, result)
    return result


def _pct_change(closes: list[float], n: int) -> float | None:
    if len(closes) > n:
        base = closes[-1 - n]
        return (closes[-1] / base - 1.0) * 100 if base else None
    return None


def _enrich_fundamentals(ticker: str) -> dict[str, Any]:
    """Market cap / float via yfinance — OFF by default.

    Opt in with `market.use_yfinance_fundamentals: true` in config.yaml (and
    `pip install yfinance`). It costs a second network round-trip per ticker and
    pulls in pandas/numpy, so it is not worth it by default: these two values only
    feed the degen risk scoring, which already handles them being unknown.
    """
    if not CONFIG["market"].get("use_yfinance_fundamentals"):
        return {"market_cap": None, "shares_float": None}
    try:
        import yfinance as yf  # noqa: PLC0415 - optional dependency
        info = yf.Ticker(ticker).fast_info or {}
        return {"market_cap": _get(info, "market_cap"),
                "shares_float": _get(info, "shares")}
    except Exception:
        return {"market_cap": None, "shares_float": None}


def _fetch_quote(ticker: str) -> dict[str, Any] | None:
    """Pull ~3 months of daily candles from Yahoo's public chart JSON."""
    try:
        import requests
        resp = requests.get(
            _CHART_URL.format(sym=ticker),
            params={"range": "3mo", "interval": "1d"},
            headers={"User-Agent": _UA}, timeout=15)
        if resp.status_code != 200:
            return None
        result = (resp.json().get("chart") or {}).get("result") or []
        if not result:
            return None
        res = result[0]
        meta = res.get("meta") or {}
        quotes = ((res.get("indicators") or {}).get("quote") or [{}])[0]

        closes = [c for c in (quotes.get("close") or []) if c is not None]
        volumes = [v for v in (quotes.get("volume") or []) if v is not None]
        if not closes:
            return None

        price = float(meta.get("regularMarketPrice") or closes[-1])
        prev = float(closes[-2]) if len(closes) > 1 else price
        if meta.get("chartPreviousClose"):
            prev = float(meta["chartPreviousClose"]) if len(closes) < 2 else prev

        recent_vol = volumes[-30:] if volumes else []
        avg_vol = sum(recent_vol) / len(recent_vol) if recent_vol else 0.0
        last_vol = float(volumes[-1]) if volumes else 0.0

        out = {
            "ticker": ticker.upper(),
            "price": round(price, 4),
            "day_change_pct": round((price / prev - 1.0) * 100, 2) if prev else 0.0,
            "chg_5d": _pct_change(closes, 5),
            "chg_1mo": _pct_change(closes, 21),
            "chg_3mo": _pct_change(closes, 63),
            "avg_vol_30d": avg_vol,
            "last_vol": last_vol,
            "rel_volume": round(last_vol / avg_vol, 2) if avg_vol else None,
            "year_high": meta.get("fiftyTwoWeekHigh"),
            "year_low": meta.get("fiftyTwoWeekLow"),
            # ~60 trading days of closes, for the drawer sparkline
            "spark": [round(float(c), 4) for c in closes[-60:]],
        }
        out.update(_enrich_fundamentals(ticker))
        return out
    except Exception:
        return None


def _get(info: Any, key: str):
    try:
        return info[key]
    except Exception:
        try:
            return getattr(info, key)
        except Exception:
            return None


def quotes(tickers: list[str], max_workers: int = 8) -> dict[str, dict]:
    """Fetch many quotes in parallel. Serial fetching made a scan of 40 tickers
    take minutes; this keeps it to a few seconds."""
    out: dict[str, dict] = {}
    if not tickers:
        return out
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        for t, q in zip(tickers, pool.map(quote, tickers)):
            if q:
                out[t.upper()] = q
    return out


def momentum_score(q: dict) -> float:
    """Blend recent returns into a -1..1 momentum figure."""
    if not q:
        return 0.0
    parts, weights = [], []
    for key, w in (("chg_5d", 0.5), ("chg_1mo", 0.3), ("chg_3mo", 0.2)):
        v = q.get(key)
        if v is not None:
            # squash: +/-20% maps to ~+/-1
            parts.append(max(-1.0, min(1.0, v / 20.0)))
            weights.append(w)
    if not parts:
        return 0.0
    return sum(p * w for p, w in zip(parts, weights)) / sum(weights)


def short_interest(ticker: str) -> float | None:
    """Short interest % of float via Finnhub if a key is configured, else None."""
    key = CONFIG["market"].get("finnhub_api_key")
    if not key:
        return None
    try:
        import requests
        url = ("https://finnhub.io/api/v1/stock/metric"
               f"?symbol={ticker}&metric=all&token={key}")
        data = requests.get(url, timeout=10).json()
        return data.get("metric", {}).get("shortInterestSharePercent")
    except Exception:
        return None
