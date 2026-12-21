"""Synthetic smart-money and earnings data for demo mode. Everything here is invented.

It's generated in memory from the demo price bars with fixed random seeds, so a
given day always shows the same numbers, and it's never written to the database.
People are labelled "(demo)". Option chains are priced with Black-Scholes and
returned in Yahoo's payload shape, so demo mode exercises the real parser and
maths instead of a parallel set of canned results.
"""
from __future__ import annotations

import math
import random
import zlib
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Any

from ..engine import market_calendar as mc
from .sample_data import SAMPLE_QUOTES

# typical size of an earnings move in %, per name (made up)
_EVENT = {"AMD": 7.9, "KO": 2.8, "SOFI": 9.6, "NVDA": 7.2, "PEP": 3.2, "NKE": 7.4, "CCL": 6.8, "GIS": 4.1, "PAYX": 4.0,
          "KMX": 9.2, "MU": 8.6, "CTAS": 5.0, "JBL": 7.6, "LEVI": 7.9, "STZ": 5.4, "DAL": 6.0, "TLRY": 12.5,
          "CAG": 4.8, "JPM": 3.4, "BAC": 4.1, "PLTR": 12.8, "UNH": 6.2, "MSFT": 4.6, "GME": 13.5, "AAPL": 3.9,
          "GOOGL": 5.3, "TSLA": 9.0, "ORCL": 8.4, "ADBE": 6.9, "COST": 3.8, "AVGO": 7.0, "LULU": 11.0, "CHWY": 9.5,
          "FDX": 7.1, "LEN": 5.6, "DRI": 5.0, "ACN": 5.2, "BB": 11.8, "AMC": 11.0}
SECTORS = {"NVDA": "Technology", "AAPL": "Technology", "MSFT": "Technology", "AMD": "Technology", "PLTR": "Technology",
           "GOOGL": "Communication Services", "AMC": "Communication Services", "BBIG": "Communication Services",
           "TSLA": "Consumer Cyclical", "GME": "Consumer Cyclical", "MULN": "Consumer Cyclical",
           "SOFI": "Financial Services", "KO": "Consumer Defensive", "PEP": "Consumer Defensive", "SNDL": "Healthcare",
           "NKE": "Consumer Cyclical", "CCL": "Consumer Cyclical", "GIS": "Consumer Defensive", "PAYX": "Technology",
           "KMX": "Consumer Cyclical", "MU": "Technology", "CTAS": "Industrials", "JBL": "Technology",
           "LEVI": "Consumer Cyclical", "STZ": "Consumer Defensive", "DAL": "Industrials", "TLRY": "Healthcare",
           "CAG": "Consumer Defensive", "JPM": "Financial Services", "BAC": "Financial Services", "UNH": "Healthcare",
           "ORCL": "Technology", "ADBE": "Technology", "COST": "Consumer Defensive", "AVGO": "Technology",
           "LULU": "Consumer Cyclical", "CHWY": "Consumer Cyclical", "FDX": "Industrials", "LEN": "Consumer Cyclical",
           "DRI": "Consumer Cyclical", "ACN": "Technology", "BB": "Technology"}
_RECENT = [("ADBE", 1), ("ORCL", 2), ("COST", 4), ("FDX", 4), ("ACN", 5), ("DRI", 5), ("LEN", 6), ("LULU", 11),
           ("AVGO", 11), ("CHWY", 12), ("BB", 13), ("GOOGL", 34), ("AAPL", 32), ("TSLA", 38), ("AMC", 41)]
_ETFS = {"SPY", "QQQ", "IWM", "SMH", "XLK", "XLF", "XLE", "DIA", "ARKK"}


def _rng(*key: Any) -> random.Random:
    return random.Random(zlib.crc32(":".join(map(str, key)).encode()))


def _snap(d: date) -> date:
    return d if mc.is_trading_day(d) else mc.prev_trading_day(d)


# -------------------------------------------------------- earnings history ---
def _next_report(tk: str) -> dict | None:
    from .demo_v2 import EARNINGS
    return next((r for r in EARNINGS if r["ticker"] == tk), None)


