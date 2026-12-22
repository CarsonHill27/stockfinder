"""Decision journal: trade plans, a pre-trade checklist, an AI devil's advocate,
and honest after-the-fact grading.

Most retail losses are behavioural (chasing, no exit plan, oversizing, revenge
trades), so this module makes the decision *explicit* before money moves and
*measurable* afterwards:

* **Plan** — thesis, catalyst, what would prove me wrong (invalidation), entry /
  target / stop, horizon, size, confidence 1–5 and the emotion I'm in. Saving
  snapshots the signal (score, rating, quality, components) from the latest scan.
* **Checklist** — nine yes/no questions (``CHECKLIST``); score = items ticked.
* **Devil's advocate** — ``bear_case(ticker)`` asks Claude to argue *against*
  buying, from the data StockFinder holds. Demo mode uses a clearly-labelled
  template built from the same data instead.
* **Review** — return vs SPY over the same period, whether the target or the stop
  was hit first (daily closes, when we have them), and **process vs outcome** kept
  apart in a 2×2: a good decision can lose money and a bad one can win, and
  only the process is under your control.

Quotes are injected (``quote_fn(ticker) -> {"price": …}``) and daily closes too
(``closes_fn(ticker, since) -> [(iso_date, close), …]``), so everything here is
deterministic and offline-testable.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from .. import db
from ..config import CONFIG

QuoteFn = Callable[[str], Any]
ClosesFn = Callable[[str, datetime], Any]

ACCOUNTS = ("real", "long_term")                 # what a new entry can be filed under
ARCHIVED = "archived"
# v3.0 removed paper trading. Entries older versions filed under "paper" still
# load and still count — they read back as "archived" so they never mix with
# real-money results. Nothing in the DB is rewritten.
LEGACY_ACCOUNTS = {"paper": ARCHIVED}
STORED_ACCOUNTS = (*ACCOUNTS, ARCHIVED)
ACTIONS = ("buy", "sell", "pass", "watch")
EMOTIONS = ("calm", "confident", "bored", "fomo", "fear", "greed", "revenge")
STATUSES = ("open", "closed", "reviewed")
CALM = {"calm", "confident"}
HOT = {"fomo", "fear", "greed", "revenge"}
GOOD_PROCESS_MIN = 60          # process score (0-100) at or above this = "good process"
BEAR_TTL = 3 * 3600            # cache AI bear cases for a few hours
ALERTED_KEY = "journal_review_alerted"
META_KEY = "journal_meta"
_TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-^=]{0,11}$")

QUADRANTS = {
    "deserved_success": ("Deserved success", "Good process, good outcome. Repeat this."),
    "bad_break": ("Bad break", "Good process, bad outcome. The plan was sound and variance happens. Keep doing it."),
    "dumb_luck": ("Dumb luck", "Bad process, good outcome. This is the dangerous one, so don't learn the wrong lesson."),
    "poetic_justice": ("Poetic justice", "Bad process, bad outcome. The cheapest lesson is the one you write down."),
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS journal (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    ticker TEXT NOT NULL,
    account TEXT NOT NULL DEFAULT 'real',      -- real | long_term | archived (old 'paper' rows)
    action TEXT NOT NULL DEFAULT 'buy',        -- buy | sell | pass | watch
    thesis TEXT DEFAULT '',
    catalyst TEXT DEFAULT '',
    invalidation TEXT DEFAULT '',              -- what would prove me wrong
    entry REAL, target REAL, stop REAL,
    horizon_days INTEGER,
    size_usd REAL,
    confidence INTEGER,                        -- 1-5
    emotion TEXT,                              -- calm|fomo|fear|greed|bored|revenge|confident
    checklist_json TEXT DEFAULT '{}',
    signal_snapshot_json TEXT DEFAULT '{}',
    ai_bear_case TEXT,
    status TEXT NOT NULL DEFAULT 'open',       -- open | closed | reviewed
    review_at TEXT,
    closed_at TEXT,
    exit_price REAL,
    outcome_json TEXT,
    lesson TEXT,
    demo INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS journal_weeks (
    week TEXT NOT NULL,                        -- Monday of the week, ISO date
    demo INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    summary_json TEXT NOT NULL DEFAULT '{}',   -- the numbers as they stood when saved
    answers_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (week, demo)
);
CREATE INDEX IF NOT EXISTS idx_journal_ticker ON journal(ticker, id);
CREATE INDEX IF NOT EXISTS idx_journal_status ON journal(status, review_at);
"""

_lock = threading.RLock()
_inited_for: str | None = None


class JournalError(ValueError):
    """A rejected request — the message is shown to the user as-is."""


# --- small helpers ------------------------------------------------------------
def _now() -> datetime:
    """UTC now (tests monkeypatch this to move time forward)."""
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _num(v: Any) -> float | None:
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _r(x: float | None, d: int = 2) -> float | None:
    return None if x is None else round(float(x) + 0.0, d)


def _cfg() -> dict:
    return CONFIG.get("journal", {}) or {}


def _risk_cfg() -> dict:
    return CONFIG.get("risk", {}) or {}


def _chase_pct() -> float:
    return _num(_cfg().get("chase_pct")) or 5.0


def _review_days() -> int:
    d = _num(_cfg().get("review_after_days"))
    return int(d) if d and d > 0 else 30


def _demo_mode() -> bool:
    try:
        from stockfinder import server
        return bool(getattr(server, "DEMO_MODE", False))
    except Exception:
        return False


def _price(quote_fn: QuoteFn | None, ticker: str) -> float | None:
    q = _quote(quote_fn, ticker)
    p = _num(q.get("price")) if q else None
    return p if p and p > 0 else None


def _quote(quote_fn: QuoteFn | None, ticker: str) -> dict | None:
    if quote_fn is None:
        return None
    try:
        q = quote_fn(ticker)
    except Exception:
        return None
    return q if isinstance(q, dict) else None


def _latest_row(ticker: str) -> tuple[dict | None, dict | None]:
    """(signal row, scan meta) for a ticker from the latest scan, if present."""
    try:
        latest = db.latest_scan()
    except Exception:
        return None, None
    if not latest:
        return None, None
    tk = ticker.upper()
    row = next((r for r in latest.get("rows") or [] if r.get("ticker") == tk), None)
    return row, latest.get("scan")


def _quality_of(row: dict | None) -> float | None:
    """The Investor/quality score, whichever shape the quality module stores."""
    if not row:
        return None
    for k in ("quality_score", "investor_score"):
        v = _num(row.get(k))
        if v is not None:
            return v
    q = row.get("quality")
    if isinstance(q, dict):
        return _num(q.get("score"))
    return _num(q)


# --- tables -------------------------------------------------------------------
def init_tables() -> None:
    """Create the journal table if needed (idempotent, cheap after the first call)."""
    global _inited_for
    key = str(db.DB_PATH)
    if _inited_for == key:
        return
    with db.get_conn() as conn:
        conn.executescript(_SCHEMA)
        have = {r["name"] for r in conn.execute("PRAGMA table_info(journal)")}
        for col in ("setup_tags", "mistake_tags"):          # added in 3.2
            if col not in have:
                try:
                    conn.execute(f"ALTER TABLE journal ADD COLUMN {col} TEXT NOT NULL DEFAULT '[]'")
                except sqlite3.OperationalError as e:       # another request got there first
                    if "duplicate column" not in str(e):
                        raise
        conn.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT, updated_at TEXT)")
    _inited_for = key
    _purge_demo_if_live()


def _purge_demo_if_live() -> None:
    """Entries made while the app ran on demo data (fake prices) are kept
    out of real tracking: wiped the first time we're live."""
    if _demo_mode():
        return
    try:
        with _lock, db.get_conn() as conn:
            n = conn.execute("SELECT COUNT(*) FROM journal WHERE demo=1").fetchone()[0]
            if n:
                conn.execute("DELETE FROM journal WHERE demo=1")
            conn.execute("DELETE FROM journal_weeks WHERE demo=1")
        meta = db.kv_get(META_KEY)
        if isinstance(meta, dict) and meta.get("demo_seeded"):
            db.kv_set(META_KEY, {})
    except Exception:
        pass


