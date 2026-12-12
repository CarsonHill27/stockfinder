"""Overnight & gap movers: who moved outside regular hours, and gap-at-open alerts.

`payload()` builds the /api/movers response (live or demo). `tick()` is the
scheduler hook: every ~5 minutes outside the closed hours it refreshes the
movers and logs a "gap" alert (and pings your phone) when a stock you hold or
watch moves ≥ `gaps.threshold_pct` in pre-market / after-hours / overnight, or
gaps that much at the open. Each alert fires at most once per ticker per
trading day per session.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from .. import db
from ..config import CONFIG
from . import market_calendar as mc

SESSION_WORDS = {"pre": "pre-market", "post": "after-hours", "overnight": "overnight",
                 "open": "today"}
NOTE = ("Extended-hours prints are thin — overnight trading is under 1% of daily volume, "
        "with wide spreads, so treat these moves as early hints, not settled prices.")
CACHE_TTL = 120.0


def _now() -> datetime:
    from .jobs import now_et
    return now_et()


def _gcfg() -> dict:
    return CONFIG.get("gaps") or {}


def threshold() -> float:
    try:
        return float(_gcfg().get("threshold_pct", 4.0))
    except (TypeError, ValueError):
        return 4.0


# --------------------------------------------------------------- universe ---
def collect_universe() -> list[tuple[str, str]]:
    """[(ticker, group)] — holdings 'held', watchlist 'watch', top non-degen
    signals 'signal'. De-duped with priority held > watch > signal."""
    out: dict[str, str] = {}
    try:
        for h in db.list_holdings():
            t = (h.get("ticker") or "").upper()
            if t:
                out.setdefault(t, "held")
    except Exception:
        pass
    try:
        for w in db.list_watch():
            t = (w.get("ticker") or "").upper()
            if t:
                out.setdefault(t, "watch")
    except Exception:
        pass
    n = int(_gcfg().get("scope_top_signals", 25) or 0)
    if n > 0:
        try:
            latest = db.latest_scan() or {}
            rows = sorted(latest.get("rows") or [], key=lambda r: r.get("score") or 0,
                          reverse=True)
            picked = 0
            for r in rows:
                if picked >= n:
                    break
                if r.get("is_degen"):
                    continue
                t = (r.get("ticker") or "").upper()
                if not t:
                    continue
                picked += 1
                out.setdefault(t, "signal")
        except Exception:
            pass
    return list(out.items())


def _names() -> dict[str, str]:
    try:
        latest = db.latest_scan() or {}
        return {(r.get("ticker") or "").upper(): r.get("name") or ""
                for r in latest.get("rows") or [] if r.get("name")}
    except Exception:
        return {}


def _demo_universe(real: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Demo mode only has synthetic bars for the sample tickers: keep the user's
    ones that are covered, then pad with the demo set (up to ~10)."""
    from ..seed.demo_movers import DEMO_UNIVERSE
    from ..seed.sample_data import SAMPLE_QUOTES
    out = {t: g for t, g in real if t in SAMPLE_QUOTES}
    for t, g in DEMO_UNIVERSE:
        if len(out) >= 10:
            break
        out.setdefault(t, g)
    return list(out.items())


# ---------------------------------------------------------------- payload ---
def compute_rows(universe: list[tuple[str, str]], demo: bool,
                 now: datetime | None = None) -> list[dict]:
    from ..sources import extended
    now = now or _now()
    names = _names()
    if demo:
        from ..seed import demo_movers
        names = {**demo_movers.NAMES, **names}
        bars_fn = lambda t: demo_movers.demo_bars(t, now)  # noqa: E731
    else:
        bars_fn = extended.fetch_bars
    return extended.movers(universe, threshold(), now_et=now, bars_fn=bars_fn, names=names)


