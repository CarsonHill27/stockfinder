"""Investing mode — the long-term "core" of a core/satellite setup.

A lot-based tracker for long-term accounts (taxable, Roth IRA, traditional IRA,
401(k), HSA — accounts are labels only), with:

* holdings per account and overall, cost basis and unrealized gain per lot,
  holding period (short-term <= 1 year, long-term > 1 year) and days until a lot
  turns long-term;
* sales with FIFO / highest-cost / specific-lot selection, realized gain + term,
  and an informational wash-sale check (+-30 days, across all accounts);
* a target allocation with drift vs a rebalance band, a cash-only rebalance plan
  (new money only, never sells) and a full buy/sell plan with tax notes;
* a paycheck DCA planner (next dates, drift-aware split, illustrative projection).

Everything here is educational bookkeeping. Nothing places orders, the default
target allocation is empty, and no fund is ever recommended.

Pure Python, no numpy. Quotes come from a quote function (``quote_fn(ticker)`` ->
dict with "price" or None) so the whole module is testable offline.
"""
from __future__ import annotations

import calendar
import math
import re
import threading
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Callable, Iterable

from .. import db
from ..config import CONFIG

QuoteFn = Callable[[str], Any]

ACCOUNTS: dict[str, str] = {
    "taxable": "Taxable brokerage",
    "roth_ira": "Roth IRA",
    "trad_ira": "Traditional IRA",
    "401k": "401(k)",
    "hsa": "HSA",
}
TAX_ADVANTAGED = frozenset({"roth_ira", "trad_ira", "401k", "hsa"})
FREQUENCIES: dict[str, int] = {"weekly": 52, "biweekly": 26, "semimonthly": 24, "monthly": 12}
METHODS = ("fifo", "hifo", "specific")
PROJ_YEARS = (1, 5, 10, 20, 30)
PROJ_RATES = (4.0, 7.0, 10.0)
WASH_DAYS = 30
EPS = 1e-9

DEMO_SETTINGS_KEY = "invest_demo_settings"   # demo-mode settings live in kv, never in config.yaml
ALERT_KEY = "invest_rebalance_alert"

ILLUSTRATIVE = ("Illustrative, not a forecast: steady made-up annual returns, compounded each period, "
                "with no fees, taxes or bad years. Real returns vary a lot year to year and can be negative.")
WASH_NOTE = ("Funds that are \"substantially identical\" (for example two funds tracking the same index) "
             "may count too, and the rules are nuanced. This is informational; check with a tax professional.")

_TICKER_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")
_lock = threading.Lock()
_inited_for: str | None = None

_SCHEMA = """
CREATE TABLE IF NOT EXISTS inv_lots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account TEXT NOT NULL,           -- taxable | roth_ira | trad_ira | 401k | hsa
    ticker TEXT NOT NULL,
    shares REAL NOT NULL,            -- shares bought (sales are subtracted via inv_sales)
    price REAL NOT NULL,             -- cost per share
    date TEXT NOT NULL,              -- YYYY-MM-DD
    note TEXT,
    demo INTEGER NOT NULL DEFAULT 0, -- created in demo mode: wiped the first time the app is live
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_inv_lots_ticker ON inv_lots(ticker);
CREATE TABLE IF NOT EXISTS inv_sales (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lot_id INTEGER,
    account TEXT,
    ticker TEXT,
    shares REAL,
    price REAL,
    date TEXT,
    gain REAL,
    term TEXT,                       -- short | long
    cost REAL,
    grp TEXT,                        -- one sale order can span several lots
    wash_sale INTEGER NOT NULL DEFAULT 0,
    demo INTEGER NOT NULL DEFAULT 0,
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_inv_sales_lot ON inv_sales(lot_id);
"""


class InvestError(ValueError):
    """A user-facing validation error (routes turn it into a 400)."""


# ------------------------------------------------------------------ helpers --
def _r2(x: float) -> float:
    return round(float(x) + 0.0, 2)


def _r4(x: float) -> float:
    return round(float(x) + 0.0, 4)


def _num(v: Any) -> float | None:
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _today() -> date:
    try:
        from . import jobs
        return jobs.now_et().date()
    except Exception:
        return date.today()


def _parse_date(v: Any, name: str = "date") -> date:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v or "").strip()
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        raise InvestError(f"{name} must be a date like 2026-01-31.")


def _demo_mode() -> bool:
    try:
        from stockfinder import server
        return bool(getattr(server, "DEMO_MODE", False))
    except Exception:
        return False


def clean_ticker(t: Any) -> str:
    tk = str(t or "").strip().upper().lstrip("$")
    if not _TICKER_RE.match(tk):
        raise InvestError("Enter a valid ticker symbol, like VTI.")
    return tk


def _price_of(quote_fn: QuoteFn | None, ticker: str) -> float | None:
    if quote_fn is None:
        return None
    try:
        q = quote_fn(ticker)
    except Exception:
        return None
    p = _num(q.get("price")) if isinstance(q, dict) else _num(q)
    return p if p and p > 0 else None


def _memo(quote_fn: QuoteFn | None) -> Callable[[str], float | None]:
    cache: dict[str, float | None] = {}

    def get(t: str) -> float | None:
        if t not in cache:
            cache[t] = _price_of(quote_fn, t)
        return cache[t]
    return get


def quote_fn_for_app() -> QuoteFn:
    """The app's quote function; in demo mode it also answers common broad ETFs."""
    from stockfinder import server
    qf = server._qfn()
    if getattr(server, "DEMO_MODE", False):
        from ..seed import demo_invest
        return demo_invest.wrap(qf)
    return qf


# --------------------------------------------------------- holding periods --
def anniversary(d: date) -> date:
    try:
        return d.replace(year=d.year + 1)
    except ValueError:            # Feb 29 -> Feb 28 next year
        return d.replace(year=d.year + 1, day=28)


def long_term_date(bought: date) -> date:
    """First sale date that counts as long-term: held MORE than one year
    (selling on the one-year anniversary is still short-term)."""
    return anniversary(bought) + timedelta(days=1)


def term_for(bought: date, sold: date) -> str:
    return "long" if sold >= long_term_date(bought) else "short"


# ------------------------------------------------------------------ tables --
def init_tables() -> None:
    global _inited_for
    key = str(db.DB_PATH)
    if _inited_for == key:
        return
    with db.get_conn() as conn:
        conn.executescript(_SCHEMA)
        conn.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT, updated_at TEXT)")
    _inited_for = key


