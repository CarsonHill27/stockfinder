"""Strategy report card — "is this thing actually working, and is it ready for real money?"

Combines every piece of evidence StockFinder has into one honest verdict:

* **Signal track record** — the strategy under test is the signals themselves.
  Every past non-degen Buy / Strong Buy call from stored scans is treated as a
  hypothetical equal-weight buy at the call's price, sold a fixed number of
  trading days later (``report_card.horizon_days``, default 10), and compared
  with SPY over the same window, minus a round-trip cost assumption
  (``report_card.cost_pct``). While a ticker's hypothetical position is still
  "open", repeat calls on it are not counted again.
* **Signal performance** — forward returns per rating bucket at 1 / 5 / 20
  trading days, from prices stored in later scans, vs SPY over the same window.
* **Statistical confidence** — mean, standard error, t-stat and a bootstrap
  90% confidence interval of the per-call excess return vs SPY after costs
  (pure Python, fixed seed so the same data always gives the same answer).
* **Walk-forward check** — ``tuning.walk_forward``: tuned weights only count if
  they still work on newer data the fit never saw.
* **Readiness gate** — ``ready | not_yet | failing`` with a checklist. Built to
  be conservative: missing data is never a pass, and "ready" needs every check.

The track record is a backtest of the signals, not a promise: no taxes, a
simple cost model, and the past says nothing certain about the future.
Nothing here is financial advice and nothing here places orders.
"""
from __future__ import annotations

import math
import random
import statistics
import threading
from collections import defaultdict
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any, Callable, Iterable

from .. import cache, db
from ..config import CONFIG

QuoteFn = Callable[[str], Any]
BarsFn = Callable[[str], list]     # ticker -> daily bars [{"t": "YYYY-MM-DD", "c": close, ...}] oldest first

TTL = 600                     # report cache: 10 minutes (stale-while-revalidate)
CACHE_NAME = "report_card"
HORIZONS = (1, 5, 20)         # trading days for the signal forward-return study
RATING_ORDER = ["Strong Buy", "Buy", "Watch", "Neutral", "Avoid"]
BUY_RATINGS = ("Strong Buy", "Buy")
DEFAULT_HORIZON = 10          # trading days each hypothetical call is held
COST_PCT = 0.20               # round-trip cost assumption per call (spread + commissions + slippage)
STRESS_COST_PCT = COST_PCT    # older name, kept for callers
CURVE_START = 10_000.0        # the equal-weight curve starts from a hypothetical $10,000
MAX_BAR_TICKERS = 60          # at most this many daily-bar lookups per build (exit prices missing from scans)
MIN_STAT_N = 10               # calls before a t-stat / CI means anything
MIN_SPY_N = 5                 # calls with a SPY comparison before "beats SPY" is judged
FAIL_STAT_N = 20              # calls before a significantly-negative edge can fail the gate
BOOT_N = 2000
BOOT_SEED = 2027
CI_LEVEL = 0.90
Z_ONE_SIDED = 1.645           # what mean/SE must exceed for a 90% CI to clear zero
DISCLAIMER = ("Information, not financial advice. The track record is a backtest of past signals — "
              "hypothetical buys at each call's price with a simple cost model and no taxes — not a "
              "promise of future results. StockFinder never places orders.")


# ------------------------------------------------------------------ helpers --
def _demo_mode() -> bool:
    try:
        from stockfinder import server
        return bool(getattr(server, "DEMO_MODE", False))
    except Exception:
        return False


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(ts: Any) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _r(x: float | None, d: int = 2) -> float | None:
    return None if x is None else round(float(x) + 0.0, d)


def _cfg() -> dict:
    base = {"min_trades": 50, "min_days": 28, "max_drawdown_pct": 15.0,
            "horizon_days": DEFAULT_HORIZON, "cost_pct": COST_PCT}
    base.update({k: v for k, v in (CONFIG.get("report_card") or {}).items() if v is not None})
    if base.get("min_calls") is not None:          # accept the clearer name too
        base["min_trades"] = base["min_calls"]
    try:
        base["horizon_days"] = max(1, min(60, int(base["horizon_days"])))
    except (TypeError, ValueError):
        base["horizon_days"] = DEFAULT_HORIZON
    base["cost_pct"] = max(0.0, _num(base.get("cost_pct")) or 0.0)
    return base


def _fmt_pct(x: float | None, d: int = 1) -> str:
    return "—" if x is None else f"{x:+.{d}f}%"


# ----------------------------------------------------------------- SPY path --
def _close_dt(d: str | date) -> datetime | None:
    """A daily bar's date → the US close (~20:00 UTC) as an aware datetime."""
    try:
        dd = d if isinstance(d, date) else date.fromisoformat(str(d)[:10])
    except ValueError:
        return None
    return datetime.combine(dd, dtime(20, 0), tzinfo=timezone.utc)


def bars_series(bars: Iterable[dict] | None) -> list[tuple[datetime, float]]:
    """Daily bars → [(close datetime, close)] oldest first. Pure."""
    out = []
    for b in bars or []:
        dt, c = _close_dt(b.get("t")), _num(b.get("c"))
        if dt and c and c > 0:
            out.append((dt, c))
    out.sort(key=lambda x: x[0])
    return out


def _spy_series(bars_fn: BarsFn | None = None) -> list[tuple[datetime, float]]:
    """SPY history: daily closes (when a bars source is available) plus any SPY
    rows stored by past scans. Empty when neither exists — then every "vs SPY"
    comparison is left blank rather than made up."""
    pts: list[tuple[datetime, float]] = []
    if bars_fn is not None:
        try:
            pts += bars_series(bars_fn("SPY"))
        except Exception:
            pass
    try:
        with db.get_conn() as conn:
            rows = conn.execute("SELECT ran_at, price FROM signals WHERE ticker='SPY' "
                                "AND price IS NOT NULL AND price > 0").fetchall()
        for r in rows:
            dt = _parse(r["ran_at"])
            if dt:
                pts.append((dt, float(r["price"])))
    except Exception:
        pass
    pts.sort(key=lambda x: x[0])
    return pts


