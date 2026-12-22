"""One place for daily price bars: [{t, o, h, l, c, v}], oldest first.

Everything that draws a chart, computes an indicator or measures risk reads
bars from here, so a ticker is fetched once and every page agrees on its
history. A scan already downloads a year of candles per ticker for its quote
(sources/market.py) and drops them in this cache, so most calls are free.

Prices are split-adjusted by Yahoo but not dividend-adjusted, so returns here
are price returns.
"""
from __future__ import annotations

import random
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Iterable

_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
_TTL = 20 * 60
_RANGES = {"1y": 260, "2y": 520, "5y": 1300}       # range -> about how many bars
_ORDER = tuple(_RANGES)
_cache: dict[tuple[str, str], tuple[float, list[dict]]] = {}
_demo_memo: dict[tuple[str, str], list[dict]] = {}
_lock = threading.Lock()


def _demo_mode() -> bool:
    try:
        from stockfinder import server
        return bool(server.DEMO_MODE)
    except Exception:
        return False


def clear() -> None:
    with _lock:
        _cache.clear()
        _demo_memo.clear()


def parse_chart(res: dict) -> list[dict]:
    """One `chart.result[0]` from Yahoo → bars. Rows with a missing price are skipped."""
    ts = res.get("timestamp") or []
    q = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    o, h, lo, c, v = (q.get(k) or [] for k in ("open", "high", "low", "close", "volume"))
    offset = (res.get("meta") or {}).get("gmtoffset") or 0
    out: list[dict] = []
    for i, t in enumerate(ts):
        try:
            vals = (o[i], h[i], lo[i], c[i])
        except IndexError:
            continue
        if any(x is None for x in vals):
            continue
        day = datetime.fromtimestamp(t + offset, timezone.utc).date().isoformat()
        bar = {"t": day, "o": float(vals[0]), "h": float(vals[1]), "l": float(vals[2]),
               "c": float(vals[3]), "v": float(v[i]) if i < len(v) and v[i] is not None else 0.0}
        if out and out[-1]["t"] == day:      # Yahoo repeats today's bar while the market is open
            out[-1] = bar
        else:
            out.append(bar)
    return out


def put(ticker: str, rng: str, bars: list[dict]) -> None:
    if bars:
        with _lock:
            _cache[(ticker.upper(), rng)] = (time.time(), bars)


def cached(ticker: str, rng: str) -> list[dict]:
    """Bars already downloaded for exactly this range, or []. Never fetches."""
    with _lock:
        hit = _cache.get((ticker.upper(), rng))
    return hit[1] if hit and time.time() - hit[0] < _TTL else []


def _fetch(ticker: str, rng: str) -> list[dict]:
    from ..sources import http
    data = http.get_json(_CHART_URL.format(sym=http.yahoo_symbol(ticker)), params={"range": rng, "interval": "1d"}, timeout=12)
    try:
        res = ((data or {}).get("chart") or {}).get("result") or []
        return parse_chart(res[0]) if res else []
    except Exception:
        return []


def get(ticker: str, rng: str = "1y", demo: bool | None = None) -> list[dict]:
    """Daily bars for about `rng` (1y / 2y / 5y). [] when nothing is available."""
    tk = str(ticker or "").upper().strip()
    if rng not in _RANGES:
        raise ValueError(f"range must be one of {', '.join(_RANGES)}")
    if not tk:
        return []
    if _demo_mode() if demo is None else demo:
        return demo_bars(tk, rng)
    now = time.time()
    with _lock:
        for r in _ORDER[_ORDER.index(rng):]:       # a longer cached range answers a shorter ask
            hit = _cache.get((tk, r))
            if hit and now - hit[0] < _TTL:
                return hit[1][-_RANGES[rng]:]
    bars = _fetch(tk, rng)
    put(tk, rng, bars)
    return bars[-_RANGES[rng]:]      # crypto trades 7 days a week, so a year is 365 bars; trim the same as a cache hit


def many(tickers: Iterable[str], rng: str = "1y", demo: bool | None = None,
         workers: int = 8) -> dict[str, list[dict]]:
    """Bars for several tickers in parallel; tickers without data are left out."""
    tks = list(dict.fromkeys(str(t).upper() for t in tickers if t))
    if not tks:
        return {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        got = pool.map(lambda t: get(t, rng, demo), tks)
        return {t: b for t, b in zip(tks, got) if b}


def closes(bars: list[dict]) -> list[float]:
    return [b["c"] for b in bars]


def demo_quote(ticker: str) -> dict[str, Any]:
    """A quote read off the demo candles, for names with no sample quote."""
    b = demo_bars(ticker)
    c = [x["c"] for x in b]

    def chg(n: int) -> float:
        return round((c[-1] / c[-1 - n] - 1) * 100, 2)
    vol = sum(x["v"] for x in b[-30:]) / 30
    return {"ticker": ticker.upper(), "price": c[-1], "day_change_pct": chg(1), "chg_5d": chg(5), "chg_1mo": chg(21),
            "chg_3mo": chg(63), "avg_vol_30d": vol, "last_vol": b[-1]["v"], "rel_volume": round(b[-1]["v"] / vol, 2)}


def demo_bars(ticker: str, rng: str = "1y") -> list[dict]:
    """Made-up but consistent candles for demo mode. The last few months follow
    the sample quote (so the chart agrees with "+14% this month" next to it);
    older history comes from desk.demo_closes, which gives related names
    believable correlations."""
    from ..seed.sample_data import SAMPLE_QUOTES
    from . import desk
    tk = ticker.upper()
    base = desk.demo_closes(tk)
    key = (tk, base[-1][0])
    if key not in _demo_memo:
        q: dict[str, Any] = SAMPLE_QUOTES.get(tk) or {}
        cl = [c for _, c in base]
        spark = [float(x) for x in (q.get("spark") or [])]
        if len(spark) >= 10:
            n = len(spark)
            k = spark[0] / cl[-n] if cl[-n] else 1.0
            cl = [c * k for c in cl[:-n]] + spark
            if q.get("price"):
                cl[-1] = float(q["price"])
                if q.get("day_change_pct") is not None:   # so the last candle shows the same day move as the quote
                    cl[-2] = cl[-1] / (1 + float(q["day_change_pct"]) / 100)
        r = random.Random(zlib.crc32(("ohlc" + tk).encode()))
        avg_v = float(q.get("avg_vol_30d") or 2e6 + r.random() * 2e7)
        rets = [abs(b / a - 1) for a, b in zip(cl, cl[1:]) if a]
        typ = max(0.004, sum(rets[-250:]) / max(1, len(rets[-250:])))
        out, prev = [], cl[0]
        for (day, _), c in zip(base, cl):
            o = prev * (1 + r.gauss(0, typ * 0.35))
            span = c * typ * r.uniform(0.3, 1.1)
            move = abs(c / prev - 1) if prev else 0
            out.append({"t": day, "o": round(o, 4), "h": round(max(o, c) + span * r.random(), 4),
                        "l": round(max(0.0001, min(o, c) - span * r.random()), 4), "c": round(c, 4),
                        "v": round(avg_v * r.uniform(0.6, 1.3) * (1 + min(3.0, move / typ * 0.35)))})
            prev = c
        if q.get("last_vol"):
            out[-1]["v"] = float(q["last_vol"])
        with _lock:
            _demo_memo[key] = out
    return _demo_memo[key][-_RANGES[rng]:]
