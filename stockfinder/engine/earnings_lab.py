"""Earnings records: what each past report did to the price, and what usually followed.

Report dates and timing come from SEC 8-K filings (item 2.02 plus the time the
SEC accepted it); EPS surprises come from Nasdaq. With the timing known, the
opening gap and the reaction day can be measured exactly. When it isn't known,
only the wider "close before → close after" move is reported.
"""
from __future__ import annotations

import statistics
from bisect import bisect_left, bisect_right
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any

from .. import db
from ..sources.http import TTLCache
from . import bars as bars_engine
from . import flow

MAX_REPORTS = 12
MIN_DRIFT_N = 10
_hist = TTLCache(12 * 3600)
_nothing = TTLCache(3600)      # names with no measurable reports (funds, foreign filers), so they don't hold up the rest


# ------------------------------------------------------------- price action ---
def reaction(bars: list[dict], spy: list[dict], day: str, when: str) -> dict[str, Any] | None:
    """Gap, reaction-day move, drift afterwards and run-up before one report."""
    days = [b["t"] for b in bars]
    i = bisect_left(days, day)
    if when == "AMC":
        base = i if i < len(days) and days[i] == day else i - 1
        react = base + 1
    elif when == "BMO":
        base, react = i - 1, i
    else:
        base, react = i - 1, bisect_right(days, day)
    if base < 0 or react >= len(days) or (date.fromisoformat(days[react]) - date.fromisoformat(day)).days > 6:
        return None
    c0, c1 = bars[base]["c"], bars[react]["c"]
    if not c0 or not c1:
        return None
    sd, sc = [b["t"] for b in spy], [b["c"] for b in spy]

    def pct(a: float, b: float) -> float:
        return round((b / a - 1) * 100, 2)

    def after(n: int) -> tuple[float | None, float | None]:
        if react + n >= len(bars):
            return None, None                       # the window hasn't finished yet
        raw = pct(c1, bars[react + n]["c"])
        a, b = bisect_right(sd, days[react]) - 1, bisect_right(sd, days[react + n]) - 1
        return raw, round(raw - pct(sc[a], sc[b]), 2) if 0 <= a < b else None
    d5, d5x = after(5)
    d20, d20x = after(20)
    known = when in ("BMO", "AMC")
    return {"date": day, "when": when if known else "", "reaction_day": days[react] if known else None,
            "gap": pct(c0, bars[react]["o"]) if known and bars[react]["o"] else None, "move": pct(c0, c1),
            "drift5": d5, "drift5_x": d5x, "drift20": d20, "drift20_x": d20x,
            "runup10": pct(bars[base - 10]["c"], c0) if base >= 10 and bars[base - 10]["c"] else None}


def merge_reports(filings: list[dict], surprises: list[dict], hint: str = "") -> list[dict]:
    """One row per quarter from the two sources, newest first.

    `hint` is the timing of the upcoming report. Companies rarely change it, so
    it fills in quarters whose timing is unknown, flagged as assumed."""
    out: list[dict] = []
    for f in sorted(filings, key=lambda x: x["date"], reverse=True):
        # a second results 8-K weeks earlier is a pre-announcement, not another quarter
        if out and (date.fromisoformat(out[-1]["date"]) - date.fromisoformat(f["date"])).days < 40:
            continue
        out.append(dict(f))
    for s in surprises:
        d = date.fromisoformat(s["date"])
        near = next((r for r in out if abs((date.fromisoformat(r["date"]) - d).days) <= 5), None)
        if near is None:
            near = {"date": s["date"], "when": ""}
            out.append(near)
        near.update({k: s.get(k) for k in ("eps", "eps_est", "surprise_pct")})
    for r in out:
        if not r.get("when") and hint in ("BMO", "AMC"):
            r.update(when=hint, timing_assumed=True)
    return sorted(out, key=lambda r: r["date"], reverse=True)


