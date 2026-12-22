"""The watchlist desk: each watched name with its technicals, signal, events and
how it has done since it was added, plus groups, bulk add and the archive of
names that were dropped (and what they did afterwards).

The price a name was added (or removed) at is stored from live quotes only. In
demo mode the same numbers are worked out from sample bars and never saved.
"""
from __future__ import annotations

import bisect
import json
import re
from datetime import date, datetime, timedelta
from typing import Any

from .. import db
from . import bars as bars_engine
from . import rules, ta
from .rules import RuleError, Tape, clean_ticker  # noqa: F401  (clean_ticker is used by server.py)

COLORS = ["#1FA3CC", "#9B6BFF", "#D98A1F", "#E255B4", "#17A673", "#FF4D78", "#3D8BFF", "#8A82AE"]
REASONS = {"thesis": "Thesis broke", "bought": "Bought it", "price": "Too expensive", "better": "Better idea",
           "bored": "Lost interest", "tidy": "Tidying up"}
MAX_GROUPS, MAX_WATCH = 24, 300
UNDO_WINDOW = timedelta(minutes=15)
NOTE_OLD_DAYS, NOTE_MOVE_DAYS, NOTE_MOVE_PCT = 60, 7, 15.0
MIN_DAYS_AWAY, AWAY_PCT = 5, 5.0


# ================================================================== prices ==
def price_at(at: str, tape: Tape, quote_px: float | None = None) -> tuple[float | None, bool]:
    """(price at that moment, is it final?). Within the hour it's the live quote;
    otherwise the close of that day, final once a later bar exists."""
    d = rules._dt(at)
    if d is None:
        return None, False
    if quote_px and rules._now() - d < timedelta(hours=1):
        return quote_px, True
    i = bisect.bisect_right(tape.t, rules.et_day(at)) - 1
    if i < 0:
        return None, False
    return tape.c[i], i < len(tape.c) - 1


def stamp_prices(demo: bool) -> int:
    """Fill in missing added / removed prices. Live only; safe to call often."""
    if demo or rules._demo_mode():
        return 0
    with db.get_conn() as conn:
        added = [db.row_to_dict(r) for r in conn.execute("SELECT ticker, created_at FROM watchlist WHERE added_price IS NULL LIMIT 25")]
        gone = [db.row_to_dict(r) for r in conn.execute("SELECT id, ticker, removed_at FROM watch_archive WHERE removed_price IS NULL ORDER BY id DESC LIMIT 25")]
    n = 0
    for table, row in [("w", r) for r in added] + [("a", r) for r in gone]:
        at = row["created_at" if table == "w" else "removed_at"]
        try:
            px, spy = _stamp_one(row["ticker"], at)
        except Exception:
            continue
        if px is None:
            continue
        with db._lock, db.get_conn() as conn:
            if table == "w":
                conn.execute("UPDATE watchlist SET added_price=?, added_spy=? WHERE ticker=? AND created_at=? AND added_price IS NULL",
                             (px, spy, row["ticker"], at))
            else:
                conn.execute("UPDATE watch_archive SET removed_price=?, removed_spy=? WHERE id=?", (px, spy, row["id"]))
        n += 1
    return n


def _stamp_one(tk: str, at: str) -> tuple[float | None, float | None]:
    from ..sources import market
    d = rules._dt(at)
    if d is None:
        return None, None
    age = rules._now() - d
    fresh = age < timedelta(hours=1)
    rng = "1y" if age.days < 350 else "2y" if age.days < 700 else "5y"
    got = []
    for t in (tk, "SPY"):
        q = market.quote(t) if fresh else None
        px, final = price_at(at, Tape(bars_engine.get(t, rng, False)), rules._num((q or {}).get("price")))
        got.append(px if final else None)
    return got[0], got[1]


def _since(price: float | None, spy_px: float | None, at: str, tape: Tape, quote_px: float | None) -> dict:
    """Move since `at`, and against SPY over the same stretch."""
    out: dict[str, Any] = {"from": None, "pct": None, "vs_spy": None, "days": None}
    if not tape.c:
        return out
    day = rules.et_day(at)
    base = rules._split_safe(price, tape, at) if price else price_at(at, tape, quote_px)[0]
    if not base:
        return out
    pct = (tape.c[-1] / base - 1) * 100
    out.update({"from": round(base, 4), "pct": round(pct, 2), "days": sum(1 for t in tape.t if t > day)})
    a, b = spy_px or tape.spy_at(day), tape.spy_at(tape.t[-1])
    if a and b and out["days"]:           # same-day comparisons are just noise
        out["vs_spy"] = round(pct - (b / a - 1) * 100, 2)
    return out


