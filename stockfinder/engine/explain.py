"""Take a signal score apart: points per component, what moved since the last
scan, and what would have to change to reach the next rating.

score = 100 × Σ(component × weight) / Σ(weight), so each component's share is
simply component × weight / total weight × 100, and the shares add up to the
score. Everything here is arithmetic on stored numbers, not a new opinion.
"""
from __future__ import annotations

import json
import math
import threading
from typing import Any

from .. import db
from ..config import CONFIG

COMPONENTS = ("mention_volume", "mention_velocity", "social_sentiment", "news_sentiment",
              "price_momentum", "smart_money")
LABEL = {"mention_volume": "Mention volume", "mention_velocity": "Mention velocity",
         "social_sentiment": "Social sentiment", "news_sentiment": "News sentiment",
         "price_momentum": "Price momentum", "smart_money": "Smart money"}
WEIGHTS_KEY = "explain:weights"
FIT_TOL = 0.12          # components are stored to 3 decimals, which can shift a score by about this much
# scans made from the sample data don't count as history once the app runs live
NOT_DEMO = "COALESCE(json_extract(CASE WHEN json_valid(s.summary) THEN s.summary END, '$.used_demo'), 0) = 0"
_lock = threading.Lock()


def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def round_to_total(parts: dict[str, float], total: float, d: int = 1) -> dict[str, float]:
    """Round every part to `d` decimals so that they add up to `total` exactly
    (largest-remainder method: the parts closest to the next step get the slack)."""
    if not parts:
        return {}
    unit = 10 ** d
    floor = {k: math.floor(v * unit + 1e-9) for k, v in parts.items()}
    left = round(total * unit) - sum(floor.values())
    order = sorted(parts, key=lambda k: parts[k] * unit - floor[k], reverse=left > 0)
    step = 1 if left > 0 else -1
    for i in range(abs(left)):
        floor[order[i % len(order)]] += step
    return {k: v / unit for k, v in floor.items()}


def points(comps: dict[str, float], weights: dict[str, float]) -> dict[str, float]:
    """Unrounded points each component adds to the 0-100 score."""
    total = sum(max(0.0, _num(weights.get(k)) or 0.0) for k in comps) or 1.0
    return {k: v * max(0.0, _num(weights.get(k)) or 0.0) / total * 100 for k, v in comps.items()}


def components_of(row: dict | None) -> dict[str, float]:
    raw = (row or {}).get("components") or {}
    return {k: v for k in COMPONENTS if (v := _num(raw.get(k))) is not None}


# ---------------------------------------------------------------- weights ---
def remember_weights() -> None:
    """Log the weights when they change. Old scores were made with old weights."""
    cur = {k: float(CONFIG["weights"].get(k, 0) or 0) for k in COMPONENTS}
    with _lock:
        log = db.kv_get(WEIGHTS_KEY)
        log = log if isinstance(log, list) else []
        if log and log[-1].get("weights") == cur:
            return
        db.kv_set(WEIGHTS_KEY, (log + [{"at": db.now_iso(), "weights": cur}])[-40:])


def weights_for(row: dict, candidates: list[dict] | None = None) -> tuple[dict[str, float], bool]:
    """(weights that reproduce this row's stored score, True), trying today's first and
    then past ones; or (today's weights, False) when none of them do."""
    cur = {k: float(CONFIG["weights"].get(k, 0) or 0) for k in COMPONENTS}
    comps, score = components_of(row), _num(row.get("score"))
    if not comps or score is None:
        return cur, False
    if candidates is None:
        log = db.kv_get(WEIGHTS_KEY)
        candidates = [e["weights"] for e in reversed(log) if isinstance(e, dict) and isinstance(e.get("weights"), dict)] \
            if isinstance(log, list) else []
    for w in [cur, *candidates]:
        if abs(sum(points(comps, w).values()) - score) <= FIT_TOL:
            return w, True
    return cur, False