def _ready() -> None:
    init_tables()
    if not _demo_mode():
        _purge_demo_if_live()


# --- checklist ----------------------------------------------------------------
def checklist_def() -> list[dict]:
    """The pre-trade checklist, served to the UI so both sides agree on it."""
    rp = _num(_risk_cfg().get("risk_per_trade_pct")) or 1.0
    chase = _chase_pct()
    return [
        {"id": "why_moving", "label": "I know why it's moving",
         "help": "News, earnings, a filing, sector rotation. 'It's trending' doesn't count."},
        {"id": "quality_checked", "label": "I checked the Investor / quality score",
         "help": "Is there a real business under the buzz? Low quality + high buzz = pump risk."},
        {"id": "read_bear", "label": "I read the bear case",
         "help": "Hit 'Ask the bear' and answer its questions honestly."},
        {"id": "size_ok", "label": f"Position size is within my {rp:g}% risk rule",
         "help": "If the stop hits, I lose no more than this share of my account."},
        {"id": "earnings_checked", "label": "I checked the earnings date",
         "help": "Holding through a report is a separate bet. Gaps skip right past stops."},
        {"id": "has_exit", "label": "I have an exit: a stop AND a target",
         "help": "Decided now while you're calm, not later while the price is moving."},
        {"id": "not_chasing", "label": f"I'm not chasing (it isn't up more than {chase:g}% today)",
         "help": "Buying after a big green candle means buying from the people who got in early."},
        {"id": "satellite", "label": "This is satellite money I can afford to lose",
         "help": "Not the emergency fund, not the core index portfolio."},
        {"id": "no_hype", "label": "I'd still buy it if nobody online was talking about it",
         "help": "If the answer is no, the 'thesis' is the crowd."},
    ]


def checklist_score(checklist: Any) -> dict:
    """{checked, total, pct} — only ids from the current definition count."""
    ids = [c["id"] for c in checklist_def()]
    ck = checklist if isinstance(checklist, dict) else {}
    n = sum(1 for i in ids if ck.get(i) is True or ck.get(i) in (1, "1", "true", "yes"))
    return {"checked": n, "total": len(ids), "pct": round(n / len(ids) * 100) if ids else 0}


def _clean_checklist(v: Any) -> dict:
    if v is None:
        return {}
    if isinstance(v, list):
        v = {str(x): True for x in v}
    if not isinstance(v, dict):
        raise JournalError("checklist must be an object of item → true/false.")
    ids = {c["id"] for c in checklist_def()}
    return {k: bool(val) for k, val in v.items() if k in ids}


# --- plan maths ----------------------------------------------------------------
def reward_risk(entry: Any, target: Any, stop: Any) -> float | None:
    """Reward ÷ risk. Long: (target − entry) / (entry − stop). Also works for a
    short-style plan (target below entry, stop above). None if the plan is
    inconsistent (e.g. stop on the wrong side) or incomplete."""
    e, t, s = _num(entry), _num(target), _num(stop)
    if not e or t is None or s is None:
        return None
    reward, risk = t - e, e - s
    if reward == 0 or risk == 0 or (reward > 0) != (risk > 0):
        return None
    return round(abs(reward) / abs(risk), 2)


def risk_check(entry: Any, stop: Any, size_usd: Any) -> dict:
    """How much the plan loses if the stop hits, vs the risk rules in CONFIG['risk']."""
    e, s, size = _num(entry), _num(stop), _num(size_usd)
    rc = _risk_cfg()
    acct = _num(rc.get("account_size")) or 0.0
    rp = _num(rc.get("risk_per_trade_pct")) or 1.0
    mp = _num(rc.get("max_position_pct")) or 0.0
    out: dict[str, Any] = {"account_size": acct or None, "risk_per_trade_pct": rp,
                           "max_position_pct": mp or None, "risk_usd": None, "risk_pct": None,
                           "max_risk_usd": _r(acct * rp / 100) if acct else None,
                           "position_pct": None, "within": None, "note": None}
    if not e or s is None or not size or size <= 0:
        out["note"] = "Add entry, stop and size to check the risk."
        return out
    loss_per_share = abs(e - s)
    risk_usd = size / e * loss_per_share
    out["risk_usd"] = _r(risk_usd)
    out["stop_pct"] = _r((s / e - 1) * 100, 1)
    if not acct:
        out["note"] = "Set your account size (Risk settings) to check this against your rules."
        return out
    out["risk_pct"] = _r(risk_usd / acct * 100)
    out["position_pct"] = _r(size / acct * 100, 1)
    ok_risk = risk_usd <= acct * rp / 100 * 1.0001
    ok_pos = (not mp) or size <= acct * mp / 100 * 1.0001
    out["within"] = bool(ok_risk and ok_pos)
    if not ok_risk:
        out["note"] = f"Losing {out['risk_pct']}% of the account if the stop hits, over your {rp:g}% rule."
    elif not ok_pos:
        out["note"] = f"{out['position_pct']}% of the account in one stock, over your {mp:g}% cap."
    return out


def process_grade(e: dict) -> dict:
    """0–100 score for the *decision*, judged only on things known at the time:
    checklist completeness (40), a written plan (30), the emotion (15) and
    sizing within the risk rules (15)."""
    ck = checklist_score(e.get("checklist") or {})
    parts: dict[str, float] = {}
    notes: list[str] = []
    if (e.get("signal_snapshot") or {}).get("unplanned"):
        notes.append("unplanned: logged after the buy with no plan beforehand")
    parts["checklist"] = round(ck["checked"] / ck["total"] * 40, 1) if ck["total"] else 0.0
    if ck["pct"] < 50:
        notes.append(f"checklist only {ck['checked']}/{ck['total']}")
    plan = 0.0
    if len((e.get("thesis") or "").strip()) >= 15:
        plan += 10
    else:
        notes.append("no real thesis")
    if len((e.get("invalidation") or "").strip()) >= 8:
        plan += 10
    else:
        notes.append("no invalidation written")
    if e.get("action") in ("pass", "watch") or (_num(e.get("stop")) and _num(e.get("target"))):
        plan += 10
    else:
        notes.append("no stop/target")
    parts["plan"] = plan
    emo = e.get("emotion")
    if emo in CALM:
        parts["emotion"] = 15.0
    elif emo == "bored":
        parts["emotion"] = 5.0
        notes.append("bored trade")
    elif emo in HOT:
        parts["emotion"] = 0.0
        notes.append(f"{emo} entry")
    else:
        parts["emotion"] = 7.5
    if e.get("action") in ("pass", "watch"):
        parts["size"] = 15.0
    else:
        rc = risk_check(e.get("entry"), e.get("stop"), e.get("size_usd"))
        if rc["within"] is True:
            parts["size"] = 15.0
        elif rc["within"] is False:
            parts["size"] = 0.0
            notes.append("oversized")
        else:
            parts["size"] = 7.5   # can't judge (no account size / no stop): neither credit nor blame
    score = round(sum(parts.values()))
    return {"score": score, "good": score >= GOOD_PROCESS_MIN, "parts": parts, "notes": notes}


def quadrant(process_good: bool | None, outcome_good: bool | None) -> str | None:
    if process_good is None or outcome_good is None:
        return None
    if process_good:
        return "deserved_success" if outcome_good else "bad_break"
    return "dumb_luck" if outcome_good else "poetic_justice"


def _direction(action: str | None) -> int:
    """+1 when the decision profits from the stock beating SPY (buy, or watch as
    'if I had bought'); −1 when it profits from the stock lagging (sell, pass)."""
    return -1 if action in ("sell", "pass") else 1


def hit_first(closes: list, entry: float | None, target: float | None, stop: float | None,
              since: datetime | None = None, until: datetime | None = None) -> str | None:
    """Which level did the daily *closes* reach first: 'target', 'stop' or
    'neither'. None when there's no usable price history or plan."""
    e, t, s = _num(entry), _num(target), _num(stop)
    if not closes or not e or t is None or s is None:
        return None
    long = t > e
    d0 = since.date().isoformat() if since else None
    d1 = until.date().isoformat() if until else None
    seen = False
    for d, c in closes:
        c = _num(c)
        if c is None or (d0 and str(d) < d0) or (d1 and str(d) > d1):
            continue
        seen = True
        if (long and c >= t) or (not long and c <= t):
            return "target"
        if (long and c <= s) or (not long and c >= s):
            return "stop"
    return "neither" if seen else None


