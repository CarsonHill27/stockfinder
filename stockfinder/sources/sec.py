"""SEC EDGAR — insider trades (Form 4) and recent filings, straight from the source.

Free, no key. The SEC only asks for a descriptive User-Agent with a contact
address (set `extras.sec_contact` in Settings) and ≤10 requests/second.

Form 4 matters because insiders *selling* is noise (taxes, diversification,
pre-planned 10b5-1 sales) but insiders *buying on the open market* (code "P")
with their own cash is one of the few retail-visible signals with a decent
research record. We parse the raw Form 4 XML for exactly that.
"""
from __future__ import annotations

import json
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any

import requests

from ..config import CONFIG, DATA_DIR
from .http import TTLCache

_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
_SUBS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
_ARCHIVE = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}"
_CIK_CACHE = DATA_DIR / "sec_cik.json"
_cache = TTLCache(6 * 3600)
_rate_lock = threading.Lock()
_last_call = [0.0]


def _ua() -> dict:
    return {"User-Agent": CONFIG["extras"].get("sec_contact")
            or "StockFinder personal research tool admin@example.com",
            "Accept-Encoding": "gzip, deflate"}


def _get(url: str, as_json: bool = True):
    # simple global throttle: ~8 req/s keeps us comfortably under the SEC's 10
    with _rate_lock:
        wait = 0.125 - (time.time() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
    try:
        r = requests.get(url, headers=_ua(), timeout=15)
        if r.status_code != 200:
            return None
        return r.json() if as_json else r.text
    except Exception:
        return None


def cik_map() -> dict[str, int]:
    if _CIK_CACHE.exists() and time.time() - _CIK_CACHE.stat().st_mtime < 30 * 86400:
        try:
            return json.loads(_CIK_CACHE.read_text())
        except Exception:
            pass
    raw = _get(_TICKERS_URL)
    if not isinstance(raw, dict):
        try:
            return json.loads(_CIK_CACHE.read_text())
        except Exception:
            return {}
    m = {str(v.get("ticker", "")).upper(): int(v.get("cik_str"))
         for v in raw.values() if v.get("ticker") and v.get("cik_str")}
    try:
        _CIK_CACHE.write_text(json.dumps(m))
    except Exception:
        pass
    return m


# ------------------------------------------------------------- Form 4 XML ----
def parse_form4(xml_text: str) -> list[dict[str, Any]]:
    """Open-market buys/sells from one Form 4. Pure function (testable)."""
    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return []

    def t(node, path):
        el = node.find(path)
        return (el.text or "").strip() if el is not None and el.text else ""

    owner = t(root, "reportingOwner/reportingOwnerId/rptOwnerName")
    rel = root.find("reportingOwner/reportingOwnerRelationship")
    role = ""
    if rel is not None:
        if t(rel, "officerTitle"):
            role = t(rel, "officerTitle")
        elif t(rel, "isDirector") in ("1", "true"):
            role = "Director"
        elif t(rel, "isTenPercentOwner") in ("1", "true"):
            role = "10% Owner"
        elif t(rel, "isOfficer") in ("1", "true"):
            role = "Officer"
    sym = t(root, "issuer/issuerTradingSymbol").upper()
    out = []
    for tx in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        code = t(tx, "transactionCoding/transactionCode")
        if code not in ("P", "S"):
            continue  # grants, exercises, gifts, tax withholding: not conviction
        try:
            shares = float(t(tx, "transactionAmounts/transactionShares/value") or 0)
            price = float(t(tx, "transactionAmounts/transactionPricePerShare/value") or 0)
        except ValueError:
            continue
        out.append({
            "ticker": sym, "who": owner.title(), "role": role,
            "side": "buy" if code == "P" else "sell",
            "shares": shares, "price": price,
            "amount_usd": round(shares * price, 2),
            "date": t(tx, "transactionDate/value"),
            "source": "sec",
        })
    return out


def insider_activity(ticker: str, days: int = 45, max_filings: int = 8) -> dict[str, Any]:
    tk = ticker.upper()
    hit = _cache.get(tk)
    if hit is not None:
        return hit
    cik = cik_map().get(tk)
    if not cik:
        return _cache.put(tk, {"ticker": tk, "trades": [], "filings": []})
    subs = _get(_SUBS_URL.format(cik=cik))
    recent = ((subs or {}).get("filings") or {}).get("recent") or {}
    forms = recent.get("form") or []
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    filings, form4 = [], []
    for i, form in enumerate(forms):
        fdate = (recent.get("filingDate") or [""])[i] if i < len(recent.get("filingDate", [])) else ""
        if fdate < cutoff:
            break  # newest first
        acc = recent["accessionNumber"][i]
        doc = recent["primaryDocument"][i]
        if form in ("8-K", "10-Q", "10-K", "S-1", "S-3", "424B5", "SC 13D", "SC 13G",
                    "13D", "13G", "6-K"):
            filings.append({"form": form, "date": fdate,
                            "desc": (recent.get("primaryDocDescription") or [""] * (i + 1))[i],
                            "url": _ARCHIVE.format(cik=cik, acc=acc.replace("-", ""), doc=doc)})
        if form == "4" and len(form4) < max_filings:
            # primaryDocument points at the XSL-rendered view; raw XML is the basename
            form4.append(_ARCHIVE.format(cik=cik, acc=acc.replace("-", ""),
                                         doc=doc.split("/")[-1]))
    trades: list[dict] = []
    for url in form4:
        xml = _get(url, as_json=False)
        if xml:
            for tr in parse_form4(xml):
                tr["url"] = url
                tr["ticker"] = tr["ticker"] or tk
                trades.append(tr)
    res = {"ticker": tk, "trades": trades, "filings": filings[:12],
           "dilution_risk": any(f["form"] in ("S-1", "S-3", "424B5") for f in filings)}
    return _cache.put(tk, res)


def insider_bulk(tickers: list[str], workers: int = 3) -> dict[str, dict]:
    if not tickers:
        return {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return dict(zip([t.upper() for t in tickers], pool.map(insider_activity, tickers)))
