"""Weight auto-tuning — close the loop from measured performance back into scoring.

`performance.py` answers "did the calls work?". This module answers the follow-up:
"then what should the weights be?"

Every stored signal keeps its five normalised components (mention volume, velocity,
social sentiment, news sentiment, price momentum) alongside the price at the time.
Pair that with today's price and each past signal becomes a labelled training row:

    components -> realised forward return

We rank-correlate each component against forward return, and steer the weights
toward whichever components actually predicted returns.

Deliberately conservative, because this is a small, noisy, non-stationary dataset:
  * Spearman (rank) correlation, not Pearson — one 400% meme runner shouldn't
    redefine your strategy.
  * A hard minimum-sample gate; below it we refuse to suggest anything.
  * Shrinkage toward the current weights that scales with sample size, so thin
    data nudges rather than lurches.
  * A per-component floor, so no signal is ever fully switched off on the strength
    of one bad month.
  * A chronological train/test split, so the reported improvement is out-of-sample
    rather than the in-sample number that always flatters itself.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from .. import db
from ..config import CONFIG, ROOT

COMPONENTS = ["mention_volume", "mention_velocity", "social_sentiment",
              "news_sentiment", "price_momentum", "smart_money"]
# Components added after launch: older stored signals lack them, so they are
# back-filled with the neutral value instead of throwing that history away.
NEUTRAL_BACKFILL = {"smart_money": 0.5}

MIN_OBSERVATIONS = 30      # below this we refuse to suggest weights at all
CONFIDENT_AT = 200         # sample size where we allow the largest step
MAX_STEP = 0.50            # never move more than halfway to the raw suggestion
WEIGHT_FLOOR = 0.05        # every component keeps at least this much influence


# --------------------------------------------------------------------- stats --
def _ranks(xs: list[float]) -> list[float]:
    """Ranks with ties averaged (needed for a correct Spearman)."""
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def pearson(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    if n < 3:
        return 0.0
    mx, my = sum(xs) / n, sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = sum((x - mx) ** 2 for x in xs) ** 0.5
    dy = sum((y - my) ** 2 for y in ys) ** 0.5
    if dx == 0 or dy == 0:
        return 0.0
    return num / (dx * dy)


def spearman(xs: list[float], ys: list[float]) -> float:
    if len(xs) < 3:
        return 0.0
    return pearson(_ranks(xs), _ranks(ys))


# --------------------------------------------------------- data preparation --
def collect_observations(quote_fn: Callable[[str], dict | None],
                         min_age_hours: float = 12.0,
                         min_spacing_days: float = 5.0) -> list[dict[str, Any]]:
    """Past signals that carry components, paired with their realised return.

    Two deliberate choices here, both to stop the fit from lying to us:

    * **Spacing.** Consecutive scans of the same ticker are near-duplicates — a
      name that trends for a week would otherwise contribute a dozen correlated
      rows and quietly dominate the fit. We keep at most one observation per
      ticker per `min_spacing_days`.
    * **Time normalisation.** A call from 30 days ago has had ten times as long to
      move as one from 3 days ago, so raw returns aren't comparable across ages —
      any component that happened to be high in older scans would look predictive
      purely through elapsed time. We rank on return *per day* instead.
    """
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=min_age_hours)
    kept: dict[str, list[datetime]] = {}
    picked: list[dict] = []

    with db.get_conn() as conn:
        rows = conn.execute(
            """SELECT ran_at, ticker, price, detail FROM signals
               WHERE price IS NOT NULL AND price > 0 AND detail IS NOT NULL
               ORDER BY id ASC""").fetchall()

    for r in rows:
        try:
            ts = datetime.fromisoformat(r["ran_at"])
            ts = ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
        except Exception:
            continue
        if ts > cutoff:
            continue

        seen = kept.setdefault(r["ticker"], [])
        if any(abs((ts - s).total_seconds()) < min_spacing_days * 86400 for s in seen):
            continue  # too close to one we already took for this ticker

        try:
            detail = json.loads(r["detail"])
        except Exception:
            continue
        comps = dict(detail.get("components") or {})
        for c, v in NEUTRAL_BACKFILL.items():
            comps.setdefault(c, v)
        if not all(c in comps for c in COMPONENTS):
            continue  # pre-dates component storage

        seen.append(ts)
        picked.append({
            "ticker": r["ticker"], "called_at": r["ran_at"], "called_dt": ts,
            "price_then": float(r["price"]),
            "components": {c: float(comps[c]) for c in COMPONENTS},
        })

    obs: list[dict[str, Any]] = []
    price_cache: dict[str, float | None] = {}
    for o in picked:
        t = o["ticker"]
        if t not in price_cache:
            price_cache[t] = (quote_fn(t) or {}).get("price")
        now_price = price_cache[t]
        if not now_price or not o["price_then"]:
            continue
        age_days = max(0.5, (now - o["called_dt"]).total_seconds() / 86400)
        ret = (float(now_price) / o["price_then"] - 1.0) * 100
        obs.append({
            "ticker": t, "called_at": o["called_at"],
            "components": o["components"],
            "price_then": o["price_then"], "price_now": float(now_price),
            "return_pct": ret,
            "age_days": round(age_days, 2),
            # the value we actually rank on — comparable across call ages
            "daily_return_pct": ret / age_days,
        })
    obs.sort(key=lambda o: o["called_at"])
    return obs


def composite(components: dict[str, float], weights: dict[str, float]) -> float:
    total = sum(weights.get(c, 0.0) for c in COMPONENTS) or 1.0
    return sum(components[c] * weights.get(c, 0.0) for c in COMPONENTS) / total * 100.0


def score_correlation(obs: list[dict], weights: dict[str, float]) -> float:
    """Rank correlation between the composite score and realised return."""
    if len(obs) < 3:
        return 0.0
    return spearman([composite(o["components"], weights) for o in obs],
                    [o["daily_return_pct"] for o in obs])


# ------------------------------------------------------------------- tuning --
def _normalise(raw: dict[str, float]) -> dict[str, float]:
    total = sum(raw.values())
    if total <= 0:
        return {c: 1.0 / len(COMPONENTS) for c in COMPONENTS}
    return {c: v / total for c, v in raw.items()}


def _apply_floor(w: dict[str, float]) -> dict[str, float]:
    """Guarantee every component keeps WEIGHT_FLOOR, then renormalise."""
    floored = {c: max(WEIGHT_FLOOR, w.get(c, 0.0)) for c in COMPONENTS}
    return _normalise(floored)


def suggest(obs: list[dict], current: dict[str, float] | None = None) -> dict[str, Any]:
    """Derive suggested weights from which components actually predicted returns."""
    current = dict(current or CONFIG["weights"])
    current = _normalise({c: float(current.get(c, 0.0)) for c in COMPONENTS})
    n = len(obs)

    if n < MIN_OBSERVATIONS:
        return {
            "ok": False,
            "reason": (f"Only {n} scored observations with component data — need at "
                       f"least {MIN_OBSERVATIONS} before weight suggestions mean "
                       f"anything. Keep scanning."),
            "observations": n, "current": current, "suggested": current,
            "correlations": [], "improvement": None,
        }

    rets = [o["daily_return_pct"] for o in obs]
    correlations = []
    raw: dict[str, float] = {}
    for c in COMPONENTS:
        vals = [o["components"][c] for o in obs]
        sp = spearman(vals, rets)
        correlations.append({"component": c, "spearman": round(sp, 4),
                             "pearson": round(pearson(vals, rets), 4)})
        raw[c] = max(0.0, sp)          # negative predictors get zeroed, then floored

    if sum(raw.values()) <= 0:
        return {
            "ok": False,
            "reason": ("No component showed a positive relationship with forward "
                       "returns over this sample. Leaving weights alone — that's a "
                       "signal the strategy isn't working, not a tuning problem."),
            "observations": n, "current": current, "suggested": current,
            "correlations": correlations, "improvement": None,
        }

    target = _apply_floor(_normalise(raw))

    # Shrinkage: step further only as the sample grows.
    step = MAX_STEP * min(1.0, n / CONFIDENT_AT)
    blended = _apply_floor(
        {c: current[c] * (1 - step) + target[c] * step for c in COMPONENTS})

    # Honest evaluation: fit on the older half, measure on the newer half.
    split = max(3, int(n * 0.6))
    train, test = obs[:split], obs[split:]
    improvement = None
    if len(test) >= 5:
        train_raw = {}
        train_rets = [o["daily_return_pct"] for o in train]
        for c in COMPONENTS:
            train_raw[c] = max(0.0, spearman([o["components"][c] for o in train],
                                             train_rets))
        if sum(train_raw.values()) > 0:
            oos_target = _apply_floor(_normalise(train_raw))
            oos_blended = _apply_floor(
                {c: current[c] * (1 - step) + oos_target[c] * step for c in COMPONENTS})
            before = score_correlation(test, current)
            after = score_correlation(test, oos_blended)
            improvement = {
                "train_n": len(train), "test_n": len(test),
                "corr_before": round(before, 4), "corr_after": round(after, 4),
                "delta": round(after - before, 4),
            }

    return {
        "ok": True, "reason": "", "observations": n,
        "current": {c: round(current[c], 4) for c in COMPONENTS},
        "suggested": {c: round(blended[c], 4) for c in COMPONENTS},
        "raw_target": {c: round(target[c], 4) for c in COMPONENTS},
        "step": round(step, 3),
        "correlations": correlations,
        "in_sample": {
            "corr_current": round(score_correlation(obs, current), 4),
            "corr_suggested": round(score_correlation(obs, blended), 4),
        },
        "improvement": improvement,
    }


def analyse(quote_fn: Callable[[str], dict | None],
            min_age_hours: float = 12.0) -> dict[str, Any]:
    obs = collect_observations(quote_fn, min_age_hours)
    out = suggest(obs)
    out["sample"] = [
        {"ticker": o["ticker"], "return_pct": round(o["return_pct"], 2),
         "daily_return_pct": round(o["daily_return_pct"], 3),
         "age_days": o["age_days"], "called_at": o["called_at"]}
        for o in obs[:200]]
    return out


# ------------------------------------------------------------------- apply ---
def apply_weights(weights: dict[str, float]) -> dict[str, Any]:
    """Persist weights to config.yaml and hot-swap them into the running app."""
    import yaml

    clean = _normalise({c: max(0.0, float(weights.get(c, 0.0))) for c in COMPONENTS})

    cfg_path = ROOT / "config.yaml"
    existing: dict[str, Any] = {}
    if cfg_path.exists():
        with open(cfg_path, "r", encoding="utf-8") as fh:
            existing = yaml.safe_load(fh) or {}
    elif (ROOT / "config.example.yaml").exists():
        with open(ROOT / "config.example.yaml", "r", encoding="utf-8") as fh:
            existing = yaml.safe_load(fh) or {}

    existing["weights"] = {c: round(clean[c], 4) for c in COMPONENTS}
    with open(cfg_path, "w", encoding="utf-8") as fh:
        yaml.safe_dump(existing, fh, sort_keys=False, default_flow_style=False)

    # Mutate in place — every module holds a reference to this same dict, so the
    # new weights take effect on the next scan without a restart.
    CONFIG["weights"].clear()
    CONFIG["weights"].update({c: round(clean[c], 4) for c in COMPONENTS})

    return {"ok": True, "weights": CONFIG["weights"], "written_to": str(cfg_path)}
