"""Quests: every quest's computation against a temp DB, the client-reported merge,
levels, the once-only "new" completions (per mode), the brokerage-table guard,
and the routes. Offline; config.yaml is never written."""
import copy
import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stockfinder import config, db  # noqa: E402
from stockfinder.engine import analyst, investing, journal, quests  # noqa: E402


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    old_path = db.DB_PATH
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    db._latest_memo.clear()
    journal._inited_for = None
    analyst._inited_for = None
    investing._inited_for = None
    saved = {k: copy.deepcopy(config.CONFIG.get(k)) for k in ("risk", "investing", "keys", "journal")}
    config.CONFIG["risk"]["account_size"] = 0.0
    config.CONFIG["investing"].update({"targets": [], "dca_amount": 0.0})
    monkeypatch.setattr(config, "save_user_config",
                        lambda p: (_ for _ in ()).throw(AssertionError("no config writes in tests")))
    from stockfinder import server
    old_demo = server.DEMO_MODE
    server.DEMO_MODE = False
    yield
    server.DEMO_MODE = old_demo
    for k, v in saved.items():
        config.CONFIG[k] = v
    db.DB_PATH = old_path
    db._latest_memo.clear()
    journal._inited_for = None
    analyst._inited_for = None
    investing._inited_for = None


def Q(**prices):
    return lambda t: {"price": prices[t]} if t in prices else None


def state(quote_fn=None, client=None):
    return {q["id"]: q for q in quests.evaluate(quests.facts(quote_fn, client or {}))}


def _plan(**kw):
    d = {"ticker": "ACME", "action": "buy", "account": "real", "thesis": "Cheap and growing",
         "invalidation": "Revenue shrinks", "entry": 100, "target": 120, "stop": 90}
    d.update(kw)
    return journal.create_entry(d, Q(ACME=100.0, SPY=500.0))


def test_quest_catalogue_is_habits_only():
    assert len(quests.QUESTS) == len(quests.BY_ID) >= 12
    for q in quests.QUESTS:
        assert q["tier"] in quests.TIERS and q["chain"] in quests.CHAINS
        assert q["task"] and q["why"] and q["where"]
        text = (q["name"] + q["task"] + q["why"]).lower()
        # never reward volume, buys, returns or degen plays
        for bad in ("profit target", "make money", "number of trades", "degen play", "% return", "win "):
            assert bad not in text, (q["id"], bad)
    assert {q["tier"] for q in quests.QUESTS} == set(quests.TIERS)


def test_nothing_done_on_an_empty_db():
    s = state()
    assert not any(q["done"] for q in s.values())
    assert s["exits"]["note"] == "add a holding first" and s["diversified"]["note"] == "add your holdings first"


def test_bankroll_map_steady():
    config.CONFIG["risk"]["account_size"] = 5000
    config.CONFIG["investing"].update({"targets": [{"ticker": "VTI", "pct": 100}], "dca_amount": 250})
    s = state()
    assert s["bankroll"]["done"] and s["map"]["done"] and s["steady"]["done"]
    assert s["map"]["note"] == "1 targets set"


def test_demo_sample_long_term_plan_does_not_count(monkeypatch):
    monkeypatch.setattr(investing, "settings", lambda: {"targets": [{"ticker": "VTI", "pct": 100}],
                                                        "targets_sample": True, "dca_amount": 500})
    s = state()
    assert not s["map"]["done"] and not s["steady"]["done"]


def test_vault_only_when_broker_table_exists_and_has_rows():
    assert quests.table_exists("broker_accounts") is False
    assert state()["vault"]["progress"] == 0
    with db.get_conn() as conn:
        conn.execute("CREATE TABLE broker_accounts (id INTEGER PRIMARY KEY, name TEXT)")
    assert not state()["vault"]["done"]
    with db.get_conn() as conn:
        conn.execute("INSERT INTO broker_accounts (name) VALUES ('Fidelity')")
    assert state()["vault"]["done"]


