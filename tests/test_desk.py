"""Desk tools: streak computation (incl. gaps), compare math (volatility,
drawdown, correlation), compare endpoint validation + caching.

Temp SQLite per test, monkeypatched price history, no network."""
import math
import os
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stockfinder import db  # noqa: E402
from stockfinder.engine import desk  # noqa: E402


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    old = db.DB_PATH
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    desk._cmp_cache.clear()
    desk._bars.clear()
    desk._streak_memo.clear()
    monkeypatch.setattr(desk, "_demo", lambda: False)
    monkeypatch.setattr(desk, "_signal_rows", lambda: {})

    def no_net(*a, **k):
        raise AssertionError("network fetch must be monkeypatched")
    monkeypatch.setattr(desk, "_fetch_closes", no_net)
    yield
    db.DB_PATH = old


def at(d: date, hour: int = 15) -> str:
    """ISO timestamp whose *local* date is d (streak days are local)."""
    return datetime(d.year, d.month, d.day, hour, 0).astimezone().astimezone(timezone.utc).isoformat()


D0 = date(2026, 12, 1)   # a Tuesday


# ============================================================ streaks ======
def test_streak_basic_and_new_and_dropped():
    rows = []
    for i in range(5):                                    # Dec 1..5, one scan per day
        d = D0 + timedelta(days=i)
        rows.append((at(d), "NVDA", "Buy" if i else "Watch", 70 + i))   # Buy from Dec 2
        rows.append((at(d), "KO", "Neutral", 40))
        if i < 4:
            rows.append((at(d), "AMD", "Strong Buy", 80))  # dropped off on the last day
    rows.append((at(D0 + timedelta(days=4)), "PLTR", "Buy", 77))     # brand new on the last day
    s = desk.compute_streaks(rows)
    assert s["as_of"] == "2026-12-05" and s["scan_days"] == 5
    nv = s["tickers"]["NVDA"]
    assert nv["buy_streak_days"] == 4 and nv["streak_since"] == "2026-12-02"
    assert nv["list_streak_days"] == 5 and nv["first_seen"] == "2026-12-01"
    assert nv["best_rating"] == "Buy" and nv["on_buy"] and nv["buy_streak_scans"] == 4
    assert s["tickers"]["KO"]["buy_streak_days"] == 0 and not s["tickers"]["KO"]["on_buy"]
    amd = s["tickers"]["AMD"]
    assert amd["rating"] is None and amd["best_rating"] == "Strong Buy" and amd["days_on_list"] == 4
    assert [r["ticker"] for r in s["leaders"]] == ["NVDA", "PLTR"]
    assert [(r["ticker"], r["first_time"]) for r in s["new_today"]] == [("PLTR", True)]
    assert [(r["ticker"], r["prev_streak_days"], r["prev_rating"]) for r in s["dropped_today"]] == [("AMD", 4, "Strong Buy")]


def test_streak_bridges_short_gaps_but_not_long_ones():
    days = [D0, D0 + timedelta(days=1), D0 + timedelta(days=4),       # weekend-ish gap of 3 days: bridged
            D0 + timedelta(days=5)]
    rows = [(at(d), "NVDA", "Buy", 70) for d in days]
    assert desk.compute_streaks(rows, max_gap_days=4)["tickers"]["NVDA"]["buy_streak_days"] == 4
    # a 10-day hole (app closed) makes the streak stale: it restarts after the hole
    rows2 = rows + [(at(D0 + timedelta(days=16)), "NVDA", "Buy", 70)]
    t = desk.compute_streaks(rows2, max_gap_days=4)["tickers"]["NVDA"]
    assert t["buy_streak_days"] == 1 and t["streak_since"] == "2026-12-17"
    # and nothing counts as "dropped" across a stale gap
    rows3 = rows + [(at(D0 + timedelta(days=16)), "KO", "Neutral", 40)]
    s3 = desk.compute_streaks(rows3, max_gap_days=4)
    assert s3["prev_day"] is None and s3["dropped_today"] == []


