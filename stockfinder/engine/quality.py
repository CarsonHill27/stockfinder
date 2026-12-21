"""Quality layer: a 0–100 **Investor score** from company fundamentals, plus a
gate so social buzz alone can't produce a "Buy".

Why this exists
---------------
The signal score measures *attention* (mentions, sentiment, momentum). Attention
is exactly what a pump-and-dump manufactures. The Investor score measures the
*business* instead — is it profitable, growing, solvent, sanely priced and
producing cash — plus whether it is big and liquid enough to be hard to
manipulate. A hyped name with a weak business gets its rating capped at Watch.

How the score is built
----------------------
Five pillars, each 0–100 (None when none of its inputs are known). Each input
maps linearly between a "bad" and a "good" anchor and is clamped:

=============  =========================================  ===============
pillar         inputs (bad → good anchor)                 weight in score
=============  =========================================  ===============
profitability  net margin  −10% → 20%                     25%
               operating margin −10% → 25%
               return on equity −5% → 25%
growth         revenue growth −10% → 25% (×2)             15%
               earnings growth −25% → 30%
balance_sheet  debt/equity 2.5× → 0.3× (×2; negative       20%
               equity = 0), current ratio 0.6 → 2.0,
               cash ÷ debt 0 → 1
valuation      P/E 60 → 15 (skipped when unprofitable —    15%
               the profitability pillar already counts
               that), forward P/E 50 → 12 (≤0 = 0),
               price/sales 20 → 2, PEG 3 → 1 (×0.5)
cash_flow      FCF margin −20% → 20% (×2),                 25%
               FCF yield −5% → 5%
=============  =========================================  ===============

The overall score is the weighted mean of the pillars that are *available*
(missing data is never scored as "bad"), minus size/liquidity penalties:
micro-cap −10 (nano-cap < $50M: −20) and illiquid −10. Two ceilings: an
unprofitable company tops out at 49 (D) and an extreme valuation at 70 (B).
`coverage` reports how
many of the 13 core inputs were known; below 30% (or fewer than two pillars)
the score is None — "not enough data" — rather than a guess.

Grades: A ≥ 80 · B ≥ 65 · C ≥ 50 · D ≥ 35 · F below.

Flags (independent of the score): micro_cap / nano_cap, illiquid,
unprofitable, cash_burn, high_debt (D/E > 2 or negative equity),
extreme_valuation (P/E > 100, forward P/E > 80 or P/S > 30), shrinking
(revenue −10% or worse), low_coverage, no_data.

The gate (enrich_rows)
----------------------
When `CONFIG["quality"]` has `enabled` and `gate_buzz`, a non-degen row rated
Strong Buy/Buy is capped to Watch if its Investor score is below
`min_quality_for_buy`, or if it is flagged both micro_cap and illiquid.
`row["score"]` is never changed; `row["rating_capped"]` records from/why.
Degen rows are annotated but never re-classified. Unknown quality (score None)
does not cap on its own.
"""
from __future__ import annotations

from typing import Any

PILLARS = ("profitability", "growth", "balance_sheet", "valuation", "cash_flow")
WEIGHTS = {"profitability": .25, "growth": .15, "balance_sheet": .20, "valuation": .15, "cash_flow": .25}
GRADES = ((80, "A"), (65, "B"), (50, "C"), (35, "D"), (-1, "F"))
NANO_CAP = 50e6
MIN_COVERAGE = 0.30
# severity order — the first flag present is the "top flag" shown in tooltips
FLAG_ORDER = ("nano_cap", "micro_cap", "illiquid", "unprofitable", "cash_burn", "high_debt",
              "extreme_valuation", "shrinking", "low_coverage", "no_data")
FLAG_LABEL = {
    "nano_cap": "Nano-cap", "micro_cap": "Micro-cap", "illiquid": "Illiquid",
    "unprofitable": "Unprofitable", "cash_burn": "Burning cash", "high_debt": "High debt",
    "extreme_valuation": "Extreme valuation", "shrinking": "Shrinking sales",
    "low_coverage": "Patchy data", "no_data": "No fundamentals",
}
BUY_RATINGS = ("Strong Buy", "Buy")
CORE_FIELDS = 13


