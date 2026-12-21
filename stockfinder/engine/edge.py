"""Edge lab: do the signals have an edge, where, and when?

The report card answers "is it proven yet?" with one verdict. This module takes
the same past calls apart: does a higher score mean a better result, which
components carried information, in which markets, how fast the edge shows up and
fades, and whether a different exit would have helped.

Ground rules, shared with the report card:

* Calls are priced by ``report_card.price_call`` (next open for off-hours calls,
  SPY at the same moments) and thinned the same way: one position per ticker at
  a time, so no holding window is counted twice.
* Anything known about a call (market regime, indicators, streak) only uses data
  from sessions that had closed before it.
* Ranges come from resampling whole calendar weeks, and disappear below four
  blocks. Averages disappear below ``MIN_CELL`` calls.
* Every search over many options says how many it tried, and the exit lab picks
  its rule on older calls and reports it on newer ones.

Nothing here predicts anything, and nothing here places orders.
"""
from __future__ import annotations

import json
import math
import random
import statistics
import threading
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Callable, Iterable

from .. import cache, db
from . import market_calendar as mc
from . import report_card as rc
from . import ta
from .tuning import COMPONENTS, NEUTRAL_BACKFILL, _ranks

HORIZONS = (1, 5, 10, 20)
MIN_CELL = 10            # calls before an average is shown
MIN_RANK = 20            # calls before a rank correlation is shown
MIN_WEEK_N = 5           # calls in a week before that week gets its own rank correlation
MIN_WEEKS = 6            # weeks before the weekly rank correlations get a t-stat
BOOT = 400
FDR = 0.10
MAX_CALLS = 500          # newest calls sent to the explorer
TTL = 900

HOLDS = (2, 3, 5, 7, 10, 15, 20)
STOPS: tuple[tuple[str, str, float], ...] = (
    ("none", "No stop", 0), ("pct", "3% stop", 3), ("pct", "5% stop", 5), ("pct", "8% stop", 8),
    ("pct", "12% stop", 12), ("atr", "1 ATR stop", 1), ("atr", "2 ATR stop", 2), ("atr", "3 ATR stop", 3),
    ("trail", "5% trailing", 5), ("trail", "10% trailing", 10))
TARGETS = (0, 5, 10, 20)
MIN_TRAIN, MIN_TEST = 20, 15

COMP_LABEL = {"mention_volume": "Mention volume", "mention_velocity": "Mention velocity",
              "social_sentiment": "Social sentiment", "news_sentiment": "News sentiment",
              "price_momentum": "Price momentum", "smart_money": "Smart money"}
TECH_LABEL = {"rsi": "RSI", "vs_sma50": "Distance from 50-day average", "rs_3m": "3-month strength vs SPY",
              "trend": "Trend score", "vol30": "30-day volatility"}


# --------------------------------------------------------------- statistics --
def rank_corr(xs: list[float], ys: list[float]) -> float | None:
    """Spearman's rank correlation. None when either side never varies."""
    n = len(xs)
    if n < 3:
        return None
    a, b = _ranks(xs), _ranks(ys)
    m = (n + 1) / 2
    sab = sum((x - m) * (y - m) for x, y in zip(a, b))
    saa, sbb = sum((x - m) ** 2 for x in a), sum((y - m) ** 2 for y in b)
    return sab / math.sqrt(saa * sbb) if saa > 0 and sbb > 0 else None


def _betacf(a: float, b: float, x: float) -> float:
    tiny, c, d = 1e-300, 1.0, 1 - (a + b) * x / (a + 1)
    d = 1 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        for num in (m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)),
                    -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1))):
            d = 1 + num * d
            d = 1 / (d if abs(d) > tiny else tiny)
            c = 1 + num / c
            c = c if abs(c) > tiny else tiny
            h *= d * c
        if abs(d * c - 1) < 1e-12:
            break
    return h


def t_pvalue(t: float, df: int) -> float:
    """Two-sided p-value of Student's t (exact tails matter with only ~10 weeks)."""
    if df < 1:
        return 1.0
    x, a, b = df / (df + t * t), df / 2, 0.5
    if x >= 1:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1) / (a + b + 2):
        return min(1.0, front * _betacf(a, b, x) / a)
    return min(1.0, max(0.0, 1 - front * _betacf(b, a, 1 - x) / b))


def nw_t(xs: list[float], lag: int) -> float | None:
    """t-stat of a mean whose neighbours overlap (Newey-West). Never uses a
    smaller error than the plain one, since the correction is shaky on short series."""
    n = len(xs)
    if n < 3:
        return None
    m = statistics.fmean(xs)
    d = [x - m for x in xs]
    g0 = sum(x * x for x in d) / n
    var = g0 + 2 * sum((1 - k / (lag + 1)) * sum(d[i] * d[i - k] for i in range(k, n)) / n
                       for k in range(1, min(lag, n - 1) + 1))
    se = math.sqrt(max(var, g0) / (n - 1))
    return m / se if se > 1e-12 else None


def bh_survivors(ps: dict[Any, float | None], q: float = FDR) -> set:
    """Benjamini-Hochberg: which results survive after allowing for how many were tried."""
    known = sorted((p, k) for k, p in ps.items() if p is not None)
    cut = 0
    for i, (p, _) in enumerate(known, 1):
        if p <= q * i / len(known):
            cut = i
    return {k for _, k in known[:cut]}


