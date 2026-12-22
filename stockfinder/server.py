"""FastAPI backend + dashboard server (v2)."""
from __future__ import annotations

import asyncio
import csv
import io
import sys
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__, cache, db
from .config import CONFIG, DEPTH_PRESETS, SECRET_PATHS, masked, save_user_config
from .engine import bars, jobs
from .engine import portfolio as portfolio_engine
from .sources import market


def _web_dir() -> Path:
    """Dashboard assets. Frozen, they're unpacked into PyInstaller's _MEIPASS."""
    here = Path(__file__).parent / "web"
    if here.exists():
        return here
    bundled = Path(getattr(sys, "_MEIPASS", ".")) / "stockfinder" / "web"
    return bundled if bundled.exists() else here


WEB_DIR = _web_dir()
app = FastAPI(title="StockFinder", version=__version__)
# JSON like the signals list compresses ~8-10x; WebView2/Edge decompress for free.
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=5)

# --- local-only guard ---------------------------------------------------------
# The server listens on 127.0.0.1, but any website open in a browser can still
# *send* requests to it (CSRF), and a DNS-rebinding page can even read the
# answers. So: only accept a loopback Host header, and refuse requests that a
# browser marks as coming from another site.
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1", "testserver"}   # testserver = pytest client


def _host_only(value: str) -> str:
    v = (value or "").strip().lower()
    if v.startswith("["):                      # [::1]:8765
        return v.split("]")[0] + "]"
    return v.rsplit(":", 1)[0] if v.count(":") == 1 else v