def purge_demo_if_live() -> bool:
    """Lots/sales/settings created in demo mode (fake prices) must never leak
    into real tracking: wipe them the first time the app runs live."""
    init_tables()
    if _demo_mode():
        return False
    with db.get_conn() as conn:
        a = conn.execute("SELECT 1 FROM inv_lots WHERE demo=1 LIMIT 1").fetchone()
        b = conn.execute("SELECT 1 FROM inv_sales WHERE demo=1 LIMIT 1").fetchone()
    had_settings = db.kv_get(DEMO_SETTINGS_KEY) is not None
    if not (a or b or had_settings):
        return False
    with _lock, db.get_conn() as conn:
        conn.execute("DELETE FROM inv_sales WHERE demo=1 OR lot_id IN (SELECT id FROM inv_lots WHERE demo=1)")
        conn.execute("DELETE FROM inv_lots WHERE demo=1")
        conn.execute("DELETE FROM kv WHERE k=?", (DEMO_SETTINGS_KEY,))
    return True


# ---------------------------------------------------------------- settings --
def _defaults() -> dict:
    return {"targets": [], "rebalance_band_pct": 5.0, "dca_amount": 0.0,
            "dca_frequency": "biweekly", "notify_rebalance": True, "dca_start": None}


def settings() -> dict:
    """Effective investing settings. In demo mode the (sample) demo settings
    from kv override config, so demo choices never reach config.yaml."""
    purge_demo_if_live()
    src = {**_defaults(), **(CONFIG.get("investing") or {})}
    sample = False
    if _demo_mode():
        d = db.kv_get(DEMO_SETTINGS_KEY)
        if isinstance(d, dict):
            src.update(d)
            sample = bool(d.get("targets_sample"))
    targets = []
    for t in src.get("targets") or []:
        try:
            tk = clean_ticker(t.get("ticker"))
            p = _num(t.get("pct"))
        except (InvestError, AttributeError):
            continue
        if p and p > 0:
            targets.append({"ticker": tk, "pct": _r4(p)})
    freq = src.get("dca_frequency") if src.get("dca_frequency") in FREQUENCIES else "biweekly"
    start = src.get("dca_start")
    try:
        start = _parse_date(start).isoformat() if start else None
    except InvestError:
        start = None
    return {
        "targets": targets,
        "targets_sample": sample and bool(targets),
        "targets_sum": _r4(sum(t["pct"] for t in targets)),
        "rebalance_band_pct": _num(src.get("rebalance_band_pct")) or 5.0,
        "dca_amount": max(0.0, _num(src.get("dca_amount")) or 0.0),
        "dca_frequency": freq,
        "dca_start": start,
        "notify_rebalance": bool(src.get("notify_rebalance", True)),
        "demo": _demo_mode(),
    }


def clean_targets(raw: Any) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise InvestError("targets must be a list of {ticker, pct}.")
    out, seen = [], set()
    for t in raw:
        if not isinstance(t, dict):
            raise InvestError("Each target needs a ticker and a percent.")
        tk = clean_ticker(t.get("ticker"))
        p = _num(t.get("pct"))
        if p is None or p <= 0 or p > 100:
            raise InvestError(f"{tk}: target percent must be above 0 and at most 100.")
        if tk in seen:
            raise InvestError(f"{tk} is listed twice.")
        seen.add(tk)
        out.append({"ticker": tk, "pct": _r4(p)})
    total = sum(t["pct"] for t in out)
    if out and abs(total - 100) > 0.5:
        raise InvestError(f"Targets add up to {total:g}% — they need to total 100%.")
    return out


def clean_settings(patch: dict) -> dict:
    """Validate a partial settings dict. Unknown keys are ignored."""
    if not isinstance(patch, dict):
        raise InvestError("Settings must be an object.")
    out: dict[str, Any] = {}
    if "targets" in patch:
        out["targets"] = clean_targets(patch["targets"])
    if "rebalance_band_pct" in patch:
        b = _num(patch["rebalance_band_pct"])
        if b is None or not 0.5 <= b <= 50:
            raise InvestError("Rebalance band must be between 0.5 and 50 points.")
        out["rebalance_band_pct"] = _r2(b)
    if "dca_amount" in patch:
        a = _num(patch["dca_amount"]) if patch["dca_amount"] not in (None, "") else 0.0
        if a is None or not 0 <= a <= 10_000_000:
            raise InvestError("Contribution amount must be between $0 and $10,000,000.")
        out["dca_amount"] = _r2(a)
    if "dca_frequency" in patch:
        f = str(patch["dca_frequency"] or "").strip().lower()
        if f not in FREQUENCIES:
            raise InvestError("Frequency must be weekly, biweekly, semimonthly or monthly.")
        out["dca_frequency"] = f
    if "dca_start" in patch:
        v = patch["dca_start"]
        out["dca_start"] = _parse_date(v, "First contribution date").isoformat() if v else None
    if "notify_rebalance" in patch:
        v = patch["notify_rebalance"]
        if isinstance(v, str):
            v = v.strip().lower() in ("1", "true", "yes", "on")
        out["notify_rebalance"] = bool(v)
    return out


def save_settings(patch: dict) -> dict:
    clean = clean_settings(patch)
    if _demo_mode():
        cur = db.kv_get(DEMO_SETTINGS_KEY)
        cur = cur if isinstance(cur, dict) else {}
        cur.update(clean)
        if "targets" in clean:
            cur["targets_sample"] = False      # your own targets now, not the sample
        db.kv_set(DEMO_SETTINGS_KEY, cur)
    elif clean:
        from stockfinder import config as cfgmod
        cfgmod.save_user_config({"investing": clean})
    return settings()


# -------------------------------------------------------------------- lots --
def _lot_rows(include_closed: bool = False) -> list[dict]:
    init_tables()
    with db.get_conn() as conn:
        rows = conn.execute(
            """SELECT l.*, COALESCE((SELECT SUM(s.shares) FROM inv_sales s WHERE s.lot_id=l.id), 0) AS sold
               FROM inv_lots l ORDER BY l.date, l.id""").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["remaining"] = round(d["shares"] - d["sold"], 8)
        if d["remaining"] > EPS or include_closed:
            out.append(d)
    return out


