"""Deterministic demo history for the Paper tab (demo / offline mode only).

Builds ~16 days of believable paper trading on SAMPLE_QUOTES tickers: auto-trader
entries off Strong Buy signals, a take-profit, a stop-loss, a time-limit exit, a downgrade exit, a
few manual trades (one losing meme punt), and an equity curve with a mid-period
market dip so drawdown has something to show. Every price path is anchored so
it *ends* at today's sample quote, which keeps the open positions consistent
with what the rest of the demo app shows.
"""
from __future__ import annotations

import math
import random
from datetime import timedelta
from typing import Any, Callable

from .. import db
from ..engine import paper

SPY_PRICE = 684.20      # demo SPY level (SAMPLE_QUOTES has no index ETF)
DAYS = 16.0
STARTING_CASH = 10_000.0

# Broad market factor (multiplier vs day 0): drifts up, dips days 5–9, recovers.
_MARKET = [(0, 1.0), (4, 1.012), (6.5, 0.975), (8.5, 0.952), (11, 0.988), (16, 1.022)]

# Stock-specific multipliers vs day 0 (before the market factor).
_ANCHORS: dict[str, list[tuple[float, float]]] = {
    "NVDA": [(0, 1.0), (7, 0.97), (10.2, 1.05), (16, 1.10)],
    "AMD":  [(0, 1.0), (4, 1.07), (8.2, 1.27), (16, 1.20)],
    "AAPL": [(0, 1.0), (8, 0.99), (13.2, 1.07), (16, 1.05)],
    "TSLA": [(0, 1.0), (2.3, 1.0), (6.2, 0.935), (16, 0.96)],
    "GME":  [(0, 1.0), (3.2, 1.02), (7.3, 0.90), (16, 0.94)],
    "PLTR": [(0, 1.0), (4.3, 1.0), (11.2, 1.06), (16, 1.02)],
    "MSFT": [(0, 1.0), (10.3, 1.0), (16, 1.02)],
    "SOFI": [(0, 1.0), (12.3, 1.0), (16, 0.975)],
    "KO":   [(0, 1.0), (14.3, 1.0), (16, 1.004)],
}

# (day, ticker, side, dollars | None (=all) | ("frac", f), source, reason)
# A reason of None on an auto sell is filled from the actual % move.
_SCRIPT: list[tuple] = [
    (0.20, "NVDA", "buy", 500.0, "auto", "Strong Buy · score 84"),
    (0.21, "AMD", "buy", 500.0, "auto", "Strong Buy · score 81"),
    (1.20, "AAPL", "buy", 1500.0, "manual", "Core holding — buying the dip"),
    (2.30, "TSLA", "buy", 500.0, "auto", "Strong Buy · score 76"),
    (3.20, "GME", "buy", 400.0, "manual", "Meme bounce punt"),
    (4.30, "PLTR", "buy", 500.0, "auto", "Strong Buy · score 79"),
    (6.20, "TSLA", "sell", None, "auto", "stop"),
    (7.30, "GME", "sell", None, "manual", "Cutting the loss"),
    (8.20, "AMD", "sell", None, "auto", "tp"),
    (9.20, "AAPL", "buy", 800.0, "manual", "Adding on weakness"),
    (10.20, "NVDA", "sell", None, "auto", "hold"),
    (10.30, "MSFT", "buy", 500.0, "auto", "Strong Buy · score 77"),
    (11.25, "NVDA", "buy", 500.0, "auto", "Strong Buy · score 86"),
    (11.20, "PLTR", "sell", None, "auto", "Downgraded to Buy"),
    (12.30, "SOFI", "buy", 500.0, "auto", "Strong Buy · score 74"),
    (13.20, "AAPL", "sell", ("frac", 0.5), "manual", "Trimming into strength"),
    (14.30, "KO", "buy", 600.0, "manual", "Defensive dividend name"),
]


def _interp(points: list[tuple[float, float]], t: float) -> float:
    """Log-linear interpolation between (day, multiplier) anchors."""
    if t <= points[0][0]:
        return points[0][1]
    for (d0, v0), (d1, v1) in zip(points, points[1:]):
        if t <= d1:
            w = (t - d0) / (d1 - d0) if d1 > d0 else 1.0
            return math.exp(math.log(v0) * (1 - w) + math.log(v1) * w)
    return points[-1][1]


