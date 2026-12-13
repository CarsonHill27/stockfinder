"""Paper trading: a fake-money account to test whether StockFinder's signals
actually make money, with zero risk.

Everything is derived from an append-only trade log (``paper_trades``):
cash, positions, average cost and realised P/L are replayed from it, so there
is no second copy of the truth to drift out of sync. Equity snapshots
(``paper_equity``) feed the equity curve / drawdown, and the account meta
(starting cash, start time, SPY level at the start) lives in ``db.kv``.

Position math uses **average cost**: buys blend into the average, sells realise
``(fill - avg_cost) * shares`` and leave the average unchanged, and a position
that goes flat starts fresh on its next buy.

Quotes are dependency-injected (``quote_fn(ticker) -> {"price": ...}``) so this
module never touches the network on its own and is fully testable offline.
"""
from __future__ import annotations

import math
import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable

from .. import db
from ..config import CONFIG

QuoteFn = Callable[[str], Any]

ACCOUNT_KEY = "paper_account"
SNAPSHOT_EVERY = timedelta(minutes=30)
MAX_TRADES_OUT = 200
MAX_CURVE_POINTS = 500
_EPS = 1e-6
_TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-^=]{0,11}$")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    ticker TEXT NOT NULL,
    side TEXT NOT NULL,          -- buy | sell
    shares REAL NOT NULL,
    price REAL NOT NULL,         -- fill price incl. simulated slippage
    value REAL NOT NULL,         -- shares * price
    pnl REAL,                    -- realised P/L (sells only)
    source TEXT NOT NULL DEFAULT 'manual',   -- manual | auto
    reason TEXT DEFAULT '',
    scan_id INTEGER
);
CREATE TABLE IF NOT EXISTS paper_equity (
    ts TEXT NOT NULL,
    equity REAL NOT NULL,
    cash REAL NOT NULL,
    spy REAL
);
CREATE INDEX IF NOT EXISTS idx_paper_trades_ticker ON paper_trades(ticker, id);
CREATE INDEX IF NOT EXISTS idx_paper_equity_ts ON paper_equity(ts);
"""

# One writer at a time: the auto-trader (scan thread) and a manual click must
# not both spend the same cash.
_lock = threading.RLock()
_inited_for: str | None = None


class PaperError(ValueError):
    """A rejected order — the message is shown to the user as-is."""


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
        dt = datetime.fromisoformat(ts)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _r2(x: float) -> float:
    return round(float(x) + 0.0, 2)


def _r4(x: float) -> float:
    return round(float(x) + 0.0, 4)


def _floor4(x: float) -> float:
    # tiny epsilon so 2.0000000001 / 1e-12 float noise doesn't lose a step
    return math.floor(x * 10_000 + 1e-7) / 10_000


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _cfg() -> dict:
    return CONFIG.get("paper", {}) or {}


def _auto_cfg() -> dict:
    return dict(_cfg().get("auto", {}) or {})


def _session() -> str:
    """Current market session ('open', 'pre', 'post', 'overnight', 'closed')."""
    try:
        from . import jobs, market_calendar
        return market_calendar.session(jobs.now_et())
    except Exception:
        return "closed"


def _price(quote_fn: QuoteFn | None, ticker: str) -> float | None:
    if quote_fn is None:
        return None
    try:
        q = quote_fn(ticker)
    except Exception:
        return None
    if not q:
        return None
    p = _num(q.get("price") if isinstance(q, dict) else None)
    return p if p and p > 0 else None


def _memo(quote_fn: QuoteFn | None) -> QuoteFn | None:
    """Cache quotes for the duration of one call (one fetch per ticker)."""
    if quote_fn is None:
        return None
    cache: dict[str, Any] = {}

    def q(t: str):
        if t not in cache:
            try:
                cache[t] = quote_fn(t)
            except Exception:
                cache[t] = None
        return cache[t]
    return q


def _session_note(sess: str) -> str | None:
    if sess == "open":
        return None
    if sess in ("pre", "post", "overnight"):
        return "filled at last price — extended-hours session, thin liquidity"
    return "filled at last price — market closed"


# --- tables & account -----------------------------------------------------------
def init_tables() -> None:
    """Create the paper tables if needed (idempotent, cheap after the first call)."""
    global _inited_for
    key = str(db.DB_PATH)
    if _inited_for == key:
        return
    with db.get_conn() as conn:
        conn.executescript(_SCHEMA)
        # the kv table belongs to db.py, but make sure it exists for a bare DB
        conn.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT, updated_at TEXT)")
    _inited_for = key


def _demo_mode() -> bool:
    try:
        from stockfinder import server
        return bool(getattr(server, "DEMO_MODE", False))
    except Exception:
        return False


def _purge_demo_if_live() -> None:
    """An account created while the app ran offline (demo mode, fake prices)
    must never leak into real tracking: wipe it the first time we're live."""
    acct = db.kv_get(ACCOUNT_KEY)
    if isinstance(acct, dict) and acct.get("demo") and not _demo_mode():
        with _lock, db.get_conn() as conn:
            conn.execute("DELETE FROM paper_trades")
            conn.execute("DELETE FROM paper_equity")
        db.kv_set(ACCOUNT_KEY, {})


