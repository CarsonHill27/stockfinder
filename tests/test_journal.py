"""Decision journal: CRUD, plan maths, checklist, grading & the 2×2, stats,
the AI bear case (no key / demo template / mocked Anthropic), demo leak guard,
tick alerts and routes. Temp DB per test, fake quotes, no network, and the real
config.yaml is never written."""
import copy
import os
import sys
import tempfile
from datetime import timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stockfinder import cache, config, db  # noqa: E402
from stockfinder.engine import journal  # noqa: E402

ALL = {c["id"]: True for c in journal.checklist_def()}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    old_path = db.DB_PATH
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    db._latest_memo.clear()
    journal._inited_for = None
    saved = {k: copy.deepcopy(config.CONFIG.get(k)) for k in ("journal", "risk", "keys")}
    config.CONFIG["risk"].update({"account_size": 10000.0, "risk_per_trade_pct": 1.0, "max_position_pct": 10.0})
    config.CONFIG["journal"]["review_after_days"] = 30
    config.CONFIG["keys"]["anthropic"] = ""
    monkeypatch.setattr(config, "save_user_config",
                        lambda p: (_ for _ in ()).throw(AssertionError("no config writes in tests")))
    from stockfinder import server
    old_demo = server.DEMO_MODE
    server.DEMO_MODE = False
    for k in [k for k in cache._mem if "journal:bear" in k]:
        cache._mem.pop(k, None)
    yield
    server.DEMO_MODE = old_demo
    for k, v in saved.items():
        config.CONFIG[k] = v
    for k in [k for k in cache._mem if "journal:bear" in k]:
        cache._mem.pop(k, None)
    db.DB_PATH = old_path
    db._latest_memo.clear()
    journal._inited_for = None


class Quotes:
    def __init__(self, **prices):
        self.prices = {"SPY": 500.0, **prices}

    def __call__(self, t):
        p = self.prices.get(t.upper())
        return {"ticker": t.upper(), "price": p, "day_change_pct": 1.0} if p is not None else None


def _later(monkeypatch, days):
    base = journal._now()
    monkeypatch.setattr(journal, "_now", lambda: base + timedelta(days=days))


def _plan(**kw):
    base = {"ticker": "ACME", "account": "real", "action": "buy", "entry": 100, "target": 120, "stop": 90,
            "size_usd": 1000, "confidence": 4, "emotion": "calm", "horizon_days": 20,
            "thesis": "Margins expanding and guidance is conservative.", "invalidation": "Gross margin falls two quarters",
            "checklist": ALL}
    base.update(kw)
    return base


# ------------------------------------------------------------------ maths ---
def test_reward_risk_math():
    assert journal.reward_risk(100, 120, 90) == 2.0
    assert journal.reward_risk(100, 105, 90) == 0.5
    assert journal.reward_risk(100, 80, 110) == 2.0          # short-style plan
    assert journal.reward_risk(100, 120, 110) is None        # stop on the wrong side
    assert journal.reward_risk(100, None, 90) is None and journal.reward_risk(None, 120, 90) is None


def test_risk_check_against_rules():
    r = journal.risk_check(100, 90, 1000)                    # lose $100 of $10k = 1%
    assert r["risk_usd"] == 100 and r["risk_pct"] == 1.0 and r["within"] is True
    r = journal.risk_check(100, 80, 1000)                    # $200 = 2% > 1% rule
    assert r["within"] is False and "over your 1% rule" in r["note"]
    r = journal.risk_check(100, 99, 2000)                    # tiny risk but 20% position > 10% cap
    assert r["within"] is False and "cap" in r["note"]
    config.CONFIG["risk"]["account_size"] = 0
    assert journal.risk_check(100, 90, 1000)["within"] is None


def test_checklist_scoring():
    items = journal.checklist_def()
    assert len(items) == 9 and all(i["id"] and i["label"] for i in items)
    assert journal.checklist_score({}) == {"checked": 0, "total": 9, "pct": 0}
    s = journal.checklist_score({"why_moving": True, "has_exit": True, "bogus": True, "read_bear": False})
    assert s["checked"] == 2
    assert journal.checklist_score(ALL)["pct"] == 100
    assert "1% risk rule" in next(i["label"] for i in items if i["id"] == "size_ok")


