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
import re
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Any

import requests

from .. import db
from ..config import CONFIG, DATA_DIR
from ..engine.market_calendar import to_et
from .http import TTLCache

_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
_SUBS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
_ARCHIVE = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}"
_CIK_CACHE = DATA_DIR / "sec_cik.json"
_cache = TTLCache(6 * 3600)
_forms = TTLCache(24 * 3600)          # a filed Form 4 never changes
_rate_lock = threading.Lock()
_last_call = [0.0]


def sec_symbol(ticker: str) -> str:
    """EDGAR lists share classes with a hyphen (BRK-B)."""
    return ticker.upper().replace(".", "-")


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


_cik_lock = threading.Lock()
_ciks: tuple[float, dict[str, int]] = (0.0, {})


def cik_map() -> dict[str, int]:
    """Ticker → CIK. Read once a day; the lock keeps parallel lookups from each downloading it.
    A failure is remembered for a minute, so they don't each wait on it either."""
    global _ciks
    with _cik_lock:
        if time.time() - _ciks[0] > (86400 if _ciks[1] else 60):
            found = _load_ciks()
            _ciks = (time.time(), found)
        return _ciks[1]


def _load_ciks() -> dict[str, int]:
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
_PLAN = re.compile(r"10b5-?1", re.I)
_NOT_PLAN = re.compile(r"\bnot\b[^.]{0,80}10b5-?1", re.I)


def parse_form4(xml_text: str) -> list[dict[str, Any]]:
    """Open-market buys/sells from one Form 4. Pure function (testable).

    Besides the trade itself: shares owned afterwards, the % change in that
    stake, whether the filing says it was a pre-arranged 10b5-1 plan (None when
    the filing doesn't say; the checkbox only exists since 2023), and whether
    the same filing also exercised options."""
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
    yes, no = ("1", "true"), ("0", "false")
    box = t(root, "aff10b5One").lower()
    notes = {n.get("id"): " ".join(n.itertext()) for n in root.findall("footnotes/footnote")}
    exercised = any(t(x, "transactionCoding/transactionCode") == "M"
                    for table in ("nonDerivativeTable/nonDerivativeTransaction",
                                  "derivativeTable/derivativeTransaction") for x in root.findall(table))

    def planned(tx) -> bool | None:
        # the checkbox covers the whole form; a footnote on the trade itself is more specific
        cited = " ".join(notes.get(f.get("id")) or "" for f in tx.iter("footnoteId"))
        if box not in no and _PLAN.search(cited) and not _NOT_PLAN.search(cited):
            return True
        return True if box in yes else False if box in no else None

    def owned(tx) -> float | None:
        try:
            return float(t(tx, "postTransactionAmounts/sharesOwnedFollowingTransaction/value"))
        except ValueError:
            return None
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
        after = owned(tx)
        before = None if after is None else after - shares if code == "P" else after + shares
        out.append({
            "ticker": sym, "who": owner.title(), "role": role,
            "side": "buy" if code == "P" else "sell",
            "shares": shares, "price": price,
            "amount_usd": round(shares * price, 2),
            "date": t(tx, "transactionDate/value"),
            "source": "sec",
            "owned_after": after,
            # no percentage for a first purchase: there was no stake to grow
            "stake_change_pct": round((1 if code == "P" else -1) * shares / before * 100, 2)
            if before and before > 0 else None,
            "new_position": bool(code == "P" and before is not None and abs(before) < 1),
            "ownership": {"D": "direct", "I": "indirect"}.get(
                t(tx, "ownershipNature/directOrIndirectOwnership/value")),
            "plan_10b5_1": planned(tx), "with_exercise": exercised and code == "S",
        })
    return out


FORM_VERSION = 1       # raise it when parse_form4 changes, so stored filings are read again