# ------------------------------------------------------------------ parts ---
def decompose(row: dict, weights: dict[str, float] | None = None, exact: bool | None = None) -> dict | None:
    """Points per component. They sum to the row's score when the weights fit it."""
    comps = components_of(row)
    if not comps:
        return None
    if weights is None:
        weights, exact = weights_for(row)
    raw = points(comps, weights)
    stored = _num(row.get("score"))
    calc = sum(raw.values())
    if exact is None:
        exact = stored is not None and abs(calc - stored) <= FIT_TOL
    score = stored if exact and stored is not None else round(calc, 1)
    total_w = sum(max(0.0, weights.get(k, 0)) for k in comps) or 1.0
    share = {k: max(0.0, weights.get(k, 0)) / total_w for k in comps}
    # the slack from stored rounding is spread by weight before the final rounding
    slack = score - calc
    pts = round_to_total({k: raw[k] + slack * share[k] for k in raw}, score)
    vs = round_to_total({k: raw[k] + slack * share[k] - share[k] * 50 for k in raw}, score - 50) if any(share.values()) else {}
    parts = [{"key": k, "label": LABEL[k], "value": round(comps[k] * 100, 1), "weight": round(share[k] * 100, 1),
              "points": pts[k], "max": round(share[k] * 100, 1), "missing": round(share[k] * 100 - pts[k], 1),
              "vs_neutral": vs.get(k, 0.0)} for k in comps]
    return {"score": score, "stored": stored, "exact": bool(exact), "parts": parts,
            "weights": {k: weights.get(k, 0) for k in comps}}


def change(cur: dict, prev: dict) -> dict | None:
    """Score change split by component. If the weights changed in between, the
    part caused by re-weighting is reported on its own."""
    a, b = decompose(prev), decompose(cur)
    if not a or not b:
        return None
    ka, kb = {p["key"]: p for p in a["parts"]}, {p["key"]: p for p in b["parts"]}
    keys = [k for k in COMPONENTS if k in ka or k in kb]
    comp_eff, reweight = {}, 0.0
    for k in keys:
        # a component that didn't exist back then had no weight, so its arrival is a weight effect
        wa = ka[k]["weight"] if k in ka else 0.0
        wb = kb[k]["weight"] if k in kb else 0.0
        va = (ka.get(k) or kb.get(k))["value"] / 100
        vb = (kb.get(k) or ka.get(k))["value"] / 100
        comp_eff[k] = (vb - va) * wb
        reweight += va * (wb - wa)
    same = abs(reweight) < 0.05 and all(abs((ka[k]["weight"] if k in ka else 0) - (kb[k]["weight"] if k in kb else 0)) < 0.05 for k in keys)
    delta = round(b["score"] - a["score"], 1)
    raw = dict(comp_eff) if same else {**comp_eff, "_weights": reweight}
    steps = round_to_total(raw, delta)
    out = [{"key": k, "label": LABEL.get(k, "Weights changed"), "delta": steps[k]} for k in raw]
    return {"from": a["score"], "to": b["score"], "delta": delta, "steps": out, "reweighted": not same,
            "from_rating": prev.get("rating"), "to_rating": cur.get("rating"),
            "drivers": _drivers(prev, cur), "prev_at": prev.get("_ran_at"), "price_from": prev.get("price"), "price_to": cur.get("price")}


def _drivers(prev: dict, cur: dict) -> list[dict]:
    out = []
    for key, label in (("mentions", "Mentions"), ("social_sentiment", "Social sentiment"), ("news_sentiment", "News sentiment"),
                       ("momentum", "Momentum"), ("smart_money", "Smart money"), ("price", "Price")):
        x, y = _num(prev.get(key)), _num(cur.get(key))
        if x is not None and y is not None and abs(x - y) > 1e-9:
            out.append({"key": key, "label": label, "from": x, "to": y})
    return out


# ------------------------------------------------------- distance to a rating
def ladder() -> list[tuple[str, float]]:
    t = CONFIG["thresholds"]
    return [("Neutral", 30.0), ("Watch", float(t["watch"])), ("Buy", float(t["buy"])), ("Strong Buy", float(t["strong_buy"]))]


def _in_units(key: str, c: float, row: dict, max_mentions: float | None) -> str | None:
    """A component value written in the units it was made from."""
    if key in ("social_sentiment", "news_sentiment", "smart_money", "price_momentum"):
        name = {"social_sentiment": "social sentiment", "news_sentiment": "news sentiment",
                "smart_money": "smart money", "price_momentum": "momentum"}[key]
        return f"{name} of {2 * c - 1:+.2f}"
    if key == "mention_velocity":
        prior = _num(row.get("prior_mentions"))
        if not prior or prior <= 0:
            return None
        return f"about {math.ceil(prior * 2 ** ((c - 0.5) * 4) - 1e-9):,} mentions, against {prior:,.0f} in the comparison sample"
    if key == "mention_volume" and max_mentions:
        return f"about {math.ceil(math.expm1(c * math.log1p(max_mentions)) - 1e-9):,} mentions (the loudest ticker has {max_mentions:,.0f})"
    return None


