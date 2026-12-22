"""Smart-money records: who bought what, how big a deal it was for them, and how it worked out.

Insider (Form 4, Finviz) and Congress trades arrive as loose rows that only
cover the last few weeks. This module cleans them into one event per person,
ticker, day and side, keeps them (live data only) so a history builds up, and
derives:

* a conviction score per insider trade, and clusters of insiders buying together
* what happened to the price after the trade and after it became public, vs SPY
* a record per person, always with its sample size
* the confluence board: which independent channels agree about a stock

Demo mode reads seed/demo_flow.py and never touches the stored history.
"""
from __future__ import annotations

import json
import math
import re
import statistics
import time
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Callable, Iterable

from .. import cache, db
from . import bars as bars_engine
from . import options_lab

CLUSTER_DAYS = 30
LATE_DAYS = 45               # the STOCK Act deadline
FWD = 63                     # sessions in the fixed look-ahead (about three months)
MIN_RECORD = 5               # trades before a personal track record is more than an anecdote
_MAX_NEW_PRICES = 30         # tickers fetched per refresh; the rest follow on later ones


def _demo() -> bool:
    return bars_engine._demo_mode()


def _num(v: Any) -> float | None:
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------- clean rows ---
_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%b %d '%y", "%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%Y/%m/%d")


def parse_day(v: Any, today: date | None = None) -> str | None:
    """The date formats these feeds use → ISO day. 'Dec 05' (Finviz, no year) means the latest past one."""
    s = str(v or "").strip()
    if not s:
        return None
    m = re.match(r"\d{4}-\d{2}-\d{2}", s)
    s = m.group(0) if m else s
    for f in _FORMATS:
        try:
            return datetime.strptime(s, f).date().isoformat()
        except ValueError:
            pass
    today = today or date.today()
    for y in (today.year, today.year - 1):
        try:
            d = datetime.strptime(f"{s} {y}", "%b %d %Y").date()
        except ValueError:
            return None
        if d <= today:
            return d.isoformat()
    return None


_DROP = {"jr", "sr", "ii", "iii", "iv", "rep", "sen", "hon", "mr", "mrs", "ms", "dr", "representative", "senator", "the"}


def name_key(name: Any) -> str:
    """'NOTO ANTHONY J' and 'Anthony Noto' → the same key."""
    words = re.findall(r"[^\W\d_]+", str(name or "").lower())
    return " ".join(sorted(w for w in words if len(w) > 1 and w not in _DROP))


_SRC_RANK = {"sec": 2, "insider": 1, "finviz": 1, "congress": 1}


def to_events(rows: Iterable[dict], today: date | None = None) -> list[dict]:
    """One event per person, ticker, day and side.

    A single order often fills in several pieces, each its own Form 4 line;
    counting those separately would inflate every sample size. When two feeds
    report the same trade the SEC's own data wins."""
    today = today or date.today()
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        day, who, tk = parse_day(r.get("date"), today), name_key(r.get("who")), str(r.get("ticker") or "").upper()
        if r.get("side") not in ("buy", "sell") or not day or not tk or not who or day > today.isoformat():
            continue
        groups[(tk, who, day, r["side"])].append(r)
    out = []
    for (tk, who, day, side), g in groups.items():
        best = max(_SRC_RANK.get(str(r.get("source")), 0) for r in g)
        g = [r for r in g if _SRC_RANK.get(str(r.get("source")), 0) == best]
        if any(r.get("owned_after") is not None for r in g):       # rows stored before that field existed are repeats
            g = [r for r in g if r.get("owned_after") is not None]
        g = list({(r.get("shares"), r.get("price"), r.get("amount_usd"), r.get("owned_after")): r for r in g}.values())
        first = g[0]
        shares = sum(_num(r.get("shares")) or 0 for r in g)
        usd = sum(_num(r.get("amount_usd")) or 0 for r in g)
        after = change = None
        own = [_num(r.get("owned_after")) for r in g]
        if shares and None not in own and len({r.get("ownership") for r in g}) == 1:
            after = max(own) if side == "buy" else min(own)
            before = after - shares if side == "buy" else after + shares
            if before > 0:
                change = round((1 if side == "buy" else -1) * shares / before * 100, 1)
        plans = {r.get("plan_10b5_1") for r in g}
        filed = [d for r in g if (d := parse_day(r.get("disclosed"), today))]
        disclosed = min(filed) if filed else None
        # a feed without the trade date hands over the filing date in its place
        known = all(r.get("trade_date_known", True) for r in g)
        labels = list(dict.fromkeys(str(r.get("amount")) for r in g if r.get("amount")))
        out.append({
            "ticker": tk, "who": str(first.get("who") or "")[:80], "key": who, "role": str(first.get("role") or "")[:60],
            "side": side, "date": day, "disclosed": disclosed if disclosed and disclosed >= day else None,
            "date_known": known, "shares": shares or None, "price": round(usd / shares, 4) if shares and usd else None,
            "usd": round(usd, 2) or None, "amount": labels[0] if len(labels) == 1 else None, "fills": len(g),
            "source": first.get("source"), "url": first.get("url") or "", "owned_after": after, "stake_change_pct": change,
            "new_position": all(r.get("new_position") for r in g),
            "plan": True if plans == {True} else False if False in plans else None,
            "with_exercise": any(r.get("with_exercise") for r in g)})
    return sorted(out, key=lambda e: (e["date"], e["usd"] or 0), reverse=True)