def _lot_view(l: dict, price: float | None, today: date) -> dict:
    bought = _parse_date(l["date"])
    sh = l["remaining"]
    cost = sh * l["price"]
    value = sh * price if price else None
    gain = value - cost if value is not None else None
    ltd = long_term_date(bought)
    term = "long" if today >= ltd else "short"
    return {
        "id": l["id"], "account": l["account"], "account_label": ACCOUNTS.get(l["account"], l["account"]),
        "ticker": l["ticker"], "shares": _r4(sh), "orig_shares": _r4(l["shares"]),
        "price": _r4(l["price"]), "date": bought.isoformat(), "note": l.get("note") or "",
        "cost_basis": _r2(cost), "current_price": price, "value": _r2(value) if value is not None else None,
        "gain": _r2(gain) if gain is not None else None,
        "gain_pct": _r2(gain / cost * 100) if gain is not None and cost else None,
        "term": term, "days_held": (today - bought).days,
        "long_term_date": ltd.isoformat(), "days_to_long": max(0, (ltd - today).days),
        "tax_advantaged": l["account"] in TAX_ADVANTAGED, "demo": bool(l.get("demo")),
    }


def add_lot(account: Any, ticker: Any, shares: Any, price: Any = None, date_: Any = None,
            note: Any = "", quote_fn: QuoteFn | None = None, today: date | None = None) -> dict:
    """Record a buy. Price blank = today's quote. Returns the lot + any wash-sale note."""
    purge_demo_if_live()
    today = today or _today()
    acct = str(account or "").strip().lower()
    if acct not in ACCOUNTS:
        raise InvestError("Pick an account: " + ", ".join(ACCOUNTS.values()) + ".")
    tk = clean_ticker(ticker)
    sh = _num(shares)
    if sh is None or sh <= 0 or sh > 1e9:
        raise InvestError("Shares must be a number above 0.")
    px = _num(price)
    if price not in (None, "") and (px is None or px <= 0):
        raise InvestError("Price per share must be above $0.")
    if px is None:
        px = _price_of(quote_fn, tk)
        if px is None:
            raise InvestError(f"No price available for {tk} — enter what you paid per share.")
    d = _parse_date(date_) if date_ else today
    if d > today:
        raise InvestError("The buy date can't be in the future.")
    if d.year < 1970:
        raise InvestError("That date looks wrong.")
    init_tables()
    with _lock, db.get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO inv_lots (account, ticker, shares, price, date, note, demo, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (acct, tk, float(sh), float(px), d.isoformat(), str(note or "")[:200],
             1 if _demo_mode() else 0, db.now_iso()))
        lot_id = cur.lastrowid
    lot = next(x for x in _lot_rows(True) if x["id"] == lot_id)
    out = {"lot": _lot_view(lot, _price_of(quote_fn, tk), today)}
    w = _wash_after_buy(tk, d, lot_id)
    if w:
        out["wash_sale"] = w
    return out


def delete_lot(lot_id: Any) -> bool:
    """Remove a lot entered by mistake (and any sales recorded against it)."""
    purge_demo_if_live()
    try:
        i = int(lot_id)
    except (TypeError, ValueError):
        raise InvestError("Unknown lot.")
    with _lock, db.get_conn() as conn:
        n = conn.execute("DELETE FROM inv_lots WHERE id=?", (i,)).rowcount
        conn.execute("DELETE FROM inv_sales WHERE lot_id=?", (i,))
    if not n:
        raise InvestError("That lot doesn't exist (already removed?).")
    return True


# -------------------------------------------------------------- wash sales --
def wash_sale_check(ticker: str, sale_date: date, account: str,
                    exclude_lot_ids: Iterable[int] = (), sold_at_loss: bool = True) -> dict | None:
    """Informational wash-sale flag for a loss sale in a taxable account: any
    purchase of the same ticker (in ANY account, IRAs included) within 30 days
    before or after the sale date. Returns None when nothing matches."""
    if not sold_at_loss or account in TAX_ADVANTAGED:
        return None
    init_tables()
    lo, hi = sale_date - timedelta(days=WASH_DAYS), sale_date + timedelta(days=WASH_DAYS)
    ex = set(int(x) for x in exclude_lot_ids)
    with db.get_conn() as conn:
        rows = conn.execute("SELECT id, account, date, shares, price FROM inv_lots WHERE ticker=? AND date>=? AND date<=? ORDER BY date",
                            (ticker, lo.isoformat(), hi.isoformat())).fetchall()
    matches = []
    for r in rows:
        if r["id"] in ex:
            continue
        bd = _parse_date(r["date"])
        matches.append({"lot_id": r["id"], "account": r["account"], "account_label": ACCOUNTS.get(r["account"], r["account"]),
                        "date": bd.isoformat(), "shares": _r4(r["shares"]), "days": (bd - sale_date).days})
    if not matches:
        return None
    m = matches[0]
    when = (f"{abs(m['days'])} day{'s' if abs(m['days']) != 1 else ''} "
            f"{'before' if m['days'] < 0 else 'after'} the sale") if m["days"] else "the same day"
    ira = any(x["account"] in TAX_ADVANTAGED for x in matches)
    msg = (f"Possible wash sale: this sells {ticker} at a loss, and {ticker} was bought on {m['date']} "
           f"({when}) in your {m['account_label']}. If the rule applies, the loss can't be claimed now; it is "
           f"usually added to the cost basis of the replacement shares"
           + (" — and when the replacement is bought in an IRA, the loss can be lost for good" if ira else "")
           + ". " + WASH_NOTE)
    return {"flag": True, "matches": matches, "message": msg, "window_days": WASH_DAYS}


def _wash_after_buy(ticker: str, buy_date: date, lot_id: int) -> dict | None:
    """A new buy within 30 days of an earlier loss sale in a taxable account."""
    lo, hi = buy_date - timedelta(days=WASH_DAYS), buy_date + timedelta(days=WASH_DAYS)
    with db.get_conn() as conn:
        rows = conn.execute(
            """SELECT date, SUM(gain) AS g, SUM(shares) AS sh FROM inv_sales WHERE ticker=? AND account='taxable'
               AND date>=? AND date<=? AND gain<0 AND lot_id<>? GROUP BY grp, date ORDER BY date DESC""",
            (ticker, lo.isoformat(), hi.isoformat(), lot_id)).fetchall()
    if not rows:
        return None
    r = rows[0]
    return {"flag": True, "message": (
        f"Heads-up: you sold {ticker} at a loss ({_fmt_money(r['g'])}) on {r['date']}, within 30 days of this buy. "
        f"That can turn the earlier loss into a wash sale. " + WASH_NOTE),
        "sale_date": r["date"], "loss": _r2(r["g"])}