def spy_at(series: list[tuple[datetime, float]], dt: datetime | None,
           tol_days: float = 3.0) -> float | None:
    """Last SPY reading at/before ``dt`` (or the first one after, within tolerance)."""
    if not series or dt is None:
        return None
    tol = timedelta(days=tol_days)
    before = after = None
    for t, v in series:
        if t <= dt:
            before = (t, v)
        else:
            after = (t, v)
            break
    if before and dt - before[0] <= tol:
        return before[1]
    if after and after[0] - dt <= tol:
        return after[1]
    return None


def _first_at_or_after(series: list[tuple[datetime, float]], dt: datetime,
                       tol: timedelta) -> tuple[datetime, float] | None:
    for t, v in series:
        if t >= dt:
            return (t, v) if t - dt <= tol else None
    return None


# ------------------------------------------------------- signal track record --
def track_calls(rows: Iterable[dict], horizon: int, now: datetime,
                exit_fn: Callable[[str, datetime], tuple[datetime, float, str] | None],
                spy: list[tuple[datetime, float]], cost_pct: float = COST_PCT) -> dict:
    """Turn stored Buy / Strong Buy calls into hypothetical round trips. Pure
    given ``exit_fn`` (ticker, target time → (exit time, price, source) or None).

    * Degen plays and non-buy ratings are skipped.
    * One hypothetical position per ticker at a time: a repeat call while the
      previous one is still inside its holding window doesn't count again.
    * Calls whose horizon hasn't passed yet are ``pending``; calls whose exit
      price can't be found are ``unpriced`` (left out, never guessed).
    """
    by_tk: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if (r.get("rating") not in BUY_RATINGS or r.get("is_degen")
                or not _num(r.get("price")) or _num(r.get("price")) <= 0):
            continue
        dt = _parse(r.get("ran_at"))
        if dt:
            by_tk[r["ticker"]].append({**r, "_dt": dt})
    calls: list[dict] = []
    pending = unpriced = 0
    for tk, pts in by_tk.items():
        pts.sort(key=lambda x: x["_dt"])
        open_until: datetime | None = None
        for p in pts:
            dt = p["_dt"]
            if open_until is not None and dt < open_until:
                continue
            target = _add_trading_days(dt, horizon)
            open_until = target
            if target > now:
                pending += 1
                continue
            got = exit_fn(tk, target)
            if not got:
                unpriced += 1
                continue
            exit_dt, exit_px, src = got
            entry = float(p["price"])
            ret = (exit_px / entry - 1) * 100
            a, b = spy_at(spy, dt, 3.0), spy_at(spy, exit_dt, 3.0)
            spy_pct = ((b / a - 1) * 100) if a and b else None
            excess = (ret - spy_pct) if spy_pct is not None else None
            calls.append({
                "ticker": tk, "rating": p.get("rating"), "score": _r(_num(p.get("score")), 1),
                "called_at": dt.isoformat(), "exit_at": exit_dt.isoformat(),
                "entry": round(entry, 4), "exit": round(exit_px, 4), "exit_source": src,
                "return_pct": round(ret, 3), "net_pct": round(ret - cost_pct, 3),
                "spy_pct": _r(spy_pct, 3), "excess_pct": _r(excess, 3),
                "excess_net_pct": _r(excess - cost_pct, 3) if excess is not None else None,
                "hold_days": round((exit_dt - dt).total_seconds() / 86400, 2),
            })
    calls.sort(key=lambda c: (c["called_at"], c["ticker"]))
    return {"calls": calls, "pending": pending, "unpriced": unpriced}


def call_stats(calls: list[dict]) -> dict:
    """Win rate, average win/loss, profit factor, expectancy — all per call, after
    costs. Equal weight, so % returns stand in for dollars. Pure."""
    n = len(calls)
    if not n:
        return {"n": 0, "wins": 0, "losses": 0, "win_rate": None, "avg_win_pct": None,
                "avg_loss_pct": None, "profit_factor": None, "profit_factor_inf": False,
                "expectancy_pct": None, "beat_spy_rate": None, "avg_hold_days": None,
                "best_pct": None, "worst_pct": None}
    rets = [c["net_pct"] for c in calls]
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r < 0]
    gw, gl = sum(wins), -sum(losses)
    exc = [c["excess_net_pct"] for c in calls if c.get("excess_net_pct") is not None]
    holds = [c["hold_days"] for c in calls if c.get("hold_days") is not None]
    return {
        "n": n, "wins": len(wins), "losses": len(losses),
        "win_rate": round(len(wins) / n * 100, 1),
        "avg_win_pct": _r(statistics.fmean(wins)) if wins else None,
        "avg_loss_pct": _r(statistics.fmean(losses)) if losses else None,
        # no losing calls yet → profit factor is undefined (∞); never show a fake number
        "profit_factor": _r(gw / gl) if gl > 0 else None,
        "profit_factor_inf": gl == 0 and gw > 0,
        "expectancy_pct": _r(statistics.fmean(rets), 3),
        "beat_spy_rate": round(sum(1 for e in exc if e > 0) / len(exc) * 100, 1) if exc else None,
        "avg_hold_days": _r(statistics.fmean(holds), 1) if holds else None,
        "best_pct": _r(max(rets)), "worst_pct": _r(min(rets)),
    }


def max_drawdown_pct(values: Iterable[float]) -> float:
    """Largest peak-to-trough fall, in % of the peak. Pure."""
    peak, worst = None, 0.0
    for v in values:
        if peak is None or v > peak:
            peak = v
        if peak and peak > 0:
            worst = max(worst, (peak - v) / peak * 100)
    return round(worst, 2)


