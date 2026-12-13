"""Deterministic demo fundamentals for the quality layer (Investor score).

Numbers are realistic-looking, rounded and *made up* — enough to give the demo
a believable spread: mega-caps with fat margins and cash flow at the top,
profitable-but-pricey growth names in the middle, and meme / speculative names
(cash burn, shrinking sales, dilution, tiny and thinly traded) at the bottom.

Same units as `sources.quality_data.parse_quality`: margins/growth as fractions,
debt_to_equity as a ratio (negative = negative shareholder equity), money in $.
Price, market cap and average volume come from `SAMPLE_QUOTES` so every screen
agrees with the demo quotes.
"""
from __future__ import annotations

from .sample_data import SAMPLE_QUOTES

# fields: pm=profit margin, om=operating margin, roe, rg=revenue growth,
# eg=earnings growth, de=debt/equity, cr=current ratio, rev=revenue,
# fcf=free cash flow, cash/debt=total cash/debt, pe, fpe=forward P/E,
# ps=price/sales, peg, beta
_D: dict[str, dict] = {
    "NVDA": dict(name="NVIDIA", sector="Technology", pm=.55, om=.60, roe=1.05, rg=.62, eg=.65, de=.12,
                 cr=4.2, rev=1.65e11, fcf=7.8e10, cash=5.6e10, debt=1.0e10, pe=48, fpe=30, ps=26, peg=1.1, beta=1.7),
    "AAPL": dict(name="Apple", sector="Technology", pm=.24, om=.31, roe=1.50, rg=.06, eg=.10, de=1.5,
                 cr=.9, rev=4.1e11, fcf=1.0e11, cash=6.5e10, debt=1.0e11, pe=35, fpe=30, ps=8.5, peg=2.5, beta=1.2),
    "MSFT": dict(name="Microsoft", sector="Technology", pm=.36, om=.45, roe=.33, rg=.16, eg=.15, de=.33,
                 cr=1.3, rev=2.9e11, fcf=7.0e10, cash=8.0e10, debt=6.0e10, pe=37, fpe=32, ps=13, peg=2.2, beta=.9),
    "GOOGL": dict(name="Alphabet", sector="Communication Services", pm=.31, om=.32, roe=.33, rg=.14, eg=.25,
                  de=.09, cr=1.9, rev=3.9e11, fcf=7.5e10, cash=9.5e10, debt=2.8e10, pe=24, fpe=21, ps=6.4,
                  peg=1.4, beta=1.0),
    "AMD": dict(name="Advanced Micro Devices", sector="Technology", pm=.10, om=.11, roe=.06, rg=.32, eg=.45,
                de=.06, cr=2.5, rev=3.2e10, fcf=3.5e9, cash=5.9e9, debt=3.2e9, pe=95, fpe=32, ps=8.4, peg=1.0,
                beta=1.9),
    "TSLA": dict(name="Tesla", sector="Consumer Cyclical", pm=.06, om=.05, roe=.08, rg=-.03, eg=-.35, de=.17,
                 cr=2.0, rev=9.6e10, fcf=4.0e9, cash=3.7e10, debt=1.3e10, pe=180, fpe=140, ps=11, beta=2.3),
    "PLTR": dict(name="Palantir", sector="Technology", pm=.28, om=.22, roe=.19, rg=.45, eg=.80, de=.04,
                 cr=6.5, rev=3.9e9, fcf=1.9e9, cash=5.8e9, debt=2.4e8, pe=240, fpe=170, ps=36, peg=4.0, beta=2.6),
    # a lender: current ratio isn't reported, and loan growth makes free cash flow negative
    "SOFI": dict(name="SoFi Technologies", sector="Financial Services", pm=.17, om=.20, roe=.07, rg=.30,
                 eg=1.5, de=.55, rev=3.4e9, fcf=-1.2e9, cash=2.6e9, debt=3.1e9, pe=40, fpe=38, ps=4.7, beta=1.9),
    "KO": dict(name="Coca-Cola", sector="Consumer Defensive", pm=.25, om=.30, roe=.40, rg=.03, eg=.05, de=1.6,
               cr=1.1, rev=4.7e10, fcf=9.5e9, cash=1.3e10, debt=4.5e10, pe=25, fpe=22, ps=6.4, peg=3.2, beta=.45),
    "PEP": dict(name="PepsiCo", sector="Consumer Defensive", pm=.08, om=.13, roe=.45, rg=.01, eg=-.10, de=2.5,
                cr=.85, rev=9.2e10, fcf=6.5e9, cash=8.0e9, debt=4.6e10, pe=26, fpe=17, ps=2.2, peg=2.9, beta=.45),
    # --- meme / speculative ---------------------------------------------------
    "GME": dict(name="GameStop", sector="Consumer Cyclical", pm=.05, om=.01, roe=.04, rg=-.20, eg=2.0, de=.4,
                cr=8.0, rev=3.8e9, fcf=1.2e8, cash=6.4e9, debt=1.6e9, pe=60, fpe=55, ps=2.6, beta=-.2),
    "AMC": dict(name="AMC Entertainment", sector="Communication Services", pm=-.08, om=-.01, de=-4.5,
                cr=.45, rg=.02, rev=4.8e9, fcf=-3.0e8, cash=4.2e8, debt=4.0e9, fpe=-8, ps=.28, beta=1.4),
    "MULN": dict(name="Mullen Automotive", sector="Consumer Cyclical", pm=-40.0, om=-30.0, roe=-2.5, de=.9,
                 cr=.3, rev=1.0e6, fcf=-2.6e8, cash=1.0e7, debt=4.0e7, ps=30, beta=2.8),
    "SNDL": dict(name="SNDL", sector="Healthcare", pm=-.12, om=-.05, roe=-.06, rg=.05, de=.05, cr=6.0,
                 rev=9.0e8, fcf=2.0e7, cash=2.0e8, debt=7.0e7, fpe=-40, ps=.55, beta=3.0),
    "BBIG": dict(name="Vinco Ventures", sector="Communication Services", pm=-3.5, om=-2.0, roe=-1.2, rg=-.6,
                 de=.8, cr=.4, rev=3.0e6, fcf=-4.0e7, cash=2.0e6, debt=2.5e7, ps=3.3, beta=2.2),
    # shows up in demo chatter but isn't in SAMPLE_QUOTES
    "INTC": dict(name="Intel", sector="Technology", pm=-.05, om=-.02, roe=-.04, rg=-.02, de=.45, cr=1.3,
                 rev=5.3e10, fcf=-1.0e10, cash=2.1e10, debt=5.0e10, fpe=40, ps=1.9, beta=1.1,
                 price=21.0, market_cap=9.2e10, avg_volume=8.0e7),
}

