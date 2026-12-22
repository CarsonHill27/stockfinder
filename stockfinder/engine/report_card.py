"""Strategy report card — "is this thing actually working, and is it ready for real money?"

Combines every piece of evidence StockFinder has into one honest verdict:

* **Signal track record** — the strategy under test is the signals themselves.
  Every past non-degen Buy / Strong Buy call from stored scans is treated as a
  hypothetical equal-weight buy, sold a fixed number of trading days later
  (``report_card.horizon_days``, default 10), and compared with SPY priced at
  the same moments, minus a round-trip cost assumption (``report_card.cost_pct``).
  Calls made outside regular hours are bought at the next regular open. While
  a ticker's hypothetical position is still "open", repeat calls on it are
  not counted again. Every called ticker is priced from daily bars, so names
  that faded from scans still count; too many unpriced calls blocks "Ready".
* **Signal performance** — forward returns per rating bucket at 1 / 5 / 20
  trading days, from prices stored in later scans, vs SPY over the same window.
* **Statistical confidence** — mean, week-clustered standard error, t-stat and
  a week-block bootstrap 90% confidence interval of the per-call excess return
  vs SPY after costs (pure Python, fixed seed: same data, same answer).
* **Equity curve** — marked to market at every daily close, slices sized off
  the typical number of open calls and capped at 100% exposure.
* **Walk-forward check** — ``tuning.walk_forward`` on fixed-horizon labels with
  overlapping training labels embargoed: tuned weights only count if they
  still work on newer data the fit never saw.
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
from bisect import bisect_left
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
CURVE_START = 10_000.0        # the equal-weight curve starts from a hypothetical $10,000
MAX_BAR_TICKERS = 1000        # safety valve only: bars are cached, and every called ticker is priced
MIN_STAT_N = 10               # calls before a t-stat / CI means anything
MIN_SPY_N = 5                 # calls with a SPY comparison before "beats SPY" is judged
FAIL_STAT_N = 20              # calls before a significantly-negative edge can fail the gate
BOOT_N = 2000
BOOT_SEED = 2027
CI_LEVEL = 0.90
Z_ONE_SIDED = 1.645           # what mean/SE must exceed for a 90% CI to clear zero
MIN_BLOCKS = 4                # calendar weeks needed before the week-block bootstrap says anything
DISCLAIMER = ("Information, not financial advice. The track record is a backtest of past signals "
              "(hypothetical buys at each call's price with a simple cost model and no taxes), not a "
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
            "horizon_days": DEFAULT_HORIZON, "cost_pct": COST_PCT, "max_unpriced_pct": MAX_UNPRICED_PCT}
    base.update({k: v for k, v in (CONFIG.get("report_card") or {}).items() if v is not None})
    if base.get("min_calls") is not None:          # accept the clearer name too
        base["min_trades"] = base["min_calls"]
    try:
        base["horizon_days"] = max(1, min(60, int(base["horizon_days"])))
    except (TypeError, ValueError):
        base["horizon_days"] = DEFAULT_HORIZON
    base["cost_pct"] = max(0.0, _num(base.get("cost_pct")) or 0.0)
    mu = _num(base.get("max_unpriced_pct"))
    base["max_unpriced_pct"] = MAX_UNPRICED_PCT if mu is None else max(0.0, mu)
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
                                f"AND price IS NOT NULL AND price > 0 {real_only()}").fetchall()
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


# -------------------------------------------------------------- price books --
# Both legs of every comparison (the stock and SPY) are priced at the *same
# moment*: the same intraday scan, the same session's open, or the same
# session's close. A call made outside the regular session (pre-market,
# after-hours, overnight, a weekend scan) can't be bought at its price during
# regular hours, so it is entered at the next regular session's open instead
# (then a later in-session scan that day, then that day's close — in that
# order), never at the stale price that would book the morning gap as gain.
SAME_MOMENT = timedelta(minutes=30)   # a SPY quote this close to a stock quote is "the same moment"
MAX_UNPRICED_PCT = 5.0                # more unpriced calls than this and the record may be survivors only


def _mc():
    from . import market_calendar as mc
    return mc


def _et_at(d: date, t: dtime) -> datetime:
    """ET wall-clock time ``t`` on day ``d`` → aware UTC datetime."""
    mc = _mc()
    if mc._ET is not None:
        return datetime.combine(d, t, tzinfo=mc._ET).astimezone(timezone.utc)
    return datetime.combine(d, t, tzinfo=timezone.utc) + timedelta(hours=5)   # no tz data: EST


def _open_at(d: date) -> datetime:
    return _et_at(d, _mc().OPEN)


def _close_at(d: date) -> datetime:
    return _et_at(d, _mc().close_time(d))


def _td_add(d: date, n: int) -> date:
    mc = _mc()
    for _ in range(n):
        d = mc.next_trading_day(d)
    return d


def _et_day(dt: datetime) -> date:
    return _mc().to_et(dt).date()


def _trading_on_or_before(d: date) -> date:
    mc = _mc()
    return d if mc.is_trading_day(d) else mc.prev_trading_day(d)


class PriceBook:
    """One ticker's prices: daily bars keyed by trading date (open and close)
    plus intraday quotes from stored scans. Pure data, no lookups."""
    __slots__ = ("o", "c", "q", "_qt")

    def __init__(self, bars: Iterable[dict] | None = None,
                 quotes: Iterable[tuple[datetime, float]] | None = None):
        self.o: dict[date, float] = {}
        self.c: dict[date, float] = {}
        for b in bars or []:
            try:
                d = date.fromisoformat(str(b.get("t"))[:10])
            except ValueError:
                continue
            o, c = _num(b.get("o")), _num(b.get("c"))
            if c and c > 0:
                self.c[d] = c
            if o and o > 0:
                self.o[d] = o
        self.q = sorted((dt, float(px)) for dt, px in (quotes or []) if dt and _num(px) and float(px) > 0)
        self._qt = [dt for dt, _ in self.q]

    def open(self, d: date) -> float | None:
        return self.o.get(d)

    def close(self, d: date) -> float | None:
        return self.c.get(d)

    def near(self, dt: datetime, tol: timedelta = SAME_MOMENT) -> float | None:
        """The scan quote closest to ``dt`` within ``tol`` (same moment), else None."""
        i = bisect_left(self._qt, dt)
        best = None
        for j in (i - 1, i):
            if 0 <= j < len(self.q):
                gap = abs(self.q[j][0] - dt)
                if gap <= tol and (best is None or gap < best[0]):
                    best = (gap, self.q[j][1])
        return best[1] if best else None

    def first_between(self, a: datetime, b: datetime) -> tuple[datetime, float] | None:
        i = bisect_left(self._qt, a)
        return self.q[i] if i < len(self.q) and self.q[i][0] <= b else None


def entry_day(call_dt: datetime) -> tuple[date, bool]:
    """(trading day the hypothetical buy happens, whether the call came during the
    regular session). Outside regular hours the buy waits for the next open."""
    mc = _mc()
    et = mc.to_et(call_dt)
    if mc.session(call_dt) == "open":
        return et.date(), True
    d = et.date()
    if mc.is_trading_day(d) and et.time() < mc.OPEN:
        return d, False
    return mc.next_trading_day(d), False


def _plan_target(call_dt: datetime, horizon: int) -> datetime:
    """When a call's holding window ends, before any prices are looked up."""
    e, live = entry_day(call_dt)
    x = _td_add(e, horizon)
    return _et_at(x, _mc().to_et(call_dt).time()) if live else _open_at(x)


