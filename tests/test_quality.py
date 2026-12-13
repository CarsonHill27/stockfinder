"""Quality layer: parser, Investor score, buzz gate, enrich_rows, routes."""
import copy
import os
import tempfile

import pytest

from stockfinder.config import CONFIG
from stockfinder.engine import quality as Q
from stockfinder.seed import demo_quality
from stockfinder.sources import quality_data

FIXTURE = {"quoteSummary": {"result": [{
    "financialData": {
        "currentPrice": {"raw": 100.0, "fmt": "100.00"},
        "profitMargins": {"raw": 0.22, "fmt": "22%"},
        "operatingMargins": {"raw": 0.30},
        "returnOnEquity": {"raw": 0.35},
        "revenueGrowth": {"raw": 0.12},
        "earningsGrowth": {"raw": 0.18},
        "debtToEquity": {"raw": 45.0},          # Yahoo reports percent
        "currentRatio": {"raw": 1.6},
        "freeCashflow": {"raw": 2.0e10},
        "totalRevenue": {"raw": 1.0e11},
        "totalCash": {"raw": 3.0e10},
        "totalDebt": {"raw": 2.0e10},
        "operatingCashflow": {},                # empty = n/a
    },
    "defaultKeyStatistics": {"pegRatio": {"raw": 1.8}, "trailingEps": {"raw": 4.0}},
    "summaryDetail": {"trailingPE": {"raw": 25.0}, "forwardPE": {"raw": 21.0},
                      "priceToSalesTrailing12Months": {"raw": 5.0},
                      "averageVolume": {"raw": 2.0e7}, "beta": {"raw": 1.1}},
    "price": {"marketCap": {"raw": 5.0e11}, "shortName": "Fixture Corp", "quoteType": "EQUITY"},
    "assetProfile": {"sector": "Technology", "industry": "Software"},
}]}}


@pytest.fixture
def qcfg():
    before = copy.deepcopy(CONFIG["quality"])
    yield CONFIG["quality"]
    CONFIG["quality"].clear()
    CONFIG["quality"].update(before)


# ------------------------------------------------------------------ parser ---
def test_parser_extracts_and_normalises():
    f = quality_data.parse_quality(FIXTURE)
    assert f["name"] == "Fixture Corp" and f["sector"] == "Technology"
    assert f["profit_margin"] == 0.22 and f["operating_margin"] == 0.30 and f["roe"] == 0.35
    assert f["debt_to_equity"] == 0.45                      # percent → ratio
    assert f["pe"] == 25.0 and f["forward_pe"] == 21.0 and f["price_to_sales"] == 5.0 and f["peg"] == 1.8
    assert f["fcf_margin"] == 0.2 and f["fcf_yield"] == 0.04
    assert f["avg_dollar_volume"] == 2.0e9 and f["market_cap"] == 5.0e11
    assert "operating_cash_flow" not in f                   # empty dict → absent, not None


@pytest.mark.parametrize("junk", [None, {}, [], "x", {"quoteSummary": None},
                                  {"quoteSummary": {"result": []}}, {"quoteSummary": {"result": [None]}}])
def test_parser_never_raises(junk):
    assert quality_data.parse_quality(junk) == {}


def test_fetch_uses_getter_and_caches_only_success():
    quality_data.clear_cache()
    calls = []

    def getter(url, params=None):
        calls.append(url)
        return FIXTURE if "GOOD" in url else None
    assert quality_data.fetch("good", getter=getter)["roe"] == 0.35
    assert quality_data.fetch("GOOD", getter=getter)["roe"] == 0.35
    assert len(calls) == 1                                   # cached
    assert quality_data.fetch("BAD", getter=getter) == {}
    assert quality_data.fetch("BAD", getter=getter) == {}
    assert len(calls) == 3                                   # failures not cached
    assert quality_data.cached("GOOD") and quality_data.cached("BAD") is None
    quality_data.clear_cache()