def summarise(rows: list[dict]) -> dict[str, Any]:
    """Counts and averages over past reports (newest first)."""
    mv = [r["move"] for r in rows]
    if not mv:
        return {"n": 0}
    eps = [r for r in rows if r.get("surprise_pct") is not None]
    beats, misses = [r for r in eps if r["surprise_pct"] > 0], [r for r in eps if r["surprise_pct"] < 0]
    streak = 0
    for r in eps:
        s = 1 if r["surprise_pct"] > 0 else -1 if r["surprise_pct"] < 0 else 0
        if s == 0 or (streak and (streak > 0) != (s > 0)):
            break
        streak += s
    run = [r["runup10"] for r in rows if r["runup10"] is not None]
    gaps = [r for r in rows if r["gap"] is not None and abs(r["gap"]) >= 0.5]
    return {"n": len(mv), "avg_abs": round(statistics.fmean(map(abs, mv)), 2), "median_abs": round(statistics.median(map(abs, mv)), 2),
            "best": max(mv), "worst": min(mv), "up": sum(m > 0 for m in mv),
            "beats": len(beats), "beat_fell": sum(r["move"] < 0 for r in beats), "misses": len(misses),
            "miss_rose": sum(r["move"] > 0 for r in misses), "streak": streak,
            "gap_n": len(gaps), "gap_held": sum(1 for r in gaps if r["move"] * r["gap"] > 0 and abs(r["move"]) >= abs(r["gap"])),
            "runup": round(statistics.fmean(run), 2) if run else None, "runup_n": len(run), **drift(rows)}


def drift(rows: list[dict]) -> dict[str, Any]:
    """Did the five sessions after the reaction carry on in the same direction? Measured vs SPY."""
    d = [r for r in rows if r.get("drift5_x") is not None and r["move"]]
    if not d:
        return {"drift_n": 0, "drift_same": 0, "drift_avg": None}
    signed = [r["drift5_x"] * (1 if r["move"] > 0 else -1) for r in d]
    return {"drift_n": len(d), "drift_same": sum(x > 0 for x in signed), "drift_avg": round(statistics.fmean(signed), 2)}


def drift_table(rows: list[dict]) -> list[dict]:
    """Season-wide: average reaction and drift, split by the EPS result and the price reaction."""
    out = []
    for label, beat, up in (("Beat, stock rose", True, True), ("Beat, stock fell", True, False),
                            ("Missed, stock rose", False, True), ("Missed, stock fell", False, False)):
        g = [r for r in rows if r.get("surprise_pct") and (r["surprise_pct"] > 0) == beat and r["move"] and (r["move"] > 0) == up]
        dx = [r["drift5_x"] for r in g if r["drift5_x"] is not None]
        sd = statistics.stdev(dx) if len(dx) > 1 else None
        out.append({"label": label, "n": len(g), "move": round(statistics.fmean(r["move"] for r in g), 2) if g else None,
                    "drift_n": len(dx), "drift": round(statistics.fmean(dx), 2) if dx else None,
                    "se": round(sd / len(dx) ** 0.5, 2) if sd is not None else None, "enough": len(dx) >= MIN_DRIFT_N})
    return out


# ------------------------------------------------------------------ loading ---
def _demo() -> bool:
    return bars_engine._demo_mode()


def _key(tk: str, demo: bool) -> str:
    return f"{'demo' if demo else 'live'}:{tk}:{date.today()}"


def history(ticker: str, hint: str = "", demo: bool | None = None) -> list[dict]:
    """Up to twelve measured past reports, newest first."""
    tk, demo = ticker.upper(), _demo() if demo is None else demo
    hit = _hist.get(_key(tk, demo))
    if hit is not None:
        return hit
    if demo:
        from ..seed import demo_flow
        reps, bars = demo_flow.report_history(tk), demo_flow.report_bars(tk) if demo_flow.report_history(tk) else []
    else:
        from ..sources import earnings_moves, sec
        reps = merge_reports(sec.report_dates(tk), earnings_moves.surprises(tk), hint)
        bars = bars_engine.get(tk, "5y", demo=False) if reps else []
    spy = bars_engine.get("SPY", "5y", demo=demo) if bars else []
    out = []
    today = date.today().isoformat()
    for r in reps:
        if len(out) >= MAX_REPORTS:
            break
        x = reaction(bars, spy, r["date"], r.get("when") or "") if r["date"] <= today else None
        if x:
            x.update({k: r.get(k) for k in ("eps", "eps_est", "surprise_pct")}, timing_assumed=bool(r.get("timing_assumed")))
            if demo:
                x["implied"] = r["implied_pct"]
            out.append(x)
    if not out and not demo:
        _nothing.put(_key(tk, demo), True)
        return out
    return _hist.put(_key(tk, demo), out)