def test_process_grade_and_quadrants():
    good = journal.process_grade(_plan())
    assert good["score"] == 100 and good["good"]
    bad = journal.process_grade(_plan(checklist={}, emotion="fomo", thesis="moon", invalidation="", stop=None, size_usd=5000))
    assert bad["score"] < journal.GOOD_PROCESS_MIN and not bad["good"]
    assert "fomo entry" in bad["notes"] and "no invalidation written" in bad["notes"]
    assert journal.quadrant(True, True) == "deserved_success"
    assert journal.quadrant(True, False) == "bad_break"
    assert journal.quadrant(False, True) == "dumb_luck"
    assert journal.quadrant(False, False) == "poetic_justice"
    assert journal.quadrant(None, True) is None


def test_hit_first_from_daily_closes():
    closes = [("2026-01-01", 100), ("2026-01-02", 95), ("2026-01-03", 89), ("2026-01-04", 125)]
    assert journal.hit_first(closes, 100, 120, 90) == "stop"
    assert journal.hit_first(closes[:2], 100, 120, 90) == "neither"
    assert journal.hit_first([("2026-01-02", 121), ("2026-01-03", 80)], 100, 120, 90) == "target"
    assert journal.hit_first([], 100, 120, 90) is None
    assert journal.hit_first(closes, 100, None, 90) is None


# ------------------------------------------------------------------- CRUD ---
def test_crud_and_validation(monkeypatch):
    q = Quotes(ACME=100.0)
    e = journal.create_entry(_plan(entry=None), q)
    assert e["id"] and e["status"] == "open" and e["entry"] == 100.0       # prefilled from the quote
    assert e["signal_snapshot"]["spy"] == 500.0 and e["signal_snapshot"]["in_scan"] is False
    assert e["reward_risk"] == 2.0 and e["checklist_score"]["checked"] == 9
    # review date = min(horizon, review_after_days)
    assert (journal._parse(e["review_at"]) - journal._parse(e["created_at"])).days == 20
    u = journal.update_entry(e["id"], {"thesis": "Changed my mind on the why, still bullish.", "confidence": 2})
    assert u["confidence"] == 2 and u["thesis"].startswith("Changed")
    for bad in ({"ticker": ""}, {"ticker": "A B"}, {"account": "margin"}, {"action": "short"},
                {"emotion": "euphoric"}, {"confidence": 7}, {"entry": -5}, {"horizon_days": 1.5}):
        with pytest.raises(journal.JournalError):
            journal.create_entry(_plan(**bad), q)
    assert [x["id"] for x in journal.list_entries(ticker="acme")] == [e["id"]]
    assert journal.list_entries(account="paper") == []
    journal.delete_entry(e["id"])
    with pytest.raises(journal.JournalError):
        journal.get_entry(e["id"])


def test_legacy_paper_entries_load_as_archived():
    """v3.0 removed paper trading: old rows filed under 'paper' must still load,
    read back as 'archived', stay out of 'real', and never be rewritten."""
    q = Quotes(ACME=100.0)
    real = journal.create_entry(_plan(), q)
    old = journal.create_entry(_plan(), q)
    with db.get_conn() as conn:                     # what an old version left behind
        conn.execute("UPDATE journal SET account='paper' WHERE id=?", (old["id"],))
    e = journal.get_entry(old["id"])
    assert e["account"] == "archived"
    assert [x["id"] for x in journal.list_entries(account="archived")] == [old["id"]]
    assert [x["id"] for x in journal.list_entries(account="paper")] == [old["id"]]
    assert [x["id"] for x in journal.list_entries(account="real")] == [real["id"]]
    assert {x["account"] for x in journal.list_entries()} == {"real", "archived"}
    with db.get_conn() as conn:                     # the stored value is untouched
        assert conn.execute("SELECT account FROM journal WHERE id=?", (old["id"],)).fetchone()[0] == "paper"
    # editing an archived entry keeps it archived; new entries can't pick "paper" back up as paper
    u = journal.update_entry(old["id"], {"lesson": "Practice run.", "account": "archived"})
    assert u["account"] == "archived"
    n = journal.create_entry(_plan(account="paper"), q)
    assert n["account"] == "archived"
    assert "paper" not in journal.ACCOUNTS
    journal.close_entry(old["id"], 110.0, q)
    st = journal.stats()
    assert "paper" not in st.get("by_account", {})


def test_snapshot_uses_latest_scan_row():
    db.save_scan("full", {}, [{"ticker": "ACME", "score": 71, "rating": "Buy", "price": 99, "quality_score": 64,
                               "components": {"mention_volume": 0.4}, "mentions": 12}])
    e = journal.create_entry(_plan(), Quotes(ACME=100.0))
    s = e["signal_snapshot"]
    assert s["in_scan"] and s["score"] == 71 and s["rating"] == "Buy" and s["quality_score"] == 64
    assert s["components"] == {"mention_volume": 0.4} and s["price"] == 100.0


