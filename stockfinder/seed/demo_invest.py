"""Deterministic demo data for the Long-term (investing) page — demo / offline mode only.

About three years of paycheck-style buys in broad index ETFs across a 401(k), a
Roth IRA and a taxable account, with a few taxable lots under a year old (so the
short/long-term split shows), one bond lot at a loss plus a recent bond buy in
the Roth (so the cross-account wash-sale warning has something to show), and a
sample target allocation with slight drift so a rebalance suggestion appears.

Every row is flagged demo=1 and the settings live in kv, so nothing here can
leak into live mode (engine.investing wipes it the first time the app is live).
The sample allocation is a common textbook "three-fund" shape, NOT advice.
"""
from __future__ import annotations

import math
from datetime import timedelta
from typing import Any, Callable

from .. import db
from ..engine import investing as inv

# Deterministic demo prices for broad ETFs that SAMPLE_QUOTES doesn't carry.
DEMO_PRICES: dict[str, dict] = {
    "VTI": {"price": 318.40, "day_change_pct": 0.5, "name": "Total US stock market ETF (demo)"},
    "VOO": {"price": 601.20, "day_change_pct": 0.4, "name": "S&P 500 index ETF (demo)"},
    "VXUS": {"price": 71.30, "day_change_pct": 0.2, "name": "Total international stock ETF (demo)"},
    "BND": {"price": 73.10, "day_change_pct": -0.1, "name": "Total US bond market ETF (demo)"},
    "SCHD": {"price": 28.40, "day_change_pct": 0.3, "name": "US dividend equity ETF (demo)"},
}

SAMPLE_TARGETS = [{"ticker": "VTI", "pct": 60.0}, {"ticker": "VXUS", "pct": 30.0}, {"ticker": "BND", "pct": 10.0}]
SAMPLE_LABEL = ("Sample: a common textbook \"three-fund\" split (US stocks / international stocks / bonds) — "
                "not advice. Set your own targets.")

# annual drift of the made-up price path, and a phase for the deterministic wobble
_PATH = {"VTI": (0.10, 0.3), "VOO": (0.10, 0.5), "VXUS": (0.06, 1.7), "BND": (0.005, 2.9), "SCHD": (0.05, 4.1)}

# (days ago, account, ticker, dollars, note)
_LOTS: list[tuple[int, str, str, float, str]] = []
for _i in range(12):                                  # 401(k): quarterly payroll buys, ~3 years
    _LOTS.append((1080 - _i * 90, "401k", "VTI", 1400.0, "payroll contribution"))
for _i in range(3):                                   # Roth IRA: one contribution a year
    _LOTS.append((1000 - _i * 365, "roth_ira", "VXUS", 3200.0, "annual Roth contribution"))
    _LOTS.append((995 - _i * 365, "roth_ira", "VTI", 1800.0, "annual Roth contribution"))
_LOTS += [
    (900, "taxable", "VTI", 2500.0, "first taxable buy"),
    (720, "taxable", "VXUS", 1500.0, ""),
    (420, "taxable", "BND", 2800.0, "bonds bought before rates rose"),
    (340, "taxable", "VTI", 1500.0, ""),            # < 1 year: turns long-term in ~25 days
    (200, "taxable", "VXUS", 1100.0, ""),
    (95, "taxable", "VTI", 1800.0, "bonus"),
    (40, "taxable", "BND", 700.0, ""),
    (12, "roth_ira", "BND", 250.0, "rebalancing into bonds"),
]


def demo_price(ticker: str, days_ago: float) -> float:
    """Made-up but smooth price path that ends exactly at today's demo price."""
    end = DEMO_PRICES[ticker]["price"]
    g, ph = _PATH[ticker]
    yrs = days_ago / 365.0
    wob = 0.045 * math.sin(days_ago / 47.0 + ph) * min(1.0, days_ago / 60.0)
    if ticker == "BND":                       # bonds: a rate-driven dip ~1 year ago
        wob += 0.06 * math.exp(-((days_ago - 420) / 160.0) ** 2)
    return round(end / ((1 + g) ** yrs) * (1 + wob), 2)


def wrap(quote_fn: Callable[[str], Any] | None) -> Callable[[str], Any]:
    """Demo quote function: the app's demo quotes, plus the ETFs above."""
    def q(t: str):
        tk = str(t).upper()
        got = None
        if quote_fn is not None:
            try:
                got = quote_fn(tk)
            except Exception:
                got = None
        if got:
            return got
        d = DEMO_PRICES.get(tk)
        return {"ticker": tk, **d} if d else None
    return q


def _is_empty() -> bool:
    inv.init_tables()
    with db.get_conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM inv_lots").fetchone()[0] == 0


def seed_if_empty(force: bool = False) -> bool:
    """Seed demo lots + sample settings once (demo mode only unless force=True,
    and only when there are no lots at all)."""
    if not force and not inv._demo_mode():
        return False
    if not _is_empty():
        return False
    if db.kv_get(inv.DEMO_SETTINGS_KEY) is not None and not force:
        return False                     # user already emptied their demo account on purpose
    today = inv._today()
    now = db.now_iso()
    rows = []
    for days, acct, tk, dollars, note in sorted(_LOTS, key=lambda x: -x[0]):
        px = demo_price(tk, days)
        rows.append((acct, tk, round(dollars / px, 4), px, (today - timedelta(days=days)).isoformat(), note, 1, now))
    with inv._lock, db.get_conn() as conn:
        conn.executemany("INSERT INTO inv_lots (account, ticker, shares, price, date, note, demo, created_at) "
                         "VALUES (?,?,?,?,?,?,?,?)", rows)
    db.kv_set(inv.DEMO_SETTINGS_KEY, {
        "targets": SAMPLE_TARGETS, "targets_sample": True, "rebalance_band_pct": 5.0,
        "dca_amount": 500.0, "dca_frequency": "biweekly", "notify_rebalance": True, "demo": True})
    return True
