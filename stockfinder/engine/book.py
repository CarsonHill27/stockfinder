"""The portfolio as one thing: performance, risk, stress tests, what-ifs and sell rules.

Three ideas run through this file:

* **One book.** Holdings, cash and account size come from engine/risk.py, so
  the totals here match the Exposure panel and the rest of the app.
* **Today's holdings, held all along.** Performance and risk replay the
  *current* share counts over past prices. That describes the book you own now.
  It isn't your track record, which is what the daily snapshots are for.
* **Say what's missing.** A holding with too little price history is left out of
  a calculation and named, never quietly treated as riskless.

Prices are split-adjusted but not dividend-adjusted (see bars.py), for the
holdings and for SPY alike. Pure stdlib maths; nothing here places orders.
"""
from __future__ import annotations

import json
import math
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Callable, Iterable

from .. import db
from ..config import CONFIG
from . import bars as bars_mod
from . import market_calendar, risk, ta

YEAR = 252
MONTH = 21
Z95 = 1.6448536269514722            # 95th percentile of a normal distribution
ES95 = 2.0627128075074257           # average of a normal's worst 5%, in standard deviations
RANGES = {"1m": 21, "3m": 63, "6m": 126, "1y": 252}
LOOKS = (126, 252, 504)
MIN_OBS = 60                        # fewest shared days worth estimating a covariance from
CLUSTER_AT = 0.6
RF_FALLBACK = 0.04
ADV_SHARE = 0.10
MIN_CURVE_DAYS = 5


class BookError(ValueError):
    """Bad input; the message is shown as-is."""


# ---------------------------------------------------------------- helpers ---
def _r(x: float | None, d: int = 2) -> float | None:
    return None if x is None or not math.isfinite(x) else round(x + 0.0, d)


_memo_store: dict[tuple, tuple[float, Any]] = {}
_memo_lock = threading.Lock()


def _memo(key: tuple, ttl: float, fn: Callable[[], Any]) -> Any:
    now = time.time()
    with _memo_lock:
        hit = _memo_store.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _memo_lock:
        if len(_memo_store) > 200:
            _memo_store.clear()
        _memo_store[key] = (now, val)
    return val


def clear() -> None:
    with _memo_lock:
        _memo_store.clear()
    _no_data.clear()


def _today() -> date:
    from . import jobs
    return jobs.now_et().date()


def quantile(xs: Iterable[float], q: float) -> float:
    """Linear interpolation between order statistics (same rule as numpy's default)."""
    s = sorted(xs)
    if not s:
        raise ValueError("no data")
    k = (len(s) - 1) * q
    lo = math.floor(k)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs)


def _sd(xs: list[float]) -> float | None:
    if len(xs) < 2:
        return None
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


# ------------------------------------------------------------------- maths ---
def covariance(series: list[list[float]]) -> list[list[float]]:
    """Sample covariance matrix (n-1) of equal-length return series."""
    n = len(series[0]) if series else 0
    if n < 2:
        raise ValueError("need at least two observations")
    dev = []
    for s in series:
        m = _mean(s)
        dev.append([x - m for x in s])
    k = len(series)
    out = [[0.0] * k for _ in range(k)]
    for i in range(k):
        for j in range(i, k):
            out[i][j] = out[j][i] = sum(a * b for a, b in zip(dev[i], dev[j])) / (n - 1)
    return out


def decompose(x: list[float], cov: list[list[float]]) -> tuple[float, list[float]]:
    """(sigma, contributions) for exposures x. Contribution i is
    x_i * (cov @ x)_i / sigma, so the contributions add up to sigma exactly."""
    sx = [sum(c * v for c, v in zip(row, x)) for row in cov]
    var = sum(v * s for v, s in zip(x, sx))
    if var <= 0:
        return 0.0, [0.0] * len(x)
    sigma = math.sqrt(var)
    return sigma, [v * s / sigma for v, s in zip(x, sx)]


def beta_alpha(rp: list[float], rm: list[float], rf_daily: float = 0.0) -> dict | None:
    """Least-squares beta, annualised alpha over the risk-free rate, and alpha's t-stat."""
    n = len(rp)
    if n < 20 or n != len(rm):
        return None
    mp, mm = _mean(rp), _mean(rm)
    sxx = sum((m - mm) ** 2 for m in rm)
    if sxx <= 0:
        return None
    b = sum((p - mp) * (m - mm) for p, m in zip(rp, rm)) / sxx
    a = (mp - rf_daily) - b * (mm - rf_daily)
    rss = sum(((p - rf_daily) - a - b * (m - rf_daily)) ** 2 for p, m in zip(rp, rm))
    s2 = rss / (n - 2)
    se = math.sqrt(s2 * (1 / n + (mm - rf_daily) ** 2 / sxx))
    syy = sum((p - mp) ** 2 for p in rp)
    return {"beta": b, "alpha": a * YEAR, "alpha_t": a / se if se > 1e-15 else None,
            "r2": 1 - rss / syy if syy > 0 else None, "n": n}


def var_cvar(pnl: list[float], level: float = 0.95) -> tuple[float, float]:
    """Historical VaR and CVaR as positive losses."""
    cut = quantile(pnl, 1 - level)
    tail = [p for p in pnl if p <= cut + 1e-12]
    return max(0.0, -cut), max(0.0, -_mean(tail))


def cluster(corr: list[list[float]], cut: float = CLUSTER_AT) -> tuple[list[int], list[list[int]]]:
    """Average-linkage clustering. Returns (display order, groups whose average
    correlation is at least `cut`)."""
    groups = [[i] for i in range(len(corr))]
    if not groups:
        return [], []
    cuts = None
    while len(groups) > 1:
        best, pair = -9.0, (0, 1)
        for a in range(len(groups)):
            for b in range(a + 1, len(groups)):
                avg = sum(corr[i][j] for i in groups[a] for j in groups[b]) / (len(groups[a]) * len(groups[b]))
                if avg > best:
                    best, pair = avg, (a, b)
        if cuts is None and best < cut:
            cuts = [list(g) for g in groups]
        a, b = pair
        groups[a] = groups[a] + groups[b]
        del groups[b]
    return groups[0], (cuts if cuts is not None else [list(groups[0])])


# -------------------------------------------------------------- the book ---
# (ticker, shares, cost, days held, take profit, stop loss, trailing stop)
_SAMPLE = [("VTI", 28, 262.40, 610, None, None, None), ("NVDA", 32, 121.50, 402, 80.0, None, 18.0),
           ("AAPL", 18, 214.30, 240, None, -10.0, None), ("MSFT", 7, 468.90, 351, None, None, None),
           ("KO", 45, 63.80, 505, None, None, None), ("SOFI", 160, 16.10, 48, None, -15.0, None),
           ("PLTR", 40, 44.20, 130, 60.0, None, None), ("AMD", 12, 181.70, 21, None, None, None)]
_SAMPLE_CASH = 3200.0


