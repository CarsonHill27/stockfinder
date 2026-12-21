"""Deterministic demo data so StockFinder runs with zero network access.

Used automatically when live sources are unreachable and demo mode is on. On
your own machine the live scrapers replace all of this with real data.
"""
from __future__ import annotations

import time

_now = time.time()

SAMPLE_POSTS = [
    # serious subs
    {"sub": "stocks", "title": "NVDA earnings blew past estimates, data center revenue up huge",
     "text": "Guidance raised again. This is a bullish long-term hold for AI exposure.",
     "score": 1420, "num_comments": 610, "url": "https://reddit.com/r/stocks/1", "created": _now, "flair": "Company News"},
    {"sub": "investing", "title": "Is AAPL still a buy after the pullback?",
     "text": "Services margins keep expanding. Undervalued vs its own history imo. Accumulating.",
     "score": 820, "num_comments": 340, "url": "https://reddit.com/r/investing/2", "created": _now, "flair": "Discussion"},
    {"sub": "StockMarket", "title": "MSFT and GOOGL both look strong into next quarter",
     "text": "Cloud growth reaccelerating. Long both. $MSFT $GOOGL", "score": 540,
     "num_comments": 190, "url": "https://reddit.com/r/StockMarket/3", "created": _now, "flair": "Discussion"},
    {"sub": "ValueInvesting", "title": "Downgrade risk on TSLA — margins compressing, deliveries miss",
     "text": "Bearish setup. Puts printing. Competition eating share.", "score": 410,
     "num_comments": 260, "url": "https://reddit.com/r/ValueInvesting/4", "created": _now, "flair": "Bearish"},
    {"sub": "stocks", "title": "AMD gaining share, MI300 ramp ahead of schedule",
     "text": "Bullish. This could be a runner into year end. $AMD", "score": 690,
     "num_comments": 220, "url": "https://reddit.com/r/stocks/5", "created": _now, "flair": "Company News"},
    {"sub": "dividends", "title": "Adding to KO and PEP on this dip",
     "text": "Boring but reliable. Accumulate quality dividend payers.", "score": 230,
     "num_comments": 90, "url": "https://reddit.com/r/dividends/6", "created": _now, "flair": "Discussion"},
    # degen subs
    {"sub": "wallstreetbets", "title": "GME squeeze is BACK, loading calls, diamond hands 🚀🚀",
     "text": "Short interest still high. To the moon. YOLO tendies incoming. $GME",
     "score": 4200, "num_comments": 2100, "url": "https://reddit.com/r/wsb/7", "created": _now, "flair": "YOLO"},
    {"sub": "wallstreetbets", "title": "AMC calls printing, apes together strong",
     "text": "Moon mission. Bullish AF. Diamond hands only. $AMC", "score": 3100,
     "num_comments": 1500, "url": "https://reddit.com/r/wsb/8", "created": _now, "flair": "YOLO"},
    {"sub": "shortsqueeze", "title": "MULN massive short interest, low float squeeze candidate",
     "text": "Cheap lottery ticket. Could rip. High risk. $MULN", "score": 900,
     "num_comments": 700, "url": "https://reddit.com/r/shortsqueeze/9", "created": _now, "flair": "DD"},
    {"sub": "pennystocks", "title": "SNDL penny play, volume spiking hard today",
     "text": "Cheap and moving. Runner potential. Not financial advice.", "score": 450,
     "num_comments": 300, "url": "https://reddit.com/r/pennystocks/10", "created": _now, "flair": "Catalyst"},
    {"sub": "wallstreetbets", "title": "PLTR to the moon, government contracts stacking",
     "text": "Bullish long term. Calls loaded. $PLTR breakout incoming.", "score": 2200,
     "num_comments": 980, "url": "https://reddit.com/r/wsb/11", "created": _now, "flair": "DD"},
    {"sub": "Superstonk", "title": "BBIG bagholders getting rugged, dilution incoming",
     "text": "This is a scam pump. Bearish. Puts. Worthless.", "score": 300,
     "num_comments": 400, "url": "https://reddit.com/r/Superstonk/12", "created": _now, "flair": "Discussion"},
    {"sub": "smallstreetbets", "title": "SOFI breakout, bullish on fintech",
     "text": "Long SOFI. Accumulating. Green days ahead. $SOFI", "score": 610,
     "num_comments": 210, "url": "https://reddit.com/r/ssb/13", "created": _now, "flair": "DD"},
    # extra degen chatter so the demo clearly fills the Degen tab
    {"sub": "wallstreetbets", "title": "$GME $GME $GME the squeeze is not over, low float, short interest still elevated",
     "text": "Diamond hands. Moon. $GME calls printing. Gamma squeeze incoming. YOLO $GME again.",
     "score": 5200, "num_comments": 3000, "url": "https://reddit.com/r/wsb/14", "created": _now, "flair": "YOLO"},
    {"sub": "shortsqueeze", "title": "GME and AMC short interest update — both squeeze candidates",
     "text": "$GME low float, $AMC high short interest. Bullish squeeze setup. Rocket.",
     "score": 1800, "num_comments": 900, "url": "https://reddit.com/r/shortsqueeze/15", "created": _now, "flair": "DD"},
    {"sub": "wallstreetbetsELITE", "title": "$AMC $AMC apes not leaving, moon mission continues",
     "text": "$AMC calls. Diamond hands. Bullish. Squeeze. To the moon $AMC.",
     "score": 2600, "num_comments": 1400, "url": "https://reddit.com/r/wsbe/16", "created": _now, "flair": "YOLO"},
    {"sub": "pennystocks", "title": "$MULN $MULN low float runner, volume spiking, squeeze potential",
     "text": "Cheap lottery ticket $MULN. Low float. Could rip. High risk high reward. $MULN.",
     "score": 800, "num_comments": 650, "url": "https://reddit.com/r/pennystocks/17", "created": _now, "flair": "Catalyst"},
    {"sub": "shortsqueeze", "title": "$MULN short squeeze watch, unusual volume today",
     "text": "$MULN heavy volume, short interest high. Bullish squeeze. Risky. $MULN.",
     "score": 500, "num_comments": 400, "url": "https://reddit.com/r/shortsqueeze/18", "created": _now, "flair": "DD"},
    {"sub": "pennystocks", "title": "$SNDL $SNDL penny runner, volume exploding, low float",
     "text": "$SNDL moving hard. Cheap. Squeeze setup. $SNDL bullish momentum.",
     "score": 600, "num_comments": 350, "url": "https://reddit.com/r/pennystocks/19", "created": _now, "flair": "Catalyst"},
    {"sub": "wallstreetbets", "title": "$SNDL and $MULN both ripping on volume, low float squeeze plays",
     "text": "$SNDL $MULN lottery tickets. Bullish. Moon. Diamond hands. Squeeze.",
     "score": 900, "num_comments": 500, "url": "https://reddit.com/r/wsb/20", "created": _now, "flair": "YOLO"},
    {"sub": "wallstreetbets", "title": "$PLTR $PLTR breaking out, calls loaded, bullish momentum",
     "text": "$PLTR moon. Government contracts. Bullish. $PLTR calls printing tendies.",
     "score": 2400, "num_comments": 1100, "url": "https://reddit.com/r/wsb/21", "created": _now, "flair": "DD"},
]