# ---------------------------------------------------------------- grading ---
def test_close_and_review_grades_vs_spy(monkeypatch):
    q = Quotes(ACME=100.0)
    e = journal.create_entry(_plan(), q)
    _later(monkeypatch, 10)
    q.prices.update(ACME=118.0, SPY=510.0)
    c = journal.close_entry(e["id"], None, q)                # default: current price
    assert c["status"] == "closed" and c["exit_price"] == 118.0 and c["due"]
    q.prices.update(SPY=600.0)                               # later SPY moves must not matter
    closes = lambda tk, since: [((since + timedelta(days=i)).date().isoformat(), p)
                                for i, p in enumerate([100, 104, 112, 118])]
    r = journal.review_entry(e["id"], q, closes, lesson="Plan worked.")
    o = r["outcome"]
    assert r["status"] == "reviewed" and r["lesson"] == "Plan worked."
    assert o["return_pct"] == 18.0 and o["spy_return_pct"] == 2.0 and o["vs_spy_pct"] == 16.0
    assert o["decision_vs_spy_pct"] == 16.0 and o["outcome_good"] is True
    assert o["hit_first"] == "neither" and o["plan_followed"] is True
    assert o["quadrant"] == "deserved_success" and o["end_kind"] == "exit"


def test_review_open_entry_marks_to_market_and_pass_is_signed(monkeypatch):
    q = Quotes(ACME=100.0, BETA=50.0)
    buy = journal.create_entry(_plan(emotion="fomo", checklist={}, thesis="hype", invalidation=""), q)
    pss = journal.create_entry(_plan(ticker="BETA", action="pass", entry=50, target=None, stop=None, size_usd=None), q)
    _later(monkeypatch, 30)
    q.prices.update(ACME=80.0, BETA=45.0, SPY=520.0)       # ACME −20%, BETA −10%, SPY +4%
    b = journal.review_entry(buy["id"], q, lambda *a: [("2099-01-01", 80.0)])
    assert b["outcome"]["end_kind"] == "mark" and b["outcome"]["decision_vs_spy_pct"] == -24.0
    assert b["outcome"]["quadrant"] == "poetic_justice"
    assert b["outcome"]["plan_followed"] is False             # holding well past the stop
    p = journal.review_entry(pss["id"], q, None)
    assert p["outcome"]["direction"] == -1 and p["outcome"]["decision_vs_spy_pct"] == 14.0
    assert p["outcome"]["quadrant"] == "deserved_success"
    # explicit plan_followed overrides the heuristic
    b2 = journal.review_entry(buy["id"], q, None, plan_followed=True)
    assert b2["outcome"]["plan_followed"] is True


def test_stats_by_emotion_confidence_checklist(monkeypatch):
    q = Quotes(A=100.0, B=100.0, C=100.0, D=100.0)
    ids = {
        "A": journal.create_entry(_plan(ticker="A", emotion="fomo", confidence=5, checklist={}), q)["id"],
        "B": journal.create_entry(_plan(ticker="B", emotion="fomo", confidence=5, checklist={}), q)["id"],
        "C": journal.create_entry(_plan(ticker="C", emotion="calm", confidence=2), q)["id"],
        "D": journal.create_entry(_plan(ticker="D", emotion="calm", confidence=1), q)["id"],
    }
    _later(monkeypatch, 31)
    q.prices.update(A=94.0, B=96.0, C=110.0, D=104.0, SPY=500.0)   # SPY flat
    assert len(journal.due_entries()) == 4
    for i in ids.values():
        journal.review_entry(i, q, None)
    st = journal.stats()
    assert st["count"] == 4 and st["graded"] == 4 and st["due"] == 0
    assert st["hit_rate"] == 50 and st["avg_vs_spy"] == 1.0
    assert st["by_emotion"]["fomo"] == {"n": 2, "avg_vs_spy": -5.0, "avg_return": -5.0, "hit_rate": 0}
    assert st["by_emotion"]["calm"]["avg_vs_spy"] == 7.0
    assert st["by_confidence"]["5"]["n"] == 2 and st["by_confidence"]["1"]["avg_vs_spy"] == 4.0
    assert st["by_checklist"]["low"]["avg_vs_spy"] == -5.0 and st["by_checklist"]["high"]["avg_vs_spy"] == 7.0
    texts = " | ".join(i["text"] for i in st["insights"])
    assert "Your FOMO trades: n=2, -5.0% vs SPY" in texts
    assert "isn't predicting results" in texts                    # high confidence did worse
    assert st["quadrants"]["poetic_justice"]["n"] == 2 and st["quadrants"]["deserved_success"]["n"] == 2


