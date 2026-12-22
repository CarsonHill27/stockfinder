"""The scan orchestrator — the heart of StockFinder.

Pulls from every configured source, extracts and scores tickers, produces a
ranked recommendation list and a separate degen/high-risk list, evaluates
portfolio sell-alerts, and persists everything.

Sources per scan:
  * Reddit posts + comments across many subs and listings (free)
  * ApeWisdom Reddit/4chan leaderboard with 24h-ago counts (free)
  * StockTwits trending symbols + message streams with bull/bear tags (free)
  * Broad market news feeds mined for tickers + per-ticker news sentiment (free)
  * Apify jobs: X/Twitter, TikTok, YouTube, congress trades, Finviz insider
    buys, and a Reddit fallback when direct Reddit is blocked (your Apify token)
  * Yahoo price/volume (momentum), fundamentals (float, short interest, analyst
    targets, earnings date) and option chains (unusual flow) (free)
  * SEC EDGAR Form 4 open-market insider buys/sells + dilution filings (free)

Depth is controlled by `scan.depth` (quick | standard | deep | max), which trades
wall-clock for breadth.
"""
from __future__ import annotations

import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from . import db
from .config import CONFIG, DEPTH_PRESETS
from .engine import alerts as alert_engine
from .engine import bars as bars_engine
from .engine import degen as degen_engine
from .engine import portfolio as portfolio_engine
from .engine import scoring, ta
from .engine import smart_money as smart_engine
from .nlp import sentiment
from .nlp.tickers import extract_tickers, is_known
from .sources import apewisdom, apify, market, news, reddit, sec, stocktwits, yahoo_plus


def _blank_agg() -> dict[str, Any]:
    return {
        "mentions": 0, "degen_mentions": 0, "serious_mentions": 0,
        "comment_mentions": 0, "stocktwits_mentions": 0, "news_mentions": 0,
        "sentiments": [], "explicit_bull": 0, "explicit_bear": 0,
        "subs": set(), "sources": set(), "posts": [], "headlines": [],
        "squeeze_chatter": False,
        # v2
        "x_mentions": 0, "tiktok_mentions": 0, "youtube_mentions": 0,
        "ape_mentions": 0, "ape_mentions_24h": 0, "ape_rank": None,
        "engagement": 0,
    }


def _depth_cfg(depth: str | None) -> dict[str, Any]:
    name = (depth or CONFIG["scan"].get("depth") or "standard").lower()
    return DEPTH_PRESETS.get(name, DEPTH_PRESETS["standard"]) | {"name": name}


# --------------------------------------------------------------- collection --
def _collect_reddit(dcfg: dict, demo: bool) -> tuple[list[dict], list[dict], bool]:
    rcfg = CONFIG["reddit"]
    serious, degen, live_ok = [], [], False
    if not demo:
        try:
            serious = reddit.fetch_posts(
                rcfg["serious_subs"], listings=dcfg["listings"],
                limit=dcfg["post_limit"], pages=dcfg["pages"],
                include_comments=dcfg["include_comments"])
            degen = reddit.fetch_posts(
                rcfg["degen_subs"], listings=dcfg["listings"],
                limit=dcfg["post_limit"], pages=dcfg["pages"],
                include_comments=dcfg["include_comments"])
            live_ok = bool(serious or degen)
        except Exception:
            live_ok = False
    if not live_ok:
        from .seed.sample_data import SAMPLE_POSTS
        serious = [p for p in SAMPLE_POSTS if p["sub"] in rcfg["serious_subs"]]
        degen = [p for p in SAMPLE_POSTS if p["sub"] in rcfg["degen_subs"]]
        return serious, degen, True
    return serious, degen, False


