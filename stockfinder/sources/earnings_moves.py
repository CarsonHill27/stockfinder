"""Earnings move tracker: what the options market *expects* vs what actually happens.

* **Implied move.** Before earnings, the price of an at-the-money straddle (one
  call + one put at the strike nearest the stock price, on the first expiry
  after the report) is the market's price for "how far will this move?". Divided
  by the stock price, that's the implied move, e.g. ±7.2%.
* **Past moves.** For each of the last several report dates we measure the
  two-day move from the close *before* the report to the close *after* it. That
  window catches both before-open and after-close reports without needing to
  know which one it was.
* **Implied ÷ typical.** Above 1 means options are pricing a bigger move than
  usual ("rich"); below 1, smaller than usual ("cheap").

We also snapshot every implied move we compute and, once the report has passed,
settle it against the real move, building a record of how well the options market
calls each stock.
"""
from __future__ import annotations

import statistics
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any

from .. import db
from ..engine.market_calendar import to_et
from .http import TTLCache, get_json, nasdaq_json, yahoo_symbol
from .yahoo_plus import option_chain

_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
_NASDAQ_SURPRISE = "https://api.nasdaq.com/api/company/{sym}/earnings-surprise"
_impl_cache = TTLCache(30 * 60)
_hist_cache = TTLCache(12 * 3600)


# ------------------------------------------------------------ price history --
def daily_closes(ticker: str, rng: str = "2y") -> list[tuple[str, float]]:
    data = get_json(_CHART.format(sym=yahoo_symbol(ticker)),
                    params={"range": rng, "interval": "1d"})
    try:
        res = data["chart"]["result"][0]
        ts = res["timestamp"]
        closes = res["indicators"]["quote"][0]["close"]
    except Exception:
        return []
    out = []
    for t, c in zip(ts, closes):
        if c is None:
            continue
        out.append((datetime.fromtimestamp(t, tz=timezone.utc).date().isoformat(), float(c)))
    return out


def window_move(closes: list[tuple[str, float]], report_day: str) -> float | None:
    """% move from the last close BEFORE report_day to the first close AFTER it."""
    before = [c for d, c in closes if d < report_day]
    after = [c for d, c in closes if d > report_day]
    if not before or not after:
        return None
    return round((after[0] / before[-1] - 1) * 100, 2)


# ---------------------------------------------------------------- implied ----
def straddle_from_chain(payload: Any) -> dict[str, Any] | None:
    """ATM straddle from one option-chain payload (pure, testable)."""
    try:
        res = payload["optionChain"]["result"][0]
        spot = float(res["quote"]["regularMarketPrice"])
        chain = res["options"][0]
    except Exception:
        return None
    calls = {c["strike"]: c for c in chain.get("calls") or [] if c.get("strike") is not None}
    puts = {p["strike"]: p for p in chain.get("puts") or [] if p.get("strike") is not None}
    strikes = sorted(set(calls) & set(puts), key=lambda k: abs(k - spot))
    if not strikes or spot <= 0:
        return None
    k = strikes[0]

    def mid(o):
        b, a = o.get("bid") or 0, o.get("ask") or 0
        return (b + a) / 2 if b > 0 and a > 0 else float(o.get("lastPrice") or 0)
    straddle = mid(calls[k]) + mid(puts[k])
    if straddle <= 0:
        return None
    return {"spot": spot, "strike": k, "straddle": round(straddle, 2),
            "implied_move_pct": round(straddle / spot * 100, 2),
            "expiry": datetime.fromtimestamp(chain.get("expirationDate", 0), tz=timezone.utc).date().isoformat()}


def implied_move(ticker: str, report_day: str, when: str = "") -> dict[str, Any] | None:
    key = f"{ticker}:{report_day}"
    hit = _impl_cache.get(key)
    if hit is not None:
        return hit or None
    base = option_chain(ticker)
    try:
        exps = base["optionChain"]["result"][0]["expirationDates"]
    except Exception:
        _impl_cache.put(key, {})
        return None
    rd = date.fromisoformat(report_day)
    # after-close reports trade the next session, so the expiry must be after that day
    need = rd + timedelta(days=1) if when == "AMC" else rd
    pick = next((e for e in sorted(exps)
                 if datetime.fromtimestamp(e, tz=timezone.utc).date() >= need), None)
    if pick is None:
        _impl_cache.put(key, {})
        return None
    res = straddle_from_chain(option_chain(ticker, pick))
    _impl_cache.put(key, res or {})
    return res