class LocalOnlyMiddleware:
    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.inner(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        host = headers.get("host", "")
        reason = None
        if _host_only(host) not in LOCAL_HOSTS:
            reason = "Requests must come from this computer (unexpected Host header)."
        else:
            origin = headers.get("origin")
            if origin and origin.rstrip("/").lower() != f"http://{host}".lower():
                reason = "Cross-site request blocked."
            elif headers.get("sec-fetch-site") == "cross-site":
                reason = "Cross-site request blocked."
        if reason:
            res = JSONResponse({"error": reason}, status_code=403)
            return await res(scope, receive, send)
        return await self.inner(scope, receive, send)


app.add_middleware(LocalOnlyMiddleware)
from .routes_movers import router as _movers_router  # noqa: E402
app.include_router(_movers_router)

# v2.5 feature modules: each ships its own APIRouter in stockfinder/routes_<name>.py
import importlib  # noqa: E402
V25_MODULES = ("report", "health", "quality", "risk", "invest", "journal", "desk", "analyst", "quests", "brokerage", "pipeline", "story",
               "chart", "screen", "book", "flow", "rules", "edge", "market", "models")
for _m in V25_MODULES:
    try:
        _mod = importlib.import_module(f"stockfinder.routes_{_m}")
    except ModuleNotFoundError as _e:
        if _e.name != f"stockfinder.routes_{_m}":
            raise
        continue
    app.include_router(_mod.router)

DEMO_MODE = False            # toggled by the launcher when nothing is reachable
SHOW_WINDOW: Callable[[], None] | None = None   # set by the desktop shell
scheduler = jobs.Scheduler(lambda: DEMO_MODE)


@app.on_event("startup")
def _startup() -> None:
    db.init_db()
    scheduler.start()
    jobs.runner.listeners.append(lambda _res: _after_scan())
    # v2.5 engines may expose on_scan(result) (called after every scan) and tick() (every ~5 min)
    for name in ("report_card", "data_health", "quality", "risk", "investing", "journal", "brokerage", "story",
                 "charting", "screener", "book", "flow", "rules", "edge", "market_lab"):
        try:
            eng = importlib.import_module(f"stockfinder.engine.{name}")
        except ModuleNotFoundError:
            continue
        if hasattr(eng, "on_scan"):
            jobs.runner.listeners.append(eng.on_scan)
        if hasattr(eng, "tick"):
            jobs.TICKS.append(eng.tick)
    import threading
    threading.Thread(target=_prewarm, daemon=True, name="prewarm").start()


def _k(name: str) -> str:
    """Cache key, separated for demo vs live so they never mix."""
    return ("demo:" if DEMO_MODE else "live:") + name


def _prewarm() -> None:
    """Fill every screen's cache in the background right after launch, so the
    first click on any tab is instant instead of waiting on the network."""
    import time as _t
    _t.sleep(1.5)
    for fn in (_pulse_data, _rotation_data, _earnings_cal, _crypto_data, _buzz_data,
               _perf_data, _sources_data, _tuning_data):
        try:
            fn(warm=True)
        except Exception:
            pass
    try:   # holdings + watchlist prices
        tks = list({h["ticker"] for h in db.list_holdings()} | {w["ticker"] for w in db.list_watch()})
        if tks and not DEMO_MODE:
            market.quotes(tks)
    except Exception:
        pass


def _after_scan() -> None:
    """New scan = new rows: mark derived caches stale and re-warm them."""
    cache.invalidate("live:movers", "demo:movers", _k("smart"), _k("buzz"), _k("perf"), _k("tuning"), _k("sources"),
                     _k("pulse"), _k("rotation"))
    import threading
    threading.Thread(target=_prewarm_after, daemon=True).start()


def _prewarm_after() -> None:
    for fn in (_pulse_data, _rotation_data, _buzz_data, _perf_data, _sources_data, _tuning_data):
        try:
            fn(warm=True)
        except Exception:
            pass


def _demo_quote(t: str):
    from .seed.sample_data import SAMPLE_QUOTES
    q = SAMPLE_QUOTES.get(t.upper())
    return {"ticker": t.upper(), **q} if q else None


def _qfn():
    return _demo_quote if DEMO_MODE else market.quote


# Heavy per-ticker detail the list views never show. The drawer gets the full
# row from /api/ticker, so the list payload drops from ~550 KB to a fraction.
_HEAVY = ("sample_posts", "news", "insider_trades", "congress_trades", "risk_reasons",
          "components")


def _slim(r: dict) -> dict:
    out = {k: v for k, v in r.items() if k not in _HEAVY}
    if r.get("spark"):
        out["spark"] = [round(x, 2) if isinstance(x, float) else x for x in r["spark"]]
    return out


def _slim_degen(r: dict) -> dict:
    out = _slim(r)
    out["risk_reasons"] = r.get("risk_reasons")   # degen cards show these
    return out


def _latest_rows() -> list[dict]:
    res = jobs.runner.result
    if res.get("all"):
        return res["all"]
    latest = db.latest_scan("full")
    return latest["rows"] if latest else []


def _optnum(v):
    if v in (None, "", "null"):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ meta -----
@app.get("/api/health")
async def api_health() -> dict:
    return {"app": "stockfinder", "version": __version__, "demo": DEMO_MODE}


@app.post("/api/ui/show")
async def api_ui_show() -> dict:
    """A second launch of the .exe calls this to focus the running window."""
    if SHOW_WINDOW:
        try:
            SHOW_WINDOW()
        except Exception:
            pass
    return {"ok": True}


@app.post("/api/app/shortcuts")
async def api_app_shortcuts() -> dict:
    from . import desktop_os
    if not desktop_os.is_windows():
        return {"ok": False, "error": "Shortcuts are a Windows feature."}
    res = await asyncio.to_thread(desktop_os.install_shortcuts)
    return {"ok": any(res.values()), **res}


# ---------------------------------------------------------------- scanning ---
@app.post("/api/scan")
async def api_scan(depth: str | None = None) -> dict:
    started = jobs.runner.start(DEMO_MODE, depth, trigger="manual")
    return {"started": started, "status": jobs.runner.status()}


@app.get("/api/scan/status")
async def api_scan_status() -> dict:
    st = jobs.runner.status()
    res = jobs.runner.result
    if not st["running"] and res:
        st["summary"] = res.get("summary")
        st["alerts_fired"] = res.get("alerts_fired", [])
    return st


@app.get("/api/recommendations")
async def api_recommendations() -> dict:
    res = jobs.runner.result
    if res:
        return {"recommendations": [_slim(r) for r in res.get("recommendations", [])],
                "degen_plays": [_slim_degen(r) for r in res.get("degen_plays", [])],
                "summary": res.get("summary", {}), "stale": False}
    latest = db.latest_scan("full")
    if latest:
        rows = latest["rows"]
        import json
        try:
            summ = json.loads(latest["scan"].get("summary") or "{}")
        except Exception:
            summ = {}
        summ["ran_at"] = latest["scan"].get("ran_at")
        return {"recommendations": [_slim(r) for r in rows if not r.get("is_degen")],
                "degen_plays": [_slim_degen(r) for r in rows if r.get("is_degen")],
                "summary": summ, "stale": True}
    return {"recommendations": [], "degen_plays": [], "summary": {}, "stale": True}


@app.get("/api/scans")
async def api_scans() -> dict:
    return {"scans": db.recent_scans(40)}


@app.get("/api/changes")
async def api_changes() -> dict:
    """What moved between the last two scans: new names, upgrades, surges."""
    cur, prev, meta = db.last_two_scans("full")
    if not cur or not prev:
        return {"ready": False, "note": "Needs two scans to compare."}
    order = ["Avoid", "Neutral", "Watch", "Buy", "Strong Buy"]
    p = {r["ticker"]: r for r in prev}
    new, up, down, surge, gone = [], [], [], [], []
    for r in cur:
        o = p.get(r["ticker"])
        slim = {"ticker": r["ticker"], "rating": r.get("rating"), "score": r.get("score"),
                "price": r.get("price"), "is_degen": r.get("is_degen")}
        if not o:
            if r.get("score", 0) >= 45 or r.get("is_degen"):
                new.append(slim)
            continue
        d = (r.get("score") or 0) - (o.get("score") or 0)
        ri, oi = (order.index(r["rating"]) if r.get("rating") in order else 0,
                  order.index(o["rating"]) if o.get("rating") in order else 0)
        item = {**slim, "delta": round(d, 1), "from": o.get("rating")}
        if ri > oi:
            up.append(item)
        elif ri < oi:
            down.append(item)
        pm, cm = o.get("mentions") or 0, r.get("mentions") or 0
        if pm and cm >= max(5, pm * 2):
            surge.append({**slim, "mentions": cm, "prev_mentions": pm})
    cur_t = {r["ticker"] for r in cur}
    gone = [{"ticker": t, "rating": o.get("rating")} for t, o in p.items()
            if t not in cur_t and o.get("rating") in ("Buy", "Strong Buy")]
    key = lambda x: -abs(x.get("delta", 0))  # noqa: E731
    return {"ready": True, "since": meta.get("prev_ran_at"),
            "new": sorted(new, key=lambda x: -(x["score"] or 0))[:8],
            "upgrades": sorted(up, key=key)[:8], "downgrades": sorted(down, key=key)[:8],
            "surges": sorted(surge, key=lambda x: -x["mentions"] / max(1, x["prev_mentions"]))[:8],
            "dropped": gone[:8]}


@app.get("/api/session")
def api_session() -> dict:
    """Market clock: session (incl. 23/5 overnight), holiday/early-close notes."""
    return jobs.session_payload()


@app.get("/api/scheduler")
async def api_scheduler() -> dict:
    return scheduler.info()


# ------------------------------------------------------------------ ticker ---
@app.get("/api/ticker/{ticker}")
async def api_ticker(ticker: str, deep: bool = True) -> dict:
    tk = ticker.upper().strip()
    q = (_demo_quote(tk) or bars.demo_quote(tk)) if DEMO_MODE else await asyncio.to_thread(market.quote, tk)
    row = next((r for r in _latest_rows() if r.get("ticker") == tk), None)
    out: dict[str, Any] = {"ticker": tk, "quote": q, "signal": row,
                           "history": db.ticker_history(tk), "series": db.mention_series(tk)}
    if deep and not DEMO_MODE:
        from .sources import apify, sec, yahoo_plus

        def gather():
            # three independent sites: fetch them side by side, not in a row
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=3) as pool:
                ff = pool.submit(yahoo_plus.fundamentals, tk)
                fo = pool.submit(yahoo_plus.options_flow, tk)
                fs = pool.submit(sec.insider_activity, tk) \
                    if CONFIG["extras"].get("sec_insiders") else None

                def res(fut):
                    try:
                        return fut.result() if fut else {}
                    except Exception:
                        return {}
                return res(ff), res(fo), res(fs)
        f, o, s = await asyncio.to_thread(gather)
        out.update(fundamentals=f, options=o, sec=s)
        out["social"] = [p for p in apify.social_feed(1000)
                         if tk in (p.get("tagged_symbols") or [])
                         or f"${tk}" in (p.get("text", "") + p.get("title", "")).upper()][:12]
    elif DEMO_MODE:
        from .seed import demo_v2
        out.update(demo_v2.ticker_extras(tk))
    return out


