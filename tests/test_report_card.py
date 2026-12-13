"""Strategy report card: stats math, readiness gate, walk-forward, routes.

Temp DB per test, fake quotes, no network; config.yaml is never written.
"""
import copy
import math
import os
import random
import sys
import tempfile
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stockfinder import cache, config, db  # noqa: E402
from stockfinder.engine import paper, report_card as rc, tuning  # noqa: E402


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    old_path = db.DB_PATH
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    db._latest_memo.clear()
    saved_paper = copy.deepcopy(config.CONFIG["paper"])
    saved_rc = copy.deepcopy(config.CONFIG.get("report_card"))
    config.CONFIG["paper"]["slippage_bps"] = 0
    config.CONFIG["report_card"] = {"min_trades": 50, "min_days": 28, "max_drawdown_pct": 15.0}
    monkeypatch.setattr(paper, "_session", lambda: "open")

    def no_write(patch):
        raise AssertionError("save_user_config must not be called in tests")
    monkeypatch.setattr(config, "save_user_config", no_write)
    with cache._lock:
        for k in [k for k in cache._mem if k.endswith("report_card")]:
            del cache._mem[k]
    yield
    config.CONFIG["paper"].clear()
    config.CONFIG["paper"].update(saved_paper)
    config.CONFIG["report_card"] = saved_rc
    db.DB_PATH = old_path
    db._latest_memo.clear()


def _t(ts, tk, side, sh, px, src="auto", pnl=None):
    return {"ts": ts, "ticker": tk, "side": side, "shares": sh, "price": px,
            "value": sh * px, "pnl": pnl, "source": src, "reason": ""}


# --------------------------------------------------------------- trade stats --
def test_round_trips_and_trade_stats():
    trades = [
        _t("2026-01-01T15:00:00+00:00", "AAA", "buy", 10, 100),
        _t("2026-01-03T15:00:00+00:00", "AAA", "sell", 10, 110),          # +100, +10%
        _t("2026-01-02T15:00:00+00:00", "BBB", "buy", 10, 50, "manual"),
        _t("2026-01-06T15:00:00+00:00", "BBB", "sell", 5, 45, "manual"),  # -25, -10%
        _t("2026-01-07T15:00:00+00:00", "BBB", "sell", 5, 60, "manual"),  # +50, +20%
        _t("2026-01-08T15:00:00+00:00", "CCC", "buy", 4, 25),
        _t("2026-01-09T15:00:00+00:00", "CCC", "sell", 4, 20),            # -20, -20%
    ]
    closed = rc.round_trips(trades)
    assert [c["pnl"] for c in closed] == [100.0, -25.0, 50.0, -20.0]
    assert [c["return_pct"] for c in closed] == [10.0, -10.0, 20.0, -20.0]
    assert [c["source"] for c in closed] == ["auto", "manual", "manual", "auto"]
    assert closed[0]["hold_days"] == 2.0
    s = rc.trade_stats(closed)
    assert s["n"] == 4 and s["wins"] == 2 and s["losses"] == 2
    assert s["win_rate"] == 50.0
    assert s["profit_factor"] == round(150 / 45, 2)
    assert s["expectancy"] == round(105 / 4, 2)
    assert s["expectancy_pct"] == 0.0
    assert s["avg_win"] == 75.0 and s["avg_loss"] == -22.5
    # no losers yet → profit factor undefined, flagged as infinite (never a fake number)
    s2 = rc.trade_stats(closed[:1])
    assert s2["profit_factor"] is None and s2["profit_factor_inf"] is True
    assert rc.trade_stats([])["win_rate"] is None


def test_spy_attach_uses_holding_window():
    d0 = datetime(2026, 1, 1, 15, tzinfo=timezone.utc)
    series = [(d0 + timedelta(days=i), 500 + i * 5) for i in range(10)]
    closed = [{"opened_at": d0.isoformat(), "closed_at": (d0 + timedelta(days=4)).isoformat(),
               "return_pct": 10.0}]
    rc.attach_spy(closed, series)
    assert closed[0]["spy_pct"] == 4.0 and closed[0]["excess_pct"] == 6.0
    # no SPY within tolerance → no comparison rather than a made-up one
    far = [{"opened_at": (d0 + timedelta(days=40)).isoformat(),
            "closed_at": (d0 + timedelta(days=45)).isoformat(), "return_pct": 1.0}]
    rc.attach_spy(far, series)
    assert far[0]["excess_pct"] is None


