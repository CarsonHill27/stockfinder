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


def _bars_from(d_from, n, fn):
    """Bars for ``n`` NYSE trading days starting at d_from; fn(index, date) -> (open, close)."""
    from stockfinder.engine import market_calendar as mc
    out, d, i = [], d_from, 0
    while i < n:
        if mc.is_trading_day(d):
            o, c = fn(i, d)
            out.append({"t": d.isoformat(), "o": o, "c": c})
            i += 1
        d += timedelta(days=1)
    return out


# ------------------------------------------------------------ track record --
def test_track_calls_filters_dedupes_and_prices():
    from datetime import date
    spy = rc.PriceBook(_bars_from(date(2026, 3, 2), 60, lambda i, d: (500 * 1.001 ** i,) * 2))
    books = {
        "AAA": rc.PriceBook(_bars_from(date(2026, 3, 2), 60, lambda i, d: (100.0, 100.0) if i == 0 else (110.0, 110.0))),
        "BBB": rc.PriceBook(_bars_from(date(2026, 3, 2), 60, lambda i, d: (100.0, 100.0) if i <= 1 else (95.0, 95.0))),
    }
    rows = [
        _row(0, "AAA", "Strong Buy"),
        _row(2, "AAA", "Buy"),               # still inside AAA's 10-day window → not counted again
        _row(20, "AAA", "Buy"),              # window over → a new call (a Sunday: bought at Monday's open)
        _row(1, "BBB", "Buy"),
        _row(1, "GME", "Strong Buy", degen=1),   # degen plays never count
        _row(1, "CCC", "Watch"),             # only Buy / Strong Buy are calls
        _row(3, "DDD", "Buy"),               # no exit price anywhere → unpriced, never guessed
        _row(40, "EEE", "Buy"),              # horizon not reached yet → pending
    ]
    now = D0 + timedelta(days=45)
    book = lambda tk: books.get(tk) or rc.PriceBook()
    out = rc.track_calls(rows, 10, now, book, spy, cost_pct=0.2)
    calls = out["calls"]
    assert [(c["ticker"], c["rating"]) for c in calls] == [("AAA", "Strong Buy"), ("BBB", "Buy"), ("AAA", "Buy")]
    assert out["unpriced"] == 1 and out["pending"] == 1 and out["unpriced_tickers"] == ["DDD"]
    a = calls[0]
    assert a["return_pct"] == 10.0 and a["net_pct"] == 9.8
    # an intraday call with no SPY quote at that moment: both legs use that session's close
    assert a["entry_basis"] == "close"
    # 10 trading days from a Monday close = the close two calendar weeks later (DST starts in between)
    assert rc._et_day(rc._parse(a["exit_at"])) - rc._et_day(rc._parse(a["entry_at"])) == timedelta(days=14)
    assert rc._parse(a["exit_at"]) == rc._close_at(rc._et_day(rc._parse(a["exit_at"])))
    assert a["spy_pct"] == pytest.approx((1.001 ** 10 - 1) * 100, abs=1e-3)
    assert a["excess_net_pct"] == pytest.approx(10.0 - a["spy_pct"] - 0.2, abs=1e-3)
    assert calls[2]["entry_basis"] == "next_open" and calls[2]["return_pct"] == 0.0
    assert calls[1]["return_pct"] == -5.0
    # without SPY history the comparison is blank, not made up
    bare = rc.track_calls(rows, 10, now, book, rc.PriceBook(), 0.2)["calls"]
    assert bare and all(c["excess_pct"] is None and c["excess_net_pct"] is None for c in bare)
    assert all("_marks" not in rc.public_call(c) for c in calls)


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
    # usually one call open → each gets the whole account; two at once → half each, never leverage
    assert cv["slots"] == 1 and cv["max_open"] == 2 and cv["max_exposure_pct"] == 100.0
    assert cv["method"] == "daily_mark"
    eq = [p["equity"] for p in cv["points"]]
    assert eq[0] == 10_000 and len(eq) == 1 + 12 + 9        # one point per session with a call open
    assert cv["max_drawdown_pct"] > 5 and cv["final_pct"] < 0 < cv["spy_final_pct"]
    assert cv["vs_spy_pct"] == pytest.approx(cv["final_pct"] - cv["spy_final_pct"], abs=0.02)
    assert rc.call_curve([])["max_drawdown_pct"] is None
    assert rc.max_drawdown_pct([100, 120, 90, 130]) == 25.0


