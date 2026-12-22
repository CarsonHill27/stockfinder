"""A small query language over scan rows: `score > 60 and rsi < 40 and not degen`.

    screen = screener.compile("score > 60 and trend = up")
    screen.match(row)            -> True / False
    screen.test(row)             -> True / False / None (None: a number it needs is missing)

The text is tokenised and parsed by hand into closures; nothing is ever passed
to eval, so a saved screen can only read the fields listed in FIELDS.

Missing data follows SQL's rule: a comparison against a missing number is
"unknown", and unknown never matches, even behind `not`. `not rsi < 40` on a
row without an RSI is therefore no match instead of a surprise hit.
"""
from __future__ import annotations

import difflib
import math
import re
import statistics
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

from .. import db

MAX_LEN = 600
MAX_DEPTH = 25
MAX_SAVED = 60
KV_KEY = "screen:saved"


class ScreenError(ValueError):
    """A query that can't be understood; `pos`/`length` point at the culprit."""

    def __init__(self, msg: str, pos: int = 0, length: int = 1):
        super().__init__(msg)
        self.msg, self.pos, self.length = msg, pos, max(1, length)

    def as_dict(self) -> dict:
        return {"msg": self.msg, "pos": self.pos, "length": self.length}


# ----------------------------------------------------------------- fields ---
def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _norm(s: Any) -> str:
    return re.sub(r"[\s_\-]+", " ", str(s).strip().lower())


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    type: str                                   # num | text | list | bool
    group: str
    get: Callable[[dict, dict], Any]            # (row, context) -> value or None
    desc: str = ""
    aliases: tuple[str, ...] = ()
    choices: tuple[str, ...] = ()               # allowed values; ordered low to high if `ordered`
    ordered: bool = False
    open_choices: bool = False                  # choices are suggestions only
    ctx: bool = False                           # needs the context (portfolio, streaks…)
    term: str = ""


def _row(k: str):
    return lambda r, c: _num(r.get(k))


def _tech(k: str):
    return lambda r, c: _num((r.get("tech") or {}).get(k))


def _comp(k: str):
    def get(r, c):
        v = _num((r.get("components") or {}).get(k))
        return None if v is None else v * 100
    return get


def _flag(k: str):
    return lambda r, c: None if r.get(k) is None else bool(r.get(k))


def _div(a, b):
    a, b = _num(a), _num(b)
    return a / b if a is not None and b else None


def _tech_word(k: str, none: str | None = "none"):
    """Text from the technical snapshot; `none` when it exists but nothing fired."""
    def get(r, c):
        t = r.get("tech")
        if not t:
            return None
        return _norm(t[k]) if t.get(k) else none
    return get


def _trend(r, c):
    lab = (r.get("tech") or {}).get("trend_label")
    return {"uptrend": "up", "downtrend": "down", "mixed": "mixed"}.get(_norm(lab)) if lab else None


def days_to_earnings(r: dict, now: datetime | None = None) -> int | None:
    """Calendar days (New York time) to the next report; None once it has passed."""
    ts = _num(r.get("earnings_date"))
    if not ts or ts <= 0:
        return None
    from . import market_calendar as mc
    try:
        d = (mc.to_et(datetime.fromtimestamp(ts, timezone.utc)).date()
             - mc.to_et(now or datetime.now(timezone.utc)).date()).days
    except (OverflowError, OSError, ValueError):
        return None
    return d if d >= 0 else None


def _upside(r, c):
    x = _div(r.get("target_mean"), r.get("price"))
    return None if x is None or x <= 0 else (x - 1) * 100


def _mention_change(r, c):
    x = _div(r.get("velocity_mentions", r.get("mentions")), r.get("prior_mentions"))
    return None if x is None else (x - 1) * 100


def _bull_share(r, c):
    b, s = _num(r.get("explicit_bull")) or 0, _num(r.get("explicit_bear")) or 0
    return b / (b + s) * 100 if b + s else None


def _pillar(k: str):
    return lambda r, c: _num(((r.get("quality") or {}).get("pillars") or {}).get(k))


def _streak(r, c):
    s = (c.get("streaks") or {}).get(r.get("ticker"))
    return _num(s.get("buy_streak_days")) if s else None


def _member(name: str):
    def get(r, c):
        s = c.get(name)
        return None if s is None else r.get("ticker") in s
    return get


SECTORS = ("technology", "communication services", "consumer cyclical", "consumer defensive", "energy",
           "financial services", "healthcare", "industrials", "basic materials", "real estate", "utilities")
SECTOR_ALIAS = {
    "tech": "technology", "it": "technology", "information technology": "technology",
    "comms": "communication services", "communications": "communication services", "media": "communication services",
    "discretionary": "consumer cyclical", "consumer discretionary": "consumer cyclical", "cyclical": "consumer cyclical",
    "staples": "consumer defensive", "consumer staples": "consumer defensive", "defensive": "consumer defensive",
    "financial": "financial services", "financials": "financial services", "finance": "financial services", "banks": "financial services",
    "health": "healthcare", "health care": "healthcare", "industrial": "industrials", "materials": "basic materials",
    "realestate": "real estate", "reit": "real estate", "reits": "real estate", "utility": "utilities",
}
SOURCES = ("reddit", "apewisdom", "stocktwits", "news", "x", "tiktok", "youtube")
RATINGS = ("avoid", "neutral", "watch", "buy", "strong buy")
TIERS = ("moderate", "elevated", "high", "extreme")
FLAGS = ("nano cap", "micro cap", "illiquid", "unprofitable", "cash burn", "high debt", "extreme valuation",
         "shrinking", "low coverage", "no data")


