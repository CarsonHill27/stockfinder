"""Everything behind the ticker drawer's chart: bars with indicators lined up to
them, support/resistance from past swings, a plain-language technical read,
"how does this compare with its own history" stats, and the user's own events
(buys, plans, rating changes, alerts…) as chart markers.

All of it describes the past. Nothing here is a forecast or a verdict.
"""
from __future__ import annotations

import bisect
import json
import math
import re
import statistics
import threading
from collections import defaultdict
from datetime import date, datetime, timezone
from typing import Any

from .. import db
from . import bars as bars_mod
from . import market_calendar, ta

TICKER_RE = re.compile(r"^[A-Z0-9^][A-Z0-9.\-=^]{0,11}$")
MIN_BARS = 30
PIVOT_SPAN = 5            # bars on each side a swing high/low has to beat
LEVEL_BARS = 504          # how far back levels look (~2 years)
CONE_WINDOWS = (10, 20, 60, 120)
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

_memo: dict[tuple, dict] = {}
_lock = threading.Lock()


def clean_ticker(t: Any) -> str | None:
    s = str(t or "").strip().upper().lstrip("$")
    return s if TICKER_RE.match(s) else None


def _demo_mode() -> bool:
    return bars_mod._demo_mode()


def _r(x: float | None, d: int = 2) -> float | None:
    return None if x is None or not math.isfinite(x) else round(x, d)


def _sig(x: float | None) -> float | None:
    """Enough digits for a sub-dollar stock without shipping 15 of them."""
    if x is None or not math.isfinite(x):
        return None
    return round(x, 2 if abs(x) >= 100 else 4 if abs(x) >= 1 else 6)


def _usd(x: float) -> str:
    return f"${x:,.2f}" if abs(x) >= 1 else f"${x:.4f}"


def _memoised(kind: str, tk: str, bars: list[dict], fn, extra: Any = None) -> dict:
    """Recompute only when the bars change (a new day, or a moved last price)."""
    key = (kind, tk, len(bars), bars[0]["t"], bars[-1]["t"], bars[-1]["c"], extra)
    with _lock:
        if key in _memo:
            return _memo[key]
    val = fn()
    with _lock:
        while len(_memo) >= 60:
            _memo.pop(next(iter(_memo)))
        _memo[key] = val
    return val


# --------------------------------------------------------------- chart data --
def chart(ticker: str, demo: bool | None = None) -> dict:
    tk = ticker.upper()
    demo = _demo_mode() if demo is None else demo
    bars = bars_mod.get(tk, "5y", demo)
    base = {"ticker": tk, "demo": demo}
    if len(bars) < 2:
        return {**base, "bars": None, "reason": "No daily price history came back for this symbol. "
                "Yahoo may be unreachable, or the symbol may be new, delisted or not a stock."}
    spy = bars_mod.get("SPY", "5y", demo) if tk != "SPY" else []
    return {**base, **_memoised("chart", tk, bars, lambda: _chart(bars, spy, tk == "SPY"),
                                (len(spy), spy[-1]["c"] if spy else None))}


def _chart(bars: list[dict], spy: list[dict], benchmark: bool = False) -> dict:
    c = [b["c"] for b in bars]
    line, sig, hist = ta.macd(c)
    lo, _mid, hi = ta.bollinger(c)
    series = {"sma20": ta.sma(c, 20), "sma50": ta.sma(c, 50), "sma200": ta.sma(c, 200), "ema21": ta.ema(c, 21),
              "bb_lo": lo, "bb_hi": hi, "rsi": ta.rsi(c), "macd": line, "macd_sig": sig, "macd_hist": hist,
              "rs": relative(bars, spy)}
    return {
        "bars": {"t": [b["t"] for b in bars],
                 **{k: [_sig(b[k]) for b in bars] for k in "ohlc"},
                 "v": [int(b.get("v") or 0) for b in bars]},
        "ind": {k: [_sig(x) for x in xs] for k, xs in series.items()},
        "levels": levels(bars), "read": technical_read(bars, spy, benchmark),
    }


def relative(bars: list[dict], spy: list[dict]) -> list[float | None]:
    """Price divided by SPY on the same date; None where SPY has no bar."""
    m = {b["t"]: b["c"] for b in spy}
    return [b["c"] / m[b["t"]] if m.get(b["t"]) else None for b in bars]


# ------------------------------------------------------ support / resistance --
def pivots(bars: list[dict], span: int = PIVOT_SPAN) -> list[tuple[int, float, str]]:
    """Swing highs and lows: (index, price, "H"|"L"). The last `span` bars can't
    qualify yet, because nobody knows whether they'll be beaten."""
    h, lo = [b["h"] for b in bars], [b["l"] for b in bars]
    out = []
    for i in range(span, len(bars) - span):
        # strict on the left so a flat top counts once
        if h[i] > max(h[i - span:i]) and h[i] >= max(h[i + 1:i + span + 1]):
            out.append((i, h[i], "H"))
        if lo[i] < min(lo[i - span:i]) and lo[i] <= min(lo[i + 1:i + span + 1]):
            out.append((i, lo[i], "L"))
    return out