# ------------------------------------------------------------ stored events ---
_SCHEMA = """CREATE TABLE IF NOT EXISTS flow_trades (
    kind TEXT NOT NULL, ticker TEXT NOT NULL, who TEXT NOT NULL, day TEXT NOT NULL, side TEXT NOT NULL,
    j TEXT NOT NULL, PRIMARY KEY (kind, ticker, who, day, side))"""


def _ev_key(e: dict) -> tuple:
    return e["ticker"], e["key"], e["date"], e["side"]


def _better(a: dict, b: dict) -> bool:
    """Is a the fuller account of the same trade? (SEC first, then the one with more of the fills.)"""
    rank = lambda e: (_SRC_RANK.get(str(e.get("source")), 0), e.get("usd") or 0, e.get("disclosed") is not None)  # noqa: E731
    return rank(a) > rank(b)


def remember(kind: str, events: list[dict]) -> int:
    """Add live events to the stored history. Returns how many were new or improved."""
    old = {_ev_key(e): e for e in recall(kind)}
    new = [e for e in events if _ev_key(e) not in old or _better(e, old[_ev_key(e)])]
    if new:
        with db._lock, db.get_conn() as conn:
            conn.executemany("INSERT OR REPLACE INTO flow_trades VALUES (?,?,?,?,?,?)",
                             [(kind, *_ev_key(e), json.dumps(e)) for e in new])
    return len(new)


def recall(kind: str, ticker: str | None = None) -> list[dict]:
    q, args = "SELECT j FROM flow_trades WHERE kind=?", [kind]
    if ticker:
        q, args = q + " AND ticker=?", [kind, ticker.upper()]
    with db._lock, db.get_conn() as conn:
        conn.execute(_SCHEMA)
        return [json.loads(r["j"]) for r in conn.execute(q + " ORDER BY day DESC LIMIT 5000", args).fetchall()]


def _scan_rows() -> list[dict]:
    """The latest scan's rows. A demo scan left over from before going live counts as none."""
    if not _demo() and _scan_was_demo():
        return []
    try:
        from stockfinder import server
        return server._latest_rows() or []
    except Exception:
        return []


def _scan_was_demo() -> bool:
    """The newest scan can still be a demo one just after going live; its trades are invented."""
    try:
        from .jobs import runner
        summ = (runner.result or {}).get("summary")
        if not summ:
            scan = (db.latest_scan("full") or {}).get("scan") or {}
            summ = scan.get("summary")
            summ = json.loads(summ) if isinstance(summ, str) else summ
        return bool((summ or {}).get("used_demo"))
    except Exception:
        return False


def _live_rows(kind: str) -> list[dict]:
    field = "congress_trades" if kind == "congress" else "insider_trades"
    out = [{**t, "ticker": t.get("ticker") or r["ticker"]} for r in _scan_rows() for t in r.get(field) or []]
    try:
        from ..config import CONFIG
        from ..sources import apify
        jobs = CONFIG["apify"].get("jobs") or {}
        for job, items in apify.cached("trades", max_age_hours=24 * 7).items():
            if (jobs.get(job, {}).get("source") == "congress") == (kind == "congress"):
                out += items
    except Exception:
        pass
    return out