def next_rating(row: dict, dec: dict, max_mentions: float | None = None) -> dict:
    """Points to the next rating, and what it would take from each component alone."""
    score = dec["score"]
    up = next(((n, t) for n, t in ladder() if score < t), None)
    below = [(n, t) for n, t in ladder() if score >= t]
    out: dict[str, Any] = {"score": score, "floor": {"rating": below[-1][0], "at": below[-1][1], "cushion": round(score - below[-1][1], 1)} if below else None,
                           "next": None, "routes": []}
    if not up:
        return out
    gap = up[1] - score
    out["next"] = {"rating": up[0], "at": up[1], "gap": round(gap, 1)}
    for p in sorted(dec["parts"], key=lambda p: -p["missing"]):
        w = p["weight"] / 100
        if w <= 0:
            continue
        need = p["value"] / 100 + gap / (w * 100)
        ok = need <= 1 + 1e-9
        out["routes"].append({"key": p["key"], "label": p["label"], "possible": ok, "from": p["value"],
                              "to": round(min(need, 1) * 100, 1), "room": p["missing"],
                              "means": _in_units(p["key"], min(need, 1.0), row, max_mentions) if ok else None})
    return out


def gate(row: dict) -> dict:
    """Whether the quality gate caps this name now, or would if it earned a Buy."""
    capped = row.get("rating_capped")
    if capped:
        return {"state": "capped", "from": capped.get("from"), "to": capped.get("to"), "reason": capped.get("reason")}
    q = row.get("quality")
    if not q:
        return {"state": "unknown", "reason": "No fundamentals on this row, so the quality gate can't judge it."}
    if row.get("is_degen"):
        return {"state": "degen", "reason": "Degen plays skip the quality gate. They carry a risk tier instead."}
    from . import quality
    why = quality.gate_reason({**row, "rating": "Buy"}, q)
    return {"state": "would_cap", "reason": why} if why else {"state": "clear", "reason": None}


def explain(row: dict, prev: dict | None = None, max_mentions: float | None = None) -> dict | None:
    dec = decompose(row)
    if not dec:
        return None
    from . import scoring
    drag = max(dec["parts"], key=lambda p: p["missing"])
    lift = max(dec["parts"], key=lambda p: p["points"])
    return {**dec, "ticker": row.get("ticker"), "rating": row.get("rating"), "score_rating": scoring.rating(dec["score"]),
            "drag": {k: drag[k] for k in ("key", "label", "value", "missing", "weight")},
            "lift": {k: lift[k] for k in ("key", "label", "value", "points", "weight")},
            "next": next_rating(row, dec, max_mentions), "gate": gate(row), "thresholds": ladder(),
            "inputs": {"mentions": row.get("mentions"), "prior_mentions": row.get("prior_mentions"), "max_mentions": max_mentions,
                       "social_sentiment": row.get("social_sentiment"), "news_sentiment": row.get("news_sentiment"),
                       "momentum": row.get("momentum"), "smart_money": row.get("smart_money"),
                       "smart_notes": (row.get("smart_notes") or [])[:4]},
            "change": change(row, prev) if prev else None}


def previous_row(row: dict) -> dict | None:
    """This ticker's row from the scan before the one shown. Demo scans are skipped."""
    with db.get_conn() as conn:
        got = conn.execute(
            f"""SELECT g.ran_at, g.detail FROM signals g JOIN scans s ON s.id = g.scan_id
               WHERE g.ticker=? AND s.kind='full'
                 AND {NOT_DEMO}
               ORDER BY g.id DESC LIMIT 2""", (row.get("ticker"),)).fetchall()
    out = []
    for g in got:
        try:
            out.append({**json.loads(g["detail"]), "_ran_at": g["ran_at"]})
        except (TypeError, ValueError):
            continue
    if not out:
        return None
    same = all(out[0].get(k) == row.get(k) for k in ("score", "price", "mentions", "components"))
    return (out[1] if len(out) > 1 else None) if same else out[0]
