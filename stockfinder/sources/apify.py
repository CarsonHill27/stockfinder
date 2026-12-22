"""Apify — run cloud scrapers ("Actors") and fold their output into StockFinder.

How it works
------------
Each *job* in `config.apify.jobs` names an Actor, an input template and a
`kind`:

* ``social`` — posts/tweets/videos. Normalised to the same shape Reddit posts
  use (title/text/url/score) so the existing ticker extraction + sentiment
  pipeline handles them with zero special-casing.
* ``trades`` — insider / congress transactions. Normalised to
  ticker/side/amount/who/date rows that feed the Smart Money score.

Jobs run through Apify's *run-sync-get-dataset-items* endpoint: one HTTP call
that starts the Actor, waits for it to finish (≤300s) and returns the dataset.
Results are cached in SQLite and a job only re-runs after `every_minutes`, so
a 30-minute auto-scan doesn't re-buy the same TikToks every half hour.

Cost control is layered: `max_items` caps billed results for pay-per-result
Actors, `max_charge_usd_per_run` caps pay-per-event Actors, and the cache
interval caps how often either happens. Actor schemas differ wildly, so the
normalisers look for the *common* field names rather than one Actor's exact
schema — swapping to a different X scraper in Settings usually just works.
"""
from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from typing import Any

import requests

from .. import db
from ..config import CONFIG

API = "https://api.apify.com/v2"


def token() -> str:
    return (CONFIG["apify"].get("token") or "").strip()


def configured() -> bool:
    return bool(token()) and CONFIG["apify"].get("enabled", True)


# ------------------------------------------------------------ placeholders ---
def _fill(value: Any, ctx: dict[str, Any]) -> Any:
    """Recursively substitute {placeholders} in an Actor input template."""
    if isinstance(value, str):
        if value in ctx and isinstance(ctx[value], list):
            return list(ctx[value])          # whole-value list placeholder
        out = value
        for k, v in ctx.items():
            if isinstance(v, str):
                out = out.replace(k, v)
        return out
    if isinstance(value, list):
        out_list: list = []
        for v in value:
            filled = _fill(v, ctx)
            # a list placeholder inside a list is spliced, not nested
            if isinstance(v, str) and v in ctx and isinstance(ctx[v], list):
                out_list.extend(filled)
            else:
                out_list.append(filled)
        return out_list
    if isinstance(value, dict):
        return {k: _fill(v, ctx) for k, v in value.items()}
    return value


def placeholder_context(top_tickers: list[str]) -> dict[str, Any]:
    n = int(CONFIG["apify"].get("top_n_tickers", 15))
    tks = [t.upper() for t in top_tickers if t][:n] or ["SPY", "NVDA", "TSLA"]
    today = date.today()
    return {
        "{tickers}": tks,
        "{cashtags}": [f"${t}" for t in tks],
        "{cashtag_query}": " OR ".join(f"${t}" for t in tks),
        "{today}": today.isoformat(),
        "{days_ago_7}": (today - timedelta(days=7)).isoformat(),
        "{days_ago_30}": (today - timedelta(days=30)).isoformat(),
    }