def call_curve(calls: list[dict], start: float = CURVE_START) -> dict:
    """Equity curve of an equal-weight book of the calls. Pure.

    Every call gets the same slice of a hypothetical account, sized so the
    busiest moment (most calls open at once) is fully invested — never
    leveraged. P/L (after costs) is booked when each call's holding window
    ends. The SPY line puts the same slices into SPY over the same days.
    """
    if not calls:
        return {"points": [], "start": start, "slots": 0, "max_drawdown_pct": None,
                "final_pct": None, "spy_final_pct": None, "vs_spy_pct": None}
    ev = sorted([(c["called_at"], 1) for c in calls] + [(c["exit_at"], -1) for c in calls],
                key=lambda x: (x[0], x[1]))          # exits before entries at the same instant
    open_n = slots = 0
    for _, d in ev:
        open_n += d
        slots = max(slots, open_n)
    slots = max(1, slots)
    slice_ = start / slots
    eq = spy_eq = start
    points = [{"ts": min(c["called_at"] for c in calls), "equity": start, "spy": start}]
    by_day: dict[str, list[dict]] = defaultdict(list)
    for c in calls:
        by_day[c["exit_at"][:10]].append(c)
    has_spy = any(c.get("spy_pct") is not None for c in calls)
    for day in sorted(by_day):
        grp = by_day[day]
        eq += sum(slice_ * c["net_pct"] / 100 for c in grp)
        spy_eq += sum(slice_ * c["spy_pct"] / 100 for c in grp if c.get("spy_pct") is not None)
        points.append({"ts": max(c["exit_at"] for c in grp), "equity": round(eq, 2),
                       "spy": round(spy_eq, 2) if has_spy else None})
    final = (eq / start - 1) * 100
    spy_final = (spy_eq / start - 1) * 100 if has_spy else None
    return {"points": points, "start": start, "slots": slots,
            "max_drawdown_pct": max_drawdown_pct(p["equity"] for p in points),
            "final_pct": round(final, 2), "spy_final_pct": _r(spy_final),
            "vs_spy_pct": _r(final - spy_final) if spy_final is not None else None}


def _signal_rows() -> list[dict]:
    with db.get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT ran_at, ticker, rating, score, price, is_degen FROM signals "
            "WHERE price IS NOT NULL AND price > 0 ORDER BY id")]


def signal_track_record(quote_fn: QuoteFn | None = None, bars_fn: BarsFn | None = None,
                        now: datetime | None = None, horizon: int = DEFAULT_HORIZON,
                        cost_pct: float = COST_PCT,
                        spy: list[tuple[datetime, float]] | None = None) -> dict:
    """The live track record from the ``signals`` table.

    Exit price, in order of preference: the ticker's price in the first later
    scan at/after the horizon (within a tolerance), its daily close from
    ``bars_fn`` (so names that stopped buzzing are still judged — no
    survivorship), or today's quote when the horizon is just now.
    """
    now = now or _now()
    rows = _signal_rows()
    later: dict[str, list[tuple[datetime, float]]] = defaultdict(list)
    for r in rows:
        dt = _parse(r["ran_at"])
        if dt:
            later[r["ticker"]].append((dt, float(r["price"])))
    for v in later.values():
        v.sort(key=lambda x: x[0])
    spy = _spy_series(bars_fn) if spy is None else spy
    tol = _tolerance(horizon)
    bars_cache: dict[str, list[tuple[datetime, float]]] = {}
    quotes: dict[str, float | None] = {}

    def bars_for(tk: str) -> list[tuple[datetime, float]]:
        if tk not in bars_cache:
            if bars_fn is None or len(bars_cache) >= MAX_BAR_TICKERS:
                return []
            try:
                bars_cache[tk] = bars_series(bars_fn(tk))
            except Exception:
                bars_cache[tk] = []
        return bars_cache[tk]

    def live_px(tk: str) -> float | None:
        if quote_fn is None:
            return None
        if tk not in quotes:
            try:
                q = quote_fn(tk) or {}
                quotes[tk] = _num(q.get("price")) if isinstance(q, dict) else None
            except Exception:
                quotes[tk] = None
        return quotes[tk]

    def exit_fn(tk: str, target: datetime):
        hit = _first_at_or_after(later.get(tk, []), target, tol)
        if hit:
            return hit[0], hit[1], "scan"
        hit = _first_at_or_after(bars_for(tk), target, tol)
        if hit:
            return hit[0], hit[1], "close"
        if now - target <= tol:
            px = live_px(tk)
            if px:
                return now, px, "quote"
        return None

    out = track_calls(rows, horizon, now, exit_fn, spy, cost_pct)
    out["spy_points"] = len(spy)
    return out


_DEMO_TRACK_TICKERS = ("AAPL", "MSFT", "NVDA", "AMD", "GOOGL", "PLTR", "SOFI", "TSLA", "KO", "PEP",
                       "AMZN", "META", "AVGO", "CRM", "NFLX", "COST", "UBER", "SHOP", "CRWD", "PANW",
                       "MU", "ARM", "HOOD", "COIN", "RKLB", "DKNG", "ABNB", "LLY")


