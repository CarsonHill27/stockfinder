"""Risk management: sizing math & caps & warnings, ATR, exposure weights and
breaches, pre-trade verdicts, settings validation, alerts and routes.

Temp SQLite per test, fake quotes, no network; config.yaml is never written.
"""
import copy
import os
import sys
import tempfile
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stockfinder import config, db  # noqa: E402
from stockfinder.engine import risk  # noqa: E402

PRICES = {"NVDA": 100.0, "AAPL": 200.0, "KO": 50.0, "VTI": 250.0, "GME": 20.0, "XYZ": 10.0}


def qf(t):
    p = PRICES.get(t.upper())
    return {"ticker": t.upper(), "price": p, "day_change_pct": 0.0} if p else None


ROWS = {
    "NVDA": {"ticker": "NVDA", "sector": "Technology", "rating": "Buy", "is_degen": False, "beta": 1.8},
    "AAPL": {"ticker": "AAPL", "sector": "Technology", "rating": "Watch", "is_degen": False, "beta": 1.2},
    "KO": {"ticker": "KO", "sector": "Consumer Defensive", "rating": "Neutral", "beta": 0.5},
    "GME": {"ticker": "GME", "sector": "Consumer Cyclical", "rating": "Buy", "is_degen": True,
            "risk_tier": "EXTREME", "quality_score": 18, "rating_capped": True,
            "earnings_date": int(time.time()) + 3 * 86400},
}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    old_path = db.DB_PATH
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    db._latest_memo.clear()
    saved = copy.deepcopy(config.CONFIG["risk"])
    config.CONFIG["risk"].clear()
    config.CONFIG["risk"].update(config.DEFAULTS["risk"])

    def no_write(patch):
        raise AssertionError("save_user_config is stubbed in tests")
    monkeypatch.setattr(config, "save_user_config", no_write)
    monkeypatch.setattr(risk, "_demo", lambda: False)
    monkeypatch.setattr(risk, "_rows_by_ticker", lambda: dict(ROWS))
    monkeypatch.setattr(risk, "_default_quote_fn", lambda source: qf)
    # never touch the network: no Yahoo bars, no Yahoo sector lookups
    monkeypatch.setattr(risk, "_fetch_bars", lambda tk, rng="6mo": [])
    from stockfinder.sources import yahoo_plus
    monkeypatch.setattr(yahoo_plus, "fundamentals", lambda tk: {})
    risk._bars_cache.clear()
    yield
    config.CONFIG["risk"].clear()
    config.CONFIG["risk"].update(saved)
    db.DB_PATH = old_path
    db._latest_memo.clear()


# ------------------------------------------------------------------ sizing ---
def test_size_basic_one_percent_rule():
    r = risk.size(20000, 50, 46, 1.0, 100)
    assert r["risk_budget"] == 200
    assert r["shares"] == 50 and r["dollars"] == 2500
    assert r["dollars_at_risk"] == 200 and r["risk_pct_actual"] == 1.0
    assert r["pct_of_account"] == 12.5
    assert [t["price"] for t in r["targets"]] == [54, 58, 62]
    assert r["targets"][1]["gain"] == 400
    assert not r["cap_binding"] and r["ok"]


def test_size_position_cap_binds_and_warns():
    r = risk.size(20000, 50, 46, 1.0, 10)
    assert r["cap_binding"] and r["shares"] == 40 and r["dollars"] == 2000
    assert r["dollars_at_risk"] == 160
    assert any("max-position" in w for w in r["warnings"])


def test_size_rounds_down_to_whole_shares():
    r = risk.size(10000, 33, 30, 1.0, 100)      # 100 / 3 = 33.33
    assert r["shares"] == 33 and r["shares_exact"] == pytest.approx(33.3333, abs=1e-3)


def test_size_stop_above_entry():
    r = risk.size(10000, 50, 55, 1.0, 10)
    assert not r["ok"] and r["shares"] == 0 and r["targets"] == []
    assert any("below entry" in w for w in r["warnings"])


