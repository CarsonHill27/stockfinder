"""Market lab: the numbers behind the Dashboard, Market map, Compare and Crypto pages.

Regime     ten readings grouped into seven pillars, each voting -1 / 0 / +1, blended
           into a -100..100 score with a daily history. Nothing is fitted to returns;
           the weights and cut-offs below are judgement calls you can read and change.
RRG        relative rotation of sectors against SPY (an open approximation of the
           JdK RS-Ratio / RS-Momentum idea, see `rrg`).
Attribution  splits a move into market, sector and stock-specific parts using betas
           measured on the days *before* the move.
Compare / crypto  return, risk and correlation statistics on shared trading days.

Every series value at date t only uses data up to t, so the history has no lookahead.
Prices come from engine/bars.py (price returns, no dividends).
"""
from __future__ import annotations

import bisect
import calendar
import math
import re
import threading
import time
import zlib
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from .. import cache, db
from . import bars, ta

Col = list[float | None]

SECTORS = [("XLK", "Tech", "Technology"), ("XLC", "Comms", "Communication Services"),
           ("XLY", "Discretionary", "Consumer Cyclical"), ("XLF", "Financials", "Financial Services"),
           ("XLV", "Health", "Healthcare"), ("XLI", "Industrials", "Industrials"),
           ("XLE", "Energy", "Energy"), ("XLB", "Materials", "Basic Materials"),
           ("XLU", "Utilities", "Utilities"), ("XLP", "Staples", "Consumer Defensive"),
           ("XLRE", "Real estate", "Real Estate")]
THEMES = [("SMH", "Semis"), ("IWM", "Small caps"), ("ARKK", "Spec growth"), ("IBIT", "Bitcoin ETF")]
SECTOR_ETFS = [s for s, _, _ in SECTORS]
ETF_OF = {name: etf for etf, _, name in SECTORS}
LABEL_OF = {**{e: l for e, l, _ in SECTORS}, **dict(THEMES)}
SEMIS = {"NVDA", "AMD", "INTC", "AVGO", "TSM", "MU", "QCOM", "TXN", "AMAT", "LRCX", "KLAC", "ASML", "MRVL",
         "ADI", "NXPI", "ON", "MCHP", "ARM", "SMCI"}
CRYPTO_STOCKS = ["COIN", "MSTR", "MARA", "RIOT", "CLSK", "HOOD", "IBIT", "HUT", "CIFR", "WULF", "BITF", "IREN"]
MACRO = ["^VIX", "^TNX", "DX-Y.NYB", "HYG", "LQD", "IEF"]
UNIVERSE = ["SPY"] + SECTOR_ETFS + [s for s, _ in THEMES] + MACRO      # 22 symbols, one fetch each

YEAR = 252
MONTH = 21


class LabError(ValueError):
    """Bad user input; the message is shown as-is."""


def _demo() -> bool:
    try:
        from stockfinder import server
        return bool(server.DEMO_MODE)
    except Exception:
        return False


def _k(name: str, demo: bool) -> str:
    return ("demo:" if demo else "live:") + "mk:" + name


def _r(x: float | None, d: int = 2) -> float | None:
    return None if x is None or not math.isfinite(x) else round(x, d)


# ============================================================ building blocks ==
def align(series: dict[str, list[dict]], anchor: str = "SPY", max_gap: int = 5) -> tuple[list[str], dict[str, Col]]:
    """Closes of every series on the anchor's trading days. A missing day repeats the
    last close for up to `max_gap` days (bond and FX holidays differ), then goes None."""
    dates = [b["t"] for b in series.get(anchor) or []]
    out: dict[str, Col] = {}
    for tk, bs in series.items():
        col: Col = []
        j, last, age = 0, None, 0
        for d in dates:
            fresh = False
            while j < len(bs) and bs[j]["t"] <= d:
                last, fresh = bs[j]["c"], True
                j += 1
            age = 0 if fresh else age + 1
            col.append(last if last is not None and age <= max_gap else None)
        out[tk] = col
    return dates, out


def rolling_mean(xs: Col, n: int) -> Col:
    out: Col = [None] * len(xs)
    run, have = 0.0, 0
    for i, x in enumerate(xs):
        if x is not None:
            run += x
            have += 1
        if i >= n and xs[i - n] is not None:
            run -= xs[i - n]
            have -= 1
        if have == n:
            out[i] = run / n
    return out


def lag_change(xs: Col, n: int, pct: bool = True) -> Col:
    """Change over n bars, in % or in points."""
    out: Col = [None] * len(xs)
    for i in range(n, len(xs)):
        a, b = xs[i - n], xs[i]
        if a is None or b is None or (pct and not a):
            continue
        out[i] = (b / a - 1) * 100 if pct else b - a
    return out


def distance(xs: Col, ref: Col) -> Col:
    return [None if x is None or not m else (x / m - 1) * 100 for x, m in zip(xs, ref)]


def ratio(a: Col, b: Col) -> Col:
    return [None if x is None or not y else x / y for x, y in zip(a, b)]


def rolling_vol(xs: Col, n: int) -> Col:
    """Annualised volatility (%) of the last n daily returns."""
    r: Col = [None] + [None if a is None or b is None or not a else b / a - 1 for a, b in zip(xs, xs[1:])]
    m, m2 = rolling_mean(r, n), rolling_mean([None if x is None else x * x for x in r], n)
    return [None if a is None or b is None else math.sqrt(max(0.0, b - a * a) * n / (n - 1) * YEAR) * 100
            for a, b in zip(m, m2)]


def percentile_rank(xs: Col, window: int = YEAR, minimum: int = 120) -> Col:
    """Share of the trailing window (today included) at or below today's value, 0-100."""
    out: Col = [None] * len(xs)
    box: list[float] = []
    for i, x in enumerate(xs):
        if i >= window and xs[i - window] is not None:
            box.pop(bisect.bisect_left(box, xs[i - window]))
        if x is not None:
            bisect.insort(box, x)
            if len(box) >= minimum:
                out[i] = 100 * bisect.bisect_right(box, x) / len(box)
    return out


def ols(y: list[float], x: list[float]) -> tuple[float, float] | None:
    """(alpha, beta) of y on x; None when x never moves."""
    n = len(x)
    if n < 2:
        return None
    mx, my = sum(x) / n, sum(y) / n
    var = sum((a - mx) ** 2 for a in x)
    if var <= 0:
        return None
    b = sum((a - mx) * (c - my) for a, c in zip(x, y)) / var
    return my - b * mx, b


def corr(a: list[float], b: list[float]) -> float | None:
    n = len(a)
    if n < 3 or n != len(b):
        return None
    ma, mb = sum(a) / n, sum(b) / n
    va, vb = sum((x - ma) ** 2 for x in a), sum((y - mb) ** 2 for y in b)
    if va <= 0 or vb <= 0:
        return None
    return max(-1.0, min(1.0, sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb)))


def rolling_corr(a: Col, b: Col, n: int) -> Col:
    """Correlation of daily returns over the last n days on which both have one."""
    ra: Col = [None] + [None if x is None or y is None or not x else y / x - 1 for x, y in zip(a, a[1:])]
    rb: Col = [None] + [None if x is None or y is None or not x else y / x - 1 for x, y in zip(b, b[1:])]
    for i in range(len(ra)):
        if ra[i] is None or rb[i] is None:
            ra[i] = rb[i] = None
    ma, mb = rolling_mean(ra, n), rolling_mean(rb, n)
    sq = lambda xs, ys: rolling_mean([None if x is None else x * y for x, y in zip(xs, ys)], n)  # noqa: E731
    aa, bb, ab = sq(ra, ra), sq(rb, rb), sq(ra, rb)
    out: Col = [None] * len(ra)
    for i in range(len(ra)):
        if ma[i] is None:
            continue
        va, vb = aa[i] - ma[i] ** 2, bb[i] - mb[i] ** 2
        if va > 1e-14 and vb > 1e-14:
            out[i] = max(-1.0, min(1.0, (ab[i] - ma[i] * mb[i]) / math.sqrt(va * vb)))
    return out


# ================================================================ regime ======
PILLARS = [("trend", "Trend", 2.0), ("breadth", "Breadth", 1.5), ("vol", "Volatility", 1.5), ("credit", "Credit", 1.5),
           ("appetite", "Risk appetite", 1.5), ("rates", "Rates", 0.5), ("dollar", "Dollar", 0.5)]
WEIGHT = {p: w for p, _, w in PILLARS}
RISK_ON, RISK_OFF = 35, -35


def label_for(score: float | None) -> str | None:
    if score is None:
        return None
    return "Risk-on" if score >= RISK_ON else "Risk-off" if score <= RISK_OFF else "Mixed"


CONFIRM = 3


def confirmed(raw: list[str | None], need: int = CONFIRM) -> list[str | None]:
    """A new label only counts after `need` closes in a row, so one odd day near a
    cut-off doesn't flip the regime. Looks backwards only."""
    out: list[str | None] = []
    cur, pend, run = None, None, 0
    for l in raw:
        if l is None:
            out.append(None)
            continue
        run = run + 1 if l == pend else 1
        pend = l
        if cur is None or (l != cur and run >= need):
            cur = l
        out.append(cur)
    return out


def _both(a: Col, b: Col) -> list[int | None]:
    """+1 when both are positive, -1 when both are negative, else 0."""
    return [None if x is None or y is None else 1 if x > 0 and y > 0 else -1 if x < 0 and y < 0 else 0
            for x, y in zip(a, b)]