def _form4(url: str, may_fetch: bool) -> list[dict] | None:
    """One filing's trades. Filings never change, so they're kept in the database:
    EDGAR allows about 8 requests a second, which made this the slowest part of the
    first scan after every launch. None when it couldn't be read."""
    parsed = _forms.get(url)
    if parsed is None:
        parsed = db.sec_form_get(url, FORM_VERSION)
        if parsed is None:
            xml = _get(url, as_json=False) if may_fetch else None
            if not xml:
                return None
            parsed = parse_form4(xml)
            if "<ownershipDocument" in xml:          # not an error page served as 200
                db.sec_form_put(url, FORM_VERSION, parsed)
        _forms.put(url, parsed)
    return parsed


def insider_activity(ticker: str, days: int = 45, max_filings: int = 8,
                     max_seconds: float = 60) -> dict[str, Any]:
    """Recent Form 4 trades and filings. `incomplete` means EDGAR failed or ran out
    of time partway; that answer isn't cached, but filings already read are."""
    tk = ticker.upper()
    # a longer look-back (the per-company insider record) is cached separately
    key = tk if (days, max_filings) == (45, 8) else f"{tk}:{days}:{max_filings}"
    hit = _cache.get(key)
    if hit is not None:
        return hit
    ciks, stop = cik_map(), time.time() + max_seconds
    cik = ciks.get(sec_symbol(tk))
    if not ciks:
        return {"ticker": tk, "trades": [], "filings": [], "incomplete": True}
    if not cik:
        return _cache.put(key, {"ticker": tk, "trades": [], "filings": []})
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
            form4.append((_ARCHIVE.format(cik=cik, acc=acc.replace("-", ""),
                                          doc=doc.split("/")[-1]), fdate))
    trades: list[dict] = []
    incomplete = not subs
    for url, fdate in form4:
        parsed = _form4(url, time.time() < stop)
        if parsed is None:
            incomplete = True
            continue
        trades += [{**tr, "url": url, "disclosed": fdate, "ticker": tr["ticker"] or tk} for tr in parsed]
    res = {"ticker": tk, "trades": trades, "filings": filings[:12],
           "dilution_risk": any(f["form"] in ("S-1", "S-3", "424B5") for f in filings), "incomplete": incomplete}
    # an outage shouldn't be remembered for six hours as "no insider trades"
    return res if incomplete else _cache.put(key, res)


def parse_report_dates(subs: Any) -> list[dict[str, str]]:
    """Earnings releases from an EDGAR submissions file: 8-Ks that list item 2.02
    ("Results of Operations"). The acceptance time (UTC) says whether the
    release came before the open or after the close; mid-session or missing
    times are left blank instead of guessed."""
    recent = ((subs or {}).get("filings") or {}).get("recent") or {} if isinstance(subs, dict) else {}
    forms, items = recent.get("form") or [], recent.get("items") or []
    accepted, filed = recent.get("acceptanceDateTime") or [], recent.get("filingDate") or []
    out: list[dict[str, str]] = []
    for i, form in enumerate(forms):
        if form != "8-K" or i >= len(items) or "2.02" not in str(items[i]):
            continue
        day, when = filed[i] if i < len(filed) else "", ""
        try:
            et = to_et(datetime.fromisoformat(str(accepted[i]).replace("Z", "+00:00")))
            hm = (et.hour, et.minute)
            if hm < (9, 30):
                day, when = et.date().isoformat(), "BMO"
            elif hm >= (16, 0):
                day, when = et.date().isoformat(), "AMC"
        except (ValueError, IndexError, TypeError):
            pass
        if day:
            out.append({"date": day, "when": when})
    return out


def report_dates(ticker: str) -> list[dict[str, str]]:
    """Past earnings-release dates, newest first ([] when EDGAR has nothing)."""
    key = "reports:" + ticker.upper()
    hit = _cache.get(key)
    if hit is not None:
        return hit
    cik = cik_map().get(sec_symbol(ticker))
    subs = _get(_SUBS_URL.format(cik=cik)) if cik else None
    out = parse_report_dates(subs)
    return _cache.put(key, out) if subs else out


def insider_bulk(tickers: list[str], workers: int = 3) -> dict[str, dict]:
    if not tickers:
        return {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return dict(zip([t.upper() for t in tickers], pool.map(insider_activity, tickers)))
