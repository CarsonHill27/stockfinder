"""Desk tools: ticker comparison math and signal streaks.

Compare
-------
Normalised performance ("% from start") for 2-5 tickers over 1M-5Y, with the
numbers you'd want side by side: 1D / 1M / YTD change, annualised volatility
(standard deviation of period returns x sqrt(periods per year)), maximum
drawdown (worst peak-to-trough fall inside the window) and the correlation of
returns between every pair.

Prices come from Yahoo's public chart endpoint, the same host sources/market.py
and engine/risk.py use. One daily 1-year series per ticker feeds every range up
to 1Y (sliced locally) and all the 1D/1M/YTD metrics; 5Y uses weekly bars. Demo
mode builds deterministic synthetic series instead (flagged `demo: true`).

Streaks
-------
From stored scan history: how many scan days in a row each ticker has been
rated Buy or Strong Buy (and on the list at all), when it was first seen, and
its best rating. A "scan day" is a calendar day (local time) with at least one
scan; a ticker's status that day is its best rating across that day's scans.
Days with no scan at all (weekends, app closed) don't break a streak, unless
the gap between scan days is longer than `max_gap_days` — then the streak is
stale and restarts.
"""
from __future__ import annotations

import math
import random
import re
import threading
import time
import zlib
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable

from .. import db

RANGES = {"1mo": 31, "3mo": 92, "6mo": 183, "1y": 366, "5y": 1830}
RANK = {"Strong Buy": 5, "Buy": 4, "Watch": 3, "Neutral": 2, "Avoid": 1}
BUY_RANK = RANK["Buy"]
MAX_TICKERS = 5
_TK_RE = re.compile(r"^[A-Z0-9.\-^=]{1,12}$")
_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}"


class DeskError(ValueError):
    """Bad user input; the message is shown as-is."""


def _demo() -> bool:
    try:
        from stockfinder import server
        return bool(getattr(server, "DEMO_MODE", False))
    except Exception:
        return False


# ================================================================ math ======
def returns(closes: list[float]) -> list[float]:
    """Simple period returns (fractions). Skips non-positive bases."""
    out = []
    for a, b in zip(closes, closes[1:]):
        if a and a > 0 and b is not None:
            out.append(b / a - 1.0)
    return out


def _stdev(xs: list[float]) -> float | None:
    n = len(xs)
    if n < 2:
        return None
    m = sum(xs) / n
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))


def volatility(closes: list[float], periods_per_year: int = 252) -> float | None:
    """Annualised volatility in percent: sample stdev of returns x sqrt(periods/yr)."""
    sd = _stdev(returns(closes))
    return None if sd is None else round(sd * math.sqrt(periods_per_year) * 100, 2)


def max_drawdown(closes: list[float]) -> dict[str, Any] | None:
    """Worst peak-to-trough fall, in percent (<= 0), with the peak/trough indexes."""
    if not closes or len(closes) < 2:
        return None
    peak_i, best = 0, (0.0, 0, 0)
    for i, c in enumerate(closes):
        if c > closes[peak_i]:
            peak_i = i
        dd = c / closes[peak_i] - 1.0 if closes[peak_i] else 0.0
        if dd < best[0]:
            best = (dd, peak_i, i)
    return {"pct": round(best[0] * 100, 2), "peak": best[1], "trough": best[2]}


def correlation(a: list[float], b: list[float]) -> float | None:
    """Pearson correlation of two equal-length sequences; None if undefined."""
    n = min(len(a), len(b))
    if n < 3:
        return None
    a, b = a[:n], b[:n]
    ma, mb = sum(a) / n, sum(b) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if va <= 0 or vb <= 0:
        return None
    return round(max(-1.0, min(1.0, cov / math.sqrt(va * vb))), 3)


def change_since(dates: list[str], closes: list[float], since: str) -> float | None:
    """% change from the last close on or before `since` (ISO date) to the last close."""
    base = None
    for d, c in zip(dates, closes):
        if d <= since:
            base = c
        else:
            break
    if base is None or not base:
        return None
    return round((closes[-1] / base - 1.0) * 100, 2)