def test_empty_stats_are_sane():
    st = journal.stats()
    assert st["count"] == 0 and st["hit_rate"] is None and st["avg_vs_spy"] is None
    assert st["insights"] == [] and all(v["n"] == 0 for v in st["quadrants"].values())


# ---------------------------------------------------------------- bear case ---
def test_bear_case_without_key():
    r = journal.bear_case("NVDA", Quotes(NVDA=100.0))
    assert r["ok"] is False and "Anthropic API key" in r["error"]


def test_bear_case_demo_template():
    from stockfinder import server
    server.DEMO_MODE = True
    db.save_scan("full", {}, [{"ticker": "GME", "score": 76, "rating": "Strong Buy", "is_degen": True, "risk_tier": "HIGH",
                               "mentions": 40, "short_pct_float": 24.0, "social_sentiment": 0.4,
                               "components": {"mention_volume": 0.9, "mention_velocity": 0.9, "social_sentiment": 0.8,
                                              "price_momentum": 0.3, "smart_money": 0.4}}])
    q = lambda t: {"price": 23.6, "day_change_pct": 11.0, "chg_1mo": 30.0, "year_high": 40.0}
    r = journal.bear_case("GME", q)
    assert r["ok"] and r["source"] == "demo"
    md = r["markdown"]
    assert md.startswith("_Demo — template, not AI._")
    for sec in ("Strongest bear arguments", "What the bulls are missing", "Red flags", "Answer these before buying",
                "What would make me wrong"):
        assert sec in md
    assert "11.0% today" in md and "leans on chatter" in md
    assert len(md.split()) < 260
    assert journal.bear_case("GME", q) is r or journal.bear_case("GME", q)["markdown"] == md   # cached


def test_bear_case_mocked_anthropic(monkeypatch):
    import requests
    config.CONFIG["keys"]["anthropic"] = "sk-test"
    config.CONFIG["keys"]["anthropic_model"] = ""
    calls = []

    class R:
        status_code = 200
        text = ""

        def json(self):
            return {"content": [{"type": "text", "text": "**Strongest bear arguments**\n- Too hyped."}]}

    def fake_post(url, **kw):
        calls.append((url, kw))
        return R()
    monkeypatch.setattr(requests, "post", fake_post)
    db.save_scan("full", {}, [{"ticker": "ACME", "score": 66, "rating": "Buy", "quality_score": 31}])
    fund_calls = []
    r = journal.bear_case("ACME", Quotes(ACME=10.0), lambda: fund_calls.append(1) or {"pe": 80})
    assert r["ok"] and r["source"] == "ai" and "Too hyped" in r["markdown"] and r["model"] == "claude-haiku-5-5"
    url, kw = calls[0]
    assert url.endswith("/v1/messages") and kw["headers"]["x-api-key"] == "sk-test"
    prompt = kw["json"]["messages"][0]["content"]
    assert "AGAINST" in prompt and "ACME" in prompt and "quality_score" in prompt and '"pe": 80' in prompt
    journal.bear_case("ACME", Quotes(ACME=10.0), lambda: fund_calls.append(1) or {})
    assert len(calls) == 1 and len(fund_calls) == 1          # cached: no second API call or fetch


def test_bear_case_api_error_is_not_cached(monkeypatch):
    import requests
    config.CONFIG["keys"]["anthropic"] = "sk-test"

    class Bad:
        status_code = 529
        text = "overloaded"
    monkeypatch.setattr(requests, "post", lambda *a, **k: Bad())
    r = journal.bear_case("ACME", Quotes(ACME=10.0))
    assert r["ok"] is False and "529" in r["error"]
    assert not any("journal:bear" in k for k in cache._mem)


