"""Degen / high-risk play detection with guardrails.

Flags the lottery-ticket setups WSB loves — cheap price, low float, unusual
volume, mention-velocity spikes, short-squeeze chatter — and attaches an
honest RISK score plus a hard position-size warning. This is NOT a buy list;
it's a 'here's what the casino is betting on, size accordingly' list.
"""
from __future__ import annotations

from typing import Any

from ..config import CONFIG


# Conservative symbol lists. Keep leveraged products eligible for risk flags.
_BROAD = set("SPY IVV VOO QQQ QQQM IWM DIA VTI VT ITOT SCHB SPLG SPYM RSP".split())
_LEVERAGED = set(("TQQQ SQQQ SOXL SOXS UVXY SPXL SPXU UPRO LABU LABD YINN FNGU "
                  "BOIL KOLD JNUG NUGT DUST DPST TZA TNA FAS FAZ ERX ERY QLD QID SDS").split())
_FUNDS = set(("ARKK ARKG XLF XLE XLK XLV XLU XLI XLP XLY XLB XLC XLRE GLD SLV USO UNG "
              "TLT HYG GDX GDXJ SMH VGT VUG SCHD VYM IEF BND AGG VEA VWO EEM").split())


def instrument_type(ticker: str) -> str:
    if ticker in _BROAD:
        return "broad_etf"
    if ticker in _LEVERAGED:
        return "leveraged_etp"
    return "etf" if ticker in _FUNDS else "equity"


def is_degen_candidate(*, price: float | None, mentions: int, degen_mentions: int,
                       rel_volume: float | None, velocity_spike: bool,
                       squeeze_chatter: bool, short_pct_float: float | None = None,
                       unusual_calls: bool = False, instrument: str = "equity") -> bool:
    if instrument == "broad_etf":
        return False
    cfg = CONFIG["degen"]
    if mentions < cfg["min_mentions"]:
        return False
    signals = 0
    if price is not None and price <= cfg["max_price"]:
        signals += 1
    if degen_mentions >= max(3, mentions * 0.5):   # mostly discussed in degen subs
        signals += 1
    if rel_volume is not None and rel_volume >= 2.0:
        signals += 1
    if velocity_spike:
        signals += 1
    if squeeze_chatter:
        signals += 1
    if short_pct_float is not None and short_pct_float >= 20:
        signals += 1      # real squeeze fuel, not just squeeze *talk*
    if unusual_calls:
        signals += 1
    return signals >= 2


def risk_score(*, price: float | None, market_cap: float | None,
               shares_float: float | None, rel_volume: float | None,
               chg_1mo: float | None, social_sentiment: float,
               short_pct_float: float | None = None,
               dilution_risk: bool = False) -> dict[str, Any]:
    """Return a 0-100 risk score (higher = more dangerous) with reasons."""
    score = 30.0
    reasons: list[str] = []

    if price is not None:
        if price < 1.0:
            score += 25; reasons.append("Sub-$1 (delisting / reverse-split risk)")
        elif price < 5.0:
            score += 15; reasons.append("Penny-stock price band")
    if market_cap is not None:
        if market_cap < 5e7:
            score += 20; reasons.append("Nano-cap (<$50M), easy to manipulate")
        elif market_cap < 3e8:
            score += 12; reasons.append("Micro-cap (<$300M)")
    if shares_float is not None and shares_float < 5e7:
        score += 10; reasons.append("Very low float, so it swings hard both ways")
    if rel_volume is not None and rel_volume >= 4.0:
        score += 8; reasons.append(f"Volume {rel_volume:.1f}x normal; momentum may be exhausted")
    if chg_1mo is not None and chg_1mo > 50:
        score += 10; reasons.append(f"Already up {chg_1mo:.0f}% in a month (chasing risk)")
    if chg_1mo is not None and chg_1mo < -40:
        score += 8; reasons.append(f"Down {chg_1mo:.0f}% in a month (falling knife)")
    if social_sentiment < -0.2:
        score += 6; reasons.append("Crowd turning bearish / bagholder talk")
    if short_pct_float is not None and short_pct_float >= 30:
        score += 8; reasons.append(f"{short_pct_float:.0f}% of float sold short: squeeze or collapse")
    elif short_pct_float is not None and short_pct_float >= 15:
        score += 4; reasons.append(f"{short_pct_float:.0f}% short interest")
    if dilution_risk:
        score += 12; reasons.append("Recent S-1/S-3/424B filing (share dilution risk)")

    score = max(0.0, min(100.0, score))
    tier = ("EXTREME" if score >= 75 else "HIGH" if score >= 55
            else "ELEVATED" if score >= 40 else "MODERATE")
    return {"risk_score": round(score, 0), "risk_tier": tier, "risk_reasons": reasons}


def position_warning(risk: dict) -> str:
    cap = CONFIG["degen"]["max_suggested_pct_of_portfolio"]
    tier = risk.get("risk_tier", "HIGH")
    ceilings = {"EXTREME": min(cap, 0.5), "HIGH": min(cap, 1.0),
                "ELEVATED": min(cap, 1.5), "MODERATE": cap}
    pct = ceilings.get(tier, cap)
    return (f"⚠ {tier} RISK. Treat it as a lottery ticket. Never size above "
            f"~{pct:.1f}% of your portfolio, and only risk money you can fully "
            f"lose. This can and does go to zero.")
