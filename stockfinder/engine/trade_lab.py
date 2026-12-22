"""Trade lab: how you trade, measured from your own journal.

Every closed trade is put in R (profit or loss divided by the risk you planned),
so a $500 trade and a $5,000 trade count the same. On top of that: how far each
trade ran for and against you, whether your stops sit in the right place, what
each habit costs, a weekly review, bar-by-bar replays and the odds panel in the
plan form.

Patterns stay hidden until there are enough trades behind them, and every one
shows its count. Archived practice entries never mix with real ones.
"""
from __future__ import annotations

import json
import math
import random
import re
import statistics
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Iterable

from .. import db
from . import edge, journal
from . import market_calendar as mc
from . import report_card as rc

MIN_TRADES = 10           # closed trades before overall averages
MIN_GROUP = 5             # trades in a group before its average
MIN_LEAK = 3              # trades before a habit can be named as the leak
AFTER = 10                # sessions watched after an exit
STOP_SCALES = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0)
TAGS_KEY = "journal_tags"
MAX_CUSTOM = 30

SETUPS = [("breakout", "Breakout"), ("pullback", "Pullback"), ("momentum", "Momentum"), ("earnings", "Earnings"),
          ("news", "News or catalyst"), ("reversal", "Reversal"), ("value", "Value or quality"), ("social_buzz", "Social buzz")]
MISTAKES = [("chased", "Chased a move"), ("no_plan", "No written plan"), ("no_stop", "No stop set"),
            ("oversized", "Too big"), ("emotional", "Emotional entry"), ("thin_checklist", "Skipped the checklist"),
            ("held_past_stop", "Held past the stop"), ("moved_stop", "Moved the stop"), ("cut_winner", "Cut a winner early"),
            ("averaged_down", "Averaged down"), ("ignored_invalidation", "Ignored what would prove me wrong")]
# These are only visible in how a trade ended, so comparing them with other trades
# would be circular (every cut winner is a winner). They're costed against what the
# written stop and target would have done with the same trade.
EXIT_MISTAKES = {"held_past_stop", "moved_stop", "cut_winner", "ignored_invalidation"}
WEEK_FIELDS = {"went_well": 1500, "went_wrong": 1500, "lesson": 1500, "focus": 500}
_NAMES = {"setup": dict(SETUPS), "mistake": dict(MISTAKES)}


class LabError(ValueError):
    """A rejected request; the message is shown as it is."""


# ----------------------------------------------------------------------- tags --
def _custom() -> dict[str, list[dict]]:
    v = db.kv_get(TAGS_KEY)
    v = v if isinstance(v, dict) else {}
    return {k: [t for t in v.get(k) or [] if isinstance(t, dict) and t.get("id") and t.get("label")]
            for k in ("setup", "mistake")}


def tags() -> dict[str, list[dict]]:
    """Built-in and own tags. Removed ones stay listed as hidden so old entries keep their label."""
    own = _custom()
    return {k: [{"id": i, "label": lab, "own": False} for i, lab in base] +
               [{"id": t["id"], "label": t["label"], "own": True, "hidden": bool(t.get("hidden"))} for t in own[k]]
            for k, base in (("setup", SETUPS), ("mistake", MISTAKES))}


def _labels(kind: str) -> dict[str, str]:
    return {t["id"]: t["label"] for t in tags()[kind]}


def add_tag(kind: str, label: Any) -> dict:
    if kind not in _NAMES:
        raise LabError("kind must be setup or mistake.")
    label = " ".join(str(label or "").split())[:32]
    tid = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")
    if len(tid) < 2:
        raise LabError("Give the tag a short name with letters or numbers.")
    own = _custom()
    hit = next((t for t in own[kind] if t["id"] == tid), None)
    if tid in _NAMES[kind] or (hit and not hit.get("hidden")):
        raise LabError("That tag already exists.")
    if hit:
        hit.update(label=label, hidden=False)
    elif sum(not t.get("hidden") for t in own[kind]) >= MAX_CUSTOM:
        raise LabError(f"{MAX_CUSTOM} custom tags is the limit. Remove one first.")
    else:
        own[kind].append({"id": tid, "label": label})
    db.kv_set(TAGS_KEY, own)
    return {"id": tid, "label": label, "own": True}


def remove_tag(kind: str, tid: str) -> None:
    if kind not in _NAMES:
        raise LabError("kind must be setup or mistake.")
    own = _custom()
    hit = next((t for t in own[kind] if t["id"] == tid), None)
    if not hit:
        raise LabError("Only your own tags can be removed.")
    hit["hidden"] = True
    db.kv_set(TAGS_KEY, own)


def clean_tags(kind: str, v: Any) -> list[str]:
    if v in (None, ""):
        return []
    if not isinstance(v, list):
        raise LabError(f"{kind} tags must be a list.")
    known = _labels(kind)
    out = list(dict.fromkeys(str(x) for x in v))
    bad = [x for x in out if x not in known]
    if bad:
        raise LabError(f"Unknown {kind} tag: {bad[0][:40]}.")
    return out[:12]