def align(series: dict[str, list[tuple[str, float]]]) -> tuple[list[str], dict[str, list[float | None]]]:
    """Union of dates (sorted) with each ticker's closes on that grid (None where missing)."""
    dates = sorted({d for pts in series.values() for d, _ in pts})
    out = {}
    for tk, pts in series.items():
        m = dict(pts)
        out[tk] = [m.get(d) for d in dates]
    return dates, out


def common_returns(a: list[float | None], b: list[float | None]) -> tuple[list[float], list[float]]:
    """Returns of two aligned close arrays using only dates where both have a price."""
    pa = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    ra, rb = [], []
    for (x0, y0), (x1, y1) in zip(pa, pa[1:]):
        if x0 > 0 and y0 > 0:
            ra.append(x1 / x0 - 1.0)
            rb.append(y1 / y0 - 1.0)
    return ra, rb


# ========================================================== price data ======
def _fetch_closes(ticker: str, rng: str, interval: str) -> list[tuple[str, float]]:
    """[(iso_date, close)] oldest first from Yahoo's chart endpoint; [] on any failure."""
    from ..sources import http
    data = http.get_json(_CHART_URL.format(sym=http.yahoo_symbol(ticker)), params={"range": rng, "interval": interval},
                         timeout=12)
    try:
        res = ((data or {}).get("chart") or {}).get("result") or []
        if not res:
            return []
        ts = res[0].get("timestamp") or []
        closes = (((res[0].get("indicators") or {}).get("quote") or [{}])[0].get("close")) or []
        out: dict[str, float] = {}
        for t, c in zip(ts, closes):
            if c is None:
                continue
            out[datetime.fromtimestamp(t, timezone.utc).date().isoformat()] = float(c)
        return sorted(out.items())
    except Exception:
        return []


# profile -> (daily vol, annual drift, market beta)
_DEMO_PROFILE = {
    "SPY": (0.0095, 0.12, 1.0), "VOO": (0.0095, 0.12, 1.0), "VTI": (0.0098, 0.115, 1.0),
    "QQQ": (0.0130, 0.17, 1.2), "DIA": (0.0090, 0.09, 0.9), "IWM": (0.0150, 0.07, 1.15),
    "KO": (0.0085, 0.06, 0.55), "PEP": (0.0090, 0.04, 0.55), "JNJ": (0.0090, 0.05, 0.5),
    "AAPL": (0.0160, 0.18, 1.1), "MSFT": (0.0150, 0.20, 1.05), "GOOGL": (0.0170, 0.21, 1.1),
    "AMZN": (0.0190, 0.19, 1.2), "META": (0.0220, 0.28, 1.25), "NVDA": (0.0280, 0.40, 1.6),
    "AMD": (0.0300, 0.30, 1.55), "TSLA": (0.0350, 0.25, 1.7), "PLTR": (0.0350, 0.60, 1.6),
    "SOFI": (0.0330, 0.30, 1.5), "GME": (0.0550, 0.05, 1.3), "AMC": (0.0600, -0.35, 1.3),
    # indexes, sector funds and themes
    "^GSPC": (0.0095, 0.12, 1.0), "^IXIC": (0.0130, 0.17, 1.2), "^DJI": (0.0090, 0.09, 0.9), "^RUT": (0.0150, 0.07, 1.15),
    "XLK": (0.0125, 0.20, 1.2), "XLC": (0.0115, 0.16, 1.0), "XLY": (0.0125, 0.12, 1.15), "XLF": (0.0105, 0.12, 1.0),
    "XLV": (0.0085, 0.06, 0.65), "XLI": (0.0100, 0.11, 0.95), "XLE": (0.0145, 0.08, 0.7), "XLB": (0.0105, 0.06, 0.9),
    "XLU": (0.0095, 0.07, 0.45), "XLP": (0.0075, 0.05, 0.45), "XLRE": (0.0110, 0.03, 0.8), "SMH": (0.0190, 0.30, 1.5),
    "ARKK": (0.0230, 0.02, 1.7),
    # credit, rates, dollar, commodities: small moves, little or negative market beta
    "HYG": (0.0035, 0.01, 0.35), "LQD": (0.0045, 0.0, 0.1), "IEF": (0.0042, -0.01, -0.1), "TLT": (0.0095, -0.03, -0.2),
    "^TNX": (0.0120, 0.01, 0.1), "DX-Y.NYB": (0.0040, 0.0, -0.12), "CL=F": (0.0200, 0.03, 0.4), "GC=F": (0.0090, 0.12, 0.05),
    # crypto and the stocks that follow it
    "BTC-USD": (0.0280, 0.45, 1.1), "ETH-USD": (0.0360, 0.35, 1.3), "SOL-USD": (0.0450, 0.40, 1.4), "IBIT": (0.0280, 0.45, 1.1),
    "COIN": (0.0450, 0.30, 1.8), "MSTR": (0.0520, 0.55, 1.8), "MARA": (0.0580, 0.10, 1.9), "RIOT": (0.0570, 0.08, 1.9),
}
# made-up but plausible last prices for funds the sample quotes don't cover
_DEMO_PRICES = {"SPY": 641.2, "VOO": 589.4, "VTI": 316.8, "QQQ": 561.3, "DIA": 448.1, "IWM": 239.9,
                "SMH": 291.5, "ARKK": 71.8, "XLK": 268.4, "XLF": 52.6, "XLE": 88.9, "XLV": 141.2,
                "HYG": 80.6, "LQD": 110.3, "IEF": 95.7, "TLT": 88.2, "COIN": 312.4, "MSTR": 388.0, "MARA": 18.9, "RIOT": 13.7}
