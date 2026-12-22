"""Portfolio maths checked against small hand-worked examples, plus the flows,
rules, snapshots and demo separation around it. Offline, temp DB."""
import json
import math
import os
import sys
import tempfile
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stockfinder import db, server  # noqa: E402
from stockfinder.engine import bars, book, book_plan, brokerage, investing, risk  # noqa: E402

START = date(2024, 1, 1)


def days(n):
    out, d = [], START
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def mk(rets, p0=100.0, v=1e6, skip=0):
    ds, px, out = days(len(rets) + 1), p0, []
    for i, d in enumerate(ds):
        if i:
            px *= 1 + rets[i - 1]
        if i >= skip:
            out.append({"t": d, "o": px, "h": px * 1.01, "l": px * .99, "c": px, "v": v})
    return out


N = 260
M = [0.01 if i % 2 else -0.008 for i in range(N)]                      # the market
IDIO = [0.01 if (i // 2) % 2 else -0.01 for i in range(N)]             # unrelated to it


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    old = db.DB_PATH
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    brokerage.init_tables()
    investing.init_tables()
    book.clear()
    monkeypatch.setattr(server, "DEMO_MODE", False)
    monkeypatch.setattr(risk, "_rows_by_ticker", lambda: {})
    monkeypatch.setattr(risk, "sectors_for", lambda tks, *a, **k: {t: "Technology" for t in tks})
    monkeypatch.setattr(risk, "daily_bars", lambda *a, **k: [])
    data = {"SPY": mk(M), "AAA": mk([2 * r for r in M]), "BBB": mk(IDIO, 50), "NEW": mk(M, skip=N - 20)}
    monkeypatch.setattr(bars, "get", lambda tk, rng="1y", demo=None: bars.demo_bars(tk, rng) if demo else data.get(tk, []))
    monkeypatch.setattr(server, "_qfn", lambda: lambda t: {"price": data[t][-1]["c"], "day_change_pct": 1.0} if t in data else None)
    yield data
    db.DB_PATH = old
    book.clear()


# ================================================================ maths ====
def test_covariance_and_contributions_by_hand():
    c = book.covariance([[1.0, 2.0, 3.0], [2.0, 6.0, 4.0]])
    assert c == [[1.0, 1.0], [1.0, 4.0]]
    # x = (2, 1): cov@x = (3, 6), variance = 12, contributions 6/sqrt12 each
    s, parts = book.decompose([2.0, 1.0], c)
    assert s == pytest.approx(math.sqrt(12))
    assert parts == pytest.approx([6 / math.sqrt(12)] * 2)
    assert sum(parts) == pytest.approx(s)


def test_hedge_has_negative_contribution_and_flat_book_is_safe():
    s, parts = book.decompose([1.0, 1.0], [[4.0, -1.0], [-1.0, 0.5]])
    assert parts[1] < 0 and sum(parts) == pytest.approx(s) == pytest.approx(math.sqrt(2.5))
    assert book.decompose([1.0], [[0.0]]) == (0.0, [0.0])


def test_beta_and_alpha_recover_a_known_line():
    rm = [0.01, -0.02, 0.015, 0.0, -0.005] * 6
    ba = book.beta_alpha([0.0002 + 1.5 * m for m in rm], rm)
    assert ba["beta"] == pytest.approx(1.5)
    assert ba["alpha"] == pytest.approx(0.0002 * 252)
    assert ba["r2"] == pytest.approx(1)
    assert book.beta_alpha([0.01] * 30, [0.01] * 30) is None


def test_var_and_cvar_by_hand():
    pnl = [float(x) for x in range(-10, 91)]              # 101 values: 5th percentile is the 6th smallest
    v, c = book.var_cvar(pnl)
    assert v == pytest.approx(5) and c == pytest.approx(7.5)       # mean of 10..5
    assert book.var_cvar([1.0, 2.0, 3.0]) == (0.0, 0.0)


def test_normal_constants():
    assert 0.5 * (1 + math.erf(book.Z95 / math.sqrt(2))) == pytest.approx(0.95)
    assert math.exp(-book.Z95 ** 2 / 2) / math.sqrt(2 * math.pi) / 0.05 == pytest.approx(book.ES95)


def test_clusters():
    corr = [[1, .1, .9], [.1, 1, .2], [.9, .2, 1]]
    order, groups = book.cluster(corr)
    assert sorted(map(sorted, groups)) == [[0, 2], [1]]
    assert abs(order.index(0) - order.index(2)) == 1
    assert book.cluster([[1.0]]) == ([0], [[0]])


# ================================================================= risk ====
def test_risk_report_adds_up():
    db.add_holding("AAA", 10, 100)
    db.add_holding("BBB", 30, 50)
    r = book.risk_report()
    assert sum(x["risk"] for x in r["rows"]) == pytest.approx(100, abs=.05)
    assert sum(x["points"] for x in r["rows"]) == pytest.approx(r["vol"], abs=.1)
    w = {x["ticker"]: x["weight"] / 100 for x in r["rows"]}
    assert r["hhi"] == pytest.approx(sum(v * v for v in w.values()), abs=.001)
    assert r["beta"] == pytest.approx(2 * w["AAA"], abs=.05)       # BBB doesn't follow the market
    assert r["invested"] == risk.exposure()["invested"]            # same total as the Exposure panel


def test_identical_holdings_are_one_bet(fresh):
    fresh["CCC"] = fresh["AAA"]
    db.add_holding("AAA", 10, 100)
    db.add_holding("CCC", 10, 100)
    r = book.risk_report()
    assert r["eff_bets"] == 1.0 and r["eff_n"] == 2.0
    assert r["corr"]["clusters"] and r["avg_corr"] == 1.0


def test_new_listing_is_named_not_treated_as_safe():
    db.add_holding("AAA", 10, 100)
    db.add_holding("NEW", 10, 100)
    db.add_holding("GONE", 1, 10)
    r = book.risk_report()
    assert set(r["excluded"]) == {"NEW", "GONE"} and r["n"] >= 250
    assert 0 < r["coverage"] < 100


def test_liquidity_days():
    db.add_holding("BBB", 1000, 50)
    # 1,000 shares / (10% of 1M) = 0.01 days
    assert book.risk_report()["liquidity"][0]["days"] == pytest.approx(0.01)


# ========================================================== performance ====
def test_backcast_totals_and_contributions(fresh):
    db.add_holding("AAA", 10, 100)
    db.add_holding("BBB", 20, 50)
    p = book.performance("6m")
    a, b = fresh["AAA"], fresh["BBB"]
    v0, v1 = (10 * a[i]["c"] + 20 * b[i]["c"] for i in (-127, -1))
    assert p["stats"]["ret"] == pytest.approx((v1 / v0 - 1) * 100, abs=.01)
    assert sum(c["points"] for c in p["contribution"]) == pytest.approx(p["stats"]["ret"], abs=.03)
    assert sum(c["dollars"] for c in p["contribution"]) == pytest.approx(v1 - v0, abs=.03)
    assert len(p["dates"]) == 127 and min(p["drawdown"]) == p["stats"]["max_dd"]


def test_spy_itself_has_beta_one_and_no_alpha():
    db.add_holding("SPY", 5, 90)
    s = book.performance("1y")["stats"]
    assert s["beta"] == 1.0 and abs(s["alpha"]) < .01 and s["up_capture"] == s["down_capture"] == 100


def test_sharpe_margin_matches_the_daily_formula():
    db.add_holding("AAA", 10, 100)
    s = book.performance("1y")["stats"]
    daily = s["sharpe"] / math.sqrt(252)                            # Lo (2002): sqrt((1 + S^2/2) / n), then annualised
    assert s["sharpe_se"] == pytest.approx(math.sqrt((1 + daily ** 2 / 2) / 252) * math.sqrt(252), abs=.01)


def test_short_history_left_out_of_window():
    db.add_holding("AAA", 1, 100)
    db.add_holding("NEW", 1, 100)
    assert book.performance("1y")["left_out"] == ["NEW"]


# =============================================================== stress ====
def test_window_return():
    b = [{"t": "2024-07-15", "c": 100.0}, {"t": "2024-07-16", "c": 110.0}, {"t": "2024-08-05", "c": 99.0}]
    assert book.window_return(b, "2024-07-16", "2024-08-05") == pytest.approx(-.1)
    assert book.window_return(b, "2020-02-19", "2020-03-23") is None
    assert book.window_return(b[:1], "2024-07-16", "2024-08-05") is None


def test_episode_uses_real_prices_where_they_exist():
    db.add_holding("AAA", 10, 100)
    eps = {e["id"]: e for e in book.stress()["episodes"]}
    assert eps["aug2024"]["rows"][0]["how"] == "actual"
    assert eps["covid"]["rows"][0]["how"] == "beta"
    assert eps["covid"]["rows"][0]["ret"] == pytest.approx(-67.8, abs=.2)     # beta 2 x -33.9%
    assert eps["gfc"]["rows"][0]["ret"] == -100                               # 2 x -56.8% stops at zero


def test_custom_shock_adds_layers():
    db.add_holding("AAA", 10, 100)
    v = book.load()["invested"]
    r = book.shock(-10, "Technology", -5, "AAA", -7)
    assert r["dollars"] == pytest.approx(-v * .32, rel=.005)


# =============================================================== trades ====
def test_whatif_add_trim_replace():
    db.add_holding("AAA", 10, 100)
    db.add_holding("BBB", 20, 50)
    inv = book.load()["invested"]
    a = book.whatif("add", "bbb", dollars=1000)
    assert a["after"]["invested"] == pytest.approx(inv + 1000, abs=.1) and a["after"]["vol"] < a["before"]["vol"]
    t = book.whatif("trim", "AAA", shares=4)
    assert t["after"]["weights"]["AAA"] < t["before"]["weights"]["AAA"]
    s = book.whatif("replace", "AAA", other="BBB")
    assert s["after"]["invested"] == pytest.approx(inv, abs=.1) and s["after"]["weights"]["AAA"] == 0
    assert len(db.list_holdings()) == 2                             # nothing saved


def test_whatif_spends_known_cash(monkeypatch):
    monkeypatch.setattr(risk, "_linked_cash", lambda: 500.0)
    db.add_holding("AAA", 10, 100)
    r = book.whatif("add", "BBB", dollars=400)
    assert r["after"]["cash"] == pytest.approx(100) and r["after"]["account"] == r["before"]["account"]


@pytest.mark.parametrize("kw", [dict(action="buy", ticker="AAA", dollars=1), dict(action="add", ticker="AAA"),
                                dict(action="add", ticker="NOPE", dollars=5), dict(action="trim", ticker="BBB", dollars=5),
                                dict(action="trim", ticker="AAA", dollars=1e9), dict(action="replace", ticker="AAA", other="AAA")])
def test_whatif_rejects(kw):
    db.add_holding("AAA", 1, 100)
    with pytest.raises(book.BookError):
        book.whatif(**kw)


def test_diversifiers_rank_unrelated_name_first(fresh):
    db.add_holding("AAA", 10, 100)
    fresh["CCC"] = mk([3 * r for r in M])
    for t in ("CCC", "BBB", "NEW"):
        db.add_watch(t)
    d = book.diversifiers(10)
    assert [r["ticker"] for r in d["rows"]] == ["BBB", "CCC"] and d["skipped"] == ["NEW"]
    assert d["rows"][0]["change"] < 0 < d["rows"][1]["change"]
    assert book.diversifiers(10)["rows"][0]["change"] == d["rows"][0]["change"]


# ================================================================ rules ====
H = {"id": 1, "ticker": "X", "price": 110.0, "cost_basis": 100.0, "shares": 10.0, "peak_price": 120.0,
     "take_profit_pct": 30.0, "stop_loss_pct": -10.0, "trailing_stop_pct": None}


def test_ladder_levels():
    lad = book.ladder(H)                                            # default trail 15%: 120 x .85 = 102
    lv = {x["kind"]: x for x in lad["levels"]}
    assert lv["stop"]["price"] == 90 and lv["trail"]["price"] == pytest.approx(102) and lv["target"]["price"] == 130
    assert lad["active"] == "trail" and lad["open_risk"] == pytest.approx(80)
    assert lad["r_now"] == 1 and lv["target"]["r"] == 3 and lv["stop"]["r"] == -1 and lv["target"]["pnl"] == 300


def test_past_stop_carries_no_open_risk():
    lad = book.ladder({**H, "price": 85.0})
    assert lad["past_stop"] and lad["open_risk"] == 0
    assert book.ladder({**H, "cost_basis": 0})["r_now"] is None


def test_bulk_rules_preview_then_apply():
    a = db.add_holding("AAA", 10, 1e6)                              # deep under cost
    b = db.add_holding("BBB", 10, 10)                               # well above cost
    c = db.add_holding("AAA", 1, 100, stop_loss_pct=-5)
    p = book.preview_rules("pct", 10)
    ch = {x["id"]: x for x in p["changes"]}
    assert set(ch) == {b} and [s["ticker"] for s in p["skipped"]] == ["AAA"]      # -99.99% is out of range
    assert "trailing_stop_pct" in ch[b]["set"]
    assert ch[b]["after"]["price"] == pytest.approx(ch[b]["price"] * .9, rel=.001)
    assert all(h["trailing_stop_pct"] is None for h in db.list_holdings())
    assert book.apply_rules(p["changes"]) == 1
    rows = {h["id"]: h for h in db.list_holdings()}
    assert rows[b]["trailing_stop_pct"] == ch[b]["set"]["trailing_stop_pct"]
    assert rows[a]["stop_loss_pct"] is None and rows[c]["stop_loss_pct"] == -5


def test_apply_is_all_or_nothing():
    a = db.add_holding("AAA", 10, 100)
    good = {"id": a, "set": {"stop_loss_pct": -8}}
    for bad in ({"id": 999, "set": {"stop_loss_pct": -8}}, {"id": a, "set": {"shares": 5}}, {"id": a, "set": {"stop_loss_pct": 40}}, {"id": [a], "set": {"stop_loss_pct": -8}}, 7):
        with pytest.raises(book.BookError):
            book.apply_rules([good, bad])
    assert db.list_holdings()[0]["stop_loss_pct"] is None


# ============================================================ snapshots ====
def test_flow_estimates():
    f = book.estimate_flow
    base = {"A": [10, 1000, 110]}
    assert f(base, {"A": [10, 1000, 120]}) == 0
    assert f(base, {"A": [15, 1590, 120]}) == 590                   # bought 5 at 118
    assert f(base, {"A": [4, 400, 120]}) == -720                    # sold 6 at today's price
    assert f(base, {"A": [20, 1000, 56]}) == 0                      # 2-for-1 split
    assert f(base, {"A": [1, 1000, 1080]}) == 0                     # reverse split
    assert f(base, {**base, "B": [10, 200, 90]}) == 900             # old position typed in later
    assert f(base, {}) == -1100


def test_time_weighted_ignores_deposits():
    rows = [{"value": 100, "flow": 0}, {"value": 210, "flow": 100}, {"value": 105, "flow": -105}, {"value": 0, "flow": -105},
            {"value": 50, "flow": 50}]
    assert book.time_weighted(rows) == pytest.approx([1, 1.05, 1.05, 1.05, 1.05])


def test_snapshot_days_and_finality():
    db.add_holding("AAA", 10, 100)
    noon, night = datetime(2026, 12, 21, 12), datetime(2026, 12, 21, 17)
    assert book.snapshot(noon) and book.snapshot(noon)              # intraday value is replaced
    assert book.snapshot(night) and not book.snapshot(night)        # the close is kept
    assert book.snapshot(datetime(2026, 12, 21, 7)) is False        # Friday can't be added after Monday
    with db.get_conn() as c:
        rows = c.execute("SELECT day, final, flow, positions FROM book_snapshots").fetchall()
    assert [(r["day"], r["final"], r["flow"]) for r in rows] == [("2026-12-21", 1, 0)]
    assert json.loads(rows[0]["positions"])["AAA"][0] == 10


def test_weekend_belongs_to_friday():
    assert book._snap_day(datetime(2026, 12, 20, 12)) == (date(2026, 12, 18), True)


def test_no_snapshot_in_demo_or_offline(monkeypatch):
    db.add_holding("AAA", 10, 100)
    assert book.snapshot(datetime(2026, 12, 21, 17), quote_fn=lambda t: None) is False
    monkeypatch.setattr(server, "DEMO_MODE", True)
    book.tick()
    assert book.snapshot() is False
    monkeypatch.setattr(server, "DEMO_MODE", False)
    assert book.actual_curve(False)["days"] == 0


def test_curve_appears_after_five_days():
    db.add_holding("AAA", 10, 100)
    for d in (14, 15, 16, 17):
        book.snapshot(datetime(2026, 12, d, 17))
    assert "dates" not in book.actual_curve(False)
    db.add_holding("BBB", 5, 1)
    book.snapshot(datetime(2026, 12, 18, 17))
    c = book.actual_curve(False)
    assert len(c["dates"]) == 5 and c["ret"] == 0 and c["net_flow"] > 0


# ================================================================= demo ====
def test_sample_book_is_demo_only_and_never_saved(monkeypatch):
    assert book.holdings()["empty"]
    monkeypatch.setattr(server, "DEMO_MODE", True)
    book.clear()
    d = book.holdings()
    assert d["sample"] and len(d["rows"]) > 5
    for f in (book.performance, book.risk_report, book.stress, book.diversifiers, book.preview_rules):
        assert f()["sample"]
    assert db.list_holdings() == []
    with pytest.raises(book.BookError):
        book.apply_rules(book.preview_rules()["changes"])
    db.add_holding("KO", 3, 60)
    assert not book.holdings()["sample"]


# ============================================================ long-term ====
def test_simulation_matches_formula_without_volatility():
    r = book_plan.simulate(1000, 100, 10, growth=6, vol=0, fee=1, inflation=2, real=True, goal=1, paths=3)
    g = (1.06 * .99) ** (1 / 12)
    fv = 1000 * g ** 120 + 100 * (g ** 120 - 1) / (g - 1)
    assert r["fan"]["p50"][-1] == pytest.approx(fv / 1.02 ** 10, rel=1e-6)
    assert r["goal"]["prob"] == 100 and r["fan"]["p5"] == r["fan"]["p95"]


def test_simulation_is_seeded_ordered_and_solves_contribution():
    a = book_plan.simulate(1e4, 200, 15, goal=2e5, paths=400)
    assert a == book_plan.simulate(1e4, 200, 15, goal=2e5, paths=400)
    f = a["fan"]
    assert all(x <= y <= z for x, y, z in zip(f["p5"], f["p50"], f["p95"]))
    b = book_plan.simulate(1e4, a["goal"]["monthly_80"], 15, goal=2e5, paths=400)
    assert b["goal"]["prob"] == pytest.approx(80, abs=1)


def test_median_lump_sum_grows_at_the_stated_rate():
    r = book_plan.simulate(1000, 0, 20, growth=7, vol=16, paths=3000)
    assert r["fan"]["p50"][-1] == pytest.approx(1000 * 1.07 ** 20, rel=.08)


def test_fee_drag():
    r = book_plan.fee_drag(1000, 0, 10, 5, 0, 1)
    assert r["a"][-1] == pytest.approx(1000 * 1.05 ** 10, abs=.01)
    assert r["gap"] == pytest.approx(1000 * 1.05 ** 10 * (1 - .99 ** 10), abs=.02)


def test_harvest_flags_wash_sales_and_skips_iras(monkeypatch):
    today = date.today()
    monkeypatch.setattr(investing, "_today", lambda: today)
    ago = lambda n: (today - timedelta(days=n)).isoformat()                     # noqa: E731
    qf = lambda t: {"price": 80.0}                                              # noqa: E731
    investing.add_lot("taxable", "VTI", 10, 100, ago(500))
    investing.add_lot("roth_ira", "VTI", 1, 79, ago(5))
    investing.add_lot("roth_ira", "BND", 10, 100, ago(100))
    investing.add_lot("taxable", "KO", 10, 100, ago(10))
    r = book_plan.harvest(24, 15, qf)
    by = {x["ticker"]: x for x in r["rows"]}
    assert set(by) == {"VTI", "KO"} and r["sheltered"] == 1
    assert by["VTI"]["flags"] and by["VTI"]["term"] == "long" and by["VTI"]["value"] == 30
    assert not by["KO"]["flags"] and by["KO"]["value"] == 48        # selling the only lot leaves no replacement
    assert r["clear_loss"] == -200


# =============================================================== routes ====
def test_routes_validate_input():
    c = TestClient(server.app, base_url="http://127.0.0.1")
    db.add_holding("AAA", 10, 100)
    for u in ("holdings", "exposure", "performance", "risk?look=126", "stress", "shock?spy=-10", "diversifiers",
              "rules/preview", "fees?start=100", "harvest", "projection?start=100&years=3", "whatif?ticker=AAA&dollars=10"):
        assert c.get("/api/book/" + u).status_code == 200, u
    for u in ("performance?range=9y", "risk?look=5", "risk?look=nan", "shock?spy=abc", "whatif?ticker=<b>&dollars=1", "whatif?ticker=AAA&dollars=-5",
              "diversifiers?weight=90", "rules/preview?amount=0", "projection", "projection?start=1&years=500", "fees?start=1&fee_a=50"):
        r = c.get("/api/book/" + u)
        assert r.status_code == 400 and r.json()["error"], u
    assert c.post("/api/book/rules/apply", content="junk").status_code == 400


def test_day_change_is_measured_from_yesterdays_value(tmp_path, monkeypatch):
    from stockfinder import db
    from stockfinder.engine import portfolio
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    db.init_db()
    db.add_holding("AAA", 10, 50)
    t = portfolio.value_portfolio(lambda _t: {"price": 110.0, "day_change_pct": 10.0})["totals"]
    assert t["day_change_val"] == 100.0        # $1,000 yesterday, $1,100 now
    assert t["day_change_pct"] == 10.0


def test_diversifiers_follow_the_mix(fresh):
    db.add_holding("AAA", 100, 100)
    hid = db.add_holding("BBB", 100, 100)
    db.add_watch("CCC")
    fresh["CCC"] = mk([3 * r for r in M])
    before = book.diversifiers(10)["rows"][0]["vol_after"]
    with db.get_conn() as c:
        c.execute("UPDATE holdings SET shares=1 WHERE id=?", (hid,))
    assert book.diversifiers(10)["rows"][0]["vol_after"] != before
