"""Ticker story builder: ordering, rating-change collapsing, missing tables,
stage guesses, broker share-change log and the routes. Temp DB, no network."""
import json
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stockfinder import db  # noqa: E402
from stockfinder.engine import story  # noqa: E402

NOW = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)


def iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).isoformat()


@pytest.fixture(autouse=True)
def fresh():
    old = db.DB_PATH
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    story._inited_for = None
    yield
    db.DB_PATH = old
    story._inited_for = None


def sig(tk, days_ago, rating, score=50.0, price=10.0):
    with db.get_conn() as c:
        c.execute("INSERT INTO signals (ran_at, ticker, score, rating, price) VALUES (?,?,?,?,?)",
                  (iso(days_ago), tk, score, rating, price))


def build(tk="NVDA"):
    return story.build(tk, now=NOW, use_pipeline=False)


def test_rating_changes_collapse_and_newest_first():
    for d, r in [(19, "Watch"), (18, "Watch"), (17, "Buy"), (16, "Buy"), (15, "Buy"), (10, "Strong Buy"), (5, "Buy")]:
        sig("NVDA", d, r)
    sig("AMD", 3, "Avoid")
    s = build()
    kinds = [e["kind"] for e in s["events"]]
    assert kinds == ["rating_down", "rating_up", "rating_up", "first_seen"]
    assert s["events"][0]["title"] == "Rating down: Strong Buy to Buy"
    assert s["events"][-1]["title"].startswith("First seen in a scan, rated Watch")
    ts = [e["ts"] for e in s["events"]]
    assert ts == sorted(ts, reverse=True)
    assert s["days_on_radar"] == 19
    assert s["stage"] == ""          # only seen in scans


def test_mixed_sources_ordering_and_stage():
    sig("NVDA", 20, "Buy")
    with db.get_conn() as c:
        c.execute("INSERT INTO watchlist (ticker, target_price, note, created_at) VALUES ('NVDA', 150, 'AI capex', ?)", (iso(12),))
        c.execute("INSERT INTO alerts_log (created_at, ticker, kind, message, price) VALUES (?, 'NVDA', 'target_hit', 'NVDA hit $150', 150)", (iso(2),))
        c.execute("INSERT INTO holdings (ticker, shares, cost_basis, bought_at, created_at) VALUES ('NVDA', 10, 140, ?, ?)", (iso(6)[:10], iso(6)))
    s = build()
    assert [e["kind"] for e in s["events"]] == ["alert", "holding_add", "watch_add", "first_seen"]
    assert "target $150.00" in s["events"][2]["detail"]
    assert s["stage"] == "Holding"
    assert s["facts"]["holding"]["id"] and s["facts"]["own_stop"] is False


def test_missing_tables_tolerated():
    with db.get_conn() as c:
        for t in ("signals", "watchlist", "alerts_log", "holdings"):
            c.execute(f"DROP TABLE {t}")
    s = build()
    assert s["events"] == [] and s["first_seen"] is None and s["stage"] == ""


def test_journal_desk_and_logged_events():
    from stockfinder.engine import analyst, journal
    journal._inited_for = None
    journal.init_tables()
    analyst._inited_for = None
    analyst.init_tables()
    with db.get_conn() as c:
        c.execute("""INSERT INTO journal (created_at, updated_at, ticker, action, entry, target, stop, status, review_at, ai_bear_case)
            VALUES (?,?,?,?,?,?,?,?,?,?)""", (iso(9), iso(8), "NVDA", "buy", 140, 170, 128, "open", iso(1), "Valuation"))
        c.execute("INSERT INTO analyst_threads (title, created_at, updated_at) VALUES ('Is NVDA stretched?', ?, ?)", (iso(4), iso(4)))
        tid = c.execute("SELECT max(id) FROM analyst_threads").fetchone()[0]
        c.execute("INSERT INTO analyst_messages (thread_id, role, content, created_at) VALUES (?, 'user', 'is $NVDA stretched', ?)", (tid, iso(4)))
        c.execute("INSERT INTO analyst_messages (thread_id, role, content, created_at) VALUES (?, 'user', 'and NVDA again', ?)", (tid, iso(3)))
        c.execute("INSERT INTO analyst_messages (thread_id, role, content, created_at) VALUES (?, 'user', 'what about NVDAX', ?)", (tid + 1, iso(3)))
    story.log_event("NVDA", "compare", "with SPY", ts=iso(0.5))
    s = build()
    kinds = [e["kind"] for e in s["events"]]
    assert kinds == ["compare", "desk", "bear", "plan"]
    plan = s["events"][-1]
    assert plan["title"] == "Planned a buy" and "stop $128.00" in plan["detail"]
    assert s["stage"] == "Review due" and s["facts"]["review_due"]
    assert s["facts"]["plan"]["stop"] == 128 and s["facts"]["own_stop"] is False


def test_broker_share_changes_logged():
    with db.get_conn() as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(holdings)")}
        if "source" not in cols:
            c.execute("ALTER TABLE holdings ADD COLUMN source TEXT")
        c.execute("INSERT INTO holdings (ticker, shares, cost_basis, created_at, source, notes) VALUES ('VTI', 5, 250, ?, 'broker:fidelity_csv', 'Fidelity · Roth')", (iso(3),))
    assert story.snapshot_shares() == 0            # first look only records a baseline
    with db.get_conn() as c:
        c.execute("UPDATE holdings SET shares=8 WHERE ticker='VTI'")
    assert story.snapshot_shares() == 1
    s = story.build("VTI", now=NOW + timedelta(days=1), use_pipeline=False)
    kinds = [e["kind"] for e in s["events"]]
    assert kinds == ["shares_change", "broker_buy"]
    assert s["events"][0]["detail"].startswith("5 to 8 shares") and s["events"][0]["tone"] == "pos"


def test_bad_ticker_and_pipeline_fallback(monkeypatch):
    with pytest.raises(ValueError):
        story.build("not a ticker!")
    # a broken pipeline module must not break the story
    import types
    fake = types.ModuleType("stockfinder.engine.pipeline")
    fake.stage_of = lambda tk: (_ for _ in ()).throw(RuntimeError("boom"))
    monkeypatch.setitem(sys.modules, "stockfinder.engine.pipeline", fake)
    import stockfinder.engine as eng
    monkeypatch.setattr(eng, "pipeline", fake, raising=False)   # the real module is already imported
    with db.get_conn() as c:
        c.execute("INSERT INTO watchlist (ticker, created_at) VALUES ('AMD', ?)", (iso(1),))
    assert story.build("AMD", now=NOW)["stage"] == "Spotted"
    fake.stage_of = lambda tk: {"stage": "researching", "label": "Researching"}
    assert story.build("AMD", now=NOW)["stage"] == "Researching"


def test_routes():
    from fastapi.testclient import TestClient
    from stockfinder import server
    c = TestClient(server.app)
    sig("MSFT", 2, "Buy")
    r = c.get("/api/story/msft")
    assert r.status_code == 200 and r.json()["ticker"] == "MSFT" and r.json()["count"] == 1
    assert c.post("/api/story/event", json={"ticker": "MSFT", "kind": "compare"}).json() == {"ok": True}
    assert c.post("/api/story/event", json={"ticker": "MSFT", "kind": "shares_change"}).status_code == 400
    assert c.post("/api/story/event", json=["x"]).status_code == 400
    assert c.get("/api/story/" + "x" * 30).status_code == 400
    assert [e["kind"] for e in c.get("/api/story/MSFT").json()["events"]][0] == "compare"
