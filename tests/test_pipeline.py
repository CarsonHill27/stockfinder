"""Idea pipeline, trade inbox and Today: stage derivation, next actions, the
broker diff → inbox → journal round trip, and Today ordering. Offline, temp DB."""
import copy
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stockfinder import config, db, server  # noqa: E402
from stockfinder.engine import brokerage as bk  # noqa: E402
from stockfinder.engine import journal, pipeline  # noqa: E402


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    old_path, old_demo = db.DB_PATH, server.DEMO_MODE
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    db._latest_memo.clear()
    journal._inited_for = None
    bk._inited_for = None
    saved = {k: copy.deepcopy(config.CONFIG.get(k)) for k in ("risk", "investing", "journal", "brokerage")}
    config.CONFIG["investing"].update({"targets": []})
    monkeypatch.setattr(config, "save_user_config",
                        lambda p: (_ for _ in ()).throw(AssertionError("no config writes in tests")))
    monkeypatch.setattr(bk.requests, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no network")))
    server.DEMO_MODE = False
    yield
    server.DEMO_MODE = old_demo
    for k, v in saved.items():
        config.CONFIG[k] = v
    db.DB_PATH = old_path
    db._latest_memo.clear()
    journal._inited_for = None
    bk._inited_for = None


def Q(**p):
    return lambda t: {"price": p[t]} if t in p else None


QF = Q(ACME=100.0, BOLT=50.0, CRUX=20.0, SPY=500.0)
NOW = datetime(2026, 12, 18, 15, tzinfo=timezone.utc)


def plan(tk="ACME", **kw):
    d = {"ticker": tk, "action": "buy", "account": "real", "thesis": "Cheap and growing fast",
         "invalidation": "Revenue shrinks", "entry": 100, "target": 120, "stop": 90}
    d.update(kw)
    return journal.create_entry(d, QF)


def stage(tk):
    return pipeline.stage_of(tk, QF)


def card(tk, **kw):
    return next(c for c in pipeline.cards(QF, kw.get("rows", [])) if c["ticker"] == tk)


# ------------------------------------------------------------ stage derivation --
def test_untouched_ticker_has_no_stage():
    assert stage("ZZZZ") is None
    assert pipeline.cards(QF, []) == []


def test_spotted_then_researching_from_existing_watchlist_data():
    db.add_watch("ACME")
    assert stage("ACME") == "spotted"
    db.add_watch("ACME", 95.0, "")
    assert stage("ACME") == "researching"
    db.add_watch("ACME", None, "Waiting for earnings")
    assert stage("ACME") == "researching"


def test_desk_question_counts_as_research():
    from stockfinder.engine import analyst
    analyst._inited_for = None
    analyst.init_tables()
    db.add_watch("BOLT")
    with db.get_conn() as conn:
        conn.execute("INSERT INTO analyst_threads (title, created_at, updated_at) VALUES ('t', ?, ?)",
                     (db.now_iso(), db.now_iso()))
        conn.execute("INSERT INTO analyst_messages (thread_id, role, content, created_at) VALUES (1,'user',?,?)",
                     ("What could go wrong with $BOLT?", db.now_iso()))
    assert stage("BOLT") == "researching"
    assert "desk" in card("BOLT")["why"]


def test_planned_holding_review_done_lifecycle():
    db.add_watch("ACME", 95.0, "note")
    e = plan()
    assert stage("ACME") == "planned"
    db.add_holding("ACME", 10, 100.0, "2026-12-01")
    assert stage("ACME") == "holding"
    # sold by hand: holding removed, plan closed → review due
    for h in db.list_holdings():
        db.delete_holding(h["id"])
    journal.close_entry(e["id"], 110.0, QF)
    assert stage("ACME") == "review"
    journal.review_entry(e["id"], QF, None, lesson="ok")
    db.delete_watch("ACME")
    assert stage("ACME") == "done"


def test_derive_is_pure_and_holding_wins():
    hold = {"shares": 5, "broker": True, "since": NOW, "own_stop": False, "rules": {"id": 1}}
    d = pipeline.derive("X", watch={"note": "x"}, hold=hold, entries=[], events=[], desk_at=None, now=NOW)
    assert d["stage"] == "holding" and "broker" in d["why"]
    due = {"id": 1, "action": "buy", "status": "open", "due": True, "created_at": "2026-11-01T00:00:00+00:00",
           "review_at": "2026-12-01T00:00:00+00:00"}
    assert pipeline.derive("X", watch=None, hold=None, entries=[due], events=[], desk_at=None, now=NOW)["stage"] == "review"
    sell = {"id": 9, "kind": "sell", "shares_delta": -5, "detected_at": "2026-12-17T00:00:00+00:00"}
    d = pipeline.derive("X", watch=None, hold=None, entries=[], events=[sell], desk_at=None, now=NOW)
    assert d["stage"] == "review" and "sold 5" in d["why"]
    old = {"id": 2, "action": "buy", "status": "reviewed", "created_at": "2025-01-01T00:00:00+00:00",
           "updated_at": "2025-02-01T00:00:00+00:00", "outcome": {"graded_at": "2025-02-01T00:00:00+00:00"}}
    assert pipeline.derive("X", watch=None, hold=None, entries=[old], events=[], desk_at=None, now=NOW) is None


# ----------------------------------------------------------------- next actions --
def test_next_actions_per_stage():
    db.add_watch("ACME")
    assert card("ACME")["next_action"]["do"] == "ticker"
    db.add_watch("ACME", 90.0, "")
    na = card("ACME")["next_action"]
    assert na == {"label": "Write a plan", "do": "plan", "ticker": "ACME"}
    e = plan(stop=None)
    na = card("ACME")["next_action"]
    assert na["label"] == "Log the buy" and na["entry_id"] == e["id"] and na["price"] == 100
    db.add_holding("ACME", 10, 100.0, "2026-12-01")
    na = card("ACME")["next_action"]
    assert na["label"] == "Set a stop" and na["do"] == "rules" and na["holding_id"]
    h = db.list_holdings()[0]
    db.update_holding(h["id"], stop_loss_pct=-10)
    assert card("ACME")["next_action"]["label"] == "Check in"


def test_holding_without_plan_suggests_writing_it():
    db.add_holding("BOLT", 3, 50.0, "2026-12-01")
    db.update_holding(db.list_holdings()[0]["id"], trailing_stop_pct=8)
    c = card("BOLT")
    assert c["next_action"]["label"] == "Write the plan"
    assert c["held"]["shares"] == 3 and c["held"]["pl"] == 0


def test_card_key_facts():
    rows = [{"ticker": "ACME", "rating": "Strong Buy", "score": 81, "price": 110.0, "name": "Acme Corp"}]
    db.add_watch("ACME", 95.0, "x")
    plan()
    db.add_holding("ACME", 10, 100.0, "2026-12-01")
    c = card("ACME", rows=rows)
    assert c["signal"] == {"rating": "Strong Buy", "score": 81}
    assert c["price"] == 110.0 and c["held"]["pl"] == 100.0 and c["held"]["pl_pct"] == 10.0
    assert c["plan"]["entry"] == 100 and c["plan"]["stop"] == 90 and c["plan"]["target"] == 120
    assert c["days_in_stage"] is not None and c["can_drop"] is False


def test_pin_and_drop():
    db.add_watch("ACME")
    db.add_watch("BOLT")
    pipeline.pin("BOLT")
    cs = pipeline.cards(QF, [])
    assert cs[0]["ticker"] == "BOLT" and cs[0]["pinned"]
    r = pipeline.drop("ACME")
    assert r["removed_from_watchlist"] and "ACME" not in {w["ticker"] for w in db.list_watch()}
    assert [c["ticker"] for c in pipeline.cards(QF, [])] == ["BOLT"]
    db.add_holding("BOLT", 1, 50.0, None)
    with pytest.raises(pipeline.PipelineError):
        pipeline.drop("BOLT")


def test_dropped_idea_returns_on_new_activity():
    e = plan("CRUX", action="pass")
    journal.review_entry(e["id"], QF, None)
    assert stage("CRUX") == "done"
    pipeline.drop("CRUX")
    assert not [c for c in pipeline.cards(QF, []) if c["ticker"] == "CRUX"]
    import time
    time.sleep(0.05)
    db.add_watch("CRUX")
    assert [c["ticker"] for c in pipeline.cards(QF, [])] == ["CRUX"]


# --------------------------------------------------------- broker diff → inbox --
def test_position_diff_kinds_and_noise():
    old = [{"ticker": "ACME", "shares": 10, "price": 100}, {"ticker": "BOLT", "shares": 5, "price": 50},
           {"ticker": "DRIP", "shares": 100, "price": 10}, {"ticker": "SPAXX", "shares": 900, "is_cash": 1},
           {"ticker": "GONE", "shares": 2, "price": 7, "cost_basis_per_share": 5}]
    new = [{"ticker": "ACME", "shares": 15, "price": 101}, {"ticker": "BOLT", "shares": 2, "price": 49},
           {"ticker": "DRIP", "shares": 100.4, "price": 10}, {"ticker": "SPAXX", "shares": 100, "is_cash": 1},
           {"ticker": "NEWB", "shares": 3, "price": 30}]
    ev = {e["ticker"]: e for e in bk.position_diff(old, new)}
    assert set(ev) == {"ACME", "BOLT", "GONE", "NEWB"}
    assert ev["ACME"]["kind"] == "increase" and ev["ACME"]["shares_delta"] == 5
    assert ev["BOLT"]["kind"] == "decrease" and ev["BOLT"]["shares_delta"] == -3
    assert ev["GONE"]["kind"] == "sell" and ev["GONE"]["cost_basis"] == 5 and ev["GONE"]["price"] == 7
    assert ev["NEWB"]["kind"] == "buy" and ev["NEWB"]["price"] == 30
    # an account that suddenly reads empty is a bad read, not a fire sale
    assert bk.position_diff(old, []) == []


def _acct(*pos):
    return [{"external_id": "X1", "name": "Individual", "kind": "taxable", "institution": "Fidelity",
             "positions": [{"ticker": t, "shares": s, "price": p, "cost_basis_per_share": p, "market_value": s * p}
                           for t, s, p in pos]}]


def _events():
    with db.get_conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM broker_events ORDER BY id")]


def test_first_sync_is_history_then_changes_hit_the_inbox():
    bk.store_accounts("snaptrade", _acct(("ACME", 10, 100.0), ("BOLT", 4, 50.0)), replace_all=True)
    assert _events() == []                       # first-ever sync: never "new trades"
    bk.store_accounts("snaptrade", _acct(("ACME", 15, 101.0), ("BOLT", 4, 50.0), ("CRUX", 3, 20.0)), replace_all=True)
    ev = {e["ticker"]: e for e in _events()}
    assert ev["ACME"]["kind"] == "increase" and ev["ACME"]["shares_delta"] == 5 and ev["ACME"]["status"] == "open"
    assert ev["CRUX"]["kind"] == "buy" and "BOLT" not in ev
    assert ev["ACME"]["account"].startswith("Fidelity")
    items = pipeline.inbox()
    t = next(i for i in items if i["ticker"] == "ACME")
    assert t["title"] == "You bought 5 ACME more in Fidelity"


def test_demo_syncs_never_fire():
    bk.store_accounts("fidelity_csv", _acct(("ACME", 10, 100.0)), replace_all=False, demo=True)
    bk.store_accounts("fidelity_csv", _acct(("ACME", 20, 100.0)), replace_all=False, demo=True)
    assert _events() == []


def test_link_buy_to_plan_marks_it_executed():
    e = plan()
    bk.store_accounts("snaptrade", _acct(("BOLT", 1, 50.0)), replace_all=True)
    bk.store_accounts("snaptrade", _acct(("BOLT", 1, 50.0), ("ACME", 5, 99.5)), replace_all=True)
    it = next(i for i in pipeline.inbox() if i["ticker"] == "ACME")
    assert it["suggested_plan_id"] == e["id"] and it["plans"][0]["id"] == e["id"]
    r = pipeline.link_plan(it["id"], e["id"])
    ex = r["entry"]["outcome"]["executed"]
    assert ex["shares"] == 5 and ex["price"] == 99.5 and r["entry"]["status"] == "open"
    assert _events()[0]["status"] == "linked" and _events()[0]["matched_plan_id"] == e["id"]
    with pytest.raises(pipeline.PipelineError):
        pipeline.link_plan(it["id"], e["id"])          # already handled
    # executed survives the review
    rv = journal.review_entry(e["id"], QF, None)
    assert rv["outcome"]["executed"]["shares"] == 5


def test_unplanned_buy_is_flagged_for_the_review():
    bk.store_accounts("snaptrade", _acct(("BOLT", 1, 50.0)), replace_all=True)
    bk.store_accounts("snaptrade", _acct(("BOLT", 1, 50.0), ("CRUX", 10, 20.0)), replace_all=True)
    it = next(i for i in pipeline.inbox() if i["ticker"] == "CRUX")
    assert it["plans"] == [] and "unplanned" in it["question"]
    e = pipeline.log_unplanned(it["id"], QF)["entry"]
    assert e["signal_snapshot"]["unplanned"] and e["entry"] == 20.0 and e["size_usd"] == 200.0
    assert any("unplanned" in n for n in e["process"]["notes"]) and not e["process"]["good"]


def test_sale_closes_the_plan_and_opens_the_review():
    e = plan()
    bk.store_accounts("snaptrade", _acct(("ACME", 10, 100.0), ("BOLT", 1, 50.0)), replace_all=True)
    bk.store_accounts("snaptrade", _acct(("BOLT", 1, 50.0)), replace_all=True)
    it = next(i for i in pipeline.inbox() if i["ticker"] == "ACME")
    assert it["kind"] == "sell" and it["question"] == "Review this trade?"
    assert stage("ACME") == "review"
    r = pipeline.review_sale(it["id"], QF)
    assert r["review_id"] == e["id"] and r["entry"]["status"] == "closed" and r["entry"]["exit_price"] == 100.0
    assert stage("ACME") == "review"                  # now waiting on the journal review itself


def test_sale_without_plan_creates_unplanned_entry_at_cost():
    bk.store_accounts("snaptrade", _acct(("ACME", 10, 80.0), ("BOLT", 1, 50.0)), replace_all=True)
    bk.store_accounts("snaptrade", _acct(("BOLT", 1, 50.0)), replace_all=True)
    it = next(i for i in pipeline.inbox() if i["ticker"] == "ACME")
    r = pipeline.review_sale(it["id"], QF)
    assert r["entry"]["entry"] == 80.0 and r["entry"]["signal_snapshot"]["unplanned"]
    assert r["entry"]["status"] == "closed"


def test_dismiss_and_demo_events_purged_live():
    bk.store_accounts("snaptrade", _acct(("ACME", 10, 80.0)), replace_all=True)
    bk.store_accounts("snaptrade", _acct(("ACME", 20, 80.0)), replace_all=True)
    pipeline.dismiss(pipeline.inbox()[0]["id"])
    assert pipeline.inbox() == []
    server.DEMO_MODE = True
    assert pipeline.seed_demo_if_empty(QF) is True and len(pipeline.inbox()) == 3
    assert all(i["demo"] for i in pipeline.inbox())
    server.DEMO_MODE = False
    assert pipeline.inbox() == []


def test_log_buy_records_holding_and_executes_plan():
    e = plan()
    r = pipeline.log_buy("acme", 4, 98.0, e["id"])
    assert r["entry"]["outcome"]["executed"]["shares"] == 4
    assert db.list_holdings()[0]["ticker"] == "ACME"
    with pytest.raises(pipeline.PipelineError):
        pipeline.log_buy("ACME", 0, 98.0)


# ----------------------------------------------------------------------- today --
def test_today_orders_by_urgency():
    # watchlist name with a strong signal, a review due, a sell-rule alert, an inbox item, earnings
    db.add_watch("BOLT", 45.0, "")
    old = plan("CRUX", action="pass")
    with db.get_conn() as conn:
        conn.execute("UPDATE journal SET review_at=? WHERE id=?", ("2026-01-01T00:00:00+00:00", old["id"]))
    db.add_holding("ACME", 10, 100.0, "2026-12-01")
    db.log_alert("ACME", "stop_loss", "ACME fell through your stop", 88.0)
    db.log_alert("ACME", "sentiment_reversal", "ignored kind", 88.0)
    bk.store_accounts("snaptrade", _acct(("ACME", 10, 100.0)), replace_all=True)
    bk.store_accounts("snaptrade", _acct(("ACME", 10, 100.0), ("DUNE", 2, 10.0)), replace_all=True)
    soon = (datetime.now(timezone.utc) + timedelta(days=1)).date().isoformat()
    rows = [{"ticker": "BOLT", "rating": "Strong Buy", "score": 84, "price": 50.0},
            {"ticker": "ACME", "rating": "Watch", "score": 50, "price": 90.0}]
    t = pipeline.today(QF, [{"ticker": "ACME", "date": soon, "when": "after close"},
                            {"ticker": "ZZZZ", "date": soon}], rows, with_quest=False)
    kinds = [i["kind"] for i in t["items"]]
    assert kinds == ["inbox", "sell_rule", "earnings", "review", "signal"]
    assert t["items"][2]["title"] == "ACME reports earnings tomorrow"
    assert t["items"][4]["action"]["label"] == "Write a plan"
    assert t["attention"] == 5 and t["counts"]["holding"] == 1 and t["counts"]["researching"] == 1
    assert all({"icon", "title", "why", "action"} <= set(i) for i in t["items"])


def test_today_stale_account_and_quiet_day():
    t = pipeline.today(QF, [], [], with_quest=False)
    assert t["items"] == [] and t["attention"] == 0
    bk.store_accounts("snaptrade", _acct(("ACME", 1, 1.0)), replace_all=True)
    with db.get_conn() as conn:
        conn.execute("UPDATE broker_accounts SET last_sync=?", ("2026-01-01T00:00:00+00:00",))
    t = pipeline.today(QF, [], [], with_quest=False)
    assert [i["kind"] for i in t["items"]] == ["sync"]


def test_routes():
    from fastapi.testclient import TestClient
    c = TestClient(server.app)
    db.add_watch("ACME", 90.0, "n")
    b = c.get("/api/pipeline").json()
    assert [s["id"] for s in b["stages"]] == pipeline.STAGE_IDS
    assert b["cards"][0]["ticker"] == "ACME" and b["cards"][0]["stage"] == "researching"
    assert c.get("/api/pipeline/stage/acme").json() == {"ticker": "ACME", "stage": "researching"}
    assert "items" in c.get("/api/today").json()
    assert c.post("/api/pipeline/inbox/999/dismiss").status_code == 400
    assert c.post("/api/pipeline/drop", json={"ticker": "ACME"}).json()["ok"]