# --------------------------------------------------------------------- prices --
def _bars_for(e: dict) -> list[dict]:
    """Daily candles covering one trade, with room before and after."""
    if e.get("demo"):
        return _demo_bars(e)
    from . import bars
    span = _span(e)
    return bars.get(e["ticker"], span, demo=False) if span else []


def _span(e: dict) -> str | None:
    age = (journal._now() - (journal._parse(e["created_at"]) or journal._now())).days
    return "1y" if age < 250 else "2y" if age < 600 else "5y" if age < 1700 else None


def _demo_bars(e: dict) -> list[dict]:
    """Made-up candles that pass through a demo entry's own prices. Built in memory."""
    from ..seed.sample_data import SAMPLE_QUOTES
    now, r = journal._now(), random.Random(f"trade-{e['ticker']}-{e['entry']}")
    start = rc.entry_day(journal._parse(e["created_at"]))[0]
    today = edge.last_closed(now)
    entry = float(e["entry"])
    last = float((SAMPLE_QUOTES.get(e["ticker"]) or {}).get("price") or entry * 1.04)
    closed = journal._parse(e.get("closed_at"))
    end = rc._trading_on_or_before(rc._et_day(closed)) if closed else None
    stop = e.get("stop") if e.get("exit_price") and e.get("stop") and e["exit_price"] >= e["stop"] * 0.99 else None
    vol = 0.018

    def bridge(a: float, b: float, days: list[date], floor: float | None = None) -> list[dict]:
        n, w, walk = len(days), 0.0, [0.0]
        for _ in days:
            w += r.gauss(0, vol)
            walk.append(w)
        out, prev = [], a
        for i, d in enumerate(days, 1):
            c = a * (b / a) ** (i / n) * math.exp(walk[i] - walk[-1] * i / n)
            if floor and i < n:
                c = max(c, floor * 1.006)
            o = prev * (1 + r.gauss(0, vol * 0.25))
            if floor:
                o = max(o, floor * 1.004)
            hi, lo = max(o, c) * (1 + abs(r.gauss(0, vol * 0.45))), min(o, c) * (1 - abs(r.gauss(0, vol * 0.45)))
            if floor and i < n:
                lo = max(lo, floor * 1.002)
            out.append({"t": d.isoformat(), "o": round(o, 4), "h": round(hi, 4), "l": round(lo, 4), "c": round(c, 4), "v": 1e6})
            prev = c
        return out

    def span(a: date, b: date) -> list[date]:
        out = []
        while a <= b:
            if mc.is_trading_day(a):
                out.append(a)
            a += timedelta(days=1)
        return out
    before = span(start - timedelta(days=95), start)
    out = bridge(entry * r.uniform(0.86, 1.1), entry, before)
    nxt = mc.next_trading_day(start)
    if end and end > start:
        out += bridge(entry, float(e["exit_price"]), span(nxt, end), stop)
        nxt = mc.next_trading_day(end)
        entry = float(e["exit_price"])
    if nxt <= today:
        out += bridge(entry, last, span(nxt, today))
    return [b for b in out if b["t"] <= today.isoformat()]


# --------------------------------------------------------------------- trades --
def _flip(p: float | None, entry: float, side: int) -> float | None:
    """A short is judged as the mirror image of a long: same distances, other way up."""
    return p if p is None or side > 0 else 2 * entry - p


def _flip_bar(b: dict, entry: float, side: int) -> dict:
    if side > 0:
        return b
    m = lambda x: 2 * entry - x
    return {**b, "o": m(b["o"]), "h": m(b["l"]), "l": m(b["h"]), "c": m(b["c"])}


def measure(e: dict, bars_fn: Callable[[dict], list[dict]] | None = None) -> dict | None:
    """One journal entry as a trade. None when it isn't one (passes, watches, plain sells)."""
    snap, done = e.get("signal_snapshot") or {}, (e.get("outcome") or {}).get("executed") or {}
    entry = journal._num(done.get("price")) or journal._num(e.get("entry"))
    created = journal._parse(e.get("created_at"))
    if e["action"] not in ("buy", "sell") or e["account"] == journal.ARCHIVED or not entry or not created:
        return None
    stop, target = journal._num(e.get("stop")), journal._num(e.get("target"))
    side = -1 if e["action"] == "sell" else 1
    if side < 0 and not (stop and stop > entry):
        return None                                     # selling what you hold isn't a new trade
    exit_px, closed = journal._num(e.get("exit_price")), journal._parse(e.get("closed_at"))
    risk = (entry - stop) * side if stop else None
    risk = risk if risk and risk > 0 else None
    t: dict[str, Any] = {
        "id": e["id"], "ticker": e["ticker"], "side": "long" if side > 0 else "short", "account": e["account"],
        "opened": e["created_at"], "closed": e.get("closed_at") if exit_px and closed else None, "entry": entry,
        "stop": stop, "target": target, "exit": exit_px, "size": journal._num(e.get("size_usd")),
        "emotion": e.get("emotion"), "confidence": e.get("confidence"), "process": e["process"]["score"],
        "plan_followed": (e.get("outcome") or {}).get("plan_followed"), "checklist": e["checklist_score"]["pct"],
        "setups": e.get("setup_tags") or [], "tagged": e.get("mistake_tags") or [], "weekday": rc._et_day(created).weekday(),
        "days": round((closed - created).total_seconds() / 86400, 1) if exit_px and closed else None,
        "r": None, "ret": None, "mfe_r": None, "mae_r": None, "mfe": None, "mae": None, "left_r": None, "entry_eff": None,
        "exit_eff": None, "after": None, "scales": None, "plan_r": None, "no_path": None, "late_stop": False}
    if t["closed"]:
        t["ret"] = round((exit_px / entry - 1) * 100 * side, 2)
        t["r"] = round((exit_px - entry) * side / risk, 2) if risk else None
        _path(t, e, side, risk, created, closed, bars_fn or _bars_for)
    t["mistakes"] = _auto_mistakes(t, e, snap)
    return t


