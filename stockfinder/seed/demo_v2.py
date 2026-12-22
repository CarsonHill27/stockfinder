"""Demo data for the v2 panels, used when no live source is reachable.

Every number here is made up. It exists so the dashboard is fully explorable
offline and so the UI can be smoke-tested without network access.
"""
from __future__ import annotations

import math
from datetime import date, timedelta

from ..engine import market_calendar as mc


def _spark(base: float, drift: float, seed: int, n: int = 30) -> list[float]:
    out, v = [], base * (1 - drift / 100)
    for i in range(n):
        v *= 1 + (drift / 100) / n + 0.012 * math.sin(i * 0.9 + seed)
        out.append(round(v, 2))
    return out


def _tile(sym, label, price, day, m1, seed, w1=None):
    return {"symbol": sym, "label": label, "price": price, "day": day,
            "w1": w1 if w1 is not None else round(m1 / 3, 2), "m1": m1, "m3": round(m1 * 1.6, 2),
            "spark": _spark(price, m1, seed)}


_IDX = [("^GSPC", "S&P 500", 6412.3, 0.42, 2.1), ("^IXIC", "Nasdaq", 21480.5, 0.88, 3.4),
        ("^DJI", "Dow", 44820.1, -0.12, 0.9), ("^RUT", "Russell 2000", 2398.7, 1.35, 4.2),
        ("^VIX", "VIX", 15.8, -4.1, -12.0), ("^TNX", "10Y yield", 4.12, 0.6, -2.3),
        ("DX-Y.NYB", "Dollar", 101.4, -0.2, -1.1), ("CL=F", "Crude oil", 71.2, 1.1, 3.0),
        ("GC=F", "Gold", 2984.0, 0.3, 2.6), ("BTC-USD", "Bitcoin", 104250.0, 2.4, 8.8)]
_SEC_W1 = {"SMH": 4.9, "ARKK": 4.4, "XLU": -2.4, "XLE": 3.6, "XLP": -1.9}
_SEC = [("XLK", "Tech", 1.2, 4.1), ("XLC", "Comms", 0.6, 2.8), ("XLY", "Discretionary", 0.9, 3.3),
        ("XLF", "Financials", 0.1, 1.2), ("XLV", "Health", -0.4, -1.8), ("XLI", "Industrials", 0.3, 1.9),
        ("XLE", "Energy", 1.0, -2.0), ("XLB", "Materials", -0.2, 0.4), ("XLU", "Utilities", -0.8, -2.6),
        ("XLP", "Staples", -0.5, -1.4), ("XLRE", "Real estate", -0.3, -0.9), ("SMH", "Semis", 2.1, 6.8),
        ("IWM", "Small caps", 1.3, 4.0), ("ARKK", "Spec growth", 2.8, 9.5), ("IBIT", "Bitcoin ETF", 2.3, 8.6)]

PULSE = {
    "indexes": [_tile(s, l, p, d, m, i) for i, (s, l, p, d, m) in enumerate(_IDX)],
    "sectors": [_tile(s, l, 100 + i * 7, d, m, i, _SEC_W1.get(s)) for i, (s, l, d, m) in enumerate(_SEC)],
    "fear_greed": {"score": 63.0, "rating": "Greed", "prev_close": 60.2, "week_ago": 54.1,
                   "month_ago": 41.7, "year_ago": 70.3},
    "regime": {"label": "Risk-on", "points": 3, "notes": ["S&P +2.1% 1M", "VIX 15.8", "F&G 63"]},
}