def _sector(r, c):
    s = _norm(r.get("sector") or "")
    return SECTOR_ALIAS.get(s, s) or None


def _text(k):
    return lambda r, c: _norm(r[k]) if r.get(k) else None


def _list(k):
    return lambda r, c: None if r.get(k) is None else [_norm(x) for x in r[k]]


F = Field
_ALL = [
    # score
    F("score", "Signal score", "num", "Score", _row("score"), "0-100 blend of the six components", ("signal",), term="signal_score"),
    F("rating", "Rating", "text", "Score", _text("rating"), "avoid < neutral < watch < buy < strong buy", choices=RATINGS, ordered=True, term="rating"),
    F("capped", "Rating capped", "bool", "Score", lambda r, c: bool(r.get("rating_capped")), "A Buy that the quality gate held at Watch", term="rating_cap"),
    F("volume_score", "Mention volume score", "num", "Score", _comp("mention_volume"), "0-100 component", ("mention_volume",)),
    F("velocity_score", "Mention velocity score", "num", "Score", _comp("mention_velocity"), "0-100 component, 50 = flat", ("mention_velocity",)),
    F("social_score", "Social sentiment score", "num", "Score", _comp("social_sentiment"), "0-100 component, 50 = neutral"),
    F("news_score", "News sentiment score", "num", "Score", _comp("news_sentiment"), "0-100 component, 50 = neutral"),
    F("momentum_score", "Price momentum score", "num", "Score", _comp("price_momentum"), "0-100 component, 50 = flat", ("price_momentum",)),
    F("smart_score", "Smart money score", "num", "Score", _comp("smart_money"), "0-100 component, 50 = nothing seen"),
    F("streak", "Buy streak (days)", "num", "Score", _streak, "Scan days in a row rated Buy or better", ("streak_days", "buy_streak"), ctx=True, term="signal_streak"),
    # crowd
    F("mentions", "Mentions", "num", "Crowd", _row("mentions"), "This scan, all sources", term="mention_volume"),
    F("prior_mentions", "Comparable mentions a day ago", "num", "Crowd", _row("prior_mentions")),
    F("velocity", "Mention velocity (x)", "num", "Crowd", lambda r, c: _div(r.get("velocity_mentions", r.get("mentions")), r.get("prior_mentions")), "Mentions ÷ matched source counts a day ago. 2 = doubled", ("mention_ratio",), term="mention_velocity"),
    F("mention_change", "Mention change %", "num", "Crowd", _mention_change, "vs the previous scan"),
    F("spike", "Mention spike", "bool", "Crowd", _flag("velocity_spike"), "Mentions at least doubled", ("velocity_spike",)),
    F("sentiment", "Social sentiment", "num", "Crowd", _row("social_sentiment"), "-1 bearish to +1 bullish", ("social", "social_sentiment"), term="sentiment"),
    F("news", "News sentiment", "num", "Crowd", _row("news_sentiment"), "-1 to +1", ("news_sentiment",), term="sentiment"),
    F("bull_share", "StockTwits bulls %", "num", "Crowd", _bull_share, "Bullish ÷ all tagged messages", ("bulls",), term="bull_bear"),
    F("degen_mentions", "Degen-sub mentions", "num", "Crowd", _row("degen_mentions")),
    F("engagement", "Engagement", "num", "Crowd", _row("engagement"), "Likes and upvotes on X, TikTok, YouTube"),
    F("sources", "Number of sources", "num", "Crowd", lambda r, c: None if r.get("sources") is None else float(len(r["sources"])), "How many platforms mention it", ("source_count",)),
    F("source", "Seen on", "list", "Crowd", _list("sources"), "source = tiktok", choices=SOURCES),
    F("sub", "Subreddit", "list", "Crowd", _list("subs"), "sub = wallstreetbets", ("subreddit", "subs")),
    F("trending", "Trending on StockTwits", "bool", "Crowd", _flag("is_trending_stocktwits")),
    # smart money
    F("smart", "Smart money", "num", "Smart money", _row("smart_money"), "-1 to +1, 0 = nothing seen", ("smart_money",), term="smart_money"),
    F("momentum", "Momentum", "num", "Price", _row("momentum"), "-1 to +1 from 1-week, 1-month and 3-month returns", ("momo",), term="momentum"),
    F("unusual", "Unusual option prints", "num", "Smart money", lambda r, c: _num((r.get("options") or {}).get("unusual_count")), "", ("unusual_options",), term="unusual_options"),
    F("cp_ratio", "Call/put ratio", "num", "Smart money", lambda r, c: _num((r.get("options") or {}).get("call_put_ratio")), "", ("call_put",), term="cp_ratio"),
    F("flow_skew", "Option flow skew", "num", "Smart money", lambda r, c: _num((r.get("options") or {}).get("flow_skew")), "-1 puts to +1 calls", term="flow_skew"),
    F("upside", "Upside to analyst target %", "num", "Smart money", _upside, "", ("target_upside",), term="analyst"),
    F("dilution", "Dilution filing", "bool", "Smart money", _flag("dilution_risk"), "Recent S-1/S-3/424B", term="dilution"),
    # company
    F("quality", "Investor score", "num", "Company", _row("quality_score"), "0-100 from fundamentals", ("investor", "investor_score", "quality_score"), term="quality_score"),
    F("profitability", "Profitability pillar", "num", "Company", _pillar("profitability")),
    F("flag", "Quality flag", "list", "Company", lambda r, c: None if not r.get("quality") else [_norm(x) for x in r["quality"].get("flags") or []], "flag = unprofitable", ("flags",), FLAGS),
    F("market_cap", "Market cap", "num", "Company", _row("market_cap"), "Accepts 10b, 500m", ("cap", "mcap", "marketcap"), term="market_cap"),
    F("float", "Share float", "num", "Company", _row("shares_float"), "Accepts 50m", ("shares_float",), term="float"),
    F("short", "Short % of float", "num", "Company", _row("short_pct_float"), "", ("short_pct", "short_interest", "short_pct_float"), term="short_interest"),
    F("sector", "Sector", "text", "Company", _sector, "tech, energy, health…", choices=SECTORS, open_choices=True),
    F("earnings", "Days to earnings", "num", "Company", lambda r, c: days_to_earnings(r), "Calendar days; missing once the report is out", ("days_to_earnings", "earnings_days"), term="eps"),
    # price & technicals
    F("price", "Price", "num", "Price", _row("price")),
    F("day", "Day change %", "num", "Price", _row("day_change_pct"), "", ("day_change", "chg_1d", "day_change_pct")),
    F("week", "1-week change %", "num", "Price", _row("chg_5d"), "", ("chg_5d", "chg_1w")),
    F("month", "1-month change %", "num", "Price", _row("chg_1mo"), "", ("chg_1mo", "chg_1m")),
    F("rel_volume", "Relative volume", "num", "Price", _row("rel_volume"), "Volume ÷ 30-day average", ("rvol", "relvol"), term="rel_volume"),
    F("rsi", "RSI (14)", "num", "Technical", _tech("rsi"), "Below 30 stretched down, above 70 stretched up", term="rsi"),
    F("trend", "Trend", "text", "Technical", _trend, "up, mixed or down", choices=("down", "mixed", "up"), ordered=True, term="trend_votes"),
    F("vs_sma20", "vs 20-day average %", "num", "Technical", _tech("vs_sma20"), "", ("vs_20d", "sma20")),
    F("vs_sma50", "vs 50-day average %", "num", "Technical", _tech("vs_sma50"), "", ("vs_50d", "sma50")),
    F("vs_sma200", "vs 200-day average %", "num", "Technical", _tech("vs_sma200"), "", ("vs_200d", "sma200")),
    F("from_high", "From 52-week high %", "num", "Technical", _tech("from_high"), "0 at the high, -20 = 20% below"),
    F("from_low", "From 52-week low %", "num", "Technical", _tech("from_low")),
    F("range_pos", "Place in 52-week range", "num", "Technical", _tech("range_pos"), "0 low, 100 high"),
    F("rs", "Ahead of SPY, 1 month (pts)", "num", "Technical", _tech("rs_1m"), "Return minus SPY's", ("rs_1m",), term="relative_strength"),
    F("rs_3m", "Ahead of SPY, 3 months (pts)", "num", "Technical", _tech("rs_3m"), term="relative_strength"),
    F("atr", "ATR %", "num", "Technical", _tech("atr_pct"), "Typical daily range as % of price", ("atr_pct",), term="atr"),
    F("vol", "Volatility % (30d, annual)", "num", "Technical", _tech("vol30"), "", ("volatility", "vol30"), term="volatility"),
    F("vol_ratio", "Volume vs 20-day average", "num", "Technical", _tech("vol_ratio")),
    F("bb_pos", "Bollinger position", "num", "Technical", _tech("bb_pos"), "0 lower band, 1 upper band"),
    F("bb_squeeze", "Bollinger squeeze", "bool", "Technical", lambda r, c: None if (r.get("tech") or {}).get("squeeze") is None else bool(r["tech"]["squeeze"]), "Bands unusually tight"),
    F("macd", "MACD side", "text", "Technical", _tech_word("macd", None), "bull or bear", choices=("bear", "bull")),
    F("macd_flip", "MACD flipped (5 days)", "text", "Technical", _tech_word("macd_flip"), "up, down or none", choices=("up", "down", "none")),
    F("cross", "50/200-day cross (20 days)", "text", "Technical", _tech_word("cross"), "golden, death or none", choices=("golden", "death", "none")),
    # risk & mine
    F("degen", "Degen play", "bool", "Risk & mine", _flag("is_degen"), "Flagged as a high-risk meme setup", ("is_degen",), term="degen"),
    F("risk", "Risk score", "num", "Risk & mine", _row("risk_score"), "0-100, higher is riskier", ("risk_score",), term="risk_tier"),
    F("risk_tier", "Risk tier", "text", "Risk & mine", _text("risk_tier"), "", ("tier",), TIERS, True, term="risk_tier"),
    F("held", "In my portfolio", "bool", "Risk & mine", _member("held"), ctx=True),
    F("watched", "On my watchlist", "bool", "Risk & mine", _member("watched"), "", ("watching",), ctx=True),
    F("new", "New since last scan", "bool", "Risk & mine", _member("new"), ctx=True),
    F("ticker", "Ticker", "text", "Risk & mine", _text("ticker"), "ticker in (NVDA, AMD)", ("symbol",)),
    F("name", "Company name", "text", "Risk & mine", _text("name"), 'name contains "bank"'),
]
FIELDS: dict[str, Field] = {f.key: f for f in _ALL}
_LOOKUP: dict[str, Field] = {n: f for f in _ALL for n in (f.key, *f.aliases)}


