"""Company fundamentals for the quality layer (Investor score).

Pulls Yahoo's quoteSummary through the shared crumb session in `http.yahoo`
(same plumbing as `yahoo_plus.fundamentals`) but asks for the modules that
describe the *business* rather than the trade: margins, growth, debt, cash
flow and valuation multiples.

Units returned by `parse_quality` (all plain floats, never Yahoo's {raw, fmt}):

* margins / growth / ROE / FCF margin / FCF yield → **fractions** (0.25 = 25%)
* debt_to_equity → a **ratio** (1.5 = debt is 1.5× equity). Yahoo reports this
  one in percent (150.0), so it is divided by 100 here.
* money (free_cash_flow, revenue, market_cap, avg_dollar_volume …) → dollars
* multiples (pe, forward_pe, price_to_sales, peg) → plain ratios

Missing fields are simply absent — the scorer treats "absent" as "unknown",
never as "bad".
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any, Callable

from .http import TTLCache, yahoo, yahoo_symbol

_QS = "https://query2.finance.yahoo.com/v10/finance/quoteSummary/{sym}"
MODULES = "financialData,defaultKeyStatistics,summaryDetail,price,assetProfile"
TTL = 12 * 3600
_cache = TTLCache(TTL)


def _raw(d: Any):
    """Yahoo wraps numbers as {"raw": 1.2, "fmt": "1.2"}; empty dicts mean n/a."""
    if isinstance(d, dict):
        d = d.get("raw")
    if isinstance(d, bool):
        return None
    if isinstance(d, (int, float)):
        return float(d)
    return None


def _first(*vals):
    for v in vals:
        if v is not None:
            return v
    return None


def parse_quality(payload: Any) -> dict[str, Any]:
    """quoteSummary JSON → flat fundamentals dict. Pure; never raises."""
    try:
        res = payload["quoteSummary"]["result"][0]
        if not isinstance(res, dict):
            return {}
    except Exception:
        return {}
    fd = res.get("financialData") or {}
    ks = res.get("defaultKeyStatistics") or {}
    sd = res.get("summaryDetail") or {}
    pr = res.get("price") or {}
    ap = res.get("assetProfile") or {}

    price = _first(_raw(fd.get("currentPrice")), _raw(pr.get("regularMarketPrice")))
    mcap = _first(_raw(pr.get("marketCap")), _raw(sd.get("marketCap")))
    revenue = _raw(fd.get("totalRevenue"))
    fcf = _raw(fd.get("freeCashflow"))
    de = _raw(fd.get("debtToEquity"))
    avg_vol = _first(_raw(sd.get("averageVolume")), _raw(pr.get("averageDailyVolume3Month")),
                     _raw(sd.get("averageVolume10days")))
    out: dict[str, Any] = {
        "name": pr.get("shortName") or pr.get("longName"),
        "quote_type": pr.get("quoteType"),
        "sector": ap.get("sector"),
        "industry": ap.get("industry"),
        "price": price,
        "market_cap": mcap,
        "profit_margin": _first(_raw(fd.get("profitMargins")), _raw(ks.get("profitMargins"))),
        "operating_margin": _raw(fd.get("operatingMargins")),
        "gross_margin": _raw(fd.get("grossMargins")),
        "roe": _raw(fd.get("returnOnEquity")),
        "revenue_growth": _raw(fd.get("revenueGrowth")),
        "earnings_growth": _first(_raw(fd.get("earningsGrowth")),
                                  _raw(ks.get("earningsQuarterlyGrowth"))),
        "debt_to_equity": round(de / 100.0, 3) if de is not None else None,
        "current_ratio": _raw(fd.get("currentRatio")),
        "total_cash": _raw(fd.get("totalCash")),
        "total_debt": _raw(fd.get("totalDebt")),
        "revenue": revenue,
        "free_cash_flow": fcf,
        "operating_cash_flow": _raw(fd.get("operatingCashflow")),
        "pe": _raw(sd.get("trailingPE")),
        "forward_pe": _first(_raw(sd.get("forwardPE")), _raw(ks.get("forwardPE"))),
        "price_to_sales": _raw(sd.get("priceToSalesTrailing12Months")),
        "peg": _first(_raw(ks.get("pegRatio")), _raw(ks.get("trailingPegRatio"))),
        "trailing_eps": _raw(ks.get("trailingEps")),
        "beta": _first(_raw(sd.get("beta")), _raw(ks.get("beta"))),
        "avg_volume": avg_vol,
    }
    if fcf is not None and revenue:
        out["fcf_margin"] = round(fcf / revenue, 4)
    if fcf is not None and mcap:
        out["fcf_yield"] = round(fcf / mcap, 4)
    if avg_vol is not None and price:
        out["avg_dollar_volume"] = round(avg_vol * price, 0)
    return {k: v for k, v in out.items() if v is not None}


def fetch(ticker: str, getter: Callable | None = None) -> dict[str, Any]:
    """One ticker's fundamentals (12h cache). {} when Yahoo has nothing; never raises."""
    key = (ticker or "").upper().strip()
    if not key:
        return {}
    hit = _cache.get(key)
    if hit is not None:
        return hit
    try:
        data = (getter or yahoo.get)(_QS.format(sym=yahoo_symbol(key)), params={"modules": MODULES})
        parsed = parse_quality(data) if data else {}
    except Exception:
        parsed = {}
    if parsed:            # don't cache failures for 12h — a blip shouldn't stick
        _cache.put(key, parsed)
    return parsed


def cached(ticker: str) -> dict[str, Any] | None:
    return _cache.get((ticker or "").upper())


def fetch_bulk(tickers: list[str], workers: int = 8, budget_s: float = 25.0,
               fetch_fn: Callable[[str], dict] | None = None) -> dict[str, dict]:
    """Fetch many tickers in parallel; whatever isn't back within `budget_s`
    is left out so a slow Yahoo doesn't stall the scan. Never raises."""
    fn = fetch_fn or fetch
    tks = list(dict.fromkeys(t.upper() for t in tickers if t))
    out: dict[str, dict] = {}
    todo = []
    for t in tks:
        hit = _cache.get(t) if fetch_fn is None else None
        if hit is not None:
            out[t] = hit
        else:
            todo.append(t)
    if not todo:
        return out
    pool = ThreadPoolExecutor(max_workers=max(1, workers))
    try:
        futs = {pool.submit(fn, t): t for t in todo}
        done, _ = wait(futs, timeout=budget_s)
        for f in done:
            try:
                v = f.result()
            except Exception:
                v = {}
            if v:
                out[futs[f]] = v
    except Exception:
        pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return out


def clear_cache() -> None:
    _cache.clear()


__all__ = ["parse_quality", "fetch", "fetch_bulk", "cached", "clear_cache", "TTL"]