def report_history(tk: str) -> list[dict]:
    """Twelve made-up past reports, newest first: date, timing, EPS and the jump to inject."""
    if tk not in _EVENT:
        return []
    r, size = _rng("reports", tk), _EVENT[tk]
    nxt, last = _next_report(tk), dict(_RECENT).get(tk)
    when = nxt["when"] if nxt else r.choice(["AMC", "AMC", "BMO"])
    today = date.today()
    first = date.fromisoformat(nxt["date"]) - timedelta(days=91) if nxt else \
        today - timedelta(days=last if last is not None else 45)
    out, eps = [], r.uniform(0.4, 3.0)
    for i in range(12):
        d = _snap(first - timedelta(days=91 * i))
        beat = r.random() < 0.74
        surprise = r.uniform(1, 14) if beat else -r.uniform(1, 18)
        up = r.random() < (0.66 if beat else 0.24)
        jump = (1 if up else -1) * size * r.triangular(0.15, 2.1, 0.75)
        est = max(0.03, eps * (1 - 0.03 * i))
        out.append({"date": d.isoformat(), "when": when, "eps_est": round(est, 2),
                    "eps": round(est * (1 + surprise / 100), 2), "surprise_pct": round(surprise, 1),
                    "jump": round(jump, 2), "drift": round(0.12 * jump + r.gauss(0, size * 0.18), 2),
                    "implied_pct": round(size * r.uniform(0.85, 1.3), 1)})
    return out


@lru_cache(maxsize=128)
def _report_bars(tk: str, day: str) -> list[dict]:
    from ..engine import bars
    src = [dict(b) for b in bars.demo_bars(tk, "5y")]
    idx = {b["t"]: i for i, b in enumerate(src)}
    mult = [1.0] * len(src)
    gaps: dict[int, float] = {}
    for h in report_history(tk):
        d = date.fromisoformat(h["date"])
        i = idx.get((mc.next_trading_day(d) if h["when"] == "AMC" else d).isoformat())
        if i is None:
            continue
        mult[i] *= 1 + h["jump"] / 100
        gaps[i] = (0.5 + i * 37 % 80 / 100) * h["jump"] / 100      # some gaps fade by the close, some grow
        for j in range(i + 1, min(i + 6, len(src))):
            mult[j] *= 1 + h["drift"] / 500
    f, fac = 1.0, []
    for m in mult:
        f *= m
        fac.append(f)
    out = []
    for i, b in enumerate(src):
        k = fac[i] / fac[-1]
        nb = {"t": b["t"], "v": b["v"] * (2.5 if i in gaps else 1), **{x: b[x] * k for x in "ohlc"}}
        if i in gaps and out:
            nb["o"] = out[-1]["c"] * (1 + gaps[i])
            nb["h"], nb["l"] = max(nb["o"], nb["c"], nb["h"]), min(nb["o"], nb["c"], nb["l"])
        out.append(nb)
    return out


def report_bars(tk: str) -> list[dict]:
    """Demo bars with the made-up earnings gaps worked in, ending at the usual demo price."""
    return _report_bars(tk.upper(), date.today().isoformat())


def calendar_move(row: dict) -> dict:
    """What /api/earnings/moves returns for one calendar row, via the live code path."""
    from ..sources import earnings_moves as em
    tk, day, when = str(row.get("ticker") or "").upper(), str(row.get("date") or ""), row.get("when") or ""
    imp = None
    try:
        need = date.fromisoformat(day[:10]) + timedelta(days=1 if when == "AMC" else 0)
        base = option_payload(tk)
        exps = base["optionChain"]["result"][0]["expirationDates"] if base else []
        pick = next((e for e in exps if datetime.fromtimestamp(e, timezone.utc).date() >= need), None)
        imp = em.straddle_from_chain(option_payload(tk, pick)) if pick else None
    except ValueError:
        pass
    closes = [(b["t"], b["c"]) for b in report_bars(tk)] if tk in _EVENT else []
    hist = [{"date": h["date"], "eps": h["eps"], "eps_est": h["eps_est"], "surprise_pct": h["surprise_pct"], "move_pct": m}
            for h in report_history(tk)[:4] if (m := em.window_move(closes, h["date"])) is not None]
    sizes = [abs(h["move_pct"]) for h in hist]
    avg = round(sum(sizes) / len(sizes), 2) if sizes else None
    pct = imp["implied_move_pct"] if imp else None
    return {"ticker": tk, "date": day, "when": when, "implied_move_pct": pct,
            "straddle": imp["straddle"] if imp else None, "expiry": imp["expiry"] if imp else None,
            "avg_abs_move": avg, "max_abs_move": round(max(sizes), 2) if sizes else None,
            "ratio": round(pct / avg, 2) if pct and avg else None, "history": hist}


