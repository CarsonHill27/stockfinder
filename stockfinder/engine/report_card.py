"""Strategy report card — "is this thing actually working, and is it ready for real money?"

Combines every piece of evidence StockFinder has into one honest verdict:

* **Paper auto-trader results** — the auto-trader is the strategy under test.
  Closed trades are rebuilt from the paper trade log (average-cost, same as
  ``engine/paper.py``), each compared with SPY over the *same holding window*.
* **Signal performance** — forward returns per rating bucket at 1 / 5 / 20
  trading days, from prices stored in later scans, vs SPY over the same window.
* **Statistical confidence** — mean, standard error, t-stat and a bootstrap
  90% confidence interval of the per-trade excess return vs SPY (pure Python,
  fixed seed so the same data always gives the same answer).
* **Walk-forward check** — ``tuning.walk_forward``: tuned weights only count if
  they still work on newer data the fit never saw.
* **Readiness gate** — ``ready | not_yet | failing`` with a checklist. Built to
  be conservative: missing data is never a pass, and "ready" needs every check.

Nothing here is financial advice and nothing here places orders. The whole
point is to make "should I trust this with real money?" a question the data
answers, instead of a feeling.
"""
from __future__ import annotations

import math
import random
import statistics
import threading
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable

from .. import cache, db
from ..config import CONFIG

QuoteFn = Callable[[str], Any]

TTL = 600                     # report cache: 10 minutes (stale-while-revalidate)
CACHE_NAME = "report_card"
HORIZONS = (1, 5, 20)         # trading days for the signal forward-return study
RATING_ORDER = ["Strong Buy", "Buy", "Watch", "Neutral", "Avoid"]
STRESS_COST_PCT = 0.20        # extra round-trip cost on top of paper slippage (real fills are worse)
MIN_STAT_N = 10               # trades before a t-stat / CI means anything
MIN_SPY_N = 5                 # trades with a SPY comparison before "beats SPY" is judged
FAIL_STAT_N = 20              # trades before a significantly-negative edge can fail the gate
BOOT_N = 2000
BOOT_SEED = 2027
CI_LEVEL = 0.90
Z_ONE_SIDED = 1.645           # what mean/SE must exceed for a 90% CI to clear zero
DISCLAIMER = ("Information, not financial advice. Paper results ignore taxes and real-world "
              "fills; past results don't guarantee future ones. StockFinder never places real orders.")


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
    base = {"min_trades": 50, "min_days": 28, "max_drawdown_pct": 15.0}
    base.update({k: v for k, v in (CONFIG.get("report_card") or {}).items() if v is not None})
    return base


def _fmt_pct(x: float | None, d: int = 1) -> str:
    return "—" if x is None else f"{x:+.{d}f}%"


# ------------------------------------------------------- closed paper trades --
def round_trips(trades: Iterable[dict]) -> list[dict]:
    """Replay the paper trade log into closed trades (one per sell). Pure.

    Uses the same average-cost book as ``paper._book``: a sell realises
    ``(fill - avg_cost) * shares``. Each closed trade inherits the *source* of
    the buy that opened its lot (auto = the strategy under test).
    """
    pos: dict[str, dict] = {}
    out: list[dict] = []
    for t in trades:
        tk = t["ticker"]
        sh = float(t["shares"])
        px = float(t["price"])
        p = pos.get(tk)
        if t["side"] == "buy":
            if p is None:
                p = pos[tk] = {"shares": 0.0, "cost": 0.0, "opened_at": t["ts"],
                               "source": t.get("source") or "manual",
                               "reason": t.get("reason") or ""}
            p["shares"] += sh
            p["cost"] += float(t["value"]) if t.get("value") is not None else sh * px
            continue
        if p is None or p["shares"] <= 0:
            continue
        avg = p["cost"] / p["shares"] if p["shares"] > 1e-9 else 0.0
        n = min(sh, p["shares"])
        basis = avg * n
        pnl = _num(t.get("pnl"))
        if pnl is None:
            pnl = (px - avg) * n
        opened, closed = _parse(p["opened_at"]), _parse(t["ts"])
        out.append({
            "ticker": tk, "source": p["source"], "entry_reason": p["reason"],
            "exit_reason": t.get("reason") or "",
            "opened_at": p["opened_at"], "closed_at": t["ts"],
            "shares": round(n, 4), "cost": round(basis, 2), "pnl": round(pnl, 2),
            "return_pct": round(pnl / basis * 100, 3) if basis > 0 else 0.0,
            "hold_days": (round((closed - opened).total_seconds() / 86400, 2)
                          if opened and closed else None),
        })
        p["shares"] -= n
        if p["shares"] <= 0.00005:
            del pos[tk]
        else:
            p["cost"] = avg * p["shares"]
    return out