def _with_implied(tk: str, rows: list[dict], demo: bool) -> list[dict]:
    """Attach the implied move saved before each report, where the app was running to save it."""
    if demo:
        return rows
    with db.get_conn() as conn:
        saved = {r["report_date"]: r["implied_pct"] for r in conn.execute(
            "SELECT report_date, implied_pct FROM earnings_snapshots WHERE ticker=? AND implied_pct IS NOT NULL", (tk,))}
    def find(day: str) -> float | None:
        d = date.fromisoformat(day)
        return next((v for k, v in saved.items() if abs((date.fromisoformat(k) - d).days) <= 2), None)
    return [{**r, "implied": find(r["date"])} for r in rows]


def _calendar() -> list[dict]:
    try:
        from stockfinder import server
        return server._earnings_cal() or []
    except Exception:
        return []


def _price(tk: str) -> float | None:
    try:
        from stockfinder import server
        px = (server._qfn()(tk) or {}).get("price")
    except Exception:
        px = None
    if px is None:
        b = bars_engine.get(tk)
        px = b[-1]["c"] if b else None
    return flow._num(px)


def _peers(tk: str, day: str, demo: bool) -> tuple[str | None, list[dict]]:
    d = date.fromisoformat(day)
    mon = d - timedelta(days=d.weekday())
    lo, hi = mon.isoformat(), (mon + timedelta(days=6)).isoformat()
    week = sorted((r for r in _calendar() if lo <= (r.get("date") or "") <= hi), key=lambda r: -(r.get("market_cap") or 0))
    # looking up sectors costs a request each, so only the week's biggest names are asked about
    sectors = flow._sectors([tk, *(r["ticker"] for r in week)], demo)
    if not demo:
        sectors.update(flow._sectors([tk, *(r["ticker"] for r in week[:15])], False, lookup=True))
    mine = sectors.get(tk)
    return mine, [{k: r.get(k) for k in ("ticker", "name", "date", "when", "market_cap")} for r in week
                  if mine and sectors.get(r["ticker"]) == mine and r["ticker"] != tk][:10]


def dossier(ticker: str, day: str | None = None, when: str = "") -> dict[str, Any]:
    """Everything about one company's earnings behaviour, and what this report means for your position."""
    tk, demo = ticker.upper(), _demo()
    nxt = next((r for r in _calendar() if r["ticker"] == tk), None)
    day, when = day or (nxt or {}).get("date"), when or (nxt or {}).get("when") or ""
    rows = _with_implied(tk, history(tk, when, demo), demo)
    imp = None
    if day and day >= date.today().isoformat():
        if demo:
            from ..seed import demo_flow
            m = demo_flow.calendar_move({"ticker": tk, "date": day, "when": when})
            imp = {"implied_move_pct": m["implied_move_pct"], "expiry": m["expiry"], "straddle": m["straddle"]} if m["implied_move_pct"] else None
        else:
            from ..sources import earnings_moves
            imp = earnings_moves.implied_move(tk, day, when)
    s = summarise(rows)
    priced = [r for r in rows if r.get("implied")]
    shares = sum(flow._num(h.get("shares")) or 0 for h in db.list_holdings() if h["ticker"] == tk)
    exposure = None
    if shares and (px := _price(tk)):
        val = shares * px
        pct = imp["implied_move_pct"] if imp else None
        exposure = {"shares": shares, "value": round(val, 2), "implied_usd": round(val * pct / 100, 2) if pct else None,
                    "typical_usd": round(val * s["avg_abs"] / 100, 2) if s["n"] else None,
                    "worst_usd": round(val * s["worst"] / 100, 2) if s["n"] else None}
    sector, peers = _peers(tk, day, demo) if day else (None, [])
    closes = bars_engine.get(tk, "1y", demo=demo)
    run = round((closes[-1]["c"] / closes[-11]["c"] - 1) * 100, 2) if len(closes) > 10 and closes[-11]["c"] else None
    return {"ticker": tk, "demo": demo, "date": day, "when": when, "implied": imp, "history": rows, "summary": s,
            "vs_implied": {"n": len(priced), "inside": sum(abs(r["move"]) <= r["implied"] for r in priced),
                           "avg_implied": round(statistics.fmean(r["implied"] for r in priced), 2) if priced else None,
                           "avg_actual": round(statistics.fmean(abs(r["move"]) for r in priced), 2) if priced else None},
            "runup_now": run, "exposure": exposure, "sector": sector, "peers": peers,
            "note": None if rows else f"No past reports could be measured for {tk}. Either SEC and Nasdaq list none, or they didn't answer."}