def settled() -> list[dict]:
    """Implied-vs-actual records for the demo names that have already reported this season."""
    from ..sources import earnings_moves as em
    out = []
    for tk, _ in _RECENT:
        h = report_history(tk)[0]
        closes = [(b["t"], b["c"]) for b in report_bars(tk)]
        m = em.window_move(closes, h["date"])
        if m is not None:
            out.append({"ticker": tk, "report_date": h["date"], "timing": h["when"], "implied_pct": h["implied_pct"],
                        "actual_pct": m, "surprise_pct": h["surprise_pct"]})
    return sorted(out, key=lambda r: r["report_date"], reverse=True)


# ------------------------------------------------------------ option chain ---
def _expirations(today: date) -> list[date]:
    def listed(d: date) -> date:                       # a holiday Friday expires on Thursday
        return d if mc.is_trading_day(d) else mc.prev_trading_day(d)
    fri = today + timedelta(days=(4 - today.weekday()) % 7)
    out = {listed(fri + timedelta(weeks=i)) for i in range(7)}
    y, m = today.year, today.month
    for i in range(14):
        yy, mm = y + (m - 1 + i) // 12, (m - 1 + i) % 12 + 1
        first = date(yy, mm, 1)
        third = first + timedelta(days=(4 - first.weekday()) % 7 + 14)
        if i < 7 or mm in (1, 3, 6, 9, 12):
            out.add(listed(third))
    return sorted(out)


def _spot(tk: str) -> float | None:
    from ..engine import bars, desk
    if tk not in SAMPLE_QUOTES and tk not in _EVENT and tk not in _ETFS and tk not in desk._DEMO_PRICES:
        return None
    px = (SAMPLE_QUOTES.get(tk) or {}).get("price") or bars.demo_bars(tk)[-1]["c"]
    return float(px) if px >= 1 else None              # sub-$1 names: a chance to see the "no chain" state


def _base_vol(tk: str) -> float:
    from ..engine import bars, ta
    hv = ta.ann_vol(bars.closes(bars.demo_bars(tk)), 60) or 35.0
    return hv / 100 * _rng("ivhv", tk).uniform(0.82, 1.22)


def option_payload(ticker: str, expiry_ts: int | None = None) -> dict | None:
    """A Black-Scholes chain shaped like Yahoo's /v7/finance/options response."""
    from ..engine import options_lab as lab
    tk = ticker.upper()
    spot = _spot(tk)
    if spot is None:
        return None
    now = datetime.now(timezone.utc)
    today = now.astimezone(lab._ET).date()
    exps = [d for d in _expirations(today) if lab.years_to(d.isoformat(), now) > 0.0005]
    stamps = {int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()): d for d in exps}
    ts = expiry_ts if expiry_ts in stamps else min(stamps)
    d = stamps[ts]
    t, r, q = lab.years_to(d.isoformat(), now), lab.DEFAULT_RATE, 0.027 if tk in ("KO", "PEP") else 0.004
    var = _base_vol(tk) ** 2 * t
    ev = _next_report(tk)
    if ev:
        out_day = date.fromisoformat(ev["date"]) + timedelta(days=1 if ev["when"] == "AMC" else 0)
        if d >= out_day:                                # the report's move is priced into later expiries only
            var += (_EVENT[tk] / 100 / math.sqrt(2 / math.pi)) ** 2
    atm = math.sqrt(var / t)
    fwd, sd = spot * math.exp((r - q) * t), math.sqrt(var)
    step = 0.5 if spot < 10 else 1 if spot < 40 else 2.5 if spot < 100 else 5 if spot < 350 else 10
    half = max(12, min(26, int(3.2 * sd * spot / step)))
    mid = round(spot / step)
    tilt = 0.05 if tk in ("GME", "AMC") else -0.055     # meme names: calls carry the premium
    seen = _rng("oi", tk, d.isoformat())
    liq = 6000 * min(4.0, max(0.25, math.log10((SAMPLE_QUOTES.get(tk) or {}).get("avg_vol_30d", 1e7)) - 6.2))
    hot = _hot_strikes(tk) if d in exps[:3] else {}
    calls, puts = [], []
    for i in range(mid - half, mid + half + 1):
        k = round(i * step, 2)
        if k <= 0:
            continue
        m = max(-3.5, min(3.5, math.log(k / fwd) / sd))
        iv = atm * max(0.55, 1 + tilt * m + 0.016 * m * m)
        rnd = 2.6 if abs(k / (step * 10) - round(k / (step * 10))) < 1e-6 else 1.5 if abs(k / (step * 5) - round(k / (step * 5))) < 1e-6 else 1
        for kind, rows, lean in (("call", calls, 0.8), ("put", puts, -0.8)):
            px = lab.bs_price(kind, spot, k, t, r, iv, q)
            tick = 0.01 if px < 3 else 0.05
            half_sp = max(tick / 2, px * seen.uniform(0.006, 0.02))
            bid = max(0.0, math.floor((px - half_sp) / tick) * tick)
            ask = max(tick, math.ceil((px + half_sp) / tick) * tick)
            oi = int(liq * rnd * math.exp(-0.5 * (m - lean) ** 2) * seen.uniform(0.4, 1.4) / (1 + t * 2))
            vol = int(oi * seen.uniform(0.04, 0.5))
            if hot.get((kind, i - mid)):
                vol = int(max(700, oi) * hot[(kind, i - mid)])
            rows.append({"strike": k, "bid": round(bid, 2), "ask": round(ask, 2), "lastPrice": round(px, 2),
                         "volume": vol, "openInterest": oi, "impliedVolatility": round(iv, 4)})
    return {"optionChain": {"result": [{"underlyingSymbol": tk, "expirationDates": sorted(stamps),
                                        "quote": {"regularMarketPrice": spot},
                                        "options": [{"expirationDate": ts, "calls": calls, "puts": puts}]}]}}


