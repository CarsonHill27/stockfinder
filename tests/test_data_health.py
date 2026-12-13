"""Data health engine + routes (v2.5)."""
import copy
import os
import tempfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from stockfinder import db, server
from stockfinder.config import CONFIG, DEFAULTS
from stockfinder.engine import data_health as dh


@pytest.fixture(autouse=True)
def tmpdb(monkeypatch):
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    db._latest_memo.clear()
    monkeypatch.setattr(server, "DEMO_MODE", False)
    # pin the live config bits these tests rely on (restored by monkeypatch)
    monkeypatch.setitem(CONFIG["apify"], "token", "")
    monkeypatch.setitem(CONFIG["stocktwits"], "enabled", True)
    monkeypatch.setitem(CONFIG["news"], "scan_headlines_for_tickers", True)
    for k in ("apewisdom", "yahoo_fundamentals", "options_flow", "sec_insiders"):
        monkeypatch.setitem(CONFIG["extras"], k, True)
    monkeypatch.setitem(CONFIG, "data_health", {"quiet_after_scans": 3})
    dh.clear_cache()
    yield
    dh.clear_cache()


def _cfg(**over):
    cfg = copy.deepcopy(DEFAULTS)
    cfg["apify"]["token"] = ""
    for k, v in over.items():
        cfg[k] = v
    return cfg


def _summary(**kw):
    s = {"used_demo": False, "depth": "standard", "posts_scanned": 60, "comments_scanned": 150,
         "reddit_blocked": False, "apewisdom_tickers": 90, "stocktwits_messages": 400,
         "headlines_scanned": 200, "apify_items": {}, "fundamentals_loaded": 38,
         "options_scanned": 20, "sec_insider_trades": 6, "tickers_found": 140}
    s.update(kw)
    return s


def _scans(summaries):
    return [{"id": i + 1, "ran_at": f"2026-12-12T{10 + i:02d}:00:00+00:00", "summary": s,
             "rows": s.get("tickers_found"), "priced": s.get("tickers_found")}
            for i, s in enumerate(summaries)]


def _src(res, sid):
    return next(r for r in res["sources"] if r["id"] == sid)


# ------------------------------------------------------------------ pure ---
def test_streak_skips_none_and_stops_at_data():
    assert dh._streak([5, 0, None, 0, 0]) == 3
    assert dh._streak([0, 0, 4]) == 0
    assert dh._streak([]) == 0
    assert dh._streak([None, None]) == 0


def test_all_ok_gives_full_trust_and_apify_off_without_token():
    res = dh.evaluate(_scans([_summary() for _ in range(4)]), {}, _cfg())
    assert res["trust"]["score"] == 100 and res["trust"]["grade"] == "A"
    assert all(r["status"] == "off" for r in res["sources"] if r["kind"] == "apify")
    assert all(r["status"] == "ok" for r in res["sources"] if r["kind"] == "scan")
    keys = {k["id"]: k for k in res["keys"]}
    assert keys["apify"]["configured"] is False
    # secrets are never echoed: only booleans
    assert all(set(k) >= {"configured", "status"} and "value" not in k for k in res["keys"])


def test_empty_source_degraded_then_down_after_quiet_streak():
    cfg = _cfg()
    one = dh.evaluate(_scans([_summary()] * 3 + [_summary(stocktwits_messages=0)]), {}, cfg, quiet=3)
    st = _src(one, "stocktwits")
    assert st["status"] == "degraded" and st["consecutive_empty"] == 1 and st["fix"]
    three = dh.evaluate(_scans([_summary()] * 2 + [_summary(stocktwits_messages=0)] * 3), {}, cfg, quiet=3)
    st = _src(three, "stocktwits")
    assert st["status"] == "down" and st["consecutive_empty"] == 3
    assert three["trust"]["score"] < one["trust"]["score"] < 100


