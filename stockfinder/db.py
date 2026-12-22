"""SQLite persistence layer. Stores holdings, watchlist, scan history & signals."""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

from .config import DATA_DIR

DB_PATH = DATA_DIR / "stockfinder.db"
_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS holdings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker TEXT NOT NULL,
    shares REAL NOT NULL,
    cost_basis REAL NOT NULL,           -- per-share average cost
    bought_at TEXT,                      -- ISO date
    peak_price REAL DEFAULT 0,           -- high-water mark since buy (for trailing stop)
    take_profit_pct REAL,                -- per-holding override; NULL => use config default
    stop_loss_pct REAL,
    trailing_stop_pct REAL,
    notes TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS watchlist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker TEXT NOT NULL UNIQUE,
    target_price REAL,
    note TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ran_at TEXT NOT NULL,
    kind TEXT NOT NULL,                  -- 'full' | 'degen'
    summary TEXT                          -- JSON: counts, top tickers
);

CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id INTEGER,
    ran_at TEXT NOT NULL,
    ticker TEXT NOT NULL,
    score REAL,
    rating TEXT,                          -- Strong Buy / Buy / Watch / Neutral / Avoid
    price REAL,
    mentions INTEGER,
    social_sentiment REAL,
    news_sentiment REAL,
    momentum REAL,
    is_degen INTEGER DEFAULT 0,
    risk_score REAL DEFAULT 0,
    detail TEXT,                          -- JSON blob of the full row
    FOREIGN KEY (scan_id) REFERENCES scans(id)
);

CREATE TABLE IF NOT EXISTS alerts_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    ticker TEXT NOT NULL,
    kind TEXT NOT NULL,                  -- take_profit / stop_loss / trailing_stop / sentiment_reversal
    message TEXT NOT NULL,
    price REAL,
    acknowledged INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS apify_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job TEXT NOT NULL,
    ran_at TEXT NOT NULL,
    ok INTEGER NOT NULL,
    item_count INTEGER DEFAULT 0,
    error TEXT,
    items TEXT                            -- JSON: normalised rows
);

CREATE TABLE IF NOT EXISTS kv (
    k TEXT PRIMARY KEY,
    v TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS earnings_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker TEXT NOT NULL,
    report_date TEXT NOT NULL,
    timing TEXT,
    price REAL,
    implied_pct REAL,          -- straddle / price, last value before the report
    typical_pct REAL,          -- average absolute past move at snapshot time
    actual_pct REAL,           -- filled in after the report (2-day window)
    captured_at TEXT,
    settled_at TEXT,
    UNIQUE(ticker, report_date)
);

CREATE TABLE IF NOT EXISTS alert_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    scope TEXT NOT NULL,                 -- ticker / watchlist / group / holdings / scan
    scope_value TEXT,                    -- the ticker, or a watch_groups id
    logic TEXT NOT NULL DEFAULT 'all',   -- all / any
    conds TEXT NOT NULL,                 -- JSON list, see engine/rules.py CONDS
    note TEXT DEFAULT '',
    repeat TEXT NOT NULL DEFAULT 'rearm',-- once / rearm / while_true
    cooldown_h REAL NOT NULL DEFAULT 24,
    skip_first INTEGER DEFAULT 0,        -- already true on the first look: note it, don't alert
    severity TEXT DEFAULT 'medium',
    push INTEGER DEFAULT 1,
    enabled INTEGER DEFAULT 1,
    expires_on TEXT,
    snoozed_until TEXT,
    rev INTEGER NOT NULL DEFAULT 1,      -- bumped when the logic changes, so an in-flight check can't save stale state
    created_at TEXT NOT NULL,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS rule_state (  -- what each rule last saw per ticker (edge detection survives restarts)
    rule_id INTEGER NOT NULL,
    ticker TEXT NOT NULL,
    demo INTEGER NOT NULL DEFAULT 0,
    truth INTEGER,                       -- 1 / 0 / NULL = no complete reading yet
    state TEXT,                          -- JSON: per-condition memory and last values
    last_eval TEXT,
    last_fired TEXT,
    fires INTEGER DEFAULT 0,
    PRIMARY KEY (rule_id, ticker, demo)
);