# ------------------------------------------------------------------ helpers ---
def _num(v) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f


def _lin(x: float, bad: float, good: float) -> float:
    """0 at `bad`, 100 at `good`, linear and clamped (works either direction)."""
    t = (x - bad) / (good - bad)
    return max(0.0, min(100.0, t * 100.0))


def _wmean(parts: list[tuple[float, float]]) -> float | None:
    tot = sum(w for _, w in parts)
    if not parts or not tot:
        return None
    return sum(v * w for v, w in parts) / tot


def _pct(x: float) -> str:
    return f"{x * 100:+.0f}%" if abs(x) < 10 else f"{x * 100:+,.0f}%"


def _money(x: float) -> str:
    a = abs(x)
    s = "-" if x < 0 else ""
    if a >= 1e12:
        return f"{s}${a / 1e12:.1f}T"
    if a >= 1e9:
        return f"{s}${a / 1e9:.1f}B"
    if a >= 1e6:
        return f"{s}${a / 1e6:.0f}M"
    return f"{s}${a:,.0f}"


def grade(score: float | None) -> str | None:
    if score is None:
        return None
    for cut, g in GRADES:
        if score >= cut:
            return g
    return "F"


def _cfg() -> dict:
    try:
        from ..config import CONFIG
        return dict(CONFIG.get("quality") or {})
    except Exception:
        return {}


# -------------------------------------------------------------------- score ---
def score(fund: dict | None, cfg: dict | None = None) -> dict[str, Any]:
    """Fundamentals dict → Investor score dict. Pure; never raises.

    Returns {score, grade, summary, pillars{…}, flags[…], reasons[…], coverage}.
    """
    try:
        return _score(fund or {}, cfg if cfg is not None else _cfg())
    except Exception:
        return {"score": None, "grade": None, "summary": "Not enough data",
                "pillars": {p: None for p in PILLARS}, "flags": ["no_data"],
                "reasons": ["Couldn't read this company's fundamentals."], "coverage": 0.0}


