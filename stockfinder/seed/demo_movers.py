"""Deterministic synthetic 5-minute bars (incl. pre/post/overnight) for demo mode.

Bars are built backwards from the real current ET time, so whatever session
the demo runs in — pre-market, the open, after-hours, the overnight session or
a weekend — `extended.analyse()` has a sensible story to tell:

  * a calm regular-hours random walk for every ticker
  * scripted extended-hours moves in the window that matters *right now*
    (after the latest close when the market's shut, or the overnight/pre-market
    stretch before today's open — which then shows up as the gap)
  * one big gap at the open (TSLA) and one held-sized after-hours move (NVDA ≥ 4%)

On a weekend the series simply ends with Friday's 7:55 PM after-hours bar.
"""
from __future__ import annotations

import random
from datetime import date, datetime, timedelta
from typing import Any

from ..engine import market_calendar as mc
from ..sources.extended import _naive, et_epoch
from .sample_data import SAMPLE_QUOTES

# what each demo ticker does in the extended-hours window (percent, total)
EXT_MOVES: dict[str, float] = {
    "NVDA": 4.6, "AMD": -3.2, "PLTR": 2.4, "SOFI": -1.7, "GME": 7.5,
    "AAPL": 0.4, "MSFT": -0.3, "GOOGL": 0.9, "KO": 0.1, "PEP": -0.2,
    "TSLA": 1.1, "AMC": -2.6,
}
# jump at the latest regular open (a gap) — percent
GAPS: dict[str, float] = {"TSLA": 5.2}

NAMES = {"NVDA": "NVIDIA Corp", "AAPL": "Apple Inc", "MSFT": "Microsoft Corp",
         "GOOGL": "Alphabet Inc", "AMD": "Advanced Micro Devices", "TSLA": "Tesla Inc",
         "PLTR": "Palantir Technologies", "SOFI": "SoFi Technologies", "KO": "Coca-Cola Co",
         "PEP": "PepsiCo Inc", "GME": "GameStop Corp", "AMC": "AMC Entertainment"}

# the universe shown when the user's own holdings/watchlist don't cover enough tickers
DEMO_UNIVERSE: list[tuple[str, str]] = [
    ("NVDA", "held"), ("TSLA", "held"), ("AAPL", "held"),
    ("AMD", "watch"), ("PLTR", "watch"), ("SOFI", "watch"),
    ("GME", "signal"), ("MSFT", "signal"), ("GOOGL", "signal"), ("KO", "signal"),
]

STEP = timedelta(minutes=5)


def _slots(now: datetime) -> list[tuple[datetime, str]]:
    """Every 5-minute slot with a live session, ~5 trading days back up to now."""
    info = mc.info(now)
    td = date.fromisoformat(info["trading_date"])
    if not mc.is_trading_day(td):
        td = mc.prev_trading_day(td)
    start_day = td
    for _ in range(4):
        start_day = mc.prev_trading_day(start_day)
    t = datetime.combine(start_day, mc.PRE_START)
    end = now.replace(second=0, microsecond=0)
    end -= timedelta(minutes=end.minute % 5)
    out = []
    while t <= end:
        s = mc.session(t)
        if s != "closed":
            out.append((t, s))
        t += STEP
    return out


def _windows(slots: list[tuple[datetime, str]], now: datetime) -> tuple[list[int], int | None]:
    """(indices of the extended window to script, index of the gap bar or None)."""
    reg_idx: dict[date, list[int]] = {}
    for i, (t, s) in enumerate(slots):
        if s == "open":
            reg_idx.setdefault(t.date(), []).append(i)
    if not reg_idx:
        return [], None
    days = sorted(reg_idx)
    sess = mc.session(now)
    last_day = days[-1]
    if sess == "open" and last_day == now.date() and len(days) > 1:
        # today is trading: script the stretch between yesterday's close and the open
        lo, hi = reg_idx[days[-2]][-1], reg_idx[last_day][0]
        return list(range(lo + 1, hi)), hi
    # market shut: script everything since the latest close; the gap belongs
    # to the latest regular session that actually opened
    lo = reg_idx[last_day][-1]
    return list(range(lo + 1, len(slots))), reg_idx[last_day][0] if len(days) > 1 else None


def demo_bars(ticker: str, now_et: datetime) -> dict[str, Any] | None:
    """Same shape as extended.fetch_bars(): {"bars": [...], "meta": {...}}."""
    tk = ticker.upper()
    q = SAMPLE_QUOTES.get(tk)
    if not q:
        return None
    now = _naive(now_et)
    slots = _slots(now)
    if not slots:
        return None
    ext_win, gap_i = _windows(slots, now)
    ext_set = set(ext_win)
    ext_move = EXT_MOVES.get(tk, 0.0) / 100.0
    gap_move = GAPS.get(tk, 0.0) / 100.0
    # spread the scripted extended move over the window, front-loaded a bit
    per_step = ((1 + ext_move) ** (1.0 / len(ext_win)) - 1) if ext_win else 0.0

    rng = random.Random(f"movers:{tk}")
    price = float(q["price"]) / (1 + (q.get("chg_5d") or 0) / 100.0)
    base_vol = float(q.get("avg_vol_30d") or 1e7) / 78.0     # ~78 regular bars a day
    bars = []
    for i, (t, s) in enumerate(slots):
        o = price
        if s == "open":
            sigma, vol = 0.0012, base_vol * rng.uniform(0.5, 1.6)
        elif s == "overnight":
            sigma, vol = 0.0003, base_vol * rng.uniform(0.002, 0.008)
        else:
            sigma, vol = 0.0005, base_vol * rng.uniform(0.02, 0.06)
        r = rng.gauss(0.0, sigma)
        if i in ext_set:
            r = per_step + rng.gauss(0.0, sigma * 0.3)
        if i == gap_i and gap_move:
            o = price * (1 + gap_move)          # open gaps away from the prior close
            r = rng.gauss(0.0, sigma)
            price = o
        c = max(0.01, price * (1 + r))
        hi = max(o, c) * (1 + abs(rng.gauss(0, sigma / 2)))
        lo = min(o, c) * (1 - abs(rng.gauss(0, sigma / 2)))
        bars.append((et_epoch(t), round(o, 4), round(hi, 4), round(lo, 4), round(c, 4),
                     float(int(vol))))
        price = c
    # anchor the series so the last regular-session close equals the demo quote
    # shown everywhere else in the app (drawer, watchlist, portfolio)
    reg_idx = [i for i, (_t, s) in enumerate(slots) if s == "open"]
    if reg_idx and bars[reg_idx[-1]][4]:
        k = float(q["price"]) / bars[reg_idx[-1]][4]
        bars = [(t, round(o * k, 4), round(h * k, 4), round(lo_ * k, 4), round(c_ * k, 4), v)
                for (t, o, h, lo_, c_, v) in bars]
    return {"bars": bars, "meta": {"name": NAMES.get(tk, tk), "regularMarketPrice": bars[-1][4],
                                   "currency": "USD"}}