def factors(cols: dict[str, Col]) -> list[dict]:
    """Every factor as full-length series: value, vote and the 21-day change."""
    n = len(cols["SPY"])
    none: Col = [None] * n
    c = lambda s: cols.get(s) or none                                       # noqa: E731
    out: list[dict] = []

    def add(fid, pillar, name, val, vote, unit, term, chg=None, extra=None):
        out.append({"id": fid, "pillar": pillar, "name": name, "val": val, "vote": vote, "unit": unit, "term": term,
                    "chg": chg or lag_change(val, MONTH, pct=False), "extra": extra or {}})

    spy = c("SPY")
    d50, d200 = distance(spy, rolling_mean(spy, 50)), distance(spy, rolling_mean(spy, 200))
    add("trend", "trend", "S&P 500 vs its 200-day average", d200, _both(d50, d200), "%", "trend_filter",
        extra={"vs50": d50})

    # breadth: share of sector funds above their own averages
    def share(length: int) -> Col:
        ds = [distance(c(s), rolling_mean(c(s), length)) for s in SECTOR_ETFS]
        res: Col = []
        for i in range(n):
            have = [d[i] for d in ds if d[i] is not None]
            res.append(100 * sum(v > 0 for v in have) / len(have) if len(have) >= 8 else None)
        return res
    b50, b200 = share(50), share(200)
    add("breadth", "breadth", "Sectors above their 50-day average", b50,
        [None if v is None else 1 if v >= 63 else -1 if v <= 37 else 0 for v in b50], "% of sectors", "breadth",
        extra={"above200": b200})

    vix = c("^VIX")
    vp, rv = percentile_rank(vix), rolling_vol(spy, 20)
    add("vix", "vol", "VIX (expected volatility)", vix,
        [None if v is None or p is None else -1 if v >= 25 or p >= 80 else 1 if v < 20 and p <= 50 else 0
         for v, p in zip(vix, vp)], "", "vix",
        extra={"realised": rv, "gap": [None if v is None or r is None else v - r for v, r in zip(vix, rv)]})

    def pair(fid, pillar, a, b, name, term):
        r = ratio(c(a), c(b))
        dist, mom = distance(r, rolling_mean(r, 50)), lag_change(r, MONTH)
        add(fid, pillar, name, dist, _both(dist, mom), "% vs 50d avg", term, chg=mom, extra={"ratio": r})
    pair("hyg_ief", "credit", "HYG", "IEF", "Junk bonds vs Treasuries (HYG/IEF)", "credit_proxy")
    pair("hyg_lqd", "credit", "HYG", "LQD", "Junk vs investment-grade bonds (HYG/LQD)", "credit_proxy")
    pair("xly_xlp", "appetite", "XLY", "XLP", "Discretionary vs staples (XLY/XLP)", "risk_appetite")
    pair("iwm_spy", "appetite", "IWM", "SPY", "Small caps vs S&P 500 (IWM/SPY)", "risk_appetite")
    pair("smh_spy", "appetite", "SMH", "SPY", "Semiconductors vs S&P 500 (SMH/SPY)", "risk_appetite")

    tnx = c("^TNX")
    bp: Col = [None if x is None else x * 100 for x in lag_change(tnx, MONTH, pct=False)]
    add("rates", "rates", "10-year Treasury yield", tnx,
        [None if v is None else -1 if v >= 30 else 1 if v <= -30 else 0 for v in bp], "% yield", "yield10", chg=bp)
    usd = c("DX-Y.NYB")
    um = lag_change(usd, MONTH)
    add("dollar", "dollar", "US dollar index", usd,
        [None if v is None else -1 if v >= 2 else 1 if v <= -2 else 0 for v in um], "", "dollar_index", chg=um)
    return out


def composite(facs: list[dict], n: int) -> tuple[Col, list[dict[str, float]]]:
    """Weighted mean of pillar votes x 100. A pillar with several readings averages
    them. Needs pillars worth 60% of the total weight, otherwise the day has no score."""
    total = sum(WEIGHT.values())
    score: Col = [None] * n
    parts: list[dict[str, float]] = [{} for _ in range(n)]
    for i in range(n):
        by: dict[str, list[int]] = {}
        for f in facs:
            v = f["vote"][i]
            if v is not None:
                by.setdefault(f["pillar"], []).append(v)
        have = sum(WEIGHT[p] for p in by)
        if have < 0.6 * total:
            continue
        parts[i] = {p: sum(v) / len(v) for p, v in by.items()}
        score[i] = 100 * sum(WEIGHT[p] * v for p, v in parts[i].items()) / have
    return score, parts


def spells(labels: list[str | None]) -> list[tuple[str, int, int]]:
    """Consecutive runs of the same label as (label, first index, last index)."""
    out: list[tuple[str, int, int]] = []
    for i, l in enumerate(labels):
        if l is None:
            continue
        if out and out[-1][0] == l and out[-1][2] == i - 1:
            out[-1] = (l, out[-1][1], i)
        else:
            out.append((l, i, i))
    return out


