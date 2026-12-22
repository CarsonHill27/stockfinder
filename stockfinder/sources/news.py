"""News ingestion via RSS — no API keys anywhere.

Three jobs:
  1. Broad market feeds, mined for ticker mentions. A name breaking in the press
     before Reddit notices is exactly the signal worth catching, and it was the
     obvious gap: the feeds existed but nothing ever read them for tickers.
  2. Per-ticker feeds, for news sentiment on names already in play.
  3. Ticker-specific aggregator feeds (Yahoo, Nasdaq, Seeking Alpha) which are
     higher signal-to-noise than a generic search.
"""
from __future__ import annotations

import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import feedparser

from ..config import CONFIG
from .http import get_optional

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")


def _parse_feed(url: str) -> list[dict[str, Any]]:
    try:
        resp = get_optional(url, headers={"User-Agent": _UA})
        if resp is None:
            return []
        feed = feedparser.parse(resp.content)
    except Exception:
        return []
    src = ""
    try:
        src = feed.feed.get("title", "") or ""
    except Exception:
        pass
    items = []
    for e in feed.entries:
        items.append({
            "title": getattr(e, "title", "") or "",
            "summary": getattr(e, "summary", "") or "",
            "link": getattr(e, "link", "") or "",
            "published": getattr(e, "published", "") or "",
            "source": src,
        })
    return items


def market_headlines(max_workers: int = 8) -> list[dict[str, Any]]:
    """Every broad market feed, fetched concurrently and de-duplicated."""
    feeds = CONFIG["news"].get("market_feeds") or []
    if not feeds:
        return []
    out: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        for items in pool.map(_parse_feed, feeds):
            out.extend(items)
    seen: set[str] = set()
    deduped = []
    for it in out:
        key = (it.get("link") or it.get("title", ""))[:200]
        if key and key in seen:
            continue
        seen.add(key)
        deduped.append(it)
    return deduped


def _ticker_feed_urls(ticker: str) -> list[str]:
    q = urllib.parse.quote(f"{ticker} stock")
    urls = [f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"]
    if CONFIG["news"].get("use_ticker_aggregators", True):
        urls += [
            ("https://feeds.finance.yahoo.com/rss/2.0/headline"
             f"?s={ticker}&region=US&lang=en-US"),
            f"https://www.nasdaq.com/feed/rssoutbound?symbol={ticker}",
            f"https://seekingalpha.com/api/sa/combined/{ticker}.xml",
        ]
    return urls


def ticker_news(ticker: str, limit: int | None = None) -> list[dict[str, Any]]:
    """Recent articles for one ticker, merged across several feeds."""
    limit = limit or CONFIG["news"]["max_articles_per_ticker"]
    items: list[dict[str, Any]] = []
    for url in _ticker_feed_urls(ticker):
        items.extend(_parse_feed(url))
        if len(items) >= limit * 2:
            break
    seen: set[str] = set()
    out = []
    for it in items:
        key = (it.get("title") or "")[:120].lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out[:limit]


def ticker_news_bulk(tickers: list[str], max_workers: int = 6
                     ) -> dict[str, list[dict[str, Any]]]:
    if not tickers:
        return {}
    def one(t: str):
        try:
            return t, ticker_news(t)
        except Exception:
            return t, []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        return dict(pool.map(one, tickers))