# industry factor so related names co-move (NVDA/AMD, KO/PEP) in demo mode
_DEMO_GROUPS = {"semis": {"NVDA", "AMD", "SMH", "AVGO", "INTC", "MU", "TSM"},
                "bigtech": {"AAPL", "MSFT", "GOOGL", "AMZN", "META", "QQQ"},
                "staples": {"KO", "PEP", "PG", "XLP"},
                "memes": {"GME", "AMC", "MULN", "SNDL"},
                "fintech": {"SOFI", "PLTR", "HOOD"},
                "crypto": {"BTC-USD", "ETH-USD", "SOL-USD", "IBIT", "COIN", "MSTR", "MARA", "RIOT"}}
_DEMO_SAME_AS = {"SPY": "^GSPC", "QQQ": "^IXIC", "DIA": "^DJI"}     # funds share their index's demo tile
_demo_cache: dict[str, list[tuple[str, float]]] = {}


def _business_days(end: date, n: int) -> list[date]:
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return list(reversed(out))


def _demo_anchor(tk: str) -> tuple[float | None, dict[int, float]]:
    """(price, {bars back: % change}) that the demo dashboard already shows for this
    symbol, so a chart built from the made-up history agrees with the tile next to it."""
    from ..seed import demo_v2
    if tk.endswith("-USD"):
        c = next((c for c in demo_v2.CRYPTO["majors"] if c["symbol"] == tk[:-4]), None)
        return (c["price"], {1: c["change_24h"], 7: c["change_7d"]}) if c else (None, {})
    want = _DEMO_SAME_AS.get(tk, tk)
    t = next((t for k in ("indexes", "sectors") for t in demo_v2.PULSE[k] if t["symbol"] == want), None)
    if not t:
        return None, {}
    return (None if want != tk else t["price"]), {1: t["day"], 5: t["w1"], 21: t["m1"], 63: t["m3"]}


def _bend(levels: list[float], chg: dict[int, float]) -> list[float]:
    """Nudge a path so its change over each `bars back` matches `chg`; the correction
    is spread evenly between those points and constant before the oldest one."""
    pts = [(0, 0.0)]
    for k in sorted(chg):
        if len(levels) > k and chg[k] is not None:
            pts.append((k, math.log(levels[-1] / (1 + chg[k] / 100)) - math.log(levels[-1 - k])))
    out, n = list(levels), len(levels)
    for back in range(1, n):
        lo = max((p for p in pts if p[0] <= back), key=lambda p: p[0])
        hi = next((p for p in pts if p[0] > back), lo)
        w = (back - lo[0]) / (hi[0] - lo[0]) if hi[0] > lo[0] else 0.0
        out[n - 1 - back] *= math.exp(lo[1] + (hi[1] - lo[1]) * w)
    return out