def test_streak_absent_day_breaks_and_best_rating_wins_within_a_day():
    rows = [(at(D0), "NVDA", "Buy", 70),
            (at(D0 + timedelta(days=1)), "KO", "Neutral", 40),            # NVDA missing from this scan day
            (at(D0 + timedelta(days=2), 9), "NVDA", "Watch", 60),         # two scans on Dec 3:
            (at(D0 + timedelta(days=2), 16), "NVDA", "Strong Buy", 85)]   # best of the day counts
    t = desk.compute_streaks(rows)["tickers"]["NVDA"]
    assert t["buy_streak_days"] == 1 and t["rating"] == "Strong Buy"
    assert t["buy_streak_scans"] == 1                      # the 9am scan was only Watch
    assert t["days_on_list"] == 2 and t["list_streak_days"] == 1


def test_streak_empty():
    s = desk.compute_streaks([])
    assert s["tickers"] == {} and s["leaders"] == [] and s["as_of"] is None


def test_streaks_from_db_and_memo():
    today = datetime.now().date()
    with db.get_conn() as conn:
        for i in range(3):
            d = today - timedelta(days=2 - i)
            conn.execute("INSERT INTO signals (ran_at,ticker,score,rating) VALUES (?,?,?,?)",
                         (at(d, 12), "SOFI", 72.0, "Buy"))
    s = desk.streaks()
    assert s["tickers"]["SOFI"]["buy_streak_days"] == 3
    assert desk.streaks() is s                             # memoised until the table changes
    with db.get_conn() as conn:
        conn.execute("INSERT INTO signals (ran_at,ticker,score,rating) VALUES (?,?,?,?)",
                     (at(today, 18), "AMD", 50.0, "Watch"))
    assert "AMD" in desk.streaks()["tickers"]


# =============================================================== math ======
def test_volatility_matches_hand_computation():
    closes = [100, 102, 99, 103, 101]
    rets = [102 / 100 - 1, 99 / 102 - 1, 103 / 99 - 1, 101 / 103 - 1]
    m = sum(rets) / 4
    sd = math.sqrt(sum((r - m) ** 2 for r in rets) / 3)
    assert desk.volatility(closes) == round(sd * math.sqrt(252) * 100, 2)
    assert desk.volatility(closes, 52) == round(sd * math.sqrt(52) * 100, 2)
    assert desk.volatility([100, 101]) is None            # one return: undefined
    assert desk.volatility([100, 100, 100]) == 0.0


def test_max_drawdown():
    dd = desk.max_drawdown([100, 120, 90, 110, 60, 130])
    assert dd["pct"] == -50.0 and (dd["peak"], dd["trough"]) == (1, 4)
    assert desk.max_drawdown([1, 2, 3, 4])["pct"] == 0.0
    assert desk.max_drawdown([5]) is None


def test_correlation():
    a = [0.01, -0.02, 0.03, 0.0, 0.015]
    assert desk.correlation(a, a) == 1.0
    assert desk.correlation(a, [-x for x in a]) == -1.0
    assert desk.correlation(a, [2 * x + 0.001 for x in a]) == 1.0
    assert desk.correlation(a, [0.0] * 5) is None          # zero variance
    assert desk.correlation([0.1, 0.2], [0.2, 0.1]) is None  # too short
    b = [0.02, 0.01, -0.01, 0.02, -0.03]
    r = desk.correlation(a, b)
    assert -1 < r < 1


def test_align_and_common_returns_skip_missing_dates():
    dates, grid = desk.align({"A": [("d1", 10), ("d2", 11), ("d3", 12)], "B": [("d1", 20), ("d3", 24)]})
    assert dates == ["d1", "d2", "d3"] and grid["B"] == [20, None, 24]
    ra, rb = desk.common_returns(grid["A"], grid["B"])
    assert ra == [pytest.approx(0.2)] and rb == [pytest.approx(0.2)]


def test_change_since():
    ds = ["2025-12-30", "2025-12-31", "2026-01-02", "2026-06-01"]
    cs = [90.0, 100.0, 101.0, 125.0]
    assert desk.change_since(ds, cs, "2025-12-31") == 25.0
    assert desk.change_since(ds, cs, "2025-01-01") is None


def test_clean_tickers():
    assert desk.clean_tickers("nvda, $amd  spy,NVDA") == ["NVDA", "AMD", "SPY"]
    with pytest.raises(desk.DeskError):
        desk.clean_tickers("")
    with pytest.raises(desk.DeskError):
        desk.clean_tickers("A,B,C,D,E,F")
    with pytest.raises(desk.DeskError):
        desk.clean_tickers("NV<DA")