def _sample_rows(quote_fn: Callable) -> list[dict]:
    """Holdings-shaped rows for demo mode. They exist in memory only."""
    out = []
    today = _today()
    for i, (tk, sh, cost, held, tp, sl, ts) in enumerate(_SAMPLE):
        b = bars_mod.get(tk, "1y", True)
        q = quote_fn(tk) or {}
        px = float(q.get("price") or b[-1]["c"])
        day = q.get("day_change_pct")
        if day is None and len(b) > 1:
            day = (b[-1]["c"] / b[-2]["c"] - 1) * 100
        n = min(len(b), max(2, int(held * YEAR / 365)))
        value, basis = px * sh, cost * sh
        out.append({"id": -(i + 1), "ticker": tk, "shares": float(sh), "cost_basis": cost, "price": round(px, 4),
                    "market_value": round(value, 2), "cost": round(basis, 2), "unrealized": round(value - basis, 2),
                    "unrealized_pct": round((value / basis - 1) * 100, 2), "day_change_pct": _r(day),
                    "day_change_val": round(value - value / (1 + (day or 0) / 100), 2),
                    "peak_price": max([x["c"] for x in b[-n:]] + [px]),
                    "bought_at": (today - timedelta(days=held)).isoformat(), "notes": "", "take_profit_pct": tp,
                    "stop_loss_pct": sl, "trailing_stop_pct": ts, "source": "sample"})
    total = sum(r["market_value"] for r in out)
    for r in out:
        r["weight_pct"] = round(r["market_value"] / total * 100, 2)
    return sorted(out, key=lambda r: -r["market_value"])


def load(quote_fn: Callable | None = None, demo: bool | None = None) -> dict:
    """The current book: `rows` (one per holding row), plus the merged
    positions / cash / account dict risk.exposure works from."""
    demo = risk._demo() if demo is None else demo
    base = quote_fn or risk._default_quote_fn()
    seen: dict[str, Any] = {}

    def qf(tk: str) -> Any:            # both readers below see the same prices, so totals agree
        if tk not in seen:
            seen[tk] = base(tk)
        return seen[tk]

    if demo and not db.list_holdings():
        rows = _sample_rows(qf)
        invested = sum(r["market_value"] for r in rows)
        pos = [{"ticker": r["ticker"], "value": r["market_value"], "price": r["price"], "shares": r["shares"]}
               for r in rows]
        bk = {"positions": pos, "invested": invested, "cash": _SAMPLE_CASH, "account": invested + _SAMPLE_CASH,
              "basis": "sample", "basis_note": "Made-up sample book for demo mode."}
        return {**bk, "rows": rows, "sample": True, "demo": True, "quotes": seen}
    from . import portfolio
    rows = portfolio.value_portfolio(qf)["holdings"]
    bk = risk._positions("portfolio", qf)
    return {**bk, "rows": rows, "sample": False, "demo": demo, "quotes": seen}


def _values(bk: dict) -> dict[str, float]:
    return {p["ticker"]: p["value"] for p in bk["positions"] if p["value"] > 0}


def _base(bk: dict) -> float:
    """What weights are a share of: the whole account when cash is known."""
    invested = sum(_values(bk).values())
    return bk["account"] if bk.get("cash") is not None and bk["cash"] >= 0 else invested


def _print(bk: dict) -> tuple:
    return (bk["demo"], bk["sample"], round(bk.get("cash") or 0, 2), str(db.DB_PATH),
            tuple(sorted((p["ticker"], round(p["value"], 2)) for p in bk["positions"])))


def _empty(bk: dict) -> dict | None:
    if _values(bk):
        return None
    return {"empty": True, "demo": bk["demo"], "sample": False,
            "message": "Add a holding or link a brokerage and this fills in."}


def _meta(bk: dict) -> dict:
    return {"demo": bk["demo"], "sample": bk["sample"], "invested": _r(sum(_values(bk).values())),
            "account": _r(bk["account"]), "cash": _r(bk["cash"]), "basis": bk["basis"], "basis_note": bk["basis_note"]}


def exposure(quote_fn: Callable | None = None, demo: bool | None = None) -> dict:
    """risk.exposure for whichever book the page is showing."""
    bk = load(quote_fn, demo)
    return {**risk.exposure(demo=bk["demo"], _book=bk), "sample": bk["sample"]}


# --------------------------------------------------------- price history ---
_no_data: dict[str, float] = {}


def history(tickers: Iterable[str], demo: bool, rng: str = "5y") -> dict:
    """Closes of every ticker on SPY's trading days: {grid, close: {tk: [...]}, vol, missing}."""
    now = time.time()
    want = list(dict.fromkeys(["SPY", *tickers]))
    ask = [t for t in want if demo or now - _no_data.get(t, 0) > 600]
    got = bars_mod.many(ask, rng, demo)
    for t in ask:
        if t not in got:
            _no_data[t] = now           # a delisted name would otherwise cost a timeout on every load
    if got.get("SPY"):
        grid = [b["t"] for b in got["SPY"]]
    else:                               # weekday filter: crypto trades on weekends
        grid = sorted({b["t"] for v in got.values() for b in v if date.fromisoformat(b["t"]).weekday() < 5})
    close, vol = {}, {}
    for tk, bs in got.items():
        c = {b["t"]: b["c"] for b in bs if b["c"] > 0}
        close[tk] = [c.get(d) for d in grid]
        vol[tk] = [b.get("v") or 0 for b in bs[-20:]]
    return {"grid": grid, "close": close, "vol": vol, "bars": got, "missing": [t for t in want if t not in got]}