def _pick(cands: list[tuple]) -> tuple | None:
    """First candidate with both legs priced; else the first with the stock leg."""
    for c in cands:
        if c[2] and c[3]:
            return c
    for c in cands:
        if c[2]:
            return c
    return None


def price_call(call_dt: datetime, call_px: float, stock: PriceBook, spy: PriceBook, horizon: int,
               now: datetime, live: Callable[[], tuple[float | None, float | None]] | None = None,
               tol: timedelta | None = None) -> tuple[str, dict]:
    """One hypothetical round trip with both legs priced at the same moments. Pure.

    Returns ``("pending", {"target"})``, ``("unpriced", {"target"})`` or
    ``("ok", {...})`` with entry/exit prices for the stock and SPY and daily
    close-to-close marks in between (for the mark-to-market curve)."""
    tol = tol or _tolerance(horizon)
    e, in_session = entry_day(call_dt)
    x = _td_add(e, horizon)
    target0 = _plan_target(call_dt, horizon)
    if target0 > now or _open_at(e) > now:
        return "pending", {"target": target0}

    # ---- entry: (basis, when, stock price, SPY price)
    if in_session:
        ent = [("call", call_dt, call_px, spy.near(call_dt)),
               ("close", _close_at(e), stock.close(e), spy.close(e))]
    else:
        ent = [("next_open", _open_at(e), stock.open(e), spy.open(e))]
        q = stock.first_between(_open_at(e), _close_at(e))
        if q:
            ent.append(("next_scan", q[0], q[1], spy.near(q[0])))
        ent.append(("next_close", _close_at(e), stock.close(e), spy.close(e)))
    got = _pick(ent)
    if not got:
        return "unpriced", {"target": target0}
    basis, ent_at, ent_px, spy_ent = got

    # ---- exit: the same kind of moment `horizon` sessions later
    if basis in ("call", "next_scan"):
        target = _et_at(x, _mc().to_et(ent_at).time())
    elif basis == "next_open":
        target = _open_at(x)
    else:
        target = _close_at(x)
    if target > now:
        return "pending", {"target": target}
    ex: list[tuple] = []
    if basis == "next_open":
        ex.append(("open", target, stock.open(x), spy.open(x)))
    elif basis in ("call", "next_scan"):
        q = stock.first_between(target, _close_at(x))
        if q:
            ex.append(("scan", q[0], q[1], spy.near(q[0])))
    ex.append(("close", _close_at(x), stock.close(x), spy.close(x)))
    q = stock.first_between(max(target, _close_at(x)) + timedelta(seconds=1), target + tol)
    if q:
        ex.append(("scan", q[0], q[1], spy.near(q[0])))
    out = _pick(ex)
    if not out and live is not None and now - target <= tol:
        px, spx = live()
        out = ("quote", now, px, spx) if px else None
    if not out:
        return "unpriced", {"target": target}
    src, ex_at, ex_px, spy_ex = out
    if not spy_ent or not spy_ex:
        spy_ent = spy_ex = None                       # a one-sided SPY price is no comparison

    # ---- daily marks between entry and exit (close to close)
    marks: list[tuple[str, float, float | None]] = []
    d = e
    ex_day = _trading_on_or_before(_et_day(ex_at))
    while d < ex_day:
        ca = _close_at(d)
        if ent_at < ca < ex_at:
            c = stock.close(d)
            if c:
                s = spy.close(d) if spy_ent else None
                marks.append((d.isoformat(), (c / ent_px - 1) * 100, (s / spy_ent - 1) * 100 if s else None))
        d = _mc().next_trading_day(d)
    ret = (ex_px / ent_px - 1) * 100
    spy_pct = (spy_ex / spy_ent - 1) * 100 if spy_ent else None
    marks.append((ex_day.isoformat(), ret, spy_pct))
    return "ok", {"target": target, "entry_basis": basis, "entry_at": ent_at, "entry": ent_px,
                  "spy_entry": spy_ent, "exit_at": ex_at, "exit": ex_px, "exit_source": src,
                  "spy_exit": spy_ex, "return_pct": ret, "spy_pct": spy_pct, "marks": marks}


def _week(dt: datetime) -> str:
    y, w, _ = _et_day(dt).isocalendar()
    return f"{y}-W{w:02d}"


