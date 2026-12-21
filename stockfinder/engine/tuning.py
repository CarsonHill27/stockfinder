"""Weight auto-tuning — close the loop from measured performance back into scoring.

`performance.py` answers "did the calls work?". This module answers the follow-up:
"then what should the weights be?"

Every stored signal keeps its five normalised components (mention volume, velocity,
social sentiment, news sentiment, price momentum) alongside the price at the time.
Pair that with a later price and each past signal becomes a labelled training row:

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
from .report_card import real_only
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
def _component_rows(cutoff: datetime, min_spacing_days: float) -> list[dict[str, Any]]:
    """Signals at/before ``cutoff`` that carry components, at most one per ticker
    per ``min_spacing_days`` (consecutive scans of a name are near-duplicates)."""
    kept: dict[str, list[datetime]] = {}
    picked: list[dict] = []

    with db.get_conn() as conn:
        rows = conn.execute(
            f"""SELECT ran_at, ticker, price, detail FROM signals
               WHERE price IS NOT NULL AND price > 0 AND detail IS NOT NULL {real_only()}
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
    return picked


def collect_observations(quote_fn: Callable[[str], dict | None],
                         min_age_hours: float = 12.0,
                         min_spacing_days: float = 5.0) -> list[dict[str, Any]]:
    """Past signals that carry components, paired with their realised return
    to today's quote (used by the weight suggester; the report card's
    walk-forward check uses ``collect_horizon_observations`` instead).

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
    picked = _component_rows(now - timedelta(hours=min_age_hours), min_spacing_days)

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


def collect_horizon_observations(label_fn: Callable[[str, datetime, float], dict | None],
                                 now: datetime | None = None, horizon: int = 10,
                                 min_spacing_days: float = 5.0) -> list[dict[str, Any]]:
    """Like ``collect_observations`` but every label is the call's return over a
    *fixed* holding window (``label_fn`` → ``{"return_pct", "label_end"}``, or
    None while the window is still open / can't be priced).

    Labels that run to today's quote overlap each other and any later test
    period, which leaks the future into a walk-forward fit. Fixed-horizon labels
    carry ``label_end`` so ``walk_forward`` can embargo training rows whose
    window reaches into the test period."""
    now = now or datetime.now(timezone.utc)
    obs: list[dict[str, Any]] = []
    for o in _component_rows(now, min_spacing_days):
        lab = label_fn(o["ticker"], o["called_dt"], o["price_then"])
        if not lab or lab.get("return_pct") is None:
            continue
        ret = float(lab["return_pct"])
        obs.append({
            "ticker": o["ticker"], "called_at": o["called_at"], "components": o["components"],
            "price_then": o["price_then"], "return_pct": ret,
            "label_end": lab.get("label_end"), "age_days": float(horizon),
            # every label covers the same number of sessions, so per-session return ranks the same
            "daily_return_pct": ret / max(1, horizon),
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
            "reason": (f"Only {n} scored observations with component data. StockFinder needs at "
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
                       "returns over this sample, so the weights stay as they are. That points "
                       "to a strategy that isn't working, not a tuning problem."),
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


# ------------------------------------------------------------ walk-forward ---
# `suggest()` already reports a single 60/40 out-of-sample check. The report
# card wants something stricter before it trusts tuned weights with real money:
#
#   * a final **holdout** — tune on the oldest ~70% of calls, then score the
#     newest ~30% the fit never saw, and compare with the in-sample number;
#   * **anchored walk-forward folds** — repeatedly train on everything up to a
#     point in time and test on the next slice, the way the tuner would actually
#     be used week to week. One lucky split can't carry the verdict.
#
# Tuned weights are only "trusted" when they still help on unseen data and the
# out-of-sample correlation hasn't collapsed relative to the in-sample one.

WF_TEST_FRAC = 0.30        # newest share of observations held out
WF_FOLDS = 3               # anchored walk-forward folds
WF_MIN_TEST = 10           # smallest test slice worth scoring
WF_MAX_DECAY = 0.10        # in-sample − out-of-sample correlation we tolerate
WF_MIN_EDGE = 0.0          # out-of-sample correlation to beat (tweak freely)


def fit_weights(train: list[dict], current: dict[str, float] | None = None) -> dict[str, float] | None:
    """Weights `suggest()` would recommend from `train` alone (same rules:
    positive Spearman only, floor, shrinkage toward `current`). None when no
    component predicted anything in this slice."""
    current = _normalise({c: float((current or CONFIG["weights"]).get(c, 0.0)) for c in COMPONENTS})
    if len(train) < 3:
        return None
    rets = [o["daily_return_pct"] for o in train]
    raw = {c: max(0.0, spearman([o["components"][c] for o in train], rets)) for c in COMPONENTS}
    if sum(raw.values()) <= 0:
        return None
    target = _apply_floor(_normalise(raw))
    step = MAX_STEP * min(1.0, len(train) / CONFIDENT_AT)
    return _apply_floor({c: current[c] * (1 - step) + target[c] * step for c in COMPONENTS})


def _ts(v: Any) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(v))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def embargo(train: list[dict], test: list[dict]) -> tuple[list[dict], int]:
    """Drop training rows whose label window ends after the first test call —
    their labels overlap the test period, so keeping them would leak the
    future into the fit. Rows without ``label_end`` are kept as they are."""
    t0 = _ts(test[0].get("called_at")) if test else None
    if t0 is None:
        return train, 0
    kept = [o for o in train
            if not (o.get("label_end") and (_ts(o["label_end"]) or t0) > t0)]
    return kept, len(train) - len(kept)


def walk_forward(obs: list[dict], current: dict[str, float] | None = None,
                 test_frac: float = WF_TEST_FRAC, folds: int = WF_FOLDS) -> dict[str, Any]:
    """Out-of-sample evaluation of the tuner. Pure function of `obs`.

    Returns a dict with ``status`` in ``insufficient | no_signal | holds |
    degrades | fails`` and ``trusted`` (bool) plus the numbers behind it.
    """
    current = _normalise({c: float((current or CONFIG["weights"]).get(c, 0.0)) for c in COMPONENTS})
    data = sorted(obs, key=lambda o: str(o.get("called_at") or ""))
    n = len(data)
    base: dict[str, Any] = {"observations": n, "test_frac": test_frac, "trusted": False,
                            "folds": [], "holdout": None}
    n_test = int(round(n * test_frac))
    if n < MIN_OBSERVATIONS or n_test < WF_MIN_TEST:
        return {**base, "status": "insufficient",
                "reason": (f"{n} observations. Needs at least {max(MIN_OBSERVATIONS, int(WF_MIN_TEST / test_frac + 0.999))} "
                           f"to hold back the newest {test_frac:.0%} as an unseen test set.")}

    train, test = data[:n - n_test], data[n - n_test:]
    train, embargoed = embargo(train, test)
    w = fit_weights(train, current)
    if w is None:
        return {**base, "status": "no_signal",
                "reason": "On the older data no component predicted returns, so there is nothing to tune."}

    ins = score_correlation(train, w)
    oos = score_correlation(test, w)
    cur_oos = score_correlation(test, current)
    holdout = {"train_n": len(train), "test_n": len(test),
               "train_from": train[0].get("called_at"), "test_from": test[0].get("called_at"),
               "in_sample_corr": round(ins, 4), "out_of_sample_corr": round(oos, 4),
               "current_oos_corr": round(cur_oos, 4), "decay": round(ins - oos, 4),
               "delta_vs_current": round(oos - cur_oos, 4), "embargoed": embargoed,
               "weights": {c: round(w[c], 4) for c in COMPONENTS}}

    # anchored walk-forward folds over the whole history
    fold_rows = []
    k = max(1, int(folds))
    chunk = n // (k + 1)
    if chunk >= WF_MIN_TEST // 2:
        for i in range(1, k + 1):
            tr = data[:chunk * i]
            te = data[chunk * i: chunk * (i + 1) if i < k else n]
            tr, emb = embargo(tr, te)
            fw = fit_weights(tr, current)
            if fw is None or len(te) < 3:
                continue
            fold_rows.append({"fold": i, "train_n": len(tr), "test_n": len(te), "embargoed": emb,
                              "oos_corr": round(score_correlation(te, fw), 4),
                              "current_corr": round(score_correlation(te, current), 4)})
    fold_mean = (sum(f["oos_corr"] for f in fold_rows) / len(fold_rows)) if fold_rows else None
    folds_up = sum(1 for f in fold_rows if f["oos_corr"] > WF_MIN_EDGE)

    holds = oos > WF_MIN_EDGE and (ins - oos) <= WF_MAX_DECAY and oos >= cur_oos - 0.01
    if fold_rows:
        holds = holds and folds_up * 2 >= len(fold_rows)   # at least half the folds positive
    if holds:
        status = "holds"
    elif oos > WF_MIN_EDGE:
        status = "degrades"
    else:
        status = "fails"
    reason = {
        "holds": (f"Tuned on the older {len(train)} calls, the weights still ranked the newer "
                  f"{len(test)} calls correctly (corr {oos:+.2f} vs {ins:+.2f} in-sample)."),
        "degrades": (f"Still positive on unseen data ({oos:+.2f}) but much weaker than in-sample "
                     f"({ins:+.2f}) or no better than the current weights, so it's likely part overfit."),
        "fails": (f"On the newest {len(test)} calls the tuned weights had no predictive power "
                  f"(corr {oos:+.2f}). The in-sample fit ({ins:+.2f}) was mostly noise."),
    }[status]
    return {**base, "status": status, "trusted": status == "holds", "reason": reason,
            "holdout": holdout, "folds": fold_rows,
            "fold_mean_oos": round(fold_mean, 4) if fold_mean is not None else None,
            "folds_positive": folds_up}


def walk_forward_analyse(label_fn: Callable[[str, datetime, float], dict | None],
                         horizon: int = 10, now: datetime | None = None) -> dict[str, Any]:
    """walk_forward() on the live signal history, labelled with fixed-horizon
    returns (``label_fn``, e.g. ``report_card.horizon_labeler``)."""
    out = walk_forward(collect_horizon_observations(label_fn, now, horizon))
    out["label_horizon_days"] = horizon
    return out