def catalogue(rows: list[dict] | None = None, ctx: dict | None = None) -> list[dict]:
    """The field list for autocomplete. With rows, each number also gets its
    range in this scan, so you can see whether `rsi < 30` could ever hit."""
    out = []
    for f in _ALL:
        d = {"key": f.key, "label": f.label, "type": f.type, "group": f.group, "desc": f.desc,
             "aliases": list(f.aliases), "choices": list(f.choices), "ordered": f.ordered, "term": f.term}
        if rows:
            xs = [v for r in rows if (v := f.get(r, ctx or {})) is not None]
            d["known"], d["of"] = len(xs), len(rows)
            if f.type == "num" and xs:
                xs.sort()
                d["min"], d["med"], d["max"] = round(xs[0], 2), round(statistics.median(xs), 2), round(xs[-1], 2)
        out.append(d)
    return out


# -------------------------------------------------------------- tokeniser ---
_TOKEN = re.compile(r"""
    (?P<ws>\s+)
  | (?P<str>"[^"]*"|'[^']*')
  | (?P<num>\$?(?:\d+(?:\.\d+)?|\.\d+)(?P<unit>bn|mm|[kmbtdx%])?(?![A-Za-z0-9_.]))
  | (?P<word>[A-Za-z0-9_][A-Za-z0-9_.]*)
  | (?P<op><=|>=|!=|<>|==|&&|\|\||[<>=!~+\-*/(),])
""", re.X | re.I)
_UNIT = {"k": 1e3, "m": 1e6, "mm": 1e6, "b": 1e9, "bn": 1e9, "t": 1e12, "d": 1.0, "x": 1.0, "%": 1.0}
_KEYWORDS = {"and", "or", "not", "in", "is", "between", "contains"}