def test_size_tight_and_wide_warnings():
    tight = risk.size(10000, 100, 99.5, 1.0, 100)
    assert any("tight" in w for w in tight["warnings"])
    wide = risk.size(10000, 100, 60, 1.0, 100)
    assert any("wide" in w for w in wide["warnings"])
    # ATR-aware: 3 below with ATR 5 is less than one day's range
    atr_tight = risk.size(10000, 100, 97, 1.0, 100, atr=5)
    assert any("tight" in w for w in atr_tight["warnings"])
    atr_ok = risk.size(10000, 100, 90, 1.0, 100, atr=5)
    assert not any("tight" in w or "wide" in w for w in atr_ok["warnings"])


def test_size_aggressive_risk_and_zero_shares():
    r = risk.size(10000, 100, 90, 5.0, 100)
    assert any("aggressive" in w for w in r["warnings"])
    z = risk.size(1000, 900, 800, 1.0, 50)
    assert z["shares"] == 0 and not z["ok"]
    assert any("one whole share" in w for w in z["warnings"])


@pytest.mark.parametrize("args", [(0, 50, 45, 1, 10), (1000, 0, 45, 1, 10), (1000, 50, -1, 1, 10),
                                  (1000, 50, 45, 0, 10), (1000, 50, 45, 1, 0), (1000, 50, 45, 1, 150),
                                  ("x", 50, 45, 1, 10)])
def test_size_rejects_bad_input(args):
    with pytest.raises(risk.RiskError):
        risk.size(*args)


# --------------------------------------------------------------------- ATR ---
def test_atr_constant_range():
    bars = [{"t": str(i), "o": 100, "h": 102, "l": 98, "c": 100} for i in range(30)]
    assert risk.atr(bars) == pytest.approx(4.0)
    assert risk.atr(bars[:14]) is None


def test_atr_counts_gaps():
    bars = [{"t": "0", "o": 100, "h": 101, "l": 99, "c": 100}]
    bars += [{"t": str(i), "o": 110, "h": 111, "l": 109, "c": 110 if i % 2 else 100} for i in range(1, 20)]
    # gap days make the true range bigger than high-low (2)
    assert risk.atr(bars) > 5


def test_demo_bars_match_the_chart_and_atr_info():
    from stockfinder.engine import bars
    a = risk.daily_bars("NVDA", demo=True)
    assert len(a) >= 30 and a[-1] == bars.demo_bars("NVDA")[-1]
    assert risk.daily_bars("VTI", demo=True)[-1]["c"] == bars.demo_bars("VTI")[-1]["c"]
    from stockfinder.seed.sample_data import SAMPLE_QUOTES
    assert a[-1]["c"] == pytest.approx(SAMPLE_QUOTES["NVDA"]["price"], rel=1e-6)
    assert all(x["l"] <= min(x["o"], x["c"]) and x["h"] >= max(x["o"], x["c"]) for x in a)
    info = risk.atr_info("NVDA", demo=True)
    assert info["atr"] > 0 and info["source"] == "demo"
    assert info["suggested_stop"] == pytest.approx(info["entry"] - 2 * info["atr"], abs=0.01)
    assert 0 < info["stop_distance_pct"] < 50
    # unknown tickers still get deterministic bars in demo
    assert risk.atr_info("ZZZZ", demo=True)["atr"] > 0
    # meme vs staple: GME's ATR% should exceed KO's
    assert risk.atr_info("GME", demo=True)["atr_pct"] > risk.atr_info("KO", demo=True)["atr_pct"] * 0.9


def test_atr_info_without_history():
    info = risk.atr_info("NVDA", bars=[], demo=False)
    assert info["atr"] is None and info["suggested_stop"] is None and info["note"]


def test_beta_from_bars():
    mk = [{"t": str(i), "c": 100 * (1.01 if i % 2 else 0.995) ** i} for i in range(60)]
    m = [{"t": str(i), "c": 100.0} for i in range(60)]
    c = 100.0
    for i in range(60):
        c *= 1 + (0.01 if i % 3 == 0 else -0.004)
        m[i]["c"] = c
    s, sc = [], 50.0
    for i in range(60):
        if i:
            sc *= 1 + 2 * (m[i]["c"] / m[i - 1]["c"] - 1)
        s.append({"t": str(i), "c": sc})
    assert risk._beta_from_bars(s, m) == pytest.approx(2.0, abs=1e-6)
    assert risk._beta_from_bars(mk[:10], m) is None