_MAP = {"pm": "profit_margin", "om": "operating_margin", "roe": "roe", "rg": "revenue_growth",
        "eg": "earnings_growth", "de": "debt_to_equity", "cr": "current_ratio", "rev": "revenue",
        "fcf": "free_cash_flow", "cash": "total_cash", "debt": "total_debt", "pe": "pe",
        "fpe": "forward_pe", "ps": "price_to_sales", "peg": "peg", "beta": "beta",
        "name": "name", "sector": "sector", "price": "price", "market_cap": "market_cap",
        "avg_volume": "avg_volume"}

TICKERS = tuple(_D)


def get(ticker: str) -> dict:
    """Demo fundamentals for one ticker ({} if unknown). Deterministic."""
    tk = (ticker or "").upper()
    src = _D.get(tk)
    if not src:
        return {}
    out = {_MAP[k]: v for k, v in src.items()}
    q = SAMPLE_QUOTES.get(tk) or {}
    out.setdefault("price", q.get("price"))
    out.setdefault("market_cap", q.get("market_cap"))
    out.setdefault("avg_volume", q.get("avg_vol_30d"))
    out["quote_type"] = "EQUITY"
    fcf, rev, mcap = out.get("free_cash_flow"), out.get("revenue"), out.get("market_cap")
    if fcf is not None and rev:
        out["fcf_margin"] = round(fcf / rev, 4)
    if fcf is not None and mcap:
        out["fcf_yield"] = round(fcf / mcap, 4)
    if out.get("avg_volume") and out.get("price"):
        out["avg_dollar_volume"] = round(out["avg_volume"] * out["price"], 0)
    return {k: v for k, v in out.items() if v is not None}


def get_bulk(tickers: list[str]) -> dict[str, dict]:
    out = {}
    for t in tickers or []:
        d = get(t)
        if d:
            out[t.upper()] = d
    return out
