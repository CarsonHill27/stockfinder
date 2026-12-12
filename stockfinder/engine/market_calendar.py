"""US equity market calendar: sessions, holidays, early closes (all times ET).

Since Sunday Dec 6, 2026 the big US exchanges (Nasdaq, NYSE Arca, Cboe EDGX,
MEMX, 24X) trade 23 hours a day, 5 days a week:

    overnight  9:00 PM → 4:00 AM   (Sun–Thu evenings, belongs to the NEXT trading day)
    pre        4:00 AM → 9:30 AM
    open       9:30 AM → 4:00 PM   (1:00 PM on early-close days)
    post       4:00 PM → 8:00 PM   (5:00 PM on early-close days)
    break      8:00 PM → 9:00 PM   (one-hour daily reset)

Holidays and early closes come from NYSE's published calendar. The regular
session is still where >99% of volume and the official open/close auctions are.
"""
from __future__ import annotations

from datetime import date, datetime, time as dtime, timedelta
from typing import Any

try:  # Windows Pythons ship without tz data unless `tzdata` is installed
    from zoneinfo import ZoneInfo
    _ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover
    _ET = None

# NYSE holiday calendar (source: nyse.com/trade/hours-calendars, published by ICE)
HOLIDAYS: dict[date, str] = {
    # 2026
    date(2026, 1, 1): "New Year's Day", date(2026, 1, 19): "Martin Luther King Jr. Day",
    date(2026, 2, 16): "Washington's Birthday", date(2026, 4, 3): "Good Friday",
    date(2026, 5, 25): "Memorial Day", date(2026, 6, 19): "Juneteenth",
    date(2026, 7, 3): "Independence Day (observed)", date(2026, 9, 7): "Labor Day",
    date(2026, 11, 26): "Thanksgiving Day", date(2026, 12, 25): "Christmas Day",
    # 2027
    date(2027, 1, 1): "New Year's Day", date(2027, 1, 18): "Martin Luther King Jr. Day",
    date(2027, 2, 15): "Washington's Birthday", date(2027, 3, 26): "Good Friday",
    date(2027, 5, 31): "Memorial Day", date(2027, 6, 18): "Juneteenth (observed)",
    date(2027, 7, 5): "Independence Day (observed)", date(2027, 9, 6): "Labor Day",
    date(2027, 11, 25): "Thanksgiving Day", date(2027, 12, 24): "Christmas Day (observed)",
    # 2028 (no New Year's holiday: Jan 1 falls on a Saturday)
    date(2028, 1, 17): "Martin Luther King Jr. Day", date(2028, 2, 21): "Washington's Birthday",
    date(2028, 4, 14): "Good Friday", date(2028, 5, 29): "Memorial Day",
    date(2028, 6, 19): "Juneteenth", date(2028, 7, 4): "Independence Day",
    date(2028, 9, 4): "Labor Day", date(2028, 11, 23): "Thanksgiving Day",
    date(2028, 12, 25): "Christmas Day",
}
# early close at 1:00 PM ET, late session ends 5:00 PM
EARLY_CLOSE: dict[date, str] = {
    date(2026, 11, 27): "Day after Thanksgiving", date(2026, 12, 24): "Christmas Eve",
    date(2027, 11, 26): "Day after Thanksgiving",
    date(2028, 7, 3): "Day before Independence Day", date(2028, 11, 24): "Day after Thanksgiving",
}

PRE_START = dtime(4, 0)
OPEN = dtime(9, 30)
CLOSE = dtime(16, 0)
EARLY_CLOSE_T = dtime(13, 0)
POST_END = dtime(20, 0)
POST_END_EARLY = dtime(17, 0)
OVERNIGHT_START = dtime(21, 0)

LABELS = {"open": "Market open", "pre": "Pre-market", "post": "After-hours",
          "overnight": "Overnight session", "closed": "Closed"}


def is_trading_day(d: date) -> bool:
    return d.weekday() < 5 and d not in HOLIDAYS


def next_trading_day(d: date) -> date:
    n = d + timedelta(days=1)
    while not is_trading_day(n):
        n += timedelta(days=1)
    return n