@app.get("/api/search")
async def api_search(q: str) -> dict:
    tk = q.upper().strip().lstrip("$")
    if not tk:
        return {"results": []}
    rows = [r for r in _latest_rows() if r["ticker"].startswith(tk)
            or (r.get("name") or "").upper().startswith(tk)][:8]
    results = [{"ticker": r["ticker"], "name": r.get("name"), "price": r.get("price"),
                "rating": r.get("rating"), "score": r.get("score")} for r in rows]
    if not any(r["ticker"] == tk for r in results) and tk.replace(".", "").isalpha() and len(tk) <= 6:
        quote = _demo_quote(tk) if DEMO_MODE else await asyncio.to_thread(market.quote, tk)
        if quote:
            results.insert(0, {"ticker": tk, "name": None, "price": quote.get("price"),
                               "rating": None, "score": None})
    return {"results": results}


@app.post("/api/ai/brief/{ticker}")
async def api_ai_brief(ticker: str) -> dict:
    from . import integrations
    tk = ticker.upper()
    row = next((r for r in _latest_rows() if r.get("ticker") == tk), None)
    extra: dict[str, Any] = {}
    if not DEMO_MODE:
        from .sources import yahoo_plus
        extra["fundamentals"] = await asyncio.to_thread(yahoo_plus.fundamentals, tk)
        extra["quote"] = await asyncio.to_thread(market.quote, tk)
    return await asyncio.to_thread(integrations.ai_brief, tk, row, extra)


# ------------------------------------------------------------- dashboards ----
def _pulse_data(warm: bool = False):
    if DEMO_MODE:
        from .seed import demo_v2
        return demo_v2.PULSE
    from .sources import macro
    f = cache.warm if warm else cache.get
    return f(_k("pulse"), 120, macro.pulse, True)


