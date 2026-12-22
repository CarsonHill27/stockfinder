"""Weight suggestions: fixed-horizon labels, embargoed validation, and nothing
unvalidated reaching config.yaml. Temp DB, no network, config never written."""
import argparse
import json
import os
import random
import tempfile
from datetime import datetime, timedelta, timezone

import pytest

from stockfinder import cache, cli, db, server
from stockfinder.engine import market_calendar as mc, report_card as rc, tuning

UTC = timezone.utc
EVEN = {c: 1 / len(tuning.COMPONENTS) for c in tuning.COMPONENTS}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    old = db.DB_PATH
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    monkeypatch.setattr(server, "DEMO_MODE", False)

    def clear():
        with cache._lock:
            for k in [k for k in cache._mem if "tuning" in k]:
                del cache._mem[k]
    clear()
    yield
    clear()
    db.DB_PATH = old


@pytest.fixture
def applied(monkeypatch):
    calls = []

    def fake(w):
        calls.append(dict(w))
        return {"ok": True, "weights": w, "written_to": "nowhere"}
    monkeypatch.setattr(tuning, "apply_weights", fake)
    return calls


def _obs(n=150, old=1.0, new=1.0, hours=12, label_days=5, seed=3):
    rng = random.Random(seed)
    start = datetime(2026, 1, 1, tzinfo=UTC)
    out = []
    for i in range(n):
        ret = rng.gauss(0, 1)
        comps = {c: rng.random() for c in tuning.COMPONENTS}
        s = old if i < n * 0.7 else new
        comps["price_momentum"] = min(1, max(0, 0.5 + s * ret / 4 + rng.gauss(0, .05)))
        called = start + timedelta(hours=hours * i)
        out.append({"ticker": f"T{i}", "called_at": called.isoformat(), "components": comps,
                    "label_end": (called + timedelta(days=label_days)).isoformat(),
                    "return_pct": ret, "age_days": 10.0, "daily_return_pct": ret})
    return out


def test_suggested_weights_are_the_ones_that_were_tested():
    obs = _obs()
    res = tuning.suggest(obs, EVEN)
    ho = res["walk_forward"]["holdout"]
    assert res["ok"] and res["validated"]
    assert res["suggested"] == ho["weights"]
    assert ho["embargoed"] > 0 and res["improvement"]["embargoed"] == ho["embargoed"]
    # the reported score belongs to exactly those weights
    assert tuning.score_correlation(obs[-ho["test_n"]:], res["suggested"]) == pytest.approx(
        res["improvement"]["corr_after"], abs=1e-4)


def test_test_period_returns_cannot_change_the_suggestion():
    obs = _obs()
    before = tuning.suggest(obs, EVEN)["suggested"]
    for o in obs[-45:]:
        o["daily_return_pct"] = o["return_pct"] = -o["return_pct"]
    after = tuning.suggest(obs, EVEN)
    assert after["suggested"] == before and after["validated"] is False


def test_vanished_signal_is_shown_but_not_validated():
    res = tuning.suggest(_obs(old=1.2, new=0.0), EVEN)
    assert res["ok"] and not res["validated"] and res["reason"]


def test_no_gain_over_current_weights_is_not_validated():
    best = {c: (0.75 if c == "price_momentum" else 0.05) for c in tuning.COMPONENTS}
    res = tuning.suggest(_obs(), best)
    assert res["improvement"]["delta"] <= tuning.MIN_APPLY_GAIN
    assert not res["validated"]


def test_embargo_that_eats_the_training_set_is_insufficient():
    res = tuning.suggest(_obs(n=60, hours=4, label_days=14), EVEN)
    assert res["status"] == "insufficient" and not res["ok"] and not res["validated"]
    assert res["suggested"] == res["current"]


def test_one_split_without_an_earlier_fold_is_insufficient():
    # a burst of calls, a long gap, then the test period: nothing earlier can be tested
    obs = _obs(n=40, hours=1, label_days=5)
    for o in obs[28:]:
        o["called_at"] = (rc._parse(o["called_at"]) + timedelta(days=30)).isoformat()
    assert tuning.walk_forward(obs, EVEN)["status"] == "insufficient"