def _path(t: dict, e: dict, side: int, risk: float | None, created: datetime, closed: datetime,
          bars_fn: Callable[[dict], list[dict]]) -> None:
    """Fill in everything that needs the candles between entry and exit."""
    try:
        tape = edge.Tape(bars_fn(e), journal._now())
    except Exception:
        tape = edge.Tape([], journal._now())
    d0, d1 = rc.entry_day(created)[0], rc._trading_on_or_before(rc._et_day(closed))
    i, j = tape.at.get(d0), tape.at.get(max(d0, d1))
    entry, exit_px = t["entry"], t["exit"]
    if i is None or j is None:
        t["no_path"] = "no candles for those days"
        return
    for px, k in ((entry, i), (exit_px, j)):
        if not tape.bars[k]["l"] * 0.9 <= px <= tape.bars[k]["h"] * 1.1:
            t["no_path"] = "your prices don't match the candles (a split, or a typo?)"
            return
    f = lambda p: _flip(p, entry, side)
    bars = [_flip_bar(b, entry, side) for b in tape.bars[i:]]
    n, x = j - i, f(exit_px)
    if n == 0:
        hi, lo = max(entry, x), min(entry, x)            # in and out the same day: candles can't say more
    else:
        hi, lo, _ = edge.excursion(bars[:n + 1], entry, False, x)
    t["mfe"], t["mae"] = round((hi / entry - 1) * 100, 2), round((lo / entry - 1) * 100, 2)
    if hi > lo:
        t["entry_eff"], t["exit_eff"] = round((hi - entry) / (hi - lo) * 100), round((x - lo) / (hi - lo) * 100)
    after = bars[n + 1:n + 1 + AFTER]
    stop, target = f(t["stop"]), f(t["target"])
    if risk:
        t["mfe_r"], t["mae_r"] = round((hi - entry) / risk, 2), round((lo - entry) / risk, 2)
        t["left_r"] = round((hi - x) / risk, 2)
        touched = next((k for k, b in enumerate(bars[:n]) if (b["l"] if k else b["c"]) <= stop), None)
        t["late_stop"] = touched is not None and x < stop + 0.02 * risk
        stopped = x <= stop + 0.05 * risk
        if after:
            top = max(b["h"] for b in after)
            t["after"] = {"sessions": len(after), "best_r": round((top - entry) / risk, 2), "stopped": stopped,
                          "back_to_entry": top >= entry, "hit_target": bool(target and top >= target),
                          "complete": len(after) == AFTER}
        horizon = e.get("horizon_days") or 30
        limit = (rc._et_day(created) + timedelta(days=horizon)).isoformat()
        hold = max(0, sum(b["t"] <= limit for b in bars) - 1)     # a weekend plan can expire before its first session
        over = tape.days[-1].isoformat() >= limit
        got = {}
        for s in STOP_SCALES:
            k, px, why = edge.simulate(bars, entry, False, hold, entry - s * risk, target)
            got[s] = None if why == "time" and not over else round((px - entry) / risk, 2)
        t["scales"] = got if all(v is not None for v in got.values()) else None
        t["plan_r"] = got[1.0]


def _auto_mistakes(t: dict, e: dict, snap: dict) -> list[str]:
    """Your own mistake tags plus the ones the numbers already show."""
    out = list(t["tagged"])
    if snap.get("unplanned") or len((e.get("thesis") or "").strip()) < 15:
        out.append("no_plan")
    if not t["stop"]:
        out.append("no_stop")
    if e.get("risk", {}).get("within") is False:
        out.append("oversized")
    if t["emotion"] in journal.HOT:
        out.append("emotional")
    if t["checklist"] < 50:
        out.append("thin_checklist")
    chg = journal._num(snap.get("day_change_pct"))
    if t["side"] == "long" and chg is not None and chg >= journal._chase_pct():
        out.append("chased")
    if t["late_stop"] or (t["no_path"] and t["r"] is not None and t["r"] <= -1.25):
        out.append("held_past_stop")
    sign = -1 if t["side"] == "short" else 1
    room = sign * (t["target"] - t["entry"]) if t["target"] else 0      # filled at or past the target leaves nothing to cut short
    if t["r"] and t["r"] > 0 and t["after"] and t["after"]["hit_target"] and room > 0 and sign * (t["exit"] - t["entry"]) / room < 0.8:
        out.append("cut_winner")
    return list(dict.fromkeys(out))