def test_journal_quests_plan_bear_pass_feel_debrief_lesson_fullcircle():
    # an incomplete buy (no stop) doesn't count as a plan
    _plan(stop=None, target=None)
    assert not state()["plan"]["done"]
    e = _plan(emotion="calm")
    s = state()
    assert s["plan"]["done"] and s["feel"]["progress"] == 1 and not s["bear"]["done"]
    journal.update_entry(e["id"], {"ai_bear_case": "**Bear case** it could fall"})
    assert state()["bear"]["done"]
    journal.create_entry({"ticker": "XYZ", "action": "pass", "thesis": "too hyped", "emotion": "fomo"}, Q(XYZ=5.0))
    s = state()
    assert s["pass"]["done"] and s["feel"]["progress"] == 2
    # reviews + lessons; the full loop needs plan_followed True on a buy with a bear case
    journal.review_entry(e["id"], Q(ACME=110.0, SPY=505.0), None, lesson="Waited for my price", plan_followed=True)
    s = state()
    assert s["debrief"]["progress"] == 1 and s["lesson"]["progress"] == 1 and s["fullcircle"]["done"]
    for i in range(4):
        x = _plan(ticker=f"T{i}", emotion="bored")
        journal.review_entry(x["id"], Q(**{f"T{i}": 100.0, "SPY": 500.0}), None,
                             lesson="noted" if i < 2 else "", plan_followed=False)
    s = state()
    assert s["debrief"]["done"] and s["debrief"]["progress"] == 5
    assert s["lesson"]["done"] and s["feel"]["done"]


def test_fullcircle_needs_plan_followed():
    e = _plan()
    journal.update_entry(e["id"], {"ai_bear_case": "bear"})
    journal.review_entry(e["id"], Q(ACME=95.0, SPY=500.0), None, plan_followed=False)
    assert not state()["fullcircle"]["done"]


def test_exit_rules_on_every_holding():
    a = db.add_holding("AAPL", 10, 100, stop_loss_pct=8)
    db.add_holding("MSFT", 10, 100)
    s = state()
    assert s["exits"]["progress"] == 1 and s["exits"]["goal"] == 2 and not s["exits"]["done"]
    assert s["exits"]["note"] == "1 of 2 holdings protected"
    db.add_holding("KO", 1, 10, trailing_stop_pct=10)
    db.update_holding(a, stop_loss_pct=None)        # take-profit alone isn't an exit for when you're wrong
    db.update_holding(a, take_profit_pct=20)
    assert state()["exits"]["progress"] == 1
    for h in db.list_holdings():
        db.update_holding(h["id"], stop_loss_pct=7)
    assert state()["exits"]["done"]


def test_diversified_uses_live_prices_and_exempts_broad_funds():
    db.add_holding("VTI", 10, 100)                  # a big index fund is diversified on its own
    assert state()["diversified"]["done"]
    db.add_holding("NVDA", 1, 100)                  # ~9% at cost
    s = state()
    assert s["diversified"]["done"] and "NVDA at 9.1%" in s["diversified"]["note"]
    # NVDA doubles -> now ~16.7% of the portfolio by market value
    s = state(Q(VTI=100.0, NVDA=200.0))
    assert not s["diversified"]["done"] and s["diversified"]["progress"] == 1
    assert "NVDA at 16.7%" in s["diversified"]["note"]
    # bad quotes fall back to cost basis rather than breaking
    s = state(lambda t: (_ for _ in ()).throw(RuntimeError("offline")))
    assert s["diversified"]["done"]


def test_watchlist_needs_intent():
    db.add_watch("AMD", 140, "")
    db.add_watch("KO", None, "dividend core")
    db.add_watch("PLTR", None, "")
    assert state()["stalk"]["progress"] == 2
    db.add_watch("SOFI", 9.5, "")
    assert state()["stalk"]["done"]


def test_scans_count_full_only():
    for _ in range(9):
        db.save_scan("full", {}, [])
    db.save_scan("degen", {}, [])
    assert state()["scout"]["progress"] == 9
    db.save_scan("full", {}, [])
    assert state()["scout"]["done"]


def test_counsel_needs_a_risk_question():
    t = analyst.create_thread("x")
    analyst.add_message(t["id"], "user", "What is NVDA's P/E?")
    assert not state()["counsel"]["done"]
    analyst.add_message(t["id"], "assistant", "bear case blah")     # the desk's words don't count
    assert not state()["counsel"]["done"]
    analyst.add_message(t["id"], "user", "What could go WRONG with this?")
    assert state()["counsel"]["done"]


