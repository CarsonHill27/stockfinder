"""Reddit ingestion — posts *and* comments, across many subs and listings.

Default path uses Reddit's public JSON endpoints (no auth, gently rate-limited).
If client_id/secret are configured, PRAW is used for higher limits.

Two things matter for depth:

* **Comments.** Most tickers on Reddit are named in comments — especially in the
  daily-discussion megathreads that WSB and friends run — not in post titles.
  Scanning only submissions misses the majority of the chatter. We pull each
  sub's site-wide recent-comments feed, which costs ONE request per subreddit
  for up to 100 comments, rather than a request per post.
* **Listings.** `hot` alone is a narrow, slow-moving slice. `rising` and `new`
  surface names before they trend, which is the whole point of a mention-velocity
  signal.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import requests

from ..config import CONFIG

_UA = CONFIG["reddit"]["user_agent"]
_RATE_WORKERS = 4  # low because Reddit 429s quickly; raise it if that changes


class RedditError(RuntimeError):
    pass


# A scan makes 100+ requests. When Reddit says "too many" or refuses every sub, the
# rest would only be turned down more and more slowly (two minutes of a scan) and
# keep the limit in place, so they're skipped until it's worth asking again.
_REFUSALS = 8                 # different subs refused in a row: a few can be private, this many is a block
_TIMEOUT = 8                  # a working Reddit answers in under two seconds; a blocked one stalls
_block_lock = threading.Lock()
_SHORT_WAIT = 20              # seconds one fetch may spend waiting out brief limits
_block: dict[str, Any] = {"until": 0.0, "refused": set()}


def blocked() -> bool:
    return time.time() < _block["until"]


def clear_block() -> None:
    with _block_lock:
        _block.update(until=0.0, refused=set())


def _note(resp, url: str) -> None:
    with _block_lock:
        if resp.status_code == 429:
            wait = 60.0
            for h in ("retry-after", "x-ratelimit-reset"):
                try:
                    wait = float(resp.headers.get(h) or "")
                    break
                except ValueError:
                    continue
            _block["until"] = max(_block["until"], time.time() + min(600.0, max(5.0, wait)))
        elif resp.status_code == 200:
            _block["refused"] = set()
    if resp.status_code == 403:
        _refused(url.split("/r/")[-1].split("/")[0])


def _refused(*what: Any) -> None:
    with _block_lock:
        _block["refused"].update(what)
        if len(_block["refused"]) >= _REFUSALS:
            _block.update(until=max(_block["until"], time.time() + 600), refused=set())


def _get_json(url: str, params: dict | None = None) -> dict | list | None:
    if blocked():
        return None
    try:
        resp = requests.get(url, headers={"User-Agent": _UA},
                            params=params or {}, timeout=_TIMEOUT)
        _note(resp, url)
        if resp.status_code != 200:
            return None
        return resp.json()
    except requests.Timeout:
        _refused(object(), object())      # counts double: stalling hits every sub at once, so one round of it is enough
        return None
    except Exception:
        return None


def _norm_post(d: dict, sub: str) -> dict[str, Any]:
    return {
        "kind": "post",
        "sub": sub,
        "title": d.get("title", "") or "",
        "text": d.get("selftext", "") or "",
        "score": int(d.get("score", 0) or 0),
        "num_comments": int(d.get("num_comments", 0) or 0),
        "url": "https://www.reddit.com" + (d.get("permalink", "") or ""),
        "created": float(d.get("created_utc", 0) or 0),
        "flair": d.get("link_flair_text") or "",
    }


def _fetch_listing(sub: str, listing: str, limit: int,
                   pages: int = 1) -> list[dict[str, Any]]:
    """One subreddit listing, optionally paginated via the `after` cursor."""
    out: list[dict[str, Any]] = []
    after = None
    for _ in range(max(1, pages)):
        params = {"limit": min(100, limit), "raw_json": 1}
        if listing == "top":
            params["t"] = "day"
        if after:
            params["after"] = after
        data = _get_json(f"https://www.reddit.com/r/{sub}/{listing}.json", params)
        if not isinstance(data, dict):
            break
        block = data.get("data", {})
        children = block.get("children", [])
        if not children:
            break
        for c in children:
            d = c.get("data", {})
            if d.get("stickied"):
                continue
            out.append(_norm_post(d, sub))
        after = block.get("after")
        if not after:
            break
        time.sleep(0.4)
    return out


def _fetch_sub_comments(sub: str, limit: int = 100) -> list[dict[str, Any]]:
    """A subreddit's recent comments site-wide — one request, up to 100 comments.

    This is where the daily-discussion ticker spam lives.
    """
    data = _get_json(f"https://www.reddit.com/r/{sub}/comments.json",
                     {"limit": min(100, limit), "raw_json": 1})
    if not isinstance(data, dict):
        return []
    out: list[dict[str, Any]] = []
    for c in data.get("data", {}).get("children", []):
        d = c.get("data", {})
        body = d.get("body", "") or ""
        if not body or body in ("[deleted]", "[removed]"):
            continue
        out.append({
            "kind": "comment",
            "sub": sub,
            "title": "",
            "text": body,
            "score": int(d.get("score", 0) or 0),
            "num_comments": 0,
            "url": "https://www.reddit.com" + (d.get("permalink", "") or ""),
            "created": float(d.get("created_utc", 0) or 0),
            "flair": "",
        })
    return out


def _fetch_praw(subs: list[str], listings: list[str], limit: int,
                include_comments: bool) -> list[dict[str, Any]]:
    import praw  # optional dependency
    cfg = CONFIG["reddit"]
    reddit = praw.Reddit(client_id=cfg["client_id"],
                         client_secret=cfg["client_secret"],
                         user_agent=cfg["user_agent"])
    out: list[dict[str, Any]] = []
    for sub in subs:
        sr = reddit.subreddit(sub)
        for listing in listings:
            fn = {"hot": sr.hot, "new": sr.new, "rising": sr.rising,
                  "top": sr.top}.get(listing, sr.hot)
            for p in fn(limit=limit):
                if getattr(p, "stickied", False):
                    continue
                out.append({
                    "kind": "post", "sub": sub, "title": p.title or "",
                    "text": p.selftext or "", "score": int(p.score),
                    "num_comments": int(p.num_comments),
                    "url": "https://www.reddit.com" + p.permalink,
                    "created": float(p.created_utc),
                    "flair": p.link_flair_text or "",
                })
        if include_comments:
            try:
                for c in sr.comments(limit=100):
                    out.append({
                        "kind": "comment", "sub": sub, "title": "",
                        "text": c.body or "", "score": int(c.score),
                        "num_comments": 0,
                        "url": "https://www.reddit.com" + c.permalink,
                        "created": float(c.created_utc), "flair": "",
                    })
            except Exception:
                pass
    return out


def fetch_posts(subs: list[str], listings: list[str] | None = None,
                limit: int | None = None, pages: int = 1,
                include_comments: bool | None = None) -> list[dict[str, Any]]:
    """Pull posts (and optionally comments) across many subs concurrently."""
    cfg = CONFIG["reddit"]
    listings = listings or cfg.get("listings") or [cfg.get("listing", "hot")]
    limit = limit or cfg["post_limit"]
    if include_comments is None:
        include_comments = bool(cfg.get("include_comments", True))

    if cfg.get("client_id") and cfg.get("client_secret"):
        try:
            return _fetch_praw(subs, listings, limit, include_comments)
        except Exception:
            pass  # fall through to public JSON

    # Build the full job list up front, then run it through one bounded pool.
    jobs: list[tuple[str, str]] = []
    for sub in subs:
        for listing in listings:
            jobs.append((sub, listing))
        if include_comments:
            jobs.append((sub, "__comments__"))

    posts: list[dict[str, Any]] = []
    errors = 0

    give_up = time.time() + _SHORT_WAIT

    def run(job: tuple[int, tuple[str, str]]):
        idx, (sub, listing) = job
        if blocked():
            if _block["until"] > give_up:
                return []
            time.sleep(max(0.0, _block["until"] - time.time()))
        time.sleep(0.2 * (idx % _RATE_WORKERS))  # stagger the opening burst
        try:
            if listing == "__comments__":
                return _fetch_sub_comments(sub, min(100, limit))
            return _fetch_listing(sub, listing, limit, pages)
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=_RATE_WORKERS) as pool:
        for res in pool.map(run, enumerate(jobs)):
            if res is None:
                errors += 1
            else:
                posts.extend(res)

    if not posts and errors:
        raise RedditError(f"All {errors} Reddit fetches failed (network blocked?)")

    # De-duplicate: the same submission appears in hot AND rising AND new.
    seen: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for p in posts:
        key = p["url"] or (p["sub"] + p["title"][:80] + p["text"][:80])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(p)
    return deduped