def test_signal_track_record_from_stored_scans_and_bars():
    t0 = datetime(2026, 9, 14, 15, 30, tzinfo=timezone.utc)     # a Monday, market open
    now = t0 + timedelta(days=60)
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
        for day in range(0, 30):      # 15:30 UTC: inside market hours whatever time the test runs
            ts = (now - timedelta(days=30 - day)).replace(hour=15, minute=30).isoformat()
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


# ------------------------------------------------- honesty regressions (v3.0 review) --
from datetime import date as _date  # noqa: E402
from stockfinder.engine import market_calendar as _mc  # noqa: E402

UTC = timezone.utc


def _daily(d_from, d_to, fn):
    """Bars on NYSE trading days only; fn(date) -> (open, close)."""
    out, d = [], d_from
    while d <= d_to:
        if _mc.is_trading_day(d):
            o, c = fn(d)
            out.append({"t": d.isoformat(), "o": o, "h": max(o, c), "l": min(o, c), "c": c})
        d += timedelta(days=1)
    return out


def _insert(rows):
    with db.get_conn() as conn:
        for ts, tk, rating, px in rows:
            conn.execute("INSERT INTO signals (scan_id, ran_at, ticker, score, rating, price, is_degen) "
                         "VALUES (1, ?, ?, 80, ?, ?, 0)", (ts.isoformat(), tk, rating, px))


def test_spy_leg_is_priced_at_the_same_moment_as_the_stock():
    """Review item 2: an intraday call was benchmarked from the previous day's SPY close."""
    call = datetime(2026, 12, 8, 15, 0, tzinfo=UTC)          # Tue 10:00 ET, market open
    _insert([(call, "FLAT", "Buy", 50.0)])

    def bars(tk):
        if tk == "SPY":
            return _daily(_date(2026, 11, 30), _date(2027, 1, 15),
                          lambda d: (100.0, 100.0) if d <= _date(2026, 12, 7) else (110.0, 110.0))
        return _daily(_date(2026, 11, 30), _date(2027, 1, 15), lambda d: (50.0, 50.0))
    tr = rc.signal_track_record(None, bars, datetime(2027, 1, 10, tzinfo=UTC), horizon=10, cost_pct=0.2)
    c = tr["calls"][0]
    assert c["return_pct"] == pytest.approx(0.0, abs=1e-9)
    assert c["spy_pct"] == pytest.approx(0.0, abs=1e-9)        # was +10 (Dec 7 close → later)
    assert c["excess_pct"] == pytest.approx(0.0, abs=1e-9)      # was −10