def _demo_track_calls(now: datetime, horizon: int, cost_pct: float) -> dict:
    """Deterministic, illustrative track record for demo mode (clearly labelled).

    Shaped to be realistic, not flattering: ~8 weeks of calls with a small
    average edge over SPY that is nowhere near statistically certain."""
    from ..seed.sample_data import SAMPLE_QUOTES
    rng = random.Random(7)
    spy_lvl, spy_path = 640.0, []
    d0 = (now - timedelta(days=62)).date()
    for i in range(70):
        spy_lvl *= 1 + rng.gauss(0.0005, 0.008)
        spy_path.append((_close_dt(d0 + timedelta(days=i)), round(spy_lvl, 2)))
    rows, outcomes = [], {}
    t = datetime.combine(d0, dtime(15, 0), tzinfo=timezone.utc)
    end = now - timedelta(days=1)
    while t < end:
        tk = rng.choice(_DEMO_TRACK_TICKERS)
        rating = "Strong Buy" if rng.random() < 0.35 else "Buy"
        base = _num((SAMPLE_QUOTES.get(tk) or {}).get("price")) or 20 + (sum(map(ord, tk)) % 380)
        rows.append({"ran_at": t.isoformat(), "ticker": tk, "rating": rating,
                     "score": round(rng.uniform(62, 90), 1), "price": round(base * rng.uniform(0.85, 1.05), 2),
                     "is_degen": 0})
        edge = 0.45 if rating == "Strong Buy" else 0.0
        outcomes[(tk, t.isoformat())] = (edge, rng.gauss(0, 6.5), rng.uniform(0.8, 1.4))
        t += timedelta(hours=rng.uniform(5, 14))

    def spy_px(dt: datetime) -> float | None:
        return spy_at(spy_path, dt, 4.0)

    by_tk_time: dict[str, list[str]] = defaultdict(list)
    for r in rows:
        by_tk_time[r["ticker"]].append(r["ran_at"])

    def exit_fn(tk: str, target: datetime):
        # find the call this target belongs to: the latest call on tk at least `horizon` days earlier
        cands = [c for c in by_tk_time[tk] if _add_trading_days(_parse(c), horizon) <= target + timedelta(seconds=1)]
        if not cands:
            return None
        key = (tk, cands[-1])
        entry_row = next(r for r in rows if r["ticker"] == tk and r["ran_at"] == cands[-1])
        a, b = spy_px(_parse(cands[-1])), spy_px(target)
        spy_ret = ((b / a - 1) * 100) if a and b else 0.0
        edge, noise, beta = outcomes[key]
        ret = spy_ret * beta + edge + noise
        return target, entry_row["price"] * (1 + ret / 100), "demo"

    out = track_calls(rows, horizon, now, exit_fn, spy_path, cost_pct)
    out["spy_points"] = len(spy_path)
    return out
# --------------------------------------------------------------- statistics --
def bootstrap_ci(xs: list[float], n_boot: int = BOOT_N, level: float = CI_LEVEL,
                 seed: int = BOOT_SEED) -> tuple[float, float] | None:
    """Percentile bootstrap CI of the mean. Deterministic for a given seed."""
    n = len(xs)
    if n < 3:
        return None
    rng = random.Random(seed)
    means = sorted(sum(rng.choices(xs, k=n)) / n for _ in range(n_boot))
    alpha = (1 - level) / 2
    lo = means[max(0, int(math.floor(alpha * n_boot)))]
    hi = means[min(n_boot - 1, int(math.ceil((1 - alpha) * n_boot)) - 1)]
    return lo, hi


def confidence(xs: list[float], n_boot: int = BOOT_N, seed: int = BOOT_SEED) -> dict:
    """Mean, SE, t-stat and bootstrap CI of per-call excess returns, in plain words."""
    xs = [float(x) for x in xs if x is not None and math.isfinite(float(x))]
    n = len(xs)
    out: dict[str, Any] = {"n": n, "mean": None, "std": None, "se": None, "t": None,
                           "ci_low": None, "ci_high": None, "level": CI_LEVEL,
                           "n_needed": None}
    if n == 0:
        out.update(key="none", plain="No judged calls with a SPY comparison yet.")
        return out
    mean = statistics.fmean(xs)
    out["mean"] = round(mean, 3)
    if n >= 2:
        sd = statistics.stdev(xs)
        se = sd / math.sqrt(n)
        out["std"], out["se"] = round(sd, 3), round(se, 3)
        out["t"] = round(mean / se, 2) if se > 0 else None
        if mean > 0 and sd > 0:
            out["n_needed"] = int(math.ceil((Z_ONE_SIDED * sd / mean) ** 2))
    ci = bootstrap_ci(xs, n_boot, CI_LEVEL, seed)
    if ci:
        out["ci_low"], out["ci_high"] = round(ci[0], 3), round(ci[1], 3)
    if n < MIN_STAT_N or ci is None:
        out.update(key="too_few", plain=(
            f"Only {n} call{'s' if n != 1 else ''} — far too few to tell skill from luck. "
            f"Any average this early could easily be luck."))
    elif ci[0] > 0:
        out.update(key="positive", plain=(
            "The whole 90% range is above zero: beating SPY on these calls is unlikely to be luck "
            "(it still might not last)."))
    elif ci[1] < 0:
        out.update(key="negative", plain=(
            "The whole 90% range is below zero: lagging SPY is unlikely to be bad luck — "
            "the calls are reliably worse than just holding the index."))
    else:
        out.update(key="inconclusive", plain=(
            "The 90% range crosses zero, so the result could easily be luck either way. "
            "Not statistically significant yet."))
    return out


# --------------------------------------------------------- signal forward returns --
def _add_trading_days(dt: datetime, h: int) -> datetime:
    from . import market_calendar as mc
    d0 = mc.to_et(dt).date()
    d = d0
    for _ in range(h):
        d = mc.next_trading_day(d)
    return dt + timedelta(days=(d - d0).days)


def _tolerance(h: int) -> timedelta:
    return timedelta(days={1: 1.5, 5: 3.0}.get(h, 5.0))