# --- serialisation -----------------------------------------------------------
def _loads(s: Any, default: Any) -> Any:
    if not s:
        return default
    try:
        v = json.loads(s)
    except Exception:
        return default
    return v if isinstance(v, type(default)) else default


def _account_out(v: Any) -> str:
    a = str(v or "real")
    return LEGACY_ACCOUNTS.get(a, a)


def _row_out(r: Any) -> dict:
    d = dict(r)
    d["account"] = _account_out(d.get("account"))
    d["checklist"] = _loads(d.pop("checklist_json", None), {})
    d["signal_snapshot"] = _loads(d.pop("signal_snapshot_json", None), {})
    d["outcome"] = _loads(d.pop("outcome_json", None), {}) or None
    d["demo"] = bool(d.get("demo"))
    for k in ("setup_tags", "mistake_tags"):
        d[k] = _loads(d.get(k), [])
    d["reward_risk"] = reward_risk(d.get("entry"), d.get("target"), d.get("stop"))
    d["risk"] = risk_check(d.get("entry"), d.get("stop"), d.get("size_usd"))
    d["checklist_score"] = checklist_score(d["checklist"])
    d["process"] = process_grade(d)
    ra = _parse(d.get("review_at"))
    d["due"] = bool(d["status"] != "reviewed" and ra and ra <= _now())
    c = _parse(d.get("created_at"))
    d["age_days"] = round((_now() - c).total_seconds() / 86400, 1) if c else None
    return d


# --- validation -----------------------------------------------------------------
_TEXT = {"thesis": 2000, "catalyst": 500, "invalidation": 1000, "lesson": 2000, "ai_bear_case": 6000}
_NUMS = ("entry", "target", "stop", "size_usd")


def _clean(data: dict, partial: bool = False) -> dict:
    if not isinstance(data, dict):
        raise JournalError("Expected a JSON object.")
    out: dict[str, Any] = {}
    if "ticker" in data or not partial:
        tk = str(data.get("ticker") or "").strip().upper().lstrip("$")
        if not tk or not _TICKER_RE.match(tk):
            raise JournalError("Enter a valid ticker.")
        out["ticker"] = tk
    for k, allowed, dflt in (("account", STORED_ACCOUNTS, "real"), ("action", ACTIONS, "buy")):
        if k in data or not partial:
            v = str(data.get(k) or dflt).strip().lower().replace("-", "_").replace(" ", "_")
            if k == "account":
                v = LEGACY_ACCOUNTS.get(v, v)
            if v not in allowed:
                raise JournalError(f"{k} must be one of: {', '.join(allowed)}.")
            out[k] = v
    if "emotion" in data:
        v = data.get("emotion")
        v = str(v).strip().lower() if v not in (None, "") else None
        if v is not None and v not in EMOTIONS:
            raise JournalError(f"emotion must be one of: {', '.join(EMOTIONS)}.")
        out["emotion"] = v
    for k, cap in _TEXT.items():
        if k in data:
            out[k] = str(data.get(k) or "")[:cap]
    for k in _NUMS:
        if k in data:
            raw = data.get(k)
            if raw in (None, ""):
                out[k] = None
                continue
            f = _num(raw)
            if f is None or f <= 0:
                raise JournalError(f"{k.replace('_usd', '')} must be a positive number.")
            out[k] = f
    if "horizon_days" in data:
        raw = data.get("horizon_days")
        if raw in (None, ""):
            out["horizon_days"] = None
        else:
            f = _num(raw)
            if f is None or f < 1 or f > 3650 or f != int(f):
                raise JournalError("horizon must be a whole number of days (1–3650).")
            out["horizon_days"] = int(f)
    if "confidence" in data:
        raw = data.get("confidence")
        if raw in (None, ""):
            out["confidence"] = None
        else:
            f = _num(raw)
            if f is None or f != int(f) or not 1 <= f <= 5:
                raise JournalError("confidence must be 1–5.")
            out["confidence"] = int(f)
    for k in ("setup_tags", "mistake_tags"):
        if k in data:
            from . import trade_lab
            try:
                out[k] = json.dumps(trade_lab.clean_tags(k.split("_")[0], data.get(k)))
            except trade_lab.LabError as e:
                raise JournalError(str(e)) from None
    if "checklist" in data:
        out["checklist_json"] = json.dumps(_clean_checklist(data.get("checklist")))
    return out


# --- CRUD -------------------------------------------------------------------------
def snapshot(ticker: str, quote_fn: QuoteFn | None = None) -> dict:
    """What StockFinder said about the ticker at decision time."""
    row, scan = _latest_row(ticker)
    q = _quote(quote_fn, ticker) or {}
    snap: dict[str, Any] = {"taken_at": _iso(_now()), "in_scan": bool(row)}
    if row:
        snap.update({
            "score": row.get("score"), "rating": row.get("rating"),
            "quality_score": _quality_of(row),
            "components": row.get("components") or {},
            "is_degen": bool(row.get("is_degen")), "risk_tier": row.get("risk_tier"),
            "mentions": row.get("mentions"), "sector": row.get("sector"),
            "earnings_date": row.get("earnings_date"),
            "scan_id": (scan or {}).get("id"), "scan_at": (scan or {}).get("ran_at"),
        })
        for k in ("quality_grade", "quality_flags"):
            if row.get(k) is not None:
                snap[k] = row.get(k)
    price = _num(q.get("price")) or _num((row or {}).get("price"))
    snap["price"] = price
    snap["day_change_pct"] = _num(q.get("day_change_pct")) if q else _num((row or {}).get("day_change_pct"))
    snap["spy"] = _price(quote_fn, "SPY")
    return snap


def create_entry(data: dict, quote_fn: QuoteFn | None = None) -> dict:
    _ready()
    c = _clean(data)
    now = _now()
    snap = snapshot(c["ticker"], quote_fn)
    if c.get("entry") is None and c["action"] in ("buy", "sell") and snap.get("price"):
        c["entry"] = snap["price"]
    days = _review_days()
    if c.get("horizon_days"):
        days = min(days, c["horizon_days"])
    with _lock, db.get_conn() as conn:
        cols = {**c, "created_at": _iso(now), "updated_at": _iso(now), "status": "open",
                "review_at": _iso(now + timedelta(days=days)),
                "signal_snapshot_json": json.dumps(snap, default=str),
                "demo": 1 if _demo_mode() else 0}
        cols.setdefault("checklist_json", "{}")
        keys = list(cols)
        cur = conn.execute(f"INSERT INTO journal ({','.join(keys)}) VALUES ({','.join('?' * len(keys))})",
                           [cols[k] for k in keys])
        eid = cur.lastrowid
    return get_entry(eid)


def get_entry(eid: int) -> dict:
    _ready()
    with db.get_conn() as conn:
        r = conn.execute("SELECT * FROM journal WHERE id=?", (int(eid),)).fetchone()
    if not r:
        raise JournalError("Journal entry not found.")
    return _row_out(r)


def list_entries(status: str | None = None, ticker: str | None = None,
                 account: str | None = None, limit: int = 500) -> list[dict]:
    _ready()
    q, args = "SELECT * FROM journal WHERE 1=1", []
    if status:
        if status == "due":
            q += " AND status!='reviewed' AND review_at<=?"
            args.append(_iso(_now()))
        else:
            q += " AND status=?"
            args.append(status)
    if ticker:
        q += " AND ticker=?"
        args.append(ticker.strip().upper())
    if account:
        acct = LEGACY_ACCOUNTS.get(account, account)
        if acct == ARCHIVED:
            q += " AND account IN (?, ?)"
            args += [ARCHIVED, "paper"]
        else:
            q += " AND account=?"
            args.append(acct)
    q += " ORDER BY created_at DESC, id DESC LIMIT ?"
    args.append(int(limit))
    with db.get_conn() as conn:
        return [_row_out(r) for r in conn.execute(q, args)]