# ==================================================================== desk ==
def _groups(conn) -> tuple[list[dict], dict[str, list[int]]]:
    gs = [db.row_to_dict(r) for r in conn.execute("SELECT id, name, color FROM watch_groups ORDER BY name")]
    mem: dict[str, list[int]] = {}
    for r in conn.execute("SELECT m.group_id, m.ticker FROM watch_members m JOIN watchlist w ON w.ticker=m.ticker"):
        mem.setdefault(r["ticker"], []).append(r["group_id"])
    for g in gs:
        g["n"] = sum(g["id"] in v for v in mem.values())
    return gs, mem


def note_status(w: dict, tape: Tape, now: datetime | None = None) -> dict:
    """Is the note still current? Flags notes that are old, or that the price has left behind."""
    now = now or rules._now()
    if not (w.get("note") or "").strip():
        return {"state": "none", "age": None, "move": None}
    at = w.get("note_at") or w["created_at"]
    d = rules._dt(at)
    age = (now - d).days if d else None
    base = price_at(at, tape)[0] if tape.c else None
    move = round((tape.c[-1] / base - 1) * 100, 1) if base else None
    old = age is not None and (age >= NOTE_OLD_DAYS or (age >= NOTE_MOVE_DAYS and move is not None and abs(move) >= NOTE_MOVE_PCT))
    return {"state": "stale" if old else "ok", "age": age, "move": move}


_snap_memo: dict[str, tuple[Any, dict | None]] = {}


def _snapshot(tk: str, tape: Tape, spy: list[dict]) -> dict | None:
    key = (tape.t[-1], tape.c[-1], len(tape.c), spy[-1]["c"] if spy else 0) if tape.c else None
    hit = _snap_memo.get(tk)
    if hit and hit[0] == key:
        return hit[1]
    snap = ta.snapshot(tape.bars, spy)
    if len(_snap_memo) > 600:
        _snap_memo.clear()
    _snap_memo[tk] = (key, snap)
    return snap


def payload() -> dict:
    demo, now = rules._demo_mode(), rules._now()
    stamp_prices(demo)
    rows = db.list_watch()
    tks = [r["ticker"] for r in rows]
    tapes, quotes = rules._tapes(tks, False, demo)
    spy = bars_engine.get("SPY", "1y", demo) if tks else []
    scan = rules._scan_ctx(demo, now)
    nrules = rules.counts_by_ticker(tks)
    earn = _earnings()
    week = (now - timedelta(days=7)).isoformat()
    with db.get_conn() as conn:
        groups, mem = _groups(conn)
        fired = {r["ticker"]: r["n"] for r in conn.execute(
            "SELECT ticker, COUNT(*) n FROM alerts_log WHERE created_at>=? AND (COALESCE(demo,0)=0 OR ?) GROUP BY ticker", (week, int(demo)))}
        dropped = conn.execute("SELECT COUNT(DISTINCT ticker) FROM watch_archive WHERE ticker NOT IN (SELECT ticker FROM watchlist)").fetchone()[0]
    today, out = rules._today_et(), []
    for w in rows:
        tk = w["ticker"]
        tape, q, s = tapes[tk], quotes.get(tk) or {}, scan["rows"].get(tk) or {}
        px = tape.c[-1] if tape.c else rules._num(q.get("price"))
        year = tape.bars[-252:]
        lo, hi = (min(b["l"] for b in year), max(b["h"] for b in year)) if len(year) >= 20 else (q.get("year_low"), q.get("year_high"))
        day = rules._num(q.get("day_change_pct"))
        c = tape.c
        out.append({
            "ticker": tk, "name": s.get("name"), "target": w["target_price"], "note": w["note"] or "", "created_at": w["created_at"],
            "price": px, "day": day if day is not None else ta.change(c, 1), "d5": ta.change(c, 5), "m1": ta.change(c, 21), "m3": ta.change(c, 63),
            "spark": [round(x, 4) for x in c[-30:]], "low": lo, "high": hi,
            "to_target": round((w["target_price"] / px - 1) * 100, 2) if w["target_price"] and px else None,
            "since": _since(w["added_price"], w["added_spy"], w["created_at"], tape, rules._num(q.get("price"))),
            "note_info": note_status(w, tape, now), "tech": _snapshot(tk, tape, spy) if tape.c else None,
            "groups": mem.get(tk, []), "rules": nrules.get(tk, 0), "alerts7": fired.get(tk, 0),
            "sig": {k: s.get(k) for k in ("score", "rating", "mentions", "prior_mentions", "social_sentiment", "smart_money", "quality_score", "is_degen")} if s else None,
            "fund": {"market_cap": s.get("market_cap") or q.get("market_cap"), "sector": s.get("sector"), "short_pct": s.get("short_pct_float"),
                     "target_mean": s.get("target_mean"), "rec": s.get("rec_key"), "grade": (s.get("quality") or {}).get("grade"),
                     "quality": s.get("quality_score")} if s or q.get("market_cap") else None,
            "events": _events(tk, s, earn, today),
        })
    return {"rows": out, "groups": groups, "colors": COLORS, "reasons": REASONS, "dropped": dropped, "demo": demo,
            "scan_at": None if scan["key"] is None else db.latest_scan("full")["scan"]["ran_at"], "has_calendar": bool(earn)}