@app.get("/api/pulse")
async def api_pulse() -> dict:
    return await asyncio.to_thread(_pulse_data)


@app.get("/api/buzz")
async def api_buzz() -> dict:
    """Social buzz: ApeWisdom leaderboard, StockTwits trending, Apify feed."""
    rows = _latest_rows()
    platforms = {p: sorted([r for r in rows if r.get(f"{p}_mentions")],
                           key=lambda r: r[f"{p}_mentions"], reverse=True)[:15]
                 for p in ("x", "tiktok", "youtube", "stocktwits")}
    slim = {p: [{"ticker": r["ticker"], "mentions": r[f"{p}_mentions"],
                 "sentiment": r.get("social_sentiment"), "price": r.get("price"),
                 "day": r.get("day_change_pct")} for r in v] for p, v in platforms.items()}
    if DEMO_MODE:
        from .seed import demo_v2
        return {**demo_v2.BUZZ, "by_platform": slim}
    from .sources import apify
    d = await asyncio.to_thread(_buzz_data)
    return {**d, "by_platform": slim, "apify_configured": apify.configured()}


def _buzz_data(warm: bool = False):
    if DEMO_MODE:
        return {}
    from .sources import apewisdom, apify

    def gather():
        ape = apewisdom.trending("all-stocks", pages=1)[:40]
        movers = sorted([r for r in ape if r.get("mentions_24h_ago")],
                        key=lambda r: r.get("mention_change_pct") or 0, reverse=True)[:12]
        return {"apewisdom": ape, "ape_movers": movers, "feed": apify.social_feed(150)}
    f = cache.warm if warm else cache.get
    return f(_k("buzz"), 300, gather, True)


@app.get("/api/smartmoney")
async def api_smartmoney() -> dict:
    rows = _latest_rows()
    insider, congress, flow = [], [], []
    for r in rows:
        for t in r.get("insider_trades") or []:
            insider.append({**t, "ticker": r["ticker"], "price_now": r.get("price")})
        for t in r.get("congress_trades") or []:
            congress.append({**t, "ticker": r["ticker"], "price_now": r.get("price")})
        o = r.get("options") or {}
        if o.get("unusual_count"):
            flow.append({"ticker": r["ticker"], "price": r.get("price"), **o})
    if not DEMO_MODE:
        from .sources import apify
        trade_jobs = apify.cached("trades", max_age_hours=24 * 7)
        seen = {(t["ticker"], t.get("who"), t.get("date"), t.get("side")) for t in insider + congress}
        jobs_cfg = CONFIG["apify"]["jobs"]
        for job, items in trade_jobs.items():
            bucket = congress if jobs_cfg.get(job, {}).get("source") == "congress" else insider
            for t in items:
                k = (t["ticker"], t.get("who"), t.get("date"), t.get("side"))
                if k not in seen:
                    seen.add(k)
                    bucket.append(t)
    else:
        from .seed import demo_v2
        insider = insider or demo_v2.INSIDERS
        congress = congress or demo_v2.CONGRESS
        flow = flow or demo_v2.FLOW
    key = lambda t: str(t.get("date") or "")  # noqa: E731
    leaders = sorted([r for r in rows if r.get("smart_money")],
                     key=lambda r: r["smart_money"], reverse=True)
    return {"insider": sorted(insider, key=key, reverse=True)[:150],
            "congress": sorted(congress, key=key, reverse=True)[:150],
            "flow": sorted(flow, key=lambda f: (f.get("unusual_call_premium") or 0)
                           + (f.get("unusual_put_premium") or 0), reverse=True)[:40],
            "leaders": [{"ticker": r["ticker"], "smart_money": r["smart_money"],
                         "notes": r.get("smart_notes"), "score": r.get("score"),
                         "rating": r.get("rating"), "price": r.get("price")}
                        for r in leaders[:15]],
            "laggards": [{"ticker": r["ticker"], "smart_money": r["smart_money"],
                          "notes": r.get("smart_notes")} for r in leaders[-8:][::-1]
                         if r["smart_money"] < 0]}


@app.get("/api/earnings")
async def api_earnings(days: int = 7) -> dict:
    rows = await asyncio.to_thread(_earnings_cal, False, max(1, min(days, 21)))
    held = {h["ticker"] for h in db.list_holdings()}
    watch = {w["ticker"] for w in db.list_watch()}
    sig = {r["ticker"]: r for r in _latest_rows()}
    out = []
    for r in rows:
        s = sig.get(r["ticker"])
        out.append({**r, "held": r["ticker"] in held, "watched": r["ticker"] in watch,
                    "signal_score": s.get("score") if s else None,
                    "rating": s.get("rating") if s else None})
    return {"earnings": out, "mine": [r for r in out if r["held"] or r["watched"]
                                      or r["signal_score"] is not None]}