def season(max_new: int = 8) -> dict[str, Any]:
    """This season's scoreboard, plus pooled drift statistics for the names you follow.

    Live, each new name costs about three requests, so a visit loads a handful
    and the pool grows on later visits; `covered` says how far along it is."""
    demo, today = _demo(), date.today()
    if demo:
        from ..seed import demo_flow
        settled = demo_flow.settled()
    else:
        cut = (today - timedelta(days=75)).isoformat()
        settled = [{**r, "surprise_pct": None} for r in db.earnings_settled(300) if r["report_date"] >= cut]
    done = [r for r in settled if r.get("implied_pct") and r.get("actual_pct") is not None]
    for r in done:
        r["beat_implied"] = abs(r["actual_pct"]) > r["implied_pct"]
    cal = _calendar()
    rows = {r["ticker"]: r for r in flow._scan_rows()}
    mine = {h["ticker"] for h in db.list_holdings()} | {w["ticker"] for w in db.list_watch()}
    hint = {r["ticker"]: r.get("when") or "" for r in cal}
    pool = list(dict.fromkeys([*sorted(mine), *(r["ticker"] for r in cal if r["ticker"] in rows), *(r["ticker"] for r in done)]))
    if demo:
        pool = list(dict.fromkeys([*pool, *hint]))
    pool = [t for t in pool if t.replace(".", "").replace("-", "").isalnum()][:40]
    ready = [t for t in pool if demo or _hist.get(_key(t, demo)) is not None]
    new = [t for t in pool if t not in ready and not _nothing.get(_key(t, demo))][:max_new]
    if new:
        with ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(lambda t: history(t, hint.get(t, ""), demo), new))
    hist = {t: h for t in [*ready, *new] if (h := history(t, hint.get(t, ""), demo) if demo else _hist.get(_key(t, demo)))}
    flat = [r for h in hist.values() for r in h]
    by_day: dict[str, dict[str, int]] = defaultdict(lambda: {"BMO": 0, "AMC": 0, "": 0})
    for r in cal:
        by_day[r["date"]][r.get("when") if r.get("when") in ("BMO", "AMC") else ""] += 1
    n, over = len(done), sum(r["beat_implied"] for r in done)
    return {"demo": demo, "settled": done[:80], "n": n, "moved_more_pct": round(100 * over / n, 1) if n else None,
            "avg_ratio": round(statistics.fmean(abs(r["actual_pct"]) / r["implied_pct"] for r in done), 2) if n else None,
            "up": sum(r["actual_pct"] > 0 for r in done), "drift": drift_table(flat), "drift_all": drift(flat),
            "reports": len(flat), "covered": len(hist), "pool": len(pool), "min_drift": MIN_DRIFT_N,
            "by_day": [[d, v["BMO"], v["AMC"], v[""]] for d, v in sorted(by_day.items())],
            "sectors": flow._sectors([r["ticker"] for r in cal], demo),
            "streaks": {t: summarise(h) for t, h in hist.items()}}
