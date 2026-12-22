"""Risk management for real money: position sizing, concentration limits and
pre-trade checks.

Everything here is *advisory*. Nothing places, blocks or changes an order — the
app never trades real money. The job is to put the arithmetic in front of you
before you click Buy at your broker:

* ``size()``        — the fixed-fractional ("1% rule") position-size calculator:
                      shares = (account × risk%) ÷ (entry − stop), capped by the
                      max-position limit, with 1R/2R/3R targets and warnings.
* ``atr_info()``    — ATR(14) from daily bars → a volatility-based stop
                      suggestion (entry − 2×ATR).
* ``exposure()``    — position / sector weights, top-3 concentration, cash %,
                      beta and limit breaches for the real portfolio.
* ``check_trade()`` — what a proposed buy would do to those weights, plus
                      degen / low-quality / earnings-soon cautions, ending in a
                      plain-English verdict: ok / caution / blocked-by-your-rules.
* ``tick()``        — logs a ``risk_limit`` alert when *new* real-portfolio
                      breaches appear (deduped per day). Skipped in demo mode.

Pure Python, no numpy. Quotes and daily bars are dependency-injectable so the
module is fully testable offline; demo mode uses deterministic synthetic bars
built from SAMPLE_QUOTES.
"""
from __future__ import annotations

import math
import random
import time
import zlib
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Iterable

from .. import db
from ..config import CONFIG

QuoteFn = Callable[[str], Any]

ATR_PERIOD = 14
ATR_STOP_MULT = 2.0
EARNINGS_WINDOW_DAYS = 7
_BARS_TTL = 3600.0          # daily bars: refresh hourly at most
_SECTOR_KV = "risk_sectors"
_ALERT_KV = "risk_alerted"
_TICK_EVERY = 15 * 60       # seconds between real-portfolio limit checks
_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}"

# Sectors that a max-sector limit makes no sense for (a 60% VTI holding is
# diversified, not concentrated; "Unknown" can't be judged).
FUND = "Diversified fund"
UNKNOWN = "Unknown"
EXEMPT_SECTORS = {FUND, UNKNOWN}

# Broad index / bond / multi-sector funds (no single sector to concentrate in).
BROAD_FUNDS = {
    "SPY", "VOO", "IVV", "SPLG", "SPTM", "VTI", "ITOT", "SCHB", "SCHX", "VT", "VXUS",
    "IXUS", "VEA", "VWO", "IEFA", "IEMG", "DIA", "IWM", "IJH", "IJR",
    "VB", "VO", "VV", "VTV", "VIG", "VYM", "SCHD", "RSP", "MDY",
    "BND", "AGG", "BNDX", "TLT", "IEF", "SHY", "SGOV", "BIL", "VGIT", "VGSH", "TIP",
    "FXAIX", "FSKAX", "FZROX", "FTIHX", "SWPPX", "SWTSX", "VTSAX", "VFIAX", "VTIAX",
    # Fidelity zero-fee / international index funds and Freedom Index target-date funds (common in 401(k)s)
    "FNILX", "FZILX", "FSPSX", "FXNAX", "FSGGX", "FDEWX", "FIPFX", "FDKLX", "FFIKX",
    "FIOFX", "FBIFX", "FBIIX", "FXIFX",
    # QQQ / growth funds are deliberately NOT here: they're heavily tech, so they should
    # count toward tech concentration rather than be waved through as "diversified".
}

# Demo mode only: sectors for the SAMPLE_QUOTES tickers so the panels mean something.
_DEMO_SECTORS = {
    "NVDA": "Technology", "AAPL": "Technology", "MSFT": "Technology", "AMD": "Technology",
    "PLTR": "Technology", "GOOGL": "Communication Services", "AMC": "Communication Services",
    "BBIG": "Communication Services", "TSLA": "Consumer Cyclical", "GME": "Consumer Cyclical",
    "MULN": "Consumer Cyclical", "SOFI": "Financial Services", "KO": "Consumer Defensive",
    "PEP": "Consumer Defensive", "SNDL": "Healthcare",
}
# Demo mode only: plausible betas (vs the S&P 500).
_DEMO_BETAS = {
    "NVDA": 1.75, "AAPL": 1.15, "MSFT": 1.0, "GOOGL": 1.05, "AMD": 1.9, "TSLA": 2.2,
    "PLTR": 2.4, "SOFI": 1.9, "KO": 0.55, "PEP": 0.5, "GME": 1.6, "AMC": 1.8,
    "MULN": 2.5, "SNDL": 2.1, "BBIG": 2.3, "SPY": 1.0,
}

_RISK_DEFAULTS = {"account_size": 0.0, "risk_per_trade_pct": 1.0, "max_position_pct": 10.0,
                  "max_sector_pct": 30.0, "cash_buffer_pct": 5.0, "require_plan": True}

# key -> (min, max, allow_min_inclusive)
SETTING_RANGES: dict[str, tuple[float, float]] = {
    "account_size": (0.0, 1e10),
    "risk_per_trade_pct": (0.05, 10.0),
    "max_position_pct": (1.0, 100.0),
    "max_sector_pct": (1.0, 100.0),
    "cash_buffer_pct": (0.0, 90.0),
}