# ------------------------------------------------------------ past moves -----
def parse_surprises(payload: Any) -> list[dict[str, Any]]:
    try:
        rows = payload["data"]["earningsSurpriseTable"]["rows"]
    except Exception:
        return []
    out = []
    for r in rows or []:
        d = r.get("dateReported") or ""
        try:
            iso = datetime.strptime(d, "%m/%d/%Y").date().isoformat()
        except ValueError:
            continue

        def num(v):
            try:
                return float(str(v).replace("$", "").replace(",", ""))
            except Exception:
                return None
        out.append({"date": iso, "eps": num(r.get("eps")),
                    "eps_est": num(r.get("consensusForecast")),
                    "surprise_pct": num(r.get("percentageSurprise"))})
    return out


_surprise_cache = TTLCache(12 * 3600)


def surprises(ticker: str) -> list[dict[str, Any]]:
    """Reported vs expected EPS for the last few quarters (Nasdaq keeps about four)."""
    tk = ticker.upper()
    hit = _surprise_cache.get(tk)
    if hit is not None:
        return hit
    data = nasdaq_json(_NASDAQ_SURPRISE.format(sym=tk))
    rows = parse_surprises(data)
    return _surprise_cache.put(tk, rows) if data else rows


def past_moves(ticker: str) -> dict[str, Any]:
    tk = ticker.upper()
    hit = _hist_cache.get(tk)
    if hit is not None:
        return hit
    reports = surprises(tk)
    closes = daily_closes(tk, "2y") if reports else []
    moves = []
    for r in reports:
        m = window_move(closes, r["date"])
        if m is not None:
            moves.append({**r, "move_pct": m})
    abs_moves = [abs(m["move_pct"]) for m in moves]
    res = {"ticker": tk, "history": moves,
           "avg_abs_move": round(statistics.fmean(abs_moves), 2) if abs_moves else None,
           "max_abs_move": round(max(abs_moves), 2) if abs_moves else None}
    # an outage shouldn't be remembered for twelve hours as "no past reports"
    return _hist_cache.put(tk, res) if moves else res


# ------------------------------------------------------- snapshot + settle ---
def quotes_predate_report(report_day: str, when: str, now: datetime | None = None) -> bool:
    """Can today's option prices still be pre-report prices? Once options have
    traded after the news, the straddle has already collapsed, and saving it
    would overwrite the real pre-report implied move with a much smaller one.
    Unknown timing is treated like a before-open report."""
    et = to_et(now or datetime.now(timezone.utc))
    day = et.date().isoformat()
    if day != report_day:
        return day < report_day
    return when == "AMC" or et.time() < dtime(9, 30)


def snapshot(ticker: str, report_day: str, when: str, imp: dict | None,
             hist: dict | None) -> None:
    if not imp or not quotes_predate_report(report_day, when):
        return
    db.earnings_snapshot_upsert(ticker.upper(), report_day, when, imp.get("spot"),
                                imp.get("implied_move_pct"),
                                (hist or {}).get("avg_abs_move"))


def settle_due() -> int:
    """Fill in the actual move for snapshots whose report has passed."""
    n = 0
    today = date.today().isoformat()
    for s in db.earnings_unsettled(before=today):
        # need the first close *after* the report day to exist
        closes = daily_closes(s["ticker"], "3mo")
        m = window_move(closes, s["report_date"])
        if m is not None:
            db.earnings_settle(s["id"], m)
            n += 1
    return n


def enrich(rows: list[dict]) -> list[dict]:
    """Add implied / typical move to calendar rows (call from a thread pool)."""
    out = []
    for r in rows:
        tk, day, when = r["ticker"], r["date"], r.get("when", "")
        imp = implied_move(tk, day, when)
        hist = past_moves(tk)
        avg = hist.get("avg_abs_move")
        ratio = round(imp["implied_move_pct"] / avg, 2) if imp and avg else None
        snapshot(tk, day, when, imp, hist)
        out.append({"ticker": tk, "date": day, "when": when,
                    "implied_move_pct": imp.get("implied_move_pct") if imp else None,
                    "straddle": imp.get("straddle") if imp else None,
                    "expiry": imp.get("expiry") if imp else None,
                    "avg_abs_move": avg, "max_abs_move": hist.get("max_abs_move"),
                    "ratio": ratio,
                    "history": hist.get("history", [])[:8]})
    return out