def levels(bars: list[dict], per_side: int = 4) -> dict:
    """Price zones where the stock has turned more than once.

    Swings within one zone width (tied to how much the stock moves in a day)
    are grouped, starting with the most heavily and recently touched zone."""
    bars = bars[-LEVEL_BARS:]
    n = len(bars)
    if n < 60:
        return {"items": [], "bars": n, "reason": "Needs about 60 days of history."}
    px = bars[-1]["c"]
    atr = ta.atr(bars)[-1]
    if not px or not atr:
        return {"items": [], "bars": n, "reason": "Not enough price movement to measure."}
    width = min(0.04, max(0.006, atr / px * 0.6))
    pool = sorted(pivots(bars), key=lambda p: p[1])
    weight = {p: 0.5 ** ((n - 1 - p[0]) / 126) for p in pool}     # half as much every six months
    c = [b["c"] for b in bars]
    out: list[dict] = []
    while pool:
        best: list = []
        best_w = 0.0
        for i, p in enumerate(pool):
            grp = [q for q in pool[i:] if q[1] <= p[1] * (1 + width)]
            w = sum(weight[q] for q in grp)
            if len(grp) >= 2 and w > best_w:
                best, best_w = grp, w
        if not best:
            break
        pool = [p for p in pool if p not in best]
        mid = sum(q[1] * weight[q] for q in best) / best_w
        if any(abs(mid / o["price"] - 1) < width for o in out):
            continue                      # the leftover edge of a zone already listed
        first, last = min(q[0] for q in best), max(q[0] for q in best)
        side = [x > mid for x in c[first:]]
        out.append({"price": _sig(mid), "lo": _sig(best[0][1]), "hi": _sig(best[-1][1]), "touches": len(best),
                    "highs": sum(q[2] == "H" for q in best), "lows": sum(q[2] == "L" for q in best),
                    "first": bars[first]["t"], "last": bars[last]["t"], "bars_ago": n - 1 - last,
                    "crossed": sum(a != b for a, b in zip(side, side[1:])),
                    "strength": round(best_w, 2), "kind": "support" if mid <= px else "resistance",
                    "dist_pct": _r((mid / px - 1) * 100), "dist_atr": _r(abs(mid - px) / atr, 1)})
    keep = []
    for kind in ("resistance", "support"):
        near = [x for x in out if x["kind"] == kind and abs(x["dist_pct"]) <= 40]
        # the strongest few, but always including the closest one
        pick = sorted(near, key=lambda x: -x["strength"])[:per_side]
        closest = min(near, key=lambda x: abs(x["dist_pct"]), default=None)
        if closest and closest not in pick:
            pick[-1] = closest
        keep += pick
    keep.sort(key=lambda x: -x["price"])
    return {"items": keep, "bars": n, "zone_pct": _r(width * 100, 1), "span": PIVOT_SPAN,
            "reason": None if keep else "No price has been a turning point more than once near here."}


# ----------------------------------------------------------- technical read --
def rsi_price(closes: list[float], target: float) -> float | None:
    """The next close that would put RSI at `target` (None if it's over 20% away)."""
    c = closes[-250:]

    def at(x: float) -> float:
        v = ta.rsi(c + [x])[-1]
        return 50.0 if v is None else v
    lo, hi = c[-1] * 0.8, c[-1] * 1.2
    if not at(lo) <= target <= at(hi):
        return None
    for _ in range(30):
        mid = (lo + hi) / 2
        if at(mid) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def technical_read(bars: list[dict], spy: list[dict] | None = None, benchmark: bool = False) -> dict:
    snap = ta.snapshot(bars, spy or None)
    if not snap:
        return {"rows": [], "reason": f"Needs at least {MIN_BARS} days of history. This has {len(bars)}."}
    c = [b["c"] for b in bars]
    rows = [_read_trend(c, snap), _read_momentum(c, snap), _read_vol(bars, c, snap),
            _read_rs(snap, bool(spy), benchmark), _read_range(bars, snap)]
    return {"rows": [r for r in rows if r], "as_of": bars[-1]["t"], "snapshot": snap}


def _row(key: str, label: str, state: str, tone: str, value: str, text: str, change: str) -> dict:
    return {"id": key, "label": label, "state": state, "tone": tone, "value": value, "text": text, "change": change}


