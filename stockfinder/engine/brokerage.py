"""Linked brokerage accounts — read-only.

Three ways in, one data model:

* **SnapTrade Personal** (free for personal use). SnapTrade links Fidelity and
  most US brokers over OAuth; StockFinder only ever *reads* accounts, positions
  and balances with a Personal API key (clientId + consumerKey). Personal keys
  belong to one user, so no user is registered and userId/userSecret are never
  sent.
* **Fidelity CSV** (zero keys). The "Download" button on Fidelity's Portfolio
  Positions page saves a CSV; we parse it (plus any plain ticker/shares/cost CSV).
* **Alpaca** (live, read-only; the sandbox is for testing only).

Everything lands in ``broker_accounts`` / ``broker_positions`` and is mirrored
into the Portfolio ``holdings`` table, tagged ``source='broker:<provider>'``, so
P/L, sell-rule alerts, risk exposure and the overnight movers all run on real
holdings. Manually entered holdings are left alone.

StockFinder is read-only here (no order/trade endpoint). Key values stay out
of logs, responses and error messages.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import io
import json
import math
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import urlencode

import requests

from .. import db
from ..config import CONFIG

SNAP_BASE = "https://api.snaptrade.com"
ALPACA_LIVE = "https://api.alpaca.markets"
ALPACA_SANDBOX = "https://paper-api.alpaca.markets"

PROVIDERS: dict[str, str] = {"snaptrade": "SnapTrade", "fidelity_csv": "Fidelity", "csv": "CSV import",
                             "alpaca": "Alpaca"}
API_PROVIDERS = ("snaptrade", "alpaca")
KIND_LABELS: dict[str, str] = {"taxable": "Taxable", "roth_ira": "Roth IRA", "trad_ira": "Traditional IRA",
                               "401k": "401(k)", "hsa": "HSA", "other": "Other"}
RETIREMENT = frozenset({"roth_ira", "trad_ira", "401k", "hsa"})

# Fidelity core / money-market positions (shown with a trailing "**" in the CSV)
MONEY_MARKET = frozenset({"SPAXX", "FDRXX", "FZFXX", "FCASH", "SPRXX", "FZDXX", "FDLXX", "FMPXX",
                          "CORE", "FTEXX", "FZCXX", "VMFXX", "SWVXX"})
_TICKER_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")
TRADEABLE_KINDS = {"", "stock", "equity", "etf", "adr", "preferred_stock", "cef", "mutualfund",
                   "mutual_fund", "us_equity", "cs", "et", "oef", "ad", "ps"}

AUTH_HINT = ("Check the clientId/consumerKey in Settings → Brokerage; Personal keys need 2FA "
             "enabled on your SnapTrade account.")
SYNC_COOLDOWN_S = 45            # SnapTrade Personal is rate-limited (≈10 calls/min per account)
STATUS_KEY = "broker_status"
SHAPE_KEY = "broker_shapes"
DEMO_DISMISSED_KEY = "broker_demo_dismissed"

_lock = threading.RLock()
_sync_lock = threading.Lock()
_inited_for: str | None = None
_state: dict[str, Any] = {"syncing": False, "last_tick": {}, "last_manual": 0.0}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS broker_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider TEXT NOT NULL,            -- snaptrade | fidelity_csv | csv | alpaca
    external_id TEXT NOT NULL,         -- provider's account id, or a hash of the account number
    name TEXT,
    mask TEXT,                         -- last digits only, never the full number
    institution TEXT,
    kind TEXT,                         -- taxable | roth_ira | trad_ira | 401k | hsa | other
    raw_type TEXT,
    currency TEXT DEFAULT 'USD',
    value REAL,
    cash REAL,
    day_change REAL,
    day_change_est INTEGER DEFAULT 0,  -- 1 = estimated from quotes, not reported by the broker
    total_gain REAL,
    as_of TEXT,
    last_sync TEXT,
    error TEXT,
    demo INTEGER NOT NULL DEFAULT 0,
    UNIQUE(provider, external_id)
);
-- sell rules of synced holdings that dropped out of a sync, so a temporary miss
-- (blank quantity, an account briefly absent) doesn't erase stops/targets
CREATE TABLE IF NOT EXISTS broker_rules (
    source TEXT NOT NULL,
    acct TEXT NOT NULL,                -- account external id, or '*' = any account
    ticker TEXT NOT NULL,
    take_profit_pct REAL,
    stop_loss_pct REAL,
    trailing_stop_pct REAL,
    peak_price REAL,
    saved_at TEXT,
    PRIMARY KEY (source, acct, ticker)
);
CREATE TABLE IF NOT EXISTS broker_positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    ticker TEXT NOT NULL,
    description TEXT,
    kind TEXT,
    shares REAL,
    price REAL,
    cost_basis_per_share REAL,
    market_value REAL,
    day_change REAL,
    total_gain REAL,
    is_cash INTEGER DEFAULT 0,
    bought_at TEXT,
    as_of TEXT
);
CREATE INDEX IF NOT EXISTS idx_bpos_acct ON broker_positions(account_id);
-- trade inbox: share-count changes between two syncs of the same account
CREATE TABLE IF NOT EXISTS broker_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    detected_at TEXT NOT NULL,
    provider TEXT NOT NULL,
    account_id INTEGER,
    account TEXT,                      -- display name ("Fidelity · Individual")
    account_kind TEXT,
    ticker TEXT NOT NULL,
    kind TEXT NOT NULL,                -- buy | sell | increase | decrease
    shares_before REAL,
    shares_after REAL,
    shares_delta REAL,
    price REAL,
    cost_basis REAL,                   -- per-share cost before the change (for sells)
    matched_plan_id INTEGER,           -- journal plan it was linked to
    journal_id INTEGER,                -- journal entry created / reviewed from it
    status TEXT NOT NULL DEFAULT 'open',   -- open | linked | dismissed
    resolved_at TEXT,
    demo INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_bev_status ON broker_events(status, detected_at);
"""


class BrokerError(ValueError):
    """User-facing problem (routes turn it into a 400)."""


# ------------------------------------------------------------------ helpers --
def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _demo_mode() -> bool:
    try:
        from stockfinder import server
        return bool(getattr(server, "DEMO_MODE", False))
    except Exception:
        return False


def num(v: Any) -> float | None:
    """Parse anything money-ish: 1234.5, "1,234.56", "$1,234.56", "+$12.30",
    "-$5", "$-5", "(5.00)", "-1.23%", "--", "n/a" → float or None."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        f = float(v)
        return f if math.isfinite(f) else None
    if isinstance(v, dict):                      # {"amount": 12.3, "currency": "USD"}
        return num(v.get("amount") if "amount" in v else v.get("value"))
    s = str(v).strip().replace("\u2212", "-")
    if not s or s.lower() in ("--", "-", "n/a", "na", "none", "null", "nan"):
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()").replace("$", "").replace(",", "").replace("%", "").replace(" ", "")
    if s.startswith("+"):
        s = s[1:]
    if s.startswith("-"):
        neg, s = not neg, s[1:]
    try:
        f = float(s)
    except ValueError:
        return None
    if not math.isfinite(f):
        return None
    return -f if neg else f


def account_kind(*names: Any) -> str:
    """Map an account name / raw type to Long-term's account types."""
    s = " ".join(str(n or "") for n in names).upper()
    if not s.strip():
        return "taxable"
    if "ROTH" in s:
        return "roth_ira"
    if "HSA" in s or "HEALTH SAVINGS" in s:
        return "hsa"
    if re.search(r"401\s*\(?K\)?|403\s*\(?B\)?|457|BROKERAGELINK|\bTSP\b|THRIFT|RETIREMENT PLAN|SAVINGS PLAN", s):
        return "401k"
    if re.search(r"\bIRA\b|ROLLOVER|TRADITIONAL|\bSEP\b|SIMPLE IRA|RRSP|\bRSP\b", s):
        return "trad_ira"
    return "taxable"


def mask_number(n: Any) -> str:
    digits = re.sub(r"[^0-9A-Za-z]", "", str(n or ""))
    return ("…" + digits[-4:]) if digits else ""


def _hash_id(prefix: str, raw: str) -> str:
    return prefix + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def clean_symbol(s: Any) -> str:
    return str(s or "").strip().upper().rstrip("*").strip().lstrip("$")