def test_fetch_bulk_parallel_with_budget():
    import time

    def slow(t):
        if t == "SLOW":
            time.sleep(2)
        if t == "BOOM":
            raise RuntimeError("x")
        return {"market_cap": 1e9}
    t0 = time.time()
    out = quality_data.fetch_bulk(["a", "b", "SLOW", "BOOM", "a"], budget_s=0.5, fetch_fn=slow)
    assert time.time() - t0 < 1.5
    assert set(out) == {"A", "B"}


# ------------------------------------------------------------------- score ---
def test_strong_company_scores_high_with_full_coverage():
    q = Q.score(quality_data.parse_quality(FIXTURE))
    assert q["coverage"] == 1.0 and q["flags"] == []
    assert q["score"] >= 75 and q["grade"] in ("A", "B")
    assert set(q["pillars"]) == set(Q.PILLARS) and all(v is not None for v in q["pillars"].values())
    assert any("profitable" in r.lower() for r in q["reasons"])


def test_weak_company_flags_and_reasons():
    f = {"profit_margin": -0.4, "operating_margin": -0.3, "roe": -0.5, "revenue_growth": -0.3,
         "debt_to_equity": 3.2, "current_ratio": 0.5, "free_cash_flow": -5e7, "revenue": 1e8,
         "price_to_sales": 45, "market_cap": 4e7, "avg_dollar_volume": 1e6}
    q = Q.score(f, {"min_market_cap": 300e6, "min_dollar_volume": 5e6})
    for fl in ("nano_cap", "micro_cap", "illiquid", "unprofitable", "cash_burn", "high_debt",
               "extreme_valuation", "shrinking"):
        assert fl in q["flags"], fl
    assert q["flags"][0] == "nano_cap"                       # severity order
    assert q["score"] is not None and q["score"] < 20 and q["grade"] == "F"
    assert q["reasons"][0].startswith("Tiny company")


def test_negative_equity_is_high_debt():
    q = Q.score({"debt_to_equity": -3.0, "profit_margin": 0.05, "free_cash_flow": 1e8, "revenue": 1e9})
    assert "high_debt" in q["flags"] and q["pillars"]["balance_sheet"] == 0


def test_missing_data_lowers_coverage_not_score():
    full = quality_data.parse_quality(FIXTURE)
    part = {k: full[k] for k in ("profit_margin", "operating_margin", "roe", "free_cash_flow",
                                 "fcf_margin", "market_cap")}
    qf, qp = Q.score(full), Q.score(part)
    assert qp["coverage"] < qf["coverage"]
    assert qp["pillars"]["growth"] is None and qp["pillars"]["valuation"] is None
    assert qp["score"] >= qf["score"] - 5                    # unknown ≠ bad
    assert "low_coverage" in qp["flags"]
    assert any("treat the grade as rough" in r for r in qp["reasons"])


def test_too_little_data_gives_none():
    q = Q.score({"market_cap": 2e9})
    assert q["score"] is None and q["grade"] is None and q["summary"] == "Not enough data"
    q0 = Q.score({})
    assert q0["coverage"] == 0 and "no_data" in q0["flags"] and q0["score"] is None
    assert Q.score(None)["score"] is None
    assert Q.score({"profit_margin": "abc", "pe": float("nan")})["score"] is None


def test_ceilings_for_unprofitable_and_extreme_valuation():
    base = quality_data.parse_quality(FIXTURE)
    assert Q.score({**base, "profit_margin": -0.01})["score"] <= 49
    assert Q.score({**base, "pe": 250})["score"] <= 70


def test_grades():
    assert [Q.grade(x) for x in (95, 80, 70, 55, 40, 10, None)] == ["A", "A", "B", "C", "D", "F", None]


def test_demo_data_covers_sample_quotes_with_a_spread():
    from stockfinder.seed.sample_data import SAMPLE_QUOTES
    for t in SAMPLE_QUOTES:
        assert demo_quality.get(t), t
    assert demo_quality.get("NVDA") == demo_quality.get("NVDA")
    s = {t: Q.score(demo_quality.get(t))["score"] for t in SAMPLE_QUOTES}
    assert s["MSFT"] >= 65 and s["GOOGL"] >= 80
    assert s["MULN"] < 20 and s["BBIG"] < 20 and s["AMC"] < 40
    assert demo_quality.get("ZZZZ") == {}


