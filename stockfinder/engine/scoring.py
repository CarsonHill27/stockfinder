"""Composite signal scoring.

Each ticker gets a 0-100 Signal Score blended from six normalised components:
  mention_volume, mention_velocity, social_sentiment, news_sentiment,
  price_momentum, smart_money (v2: insiders + congress + options flow + analysts)
Weights come from config so you can tune the personality of the recommender.
"""
from __future__ import annotations

import math
from typing import Any

from ..config import CONFIG


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def norm_volume(mentions: int, max_mentions: int) -> float:
    """Log-scaled so a few loud tickers don't crush everything else."""
    if max_mentions <= 0 or mentions <= 0:
        return 0.0
    return _clamp01(math.log1p(mentions) / math.log1p(max_mentions))


def norm_velocity(mentions: int, prior: int) -> float:
    """Change against a comparable sample. Missing history carries no direction."""
    if prior <= 0:
        return 0.5
    if mentions <= 0:
        return 0.0
    ratio = mentions / prior
    # ratio 1 => 0.5 (flat), 2x => 0.75, 4x+ => 1.0, 0.5x => 0.25
    return _clamp01(0.5 + math.log2(ratio) / 4.0)


def norm_sentiment(compound: float) -> float:
    """Map [-1,1] sentiment to [0,1]."""
    return _clamp01((compound + 1.0) / 2.0)


def norm_momentum(mom: float) -> float:
    """Map [-1,1] momentum to [0,1]."""
    return _clamp01((mom + 1.0) / 2.0)


def composite_score(*, mentions: int, max_mentions: int, prior_mentions: int,
                    social_sentiment: float, news_sentiment: float,
                    momentum: float, smart_money: float = 0.0,
                    weights: dict | None = None, velocity_mentions: int | None = None) -> dict[str, Any]:
    w = weights or CONFIG["weights"]
    comp = {
        "mention_volume": norm_volume(mentions, max_mentions),
        "mention_velocity": norm_velocity(mentions if velocity_mentions is None else velocity_mentions,
                                          prior_mentions),
        "social_sentiment": norm_sentiment(social_sentiment),
        "news_sentiment": norm_sentiment(news_sentiment),
        "price_momentum": norm_momentum(momentum),
        "smart_money": norm_sentiment(smart_money),   # -1..1 → 0..1, 0.5 = no data
    }
    total_w = sum(w.get(k, 0) for k in comp) or 1.0
    score = sum(comp[k] * w.get(k, 0) for k in comp) / total_w * 100.0
    return {"score": round(score, 1), "components": {k: round(v, 3) for k, v in comp.items()}}


def rating(score: float, thresholds: dict | None = None) -> str:
    t = thresholds or CONFIG["thresholds"]
    if score >= t["strong_buy"]:
        return "Strong Buy"
    if score >= t["buy"]:
        return "Buy"
    if score >= t["watch"]:
        return "Watch"
    if score >= 30:
        return "Neutral"
    return "Avoid"