def tradeable(ticker: str, kind: str = "") -> bool:
    return bool(_TICKER_RE.match(ticker or "")) and (kind or "").lower() in TRADEABLE_KINDS


def shape(obj: Any, depth: int = 0) -> Any:
    """Keys-only outline of a JSON value (no values ever) for the debug panel."""
    if depth > 5:
        return "…"
    if isinstance(obj, dict):
        items = list(obj.items())[:40]
        return {str(k)[:40]: shape(v, depth + 1) for k, v in items}
    if isinstance(obj, list):
        return [shape(obj[0], depth + 1)] if obj else []
    if obj is None:
        return "null"
    return type(obj).__name__


def _safe_err(e: BaseException) -> str:
    """Exception text can carry URLs (with clientId) — report only the type."""
    return f"Couldn't reach the server ({type(e).__name__}). Check your internet connection and try again."


# ------------------------------------------------------------------- tables --
def init_tables() -> None:
    global _inited_for
    key = str(db.DB_PATH)
    if _inited_for == key:
        return
    with _lock, db.get_conn() as conn:
        conn.executescript(_SCHEMA)
        conn.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT, updated_at TEXT)")
        cols = {r[1] for r in conn.execute("PRAGMA table_info(holdings)")}
        if cols:   # holdings exists (db.init_db ran): add the broker columns once
            for col, decl in (("source", "TEXT DEFAULT ''"), ("ext_ref", "TEXT"), ("broker_price", "REAL")):
                if col not in cols:
                    conn.execute(f"ALTER TABLE holdings ADD COLUMN {col} {decl}")
            _inited_for = key   # only once the columns are in: on a brand-new DB we can run before db.init_db


def purge_demo_if_live() -> bool:
    """Keeps demo accounts (fake prices) separate from real tracking."""
    init_tables()
    if _demo_mode():
        return False
    with db.get_conn() as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM broker_accounts WHERE demo=1")]
    if not ids and db.kv_get(DEMO_DISMISSED_KEY) is None:
        return False
    with _lock, db.get_conn() as conn:
        for aid in ids:
            conn.execute("DELETE FROM holdings WHERE source LIKE 'broker:%' AND ext_ref LIKE ?", (f"{aid}:%",))
            conn.execute("DELETE FROM broker_positions WHERE account_id=?", (aid,))
        conn.execute("DELETE FROM broker_accounts WHERE demo=1")
        conn.execute("DELETE FROM kv WHERE k=?", (DEMO_DISMISSED_KEY,))
        st = {k: v for k, v in (_status_all() or {}).items() if not (v or {}).get("demo")}
    db.kv_set(STATUS_KEY, st)
    return True


def _status_all() -> dict:
    v = db.kv_get(STATUS_KEY)
    return v if isinstance(v, dict) else {}


def _set_status(provider: str, **fields) -> None:
    st = _status_all()
    cur = st.get(provider) or {}
    cur.update(fields)
    st[provider] = cur
    db.kv_set(STATUS_KEY, st)


def _record_shape(provider: str, endpoint: str, payload: Any) -> None:
    shapes = db.kv_get(SHAPE_KEY) or {}
    shapes.setdefault(provider, {})[endpoint] = {"at": _now(), "shape": shape(payload)}
    db.kv_set(SHAPE_KEY, shapes)