def trades(bars_fn: Callable[[dict], list[dict]] | None = None) -> list[dict]:
    """All journal trades, oldest first."""
    rows = journal.list_entries(limit=5000)
    if bars_fn is None and not journal._demo_mode():
        from . import bars                              # warm the shared cache in parallel
        want: dict[str, set] = defaultdict(set)
        for r in rows:
            if r.get("exit_price") and (span := _span(r)):
                want[span].add(r["ticker"])
        for span, tks in want.items():
            bars.many(tks, span, demo=False)
    out = [t for t in (measure(e, bars_fn) for e in rows) if t]
    out.sort(key=lambda t: (t["closed"] or "9", t["opened"]))
    return out


# ---------------------------------------------------------------------- stats --
def _group(ts: list[dict]) -> dict:
    rs, rets = [t["r"] for t in ts if t["r"] is not None], [t["ret"] for t in ts]
    ok = len(rs) >= MIN_GROUP
    return {"n": len(ts), "n_r": len(rs), "total_r": round(sum(rs), 2) if rs else None,
            "avg_r": round(statistics.fmean(rs), 2) if ok else None,
            "avg_ret": round(statistics.fmean(rets), 2) if len(rets) >= MIN_GROUP else None,
            "win_rate": round(sum(r > 0 for r in rets) / len(rets) * 100) if len(rets) >= MIN_GROUP else None}


def _hold_name(d: float) -> str:
    return "1 day or less" if d <= 1.5 else "2-5 days" if d <= 5.5 else "6-14 days" if d <= 14.5 else "15-30 days" if d <= 30.5 else "Over a month"


def _runs(rs: list[float]) -> tuple[int, int]:
    best = {True: 0, False: 0}
    cur, last = 0, None
    for r in rs:
        if r == 0:
            cur, last = 0, None
            continue
        cur = cur + 1 if (r > 0) == last else 1
        last = r > 0
        best[last] = max(best[last], cur)
    return best[True], best[False]


def summary(ts: list[dict]) -> dict:
    """Everything the trade analytics panel shows."""
    done = [t for t in ts if t["closed"]]
    rs_t = [t for t in done if t["r"] is not None]
    rs = [t["r"] for t in rs_t]
    n = len(rs)
    wins, losses = [r for r in rs if r > 0], [r for r in rs if r < 0]
    eq, cur, peak, dd = [], 0.0, 0.0, 0.0
    for t in rs_t:
        cur += t["r"]
        peak = max(peak, cur)
        dd = max(dd, peak - cur)
        eq.append({"t": t["closed"], "r": round(cur, 2), "ticker": t["ticker"], "one": t["r"], "id": t["id"]})
    head: dict[str, Any] = {"n": n, "wins": len(wins), "losses": len(losses), "total_r": round(sum(rs), 2) if rs else None,
                            "max_dd_r": round(dd, 2) if rs else None, "expectancy": None, "lo": None, "hi": None,
                            "win_rate": None, "avg_win": None, "avg_loss": None, "payoff": None, "breakeven": None,
                            "profit_factor": None}
    head["win_streak"], head["loss_streak"] = _runs(rs)
    if n >= MIN_TRADES:
        weeks = [edge.block_of(rc._et_day(journal._parse(t["opened"])), 5) for t in rs_t]
        ci = rc.bootstrap_ci(rs, 2000, groups=weeks)
        q = len(losses) / n
        aw, al = (statistics.fmean(wins) if wins else None), (-statistics.fmean(losses) if losses else None)
        head.update(expectancy=round(statistics.fmean(rs), 2), win_rate=round(len(wins) / n * 100),
                    avg_win=rc._r(aw), avg_loss=rc._r(-al if al else None), payoff=rc._r(aw / al) if aw and al else None,
                    breakeven=round(al / (aw + al) * 100) if aw and al else None,
                    profit_factor=rc._r(sum(wins) / -sum(losses)) if losses else None,
                    normal_loss_streak=round(math.log(n * (1 - q)) / math.log(1 / q)) if 0 < q < 1 and n * (1 - q) > 1 else None)
        if ci:
            head.update(lo=round(ci[0], 2), hi=round(ci[1], 2))
    groups = _groups(done)
    return {"min_trades": MIN_TRADES, "min_group": MIN_GROUP, "closed": len(done), "open": sum(not t["closed"] for t in ts),
            "no_r": len(done) - n, "no_path": [{"id": t["id"], "ticker": t["ticker"], "why": t["no_path"]} for t in done if t["no_path"]],
            "head": head, "equity": eq, "hist": _hist(rs), "excursion": _excursion(rs_t), "stops": _stops(rs_t),
            "groups": groups, "calibration": _calibration(rs_t), "mistakes": _mistakes(done), "leak": _leak(done),
            "trades": list(reversed(done)), "demo": bool(ts) and journal._demo_mode()}