class _Paths:
    """Deterministic price paths that end at the current demo quote."""

    def __init__(self, end_prices: dict[str, float], seed: int = 24) -> None:
        rnd = random.Random(seed)
        self.end = end_prices
        self.wiggle = {tk: (rnd.uniform(0, 6.28), rnd.uniform(0, 6.28),
                            rnd.uniform(0.004, 0.010)) for tk in [*end_prices, "SPY"]}

    def _noise(self, tk: str, t: float) -> float:
        a, b, amp = self.wiggle[tk]
        # smooth intraday-ish wiggle, zero at the anchor days' ends
        return 1 + amp * (math.sin(t * 2.7 + a) * 0.7 + math.sin(t * 7.3 + b) * 0.3) \
            * math.sin(math.pi * min(t, DAYS) / DAYS)

    def raw(self, tk: str, t: float) -> float:
        beta = 0.6 if tk == "SPY" else 1.0
        m = _interp(_MARKET, t) ** beta
        stock = 1.0 if tk == "SPY" else _interp(_ANCHORS.get(tk, [(0, 1.0)]), t)
        return m * stock * self._noise(tk, t)

    def price(self, tk: str, t: float) -> float:
        end = SPY_PRICE if tk == "SPY" else self.end[tk]
        return end * self.raw(tk, t) / self.raw(tk, DAYS)


def wrap(quote_fn: Callable[[str], Any] | None) -> Callable[[str], Any]:
    """Demo quote function that also answers SPY."""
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
        if tk == "SPY":
            return {"ticker": "SPY", "price": SPY_PRICE, "day_change_pct": 0.4}
        from .sample_data import SAMPLE_QUOTES
        s = SAMPLE_QUOTES.get(tk)
        return {"ticker": tk, **s} if s else None
    return q


def _is_empty() -> bool:
    paper.init_tables()
    acct = db.kv_get(paper.ACCOUNT_KEY)
    # a deliberate reset leaves an empty account that must stay empty; an account
    # auto-created by a scan snapshot (no trades, never reset) still counts as blank
    if isinstance(acct, dict) and acct.get("user_reset"):
        return False
    with db.get_conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM paper_trades").fetchone()[0] == 0


def seed_if_empty(quote_fn: Callable[[str], Any] | None = None, force: bool = False) -> bool:
    """Seed the demo account once (only in demo mode, only on a blank account).

    A reset afterwards leaves an empty account — the account meta then exists,
    so this never re-seeds over the user's own demo trading.
    """
    if not force:
        try:
            from stockfinder import server
            if not getattr(server, "DEMO_MODE", False):
                return False
        except Exception:
            return False
    if not _is_empty():
        return False
    qf = wrap(quote_fn)
    end_prices = {}
    for tk in _ANCHORS:
        q = qf(tk) or {}
        p = q.get("price")
        if p:
            end_prices[tk] = float(p)
    paths = _Paths(end_prices)
    now = paper._now()
    start = now - timedelta(days=DAYS)
    bps = float((paper.CONFIG.get("paper") or {}).get("slippage_bps") or 0)

    acct = {"starting_cash": STARTING_CASH, "started_at": paper._iso(start + timedelta(hours=1)),
            "spy_start": round(paths.price("SPY", 1 / 24), 2), "demo": True}
    db.kv_set(paper.ACCOUNT_KEY, acct)

    with paper._lock:
        for day, tk, side, amt, source, reason in _SCRIPT:
            if tk not in end_prices:
                continue
            px = paths.price(tk, day)
            fill = px * (1 + bps / 1e4) if side == "buy" else px * (1 - bps / 1e4)
            ts = paper._iso(start + timedelta(days=day))
            shares = dollars = None
            if side == "buy":
                dollars = amt
            elif isinstance(amt, tuple):
                _, _, pos, _ = paper._ledger()
                shares = round(pos[tk]["shares"] * amt[1], 4)
            if reason in ("stop", "tp", "hold"):
                _, _, pos, _ = paper._ledger()
                chg = (px / pos[tk]["avg_cost"] - 1) * 100
                reason = {"stop": f"Stop loss {chg:+.1f}%", "tp": f"Take profit {chg:+.1f}%",
                          "hold": f"Held 10 days — time limit ({chg:+.1f}%)"}[reason]
            try:
                paper._fill(tk, side, fill, dollars=dollars, shares=shares, source=source,
                            reason=reason, ts=ts)
            except paper.PaperError:
                continue

        # equity curve: every 3 hours, replaying the book at each point
        trades = paper._trade_rows()
        points = []
        steps = int(DAYS * 8)
        for i in range(steps):
            t = i / 8 + 1 / 24
            ts = paper._iso(start + timedelta(days=t))
            done = [x for x in trades if x["ts"] <= ts]
            cash, pos = paper._book(done, STARTING_CASH)
            eq = cash + sum(p["shares"] * paths.price(k, t) for k, p in pos.items())
            points.append((ts, round(eq, 2), round(cash, 2), round(paths.price("SPY", t), 2)))
        with db.get_conn() as conn:
            conn.executemany("INSERT INTO paper_equity (ts, equity, cash, spy) VALUES (?,?,?,?)",
                             points)
    return True
