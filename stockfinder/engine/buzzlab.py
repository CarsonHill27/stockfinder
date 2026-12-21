"""Social buzz in depth: attention over time, buzz against price, where the talk
comes from; and for degen plays, what the risk score is made of, how easily a
position could be sold, and how past spikes in the same names ended.

Mention counts depend on how deep a scan went, so scans are compared by share
of chatter (a ticker's mentions ÷ all mentions in that scan), not raw counts.
"""
from __future__ import annotations

import math
import statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable

from .. import db
from ..config import CONFIG
from . import setups
from .explain import NOT_DEMO, _num

HISTORY_DAYS = 45
RECENT, BASE = 3, 10            # sessions: the last 3 against the 10 before them
MIN_BASE = 4
PLATFORMS = (("serious", "Investing subs", "serious_mentions"), ("degen", "Degen subs", "degen_mentions"),
             ("stocktwits", "StockTwits", "stocktwits_mentions"), ("x", "X", "x_mentions"),
             ("tiktok", "TikTok", "tiktok_mentions"), ("youtube", "YouTube", "youtube_mentions"),
             ("news", "News", "news_mentions"))


# ---------------------------------------------------------- mention history ---
def daily_history(tickers: Iterable[str], now: datetime | None = None, days: int = HISTORY_DAYS) -> dict[str, list[dict]]:
    """{ticker: [{day, mentions, share, price}]}: the last scan of each US trading date."""
    from . import market_calendar as mc
    want = set(tickers)
    since = ((now or datetime.now(timezone.utc)) - timedelta(days=days)).isoformat()
    with db.get_conn() as conn:
        rows = conn.execute(
            f"""SELECT g.scan_id, g.ran_at, g.ticker, g.mentions, g.price FROM signals g JOIN scans s ON s.id = g.scan_id
                WHERE g.ran_at >= ? AND s.kind='full' AND {NOT_DEMO} ORDER BY g.id""", (since,)).fetchall()
    last: dict[str, int] = {}                   # day -> its last scan
    total: dict[int, float] = defaultdict(float)
    day_of: dict[int, str] = {}
    for r in rows:
        sid = r["scan_id"]
        if sid not in day_of:
            dt = setups._parse(r["ran_at"])
            if not dt:
                continue
            day_of[sid] = mc.to_et(dt).date().isoformat()
        last[day_of[sid]] = sid
        total[sid] += r["mentions"] or 0
    keep = set(last.values())
    out: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        sid = r["scan_id"]
        if sid in keep and r["ticker"] in want:
            out[r["ticker"]].append({"day": day_of[sid], "mentions": r["mentions"] or 0, "price": r["price"],
                                     "share": (r["mentions"] or 0) / total[sid] * 100 if total[sid] else 0.0})
    days_all = sorted(last)
    return {t: _fill(h, days_all) for t, h in out.items()}


def _fill(hist: list[dict], days: list[str]) -> list[dict]:
    """A day the ticker is absent from a scan is a day nobody mentioned it: zero, not a gap."""
    by = {h["day"]: h for h in hist}
    return [by.get(d) or {"day": d, "mentions": 0, "share": 0.0, "price": None} for d in days if d >= hist[0]["day"]]


def demo_daily(rows: list[dict], now: datetime | None = None, sessions: int = 30) -> dict[str, list[dict]]:
    hist = setups.demo_history(rows, now=now)
    days = sorted({h["day"] for h in hist})[-sessions:]
    total: dict[str, float] = defaultdict(float)
    for h in hist:
        total[h["day"]] += h["mentions"]
    out: dict[str, list[dict]] = defaultdict(list)
    for h in hist:
        if h["day"] in days:
            out[h["ticker"]].append({"day": h["day"], "mentions": h["mentions"], "price": h["price"],
                                     "share": h["mentions"] / total[h["day"]] * 100})
    # today's scan is real demo output, so the line ends where the rest of the page says it does
    tot = sum(r.get("mentions") or 0 for r in rows)
    today = (now or datetime.now(timezone.utc)).date().isoformat()
    for r in rows:
        if r["ticker"] in out and tot:
            out[r["ticker"]].append({"day": today, "mentions": r.get("mentions") or 0, "price": r.get("price"),
                                     "share": (r.get("mentions") or 0) / tot * 100})
    return dict(out)


