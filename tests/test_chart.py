"""Ticker chart: swing levels, the technical read, history stats and the "your data"
layers. Temp SQLite, made-up bars, no network."""
import json
import math
import os
import shutil
import statistics
import subprocess
import tempfile
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from stockfinder import db, server
from stockfinder.engine import bars as bars_mod
from stockfinder.engine import charting, investing, journal, ta


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    old = db.DB_PATH
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    bars_mod.clear()
    charting._memo.clear()
    monkeypatch.setattr(server, "DEMO_MODE", False)
    yield
    bars_mod.clear()
    db.DB_PATH = old


def days(n, start=date(2022, 1, 3)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def mk(closes, start=date(2022, 1, 3), spread=0.0):
    return [{"t": t, "o": c, "h": c + spread, "l": c - spread, "c": c, "v": 100.0}
            for t, c in zip(days(len(closes), start), closes)]


# ------------------------------------------------------------------ levels --
def zigzag(n=300, lo=100, hi=120, half=20):
    return mk([lo + (hi - lo) * (1 - abs((i % (2 * half)) - half) / half) for i in range(n)], spread=0.5)


def test_pivots_find_each_turn_once_and_ignore_unconfirmed_ones():
    b = zigzag(100)
    p = charting.pivots(b)
    assert [i for i, _, k in p if k == "H"] == [20, 60]
    assert [i for i, _, k in p if k == "L"] == [40, 80]
    assert charting.pivots(b[:63]) == [x for x in p if x[0] <= 40]     # the high at 60 has only 2 bars after it


def test_flat_top_counts_once():
    c = [1, 2, 3, 4, 5, 6, 6, 5, 4, 3, 2, 1, 0]
    assert [x[2] for x in charting.pivots(mk(c), span=5)] == ["H"]


def test_levels_cluster_and_count():
    lv = charting.levels(zigzag(300 + 10))["items"]
    top, bottom = max(lv, key=lambda x: x["price"]), min(lv, key=lambda x: x["price"])
    assert top["price"] == 120.5 and top["kind"] == "resistance" and top["highs"] == top["touches"] == 8
    assert bottom["price"] == 99.5 and bottom["kind"] == "support" and bottom["lows"] == bottom["touches"] == 7
    assert bottom["crossed"] == 0
    assert top["dist_pct"] > 0 > bottom["dist_pct"]


def test_levels_say_why_when_there_are_none():
    assert charting.levels(mk([10.0] * 40))["reason"]
    assert charting.levels(mk([10.0] * 200))["items"] == []
    up = charting.levels(mk([100 * 1.01 ** i for i in range(200)], spread=0.1))
    assert up["items"] == [] and up["reason"]


# -------------------------------------------------------------------- read --
def test_rsi_price_lands_on_the_target():
    c = [100 + 5 * math.sin(i / 3) + i * 0.1 for i in range(120)]
    p = charting.rsi_price(c, 50)
    assert p and ta.rsi(c + [p])[-1] == pytest.approx(50, abs=0.01)
    assert charting.rsi_price([100 * 1.02 ** i for i in range(100)], 1) is None


def row(read, key):
    return next(r for r in read["rows"] if r["id"] == key)


def test_read_directions_and_flip_level():
    wave = [100 * 1.004 ** i * (1 + 0.01 * math.sin(i)) for i in range(300)]
    up = charting.technical_read(mk(wave, spread=0.5))
    assert row(up, "trend")["state"] == "Uptrend"
    nearest = max(ta.sma(wave, 50)[-1], ta.sma(wave, 200)[-1])
    assert f"${nearest:,.2f}" in row(up, "trend")["change"]
    down = charting.technical_read(mk(wave[::-1], spread=0.5))
    assert row(down, "trend")["state"] == "Downtrend" and row(down, "range")["state"] == "Near the low"
    assert row(up, "rs")["state"] == "Not available"
    assert charting.technical_read(mk([1.0] * 10))["rows"] == []


@pytest.mark.parametrize("n", [30, 45, 60, 100, 199, 260])
def test_read_and_stats_survive_short_and_flat_histories(n):
    for closes in ([10.0] * n, [10 + (i % 7) * 0.3 for i in range(n)]):
        b = mk(closes, spread=0.1)
        out = {"r": charting.technical_read(b, b), "l": charting.levels(b), "s": charting._stats(b)}
        json.dumps(out, allow_nan=False)


# ------------------------------------------------------------------- stats --
def test_seasonality_by_hand():
    b = [{"t": t, "c": c} for t, c in [
        ("2023-12-29", 100), ("2024-01-10", 90), ("2024-01-31", 110), ("2024-02-29", 99),
        ("2024-12-31", 200), ("2025-01-31", 180), ("2025-02-03", 270)]]
    s = charting.seasonality(b)
    jan, feb, dec = s["months"][0], s["months"][1], s["months"][11]
    assert jan["by_year"] == {"2024": 10.0, "2025": -10.0} and jan["avg"] == 0 and (jan["up"], jan["n"]) == (1, 2)
    assert feb["by_year"] == {"2024": -10.0}                       # Feb 2025 is unfinished
    assert s["current"] == {"month": 2, "year": 2025, "ret": 50.0}
    assert dec["n"] == 0                                            # nothing for Nov 2024 to measure it from


def test_rolling_vol_matches_the_plain_formula():
    c = [100 * (1 + 0.02 * math.sin(i * i)) for i in range(80)]
    r = ta.returns(c)
    got = charting.rolling_vol(c, 10)
    assert len(got) == len(r) - 9
    assert got[0] == pytest.approx(statistics.stdev(r[:10]) * math.sqrt(252) * 100)
    assert got[-1] == pytest.approx(ta.ann_vol(c, 10))


def test_cone_needs_enough_separate_windows():
    c = [100 + (i % 5) for i in range(301)]
    by = {x["n"]: x for x in charting.vol_cone(c)}
    assert by[60]["independent"] == 5 and by[60]["pct"] is not None
    assert by[120]["independent"] == 2 and by[120]["pct"] is None


def test_move_stats_excludes_the_current_move():
    c = [100.0]
    for i in range(100):
        c.append(c[-1] * (1.01 if i % 2 else 0.99))
    c.append(c[-1] * 1.10)
    m = charting.move_stats(c, 1)
    assert m["now"] == 10 and m["samples"] == 100 and m["pct"] == 100 and m["as_big"] == 0
    assert m["mean"] == 0 and m["z"] == pytest.approx(10 / statistics.stdev([1, -1] * 50), abs=0.01)
    assert sum(h["n"] for h in m["hist"]) == 100 and m["bin"] == len(m["hist"]) - 1
    assert charting.move_stats(c, 20)["ok"] is False                # 4 separate stretches


def test_gaps_and_fills():
    def bar(o, h, lo, c):
        return {"o": o, "h": h, "l": lo, "c": c}
    b = [bar(100, 101, 99, 100), bar(110, 112, 108, 111), bar(111, 112, 105, 106), bar(106, 107, 99, 101), bar(90, 95, 89, 94)]
    for x, t in zip(b, days(5)):
        x["t"] = t
    g = {x["gap"]: x for x in charting.biggest_gaps(b)}
    assert g[10.0]["fill_days"] == 2 and g[10.0]["filled"] == b[3]["t"] and g[10.0]["day"] == 11
    down = next(x for k, x in g.items() if k < -5)
    assert down["filled"] is None and down["open_days"] == 0


def test_drawdowns_by_hand():
    b = mk([100, 90, 80, 95, 100, 120, 60, 90])
    d = charting.drawdowns(b)
    first, second = sorted(d["worst"], key=lambda e: e["peak"])
    assert first["depth"] == -20 and first["trough"] == b[2]["t"] and first["recovered"] == b[4]["t"]
    assert first["down_days"] == 2 and first["up_days"] == 2
    assert second["depth"] == -50 and second["recovered"] is None and second["up_days"] is None
    assert d["now"] == -25 and d["worst"][0] is second
    assert charting.drawdowns(mk([1, 2, 3]))["worst"] == []


def test_relative_lines_up_by_date():
    a, spy = mk([10.0, 20.0, 30.0]), mk([5.0, 5.0, 10.0])
    del spy[1]
    assert charting.relative(a, spy) == [2.0, None, 3.0]


# ------------------------------------------------------------------ layers --
@pytest.fixture
def offline(monkeypatch):
    from stockfinder.sources import earnings_moves, sec, yahoo_plus
    monkeypatch.setattr(sec, "insider_activity", lambda tk: {"trades": [
        {"who": "Jane Doe", "role": "CEO", "side": "buy", "amount_usd": 5000.0, "price": 10.0, "date": "2026-11-02"}]})
    monkeypatch.setattr(earnings_moves, "past_moves", lambda tk: {"history": [
        {"date": "2026-10-20", "move_pct": -4.0, "surprise_pct": 2.0}]})
    monkeypatch.setattr(yahoo_plus, "fundamentals", lambda tk: {})


def scan(rating, demo=False, **detail):
    db.save_scan("full", {"used_demo": demo}, [{"ticker": "ABC", "rating": rating, "score": 60, "price": 10, **detail}])


def test_layers_collect_your_data(offline):
    db.add_holding("ABC", 10, 8.0, "2026-06-01")
    db.add_holding("ABC", 30, 12.0, None)
    db.add_watch("ABC", 15.0)
    db.log_alert("ABC", "gap", "gapped", 10.0)
    dup = {"who": "Jane Doe", "role": "CEO", "side": "buy", "amount_usd": 5000.0, "date": "2026-11-02"}
    scan("Watch", insider_trades=[dup], congress_trades=[{"who": "Rep", "side": "sell", "amount": "$1K-$15K", "date": "2026-10-01"}])
    scan("Watch", insider_trades=[dup])
    scan("Buy")
    out = charting.layers("ABC", demo=False)
    json.dumps(out, allow_nan=False)
    ev = {}
    for e in out["events"]:
        ev.setdefault(e["layer"], []).append(e)
    assert len(ev["holdings"]) == 1                    # no invented date for the undated buy
    cost = next(x for x in out["lines"] if x["kind"] == "cost")
    assert cost["price"] == 11.0
    assert [e["tone"] for e in ev["ratings"]] == ["", "pos"]
    assert len(ev["insiders"]) == 2                    # the same filing seen twice in scans and once live
    assert len(ev["alerts"]) == 1 and len(ev["earnings"]) == 1
    assert any(x["kind"] == "watch" and x["price"] == 15 for x in out["lines"])


def test_demo_rows_stay_off_a_live_chart(offline):
    journal.init_tables()
    investing.init_tables()
    with db.get_conn() as c:
        for demo in (0, 1):
            c.execute("INSERT INTO journal (created_at, ticker, action, entry, stop, status, demo) VALUES (?,?,?,?,?,?,?)",
                      ("2026-10-01T15:00:00+00:00", "ABC", "buy", 10 + demo, 9, "open", demo))
            c.execute("INSERT INTO inv_lots (account, ticker, shares, price, date, demo) VALUES (?,?,?,?,?,?)",
                      ("taxable", "ABC", 1, 20 + demo, "2026-09-01", demo))
    scan("Strong Buy", demo=True)
    scan("Watch")
    live = charting.layers("ABC", demo=False)
    assert sorted((x["kind"], x["price"]) for x in live["lines"]) == [("cost", 20), ("entry", 10), ("stop", 9)]
    ratings = [e["title"] for e in live["events"] if e["layer"] == "ratings"]
    assert len(ratings) == 1 and "Watch" in ratings[0]
    assert len([e for e in charting.layers("ABC", demo=True)["events"] if e["layer"] == "ratings"]) == 2


def test_sold_lots_leave_the_average(offline):
    investing.init_tables()
    with db.get_conn() as c:
        c.execute("INSERT INTO inv_lots (id, account, ticker, shares, price, date) VALUES (1,'taxable','ABC',10,10,'2026-01-05')")
        c.execute("INSERT INTO inv_lots (id, account, ticker, shares, price, date) VALUES (2,'taxable','ABC',10,20,'2026-02-05')")
        c.execute("INSERT INTO inv_sales (lot_id, ticker, shares, price, date, gain) VALUES (1,'ABC',10,15,'2026-03-05',50)")
    out = charting.layers("ABC", demo=False)
    assert [x["price"] for x in out["lines"]] == [20]
    assert [e["kind"] for e in out["events"] if e["layer"] == "holdings"] == ["buy", "buy", "sell"]


def test_timestamps_land_on_the_exchange_day():
    assert charting._day("2026-07-02T01:30:00+00:00") == "2026-07-01"      # 9:30 pm in New York
    assert charting._day("2026-07-02") == "2026-07-02"
    assert charting._day("nonsense") is None and charting._day(None) is None


# --------------------------------------------------------------------- api --
def test_endpoints(monkeypatch, offline):
    c = TestClient(server.app, base_url="http://127.0.0.1")
    assert c.get("/api/chart/$$$").status_code == 400
    monkeypatch.setattr(bars_mod, "_fetch", lambda tk, rng: [])
    dead = c.get("/api/chart/ABC").json()
    assert dead["bars"] is None and dead["reason"]
    assert c.get("/api/chart/ABC/stats").json()["ok"] is False
    b = mk([50 + 10 * math.sin(i / 9) for i in range(400)], spread=0.4)
    monkeypatch.setattr(bars_mod, "_fetch", lambda tk, rng: b)
    d = c.get("/api/chart/abc").json()
    n = len(d["bars"]["t"])
    assert n == 400 and all(len(x) == n for x in [*d["bars"].values(), *d["ind"].values()])
    assert d["ind"]["sma200"][198] is None and d["ind"]["sma200"][199] is not None
    assert c.get("/api/chart/ABC/stats").json()["ok"] is True
    assert c.get("/api/chart/ABC/layers").status_code == 200


def test_missing_spy_only_costs_the_comparison(monkeypatch):
    b = mk([50 + i * 0.1 for i in range(300)], spread=0.4)
    monkeypatch.setattr(bars_mod, "_fetch", lambda tk, rng: [] if tk == "SPY" else b)
    d = charting.chart("ABC", demo=False)
    assert set(d["ind"]["rs"]) == {None} and len(d["read"]["rows"]) == 5


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_chart_js_maths():
    r = subprocess.run(["node", str(Path(__file__).parent / "js" / "chart.test.mjs")], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