def signal_observations(quote_fn: QuoteFn | None = None, now: datetime | None = None,
                        spy: list[tuple[datetime, float]] | None = None) -> list[dict]:
    """Forward-return observations from stored scans: {rating, h, ret, spy}.

    The forward price is the ticker's price in the first later scan at/after
    the horizon (within a tolerance), or today's quote if the horizon is now.
    At most one call per ticker+rating per horizon window, so a name that sits
    at Strong Buy for a week isn't counted twenty times.
    """
    now = now or _now()
    with db.get_conn() as conn:
        rows = conn.execute("SELECT ran_at, ticker, rating, price FROM signals "
                            "WHERE price IS NOT NULL AND price > 0 ORDER BY id").fetchall()
    series: dict[str, list[tuple[datetime, float, str]]] = defaultdict(list)
    for r in rows:
        dt = _parse(r["ran_at"])
        if dt:
            series[r["ticker"]].append((dt, float(r["price"]), r["rating"] or "Neutral"))
    spy = _spy_series() if spy is None else spy
    quotes: dict[str, float | None] = {}

    def live_px(tk: str) -> float | None:
        if quote_fn is None:
            return None
        if tk not in quotes:
            try:
                q = quote_fn(tk) or {}
                quotes[tk] = _num(q.get("price")) if isinstance(q, dict) else None
            except Exception:
                quotes[tk] = None
        return quotes[tk]

    obs: list[dict] = []
    for tk, pts in series.items():
        pts.sort(key=lambda x: x[0])
        times = [p[0] for p in pts]
        for h in HORIZONS:
            tol = _tolerance(h)
            spacing = timedelta(days=max(1.0, h * 1.4))
            last: dict[str, datetime] = {}
            j = 0
            for dt, px, rating in pts:
                if rating in last and dt - last[rating] < spacing:
                    continue
                target = _add_trading_days(dt, h)
                if target > now:
                    break
                while j < len(times) and times[j] < target:
                    j += 1
                fwd = None
                if j < len(times) and times[j] - target <= tol:
                    fwd = pts[j][1]
                elif now - target <= tol:
                    fwd = live_px(tk)
                if not fwd:
                    continue
                last[rating] = dt
                a, b = spy_at(spy, dt, 2.0), spy_at(spy, target, 2.0)
                obs.append({"ticker": tk, "rating": rating, "h": h,
                            "ret": (fwd / px - 1) * 100,
                            "spy": ((b / a - 1) * 100) if a and b else None})
    return obs


def _demo_signal_observations() -> list[dict]:
    """Deterministic, illustrative forward returns for demo mode (clearly labelled).

    Shape chosen to be realistic, not flattering: a small short-term edge for
    Strong Buy that fades by 20 days (buzz decays), Avoid genuinely weak.
    """
    rng = random.Random(114)
    edge = {"Strong Buy": (0.35, 0.55, -0.6), "Buy": (0.10, 0.30, 0.20),
            "Watch": (0.0, 0.05, 0.10), "Neutral": (-0.05, 0.0, 0.0),
            "Avoid": (-0.20, -0.55, -1.1)}
    counts = {"Strong Buy": 34, "Buy": 58, "Watch": 76, "Neutral": 52, "Avoid": 22}
    obs = []
    for rating, n0 in counts.items():
        for hi, h in enumerate(HORIZONS):
            n = int(n0 * (1.0, 0.8, 0.4)[hi])
            for i in range(n):
                spy = rng.gauss(0.04 * h, 0.9 * math.sqrt(h))
                vol = (1.0 if rating not in ("Strong Buy", "Avoid") else 1.3) * 1.4 * math.sqrt(h)
                ret = spy * 1.1 + edge[rating][hi] + rng.gauss(0, vol)
                obs.append({"ticker": f"D{i}", "rating": rating, "h": h,
                            "ret": ret, "spy": spy})
    return obs


def signal_performance(obs: list[dict], demo: bool = False) -> dict:
    """Aggregate forward-return observations by rating × horizon. Pure."""
    groups: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for o in obs:
        groups[(o["rating"], o["h"])].append(o)
    buckets = []
    for rating in RATING_ORDER:
        hz: dict[str, Any] = {}
        for h in HORIZONS:
            g = groups.get((rating, h)) or []
            if not g:
                hz[str(h)] = None
                continue
            rets = [o["ret"] for o in g]
            with_spy = [o for o in g if o.get("spy") is not None]
            exc = [o["ret"] - o["spy"] for o in with_spy]
            hz[str(h)] = {
                "n": len(g), "avg": _r(statistics.fmean(rets)),
                "median": _r(statistics.median(rets)),
                "win_rate": round(sum(1 for r in rets if r > 0) / len(g) * 100, 1),
                "n_spy": len(with_spy),
                "avg_spy": _r(statistics.fmean([o["spy"] for o in with_spy])) if with_spy else None,
                "avg_excess": _r(statistics.fmean(exc)) if exc else None,
                "beat_spy_rate": round(sum(1 for e in exc if e > 0) / len(exc) * 100, 1) if exc else None,
            }
        if any(hz.values()):
            buckets.append({"rating": rating, "horizons": hz})

    # a plain-words read of the most important comparison
    notes = []
    by = {b["rating"]: b["horizons"] for b in buckets}
    for h in HORIZONS:
        top = (by.get("Strong Buy") or {}).get(str(h)) or (by.get("Buy") or {}).get(str(h))
        if not top or top["n"] < 10:
            continue
        key = "avg_excess" if top.get("avg_excess") is not None else "avg"
        what = "vs SPY" if key == "avg_excess" else "(no SPY comparison)"
        notes.append(f"{h}-day: top-rated calls averaged {_fmt_pct(top[key], 2)} {what} "
                     f"over {top['n']} calls.")
    n_obs = len(obs)
    note = ""
    if not n_obs:
        note = ("No forward returns yet — a call needs at least one trading day and a later scan "
                "(or a live quote) to be judged. Keep scanning.")
    return {"horizons": list(HORIZONS), "buckets": buckets, "observations": n_obs,
            "notes": notes, "note": note, "demo": demo}