def _hist(rs: list[float]) -> list[dict]:
    edges = [-3, -2, -1.5, -1, -0.5, 0, 0.5, 1, 1.5, 2, 3]
    names = ["under -3", *(f"{a:g}" for a in edges[:-1]), "3+"]
    out = [0] * (len(edges) + 1)
    for r in rs:
        out[sum(r >= e for e in edges)] += 1
    return [{"label": a, "n": b, "neg": i <= 5} for i, (a, b) in enumerate(zip(names, out))]


def _excursion(ts: list[dict]) -> dict:
    ts = [t for t in ts if t["mfe_r"] is not None]
    out: dict[str, Any] = {"n": len(ts), "points": [{k: t[k] for k in ("id", "ticker", "mfe_r", "mae_r", "r")} for t in ts]}
    if len(ts) < MIN_TRADES:
        return out
    win = [t for t in ts if t["r"] > 0]
    lose = [t for t in ts if t["r"] < 0]
    med = lambda k, xs: round(statistics.median(v), 2) if len(v := [t[k] for t in xs if t[k] is not None]) >= MIN_GROUP else None
    out.update(left_r=med("left_r", win), n_win=len(win), n_lose=len(lose), entry_eff=med("entry_eff", ts), exit_eff=med("exit_eff", ts),
               win_heat=med("mae_r", win), lose_peak=med("mfe_r", lose),
               gave_back=sum(t["mfe_r"] >= 1 for t in lose), captured=None)
    peak = sum(t["mfe_r"] for t in win)
    if len(win) >= MIN_GROUP and peak > 0:
        out["captured"] = round(sum(t["r"] for t in win) / peak * 100)
    return out


def _stops(ts: list[dict]) -> dict:
    hit = [t for t in ts if t["after"] and t["after"]["stopped"] and (t["after"]["complete"] or t["after"]["back_to_entry"])]
    full = [t for t in ts if t["scales"]]
    out: dict[str, Any] = {"stopped": len(hit), "after": AFTER, "recovered": sum(t["after"]["back_to_entry"] for t in hit),
                           "to_target": sum(t["after"]["hit_target"] for t in hit), "n": len(full), "scales": [], "plan": None}
    if len(full) >= MIN_TRADES:
        for s in STOP_SCALES:
            xs = [t["scales"][s] for t in full]
            out["scales"].append({"scale": s, "avg_r": round(statistics.fmean(xs), 2), "win_rate": round(sum(x > 0 for x in xs) / len(xs) * 100)})
        real, plan = [t["r"] for t in full], [t["plan_r"] for t in full]
        out["plan"] = {"actual": round(statistics.fmean(real), 2), "plan": round(statistics.fmean(plan), 2),
                       "diff": round(statistics.fmean(real) - statistics.fmean(plan), 2),
                       "better": sum(a > b + 0.05 for a, b in zip(real, plan)), "worse": sum(a < b - 0.05 for a, b in zip(real, plan))}
    return out


def _groups(done: list[dict]) -> list[dict]:
    setup = _labels("setup")
    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    spec: list[tuple[str, str, list | None, Callable[[dict], list]]] = [
        ("setup", "Setup", None, lambda t: [setup.get(s, s) for s in t["setups"]] or ["Not tagged"]),
        ("emotion", "Emotion", None, lambda t: [t["emotion"].capitalize() if t["emotion"] != "fomo" else "FOMO"] if t["emotion"] else []),
        ("confidence", "Confidence", [f"{i} of 5" for i in range(1, 6)], lambda t: [f"{t['confidence']} of 5"] if t["confidence"] else []),
        ("plan", "Followed the plan", ["Yes", "No"], lambda t: [] if t["plan_followed"] is None else ["Yes" if t["plan_followed"] else "No"]),
        ("hold", "Holding time", ["1 day or less", "2-5 days", "6-14 days", "15-30 days", "Over a month"], lambda t: [_hold_name(t["days"])]),
        ("weekday", "Entry day", days, lambda t: [days[t["weekday"]]]),
        ("checklist", "Checklist", ["80% or more", "50-79%", "Under 50%"],
         lambda t: ["80% or more" if t["checklist"] >= 80 else "50-79%" if t["checklist"] >= 50 else "Under 50%"]),
        ("account", "Account", None, lambda t: [{"real": "Real", "long_term": "Long-term"}.get(t["account"], t["account"])])]
    out = []
    for gid, label, order, fn in spec:
        by: dict[str, list[dict]] = defaultdict(list)
        for t in done:
            for name in fn(t):
                by[name].append(t)
        names = [n for n in order if n in by] if order else sorted(by, key=lambda n: -len(by[n]))
        if names:
            out.append({"id": gid, "label": label, "rows": [{"label": n, **_group(by[n])} for n in names]})
    return out