# ============================================================ compare ======
def _fake_series(end: date, n: int, start: float, step: float):
    out, d, v = [], end, start + step * (n - 1)
    pts = []
    while len(pts) < n:
        if d.weekday() < 5:
            pts.append(d)
        d -= timedelta(days=1)
    pts.reverse()
    for i, dd in enumerate(pts):
        out.append((dd.isoformat(), round(start * (1 + step) ** i, 6)))
    return out


def test_compare_metrics_and_normalisation(monkeypatch):
    today = date.today()
    data = {"UP": _fake_series(today, 260, 100.0, 0.001), "FLAT": _fake_series(today, 260, 50.0, 0.0)}
    calls = []

    def fake(tk, rng, interval):
        calls.append((tk, rng, interval))
        return data.get(tk, [])
    monkeypatch.setattr(desk, "_fetch_closes", fake)
    monkeypatch.setattr(desk, "_signal_rows", lambda: {"UP": {"ticker": "UP", "rating": "Buy", "score": 71,
                                                               "quality": {"score": 64, "grade": "B"}}})
    r = desk.compare(["UP", "FLAT", "NOPE"], "3mo")
    assert r["tickers"] == ["UP", "FLAT"] and r["missing"] == ["NOPE"] and not r["demo"]
    up = next(s for s in r["series"] if s["ticker"] == "UP")
    assert up["pct"][0] == 0.0 and up["pct"][-1] > 0
    m = r["metrics"]["UP"]
    assert m["rating"] == "Buy" and m["score"] == 71 and m["quality_score"] == 64 and m["quality_grade"] == "B"
    assert m["mdd"] == 0.0 and m["d1"] == pytest.approx(0.1, abs=0.01)
    assert r["metrics"]["FLAT"]["vol"] == 0.0
    assert r["corr"]["matrix"][0][0] == 1.0 and r["corr"]["matrix"][0][1] is None   # flat: zero variance
    assert all(c[1:] == ("1y", "1d") for c in calls)       # 3M is sliced from the 1y daily series


def test_compare_5y_uses_weekly(monkeypatch):
    today = date.today()
    monkeypatch.setattr(desk, "_fetch_closes",
                        lambda tk, rng, interval: _fake_series(today, 260 if interval == "1d" else 1250, 10.0, 0.0005))
    r = desk.compare(["SPY"], "5y")
    assert r["interval"] == "1wk"
    assert 240 <= len(r["dates"]) <= 262


def test_compare_endpoint_validates_and_caches(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from stockfinder import routes_desk
    today = date.today()
    calls = []

    def fake(tk, rng, interval):
        calls.append(tk)
        return _fake_series(today, 260, 20.0 + len(tk), 0.0007 * len(tk))
    monkeypatch.setattr(desk, "_fetch_closes", fake)
    app = FastAPI()
    app.include_router(routes_desk.router)
    c = TestClient(app)
    r1 = c.get("/api/desk/compare", params={"tickers": "nvda,amd", "range": "6mo"}).json()
    assert r1["tickers"] == ["NVDA", "AMD"] and r1["cached"] is False
    r2 = c.get("/api/desk/compare", params={"tickers": "NVDA,AMD", "range": "6mo"}).json()
    assert r2["cached"] is True and calls == ["NVDA", "AMD"]  # second call hits the cache
    c.get("/api/desk/compare", params={"tickers": "NVDA,AMD", "range": "1y"})
    assert calls == ["NVDA", "AMD"]                         # bars cache shared across ranges
    bad = c.get("/api/desk/compare", params={"tickers": "NVDA", "range": "2w"})
    assert bad.status_code == 400 and "range" in bad.json()["error"]
    assert c.get("/api/desk/compare", params={"tickers": ""}).status_code == 400
    s = c.get("/api/desk/streaks").json()
    assert s["tickers"] == {} and s["leaders"] == []


def test_demo_series_deterministic_and_offline(monkeypatch):
    monkeypatch.setattr(desk, "_demo", lambda: True)
    a = desk.compare(["NVDA", "AMD", "SPY"], "1y")
    desk._demo_cache.clear()
    b = desk.compare(["NVDA", "AMD", "SPY"], "1y")
    assert a["demo"] is True and a["metrics"] == b["metrics"]
    m = a["corr"]["matrix"]
    assert m[0][1] > 0.3                                    # semis move together in demo data
