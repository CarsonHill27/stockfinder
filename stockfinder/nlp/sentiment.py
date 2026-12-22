"""Sentiment scoring tuned for finance / WSB speak.

VADER handles general tone; we extend its lexicon with trading slang so that
"to the moon", "tendies", "diamond hands" read bullish and "bagholder",
"puts", "rugged" read bearish.
"""
from __future__ import annotations

import re
from functools import lru_cache

from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

from .tickers import extract_tickers

# Slang -> VADER-style valence (roughly -4..+4)
FINANCE_LEXICON = {
    # bullish
    "moon": 3.0, "mooning": 3.2, "tendies": 2.5, "rocket": 2.8, "squeeze": 1.8,
    "bullish": 3.0, "breakout": 2.2, "rip": 1.5, "ripping": 2.0, "green": 1.2,
    "calls": 1.5, "long": 1.2, "buy": 1.5, "undervalued": 2.0, "gem": 2.2,
    "diamond": 1.5, "hodl": 1.2, "hold": 0.6, "gains": 2.0, "printing": 2.2,
    "beat": 1.8, "beats": 1.8, "upgrade": 2.2, "upgraded": 2.2, "rally": 2.0,
    "pump": 1.0, "loaded": 1.4, "accumulate": 1.5, "oversold": 1.2, "runner": 1.8,
    "catalyst": 1.2, "float": 0.3, "tendie": 2.5, "yolo": 0.5,
    # bearish
    "bagholder": -2.5, "bagholding": -2.5, "puts": -1.5, "short": -1.2,
    "bearish": -3.0, "dump": -2.0, "dumping": -2.2, "crash": -3.0, "tank": -2.5,
    "tanking": -2.6, "rug": -3.0, "rugged": -3.2, "rugpull": -3.2, "scam": -3.2,
    "bankrupt": -3.5, "bankruptcy": -3.5, "dilution": -2.2, "diluted": -2.0,
    "downgrade": -2.2, "downgraded": -2.2, "miss": -1.8, "missed": -1.8,
    "sell": -1.2, "selloff": -2.2, "overvalued": -2.0, "red": -1.2, "drilling": -2.0,
    "bleeding": -2.2, "dead": -2.0, "worthless": -3.0, "halted": -1.5,
    "delisted": -3.0, "fraud": -3.5, "loss": -1.5, "losses": -1.6, "guh": -2.0,
}


@lru_cache(maxsize=1)
def _analyzer() -> SentimentIntensityAnalyzer:
    sia = SentimentIntensityAnalyzer()
    sia.lexicon.update(FINANCE_LEXICON)
    return sia


def score_text(text: str) -> float:
    """Return VADER compound score in [-1, 1]."""
    if not text:
        return 0.0
    return _analyzer().polarity_scores(text)["compound"]


_CLAUSE = re.compile(r"[;\n]|[.!?,]\s+|\b(?:but|while|whereas|and|versus|vs)\b", re.I)


def ticker_tones(text: str, symbols: set[str]) -> dict[str, float]:
    """Score only clauses naming the symbol in multi-company messages."""
    if len(symbols) == 1:
        return {next(iter(symbols)): score_text(text)}
    grouped = {symbol: [] for symbol in symbols}
    for part in _CLAUSE.split(text):
        for symbol in symbols.intersection(extract_tickers(part)):
            grouped[symbol].append(part)
    return {symbol: score_text(" ".join(parts)) for symbol, parts in grouped.items() if parts}


def aggregate(scores: list[float]) -> float:
    """Weighted-ish mean of a set of sentiment scores, dampened for tiny samples."""
    if not scores:
        return 0.0
    mean = sum(scores) / len(scores)
    # Shrink toward 0 when we have very few data points (low confidence).
    confidence = min(1.0, len(scores) / 8.0)
    return mean * confidence