def test_quick_depth_skips_stocktwits_and_news():
    res = dh.evaluate(_scans([_summary(depth="quick", stocktwits_messages=0, headlines_scanned=0)]), {}, _cfg())
    assert _src(res, "stocktwits")["status"] == "off"
    assert _src(res, "news")["status"] == "off"
    assert res["trust"]["score"] == 100


def test_drop_and_low_coverage_are_degraded():
    res = dh.evaluate(_scans([_summary()] * 5 + [_summary(stocktwits_messages=40, fundamentals_loaded=5)]), {}, _cfg())
    assert _src(res, "stocktwits")["status"] == "degraded"
    assert _src(res, "fundamentals")["status"] == "degraded"


def test_reddit_blocked_covered_by_fallback_gets_partial_credit():
    scans = _scans([_summary(posts_scanned=0, comments_scanned=0, reddit_blocked=True)] * 2)
    res = dh.evaluate(scans, {}, _cfg())
    r = _src(res, "reddit")
    assert r["status"] == "down" and r["covered_by_fallback"] and r["credit"] == dh.FALLBACK_CREDIT
    assert "blocking" in r["reason"] and r["fix"]
    # without ApeWisdom nothing covers it → zero credit
    res2 = dh.evaluate(_scans([_summary(posts_scanned=0, comments_scanned=0, reddit_blocked=True,
                                        apewisdom_tickers=0)] * 2), {}, _cfg())
    assert _src(res2, "reddit")["credit"] == 0.0
    assert res2["trust"]["score"] < res["trust"]["score"]


def _apify_cfg():
    cfg = _cfg()
    cfg["apify"]["token"] = "secret-token"
    return cfg


def test_apify_cap_token_error_and_congress_date_filter():
    cfg = _apify_cfg()
    cfg["apify"]["jobs"]["congress_trades"]["input"] = {"Filing_Date_From": "{days_ago_30}", "Max_Results": 50}
    runs = {
        "x_cashtags": [{"ran_at": f"2026-12-12T0{i}:00:00+00:00", "ok": True, "item_count": 10} for i in range(5)],
        "tiktok_stocks": [{"ran_at": "2026-12-12T01:00:00+00:00", "ok": True, "item_count": 100,
                           "kept": 100, "ticker_hits": 5}],
        "youtube_stocks": [{"ran_at": "2026-12-12T01:00:00+00:00", "ok": False, "item_count": 0,
                            "error": "Apify 401: authentication token is not valid"}],
        "congress_trades": [{"ran_at": "2026-12-12T01:00:00+00:00", "ok": True, "item_count": 4}],
        "finviz_insider_buys": [{"ran_at": "2026-12-12T01:00:00+00:00", "ok": True, "item_count": 50}],
    }
    res = dh.evaluate(_scans([_summary()]), runs, cfg)
    x = _src(res, "apify:x_cashtags")
    assert x["status"] == "degraded" and x["capped"] == 10 and "exactly 10" in x["reason"]
    tt = _src(res, "apify:tiktok_stocks")
    assert tt["status"] == "degraded" and "generic" in tt["reason"]
    yt = _src(res, "apify:youtube_stocks")
    assert yt["status"] == "down" and "token" in yt["fix"]
    cg = _src(res, "apify:congress_trades")
    assert cg["status"] == "degraded" and '"Max_Results": 300' in cg["fix"]
    assert _src(res, "apify:finviz_insider_buys")["status"] == "ok"
    assert _src(res, "apify:reddit_fallback")["status"] == "off"      # standby: Reddit not blocked
    assert {k["id"]: k for k in res["keys"]}["apify"]["status"] == "down"
    assert "secret-token" not in repr(res)


def test_demo_history_is_deterministic_and_mixed():
    a = dh.report(*dh.demo_history(), dh.demo_config())
    b = dh.report(*dh.demo_history(), dh.demo_config())
    assert a["trust"]["score"] == b["trust"]["score"]
    st = {r["id"]: r["status"] for r in a["sources"]}
    assert st["reddit"] == "down" and _src(a, "reddit")["covered_by_fallback"]
    assert st["apify:x_cashtags"] == "degraded"
    assert st["apify:tiktok_stocks"] == "ok"
    assert st["apify:congress_trades"] == "degraded"
    assert st["apify:reddit_fallback"] == "ok"
    assert 50 < a["trust"]["score"] < 95
    assert len(a["history"]) == 12
    assert "demo" not in repr(a["keys"])