def outcomes(labels: list[str | None], spy: Col) -> list[dict]:
    """What SPY did *after* each day's label was known: next day and next 21 days."""
    runs = spells(labels)
    rows = []
    for name in ("Risk-on", "Mixed", "Risk-off", "Any day"):
        idx = [i for i, l in enumerate(labels) if l is not None and (l == name or name == "Any day")]
        nxt = [spy[i + 1] / spy[i] - 1 for i in idx if i + 1 < len(spy) and spy[i] and spy[i + 1]]
        fwd = [spy[i + MONTH] / spy[i] - 1 for i in idx if i + MONTH < len(spy) and spy[i] and spy[i + MONTH]]
        n_runs = len([r for r in runs if r[0] == name]) if name != "Any day" else len(runs)
        ok = len(nxt) >= 40 and (n_runs >= 3 or name == "Any day")
        m = sum(nxt) / len(nxt) if nxt else 0.0
        sd = math.sqrt(sum((x - m) ** 2 for x in nxt) / (len(nxt) - 1)) if len(nxt) > 1 else 0.0
        rows.append({"label": name, "days": len(idx), "spells": n_runs, "enough": ok,
                     "ann_return": _r(m * YEAR * 100, 1) if ok else None,
                     # rough error bar on that annualised mean, so nobody reads noise as signal
                     "ann_se": _r(sd / math.sqrt(len(nxt)) * YEAR * 100, 1) if ok else None,
                     "up_days": _r(100 * sum(x > 0 for x in nxt) / len(nxt), 1) if ok else None,
                     "vol": _r(sd * math.sqrt(YEAR) * 100, 1) if ok else None,
                     "fwd21": _r(100 * sum(fwd) / len(fwd), 2) if ok and len(fwd) >= 40 else None,
                     "fwd21_up": _r(100 * sum(x > 0 for x in fwd) / len(fwd), 0) if ok and len(fwd) >= 40 else None,
                     "fwd21_worst": _r(100 * min(fwd), 1) if ok and len(fwd) >= 40 else None,
                     "fwd21_blocks": len(fwd) // MONTH})
    return rows


def _why(f: dict, i: int) -> str:
    v, ch, vote, x = f["val"][i], f["chg"][i], f["vote"][i], f["extra"]
    if v is None or vote is None:
        return "Not enough data for this reading right now, so it doesn't vote."
    at = lambda k, d=1: _r(x[k][i], d) if x.get(k) and x[k][i] is not None else None     # noqa: E731
    fid = f["id"]
    if fid == "trend":
        a = f"{at('vs50'):+.1f}% from its 50-day and {v:+.1f}% from its 200-day average. "
        return a + {1: "Above both: the trend is up.", -1: "Below both: the trend is down.",
                    0: "Above one and below the other: the trend is unsettled."}[vote]
    if fid == "breadth":
        k = f"{v:.0f}% of the 11 sector funds are above their 50-day average" + (
            f", {at('above200', 0):.0f}% above their 200-day. " if at("above200") is not None else ". ")
        return k + {1: "The move is broad.", -1: "Few sectors are taking part.", 0: "Participation is split."}[vote]
    if fid == "vix":
        g = at("gap")
        a = f"VIX {v:.1f}" + (f" against {at('realised'):.1f} actually realised over 20 days ({g:+.1f}). " if g is not None else ". ")
        a += {1: "Calm by its own recent standards.", -1: "Stressed: high in absolute terms or for this year.",
              0: "Neither calm nor stressed."}[vote]
        return a + (" Actual swings are larger than options priced in." if g is not None and g < 0 else "")
    if f["pillar"] in ("credit", "appetite"):
        names = {"hyg_ief": ("junk bonds", "Treasuries"), "hyg_lqd": ("junk bonds", "investment-grade bonds"),
                 "xly_xlp": ("wants", "needs"), "iwm_spy": ("small caps", "large caps"), "smh_spy": ("chip stocks", "the index")}[fid]
        m = f"{ch:+.1f}% over a month" if ch is not None else "no monthly change yet"
        tail = {1: f"{names[0].capitalize()} are beating {names[1]}: investors are taking risk.",
                -1: f"{names[0].capitalize()} are lagging {names[1]}: investors are getting careful.",
                0: "Level and direction disagree, so no vote."}[vote]
        return f"The ratio is {v:+.1f}% from its 50-day average and {m}. {tail}"
    if fid == "rates":
        return f"{v:.2f}%, {ch:+.0f} basis points in a month. " + {
            1: "A sharp fall loosens conditions, though it can also be a growth scare.",
            -1: "A sharp rise puts pressure on stock valuations.", 0: "Under 30 points either way counts as neutral."}[vote]
    return f"{v:.1f}, {ch:+.1f}% in a month. " + {
        1: "A falling dollar tends to ease conditions.", -1: "A quickly rising dollar tightens conditions worldwide.",
        0: "Under 2% either way counts as neutral."}[vote]


def regime_from(dates: list[str], cols: dict[str, Col]) -> dict[str, Any]:
    n = len(dates)
    if n < 260:
        return {"ready": False, "note": "The regime needs about a year of S&P 500 history, which isn't available right now."}
    facs = factors(cols)
    score, parts = composite(facs, n)
    raw = [label_for(s) for s in score]
    labels = confirmed(raw)
    i = n - 1
    if score[i] is None:
        return {"ready": False, "note": "Too few of the inputs (VIX, bonds, sector funds) loaded to give an honest read."}
    out = []
    for f in facs:
        pct = percentile_rank(f["val"])
        ch = f["chg"][i]
        flat = {"rates": 5, "breadth": 5, "vix": 0.5}.get(f["id"], 0.25)
        prev = f["vote"][i - 5]
        out.append({"id": f["id"], "pillar": f["pillar"], "name": f["name"], "term": f["term"], "unit": f["unit"],
                    "value": _r(f["val"][i]), "pct": _r(pct[i], 0), "chg": _r(ch), "vote": f["vote"][i],
                    "dir": None if ch is None else "flat" if abs(ch) < flat else "up" if ch > 0 else "down",
                    "vote_week_ago": prev, "why": _why(f, i),
                    "spark": [_r(x, 3) for x in f["val"][-YEAR:][::4]] if f["val"][i] is not None else [],
                    "extra": {k: _r(v[i], 3) for k, v in f["extra"].items()}})
    runs = spells(labels)
    cur = runs[-1]
    first = max(0, n - YEAR)
    leaning = 0
    while raw[i] != labels[i] and raw[i - leaning] == raw[i]:
        leaning += 1
    names = dict((p, l) for p, l, _ in PILLARS)
    scored = sum(l is not None for l in labels)
    return {"ready": True, "as_of": dates[i], "score": _r(score[i], 0), "label": labels[i],
            "score_week_ago": _r(score[i - 5], 0), "score_month_ago": _r(score[i - MONTH], 0),
            "leaning": {"label": raw[i], "days": leaning, "need": CONFIRM} if leaning else None,
            "since": dates[cur[1]], "days": cur[2] - cur[1] + 1,
            "before": runs[-2][0] if len(runs) > 1 else None,
            "pillars": [{"id": p, "name": names[p], "weight": w, "vote": _r(parts[i].get(p), 2),
                         "week_ago": _r(parts[i - 5].get(p), 2)} for p, _, w in PILLARS],
            "factors": out,
            "history": {"dates": dates[first:], "score": [_r(s, 0) for s in score[first:]],
                        "spy": [_r(x) for x in cols["SPY"][first:]],
                        "spells": [{"label": l, "from": dates[max(a, first)], "to": dates[b], "days": b - a + 1}
                                   for l, a, b in runs if b >= first]},
            "outcomes": outcomes(labels, cols["SPY"]), "sample_days": scored,
            "sample_from": next((dates[j] for j, l in enumerate(labels) if l), None),
            "missing": [f["name"] for f in facs if f["vote"][i] is None],
            "cuts": {"on": RISK_ON, "off": RISK_OFF},
            # daily labels for callers that need "what was it back then" (the brief)
            "daily": {d: [l, _r(s, 0)] for d, l, s in list(zip(dates, labels, score))[-90:] if l}}


_frame_lock = threading.Lock()


def _frame(demo: bool) -> tuple[list[str], dict[str, Col]]:
    with _frame_lock:                       # regime and RRG ask at the same moment on first load
        return align(bars.many(UNIVERSE, "5y", demo))


def regime(demo: bool | None = None) -> dict[str, Any]:
    demo = _demo() if demo is None else demo

    def run():
        res = regime_from(*_frame(demo))
        if not res["ready"]:
            raise LabError(res["note"])       # don't cache or persist a failure
        return {**res, "demo": demo}
    try:
        return cache.get(_k("regime:2", demo), 900, run, not demo)
    except LabError as e:
        return {"ready": False, "note": str(e), "demo": demo}


def scan_breadth(rows: list[dict]) -> dict[str, Any]:
    """Share of scanned names above their averages. A biased sample (names people talk
    about), so it is shown next to the sector breadth but doesn't vote."""
    out: dict[str, Any] = {}
    for key, name in (("vs_sma50", "above50"), ("vs_sma200", "above200")):
        v = [t[key] for r in rows if (t := r.get("tech")) and t.get(key) is not None]
        out[name] = _r(100 * sum(x > 0 for x in v) / len(v), 0) if len(v) >= 5 else None
        out[name + "_n"] = len(v)
    return out


# ================================================== relative rotation graph ==
RRG_FAST, RRG_SLOW, RRG_NORM, RRG_MOM = 8, 26, 52, 4


def weekly(dates: list[str], col: Col) -> list[tuple[str, float]]:
    """Last close of each ISO week."""
    out: dict[tuple[int, int], tuple[str, float]] = {}
    for d, c in zip(dates, col):
        if c is not None:
            y, w, _ = date.fromisoformat(d).isocalendar()
            out[(y, w)] = (d, c)
    return [out[k] for k in sorted(out)]


def rs_line(own: list[float], bench: list[float]) -> tuple[Col, Col]:
    """(RS-Ratio, RS-Momentum) from weekly closes, both centred on 100.

    The published JdK formula is proprietary, so this is an open stand-in:
      rs    = price / benchmark
      trend = EMA(rs, 8 weeks) / EMA(rs, 26 weeks) - 1
      ratio = 100 + trend / RMS(trend over the last 52 weeks)
      mom   = 100 + (trend - trend 4 weeks ago) / RMS(that change over 52 weeks)
    Dividing by the trailing RMS puts calm and wild sectors on one scale while
    keeping 100 as the true dividing line (the mean isn't subtracted)."""
    rs = [a / b for a, b in zip(own, bench)]
    f, s = ta.ema(rs, RRG_FAST), ta.ema(rs, RRG_SLOW)
    trend: Col = [None if a is None or b is None else a / b - 1 for a, b in zip(f, s)]
    mom: Col = [None if i < RRG_MOM or trend[i] is None or trend[i - RRG_MOM] is None
                else trend[i] - trend[i - RRG_MOM] for i in range(len(trend))]

    def norm(xs: Col) -> Col:
        out: Col = [None] * len(xs)
        for i, x in enumerate(xs):
            win = [v for v in xs[max(0, i - RRG_NORM + 1):i + 1] if v is not None]
            if x is None or len(win) < RRG_SLOW:
                continue
            rms = math.sqrt(sum(v * v for v in win) / len(win))
            out[i] = 100 + (x / rms if rms > 1e-12 else 0.0)
        return out
    return norm(trend), norm(mom)


def quadrant(r: float | None, m: float | None) -> str | None:
    if r is None or m is None:
        return None
    return ("Leading" if m >= 100 else "Weakening") if r >= 100 else ("Improving" if m >= 100 else "Lagging")


def rrg_from(dates: list[str], cols: dict[str, Col], frames: int = 52) -> dict[str, Any]:
    spy = dict(weekly(dates, cols.get("SPY") or []))
    weeks = sorted(spy)[-frames:]
    items, missing = [], []
    for sym, label in [(e, l) for e, l, _ in SECTORS] + THEMES:
        w = [(d, c) for d, c in weekly(dates, cols.get(sym) or []) if d in spy]
        if len(w) < RRG_SLOW * 2 + RRG_MOM:
            missing.append(sym)
            continue
        rr, mm = rs_line([c for _, c in w], [spy[d] for d, _ in w])
        at = {d: (rr[i], mm[i]) for i, (d, _) in enumerate(w)}
        pts = [[_r(at[d][0]), _r(at[d][1])] if d in at and at[d][0] is not None and at[d][1] is not None else None
               for d in weeks]
        now = pts[-1] if pts else None
        q = quadrant(*now) if now else None
        stay = 0
        for p in reversed(pts):
            if p and quadrant(*p) == q:
                stay += 1
            else:
                break
        prev = next((quadrant(*p) for p in reversed(pts[:len(pts) - stay]) if p), None)
        items.append({"symbol": sym, "label": label, "theme": sym not in SECTOR_ETFS, "points": pts,
                      "quadrant": q, "weeks_in": stay, "from": prev})
    last = dates[-1] if dates else None
    return {"weeks": weeks, "items": items, "missing": missing, "tail": 8,
            "partial_week": bool(last) and date.fromisoformat(last).weekday() < 4,
            "params": {"fast": RRG_FAST, "slow": RRG_SLOW, "norm": RRG_NORM, "mom": RRG_MOM}}


def rrg(demo: bool | None = None) -> dict[str, Any]:
    demo = _demo() if demo is None else demo

    def run():
        res = rrg_from(*_frame(demo))
        if not res["items"]:
            raise LabError("Sector history isn't available right now, so the rotation graph can't be drawn.")
        return {**res, "demo": demo}
    try:
        return cache.get(_k("rrg", demo), 900, run, not demo)
    except LabError as e:
        return {"weeks": [], "items": [], "missing": [], "note": str(e), "demo": demo}


# ================================================================ rows/map ====
def _rows() -> list[dict]:
    from . import flow
    return list(flow._scan_rows())


def _sectors(tickers: Iterable[str], rows: list[dict], demo: bool, lookup: bool = False) -> dict[str, str]:
    from . import risk
    return risk.sectors_for(list(tickers), {r["ticker"]: r for r in rows if r.get("ticker")}, demo, lookup=lookup)


def etf_for(ticker: str, sector: str | None) -> str | None:
    if ticker in LABEL_OF:
        return None
    return ETF_OF.get(sector or "")


def ytd(bs: list[dict]) -> float | None:
    """% change since the last close of the previous year."""
    if not bs:
        return None
    y = bs[-1]["t"][:4]
    prev = [b for b in bs if b["t"][:4] < y]
    return (bs[-1]["c"] / prev[-1]["c"] - 1) * 100 if prev and prev[-1]["c"] else None


def metrics(bs: list[dict], spy: list[dict] | None = None, tech: dict | None = None) -> dict[str, Any]:
    """The colour metrics of the map for one ticker, from its daily bars."""
    c = [b["c"] for b in bs]
    t = tech or (ta.snapshot(bs, spy) if len(bs) >= 30 else None) or {}
    return {"d1": _r(ta.change(c, 1)), "w1": _r(ta.change(c, 5)), "m1": _r(ta.change(c, MONTH)),
            "m3": _r(ta.change(c, 63)), "ytd": _r(ytd(bs)), "rsi": t.get("rsi"), "vs50": t.get("vs_sma50"),
            "vs200": t.get("vs_sma200"), "from_high": t.get("from_high"), "rs_1m": t.get("rs_1m"),
            "rs_3m": t.get("rs_3m"), "rvol": t.get("vol_ratio"), "vol30": t.get("vol30"),
            "trend": t.get("trend_label"), "price": _r(c[-1], 4) if c else None,
            "spark": [_r(x, 3) for x in c[-63:]]}


def _row_item(r: dict, m: dict, sector: str | None) -> dict:
    q = r.get("quality") or {}
    over = {"d1": r.get("day_change_pct"), "w1": r.get("chg_5d"), "m1": r.get("chg_1mo")}
    return {"ticker": r["ticker"], "name": r.get("name"), "sector": sector, **m,
            **{k: v for k, v in over.items() if v is not None},
            "price": r.get("price") or m.get("price"), "rvol": r.get("rel_volume") or m.get("rvol"),
            "score": r.get("score"), "rating": r.get("rating"), "is_degen": bool(r.get("is_degen")),
            "quality": q.get("score", r.get("quality_score")), "grade": q.get("grade"),
            "mentions": r.get("mentions"), "mcap": r.get("market_cap")}


def _sig(rows: list[dict]) -> str:
    """Changes when a new scan lands, so cached answers never outlive their rows."""
    return str(zlib.crc32("|".join(f"{r.get('ticker')}:{r.get('score')}:{r.get('price')}" for r in rows).encode()))


_memos: dict[str, tuple[Any, float, Any]] = {}


def _memo(key: str, sig: Any, ttl: float, fn, ok=lambda v: True) -> Any:
    """One remembered answer per key, dropped as soon as `sig` (its inputs) changes.
    cache.get would hand back the old scan's answer once before refreshing."""
    hit = _memos.get(key)
    if hit and hit[0] == sig and time.time() - hit[1] < ttl:
        return hit[2]
    val = fn()
    _memos[key] = (sig, time.time() - (0 if ok(val) else max(0, ttl - 60)), val)      # a partial answer is kept a minute
    return val


def market_map(mode: str, demo: bool | None = None) -> dict[str, Any]:
    demo = _demo() if demo is None else demo
    if mode not in ("sectors", "holdings", "signals"):
        raise LabError("Map mode must be sectors, holdings or signals.")
    rows = _rows()

    def clean(items):
        return {"items": items, "demo": demo, "as_of": max((i.pop("_t") or "" for i in items), default="") or None}

    if mode == "sectors":
        def run():
            syms = SECTOR_ETFS + [s for s, _ in THEMES]
            got = bars.many(["SPY"] + syms, "5y", demo)
            spy = got.get("SPY")
            items = [{"ticker": s, "label": LABEL_OF[s], "theme": s not in SECTOR_ETFS,
                      **metrics(got[s], spy), "_t": got[s][-1]["t"]} for s in syms if s in got]
            if not items:
                raise LabError("Sector prices aren't available right now.")
            return clean(items)
        return cache.get(_k("map:sectors", demo), 300, run, not demo)

    if mode == "signals":
        top = sorted(rows, key=lambda r: -(r.get("score") or 0))[:40]

        def run():
            sec = _sectors([r["ticker"] for r in top], rows, demo)
            got = bars.many(["SPY"] + [r["ticker"] for r in top], "1y", demo)
            items = []
            for r in top:
                bs = got.get(r["ticker"]) or []
                s = sec.get(r["ticker"])
                items.append({**_row_item(r, metrics(bs, got.get("SPY"), r.get("tech")), None if s == "Unknown" else s),
                              "_t": bs[-1]["t"] if bs else None})
            return clean(items)
        return _memo(_k("map:signals", demo), _sig(rows), 300, run)

    from . import portfolio
    from stockfinder import server
    p = portfolio.value_portfolio(server._qfn())
    agg: dict[str, dict] = {}
    for h in p["holdings"]:                              # the same ticker can sit in several accounts
        a = agg.setdefault(h["ticker"], {"mv": 0.0, "cost": 0.0, "d1": h["day_change_pct"]})
        a["mv"] += h["market_value"]
        a["cost"] += h["cost"]
    tks = sorted(agg, key=lambda t: -agg[t]["mv"])[:40]
    by = {r["ticker"]: r for r in rows}
    got = bars.many(["SPY"] + tks, "1y", demo)
    sec = _sectors(tks, rows, demo, lookup=True)
    items = []
    for t in tks:
        bs, a, r = got.get(t) or [], agg[t], by.get(t) or {"ticker": t}
        m = metrics(bs, got.get("SPY"), r.get("tech"))
        if a["d1"] is not None:
            m["d1"] = a["d1"]
        items.append({**_row_item(r, m, None if sec.get(t) == "Unknown" else sec.get(t)), "mv": _r(a["mv"]),
                      "weight": _r(100 * a["mv"] / p["totals"]["market_value"]) if p["totals"]["market_value"] else None,
                      "pl_pct": _r((a["mv"] / a["cost"] - 1) * 100) if a["cost"] else None,
                      "_t": bs[-1]["t"] if bs else None})
    return clean(items)


def sector_detail(etf: str, demo: bool | None = None) -> dict[str, Any]:
    """One sector: the fund, the scanned names in it, breadth and your exposure."""
    demo = _demo() if demo is None else demo
    etf = str(etf or "").upper()
    if etf not in LABEL_OF:
        raise LabError("Unknown sector. Use a sector fund such as XLK or XLE.")
    rows = _rows()
    sec = _sectors([r["ticker"] for r in rows if r.get("ticker")], rows, demo)
    yahoo = next((n for e, _, n in SECTORS if e == etf), None)
    rule = None
    if yahoo:
        inside = lambda t: sec.get(t) == yahoo                                  # noqa: E731
    elif etf == "SMH":
        inside, rule = (lambda t: t in SEMIS), "a fixed list of large chip makers"
    elif etf == "IBIT":
        inside, rule = (lambda t: t in CRYPTO_STOCKS), "a fixed list of crypto-linked stocks"
    else:
        inside, rule = (lambda t: False), "none: this fund spans many sectors"
    items = [i for i in market_map("signals", demo).get("items", []) if inside(i["ticker"])]
    fund = next((i for i in market_map("sectors", demo)["items"] if i["ticker"] == etf), None)
    rot = next((i for i in rrg(demo)["items"] if i["symbol"] == etf), None)
    held = market_map("holdings", demo)["items"]
    total = sum(h["mv"] or 0 for h in held)
    mine = [h for h in held if h["ticker"] == etf or (h["sector"] == yahoo if yahoo else inside(h["ticker"]))]
    above = [i["vs50"] for i in items if i.get("vs50") is not None]
    return {"symbol": etf, "label": LABEL_OF[etf], "sector": yahoo, "rule": rule, "fund": fund, "demo": demo,
            "rotation": {k: rot[k] for k in ("quadrant", "weeks_in", "from")} if rot else None,
            "names": sorted(items, key=lambda i: (i.get("m1") is None, -(i.get("m1") or 0))),
            "breadth": {"n": len(above), "above50": sum(v > 0 for v in above)},
            "unknown_sector": sum(1 for r in rows if sec.get(r.get("ticker")) in (None, "Unknown")),
            "scanned": len(rows),
            "exposure": {"value": _r(sum(h["mv"] or 0 for h in mine)), "pct": _r(100 * sum(h["mv"] or 0 for h in mine) / total, 1) if total else None,
                         "names": [{"ticker": h["ticker"], "mv": h["mv"], "weight": h["weight"]} for h in mine], "total": _r(total)}}


def peers(ticker: str, demo: bool | None = None, n: int = 3) -> dict[str, Any]:
    """Sector fund and closest scanned names (same sector, nearest market cap)."""
    demo = _demo() if demo is None else demo
    tk = clean_ticker(ticker)
    rows = _rows()
    by = {r["ticker"]: r for r in rows if r.get("ticker")}
    sec = _sectors(set(by) | {tk}, rows, demo)
    mine = sec.get(tk)
    if mine in (None, "Unknown"):
        mine = _sectors([tk], rows, demo, lookup=True).get(tk)
    if mine in (None, "Unknown", "Diversified fund"):
        return {"ticker": tk, "sector": None, "etf": None, "peers": []}
    cap = (by.get(tk) or {}).get("market_cap")
    same = [t for t in by if t != tk and sec.get(t) == mine]

    def gap(t: str) -> float:
        c = by[t].get("market_cap")
        return abs(math.log(c / cap)) if c and cap else 99.0
    return {"ticker": tk, "sector": mine, "etf": ETF_OF.get(mine), "peers": sorted(same, key=lambda t: (gap(t), t))[:n]}


# ============================================================== attribution ====
def attribute(stock: list[dict], spy: list[dict], sector: list[dict] | None, start: str,
              lookback: int = 120, minimum: int = 60) -> dict[str, Any] | None:
    """Split the move since the close of `start` into market, sector and own parts.

      market   = beta to SPY x SPY's move
      sector   = beta to the sector's market-neutral move x that move
      specific = whatever is left

    Betas come from the `lookback` days before the move, so a crash can't explain
    itself. `z` compares the specific part with this stock's usual daily noise."""
    maps = [{b["t"]: b["c"] for b in s} for s in ([stock, spy] + ([sector] if sector else []))]
    days = [b["t"] for b in stock if all(b["t"] in m and m[b["t"]] for m in maps)]
    i = bisect.bisect_right(days, start) - 1
    if i < 0 or i >= len(days) - 1:
        return None
    rets = [[m[b] / m[a] - 1 for a, b in zip(days, days[1:])] for m in maps]
    past = [r[max(0, i - lookback):i] for r in rets]
    move = [m[days[-1]] / m[days[i]] - 1 for m in maps]
    k = len(days) - 1 - i
    base = {"total": _r(move[0] * 100), "days": k, "from": days[i], "to": days[-1], "n": len(past[0])}
    if len(past[0]) < minimum:
        return {**base, "market": None, "sector": None, "specific": None, "z": None}
    fit = ols(past[0], past[1])
    if not fit:
        return {**base, "market": None, "sector": None, "specific": None, "z": None}
    b_m = fit[1]
    market, sect, b_s = b_m * move[1], 0.0, None
    resid = [y - fit[0] - b_m * x for y, x in zip(past[0], past[1])]
    if sector:
        f2 = ols(past[2], past[1])
        if f2:
            pure = [y - f2[0] - f2[1] * x for y, x in zip(past[2], past[1])]
            f3 = ols(resid, pure)
            if f3:
                b_s = f3[1]
                sect = b_s * (move[2] - f2[1] * move[1])
                resid = [y - f3[0] - b_s * x for y, x in zip(resid, pure)]
    own = move[0] - market - sect
    sd = math.sqrt(sum(x * x for x in resid) / max(1, len(resid) - (3 if b_s is not None else 2)))
    my = sum(past[0]) / len(past[0])
    tot = sum((y - my) ** 2 for y in past[0])
    return {**base, "market": _r(market * 100), "sector": _r(sect * 100) if b_s is not None else None,
            "specific": _r(own * 100), "beta": _r(b_m), "beta_sector": _r(b_s),
            "z": _r(own / (sd * math.sqrt(k)), 1) if sd > 0 else None,
            "r2": _r(1 - sum(x * x for x in resid) / tot, 2) if tot > 0 else None}


# ============================================================ morning brief ====
ET = ZoneInfo("America/New_York")
VISIT_GAP = 4 * 3600          # a pause this long ends a visit
RANK = {"Avoid": 0, "Neutral": 1, "Watch": 2, "Buy": 3, "Strong Buy": 4}
MAX_NAMES = 25


def _brief_key(demo: bool) -> str:
    return "brief_visit:" + ("demo" if demo else "live")


def _baseline(state: dict | None, now: float) -> dict | None:
    """What "last time" means: the previous visit's snapshot. While you're still in the
    same visit it stays put, so refreshing the page doesn't wipe the brief."""
    if not state:
        return None
    cur = state.get("cur")
    if cur and now - cur["t"] > VISIT_GAP:
        return cur
    return state.get("base")


def window_start(days: list[str], since: float | None) -> tuple[int, bool]:
    """(index of the close to measure from, whether a session has traded since then)."""
    last = len(days) - 1
    if since is None:
        return last - 1, True
    dt = datetime.fromtimestamp(since, ET)
    from . import market_calendar as mc
    done = dt.time() >= mc.close_time(dt.date())
    day = dt.date().isoformat()
    i = (bisect.bisect_right(days, day) if done else bisect.bisect_left(days, day)) - 1
    if i >= last:
        return last - 1, False
    return max(0, i), True


def levels_crossed(bs: list[dict], start: str) -> list[dict]:
    """Moving-average crosses and new 52-week extremes since the close of `start`."""
    days = [b["t"] for b in bs]
    i = bisect.bisect_right(days, start) - 1
    if i < 0 or i >= len(bs) - 1:
        return []
    c = [b["c"] for b in bs]
    out = []
    for n in (50, 200):
        s = ta.sma(c, n)
        if s[i] is None or s[-1] is None:
            continue
        # count it once the close is half a percent clear, or a stock sitting on its average "crosses" daily
        if c[i] <= s[i] * 1.005 and c[-1] > s[-1] * 1.005:
            out.append({"kind": f"above{n}", "text": f"closed back above its {n}-day average", "tone": "up", "level": _r(s[-1])})
        elif c[i] >= s[i] * 0.995 and c[-1] < s[-1] * 0.995:
            out.append({"kind": f"below{n}", "text": f"fell below its {n}-day average", "tone": "down", "level": _r(s[-1])})
    past, new = bs[max(0, i - YEAR + 1):i + 1], bs[i + 1:]
    if len(past) >= 200:
        hi, lo = max(b["h"] for b in past), min(b["l"] for b in past)
        if max(b["h"] for b in new) > hi:
            out.append({"kind": "high52", "text": "set a new 52-week high", "tone": "up", "level": _r(max(b["h"] for b in new))})
        if min(b["l"] for b in new) < lo:
            out.append({"kind": "low52", "text": "set a new 52-week low", "tone": "down", "level": _r(min(b["l"] for b in new))})
    return out


def _published(v: Any) -> date | None:
    """Feed dates come as RFC 822 or ISO; anything else counts as undated."""
    from email.utils import parsedate_to_datetime
    for fn in (parsedate_to_datetime, lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))):
        try:
            return fn(str(v)).date()
        except Exception:
            continue
    return None


