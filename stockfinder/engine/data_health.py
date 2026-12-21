"""Data health — garbage in, garbage out.

Shows exactly what every data source delivered in each scan, flags sources
that went quiet or look degraded, and rolls it all into a 0-100 *scan trust
score* for the latest scan.

Inputs (read-only):
* ``scans`` table summaries (per-source counts written by ``scan.run_scan``)
* ``signals`` table (how many scored tickers actually got a price)
* ``apify_runs`` table (per-job status, item counts, errors, stored rows)
* ``CONFIG`` (what is enabled / configured — secrets are only ever reduced to
  booleans here, never returned)

The core (:func:`evaluate`) is a pure function over plain dicts so it can be
fed either live DB history or the deterministic demo history below.
"""
from __future__ import annotations

import copy
import json
import random
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from statistics import median
from typing import Any

from .. import db
from ..config import CONFIG, DEFAULTS, DEPTH_PRESETS

OK, DEGRADED, DOWN, OFF = "ok", "degraded", "down", "off"
CREDIT = {OK: 1.0, DEGRADED: 0.5, DOWN: 0.0}
FALLBACK_CREDIT = 0.5          # Reddit blocked but ApeWisdom / Apify fallback delivered
SERIES_LEN = 16                # points per sparkline

# How much each source feeds the score (relative). Apify jobs share a pool.
SCAN_SOURCES: list[dict[str, Any]] = [
    {"id": "reddit", "label": "Reddit (direct)", "group": "Social chatter", "weight": 18,
     "feeds": "Mentions, velocity & social sentiment", "unit": "posts + comments",
     "link": None},
    {"id": "apewisdom", "label": "ApeWisdom", "group": "Social chatter", "weight": 10,
     "feeds": "Reddit/4chan mention counts (covers Reddit blocks)", "unit": "tickers",
     "link": "settings-free"},
    {"id": "stocktwits", "label": "StockTwits", "group": "Social chatter", "weight": 10,
     "feeds": "Mentions, bull/bear tags, trending", "unit": "messages",
     "link": "settings-free"},
    {"id": "news", "label": "News headlines", "group": "News", "weight": 12,
     "feeds": "News sentiment & ticker discovery", "unit": "headlines", "link": None},
    {"id": "prices", "label": "Price quotes", "group": "Market data", "weight": 20,
     "feeds": "Momentum, price filters, alerts", "unit": "tickers priced", "link": None},
    {"id": "fundamentals", "label": "Fundamentals (Yahoo)", "group": "Market data",
     "weight": 8, "feeds": "Short %, float, analyst targets, earnings dates",
     "unit": "tickers", "link": "settings-free"},
    {"id": "options", "label": "Options flow", "group": "Smart money", "weight": 6,
     "feeds": "Unusual options → smart-money score", "unit": "chains",
     "link": "settings-free"},
    {"id": "sec", "label": "SEC insider filings", "group": "Smart money", "weight": 6,
     "feeds": "Form 4 insider buys/sells → smart-money score", "unit": "trades",
     "link": "settings-free"},
]
APIFY_SOCIAL_POOL = 16.0
APIFY_TRADES_POOL = 6.0

_TOKEN_ERR = re.compile(r"401|403|unauthori[sz]ed|token|user-or-token|authenticat", re.I)
_DATE_KEY = re.compile(r"date|since|from|start|end|days|after|before", re.I)


# ===================================================================== utils ==
def _demo() -> bool:
    try:
        from stockfinder import server
        return bool(getattr(server, "DEMO_MODE", False))
    except Exception:
        return False


def _quiet_after(cfg: dict | None = None) -> int:
    try:
        return max(1, int(((cfg or CONFIG).get("data_health") or {}).get("quiet_after_scans", 3)))
    except Exception:
        return 3