def _read_trend(c: list[float], s: dict) -> dict | None:
    if s["trend"] is None:
        return _row("trend", "Trend", "Too new", "", "", "Needs 50 days of prices to have a trend reading.", "")
    px, s50, s200 = c[-1], ta.sma(c, 50), ta.sma(c, 200)
    avgs = {"50-day average": s50[-1]}
    if s200[-1] is not None:
        avgs["200-day average"] = s200[-1]
    label = s["trend_label"]
    val = " · ".join(f"{v:+.1f}% vs {n}-day" for v, n in ((s["vs_sma50"], 50), (s["vs_sma200"], 200)) if v is not None)
    if label == "Uptrend":
        name, lvl = max(avgs.items(), key=lambda kv: kv[1])
        text = f"Price is above its {' and '.join(avgs)}, and the 50-day is rising."
        change = f"A close below about {_usd(lvl)} (the {name}) would make it mixed."
    elif label == "Downtrend":
        name, lvl = min(avgs.items(), key=lambda kv: kv[1])
        text = f"Price is below its {' and '.join(avgs)}, and the 50-day is falling."
        change = f"A close above about {_usd(lvl)} (the {name}) would make it mixed."
    else:
        bits = [f"{'above' if px > v else 'below'} its {n}" for n, v in avgs.items()]
        slope = None
        if len(s50) > 20 and s50[-21] is not None:
            slope = "rising" if s50[-1] > s50[-21] else "falling"
        text = f"Signals disagree: price is {' and '.join(bits)}" + (f", while the 50-day is {slope}." if slope else ".")
        change = ("It reads as an uptrend once price is above both averages with the 50-day rising, "
                  "and as a downtrend when all of that is reversed.")
    if s["cross"]:
        text += (" The 50-day crossed above the 200-day within the last month (a golden cross)." if s["cross"] == "golden"
                 else " The 50-day crossed below the 200-day within the last month (a death cross).")
    return _row("trend", "Trend", label, {"Uptrend": "pos", "Downtrend": "neg"}.get(label, ""), val, text, change)


def _read_momentum(c: list[float], s: dict) -> dict | None:
    r = s["rsi"]
    if r is None:
        return None
    state, tone, target = (("Stretched up", "amb", 70) if r >= 70 else ("Stretched down", "amb", 30) if r <= 30 else
                           ("Leaning up", "pos", 50) if r >= 55 else ("Leaning down", "neg", 50) if r <= 45 else
                           ("Neutral", "", None))
    text = {
        "Stretched up": "Nearly all recent movement has been up. Strong stocks can stay like this for weeks, so it says fast, not finished.",
        "Stretched down": "Nearly all recent movement has been down. That can continue; it isn't a floor.",
        "Leaning up": "Up days have been bigger than down days over the last few weeks.",
        "Leaning down": "Down days have been bigger than up days over the last few weeks.",
        "Neutral": "Up and down days have roughly cancelled out lately."}[state]
    if s["macd"]:
        with_it = (s["macd"] == "bull") == (r >= 50)
        text += f" MACD {'agrees' if with_it else 'points the other way'}" \
                + (f" and flipped {s['macd_flip']} this week." if s["macd_flip"] else ".")
    change = "A run of days in one direction would push RSI past 55 or 45."
    if target:
        p = rsi_price(c, target)
        way = "above" if r < target else "below"
        change = (f"A next close {way} about {_usd(p)} would take RSI {way} {target}." if p
                  else f"RSI is too far from {target} for one ordinary day to change it.")
    return _row("momentum", "Momentum", state, tone, f"RSI {r:.0f} · MACD {s['macd'] or 'n/a'}", text, change)


def _read_vol(bars: list[dict], c: list[float], s: dict) -> dict | None:
    if s["atr_pct"] is None:
        return None
    cone = next((w for w in vol_cone(c) if w["n"] == 20 and w["pct"] is not None), None)
    day = f"A typical day moves about {s['atr_pct']:.1f}% ({_usd(bars[-1]['c'] * s['atr_pct'] / 100)})."
    if not cone:
        return _row("volatility", "Volatility", "Measured", "", f"ATR {s['atr_pct']:.1f}%",
                    day + " There isn't enough history to say if that's high for this stock.", "")
    p = cone["pct"]
    state, tone = (("High for it", "amb") if p >= 80 else ("Quiet for it", "") if p <= 20 else ("Normal for it", ""))
    text = f"{day} The last 20 days were choppier than {p:.0f}% of its own past 20-day stretches."
    if s["squeeze"]:
        text += " Its Bollinger bands are unusually narrow, which often ends with a bigger move, in either direction."
    change = {"High for it": f"Back to its usual pace means 20-day volatility near {cone['p50']:.0f}%, from {cone['now']:.0f}% now.",
              "Quiet for it": f"Its usual 20-day volatility is about {cone['p50']:.0f}%, against {cone['now']:.0f}% now. Quiet spells tend not to last.",
              "Normal for it": f"Above roughly {cone['p90']:.0f}% annualised would be high for this stock; under {cone['p10']:.0f}% would be quiet."}[state]
    return _row("volatility", "Volatility", state, tone, f"{cone['now']:.0f}% annualised · ATR {s['atr_pct']:.1f}%", text, change)