def _headline(row: dict, start: str) -> dict | None:
    """Newest headline we already hold that isn't older than the move."""
    best = None
    for n in row.get("news") or []:
        title = n.get("title") if isinstance(n, dict) else None
        if not title:
            continue
        d = _published(n.get("published"))
        if d and d.isoformat() < start:
            continue
        cand = {"title": str(title)[:180], "url": n.get("link") or n.get("url"), "source": n.get("source"),
                "date": d.isoformat() if d else None}
        if best is None or (cand["date"] or "") > (best["date"] or ""):
            best = cand
    return best


def driver(a: dict) -> str:
    """Which part explains most of a move, in words."""
    if a.get("specific") is None:
        return "Too little price history to split this move."
    parts = [("market", a["market"]), ("sector", a["sector"] or 0.0), ("specific", a["specific"])]
    name, v = max(parts, key=lambda p: abs(p[1]))
    if (v > 0) != (a["total"] > 0) or abs(v) < 0.5 * abs(a["total"]):
        return "No single driver: market, sector and company parts are mixed."
    if name == "specific":
        z = abs(a["z"] or 0)
        size = "far outside its usual noise" if z >= 3 else "more than its usual noise" if z >= 1.5 else "within its usual noise"
        return f"Mostly its own move ({v:+.1f} of {a['total']:+.1f} points), {size}."
    return f"Mostly the {'whole market' if name == 'market' else 'sector'} ({v:+.1f} of {a['total']:+.1f} points)."