def events(kind: str, demo: bool | None = None) -> list[dict]:
    demo = _demo() if demo is None else demo
    if demo:
        from ..seed import demo_flow
        return to_events(demo_flow.congress() if kind == "congress" else demo_flow.insiders())
    remember(kind, to_events(_live_rows(kind)))
    return sorted(recall(kind), key=lambda e: (e["date"], e["usd"] or 0), reverse=True)


# ------------------------------------------------------------- price after ---
_closes: dict[tuple[bool, str], tuple[float, tuple[list[str], list[float]]]] = {}


def closes_for(tickers: Iterable[str], demo: bool) -> tuple[dict[str, tuple[list[str], list[float]]], int]:
    """({ticker: (days, closes)}, how many are still waiting to be fetched)."""
    now, want = time.time(), list(dict.fromkeys(["SPY", *tickers]))
    out, missing = {}, []
    for t in want:
        hit = _closes.get((demo, t))
        if hit and now - hit[0] < (300 if demo else 4 * 3600):
            out[t] = hit[1]
        else:
            missing.append(t)
    batch = missing if demo else missing[:_MAX_NEW_PRICES]
    got = bars_engine.many(batch, "2y", demo=demo) if batch else {}
    for t in batch:
        b = got.get(t)
        pair = ([x["t"] for x in b], [x["c"] for x in b]) if b else ([], [])
        # an unanswered ticker is retried in half an hour rather than on every refresh
        _closes[(demo, t)] = (now if b else now - 3.5 * 3600, pair)
        out[t] = pair
    return out, len(missing) - len(batch)


def _ret(series: tuple[list[str], list[float]], i: int, j: int) -> float | None:
    c = series[1]
    return (c[j] / c[i] - 1) * 100 if 0 <= i < j < len(c) and c[i] else None


def _as_of(series: tuple[list[str], list[float]], day: str) -> int:
    return bisect_right(series[0], day) - 1


def price_marks(e: dict, series: tuple[list[str], list[float]], spy: tuple[list[str], list[float]]) -> dict[str, Any]:
    """Return since the trade and since anyone else could have known, each vs SPY over the same dates.

    The public entry is the first close *after* the disclosure date, since
    filings often land in the evening. `fwd` is the return over the next three
    months from that public entry, only once the three months have passed."""
    days = series[0]
    out: dict[str, Any] = {k: None for k in ("since", "since_x", "pub", "pub_x", "fwd", "fwd_x", "lag")}
    if e.get("disclosed") and e.get("date_known", True):
        out["lag"] = (date.fromisoformat(e["disclosed"]) - date.fromisoformat(e["date"])).days
    if not days or days[0] > e["date"]:
        return out
    last = len(days) - 1

    def vs(i: int, j: int) -> tuple[float | None, float | None]:
        r = _ret(series, i, j)
        if r is None:
            return None, None
        m = _ret(spy, _as_of(spy, days[i]), _as_of(spy, days[j])) if spy[0] else None
        return round(r, 2), round(r - m, 2) if m is not None else None
    i = bisect_left(days, e["date"])
    if e.get("date_known", True):
        out["since"], out["since_x"] = vs(i, last)
    if e.get("disclosed"):
        k = bisect_right(days, e["disclosed"])
        out["pub"], out["pub_x"] = vs(k, last)
        if k + FWD <= last:
            out["fwd"], out["fwd_x"] = vs(k, k + FWD)
    return out


def record(evs: list[dict], field: str) -> dict[str, Any]:
    """Mean, median and hit rate of an excess-return field over the events that have it."""
    xs = [e[field] for e in evs if e.get(field) is not None]
    return {"n": len(xs), "mean": round(statistics.fmean(xs), 1) if xs else None,
            "median": round(statistics.median(xs), 1) if xs else None,
            "hit": round(100 * sum(x > 0 for x in xs) / len(xs)) if xs else None}


# -------------------------------------------------------------- conviction ---
def role_weight(role: str) -> tuple[float, str]:
    r = f" {role.lower()} "
    if re.search(r"\bceo\b|\bcfo\b|chief executive|chief financial|\bpresident\b(?!.*vice)|chair", r) and "vice pres" not in r:
        return 1.0, "top executive"
    if re.search(r"\b(coo|cto|evp|svp|vp|gc)\b|chief|officer|vice pres|counsel|general manager", r):
        return 0.8, "officer"
    if "director" in r:
        return 0.6, "director"
    if "10%" in r or "owner" in r:
        return 0.5, "10% owner"
    return 0.5, "role not given"


