"""Signal performance tracking — does this thing actually work?

Every scan stores a snapshot of each ticker's score, rating and price. This
module replays that history against current prices to answer the only question
that matters: did the calls make money?

It reports, per rating bucket (Strong Buy / Buy / Watch / …):
  * how many calls were made
  * the win rate (share that are up since the call)
  * average and median forward return
plus a per-ticker ledger of the oldest open call for each name.

This is a forward-return study on your own live signals, not a true backtest —
there's no survivorship correction and no transaction costs. Treat it as a
reality check on whether the scoring weights are pulling their weight.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from .. import db
from .report_card import real_only

RATING_ORDER = ["Strong Buy", "Buy", "Watch", "Neutral", "Avoid"]


def _parse(ts: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(ts)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _first_calls(min_age_hours: float) -> list[dict]:
    """The earliest recorded signal per (ticker, rating), old enough to judge."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=min_age_hours)
    seen: dict[tuple[str, str], dict] = {}
    with db.get_conn() as conn:
        rows = conn.execute(
            f"""SELECT ran_at, ticker, rating, score, price
               FROM signals
               WHERE price IS NOT NULL AND price > 0 {real_only()}
               ORDER BY id ASC""").fetchall()
    for r in rows:
        ts = _parse(r["ran_at"])
        if not ts or ts > cutoff:
            continue
        key = (r["ticker"], r["rating"] or "Neutral")
        if key not in seen:
            seen[key] = {"ticker": r["ticker"], "rating": r["rating"] or "Neutral",
                         "score": r["score"], "price_then": float(r["price"]),
                         "called_at": r["ran_at"]}
    return list(seen.values())


def evaluate(quote_fn: Callable[[str], dict | None],
             min_age_hours: float = 12.0) -> dict[str, Any]:
    """Compare past calls against current prices."""
    calls = _first_calls(min_age_hours)
    if not calls:
        return {"buckets": [], "calls": [], "overall": {},
                "note": "Not enough scan history yet. Performance shows up once "
                        "calls are at least a few hours old. Keep scanning."}

    # price each distinct ticker once
    prices: dict[str, float | None] = {}
    for c in calls:
        t = c["ticker"]
        if t not in prices:
            q = quote_fn(t) or {}
            prices[t] = q.get("price")

    enriched: list[dict] = []
    for c in calls:
        now_price = prices.get(c["ticker"])
        if not now_price or not c["price_then"]:
            continue
        ret = (now_price / c["price_then"] - 1.0) * 100
        called = _parse(c["called_at"])
        age_days = ((datetime.now(timezone.utc) - called).total_seconds() / 86400
                    if called else 0.0)
        enriched.append({**c, "price_now": round(now_price, 4),
                         "return_pct": round(ret, 2),
                         "age_days": round(age_days, 1),
                         "win": ret > 0})

    buckets = []
    by_rating: dict[str, list[dict]] = defaultdict(list)
    for e in enriched:
        by_rating[e["rating"]].append(e)

    for rating in RATING_ORDER:
        group = by_rating.get(rating)
        if not group:
            continue
        rets = [g["return_pct"] for g in group]
        buckets.append({
            "rating": rating,
            "calls": len(group),
            "win_rate": round(sum(1 for g in group if g["win"]) / len(group) * 100, 1),
            "avg_return": round(statistics.fmean(rets), 2),
            "median_return": round(statistics.median(rets), 2),
            "best": max(rets), "worst": min(rets),
        })

    all_rets = [e["return_pct"] for e in enriched]
    buy_side = [e for e in enriched if e["rating"] in ("Strong Buy", "Buy")]
    overall = {
        "total_calls": len(enriched),
        "win_rate": round(sum(1 for e in enriched if e["win"]) / len(enriched) * 100, 1)
        if enriched else 0.0,
        "avg_return": round(statistics.fmean(all_rets), 2) if all_rets else 0.0,
        "buy_calls": len(buy_side),
        "buy_win_rate": round(sum(1 for e in buy_side if e["win"]) / len(buy_side) * 100, 1)
        if buy_side else None,
        "buy_avg_return": round(
            statistics.fmean([e["return_pct"] for e in buy_side]), 2) if buy_side else None,
    }

    enriched.sort(key=lambda e: e["return_pct"], reverse=True)
    return {"buckets": buckets, "calls": enriched, "overall": overall, "note": ""}