def _demo_vix(end: date, n: int) -> list[float]:
    """Fear gauge derived from the demo SPY path: tracks recent volatility, jumps on down days."""
    spy = [c for _, c in demo_closes("SPY", end, n)]
    var, fear, out = 0.0095 ** 2, 0.0, [16.0]
    for a, b in zip(spy, spy[1:]):
        r = math.log(b / a)
        var = 0.94 * var + 0.06 * r * r
        fear = min(25.0, max(-3.0, 0.93 * fear - 140 * r))
        out.append(max(9.5, 3.5 + 85 * math.sqrt(var * 252) + fear))
    return out


def _fill_weekends(pts: list[tuple[str, float]], r: random.Random, vol: float) -> list[tuple[str, float]]:
    """Coins trade every day: add Saturdays and Sundays between the business days."""
    out: list[tuple[str, float]] = []
    for (d0, a), (d1, b) in zip(pts, pts[1:]):
        out.append((d0, a))
        day, stop = date.fromisoformat(d0), date.fromisoformat(d1)
        gap = (stop - day).days
        for i in range(1, gap):
            out.append(((day + timedelta(days=i)).isoformat(),
                        round(a * (b / a) ** (i / gap) * math.exp(r.gauss(0, vol * 0.4)), 4)))
    return out + pts[-1:]


def demo_closes(ticker: str, end: date | None = None, n: int = 1300) -> list[tuple[str, float]]:
    """Deterministic synthetic daily closes (~5 years of business days).

    A shared market factor drives every ticker (scaled by a per-ticker beta) so
    correlations look like the real thing: SPY/QQQ move together, KO barely
    follows NVDA. The series ends at the sample quote price where there is one."""
    tk = ticker.upper()
    from . import market_calendar
    end = end or market_calendar.to_et(datetime.now(timezone.utc)).date()      # the market's date, so an evening scan isn't "tomorrow"
    key = f"{tk}:{end.isoformat()}:{n}"
    if key in _demo_cache:
        return _demo_cache[key]
    from ..seed.sample_data import SAMPLE_QUOTES
    r = random.Random(zlib.crc32(tk.encode()))
    vol, drift, beta = _DEMO_PROFILE.get(tk, (0.012 + r.random() * 0.03, r.uniform(-0.1, 0.35),
                                              0.6 + r.random() * 0.9))
    m = random.Random(20261217)          # the market: identical for every ticker
    grp = next((g for g, members in _DEMO_GROUPS.items() if tk in members), None)
    g = random.Random(zlib.crc32((grp or "none").encode()))
    g_sd = vol * (0.8 if grp == "crypto" else 0.6) if grp else 0.0
    idio_sd = math.sqrt(max(vol ** 2 - (beta * 0.009) ** 2 - g_sd ** 2, (vol * 0.3) ** 2))
    rets = []
    for _ in range(n):
        mk, gk = m.gauss(0.0, 0.009), g.gauss(0.0, 1.0)
        rets.append(beta * mk + g_sd * gk + r.gauss(0.0, idio_sd))
    # re-centre the shocks so the whole path compounds at `drift` a year: the
    # wiggles stay random, the 5-year outcome stays sensible (no -70% NVDA)
    shift = drift / 252 - sum(rets) / n
    levels, v = [], 100.0
    for x in rets:
        v = max(v * math.exp(x + shift), 0.05)
        levels.append(v)
    q = SAMPLE_QUOTES.get(tk) or {}
    a_px, a_chg = _demo_anchor(tk)
    if tk == "^VIX":
        levels = _demo_vix(end, n)
    target = q.get("price") or _DEMO_PRICES.get(tk) or a_px or round(20 + r.random() * 280, 2)
    pts = list(zip((d.isoformat() for d in _business_days(end, n)), levels))
    if tk.endswith("-USD"):
        pts = _fill_weekends(pts, r, vol)
    if a_chg and not q:
        pts = list(zip((d for d, _ in pts), _bend([c for _, c in pts], a_chg)))
    scale = target / pts[-1][1]
    out = [(d, round(c * scale, 4)) for d, c in pts]
    _demo_cache[key] = out
    return out