def _calibration(ts: list[dict]) -> dict:
    """Do the trades you felt surest about do better?"""
    ts = [t for t in ts if t["confidence"]]
    return {"n": len(ts), "need": 15, "rho": rc._r(edge.rank_corr([t["confidence"] for t in ts], [t["r"] for t in ts]), 2)
            if len(ts) >= 15 else None}


def _mistakes(done: list[dict]) -> dict:
    """What each mistake cost in R. Entry mistakes are compared with your trades that
    had none; exit mistakes with what the plan itself would have made."""
    clean = [t["r"] for t in done if t["r"] is not None and not set(t["mistakes"]) - EXIT_MISTAKES]
    base = statistics.fmean(clean) if len(clean) >= MIN_GROUP else None
    names = _labels("mistake")
    rows = []
    for m in dict.fromkeys(x for t in done for x in t["mistakes"]):
        mine = [t for t in done if m in t["mistakes"]]
        if m in EXIT_MISTAKES:
            gaps = [t["r"] - t["plan_r"] for t in mine if t["r"] is not None and t["plan_r"] is not None]
        else:
            gaps = [t["r"] - base for t in mine if t["r"] is not None] if base is not None else []
        rows.append({"id": m, "label": names.get(m, m), **_group(mine), "tagged": sum(m in t["tagged"] for t in mine),
                     "versus": "plan" if m in EXIT_MISTAKES else "clean", "n_cost": len(gaps),
                     "cost_r": round(sum(gaps), 2) if gaps else None, "tickers": [t["ticker"] for t in mine][-6:]})
    rows.sort(key=lambda r: (r["cost_r"] if r["cost_r"] is not None else 0, r["total_r"] or 0))
    return {"rows": rows, "clean_n": len(clean), "clean_avg": rc._r(base), "with_any": sum(bool(t["mistakes"]) for t in done)}


def _leak(done: list[dict]) -> dict:
    """The habit that cost most. Picking the worst of several always looks bad, so say how many."""
    m = _mistakes(done)
    able = [r for r in m["rows"] if r["n_cost"] >= MIN_LEAK]
    if not able:
        return {"found": False, "clean_n": m["clean_n"], "min_clean": MIN_GROUP, "min_n": MIN_LEAK, "compared": 0}
    w = min(able, key=lambda r: r["cost_r"])
    return {"found": w["cost_r"] < 0, "label": w["label"], "id": w["id"], "n": w["n_cost"], "versus": w["versus"], "cost_r": w["cost_r"],
            "avg_r": round(w["total_r"] / w["n_r"], 2) if w["n_r"] else None, "clean_avg": m["clean_avg"], "clean_n": m["clean_n"],
            "compared": len(able), "small": w["n_cost"] < MIN_TRADES, "tickers": w["tickers"]}


# --------------------------------------------------------------- weekly review --
def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def clean_week(v: Any) -> date:
    try:
        d = date.fromisoformat(str(v)[:10])
    except ValueError:
        raise LabError("week must be a date like 2026-12-14.") from None
    if monday(d) > rc._et_day(journal._now()):
        raise LabError("That week hasn't started yet.")
    if d.year < 2000:
        raise LabError("That week is too far back.")
    return monday(d)


def _saved_weeks() -> dict[str, dict]:
    journal.init_tables()
    with db.get_conn() as conn:
        rows = conn.execute("SELECT * FROM journal_weeks WHERE demo=? ORDER BY week DESC", (int(journal._demo_mode()),)).fetchall()
    return {r["week"]: {"week": r["week"], "updated_at": r["updated_at"], "answers": journal._loads(r["answers_json"], {}),
                        "summary": journal._loads(r["summary_json"], {})} for r in rows}


def weeks() -> list[dict]:
    """Weeks with something in them, newest first."""
    saved, seen = _saved_weeks(), defaultdict(lambda: {"opened": 0, "closed": 0})
    for e in journal.list_entries(limit=5000):
        for key, ts in (("opened", e["created_at"]), ("closed", e.get("closed_at"))):
            dt = journal._parse(ts)
            if dt:
                seen[monday(rc._et_day(dt)).isoformat()][key] += 1
    this = monday(rc._et_day(journal._now())).isoformat()
    keys = sorted({*saved, *seen, this}, reverse=True)[:104]
    return [{"week": k, **(seen[k] if k in seen else {"opened": 0, "closed": 0}), "saved": k in saved,
             "focus": (saved.get(k, {}).get("answers") or {}).get("focus") or ""} for k in keys]