# --- extra demo volume: comments + more subs, so a demo scan looks like a real
# --- one (comments are the bulk of real Reddit ticker mentions).
_MORE = []
_seed_pairs = [
    ("options", "post", "$AAPL leaps still look cheap here, IV is low", 340),
    ("thetagang", "comment", "selling $MSFT puts weekly, premium is decent", 45),
    ("Daytrading", "comment", "$NVDA $AMD both ripping premarket, watching for continuation", 88),
    ("swingtrading", "post", "$TSLA breaking down, bearish setup into earnings", 210),
    ("stocks", "comment", "picked up more $GOOGL under 200, cloud story is intact", 120),
    ("investing", "comment", "$KO and $PEP are my boring dividend core, added this week", 64),
    ("StockMarket", "comment", "$PLTR keeps running, bullish momentum", 150),
    ("options", "comment", "$SOFI calls printing, fintech bid is back", 72),
    ("wallstreetbets", "comment", "$GME $AMC still squeezing, diamond hands", 400),
    ("wallstreetbets", "comment", "YOLO'd into $MULN again, cheap lottery ticket", 260),
    ("pennystocks", "comment", "$SNDL volume is insane today, low float runner", 130),
    ("shortsqueeze", "comment", "$GME short interest still elevated, squeeze setup", 180),
    ("smallstreetbets", "comment", "$SOFI $PLTR both bullish, loaded calls", 95),
    ("SqueezePlays", "post", "$AMC gamma squeeze watch, unusual volume", 220),
    ("Superstonk", "comment", "$GME to the moon, not selling", 310),
    ("stocks", "comment", "$AMD taking share from $INTC, bullish long term", 205),
    ("ValueInvesting", "comment", "$PEP undervalued vs history, accumulating", 58),
    ("Daytrading", "comment", "$TSLA puts working, bearish", 77),
    ("10xPennyStocks", "comment", "$MULN $SNDL both moving, high risk lottery tickets", 66),
    ("TheRaceTo10Million", "comment", "$NVDA is the only holding that matters, bullish", 140),
]
for _i, (_sub, _kind, _txt, _score) in enumerate(_seed_pairs):
    _MORE.append({
        "sub": _sub, "kind": _kind,
        "title": _txt if _kind == "post" else "",
        "text": _txt,
        "score": _score, "num_comments": 0,
        "url": f"https://reddit.com/r/{_sub}/demo{_i}",
        "created": _now, "flair": "",
    })