# --------------------------------------------------------------- confidence --
def test_confidence_math_and_deterministic_bootstrap():
    xs = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]
    c = rc.confidence(xs)
    assert c["mean"] == 5.5
    sd = math.sqrt(sum((x - 5.5) ** 2 for x in xs) / 9)
    assert abs(c["std"] - round(sd, 3)) < 1e-9
    assert abs(c["t"] - round(5.5 / (sd / math.sqrt(10)), 2)) < 1e-9
    assert c["ci_low"] < 5.5 < c["ci_high"] and c["ci_low"] > 0
    assert c["key"] == "positive"
    # same data + seed → identical interval every time
    assert rc.bootstrap_ci(xs, 500, 0.9, 7) == rc.bootstrap_ci(xs, 500, 0.9, 7)
    assert rc.confidence(xs)["ci_low"] == c["ci_low"]


def test_confidence_plain_words():
    assert rc.confidence([1.0, 2.0])["key"] == "too_few"
    rng = random.Random(1)
    noise = [rng.gauss(0, 5) for _ in range(30)]
    assert rc.confidence(noise)["key"] == "inconclusive"
    assert "luck" in rc.confidence(noise)["plain"]
    losing = [rng.gauss(-3, 1) for _ in range(30)]
    assert rc.confidence(losing)["key"] == "negative"
    assert rc.confidence([])["key"] == "none"


# --------------------------------------------------------------------- gate --
WF_OK = {"status": "holds", "trusted": True, "reason": "ok",
         "holdout": {"test_n": 30, "in_sample_corr": 0.3, "out_of_sample_corr": 0.25}}


def _conf(mean, lo, hi, n):
    return {"n": n, "mean": mean, "ci_low": lo, "ci_high": hi, "n_needed": None}


def test_gate_insufficient_data_is_never_ready():
    g = rc.gate(n_trades=4, days=10, conf=_conf(5.0, -1.0, 12.0, 4), mean_excess_net=4.8,
                n_spy=4, account_vs_spy=3.0, max_dd=2.0, wf={"status": "insufficient"})
    assert g["status"] == "not_yet"
    by = {c["id"]: c["pass"] for c in g["checks"]}
    assert by["trades"] is False and by["days"] is False
    assert by["beats_spy"] is None and by["significant"] is None and by["walk_forward"] is None
    assert by["drawdown"] is True
    assert g["hints"]


def test_gate_all_pass_is_ready():
    g = rc.gate(n_trades=60, days=40, conf=_conf(0.8, 0.1, 1.5, 60), mean_excess_net=0.6,
                n_spy=60, account_vs_spy=4.0, max_dd=8.0, wf=WF_OK)
    assert g["status"] == "ready" and g["passed"] == g["total"] and not g["hints"]


def test_gate_failing_cases():
    # drawdown over the limit fails even early
    g = rc.gate(n_trades=5, days=5, conf=_conf(1, -1, 3, 5), mean_excess_net=0.8, n_spy=5,
                account_vs_spy=1, max_dd=22.0, wf=WF_OK)
    assert g["status"] == "failing" and "drawdown" in g["hard_fail"]
    # significantly negative edge with a reasonable sample
    g = rc.gate(n_trades=25, days=20, conf=_conf(-2, -3, -1, 25), mean_excess_net=-2.2, n_spy=25,
                account_vs_spy=-5, max_dd=5, wf=WF_OK)
    assert g["status"] == "failing" and "negative_edge" in g["hard_fail"]
    # full sample that still lags SPY after costs
    g = rc.gate(n_trades=55, days=30, conf=_conf(0.1, -0.5, 0.7, 55), mean_excess_net=-0.1, n_spy=55,
                account_vs_spy=-1, max_dd=5, wf=WF_OK)
    assert g["status"] == "failing" and "lags_spy" in g["hard_fail"]
    # full sample, positive but not significant → not yet (not failing, not ready)
    g = rc.gate(n_trades=55, days=30, conf=_conf(0.4, -0.2, 1.0, 55), mean_excess_net=0.2, n_spy=55,
                account_vs_spy=1, max_dd=5, wf=WF_OK)
    assert g["status"] == "not_yet"
    assert {c["id"]: c["pass"] for c in g["checks"]}["significant"] is False


def test_gate_uses_config_thresholds():
    g = rc.gate(n_trades=12, days=8, conf=_conf(0.8, 0.1, 1.5, 12), mean_excess_net=0.6,
                n_spy=12, account_vs_spy=1, max_dd=4, wf=WF_OK,
                cfg={"min_trades": 10, "min_days": 7, "max_drawdown_pct": 5})
    assert g["status"] == "ready"