# ---------------------------------------------------- demo seed & leak guard ---
def test_demo_seed_and_leak_guard():
    from stockfinder import server
    from stockfinder.engine import quotes
    from stockfinder.seed.sample_data import SAMPLE_QUOTES
    server.DEMO_MODE = True
    qf = quotes.demo_wrap(lambda t: {"ticker": t, **SAMPLE_QUOTES[t]} if t in SAMPLE_QUOTES else None)
    assert journal.seed_demo_if_empty(qf) is True
    assert journal.seed_demo_if_empty(qf) is False             # only once
    st = journal.stats()
    assert st["count"] == 10 and st["graded"] >= 6 and st["demo"]
    assert all(st["quadrants"][k]["n"] >= 1 for k in st["quadrants"])
    assert st["by_emotion"]["fomo"]["avg_vs_spy"] < 0 < st["by_emotion"]["calm"]["avg_vs_spy"]
    assert len(journal.due_entries()) >= 1
    mine = journal.create_entry(_plan(), qf)                    # made in demo → flagged demo too
    assert mine["demo"] is True
    server.DEMO_MODE = False                                    # back online: everything demo is wiped
    assert journal.list_entries() == [] and journal.stats()["count"] == 0
    assert journal.seed_demo_if_empty(qf) is False              # never seeds when live


# ------------------------------------------------------------------- tick ---
def test_tick_alerts_once_per_due_entry(monkeypatch):
    q = Quotes(ACME=100.0)
    e = journal.create_entry(_plan(), q)
    journal.tick()
    assert not [a for a in db.list_alerts() if a["kind"] == "journal_review"]
    _later(monkeypatch, 25)
    journal.tick()
    al = [a for a in db.list_alerts() if a["kind"] == "journal_review"]
    assert len(al) == 1 and "Time to review your ACME trade plan from" in al[0]["message"]
    with db.get_conn() as conn:
        conn.execute("UPDATE alerts_log SET acknowledged=1")
    journal.tick()                                              # kv dedupe: not again
    assert not [a for a in db.list_alerts() if a["kind"] == "journal_review"]
    assert e["id"] in db.kv_get(journal.ALERTED_KEY)
    from stockfinder import server
    server.DEMO_MODE = True
    monkeypatch.setattr(journal, "due_entries", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    journal.tick()                                              # demo: skipped; never raises
    server.DEMO_MODE = False
    journal.tick()


# ----------------------------------------------------------------- routes ---
def test_routes_roundtrip(monkeypatch):
    from fastapi.testclient import TestClient
    from stockfinder import server
    from stockfinder.engine import quotes
    q = Quotes(ACME=100.0)
    monkeypatch.setattr(quotes, "quote_fn_for_app", lambda: q)
    from stockfinder.engine import journal as _j
    monkeypatch.setattr(_j, "closes_fn_for_app", lambda: (lambda t, since: []))   # stay offline
    c = TestClient(server.app)
    ck = c.get("/api/journal/checklist?ticker=ACME").json()
    assert len(ck["items"]) == 9 and ck["context"]["price"] == 100.0 and ck["context"]["risk"]["account_size"] == 10000.0
    bad = c.post("/api/journal/entries", json={"ticker": "", "action": "buy"})
    assert bad.status_code == 400 and "ticker" in bad.json()["error"]
    e = c.post("/api/journal/entries", json=_plan()).json()["entry"]
    assert e["reward_risk"] == 2.0
    assert c.patch(f"/api/journal/entries/{e['id']}", json={"confidence": 3}).json()["entry"]["confidence"] == 3
    assert c.post(f"/api/journal/entries/{e['id']}", json={"emotion": "bored"}).json()["entry"]["emotion"] == "bored"
    lst = c.get("/api/journal/entries?status=open&ticker=ACME&account=real").json()
    assert [x["id"] for x in lst["entries"]] == [e["id"]] and lst["due"] == []
    q.prices.update(ACME=110.0, SPY=505.0)
    cl = c.post(f"/api/journal/entries/{e['id']}/close", json={}).json()["entry"]
    assert cl["exit_price"] == 110.0 and cl["status"] == "closed"
    rv = c.post(f"/api/journal/entries/{e['id']}/review", json={"lesson": "ok", "plan_followed": True}).json()
    assert rv["grades"]["return_pct"] == 10.0 and rv["grades"]["vs_spy_pct"] == 9.0 and rv["entry"]["status"] == "reviewed"
    st = c.get("/api/journal/stats").json()
    assert st["count"] == 1 and st["graded"] == 1 and st["hit_rate"] == 100
    b = c.post("/api/journal/bear/ACME").json()
    assert b["ok"] is False and "key" in b["error"]
    assert c.delete(f"/api/journal/entries/{e['id']}").json()["ok"] is True
    assert c.delete(f"/api/journal/entries/{e['id']}").status_code == 404
    assert c.get(f"/api/journal/entries/{e['id']}").status_code == 404