@dataclass
class Tok:
    kind: str           # num | str | word | kw | op | end
    val: Any
    pos: int
    end: int
    raw: str


def tokenize(text: str) -> list[Tok]:
    out, i = [], 0
    while i < len(text):
        m = _TOKEN.match(text, i)
        if not m:
            ch = text[i]
            if ch in "\"'":
                raise ScreenError("This quote is never closed.", i, len(text) - i)
            raise ScreenError(f"“{ch}” isn't something a screen understands.", i)
        kind, raw = m.lastgroup, m.group()
        if kind == "unit":
            kind = "num"
        if kind == "num":
            unit = (m.group("unit") or "").lower()
            digits = raw.lstrip("$")
            digits = digits[:len(digits) - len(unit)] if unit else digits
            out.append(Tok("num", float(digits) * _UNIT.get(unit, 1.0), i, m.end(), raw))
        elif kind == "str":
            out.append(Tok("str", raw[1:-1], i, m.end(), raw))
        elif kind == "word":
            low = raw.lower()
            out.append(Tok("kw" if low in _KEYWORDS else "word", low if low in _KEYWORDS else raw, i, m.end(), raw))
        elif kind == "op":
            v = {"&&": "and", "||": "or", "!": "not"}.get(raw)
            out.append(Tok("kw", v, i, m.end(), raw) if v else
                       Tok("op", {"==": "=", "<>": "!=", "~": "contains"}.get(raw, raw), i, m.end(), raw))
        i = m.end()
    out.append(Tok("end", None, len(text), len(text), ""))
    return out


# ----------------------------------------------------------------- parser ---
@dataclass
class Node:
    type: str                                    # num | text | list | bool
    fn: Callable[[dict, dict], Any]
    pos: int
    end: int
    field: Field | None = None


_CMP: dict[str, Callable[[Any, Any], bool]] = {
    "<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
    "=": lambda a, b: a == b, "!=": lambda a, b: a != b}


