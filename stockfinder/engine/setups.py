"""Signal history: the same tickers' past scans, and "what happened after setups
that looked like this one".

Live mode reads the signals table and skips scans made with demo data. Demo
mode builds a made-up history in memory (`demo_history`), which is never stored.
"""
from __future__ import annotations

import json
import math
import random
import statistics
import threading
import zlib
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any, Callable, Iterable

from .. import db
from . import explain
from .explain import COMPONENTS, NOT_DEMO

HORIZONS = (5, 10, 20)
MIN_AGE_DAYS = 10           # trading days
MIN_N = 12                  # under this no averages are shown
MAX_NEIGHBOURS = 28         # also bounds how many tickers need price bars
MAX_DISTANCE = 15.0         # score-weighted RMS gap, in component points (0-100)
LOOKBACK_DAYS = 350

_memo: dict[str, Any] = {}
_lock = threading.Lock()


def _parse(ts: Any) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ------------------------------------------------------------ demo history ---
def demo_history(rows: list[dict], sessions: int = 230, now: datetime | None = None) -> list[dict]:
    """One made-up scan per past session for each ticker, drifting toward what the
    row says today. Prices come from the demo bars; the rest is seeded noise."""
    from . import bars, scoring
    from ..sources.market import momentum_score
    today = (now or datetime.now(timezone.utc)).date().isoformat()
    names = sorted((r for r in rows if r.get("ticker")), key=lambda r: r["ticker"])
    key = f"{today}|{sessions}|" + ",".join(f"{r['ticker']}:{r.get('mentions')}:{r.get('score')}" for r in names)
    with _lock:
        if _memo.get("demo_key") == key:
            return _memo["demo"]
    per: dict[str, list[dict]] = {}
    for r in names:
        tk = r["ticker"]
        b = [x for x in bars.get(tk, "2y", demo=True) if x["t"] < today]
        if len(b) < 90:
            continue
        rng = random.Random(zlib.crc32(("hist" + tk).encode()))
        n = min(sessions, len(b) - 64)
        m_now = max(2.0, float(r.get("mentions") or 2))
        base = m_now * rng.uniform(0.45, 1.1)
        s0, n0, k0 = (float(r.get(k) or 0) for k in ("social_sentiment", "news_sentiment", "smart_money"))
        x = s = w = k = 0.0
        out = []
        for i in range(n):
            j = len(b) - n + i
            near = max(0.0, 1 - (n - 1 - i) / 8)          # the last sessions lean toward today's reading
            x = 0.82 * x + rng.gauss(0, 0.34)
            s, w, k = 0.85 * s + rng.gauss(0, 0.13), 0.7 * w + rng.gauss(0, 0.12), 0.93 * k + rng.gauss(0, 0.07)
            c = [y["c"] for y in b[:j + 1]]
            q = {f"chg_{lab}": (c[-1] / c[-1 - d] - 1) * 100 for lab, d in (("5d", 5), ("1mo", 21), ("3mo", 63))}
            level = base * math.exp(x) * (1 - near * 0.6) + m_now * near * 0.6 * rng.uniform(0.7, 1.1)
            clip = lambda v: max(-1.0, min(1.0, v))  # noqa: E731
            out.append({"ticker": tk, "day": b[j]["t"], "price": c[-1], "mentions": max(1, round(level)),
                        "social_sentiment": round(clip(s0 * 0.6 + s), 3), "news_sentiment": round(clip(n0 * 0.6 + w), 3),
                        "smart_money": round(clip(k0 * 0.6 + k), 3), "momentum": round(momentum_score(q), 3)})
        per[tk] = out
    loud: dict[str, int] = {}
    for hist in per.values():
        for h in hist:
            loud[h["day"]] = max(loud.get(h["day"], 0), h["mentions"])
    out = []
    for tk, hist in per.items():
        prior = 0
        for h in hist:
            sc = scoring.composite_score(mentions=h["mentions"], max_mentions=loud[h["day"]], prior_mentions=prior,
                                         social_sentiment=h["social_sentiment"], news_sentiment=h["news_sentiment"],
                                         momentum=h["momentum"], smart_money=h["smart_money"])
            when = datetime.combine(date.fromisoformat(h["day"]), dtime(18, 0), tzinfo=timezone.utc)
            out.append({**h, "prior_mentions": prior, "score": sc["score"], "components": sc["components"],
                        "rating": scoring.rating(sc["score"]), "ran_at": when.isoformat(), "demo": True})
            prior = h["mentions"]
    out.sort(key=lambda h: (h["ran_at"], h["ticker"]))
    with _lock:
        _memo.update(demo_key=key, demo=out)
    return out