CREATE TABLE IF NOT EXISTS watch_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    color TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS watch_members (
    group_id INTEGER NOT NULL,
    ticker TEXT NOT NULL,
    PRIMARY KEY (group_id, ticker)
);

CREATE TABLE IF NOT EXISTS watch_archive (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker TEXT NOT NULL,
    watch TEXT NOT NULL,                 -- JSON: the watchlist row as it was
    groups TEXT DEFAULT '[]',
    reason TEXT,
    detail TEXT DEFAULT '',
    removed_at TEXT NOT NULL,
    removed_price REAL,                  -- filled in from live prices only
    removed_spy REAL
);

CREATE TABLE IF NOT EXISTS sec_forms (  -- parsed Form 4s: a filed form never changes
    url TEXT PRIMARY KEY,
    version INTEGER NOT NULL,
    trades TEXT NOT NULL,
    saved_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_apify_job ON apify_runs(job, id);
CREATE INDEX IF NOT EXISTS idx_signals_ticker ON signals(ticker);
CREATE INDEX IF NOT EXISTS idx_signals_scan ON signals(scan_id);
CREATE INDEX IF NOT EXISTS idx_scans_kind ON scans(kind, id);
CREATE INDEX IF NOT EXISTS idx_signals_ran_at ON signals(ran_at);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("PRAGMA cache_size=-16000")   # ~16 MB page cache per connection
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# Columns added after a table first shipped: (table, column, type).
ADDED_COLUMNS = (
    ("alerts_log", "rule_id", "INTEGER"), ("alerts_log", "severity", "TEXT"),
    ("alerts_log", "snoozed_until", "TEXT"), ("alerts_log", "acked_at", "TEXT"),
    ("alerts_log", "demo", "INTEGER DEFAULT 0"),
    ("watchlist", "added_price", "REAL"), ("watchlist", "added_spy", "REAL"),
    ("watchlist", "note_at", "TEXT"),
)


def init_db() -> None:
    with _lock, get_conn() as conn:
        conn.executescript(SCHEMA)
        have: dict[str, set[str]] = {}
        for table, col, typ in ADDED_COLUMNS:
            if table not in have:
                have[table] = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            if col not in have[table]:
                try:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
                except sqlite3.OperationalError as e:      # another process got there first
                    if "duplicate column" not in str(e):
                        raise


def row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {k: row[k] for k in row.keys()}


_TICKER_RE = re.compile(r"^[A-Z0-9^][A-Z0-9.\-=^]{0,11}\Z")


# --- Holdings ---------------------------------------------------------------
def add_holding(ticker: str, shares: float, cost_basis: float,
                bought_at: str | None = None, **overrides) -> int:
    ticker = str(ticker).strip().lstrip("$").upper()
    if not _TICKER_RE.match(ticker):
        raise ValueError(f"{ticker[:20]!r} doesn't look like a ticker")
    with _lock, get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO holdings
               (ticker, shares, cost_basis, bought_at, peak_price,
                take_profit_pct, stop_loss_pct, trailing_stop_pct, notes, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (ticker, float(shares), float(cost_basis), bought_at, 0.0,
             overrides.get("take_profit_pct"), overrides.get("stop_loss_pct"),
             overrides.get("trailing_stop_pct"), overrides.get("notes", ""), now_iso()),
        )
        return cur.lastrowid


def list_holdings() -> list[dict]:
    with get_conn() as conn:
        return [row_to_dict(r) for r in conn.execute(
            "SELECT * FROM holdings ORDER BY ticker")]


def update_holding(hid: int, **fields) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    with _lock, get_conn() as conn:
        conn.execute(f"UPDATE holdings SET {cols} WHERE id=?",
                     (*fields.values(), hid))


def delete_holding(hid: int) -> None:
    with _lock, get_conn() as conn:
        conn.execute("DELETE FROM holdings WHERE id=?", (hid,))


def update_peak(ticker: str, price: float) -> None:
    with _lock, get_conn() as conn:
        conn.execute(
            "UPDATE holdings SET peak_price=? WHERE ticker=? AND peak_price < ?",
            (price, ticker.upper(), price))


# --- Watchlist --------------------------------------------------------------
KEEP: Any = object()          # "not given", as opposed to None / "" which clear


def _forget_last_price(conn: sqlite3.Connection, tk: str) -> None:
    """Target alerts compare with the last price seen. Drop it when the target changes
    or the name leaves, or an old price could look like a crossing."""
    conn.execute("DELETE FROM kv WHERE k IN (?,?)", (f"watch_last:{tk}", f"watch_last:demo:{tk}"))


def add_watch(ticker: str, target_price: float | None = KEEP, note: str = KEEP) -> None:
    """Add a name, or update one already there. Fields that aren't given keep what
    was saved (the one-click "add" buttons only send a ticker); None or "" clears."""
    tk, now = ticker.upper(), now_iso()
    with _lock, get_conn() as conn:
        conn.execute("INSERT INTO watchlist (ticker, note, created_at) VALUES (?,'',?) ON CONFLICT(ticker) DO NOTHING", (tk, now))
        if target_price is not KEEP:
            was = conn.execute("SELECT target_price FROM watchlist WHERE ticker=?", (tk,)).fetchone()
            if was["target_price"] != target_price:
                _forget_last_price(conn, tk)
            conn.execute("UPDATE watchlist SET target_price=? WHERE ticker=?", (target_price, tk))
        if note is not KEEP:
            conn.execute("UPDATE watchlist SET note_at=?, note=? WHERE ticker=? AND COALESCE(note,'')<>?",
                         (now if note else None, note or "", tk, note or ""))


def list_watch() -> list[dict]:
    with get_conn() as conn:
        return [row_to_dict(r) for r in conn.execute(
            "SELECT * FROM watchlist ORDER BY ticker")]


def delete_watch(ticker: str, reason: str | None = None, detail: str = "") -> int | None:
    """Take a name off the watchlist. A copy goes to watch_archive (whoever does the
    removing), so the page can show how dropped names did. Returns the archive id."""
    tk = ticker.upper()
    with _lock, get_conn() as conn:
        row = conn.execute("SELECT * FROM watchlist WHERE ticker=?", (tk,)).fetchone()
        if not row:
            return None
        gids = [r["group_id"] for r in conn.execute("SELECT group_id FROM watch_members WHERE ticker=?", (tk,))]
        cur = conn.execute(
            "INSERT INTO watch_archive (ticker, watch, groups, reason, detail, removed_at) VALUES (?,?,?,?,?,?)",
            (tk, json.dumps(row_to_dict(row)), json.dumps(gids), reason, detail, now_iso()))
        _forget_last_price(conn, tk)
        conn.execute("DELETE FROM watch_members WHERE ticker=?", (tk,))
        conn.execute("DELETE FROM watchlist WHERE ticker=?", (tk,))
        return cur.lastrowid


# --- Scans & signals --------------------------------------------------------
def save_scan(kind: str, summary: dict, rows: list[dict]) -> int:
    with _lock, get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO scans (ran_at, kind, summary) VALUES (?,?,?)",
            (now_iso(), kind, json.dumps(summary)))
        scan_id = cur.lastrowid
        ran_at = now_iso()
        for r in rows:
            conn.execute(
                """INSERT INTO signals
                   (scan_id, ran_at, ticker, score, rating, price, mentions,
                    social_sentiment, news_sentiment, momentum, is_degen,
                    risk_score, detail)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (scan_id, ran_at, r["ticker"], r.get("score"), r.get("rating"),
                 r.get("price"), r.get("mentions"), r.get("social_sentiment"),
                 r.get("news_sentiment"), r.get("momentum"),
                 1 if r.get("is_degen") else 0, r.get("risk_score", 0),
                 json.dumps(r)))
        return scan_id


# Display-only fields of a signal row. The newest scans need them (dashboard,
# drawer, scan-to-scan diff); history readers (report card, source backtests,
# tuning) only use the columns plus counts/components inside ``detail``, so
# older rows drop these and the table stops growing by ~a full scan every run.
SLIM_KEYS = ("news", "sample_posts", "spark")
SLIM_AFTER_DAYS = 14


def slim_old_signals(days: int = SLIM_AFTER_DAYS) -> int:
    """Strip display-only fields from signal rows older than ``days``.
    Idempotent; returns how many rows changed. SQLite reuses the freed pages."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    paths = ", ".join(f"'$.{k}'" for k in SLIM_KEYS)
    has_any = " OR ".join(f"json_type(detail, '$.{k}') IS NOT NULL" for k in SLIM_KEYS)
    with _lock, get_conn() as conn:
        cur = conn.execute(
            f"UPDATE signals SET detail = json_remove(detail, {paths}) "
            f"WHERE ran_at < ? AND json_valid(detail) AND ({has_any})", (cutoff,))
        return cur.rowcount


_latest_memo: dict[str, Any] = {}


def latest_scan(kind: str = "full") -> dict | None:
    """Newest scan + its rows. Parsing ~150 JSON rows on every request was the
    single most repeated cost in the app, so the parsed result is memoised and
    reused until a newer scan id appears."""
    with get_conn() as conn:
        scan = conn.execute(
            "SELECT * FROM scans WHERE kind=? ORDER BY id DESC LIMIT 1",
            (kind,)).fetchone()
        if not scan:
            return None
        memo = _latest_memo.get(kind)
        if memo and memo["scan"]["id"] == scan["id"]:
            return memo
        sigs = conn.execute(
            "SELECT detail FROM signals WHERE scan_id=? ORDER BY score DESC",
            (scan["id"],)).fetchall()
    res = {"scan": row_to_dict(scan), "rows": [json.loads(s["detail"]) for s in sigs]}
    _latest_memo[kind] = res
    return res


def live_only() -> str:
    """SQL condition (starting with AND) that keeps signals from demo-data scans
    out of live history. Demo scans aren't deleted when the app goes live, so
    anything that reads past signals filters them. Empty in demo mode."""
    try:
        from . import server
        if server.DEMO_MODE:
            return ""
    except Exception:
        pass
    return (" AND (scan_id IS NULL OR scan_id NOT IN (SELECT id FROM scans WHERE json_valid(summary) "
            "AND json_extract(summary, '$.used_demo') = 1)) ")


def ticker_history(ticker: str, limit: int = 60) -> list[dict]:
    """Return past signals for a ticker to track how a call has aged."""
    with get_conn() as conn:
        rows = conn.execute(
            f"""SELECT ran_at, score, rating, price, mentions
               FROM signals WHERE ticker=? {live_only()} ORDER BY id DESC LIMIT ?""",
            (ticker.upper(), limit)).fetchall()
        return [row_to_dict(r) for r in rows]


def daily_source_counts(depth: str, now: datetime | None = None) -> tuple[str | None, dict]:
    """Nearest live scan of the same depth within two hours of one day ago."""
    target = (now or datetime.now(timezone.utc)) - timedelta(days=1)
    gap = timedelta(hours=2)
    with get_conn() as conn:
        scan = conn.execute(
            """SELECT id, ran_at FROM scans
               WHERE kind='full' AND ran_at BETWEEN ? AND ? AND json_valid(summary)
                 AND json_extract(summary, '$.used_demo') = 0
                 AND json_extract(summary, '$.depth') = ?
               ORDER BY abs(julianday(ran_at) - julianday(?)), id DESC LIMIT 1""",
            ((target-gap).isoformat(), (target+gap).isoformat(), depth, target.isoformat())
        ).fetchone()
        if not scan:
            return None, {}
        rows = conn.execute(
            """SELECT ticker, json_extract(detail, '$.source_counts') AS counts
               FROM signals WHERE scan_id=? AND json_valid(detail)
               AND json_type(detail, '$.source_counts')='object'""", (scan["id"],))
        return scan["ran_at"], {r["ticker"]: json.loads(r["counts"]) for r in rows}


def prior_mentions(ticker: str) -> int:
    """Mentions from the most recent prior scan (for velocity).

    Called *before* the current scan is persisted, so the newest stored row IS
    the previous scan — no OFFSET. (Using OFFSET 1 here compared against two
    scans ago and made velocity lag by a cycle.)
    """
    with get_conn() as conn:
        row = conn.execute(
            f"""SELECT mentions FROM signals WHERE ticker=? {live_only()}
               ORDER BY id DESC LIMIT 1""", (ticker.upper(),)).fetchone()
        return int(row["mentions"]) if row and row["mentions"] else 0


# --- Alerts -----------------------------------------------------------------
# alerts_log.demo: 1 = made from sample prices. Hidden while live and deleted by
# purge_demo_alerts(); demo mode shows both. Rows older than the column count as 0.
def demo_mode() -> bool:
    """Is the server running on demo data? (False when there is no server, e.g. the CLI.)"""
    return bool(getattr(sys.modules.get("stockfinder.server"), "DEMO_MODE", False))


def purge_demo_alerts() -> bool:
    """Once the app runs live, drop alerts made from sample prices."""
    if demo_mode():
        return False
    with get_conn() as conn:
        if not conn.execute("SELECT 1 FROM alerts_log WHERE demo=1 LIMIT 1").fetchone():
            return False
    with _lock, get_conn() as conn:
        conn.execute("DELETE FROM alerts_log WHERE demo=1")
    return True


def log_alert(ticker: str, kind: str, message: str, price: float | None, *,
              demo: bool | None = None, rule_id: int | None = None, severity: str | None = None) -> bool:
    """Store an alert. Returns True if it was newly created, False if de-duped.

    Built-in alerts log once per ticker+kind per day while unread. Alerts from a
    user rule (rule_id) skip that: the rule's own cooldown already decided.
    demo defaults to the mode the app is in; a scan that fell back to sample data passes it."""
    demo = demo_mode() if demo is None else demo
    with _lock, get_conn() as conn:
        if rule_id is None and conn.execute(
                """SELECT 1 FROM alerts_log
                   WHERE ticker=? AND kind=? AND acknowledged=0 AND COALESCE(demo,0)=?
                   AND date(created_at)=date(?)""",
                (ticker.upper(), kind, int(demo), now_iso())).fetchone():
            return False
        conn.execute(
            """INSERT INTO alerts_log (created_at, ticker, kind, message, price, demo, rule_id, severity)
               VALUES (?,?,?,?,?,?,?,?)""",
            (now_iso(), ticker.upper(), kind, message, price, int(demo), rule_id, severity))
        return True


def list_alerts(include_ack: bool = False, limit: int = 200) -> list[dict]:
    """Newest first. Without include_ack: unread ones that aren't snoozed.
    Alerts from demo data only show in demo mode."""
    q, args = "SELECT * FROM alerts_log WHERE (COALESCE(demo,0)=0 OR ?)", [int(demo_mode())]
    if not include_ack:
        q += " AND acknowledged=0 AND (snoozed_until IS NULL OR snoozed_until<=?)"
        args.append(now_iso())
    q += " ORDER BY created_at DESC, id DESC LIMIT ?"
    with get_conn() as conn:
        return [row_to_dict(r) for r in conn.execute(q, (*args, limit))]


def ack_alert(alert_id: int) -> None:
    with _lock, get_conn() as conn:
        conn.execute("UPDATE alerts_log SET acknowledged=1, acked_at=? WHERE id=?", (now_iso(), alert_id))


# --- Apify job cache --------------------------------------------------------
def apify_save_run(job: str, ok: bool, item_count: int, error: str | None,
                   items: list[dict]) -> None:
    with _lock, get_conn() as conn:
        conn.execute(
            """INSERT INTO apify_runs (job, ran_at, ok, item_count, error, items)
               VALUES (?,?,?,?,?,?)""",
            (job, now_iso(), 1 if ok else 0, item_count, error,
             json.dumps(items, default=str)))
        # keep the table small: last 20 runs per job is plenty of history
        conn.execute(
            """DELETE FROM apify_runs WHERE job=? AND id NOT IN
               (SELECT id FROM apify_runs WHERE job=? ORDER BY id DESC LIMIT 20)""",
            (job, job))


def apify_last_run(job: str) -> dict | None:
    with get_conn() as conn:
        r = conn.execute(
            "SELECT id, job, ran_at, ok, item_count, error FROM apify_runs "
            "WHERE job=? ORDER BY id DESC LIMIT 1", (job,)).fetchone()
        return row_to_dict(r) if r else None


def apify_last_ok(job: str, max_age_hours: float = 48) -> dict | None:
    from datetime import timedelta
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=max_age_hours)).isoformat()
    with get_conn() as conn:
        r = conn.execute(
            "SELECT ran_at, items FROM apify_runs WHERE job=? AND ok=1 AND ran_at>=? "
            "ORDER BY id DESC LIMIT 1", (job, cutoff)).fetchone()
        if not r:
            return None
        try:
            items = json.loads(r["items"] or "[]")
        except Exception:
            items = []
        return {"ran_at": r["ran_at"], "items": items}


