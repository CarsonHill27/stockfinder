"""Options lab: what an option chain says about expected moves, volatility and positioning.

Pure standard-library maths on top of Yahoo's chain (sources/yahoo_plus.py) or
the synthetic demo chain (seed/demo_flow.py).

Modelling choices worth knowing:

* **Black-Scholes with a forward.** For each expiry the forward price is read
  off the chain itself through put-call parity, so dividends and borrow cost are
  handled without having to guess a yield. US stock options are American style;
  the early-exercise premium is ignored, which matters mainly for deep
  in-the-money puts and calls just before a dividend.
* **One IV per strike**, taken from the out-of-the-money side, where the price
  is all time value. Both sides' greeks use it, so they agree with each other.
* **Dealer gamma is a guess about who holds what.** It's returned with that
  assumption attached.

Nothing here places orders. The payoff tool is arithmetic on typed or quoted prices.
"""
from __future__ import annotations

import math
import threading
import time
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any, Iterable

from .. import db
from . import bars as bars_engine
from . import market_calendar as mc
from . import ta

MULT = 100                   # shares per contract
DEFAULT_RATE = 0.04
MIN_IV_DAYS = 20             # snapshots needed before an IV rank is shown at all
FULL_IV_DAYS = 252
_ET = mc._ET or timezone(timedelta(hours=-5))      # no tz database: standard time is close enough


class LabError(ValueError):
    """Bad input. The message is shown to the user as-is."""


# ------------------------------------------------------------ Black-Scholes ---
def ncdf(x: float) -> float:
    return 0.5 * math.erfc(-x / math.sqrt(2))


def npdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)


def _d1(s: float, k: float, t: float, r: float, q: float, v: float) -> float:
    return (math.log(s / k) + (r - q + 0.5 * v * v) * t) / (v * math.sqrt(t))


def bs_price(kind: str, s: float, k: float, t: float, r: float, v: float, q: float = 0.0) -> float:
    """European option value per share. `v` is annual volatility as a fraction."""
    sign = 1 if kind == "call" else -1
    if t <= 0:
        return max(0.0, sign * (s - k))
    if s <= 0:
        return max(0.0, -sign * k * math.exp(-r * t))
    if v <= 0:
        return max(0.0, sign * (s * math.exp(-q * t) - k * math.exp(-r * t)))
    d1 = _d1(s, k, t, r, q, v)
    d2 = d1 - v * math.sqrt(t)
    return sign * (s * math.exp(-q * t) * ncdf(sign * d1) - k * math.exp(-r * t) * ncdf(sign * d2))


def bs_greeks(kind: str, s: float, k: float, t: float, r: float, v: float, q: float = 0.0) -> dict[str, float]:
    """Delta and gamma per $1, theta per calendar day, vega per IV point, rho per rate point."""
    if t <= 0 or v <= 0 or s <= 0:
        itm = (s > k) if kind == "call" else (s < k)
        return {"delta": (1.0 if kind == "call" else -1.0) if itm else 0.0,
                "gamma": 0.0, "theta": 0.0, "vega": 0.0, "rho": 0.0}
    sign = 1 if kind == "call" else -1
    sq = math.sqrt(t)
    d1 = _d1(s, k, t, r, q, v)
    d2 = d1 - v * sq
    eq, er = math.exp(-q * t), math.exp(-r * t)
    theta = (-s * eq * npdf(d1) * v / (2 * sq)
             - sign * r * k * er * ncdf(sign * d2) + sign * q * s * eq * ncdf(sign * d1))
    return {"delta": sign * eq * ncdf(sign * d1), "gamma": eq * npdf(d1) / (s * v * sq),
            "theta": theta / 365, "vega": s * eq * npdf(d1) * sq / 100,
            "rho": sign * k * t * er * ncdf(sign * d2) / 100}


def implied_vol(kind: str, price: float, s: float, k: float, t: float, r: float, q: float = 0.0) -> float | None:
    """The volatility that reproduces `price`, or None when no volatility can."""
    if t <= 0 or price <= 0 or s <= 0 or k <= 0:
        return None
    lo, hi = 0.005, 6.0
    if price <= bs_price(kind, s, k, t, r, lo, q) + 1e-9 or price >= bs_price(kind, s, k, t, r, hi, q):
        return None
    for _ in range(50):
        mid = (lo + hi) / 2
        if bs_price(kind, s, k, t, r, mid, q) < price:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