def trade_stats(closed: list[dict]) -> dict:
    """Win rate, average win/loss, profit factor, expectancy… Pure."""
    n = len(closed)
    if not n:
        return {"n": 0, "wins": 0, "losses": 0, "win_rate": None, "avg_win": None,
                "avg_loss": None, "avg_win_pct": None, "avg_loss_pct": None,
                "profit_factor": None, "profit_factor_inf": False,
                "expectancy": None, "expectancy_pct": None, "total_pnl": 0.0,
                "avg_hold_days": None, "best_pct": None, "worst_pct": None}
    wins = [t for t in closed if t["pnl"] > 0]
    losses = [t for t in closed if t["pnl"] < 0]
    gross_win = sum(t["pnl"] for t in wins)
    gross_loss = -sum(t["pnl"] for t in losses)
    holds = [t["hold_days"] for t in closed if t.get("hold_days") is not None]
    rets = [t["return_pct"] for t in closed]
    return {
        "n": n, "wins": len(wins), "losses": len(losses),
        "win_rate": round(len(wins) / n * 100, 1),
        "avg_win": _r(statistics.fmean([t["pnl"] for t in wins])) if wins else None,
        "avg_loss": _r(statistics.fmean([t["pnl"] for t in losses])) if losses else None,
        "avg_win_pct": _r(statistics.fmean([t["return_pct"] for t in wins])) if wins else None,
        "avg_loss_pct": _r(statistics.fmean([t["return_pct"] for t in losses])) if losses else None,
        # no losing trades yet → profit factor is undefined (∞); never show a fake number
        "profit_factor": _r(gross_win / gross_loss) if gross_loss > 0 else None,
        "profit_factor_inf": gross_loss == 0 and gross_win > 0,
        "expectancy": _r(sum(t["pnl"] for t in closed) / n),
        "expectancy_pct": _r(statistics.fmean(rets), 3),
        "total_pnl": _r(sum(t["pnl"] for t in closed)),
        "avg_hold_days": _r(statistics.fmean(holds), 1) if holds else None,
        "best_pct": _r(max(rets)), "worst_pct": _r(min(rets)),
    }


# ----------------------------------------------------------------- SPY path --
def _spy_series() -> list[tuple[datetime, float]]:
    """SPY readings the paper account recorded with each equity snapshot."""
    try:
        with db.get_conn() as conn:
            rows = conn.execute("SELECT ts, spy FROM paper_equity WHERE spy IS NOT NULL "
                                "AND spy > 0 ORDER BY ts").fetchall()
    except Exception:
        return []
    out = []
    for r in rows:
        dt = _parse(r["ts"])
        if dt:
            out.append((dt, float(r["spy"])))
    return out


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


def attach_spy(closed: list[dict], series: list[tuple[datetime, float]]) -> list[dict]:
    """Add SPY's return over each trade's holding window, and the excess vs SPY."""
    for t in closed:
        a = spy_at(series, _parse(t["opened_at"]))
        b = spy_at(series, _parse(t["closed_at"]))
        if a and b:
            t["spy_pct"] = round((b / a - 1) * 100, 3)
            t["excess_pct"] = round(t["return_pct"] - t["spy_pct"], 3)
        else:
            t["spy_pct"] = t["excess_pct"] = None
    return closed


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
    """Mean, SE, t-stat and bootstrap CI of per-trade excess returns, in plain words."""
    xs = [float(x) for x in xs if x is not None and math.isfinite(float(x))]
    n = len(xs)
    out: dict[str, Any] = {"n": n, "mean": None, "std": None, "se": None, "t": None,
                           "ci_low": None, "ci_high": None, "level": CI_LEVEL,
                           "n_needed": None}
    if n == 0:
        out.update(key="none", plain="No closed trades with a SPY comparison yet.")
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
            f"Only {n} trade{'s' if n != 1 else ''} — far too few to tell skill from luck. "
            f"Any average this early could easily be luck."))
    elif ci[0] > 0:
        out.update(key="positive", plain=(
            "The whole 90% range is above zero: beating SPY on these trades is unlikely to be luck "
            "(it still might not last)."))
    elif ci[1] < 0:
        out.update(key="negative", plain=(
            "The whole 90% range is below zero: lagging SPY is unlikely to be bad luck — "
            "the strategy is reliably worse than just holding the index."))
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