_bars_cache: dict[str, tuple[float, list[dict]]] = {}
_last_tick = 0.0


class RiskError(ValueError):
    """Bad input — the message is shown to the user as-is."""


# --------------------------------------------------------------- helpers ---
def _num(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def _r2(x: float | None) -> float | None:
    return None if x is None else round(float(x) + 0.0, 2)


def _r4(x: float | None) -> float | None:
    return None if x is None else round(float(x) + 0.0, 4)


def _demo() -> bool:
    try:
        from stockfinder import server
        return bool(getattr(server, "DEMO_MODE", False))
    except Exception:
        return False


def settings() -> dict:
    """Current risk settings merged over the defaults."""
    cfg = dict(_RISK_DEFAULTS)
    cfg.update({k: v for k, v in (CONFIG.get("risk") or {}).items() if v is not None})
    for k in SETTING_RANGES:
        f = _num(cfg.get(k))
        cfg[k] = f if f is not None else _RISK_DEFAULTS[k]
    cfg["require_plan"] = bool(cfg.get("require_plan"))
    return cfg


def clean_settings(patch: dict) -> dict:
    """Validate + coerce a partial risk-settings dict. Unknown keys are ignored."""
    if not isinstance(patch, dict):
        raise RiskError("Settings must be an object.")
    out: dict[str, Any] = {}
    names = {"account_size": "Account size", "risk_per_trade_pct": "Risk per trade %",
             "max_position_pct": "Max position %", "max_sector_pct": "Max sector %",
             "cash_buffer_pct": "Cash buffer %"}
    for k, (lo, hi) in SETTING_RANGES.items():
        if k not in patch:
            continue
        v = patch[k]
        if v is None or v == "":
            if k == "account_size":
                out[k] = 0.0
                continue
            raise RiskError(f"{names[k]} is required.")
        f = _num(v)
        if f is None:
            raise RiskError(f"{names[k]} must be a number.")
        if not lo <= f <= hi:
            raise RiskError(f"{names[k]} must be between {lo:g} and {hi:,.0f}." if k == "account_size"
                            else f"{names[k]} must be between {lo:g} and {hi:g}.")
        out[k] = round(f, 2) if k == "account_size" else round(f, 3)
    if "require_plan" in patch:
        v = patch["require_plan"]
        if isinstance(v, bool):
            out["require_plan"] = v
        elif isinstance(v, str) and v.strip().lower() in ("true", "false", "1", "0", "yes", "no", "on", "off"):
            out["require_plan"] = v.strip().lower() in ("true", "1", "yes", "on")
        elif isinstance(v, (int, float)) and v in (0, 1):
            out["require_plan"] = bool(v)
        else:
            raise RiskError("require_plan must be true or false.")
    return out


def _rows_by_ticker() -> dict[str, dict]:
    """Latest scan rows keyed by ticker (freshest in-memory result first)."""
    rows: list[dict] = []
    try:
        from . import jobs
        rows = list((jobs.runner.result or {}).get("all") or [])
    except Exception:
        rows = []
    if not rows:
        try:
            latest = db.latest_scan("full")
            rows = list((latest or {}).get("rows") or [])
        except Exception:
            rows = []
    out: dict[str, dict] = {}
    for r in rows:
        tk = (r.get("ticker") or "").upper() if isinstance(r, dict) else ""
        if tk and tk not in out:
            out[tk] = r
    return out


def _clean_ticker(t: Any) -> str:
    tk = str(t or "").strip().upper().lstrip("$")
    if not tk or len(tk) > 12 or not all(c.isalnum() or c in ".-^=" for c in tk):
        raise RiskError("Enter a valid ticker.")
    return tk


# ----------------------------------------------------------- daily bars ---
def _synthetic_bars(ticker: str, n: int = 90) -> list[dict]:
    """Deterministic fake daily OHLC for demo mode, ending at the sample price.

    Closes follow the SAMPLE_QUOTES spark where there is one; highs/lows get a
    ticker-specific daily range so ATR differs sensibly between a stable name
    (KO) and a meme (GME)."""
    from ..seed.sample_data import SAMPLE_QUOTES
    tk = ticker.upper()
    q = SAMPLE_QUOTES.get(tk) or {}
    rng = random.Random(zlib.crc32(tk.encode()))
    price = _num(q.get("price")) or round(20 + rng.random() * 180, 2)
    spark = [c for c in (q.get("spark") or []) if _num(c)]
    # typical daily range as a fraction of price: big caps ~2%, memes ~6-10%
    mcap = _num(q.get("market_cap")) or 0
    base_rng = 0.018 if mcap >= 2e11 else 0.03 if mcap >= 1e10 else 0.06 if mcap >= 1e9 else 0.09
    if tk in ("KO", "PEP"):
        base_rng = 0.011
    closes: list[float]
    if len(spark) >= 20:
        closes = [float(c) for c in spark][-n:]
    else:
        closes = [price]
        for _ in range(n - 1):
            closes.append(closes[-1] / (1 + rng.gauss(0.0005, base_rng * 0.6)))
        closes.reverse()
    scale = price / closes[-1] if closes[-1] else 1.0
    closes = [c * scale for c in closes]
    start = date.today() - timedelta(days=int(len(closes) * 1.45))
    bars = []
    prev = closes[0]
    for i, c in enumerate(closes):
        o = prev * (1 + rng.gauss(0, base_rng * 0.25))
        span = abs(rng.gauss(base_rng, base_rng * 0.3)) * c
        hi = max(o, c) + span * rng.uniform(0.2, 0.6)
        lo = min(o, c) - span * rng.uniform(0.2, 0.6)
        lo = max(lo, min(o, c) * 0.5)
        bars.append({"t": (start + timedelta(days=int(i * 1.45))).isoformat(),
                     "o": round(o, 4), "h": round(hi, 4), "l": round(lo, 4), "c": round(c, 4)})
        prev = c
    return bars


def _fetch_bars(ticker: str, rng: str = "6mo") -> list[dict]:
    """Daily OHLC from Yahoo's public chart endpoint (same one sources/market uses)."""
    from ..sources import http
    data = http.get_json(_CHART_URL.format(sym=http.yahoo_symbol(ticker)), params={"range": rng, "interval": "1d"},
                         timeout=12)
    try:
        res = ((data or {}).get("chart") or {}).get("result") or []
        if not res:
            return []
        r0 = res[0]
        ts = r0.get("timestamp") or []
        q = ((r0.get("indicators") or {}).get("quote") or [{}])[0]
        o, h, lo, c = (q.get(k) or [] for k in ("open", "high", "low", "close"))
        out = []
        for i, t in enumerate(ts):
            try:
                vals = (o[i], h[i], lo[i], c[i])
            except IndexError:
                continue
            if any(v is None for v in vals):
                continue
            out.append({"t": datetime.fromtimestamp(t, timezone.utc).date().isoformat(),
                        "o": float(vals[0]), "h": float(vals[1]), "l": float(vals[2]),
                        "c": float(vals[3])})
        return out
    except Exception:
        return []


def daily_bars(ticker: str, demo: bool | None = None, rng: str = "6mo") -> list[dict]:
    """Daily bars [{t,o,h,l,c}] oldest first (~6 months by default; the report
    card asks for "1y"). [] when unavailable."""
    tk = ticker.upper()
    demo = _demo() if demo is None else demo
    if demo:
        return _synthetic_bars(tk)
    key = tk if rng == "6mo" else f"{tk}|{rng}"
    hit = _bars_cache.get(key)
    if hit and time.time() - hit[0] < _BARS_TTL:
        return hit[1]
    bars = _fetch_bars(tk, rng)
    if bars:
        _bars_cache[key] = (time.time(), bars)
    return bars


def atr(bars: list[dict], period: int = ATR_PERIOD) -> float | None:
    """Wilder's Average True Range. Needs period+1 bars; None otherwise."""
    if not bars or len(bars) < period + 1:
        return None
    trs = []
    for prev, b in zip(bars, bars[1:]):
        pc = float(prev["c"])
        h, lo = float(b["h"]), float(b["l"])
        trs.append(max(h - lo, abs(h - pc), abs(lo - pc)))
    a = sum(trs[:period]) / period
    for tr in trs[period:]:
        a = (a * (period - 1) + tr) / period
    return a


def atr_info(ticker: str, entry: float | None = None, demo: bool | None = None,
             bars: list[dict] | None = None) -> dict:
    """ATR(14) and a volatility-based stop (entry − 2×ATR)."""
    tk = _clean_ticker(ticker)
    demo = _demo() if demo is None else demo
    bars = daily_bars(tk, demo) if bars is None else bars
    a = atr(bars)
    last = float(bars[-1]["c"]) if bars else None
    px = _num(entry) or last
    out: dict[str, Any] = {"ticker": tk, "period": ATR_PERIOD, "multiple": ATR_STOP_MULT,
                           "bars": len(bars), "last_close": _r4(last), "entry": _r4(px),
                           "source": "demo" if demo else "yahoo",
                           "atr": None, "atr_pct": None, "suggested_stop": None,
                           "stop_distance_pct": None}
    if a is None or not px:
        out["note"] = "Not enough daily price history to measure volatility."
        return out
    stop = max(px - ATR_STOP_MULT * a, 0.01)
    out.update(atr=_r4(a), atr_pct=round(a / px * 100, 2), suggested_stop=_r2(stop),
               stop_distance_pct=round((px - stop) / px * 100, 2))
    return out


# ---------------------------------------------------------------- sizing ---
def size(account: float, entry: float, stop: float, risk_pct: float,
         max_position_pct: float, atr: float | None = None) -> dict:
    """Fixed-fractional position size for a long trade.

    shares = (account × risk%) ÷ (entry − stop), then capped so the position is
    at most max_position_pct of the account. Whole shares (rounded down)."""
    account, entry, stop = _num(account), _num(entry), _num(stop)
    risk_pct, max_position_pct = _num(risk_pct), _num(max_position_pct)
    atr_v = _num(atr)
    if not account or account <= 0:
        raise RiskError("Account size must be above $0. Set it in the risk settings.")
    if not entry or entry <= 0:
        raise RiskError("Entry price must be above $0.")
    if stop is None or stop < 0:
        raise RiskError("Stop price must be a number of $0 or more.")
    if not risk_pct or not 0 < risk_pct <= 100:
        raise RiskError("Risk per trade must be between 0 and 100%.")
    if not max_position_pct or not 0 < max_position_pct <= 100:
        raise RiskError("Max position must be between 0 and 100%.")

    warnings: list[str] = []
    risk_budget = account * risk_pct / 100
    cap_dollars = account * max_position_pct / 100
    base = {"account": _r2(account), "entry": _r4(entry), "stop": _r4(stop),
            "risk_pct": risk_pct, "max_position_pct": max_position_pct,
            "risk_budget": _r2(risk_budget), "cap_dollars": _r2(cap_dollars),
            "atr": _r4(atr_v), "warnings": warnings}
    if stop >= entry:
        warnings.append("Your stop is at or above the entry price. For a buy, the stop must be "
                        "below entry, otherwise there's no defined risk to size from.")
        return {**base, "ok": False, "shares": 0, "dollars": 0.0, "pct_of_account": 0.0,
                "dollars_at_risk": 0.0, "risk_pct_actual": 0.0, "per_share_risk": None,
                "stop_distance_pct": None, "targets": [], "cap_binding": False}

    per_share = entry - stop
    dist_pct = per_share / entry * 100
    risk_shares = risk_budget / per_share
    cap_shares = cap_dollars / entry
    cap_binding = cap_shares < risk_shares
    exact = min(risk_shares, cap_shares)
    shares = int(math.floor(exact + 1e-9))
    dollars = shares * entry
    at_risk = shares * per_share
    targets = [{"r": k, "price": _r2(entry + k * per_share), "gain": _r2(shares * k * per_share),
                "pct": round(k * per_share / entry * 100, 2)} for k in (1, 2, 3)]

    if cap_binding:
        warnings.append(f"Your max-position limit ({max_position_pct:g}% = ${cap_dollars:,.0f}) caps "
                        f"this trade, so you'd risk {at_risk / account * 100:.2f}% instead of "
                        f"{risk_pct:g}%. That's fine. The cap is doing its job.")
    if shares == 0:
        warnings.append(f"Not even one whole share fits your limits at ${entry:,.2f}. "
                        "Fractional shares (if your broker allows them) or a wider budget would be needed.")
    if atr_v and per_share < 1.0 * atr_v:
        warnings.append(f"Stop is tight: {dist_pct:.1f}% away, less than one day's typical range "
                        f"(ATR ${atr_v:,.2f}). Normal noise could stop you out.")
    elif not atr_v and dist_pct < 1.5:
        warnings.append(f"Stop is very tight ({dist_pct:.1f}% below entry). Normal daily "
                        "wiggles could stop you out. It also makes the share count huge.")
    if atr_v and per_share > 4.0 * atr_v:
        warnings.append(f"Stop is wide: {dist_pct:.1f}% away, over 4× the typical daily range. "
                        "The position will be small, and being wrong takes a long time to show.")
    elif not atr_v and dist_pct > 25:
        warnings.append(f"Stop is very wide ({dist_pct:.1f}% below entry). The position "
                        "will be small, and you'd sit through a big drop before admitting it's wrong.")
    if risk_pct > 2:
        lose10 = (1 - (1 - risk_pct / 100) ** 10) * 100
        warnings.append(f"Risking {risk_pct:g}% per trade is aggressive: ten losers in a row "
                        f"(it happens) would cost about {lose10:.0f}% of the account.")
    return {**base, "ok": shares > 0, "shares": shares, "shares_exact": _r4(exact),
            "dollars": _r2(dollars), "pct_of_account": round(dollars / account * 100, 2),
            "dollars_at_risk": _r2(at_risk), "risk_pct_actual": round(at_risk / account * 100, 3),
            "per_share_risk": _r4(per_share), "stop_distance_pct": round(dist_pct, 2),
            "targets": targets, "cap_binding": cap_binding}


# -------------------------------------------------------------- exposure ---
def _kv_sectors() -> dict:
    try:
        v = db.kv_get(_SECTOR_KV, max_age_seconds=14 * 86400)
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}