# ------------------------------------------------------------------ parsing ---
def _f(v: Any) -> float | None:
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def _iso(ts: Any) -> str | None:
    try:
        return datetime.fromtimestamp(int(ts), timezone.utc).date().isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def parse_chain(payload: Any) -> dict[str, Any] | None:
    """One Yahoo v7 option-chain response → {spot, expirations, expiry, calls, puts}."""
    try:
        res = payload["optionChain"]["result"][0]
    except (KeyError, IndexError, TypeError):
        return None
    spot = _f((res.get("quote") or {}).get("regularMarketPrice"))
    if not spot or spot <= 0:
        return None

    def contract(c: dict) -> dict | None:
        k = _f(c.get("strike"))
        if not k or k <= 0:
            return None
        bid, ask, last = _f(c.get("bid")) or 0.0, _f(c.get("ask")) or 0.0, _f(c.get("lastPrice")) or 0.0
        two = bid > 0 and ask >= bid
        iv = _f(c.get("impliedVolatility"))
        return {"k": k, "bid": bid, "ask": ask, "last": last, "two_sided": two,
                "mid": (bid + ask) / 2 if two else (last or None),
                "vol": int(_f(c.get("volume")) or 0), "oi": int(_f(c.get("openInterest")) or 0),
                # outside trading hours Yahoo reports junk like 0.00001
                "yiv": iv if iv and 0.03 < iv < 5 else None}
    chain = (res.get("options") or [{}])[0] or {}
    stamps = {_iso(e): int(e) for e in res.get("expirationDates") or [] if _iso(e)}
    return {"spot": spot, "expirations": sorted(stamps), "stamps": stamps,
            "expiry": _iso(chain.get("expirationDate")),
            "calls": [x for x in map(contract, chain.get("calls") or []) if x],
            "puts": [x for x in map(contract, chain.get("puts") or []) if x]}


def years_to(expiry: str, now: datetime | None = None) -> float:
    """Years from now to the 4 PM ET close on the expiry date (negative once expired)."""
    now = now or datetime.now(timezone.utc)
    end = datetime.combine(date.fromisoformat(expiry), dtime(16, 0), _ET)
    return (end - now).total_seconds() / (365 * 86400)