# ------------------------------------------------------- signal track record --
def track_calls(rows: Iterable[dict], horizon: int, now: datetime,
                book_fn: Callable[[str], PriceBook], spy: PriceBook, cost_pct: float = COST_PCT,
                live_fn: Callable[[str], float | None] | None = None) -> dict:
    """Turn stored Buy / Strong Buy calls into hypothetical round trips. Pure
    given ``book_fn`` (ticker → PriceBook), ``spy`` and ``live_fn``.

    * Degen plays and non-buy ratings are skipped.
    * One hypothetical position per ticker at a time: a repeat call while the
      previous one is still inside its holding window doesn't count again.
    * Calls whose window hasn't ended yet are ``pending``; calls whose entry or
      exit can't be priced are ``unpriced`` (left out, never guessed — and the
      gate refuses "Ready" when there are too many of them).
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
    unpriced_tickers: list[str] = []
    for tk, pts in by_tk.items():
        pts.sort(key=lambda x: x["_dt"])
        open_until: datetime | None = None
        book: PriceBook | None = None
        for p in pts:
            dt = p["_dt"]
            if open_until is not None and dt < open_until:
                continue
            if _plan_target(dt, horizon) > now:
                open_until = _plan_target(dt, horizon)
                pending += 1
                continue
            if book is None:
                book = book_fn(tk)
            live = (lambda tk=tk: (live_fn(tk), live_fn("SPY"))) if live_fn else None
            st, info = price_call(dt, float(p["price"]), book, spy, horizon, now, live)
            if st != "ok":
                open_until = info["target"]
                if st == "pending":
                    pending += 1
                else:
                    unpriced += 1
                    unpriced_tickers.append(tk)
                continue
            open_until = info["exit_at"]
            ret, spy_pct = info["return_pct"], info["spy_pct"]
            excess = (ret - spy_pct) if spy_pct is not None else None
            calls.append({
                "ticker": tk, "rating": p.get("rating"), "score": _r(_num(p.get("score")), 1),
                "called_at": dt.isoformat(), "entry_at": info["entry_at"].isoformat(),
                "entry_basis": info["entry_basis"], "exit_at": info["exit_at"].isoformat(),
                "entry": round(info["entry"], 4), "exit": round(info["exit"], 4),
                "exit_source": info["exit_source"],
                "return_pct": round(ret, 3), "net_pct": round(ret - cost_pct, 3),
                "spy_pct": _r(spy_pct, 3), "excess_pct": _r(excess, 3),
                "excess_net_pct": _r(excess - cost_pct, 3) if excess is not None else None,
                "hold_days": round((info["exit_at"] - info["entry_at"]).total_seconds() / 86400, 2),
                "week": _week(dt),
                "_marks": [(d, round(r_, 4), None if s is None else round(s, 4)) for d, r_, s in info["marks"]],
            })
    calls.sort(key=lambda c: (c["called_at"], c["ticker"]))
    return {"calls": calls, "pending": pending, "unpriced": unpriced,
            "unpriced_tickers": sorted(set(unpriced_tickers))}


def public_call(c: dict) -> dict:
    """A call without its internal daily marks (for the API)."""
    return {k: v for k, v in c.items() if not k.startswith("_")}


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
    """Equity curve of an equal-weight book of the calls, marked to market daily. Pure.

    * **Sizing.** Each open call gets ``1 / slots`` of the account, where
      ``slots`` is the *typical* (median) number of calls open at once — not
      the busiest moment, which would shrink every slice and hide losses. On
      busier days the slices shrink to ``1 / open`` so total exposure never
      tops 100% (no leverage); on quieter days the rest sits in cash.
    * **Marking.** Every open call is marked at each daily close from the bars,
      so a call that dips and recovers still shows the dip. The round-trip
      cost is charged on entry. A call with no daily bars is spread evenly
      over the days it was open (its dips can't be seen, only its result).
    * The SPY line puts the same slices into SPY over the same days.
    """
    empty = {"points": [], "start": start, "slots": 0, "max_open": 0, "max_exposure_pct": None,
             "method": "daily_mark", "max_drawdown_pct": None, "final_pct": None,
             "spy_final_pct": None, "vs_spy_pct": None}
    if not calls:
        return empty
    mc = _mc()
    legs = []
    for c in calls:
        ent = _parse(c.get("entry_at") or c["called_at"])
        ex = _parse(c["exit_at"])
        if not ent or not ex:
            continue
        e_day = _et_day(ent)
        first = e_day if (mc.is_trading_day(e_day) and ent < _close_at(e_day)) else mc.next_trading_day(e_day)
        last = max(first, _trading_on_or_before(_et_day(ex)))
        net = float(c["net_pct"])
        cost = (float(c["return_pct"]) - net) if c.get("return_pct") is not None else 0.0
        marks: dict[date, tuple[float, float | None]] = {}
        for d_iso, r_, s in c.get("_marks") or []:
            d = min(last, max(first, _trading_on_or_before(date.fromisoformat(d_iso))))
            marks[d] = (1 + (r_ - cost) / 100, None if s is None else 1 + s / 100)
        spy_final = c.get("spy_pct")
        fin = (1 + net / 100, None if spy_final is None else 1 + float(spy_final) / 100)
        marks[last] = fin
        if len(marks) == 1 and last > first:
            # no daily bars for this call: spread its move evenly over the days it was open
            span, d = [], first
            while d <= last:
                span.append(d)
                d = mc.next_trading_day(d)
            k = len(span)
            for j, d in enumerate(span, 1):
                marks[d] = (max(fin[0], 1e-9) ** (j / k),
                            None if fin[1] is None else max(fin[1], 1e-9) ** (j / k))
        legs.append({"first": first, "last": last, "marks": marks, "ent": ent})
    if not legs:
        return empty

    d, end = min(lg["first"] for lg in legs), max(lg["last"] for lg in legs)
    grid = []
    while d <= end:
        grid.append(d)
        d = mc.next_trading_day(d)
    n_open = {g: sum(1 for lg in legs if lg["first"] <= g <= lg["last"]) for g in grid}
    busy = [n for n in n_open.values() if n > 0]
    slots = max(1, int(math.floor(statistics.median(busy)))) if busy else 1
    has_spy = any(c.get("spy_pct") is not None for c in calls)

    eq = spy_eq = start
    points = [{"ts": min(lg["ent"] for lg in legs).isoformat(), "equity": start,
               "spy": start if has_spy else None}]
    prev = [(1.0, 1.0) for _ in legs]
    max_expo = 0.0
    for g in grid:
        n = n_open[g]
        if n == 0:
            continue
        w = min(1.0 / slots, 1.0 / n)
        max_expo = max(max_expo, w * n)
        r_p = r_s = 0.0
        for i, lg in enumerate(legs):
            if not (lg["first"] <= g <= lg["last"]):
                continue
            mk = lg["marks"].get(g)
            if not mk:
                continue
            pv, ps = prev[i]
            r_p += w * (mk[0] / pv - 1)
            if mk[1] is not None:
                r_s += w * (mk[1] / ps - 1)
                ps = mk[1]
            prev[i] = (mk[0], ps)
        eq *= 1 + r_p
        spy_eq *= 1 + r_s
        points.append({"ts": _close_at(g).isoformat(), "equity": round(eq, 2),
                       "spy": round(spy_eq, 2) if has_spy else None})
    final = (eq / start - 1) * 100
    spy_final = (spy_eq / start - 1) * 100 if has_spy else None
    return {"points": points, "start": start, "slots": slots, "max_open": max(busy) if busy else 0,
            "max_exposure_pct": round(max_expo * 100, 1), "method": "daily_mark",
            "max_drawdown_pct": max_drawdown_pct(p["equity"] for p in points),
            "final_pct": round(final, 2), "spy_final_pct": _r(spy_final),
            "vs_spy_pct": _r(final - spy_final) if spy_final is not None else None}


def real_only() -> str:
    """SQL condition that keeps signals from demo-data scans out of live tracking."""
    return "" if _demo_mode() else db.live_only()


def _signal_rows() -> list[dict]:
    with db.get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT id, ran_at, ticker, rating, score, price, is_degen FROM signals "
            f"WHERE price IS NOT NULL AND price > 0 {real_only()} ORDER BY id")]


class Books:
    """Lazy PriceBooks for every ticker: scan quotes from ``rows`` plus daily
    bars from ``bars_fn`` (cached per build; fetched in parallel on demand)."""

    def __init__(self, rows: Iterable[dict], bars_fn: BarsFn | None,
                 max_tickers: int = MAX_BAR_TICKERS):
        self.quotes: dict[str, list[tuple[datetime, float]]] = defaultdict(list)
        for r in rows:
            dt, px = _parse(r.get("ran_at")), _num(r.get("price"))
            if dt and px and px > 0:
                self.quotes[r["ticker"]].append((dt, px))
        self.bars_fn, self.max_tickers = bars_fn, max_tickers
        self._bars: dict[str, list] = {}
        self._books: dict[str, PriceBook] = {}

    def _fetch(self, tk: str) -> list:
        try:
            return list(self.bars_fn(tk) or []) if self.bars_fn else []
        except Exception:
            return []

    def prefetch(self, tickers: Iterable[str]) -> None:
        if self.bars_fn is None:
            return
        need = [t for t in dict.fromkeys(tickers) if t not in self._bars]
        need = need[:max(0, self.max_tickers - len(self._bars))]
        if len(need) > 1:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=6) as ex:
                for tk, bars in zip(need, ex.map(self._fetch, need)):
                    self._bars[tk] = bars
        elif need:
            self._bars[need[0]] = self._fetch(need[0])

    def get(self, tk: str) -> PriceBook:
        if tk not in self._books:
            if tk not in self._bars and self.bars_fn is not None and len(self._bars) < self.max_tickers:
                self._bars[tk] = self._fetch(tk)
            self._books[tk] = PriceBook(self._bars.get(tk), self.quotes.get(tk))
        return self._books[tk]


def _live_fn(quote_fn: QuoteFn | None) -> Callable[[str], float | None] | None:
    if quote_fn is None:
        return None
    cache_: dict[str, float | None] = {}

    def live(tk: str) -> float | None:
        if tk not in cache_:
            try:
                q = quote_fn(tk) or {}
                cache_[tk] = _num(q.get("price")) if isinstance(q, dict) else None
            except Exception:
                cache_[tk] = None
        return cache_[tk]
    return live


def signal_track_record(quote_fn: QuoteFn | None = None, bars_fn: BarsFn | None = None,
                        now: datetime | None = None, horizon: int = DEFAULT_HORIZON,
                        cost_pct: float = COST_PCT, spy: Any = None,
                        books: Books | None = None) -> dict:
    """The live track record from the ``signals`` table.

    Prices come from daily bars (``bars_fn``, every ticker — so names that
    stopped showing up in scans are still judged) and from the ticker's own
    later scans; today's quote only when the window ends just now. See
    ``price_call`` for the exact entry/exit rules.
    """
    now = now or _now()
    rows = _signal_rows()
    books = books or Books(rows, bars_fn)
    # fetch every ticker that has a call old enough to judge, in parallel
    due = {r["ticker"] for r in rows if r.get("rating") in BUY_RATINGS and not r.get("is_degen")
           and _parse(r.get("ran_at")) and _plan_target(_parse(r["ran_at"]), horizon) <= now}
    books.prefetch(["SPY", *sorted(due)])
    if isinstance(spy, PriceBook):
        spy_book = spy
    elif spy:
        spy_book = PriceBook(quotes=spy)
    else:
        spy_book = books.get("SPY")
    out = track_calls(rows, horizon, now, books.get, spy_book, cost_pct, _live_fn(quote_fn))
    out["spy_points"] = len(spy_book.c) + len(spy_book.q)
    return out


def horizon_labeler(quote_fn: QuoteFn | None, bars_fn: BarsFn | None, now: datetime, horizon: int,
                    books: Books | None = None) -> Callable[[str, datetime, float], dict | None]:
    """Label function for the walk-forward check: a call's return over the same
    fixed ``horizon`` the track record uses (same entry/exit rules), and when
    that label window ends. None while the window is still open or unpriced;
    ``label.stats`` counts the finished windows that were and weren't priced."""
    books = books or Books(_signal_rows(), bars_fn)
    spy = books.get("SPY")
    live = _live_fn(quote_fn)
    stats = {"priced": 0, "unpriced": 0}

    def label(tk: str, called: datetime, px: float) -> dict | None:
        # Don't fetch a year's bars for calls that cannot have matured yet.
        if _plan_target(called, horizon) > now:
            return None
        lv = (lambda: (live(tk), live("SPY"))) if live else None
        st, info = price_call(called, px, books.get(tk), spy, horizon, now, lv)
        if st == "unpriced":
            stats["unpriced"] += 1
        if st != "ok":
            return None
        stats["priced"] += 1
        return {"return_pct": info["return_pct"], "label_end": info["exit_at"].isoformat(),
                "entry_at": info["entry_at"].isoformat()}
    label.stats = stats
    # the same tickers label() would ask for one by one, fetched in parallel
    label.prefetch = lambda calls: books.prefetch(tk for tk, called in calls if _plan_target(called, horizon) <= now)
    return label


def tuning_analysis(quote_fn: QuoteFn | None = None, bars_fn: BarsFn | None = None,
                    demo: bool | None = None, now: datetime | None = None) -> dict:
    """Weight suggestions for the tuning panel and ``cli tune``, on the same
    fixed-horizon labels as the walk-forward check. In demo mode only stored scan
    prices are used, and the result is never marked as fit to apply."""
    from . import tuning
    demo = _demo_mode() if demo is None else demo
    now = now or _now()
    cfg = _cfg()
    h = int(cfg["horizon_days"])
    rows = _signal_rows()
    if demo:
        # No market data to ask, so each day's stored scan price stands in for its
        # bar (seeded scans often fall outside market hours, where a bar is needed).
        quote_fn, days = None, defaultdict(dict)
        for r in rows:
            if (dt := _parse(r.get("ran_at"))):
                days[r["ticker"]][_et_day(dt).isoformat()] = r["price"]

        def bars_fn(tk: str) -> list[dict]:
            return [{"t": d, "o": px, "c": px} for d, px in days.get(tk, {}).items()]
    books = Books(rows, bars_fn)
    due = {r["ticker"] for r in rows
           if (dt := _parse(r.get("ran_at"))) and _plan_target(dt, h) <= now}
    books.prefetch(["SPY", *sorted(due)])
    return tuning.analyse(horizon_labeler(quote_fn, bars_fn, now, h, books=books), h, now,
                          demo=demo, max_unpriced_pct=float(cfg["max_unpriced_pct"]))


_DEMO_TRACK_TICKERS = ("AAPL", "MSFT", "NVDA", "AMD", "GOOGL", "PLTR", "SOFI", "TSLA", "KO", "PEP",
                       "AMZN", "META", "AVGO", "CRM", "NFLX", "COST", "UBER", "SHOP", "CRWD", "PANW",
                       "MU", "ARM", "HOOD", "COIN", "RKLB", "DKNG", "ABNB", "LLY")
DEMO_EDGE = {"Strong Buy": 1.8, "Buy": 0.5}      # % drift over the holding window (illustrative)
DEMO_DAYS = 52                                   # sessions of demo history (~10 weeks)


def demo_history(now: datetime, horizon: int) -> tuple[list[dict], dict[str, list[dict]], list[dict]]:
    """(calls, ticker -> bars, SPY bars) behind the demo track record. Deterministic
    and illustrative; the edge lab builds on the same history so both agree.

    Synthetic daily bars (SPY plus every demo ticker as beta × SPY + noise, with a
    small drift after Strong Buy calls) go through the exact same pricing rules
    as live data — next-open entries for off-hours calls, same-moment SPY,
    daily marks. Shaped to be realistic, not flattering: a small average edge
    over SPY that is nowhere near statistically certain."""
    from ..seed.sample_data import SAMPLE_QUOTES
    mc = _mc()
    rng = random.Random(7)
    # Built in trading-day space (the last DEMO_DAYS sessions), so the demo looks
    # the same whatever today's date is. Today's bar is partial once it has opened.
    days: list[date] = []
    d = _et_day(now)
    if not (mc.is_trading_day(d) and _open_at(d) <= now):
        d = mc.prev_trading_day(d)
    while len(days) < DEMO_DAYS:
        days.append(d)
        d = mc.prev_trading_day(d)
    days.reverse()

    # 1) the calls — about two a session; some pre-market or after-hours
    picks = []
    for d in days[:-1]:
        for _ in range(rng.choice((2, 2, 3, 3, 4))):
            u = rng.random()
            if u < 0.6:
                t = _open_at(d) + timedelta(minutes=15 + rng.uniform(0, 330))
            elif u < 0.8:
                t = _et_at(d, dtime(7, 0)) + timedelta(minutes=rng.uniform(0, 135))
            else:
                t = _close_at(d) + timedelta(minutes=15 + rng.uniform(0, 210))
            tk = rng.choice(_DEMO_TRACK_TICKERS)
            rating = "Strong Buy" if rng.random() < 0.35 else "Buy"
            picks.append((t, tk, rating, round(rng.uniform(62, 90), 1)))
    picks.sort(key=lambda p: p[0])

    # 2) SPY: overnight gap + regular session
    spy_bars, spy_gap, spy_day = [], {}, {}
    lvl = 640.0
    for d in days:
        g, s = rng.gauss(0.0, 0.0025), rng.gauss(0.0005, 0.0075)
        o = lvl * (1 + g)
        lvl = o * (1 + s)
        spy_gap[d], spy_day[d] = g, s
        spy_bars.append({"t": d.isoformat(), "o": round(o, 2), "c": round(lvl, 2)})

    # 3) tickers: beta × SPY + noise, plus the call's edge spread over its window
    drift: dict[str, dict[date, float]] = defaultdict(lambda: defaultdict(float))
    for t, tk, rating, _ in picks:
        e, _live = entry_day(t)
        dd = e
        for _ in range(horizon):
            drift[tk][dd] += DEMO_EDGE[rating] / 100 / horizon
            dd = mc.next_trading_day(dd)
    bars: dict[str, list[dict]] = {}
    for tk in sorted({p[1] for p in picks}):
        r2 = random.Random(f"demo-{tk}")
        beta, vol = r2.uniform(0.8, 1.4), r2.uniform(0.014, 0.024)
        px = (_num((SAMPLE_QUOTES.get(tk) or {}).get("price")) or 20 + (sum(map(ord, tk)) % 380)) * 0.9
        out = []
        for d in days:
            o = px * (1 + beta * spy_gap[d] + r2.gauss(0, vol * 0.35))
            px = o * (1 + beta * spy_day[d] + drift[tk][d] + r2.gauss(0, vol * 0.94))
            out.append({"t": d.isoformat(), "o": round(o, 4), "c": round(px, 4)})
        bars[tk] = out

    # 4) the price at each call: inside the session, part-way from open to close;
    #    outside it, a thin pre/after-hours quote near the last close
    rows = []
    for t, tk, rating, score in picks:
        e, in_session = entry_day(t)
        by_day = {b["t"]: b for b in bars[tk]}
        if in_session and e.isoformat() in by_day:
            b = by_day[e.isoformat()]
            frac = (t - _open_at(e)) / (_close_at(e) - _open_at(e))
            price = b["o"] + (b["c"] - b["o"]) * frac
        else:
            prior = [b for b in bars[tk] if b["t"] < e.isoformat()]      # last close before the next open
            price = (prior[-1]["c"] if prior else bars[tk][0]["o"]) * (1 + rng.gauss(0, 0.01))
        rows.append({"ran_at": t.isoformat(), "ticker": tk, "rating": rating, "score": score,
                     "price": round(price, 2), "is_degen": 0})

    return rows, bars, spy_bars


def _demo_track_calls(now: datetime, horizon: int, cost_pct: float) -> dict:
    """The demo track record: ``demo_history`` run through the live pricing rules."""
    rows, bars, spy_bars = demo_history(now, horizon)
    quotes: dict[str, list] = defaultdict(list)
    for r in rows:
        quotes[r["ticker"]].append((_parse(r["ran_at"]), r["price"]))
    spy = PriceBook(spy_bars)
    out = track_calls(rows, horizon, now, lambda tk: PriceBook(bars.get(tk), quotes.get(tk)), spy, cost_pct)
    out["spy_points"] = len(spy_bars)
    return out


# --------------------------------------------------------------- statistics --
def _blocks(xs: list[float], groups: list[Any]) -> list[tuple[float, int]]:
    by: dict[Any, list[float]] = defaultdict(list)
    for x, g in zip(xs, groups):
        by[g].append(x)
    return [(sum(v), len(v)) for _, v in sorted(by.items(), key=lambda kv: str(kv[0]))]


def bootstrap_ci(xs: list[float], n_boot: int = BOOT_N, level: float = CI_LEVEL,
                 seed: int = BOOT_SEED, groups: list[Any] | None = None) -> tuple[float, float] | None:
    """Percentile bootstrap CI of the mean. Deterministic for a given seed.

    With ``groups`` (e.g. the calendar week of each call) it is a *block*
    bootstrap: whole weeks are re-drawn with replacement, because calls made in
    the same week ride the same market and are not independent. Needs at least
    ``MIN_BLOCKS`` weeks; fewer → None (too little to say)."""
    n = len(xs)
    if n < 3:
        return None
    rng = random.Random(seed)
    if groups is None:
        means = sorted(sum(rng.choices(xs, k=n)) / n for _ in range(n_boot))
    else:
        bl = _blocks(xs, groups)
        g = len(bl)
        if g < MIN_BLOCKS:
            return None
        means = []
        for _ in range(n_boot):
            pick = rng.choices(bl, k=g)
            means.append(sum(p[0] for p in pick) / sum(p[1] for p in pick))
        means.sort()
    alpha = (1 - level) / 2
    lo = means[max(0, int(math.floor(alpha * n_boot)))]
    hi = means[min(n_boot - 1, int(math.ceil((1 - alpha) * n_boot)) - 1)]
    return lo, hi


def confidence(xs: list[float], n_boot: int = BOOT_N, seed: int = BOOT_SEED,
               groups: list[Any] | None = None) -> dict:
    """Mean, SE, t-stat and bootstrap CI of per-call excess returns, in plain words.

    ``groups`` (the call's calendar week) switches to a week-block bootstrap and
    a week-clustered standard error, so a week where everything moved together
    counts as one piece of evidence, not ten."""
    pairs = [(float(x), g) for x, g in zip(xs, groups if groups is not None else [None] * len(xs))
             if x is not None and math.isfinite(float(x))]
    xs = [p[0] for p in pairs]
    gs = [p[1] for p in pairs] if groups is not None else None
    n = len(xs)
    n_blocks = len(set(gs)) if gs is not None else None
    out: dict[str, Any] = {"n": n, "mean": None, "std": None, "se": None, "t": None,
                           "ci_low": None, "ci_high": None, "level": CI_LEVEL,
                           "n_needed": None, "method": "week_blocks" if gs is not None else "iid",
                           "blocks": n_blocks}
    if n == 0:
        out.update(key="none", plain="No judged calls with a SPY comparison yet.")
        return out
    mean = statistics.fmean(xs)
    out["mean"] = round(mean, 3)
    if n >= 2:
        sd = statistics.stdev(xs)
        se = se_iid = sd / math.sqrt(n)
        if gs is not None and n_blocks and n_blocks >= 2:
            resid = _blocks([x - mean for x in xs], gs)
            se = math.sqrt(n_blocks / (n_blocks - 1) * sum(s * s for s, _ in resid)) / n
        out["std"], out["se"] = round(sd, 3), round(se, 3)
        out["t"] = round(mean / se, 2) if se > 0 else None
        if mean > 0 and sd > 0:
            deff = (se / se_iid) ** 2 if se_iid > 0 else 1.0     # design effect of same-week clustering
            out["n_needed"] = int(math.ceil((Z_ONE_SIDED * sd / mean) ** 2 * max(1.0, deff)))
    ci = bootstrap_ci(xs, n_boot, CI_LEVEL, seed, groups=gs)
    if ci:
        out["ci_low"], out["ci_high"] = round(ci[0], 3), round(ci[1], 3)
    if n < MIN_STAT_N:
        out.update(key="too_few", plain=(
            f"Only {n} call{'s' if n != 1 else ''} so far. That's far too few to tell skill from luck."))
    elif ci is None:
        out.update(key="too_few", plain=(
            f"Only {n_blocks} week{'s' if n_blocks != 1 else ''} of calls. Calls in the same week move "
            f"together, so at least {MIN_BLOCKS} weeks are needed to tell skill from luck."))
    elif ci[0] > 0:
        out.update(key="positive", plain=(
            "The whole 90% range is above zero: beating SPY on these calls is unlikely to be luck "
            "(it still might not last)."))
    elif ci[1] < 0:
        out.update(key="negative", plain=(
            "The whole 90% range is below zero, so lagging SPY is unlikely to be bad luck. "
            "The calls are reliably worse than just holding the index."))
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
                            f"WHERE price IS NOT NULL AND price > 0 {real_only()} ORDER BY id").fetchall()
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
        note = ("No forward returns yet. A call needs at least one trading day and a later scan "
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
        called = start + timedelta(hours=14 * i)
        obs.append({"ticker": f"D{i}", "called_at": called.isoformat(),
                    "label_end": (called + timedelta(days=14)).isoformat(),   # 10 trading days
                    "components": comps, "return_pct": ret * 10, "age_days": 10.0,
                    "daily_return_pct": ret})
    return obs


def walk_forward_section(quote_fn: QuoteFn | None, demo: bool,
                         labeler: Callable[[str, datetime, float], dict | None] | None = None,
                         horizon: int = DEFAULT_HORIZON, now: datetime | None = None) -> dict:
    """Walk-forward check on fixed-horizon labels (the same ``horizon`` and
    entry/exit rules as the track record), with overlapping training labels
    embargoed. ``quote_fn`` is only used for a label window that ends just now."""
    from . import tuning
    try:
        if demo:
            res = tuning.walk_forward(_demo_wf_observations())
        elif labeler is None:
            res = tuning.walk_forward([])
        else:
            res = tuning.walk_forward_analyse(labeler, horizon, now)
    except Exception as e:      # never let the tuner take the report down
        res = {"status": "insufficient", "trusted": False, "observations": 0,
               "reason": f"Walk-forward check unavailable: {e}", "folds": [], "holdout": None}
    res["demo"] = demo
    res["label_horizon_days"] = horizon
    return res


# ----------------------------------------------------------------------- gate --
def _check(cid: str, label: str, ok: bool | None, detail: str, help_id: str = "") -> dict:
    return {"id": cid, "label": label, "pass": ok, "detail": detail, "term": help_id}


def gate(*, n_calls: int, days: float, conf: dict, mean_excess_net: float | None,
         n_spy: int, max_dd: float | None, wf: dict | None, cfg: dict | None = None,
         curve_vs_spy: float | None = None, pace_per_week: float | None = None,
         unpriced: int = 0) -> dict:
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
            eta = (f", about {wk:.0f} more week{'s' if round(wk) != 1 else ''} at the current pace"
                   if wk >= 1 else ", under a week at the current pace")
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

    # 3. coverage: (almost) every call priced — otherwise only the survivors are graded
    lim = float(cfg.get("max_unpriced_pct") if cfg.get("max_unpriced_pct") is not None else MAX_UNPRICED_PCT)
    total = n_calls + max(0, int(unpriced or 0))
    if total == 0:
        ok_cov = None
        det = "No call is old enough to price yet."
    else:
        share = unpriced / total * 100
        ok_cov = share <= lim
        det = (f"{unpriced} of {total} calls couldn't be priced at entry or exit ({share:.1f}%, limit {lim:g}%)."
               if unpriced else
               f"All {total} calls were priced, including names that dropped out of later scans.")
        if not ok_cov:
            hints.append(f"{unpriced} calls couldn't be priced, so the record may only show the names that "
                         f"survived. It can't be trusted until daily prices load for them: check Data health, "
                         f"then rebuild the card.")
    checks.append(_check("coverage", f"Every call priced (at most {lim:g}% missing)", ok_cov, det,
                         "survivorship_bias"))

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
        det = rng_txt + (", entirely above zero." if ok_sig else ", crosses zero, not significant yet."
                         if conf["ci_high"] >= 0 else ", entirely below zero.")
        if not ok_sig and conf.get("n_needed") and conf["n_needed"] > conf["n"]:
            hints.append(f"If the current average edge held, about {conf['n_needed']} calls would be needed "
                         f"for the 90% range to clear zero (have {conf['n']}).")
        elif not ok_sig:
            hints.append("The confidence range needs to sit above zero; at today's average edge more calls "
                         "won't get it there. The edge itself has to improve.")
    checks.append(_check("significant", "Edge unlikely to be luck (90% range above 0)", ok_sig, det,
                         "confidence_interval"))

    # 5. drawdown of the equal-weight call curve within limit
    if max_dd is None:
        ok_dd = None
        det = "No judged calls yet, so there's no curve to measure."
    else:
        ok_dd = max_dd <= dd_lim
        det = (f"Worst peak-to-trough fall of the call curve, marked to market daily: {max_dd:.1f}% "
               f"(limit {dd_lim:g}%).")
        if not ok_dd:
            hints.append(f"Following every call would have fallen {max_dd:.1f}% from a peak, over your "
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
                   f"vs {ho.get('in_sample_corr', 0):+.2f} in-sample, on fixed {h}-day returns.")
        if not ok_wf:
            hints.append("Don't apply tuned weights yet. They didn't hold up on newer data. "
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
             max_dd: float | None, hard_fail: list[str], demo: bool,
             not_passed: Iterable[str] = ()) -> str:
    not_passed = set(not_passed)
    h = int(cfg.get("horizon_days") or DEFAULT_HORIZON)
    lead = {"ready": "Ready (on past signals).", "not_yet": "Not yet.", "failing": "Failing."}[status]
    parts = [lead]
    call_word = f"{n} judged Buy / Strong Buy call{'s' if n != 1 else ''}"
    parts.append(f"The signal track record has {call_word} over {days:.0f} day{'s' if round(days) != 1 else ''} "
                 f"(the bar is {int(cfg['min_trades'])} calls and {float(cfg['min_days']):g} days). "
                 f"Each call counts as a hypothetical equal-weight buy at the call's price (or the next "
                 f"market open if the call came outside market hours), sold {h} trading days later.")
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
    if status == "not_yet" and "coverage" in not_passed:
        parts.append("Too many calls couldn't be priced to trust the record yet.")
    if demo:
        parts.append("(Demo data.)")
    return " ".join(parts)


# --------------------------------------------------------------------- report --
def report(quote_fn: QuoteFn | None = None, bars_fn: BarsFn | None = None) -> dict:
    """Build the full report card (what GET /api/report/card returns)."""
    demo = _demo_mode()
    cfg = _cfg()
    now = _now()
    h, cost = int(cfg["horizon_days"]), float(cfg["cost_pct"])
    spy = [] if demo else _spy_series(bars_fn)
    books = None
    try:
        if demo:
            tr = _demo_track_calls(now, h, cost)
        else:
            books = Books(_signal_rows(), bars_fn)
            tr = signal_track_record(quote_fn, bars_fn, now, h, cost, books=books)
    except Exception as e:           # never let one bad row take the report down
        tr = {"calls": [], "pending": 0, "unpriced": 0, "spy_points": 0, "error": str(e)}
    calls = tr["calls"]
    unpriced = int(tr.get("unpriced") or 0)

    t0 = min((_parse(c["called_at"]) for c in calls), default=None)
    t1 = max((_parse(c["exit_at"]) for c in calls), default=None)
    days = max(0.0, (t1 - t0).total_seconds() / 86400) if t0 and t1 else 0.0
    pace = (len(calls) / days * 7) if days >= 1 and calls else None

    with_spy = [c for c in calls if c.get("excess_net_pct") is not None]
    net = [c["excess_net_pct"] for c in with_spy]
    gross = [c["excess_pct"] for c in with_spy]
    # calls in the same week ride the same market → resample whole weeks
    conf = confidence(net, groups=[c.get("week") or _week(_parse(c["called_at"])) for c in with_spy])
    conf["mean_gross"] = _r(statistics.fmean(gross), 3) if gross else None
    conf["mean_net"] = conf["mean"]
    conf["cost_pct"] = conf["stress_cost_pct"] = cost
    curve = call_curve(calls)
    max_dd = curve["max_drawdown_pct"]

    labeler = None if demo or books is None else horizon_labeler(quote_fn, bars_fn, now, h, books=books)
    wf = walk_forward_section(quote_fn, demo, labeler, h, now)
    try:
        sig_obs = _demo_signal_observations() if demo else signal_observations(quote_fn, now, spy=spy)
    except Exception:
        sig_obs = []
    sig = signal_performance(sig_obs, demo=demo)

    g = gate(n_calls=len(calls), days=days, conf=conf, mean_excess_net=conf["mean"],
             n_spy=len(net), max_dd=max_dd, wf=wf, cfg=cfg, curve_vs_spy=curve["vs_spy_pct"],
             pace_per_week=pace, unpriced=unpriced)
    status = g["status"]
    summary = _summary(status, n=len(calls), days=days, cfg=cfg, conf=conf, max_dd=max_dd,
                       hard_fail=g["hard_fail"], demo=demo,
                       not_passed=[c["id"] for c in g["checks"] if c["pass"] is False])
    if not calls:
        g["hints"].insert(0, f"No Buy or Strong Buy call is old enough to judge yet. Keep scanning "
                             f"(scheduled scans help). Each call is judged {h} trading days after it's made.")
    if calls and len(net) < len(calls) and not demo:
        g["hints"].append(f"{len(calls) - len(net)} judged call{'s' if len(calls) - len(net) != 1 else ''} "
                          f"had no SPY price for the same days, so they're left out of the vs-SPY checks.")

    min_calls, min_days = int(cfg["min_trades"]), float(cfg["min_days"])
    prog_calls = {"have": len(calls), "need": min_calls,
                  "pct": round(min(100.0, len(calls) / min_calls * 100), 1) if min_calls else 100.0}
    recent = [public_call(c) for c in sorted(calls, key=lambda c: c["exit_at"], reverse=True)[:12]]
    judged_total = len(calls) + unpriced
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
            "pending": tr.get("pending", 0), "unpriced": unpriced,
            "unpriced_pct": round(unpriced / judged_total * 100, 1) if judged_total else None,
            "unpriced_tickers": (tr.get("unpriced_tickers") or [])[:20],
            "off_hours_entries": sum(1 for c in calls if str(c.get("entry_basis", "")).startswith("next_")),
            "first_call": t0.isoformat() if t0 else None, "last_exit": t1.isoformat() if t1 else None,
            "stats": call_stats(calls),
            "by_rating": {r: call_stats([c for c in calls if c["rating"] == r]) for r in BUY_RATINGS},
            "curve": curve, "recent": recent,
        },
        "stats": conf,
        "signals": sig,
        "walk_forward": wf,
        "config": {"min_trades": min_calls, "min_calls": min_calls, "min_days": min_days,
                   "max_drawdown_pct": float(cfg["max_drawdown_pct"]), "horizon_days": h, "cost_pct": cost,
                   "max_unpriced_pct": float(cfg["max_unpriced_pct"])},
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
    """Daily bars, one year back (Yahoo chart endpoint, cached hourly by engine/risk). Live only."""
    if _demo_mode():
        return None
    from . import risk
    return lambda tk: risk.daily_bars(tk, demo=False, rng="1y")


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