def build_brief(*, base: dict | None, now: float, groups: dict[str, str], hist: dict[str, list[dict]],
                rows: list[dict], prev_ratings: dict[str, str], regime_now: dict, earnings: list[dict],
                watch: dict[str, float], weights: dict[str, float], sectors: dict[str, str],
                holidays: list[dict] | None = None) -> dict[str, Any]:
    """Pure: everything it needs is passed in. `groups` maps ticker -> held/watch/signal."""
    spy = hist.get("SPY") or []
    days = [b["t"] for b in spy]
    if len(days) < 2:
        return {"ready": False, "note": "Price history isn't available right now, so there's nothing to compare with."}
    si, fresh = window_start(days, base["t"] if base else None)
    start, end = days[si], days[-1]
    by = {r["ticker"]: r for r in rows if r.get("ticker")}
    today = datetime.fromtimestamp(now, ET).date()
    items: list[dict] = []
    own_word = {"held": "you hold", "watch": "you watch", "signal": "top signal"}

    # --- regime ---
    if regime_now.get("ready"):
        then = (regime_now.get("daily") or {}).get(start)
        was = then[0] if then else (base or {}).get("regime")
        if was and was != regime_now["label"]:
            items.append({"kind": "regime", "score": 95, "tone": "up" if regime_now["score"] > (then[1] if then else 0) else "down",
                          "title": f"The market regime moved from {was} to {regime_now['label']}",
                          "detail": f"Score {then[1]:+.0f} to {regime_now['score']:+.0f}. " if then else "", "go": "regime"})
        flips = [f for f in regime_now.get("factors") or [] if f["vote"] is not None and f.get("vote_week_ago") is not None
                 and f["vote"] != f["vote_week_ago"]]
        if flips:
            words = {1: "supportive", 0: "neutral", -1: "a drag"}
            items.append({"kind": "regime", "score": 48 + 4 * len(flips), "go": "regime",
                          "tone": "up" if sum(f["vote"] - f["vote_week_ago"] for f in flips) > 0 else "down",
                          "title": f"{len(flips)} regime reading{'s' if len(flips) > 1 else ''} changed this week",
                          "detail": "; ".join(f"{f['name']}: now {words[f['vote']]}" for f in flips[:3])})

    # --- your names: move, levels, rating, one line each ---
    soon = {}
    for e in earnings:
        try:
            left = (date.fromisoformat(str(e.get("date"))[:10]) - today).days
        except ValueError:
            continue
        if 0 <= left <= 7 and e.get("ticker") in groups:
            soon.setdefault(e["ticker"], (left, e))
    for tk, grp in groups.items():
        bs = hist.get(tk) or []
        row = by.get(tk) or {}
        etf = etf_for(tk, sectors.get(tk))
        a = attribute(bs, spy, hist.get(etf) if etf else None, start) if bs else None
        cross = levels_crossed(bs, start) if bs else []
        tgt = watch.get(tk)
        if tgt and a:
            c0 = next((b["c"] for b in reversed(bs) if b["t"] <= start), None)
            if c0 and (c0 < tgt <= bs[-1]["c"] or c0 > tgt >= bs[-1]["c"]):
                cross.insert(0, {"kind": "target", "text": f"reached your target of ${tgt:,.2f}", "tone": "up", "level": tgt})
        old, new = prev_ratings.get(tk), row.get("rating")
        moved = RANK.get(new, 0) - RANK.get(old, 0) if old and new and old in RANK and new in RANK else 0
        big = False
        if a and a["total"] is not None:
            vol = ta.ann_vol([b["c"] for b in bs if b["t"] <= start], 60)
            usual = vol / math.sqrt(YEAR) * math.sqrt(a["days"]) if vol else None
            big = abs(a["total"]) >= max(1.5, 1.5 * usual if usual else 3.0)
        if not (big or cross or moved):
            continue
        tags = [x["text"] for x in cross]
        if moved:
            tags.append(f"rating {old} to {new}")
        if tk in soon:
            left = soon[tk][0]
            tags.append("reports today" if left == 0 else "reports tomorrow" if left == 1 else f"reports in {left} days")
        score = {"held": 52, "watch": 40, "signal": 26}[grp]
        if a and a["total"] is not None:
            score += min(22, abs(a["total"]) * 1.6) + min(8, abs(a.get("z") or 0) * 2)
            score += min(12, abs(a["total"]) * weights.get(tk, 0) / 10)          # points of your book it moved
        score += 6 * bool(cross) + 5 * bool(moved)
        title = f"{tk} {'rose' if a['total'] > 0 else 'fell'} {abs(a['total']):.1f}%" if a and big else \
            f"{tk} {cross[0]['text']}" if cross else f"{tk} was {'upgraded' if moved > 0 else 'downgraded'} from {old} to {new}"
        items.append({"kind": "move" if big else "level" if cross else "rating", "ticker": tk, "group": grp, "own": own_word[grp],
                      "score": round(score, 1), "tone": "up" if (a["total"] if big else 1 if cross and cross[0]["tone"] == "up" else
                                                               moved if not cross else -1) > 0 else "down",
                      "title": title, "detail": driver(a) if a else "",
                      "parts": a, "sector": sectors.get(tk), "etf": etf, "news": _headline(row, start) if big else None,
                      "tags": tags if big else tags[1:] if cross else [t for t in tags if not t.startswith("rating ")],
                      "book_pts": _r(a["total"] * weights[tk] / 100, 2) if a and weights.get(tk) else None})
    seen = {i["ticker"] for i in items if i.get("ticker")}

    # --- signals that appeared or dropped ---
    if prev_ratings:
        good = {"Buy", "Strong Buy"}
        real = {t: r for t, r in by.items() if not r.get("is_degen")}
        new = [t for t, r in real.items() if r.get("rating") in good and prev_ratings.get(t) not in good]
        gone = [t for t, o in prev_ratings.items() if o in good and (by.get(t) or {}).get("rating") not in good]
        for names, word, tone in ((new, "New on the Buy list", "up"), (gone, "Dropped off the Buy list", "down")):
            names = sorted(names, key=lambda t: -((by.get(t) or {}).get("score") or 0))
            if names:
                items.append({"kind": "signals", "score": 44 if tone == "up" else 42, "tone": tone, "go": "signals", "tickers": names[:6],
                              "title": f"{word}: {', '.join(names[:4])}{f' and {len(names) - 4} more' if len(names) > 4 else ''}",
                              "detail": "" if tone == "up" else "Rated lower, or no longer mentioned enough to score."})

    # --- dates ahead ---
    for tk, (left, e) in soon.items():
        if tk in seen:
            continue
        when = {"BMO": "before the open", "AMC": "after the close"}.get(str(e.get("when") or ""), "")
        items.append({"kind": "event", "ticker": tk, "group": groups[tk], "own": own_word[groups[tk]], "tone": "",
                      "score": {"held": 58, "watch": 46, "signal": 24}[groups[tk]] - 3 * left,
                      "title": f"{tk} reports earnings {'today' if left == 0 else 'tomorrow' if left == 1 else f'in {left} days'}",
                      "detail": " ".join(x for x in (f"{date.fromisoformat(str(e['date'])[:10]):%a %b %d}".replace(" 0", " "), when) if x)})
    for h in holidays or []:
        try:
            left = (date.fromisoformat(h["date"]) - today).days
        except (KeyError, ValueError):
            continue
        if 0 <= left <= 5:
            items.append({"kind": "calendar", "score": 30 - left, "tone": "",
                          "title": f"US market {'closes early' if h.get('kind') == 'early' else 'closed'} {'today' if left == 0 else 'tomorrow' if left == 1 else f'in {left} days'}",
                          "detail": h.get("name") or ""})
    items.sort(key=lambda i: -i["score"])
    spy_c = {b["t"]: b["c"] for b in spy}
    mine = [g for g in groups.values() if g != "signal"]
    return {"ready": True, "items": items[:24], "start": start, "end": end, "sessions": len(days) - 1 - si, "fresh": fresh,
            "since": base["t"] if base else None, "first_visit": base is None,
            "spy_pct": _r((spy_c[end] / spy_c[start] - 1) * 100), "mine": len(mine), "checked": len(groups),
            "no_prices": [t for t in groups if not hist.get(t)]}


