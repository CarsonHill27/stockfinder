"""Yahoo extras that need the crumb: fundamentals and option chains.

* **Fundamentals** (quoteSummary): short % of float, float, market cap, analyst
  target + recommendation, next earnings date. This finally feeds the degen
  risk model the float / market-cap numbers it was designed around — in v1
  those were always None unless you installed yfinance.
* **Options flow** (v7 options): per-contract volume vs open interest on the
  nearest expiries. Volume ≫ OI means *new* positioning today, which is the
  classic "unusual options activity" tell. We summarise to a call/put skew.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .http import TTLCache, yahoo, yahoo_symbol

_QS = "https://query2.finance.yahoo.com/v10/finance/quoteSummary/{sym}"
_OPT = "https://query2.finance.yahoo.com/v7/finance/options/{sym}"
_fund_cache = TTLCache(6 * 3600)
_opt_cache = TTLCache(20 * 60)
_chain_cache = TTLCache(10 * 60)


def _raw(d: Any):
    if isinstance(d, dict):
        return d.get("raw", d.get("fmt"))
    return d


# ------------------------------------------------------------ fundamentals ---
def parse_summary(payload: Any) -> dict[str, Any]:
    try:
        res = payload["quoteSummary"]["result"][0]
    except Exception:
        return {}
    ks = res.get("defaultKeyStatistics") or {}
    fd = res.get("financialData") or {}
    pr = res.get("price") or {}
    sd = res.get("summaryDetail") or {}
    ce = (res.get("calendarEvents") or {}).get("earnings") or {}
    edates = ce.get("earningsDate") or []
    short_pct = _raw(ks.get("shortPercentOfFloat"))
    out = {
        "name": pr.get("shortName") or pr.get("longName"),
        "market_cap": _raw(pr.get("marketCap")) or _raw(sd.get("marketCap")),
        "shares_float": _raw(ks.get("floatShares")),
        "short_pct_float": round(short_pct * 100, 2) if isinstance(short_pct, (int, float)) else None,
        "short_ratio": _raw(ks.get("shortRatio")),
        "beta": _raw(ks.get("beta")) or _raw(sd.get("beta")),
        "pe": _raw(sd.get("trailingPE")),
        "forward_pe": _raw(sd.get("forwardPE")) or _raw(ks.get("forwardPE")),
        "target_mean": _raw(fd.get("targetMeanPrice")),
        "target_high": _raw(fd.get("targetHighPrice")),
        "target_low": _raw(fd.get("targetLowPrice")),
        "rec_mean": _raw(fd.get("recommendationMean")),   # 1 strong buy … 5 sell
        "rec_key": fd.get("recommendationKey"),
        "analysts": _raw(fd.get("numberOfAnalystOpinions")),
        "earnings_date": _raw(edates[0]) if edates else None,
        "sector": (res.get("assetProfile") or {}).get("sector"),
        "industry": (res.get("assetProfile") or {}).get("industry"),
    }
    return {k: v for k, v in out.items() if v is not None}


def fundamentals(ticker: str) -> dict[str, Any]:
    key = ticker.upper()
    hit = _fund_cache.get(key)
    if hit is not None:
        return hit
    data = yahoo.get(_QS.format(sym=yahoo_symbol(key)), params={
        "modules": "defaultKeyStatistics,financialData,price,summaryDetail,"
                   "calendarEvents,assetProfile"})
    return _fund_cache.put(key, parse_summary(data))


def fundamentals_bulk(tickers: list[str], workers: int = 6) -> dict[str, dict]:
    if not tickers:
        return {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return dict(zip([t.upper() for t in tickers], pool.map(fundamentals, tickers)))


# ----------------------------------------------------------------- options ---
def option_chain(ticker: str, expiry_ts: int | None = None) -> dict | None:
    """Raw v7 chain for one expiry (the nearest when none is given). Shared by the
    flow summary, the implied-move tracker and the options lab, so a ticker's
    chain is downloaded once. Failures aren't cached."""
    sym = ticker.upper().replace(".", "-")
    key = f"{sym}:{expiry_ts or ''}"
    hit = _chain_cache.get(key)
    if hit is not None:
        return hit
    data = yahoo.get(_OPT.format(sym=sym), params={"date": int(expiry_ts)} if expiry_ts else None)
    return _chain_cache.put(key, data) if data else None


def summarise_chain(payload: Any, max_expiries: int = 1) -> dict[str, Any]:
    """Collapse an option chain into flow stats. Pure function (testable)."""
    try:
        res = payload["optionChain"]["result"][0]
    except Exception:
        return {}
    spot = (res.get("quote") or {}).get("regularMarketPrice")
    call_vol = put_vol = call_oi = put_oi = 0
    unusual: list[dict] = []
    for chain in (res.get("options") or [])[:max_expiries]:
        exp = chain.get("expirationDate")
        for side, rows in (("call", chain.get("calls") or []),
                           ("put", chain.get("puts") or [])):
            for c in rows:
                vol = int(c.get("volume") or 0)
                oi = int(c.get("openInterest") or 0)
                if side == "call":
                    call_vol += vol; call_oi += oi
                else:
                    put_vol += vol; put_oi += oi
                # "unusual": real size, and today's volume dwarfs open interest
                if vol >= 500 and vol >= 3 * max(oi, 1):
                    unusual.append({
                        "side": side, "strike": c.get("strike"), "expiry": exp,
                        "volume": vol, "open_interest": oi,
                        "vol_oi": round(vol / max(oi, 1), 1),
                        "last": c.get("lastPrice"),
                        "iv": round((c.get("impliedVolatility") or 0) * 100, 1),
                        "premium": round(vol * float(c.get("lastPrice") or 0) * 100),
                    })
    unusual.sort(key=lambda u: u["premium"], reverse=True)
    total = call_vol + put_vol
    cp = round(call_vol / put_vol, 2) if put_vol else (None if not call_vol else 99.0)
    ucall = sum(u["premium"] for u in unusual if u["side"] == "call")
    uput = sum(u["premium"] for u in unusual if u["side"] == "put")
    # -1 (all put flow) … +1 (all call flow); blends overall skew with unusual flow
    skew = 0.0
    if total:
        skew = (call_vol - put_vol) / total
    if ucall + uput:
        skew = 0.5 * skew + 0.5 * ((ucall - uput) / (ucall + uput))
    return {"spot": spot, "call_volume": call_vol, "put_volume": put_vol,
            "call_oi": call_oi, "put_oi": put_oi, "call_put_ratio": cp,
            "unusual": unusual[:8], "unusual_count": len(unusual),
            "unusual_call_premium": ucall, "unusual_put_premium": uput,
            "flow_skew": round(skew, 3)}


def options_flow(ticker: str) -> dict[str, Any]:
    key = ticker.upper()
    hit = _opt_cache.get(key)
    if hit is not None:
        return hit
    return _opt_cache.put(key, summarise_chain(option_chain(key)))


def options_flow_bulk(tickers: list[str], workers: int = 5) -> dict[str, dict]:
    if not tickers:
        return {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return dict(zip([t.upper() for t in tickers], pool.map(options_flow, tickers)))