def signal_observations(quote_fn: QuoteFn | None = None, now: datetime | None = None) -> list[dict]:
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
    spy = _spy_series()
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


def gate(*, n_trades: int, days: float, conf: dict, mean_excess_net: float | None,
         n_spy: int, account_vs_spy: float | None, max_dd: float | None,
         wf: dict | None, cfg: dict | None = None, pace_per_week: float | None = None,
         scope: str = "auto") -> dict:
    """The readiness verdict. Pure — every input is a plain number/dict.

    * ``ready``   — every check passes (no unknowns).
    * ``failing`` — hard evidence against: drawdown over the limit, a
      significantly negative edge, or a full sample that still lags SPY.
    * ``not_yet`` — everything else (most often: not enough data).
    """
    cfg = {**_cfg(), **(cfg or {})}
    min_trades, min_days = int(cfg["min_trades"]), float(cfg["min_days"])
    dd_lim = float(cfg["max_drawdown_pct"])
    who = "auto-trader" if scope == "auto" else "paper account"
    checks: list[dict] = []
    hints: list[str] = []

    # 1. enough trades
    ok_trades = n_trades >= min_trades
    checks.append(_check("trades", f"At least {min_trades} closed trades", ok_trades,
                         f"{n_trades} of {min_trades} closed by the {who}.", "readiness_gate"))
    if not ok_trades:
        left = min_trades - n_trades
        eta = ""
        if pace_per_week and pace_per_week > 0:
            wk = left / pace_per_week
            eta = f" — about {wk:.0f} more week{'s' if round(wk) != 1 else ''} at the current pace" if wk >= 1 else " — under a week at the current pace"
        hints.append(f"Close {left} more {who} trade{'s' if left != 1 else ''}{eta}.")

    # 2. enough calendar time (one hot week proves nothing)
    ok_days = days >= min_days
    checks.append(_check("days", f"At least {min_days:g} days of history", ok_days,
                         f"{days:.0f} of {min_days:g} days.", "readiness_gate"))
    if not ok_days:
        left = math.ceil(min_days - days)
        hints.append(f"Keep the paper account running {left} more day{'s' if left != 1 else ''} "
                     f"so the result spans more than one market mood.")
    sample_complete = ok_trades and ok_days

    # 3. beats SPY after costs
    if mean_excess_net is None or n_spy < MIN_SPY_N:
        ok_spy = None
        det = (f"Needs {MIN_SPY_N}+ closed trades with a SPY comparison (have {n_spy})."
               if n_spy < MIN_SPY_N else "No SPY comparison available yet.")
    else:
        ok_spy = mean_excess_net > 0
        det = (f"Average trade {_fmt_pct(mean_excess_net, 2)} vs SPY over the same days, after an extra "
               f"{STRESS_COST_PCT:.2f}% cost on top of paper slippage.")
        if account_vs_spy is not None:
            det += f" Whole account: {_fmt_pct(account_vs_spy, 2)} vs SPY."
        if not ok_spy:
            hints.append("The average trade needs to beat SPY after costs. Right now holding SPY did better — "
                         "review the auto-trader rules (ratings, min score, exits) on the Paper page.")
    checks.append(_check("beats_spy", "Beats SPY after costs", ok_spy, det, "benchmark"))

    # 4. statistically significant (CI lower bound above zero)
    if conf.get("n", 0) < MIN_STAT_N or conf.get("ci_low") is None:
        ok_sig = None
        det = f"Needs {MIN_STAT_N}+ trades to test (have {conf.get('n', 0)})."
    else:
        ok_sig = conf["ci_low"] > 0
        rng_txt = f"90% range {_fmt_pct(conf['ci_low'], 2)} to {_fmt_pct(conf['ci_high'], 2)} per trade"
        det = rng_txt + (" — entirely above zero." if ok_sig else " — crosses zero, not significant yet."
                         if conf["ci_high"] >= 0 else " — entirely below zero.")
        if not ok_sig and conf.get("n_needed") and conf["n_needed"] > conf["n"]:
            hints.append(f"If the current average edge held, about {conf['n_needed']} trades would be needed "
                         f"for the 90% range to clear zero (have {conf['n']}).")
        elif not ok_sig:
            hints.append("The confidence range needs to sit above zero; at today's average edge more trades "
                         "won't get it there — the edge itself has to improve.")
    checks.append(_check("significant", "Edge unlikely to be luck (90% range above 0)", ok_sig, det,
                         "confidence_interval"))

    # 5. drawdown within limit
    if max_dd is None:
        ok_dd = None
        det = "No equity history yet."
    else:
        ok_dd = max_dd <= dd_lim
        det = f"Worst peak-to-trough fall {max_dd:.1f}% (limit {dd_lim:g}%)."
        if not ok_dd:
            hints.append(f"Max drawdown {max_dd:.1f}% is over your {dd_lim:g}% limit — smaller positions or "
                         f"tighter stops, then a fresh paper run (Paper → Reset).")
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