BUZZ = {
    "apewisdom": [
        {"ticker": t, "name": n, "rank": i + 1, "rank_24h_ago": r24, "mentions": m,
         "mentions_24h_ago": m24, "upvotes": m * 7,
         "mention_change_pct": round((m / m24 - 1) * 100, 1), "rank_change": r24 - (i + 1)}
        for i, (t, n, m, m24, r24) in enumerate([
            ("NVDA", "NVIDIA", 412, 380, 1), ("TSLA", "Tesla", 377, 401, 2),
            ("GME", "GameStop", 288, 96, 9), ("PLTR", "Palantir", 230, 210, 3),
            ("SOFI", "SoFi", 171, 120, 6), ("AMD", "AMD", 160, 170, 4),
            ("AMC", "AMC", 122, 41, 18), ("MULN", "Mullen", 88, 20, 40),
            ("AAPL", "Apple", 80, 85, 5), ("SNDL", "SNDL", 61, 33, 25)])],
    "feed": [
        {"platform": "x", "author": "flowtrader", "title": "", "score": 1840, "views": 92000,
         "text": "$NVDA call sweeps stacking into the close, 2,400 contracts at the 150s. Not subtle.",
         "url": "https://x.com", "tagged_symbols": ["NVDA"]},
        {"platform": "tiktok", "author": "stocksbyjay", "title": "", "score": 22100, "views": 410000,
         "text": "This $GME setup is the same as 2021?? short interest + volume 👀 #stocks",
         "url": "https://tiktok.com", "tagged_symbols": ["GME"]},
        {"platform": "youtube", "author": "Market Recap Daily", "title": "3 Stocks I'm Buying Before Earnings (SOFI, PLTR, AMD)",
         "score": 3100, "views": 88000, "text": "", "url": "https://youtube.com", "tagged_symbols": None},
        {"platform": "x", "author": "valuehound", "title": "", "score": 420, "views": 18000,
         "text": "$KO boring but the dividend math works. Not every play needs to 10x.",
         "url": "https://x.com", "tagged_symbols": ["KO"]},
    ],
    "apify_configured": False,
}
BUZZ["ape_movers"] = sorted(BUZZ["apewisdom"], key=lambda r: r["mention_change_pct"], reverse=True)[:6]

_today = date.today()
# Invented people and trades. The much longer insider / Congress history, the
# option chains and the past earnings reports are generated in demo_flow.py.
INSIDERS = [
    {"ticker": "SOFI", "who": "Casey Sample (demo)", "role": "CEO", "side": "buy", "shares": 50000,
     "price": 14.2, "amount_usd": 710000, "date": (_today - timedelta(days=3)).isoformat(), "source": "sec"},
    {"ticker": "PLTR", "who": "Riley Placeholder (demo)", "role": "Director", "side": "sell", "shares": 60000,
     "price": 60.1, "amount_usd": 3606000, "date": (_today - timedelta(days=5)).isoformat(), "source": "sec"},
    {"ticker": "AMD", "who": "Jordan Mockup (demo)", "role": "Director", "side": "buy", "shares": 3000,
     "price": 162.0, "amount_usd": 486000, "date": (_today - timedelta(days=9)).isoformat(), "source": "finviz"},
]
CONGRESS = [
    {"ticker": "NVDA", "who": "Rep. Example (demo)", "role": "House", "side": "buy",
     "amount": "$15,001 - $50,000", "amount_usd": 32500,
     "date": (_today - timedelta(days=12)).isoformat(), "source": "congress"},
    {"ticker": "MSFT", "who": "Sen. Sample (demo)", "role": "Senate", "side": "sell",
     "amount": "$1,001 - $15,000", "amount_usd": 8000,
     "date": (_today - timedelta(days=20)).isoformat(), "source": "congress"},
]
FLOW = [
    {"ticker": "NVDA", "price": 178.4, "call_put_ratio": 2.4, "unusual_count": 3,
     "unusual_call_premium": 2_150_000, "unusual_put_premium": 180_000, "flow_skew": 0.62},
    {"ticker": "GME", "price": 23.6, "call_put_ratio": 3.1, "unusual_count": 2,
     "unusual_call_premium": 640_000, "unusual_put_premium": 40_000, "flow_skew": 0.71},
    {"ticker": "TSLA", "price": 331.2, "call_put_ratio": 0.8, "unusual_count": 1,
     "unusual_call_premium": 120_000, "unusual_put_premium": 410_000, "flow_skew": -0.33},
]


def _session(offset: int) -> str:
    """A trading day about `offset` days ahead, so nothing reports on a weekend or holiday."""
    d = _today + timedelta(days=offset)
    return (d if mc.is_trading_day(d) else mc.next_trading_day(d)).isoformat()