def conviction(e: dict, others: list[float]) -> dict[str, Any]:
    """-100..100 for one insider trade, with the reasons.

    Buys: the average of role, dollar size, change in their stake and size
    against their own other trades (whichever of those are known). Sells use the
    same average at 35%, because people sell for taxes, houses and
    diversification; less again when the filing says it was pre-planned or tied
    to an option exercise."""
    parts: list[tuple[str, float]] = []
    w, label = role_weight(e.get("role") or "")
    parts.append((label, w))
    if e.get("usd"):
        parts.append((f"${e['usd']:,.0f}", max(0.0, min(1.0, math.log10(max(e["usd"], 1) / 1e4) / 2.5))))
    ch = e.get("stake_change_pct")
    if ch is not None:
        parts.append((f"stake {ch:+.0f}%", min(1.0, abs(ch) / 25)))
    elif e.get("new_position"):
        parts.append(("first purchase", 0.7))
    if len(others) >= 2 and e.get("usd"):
        ratio = e["usd"] / statistics.median(others)
        parts.append((f"{ratio:.1f}× their usual size", max(0.0, min(1.0, 0.4 + math.log2(max(ratio, 1e-6)) / 4))))
    base = 100 * statistics.fmean(p for _, p in parts)
    why = [p for p, _ in parts]
    if e["side"] == "sell":
        base *= -0.35
        if e.get("plan"):
            base *= 0.3
            why.append("pre-planned (10b5-1)")
        elif e.get("with_exercise"):
            base *= 0.5
            why.append("sold alongside an option exercise")
    return {"score": round(base), "why": why}


def clusters(evs: list[dict], days: int = CLUSTER_DAYS) -> list[dict]:
    """Windows where at least two different insiders of one company bought within `days` days."""
    buys = sorted((e for e in evs if e["side"] == "buy"), key=lambda e: e["date"])
    out, i = [], 0
    while i < len(buys):
        end = (date.fromisoformat(buys[i]["date"]) + timedelta(days=days)).isoformat()
        win = [e for e in buys[i:] if e["date"] <= end]
        who = {e["key"]: e["who"] for e in win}
        if len(who) >= 2:
            out.append({"start": win[0]["date"], "end": win[-1]["date"], "n": len(who), "who": list(who.values()),
                        "usd": round(sum(e["usd"] or 0 for e in win))})
            i += len(win)
        else:
            i += 1
    return out[::-1]


def months_net(evs: list[dict], n: int = 12, today: date | None = None) -> list[list]:
    """[[YYYY-MM, bought $, sold $], …] for the last n calendar months, empty months included."""
    today = today or date.today()
    keys = [f"{(today.year * 12 + today.month - 1 - i) // 12}-{(today.year * 12 + today.month - 1 - i) % 12 + 1:02d}"
            for i in range(n)][::-1]
    tot = {k: [0.0, 0.0] for k in keys}
    for e in evs:
        if e["date"][:7] in tot:
            tot[e["date"][:7]][0 if e["side"] == "buy" else 1] += e["usd"] or 0
    return [[k, round(b), round(s)] for k, (b, s) in tot.items()]


def _score_events(evs: list[dict]) -> None:
    by_person: dict[str, list[dict]] = defaultdict(list)
    for e in evs:
        by_person[e["key"]].append(e)
    for e in evs:
        others = [x["usd"] for x in by_person[e["key"]] if x is not e and x["side"] == e["side"] and x["usd"]]
        e.update(conviction(e, others))


def company_view(tk: str, evs: list[dict], today: date | None = None) -> dict[str, Any]:
    """The insider picture for one company. Needs events already scored."""
    today = today or date.today()
    ago = lambda n: (today - timedelta(days=n)).isoformat()  # noqa: E731
    q, yr = [e for e in evs if e["date"] >= ago(90)], [e for e in evs if e["date"] >= ago(365)]
    net = lambda xs: round(sum((e["usd"] or 0) * (1 if e["side"] == "buy" else -1) for e in xs))  # noqa: E731
    cl = clusters(evs)
    live_cluster = next((c for c in cl if c["end"] >= ago(45)), None)
    raw = sum(e["score"] * 0.5 ** ((today - date.fromisoformat(e["date"])).days / 45) for e in q)
    raw += 25 if live_cluster else 0
    return {"ticker": tk, "conviction": round(100 * math.tanh(raw / 120)) if q else None,
            "buyers": len({e["key"] for e in q if e["side"] == "buy"}),
            "sellers": len({e["key"] for e in q if e["side"] == "sell"}),
            "planned": sum(1 for e in q if e.get("plan")), "net90": net(q), "net365": net(yr), "n": len(evs),
            "cluster": live_cluster, "clusters": cl[:6], "months": months_net(evs, 12, today),
            "last": evs[0]["date"] if evs else None}


