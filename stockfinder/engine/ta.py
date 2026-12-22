"""Technical indicators in plain Python.

Series functions return a list as long as the input, with None until there is
enough history, so they line up with the bars they came from. `snapshot` boils
a year of bars down to the handful of numbers a table or a rule needs.
"""
from __future__ import annotations

import bisect
import math
from typing import Any

Series = list[float | None]


def sma(xs: list[float], n: int) -> Series:
    out: Series = [None] * len(xs)
    run = 0.0
    for i, x in enumerate(xs):
        run += x
        if i >= n:
            run -= xs[i - n]
        if i >= n - 1:
            out[i] = run / n
    return out


def ema(xs: list[float], n: int) -> Series:
    """Seeded with the simple average of the first n values."""
    out: Series = [None] * len(xs)
    if len(xs) < n:
        return out
    k, cur = 2 / (n + 1), sum(xs[:n]) / n
    out[n - 1] = cur
    for i in range(n, len(xs)):
        cur = xs[i] * k + cur * (1 - k)
        out[i] = cur
    return out


def rsi(xs: list[float], n: int = 14) -> Series:
    """Wilder's RSI: 0-100, how much of the recent movement was up."""
    out: Series = [None] * len(xs)
    if len(xs) <= n:
        return out
    diffs = [b - a for a, b in zip(xs, xs[1:])]
    up = sum(max(d, 0) for d in diffs[:n]) / n
    dn = sum(max(-d, 0) for d in diffs[:n]) / n

    def val() -> float:
        if up == dn == 0:
            return 50.0
        return 100.0 if dn == 0 else 100 - 100 / (1 + up / dn)
    out[n] = val()
    for i in range(n, len(diffs)):
        up = (up * (n - 1) + max(diffs[i], 0)) / n
        dn = (dn * (n - 1) + max(-diffs[i], 0)) / n
        out[i + 1] = val()
    return out


def macd(xs: list[float], fast: int = 12, slow: int = 26, signal: int = 9) -> tuple[Series, Series, Series]:
    """(macd line, signal line, histogram)."""
    f, s = ema(xs, fast), ema(xs, slow)
    line: Series = [a - b if a is not None and b is not None else None for a, b in zip(f, s)]
    start = next((i for i, v in enumerate(line) if v is not None), len(line))
    sig: Series = [None] * start + ema([v for v in line if v is not None], signal)
    hist: Series = [a - b if a is not None and b is not None else None for a, b in zip(line, sig)]
    return line, sig, hist


def bollinger(xs: list[float], n: int = 20, k: float = 2.0) -> tuple[Series, Series, Series]:
    """(lower, middle, upper)."""
    mid = sma(xs, n)
    lo: Series = [None] * len(xs)
    hi: Series = [None] * len(xs)
    for i, m in enumerate(mid):
        if m is None:
            continue
        sd = math.sqrt(sum((x - m) ** 2 for x in xs[i - n + 1:i + 1]) / n)
        lo[i], hi[i] = m - k * sd, m + k * sd
    return lo, mid, hi


def atr(bars: list[dict], n: int = 14) -> Series:
    """Wilder's Average True Range."""
    out: Series = [None] * len(bars)
    if len(bars) <= n:
        return out
    tr = [max(b["h"] - b["l"], abs(b["h"] - a["c"]), abs(b["l"] - a["c"])) for a, b in zip(bars, bars[1:])]
    cur = sum(tr[:n]) / n
    out[n] = cur
    for i in range(n, len(tr)):
        cur = (cur * (n - 1) + tr[i]) / n
        out[i + 1] = cur
    return out


def returns(xs: list[float]) -> list[float]:
    return [b / a - 1 for a, b in zip(xs, xs[1:]) if a]