def sectors_for(tickers: Iterable[str], rows: dict[str, dict] | None = None,
                demo: bool | None = None, lookup: bool = True) -> dict[str, str]:
    """Sector per ticker: broad fund list → scan rows → cache → (demo map | Yahoo) → Unknown."""
    demo = _demo() if demo is None else demo
    rows = _rows_by_ticker() if rows is None else rows
    cached = _kv_sectors()
    out: dict[str, str] = {}
    missing: list[str] = []
    for t in tickers:
        tk = t.upper()
        if tk in BROAD_FUNDS:
            out[tk] = FUND
            continue
        s = (rows.get(tk) or {}).get("sector") or cached.get(tk)
        if not s and demo:
            s = _DEMO_SECTORS.get(tk)
        if s:
            out[tk] = str(s)
        else:
            missing.append(tk)
    if missing and lookup and not demo:
        found: dict[str, str] = {}
        try:
            from concurrent.futures import ThreadPoolExecutor
            from ..sources import yahoo_plus

            def one(tk: str):
                try:
                    return tk, (yahoo_plus.fundamentals(tk) or {}).get("sector")
                except Exception:
                    return tk, None
            with ThreadPoolExecutor(max_workers=min(6, len(missing))) as pool:
                for tk, s in pool.map(one, missing[:20]):
                    if s:
                        found[tk] = str(s)
        except Exception:
            pass
        if found:
            out.update(found)
            try:
                db.kv_set(_SECTOR_KV, {**cached, **found})
            except Exception:
                pass
    for tk in missing:
        out.setdefault(tk, UNKNOWN)
    return out


