"""Sell / exit alert engine.

Evaluates every holding against take-profit, stop-loss, trailing-stop and
sentiment-reversal rules (per-holding overrides fall back to config defaults),
logs new alerts to the DB and returns the fresh ones so the caller can notify.
"""
from __future__ import annotations

from typing import Any

from .. import db
from ..config import CONFIG


def _rule(holding: dict, key: str) -> float:
    v = holding.get(key)
    return float(v) if v is not None else float(CONFIG["alerts"][key])


def evaluate(portfolio_rows: list[dict], signal_by_ticker: dict[str, dict],
             demo: bool | None = None) -> list[dict[str, Any]]:
    """Return list of alert dicts that fired this run (already de-duped in DB)."""
    fired: list[dict[str, Any]] = []
    acfg = CONFIG["alerts"]

    for h in portfolio_rows:
        ticker = h["ticker"]
        price = h.get("price") or 0.0
        unreal_pct = h.get("unrealized_pct", 0.0)
        peak = h.get("peak_price") or price

        # Take profit
        tp = _rule(h, "take_profit_pct")
        if unreal_pct >= tp:
            msg = f"{ticker} is up {unreal_pct:.1f}%, past your {tp:.0f}% take-profit target."
            _fire(fired, ticker, "take_profit", msg, price, demo)

        # Stop loss
        sl = _rule(h, "stop_loss_pct")
        if unreal_pct <= sl:
            msg = f"{ticker} is down {unreal_pct:.1f}%, through your {sl:.0f}% stop-loss."
            _fire(fired, ticker, "stop_loss", msg, price, demo)

        # Trailing stop (from peak since buy)
        ts = _rule(h, "trailing_stop_pct")
        if peak and price and peak > 0:
            drop = (price / peak - 1.0) * 100
            if drop <= -ts:
                msg = (f"{ticker} down {drop:.1f}% from its peak of ${peak:.2f} "
                       f"— trailing stop ({ts:.0f}%) triggered.")
                _fire(fired, ticker, "trailing_stop", msg, price, demo)

        # Sentiment reversal — a holding that the crowd has turned on
        if acfg.get("sentiment_reversal"):
            sig = signal_by_ticker.get(ticker)
            if sig and sig.get("social_sentiment", 0) < -0.15 and sig.get("mentions", 0) >= 3:
                msg = (f"{ticker} sentiment has flipped bearish "
                       f"({sig['social_sentiment']:+.2f}) across {sig['mentions']} mentions "
                       f"— crowd is souring on a name you hold.")
                _fire(fired, ticker, "sentiment_reversal", msg, price, demo)

    return fired


def _fire(bucket: list, ticker: str, kind: str, message: str, price: float,
          demo: bool | None = None) -> None:
    # log_alert reports whether the row was newly created (vs de-duped today).
    # (This used to compare len(list_alerts()) before/after, which silently
    # broke once the log passed its 200-row query cap — after that no alert was
    # ever reported as "new" and cron notifications went quiet.)
    if db.log_alert(ticker, kind, message, price, demo=demo):
        bucket.append({"ticker": ticker, "kind": kind, "message": message, "price": price})


def evaluate_watchlist(watch_rows: list[dict], quote_fn, demo: bool | None = None) -> list[dict[str, Any]]:
    """Fire when a watchlist name reaches its target price.

    Targets can be "sell above" or "buy below", so instead of guessing a
    direction we fire when the price *crosses* the target between two checks
    (or sits within 1% of it the first time we look).
    """
    demo = db.demo_mode() if demo is None else demo
    fired: list[dict[str, Any]] = []
    for w in watch_rows:
        tgt = w.get("target_price")
        if not tgt:
            continue
        q = quote_fn(w["ticker"]) or {}
        price = q.get("price")
        if not price:
            continue
        # demo prices get their own memory, or the first live check would see a
        # made-up "last price" and report a cross that never happened
        key = f"watch_last:{'demo:' if demo else ''}{w['ticker']}"
        last = db.kv_get(key)
        db.kv_set(key, price)
        crossed = last is not None and ((last < tgt <= price) or (last > tgt >= price))
        near_first = last is None and abs(price - tgt) / tgt <= 0.01
        if crossed or near_first:
            msg = (f"{w['ticker']} hit your target ${tgt:,.2f} "
                   f"(now ${price:,.2f}){'. Note: ' + w['note'] if w.get('note') else ''}.")
            _fire(fired, w["ticker"], "target_hit", msg, price, demo)
    return fired