def test_off_hours_calls_enter_at_the_next_regular_open():
    """Review item 3: a weekend / overnight call booked the next morning's gap as gain."""
    sat = datetime(2026, 12, 12, 14, 0, tzinfo=UTC)          # Saturday manual scan
    night = datetime(2026, 12, 15, 2, 0, tzinfo=UTC)         # Mon 9 PM ET, overnight session
    _insert([(sat, "GAPU", "Buy", 50.0), (night, "GAPN", "Strong Buy", 40.0)])

    def bars(tk):
        a, b = _date(2026, 11, 30), _date(2027, 1, 20)
        if tk == "GAPU":       # Friday close 50, Monday opens at 60 and stays there
            return _daily(a, b, lambda d: (50.0, 50.0) if d <= _date(2026, 12, 11) else (60.0, 60.0))
        if tk == "GAPN":       # Monday close 40, Tuesday opens at 44 and stays there
            return _daily(a, b, lambda d: (40.0, 40.0) if d <= _date(2026, 12, 14) else (44.0, 44.0))
        if tk == "SPY":        # SPY gaps up 2% at Tuesday's open too
            return _daily(a, b, lambda d: (100.0, 100.0) if d <= _date(2026, 12, 14) else (102.0, 102.0))
        return []
    tr = rc.signal_track_record(None, bars, datetime(2027, 1, 15, tzinfo=UTC), horizon=10, cost_pct=0.2)
    by = {c["ticker"]: c for c in tr["calls"]}
    assert by["GAPU"]["entry"] == 60.0 and by["GAPU"]["return_pct"] == pytest.approx(0.0, abs=1e-9)
    assert by["GAPN"]["entry"] == 44.0 and by["GAPN"]["return_pct"] == pytest.approx(0.0, abs=1e-9)
    assert by["GAPN"]["spy_pct"] == pytest.approx(0.0, abs=1e-9)     # SPY also from Tuesday's open
    assert by["GAPU"]["entry_basis"] == "next_open"
    assert rc._parse(by["GAPU"]["entry_at"]).date() == _date(2026, 12, 14)


def test_block_bootstrap_resamples_whole_weeks():
    """Review item 4: calls in the same week move together; an i.i.d. bootstrap overstates confidence."""
    week_means = [3.0, -1.5, 2.5, -1.0, 2.0, -0.5, 1.5, -1.2]
    xs, wk = [], []
    for w, m in enumerate(week_means):
        for i in range(10):
            xs.append(m + (i - 4.5) * 0.01)
            wk.append(f"2026-W{w + 10}")
    iid = rc.confidence(xs)
    blk = rc.confidence(xs, groups=wk)
    assert iid["ci_low"] > 0                      # the naive interval claims an edge…
    assert blk["ci_low"] < 0 < blk["ci_high"]     # …the week-block one honestly doesn't
    assert blk["key"] == "inconclusive" and blk["blocks"] == 8
    assert rc.confidence(xs, groups=wk) == blk    # deterministic (seeded)
    assert blk["se"] > iid["se"]                  # clustered SE, consistent with the interval


def test_curve_marks_open_calls_daily_and_sizes_off_typical_load():
    """Review item 5: P/L only booked at exit + slices sized for the busiest moment hid drawdowns."""
    call = datetime(2026, 9, 14, 15, 30, tzinfo=UTC)          # Mon, market open
    _insert([(call, "DIP", "Buy", 100.0)])

    def bars(tk):
        a, b = _date(2026, 9, 1), _date(2026, 11, 30)
        if tk == "DIP":   # falls 30% mid-window, recovers fully by the exit
            mid = (_date(2026, 9, 18), _date(2026, 9, 24))
            return _daily(a, b, lambda d: (70.0, 70.0) if mid[0] <= d <= mid[1] else (100.0, 100.0))
        return _daily(a, b, lambda d: (500.0, 500.0)) if tk == "SPY" else []
    tr = rc.signal_track_record(None, bars, datetime(2026, 11, 1, tzinfo=UTC), horizon=10, cost_pct=0.2)
    cv = rc.call_curve(tr["calls"])
    assert cv["max_drawdown_pct"] >= 29.0          # was 0.2 (only the exit was booked)

    # six losing calls one after another, plus one busy week with four calls open at once
    def c(day_in, day_out, net):
        return {"called_at": (D0 + timedelta(days=day_in)).isoformat(),
                "exit_at": (D0 + timedelta(days=day_out)).isoformat(), "net_pct": net, "spy_pct": 0.0}
    calls = [c(14 * i, 14 * i + 13, -10.0) for i in range(6)]
    calls += [c(100, 113, 0.0) for _ in range(4)]
    cv = rc.call_curve(calls, start=10_000)
    assert cv["slots"] == 1 and cv["max_open"] == 4
    assert cv["max_exposure_pct"] <= 100.0         # never leveraged on the busy days
    assert cv["max_drawdown_pct"] > 40             # was ~14% with 1/4 slices for every call