# ------------------------------------------------------------- chain → stats ---
def forward_from_parity(calls: dict[float, dict], puts: dict[float, dict], spot: float,
                        t: float, r: float) -> tuple[float, bool]:
    """(forward, came_from_chain). C − P = e^(−rT)(F − K) at the strikes nearest the money."""
    plain = spot * math.exp(r * t)
    both = sorted((k for k in calls if k in puts and calls[k]["two_sided"] and puts[k]["two_sided"]),
                  key=lambda k: abs(k - spot))[:3]
    got = sorted(k + math.exp(r * t) * (calls[k]["mid"] - puts[k]["mid"]) for k in both)
    if len(got) < 2:
        return plain, False
    f = got[len(got) // 2]
    return (f, True) if abs(f / spot - 1) < 0.08 else (plain, False)


def _interp(pts: list[tuple[float, float]], x: float) -> float | None:
    """Linear interpolation inside the range of pts, None outside it."""
    p = sorted(pts)
    for (x0, y0), (x1, y1) in zip(p, p[1:]):
        if x0 <= x <= x1:
            return y0 if x1 == x0 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return None


def max_pain(rows: list[dict]) -> float | None:
    """The settlement price at which all open options together would pay out the least."""
    oi = [(r["k"], (r["c"] or {}).get("oi") or 0, (r["p"] or {}).get("oi") or 0) for r in rows]
    if sum(c + p for _, c, p in oi) == 0:
        return None
    return min((r["k"] for r in rows),
               key=lambda s: sum(c * max(0.0, s - k) + p * max(0.0, k - s) for k, c, p in oi))


def expiry_stats(chain: dict, now: datetime | None = None, rate: float = DEFAULT_RATE) -> dict | None:
    """Everything about one expiry: strike rows with IV and greeks, plus the summary numbers."""
    if not chain or not chain.get("expiry"):
        return None
    spot, t = chain["spot"], years_to(chain["expiry"], now)
    if t <= 0:
        return None
    t = max(t, 1 / (365 * 24))
    calls = {c["k"]: c for c in chain["calls"]}
    puts = {p["k"]: p for p in chain["puts"]}
    strikes = sorted(set(calls) | set(puts))
    if not strikes:
        return None
    fwd, from_chain = forward_from_parity(calls, puts, spot, t, rate)
    q = rate - math.log(fwd / spot) / t

    def leg_iv(kind: str, c: dict | None) -> float | None:
        if not c:
            return None
        if c["two_sided"]:
            v = implied_vol(kind, c["mid"], spot, c["k"], t, rate, q)
            if v:
                return v
        return c["yiv"]
    rows = []
    for k in strikes:
        c, p = calls.get(k), puts.get(k)
        civ, piv = leg_iv("call", c), leg_iv("put", p)
        iv = (civ or piv) if k >= fwd else (piv or civ)
        row: dict[str, Any] = {"k": k, "iv": round(iv * 100, 2) if iv else None}
        for name, kind, x in (("c", "call", c), ("p", "put", p)):
            if not x:
                row[name] = None
                continue
            g = bs_greeks(kind, spot, k, t, rate, iv, q) if iv else {}
            row[name] = {"bid": x["bid"], "ask": x["ask"], "last": x["last"],
                         "mid": round(x["mid"], 4) if x["mid"] else None, "stale": not x["two_sided"],
                         "vol": x["vol"], "oi": x["oi"],
                         **{n: round(g[n], 5 if n == "gamma" else 4) for n in ("delta", "gamma", "theta", "vega") if g}}
        rows.append(row)

    smile = [(r["k"], r["iv"]) for r in rows if r["iv"]]
    atm_iv = _interp(smile, fwd)
    if atm_iv is None and smile:
        near = min(smile, key=lambda x: abs(x[0] - fwd))
        atm_iv = near[1] if abs(near[0] / fwd - 1) < 0.05 else None

    def at_delta(side: str) -> float | None:
        pts = [(abs(r[side]["delta"]), r["iv"]) for r in rows
               if r["iv"] and r[side] and r[side].get("delta") is not None
               and (r["k"] >= fwd if side == "c" else r["k"] <= fwd)]
        return _interp(pts, 0.25)
    c25, p25 = at_delta("c"), at_delta("p")

    both = [r for r in rows if r["c"] and r["p"] and r["c"]["mid"] and r["p"]["mid"]]
    atm = min(both, key=lambda r: abs(r["k"] - fwd)) if both else None
    if atm and abs(atm["k"] / spot - 1) > 0.1:      # nothing listed near the money
        atm = None
    straddle = atm["c"]["mid"] + atm["p"]["mid"] if atm else None
    tot = {f"{side}_{m}": sum((r[s] or {}).get(m) or 0 for r in rows)
           for side, s in (("call", "c"), ("put", "p")) for m in ("oi", "vol")}
    above = [r for r in rows if r["k"] >= spot and r["c"] and r["c"]["oi"]]
    below = [r for r in rows if r["k"] <= spot and r["p"] and r["p"]["oi"]]
    n = len(calls) + len(puts)
    sd = atm_iv / 100 * math.sqrt(t) if atm_iv else None
    return {
        "expiry": chain["expiry"], "t": t, "days": round(t * 365, 1), "spot": spot,
        "forward": round(fwd, 4), "forward_from_chain": from_chain, "q": q, "rate": rate, "rows": rows,
        "atm_iv": round(atm_iv, 2) if atm_iv else None, "atm_strike": atm["k"] if atm else None,
        "straddle": round(straddle, 2) if straddle else None,
        "move_pct": round(straddle / spot * 100, 2) if straddle else None,
        "sd_pct": round(sd * 100, 2) if sd else None,
        "call25_iv": round(c25, 2) if c25 else None, "put25_iv": round(p25, 2) if p25 else None,
        "skew25": round(p25 - c25, 2) if c25 and p25 else None,
        **tot,
        "pc_oi": round(tot["put_oi"] / tot["call_oi"], 2) if tot["call_oi"] else None,
        "pc_vol": round(tot["put_vol"] / tot["call_vol"], 2) if tot["call_vol"] else None,
        "max_pain": max_pain(rows),
        "call_wall": max(above, key=lambda r: r["c"]["oi"])["k"] if above else None,
        "put_wall": max(below, key=lambda r: r["p"]["oi"])["k"] if below else None,
        "quoted_pct": round(100 * sum(x["two_sided"] for x in [*calls.values(), *puts.values()]) / n),
    }


def iv_at_days(exps: list[dict], days: float = 30) -> float | None:
    """ATM IV for a fixed horizon, interpolating total variance between the expiries around it."""
    pts = sorted((e["days"], e["atm_iv"]) for e in exps if e.get("atm_iv") and e["days"] >= 2)
    if not pts:
        return None
    tv = _interp([(d, (v / 100) ** 2 * d) for d, v in pts], days)
    if tv is not None and tv > 0:
        return round(math.sqrt(tv / days) * 100, 2)
    near = min(pts, key=lambda p: abs(p[0] - days))
    return near[1] if abs(near[0] - days) <= 15 else None


def forward_ivs(exps: list[dict]) -> list[float | None]:
    """IV for just the window between each expiry and the one before it. A spike
    marks the window that holds a known event, usually earnings."""
    out: list[float | None] = []
    prev: tuple[float, float] | None = None
    for e in sorted(exps, key=lambda e: e["t"]):
        if not e.get("atm_iv"):
            out.append(None)
            continue
        tv = (e["atm_iv"] / 100) ** 2 * e["t"]
        if prev is None:
            out.append(e["atm_iv"])
        else:
            dt, dv = e["t"] - prev[0], tv - prev[1]
            out.append(round(math.sqrt(dv / dt) * 100, 2) if dt > 0 and dv > 0 else None)
        prev = (e["t"], tv)
    return out


def dealer_gamma(exps: list[dict], spot: float) -> dict[str, Any] | None:
    """Net gamma in $ of stock per 1% move, ASSUMING dealers are long every call
    and short every put. Nobody outside the dealers knows if that's true."""
    legs = [(e, r["k"], side, r[side]["oi"], r["iv"] / 100)
            for e in exps for r in e["rows"] if r["iv"] for side in ("c", "p")
            if r[side] and r[side]["oi"]]
    if not legs:
        return None

    def net(s: float) -> float:
        tot = 0.0
        for e, k, side, oi, iv in legs:
            g = bs_greeks("call", s, k, e["t"], e["rate"], iv, e["q"])["gamma"]
            tot += (1 if side == "c" else -1) * g * oi * MULT * s * s * 0.01
        return tot
    grid = [spot * (0.8 + 0.02 * i) for i in range(21)]
    prof = [(round(s, 2), round(net(s))) for s in grid]
    flips = [s0 + (s1 - s0) * -g0 / (g1 - g0) for (s0, g0), (s1, g1) in zip(prof, prof[1:]) if g0 * g1 < 0]
    return {"net_per_1pct": round(net(spot)), "profile": prof,
            "flip": round(min(flips, key=lambda f: abs(f - spot)), 2) if flips else None,
            "assumption": "Assumes dealers bought every call and sold every put. Real dealer positions aren't public, "
                          "and open interest is from last night, so read this as a rough sketch."}


def realised(bars: list[dict]) -> dict[str, Any]:
    """Realised volatility now, and where 30-day realised vol has ranged over the past year."""
    cl = bars_engine.closes(bars)
    out: dict[str, Any] = {f"hv{n}": round(v, 2) if (v := ta.ann_vol(cl, n)) else None for n in (10, 30, 60)}
    roll = [v for i in range(31, len(cl) + 1) if (v := ta.ann_vol(cl[i - 31:i], 30))][-252:]
    if len(roll) >= 60:
        out.update(hv_low=round(min(roll), 1), hv_high=round(max(roll), 1),
                   hv_median=round(sorted(roll)[len(roll) // 2], 1), hv_n=len(roll))
    return out


def unusual_prints(exps: list[dict], limit: int = 12) -> list[dict]:
    """Contracts trading at least 3× their open interest today, biggest premium first."""
    out = []
    for e in exps:
        for r in e["rows"]:
            for side in ("c", "p"):
                x = r[side]
                if x and x["vol"] >= 500 and x["vol"] >= 3 * max(x["oi"], 1):
                    px = x["mid"] or x["last"] or 0
                    out.append({"side": "call" if side == "c" else "put", "strike": r["k"], "expiry": e["expiry"],
                                "volume": x["vol"], "open_interest": x["oi"],
                                "vol_oi": round(x["vol"] / max(x["oi"], 1), 1), "iv": r["iv"],
                                "delta": x.get("delta"), "premium": round(x["vol"] * px * MULT)})
    out.sort(key=lambda u: u["premium"], reverse=True)
    return out[:limit]


# -------------------------------------------------------------- IV history ---
_SCHEMA = """CREATE TABLE IF NOT EXISTS options_iv_daily (
    ticker TEXT NOT NULL, day TEXT NOT NULL, iv30 REAL NOT NULL, hv30 REAL, spot REAL,
    PRIMARY KEY (ticker, day))"""


def save_iv(ticker: str, day: str, iv30: float, hv30: float | None, spot: float | None) -> None:
    """One row per ticker per trading day; the last look of the day wins. Live data only."""
    with db._lock, db.get_conn() as conn:
        conn.execute(_SCHEMA)
        conn.execute("INSERT OR REPLACE INTO options_iv_daily VALUES (?,?,?,?,?)",
                     (ticker.upper(), day, iv30, hv30, spot))


def iv_history(ticker: str) -> list[dict]:
    with db._lock, db.get_conn() as conn:
        conn.execute(_SCHEMA)
        rows = conn.execute("SELECT day, iv30, hv30, spot FROM options_iv_daily WHERE ticker=? "
                            "ORDER BY day DESC LIMIT ?", (ticker.upper(), FULL_IV_DAYS)).fetchall()
    return [dict(r) for r in reversed(rows)]


def iv_rank(history: list[dict], current: float | None) -> dict[str, Any]:
    """Rank (position in the high-low range) and percentile (share of days that were lower)."""
    xs = [h["iv30"] for h in history if h.get("iv30")]
    out: dict[str, Any] = {"days": len(xs), "needed": MIN_IV_DAYS, "full": FULL_IV_DAYS, "rank": None, "percentile": None}
    if current and len(xs) >= MIN_IV_DAYS:
        lo, hi = min(xs + [current]), max(xs + [current])
        out.update(rank=round(100 * (current - lo) / (hi - lo), 1) if hi > lo else None,
                   percentile=round(100 * sum(x < current for x in xs) / len(xs), 1), low=lo, high=hi)
    return out


# ----------------------------------------------------------------- loading ---
def _demo() -> bool:
    return bars_engine._demo_mode()


def risk_free(demo: bool) -> float:
    """13-week T-bill yield (Yahoo ^IRX), or 4% when it isn't available."""
    if demo:
        return DEFAULT_RATE
    try:
        b = bars_engine.get("^IRX", "1y", demo=False)
        r = b[-1]["c"] / 100 if b else DEFAULT_RATE
        return r if 0 <= r <= 0.15 else DEFAULT_RATE
    except Exception:
        return DEFAULT_RATE


def pick_expiries(expirations: Iterable[str], today: date | None = None, extra: str | None = None) -> list[str]:
    """At most nine expiries that describe the whole curve: the next four, then
    the ones nearest 30, 60, 90 and 180 days, plus whichever the user picked."""
    today = today or date.today()
    ex = [e for e in sorted(set(expirations)) if date.fromisoformat(e) >= today]
    keep = set(ex[:4])
    for d in (30, 60, 90, 180):
        if ex:
            keep.add(min(ex, key=lambda e: abs((date.fromisoformat(e) - today).days - d)))
    # both sides of 30 days, so the fixed-horizon IV can be interpolated
    after = [e for e in ex if (date.fromisoformat(e) - today).days > 30]
    if after:
        keep.add(after[0])
    if extra in ex:
        keep.add(extra)
    return sorted(keep)


def load_chains(ticker: str, expiry: str | None = None, demo: bool | None = None,
                only: Iterable[int] | None = None) -> tuple[list[str], list[dict]]:
    """(all listed expiries, parsed chains for the ones worth loading)."""
    demo = _demo() if demo is None else demo
    if demo:
        from ..seed import demo_flow
        fetch = demo_flow.option_payload
    else:
        from ..sources import yahoo_plus
        fetch = yahoo_plus.option_chain
    base = parse_chain(fetch(ticker))
    if not base:
        return [], []
    today = datetime.now(_ET).date()
    picks = pick_expiries(base["expirations"], today, expiry)
    if only is not None:           # the nightly snapshot only needs the two expiries around 30 days
        near = sorted(base["expirations"], key=lambda e: abs((date.fromisoformat(e) - today).days - 30))
        lo = next((e for e in near if (date.fromisoformat(e) - today).days <= 30), None)
        hi = next((e for e in near if (date.fromisoformat(e) - today).days > 30), None)
        picks = [e for e in (lo, hi) if e]
    todo = [e for e in picks if e != base["expiry"]]
    chains = [base] if base["expiry"] in picks else []
    if todo:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=4) as pool:
            chains += [c for c in pool.map(lambda e: parse_chain(fetch(ticker, base["stamps"][e])), todo)
                       if c and c["expiry"] in picks]
    for c in chains:               # one spot for the whole picture
        c["spot"] = base["spot"]
    return base["expirations"], sorted(chains, key=lambda c: c["expiry"])


_memo: dict[str, tuple[float, dict]] = {}
_memo_lock = threading.Lock()


def clear() -> None:
    with _memo_lock:
        _memo.clear()


def analyse(ticker: str, expiry: str | None = None, demo: bool | None = None) -> dict[str, Any]:
    """The whole options lab for one ticker. {"available": False, "note"} when there's no chain."""
    tk = ticker.upper()
    demo = _demo() if demo is None else demo
    key = f"{'demo' if demo else 'live'}:{tk}:{expiry or ''}"
    with _memo_lock:
        hit = _memo.get(key)
    if hit and time.time() - hit[0] < 180:
        return hit[1]
    listed, chains = load_chains(tk, expiry, demo)
    rate = risk_free(demo)
    now = datetime.now(timezone.utc)
    exps = [e for e in (expiry_stats(c, now, rate) for c in chains) if e]
    if not exps:
        return {"ticker": tk, "available": False, "demo": demo,
                "note": f"No option chain for {tk}. Either it has no listed options or Yahoo didn't answer. "
                        "Try again in a minute."}
    spot = exps[0]["spot"]
    bars = bars_engine.get(tk, "2y", demo=demo)
    rv = realised(bars)
    iv30 = iv_at_days(exps)
    hist = [] if demo else iv_history(tk)
    if demo:
        from ..seed import demo_flow
        hist = demo_flow.iv_history(tk, iv30)
    elif iv30:
        day = _trading_day()
        if day and _well_quoted(exps):
            try:
                save_iv(tk, day, iv30, rv.get("hv30"), spot)
                hist = iv_history(tk)
            except Exception:
                pass
    fw = forward_ivs(exps)
    first_real = next((e for e in exps if e["days"] >= 2), exps[0])
    sel = next((e for e in exps if e["expiry"] == expiry), None) or first_real
    listed_live = [e for e in listed if years_to(e, now) > 0]
    earn = _earnings_day(tk, demo)
    keep = ("expiry", "days", "atm_iv", "atm_strike", "straddle", "move_pct", "sd_pct", "call25_iv", "put25_iv",
            "skew25", "call_oi", "put_oi", "call_vol", "put_vol", "pc_oi", "pc_vol", "max_pain", "call_wall",
            "put_wall", "quoted_pct")
    agg: dict[float, list[int]] = {}
    for e in exps:
        for r in e["rows"]:
            a = agg.setdefault(r["k"], [0, 0, 0, 0])
            for i, (s, m) in enumerate((("c", "oi"), ("p", "oi"), ("c", "vol"), ("p", "vol"))):
                a[i] += (r[s] or {}).get(m) or 0
    quoted = round(sum(e["quoted_pct"] for e in exps) / len(exps))
    out = {
        "ticker": tk, "available": True, "demo": demo, "spot": spot, "rate": round(rate * 100, 2),
        "as_of": now.isoformat(), "expirations": listed_live, "loaded": [e["expiry"] for e in exps],
        "expiries": [{**{k: e[k] for k in keep}, "fwd_iv": fw[i]} for i, e in enumerate(exps)],
        "selected": sel, "iv30": iv30, **rv,
        "iv_hv": round(iv30 / rv["hv30"], 2) if iv30 and rv.get("hv30") else None,
        "iv_rank": iv_rank(hist, iv30), "iv_history": [[h["day"], h["iv30"], h.get("hv30")] for h in hist],
        "by_strike": [[k, *v] for k, v in sorted(agg.items()) if any(v)],
        "gamma": dealer_gamma(exps, spot), "unusual": unusual_prints(exps),
        "earnings": earn, "closes": [[b["t"], b["c"]] for b in bars[-90:]],
        "warnings": ([] if quoted >= 50 else
                     [f"Only {quoted}% of these contracts have a live bid and ask, so many prices are last trades that "
                      "may be stale. Chains are most reliable while the market is open."]),
    }
    with _memo_lock:
        if len(_memo) > 60:
            _memo.clear()
        _memo[key] = (time.time(), out)
    return out


def _well_quoted(exps: list[dict]) -> bool:
    """Do most contracts around the 30-day mark have a live bid and ask?"""
    near = sorted(exps, key=lambda e: abs(e["days"] - 30))[:2]
    return bool(near) and all(e["quoted_pct"] >= 50 for e in near)


def _trading_day() -> str | None:
    """Today while the market is open, else None. Outside those hours bids and asks
    are gone and Yahoo's volatility figures collapse, so a late look would replace a
    good reading with a bad one."""
    et = datetime.now(_ET)
    return et.date().isoformat() if mc.session(et) == "open" else None


def _earnings_day(tk: str, demo: bool) -> dict | None:
    try:
        from stockfinder import server
        row = next((r for r in server._earnings_cal() if r.get("ticker") == tk), None)
        return {"date": row["date"], "when": row.get("when") or ""} if row else None
    except Exception:
        return None


def snapshot_iv(ticker: str) -> bool:
    """Light version of analyse() for the daily IV record: two expiries, live only."""
    day = _trading_day()
    if _demo() or not day:
        return False
    _, chains = load_chains(ticker, demo=False, only=(30,))
    rate = risk_free(False)
    exps = [e for e in (expiry_stats(c, None, rate) for c in chains) if e]
    iv = iv_at_days(exps)
    if not iv or not _well_quoted(exps):
        return False
    hv = realised(bars_engine.get(ticker, "1y", demo=False)).get("hv30")
    save_iv(ticker, day, iv, hv, chains[0]["spot"])
    return True


# ------------------------------------------------------------------ payoff ---
KINDS = ("call", "put", "stock")


def clean_legs(raw: Any) -> list[dict]:
    if not isinstance(raw, list) or not raw:
        raise LabError("Add at least one leg.")
    if len(raw) > 8:
        raise LabError("Up to 8 legs.")
    out = []
    for i, x in enumerate(raw, 1):
        if not isinstance(x, dict) or x.get("kind") not in KINDS:
            raise LabError(f"Leg {i}: pick call, put or stock.")
        side = _f(x.get("side"))
        qty, price, strike, iv = _f(x.get("qty")), _f(x.get("price")), _f(x.get("strike")), _f(x.get("iv"))
        if side not in (1, -1):
            raise LabError(f"Leg {i}: side must be buy or sell.")
        if not qty or qty <= 0 or qty > 1000 or qty != int(qty):
            raise LabError(f"Leg {i}: quantity must be a whole number from 1 to 1000.")
        if price is None or price < 0 or price > 1e6:
            raise LabError(f"Leg {i}: enter a price of 0 or more.")
        if x["kind"] != "stock" and (not strike or strike <= 0 or strike > 1e6):
            raise LabError(f"Leg {i}: enter a strike above 0.")
        out.append({"kind": x["kind"], "side": int(side), "qty": int(qty), "price": price,
                    "strike": strike if x["kind"] != "stock" else None,
                    "iv": iv / 100 if iv and 1 <= iv <= 600 else None})
    return out


def _intrinsic(leg: dict, s: float) -> float:
    if leg["kind"] == "stock":
        return s
    return max(0.0, s - leg["strike"]) if leg["kind"] == "call" else max(0.0, leg["strike"] - s)


def pnl_at_expiry(legs: list[dict], s: float) -> float:
    return sum(x["side"] * x["qty"] * MULT * (_intrinsic(x, s) - x["price"]) for x in legs)


def expiry_shape(legs: list[dict]) -> dict[str, Any]:
    """Exact breakevens and extremes. The payoff is straight between strikes, so
    the corners plus the slope beyond the last strike describe all of it."""
    ks = sorted({0.0, *(x["strike"] for x in legs if x["strike"])})
    v = [pnl_at_expiry(legs, k) for k in ks]
    slope = sum(x["side"] * x["qty"] * MULT for x in legs if x["kind"] != "put")
    eps = 1e-7
    be: list[float] = []
    for (a, va), (b, vb) in zip(zip(ks, v), zip(ks[1:], v[1:])):
        if va * vb < -eps:
            be.append(a + (b - a) * -va / (vb - va))
    be += [k for k, x in zip(ks, v) if abs(x) <= eps and k > 0]
    if slope and v[-1] * slope < -eps:
        be.append(ks[-1] - v[-1] / slope)
    return {"breakevens": sorted({round(b, 4) for b in be}),
            "max_gain": None if slope > 0 else round(max(v), 2), "max_loss": None if slope < 0 else round(min(v), 2),
            "gain_unlimited": slope > 0, "loss_unlimited": slope < 0}


def prob_below(x: float, s: float, t: float, v: float, mu: float) -> float:
    """P(price at expiry < x) if log returns are normal with drift `mu`."""
    if x <= 0:
        return 0.0
    if t <= 0 or v <= 0:
        return 1.0 if s < x else 0.0
    return ncdf((math.log(x / s) - (mu - 0.5 * v * v) * t) / (v * math.sqrt(t)))


def prob_profit(legs: list[dict], breakevens: list[float], s: float, t: float, v: float, mu: float) -> float:
    cuts = [0.0, *breakevens, math.inf]
    total = 0.0
    for a, b in zip(cuts, cuts[1:]):
        mid = (a + b) / 2 if b < math.inf else max(a * 2, s * 4, 1.0)
        if pnl_at_expiry(legs, mid) > 1e-7:
            hi = 1.0 if b == math.inf else prob_below(b, s, t, v, mu)
            total += hi - prob_below(a, s, t, v, mu)
    return min(1.0, max(0.0, total))


def describe(legs: list[dict]) -> str:
    """Name the common shapes; anything else is a custom combination."""
    st = [x for x in legs if x["kind"] == "stock"]
    c = sorted((x for x in legs if x["kind"] == "call"), key=lambda x: x["strike"])
    p = sorted((x for x in legs if x["kind"] == "put"), key=lambda x: x["strike"])
    q = {x["qty"] for x in legs}
    if len(q) == 1:
        sig = (len(st), len(c), len(p))
        s = lambda xs: tuple(x["side"] for x in xs)  # noqa: E731
        if sig == (0, 1, 0):
            return "Long call" if c[0]["side"] > 0 else "Uncovered short call"
        if sig == (0, 0, 1):
            return "Long put" if p[0]["side"] > 0 else "Cash-secured short put"
        if sig == (1, 1, 0) and st[0]["side"] > 0 and c[0]["side"] < 0:
            return "Covered call"
        if sig == (1, 0, 1) and st[0]["side"] > 0 and p[0]["side"] > 0:
            return "Protective put"
        if sig == (0, 2, 0) and sum(s(c)) == 0:
            return "Bull call spread" if c[0]["side"] > 0 else "Bear call spread"
        if sig == (0, 0, 2) and sum(s(p)) == 0:
            return "Bear put spread" if p[1]["side"] > 0 else "Bull put spread"
        if sig == (0, 1, 1) and c[0]["side"] == p[0]["side"]:
            shape = "straddle" if c[0]["strike"] == p[0]["strike"] else "strangle"
            return ("Long " if c[0]["side"] > 0 else "Short ") + shape
        if sig == (0, 2, 2) and s(p) == (1, -1) and s(c) == (-1, 1) and p[1]["strike"] <= c[0]["strike"]:
            return "Iron butterfly" if p[1]["strike"] == c[0]["strike"] else "Iron condor"
        if sig == (0, 2, 2) and s(p) == (-1, 1) and s(c) == (1, -1) and p[1]["strike"] <= c[0]["strike"]:
            return "Reverse iron condor"
    return "Custom combination"


def assignment_notes(legs: list[dict], spot: float) -> list[str]:
    opts = [x for x in legs if x["kind"] != "stock"]
    short = [x for x in opts if x["side"] < 0]
    sc, sp = [x for x in short if x["kind"] == "call"], [x for x in short if x["kind"] == "put"]
    covered = sum(x["side"] * x["qty"] for x in legs if x["kind"] in ("stock", "call"))
    out = []
    if covered < 0:
        out.append("More calls sold than shares or calls owned. If the stock jumps, the loss has no upper limit.")
    if sc:
        out.append("Short calls can be exercised against you before expiry. It's most likely when they're in the money "
                   "just before the stock goes ex-dividend; you'd deliver 100 shares per contract at the strike.")
    if sp:
        need = sum(x["strike"] * x["qty"] * MULT for x in sp)
        out.append(f"Short puts can make you buy 100 shares per contract at the strike: up to ${need:,.0f} of stock "
                   "here before any hedge. It's most likely when they're deep in the money.")
    if short and any(x["side"] > 0 for x in opts):
        out.append("If the stock closes near a short strike on expiry day, one leg can be assigned while the other "
                   "expires, leaving you with shares over the weekend (pin risk). Many people close spreads before then.")
    if any(x["side"] > 0 for x in opts):
        out.append("Options you own that finish at least $0.01 in the money are normally exercised automatically at "
                   "expiry, which takes the full cash (or shares) for 100 shares each. Sell before the close to avoid that.")
    itm = [x for x in short if _intrinsic(x, spot) > 0]
    if itm:
        out.append(f"{len(itm)} short leg{'s are' if len(itm) > 1 else ' is'} already in the money, so early "
                   "assignment is possible now.")
    return out


def payoff(spot: Any, legs: Any, days: Any, iv: Any = None, hv: Any = None, rate: Any = None, q: Any = None,
           forward_days: Any = 0, iv_shift: Any = 0) -> dict[str, Any]:
    """Payoff at expiry and the modelled curve on an earlier date, with the usual summary numbers."""
    s = _f(spot)
    if not s or s <= 0 or s > 1e6:
        raise LabError("Enter a stock price above 0.")
    d = _f(days)
    if d is None or d <= 0 or d > 1500:
        raise LabError("Days to expiry must be between 0 and 1500.")
    L = clean_legs(legs)
    r = _f(rate)
    r = r / 100 if r is not None and 0 <= r <= 20 else DEFAULT_RATE
    div = _f(q)
    div = div if div is not None and abs(div) < 3 else 0.0      # annualised, so short expiries can look large
    t = d / 365
    fd = min(max(_f(forward_days) or 0.0, 0.0), d)
    shift = max(-95.0, min(200.0, _f(iv_shift) or 0.0)) / 100
    atm = _f(iv)
    atm = atm / 100 if atm and 1 <= atm <= 600 else None
    for x in L:
        if x["kind"] != "stock":
            x["iv"] = x["iv"] or implied_vol(x["kind"], x["price"], s, x["strike"], t, r, div) or atm
    ivs = sorted(x["iv"] for x in L if x["kind"] != "stock" and x["iv"])
    vol = atm or (ivs[len(ivs) // 2] if ivs else None)
    if any(x["kind"] != "stock" and not x["iv"] for x in L):
        raise LabError("A leg's price doesn't correspond to any volatility (it may be below intrinsic value). "
                       "Check the price, or fill in the volatility box.")

    def value(px: float, left: float, sh: float = 0.0) -> float:
        tot = 0.0
        for x in L:
            v = px if x["kind"] == "stock" else bs_price(x["kind"], px, x["strike"], left, r,
                                                         max(0.01, x["iv"] * (1 + sh)), div)
            tot += x["side"] * x["qty"] * MULT * (v - x["price"])
        return tot
    shape = expiry_shape(L)
    ks = [x["strike"] for x in L if x["strike"]]
    sd = (vol or 0.3) * math.sqrt(t)
    lo = max(0.01, min([s * math.exp(-2.6 * sd), *(k * 0.94 for k in ks), *(b * 0.97 for b in shape["breakevens"] if b > s * 0.3)]))
    hi = max([s * math.exp(2.6 * sd), *(k * 1.06 for k in ks), *(b * 1.03 for b in shape["breakevens"] if b < s * 3)])
    xs = sorted({*(lo + (hi - lo) * i / 100 for i in range(101)), *(k for k in ks if lo < k < hi), s})
    left = t - fd / 365
    cost = sum(x["side"] * x["qty"] * MULT * x["price"] for x in L)
    g = {"delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0}
    for x in L:
        w = x["side"] * x["qty"] * MULT
        if x["kind"] == "stock":
            g["delta"] += w
        else:
            y = bs_greeks(x["kind"], s, x["strike"], t, r, x["iv"], div)
            for n in g:
                g[n] += w * y[n]
    hvv = _f(hv)
    hvv = hvv / 100 if hvv and 1 <= hvv <= 600 else None
    mu = r - div
    pop = prob_profit(L, shape["breakevens"], s, t, vol, mu) if vol else None
    return {"name": describe(L), "cost": round(cost, 2), **shape,
            "curve": [[round(x, 4), round(pnl_at_expiry(L, x), 2), round(value(x, left, shift), 2)] for x in xs],
            "value_now": round(value(s, left, shift), 2),
            "greeks": {k: round(v, 3) for k, v in g.items()},
            "pop": round(pop * 100, 1) if pop is not None else None, "pop_iv": round(vol * 100, 1) if vol else None,
            "pop_hv": round(prob_profit(L, shape["breakevens"], s, t, hvv, mu) * 100, 1) if hvv else None,
            "sd_low": round(s * math.exp(-sd), 2), "sd_high": round(s * math.exp(sd), 2),
            "notes": assignment_notes(L, s), "days": d, "forward_days": fd}
