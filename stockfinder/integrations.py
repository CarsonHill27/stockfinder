"""Optional integrations: push notifications, Claude briefs, Alpaca position sync.

Each one is dormant until its key/URL is filled in under Settings, and each
fails soft — a dead webhook never breaks a scan.
"""
from __future__ import annotations

import json
from typing import Any, Callable

import requests

from .config import CONFIG

# The desktop shell registers a callback here so the tray can show a Windows
# toast. Kept as a hook so the server has no dependency on the GUI layer.
desktop_notifier: Callable[[str, str], None] | None = None


# ------------------------------------------------------------- notifications --
def notify(title: str, body: str, kind: str = "info") -> dict[str, bool]:
    """Fan a message out to every configured channel."""
    n = CONFIG["notify"]
    sent = {}
    if n.get("desktop") and desktop_notifier:
        try:
            desktop_notifier(title, body)
            sent["desktop"] = True
        except Exception:
            sent["desktop"] = False
    hook = (n.get("discord_webhook") or "").strip()
    if hook:
        try:
            color = {"sell": 0xF0616D, "buy": 0x2EC27E, "degen": 0xF5A623}.get(kind, 0x4C8DFF)
            r = requests.post(hook, json={"embeds": [{
                "title": title[:250], "description": body[:4000], "color": color,
                "footer": {"text": "StockFinder · not financial advice"}}]}, timeout=10)
            sent["discord"] = r.status_code in (200, 204)
        except Exception:
            sent["discord"] = False
    topic = (n.get("ntfy_topic") or "").strip()
    if topic:
        try:
            url = topic if topic.startswith("http") else f"https://ntfy.sh/{topic}"
            r = requests.post(url, data=body.encode("utf-8"),
                              headers={"Title": title.encode("ascii", "ignore").decode(),
                                       "Tags": {"sell": "warning", "buy": "chart_with_upwards_trend",
                                                "degen": "game_die"}.get(kind, "bell")},
                              timeout=10)
            sent["ntfy"] = r.status_code == 200
        except Exception:
            sent["ntfy"] = False
    return sent


# ------------------------------------------------------------- claude briefs --
def ai_brief(ticker: str, signal: dict | None, extra: dict | None = None) -> dict[str, Any]:
    """Ask Claude to explain *why* a ticker is flagged, from the data we hold.

    We send the numbers StockFinder computed (not the web), and ask for a short
    bull case / bear case / what-to-check list. The model is told plainly that
    this is research support, not advice.
    """
    key = (CONFIG["keys"].get("anthropic") or "").strip()
    if not key:
        return {"ok": False, "error": "Add an Anthropic API key in Settings to enable briefs."}
    facts = {"ticker": ticker, "signal": _slim(signal or {}), "extra": extra or {}}
    prompt = (
        "You are a sharp, skeptical equity research assistant inside a personal "
        "stock-signal app. Using ONLY the JSON data below (social chatter, sentiment, "
        "momentum, insider/congress/options flow, fundamentals), write a brief for a "
        "retail trader. Format in Markdown with these sections:\n"
        "**What's driving the signal** (2-3 bullets)\n**Bull case** (2 bullets)\n"
        "**Bear case / red flags** (2-3 bullets — call out pump risk, dilution, "
        "crowded trades)\n**Check before acting** (3 bullets of concrete things to "
        "verify).\nKeep it under 220 words. Do not tell them to buy or sell; this is "
        "research support, not financial advice.\n\nDATA:\n" + json.dumps(facts, default=str)[:12000])
    try:
        r = requests.post("https://api.anthropic.com/v1/messages", timeout=60, headers={
            "x-api-key": key, "anthropic-version": "2023-06-01",
            "content-type": "application/json"}, json={
            "model": CONFIG["keys"].get("anthropic_model") or "claude-haiku-5-5",
            "max_tokens": 700,
            "messages": [{"role": "user", "content": prompt}]})
        if r.status_code != 200:
            return {"ok": False, "error": f"Anthropic {r.status_code}: {r.text[:200]}"}
        parts = r.json().get("content") or []
        text = "".join(p.get("text", "") for p in parts if p.get("type") == "text")
        return {"ok": True, "markdown": text}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _slim(sig: dict) -> dict:
    drop = {"sample_posts", "news", "spark", "components"}
    out = {k: v for k, v in sig.items() if k not in drop}
    out["headlines"] = [n.get("title") for n in (sig.get("news") or [])][:5]
    out["sample_posts"] = [p.get("title") for p in (sig.get("sample_posts") or [])][:5]
    out["components"] = sig.get("components")
    return out


# --------------------------------------------------------------- alpaca sync --
def alpaca_positions() -> dict[str, Any]:
    k, s = CONFIG["keys"].get("alpaca_key"), CONFIG["keys"].get("alpaca_secret")
    if not k or not s:
        return {"ok": False, "error": "Add Alpaca key + secret in Settings."}
    base = ("https://paper-api.alpaca.markets" if CONFIG["keys"].get("alpaca_paper", True)
            else "https://api.alpaca.markets")
    try:
        r = requests.get(f"{base}/v2/positions", timeout=15, headers={
            "APCA-API-KEY-ID": k, "APCA-API-SECRET-KEY": s})
        if r.status_code != 200:
            return {"ok": False, "error": f"Alpaca {r.status_code}: {r.text[:200]}"}
        rows = [{"ticker": p.get("symbol"), "shares": float(p.get("qty") or 0),
                 "cost_basis": float(p.get("avg_entry_price") or 0)}
                for p in r.json() if p.get("asset_class", "us_equity") == "us_equity"]
        return {"ok": True, "positions": rows}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def sync_alpaca_into_portfolio() -> dict[str, Any]:
    """Upsert Alpaca positions into holdings (by ticker). Keeps your sell rules."""
    from . import db
    res = alpaca_positions()
    if not res.get("ok"):
        return res
    existing = {h["ticker"]: h for h in db.list_holdings()}
    added = updated = 0
    for p in res["positions"]:
        h = existing.get(p["ticker"])
        if h:
            db.update_holding(h["id"], shares=p["shares"], cost_basis=p["cost_basis"])
            updated += 1
        else:
            db.add_holding(p["ticker"], p["shares"], p["cost_basis"], notes="alpaca")
            added += 1
    return {"ok": True, "added": added, "updated": updated}
