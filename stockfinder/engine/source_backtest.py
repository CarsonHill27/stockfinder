"""Source backtests: which data sources actually predict returns?

The weight tuner asks "which *score component* predicts returns". This asks the
question your Apify bill cares about: when a ticker shows up on **X**, or
**TikTok**, or with **unusual options flow**, does it do better afterwards than
the tickers that didn't?

Method, per source:
  1. Take every past signal old enough to judge (same spacing rules as the
     tuner, so one trending week can't contribute 20 near-identical rows).
  2. Only use signals from scans where that source *was actually running*:
     a ticker can't be "absent from TikTok" in a scan from before TikTok existed.
  3. Split into "seen on source" vs "not seen", compare forward returns.
     The gap between them is the source's **edge**. Comparing against tickers
     from the *same scans* cancels most of the market's overall up/down move.
  4. Report a t-statistic for the gap so a 3-observation fluke isn't mistaken
     for a discovery, plus a rank correlation of *how much* it was mentioned vs
     return (does more chatter mean more upside, or a top?).

Returns are clipped to [-90%, +300%] so a single meme rocket can't carry a verdict.
"""
from __future__ import annotations

import json
import math
import statistics
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from .. import db
from .report_card import real_only
from .tuning import spearman

# key -> (label, how to read "present" and "intensity" from a stored signal)
SOURCES: dict[str, dict[str, Any]] = {
    "reddit":     {"label": "Reddit", "field": None, "intensity": lambda d: (d.get("serious_mentions") or 0) + (d.get("degen_mentions") or 0)},
    "apewisdom":  {"label": "ApeWisdom", "field": "ape_mentions", "intensity": lambda d: d.get("ape_mentions") or 0},
    "stocktwits": {"label": "StockTwits", "field": "stocktwits_mentions", "intensity": lambda d: d.get("stocktwits_mentions") or 0},
    "news":       {"label": "News", "field": "news_mentions", "intensity": lambda d: d.get("news_mentions") or 0},
    "x":          {"label": "X / Twitter", "field": "x_mentions", "intensity": lambda d: d.get("x_mentions") or 0, "apify_job": "x_cashtags"},
    "tiktok":     {"label": "TikTok", "field": "tiktok_mentions", "intensity": lambda d: d.get("tiktok_mentions") or 0, "apify_job": "tiktok_stocks"},
    "youtube":    {"label": "YouTube", "field": "youtube_mentions", "intensity": lambda d: d.get("youtube_mentions") or 0, "apify_job": "youtube_stocks"},
    "smart_buy":  {"label": "Smart money bullish", "field": "smart_money", "intensity": lambda d: max(0.0, d.get("smart_money") or 0)},
    "options":    {"label": "Unusual options", "field": "options", "intensity": lambda d: ((d.get("options") or {}).get("unusual_count") or 0)},
    "spike":      {"label": "Mention spike", "field": "velocity_spike", "intensity": lambda d: 1 if d.get("velocity_spike") else 0},
    "degen":      {"label": "Flagged degen", "field": "is_degen", "intensity": lambda d: 1 if d.get("is_degen") else 0},
}
MIN_PRESENT = 10        # below this we don't even estimate
USABLE_AT = 30          # from here a verdict is worth reading
CLIP = (-90.0, 300.0)