def ann_vol(xs: list[float], n: int = 30) -> float | None:
    """Annualised volatility (%) of the last n daily returns."""
    r = returns(xs[-(n + 1):])
    if len(r) < max(5, n // 2):
        return None
    m = sum(r) / len(r)
    return math.sqrt(sum((x - m) ** 2 for x in r) / (len(r) - 1) * 252) * 100


def change(xs: list[float], n: int) -> float | None:
    """% change over the last n bars."""
    return (xs[-1] / xs[-1 - n] - 1) * 100 if len(xs) > n and xs[-1 - n] else None


def last_cross(a: Series, b: Series, within: int) -> tuple[str, int] | None:
    """Most recent crossing of a over/under b: ("up"|"down", bars ago)."""
    n = len(a)
    for i in range(n - 1, max(0, n - 1 - within), -1):
        a0, b0, a1, b1 = a[i - 1], b[i - 1], a[i], b[i]
        if a0 is None or b0 is None or a1 is None or b1 is None:
            return None
        if a0 <= b0 and a1 > b1:
            return "up", n - 1 - i
        if a0 >= b0 and a1 < b1:
            return "down", n - 1 - i
    return None


def _r(x: float | None, d: int = 2) -> float | None:
    return None if x is None else round(x, d)


def snapshot(bars: list[dict], spy: list[dict] | None = None) -> dict[str, Any] | None:
    """The current technical picture in one flat dict (percentages are in %).

    rsi · vs_sma20/50/200 (distance from the average) · cross (golden/death
    within 20 days) · macd (bull/bear) + macd_flip · atr_pct · vol30 · from_high
    / from_low / range_pos (within the bars given, up to 52 weeks) · vol_ratio
    (last volume vs 20-day average) · bb_pos (0 lower band, 1 upper) · squeeze ·
    rs_1m / rs_3m (points ahead of SPY) · trend (-3..3) and trend_label."""
    if len(bars) < 30:
        return None
    bars = bars[-260:]
    c = [b["c"] for b in bars]
    px = c[-1]
    s20, s50, s200 = sma(c, 20), sma(c, 50), sma(c, 200)
    line, sig, hist = macd(c)
    lo, mid, hi = bollinger(c)
    a = atr(bars)[-1]
    year = bars[-252:]
    h52, l52 = max(b["h"] for b in year), min(b["l"] for b in year)
    vols = [b.get("v") or 0 for b in bars]
    base_v = sum(vols[-21:-1]) / 20

    def dist(s: Series) -> float | None:
        return (px / s[-1] - 1) * 100 if s[-1] else None

    widths = [(u - d) / m for d, m, u in zip(lo, mid, hi) if d is not None and m and u is not None]
    recent = widths[-120:]
    squeeze = len(recent) >= 60 and sum(w < recent[-1] for w in recent) / len(recent) <= 0.1
    crossed = last_cross(s50, s200, 20)
    flip = last_cross(line, sig, 5)
    # trend: price vs its 50- and 200-day averages, and which way the 50-day points
    votes = []
    if s50[-1] is not None:
        votes.append(1 if px > s50[-1] else -1)
    if s200[-1] is not None:
        votes.append(1 if px > s200[-1] else -1)
    if len(s50) > 20 and s50[-1] is not None and s50[-21] is not None:
        votes.append(1 if s50[-1] > s50[-21] else -1)
    trend = sum(votes) if votes else None
    label = None if trend is None else ("Uptrend" if trend >= 2 else "Downtrend" if trend <= -2 else "Mixed")
    rel = {}
    if spy:
        # measured between the same two dates, since coins have a bar every day and SPY doesn't
        sc, days = [b["c"] for b in spy], [b["t"] for b in bars]

        def at(day: str) -> float | None:
            i = bisect.bisect_right(days, day) - 1
            return c[i] if i >= 0 else None
        for name, n in (("rs_1m", 21), ("rs_3m", 63)):
            mkt = change(sc, n)
            then, now = (at(spy[-1 - n]["t"]), at(spy[-1]["t"])) if len(spy) > n else (None, None)
            mine = (now / then - 1) * 100 if then and now else None
            rel[name] = _r(mine - mkt, 1) if mine is not None and mkt is not None else None
    span = hi[-1] - lo[-1] if hi[-1] is not None and lo[-1] is not None else 0
    return {
        "rsi": _r(rsi(c)[-1], 1), "vs_sma20": _r(dist(s20), 1), "vs_sma50": _r(dist(s50), 1),
        "vs_sma200": _r(dist(s200), 1),
        "cross": {"up": "golden", "down": "death"}[crossed[0]] if crossed else None,
        "macd": None if hist[-1] is None else "bull" if hist[-1] > 0 else "bear",
        "macd_flip": flip[0] if flip else None,
        "atr_pct": _r(a / px * 100) if a and px else None, "vol30": _r(ann_vol(c), 1),
        "from_high": _r((px / h52 - 1) * 100, 1), "from_low": _r((px / l52 - 1) * 100, 1) if l52 else None,
        "range_pos": _r((px - l52) / (h52 - l52) * 100, 0) if h52 > l52 else None,
        "vol_ratio": _r(vols[-1] / base_v) if base_v else None,
        "bb_pos": _r((px - lo[-1]) / span) if span else None, "squeeze": squeeze,
        "trend": trend, "trend_label": label, **rel,
    }