def _snapshot(demo: bool, now: float) -> dict:
    reg = regime(demo)
    return {"t": now, "regime": reg.get("label"), "ratings": {r["ticker"]: r.get("rating") for r in _rows() if r.get("ticker")}}


def brief(demo: bool | None = None, now: float | None = None) -> dict[str, Any]:
    demo = _demo() if demo is None else demo
    now = now or time.time()
    base = _baseline(db.kv_get(_brief_key(demo)), now)
    rows = _rows()
    held: dict[str, float] = {}
    for h in db.list_holdings():
        held[h["ticker"]] = held.get(h["ticker"], 0.0) + float(h.get("shares") or 0)
    watch = {w["ticker"]: w.get("target_price") for w in db.list_watch()}
    groups = {t: "held" for t in held}
    groups.update({t: "watch" for t in watch if t not in groups})
    # with nothing of yours to report on, the strongest signals keep the brief useful
    for r in sorted((r for r in rows if r.get("rating") in ("Buy", "Strong Buy") and not r.get("is_degen")), key=lambda r: -(r.get("score") or 0)):
        if len(groups) >= MAX_NAMES or sum(g == "signal" for g in groups.values()) >= 6:
            break
        groups.setdefault(r["ticker"], "signal")
    groups = dict(list(groups.items())[:MAX_NAMES])
    sig = (base and base["t"], tuple(groups.items()), tuple(sorted(held.items())), tuple(sorted((k, v or 0) for k, v in watch.items())),
           _sig(rows), datetime.fromtimestamp(now, ET).date().isoformat())

    def run():
        sectors = _sectors(groups, rows, demo, lookup=True)
        etfs = {e for t in groups if (e := etf_for(t, sectors.get(t)))}
        hist = bars.many(["SPY", *etfs], "5y", demo)        # already loaded for the regime
        hist.update(bars.many(groups, "2y", demo))
        val = {t: n * hist[t][-1]["c"] for t, n in held.items() if hist.get(t)}
        total = sum(val.values())
        if base:
            prev = base.get("ratings") or {}
        else:
            prev = {r["ticker"]: r.get("rating") for r in db.last_two_scans("full")[1] if r.get("ticker")}
        try:
            from stockfinder import server
            cal = server._earnings_cal(False, 14) or []
        except Exception:
            cal = []
        from . import market_calendar as mc
        res = build_brief(base=base, now=now, groups=groups, hist=hist, rows=rows, prev_ratings=prev, regime_now=regime(demo),
                          earnings=cal, watch={k: v for k, v in watch.items() if v}, sectors=sectors,
                          weights={t: 100 * v / total for t, v in val.items()} if total else {},
                          holidays=mc.upcoming_holidays(datetime.fromtimestamp(now, ET).date(), 3))
        return {**res, "demo": demo}
    return _memo(_k("brief", demo), sig, 300, run)


def visit(demo: bool | None = None, now: float | None = None, reset: bool = False) -> dict[str, Any]:
    """Record that the brief was seen. `reset` ("mark as read") starts counting from now."""
    demo = _demo() if demo is None else demo
    now = now or time.time()
    key = _brief_key(demo)
    snap = _snapshot(demo, now)
    base = snap if reset else _baseline(db.kv_get(key), now)
    db.kv_set(key, {"base": base, "cur": snap})
    return {"ok": True}