EARNINGS = [
    {"ticker": t, "name": n, "date": _session(d), "when": w, "eps_est": e, "market_cap": mc_}
    for t, n, d, w, e, mc_ in [("AMD", "Advanced Micro Devices", 1, "AMC", 0.92, 2.7e11),
                               ("KO", "Coca-Cola", 2, "BMO", 0.71, 3.0e11),
                               ("SOFI", "SoFi Technologies", 3, "BMO", 0.05, 1.6e10),
                               ("NVDA", "NVIDIA", 5, "AMC", 0.84, 4.3e12),
                               ("PEP", "PepsiCo", 6, "BMO", 2.21, 2.0e11),
                               ("NKE", "Nike", 1, "AMC", 0.38, 1.0e11), ("CCL", "Carnival", 1, "BMO", 0.25, 3.5e10),
                               ("GIS", "General Mills", 1, "BMO", 1.02, 2.6e10), ("PAYX", "Paychex", 2, "BMO", 1.23, 4.1e10),
                               ("KMX", "CarMax", 2, "BMO", 0.39, 6.1e9), ("MU", "Micron", 2, "AMC", 3.94, 2.7e11),
                               ("CTAS", "Cintas", 3, "BMO", 1.20, 7.5e10), ("JBL", "Jabil", 7, "BMO", 2.70, 2.3e10),
                               ("LEVI", "Levi Strauss", 8, "AMC", 0.39, 8.1e9), ("STZ", "Constellation Brands", 8, "AMC", 2.63, 2.4e10),
                               ("DAL", "Delta Air Lines", 9, "BMO", 1.55, 4.5e10), ("TLRY", "Tilray", 9, "BMO", -0.05, 1.2e9),
                               ("CAG", "Conagra", 9, "BMO", 0.44, 8.3e9), ("JPM", "JPMorgan Chase", 10, "BMO", 4.93, 8.6e11),
                               ("BAC", "Bank of America", 10, "BMO", 0.96, 3.9e11), ("PLTR", "Palantir", 10, "AMC", 0.17, 1.4e11),
                               ("UNH", "UnitedHealth", 11, "BMO", 2.10, 3.0e11), ("MSFT", "Microsoft", 13, "AMC", 3.86, 3.8e12),
                               ("GME", "GameStop", 13, "AMC", 0.20, 1.0e10)]]
CRYPTO = {
    "trending": [{"id": "bitcoin", "symbol": "BTC", "name": "Bitcoin", "rank": 1,
                  "price": 104250.0, "change_24h": 2.4, "thumb": ""},
                 {"id": "solana", "symbol": "SOL", "name": "Solana", "rank": 5,
                  "price": 212.4, "change_24h": 5.1, "thumb": ""},
                 {"id": "pepe", "symbol": "PEPE", "name": "Pepe", "rank": 30,
                  "price": 0.0000191, "change_24h": 14.2, "thumb": ""}],
    "majors": [{"symbol": "BTC", "name": "Bitcoin", "price": 104250.0, "change_24h": 2.4,
                "change_7d": 8.8, "market_cap": 2.06e12, "image": ""},
               {"symbol": "ETH", "name": "Ethereum", "price": 3920.0, "change_24h": 1.6,
                "change_7d": 5.2, "market_cap": 4.7e11, "image": ""},
               {"symbol": "SOL", "name": "Solana", "price": 212.4, "change_24h": 5.1,
                "change_7d": 12.3, "market_cap": 1.0e11, "image": ""},
               # made-up demo figures, just enough coins for the crypto map to look like a market
               {"symbol": "XRP", "name": "XRP", "price": 2.31, "change_24h": -1.2,
                "change_7d": 3.4, "market_cap": 1.32e11, "image": ""},
               {"symbol": "BNB", "name": "BNB", "price": 702.0, "change_24h": 0.4,
                "change_7d": -2.1, "market_cap": 1.02e11, "image": ""},
               {"symbol": "DOGE", "name": "Dogecoin", "price": 0.39, "change_24h": 6.8,
                "change_7d": 18.5, "market_cap": 5.7e10, "image": ""},
               {"symbol": "ADA", "name": "Cardano", "price": 1.02, "change_24h": -2.6,
                "change_7d": -6.3, "market_cap": 3.6e10, "image": ""},
               {"symbol": "AVAX", "name": "Avalanche", "price": 48.2, "change_24h": 3.3,
                "change_7d": 9.9, "market_cap": 1.97e10, "image": ""},
               {"symbol": "LINK", "name": "Chainlink", "price": 24.8, "change_24h": -0.7,
                "change_7d": 4.1, "market_cap": 1.56e10, "image": ""},
               {"symbol": "DOT", "name": "Polkadot", "price": 8.9, "change_24h": -3.9,
                "change_7d": -8.8, "market_cap": 1.35e10, "image": ""}],
    "reddit_buzz": [{"ticker": "BTC", "name": "Bitcoin", "rank": 1, "mentions": 640,
                     "mentions_24h_ago": 590, "mention_change_pct": 8.5},
                    {"ticker": "DOGE", "name": "Dogecoin", "rank": 2, "mentions": 210,
                     "mentions_24h_ago": 90, "mention_change_pct": 133.3}],
}