def _earnings() -> dict[str, str]:
    return rules._earnings_map([{"conds": [{"type": "earnings"}]}]) or {}


def _events(tk: str, s: dict, earn: dict[str, str], today: date) -> dict:
    raw = earn.get(tk) or str(s.get("earnings_date") or "")[:10]
    try:
        days = (date.fromisoformat(raw) - today).days if raw else None
    except ValueError:
        days = None
    ins = s.get("insider_trades") or []
    return {"earnings": raw if days is not None and days >= 0 else None, "earnings_days": days if days is not None and days >= 0 else None,
            "ins_buys": sum(t.get("side") == "buy" for t in ins), "ins_sells": sum(t.get("side") == "sell" for t in ins),
            "congress": len(s.get("congress_trades") or []), "dilution": bool(s.get("dilution_risk")),
            "unusual": (s.get("options") or {}).get("unusual_count") or 0}


# ================================================================= editing ==
def _watched(tk: str) -> dict:
    with db.get_conn() as conn:
        r = conn.execute("SELECT * FROM watchlist WHERE ticker=?", (tk,)).fetchone()
    if not r:
        raise RuleError(f"{tk} isn't on your watchlist.")
    return db.row_to_dict(r)


def update(b: dict) -> dict:
    """Edit target and/or note. Blank clears. `keep: true` marks a note as still right."""
    tk = clean_ticker(b.get("ticker"))
    w = _watched(tk)
    sets: dict[str, Any] = {}
    if "target" in b:
        t = None if b["target"] in (None, "") else rules._num(b["target"])
        if b["target"] not in (None, "") and (t is None or not 0 < t < 1e7):
            raise RuleError("Target should be a price above $0.")
        sets["target_price"] = t
    if "note" in b:
        note = str(b["note"] or "").strip()[:1000]
        if note != (w["note"] or ""):
            sets.update(note=note, note_at=db.now_iso())
    if b.get("keep"):
        sets["note_at"] = db.now_iso()
    if sets:
        with db._lock, db.get_conn() as conn:
            conn.execute(f"UPDATE watchlist SET {','.join(k + '=?' for k in sets)} WHERE ticker=?", (*sets.values(), tk))
            if "target_price" in sets:      # a new target starts its cross check from scratch
                conn.execute("DELETE FROM kv WHERE k IN (?,?)", (f"watch_last:{tk}", f"watch_last:demo:{tk}"))
    return {"ok": True}


def parse_tickers(text: str) -> tuple[list[str], list[str]]:
    """Tickers from pasted text: lists, columns, $cashtags, broker exports.
    Lower-case words are only read as tickers when nothing is in capitals, so
    pasting a sentence doesn't add "and" and "the"."""
    toks = [t.strip(".-") for t in re.split(r"[\s,;|/\t\"'()\[\]:]+", text or "")]
    toks = [t for t in toks if t]
    cash = [t for t in toks if t.startswith("$") and t[1:2].isalpha()]
    one_each = all(len(x.split()) <= 1 for x in re.split(r"[,;|\t\n]+", text or ""))
    if cash and not one_each:            # a post or a sentence: trust the $ signs only
        toks = cash
    elif cash:
        toks = [t for t in toks if t in cash or t.isupper()]
    elif any(t.isupper() for t in toks):
        toks = [t for t in toks if t.isupper()]
    good, bad = [], []
    for t in toks:
        tk = t.lstrip("$").upper()
        (good if re.match(r"^[A-Z]{1,6}([.\-][A-Z]{1,3})?$", tk) else bad).append(tk)
    return list(dict.fromkeys(good)), list(dict.fromkeys(bad))[:20]