def _aggregate_social(posts: list[dict], degen_subs: set[str],
                      agg: dict[str, dict], source_label: str) -> None:
    """Fold Reddit/StockTwits items into the per-ticker aggregate."""
    squeeze_words = ("squeeze", "short interest", "low float", "gamma")
    for p in posts:
        blob = f"{p.get('title','')} {p.get('text','')}"
        if not blob.strip():
            continue

        # StockTwits tags its messages with symbols directly — no guessing.
        tagged = p.get("tagged_symbols")
        tickers = list(tagged) if tagged else extract_tickers(blob)
        if not tickers:
            continue

        senti = sentiment.score_text(blob)
        explicit = p.get("explicit_sentiment")
        if explicit == "Bullish":
            senti = max(senti, 0.55)
        elif explicit == "Bearish":
            senti = min(senti, -0.55)

        is_degen_sub = p.get("sub") in degen_subs
        is_comment = p.get("kind") == "comment"
        has_squeeze = any(w in blob.lower() for w in squeeze_words)

        for t in set(tickers):
            a = agg[t]
            n = tickers.count(t)
            a["mentions"] += n
            a["sources"].add(source_label)
            platform = p.get("platform")
            if platform in ("x", "tiktok", "youtube"):
                a[f"{platform}_mentions"] += n
                a["engagement"] += int(p.get("score") or 0)
            elif source_label == "stocktwits":
                a["stocktwits_mentions"] += n
                if explicit == "Bullish":
                    a["explicit_bull"] += 1
                elif explicit == "Bearish":
                    a["explicit_bear"] += 1
            elif is_degen_sub:
                a["degen_mentions"] += n
            else:
                a["serious_mentions"] += n
            if is_comment:
                a["comment_mentions"] += n
            a["sentiments"].append(senti)
            if p.get("sub"):
                a["subs"].add(p["sub"])
            if has_squeeze:
                a["squeeze_chatter"] = True
            if len(a["posts"]) < 8 and p.get("url"):
                a["posts"].append({
                    "sub": p.get("sub"), "kind": p.get("kind", "post"),
                    "platform": p.get("platform") or source_label,
                    "title": (p.get("title") or p.get("text", ""))[:160],
                    "url": p.get("url"), "score": p.get("score", 0)})


def _aggregate_news(headlines: list[dict], agg: dict[str, dict]) -> int:
    """Mine broad market headlines for ticker mentions."""
    hits = 0
    for h in headlines:
        blob = f"{h.get('title','')} {h.get('summary','')}"
        tickers = extract_tickers(blob)
        if not tickers:
            continue
        senti = sentiment.score_text(blob)
        for t in set(tickers):
            a = agg[t]
            a["mentions"] += 1
            a["news_mentions"] += 1
            a["sources"].add("news")
            a["sentiments"].append(senti)
            if len(a["headlines"]) < 5:
                a["headlines"].append({"title": h.get("title"),
                                       "link": h.get("link"),
                                       "source": h.get("source")})
            hits += 1
    return hits


def _fetch_ticker_news(tickers: list[str], used_demo: bool) -> dict[str, list[dict]]:
    if used_demo:
        from .seed.sample_data import SAMPLE_NEWS
        return {t: SAMPLE_NEWS.get(t, []) for t in tickers}
    if not tickers:
        return {}
    return news.ticker_news_bulk(tickers)


# ------------------------------------------------------------ v2 helpers ----
def _fold_apewisdom(agg: dict[str, dict], reddit_ok: bool) -> int:
    """Blend ApeWisdom's 24h leaderboard in. Their counts are a full day across
    dozens of subs, ours are a snapshot, so they're scaled down when our own
    Reddit scrape worked and count fully when it didn't (Reddit blocked us)."""
    rows = apewisdom.trending("all-stocks", pages=2)
    factor = 0.35 if reddit_ok else 1.0
    n = 0
    for r in rows:
        t = r["ticker"]
        if not is_known(t) and t not in agg:
            continue
        a = agg[t]
        a["ape_mentions"] = r["mentions"]
        a["ape_mentions_24h"] = r["mentions_24h_ago"]
        a["ape_rank"] = r["rank"]
        a["mentions"] += max(1, int(round(r["mentions"] * factor)))
        a["sources"].add("apewisdom")
        n += 1
    return n


