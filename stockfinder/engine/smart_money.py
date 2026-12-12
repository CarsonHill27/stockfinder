"""Smart-money signal: what people with skin (or information) in the game are doing.

Folds four independent feeds into one -1..+1 number per ticker:

  * **Insider open-market trades** (SEC Form 4 + Finviz via Apify). Buys count
    fully; sells count at a quarter weight, because insiders sell for a hundred
    boring reasons but buy for basically one.
  * **Congress trades** (STOCK Act PTRs via Apify). Disclosed up to 45 days
    late, so it's a slow tell — weighted lighter than insiders.
  * **Options flow** (Yahoo chains). Call/put skew, sharpened when there's
    *unusual* volume (volume ≫ open interest = fresh positioning today).
  * **Analyst stance** (Yahoo). Consensus rating and distance to mean target.

Missing data is neutral (0), never negative — no penalty for being a small
company nobody files on. The final weight in the composite is tunable and the
auto-tuner will tell you whether it earns its keep.
"""
from __future__ import annotations

import math
from typing import Any


def _tanh(x: float) -> float:
    return math.tanh(x)


def trades_score(trades: list[dict], congress: bool = False) -> tuple[float, list[str]]:
    buys = [t for t in trades if t.get("side") == "buy"]
    sells = [t for t in trades if t.get("side") == "sell"]
    if not buys and not sells:
        return 0.0, []
    buy_usd = sum(float(t.get("amount_usd") or 0) for t in buys)
    sell_usd = sum(float(t.get("amount_usd") or 0) for t in sells)
    # count-based term so disclosed-but-unpriced trades still register
    count_term = (len(buys) - 0.25 * len(sells)) / 3.0
    usd_term = (buy_usd - 0.25 * sell_usd) / (250_000 if congress else 1_000_000)
    score = _tanh(0.5 * count_term + 0.5 * usd_term)
    who = "Congress" if congress else "Insider"
    notes = []
    if buys:
        notes.append(f"{len(buys)} {who.lower()} buy(s)"
                     + (f" ≈ ${buy_usd/1e6:.2f}M" if buy_usd >= 50_000 else ""))
    if sells:
        notes.append(f"{len(sells)} {who.lower()} sell(s)")
    return score, notes


def options_score(flow: dict | None) -> tuple[float, list[str]]:
    if not flow:
        return 0.0, []
    total = (flow.get("call_volume") or 0) + (flow.get("put_volume") or 0)
    if total < 200:
        return 0.0, []  # too thin to mean anything
    skew = float(flow.get("flow_skew") or 0)
    conviction = 1.0 if flow.get("unusual_count") else 0.5
    notes = []
    if flow.get("unusual_count"):
        notes.append(f"{flow['unusual_count']} unusual option prints "
                     f"(calls ${flow.get('unusual_call_premium',0)/1e3:.0f}K / "
                     f"puts ${flow.get('unusual_put_premium',0)/1e3:.0f}K)")
    cp = flow.get("call_put_ratio")
    if cp is not None:
        notes.append(f"C/P volume {cp}")
    return max(-1.0, min(1.0, skew * conviction)), notes


def analyst_score(f: dict | None, price: float | None) -> tuple[float, list[str]]:
    if not f:
        return 0.0, []
    parts, notes = [], []
    rm = f.get("rec_mean")
    if isinstance(rm, (int, float)) and (f.get("analysts") or 0) >= 3:
        parts.append(max(-1.0, min(1.0, (3.0 - rm) / 2.0)))
        notes.append(f"Analysts {f.get('rec_key','').replace('_',' ') or rm} ({f.get('analysts')})")
    tgt = f.get("target_mean")
    if price and isinstance(tgt, (int, float)) and tgt > 0:
        upside = (tgt / price - 1) * 100
        parts.append(max(-1.0, min(1.0, upside / 40.0)))
        notes.append(f"Target ${tgt:.2f} ({upside:+.0f}%)")
    if not parts:
        return 0.0, notes
    return sum(parts) / len(parts), notes


def combine(*, insider: list[dict] | None = None, congress: list[dict] | None = None,
            flow: dict | None = None, fundamentals: dict | None = None,
            price: float | None = None) -> dict[str, Any]:
    pieces = []
    notes: list[str] = []
    for score, n, w in (
            (*trades_score(insider or []), 0.35),
            (*trades_score(congress or [], congress=True), 0.15),
            (*options_score(flow), 0.30),
            (*analyst_score(fundamentals, price), 0.20)):
        if score or n:
            pieces.append((score, w))
            notes.extend(n)
    if not pieces:
        return {"smart_money": 0.0, "smart_notes": [], "smart_sources": 0}
    tw = sum(w for _, w in pieces)
    val = sum(s * w for s, w in pieces) / tw
    # shrink toward neutral when only one weak source spoke
    val *= min(1.0, 0.5 + 0.25 * len(pieces))
    return {"smart_money": round(max(-1.0, min(1.0, val)), 3),
            "smart_notes": notes[:6], "smart_sources": len(pieces)}