def _beta_from_bars(stock: list[dict], market: list[dict], n: int = 120) -> float | None:
    """OLS beta of daily returns over the last n shared days."""
    m = {b["t"]: float(b["c"]) for b in market}
    pairs = [(float(b["c"]), m[b["t"]]) for b in stock if b["t"] in m][-(n + 1):]
    if len(pairs) < 30:
        return None
    rs = [(s1 / s0 - 1, m1 / m0 - 1) for (s0, m0), (s1, m1) in zip(pairs, pairs[1:]) if s0 and m0]
    if len(rs) < 20:
        return None
    ms = sum(r[1] for r in rs) / len(rs)
    ss = sum(r[0] for r in rs) / len(rs)
    var = sum((r[1] - ms) ** 2 for r in rs)
    if var <= 0:
        return None
    return sum((r[0] - ss) * (r[1] - ms) for r in rs) / var


def betas_for(tickers: list[str], rows: dict[str, dict] | None = None,
              demo: bool | None = None) -> dict[str, float]:
    """Beta per ticker where available: row 'beta' → demo table / bars vs SPY."""
    demo = _demo() if demo is None else demo
    rows = _rows_by_ticker() if rows is None else rows
    out: dict[str, float] = {}
    need = []
    for tk in tickers:
        b = _num((rows.get(tk) or {}).get("beta"))
        if b is not None:
            out[tk] = b
        elif demo:
            out[tk] = _DEMO_BETAS.get(tk, 1.0 if tk in BROAD_FUNDS else 1.3)
        else:
            need.append(tk)
    if need and not demo and len(need) <= 30:
        spy = daily_bars("SPY", demo=False)
        if spy:
            for tk in need:
                if tk in ("SPY", "VOO", "IVV", "SPLG"):
                    out[tk] = 1.0
                    continue
                b = _beta_from_bars(daily_bars(tk, demo=False), spy)
                if b is not None:
                    out[tk] = round(b, 2)
    return out