def test_client_reported_guides_cards_report_merge():
    quests.merge_client({"guides": ["Start here", "Earnings"], "cards": 9, "views": []})
    quests.merge_client({"guides": ["Earnings", "Risk"], "cards": 4, "views": ["report"]})   # union / max
    st = quests.client_state()
    assert st == {"guides": ["Earnings", "Risk", "Start here"], "cards": 9, "views": ["report"]}
    s = {q["id"]: q for q in quests.evaluate(quests.facts(None, st))}
    assert s["guides"]["done"] and s["report"]["done"] and s["cards"]["progress"] == 9
    quests.merge_client({"cards": 15, "guides": "not a list", "views": [{"x": 1}]})
    assert quests.client_state()["cards"] == 15 and quests.client_state()["guides"] == ["Earnings", "Risk", "Start here"]


def test_levels():
    assert quests.level_for(0)["level"] == 1 and quests.level_for(0)["title"] == "Fresh adventurer"
    l5 = quests.level_for(150)
    assert l5["level"] == 5 and l5["to_next"] == 50 and l5["pct"] == 17 and l5["title"] == "Journeyman"
    top = quests.level_for(sum(quests.TIERS[q["tier"]] for q in quests.QUESTS))
    assert top["level"] == len(quests.LEVELS) and top["next_at"] is None and top["pct"] == 100
    assert top["title"] == "Legend of the long game"


def test_summary_new_fires_once_and_first_sync_is_silent():
    config.CONFIG["risk"]["account_size"] = 1000
    s1 = quests.summary(None, {}, True)
    assert s1["new"] == [] and s1["completed"] == 1 and s1["level"]["points"] == 10    # silent seed
    db.add_watch("A", 1, "")
    db.add_watch("B", 1, "")
    db.add_watch("C", 1, "")
    s2 = quests.summary(None, {}, True)
    assert [n["id"] for n in s2["new"]] == ["stalk"]
    assert quests.summary(None, {}, True)["new"] == []
    done = {q["id"]: q for q in s2["quests"] if q["done"]}
    assert done["stalk"]["completed_at"] and done["bankroll"]["completed_at"]
    # read-only summary records nothing
    db.add_holding("VTI", 1, 100, stop_loss_pct=5)
    ro = quests.summary(None, None, False)
    assert ro["new"] == [] and {"exits", "diversified"} <= {q["id"] for q in ro["quests"] if q["done"]}
    assert [n["id"] for n in quests.summary(None, {}, True)["new"]] == ["exits", "diversified"]


def test_demo_and_live_keep_separate_completion_sets():
    from stockfinder import server
    quests.summary(None, {}, True)
    server.DEMO_MODE = True
    quests.merge_client({"guides": ["a", "b", "c"]})
    s = quests.summary(None, {}, True)
    assert s["demo"] is True and s["new"] == []                     # first demo sync is silent too
    server.DEMO_MODE = False
    assert quests.client_state()["guides"] == []                    # demo progress didn't leak


def test_routes(monkeypatch):
    from fastapi.testclient import TestClient
    from stockfinder import server
    from stockfinder.routes_quests import router  # noqa: F401  (module import is the registration)
    monkeypatch.setattr(server, "_qfn", lambda: (lambda t: None))
    c = TestClient(server.app)
    g = c.get("/api/quests").json()
    assert g["total"] == len(quests.QUESTS) and g["level"]["level"] == 1 and g["new"] == []
    assert db.kv_get(quests._key(quests.DONE_KEY)) is None          # GET records nothing
    s = c.post("/api/quests/sync", json={"guides": ["x", "y", "z"], "cards": 2}).json()
    assert {q["id"]: q for q in s["quests"]}["guides"]["done"] and s["new"] == []
    s = c.post("/api/quests/sync", json={"views": ["report"]}).json()
    assert [n["id"] for n in s["new"]] == ["report"]
    assert c.post("/api/quests/sync", content="not json").status_code == 200