def _account(quote_fn: QuoteFn | None = None) -> dict:
    """Account meta, created on first use (backfills spy_start when possible)."""
    _purge_demo_if_live()
    acct = db.kv_get(ACCOUNT_KEY)
    if not isinstance(acct, dict) or not _num(acct.get("starting_cash")):
        start_cash = _num(_cfg().get("starting_cash")) or 10_000.0
        with db.get_conn() as conn:
            first = conn.execute("SELECT ts FROM paper_trades ORDER BY id LIMIT 1").fetchone()
        acct = {"starting_cash": _r2(start_cash),
                "started_at": first["ts"] if first else _iso(_now()),
                "spy_start": _price(quote_fn, "SPY")}
        if _demo_mode():
            acct["demo"] = True
        db.kv_set(ACCOUNT_KEY, acct)
    elif acct.get("spy_start") is None:
        # the very first SPY reading we have is the next best baseline
        with db.get_conn() as conn:
            r = conn.execute("SELECT spy FROM paper_equity WHERE spy IS NOT NULL "
                             "ORDER BY ts LIMIT 1").fetchone()
        if r:
            acct["spy_start"] = r["spy"]
            db.kv_set(ACCOUNT_KEY, acct)
    return acct


def _trade_rows() -> list[dict]:
    with db.get_conn() as conn:
        return [db.row_to_dict(r) for r in
                conn.execute("SELECT * FROM paper_trades ORDER BY id")]


def _book(trades: Iterable[dict], starting_cash: float) -> tuple[float, dict[str, dict]]:
    """Replay trades → (cash, {ticker: position}). Pure function.

    A position carries shares, avg_cost, cost (shares*avg), opened_at plus the
    source/reason of the trade that opened the current lot.
    """
    cash = float(starting_cash)
    pos: dict[str, dict] = {}
    for t in trades:
        tk, sh, px = t["ticker"], float(t["shares"]), float(t["price"])
        val = float(t["value"]) if t.get("value") is not None else sh * px
        p = pos.get(tk)
        if t["side"] == "buy":
            cash -= val
            if p is None:
                p = pos[tk] = {"ticker": tk, "shares": 0.0, "cost": 0.0, "avg_cost": 0.0,
                               "opened_at": t["ts"], "source": t.get("source") or "manual",
                               "reason": t.get("reason") or "", "scan_id": t.get("scan_id")}
            p["shares"] += sh
            p["cost"] += val
            p["avg_cost"] = p["cost"] / p["shares"] if p["shares"] > _EPS else 0.0
        else:
            cash += val
            if p is None:
                continue
            p["shares"] -= sh
            if p["shares"] <= 0.00005:          # flat (allow 4-dp rounding dust)
                del pos[tk]
            else:
                p["cost"] = p["avg_cost"] * p["shares"]   # avg unchanged by sells
    return cash, pos


def _ledger() -> tuple[dict, float, dict[str, dict], list[dict]]:
    acct = db.kv_get(ACCOUNT_KEY) or {}
    trades = _trade_rows()
    start = _num(acct.get("starting_cash")) or _num(_cfg().get("starting_cash")) or 10_000.0
    cash, pos = _book(trades, start)
    return acct, cash, pos, trades