def demo_previous(row: dict, rows: list[dict]) -> dict | None:
    past = [h for h in demo_history(rows) if h["ticker"] == row.get("ticker")]
    return {**past[-1], "_ran_at": past[-1]["ran_at"]} if past else None


# ------------------------------------------------------------ live history ---
def weekly_setups(since_days: int = LOOKBACK_DAYS, now: datetime | None = None) -> list[dict]:
    """The first priced signal per ticker per calendar week. Taking the first one,
    not the best match, keeps the pick independent of what happened next."""
    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(days=since_days)).isoformat()
    with db.get_conn() as conn:
        rows = conn.execute(
            f"""SELECT g.ticker, g.ran_at, g.score, g.rating, g.price,
                       CASE WHEN json_valid(g.detail) THEN json_extract(g.detail, '$.components') END AS comp
                FROM signals g WHERE g.id IN (
                  SELECT MIN(g.id) FROM signals g JOIN scans s ON s.id = g.scan_id
                  WHERE g.ran_at >= ? AND g.price > 0 AND s.kind='full' AND {NOT_DEMO}
                  GROUP BY g.ticker, CAST((julianday(g.ran_at) + 0.5) / 7 AS INTEGER))""", (since,)).fetchall()
    out = []
    for r in rows:
        try:
            comp = json.loads(r["comp"] or "null")
        except ValueError:
            continue
        if isinstance(comp, dict):
            out.append({"ticker": r["ticker"], "ran_at": r["ran_at"], "score": r["score"], "rating": r["rating"],
                        "price": r["price"], "components": comp})
    return out


