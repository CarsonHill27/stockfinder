"""Strategy report card: signal track record, stats math, readiness gate,
walk-forward, routes.

Temp DB per test, fake quotes, no network; config.yaml is never written.
"""
import copy
import json
from collections import defaultdict
import math
import os
import random
import sys
import tempfile
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stockfinder import cache, config, db  # noqa: E402
from stockfinder.engine import report_card as rc, tuning  # noqa: E402


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    old_path = db.DB_PATH
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    db._latest_memo.clear()
    saved_rc = copy.deepcopy(config.CONFIG.get("report_card"))
    config.CONFIG["report_card"] = {"min_trades": 50, "min_days": 28, "max_drawdown_pct": 15.0,
                                    "horizon_days": 10, "cost_pct": 0.2}

    def no_write(patch):
        raise AssertionError("save_user_config must not be called in tests")
    monkeypatch.setattr(config, "save_user_config", no_write)
    with cache._lock:
        for k in [k for k in cache._mem if k.endswith("report_card")]:
            del cache._mem[k]
    yield
    config.CONFIG["report_card"] = saved_rc
    db.DB_PATH = old_path
    db._latest_memo.clear()


D0 = datetime(2026, 3, 2, 15, tzinfo=timezone.utc)          # a Monday


def _row(day, tk, rating="Buy", px=100.0, degen=0, hour=15):
    dt = D0 + timedelta(days=day)
    return {"ran_at": dt.replace(hour=hour).isoformat(), "ticker": tk, "rating": rating, "score": 75,
            "price": px, "is_degen": degen}


def _fixed_exit(rets):
    """exit_fn that sells each ticker at entry × (1 + ret%) exactly at the target time."""
    entry = {}

    def fn(tk, target):
        r = rets.get(tk)
        return None if r is None else (target, entry.get(tk, 100.0) * (1 + r / 100), "test")
    return fn


# ------------------------------------------------------------ track record --
def test_track_calls_filters_dedupes_and_prices():
    spy = [(D0 + timedelta(days=i), 500.0 * (1.001 ** i)) for i in range(60)]
    rows = [
        _row(0, "AAA", "Strong Buy"),
        _row(2, "AAA", "Buy"),               # still inside AAA's 10-day window → not counted again
        _row(20, "AAA", "Buy"),              # window over → a new call
        _row(1, "BBB", "Buy"),
        _row(1, "GME", "Strong Buy", degen=1),   # degen plays never count
        _row(1, "CCC", "Watch"),             # only Buy / Strong Buy are calls
        _row(3, "DDD", "Buy"),               # no exit price anywhere → unpriced, never guessed
        _row(40, "EEE", "Buy"),              # horizon not reached yet → pending
    ]
    now = D0 + timedelta(days=45)
    out = rc.track_calls(rows, 10, now, _fixed_exit({"AAA": 10.0, "BBB": -5.0}), spy, cost_pct=0.2)
    calls = out["calls"]
    assert [(c["ticker"], c["rating"]) for c in calls] == [("AAA", "Strong Buy"), ("BBB", "Buy"), ("AAA", "Buy")]
    assert out["unpriced"] == 1 and out["pending"] == 1
    a = calls[0]
    assert a["return_pct"] == 10.0 and a["net_pct"] == 9.8
    # 10 trading days from a Monday = two calendar weeks
    assert rc._parse(a["exit_at"]) - rc._parse(a["called_at"]) == timedelta(days=14)
    assert a["spy_pct"] == pytest.approx((1.001 ** 14 - 1) * 100, abs=1e-3)
    assert a["excess_net_pct"] == pytest.approx(10.0 - a["spy_pct"] - 0.2, abs=1e-3)
    # without SPY history the comparison is blank, not made up
    bare = rc.track_calls(rows, 10, now, _fixed_exit({"AAA": 1.0}), [], 0.2)["calls"]
    assert all(c["excess_pct"] is None and c["excess_net_pct"] is None for c in bare)


def test_call_stats_after_costs():
    calls = [{"net_pct": 9.8, "excess_net_pct": 5.0, "hold_days": 14},
             {"net_pct": -5.2, "excess_net_pct": -6.0, "hold_days": 14},
             {"net_pct": 3.0, "excess_net_pct": None, "hold_days": 12}]
    s = rc.call_stats(calls)
    assert s["n"] == 3 and s["wins"] == 2 and s["losses"] == 1 and s["win_rate"] == 66.7
    assert s["profit_factor"] == round(12.8 / 5.2, 2)
    assert s["expectancy_pct"] == round((9.8 - 5.2 + 3.0) / 3, 3)
    assert s["beat_spy_rate"] == 50.0 and s["best_pct"] == 9.8 and s["worst_pct"] == -5.2
    one = rc.call_stats(calls[:1])
    assert one["profit_factor"] is None and one["profit_factor_inf"] is True   # never a fake number
    assert rc.call_stats([])["win_rate"] is None