def _earnings_cal(warm: bool = False, days: int = 14):
    if DEMO_MODE:
        from .seed import demo_v2
        return demo_v2.EARNINGS
    from .sources import calendars
    # always fetch the 14-day window once; shorter views just filter it
    f = cache.warm if warm else cache.get
    rows = f(_k("earn_cal"), 3 * 3600, lambda: calendars.upcoming(14), True) or []
    if days < 14:
        from datetime import date, timedelta
        cut = (date.today() + timedelta(days=days)).isoformat()
        rows = [r for r in rows if (r.get("date") or "") <= cut]
    return rows


@app.post("/api/earnings/moves")
async def api_earnings_moves(req: Request) -> dict:
    """Implied vs typical move for up to 30 calendar rows the UI is showing."""
    body = await req.json()
    rows = [r for r in (body.get("rows") or []) if r.get("ticker") and r.get("date")][:30]
    if DEMO_MODE:
        from .seed import demo_v2
        return {"moves": demo_v2.earnings_moves(rows)}
    from concurrent.futures import ThreadPoolExecutor

    from .sources import earnings_moves

    def go():
        with ThreadPoolExecutor(max_workers=5) as pool:
            return [x for chunk in pool.map(lambda r: earnings_moves.enrich([r]), rows)
                    for x in chunk]
    return {"moves": await asyncio.to_thread(go)}


@app.get("/api/earnings/results")
async def api_earnings_results() -> dict:
    """Past reports we snapshotted: implied vs actual move."""
    if DEMO_MODE:
        from .seed import demo_v2
        rows = demo_v2.EARNINGS_RESULTS
    else:
        from .sources import earnings_moves
        await asyncio.to_thread(earnings_moves.settle_due)
        rows = db.earnings_settled(100)
    for r in rows:
        if r.get("implied_pct") and r.get("actual_pct") is not None:
            r["beat_implied"] = abs(r["actual_pct"]) > r["implied_pct"]
    n = len([r for r in rows if "beat_implied" in r])
    over = sum(1 for r in rows if r.get("beat_implied"))
    return {"results": rows, "count": n,
            "moved_more_pct": round(100 * over / n, 1) if n else None}


@app.get("/api/rotation")
async def api_rotation() -> dict:
    return await asyncio.to_thread(_rotation_data)


def _rotation_data(warm: bool = False):
    from .engine import rotation
    if DEMO_MODE:
        from .seed import demo_v2
        log = demo_v2.ROTATION_LOG
    else:
        log = db.kv_get("rotation_log") or []
    pulse = _pulse_data(warm=False) if not warm else (_pulse_data(warm=True) or _pulse_data())
    rows = rotation.compute(pulse or {})
    return {"sectors": rows, "log": list(reversed(log))[:25],
            "threshold": CONFIG["rotation"].get("threshold_pct", 2.5),
            "describe": [rotation.describe(e) for e in reversed(log[-25:])]}


@app.get("/api/backtest/sources")
async def api_backtest_sources(min_age_hours: float = 12.0) -> dict:
    return await asyncio.to_thread(_sources_data)


def _history_tickers() -> list[str]:
    with db.get_conn() as conn:
        return [r[0] for r in conn.execute("SELECT DISTINCT ticker FROM signals")]


def _prefetch_quotes() -> None:
    """Price every ticker in history at once (12 parallel) before the
    analyses below ask for them one by one; they then hit the warm cache."""
    if not DEMO_MODE:
        market.quotes(_history_tickers(), max_workers=12)


def _sources_data(warm: bool = False):
    from .engine import source_backtest

    def run():
        _prefetch_quotes()
        return source_backtest.analyse(_qfn(), 12.0)
    f = cache.warm if warm else cache.get
    return f(_k("sources"), 900, run, True)


@app.get("/api/crypto")
async def api_crypto() -> dict:
    return await asyncio.to_thread(_crypto_data)


def _crypto_data(warm: bool = False):
    if DEMO_MODE:
        from .seed import demo_v2
        return demo_v2.CRYPTO
    from .sources import crypto
    f = cache.warm if warm else cache.get
    return f(_k("crypto"), 300, crypto.snapshot, True)


# --------------------------------------------------------------- portfolio ---
@app.get("/api/portfolio")
async def api_portfolio() -> dict:
    return await asyncio.to_thread(portfolio_engine.value_portfolio, _qfn())


@app.post("/api/portfolio/add")
async def api_portfolio_add(req: Request) -> dict:
    body = await req.json()
    try:
        hid = db.add_holding(
            ticker=body["ticker"], shares=float(body["shares"]),
            cost_basis=float(body.get("cost_basis", 0) or 0),
            bought_at=body.get("bought_at"),
            take_profit_pct=_optnum(body.get("take_profit_pct")),
            stop_loss_pct=_optnum(body.get("stop_loss_pct")),
            trailing_stop_pct=_optnum(body.get("trailing_stop_pct")),
            notes=body.get("notes", ""))
    except (KeyError, ValueError) as e:
        raise HTTPException(400, f"Invalid holding: {e}")
    return {"id": hid, "ok": True}


