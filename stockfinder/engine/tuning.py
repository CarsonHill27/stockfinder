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
  * Every label is the return over the same fixed holding window (the report
    card's), so older calls don't get longer to move than newer ones.
  * The suggestion *is* the set of weights ``walk_forward`` fitted on older calls
    and scored on newer ones, with overlapping training labels embargoed. It is
    only offered for applying when it held up there and beat the current weights.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Callable

from .. import db
from .report_card import real_only
from ..config import APP_DIR, CONFIG, ROOT

COMPONENTS = ["mention_volume", "mention_velocity", "social_sentiment",
              "news_sentiment", "price_momentum", "smart_money"]
# Components added after launch: older stored signals lack them, so they are
# back-filled with the neutral value instead of throwing that history away.
NEUTRAL_BACKFILL = {"smart_money": 0.5}

MIN_OBSERVATIONS = 30      # below this we refuse to suggest weights at all
CONFIDENT_AT = 200         # sample size where we allow the largest step
MAX_STEP = 0.50            # never move more than halfway to the raw suggestion
WEIGHT_FLOOR = 0.05        # every component keeps at least this much influence
MIN_APPLY_GAIN = 0.02      # out-of-sample correlation gain below this is probably noise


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


def collect_horizon_observations(label_fn: Callable[[str, datetime, float], dict | None],
                                 now: datetime | None = None, horizon: int = 10,
                                 min_spacing_days: float = 5.0) -> list[dict[str, Any]]:
    """Past signals that carry components, each labelled with its return over a
    *fixed* holding window (``label_fn`` → ``{"return_pct", "label_end"}``, or
    None while the window is still open / can't be priced). At most one row per
    ticker per ``min_spacing_days``, so a name that trends for a week doesn't
    dominate the fit with near-duplicates.

    Labels that run to today's quote overlap each other and any later test
    period, which leaks the future into a walk-forward fit. Fixed-horizon labels
    carry ``label_end`` so ``walk_forward`` can embargo training rows whose
    window reaches into the test period."""
    now = now or datetime.now(timezone.utc)
    obs: list[dict[str, Any]] = []
    rows = _component_rows(now, min_spacing_days)
    if prefetch := getattr(label_fn, "prefetch", None):
        prefetch((o["ticker"], o["called_dt"]) for o in rows)
    for o in rows:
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


def _rounded(w: dict[str, float]) -> dict[str, float]:
    """Weights to 4 decimals that still sum to 1 (the largest takes the remainder)."""
    out = {c: round(w[c], 4) for c in COMPONENTS}
    top = max(out, key=out.get)
    out[top] = round(out[top] + 1.0 - sum(out.values()), 4)
    return out


def suggest(obs: list[dict], current: dict[str, float] | None = None) -> dict[str, Any]:
    """Weights fitted on the older calls, with how they did on the newer ones.

    ``suggested`` is exactly the set ``walk_forward`` tested (not a refit on all
    the data, which nothing would have checked). ``ok`` means there is a tested
    set to show; ``validated`` means it is good enough to apply."""
    current = dict(current or CONFIG["weights"])
    current = _normalise({c: float(current.get(c, 0.0)) for c in COMPONENTS})
    wf = walk_forward(obs, current)
    train, _, _ = _holdout_split(obs, WF_TEST_FRAC)
    out: dict[str, Any] = {
        "ok": False, "validated": False, "status": wf["status"], "reason": wf["reason"],
        "observations": len(obs), "current": _rounded(current), "suggested": _rounded(current),
        "correlations": [], "improvement": None, "walk_forward": wf,
    }
    if wf["status"] == "insufficient":
        return out

    # Same rows the weights were fitted on, so the table explains the suggestion.
    rets = [o["daily_return_pct"] for o in train]
    for c in COMPONENTS:
        vals = [o["components"][c] for o in train]
        out["correlations"].append({"component": c, "spearman": round(spearman(vals, rets), 4),
                                    "pearson": round(pearson(vals, rets), 4)})
    if wf["status"] == "no_signal":
        out["reason"] = ("No component showed a positive relationship with forward returns in the "
                         "older calls, so the weights stay as they are. That points to a strategy "
                         "that isn't working, not a tuning problem.")
        return out

    ho = wf["holdout"]
    gain = ho["delta_vs_current"]
    validated = bool(wf["trusted"]) and gain > MIN_APPLY_GAIN
    if wf["trusted"] and not validated:
        out["reason"] = (f"The tested weights ranked the newest {ho['test_n']} calls about as well as the "
                         f"current ones (correlation {ho['out_of_sample_corr']:+.2f} vs "
                         f"{ho['current_oos_corr']:+.2f}), so there is no clear reason to switch.")
    out.update({
        "ok": True, "validated": validated, "suggested": dict(ho["weights"]),
        "step": round(MAX_STEP * min(1.0, ho["train_n"] / CONFIDENT_AT), 3),
        "in_sample": {"corr_current": round(score_correlation(train, current), 4),
                      "corr_suggested": ho["in_sample_corr"]},
        "improvement": {"train_n": ho["train_n"], "test_n": ho["test_n"], "embargoed": ho["embargoed"],
                        "corr_before": ho["current_oos_corr"], "corr_after": ho["out_of_sample_corr"],
                        "delta": gain},
    })
    return out


def analyse(label_fn: Callable[[str, datetime, float], dict | None], horizon: int = 10,
            now: datetime | None = None, demo: bool = False,
            max_unpriced_pct: float | None = None) -> dict[str, Any]:
    """``suggest()`` on the stored signal history. ``label_fn`` is normally
    ``report_card.horizon_labeler``; see ``report_card.tuning_analysis``."""
    obs = collect_horizon_observations(label_fn, now, horizon)
    out = suggest(obs)
    out["label_horizon_days"] = horizon
    out["demo"] = demo
    stats = getattr(label_fn, "stats", None) or {}
    unpriced = int(stats.get("unpriced", 0))
    due = unpriced + int(stats.get("priced", 0))
    out["unpriced"] = unpriced
    if out["validated"] and max_unpriced_pct is not None and due and unpriced / due * 100 > max_unpriced_pct:
        out["validated"] = False
        out["reason"] = (f"{unpriced} of {due} finished calls couldn't be priced. The missing ones may be the "
                         "names that did worst, so this test can't be relied on.")
    if demo and out["ok"]:
        out["validated"] = False
        out["reason"] = "This is demo data, so the weights are only an example and can't be applied."
    out["sample"] = [
        {"ticker": o["ticker"], "return_pct": round(o["return_pct"], 2),
         "daily_return_pct": round(o["daily_return_pct"], 3),
         "age_days": o["age_days"], "called_at": o["called_at"], "label_end": o["label_end"]}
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
    elif (APP_DIR / "config.example.yaml").exists():
        with open(APP_DIR / "config.example.yaml", "r", encoding="utf-8") as fh:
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
# Used by both the weight suggester and the report card's readiness gate:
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
WF_MIN_TRAIN = 20          # training calls that have to survive the embargo
WF_MIN_FOLD_TRAIN = 10     # same, for a single walk-forward fold
WF_MAX_DECAY = 0.10        # in-sample − out-of-sample correlation we tolerate
WF_MIN_EDGE = 0.0          # out-of-sample correlation to beat (tweak freely)


def fit_weights(train: list[dict], current: dict[str, float] | None = None) -> dict[str, float] | None:
    """Weights fitted on `train` alone (positive Spearman only, floor,
    shrinkage toward `current` that eases as the sample grows). None when no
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


def _holdout_split(obs: list[dict], test_frac: float) -> tuple[list[dict], list[dict], int]:
    """(embargoed training rows, newest ``test_frac`` as the test set, rows embargoed)."""
    data = sorted(obs, key=lambda o: str(o.get("called_at") or ""))
    n_test = int(round(len(data) * test_frac))
    test = data[len(data) - n_test:]
    train, dropped = embargo(data[:len(data) - n_test], test)
    return train, test, dropped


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

    train, test, embargoed = _holdout_split(data, test_frac)
    if len(train) < WF_MIN_TRAIN:
        return {**base, "status": "insufficient",
                "reason": (f"Only {len(train)} older calls finished before the test period began "
                           f"({embargoed} overlapped it and were left out). Needs at least {WF_MIN_TRAIN}. "
                           "Keep scanning.")}
    w = fit_weights(train, current)
    if w is None:
        return {**base, "status": "no_signal",
                "reason": "On the older data no component predicted returns, so there is nothing to tune."}
    w = _rounded(w)          # score the exact numbers that would be applied

    ins = score_correlation(train, w)
    oos = score_correlation(test, w)
    cur_oos = score_correlation(test, current)
    holdout = {"train_n": len(train), "test_n": len(test),
               "train_from": train[0].get("called_at"), "test_from": test[0].get("called_at"),
               "in_sample_corr": round(ins, 4), "out_of_sample_corr": round(oos, 4),
               "current_oos_corr": round(cur_oos, 4), "decay": round(ins - oos, 4),
               "delta_vs_current": round(oos - cur_oos, 4), "embargoed": embargoed,
               "weights": w}

    # anchored walk-forward folds over the whole history
    fold_rows = []
    usable = 0
    k = max(1, int(folds))
    chunk = n // (k + 1)
    if chunk >= WF_MIN_TEST // 2:
        for i in range(1, k + 1):
            tr = data[:chunk * i]
            te = data[chunk * i: chunk * (i + 1) if i < k else n]
            tr, emb = embargo(tr, te)
            if len(tr) < WF_MIN_FOLD_TRAIN or len(te) < 3:
                continue
            usable += 1
            fw = fit_weights(tr, current)
            if fw is None:
                continue
            fold_rows.append({"fold": i, "train_n": len(tr), "test_n": len(te), "embargoed": emb,
                              "oos_corr": round(score_correlation(te, fw), 4),
                              "current_corr": round(score_correlation(te, current), 4)})
    # The last fold tests nearly the same calls as the holdout, so on its own it
    # adds no second opinion.
    if usable < min(2, k):
        return {**base, "status": "insufficient",
                "reason": ("The history is too short to repeat the test at an earlier date, and one split "
                           "could pass by luck. Keep scanning.")}
    fold_mean = (sum(f["oos_corr"] for f in fold_rows) / len(fold_rows)) if fold_rows else None
    folds_up = sum(1 for f in fold_rows if f["oos_corr"] > WF_MIN_EDGE)

    holds = oos > WF_MIN_EDGE and (ins - oos) <= WF_MAX_DECAY and oos >= cur_oos - 0.01
    holds = holds and bool(fold_rows) and folds_up * 2 >= len(fold_rows)   # at least half the folds positive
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