def _score(f: dict, cfg: dict) -> dict[str, Any]:
    g = {k: _num(f.get(k)) for k in (
        "profit_margin", "operating_margin", "roe", "revenue_growth", "earnings_growth",
        "debt_to_equity", "current_ratio", "total_cash", "total_debt", "free_cash_flow",
        "fcf_margin", "fcf_yield", "pe", "forward_pe", "price_to_sales", "peg",
        "market_cap", "avg_dollar_volume", "avg_volume", "price", "revenue")}
    if g["avg_dollar_volume"] is None and g["avg_volume"] and g["price"]:
        g["avg_dollar_volume"] = g["avg_volume"] * g["price"]
    if g["fcf_margin"] is None and g["free_cash_flow"] is not None and g["revenue"]:
        g["fcf_margin"] = g["free_cash_flow"] / g["revenue"]
    if g["fcf_yield"] is None and g["free_cash_flow"] is not None and g["market_cap"]:
        g["fcf_yield"] = g["free_cash_flow"] / g["market_cap"]
    pm, om, roe = g["profit_margin"], g["operating_margin"], g["roe"]
    rg, eg = g["revenue_growth"], g["earnings_growth"]
    de, cr = g["debt_to_equity"], g["current_ratio"]
    fcf, fcfm, fcfy = g["free_cash_flow"], g["fcf_margin"], g["fcf_yield"]
    pe, fpe, ps, peg = g["pe"], g["forward_pe"], g["price_to_sales"], g["peg"]
    mcap, dvol = g["market_cap"], g["avg_dollar_volume"]
    unprofitable = (pm is not None and pm < 0) or (pm is None and pe is None and fpe is not None and fpe < 0)

    # ---- pillars
    prof = [(_lin(pm, -.10, .20), 1)] if pm is not None else []
    if om is not None:
        prof.append((_lin(om, -.10, .25), 1))
    if roe is not None:
        prof.append((_lin(roe, -.05, .25), 1))
    grow = [(_lin(rg, -.10, .25), 2)] if rg is not None else []
    if eg is not None:
        grow.append((_lin(eg, -.25, .30), 1))
    bal = []
    if de is not None:
        bal.append((0.0 if de < 0 else _lin(de, 2.5, .3), 2))
    if cr is not None:
        bal.append((_lin(cr, .6, 2.0), 1))
    if g["total_cash"] is not None and g["total_debt"] is not None:
        bal.append((100.0 if g["total_debt"] <= 0 else _lin(g["total_cash"] / g["total_debt"], 0, 1.0), 1))
    val = []
    if pe is not None and pe > 0:
        val.append((_lin(pe, 60, 15), 1))
    if fpe is not None:
        val.append((0.0 if fpe <= 0 else _lin(fpe, 50, 12), 1))
    if ps is not None and ps >= 0:
        val.append((_lin(ps, 20, 2), 1))
    if peg is not None and peg > 0:
        val.append((_lin(peg, 3.0, 1.0), .5))
    cash = []
    if fcfm is not None:
        cash.append((_lin(fcfm, -.20, .20), 2))
    if fcfy is not None:
        cash.append((_lin(fcfy, -.05, .05), 1))
    if not cash and fcf is not None:
        cash.append((70.0 if fcf > 0 else 15.0, 1))
    pillars = {"profitability": _wmean(prof), "growth": _wmean(grow), "balance_sheet": _wmean(bal),
               "valuation": _wmean(val), "cash_flow": _wmean(cash)}
    pillars = {k: (round(v) if v is not None else None) for k, v in pillars.items()}

    # ---- coverage (13 core inputs). "No P/E because it loses money" counts as known.
    known = [pm, om, roe, rg, eg, de, cr, fcf, fcfm,
             pe if pe is not None else (fpe if fpe is not None else (-1 if unprofitable else None)),
             ps, mcap, dvol]
    coverage = round(sum(v is not None for v in known) / CORE_FIELDS, 2)

    # ---- flags
    min_cap = _num(cfg.get("min_market_cap")) or 300e6
    min_dv = _num(cfg.get("min_dollar_volume")) or 5e6
    flags: list[str] = []
    if mcap is not None and mcap < NANO_CAP:
        flags.append("nano_cap")
    if mcap is not None and mcap < min_cap:
        flags.append("micro_cap")
    if dvol is not None and dvol < min_dv:
        flags.append("illiquid")
    if unprofitable:
        flags.append("unprofitable")
    if fcf is not None and fcf < 0:
        flags.append("cash_burn")
    if de is not None and (de < 0 or de > 2.0):
        flags.append("high_debt")
    if (pe is not None and pe > 100) or (fpe is not None and fpe > 80) or (ps is not None and ps > 30):
        flags.append("extreme_valuation")
    if rg is not None and rg <= -.10:
        flags.append("shrinking")

    avail = {k: v for k, v in pillars.items() if v is not None}
    total = None
    if coverage == 0:
        flags.append("no_data")
    elif len(avail) >= 2 and coverage >= MIN_COVERAGE:
        w = sum(WEIGHTS[k] for k in avail)
        total = sum(v * WEIGHTS[k] for k, v in avail.items()) / w
        if "nano_cap" in flags:
            total -= 20
        elif "micro_cap" in flags:
            total -= 10
        if "illiquid" in flags:
            total -= 10
        # ceilings: a money-losing business can't grade above D, and one priced
        # for perfection can't grade above B, however good the rest looks
        if "unprofitable" in flags:
            total = min(total, 49)
        if "extreme_valuation" in flags:
            total = min(total, 70)
        total = int(round(max(0.0, min(100.0, total))))
    if coverage and coverage < .6:
        flags.append("low_coverage")
    flags.sort(key=FLAG_ORDER.index)

    # ---- reasons: warnings first, then strengths (plain language)
    bad: list[str] = []
    good: list[str] = []
    if "nano_cap" in flags or "micro_cap" in flags:
        bad.append(f"Tiny company ({_money(mcap)} market value). Small floats are the easiest to pump")
    if "illiquid" in flags:
        bad.append(f"Only ~{_money(dvol)} trades per day, so it's hard to sell without moving the price")
    if pm is not None and pm < 0:
        bad.append(f"Loses money: {_pct(pm)} net margin")
    elif unprofitable:
        bad.append("Analysts expect losses (negative forward P/E)")
    if fcf is not None and fcf < 0:
        bad.append(f"Burning cash: {_money(fcf)} free cash flow over the last year")
    if de is not None and de < 0:
        bad.append("Negative shareholder equity (liabilities exceed assets)")
    elif de is not None and de > 2.0:
        bad.append(f"Debt is {de:.1f}× shareholder equity")
    if rg is not None and rg <= -.10:
        bad.append(f"Sales shrinking {_pct(rg)} year over year")
    if "extreme_valuation" in flags:
        bits = []
        if pe is not None and pe > 100:
            bits.append(f"{pe:.0f}× earnings")
        if ps is not None and ps > 30:
            bits.append(f"{ps:.0f}× sales")
        if fpe is not None and fpe > 80 and not bits:
            bits.append(f"{fpe:.0f}× next year's earnings")
        bad.append("Priced for perfection: " + " and ".join(bits))
    if cr is not None and cr < 1.0 and (pm is None or pm < .05):
        bad.append(f"Current ratio {cr:.2f}: short-term bills exceed short-term assets")
    if pm is not None and pm >= .15:
        good.append(f"Highly profitable: {_pct(pm)} net margin")
    elif pm is not None and pm > 0:
        good.append(f"Profitable: {_pct(pm)} net margin")
    if rg is not None and rg >= .15:
        good.append(f"Revenue growing {_pct(rg)} a year")
    if fcfm is not None and fcfm >= .10:
        good.append(f"Strong cash generation: {_pct(fcfm)} of sales becomes free cash")
    elif fcf is not None and fcf > 0:
        good.append(f"Generates cash: {_money(fcf)} free cash flow")
    if de is not None and 0 <= de <= .5:
        good.append(f"Light debt ({de:.2f}× equity)")
    if mcap is not None and mcap >= 200e9:
        good.append(f"Mega-cap ({_money(mcap)}), very hard to manipulate")
    if coverage < .6 and coverage > 0:
        bad.append(f"Only {coverage * 100:.0f}% of the usual fundamentals were available, so treat the grade as rough")
    if coverage == 0:
        bad.append("No fundamentals available (ETF, fund, OTC or a data gap), so quality is unknown")

    summary = ("Not enough data" if total is None else
               "High quality" if total >= 80 else "Solid" if total >= 65 else
               "Mixed" if total >= 50 else "Weak" if total >= 35 else "Poor")
    return {"score": total, "grade": grade(total), "summary": summary, "pillars": pillars,
            "flags": flags, "reasons": bad + good, "coverage": coverage}


