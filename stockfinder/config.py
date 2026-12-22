"""Configuration loading with sane defaults so the app runs with zero setup."""
from __future__ import annotations

import copy
import os
import sys
from pathlib import Path
from typing import Any

import yaml


def _app_root() -> Path:
    """Private runtime files are independent of the checkout or executable."""
    override = os.environ.get("STOCKFINDER_HOME")
    if override:
        return Path(override).expanduser().resolve()
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
        return Path(local) / "StockFinderData"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "StockFinder"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "stockfinder"


APP_DIR = Path(__file__).resolve().parent.parent
ROOT = _app_root()
ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

DEPTH_PRESETS: dict[str, dict[str, Any]] = {
    # Trade-off is breadth vs. wall-clock. Reddit rate-limits hard, so deeper
    # scans mostly cost time, not risk.
    "quick":    {"post_limit": 40,  "pages": 1, "listings": ["hot"],
                 "include_comments": False, "stocktwits": False,
                 "news_scan": False, "min_mentions": 2, "max_news_tickers": 15,
                 "apify": "cache", "enrich_top": 20},
    "standard": {"post_limit": 75,  "pages": 1, "listings": ["hot", "rising"],
                 "include_comments": True,  "stocktwits": True,
                 "news_scan": True,  "min_mentions": 2, "max_news_tickers": 30,
                 "apify": "background", "enrich_top": 40},
    "deep":     {"post_limit": 100, "pages": 2, "listings": ["hot", "rising", "new"],
                 "include_comments": True,  "stocktwits": True,
                 "news_scan": True,  "min_mentions": 2, "max_news_tickers": 50,
                 "apify": "wait", "enrich_top": 60},
    "max":      {"post_limit": 100, "pages": 3,
                 "listings": ["hot", "rising", "new", "top"],
                 "include_comments": True,  "stocktwits": True,
                 "news_scan": True,  "min_mentions": 1, "max_news_tickers": 80,
                 "apify": "wait", "enrich_top": 90},
}