def due_entries() -> list[dict]:
    rows = list_entries(status="due")
    rows.sort(key=lambda e: e.get("review_at") or "")
    return rows


def update_entry(eid: int, patch: dict) -> dict:
    cur = get_entry(eid)
    c = _clean(patch, partial=True)
    for k in ("exit_price",):
        if k in (patch or {}):
            f = _num(patch.get(k))
            if patch.get(k) not in (None, "") and (f is None or f <= 0):
                raise JournalError("exit price must be a positive number.")
            c[k] = f
    if "horizon_days" in c and cur["status"] != "reviewed":
        created = _parse(cur["created_at"]) or _now()
        days = _review_days() if not c["horizon_days"] else min(_review_days(), c["horizon_days"])
        c["review_at"] = _iso(created + timedelta(days=days))
    if not c:
        return cur
    c["updated_at"] = _iso(_now())
    with _lock, db.get_conn() as conn:
        conn.execute(f"UPDATE journal SET {', '.join(k + '=?' for k in c)} WHERE id=?",
                     [*c.values(), int(eid)])
    return get_entry(eid)


def close_entry(eid: int, exit_price: Any = None, quote_fn: QuoteFn | None = None) -> dict:
    """Mark the position closed at ``exit_price`` (default: the current price).
    A closed plan is due for review straight away — review while it's fresh."""
    e = get_entry(eid)
    if e["status"] == "reviewed":
        raise JournalError("Already reviewed.")
    px = _num(exit_price)
    if exit_price not in (None, "") and (px is None or px <= 0):
        raise JournalError("exit price must be a positive number.")
    if px is None:
        px = _price(quote_fn, e["ticker"])
    if px is None:
        raise JournalError(f"No price for {e['ticker']} right now — enter the exit price.")
    now = _now()
    out = dict(e.get("outcome") or {})
    out["spy_exit"] = _price(quote_fn, "SPY")
    ra = _parse(e.get("review_at"))
    review_at = min(ra, now) if ra else now
    with _lock, db.get_conn() as conn:
        conn.execute("UPDATE journal SET status='closed', closed_at=?, exit_price=?, review_at=?, "
                     "outcome_json=?, updated_at=? WHERE id=?",
                     (_iso(now), px, _iso(review_at), json.dumps(out), _iso(now), int(eid)))
    return get_entry(eid)


def mark_executed(eid: int, info: dict) -> dict:
    """Record that a plan was actually carried out at the broker (shares, fill
    price, account, when). Kept in ``outcome.executed`` and preserved by
    reviews. The plan text itself is never rewritten."""
    e = get_entry(eid)
    out = dict(e.get("outcome") or {})
    out["executed"] = {k: v for k, v in (info or {}).items() if v is not None}
    out["executed"].setdefault("at", _iso(_now()))
    with _lock, db.get_conn() as conn:
        conn.execute("UPDATE journal SET outcome_json=?, updated_at=? WHERE id=?",
                     (json.dumps(out, default=str), _iso(_now()), int(eid)))
    return get_entry(eid)


def flag_unplanned(eid: int, source: str = "broker") -> dict:
    """Mark an entry as logged *after* the trade (no plan beforehand), so the
    review grades the process honestly."""
    e = get_entry(eid)
    snap = dict(e.get("signal_snapshot") or {})
    snap["unplanned"], snap["logged_from"] = True, source
    with _lock, db.get_conn() as conn:
        conn.execute("UPDATE journal SET signal_snapshot_json=? WHERE id=?",
                     (json.dumps(snap, default=str), int(eid)))
    return get_entry(eid)


def delete_entry(eid: int) -> bool:
    _ready()
    with _lock, db.get_conn() as conn:
        n = conn.execute("DELETE FROM journal WHERE id=?", (int(eid),)).rowcount
    if not n:
        raise JournalError("Journal entry not found.")
    return True


# --- grading -----------------------------------------------------------------------
def grade(e: dict, price_end: float | None, spy_end: float | None, closes: list | None,
          end_kind: str = "mark", plan_followed: bool | None = None) -> dict:
    """Pure grading of one entry (no I/O). See module docstring."""
    snap = e.get("signal_snapshot") or {}
    start = _num(e.get("entry")) or _num(snap.get("price"))
    spy0 = _num(snap.get("spy"))
    created = _parse(e.get("created_at"))
    ended = _parse(e.get("closed_at")) if end_kind == "exit" else _now()
    ret = _r((price_end / start - 1) * 100) if start and price_end else None
    spy_ret = _r((spy_end / spy0 - 1) * 100) if spy0 and spy_end else None
    vs = _r(ret - spy_ret) if ret is not None and spy_ret is not None else None
    d = _direction(e.get("action"))
    decision = _r(d * vs) if vs is not None else (_r(d * ret) if ret is not None else None)
    outcome_good = None if decision is None else decision > 0
    hf = hit_first(closes or [], start, e.get("target"), e.get("stop"), created, ended)
    hit_note = {"target": "Target reached first (daily closes).",
                "stop": "Stop reached first (daily closes).",
                "neither": "Neither level was reached on a daily close.",
                None: ("No daily price history, so it's unclear which level came first."
                       if (e.get("target") and e.get("stop")) else "No stop/target to check.")}[hf]
    pf, pf_note = plan_followed, "you said so" if plan_followed is not None else None
    if pf is None and e.get("action") in ("buy", "sell") and _num(e.get("stop")) and start:
        stop = float(e["stop"])
        long = (_num(e.get("target")) or start * 2) > start
        breached = price_end is not None and ((long and price_end < stop * 0.97) or
                                              (not long and price_end > stop * 1.03))
        if breached:
            pf, pf_note = False, ("exited well past the stop" if end_kind == "exit"
                                  else "still holding well past the stop")
        elif hf == "stop" and end_kind != "exit":
            pf, pf_note = False, "stop was hit but the position is still open"
        else:
            pf, pf_note = True, "respected the stop"
    proc = process_grade(e)
    qk = quadrant(proc["good"], outcome_good)
    days = round(((ended or _now()) - created).total_seconds() / 86400, 1) if created else None
    return {
        "graded_at": _iso(_now()), "end_kind": end_kind, "days": days,
        "price_start": _r(start), "price_end": _r(price_end), "return_pct": ret,
        "spy_start": _r(spy0), "spy_end": _r(spy_end), "spy_return_pct": spy_ret,
        "vs_spy_pct": vs, "direction": d, "decision_vs_spy_pct": decision, "outcome_good": outcome_good,
        "hit_first": hf, "hit_note": hit_note, "plan_followed": pf, "plan_note": pf_note,
        "process_score": proc["score"], "process_good": proc["good"], "process_notes": proc["notes"],
        "quadrant": qk, "quadrant_label": QUADRANTS[qk][0] if qk else None,
        "quadrant_note": QUADRANTS[qk][1] if qk else None,
    }


def review_entry(eid: int, quote_fn: QuoteFn | None = None, closes_fn: ClosesFn | None = None,
                 lesson: str | None = None, plan_followed: Any = None) -> dict:
    """Grade an entry and mark it reviewed. Closed entries are graded at their
    exit (and SPY at the exit); open ones are marked to market now."""
    e = get_entry(eid)
    closed = e.get("exit_price") is not None and e.get("closed_at")
    prev = e.get("outcome") or {}
    if closed:
        p_end, spy_end, kind = float(e["exit_price"]), _num(prev.get("spy_exit")), "exit"
        if spy_end is None:
            spy_end = _price(quote_fn, "SPY")
    else:
        p_end, spy_end, kind = _price(quote_fn, e["ticker"]), _price(quote_fn, "SPY"), "mark"
    closes = None
    if closes_fn is not None:
        try:
            closes = closes_fn(e["ticker"], _parse(e["created_at"]) or _now())
        except Exception:
            closes = None
    pf = None
    if plan_followed is not None and plan_followed != "":
        pf = plan_followed if isinstance(plan_followed, bool) else \
            str(plan_followed).strip().lower() in ("1", "true", "yes", "on")
    out = grade(e, p_end, spy_end, closes, kind, pf)
    for k in ("spy_exit", "executed"):
        if prev.get(k) is not None:
            out[k] = prev[k]
    les = (lesson if lesson is not None else e.get("lesson") or "")[:2000]
    now = _iso(_now())
    with _lock, db.get_conn() as conn:
        conn.execute("UPDATE journal SET status='reviewed', outcome_json=?, lesson=?, updated_at=? WHERE id=?",
                     (json.dumps(out), les, now, int(eid)))
    try:
        al = db.kv_get(ALERTED_KEY) or []
        if int(eid) in al:
            db.kv_set(ALERTED_KEY, [x for x in al if x != int(eid)])
    except Exception:
        pass
    return get_entry(eid)