def _people(evs: list[dict], limit: int = 60) -> list[dict]:
    g: dict[str, list[dict]] = defaultdict(list)
    for e in evs:
        g[e["key"]].append(e)
    out = []
    for xs in g.values():
        buys = [e for e in xs if e["side"] == "buy"]
        out.append({"who": xs[0]["who"], "role": xs[0]["role"], "tickers": sorted({e["ticker"] for e in xs}),
                    "buys": len(buys), "sells": len(xs) - len(buys), "bought": round(sum(e["usd"] or 0 for e in buys)),
                    "sold": round(sum(e["usd"] or 0 for e in xs if e["side"] == "sell")), "last": xs[0]["date"],
                    "since": record(buys, "since_x"), "fwd": record(buys, "fwd_x")})
    out.sort(key=lambda p: (p["fwd"]["n"], p["buys"], p["bought"]), reverse=True)
    return out[:limit]


# ---------------------------------------------------------------- payloads ---
def _swr(name: str, fn) -> Any:
    return cache.get(("demo:" if _demo() else "live:") + "flow:" + name, 600, fn)


def _mark(evs: list[dict], demo: bool) -> int:
    ordered = list(dict.fromkeys(e["ticker"] for e in evs))
    series, waiting = closes_for(ordered, demo)
    spy = series.get("SPY") or ([], [])
    for e in evs:
        s = series.get(e["ticker"]) or ([], [])
        e.update(price_marks(e, s, spy))
        e["now"] = s[1][-1] if s[1] else None
    return waiting


def _insiders(demo: bool) -> dict[str, Any]:
    evs = events("insider", demo)
    _score_events(evs)
    waiting = _mark(evs, demo)
    names = {r["ticker"]: r.get("name") for r in _scan_rows()}
    g: dict[str, list[dict]] = defaultdict(list)
    for e in evs:
        g[e["ticker"]].append(e)
    comp = [{**company_view(t, xs), "name": names.get(t)} for t, xs in g.items()]
    comp.sort(key=lambda c: (-(c["conviction"] if c["conviction"] is not None else -1000), -abs(c["net90"])))
    since90 = (date.today() - timedelta(days=90)).isoformat()
    q = [e for e in evs if e["date"] >= since90]
    return {"demo": demo, "companies": comp, "events": evs[:400], "total": len(evs), "people": _people(evs),
            "months": months_net(evs), "waiting": waiting, "min_record": MIN_RECORD,
            "totals": {"bought90": round(sum(e["usd"] or 0 for e in q if e["side"] == "buy")),
                       "sold90": round(sum(e["usd"] or 0 for e in q if e["side"] == "sell")),
                       "clusters": sum(1 for c in comp if c["cluster"]),
                       "plan_share": round(100 * sum(1 for e in q if e["side"] == "sell" and e.get("plan"))
                                           / max(1, sum(1 for e in q if e["side"] == "sell")))},
            "buy_record": record([e for e in evs if e["side"] == "buy"], "fwd_x")}


def insiders() -> dict[str, Any]:
    demo = _demo()
    return _swr("insiders", lambda: _insiders(demo))


def insider_company(ticker: str) -> dict[str, Any]:
    """Two years of one company's insider trades. Live, this reads up to 40 Form 4s the first time."""
    tk, demo = ticker.upper(), _demo()

    def build() -> dict[str, Any]:
        note, partial = None, False
        if not demo:
            from ..config import CONFIG
            if CONFIG["extras"].get("sec_insiders"):
                from ..sources import sec
                got = sec.insider_activity(tk, days=730, max_filings=40, max_seconds=30)
                partial = bool(got.get("incomplete"))
                remember("insider", to_events(got.get("trades") or []))
                if got.get("incomplete"):
                    note = "SEC EDGAR was slow or didn't answer for some filings, so this list may be missing trades. Open it again in a few minutes."
                elif not got.get("trades"):
                    note = "SEC EDGAR returned no open-market Form 4 trades for the past two years, or didn't answer."
            else:
                note = "SEC insider data is switched off in Settings, so only trades from other feeds show here."
        evs = [e for e in events("insider", True) if e["ticker"] == tk] if demo else recall("insider", tk)
        _score_events(evs)
        _mark(evs, demo)
        b = bars_engine.get(tk, "2y", demo=demo)
        return {**company_view(tk, evs), "demo": demo, "events": evs[:120], "people": _people(evs, 20),
                "closes": [[x["t"], round(x["c"], 2)] for x in b], "note": note, "incomplete": partial, "min_record": MIN_RECORD}
    key = ("demo:" if demo else "live:") + "flow:ins:" + tk
    out = cache.get(key, 1800, build)
    if out.get("incomplete"):
        cache.invalidate(key)          # the next look carries on from the filings already read
    return out