def _parse(ts: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(ts)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def collect(min_age_hours: float = 12.0, spacing_days: float = 3.0) -> list[dict[str, Any]]:
    """One row per (ticker, ~spacing window) with the stored signal detail."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=min_age_hours)
    with db.get_conn() as conn:
        rows = conn.execute(
            f"""SELECT scan_id, ran_at, ticker, price, detail FROM signals
               WHERE price IS NOT NULL AND price > 0 AND detail IS NOT NULL {real_only()}
               ORDER BY id ASC""").fetchall()
    kept: dict[str, list[datetime]] = {}
    out = []
    for r in rows:
        ts = _parse(r["ran_at"])
        if not ts or ts > cutoff:
            continue
        seen = kept.setdefault(r["ticker"], [])
        if any(abs((ts - s).total_seconds()) < spacing_days * 86400 for s in seen):
            continue
        try:
            d = json.loads(r["detail"])
        except Exception:
            continue
        seen.append(ts)
        out.append({"scan_id": r["scan_id"], "ticker": r["ticker"], "dt": ts,
                    "price_then": float(r["price"]), "d": d})
    return out


def _scan_has_source(rows: list[dict]) -> dict[int, set[str]]:
    """Which sources were *live* in each scan: present in any row of that scan."""
    live: dict[int, set[str]] = {}
    for o in rows:
        s = live.setdefault(o["scan_id"], set())
        d = o["d"]
        for key, spec in SOURCES.items():
            f = spec["field"]
            if f is None or f in d:
                if spec["intensity"](d):
                    s.add(key)
    return live


def _summ(xs: list[float]) -> dict[str, Any]:
    if not xs:
        return {"n": 0}
    return {"n": len(xs), "avg": round(statistics.fmean(xs), 2),
            "median": round(statistics.median(xs), 2),
            "win_rate": round(100 * sum(1 for x in xs if x > 0) / len(xs), 1)}


def _tstat(a: list[float], b: list[float]) -> float:
    if len(a) < 2 or len(b) < 2:
        return 0.0
    va, vb = statistics.variance(a), statistics.variance(b)
    se = math.sqrt(va / len(a) + vb / len(b))
    return 0.0 if se == 0 else (statistics.fmean(a) - statistics.fmean(b)) / se


def analyse_rows(rows: list[dict], prices_now: dict[str, float]) -> dict[str, Any]:
    """Pure function over prepared rows (testable without network)."""
    for o in rows:
        now = prices_now.get(o["ticker"])
        o["ret"] = None if not now else max(CLIP[0], min(CLIP[1], (now / o["price_then"] - 1) * 100))
    rows = [o for o in rows if o["ret"] is not None]
    live = _scan_has_source(rows)
    base = _summ([o["ret"] for o in rows])
    results = []
    for key, spec in SOURCES.items():
        eligible = [o for o in rows if key in live.get(o["scan_id"], set())]
        present = [o for o in eligible if spec["intensity"](o["d"])]
        absent = [o for o in eligible if not spec["intensity"](o["d"])]
        pr, ab = [o["ret"] for o in present], [o["ret"] for o in absent]
        res: dict[str, Any] = {"key": key, "label": spec["label"],
                               "apify_job": spec.get("apify_job"),
                               "present": _summ(pr), "absent": _summ(ab)}
        if len(pr) >= MIN_PRESENT and len(ab) >= MIN_PRESENT:
            edge = statistics.fmean(pr) - statistics.fmean(ab)
            t = _tstat(pr, ab)
            res.update(edge=round(edge, 2), t=round(t, 2),
                       intensity_corr=round(spearman([spec["intensity"](o["d"]) for o in present], pr), 3)
                       if len(present) >= MIN_PRESENT else None)
            if len(pr) < USABLE_AT:
                res["verdict"] = "early"
            elif t >= 2:
                res["verdict"] = "predictive"
            elif t >= 1:
                res["verdict"] = "promising"
            elif t <= -2:
                res["verdict"] = "contrarian"
            elif t <= -1:
                res["verdict"] = "weak"
            else:
                res["verdict"] = "noise"
        else:
            res["verdict"] = "not enough data"
            res["need"] = max(0, MIN_PRESENT - len(pr))
        results.append(res)
    order = {"predictive": 0, "promising": 1, "contrarian": 2, "early": 3, "noise": 4,
             "weak": 5, "not enough data": 6}
    results.sort(key=lambda r: (order.get(r["verdict"], 9), -(r.get("t") or 0)))
    oldest = min((o["dt"] for o in rows), default=None)
    return {"baseline": base, "sources": results, "observations": len(rows),
            "since": oldest.isoformat() if oldest else None}


def analyse(quote_fn: Callable[[str], dict | None], min_age_hours: float = 12.0) -> dict[str, Any]:
    rows = collect(min_age_hours)
    if not rows:
        return {"baseline": {"n": 0}, "sources": [], "observations": 0,
                "note": "No signals old enough to judge yet. Results start appearing "
                        f"{int(min_age_hours)}h after your first scans and get trustworthy "
                        f"after a few weeks of scanning."}
    tickers = sorted({o["ticker"] for o in rows})
    with ThreadPoolExecutor(max_workers=8) as pool:
        quotes = dict(zip(tickers, pool.map(lambda t: quote_fn(t) or {}, tickers)))
    prices = {t: q.get("price") for t, q in quotes.items() if q.get("price")}
    return analyse_rows(rows, prices)