def _close(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


class _Parser:
    def __init__(self, text: str):
        self.text, self.toks, self.i, self.depth = text, tokenize(text), 0, 0
        self.fields: set[str] = set()
        self.warnings: list[str] = []

    @property
    def t(self) -> Tok:
        return self.toks[self.i]

    def take(self) -> Tok:
        t = self.toks[self.i]
        self.i += 1
        return t

    def is_op(self, *ops: str) -> bool:
        return self.t.kind == "op" and self.t.val in ops

    def is_kw(self, *kws: str) -> bool:
        return self.t.kind == "kw" and self.t.val in kws

    def fail(self, msg: str, tok: Tok | None = None) -> ScreenError:
        t = tok or self.t
        return ScreenError(msg, t.pos, t.end - t.pos)

    def need_bool(self, n: Node) -> Node:
        if n.type == "bool":
            return n
        src = self.text[n.pos:n.end]
        eg = f"{n.field.key} > 60" if n.field and n.type == "num" else f"{n.field.key} = …" if n.field else "score > 60"
        raise ScreenError(f"“{src}” needs a comparison here, for example {eg}.", n.pos, n.end - n.pos)

    # or < and < not < comparison < + - < * / < unary minus < value
    def parse(self) -> tuple[Node, list[Node]]:
        if self.t.kind == "end":
            raise ScreenError("Type a condition, for example score > 60.", 0)
        n, parts = self.or_()
        self.need_bool(n)
        if self.t.kind != "end":
            t = self.t
            if t.kind == "op" and t.val == ")":
                raise self.fail("This closing bracket has no matching opening one.")
            raise self.fail(f"Didn't expect “{t.raw}” here. Join conditions with and / or.")
        return n, parts

    def or_(self) -> tuple[Node, list[Node]]:
        n, parts = self.and_()
        if not self.is_kw("or"):
            return n, parts
        items = [self.need_bool(n)]
        while self.is_kw("or"):
            self.take()
            items.append(self.need_bool(self.and_()[0]))

        def fn(r, c):
            unknown = False
            for x in items:
                v = x.fn(r, c)
                if v:
                    return True
                unknown |= v is None
            return None if unknown else False
        node = Node("bool", fn, items[0].pos, items[-1].end)
        return node, [node]

    def and_(self) -> tuple[Node, list[Node]]:
        n = self.not_()
        if not self.is_kw("and"):
            return n, [n]
        items = [self.need_bool(n)]
        while self.is_kw("and"):
            self.take()
            items.append(self.need_bool(self.not_()))

        def fn(r, c):
            unknown = False
            for x in items:
                v = x.fn(r, c)
                if v is None:
                    unknown = True
                elif not v:
                    return False
            return None if unknown else True
        return Node("bool", fn, items[0].pos, items[-1].end), items

    def deeper(self) -> None:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise self.fail("That's nested too deeply.")

    def not_(self) -> Node:
        if not self.is_kw("not"):
            return self.cmp()
        t = self.take()
        self.deeper()
        n = self.need_bool(self.not_())
        self.depth -= 1

        def fn(r, c):
            v = n.fn(r, c)
            return None if v is None else not v
        return Node("bool", fn, t.pos, n.end)

    def cmp(self) -> Node:
        a = self.add()
        neg = False
        if self.is_kw("not"):
            nxt = self.toks[self.i + 1]
            if nxt.kind == "kw" and nxt.val in ("in", "contains", "between") or nxt.val == "contains":
                self.take()
                neg = True
        if self.is_kw("is"):
            return self.is_(a)
        if self.is_kw("in"):
            n = self.in_(a)
        elif self.is_kw("between"):
            n = self.between(a)
        elif self.is_kw("contains") or self.is_op("contains"):
            n = self.contains(a)
        elif self.is_op("<", "<=", ">", ">=", "=", "!="):
            n = self.compare(a, self.take())
            if self.is_op("<", "<=", ">", ">=", "=", "!="):
                raise self.fail("Chained comparisons aren't supported. Use between, for example rsi between 30 and 50.")
        else:
            return a
        if not neg:
            return n
        return Node("bool", lambda r, c: None if (v := n.fn(r, c)) is None else not v, a.pos, n.end)

    def compare(self, a: Node, op: Tok) -> Node:
        if a.type in ("text", "list"):
            if a.type == "list" and op.val not in ("=", "!="):
                raise self.fail(f"“{a.field.key}” is a list of names, so use = or in with it.", op)
            v, end = self.word_value(a.field)
            if op.val not in ("=", "!="):
                if not a.field.ordered:
                    raise self.fail(f"“{a.field.key}” is text, so use =, != or contains with it.", op)
                order = a.field.choices
                k, f = order.index(v), _CMP[op.val]
                return Node("bool", lambda r, c: None if (x := a.fn(r, c)) not in order else f(order.index(x), k), a.pos, end)
            return Node("bool", self.member(a, (v,), op.val == "!="), a.pos, end)
        b = self.add()
        if a.type == "bool":
            if b.type != "bool" or op.val not in ("=", "!="):
                raise ScreenError("That's a yes/no field. Use it on its own, or with = yes / = no.", b.pos, b.end - b.pos)
        elif b.type != "num":
            raise ScreenError(f"“{self.text[a.pos:a.end]}” is a number, so compare it with a number.", b.pos, b.end - b.pos)
        f = _CMP[op.val]
        if a.type == "num" and op.val in ("=", "!="):
            f = _close if op.val == "=" else (lambda x, y: not _close(x, y))

        def fn(r, c):
            x, y = a.fn(r, c), b.fn(r, c)
            return None if x is None or y is None else f(x, y)
        return Node("bool", fn, a.pos, b.end)

    @staticmethod
    def member(a: Node, vals: tuple, neg: bool = False):
        def fn(r, c):
            x = a.fn(r, c)
            if x is None:
                return None
            hit = any(v in x for v in vals) if a.type == "list" else x in vals
            return hit != neg
        return fn

    def word_value(self, fld: Field) -> tuple[str, int]:
        """The text on the right of `sector = …`: quoted, or bare words up to the next and/or/bracket."""
        t = self.t
        if t.kind == "str":
            self.take()
            raw, end = t.val, t.end
        elif t.kind in ("word", "num"):
            start = t.pos
            while self.t.kind in ("word", "num") or (self.is_op("-", "/") and self.toks[self.i + 1].kind in ("word", "num")):
                end = self.take().end
            raw = self.text[start:end]
        else:
            eg = fld.choices[0] if fld.choices else "nvda" if fld.key == "ticker" else "…"
            raise self.fail(f"Expected a value for “{fld.key}”, for example {eg}.")
        v = _norm(raw)
        if fld.key == "sector":
            v = SECTOR_ALIAS.get(v, v)
        if fld.key == "sub" and v.startswith("r/"):
            v = v[2:]
        if fld.choices and v not in fld.choices:
            if fld.open_choices:
                self.warnings.append(f"“{raw}” isn't one of the usual {fld.key} names.")
            else:
                raise ScreenError(f"{fld.label} can be {', '.join(fld.choices)}.", t.pos, end - t.pos)
        return v, end

    def in_(self, a: Node) -> Node:
        t = self.take()
        if a.type == "bool":
            raise self.fail("“in” works with text and numbers, not yes/no fields.", t)
        if not self.is_op("("):
            raise self.fail("“in” needs a list in brackets, for example sector in (tech, energy).")
        self.take()
        vals = []
        while True:
            if a.type == "num":
                n = self.add()
                if n.type != "num":
                    raise ScreenError("Expected a number in this list.", n.pos, n.end - n.pos)
                vals.append(n)
            else:
                vals.append(self.word_value(a.field)[0])
            if self.is_op(","):
                self.take()
                continue
            if self.is_op(")"):
                end = self.take().end
                break
            raise self.fail("Expected a comma or a closing bracket in this list.")
        if a.type != "num":
            return Node("bool", self.member(a, tuple(vals)), a.pos, end)

        def fn(r, c):
            x = a.fn(r, c)
            if x is None:
                return None
            ys = [n.fn(r, c) for n in vals]
            return True if any(y is not None and _close(x, y) for y in ys) else None if None in ys else False
        return Node("bool", fn, a.pos, end)

    def between(self, a: Node) -> Node:
        t = self.take()
        if a.type != "num":
            raise self.fail("“between” only works on numbers.", t)
        lo = self.add()
        if not self.is_kw("and"):
            raise self.fail("“between” needs two numbers, for example rsi between 30 and 50.")
        self.take()
        hi = self.add()
        for n in (lo, hi):
            if n.type != "num":
                raise ScreenError("“between” needs numbers on both sides.", n.pos, n.end - n.pos)

        def fn(r, c):
            x, p, q = a.fn(r, c), lo.fn(r, c), hi.fn(r, c)
            return None if None in (x, p, q) else min(p, q) <= x <= max(p, q)
        return Node("bool", fn, a.pos, hi.end)

    def contains(self, a: Node) -> Node:
        t = self.take()
        if a.type not in ("text", "list"):
            raise self.fail("“contains” only works on text.", t)
        v = self.t
        if v.kind not in ("str", "word", "num"):
            raise self.fail("Expected some text to look for.")
        self.take()
        needle = _norm(v.val if v.kind == "str" else v.raw)
        if not needle:
            raise self.fail("There's nothing to look for between these quotes.", v)

        def fn(r, c):
            x = a.fn(r, c)
            return None if x is None else any(needle in s for s in x) if a.type == "list" else needle in x
        return Node("bool", fn, a.pos, v.end)

    def is_(self, a: Node) -> Node:
        self.take()
        neg = False
        if self.is_kw("not"):
            self.take()
            neg = True
        t = self.take() if self.t.kind == "word" else None
        w = t.val.lower() if t else ""
        if w in ("missing", "null", "unknown", "empty"):
            want = True
        elif w in ("known", "there"):
            want = False
        else:
            raise self.fail("After “is”, write missing or known. For values use =.", t)
        want = want != neg
        return Node("bool", lambda r, c: (a.fn(r, c) is None) == want, a.pos, t.end)

    def arith(self, a: Node, b: Node, op: str) -> Node:
        for n in (a, b):
            if n.type != "num":
                raise ScreenError(f"“{self.text[n.pos:n.end]}” isn't a number, so it can't be used in a calculation.",
                                  n.pos, n.end - n.pos)

        def fn(r, c):
            x, y = a.fn(r, c), b.fn(r, c)
            if x is None or y is None or (op == "/" and y == 0):
                return None
            v = x + y if op == "+" else x - y if op == "-" else x * y if op == "*" else x / y
            return v if math.isfinite(v) else None
        return Node("num", fn, a.pos, b.end)

    def add(self) -> Node:
        n = self.mul()
        while self.is_op("+", "-"):
            op = self.take().val
            n = self.arith(n, self.mul(), op)
        return n

    def mul(self) -> Node:
        n = self.unary()
        while self.is_op("*", "/"):
            op = self.take().val
            n = self.arith(n, self.unary(), op)
        return n

    def unary(self) -> Node:
        if self.is_op("-", "+"):
            t = self.take()
            self.deeper()
            n = self.unary()
            self.depth -= 1
            if n.type != "num":
                raise ScreenError("A minus sign needs a number after it.", n.pos, n.end - n.pos)
            if t.val == "+":
                return n
            return Node("num", lambda r, c: None if (v := n.fn(r, c)) is None else -v, t.pos, n.end)
        return self.value()

    def value(self) -> Node:
        t = self.take()
        if t.kind == "num":
            v = t.val
            return Node("num", lambda r, c: v, t.pos, t.end)
        if t.kind == "op" and t.val == "(":
            self.deeper()
            n, _ = self.or_()
            self.depth -= 1
            if not self.is_op(")"):
                raise self.fail("This bracket is never closed.", t) if self.t.kind == "end" else \
                    self.fail(f"Expected a closing bracket before “{self.t.raw}”.")
            end = self.take().end
            return Node(n.type, n.fn, t.pos, end, n.field)
        if t.kind == "word":
            low = t.val.lower()
            f = _LOOKUP.get(low)
            if f:
                self.fields.add(f.key)
                return Node(f.type, f.get, t.pos, t.end, f)
            if low in ("true", "yes", "false", "no"):
                b = low in ("true", "yes")
                return Node("bool", lambda r, c: b, t.pos, t.end)
            near = difflib.get_close_matches(low, _LOOKUP, n=2, cutoff=0.6)
            hint = f" Did you mean {' or '.join(near)}?" if near else ""
            raise self.fail(f"There's no field called “{t.raw}”.{hint}", t)
        if t.kind == "str":
            raise self.fail("Start with a field name, then the text: name contains \"bank\".", t)
        self.i -= 1
        if t.kind == "end":
            raise ScreenError("The screen stops short. Something is missing at the end.", max(0, len(self.text.rstrip()) - 1))
        raise self.fail(f"Expected a field or a number, not “{t.raw}”.", t)


class Screen:
    def __init__(self, text: str):
        text = (text or "").replace("\n", " ").replace("\t", " ")
        if len(text) > MAX_LEN:
            raise ScreenError(f"Screens can be up to {MAX_LEN} characters.", MAX_LEN)
        p = _Parser(text)
        self.text = text.strip()
        self._node, parts = p.parse()
        self.fields = sorted(p.fields)
        self.warnings = p.warnings
        self.clauses = [(text[n.pos:n.end], n.fn) for n in parts]
        self.needs_context = any(FIELDS[f].ctx for f in self.fields)

    def _ctx(self, ctx: dict | None) -> dict:
        return ctx if ctx is not None else context() if self.needs_context else {}

    def test(self, row: dict, ctx: dict | None = None) -> bool | None:
        return self._node.fn(row, self._ctx(ctx))

    def match(self, row: dict, ctx: dict | None = None) -> bool:
        return self.test(row, ctx) is True

    def missing(self, row: dict, ctx: dict | None = None) -> list[str]:
        c = self._ctx(ctx)
        return [f for f in self.fields if FIELDS[f].get(row, c) is None]


def compile(text: str) -> Screen:  # noqa: A001 - reads well as screener.compile()
    """Parse a query. Raises ScreenError with the position of the problem."""
    return Screen(text)


# ---------------------------------------------------------------- context ---
_ctx_memo: dict[str, Any] = {}


def last_scans() -> tuple[list[dict], list[dict], str | None]:
    """(newest scan, the one before it, when that ran). A live scan is never
    compared with one made from the sample data; the older list is empty then."""
    from .explain import NOT_DEMO
    cur, prev, meta = db.last_two_scans("full")
    with db.get_conn() as conn:
        real = [r["real"] for r in conn.execute(f"SELECT {NOT_DEMO} AS real FROM scans s WHERE s.kind='full' ORDER BY s.id DESC LIMIT 2")]
    if len(real) < 2 or real[0] != real[1]:
        return cur, [], None
    return cur, prev, meta.get("prev_ran_at")


def context(max_age: float = 20.0) -> dict:
    """What a row doesn't know about itself: holdings, watchlist, streaks, newcomers."""
    key = str(db.DB_PATH)
    hit = _ctx_memo.get("v")
    if hit and _ctx_memo.get("k") == key and time.time() - _ctx_memo["t"] < max_age:
        return hit
    from . import desk
    out: dict[str, Any] = {"held": {h["ticker"] for h in db.list_holdings()},
                           "watched": {w["ticker"] for w in db.list_watch()}, "streaks": {}, "new": None}
    try:
        out["streaks"] = desk.streaks().get("tickers") or {}
        cur, prev, _ = last_scans()
        if cur and prev:
            out["new"] = {r["ticker"] for r in cur} - {r["ticker"] for r in prev}
    except Exception:
        pass
    _ctx_memo.update(k=key, t=time.time(), v=out)
    return out


# -------------------------------------------------------------------- run ---
def run(text: str, rows: Iterable[dict], ctx: dict | None = None, prev: Iterable[dict] | None = None) -> dict:
    """Matches plus the numbers that explain them: how many rows pass each
    condition, who misses by one condition, and what entered or left since `prev`."""
    s = compile(text)
    rows = [r for r in rows if r.get("ticker")]
    c = s._ctx(ctx)
    hits, near, unknown = [], [], 0
    funnel = [{"text": t, "pass": 0, "fail": 0, "unknown": 0, "left": 0} for t, _ in s.clauses]
    miss: dict[str, int] = {}
    for r in rows:
        v = s.test(r, c)
        res = [fn(r, c) for _, fn in s.clauses]
        alive = True
        for f, x in zip(funnel, res):
            f["pass" if x else "unknown" if x is None else "fail"] += 1
            alive = alive and x is True
            f["left"] += alive
        for k in s.missing(r, c):
            miss[k] = miss.get(k, 0) + 1
        if v is True:
            hits.append(r)
            continue
        unknown += v is None
        bad = [i for i, x in enumerate(res) if x is not True]
        if len(res) > 1 and len(bad) == 1:
            near.append({"ticker": r["ticker"], "score": r.get("score"), "is_degen": bool(r.get("is_degen")),
                         "clause": s.clauses[bad[0]][0], "unknown": res[bad[0]] is None})
    out = {"ok": True, "q": s.text, "tickers": [r["ticker"] for r in hits], "count": len(hits), "total": len(rows),
           "degen_count": sum(1 for r in hits if r.get("is_degen")), "unknown": unknown, "funnel": funnel,
           "near": sorted(near, key=lambda x: (x["unknown"], -(x["score"] or 0)))[:12], "fields": s.fields, "warnings": s.warnings,
           "missing": [{"key": k, "label": FIELDS[k].label, "n": n} for k, n in sorted(miss.items(), key=lambda kv: -kv[1])]}
    if prev is not None:
        # membership fields describe today, so both scans are judged with the same context
        old = {r["ticker"] for r in prev if r.get("ticker") and s.match(r, c)}
        now = set(out["tickers"])
        out["entered"], out["left"] = sorted(now - old), sorted(old - now)
    return out


PRESETS = [
    {"id": "p-pullback", "name": "Quality pullback", "q": "quality >= 65 and trend >= mixed and rsi < 50 and from_high < -5",
     "why": "Solid businesses that aren't in a downtrend but have cooled off from their high."},
    {"id": "p-quiet", "name": "Quiet accumulation", "q": "smart > 0.1 and not spike and week between -5 and 5",
     "why": "Insiders, Congress or option flow lean bullish while price and chatter stay calm."},
    {"id": "p-crowded", "name": "Crowded and overbought", "q": "volume_score > 60 and rsi > 70 and sentiment > 0.2",
     "why": "Everyone is talking, everyone is bullish and the price is already stretched."},
    {"id": "p-squeeze", "name": "Squeeze watch", "q": "short >= 15 and (velocity >= 1.5 or rel_volume >= 1.5)",
     "why": "Heavily shorted with attention or volume picking up. Can go violently either way."},
    {"id": "p-backed", "name": "Backed by the business", "q": "rating >= buy and quality >= 65 and not degen",
     "why": "Buy-rated names where the fundamentals agree with the buzz."},
    {"id": "p-hype", "name": "Hype without substance", "q": "volume_score > 50 and (quality < 40 or flag = unprofitable)",
     "why": "Loud names whose fundamentals are weak."},
    {"id": "p-leaders", "name": "Relative strength leaders", "q": "rs > 5 and rs_3m > 5 and trend = up",
     "why": "Beating SPY over one and three months, above their averages."},
    {"id": "p-washed", "name": "Washed out", "q": "rsi < 35 and from_high < -20 and quality >= 50",
     "why": "Sold off hard, but the business still scores as average or better."},
    {"id": "p-earn", "name": "Earnings this week", "q": "earnings <= 7", "why": "Reports within seven days, when gaps are most likely."},
    {"id": "p-mine", "name": "My names cooling off", "q": "(held or watched) and (score < 50 or trend = down)",
     "why": "Things you own or watch where the score or the trend has turned weak."},
]


# ------------------------------------------------------------ saved screens ---
_save_lock = threading.Lock()


def saved() -> list[dict]:
    v = db.kv_get(KV_KEY)
    return [s for s in v if isinstance(s, dict) and s.get("id") and s.get("q")] if isinstance(v, list) else []


def save(name: Any, q: Any, sid: Any = None) -> dict:
    """Create a screen, or change the one with this id. Raises ScreenError on bad input."""
    if not isinstance(name, str) or not name.strip():
        raise ScreenError("Give the screen a name.")
    if not isinstance(q, str):
        raise ScreenError("The screen is empty.")
    name = " ".join(name.split())
    if len(name) > 60:
        raise ScreenError("Names can be up to 60 characters.")
    s = compile(q)
    now = db.now_iso()
    with _save_lock:
        items = saved()
        if any(x["name"].lower() == name.lower() and x["id"] != sid for x in items):
            raise ScreenError(f"You already have a screen called “{name}”.")
        if sid is not None:
            it = next((x for x in items if x["id"] == sid), None)
            if not it:
                raise ScreenError("That screen no longer exists.")
            it.update(name=name, q=s.text, updated=now)
        else:
            if len(items) >= MAX_SAVED:
                raise ScreenError(f"You can keep up to {MAX_SAVED} screens. Delete one first.")
            it = {"id": uuid.uuid4().hex[:12], "name": name, "q": s.text, "created": now, "updated": now}
            items.append(it)
        db.kv_set(KV_KEY, items)
    return it


def delete(sid: str) -> bool:
    with _save_lock:
        items = saved()
        keep = [x for x in items if x["id"] != sid]
        if len(keep) == len(items):
            return False
        db.kv_set(KV_KEY, keep)
    return True


def counts(items: Iterable[dict], rows: list[dict], ctx: dict | None = None) -> list[dict]:
    """Each screen with its current match count (None if it no longer parses)."""
    c = context() if ctx is None else ctx
    out = []
    for it in items:
        try:
            s = compile(it["q"])
            out.append({**it, "count": sum(1 for r in rows if s.match(r, c))})
        except ScreenError as e:
            out.append({**it, "count": None, "error": e.msg})
    return out


def on_scan(result: dict) -> None:
    """Remember the weights each scan used, so an old score can still be taken apart exactly."""
    _ctx_memo.clear()
    from . import explain
    explain.remember_weights()