def _default_quote_fn(source: str = "portfolio") -> QuoteFn:
    from stockfinder import server
    return server._qfn()


def _linked_cash() -> float | None:
    """Cash (incl. money-market core positions) across linked brokerage accounts, if any are linked."""
    try:
        from . import brokerage
        brokerage.init_tables()
        with db.get_conn() as conn:
            rows = conn.execute("SELECT id, cash FROM broker_accounts").fetchall()
            if not rows:
                return None
            total = 0.0
            for r in rows:
                if r["cash"] is not None:
                    total += float(r["cash"])
                else:
                    total += float(conn.execute("""SELECT COALESCE(SUM(market_value),0) FROM broker_positions
                        WHERE account_id=? AND is_cash=1""", (r["id"],)).fetchone()[0])
            return max(0.0, total)
    except Exception:  # noqa: BLE001 — sizing still works if the brokerage layer hiccups
        return None


def _positions(source: str, quote_fn: QuoteFn | None) -> dict:
    """Normalise the real portfolio to {positions, invested, cash, account, basis}.

    ``source`` is accepted for backward compatibility and ignored: the real
    portfolio is the only book (v3.0 removed the paper account)."""
    from . import portfolio
    qf = quote_fn or _default_quote_fn("portfolio")
    vp = portfolio.value_portfolio(qf)
    pos = [{"ticker": h["ticker"], "value": float(h.get("market_value") or 0), "price": h.get("price"),
            "shares": h.get("shares")} for h in vp.get("holdings") or []]
    # merge duplicate lots of the same ticker
    merged: dict[str, dict] = {}
    for p in pos:
        m = merged.setdefault(p["ticker"], {**p, "value": 0.0, "shares": 0.0})
        m["value"] += p["value"]
        m["shares"] = (m["shares"] or 0) + float(p["shares"] or 0)
    pos = list(merged.values())
    invested = sum(p["value"] for p in pos)
    acct_size = settings()["account_size"]
    if acct_size > 0:
        return {"positions": pos, "invested": invested, "cash": acct_size - invested,
                "account": acct_size, "basis": "setting",
                "basis_note": f"Account size from your risk settings (${acct_size:,.0f}); "
                              "cash = account size − holdings."}
    linked_cash = _linked_cash()
    if linked_cash is not None:
        return {"positions": pos, "invested": invested, "cash": linked_cash, "account": invested + linked_cash,
                "basis": "linked",
                "basis_note": f"Account size = holdings + ${linked_cash:,.0f} cash in your linked accounts. "
                              "Set an account size in the risk settings to override."}
    return {"positions": pos, "invested": invested, "cash": None, "account": invested,
            "basis": "portfolio_value",
            "basis_note": "No account size set, so weights are a share of your holdings' market "
                          "value and cash can't be measured. Set your account size for real limits."}