SAMPLE_POSTS = SAMPLE_POSTS + _MORE
for _p in SAMPLE_POSTS:
    _p.setdefault("kind", "post")

# ticker -> synthetic quote
SAMPLE_QUOTES = {
    "NVDA": {"price": 178.4, "day_change_pct": 3.1, "chg_5d": 6.2, "chg_1mo": 14.0, "chg_3mo": 28.0,
             "avg_vol_30d": 4.2e8, "last_vol": 5.1e8, "rel_volume": 1.21, "market_cap": 4.3e12,
             "shares_float": 2.4e10, "year_high": 195.0, "year_low": 86.0},
    "AAPL": {"price": 232.1, "day_change_pct": 0.6, "chg_5d": 1.2, "chg_1mo": 3.4, "chg_3mo": 7.1,
             "avg_vol_30d": 5.5e7, "last_vol": 5.0e7, "rel_volume": 0.91, "market_cap": 3.5e12,
             "shares_float": 1.5e10, "year_high": 260.0, "year_low": 164.0},
    "MSFT": {"price": 512.3, "day_change_pct": 0.9, "chg_5d": 2.1, "chg_1mo": 5.0, "chg_3mo": 9.2,
             "avg_vol_30d": 2.1e7, "last_vol": 2.0e7, "rel_volume": 0.95, "market_cap": 3.8e12,
             "shares_float": 7.4e9, "year_high": 530.0, "year_low": 380.0},
    "GOOGL": {"price": 205.7, "day_change_pct": 1.4, "chg_5d": 3.0, "chg_1mo": 8.0, "chg_3mo": 12.0,
              "avg_vol_30d": 3.0e7, "last_vol": 3.4e7, "rel_volume": 1.13, "market_cap": 2.5e12,
              "shares_float": 1.2e10, "year_high": 210.0, "year_low": 130.0},
    "AMD": {"price": 168.9, "day_change_pct": 2.4, "chg_5d": 5.5, "chg_1mo": 11.0, "chg_3mo": 18.0,
            "avg_vol_30d": 4.0e7, "last_vol": 5.2e7, "rel_volume": 1.30, "market_cap": 2.7e11,
            "shares_float": 1.6e9, "year_high": 180.0, "year_low": 76.0},
    "TSLA": {"price": 331.2, "day_change_pct": -2.1, "chg_5d": -4.0, "chg_1mo": -8.0, "chg_3mo": -3.0,
             "avg_vol_30d": 9.0e7, "last_vol": 1.1e8, "rel_volume": 1.22, "market_cap": 1.05e12,
             "shares_float": 3.1e9, "year_high": 415.0, "year_low": 210.0},
    "PLTR": {"price": 62.4, "day_change_pct": 4.2, "chg_5d": 9.0, "chg_1mo": 16.0, "chg_3mo": 30.0,
             "avg_vol_30d": 7.5e7, "last_vol": 9.9e7, "rel_volume": 1.32, "market_cap": 1.4e11,
             "shares_float": 2.1e9, "year_high": 66.0, "year_low": 21.0},
    "SOFI": {"price": 14.8, "day_change_pct": 3.0, "chg_5d": 6.0, "chg_1mo": 12.0, "chg_3mo": 20.0,
             "avg_vol_30d": 6.0e7, "last_vol": 7.4e7, "rel_volume": 1.23, "market_cap": 1.6e10,
             "shares_float": 9.5e8, "year_high": 16.0, "year_low": 6.0},
    "KO": {"price": 71.2, "day_change_pct": 0.2, "chg_5d": 0.5, "chg_1mo": 1.0, "chg_3mo": 2.0,
           "avg_vol_30d": 1.2e7, "last_vol": 1.1e7, "rel_volume": 0.92, "market_cap": 3.0e11,
           "shares_float": 4.3e9, "year_high": 74.0, "year_low": 60.0},
    "PEP": {"price": 148.0, "day_change_pct": -0.3, "chg_5d": -0.5, "chg_1mo": 0.5, "chg_3mo": -1.0,
            "avg_vol_30d": 5.0e6, "last_vol": 4.8e6, "rel_volume": 0.96, "market_cap": 2.0e11,
            "shares_float": 1.4e9, "year_high": 160.0, "year_low": 128.0},
    # degen / cheap
    "GME": {"price": 23.6, "day_change_pct": 11.0, "chg_5d": 24.0, "chg_1mo": 40.0, "chg_3mo": 15.0,
            "avg_vol_30d": 2.0e7, "last_vol": 8.0e7, "rel_volume": 4.0, "market_cap": 1.0e10,
            "shares_float": 4.3e8, "year_high": 28.0, "year_low": 9.0},
    "AMC": {"price": 3.4, "day_change_pct": 8.0, "chg_5d": 18.0, "chg_1mo": 22.0, "chg_3mo": -5.0,
            "avg_vol_30d": 3.0e7, "last_vol": 1.2e8, "rel_volume": 4.0, "market_cap": 1.3e9,
            "shares_float": 3.6e8, "year_high": 6.0, "year_low": 2.6},
    "MULN": {"price": 0.42, "day_change_pct": 15.0, "chg_5d": 30.0, "chg_1mo": -20.0, "chg_3mo": -60.0,
             "avg_vol_30d": 5.0e7, "last_vol": 2.0e8, "rel_volume": 4.0, "market_cap": 3.0e7,
             "shares_float": 7.0e7, "year_high": 3.0, "year_low": 0.35},
    "SNDL": {"price": 1.9, "day_change_pct": 6.0, "chg_5d": 12.0, "chg_1mo": 5.0, "chg_3mo": -10.0,
             "avg_vol_30d": 2.0e7, "last_vol": 6.0e7, "rel_volume": 3.0, "market_cap": 5.0e8,
             "shares_float": 2.5e8, "year_high": 2.5, "year_low": 1.3},
    "BBIG": {"price": 0.18, "day_change_pct": -12.0, "chg_5d": -25.0, "chg_1mo": -40.0, "chg_3mo": -70.0,
             "avg_vol_30d": 1.0e7, "last_vol": 3.0e7, "rel_volume": 3.0, "market_cap": 1.0e7,
             "shares_float": 5.0e7, "year_high": 1.2, "year_low": 0.15},
}