def _read_rs(s: dict, has_spy: bool, benchmark: bool) -> dict | None:
    if benchmark:
        return _row("rs", "Versus the market", "Benchmark", "", "", "SPY is what the other stocks are measured against.", "")
    m1, m3 = s.get("rs_1m"), s.get("rs_3m")
    if m3 is None and m1 is None:
        why = "No S&P 500 history to compare with right now." if not has_spy else "Not enough shared history with the S&P 500 yet."
        return _row("rs", "Versus the market", "Not available", "", "", why, "")
    if m1 is None or m3 is None:
        v = m1 if m1 is not None else m3
        state, tone = ("Leading", "pos") if v > 0 else ("Lagging", "neg")
        text = f"{'Ahead of' if v > 0 else 'Behind'} the S&P 500 over the last month."
    elif m1 > 0 and m3 > 0:
        state, tone, text = "Leading", "pos", "It has beaten the S&P 500 over both one and three months."
    elif m1 < 0 and m3 < 0:
        state, tone, text = "Lagging", "neg", "It has trailed the S&P 500 over both one and three months."
    elif m1 > 0:
        state, tone, text = "Improving", "", "Behind the S&P 500 over three months, but ahead of it in the last one."
    else:
        state, tone, text = "Fading", "amb", "Ahead of the S&P 500 over three months, but not in the last one."
    if m1 is not None:
        change = (f"Giving back {abs(m1):.1f} points against SPY would erase the one-month lead." if m1 > 0
                  else f"It needs to outrun SPY by {abs(m1):.1f} points to get level over one month.")
    else:
        change = ""
    val = " · ".join(f"{v:+.1f} pts {n}" for v, n in ((m1, "1m"), (m3, "3m")) if v is not None)
    return _row("rs", "Versus the market", state, tone, val, text, change)


def _read_range(bars: list[dict], s: dict) -> dict | None:
    pos = s["range_pos"]
    if pos is None:
        return None
    year = bars[-252:]
    hi, lo = max(b["h"] for b in year), min(b["l"] for b in year)
    span = "52-week" if len(year) >= 250 else f"{len(year)}-day"
    state = "Near the high" if pos >= 85 else "Near the low" if pos <= 15 else \
        "Upper half" if pos >= 50 else "Lower half"
    text = (f"It sits {pos:.0f}% of the way up its {span} range: {abs(s['from_high']):.1f}% under the high and "
            f"{s['from_low']:.1f}% over the low.")
    change = f"The range runs from {_usd(lo)} to {_usd(hi)}. Trading outside it sets a new {span} extreme."
    tone = "pos" if pos >= 85 else "neg" if pos <= 15 else ""
    return _row("range", f"{span} position", state, tone, f"{pos:.0f}% of range", text, change)


# ------------------------------------------------------------ history stats --
def stats(ticker: str, demo: bool | None = None) -> dict:
    tk = ticker.upper()
    demo = _demo_mode() if demo is None else demo
    bars = bars_mod.get(tk, "5y", demo)
    if len(bars) < 60:
        return {"ticker": tk, "demo": demo, "ok": False, "bars": len(bars),
                "reason": f"History stats need at least 60 trading days. This has {len(bars)}."}
    return {"ticker": tk, "demo": demo, "ok": True, **_memoised("stats", tk, bars, lambda: _stats(bars))}


def _stats(bars: list[dict]) -> dict:
    c = [b["c"] for b in bars]
    return {"bars": len(bars), "from": bars[0]["t"], "to": bars[-1]["t"], "years": round(len(bars) / 252, 1),
            "seasonality": seasonality(bars), "cone": vol_cone(c), "moves": [move_stats(c, n) for n in (1, 5, 20)],
            "gaps": biggest_gaps(bars), "gap_n": len(bars) - 1, "drawdowns": drawdowns(bars)}