def _summary(status: str, *, scope: str, n: int, days: float, cfg: dict, conf: dict,
             mean_net: float | None, max_dd: float | None, hard_fail: list[str],
             demo: bool) -> str:
    who = "The auto-trader" if scope == "auto" else "The paper account"
    lead = {"ready": "Ready (on paper).", "not_yet": "Not yet.", "failing": "Failing."}[status]
    parts = [lead]
    trade_word = f"{n} closed trade{'s' if n != 1 else ''}"
    parts.append(f"{who} has {trade_word} over {days:.0f} day{'s' if round(days) != 1 else ''} "
                 f"(the bar is {int(cfg['min_trades'])} trades and {float(cfg['min_days']):g} days).")
    if conf.get("mean") is not None:
        parts.append(f"Its average trade did {_fmt_pct(conf['mean'], 2)} versus SPY over the same holding "
                     f"period ({_fmt_pct(mean_net, 2)} after extra costs).")
        if conf.get("key") == "too_few":
            parts.append("With this few trades that could easily be luck.")
        elif conf.get("key") == "inconclusive":
            parts.append("The 90% confidence range still crosses zero, so it could easily be luck.")
        elif conf.get("key") == "positive":
            parts.append("The 90% confidence range is above zero, so the edge is unlikely to be pure luck.")
        elif conf.get("key") == "negative":
            parts.append("The 90% confidence range is below zero: it is reliably doing worse than the index.")
    else:
        parts.append("There are no closed trades with a SPY comparison yet, so there is nothing to judge.")
    if status == "failing":
        why = {"drawdown": f"the account fell {max_dd:.1f}% from a peak, past the {float(cfg['max_drawdown_pct']):g}% limit",
               "negative_edge": "trades lag SPY by more than luck explains",
               "lags_spy": "after a full sample it still doesn't beat SPY after costs"}
        parts.append("It is failing because " + " and ".join(why[h] for h in hard_fail if h in why) + ". "
                     "On this evidence an index fund is the better default.")
    elif status == "not_yet":
        parts.append("Keep paper trading — nothing here supports using real money yet.")
    else:
        parts.append("That is real evidence, but paper fills are kinder than real ones: if you go live, "
                     "start small and keep the paper account running alongside.")
    if demo:
        parts.append("(Demo data.)")
    return " ".join(parts)


