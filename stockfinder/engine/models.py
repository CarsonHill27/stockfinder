"""Experimental rankings. Freeze them at scan time and compare on later opens."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from statistics import fmean

from .. import db
from . import bars, report_card as rc, smart_money

VERSION = 1
HORIZONS = (1, 5, 10, 20)
MODELS = {
    "baseline": ("Original signal", "The existing weighted scanner score, before rating caps."),
    "attention": ("Attention", "Mention volume and comparable growth. Measures interest in either direction."),
    "opportunity": ("Opportunity", "Company strength, price trend, relative strength, filings, options and sentiment."),
    "day": ("Day", "Short-term momentum, relative volume, options skew and news."),
    "swing": ("Swing", "Momentum, one-month strength versus SPY, news and options."),
    "long_term": ("Long term", "Company quality, relative strength and reported insider trades."),
    "speculation": ("Speculation", "Attention, volume, options skew and discussion tone. High can mean risky."),
}

# Weights in points. Missing components contribute no movement from the midpoint.
# This limits the impact of a lone observation, unlike renormalizing to available data.
WEIGHTS = {
    "opportunity": {"Quality": 30, "Momentum": 20, "Relative strength": 15, "Insiders": 10,
                    "Options": 10, "News": 10, "Social": 5},
    "day": {"Momentum": 35, "Volume": 25, "Options": 20, "News": 20},
    "swing": {"Momentum": 30, "Relative strength": 35, "News": 20, "Options": 15},
    "long_term": {"Quality": 70, "Relative strength": 15, "Insiders": 15},
    "speculation": {"Attention": 40, "Volume": 20, "Options": 25, "Social": 15},
}


def _bounded(x):
    return round(max(0.0, min(100.0, x)), 1)


def _signed(x):
    return None if x is None else _bounded(50 + 50 * x)


def _catalyst(row):
    stamp = rc._num(row.get("earnings_date"))
    if stamp and 0 < stamp < 4_102_444_800:
        return "Reported earnings date: " + datetime.fromtimestamp(stamp, timezone.utc).date().isoformat()
    if row.get("dilution_risk"):
        return "A recent filing flags possible dilution."
    if row.get("velocity_spike"):
        return "Mention growth spiked. Check for a corresponding announcement."
    return "No catalyst identified in this scan."


def score(row):
    comp = row.get("components") or {}
    volume = comp.get("mention_volume", 0)
    velocity = comp.get("mention_velocity", .5) if row.get("velocity_available") else .5
    attention = _bounded(60 * volume + 40 * velocity) if row.get("mentions") else 0
    rs = (row.get("tech") or {}).get("rs_1m")
    rel_volume = row.get("rel_volume")
    insiders, notes = smart_money.trades_score(row.get("insider_trades") or [])
    observed = {
        "Quality": row.get("quality_score"),
        "Momentum": _signed(row.get("momentum")) if row.get("momentum_available") else None,
        "Relative strength": _bounded(50 + 2 * rs) if rs is not None else None,
        "Insiders": _signed(insiders) if notes else None,
        "Options": _signed((row.get("options") or {}).get("flow_skew")),
        "News": _signed(row.get("news_sentiment")) if row.get("news_count") else None,
        "Social": _signed(row.get("social_sentiment")) if row.get("social_count") else None,
        "Volume": _bounded(rel_volume * 50) if rel_volume is not None else None,
        "Attention": attention,
    }
    out = {"version": VERSION, "attention": attention, "risk": row.get("risk_score") or 0}
    for key, weights in WEIGHTS.items():
        shifts = {k: w * (observed[k] - 50) / 100 for k, w in weights.items() if observed[k] is not None}
        out[key] = _bounded(50 + sum(shifts.values()))
        if key == "opportunity":
            out["evidence"] = list(shifts)
            out["missing"] = [k for k in weights if k not in shifts]
            out["confidence"] = sum(weights[k] for k in shifts)
            out["contributions"] = {k: round(v, 2) for k, v in shifts.items()}
            up = max(shifts, key=shifts.get, default=None)
            down = min(shifts, key=shifts.get, default=None)
            out["bull"] = (f"{up} (+{shifts[up]:.1f} opportunity points)"
                           if up and shifts[up] >= .05 else "No positive factor stands out.")
            out["bear"] = (f"{down} ({shifts[down]:.1f} opportunity points)"
                           if down and shifts[down] <= -.05 else "No negative factor stands out.")
            out["invalidation"] = (f"Recheck if {up.lower()} falls to 50/100 or below."
                                   if up and shifts[up] >= .05 else "No clear positive thesis to test.")
    out["catalyst"] = _catalyst(row)
    return out


def annotate(rows):
    for row in rows:
        row["models"] = score(row)


def _sessions(now):
    """First eligible live scan per next open. Never recompute a past score."""
    sessions = {}
    with db.get_conn() as conn:
        scans = conn.execute("""
            SELECT id, ran_at FROM scans WHERE kind='full' AND json_valid(summary)
            AND json_extract(summary, '$.used_demo') = 0 ORDER BY ran_at DESC, id DESC
        """)
        for scan in scans:
            at = rc._parse(scan["ran_at"])
            if not at or at > now:
                continue
            day, during = rc.entry_day(at)
            if during:
                day = rc._td_add(day, 1)
            if len(sessions) >= 60 and day not in sessions:
                break
            if conn.execute("""
                SELECT 1 FROM signals WHERE scan_id=? AND json_valid(detail)
                AND json_extract(detail,'$.models.version')=? LIMIT 1
            """, (scan["id"], VERSION)).fetchone():
                sessions[day] = scan["id"]
    return sessions


def _rankings(conn, sid):
    for r in conn.execute("""
        SELECT ticker, score, json_extract(detail,'$.models') AS models
        FROM signals WHERE scan_id=? AND price>0 AND json_valid(detail)
        AND json_extract(detail,'$.models.version')=?
    """, (sid, VERSION)):
        scores = json.loads(r["models"])
        scores["baseline"] = r["score"]
        if all(rc._num(scores.get(k)) is not None for k in MODELS):
            yield r["ticker"], scores


def replay(sid):
    """Read stored ranks only. Never backfill or attach present-day fundamentals."""
    if rc._demo_mode() or sid not in _sessions(rc._now()).values():
        return None
    with db.get_conn() as conn:
        return {"rows": [{"ticker": tk, "score": scores["baseline"], "models": scores}
                         for tk, scores in _rankings(conn, sid)]}


def _returns(book, start, end):
    a, b = book.open(start), book.open(end)
    return 100 * (b / a - 1) if a and b else None


def compare(now=None, bars_fn=None):
    now = now or rc._now()
    picks = defaultdict(list)
    sessions = {} if rc._demo_mode() else _sessions(now)
    with db.get_conn() as conn:
        for day, sid in sessions.items():
            rows = list(_rankings(conn, sid))
            ends = {h: rc._td_add(day, h) for h in HORIZONS}
            for key in MODELS:
                ranked = sorted(rows, key=lambda r: (-r[1][key], r[0]))[:5]
                for h, end in ends.items():
                    if rc._open_at(end) <= now:
                        picks[key, h].extend((tk, day, end) for tk, _ in ranked)

    books = rc.Books([], bars_fn or (lambda tk: bars.get(tk, demo=False)))
    if picks:
        books.prefetch(["SPY", *(tk for group in picks.values() for tk, _, _ in group)])
    results = []
    for key in MODELS:
        for h in HORIZONS:
            returns, excess = [], []
            for tk, start, end in picks[key, h]:
                ret = _returns(books.get(tk), start, end)
                spy = _returns(books.get("SPY"), start, end)
                if ret is not None and spy is not None:
                    returns.append(ret)
                    excess.append(ret - spy)
            results.append({
                "key": key, "horizon": h, "n": len(returns), "eligible": len(picks[key, h]),
                "avg_return": round(fmean(returns), 2) if returns else None,
                "avg_excess": round(fmean(excess), 2) if returns else None,
                "win_rate": round(100 * fmean(x > 0 for x in returns), 1) if returns else None,
            })
    return {
        "models": [{"key": k, "label": label, "description": desc} for k, (label, desc) in MODELS.items()],
        "horizons": list(HORIZONS), "results": results, "scans": len(sessions),
        "sessions": [{"id": sid, "day": day.isoformat()} for day, sid in sessions.items()],
        "note": ("First live scan per next market open, last 60 sessions. Top five priced names per model. "
                 "Gross open-to-open price returns with matching SPY prices. Wins are positive returns. "
                 "Overlapping windows can repeat names. Missing prices are excluded. Demo scans never count."),
    }