def exposure(source: str = "portfolio", quote_fn: QuoteFn | None = None,
             rows: dict[str, dict] | None = None, demo: bool | None = None,
             _book: dict | None = None) -> dict:
    """Position + sector weights, concentration, cash %, beta and limit breaches."""
    source = "portfolio"   # the only book; old callers may still pass "paper"
    demo = _demo() if demo is None else demo
    cfg = settings()
    book = _book or _positions(source, quote_fn)
    rows = _rows_by_ticker() if rows is None else rows
    account = float(book["account"] or 0)
    pos = [p for p in book["positions"] if p["value"] > 0]
    tickers = [p["ticker"] for p in pos]
    secs = sectors_for(tickers, rows, demo) if tickers else {}
    betas = betas_for(tickers, rows, demo) if tickers else {}

    def w(v: float) -> float:
        return round(v / account * 100, 2) if account > 0 else 0.0

    positions = []
    for p in sorted(pos, key=lambda x: -x["value"]):
        r = rows.get(p["ticker"]) or {}
        positions.append({"ticker": p["ticker"], "value": _r2(p["value"]), "weight_pct": w(p["value"]),
                          "sector": secs.get(p["ticker"], UNKNOWN), "beta": betas.get(p["ticker"]),
                          "rating": r.get("rating"), "is_degen": bool(r.get("is_degen")),
                          "broad_fund": p["ticker"] in BROAD_FUNDS,
                          # broad index funds hold hundreds of stocks; a single-stock cap doesn't fit them
                          "over_limit": p["ticker"] not in BROAD_FUNDS
                                        and w(p["value"]) > cfg["max_position_pct"] + 1e-9})
    by_sec: dict[str, dict] = {}
    for p in positions:
        s = by_sec.setdefault(p["sector"], {"sector": p["sector"], "value": 0.0, "tickers": []})
        s["value"] += p["value"]
        s["tickers"].append(p["ticker"])
    sectors = []
    for s in sorted(by_sec.values(), key=lambda x: -x["value"]):
        exempt = s["sector"] in EXEMPT_SECTORS
        sectors.append({**s, "value": _r2(s["value"]), "weight_pct": w(s["value"]), "exempt": exempt,
                        "over_limit": (not exempt) and w(s["value"]) > cfg["max_sector_pct"] + 1e-9})

    invested = sum(p["value"] for p in positions)
    cash = book["cash"]
    cash_pct = round(cash / account * 100, 2) if (cash is not None and account > 0) else None
    top3 = round(sum(p["weight_pct"] for p in positions[:3]), 2)
    bcov = [(p["value"], p["beta"]) for p in positions if p["beta"] is not None]
    beta = None
    if bcov and invested > 0:
        covered = sum(v for v, _ in bcov)
        beta_inv = sum(v * b for v, b in bcov) / covered
        beta = {"holdings": round(beta_inv, 2),
                # cash has beta 0, so the whole account swings less than the stocks
                "account": round(beta_inv * invested / account, 2) if account > 0 else None,
                "coverage_pct": round(covered / invested * 100, 1)}

    breaches = []
    for p in positions:
        if p["over_limit"]:
            breaches.append({"kind": "position", "key": p["ticker"], "value": p["weight_pct"],
                             "limit": cfg["max_position_pct"],
                             "message": f"{p['ticker']} is {p['weight_pct']:.1f}% of the account, "
                                        f"over your {cfg['max_position_pct']:g}% max per position."})
    for s in sectors:
        if s["over_limit"]:
            breaches.append({"kind": "sector", "key": s["sector"], "value": s["weight_pct"],
                             "limit": cfg["max_sector_pct"],
                             "message": f"{s['sector']} is {s['weight_pct']:.1f}% of the account "
                                        f"({', '.join(s['tickers'][:5])}), over your "
                                        f"{cfg['max_sector_pct']:g}% max per sector."})
    if cash_pct is not None and cash_pct < cfg["cash_buffer_pct"] - 1e-9 and (positions or cash_pct < 0):
        breaches.append({"kind": "cash", "key": "cash", "value": cash_pct, "limit": cfg["cash_buffer_pct"],
                         "message": (f"Holdings are worth more than your account size setting "
                                     f"(cash {cash_pct:.1f}%). Update the account size."
                                     if cash_pct < 0 else
                                     f"Cash is {cash_pct:.1f}%, below your {cfg['cash_buffer_pct']:g}% buffer.")})

    notes = []
    unk = [p["ticker"] for p in positions if p["sector"] == UNKNOWN]
    if unk:
        notes.append(f"Sector unknown for {', '.join(unk[:6])}{'…' if len(unk) > 6 else ''}, so "
                     "they don't count toward the sector limit.")
    degen_w = sum(p["weight_pct"] for p in positions if p["is_degen"])
    if degen_w >= 5:
        notes.append(f"{degen_w:.1f}% of the account is in degen plays. Size those as money you can lose entirely.")
    return {
        "source": source, "demo": demo, "settings": cfg,
        "account": _r2(account), "basis": book["basis"], "basis_note": book["basis_note"],
        "invested": _r2(invested), "cash": _r2(cash), "cash_pct": cash_pct,
        "positions": positions, "sectors": sectors,
        "largest": ({"ticker": positions[0]["ticker"], "weight_pct": positions[0]["weight_pct"]}
                    if positions else None),
        "top3_pct": top3, "count": len(positions), "beta": beta,
        "breaches": breaches, "notes": notes,
    }