# ---------------------------------------------------------------- snaptrade --
def snap_signature(consumer_key: str, path: str, query: str, content: Any = None) -> str:
    """SnapTrade request signature (docs.snaptrade.com/docs/request-signatures):
    HMAC-SHA256(consumerKey, canonical JSON of {content, path, query}) → base64."""
    if content in ({}, "", None):
        content = None
    payload = json.dumps({"content": content, "path": path, "query": query},
                         sort_keys=True, separators=(",", ":"))
    digest = hmac.new(consumer_key.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def snap_keys() -> tuple[str, str]:
    k = CONFIG.get("keys") or {}
    return (str(k.get("snaptrade_client_id") or "").strip(), str(k.get("snaptrade_consumer_key") or "").strip())


def snap_configured() -> bool:
    cid, ck = snap_keys()
    return bool(cid and ck)


class SnapError(Exception):
    def __init__(self, msg: str, hint: str = "", status: int | None = None):
        super().__init__(msg)
        self.hint, self.status = hint, status


def snap_get(path: str, extra: list[tuple[str, str]] | None = None, *, http=requests,
             clock: Callable[[], float] = time.time) -> Any:
    """Signed GET. Raises SnapError with a plain-language message and fix hint."""
    cid, ck = snap_keys()
    if not (cid and ck):
        raise SnapError("SnapTrade isn't set up yet.", "Add your Personal API key (clientId and consumerKey) "
                        "on the Accounts page.")
    query = urlencode([("clientId", cid), ("timestamp", str(int(clock())))] + list(extra or []))
    sig = snap_signature(ck, path, query, None)
    try:
        r = http.get(f"{SNAP_BASE}{path}?{query}", timeout=20,
                     headers={"Signature": sig, "Accept": "application/json"})
    except Exception as e:  # noqa: BLE001
        raise SnapError(_safe_err(e))
    if r.status_code in (401, 403):
        raise SnapError(f"SnapTrade refused the request ({r.status_code}).", AUTH_HINT, r.status_code)
    if r.status_code == 429:
        raise SnapError("SnapTrade's rate limit was hit (429).", "Wait a minute, then press Sync now.", 429)
    if r.status_code == 404:
        raise SnapError("SnapTrade returned 404 for this request.", "", 404)
    if r.status_code >= 400:
        detail = ""
        try:
            j = r.json()
            detail = str(j.get("detail") or j.get("message") or "")[:160] if isinstance(j, dict) else ""
        except Exception:
            pass
        raise SnapError(f"SnapTrade error {r.status_code}{': ' + detail if detail else ''}.",
                        "Try again later; if it keeps happening, check status.snaptrade.com.", r.status_code)
    try:
        return r.json()
    except Exception:
        raise SnapError("SnapTrade sent a response that isn't JSON.", "Try again in a minute.")


def _results(js: Any) -> list:
    if isinstance(js, list):
        return js
    if isinstance(js, dict):
        for k in ("results", "accounts", "positions", "data", "items"):
            if isinstance(js.get(k), list):
                return js[k]
    return []


def _first(d: dict, *paths: str) -> Any:
    """First non-empty value along dotted paths: _first(a, 'net_value.amount', 'balance.total.amount')."""
    for p in paths:
        cur: Any = d
        for part in p.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
            if cur is None:
                break
        if cur not in (None, ""):
            return cur
    return None


def parse_snap_accounts(js: Any) -> tuple[list[dict], list[str]]:
    """v2 ``/accounts/all`` → {results:[ConnectionAccount]} and the legacy
    ``/accounts`` list (name/number/institution_name/balance.total) both work."""
    out, notes = [], []
    for a in _results(js):
        if not isinstance(a, dict):
            continue
        aid = _first(a, "id", "account_id", "brokerage_account_id")
        if not aid:
            continue
        if a.get("is_paper") is True:
            notes.append("Skipped a paper (simulated) account.")
            continue
        name = _first(a, "display_name", "name", "nickname") or "Account"
        number = _first(a, "masked_account_number", "number", "account_number")
        raw_type = _first(a, "raw_type", "meta.type", "type", "account_type") or ""
        inst = _first(a, "institution_name", "institution.name", "brokerage_authorization.brokerage.name",
                      "brokerage.name") or ""
        value = num(_first(a, "net_value", "balance.total", "total_value", "value"))
        cur = _first(a, "net_value.currency", "balance.total.currency", "currency") or "USD"
        if isinstance(cur, dict):
            cur = cur.get("code") or "USD"
        out.append({"external_id": str(aid), "name": str(name)[:80], "mask": mask_number(number),
                    "institution": str(inst)[:60], "raw_type": str(raw_type)[:40],
                    "kind": account_kind(raw_type, name), "currency": str(cur)[:6],
                    "value": value, "status": str(a.get("status") or "")[:30],
                    "account_kind": str(a.get("kind") or "")[:30],
                    "institution_id": str(a.get("institution_id") or "")[:60]})
    return out, notes


def parse_snap_positions(js: Any) -> tuple[list[dict], str | None]:
    """v2 positions (instrument/units/price/cost_basis/tax_lots/cash_equivalent)
    and legacy positions (symbol.symbol.symbol, units, price, average_purchase_price)."""
    rows = []
    for p in _results(js):
        if not isinstance(p, dict):
            continue
        inst = p.get("instrument") if isinstance(p.get("instrument"), dict) else None
        kind = ""
        if inst:
            sym = _first(inst, "symbol", "raw_symbol", "ticker")
            desc = inst.get("description") or ""
            kind = str(inst.get("kind") or "")
        else:                                       # legacy: symbol → {symbol: {symbol, description, type}}
            s = p.get("symbol")
            sym, desc = None, ""
            if isinstance(s, dict):
                inner = s.get("symbol")
                if isinstance(inner, dict):
                    sym = inner.get("symbol") or inner.get("raw_symbol")
                    desc = inner.get("description") or ""
                    t = inner.get("type")
                    kind = str((t.get("code") if isinstance(t, dict) else t) or "")
                else:
                    sym = inner or s.get("raw_symbol")
                    desc = s.get("description") or ""
            elif isinstance(s, str):
                sym = s
        if isinstance(sym, dict):
            sym = sym.get("symbol")
        tk = clean_symbol(sym)
        units = num(_first(p, "units", "fractional_units", "quantity"))
        price = num(p.get("price"))
        cps = num(_first(p, "cost_basis", "average_purchase_price", "average_price"))
        lots = [l for l in (p.get("tax_lots") or []) if isinstance(l, dict)]
        bought = None
        if lots:
            dates = sorted(str(l.get("original_purchase_date"))[:10] for l in lots if l.get("original_purchase_date"))
            bought = dates[0] if dates else None
            if cps is None:
                q = sum(num(l.get("quantity")) or 0 for l in lots)
                c = sum(num(l.get("cost_basis")) or 0 for l in lots)
                cps = c / q if q else None
        is_cash = bool(p.get("cash_equivalent")) or tk in MONEY_MARKET
        mv = (units * price) if (units is not None and price is not None) else num(p.get("market_value"))
        gain = num(p.get("open_pnl"))
        if gain is None and mv is not None and cps is not None and units:
            gain = mv - cps * units
        if not tk and not desc:
            continue
        rows.append({"ticker": tk or str(desc)[:12].upper(), "description": str(desc)[:120], "kind": kind.lower(),
                     "shares": units, "price": price, "cost_basis_per_share": cps, "market_value": mv,
                     "total_gain": gain, "day_change": None, "is_cash": is_cash, "bought_at": bought})
    as_of = _first(js, "data_freshness.as_of") if isinstance(js, dict) else None
    return rows, (str(as_of) if as_of else None)


def parse_snap_balances(js: Any) -> dict:
    """v2 {net_value, cash:[{currency,amount}], buying_power:[…]} or legacy
    [{currency:{code}, cash, buying_power}]."""
    out: dict[str, Any] = {"value": None, "cash": None, "as_of": None}
    if isinstance(js, dict):
        out["value"] = num(js.get("net_value") or js.get("total_value"))
        cash = js.get("cash")
        if isinstance(cash, list):
            vals = [num(c.get("amount") if isinstance(c, dict) else c) for c in cash
                    if not isinstance(c, dict) or str(c.get("currency") or "USD").upper() in ("USD", "")]
            vals = [v for v in vals if v is not None]
            out["cash"] = sum(vals) if vals else None
        else:
            out["cash"] = num(cash)
        af = _first(js, "data_freshness.as_of")
        out["as_of"] = str(af) if af else None
    elif isinstance(js, list):
        vals = []
        for b in js:
            if not isinstance(b, dict):
                continue
            cur = b.get("currency")
            code = (cur.get("code") if isinstance(cur, dict) else cur) or "USD"
            if str(code).upper() == "USD":
                v = num(b.get("cash"))
                if v is not None:
                    vals.append(v)
        out["cash"] = sum(vals) if vals else None
    return out


def fetch_snaptrade(http=requests) -> dict:
    """Read every linked account with positions and balances."""
    path = "/accounts/all"
    try:
        js = snap_get(path, http=http)
    except SnapError as e:
        if e.status != 404:
            raise
        path = "/api/v1/accounts"                # older deployments
        js = snap_get(path, http=http)
    _record_shape("snaptrade", path, js)
    accounts, notes = parse_snap_accounts(js)
    for a in accounts:
        aid = a["external_id"]
        try:
            pj = snap_get(f"/accounts/{aid}/positions/all", http=http)
            ppath = "positions/all"
        except SnapError as e:
            if e.status != 404:
                a["error"] = str(e)
                a["positions"] = None
                continue
            pj = snap_get(f"/api/v1/accounts/{aid}/positions", http=http)
            ppath = "positions (legacy)"
        _record_shape("snaptrade", "/accounts/{id}/" + ppath, pj)
        a["positions"], a["as_of"] = parse_snap_positions(pj)
        try:
            bj = snap_get(f"/accounts/{aid}/balances/v2", http=http)
            _record_shape("snaptrade", "/accounts/{id}/balances/v2", bj)
        except SnapError as e:
            if e.status in (401, 403):
                raise
            try:
                bj = snap_get(f"/api/v1/accounts/{aid}/balances", http=http)
                _record_shape("snaptrade", "/accounts/{id}/balances (legacy)", bj)
            except SnapError:
                bj = None
        b = parse_snap_balances(bj) if bj is not None else {}
        if b.get("value") is not None:
            a["value"] = b["value"]
        if b.get("cash") is not None:
            a["cash"] = b["cash"]
        a["as_of"] = a.get("as_of") or b.get("as_of")
        inst = a.get("institution") or ""
        a["institution"] = inst or ("Fidelity" if "fidelity" in (a.get("name") or "").lower() else "")
    return {"accounts": accounts, "notes": notes}


# ------------------------------------------------------------------- alpaca --
def alpaca_configured() -> bool:
    k = CONFIG.get("keys") or {}
    return bool(k.get("alpaca_key") and k.get("alpaca_secret"))


def alpaca_sandbox() -> bool:
    """Paper/sandbox accounts are gone in v3 — StockFinder only links real accounts.
    An old `alpaca_paper: true` in config.yaml is ignored."""
    return False


def fetch_alpaca(http=requests) -> dict:
    k = CONFIG["keys"]
    if not alpaca_configured():
        raise SnapError("Alpaca isn't set up yet.", "Add your Alpaca key and secret on the Accounts page.")
    base = ALPACA_SANDBOX if alpaca_sandbox() else ALPACA_LIVE
    hdr = {"APCA-API-KEY-ID": k["alpaca_key"], "APCA-API-SECRET-KEY": k["alpaca_secret"]}

    def get(path):
        try:
            r = http.get(base + path, timeout=15, headers=hdr)
        except Exception as e:  # noqa: BLE001
            raise SnapError(_safe_err(e))
        if r.status_code in (401, 403):
            raise SnapError(f"Alpaca refused the keys ({r.status_code}).",
                            "Check the Alpaca key and secret, and that the sandbox switch matches the kind of keys "
                            "(sandbox keys only work with the sandbox on).", r.status_code)
        if r.status_code != 200:
            raise SnapError(f"Alpaca error {r.status_code}.", "Try again in a minute.", r.status_code)
        return r.json()
    acct = get("/v2/account")
    pos = get("/v2/positions")
    _record_shape("alpaca", "/v2/account", acct)
    _record_shape("alpaca", "/v2/positions", pos)
    rows = []
    day = 0.0
    for p in pos if isinstance(pos, list) else []:
        if not isinstance(p, dict) or p.get("asset_class", "us_equity") != "us_equity":
            continue
        qty, cur, last = num(p.get("qty")), num(p.get("current_price")), num(p.get("lastday_price"))
        dc = (cur - last) * qty if None not in (qty, cur, last) else None
        day += dc or 0
        rows.append({"ticker": clean_symbol(p.get("symbol")), "description": "", "kind": "stock",
                     "shares": qty, "price": cur, "cost_basis_per_share": num(p.get("avg_entry_price")),
                     "market_value": num(p.get("market_value")), "total_gain": num(p.get("unrealized_pl")),
                     "day_change": dc, "is_cash": False, "bought_at": None})
    acct = acct if isinstance(acct, dict) else {}
    eq, last_eq = num(acct.get("equity")), num(acct.get("last_equity"))
    a = {"external_id": _hash_id("alp-", str(acct.get("account_number") or acct.get("id") or "alpaca")),
         "name": "Alpaca sandbox" if alpaca_sandbox() else "Alpaca", "mask": mask_number(acct.get("account_number")),
         "institution": "Alpaca", "raw_type": "sandbox" if alpaca_sandbox() else "individual", "kind": "taxable",
         "currency": acct.get("currency") or "USD", "value": eq, "cash": num(acct.get("cash")),
         "day_change": (eq - last_eq) if None not in (eq, last_eq) else (day if rows else None),
         "positions": rows, "as_of": _now()}
    return {"accounts": [a], "notes": []}


# --------------------------------------------------------------- csv import --
_HDR_ALIASES = {
    "account number": "acct_no", "account": "acct_no", "account name": "acct_name", "symbol": "symbol",
    "ticker": "symbol", "description": "description", "quantity": "qty", "shares": "qty", "qty": "qty",
    "last price": "price", "price": "price_or_cost", "current value": "value", "market value": "value",
    "today's gain/loss dollar": "day", "today's gain/loss $": "day", "total gain/loss dollar": "gain",
    "total gain/loss $": "gain", "cost basis total": "cost_total", "cost basis": "cost_total",
    "average cost basis": "avg_cost", "avg cost": "avg_cost", "avg_cost": "avg_cost", "cost_basis": "avg_cost",
    "cost": "avg_cost", "average cost": "avg_cost", "type": "type", "bought": "date", "date": "date",
}


def _norm_hdr(h: str) -> str:
    h = (h or "").replace("\ufeff", "").strip().strip('"').lower()
    return _HDR_ALIASES.get(h, h)


_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                        "nov", "dec"), 1)}