def block_of(d: date, h: int) -> int:
    """Resampling block for a call made on day d and held h sessions: its calendar
    week, or a pair of weeks once windows are longer than two weeks."""
    return ((d.toordinal() - 1) // 7) // max(1, round(h / 10))


def _pick(sorted_xs: list[float], q: float) -> float:
    return sorted_xs[min(len(sorted_xs) - 1, max(0, int(q * len(sorted_xs))))]


def boot_diff(a: list[tuple[float, int]], b: list[tuple[float, int]], n_boot: int = BOOT,
              seed: int = rc.BOOT_SEED) -> tuple[float, float] | None:
    """90% range of mean(a) - mean(b), where items are (value, block). Blocks are
    drawn for both sides together: they lived through the same weeks."""
    by: dict[int, list[float]] = defaultdict(lambda: [0.0, 0, 0.0, 0])
    for off, side in ((0, a), (2, b)):
        for v, g in side:
            by[g][off] += v
            by[g][off + 1] += 1
    blocks = [by[g] for g in sorted(by)]
    if min(sum(b_[1] > 0 for b_ in blocks), sum(b_[3] > 0 for b_ in blocks)) < rc.MIN_BLOCKS:
        return None
    rng, out = random.Random(seed), []
    for _ in range(n_boot):
        s = [sum(col) for col in zip(*rng.choices(blocks, k=len(blocks)))]
        if s[1] and s[3]:
            out.append(s[0] / s[1] - s[2] / s[3])
    if len(out) < n_boot * 0.8:
        return None
    out.sort()
    return _pick(out, 0.05), _pick(out, 0.95)


def summ(xs: list[float], blocks: list[int], n_boot: int = BOOT, min_n: int = MIN_CELL) -> dict:
    """n, mean, 90% range and beat rate. Below min_n only n comes back."""
    n = len(xs)
    out: dict[str, Any] = {"n": n, "mean": None, "lo": None, "hi": None, "beat": None}
    if n < min_n:
        return out
    ci = rc.bootstrap_ci(xs, n_boot, groups=blocks)
    out.update(mean=round(statistics.fmean(xs), 3), beat=round(sum(x > 0 for x in xs) / n * 100, 1))
    if ci:
        out.update(lo=round(ci[0], 3), hi=round(ci[1], 3))
    return out


def partial_corrs(cols: list[list[float]], y: list[float]) -> list[float | None]:
    """Rank correlation of each column with y once the other columns are held
    constant, from the inverse of the rank-correlation matrix."""
    keep = [i for i, c in enumerate(cols) if len(set(c)) > 1]
    out: list[float | None] = [None] * len(cols)
    if len(y) < 10 * (len(keep) + 1) or len(set(y)) < 2:
        return out
    v = [cols[i] for i in keep] + [y]
    k = len(v)
    m = [[1.0 + 1e-6 if i == j else rank_corr(v[i], v[j]) or 0.0 for j in range(k)] +
         [1.0 if i == j else 0.0 for j in range(k)] for i in range(k)]
    for i in range(k):                                  # Gauss-Jordan with pivoting
        p = max(range(i, k), key=lambda r: abs(m[r][i]))
        if abs(m[p][i]) < 1e-9:
            return out
        m[i], m[p] = m[p], m[i]
        d = m[i][i]
        m[i] = [x / d for x in m[i]]
        for r in range(k):
            if r != i and m[r][i]:
                f = m[r][i]
                m[r] = [x - f * w for x, w in zip(m[r], m[i])]
    inv = [row[k:] for row in m]
    for pos, i in enumerate(keep):
        den = inv[pos][pos] * inv[-1][-1]
        out[i] = -inv[pos][-1] / math.sqrt(den) if den > 0 else None
    return out


# ------------------------------------------------------------- price history --
class Tape:
    """Completed daily candles for one ticker, looked up by date."""

    def __init__(self, bars: Iterable[dict] | None, now: datetime):
        self.days: list[date] = []
        self.bars: list[dict] = []
        for b in bars or []:
            try:
                d = date.fromisoformat(str(b["t"])[:10])
                o, c = float(b["o"]), float(b["c"])
                h, lo = float(b.get("h") or max(o, c)), float(b.get("l") or min(o, c))
            except (KeyError, TypeError, ValueError):
                continue
            if min(o, c, h, lo) <= 0 or rc._close_at(d) > now:       # today's candle isn't finished
                continue
            self.days.append(d)
            self.bars.append({"t": d.isoformat(), "o": o, "h": max(h, o, c), "l": min(lo, o, c), "c": c,
                              "v": b.get("v") or 0})
        self.at = {d: i for i, d in enumerate(self.days)}

    def get(self, d: date) -> dict | None:
        i = self.at.get(d)
        return None if i is None else self.bars[i]

    def before(self, d: date, inclusive: bool = False) -> int:
        """How many candles come before day d (or up to it)."""
        lo, hi = 0, len(self.days)
        while lo < hi:
            m = (lo + hi) // 2
            if self.days[m] < d or (inclusive and self.days[m] == d):
                lo = m + 1
            else:
                hi = m
        return lo


class Sessions:
    """Trading days by position, so "20 sessions later" is one addition."""

    def __init__(self, first: date, last: date):
        self.days = []
        d = first
        while d <= last:
            if mc.is_trading_day(d):
                self.days.append(d)
            d += timedelta(days=1)
        self.at = {d: i for i, d in enumerate(self.days)}

    def add(self, d: date, k: int) -> date | None:
        i = self.at.get(d)
        return self.days[i + k] if i is not None and 0 <= i + k < len(self.days) else None


def last_closed(dt: datetime) -> date:
    """The latest session that had closed by dt: what anyone could have known."""
    d = rc._et_day(dt)
    if mc.is_trading_day(d) and rc._close_at(d) <= dt:
        return d
    return mc.prev_trading_day(d)


def regimes(tape: Tape) -> dict[date, tuple[str | None, str | None]]:
    """SPY's state at each close, from that close and earlier ones only.

    Trend: above a rising 50-day average is up, below a falling one is down.
    Volatility: 20-day realised volatility against its own median over the past year."""
    c = [b["c"] for b in tape.bars]
    s50 = ta.sma(c, 50)
    rets = [0.0] + [math.log(b / a) for a, b in zip(c, c[1:])]
    vol: list[float | None] = [None if i < 20 else statistics.stdev(rets[i - 19:i + 1]) for i in range(len(c))]
    out = {}
    for i, d in enumerate(tape.days):
        trend = calm = None
        if i >= 69:
            up, rising = c[i] > s50[i], s50[i] > s50[i - 20]
            trend = "Uptrend" if up and rising else "Downtrend" if not up and not rising else "Mixed"
        past = [v for v in vol[max(0, i - 251):i + 1] if v is not None]
        if len(past) >= 60:
            calm = "Calm" if vol[i] <= statistics.median(past) else "Choppy"
        out[d] = (trend, calm)
    return out


def tech_at(tape: Tape, spy: Tape, day: date) -> dict | None:
    """The indicators the lab uses, as they stood at the close of ``day``."""
    k = tape.before(day, True)
    c = [b["c"] for b in tape.bars[max(0, k - 260):k]]
    if len(c) < 30 or (day - tape.days[k - 1]).days > 5:
        return None
    s50 = ta.sma(c[-80:], 50)
    out = {"rsi": ta.rsi(c[-150:])[-1], "vol30": ta.ann_vol(c), "trend": None, "rs_3m": None,
           "vs_sma50": (c[-1] / s50[-1] - 1) * 100 if s50[-1] else None}
    if len(c) >= 200:
        s200 = sum(c[-200:]) / 200
        votes = [1 if c[-1] > s50[-1] else -1, 1 if c[-1] > s200 else -1]
        if s50[-21] is not None:
            votes.append(1 if s50[-1] > s50[-21] else -1)
        out["trend"] = sum(votes)
    j = spy.before(day, True)
    mine, mkt = ta.change(c, 63), ta.change([b["c"] for b in spy.bars[max(0, j - 64):j]], 63)
    if mine is not None and mkt is not None:
        out["rs_3m"] = mine - mkt
    return out


# ------------------------------------------------------------------ the calls --
class Data:
    """Everything one analysis needs: stored signals, prices and settings.
    ``detail_fn(ids)`` loads the heavier per-signal fields only for calls that get used."""

    def __init__(self, rows: list[dict], bars: dict[str, list[dict]], now: datetime, horizon: int, cost: float,
                 detail_fn: Callable[[list[int]], dict[int, dict]], demo: bool = False):
        self.now, self.horizon, self.cost, self.demo, self.detail_fn = now, horizon, cost, demo, detail_fn
        self.bars = bars
        self.spy = Tape(bars.get("SPY"), now)
        self.tapes: dict[str, Tape] = {}
        self.books = rc.Books(rows, lambda tk: bars.get(tk) or [])
        self.spy_book = self.books.get("SPY")
        self.regime = regimes(self.spy)
        self._priced: dict[tuple[int, int], tuple[str, dict]] = {}
        self._detail: dict[int, dict] = {}
        self.by_tk: dict[str, list[dict]] = defaultdict(list)
        scan_days = set()
        for r in rows:
            dt, px = rc._parse(r.get("ran_at")), rc._num(r.get("price"))
            if not dt or not px or px <= 0:
                continue
            day = rc._et_day(dt)
            scan_days.add(day)
            self.by_tk[r["ticker"]].append({**r, "price": px, "_dt": dt, "_day": day,
                                            "_buy": r.get("rating") in rc.BUY_RATINGS})
        self._streaks(sorted(scan_days))
        first = min(scan_days, default=now.date())
        self.cal = Sessions(first - timedelta(days=10), max(now.date(), first) + timedelta(days=60))

    def _streaks(self, scan_days: list[date]) -> None:
        """Consecutive scan days a ticker had been rated Buy when each call was made."""
        prev_day = dict(zip(scan_days[1:], scan_days))
        for pts in self.by_tk.values():
            pts.sort(key=lambda r: r["_dt"])
            run: dict[date, int] = {}
            for r in pts:
                if r["_buy"]:
                    d, p = r["_day"], prev_day.get(r["_day"])
                    linked = p is not None and (d - p).days <= 4       # a longer hole means the app was off
                    run.setdefault(d, run.get(p, 0) + 1 if linked else 1)
                    r["_streak"] = run[d]

    def tape(self, tk: str) -> Tape:
        if tk not in self.tapes:
            self.tapes[tk] = Tape(self.bars.get(tk), self.now)
        return self.tapes[tk]

    def _price(self, r: dict, h: int) -> tuple[str, dict]:
        k = (r["id"], h)
        if k not in self._priced:
            self._priced[k] = rc.price_call(r["_dt"], r["price"], self.books.get(r["ticker"]), self.spy_book,
                                            h, self.now)
        return self._priced[k]

    def select(self, want: Callable[[dict], bool], h: int) -> dict:
        """Calls matching ``want``, held h sessions, one position per ticker at a time
        (the same walk as ``report_card.track_calls``)."""
        out, pending, unpriced = [], 0, 0
        for tk in sorted(self.by_tk):
            until = None
            for r in self.by_tk[tk]:
                if not want(r) or (until is not None and r["_dt"] < until):
                    continue
                target = rc._plan_target(r["_dt"], h)
                if target > self.now:
                    until, pending = target, pending + 1
                    continue
                st, info = self._price(r, h)
                if st != "ok":
                    until = info["target"]
                    pending, unpriced = pending + (st == "pending"), unpriced + (st != "pending")
                    continue
                until = info["exit_at"]
                exc = None if info["spy_pct"] is None else info["return_pct"] - info["spy_pct"]
                out.append({"id": r["id"], "ticker": tk, "row": r, "day": r["_day"], "h": h, "info": info,
                            "block": block_of(r["_day"], h), "ret": info["return_pct"], "exc": exc,
                            "net": None if exc is None else exc - self.cost})
        out.sort(key=lambda o: (o["row"]["_dt"], o["ticker"]))
        return {"calls": out, "pending": pending, "unpriced": unpriced,
                "no_spy": sum(o["exc"] is None for o in out)}

    def detail(self, obs: Iterable[dict]) -> None:
        """Attach what was known at the call: components, indicators, sector, regime."""
        obs = list(obs)
        need = sorted({o["id"] for o in obs} - self._detail.keys())
        if need:
            got = self.detail_fn(need)
            for i in need:
                self._detail[i] = _clean_detail(got.get(i) or {})
        for o in obs:
            d = self._detail[o["id"]]
            if "regime" not in d:
                seen = last_closed(o["row"]["_dt"])
                d["regime"] = self.regime.get(seen, (None, None))
                if not d["tech"]:
                    d["tech"] = tech_at(self.tape(o["ticker"]), self.spy, seen) or {}
            o["d"] = d

    def path(self, o: dict, k_max: int) -> list[tuple[dict, dict]] | None:
        """(ticker candle, SPY candle) for sessions 0..k_max from the entry day; None if any is missing."""
        e = rc._et_day(o["info"]["entry_at"])
        tape, out = self.tape(o["ticker"]), []
        for k in range(k_max + 1):
            d = self.cal.add(e, k)
            a, b = (tape.get(d), self.spy.get(d)) if d else (None, None)
            if not a or not b:
                return None
            out.append((a, b))
        return out


def _clean_detail(d: dict) -> dict:
    comps = dict(d.get("components") or {})
    if comps:
        comps = {**NEUTRAL_BACKFILL, **comps}
    comps = {c: rc._num(comps.get(c)) for c in COMPONENTS}
    q = d.get("quality") if isinstance(d.get("quality"), dict) else {}
    tech = d.get("tech") if isinstance(d.get("tech"), dict) else {}
    return {"components": comps if all(v is not None for v in comps.values()) else None,
            "tech": {k: rc._num(tech.get(k)) for k in TECH_LABEL} if tech else {},
            "sector": d.get("sector") or None, "market_cap": rc._num(d.get("market_cap")),
            "grade": q.get("grade") or None, "quality": rc._num(d.get("quality_score")),
            "mentions": rc._num(d.get("mentions"))}


def _buy(r: dict) -> bool:
    return r["_buy"] and not r.get("is_degen")


def _scored(r: dict) -> bool:
    return not r.get("is_degen") and rc._num(r.get("score")) is not None


# --------------------------------------------------------------- calibration --
def calibration(obs: list[dict], h: int) -> dict:
    """Score buckets against what happened next (excess return, before costs)."""
    obs = [o for o in obs if o["exc"] is not None]
    n = len(obs)
    k = 10 if n >= 200 else 5 if n >= 75 else 3 if n >= 36 else 0
    out: dict[str, Any] = {"h": h, "n": n, "buckets": [], "bucket_name": {10: "decile", 5: "fifth", 3: "third"}.get(k),
                           "ic": None, "monotonic": None, "weeks": [], "ic_mean": None, "ic_t": None, "ic_p": None,
                           "ic_weeks": 0, "spread": None, "need": max(0, 36 - n)}
    if n >= MIN_RANK:
        out["ic"] = rc._r(rank_corr([o["row"]["score"] for o in obs], [o["exc"] for o in obs]), 3)
    if k:
        ordered = sorted(obs, key=lambda o: o["row"]["score"])
        parts = [ordered[i * n // k:(i + 1) * n // k] for i in range(k)]
        for i, p in enumerate(parts):
            out["buckets"].append({"i": i + 1, "from": p[0]["row"]["score"], "to": p[-1]["row"]["score"],
                                   **summ([o["exc"] for o in p], [o["block"] for o in p])})
        out["monotonic"] = rc._r(rank_corr(list(range(k)), [statistics.fmean([o["exc"] for o in p]) for p in parts]), 2)
        top, bot = ([(o["exc"], o["block"]) for o in p] for p in (parts[-1], parts[0]))
        ci = boot_diff(top, bot)
        out["spread"] = {"mean": round(statistics.fmean([v for v, _ in top]) - statistics.fmean([v for v, _ in bot]), 3),
                         "lo": rc._r(ci and ci[0], 3), "hi": rc._r(ci and ci[1], 3)}
    out.update(weekly_ic(obs, lambda o: o["row"]["score"], h, series=True))
    return out


def weekly_ic(obs: list[dict], value: Callable[[dict], float | None], h: int, series: bool = False) -> dict:
    """Rank correlation within each week's calls, then the average of the weeks.
    Judging week by week keeps "everything went up that week" out of the answer."""
    by: dict[date, list[tuple[float, float]]] = defaultdict(list)
    for o in obs:
        v = value(o)
        if v is not None and o["exc"] is not None:
            by[o["day"] - timedelta(days=o["day"].weekday())].append((v, o["exc"]))
    weeks = [(w, rank_corr([a for a, _ in p], [b for _, b in p]), len(p))
             for w, p in sorted(by.items()) if len(p) >= MIN_WEEK_N]
    ics = [ic for _, ic, _ in weeks if ic is not None]
    out: dict[str, Any] = {"ic_weeks": len(ics), "ic_mean": None, "ic_t": None, "ic_p": None}
    if len(ics) >= MIN_WEEKS:
        t = nw_t(ics, max(0, math.ceil(h / 5) - 1))
        out["ic_mean"] = round(statistics.fmean(ics), 3)
        out["ic_t"] = rc._r(t)
        out["ic_p"] = None if t is None else round(t_pvalue(t, len(ics) - 1), 4)
    if series:
        out["weeks"] = [{"week": w.isoformat(), "ic": rc._r(ic, 3), "n": n} for w, ic, n in weeks]
    return out


# --------------------------------------------------------------- attribution --
def attribution(obs: list[dict], h: int) -> dict:
    """What each component and indicator said about the next h sessions."""
    obs = [o for o in obs if o["exc"] is not None]
    feats = [("comp", c, COMP_LABEL[c], lambda o, c=c: (o["d"]["components"] or {}).get(c)) for c in COMPONENTS]
    feats += [("tech", t, lab, lambda o, t=t: o["d"]["tech"].get(t)) for t, lab in TECH_LABEL.items()]
    rows = []
    for kind, key, label, val in feats:
        have = [(val(o), o) for o in obs]
        have = [(v, o) for v, o in have if v is not None]
        xs, n = [v for v, _ in have], len(have)
        r: dict[str, Any] = {"kind": kind, "key": key, "label": label, "n": n, "ic": None, "partial": None,
                             "low": None, "high": None, "spread": None, "spread_lo": None, "spread_hi": None,
                             "same_share": round(Counter(xs).most_common(1)[0][1] / n * 100) if n else None}
        r.update(weekly_ic([o for _, o in have], val, h))
        if n >= MIN_RANK:
            r["ic"] = rc._r(rank_corr(xs, [o["exc"] for _, o in have]), 3)
        if n >= 3 * MIN_CELL:
            s = sorted(xs)
            a, b = s[n // 3 - 1], s[-(n // 3)]
            low = [(o["exc"], o["block"]) for v, o in have if v <= a]
            high = [(o["exc"], o["block"]) for v, o in have if v >= b]
            if a < b and max(len(low), len(high)) <= 0.55 * n:      # mostly one value: thirds mean nothing
                ml, mh = (statistics.fmean([v for v, _ in p]) for p in (low, high))
                ci = boot_diff(high, low)
                r.update(low=round(ml, 3), high=round(mh, 3), spread=round(mh - ml, 3),
                         spread_lo=rc._r(ci and ci[0], 3), spread_hi=rc._r(ci and ci[1], 3))
        rows.append(r)
    full = [o for o in obs if o["d"]["components"]]
    cols = [[o["d"]["components"][c] for o in full] for c in COMPONENTS]
    for r, p in zip(rows, partial_corrs(cols, [o["exc"] for o in full])):
        r["partial"] = rc._r(p, 3)
    keep = bh_survivors({r["key"]: r["ic_p"] for r in rows})
    for r in rows:
        r["survives"] = None if r["ic_p"] is None else r["key"] in keep
    tests = sum(r["ic_p"] is not None for r in rows)
    corr = None
    if len(full) >= MIN_RANK:
        corr = [[1.0 if i == j else rc._r(rank_corr(cols[i], cols[j]), 2) for j in range(6)] for i in range(6)]
    pairs = sorted(((abs(corr[i][j]), corr[i][j], COMPONENTS[i], COMPONENTS[j]) for i in range(6) for j in range(i)
                    if corr[i][j] is not None), reverse=True) if corr else []
    return {"h": h, "n": len(obs), "rows": rows, "tests": tests, "by_luck": round(tests * FDR, 1),
            "nominal": sum((r["ic_p"] or 1) < FDR for r in rows), "corr": corr, "corr_n": len(full),
            "corr_labels": [COMP_LABEL[c] for c in COMPONENTS],
            "redundant": [{"a": COMP_LABEL[a], "b": COMP_LABEL[b], "r": v} for m, v, a, b in pairs if m >= 0.6]}


# -------------------------------------------------------------- conditioning --
def _cap(v: float | None) -> str | None:
    return None if not v else "Under $2B" if v < 2e9 else "$2-10B" if v < 1e10 else "$10-200B" if v < 2e11 else "Over $200B"


def _rsi_band(v: float | None) -> str | None:
    return None if v is None else "RSI under 40" if v < 40 else "RSI 40-60" if v < 60 else "RSI 60-70" if v < 70 else "RSI 70+"


def _trend_name(v: float | None) -> str | None:
    return None if v is None else "Stock in uptrend" if v >= 2 else "Stock in downtrend" if v <= -2 else "Stock mixed"


def _rs_name(v: float | None) -> str | None:
    return None if v is None else "Lagging SPY (3 mo)" if v < 0 else "Ahead of SPY (3 mo)"


def _streak_name(n: int | None) -> str | None:
    return None if not n else "Day 1" if n == 1 else "Day 2-4" if n < 5 else "Day 5+"


# id, label, glossary term, bucket order (None: by size), bucket function, needs its own thinning
DIMS: tuple[tuple, ...] = (
    ("trend", "Market trend", "regime", ("Uptrend", "Mixed", "Downtrend"), lambda o: o["d"]["regime"][0], False),
    ("vol", "Market volatility", "regime", ("Calm", "Choppy"), lambda o: o["d"]["regime"][1], False),
    ("rating", "Rating", "rating", ("Strong Buy", "Buy"), lambda o: o["row"]["rating"], False),
    ("streak", "Days in a row on the buy list", "signal_streak", ("Day 1", "Day 2-4", "Day 5+"), None, True),
    ("degen", "Degen flag", "degen", ("Not degen", "Degen"), None, True),
    ("hours", "Called", "extended_hours", ("Market hours", "Outside hours"),
     lambda o: "Outside hours" if o["info"]["entry_basis"].startswith("next_") else "Market hours", False),
    ("cap", "Company size", "market_cap", ("Over $200B", "$10-200B", "$2-10B", "Under $2B"),
     lambda o: _cap(o["d"]["market_cap"]), False),
    ("grade", "Quality grade", "quality_score", ("A", "B", "C", "D", "F"), lambda o: o["d"]["grade"], False),
    ("rsi", "RSI", "rsi", ("RSI under 40", "RSI 40-60", "RSI 60-70", "RSI 70+"),
     lambda o: _rsi_band(o["d"]["tech"].get("rsi")), False),
    ("stock_trend", "Stock's own trend", "momentum", ("Stock in uptrend", "Stock mixed", "Stock in downtrend"),
     lambda o: _trend_name(o["d"]["tech"].get("trend")), False),
    ("rs", "Relative strength", "relative_strength", ("Ahead of SPY (3 mo)", "Lagging SPY (3 mo)"),
     lambda o: _rs_name(o["d"]["tech"].get("rs_3m")), False),
    ("sector", "Sector", "sector_exposure", None, lambda o: o["d"]["sector"], False),
)


def conditioning(data: Data, buys: dict[int, list[dict]]) -> dict:
    """Average Buy call after costs, split by what the world looked like at the call."""
    # Streak and degen buckets are thinned on their own: thinning all buys together
    # keeps the first call of every run, which would leave "day 5+" almost empty.
    own: dict[tuple[str, str, int], list[dict]] = {}
    for h in HORIZONS:
        for name in ("Day 1", "Day 2-4", "Day 5+"):
            own["streak", name, h] = data.select(
                lambda r, name=name: _buy(r) and _streak_name(r.get("_streak")) == name, h)["calls"]
        own["degen", "Degen", h] = data.select(lambda r: r["_buy"] and bool(r.get("is_degen")), h)["calls"]
        own["degen", "Not degen", h] = buys[h]
    dims, tested, stands_out = [], 0, []
    for did, label, term, order, fn, separate in DIMS:
        groups: dict[str, dict[int, list]] = defaultdict(dict)
        missing = 0
        for h in HORIZONS:
            if separate:
                for name in order:
                    groups[name][h] = own[did, name, h]
            else:
                for o in buys[h]:
                    b = fn(o)
                    if b is None:
                        missing += h == data.horizon
                    else:
                        groups[b].setdefault(h, []).append(o)
        names = [n for n in order if n in groups] if order else sorted(
            groups, key=lambda g: -max((len(v) for v in groups[g].values()), default=0))[:11]
        rows = []
        for name in names:
            cells = {}
            for h in HORIZONS:
                mine = [(o["net"], o["block"]) for o in groups[name].get(h, []) if o["net"] is not None]
                rest = [(o["net"], o["block"]) for other in groups if other != name
                        for o in groups[other].get(h, []) if o["net"] is not None]
                c = summ([v for v, _ in mine], [b for _, b in mine])
                c.update(diff=None, diff_lo=None, diff_hi=None, differs=None)
                if c["mean"] is not None and len(rest) >= MIN_CELL:
                    c["diff"] = round(c["mean"] - statistics.fmean([v for v, _ in rest]), 3)
                    ci = boot_diff(mine, rest)
                    if ci:
                        c.update(diff_lo=round(ci[0], 3), diff_hi=round(ci[1], 3), differs=ci[0] > 0 or ci[1] < 0)
                        mirror = len(groups) == 2 and name != names[0]       # two buckets are one comparison
                        tested += not mirror
                        if c["differs"] and not mirror:
                            stands_out.append({"dim": label, "bucket": name, "h": h, "diff": c["diff"], "n": c["n"]})
                cells[str(h)] = c
            if any(c["n"] for c in cells.values()):
                rows.append({"label": name, "cells": cells})
        if rows:
            dims.append({"id": did, "label": label, "term": term, "rows": rows, "missing": missing})
    stands_out.sort(key=lambda x: -abs(x["diff"]))
    return {"dims": dims, "min_n": MIN_CELL, "tested": tested, "by_luck": round(tested * 0.10, 1),
            "stands_out": stands_out[:12], "n_stands_out": len(stands_out)}


# ------------------------------------------------------------- decay & delay --
def _with_paths(data: Data, want: Callable[[dict], bool], ks: Iterable[int], need: int) -> tuple[int, list[dict]]:
    """Calls with a complete path of K sessions, for the longest K that leaves ``need`` calls."""
    best: tuple[int, list[dict]] = (0, [])
    for k in ks:
        got = []
        for o in data.select(want, k)["calls"]:
            p = data.path(o, k)
            if p and o["info"]["spy_entry"]:
                got.append({**o, "path": p})
        if len(got) >= need:
            return k, got
        if len(got) > len(best[1]):
            best = (k, got)
    return best


def _excess_path(o: dict) -> list[float]:
    e, s = o["info"]["entry"], o["info"]["spy_entry"]
    return [((a["c"] / e) - (b["c"] / s)) * 100 for a, b in o["path"]]


def decay(data: Data) -> dict:
    """Average excess return at every close after a call, always for the same calls."""
    groups = [("buy", "All Buy calls", _buy), ("strong", "Strong Buy", lambda r: _buy(r) and r["rating"] == "Strong Buy"),
              ("plain", "Buy", lambda r: _buy(r) and r["rating"] == "Buy"),
              ("other", "Everything else", lambda r: _scored(r) and not r["_buy"])]
    k_max, _ = _with_paths(data, _buy, (20, 15, 10, 5), 25)
    k_max = k_max or 10
    out = []
    for gid, label, want in groups:
        _, calls = _with_paths(data, want, (k_max,), 1)
        g: dict[str, Any] = {"id": gid, "label": label, "n": len(calls), "days": [], "steps": []}
        if len(calls) >= MIN_CELL:
            paths = [_excess_path(o) for o in calls]
            for k in range(k_max + 1):
                s = summ([p[k] for p in paths], [block_of(o["day"], k_max) for o in calls])
                g["days"].append({"k": k, "mean": s["mean"], "lo": s["lo"], "hi": s["hi"]})
            for a in range(0, k_max, 5):                       # where new excess return was added
                s = summ([p[a + 5] - (p[a] if a else 0.0) for p in paths], [block_of(o["day"], 5) for o in calls])
                g["steps"].append({"from": a + 1 if a else 0, "to": a + 5, "mean": s["mean"], "lo": s["lo"], "hi": s["hi"]})
            clear = [d["k"] for d in g["days"] if d["lo"] is not None and d["lo"] > 0]
            g["first_clear"] = clear[0] if clear else None
            g["days_clear"] = len(clear)
            g["days_tested"] = sum(d["lo"] is not None for d in g["days"])
        out.append(g)
    return {"k_max": k_max, "groups": out, "min_n": MIN_CELL}


def delay(data: Data) -> dict:
    """What waiting costs: buy at the open 1-3 sessions late, sell on the same day."""
    h = data.horizon
    _, calls = _with_paths(data, _buy, (h,), 1)
    out: dict[str, Any] = {"h": h, "n": len(calls), "rows": []}
    if h < 5 or len(calls) < MIN_CELL:
        return out
    blocks = [block_of(o["day"], h) for o in calls]
    base: list[float] = []
    for late in range(4):
        xs = []
        for o in calls:
            a, b = o["path"][h]
            if late:
                e, s = o["path"][late][0]["o"], o["path"][late][1]["o"]
            else:
                e, s = o["info"]["entry"], o["info"]["spy_entry"]
            xs.append((a["c"] / e - b["c"] / s) * 100 - data.cost)
        base = base or xs
        cost = summ([x - y for x, y in zip(xs, base)], blocks)
        out["rows"].append({"late": late, **summ(xs, blocks), "change": cost["mean"] if late else None,
                            "change_lo": cost["lo"] if late else None, "change_hi": cost["hi"] if late else None})
    return out


# ------------------------------------------------------------------ exit lab --
def simulate(path: list[dict], entry: float, at_open: bool, hold: int, stop: float | None = None,
             target: float | None = None, trail_pct: float | None = None) -> tuple[int, float, str]:
    """Replay one long position on daily candles: (session it ended, price, why).

    Candles don't say what came first inside a day, so every doubt goes against
    the trade: a day touching both stop and target counts as the stop, a gap
    through the stop fills at the open, and a gap over the target still only
    earns the target. On the entry day of a mid-session buy only the close is
    used, because the day's high and low may have happened before it. A trailing
    stop follows the highest high up to the day before."""
    peak = entry
    for k in range(hold + 1):
        b = path[k]
        level, why = stop, "stop"
        if trail_pct:
            t = peak * (1 - trail_pct / 100)
            if level is None or t > level:
                level, why = t, "trail"
        if k == 0 and not at_open:
            if level is not None and b["c"] <= level:
                return 0, level, why
            if target is not None and b["c"] >= target:
                return 0, target, "target"
            peak = max(peak, b["c"])
            continue
        if level is not None:
            if k and b["o"] <= level:
                return k, b["o"], why + "_gap"
            if b["l"] <= level:
                return k, level, why
        if target is not None and b["h"] >= target:
            return k, target, "target"
        peak = max(peak, b["h"])
    return hold, path[hold]["c"], "time"


def run_rule(c: dict, hold: int, kind: str, amount: float, target_pct: float, cost: float) -> dict:
    """One prepared call under one exit rule, with SPY sold the same day."""
    e = c["entry"]
    stop = {"pct": e * (1 - amount / 100), "atr": e - amount * c["atr"]}.get(kind)
    if stop is not None and stop <= 0:
        stop = None
    k, px, why = simulate(c["bars"], e, c["at_open"], hold, stop, e * (1 + target_pct / 100) if target_pct else None,
                          amount if kind == "trail" else None)
    s = c["spy"][k]["o" if why.endswith("_gap") else "c"] / c["spy_entry"]
    return {"net": (px / e - s) * 100 - cost, "ret": (px / e - 1) * 100 - cost, "k": k, "why": why}


def exit_calls(data: Data, k: int | None = None) -> tuple[int, list[dict], int]:
    """(longest hold, prepared calls, calls left out for lack of an ATR). The hold
    limit is the longest that still leaves enough calls for an older/newer split."""
    out: tuple[int, list[dict], int] = (0, [], 0)
    for k_max in ([k] if k else (20, 15, 10)):
        got, no_atr = [], 0
        for o in _with_paths(data, _buy, (k_max,), 1)[1]:
            e_day = rc._et_day(o["info"]["entry_at"])
            tape = data.tape(o["ticker"])
            i = tape.before(e_day)
            a = ta.atr(tape.bars[max(0, i - 60):i])[-1] if i > 20 else None
            if not a:
                no_atr += 1
                continue
            got.append({"id": o["id"], "ticker": o["ticker"], "day": o["day"], "e_day": e_day, "atr": a,
                        "block": block_of(o["day"], k_max), "entry": o["info"]["entry"],
                        "spy_entry": o["info"]["spy_entry"], "at_open": o["info"]["entry_basis"] == "next_open",
                        "bars": [p[0] for p in o["path"]], "spy": [p[1] for p in o["path"]]})
        got = got[-800:]
        if len(got) > len(out[1]) or not out[0]:
            out = (k_max, got, no_atr)
        tr, te = split_calls(data, got, k_max)
        if len(tr) >= MIN_TRAIN and len(te) >= MIN_TEST:
            return k_max, got, no_atr
    return out


def split_calls(data: Data, calls: list[dict], k_max: int, frac: float = 0.6) -> tuple[list[int], list[int]]:
    """Positions of older and newer calls. Older calls still open when the newer
    period starts are dropped, or the same days would sit on both sides."""
    if len(calls) < 5:
        return [], []
    start = calls[min(len(calls) - 1, int(len(calls) * frac))]["e_day"]
    test = [i for i, c in enumerate(calls) if c["e_day"] >= start]
    train = [i for i, c in enumerate(calls) if (data.cal.add(c["e_day"], k_max) or start) < start]
    return train, test


def _rule_label(stop_label: str, target: float, hold: int) -> str:
    return f"{stop_label}, {f'{target:g}% target' if target else 'no target'}, sell after {hold} days"


def exits(data: Data) -> dict:
    """The exit grid, its older-vs-newer check, and how good the best cell looks by luck."""
    k_max, calls, no_atr = exit_calls(data)
    holds = [h for h in HOLDS if h <= k_max]
    out: dict[str, Any] = {"n": len(calls), "k_max": k_max, "holds": holds, "stops": [s[1] for s in STOPS],
                           "targets": list(TARGETS), "cost": data.cost, "no_atr": no_atr, "grid": None,
                           "holdout": None, "folds": [], "luck": None, "min_n": MIN_CELL, "baseline": None,
                           "need_train": MIN_TRAIN, "need_test": MIN_TEST, "train_n": 0, "test_n": 0}
    if len(calls) < MIN_CELL:
        return out
    blocks = [c["block"] for c in calls]
    rules = [(t, s, h) for t in TARGETS for s in range(len(STOPS)) for h in holds]
    net = {r: [run_rule(c, r[2], STOPS[r[1]][0], STOPS[r[1]][2], r[0], data.cost)["net"] for c in calls] for r in rules}
    base = (0, 0, min(holds, key=lambda h: abs(h - data.horizon)))
    label = lambda r: _rule_label(STOPS[r[1]][1], r[0], r[2])
    out["grid"] = {str(t): [[round(statistics.fmean(net[t, s, h]), 3) for h in holds] for s in range(len(STOPS))]
                   for t in TARGETS}
    out["baseline"] = {"label": label(base), "hold": base[2], **summ(net[base], blocks)}
    best = max(rules, key=lambda r: statistics.fmean(net[r]))
    out["best"] = {"label": label(best), "target": best[0], "stop": best[1], "hold": best[2], **summ(net[best], blocks)}

    def pick(train: list[int], test: list[int]) -> dict:
        m = lambda r, idx: statistics.fmean([net[r][i] for i in idx])
        tr = {r: m(r, train) for r in rules}
        te = {r: m(r, test) for r in rules}
        b = max(rules, key=tr.get)
        diff = [net[b][i] - net[base][i] for i in test]
        ci = summ(diff, [blocks[i] for i in test], min_n=MIN_TEST)
        return {"train_n": len(train), "test_n": len(test), "rule": label(b), "target": b[0], "stop": b[1], "hold": b[2],
                "in_sample": round(tr[b], 3), "out_sample": round(te[b], 3), "base_in": round(tr[base], 3),
                "base_out": round(te[base], 3), "vs_base": round(statistics.fmean(diff), 3),
                "vs_base_lo": ci["lo"], "vs_base_hi": ci["hi"],
                "beaten_by": sum(te[r] > te[b] for r in rules),
                "rank_carry": rc._r(rank_corr([tr[r] for r in rules], [te[r] for r in rules]), 2)}

    train, test = split_calls(data, calls, k_max)
    out["train_n"], out["test_n"], out["n_rules"] = len(train), len(test), len(rules)
    if len(train) >= MIN_TRAIN and len(test) >= MIN_TEST:
        out["holdout"] = pick(train, test)
        for f in (0.4, 0.6, 0.8):                    # anchored: always train on everything older
            tr, te = split_calls(data, calls, k_max, f)
            end = calls[min(len(calls) - 1, int(len(calls) * (f + 0.2)))]["e_day"] if f < 0.8 else None
            te = [i for i in te if end is None or calls[i]["e_day"] < end]
            if len(tr) >= MIN_TRAIN and len(te) >= MIN_TEST:
                out["folds"].append(pick(tr, te))
    out["luck"] = best_of_many([[a - b for a, b in zip(net[r], net[base])] for r in rules if r != base], blocks)
    return out


def best_of_many(diffs: list[list[float]], blocks: list[int], n_boot: int = 300) -> dict | None:
    """White's reality check. If no rule really beat the plain hold, how often
    would the best of them all still look at least this good?"""
    ids = sorted(set(blocks))
    if len(ids) < rc.MIN_BLOCKS or not diffs:
        return None
    pos = {b: i for i, b in enumerate(ids)}
    size = [0] * len(ids)
    for b in blocks:
        size[pos[b]] += 1
    means = [statistics.fmean(d) for d in diffs]
    sums = []
    for d, m in zip(diffs, means):                   # centred: the world where nothing helps
        s = [0.0] * len(ids)
        for x, b in zip(d, blocks):
            s[pos[b]] += x - m
        sums.append(s)
    rng, best, hits = random.Random(rc.BOOT_SEED), max(means), 0
    tops = []
    for _ in range(n_boot):
        w = [0] * len(ids)
        for i in rng.choices(range(len(ids)), k=len(ids)):
            w[i] += 1
        n = sum(a * b for a, b in zip(w, size))
        top = max(sum(a * b for a, b in zip(w, s)) for s in sums) / n
        tops.append(top)
        hits += top >= best
    tops.sort()
    return {"tried": len(diffs), "best_gain": round(best, 3), "typical_luck": round(tops[len(tops) // 2], 3),
            "p": round((hits + 1) / (n_boot + 1), 3)}


def one_exit(data: Data, hold: int, kind: str, amount: float, target: float) -> dict:
    """A rule of your own, judged on the same calls as the grid."""
    k_max, calls, _ = exit_calls(data)
    out: dict[str, Any] = {"n": len(calls), "k_max": k_max, "hold": min(hold, k_max or hold)}
    if len(calls) < MIN_CELL:
        return out
    hold = out["hold"]
    res = [run_rule(c, hold, kind, amount, target, data.cost) for c in calls]
    base = [run_rule(c, min(data.horizon, k_max), "none", 0, 0, data.cost)["net"] for c in calls]
    blocks = [c["block"] for c in calls]
    why = Counter(r["why"].replace("_gap", "") for r in res)
    rets = sorted(r["ret"] for r in res)
    train, test = split_calls(data, calls, k_max)
    part = lambda idx, need: round(statistics.fmean([res[i]["net"] for i in idx]), 3) if len(idx) >= need else None
    gain = summ([r["net"] - b for r, b in zip(res, base)], blocks)
    return {**out, **summ([r["net"] for r in res], blocks), "why": dict(why),
            "gaps": sum(r["why"].endswith("_gap") for r in res),
            "avg_days": round(statistics.fmean([r["k"] for r in res]), 1), "win_rate": round(sum(x > 0 for x in rets) / len(rets) * 100, 1),
            "worst": round(rets[0], 2), "best": round(rets[-1], 2), "p10": round(_pick(rets, 0.1), 2),
            "vs_base": gain["mean"], "vs_base_lo": gain["lo"], "vs_base_hi": gain["hi"],
            "older": part(train, MIN_TRAIN), "newer": part(test, MIN_TEST), "train_n": len(train), "test_n": len(test)}


# ------------------------------------------------------------- call explorer --
def excursion(path: list[dict | None], entry: float, at_open: bool, exit_px: float,
              exit_when: str = "mid") -> tuple[float, float, int]:
    """(best price, worst price, session of the best) while a long position was held.

    Only prices that certainly happened while it was open count: the entry day of
    a mid-session buy gives just its close, and the exit day just its open and the
    exit itself unless the exit was at the close. So both ends are lower bounds."""
    hi = lo = entry
    best_k, last = 0, len(path) - 1
    for k, b in enumerate(path):
        if k == last and exit_when != "close":
            seen = [exit_px] + ([b["o"]] if b and k and exit_when == "mid" else [])
        elif b is None:
            seen = [exit_px]
        elif k == 0 and not at_open:
            seen = [b["c"]]
        else:
            seen = [b["h"], b["l"]]
        if max(seen) > hi:
            hi, best_k = max(seen), k
        lo = min(lo, *seen)
    return hi, lo, best_k


def explorer(data: Data) -> dict:
    """Every judged Buy call at the report card's holding period, and what the best and worst shared."""
    h = data.horizon
    main = data.select(_buy, h)
    degen = data.select(lambda r: r["_buy"] and bool(r.get("is_degen")), h)
    calls = main["calls"] + degen["calls"]
    data.detail(calls)
    out = []
    for o in calls:
        i, d, r = o["info"], o["d"], o["row"]
        p = data.path(o, h - 1)
        mfe = mae = peak = None
        line: list[float] = []
        if p:
            e_day = rc._et_day(i["entry_at"])
            candles = [a for a, _ in p] + [data.tape(o["ticker"]).get(data.cal.add(e_day, h))]      # the exit day may still be trading
            hi, lo, peak = excursion(candles, i["entry"], i["entry_basis"] == "next_open", i["exit"],
                                     i["exit_source"] if i["exit_source"] in ("open", "close") else "mid")
            mfe, mae = (hi / i["entry"] - 1) * 100, (lo / i["entry"] - 1) * 100
            line = [round((a["c"] / i["entry"] - 1) * 100, 2) for a, _ in p] + [round(o["ret"], 2)]
        out.append({"id": o["id"], "ticker": o["ticker"], "rating": r["rating"], "score": rc._r(r.get("score"), 1),
                    "called_at": r["_dt"].isoformat(), "exit_at": i["exit_at"].isoformat(), "basis": i["entry_basis"],
                    "entry": round(i["entry"], 4), "exit": round(i["exit"], 4), "ret": round(o["ret"] - data.cost, 2),
                    "exc": rc._r(o["net"], 2), "mfe": rc._r(mfe, 2), "mae": rc._r(mae, 2), "peak_day": peak,
                    "line": line, "degen": bool(r.get("is_degen")), "streak": r.get("_streak"), "sector": d["sector"],
                    "market_cap": d["market_cap"], "grade": d["grade"], "trend": d["regime"][0], "vol": d["regime"][1],
                    "rsi": rc._r(d["tech"].get("rsi"), 0), "rs_3m": rc._r(d["tech"].get("rs_3m"), 1),
                    "components": d["components"]})
    out.sort(key=lambda c: c["called_at"], reverse=True)
    judged = [o for o in main["calls"] if o["net"] is not None]
    return {"h": h, "cost": data.cost, "total": len(out), "calls": out[:MAX_CALLS], "pending": main["pending"],
            "unpriced": main["unpriced"], "extremes": extremes(judged)}


def extremes(obs: list[dict]) -> dict | None:
    """Best fifth against worst fifth: what was different about them at the call."""
    k = len(obs) // 5
    if k < 8:
        return None
    s = sorted(obs, key=lambda o: o["net"])
    worst, best = s[:k], s[-k:]
    num = [("Score", lambda o: rc._num(o["row"].get("score")))]
    num += [(COMP_LABEL[c], lambda o, c=c: (o["d"]["components"] or {}).get(c)) for c in COMPONENTS]
    num += [(lab, lambda o, t=t: o["d"]["tech"].get(t)) for t, lab in TECH_LABEL.items()]
    rows = []
    for label, fn in num:
        a, b = ([v for v in map(fn, g) if v is not None] for g in (best, worst))
        if len(a) < 8 or len(b) < 8:
            continue
        gap = sum((x > y) - (x < y) for x in a for y in b) / (len(a) * len(b))       # Cliff's delta
        rows.append({"label": label, "best": round(statistics.median(a), 2), "worst": round(statistics.median(b), 2),
                     "gap": round(gap, 2)})
    rows.sort(key=lambda r: -abs(r["gap"]))
    return {"k": k, "best_avg": round(statistics.fmean([o["net"] for o in best]), 2),
            "worst_avg": round(statistics.fmean([o["net"] for o in worst]), 2), "rows": rows}


# ------------------------------------------------------------------- answers --
def _rng(c: dict) -> str:
    return f"90% range {c['lo']:+.2f}% to {c['hi']:+.2f}%" if c.get("lo") is not None else "too few weeks for a range"


def answers(st: dict, h: int) -> list[dict]:
    """The page in four sentences. Each one stays silent rather than guess."""
    out = []
    b = st["overall"][str(h)] if str(h) in st["overall"] else st["overall"]["10"]
    if b["mean"] is None:
        out.append({"q": "Is there an edge?", "tone": "mutc", "a": f"Too early to say: {b['n']} judged Buy calls, {MIN_CELL} needed for an average."})
    else:
        tone = "mutc" if b["lo"] is None or b["lo"] <= 0 <= b["hi"] else "pos" if b["lo"] > 0 else "neg"
        word = {"pos": "Probably.", "neg": "No, the calls lagged SPY.", "mutc": "Not shown yet."}[tone]
        out.append({"q": "Is there an edge?", "tone": tone,
                    "a": f"{word} The average Buy call did {b['mean']:+.2f}% against SPY after costs ({_rng(b)}, {b['n']} calls)."})
    c = st["calibration"][str(h)] if str(h) in st["calibration"] else st["calibration"]["10"]
    if c["ic_t"] is None:
        out.append({"q": "Do higher scores do better?", "tone": "mutc", "a": f"Needs {MIN_WEEKS} weeks with {MIN_WEEK_N}+ scored calls each (have {c['ic_weeks']})."})
    else:
        sure = (c["ic_p"] or 1) < FDR
        out.append({"q": "Do higher scores do better?", "tone": ("pos" if c["ic_mean"] > 0 else "neg") if sure else "mutc",
                    "a": f"{'Yes' if sure and c['ic_mean'] > 0 else 'The other way round' if sure else 'Not clearly'}: "
                         f"average weekly rank correlation {c['ic_mean']:+.2f} over {c['ic_weeks']} weeks (t {c['ic_t']:+.1f})."})
    k = st["conditions"]
    if not k["tested"]:
        out.append({"q": "Where is it strongest?", "tone": "mutc", "a": "Not enough calls in any split to compare yet."})
    else:
        top = k["stands_out"][0] if k["stands_out"] else None
        luck = k["n_stands_out"] <= k["by_luck"] * 1.5
        a = f"{k['n_stands_out']} of {k['tested']} splits differ from the rest; about {k['by_luck']:g} would by luck alone."
        if top and not luck:
            a += f" Largest: {top['dim'].lower()}, {top['bucket'].lower()} ({top['diff']:+.1f} points at {top['h']} days, {top['n']} calls)."
        out.append({"q": "Where is it strongest?", "tone": "mutc" if luck else "amb", "a": a})
    g = st["decay"]["groups"][0]
    if g["days"]:
        f, k_max, enough = g.get("first_clear"), st["decay"]["k_max"], g["days_clear"] > max(2, 0.15 * g["days_tested"])
        if f is None:
            a = f"On no day out of {k_max} does the range clear zero ({g['n']} calls)."
        elif not enough:
            a = f"The range clears zero on only {g['days_clear']} of {g['days_tested']} days, which luck alone could do ({g['n']} calls)."
        else:
            a = f"The range first clears zero {'on the call day' if f == 0 else f'at day {f}'}, and does so on {g['days_clear']} of {g['days_tested']} days ({g['n']} calls)."
        out.append({"q": "When does it show up?", "tone": "pos" if enough else "mutc", "a": a})
    else:
        out.append({"q": "When does it show up?", "tone": "mutc", "a": f"Needs {MIN_CELL} calls with a complete price path (have {g['n']})."})
    return out


def study(data: Data) -> dict:
    scored = {h: data.select(_scored, h) for h in HORIZONS}
    sel = {h: data.select(_buy, h) for h in HORIZONS}
    buys = {h: s["calls"] for h, s in sel.items()}
    for h in HORIZONS:
        data.detail(scored[h]["calls"])
        data.detail(buys[h])
    net = lambda h: [o for o in buys[h] if o["net"] is not None]
    out = {"generated_at": data.now.isoformat(), "demo": data.demo, "horizons": list(HORIZONS), "horizon": data.horizon,
           "cost": data.cost, "min_n": MIN_CELL, "signals": sum(len(v) for v in data.by_tk.values()),
           "coverage": {str(h): {"scored": len(scored[h]["calls"]), "buys": len(buys[h]), "pending": sel[h]["pending"],
                                 "unpriced": sel[h]["unpriced"], "no_spy": sel[h]["no_spy"]} for h in HORIZONS},
           "overall": {str(h): summ([o["net"] for o in net(h)], [o["block"] for o in net(h)], 1000) for h in HORIZONS},
           "calibration": {str(h): calibration(scored[h]["calls"], h) for h in HORIZONS},
           "attribution": {str(h): attribution(scored[h]["calls"], h) for h in HORIZONS},
           "conditions": conditioning(data, buys), "decay": decay(data), "delay": delay(data)}
    out["answers"] = answers(out, data.horizon)
    return out


# --------------------------------------------------------------------- inputs --
def _db_details(ids: list[int]) -> dict[int, dict]:
    out: dict[int, dict] = {}
    with db.get_conn() as conn:
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            for r in conn.execute(f"SELECT id, detail FROM signals WHERE id IN ({','.join('?' * len(part))})", part):
                try:
                    d = json.loads(r["detail"] or "{}")
                    out[r["id"]] = d if isinstance(d, dict) else {}
                except ValueError:
                    pass
    return out


def load(demo: bool, now: datetime | None = None) -> Data:
    now = now or rc._now()
    cfg = rc._cfg()
    h, cost = int(cfg["horizon_days"]), float(cfg["cost_pct"])
    if demo:
        rows, bars, details = demo_data(now)
        return Data(rows, bars, now, h, cost, lambda ids: {i: details[i] for i in ids}, demo=True)
    from . import bars as bars_engine
    rows = rc._signal_rows()
    first: dict[str, datetime] = {}
    for r in rows:
        dt = rc._parse(r["ran_at"])
        if dt and (r["ticker"] not in first or dt < first[r["ticker"]]):
            first[r["ticker"]] = dt
    # a year covers most names; older calls need more so their indicators have a run-up
    old = [t for t, dt in first.items() if (now - dt).days > 200]
    got = bars_engine.many([t for t in first if t not in set(old)], "1y", demo=False)
    got.update(bars_engine.many(old, "2y", demo=False))
    got.update(bars_engine.many(["SPY"], "2y", demo=False))
    return Data(rows, got, now, h, cost, _db_details)


_SECTOR = {**dict.fromkeys(("NVDA", "AMD", "AVGO", "MU", "ARM", "AAPL", "MSFT", "CRM", "PLTR", "CRWD", "PANW", "SHOP"), "Technology"),
           **dict.fromkeys(("GOOGL", "META", "NFLX"), "Communication Services"),
           **dict.fromkeys(("AMZN", "TSLA", "UBER", "DKNG", "ABNB"), "Consumer Cyclical"),
           **dict.fromkeys(("KO", "PEP", "COST"), "Consumer Defensive"),
           **dict.fromkeys(("SOFI", "HOOD", "COIN"), "Financial Services"), "RKLB": "Industrials", "LLY": "Healthcare"}
_CAP = {"SOFI": 1.6e10, "HOOD": 9e10, "COIN": 7e10, "RKLB": 2e10, "DKNG": 1.8e10, "ABNB": 8e10, "UBER": 1.6e11,
        "PLTR": 1.4e11, "CRWD": 1.1e11, "PANW": 1.2e11, "MU": 1.3e11, "ARM": 1.5e11, "SHOP": 1.4e11}


def demo_data(now: datetime) -> tuple[list[dict], dict[str, list[dict]], dict[int, dict]]:
    """The report card's demo calls plus what it doesn't need: ratings below Buy,
    repeat days, highs and lows, earlier history and made-up components. The
    momentum component is given a small real link to what followed so the page has
    something to find; most others are noise. In memory only, never stored."""
    horizon = int(rc._cfg()["horizon_days"])
    calls, bars, spy = rc.demo_history(now, horizon)
    rng = random.Random(31)
    bars = {**bars, "SPY": spy}
    first = date.fromisoformat(spy[0]["t"])
    back = [first]
    while len(back) < 300:
        back.append(mc.prev_trading_day(back[-1]))
    old_days = back[1:]
    mkt = [rng.gauss(0.0008 if i > 40 else -0.004, 0.0078) for i in range(len(old_days))]
    out: dict[str, list[dict]] = {}
    for tk, bs in sorted(bars.items()):
        r = random.Random(f"edge-{tk}")
        vol, beta = (0.0, 1.0) if tk == "SPY" else (r.uniform(0.012, 0.022), r.uniform(0.8, 1.4))
        px, older = bs[0]["o"], []
        for d, m in zip(old_days, mkt):                       # walk backwards from the first candle
            c = px
            px = c / (1 + beta * m + r.gauss(0.0002, vol))
            older.append({"t": d.isoformat(), "o": round(px * (1 + r.gauss(0, 0.002)), 4), "c": round(c, 4)})
        full = older[::-1] + bs
        rr = 0.004 if tk == "SPY" else 0.009
        out[tk] = [{**b, "h": round(max(b["o"], b["c"]) * (1 + abs(r.gauss(0, rr))), 4),
                    "l": round(min(b["o"], b["c"]) * (1 - abs(r.gauss(0, rr))), 4), "v": 1e6} for b in full]
    rows = [dict(c) for c in calls]
    days = [date.fromisoformat(b["t"]) for b in spy]
    names = sorted(t for t in out if t != "SPY")
    at = {t: {b["t"]: b for b in bs} for t, bs in out.items()}

    def add(tk: str, d: date, rating: str, score: float, degen: int = 0) -> None:
        b = at[tk][d.isoformat()]
        f = rng.uniform(0.1, 0.9)
        t = rc._open_at(d) + (rc._close_at(d) - rc._open_at(d)) * f
        if t <= now:
            rows.append({"ran_at": t.isoformat(), "ticker": tk, "rating": rating, "score": round(score, 1),
                         "price": round(b["o"] + (b["c"] - b["o"]) * f, 2), "is_degen": degen})

    # names that stay on the buy list: only inside a window that's already open,
    # so the report card's own calls stay exactly the same
    judged = rc.track_calls(calls, horizon, now, lambda tk: rc.PriceBook(bars.get(tk)), rc.PriceBook(spy))["calls"]
    for c in judged:
        d = rc._et_day(rc._parse(c["entry_at"]))
        for _ in range(rng.choice((0, 0, 2, 4, 7, 8)) if horizon >= 10 else 0):
            d = mc.next_trading_day(d)
            if d in days:
                add(c["ticker"], d, "Buy", rng.uniform(62, 84))
    for d in days:
        for _ in range(rng.choice((4, 5, 6))):
            s = rng.triangular(18, 61, 48)
            add(rng.choice(names), d, "Watch" if s >= 50 else "Neutral" if s >= 30 else "Avoid", s)
        if rng.random() < 0.45:
            add(rng.choice(("COIN", "DKNG", "HOOD", "RKLB", "SOFI")), d, "Buy", rng.uniform(62, 80), 1)
    details = {}
    for i, r in enumerate(rows, 1):
        r["id"] = i
        e, _ = rc.entry_day(rc._parse(r["ran_at"]))
        try:
            j = days.index(e)
        except ValueError:
            j = len(days)
        z = 0.0
        if j + horizon < len(days):
            a, b = days[j].isoformat(), days[j + horizon].isoformat()
            z = (at[r["ticker"]][b]["c"] / at[r["ticker"]][a]["o"] - at["SPY"][b]["c"] / at["SPY"][a]["o"]) / 0.07
        vol = rng.random()
        comps = {"mention_volume": vol, "mention_velocity": 0.55 * vol + 0.45 * rng.random(),
                 "social_sentiment": 0.5 + rng.gauss(0, 0.14), "news_sentiment": 0.5 + 0.03 * z + rng.gauss(0, 0.15),
                 "price_momentum": 0.5 + 0.075 * z + rng.gauss(0, 0.17),
                 "smart_money": 0.5 if rng.random() < 0.7 else rng.uniform(0.2, 0.9)}
        shift = (r["score"] / 100 - statistics.fmean(comps.values())) * 0.5
        details[i] = {"components": {k: round(min(1.0, max(0.0, v + (0 if k == "smart_money" else shift))), 3) for k, v in comps.items()},
                      "sector": _SECTOR.get(r["ticker"]), "market_cap": _CAP.get(r["ticker"], 6e11),
                      "quality": {"grade": "ABBCCD"[sum(map(ord, r["ticker"])) % 6]}, "quality_score": None}
    return rows, out, details


# ---------------------------------------------------------------------- cache --
_build_lock = threading.Lock()
_data: dict[str, tuple[float, Data]] = {}
_errors: dict[str, str] = {}


def _key(part: str) -> str:
    return ("demo:" if rc._demo_mode() else "live:") + "edge:" + part


def _get_data(demo: bool) -> Data:
    """Prices and signals are shared by the three analyses for a few minutes."""
    import time
    k = "demo" if demo else "live"
    with _build_lock:
        hit = _data.get(k)
        if not hit or time.time() - hit[0] > TTL:
            _data[k] = hit = (time.time(), load(demo))
        return hit[1]


_PARTS: dict[str, Callable[[Data], dict]] = {"study": study, "exits": exits, "calls": explorer}


def get_part(part: str, wait: float = 6.0) -> dict:
    """A finished analysis, or {"building": true} when the first one takes a while
    (live, it may need a year of prices for every ticker ever called)."""
    key, demo = _key(part), rc._demo_mode()

    def build() -> dict:
        d = _get_data(demo)
        with _work_lock:
            return _PARTS[part](d)
    with cache._lock:
        ready = key in cache._mem
    if ready:
        return cache.get(key, TTL, build)
    with cache._lock:
        busy = key in cache._inflight
        if not busy:
            cache._inflight.add(key)
    if busy:
        return {"building": True}
    done = threading.Event()

    def run() -> None:
        try:
            _errors.pop(key, None)
            cache._refresh(key, build, False)
        except Exception as e:
            _errors[key] = type(e).__name__
        finally:
            done.set()
    threading.Thread(target=run, daemon=True, name=key).start()
    if not done.wait(wait):
        return {"building": True}
    if key in _errors:
        return {"error": f"The analysis stopped on a problem ({_errors[key]}). Try again after the next scan."}
    with cache._lock:
        return cache._mem[key][1]


_work_lock = threading.Lock()      # Data memoises prices as it goes; one analysis at a time


def custom_exit(hold: int, kind: str, amount: float, target: float) -> dict:
    d = _get_data(rc._demo_mode())
    with _work_lock:
        return one_exit(d, hold, kind, amount, target)


def on_scan(result: dict) -> None:
    """New scan: finished analyses go stale and refresh on the next visit."""
    _data.clear()
    cache.invalidate(_key(""))