DEFAULTS: dict[str, Any] = {
    "reddit": {
        "serious_subs": [
            "stocks", "investing", "StockMarket", "SecurityAnalysis",
            "ValueInvesting", "dividends", "financialindependence", "options",
            "thetagang", "Daytrading", "swingtrading", "algotrading",
            "stockstobuytoday", "InvestmentClub", "UndervaluedStonks",
            "DueDiligenceArchive", "Wallstreetbetsnew", "StocksAndTrading",
            "TradingEdge", "EducatedInvesting", "ValueStocks", "GrowthStocks",
        ],
        "degen_subs": [
            "wallstreetbets", "wallstreetbetsELITE", "shortsqueeze",
            "pennystocks", "Superstonk", "smallstreetbets", "WallStreetbetsELITE",
            "Shortsqueeze", "RobinHoodPennyStocks", "PennyStocksDD",
            "Baystreetbets", "SqueezePlays", "StockMarketChat", "Trakstocks",
            "10xPennyStocks", "TheRaceTo10Million", "maxjustrisk",
        ],
        "post_limit": 75,
        "listings": ["hot", "rising"],
        "listing": "hot",            # legacy single-listing fallback
        "include_comments": True,    # comments are where most tickers are named
        "pages": 1,
        "client_id": "",
        "client_secret": "",
        "user_agent": "stockfinder/1.0 (personal research tool)",
    },
    "stocktwits": {
        "enabled": True,
        "include_trending": True,
        "per_symbol": 30,
        "extra_symbols": [],
    },
    "news": {
        "market_feeds": [
            # Wires & majors
            "https://feeds.a.dj.com/rss/RSSMarketsMain.xml",
            "https://feeds.a.dj.com/rss/RSSWSJD.xml",
            "https://www.cnbc.com/id/100003114/device/rss/rss.html",
            "https://www.cnbc.com/id/10000664/device/rss/rss.html",
            "https://www.cnbc.com/id/15839135/device/rss/rss.html",
            "https://feeds.content.dowjones.io/public/rss/mw_topstories",
            "https://feeds.content.dowjones.io/public/rss/mw_marketpulse",
            "https://feeds.content.dowjones.io/public/rss/mw_realtimeheadlines",
            "https://finance.yahoo.com/news/rssindex",
            "https://www.investing.com/rss/news_25.rss",
            "https://www.investing.com/rss/stock_Indices.rss",
            "https://www.investing.com/rss/news_285.rss",
            "https://seekingalpha.com/market_currents.xml",
            "https://seekingalpha.com/feed.xml",
            "https://www.benzinga.com/feed",
            "https://www.fool.com/feeds/index.aspx",
            "https://www.zerohedge.com/fullrss2.xml",
            "https://feeds.marketwatch.com/marketwatch/marketpulse/",
            "https://www.nasdaq.com/feed/rssoutbound?category=Markets",
            "https://www.businessinsider.com/sai/rss",
            "https://news.google.com/rss/search?q=stock+market&hl=en-US&gl=US&ceid=US:en",
            "https://news.google.com/rss/search?q=earnings+beat+OR+guidance&hl=en-US&gl=US&ceid=US:en",
            "https://news.google.com/rss/search?q=analyst+upgrade+OR+downgrade&hl=en-US&gl=US&ceid=US:en",
        ],
        "scan_headlines_for_tickers": True,   # mine broad feeds for symbols
        "use_ticker_aggregators": True,       # Yahoo/Nasdaq/SeekingAlpha per ticker
        "per_ticker_lookup": True,
        "max_articles_per_ticker": 8,
        "max_news_tickers": 30,               # cap per-ticker lookups per scan
    },
    "market": {"finnhub_api_key": "", "history_days": 90,
               "use_yfinance_fundamentals": False},
    "weights": {
        "mention_volume": 0.25,
        "mention_velocity": 0.20,
        "social_sentiment": 0.25,
        "news_sentiment": 0.15,
        "price_momentum": 0.15,
        # v2: insider buys + congress buys + unusual call flow + analyst skew
        "smart_money": 0.10,
    },
    "thresholds": {
        "strong_buy": 75, "buy": 60, "watch": 45, "min_mentions": 2,
    },
    "degen": {
        "max_price": 25.0,
        "min_mentions": 5,
        "velocity_spike": 2.0,
        "max_suggested_pct_of_portfolio": 2.0,
    },
    "alerts": {
        "take_profit_pct": 25.0,
        "stop_loss_pct": -12.0,
        "trailing_stop_pct": 15.0,
        "sentiment_reversal": True,
    },
    # ------------------------------------------------------------------ v2 --
    # Apify runs cloud scrapers ("Actors") for the sources that block plain
    # requests (X/Twitter, TikTok, YouTube) or need real parsing (congress PTR
    # filings, Finviz insider tables). Every job is cached in the DB and only
    # re-run every `every_minutes`, so normal scans don't burn credits.
    # Inputs may use placeholders filled at run time:
    #   "{cashtags}" -> ["$NVDA", "$TSLA", ...] top tickers from the last scan
    #   "{tickers}"  -> ["NVDA", "TSLA", ...]
    #   "{cashtag_query}" -> "$NVDA OR $TSLA OR ..."   (single string)
    #   "{today}", "{days_ago_30}" -> ISO dates
    "apify": {
        "token": "",
        "enabled": True,
        "top_n_tickers": 15,          # how many tickers feed the placeholders
        "max_charge_usd_per_run": 0.50,  # hard cap Apify enforces per run
        "timeout_secs": 420,          # per run; slow scrapes keep partial results
        "jobs": {
            "x_cashtags": {
                "label": "X / Twitter — cashtag chatter",
                "kind": "social", "source": "x", "enabled": True,
                "actor": "apidojo/tweet-scraper", "every_minutes": 120,
                "max_items": 300,
                "input": {"searchTerms": "{cashtags}", "sort": "Latest",
                          "maxItems": 300, "tweetLanguage": "en"},
            },
            "x_fintwit": {
                "label": "X / Twitter — market keywords",
                "kind": "social", "source": "x", "enabled": False,
                "actor": "apidojo/tweet-scraper", "every_minutes": 240,
                "max_items": 200,
                "input": {"searchTerms": ["stock breakout", "short squeeze",
                                          "unusual options activity", "earnings beat"],
                          "sort": "Latest", "maxItems": 200, "tweetLanguage": "en"},
            },
            "tiktok_stocks": {
                "label": "TikTok — #stocks / #investing",
                "kind": "social", "source": "tiktok", "enabled": True,
                "actor": "clockworks/tiktok-scraper", "every_minutes": 360,
                "max_items": 120,
                "input": {"hashtags": ["stocks", "stockmarket", "investing",
                                       "pennystocks"], "resultsPerPage": 30,
                          "shouldDownloadVideos": False,
                          "shouldDownloadCovers": False},
            },
            "youtube_stocks": {
                "label": "YouTube — stock videos today",
                "kind": "social", "source": "youtube", "enabled": True,
                "actor": "streamers/youtube-scraper", "every_minutes": 360,
                "max_items": 60,
                "input": {"searchQueries": ["stocks to buy now", "stock market today",
                                            "penny stocks to watch"],
                          "maxResults": 20, "maxResultsShorts": 0,
                          "maxResultStreams": 0},
            },
            "reddit_fallback": {
                "label": "Reddit via Apify (used if direct Reddit is blocked)",
                "kind": "social", "source": "reddit", "enabled": True,
                "fallback_only": True,
                "actor": "trudax/reddit-scraper-lite", "every_minutes": 60,
                "max_items": 250,
                "input": {"startUrls": [
                    {"url": "https://www.reddit.com/r/wallstreetbets/new/"},
                    {"url": "https://www.reddit.com/r/stocks/new/"},
                    {"url": "https://www.reddit.com/r/pennystocks/new/"},
                    {"url": "https://www.reddit.com/r/shortsqueeze/new/"}],
                    "maxItems": 250, "maxComments": 20, "skipComments": False,
                    "sort": "new"},
            },
            "congress_trades": {
                "label": "Congress trades (STOCK Act PTRs)",
                "kind": "trades", "source": "congress", "enabled": True,
                "actor": "johnvc/us-congress-financial-disclosures-and-stock-trading-data",
                "every_minutes": 720, "max_items": 300,
                # no date filter: filings land 30-45 days after the trade, so a
                # "last 30 days" window is often empty. No input = most recent.
                "input": {"Max_Results": 300},
            },
            "finviz_insider_buys": {
                "label": "Finviz — latest insider buys",
                "kind": "trades", "source": "insider", "enabled": True,
                "actor": "scrapesage/finviz-scraper", "every_minutes": 360,
                "max_items": 150,
                "input": {"mode": "insider", "insiderTab": "latestBuys"},
            },
        },
    },
    # Free, no-key sources added in v2
    "extras": {
        "apewisdom": True,        # Reddit+4chan mention leaderboard (covers Reddit blocks)
        "yahoo_fundamentals": True,  # short % float, float, analyst target, earnings date
        "options_flow": True,     # unusual call/put volume from Yahoo option chains
        "options_tickers": 25,    # how many top names get an options scan
        "sec_insiders": True,     # Form 4 open-market buys/sells straight from EDGAR
        "sec_tickers": 25,
        "sec_contact": "StockFinder personal research tool admin@example.com",
        "fear_greed": True,
        "coingecko": True,
    },
    # Optional API keys. Everything works without them; each one adds depth.
    "keys": {
        "finnhub": "",        # free key: earnings calendar, analyst recs, company news
        "anthropic": "",      # Claude-written ticker briefs ("Explain this")
        "anthropic_model": "claude-haiku-5-5",
        "alpaca_key": "",     # read-only position sync
        "alpaca_secret": "",
        "alpaca_paper": False,  # Alpaca sandbox (testing only) — real accounts use live keys
        # SnapTrade Personal API key (free for personal use; links Fidelity read-only)
        "snaptrade_client_id": "",
        "snaptrade_consumer_key": "",
    },
    # Linked brokerage accounts (Accounts page). Read-only: StockFinder never places orders.
    "brokerage": {
        "auto_sync": True,           # re-read linked accounts during market hours
        "sync_minutes": 15,
        "mirror_to_portfolio": True, # synced positions appear on Portfolio (tagged, never touching manual rows)
    },
    "notify": {
        "desktop": True,          # Windows toast via the tray app
        "discord_webhook": "",    # paste a channel webhook URL
        "ntfy_topic": "",         # ntfy.sh topic for phone push
        "on_sell_alerts": True,
        "on_new_strong_buy": True,
        "on_degen_spike": False,
        "on_watch_targets": True,
        "on_rotation": True,
    },
    # Sector rotation: relative strength vs the S&P 500 (percentage points)
    "rotation": {
        "threshold_pct": 2.5,
    },
    "schedule": {
        "auto_scan": False,
        "every_minutes": 30,
        "depth": "standard",
        "market_hours_only": True,   # 9:30-16:00 ET, Mon-Fri (pre/post adds 4-20)
        "extended_hours": False,
        "overnight": False,          # also scan in the 9 PM-4 AM overnight session (23/5 since Dec 2026)
    },
    "gaps": {
        "enabled": True,
        "threshold_pct": 4.0,        # alert when a held/watched stock moves this much outside regular hours or gaps at the open
        "scope_top_signals": 25,     # also show extended-hours moves for this many top signals
        "notify": True,
    },
    "quality": {
        "enabled": True,
        "gate_buzz": True,           # cap the rating of low-quality names (buzz alone can't make a Buy)
        "min_quality_for_buy": 40,   # Investor score below this → rating capped at Watch
        "min_market_cap": 300e6,     # below this a name is flagged micro-cap
        "min_dollar_volume": 5e6,    # avg daily $ volume below this is flagged illiquid
        "max_fetch": 60,             # fundamentals fetched per scan (top names + every Buy); the rest use cache
    },
    "risk": {
        "account_size": 0.0,         # your real trading account size ($); 0 = not set yet
        "risk_per_trade_pct": 1.0,   # max % of the account you're willing to lose on one trade
        "max_position_pct": 10.0,    # max % of the account in a single stock
        "max_sector_pct": 30.0,      # max % of the account in one sector
        "cash_buffer_pct": 5.0,
        "require_plan": True,        # nudge for a written trade plan before a buy
    },
    "investing": {
        "targets": [],               # [{"ticker": "VTI", "pct": 60}, ...] your long-term target allocation
        "rebalance_band_pct": 5.0,   # alert when a holding drifts this many points from target
        "dca_amount": 0.0,           # $ invested each period
        "dca_frequency": "biweekly", # weekly | biweekly | semimonthly | monthly
        "dca_start": None,           # first payday (YYYY-MM-DD) for weekly/biweekly schedules; default next Friday
        "notify_rebalance": True,
    },
    "journal": {
        "review_after_days": 30,     # prompt a review this long after an entry
        "chase_pct": 5.0,            # buying a stock already up this much today counts as chasing
    },
    "report_card": {
        # The gate grades the signal track record: every past non-degen Buy / Strong Buy
        # call is a hypothetical equal-weight entry held `horizon_days` trading days.
        "min_trades": 50,            # judged calls needed before a "ready" verdict
        "min_days": 28,              # calendar days the judged calls must span
        "max_drawdown_pct": 15.0,    # worst fall of the equal-weight call curve
        "horizon_days": 10,          # trading days each hypothetical call is held
        "cost_pct": 0.20,            # round-trip cost assumption subtracted from every call
    },
    "data_health": {
        "quiet_after_scans": 3,      # warn when a source returns nothing this many scans in a row
    },
    "app": {
        "port": 8765,                # fixed so the window / PWA URL is stable
        "close_to_tray": True,
        "start_minimized": False,
        "start_maximized": True,      # open the window filling the screen
        "launch_at_startup": False,
    },
    "scan": {
        "universe_extra_tickers": [],
        "store_history": True,
        "depth": "standard",          # quick | standard | deep | max
        "expand_ticker_universe": True,  # pull ~10k symbols from the SEC
        "max_tickers_scored": 250,    # ceiling on how many names get priced
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


# Sections older versions wrote to config.yaml that no longer mean anything
# (v3.0 removed paper trading). They are ignored on load, never an error.
OBSOLETE_SECTIONS = ("paper",)


def _drop_obsolete(cfg: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(cfg, dict):
        return {}
    return {k: v for k, v in cfg.items() if k not in OBSOLETE_SECTIONS}


def load_config(path: str | os.PathLike | None = None) -> dict[str, Any]:
    """Load config.yaml if present, else fall back to defaults."""
    candidate = Path(path) if path else ROOT / "config.yaml"
    user_cfg: dict[str, Any] = {}
    if candidate.exists():
        with open(candidate, "r", encoding="utf-8") as fh:
            user_cfg = yaml.safe_load(fh) or {}
    return _deep_merge(DEFAULTS, _drop_obsolete(user_cfg))


CONFIG = load_config()

# Keys whose values are secrets: never echoed back to the UI in full.
SECRET_PATHS = [("apify", "token"), ("keys", "finnhub"), ("keys", "anthropic"),
                ("keys", "alpaca_key"), ("keys", "alpaca_secret"),
                ("keys", "snaptrade_client_id"), ("keys", "snaptrade_consumer_key"),
                ("notify", "discord_webhook")]


def _read_user_yaml() -> dict[str, Any]:
    p = ROOT / "config.yaml"
    if p.exists():
        with open(p, "r", encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}
    return {}


def save_user_config(patch: dict[str, Any]) -> dict[str, Any]:
    """Deep-merge `patch` into config.yaml and hot-swap it into CONFIG.

    CONFIG is mutated in place (never rebound) because every module imported a
    reference to the same dict — rebinding would leave them on stale settings.
    """
    user = _deep_merge(_read_user_yaml(), patch)
    with open(ROOT / "config.yaml", "w", encoding="utf-8") as fh:
        yaml.safe_dump(user, fh, sort_keys=False, default_flow_style=False,
                       allow_unicode=True)
    merged = _deep_merge(DEFAULTS, _drop_obsolete(user))
    for k, v in merged.items():
        if isinstance(v, dict) and isinstance(CONFIG.get(k), dict):
            CONFIG[k].clear()
            CONFIG[k].update(v)
        else:
            CONFIG[k] = v
    return CONFIG


def masked(value: str) -> str:
    """Placeholder for a stored secret: says it's set, reveals nothing (not even the last digits)."""
    return "••••••••" if value else ""