# --- stats ------------------------------------------------------------------------
def _avg(xs: list[float]) -> float | None:
    xs = [x for x in xs if x is not None]
    return _r(sum(xs) / len(xs)) if xs else None


def _bucket(rows: list[dict]) -> dict:
    vs = [r["outcome"]["decision_vs_spy_pct"] for r in rows]
    rets = [r["outcome"].get("return_pct") for r in rows]
    wins = [v for v in vs if v is not None and v > 0]
    known = [v for v in vs if v is not None]
    return {"n": len(rows), "avg_vs_spy": _avg(vs), "avg_return": _avg(rets),
            "hit_rate": round(len(wins) / len(known) * 100) if known else None}


def _ck_band(e: dict) -> str:
    p = e["checklist_score"]["pct"]
    return "high" if p >= 80 else "mid" if p >= 50 else "low"


def stats() -> dict:
    """Counts, hit rate, avg vs SPY, the 2×2 and behaviour insights."""
    rows = list_entries(limit=5000)
    graded = [r for r in rows if r["status"] == "reviewed" and r.get("outcome")
              and r["outcome"].get("decision_vs_spy_pct") is not None]
    st = {s: sum(1 for r in rows if r["status"] == s) for s in STATUSES}
    overall = _bucket(graded)
    pf = [r["outcome"].get("plan_followed") for r in graded if r["outcome"].get("plan_followed") is not None]
    by_emotion = {}
    for emo in EMOTIONS:
        sub = [r for r in graded if r.get("emotion") == emo]
        if sub:
            by_emotion[emo] = _bucket(sub)
    by_conf = {}
    for c in range(1, 6):
        sub = [r for r in graded if r.get("confidence") == c]
        if sub:
            by_conf[str(c)] = _bucket(sub)
    by_ck = {}
    for band in ("low", "mid", "high"):
        sub = [r for r in graded if _ck_band(r) == band]
        if sub:
            by_ck[band] = _bucket(sub)
    by_account = {a: _bucket([r for r in graded if r["account"] == a])
                  for a in STORED_ACCOUNTS if any(r["account"] == a for r in graded)}
    quads: dict[str, dict] = {k: {"label": v[0], "note": v[1], "n": 0, "ids": [], "tickers": []}
                              for k, v in QUADRANTS.items()}
    for r in graded:
        k = r["outcome"].get("quadrant")
        if k in quads:
            quads[k]["n"] += 1
            quads[k]["ids"].append(r["id"])
            quads[k]["tickers"].append(r["ticker"])
    ck_avg = _avg([r["checklist_score"]["checked"] for r in rows])
    return {
        "count": len(rows), "by_status": st, "graded": len(graded),
        "due": sum(1 for r in rows if r["due"]),
        "hit_rate": overall["hit_rate"], "avg_vs_spy": overall["avg_vs_spy"],
        "avg_return": overall["avg_return"],
        "plan_followed_rate": round(sum(1 for x in pf if x) / len(pf) * 100) if pf else None,
        "avg_checklist": ck_avg, "checklist_total": len(checklist_def()),
        "avg_process": _avg([r["process"]["score"] for r in rows]),
        "by_emotion": by_emotion, "by_confidence": by_conf, "by_checklist": by_ck,
        "by_account": by_account, "quadrants": quads,
        "insights": _insights(graded, by_emotion, by_conf, by_ck, quads, pf),
        "demo": any(r["demo"] for r in rows),
    }


_EMO_LABEL = {"fomo": "FOMO", "calm": "calm", "confident": "confident", "bored": "bored",
              "fear": "fearful", "greed": "greedy", "revenge": "revenge"}


def _insights(graded, by_emotion, by_conf, by_ck, quads, pf) -> list[dict]:
    """Plain-language patterns, phrased as 'your journal says…', never advice."""
    out: list[dict] = []
    if len(graded) < 3:
        if graded:
            out.append({"tone": "mutc", "text": f"{len(graded)} graded decision{'s' if len(graded) != 1 else ''} so far. "
                        "Patterns need at least a handful. Keep reviewing."})
        return out
    emos = sorted(((k, v) for k, v in by_emotion.items() if v["avg_vs_spy"] is not None),
                  key=lambda kv: kv[1]["avg_vs_spy"])
    for k, v in emos:
        if v["n"] >= 2 and abs(v["avg_vs_spy"]) >= 0.5:
            tone = "neg" if v["avg_vs_spy"] < 0 else "pos"
            out.append({"tone": tone, "key": "emotion:" + k,
                        "text": f"Your {_EMO_LABEL.get(k, k)} trades: n={v['n']}, "
                                f"{v['avg_vs_spy']:+.1f}% vs SPY on average."})
    lo, hi = by_ck.get("low"), by_ck.get("high")
    if lo and hi and lo["avg_vs_spy"] is not None and hi["avg_vs_spy"] is not None:
        diff = hi["avg_vs_spy"] - lo["avg_vs_spy"]
        out.append({"tone": "pos" if diff > 0 else "amb", "key": "checklist",
                    "text": f"Full checklists (≥80%) returned {hi['avg_vs_spy']:+.1f}% vs SPY; "
                            f"skimpy ones (<50%) {lo['avg_vs_spy']:+.1f}%."})
    hc = [by_conf[c] for c in ("4", "5") if c in by_conf]
    lc = [by_conf[c] for c in ("1", "2") if c in by_conf]
    if hc and lc:
        h = _avg([b["avg_vs_spy"] for b in hc for _ in range(b["n"])])
        l_ = _avg([b["avg_vs_spy"] for b in lc for _ in range(b["n"])])
        if h is not None and l_ is not None:
            calibrated = h > l_
            out.append({"tone": "pos" if calibrated else "amb", "key": "confidence",
                        "text": f"High-confidence calls (4–5) {h:+.1f}% vs SPY, low (1–2) {l_:+.1f}%. "
                                + ("Your confidence is tracking results." if calibrated
                                   else "Your confidence isn't predicting results yet.")})
    dl = quads.get("dumb_luck", {}).get("n", 0)
    if dl:
        out.append({"tone": "amb", "key": "dumb_luck",
                    "text": f"{dl} win{'s' if dl != 1 else ''} came from a weak process (dumb luck). "
                            "Don't let them teach you that skipping the plan works."})
    if pf:
        rate = round(sum(1 for x in pf if x) / len(pf) * 100)
        if rate < 80:
            out.append({"tone": "neg", "key": "plan",
                        "text": f"You followed your own plan {rate}% of the time. Exits decided calmly beat exits decided live."})
    return out[:6]