# --------------------------------------------------------------------- report --
def report(quote_fn: QuoteFn | None = None) -> dict:
    """Build the full report card (the GET /api/report/card contract)."""
    from . import paper
    demo = _demo_mode()
    cfg = _cfg()
    now = _now()
    paper.init_tables()
    try:
        st = paper.state(quote_fn)
    except Exception:
        st = {"account": {}}
    acct = st.get("account") or {}
    trades = paper._trade_rows()
    closed = attach_spy(round_trips(trades), _spy_series())

    auto = [t for t in closed if t["source"] == "auto"]
    manual = [t for t in closed if t["source"] != "auto"]
    scope = "auto" if auto else "all"
    tested = auto if auto else closed

    started = _parse(acct.get("started_at"))
    first_trade = _parse(trades[0]["ts"]) if trades else None
    t0 = min([d for d in (started, first_trade) if d] or [now])
    days = max(0.0, (now - t0).total_seconds() / 86400)
    pace = (len(tested) / days * 7) if days >= 1 and tested else None

    excess = [t["excess_pct"] for t in tested if t.get("excess_pct") is not None]
    conf = confidence(excess)
    mean_net = _r(conf["mean"] - STRESS_COST_PCT, 3) if conf["mean"] is not None else None
    conf["stress_cost_pct"] = STRESS_COST_PCT
    conf["mean_net"] = mean_net
    eq_points = 0
    try:
        with db.get_conn() as conn:
            eq_points = conn.execute("SELECT COUNT(*) FROM paper_equity").fetchone()[0]
    except Exception:
        pass
    max_dd = _num(acct.get("max_drawdown_pct")) if eq_points >= 2 else None

    wf = walk_forward_section(quote_fn, demo)
    try:
        sig_obs = _demo_signal_observations() if demo else signal_observations(quote_fn, now)
    except Exception:
        sig_obs = []
    sig = signal_performance(sig_obs, demo=demo)

    g = gate(n_trades=len(tested), days=days, conf=conf, mean_excess_net=mean_net,
             n_spy=len(excess), account_vs_spy=_num(acct.get("vs_spy_pct")), max_dd=max_dd,
             wf=wf, cfg=cfg, pace_per_week=pace, scope=scope)
    status = g["status"]
    summary = _summary(status, scope=scope, n=len(tested), days=days, cfg=cfg, conf=conf,
                       mean_net=mean_net, max_dd=max_dd, hard_fail=g["hard_fail"], demo=demo)
    if scope == "all" and closed:
        g["hints"].insert(0, "These are manual trades — switch on the auto-trader (Paper page) so the "
                             "signals themselves get tested without your own picks mixed in.")
    if not closed:
        g["hints"].insert(0, "Switch on the auto-trader on the Paper page and let it trade the signals "
                             "for a few weeks — that's the evidence this card needs.")

    min_trades, min_days = int(cfg["min_trades"]), float(cfg["min_days"])
    recent = sorted(tested, key=lambda t: t["closed_at"], reverse=True)[:12]
    return {
        "generated_at": now.isoformat(), "demo": demo, "scope": scope,
        "verdict": {"status": status, "label": VERDICT_LABEL[status],
                    "passed": g["passed"], "pending": g["pending"], "total": g["total"]},
        "summary": summary, "checks": g["checks"], "hints": g["hints"],
        "progress": {
            "trades": {"have": len(tested), "need": min_trades,
                       "pct": round(min(100.0, len(tested) / min_trades * 100), 1) if min_trades else 100.0},
            "days": {"have": round(days, 1), "need": min_days,
                     "pct": round(min(100.0, days / min_days * 100), 1) if min_days else 100.0},
            "pace_per_week": _r(pace, 1),
        },
        "paper": {
            "account": {k: acct.get(k) for k in ("equity", "starting_cash", "pnl", "pnl_pct", "spy_pct",
                                                 "vs_spy_pct", "max_drawdown_pct", "started_at",
                                                 "slippage_bps")},
            "by_source": {"auto": trade_stats(auto), "manual": trade_stats(manual),
                          "all": trade_stats(closed)},
            "recent": recent,
        },
        "stats": conf,
        "signals": sig,
        "walk_forward": wf,
        "config": {"min_trades": min_trades, "min_days": min_days,
                   "max_drawdown_pct": float(cfg["max_drawdown_pct"])},
        "disclaimer": DISCLAIMER,
    }


# ---------------------------------------------------------------------- cache --
def _key() -> str:
    return ("demo:" if _demo_mode() else "live:") + CACHE_NAME


def _app_quote_fn() -> QuoteFn | None:
    from . import paper
    try:
        qf = paper.quote_fn_for_app()
    except Exception:
        return None
    if _demo_mode():
        try:
            from ..seed import demo_paper
            demo_paper.seed_if_empty(qf)
        except Exception:
            pass
    else:
        try:   # price the whole signal history in one parallel batch first
            from stockfinder import server
            server._prefetch_quotes()
        except Exception:
            pass
    return qf


def _build() -> dict:
    return report(_app_quote_fn())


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