def fidelity_date(s: str) -> str | None:
    """"Dec-17-2026 4:05 p.m ET" → ISO timestamp (ET). Unknown formats pass through."""
    s = (s or "").strip().strip('"')
    m = re.match(r"([A-Za-z]{3})[a-z]*[- ](\d{1,2})[-, ]+(\d{4})(?:\s+(\d{1,2}):(\d{2})\s*([aApP])?)?", s)
    if not m or m.group(1).lower() not in _MONTHS:
        return s[:40] or None
    hh = int(m.group(4) or 0)
    if m.group(6) and m.group(6).lower() == "p" and hh < 12:
        hh += 12
    if m.group(6) and m.group(6).lower() == "a" and hh == 12:
        hh = 0
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("America/New_York")
    except Exception:  # pragma: no cover
        from datetime import timedelta
        tz = timezone(timedelta(hours=-5))
    try:
        return datetime(int(m.group(3)), _MONTHS[m.group(1).lower()], int(m.group(2)), hh,
                        int(m.group(5) or 0), tzinfo=tz).isoformat()
    except ValueError:
        return s[:40]


def parse_positions_csv(text: str) -> dict:
    """Fidelity "Portfolio Positions" download, or any ticker/shares/cost CSV.

    Returns {format, accounts:[{…, positions:[…]}], as_of, skipped, warnings}.
    """
    if not isinstance(text, str) or not text.strip():
        raise BrokerError("That file is empty. Download the positions CSV again and retry.")
    text = text.lstrip("\ufeff")
    rows = list(csv.reader(io.StringIO(text)))
    hi = -1
    for i, r in enumerate(rows[:40]):
        cells = {_norm_hdr(c) for c in r}
        if "symbol" in cells and ("qty" in cells or "value" in cells):
            hi = i
            break
    if hi < 0:
        raise BrokerError("Couldn't find a header row with Symbol and Quantity columns. Use Fidelity's "
                          "Positions → Download file, or a CSV with ticker, shares and cost columns.")
    hdr = [_norm_hdr(c) for c in rows[hi]]
    fidelity = "acct_name" in hdr or "acct_no" in hdr or "value" in hdr
    as_of = None
    for r in rows[hi + 1:]:
        line = " ".join(r)
        m = re.search(r"Date downloaded\s+(.+)", line, re.I)
        if m:
            as_of = fidelity_date(m.group(1))
    accounts: dict[str, dict] = {}
    skipped, warnings = 0, []
    for r in rows[hi + 1:]:
        if not any(c.strip() for c in r):
            continue
        rec = {hdr[i]: (r[i].strip() if i < len(r) else "") for i in range(len(hdr))}
        filled = sum(1 for c in r if c.strip())
        sym_raw = rec.get("symbol", "")
        if filled < 2 or (len(sym_raw) > 30 and not rec.get("qty")):
            continue                             # footer disclaimer / "Date downloaded" lines
        acct_no = rec.get("acct_no", "")
        acct_name = rec.get("acct_name", "") or ("Imported" if not fidelity else "Account")
        key = acct_no or acct_name
        if fidelity:
            ext = _hash_id("fid-", acct_no or acct_name)
            provider = "fidelity_csv"
        else:
            ext, provider = "csv-import", "csv"
        a = accounts.get(key)
        if a is None:
            a = accounts[key] = {"external_id": ext, "provider": provider,
                                 "name": acct_name if fidelity else "Imported CSV",
                                 "mask": mask_number(acct_no), "institution": "Fidelity" if fidelity else "",
                                 "raw_type": acct_name, "kind": account_kind(acct_name) if fidelity else "taxable",
                                 "currency": "USD", "positions": []}
        desc = rec.get("description", "")
        pending = "pending" in (sym_raw + " " + desc).lower() and not rec.get("qty")
        tk = clean_symbol(sym_raw)
        unlisted = False
        kind_override = None
        qty = num(rec.get("qty"))
        price = num(rec.get("price")) if "price" in rec else None
        value = num(rec.get("value"))
        cost_total = num(rec.get("cost_total"))
        avg = num(rec.get("avg_cost"))
        if not fidelity and "price_or_cost" in rec:
            # a lone "Price" column: it's the cost basis only when no cost column exists;
            # next to "Cost Basis Total" / "Average Cost" it's the current price
            if avg is None and cost_total is None:
                avg = num(rec.get("price_or_cost"))
            elif price is None:
                price = num(rec.get("price_or_cost"))
        if fidelity and price is None and "price_or_cost" in rec:
            price = num(rec.get("price_or_cost"))
        is_cash = pending or sym_raw.strip().endswith("**") or tk in MONEY_MARKET or "MONEY MARKET" in desc.upper()
        if pending:
            tk, desc = "PENDING", "Pending activity"
        if not tk:
            if desc and value is not None:       # e.g. a 401(k) fund listed without a ticker
                tk = re.sub(r"[^A-Z0-9]", "", desc.upper())[:10] or "FUND"
                unlisted = True
            else:
                skipped += 1
                continue
        if is_cash:
            if value is None:
                value = qty if qty is not None else None
            if price is None and qty is not None:
                price = 1.0
        if not is_cash and qty is None and value is None:
            skipped += 1
            continue
        if not is_cash and not unlisted and not _TICKER_RE.match(tk):
            if re.search(r"[^A-Z0-9.\- /]", tk) or value is None:     # markup / footnote junk, or no value
                skipped += 1
                continue
            # real money that isn't a stock symbol: options (-AAPL270115C200) and CUSIP-numbered
            # Treasuries / CDs (912797…). Count them in the account, never mirror them.
            opt = re.match(r"^-?[A-Z]{1,6}\d{6}[CP][\d.]+$", tk)
            unlisted = True
            kind_override = "option" if opt else ("bond" if re.match(r"^\d[0-9A-Z]{8}$", tk) else "other")
            tk = tk.lstrip("-")[:24]
        if price is None and value is not None and qty:
            price = value / qty
        if value is None and price is not None and qty is not None:
            value = price * qty
        if avg is None and cost_total is not None and qty:
            avg = cost_total / qty
        gain = num(rec.get("gain"))
        if gain is None and value is not None and cost_total is not None and not is_cash:
            gain = value - cost_total            # options carry a ×100 multiplier, so totals beat per-share math
        if gain is None and value is not None and avg is not None and qty and not is_cash:
            gain = value - avg * qty
        a["positions"].append({
            "ticker": tk, "description": desc[:120],
            "kind": "cash" if is_cash else (kind_override or ("unlisted" if unlisted else "")),
            "shares": qty, "price": price, "cost_basis_per_share": None if is_cash else avg,
            "market_value": value, "day_change": num(rec.get("day")), "total_gain": None if is_cash else gain,
            "is_cash": is_cash, "bought_at": (rec.get("date") or None) if not fidelity else None})
    out = []
    for a in accounts.values():
        ps = a["positions"]
        if not ps:
            continue
        vals = [p["market_value"] for p in ps if p["market_value"] is not None]
        a["value"] = round(sum(vals), 2) if vals else None
        a["cash"] = round(sum(p["market_value"] or 0 for p in ps if p["is_cash"]), 2)
        days = [p["day_change"] for p in ps if p["day_change"] is not None]
        a["day_change"] = round(sum(days), 2) if days else None
        gains = [p["total_gain"] for p in ps if p["total_gain"] is not None]
        a["total_gain"] = round(sum(gains), 2) if gains else None
        a["as_of"] = as_of
        out.append(a)
    if not out:
        raise BrokerError("No positions found in that file. Make sure it's the Positions download "
                          "(not Activity or Balances).")
    return {"format": "fidelity" if fidelity else "generic", "accounts": out, "as_of": as_of,
            "skipped": skipped, "warnings": warnings}


