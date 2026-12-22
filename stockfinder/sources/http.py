"""Shared HTTP plumbing: browser-ish headers, a tiny TTL cache, and Yahoo's crumb.

Most free finance endpoints answer a plain `requests.get` only if the request
looks like it came from a browser. A few (Yahoo's quoteSummary and options
chains) also want a "crumb" — a CSRF-style token tied to a cookie. We fetch that
pair once, keep it on a shared Session, and refresh it when Yahoo rejects it.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Any
from urllib.parse import urlsplit

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
BROWSER_HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
}


# ----------------------------------------------------------------- caching ---
def yahoo_symbol(ticker: str) -> str:
    """Yahoo writes share classes with a hyphen: BRK.B is BRK-B. Exchange suffixes
    (SHOP.TO, VOD.L, DX-Y.NYB) keep their dot."""
    return re.sub(r"^([A-Z]{1,5})\.([A-C])$", r"\1-\2", ticker.upper())


class TTLCache:
    """Thread-safe dict with per-entry expiry. Good enough for one process."""

    def __init__(self, ttl: float):
        self.ttl = ttl
        self._d: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: str):
        with self._lock:
            hit = self._d.get(key)
            if hit and time.time() - hit[0] < self.ttl:
                return hit[1]
        return None

    def put(self, key: str, value: Any) -> Any:
        with self._lock:
            self._d[key] = (time.time(), value)
        return value

    def clear(self) -> None:
        with self._lock:
            self._d.clear()


class HostGate:
    """Skips a host that keeps timing out.

    A site that accepts the connection and never answers costs the full timeout on
    every call, and a page can make dozens. After `limit` timeouts in a row the host
    is left alone for `rest` seconds, then tried again. Any answer resets the count.
    Requests in flight together count once, so one slow moment isn't an outage."""

    def __init__(self, limit: int = 2, rest: float = 600):
        self.limit, self.rest = limit, rest
        self._d: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    def is_open(self, url: str) -> bool:
        with self._lock:
            n, at = self._d.get(urlsplit(url).netloc, (0, 0.0))
        return n < self.limit or time.time() - at >= self.rest

    def timed_out(self, url: str, started: float) -> None:
        host = urlsplit(url).netloc
        with self._lock:
            n, at = self._d.get(host, (0, 0.0))
            if started >= at:
                self._d[host] = (n + 1, time.time())

    def answered(self, url: str) -> None:
        with self._lock:
            self._d.pop(urlsplit(url).netloc, None)

    def clear(self) -> None:
        with self._lock:
            self._d.clear()


# For sources a page can do without (Nasdaq, news feeds). Yahoo prices stay out of
# it: everything needs them, so a short network blip shouldn't switch them off.
slow_hosts = HostGate()
OPTIONAL_TIMEOUT = 8


def get_optional(url: str, **kw):
    """`requests.get` for an optional source: None when it times out or is resting."""
    if not slow_hosts.is_open(url):
        return None
    started = time.time()
    try:
        r = requests.get(url, timeout=OPTIONAL_TIMEOUT, **kw)
    except requests.Timeout:
        slow_hosts.timed_out(url, started)
        return None
    slow_hosts.answered(url)
    return r


def nasdaq_json(url: str, params: dict | None = None):
    """GET from Nasdaq's public API → parsed JSON, or None on any failure."""
    try:
        r = get_optional(url, params=params or {}, headers={
            **BROWSER_HEADERS, "Origin": "https://www.nasdaq.com", "Referer": "https://www.nasdaq.com/"})
        return r.json() if r is not None and r.status_code == 200 else None
    except Exception:
        return None


def get_json(url: str, params: dict | None = None, headers: dict | None = None,
             timeout: float = 15, session: requests.Session | None = None):
    """GET → parsed JSON, or None on any failure (never raises)."""
    try:
        h = dict(BROWSER_HEADERS)
        h.update(headers or {})
        r = (session or requests).get(url, params=params or {}, headers=h,
                                      timeout=timeout)
        if r.status_code != 200:
            return None
        return r.json()
    except Exception:
        return None


# ------------------------------------------------------------- yahoo crumb ---
class _YahooSession:
    def __init__(self) -> None:
        self.s = requests.Session()
        self.s.headers.update(BROWSER_HEADERS)
        self.crumb: str | None = None
        self.fetched = 0.0
        self.lock = threading.Lock()

    def _refresh(self) -> None:
        # fc.yahoo.com sets the A3 cookie (it 404s, that's expected), then the
        # crumb endpoint hands back a token bound to that cookie.
        try:
            self.s.get("https://fc.yahoo.com", timeout=10, allow_redirects=True)
        except Exception:
            pass
        try:
            r = self.s.get("https://query1.finance.yahoo.com/v1/test/getcrumb",
                           timeout=10)
            txt = (r.text or "").strip()
            self.crumb = txt if r.status_code == 200 and txt and "<" not in txt else None
        except Exception:
            self.crumb = None
        self.fetched = time.time()

    def get(self, url: str, params: dict | None = None, timeout: float = 15):
        with self.lock:
            if not self.crumb or time.time() - self.fetched > 3600:
                self._refresh()
            crumb = self.crumb
        p = dict(params or {})
        if crumb:
            p["crumb"] = crumb
        try:
            r = self.s.get(url, params=p, timeout=timeout)
            if r.status_code in (401, 403):  # stale crumb: refresh once, retry
                with self.lock:
                    self._refresh()
                    if self.crumb:
                        p["crumb"] = self.crumb
                r = self.s.get(url, params=p, timeout=timeout)
            if r.status_code != 200:
                return None
            return r.json()
        except Exception:
            return None


yahoo = _YahooSession()