# --- order execution --------------------------------------------------------------
def _fill(ticker: str, side: str, price: float, *, dollars: float | None = None,
          shares: float | None = None, source: str = "manual", reason: str = "",
          scan_id: int | None = None, ts: str | None = None) -> dict:
    """Validate against the book and write one trade at ``price`` (already slipped).

    Caller holds ``_lock``. Raises PaperError on any rejection.
    """
    acct, cash, pos, _ = _ledger()
    held = pos.get(ticker)
    if dollars is not None and shares is not None:
        raise PaperError("Give either dollars or shares, not both.")
    if dollars is not None and (dollars <= 0):
        raise PaperError("Amount must be more than $0.")
    if shares is not None and shares <= 0:
        raise PaperError("Shares must be more than 0.")

    if side == "buy":
        if dollars is None and shares is None:
            raise PaperError("Say how much to buy (dollars or shares).")
        n = _floor4(dollars / price) if dollars is not None else _r4(shares)
        if n <= 0:
            raise PaperError(f"${dollars:,.2f} doesn't buy any {ticker} at ${price:,.2f}.")
        value = _r2(n * price)
        if value > cash + 0.005:
            raise PaperError(f"Not enough cash: need ${value:,.2f}, have ${max(cash, 0):,.2f}.")
        pnl = None
    else:
        if not held:
            raise PaperError(f"You don't hold any {ticker}.")
        have = _r4(held["shares"])
        if dollars is None and shares is None:
            n = have                                # sell everything
        elif dollars is not None:
            n = _floor4(dollars / price)
        else:
            n = _r4(shares)
        if n <= 0:
            raise PaperError("That's less than 0.0001 shares.")
        if n > have + 0.00005:
            raise PaperError(f"You only hold {have:g} {ticker}.")
        n = min(n, have)
        value = _r2(n * price)
        pnl = _r2((price - held["avg_cost"]) * n)

    row = {"ts": ts or _iso(_now()), "ticker": ticker, "side": side, "shares": n,
           "price": _r4(price), "value": value, "pnl": pnl, "source": source or "manual",
           "reason": reason or "", "scan_id": scan_id}
    with db.get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO paper_trades (ts, ticker, side, shares, price, value, pnl,
                                         source, reason, scan_id)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (row["ts"], ticker, side, n, row["price"], value, pnl, row["source"],
             row["reason"], scan_id))
        row["id"] = cur.lastrowid
    return row


def _clean_ticker(ticker: Any) -> str:
    tk = str(ticker or "").strip().upper().lstrip("$")
    if not tk or not _TICKER_RE.match(tk):
        raise PaperError("Enter a valid ticker symbol.")
    return tk


def trade(ticker: str, side: str, quote_fn: QuoteFn, dollars: float | None = None,
          shares: float | None = None, source: str = "manual", reason: str = "",
          scan_id: int | None = None) -> dict:
    """Place a paper order at the current quote (± slippage).

    Returns ``{"trade": {...}, "note": str|None}``; raises PaperError if rejected.
    Selling with neither dollars nor shares sells the whole position.
    """
    init_tables()
    tk = _clean_ticker(ticker)
    side = str(side or "").strip().lower()
    if side not in ("buy", "sell"):
        raise PaperError("Side must be 'buy' or 'sell'.")
    if dollars is not None:
        dollars = _num(dollars)
        if dollars is None:
            raise PaperError("Amount must be a number.")
    if shares is not None:
        shares = _num(shares)
        if shares is None:
            raise PaperError("Shares must be a number.")
    px = _price(quote_fn, tk)
    if px is None:
        raise PaperError(f"No price available for {tk}.")
    bps = _num(_cfg().get("slippage_bps")) or 0.0
    fill = px * (1 + bps / 10_000) if side == "buy" else px * (1 - bps / 10_000)
    with _lock:
        _account(quote_fn)
        row = _fill(tk, side, fill, dollars=dollars, shares=shares, source=source,
                    reason=reason, scan_id=scan_id)
    return {"trade": row, "note": _session_note(_session())}