# -------------------------------------------------------------------- gate ---
def _row(tk, rating="Buy", degen=False, **kw):
    return {"ticker": tk, "rating": rating, "score": 65.0, "is_degen": degen, **kw}


def test_gate_caps_weak_buy(qcfg):
    qcfg.update(enabled=True, gate_buzz=True, min_quality_for_buy=40)
    rows = [_row("AMC"), _row("MSFT", "Strong Buy"), _row("INTC", "Watch")]
    Q.enrich_rows(rows, demo=True)
    amc, msft, intc = rows
    assert amc["rating"] == "Watch" and amc["rating_capped"]["from"] == "Buy"
    assert "below the 40" in amc["rating_capped"]["reason"]
    assert amc["score"] == 65.0                               # signal score untouched
    assert msft["rating"] == "Strong Buy" and "rating_capped" not in msft
    assert intc["rating"] == "Watch" and "rating_capped" not in intc   # only Buys are gated
    for r in rows:
        assert r["quality"]["grade"] and r["quality_score"] == r["quality"]["score"]


def test_gate_micro_and_illiquid_caps_even_with_ok_score(qcfg):
    qcfg.update(enabled=True, gate_buzz=True, min_quality_for_buy=0)
    q = {"score": 90, "flags": ["micro_cap", "illiquid"]}
    assert "pump" in Q.gate_reason(_row("X"), q, qcfg)
    assert Q.gate_reason(_row("X"), {"score": 90, "flags": ["micro_cap"]}, qcfg) is None
    assert Q.gate_reason(_row("X"), {"score": None, "flags": ["no_data"]}, qcfg) is None


def test_gate_never_reclassifies_degen(qcfg):
    qcfg.update(enabled=True, gate_buzz=True, min_quality_for_buy=40)
    rows = [_row("BBIG", "Strong Buy", degen=True)]
    Q.enrich_rows(rows, demo=True)
    assert rows[0]["rating"] == "Strong Buy" and "rating_capped" not in rows[0]
    assert rows[0]["quality"]["grade"] == "F"                 # still annotated


def test_gate_off_and_disabled(qcfg):
    qcfg.update(enabled=True, gate_buzz=False)
    rows = [_row("AMC")]
    Q.enrich_rows(rows, demo=True)
    assert rows[0]["rating"] == "Buy" and rows[0]["quality"]["grade"] == "F"
    qcfg.update(enabled=False, gate_buzz=True)
    rows = [_row("AMC")]
    Q.enrich_rows(rows, demo=True)
    assert rows[0]["rating"] == "Buy" and "quality" not in rows[0]


def test_enrich_rows_never_raises_on_junk(qcfg):
    junk = [None, 5, "x", {}, {"ticker": None}, {"ticker": "AMC", "rating": None, "score": "bad"},
            {"ticker": "ZZZZ", "rating": "Buy", "market_cap": "nope"}]
    assert Q.enrich_rows(junk, demo=True) is junk
    assert Q.enrich_rows([], demo=True) == []
    assert Q.enrich_rows(None, demo=True) is None
    assert junk[-1]["quality"]["score"] is None and junk[-1]["rating"] == "Buy"