# ----------------------------------------------------------------- exposure ---
def _hold():
    db.add_holding("NVDA", 30, 80)     # 3000
    db.add_holding("AAPL", 10, 150)    # 2000
    db.add_holding("KO", 20, 40)       # 1000
    db.add_holding("VTI", 16, 200)     # 4000


def test_exposure_without_account_size_uses_market_value():
    _hold()
    ex = risk.exposure("portfolio", quote_fn=qf)
    assert ex["basis"] == "portfolio_value" and ex["account"] == 10000
    assert ex["cash"] is None and ex["cash_pct"] is None
    w = {p["ticker"]: p["weight_pct"] for p in ex["positions"]}
    assert w == {"VTI": 40.0, "NVDA": 30.0, "AAPL": 20.0, "KO": 10.0}
    secs = {s["sector"]: s for s in ex["sectors"]}
    assert secs["Technology"]["weight_pct"] == 50.0 and secs["Technology"]["over_limit"]
    assert secs[risk.FUND]["exempt"] and not secs[risk.FUND]["over_limit"]
    assert ex["largest"] == {"ticker": "VTI", "weight_pct": 40.0}
    assert ex["top3_pct"] == 90.0
    kinds = sorted((b["kind"], b["key"]) for b in ex["breaches"])
    # VTI is a broad index fund, so the single-stock cap skips it; KO at exactly 10% is not a breach
    assert kinds == [("position", "AAPL"), ("position", "NVDA"),
                     ("sector", "Technology")]
    # beta: rows give NVDA/AAPL/KO, VTI unknown offline (SPY fetch mocked away)
    assert ex["beta"]["coverage_pct"] == 60.0


def test_exposure_with_account_size_and_cash_buffer():
    _hold()
    config.CONFIG["risk"].update(account_size=10500, max_position_pct=50, max_sector_pct=60)
    ex = risk.exposure("portfolio", quote_fn=qf)
    assert ex["basis"] == "setting" and ex["cash"] == 500 and ex["cash_pct"] == pytest.approx(4.76, abs=0.01)
    assert [b["kind"] for b in ex["breaches"]] == ["cash"]
    config.CONFIG["risk"]["cash_buffer_pct"] = 4
    assert risk.exposure("portfolio", quote_fn=qf)["breaches"] == []


def test_exposure_empty_and_unknown_sector():
    ex = risk.exposure("portfolio", quote_fn=qf)
    assert ex["positions"] == [] and ex["breaches"] == [] and ex["largest"] is None
    db.add_holding("XYZ", 10, 10)
    ex = risk.exposure("portfolio", quote_fn=qf)
    assert ex["positions"][0]["sector"] == risk.UNKNOWN
    assert not ex["sectors"][0]["over_limit"] and ex["notes"]


def test_legacy_paper_source_is_ignored():
    """v3.0 removed the paper account: an old caller passing source="paper"
    gets the real portfolio, never an error and never a paper table."""
    _hold()
    ex = risk.exposure("paper", quote_fn=qf)
    assert ex["source"] == "portfolio" and ex["basis"] == "portfolio_value" and ex["count"] == 4
    c = risk.check_trade("KO", 500, "paper", quote_fn=qf)
    assert c["ticker"] == "KO"
    with db.get_conn() as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert not any(n.startswith("paper_") for n in names)


# --------------------------------------------------------------- pre-trade ---
def test_check_trade_ok():
    _hold()
    config.CONFIG["risk"].update(account_size=20000, max_position_pct=50, max_sector_pct=60)
    c = risk.check_trade("KO", 1000, "portfolio", quote_fn=qf)
    assert c["verdict"] == "ok" and c["advisory"]
    assert c["position"]["before_pct"] == 5.0 and c["position"]["after_pct"] == 10.0
    assert c["cash"]["after_pct"] == 45.0
    assert c["max_buy"] == pytest.approx(min(0.5 * 20000 - 1000, 0.6 * 20000 - 1000, 10000 - 1000))


def test_check_trade_blocked_by_rules():
    _hold()
    config.CONFIG["risk"].update(account_size=20000)
    c = risk.check_trade("NVDA", 2000, "portfolio", quote_fn=qf)
    assert c["verdict"] == "blocked"
    assert any("max per position" in b for b in c["breaches"])
    assert any("max per sector" in b for b in c["breaches"])
    assert c["headline"].startswith("Breaks your own rules")
    # more than the cash on hand
    c2 = risk.check_trade("KO", 20000, "portfolio", quote_fn=qf)
    assert any("only have" in b for b in c2["breaches"])