def week_review(week: date, bars_fn: Callable[[dict], list[dict]] | None = None,
                quote_fn: Callable[[str], Any] | None = None) -> dict:
    """One week's review: what happened, judged by process first, and your notes."""
    now, end = journal._now(), week + timedelta(days=7)
    inside = lambda ts: (dt := journal._parse(ts)) is not None and week <= rc._et_day(dt) < end
    rows = journal.list_entries(limit=5000)
    opened = [e for e in rows if inside(e["created_at"])]
    closed = [e for e in rows if inside(e.get("closed_at"))]
    names = _labels("mistake")
    lab = {e["id"]: measure(e, bars_fn) for e in {x["id"]: x for x in opened + closed}.values()}

    def brief(e: dict) -> dict:
        t = lab.get(e["id"]) or {}
        return {"id": e["id"], "ticker": e["ticker"], "action": e["action"], "process": e["process"]["score"],
                "notes": e["process"]["notes"], "r": t.get("r") if inside(e.get("closed_at")) else None,
                "ret": t.get("ret") if inside(e.get("closed_at")) else None, "plan_r": t.get("plan_r"),
                "mistakes": [names.get(m, m) for m in t.get("mistakes") or []], "at": e["created_at"], "closed_at": e.get("closed_at")}
    decisions = sorted({e["id"]: e for e in opened + closed}.values(), key=lambda e: e["process"]["score"])
    rs = [b["r"] for b in map(brief, closed) if b["r"] is not None]
    current = week == monday(rc._et_day(now))
    stale, upcoming = [], []
    if current:                                           # only today's plans can be going stale
        for e in rows:
            if e["status"] != "open":
                continue
            created, due = journal._parse(e["created_at"]), journal._parse(e.get("review_at"))
            limit = created + timedelta(days=e["horizon_days"]) if created and e.get("horizon_days") else None
            why = []
            if limit and limit < now:
                why.append(f"past its {e['horizon_days']}-day horizon")
            if e["due"]:
                why.append("review overdue")
            if e["action"] == "buy" and e.get("stop") and quote_fn:
                px = journal._price(quote_fn, e["ticker"])
                if px and px < e["stop"]:
                    why.append(f"trading below its {e['stop']:,.2f} stop")
            item = {"id": e["id"], "ticker": e["ticker"], "action": e["action"], "age": e["age_days"], "why": why, "due": e.get("review_at")}
            if why:
                stale.append(item)
            elif due and due < now + timedelta(days=7):
                upcoming.append(item)
    saved = _saved_weeks()
    prev = next((saved[k] for k in sorted(saved, reverse=True) if k < week.isoformat() and saved[k]["answers"].get("focus")), None)
    me = saved.get(week.isoformat())
    breaks = [{"id": b["id"], "ticker": b["ticker"], "what": b["mistakes"]} for b in map(brief, decisions) if b["mistakes"]]
    return {"week": week.isoformat(), "end": (end - timedelta(days=1)).isoformat(), "current": current,
            "opened": [brief(e) for e in opened], "closed": [brief(e) for e in closed],
            "total_r": round(sum(rs), 2) if rs else None, "n_r": len(rs), "breaks": breaks,
            "best": brief(decisions[-1]) if decisions else None, "worst": brief(decisions[0]) if len(decisions) > 1 else None,
            "avg_process": round(statistics.fmean([e["process"]["score"] for e in decisions])) if decisions else None,
            "stale": stale, "upcoming": sorted(upcoming, key=lambda x: x["due"] or ""),
            "answers": me["answers"] if me else {}, "saved_at": me["updated_at"] if me else None,
            "at_save": me["summary"] if me else None,
            "last_focus": {"week": prev["week"], "text": prev["answers"]["focus"]} if prev else None}


def save_week(week: date, data: dict, bars_fn: Callable[[dict], list[dict]] | None = None) -> dict:
    if not isinstance(data, dict):
        raise LabError("Expected a JSON object.")
    ans: dict[str, Any] = {k: str(data.get(k) or "").strip()[:cap] for k, cap in WEEK_FIELDS.items()}
    if data.get("kept_focus") not in (None, "", "yes", "partly", "no"):
        raise LabError("kept_focus must be yes, partly or no.")
    ans["kept_focus"] = data.get("kept_focus") or ""
    g = data.get("grade")
    if g not in (None, ""):
        g = journal._num(g)
        if g is None or g != int(g) or not 1 <= g <= 5:
            raise LabError("grade must be 1 to 5.")
        ans["grade"] = int(g)
    if not any(ans.values()):
        raise LabError("Write something first.")
    w = week_review(week, bars_fn)
    snap = {k: w[k] for k in ("total_r", "n_r", "avg_process")}
    snap.update(opened=len(w["opened"]), closed=len(w["closed"]), breaks=len(w["breaks"]))
    now = journal._iso(journal._now())
    with journal._lock, db.get_conn() as conn:
        conn.execute("INSERT INTO journal_weeks (week, demo, created_at, updated_at, summary_json, answers_json) VALUES (?,?,?,?,?,?) "
                     "ON CONFLICT(week, demo) DO UPDATE SET updated_at=excluded.updated_at, summary_json=excluded.summary_json, "
                     "answers_json=excluded.answers_json",
                     (week.isoformat(), int(journal._demo_mode()), now, now, json.dumps(snap), json.dumps(ans)))
    return week_review(week, bars_fn)