def bulk_add(b: dict) -> dict:
    good, bad = parse_tickers(str(b.get("text") or "")[:20000])
    if not good:
        raise RuleError("No tickers found in that text.")
    have = {w["ticker"] for w in db.list_watch()}
    new = [t for t in good if t not in have]
    room = max(0, MAX_WATCH - len(have))
    if b.get("dry"):
        return {"new": new[:room], "already": [t for t in good if t in have], "skipped": bad, "over": len(new[room:])}
    gid = _gid(b["group"]) if b.get("group") else None
    for t in new[:room]:
        db.add_watch(t)
        on_add(t)
    if gid:
        with db._lock, db.get_conn() as conn:
            conn.executemany("INSERT OR IGNORE INTO watch_members (group_id, ticker) VALUES (?,?)",
                             [(gid, t) for t in good if t in have or t in new[:room]])
    return {"ok": True, "new": new[:room], "already": [t for t in good if t in have], "skipped": bad, "over": len(new[room:])}


def _gid(v: Any) -> int:
    x = rules._num(v)
    if x is not None and 0 < x < 1e12:
        with db.get_conn() as conn:
            if conn.execute("SELECT 1 FROM watch_groups WHERE id=?", (int(x),)).fetchone():
                return int(x)
    raise RuleError("That group no longer exists.")


def save_group(b: dict) -> dict:
    name = " ".join(str(b.get("name") or "").split())[:30]
    if not name:
        raise RuleError("Give the group a name.")
    gid = _gid(b["id"]) if b.get("id") else None
    with db._lock, db.get_conn() as conn:
        clash = conn.execute("SELECT id FROM watch_groups WHERE name=?", (name,)).fetchone()
        if clash and clash["id"] != gid:
            raise RuleError(f"You already have a group called {name}.")
        n = conn.execute("SELECT COUNT(*) FROM watch_groups").fetchone()[0]
        color = b.get("color") if b.get("color") in COLORS else None
        if gid:
            conn.execute("UPDATE watch_groups SET name=?, color=COALESCE(?,color) WHERE id=?", (name, color, gid))
        else:
            if n >= MAX_GROUPS:
                raise RuleError(f"{MAX_GROUPS} groups is the limit.")
            gid = conn.execute("INSERT INTO watch_groups (name, color, created_at) VALUES (?,?,?)",
                               (name, color or COLORS[n % len(COLORS)], db.now_iso())).lastrowid
    return {"ok": True, "id": gid}


def delete_group(b: dict) -> dict:
    gid = _gid(b.get("id"))
    with db._lock, db.get_conn() as conn:
        conn.execute("DELETE FROM watch_members WHERE group_id=?", (gid,))
        conn.execute("DELETE FROM watch_groups WHERE id=?", (gid,))
        n = conn.execute("SELECT COUNT(*) FROM alert_rules WHERE scope='group' AND scope_value=?", (str(gid),)).fetchone()[0]
    return {"ok": True, "rules_orphaned": n}


def set_member(b: dict) -> dict:
    tk, gid = clean_ticker(b.get("ticker")), _gid(b.get("group"))
    _watched(tk)
    with db._lock, db.get_conn() as conn:
        if b.get("on"):
            conn.execute("INSERT OR IGNORE INTO watch_members (group_id, ticker) VALUES (?,?)", (gid, tk))
        else:
            conn.execute("DELETE FROM watch_members WHERE group_id=? AND ticker=?", (gid, tk))
    return {"ok": True}


# ================================================================= archive ==
def _reason(b: dict) -> tuple[str | None, str]:
    r = b.get("reason") or None
    if r is not None and r not in REASONS:
        raise RuleError("Pick one of the listed reasons.")
    return r, str(b.get("detail") or "").strip()[:500]


def archive(b: dict) -> dict:
    tk = clean_ticker(b.get("ticker"))
    _watched(tk)
    return {"ok": True, "id": db.delete_watch(tk, *_reason(b))}


def set_reason(b: dict) -> dict:
    r, detail = _reason(b)
    with db._lock, db.get_conn() as conn:
        if not conn.execute("UPDATE watch_archive SET reason=?, detail=? WHERE id=?", (r, detail, _int(b.get("id")))).rowcount:
            raise RuleError("That entry no longer exists.")
    return {"ok": True}


def _int(v: Any) -> int:
    x = rules._num(v)
    return int(x) if x is not None and 0 < x < 1e12 else 0