def test_call_curve_equal_weight_and_drawdown():
    def c(day_in, day_out, net, spy):
        return {"called_at": (D0 + timedelta(days=day_in)).isoformat(),
                "exit_at": (D0 + timedelta(days=day_out)).isoformat(), "net_pct": net, "spy_pct": spy}
    calls = [c(0, 14, 10.0, 1.0), c(1, 15, -20.0, 1.0), c(20, 34, 5.0, 2.0)]
    cv = rc.call_curve(calls, start=10_000)
    # at most 2 calls open at once → each gets half the account, never leverage
    assert cv["slots"] == 2
    eq = [p["equity"] for p in cv["points"]]
    assert eq == [10_000, 10_500, 9_500, 9_750]
    assert cv["max_drawdown_pct"] == round(1000 / 10500 * 100, 2)
    assert cv["spy_final_pct"] == 2.0 and cv["final_pct"] == -2.5 and cv["vs_spy_pct"] == -4.5
    assert rc.call_curve([])["max_drawdown_pct"] is None
    assert rc.max_drawdown_pct([100, 120, 90, 130]) == 25.0


def test_signal_track_record_from_stored_scans_and_bars():
    now = datetime.now(timezone.utc)
    t0 = now - timedelta(days=60)
    with db.get_conn() as conn:
        # AAA: rescanned daily, +1%/day → exit prices come from later scans
        for day in range(0, 60):
            ts = (t0 + timedelta(days=day)).isoformat()
            conn.execute("INSERT INTO signals (scan_id, ran_at, ticker, score, rating, price, is_degen) "
                         "VALUES (1, ?, 'AAA', 80, 'Strong Buy', ?, 0)", (ts, 100 * (1.01 ** day)))
            conn.execute("INSERT INTO signals (scan_id, ran_at, ticker, score, rating, price, is_degen) "
                         "VALUES (1, ?, 'SPY', 50, 'Neutral', ?, 0)", (ts, 500.0))
        # ZZZ: called once, never rescanned → judged from daily closes instead (no survivorship)
        conn.execute("INSERT INTO signals (scan_id, ran_at, ticker, score, rating, price, is_degen) "
                     "VALUES (1, ?, 'ZZZ', 80, 'Buy', 50, 0)", ((t0 + timedelta(days=1)).isoformat(),))
    bars_calls = []

    def bars(tk):
        bars_calls.append(tk)
        if tk != "ZZZ":
            return []
        return [{"t": (t0 + timedelta(days=d)).date().isoformat(), "c": 55.0} for d in range(0, 60)]
    tr = rc.signal_track_record(None, bars, now, horizon=10, cost_pct=0.2)
    by = defaultdict(list)
    for c in tr["calls"]:
        by[c["ticker"]].append(c)
    assert 3 <= len(by["AAA"]) <= 5                  # one hypothetical position at a time
    # 10 trading days = 12-17 calendar days of +1%/day, depending on weekends and holidays
    assert all(c["exit_source"] == "scan" and 11 < c["return_pct"] < 20 for c in by["AAA"])
    assert all(c["spy_pct"] == 0.0 for c in by["AAA"])
    assert len(by["ZZZ"]) == 1 and by["ZZZ"][0]["exit_source"] == "close"
    assert by["ZZZ"][0]["return_pct"] == pytest.approx(10.0)
    assert "SPY" not in by                            # Neutral rows are never calls


def test_report_uses_config_horizon_and_cost(monkeypatch):
    from stockfinder import server
    monkeypatch.setattr(server, "DEMO_MODE", False)
    config.CONFIG["report_card"].update(horizon_days=5, cost_pct=0.5, min_calls=3, min_days=1)
    now = datetime.now(timezone.utc)
    with db.get_conn() as conn:
        for day in range(0, 30):
            ts = (now - timedelta(days=30 - day)).isoformat()
            conn.execute("INSERT INTO signals (scan_id, ran_at, ticker, score, rating, price, is_degen) "
                         "VALUES (1, ?, 'AAA', 80, 'Buy', 100, 0)", (ts,))
    r = rc.report(None)
    assert r["track"]["horizon_days"] == 5 and r["track"]["cost_pct"] == 0.5
    assert r["config"]["min_calls"] == 3
    assert r["track"]["judged"] >= 3
    assert all(c["net_pct"] == -0.5 for c in r["track"]["recent"])     # flat price: cost is the loss
    assert r["checks"][0]["id"] == "calls" and r["checks"][0]["pass"] is True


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
    g = rc.gate(n_calls=4, days=10, conf=_conf(5.0, -1.0, 12.0, 4), mean_excess_net=4.8,
                n_spy=4, max_dd=2.0, wf={"status": "insufficient"})
    assert g["status"] == "not_yet"
    by = {c["id"]: c["pass"] for c in g["checks"]}
    assert by["calls"] is False and by["days"] is False
    assert by["beats_spy"] is None and by["significant"] is None and by["walk_forward"] is None
    assert by["drawdown"] is True
    assert g["hints"]