# --- AI devil's advocate ----------------------------------------------------------------
def bear_facts(ticker: str, quote_fn: QuoteFn | None = None, fundamentals: Any = None) -> dict:
    tk = ticker.upper()
    row, scan = _latest_row(tk)
    q = _quote(quote_fn, tk) or {}
    sig: dict[str, Any] = {}
    if row:
        keep = ("score", "rating", "components", "mentions", "prior_mentions", "social_sentiment",
                "news_sentiment", "momentum", "smart_money", "smart_notes", "is_degen", "risk_tier",
                "risk_score", "risk_reasons", "short_pct_float", "market_cap", "sector", "target_mean",
                "rec_key", "earnings_date", "dilution_risk", "velocity_spike", "sources", "name",
                "explicit_bull", "explicit_bear")
        sig = {k: row.get(k) for k in keep if row.get(k) not in (None, [], {})}
        for k, v in row.items():
            if ("quality" in k or "investor" in k) and v not in (None, [], {}):
                sig[k] = v
        sig["headlines"] = [n.get("title") for n in (row.get("news") or [])][:5]
    pa: dict[str, Any] = {}
    for k in ("price", "day_change_pct", "chg_5d", "chg_1mo", "chg_3mo", "year_high", "year_low",
              "rel_volume", "market_cap"):
        v = _num(q.get(k)) if q else None
        if v is None and row:
            v = _num(row.get(k))
        if v is not None:
            pa[k] = v
    if pa.get("price") and pa.get("year_high"):
        pa["pct_below_52w_high"] = _r((1 - pa["price"] / pa["year_high"]) * 100, 1)
    if callable(fundamentals):   # fetched lazily, only on a cache miss
        try:
            fundamentals = fundamentals()
        except Exception:
            fundamentals = None
    return {"ticker": tk, "in_latest_scan": bool(row), "scan_at": (scan or {}).get("ran_at"),
            "signal": sig, "price_action": pa, "fundamentals": fundamentals or {}}


def _bear_prompt(facts: dict) -> str:
    return (
        "You are the devil's advocate inside a personal stock-research app. The user is "
        "thinking about BUYING the stock below. Your only job is to argue AGAINST buying, "
        "honestly and specifically, using ONLY the JSON data provided (social chatter, "
        "sentiment, momentum, smart money, risk flags, quality/fundamentals, price action). "
        "Do not invent facts that are not in the data; if data is missing, say what's missing. "
        "Format in Markdown with exactly these sections:\n"
        "**Strongest bear arguments** (3 bullets)\n**What the bulls are missing** (2 bullets)\n"
        "**Red flags in the data** (2-3 bullets citing specific numbers)\n"
        "**Answer these before buying** (3 numbered questions)\n"
        "**What would make me wrong** (1-2 sentences)\n"
        "Keep it under 220 words. End with: _Not financial advice. A stress test of your thesis._"
        "\n\nDATA:\n" + json.dumps(facts, default=str)[:12000])


def _demo_bear(facts: dict) -> str:
    """Deterministic, data-driven bear case for demo mode — clearly not AI."""
    tk = facts["ticker"]
    s, pa = facts.get("signal") or {}, facts.get("price_action") or {}
    comp = s.get("components") or {}
    chase = _chase_pct()
    args: list[str] = []
    day, m1 = pa.get("day_change_pct"), pa.get("chg_1mo")
    social = [comp.get(k) for k in ("mention_volume", "mention_velocity", "social_sentiment") if comp.get(k) is not None]
    hard = [comp.get(k) for k in ("price_momentum", "smart_money") if comp.get(k) is not None]
    if social and hard and sum(social) / len(social) > sum(hard) / len(hard):
        args.append(f"The score leans on chatter (social parts avg {sum(social) / len(social) * 100:.0f} vs "
                    f"momentum/smart money {sum(hard) / len(hard) * 100:.0f}). Buzz has weak evidence as a predictor.")
    if day is not None and day >= chase:
        args.append(f"Already up {day:.1f}% today. Buying now means buying from the people who got in early.")
    if m1 is not None and m1 >= 10:
        args.append(f"Up {m1:.0f}% in a month. Strong runs often give some back, and late buyers carry that risk.")
    tgt, px = _num(s.get("target_mean")), pa.get("price")
    if tgt and px and px > tgt:
        args.append(f"Price ${px:,.2f} is above the average analyst target (${tgt:,.2f}): the obvious upside may be priced in.")
    if s.get("is_degen"):
        args.append(f"Flagged as a degen play ({s.get('risk_tier') or 'high'} risk). Size it as money you'd lose completely.")
    if (s.get("short_pct_float") or 0) >= 20:
        args.append(f"{s['short_pct_float']:.0f}% of the float is short: squeezes cut both ways and fade fast.")
    if (s.get("mentions") or 0) and s["mentions"] < 6:
        args.append(f"Only {s['mentions']} mentions this scan, which is a thin, easily skewed sample.")
    if not facts.get("in_latest_scan"):
        args.append("Not in the latest scan, so StockFinder has no signal to back this idea at all.")
    args.append("One score is not a thesis, and StockFinder hasn't yet proven its calls beat SPY.")
    missing: list[str] = []
    ss = s.get("social_sentiment")
    if ss is not None and ss > 0.1:
        missing.append(f"Positive social tone ({ss:+.2f}) is the crowd's opinion, not new information.")
    if pa.get("pct_below_52w_high") is not None:
        missing.append(f"It sits {pa['pct_below_52w_high']:.0f}% below its 52-week high, where earlier buyers may sell to break even.")
    missing.append("Most active picks lag an index fund over time. What's the edge here, specifically?")
    flags = [str(x) for x in (s.get("risk_reasons") or [])][:2]
    if s.get("dilution_risk"):
        flags.append("Recent S-1/S-3/424B filing: possible dilution.")
    qs = next((s[k] for k in s if "quality" in k and _num(s[k]) is not None), None)
    if qs is not None and _num(qs) < 40:
        flags.append(f"Low Investor/quality score ({_num(qs):.0f}/100).")
    if s.get("earnings_date"):
        flags.append("Earnings date on file. Are you holding through the report on purpose?")
    if not flags:
        flags.append("No hard red flags in the scan data, but absence of evidence isn't evidence of safety.")
    md = [f"_Demo: template, not AI._ Bear case for **{tk}**, built from the scan data.", "",
          "**Strongest bear arguments**", *[f"- {a}" for a in args[:3]], "",
          "**What the bulls are missing**", *[f"- {a}" for a in missing[:2]], "",
          "**Red flags in the data**", *[f"- {a}" for a in flags[:3]], "",
          "**Answer these before buying**",
          "1. What do I know that the market doesn't already price in?",
          "2. If it drops 10% tomorrow, do I add, hold or sell, and why?",
          "3. Would I buy it if nobody online were talking about it?", "",
          "**What would make me wrong**",
          "Momentum and volume holding up for several scans without social buzz carrying the score.", "",
          "_Not financial advice. A stress test of your thesis._"]
    return "\n".join(md)


def _bear_key(ticker: str) -> str:
    return ("demo:" if _demo_mode() else "live:") + "journal:bear:" + ticker.upper()


def bear_case(ticker: str, quote_fn: QuoteFn | None = None, fundamentals: Any = None) -> dict:
    """Devil's-advocate brief for ``ticker``. Never raises."""
    tk = str(ticker or "").strip().upper().lstrip("$")
    if not tk or not _TICKER_RE.match(tk):
        return {"ok": False, "error": "Enter a valid ticker."}
    from .. import cache
    demo = _demo_mode()
    if not demo and not (CONFIG.get("keys", {}).get("anthropic") or "").strip():
        return {"ok": False, "error": "Add an Anthropic API key in Settings → Keys to get an AI bear case. "
                                      "Until then, write your own: what would make this trade fail?"}

    def build() -> dict:
        facts = bear_facts(tk, quote_fn, fundamentals)
        if demo:
            return {"ok": True, "ticker": tk, "markdown": _demo_bear(facts), "source": "demo",
                    "at": _iso(_now())}
        res = _ask_claude(_bear_prompt(facts))
        if not res.get("ok"):
            raise _BearFail(res.get("error") or "Anthropic request failed.")
        return {"ok": True, "ticker": tk, "markdown": res["markdown"], "source": "ai",
                "model": res.get("model"), "at": _iso(_now())}
    try:
        return cache.get(_bear_key(tk), BEAR_TTL, build)
    except _BearFail as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:  # never break the UI over a brief
        return {"ok": False, "error": f"Bear case failed: {e}"}


class _BearFail(Exception):
    pass