def _fold_apify_social(agg: dict[str, dict], degen_subs: set[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for job, rows in apify.cached("social").items():
        by_platform: dict[str, list] = defaultdict(list)
        for r in rows:
            by_platform[r.get("platform") or "web"].append(r)
        for platform, items in by_platform.items():
            _aggregate_social(items, degen_subs, agg, platform)
            counts[platform] = counts.get(platform, 0) + len(items)
    return counts


def _apify_trades() -> dict[str, dict[str, list[dict]]]:
    """{ticker: {"insider": [...], "congress": [...]}} from cached trade jobs."""
    jobs = CONFIG["apify"].get("jobs") or {}
    out: dict[str, dict[str, list]] = defaultdict(lambda: {"insider": [], "congress": []})
    for job, rows in apify.cached("trades", max_age_hours=24 * 7).items():
        bucket = "congress" if jobs.get(job, {}).get("source") == "congress" else "insider"
        for r in rows:
            out[r["ticker"]][bucket].append(r)
    return out


_apify_bg_lock = threading.Lock()


def refresh_apify_async(top: list[str], reddit_blocked: bool) -> bool:
    """Kick Apify jobs off in the background; the next scan picks the results up."""
    if not apify.configured() or not _apify_bg_lock.acquire(blocking=False):
        return False

    def _go():
        try:
            apify.refresh_due_jobs(top, reddit_blocked=reddit_blocked)
        finally:
            _apify_bg_lock.release()
    threading.Thread(target=_go, daemon=True, name="apify-refresh").start()
    return True


# ---------------------------------------------------------------- the scan ---
def run_scan(demo: bool = False, notify=None, depth: str | None = None,
             progress=None) -> dict[str, Any]:
    """Execute a full scan. `notify(alerts)` fires for new sell-alerts."""
    db.init_db()
    dcfg = _depth_cfg(depth)
    rcfg = CONFIG["reddit"]
    scfg = CONFIG["scan"]
    xcfg = CONFIG["extras"]
    degen_subs = set(rcfg["degen_subs"])

    def step(msg: str) -> None:
        if progress:
            try:
                progress(msg)
            except Exception:
                pass

    if scfg.get("expand_ticker_universe") and not demo:
        step("Loading ticker universe…")
        try:
            from .sources import universe
            universe.ensure_loaded()
        except Exception:
            pass

    agg: dict[str, dict] = defaultdict(_blank_agg)
    stats: dict[str, Any] = {}

    # --- Reddit ------------------------------------------------------------
    step("Scanning Reddit…")
    serious_posts, degen_posts, used_demo = _collect_reddit(dcfg, demo)
    reddit_ok = bool(serious_posts or degen_posts) and not used_demo
    _aggregate_social(serious_posts, degen_subs, agg, "reddit")
    _aggregate_social(degen_posts, degen_subs, agg, "reddit")
    stats["reddit_posts"] = sum(
        1 for p in serious_posts + degen_posts if p.get("kind") != "comment")
    stats["reddit_comments"] = sum(
        1 for p in serious_posts + degen_posts if p.get("kind") == "comment")

    # In v1 "no Reddit" meant "no network" and flipped to demo data. In v2 Reddit
    # can be blocked while everything else works, so we only fall back to demo
    # when the caller asked for it or nothing at all is reachable.
    if used_demo and not demo:
        probe = market.quote("SPY", use_cache=False)
        if probe:
            used_demo = False
            agg.clear()
            serious_posts, degen_posts = [], []
            stats["reddit_posts"] = stats["reddit_comments"] = 0
    stats["reddit_blocked"] = not reddit_ok and not used_demo

    # --- ApeWisdom -----------------------------------------------------------
    stats["apewisdom_tickers"] = 0
    if xcfg.get("apewisdom") and not used_demo:
        step("ApeWisdom leaderboard…")
        try:
            stats["apewisdom_tickers"] = _fold_apewisdom(agg, reddit_ok)
        except Exception:
            pass

    # --- StockTwits --------------------------------------------------------
    trending: list[str] = []
    stats["stocktwits_messages"] = 0
    if dcfg["stocktwits"] and CONFIG["stocktwits"].get("enabled") and not used_demo:
        step("Scanning StockTwits…")
        try:
            held = [h["ticker"] for h in db.list_holdings()]
            extra = list(CONFIG["stocktwits"].get("extra_symbols") or []) + held
            msgs, trending = stocktwits.fetch(
                symbols=extra,
                include_trending=CONFIG["stocktwits"].get("include_trending", True),
                per_symbol=CONFIG["stocktwits"].get("per_symbol", 30))
            _aggregate_social(msgs, degen_subs, agg, "stocktwits")
            stats["stocktwits_messages"] = len(msgs)
        except Exception:
            pass

    # --- Broad news, mined for tickers -------------------------------------
    stats["headlines"] = 0
    if dcfg["news_scan"] and CONFIG["news"].get("scan_headlines_for_tickers") \
            and not used_demo:
        step("Scanning market news…")
        try:
            heads = news.market_headlines()
            stats["headlines"] = len(heads)
            stats["news_ticker_hits"] = _aggregate_news(heads, agg)
        except Exception:
            pass

    # --- Apify (X / TikTok / YouTube / congress / insiders) ----------------
    stats["apify"] = {}
    stats["apify_mode"] = dcfg.get("apify", "cache") if apify.configured() else "off"
    if apify.configured() and not used_demo:
        prelim = [t for t, _ in sorted(agg.items(), key=lambda kv: kv[1]["mentions"],
                                       reverse=True)[:40]]
        if not prelim:
            last = db.latest_scan("full")
            prelim = [r["ticker"] for r in (last or {}).get("rows", [])[:40]]
        mode = dcfg.get("apify", "cache")
        if mode == "wait":
            step("Apify: refreshing cloud scrapers (can take a few minutes)…")
            try:
                stats["apify_runs"] = apify.refresh_due_jobs(
                    prelim, reddit_blocked=not reddit_ok, progress=step)
            except Exception as e:
                stats["apify_error"] = str(e)
        elif mode == "background":
            stats["apify_background"] = refresh_apify_async(prelim, not reddit_ok)
        step("Folding in Apify results…")
        try:
            stats["apify"] = _fold_apify_social(agg, degen_subs)
        except Exception:
            pass
    trades_by_ticker = _apify_trades() if (apify.configured() and not used_demo) else {}
    trades_by_ticker = dict(trades_by_ticker)

    # --- Candidate selection ----------------------------------------------
    for t in scfg.get("universe_extra_tickers", []):
        agg[t.upper()]  # touch to include

    min_mentions = dcfg.get("min_mentions", CONFIG["thresholds"]["min_mentions"])
    forced = {x.upper() for x in scfg.get("universe_extra_tickers", [])}
    forced |= {h["ticker"] for h in db.list_holdings()}
    for t in forced:
        agg[t]
    candidates = {t: a for t, a in agg.items()
                  if a["mentions"] >= min_mentions or t in forced}
    if not candidates:
        candidates = dict(agg)

    cap = int(scfg.get("max_tickers_scored", 250))
    if len(candidates) > cap:
        keep = sorted(candidates.items(), key=lambda kv: kv[1]["mentions"],
                      reverse=True)[:cap]
        candidates = dict(keep)
        for t in forced:
            if t in agg:
                candidates[t] = agg[t]

    tickers = list(candidates.keys())
    max_mentions = max((a["mentions"] for a in candidates.values()), default=1) or 1

    # --- Market data -------------------------------------------------------
    step(f"Pricing {len(tickers)} tickers…")
    if used_demo:
        from .seed.sample_data import sample_quotes_for
        quotes = sample_quotes_for(tickers)
    else:
        quotes = market.quotes(tickers)

    # --- Enrichment, all in parallel: news, fundamentals, options, SEC -----
    ranked = [t for t, _ in sorted(candidates.items(), key=lambda kv: kv[1]["mentions"],
                                   reverse=True)]
    held = [h["ticker"] for h in db.list_holdings()]
    news_targets: list[str] = []
    if CONFIG["news"]["per_ticker_lookup"]:
        limit = int(dcfg.get("max_news_tickers", CONFIG["news"].get("max_news_tickers", 30)))
        news_targets = ranked[:limit]
    enrich_n = int(dcfg.get("enrich_top", 40))
    fund_targets = list(dict.fromkeys(ranked[:enrich_n] + held))
    opt_targets = list(dict.fromkeys(ranked[:int(xcfg.get("options_tickers", 25))] + held))
    sec_targets = list(dict.fromkeys(ranked[:int(xcfg.get("sec_tickers", 25))] + held))

    step(f"Enriching: news ×{len(news_targets)}, fundamentals ×{len(fund_targets)}, "
         f"options ×{len(opt_targets)}, SEC ×{len(sec_targets)}…")
    fundamentals: dict[str, dict] = {}
    flows: dict[str, dict] = {}
    insiders: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_news = pool.submit(_fetch_ticker_news, news_targets, used_demo)
        f_fund = pool.submit(yahoo_plus.fundamentals_bulk, fund_targets) \
            if (xcfg.get("yahoo_fundamentals") and not used_demo) else None
        f_opt = pool.submit(yahoo_plus.options_flow_bulk, opt_targets) \
            if (xcfg.get("options_flow") and not used_demo) else None
        f_sec = pool.submit(sec.insider_bulk, sec_targets) \
            if (xcfg.get("sec_insiders") and not used_demo) else None
        news_by_ticker = _safe(f_news, {})
        fundamentals = _safe(f_fund, {})
        flows = _safe(f_opt, {})
        insiders = _safe(f_sec, {})
    if used_demo:
        from .seed import demo_v2
        fundamentals = dict(demo_v2.FUNDAMENTALS)
        flows = dict(demo_v2.FLOWS)
        insiders = dict(demo_v2.SEC)
        for c in demo_v2.CONGRESS:
            trades_by_ticker.setdefault(c["ticker"], {"insider": [], "congress": []})
            trades_by_ticker[c["ticker"]]["congress"].append(c)
    stats["fundamentals_loaded"] = sum(1 for v in fundamentals.values() if v)
    stats["options_scanned"] = sum(1 for v in flows.values() if v)
    stats["sec_insider_trades"] = sum(len(v.get("trades", [])) for v in insiders.values())
    stats["apify_trades"] = sum(len(v["insider"]) + len(v["congress"])
                                for v in trades_by_ticker.values())

    # --- Technicals: the pricing step above already cached a year of bars ----
    tech: dict[str, dict | None] = {}
    try:
        spy_bars = bars_engine.get("SPY", demo=used_demo)
        for t in tickers:
            if quotes.get(t):
                tech[t] = ta.snapshot(bars_engine.get(t, demo=used_demo), spy_bars)
    except Exception:
        pass

    # --- Scoring -----------------------------------------------------------
    step("Scoring…")
    rows: list[dict[str, Any]] = []
    for t, a in candidates.items():
        q = quotes.get(t, {})
        f = fundamentals.get(t) or {}
        flow = flows.get(t) or {}
        ins = insiders.get(t) or {}
        tr = trades_by_ticker.get(t) or {"insider": [], "congress": []}
        social = sentiment.aggregate(a["sentiments"])

        items = news_by_ticker.get(t, [])
        news_senti = 0.0
        if items:
            news_senti = sentiment.aggregate(
                [sentiment.score_text(f"{n.get('title','')} {n.get('summary','')}")
                 for n in items])
        elif a["headlines"]:
            news_senti = social * 0.5

        mom = market.momentum_score(q)
        prior = db.prior_mentions(t)
        if prior <= 0 and a["ape_mentions_24h"]:
            # first sighting: borrow ApeWisdom's day-ago count for velocity
            factor = 0.35 if reddit_ok else 1.0
            prior = max(1, int(round(a["ape_mentions_24h"] * factor)))
        smart = smart_engine.combine(
            insider=(ins.get("trades") or []) + tr["insider"], congress=tr["congress"],
            flow=flow, fundamentals=f, price=q.get("price"))
        scored = scoring.composite_score(
            mentions=a["mentions"], max_mentions=max_mentions,
            prior_mentions=prior, social_sentiment=social,
            news_sentiment=news_senti, momentum=mom,
            smart_money=smart["smart_money"])

        market_cap = q.get("market_cap") or f.get("market_cap")
        shares_float = q.get("shares_float") or f.get("shares_float")
        short_pct = f.get("short_pct_float")
        unusual_calls = (flow.get("unusual_call_premium", 0) or 0) > \
            2 * (flow.get("unusual_put_premium", 0) or 0) and flow.get("unusual_count", 0) > 0

        velocity_spike = prior > 0 and a["mentions"] >= prior * CONFIG["degen"]["velocity_spike"]
        is_degen = degen_engine.is_degen_candidate(
            price=q.get("price"), mentions=a["mentions"],
            degen_mentions=a["degen_mentions"], rel_volume=q.get("rel_volume"),
            velocity_spike=velocity_spike, squeeze_chatter=a["squeeze_chatter"],
            short_pct_float=short_pct, unusual_calls=unusual_calls)
        risk = degen_engine.risk_score(
            price=q.get("price"), market_cap=market_cap,
            shares_float=shares_float, rel_volume=q.get("rel_volume"),
            chg_1mo=q.get("chg_1mo"), social_sentiment=social,
            short_pct_float=short_pct, dilution_risk=bool(ins.get("dilution_risk")))

        rows.append({
            "ticker": t,
            "name": f.get("name"),
            "score": scored["score"],
            "components": scored["components"],
            "rating": scoring.rating(scored["score"]),
            "mentions": a["mentions"],
            "prior_mentions": prior,
            "degen_mentions": a["degen_mentions"],
            "serious_mentions": a["serious_mentions"],
            "comment_mentions": a["comment_mentions"],
            "stocktwits_mentions": a["stocktwits_mentions"],
            "news_mentions": a["news_mentions"],
            "x_mentions": a["x_mentions"],
            "tiktok_mentions": a["tiktok_mentions"],
            "youtube_mentions": a["youtube_mentions"],
            "ape_mentions": a["ape_mentions"],
            "ape_mentions_24h": a["ape_mentions_24h"],
            "ape_rank": a["ape_rank"],
            "engagement": a["engagement"],
            "explicit_bull": a["explicit_bull"],
            "explicit_bear": a["explicit_bear"],
            "sources": sorted(a["sources"]),
            "subs": sorted(a["subs"]),
            "is_trending_stocktwits": t in trending,
            "social_sentiment": round(social, 3),
            "news_sentiment": round(news_senti, 3),
            "momentum": round(mom, 3),
            "smart_money": smart["smart_money"],
            "smart_notes": smart["smart_notes"],
            "velocity_spike": velocity_spike,
            "price": q.get("price"),
            "day_change_pct": q.get("day_change_pct"),
            "chg_5d": q.get("chg_5d"),
            "chg_1mo": q.get("chg_1mo"),
            "rel_volume": q.get("rel_volume"),
            "tech": tech.get(t),
            "market_cap": market_cap,
            "shares_float": shares_float,
            "short_pct_float": short_pct,
            "sector": f.get("sector"),
            "target_mean": f.get("target_mean"),
            "rec_key": f.get("rec_key"),
            "earnings_date": f.get("earnings_date"),
            "options": {k: flow.get(k) for k in ("call_put_ratio", "unusual_count",
                                                 "unusual_call_premium",
                                                 "unusual_put_premium", "flow_skew")}
            if flow else None,
            "insider_trades": ((ins.get("trades") or []) + tr["insider"])[:8],
            "congress_trades": tr["congress"][:8],
            "dilution_risk": bool(ins.get("dilution_risk")),
            "is_degen": is_degen,
            "risk_score": risk["risk_score"],
            "risk_tier": risk["risk_tier"],
            "risk_reasons": risk["risk_reasons"],
            "position_warning": degen_engine.position_warning(risk) if is_degen else None,
            "sample_posts": a["posts"],
            "news": (items or a["headlines"])[:5],
            "spark": (q.get("spark") or [])[-30:],
        })

    # v2.5 quality layer: adds an Investor score and caps buzz-only ratings
    try:
        from .engine import quality as quality_engine
        step("Scoring company quality…")
        quality_engine.enrich_rows(rows, demo=used_demo)
    except ImportError:
        pass
    except Exception:
        pass

    rows.sort(key=lambda r: r["score"], reverse=True)
    recommendations = [r for r in rows if not r["is_degen"]]
    degen_plays = sorted([r for r in rows if r["is_degen"]],
                         key=lambda r: (r["mentions"], r["score"]), reverse=True)

    prev = db.latest_scan("full")
    prev_strong = {r["ticker"] for r in (prev or {}).get("rows", [])
                   if r.get("rating") == "Strong Buy"}

    summary = {
        "used_demo": used_demo,
        "depth": dcfg["name"],
        "posts_scanned": stats.get("reddit_posts", 0),
        "comments_scanned": stats.get("reddit_comments", 0),
        "reddit_blocked": stats.get("reddit_blocked", False),
        "apewisdom_tickers": stats.get("apewisdom_tickers", 0),
        "stocktwits_messages": stats.get("stocktwits_messages", 0),
        "headlines_scanned": stats.get("headlines", 0),
        "news_ticker_hits": stats.get("news_ticker_hits", 0),
        "apify_items": stats.get("apify", {}),
        "apify_mode": stats.get("apify_mode"),
        "apify_trades": stats.get("apify_trades", 0),
        "fundamentals_loaded": stats.get("fundamentals_loaded", 0),
        "options_scanned": stats.get("options_scanned", 0),
        "sec_insider_trades": stats.get("sec_insider_trades", 0),
        "tickers_found": len(rows),
        "tickers_discovered": len(agg),
        "top": [r["ticker"] for r in rows[:10]],
        "degen_count": len(degen_plays),
        "trending_stocktwits": trending[:15],
    }
    if scfg.get("store_history", True):
        db.save_scan("full", summary, rows)
        try:
            db.slim_old_signals()
        except Exception:
            pass   # housekeeping is best-effort; a scan still finishes without it

    # --- Portfolio alerts --------------------------------------------------
    step("Checking sell alerts…")
    fired: list[dict] = []
    if used_demo:
        from .seed.sample_data import SAMPLE_QUOTES

        def _pf_quote(tk: str):
            tk = tk.upper()
            if tk in quotes:
                return quotes[tk]
            q = SAMPLE_QUOTES.get(tk)
            return {"ticker": tk, **q} if q else None
    else:
        _pf_quote = market.quote
    try:
        pf = portfolio_engine.value_portfolio(quote_fn=_pf_quote)
        signal_by_ticker = {r["ticker"]: r for r in rows}
        fired = alert_engine.evaluate(pf["holdings"], signal_by_ticker, demo=used_demo)
        if fired and notify:
            notify(fired)
    except Exception:
        pass
    targets: list[dict] = []
    try:
        targets = alert_engine.evaluate_watchlist(db.list_watch(), _pf_quote, demo=used_demo)
    except Exception:
        pass

    # --- Market-level checks: sector rotation + settle past earnings --------
    rotation_events: list[dict] = []
    if not used_demo:
        step("Checking sector rotation…")
        try:
            from .engine import rotation
            from .sources import macro
            rotation_events = rotation.check(macro.pulse())
        except Exception:
            pass
        try:
            from .sources import earnings_moves
            earnings_moves.settle_due()
        except Exception:
            pass

    # --- Push notifications (Discord / ntfy / desktop) ----------------------
    if not used_demo:
        _push(fired, recommendations, degen_plays, prev_strong, targets, rotation_events)

    return {
        "summary": summary,
        "recommendations": recommendations,
        "degen_plays": degen_plays,
        "all": rows,
        "alerts_fired": fired + targets,
        "rotation_events": rotation_events,
    }


def _safe(fut, default):
    if fut is None:
        return default
    try:
        return fut.result() or default
    except Exception:
        return default


def _push(fired: list[dict], recs: list[dict], degen: list[dict],
          prev_strong: set[str], targets: list[dict] | None = None,
          rotation_events: list[dict] | None = None) -> None:
    from . import integrations
    n = CONFIG["notify"]
    try:
        if fired and n.get("on_sell_alerts"):
            integrations.notify(
                f"StockFinder: {len(fired)} sell signal(s)",
                "\n".join(a["message"] for a in fired[:8]), "sell")
        if rotation_events and n.get("on_rotation", True):
            from .engine import rotation
            integrations.notify(
                "StockFinder: sector rotation",
                "\n".join(rotation.describe(e) for e in rotation_events[:6]), "info")
        if targets and n.get("on_watch_targets", True):
            integrations.notify(
                "StockFinder: watchlist target hit",
                "\n".join(a["message"] for a in targets[:8]), "buy")
        if n.get("on_new_strong_buy"):
            new = [r for r in recs if r["rating"] == "Strong Buy"
                   and r["ticker"] not in prev_strong]
            if new:
                integrations.notify(
                    "StockFinder: new Strong Buy signal" + ("s" if len(new) > 1 else ""),
                    "\n".join(f"{r['ticker']} · score {r['score']} · ${r.get('price') or 0:.2f}"
                              f" · {r['mentions']} mentions" for r in new[:6]), "buy")
        if n.get("on_degen_spike"):
            spikes = [r for r in degen if r.get("velocity_spike")]
            if spikes:
                integrations.notify(
                    "StockFinder: degen mention spike",
                    "\n".join(f"{r['ticker']} · {r['mentions']} mentions · risk "
                              f"{r['risk_tier']}" for r in spikes[:6]), "degen")
    except Exception:
        pass