# ------------------------------------------------------------------- runs ----
def run_actor(actor: str, run_input: dict, max_items: int | None = None,
              timeout_secs: int | None = None,
              max_charge_usd: float | None = None) -> list[dict]:
    """Start an Actor, poll until it finishes, return its dataset items.

    v2.0 used Apify's run-sync endpoint, which hard-stops waiting at 300s — big
    Reddit/TikTok scrapes blew past that and came back with nothing. Now we
    start the run asynchronously, poll its status, and read the dataset at the
    end. If the run TIMES OUT we still keep whatever it scraped before the
    deadline (partial data beats no data). Raises only when nothing usable came back.
    """
    tok = token()
    if not tok:
        raise RuntimeError("No Apify token set (Settings → Apify).")
    actor_id = actor.strip().replace("/", "~")
    timeout_secs = int(timeout_secs or CONFIG["apify"].get("timeout_secs", 420))
    auth = {"Authorization": f"Bearer {tok}"}
    params: dict[str, Any] = {"timeout": timeout_secs}
    if max_items:
        params["maxItems"] = int(max_items)
    charge = max_charge_usd if max_charge_usd is not None else \
        CONFIG["apify"].get("max_charge_usd_per_run")
    if charge:
        params["maxTotalChargeUsd"] = float(charge)

    r = requests.post(f"{API}/acts/{actor_id}/runs", params=params, json=run_input,
                      headers=auth, timeout=30)
    if r.status_code not in (200, 201):
        raise RuntimeError(f"Apify {r.status_code}: {_err_msg(r)}")
    run = r.json().get("data") or {}
    run_id, dataset_id = run.get("id"), run.get("defaultDatasetId")

    status = run.get("status", "READY")
    deadline = time.time() + timeout_secs + 60
    while status in ("READY", "RUNNING", "TIMING-OUT", "ABORTING") and time.time() < deadline:
        time.sleep(5)
        try:
            rr = requests.get(f"{API}/actor-runs/{run_id}", headers=auth, timeout=20)
            if rr.status_code == 200:
                status = (rr.json().get("data") or {}).get("status", status)
        except Exception:
            pass  # transient network blip: keep polling until the deadline

    items = fetch_dataset(dataset_id, max_items) if dataset_id else []
    if status != "SUCCEEDED" and not items:
        raise RuntimeError(f"Actor run {status.lower()} with no results (run {run_id}).")
    return items


def fetch_dataset(dataset_id: str, limit: int | None = None) -> list[dict]:
    params: dict[str, Any] = {"clean": "true", "format": "json"}
    if limit:
        params["limit"] = int(limit)
    r = requests.get(f"{API}/datasets/{dataset_id}/items", params=params,
                     headers={"Authorization": f"Bearer {token()}"}, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"Apify dataset {r.status_code}: {_err_msg(r)}")
    data = r.json()
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


def _err_msg(r) -> str:
    try:
        return r.json().get("error", {}).get("message", r.text[:300])
    except Exception:
        return r.text[:300]


def account_usage() -> dict[str, Any]:
    """This month's spend vs limit, straight from Apify."""
    tok = token()
    if not tok:
        return {"ok": False, "error": "No token"}
    try:
        r = requests.get(f"{API}/users/me/limits",
                         headers={"Authorization": f"Bearer {tok}"}, timeout=15)
        if r.status_code != 200:
            return {"ok": False, "error": f"HTTP {r.status_code}"}
        d = r.json().get("data", {})
        cur = d.get("current", {}) or {}
        lim = d.get("limits", {}) or {}
        return {"ok": True,
                "usage_usd": cur.get("monthlyUsageUsd"),
                "limit_usd": lim.get("maxMonthlyUsageUsd"),
                "cycle_end": (d.get("monthlyUsageCycle") or {}).get("endAt")}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ------------------------------------------------------------ normalisers ----
def _first(d: dict, *keys: str, default=None):
    """First present value among dotted keys (e.g. 'author.userName')."""
    for k in keys:
        cur: Any = d
        for part in k.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                cur = None
                break
        if cur not in (None, "", []):
            return cur
    return default


def _num(v) -> float:
    try:
        if isinstance(v, str):
            v = v.replace(",", "").strip()
            mult = 1.0
            if v[-1:].upper() in "KMB" and v[:-1]:
                mult = {"K": 1e3, "M": 1e6, "B": 1e9}[v[-1].upper()]
                v = v[:-1]
            return float(v) * mult
        return float(v or 0)
    except Exception:
        return 0.0