def _ask_claude(prompt: str) -> dict:
    """Same pattern as integrations.ai_brief (key + model from CONFIG['keys'])."""
    import requests
    key = (CONFIG["keys"].get("anthropic") or "").strip()
    model = CONFIG["keys"].get("anthropic_model") or "claude-haiku-5-5"
    try:
        r = requests.post("https://api.anthropic.com/v1/messages", timeout=60, headers={
            "x-api-key": key, "anthropic-version": "2023-06-01",
            "content-type": "application/json"}, json={
            "model": model, "max_tokens": 700,
            "messages": [{"role": "user", "content": prompt}]})
        if r.status_code != 200:
            return {"ok": False, "error": f"Anthropic {r.status_code}: {r.text[:200]}"}
        parts = r.json().get("content") or []
        text = "".join(p.get("text", "") for p in parts if p.get("type") == "text").strip()
        if not text:
            return {"ok": False, "error": "Anthropic returned an empty answer."}
        return {"ok": True, "markdown": text, "model": model}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# --- context for the plan modal -------------------------------------------------------
def plan_context(ticker: str, quote_fn: QuoteFn | None = None) -> dict:
    """Facts the trade-plan modal shows next to the checklist."""
    tk = str(ticker or "").strip().upper().lstrip("$")
    if not tk or not _TICKER_RE.match(tk):
        return {}
    row, _ = _latest_row(tk)
    q = _quote(quote_fn, tk) or {}
    price = _num(q.get("price")) or _num((row or {}).get("price"))
    day = _num(q.get("day_change_pct")) if q.get("day_change_pct") is not None else _num((row or {}).get("day_change_pct"))
    ed = (row or {}).get("earnings_date")
    days_to = None
    if _num(ed):
        days_to = round((float(ed) - _now().timestamp()) / 86400, 1)
    rc = _risk_cfg()
    return {
        "ticker": tk, "price": price, "day_change_pct": day, "in_scan": bool(row),
        "name": (row or {}).get("name"), "rating": (row or {}).get("rating"), "score": (row or {}).get("score"),
        "quality_score": _quality_of(row), "is_degen": bool((row or {}).get("is_degen")),
        "earnings_date": ed, "days_to_earnings": days_to,
        "chasing": bool(day is not None and day >= _chase_pct()), "chase_pct": _chase_pct(),
        "risk": {"account_size": _num(rc.get("account_size")) or None,
                 "risk_per_trade_pct": _num(rc.get("risk_per_trade_pct")) or 1.0,
                 "max_position_pct": _num(rc.get("max_position_pct")) or None},
        "entries": [{"id": e["id"], "action": e["action"], "status": e["status"], "created_at": e["created_at"]}
                    for e in list_entries(ticker=tk, limit=20)],
    }


# --- price history -----------------------------------------------------------------
def closes_fn_for_app() -> ClosesFn:
    """Daily closes since a date: Yahoo chart when live, a deterministic path in demo."""
    if _demo_mode():
        return _demo_closes

    def live(ticker: str, since: datetime):
        from ..sources import earnings_moves
        days = (_now() - since).days + 3
        rng = "1mo" if days <= 28 else "3mo" if days <= 88 else "6mo" if days <= 180 else "1y" if days <= 360 else "2y"
        return earnings_moves.daily_closes(ticker, rng)
    return live


def _demo_closes(ticker: str, since: datetime) -> list:
    """Smooth, deterministic fake path from the entry's price to today's demo price."""
    try:
        from ..seed.sample_data import SAMPLE_QUOTES
    except Exception:
        return []
    end = _num((SAMPLE_QUOTES.get(ticker.upper()) or {}).get("price"))
    with db.get_conn() as conn:
        r = conn.execute("SELECT entry, signal_snapshot_json FROM journal WHERE ticker=? "
                         "ORDER BY ABS(julianday(created_at)-julianday(?)) LIMIT 1",
                         (ticker.upper(), _iso(since))).fetchone()
    start = _num(r["entry"]) if r else None
    if not end or not start:
        return []
    n = max(1, (_now().date() - since.date()).days)
    seed = sum(ord(c) for c in ticker)
    out = []
    for i in range(n + 1):
        w = i / n
        base = math.exp(math.log(start) * (1 - w) + math.log(end) * w)
        wig = 1 + 0.035 * math.sin(i * 0.9 + seed) * math.sin(math.pi * w)
        out.append(((since + timedelta(days=i)).date().isoformat(), round(base * wig, 4)))
    return out


# --- scheduler -----------------------------------------------------------------------
def tick() -> None:
    """Every ~5 min: an alert for each plan whose review date has passed (once)."""
    try:
        if _demo_mode():
            return
        init_tables()
        due = due_entries()
        if not due:
            return
        done = set(db.kv_get(ALERTED_KEY) or [])
        changed = False
        for e in due:
            if e["id"] in done:
                continue
            c = _parse(e["created_at"])
            when = f"{c:%b} {c.day}" if c else "earlier"
            kind = "trade plan" if e["action"] in ("buy", "sell") else f"{e['action']} decision"
            db.log_alert(e["ticker"], "journal_review", f"Time to review your {e['ticker']} {kind} from {when}", None)
            done.add(e["id"])
            changed = True
        if changed:
            db.kv_set(ALERTED_KEY, sorted(done))
    except Exception:
        pass


# --- demo seed -------------------------------------------------------------------------
# (ticker, account, action, emotion, confidence, checks, days_ago, entry, target, stop, size,
#  exit_price | None, spy_entry, spy_end | None, status, hit_first, thesis, invalidation, lesson)
_DEMO = [
    ("MSFT", "real", "buy", "calm", 4, 9, 58, 470.0, 540.0, 440.0, 1500.0, 512.3, 662.0, 684.2, "reviewed", "neither",
     "Azure growth re-accelerating and Copilot seats showing up in guidance; quality 85.", "Azure growth below 30% next report", "Waited for a pullback; plan did the work."),
    ("AMD", "real", "buy", "fomo", 4, 3, 52, 182.0, 210.0, 168.0, 1200.0, 166.0, 664.0, 676.0, "reviewed", "stop",
     "Everyone on r/stocks is talking about the new AI chip.", "", "Bought a green candle because of the thread. The stop saved me."),
    ("GME", "real", "buy", "fomo", 3, 2, 47, 27.5, 40.0, 22.0, 600.0, 21.1, 667.0, 671.0, "reviewed", "stop",
     "Squeeze 2.0, short interest is up.", "", "Held below the stop hoping. Pure hype entry."),
    ("TSLA", "real", "buy", "fomo", 2, 3, 44, 352.0, 420.0, 320.0, 800.0, 362.0, 668.0, 671.5, "reviewed", "neither",
     "Robotaxi hype week.", "", "Up, but SPY was up too and I had no plan. Dumb luck."),
    ("KO", "long_term", "buy", "calm", 3, 9, 41, 72.4, 82.0, 66.0, 1000.0, None, 669.0, 684.2, "reviewed", "neither",
     "Defensive dividend compounder for the long-term bucket; payout covered.", "Dividend cut or volume declines two quarters running", "Boring and fine. It lagged a strong market, which is OK for this bucket."),
    ("PLTR", "real", "pass", "calm", 4, 7, 38, 66.5, None, None, None, None, 670.0, 684.2, "reviewed", None,
     "Valuation stretched vs growth; buzz carrying the score.", "Earnings beat with margin expansion and lower stock comp", "Passing was right. It lagged SPY."),
    ("SOFI", "real", "buy", "revenge", 2, 2, 33, 16.2, 20.0, 15.0, 2500.0, 14.4, 672.0, 678.0, "reviewed", "stop",
     "Make back the AMD loss quickly.", "", "Revenge trade, oversized. Never again."),
    ("AAPL", "real", "buy", "confident", 5, 8, 26, 221.0, 250.0, 208.0, 1500.0, None, 674.0, None, "closed", None,
     "Services margin + buyback; pulled back to 50-day average.", "Services growth under 10% or iPhone units guided down", ""),
    ("NVDA", "real", "buy", "calm", 4, 8, 34, 166.0, 200.0, 152.0, 1500.0, None, 671.0, None, "open", None,
     "Data-centre demand still supply-constrained; insiders not selling into strength.", "Hyperscaler capex guidance cut", ""),
    ("AMD", "real", "watch", "bored", 2, 4, 6, 168.9, 190.0, 155.0, None, None, 682.0, None, "open", None,
     "Might run into earnings.", "", ""),
]


