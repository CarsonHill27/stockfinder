"""Sector rotation: where is money moving between sectors?

"Rotation" means investors moving money out of one part of the market and
into another, say out of tech and into energy, or out of defensive utilities
into speculative small caps. We measure each sector ETF's **relative strength**:
its return *minus* the S&P 500's over the same window. Raw returns mostly
reflect the whole market going up or down; relative strength strips that out.

  * **Inflow:** 1-week relative strength ≥ +threshold (default 2.5 points).
  * **Outflow:** 1-week relative strength ≤ −threshold.
  * **Reversal:** this week's direction disagrees with the past month's by at
    least the threshold. A turning point, often the most interesting case.

Alerts fire only when a sector *changes* state, so a sector that stays hot all
month pings you once, not every scan.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .. import db
from ..config import CONFIG


def compute(pulse: dict, threshold: float | None = None) -> list[dict[str, Any]]:
    th = float(threshold if threshold is not None else
               CONFIG.get("rotation", {}).get("threshold_pct", 2.5))
    spx = next((t for t in pulse.get("indexes", []) if t.get("symbol") == "^GSPC"), {})
    sw, sm = spx.get("w1"), spx.get("m1")
    out = []
    for t in pulse.get("sectors", []):
        w, m = t.get("w1"), t.get("m1")
        rs_w = round(w - sw, 2) if w is not None and sw is not None else None
        rs_m = round(m - sm, 2) if m is not None and sm is not None else None
        state = "neutral"
        if rs_w is not None:
            if rs_w >= th:
                state = "inflow"
            elif rs_w <= -th:
                state = "outflow"
            if rs_m is not None and abs(rs_w) >= th and (rs_w > 0) != (rs_m > 0) \
                    and abs(rs_m) >= th:
                state = "reversal_up" if rs_w > 0 else "reversal_down"
        strength = "strong" if rs_w is not None and abs(rs_w) >= 2 * th else ""
        out.append({"symbol": t["symbol"], "label": t["label"], "rs_1w": rs_w,
                    "rs_1m": rs_m, "w1": w, "m1": m, "day": t.get("day"),
                    "state": state, "strength": strength})
    return out


def check(pulse: dict) -> list[dict[str, Any]]:
    """Diff against the last known states; log + return new rotation events."""
    rows = compute(pulse)
    prev = db.kv_get("rotation_state") or {}
    now = datetime.now(timezone.utc).isoformat()
    events = []
    for r in rows:
        old = prev.get(r["symbol"], "neutral")
        if r["state"] != old and r["state"] != "neutral":
            events.append({**r, "from": old, "at": now})
    db.kv_set("rotation_state", {r["symbol"]: r["state"] for r in rows})
    if events:
        log = (db.kv_get("rotation_log") or []) + events
        db.kv_set("rotation_log", log[-60:])
    return events


def describe(e: dict) -> str:
    verb = {"inflow": "money flowing IN", "outflow": "money flowing OUT",
            "reversal_up": "turning UP after a weak month",
            "reversal_down": "rolling OVER after a strong month"}.get(e["state"], e["state"])
    return (f"{e['label']} ({e['symbol']}): {verb} — {e['rs_1w']:+.1f} pts vs S&P this week"
            + (f", {e['rs_1m']:+.1f} over the month" if e.get("rs_1m") is not None else ""))
