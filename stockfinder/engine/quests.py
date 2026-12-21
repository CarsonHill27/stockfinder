"""Quests — habit achievements with an MMO coat of paint.

Every quest rewards a *good investing habit*: knowing your bankroll, writing a
plan before money moves, reading the bear case, reviewing decisions, diversifying,
learning the vocabulary. Nothing here ever rewards trading volume, number of
buys, returns, or risky behaviour (degen plays) — those are the habits that
quietly empty accounts.

Progress is computed from data the app already stores (risk settings, journal,
holdings, watchlist, Long-term settings, scans, desk questions). The few things
only the browser knows — Learn guides opened, flashcards known, pages visited —
are reported by the client and merged into ``kv`` (union / max, never reset).

Completed quest ids are remembered per mode (demo vs live) so the "Quest
complete" toast fires once. The first sync only records what's already done,
silently, so a returning user isn't spammed.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Callable

from .. import db
from ..config import CONFIG

TIERS = {"common": 10, "rare": 25, "epic": 50, "legendary": 100}
TIER_LABEL = {"common": "Common", "rare": "Rare", "epic": "Epic", "legendary": "Legendary"}
CHAINS = {"prep": "Preparation", "discipline": "Discipline", "portfolio": "Portfolio craft", "knowledge": "Knowledge"}
MAX_POSITION_PCT = 10.0
CLIENT_KEY = "quests_client"
DONE_KEY = "quests_done"
# cumulative points needed for each level (index = level - 1)
LEVELS = [0, 20, 50, 90, 140, 200, 270, 350, 440, 530, 610]
TITLES = [(1, "Fresh adventurer"), (3, "Apprentice investor"), (5, "Journeyman"), (7, "Veteran of the desk"),
          (9, "Sage of the ledger"), (11, "Legend of the long game")]

# id, name, tier, chain, icon, goal (None = computed), what to do, why it matters, where (view id)
QUESTS: list[dict] = [
    dict(id="bankroll", name="Know your bankroll", tier="common", chain="prep", icon="scale", goal=1,
         task="Set your risk account size.",
         why="Position sizing, risk-per-trade and every limit check are percentages of this number. "
             "Without it, \"how much should I put in?\" has no honest answer.",
         where="portfolio", where_label="Portfolio › Exposure › settings"),
    dict(id="map", name="Draw the map", tier="rare", chain="prep", icon="target", goal=1,
         task="Set a target allocation on Long-term.",
         why="A target mix (say 80% stocks / 20% bonds) decides what to buy next and when to rebalance, "
             "so the plan makes the call instead of the headline of the day.",
         where="invest", where_label="Long-term › Target mix"),
    dict(id="steady", name="Steady hands", tier="rare", chain="prep", icon="clock", goal=1,
         task="Set a recurring contribution plan (an amount per paycheck).",
         why="Dollar-cost averaging turns investing into a habit instead of a timing decision. Time in the "
             "market beats timing the market for almost everyone.",
         where="invest", where_label="Long-term › Paycheck plan"),
    dict(id="vault", name="Open the vault", tier="rare", chain="prep", icon="key", goal=1,
         task="Link a brokerage account (read-only).",
         why="Real positions sync in automatically, so your risk checks and concentration warnings run on "
             "what you actually own instead of what you remembered to type in.",
         where="settings", where_label="Settings › Brokerage"),
    dict(id="plan", name="Plan before you pull", tier="common", chain="discipline", icon="journal", goal=1,
         task="Write a complete trade plan before a buy: thesis, what would prove you wrong, and a stop.",
         why="Most retail losses are behavioural: chasing, no exit, oversizing. A plan written before money "
             "moves is the cheapest edge there is.",
         where="journal", where_label="Journal › New trade plan"),
    dict(id="bear", name="Ask the bear", tier="rare", chain="discipline", icon="bear", goal=1,
         task="Read the AI bear case on a plan and save it with the plan.",
         why="Confirmation bias is the default setting of the human brain. Hearing the strongest argument "
             "against you before you buy is how you find the risks you skipped.",
         where="journal", where_label="Journal › plan › Bear case"),
    dict(id="pass", name="The trade you didn't take", tier="rare", chain="discipline", icon="shield", goal=1,
         task="Log a \"pass\" decision in the Journal.",
         why="Saying no is a skill. Recording the passes lets you check later whether your filter is "
             "keeping you out of bad trades, which counting the trades you took can't show.",
         where="journal", where_label="Journal › New trade plan › Pass"),
    dict(id="feel", name="Know thyself", tier="rare", chain="discipline", icon="user", goal=5,
         task="Record how you felt on 5 journal plans (calm, FOMO, fear…).",
         why="The Journal's stats split results by emotion. Honest labels show you which moods cost you money "
             "— FOMO and revenge usually do.",
         where="journal", where_label="Journal"),
    dict(id="debrief", name="Debrief", tier="epic", chain="discipline", icon="check", goal=5,
         task="Review 5 journal entries after the fact.",
         why="Reviewing separates process from outcome. A good decision can lose money and a bad one can win; "
             "only reviews tell you which one you made.",
         where="journal", where_label="Journal › Due for review"),
    dict(id="lesson", name="Write it down", tier="epic", chain="discipline", icon="book", goal=3,
         task="Write a lesson on 3 reviewed decisions.",
         why="The cheapest lesson is the one you write down. Lessons in your own words are what you'll "
             "actually remember next time the same setup appears.",
         where="journal", where_label="Journal › Review"),
    dict(id="exits", name="Exit strategy", tier="epic", chain="discipline", icon="alerts", goal=None,
         task="Give every holding its own stop-loss or trailing stop.",
         why="Deciding where you're wrong before it happens stops a small loss becoming a big one. The app "
             "watches the levels for you and alerts when one is hit.",
         where="portfolio", where_label="Portfolio › holding › sell rules"),
    dict(id="fullcircle", name="Full circle", tier="legendary", chain="discipline", icon="rotate", goal=1,
         task="Complete one whole loop: a buy plan with the bear case read, then reviewed with your plan followed.",
         why="Plan → challenge → act → grade honestly. That loop, repeated, is what turns a beginner into an "
             "investor with a real track record.",
         where="journal", where_label="Journal"),
    dict(id="diversified", name="Don't solo the raid boss", tier="legendary", chain="portfolio", icon="layers",
         goal=None,
         task="Hold a diversified portfolio: no single stock above 10% (broad index funds are exempt).",
         why="One company's bad quarter shouldn't be your bad year. Concentration is how a single surprise "
             "wipes out months of good decisions.",
         where="portfolio", where_label="Portfolio › Exposure"),
    dict(id="stalk", name="Stalk before you strike", tier="common", chain="portfolio", icon="watch", goal=3,
         task="Keep 3 names on your watchlist with a target price or a note.",
         why="Deciding your price in advance and waiting for it beats buying whatever is moving today.",
         where="watch", where_label="Watchlist"),
    dict(id="guides", name="Study the guides", tier="common", chain="knowledge", icon="layers", goal=3,
         task="Read 3 Learn guides.",
         why="Every number in the app means something specific. Ten minutes with the guides makes every "
             "other screen make sense.",
         where="learn", where_label="Learn › Guides"),
    dict(id="cards", name="Flashcard grind", tier="rare", chain="knowledge", icon="cards", goal=15,
         task="Mark 15 flashcards as known.",
         why="Short interest, P/E, drawdown, implied move… knowing the vocabulary is what lets you read a "
             "thesis and spot a bad one.",
         where="learn", where_label="Learn › Flashcards"),
    dict(id="report", name="Check the report card", tier="common", chain="knowledge", icon="shield", goal=1,
         task="Open the strategy report card on Performance.",
         why="It answers the only question that matters about any signal: did following it actually beat "
             "just buying the S&P 500?",
         where="perf", where_label="Performance › Report card"),
    dict(id="scout", name="Scout the field", tier="common", chain="knowledge", icon="scan", goal=10,
         task="Run 10 scans.",
         why="More scans build the history that the Performance and Report card pages need to tell signal "
             "from noise.",
         where="dashboard", where_label="Scan button"),
    dict(id="counsel", name="Seek counsel", tier="rare", chain="knowledge", icon="chat", goal=1,
         task="Ask the desk for the bear case or the risks on something.",
         why="Asking \"what could go wrong?\" before \"how much could I make?\" is the habit that keeps you "
             "in the game.",
         where="desk", where_label="Ask the desk"),
]
BY_ID = {q["id"]: q for q in QUESTS}
_RISK_WORDS = ("bear", "risk", "downside", "go wrong", "wrong", "worst", "red flag", "concentrat")


# ---------------------------------------------------------------- helpers --
def _demo_mode() -> bool:
    try:
        from stockfinder import server
        return bool(getattr(server, "DEMO_MODE", False))
    except Exception:
        return False


def _key(base: str) -> str:
    return base + (":demo" if _demo_mode() else ":live")


def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def table_exists(name: str) -> bool:
    with db.get_conn() as conn:
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() \
            is not None


def _real_broker_accounts() -> int:
    """Linked brokerage accounts, ignoring the demo-mode sample (older tables may lack the demo column)."""
    try:
        with db.get_conn() as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(broker_accounts)")}
    except Exception:
        return 0
    if "demo" in cols:
        return _count("SELECT COUNT(*) FROM broker_accounts WHERE COALESCE(demo,0)=0")
    return _count("SELECT COUNT(*) FROM broker_accounts")


def _count(sql: str, args: tuple = ()) -> int:
    try:
        with db.get_conn() as conn:
            r = conn.execute(sql, args).fetchone()
        return int(r[0] or 0) if r else 0
    except Exception:
        return 0


# ----------------------------------------------------------- client state --
def client_state() -> dict:
    v = db.kv_get(_key(CLIENT_KEY))
    v = v if isinstance(v, dict) else {}
    return {"guides": sorted(set(v.get("guides") or [])), "cards": int(_num(v.get("cards")) or 0),
            "views": sorted(set(v.get("views") or []))}


def merge_client(report: dict | None) -> dict:
    """Union guides/views, max flashcards. Only short plain strings are kept."""
    cur = client_state()
    if isinstance(report, dict):
        def strs(x):
            return [str(s)[:60] for s in (x or []) if isinstance(s, (str, int))][:200] if isinstance(x, list) else []
        cur["guides"] = sorted(set(cur["guides"]) | set(strs(report.get("guides"))))
        cur["views"] = sorted(set(cur["views"]) | set(strs(report.get("views"))))
        c = _num(report.get("cards"))
        if c is not None:
            cur["cards"] = max(cur["cards"], int(min(max(c, 0), 10000)))
        db.kv_set(_key(CLIENT_KEY), cur)
    return cur


# ------------------------------------------------------------------ facts --
def _holdings_weights(quote_fn: Callable[[str], Any] | None) -> list[dict]:
    """Holdings with weight %, from live prices when we can, else cost basis (offline)."""
    hold = db.list_holdings()
    rows = []
    for h in hold:
        price = None
        if quote_fn:
            try:
                q = quote_fn(h["ticker"]) or {}
                price = _num(q.get("price"))
            except Exception:
                price = None
        price = price or _num(h.get("cost_basis")) or 0.0
        rows.append({**h, "value": price * (_num(h.get("shares")) or 0.0)})
    total = sum(r["value"] for r in rows)
    for r in rows:
        r["weight_pct"] = (r["value"] / total * 100) if total else 0.0
    return rows


def facts(quote_fn: Callable[[str], Any] | None = None, client: dict | None = None) -> dict:
    """Raw numbers the quests are judged on. Every source is optional and guarded."""
    f: dict[str, Any] = {}
    # risk account size
    try:
        from . import risk
        f["account_size"] = _num(risk.settings().get("account_size")) or 0.0
    except Exception:
        f["account_size"] = _num((CONFIG.get("risk") or {}).get("account_size")) or 0.0
    # long-term settings
    try:
        from . import investing
        s = investing.settings()
        sample = bool(s.get("targets_sample"))      # demo sample plan, not yours
        f["targets"] = 0 if sample else len(s.get("targets") or [])
        f["dca_amount"] = 0.0 if sample else (_num(s.get("dca_amount")) or 0.0)
    except Exception:
        f["targets"], f["dca_amount"] = 0, 0.0
    # brokerage links (table created by the brokerage module, if present)
    f["brokers"] = _real_broker_accounts() if table_exists("broker_accounts") else 0
    # journal
    j = {"plans": 0, "bear": 0, "pass": 0, "emotion": 0, "reviewed": 0, "lessons": 0, "fullcircle": 0}
    if table_exists("journal"):
        try:
            from . import journal
            entries = journal.list_entries()
        except Exception:
            entries = []
        for e in entries:
            action = e.get("action")
            if action == "buy" and (e.get("thesis") or "").strip() and (e.get("invalidation") or "").strip() \
                    and _num(e.get("stop")) is not None:
                j["plans"] += 1
            if (e.get("ai_bear_case") or "").strip():
                j["bear"] += 1
            if action == "pass":
                j["pass"] += 1
            if e.get("emotion"):
                j["emotion"] += 1
            if e.get("status") == "reviewed":
                j["reviewed"] += 1
                if (e.get("lesson") or "").strip():
                    j["lessons"] += 1
                if action == "buy" and (e.get("ai_bear_case") or "").strip() \
                        and (e.get("outcome") or {}).get("plan_followed") is True:
                    j["fullcircle"] += 1
    f["journal"] = j
    # holdings: sell rules + diversification
    w = _holdings_weights(quote_fn)
    try:
        from .risk import BROAD_FUNDS
    except Exception:
        BROAD_FUNDS = set()
    f["holdings"] = len(w)
    f["with_stops"] = sum(1 for h in w if _num(h.get("stop_loss_pct")) or _num(h.get("trailing_stop_pct")))
    f["within_limit"] = sum(1 for h in w if h["ticker"] in BROAD_FUNDS or h["weight_pct"] <= MAX_POSITION_PCT + 1e-9)
    f["largest"] = max(((h["ticker"], round(h["weight_pct"], 1)) for h in w
                        if h["ticker"] not in BROAD_FUNDS), key=lambda x: x[1], default=None)
    # watchlist with intent
    try:
        f["watch_planned"] = sum(1 for x in db.list_watch() if _num(x.get("target_price")) or (x.get("note") or "").strip())
    except Exception:
        f["watch_planned"] = 0
    f["scans"] = _count("SELECT COUNT(*) FROM scans WHERE kind='full'")
    # desk questions about risk
    n = 0
    if table_exists("analyst_messages"):
        try:
            with db.get_conn() as conn:
                for (c,) in conn.execute("SELECT content FROM analyst_messages WHERE role='user'"):
                    low = (c or "").lower()
                    if any(k in low for k in _RISK_WORDS):
                        n += 1
        except Exception:
            pass
    f["desk_risk_questions"] = n
    f["client"] = client if client is not None else client_state()
    return f


# --------------------------------------------------------------- evaluate --
def _progress(qid: str, f: dict) -> tuple[int, int, str]:
    """(current, goal, short progress note) for one quest."""
    j, c = f.get("journal") or {}, f.get("client") or {}
    if qid == "bankroll":
        return (1 if (f.get("account_size") or 0) > 0 else 0), 1, ""
    if qid == "map":
        return (1 if f.get("targets") else 0), 1, (f"{f['targets']} targets set" if f.get("targets") else "")
    if qid == "steady":
        return (1 if (f.get("dca_amount") or 0) > 0 else 0), 1, ""
    if qid == "vault":
        return min(f.get("brokers") or 0, 1), 1, ""
    if qid == "plan":
        return min(j.get("plans", 0), 1), 1, ""
    if qid == "bear":
        return min(j.get("bear", 0), 1), 1, ""
    if qid == "pass":
        return min(j.get("pass", 0), 1), 1, ""
    if qid == "feel":
        return min(j.get("emotion", 0), 5), 5, ""
    if qid == "debrief":
        return min(j.get("reviewed", 0), 5), 5, ""
    if qid == "lesson":
        return min(j.get("lessons", 0), 3), 3, ""
    if qid == "fullcircle":
        return min(j.get("fullcircle", 0), 1), 1, ""
    if qid == "exits":
        n = f.get("holdings") or 0
        if not n:
            return 0, 1, "add a holding first"
        return f.get("with_stops", 0), n, f"{f.get('with_stops', 0)} of {n} holdings protected"
    if qid == "diversified":
        n = f.get("holdings") or 0
        if not n:
            return 0, 1, "add your holdings first"
        big = f.get("largest")
        note = (f"largest single stock: {big[0]} at {big[1]:g}%" if big else "all broad funds")
        return f.get("within_limit", 0), n, note
    if qid == "stalk":
        return min(f.get("watch_planned", 0), 3), 3, ""
    if qid == "guides":
        return min(len(c.get("guides") or []), 3), 3, ""
    if qid == "cards":
        return min(int(c.get("cards") or 0), 15), 15, ""
    if qid == "report":
        return (1 if "report" in (c.get("views") or []) else 0), 1, ""
    if qid == "scout":
        return min(f.get("scans", 0), 10), 10, ""
    if qid == "counsel":
        return min(f.get("desk_risk_questions", 0), 1), 1, ""
    return 0, 1, ""


def evaluate(f: dict) -> list[dict]:
    out = []
    for q in QUESTS:
        cur, goal, note = _progress(q["id"], f)
        cur = max(0, min(cur, goal))
        out.append({**q, "progress": cur, "goal": goal, "note": note, "done": cur >= goal and goal > 0,
                    "points": TIERS[q["tier"]], "tier_label": TIER_LABEL[q["tier"]],
                    "chain_label": CHAINS[q["chain"]]})
    return out


def level_for(points: int) -> dict:
    lvl = sum(1 for t in LEVELS if points >= t)
    cur = LEVELS[lvl - 1]
    nxt = LEVELS[lvl] if lvl < len(LEVELS) else None
    title = [t for lv, t in TITLES if lvl >= lv][-1]
    return {"level": lvl, "title": title, "points": points, "level_at": cur, "next_at": nxt,
            "to_next": (nxt - points) if nxt is not None else 0,
            "pct": 100 if nxt is None else round((points - cur) / (nxt - cur) * 100)}


def summary(quote_fn: Callable[[str], Any] | None = None, client: dict | None = None,
            record: bool = True) -> dict:
    """Quest log + adventurer level. With ``record`` the completed set is stored and
    anything finished since the last call is returned in ``new`` (once)."""
    st = merge_client(client) if client is not None else client_state()
    qs = evaluate(facts(quote_fn, st))
    done_now = {q["id"] for q in qs if q["done"]}
    points = sum(q["points"] for q in qs if q["done"])
    new: list[dict] = []
    if record:
        key = _key(DONE_KEY)
        prev = db.kv_get(key)
        stamp = datetime.now(timezone.utc).isoformat()
        if isinstance(prev, dict):
            seen = prev.get("done") or {}
            fresh = [qid for qid in [q["id"] for q in qs] if qid in done_now and qid not in seen]
            new = [{"id": q["id"], "name": q["name"], "tier": q["tier"], "points": q["points"]}
                   for q in qs if q["id"] in fresh]
            if fresh:
                seen = {**seen, **{qid: stamp for qid in fresh}}
                db.kv_set(key, {"done": seen})
        else:   # first ever sync: remember silently
            db.kv_set(key, {"done": {qid: stamp for qid in done_now}})
    stamps = ((db.kv_get(_key(DONE_KEY)) or {}).get("done") or {}) if record else {}
    for q in qs:
        q["completed_at"] = stamps.get(q["id"]) if q["done"] else None
    return {"quests": qs, "level": level_for(points), "completed": len(done_now), "total": len(qs),
            "max_points": sum(TIERS[q["tier"]] for q in QUESTS), "new": new,
            "chains": [{"id": k, "label": v} for k, v in CHAINS.items()], "demo": _demo_mode()}