# --------------------------------------------------------------- divergence ---
def divergence(hist: list[dict], vol_annual: float | None = None) -> dict | None:
    """Attention now against its own recent normal, next to the price move over
    the same stretch. The price move is judged in units of the stock's usual
    wiggle, so "flat" means the same for KO and for GME."""
    if len(hist) < RECENT + MIN_BASE:
        return None
    recent, base = hist[-RECENT:], hist[-RECENT - BASE:-RECENT]
    a, b = statistics.fmean(h["share"] for h in recent), statistics.fmean(h["share"] for h in base)
    if a <= 0 and b <= 0:
        return None
    # half a tenth of a percent on both sides keeps a jump from ~zero finite
    ratio = (a + 0.05) / (b + 0.05)
    p1 = next((h["price"] for h in reversed(recent) if h["price"]), None)
    start = next((h for h in reversed(base) if h["price"]), None)
    move = z = None
    if p1 and start:
        move = (p1 / start["price"] - 1) * 100
        span = max(1, sum(1 for h in hist if h["day"] > start["day"]))
        z = move / (max(5.0, _num(vol_annual) or 40.0) / math.sqrt(252) * math.sqrt(span))
    kind = "steady"
    if z is not None:
        if ratio >= 1.4:
            kind = "loud_flat" if abs(z) < 0.75 else "loud_up" if z > 0 else "loud_down"
        elif ratio <= 0.7:
            kind = "quiet_up" if z >= 0.75 else "quiet_down" if z <= -0.75 else "fading"
    elif ratio >= 1.4:
        kind = "loud"
    return {"share_now": round(a, 2), "share_base": round(b, 2), "ratio": round(ratio, 2), "log2": round(math.log2(ratio), 2),
            "price_pct": None if move is None else round(move, 1), "price_z": None if z is None else round(z, 2),
            "kind": kind, "base_n": len(base)}


# ------------------------------------------------------------ where it's from -
def platform_mix(row: dict) -> dict:
    """Mentions split by platform. ApeWisdom counts are folded in scaled down, so
    its part is whatever the other platforms don't explain."""
    parts = [{"key": k, "label": lab, "n": int(_num(row.get(f)) or 0)} for k, lab, f in PLATFORMS]
    total = int(_num(row.get("mentions")) or 0)
    rest = total - sum(p["n"] for p in parts)
    if rest > 0:
        parts.append({"key": "ape", "label": "ApeWisdom (scaled)" if row.get("ape_mentions") else "Other", "n": rest})
    parts = [p for p in parts if p["n"] > 0]
    s = sum(p["n"] for p in parts)
    for p in parts:
        p["pct"] = round(p["n"] / s * 100, 1)
    hhi = sum((p["n"] / s) ** 2 for p in parts) if s else None
    return {"parts": sorted(parts, key=lambda p: -p["n"]), "total": s,
            "effective": round(1 / hhi, 1) if hhi else None}


def concentration(row: dict) -> dict:
    """Is one community behind this? Exact when only one subreddit was seen;
    otherwise an estimate from the few sample posts kept with each row."""
    subs = [x for x in row.get("subs") or [] if x]
    reddit = int((_num(row.get("serious_mentions")) or 0) + (_num(row.get("degen_mentions")) or 0))
    out: dict[str, Any] = {"subs": len(subs), "reddit": reddit, "top": None, "top_pct": None, "n": 0, "basis": None, "one_source": False}
    if not subs or not reddit:
        return out
    if len(subs) == 1:
        out.update(top=subs[0], top_pct=100, n=reddit, basis="all")
    else:
        got = [p.get("sub") for p in row.get("sample_posts") or [] if p.get("sub") in subs]
        if len(got) >= 4:
            top = max(sorted(set(got)), key=got.count)
            out.update(top=top, top_pct=round(got.count(top) / len(got) * 100), n=len(got), basis="sample")
    mix = platform_mix(row)
    reddit_share = reddit / mix["total"] if mix["total"] else 0
    out["one_source"] = bool(out["top_pct"] and out["top_pct"] >= 70 and reddit_share >= 0.7 and reddit >= 4)
    return out