def _fmt_money(x: float) -> str:
    return ("-" if x < 0 else "") + "$" + f"{abs(x):,.2f}"


# ------------------------------------------------------------------- sales --
def plan_sale(account: Any = None, ticker: Any = None, shares: Any = None, price: Any = None,
              date_: Any = None, method: Any = "fifo", lots: Any = None,
              quote_fn: QuoteFn | None = None, today: date | None = None) -> dict:
    """Work out which lots a sale uses, its realized gain and term — no writes."""
    purge_demo_if_live()
    today = today or _today()
    tk = clean_ticker(ticker)
    method = str(method or "fifo").strip().lower()
    if method not in METHODS:
        raise InvestError("Lot method must be fifo, hifo or specific.")
    acct = str(account or "").strip().lower() or None
    if acct is not None and acct not in ACCOUNTS:
        raise InvestError("Unknown account.")
    open_lots = [l for l in _lot_rows() if l["ticker"] == tk and (acct is None or l["account"] == acct)]
    if not open_lots:
        raise InvestError(f"No open {tk} lots" + (f" in your {ACCOUNTS[acct]}." if acct else "."))

    sale_d = _parse_date(date_) if date_ else today
    if sale_d > today:
        raise InvestError("The sale date can't be in the future.")
    px = _num(price)
    if price not in (None, "") and (px is None or px <= 0):
        raise InvestError("Sale price must be above $0.")
    if px is None:
        px = _price_of(quote_fn, tk)
        if px is None:
            raise InvestError(f"No price available for {tk} — enter the sale price per share.")

    picks: list[tuple[dict, float]] = []
    if method == "specific":
        if not isinstance(lots, list) or not lots:
            raise InvestError("Pick at least one lot to sell.")
        by_id = {l["id"]: l for l in open_lots}
        for item in lots:
            lid = item.get("id") if isinstance(item, dict) else item
            try:
                lot = by_id[int(lid)]
            except (KeyError, TypeError, ValueError):
                raise InvestError("One of the chosen lots isn't an open lot of this holding.")
            n = _num(item.get("shares")) if isinstance(item, dict) and item.get("shares") not in (None, "") else lot["remaining"]
            if n is None or n <= 0:
                raise InvestError("Shares for each chosen lot must be above 0.")
            if n > lot["remaining"] + 1e-6:
                raise InvestError(f"Lot #{lot['id']} only has {lot['remaining']:g} shares left.")
            picks.append((lot, min(n, lot["remaining"])))
        if len({l["account"] for l, _ in picks}) > 1:
            raise InvestError("Sell lots from one account at a time.")
    else:
        accts = {l["account"] for l in open_lots}
        if len(accts) > 1:
            raise InvestError(f"You hold {tk} in more than one account — choose which account is selling.")
        n = _num(shares)
        total = sum(l["remaining"] for l in open_lots)
        if n is None or n <= 0:
            raise InvestError("Shares to sell must be above 0.")
        if n > total + 1e-6:
            raise InvestError(f"You only hold {total:g} shares of {tk} there.")
        n = min(n, total)
        order = sorted(open_lots, key=(lambda l: (l["date"], l["id"])) if method == "fifo"
                       else (lambda l: (-l["price"], l["date"], l["id"])))
        left = n
        for l in order:
            if left <= EPS:
                break
            take = min(left, l["remaining"])
            picks.append((l, take))
            left -= take

    pieces = []
    for l, n in picks:
        bought = _parse_date(l["date"])
        if sale_d < bought:
            raise InvestError(f"Lot #{l['id']} was bought on {bought.isoformat()}, after that sale date.")
        cost = n * l["price"]
        proceeds = n * px
        pieces.append({"lot_id": l["id"], "account": l["account"], "shares": _r4(n), "buy_price": _r4(l["price"]),
                       "buy_date": bought.isoformat(), "cost": _r2(cost), "proceeds": _r2(proceeds),
                       "gain": _r2(proceeds - cost), "term": term_for(bought, sale_d),
                       "days_held": (sale_d - bought).days, "_raw_n": n})
    sale_acct = pieces[0]["account"]
    gain = sum(p["gain"] for p in pieces)
    st = sum(p["gain"] for p in pieces if p["term"] == "short")
    lt = sum(p["gain"] for p in pieces if p["term"] == "long")
    terms = {p["term"] for p in pieces}
    loss = any(p["gain"] < 0 for p in pieces)
    wash = wash_sale_check(tk, sale_d, sale_acct, [p["lot_id"] for p in pieces], sold_at_loss=loss)
    notes = []
    if sale_acct in TAX_ADVANTAGED:
        notes.append(f"Sales inside a {ACCOUNTS[sale_acct]} don't create a taxable gain or a deductible loss, "
                     f"so the holding period doesn't matter there.")
    else:
        if st > 0:
            notes.append(f"{_fmt_money(st)} of this is a short-term gain (held 1 year or less) — usually taxed like ordinary income.")
        if lt > 0:
            notes.append(f"{_fmt_money(lt)} is a long-term gain — usually taxed at lower long-term rates.")
        if gain < 0:
            notes.append(f"This realizes a {_fmt_money(gain)} loss, which can offset gains (limits apply).")
        soon = [p for p in pieces if p["term"] == "short" and p["gain"] > 0]
        if soon:
            first = min(long_term_date(_parse_date(p["buy_date"])) for p in soon)
            notes.append(f"Waiting until {first.isoformat()} ({(first - sale_d).days} days) would make the "
                         f"earliest of those lots long-term.")
    for p in pieces:
        p.pop("_raw_n", None)
    return {
        "ticker": tk, "account": sale_acct, "account_label": ACCOUNTS[sale_acct], "method": method,
        "date": sale_d.isoformat(), "price": _r4(px), "shares": _r4(sum(p["shares"] for p in pieces)),
        "proceeds": _r2(sum(p["proceeds"] for p in pieces)), "cost": _r2(sum(p["cost"] for p in pieces)),
        "gain": _r2(gain), "short_term_gain": _r2(st), "long_term_gain": _r2(lt),
        "term": terms.pop() if len(terms) == 1 else "mixed", "lots": pieces,
        "tax_advantaged": sale_acct in TAX_ADVANTAGED, "wash_sale": wash, "notes": notes,
        "_picks": picks,
    }