# --- earnings move snapshots ---------------------------------------------
def earnings_snapshot_upsert(ticker: str, report_date: str, timing: str,
                             price: float | None, implied: float | None,
                             typical: float | None) -> None:
    """Keep the *latest pre-report* implied move (it updates until the report)."""
    with _lock, get_conn() as conn:
        conn.execute(
            """INSERT INTO earnings_snapshots
               (ticker, report_date, timing, price, implied_pct, typical_pct, captured_at)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(ticker, report_date) DO UPDATE SET
                 timing=excluded.timing, price=excluded.price,
                 implied_pct=excluded.implied_pct, typical_pct=excluded.typical_pct,
                 captured_at=excluded.captured_at
               WHERE earnings_snapshots.actual_pct IS NULL""",
            (ticker, report_date, timing, price, implied, typical, now_iso()))


def earnings_unsettled(before: str) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT * FROM earnings_snapshots WHERE actual_pct IS NULL
               AND report_date < ? ORDER BY report_date""", (before,)).fetchall()
    return [row_to_dict(r) for r in rows]


def earnings_settle(sid: int, actual: float) -> None:
    with _lock, get_conn() as conn:
        conn.execute("UPDATE earnings_snapshots SET actual_pct=?, settled_at=? WHERE id=?",
                     (actual, now_iso(), sid))


def earnings_settled(limit: int = 100) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT * FROM earnings_snapshots WHERE actual_pct IS NOT NULL
               ORDER BY report_date DESC LIMIT ?""", (limit,)).fetchall()
    return [row_to_dict(r) for r in rows]