def dispersion(row: dict) -> dict:
    """How much the crowd disagrees: spread of sentiment across the sample posts,
    plus StockTwits' own bull/bear tags."""
    from ..nlp import sentiment
    xs = [sentiment.score_text(p.get("title") or "") for p in row.get("sample_posts") or [] if p.get("title")]
    bull, bear = int(_num(row.get("explicit_bull")) or 0), int(_num(row.get("explicit_bear")) or 0)
    out: dict[str, Any] = {"n": len(xs), "sd": None, "bull": None, "bear": None, "tags": bull + bear,
                           "tag_bull_pct": round(bull / (bull + bear) * 100) if bull + bear else None, "label": None}
    if len(xs) >= 4:
        sd = statistics.pstdev(xs)
        out.update(sd=round(sd, 2), bull=sum(x > 0.05 for x in xs), bear=sum(x < -0.05 for x in xs),
                   label="Split" if sd >= 0.5 else "Mixed" if sd >= 0.3 else "One-sided")
    return out


def buzz(rows: list[dict], demo: bool, now: datetime | None = None, limit: int = 40) -> dict:
    top = sorted((r for r in rows if (r.get("mentions") or 0) > 0), key=lambda r: -r["mentions"])[:limit]
    hist = demo_daily(rows, now) if demo else daily_history([r["ticker"] for r in top], now)
    items, totals = [], defaultdict(int)
    for r in rows:
        for p in platform_mix(r)["parts"]:
            totals[(p["key"], p["label"])] += p["n"]
    for r in top:
        h = hist.get(r["ticker"]) or []
        items.append({"ticker": r["ticker"], "name": r.get("name"), "is_degen": bool(r.get("is_degen")), "mentions": r["mentions"],
                      "sentiment": r.get("social_sentiment"), "price": r.get("price"), "day": r.get("day_change_pct"),
                      "mix": platform_mix(r), "conc": concentration(r), "disp": dispersion(r),
                      "div": divergence(h, (r.get("tech") or {}).get("vol30")),
                      "hist": [{"day": x["day"], "mentions": x["mentions"], "share": round(x["share"], 2), "price": x["price"]} for x in h[-30:]]})
    days = max((len(i["hist"]) for i in items), default=0)
    return {"demo": demo, "items": items, "days": days, "need_days": RECENT + MIN_BASE,
            "platforms": sorted(({"key": k, "label": lab, "n": n} for (k, lab), n in totals.items()), key=lambda p: -p["n"])}


# =================================================================== degen ===
_FACTORS = (
    ("price", "Low share price", ("price",)), ("market_cap", "Tiny company", ("market_cap",)),
    ("float", "Low float", ("shares_float",)), ("volume", "Volume spike", ("rel_volume",)),
    ("run", "Big recent move", ("chg_1mo",)), ("crowd", "Crowd turning bearish", ("social_sentiment",)),
    ("short", "Heavy short interest", ("short_pct_float",)), ("dilution", "Share dilution filing", ("dilution_risk",)))


def risk_anatomy(row: dict) -> dict:
    """Points each factor adds to the risk score. Factors are independent in
    degen.risk_score, so running it with one factor at a time gives exact shares
    without keeping a second copy of the rules here."""
    from . import degen
    blank = dict(price=None, market_cap=None, shares_float=None, rel_volume=None, chg_1mo=None,
                 social_sentiment=0.0, short_pct_float=None, dilution_risk=False)
    base = degen.risk_score(**blank)["risk_score"]
    parts, clear, unknown = [], [], []
    for key, label, args in _FACTORS:
        vals = {a: row.get(a) for a in args}
        if vals.get("social_sentiment", 0) is None:
            vals["social_sentiment"] = 0.0
        if any(v is None for v in vals.values()):
            unknown.append({"key": key, "label": label})
            continue
        r = degen.risk_score(**{**blank, **vals})
        pts = r["risk_score"] - base
        if pts:
            parts.append({"key": key, "label": label, "points": round(pts), "reason": (r["risk_reasons"] or [""])[0]})
        else:
            clear.append({"key": key, "label": label})
    parts.sort(key=lambda p: -p["points"])
    raw = base + sum(p["points"] for p in parts)
    return {"base": round(base), "parts": parts, "raw": round(raw), "score": round(min(100, max(0, raw))),
            "clamped": raw > 100, "clear": clear, "unknown": unknown, "stored": row.get("risk_score")}


