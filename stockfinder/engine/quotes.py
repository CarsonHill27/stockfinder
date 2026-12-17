"""The app's quote function, shared by the engines that need SPY and other
benchmarks (report card, risk, journal).

Live mode: ``server._qfn()`` (Yahoo/Finnhub via ``sources.market``).
Demo mode: the demo quotes, plus SPY and the broad ETFs the demo data uses, so
"vs SPY" comparisons work offline.
"""
from __future__ import annotations

from typing import Any, Callable

QuoteFn = Callable[[str], Any]

DEMO_SPY_PRICE = 684.20      # demo SPY level (SAMPLE_QUOTES has no index ETF)


def demo_wrap(quote_fn: QuoteFn | None) -> QuoteFn:
    """Demo quote function that also answers SPY and the demo ETFs."""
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
            return {"ticker": "SPY", "price": DEMO_SPY_PRICE, "day_change_pct": 0.4}
        from ..seed.demo_invest import DEMO_PRICES
        from ..seed.sample_data import SAMPLE_QUOTES
        s = DEMO_PRICES.get(tk) or SAMPLE_QUOTES.get(tk)
        return {"ticker": tk, **s} if s else None
    return q


def quote_fn_for_app() -> QuoteFn:
    """The app's quote function (demo-aware, SPY always resolvable in demo)."""
    from stockfinder import server
    qf = server._qfn()
    if getattr(server, "DEMO_MODE", False):
        return demo_wrap(qf)
    return qf