def seasonality(bars: list[dict]) -> dict:
    """Return per calendar month, measured from the previous month's last close.
    The first month (no earlier close) and the last one (probably unfinished)
    stay out of the averages."""
    ends: dict[str, float] = {}
    for b in bars:
        ends[b["t"][:7]] = b["c"]
    keys = sorted(ends)
    got: dict[int, list[tuple[int, float]]] = defaultdict(list)
    current = None
    for a, b in zip(keys, keys[1:]):
        y0, m0, y1, m1 = int(a[:4]), int(a[5:]), int(b[:4]), int(b[5:])
        if (y1 * 12 + m1) - (y0 * 12 + m0) != 1 or not ends[a]:
            continue                                   # a hole in the data, not a one-month return
        ret = (ends[b] / ends[a] - 1) * 100
        if b == keys[-1]:
            current = {"month": m1, "year": y1, "ret": _r(ret)}
        else:
            got[m1].append((y1, ret))
    months = []
    for m in range(1, 13):
        xs = [x for _, x in got[m]]
        months.append({"m": m, "name": MONTHS[m - 1], "n": len(xs), "up": sum(x > 0 for x in xs),
                       "avg": _r(statistics.fmean(xs)) if xs else None, "median": _r(statistics.median(xs)) if xs else None,
                       "best": _r(max(xs)) if xs else None, "worst": _r(min(xs)) if xs else None,
                       "by_year": {str(y): _r(x, 1) for y, x in got[m]}})
    years = sorted({y for m in got.values() for y, _ in m})
    return {"months": months, "years": [str(y) for y in years], "current": current}


def _quantile(sorted_xs: list[float], q: float) -> float:
    i = (len(sorted_xs) - 1) * q
    a = int(i)
    b = min(a + 1, len(sorted_xs) - 1)
    return sorted_xs[a] + (sorted_xs[b] - sorted_xs[a]) * (i - a)


def _pct_below(sorted_xs: list[float], v: float) -> float:
    """Share (%) of values below v, ties counted as half."""
    a, b = bisect.bisect_left(sorted_xs, v), bisect.bisect_right(sorted_xs, v)
    return (a + b) / 2 / len(sorted_xs) * 100


def rolling_vol(closes: list[float], n: int) -> list[float]:
    """Annualised volatility (%) of every n-day stretch, oldest first."""
    r = ta.returns(closes)
    out, s, s2 = [], 0.0, 0.0
    for i, x in enumerate(r):
        s += x
        s2 += x * x
        if i >= n:
            s -= r[i - n]
            s2 -= r[i - n] ** 2
        if i >= n - 1:
            out.append(math.sqrt(max(0.0, (s2 - s * s / n) / (n - 1)) * 252) * 100)
    return out


def vol_cone(closes: list[float]) -> list[dict]:
    """Current realised volatility against the stock's own past at each length.
    Rolling windows overlap, so `independent` is the honest sample size."""
    out = []
    for n in CONE_WINDOWS:
        vols = rolling_vol(closes, n)
        row: dict[str, Any] = {"n": n, "now": _r(vols[-1], 1) if vols else None, "independent": (len(closes) - 1) // n,
                               "pct": None}
        past = sorted(vols[:-1])
        if row["independent"] >= 5 and past:
            row.update({"min": _r(past[0], 1), "max": _r(past[-1], 1), "pct": _r(_pct_below(past, vols[-1]), 0),
                        **{f"p{q}": _r(_quantile(past, q / 100), 1) for q in (10, 25, 50, 75, 90)}})
        out.append(row)
    return out