def reset(starting_cash: float | None = None, quote_fn: QuoteFn | None = None) -> dict:
    """Wipe trades + equity history and start a fresh account."""
    init_tables()
    if starting_cash is None:
        starting_cash = _num(_cfg().get("starting_cash")) or 10_000.0
    sc = _num(starting_cash)
    if sc is None or sc <= 0:
        raise PaperError("Starting cash must be more than $0.")
    if sc > 1e12:
        raise PaperError("Starting cash is unrealistically large.")
    spy = _price(quote_fn, "SPY")
    now = _iso(_now())
    acct = {"starting_cash": _r2(sc), "started_at": now, "spy_start": spy, "user_reset": True}
    if _demo_mode():
        acct["demo"] = True
    with _lock:
        with db.get_conn() as conn:
            conn.execute("DELETE FROM paper_trades")
            conn.execute("DELETE FROM paper_equity")
            conn.execute("INSERT INTO paper_equity (ts, equity, cash, spy) VALUES (?,?,?,?)",
                         (now, acct["starting_cash"], acct["starting_cash"], spy))
        db.kv_set(ACCOUNT_KEY, acct)
    return acct


# --- valuation --------------------------------------------------------------------
def _value(pos: dict[str, dict], quote_fn: QuoteFn | None) -> dict[str, float]:
    """Price every open position (parallel when there are several)."""
    tickers = list(pos)
    prices: dict[str, float | None] = {}
    if quote_fn is not None and len(tickers) > 1:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(8, len(tickers))) as pool:
            prices = dict(zip(tickers, pool.map(lambda t: _price(quote_fn, t), tickers)))
    else:
        prices = {t: _price(quote_fn, t) for t in tickers}
    # no quote → mark at cost rather than pretending the position is worth $0
    return {t: (prices.get(t) or pos[t]["avg_cost"]) for t in tickers}


def _equity_now(quote_fn: QuoteFn | None) -> tuple[float, float, dict, dict[str, float]]:
    acct, cash, pos, _ = _ledger()
    px = _value(pos, quote_fn)
    equity = cash + sum(p["shares"] * px[t] for t, p in pos.items())
    return equity, cash, pos, px


def snapshot(quote_fn: QuoteFn | None, force: bool = True) -> bool:
    """Record an equity point. Unforced calls write at most once per 30 minutes."""
    init_tables()
    with _lock:
        _account(quote_fn)
        if not force:
            with db.get_conn() as conn:
                last = conn.execute("SELECT ts FROM paper_equity ORDER BY ts DESC LIMIT 1").fetchone()
            lt = _parse(last["ts"]) if last else None
            if lt and _now() - lt < SNAPSHOT_EVERY:
                return False
        equity, cash, _, _ = _equity_now(quote_fn)
        spy = _price(quote_fn, "SPY")
        with db.get_conn() as conn:
            conn.execute("INSERT INTO paper_equity (ts, equity, cash, spy) VALUES (?,?,?,?)",
                         (_iso(_now()), _r2(equity), _r2(cash), spy))
    return True


def max_drawdown_pct(values: Iterable[float]) -> float:
    """Largest peak-to-trough fall, as a positive percent (0.0 if none)."""
    peak = None
    worst = 0.0
    for v in values:
        if v is None:
            continue
        if peak is None or v > peak:
            peak = v
        elif peak > 0:
            worst = max(worst, (peak - v) / peak * 100)
    return round(worst, 2)


def _downsample(points: list, n: int = MAX_CURVE_POINTS) -> list:
    if len(points) <= n:
        return points
    step = (len(points) - 1) / (n - 1)
    return [points[round(i * step)] for i in range(n)]