def test_used_demo_scan_scores_zero():
    res = dh.evaluate(_scans([_summary(used_demo=True)]), {}, _cfg())
    assert res["trust"]["score"] == 0


# ------------------------------------------------------------ live + alerts --
def _save(n, **kw):
    for _ in range(n):
        db.save_scan("full", _summary(**kw), [{"ticker": "AAA", "price": 10.0, "score": 50}])


def test_load_live_counts_priced_and_skips_demo_scans():
    _save(2)
    db.save_scan("full", _summary(used_demo=True), [])
    scans, runs = dh.load_live()
    assert len(scans) == 2 and scans[-1]["priced"] == 1 and scans[-1]["rows"] == 1
    assert runs == {}


def test_on_scan_alerts_once_per_source_per_day(monkeypatch):
    _save(2)
    _save(3, stocktwits_messages=0)
    dh.on_scan({"summary": {"used_demo": False}})
    alerts = [a for a in db.list_alerts() if a["kind"] == "source_quiet"]
    assert len(alerts) == 1 and alerts[0]["ticker"] == "DATA" and "StockTwits" in alerts[0]["message"]
    dh.on_scan({"summary": {"used_demo": False}})
    assert len([a for a in db.list_alerts(include_ack=True) if a["kind"] == "source_quiet"]) == 1
    # even after dismissing, the same source isn't re-alerted the same day
    db.ack_alert(alerts[0]["id"])
    dh.on_scan({"summary": {"used_demo": False}})
    assert len([a for a in db.list_alerts(include_ack=True) if a["kind"] == "source_quiet"]) == 1
    # next day it may fire again
    db.kv_set("health:quiet:stocktwits", "2000-01-01")
    dh.on_scan({"summary": {"used_demo": False}})
    assert len([a for a in db.list_alerts(include_ack=True) if a["kind"] == "source_quiet"]) == 2


def test_on_scan_skips_demo_and_never_raises(monkeypatch):
    _save(4, stocktwits_messages=0)
    monkeypatch.setattr(server, "DEMO_MODE", True)
    dh.on_scan({"summary": {}})
    monkeypatch.setattr(server, "DEMO_MODE", False)
    dh.on_scan({"summary": {"used_demo": True}})
    assert not [a for a in db.list_alerts() if a["kind"] == "source_quiet"]
    monkeypatch.setattr(dh, "load_live", lambda *a, **k: 1 / 0)
    dh.on_scan({"summary": {}})          # swallowed


# ------------------------------------------------------------------ routes --
def _client():
    from stockfinder.routes_health import router
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_routes_live_empty_and_404():
    c = _client()
    d = c.get("/api/health/sources").json()
    assert d["ready"] is False and d["note"] and d["demo"] is False and "keys" in d
    r = c.get("/api/health/scan/999")
    assert r.status_code == 404 and "error" in r.json()


def test_routes_live_with_scans():
    _save(3)
    c = _client()
    d = c.get("/api/health/sources").json()
    assert d["ready"] and d["trust"]["score"] == 100 and len(d["history"]) == 3
    sid = d["trust"]["scan_id"]
    b = c.get(f"/api/health/scan/{sid}").json()
    assert b["trust"]["scan_id"] == sid and b["summary"]["priced"] == 1


def test_routes_demo(monkeypatch):
    monkeypatch.setattr(server, "DEMO_MODE", True)
    c = _client()
    d = c.get("/api/health/sources").json()
    assert d["demo"] and d["ready"] and d["counts"]["down"] >= 1 and d["attention"]
    b = c.get("/api/health/scan/5").json()
    assert b["trust"]["scan_id"] == 5
