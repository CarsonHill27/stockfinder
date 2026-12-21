"""Idea pipeline, trade inbox and "Today" — the investing loop in one place.

Discover → Research → Plan → Act (at the broker, by hand) → Monitor → Review.

Nothing here asks the user to enter anything twice. Every ticker they have
touched gets exactly ONE stage, derived from data the app already keeps:

* **Spotted**      on the watchlist, no note or target yet
* **Researching**  watchlist with a note / target price, an open "watch"
                   journal entry, or asked the desk about it recently
* **Planned**      an open journal *buy* plan, not held yet
* **Holding**      in Portfolio holdings (manual or broker-synced)
* **Review due**   sold / closed, or a journal entry whose review date passed
* **Done**         reviewed

The **trade inbox** links "Act" back into the app: when a brokerage sync shows a
new position or a share-count change (see ``brokerage.position_diff``), an
inbox item asks to link it to the plan, log it as an unplanned buy, or review
the sale. StockFinder never places orders; this only reads what happened.

``today()`` merges everything that needs attention into one prioritised list.
Quotes, earnings and scan rows are injected so it all stays offline-testable.
"""
from __future__ import annotations

import re
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from .. import db

QuoteFn = Callable[[str], Any]

STAGES = [
    ("spotted", "Spotted", "On your watchlist, nothing written yet"),
    ("researching", "Researching", "Notes, a target price or questions asked"),
    ("planned", "Planned", "A written buy plan, not bought yet"),
    ("holding", "Holding", "In your portfolio. Watch the plan"),
    ("review", "Review due", "Sold, closed or past its review date"),
    ("done", "Done", "Reviewed, lesson banked"),
]
STAGE_IDS = [s[0] for s in STAGES]
STAGE_LABEL = {s[0]: s[1] for s in STAGES}
SYS_TICKERS = {"DATA", "RISK", "PORTFOLIO", "JOURNAL", "SYSTEM"}
PINS_KEY = "pipeline_pins"
HIDDEN_KEY = "pipeline_hidden"
DEMO_SEEDED_KEY = "pipeline_demo_seeded"
DONE_DAYS = 120                 # reviewed decisions older than this leave the board
DESK_DAYS = 30
STALE_SYNC_DAYS = 3
SELL_KINDS = {"take_profit": "Take-profit hit", "stop_loss": "Stop-loss hit", "trailing_stop": "Trailing stop hit"}
GOOD_RATINGS = ("Strong Buy", "Buy")

_lock = threading.RLock()


class PipelineError(ValueError):
    """A rejected request — the message is shown to the user as-is."""


# ------------------------------------------------------------------ helpers --
def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _parse(ts: Any) -> datetime | None:
    if not ts:
        return None
    try:
        s = str(ts).replace("Z", "+00:00")
        d = datetime.fromisoformat(s) if "T" in s or " " in s else datetime.fromisoformat(s + "T00:00:00")
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _r(x: float | None, d: int = 2) -> float | None:
    return None if x is None else round(x, d)


def _demo_mode() -> bool:
    try:
        from stockfinder import server
        return bool(getattr(server, "DEMO_MODE", False))
    except Exception:
        return False


def _key(base: str) -> str:
    return base + (":demo" if _demo_mode() else "")