# ------------------------------------------------------------ pre-trade ---
def _earnings_days(v: Any) -> float | None:
    """Days from now until an earnings date (epoch seconds/ms or ISO string)."""
    if v in (None, ""):
        return None
    try:
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            ts = float(v) / (1000.0 if v > 1e11 else 1.0)
            d = datetime.fromtimestamp(ts, timezone.utc)
        else:
            s = str(v).strip()
            d = datetime.fromisoformat(s.replace("Z", "+00:00")) if "T" in s else \
                datetime.fromisoformat(s[:10]).replace(hour=12, tzinfo=timezone.utc)
            if d.tzinfo is None:
                d = d.replace(tzinfo=timezone.utc)
    except Exception:
        return None
    return (d - datetime.now(timezone.utc)).total_seconds() / 86400


def check_trade(ticker: str, dollars: float, source: str = "portfolio",
                quote_fn: QuoteFn | None = None, rows: dict[str, dict] | None = None,
                demo: bool | None = None, _book: dict | None = None) -> dict:
    """What a proposed buy would do to your limits. Advisory only — never blocks."""
    tk = _clean_ticker(ticker)
    amt = _num(dollars)
    if amt is None or amt <= 0:
        raise RiskError("Enter a dollar amount above $0.")
    source = "portfolio"   # the only book; old callers may still pass "paper"
    demo = _demo() if demo is None else demo
    rows = _rows_by_ticker() if rows is None else rows
    book = _book or _positions(source, quote_fn)
    ex = exposure(source, rows=rows, demo=demo, _book=book)
    cfg = ex["settings"]
    row = rows.get(tk) or {}

    # Real portfolio without an account size: the new money comes from outside,
    # so the base grows. Otherwise the buy is paid from cash.
    grows = book["basis"] == "portfolio_value"
    account_after = (ex["account"] or 0) + (amt if grows else 0)
    cur = next((p for p in ex["positions"] if p["ticker"] == tk), None)
    cur_val = cur["value"] if cur else 0.0
    sector = (cur or {}).get("sector") or sectors_for([tk], rows, demo).get(tk, UNKNOWN)
    sec_cur = next((s for s in ex["sectors"] if s["sector"] == sector), None)
    sec_val = sec_cur["value"] if sec_cur else 0.0

    def w(v: float) -> float:
        return round(v / account_after * 100, 2) if account_after > 0 else 0.0

    pos_before, pos_after = (cur or {}).get("weight_pct", 0.0), w(cur_val + amt)
    sec_before = sec_cur["weight_pct"] if sec_cur else 0.0
    sec_after = w(sec_val + amt)
    cash_after = None if ex["cash"] is None else ex["cash"] - amt
    cash_pct_after = (round(cash_after / account_after * 100, 2)
                      if cash_after is not None and account_after > 0 else None)

    blocks: list[str] = []
    cautions: list[str] = []
    if tk not in BROAD_FUNDS and pos_after > cfg["max_position_pct"] + 1e-9:
        blocks.append(f"{tk} would be {pos_after:.1f}% of the account, over your "
                      f"{cfg['max_position_pct']:g}% max per position.")
    if sector not in EXEMPT_SECTORS and sec_after > cfg["max_sector_pct"] + 1e-9:
        blocks.append(f"{sector} would be {sec_after:.1f}% of the account, over your "
                      f"{cfg['max_sector_pct']:g}% max per sector.")
    if cash_after is not None and cash_after < -0.005:
        blocks.append(f"This costs ${amt:,.0f} but you only have ${max(ex['cash'], 0):,.0f} in cash.")
    elif cash_pct_after is not None and cash_pct_after < cfg["cash_buffer_pct"] - 1e-9:
        blocks.append(f"Cash would drop to {cash_pct_after:.1f}%, below your "
                      f"{cfg['cash_buffer_pct']:g}% buffer.")

    # biggest buy that stays inside the position / sector / cash limits
    room = _room(cfg, ex["account"] or 0, cur_val, sec_val, ex["cash"], grows,
                 sector not in EXEMPT_SECTORS)

    rating = row.get("rating")
    is_degen = bool(row.get("is_degen"))
    qscore = _num(row.get("quality_score"))
    qmin = _num((CONFIG.get("quality") or {}).get("min_quality_for_buy")) or 40.0
    capped = bool(row.get("rating_capped"))
    if is_degen:
        tier = row.get("risk_tier")
        cautions.append(f"Flagged as a degen play{f' ({tier} risk)' if tier else ''}: a gamble that can go to zero. "
                        "Size it as money you can afford to lose entirely.")
    if qscore is not None and qscore < qmin:
        cautions.append(f"Low quality score ({qscore:.0f}/100, below {qmin:.0f}) (weak fundamentals or liquidity).")
    if capped:
        cautions.append("Its rating was capped by the quality filter because the buzz is ahead of the business.")
    if rating in ("Avoid",):
        cautions.append("The latest scan rates it Avoid.")
    ed = _earnings_days(row.get("earnings_date"))
    earnings_soon = ed is not None and -1 <= ed <= EARNINGS_WINDOW_DAYS
    if earnings_soon:
        cautions.append("Reports earnings " + ("today" if ed < 1 else f"in {ed:.0f} day{'s' if round(ed) != 1 else ''}")
                        + ". The price can gap far past any stop overnight.")
    notes: list[str] = []
    if not row:
        notes.append(f"{tk} isn't in the latest scan, so there's no rating, degen or earnings check.")
    if sector == UNKNOWN:
        notes.append("Sector unknown, so the sector limit can't be checked.")
    if grows:
        notes.append("No account size set, so weights assume this is new money added to your holdings.")

    if blocks:
        verdict = "blocked"
        headline = "Breaks your own rules: " + blocks[0]
    elif cautions:
        verdict = "caution"
        headline = "Within your limits, but read the cautions first."
    else:
        verdict = "ok"
        headline = "Within your limits."
    return {
        "ticker": tk, "dollars": _r2(amt), "source": source, "sector": sector,
        "verdict": verdict, "headline": headline, "advisory": True,
        "position": {"before_pct": pos_before, "after_pct": pos_after, "limit": cfg["max_position_pct"]},
        "sector_weight": {"before_pct": sec_before, "after_pct": sec_after, "limit": cfg["max_sector_pct"],
                          "exempt": sector in EXEMPT_SECTORS},
        "cash": {"before_pct": ex["cash_pct"], "after_pct": cash_pct_after, "after": _r2(cash_after),
                 "limit": cfg["cash_buffer_pct"]},
        "max_buy": room,
        "breaches": blocks, "cautions": cautions, "notes": notes,
        "flags": {"rating": rating, "is_degen": is_degen, "quality_score": qscore,
                  "rating_capped": capped, "earnings_soon": earnings_soon,
                  "earnings_in_days": round(ed, 1) if ed is not None else None,
                  "in_scan": bool(row)},
        "require_plan": cfg["require_plan"],
        "basis": book["basis"], "account": ex["account"],
    }