def test_gate_all_pass_is_ready():
    g = rc.gate(n_calls=60, days=40, conf=_conf(0.8, 0.1, 1.5, 60), mean_excess_net=0.6,
                n_spy=60, max_dd=8.0, wf=WF_OK)
    assert g["status"] == "ready" and g["passed"] == g["total"] and not g["hints"]


def test_gate_failing_cases():
    # drawdown over the limit fails even early
    g = rc.gate(n_calls=5, days=5, conf=_conf(1, -1, 3, 5), mean_excess_net=0.8, n_spy=5, max_dd=22.0, wf=WF_OK)
    assert g["status"] == "failing" and "drawdown" in g["hard_fail"]
    # significantly negative edge with a reasonable sample
    g = rc.gate(n_calls=25, days=20, conf=_conf(-2, -3, -1, 25), mean_excess_net=-2.2, n_spy=25, max_dd=5, wf=WF_OK)
    assert g["status"] == "failing" and "negative_edge" in g["hard_fail"]
    # full sample that still lags SPY after costs
    g = rc.gate(n_calls=55, days=30, conf=_conf(0.1, -0.5, 0.7, 55), mean_excess_net=-0.1, n_spy=55, max_dd=5, wf=WF_OK)
    assert g["status"] == "failing" and "lags_spy" in g["hard_fail"]
    # full sample, positive but not significant → not yet (not failing, not ready)
    g = rc.gate(n_calls=55, days=30, conf=_conf(0.4, -0.2, 1.0, 55), mean_excess_net=0.2, n_spy=55, max_dd=5, wf=WF_OK)
    assert g["status"] == "not_yet"
    assert {c["id"]: c["pass"] for c in g["checks"]}["significant"] is False


def test_gate_uses_config_thresholds():
    g = rc.gate(n_calls=12, days=8, conf=_conf(0.8, 0.1, 1.5, 12), mean_excess_net=0.6,
                n_spy=12, max_dd=4, wf=WF_OK,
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
    assert r["progress"]["calls"]["have"] == 0 and r["track"]["judged"] == 0
    assert r["track"]["curve"]["max_drawdown_pct"] is None
    by = {c["id"]: c["pass"] for c in r["checks"]}
    assert by["drawdown"] is None and by["beats_spy"] is None     # missing data is never a pass
    assert r["signals"]["note"] and r["walk_forward"]["status"] == "insufficient"
    assert r["hints"] and "paper" not in (r["summary"] + " ".join(r["hints"])).lower()
    with db.get_conn() as conn:                     # no paper tables are created any more
        names = {x[0] for x in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert not any(n.startswith("paper_") for n in names)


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
    assert d["demo"] is True and d["scope"] == "signals"
    # a populated demo, but honest: the 90% range still crosses zero → "Not yet", never "Ready"
    assert d["verdict"]["status"] == "not_yet"
    by = {c["id"]: c["pass"] for c in d["checks"]}
    assert by["calls"] is True and by["days"] is True and by["significant"] is False
    assert d["track"]["judged"] >= 50 and d["track"]["stats"]["n"] == d["track"]["judged"]
    assert len(d["track"]["curve"]["points"]) > 10 and d["track"]["recent"]
    assert d["signals"]["buckets"] and d["walk_forward"]["status"] != "insufficient"
    assert "luck" in d["summary"] and "backtest" in d["disclaimer"]
    assert "paper" not in json.dumps(d).lower()
    r2 = client.post("/api/report/refresh")
    assert r2.status_code == 200 and r2.json()["verdict"] == d["verdict"]
    # deterministic: same answer twice
    assert r2.json()["stats"]["ci_low"] == d["stats"]["ci_low"]


def test_on_scan_never_raises(monkeypatch):
    monkeypatch.setattr(rc, "_key", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    rc.on_scan({"summary": {}})
    monkeypatch.undo()
    rc.on_scan(None)


def test_old_config_with_paper_section_still_loads(tmp_path):
    """config.yaml files written before v3.0 may still carry a paper: block.
    Loading must not crash, and the obsolete section is simply ignored."""
    p = tmp_path / "config.yaml"
    p.write_text("paper:\n  starting_cash: 25000\n  auto:\n    enabled: true\n"
                 "report_card:\n  min_trades: 40\n", encoding="utf-8")
    cfg = config.load_config(p)
    assert "paper" not in cfg
    assert cfg["report_card"]["min_trades"] == 40 and cfg["report_card"]["horizon_days"] == 10
    assert cfg["keys"]["alpaca_paper"] is False           # Alpaca sandbox setting is unrelated (now off by default)