def compact(q: dict) -> dict:
    """The slice of a score dict stored on every signal row."""
    return {"score": q.get("score"), "grade": q.get("grade"), "summary": q.get("summary"),
            "pillars": q.get("pillars"), "flags": list(q.get("flags") or [])[:6],
            "reasons": list(q.get("reasons") or [])[:3], "coverage": q.get("coverage")}


# --------------------------------------------------------------------- gate ---
def gate_reason(row: dict, q: dict, cfg: dict | None = None) -> str | None:
    """Why this row's Buy rating should be capped, or None to leave it."""
    cfg = _cfg() if cfg is None else cfg
    if not (cfg.get("enabled", True) and cfg.get("gate_buzz", True)):
        return None
    if row.get("is_degen") or row.get("rating") not in BUY_RATINGS:
        return None
    flags = q.get("flags") or []
    s = q.get("score")
    if "micro_cap" in flags and "illiquid" in flags:
        return ("Tiny and thinly traded. That's the classic pump-and-dump profile, so the buzz "
                "can't earn a Buy on its own")
    try:
        min_q = float(cfg.get("min_quality_for_buy", 40))
    except (TypeError, ValueError):
        min_q = 40.0
    if s is not None and s < min_q:
        why = ", ".join(FLAG_LABEL[f].lower() for f in flags if f in FLAG_LABEL)[:90]
        return (f"Investor score {s}/100 is below the {min_q:.0f} needed for a Buy"
                + (f" ({why})" if why else "") + ". The buzz isn't backed by the business")
    return None