def prev_trading_day(d: date) -> date:
    n = d - timedelta(days=1)
    while not is_trading_day(n):
        n -= timedelta(days=1)
    return n


def close_time(d: date) -> dtime:
    return EARLY_CLOSE_T if d in EARLY_CLOSE else CLOSE


def post_end(d: date) -> dtime:
    return POST_END_EARLY if d in EARLY_CLOSE else POST_END


def to_et(dt: datetime) -> datetime:
    """Naive ET wall-clock time. Naive input is assumed to already be ET; tz-aware
    input (e.g. a UTC quote timestamp) is converted first."""
    if dt.tzinfo is not None and _ET is not None:
        dt = dt.astimezone(_ET)
    return dt.replace(tzinfo=None)


def session(dt: datetime) -> str:
    """'overnight' | 'pre' | 'open' | 'post' | 'closed' for an ET wall-clock time."""
    dt = to_et(dt)
    d, t = dt.date(), dt.time()
    if t < PRE_START:                         # tail of last night's overnight session
        return "overnight" if is_trading_day(d) else "closed"
    if t >= OVERNIGHT_START:                  # tonight's overnight → next calendar day
        nd = d + timedelta(days=1)
        return "overnight" if is_trading_day(nd) else "closed"
    if not is_trading_day(d):
        return "closed"
    if t < OPEN:
        return "pre"
    if t < close_time(d):
        return "open"
    if t < post_end(d):
        return "post"
    return "closed"                           # 8–9 PM daily break


def trading_date(dt: datetime) -> date:
    """The trading day the current (or, when closed, the next) session belongs to.
    Overnight 9 PM–4 AM counts toward the next day; weekends, holidays and the
    gap after the late session roll forward to the next trading day."""
    dt = to_et(dt)
    d, t = dt.date(), dt.time()
    if is_trading_day(d) and t < post_end(d):
        return d
    return next_trading_day(d)


def _fmt_day(d: date) -> str:
    return f"{d:%a %b} {d.day}"            # "Mon Dec 14" (no zero padding)


def info(dt: datetime) -> dict[str, Any]:
    """Session plus a human note (holiday, early close, break, next open)."""
    dt = to_et(dt)
    s = session(dt)
    d, t = dt.date(), dt.time()
    td = trading_date(dt)
    note = ""
    if s == "overnight":
        note = "Thin liquidity · <1% of daily volume"
        if td in EARLY_CLOSE:
            note += f" · early close 1:00 PM today ({EARLY_CLOSE[td]})"
    elif d in HOLIDAYS:
        note = f"Holiday: {HOLIDAYS[d]}"
    elif d in EARLY_CLOSE and t < POST_END_EARLY:
        note = f"Early close 1:00 PM ({EARLY_CLOSE[d]})"
    elif s == "closed" and is_trading_day(d) and t >= PRE_START:
        nd = d + timedelta(days=1)        # break / after the late session
        if is_trading_day(nd):
            note = "Daily break — overnight session starts 9:00 PM"
        elif nd in HOLIDAYS:
            note = f"No overnight session — closed tomorrow ({HOLIDAYS[nd]})"
        else:
            note = "Closed for the weekend"
    elif s == "closed":
        nd = d + timedelta(days=1)
        note = f"No overnight session — closed tomorrow ({HOLIDAYS[nd]})" \
            if t >= OVERNIGHT_START and nd in HOLIDAYS else "Closed for the weekend"
    # next regular open
    nd = d if (is_trading_day(d) and t < OPEN) else next_trading_day(d)
    return {"session": s, "label": LABELS[s], "note": note,
            "next_open": f"{_fmt_day(nd)}, 9:30 AM ET",
            "trading_date": td.isoformat()}


def upcoming_holidays(today: date, n: int = 4) -> list[dict[str, str]]:
    if isinstance(today, datetime):
        today = to_et(today).date()
    out = [{"date": d.isoformat(), "name": nm, "kind": "closed"}
           for d, nm in HOLIDAYS.items() if d >= today]
    out += [{"date": d.isoformat(), "name": nm, "kind": "early"}
            for d, nm in EARLY_CLOSE.items() if d >= today]
    return sorted(out, key=lambda x: x["date"])[:n]
