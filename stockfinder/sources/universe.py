"""Ticker universe — expand beyond the hardcoded seed list.

The seed list in nlp/tickers.py covers ~360 well-known names. Anything outside
it is invisible unless someone writes it as a cashtag, which quietly caps how
much a scan can ever find. The SEC publishes the full list of registered company
tickers as a single free JSON file (no key, no rate limit worth worrying about),
which takes the universe to ~10,000 symbols.

Cached to disk so this is one request, once — not once per scan.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from ..config import DATA_DIR

_SEC_URL = "https://www.sec.gov/files/company_tickers.json"
_CACHE = DATA_DIR / "sec_tickers.json"
_MAX_AGE_DAYS = 30

# Symbols that are real tickers but far too collision-prone to auto-match as a
# bare word. They still work when written as a cashtag ($A, $IT, $ALL).
_TOO_AMBIGUOUS = {
    "A", "I", "IT", "ALL", "ARE", "FOR", "NOW", "ONE", "OUT", "SEE", "TWO",
    "WHO", "BIG", "NEW", "OLD", "CAN", "HAS", "HAD", "GET", "GOT", "HOW", "WHY",
    "YES", "NO", "OK", "SO", "OR", "BE", "AM", "PM", "ON", "AT", "BY", "DO",
    "GO", "UP", "US", "WE", "AN", "AS", "IF", "IN", "IS", "OF", "TO", "IM",
    "EV", "AI", "OG", "VS", "PER", "CEO", "CFO", "IPO", "ETF", "USA", "EU",
    "GDP", "CPI", "FED", "SEC", "IRS", "LOL", "RIP", "GG", "DD", "TA", "PT",
    "EPS", "PE", "IV", "OI", "ATH", "ATM", "ITM", "OTM", "FD", "ER", "AH",
    "TV", "PC", "IP", "ID", "HR", "PR", "QA", "RE", "SO", "TIL", "AMA", "MAY",
    "JUNE", "JULY", "REAL", "OPEN", "LOVE", "HOPE", "CARS", "FUN", "PLAY",
    "WORK", "LIFE", "CASH", "GOOD", "BEST", "FAST", "SAFE", "TRUE", "WELL",
}


def _fresh(path: Path) -> bool:
    if not path.exists():
        return False
    age_days = (time.time() - path.stat().st_mtime) / 86400
    return age_days < _MAX_AGE_DAYS


def load(force_refresh: bool = False) -> set[str]:
    """Return the SEC ticker universe, downloading it if the cache is stale."""
    if not force_refresh and _fresh(_CACHE):
        try:
            return set(json.loads(_CACHE.read_text()))
        except Exception:
            pass
    try:
        import requests
        # The SEC asks for a descriptive User-Agent identifying the caller.
        r = requests.get(_SEC_URL, timeout=20, headers={
            "User-Agent": "StockFinder personal research tool (contact via github)"})
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        raw = r.json()
        symbols = set()
        for entry in raw.values():
            sym = (entry.get("ticker") or "").strip().upper()
            # Skip junk, over-long symbols and words too ambiguous to bare-match
            if sym and 1 <= len(sym) <= 5 and sym.isalpha() and sym not in _TOO_AMBIGUOUS:
                symbols.add(sym)
        if symbols:
            _CACHE.write_text(json.dumps(sorted(symbols)))
        return symbols
    except Exception:
        # Offline / blocked: fall back to whatever we cached previously.
        if _CACHE.exists():
            try:
                return set(json.loads(_CACHE.read_text()))
            except Exception:
                pass
        return set()


def ensure_loaded() -> int:
    """Merge the SEC universe into the extractor's known-ticker set."""
    from ..nlp.tickers import known_tickers, save_universe
    symbols = load()
    if symbols:
        save_universe(symbols)
    return len(known_tickers())