# ================================================================ compare ======
RANGES = {"1mo": 31, "3mo": 92, "6mo": 183, "ytd": 0, "1y": 366, "2y": 731, "5y": 1827}
WINDOWS = (21, 63, 126)
_TK_RE = re.compile(r"^[A-Z0-9.\-^=]{1,12}$")


def clean_ticker(raw: Any) -> str:
    tk = str(raw or "").upper().strip().lstrip("$")
    if not _TK_RE.match(tk):
        raise LabError("That isn't a valid ticker. Use symbols like NVDA or BRK.B.")
    return tk


def drawdown(xs: Col) -> Col:
    peak, out = None, []
    for x in xs:
        if x is None:
            out.append(None)
            continue
        peak = x if peak is None else max(peak, x)
        out.append((x / peak - 1) * 100)
    return out


def worst_drawdown(dates: list[str], xs: Col) -> dict[str, Any] | None:
    """Deepest fall with its peak, trough and the day the old peak was regained."""
    pts = [(d, x) for d, x in zip(dates, xs) if x is not None]
    if len(pts) < 2:
        return None
    peak, best = 0, (0.0, 0, 0)
    for i, (_, x) in enumerate(pts):
        if x > pts[peak][1]:
            peak = i
        dd = x / pts[peak][1] - 1
        if dd < best[0]:
            best = (dd, peak, i)
    dd, p, t = best
    if dd == 0:
        return {"pct": 0.0, "peak": None, "trough": None, "recovered": None, "recovery_days": None}
    rec = next((i for i in range(t + 1, len(pts)) if pts[i][1] >= pts[p][1]), None)
    return {"pct": _r(dd * 100), "peak": pts[p][0], "trough": pts[t][0], "recovered": pts[rec][0] if rec else None,
            "recovery_days": rec - t if rec else None}


def monthly(dates: list[str], xs: Col) -> list[dict[str, Any]]:
    """Calendar-month returns from month-end closes. The first month is dropped (no
    earlier close to measure from) and an unfinished current month is marked partial."""
    ends: dict[str, tuple[str, float]] = {}
    for d, x in zip(dates, xs):
        if x is not None:
            ends[d[:7]] = (d, x)
    keys = sorted(ends)
    out = []
    for a, b in zip(keys, keys[1:]):
        y, m = int(b[:4]), int(b[5:])
        last_wd = calendar.monthrange(y, m)[1]
        while date(y, m, last_wd).weekday() > 4:
            last_wd -= 1
        # a month is finished once a later month exists or its last weekday has traded
        out.append({"y": y, "m": m, "ret": _r((ends[b][1] / ends[a][1] - 1) * 100),
                    "partial": b == keys[-1] and ends[b][0] < date(y, m, last_wd).isoformat()})
    return out


def capture(own: list[float], bench: list[float], minimum: int = 10) -> dict[str, Any]:
    """Up/down capture from weekly returns: average own return in weeks the benchmark
    rose (fell), as a share of the benchmark's average in those weeks."""
    up = [(a, b) for a, b in zip(own, bench) if b > 0]
    dn = [(a, b) for a, b in zip(own, bench) if b < 0]
    f = lambda ps: _r(100 * sum(a for a, _ in ps) / sum(b for _, b in ps), 0) if len(ps) >= minimum else None  # noqa: E731
    return {"up": f(up), "down": f(dn), "up_n": len(up), "down_n": len(dn)}


def stats(dates: list[str], xs: Col, bench: Col) -> dict[str, Any]:
    """Side-by-side statistics for one ticker over the dates given. Risk-free rate is 0."""
    pts = [(d, x) for d, x in zip(dates, xs) if x is not None]
    out: dict[str, Any] = {"n": max(0, len(pts) - 1), "from": pts[0][0] if pts else None}
    if len(pts) < 2:
        return out
    c = [x for _, x in pts]
    r = ta.returns(c)
    years = (date.fromisoformat(pts[-1][0]) - date.fromisoformat(pts[0][0])).days / 365.25
    out.update(price=_r(c[-1], 4), ret=_r((c[-1] / c[0] - 1) * 100), years=_r(years),
               cagr=_r(((c[-1] / c[0]) ** (1 / years) - 1) * 100) if years >= 0.95 else None)
    if len(r) >= 15:
        m = sum(r) / len(r)
        sd = math.sqrt(sum((x - m) ** 2 for x in r) / (len(r) - 1))
        dsd = math.sqrt(sum(min(x, 0.0) ** 2 for x in r) / len(r))
        out["vol"] = _r(sd * math.sqrt(YEAR) * 100, 1)
        if len(r) >= 60:                      # ratios on a few weeks are noise dressed as a number
            out["sharpe"] = _r(m / sd * math.sqrt(YEAR)) if sd > 1e-12 else None
            out["sortino"] = _r(m / dsd * math.sqrt(YEAR)) if dsd > 1e-12 else None
    both = [(x, y) for x, y in zip(xs, bench) if x is not None and y]
    ra, rb = ta.returns([x for x, _ in both]), ta.returns([y for _, y in both])
    if len(ra) >= 30 and len(ra) == len(rb):
        fit = ols(ra, rb)
        out["beta"] = _r(fit[1]) if fit else None
        out["corr_spy"] = _r(corr(ra, rb))
    wa, wb = dict(weekly(dates, xs)), dict(weekly(dates, bench))
    wk = [d for d in sorted(wa) if d in wb]
    out["capture"] = capture(ta.returns([wa[d] for d in wk]), ta.returns([wb[d] for d in wk]))
    out["dd"] = worst_drawdown(dates, xs)
    full = [m for m in monthly(dates, xs) if not m["partial"]]
    if len(full) >= 2:
        out["best_month"] = max(full, key=lambda m: m["ret"])
        out["worst_month"] = min(full, key=lambda m: m["ret"])
    out["months"] = len(full)
    return out


def ratio_view(dates: list[str], a: Col, b: Col) -> dict[str, Any] | None:
    r = ratio(a, b)
    v = [x for x in r if x is not None]
    if len(v) < 15:
        return None
    m = sum(v) / len(v)
    sd = math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))
    return {"dates": dates, "ratio": [_r(x, 5) for x in r], "mean": _r(m, 5), "sd": _r(sd, 5), "n": len(v),
            "last": _r(v[-1], 5), "z": _r((v[-1] - m) / sd) if sd > 1e-12 else None,
            "pct": _r(100 * sum(x <= v[-1] for x in v) / len(v), 0), "chg": _r((v[-1] / v[0] - 1) * 100)}


def compare_from(hist: dict[str, list[dict]], tickers: list[str], rng: str, win: int, today: date) -> dict[str, Any]:
    """Everything the Compare page draws. Every ticker is read on SPY's trading days,
    so a coin's weekend move lands in Monday's return and all rows use 252 days a year."""
    dates, cols = align(hist)
    if not dates:
        raise LabError("S&P 500 history isn't available right now, and the comparison is measured against it. Try again shortly.")
    start = (date(today.year - 1, 12, 31) if rng == "ytd" else today - timedelta(days=RANGES[rng])).isoformat()
    # include the last close on or before the start date so the first return is a full one
    s = max(0, bisect.bisect_right(dates, start) - 1)
    have = [t for t in tickers if sum(x is not None for x in cols.get(t, [])[s:]) >= 2]
    cut = lambda col: col[s:]                                                    # noqa: E731
    d = cut(dates)
    step = 5 if len(d) > 800 else 1                     # weekly points are plenty for a 5-year line
    keep = [i for i in range(len(d)) if (len(d) - 1 - i) % step == 0]
    thin = lambda col, dp=3: [_r(col[i], dp) for i in keep]                      # noqa: E731
    out: dict[str, Any] = {"range": rng, "win": win, "tickers": have, "missing": [t for t in tickers if t not in have],
                           "dates": [d[i] for i in keep], "as_of": d[-1], "late": {}, "close": {}, "pct": {}, "dd": {},
                           "vol": {}, "corr": {}, "stats": {}, "months": {}}
    ref = have if "SPY" in have else have + ["SPY"]
    for t in ref:
        col = cut(cols[t])
        first = next(x for x in col if x is not None)
        if t in have:
            k = next(i for i, x in enumerate(col) if x is not None)
            if k > 5:
                out["late"][t] = d[k]
            out["close"][t] = thin(col, 4)
            out["pct"][t] = thin([None if x is None else (x / first - 1) * 100 for x in col], 2)
            out["dd"][t] = thin(drawdown(col), 2)
            out["vol"][t] = thin(cut(rolling_vol(cols[t], win)), 1)
            out["corr"][t] = {o: thin(cut(rolling_corr(cols[t], cols[o], win)), 2) for o in ref if o != t}
            out["months"][t] = monthly(dates, cols[t])
        out["stats"][t] = stats(d, col, cut(cols["SPY"]))
    m = []
    for a in have:
        line = []
        for b in have:
            both = [(x, y) for x, y in zip(cut(cols[a]), cut(cols[b])) if x is not None and y is not None]
            line.append(1.0 if a == b else _r(corr(ta.returns([x for x, _ in both]), ta.returns([y for _, y in both]))
                                              if len(both) >= 15 else None))
        m.append(line)
    out["matrix"] = m
    out["ratios"] = {f"{a}/{b}": {k: v for k, v in (ratio_view(out["dates"], out["close"][a], out["close"][b]) or {}).items() if k != "dates"}
                     for a in have for b in have if a != b}
    return out


