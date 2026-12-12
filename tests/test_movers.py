"""Tests for overnight & gap movers (extended.analyse, demo bars, gap alerts, routes).
All offline: no network calls."""
import os
import sys
import tempfile
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from stockfinder.sources import extended as ex
from stockfinder.seed import demo_movers as dm


def ET(s: str) -> datetime:
    dt = datetime.fromisoformat(s)
    return dt.replace(tzinfo=ex.ET) if ex.ET is not None else dt


def bars(day: str, start: str, end: str, first: float, last: float, open_: float | None = None):
    """5-min bars from start (inclusive) to end (exclusive), linearly first→last.
    open_ overrides the very first bar's open (to build a gap)."""
    t = datetime.fromisoformat(f"{day} {start}")
    stop = datetime.fromisoformat(f"{day} {end}")
    if stop <= t:                                   # crosses midnight
        stop += timedelta(days=1)
    n = int((stop - t).total_seconds() // 300)
    out, prev = [], first
    for i in range(n):
        c = first + (last - first) * (i / (n - 1) if n > 1 else 1)
        o = open_ if (i == 0 and open_ is not None) else prev
        out.append((ex.et_epoch(t), o, max(o, c), min(o, c), c, 1000.0))
        prev = c
        t += timedelta(minutes=5)
    return out


def regular(day, first, close, open_=None):
    return bars(day, "09:30", "16:00", first, close, open_)


# --------------------------------------------------------------- analyse ---
def test_empty_bars_returns_none():
    assert ex.analyse([], ET("2026-12-14 10:00")) is None
    # only extended prints, no regular session to anchor on
    assert ex.analyse(bars("2026-12-14", "04:00", "05:00", 10, 11), ET("2026-12-14 05:30")) is None


def test_post_market_moves_vs_todays_close():
    b = (regular("2026-12-11", 99, 100)                         # Fri close 100
         + regular("2026-12-14", 102.5, 104, open_=102)          # Mon open 102, close 104
         + bars("2026-12-14", "16:00", "17:00", 104.5, 106))     # after-hours → 106
    r = ex.analyse(b, ET("2026-12-14 17:02"))
    assert r["reg_close"] == 104 and r["last"] == 106
    assert r["move_pct"] == pytest.approx(1.92, abs=0.01)
    assert r["move_session"] == "post"
    assert r["gap_pct"] == pytest.approx(2.0, abs=0.01)          # 102 vs 100
    assert r["since_open_pct"] == pytest.approx(1.96, abs=0.01)  # 104 vs 102
    assert r["last_time"].startswith("2026-12-14T16:55")
    assert 0 < len(r["spark"]) <= 60 and r["spark"][-1] == 106


def test_pre_market_moves_vs_prior_close_and_gap_is_null():
    b = (regular("2026-12-14", 100, 104)
         + bars("2026-12-14", "16:00", "20:00", 104, 106)
         + bars("2026-12-14", "21:00", "04:00", 106, 107)        # Mon-night overnight
         + bars("2026-12-15", "04:00", "07:00", 107, 109.2))
    r = ex.analyse(b, ET("2026-12-15 07:01"))
    assert r["reg_close"] == 104 and r["last"] == 109.2
    assert r["move_pct"] == pytest.approx(5.0, abs=0.01)
    assert r["move_session"] == "pre"
    assert r["gap_pct"] is None and r["since_open_pct"] is None
    assert len(r["spark"]) == 60                                  # downsampled


def test_regular_hours_gap_and_since_open():
    b = (regular("2026-12-14", 100, 104)
         + bars("2026-12-15", "04:00", "09:30", 105, 109)
         + bars("2026-12-15", "09:30", "11:00", 110, 112, open_=110))
    r = ex.analyse(b, ET("2026-12-15 11:00"))
    assert r["move_session"] == "open"
    assert r["reg_close"] == 104                                  # prior close
    assert r["move_pct"] == pytest.approx(7.69, abs=0.01)         # 112 vs 104
    assert r["gap_pct"] == pytest.approx(5.77, abs=0.01)          # 110 vs 104
    assert r["since_open_pct"] == pytest.approx(1.82, abs=0.01)   # 112 vs 110


def test_sunday_night_overnight_vs_friday_close():
    b = (regular("2026-12-10", 95, 98)
         + regular("2026-12-11", 99, 100)
         + bars("2026-12-11", "16:00", "20:00", 100, 101)
         + bars("2026-12-13", "21:00", "22:00", 102, 103))
    r = ex.analyse(b, ET("2026-12-13 22:01"))
    assert r["reg_close"] == 100
    assert r["move_pct"] == pytest.approx(3.0, abs=0.01)
    assert r["move_session"] == "overnight"
    assert r["gap_pct"] is None


def test_overnight_after_9pm_uses_same_days_close():
    # Monday 10 PM belongs to Tuesday's trading day → reference is Monday's close
    b = (regular("2026-12-11", 90, 95)
         + regular("2026-12-14", 99, 100)
         + bars("2026-12-14", "21:00", "22:00", 100.5, 101))
    r = ex.analyse(b, ET("2026-12-14 22:01"))
    assert r["reg_close"] == 100 and r["move_pct"] == pytest.approx(1.0, abs=0.01)


def test_holiday_in_between_uses_last_trading_day():
    # Thu Dec 24 early close (1 PM), Fri Dec 25 Christmas, Mon Dec 28 pre-market
    b = (regular("2026-12-23", 195, 198)
         + bars("2026-12-24", "09:30", "13:00", 198, 200)
         + bars("2026-12-24", "13:00", "17:00", 200, 202)          # early-close post session
         + bars("2026-12-27", "21:00", "04:00", 203, 204)
         + bars("2026-12-28", "04:00", "06:00", 204, 205))
    r = ex.analyse(b, ET("2026-12-28 06:01"))
    assert r["reg_close"] == 200
    assert r["move_pct"] == pytest.approx(2.5, abs=0.01)
    assert r["move_session"] == "pre"
    # and once Monday opens, the gap is vs Thursday's (pre-holiday) close
    b2 = b + bars("2026-12-28", "09:30", "10:00", 210, 211, open_=210)
    r2 = ex.analyse(b2, ET("2026-12-28 10:00"))
    assert r2["gap_pct"] == pytest.approx(5.0, abs=0.01)


def test_weekend_reflects_friday_post():
    b = (regular("2026-12-10", 95, 98)
         + regular("2026-12-11", 98.5, 100, open_=98)
         + bars("2026-12-11", "16:00", "20:00", 100, 96))
    r = ex.analyse(b, ET("2026-12-12 13:00"))
    assert r["reg_close"] == 100 and r["last"] == 96
    assert r["move_pct"] == pytest.approx(-4.0, abs=0.01)
    assert r["move_session"] == "post"
    assert r["gap_pct"] == pytest.approx(0.0, abs=0.01)


def test_no_extended_bars_is_relative_to_last_close_with_note():
    b = regular("2026-12-11", 99, 100) + regular("2026-12-14", 100, 104)
    r = ex.analyse(b, ET("2026-12-15 07:00"))
    assert r["reg_close"] == 104 and r["last"] == 104 and r["move_pct"] == 0.0
    assert r["move_session"] == "pre" and r["note"]


def test_parse_chart_drops_none_closes():
    data = {"chart": {"result": [{
        "meta": {"shortName": "Acme", "regularMarketPrice": 10.0, "currency": "USD"},
        "timestamp": [1, 2, 3],
        "indicators": {"quote": [{"open": [1, 2, None], "high": [1, 2, 3], "low": [1, 2, 3],
                                  "close": [1.5, None, 3.0], "volume": [10, 20, None]}]}}]}}
    out = ex.parse_chart(data)
    assert [b[0] for b in out["bars"]] == [1, 3]
    assert out["bars"][1][1] == 3.0                     # missing open falls back to close
    assert out["meta"]["name"] == "Acme"
    assert ex.parse_chart({}) is None and ex.parse_chart(None) is None


def test_movers_sorted_and_flagged():
    fake = {"AAA": regular("2026-12-11", 99, 100) + bars("2026-12-11", "16:00", "17:00", 100, 101),
            "BBB": regular("2026-12-11", 99, 100) + bars("2026-12-11", "16:00", "17:00", 100, 94)}
    rows = ex.movers([("AAA", "held"), ("BBB", "watch"), ("ZZZ", "signal")], 4.0,
                     now_et=ET("2026-12-12 10:00"),
                     bars_fn=lambda t: {"bars": fake[t], "meta": {"name": t}} if t in fake else None)
    assert [r["ticker"] for r in rows] == ["BBB", "AAA"]
    assert rows[0]["flag"] is True and rows[1]["flag"] is False
    assert rows[0]["group"] == "watch"


# ------------------------------------------------------------------ demo ---
@pytest.mark.parametrize("when", ["2026-12-12 15:40", "2026-12-13 22:10", "2026-12-14 07:00",
                                  "2026-12-14 11:00", "2026-12-14 17:30", "2026-12-14 20:30",
                                  "2026-12-15 02:00", "2026-12-26 10:00"])
def test_demo_bars_always_give_sensible_output(when):
    now = ET(when)
    rows = ex.movers(dm.DEMO_UNIVERSE, 4.0, now_et=now, bars_fn=lambda t: dm.demo_bars(t, now))
    assert len(rows) == len(dm.DEMO_UNIVERSE)
    nvda = next(r for r in rows if r["ticker"] == "NVDA")
    assert nvda["group"] == "held" and nvda["move_pct"] >= 4.0 and nvda["flag"]
    for r in rows:
        assert r["spark"] and r["reg_close"] > 0
    assert dm.demo_bars("NVDA", now) == dm.demo_bars("NVDA", now)   # deterministic


def test_demo_weekend_ends_friday_post_and_open_shows_tsla_gap():
    sat = dm.demo_bars("AAPL", ET("2026-12-12 12:00"))["bars"]
    assert ex.to_et(sat[-1][0]).strftime("%a %H:%M") == "Fri 19:55"
    now = ET("2026-12-14 11:00")
    r = ex.analyse(dm.demo_bars("TSLA", now)["bars"], now)
    assert r["move_session"] == "open" and r["gap_pct"] >= 5.0


# --------------------------------------------------------------- alerts ---
def _fresh_db():
    from stockfinder import db
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db._latest_memo.clear()
    db.init_db()
    return db


def test_collect_universe_priority():
    db = _fresh_db()
    from stockfinder.engine import gaps
    db.add_holding("NVDA", 1, 100.0)
    db.add_watch("NVDA")
    db.add_watch("AAPL")
    db.save_scan("full", {}, [
        {"ticker": "AAPL", "score": 90}, {"ticker": "GME", "score": 85, "is_degen": True},
        {"ticker": "MSFT", "score": 80}, {"ticker": "KO", "score": 10}])
    u = dict(gaps.collect_universe())
    assert u["NVDA"] == "held" and u["AAPL"] == "watch" and u["MSFT"] == "signal"
    assert "GME" not in u


def _row(t, group, move, gap=None, sess="post"):
    return {"ticker": t, "group": group, "move_pct": move, "gap_pct": gap, "reg_close": 120.1,
            "last": 125.6, "move_session": sess}


def test_check_and_alert_dedupes_and_notifies_once(monkeypatch):
    db = _fresh_db()
    from stockfinder import integrations
    from stockfinder.engine import gaps
    sent = []
    monkeypatch.setattr(integrations, "notify", lambda *a, **k: sent.append(a))
    now = ET("2026-12-14 17:00")
    rows = [_row("NVDA", "held", 4.6), _row("AMD", "watch", -1.0), _row("GME", "signal", 9.0)]
    fired = gaps.check_and_alert(rows, "post", now)
    assert [a["ticker"] for a in fired] == ["NVDA"]
    assert fired[0]["message"] == "NVDA +4.6% after-hours (vs $120.10 close)"
    assert len(sent) == 1
    assert gaps.check_and_alert(rows, "post", now) == []          # de-duped
    assert len(sent) == 1
    alerts = db.list_alerts()
    assert len(alerts) == 1 and alerts[0]["kind"] == "ext_move"


def test_check_and_alert_gap_at_open_and_disabled(monkeypatch):
    _fresh_db()
    from stockfinder import integrations
    from stockfinder.config import CONFIG
    from stockfinder.engine import gaps
    monkeypatch.setattr(integrations, "notify", lambda *a, **k: None)
    now = ET("2026-12-14 10:00")
    rows = [_row("TSLA", "held", 3.0, gap=5.2, sess="open"), _row("AAPL", "watch", 6.0, gap=1.0, sess="open")]
    fired = gaps.check_and_alert(rows, "open", now)
    assert [a["message"] for a in fired] == ["TSLA gapped +5.2% at the open"]
    monkeypatch.setitem(CONFIG["gaps"], "enabled", False)
    assert gaps.check_and_alert([_row("MSFT", "held", 9.0)], "post", now) == []


def test_tick_skips_closed_and_demo_never_alerts():
    _fresh_db()
    from stockfinder.engine import gaps
    assert gaps.tick(demo=True, now=ET("2026-12-12 12:00")) == []      # Saturday: closed
    assert gaps.tick(demo=True, now=ET("2026-12-14 17:00")) == []      # demo: no alerts


# ---------------------------------------------------------------- routes ---
def test_routes_in_demo_mode():
    _fresh_db()
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from stockfinder import cache, server
    from stockfinder.routes_movers import router
    cache.invalidate()
    cache._mem.clear()
    old = server.DEMO_MODE
    server.DEMO_MODE = True
    try:
        app = FastAPI()
        app.include_router(router)
        c = TestClient(app)
        r = c.get("/api/movers")
        assert r.status_code == 200
        d = r.json()
        assert set(d) >= {"session", "as_of", "threshold_pct", "rows", "note"}
        assert d["note"].startswith("Demo data") and "1%" in d["note"]
        assert d["rows"], d
        keys = {"ticker", "name", "group", "reg_close", "last", "move_pct", "move_session",
                "gap_pct", "since_open_pct", "last_time", "spark", "flag"}
        assert keys <= set(d["rows"][0])
        moves = [abs(x["move_pct"]) for x in d["rows"]]
        assert moves == sorted(moves, reverse=True)
        one = c.get("/api/movers/nvda").json()
        assert one["ticker"] == "NVDA" and one["name"]
        assert c.get("/api/movers/NOPE").status_code == 404
    finally:
        server.DEMO_MODE = old