@app.post("/api/portfolio/update/{hid}")
async def api_portfolio_update(hid: int, req: Request) -> dict:
    body = await req.json()
    allowed = {"shares", "cost_basis", "take_profit_pct", "stop_loss_pct",
               "trailing_stop_pct", "notes", "bought_at"}
    db.update_holding(hid, **{k: v for k, v in body.items() if k in allowed})
    return {"ok": True}


@app.delete("/api/portfolio/{hid}")
async def api_portfolio_delete(hid: int) -> dict:
    db.delete_holding(hid)
    return {"ok": True}


@app.post("/api/portfolio/import")
async def api_portfolio_import(req: Request) -> dict:
    body = await req.json()
    text = body.get("csv", "")
    if not text:
        raise HTTPException(400, "No CSV content")
    return portfolio_engine.import_csv(text)


# /api/alpaca/sync moved to routes_brokerage.py (Alpaca is one brokerage provider now)


# --------------------------------------------------------------- watchlist ---
@app.get("/api/watchlist")
async def api_watchlist() -> dict:
    rows = db.list_watch()
    sig = {r["ticker"]: r for r in _latest_rows()}
    qfn = _qfn()
    def fetch():
        from concurrent.futures import ThreadPoolExecutor
        tks = [r["ticker"] for r in rows]
        if not tks:
            return {}
        with ThreadPoolExecutor(max_workers=min(8, len(tks))) as pool:
            return dict(zip(tks, pool.map(lambda t: qfn(t) or {}, tks)))
    quotes = await asyncio.to_thread(fetch)
    for r in rows:
        q = quotes.get(r["ticker"], {})
        s = sig.get(r["ticker"]) or {}
        r.update(price=q.get("price"), day_change_pct=q.get("day_change_pct"),
                 spark=(q.get("spark") or [])[-30:], score=s.get("score"),
                 rating=s.get("rating"), mentions=s.get("mentions"))
        if r.get("target_price") and q.get("price"):
            r["to_target_pct"] = round((r["target_price"] / q["price"] - 1) * 100, 2)
    return {"watchlist": rows}


@app.post("/api/watchlist/add")
async def api_watch_add(req: Request):
    body = await req.json()
    from .engine import watchdesk
    try:
        tk = watchdesk.clean_ticker(body.get("ticker"))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    given: dict[str, Any] = {}          # a field that isn't sent keeps what's saved
    if "target_price" in body:
        given["target_price"] = _optnum(body["target_price"])
        if given["target_price"] is None and body["target_price"] not in (None, "", "null"):
            return JSONResponse({"error": "Target should be a price."}, status_code=400)
    if "note" in body:
        given["note"] = str(body["note"] or "").strip()[:1000]
    db.add_watch(tk, **given)
    watchdesk.on_add(tk)
    return {"ok": True}


@app.delete("/api/watchlist/{ticker}")
async def api_watch_delete(ticker: str) -> dict:
    db.delete_watch(ticker)
    return {"ok": True}


# ------------------------------------------------------------------ alerts ---
@app.get("/api/alerts")
async def api_alerts() -> dict:
    from .engine import rules
    await asyncio.to_thread(rules.purge_demo)
    return {"alerts": db.list_alerts(include_ack=False)}


@app.post("/api/alerts/ack/{alert_id}")
async def api_alerts_ack(alert_id: int) -> dict:
    db.ack_alert(alert_id)
    return {"ok": True}


@app.get("/api/performance")
async def api_performance(min_age_hours: float = 12.0) -> dict:
    return await asyncio.to_thread(_perf_data)


def _perf_data(warm: bool = False):
    from .engine import performance

    def run():
        _prefetch_quotes()
        return performance.evaluate(_qfn(), 12.0)
    f = cache.warm if warm else cache.get
    return f(_k("perf"), 900, run, True)