def _table(conn, name: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _days(since: datetime | None, now: datetime) -> int | None:
    return max(0, int((now - since).total_seconds() // 86400)) if since else None


def _shares(x: float | None) -> str:
    if x is None:
        return "?"
    return f"{x:,.0f}" if abs(x - round(x)) < 1e-6 else f"{x:,.4f}".rstrip("0").rstrip(".")


def _act(label: str, do: str, **kw) -> dict:
    """A next-action descriptor the UI maps to a click (see web/mods/pipeline.js)."""
    return {"label": label, "do": do, **{k: v for k, v in kw.items() if v is not None}}


# ------------------------------------------------------------------- tables --
def _ready() -> None:
    """broker_events lives in the brokerage module's schema; make sure it exists
    and that demo inbox items never survive into live mode."""
    try:
        from . import brokerage
        brokerage.init_tables()
    except Exception:
        pass
    if not _demo_mode():
        try:
            with _lock, db.get_conn() as conn:
                if _table(conn, "broker_events"):
                    conn.execute("DELETE FROM broker_events WHERE demo=1")
        except Exception:
            pass


def _journal_rows() -> list[dict]:
    try:
        from . import journal
        return [e for e in journal.list_entries(limit=2000) if e.get("account") != "archived"]
    except Exception:
        return []


def _events(status: str | None = "open") -> list[dict]:
    try:
        with db.get_conn() as conn:
            if not _table(conn, "broker_events"):
                return []
            q, args = "SELECT * FROM broker_events", []
            if status:
                q += " WHERE status=?"
                args.append(status)
            q += " ORDER BY detected_at DESC, id DESC LIMIT 200"
            return [dict(r) for r in conn.execute(q, args)]
    except Exception:
        return []


def _desk_mentions(tickers: set[str], now: datetime) -> dict[str, str]:
    """ticker -> latest time the user asked the desk about it (last 30 days)."""
    out: dict[str, str] = {}
    if not tickers:
        return out
    try:
        with db.get_conn() as conn:
            if not _table(conn, "analyst_messages"):
                return out
            cut = _iso(now - timedelta(days=DESK_DAYS))
            for c, at in conn.execute("SELECT content, created_at FROM analyst_messages "
                                      "WHERE role='user' AND created_at>=? ORDER BY created_at", (cut,)):
                words = set(re.findall(r"\$?([A-Z][A-Z0-9.]{0,6})\b", c or ""))
                for tk in tickers & words:
                    out[tk] = at
    except Exception:
        pass
    return out


def _latest_rows(rows: list[dict] | None) -> dict[str, dict]:
    if rows is None:
        try:
            latest = db.latest_scan("full")
            rows = latest["rows"] if latest else []
        except Exception:
            rows = []
    return {r["ticker"]: r for r in rows or [] if r.get("ticker")}


def _demo_watch(sig: dict[str, dict], held: set[str], planned: set[str]) -> list[dict]:
    """Demo mode only: a few stand-in watchlist names from the latest scan so the
    board isn't empty. Never written to the database; flagged ``demo``."""
    pool = sorted((r for t, r in sig.items() if t not in held and t not in planned and not r.get("is_degen")),
                  key=lambda r: -(_num(r.get("score")) or 0))
    out = []
    created = _iso(_now() - timedelta(days=4))
    for i, r in enumerate(pool[:5]):
        note = "" if i % 2 == 0 else "Waiting for a pullback toward the 50-day average."
        tgt = None if i % 2 == 0 else _r((_num(r.get("price")) or 0) * 0.93)
        out.append({"ticker": r["ticker"], "target_price": tgt, "note": note,
                    "created_at": _iso(_now() - timedelta(days=2 + i * 3)) if i else created, "demo": True})
    return out


# ------------------------------------------------------------- the gather --
def gather(quote_fn: QuoteFn | None = None, rows: list[dict] | None = None) -> dict:
    """Read everything the board needs once (watchlist, holdings, journal,
    inbox, pins, scan rows)."""
    _ready()
    now = _now()
    sig = _latest_rows(rows)
    watch = [w for w in db.list_watch() if w["ticker"] not in SYS_TICKERS]
    holds: dict[str, dict] = {}
    for h in db.list_holdings():
        tk = h["ticker"]
        g = holds.setdefault(tk, {"ticker": tk, "shares": 0.0, "cost": 0.0, "ids": [], "own_stop": False,
                                  "since": None, "broker": False, "broker_price": None, "rules": None})
        sh = _num(h.get("shares")) or 0.0
        g["shares"] += sh
        g["cost"] += sh * (_num(h.get("cost_basis")) or 0.0)
        g["ids"].append(h["id"])
        if h.get("stop_loss_pct") is not None or h.get("trailing_stop_pct") is not None:
            g["own_stop"] = True
        if g["rules"] is None:
            g["rules"] = {"id": h["id"], "tp": h.get("take_profit_pct"), "sl": h.get("stop_loss_pct"),
                          "ts": h.get("trailing_stop_pct")}
        if str(h.get("source") or "").startswith("broker:"):
            g["broker"] = True
            g["broker_price"] = _num(h.get("broker_price")) or g["broker_price"]
        for t in (h.get("bought_at"), h.get("created_at")):
            d = _parse(t)
            if d and (g["since"] is None or d < g["since"]):
                g["since"] = d
    journal = _journal_rows()
    by_tk: dict[str, list[dict]] = {}
    for e in journal:
        by_tk.setdefault(e["ticker"], []).append(e)
    planned = {e["ticker"] for e in journal if e["action"] == "buy" and e["status"] == "open"}
    demo_watch = False
    if _demo_mode() and not watch:
        watch, demo_watch = _demo_watch(sig, set(holds), planned), True
    events = _events("open")
    pins = db.kv_get(_key(PINS_KEY)) or []
    hidden = db.kv_get(_key(HIDDEN_KEY)) or {}
    desk = _desk_mentions({w["ticker"] for w in watch}, now)
    return {"now": now, "sig": sig, "watch": {w["ticker"]: w for w in watch}, "holds": holds,
            "journal": by_tk, "events": events, "pins": pins if isinstance(pins, list) else [],
            "hidden": hidden if isinstance(hidden, dict) else {}, "desk": desk, "quote_fn": quote_fn,
            "demo_watch": demo_watch}


# ----------------------------------------------------------- stage logic --
def derive(tk: str, *, watch: dict | None, hold: dict | None, entries: list[dict], events: list[dict],
           desk_at: str | None, now: datetime) -> dict | None:
    """Pure: the ONE stage of a ticker from what the app knows about it.
    Returns {stage, why, since} or None if the ticker was never touched."""
    entries = sorted(entries or [], key=lambda e: e.get("created_at") or "", reverse=True)
    trades = [e for e in entries if e.get("action") in ("buy", "sell")]
    open_buy = next((e for e in trades if e["action"] == "buy" and e["status"] == "open"), None)
    pending = [e for e in entries if e["status"] != "reviewed" and (e["status"] == "closed" or e.get("due"))]
    sells = [ev for ev in events or [] if ev["kind"] in ("sell", "decrease")]
    if hold and (hold.get("shares") or 0) > 0:
        since = hold.get("since")
        why = "Held via your broker sync" if hold.get("broker") else "In your portfolio"
        if _broad(tk):
            why = "Broad index fund (a core holding)" + (" (broker sync)" if hold.get("broker") else "")
        if open_buy:
            pd = _parse(open_buy["created_at"]) or now
            why += f" · plan from {pd:%b} {pd.day}"
        return {"stage": "holding", "why": why, "since": since}
    if sells or any(e["status"] == "closed" for e in pending) or any(
            e.get("due") and e.get("action") in ("buy", "sell") for e in pending):
        e = next((x for x in pending), None)
        if sells:
            why, since = f"You sold {_shares(abs(sells[0]['shares_delta'] or 0))} shares", _parse(sells[0]["detected_at"])
        elif e and e["status"] == "closed":
            why, since = "Position closed. Grade the decision while it's fresh", _parse(e.get("closed_at"))
        else:
            why, since = "Review date passed", _parse(e.get("review_at")) if e else None
        return {"stage": "review", "why": why, "since": since}
    if open_buy:
        bits = []
        if _num(open_buy.get("entry")):
            bits.append("entry set")
        if _num(open_buy.get("stop")):
            bits.append("stop set")
        why = "Buy plan written" + (f" ({', '.join(bits)})" if bits else "")
        return {"stage": "planned", "why": why, "since": _parse(open_buy["created_at"])}
    if any(e.get("due") and e["status"] != "reviewed" for e in entries):
        e = next(e for e in entries if e.get("due") and e["status"] != "reviewed")
        return {"stage": "review", "why": f"Your {e['action']} decision is due for review",
                "since": _parse(e.get("review_at"))}
    open_watch = next((e for e in entries if e["action"] == "watch" and e["status"] == "open"), None)
    if watch is not None or open_watch:
        notes = []
        if watch and (watch.get("note") or "").strip():
            notes.append("a note")
        if watch and _num(watch.get("target_price")):
            notes.append(f"a target of ${_num(watch.get('target_price')):,.2f}")
        if open_watch:
            notes.append("a journal watch entry")
        if desk_at:
            notes.append("questions to the desk")
        since = _parse((watch or {}).get("created_at")) or _parse((open_watch or {}).get("created_at"))
        if notes:
            dk = _parse(desk_at)
            return {"stage": "researching", "why": "You've got " + ", ".join(notes),
                    "since": max(filter(None, [since, dk]), default=None)}
        return {"stage": "spotted", "why": "On your watchlist. Add a note or a target price", "since": since}
    open_pass = next((e for e in entries if e["action"] == "pass" and e["status"] == "open"), None)
    if open_pass:
        ra = _parse(open_pass.get("review_at"))
        return {"stage": "done", "why": "You passed" + (f", review on {ra:%b} {ra.day}" if ra else ""),
                "since": _parse(open_pass["created_at"])}
    rev = [e for e in entries if e["status"] == "reviewed"]
    if rev:
        e = rev[0]
        when = _parse((e.get("outcome") or {}).get("graded_at")) or _parse(e.get("updated_at"))
        if when and (now - when).days > DONE_DAYS:
            return None
        q = (e.get("outcome") or {}).get("quadrant_label")
        return {"stage": "done", "why": "Reviewed" + (f": {q.lower()}" if q else ""), "since": when}
    return None


def _broad(tk: str) -> bool:
    try:
        from .risk import BROAD_FUNDS
        return tk in BROAD_FUNDS
    except Exception:
        return False


def next_action(stage: str, *, tk: str, hold: dict | None, entries: list[dict], events: list[dict]) -> dict:
    """Pure: the one most useful next step for a card in ``stage``. Broad index
    funds are core holdings: no stop or trade plan is pushed on them."""
    entries = sorted(entries or [], key=lambda e: e.get("created_at") or "", reverse=True)
    open_buy = next((e for e in entries if e["action"] == "buy" and e["status"] == "open"), None)
    unreviewed = next((e for e in entries if e["status"] != "reviewed" and (e["status"] == "closed" or e.get("due"))), None)
    ev = events[0] if events else None
    if ev and ev["kind"] in ("buy", "increase") and stage in ("planned", "holding"):
        return _act("Link the buy", "inbox", event_id=ev["id"], ticker=tk)
    if ev and ev["kind"] in ("sell", "decrease") and stage in ("holding", "review"):
        return _act("Review the sale", "inbox", event_id=ev["id"], ticker=tk)
    if stage == "spotted":
        return _act("Research it", "ticker", ticker=tk)
    if stage == "researching":
        return _act("Write a plan", "plan", ticker=tk)
    if stage == "planned":
        return _act("Log the buy", "logbuy", ticker=tk, entry_id=open_buy["id"] if open_buy else None,
                    price=_num((open_buy or {}).get("entry")))
    if stage == "holding":
        if unreviewed:
            return _act("Review the trade", "review", entry_id=unreviewed["id"], ticker=tk)
        if _broad(tk):
            return _act("Check in", "ticker", ticker=tk)
        plan_stop = bool(open_buy and _num(open_buy.get("stop")))
        if hold and not hold.get("own_stop") and not plan_stop and hold.get("rules"):
            r = hold["rules"]
            return _act("Set a stop", "rules", ticker=tk, holding_id=r["id"], tp=r.get("tp"), sl=r.get("sl"),
                        ts=r.get("ts"))
        if not open_buy:
            return _act("Write the plan", "plan", ticker=tk)
        return _act("Check in", "ticker", ticker=tk)
    if stage == "review":
        if unreviewed:
            return _act("Review the trade", "review", entry_id=unreviewed["id"], ticker=tk)
        return _act("Open journal", "go", view="journal")
    if stage == "done":
        e = next((e for e in entries if e["status"] == "reviewed"), None) or (entries[0] if entries else None)
        return _act("See the review", "entry", entry_id=e["id"], ticker=tk) if e else _act("Open", "ticker", ticker=tk)
    return _act("Open", "ticker", ticker=tk)


def _last_activity(tk: str, g: dict) -> datetime | None:
    ts = []
    w = g["watch"].get(tk)
    if w:
        ts.append(w.get("created_at") or "")
    for e in g["journal"].get(tk, []):
        ts.append(e.get("updated_at") or e.get("created_at") or "")
    h = g["holds"].get(tk)
    if h and h.get("since"):
        ts.append(_iso(h["since"]))
    for ev in g["events"]:
        if ev["ticker"] == tk:
            ts.append(ev["detected_at"] or "")
    ds = [d for d in map(_parse, ts) if d]
    return max(ds) if ds else None


def _card(tk: str, g: dict) -> dict | None:
    now = g["now"]
    evs = [e for e in g["events"] if e["ticker"] == tk]
    entries = g["journal"].get(tk, [])
    hold = g["holds"].get(tk)
    d = derive(tk, watch=g["watch"].get(tk), hold=hold, entries=entries, events=evs,
               desk_at=g["desk"].get(tk), now=now)
    if not d:
        return None
    st = d["stage"]
    r = g["sig"].get(tk) or {}
    price = _num(r.get("price"))
    if price is None and hold:
        price = hold.get("broker_price")
    if price is None and hold and g["quote_fn"]:
        try:
            q = g["quote_fn"](tk) or {}
            price = _num(q.get("price"))
        except Exception:
            price = None
    srt = sorted(entries, key=lambda e: e.get("created_at") or "", reverse=True)
    plan = next((e for e in srt if e["action"] == "buy" and e["status"] != "reviewed"), None) or \
        next((e for e in srt if e["action"] in ("buy", "sell")), None)
    w = g["watch"].get(tk)
    card: dict[str, Any] = {
        "ticker": tk, "name": r.get("name"), "stage": st, "stage_label": STAGE_LABEL[st], "why": d["why"],
        "since": _iso(d["since"]) if d.get("since") else None, "days_in_stage": _days(d.get("since"), now),
        "pinned": tk in g["pins"], "demo": bool(w and w.get("demo")),
        "signal": {"rating": r.get("rating"), "score": r.get("score")} if r.get("rating") else None,
        "price": _r(price), "day_change_pct": _r(_num(r.get("day_change_pct"))),
        "earnings_date": r.get("earnings_date"),
        "watch": {"target_price": _num(w.get("target_price")), "note": w.get("note") or ""} if w else None,
        "held": None, "plan": None, "inbox": [e["id"] for e in evs],
        "can_drop": not (hold and (hold.get("shares") or 0) > 0) and st != "planned",
    }
    if hold and (hold.get("shares") or 0) > 0:
        sh, cost = hold["shares"], hold["cost"]
        val = sh * price if price is not None else None
        pl = val - cost if val is not None else None
        card["held"] = {"shares": _r(sh, 4), "cost": _r(cost), "value": _r(val), "pl": _r(pl),
                        "pl_pct": _r(pl / cost * 100) if pl is not None and cost else None, "broker": hold["broker"],
                        "own_stop": hold["own_stop"]}
    if plan:
        card["plan"] = {"id": plan["id"], "action": plan["action"], "status": plan["status"],
                        "entry": plan.get("entry"), "stop": plan.get("stop"), "target": plan.get("target"),
                        "reward_risk": plan.get("reward_risk"), "due": plan.get("due"),
                        "executed": bool((plan.get("outcome") or {}).get("executed"))}
    card["next_action"] = next_action(st, tk=tk, hold=hold, entries=entries, events=evs)
    return card


def cards(quote_fn: QuoteFn | None = None, rows: list[dict] | None = None, g: dict | None = None) -> list[dict]:
    g = g or gather(quote_fn, rows)
    tks = set(g["watch"]) | set(g["holds"]) | set(g["journal"]) | {e["ticker"] for e in g["events"]}
    out = []
    for tk in sorted(tks - SYS_TICKERS):
        c = _card(tk, g)
        if not c:
            continue
        hid, last = _parse(g["hidden"].get(tk)), _last_activity(tk, g)
        if hid and (last is None or hid >= last) and not c["pinned"]:
            continue
        out.append(c)
    out.sort(key=lambda c: (not c["pinned"], STAGE_IDS.index(c["stage"]),
                            -(c["days_in_stage"] or 0) if c["stage"] in ("review", "planned") else (c["days_in_stage"] or 0)))
    return out


def stage_of(ticker: str, quote_fn: QuoteFn | None = None) -> str | None:
    """The pipeline stage id of one ticker ('spotted' … 'done'), or None if the
    user has never touched it."""
    tk = (ticker or "").strip().upper().lstrip("$")
    g = gather(quote_fn)
    d = derive(tk, watch=g["watch"].get(tk), hold=g["holds"].get(tk), entries=g["journal"].get(tk, []),
               events=[e for e in g["events"] if e["ticker"] == tk], desk_at=g["desk"].get(tk), now=g["now"])
    return d["stage"] if d else None


def board(quote_fn: QuoteFn | None = None, rows: list[dict] | None = None) -> dict:
    """GET /api/pipeline."""
    seed_demo_if_empty()
    g = gather(quote_fn, rows)
    cs = cards(quote_fn, rows, g)
    counts = {s: sum(1 for c in cs if c["stage"] == s) for s in STAGE_IDS}
    return {"stages": [{"id": i, "label": lbl, "hint": h, "count": counts[i]} for i, lbl, h in STAGES],
            "cards": cs, "counts": counts, "total": len(cs), "inbox": inbox(g),
            "demo": _demo_mode(), "demo_watch": g["demo_watch"]}


# ---------------------------------------------------------- pins / drop --
def pin(ticker: str, on: bool = True) -> list[str]:
    tk = ticker.strip().upper()
    pins = [p for p in (db.kv_get(_key(PINS_KEY)) or []) if p != tk]
    if on:
        pins.insert(0, tk)
    db.kv_set(_key(PINS_KEY), pins[:50])
    return pins


def drop(ticker: str) -> dict:
    """Remove an idea from the board: off the watchlist and hidden until something
    new happens with it. Held positions and open plans can't be dropped."""
    tk = ticker.strip().upper()
    g = gather()
    h = g["holds"].get(tk)
    if h and (h.get("shares") or 0) > 0:
        raise PipelineError(f"You still hold {tk}. Sell it at your broker first, or remove the holding on Portfolio.")
    if any(e["action"] == "buy" and e["status"] == "open" for e in g["journal"].get(tk, [])):
        raise PipelineError(f"{tk} has an open buy plan. Close or delete the plan in the Journal first.")
    removed = False
    if tk in g["watch"] and not g["watch"][tk].get("demo"):
        db.delete_watch(tk)
        removed = True
    hidden = db.kv_get(_key(HIDDEN_KEY)) or {}
    hidden[tk] = _iso(_now())
    db.kv_set(_key(HIDDEN_KEY), hidden)
    pin(tk, False)
    return {"ok": True, "ticker": tk, "removed_from_watchlist": removed}


# -------------------------------------------------------------- inbox --
def _plans_for(tk: str, g: dict) -> list[dict]:
    return [{"id": e["id"], "created_at": e["created_at"], "entry": e.get("entry"), "stop": e.get("stop"),
             "target": e.get("target"), "size_usd": e.get("size_usd"), "account": e.get("account"),
             "executed": bool((e.get("outcome") or {}).get("executed"))}
            for e in sorted(g["journal"].get(tk, []), key=lambda e: e["created_at"], reverse=True)
            if e["action"] == "buy" and e["status"] == "open"]


def _event_title(ev: dict) -> str:
    n = _shares(abs(ev.get("shares_delta") or 0))
    where = (ev.get("account") or "your broker").split(" · ")[0]
    verb = {"buy": "bought", "increase": "bought", "sell": "sold", "decrease": "sold"}[ev["kind"]]
    tail = {"buy": " (a new position)", "increase": " more", "sell": " (the whole position)", "decrease": ""}[ev["kind"]]
    return f"You {verb} {n} {ev['ticker']}{tail} in {where}"


def inbox(g: dict | None = None) -> list[dict]:
    g = g or gather()
    out = []
    for ev in g["events"]:
        plans = _plans_for(ev["ticker"], g)
        buy = ev["kind"] in ("buy", "increase")
        sugg = ev.get("matched_plan_id") or (next((p["id"] for p in plans if not p["executed"]), None)
                                             if buy else None)
        out.append({**{k: ev.get(k) for k in ("id", "detected_at", "provider", "account", "ticker", "kind",
                                              "shares_before", "shares_after", "shares_delta", "price", "status")},
                    "demo": bool(ev.get("demo")), "title": _event_title(ev),
                    "question": ("Link it to your plan?" if plans else "No plan for it. Log it as an unplanned buy?")
                    if buy else "Review this trade?",
                    "plans": plans if buy else [], "suggested_plan_id": sugg})
    return out


def _event(eid: int) -> dict:
    _ready()
    with db.get_conn() as conn:
        r = conn.execute("SELECT * FROM broker_events WHERE id=?", (int(eid),)).fetchone() \
            if _table(conn, "broker_events") else None
    if not r:
        raise PipelineError("That inbox item no longer exists. Refresh the page.")
    ev = dict(r)
    if ev["status"] != "open":
        raise PipelineError("That inbox item was already handled.")
    return ev


def _resolve(eid: int, status: str, plan_id: int | None = None, journal_id: int | None = None) -> None:
    with _lock, db.get_conn() as conn:
        conn.execute("UPDATE broker_events SET status=?, matched_plan_id=COALESCE(?, matched_plan_id), "
                     "journal_id=COALESCE(?, journal_id), resolved_at=? WHERE id=?",
                     (status, plan_id, journal_id, _iso(_now()), int(eid)))


def _exec_info(ev: dict) -> dict:
    return {"at": ev.get("detected_at"), "shares": abs(ev.get("shares_delta") or 0), "price": ev.get("price"),
            "account": ev.get("account"), "provider": ev.get("provider"), "event_id": ev["id"]}


def link_plan(eid: int, plan_id: int) -> dict:
    """Link a detected buy to an open journal plan and mark the plan executed."""
    from . import journal
    ev = _event(eid)
    if ev["kind"] not in ("buy", "increase"):
        raise PipelineError("Only buys can be linked to a plan. Use Review for sales.")
    try:
        plan = journal.get_entry(int(plan_id))
    except journal.JournalError:
        raise PipelineError("That plan no longer exists.") from None
    if plan["ticker"] != ev["ticker"] or plan["action"] != "buy" or plan["status"] != "open":
        raise PipelineError(f"Pick an open buy plan for {ev['ticker']}.")
    e = journal.mark_executed(plan["id"], _exec_info(ev))
    _resolve(eid, "linked", plan_id=plan["id"], journal_id=plan["id"])
    return {"ok": True, "entry": e}


def _broker_account(ev: dict) -> str:
    return "long_term" if (ev.get("account_kind") or "") in ("roth_ira", "trad_ira", "401k", "hsa") else "real"


def log_unplanned(eid: int, quote_fn: QuoteFn | None = None) -> dict:
    """Create a journal entry for a buy that had no plan, flagged unplanned, so the
    review grades the process honestly."""
    from . import journal
    ev = _event(eid)
    if ev["kind"] not in ("buy", "increase"):
        raise PipelineError("Only buys can be logged as unplanned. Use Review for sales.")
    px = _num(ev.get("price"))
    sh = abs(ev.get("shares_delta") or 0)
    e = journal.create_entry({"ticker": ev["ticker"], "action": "buy", "account": _broker_account(ev),
                              "entry": px, "size_usd": _r(px * sh) if px and sh else None,
                              "thesis": ""}, quote_fn)
    journal.flag_unplanned(e["id"])
    e = journal.mark_executed(e["id"], _exec_info(ev))
    _resolve(eid, "linked", journal_id=e["id"])
    return {"ok": True, "entry": e}


def review_sale(eid: int, quote_fn: QuoteFn | None = None) -> dict:
    """A detected sale: close the open buy plan at the sale price (whole position)
    or create an unplanned entry if there was no plan; returns the entry to review."""
    from . import journal
    ev = _event(eid)
    if ev["kind"] not in ("sell", "decrease"):
        raise PipelineError("Only sales open a review. Link buys to a plan instead.")
    px = _num(ev.get("price"))
    rows = sorted((e for e in journal.list_entries(ticker=ev["ticker"]) if e["action"] == "buy"
                   and e["status"] in ("open", "closed") and e.get("account") != "archived"),
                  key=lambda e: e["created_at"], reverse=True)
    e = rows[0] if rows else None
    if e is None:
        cps = _num(ev.get("cost_basis")) or px
        e = journal.create_entry({"ticker": ev["ticker"], "action": "buy", "account": _broker_account(ev),
                                  "entry": cps, "thesis": ""}, quote_fn)
        journal.flag_unplanned(e["id"])
    if e["status"] == "open" and (ev["kind"] == "sell" or not rows):
        e = journal.close_entry(e["id"], px, quote_fn)
    _resolve(eid, "linked", journal_id=e["id"])
    return {"ok": True, "entry": e, "review_id": e["id"]}


def dismiss(eid: int) -> dict:
    _event(eid)
    _resolve(eid, "dismissed")
    return {"ok": True}


def log_buy(ticker: str, shares: Any, price: Any, plan_id: Any = None) -> dict:
    """No broker sync? Record a buy you made by hand: adds a Portfolio holding and,
    with a plan, marks that plan executed. This only records — it never trades."""
    tk = (ticker or "").strip().upper().lstrip("$")
    sh, px = _num(shares), _num(price)
    if not tk or not re.match(r"^[A-Z0-9][A-Z0-9.\-]{0,11}$", tk):
        raise PipelineError("Enter a valid ticker.")
    if not sh or sh <= 0:
        raise PipelineError("Enter how many shares you bought.")
    if not px or px <= 0:
        raise PipelineError("Enter the price you paid per share.")
    db.add_holding(tk, sh, px, date.today().isoformat(), notes="Logged from the pipeline")
    entry = None
    if plan_id not in (None, ""):
        from . import journal
        try:
            p = journal.get_entry(int(plan_id))
        except (journal.JournalError, ValueError):
            raise PipelineError("That plan no longer exists.") from None
        if p["ticker"] == tk and p["status"] == "open":
            entry = journal.mark_executed(p["id"], {"shares": sh, "price": px, "account": "Logged by hand"})
    return {"ok": True, "ticker": tk, "entry": entry}


# --------------------------------------------------------------- demo seed --
_DEMO_EVENTS = [
    # ticker, kind, before, after, hours ago
    ("NVDA", "increase", 17.0, 22.0, 5),
    ("PLTR", "buy", 0.0, 60.0, 20),
    ("TSLA", "decrease", 6.0, 4.0, 30),
]


def seed_demo_if_empty(quote_fn: QuoteFn | None = None) -> bool:
    """Demo mode only: three flagged inbox items so the flow can be seen and
    screenshotted. Purged the moment the app runs live."""
    if not _demo_mode():
        return False
    _ready()
    with _lock:   # same race as the demo journal: check and seed as one step
        return _seed_demo(quote_fn)


def _seed_demo(quote_fn: QuoteFn | None) -> bool:
    if db.kv_get(DEMO_SEEDED_KEY):
        return False
    now = _now()
    sig = _latest_rows(None)
    with _lock, db.get_conn() as conn:
        if not _table(conn, "broker_events"):
            return False
        for tk, kind, s0, s1, ago in _DEMO_EVENTS:
            px = _num((sig.get(tk) or {}).get("price"))
            if px is None and quote_fn:
                try:
                    px = _num((quote_fn(tk) or {}).get("price"))
                except Exception:
                    px = None
            conn.execute("""INSERT INTO broker_events (detected_at, provider, account_id, account, account_kind,
                ticker, kind, shares_before, shares_after, shares_delta, price, cost_basis, status, demo)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'open',1)""",
                         (_iso(now - timedelta(hours=ago)), "fidelity_csv", None, "Fidelity · Individual", "taxable",
                          tk, kind, s0, s1, s1 - s0, px, None))
    try:   # one demo buy plan (flagged demo by the journal, purged live) so "Planned" isn't empty
        from . import journal
        held = {h["ticker"] for h in db.list_holdings()}
        cand = next((r for r in sorted(sig.values(), key=lambda r: -(_num(r.get("score")) or 0))
                     if r["ticker"] not in held and not r.get("is_degen") and r.get("rating") in (*GOOD_RATINGS, "Watch")
                     and _num(r.get("price"))), None)
        if cand:
            px = float(cand["price"])
            journal.create_entry({"ticker": cand["ticker"], "action": "buy", "account": "real", "emotion": "calm",
                                  "confidence": 3, "entry": round(px * 0.97, 2), "stop": round(px * 0.88, 2),
                                  "target": round(px * 1.2, 2), "size_usd": 800,
                                  "thesis": "Demo plan: signal improving and fundamentals solid; buy on a pullback to the entry.",
                                  "invalidation": "Signal drops to Neutral or the next report misses"}, quote_fn)
    except Exception:
        pass
    db.kv_set(DEMO_SEEDED_KEY, True)
    return True


# --------------------------------------------------------------- today --
_ICON = {"inbox": ("inbox", "gold"), "sell_rule": ("alerts", "loss"), "risk": ("shield", "warn"),
         "earnings": ("earnings", "cyan"), "review": ("journal", "warn"), "signal": ("signals", "jade"),
         "drift": ("target", "violet"), "sync": ("rotate", "warn"), "quest": ("trophy", "gold")}


def _item(kind: str, prio: int, title: str, why: str, action: dict, ticker: str | None = None,
          when: str | None = None, key: str | None = None) -> dict:
    icon, tone = _ICON[kind]
    return {"id": key or f"{kind}:{ticker or ''}:{title[:24]}", "kind": kind, "icon": icon, "tone": tone,
            "priority": prio, "title": title, "why": why, "action": action, "ticker": ticker, "when": when}


def _drift_items(quote_fn: QuoteFn | None) -> list[dict]:
    try:
        from . import investing
        s = investing.settings()
        if not s.get("targets") or not investing._lot_rows():
            return []
        b = investing._book(quote_fn or investing.quote_fn_for_app(), investing._today())
        if b.get("missing"):
            return []
        alloc = investing.allocation(b["values"], s["targets"], s["rebalance_band_pct"])
        if not alloc.get("needs_rebalance"):
            return []
        return [_item("drift", 55, "Long-term mix drifted off target", investing._drift_message(alloc)[:220],
                      _act("Open rebalance plan", "go", view="invest"), key="drift")]
    except Exception:
        return []


def _stale_accounts(now: datetime) -> list[dict]:
    out = []
    try:
        with db.get_conn() as conn:
            if not _table(conn, "broker_accounts"):
                return []
            for a in conn.execute("SELECT provider, name, last_sync, demo FROM broker_accounts"):
                ls = _parse(a["last_sync"])
                if ls and (now - ls).days >= STALE_SYNC_DAYS:
                    from .brokerage import PROVIDERS
                    how = "Download a fresh positions CSV" if a["provider"] in ("fidelity_csv", "csv") else "Sync now"
                    out.append(_item("sync", 60, f"{PROVIDERS.get(a['provider'], a['provider'])} · {a['name'] or 'account'} "
                                     f"not synced in {(now - ls).days} days",
                                     f"{how} so risk checks and the trade inbox run on what you really own.",
                                     _act("Open accounts", "go", view="accounts"), key=f"sync:{a['provider']}:{a['name']}"))
    except Exception:
        pass
    return out


def _next_quest(quote_fn: QuoteFn | None) -> list[dict]:
    try:
        from . import quests
        s = quests.summary(quote_fn, None, False)
        todo = [q for q in s.get("quests") or [] if not q.get("done")]
        if not todo:
            return []
        order = {"common": 0, "rare": 1, "epic": 2, "legendary": 3}
        q = sorted(todo, key=lambda q: (-(q["progress"] / max(1, q["goal"])), order.get(q.get("tier"), 9)))[0]
        return [_item("quest", 90, f"Next quest: {q['name']}", q["task"],
                      _act(q.get("where_label") or "Open", "go", view=q.get("where") or "quests"), key=f"quest:{q['id']}")]
    except Exception:
        return []


def today(quote_fn: QuoteFn | None = None, earnings: list[dict] | None = None,
          rows: list[dict] | None = None, with_quest: bool = True) -> dict:
    """GET /api/today: one prioritised list of what needs attention."""
    seed_demo_if_empty(quote_fn)
    g = gather(quote_fn, rows)
    now = g["now"]
    cs = cards(quote_fn, rows, g)
    stage = {c["ticker"]: c["stage"] for c in cs}
    items: list[dict] = []
    # 1. trade inbox
    for it in inbox(g):
        items.append(_item("inbox", 10, it["title"], it["question"],
                           _act(("Link it" if it["plans"] else "Log it") if it["kind"] in ("buy", "increase") else "Review it", "inbox",
                                event_id=it["id"], ticker=it["ticker"]),
                           it["ticker"], it["detected_at"], key=f"inbox:{it['id']}"))
    # 2. sell rules and risk limits (existing alert kinds, unacknowledged, last 7 days)
    cut = _iso(now - timedelta(days=7))
    try:
        alerts = [a for a in db.list_alerts() if (a.get("created_at") or "") >= cut]
    except Exception:
        alerts = []
    seen: set[tuple] = set()
    for a in alerts:
        k = (a["ticker"], a["kind"])
        if k in seen:
            continue
        if a["kind"] in SELL_KINDS:
            seen.add(k)
            items.append(_item("sell_rule", 20, f"{SELL_KINDS[a['kind']]} on {a['ticker']}", a["message"][:220],
                               _act("Open it", "ticker", ticker=a["ticker"]), a["ticker"], a["created_at"],
                               key=f"alert:{a['id']}"))
        elif a["kind"] == "risk_limit":
            seen.add(k)
            items.append(_item("risk", 25, "Risk limit breached", a["message"][:220],
                               _act("Open risk", "go", view="portfolio"), None, a["created_at"], key=f"alert:{a['id']}"))
    # 3. earnings within 7 days for held / pipeline names
    mine = {t for t, s in stage.items() if s in ("spotted", "researching", "planned", "holding")}
    horizon = (now + timedelta(days=7)).date().isoformat()
    td = now.date().isoformat()
    ear = earnings if earnings is not None else [
        {"ticker": t, "date": (r.get("earnings_date") or "")[:10]} for t, r in g["sig"].items() if r.get("earnings_date")]
    done_e: set[str] = set()
    for e in sorted(ear or [], key=lambda e: e.get("date") or ""):
        tk, d = e.get("ticker"), (e.get("date") or "")[:10]
        if tk not in mine or tk in done_e or not d or not (td <= d <= horizon):
            continue
        done_e.add(tk)
        days = (date.fromisoformat(d) - now.date()).days
        held = stage.get(tk) == "holding"
        when = "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
        items.append(_item("earnings", 30 if held and days <= 2 else 45, f"{tk} reports earnings {when}",
                           ("You hold it. Check your stop and decide before the report, not after."
                            if held else "It's on your board. Know the date before you act.")
                           + (f" ({e['when']})" if e.get("when") else ""),
                           _act("Open it", "ticker", ticker=tk), tk, d, key=f"earn:{tk}"))
    # 4. journal reviews due
    try:
        from . import journal
        due = journal.due_entries()
    except Exception:
        due = []
    for e in due:
        if e.get("account") == "archived":
            continue
        c = _parse(e["created_at"])
        items.append(_item("review", 40, f"Review your {e['ticker']} {e['action']} decision",
                           f"From {c:%b} {c.day}" + (", position closed" if e["status"] == "closed" else ", review date passed")
                           if c else "Review date passed",
                           _act("Review", "review", entry_id=e["id"], ticker=e["ticker"]), e["ticker"],
                           e.get("review_at"), key=f"review:{e['id']}"))
    # 5. strong signals on names you're watching / planning
    for c in cs:
        s = c.get("signal") or {}
        if c["stage"] in ("spotted", "researching", "planned") and s.get("rating") in GOOD_RATINGS:
            nxt = c["next_action"]
            items.append(_item("signal", 50 if s["rating"] == "Strong Buy" else 52,
                               f"{c['ticker']} rates {s['rating']} ({s.get('score')})",
                               f"It's {STAGE_LABEL[c['stage']].lower()} on your board. Next: {nxt['label'].lower()}.",
                               nxt, c["ticker"], None, key=f"sig:{c['ticker']}"))
    # 6. allocation drift, 7. stale accounts, 8. next quest
    if not any(a["kind"] == "rebalance" for a in alerts):
        items += _drift_items(quote_fn)
    else:
        a = next(a for a in alerts if a["kind"] == "rebalance")
        items.append(_item("drift", 55, "Long-term mix drifted off target", a["message"][:220],
                           _act("Open rebalance plan", "go", view="invest"), None, a["created_at"], key="drift"))
    items += _stale_accounts(now)
    if with_quest:
        items += _next_quest(quote_fn)
    items.sort(key=lambda i: (i["priority"], i.get("when") or ""))
    counts = {s: sum(1 for c in cs if c["stage"] == s) for s in STAGE_IDS}
    return {"items": items, "attention": sum(1 for i in items if i["kind"] != "quest"),
            "counts": counts, "stages": [{"id": i, "label": lbl} for i, lbl, _ in STAGES],
            "generated_at": _iso(now), "demo": _demo_mode()}