def liquidity(bars: list[dict], shares_float: float | None) -> dict | None:
    """How fast shares change hands and how much money trades on a normal day.
    The median day is used so one spike doesn't make a thin stock look deep."""
    b = [x for x in bars[-20:] if x.get("c")]
    if len(b) < 10:
        return None
    dv = [x["c"] * (x.get("v") or 0) for x in b]
    fl = _num(shares_float)
    rot = [(x.get("v") or 0) / fl * 100 for x in b] if fl and fl > 0 else None
    return {"dollar_vol": round(statistics.median(dv)), "dollar_vol_low": round(min(dv)), "dollar_vol_last": round(dv[-1]),
            "rotation_last": round(rot[-1], 2) if rot else None, "rotation_avg": round(statistics.fmean(rot), 2) if rot else None,
            "rotation_5d": round(sum(rot[-5:]), 1) if rot else None, "days": len(b), "as_of": b[-1]["t"]}


def spike_events(bars: list[dict], threshold: float = 30.0, window: int = 20) -> list[dict]:
    """Each time the close jumped at least `threshold` % within three sessions, and
    what followed. After an event the scan skips `window` bars, so one mania isn't
    counted several times."""
    c = [x["c"] for x in bars]
    out, i = [], 1
    while i < len(c):
        lows = [c[i - k] for k in (1, 2, 3) if i - k >= 0]
        base = min(lows)
        gain = (c[i] / base - 1) * 100 if base else 0
        if gain < threshold:
            i += 1
            continue
        after = c[i + 1:i + 1 + window]
        ev: dict[str, Any] = {"day": bars[i]["t"], "gain": round(gain, 1), "complete": len(after) >= window}
        for d in (1, 5, 20):
            ev[f"r{d}"] = round((c[i + d] / c[i] - 1) * 100, 1) if i + d < len(c) else None
        if after:
            ev["max_up"] = round((max(after) / c[i] - 1) * 100, 1)
            ev["max_down"] = round((min(after) / c[i] - 1) * 100, 1)
            ev["round_trip"] = min(after) <= base
        out.append(ev)
        i += window + 1
    return out


def fade_stats(events: list[dict]) -> dict:
    out: dict[str, Any] = {"n": len(events)}
    for d in (1, 5, 20):
        xs = [e[f"r{d}"] for e in events if e.get(f"r{d}") is not None]
        out[f"d{d}"] = {"n": len(xs), "median": round(statistics.median(xs), 1), "down": round(sum(x < 0 for x in xs) / len(xs) * 100)} \
            if xs else {"n": 0, "median": None, "down": None}
    done = [e for e in events if e["complete"]]
    out["done"] = len(done)
    out["round_trip"] = round(sum(e["round_trip"] for e in done) / len(done) * 100) if done else None
    out["max_down"] = round(statistics.median(e["max_down"] for e in done), 1) if done else None
    out["max_up"] = round(statistics.median(e["max_up"] for e in done), 1) if done else None
    return out


THRESHOLDS = (30, 20, 10)
MIN_EVENTS = 8              # pooled spikes needed before medians are shown
MAX_DEGEN = 25


def degen_lab(rows: list[dict], demo: bool, bars_fn: Callable[[list[str]], dict[str, list[dict]]] | None = None) -> dict:
    names = sorted((r for r in rows if r.get("is_degen")), key=lambda r: -(r.get("mentions") or 0))
    if bars_fn is None:
        from . import bars
        bars_fn = lambda tks: bars.many(tks, "2y", demo=demo)  # noqa: E731
    got = bars_fn([r["ticker"] for r in names[:MAX_DEGEN]]) if names else {}
    items, pooled = {}, {t: [] for t in THRESHOLDS}
    for r in names:
        b = got.get(r["ticker"]) or []
        ev = {t: spike_events(b, t) for t in THRESHOLDS}
        for t in THRESHOLDS:
            pooled[t] += ev[t]
        items[r["ticker"]] = {"anatomy": risk_anatomy(r), "liquidity": liquidity(b, r.get("shares_float")), "bars": len(b),
                              "spikes": {str(t): {**fade_stats(ev[t]), "last": ev[t][-3:][::-1]} for t in THRESHOLDS}}
    return {"demo": demo, "items": items, "pooled": {str(t): fade_stats(v) for t, v in pooled.items()}, "min_events": MIN_EVENTS,
            "names": sum(1 for t in items.values() if t["bars"]), "skipped": max(0, len(names) - MAX_DEGEN),
            "cap_pct": CONFIG["degen"]["max_suggested_pct_of_portfolio"]}