# Older closed trades, so the trade analytics have enough to work with. Same
# fields as above, plus setup and mistake tags. Reviewed with no lesson text.
_DEMO_OLDER = [
    ("NVDA", "real", "buy", "calm", 4, 9, 188, 131.0, 152.0, 124.0, 1300.0, 151.2, 604.0, 612.0, ["pullback"], []),
    ("COIN", "real", "buy", "fomo", 4, 3, 181, 262.0, 330.0, 244.0, 1400.0, 243.0, 606.0, 604.0, ["social_buzz"], ["chased"]),
    ("MSFT", "real", "buy", "calm", 3, 8, 174, 446.0, 480.0, 432.0, 1500.0, 471.5, 609.0, 616.0, ["pullback"], []),
    ("RKLB", "real", "buy", "greed", 5, 4, 167, 28.0, 38.0, 25.5, 1500.0, 25.4, 611.0, 613.0, ["breakout"], []),
    ("KO", "real", "buy", "calm", 3, 8, 160, 68.5, 73.0, 67.0, 1000.0, 67.0, 613.0, 615.0, ["pullback"], []),
    ("AMD", "real", "buy", "confident", 4, 7, 152, 141.0, 165.0, 133.0, 1200.0, 154.0, 616.0, 622.0, ["momentum"], ["cut_winner"]),
    ("PLTR", "real", "buy", "fomo", 5, 2, 145, 49.0, 62.0, 45.5, 1800.0, 43.6, 618.0, 617.0, ["social_buzz"], ["chased", "held_past_stop"]),
    ("GOOGL", "real", "buy", "calm", 4, 9, 137, 171.0, 190.0, 164.0, 1400.0, 189.0, 621.0, 630.0, ["breakout"], []),
    ("DKNG", "real", "buy", "bored", 2, 4, 130, 39.0, 46.0, 36.8, 900.0, 36.8, 624.0, 627.0, ["social_buzz"], []),
    ("PEP", "real", "buy", "calm", 3, 8, 122, 137.0, 147.0, 133.0, 1100.0, 141.8, 627.0, 634.0, ["pullback"], []),
    ("HOOD", "real", "buy", "confident", 5, 6, 114, 61.0, 78.0, 56.0, 1300.0, 74.5, 630.0, 637.0, ["breakout"], ["cut_winner"]),
    ("TSLA", "real", "buy", "revenge", 3, 2, 107, 338.0, 400.0, 318.0, 2400.0, 305.0, 634.0, 636.0, ["social_buzz"], ["held_past_stop", "oversized"]),
    ("AAPL", "real", "buy", "calm", 4, 9, 99, 208.0, 224.0, 201.5, 1500.0, 201.3, 638.0, 641.0, ["pullback"], []),
    ("SHOP", "real", "buy", "calm", 4, 8, 92, 112.0, 130.0, 105.0, 1200.0, 127.4, 641.0, 650.0, ["breakout"], []),
    ("AMC", "real", "buy", "fomo", 3, 1, 85, 4.1, 6.0, 3.6, 500.0, 3.6, 645.0, 648.0, ["social_buzz"], ["chased", "no_plan"]),
    ("CRWD", "real", "buy", "confident", 3, 7, 77, 412.0, 460.0, 392.0, 1500.0, 437.0, 650.0, 658.0, ["breakout"], []),
    ("UBER", "real", "buy", "calm", 4, 8, 69, 84.0, 94.0, 80.0, 1300.0, 80.1, 655.0, 660.0, ["momentum"], []),
]


def seed_demo_if_empty(quote_fn: QuoteFn | None = None, force: bool = False) -> bool:
    """Seed ~10 believable journal entries (demo mode, empty journal, once)."""
    if not force and not _demo_mode():
        return False
    init_tables()
    with _lock:   # two pages loading at once must not both find the journal empty
        return _seed_demo(quote_fn)


def _seed_demo(quote_fn: QuoteFn | None) -> bool:
    meta = db.kv_get(META_KEY)
    if isinstance(meta, dict) and meta.get("demo_seeded"):
        return False
    with db.get_conn() as conn:
        if conn.execute("SELECT COUNT(*) FROM journal").fetchone()[0]:
            return False
    now = _now()
    ids = {c["id"] for c in checklist_def()}
    order = [c["id"] for c in checklist_def()]
    with _lock:
        older = [(*d[:14], "reviewed", "stop" if d[11] <= d[9] * 1.002 else "neither",
                  "" if d[5] < 5 else "Setup, level and catalyst written down before the open.",
                  "" if d[5] < 5 else "A close back under the level it broke out of", "", *d[14:]) for d in _DEMO_OLDER]
        for (tk, acct, action, emo, conf, checks, ago, entry, target, stop, size, exit_px,
             spy0, spy1, status, hf, thesis, inval, lesson, *tags) in [*older, *_DEMO]:
            created = now - timedelta(days=ago, hours=3)
            ck = {i: (n < checks) for n, i in enumerate(order) if i in ids}
            snap = {"taken_at": _iso(created), "in_scan": True, "price": entry, "spy": spy0,
                    "score": 50 + (sum(map(ord, tk)) % 35), "rating": "Buy", "demo": True}
            e = {"ticker": tk, "account": acct, "action": action, "emotion": emo, "confidence": conf,
                 "entry": entry, "target": target, "stop": stop, "size_usd": size, "thesis": thesis,
                 "invalidation": inval, "checklist": ck, "signal_snapshot": snap,
                 "created_at": _iso(created), "closed_at": None, "status": status}
            outcome = None
            closed_at = None
            if exit_px is not None:
                closed_at = created + timedelta(days=max(3, ago // 2) if not tags else 4 + ago % 19)
                e["closed_at"] = _iso(closed_at)
            if status == "reviewed":
                p_end = exit_px if exit_px is not None else _price(quote_fn, tk) or entry
                outcome = grade(e, p_end, spy1, [], "exit" if exit_px is not None else "mark")
                outcome["hit_first"] = hf
                outcome["hit_note"] = {"stop": "Stop reached first (daily closes).",
                                       "target": "Target reached first (daily closes).",
                                       "neither": "Neither level was reached on a daily close."}.get(hf, "No stop/target to check.")
                if hf == "stop" and exit_px is not None and stop and exit_px < stop * 0.97:
                    outcome["plan_followed"], outcome["plan_note"] = False, "exited well past the stop"
                outcome["graded_at"] = _iso(closed_at + timedelta(days=1) if tags else created + timedelta(days=ago - 1))
            elif status == "closed":
                closed_at = created + timedelta(days=ago - 2)
                exit_px = 229.5
                outcome = {"spy_exit": 681.0}
            review_at = created + timedelta(days=min(_review_days(), ago - 1 if status == "closed" else 30))
            if status == "closed":
                review_at = closed_at
            row = {"created_at": _iso(created), "updated_at": _iso(created), "ticker": tk, "account": acct,
                   "action": action, "thesis": thesis, "catalyst": "", "invalidation": inval,
                   "entry": entry, "target": target, "stop": stop, "horizon_days": 30 if acct != "long_term" else 365,
                   "size_usd": size, "confidence": conf, "emotion": emo, "checklist_json": json.dumps(ck),
                   "signal_snapshot_json": json.dumps(snap), "ai_bear_case": None, "status": status,
                   "review_at": _iso(review_at), "closed_at": _iso(closed_at) if closed_at else None,
                   "exit_price": exit_px, "outcome_json": json.dumps(outcome) if outcome else None,
                   "lesson": lesson, "demo": 1,
                   "setup_tags": json.dumps(tags[0] if tags else []),
                   "mistake_tags": json.dumps(tags[1] if tags else [])}
            keys = list(row)
            with db.get_conn() as conn:
                conn.execute(f"INSERT INTO journal ({','.join(keys)}) VALUES ({','.join('?' * len(keys))})",
                             [row[k] for k in keys])
    db.kv_set(META_KEY, {"demo_seeded": True})
    return True