def normalise_social(item: dict, source: str) -> dict[str, Any] | None:
    text = _first(item, "text", "full_text", "fullText", "body", "selftext",
                  "description", "caption", "content", "desc")
    title = _first(item, "title", "name") or ""
    if not text and not title:
        return None
    engagement = (_num(_first(item, "likeCount", "likes", "favorite_count",
                              "diggCount", "upVotes", "score", "ups", "likesCount",
                              default=0))
                  + _num(_first(item, "retweetCount", "shareCount", "retweets",
                                default=0)) * 2)
    views = _num(_first(item, "viewCount", "playCount", "views", default=0))
    url = _first(item, "url", "twitterUrl", "webVideoUrl", "link", "permalink",
                 "postUrl", default="")
    if url and url.startswith("/r/"):
        url = "https://www.reddit.com" + url
    author = _first(item, "author.userName", "author.username", "authorMeta.name",
                    "channelName", "username", "user.screen_name", "author",
                    default="")
    if isinstance(author, dict):
        author = author.get("userName") or author.get("name") or ""
    sub = _first(item, "communityName", "parsedCommunityName", "subreddit",
                 default="") if source == "reddit" else source
    if isinstance(sub, str) and sub.startswith("r/"):
        sub = sub[2:]
    kind = "comment" if (source == "reddit" and
                         str(_first(item, "dataType", default="")).lower() == "comment") \
        else "post"
    created = _first(item, "createdAt", "created_at", "createTimeISO", "date",
                     "timestamp", "uploadDate", "createdAtFormatted", default="")
    return {
        "kind": kind, "sub": sub or source, "platform": source,
        "title": str(title)[:300], "text": str(text or "")[:2000],
        "score": int(engagement), "views": int(views),
        "url": url or "", "author": str(author)[:60], "created": str(created),
        # cashtags/hashtags Actors already parsed out are free precision
        "tagged_symbols": _tagged(item),
    }


def _tagged(item: dict) -> list[str] | None:
    raw = _first(item, "entities.symbols", "symbols", "cashtags")
    if not raw or not isinstance(raw, list):
        return None
    out = []
    for s in raw:
        t = s.get("text") if isinstance(s, dict) else s
        if isinstance(t, str) and re.fullmatch(r"\$?[A-Za-z]{1,5}", t.strip()):
            out.append(t.strip().lstrip("$").upper())
    return out or None


_BUY_RE = re.compile(r"\b(purchase|buy|bought|p\b|p -)", re.I)
_SELL_RE = re.compile(r"\b(sale|sell|sold|s\b|s -|s \(partial\))", re.I)


def normalise_trade(item: dict, source: str) -> dict[str, Any] | None:
    tk = _first(item, "ticker", "Ticker", "symbol", "Symbol", "asset_ticker",
                "assetTicker", "stock")
    if not tk or not isinstance(tk, str):
        return None
    tk = tk.strip().upper().lstrip("$")
    if not re.fullmatch(r"[A-Z]{1,5}(\.[A-Z])?", tk):
        return None
    side_raw = str(_first(item, "Transaction_Type", "type", "Type", "transaction",
                          "transactionType",
                          "Transaction", "transaction_type", "side", default=""))
    side = "buy" if _BUY_RE.search(side_raw) else "sell" if _SELL_RE.search(side_raw) \
        else "other"
    who = _first(item, "insider", "Insider", "owner", "Owner", "insiderName",
                 "representative", "senator", "name", "Name", "politician",
                 "member", "First_Name", default="")
    if source == "congress":
        first, last = _first(item, "First_Name", "first_name"), \
            _first(item, "Last_Name", "last_name")
        if first or last:
            who = f"{first or ''} {last or ''}".strip()
    role = _first(item, "relationship", "Relationship", "title", "Title",
                  "chamber", "House", "party", "Party", default="")
    amount = _first(item, "value", "Value", "Value ($)", "amount", "Amount",
                    "amount_range", "Amount_Range", default="")
    when = _first(item, "date", "Date", "transactionDate", "Transaction_Date",
                  "transaction_date", "filingDate", "Date_Filed", "disclosure_date",
                  default="")
    traded = _first(item, "date", "Date", "transactionDate", "Transaction_Date", "transaction_date")
    disclosed = _first(item, "disclosure_date", "Date_Filed", "filingDate")
    return {"ticker": tk, "side": side, "who": str(who)[:80], "role": str(role)[:60],
            # kept apart from `date` so disclosure lag can be measured; "" when the feed doesn't say
            "disclosed": str(disclosed or "")[:25], "trade_date_known": traded is not None,
            "amount": str(amount)[:40], "amount_usd": _amount_usd(amount),
            "date": str(when)[:25], "source": source,
            "url": _first(item, "url", "link", "filingUrl", "SEC Form 4",
                          "ptr_link", default="")}