# ------------------------------------------------------------- walk-forward --
def _wf_obs(n, strength_old, strength_new, seed=3):
    rng = random.Random(seed)
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    out = []
    for i in range(n):
        s = strength_old if i < n * 0.7 else strength_new
        ret = rng.gauss(0, 1)
        comps = {c: rng.random() for c in tuning.COMPONENTS}
        comps["price_momentum"] = min(1, max(0, 0.5 + s * ret / 4 + rng.gauss(0, .05)))
        out.append({"ticker": f"T{i}", "called_at": (start + timedelta(hours=12 * i)).isoformat(),
                    "components": comps, "return_pct": ret, "age_days": 1.0, "daily_return_pct": ret})
    return out


def test_walk_forward_holds_on_a_stable_signal():
    res = tuning.walk_forward(_wf_obs(150, 1.0, 1.0), current={c: 1 / 6 for c in tuning.COMPONENTS})
    assert res["status"] == "holds" and res["trusted"] is True
    assert res["holdout"]["test_n"] == 45 and res["holdout"]["train_n"] == 105
    assert res["holdout"]["out_of_sample_corr"] > 0.3
    assert len(res["folds"]) == 3


def test_walk_forward_rejects_a_signal_that_vanished():
    res = tuning.walk_forward(_wf_obs(150, 1.2, 0.0), current={c: 1 / 6 for c in tuning.COMPONENTS})
    assert res["trusted"] is False and res["status"] in ("fails", "degrades")
    assert res["holdout"]["decay"] > 0.1


def test_walk_forward_insufficient_and_existing_api_intact():
    res = tuning.walk_forward(_wf_obs(20, 1, 1))
    assert res["status"] == "insufficient" and res["trusted"] is False
    # existing tuning API still behaves the same
    assert tuning.suggest(_wf_obs(10, 1, 1))["ok"] is False
    assert callable(tuning.analyse) and callable(tuning.apply_weights)


# ----------------------------------------------------------- report + routes --
def test_signal_performance_from_stored_scans():
    now = datetime.now(timezone.utc)
    t0 = now - timedelta(days=40)
    with db.get_conn() as conn:
        for day in range(0, 40):
            ts = (t0 + timedelta(days=day)).isoformat()
            conn.execute("INSERT INTO signals (scan_id, ran_at, ticker, score, rating, price) "
                         "VALUES (1, ?, 'AAA', 80, 'Strong Buy', ?)", (ts, 100 * (1.01 ** day)))
    obs = rc.signal_observations(None, now)
    perf = rc.signal_performance(obs)
    sb = perf["buckets"][0]
    assert sb["rating"] == "Strong Buy"
    one = sb["horizons"]["1"]
    assert one["n"] > 5 and one["avg"] > 0.9 and one["win_rate"] == 100.0
    assert sb["horizons"]["20"]["avg"] > 15
    assert one["avg_excess"] is None        # no SPY history → no fake comparison


def test_live_empty_report_is_sane(monkeypatch):
    from stockfinder import server
    monkeypatch.setattr(server, "DEMO_MODE", False)
    q = lambda t: {"price": 500.0} if t == "SPY" else None
    r = rc.report(q)
    assert r["verdict"]["status"] == "not_yet"
    assert r["progress"]["trades"]["have"] == 0
    assert r["signals"]["note"] and r["walk_forward"]["status"] == "insufficient"
    assert r["hints"]


@pytest.fixture
def client(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from stockfinder import routes_report, server
    monkeypatch.setattr(server, "DEMO_MODE", True)
    monkeypatch.setattr(server, "_qfn", lambda: server._demo_quote)
    app = FastAPI()
    app.include_router(routes_report.router)
    return TestClient(app)


def test_routes_demo_verdict_is_honest(client):
    r = client.get("/api/report/card")
    assert r.status_code == 200
    d = r.json()
    assert d["demo"] is True and d["scope"] == "auto"
    assert d["verdict"]["status"] == "not_yet"          # ~4-6 closed trades: never "ready"
    by = {c["id"]: c["pass"] for c in d["checks"]}
    assert by["trades"] is False and by["significant"] is None
    assert any(v is True for v in by.values())          # partially filled
    assert d["paper"]["by_source"]["all"]["n"] >= 4
    assert d["signals"]["buckets"] and d["walk_forward"]["status"] != "insufficient"
    assert "luck" in d["summary"]
    r2 = client.post("/api/report/refresh")
    assert r2.status_code == 200 and r2.json()["verdict"] == d["verdict"]
    # deterministic: same answer twice
    assert r2.json()["stats"]["ci_low"] == d["stats"]["ci_low"]


def test_on_scan_never_raises(monkeypatch):
    monkeypatch.setattr(rc, "_key", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    rc.on_scan({"summary": {}})
    monkeypatch.undo()
    rc.on_scan(None)