def test_enrich_rows_live_uses_fetch_and_survives_failure(qcfg, monkeypatch):
    qcfg.update(enabled=True, gate_buzz=True, min_quality_for_buy=40)
    seen = {}

    def fake_bulk(tks, budget_s=25.0, **kw):
        seen["tks"] = list(tks)
        return {"AAA": {"profit_margin": -0.5, "operating_margin": -0.4, "free_cash_flow": -1e8,
                        "revenue": 1e8, "revenue_growth": -0.4, "market_cap": 2e9,
                        "avg_dollar_volume": 5e7}}
    monkeypatch.setattr(quality_data, "fetch_bulk", fake_bulk)
    rows = [_row("AAA"), _row("BBB", "Neutral")]
    Q.enrich_rows(rows, demo=False)
    assert "AAA" in seen["tks"] and rows[0]["rating"] == "Watch"
    assert rows[1]["quality"]["score"] is None

    def boom(*a, **k):
        raise RuntimeError("yahoo down")
    monkeypatch.setattr(quality_data, "fetch_bulk", boom)
    rows = [_row("CCC", market_cap=1e9)]
    Q.enrich_rows(rows, demo=False)
    assert rows[0]["rating"] == "Buy" and rows[0]["quality"]["score"] is None


def test_get_single_ticker():
    d = Q.get("nvda", demo=True)
    assert d["ticker"] == "NVDA" and d["quality"]["grade"] == "A" and d["fundamentals"]["roe"]
    assert Q.get("ZZZZ", demo=True, row={"market_cap": 1e7})["quality"]["flags"][:2] == ["nano_cap", "micro_cap"]


# ------------------------------------------------------------------ routes ---
def _fresh_db():
    from stockfinder import db
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    return db


def test_routes(monkeypatch, qcfg):
    db = _fresh_db()
    from fastapi.testclient import TestClient
    from stockfinder import server
    from stockfinder.engine import jobs
    monkeypatch.setattr(server, "DEMO_MODE", True)
    monkeypatch.setattr(jobs.runner, "result", {})
    rows = [_row("AMC"), _row("MSFT", "Strong Buy"), _row("GME", "Strong Buy", degen=True)]
    Q.enrich_rows(rows, demo=True)
    rows.append({"ticker": "KO", "rating": "Watch", "score": 50, "is_degen": False})   # pre-quality row
    db.save_scan("full", {}, rows)
    c = TestClient(server.app)
    d = c.get("/api/quality/amc").json()
    assert d["ticker"] == "AMC" and d["quality"]["grade"] == "F"
    assert d["signal"]["rating_capped"]["from"] == "Buy" and d["fundamentals"]["revenue"]
    assert c.get("/api/quality/ZZZZ").json()["quality"]["score"] is None
    assert c.get("/api/quality/" + "A" * 20).status_code == 400
    b = c.get("/api/quality").json()
    tks = [r["ticker"] for r in b["rows"]]
    assert tks[0] == "MSFT" and set(tks) == {"AMC", "MSFT", "GME", "KO"}
    qs = [r["quality_score"] for r in b["rows"] if r["quality_score"] is not None]
    assert qs == sorted(qs, reverse=True)
    assert [x["ticker"] for x in b["capped"]] == ["AMC"]
    assert b["graded"] == 4 and next(r for r in b["rows"] if r["ticker"] == "KO")["grade"] == "B"


def test_routes_empty_live(monkeypatch):
    _fresh_db()
    from fastapi.testclient import TestClient
    from stockfinder import server
    from stockfinder.engine import jobs
    monkeypatch.setattr(server, "DEMO_MODE", False)
    monkeypatch.setattr(jobs.runner, "result", {})
    monkeypatch.setattr(quality_data, "fetch", lambda t, getter=None: {})
    c = TestClient(server.app)
    b = c.get("/api/quality").json()
    assert b["rows"] == [] and b["graded"] == 0
    assert c.get("/api/quality/AAPL").json()["quality"]["score"] is None


def test_demo_scan_has_quality(qcfg):
    _fresh_db()
    qcfg.update(enabled=True, gate_buzz=True, min_quality_for_buy=40)
    from stockfinder.scan import run_scan
    res = run_scan(demo=True, depth="quick")
    rows = {r["ticker"]: r for r in res["all"]}
    assert rows["MSFT"]["quality"]["grade"] == "A"
    assert rows["MULN"]["quality"]["grade"] == "F" and rows["MULN"]["is_degen"]
    for r in res["all"]:
        if r.get("rating_capped"):
            assert r["rating"] == "Watch" and not r["is_degen"]