def _amount_usd(v) -> float:
    """'$1,001 - $15,000' → midpoint, '1.2M' → 1.2e6, 50000 → 50000."""
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v or "")
    nums = re.findall(r"[\d,.]+\s*[KMB]?", s, re.I)
    vals = [_num(n.replace(" ", "")) for n in nums if any(c.isdigit() for c in n)]
    vals = [x for x in vals if x > 0]
    return sum(vals) / len(vals) if vals else 0.0


# ---------------------------------------------------------------- jobs -------
def _job_due(name: str, job: dict) -> bool:
    last = db.apify_last_run(name)
    if not last or not last.get("ok"):
        return True
    try:
        ran = datetime.fromisoformat(last["ran_at"])
    except Exception:
        return True
    age_min = (datetime.now(timezone.utc) - ran).total_seconds() / 60
    return age_min >= float(job.get("every_minutes", 120))


def run_job(name: str, job: dict, top_tickers: list[str]) -> dict[str, Any]:
    """Run one job now (ignores cache). Persists result. Never raises."""
    ctx = placeholder_context(top_tickers)
    run_input = _fill(job.get("input") or {}, ctx)
    try:
        items = run_actor(job["actor"], run_input, max_items=job.get("max_items"))
        norm = normalise_social if job.get("kind") == "social" else normalise_trade
        rows = [r for r in (norm(i, job.get("source", "web")) for i in items) if r]
        db.apify_save_run(name, True, len(items), None, rows)
        return {"ok": True, "raw": len(items), "kept": len(rows),
                "sample_keys": sorted(items[0].keys())[:40] if items else [],
                "sample": rows[:3]}
    except Exception as e:
        db.apify_save_run(name, False, 0, str(e)[:500], [])
        return {"ok": False, "error": str(e)[:500]}


def refresh_due_jobs(top_tickers: list[str], reddit_blocked: bool = False,
                     force: bool = False, progress=None) -> dict[str, Any]:
    """Run every enabled job whose cache has expired, in parallel."""
    if not configured():
        return {}
    jobs = CONFIG["apify"].get("jobs") or {}
    todo = {}
    for name, job in jobs.items():
        if not job.get("enabled"):
            continue
        if job.get("fallback_only") and not reddit_blocked:
            continue
        if force or _job_due(name, job):
            todo[name] = job
    if not todo:
        return {}
    if progress:
        progress(f"Apify: running {len(todo)} job(s)…")
    with ThreadPoolExecutor(max_workers=min(4, len(todo))) as pool:
        futs = {n: pool.submit(run_job, n, j, top_tickers) for n, j in todo.items()}
        return {n: f.result() for n, f in futs.items()}


def cached(kind: str | None = None, max_age_hours: float = 48) -> dict[str, list[dict]]:
    """Latest successful rows per job (optionally only one kind)."""
    jobs = CONFIG["apify"].get("jobs") or {}
    out: dict[str, list[dict]] = {}
    for name, job in jobs.items():
        if kind and job.get("kind") != kind:
            continue
        if not job.get("enabled"):
            continue
        last = db.apify_last_ok(name, max_age_hours)
        if last:
            out[name] = last["items"]
    return out


def status() -> list[dict[str, Any]]:
    jobs = CONFIG["apify"].get("jobs") or {}
    rows = []
    for name, job in jobs.items():
        last = db.apify_last_run(name) or {}
        rows.append({
            "name": name, "label": job.get("label", name), "kind": job.get("kind"),
            "source": job.get("source"), "actor": job.get("actor"),
            "enabled": bool(job.get("enabled")),
            "fallback_only": bool(job.get("fallback_only")),
            "every_minutes": job.get("every_minutes"),
            "max_items": job.get("max_items"),
            "input": job.get("input"),
            "last_ran": last.get("ran_at"), "last_ok": bool(last.get("ok")),
            "last_count": last.get("item_count"), "last_error": last.get("error"),
        })
    return rows


def social_feed(limit: int = 200) -> list[dict]:
    """Flattened recent social items across all cached social jobs."""
    out = []
    for name, rows in cached("social").items():
        for r in rows:
            out.append({**r, "job": name})
    out.sort(key=lambda r: (r.get("score", 0) + r.get("views", 0) / 100), reverse=True)
    return out[:limit]