def member_view(xs: list[dict], sectors: dict[str, str]) -> dict[str, Any]:
    """One member of Congress. Return records count buys only: a sale has no return to measure."""
    buys = [e for e in xs if e["side"] == "buy"]
    lags = [e["lag"] for e in xs if e.get("lag") is not None]
    count: dict[str, int] = defaultdict(int)
    sec: dict[str, int] = defaultdict(int)
    for e in xs:
        count[e["ticker"]] += 1
        sec[sectors.get(e["ticker"]) or "Unknown"] += 1
    rank = lambda d: sorted(d.items(), key=lambda kv: -kv[1])  # noqa: E731
    return {"who": xs[0]["who"], "key": xs[0]["key"], "role": xs[0]["role"], "n": len(xs), "buys": len(buys), "sells": len(xs) - len(buys),
            "usd": round(sum(e["usd"] or 0 for e in xs)), "lag": round(statistics.median(lags)) if lags else None,
            "lag_n": len(lags), "late": sum(1 for x in lags if x > LATE_DAYS), "last": xs[0]["date"],
            "since": record(buys, "since_x"), "pub": record(buys, "pub_x"), "fwd": record(buys, "fwd_x"),
            "top": rank(count)[:5], "sectors": rank(sec)[:4]}


def _congress(demo: bool) -> dict[str, Any]:
    evs = events("congress", demo)
    waiting = _mark(evs, demo)
    sectors = _sectors({e["ticker"] for e in evs}, demo)
    g: dict[str, list[dict]] = defaultdict(list)
    for e in evs:
        e["sector"] = sectors.get(e["ticker"])
        g[e["key"]].append(e)
    members = sorted((member_view(xs, sectors) for xs in g.values()), key=lambda m: -m["n"])
    names: dict[str, dict] = {}
    cut = (date.today() - timedelta(days=120)).isoformat()
    for e in evs:
        if (e["disclosed"] or e["date"]) >= cut:
            x = names.setdefault(e["ticker"], {"ticker": e["ticker"], "buy": 0, "sell": 0, "who": set()})
            x[e["side"]] += 1
            x["who"].add(e["key"])
    top = sorted(({**x, "who": len(x["who"])} for x in names.values()), key=lambda x: -(x["buy"] + x["sell"]))[:14]
    lags = [e["lag"] for e in evs if e.get("lag") is not None]
    buys = [e for e in evs if e["side"] == "buy"]
    return {"demo": demo, "members": members, "events": evs[:500], "total": len(evs), "names": top, "waiting": waiting,
            "min_record": MIN_RECORD, "lag": round(statistics.median(lags)) if lags else None, "lag_n": len(lags),
            "late": sum(1 for x in lags if x > LATE_DAYS), "since": record(buys, "since_x"), "pub": record(buys, "pub_x"),
            "fwd": record(buys, "fwd_x")}


def congress() -> dict[str, Any]:
    demo = _demo()
    return _swr("congress", lambda: _congress(demo))


def _sectors(tickers: Iterable[str], demo: bool, lookup: bool = False) -> dict[str, str]:
    tks = list(tickers)
    if demo:
        from ..seed.demo_flow import SECTORS
        return {t: SECTORS[t] for t in tks if t in SECTORS}
    from . import risk
    try:
        got = risk.sectors_for(tks, demo=False, lookup=lookup)
        return {t: s for t, s in got.items() if s != risk.UNKNOWN}
    except Exception:
        return {}


# -------------------------------------------------------------- confluence ---
LEAN = 0.15
_REC = {"strong_buy": 1.0, "buy": 0.5, "outperform": 0.5, "hold": 0.0, "neutral": 0.0, "underperform": -0.5, "sell": -1.0,
        "strong_sell": -1.0}