# Per-ticker extras the demo scan folds in (so Smart Money isn't empty offline)
FUNDAMENTALS = {
    "NVDA": {"name": "NVIDIA", "short_pct_float": 1.1, "target_mean": 168.0, "rec_mean": 1.7,
             "rec_key": "buy", "analysts": 55, "sector": "Technology"},
    "GME": {"name": "GameStop", "short_pct_float": 24.5, "target_mean": 14.0, "rec_mean": 4.2,
            "rec_key": "sell", "analysts": 4, "sector": "Consumer Cyclical"},
    "SOFI": {"name": "SoFi Technologies", "short_pct_float": 12.3, "target_mean": 11.5,
             "rec_mean": 2.6, "rec_key": "hold", "analysts": 18, "sector": "Financial Services"},
    "AMC": {"name": "AMC Entertainment", "short_pct_float": 31.0, "rec_mean": 4.5,
            "rec_key": "sell", "analysts": 6, "target_mean": 3.1, "sector": "Communication Services"},
}
FLOWS = {f["ticker"]: {"call_volume": 48000, "put_volume": round(48000 / f["call_put_ratio"]), **f} for f in FLOW}
SEC = {"SOFI": {"trades": [INSIDERS[0]], "filings": [], "dilution_risk": False},
       "PLTR": {"trades": [INSIDERS[1]], "filings": [], "dilution_risk": False},
       "MULN": {"trades": [], "filings": [{"form": "424B5", "date": _today.isoformat(),
                                           "desc": "Prospectus", "url": ""}],
                "dilution_risk": True}}


def ticker_extras(tk: str) -> dict:
    return {"fundamentals": FUNDAMENTALS.get(tk, {}),
            "options": {**FLOWS.get(tk, {}), "unusual": []} if tk in FLOWS else {},
            "sec": SEC.get(tk, {"trades": [], "filings": []}),
            "social": [p for p in BUZZ["feed"] if tk in (p.get("tagged_symbols") or [])
                       or f"${tk}" in p["text"]]}


# --- v2.1 demo data: earnings moves, settled results, rotation log ----------
def earnings_moves(rows: list[dict]) -> list[dict]:
    """Implied and typical moves, read off the demo option chains and demo report history."""
    from . import demo_flow
    return [demo_flow.calendar_move(r) for r in rows]


EARNINGS_RESULTS = [
    {"ticker": "ORCL", "report_date": (_today - timedelta(days=2)).isoformat(), "timing": "AMC",
     "price": 172.0, "implied_pct": 8.4, "typical_pct": 7.1, "actual_pct": -11.2},
    {"ticker": "ADBE", "report_date": (_today - timedelta(days=1)).isoformat(), "timing": "AMC",
     "price": 512.0, "implied_pct": 6.9, "typical_pct": 6.0, "actual_pct": 3.1},
    {"ticker": "COST", "report_date": (_today - timedelta(days=4)).isoformat(), "timing": "AMC",
     "price": 958.0, "implied_pct": 3.8, "typical_pct": 3.2, "actual_pct": 1.4},
]

ROTATION_LOG = [
    {"symbol": "SMH", "label": "Semis", "state": "inflow", "rs_1w": 4.1, "rs_1m": 4.7,
     "at": (_today - timedelta(days=1)).isoformat() + "T15:00:00+00:00"},
    {"symbol": "XLU", "label": "Utilities", "state": "outflow", "rs_1w": -3.2, "rs_1m": -4.7,
     "at": (_today - timedelta(days=2)).isoformat() + "T15:00:00+00:00"},
    {"symbol": "XLE", "label": "Energy", "state": "reversal_up", "rs_1w": 2.9, "rs_1m": -2.6,
     "at": (_today - timedelta(days=3)).isoformat() + "T15:00:00+00:00"},
]