def compare(tickers: str | list[str], rng: str = "1y", win: int = 63, demo: bool | None = None) -> dict[str, Any]:
    from . import desk
    demo = _demo() if demo is None else demo
    tks = desk.clean_tickers(tickers)
    if rng not in RANGES:
        raise LabError("Pick a range of 1mo, 3mo, 6mo, ytd, 1y, 2y or 5y.")
    if win not in WINDOWS:
        raise LabError("Pick a window of 21, 63 or 126 days.")

    def run():
        got = bars.many(["SPY"] + tks, "5y", demo)
        res = compare_from(got, tks, rng, win, date.today())
        by = {r.get("ticker"): r for r in _rows()}
        for t in res["tickers"]:
            r = by.get(t) or {}
            res["stats"][t].update(name=r.get("name"), rating=r.get("rating"), score=r.get("score"))
        return {**res, "demo": demo}
    # names Yahoo didn't answer for are retried within a minute
    return _memo(_k("cmp", demo), (tuple(tks), rng, win, _sig(_rows()), date.today()), 600, run,
                 ok=lambda r: not r.get("missing"))


# ================================================================= crypto ======
# Yahoo reuses short symbols for unrelated coins, so only well-known pairs are looked up.
COINS = {"BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "AVAX", "LINK", "DOT", "LTC", "BCH", "TRX"}
STABLE = {"USDT", "USDC", "DAI", "USDE", "FDUSD", "USDS", "PYUSD", "TUSD", "USD1", "BUSD"}


def at_or_before(bs: list[dict], day: str) -> float | None:
    i = bisect.bisect_right([b["t"] for b in bs], day) - 1
    return bs[i]["c"] if i >= 0 else None


def coin_row(bs: list[dict]) -> dict[str, Any]:
    """Momentum by calendar days, because coins trade on weekends (30 bars = 30 days, not six weeks)."""
    last = date.fromisoformat(bs[-1]["t"])
    px = bs[-1]["c"]
    c = [b["c"] for b in bs]

    def back(n: int) -> float | None:
        p = at_or_before(bs, (last - timedelta(days=n)).isoformat())
        return _r((px / p - 1) * 100) if p else None
    year = [b["h"] for b in bs if b["t"] > (last - timedelta(days=365)).isoformat()]
    s50, s200 = ta.sma(c, 50)[-1], ta.sma(c, 200)[-1]
    r = ta.returns(c[-31:])
    m = sum(r) / len(r) if r else 0
    return {"d7": back(7), "d30": back(30), "d90": back(90), "ytd": _r(ytd(bs)), "y1": back(365),
            "vs50": _r((px / s50 - 1) * 100, 1) if s50 else None, "vs200": _r((px / s200 - 1) * 100, 1) if s200 else None,
            "rsi": _r(ta.rsi(c)[-1], 0) if len(c) > 15 else None, "from_high": _r((px / max(year) - 1) * 100, 1) if year else None,
            "vol": _r(math.sqrt(sum((x - m) ** 2 for x in r) / (len(r) - 1) * 365) * 100, 0) if len(r) >= 20 else None,
            "spark": [_r(x, 6) for x in c[-90:]]}


def crypto_from(hist: dict[str, list[dict]], majors: list[dict], stocks: list[str]) -> dict[str, Any]:
    btc, eth = hist.get("BTC-USD") or [], hist.get("ETH-USD") or []
    out: dict[str, Any] = {"ready": bool(btc), "notes": []}
    # --- dominance within the coins we already have ---
    caps = [(m["symbol"], float(m["market_cap"])) for m in majors if m.get("market_cap")]
    tot = sum(v for _, v in caps)
    ex = sum(v for s, v in caps if s not in STABLE)
    share = lambda s, base: _r(100 * sum(v for k, v in caps if k == s) / base, 1) if base else None    # noqa: E731
    out["dominance"] = {"btc": share("BTC", tot), "eth": share("ETH", tot), "btc_ex": share("BTC", ex), "n": len(caps),
                        "stable": _r(100 * (tot - ex) / tot, 1) if tot else None} if len(caps) >= 5 else None
    # --- momentum table; a pair whose price disagrees with CoinGecko is the wrong coin ---
    rows = []
    for m in majors:
        bs = hist.get(f"{m['symbol']}-USD") if m["symbol"] in COINS else None
        row = {k: m.get(k) for k in ("symbol", "name", "price", "change_24h", "change_7d", "market_cap", "ath", "ath_change_pct", "ath_date")}
        if bs and m.get("price") and abs(bs[-1]["c"] / float(m["price"]) - 1) > 0.1:
            bs = None
        rows.append({**row, **(coin_row(bs) if bs else {}), "history": bool(bs)})
    out["coins"] = rows
    if not btc:
        out["notes"].append("Bitcoin price history isn't available right now, so the charts below are empty.")
        return out
    # --- drawdown from the highest close we hold ---
    dd = drawdown([b["c"] for b in btc])
    cut = (date.fromisoformat(btc[-1]["t"]) - timedelta(days=1096)).isoformat()
    pick = [i for i in range(len(btc)) if btc[i]["t"] >= cut and (len(btc) - 1 - i) % 4 == 0]
    hi = max(btc, key=lambda b: b["c"])
    cg = next((m for m in majors if m["symbol"] == "BTC"), {})
    out["drawdown"] = {"pts": [[btc[i]["t"], _r(dd[i], 1)] for i in pick], "now": _r(dd[-1], 1), "high": hi["c"], "high_date": hi["t"],
                       "since": btc[0]["t"], "worst": _r(min(dd), 1), "ath": cg.get("ath"), "ath_pct": _r(cg.get("ath_change_pct"), 1),
                       "ath_date": cg.get("ath_date")}
    # --- ETH/BTC on shared calendar days ---
    if eth:
        e = {b["t"]: b["c"] for b in eth}
        pr = [(b["t"], e[b["t"]] / b["c"]) for b in btc if b["t"] in e and b["c"]]
        yr = (date.fromisoformat(btc[-1]["t"]) - timedelta(days=365)).isoformat()
        pr = [p for p in pr if p[0] >= yr]
        v = [x for _, x in pr]
        if len(v) > 60:
            back = [x for d, x in pr if d <= (date.fromisoformat(pr[-1][0]) - timedelta(days=90)).isoformat()]
            out["ethbtc"] = {"pts": [[d, _r(x, 6)] for d, x in pr[::-2][::-1]], "last": _r(v[-1], 6), "mean": _r(sum(v) / len(v), 6),
                             "pct": _r(100 * sum(x <= v[-1] for x in v) / len(v), 0), "chg90": _r((v[-1] / back[-1] - 1) * 100, 1) if back else None}
    # --- links with stocks: coins sampled on stock trading days ---
    dates, cols = align({k: v for k, v in hist.items()})
    if not dates:
        out["notes"].append("S&P 500 history isn't available, so the stock comparisons are missing.")
        return out
    b = cols["BTC-USD"]
    out["rolling"] = {"win": 63, "dates": dates[-504:][::2], **{t: [_r(x) for x in rolling_corr(b, cols[t], 63)[-504:][::2]]
                                                             for t in ("QQQ", "SPY") if t in cols}}
    links = []
    for t in ["ETH-USD", "SPY", "QQQ"] + stocks:
        col = cols.get(t)
        if not col:
            continue
        row: dict[str, Any] = {"ticker": t, "vol": _r(rolling_vol(col, 30)[-1], 0)}
        for n in (30, 90, 252):
            pair = [(x, y) for x, y in zip(col[-n - 1:], b[-n - 1:]) if x is not None and y is not None]
            ra, rb = ta.returns([x for x, _ in pair]), ta.returns([y for _, y in pair])
            row[f"c{n}"] = _r(corr(ra, rb)) if len(ra) >= n * 0.8 and len(ra) == len(rb) else None
            if n == 90 and row["c90"] is not None:
                fit = ols(ra, rb)
                row["beta"] = _r(fit[1]) if fit else None
        row["m1"] = _r(ta.change([x for x in col if x is not None], MONTH), 1)
        links.append(row)
    out["links"] = links
    out["btc_vol"] = _r(rolling_vol(b, 30)[-1], 0)
    out["btc_m1"] = _r(ta.change([x for x in b if x is not None], MONTH), 1)
    return out


def crypto_lab(demo: bool | None = None) -> dict[str, Any]:
    demo = _demo() if demo is None else demo
    rows = _rows()
    scanned = {r.get("ticker") for r in rows}
    stocks = CRYPTO_STOCKS[:4] + [t for t in CRYPTO_STOCKS[4:] if t in scanned]

    def run():
        from stockfinder import server
        majors = [m for m in (server._crypto_data() or {}).get("majors") or [] if m.get("symbol")]
        pairs = [f"{m['symbol']}-USD" for m in majors if m["symbol"] in COINS][:12]
        hist = bars.many(dict.fromkeys(["SPY", "QQQ", "BTC-USD", "ETH-USD"] + pairs + stocks), "5y", demo)
        res = crypto_from(hist, majors, stocks)
        if not res["ready"] and not majors:
            raise LabError("Neither CoinGecko nor Yahoo answered, so there's no crypto history to show right now.")
        return {**res, "stocks": stocks, "scanned": sorted(t for t in stocks if t in scanned), "demo": demo}
    try:
        return cache.get(_k("crypto:" + ",".join(stocks), demo), 900, run, not demo)
    except LabError as e:
        return {"ready": False, "notes": [str(e)], "coins": [], "demo": demo}


def on_scan(_res: dict) -> None:
    """Refill the slow pieces after a scan so the next dashboard visit is instant."""
    demo = _demo()
    for fn in (regime, rrg):
        try:
            fn(demo)
        except Exception:
            pass