# per-ticker sample news headlines for news sentiment
SAMPLE_NEWS = {
    "NVDA": [{"title": "Nvidia beats earnings, raises guidance on AI demand", "summary": "Record data center revenue.", "link": "#", "published": "", "source": "Demo"}],
    "TSLA": [{"title": "Tesla downgraded as deliveries miss and margins shrink", "summary": "Analysts cut targets.", "link": "#", "published": "", "source": "Demo"}],
    "GME": [{"title": "GameStop shares surge on renewed retail interest", "summary": "Volume spikes.", "link": "#", "published": "", "source": "Demo"}],
}


def _make_spark(price: float, chg_3mo: float, seed: int) -> list[float]:
    """Synthesise a plausible 60-day close series ending at `price`."""
    import random
    rng = random.Random(seed)
    start = price / (1 + (chg_3mo or 0) / 100.0) if chg_3mo else price * 0.95
    series, n = [], 60
    for i in range(n):
        t = i / (n - 1)
        base = start + (price - start) * t
        noise = base * rng.uniform(-0.035, 0.035)
        series.append(max(0.01, round(base + noise, 4)))
    series[-1] = price  # end exactly on the quoted price
    return series


def _demo_spark(ticker: str, q: dict, seed: int) -> list[float]:
    """The market-linked demo path, bent so its 1D/1W/1M/3M changes match the sample
    quote. Pure noise made every demo stock look 60% volatile and unrelated to the market."""
    try:
        from ..engine import desk
        path = [c for _, c in desk.demo_closes(ticker)][-60:]
        out = desk._bend(path, {1: q["day_change_pct"], 5: q["chg_5d"], 21: q["chg_1mo"], 59: q["chg_3mo"]})
        return [round(c, 4) for c in out[:-1]] + [q["price"]]
    except Exception:
        return _make_spark(q["price"], q.get("chg_3mo", 0), seed)


for _i, (_t, _q) in enumerate(SAMPLE_QUOTES.items()):
    _q.setdefault("spark", _demo_spark(_t, _q, _i))


def sample_quotes_for(tickers):
    return {t: {"ticker": t, **SAMPLE_QUOTES[t]} for t in tickers if t in SAMPLE_QUOTES}