def _num(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _fmt(n: float | int | None) -> str:
    if n is None:
        return "—"
    n = float(n)
    return f"{n:,.0f}" if abs(n) >= 1 or n == 0 else f"{n:.2f}"


def _grade(score: float) -> tuple[str, str]:
    if score >= 90:
        return "A", "High"
    if score >= 75:
        return "B", "Good"
    if score >= 60:
        return "C", "Shaky"
    if score >= 45:
        return "D", "Low"
    return "F", "Very low"


def _short_err(err: str | None, n: int = 140) -> str:
    e = re.sub(r"\s+", " ", str(err or "")).strip()
    return e if len(e) <= n else e[: n - 1] + "…"


def _streak(values: list[float | None]) -> int:
    """Consecutive empty (0) values counted back from the newest; None = skipped."""
    n = 0
    for v in reversed(values):
        if v is None:
            continue
        if v > 0:
            break
        n += 1
    return n


# ====================================================== configured sources ==
def _enabled(cfg: dict, sid: str, depth: str | None) -> tuple[bool, str]:
    """(enabled, why-not) for a scan-fed source under the current config."""
    ex = cfg.get("extras") or {}
    dp = DEPTH_PRESETS.get(depth or "standard") or DEPTH_PRESETS["standard"]
    if sid == "apewisdom" and not ex.get("apewisdom"):
        return False, "Turned off in Settings → Free sources."
    if sid == "stocktwits":
        if not (cfg.get("stocktwits") or {}).get("enabled", True):
            return False, "Turned off in Settings → Free sources."
    if sid == "news" and not (cfg.get("news") or {}).get("scan_headlines_for_tickers", True):
        return False, "Headline mining is turned off in config."
    if sid == "fundamentals" and not ex.get("yahoo_fundamentals"):
        return False, "Turned off in Settings → Free sources."
    if sid == "options" and not ex.get("options_flow"):
        return False, "Turned off in Settings → Free sources."
    if sid == "sec" and not ex.get("sec_insiders"):
        return False, "Turned off in Settings → Free sources."
    if sid == "stocktwits" and not dp.get("stocktwits", True):
        return False, f"Not used at {depth} depth."
    if sid == "news" and not dp.get("news_scan", True):
        return False, f"Not used at {depth} depth."
    return True, ""


def _scan_value(sid: str, scan: dict, cfg: dict) -> tuple[float | None, float | None]:
    """(value, expected) of one source in one scan. value None = skipped."""
    s = scan.get("summary") or {}
    ok, _ = _enabled(cfg, sid, s.get("depth"))
    if not ok:
        return None, None
    found = int(_num(s.get("tickers_found")))
    dp = DEPTH_PRESETS.get(s.get("depth") or "standard") or DEPTH_PRESETS["standard"]
    ex = cfg.get("extras") or {}
    if sid == "reddit":
        return _num(s.get("posts_scanned")) + _num(s.get("comments_scanned")), None
    if sid == "apewisdom":
        return _num(s.get("apewisdom_tickers")), None
    if sid == "stocktwits":
        return _num(s.get("stocktwits_messages")), None
    if sid == "news":
        return _num(s.get("headlines_scanned")), None
    if sid == "prices":
        rows = scan.get("rows")
        if rows is None:
            rows = found
        if not rows:
            return 0.0, 0.0
        return _num(scan.get("priced", rows)), float(rows)
    if sid == "fundamentals":
        return _num(s.get("fundamentals_loaded")), float(min(found, int(dp.get("enrich_top", 40))))
    if sid == "options":
        return _num(s.get("options_scanned")), float(min(found, int(ex.get("options_tickers", 25))))
    if sid == "sec":
        return _num(s.get("sec_insider_trades")), None
    return None, None


_EMPTY_FIX = {
    "apewisdom": "ApeWisdom returned nothing. The site may be down or rate-limiting. It "
                 "usually recovers on its own. If it stays empty for a day, check that "
                 "apewisdom.io loads in your browser.",
    "stocktwits": "StockTwits returned no messages, usually because of rate limiting or a Cloudflare "
                  "block. Try a longer auto-scan interval or fewer extra symbols.",
    "news": "No headlines from any RSS feed. That's usually a network or firewall issue on this PC. "
            "Check your connection, VPN or antivirus web filter.",
    "prices": "Price lookups are failing. Yahoo may be rate limiting. Scan at a lower depth "
              "for a while (fewer tickers), or add a free Finnhub key in Settings → Keys.",
    "fundamentals": "Yahoo's quoteSummary is returning little. Its cookie/crumb session has "
                    "probably expired. Restarting StockFinder refreshes it.",
    "options": "Yahoo option chains are failing (rate limited or crumb expired). Restart "
               "the app, or lower 'options tickers' in Settings → Free sources.",
    "sec": "No Form 4 trades from SEC EDGAR. EDGAR rejects requests without a real contact, "
           "so put your email in 'SEC contact' (Settings → Free sources).",
}
_LOW_FIX = {
    "prices": _EMPTY_FIX["prices"],
    "fundamentals": _EMPTY_FIX["fundamentals"],
    "options": "Few option chains came back, so Yahoo is probably throttling. It usually "
               "recovers, and lowering 'options tickers' reduces the load.",
}


def _eval_scan_source(spec: dict, scans: list[dict], cfg: dict, quiet: int,
                      ctx: dict) -> dict:
    sid = spec["id"]
    latest = scans[-1] if scans else {}
    s = latest.get("summary") or {}
    out = {k: spec[k] for k in ("id", "label", "group", "weight", "feeds", "unit", "link")}
    out.update(kind="scan", series=[], value=None, value_label="—", last_success=None,
               consecutive_empty=0, fix=None, credit=None, covered_by_fallback=False)
    enabled, why = _enabled(cfg, sid, s.get("depth"))
    vals, exps = [], []
    for sc in scans:
        v, e = _scan_value(sid, sc, cfg)
        vals.append(v)
        exps.append(e)
        if v and v > 0:
            out["last_success"] = sc.get("ran_at")
    out["series"] = [v for v in vals[-SERIES_LEN:]]
    if not enabled or not scans or vals[-1] is None:
        out.update(status=OFF, reason=why or "Not used.", weight=spec["weight"])
        return out

    last, exp = vals[-1], exps[-1]
    streak = _streak(vals)
    out["consecutive_empty"] = streak
    out["value"] = last
    prev_nz = [v for v in vals[:-1][-10:] if v]
    typical = median(prev_nz) if prev_nz else None

    if sid == "reddit":
        posts, comments = int(_num(s.get("posts_scanned"))), int(_num(s.get("comments_scanned")))
        out["value_label"] = f"{posts:,} posts · {comments:,} comments"
        if s.get("reddit_blocked") or last == 0:
            ape_ok = ctx.get("apewisdom_ok")
            fb = ctx.get("reddit_fallback") or {}
            fb_ok = fb.get("status") == OK
            blocked = bool(s.get("reddit_blocked"))
            out["status"] = DOWN
            out["reason"] = (f"Reddit is blocking direct requests from your network: 0 posts "
                             f"{'for ' + str(streak) + ' scans in a row' if streak > 1 else 'this scan'}."
                             if blocked else "Reddit returned 0 posts this scan.")
            covered = [n for n, ok in (("ApeWisdom", ape_ok), ("the Apify Reddit fallback", fb_ok)) if ok]
            if covered:
                out["covered_by_fallback"] = True
                out["credit"] = FALLBACK_CREDIT
                out["reason"] += f" {' + '.join(covered)} {'is' if len(covered) == 1 else 'are'} covering Reddit."
            if not fb.get("job_enabled"):
                out["fix"] = ("Direct Reddit is blocked. Enable the reddit_fallback job in "
                              "Settings → Apify (it only runs while Reddit is blocked) and keep "
                              "ApeWisdom on.")
                out["link"] = "settings-apify"
            elif covered:
                out["fix"] = ("Nothing urgent: ApeWisdom + the Apify Reddit fallback cover it. "
                              "Keep the reddit_fallback job enabled; a VPN or Reddit API keys "
                              "(client id/secret) can restore direct access.")
                out["link"] = "settings-apify"
            else:
                out["fix"] = ("Reddit is blocked and the fallbacks aren't delivering either. "
                              "Check ApeWisdom and the reddit_fallback Apify job below.")
                out["link"] = "settings-apify"
            return out
    else:
        if exp is not None:
            out["value_label"] = f"{_fmt(last)} of {_fmt(exp)} {spec['unit']}"
        else:
            out["value_label"] = f"{_fmt(last)} {spec['unit']}"

    if last == 0:
        if sid == "sec" and streak < quiet:
            out.update(status=OK, reason="No insider trades this scan — that can be normal.")
            return out
        out["status"] = DOWN if streak >= quiet else DEGRADED
        out["reason"] = (f"Empty for {streak} scans in a row." if streak > 1
                         else "Returned nothing this scan.")
        if not out["last_success"]:
            out["reason"] += " It hasn't delivered anything in the recent history."
        out["fix"] = _EMPTY_FIX.get(sid)
        return out

    if exp:
        ratio = last / exp
        lo = 0.85 if sid == "prices" else 0.35 if sid == "fundamentals" else 0.2
        if ratio < lo:
            out["status"] = DEGRADED
            out["reason"] = f"Only {ratio * 100:.0f}% coverage ({_fmt(last)} of {_fmt(exp)})."
            out["fix"] = _LOW_FIX.get(sid)
            return out
    if typical and last < 0.25 * typical:
        out["status"] = DEGRADED
        out["reason"] = f"Dropped to {_fmt(last)} (usually ~{_fmt(typical)})."
        out["fix"] = ("A sharp drop is usually temporary rate limiting or a partial block, and it often "
                      "clears by the next scan. If it doesn't, space auto-scans further apart or scan "
                      "at a lower depth for a while.")
        return out
    out["status"] = OK
    out["reason"] = (f"Normal (usually ~{_fmt(typical)})." if typical else "Delivering.")
    return out


# =============================================================== Apify jobs ==
def _apify_configured(cfg: dict) -> bool:
    a = cfg.get("apify") or {}
    return bool((a.get("token") or "").strip()) and a.get("enabled", True)


def _eval_apify_job(name: str, job: dict, runs: list[dict], cfg: dict, quiet: int,
                    reddit_blocked: bool, weight: float) -> dict:
    src = job.get("source") or "web"
    out = {"id": "apify:" + name, "job": name, "label": job.get("label") or name,
           "group": "Apify jobs", "weight": weight, "kind": "apify",
           "feeds": ("Social chatter" if job.get("kind") == "social" else "Smart money")
           + f" ({src})", "unit": "items", "link": "settings-apify", "series": [],
           "value": None, "value_label": "—", "last_success": None, "consecutive_empty": 0,
           "fix": None, "credit": None, "covered_by_fallback": False,
           "actor": job.get("actor"), "max_items": job.get("max_items")}
    if not _apify_configured(cfg):
        out.update(status=OFF, reason="No Apify token configured.",
                   fix="Add your Apify token in Settings → Apify to pull X, TikTok, YouTube and congress data.")
        return out
    if not job.get("enabled"):
        out.update(status=OFF, reason="Job disabled in Settings → Apify.")
        return out
    if job.get("fallback_only") and not reddit_blocked:
        out.update(status=OFF, reason="Standby. Only runs while direct Reddit is blocked.")
        out["series"] = [int(_num(r.get("item_count"))) if r.get("ok") else 0
                         for r in runs[-SERIES_LEN:]]
        return out
    out["series"] = [int(_num(r.get("item_count"))) if r.get("ok") else 0 for r in runs[-SERIES_LEN:]]
    for r in runs:
        if r.get("ok") and _num(r.get("item_count")) > 0:
            out["last_success"] = r.get("ran_at")
    if not runs:
        out.update(status=DEGRADED, reason="No runs recorded yet.",
                   fix="Scans at Standard depth or deeper refresh Apify jobs, or you can press Run now "
                       "on this job in Settings → Apify.")
        return out

    last = runs[-1]
    vals = [(_num(r.get("item_count")) if r.get("ok") else 0.0) for r in runs]
    streak = _streak(vals)
    out["consecutive_empty"] = streak
    out["value"] = vals[-1]
    kept = last.get("kept")
    out["value_label"] = f"{_fmt(vals[-1])} items" + (f" · {_fmt(kept)} usable"
                                                       if kept is not None and last.get("ok") else "")
    inp = job.get("input") or {}
    date_keys = [k for k in inp if _DATE_KEY.search(str(k))] if isinstance(inp, dict) else []

    if not last.get("ok"):
        err = _short_err(last.get("error"))
        fails = 0
        for r in reversed(runs):
            if r.get("ok"):
                break
            fails += 1
        out["status"] = DOWN if fails >= 2 or streak >= quiet else DEGRADED
        out["reason"] = (f"Last {fails} runs failed" if fails > 1 else "Last run failed") + (f": {err}" if err else ".")
        if _TOKEN_ERR.search(last.get("error") or ""):
            out["token_error"] = True
            out["status"] = DOWN
            out["fix"] = ("Apify rejected your token. It's invalid, expired or was regenerated. Copy a "
                          "fresh one from Apify Console → Settings → API & Integrations and paste it in "
                          "Settings → Apify.")
        elif re.search(r"timed? ?out|timeout", last.get("error") or "", re.I):
            out["fix"] = "The run timed out. Raise timeout_secs or lower max_items for this job."
        elif re.search(r"402|usage|limit|credit|insufficient", last.get("error") or "", re.I):
            out["fix"] = "Looks like an Apify usage or plan limit. Check your monthly usage in Settings → Apify."
        else:
            out["fix"] = "Open this job in Settings → Apify and press Run now to see the full error."
        return out

    if vals[-1] == 0:
        out["status"] = DOWN if streak >= quiet else DEGRADED
        out["reason"] = f"Last {streak} runs returned 0 items." if streak > 1 else "Last run returned 0 items."
        if src == "congress" and date_keys:
            out["fix"] = ('Congress job: remove the date filters (' + ", ".join(date_keys) +
                          ') and use {"Max_Results": 300}. Filings land 30-45 days after the trade.')
        elif job.get("kind") == "social":
            out["fix"] = ("The search found nothing. Use the {cashtags} placeholder in the job "
                          "input so the actor searches the tickers on your board.")
        else:
            out["fix"] = "The actor input may be too narrow. Test it with Run now in Settings → Apify."
        return out

    # capped: the same small count run after run
    oks = [r for r in runs if r.get("ok")][-6:]
    counts = [int(_num(r.get("item_count"))) for r in oks]
    cap = counts[-1] if counts else 0
    same = 0
    for c in reversed(counts):
        if c != cap:
            break
        same += 1
    max_items = int(_num(job.get("max_items"))) or None
    if same >= 3 and 0 < cap <= 25 and (max_items is None or cap < max_items):
        out["status"] = DEGRADED
        out["capped"] = cap
        out["reason"] = f"Returned exactly {cap} items for {same} runs in a row."
        out["fix"] = (f"The actor or your Apify plan likely caps results at {cap} (max_items is "
                      f"{max_items or 'unset'}). Try a different actor or raise maxItems in the job "
                      "input. Some actors need a paid plan for more.")
        return out

    if src == "congress" and date_keys:
        out["status"] = DEGRADED
        out["reason"] = (f"Input has date filters ({', '.join(date_keys)}), but congress filings land "
                         "30-45 days after the trade, so date windows come back thin or stale.")
        out["fix"] = 'Congress job: remove date filters, use {"Max_Results": 300}.'
        return out

    hits, n_kept = last.get("ticker_hits"), last.get("kept")
    if job.get("kind") == "social" and hits is not None and n_kept and n_kept >= 20:
        rate = hits / n_kept
        if rate < 0.15:
            out["status"] = DEGRADED
            out["hit_rate"] = round(rate, 3)
            out["reason"] = (f"Results look generic: only {rate * 100:.0f}% of {n_kept} items "
                             "mention a ticker.")
            out["fix"] = ("Broad hashtags/keywords pull lifestyle content. Search with the "
                          "{cashtags} placeholder or finance-specific tags so items name tickers."
                          if src != "tiktok" else
                          "Broad TikTok hashtags (#stocks, #investing) pull generic videos. Use "
                          "ticker hashtags or a search-query actor fed with {tickers}.")
            return out
        out["hit_rate"] = round(rate, 3)

    out["status"] = OK
    hr = f" · {out['hit_rate'] * 100:.0f}% name a ticker" if out.get("hit_rate") is not None else ""
    out["reason"] = f"Last run delivered {_fmt(vals[-1])} items{hr}."
    if max_items and vals[-1] >= max_items:
        out["reason"] += " (hitting your max_items cap, which is fine as long as you know)"
    return out


# ===================================================================== keys ==
def _keys_status(cfg: dict, token_error: bool) -> list[dict]:
    k = cfg.get("keys") or {}
    n = cfg.get("notify") or {}
    m = cfg.get("market") or {}
    rows = [
        ("apify", "Apify token", _apify_configured(cfg), "X, TikTok, YouTube, congress & Reddit fallback", "settings-apify"),
        ("finnhub", "Finnhub", bool((k.get("finnhub") or m.get("finnhub_api_key") or "").strip()),
         "Earnings calendar, analyst recs, company news", "settings-keys"),
        ("anthropic", "Anthropic (Claude)", bool((k.get("anthropic") or "").strip()),
         "AI ticker briefs", "settings-keys"),
        ("alpaca", "Alpaca", bool((k.get("alpaca_key") or "").strip() and (k.get("alpaca_secret") or "").strip()),
         "Read-only position sync", "settings-keys"),
        ("notify", "Phone / Discord alerts",
         bool((n.get("discord_webhook") or "").strip() or (n.get("ntfy_topic") or "").strip()),
         "Push alerts via ntfy or Discord", "settings-notify"),
    ]
    out = []
    for kid, label, configured, adds, link in rows:
        st = OK if configured else OFF
        reason = "Configured." if configured else "Not configured (optional)."
        if kid == "apify" and configured and token_error:
            st, reason = DOWN, "Apify rejected the token on the latest run."
        out.append({"id": kid, "label": label, "configured": bool(configured), "status": st,
                    "adds": adds, "reason": reason, "link": link})
    return out


# ===================================================================== core ==
def evaluate(scans: list[dict], runs_by_job: dict[str, list[dict]], cfg: dict,
             quiet: int | None = None) -> dict[str, Any]:
    """Pure: per-source health + trust for the newest scan in ``scans``.

    scans: oldest→newest [{id, ran_at, summary{...}, rows?, priced?}]
    runs_by_job: {job: oldest→newest [{ran_at, ok, item_count, error, kept?, ticker_hits?}]}
    """
    quiet = quiet or _quiet_after(cfg)
    latest = scans[-1] if scans else None
    summ = (latest or {}).get("summary") or {}
    reddit_blocked = bool(summ.get("reddit_blocked"))

    jobs = ((cfg.get("apify") or {}).get("jobs") or {})
    soc = [n for n, j in jobs.items() if j.get("kind") == "social" and j.get("enabled")
           and not (j.get("fallback_only") and not reddit_blocked)]
    trd = [n for n, j in jobs.items() if j.get("kind") != "social" and j.get("enabled")]
    apify_rows = []
    for name, job in jobs.items():
        w = (APIFY_SOCIAL_POOL / len(soc) if name in soc else
             APIFY_TRADES_POOL / len(trd) if name in trd else 0.0)
        apify_rows.append(_eval_apify_job(name, job, runs_by_job.get(name) or [], cfg, quiet,
                                          reddit_blocked, round(w, 2)))
    by_job = {r["job"]: r for r in apify_rows}

    rows_by_id: dict[str, dict] = {}
    for spec in SCAN_SOURCES:
        if spec["id"] == "reddit":
            continue
        rows_by_id[spec["id"]] = _eval_scan_source(spec, scans, cfg, quiet, {})
    fb = by_job.get("reddit_fallback") or {}
    fb_job = jobs.get("reddit_fallback") or {}
    ctx = {"apewisdom_ok": rows_by_id.get("apewisdom", {}).get("status") == OK,
           "reddit_fallback": {"status": fb.get("status"),
                               "job_enabled": bool(fb_job.get("enabled")) and _apify_configured(cfg)}}
    reddit = _eval_scan_source(SCAN_SOURCES[0], scans, cfg, quiet, ctx)
    sources = [reddit] + [rows_by_id[s["id"]] for s in SCAN_SOURCES[1:]] + apify_rows

    token_error = any(r.get("token_error") for r in apify_rows)
    keys = _keys_status(cfg, token_error)

    # trust: weighted share of what should have arrived that actually did
    num = den = 0.0
    for r in sources:
        if r["status"] == OFF or not r.get("weight"):
            continue
        c = r["credit"] if r.get("credit") is not None else CREDIT[r["status"]]
        r["credit"] = c
        num += r["weight"] * c
        den += r["weight"]
    score = round(100 * num / den) if den else 0
    if latest and summ.get("used_demo"):
        score = 0
    grade, label = _grade(score)
    counts = {s: sum(1 for r in sources if r["status"] == s) for s in (OK, DEGRADED, DOWN, OFF)}
    # biggest drags first (lost weight), for "needs attention"
    for r in sources:
        r["lost"] = round((r["weight"] or 0) * (1 - (r["credit"] if r.get("credit") is not None else 1))
                          if r["status"] != OFF else 0, 2)
    attention = sorted([r for r in sources if r["status"] in (DEGRADED, DOWN)],
                       key=lambda r: (-r["lost"], r["status"] != DOWN, r["label"]))
    return {
        "ready": bool(latest),
        "trust": {"score": score, "grade": grade, "label": label,
                  "scan_id": (latest or {}).get("id"), "ran_at": (latest or {}).get("ran_at"),
                  "depth": summ.get("depth"), "used_demo": bool(summ.get("used_demo")),
                  "tickers_found": summ.get("tickers_found")},
        "counts": counts,
        "sources": sources,
        "attention": [r["id"] for r in attention],
        "keys": keys,
        "quiet_after": quiet,
    }


def _runs_upto(runs_by_job: dict[str, list[dict]], ran_at: str | None) -> dict[str, list[dict]]:
    if not ran_at:
        return runs_by_job
    return {j: [r for r in rs if (r.get("ran_at") or "") <= ran_at] for j, rs in runs_by_job.items()}


def report(scans: list[dict], runs_by_job: dict[str, list[dict]], cfg: dict,
           history_n: int = 12) -> dict[str, Any]:
    """Full panel payload: latest evaluation + trust per recent scan."""
    res = evaluate(scans, runs_by_job, cfg)
    hist = []
    for i in range(max(0, len(scans) - history_n), len(scans)):
        sc = scans[i]
        e = res if i == len(scans) - 1 else evaluate(scans[: i + 1], _runs_upto(runs_by_job, sc.get("ran_at")), cfg)
        hist.append({"scan_id": sc.get("id"), "ran_at": sc.get("ran_at"),
                     "depth": (sc.get("summary") or {}).get("depth"),
                     "score": e["trust"]["score"], "grade": e["trust"]["grade"],
                     "counts": e["counts"]})
    res["history"] = hist
    return res


def scan_breakdown(scans: list[dict], runs_by_job: dict[str, list[dict]], cfg: dict,
                   scan_id: int) -> dict[str, Any] | None:
    idx = next((i for i, s in enumerate(scans) if s.get("id") == scan_id), None)
    if idx is None:
        return None
    sc = scans[idx]
    res = evaluate(scans[: idx + 1], _runs_upto(runs_by_job, sc.get("ran_at")), cfg)
    s = sc.get("summary") or {}
    res["summary"] = {k: s.get(k) for k in (
        "depth", "used_demo", "posts_scanned", "comments_scanned", "reddit_blocked",
        "apewisdom_tickers", "stocktwits_messages", "headlines_scanned", "news_ticker_hits",
        "apify_items", "apify_mode", "apify_trades", "fundamentals_loaded", "options_scanned",
        "sec_insider_trades", "tickers_found", "tickers_discovered")}
    res["summary"]["priced"] = sc.get("priced")
    res["summary"]["rows"] = sc.get("rows")
    return res


# ================================================================ live data ==
def _hit_count(items: list[dict]) -> int:
    try:
        from ..nlp.tickers import extract_tickers
    except Exception:
        extract_tickers = None
    n = 0
    for it in items:
        if it.get("tagged_symbols"):
            n += 1
            continue
        txt = f"{it.get('title') or ''} {it.get('text') or ''}"
        if re.search(r"\$[A-Za-z]{1,5}\b", txt):
            n += 1
            continue
        if extract_tickers:
            try:
                if extract_tickers(txt):
                    n += 1
            except Exception:
                pass
    return n


def load_live(limit: int = 40) -> tuple[list[dict], dict[str, list[dict]]]:
    db.init_db()
    with db.get_conn() as conn:
        raw = conn.execute("SELECT id, ran_at, summary FROM scans WHERE kind='full' "
                           "ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        ids = [r["id"] for r in raw]
        priced: dict[int, tuple[int, int]] = {}
        if ids:
            q = ",".join("?" * len(ids))
            for r in conn.execute(
                    f"SELECT scan_id, COUNT(*) n, SUM(CASE WHEN price IS NOT NULL AND price>0 "
                    f"THEN 1 ELSE 0 END) p FROM signals WHERE scan_id IN ({q}) GROUP BY scan_id", ids):
                priced[r["scan_id"]] = (int(r["n"] or 0), int(r["p"] or 0))
        runs_raw = conn.execute("SELECT id, job, ran_at, ok, item_count, error FROM apify_runs "
                                "ORDER BY id").fetchall()
        latest_ok_ids = {}
        for r in runs_raw:
            if r["ok"]:
                latest_ok_ids[r["job"]] = r["id"]
        items_by_id = {}
        if latest_ok_ids:
            q = ",".join("?" * len(latest_ok_ids))
            for r in conn.execute(f"SELECT id, items FROM apify_runs WHERE id IN ({q})",
                                  list(latest_ok_ids.values())):
                try:
                    items_by_id[r["id"]] = json.loads(r["items"] or "[]")
                except Exception:
                    items_by_id[r["id"]] = []
    scans = []
    for r in reversed(raw):
        try:
            s = json.loads(r["summary"] or "{}")
        except Exception:
            s = {}
        if s.get("used_demo"):
            continue      # sample-data scans say nothing about live source health
        n, p = priced.get(r["id"], (None, None))
        scans.append({"id": r["id"], "ran_at": r["ran_at"], "summary": s, "rows": n, "priced": p})
    social_jobs = {n for n, j in ((CONFIG.get("apify") or {}).get("jobs") or {}).items()
                   if j.get("kind") == "social"}
    runs: dict[str, list[dict]] = {}
    for r in runs_raw:
        d = {"ran_at": r["ran_at"], "ok": bool(r["ok"]), "item_count": r["item_count"] or 0,
             "error": r["error"]}
        if r["id"] in items_by_id:
            items = items_by_id[r["id"]]
            d["kept"] = len(items)
            if r["job"] in social_jobs:
                d["ticker_hits"] = _hit_count(items)
        runs.setdefault(r["job"], []).append(d)
    return scans, runs


def _newest_is_demo() -> bool:
    try:
        last = db.latest_scan("full")
        s = json.loads((last or {}).get("scan", {}).get("summary") or "{}")
        return bool(s.get("used_demo"))
    except Exception:
        return False


# ================================================================ demo data ==
DEMO_SCANS = 24
_DEMO_STEP_MIN = 30


def demo_config() -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    cfg["apify"]["token"] = "demo"           # never returned — only reduced to a boolean
    cfg["apify"]["enabled"] = True
    jobs = cfg["apify"]["jobs"]
    jobs["congress_trades"]["input"] = {"Filing_Date_From": "{days_ago_30}",
                                        "Filing_Date_To": "{today}", "Max_Results": 100}
    cfg["keys"]["finnhub"] = "demo"
    cfg["notify"]["ntfy_topic"] = "demo"
    cfg["data_health"] = {"quiet_after_scans": int((CONFIG.get("data_health") or {}).get("quiet_after_scans", 3))}
    return cfg


def demo_history(now: datetime | None = None) -> tuple[list[dict], dict[str, list[dict]]]:
    """Deterministic, believable 12h of scans + Apify runs showing a mix of states:
    Reddit blocked (fallback ok), X capped at 10, TikTok ok, Congress degraded,
    an old Apify token rejection that has since recovered."""
    rnd = random.Random(2512)
    now = (now or datetime.now(timezone.utc)).replace(second=0, microsecond=0)
    t0 = now - timedelta(minutes=_DEMO_STEP_MIN * (DEMO_SCANS - 1))
    blocked_from = DEMO_SCANS - 9
    scans = []
    for i in range(DEMO_SCANS):
        ts = (t0 + timedelta(minutes=_DEMO_STEP_MIN * i)).isoformat()
        blocked = i >= blocked_from
        found = rnd.randint(128, 152)
        posts = 0 if blocked else rnd.randint(55, 80)
        comments = 0 if blocked else rnd.randint(140, 220)
        reddit_fb = rnd.randint(180, 240) if blocked else 0
        s = {
            "used_demo": False, "depth": "standard",
            "posts_scanned": posts, "comments_scanned": comments, "reddit_blocked": blocked,
            "apewisdom_tickers": rnd.randint(88, 100),
            "stocktwits_messages": rnd.randint(320, 460) if i < DEMO_SCANS - 1 else 64,
            "headlines_scanned": rnd.randint(190, 260) if i != 6 else 0,
            "news_ticker_hits": rnd.randint(30, 60),
            "apify_items": {"x": 10 if i >= 8 else rnd.randint(180, 290),
                            "tiktok": rnd.randint(85, 115), "youtube": rnd.randint(44, 60),
                            **({"reddit": reddit_fb} if blocked else {})},
            "apify_mode": "background", "apify_trades": rnd.randint(40, 70),
            "fundamentals_loaded": rnd.randint(36, 40), "options_scanned": rnd.randint(17, 23),
            "sec_insider_trades": rnd.choice([0, 3, 5, 6, 8, 11, 14]) if i < DEMO_SCANS - 1 else 7,
            "tickers_found": found, "tickers_discovered": found + rnd.randint(30, 60),
        }
        scans.append({"id": i + 1, "ran_at": ts, "summary": s, "rows": found,
                      "priced": found - rnd.randint(0, 3)})

    def runs_for(n_runs: int, start_i: int, fn) -> list[dict]:
        out = []
        span = DEMO_SCANS - 1 - start_i
        for k in range(n_runs):
            i = start_i + (span * k) // max(1, n_runs - 1) if n_runs > 1 else DEMO_SCANS - 1
            ts = (t0 + timedelta(minutes=_DEMO_STEP_MIN * i - 3)).isoformat()
            out.append({"ran_at": ts, **fn(k, n_runs)})
        return out

    runs: dict[str, list[dict]] = {}
    runs["x_cashtags"] = runs_for(12, 0, lambda k, n: (
        {"ok": True, "item_count": 10, "kept": 10, "ticker_hits": 9} if k >= n - 6 else
        {"ok": True, "item_count": rnd.randint(190, 290), "kept": 0, "ticker_hits": 0}))
    for r in runs["x_cashtags"]:
        if r["item_count"] > 10:
            r["kept"] = r["item_count"] - rnd.randint(0, 6)
            r["ticker_hits"] = int(r["kept"] * 0.8)
    runs["tiktok_stocks"] = runs_for(10, 0, lambda k, n: (
        lambda c: {"ok": True, "item_count": c, "kept": c - 4, "ticker_hits": int((c - 4) * 0.36)})(
        rnd.randint(92, 120)))
    runs["youtube_stocks"] = runs_for(10, 0, lambda k, n: (
        lambda c: {"ok": True, "item_count": c, "kept": c, "ticker_hits": int(c * 0.6)})(
        rnd.randint(44, 60)))
    runs["reddit_fallback"] = runs_for(5, blocked_from, lambda k, n: (
        lambda c: {"ok": True, "item_count": c, "kept": c - 9, "ticker_hits": int(c * 0.55)})(
        rnd.randint(180, 240)))
    runs["congress_trades"] = runs_for(8, 0, lambda k, n: (
        {"ok": True, "item_count": [41, 36, 22, 14, 9, 6, 3, 2][k], "kept": [41, 36, 22, 14, 9, 6, 3, 2][k]}))
    runs["finviz_insider_buys"] = runs_for(10, 0, lambda k, n: (
        {"ok": False, "item_count": 0,
         "error": "Apify 401: User was not found or authentication token is not valid"}
        if k == n - 5 else {"ok": True, "item_count": rnd.randint(42, 61)}))
    for r in runs["finviz_insider_buys"]:
        if r["ok"]:
            r["kept"] = r["item_count"] - rnd.randint(0, 4)
    return scans, runs


# ================================================================== public ==
_cache: dict[str, tuple[float, Any]] = {}
_cache_lock = threading.Lock()
CACHE_TTL = 15.0


def _cached(key: str, fn):
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
    if hit and now - hit[0] < CACHE_TTL:
        return hit[1]
    val = fn()
    with _cache_lock:
        _cache[key] = (now, val)
    return val


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def _finish(res: dict, demo: bool) -> dict:
    res["demo"] = demo
    res["generated_at"] = datetime.now(timezone.utc).isoformat()
    notes = []
    if demo:
        notes.append("Demo mode: this history is simulated so the panel is informative offline.")
    elif _newest_is_demo():
        notes.append("Your newest scan used built-in demo data because nothing live was "
                     "reachable, so it's ignored here. Check your internet connection.")
    res["notes"] = notes
    if not res.get("ready"):
        res["note"] = ("No live scans yet. Run a scan and this page will show what each "
                       "source delivered.")
    return res


def _build_sources(history_n: int = 12) -> dict:
    if _demo():
        scans, runs = demo_history()
        return _finish(report(scans, runs, demo_config(), history_n), True)
    scans, runs = load_live()
    return _finish(report(scans, runs, CONFIG, history_n), False)


def sources(history_n: int = 12) -> dict:
    """Panel payload (cached briefly)."""
    return _cached(f"{'demo' if _demo() else 'live'}:{history_n}", lambda: _build_sources(history_n))


def scan(scan_id: int) -> dict | None:
    if _demo():
        scans, runs = demo_history()
        res = scan_breakdown(scans, runs, demo_config(), int(scan_id))
        if res is None and scans:      # demo DB scan ids don't match the synthetic ones
            res = scan_breakdown(scans, runs, demo_config(), scans[-1]["id"])
        return _finish(res, True) if res else None
    scans, runs = load_live(limit=200)
    res = scan_breakdown(scans, runs, CONFIG, int(scan_id))
    return _finish(res, False) if res else None


def _today() -> str:
    return date.today().isoformat()


def check_quiet(res: dict, quiet: int | None = None) -> list[dict]:
    """Sources that have been empty ≥ quiet scans/runs and weren't alerted today.
    Sources whose gap is already covered by a fallback (blocked Reddit) are skipped."""
    quiet = quiet or res.get("quiet_after") or _quiet_after()
    today = _today()
    out = []
    for s in res.get("sources") or []:
        if s.get("status") == OFF or s.get("covered_by_fallback"):
            continue
        if int(s.get("consecutive_empty") or 0) < quiet:
            continue
        if db.kv_get("health:quiet:" + s["id"]) == today:
            continue
        out.append(s)
    return out


def on_scan(result: dict) -> None:
    """After every scan: alert once per source per day when a source has gone quiet."""
    try:
        clear_cache()
        if _demo() or ((result or {}).get("summary") or {}).get("used_demo"):
            return
        scans, runs = load_live()
        if not scans:
            return
        res = evaluate(scans, runs, CONFIG)
        newly = check_quiet(res)
        if not newly:
            return
        unit = lambda s: "runs" if s.get("kind") == "apify" else "scans"   # noqa: E731
        parts = [f"{s['label']} ({s['consecutive_empty']} {unit(s)} empty)" for s in newly[:6]]
        msg = ("Data source gone quiet: " if len(newly) == 1 else "Data sources gone quiet: ") \
            + ", ".join(parts) + ". Scan trust " + str(res["trust"]["score"]) + \
            ". See Data health for the fix."
        # log_alert de-dupes ticker+kind per day, so quiet sources are batched into one alert
        if db.log_alert("DATA", "source_quiet", msg, None):
            today = _today()
            for s in newly:
                db.kv_set("health:quiet:" + s["id"], today)
    except Exception:
        pass