def payload(demo: bool, now: datetime | None = None) -> dict[str, Any]:
    """The /api/movers response."""
    now = now or _now()
    real = collect_universe()
    universe = _demo_universe(real) if demo else real
    rows = compute_rows(universe, demo, now)
    sess = mc.session(now if now.tzinfo is None else now.replace(tzinfo=None))
    note = NOTE
    if sess == "open":
        note = ("Market open: move = change vs the prior close, gap = today's open vs the "
                "prior close. " + NOTE)
    elif sess == "closed":
        note = "Market closed — showing the last extended-hours prints vs the last close. " + NOTE
    if any(r.get("note") for r in rows):
        note += " Some tickers have no extended-hours prints yet (Yahoo doesn't always carry overnight trades)."
    if demo:
        note = "Demo data. " + note
    return {"session": sess, "as_of": now.isoformat(timespec="seconds"),
            "threshold_pct": threshold(), "rows": rows, "note": note}


def cache_key(demo: bool) -> str:
    return ("demo:" if demo else "live:") + "movers"


# ----------------------------------------------------------------- alerts ---
def _message(row: dict, kind: str) -> str:
    t = row["ticker"]
    if kind == "gap":
        return f"{t} gapped {row['gap_pct']:+.1f}% at the open"
    word = SESSION_WORDS.get(row.get("move_session") or "", "extended hours")
    return f"{t} {row['move_pct']:+.1f}% {word} (vs ${row['reg_close']:,.2f} close)"


def check_and_alert(rows: list[dict], session: str, now: datetime | None = None,
                    notify: bool | None = None) -> list[dict]:
    """Log a 'gap' alert for held/watch rows that moved ≥ threshold.

    During regular hours only the gap at the open counts (the day's move is the
    existing alerts' job); in pre/post/overnight the extended move counts.
    De-duped once per ticker per trading day per session via the kv table."""
    g = _gcfg()
    if not g.get("enabled", True) or session == "closed":
        return []
    thr = threshold()
    now = now or _now()
    trading_date = mc.info(now if now.tzinfo is None else now.replace(tzinfo=None))["trading_date"]
    send = g.get("notify", True) if notify is None else notify
    fired = []
    for r in rows:
        if r.get("group") not in ("held", "watch"):
            continue
        if session == "open":
            val, kind_s = r.get("gap_pct"), "gap"
        else:
            val, kind_s = r.get("move_pct"), session
        if val is None or abs(val) < thr:
            continue
        key = f"gap_fired:{r['ticker']}:{trading_date}:{kind_s}"
        try:
            if db.kv_get(key):
                continue
        except Exception:
            pass
        msg = _message(r, "gap" if kind_s == "gap" else "move")
        # separate kinds so a pre-market move and the gap at the open can both alert the same day
        akind = "gap" if kind_s == "gap" else "ext_move"
        created = db.log_alert(r["ticker"], akind, msg, r.get("last"))
        try:
            db.kv_set(key, {"at": now.isoformat(timespec="seconds"), "msg": msg})
        except Exception:
            pass
        if not created:
            continue
        alert = {"ticker": r["ticker"], "kind": akind, "message": msg, "price": r.get("last"),
                 "session": kind_s, "group": r.get("group")}
        fired.append(alert)
        if send:
            try:
                from .. import integrations
                integrations.notify(f"StockFinder: {r['ticker']} gap mover", msg,
                                    kind="buy" if val > 0 else "sell")
            except Exception:
                pass
    return fired


# ------------------------------------------------------------------- tick ---
def tick(demo: bool | None = None, now: datetime | None = None) -> list[dict]:
    """Scheduler hook (call every ~5 min; safe anytime). Refreshes movers and
    fires gap alerts. In demo mode it only warms the cache from synthetic bars
    (no network, no alerts). Returns the alerts fired."""
    try:
        if demo is None:
            try:
                from .. import server
                demo = bool(server.DEMO_MODE)
            except Exception:
                demo = False
        now = now or _now()
        sess = mc.session(now if now.tzinfo is None else now.replace(tzinfo=None))
        if sess == "closed":
            return []
        data = payload(demo, now)
        try:   # hand the fresh result to the /api/movers cache
            from .. import cache
            cache.warm(cache_key(demo), 0, lambda: data)
        except Exception:
            pass
        if demo:
            # synthetic prices must never land in the real alert log or ping a phone
            return []
        return check_and_alert(data["rows"], sess, now)
    except Exception:
        return []