# -------------------------------------------------------------- walk-forward --
def _demo_wf_observations() -> list[dict]:
    """Deterministic synthetic tuner history for demo mode: momentum predicted
    returns in older calls, less so recently — the realistic 'edge decays' case."""
    from . import tuning
    rng = random.Random(77)
    start = datetime(2026, 9, 1, 15, tzinfo=timezone.utc)
    obs = []
    n = 120
    for i in range(n):
        strength = 0.9 if i < n * 0.7 else 0.35
        ret = rng.gauss(0, 1.2)
        comps = {c: rng.random() for c in tuning.COMPONENTS}
        comps["price_momentum"] = min(1.0, max(0.0, 0.5 + strength * ret / 4 + rng.gauss(0, .12)))
        comps["mention_velocity"] = min(1.0, max(0.0, 0.5 + 0.25 * ret / 4 + rng.gauss(0, .2)))
        obs.append({"ticker": f"D{i}", "called_at": (start + timedelta(hours=14 * i)).isoformat(),
                    "components": comps, "return_pct": ret * 5, "age_days": 5.0,
                    "daily_return_pct": ret})
    return obs


def walk_forward_section(quote_fn: QuoteFn | None, demo: bool) -> dict:
    from . import tuning
    try:
        if demo:
            res = tuning.walk_forward(_demo_wf_observations())
        elif quote_fn is None:
            res = tuning.walk_forward([])
        else:
            res = tuning.walk_forward_analyse(quote_fn)
    except Exception as e:      # never let the tuner take the report down
        res = {"status": "insufficient", "trusted": False, "observations": 0,
               "reason": f"Walk-forward check unavailable: {e}", "folds": [], "holdout": None}
    res["demo"] = demo
    return res



# ----------------------------------------------------------------------- gate --
def _check(cid: str, label: str, ok: bool | None, detail: str, help_id: str = "") -> dict:
    return {"id": cid, "label": label, "pass": ok, "detail": detail, "term": help_id}


def gate(*, n_calls: int, days: float, conf: dict, mean_excess_net: float | None,
         n_spy: int, max_dd: float | None, wf: dict | None, cfg: dict | None = None,
         curve_vs_spy: float | None = None, pace_per_week: float | None = None) -> dict:
    """The readiness verdict for the signal track record. Pure — every input is
    a plain number/dict. ``conf`` is the confidence block of the per-call
    excess return vs SPY *after costs*.

    * ``ready``   — every check passes (no unknowns).
    * ``failing`` — hard evidence against: drawdown over the limit, a
      significantly negative edge, or a full sample that still lags SPY.
    * ``not_yet`` — everything else (most often: not enough data).
    """
    cfg = {**_cfg(), **(cfg or {})}
    min_calls, min_days = int(cfg["min_trades"]), float(cfg["min_days"])
    dd_lim = float(cfg["max_drawdown_pct"])
    h = int(cfg.get("horizon_days") or DEFAULT_HORIZON)
    cost = float(cfg.get("cost_pct") if cfg.get("cost_pct") is not None else COST_PCT)
    checks: list[dict] = []
    hints: list[str] = []

    # 1. enough judged calls
    ok_calls = n_calls >= min_calls
    checks.append(_check("calls", f"At least {min_calls} judged calls", ok_calls,
                         f"{n_calls} of {min_calls} Buy / Strong Buy calls judged {h} trading days "
                         f"after they were made.", "readiness_gate"))
    if not ok_calls:
        left = min_calls - n_calls
        eta = ""
        if pace_per_week and pace_per_week > 0:
            wk = left / pace_per_week
            eta = (f" — about {wk:.0f} more week{'s' if round(wk) != 1 else ''} at the current pace"
                   if wk >= 1 else " — under a week at the current pace")
        hints.append(f"Keep scanning: {left} more judged call{'s' if left != 1 else ''} needed{eta}. "
                     f"Each call is judged {h} trading days after it's made.")

    # 2. enough calendar time (one hot week proves nothing)
    ok_days = days >= min_days
    checks.append(_check("days", f"At least {min_days:g} days of history", ok_days,
                         f"The judged calls span {days:.0f} of {min_days:g} days.", "readiness_gate"))
    if not ok_days:
        left = math.ceil(min_days - days)
        hints.append(f"Keep scanning for {left} more day{'s' if left != 1 else ''} so the record spans "
                     f"more than one market mood.")
    sample_complete = ok_calls and ok_days

    # 3. beats SPY after costs
    if mean_excess_net is None or n_spy < MIN_SPY_N:
        ok_spy = None
        det = (f"Needs {MIN_SPY_N}+ judged calls with a SPY comparison (have {n_spy})."
               if n_spy < MIN_SPY_N else "No SPY comparison available yet.")
    else:
        ok_spy = mean_excess_net > 0
        det = (f"Average call {_fmt_pct(mean_excess_net, 2)} vs SPY over the same {h} trading days, "
               f"after a {cost:.2f}% round-trip cost.")
        if curve_vs_spy is not None:
            det += f" Equal-weight curve: {_fmt_pct(curve_vs_spy, 2)} vs SPY."
        if not ok_spy:
            hints.append("Holding SPY did better than the average call after costs. Check which ratings drag "
                         "(Signals by rating, below) before trusting the calls with money.")
    checks.append(_check("beats_spy", "Beats SPY after costs", ok_spy, det, "benchmark"))

    # 4. statistically significant (CI lower bound above zero)
    if conf.get("n", 0) < MIN_STAT_N or conf.get("ci_low") is None:
        ok_sig = None
        det = f"Needs {MIN_STAT_N}+ calls to test (have {conf.get('n', 0)})."
    else:
        ok_sig = conf["ci_low"] > 0
        rng_txt = f"90% range {_fmt_pct(conf['ci_low'], 2)} to {_fmt_pct(conf['ci_high'], 2)} per call"
        det = rng_txt + (" — entirely above zero." if ok_sig else " — crosses zero, not significant yet."
                         if conf["ci_high"] >= 0 else " — entirely below zero.")
        if not ok_sig and conf.get("n_needed") and conf["n_needed"] > conf["n"]:
            hints.append(f"If the current average edge held, about {conf['n_needed']} calls would be needed "
                         f"for the 90% range to clear zero (have {conf['n']}).")
        elif not ok_sig:
            hints.append("The confidence range needs to sit above zero; at today's average edge more calls "
                         "won't get it there — the edge itself has to improve.")
    checks.append(_check("significant", "Edge unlikely to be luck (90% range above 0)", ok_sig, det,
                         "confidence_interval"))

    # 5. drawdown of the equal-weight call curve within limit
    if max_dd is None:
        ok_dd = None
        det = "No judged calls yet, so there's no curve to measure."
    else:
        ok_dd = max_dd <= dd_lim
        det = f"Worst peak-to-trough fall of the equal-weight call curve {max_dd:.1f}% (limit {dd_lim:g}%)."
        if not ok_dd:
            hints.append(f"Following every call would have fallen {max_dd:.1f}% from a peak — over your "
                         f"{dd_lim:g}% limit. The calls swing together too much to follow blindly.")
    checks.append(_check("drawdown", f"Max drawdown ≤ {dd_lim:g}%", ok_dd, det, "max_drawdown"))

    # 6. walk-forward: tuned weights hold up on unseen data
    wf = wf or {}
    st = wf.get("status")
    if st in (None, "insufficient"):
        ok_wf = None
        det = wf.get("reason") or "Not enough scored history for an out-of-sample test yet."
    else:
        ok_wf = bool(wf.get("trusted"))
        ho = wf.get("holdout") or {}
        det = wf.get("reason") or ""
        if ho:
            det = (f"Newest {ho.get('test_n')} calls: corr {ho.get('out_of_sample_corr', 0):+.2f} out-of-sample "
                   f"vs {ho.get('in_sample_corr', 0):+.2f} in-sample.")
        if not ok_wf:
            hints.append("Don't apply tuned weights yet — they didn't hold up on newer data. "
                         "Re-check after a few more weeks of scans.")
    checks.append(_check("walk_forward", "Holds up on unseen data (walk-forward)", ok_wf, det, "walk_forward"))

    # ---- verdict ----
    hard_fail = []
    if ok_dd is False:
        hard_fail.append("drawdown")
    if conf.get("n", 0) >= FAIL_STAT_N and conf.get("ci_high") is not None and conf["ci_high"] < 0:
        hard_fail.append("negative_edge")
    if sample_complete and ok_spy is False:
        hard_fail.append("lags_spy")
    if hard_fail:
        status = "failing"
    elif all(c["pass"] is True for c in checks):
        status = "ready"
    else:
        status = "not_yet"
    passed = sum(1 for c in checks if c["pass"] is True)
    pending = sum(1 for c in checks if c["pass"] is None)
    return {"status": status, "checks": checks, "hints": hints, "hard_fail": hard_fail,
            "passed": passed, "pending": pending, "total": len(checks),
            "sample_complete": sample_complete}