def aligned(hist: dict, tickers: list[str], look: int, need: int | None = None) -> dict:
    """Daily returns on the days every included ticker has. A name with less
    than half the window (at least MIN_OBS) is left out so one new listing
    doesn't shrink the sample for everything else."""
    grid = hist["grid"]
    need = need or max(MIN_OBS, look // 2)
    start = max(1, len(grid) - look)
    rets: dict[str, dict[int, float]] = {}
    out_short = []
    for tk in tickers:
        c = hist["close"].get(tk) or []
        r = {i: c[i] / c[i - 1] - 1 for i in range(start, len(c)) if c[i] and c[i - 1]}
        if len(r) >= need:
            rets[tk] = r
        else:
            out_short.append(tk)
    days = [i for i in range(start, len(grid)) if all(i in r for r in rets.values())] if rets else []
    if len(days) < MIN_OBS:
        return {"tickers": [], "days": [], "r": {}, "spy": None, "excluded": list(tickers)}
    spy = hist["close"].get("SPY")
    ok = spy and all(spy[i] and spy[i - 1] for i in days)
    return {"tickers": list(rets), "days": days, "r": {t: [r[i] for i in days] for t, r in rets.items()},
            "spy": [spy[i] / spy[i - 1] - 1 for i in days] if ok else None, "excluded": out_short}


def risk_free(demo: bool) -> dict:
    """Annual risk-free rate: the 13-week T-bill yield when Yahoo has it."""
    if not demo and time.time() - _no_data.get("^IRX", 0) > 600:
        b = bars_mod.get("^IRX", "1y", False)
        if b and 0 <= b[-1]["c"] < 25:
            return {"rate": b[-1]["c"] / 100, "source": f"13-week T-bill, {b[-1]['t']}"}
        _no_data["^IRX"] = time.time()
    return {"rate": RF_FALLBACK, "source": "assumed"}


def measured_betas(hist: dict, tickers: list[str], demo: bool, rows: dict | None = None) -> dict[str, dict]:
    """Beta per ticker with where it came from: a year of returns against SPY,
    else the quoted beta, else an assumed 1.0."""
    out: dict[str, dict] = {}
    need = []
    for tk in tickers:
        a = aligned(hist, [tk], YEAR, MIN_OBS)
        ba = beta_alpha(a["r"][tk], a["spy"]) if a["spy"] else None
        if ba:
            out[tk] = {"beta": ba["beta"], "how": "measured", "n": ba["n"]}
        else:
            need.append(tk)
    if need:
        quoted = risk.betas_for(need, rows, demo) if hist["close"].get("SPY") or demo else {}
        for tk in need:
            b = quoted.get(tk)
            out[tk] = {"beta": b if b is not None else 1.0, "how": "quoted" if b is not None else "assumed", "n": 0}
    return out


# ------------------------------------------------------------ performance ---
def _drawdowns(vals: list[float]) -> list[float]:
    peak, out = vals[0], []
    for v in vals:
        peak = max(peak, v)
        out.append((v / peak - 1) * 100)
    return out


def backcast(shares: dict[str, float], hist: dict, n: int, rf: float) -> dict:
    """What today's share counts would have been worth on each of the last n days."""
    grid = hist["grid"]
    n = min(n, len(grid) - 1)
    if n < 5:
        return {"error": "Not enough price history to replay these holdings yet."}
    s0 = len(grid) - 1 - n
    path: dict[str, list[float]] = {}
    left_out = []
    for tk, sh in shares.items():
        c = hist["close"].get(tk) or []
        first = next((c[i] for i in range(s0, max(-1, s0 - 6), -1) if c and c[i]), None)
        if first is None:
            left_out.append(tk)
            continue
        vals, last = [], first
        for i in range(s0, len(grid)):
            last = c[i] or last         # carry the last price over a missing day
            vals.append(last)
        path[tk] = vals
    if not path:
        return {"error": "None of these holdings has price history back to the start of this window."}
    dates = grid[s0:]
    value = [sum(shares[t] * p[i] for t, p in path.items()) for i in range(len(dates))]
    rp = ta.returns(value)
    spy = hist["close"].get("SPY")
    spy = spy[s0:] if spy and all(spy[s0:]) else None
    rm = ta.returns(spy) if spy else None
    sd = _sd(rp) or 0.0
    vol = sd * math.sqrt(YEAR)
    mean = _mean(rp) * YEAR
    dd = _drawdowns(value)
    ti = min(range(len(dd)), key=lambda i: dd[i])
    pi = max(range(ti + 1), key=lambda i: value[i])
    ba = beta_alpha(rp, rm, rf / YEAR) if rm else None
    sharpe = (mean - rf) / vol if vol > 1e-9 else None
    cap = {}
    for name, sign in (("up", 1), ("down", -1)):
        d = [(p, m) for p, m in zip(rp, rm or []) if m * sign > 0]
        cap[name] = _r(sum(p for p, _ in d) / sum(m for _, m in d) * 100, 0) if len(d) >= 8 else None
    contrib = sorted(({"ticker": t, "dollars": _r(shares[t] * (p[-1] - p[0])),
                       "points": _r(shares[t] * (p[-1] - p[0]) / value[0] * 100),
                       "ret": _r((p[-1] / p[0] - 1) * 100)} for t, p in path.items()), key=lambda x: -x["dollars"])

    def day(i: int) -> dict:
        moves = {t: shares[t] * (p[i + 1] - p[i]) for t, p in path.items()}
        drv = (max if rp[i] >= 0 else min)(moves, key=lambda t: moves[t])
        return {"date": dates[i + 1], "pct": _r(rp[i] * 100), "dollars": _r(value[i + 1] - value[i]),
                "spy": _r(rm[i] * 100) if rm else None, "driver": drv, "driver_dollars": _r(moves[drv])}
    order = sorted(range(len(rp)), key=lambda i: rp[i])
    k = min(5, len(rp) // 4)
    months: dict[str, list[float]] = {}
    for i, r in enumerate(rp):
        m = months.setdefault(dates[i + 1][:7], [1.0, 1.0])
        m[0] *= 1 + r
        m[1] *= 1 + (rm[i] if rm else 0)
    return {
        "dates": dates, "value": [_r(v) for v in value], "drawdown": [_r(x) for x in dd],
        "book": [_r((v / value[0] - 1) * 100) for v in value],
        "spy": [_r((v / spy[0] - 1) * 100) for v in spy] if spy else None,
        "spy_drawdown": [_r(x) for x in _drawdowns(spy)] if spy else None,
        "days": len(rp), "left_out": left_out,
        "stats": {
            "ret": _r((value[-1] / value[0] - 1) * 100), "spy_ret": _r((spy[-1] / spy[0] - 1) * 100) if spy else None,
            "dollars": _r(value[-1] - value[0]), "vol": _r(vol * 100, 1),
            "spy_vol": _r((_sd(rm) or 0) * math.sqrt(YEAR) * 100, 1) if rm else None,
            "sharpe": _r(sharpe), "sharpe_se": _r(math.sqrt((YEAR + sharpe ** 2 / 2) / len(rp))) if sharpe is not None else None,
            "max_dd": _r(dd[ti]), "dd_peak": dates[pi], "dd_trough": dates[ti],
            "spy_max_dd": _r(min(_drawdowns(spy))) if spy else None,
            "beta": _r(ba["beta"]) if ba else None, "alpha": _r(ba["alpha"] * 100, 1) if ba else None,
            "alpha_t": _r(ba["alpha_t"], 1) if ba else None, "r2": _r(ba["r2"]) if ba else None,
            "up_capture": cap["up"], "down_capture": cap["down"]},
        "contribution": contrib, "best": [day(i) for i in reversed(order[-k:])], "worst": [day(i) for i in order[:k]],
        "months": [{"month": m, "book": _r((a - 1) * 100), "spy": _r((b - 1) * 100) if rm else None}
                   for m, (a, b) in months.items()],
    }


def performance(rng: str = "1y", quote_fn: Callable | None = None, demo: bool | None = None) -> dict:
    if rng not in RANGES:
        raise BookError(f"Range should be one of {', '.join(RANGES)}.")
    bk = load(quote_fn, demo)
    if _empty(bk):
        return _empty(bk)

    def build() -> dict:
        shares = {p["ticker"]: float(p["shares"] or 0) for p in bk["positions"] if p["value"] > 0}
        hist = history(shares, bk["demo"])
        rf = risk_free(bk["demo"])
        return {**backcast(shares, hist, RANGES[rng], rf["rate"]), "rf": rf, "no_data": [t for t in shares if t in hist["missing"]]}
    out = _memo(("perf", rng, _print(bk)), 300, build)
    return {**_meta(bk), "range": rng, **out, "actual": actual_curve(bk["demo"])}


# ------------------------------------------------------------------- risk ---
def _measure(values: dict[str, float], al: dict, base: float) -> dict | None:
    """Volatility, beta, VaR and diversification of a set of $ positions, on
    the sample in `al`. Dollar figures; percentages are of `base`."""
    tks = [t for t in al["tickers"] if values.get(t)]
    if not tks or base <= 0:
        return None
    x = [values[t] for t in tks]
    cov = covariance([al["r"][t] for t in tks])
    sd, contrib = decompose(x, cov)
    vols = [math.sqrt(max(0.0, cov[i][i])) for i in range(len(tks))]
    inv = sum(x)
    pnl = [sum(v * al["r"][t][d] for t, v in zip(tks, x)) for d in range(len(al["days"]))]
    h_var, h_cvar = var_cvar(pnl)
    ba = beta_alpha([p / inv for p in pnl], al["spy"]) if al["spy"] else None
    dr = sum(v * s for v, s in zip(x, vols)) / sd if sd > 0 else 1.0
    hhi = sum((v / inv) ** 2 for v in x)
    return {"tickers": tks, "cov": cov, "sd": sd, "contrib": contrib, "vols": vols, "pnl": pnl,
            "vol_pct": sd * math.sqrt(YEAR) / base * 100, "vol_holdings_pct": sd * math.sqrt(YEAR) / inv * 100,
            "beta_holdings": ba["beta"] if ba else None, "beta": ba["beta"] * inv / base if ba else None,
            "hist": (h_var, h_cvar), "param": (Z95 * sd, ES95 * sd), "eff_bets": dr * dr, "hhi": hhi,
            "covered": inv}


def risk_report(look: int = YEAR, quote_fn: Callable | None = None, demo: bool | None = None) -> dict:
    if look not in LOOKS:
        raise BookError("Lookback should be 126, 252 or 504 trading days.")
    bk = load(quote_fn, demo)
    if _empty(bk):
        return _empty(bk)
    return {**_meta(bk), **_memo(("risk", look, _print(bk)), 300, lambda: _risk_build(bk, look))}


def _month_pnl(values: dict[str, float], tks: list[str], hist: dict, look: int) -> list[float]:
    """P&L of today's $ positions over every 21-day stretch in the window."""
    n = len(hist["grid"])
    cs = [(values[t], hist["close"][t]) for t in tks]
    return [sum(v * (c[i] / c[i - MONTH] - 1) for v, c in cs) for i in range(max(MONTH, n - look), n)
            if all(c[i] and c[i - MONTH] for _, c in cs)]


def _risk_build(bk: dict, look: int) -> dict:
    values, base = _values(bk), _base(bk)
    invested = sum(values.values())
    hist = history(values, bk["demo"])
    al = aligned(hist, list(values), look)
    m = _measure(values, al, base)
    if not m:
        return {"error": f"Not enough shared price history yet. Risk needs at least {MIN_OBS} trading days "
                         "on the same dates for each holding.", "excluded": al["excluded"], "look": look}
    tks = m["tickers"]
    ann = math.sqrt(YEAR)
    risk_rows = sorted(({
        "ticker": t, "value": _r(values[t]), "weight": _r(values[t] / m["covered"] * 100),
        "risk": _r(c / m["sd"] * 100 if m["sd"] else 0), "vol": _r(v * ann * 100, 1),
        "points": _r(c * ann / base * 100), "marginal": _r(c / values[t] * ann * 100, 1),
        "dollars": _r(c * ann)} for t, c, v in zip(tks, m["contrib"], m["vols"])), key=lambda r: -r["risk"])
    month = _month_pnl(values, tks, hist, max(look, 2 * YEAR))
    m_hist = var_cvar(month) if len(month) >= 60 else (None, None)
    vols = m["vols"]
    corr = [[1.0 if i == j else max(-1.0, min(1.0, m["cov"][i][j] / (vols[i] * vols[j]))) if vols[i] and vols[j] else 0.0
             for j in range(len(tks))] for i in range(len(tks))]
    order, groups = cluster(corr)
    big = set(sorted(tks, key=lambda t: -values[t])[:16])          # what fits on screen
    show = [i for i in order if tks[i] in big]
    pairs = [corr[i][j] for i in range(len(tks)) for j in range(i)]
    liq = []
    for p in bk["positions"]:
        t = p["ticker"]
        v = hist["vol"].get(t) or []
        adv = _mean(v) if len(v) >= 5 and any(v) else None
        if t in values:
            liq.append({"ticker": t, "shares": p["shares"], "adv": _r(adv, 0),
                        "days": _r(p["shares"] / (adv * ADV_SHARE), 4) if adv else None})
    recent = m["pnl"][-30:]
    edges = [min(m["pnl"]), max(m["pnl"])]
    step = (edges[1] - edges[0]) / 24 or 1.0
    hist_bins = [0] * 24
    for p in m["pnl"]:
        hist_bins[min(23, int((p - edges[0]) / step))] += 1

    def row(a: float | None, b: float | None) -> dict:
        return {"var": _r(a), "cvar": _r(b), "var_pct": _r(a / base * 100) if a is not None else None,
                "cvar_pct": _r(b / base * 100) if b is not None else None}
    root = math.sqrt(MONTH)
    return {
        "look": look, "n": len(al["days"]), "from": hist["grid"][al["days"][0]], "to": hist["grid"][al["days"][-1]],
        "coverage": _r(m["covered"] / invested * 100, 1), "excluded": al["excluded"], "base": _r(base),
        "vol": _r(m["vol_pct"], 1), "vol_holdings": _r(m["vol_holdings_pct"], 1),
        "vol_30d": _r((_sd(recent) or 0) * ann / base * 100, 1),
        "beta": _r(m["beta"]), "beta_holdings": _r(m["beta_holdings"]), "eff_bets": _r(m["eff_bets"], 1),
        "hhi": _r(m["hhi"], 3), "eff_n": _r(1 / m["hhi"], 1), "avg_corr": _r(_mean(pairs)) if pairs else None,
        "rows": risk_rows,
        "var": {"day": {"hist": row(*m["hist"]), "param": row(*m["param"]), "n": len(m["pnl"])},
                "month": {"hist": row(*m_hist), "param": row(m["param"][0] * root, m["param"][1] * root),
                          "n": len(month), "independent": (len(month) + MONTH - 1) // MONTH}},
        "worst_day": _r(min(m["pnl"])),
        "histogram": [{"x": _r(edges[0] + step * (i + .5)), "n": c} for i, c in enumerate(hist_bins)],
        "corr": {"tickers": [tks[i] for i in show], "values": [[_r(corr[i][j]) for j in show] for i in show],
                 "clusters": [sorted((tks[i] for i in g), key=lambda t: -values[t]) for g in groups if len(g) > 1],
                 "cut": CLUSTER_AT, "hidden": len(tks) - len(show)},
        "liquidity": sorted(liq, key=lambda r: -(r["days"] or -1)),
    }


# ----------------------------------------------------------- stress tests ---
# S&P 500 price moves, close to close, rounded. Used with each holding's beta
# when its own prices don't reach back that far.
EPISODES = [
    {"id": "gfc", "name": "2008 financial crisis", "start": "2007-10-09", "end": "2009-03-09", "spy": -56.8},
    {"id": "eu2011", "name": "2011 debt-ceiling and euro scare", "start": "2011-04-29", "end": "2011-10-03", "spy": -19.4},
    {"id": "volmageddon", "name": "Feb 2018 volatility blow-up", "start": "2018-01-26", "end": "2018-02-08", "spy": -10.2},
    {"id": "q4_2018", "name": "Q4 2018 rate-hike selloff", "start": "2018-09-20", "end": "2018-12-24", "spy": -19.8},
    {"id": "covid", "name": "2020 COVID crash", "start": "2020-02-19", "end": "2020-03-23", "spy": -33.9},
    {"id": "bear2022", "name": "2022 inflation and rates bear", "start": "2022-01-03", "end": "2022-10-12", "spy": -25.4},
    {"id": "aug2024", "name": "Aug 2024 carry-trade scare", "start": "2024-07-16", "end": "2024-08-05", "spy": -8.5},
    {"id": "tariff2025", "name": "2025 tariff selloff", "start": "2025-02-19", "end": "2025-04-08", "spy": -18.9},
    {"id": "rally2023", "name": "Late-2023 rally", "start": "2023-10-27", "end": "2023-12-29", "spy": 15.8},
]


def window_return(bs: list[dict], start: str, end: str) -> float | None:
    """Return from the close on `start` to the close on `end` (or the last close
    up to five days earlier). None when the bars don't cover the window."""
    a = b = None
    for x in bs:
        if x["t"] <= start:
            a = x
        if x["t"] <= end:
            b = x
        else:
            break
    if not a or not b or not a["c"]:
        return None

    def gap(x: dict, d: str) -> int:
        return (date.fromisoformat(d) - date.fromisoformat(x["t"])).days
    return b["c"] / a["c"] - 1 if gap(a, start) <= 5 and gap(b, end) <= 5 else None


def _floor(r: float) -> float:
    return max(-1.0, r)                 # a stock can't lose more than all of it


def stress(quote_fn: Callable | None = None, demo: bool | None = None) -> dict:
    bk = load(quote_fn, demo)
    if _empty(bk):
        return _empty(bk)
    return {**_meta(bk), **_memo(("stress", _print(bk)), 300, lambda: _stress_build(bk))}


def _stress_build(bk: dict) -> dict:
    values, base = _values(bk), _base(bk)
    hist = history(values, bk["demo"])
    betas = measured_betas(hist, list(values), bk["demo"])
    out = []
    for ep in EPISODES:
        rows = []
        for t, v in sorted(values.items(), key=lambda kv: -kv[1]):
            # demo bars are made up, so replaying a real episode on them would mean nothing
            r = None if bk["demo"] else window_return(hist["bars"].get(t) or [], ep["start"], ep["end"])
            how = "actual" if r is not None else "beta"
            if r is None:
                r = _floor(betas[t]["beta"] * ep["spy"] / 100)
            rows.append({"ticker": t, "ret": _r(r * 100, 1), "dollars": _r(v * r), "how": how, "raw": v * r})
        total = sum(r.pop("raw") for r in rows)
        act = sum(values[r["ticker"]] for r in rows if r["how"] == "actual")
        out.append({**ep, "dollars": _r(total), "pct": _r(total / base * 100, 1), "rows": rows,
                    "actual_share": _r(act / sum(values.values()) * 100, 0)})
    secs = risk.sectors_for(values, demo=bk["demo"])
    return {"episodes": out, "base": _r(base),
            "holdings": [{"ticker": t, "value": _r(v), "sector": secs.get(t), "beta": _r(betas[t]["beta"]),
                          "beta_how": betas[t]["how"]} for t, v in sorted(values.items(), key=lambda kv: -kv[1])],
            "sectors": sorted({s for s in secs.values() if s not in risk.EXEMPT_SECTORS})}


def shock(spy: float = 0, sector: str | None = None, sector_pct: float = 0, ticker: str | None = None,
          ticker_pct: float = 0, quote_fn: Callable | None = None, demo: bool | None = None) -> dict:
    """A made-up scenario: market move × beta, plus an extra hit to one sector and to one holding."""
    st = stress(quote_fn, demo)
    if st.get("empty"):
        return st
    rows = []
    for h in st["holdings"]:
        r = h["beta"] * spy / 100
        if sector and h["sector"] == sector:
            r += sector_pct / 100
        if ticker and h["ticker"] == ticker:
            r += ticker_pct / 100
        r = _floor(r)
        rows.append({"ticker": h["ticker"], "ret": _r(r * 100, 1), "dollars": _r(h["value"] * r)})
    total = sum(r["dollars"] for r in rows)
    return {"dollars": _r(total), "pct": _r(total / st["base"] * 100, 1), "rows": rows, "base": st["base"]}


# ---------------------------------------------------------- what-if trades ---
def _price(tk: str, bk: dict, quote_fn: Callable | None, hist: dict) -> float | None:
    for p in bk["positions"]:
        if p["ticker"] == tk and p.get("price"):
            return float(p["price"])
    try:
        q = (quote_fn or risk._default_quote_fn())(tk) or {}
    except Exception:
        q = {}
    if q.get("price"):
        return float(q["price"])
    b = hist["bars"].get(tk)
    return b[-1]["c"] if b else None


def _after_trade(bk: dict, moves: dict[str, float], prices: dict[str, float]) -> dict:
    """The book with $ added to / taken from each ticker. Without a known cash
    balance the money comes from (or goes) outside, as in risk.check_trade."""
    pos = {p["ticker"]: dict(p) for p in bk["positions"]}
    for tk, d in moves.items():
        p = pos.setdefault(tk, {"ticker": tk, "value": 0.0, "shares": 0.0, "price": prices[tk]})
        p["value"] = max(0.0, p["value"] + d)
        p["shares"] = max(0.0, float(p["shares"] or 0) + d / prices[tk])
    net = sum(moves.values())
    new = {**bk, "positions": [p for p in pos.values() if p["value"] > 0.005]}
    new["invested"] = sum(p["value"] for p in new["positions"])
    if bk["cash"] is None:
        new["account"] = bk["account"] + net
    else:
        new["cash"] = bk["cash"] - net
    return new


def whatif(action: str, ticker: str, dollars: float | None = None, shares: float | None = None,
           other: str | None = None, quote_fn: Callable | None = None, demo: bool | None = None) -> dict:
    """Before and after one trade. `replace` sells `ticker` and puts the proceeds in `other`."""
    if action not in ("add", "trim", "replace"):
        raise BookError("Pick add, trim or replace.")
    tk = risk._clean_ticker(ticker)
    to = risk._clean_ticker(other) if action == "replace" else None
    if to == tk:
        raise BookError("Pick two different tickers to swap.")
    bk = load(quote_fn, demo)
    values = _values(bk)
    held = values.get(tk, 0.0)
    if action != "add" and not held:
        raise BookError(f"{tk} isn't in the portfolio, so there's nothing to sell.")
    names = list(dict.fromkeys([*values, tk, *([to] if to else [])]))
    hist = history(names, bk["demo"])
    prices = {t: _price(t, bk, quote_fn, hist) for t in (tk, to) if t}
    for t, p in prices.items():
        if not p:
            raise BookError(f"No price found for {t}. Check the ticker.")
    if shares is not None:
        dollars = shares * prices[tk]
    if dollars is None:
        if action != "replace":
            raise BookError("Enter a dollar amount or a number of shares.")
        dollars = held
    if not 0 < dollars <= 1e10:
        raise BookError("The amount should be above $0.")
    if action != "add" and dollars > held * 1.0005:
        raise BookError(f"You hold ${held:,.0f} of {tk}, so you can't sell ${dollars:,.0f}.")
    dollars = dollars if action == "add" else min(dollars, held)
    moves = {tk: dollars} if action == "add" else {tk: -dollars}
    if to:
        moves[to] = dollars
    after = _after_trade(bk, moves, prices)
    vb, va = values, _values(after)
    al = aligned(hist, names, YEAR)
    mb, ma = _measure(vb, al, _base(bk)), _measure(va, al, _base(after))
    rows = risk._rows_by_ticker()
    ex_b = risk.exposure(rows=rows, demo=bk["demo"], _book=bk)
    ex_a = risk.exposure(rows=rows, demo=bk["demo"], _book=after)

    def side(m: dict | None, ex: dict) -> dict:
        pos = {p["ticker"]: p for p in ex["positions"]}
        d = {"account": ex["account"], "invested": ex["invested"], "cash": ex["cash"], "cash_pct": ex["cash_pct"],
             "top3": ex["top3_pct"], "weights": {t: (pos.get(t) or {}).get("weight_pct", 0.0) for t in prices},
             "sectors": {s["sector"]: s["weight_pct"] for s in ex["sectors"]}}
        if m:
            d.update(vol=_r(m["vol_pct"], 1), beta=_r(m["beta"]), var=_r(m["hist"][0]), cvar=_r(m["hist"][1]),
                     var_pct=_r(m["hist"][0] / (_base_ex(ex)) * 100), eff_bets=_r(m["eff_bets"], 1), hhi=_r(m["hhi"], 3))
        return d

    def _base_ex(ex: dict) -> float:
        return ex["account"] if ex["cash"] is not None and ex["cash"] >= 0 else ex["invested"]

    focus = to or tk
    name = None
    if focus in al["tickers"] and mb:
        r = al["r"][focus]
        rest = {t: v for t, v in vb.items() if t != focus and t in al["tickers"]}
        book_r = [sum(v * al["r"][t][d] for t, v in rest.items()) for d in range(len(r))] if rest else None
        cor = _corr(r, book_r) if book_r else None
        ba = beta_alpha(r, al["spy"]) if al["spy"] else None
        name = {"ticker": focus, "vol": _r((_sd(r) or 0) * math.sqrt(YEAR) * 100, 1), "corr": _r(cor),
                "beta": _r(ba["beta"]) if ba else None, "n": len(r)}
        if ma and focus in ma["tickers"] and ma["sd"]:
            i = ma["tickers"].index(focus)
            name["risk_share"] = _r(ma["contrib"][i] / ma["sd"] * 100, 1)
    kb = {f"{b['kind']}:{b['key']}" for b in ex_b["breaches"]}
    ka = {f"{b['kind']}:{b['key']}" for b in ex_a["breaches"]}
    notes = []
    if al["excluded"]:
        notes.append(f"Too little price history to measure {', '.join(al['excluded'])}, so the risk numbers leave "
                     f"{'them' if len(al['excluded']) > 1 else 'it'} out.")
    if bk["cash"] is None:
        notes.append("Cash isn't known, so this treats a buy as new money and a sale as money taken out.")
    return {**_meta(bk), "action": action, "ticker": tk, "other": to, "dollars": _r(dollars),
            "shares": _r(dollars / prices[tk], 4), "other_shares": _r(dollars / prices[to], 4) if to else None,
            "prices": {t: _r(p, 4) for t, p in prices.items()},
            "before": side(mb, ex_b), "after": side(ma, ex_a), "name": name, "n": len(al["days"]),
            "limits": ex_b["settings"],
            "new_breaches": [b for b in ex_a["breaches"] if f"{b['kind']}:{b['key']}" not in kb],
            "still": [b for b in ex_a["breaches"] if f"{b['kind']}:{b['key']}" in kb],
            "fixed": [b for b in ex_b["breaches"] if f"{b['kind']}:{b['key']}" not in ka], "notes": notes}


def _corr(a: list[float], b: list[float]) -> float | None:
    c = covariance([a, b])
    return c[0][1] / math.sqrt(c[0][0] * c[1][1]) if c[0][0] > 0 and c[1][1] > 0 else None


def diversifiers(weight: float = 5.0, quote_fn: Callable | None = None, demo: bool | None = None) -> dict:
    """Of the names already on your radar, whose inclusion would have calmed the
    book most? Each is tested at the same small weight, paid for by trimming
    everything else evenly, so the amount invested doesn't change."""
    bk = load(quote_fn, demo)
    if _empty(bk):
        return _empty(bk)
    vals = _values(bk)
    total = sum(vals.values()) or 1
    mix = tuple(sorted((t, round(v / total * 100)) for t, v in vals.items()))      # whole percents, so a tick doesn't recompute it
    radar = tuple(sorted(w["ticker"] for w in db.list_watch()))
    return {**_meta(bk), **_memo(("div", weight, _print(bk)[:3], mix, radar, _today().isoformat(),
                                  str(db.DB_PATH)), 1800, lambda: _div_build(bk, weight))}


def _div_build(bk: dict, weight: float) -> dict:
    values = _values(bk)
    rows = risk._rows_by_ticker()
    watch = [w["ticker"] for w in db.list_watch()]
    ranked = sorted(rows, key=lambda t: -(rows[t].get("score") or 0))
    cands = [t for t in dict.fromkeys([*watch, *ranked]) if t not in values][:30]
    if not cands:
        return {"rows": [], "weight": weight, "message": "Run a scan or add names to your watchlist to compare."}
    hist = history([*values, *cands], bk["demo"], "1y")
    held = aligned(hist, list(values), YEAR)
    out, skipped = [], []
    w = weight / 100
    for t in cands:
        a = aligned(hist, [*held["tickers"], t], YEAR) if held["tickers"] else {"tickers": []}
        if t not in a["tickers"] or len(a["tickers"]) != len(held["tickers"]) + 1:
            skipped.append(t)
            continue
        inv = sum(values[h] for h in held["tickers"])
        book = [sum(values[h] / inv * a["r"][h][d] for h in held["tickers"]) for d in range(len(a["days"]))]
        c = covariance([book, a["r"][t]])
        s0 = math.sqrt(c[0][0])
        s1 = math.sqrt(max(0.0, (1 - w) ** 2 * c[0][0] + w * w * c[1][1] + 2 * w * (1 - w) * c[0][1]))
        ba = beta_alpha(a["r"][t], a["spy"]) if a["spy"] else None
        r = rows.get(t) or {}
        out.append({"ticker": t, "change": _r((s1 / s0 - 1) * 100 if s0 else 0), "vol_after": _r(s1 * math.sqrt(YEAR) * 100, 1),
                    "corr": _r(_corr(book, a["r"][t])), "vol": _r(math.sqrt(c[1][1] * YEAR) * 100, 1),
                    "beta": _r(ba["beta"]) if ba else None, "n": len(a["days"]), "sector": r.get("sector"),
                    "rating": r.get("rating"), "is_degen": bool(r.get("is_degen")), "watching": t in watch})
    out.sort(key=lambda r: r["change"])
    return {"rows": out, "weight": weight, "skipped": skipped, "tested": len(out)}


# ------------------------------------------------------ holdings and rules ---
def ladder(h: dict) -> dict:
    """The price levels that matter for one holding, using the same rules as alerts.evaluate."""
    acfg = CONFIG["alerts"]
    price, cost, sh = float(h["price"] or 0), float(h["cost_basis"] or 0), float(h["shares"] or 0)
    own = {k: h.get(k) is not None for k in ("take_profit_pct", "stop_loss_pct", "trailing_stop_pct")}
    tp, sl, ts = (float(h[k]) if own[k] else float(acfg[k]) for k in own)
    peak = max(float(h.get("peak_price") or 0), price)
    stop = cost * (1 + sl / 100) if cost > 0 else None
    trail = peak * (1 - ts / 100) if peak > 0 else None
    target = cost * (1 + tp / 100) if cost > 0 else None
    unit = cost - stop if stop is not None and stop < cost else None

    def level(kind: str, p: float | None, is_own: bool | None = None, setting: float | None = None) -> dict | None:
        if p is None or p < 0:
            return None
        return {"kind": kind, "price": _r(p, 4), "own": is_own, "setting": setting,
                "from_price": _r((p / price - 1) * 100, 1) if price else None,
                "pnl": _r((p - cost) * sh) if cost else None, "from_now": _r((p - price) * sh),
                "r": _r((p - cost) / unit) if unit else None}
    active = max((x for x in (stop, trail) if x is not None), default=None)
    past = active is not None and price <= active
    return {"levels": [x for x in (level("stop", stop, own["stop_loss_pct"], sl),
                                   level("trail", trail, own["trailing_stop_pct"], ts), level("cost", cost or None),
                                   level("price", price), level("target", target, own["take_profit_pct"], tp),
                                   level("peak", peak)) if x],
            "active": None if active is None else "trail" if trail is not None and trail == active else "stop",
            "active_price": _r(active, 4), "past_stop": past, "own_stop": own["stop_loss_pct"] or own["trailing_stop_pct"],
            "open_risk": 0.0 if past or active is None else _r((price - active) * sh),
            "r_now": _r((price - cost) / unit) if unit else None}


def _account_kinds() -> dict[int, str]:
    """holding id -> account kind (taxable, roth_ira…) for broker-mirrored rows."""
    try:
        with db.get_conn() as conn:
            kinds = {str(r["id"]): r["kind"] for r in conn.execute("SELECT id, kind FROM broker_accounts")}
            return {r["id"]: kinds.get(str(r["ext_ref"]).split(":", 1)[0]) for r in
                    conn.execute("SELECT id, ext_ref FROM holdings WHERE ext_ref IS NOT NULL")}
    except Exception:       # tables or columns appear once a broker is linked
        return {}


def _parse_day(v: Any) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def holdings(quote_fn: Callable | None = None, demo: bool | None = None) -> dict:
    """Every holding with its ladder, holding period, technicals and share of risk."""
    from . import investing
    bk = load(quote_fn, demo)
    if not bk["rows"]:
        return {**_meta(bk), "empty": True, "rows": [], "totals": {}}
    rep = _memo(("risk", YEAR, _print(bk)), 300, lambda: _risk_build(bk, YEAR))
    rc = {r["ticker"]: r for r in rep.get("rows") or []}
    sig = risk._rows_by_ticker()
    tks = {h["ticker"] for h in bk["rows"]}
    hist = history(tks, bk["demo"])
    kinds = _account_kinds()
    today = _today()
    base = _base(bk)
    out = []
    for h in bk["rows"]:
        tk = h["ticker"]
        b = (hist["bars"].get(tk) or [])[-260:]
        s = sig.get(tk) or {}
        tech = s.get("tech") or (ta.snapshot(b, hist["bars"].get("SPY")) if b else None)
        atr = ta.atr(b)[-1] if b else None
        bought = _parse_day(h.get("bought_at"))
        kind = kinds.get(h["id"])
        adv = kind in investing.TAX_ADVANTAGED
        ltd = investing.long_term_date(bought) if bought and not adv else None
        ed = risk._earnings_days(s.get("earnings_date"))
        out.append({
            **h, "account_weight": _r(h["market_value"] / base * 100) if base > 0 else None, "ladder": ladder(h),
            "days_held": (today - bought).days if bought and bought <= today else None,
            "long_term_date": ltd.isoformat() if ltd else None,
            "days_to_long": max(0, (ltd - today).days) if ltd else None, "account_kind": kind, "tax_free": adv,
            "tech": {k: tech.get(k) for k in ("rsi", "trend", "trend_label", "vs_sma50", "vs_sma200", "from_high", "vol30")}
            if tech else None,
            "atr": _r(atr, 4), "atr_pct": _r(atr / b[-1]["c"] * 100) if atr else None,
            "spark": [_r(x["c"], 4) for x in b[-30:]], "risk": rc.get(tk),
            "earnings_date": s.get("earnings_date") if ed is not None and ed > -1 else None,
            "earnings_days": _r(ed, 0) if ed is not None and ed > -1 else None,
            "signal": {"rating": s.get("rating"), "score": s.get("score")} if s.get("rating") else None})
    risky = [r for r in out if r["ladder"]["active_price"] is not None]
    no_own = [r for r in out if not r["ladder"]["own_stop"]]
    past = [r for r in risky if r["ladder"]["past_stop"]]
    return {**_meta(bk), "rows": out, "risk_n": rep.get("n"), "totals": {
        "open_risk": _r(sum(r["ladder"]["open_risk"] for r in risky)),
        "open_risk_pct": _r(sum(r["ladder"]["open_risk"] for r in risky) / base * 100) if base > 0 else None,
        "no_own_stop": _r(sum(r["market_value"] for r in no_own)), "no_own_stop_n": len(no_own),
        "past_stop": _r(sum(r["market_value"] for r in past)), "past_stop_tickers": sorted({r["ticker"] for r in past}),
        "vol": rep.get("vol"), "beta": rep.get("beta"), "var": ((rep.get("var") or {}).get("day") or {}).get("hist"),
        "coverage": rep.get("coverage")}}


RULE_RANGE = {"stop_loss_pct": (-99.0, -0.1), "trailing_stop_pct": (0.1, 95.0), "take_profit_pct": (0.1, 10000.0)}


def preview_rules(method: str = "atr", amount: float = 2.0, scope: str = "unprotected", ids: Iterable[int] = (),
                  target_r: float | None = None, quote_fn: Callable | None = None, demo: bool | None = None) -> dict:
    """Work out new sell rules without saving them.

    The stop goes `amount` ATRs (or `amount` %) under today's price. Below cost
    that's an ordinary stop loss. Above cost it's written as a trailing stop,
    because the app measures stop losses from cost."""
    if method not in ("atr", "pct"):
        raise BookError("Method should be atr or pct.")
    if method == "atr" and not 0.5 <= amount <= 10:
        raise BookError("Use between 0.5 and 10 ATRs.")
    if method == "pct" and not 0.5 <= amount <= 90:
        raise BookError("Use between 0.5% and 90%.")
    if scope not in ("unprotected", "all", "selected"):
        raise BookError("Scope should be unprotected, all or selected.")
    if target_r is not None and not 0.25 <= target_r <= 50:
        raise BookError("The target should be between 0.25R and 50R.")
    d = holdings(quote_fn, demo)
    want = set(ids)
    changes, skipped = [], []
    for h in d["rows"]:
        lad = h["ladder"]
        if (scope == "unprotected" and lad["own_stop"]) or (scope == "selected" and h["id"] not in want):
            continue
        price, cost = h["price"], h["cost_basis"]
        if method == "atr" and not h["atr"]:
            skipped.append({"ticker": h["ticker"], "why": "no price history for an ATR"})
            continue
        dist = amount * h["atr"] if method == "atr" else price * amount / 100
        level = price - dist
        if level <= 0:
            skipped.append({"ticker": h["ticker"], "why": "that distance is wider than the price"})
            continue
        new: dict[str, float] = {}
        if cost > 0 and level < cost:
            new["stop_loss_pct"] = round((level / cost - 1) * 100, 2)
        else:
            peak = max(h["peak_price"] or 0, price)
            new["trailing_stop_pct"] = round((1 - level / peak) * 100, 2)
        if target_r is not None and cost > 0:
            t = price + target_r * dist
            if t > cost:
                new["take_profit_pct"] = round((t / cost - 1) * 100, 2)
        bad = [k for k, v in new.items() if not RULE_RANGE[k][0] <= v <= RULE_RANGE[k][1]]
        if bad:
            skipped.append({"ticker": h["ticker"], "why": "the stop would sit outside the allowed range"})
            continue
        after = ladder({**h, **new})
        changes.append({"id": h["id"], "ticker": h["ticker"], "price": price, "set": new,
                        "stop_at": _r(level, 4), "before": {"active": lad["active"], "price": lad["active_price"], "risk": lad["open_risk"]},
                        "after": {"active": after["active"], "price": after["active_price"], "risk": after["open_risk"],
                                  "past": after["past_stop"]}})
    return {"changes": changes, "skipped": skipped, "sample": d["sample"], "method": method, "amount": amount,
            "risk_before": _r(sum(c["before"]["risk"] for c in changes)),
            "risk_after": _r(sum(c["after"]["risk"] for c in changes))}


def apply_rules(changes: Any) -> int:
    """Save previewed rules. Everything is checked first, so it's all or nothing."""
    if not isinstance(changes, list) or not changes or len(changes) > 500:
        raise BookError("Nothing to save.")
    have = {h["id"] for h in db.list_holdings()}
    clean = []
    for c in changes:
        if not isinstance(c, dict) or type(c.get("id")) is not int or c["id"] not in have:
            raise BookError("One of these holdings has changed since the preview. Preview again.")
        fields = {}
        for k, v in (c.get("set") or {}).items() if isinstance(c.get("set"), dict) else ():
            f = risk._num(v)
            if k not in RULE_RANGE or f is None or not RULE_RANGE[k][0] <= f <= RULE_RANGE[k][1]:
                raise BookError("One of the rules is out of range. Nothing was saved.")
            fields[k] = f
        if fields:
            clean.append((c["id"], fields))
    if not clean:
        raise BookError("Nothing to save.")
    for hid, fields in clean:
        db.update_holding(hid, **fields)
    return len(clean)


# --------------------------------------------------------- daily snapshots ---
_SCHEMA = """CREATE TABLE IF NOT EXISTS book_snapshots (
    day TEXT PRIMARY KEY,               -- market day the prices belong to
    value REAL NOT NULL,                -- holdings only, cash excluded
    cost REAL NOT NULL,
    cash REAL,
    flow REAL NOT NULL DEFAULT 0,       -- estimated money added to holdings since the previous row
    positions TEXT NOT NULL,            -- {ticker: [shares, total cost, price]}
    final INTEGER NOT NULL DEFAULT 0,   -- taken after the close
    captured_at TEXT NOT NULL)"""


def estimate_flow(prev: dict[str, list], cur: dict[str, list]) -> float:
    """Net money moved into holdings between two snapshots.

    Adding shares counts at what they cost when that's near today's price, and
    at today's price otherwise (an old position typed in later shouldn't show
    up as a one-day gain). Selling counts at today's price. A split changes the
    share count but not the total cost, so it moves nothing."""
    flow = 0.0
    for tk in set(prev) | set(cur):
        s0, c0, p0 = prev.get(tk, (0.0, 0.0, 0.0))
        s1, c1, p1 = cur.get(tk, (0.0, 0.0, p0))
        ds, dc, px = s1 - s0, c1 - c0, p1 or p0
        if abs(ds) < 1e-9:
            continue
        if min(s0, s1, c0, p0, p1) > 0 and abs(dc) < 0.005 * c0 and abs(ds / s0) > 0.05 \
                and abs(s1 * p1 / (s0 * p0) - 1) < 0.3:
            continue                    # split: new count, same cost, about the same value
        paid = dc / ds if ds > 0 else 0
        flow += dc if ds > 0 and px and abs(paid / px - 1) <= 0.15 else ds * px
    return flow


def _snap_day(now: datetime) -> tuple[date, bool]:
    """(market day the current prices belong to, whether that day is over)."""
    now = market_calendar.to_et(now)
    d = now.date()
    if market_calendar.is_trading_day(d) and now.time() >= market_calendar.OPEN:
        end = datetime.combine(d, market_calendar.close_time(d)) + timedelta(minutes=20)    # quotes lag the bell a little
        return d, now >= end
    return market_calendar.prev_trading_day(d), True


def snapshot(now: datetime | None = None, quote_fn: Callable | None = None) -> bool:
    """Record the real portfolio's value for the market day. Live mode only."""
    if risk._demo():
        return False
    from . import jobs
    day, final = _snap_day(now or jobs.now_et())
    key = day.isoformat()
    with db.get_conn() as conn:
        conn.execute(_SCHEMA)
        cur = conn.execute("SELECT final FROM book_snapshots WHERE day=?", (key,)).fetchone()
        newest = conn.execute("SELECT MAX(day) FROM book_snapshots").fetchone()[0]
        prev = conn.execute("SELECT positions FROM book_snapshots WHERE day<? ORDER BY day DESC LIMIT 1", (key,)).fetchone()
    if (cur and cur["final"]) or (newest and newest > key):
        return False
    if not db.list_holdings() and not newest:
        return False
    bk = load(quote_fn, False)
    quoted = {t for t, q in bk["quotes"].items() if (q or {}).get("price")}
    if bk["rows"] and not quoted:
        return False                    # offline: cost-basis prices would draw a fake cliff
    old = json.loads(prev["positions"]) if prev else {}
    pos: dict[str, list[float]] = {}
    for h in bk["rows"]:
        tk = h["ticker"]
        px = h["price"] if tk in quoted or tk not in old else old[tk][2]
        p = pos.setdefault(tk, [0.0, 0.0, px])
        p[0] += h["shares"]
        p[1] += h["cost"]
    value = sum(s * p for s, _, p in pos.values())
    flow = estimate_flow(old, pos) if prev else 0.0
    with db.get_conn() as conn:
        conn.execute("""INSERT INTO book_snapshots (day, value, cost, cash, flow, positions, final, captured_at)
            VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(day) DO UPDATE SET value=excluded.value, cost=excluded.cost,
            cash=excluded.cash, flow=excluded.flow, positions=excluded.positions, final=excluded.final,
            captured_at=excluded.captured_at""",
                     (key, value, sum(c for _, c, _ in pos.values()), risk._linked_cash(), flow, json.dumps(pos),
                      int(final), db.now_iso()))
    return True


def time_weighted(rows: list[dict]) -> list[float]:
    """Growth of $1 with deposits taken out: money in counts from the start of
    the day it arrives, money out leaves at the end."""
    idx = [1.0]
    for a, b in zip(rows, rows[1:]):
        f = b["flow"]
        start = a["value"] + max(0.0, f)
        r = (b["value"] - min(0.0, f)) / start - 1 if start > 0 and a["value"] > 0 else 0.0
        idx.append(idx[-1] * (1 + max(-1.0, r)))
    return idx


def actual_curve(demo: bool) -> dict:
    """The recorded portfolio, once there are enough days to draw."""
    if demo:
        return {"days": 0, "need": MIN_CURVE_DAYS, "demo": True}
    with db.get_conn() as conn:
        conn.execute(_SCHEMA)
        rows = [dict(r) for r in conn.execute("SELECT day, value, cost, flow FROM book_snapshots ORDER BY day")]
    out: dict[str, Any] = {"days": len(rows), "need": MIN_CURVE_DAYS, "since": rows[0]["day"] if rows else None}
    if len(rows) < MIN_CURVE_DAYS:
        return out
    idx = time_weighted(rows)
    spy = {b["t"]: b["c"] for b in bars_mod.get("SPY", "5y", False)}
    base = spy.get(rows[0]["day"])
    out.update(dates=[r["day"] for r in rows], value=[_r(r["value"]) for r in rows], flow=[_r(r["flow"]) for r in rows],
               book=[_r((x - 1) * 100) for x in idx], drawdown=[_r(x) for x in _drawdowns(idx)] if min(idx) > 0 else None,
               spy=[_r((spy[r["day"]] / base - 1) * 100) if base and r["day"] in spy else None for r in rows] if base else None,
               net_flow=_r(sum(r["flow"] for r in rows)), ret=_r((idx[-1] - 1) * 100))
    return out


def tick() -> None:
    """Scheduler hook (~5 min). Cheap once the day's closing value is stored."""
    try:
        if risk._demo():
            return
        from . import brokerage
        brokerage.purge_demo_if_live()
        snapshot()
    except Exception:
        pass


def on_scan(_result: Any = None) -> None:
    clear()                             # new prices and signals