def _weekly(hist: Iterable[dict]) -> list[dict]:
    seen, out = set(), []
    for h in hist:                              # already oldest first
        wk = (h["ticker"], date.fromisoformat(h["ran_at"][:10]).toordinal() // 7)
        if wk not in seen:
            seen.add(wk)
            out.append(h)
    return out


# -------------------------------------------------------------- similarity ---
def distance(a: dict[str, float], b: dict[str, float], weights: dict[str, float]) -> float | None:
    """Score-weighted RMS difference between two component profiles, in points of 100.
    A component worth 25% of the score counts 2.5 times one worth 10%."""
    num = den = 0.0
    for k in COMPONENTS:
        w = max(0.0, float(weights.get(k) or 0))
        x, y = explain._num(a.get(k)), explain._num(b.get(k))
        if k == "smart_money":                  # added later; 0.5 is its "nothing seen" value
            x, y = 0.5 if x is None else x, 0.5 if y is None else y
        if x is None or y is None:
            return None
        num += w * (x - y) ** 2
        den += w
    return math.sqrt(num / den) * 100 if den else None


def old_enough(ran_at: datetime, now: datetime, days: int = MIN_AGE_DAYS) -> bool:
    from . import market_calendar as mc
    d, end = mc.to_et(ran_at).date(), mc.to_et(now).date()
    for _ in range(days):
        d = mc.next_trading_day(d)
        if d > end:
            return False
    return True


def nearest(row: dict, setups: list[dict], now: datetime, weights: dict[str, float],
            k: int = MAX_NEIGHBOURS, max_distance: float = MAX_DISTANCE) -> list[dict]:
    comps = explain.components_of(row)
    out = []
    for s in setups:
        dt = _parse(s["ran_at"])
        if not dt or not old_enough(dt, now):
            continue
        d = distance(comps, s["components"], weights)
        if d is not None and d <= max_distance:
            out.append({**s, "distance": round(d, 1), "_dt": dt})
    out.sort(key=lambda s: (s["distance"], s["ran_at"]))
    return out[:k]


def _summary(xs: list[float]) -> dict:
    q = statistics.quantiles(xs, n=4, method="inclusive") if len(xs) >= 2 else [xs[0]] * 3
    return {"mean": round(statistics.fmean(xs), 2), "median": round(statistics.median(xs), 2),
            "p25": round(q[0], 2), "p75": round(q[2], 2), "worst": round(min(xs), 2), "best": round(max(xs), 2),
            "up": round(sum(x > 0 for x in xs) / len(xs) * 100)}


def outcomes(hits: list[dict], bars_fn: Callable[[str], list[dict]], now: datetime) -> dict:
    """Forward returns after each past setup, priced by the same rules as the
    report card (after-hours scans enter at the next open, SPY at the same moment)."""
    from . import report_card as rc
    books = rc.Books([{**h, "price": h["price"]} for h in hits], bars_fn)
    books.prefetch([*dict.fromkeys(h["ticker"] for h in hits), "SPY"])
    spy = books.get("SPY")
    rows, table = [], []
    for h in hits:
        item = {"ticker": h["ticker"], "at": h["ran_at"], "score": h["score"], "rating": h.get("rating"), "distance": h["distance"]}
        for d in HORIZONS:
            st, info = rc.price_call(h["_dt"], float(h["price"]), books.get(h["ticker"]), spy, d, now)
            ok = st == "ok"
            item[f"r{d}"] = round(info["return_pct"], 2) if ok else None
            item[f"x{d}"] = round(info["return_pct"] - info["spy_pct"], 2) if ok and info["spy_pct"] is not None else None
        rows.append(item)
    for d in HORIZONS:
        ret = [r[f"r{d}"] for r in rows if r[f"r{d}"] is not None]
        ex = [(r[f"x{d}"], r["at"], r["ticker"]) for r in rows if r[f"x{d}"] is not None]
        xs = [e[0] for e in ex]
        weeks = [rc._week(_parse(e[1])) for e in ex]
        out: dict[str, Any] = {"days": d, "n": len(ret), "n_spy": len(xs), "weeks": len(set(weeks)),
                               "tickers": len({e[2] for e in ex}), "enough": len(xs) >= MIN_N, "ret": None, "excess": None, "ci": None}
        if out["enough"]:
            ci = rc.bootstrap_ci(xs, groups=weeks)
            out.update(ret=_summary(ret), excess=_summary(xs), ci=[round(ci[0], 2), round(ci[1], 2)] if ci else None)
        table.append(out)
    return {"horizons": table, "examples": rows}


def similar(row: dict, rows: list[dict], demo: bool, now: datetime | None = None,
            bars_fn: Callable[[str], list[dict]] | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    if not explain.components_of(row):
        return {"ok": False, "demo": demo, "reason": "This row has no component scores to compare."}
    if bars_fn is None:
        from . import bars
        bars_fn = lambda tk: bars.get(tk, "1y", demo=demo)  # noqa: E731
    pool = _weekly(demo_history(rows, now=now)) if demo else weekly_setups(now=now)
    aged = [s for s in pool if (dt := _parse(s["ran_at"])) and old_enough(dt, now)]
    weights, _ = explain.weights_for(row)
    hits = nearest(row, aged, now, weights)
    base = {"demo": demo, "pool": len(aged), "min_n": MIN_N, "max_distance": MAX_DISTANCE, "n": len(hits),
            "horizons": [], "examples": []}
    if not hits:
        why = ("No stored signals are old enough yet. Setups need at least "
               f"{MIN_AGE_DAYS} trading days behind them." if not aged else
               f"None of the {len(aged)} past setups look like this one (within {MAX_DISTANCE:.0f} points).")
        return {**base, "ok": False, "reason": why}
    return {**base, "ok": True, **outcomes(hits, bars_fn, now)}