VERDICT_LABEL = {"ready": "Ready", "not_yet": "Not yet", "failing": "Failing"}


def _summary(status: str, *, n: int, days: float, cfg: dict, conf: dict,
             max_dd: float | None, hard_fail: list[str], demo: bool) -> str:
    h = int(cfg.get("horizon_days") or DEFAULT_HORIZON)
    lead = {"ready": "Ready (on past signals).", "not_yet": "Not yet.", "failing": "Failing."}[status]
    parts = [lead]
    call_word = f"{n} judged Buy / Strong Buy call{'s' if n != 1 else ''}"
    parts.append(f"The signal track record has {call_word} over {days:.0f} day{'s' if round(days) != 1 else ''} "
                 f"(the bar is {int(cfg['min_trades'])} calls and {float(cfg['min_days']):g} days). "
                 f"Each call counts as a hypothetical equal-weight buy at the call's price, sold {h} trading "
                 f"days later.")
    if conf.get("mean") is not None:
        parts.append(f"The average call did {_fmt_pct(conf.get('mean_gross'), 2)} versus SPY over the same days "
                     f"({_fmt_pct(conf['mean'], 2)} after costs).")
        if conf.get("key") == "too_few":
            parts.append("With this few calls that could easily be luck.")
        elif conf.get("key") == "inconclusive":
            parts.append("The 90% confidence range still crosses zero, so it could easily be luck.")
        elif conf.get("key") == "positive":
            parts.append("The 90% confidence range is above zero, so the edge is unlikely to be pure luck.")
        elif conf.get("key") == "negative":
            parts.append("The 90% confidence range is below zero: the calls reliably do worse than the index.")
    else:
        parts.append("There are no judged calls with a SPY comparison yet, so there is nothing to judge.")
    if status == "failing":
        why = {"drawdown": f"following every call would have fallen {max_dd:.1f}% from a peak, past the "
                           f"{float(cfg['max_drawdown_pct']):g}% limit",
               "negative_edge": "the calls lag SPY by more than luck explains",
               "lags_spy": "after a full sample they still don't beat SPY after costs"}
        parts.append("It is failing because " + " and ".join(why[x] for x in hard_fail if x in why) + ". "
                     "On this evidence an index fund is the better default.")
    elif status == "not_yet":
        parts.append("Nothing here supports putting real money behind these signals yet.")
    else:
        parts.append("That is real evidence, but it's a backtest of past signals, not a promise: real fills, "
                     "taxes and your own timing will differ. If you act on it, start small.")
    if demo:
        parts.append("(Demo data.)")
    return " ".join(parts)