def _label(x: float) -> str:
    return "bull" if x >= LEAN else "bear" if x <= -LEAN else "flat"


def options_lean(flow: dict | None) -> dict | None:
    """Call-versus-put skew from the nearest expiry; halved when nothing unusual traded."""
    if not flow or flow.get("flow_skew") is None:
        return None
    x = float(flow["flow_skew"]) * (1 if flow.get("unusual_count") else 0.5)
    why = f"C/P volume {flow['call_put_ratio']}" if flow.get("call_put_ratio") is not None else "volume skew"
    if flow.get("unusual_count"):
        why += (f", {flow['unusual_count']} unusual prints (calls ${(flow.get('unusual_call_premium') or 0) / 1e3:,.0f}K, "
                f"puts ${(flow.get('unusual_put_premium') or 0) / 1e3:,.0f}K)")
    return {"x": round(max(-1, min(1, x)), 2), "why": why}


def analyst_lean(rec_key: str | None, target: float | None, price: float | None) -> dict | None:
    parts, why = [], []
    if rec_key in _REC:
        parts.append(_REC[rec_key])
        why.append(rec_key.replace("_", " "))
    if target and price:
        up = (target / price - 1) * 100
        parts.append(max(-1.0, min(1.0, up / 40)))
        why.append(f"average target {up:+.0f}% away")
    return {"x": round(statistics.fmean(parts), 2), "why": ", ".join(why)} if parts else None


def congress_lean(evs: list[dict], today: date | None = None) -> dict | None:
    """Trades disclosed in the last 120 days. One small trade barely moves it."""
    cut = ((today or date.today()) - timedelta(days=120)).isoformat()
    xs = [e for e in evs if (e["disclosed"] or e["date"]) >= cut]
    if not xs:
        return None
    b, s = [e for e in xs if e["side"] == "buy"], [e for e in xs if e["side"] == "sell"]
    x = math.tanh((len(b) - 0.6 * len(s)) / 4)
    return {"x": round(x, 2), "why": f"{len(b)} buys, {len(s)} sells by {len({e['key'] for e in xs})} member"
                                     f"{'s' if len({e['key'] for e in xs}) != 1 else ''} in 120 days"}


def insider_lean(view: dict | None) -> dict | None:
    if not view or view.get("conviction") is None:
        return None
    why = f"{view['buyers']} buying, {view['sellers']} selling, net ${view['net90'] / 1e6:+.1f}M in 90 days".replace("$+", "+$").replace("$-", "-$")
    if view["cluster"]:
        why += f"; {view['cluster']['n']} bought within {CLUSTER_DAYS} days"
    if view["planned"]:
        why += f"; {view['planned']} pre-planned"
    return {"x": round(view["conviction"] / 100, 2), "why": why}


CHANNELS = ("insider", "congress", "options", "analyst")


def agreement(ch: dict[str, dict | None]) -> dict[str, Any]:
    """How the channels that have an opinion line up. Neutral and missing ones don't vote."""
    lean = {k: _label(v["x"]) for k, v in ch.items() if v}
    bulls, bears = sum(v == "bull" for v in lean.values()), sum(v == "bear" for v in lean.values())
    kind = "conflict" if bulls and bears else "bull" if bulls >= 2 else "bear" if bears >= 2 else "single" if bulls or bears else "flat"
    return {"kind": kind, "bulls": bulls, "bears": bears, "covered": len(lean),
            "net": round(sum(v["x"] for v in ch.values() if v) / max(1, len(lean)), 2)}