def _seed_db(price_then=100.0):
    with db.get_conn() as conn:
        conn.execute("INSERT INTO signals (scan_id, ran_at, ticker, score, rating, price, detail) "
                     "VALUES (1, ?, 'RUN', 70, 'Watch', ?, ?)",
                     (datetime(2026, 9, 14, 15, 30, tzinfo=UTC).isoformat(), price_then,
                      json.dumps({"components": {c: 0.5 for c in tuning.COMPONENTS}})))


def test_analysis_uses_the_holding_window_not_todays_quote():
    _seed_db()

    def bars(tk):
        out, d = [], datetime(2026, 9, 1).date()
        while d <= datetime(2026, 12, 1).date():
            if mc.is_trading_day(d):
                px = 100.0 if d.isoformat() <= "2026-09-14" else 110.0 if d.isoformat() <= "2026-10-15" else 165.0
                out.append({"t": d.isoformat(), "o": px, "h": px, "l": px, "c": px})
            d += timedelta(days=1)
        return out
    now = datetime(2026, 12, 1, tzinfo=UTC)
    res = rc.tuning_analysis(lambda t: {"price": 165.0}, bars, now=now)
    assert res["sample"][0]["return_pct"] == pytest.approx(10.0) and res["unpriced"] == 0
    # nothing to price the exit with: counted, not silently dropped
    assert rc.tuning_analysis(None, None, now=now)["unpriced"] == 1


def test_demo_and_unpriced_results_are_never_validated(monkeypatch):
    monkeypatch.setattr(tuning, "collect_horizon_observations", lambda *a, **k: _obs())
    monkeypatch.setitem(tuning.CONFIG, "weights", dict(EVEN))

    def label(*a):
        return None
    assert tuning.analyse(label)["validated"]
    assert not tuning.analyse(label, demo=True)["validated"]
    label.stats = {"priced": 80, "unpriced": 20}
    res = tuning.analyse(label, max_unpriced_pct=5.0)
    assert not res["validated"] and "20 of 100" in res["reason"]


# ------------------------------------------------------------ server and CLI --
@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    return TestClient(server.app, base_url="http://127.0.0.1:8000")


def _result(new=1.0):
    return {**tuning.suggest(_obs(old=1.2, new=new), EVEN), "label_horizon_days": 10}


def test_apply_endpoint_refuses_unvalidated_and_changed_weights(client, applied, monkeypatch):
    bad, good = _result(new=0.0), _result()
    monkeypatch.setattr(server, "_tuning_fresh", lambda: bad)
    r = client.post("/api/tuning/apply", json={"weights": bad["suggested"]})
    assert r.status_code == 409 and bad["reason"] in r.json()["error"]
    monkeypatch.setattr(server, "_tuning_fresh", lambda: good)
    assert client.post("/api/tuning/apply", json={"weights": EVEN}).status_code == 409
    assert client.post("/api/tuning/apply", json={"weights": {"price_momentum": "x"}}).status_code == 400
    assert applied == []
    assert client.post("/api/tuning/apply", json={"weights": good["suggested"]}).status_code == 200
    assert applied == [good["suggested"]]


@pytest.mark.parametrize("new, ok", [(0.0, False), (1.0, True)])
def test_cli_applies_only_validated_weights(new, ok, applied, monkeypatch, capsys):
    res = _result(new=new)
    monkeypatch.setattr(cli, "_network_ok", lambda: True)
    monkeypatch.setattr(rc, "tuning_analysis", lambda *a, **k: res)
    args = argparse.Namespace(demo=False, apply=True)
    if ok:
        cli.cmd_tune(args)
        assert applied == [res["suggested"]]
    else:
        with pytest.raises(SystemExit):
            cli.cmd_tune(args)
        assert applied == [] and "Not recommended" in capsys.readouterr().out


def test_demo_history_can_be_previewed_but_not_applied(applied):
    cli.cmd_demo_history(argparse.Namespace(days=60))
    res = rc.tuning_analysis(demo=True)
    assert res["observations"] > 0 and res["demo"] and not res["validated"]
    with pytest.raises(SystemExit):
        cli.cmd_tune(argparse.Namespace(demo=True, apply=True))
    assert applied == []