# --------------------------------------------------------------------- report --
def report(quote_fn: QuoteFn | None = None, bars_fn: BarsFn | None = None) -> dict:
    """Build the full report card (the GET /api/report/card contract)."""
    demo = _demo_mode()
    cfg = _cfg()
    now = _now()
    h, cost = int(cfg["horizon_days"]), float(cfg["cost_pct"])
    spy = [] if demo else _spy_series(bars_fn)
    try:
        tr = (_demo_track_calls(now, h, cost) if demo
              else signal_track_record(quote_fn, bars_fn, now, h, cost, spy=spy))
    except Exception as e:           # never let one bad row take the report down
        tr = {"calls": [], "pending": 0, "unpriced": 0, "spy_points": 0, "error": str(e)}
    calls = tr["calls"]

    t0 = min((_parse(c["called_at"]) for c in calls), default=None)
    t1 = max((_parse(c["exit_at"]) for c in calls), default=None)
    days = max(0.0, (t1 - t0).total_seconds() / 86400) if t0 and t1 else 0.0
    pace = (len(calls) / days * 7) if days >= 1 and calls else None

    net = [c["excess_net_pct"] for c in calls if c.get("excess_net_pct") is not None]
    gross = [c["excess_pct"] for c in calls if c.get("excess_pct") is not None]
    conf = confidence(net)
    conf["mean_gross"] = _r(statistics.fmean(gross), 3) if gross else None
    conf["mean_net"] = conf["mean"]
    conf["cost_pct"] = conf["stress_cost_pct"] = cost
    curve = call_curve(calls)
    max_dd = curve["max_drawdown_pct"]

    wf = walk_forward_section(quote_fn, demo)
    try:
        sig_obs = _demo_signal_observations() if demo else signal_observations(quote_fn, now, spy=spy)
    except Exception:
        sig_obs = []
    sig = signal_performance(sig_obs, demo=demo)

    g = gate(n_calls=len(calls), days=days, conf=conf, mean_excess_net=conf["mean"],
             n_spy=len(net), max_dd=max_dd, wf=wf, cfg=cfg, curve_vs_spy=curve["vs_spy_pct"],
             pace_per_week=pace)
    status = g["status"]
    summary = _summary(status, n=len(calls), days=days, cfg=cfg, conf=conf, max_dd=max_dd,
                       hard_fail=g["hard_fail"], demo=demo)
    if not calls:
        g["hints"].insert(0, f"No Buy or Strong Buy call is old enough to judge yet. Keep scanning "
                             f"(scheduled scans help) — each call is judged {h} trading days after it's made.")
    if calls and len(net) < len(calls) and not demo:
        g["hints"].append(f"{len(calls) - len(net)} judged call{'s' if len(calls) - len(net) != 1 else ''} "
                          f"had no SPY price for the same days, so they're left out of the vs-SPY checks.")

    min_calls, min_days = int(cfg["min_trades"]), float(cfg["min_days"])
    prog_calls = {"have": len(calls), "need": min_calls,
                  "pct": round(min(100.0, len(calls) / min_calls * 100), 1) if min_calls else 100.0}
    recent = sorted(calls, key=lambda c: c["exit_at"], reverse=True)[:12]
    return {
        "generated_at": now.isoformat(), "demo": demo, "scope": "signals",
        "verdict": {"status": status, "label": VERDICT_LABEL[status],
                    "passed": g["passed"], "pending": g["pending"], "total": g["total"]},
        "summary": summary, "checks": g["checks"], "hints": g["hints"],
        "progress": {
            "calls": prog_calls, "trades": prog_calls,      # "trades": pre-v3.0 name
            "days": {"have": round(days, 1), "need": min_days,
                     "pct": round(min(100.0, days / min_days * 100), 1) if min_days else 100.0},
            "pace_per_week": _r(pace, 1),
        },
        "track": {
            "horizon_days": h, "cost_pct": cost, "judged": len(calls), "with_spy": len(net),
            "pending": tr.get("pending", 0), "unpriced": tr.get("unpriced", 0),
            "first_call": t0.isoformat() if t0 else None, "last_exit": t1.isoformat() if t1 else None,
            "stats": call_stats(calls),
            "by_rating": {r: call_stats([c for c in calls if c["rating"] == r]) for r in BUY_RATINGS},
            "curve": curve, "recent": recent,
        },
        "stats": conf,
        "signals": sig,
        "walk_forward": wf,
        "config": {"min_trades": min_calls, "min_calls": min_calls, "min_days": min_days,
                   "max_drawdown_pct": float(cfg["max_drawdown_pct"]), "horizon_days": h, "cost_pct": cost},
        "disclaimer": DISCLAIMER,
    }


# ---------------------------------------------------------------------- cache --
def _key() -> str:
    return ("demo:" if _demo_mode() else "live:") + CACHE_NAME


def _app_quote_fn() -> QuoteFn | None:
    from . import quotes
    try:
        qf = quotes.quote_fn_for_app()
    except Exception:
        return None
    if not _demo_mode():
        try:   # price the whole signal history in one parallel batch first
            from stockfinder import server
            server._prefetch_quotes()
        except Exception:
            pass
    return qf


def _app_bars_fn() -> BarsFn | None:
    """Daily closes (Yahoo chart endpoint, cached hourly by engine/risk). Live only."""
    if _demo_mode():
        return None
    from . import risk
    return lambda tk: risk.daily_bars(tk, demo=False)


def _build() -> dict:
    return report(_app_quote_fn(), _app_bars_fn())


def get_report(force: bool = False) -> dict:
    """Cached report (SWR, 10 min). ``force`` recomputes synchronously."""
    key = _key()
    if force:
        cache.invalidate(key)
        cache.warm(key, TTL, _build)
    return cache.get(key, TTL, _build)


def on_scan(result: dict) -> None:
    """After every scan: mark the cached report stale and, if anyone has looked
    at it this session, rebuild it in the background. Never raises."""
    try:
        key = _key()
        cache.invalidate(key)
        with cache._lock:
            seen = key in cache._mem
        if seen:
            threading.Thread(target=lambda: cache.warm(key, TTL, _build), daemon=True,
                             name="report-card").start()
    except Exception:
        pass