def _confluence(demo: bool) -> dict[str, Any]:
    ins, con = insiders() if demo == _demo() else _insiders(demo), events("congress", demo)
    views = {c["ticker"]: c for c in ins["companies"]}
    by_tk: dict[str, list[dict]] = defaultdict(list)
    for e in con:
        by_tk[e["ticker"]].append(e)
    rows = {r["ticker"]: r for r in _scan_rows()}
    try:
        held, watched = {h["ticker"] for h in db.list_holdings()}, {w["ticker"] for w in db.list_watch()}
    except Exception:
        held, watched = set(), set()
    out = []
    for tk in dict.fromkeys([*rows, *views, *by_tk]):
        r = rows.get(tk) or {}
        flow, rec, tgt, px = r.get("options"), r.get("rec_key"), r.get("target_mean"), r.get("price")
        if demo:
            from ..seed import demo_flow
            from ..sources import yahoo_plus
            px = px or demo_flow._spot(tk)
            if not rec and tk in demo_flow.ANALYSTS and px:
                rec, tgt = demo_flow.ANALYSTS[tk][0], px * demo_flow.ANALYSTS[tk][1]
            flow = flow or yahoo_plus.summarise_chain(demo_flow.option_payload(tk)) or None
        ch = {"insider": insider_lean(views.get(tk)), "congress": congress_lean(by_tk.get(tk) or []),
              "options": options_lean(flow), "analyst": analyst_lean(rec, tgt, px)}
        if not any(ch.values()):
            continue
        for v in ch.values():
            if v:
                v["lean"] = _label(v["x"])
        tech = r.get("tech") or {}
        out.append({"ticker": tk, "name": r.get("name"), "sector": r.get("sector"), "price": px,
                    "rating": r.get("rating"), "score": r.get("score"), "ch": ch, **agreement(ch),
                    "trend": tech.get("trend_label") or tech.get("trend"), "held": tk in held, "watched": tk in watched})
    order = {"bull": 0, "bear": 1, "conflict": 2, "single": 3, "flat": 4}
    out.sort(key=lambda x: (order[x["kind"]], -max(x["bulls"], x["bears"]), -abs(x["net"])))
    return {"demo": demo, "rows": out, "counts": {k: sum(x["kind"] == k for x in out) for k in order}, "lean_at": LEAN}


def confluence() -> dict[str, Any]:
    demo = _demo()
    return _swr("confluence", lambda: _confluence(demo))


# ------------------------------------------------------- background upkeep ---
def on_scan(result: dict) -> None:
    """File the scan's insider and Congress rows, and refresh the pages built on them."""
    cache.invalidate("live:flow:", "demo:flow:")
    if _demo() or (result.get("summary") or {}).get("used_demo"):
        return
    for kind in ("insider", "congress"):
        try:
            events(kind, False)
        except Exception:
            pass


_tried: dict[str, dict[str, tuple[int, float]]] = {}      # day -> job -> (attempts, earliest next try)
_DONE = (99, math.inf)
_RETRY_S = 35 * 60          # longer than the 30 minutes a failed option chain is remembered


def _due(jobs: dict[str, tuple[int, float]], key: str) -> bool:
    n, at = jobs.get(key, (0, 0.0))
    return n < 4 and time.time() >= at


def _attempt(jobs: dict[str, tuple[int, float]], key: str, fn: Callable[[], Any]) -> None:
    """A failed try is repeated later the same day, a few times, instead of losing the day."""
    jobs[key] = (jobs.get(key, (0, 0.0))[0] + 1, time.time() + _RETRY_S)
    try:
        if fn():
            jobs[key] = _DONE
    except Exception:
        pass


def _followed() -> list[str]:
    tks = [h["ticker"] for h in db.list_holdings()] + [w["ticker"] for w in db.list_watch()]
    with db._lock, db.get_conn() as conn:
        conn.execute(options_lab._SCHEMA)
        tks += [r["ticker"] for r in conn.execute(
            "SELECT ticker, MAX(day) d FROM options_iv_daily GROUP BY ticker ORDER BY d DESC LIMIT 30")]
    return list(dict.fromkeys(t.upper() for t in tks))[:40]


def tick() -> None:
    """Every ~5 minutes while live: a few tickers' daily IV snapshot, and the
    pre-report implied move for held and watched names, so both histories fill
    in without anyone having to open the page."""
    if _demo():
        return
    day = options_lab._trading_day()
    if not day:
        return
    jobs = _tried.setdefault(day, {})
    for old in [d for d in _tried if d != day]:
        _tried.pop(old, None)
    for tk in [t for t in _followed() if _due(jobs, "iv:" + t)][:4]:
        _attempt(jobs, "iv:" + tk, lambda tk=tk: options_lab.snapshot_iv(tk))
    try:
        from stockfinder import server
        from ..sources import earnings_moves
        mine = {h["ticker"] for h in db.list_holdings()} | {w["ticker"] for w in db.list_watch()}
        soon = (date.today() + timedelta(days=3)).isoformat()
        for r in [r for r in server._earnings_cal() if r["ticker"] in mine and day <= (r.get("date") or "") <= soon
                  and _due(jobs, "er:" + r["ticker"])][:4]:
            _attempt(jobs, "er:" + r["ticker"], lambda r=r: earnings_moves.enrich([r])[0]["implied_move_pct"])
    except Exception:
        pass
