"""Programmable alert rules: "tell me when X (and Y) happens on Z".

A rule is a scope (one ticker, the watchlist, a watchlist group, holdings, the
last scan), a list of conditions joined by all/any, and firing settings
(cooldown, repeat mode, expiry, severity, push). One evaluator, `step`, drives
everything: live checks after each scan and every few minutes while the market
is open, "is it true right now?", and the backtest, which replays daily bars
through the same code so the two can't disagree about what a rule means.

How it treats the awkward cases:

* Every condition answers True, False or None (no data). None never counts as a
  change, so a feed that drops out and comes back doesn't fire anything.
* "Crosses" compares which side of the line we last saw with the side now. The
  last side is stored per rule and ticker, so it survives restarts, and the very
  first look only records it. After a cross the condition stays true for the
  rest of that trading day while price holds the new side, so "crosses above
  the 50-day AND volume over 1.5x" works live the way it does on daily bars.
* A rule fires when it *becomes* true, not on every check while it is true
  (unless it's set to keep reminding).
"""
from __future__ import annotations

import bisect
import json
import math
import re
import statistics
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from .. import db
from . import bars as bars_engine
from . import market_calendar as mc
from . import ta

MAX_CONDS = 8
MAX_RULES = 100
TICK_CAP = 40               # tickers re-priced by one 5-minute check
PROBE_CAP = 40              # tickers in "true right now"
BACKTEST_CAP = 25
SCAN_MAX_AGE = timedelta(hours=72)      # older scan data counts as missing (covers a weekend)
STALE_MEMORY = timedelta(days=10)       # a "last side" older than this is forgotten, not compared
SEVERITIES = ("low", "medium", "high")
REPEATS = ("rearm", "once", "while_true")
SCOPES = ("ticker", "watchlist", "group", "holdings", "scan")
RATINGS = ["Avoid", "Neutral", "Watch", "Buy", "Strong Buy"]
_TK = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,9}$")
_run_lock = threading.Lock()


class RuleError(ValueError):
    """Bad input; the message is shown to the user."""