def sell(**kw) -> dict:
    """Record a sale (see plan_sale for arguments)."""
    plan = plan_sale(**kw)
    picks = plan.pop("_picks")
    grp = uuid.uuid4().hex[:12]
    demo = 1 if _demo_mode() else 0
    ws = 1 if plan["wash_sale"] else 0
    now = db.now_iso()
    with _lock, db.get_conn() as conn:
        for (l, n), p in zip(picks, plan["lots"]):
            conn.execute(
                """INSERT INTO inv_sales (lot_id, account, ticker, shares, price, date, gain, term, cost, grp, wash_sale, demo, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (l["id"], l["account"], plan["ticker"], float(n), plan["price"], plan["date"],
                 p["gain"], p["term"], p["cost"], grp, ws, demo, now))
    plan["recorded"] = True
    return plan


def preview_sale(**kw) -> dict:
    plan = plan_sale(**kw)
    plan.pop("_picks", None)
    return plan


def _sales(limit: int = 200) -> list[dict]:
    init_tables()
    with db.get_conn() as conn:
        rows = conn.execute("SELECT * FROM inv_sales ORDER BY date DESC, id DESC LIMIT ?", (limit,)).fetchall()
    groups: dict[str, dict] = {}
    order = []
    for r in rows:
        r = dict(r)
        g = r.get("grp") or f"id{r['id']}"
        if g not in groups:
            groups[g] = {"id": r["id"], "date": r["date"], "ticker": r["ticker"], "account": r["account"],
                         "account_label": ACCOUNTS.get(r["account"], r["account"]), "price": r["price"],
                         "shares": 0.0, "gain": 0.0, "cost": 0.0, "terms": set(), "lot_ids": []}
            order.append(g)
        x = groups[g]
        x["shares"] += r["shares"] or 0
        x["gain"] += r["gain"] or 0
        x["cost"] += r["cost"] or 0
        x["terms"].add(r["term"])
        x["lot_ids"].append(r["lot_id"])
    out = []
    for g in order:
        x = groups[g]
        terms = x.pop("terms")
        x["term"] = terms.pop() if len(terms) == 1 else "mixed"
        x["shares"], x["gain"], x["cost"] = _r4(x["shares"]), _r2(x["gain"]), _r2(x["cost"])
        # re-checked every time: a buy made AFTER the sale can create a wash sale too
        w = wash_sale_check(x["ticker"], _parse_date(x["date"]), x["account"], x["lot_ids"], sold_at_loss=x["gain"] < 0)
        x["wash_sale"] = bool(w)
        x["wash_message"] = w["message"] if w else None
        x.pop("lot_ids")
        out.append(x)
    return out


# --------------------------------------------------------------- allocation --
def allocation(values: dict[str, float], targets: list[dict], band: float) -> dict:
    """Current weights vs targets. Drift is in percentage points (current − target).
    Holdings with no target count as target 0 when targets are set."""
    total = sum(v for v in values.values() if v and v > 0)
    tmap = {t["ticker"]: t["pct"] for t in targets}
    rows = []
    order = [t["ticker"] for t in targets] + sorted((k for k in values if k not in tmap), key=lambda k: -(values[k] or 0))
    for tk in order:
        v = max(0.0, values.get(tk) or 0.0)
        cur = v / total * 100 if total else 0.0
        tgt = tmap.get(tk)
        drift = cur - (tgt or 0.0) if targets else None
        out = bool(targets) and total > 0 and drift is not None and abs(drift) > band + 1e-9
        status = ("no_target" if tgt is None else "over" if out and drift > 0 else "under" if out else "ok") if targets else "untracked"
        rows.append({"ticker": tk, "value": _r2(v), "current_pct": _r2(cur), "target_pct": tgt,
                     "drift": _r2(drift) if drift is not None else None, "out_of_band": out, "status": status})
    drifts = [abs(r["drift"]) for r in rows if r["drift"] is not None]
    return {"total": _r2(total), "band": band, "rows": rows, "has_targets": bool(targets),
            "needs_rebalance": any(r["out_of_band"] for r in rows),
            "max_drift": _r2(max(drifts)) if drifts else None}


def cash_only_plan(values: dict[str, float], targets: list[dict], cash: float,
                   prices: dict[str, float | None] | None = None, band: float = 5.0) -> dict:
    """Where new money should go to shrink drift WITHOUT selling anything.

    Water-filling: every targeted holding is topped up to the same fraction L of
    its target weight (most underweight first), until the cash runs out. It
    never buys an overweight holding before the underweight ones catch up, and
    it never sells (so it never triggers a tax bill)."""
    prices = prices or {}
    cash = max(0.0, float(cash or 0))
    w = {t["ticker"]: t["pct"] / 100 for t in targets if t["pct"] > 0}
    vals = {k: max(0.0, v or 0.0) for k, v in values.items()}
    for k in w:
        vals.setdefault(k, 0.0)
    before = allocation(vals, targets, band)
    buys: dict[str, float] = {}
    if w and cash > 0:
        def need(L: float) -> float:
            return sum(max(0.0, w[k] * L - vals[k]) for k in w)
        lo, hi = 0.0, max((vals[k] + cash) / w[k] for k in w)
        for _ in range(200):
            mid = (lo + hi) / 2
            if need(mid) < cash:
                lo = mid
            else:
                hi = mid
        L = hi
        raw = {k: max(0.0, w[k] * L - vals[k]) for k in w}
        s = sum(raw.values()) or 1.0
        buys = {k: math.floor(v / s * cash * 100) / 100 for k, v in raw.items() if v > 0}
        rest = round(cash - sum(buys.values()), 2)
        if buys and rest:
            k = max(buys, key=lambda x: buys[x])
            buys[k] = round(buys[k] + rest, 2)
        buys = {k: v for k, v in buys.items() if v >= 0.01}
    after_vals = {k: vals.get(k, 0.0) + buys.get(k, 0.0) for k in set(vals) | set(buys)}
    after = allocation(after_vals, targets, band)
    # new money that would bring every targeted holding back to its target with no selling
    to_full = None
    if w and sum(vals.values()) > 0:
        Ls = max(vals[k] / w[k] for k in w)
        to_full = _r2(sum(max(0.0, w[k] * Ls - vals[k]) for k in w))
    untargeted = [r["ticker"] for r in before["rows"] if r["status"] == "no_target" and r["value"] > 0]
    rows = []
    for t in targets:
        k = t["ticker"]
        if k in buys:
            p = prices.get(k)
            rows.append({"ticker": k, "amount": _r2(buys[k]), "pct_of_cash": _r2(buys[k] / cash * 100) if cash else 0.0,
                         "price": p, "shares_est": _r4(buys[k] / p) if p else None})
    return {"cash": _r2(cash), "buys": rows, "sells": [], "before": before, "after": after,
            "max_drift_before": before["max_drift"], "max_drift_after": after["max_drift"],
            "cash_to_full": to_full, "untargeted": untargeted,
            "note": "New money only — nothing is sold, so this never triggers a tax bill."}


def _sell_order_key(l: dict) -> tuple:
    """Tax-aware order for rebalance sells: tax-advantaged accounts first (no tax),
    then taxable losses, then long-term gains, then short-term gains; smallest
    gain per share first within each group."""
    adv = 0 if l["tax_advantaged"] else 1
    g = l["gain"] if l["gain"] is not None else 0.0
    gps = g / l["shares"] if l["shares"] else 0.0
    cat = 0 if g < 0 else (1 if l["term"] == "long" else 2)
    return (adv, cat if adv else 0, gps)


def full_plan(values: dict[str, float], targets: list[dict], cash: float, lot_views: list[dict],
              prices: dict[str, float | None], band: float = 5.0, today: date | None = None) -> dict:
    """Buys AND sells that put every holding exactly on target (plus any new cash)."""
    today = today or _today()
    cash = max(0.0, float(cash or 0))
    tmap = {t["ticker"]: t["pct"] / 100 for t in targets}
    vals = {k: max(0.0, v or 0.0) for k, v in values.items()}
    total = sum(vals.values()) + cash
    trades, sell_lots = [], []
    if not targets or total <= 0:
        return {"cash": _r2(cash), "trades": [], "sell_lots": [], "notes": [], "taxable_gain": {"short": 0.0, "long": 0.0, "loss": 0.0},
                "after": allocation(vals, targets, band)}
    st_gain = lt_gain = loss = 0.0
    adv_sells = False
    short_soon: list[str] = []
    for tk in [t["ticker"] for t in targets] + sorted(k for k in vals if k not in tmap):
        diff = tmap.get(tk, 0.0) * total - vals.get(tk, 0.0)
        if abs(diff) < 1.0:
            continue
        p = prices.get(tk)
        if diff > 0:
            trades.append({"ticker": tk, "action": "buy", "amount": _r2(diff), "shares_est": _r4(diff / p) if p else None, "price": p})
            continue
        amt = -diff
        if not p:
            trades.append({"ticker": tk, "action": "sell", "amount": _r2(amt), "shares_est": None, "price": None,
                           "note": "no current price — can't pick lots"})
            continue
        need = amt / p
        trades.append({"ticker": tk, "action": "sell", "amount": _r2(amt), "shares_est": _r4(need), "price": p})
        for l in sorted([x for x in lot_views if x["ticker"] == tk and x["shares"] > 0], key=_sell_order_key):
            if need <= 1e-6:
                break
            n = min(need, l["shares"])
            need -= n
            g = (p - l["price"]) * n
            piece = {"lot_id": l["id"], "ticker": tk, "account": l["account"], "account_label": l["account_label"],
                     "shares": _r4(n), "est_gain": _r2(g), "term": l["term"], "date": l["date"],
                     "tax_advantaged": l["tax_advantaged"], "days_to_long": l["days_to_long"]}
            if l["tax_advantaged"]:
                adv_sells = True
                piece["note"] = "inside a tax-advantaged account — no tax on the sale"
            elif g < 0:
                loss += g
                piece["note"] = "realizes a loss — mind the 30-day wash-sale window"
            elif l["term"] == "short":
                st_gain += g
                piece["note"] = f"SHORT-TERM gain — turns long-term on {l['long_term_date']} ({l['days_to_long']} days)"
                piece["short_term_flag"] = True
                short_soon.append(l["long_term_date"])
            else:
                lt_gain += g
                piece["note"] = "long-term gain"
            sell_lots.append(piece)
    notes = []
    if adv_sells:
        notes.append("Selling inside a 401(k), IRA or HSA doesn't trigger tax — rebalancing there first is the tax-friendly route.")
    if st_gain > 0:
        notes.append(f"About {_fmt_money(st_gain)} of short-term gains in your taxable account (usually taxed like ordinary income). "
                     f"The first of those lots turns long-term on {min(short_soon)}.")
    if lt_gain > 0:
        notes.append(f"About {_fmt_money(lt_gain)} of long-term gains in your taxable account.")
    if loss < 0:
        notes.append(f"About {_fmt_money(loss)} of realized losses. Buying the same (or a substantially identical) fund within 30 days "
                     f"before or after can make it a wash sale.")
    if any(t["action"] == "buy" for t in trades) and any(t["action"] == "sell" for t in trades):
        notes.append("Buys and sells usually need to happen in the same account — cash from a taxable sale can't move into an IRA "
                     "without counting as a new contribution.")
    after_vals = {t["ticker"]: tmap.get(t["ticker"], 0.0) * total for t in targets}
    return {"cash": _r2(cash), "trades": trades, "sell_lots": sell_lots, "notes": notes,
            "taxable_gain": {"short": _r2(st_gain), "long": _r2(lt_gain), "loss": _r2(loss)},
            "after": allocation(after_vals, targets, band)}


# --------------------------------------------------------------------- DCA --
def _next_friday(d: date) -> date:
    return d + timedelta(days=(4 - d.weekday()) % 7)


def _month_end(y: int, m: int) -> int:
    return calendar.monthrange(y, m)[1]


def contribution_dates(frequency: str, n: int = 6, start: date | str | None = None,
                       today: date | None = None) -> list[date]:
    """Next `n` contribution dates on/after today (and on/after `start` if given).
    weekly/biweekly: every 7/14 days from `start` (default: the next Friday);
    semimonthly: the 15th and the last day of each month;
    monthly: the `start` day of each month (default the 1st; clamped to short months)."""
    today = today or _today()
    if frequency not in FREQUENCIES:
        raise InvestError("Frequency must be weekly, biweekly, semimonthly or monthly.")
    st = _parse_date(start) if start else None
    floor = max(today, st) if st else today
    out: list[date] = []
    if frequency in ("weekly", "biweekly"):
        step = 7 if frequency == "weekly" else 14
        d = st or _next_friday(today)
        if d < floor:
            k = -(-(floor - d).days // step)
            d = d + timedelta(days=k * step)
        while len(out) < n:
            out.append(d)
            d += timedelta(days=step)
        return out
    y, m = floor.year, floor.month
    day = st.day if st else 1
    while len(out) < n:
        cands = ([date(y, m, 15), date(y, m, _month_end(y, m))] if frequency == "semimonthly"
                 else [date(y, m, min(day, _month_end(y, m)))])
        out.extend(c for c in cands if c >= floor)
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out[:n]


def projection(amount: float, frequency: str, start_value: float = 0.0,
               years: Iterable[int] = PROJ_YEARS, rates: Iterable[float] = PROJ_RATES) -> dict:
    """Future value of steady contributions (end of each period) at a few constant
    annual returns. Each annual rate is converted to an equivalent per-period
    rate: (1 + r)^(1/periods) − 1. Illustrative only."""
    ppy = FREQUENCIES[frequency]
    amount = max(0.0, float(amount or 0))
    start_value = max(0.0, float(start_value or 0))
    rates = list(rates)

    def fv(y: float, r: float) -> tuple[float, float]:
        n = ppy * y
        rp = (1 + r / 100) ** (1 / ppy) - 1
        contrib = amount * n if rp == 0 else amount * ((1 + rp) ** n - 1) / rp
        return contrib, start_value * (1 + r / 100) ** y

    rows = []
    for y in years:
        vals, withc = {}, {}
        for r in rates:
            c, s = fv(y, r)
            vals[f"{r:g}"] = _r2(c)
            withc[f"{r:g}"] = _r2(c + s)
        rows.append({"years": y, "contributed": _r2(amount * ppy * y), "values": vals, "with_current": withc})
    maxy = max(years) if years else 30
    series = {"years": list(range(0, maxy + 1)),
              "contributed": [_r2(amount * ppy * y) for y in range(0, maxy + 1)],
              "rates": {f"{r:g}": [_r2(fv(y, r)[0]) for y in range(0, maxy + 1)] for r in rates}}
    return {"amount": _r2(amount), "frequency": frequency, "periods_per_year": ppy,
            "per_year": _r2(amount * ppy), "rates": [f"{r:g}" for r in rates], "rows": rows,
            "series": series, "start_value": _r2(start_value), "note": ILLUSTRATIVE}


# ----------------------------------------------------------------- summary --
def _book(quote_fn: QuoteFn | None, today: date) -> dict:
    price = _memo(quote_fn)
    lots = [_lot_view(l, price(l["ticker"]), today) for l in _lot_rows()]
    values: dict[str, float] = {}
    prices: dict[str, float | None] = {}
    missing = set()
    for l in lots:
        prices[l["ticker"]] = l["current_price"]
        v = l["value"]
        if v is None:
            missing.add(l["ticker"])
            v = l["cost_basis"]          # no quote: fall back to cost so weights stay sane
        values[l["ticker"]] = values.get(l["ticker"], 0.0) + v
    return {"lots": lots, "values": values, "prices": prices, "missing": sorted(missing)}


def summary(quote_fn: QuoteFn | None, today: date | None = None) -> dict:
    today = today or _today()
    s = settings()
    b = _book(quote_fn, today)
    lots = b["lots"]
    # per account & per ticker
    accts: dict[str, dict] = {}
    hold: dict[str, dict] = {}
    for l in lots:
        v = l["value"] if l["value"] is not None else l["cost_basis"]
        a = accts.setdefault(l["account"], {"account": l["account"], "label": l["account_label"],
                                            "tax_advantaged": l["tax_advantaged"], "value": 0.0, "cost": 0.0,
                                            "tickers": set(), "lots": 0, "holdings": {}})
        a["value"] += v
        a["cost"] += l["cost_basis"]
        a["tickers"].add(l["ticker"])
        a["lots"] += 1
        ah = a["holdings"].setdefault(l["ticker"], {"ticker": l["ticker"], "shares": 0.0, "value": 0.0, "cost": 0.0})
        ah["shares"] += l["shares"]
        ah["value"] += v
        ah["cost"] += l["cost_basis"]
        h = hold.setdefault(l["ticker"], {"ticker": l["ticker"], "shares": 0.0, "value": 0.0, "cost": 0.0,
                                          "price": l["current_price"], "accounts": set(), "lt_value": 0.0})
        h["shares"] += l["shares"]
        h["value"] += v
        h["cost"] += l["cost_basis"]
        h["accounts"].add(l["account"])
        if l["term"] == "long":
            h["lt_value"] += v
    total_v = sum(a["value"] for a in accts.values())
    total_c = sum(a["cost"] for a in accts.values())
    acct_rows = []
    for k in ACCOUNTS:
        if k not in accts:
            continue
        a = accts[k]
        g = a["value"] - a["cost"]
        acct_rows.append({"account": k, "label": a["label"], "tax_advantaged": a["tax_advantaged"],
                          "value": _r2(a["value"]), "cost": _r2(a["cost"]), "gain": _r2(g),
                          "gain_pct": _r2(g / a["cost"] * 100) if a["cost"] else None,
                          "weight": _r2(a["value"] / total_v * 100) if total_v else 0.0,
                          "tickers": sorted(a["tickers"]), "lots": a["lots"],
                          "holdings": [{**x, "shares": _r4(x["shares"]), "value": _r2(x["value"]), "cost": _r2(x["cost"]),
                                        "gain": _r2(x["value"] - x["cost"])}
                                       for x in sorted(a["holdings"].values(), key=lambda x: -x["value"])]})
    hold_rows = []
    for h in sorted(hold.values(), key=lambda x: -x["value"]):
        g = h["value"] - h["cost"]
        hold_rows.append({"ticker": h["ticker"], "shares": _r4(h["shares"]), "price": h["price"],
                          "value": _r2(h["value"]), "cost": _r2(h["cost"]), "gain": _r2(g),
                          "gain_pct": _r2(g / h["cost"] * 100) if h["cost"] else None,
                          "weight": _r2(h["value"] / total_v * 100) if total_v else 0.0,
                          "accounts": [a for a in ACCOUNTS if a in h["accounts"]]})
    lt_v = sum(l["value"] for l in lots if l["term"] == "long" and l["value"] is not None)
    priced_v = sum(l["value"] for l in lots if l["value"] is not None)
    st_unreal = sum(l["gain"] for l in lots if l["term"] == "short" and l["gain"] is not None and not l["tax_advantaged"])
    lt_unreal = sum(l["gain"] for l in lots if l["term"] == "long" and l["gain"] is not None and not l["tax_advantaged"])
    upcoming = sorted([l for l in lots if l["term"] == "short" and not l["tax_advantaged"]], key=lambda l: l["days_to_long"])
    sales = _sales()
    yr = str(today.year)
    alloc = allocation(b["values"], s["targets"], s["rebalance_band_pct"])
    cash = s["dca_amount"]
    cplan = cash_only_plan(b["values"], s["targets"], cash, b["prices"], s["rebalance_band_pct"]) if s["targets"] else None
    next_dates = contribution_dates(s["dca_frequency"], 1, s["dca_start"], today)
    return {
        "demo": _demo_mode(), "today": today.isoformat(), "settings": s,
        "accounts_meta": [{"id": k, "label": v, "tax_advantaged": k in TAX_ADVANTAGED} for k, v in ACCOUNTS.items()],
        "totals": {"value": _r2(total_v), "cost": _r2(total_c), "gain": _r2(total_v - total_c),
                   "gain_pct": _r2((total_v - total_c) / total_c * 100) if total_c else None,
                   "pct_long_term": _r2(lt_v / priced_v * 100) if priced_v else None,
                   "lots": len(lots), "positions": len(hold_rows),
                   "taxable_short_term_unrealized": _r2(st_unreal), "taxable_long_term_unrealized": _r2(lt_unreal),
                   "realized_this_year": _r2(sum(x["gain"] for x in sales if x["date"].startswith(yr))),
                   "missing_prices": b["missing"]},
        "accounts": acct_rows, "holdings": hold_rows, "lots": lots, "sales": sales[:50],
        "upcoming_long_term": [{"id": l["id"], "ticker": l["ticker"], "date": l["long_term_date"], "days": l["days_to_long"],
                                "gain": l["gain"]} for l in upcoming[:5]],
        "allocation": alloc, "cash_plan": cplan,
        "next_contribution": {"date": next_dates[0].isoformat(), "amount": cash, "frequency": s["dca_frequency"]} if next_dates else None,
    }


def rebalance_plan(quote_fn: QuoteFn | None, cash: Any = None, today: date | None = None) -> dict:
    today = today or _today()
    s = settings()
    c = _num(cash)
    if cash not in (None, "") and (c is None or c < 0 or c > 1e9):
        raise InvestError("Cash must be $0 or more.")
    if c is None:
        c = s["dca_amount"]
    b = _book(quote_fn, today)
    band = s["rebalance_band_pct"]
    return {"cash": _r2(c), "settings": s, "allocation": allocation(b["values"], s["targets"], band),
            "cash_only": cash_only_plan(b["values"], s["targets"], c, b["prices"], band),
            "full": full_plan(b["values"], s["targets"], c, b["lots"], b["prices"], band, today),
            "missing_prices": b["missing"]}


def dca_plan(quote_fn: QuoteFn | None, amount: Any = None, frequency: Any = None, start: Any = None,
             today: date | None = None, n: int = 6) -> dict:
    """Next contribution dates, a drift-aware split of each, and the projection."""
    today = today or _today()
    s = settings()
    a = _num(amount) if amount not in (None, "") else s["dca_amount"]
    if a is None or a < 0 or a > 1e7:
        raise InvestError("Contribution amount must be between $0 and $10,000,000.")
    f = str(frequency or s["dca_frequency"]).strip().lower()
    if f not in FREQUENCIES:
        raise InvestError("Frequency must be weekly, biweekly, semimonthly or monthly.")
    st = start if start not in (None, "") else s["dca_start"]
    dates = contribution_dates(f, n, st, today)
    b = _book(quote_fn, today)
    vals = dict(b["values"])
    band = s["rebalance_band_pct"]
    plan_rows = []
    for d in dates:
        p = cash_only_plan(vals, s["targets"], a, b["prices"], band) if s["targets"] and a > 0 else None
        split = [{"ticker": x["ticker"], "amount": x["amount"]} for x in (p["buys"] if p else [])]
        for x in split:
            vals[x["ticker"]] = vals.get(x["ticker"], 0.0) + x["amount"]
        plan_rows.append({"date": d.isoformat(), "amount": _r2(a), "split": split,
                          "max_drift_after": p["max_drift_after"] if p else None})
    total_now = sum(b["values"].values())
    return {"amount": _r2(a), "frequency": f, "start": st, "dates": plan_rows,
            "targets": s["targets"], "targets_sample": s["targets_sample"],
            "projection": projection(a, f, total_now), "current_value": _r2(total_now),
            "split_note": ("Each contribution is split toward whatever is most underweight (prices held constant), "
                           "so the split drifts toward your target mix as the gaps close.")}


# -------------------------------------------------------------------- tick --
def _drift_message(alloc: dict) -> str:
    bits = []
    for r in sorted((r for r in alloc["rows"] if r["out_of_band"]), key=lambda r: -abs(r["drift"] or 0))[:3]:
        tgt = f"{r['target_pct']:g}% target" if r["target_pct"] is not None else "no target"
        bits.append(f"{r['ticker']} {r['current_pct']:.1f}% vs {tgt} ({r['drift']:+.1f} pts)")
    return (f"Long-term allocation drifted past your ±{alloc['band']:g}-pt band: " + "; ".join(bits)
            + ". The Long-term page has a cash-only plan (new money, no selling).")


def tick() -> None:
    """Every ~5 min: alert once when the allocation drifts outside the band.
    Skipped in demo mode; never raises. Alerts at most once a day, and the same
    out-of-band set is only re-alerted after a week."""
    try:
        if _demo_mode():
            return
        purge_demo_if_live()
        s = settings()
        if not s["notify_rebalance"] or not s["targets"]:
            return
        if not _lot_rows():
            return
        today = _today()
        b = _book(quote_fn_for_app(), today)
        if b["missing"]:
            return                      # don't alert on partial prices
        alloc = allocation(b["values"], s["targets"], s["rebalance_band_pct"])
        if not alloc["needs_rebalance"]:
            return
        out = sorted(r["ticker"] for r in alloc["rows"] if r["out_of_band"])
        st = db.kv_get(ALERT_KEY)
        st = st if isinstance(st, dict) else {}
        last = st.get("day")
        if last == today.isoformat():
            return
        if last and st.get("tickers") == out:
            try:
                if (today - _parse_date(last)).days < 7:
                    return
            except InvestError:
                pass
        msg = _drift_message(alloc)
        if db.log_alert("PORTFOLIO", "rebalance", msg, None):
            try:
                from .. import integrations
                integrations.notify("StockFinder: rebalance check", msg, "rebalance")
            except Exception:
                pass
        db.kv_set(ALERT_KEY, {"day": today.isoformat(), "tickers": out})
    except Exception:
        pass