def move_stats(closes: list[float], n: int) -> dict:
    """The latest n-day move against every earlier n-day move."""
    xs = [(b / a - 1) * 100 for a, b in zip(closes, closes[n:]) if a]
    out: dict[str, Any] = {"n": n, "now": _r(xs[-1]) if xs else None, "samples": max(0, len(xs) - 1),
                           "independent": max(0, len(xs) - 1) // n, "ok": False}
    past = sorted(xs[:-1])
    if out["independent"] < 10:
        return out
    now, mean, sd = xs[-1], statistics.fmean(past), statistics.stdev(past)
    # clip the outer 0.5% into the end bins so one crash doesn't flatten the chart
    lo, hi = _quantile(past, 0.005), _quantile(past, 0.995)
    step = _nice((hi - lo) / 20) if hi > lo else 1.0
    a, b = math.floor(lo / step), max(math.floor(lo / step) + 1, math.ceil(hi / step))
    counts = [0] * (b - a)
    for x in past:
        counts[min(len(counts) - 1, max(0, math.floor(x / step) - a))] += 1
    out.update({"ok": True, "mean": _r(mean), "sd": _r(sd), "z": _r((now - mean) / sd) if sd else None,
                "pct": _r(_pct_below(past, now), 0),
                "as_big": _r(sum(abs(x) >= abs(now) for x in past) / len(past) * 100, 1),
                "p5": _r(_quantile(past, 0.05)), "p95": _r(_quantile(past, 0.95)),
                "hist": [{"lo": _r((a + i) * step, 4), "hi": _r((a + i + 1) * step, 4), "n": k} for i, k in enumerate(counts)],
                "bin": min(len(counts) - 1, max(0, math.floor(now / step) - a))})
    return out


def _nice(x: float) -> float:
    mag = 10 ** math.floor(math.log10(x)) if x > 0 else 1
    return next((m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= x), 10 * mag)


def biggest_gaps(bars: list[dict], top: int = 8) -> list[dict]:
    """Largest overnight jumps (open against the prior close), and how long until
    price traded back to that prior close."""
    gaps = []
    for i in range(1, len(bars)):
        prev, o = bars[i - 1]["c"], bars[i]["o"]
        if prev and o:
            gaps.append((abs(o / prev - 1), i, (o / prev - 1) * 100, prev))
    out = []
    for _, i, g, prev in sorted(gaps, reverse=True)[:top]:
        if abs(g) < 0.05:
            continue
        fill = next((j for j in range(i, len(bars)) if (bars[j]["l"] <= prev if g > 0 else bars[j]["h"] >= prev)), None)
        out.append({"date": bars[i]["t"], "gap": _r(g), "day": _r((bars[i]["c"] / prev - 1) * 100), "prev": _sig(prev),
                    "filled": bars[fill]["t"] if fill is not None else None, "fill_days": fill - i if fill is not None else None,
                    "open_days": len(bars) - 1 - i})
    return out


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def drawdowns(bars: list[dict], top: int = 5) -> dict:
    """Peak-to-trough falls on closing prices, with the time each took to recover.
    A fall ends when a close gets back to the old peak."""
    eps: list[dict] = []
    peak = trough = 0
    c = [b["c"] for b in bars]

    def close_out(end: int | None) -> None:
        if trough == peak:
            return
        eps.append({"depth": _r((c[trough] / c[peak] - 1) * 100), "peak": bars[peak]["t"], "trough": bars[trough]["t"],
                    "recovered": bars[end]["t"] if end is not None else None,
                    "down_days": _days(bars[peak]["t"], bars[trough]["t"]),
                    "up_days": _days(bars[trough]["t"], bars[end]["t"]) if end is not None else None,
                    "under_days": _days(bars[peak]["t"], bars[end if end is not None else -1]["t"])})
    for i in range(1, len(c)):
        if c[i] >= c[peak]:
            close_out(i)
            peak = trough = i
        elif c[i] < c[trough]:
            trough = i
    close_out(None)
    under = [(x / m - 1) * 100 for x, m in zip(c, _running_max(c))]
    done = [e["under_days"] for e in eps if e["recovered"] and e["depth"] <= -10]
    return {"worst": sorted(eps, key=lambda e: e["depth"])[:top], "now": _r(under[-1]), "peak": bars[peak]["t"],
            "at_worst": _r(min(under)), "deep_n": len(done), "deep_median_days": _r(statistics.median(done), 0) if done else None,
            "time_under_10": _r(sum(u <= -10 for u in under) / len(under) * 100, 0)}


def _running_max(xs: list[float]) -> list[float]:
    out, m = [], -math.inf
    for x in xs:
        m = max(m, x)
        out.append(m)
    return out


# ------------------------------------------------------- your data as layers --
RANK = {"Avoid": 0, "Neutral": 1, "Watch": 2, "Buy": 3, "Strong Buy": 4}


def _day(ts: Any) -> str | None:
    """Exchange-local date of a timestamp. Plain dates pass through unchanged."""
    s = str(ts or "").strip()
    if not s:
        return None
    try:
        if len(s) <= 10:
            return date.fromisoformat(s).isoformat()
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        try:
            return date.fromisoformat(s[:10]).isoformat()
        except ValueError:
            return None
    return market_calendar.to_et(d if d.tzinfo else d.replace(tzinfo=timezone.utc)).date().isoformat()


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and f > 0 else None


def _qty(v: Any) -> str:
    f = _num(v)
    return "?" if f is None else f"{f:,.4f}".rstrip("0").rstrip(".")


def _ev(out: list, d: Any, layer: str, kind: str, title: str, text: str = "", price: Any = None, tone: str = "") -> None:
    day = _day(d)
    if day:
        out.append({"d": day, "layer": layer, "kind": kind, "title": title, "text": str(text or "")[:300],
                    "price": _sig(_num(price)), "tone": tone})


def layers(ticker: str, demo: bool | None = None) -> dict:
    """Markers and price lines from the user's own tables and the news-like feeds."""
    tk = ticker.upper()
    demo = _demo_mode() if demo is None else demo
    events: list[dict] = []
    lines: list[dict] = []
    notes: dict[str, str] = {}
    with db.get_conn() as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for fn in (_holdings, _plans, _ratings, _alerts):
            fn(conn, tables, tk, demo, events, lines)
        scan_trades = _scan_trades(conn, tk, demo)
    _add_trades(events, scan_trades + _live_trades(tk, demo, notes))
    upcoming = _earnings(tk, demo, events, notes)
    events.sort(key=lambda e: e["d"])
    counts: dict[str, int] = defaultdict(int)
    for x in events + lines:
        counts[x["layer"]] += 1
    return {"ticker": tk, "demo": demo, "events": events, "lines": lines, "counts": counts, "notes": notes,
            "next_earnings": upcoming}


def _holdings(conn, tables, tk, demo, events, lines) -> None:
    live = "" if demo else " AND demo=0"
    shares = cost = 0.0
    rows = [dict(r) for r in conn.execute("SELECT * FROM holdings WHERE ticker=? ORDER BY id", (tk,))]
    for h in rows:
        n, px = _num(h["shares"]), _num(h["cost_basis"])
        if not n or not px:
            continue
        shares, cost = shares + n, cost + n * px
        # a broker sync knows the cost but often not the date, and the sync date isn't a buy date
        _ev(events, h.get("bought_at"), "holdings", "buy", f"Bought {_qty(n)} at {_usd(px)}", "From your portfolio", px, "pos")
    if shares:
        lines.append({"layer": "holdings", "kind": "cost", "price": _sig(cost / shares), "label": "Your cost",
                      "text": f"Average cost of the {_qty(shares)} shares in your portfolio"})
    if "inv_lots" in tables:
        sold: dict[int, float] = defaultdict(float)
        if "inv_sales" in tables:
            for r in conn.execute(f"SELECT * FROM inv_sales WHERE ticker=?{live}", (tk,)):
                sold[r["lot_id"]] += r["shares"] or 0
                gain = r["gain"]
                _ev(events, r["date"], "holdings", "sell", f"Sold {_qty(r['shares'])} at {_usd(r['price'] or 0)}",
                    f"{'Gain' if gain >= 0 else 'Loss'} {_usd(abs(gain))}" if gain is not None else "", r["price"], "neg")
        n = c = 0.0
        for r in conn.execute(f"SELECT * FROM inv_lots WHERE ticker=?{live}", (tk,)):
            _ev(events, r["date"], "holdings", "buy", f"Bought {_qty(r['shares'])} at {_usd(r['price'])}",
                "From your long-term lots", r["price"], "pos")
            left = max(0.0, r["shares"] - sold[r["id"]])
            n, c = n + left, c + left * r["price"]
        if n > 1e-9:
            lines.append({"layer": "holdings", "kind": "cost", "price": _sig(c / n), "label": "Long-term cost",
                          "text": f"Average cost of the {_qty(n)} shares left in your long-term lots"})


_ACT = {"buy": "Planned a buy", "sell": "Planned a sell", "pass": "Passed on it", "watch": "Watch note"}


def _plans(conn, tables, tk, demo, events, lines) -> None:
    if "journal" in tables:
        live = "" if demo else " AND demo=0"
        for r in conn.execute(f"SELECT * FROM journal WHERE ticker=?{live} ORDER BY id", (tk,)):
            legs = [(k, _num(r[k])) for k in ("entry", "stop", "target")]
            text = " · ".join(f"{k} {_usd(v)}" for k, v in legs if v)
            if r["thesis"]:
                text += ("\n" if text else "") + r["thesis"][:180]
            _ev(events, r["created_at"], "plans", "plan", _ACT.get(r["action"], "Journal entry"), text, r["entry"])
            if r["closed_at"]:
                px = _num(r["exit_price"])
                _ev(events, r["closed_at"], "plans", "plan", "Closed the trade", f"Exit {_usd(px)}" if px else "", px)
            if r["status"] == "open" and r["action"] in ("buy", "sell"):
                for k, v in legs:
                    if v:
                        lines.append({"layer": "plans", "kind": k, "price": _sig(v), "label": f"Plan {k}",
                                      "text": f"{k.capitalize()} from your open plan of {_day(r['created_at'])}"})
    w = conn.execute("SELECT target_price FROM watchlist WHERE ticker=?", (tk,)).fetchone()
    if w and _num(w["target_price"]):
        lines.append({"layer": "plans", "kind": "watch", "price": _sig(w["target_price"]), "label": "Watch target",
                      "text": "The target price on your watchlist"})


def _live_scans(demo: bool) -> str:
    """SQL that keeps scans made on sample data off a live chart."""
    return "" if demo else (" AND NOT EXISTS (SELECT 1 FROM scans x WHERE x.id=s.scan_id AND json_valid(x.summary)"
                            " AND json_extract(x.summary, '$.used_demo')=1)")


def _ratings(conn, tables, tk, demo, events, lines) -> None:
    prev = None
    for r in conn.execute("SELECT s.ran_at, s.rating, s.score, s.price FROM signals s WHERE s.ticker=?"
                          f"{_live_scans(demo)} ORDER BY s.id", (tk,)):
        rating = r["rating"] or "Neutral"
        if rating == prev:
            continue
        score = f"Score {r['score']:.0f}" if r["score"] is not None else ""
        if prev is None:
            _ev(events, r["ran_at"], "ratings", "rating", f"First scanned, rated {rating}", score, r["price"])
        else:
            up = RANK.get(rating, 1) > RANK.get(prev, 1)
            _ev(events, r["ran_at"], "ratings", "rating", f"Rating {'up' if up else 'down'}: {prev} to {rating}", score,
                r["price"], "pos" if up else "neg")
        prev = rating


def _alerts(conn, tables, tk, demo, events, lines) -> None:
    for r in conn.execute("SELECT created_at, message, price FROM alerts_log WHERE ticker=? AND (COALESCE(demo,0)=0 OR ?) "
                          "ORDER BY id DESC LIMIT 100", (tk, int(demo))):
        _ev(events, r["created_at"], "alerts", "alert", "Alert fired", r["message"], r["price"], "amb")


def _scan_trades(conn, tk: str, demo: bool) -> list[dict]:
    out: list[dict] = []
    for r in conn.execute("SELECT json_extract(s.detail,'$.insider_trades') i, json_extract(s.detail,'$.congress_trades') c "
                          f"FROM signals s WHERE s.ticker=? AND json_valid(s.detail){_live_scans(demo)} "
                          "ORDER BY s.id DESC LIMIT 300", (tk,)):
        for raw, group in ((r["i"], "insider"), (r["c"], "congress")):
            try:
                rows = json.loads(raw or "[]")
            except ValueError:
                continue
            out += [{**t, "_g": group} for t in rows if isinstance(t, dict)]
    return out


def _live_trades(tk: str, demo: bool, notes: dict) -> list[dict]:
    if demo:
        from ..seed import demo_v2
        rows = demo_v2.ticker_extras(tk)["sec"].get("trades") or []
    else:
        from ..config import CONFIG
        if not CONFIG["extras"].get("sec_insiders"):
            notes["insiders"] = "SEC insider filings are switched off in Settings."
            return []
        from ..sources import sec
        try:
            rows = sec.insider_activity(tk).get("trades") or []      # cached for hours; /api/ticker asks first
        except Exception:
            rows = []
    return [{**t, "_g": "insider"} for t in rows]


def _add_trades(events: list, trades: list[dict]) -> None:
    seen = set()
    for t in trades:
        side = str(t.get("side") or "").lower()
        # the same filing shows up in many scans
        key = (t["_g"], str(t.get("date"))[:10], str(t.get("who")).lower(), side, str(t.get("amount_usd") or t.get("amount")))
        if side not in ("buy", "sell") or key in seen:
            continue
        seen.add(key)
        usd = _num(t.get("amount_usd"))
        amt = f"About ${usd:,.0f}" if usd else str(t.get("amount") or "")
        role = f" ({t['role']})" if t.get("role") else ""
        _ev(events, t.get("date"), "insiders", t["_g"], f"{t.get('who') or t['_g'].capitalize()}{role} {'bought' if side == 'buy' else 'sold'}",
            amt + (". Congress trades can be disclosed up to 45 days later." if t["_g"] == "congress" else ""),
            t.get("price"), "pos" if side == "buy" else "neg")


def _earnings(tk: str, demo: bool, events: list, notes: dict) -> dict | None:
    today = date.today().isoformat()
    nxt: dict | None = None
    if demo:
        from ..seed import demo_v2
        row = demo_v2.earnings_moves([{"ticker": tk, "date": today}])[0]
        past = row.get("history") or []
        up = next((r for r in demo_v2.EARNINGS if r["ticker"] == tk), None)
        if up and up["date"] >= today:
            nxt = {"d": up["date"], "when": up.get("when") or ""}
    else:
        from ..sources import earnings_moves, yahoo_plus
        try:
            past = earnings_moves.past_moves(tk).get("history") or []
        except Exception:
            past = []
        try:
            ts = yahoo_plus.fundamentals(tk).get("earnings_date")
            day = _day(datetime.fromtimestamp(float(ts), timezone.utc).isoformat()) if ts else None
        except Exception:
            day = None
        if day and day >= today:
            nxt = {"d": day, "when": ""}
        with db.get_conn() as conn:
            for r in conn.execute("SELECT * FROM earnings_snapshots WHERE ticker=?", (tk,)):
                if r["report_date"] >= today:
                    nxt = {"d": r["report_date"], "when": r["timing"] or "", "implied": r["implied_pct"]}
                elif not any(p.get("date") == r["report_date"] for p in past):
                    past = past + [{"date": r["report_date"], "move_pct": r["actual_pct"]}]
    for p in past:
        mv, su = p.get("move_pct"), p.get("surprise_pct")
        bits = [f"Moved {mv:+.1f}% from the close before to the close after" if mv is not None else "",
                f"EPS {'beat' if su > 0 else 'missed' if su < 0 else 'met'} estimates by {abs(su):.1f}%" if su else ""]
        _ev(events, p.get("date"), "earnings", "earnings", "Earnings report", ". ".join(b for b in bits if b))
    if not past:
        notes["earnings"] = "No past report dates are available for this ticker."
    return nxt
