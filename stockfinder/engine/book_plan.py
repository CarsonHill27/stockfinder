"""Long-range maths for the Long-term page: a Monte Carlo projection, what fund
fees cost over time, and losses that could be harvested for tax.

The projection shows a spread of outcomes under stated assumptions. It's not a
forecast, and the assumptions matter more than the simulation does.
"""
from __future__ import annotations

import math
import random
from datetime import timedelta
from typing import Any, Callable

from .. import db
from . import book, investing, risk
from .book import BookError, _r

PATHS = 1500
BLOCK = 6                               # months per bootstrap block, so bad stretches stay together
SEED = 20261221
LIMITS = {"start": (0, 1e10), "monthly": (0, 1e7), "years": (1, 50), "growth": (-10, 20), "vol": (0, 60),
          "inflation": (0, 15), "raise_pct": (0, 20), "fee": (0, 5), "goal": (0, 1e11)}
MIN_LOSS = 25.0


def monthly_history(quote_fn: Callable | None, demo: bool) -> dict | None:
    """Monthly log returns of the core holdings' current mix (SPY when there are none)."""
    lots = investing._lot_rows()
    price = investing._memo(quote_fn or investing.quote_fn_for_app())
    values: dict[str, float] = {}
    for x in lots:
        values[x["ticker"]] = values.get(x["ticker"], 0.0) + x["remaining"] * (price(x["ticker"]) or x["price"])
    hist = book.history(values or ["SPY"], demo)
    full = {t: v for t, v in values.items() if (hist["close"].get(t) or [None])[0]}
    if not full or sum(full.values()) < 0.8 * sum(values.values()):
        full = {"SPY": 1.0}
    if not (hist["close"].get("SPY") or list(full) != ["SPY"]):
        return None
    ends: dict[str, int] = {}
    for i, d in enumerate(hist["grid"]):
        if all(hist["close"][t][i] for t in full):
            ends[d[:7]] = i
    idx = list(ends.values())[:-1]      # the current month isn't finished
    if len(idx) < 37:
        return None
    total = sum(full.values())
    out = [math.log(sum(v / total * hist["close"][t][b] / hist["close"][t][a] for t, v in full.items()))
           for a, b in zip(idx, idx[1:])]
    return {"returns": out, "mix": sorted(full, key=lambda t: -full[t]), "from": hist["grid"][idx[0]][:7],
            "to": hist["grid"][idx[-1]][:7]}


