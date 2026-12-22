"""Earnings calendar — Nasdaq's public JSON, with Finnhub as an optional upgrade.

Earnings are the single biggest scheduled volatility event for a stock, so the
app flags any holding / watchlist name / top signal reporting within a week.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from ..config import CONFIG
from .http import TTLCache, get_json, nasdaq_json

_NASDAQ = "https://api.nasdaq.com/api/calendar/earnings"
_FINNHUB = "https://finnhub.io/api/v1/calendar/earnings"
_cache = TTLCache(3 * 3600)


def _money(v) -> float | None:
    try:
        s = str(v).replace("$", "").replace(",", "").strip()
        neg = s.startswith("(") and s.endswith(")")
        s = s.strip("()")
        return -float(s) if neg else float(s)
    except Exception:
        return None


def parse_nasdaq(payload: Any, day: str) -> list[dict[str, Any]]:
    rows = (((payload or {}).get("data") or {}).get("rows") or []) \
        if isinstance(payload, dict) else []
    out = []
    for r in rows:
        sym = (r.get("symbol") or "").upper().strip()
        if not sym:
            continue
        t = (r.get("time") or "").lower()
        out.append({
            "ticker": sym, "name": r.get("name") or "", "date": day,
            "when": "BMO" if "pre" in t else "AMC" if "after" in t else "",
            "eps_est": _money(r.get("epsForecast")),
            "num_ests": r.get("noOfEsts"),
            "market_cap": _money(r.get("marketCap")),
            "last_year_eps": _money(r.get("lastYearEPS")),
        })
    return out


def _nasdaq_day(day: str) -> list[dict] | None:
    data = nasdaq_json(_NASDAQ, {"date": day})
    return None if data is None else parse_nasdaq(data, day)


def _finnhub_range(start: str, end: str) -> list[dict]:
    key = CONFIG["keys"].get("finnhub")
    if not key:
        return []
    data = get_json(_FINNHUB, params={"from": start, "to": end, "token": key})
    out = []
    for r in (data or {}).get("earningsCalendar", []) if isinstance(data, dict) else []:
        hour = (r.get("hour") or "").lower()
        out.append({"ticker": (r.get("symbol") or "").upper(), "name": "",
                    "date": r.get("date"), "when": {"bmo": "BMO", "amc": "AMC"}.get(hour, ""),
                    "eps_est": r.get("epsEstimate"), "eps_actual": r.get("epsActual"),
                    "rev_est": r.get("revenueEstimate"), "market_cap": None})
    return out


def upcoming(days: int = 7) -> list[dict[str, Any]]:
    hit = _cache.get(f"up{days}")
    if hit is not None:
        return hit
    start = date.today()
    end = start + timedelta(days=days)
    rows = _finnhub_range(start.isoformat(), end.isoformat())
    whole = True               # a week with a day missing is shown but not kept
    if not rows:
        # one request per weekday, all at once (was 10 back-to-back requests)
        wk = [(start + timedelta(days=i)).isoformat() for i in range(days + 1)
              if (start + timedelta(days=i)).weekday() < 5]
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=6) as pool:
            for chunk in pool.map(_nasdaq_day, wk):
                whole = whole and chunk is not None
                rows.extend(chunk or [])
    rows.sort(key=lambda r: (r.get("date") or "", -(r.get("market_cap") or 0)))
    return _cache.put(f"up{days}", rows) if rows and whole else rows