# --------------------------------------------------------------------- replay --
def replay(eid: int, bars_fn: Callable[[dict], list[dict]] | None = None) -> dict:
    """Candles around one trade, for stepping through it again a day at a time."""
    e = journal.get_entry(eid)
    t = measure(e, bars_fn)
    if not t:
        raise LabError("Only buys and short plans can be replayed.")
    tape = edge.Tape((bars_fn or _bars_for)(e), journal._now())
    i = tape.at.get(rc.entry_day(journal._parse(e["created_at"]))[0])
    if i is None or i + 1 >= len(tape.bars):
        raise LabError("There are no candles after this entry to replay yet.")
    if not tape.bars[i]["l"] * 0.9 <= t["entry"] <= tape.bars[i]["h"] * 1.1:
        raise LabError("Your entry price doesn't match the candles for that day, so a replay would mislead.")
    closed = journal._parse(e.get("closed_at")) if t["closed"] else None
    out_day = rc._trading_on_or_before(rc._et_day(closed)).isoformat() if closed else None
    start = max(0, i - 45)
    last = i + 60
    if out_day:
        last = max(last, tape.before(date.fromisoformat(out_day)) + 15)
    return {"id": e["id"], "ticker": e["ticker"], "side": t["side"], "entry": t["entry"], "stop": t["stop"], "target": t["target"],
            "exit": t["exit"] if t["closed"] else None, "exit_day": out_day, "r": t["r"], "plan_r": t["plan_r"], "ret": t["ret"],
            "thesis": e.get("thesis") or "", "at": i - start, "bars": tape.bars[start:last + 1], "demo": e["demo"]}


# ----------------------------------------------------------------------- odds --
def first_touch(bars: list[dict], i: int, up: float, down: float, hold: int) -> tuple[str, int]:
    """What came first after buying the close of bar i: a rise of ``up`` percent or a
    fall of ``down``. A day that did both counts as "both"."""
    e = bars[i]["c"]
    hi, lo = e * (1 + up / 100), e * (1 - down / 100)
    for k in range(i + 1, i + hold + 1):
        b = bars[k]
        if b["o"] >= hi:
            return "up", k - i
        if b["o"] <= lo:
            return "down", k - i
        a, z = b["h"] >= hi, b["l"] <= lo
        if a or z:
            return ("both" if a and z else "up" if a else "down"), k - i
    return "none", hold


def wilson(p: float, n: float, z: float = 1.645) -> tuple[float, float]:
    """90% range for a proportion, sensible even near 0 and 1."""
    d = 1 + z * z / n
    mid, half = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (mid - half) / d), min(1.0, (mid + half) / d)


def odds(bars: list[dict], entry: float, target: float, stop: float, horizon_days: int) -> dict:
    """How often this ticker's own history reached the target before the stop."""
    side = 1 if target > entry else -1
    if entry <= 0 or (target - entry) * (entry - stop) <= 0:
        raise LabError("The stop and target need to be on opposite sides of the entry.")
    win, lose = abs(target / entry - 1) * 100, abs(stop / entry - 1) * 100
    hold = max(1, round(horizon_days * 252 / 365))
    rr = win / lose
    out: dict[str, Any] = {"rr": round(rr, 2), "breakeven": round(100 / (1 + rr), 1), "hold": hold, "win_pct": round(win, 2),
                           "lose_pct": round(lose, 2), "n": 0, "independent": 0, "enough": False, "target": None, "stop": None,
                           "neither": None, "years": None}
    n = len(bars) - hold
    if n < 60 or n / hold < 5:
        out["note"] = f"Needs more price history: {len(bars)} days on file for a {hold}-session horizon."
        return out
    up, down = (win, lose) if side > 0 else (lose, win)
    hit, days, ends = {"target": 0, "stop": 0, "none": 0}, [], []
    for i in range(n):
        what, k = first_touch(bars, i, up, down, hold)
        what = "none" if what == "none" else "target" if what == ("up" if side > 0 else "down") else "stop"      # "both" counts against you
        hit[what] += 1
        if what == "target":
            days.append(k)
            ends.append(rr)
        elif what == "stop":
            ends.append(-1.0)
        else:
            ends.append((bars[i + hold]["c"] / bars[i]["c"] - 1) * 100 * side / lose)
    ind = n / hold
    lo, hi = wilson(hit["target"] / n, ind)
    out.update(n=n, independent=int(ind), enough=ind >= 10, target=round(hit["target"] / n * 100, 1), stop=round(hit["stop"] / n * 100, 1),
               neither=round(hit["none"] / n * 100, 1), lo=round(lo * 100), hi=round(hi * 100), years=round(len(bars) / 252, 1),
               median_days=statistics.median(days) if days else None, avg_r=round(statistics.fmean(ends), 2),
               since=bars[0]["t"])
    return out