# --- SEC filings already read ------------------------------------------------
def sec_form_get(url: str, version: int) -> list[dict] | None:
    try:
        with get_conn() as conn:
            r = conn.execute("SELECT trades FROM sec_forms WHERE url=? AND version=?", (url, version)).fetchone()
        return json.loads(r["trades"]) if r else None
    except (sqlite3.Error, ValueError):       # only a cache: fall back to EDGAR
        return None


def sec_form_put(url: str, version: int, trades: list[dict]) -> None:
    try:
        with _lock, get_conn() as conn:
            conn.execute("INSERT OR REPLACE INTO sec_forms (url, version, trades, saved_at) VALUES (?,?,?,?)",
                         (url, version, json.dumps(trades), now_iso()))
    except sqlite3.Error:
        pass


def prune_sec_forms(days: int = 800) -> None:
    """The longest look-back is two years; older filings are never asked for again."""
    with _lock, get_conn() as conn:
        conn.execute("DELETE FROM sec_forms WHERE saved_at < ?",
                     ((datetime.now(timezone.utc) - timedelta(days=days)).isoformat(),))


# --- tiny key/value store (cached snapshots: pulse, earnings, etc.) ---------
def kv_set(k: str, v: Any) -> None:
    with _lock, get_conn() as conn:
        conn.execute(
            """INSERT INTO kv (k, v, updated_at) VALUES (?,?,?)
               ON CONFLICT(k) DO UPDATE SET v=excluded.v, updated_at=excluded.updated_at""",
            (k, json.dumps(v, default=str), now_iso()))