# ------------------------------------------------------------------ storage --
def _merge_positions(ps: list[dict]) -> list[dict]:
    """Same symbol twice in one account (e.g. Cash + Margin lines) → one row."""
    by: dict[str, dict] = {}
    for p in ps:
        k = p["ticker"]
        if k not in by:
            by[k] = dict(p)
            continue
        m = by[k]
        s1, s2 = m.get("shares") or 0, p.get("shares") or 0
        c1, c2 = m.get("cost_basis_per_share"), p.get("cost_basis_per_share")
        if c1 is not None and c2 is not None and (s1 + s2):
            m["cost_basis_per_share"] = (c1 * s1 + c2 * s2) / (s1 + s2)
        for f in ("shares", "market_value", "day_change", "total_gain"):
            if p.get(f) is not None:
                m[f] = (m.get(f) or 0) + p[f]
        m["bought_at"] = min(filter(None, [m.get("bought_at"), p.get("bought_at")]), default=None)
    return list(by.values())


def store_accounts(provider: str, accounts: list[dict], *, replace_all: bool, demo: bool = False) -> list[int]:
    """Upsert accounts (+ replace their positions). replace_all drops the
    provider's accounts that weren't returned (API providers)."""
    init_tables()
    now = _now()
    ids = []
    with _lock, db.get_conn() as conn:
        for a in accounts:
            prov = a.get("provider") or provider
            row = conn.execute("SELECT id FROM broker_accounts WHERE provider=? AND external_id=?",
                               (prov, a["external_id"])).fetchone()
            vals = (a.get("name"), a.get("mask"), a.get("institution"), a.get("kind") or "taxable",
                    a.get("raw_type"), a.get("currency") or "USD", a.get("value"), a.get("cash"),
                    a.get("day_change"), 1 if a.get("day_change_est") else 0, a.get("total_gain"),
                    a.get("as_of") or now, now, a.get("error"), 1 if demo else 0)
            fresh = row is None             # first-ever sync of this account = history, never "new trades"
            if row:
                aid = row[0]
                conn.execute("""UPDATE broker_accounts SET name=?, mask=?, institution=?, kind=?, raw_type=?,
                    currency=?, value=?, cash=?, day_change=?, day_change_est=?, total_gain=?, as_of=?,
                    last_sync=?, error=?, demo=? WHERE id=?""", (*vals, aid))
            else:
                aid = conn.execute("""INSERT INTO broker_accounts (name, mask, institution, kind, raw_type,
                    currency, value, cash, day_change, day_change_est, total_gain, as_of, last_sync, error, demo,
                    provider, external_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                                   (*vals, prov, a["external_id"])).lastrowid
            ids.append(aid)
            if a.get("positions") is not None:     # None = positions call failed: keep the old ones
                before = [dict(r) for r in conn.execute("SELECT * FROM broker_positions WHERE account_id=?", (aid,))]
                if not fresh and not demo and not _demo_mode():
                    try:
                        _record_events(conn, prov, aid, a, position_diff(before, _merge_positions(a["positions"])), now)
                    except Exception:   # the inbox is a convenience: never break a sync over it
                        pass
                conn.execute("DELETE FROM broker_positions WHERE account_id=?", (aid,))
                for p in _merge_positions(a["positions"]):
                    conn.execute("""INSERT INTO broker_positions (account_id, ticker, description, kind, shares,
                        price, cost_basis_per_share, market_value, day_change, total_gain, is_cash, bought_at, as_of)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                                 (aid, p["ticker"], p.get("description"), p.get("kind"), p.get("shares"),
                                  p.get("price"), p.get("cost_basis_per_share"), p.get("market_value"),
                                  p.get("day_change"), p.get("total_gain"), 1 if p.get("is_cash") else 0,
                                  p.get("bought_at"), a.get("as_of") or now))
        if replace_all:
            keep = ",".join(str(i) for i in ids) or "-1"
            gone = [r[0] for r in conn.execute(
                f"SELECT id FROM broker_accounts WHERE provider=? AND id NOT IN ({keep})", (provider,))]
            for g in gone:
                conn.execute("DELETE FROM broker_positions WHERE account_id=?", (g,))
                conn.execute("DELETE FROM broker_accounts WHERE id=?", (g,))
    return ids


def remove_provider(provider: str) -> int:
    init_tables()
    with _lock, db.get_conn() as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM broker_accounts WHERE provider=?", (provider,))]
        for aid in ids:
            conn.execute("DELETE FROM broker_positions WHERE account_id=?", (aid,))
        conn.execute("DELETE FROM broker_accounts WHERE provider=?", (provider,))
        n = conn.execute("DELETE FROM holdings WHERE source=?", (f"broker:{provider}",)).rowcount
    st = _status_all()
    st.pop(provider, None)
    db.kv_set(STATUS_KEY, st)
    return n


# ------------------------------------------------------------- trade inbox --
EVENT_MIN_FRAC = 0.01           # share changes under 1% = dividend reinvestment / rounding, not a trade


def _pos_map(ps: list[dict]) -> dict[str, dict]:
    """ticker -> {shares, price, cps} for tradeable, non-cash positions with a known share count."""
    out: dict[str, dict] = {}
    for p in ps or []:
        tk = p.get("ticker") or ""
        sh = num(p.get("shares"))
        if p.get("is_cash") or sh is None or not tradeable(tk, p.get("kind") or ""):
            continue
        out[tk] = {"shares": sh, "price": num(p.get("price")),
                   "cps": num(p.get("cost_basis_per_share"))}
    return out


def position_diff(old: list[dict], new: list[dict], min_frac: float = EVENT_MIN_FRAC) -> list[dict]:
    """What changed between two syncs of ONE account: new positions (buy), gone
    positions (sell) and share-count changes (increase / decrease). Pure.
    Changes smaller than ``min_frac`` of the old position are ignored (dividend
    reinvestment, fractional rounding). If an account that held three or more
    positions suddenly reads as empty, that's treated as a bad read, not a sale."""
    a, b = _pos_map(old), _pos_map(new)
    if not b and len(a) >= 3:
        return []       # every position vanished at once: far more likely a bad read than a fire sale
    out = []
    for tk in sorted(set(a) | set(b)):
        s0 = a.get(tk, {}).get("shares") or 0.0
        s1 = b.get(tk, {}).get("shares") or 0.0
        d = s1 - s0
        if abs(d) < 1e-6 or (s0 > 0 and s1 > 0 and abs(d) / s0 < min_frac):
            continue
        kind = ("buy" if s0 <= 0 else "increase") if d > 0 else ("sell" if s1 <= 0 else "decrease")
        price = (b.get(tk) or {}).get("price") or (a.get(tk) or {}).get("price")
        out.append({"ticker": tk, "kind": kind, "shares_before": round(s0, 6), "shares_after": round(s1, 6),
                    "shares_delta": round(d, 6), "price": price, "cost_basis": (a.get(tk) or {}).get("cps")})
    return out


