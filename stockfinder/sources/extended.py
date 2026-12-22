"""Extended-hours price moves: pre-market, after-hours and the overnight session.

Since Dec 2026 US stocks trade 23 hours a day, 5 days a week, so a stock can
move a long way while the regular market is shut. This module pulls 5-minute
bars *including* extended hours from Yahoo's public chart endpoint and turns
them into one "mover" row per ticker:

  * outside regular hours: last extended print vs the last regular close
    (yesterday's close in pre-market / overnight, today's close after-hours)
  * during regular hours: change vs the prior close, the gap at the open, and
    the move since the open

`analyse()` is a pure function (bars + clock in, dict out) so every session
edge case is unit-testable offline. Overnight prints are thin (well under 1% of
daily volume) and Yahoo does not always carry them — when there are no
extended bars we still answer, relative to the last regular close, and say so.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from ..engine import market_calendar as mc
from .http import TTLCache, get_json, yahoo_symbol

try:  # Windows Pythons need the `tzdata` package for this (it's in requirements)
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover
    ET = None

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
_cache = TTLCache(180)          # ~3 min: 5-minute bars don't change faster than that
SPARK_POINTS = 60
EXT_SESSIONS = ("pre", "post", "overnight")

Bar = tuple  # (epoch_sec, open, high, low, close, volume)


# ------------------------------------------------------------- time zones ---
def _fallback_offset(utc: datetime) -> int:
    """US DST: 2nd Sunday of March 07:00 UTC → 1st Sunday of November 06:00 UTC."""
    y = utc.year
    mar = datetime(y, 3, 8, 7, tzinfo=timezone.utc)
    mar += timedelta(days=(6 - mar.weekday()) % 7)
    nov = datetime(y, 11, 1, 6, tzinfo=timezone.utc)
    nov += timedelta(days=(6 - nov.weekday()) % 7)
    return -4 if mar <= utc < nov else -5


def to_et(epoch: float) -> datetime:
    """Epoch seconds → timezone-aware ET datetime."""
    if ET is not None:
        return datetime.fromtimestamp(epoch, ET)
    utc = datetime.fromtimestamp(epoch, timezone.utc)
    return utc.astimezone(timezone(timedelta(hours=_fallback_offset(utc))))


def et_epoch(dt: datetime) -> int:
    """ET wall-clock datetime (naive = ET, or aware) → epoch seconds."""
    if dt.tzinfo is not None:
        return int(dt.timestamp())
    if ET is not None:
        return int(dt.replace(tzinfo=ET).timestamp())
    guess = dt.replace(tzinfo=timezone(timedelta(hours=-5)))
    off = _fallback_offset(guess.astimezone(timezone.utc))
    return int(dt.replace(tzinfo=timezone(timedelta(hours=off))).timestamp())


def _naive(dt: datetime) -> datetime:
    """Aware → ET wall clock without tzinfo; naive is assumed to be ET already."""
    if dt.tzinfo is None:
        return dt
    if ET is not None:
        return dt.astimezone(ET).replace(tzinfo=None)
    return to_et(dt.timestamp()).replace(tzinfo=None)


# ------------------------------------------------------------------ fetch ---
def fetch_bars(ticker: str) -> dict[str, Any] | None:
    """5 days of 5-minute bars incl. pre/post/overnight → {"bars": [...], "meta": {...}}.

    bars: [(epoch_sec, open, high, low, close, volume)] with None closes dropped.
    Cached ~3 minutes. Returns None on any failure (never raises)."""
    key = ticker.upper()
    hit = _cache.get(key)
    if hit is not None:
        return hit
    data = get_json(CHART_URL.format(sym=yahoo_symbol(key)),
                    params={"range": "5d", "interval": "5m", "includePrePost": "true"})
    out = parse_chart(data)
    if out is not None:
        _cache.put(key, out)
    return out


def parse_chart(data: Any) -> dict[str, Any] | None:
    """Yahoo v8 chart JSON → {"bars", "meta"} (separate so it's testable)."""
    try:
        res = ((data or {}).get("chart") or {}).get("result") or []
        if not res:
            return None
        res = res[0]
        meta = res.get("meta") or {}
        ts = res.get("timestamp") or []
        q = ((res.get("indicators") or {}).get("quote") or [{}])[0]
        cols = [q.get(k) or [] for k in ("open", "high", "low", "close", "volume")]
        bars = []
        for i, t in enumerate(ts):
            vals = [c[i] if i < len(c) else None for c in cols]
            o, h, lo, c, v = vals
            if c is None or t is None:
                continue
            bars.append((int(t), float(o if o is not None else c),
                         float(h if h is not None else c), float(lo if lo is not None else c),
                         float(c), float(v or 0)))
        if not bars:
            return None
        return {"bars": bars, "meta": {
            "name": meta.get("shortName") or meta.get("longName") or "",
            "regularMarketPrice": meta.get("regularMarketPrice"),
            "currency": meta.get("currency") or "USD"}}
    except Exception:
        return None


# ---------------------------------------------------------------- analyse ---
def _pct(a: float | None, b: float | None) -> float | None:
    if a is None or not b:
        return None
    return round((a / b - 1.0) * 100, 2)


def _downsample(vals: list[float], n: int = SPARK_POINTS) -> list[float]:
    if len(vals) <= n:
        return vals
    step = (len(vals) - 1) / (n - 1)
    return [vals[round(i * step)] for i in range(n)]


def analyse(bars: list[Bar], now_et: datetime) -> dict[str, Any] | None:
    """Pure: bars + current ET time → mover fields (see BRIEF /api/movers), or None.

    Rules (anchored on the *current* session from market_calendar):
      open        → reg_close = prior regular close; move = last vs that;
                    gap = today's first regular open vs prior close;
                    since_open = last vs today's open.
      post/closed → reg_close = the latest regular session's close (today's, or
                    Friday's on a weekend); move = last extended print vs it;
                    gap/since_open describe that latest regular session.
      pre/overnight → today hasn't opened: reg_close = previous trading day's
                    close; move = last extended print vs it; gap/since_open null.
    """
    if not bars:
        return None
    now = _naive(now_et)
    sess_now = mc.session(now)

    # classify, drop 'closed' prints (8-9 PM break, stray weekend ticks) and
    # anything stamped in the future
    pts: list[tuple[datetime, str, Bar]] = []
    for b in sorted(bars, key=lambda x: x[0]):
        if b[4] is None:
            continue
        dt = to_et(b[0]).replace(tzinfo=None)
        if dt > now + timedelta(minutes=5):
            continue
        s = mc.session(dt)
        if s == "closed":
            continue
        pts.append((dt, s, b))
    if not pts:
        return None

    # regular sessions by date: (first open, last close, index of last regular bar)
    reg: dict[date, dict[str, Any]] = {}
    for i, (dt, s, b) in enumerate(pts):
        if s != "open":
            continue
        d = dt.date()
        if d not in reg:
            reg[d] = {"open": b[1], "close": b[4], "last_i": i, "first_i": i}
        else:
            reg[d]["close"] = b[4]
            reg[d]["last_i"] = i
    if not reg:
        return None
    days = sorted(reg)

    today = now.date()
    opened_today = sess_now in ("open", "post") and today in reg
    if sess_now == "closed":
        anchor = days[-1] if days[-1] <= today else None
    else:
        anchor = today if opened_today else None

    last_dt, last_s, last_b = pts[-1]
    last = last_b[4]
    note = None
    gap = since_open = None

    if anchor is not None and sess_now == "open":
        prev = [d for d in days if d < anchor]
        if not prev:     # only one day of data: we can't know the prior close
            return None
        ref = reg[prev[-1]]["close"]
        move_session = "open"
        gap = _pct(reg[anchor]["open"], ref)
        since_open = _pct(last, reg[anchor]["open"])
    elif anchor is not None:          # post-market, evening break, weekend/holiday
        ref = reg[anchor]["close"]
        prev = [d for d in days if d < anchor]
        if prev:
            gap = _pct(reg[anchor]["open"], reg[prev[-1]]["close"])
        since_open = _pct(reg[anchor]["close"], reg[anchor]["open"])
        if len(pts) - 1 > reg[anchor]["last_i"]:
            move_session = last_s
        else:
            move_session = "post"
            note = "No after-hours prints yet. Showing the regular close."
    else:                             # pre / overnight: today hasn't opened yet
        # overnight after 9 PM belongs to the next trading day
        tdate = today + timedelta(days=1) if now.time() >= mc.OVERNIGHT_START else today
        prior = [d for d in days if d < tdate] or days
        base_day = prior[-1]
        ref = reg[base_day]["close"]
        if len(pts) - 1 > reg[base_day]["last_i"]:
            move_session = last_s if last_s in EXT_SESSIONS else sess_now
        else:
            move_session = sess_now if sess_now in EXT_SESSIONS else "pre"
            note = "No extended-hours prints since the close (Yahoo may lack overnight data)."
        if sess_now in ("open", "post") and today not in reg:
            note = "Today's regular-session bars aren't in the feed yet."

    move = _pct(last, ref) or 0.0
    cutoff = last_dt - timedelta(hours=24)
    spark = _downsample([round(b[4], 4) for dt, _s, b in pts if dt >= cutoff])
    last_time = to_et(last_b[0]).isoformat()

    return {"reg_close": round(ref, 4), "last": round(last, 4), "move_pct": move,
            "move_session": move_session, "gap_pct": gap, "since_open_pct": since_open,
            "last_time": last_time, "spark": spark, "note": note}


# ----------------------------------------------------------------- movers ---
def _flag(row: dict, threshold: float) -> bool:
    return (abs(row.get("move_pct") or 0) >= threshold
            or abs(row.get("gap_pct") or 0) >= threshold)


def movers(tickers_with_groups: list[tuple[str, str]], threshold: float,
           now_et: datetime | None = None,
           bars_fn: Callable[[str], dict | None] | None = None,
           names: dict[str, str] | None = None, max_workers: int = 8) -> list[dict]:
    """Rows for many tickers in parallel, sorted by |move_pct| desc.

    bars_fn(ticker) → {"bars", "meta"} (defaults to the live Yahoo fetch; demo
    mode passes the synthetic generator)."""
    if not tickers_with_groups:
        return []
    if now_et is None:
        from ..engine.jobs import now_et as _now
        now_et = _now()
    fn = bars_fn or fetch_bars
    names = names or {}

    def one(tg: tuple[str, str]) -> dict | None:
        tk, grp = tg
        try:
            data = fn(tk)
            if not data:
                return None
            a = analyse(data.get("bars") or [], now_et)
            if not a:
                return None
            meta = data.get("meta") or {}
            row = {"ticker": tk.upper(), "name": names.get(tk.upper()) or meta.get("name") or "",
                   "group": grp, **a}
            row["flag"] = _flag(row, threshold)
            return row
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(tickers_with_groups)))) as pool:
        rows = [r for r in pool.map(one, tickers_with_groups) if r]
    rows.sort(key=lambda r: abs(r.get("move_pct") or 0), reverse=True)
    return rows