# ---------------------------------------------------------- fundamentals IO ---
def _fallback(row: dict) -> dict:
    """Row-level numbers the scan already has, used when Yahoo has nothing."""
    out = {}
    for k in ("market_cap", "price", "name", "sector"):
        if row.get(k) is not None:
            out[k] = row[k]
    return out


def _fetch_many(tickers: list[str], demo: bool, budget_s: float = 25.0) -> dict[str, dict]:
    if demo:
        from ..seed import demo_quality
        return demo_quality.get_bulk(tickers)
    from ..sources import quality_data
    return quality_data.fetch_bulk(tickers, budget_s=budget_s)


def _pick_live(rows: list[dict], cap: int) -> list[str]:
    """Live mode: every Buy-rated row (the gate needs them) + the top `cap` by score."""
    buys = [r["ticker"] for r in rows if r.get("rating") in BUY_RATINGS]
    ranked = [r["ticker"] for r in sorted(rows, key=lambda r: r.get("score") or 0, reverse=True)]
    return list(dict.fromkeys(buys + ranked[:cap]))


def enrich_rows(rows: list[dict], demo: bool = False) -> list[dict]:
    """Annotate scan rows in place with `quality` + `quality_score`, and cap
    buzz-only Buy ratings on low-quality names. Never raises."""
    try:
        cfg = _cfg()
        if not cfg.get("enabled", True) or not rows:
            return rows
        rows_ok = [r for r in rows if isinstance(r, dict) and isinstance(r.get("ticker"), str)]
        if demo:
            tks = [r["ticker"] for r in rows_ok]
        else:
            tks = _pick_live(rows_ok, int(cfg.get("max_fetch", 60) or 60))
        try:
            funds = _fetch_many(tks, demo)
        except Exception:
            funds = {}
        if not demo:   # anything already cached from an earlier scan is free
            try:
                from ..sources import quality_data
                for r in rows_ok:
                    t = r["ticker"].upper()
                    if t not in funds:
                        hit = quality_data.cached(t)
                        if hit:
                            funds[t] = hit
            except Exception:
                pass
        for r in rows_ok:
            try:
                f = {**_fallback(r), **(funds.get(r["ticker"].upper()) or {})}
                q = score(f, cfg)
                r["quality"] = compact(q)
                r["quality_score"] = q["score"]
                r.pop("rating_capped", None)
                why = gate_reason(r, q, cfg)
                if why:
                    r["rating_capped"] = {"from": r["rating"], "to": "Watch", "reason": why}
                    r["rating"] = "Watch"
            except Exception:
                continue
    except Exception:
        pass
    return rows


def get(ticker: str, demo: bool = False, row: dict | None = None) -> dict[str, Any]:
    """Single ticker: {ticker, quality (full score dict), fundamentals}. Never raises."""
    tk = (ticker or "").upper().strip()
    fund: dict = {}
    try:
        if demo:
            from ..seed import demo_quality
            fund = demo_quality.get(tk)
        else:
            from ..sources import quality_data
            fund = quality_data.fetch(tk)
    except Exception:
        fund = {}
    merged = {**_fallback(row or {}), **fund}
    return {"ticker": tk, "quality": score(merged), "fundamentals": merged}