def state(quote_fn: QuoteFn | None) -> dict:
    """Everything the Paper tab needs (the GET /api/paper contract)."""
    init_tables()
    quote_fn = _memo(quote_fn)
    snapshot(quote_fn, force=False)
    acct = _account(quote_fn)
    _, cash, pos, trades = _ledger()
    px = _value(pos, quote_fn)
    now = _now()
    start_cash = float(acct["starting_cash"])

    positions = []
    for tk, p in pos.items():
        price = px[tk]
        value = p["shares"] * price
        pnl = value - p["cost"]
        opened = _parse(p["opened_at"])
        positions.append({
            "ticker": tk, "shares": _r4(p["shares"]), "avg_cost": _r4(p["avg_cost"]),
            "price": _r4(price), "value": _r2(value), "pnl": _r2(pnl),
            "pnl_pct": round(pnl / p["cost"] * 100, 2) if p["cost"] else 0.0,
            "opened_at": p["opened_at"],
            "days_held": round((now - opened).total_seconds() / 86400, 1) if opened else 0.0,
            "source": p["source"], "reason": p["reason"]})
    positions.sort(key=lambda r: -r["value"])

    unrealized = sum(r["pnl"] for r in positions)
    sells = [t for t in trades if t["side"] == "sell" and t["pnl"] is not None]
    realized = sum(t["pnl"] for t in sells)
    equity = cash + sum(r["value"] for r in positions)
    pnl = equity - start_cash
    pnl_pct = pnl / start_cash * 100 if start_cash else 0.0

    spy_start = _num(acct.get("spy_start"))
    spy_now = _price(quote_fn, "SPY")
    spy_pct = round((spy_now / spy_start - 1) * 100, 2) if spy_start and spy_now else None

    with db.get_conn() as conn:
        eq = [db.row_to_dict(r) for r in
              conn.execute("SELECT ts, equity, spy FROM paper_equity ORDER BY ts")]
    curve_vals = [e["equity"] for e in eq] + [equity]
    curve = [{"ts": e["ts"], "equity": _r2(e["equity"]),
              # SPY as "what the starting cash would be worth in SPY" so both
              # lines share one dollar axis
              "spy": (_r2(start_cash * e["spy"] / spy_start)
                      if spy_start and e.get("spy") else None)} for e in eq]

    out_trades = [{"id": t["id"], "ts": t["ts"], "ticker": t["ticker"], "side": t["side"],
                   "shares": t["shares"], "price": t["price"], "value": t["value"],
                   "pnl": t["pnl"], "source": t["source"], "reason": t["reason"] or "",
                   "scan_id": t.get("scan_id")}
                  for t in reversed(trades[-MAX_TRADES_OUT:])]

    return {
        "account": {
            "starting_cash": _r2(start_cash), "cash": _r2(cash), "equity": _r2(equity),
            "pnl": _r2(pnl), "pnl_pct": round(pnl_pct, 2),
            "realized": _r2(realized), "unrealized": _r2(unrealized),
            "win_rate": (round(sum(1 for t in sells if t["pnl"] > 0) / len(sells) * 100, 1)
                         if sells else None),
            "trades_closed": len(sells),
            "max_drawdown_pct": max_drawdown_pct(curve_vals),
            "spy_pct": spy_pct,
            "vs_spy_pct": round(pnl_pct - spy_pct, 2) if spy_pct is not None else None,
            "started_at": acct.get("started_at"),
            "slippage_bps": _num(_cfg().get("slippage_bps")) or 0,
        },
        "positions": positions,
        "trades": out_trades,
        "equity_curve": _downsample(curve),
        "auto": _auto_cfg(),
        "session": _session(),
    }


# --- auto-trader ----------------------------------------------------------------
def _scan_rows(scan: Any) -> tuple[list[dict], int | None]:
    """Accept a ScanRunner result, a db.latest_scan() dict, or a plain row list."""
    if scan is None:
        return [], None
    if isinstance(scan, list):
        return [r for r in scan if isinstance(r, dict)], None
    if not isinstance(scan, dict):
        return [], None
    scan_id = scan.get("scan_id")
    if scan_id is None and isinstance(scan.get("scan"), dict):
        scan_id = scan["scan"].get("id")
    rows = scan.get("all") or scan.get("rows")
    if rows is None:
        rows = (scan.get("recommendations") or []) + (scan.get("degen_plays") or [])
    return [r for r in rows if isinstance(r, dict)], scan_id


def _fmt_pct(x: float) -> str:
    return f"{x:+.1f}%"


