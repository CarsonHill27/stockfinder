"""Portfolio math: value each holding, P/L, allocation, and enrich with signal."""
from __future__ import annotations

import csv
import io
from typing import Any

from .. import db
from ..sources import market


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def value_portfolio(quote_fn=market.quote) -> dict[str, Any]:
    holdings = db.list_holdings()
    rows: list[dict[str, Any]] = []
    # fetch every holding's quote at once instead of one after another
    from concurrent.futures import ThreadPoolExecutor
    tickers = list({h["ticker"] for h in holdings})
    if len(tickers) > 1:
        with ThreadPoolExecutor(max_workers=min(8, len(tickers))) as pool:
            got = dict(zip(tickers, pool.map(lambda t: quote_fn(t) or {}, tickers)))
        quote_fn = (lambda t, _g=got, _f=quote_fn: _g.get(t) or _f(t))
    total_value = total_cost = total_day_change = 0.0

    for h in holdings:
        q = quote_fn(h["ticker"]) or {}
        # linked-account rows fall back to the broker's last price before cost
        price = (_num(q.get("price"), 0.0) or _num(h.get("broker_price"), 0.0)
                 or _num(h["cost_basis"]))
        shares = _num(h["shares"])
        cost_basis = _num(h["cost_basis"])
        mkt_value = price * shares
        cost = cost_basis * shares
        unreal = mkt_value - cost
        unreal_pct = (unreal / cost * 100) if cost else 0.0
        day_change_pct = _num(q.get("day_change_pct"), None)       # None = no quote today ("—", not "+0.0%")
        # the % is measured from yesterday's close, so work back to that value first
        day_change_val = (mkt_value - mkt_value / (1 + day_change_pct / 100.0)
                          if day_change_pct is not None and day_change_pct > -100 else 0.0)

        # keep peak high-water mark updated for trailing stops
        if price:
            db.update_peak(h["ticker"], price)

        rows.append({
            "id": h["id"], "ticker": h["ticker"], "shares": shares,
            "cost_basis": cost_basis, "price": round(price, 4),
            "market_value": round(mkt_value, 2), "cost": round(cost, 2),
            "unrealized": round(unreal, 2), "unrealized_pct": round(unreal_pct, 2),
            "day_change_pct": day_change_pct,
            "day_change_val": round(day_change_val, 2),
            "peak_price": _num(h.get("peak_price")),
            "bought_at": h.get("bought_at"), "notes": h.get("notes", ""),
            "take_profit_pct": h.get("take_profit_pct"),
            "stop_loss_pct": h.get("stop_loss_pct"),
            "trailing_stop_pct": h.get("trailing_stop_pct"),
            "source": h.get("source") or "",     # '' = entered by hand; 'broker:<provider>' = synced
        })
        total_value += mkt_value
        total_cost += cost
        total_day_change += day_change_val

    for r in rows:
        r["weight_pct"] = round(r["market_value"] / total_value * 100, 2) if total_value else 0.0

    total_unreal = total_value - total_cost
    return {
        "holdings": sorted(rows, key=lambda r: r["market_value"], reverse=True),
        "totals": {
            "market_value": round(total_value, 2),
            "cost": round(total_cost, 2),
            "unrealized": round(total_unreal, 2),
            "unrealized_pct": round(total_unreal / total_cost * 100, 2) if total_cost else 0.0,
            "day_change_val": round(total_day_change, 2),
            "day_change_pct": round(total_day_change / (total_value - total_day_change) * 100, 2)
            if total_value - total_day_change > 0 else 0.0,
            "positions": len(rows),
        },
    }


def import_csv(text: str) -> dict[str, Any]:
    """Import holdings from CSV. Recognised headers (case-insensitive):
    ticker/symbol, shares/qty/quantity, cost/cost_basis/avg_cost/price, bought/date.
    """
    reader = csv.DictReader(io.StringIO(text))
    added, skipped = 0, 0
    for raw in reader:
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        ticker = row.get("ticker") or row.get("symbol")
        shares = row.get("shares") or row.get("qty") or row.get("quantity")
        cost = (row.get("cost_basis") or row.get("cost") or row.get("avg_cost")
                or row.get("price"))
        if not ticker or not shares:
            skipped += 1
            continue
        try:
            db.add_holding(
                ticker=ticker, shares=float(shares),
                cost_basis=float(cost) if cost else 0.0,
                bought_at=row.get("bought") or row.get("date") or None)
            added += 1
        except Exception:
            skipped += 1
    return {"added": added, "skipped": skipped}