def test_check_trade_caution_flags():
    config.CONFIG["risk"].update(account_size=100000)
    c = risk.check_trade("GME", 1000, "portfolio", quote_fn=qf)
    assert c["verdict"] == "caution"
    f = c["flags"]
    assert f["is_degen"] and f["rating_capped"] and f["quality_score"] == 18 and f["earnings_soon"]
    text = " ".join(c["cautions"])
    assert "degen" in text and "quality" in text.lower() and "earnings" in text


def test_check_trade_missing_quality_fields_and_not_in_scan():
    config.CONFIG["risk"].update(account_size=100000)
    c = risk.check_trade("NVDA", 1000, "portfolio", quote_fn=qf)
    assert c["verdict"] == "ok" and c["flags"]["quality_score"] is None
    c = risk.check_trade("XYZ", 1000, "portfolio", quote_fn=qf)
    assert c["verdict"] == "ok" and not c["flags"]["in_scan"] and c["notes"]


def test_check_trade_no_account_size_grows_base():
    _hold()   # 10k invested, no account size
    c = risk.check_trade("KO", 1000, "portfolio", quote_fn=qf)
    # (1000 + 1000) / 11000
    assert c["position"]["after_pct"] == pytest.approx(18.18, abs=0.01)
    assert c["verdict"] == "blocked"
    assert c["max_buy"] == 0.0    # KO already at 10% of holdings


def test_check_trade_validation():
    with pytest.raises(risk.RiskError):
        risk.check_trade("NVDA", 0, quote_fn=qf)
    with pytest.raises(risk.RiskError):
        risk.check_trade("bad ticker!", 100, quote_fn=qf)


def test_earnings_days_formats():
    now = time.time()
    assert risk._earnings_days(now + 2 * 86400) == pytest.approx(2, abs=0.01)
    assert risk._earnings_days((now + 2 * 86400) * 1000) == pytest.approx(2, abs=0.01)
    assert risk._earnings_days("2001-01-01") < 0
    assert risk._earnings_days("nope") is None and risk._earnings_days(None) is None


# ------------------------------------------------------------------ settings ---
def test_clean_settings():
    out = risk.clean_settings({"account_size": "25000", "risk_per_trade_pct": 0.5,
                               "max_position_pct": 12, "require_plan": "false", "junk": 1})
    assert out == {"account_size": 25000.0, "risk_per_trade_pct": 0.5, "max_position_pct": 12.0,
                   "require_plan": False}
    assert risk.clean_settings({"account_size": ""}) == {"account_size": 0.0}
    for bad in ({"risk_per_trade_pct": 0}, {"risk_per_trade_pct": 50}, {"max_position_pct": 0},
                {"max_sector_pct": 101}, {"cash_buffer_pct": -1}, {"account_size": -5},
                {"risk_per_trade_pct": "abc"}, {"require_plan": "maybe"}, {"max_position_pct": None}):
        with pytest.raises(risk.RiskError):
            risk.clean_settings(bad)


# ------------------------------------------------------------------- alerts ---
def test_check_alerts_dedupes_per_day():
    ex = {"breaches": [{"kind": "position", "key": "NVDA", "message": "NVDA is big."}]}
    assert risk.check_alerts(ex, today="2026-12-12") is True
    assert risk.check_alerts(ex, today="2026-12-12") is False
    alerts = db.list_alerts()
    assert len(alerts) == 1 and alerts[0]["kind"] == "risk_limit"
    assert risk.check_alerts({"breaches": []}, today="2026-12-12") is False


def test_tick_never_raises_and_skips_demo(monkeypatch):
    monkeypatch.setattr(risk, "_demo", lambda: True)
    risk._last_tick = 0
    risk.tick()
    assert db.list_alerts() == []
    monkeypatch.setattr(risk, "_demo", lambda: False)
    monkeypatch.setattr(risk, "exposure", lambda *a, **k: 1 / 0)
    db.add_holding("NVDA", 1, 1)
    risk._last_tick = 0
    risk.tick()   # must swallow the error