def simulate(start: float, monthly: float, years: int, growth: float = 7.0, vol: float = 16.0, inflation: float = 2.5,
             real: bool = False, raise_pct: float = 0.0, fee: float = 0.0, goal: float = 0.0,
             history: list[float] | None = None, paths: int = PATHS, seed: int = SEED) -> dict:
    """Percentile fan of future balances.

    `growth` is the yearly rate the middle path compounds at, before fees.
    Monthly returns are lognormal, or, given `history`, six-month blocks of real
    months shifted so they average the same growth. Each path is stored as what
    $1 today becomes and what $1 a month becomes, which makes the balance linear
    in both and lets the contribution needed for a goal be solved exactly."""
    rng = random.Random(seed)
    mu = (math.log(1 + growth / 100) + math.log(1 - fee / 100)) / 12
    sd = vol / 100 / math.sqrt(12)
    if history:
        m = sum(history) / len(history)
        shifted = [x - m + mu for x in history]
    n = years * 12
    at: list[list[tuple[float, float]]] = [[] for _ in range(years)]
    dds = []
    gauss, exp = rng.gauss, math.exp
    for _ in range(paths):
        if history:
            seq: list[float] = []
            while len(seq) < n:
                k = rng.randrange(len(shifted))
                seq.extend(shifted[(k + j) % len(shifted)] for j in range(BLOCK))
        else:
            seq = [gauss(mu, sd) for _ in range(n)]
        a, b, peak, dd, put = 1.0, 0.0, 1.0, 0.0, 1.0
        for i in range(n):
            f = exp(seq[i])
            a *= f
            b = b * f + put
            if a > peak:
                peak = a
            elif a / peak - 1 < dd:
                dd = a / peak - 1
            if i % 12 == 11:
                at[i // 12].append((a, b))
                put *= 1 + raise_pct / 100
        dds.append(dd)

    def defl(y: int) -> float:
        return (1 + inflation / 100) ** y if real else 1.0
    fan = {k: [_r(start)] for k in ("p5", "p25", "p50", "p75", "p95")}
    put_in, contributed, hit = [_r(start)], start, []
    paid_real = start
    for y in range(1, years + 1):
        d = defl(y)
        yearly = 12 * monthly * (1 + raise_pct / 100) ** (y - 1)
        contributed += yearly
        paid_real += yearly / ((defl(y) + defl(y - 1)) / 2)
        put_in.append(_r(paid_real if real else contributed))
        w = [(start * a + monthly * b) / d for a, b in at[y - 1]]
        for k, q in (("p5", .05), ("p25", .25), ("p50", .5), ("p75", .75), ("p95", .95)):
            fan[k].append(_r(book.quantile(w, q)))
        hit.append(_r(sum(x >= goal for x in w) / paths * 100, 1) if goal > 0 else None)
    final = [(start * a + monthly * b) / defl(years) for a, b in at[-1]]
    out: dict[str, Any] = {"years": years, "fan": fan, "put_in": put_in, "paths": paths,
                           "below_put_in": _r(sum(x < put_in[-1] for x in final) / paths * 100, 1),
                           "typical_drawdown": _r(book.quantile(dds, .5) * 100, 0),
                           "bad_drawdown": _r(book.quantile(dds, .05) * 100, 0), "goal": None}
    if goal > 0:
        p = sum(x >= goal for x in final) / paths
        g = goal * defl(years)
        need = [max(0.0, (g - start * a) / b) for a, b in at[-1]]
        out["goal"] = {"amount": _r(goal), "prob": _r(p * 100, 1), "by_year": hit,
                       "margin": _r(1.96 * math.sqrt(p * (1 - p) / paths) * 100, 1),
                       "monthly_50": _r(book.quantile(need, .5), 0), "monthly_80": _r(book.quantile(need, .8), 0)}
    return out


def projection(p: dict, method: str = "lognormal", real: bool = False, quote_fn: Callable | None = None) -> dict:
    if method not in ("lognormal", "bootstrap"):
        raise BookError("Method should be lognormal or bootstrap.")
    clean = {}
    for k, (lo, hi) in LIMITS.items():
        v = p.get(k)
        if v is None:
            continue
        if not lo <= v <= hi:
            raise BookError(f"{k.replace('_pct', '').capitalize()} should be between {lo:g} and {hi:,.0f}.")
        clean[k] = v
    years = int(clean.pop("years", 25))
    start, monthly = clean.pop("start", 0.0), clean.pop("monthly", 0.0)
    if start + monthly <= 0:
        raise BookError("Enter a starting balance or a monthly contribution.")
    demo = risk._demo()
    hist = None
    if method == "bootstrap":
        hist = monthly_history(quote_fn, demo)
        if not hist:
            raise BookError("Resampling needs three years of monthly prices, and they aren't available right now. "
                            "Switch to the assumed spread.")
    key = ("mc", method, real, years, start, monthly, tuple(sorted(clean.items())),
           tuple(hist["returns"]) if hist else None)
    out = book._memo(key, 3600, lambda: simulate(start, monthly, years, real=real,
                                                 history=hist["returns"] if hist else None, **clean))
    info = None
    if hist:
        sd = book._sd(hist["returns"]) or 0
        info = {"months": len(hist["returns"]), "from": hist["from"], "to": hist["to"], "mix": hist["mix"][:6],
                "vol": _r(sd * math.sqrt(12) * 100, 1)}
    return {**out, "method": method, "real": real, "demo": demo, "history": info}


def fee_drag(start: float, monthly: float, years: int, growth: float, fee_a: float, fee_b: float) -> dict:
    """The same savings plan under two yearly fund fees."""
    if not 1 <= years <= 60 or not -10 <= growth <= 20:
        raise BookError("Use 1 to 60 years and a return between -10% and 20%.")
    if not (0 <= fee_a <= 5 and 0 <= fee_b <= 5):
        raise BookError("Fees should be between 0% and 5% a year.")
    if start < 0 or monthly < 0 or start + monthly <= 0 or start > 1e10 or monthly > 1e7:
        raise BookError("Enter a starting balance or a monthly contribution.")

    def run(fee: float) -> list[float]:
        g = ((1 + growth / 100) * (1 - fee / 100)) ** (1 / 12)
        v, out = start, [start]
        for m in range(1, years * 12 + 1):
            v = v * g + monthly
            if m % 12 == 0:
                out.append(v)
        return out
    none, a, b = run(0.0), run(fee_a), run(fee_b)
    lo, hi = (a, b) if a[-1] >= b[-1] else (b, a)
    return {"years": years, "a": [_r(x) for x in a], "b": [_r(x) for x in b], "none": [_r(x) for x in none],
            "gap": _r(lo[-1] - hi[-1]), "gap_pct": _r((lo[-1] - hi[-1]) / lo[-1] * 100, 1) if lo[-1] else None,
            "cost_a": _r(none[-1] - a[-1]), "cost_b": _r(none[-1] - b[-1])}


def _recent_buys(tk: str, since: str) -> list[dict]:
    """Share increases seen in linked accounts since a date."""
    try:
        with db.get_conn() as conn:
            return [dict(r) for r in conn.execute(
                """SELECT detected_at, account, shares_delta FROM broker_events WHERE ticker=? AND demo=0
                   AND kind IN ('buy','increase') AND detected_at>=? ORDER BY detected_at DESC""", (tk, since))]
    except Exception:                   # no broker linked yet
        return []


def harvest(rate_short: float = 24.0, rate_long: float = 15.0, quote_fn: Callable | None = None) -> dict:
    """Taxable positions sitting at a loss, with anything that could make it a wash sale."""
    if not (0 <= rate_short <= 60 and 0 <= rate_long <= 60):
        raise BookError("Tax rates should be between 0% and 60%.")
    today = investing._today()
    since = today - timedelta(days=investing.WASH_DAYS)
    qf = quote_fn or investing.quote_fn_for_app()
    inv = investing._book(qf, today)
    bk = book.load(quote_fn)
    kinds = book._account_kinds()
    items, sheltered = [], 0
    for lot in inv["lots"]:
        if lot["gain"] is None or lot["gain"] > -MIN_LOSS:
            continue
        if lot["tax_advantaged"]:
            sheltered += 1
            continue
        items.append({"where": "Long-term lots", "account": lot["account_label"], "ticker": lot["ticker"], "loss": lot["gain"],
                      "loss_pct": lot["gain_pct"], "term": lot["term"], "date": lot["date"], "days_to_long": lot["days_to_long"],
                      "lot": lot["id"], "row": None})
    for h in bk["rows"]:
        if h["unrealized"] > -MIN_LOSS or not h["cost_basis"]:
            continue
        kind = kinds.get(h["id"])
        if kind in investing.TAX_ADVANTAGED:
            sheltered += 1
            continue
        d = book._parse_day(h.get("bought_at"))
        ltd = investing.long_term_date(d) if d else None
        items.append({"where": "Sample book" if bk["sample"] else "Portfolio", "account": h.get("notes") or "",
                      "ticker": h["ticker"], "loss": h["unrealized"], "loss_pct": h["unrealized_pct"],
                      "term": None if not ltd else "long" if today >= ltd else "short", "date": d.isoformat() if d else None,
                      "days_to_long": max(0, (ltd - today).days) if ltd else None, "lot": None, "row": h["id"]})
    s = investing.settings()
    upcoming = {}
    if s["dca_amount"]:
        nxt = [d for d in investing.contribution_dates(s["dca_frequency"], 6, s["dca_start"], today)
               if d <= today + timedelta(days=investing.WASH_DAYS)]
        if nxt:
            upcoming = {t["ticker"]: nxt[0].isoformat() for t in s["targets"] if t["pct"] > 0}
    for it in items:
        flags = []
        w = investing.wash_sale_check(it["ticker"], today, "taxable", [it["lot"]] if it["lot"] else [])
        if w:
            m = w["matches"][0]
            flags.append(f"Bought {m['date']} in your {m['account_label']}, inside the 30-day window.")
        for h in bk["rows"]:
            d = book._parse_day(h.get("bought_at"))
            if h["ticker"] == it["ticker"] and h["id"] != it["row"] and d and since <= d <= today:
                flags.append(f"Another {it['ticker']} position was bought {d.isoformat()}.")
        ev = _recent_buys(it["ticker"], since.isoformat())
        if ev:
            flags.append(f"Shares were added on {ev[0]['detected_at'][:10]} in {ev[0]['account'] or 'a linked account'}.")
        if it["ticker"] in upcoming:
            flags.append(f"Your paycheck plan may buy it on {upcoming[it['ticker']]}.")
        it["flags"] = flags
        # an unknown date gets the lower rate, so the figure isn't flattering
        it["value"] = _r(-it["loss"] * (rate_short if it["term"] == "short" else rate_long) / 100)
        it.pop("lot"), it.pop("row")
    items.sort(key=lambda x: x["loss"])
    clean = [x for x in items if not x["flags"]]
    return {"demo": risk._demo(), "sample": bk["sample"], "rows": items, "sheltered": sheltered,
            "rates": {"short": rate_short, "long": rate_long}, "total_loss": _r(sum(x["loss"] for x in items)),
            "clear_loss": _r(sum(x["loss"] for x in clean)), "value": _r(sum(x["value"] for x in clean)),
            "rebuy_after": (today + timedelta(days=investing.WASH_DAYS + 1)).isoformat(), "min_loss": MIN_LOSS}