def run_auto(scan_result_or_rows: Any, quote_fn: QuoteFn, force: bool = False) -> list[dict]:
    """Follow the signals: exit auto positions that hit a rule, then buy the
    best qualifying signals. Returns the actions taken."""
    init_tables()
    cfg = _auto_cfg()
    if not force:
        if not cfg.get("enabled"):
            return []
        if cfg.get("regular_hours_only", True) and _session() != "open":
            return []
    rows, scan_id = _scan_rows(scan_result_or_rows)
    ratings = set(cfg.get("ratings") or ["Strong Buy"])
    by_ticker = {str(r.get("ticker", "")).upper(): r for r in rows if r.get("ticker")}
    quote_fn = _memo(quote_fn)
    actions: list[dict] = []

    def act(res: dict, reason: str) -> None:
        t = res["trade"]
        actions.append({"ticker": t["ticker"], "side": t["side"], "shares": t["shares"],
                        "price": t["price"], "reason": reason})

    with _lock:
        _account(quote_fn)
        # ---- exits first (only positions the auto-trader opened) ----
        _, _, pos, _ = _ledger()
        tp = _num(cfg.get("take_profit_pct")) or 0
        sl = _num(cfg.get("stop_loss_pct")) or 0
        mh = _num(cfg.get("max_hold_days")) or 0
        now = _now()
        exited: set[str] = set()
        for tk, p in sorted(pos.items()):
            if p["source"] != "auto":
                continue
            px = _price(quote_fn, tk)
            reason = None
            if px is not None and p["avg_cost"] > 0:
                chg = (px / p["avg_cost"] - 1) * 100
                if sl and chg <= -sl:
                    reason = f"Stop loss {_fmt_pct(chg)}"
                elif tp and chg >= tp:
                    reason = f"Take profit {_fmt_pct(chg)}"
            else:
                chg = None
            if reason is None and mh:
                opened = _parse(p["opened_at"])
                if opened and (now - opened).total_seconds() / 86400 >= mh:
                    tail = f" ({_fmt_pct(chg)})" if chg is not None else ""
                    reason = f"Held {mh:g} days — time limit{tail}"
            if reason is None and cfg.get("exit_on_downgrade", True) and rows:
                sig = by_ticker.get(tk)
                if sig is None:
                    reason = "Dropped out of the scan"
                elif sig.get("rating") not in ratings:
                    reason = f"Downgraded to {sig.get('rating') or 'unrated'}"
            if reason is None:
                continue
            try:
                act(_sell_all(tk, quote_fn, reason, scan_id), reason)
                exited.add(tk)
            except PaperError:
                continue

        # ---- entries: best signals first ----
        _, cash, pos, _ = _ledger()
        min_score = _num(cfg.get("min_score")) or 0
        size = _num(cfg.get("position_usd")) or 0
        max_pos = int(_num(cfg.get("max_positions")) or 0)
        open_auto = sum(1 for p in pos.values() if p["source"] == "auto")
        cands = [r for r in rows
                 if r.get("rating") in ratings
                 and (_num(r.get("score")) or 0) >= min_score
                 and (cfg.get("allow_degen") or not r.get("is_degen"))]
        cands.sort(key=lambda r: -(_num(r.get("score")) or 0))
        bps = _num(_cfg().get("slippage_bps")) or 0.0
        for r in cands:
            if size <= 0 or open_auto >= max_pos:
                break
            tk = str(r["ticker"]).upper()
            if tk in pos or tk in exited:
                continue
            if cash < size:
                continue
            px = _price(quote_fn, tk)
            if px is None:
                continue
            reason = f"{r.get('rating')} · score {(_num(r.get('score')) or 0):.0f}"
            try:
                row = _fill(tk, "buy", px * (1 + bps / 10_000), dollars=size, source="auto",
                            reason=reason, scan_id=scan_id)
            except PaperError:
                continue
            act({"trade": row}, reason)
            cash -= row["value"]
            pos[tk] = {"source": "auto"}
            open_auto += 1
    return actions


def _sell_all(tk: str, quote_fn: QuoteFn, reason: str, scan_id: int | None) -> dict:
    px = _price(quote_fn, tk)
    if px is None:
        raise PaperError(f"No price available for {tk}.")
    bps = _num(_cfg().get("slippage_bps")) or 0.0
    row = _fill(tk, "sell", px * (1 - bps / 10_000), source="auto", reason=reason,
                scan_id=scan_id)
    return {"trade": row}


def quote_fn_for_app() -> QuoteFn:
    """The app's quote function (demo-aware, SPY always resolvable in demo)."""
    from stockfinder import server
    qf = server._qfn()
    if getattr(server, "DEMO_MODE", False):
        from ..seed import demo_paper
        qf = demo_paper.wrap(qf)
    return qf


def on_scan(result: dict) -> None:
    """ScanRunner listener: let the auto-trader act on a fresh scan, then
    record an equity point. Never raises (a paper glitch must not break scans)."""
    try:
        qf = quote_fn_for_app()
    except Exception:
        return
    try:
        if isinstance(result, dict) and result.get("scan_id") is None:
            try:
                latest = db.latest_scan()
                if latest:
                    result = {**result, "scan_id": latest["scan"]["id"]}
            except Exception:
                pass
        run_auto(result, qf)
    except Exception:
        pass
    try:
        snapshot(qf, force=True)
    except Exception:
        pass