def _hot_strikes(tk: str) -> dict[tuple[str, int], float]:
    from .demo_v2 import FLOWS
    f = FLOWS.get(tk)
    if not f:
        return {}
    if f["flow_skew"] > 0:
        return {("call", 2): 4.2, ("call", 4): 6.1}
    return {("put", -2): 4.8, ("put", -4): 3.6}


def iv_history(tk: str, iv30: float | None, n: int = 64) -> list[dict]:
    """A made-up run of daily IV readings, so the rank panel shows what it will look like."""
    if not iv30:
        return []
    r, x, xs = _rng("ivh", tk), 0.0, []
    for _ in range(n):
        x = 0.93 * x + r.gauss(0, 0.045)
        xs.append(x)
    d, days = date.today(), []
    while len(days) < n:
        d = mc.prev_trading_day(d)
        days.append(d.isoformat())
    return [{"day": day, "iv30": round(iv30 * math.exp(v - xs[-1]), 2), "hv30": None}
            for day, v in zip(reversed(days), xs)]


# ---------------------------------------------------------------- insiders ---
_FIRST = ["Avery", "Blake", "Casey", "Devon", "Ellis", "Frankie", "Harper", "Jamie", "Kendall", "Logan", "Morgan",
          "Parker", "Quinn", "Reese", "Rowan", "Skyler", "Taylor", "Emerson"]
_LAST = ["Sample", "Mockup", "Placeholder", "Testcase", "Fixture", "Stand-In", "Prototype", "Dummy", "Notional",
         "Pretend", "Specimen", "Drysdale-Demo"]
_ROLES = ["CEO", "CFO", "Director", "COO", "Director", "10% Owner"]
# how each demo company's insiders behave: (cluster of recent buyers, buys over 2 years, sells, share of sells on a plan)
_INSIDER_STYLE = {"SOFI": (3, 9, 1, 0), "AMD": (2, 6, 3, .6), "GME": (3, 7, 0, 0), "NVDA": (0, 0, 16, .9),
                  "PLTR": (0, 1, 14, .7), "TSLA": (0, 2, 7, .3), "MSFT": (0, 1, 7, .8), "AAPL": (0, 0, 8, .9),
                  "GOOGL": (0, 1, 6, .7), "KO": (0, 4, 3, .3), "PEP": (2, 5, 1, 0), "AMC": (0, 1, 5, .1),
                  "SNDL": (2, 4, 0, 0), "NKE": (2, 5, 2, .5), "JPM": (0, 2, 4, .5), "MU": (0, 1, 6, .8)}


def _close_on(tk: str, d: date) -> float | None:
    from ..engine import bars
    b = [x for x in bars.demo_bars(tk, "2y") if x["t"] <= d.isoformat()]
    return b[-1]["c"] if b else None