def kv_get(k: str, max_age_seconds: float | None = None) -> Any:
    with get_conn() as conn:
        r = conn.execute("SELECT v, updated_at FROM kv WHERE k=?", (k,)).fetchone()
    if not r:
        return None
    if max_age_seconds is not None:
        try:
            age = (datetime.now(timezone.utc) -
                   datetime.fromisoformat(r["updated_at"])).total_seconds()
            if age > max_age_seconds:
                return None
        except Exception:
            return None
    try:
        return json.loads(r["v"])
    except Exception:
        return None


_two_memo: dict[str, Any] = {}


def last_two_scans(kind: str = "full") -> tuple[list[dict], list[dict], dict]:
    """Rows of the newest scan and the one before it (for the change log)."""
    with get_conn() as conn:
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM scans WHERE kind=? ORDER BY id DESC LIMIT 2", (kind,))]
    memo = _two_memo.get(kind)
    if memo and memo[0] == ids:
        return memo[1]
    res = _last_two_load(ids)
    _two_memo[kind] = (ids, res)
    return res


def _last_two_load(ids: list[int]) -> tuple[list[dict], list[dict], dict]:
    with get_conn() as conn:
        meta = {}
        out = []
        for sid in ids:
            rows = conn.execute("SELECT detail FROM signals WHERE scan_id=?", (sid,)).fetchall()
            out.append([json.loads(r["detail"]) for r in rows if r["detail"]])
        if ids:
            r = conn.execute("SELECT ran_at FROM scans WHERE id=?", (ids[-1],)).fetchone()
            meta["prev_ran_at"] = r["ran_at"] if len(ids) > 1 else None
    while len(out) < 2:
        out.append([])
    return out[0], out[1], meta


def recent_scans(limit: int = 30) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, ran_at, summary FROM scans ORDER BY id DESC LIMIT ?",
            (limit,)).fetchall()
    out = []
    for r in rows:
        try:
            s = json.loads(r["summary"] or "{}")
        except Exception:
            s = {}
        out.append({"id": r["id"], "ran_at": r["ran_at"], **{
            k: s.get(k) for k in ("tickers_found", "depth", "used_demo", "top",
                                  "degen_count")}})
    return out


def mention_series(ticker: str, limit: int = 40) -> list[dict]:
    """Mentions + score per scan for one ticker, oldest first (drawer chart)."""
    with get_conn() as conn:
        rows = conn.execute(
            f"""SELECT ran_at, mentions, score, price FROM signals WHERE ticker=? {live_only()}
               ORDER BY id DESC LIMIT ?""", (ticker.upper(), limit)).fetchall()
    return [row_to_dict(r) for r in reversed(rows)]


if __name__ == "__main__":
    init_db()
    print(f"Initialized DB at {DB_PATH}")