def _record_events(conn, provider: str, aid: int, acct: dict, events: list[dict], now: str) -> int:
    label = f"{_label(provider, acct.get('institution'))} · {acct.get('name') or ''}".strip(" ·")
    for ev in events:
        conn.execute("""INSERT INTO broker_events (detected_at, provider, account_id, account, account_kind, ticker,
            kind, shares_before, shares_after, shares_delta, price, cost_basis, status, demo)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'open',0)""",
                     (now, provider, aid, label, acct.get("kind") or "taxable", ev["ticker"], ev["kind"],
                      ev["shares_before"], ev["shares_after"], ev["shares_delta"], ev["price"], ev["cost_basis"]))
    return len(events)


# ---------------------------------------------------------- portfolio mirror --
def mirror_holdings(provider: str) -> dict:
    """Upsert synced positions into Portfolio holdings (one row per account +
    ticker, source='broker:<provider>'), and remove rows no longer held.
    Manual holdings (source '' / NULL) are never touched. Sell rules and the
    trailing-stop peak on synced rows survive every sync."""
    init_tables()
    src = f"broker:{provider}"
    if not (CONFIG.get("brokerage") or {}).get("mirror_to_portfolio", True):
        with _lock, db.get_conn() as conn:
            n = conn.execute("DELETE FROM holdings WHERE source=?", (src,)).rowcount
        return {"added": 0, "updated": 0, "removed": n}
    with db.get_conn() as conn:
        pos = conn.execute("""SELECT p.*, a.name AS acct_name, a.institution AS inst, a.external_id AS acct_ext
            FROM broker_positions p JOIN broker_accounts a ON a.id=p.account_id WHERE a.provider=?""",
                           (provider,)).fetchall()
        ext_of = {str(r["id"]): r["external_id"] for r in conn.execute(
            "SELECT id, external_id FROM broker_accounts WHERE provider=?", (provider,))}
        saved_rules = {(r["acct"], r["ticker"]): dict(r) for r in conn.execute(
            "SELECT * FROM broker_rules WHERE source=?", (src,))}
        existing = {r["ext_ref"]: dict(r) for r in conn.execute(
            "SELECT * FROM holdings WHERE source=?", (src,))}
        legacy = [dict(r) for r in conn.execute(
            "SELECT * FROM holdings WHERE (source IS NULL OR source='') AND notes='alpaca'")] \
            if provider == "alpaca" else []
    want: dict[str, dict] = {}
    for p in pos:
        tk = p["ticker"]
        if p["is_cash"] or not tradeable(tk, p["kind"] or "") or not (p["shares"] or 0) > 0:
            continue
        want[f"{p['account_id']}:{tk}"] = dict(p)
    added = updated = 0
    now = db.now_iso()
    with _lock, db.get_conn() as conn:
        for ref, p in want.items():
            price = p["price"]
            cps = p["cost_basis_per_share"]
            cps = cps if cps is not None else (price or 0.0)
            label = f"{PROVIDERS.get(provider, provider) if provider != 'snaptrade' else (p['inst'] or 'SnapTrade')} · {p['acct_name'] or ''}".strip(" ·")
            h = existing.get(ref)
            if h is None and legacy:
                h = next((x for x in legacy if x["ticker"] == p["ticker"]), None)
                if h:
                    legacy.remove(h)
            if h:
                conn.execute("""UPDATE holdings SET shares=?, cost_basis=?, broker_price=?, notes=?, source=?, ext_ref=?,
                    bought_at=COALESCE(bought_at, ?) WHERE id=?""",
                             (float(p["shares"]), float(cps), price, label, src, ref, p["bought_at"], h["id"]))
                updated += 1
            else:
                rules = saved_rules.get((p["acct_ext"], p["ticker"])) or saved_rules.get(("*", p["ticker"])) or {}
                conn.execute("""INSERT INTO holdings (ticker, shares, cost_basis, bought_at, peak_price, notes,
                    created_at, source, ext_ref, broker_price, take_profit_pct, stop_loss_pct, trailing_stop_pct)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                             (p["ticker"], float(p["shares"]), float(cps), p["bought_at"],
                              float(rules.get("peak_price") or 0.0), label, now, src, ref, price,
                              rules.get("take_profit_pct"), rules.get("stop_loss_pct"),
                              rules.get("trailing_stop_pct")))
                added += 1
        stale = [(ref, h) for ref, h in existing.items() if ref not in want]
        for ref, h in stale:
            if any(h.get(k) is not None for k in ("take_profit_pct", "stop_loss_pct", "trailing_stop_pct")):
                acct = ext_of.get(str(ref).split(":", 1)[0]) or "*"
                for key in {acct, "*"}:
                    conn.execute("""INSERT OR REPLACE INTO broker_rules (source, acct, ticker, take_profit_pct,
                        stop_loss_pct, trailing_stop_pct, peak_price, saved_at) VALUES (?,?,?,?,?,?,?,?)""",
                                 (src, key, h["ticker"], h.get("take_profit_pct"), h.get("stop_loss_pct"),
                                  h.get("trailing_stop_pct"), h.get("peak_price"), now))
            conn.execute("DELETE FROM holdings WHERE id=?", (h["id"],))
    return {"added": added, "updated": updated, "removed": len(stale)}


# --------------------------------------------------------------------- sync --
def _estimate_day_change(accounts: list[dict], quote_fn: Callable | None) -> None:
    if quote_fn is None:
        return
    for a in accounts:
        if a.get("day_change") is not None or not a.get("positions"):
            continue
        tot, hit = 0.0, False
        for p in a["positions"]:
            if p.get("is_cash") or not p.get("market_value") or not tradeable(p["ticker"], p.get("kind") or ""):
                continue
            try:
                q = quote_fn(p["ticker"]) or {}
            except Exception:
                q = {}
            dcp = num(q.get("day_change_pct"))
            if dcp is not None:
                mv = p["market_value"]
                p["day_change"] = mv - mv / (1 + dcp / 100.0) if dcp > -100 else None
                tot += p["day_change"] or 0
                hit = True
        if hit:
            a["day_change"], a["day_change_est"] = round(tot, 2), True


def sync_provider(provider: str, *, http=requests, quote_fn: Callable | None = None) -> dict:
    """Pull one API provider now (blocking). Never raises; returns {ok, …}."""
    init_tables()
    if _demo_mode():
        return {"ok": False, "error": "Demo mode shows sample accounts; syncing is off until the app runs live.",
                "hint": ""}
    fetch = {"snaptrade": fetch_snaptrade, "alpaca": fetch_alpaca}.get(provider)
    if not fetch:
        return {"ok": False, "error": f"{PROVIDERS.get(provider, provider)} has nothing to sync. Import a new file instead.",
                "hint": ""}
    try:
        res = fetch(http=http)
    except SnapError as e:
        _set_status(provider, ok=False, error=str(e), hint=e.hint, last_attempt=_now())
        return {"ok": False, "error": str(e), "hint": e.hint}
    except Exception as e:  # noqa: BLE001 — a malformed reply shouldn't take the app down
        msg = f"Unexpected reply from {PROVIDERS[provider]} ({type(e).__name__})."
        _set_status(provider, ok=False, error=msg, hint="The raw response shape is shown below for debugging.",
                    last_attempt=_now())
        return {"ok": False, "error": msg, "hint": ""}
    _estimate_day_change(res["accounts"], quote_fn)
    store_accounts(provider, res["accounts"], replace_all=True)
    m = mirror_holdings(provider)
    n_pos = sum(len(a.get("positions") or []) for a in res["accounts"])
    errs = [a.get("error") for a in res["accounts"] if a.get("error")]
    _set_status(provider, ok=not errs, error=errs[0] if errs else None, hint=AUTH_HINT if errs else "",
                last_sync=_now(), last_attempt=_now(), accounts=len(res["accounts"]), positions=n_pos,
                notes=res.get("notes") or [])
    return {"ok": True, "accounts": len(res["accounts"]), "positions": n_pos, **m,
            "notes": res.get("notes") or [], "warning": errs[0] if errs else None}


def configured_providers() -> list[str]:
    out = []
    if snap_configured():
        out.append("snaptrade")
    if alpaca_configured():
        out.append("alpaca")
    return out


def sync_all(*, http=requests, quote_fn: Callable | None = None, providers: list[str] | None = None) -> dict:
    if not _sync_lock.acquire(blocking=False):
        return {"ok": False, "error": "A sync is already running.", "busy": True}
    _state["syncing"] = True
    try:
        out = {}
        for p in providers or configured_providers():
            out[p] = sync_provider(p, http=http, quote_fn=quote_fn)
        return {"ok": all(r.get("ok") for r in out.values()) if out else False, "results": out,
                **({} if out else {"error": "No brokerage is set up to sync. Add SnapTrade or Alpaca keys, "
                                            "or import a Fidelity CSV."})}
    finally:
        _state["syncing"] = False
        _sync_lock.release()


def start_background_sync(providers: list[str] | None = None, quote_fn: Callable | None = None) -> dict:
    """Kick a sync on a worker thread (the UI polls GET /api/brokerage)."""
    if _state["syncing"]:
        return {"started": False, "syncing": True}
    wait = SYNC_COOLDOWN_S - (time.time() - _state["last_manual"])
    if wait > 0:
        return {"started": False, "syncing": False,
                "error": f"Synced moments ago. Try again in {int(wait) + 1}s (SnapTrade limits how often accounts can be read)."}
    if not (providers or configured_providers()):
        return {"started": False, "error": "No brokerage is set up to sync. Add SnapTrade or Alpaca keys, "
                                           "or import a Fidelity CSV."}
    _state["last_manual"] = time.time()
    _state["syncing"] = True               # flip now so the first poll already sees it
    threading.Thread(target=lambda: _bg(providers, quote_fn), daemon=True, name="broker-sync").start()
    return {"started": True, "syncing": True}


def _bg(providers, quote_fn):
    try:
        sync_all(providers=providers, quote_fn=quote_fn)
    except Exception:
        pass


def _app_quote_fn() -> Callable | None:
    try:
        from stockfinder import server
        return server._qfn()
    except Exception:
        return None


def tick() -> None:
    """Scheduler hook (~5 min): auto-sync every `sync_minutes` during the
    regular session, plus one last read after the close. Never raises."""
    try:
        purge_demo_if_live()
        if _demo_mode():
            return
        cfg = CONFIG.get("brokerage") or {}
        if not cfg.get("auto_sync", True):
            return
        provs = configured_providers()
        if not provs:
            return
        from . import jobs
        sess = jobs.market_session()
        every = max(5, int(cfg.get("sync_minutes", 15) or 15)) * 60
        if sess == "open":
            gap = every
        elif sess == "post":
            gap = 3600                     # after the close: catch closing values, then go quiet
        else:
            return
        due = [p for p in provs if time.time() - _state["last_tick"].get(p, 0) >= gap]
        if not due:
            return
        for p in due:
            _state["last_tick"][p] = time.time()
        sync_all(providers=due, quote_fn=_app_quote_fn())
    except Exception:
        pass


# ------------------------------------------------------------------- import --
def import_csv(text: str, *, quote_fn: Callable | None = None, demo: bool = False) -> dict:
    """Parse + store a positions CSV and mirror it into the Portfolio."""
    init_tables()
    parsed = parse_positions_csv(text)
    provider = "fidelity_csv" if parsed["format"] == "fidelity" else "csv"
    if parsed["format"] == "generic" and quote_fn is not None:
        for a in parsed["accounts"]:
            for p in a["positions"]:
                if p["price"] is None and tradeable(p["ticker"]):
                    try:
                        q = quote_fn(p["ticker"]) or {}
                    except Exception:
                        q = {}
                    pr = num(q.get("price"))
                    if pr:
                        p["price"] = pr
                        if p["shares"] is not None:
                            p["market_value"] = pr * p["shares"]
                            if p["cost_basis_per_share"] is not None:
                                p["total_gain"] = p["market_value"] - p["cost_basis_per_share"] * p["shares"]
            vals = [p["market_value"] for p in a["positions"] if p["market_value"] is not None]
            a["value"] = round(sum(vals), 2) if vals else None
            gains = [p["total_gain"] for p in a["positions"] if p["total_gain"] is not None]
            a["total_gain"] = round(sum(gains), 2) if gains else None
            a["as_of"] = _now()
    if parsed["format"] == "generic":
        parsed["accounts"][0]["external_id"] = "csv-import"
    store_accounts(provider, parsed["accounts"], replace_all=(provider == "csv"), demo=demo)
    m = mirror_holdings(provider)
    _set_status(provider, ok=True, error=None, hint="", last_sync=_now(), last_attempt=_now(),
                accounts=len(parsed["accounts"]), as_of=parsed["as_of"], demo=demo,
                positions=sum(len(a["positions"]) for a in parsed["accounts"]))
    return {"ok": True, "format": parsed["format"], "provider": provider, "accounts": len(parsed["accounts"]),
            "positions": sum(len(a["positions"]) for a in parsed["accounts"]), "skipped": parsed["skipped"],
            "as_of": parsed["as_of"], **m}


# ------------------------------------------------------------------ summary --
def _label(provider: str, inst: str | None) -> str:
    if provider == "snaptrade":
        return inst or "SnapTrade"
    return PROVIDERS.get(provider, provider)


def summary() -> dict:
    """Everything the Accounts page, dashboard panel and badges need."""
    init_tables()
    purge_demo_if_live()
    with db.get_conn() as conn:
        accts = [dict(r) for r in conn.execute("SELECT * FROM broker_accounts ORDER BY value DESC")]
        pos = [dict(r) for r in conn.execute("SELECT * FROM broker_positions")]
        manual = {r[0] for r in conn.execute(
            "SELECT DISTINCT ticker FROM holdings WHERE source IS NULL OR source=''")}
    by_acct: dict[int, list] = {}
    for p in pos:
        by_acct.setdefault(p["account_id"], []).append(p)
    accounts, positions = [], []
    # two "Individual" accounts? tell them apart by the last digits everywhere they're shown
    _names = [a["name"] for a in accts]
    for a in accts:
        if _names.count(a["name"]) > 1 and a.get("mask"):
            a["name"] = f"{a['name']} {a['mask']}"
    tv = tc = tday = tcost = tgain = 0.0
    any_day = False
    as_ofs, syncs = [], []
    for a in accts:
        ps = by_acct.get(a["id"], [])
        label = _label(a["provider"], a["institution"])
        val = a["value"]
        if val is None:
            val = sum(p["market_value"] or 0 for p in ps)
        cash = a["cash"] if a["cash"] is not None else sum(p["market_value"] or 0 for p in ps if p["is_cash"])
        cost = sum((p["cost_basis_per_share"] or 0) * (p["shares"] or 0) for p in ps
                   if not p["is_cash"] and p["cost_basis_per_share"] is not None)
        gain = a["total_gain"]
        if gain is None:
            gs = [p["total_gain"] for p in ps if p["total_gain"] is not None]
            gain = sum(gs) if gs else None
        dc = a["day_change"]
        prev = (val - dc) if (dc is not None and val) else None
        accounts.append({
            "id": a["id"], "provider": a["provider"], "provider_label": label, "name": a["name"],
            "mask": a["mask"], "kind": a["kind"], "kind_label": KIND_LABELS.get(a["kind"], a["kind"]),
            "retirement": a["kind"] in RETIREMENT, "institution": a["institution"], "value": round(val or 0, 2),
            "cash": round(cash or 0, 2), "day_change": dc, "day_change_est": bool(a["day_change_est"]),
            "day_change_pct": round(dc / prev * 100, 2) if (dc is not None and prev) else None,
            "total_gain": gain, "cost": round(cost, 2),
            "total_gain_pct": round(gain / cost * 100, 2) if (gain is not None and cost) else None,
            "as_of": a["as_of"], "last_sync": a["last_sync"], "error": a["error"], "demo": bool(a["demo"]),
            "positions_n": sum(1 for p in ps if not p["is_cash"]),
            "top": [{"ticker": p["ticker"], "value": p["market_value"]} for p in
                    sorted([p for p in ps if p["market_value"]], key=lambda p: -(p["market_value"] or 0))[:6]],
        })
        tv += val or 0
        tc += cash or 0
        if dc is not None:
            tday += dc
            any_day = True
        tcost += cost
        tgain += gain or 0
        if a["as_of"]:
            as_ofs.append(a["as_of"])
        if a["last_sync"]:
            syncs.append(a["last_sync"])
        for p in ps:
            mv = p["market_value"]
            cps = p["cost_basis_per_share"]
            cost_p = cps * p["shares"] if (cps is not None and p["shares"] is not None and not p["is_cash"]) else None
            g = p["total_gain"]
            positions.append({
                "ticker": p["ticker"], "description": p["description"], "account_id": a["id"],
                "account": a["name"], "account_label": f"{label} · {a['name']}", "kind": a["kind"],
                "provider": a["provider"], "shares": p["shares"], "price": p["price"],
                "value": mv, "cost_basis_per_share": cps, "cost": round(cost_p, 2) if cost_p is not None else None,
                "pnl": round(g, 2) if g is not None else None,
                "pnl_pct": round(g / cost_p * 100, 2) if (g is not None and cost_p) else None,
                "day_change": p["day_change"], "is_cash": bool(p["is_cash"]),
                "linkable": tradeable(p["ticker"], p["kind"] or "") and not p["is_cash"],
                "bought_at": p["bought_at"], "as_of": p["as_of"]})
    for p in positions:
        p["weight_pct"] = round((p["value"] or 0) / tv * 100, 2) if tv else 0.0
    positions.sort(key=lambda p: -(p["value"] or 0))
    by_ticker: dict[str, dict] = {}
    for p in positions:
        k = "Cash" if p["is_cash"] else p["ticker"]
        b = by_ticker.setdefault(k, {"ticker": k, "value": 0.0, "accounts": [], "is_cash": p["is_cash"]})
        b["value"] += p["value"] or 0
        if p["account"] not in b["accounts"]:
            b["accounts"].append(p["account"])
    try:
        from .risk import BROAD_FUNDS
    except Exception:  # noqa: BLE001
        BROAD_FUNDS = set()
    for b in by_ticker.values():
        b["broad"] = b["ticker"] in BROAD_FUNDS      # index funds aren't a "concentrated bet"
    tick_rows = sorted(by_ticker.values(), key=lambda b: -b["value"])
    for b in tick_rows:
        b["value"] = round(b["value"], 2)
        b["weight_pct"] = round(b["value"] / tv * 100, 2) if tv else 0.0
    by_kind: dict[str, float] = {}
    for a in accounts:
        by_kind[a["kind"]] = by_kind.get(a["kind"], 0) + a["value"]
    held: dict[str, list[str]] = {}
    for p in positions:
        if p["linkable"]:
            lab = _label(p["provider"], next((a["institution"] for a in accounts if a["id"] == p["account_id"]), ""))
            held.setdefault(p["ticker"], [])
            if lab not in held[p["ticker"]]:
                held[p["ticker"]].append(lab)
    st = _status_all()
    k = CONFIG.get("keys") or {}
    bcfg = CONFIG.get("brokerage") or {}
    prev_total = (tv - tday) if any_day else None
    providers = {
        "snaptrade": {"label": "SnapTrade", "configured": snap_configured(),
                      "client_id_set": bool(k.get("snaptrade_client_id")),
                      "consumer_key_set": bool(k.get("snaptrade_consumer_key")), **_pub_status(st.get("snaptrade"))},
        "fidelity_csv": {"label": "Fidelity CSV", "configured": any(a["provider"] == "fidelity_csv" for a in accounts),
                         **_pub_status(st.get("fidelity_csv"))},
        "csv": {"label": "CSV import", "configured": any(a["provider"] == "csv" for a in accounts),
                **_pub_status(st.get("csv"))},
        "alpaca": {"label": "Alpaca", "configured": alpaca_configured(), "sandbox": alpaca_sandbox(),
                   "key_set": bool(k.get("alpaca_key")), "secret_set": bool(k.get("alpaca_secret")),
                   **_pub_status(st.get("alpaca"))},
    }
    for pv, info in providers.items():
        info["accounts"] = sum(1 for a in accounts if a["provider"] == pv)
    return {
        "demo": _demo_mode(), "syncing": bool(_state["syncing"]), "providers": providers,
        "settings": {"auto_sync": bool(bcfg.get("auto_sync", True)), "sync_minutes": bcfg.get("sync_minutes", 15),
                     "mirror_to_portfolio": bool(bcfg.get("mirror_to_portfolio", True))},
        "accounts": accounts, "positions": positions, "by_ticker": tick_rows,
        "by_kind": [{"kind": k2, "label": KIND_LABELS.get(k2, k2), "value": round(v, 2)}
                    for k2, v in sorted(by_kind.items(), key=lambda x: -x[1])],
        "totals": {"value": round(tv, 2), "cash": round(tc, 2), "invested": round(tv - tc, 2),
                   "day_change": round(tday, 2) if any_day else None,
                   "day_change_pct": round(tday / prev_total * 100, 2) if (any_day and prev_total) else None,
                   "cost": round(tcost, 2), "pnl": round(tgain, 2),
                   "pnl_pct": round(tgain / tcost * 100, 2) if tcost else None,
                   "accounts": len(accounts), "positions": sum(1 for p in positions if not p["is_cash"]),
                   "as_of_oldest": min(as_ofs) if as_ofs else None, "last_sync": max(syncs) if syncs else None,
                   "retirement_value": round(sum(a["value"] for a in accounts if a["retirement"]), 2)},
        "held": held,
        "duplicates": sorted(t for t in held if t in manual),
        "shapes": db.kv_get(SHAPE_KEY) or {},
        "read_only": True,
    }


def _pub_status(s: dict | None) -> dict:
    s = s or {}
    return {k: s.get(k) for k in ("ok", "error", "hint", "last_sync", "last_attempt", "positions", "notes", "as_of")}


# ----------------------------------------------------------------- settings --
def save_settings(body: dict) -> dict:
    """Store keys under `keys:` (like every other secret) and options under
    `brokerage:`. Blank / masked key fields mean "keep the stored one"."""
    from .. import config as cfgmod
    keys_patch: dict[str, Any] = {}
    for field in ("snaptrade_client_id", "snaptrade_consumer_key", "alpaca_key", "alpaca_secret"):
        v = body.get(field)
        if isinstance(v, str) and v.strip() and not v.startswith("•"):
            if len(v.strip()) > 300:
                raise BrokerError("That key looks too long. Paste just the key.")
            keys_patch[field] = v.strip()
    if "alpaca_sandbox" in body:
        keys_patch["alpaca_paper"] = bool(body["alpaca_sandbox"])
    b_patch: dict[str, Any] = {}
    if "auto_sync" in body:
        b_patch["auto_sync"] = bool(body["auto_sync"])
    if "mirror_to_portfolio" in body:
        b_patch["mirror_to_portfolio"] = bool(body["mirror_to_portfolio"])
    if "sync_minutes" in body:
        try:
            b_patch["sync_minutes"] = max(5, min(240, int(body["sync_minutes"])))
        except (TypeError, ValueError):
            raise BrokerError("Sync interval must be a whole number of minutes (5–240).")
    patch: dict[str, Any] = {}
    if keys_patch:
        patch["keys"] = keys_patch
    if b_patch:
        patch["brokerage"] = b_patch
    if patch:
        cfgmod.save_user_config(patch)
    if "mirror_to_portfolio" in b_patch:
        with db.get_conn() as conn:
            provs = [r[0] for r in conn.execute("SELECT DISTINCT provider FROM broker_accounts")]
        for p in provs:
            mirror_holdings(p)
    return {"ok": True, "saved": sorted(list(keys_patch) + list(b_patch))}


def disconnect(provider: str) -> dict:
    """Forget a provider: its keys (API providers), accounts, positions and the
    Portfolio rows it created. Manual holdings stay."""
    if provider not in PROVIDERS:
        raise BrokerError("Unknown provider.")
    from .. import config as cfgmod
    if provider == "snaptrade":
        cfgmod.save_user_config({"keys": {"snaptrade_client_id": "", "snaptrade_consumer_key": ""}})
    elif provider == "alpaca":
        cfgmod.save_user_config({"keys": {"alpaca_key": "", "alpaca_secret": ""}})
    removed = remove_provider(provider)
    if _demo_mode() and provider in ("fidelity_csv",):
        db.kv_set(DEMO_DISMISSED_KEY, True)
    shapes = db.kv_get(SHAPE_KEY) or {}
    if shapes.pop(provider, None) is not None:
        db.kv_set(SHAPE_KEY, shapes)
    return {"ok": True, "removed_holdings": removed}