@app.get("/api/export/{what}")
async def api_export(what: str):
    buf = io.StringIO()
    if what in ("recommendations", "degen"):
        rows = [r for r in _latest_rows() if bool(r.get("is_degen")) == (what == "degen")]
        cols = ["ticker", "name", "rating", "score", "price", "day_change_pct", "mentions",
                "x_mentions", "tiktok_mentions", "youtube_mentions", "ape_mentions",
                "social_sentiment", "news_sentiment", "momentum", "smart_money", "chg_1mo",
                "rel_volume", "short_pct_float", "market_cap", "risk_tier", "risk_score"]
    elif what == "portfolio":
        rows = (await asyncio.to_thread(portfolio_engine.value_portfolio, _qfn()))["holdings"]
        cols = ["ticker", "shares", "cost_basis", "price", "market_value", "cost",
                "unrealized", "unrealized_pct", "day_change_pct", "weight_pct"]
    else:
        raise HTTPException(404, "Unknown export")
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow(r)
    return Response(content=buf.getvalue(), media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="stockfinder_{what}.csv"'})


@app.get("/api/tuning")
async def api_tuning() -> dict:
    return await asyncio.to_thread(_tuning_data)


def _tuning_fresh() -> dict:
    from .engine import report_card
    return report_card.tuning_analysis(report_card._app_quote_fn(), report_card._app_bars_fn())


def _tuning_data(warm: bool = False):
    f = cache.warm if warm else cache.get
    # "_v2": results saved by older versions weren't validated the same way
    return f(_k("tuning_v2"), 900, _tuning_fresh, True)


def _tuning_refused(why: str) -> JSONResponse:
    cache.invalidate(_k("tuning"))
    return JSONResponse(status_code=409, content={"error": f"Not applied: {why}"})   # the page shows "error"


def _tuning_apply(weights: dict):
    """Write the suggested weights, after re-running the check on current data:
    the panel may be showing an older result than the one that holds now."""
    from .engine import tuning
    try:
        sent = {c: float(weights.get(c, 0.0)) for c in tuning.COMPONENTS}
    except (TypeError, ValueError):
        raise HTTPException(400, "Weights should be numbers")
    now = _tuning_fresh()
    if not now.get("validated"):
        return _tuning_refused(now.get("reason") or "these weights have not been validated.")
    if not all(abs(sent[c] - now["suggested"][c]) <= 1e-4 for c in tuning.COMPONENTS):
        return _tuning_refused("the suggestion has changed since this page loaded. Review the new one first.")
    try:
        res = tuning.apply_weights(now["suggested"])
    except Exception as e:
        raise HTTPException(500, f"Could not write config: {e}")
    cache.invalidate(_k("tuning"))
    _tuning_data(warm=True)      # so the panel reloads against the new weights
    return res


@app.post("/api/tuning/apply")
async def api_tuning_apply(req: Request):
    body = await req.json()
    weights = body.get("weights") if isinstance(body, dict) else None
    if not isinstance(weights, dict) or not weights:
        raise HTTPException(400, "No weights supplied")
    return await asyncio.to_thread(_tuning_apply, weights)


# --------------------------------------------------------------- settings ----
def _settings_view() -> dict:
    view: dict[str, Any] = {}
    for sec_name in ("apify", "extras", "keys", "notify", "schedule", "app", "weights",
                     "thresholds", "degen", "alerts", "stocktwits", "rotation", "brokerage"):
        view[sec_name] = {k: v for k, v in (CONFIG.get(sec_name) or {}).items() if k != "jobs"}
    for sec_name, key in SECRET_PATHS:
        val = CONFIG[sec_name].get(key) or ""
        view[sec_name][key] = masked(val)
        view[sec_name][key + "_set"] = bool(val)
    view["scan"] = {"depth": CONFIG["scan"].get("depth"),
                    "max_tickers_scored": CONFIG["scan"].get("max_tickers_scored"),
                    "universe_extra_tickers": CONFIG["scan"].get("universe_extra_tickers")}
    view["reddit"] = {"serious_subs": CONFIG["reddit"]["serious_subs"],
                      "degen_subs": CONFIG["reddit"]["degen_subs"]}
    return view


@app.get("/api/settings")
async def api_settings() -> dict:
    return _settings_view()


@app.post("/api/settings")
async def api_settings_save(req: Request) -> dict:
    body = await req.json()
    if not isinstance(body, dict):
        raise HTTPException(400, "Expected an object")
    allowed = {"apify", "extras", "keys", "notify", "schedule", "app", "weights",
               "thresholds", "degen", "alerts", "scan", "reddit", "stocktwits", "rotation", "brokerage"}
    patch = {k: v for k, v in body.items() if k in allowed and isinstance(v, dict)}
    # a masked secret coming back unchanged means "keep the stored one"
    for sec_name, key in SECRET_PATHS:
        v = (patch.get(sec_name) or {}).get(key)
        if isinstance(v, str) and v.startswith("•"):
            patch[sec_name].pop(key, None)
    for sec_name in patch:
        for k in [k for k in patch[sec_name] if k.endswith("_set")]:
            patch[sec_name].pop(k)
    if "apify" in patch:
        patch["apify"].pop("jobs", None)  # jobs have their own endpoint
    save_user_config(patch)
    if "app" in patch and "launch_at_startup" in patch["app"]:
        from . import desktop_os
        desktop_os.set_startup(bool(patch["app"]["launch_at_startup"]))
    return {"ok": True, "settings": _settings_view()}


@app.get("/api/apify/jobs")
async def api_apify_jobs() -> dict:
    from .sources import apify
    return {"configured": apify.configured(), "jobs": apify.status()}


@app.post("/api/apify/job/{name}")
async def api_apify_job_save(name: str, req: Request) -> dict:
    body = await req.json()
    allowed = {"label", "kind", "source", "enabled", "actor", "every_minutes",
               "max_items", "input", "fallback_only"}
    job = {k: v for k, v in body.items() if k in allowed}
    if job.get("kind") and job["kind"] not in ("social", "trades"):
        raise HTTPException(400, "kind must be social or trades")
    save_user_config({"apify": {"jobs": {name: job}}})
    return {"ok": True}


@app.delete("/api/apify/job/{name}")
async def api_apify_job_delete(name: str) -> dict:
    # disabling is the safe "delete": defaults would resurrect a removed key
    save_user_config({"apify": {"jobs": {name: {"enabled": False}}}})
    return {"ok": True}


@app.post("/api/apify/run/{name}")
async def api_apify_run(name: str) -> dict:
    from .sources import apify
    job = (CONFIG["apify"].get("jobs") or {}).get(name)
    if not job:
        raise HTTPException(404, "No such job")
    if not apify.configured():
        return {"ok": False, "error": "Set your Apify token first (Settings → Apify)."}
    top = [r["ticker"] for r in _latest_rows()[:40]]
    return await asyncio.to_thread(apify.run_job, name, job, top)


@app.get("/api/apify/usage")
async def api_apify_usage() -> dict:
    from .sources import apify
    return await asyncio.to_thread(apify.account_usage)


@app.post("/api/notify/test")
async def api_notify_test() -> dict:
    from . import integrations
    sent = await asyncio.to_thread(
        integrations.notify, "StockFinder test",
        "If you can read this, notifications work. 📈", "buy")
    return {"sent": sent}


@app.get("/api/config")
async def api_config() -> dict:
    from .sources import apify
    return {"weights": CONFIG["weights"], "thresholds": CONFIG["thresholds"],
            "degen": CONFIG["degen"], "alerts": CONFIG["alerts"],
            "demo_mode": DEMO_MODE, "version": __version__,
            "depths": list(DEPTH_PRESETS.keys()),
            "depth": CONFIG["scan"].get("depth", "standard"),
            "desktop": SHOW_WINDOW is not None,
            "sources": {
                "serious_subs": len(CONFIG["reddit"]["serious_subs"]),
                "degen_subs": len(CONFIG["reddit"]["degen_subs"]),
                "news_feeds": len(CONFIG["news"]["market_feeds"]),
                "stocktwits": CONFIG["stocktwits"].get("enabled", False),
                "apify": apify.configured(),
                "apify_jobs": sum(1 for j in CONFIG["apify"]["jobs"].values() if j.get("enabled")),
                "finnhub": bool(CONFIG["keys"].get("finnhub")),
                "anthropic": bool(CONFIG["keys"].get("anthropic")),
                "alpaca": bool(CONFIG["keys"].get("alpaca_key")),
            }}


# -------------------------------------------------------------- static UI ----
_index_memo: dict[str, Any] = {}


def _index_html() -> str:
    """index.html with every /static/*.js and *.css URL stamped by its file's mtime (?v=…).
    The browser may then keep those files for a week without asking the server
    again, and any edit/upgrade changes the stamp so it refetches."""
    import re
    idx = WEB_DIR / "index.html"
    html = idx.read_text(encoding="utf-8")
    scripts = re.findall(r'/static/([\w./-]+\.(?:js|css))"', html)
    key = (int(idx.stat().st_mtime),) + tuple(
        int((WEB_DIR / s).stat().st_mtime) if (WEB_DIR / s).exists() else 0 for s in scripts)
    if _index_memo.get("k") != key:
        for s_, m in zip(scripts, key[1:]):
            html = html.replace(f'/static/{s_}"', f'/static/{s_}?v={m}"')
        _index_memo.update(k=key, html=html)
    return _index_memo["html"]


@app.get("/")
async def index() -> Response:
    return Response(_index_html(), media_type="text/html",
                    headers={"Cache-Control": "no-cache"})


@app.get("/manifest.webmanifest")
async def manifest() -> FileResponse:
    return FileResponse(WEB_DIR / "manifest.webmanifest",
                        media_type="application/manifest+json")


@app.get("/sw.js")
async def service_worker() -> FileResponse:
    return FileResponse(WEB_DIR / "sw.js", media_type="application/javascript",
                        headers={"Cache-Control": "no-cache"})


class _CachedStatic(StaticFiles):
    """Static files the browser may reuse for a week (URLs are mtime-stamped)."""
    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        if resp.status_code == 200:
            resp.headers["Cache-Control"] = "public, max-age=604800"
        return resp


app.mount("/static", _CachedStatic(directory=str(WEB_DIR)), name="static")


@app.exception_handler(Exception)
async def _err(_: Request, exc: Exception):
    import traceback
    traceback.print_exception(type(exc), exc, exc.__traceback__)
    return JSONResponse(status_code=500, content={"error": f"{type(exc).__name__}: {exc}"})