def test_tick_logs_breach(monkeypatch):
    _hold()
    monkeypatch.setattr(risk, "betas_for", lambda *a, **k: {})
    real = risk.exposure
    monkeypatch.setattr(risk, "exposure", lambda source="portfolio", **k: real(source, quote_fn=qf))
    risk._last_tick = 0
    risk.tick()
    al = [a for a in db.list_alerts() if a["kind"] == "risk_limit"]
    assert len(al) == 1 and "Technology" in al[0]["message"]


# ------------------------------------------------------------------- routes ---
@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient
    from fastapi import FastAPI
    from stockfinder import routes_risk
    from stockfinder.engine import bars
    app = FastAPI()
    app.include_router(routes_risk.router)
    monkeypatch.setattr(risk, "daily_bars", lambda tk, demo=None: bars.demo_bars(tk))
    monkeypatch.setattr(risk, "betas_for", lambda *a, **k: {})
    return TestClient(app)


def test_routes_settings(client, monkeypatch):
    saved = {}

    def fake_save(patch):
        saved.update(patch)
        config.CONFIG["risk"].update(patch["risk"])
        return config.CONFIG
    monkeypatch.setattr(config, "save_user_config", fake_save)
    r = client.get("/api/risk/settings").json()
    assert r["settings"]["risk_per_trade_pct"] == 1.0 and "ranges" in r
    r = client.post("/api/risk/settings", json={"account_size": 30000, "max_sector_pct": 40})
    assert r.status_code == 200 and r.json()["settings"]["account_size"] == 30000
    assert saved == {"risk": {"account_size": 30000.0, "max_sector_pct": 40.0}}
    r = client.post("/api/risk/settings", json={"risk_per_trade_pct": 99})
    assert r.status_code == 400 and "between" in r.json()["error"]


def test_routes_size_and_check(client):
    _hold()
    config.CONFIG["risk"]["account_size"] = 50000
    r = client.post("/api/risk/size", json={"entry": 50, "stop": 45, "account": 10000})
    d = r.json()
    assert r.status_code == 200 and d["shares"] == 20 and d["account_basis"] == "input"
    r = client.post("/api/risk/size", json={"ticker": "NVDA"}).json()
    assert r["entry"] == 100 and r["atr_info"]["atr"] > 0
    assert r["stop"] == pytest.approx(r["atr_info"]["suggested_stop"])
    assert r["account"] == 50000 and r["check"]["ticker"] == "NVDA"
    g = client.get("/api/risk/size", params={"ticker": "NVDA", "stop": 95, "check": "false"}).json()
    assert g["stop"] == 95 and "check" not in g
    assert client.post("/api/risk/size", json={"entry": "abc", "stop": 1}).status_code == 400
    assert client.post("/api/risk/size", json={"entry": 50}).status_code == 400
    c = client.post("/api/risk/check", json={"ticker": "KO", "dollars": 500}).json()
    assert c["verdict"] in ("ok", "caution", "blocked") and c["ticker"] == "KO"
    assert client.get("/api/risk/check", params={"ticker": "KO", "dollars": 500}).json()["ticker"] == "KO"
    assert client.post("/api/risk/check", json={"ticker": "KO"}).status_code == 400
    # a legacy/unknown source is accepted and ignored — the real portfolio is the only book
    assert client.post("/api/risk/check", json={"ticker": "KO", "dollars": 500, "source": "paper"}).json()["ticker"] == "KO"


def test_routes_size_falls_back_to_portfolio_value(client):
    _hold()
    d = client.post("/api/risk/size", json={"entry": 50, "stop": 45}).json()
    assert d["account"] == 10000 and d["account_basis"] == "portfolio_value" and d["account_note"]
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t2.db")
    db.init_db()
    r = client.post("/api/risk/size", json={"entry": 50, "stop": 45})
    assert r.status_code == 400 and "account size" in r.json()["error"]


def test_routes_exposure_and_atr(client):
    _hold()
    d = client.get("/api/risk/exposure?source=portfolio").json()
    assert d["count"] == 4 and d["breaches"]
    assert client.get("/api/risk/exposure?source=paper").json()["source"] == "portfolio"
    a = client.get("/api/risk/atr/KO").json()
    assert a["ticker"] == "KO" and a["atr"] > 0
    assert client.get("/api/risk/atr/b@d!").status_code == 400
