"""The "your story" thread for one ticker: everything that happened with it in YOUR data,
as one chronological thread (scans, rating changes, watchlist, journal, holdings,
broker share changes, alerts, desk chats, compare uses).

Read-only over the other modules' tables: every section is optional, so a
missing table (a module never initialised, an older DB) just contributes
nothing. The only table this module owns is `story_events`, a tiny log for
things nothing else records (share-count changes seen between broker syncs,
watchlist removals, Compare uses).
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any

from stockfinder import db

_SCHEMA = """
CREATE TABLE IF NOT EXISTS story_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    ticker TEXT NOT NULL,
    kind TEXT NOT NULL,            -- shares_change | watch_remove | compare
    detail TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_story_tk ON story_events(ticker, ts);
"""

# kinds the browser may log (everything else is derived from other tables)
CLIENT_KINDS = {"watch_remove", "compare"}
RANK = {"Avoid": 0, "Neutral": 1, "Watch": 2, "Buy": 3, "Strong Buy": 4}
TICKER_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")
_lock = threading.Lock()
_inited_for: str | None = None


def init_tables() -> None:
    global _inited_for
    key = str(db.DB_PATH)
    if _inited_for == key:
        return
    with _lock, db.get_conn() as conn:
        conn.executescript(_SCHEMA)
    _inited_for = key


def clean_ticker(t: Any) -> str | None:
    s = str(t or "").strip().upper().lstrip("$")
    return s if TICKER_RE.match(s) else None


def log_event(ticker: str, kind: str, detail: str = "", ts: str | None = None) -> None:
    init_tables()
    with _lock, db.get_conn() as conn:
        conn.execute("INSERT INTO story_events (ts, ticker, kind, detail) VALUES (?,?,?,?)",
                     (ts or db.now_iso(), ticker, kind, str(detail or "")[:300]))


# ------------------------------------------------------------------ helpers --
def _parse(ts: Any) -> datetime | None:
    if not ts:
        return None
    s = str(ts).strip()
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        try:
            d = datetime.strptime(s[:10], "%Y-%m-%d")
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _money(v: Any) -> str:
    try:
        return f"${float(v):,.2f}"
    except (TypeError, ValueError):
        return "—"


def _shares(v: Any) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "?"
    return f"{f:,.0f}" if f == int(f) else f"{f:,.4f}".rstrip("0").rstrip(".")


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _cols(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _ev(ts: Any, kind: str, title: str, detail: str = "", tone: str = "", **ref) -> dict | None:
    d = _parse(ts)
    if d is None:
        return None
    return {"ts": d.isoformat(), "kind": kind, "title": title, "detail": detail, "tone": tone, "ref": ref}


# ----------------------------------------------------------------- sections --
def _signals(conn, tk: str) -> list[dict]:
    rows = conn.execute(f"SELECT ran_at, rating, score, price FROM signals WHERE ticker=? {db.live_only()} ORDER BY ran_at, id",
                        (tk,)).fetchall()
    out, prev = [], None
    for i, r in enumerate(rows):
        rating = r["rating"] or "Neutral"
        score = f" · score {r['score']:.0f}" if r["score"] is not None else ""
        price = f" at {_money(r['price'])}" if r["price"] else ""
        if i == 0:
            out.append(_ev(r["ran_at"], "first_seen", f"First seen in a scan, rated {rating}",
                           f"{score.lstrip(' ·').capitalize()}{price}".strip(), "", rating=rating))
        elif rating != prev:
            up = RANK.get(rating, 1) > RANK.get(prev, 1)
            out.append(_ev(r["ran_at"], "rating_up" if up else "rating_down",
                           f"Rating {'up' if up else 'down'}: {prev} to {rating}",
                           f"{score.lstrip(' ·').capitalize()}{price}".strip(), "pos" if up else "neg",
                           rating=rating, prev=prev))
        prev = rating
    return out


def _watchlist(conn, tk: str) -> list[dict]:
    r = conn.execute("SELECT * FROM watchlist WHERE ticker=?", (tk,)).fetchone()
    if not r:
        return []
    bits = []
    if r["target_price"] is not None:
        bits.append(f"target {_money(r['target_price'])}")
    if (r["note"] or "").strip():
        bits.append(f"note: {r['note'].strip()[:120]}")
    return [_ev(r["created_at"], "watch_add", "Added to your watchlist", " · ".join(bits))]


_ACT = {"buy": "Planned a buy", "sell": "Planned a sell", "pass": "Passed on it", "watch": "Wrote a watch note"}


def _journal(conn, tk: str) -> list[dict]:
    out = []
    for r in conn.execute("SELECT * FROM journal WHERE ticker=? ORDER BY id", (tk,)).fetchall():
        r = dict(r)
        acct = {"long_term": "long-term", "archived": "archived"}.get(r.get("account") or "", "")
        bits = [b for b in (
            f"entry {_money(r['entry'])}" if r.get("entry") else "",
            f"target {_money(r['target'])}" if r.get("target") else "",
            f"stop {_money(r['stop'])}" if r.get("stop") else "",
            acct) if b]
        out.append(_ev(r["created_at"], "plan", _ACT.get(r.get("action") or "", "Journal entry"),
                       " · ".join(bits) or (r.get("thesis") or "")[:120], "", id=r["id"]))
        if r.get("ai_bear_case"):
            out.append(_ev(r.get("updated_at") or r["created_at"], "bear", "Asked for the bear case",
                           "", "neg", id=r["id"]))
        if r.get("closed_at"):
            out.append(_ev(r["closed_at"], "closed", "Closed the trade",
                           f"exit {_money(r['exit_price'])}" if r.get("exit_price") else "", "", id=r["id"]))
        if r.get("status") == "reviewed":
            out.append(_ev(r.get("updated_at") or r.get("closed_at") or r["created_at"], "review",
                           "Reviewed the trade", (r.get("lesson") or "")[:140], "pos", id=r["id"]))
    return out


def _holdings(conn, tk: str) -> list[dict]:
    out = []
    cols = _cols(conn, "holdings")
    for r in conn.execute("SELECT * FROM holdings WHERE ticker=? ORDER BY id", (tk,)).fetchall():
        r = dict(r)
        src = (r.get("source") or "") if "source" in cols else ""
        what = f"{_shares(r['shares'])} shares at {_money(r['cost_basis'])}"
        if src.startswith("broker:"):
            out.append(_ev(r["created_at"], "broker_buy", "Broker sync picked up a position",
                           f"{what} · {r.get('notes') or src[7:]}", "", id=r["id"]))
        else:
            when = r.get("bought_at") or r["created_at"]
            out.append(_ev(when, "holding_add", "Added a holding", what, "", id=r["id"]))
    return out


_ACCT = {"taxable": "taxable", "roth_ira": "Roth IRA", "trad_ira": "traditional IRA", "401k": "401(k)", "hsa": "HSA"}


def _lots(conn, tk: str, tables: set[str]) -> list[dict]:
    out = []
    if "inv_lots" in tables:
        for r in conn.execute("SELECT * FROM inv_lots WHERE ticker=? ORDER BY id", (tk,)).fetchall():
            out.append(_ev(r["date"], "buy", f"Bought {_shares(r['shares'])} shares",
                           f"at {_money(r['price'])} · {_ACCT.get(r['account'], r['account'])}", "pos"))
    if "inv_sales" in tables:
        for r in conn.execute("SELECT * FROM inv_sales WHERE ticker=? ORDER BY id", (tk,)).fetchall():
            g = r["gain"]
            out.append(_ev(r["date"], "sell", f"Sold {_shares(r['shares'])} shares",
                           f"at {_money(r['price'])}" + (f" · {'gain' if g >= 0 else 'loss'} {_money(abs(g))}" if g is not None else ""),
                           "pos" if (g or 0) >= 0 else "neg"))
    return out


def _alerts(conn, tk: str) -> list[dict]:
    rows = conn.execute("SELECT created_at, kind, message FROM alerts_log WHERE ticker=? AND (COALESCE(demo,0)=0 OR ?) ORDER BY id DESC LIMIT 40",
                        (tk, int(db.demo_mode()))).fetchall()
    tone = {"take_profit": "pos", "target_hit": "pos", "stop_loss": "neg", "trailing_stop": "neg"}
    return [_ev(r["created_at"], "alert", "Alert fired", r["message"], tone.get(r["kind"], "amb"), alert=r["kind"])
            for r in rows]


def _desk(conn, tk: str) -> list[dict]:
    pat = re.compile(r"(?<![A-Za-z0-9])\$?" + re.escape(tk) + r"(?![A-Za-z0-9])")
    like = f"%{tk}%"
    rows = conn.execute("""SELECT m.thread_id, m.created_at, m.content, t.title FROM analyst_messages m
        JOIN analyst_threads t ON t.id=m.thread_id WHERE m.role='user' AND m.content LIKE ? ORDER BY m.id""",
                        (like,)).fetchall()
    seen, out = set(), []
    for r in rows:
        if r["thread_id"] in seen or not pat.search(r["content"] or ""):
            continue
        seen.add(r["thread_id"])
        out.append(_ev(r["created_at"], "desk", "Asked the desk about it",
                       (r["title"] or r["content"] or "")[:120], "", thread=r["thread_id"]))
    return out


_LOGGED = {"shares_change": "Share count changed", "watch_remove": "Removed from your watchlist",
           "compare": "Compared it on the Compare page"}


def _logged(conn, tk: str) -> list[dict]:
    rows = conn.execute("SELECT ts, kind, detail FROM story_events WHERE ticker=? ORDER BY id", (tk,)).fetchall()
    out = []
    for r in rows:
        tone = ""
        if r["kind"] == "shares_change":
            try:
                a, b = (float(x) for x in (r["detail"] or "").split("->")[:2])
                tone = "pos" if b > a else "neg"
                detail = f"{_shares(a)} to {_shares(b)} shares (broker sync)"
            except ValueError:
                detail = r["detail"] or ""
        else:
            detail = r["detail"] or ""
        out.append(_ev(r["ts"], r["kind"], _LOGGED.get(r["kind"], r["kind"]), detail, tone))
    return out


# -------------------------------------------------------------------- stage --
def _facts(conn, tk: str, tables: set[str], now: datetime) -> dict:
    f: dict[str, Any] = {"watched": False, "holding": None, "plan": None, "review_due": None, "done": False}
    if "watchlist" in tables:
        f["watched"] = conn.execute("SELECT 1 FROM watchlist WHERE ticker=?", (tk,)).fetchone() is not None
    if "holdings" in tables:
        h = conn.execute("SELECT * FROM holdings WHERE ticker=? ORDER BY id LIMIT 1", (tk,)).fetchone()
        if h:
            h = dict(h)
            f["holding"] = {"id": h["id"], "cost_basis": h.get("cost_basis"), "take_profit_pct": h.get("take_profit_pct"),
                            "stop_loss_pct": h.get("stop_loss_pct"), "trailing_stop_pct": h.get("trailing_stop_pct")}
    if not f["holding"] and "inv_lots" in tables:
        n = conn.execute("SELECT COALESCE(SUM(shares),0) FROM inv_lots WHERE ticker=?", (tk,)).fetchone()[0]
        if "inv_sales" in tables:
            n -= conn.execute("SELECT COALESCE(SUM(shares),0) FROM inv_sales WHERE ticker=?", (tk,)).fetchone()[0]
        if n > 1e-9:
            f["holding"] = {"id": None}
    if "journal" in tables:
        for r in conn.execute("SELECT id, action, status, review_at, stop FROM journal WHERE ticker=? ORDER BY id DESC",
                              (tk,)).fetchall():
            due = _parse(r["review_at"])
            if r["status"] in ("open", "closed") and due and due <= now and f["review_due"] is None:
                f["review_due"] = r["id"]
            if r["status"] == "open" and r["action"] in ("buy", "sell") and f["plan"] is None:
                f["plan"] = {"id": r["id"], "stop": r["stop"]}
            if r["status"] == "reviewed":
                f["done"] = True
    h = f["holding"]
    f["own_stop"] = bool(h and (h.get("stop_loss_pct") is not None or h.get("trailing_stop_pct") is not None))
    try:
        from stockfinder.config import CONFIG
        al = CONFIG.get("alerts") or {}
        f["default_stop"] = bool(al.get("stop_loss_pct") or al.get("trailing_stop_pct"))
    except Exception:
        f["default_stop"] = False
    f["has_stop"] = f["own_stop"] or f["default_stop"]
    return f


def local_stage(f: dict) -> str:
    if f.get("review_due"):
        return "Review due"
    if f.get("holding"):
        return "Holding"
    if f.get("plan"):
        return "Planned"
    if f.get("done"):
        return "Done"
    if f.get("watched"):
        return "Spotted"
    return ""


def _pipeline_stage(tk: str) -> str | None:
    try:
        from stockfinder.engine import pipeline  # type: ignore
    except Exception:
        return None
    fn = getattr(pipeline, "stage_of", None)
    if not callable(fn):
        return None
    try:
        s = fn(tk)
    except Exception:
        return None
    if isinstance(s, dict):
        s = s.get("label") or s.get("stage") or s.get("name")
    if s:
        s = getattr(pipeline, "STAGE_LABEL", {}).get(s, s)    # "spotted" → "Spotted"
    return str(s) if s else None


# -------------------------------------------------------------------- build --
def build(ticker: str, *, now: datetime | None = None, use_pipeline: bool = True) -> dict:
    tk = clean_ticker(ticker)
    if not tk:
        raise ValueError("That doesn't look like a ticker symbol.")
    init_tables()
    now = now or datetime.now(timezone.utc)
    events: list[dict | None] = []
    with db.get_conn() as conn:
        tables = _tables(conn)
        sections = [("signals", lambda: _signals(conn, tk)), ("watchlist", lambda: _watchlist(conn, tk)),
                    ("journal", lambda: _journal(conn, tk)), ("holdings", lambda: _holdings(conn, tk)),
                    ("alerts_log", lambda: _alerts(conn, tk)), ("analyst_messages", lambda: _desk(conn, tk)),
                    ("story_events", lambda: _logged(conn, tk))]
        for table, fn in sections:
            if table in tables and (table != "analyst_messages" or "analyst_threads" in tables):
                try:
                    events.extend(fn())
                except sqlite3.Error:
                    pass
        try:
            events.extend(_lots(conn, tk, tables))
        except sqlite3.Error:
            pass
        try:
            facts = _facts(conn, tk, tables, now)
        except sqlite3.Error:
            facts = {"watched": False, "holding": None, "plan": None, "review_due": None, "done": False,
                     "own_stop": False, "default_stop": False, "has_stop": False}
    evs = [e for e in events if e]
    # newest first; ties keep a stable, sensible order (kind priority)
    evs.sort(key=lambda e: e["ts"], reverse=True)
    first = min((_parse(e["ts"]) for e in evs), default=None)
    stage = (_pipeline_stage(tk) if use_pipeline else None) or local_stage(facts)
    return {
        "ticker": tk,
        "stage": stage,
        "first_seen": first.isoformat() if first else None,
        "days_on_radar": max(0, (now - first).days) if first else None,
        "facts": facts,
        "events": evs,
        "count": len(evs),
    }


# --------------------------------------------------------------------- tick --
def snapshot_shares() -> int:
    """Log share-count changes on broker-synced holdings since the last look."""
    init_tables()
    with db.get_conn() as conn:
        tables = _tables(conn)
        if "holdings" not in tables or "source" not in _cols(conn, "holdings"):
            return 0
        now_rows = conn.execute("""SELECT ticker, SUM(shares) AS n FROM holdings
            WHERE source LIKE 'broker:%' GROUP BY ticker""").fetchall()
        row = conn.execute("SELECT v FROM kv WHERE k='story:shares'").fetchone() if "kv" in tables else None
    cur = {r["ticker"]: round(float(r["n"] or 0), 6) for r in now_rows}
    try:
        prev = json.loads(row["v"]) if row else None
    except (TypeError, ValueError):
        prev = None
    n = 0
    if isinstance(prev, dict):
        for tk in set(cur) | set(prev):
            a, b = float(prev.get(tk) or 0), float(cur.get(tk) or 0)
            if abs(a - b) > 1e-6 and a > 0:   # first appearance is already a "broker_buy" event
                log_event(tk, "shares_change", f"{a}->{b}")
                n += 1
    with _lock, db.get_conn() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT, updated_at TEXT)")
        conn.execute("INSERT OR REPLACE INTO kv (k, v, updated_at) VALUES ('story:shares', ?, ?)",
                     (json.dumps(cur), db.now_iso()))
    return n


def tick() -> None:
    try:
        snapshot_shares()
    except Exception:
        pass