_bars: dict[tuple[str, str, bool], tuple[float, list[tuple[str, float]]]] = {}
_bars_lock = threading.Lock()
_BAR_TTL = {"daily": 20 * 60, "weekly": 6 * 3600}


def _weekly(pts: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """Last close of each ISO week."""
    out: dict[tuple[int, int], tuple[str, float]] = {}
    for d, c in pts:
        y, w, _ = date.fromisoformat(d).isocalendar()
        out[(y, w)] = (d, c)
    return [out[k] for k in sorted(out)]


def closes(ticker: str, kind: str = "daily", demo: bool | None = None) -> list[tuple[str, float]]:
    """kind='daily' → ~1 year of daily closes; 'weekly' → ~5 years of weekly closes. Cached."""
    demo = _demo() if demo is None else demo
    tk = ticker.upper()
    if demo:
        pts = demo_closes(tk)
        return pts[-260:] if kind == "daily" else _weekly(pts)
    key = (tk, kind, demo)
    with _bars_lock:
        hit = _bars.get(key)
    if hit and time.time() - hit[0] < _BAR_TTL[kind]:
        return hit[1]
    pts = _fetch_closes(tk, "1y", "1d") if kind == "daily" else _weekly(_fetch_closes(tk, "5y", "1wk"))
    if pts:
        with _bars_lock:
            _bars[key] = (time.time(), pts)
    return pts


def clean_tickers(raw: str | Iterable[str]) -> list[str]:
    parts = re.split(r"[\s,;]+", raw) if isinstance(raw, str) else list(raw)
    out: list[str] = []
    for p in parts:
        tk = str(p or "").strip().upper().lstrip("$")
        if not tk:
            continue
        if not _TK_RE.match(tk):
            raise DeskError(f"“{tk[:16]}” isn't a valid ticker. Use symbols like NVDA or BRK.B.")
        if tk not in out:
            out.append(tk)
    if not out:
        raise DeskError("Add at least one ticker to compare, for example NVDA,AMD.")
    if len(out) > MAX_TICKERS:
        raise DeskError(f"Compare up to {MAX_TICKERS} tickers at a time. Remove {len(out) - MAX_TICKERS}.")
    return out


def _signal_rows() -> dict[str, dict]:
    try:
        from stockfinder import server
        return {r.get("ticker"): r for r in server._latest_rows() if r.get("ticker")}
    except Exception:
        return {}


def compare(tickers: list[str], rng: str = "3mo", demo: bool | None = None,
            today: date | None = None) -> dict[str, Any]:
    if rng not in RANGES:
        raise DeskError(f"Unknown range “{rng}”. Pick one of 1mo, 3mo, 6mo, 1y or 5y.")
    demo = _demo() if demo is None else demo
    today = today or date.today()
    weekly = rng == "5y"
    ppy = 52 if weekly else 252
    start = (today - timedelta(days=RANGES[rng])).isoformat()
    ytd_base = date(today.year - 1, 12, 31).isoformat()
    m1_base = (today - timedelta(days=30)).isoformat()
    sig = _signal_rows()

    series: dict[str, list[tuple[str, float]]] = {}
    metrics: dict[str, dict] = {}
    missing: list[str] = []
    for tk in tickers:
        daily = closes(tk, "daily", demo)
        pts = closes(tk, "weekly", demo) if weekly else daily
        pts = [(d, c) for d, c in pts if d >= start]
        if len(pts) < 2:
            missing.append(tk)
            continue
        series[tk] = pts
        dd, dc = [d for d, _ in daily], [c for _, c in daily]
        cs = [c for _, c in pts]
        mdd = max_drawdown(cs)
        row = sig.get(tk) or {}
        q = row.get("quality") or {}
        metrics[tk] = {
            "price": round(dc[-1], 4) if dc else round(cs[-1], 4),
            "d1": round((dc[-1] / dc[-2] - 1) * 100, 2) if len(dc) > 1 and dc[-2] else None,
            "m1": change_since(dd, dc, m1_base) if dc else None,
            "ytd": change_since(dd, dc, ytd_base) if dc else None,
            "ret": round((cs[-1] / cs[0] - 1) * 100, 2) if cs[0] else None,
            "vol": volatility(cs, ppy),
            "mdd": mdd["pct"] if mdd else None,
            "mdd_from": pts[mdd["peak"]][0] if mdd else None,
            "mdd_to": pts[mdd["trough"]][0] if mdd else None,
            "rating": row.get("rating"), "score": row.get("score"), "name": row.get("name"),
            "quality_score": q.get("score", row.get("quality_score")), "quality_grade": q.get("grade"),
        }
    dates, grid = align(series)
    out_series = []
    for tk, arr in grid.items():
        base = next((v for v in arr if v is not None), None)
        out_series.append({"ticker": tk, "close": arr,
                           "pct": [None if v is None or not base else round((v / base - 1) * 100, 3)
                                   for v in arr]})
    names = list(grid)
    matrix = [[1.0 if i == j else correlation(*common_returns(grid[a], grid[b]))
               for j, b in enumerate(names)] for i, a in enumerate(names)]
    return {"range": rng, "interval": "1wk" if weekly else "1d", "demo": demo,
            "tickers": names, "dates": dates, "series": out_series, "metrics": metrics,
            "corr": {"tickers": names, "matrix": matrix}, "missing": missing,
            "as_of": dates[-1] if dates else None}


_cmp_cache: dict[tuple, tuple[float, dict]] = {}
_CMP_TTL = 10 * 60


def compare_cached(tickers: list[str], rng: str = "3mo", demo: bool | None = None) -> dict[str, Any]:
    demo = _demo() if demo is None else demo
    key = (tuple(tickers), rng, demo)
    hit = _cmp_cache.get(key)
    if hit and time.time() - hit[0] < _CMP_TTL:
        return {**hit[1], "cached": True}
    res = compare(tickers, rng, demo)
    if res["series"]:
        _cmp_cache[key] = (time.time(), res)
    return {**res, "cached": False}


# ============================================================= streaks ======
def _local_day(ran_at: str) -> date:
    dt = datetime.fromisoformat(ran_at.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().date()


def compute_streaks(rows: Iterable[tuple[str, str, str | None, float | None]],
                    max_gap_days: int = 4, leaders: int = 12) -> dict[str, Any]:
    """rows: (ran_at ISO, ticker, rating, score). Pure — no DB access.

    Returns per-ticker streak stats plus leaderboards (longest current Buy
    streaks, new to the Buy list on the latest scan day, dropped off it)."""
    by_day: dict[date, dict[str, tuple[int, float | None]]] = {}
    scans: dict[str, set[str]] = {}
    scan_rating: dict[tuple[str, str], int] = {}
    first: dict[str, date] = {}
    best: dict[str, tuple[int, float]] = {}
    for ran_at, tk, rating, score in rows:
        if not tk or not ran_at:
            continue
        try:
            d = _local_day(ran_at)
        except ValueError:
            continue
        rk = RANK.get(rating or "", 0)
        day = by_day.setdefault(d, {})
        old = day.get(tk)
        if old is None or rk > old[0]:
            day[tk] = (rk, score)
        scans.setdefault(ran_at, set()).add(tk)
        scan_rating[(ran_at, tk)] = max(rk, scan_rating.get((ran_at, tk), 0))
        if tk not in first or d < first[tk]:
            first[tk] = d
        b = best.get(tk)
        sc = float(score) if score is not None else -1.0
        if b is None or (rk, sc) > b:
            best[tk] = (rk, sc)
    days = sorted(by_day)
    if not days:
        return {"as_of": None, "scan_days": 0, "tickers": {}, "leaders": [], "new_today": [],
                "dropped_today": [], "max_gap_days": max_gap_days}
    scan_order = sorted(scans)
    inv = {v: k for k, v in RANK.items()}

    def run(tk: str, end_idx: int, pred) -> tuple[int, date | None]:
        n, since = 0, None
        i = end_idx
        while i >= 0:
            st = by_day[days[i]].get(tk)
            if st is None or not pred(st[0]):
                break
            if n and (days[i + 1] - days[i]).days > max_gap_days:
                break
            n += 1
            since = days[i]
            i -= 1
        return n, since

    last = len(days) - 1
    prev = last - 1 if last >= 1 and (days[last] - days[last - 1]).days <= max_gap_days else None
    is_buy = lambda r: r >= BUY_RANK            # noqa: E731
    present = lambda r: True                    # noqa: E731
    out: dict[str, dict] = {}
    new_today, dropped = [], []
    for tk in first:
        cur = by_day[days[last]].get(tk)
        bs, since = run(tk, last, is_buy)
        ls, lsince = run(tk, last, present)
        scans_run = 0
        for s in reversed(scan_order):
            if scan_rating.get((s, tk), 0) >= BUY_RANK:
                scans_run += 1
            else:
                break
        b = best[tk]
        rec = {"ticker": tk, "rating": inv.get(cur[0]) if cur else None,
               "score": cur[1] if cur else None, "on_buy": bool(cur and cur[0] >= BUY_RANK),
               "buy_streak_days": bs, "buy_streak_scans": scans_run,
               "streak_since": since.isoformat() if since else None,
               "list_streak_days": ls, "list_since": lsince.isoformat() if lsince else None,
               "days_on_list": sum(1 for d in days if tk in by_day[d]),
               "first_seen": first[tk].isoformat(),
               "best_rating": inv.get(b[0]), "best_score": b[1] if b[1] >= 0 else None}
        out[tk] = rec
        if rec["on_buy"] and bs == 1:
            new_today.append({**rec, "first_time": first[tk] == days[last]})
        if prev is not None:
            pst = by_day[days[prev]].get(tk)
            if pst and pst[0] >= BUY_RANK and not rec["on_buy"]:
                pn, psince = run(tk, prev, is_buy)
                dropped.append({**rec, "prev_rating": inv.get(pst[0]), "prev_streak_days": pn,
                                "prev_since": psince.isoformat() if psince else None})
    lead = sorted((r for r in out.values() if r["on_buy"]),
                  key=lambda r: (-r["buy_streak_days"], -(r["score"] or 0), r["ticker"]))[:leaders]
    new_today.sort(key=lambda r: (-(r["score"] or 0), r["ticker"]))
    dropped.sort(key=lambda r: (-r["prev_streak_days"], r["ticker"]))
    return {"as_of": days[last].isoformat(), "prev_day": days[prev].isoformat() if prev is not None else None,
            "scan_days": len(days), "first_day": days[0].isoformat(), "max_gap_days": max_gap_days,
            "tickers": out, "leaders": lead, "new_today": new_today, "dropped_today": dropped}


_streak_memo: dict[str, Any] = {}


def streaks(window_days: int = 180, max_gap_days: int = 4) -> dict[str, Any]:
    """Streaks from the signals table (last `window_days`), memoised per newest scan."""
    since = (datetime.now(timezone.utc) - timedelta(days=window_days)).isoformat()
    with db.get_conn() as conn:
        sig = conn.execute("SELECT COUNT(*), MAX(ran_at) FROM signals WHERE ran_at >= ?",
                           (since,)).fetchone()
        key = f"{sig[0]}|{sig[1]}|{window_days}|{max_gap_days}|{db.DB_PATH}"
        if _streak_memo.get("key") == key:
            return _streak_memo["val"]
        rows = conn.execute(f"SELECT ran_at, ticker, rating, score FROM signals WHERE ran_at >= ? {db.live_only()}",
                            (since,)).fetchall()
    val = compute_streaks(((r[0], r[1], r[2], r[3]) for r in rows), max_gap_days=max_gap_days)
    val["window_days"] = window_days
    _streak_memo.update(key=key, val=val)
    return val