def _put_back(conn, a: Any) -> None:
    """Give a re-added name back its original date, price, note and groups."""
    w = json.loads(a["watch"])
    conn.execute("""UPDATE watchlist SET created_at=?, added_price=?, added_spy=?, note_at=?,
                    target_price=COALESCE(target_price, ?), note=CASE WHEN COALESCE(note,'')='' THEN ? ELSE note END WHERE ticker=?""",
                 (w["created_at"], w.get("added_price"), w.get("added_spy"), w.get("note_at"), w.get("target_price"), w.get("note") or "", a["ticker"]))
    conn.executemany("INSERT OR IGNORE INTO watch_members (group_id, ticker) SELECT id, ? FROM watch_groups WHERE id=?",
                     [(a["ticker"], g) for g in json.loads(a["groups"] or "[]")])
    conn.execute("DELETE FROM watch_archive WHERE id=?", (a["id"],))


def on_add(tk: str) -> None:
    """After a plain add: if the name was removed minutes ago this is an undo, so
    restore its history rather than starting the clock again."""
    with db._lock, db.get_conn() as conn:
        a = conn.execute("SELECT * FROM watch_archive WHERE ticker=? ORDER BY id DESC LIMIT 1", (tk,)).fetchone()
        w = conn.execute("SELECT created_at FROM watchlist WHERE ticker=?", (tk,)).fetchone()
        d = rules._dt(a["removed_at"]) if a else None
        if a and w and d and w["created_at"] >= a["removed_at"] and rules._now() - d < UNDO_WINDOW:
            _put_back(conn, a)


def restore(b: dict) -> dict:
    with db.get_conn() as conn:
        a = conn.execute("SELECT * FROM watch_archive WHERE id=?", (_int(b.get("id")),)).fetchone()
    if not a:
        raise RuleError("That entry no longer exists.")
    if b.get("fresh"):                # back on the list as a new idea; the old exit stays on record
        w = json.loads(a["watch"])
        now = next((x for x in db.list_watch() if x["ticker"] == a["ticker"]), {})      # it may be back already, with newer notes
        db.add_watch(a["ticker"], now.get("target_price") or w.get("target_price"), now.get("note") or w.get("note") or "")
        return {"ok": True, "ticker": a["ticker"]}
    db.add_watch(a["ticker"])
    with db._lock, db.get_conn() as conn:
        _put_back(conn, a)
    return {"ok": True, "ticker": a["ticker"]}


def verdict(since: dict) -> str:
    """dodged / away / flat, judged against SPY when we can."""
    x = since["vs_spy"] if since["vs_spy"] is not None else since["pct"]
    if x is None or (since["days"] or 0) < MIN_DAYS_AWAY:
        return "early"
    return "away" if x >= AWAY_PCT else "dodged" if x <= -AWAY_PCT else "flat"


def archive_view() -> dict:
    """Dropped names that aren't back on the list, with how they did since."""
    demo = rules._demo_mode()
    stamp_prices(demo)
    with db.get_conn() as conn:
        rows = [db.row_to_dict(r) for r in conn.execute(
            """SELECT * FROM watch_archive WHERE id IN (SELECT MAX(id) FROM watch_archive GROUP BY ticker)
               AND ticker NOT IN (SELECT ticker FROM watchlist) ORDER BY removed_at DESC LIMIT 60""")]
    tapes, quotes = rules._tapes([r["ticker"] for r in rows], False, demo)
    out = []
    for r in rows:
        w, tape = json.loads(r["watch"]), tapes[r["ticker"]]
        px = rules._num((quotes.get(r["ticker"]) or {}).get("price"))
        s = _since(r["removed_price"], r["removed_spy"], r["removed_at"], tape, px)
        out.append({"id": r["id"], "ticker": r["ticker"], "removed_at": r["removed_at"], "added_at": w.get("created_at"), "reason": r["reason"],
                    "detail": r["detail"], "note": w.get("note") or "", "target": w.get("target_price"), "price": tape.c[-1] if tape.c else px,
                    "since": s, "verdict": verdict(s)})
    by = []
    for k in [*REASONS, None]:
        g = [x for x in out if x["reason"] == k and x["verdict"] != "early"]
        xs = [x["since"]["vs_spy"] for x in g if x["since"]["vs_spy"] is not None]
        if g:
            by.append({"reason": k, "n": len(g), "avg_vs_spy": round(sum(xs) / len(xs), 2) if xs else None,
                       "away": sum(x["verdict"] == "away" for x in g), "dodged": sum(x["verdict"] == "dodged" for x in g)})
    return {"rows": out, "by_reason": by, "reasons": REASONS, "demo": demo, "min_days": MIN_DAYS_AWAY, "band": AWAY_PCT}