def test_fading_names_are_not_capped_out_and_gate_refuses_unpriced():
    """Review item 6: past 60 tickers, calls silently became 'unpriced' and dropped out."""
    base = datetime(2026, 9, 14, 15, 30, tzinfo=UTC)
    rows = []
    for i in range(70):
        d = base + timedelta(days=7 * (i // 5) + i % 5)      # weekdays only
        rows.append((d, f"T{i:02d}", "Buy", 10.0))
    _insert(rows)

    def bars(tk):
        return _daily(_date(2026, 9, 1), _date(2027, 2, 1), lambda d: (11.0, 11.0) if tk != "SPY" else (500.0, 500.0))
    tr = rc.signal_track_record(None, bars, datetime(2027, 1, 30, tzinfo=UTC), horizon=10, cost_pct=0.2)
    assert tr["unpriced"] == 0 and len(tr["calls"]) == 70

    g = rc.gate(n_calls=60, days=40, conf=_conf(0.8, 0.1, 1.5, 60), mean_excess_net=0.6,
                n_spy=60, max_dd=8.0, wf=WF_OK, unpriced=4)
    by = {x["id"]: x for x in g["checks"]}
    assert by["coverage"]["pass"] is False and g["status"] == "not_yet"
    assert "4 of 64" in by["coverage"]["detail"]
    ok = rc.gate(n_calls=60, days=40, conf=_conf(0.8, 0.1, 1.5, 60), mean_excess_net=0.6,
                 n_spy=60, max_dd=8.0, wf=WF_OK, unpriced=3)
    assert ok["status"] == "ready"


def test_walk_forward_embargoes_overlapping_training_labels():
    """Review item 1: training labels whose window reaches into the test period leak the future."""
    obs = _wf_obs(150, 1.0, 1.0)
    for o in obs:
        o["label_end"] = (rc._parse(o["called_at"]) + timedelta(days=5)).isoformat()
    res = tuning.walk_forward(obs, current={c: 1 / 6 for c in tuning.COMPONENTS})
    ho = res["holdout"]
    test_from = rc._parse(ho["test_from"])
    leaky = sum(1 for o in obs[:105] if rc._parse(o["label_end"]) > test_from)
    assert leaky == 9 and ho["embargoed"] == leaky and ho["train_n"] == 105 - leaky
    for f in res["folds"]:
        assert f["embargoed"] >= 1


def test_walk_forward_labels_are_fixed_horizon_not_todays_quote():
    """Review item 1: labels ran from the call to TODAY's quote, overlapping later test calls."""
    now = datetime(2026, 12, 1, tzinfo=UTC)
    call = datetime(2026, 9, 14, 15, 30, tzinfo=UTC)
    comps = {c: 0.5 for c in tuning.COMPONENTS}
    with db.get_conn() as conn:
        conn.execute("INSERT INTO signals (scan_id, ran_at, ticker, score, rating, price, detail) "
                     "VALUES (1, ?, 'RUN', 70, 'Watch', 100, ?)",
                     (call.isoformat(), json.dumps({"components": comps})))

    def bars(tk):     # +10% by the 10-day exit, then +50% more long after it
        return _daily(_date(2026, 9, 1), _date(2026, 12, 1),
                      lambda d: (100.0, 100.0) if d <= _date(2026, 9, 14)
                      else (110.0, 110.0) if d <= _date(2026, 10, 15) else (165.0, 165.0))
    quote = lambda tk: {"price": 165.0}
    label = rc.horizon_labeler(quote, bars, now, 10)
    obs = tuning.collect_horizon_observations(label, now=now)
    assert len(obs) == 1
    assert obs[0]["return_pct"] == pytest.approx(10.0)        # not +65% to today's quote
    assert rc._parse(obs[0]["label_end"]).date() == _date(2026, 9, 28)