def _demo_mode() -> bool:
    try:
        from stockfinder import server
        return bool(server.DEMO_MODE)
    except Exception:
        return False


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _dt(s: Any) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _num(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def _usd(x: float) -> str:
    return f"${x:,.2f}" if abs(x) >= 1 or x == 0 else f"${x:.4f}"


def _g(x: float) -> str:
    return f"{x:g}"


def clean_ticker(v: Any) -> str:
    tk = str(v or "").strip().upper().lstrip("$")
    if not _TK.match(tk):
        raise RuleError("Enter a valid ticker, like NVDA or BRK-B.")
    return tk


# ==================================================================== data ==
class Tape:
    """One ticker's bars plus the indicators a rule asks for, each computed once.
    Every series value at bar i uses bars up to i only, which is what makes the
    same object safe for both the live check and the backtest."""

    def __init__(self, bars: list[dict], spy: list[dict] | None = None):
        self.bars = bars
        self.c = [b["c"] for b in bars]
        self.t = [b["t"] for b in bars]
        self._spy_t = [b["t"] for b in spy or []]
        self._spy_c = [b["c"] for b in spy or []]
        self._memo: dict[Any, Any] = {}

    def _get(self, key: Any, fn: Callable[[], Any]) -> Any:
        if key not in self._memo:
            self._memo[key] = fn()
        return self._memo[key]

    def ma(self, kind: str, n: int) -> list:
        return self._get((kind, n), lambda: (ta.ema if kind == "ema" else ta.sma)(self.c, n))

    def rsi(self) -> list:
        return self._get("rsi", lambda: ta.rsi(self.c))

    def macd_hist(self) -> list:
        return self._get("macd", lambda: ta.macd(self.c)[2])

    def widths(self) -> list:
        def go():
            lo, mid, hi = ta.bollinger(self.c)
            return [(u - d) / m if d is not None and m and u is not None else None for d, m, u in zip(lo, mid, hi)]
        return self._get("bbw", go)

    def spy_at(self, day: str) -> float | None:
        """SPY's last close on or before `day`."""
        i = bisect.bisect_right(self._spy_t, day) - 1
        return self._spy_c[i] if i >= 0 else None


@dataclass
class Facts:
    """Everything known about one ticker at one moment: bar `i` of its tape, plus
    (live only) its scan row, next earnings date and watchlist entry."""
    ticker: str
    tape: Tape
    i: int
    row: dict | None = None
    scan_key: Any = None
    earnings: dict[str, str] | None = None
    watch: dict | None = None
    price_only: float | None = None        # quote without bars
    day_only: float | None = None

    @property
    def day(self) -> str:
        return self.tape.t[self.i] if 0 <= self.i < len(self.tape.t) else _today_et().isoformat()

    def price(self) -> float | None:
        return self.tape.c[self.i] if 0 <= self.i < len(self.tape.c) else self.price_only

    def pct(self, n: int) -> float | None:
        c, i = self.tape.c, self.i
        if n == 1 and self.day_only is not None and i == len(c) - 1:
            return self.day_only            # the quote's own figure, the one every page shows
        if i < 0 or not c:
            return self.day_only if n == 1 else None
        # rounded, so a move of exactly 20% isn't 19.999999999999996
        return round((c[i] / c[i - n] - 1) * 100, 9) if i >= n and c[i - n] else None

    def field(self, k: str) -> float | None:
        return _num((self.row or {}).get(k))


# ============================================================== conditions ==
@dataclass
class Cond:
    label: str
    group: str                                    # price / technicals / signals / events
    fields: list[dict]
    fn: Callable[[dict, Facts, dict], tuple[bool | None, str]]
    say: Callable[[dict], str]
    testable: bool = True
    edge: bool = False                            # an event (compares with the last reading) rather than a level
    help: str = ""
    news: str = ""                                # "day" / "scan": a true reading belongs to that day or scan, so the next one is a new event


def _f(key: str, label: str, default: float, lo: float, hi: float, unit: str = "", integer: bool = False) -> dict:
    return {"k": key, "label": label, "type": "int" if integer else "num", "default": default,
            "min": lo, "max": hi, "unit": unit}


def _pick(key: str, options: list[tuple[str, str]]) -> dict:
    return {"k": key, "label": "", "type": "pick", "default": options[0][0],
            "options": [{"v": v, "label": lb} for v, lb in options]}


_AB = _pick("dir", [("above", "above"), ("below", "below")])
_MA = _pick("ma", [("sma", "simple (SMA)"), ("ema", "exponential (EMA)")])


def _crossed(mem: dict, diff: float | None, f: Facts, want_up: bool, band: float = 0.0) -> bool | None:
    """Edge detection on the sign of `diff`. `mem["s"]` is the last side seen.
    Sitting exactly on the line (or inside `band`) keeps the previous side."""
    if diff is None:
        return None
    side = 1 if diff > band else -1 if diff < -band else 0
    last = mem.get("s")
    if last is None:
        mem["s"] = side
    elif side and side != last:
        mem.update(s=side, on=f.day)
    return mem.get("on") is not None and mem["on"] == f.day and mem["s"] == (1 if want_up else -1)


def _changed(mem: dict, value: Any, f: Facts) -> tuple[Any, Any] | None:
    """(previous, current) value between two scans, or None before there are two."""
    if value is None or f.scan_key is None:
        return None
    if mem.get("k") != f.scan_key:
        if "v" in mem:
            mem["p"] = mem["v"]
        mem.update(k=f.scan_key, v=value)
    return (mem["p"], mem["v"]) if "p" in mem else None


def _cmp(x: float | None, p: dict, key: str) -> bool | None:
    if x is None:
        return None
    return x > p[key] if p["dir"] == "above" else x < p[key]


def _c_price_level(p, f, mem):
    x = f.price()
    return _cmp(x, p, "level"), "no price" if x is None else f"price {_usd(x)}"


def _c_price_cross(p, f, mem):
    x = f.price()
    return (_crossed(mem, None if x is None else x - p["level"], f, p["dir"] == "above"),
            "no price" if x is None else f"price {_usd(x)} vs {_usd(p['level'])}")


def _move_ok(x: float | None, p: dict) -> bool | None:
    if x is None:
        return None
    return x >= p["pct"] if p["way"] == "up" else x <= -p["pct"] if p["way"] == "down" else abs(x) >= p["pct"]


def _c_day_move(p, f, mem):
    x = f.pct(1)
    return _move_ok(x, p), "no day change" if x is None else f"{x:+.1f}% today"


def _c_move_n(p, f, mem):
    x = f.pct(p["days"])
    return _move_ok(x, p), f"not {p['days']} days of history" if x is None else f"{x:+.1f}% over {p['days']} days"


def _c_gap(p, f, mem):
    b, i = f.tape.bars, f.i
    if i < 1 or not b[i - 1]["c"]:
        return None, "no open yet"
    x = round((b[i]["o"] / b[i - 1]["c"] - 1) * 100, 9)
    return _move_ok(x, p), f"opened {x:+.1f}% from the prior close"


def _c_streak(p, f, mem):
    c, n = f.tape.c, 0
    if f.i < p["days"]:
        return None, "not enough history"
    sign = 1 if p["way"] == "up" else -1
    while n < f.i and (c[f.i - n] - c[f.i - n - 1]) * sign > 0:
        n += 1
    return n >= p["days"], f"{n} {p['way']} day{'' if n == 1 else 's'} in a row"


def _c_ma_side(p, f, mem):
    m, x = _at(f.tape.ma(p["ma"], p["n"]), f.i), f.price()
    nm = f"{p['n']}-day {p['ma'].upper()}"
    if m is None or x is None:
        return None, f"not enough history for the {nm}"
    return (x > m if p["dir"] == "above" else x < m), f"{(x / m - 1) * 100:+.1f}% from its {nm} ({_usd(m)})"


def _c_ma_cross(p, f, mem):
    m, x = _at(f.tape.ma(p["ma"], p["n"]), f.i), f.price()
    nm = f"{p['n']}-day {p['ma'].upper()}"
    if m is None or x is None:
        return None, f"not enough history for the {nm}"
    return _crossed(mem, x - m, f, p["dir"] == "above"), f"price {_usd(x)} vs {nm} {_usd(m)}"


def _c_rsi(p, f, mem):
    x = _at(f.tape.rsi(), f.i)
    return _cmp(x, p, "level"), "not enough history for RSI" if x is None else f"RSI {x:.0f}"


def _c_rsi_cross(p, f, mem):
    x = _at(f.tape.rsi(), f.i)
    return (_crossed(mem, None if x is None else x - p["level"], f, p["dir"] == "above"),
            "not enough history for RSI" if x is None else f"RSI {x:.0f} vs {_g(p['level'])}")


def _c_golden(p, f, mem):
    a, b = _at(f.tape.ma("sma", 50), f.i), _at(f.tape.ma("sma", 200), f.i)
    if a is None or b is None:
        return None, "needs 200 days of history"
    return _crossed(mem, a - b, f, p["kind"] == "golden"), f"50-day {_usd(a)} vs 200-day {_usd(b)}"


def _c_macd(p, f, mem):
    h = _at(f.tape.macd_hist(), f.i)
    if h is None:
        return None, "not enough history for MACD"
    return _crossed(mem, h, f, p["kind"] == "bull"), f"MACD {'above' if h > 0 else 'below'} its signal line"


def _c_squeeze(p, f, mem):
    w = [x for x in f.tape.widths()[max(0, f.i - 119):f.i + 1] if x is not None]
    if f.i < 0 or len(w) < 60:
        return None, "needs 80 days of history"
    rank = sum(x < w[-1] for x in w) / len(w) * 100
    return rank <= 10, f"Bollinger bands tighter than on {100 - rank:.0f}% of the last {len(w)} days"


def _c_vol(p, f, mem):
    b, i = f.tape.bars, f.i
    base = sum(x.get("v") or 0 for x in b[i - 20:i]) / 20 if i >= 20 else 0
    if not base:
        return None, "no volume history"
    x = (b[i].get("v") or 0) / base
    return x >= p["x"], f"volume {x:.1f}x its 20-day average"


def _c_from_high(p, f, mem):
    if f.i < 30:
        return None, "not enough history"
    hi = max(b["h"] for b in f.tape.bars[max(0, f.i - 251):f.i + 1])
    x = round((f.tape.c[f.i] / hi - 1) * 100, 9)
    return (x >= -p["pct"] if p["op"] == "within" else x <= -p["pct"]), f"{abs(x):.1f}% below its 52-week high"


def _c_new_high(p, f, mem):
    n, i = p["days"], f.i
    if i < n:
        return None, f"not {n} days of history"
    past, x = f.tape.bars[i - n:i], f.tape.c[i]
    ref = max(b["h"] for b in past) if p["kind"] == "high" else min(b["l"] for b in past)
    return (x > ref if p["kind"] == "high" else x < ref), f"price {_usd(x)} vs prior {n}-day {p['kind']} {_usd(ref)}"


def _c_rs(p, f, mem):
    n, x = p["days"], f.pct(p["days"])
    a = f.tape.spy_at(f.day) if x is not None else None
    b = f.tape.spy_at(f.tape.t[f.i - n]) if x is not None else None
    if x is None or not a or not b:
        return None, "no SPY comparison"
    d = x - (a / b - 1) * 100
    return (d >= p["pts"] if p["op"] == "ahead" else d <= -p["pts"]), f"{d:+.1f} pts vs SPY over {n} days"


def _c_score(p, f, mem):
    x = f.field("score")
    return _cmp(x, p, "level"), "not in the last scan" if x is None else f"signal score {x:.0f}"


def _c_score_cross(p, f, mem):
    x = f.field("score")
    return (_crossed(mem, None if x is None else x - p["level"], f, p["dir"] == "above"),
            "not in the last scan" if x is None else f"signal score {x:.0f} vs {_g(p['level'])}")


def _c_rating(p, f, mem):
    r = (f.row or {}).get("rating")
    ch = _changed(mem, r if r in RATINGS else None, f)
    if ch is None:
        return None, f"rated {r}, no earlier scan to compare" if r else "not in the last scan"
    a, b = RATINGS.index(ch[0]), RATINGS.index(ch[1])
    ok = b > a if p["way"] == "up" else b < a if p["way"] == "down" else a != b
    return ok, f"rating {ch[0]} to {ch[1]}" if a != b else f"still rated {ch[1]}"


def _c_mentions(p, f, mem):
    now = f.field("velocity_mentions" if "velocity_mentions" in (f.row or {}) else "mentions")
    was = f.field("prior_mentions")
    if now is None or not was:
        return None, "no earlier mention count"
    return now >= p["min"] and now >= p["x"] * was, f"{now:.0f} mentions vs {was:.0f} before ({now / was:.1f}x)"


def _c_sentiment(p, f, mem):
    x = f.field("social_sentiment")
    n = f.field("social_count" if "social_count" in (f.row or {}) else "mentions")
    if x is None or (n or 0) < 3:
        return None, "fewer than 3 posts to read"
    return _crossed(mem, x, f, p["way"] == "up", band=0.1), f"sentiment {x:+.2f} across {n:.0f} mentions"


def _c_investor(p, f, mem):
    x = f.field("quality_score")
    return _cmp(x, p, "level"), "no investor score" if x is None else f"investor score {x:.0f}"


def _c_smart(p, f, mem):
    x = f.field("smart_money")
    ch = _changed(mem, x, f)
    if ch is None:
        return None, "not in the last scan" if x is None else f"smart money {x:+.2f}, no earlier scan to compare"
    d = ch[1] - ch[0]
    return (d >= p["by"] if p["way"] == "up" else d <= -p["by"]), f"smart money {ch[0]:+.2f} to {ch[1]:+.2f}"


def _c_earnings(p, f, mem):
    raw = (f.earnings or {}).get(f.ticker) or str((f.row or {}).get("earnings_date") or "")[:10]
    today = _today_et()
    try:
        d = (date.fromisoformat(raw) - today).days if raw else None
    except ValueError:
        d = None
    if d is None or d < 0:
        # the calendar covers 14 days, so a name it doesn't list isn't reporting soon
        return (False, "no report in the next 14 days") if f.earnings else (None, "no earnings calendar")
    return d <= p["days"], f"reports {'today' if d == 0 else 'tomorrow' if d == 1 else f'in {d} days'} ({raw})"


def _c_target(p, f, mem):
    tgt, x = _num((f.watch or {}).get("target_price")), f.price()
    if not tgt or x is None:
        return None, "no watchlist target set"
    d = (tgt / x - 1) * 100
    return abs(d) <= p["pct"], f"target {_usd(tgt)} is {d:+.1f}% from {_usd(x)}"


def _at(xs: list, i: int) -> Any:
    return xs[i] if 0 <= i < len(xs) else None


def _today_et() -> date:
    from .jobs import now_et
    return mc.to_et(now_et()).date()


_WAY3 = _pick("way", [("either", "up or down"), ("up", "up"), ("down", "down")])
_WAY2 = _pick("way", [("up", "up"), ("down", "down")])


def _way(p: dict) -> str:
    return {"up": "up", "down": "down", "either": "up or down"}[p["way"]]


CONDS: dict[str, Cond] = {
    "price_level": Cond("Price is above / below", "price", [_AB, _f("level", "price", 100, 0.0001, 1e6, "$")],
                        _c_price_level, lambda p: f"price is {p['dir']} {_usd(p['level'])}"),
    "price_cross": Cond("Price crosses a level", "price", [_AB, _f("level", "price", 100, 0.0001, 1e6, "$")],
                        _c_price_cross, lambda p: f"price crosses {p['dir']} {_usd(p['level'])}", edge=True),
    "day_move": Cond("Moves % today", "price", [_WAY3, _f("pct", "at least", 5, 0.1, 500, "%")],
                     _c_day_move, lambda p: f"it moves {_way(p)} {_g(p['pct'])}% or more in a day", news="day"),
    "move_n": Cond("Moves % over N days", "price",
                   [_WAY3, _f("pct", "at least", 15, 0.1, 1000, "%"), _f("days", "over", 10, 2, 250, "days", True)],
                   _c_move_n, lambda p: f"it moves {_way(p)} {_g(p['pct'])}% or more over {p['days']} trading days"),
    "gap": Cond("Gaps at the open", "price", [_WAY3, _f("pct", "at least", 4, 0.1, 500, "%")],
                _c_gap, lambda p: f"it opens {_way(p)} {_g(p['pct'])}% or more from the prior close", news="day"),
    "streak": Cond("Up / down days in a row", "price", [_WAY2, _f("days", "at least", 5, 2, 20, "days", True)],
                   _c_streak, lambda p: f"it closes {p['way']} {p['days']} or more days in a row"),
    "new_high": Cond("New N-day high / low", "price",
                     [_pick("kind", [("high", "high"), ("low", "low")]), _f("days", "of the last", 252, 5, 252, "days", True)],
                     _c_new_high, lambda p: ("price makes a new 52-week " if p["days"] == 252 else f"price makes a new {p['days']}-day ")
                     + p["kind"], help="Price beyond every intraday high (or low) of the N days before."),
    "from_high": Cond("Distance from 52-week high", "price",
                      [_pick("op", [("within", "within"), ("below", "more than")]), _f("pct", "", 5, 0.1, 99, "% of the high")],
                      _c_from_high, lambda p: f"price is {'within' if p['op'] == 'within' else 'more than'} {_g(p['pct'])}% "
                      + ("of" if p["op"] == "within" else "below") + " its 52-week high"),
    "ma_side": Cond("Above / below a moving average", "technicals", [_AB, _f("n", "of its", 200, 5, 200, "day", True), _MA],
                    _c_ma_side, lambda p: f"price is {p['dir']} its {p['n']}-day {p['ma'].upper()}"),
    "ma_cross": Cond("Crosses a moving average", "technicals", [_AB, _f("n", "of its", 50, 5, 200, "day", True), _MA],
                     _c_ma_cross, lambda p: f"price crosses {p['dir']} its {p['n']}-day {p['ma'].upper()}", edge=True),
    "rsi": Cond("RSI is above / below", "technicals", [_AB, _f("level", "level", 70, 1, 99)],
                _c_rsi, lambda p: f"RSI(14) is {p['dir']} {_g(p['level'])}"),
    "rsi_cross": Cond("RSI crosses a level", "technicals", [_AB, _f("level", "level", 30, 1, 99)],
                      _c_rsi_cross, lambda p: f"RSI(14) crosses {p['dir']} {_g(p['level'])}", edge=True),
    "golden": Cond("Golden / death cross", "technicals", [_pick("kind", [("golden", "golden cross"), ("death", "death cross")])],
                   _c_golden, lambda p: f"the 50-day average crosses {'above' if p['kind'] == 'golden' else 'below'} the 200-day "
                   f"({p['kind']} cross)", edge=True),
    "macd": Cond("MACD flips", "technicals", [_pick("kind", [("bull", "bullish"), ("bear", "bearish")])],
                 _c_macd, lambda p: f"MACD crosses {'above' if p['kind'] == 'bull' else 'below'} its signal line", edge=True),
    "squeeze": Cond("Volatility squeeze", "technicals", [], _c_squeeze, lambda p: "its Bollinger bands are in a squeeze",
                    help="Bands in the tightest tenth of the last 120 days."),
    "vol": Cond("Unusual volume", "technicals", [_f("x", "at least", 1.5, 0.1, 100, "x average")],
                _c_vol, lambda p: f"volume is at least {_g(p['x'])}x its 20-day average",
                help="Live, today's volume so far is compared with full days, so this fills in as the day goes on."),
    "rs": Cond("Strength vs SPY", "technicals",
               [_pick("op", [("ahead", "ahead by"), ("behind", "behind by")]), _f("pts", "", 5, 0, 500, "pts"),
                _f("days", "over", 63, 5, 250, "days", True)],
               _c_rs, lambda p: f"it is {_g(p['pts'])} points or more {'ahead of' if p['op'] == 'ahead' else 'behind'} SPY over {p['days']} trading days"),
    "score": Cond("Signal score is", "signals", [_AB, _f("level", "level", 70, 0, 100)],
                  _c_score, lambda p: f"signal score is {p['dir']} {_g(p['level'])}", testable=False),
    "score_cross": Cond("Signal score crosses", "signals", [_AB, _f("level", "level", 60, 0, 100)],
                        _c_score_cross, lambda p: f"signal score crosses {p['dir']} {_g(p['level'])}", testable=False, edge=True),
    "rating": Cond("Signal rating changes", "signals", [_pick("way", [("up", "upgrade"), ("down", "downgrade"), ("any", "either way")])],
                   _c_rating, lambda p: {"up": "its signal rating is upgraded", "down": "its signal rating is downgraded",
                                         "any": "its signal rating changes"}[p["way"]], testable=False, edge=True, news="scan"),
    "mentions": Cond("Mentions spike", "signals", [_f("x", "at least", 3, 1.1, 100, "x the comparable count a day ago"), _f("min", "and at least", 10, 1, 1e5, "mentions", True)],
                     _c_mentions, lambda p: f"mentions jump to {_g(p['x'])}x the comparable count a day ago or more (at least {p['min']})", testable=False, news="scan"),
    "sentiment": Cond("Sentiment flips", "signals", [_pick("way", [("up", "to bullish"), ("down", "to bearish")])],
                      _c_sentiment, lambda p: f"social sentiment flips to {'bullish' if p['way'] == 'up' else 'bearish'}", testable=False, edge=True,
                      help="Past ±0.1, with at least 3 posts, so one loud post can't flip it."),
    "investor": Cond("Investor score is", "signals", [_AB, _f("level", "level", 70, 0, 100)],
                     _c_investor, lambda p: f"investor score is {p['dir']} {_g(p['level'])}", testable=False),
    "smart": Cond("Smart money shifts", "signals", [_WAY2, _f("by", "by", 0.2, 0.01, 2, "since the last scan")],
                  _c_smart, lambda p: f"the smart-money score moves {p['way']} by {_g(p['by'])} or more between scans", testable=False, edge=True, news="scan"),
    "earnings": Cond("Earnings coming up", "events", [_f("days", "within", 3, 0, 14, "days", True)],
                     _c_earnings, lambda p: "it reports earnings " + ("today" if p["days"] == 0 else f"within {p['days']} day{'' if p['days'] == 1 else 's'}"),
                     testable=False),
    "target": Cond("Near my watchlist target", "events", [_f("pct", "within", 3, 0.1, 50, "%")],
                   _c_target, lambda p: f"price is within {_g(p['pct'])}% of your watchlist target", testable=False),
}
WHY_NOT = {
    "signals": "comes from scans, and past scans aren't stored densely enough to replay",
    "events": "depends on dates or targets that aren't kept historically",
}


for _c in CONDS.values():
    if _c.edge and not _c.news:
        _c.news = "day"           # crossings stay true for the rest of their day


def meta() -> dict:
    return {"conds": [{"type": k, "label": c.label, "group": c.group, "fields": c.fields, "testable": c.testable,
                       "edge": c.edge, "help": c.help, "why_not": None if c.testable else WHY_NOT[c.group]}
                      for k, c in CONDS.items()],
            "templates": [{**t, "sentence": sentence(clean(t["rule"]))} for t in TEMPLATES],
            "severities": SEVERITIES, "repeats": REPEATS, "max_conds": MAX_CONDS}


# ============================================================== validation ==
def clean_cond(c: Any) -> dict:
    if not isinstance(c, dict) or not isinstance(c.get("type"), str) or c["type"] not in CONDS:
        raise RuleError("Unknown condition type.")
    spec, out = CONDS[c["type"]], {"type": c["type"]}
    for fd in spec.fields:
        v = c.get(fd["k"], fd["default"])
        if fd["type"] == "pick":
            if v not in [o["v"] for o in fd["options"]]:
                raise RuleError(f"{spec.label}: pick one of the listed options.")
        else:
            x = _num(v)
            if x is None:
                raise RuleError(f"{spec.label}: enter a number.")
            if not fd["min"] <= x <= fd["max"]:
                raise RuleError(f"{spec.label}: use a value from {fd['min']:g} to {fd['max']:g}.")
            v = int(x) if fd["type"] == "int" else x
        out[fd["k"]] = v
    return out


def clean(b: Any) -> dict:
    """A validated rule from user input. Raises RuleError with a readable message."""
    if not isinstance(b, dict):
        raise RuleError("Expected a rule.")
    scope = b.get("scope") or "watchlist"
    if scope not in SCOPES:
        raise RuleError("Pick what the rule should watch.")
    val = None
    if scope == "ticker":
        val = clean_ticker(b.get("scope_value"))
    elif scope == "group":
        x = _num(b.get("scope_value"))
        if x is None or not 0 < x < 1e12:
            raise RuleError("Pick a watchlist group.")
        val = str(int(x))
    conds = b.get("conds")
    if not isinstance(conds, list) or not conds:
        raise RuleError("Add at least one condition.")
    if len(conds) > MAX_CONDS:
        raise RuleError(f"A rule can have at most {MAX_CONDS} conditions.")
    conds = [clean_cond(c) for c in conds]
    logic = b.get("logic") or "all"
    repeat = b.get("repeat") or "rearm"
    sev = b.get("severity") or "medium"
    if logic not in ("all", "any") or repeat not in REPEATS or sev not in SEVERITIES:
        raise RuleError("Unknown rule setting.")
    cd = _num(b.get("cooldown_h", 24))
    if cd is None or not 0 <= cd <= 24 * 90:
        raise RuleError("Cooldown should be between 0 hours and 90 days.")
    if repeat == "while_true" and cd < 1:
        raise RuleError("A rule that keeps reminding needs a cooldown of at least 1 hour.")
    exp = b.get("expires_on") or None
    if exp:
        try:
            exp = date.fromisoformat(str(exp)[:10]).isoformat()
        except ValueError:
            raise RuleError("Expiry should be a date.") from None
    name = " ".join(str(b.get("name") or "").split())[:80]
    return {"name": name or _auto_name(conds, logic), "scope": scope, "scope_value": val, "logic": logic, "conds": conds,
            "note": str(b.get("note") or "").strip()[:500], "repeat": repeat, "cooldown_h": cd,
            "skip_first": bool(b.get("skip_first", scope != "ticker")), "severity": sev,
            "push": bool(b.get("push", True)), "enabled": bool(b.get("enabled", True)), "expires_on": exp}


def _auto_name(conds: list[dict], logic: str) -> str:
    s = (" and " if logic == "all" else " or ").join(CONDS[c["type"]].say(c) for c in conds)
    s = s.removeprefix("it ")
    return (s[:1].upper() + s[1:])[:80]


def scope_words(rule: dict) -> str:
    s = rule["scope"]
    if s == "ticker":
        return rule["scope_value"]
    if s == "group":
        with db.get_conn() as conn:
            r = conn.execute("SELECT name FROM watch_groups WHERE id=?", (rule["scope_value"],)).fetchone()
        return f"anything in “{r['name']}”" if r else "a deleted watchlist group"
    return {"watchlist": "anything on your watchlist", "holdings": "anything you hold", "scan": "anything in the last scan"}[s]


def sentence(rule: dict) -> str:
    said = [CONDS[c["type"]].say(c) for c in rule["conds"]]
    join = " and " if rule["logic"] == "all" else " or "
    body = said[0] if len(said) == 1 else (", ".join(said[:-1]) + join + said[-1])
    cd = rule["cooldown_h"]
    gap = "" if not cd else "day" if cd == 24 else f"{cd / 24:g} days" if cd >= 24 and cd % 24 == 0 else "hour" if cd == 1 else f"{cd:g} hours"
    multi = "" if rule["scope"] == "ticker" else " per ticker"
    how = {"once": f"Fires once{multi}, then stops.",
           "rearm": "Fires each time this turns true" + (f", at most once every {gap}{multi}." if gap else "."),
           "while_true": f"Keeps reminding every {gap}{multi} while it stays true."}[rule["repeat"]]
    exp = f" Expires after {rule['expires_on']}." if rule.get("expires_on") else ""
    return f"Tell me when {body}, for {scope_words(rule)}. {how}{exp}"


# =============================================================== evaluator ==
def combine(oks: list[bool | None], logic: str) -> bool | None:
    """all/any over True/False/unknown. Unknown only wins when it could still
    change the answer."""
    if logic == "any":
        return True if any(o is True for o in oks) else None if None in oks else False
    return False if any(o is False for o in oks) else None if None in oks else True


def step(rule: dict, f: Facts, st: dict, now: datetime, muted: bool = False) -> tuple[bool, bool | None, list[dict]]:
    """Evaluate `rule` on `f`, updating `st` in place. Returns (fire?, truth, details).

    st = {"m": [memory per condition], "truth", "seen": iso, "fired": iso|None, "fires": n,
          "news": which day or scan each event condition was last counted for}

    A second gap the next morning, or a second upgrade in the next scan, is a new
    event even though the rule never turned false in between."""
    mems = st.setdefault("m", [{} for _ in rule["conds"]])
    iso, details, oks = now.isoformat(), [], []
    for c, mem in zip(rule["conds"], mems):
        seen = _dt(mem["at"]) if mem.get("at") else None
        if seen and now - seen > STALE_MEMORY:
            mem.clear()
        before = dict(mem)
        ok, text = CONDS[c["type"]].fn(c, f, mem)
        if ok is None and mem == before:
            pass                                    # no reading: leave the memory (and its age) alone
        else:
            mem["at"] = iso
        oks.append(ok)
        details.append({"ok": ok, "text": text, "say": CONDS[c["type"]].say(c)})
    truth = combine(oks, rule["logic"])
    if truth is None:
        return False, None, details
    seen = _dt(st["seen"]) if st.get("seen") else None
    prev = None if seen is None or now - seen > STALE_MEMORY else st.get("truth")
    st["seen"] = iso
    if not truth:
        st["truth"] = False
        return False, False, details
    if muted:                                       # snoozed: if it's still true afterwards, it counts then
        st["truth"] = prev
        return False, True, details
    st["truth"] = True
    news = {str(n): f.day if CONDS[c["type"]].news == "day" else str(f.scan_key)
            for n, (c, ok) in enumerate(zip(rule["conds"], oks)) if ok and CONDS[c["type"]].news}
    known = st.get("news") or {}
    if prev is True and any(known.get(k) != v for k, v in news.items()):
        prev = False
    fired_at = _dt(st["fired"]) if st.get("fired") else None
    cooled = fired_at is None or (now - fired_at).total_seconds() >= rule["cooldown_h"] * 3600
    want = prev is not True and not (prev is None and rule.get("skip_first"))
    if rule["repeat"] == "while_true" and fired_at is not None:
        want = True
    if rule["repeat"] == "once" and st.get("fires"):
        want = False
    if cooled or not want:           # an event that lands inside the cooldown can still fire once it ends
        st["news"] = {**known, **news}
    if want and cooled:
        st["fired"], st["fires"] = iso, (st.get("fires") or 0) + 1
        return True, True, details
    return False, True, details


# ================================================================= storage ==
_COLS = ("name", "scope", "scope_value", "logic", "conds", "note", "repeat", "cooldown_h", "skip_first",
         "severity", "push", "enabled", "expires_on")


def _row(r: Any) -> dict:
    d = db.row_to_dict(r)
    d["conds"] = json.loads(d["conds"])
    for k in ("skip_first", "push", "enabled"):
        d[k] = bool(d[k])
    return d


def _load(where: str = "", args: tuple = ()) -> list[dict]:
    with db.get_conn() as conn:
        rows = conn.execute(f"SELECT * FROM alert_rules {where} ORDER BY id DESC", args).fetchall()
    out = []
    for r in rows:
        try:
            d = _row(r)
            d["conds"] = [clean_cond(c) for c in d["conds"]]
            out.append(d)
        except (ValueError, TypeError):      # a condition type from another version: skip it, don't break the rest
            continue
    return out


def get_rule(rid: int) -> dict:
    got = _load("WHERE id=?", (rid,))
    if not got:
        raise RuleError("That rule no longer exists.")
    return got[0]


def _vals(r: dict) -> list:
    return [json.dumps(r[k]) if k == "conds" else int(r[k]) if isinstance(r[k], bool) else r[k] for k in _COLS]


def create(b: Any) -> dict:
    r = clean(b)
    with db._lock, db.get_conn() as conn:
        if conn.execute("SELECT COUNT(*) FROM alert_rules").fetchone()[0] >= MAX_RULES:
            raise RuleError(f"You already have {MAX_RULES} rules. Delete some first.")
        if r["scope"] == "group" and not conn.execute("SELECT 1 FROM watch_groups WHERE id=?", (r["scope_value"],)).fetchone():
            raise RuleError("That watchlist group no longer exists.")
        rid = conn.execute(f"INSERT INTO alert_rules ({','.join(_COLS)},created_at) VALUES ({','.join('?' * len(_COLS))},?)",
                           (*_vals(r), db.now_iso())).lastrowid
    return get_rule(rid)


def _reset_memory(conn, rid: int) -> None:
    """Forget sides and truth but keep the firing history."""
    conn.execute("UPDATE rule_state SET truth=NULL, state='{}', last_eval=NULL WHERE rule_id=?", (rid,))


def update(rid: int, b: Any) -> dict:
    old = get_rule(rid)
    new = clean({**old, **(b if isinstance(b, dict) else {})})
    logic_changed = any(old[k] != new[k] for k in ("scope", "scope_value", "logic", "conds")) or (new["enabled"] and not old["enabled"])
    with db._lock, db.get_conn() as conn:
        conn.execute(f"UPDATE alert_rules SET {','.join(k + '=?' for k in _COLS)}, updated_at=?, rev=rev+? WHERE id=?",
                     (*_vals(new), db.now_iso(), int(logic_changed), rid))
        if logic_changed:
            _reset_memory(conn, rid)
    return get_rule(rid)


TRASH = "rules_trash"           # the last few deleted rules with their history, for Undo


def delete(rid: int) -> dict:
    r = get_rule(rid)
    with db.get_conn() as conn:
        raw = db.row_to_dict(conn.execute("SELECT * FROM alert_rules WHERE id=?", (rid,)).fetchone())
        states = [db.row_to_dict(x) for x in conn.execute("SELECT * FROM rule_state WHERE rule_id=?", (rid,))]
    db.kv_set(TRASH, [{"rule": raw, "states": states}, *(db.kv_get(TRASH) or [])][:5])
    with db._lock, db.get_conn() as conn:
        conn.execute("DELETE FROM alert_rules WHERE id=?", (rid,))
        conn.execute("DELETE FROM rule_state WHERE rule_id=?", (rid,))
    return r


def restore(rid: int) -> dict:
    """Undo a delete: same id, firing history and snooze, so a rule that already fired once stays fired."""
    trash = db.kv_get(TRASH) or []
    hit = next((x for x in trash if x["rule"]["id"] == rid), None)
    if not hit:
        raise RuleError("That rule can't be restored any more.")
    with db._lock, db.get_conn() as conn:
        for table, rows in (("alert_rules", [hit["rule"]]), ("rule_state", hit["states"])):
            for x in rows:
                conn.execute(f"INSERT OR IGNORE INTO {table} ({','.join(x)}) VALUES ({','.join('?' * len(x))})", list(x.values()))
    db.kv_set(TRASH, [x for x in trash if x is not hit])
    return get_rule(rid)


def action(rid: int, do: str, hours: Any = None) -> dict:
    if do == "restore":
        return restore(rid)
    r = get_rule(rid)
    if do in ("enable", "disable"):
        return update(rid, {"enabled": do == "enable"})
    if do == "duplicate":
        return create({**r, "name": (r["name"][:73] + " (copy)")})
    with db._lock, db.get_conn() as conn:
        if do == "snooze":
            h = _num(hours)
            if h is None or not 0 < h <= 24 * 90:
                raise RuleError("Snooze for up to 90 days.")
            conn.execute("UPDATE alert_rules SET snoozed_until=? WHERE id=?", ((_now() + timedelta(hours=h)).isoformat(), rid))
        elif do == "unsnooze":
            conn.execute("UPDATE alert_rules SET snoozed_until=NULL WHERE id=?", (rid,))
        elif do == "rearm":           # let a fired "once" rule (or one in cooldown) go again on its next change
            conn.execute("UPDATE rule_state SET fires=0, last_fired=NULL WHERE rule_id=? AND demo=?", (rid, int(_demo_mode())))
        else:
            raise RuleError("Unknown action.")
    return get_rule(rid)


def purge_demo() -> None:
    """Once live, alerts and rule memory made from sample prices are dropped."""
    if _demo_mode():
        return
    db.purge_demo_alerts()
    with db.get_conn() as conn:
        dirty = conn.execute("SELECT 1 FROM rule_state WHERE demo=1 LIMIT 1").fetchone()
    if dirty:
        with db._lock, db.get_conn() as conn:
            conn.execute("DELETE FROM rule_state WHERE demo=1")


# ==================================================================== live ==
def _scan_ctx(demo: bool, now: datetime) -> dict:
    """Rows of the last two scans, if they're recent and belong to this mode."""
    out = {"key": None, "rows": {}, "prev": {}, "order": []}
    latest = db.latest_scan("full")
    if not latest:
        return out
    try:
        used_demo = bool(json.loads(latest["scan"].get("summary") or "{}").get("used_demo"))
    except ValueError:
        used_demo = False
    ran = _dt(latest["scan"]["ran_at"])
    if not demo and (used_demo or ran is None or now - ran > SCAN_MAX_AGE):
        return out
    out.update(key=latest["scan"]["id"], rows={r["ticker"]: r for r in latest["rows"]}, order=[r["ticker"] for r in latest["rows"]])
    return out


def scope_tickers(rule: dict, scan_order: list[str]) -> list[str]:
    s = rule["scope"]
    if s == "ticker":
        return [rule["scope_value"]]
    if s == "scan":
        return list(scan_order)
    if s == "holdings":
        return list(dict.fromkeys(h["ticker"] for h in db.list_holdings() if (h.get("shares") or 0) > 0))
    watched = [w["ticker"] for w in db.list_watch()]
    if s == "group":
        with db.get_conn() as conn:
            inn = {r["ticker"] for r in conn.execute("SELECT ticker FROM watch_members WHERE group_id=?", (rule["scope_value"],))}
        return [t for t in watched if t in inn]
    return watched


def _long(rules: list[dict]) -> bool:
    """Does anything here look back further than a year of bars covers?"""
    return any((c["type"] in ("new_high", "move_n", "rs") and c["days"] > 200) or (c["type"] in ("ma_cross", "ma_side") and c["ma"] == "ema" and c["n"] > 60)
               for r in rules for c in r["conds"])


def _bars_live(tk: str, long: bool, demo: bool) -> list[dict]:
    recent = bars_engine.get(tk, "1y", demo)
    if not long:
        return recent
    older = bars_engine.get(tk, "2y", demo)
    if not recent or not older:
        return recent or older
    return [b for b in older if b["t"] < recent[0]["t"]] + recent       # the 1y copy is refreshed with every quote


def _tapes(tks: list[str], long: bool, demo: bool) -> tuple[dict[str, Tape], dict[str, dict]]:
    """Bars and quotes for a set of tickers. Quoting first refreshes the year of
    bars from the same download, so this is about one cached request per name."""
    from ..sources import market
    from .quotes import demo_wrap
    qf = demo_wrap(None) if demo else market.quote
    from concurrent.futures import ThreadPoolExecutor

    def one(tk: str):
        try:
            q = qf(tk) or {}
        except Exception:
            q = {}
        try:
            bs = _bars_live(tk, long, demo)
        except Exception:
            bs = []
        px = _num(q.get("price"))
        if bs and px:                     # the quote is the freshest price; let the last bar agree with it
            last = dict(bs[-1])
            last.update(c=px, h=max(last["h"], px), l=min(last["l"], px))
            bs = [*bs[:-1], last]
        return tk, bs, q
    try:
        spy = _bars_live("SPY", long, demo)
    except Exception:
        spy = []
    if not tks:
        return {}, {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        got = list(pool.map(one, tks))
    return {t: Tape(b, spy) for t, b, _ in got}, {t: q for t, _, q in got}


def _earnings_map(rules: list[dict]) -> dict[str, str] | None:
    if not any(c["type"] == "earnings" for r in rules for c in r["conds"]):
        return None
    try:
        from stockfinder import server
        today, out = _today_et().isoformat(), {}
        for r in server._earnings_cal(False, 14) or []:
            d = str(r.get("date") or "")[:10]
            if d >= today and (r["ticker"] not in out or d < out[r["ticker"]]):
                out[r["ticker"]] = d
        return out
    except Exception:
        return None


def _fact(tk: str, tapes: dict[str, Tape], quotes: dict[str, dict], scan: dict, earn: dict | None, watch: dict[str, dict]) -> Facts:
    tape = tapes.get(tk) or Tape([])
    q = quotes.get(tk) or {}
    return Facts(tk, tape, len(tape.c) - 1, scan["rows"].get(tk), scan["key"], earn, watch.get(tk),
                 _num(q.get("price")), _num(q.get("day_change_pct")))


def _is_live(r: dict, now: datetime) -> bool:
    return r["enabled"] and not (r["expires_on"] and r["expires_on"] < _today_et().isoformat())


def _snoozed(r: dict, now: datetime) -> bool:
    u = _dt(r["snoozed_until"]) if r.get("snoozed_until") else None
    return bool(u and u > now)


_SAVE = """INSERT INTO rule_state (rule_id, ticker, demo, truth, state, last_eval, last_fired, fires)
    SELECT ?,?,?,?,?,?,?,? WHERE EXISTS (SELECT 1 FROM alert_rules WHERE id=? AND rev=? AND enabled=1)
    ON CONFLICT(rule_id, ticker, demo) DO UPDATE SET truth=excluded.truth, state=excluded.state, last_eval=excluded.last_eval,
        last_fired=excluded.last_fired, fires=excluded.fires
    WHERE rule_state.last_fired IS ?"""


def _save_args(rule: dict, tk: str, demo: bool, st: dict, details: list[dict], was_fired: str | None) -> tuple:
    t = st.get("truth")
    blob = json.dumps({"m": st["m"], "v": [[d["ok"], d["text"]] for d in details], "n": st.get("news") or {}})
    return (rule["id"], tk, int(demo), None if t is None else int(t), blob, st.get("seen"), st.get("fired"), st.get("fires") or 0,
            rule["id"], rule["rev"], was_fired)


def message(rule: dict, tk: str, details: list[dict], price: float | None = None) -> str:
    vals = [d["text"] for d in details if d["ok"]]
    if price and not any(v.startswith("price") for v in vals):
        vals.append(f"price {_usd(price)}")
    note = f" Your note: {rule['note']}" if rule["note"] else ""
    return f"{tk}: {rule['name']} ({', '.join(vals)}).{note}"


def check(demo: bool, now: datetime | None = None, cap: int | None = None, wait: bool = True) -> list[dict]:
    """Evaluate every live rule, log what fires and push it. Returns the fired alerts."""
    now = now or _now()
    # One check at a time: two overlapping runs could apply older prices after newer ones.
    if not _run_lock.acquire(blocking=wait):
        return []
    try:
        fired = _check_locked(demo, now, cap)
    finally:
        _run_lock.release()
    if fired and not demo:
        _push(fired)
    return fired


def _check_locked(demo: bool, now: datetime, cap: int | None) -> list[dict]:
    rules = [r for r in _load("WHERE enabled=1") if _is_live(r, now)]
    if not rules:
        return []
    scan = _scan_ctx(demo, now)
    by_tk: dict[str, list[dict]] = {}
    # narrow scopes first, so a cap trims "everything in the scan" before the names you picked
    for r in sorted(rules, key=lambda r: SCOPES.index(r["scope"])):
        for tk in scope_tickers(r, scan["order"]):
            by_tk.setdefault(tk, []).append(r)
    tks = list(by_tk)[:cap]
    tapes, quotes = _tapes(tks, _long(rules), demo)
    earn, watch = _earnings_map(rules), {w["ticker"]: w for w in db.list_watch()}
    with db.get_conn() as conn:
        saved = {(r["rule_id"], r["ticker"]): r for r in conn.execute("SELECT * FROM rule_state WHERE demo=?", (int(demo),))}
    fired, quiet = [], []
    for tk in tks:
        f = _fact(tk, tapes, quotes, scan, earn, watch)
        for r in by_tk[tk]:
            s = saved.get((r["id"], tk))
            st: dict[str, Any] = {}
            was = None
            if s:
                was = s["last_fired"]
                blob = json.loads(s["state"] or "{}")
                st = {"truth": None if s["truth"] is None else bool(s["truth"]), "seen": s["last_eval"], "fired": was, "fires": s["fires"]}
                if len(blob.get("m") or []) == len(r["conds"]):
                    st["m"], st["news"] = blob["m"], blob.get("n") or {}
            hit, _, details = step(r, f, st, now, muted=_snoozed(r, now))
            args = _save_args(r, tk, demo, st, details, was)
            if not hit:
                quiet.append(args)
                continue
            # Save first, and only log if the save went through: that's the claim that
            # stops a second process, or an edit made mid-check, from double-firing.
            with db._lock, db.get_conn() as conn:
                claimed = conn.execute(_SAVE, args).rowcount == 1
            if claimed:
                px = f.price()
                msg = message(r, tk, details, px)
                db.log_alert(tk, "rule", msg, px, demo=demo, rule_id=r["id"], severity=r["severity"])
                fired.append({"ticker": tk, "kind": "rule", "message": msg, "price": px, "rule_id": r["id"],
                              "rule": r["name"], "severity": r["severity"], "push": r["push"]})
    if quiet:
        with db._lock, db.get_conn() as conn:
            conn.executemany(_SAVE, quiet)
    db.kv_set("rules_last_check" + (":demo" if demo else ""), {"at": now.isoformat(), "tickers": len(tks), "of": len(by_tk), "fired": len(fired)})
    return fired


def _push(fired: list[dict]) -> None:
    """One message per check, however many rules fired."""
    out = [a for a in fired if a["push"]]
    if not out:
        return
    try:
        from .. import integrations
        out.sort(key=lambda a: -SEVERITIES.index(a["severity"]))
        title = f"StockFinder: {out[0]['ticker']} · {out[0]['rule']}" if len(out) == 1 else f"StockFinder: {len(out)} rule alerts"
        body = "\n".join(a["message"] for a in out[:8]) + (f"\n+{len(out) - 8} more in Alerts" if len(out) > 8 else "")
        integrations.notify(title, body, "sell" if out[0]["severity"] == "high" else "info")
    except Exception:
        pass


def on_scan(result: dict) -> list[dict]:
    """After every scan: full pass over every scope (bars are already cached)."""
    demo = _demo_mode() or bool(((result or {}).get("summary") or {}).get("used_demo"))
    purge_demo()
    fired = check(demo)
    if isinstance(result, dict) and fired:          # so the "scan done" toast counts them
        result.setdefault("alerts_fired", []).extend(fired)
    from . import watchdesk
    watchdesk.stamp_prices(demo)
    return fired


def _prices_move(now: datetime | None = None) -> bool:
    """Regular session, plus a few minutes so the closing print gets checked."""
    from .jobs import now_et
    et = mc.to_et(now or now_et())
    return "open" in (mc.session(et), mc.session(et - timedelta(minutes=15)))


def tick() -> list[dict]:
    """Every ~5 minutes. Skipped in demo (sample prices don't move) and while the market is shut."""
    if _demo_mode() or not _prices_move():
        return []
    from . import watchdesk
    watchdesk.stamp_prices(False)
    return check(False, cap=TICK_CAP, wait=False)


# ================================================================== views ==
def _state_rows(demo: bool) -> dict[int, dict[str, dict]]:
    with db.get_conn() as conn:
        out: dict[int, dict[str, dict]] = {}
        for r in conn.execute("SELECT * FROM rule_state WHERE demo=?", (int(demo),)):
            out.setdefault(r["rule_id"], {})[r["ticker"]] = db.row_to_dict(r)
        return out


def _status(r: dict, st: dict[str, dict], tks: list[str], now: datetime) -> str:
    if not r["enabled"]:
        return "off"
    if not _is_live(r, now):
        return "expired"
    if r["repeat"] == "once" and tks and all((st.get(t) or {}).get("fires") for t in tks):
        return "done"
    if _snoozed(r, now):
        return "snoozed"
    if not tks:
        return "empty"
    return "armed" if any((st.get(t) or {}).get("last_eval") for t in tks) else "new"


def listing() -> dict:
    demo, now = _demo_mode(), _now()
    states, scan = _state_rows(demo), _scan_ctx(demo, now)
    out = []
    for r in _load():
        st, tks = states.get(r["id"], {}), scope_tickers(r, scan["order"])
        live = [t for t in tks if (st.get(t) or {}).get("truth") == 1]
        fired = [s["last_fired"] for s in st.values() if s["last_fired"]]
        out.append({**r, "sentence": sentence(r), "scope_words": scope_words(r), "status": _status(r, st, tks, now),
                    "covers": len(tks), "true_now": live[:12], "true_n": len(live), "fires": sum(s["fires"] or 0 for s in st.values()),
                    "last_fired": max(fired) if fired else None})
    return {"rules": out, "demo": demo, "last_check": db.kv_get("rules_last_check" + (":demo" if demo else ""))}


def for_ticker(tk: str) -> dict:
    """Rules that cover one ticker, with their last reading, and its recent alerts."""
    demo, now = _demo_mode(), _now()
    states, scan, rules = _state_rows(demo), _scan_ctx(demo, now), []
    for r in _load():
        tks = scope_tickers(r, scan["order"])
        if tk not in tks:
            continue
        s = states.get(r["id"], {}).get(tk) or {}
        vals = json.loads(s.get("state") or "{}").get("v") or []
        rules.append({"id": r["id"], "name": r["name"], "severity": r["severity"], "scope": r["scope"], "scope_words": scope_words(r),
                      "sentence": sentence(r), "status": _status(r, {tk: s} if s else {}, [tk], now), "true": s.get("truth") == 1,
                      "values": [{"ok": v[0], "text": v[1]} for v in vals], "last_fired": s.get("last_fired"), "last_eval": s.get("last_eval")})
    with db.get_conn() as conn:
        rows = [db.row_to_dict(x) for x in conn.execute(
            "SELECT * FROM alerts_log WHERE ticker=? AND (COALESCE(demo,0)=0 OR ?) ORDER BY id DESC LIMIT 8", (tk, int(demo)))]
        groups = [db.row_to_dict(x) for x in conn.execute(
            "SELECT g.id, g.name, g.color FROM watch_groups g JOIN watch_members m ON m.group_id=g.id WHERE m.ticker=? ORDER BY g.name", (tk,))]
    return {"ticker": tk, "rules": rules, "alerts": _decorate(rows, demo), "groups": groups}


def counts_by_ticker(tks: list[str]) -> dict[str, int]:
    scan, now, out = _scan_ctx(_demo_mode(), _now()), _now(), dict.fromkeys(tks, 0)
    for r in _load("WHERE enabled=1"):
        if _is_live(r, now):
            for t in scope_tickers(r, scan["order"]):
                if t in out:
                    out[t] += 1
    return out


def probe(b: Any) -> dict:
    """"Is it true right now?" without logging or touching saved state. Crossings
    are judged against yesterday's close, scan changes against the previous scan."""
    r, demo, now = clean(b), _demo_mode(), _now()
    r["skip_first"] = False
    scan = _scan_ctx(demo, now)
    tks = scope_tickers(r, scan["order"])
    use = tks[:PROBE_CAP]
    tapes, quotes = _tapes(use, _long([r]), demo)
    earn, watch = _earnings_map([r]), {w["ticker"]: w for w in db.list_watch()}
    prev_rows: dict[str, dict] = {}
    if scan["key"] is not None and any(CONDS[c["type"]].group == "signals" and CONDS[c["type"]].edge for c in r["conds"]):
        two = db.recent_scans(2)
        if len(two) == 2 and bool(two[1].get("used_demo")) == demo:
            prev_rows = {x["ticker"]: x for x in db.last_two_scans("full")[1]}
    out = []
    for tk in use:
        f, st = _fact(tk, tapes, quotes, scan, earn, watch), {}
        if f.i > 0:
            back = Facts(tk, f.tape, f.i - 1, prev_rows.get(tk), "previous" if tk in prev_rows else None, earn, f.watch)
            step(r, back, st, now - timedelta(days=1))
        _, truth, details = step(r, f, st, now)
        out.append({"ticker": tk, "true": truth, "price": f.price(),
                    "details": [{"ok": d["ok"], "text": d["text"]} for d in details]})
    out.sort(key=lambda x: (x["true"] is not True, x["true"] is not None, x["ticker"]))
    return {"rows": out, "true_n": sum(x["true"] is True for x in out), "unknown_n": sum(x["true"] is None for x in out),
            "checked": len(use), "of": len(tks), "sentence": sentence(r), "name": r["name"]}


# =============================================================== backtest ==
YEARS = {1: ("2y", 252), 2: ("5y", 504), 4: ("5y", 1008)}
HORIZONS = (5, 20)


def replay(rule: dict, tk: str, tape: Tape, start: int) -> list[int]:
    """Bar indexes where the rule would have fired from `start` on. Bar i is
    judged with bars 0..i only. A run-in before `start` settles "which side were
    we on", so the window doesn't open with a false first event."""
    st: dict[str, Any] = {}
    hits = []
    rule = {**rule, "repeat": "rearm" if rule["repeat"] == "once" else rule["repeat"],
            "skip_first": rule["repeat"] != "while_true"}
    for i in range(max(0, start - 30), len(tape.c)):
        now = datetime.fromisoformat(tape.t[i]).replace(hour=21, tzinfo=timezone.utc)
        hit, _, _ = step(rule, Facts(tk, tape, i), st, now)
        if hit and i >= start:
            hits.append(i)
    return hits


def _forward(tape: Tape, i: int, k: int) -> tuple[float, float | None] | None:
    """(% return, points ahead of SPY) from the close of bar i to k bars later."""
    if i + k >= len(tape.c) or not tape.c[i]:
        return None
    r = (tape.c[i + k] / tape.c[i] - 1) * 100
    a, b = tape.spy_at(tape.t[i]), tape.spy_at(tape.t[i + k])
    return r, r - (b / a - 1) * 100 if a and b else None


def _mean(xs: list[float]) -> float | None:
    return round(sum(xs) / len(xs), 2) if xs else None


def backtest(b: Any, years: int = 1) -> dict:
    """What the rule would have done over past daily bars, next to what the same
    names did on any day, so "it went up after" has something to beat."""
    if years not in YEARS:
        raise RuleError("Pick a 1, 2 or 4 year window.")
    r, demo = clean(b), _demo_mode()
    skipped = [{"say": CONDS[c["type"]].say(c), "why": WHY_NOT[CONDS[c["type"]].group]} for c in r["conds"] if not CONDS[c["type"]].testable]
    r["conds"] = [c for c in r["conds"] if CONDS[c["type"]].testable]
    base = {"years": years, "skipped": skipped, "demo": demo}
    if not r["conds"]:
        return {**base, "testable": False, "note": "None of these conditions can be replayed from price history."}
    tks = scope_tickers(r, _scan_ctx(demo, _now())["order"])
    if not tks:
        return {**base, "testable": False, "note": f"There's nothing to test on: {scope_words(r)} is empty right now."}
    rng, window = YEARS[years]
    got = bars_engine.many([*tks[:BACKTEST_CAP], "SPY"], rng, demo)
    spy = got.get("SPY") or []
    names, fires, missing = [], [], []
    base_sum = {k: [0.0, 0.0, 0.0, 0, 0] for k in HORIZONS}       # weighted: ret, excess, up, n, n for excess
    for tk in tks[:BACKTEST_CAP]:
        bs = got.get(tk) or []
        if len(bs) < 60:
            missing.append(tk)
            continue
        tape = Tape(bs, spy)
        start = max(30, len(bs) - window)
        hits = replay(r, tk, tape, start)
        for i in hits:
            row: dict[str, Any] = {"ticker": tk, "date": tape.t[i], "price": round(tape.c[i], 4)}
            for k in HORIZONS:
                fw = _forward(tape, i, k)
                row[f"r{k}"], row[f"x{k}"] = (round(fw[0], 2), None if fw[1] is None else round(fw[1], 2)) if fw else (None, None)
            fires.append(row)
        for k in HORIZONS:
            done = sum(1 for i in hits if i + k < len(bs))
            if not done:
                continue
            # any-day return for the same name and window, weighted by how often the rule fired
            # on it, so the comparison isn't really "volatile names vs calm names"
            allk = [fw for i in range(start, len(bs)) if (fw := _forward(tape, i, k))]
            ex = [x for _, x in allk if x is not None]
            acc = base_sum[k]
            acc[0] += done * sum(x for x, _ in allk) / len(allk)
            acc[2] += done * sum(x > 0 for x, _ in allk) / len(allk)
            acc[3] += done
            if ex:
                acc[1] += done * sum(ex) / len(ex)
                acc[4] += done
        names.append({"ticker": tk, "fires": len(hits), "from": tape.t[start],
                      "pts": [[t, round(c, 4)] for t, c in zip(tape.t[start:], tape.c[start:])]})
    if not names:
        return {**base, "testable": False, "note": "No price history available for these names right now."}
    stats = []
    for k in HORIZONS:
        rs = [x[f"r{k}"] for x in fires if x[f"r{k}"] is not None]
        xs = [x[f"x{k}"] for x in fires if x[f"x{k}"] is not None]
        acc = base_sum[k]
        stats.append({"days": k, "n": len(rs), "separate": _separate(fires, names, k), "mean": _mean(rs), "median": round(statistics.median(rs), 2) if rs else None,
                      "up_pct": round(100 * sum(x > 0 for x in rs) / len(rs)) if rs else None, "excess": _mean(xs),
                      "low": round(min(rs), 2) if rs else None, "high": round(max(rs), 2) if rs else None,
                      "base_mean": round(acc[0] / acc[3], 2) if acc[3] else None, "base_up_pct": round(100 * acc[2] / acc[3]) if acc[3] else None,
                      "base_excess": round(acc[1] / acc[4], 2) if acc[4] else None})
    names.sort(key=lambda x: -x["fires"])
    fires.sort(key=lambda x: (x["date"], x["ticker"]), reverse=True)
    warn = []
    n = max(s["separate"] for s in stats)
    if fires and n < 10:
        warn.append(f"Only {n} separate event{'' if n == 1 else 's'} with a known outcome. That's a handful of anecdotes; the averages could easily be luck.")
    elif fires and n < 30:
        warn.append(f"{n} separate events is still a small sample. Treat the averages as rough.")
    if skipped:
        warn.append("Left out of the test: " + "; ".join(s["say"] for s in skipped) + ". "
                    + ("With them the rule would fire less often." if r["logic"] == "all" else "With them the rule would fire more often."))
    if r["scope"] != "ticker":
        warn.append("Uses today's list of names, chosen after the fact, so past results are flattered.")
    if len(tks) > BACKTEST_CAP:
        warn.append(f"Tested on the first {BACKTEST_CAP} of {len(tks)} names.")
    if missing:
        warn.append("Not enough history for " + ", ".join(missing[:8]) + ("…" if len(missing) > 8 else "") + ".")
    return {**base, "testable": True, "n": len(fires), "tickers": len(names), "from": min(x["from"] for x in names), "stats": stats,
            "fires": fires[:300], "names": names, "warnings": warn}


def _separate(fires: list[dict], names: list[dict], k: int) -> int:
    """How many outcomes don't share days: same-name events closer than k bars
    overlap, and names firing on the same date mostly report the same market."""
    days = sorted({x["date"] for x in fires if x[f"r{k}"] is not None})
    cal = sorted({p[0] for n in names for p in n["pts"]})
    pos = {d: i for i, d in enumerate(cal)}
    n, last = 0, None
    for d in days:
        if last is None or pos[d] - last >= k:
            n, last = n + 1, pos[d]
    return n


# ================================================================== inbox ==
SYSTEM = {"DATA", "RISK", "PORTFOLIO", "JOURNAL", "SYSTEM"}      # alert sources that aren't stocks
KIND_SEVERITY = {"stop_loss": "high", "trailing_stop": "high", "risk_limit": "high", "take_profit": "medium",
                 "sentiment_reversal": "medium", "target_hit": "medium", "gap": "medium"}
_quality_memo: dict[Any, tuple[float, dict]] = {}


def _decorate(rows: list[dict], demo: bool, cap: int = 40) -> list[dict]:
    """Severity, rule name and "what happened since" for alert rows."""
    names = {}
    if any(r.get("rule_id") for r in rows):
        with db.get_conn() as conn:
            names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM alert_rules")}
    tks = [t for t in dict.fromkeys(r["ticker"] for r in rows) if t not in SYSTEM][:cap]
    tapes, _ = _tapes(tks, False, demo) if tks else ({}, {})
    for r in rows:
        r["severity"] = r.get("severity") or KIND_SEVERITY.get(r["kind"], "low")
        r["rule"] = names.get(r.get("rule_id"), "Deleted rule") if r.get("rule_id") else None
        r["since_pct"] = r["price_now"] = None
        tape = tapes.get(r["ticker"])
        if tape and tape.c and _num(r.get("price")):
            r["price_now"] = tape.c[-1]
            base = _split_safe(r["price"], tape, r["created_at"])
            r["since_pct"] = round((tape.c[-1] / base - 1) * 100, 2) if base else None
    return rows


def et_day(iso: str) -> str:
    """The New York calendar date of a stored UTC timestamp."""
    d = _dt(iso)
    return mc.to_et(d).date().isoformat() if d else str(iso)[:10]


def _split_safe(price: float, tape: Tape, at: str) -> float | None:
    """A price saved at `at`, usable against today's split-adjusted bars. If it is
    far from that day's bar, there was a split since: use the bar instead."""
    i = bisect.bisect_right(tape.t, et_day(at)) - 1
    if i < 0:
        return price
    return price if 0.6 < price / tape.c[i] < 1.65 else tape.c[i]


def inbox(days: int = 30, limit: int = 400) -> dict:
    purge_demo()
    demo, now = _demo_mode(), _now()
    cut = (now - timedelta(days=days)).isoformat()
    with db.get_conn() as conn:
        # unread alerts always show, however old
        rows = [db.row_to_dict(r) for r in conn.execute(
            "SELECT * FROM alerts_log WHERE (created_at>=? OR acknowledged=0) AND (COALESCE(demo,0)=0 OR ?) ORDER BY created_at DESC, id DESC LIMIT ?",
            (cut, int(demo), limit + 1))]
    more, rows = len(rows) > limit, rows[:limit]
    for r in _decorate(rows, demo):
        snoozed = bool(r["snoozed_until"] and r["snoozed_until"] > now.isoformat())
        r["state"] = "done" if r["acknowledged"] else "snoozed" if snoozed else "active"
        r["day"] = et_day(r["created_at"])
    return {"alerts": rows, "more": more, "days": days, "demo": demo, "today": _today_et().isoformat()}


def bulk(b: Any) -> dict:
    """Read / unread / snooze many alerts in one go. {action, ids} or {action, all: true}."""
    b = b if isinstance(b, dict) else {}
    do = b.get("action")
    if do not in ("ack", "unack", "snooze", "unsnooze"):
        raise RuleError("Unknown action.")
    now = db.now_iso()
    if b.get("all"):
        if do != "ack":
            raise RuleError("Pick which alerts.")
        ids = [r["id"] for r in db.list_alerts(limit=100000)]
    else:
        ids = b.get("ids")
        if not isinstance(ids, list) or not all(isinstance(i, int) and not isinstance(i, bool) and 0 < i < 2 ** 62 for i in ids):
            raise RuleError("Pick which alerts.")
    if do == "snooze":
        h = _num(b.get("hours"))
        if h is None or not 0 < h <= 24 * 90:
            raise RuleError("Snooze for up to 90 days.")
        sql, args = "snoozed_until=?", ((_now() + timedelta(hours=h)).isoformat(),)
    else:
        sql, args = {"ack": ("acknowledged=1, acked_at=?", (now,)), "unack": ("acknowledged=0, acked_at=NULL", ()),
                     "unsnooze": ("snoozed_until=NULL", ())}[do]
    with db._lock, db.get_conn() as conn:
        conn.executemany(f"UPDATE alerts_log SET {sql} WHERE id=?", [(*args, i) for i in ids])
    return {"ok": True, "n": len(ids), "ids": ids}


def quality() -> dict:
    """Per alert kind (and per rule): how many fired, how many were read, and the
    median move over the next 5 trading days."""
    demo = _demo_mode()
    with db.get_conn() as conn:
        rows = [db.row_to_dict(r) for r in conn.execute(
            "SELECT * FROM alerts_log WHERE COALESCE(demo,0)=0 OR ? ORDER BY id DESC LIMIT 2000", (int(demo),))]
        names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM alert_rules")}
    key = (str(db.DB_PATH), demo, rows[0]["id"] if rows else 0, sum(r["acknowledged"] for r in rows), tuple(sorted(names.items())))
    hit = _quality_memo.get("q")
    if hit and hit[1]["_key"] == key and time.time() - hit[0] < 900:
        return hit[1]["out"]
    tks = [t for t in dict.fromkeys(r["ticker"] for r in rows) if t not in SYSTEM]
    got = bars_engine.many([*tks[:60], "SPY"], "1y", demo) if tks else {}
    spy = got.get("SPY") or []
    tapes = {t: Tape(b, spy) for t, b in got.items()}
    groups: dict[tuple, list] = {}
    for r in rows:
        groups.setdefault(("rule", r["rule_id"]) if r["rule_id"] else (r["kind"], None), []).append(r)
    out = []
    for (kind, rid), g in groups.items():
        mv, ex, waits = [], [], []
        for r in g:
            a, z = _dt(r["created_at"]), _dt(r["acked_at"]) if r["acked_at"] else None
            if a and z:
                waits.append((z - a).total_seconds() / 3600)
            tape, px = tapes.get(r["ticker"]), _num(r["price"])
            if not tape or not px:
                continue
            i = bisect.bisect_right(tape.t, et_day(r["created_at"])) - 1
            if i < 0 or i + 5 >= len(tape.c):
                continue
            x = (tape.c[i + 5] / _split_safe(px, tape, r["created_at"]) - 1) * 100
            s0, s1 = tape.spy_at(tape.t[i]), tape.spy_at(tape.t[i + 5])
            mv.append(x)
            if s0 and s1:
                ex.append(x - (s1 / s0 - 1) * 100)
        out.append({"kind": kind, "rule_id": rid, "rule": names.get(rid, "Deleted rule") if rid else None, "n": len(g),
                    "acked": sum(1 for r in g if r["acknowledged"]), "last": g[0]["created_at"],
                    "median_wait_h": round(statistics.median(waits), 1) if waits else None, "moves_n": len(mv),
                    "median_move": round(statistics.median(mv), 2) if mv else None, "median_excess": round(statistics.median(ex), 2) if ex else None,
                    "up_pct": round(100 * sum(x > 0 for x in mv) / len(mv)) if mv else None})
    out.sort(key=lambda x: -x["n"])
    res = {"kinds": out, "total": len(rows), "horizon": 5, "demo": demo}
    _quality_memo["q"] = (time.time(), {"_key": key, "out": res})
    return res


# =============================================================== templates ==
def _t(tid: str, name: str, why: str, scope: str, conds: list[dict], note: str, **kw) -> dict:
    return {"id": tid, "why": why, "rule": {"name": name, "scope": scope, "conds": conds, "note": note, "logic": "all", **kw}}


TEMPLATES = [
    _t("dip", "Dip in an uptrend", "A long-term uptrend that has sold off hard in the short run.", "watchlist",
       [{"type": "ma_side", "dir": "above", "n": 200, "ma": "sma"}, {"type": "rsi_cross", "dir": "below", "level": 35}],
       "Re-read my thesis. Is this news or just noise?"),
    _t("breakout", "52-week high on volume", "New highs with more trading than usual behind them.", "watchlist",
       [{"type": "new_high", "kind": "high", "days": 252}, {"type": "vol", "x": 1.5}], "Check what changed before chasing it.", cooldown_h=120),
    _t("coil", "Squeeze, then breakout", "Quiet trading followed by a push out of the range.", "watchlist",
       [{"type": "squeeze"}, {"type": "new_high", "kind": "high", "days": 20}], "Look at the chart for the edges of the range."),
    _t("lost50", "Holding loses its 50-day", "An early sign that a position's trend is fading.", "holdings",
       [{"type": "ma_cross", "dir": "below", "n": 50, "ma": "sma"}], "Check my stop and why I still own it.", severity="medium"),
    _t("lost200", "Holding loses its 200-day", "The long-term trend line gives way.", "holdings",
       [{"type": "ma_cross", "dir": "below", "n": 200, "ma": "sma"}], "Review the position properly tonight.", severity="high"),
    _t("golden", "Golden cross", "The 50-day average climbs over the 200-day. Slow, and often late.", "watchlist",
       [{"type": "golden", "kind": "golden"}], "Compare with SPY before reading much into it.", severity="low"),
    _t("death", "Death cross on a holding", "The 50-day average drops under the 200-day.", "holdings",
       [{"type": "golden", "kind": "death"}], "Is the thesis broken, or is the whole market down?"),
    _t("bigday", "Big day either way", "Any watchlist name moving 5% or more.", "watchlist",
       [{"type": "day_move", "way": "either", "pct": 5}], "Find the headline first."),
    _t("bounce", "Oversold bounce", "RSI climbs back above 30 after being washed out.", "watchlist",
       [{"type": "rsi_cross", "dir": "above", "level": 30}], "Was the drop about the company or the market?"),
    _t("leader", "Momentum turns on a leader", "MACD flips up on a name already beating SPY.", "watchlist",
       [{"type": "macd", "kind": "bull"}, {"type": "rs", "op": "ahead", "pts": 5, "days": 63}], "Check it isn't already stretched."),
    _t("slide", "Holding slides 15% in two weeks", "A fast drawdown on something you own.", "holdings",
       [{"type": "move_n", "way": "down", "pct": 15, "days": 10}], "Decide from the plan, not the feeling.", severity="high"),
    _t("reports", "Holding reports soon", "A heads-up a few days before earnings.", "holdings",
       [{"type": "earnings", "days": 3}], "Am I happy with my size going into the report?", cooldown_h=240),
    _t("crowd", "Crowd shows up", "Mentions triple between scans.", "scan",
       [{"type": "mentions", "x": 3, "min": 10}], "Find out who is talking and why. Watch for pumps.", severity="low"),
    _t("sour", "Crowd sours on a holding", "Social sentiment flips from bullish to bearish.", "holdings",
       [{"type": "sentiment", "way": "down"}], "Read the actual posts."),
    _t("qualitydip", "Good company, 20% off", "A high investor score well below its 52-week high.", "scan",
       [{"type": "investor", "dir": "above", "level": 70}, {"type": "from_high", "op": "below", "pct": 20}], "Why is it cheap?", cooldown_h=168),
    _t("target", "Closing in on my target", "Within 3% of the price you wrote down.", "watchlist",
       [{"type": "target", "pct": 3}], "Is the target still right?"),
]