@lru_cache(maxsize=4)
def _insiders(day: str) -> tuple[dict, ...]:
    from .demo_v2 import INSIDERS
    today, out = date.fromisoformat(day), [dict(t, disclosed=t["date"]) for t in INSIDERS]
    for tk, (cluster, buys, sells, plan) in _INSIDER_STYLE.items():
        r = _rng("ins", tk)
        firsts, lasts = r.sample(_FIRST, 6), r.sample(_LAST, 6)
        staff = [{"who": f"{f} {ln} (demo)", "role": role, "held": r.randint(20, 400) * 1000}
                 for f, ln, role in zip(firsts, lasts, _ROLES)]
        plan_for = [(r.randint(4, 24), staff[i], "buy") for i in range(cluster)]
        plan_for += [(r.randint(60, 700), r.choice(staff[:5]), "buy") for _ in range(buys)]
        plan_for += [(r.randint(5, 700), r.choice(staff[:3] if plan > .5 else staff), "sell") for _ in range(sells)]
        for ago, p, side in sorted(plan_for, key=lambda x: -x[0]):
            d = _snap(today - timedelta(days=ago))
            px = _close_on(tk, d)
            if not px:
                continue
            usd = 10 ** (r.uniform(4.5, 6.2) if side == "buy" else r.uniform(5.0, 7.0))
            sh = max(10, int(min(usd / px, p["held"] * 0.45 if side == "sell" else 1e9)))
            before, p["held"] = p["held"], p["held"] + (sh if side == "buy" else -sh)
            on_plan = side == "sell" and r.random() < plan
            out.append({"ticker": tk, "who": p["who"], "role": p["role"], "side": side, "shares": sh,
                        "price": round(px, 2), "amount_usd": round(sh * px, 2), "date": d.isoformat(),
                        "disclosed": mc.next_trading_day(d).isoformat(), "source": "sec", "owned_after": p["held"],
                        "stake_change_pct": round((1 if side == "buy" else -1) * sh / before * 100, 2),
                        "new_position": False, "ownership": "direct", "plan_10b5_1": on_plan if side == "sell" else False,
                        "with_exercise": side == "sell" and not on_plan and r.random() < 0.4})
    return tuple(out)


def insiders() -> list[dict]:
    return [dict(t) for t in _insiders(date.today().isoformat())]


# ---------------------------------------------------------------- congress ---
_MEMBERS = [("Rep. Example", "House", 14), ("Sen. Sample", "Senate", 11), ("Rep. Placeholder", "House", 22),
            ("Sen. Mockup", "Senate", 9), ("Rep. Testcase", "House", 17), ("Rep. Fixture", "House", 7),
            ("Sen. Notional", "Senate", 13), ("Rep. Specimen", "House", 2), ("Rep. Pretend", "House", 10)]
_RANGES = [("$1,001 - $15,000", 8000.5, 60), ("$15,001 - $50,000", 32500.5, 25), ("$50,001 - $100,000", 75000.5, 8),
           ("$100,001 - $250,000", 175000.5, 5), ("$250,001 - $500,000", 375000.5, 2)]


@lru_cache(maxsize=4)
def _congress(day: str) -> tuple[dict, ...]:
    today = date.fromisoformat(day)
    from .demo_v2 import CONGRESS
    out = [dict(t, disclosed=(today - timedelta(days=2)).isoformat()) for t in CONGRESS]
    pool = ["NVDA", "MSFT", "AAPL", "GOOGL", "AMD", "TSLA", "PLTR", "KO", "PEP", "SOFI", "JPM", "UNH", "NKE", "ORCL", "MU"]
    for who, chamber, n in _MEMBERS:
        r = _rng("cong", who)
        likes = r.sample(pool, 6)
        for _ in range(n):
            ago = r.randint(8, 560)
            d = _snap(today - timedelta(days=ago))
            lag = r.randint(9, 44) if r.random() < 0.88 else r.randint(47, 130)
            filed = _snap(d + timedelta(days=lag))
            if filed > today:
                continue
            label, usd, _w = r.choices(_RANGES, weights=[x[2] for x in _RANGES])[0]
            out.append({"ticker": r.choice(likes), "who": f"{who} (demo)", "role": chamber,
                        "side": "buy" if r.random() < 0.6 else "sell", "amount": label, "amount_usd": usd,
                        "date": d.isoformat(), "disclosed": filed.isoformat(), "trade_date_known": True,
                        "source": "congress"})
    return tuple(out)


def congress() -> list[dict]:
    return [dict(t) for t in _congress(date.today().isoformat())]


# made-up analyst reads for names demo_v2.FUNDAMENTALS doesn't cover
ANALYSTS = {"AMD": ("buy", 1.18), "PLTR": ("hold", 0.86), "TSLA": ("hold", 0.94), "MSFT": ("strong_buy", 1.14),
            "AAPL": ("buy", 1.07), "GOOGL": ("buy", 1.12), "KO": ("buy", 1.08), "PEP": ("hold", 1.05),
            "SNDL": ("hold", 1.10), "NKE": ("buy", 1.15), "JPM": ("hold", 1.02), "MU": ("strong_buy", 1.22)}