def _room(cfg: dict, account: float, cur_val: float, sec_val: float, cash: float | None,
          grows: bool, sector_limited: bool) -> float | None:
    """Largest $ buy that keeps the position, sector and cash limits intact."""
    if account <= 0:
        return None
    caps = []
    pm, sm, cb = cfg["max_position_pct"] / 100, cfg["max_sector_pct"] / 100, cfg["cash_buffer_pct"] / 100
    if grows:
        # (cur + x) / (A + x) <= m  →  x <= (m·A − cur) / (1 − m)
        caps.append((pm * account - cur_val) / (1 - pm) if pm < 1 else float("inf"))
        if sector_limited:
            caps.append((sm * account - sec_val) / (1 - sm) if sm < 1 else float("inf"))
    else:
        caps.append(pm * account - cur_val)
        if sector_limited:
            caps.append(sm * account - sec_val)
        if cash is not None:
            caps.append(cash - cb * account)
    finite = [c for c in caps if math.isfinite(c)]
    return _r2(max(0.0, min(finite))) if finite else None


# -------------------------------------------------------------- scheduler ---
def _breach_keys(ex: dict) -> list[str]:
    return [f"{b['kind']}:{b['key']}" for b in ex.get("breaches") or []]


def check_alerts(ex: dict, today: str | None = None) -> bool:
    """Log one risk_limit alert for breaches that are new today. Returns True if logged."""
    today = today or datetime.now(timezone.utc).date().isoformat()
    keys = _breach_keys(ex)
    if not keys:
        return False
    seen = db.kv_get(_ALERT_KV) or {}
    prev = set(seen.get("keys") or []) if seen.get("day") == today else set()
    new = [b for b in ex["breaches"] if f"{b['kind']}:{b['key']}" not in prev]
    if not new:
        return False
    msg = "Risk limit: " + " ".join(b["message"] for b in new[:4])
    if len(new) > 4:
        msg += f" (+{len(new) - 4} more)"
    logged = db.log_alert("RISK", "risk_limit", msg[:600], None)
    db.kv_set(_ALERT_KV, {"day": today, "keys": sorted(prev | set(keys))})
    if logged:
        try:
            from .. import integrations
            integrations.notify("Risk limit breached", msg[:300], "warn")
        except Exception:
            pass
    return logged


def tick() -> None:
    """Scheduler hook (~5 min): alert on new real-portfolio limit breaches. Never raises."""
    global _last_tick
    try:
        if _demo():
            return
        now = time.time()
        if now - _last_tick < _TICK_EVERY:
            return
        _last_tick = now
        if not db.list_holdings():
            return
        check_alerts(exposure("portfolio"))
    except Exception:
        pass
