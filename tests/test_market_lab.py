"""Market lab: regime votes and history (no lookahead), rotation graph, move attribution,
the morning brief, compare statistics and the crypto calendar. Offline, temp DB."""
import math
import os
import tempfile
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from stockfinder import cache, db, server
from stockfinder.engine import bars, desk, market_lab as lab
from stockfinder.sources import crypto


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    old = db.DB_PATH
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    monkeypatch.setattr(server, "DEMO_MODE", True)
    monkeypatch.setattr(lab, "_rows", lambda: [])
    cache._mem.clear()
    lab._memos.clear()
    yield
    cache._mem.clear()
    lab._memos.clear()
    db.DB_PATH = old


@pytest.fixture
def client():
    return TestClient(server.app, base_url="http://127.0.0.1")


def weekdays(n, end=date(2026, 12, 18)):
    return [d.isoformat() for d in desk._business_days(end, n)]


def mk(days, closes, spread=0.0):
    return [{"t": d, "o": c, "h": c * (1 + spread), "l": c * (1 - spread), "c": c, "v": 1e6} for d, c in zip(days, closes)]


def path(rets, start=100.0):
    out = [start]
    for r in rets:
        out.append(out[-1] * (1 + r))
    return out


def wave(n, a, k, shift=0.0):
    return [a * math.sin(i * k + shift) for i in range(n)]


# ======================================================= building blocks ==
def test_align_repeats_last_close_then_gives_up():
    d = weekdays(10)
    _, c = lab.align({"SPY": mk(d, range(1, 11)), "X": mk([d[0], d[2]], [5, 7])}, max_gap=2)
    assert c["X"] == [5, 5, 7, 7, 7, None, None, None, None, None]


def test_rolling_helpers_against_hand_values():
    assert lab.rolling_mean([None, 1, 2, 3, None, 4, 6], 2) == [None, None, 1.5, 2.5, None, None, 5.0]
    assert lab.percentile_rank([1, 2, 3, 2, 0], window=3, minimum=3) == [None, None, 100.0, pytest.approx(200 / 3), pytest.approx(100 / 3)]
    assert lab.ols([1, 3, 5], [0, 1, 2]) == (1.0, 2.0)
    assert lab.ols([1, 2, 3], [4, 4, 4]) is None


def test_rolling_corr_and_vol_match_direct_calculation():
    a = path(wave(80, 0.01, 1.3))
    b = path([x * 0.5 + y for x, y in zip(wave(80, 0.01, 1.3), wave(80, 0.004, 2.1))])
    ra = [y / x - 1 for x, y in zip(a, a[1:])][-20:]
    rb = [y / x - 1 for x, y in zip(b, b[1:])][-20:]
    assert lab.rolling_corr(a, b, 20)[-1] == pytest.approx(lab.corr(ra, rb), abs=1e-9)
    m = sum(ra) / 20
    sd = math.sqrt(sum((x - m) ** 2 for x in ra) / 19)
    assert lab.rolling_vol(a, 20)[-1] == pytest.approx(sd * math.sqrt(252) * 100)
    assert lab.rolling_corr(a, [5.0] * 81, 20)[-1] is None         # a flat line has no correlation


# ================================================================ regime ==
def demo_frame():
    return lab.align(bars.many(lab.UNIVERSE, "5y", True))


def test_regime_history_has_no_lookahead():
    dates, cols = demo_frame()
    full, cut = lab.regime_from(dates, cols), len(dates) - 60
    early = lab.regime_from(dates[:cut], {k: v[:cut] for k, v in cols.items()})
    i = full["history"]["dates"].index(dates[cut - 1])
    assert full["history"]["score"][i] == early["score"]
    lab_then = next(s["label"] for s in full["history"]["spells"] if s["from"] <= dates[cut - 1] <= s["to"])
    assert lab_then == early["label"]


def test_trend_votes():
    n = 300
    up = lab.factors({"SPY": [100 * 1.001 ** i for i in range(n)]})[0]
    dn = lab.factors({"SPY": [100 * 0.999 ** i for i in range(n)]})[0]
    assert up["vote"][-1] == 1 and dn["vote"][-1] == -1 and up["vote"][100] is None


def test_composite_is_weighted_and_needs_coverage():
    f = lambda p, v: {"pillar": p, "vote": [v]}
    votes = [f("trend", 1), f("breadth", 1), f("vol", -1), f("credit", 1), f("credit", 0)]
    # (2*1 + 1.5*1 - 1.5 + 1.5*0.5) / 6.5
    assert lab.composite(votes, 1)[0][0] == pytest.approx(100 * 2.75 / 6.5)
    assert lab.composite([f("trend", 1), f("breadth", 1)], 1)[0] == [None]


def test_label_needs_confirmation():
    a, b = "Risk-on", "Mixed"
    assert lab.confirmed([a, b, b, a, b, b, b, b]) == [a, a, a, a, a, a, b, b]
    assert lab.confirmed([None, a, b]) == [None, a, a]


def test_outcomes_use_the_day_after_the_label():
    # SPY only rises on the day after a Risk-on label
    labels, px = [], [100.0]
    for i in range(400):
        on = (i // 10) % 2 == 0
        labels.append("Risk-on" if on else "Risk-off")
        px.append(px[-1] * (1.01 if on else 0.99))
    rows = {r["label"]: r for r in lab.outcomes(labels, px[:400])}
    assert rows["Risk-on"]["up_days"] == 100 and rows["Risk-off"]["up_days"] == 0
    assert rows["Mixed"]["enough"] is False and rows["Mixed"]["ann_return"] is None


def test_regime_says_so_when_inputs_are_missing(monkeypatch):
    monkeypatch.setattr(bars, "many", lambda *a, **k: {})
    r = lab.regime(True)
    assert r["ready"] is False and r["note"]
    dates, cols = weekdays(400), {"SPY": [100 + i for i in range(400)]}
    assert lab.regime_from(dates, cols)["ready"] is False       # only trend and VIX-less pillars


def test_scan_breadth_counts_only_names_with_data():
    rows = [{"tech": {"vs_sma50": x, "vs_sma200": None}} for x in (1, 2, -1, 3, -4)] + [{"tech": None}, {}]
    b = lab.scan_breadth(rows)
    assert b["above50"] == 60 and b["above50_n"] == 5 and b["above200"] is None


# =================================================================== RRG ==
def test_rrg_quadrants_and_no_lookahead():
    n = 160
    spy = [100.0] * n
    lead = [100 * 1.01 ** i * (1.002 ** max(0, i - 120)) for i in range(n)]
    r, m = lab.rs_line(lead, spy)
    assert r[-1] > 100 and lab.quadrant(r[-1], m[-1]) in ("Leading", "Weakening")
    r2, m2 = lab.rs_line(lead[:140], spy[:140])
    assert (r[139], m[139]) == (r2[139], m2[139])
    # a sector that moves exactly with the market sits on the dividing lines
    same = lab.rs_line([50 + i for i in range(n)], [100 + 2 * i for i in range(n)])
    assert same[0][-1] == pytest.approx(100) and same[1][-1] == pytest.approx(100)
    assert [lab.quadrant(*p) for p in ((101, 101), (101, 99), (99, 99), (99, 101))] == ["Leading", "Weakening", "Lagging", "Improving"]


def test_rrg_leaves_out_short_histories():
    dates, cols = demo_frame()
    cols["IBIT"] = [None] * (len(dates) - 50) + cols["IBIT"][-50:]
    g = lab.rrg_from(dates, cols)
    assert g["missing"] == ["IBIT"] and all(len(i["points"]) == len(g["weeks"]) for i in g["items"])


# =========================================================== attribution ==
def test_attribution_recovers_known_betas():
    d = weekdays(141)
    mkt, sec, own = wave(140, 0.01, 1.1), wave(140, 0.006, 2.3, 1), wave(140, 0.002, 0.7, 2)
    mkt[-1], sec[-1], own[-1] = 0.02, 0.01, -0.05          # the move being explained
    spy = path(mkt)
    sector = path([m + s for m, s in zip(mkt, sec)])
    stock = path([1.5 * m + 0.8 * s + o for m, s, o in zip(mkt, sec, own)])
    a = lab.attribute(mk(d, stock), mk(d, spy), mk(d, sector), d[-2])
    assert a["days"] == 1 and a["total"] == pytest.approx(100 * (0.03 + 0.008 - 0.05), abs=0.01)
    assert a["beta"] == pytest.approx(1.5, abs=0.05) and a["beta_sector"] == pytest.approx(0.8, abs=0.08)
    assert a["market"] + a["sector"] + a["specific"] == pytest.approx(a["total"], abs=0.02)
    assert a["specific"] == pytest.approx(-5, abs=0.25) and a["z"] < -5
    assert "own move" in lab.driver(a)


def test_attribution_with_short_history_reports_only_the_move():
    d = weekdays(30)
    a = lab.attribute(mk(d, path(wave(29, .01, 1))), mk(d, path(wave(29, .01, 2))), None, d[-3])
    assert a["total"] is not None and a["market"] is None and a["z"] is None
    assert lab.attribute(mk(d, range(1, 31)), mk(d, range(1, 31)), None, d[-1]) is None      # nothing since then


# ================================================================= brief ==
def et(y, m, d, h):
    return datetime(y, m, d, h, tzinfo=lab.ET).timestamp()


def test_window_start_respects_the_close():
    d = ["2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"]
    assert lab.window_start(d, None) == (2, True)
    assert lab.window_start(d, et(2026, 12, 16, 10)) == (0, True)       # Wed morning: last finished close is Tue
    assert lab.window_start(d, et(2026, 12, 16, 17)) == (1, True)
    assert lab.window_start(d, et(2026, 12, 19, 12)) == (2, False)      # Saturday: nothing traded since


def test_visit_baseline_survives_refreshes():
    t0 = et(2026, 12, 14, 9)
    lab.visit(True, t0)
    assert lab._baseline(db.kv_get(lab._brief_key(True)), t0 + 60) is None         # still the first visit
    t1 = t0 + 24 * 3600
    lab.visit(True, t1)
    lab.visit(True, t1 + 600)
    assert lab._baseline(db.kv_get(lab._brief_key(True)), t1 + 700)["t"] == t0      # a refresh keeps it
    lab.visit(True, t1 + 800, reset=True)
    assert lab._baseline(db.kv_get(lab._brief_key(True)), t1 + 900)["t"] == t1 + 800
    assert db.kv_get(lab._brief_key(False)) is None                                # demo visits stay out of live


def test_levels_crossed():
    d = weekdays(260)
    c = [100.0] * 258 + [95.0, 120.0]
    kinds = {x["kind"] for x in lab.levels_crossed(mk(d, c), d[-2])}
    assert kinds == {"above50", "above200", "high52"}
    assert lab.levels_crossed(mk(d, c), d[-1]) == []


def brief_args(**over):
    d = weekdays(260)
    noise = wave(259, 0.004, 1.7)
    jump = noise[:-1] + [-0.09]
    base = {"base": {"t": et(2026, 12, 17, 18), "regime": "Mixed"}, "now": et(2026, 12, 18, 18),
            "groups": {"AAA": "held", "BBB": "watch", "CCC": "watch"},
            "hist": {"SPY": mk(d, path(noise)), "AAA": mk(d, path(jump), .001), "BBB": mk(d, path(noise), .001), "CCC": mk(d, path(noise), .001)},
            "rows": [{"ticker": "AAA", "rating": "Watch", "score": 50, "news": [
                        {"title": "Old story", "published": "2026-01-02"}, {"title": "AAA cuts <b>guidance</b>", "published": "2026-12-18", "link": "https://x.y"}]},
                     {"ticker": "NEW", "rating": "Buy", "score": 70}],
            "prev_ratings": {"AAA": "Buy", "NEW": "Watch"},
            "regime_now": {"ready": True, "label": "Risk-off", "score": -40, "daily": {}, "factors": []},
            "earnings": [{"ticker": "BBB", "date": "2026-12-22", "when": "AMC"}, {"ticker": "ZZZ", "date": "2026-12-21"}],
            "watch": {}, "weights": {"AAA": 40.0}, "sectors": {}}
    return {**base, **over}


def test_brief_ranks_and_explains():
    b = lab.build_brief(**brief_args())
    kinds = [i["kind"] for i in b["items"]]
    assert b["ready"] and b["fresh"] and kinds[0] == "regime"
    move = next(i for i in b["items"] if i["kind"] == "move")
    assert move["ticker"] == "AAA" and move["parts"]["total"] == pytest.approx(-9, abs=0.05)
    assert move["book_pts"] == pytest.approx(-3.6, abs=0.05)
    assert move["news"]["title"].startswith("AAA cuts")
    assert any("rating Buy to Watch" == t for t in move["tags"])
    assert [i["ticker"] for i in b["items"] if i["kind"] == "event"] == ["BBB"]       # not your name, not in the brief
    sig = [i for i in b["items"] if i["kind"] == "signals"]
    assert {tuple(i["tickers"]) for i in sig} == {("NEW",), ("AAA",)}
    assert not any(i.get("ticker") == "CCC" for i in b["items"])                      # nothing happened there


def test_brief_target_cross_and_no_prices():
    a = brief_args()
    last = a["hist"]["CCC"][-1]["c"]
    prev = a["hist"]["CCC"][-2]["c"]
    b = lab.build_brief(**{**a, "watch": {"CCC": (last + prev) / 2}})
    assert "target" in next(i for i in b["items"] if i.get("ticker") == "CCC")["title"]
    assert lab.build_brief(**{**a, "hist": {}})["ready"] is False


# =============================================================== compare ==
def test_stats_against_hand_values():
    d = ["2025-01-02", "2025-01-03", "2025-01-06", "2025-01-07"]
    s = lab.stats(d, [100, 120, 90, 108], [1, 2, 3, 4])
    assert s["ret"] == 8 and s["cagr"] is None and "sharpe" not in s and "vol" not in s
    assert s["dd"]["pct"] == -25 and s["dd"]["peak"] == d[1] and s["dd"]["recovered"] is None
    assert lab.worst_drawdown(d, [100, 80, 90, 100])["recovery_days"] == 2


def test_long_window_stats():
    days = weekdays(505)
    r = wave(504, 0.01, 1.9)
    r = [x + 0.0005 for x in r]
    s = lab.stats(days, path([2 * x for x in r]), path(r))
    m = sum(2 * x for x in r) / 504
    sd = math.sqrt(sum((2 * x - m) ** 2 for x in r) / 503)
    down = math.sqrt(sum(min(2 * x, 0) ** 2 for x in r) / 504)
    assert s["beta"] == 2 and s["corr_spy"] == 1
    assert s["sharpe"] == pytest.approx(m / sd * math.sqrt(252), abs=0.006)
    assert s["sortino"] == pytest.approx(m / down * math.sqrt(252), abs=0.006)
    yrs = (date.fromisoformat(days[-1]) - date.fromisoformat(days[0])).days / 365.25
    assert s["cagr"] == pytest.approx(((1 + s["ret"] / 100) ** (1 / yrs) - 1) * 100, abs=0.02)


def test_capture():
    up, dn = [0.02] * 10, [-0.01] * 10
    c = lab.capture([x * 1.5 for x in up] + [x * 0.5 for x in dn], up + dn)
    assert c["up"] == 150 and c["down"] == 50
    assert lab.capture([.01] * 5, [.01] * 5)["up"] is None


def test_monthly_marks_the_unfinished_month():
    d = ["2026-01-30", "2026-02-10", "2026-02-27", "2026-03-10"]
    m = lab.monthly(d, [100, 1, 110, 99])
    assert [(x["m"], x["ret"], x["partial"]) for x in m] == [(2, 10, False), (3, -10, True)]
    assert lab.monthly(["2026-01-30", "2026-02-27"], [100, 110])[0]["partial"] is False   # Feb 28 is a Saturday


def test_compare_puts_coins_on_stock_days():
    d = weekdays(80)
    all_days = [(date.fromisoformat(d[0]) + timedelta(days=i)).isoformat()
                for i in range((date.fromisoformat(d[-1]) - date.fromisoformat(d[0])).days + 1)]
    coin = mk(all_days, [100 * 1.001 ** i for i in range(len(all_days))])
    res = lab.compare_from({"SPY": mk(d, path(wave(79, .01, 1))), "BTC-USD": coin}, ["BTC-USD"], "3mo", 21, date(2026, 12, 18))
    assert set(res["dates"]) <= set(d)
    assert res["stats"]["BTC-USD"]["n"] == len(res["dates"]) - 1
    assert "SPY" in res["stats"] and res["tickers"] == ["BTC-USD"]


def test_compare_endpoint(client):
    r = client.get("/api/market/compare?tickers=NVDA,AMD&range=1y&win=63").json()
    assert r["demo"] and r["tickers"] == ["NVDA", "AMD"]
    n = len(r["dates"])
    assert all(len(r[k][t]) == n for k in ("close", "pct", "dd", "vol") for t in r["tickers"])
    assert r["pct"]["NVDA"][0] == 0 and max(r["dd"]["NVDA"]) == 0
    assert len(r["ratios"]["NVDA/AMD"]["ratio"]) == n and "SPY" in r["corr"]["NVDA"]
    for q in ("tickers=", "tickers=NVDA&range=9y", "tickers=NVDA&win=5", "tickers=NVDA&win=x", "tickers=<b>"):
        bad = client.get("/api/market/compare?" + q)
        assert bad.status_code == 400 and bad.json()["error"]


# ======================================================== map and sectors ==
ROWS = [{"ticker": "NVDA", "score": 80, "rating": "Buy", "market_cap": 4e12, "sector": "Technology", "price": 178.4, "day_change_pct": 3.1},
        {"ticker": "AMD", "score": 60, "rating": "Watch", "market_cap": 3e11, "sector": "Technology"},
        {"ticker": "KO", "score": 50, "rating": "Watch", "market_cap": 3e11, "sector": "Consumer Defensive"}]


def test_map_modes(client, monkeypatch):
    monkeypatch.setattr(lab, "_rows", lambda: ROWS)
    sec = client.get("/api/market/map?mode=sectors").json()["items"]
    assert len(sec) == 15 and all(i["m3"] is not None and i["rsi"] is not None for i in sec)
    sig = client.get("/api/market/map?mode=signals").json()["items"]
    assert sig[0]["ticker"] == "NVDA" and sig[0]["sector"] == "Technology" and sig[0]["d1"] == 3.1
    db.add_holding("NVDA", 1, 100)
    db.add_holding("NVDA", 1, 100)
    held = client.get("/api/market/map?mode=holdings").json()["items"]
    assert len(held) == 1 and held[0]["weight"] == 100 and held[0]["pl_pct"] == pytest.approx(78.4)
    assert client.get("/api/market/map?mode=nope").status_code == 400


def test_new_scan_is_visible_at_once(monkeypatch):
    monkeypatch.setattr(lab, "_rows", lambda: ROWS)
    assert len(lab.market_map("signals", True)["items"]) == 3
    monkeypatch.setattr(lab, "_rows", lambda: ROWS[:1])
    assert len(lab.market_map("signals", True)["items"]) == 1


def test_sector_detail_and_peers(client, monkeypatch):
    monkeypatch.setattr(lab, "_rows", lambda: ROWS)
    db.add_holding("AMD", 2, 100)
    db.add_holding("KO", 2, 50)
    d = client.get("/api/market/sector/xlk").json()
    assert {n["ticker"] for n in d["names"]} == {"NVDA", "AMD"} and d["exposure"]["value"] == pytest.approx(337.8)
    assert client.get("/api/market/sector/EVIL").status_code == 400
    p = client.get("/api/market/peers/AMD").json()
    assert p["etf"] == "XLK" and p["peers"] == ["NVDA"]


def test_brief_endpoints(client, monkeypatch):
    monkeypatch.setattr(lab, "_rows", lambda: ROWS)
    db.add_holding("NVDA", 5, 100)
    b = client.get("/api/market/brief").json()
    assert b["ready"] and b["first_visit"] and any(i.get("ticker") == "NVDA" for i in b["items"])
    assert client.post("/api/market/brief/visit", json={"reset": True}).json()["ok"]
    assert client.get("/api/market/brief").json()["first_visit"] is False
    assert client.get("/api/market/regime").json()["ready"]


# ================================================================ crypto ==
def coin_days(n, end=date(2026, 12, 18)):
    return [(end - timedelta(days=n - 1 - i)).isoformat() for i in range(n)]


def test_coin_momentum_counts_calendar_days():
    d = coin_days(400)
    row = lab.coin_row(mk(d, [100 + i for i in range(400)]))
    assert row["d7"] == pytest.approx((499 / 492 - 1) * 100, abs=0.01)
    assert row["d30"] == pytest.approx((499 / 469 - 1) * 100, abs=0.01)


def test_crypto_lab_dominance_and_wrong_coin():
    d, wd = coin_days(500), weekdays(350)
    noise = wave(499, .02, 1.1)
    hist = {"BTC-USD": mk(d, path(noise, 50000)), "ETH-USD": mk(d, path(noise, 2000)), "SOL-USD": mk(d, path(noise, 1.0)),
            "SPY": mk(wd, path(wave(349, .01, 2))), "QQQ": mk(wd, path(wave(349, .01, 2.1)))}
    px = {k: v[-1]["c"] for k, v in hist.items()}
    majors = [{"symbol": s, "name": s, "price": p, "market_cap": c} for s, p, c in
              (("BTC", px["BTC-USD"], 60), ("ETH", px["ETH-USD"], 20), ("USDT", 1, 10), ("SOL", 150.0, 6), ("PEPE", 1, 4))]
    r = lab.crypto_from(hist, majors, [])
    assert r["dominance"]["btc"] == 60 and r["dominance"]["btc_ex"] == pytest.approx(66.7) and r["dominance"]["n"] == 5
    by = {c["symbol"]: c for c in r["coins"]}
    assert by["BTC"]["history"] and not by["SOL"]["history"] and not by["PEPE"]["history"]     # SOL-USD price is off, so it isn't that coin
    link = {l["ticker"]: l for l in r["links"]}
    assert link["ETH-USD"]["c90"] == 1 and link["ETH-USD"]["beta"] == 1
    assert r["ethbtc"]["chg90"] == 0


def test_crypto_lab_without_history():
    r = lab.crypto_from({}, [{"symbol": "BTC", "price": 1, "market_cap": 5}], [])
    assert r["ready"] is False and r["notes"] and r["coins"][0]["history"] is False


def test_coingecko_ath_fields(monkeypatch):
    crypto._cache = type(crypto._cache)(600)
    monkeypatch.setattr(crypto, "get_json", lambda url, **k: [{"symbol": "btc", "name": "Bitcoin", "current_price": 90, "ath": 100,
                                                              "ath_change_percentage": -10.0, "ath_date": "2026-01-02T03:04:05Z", "market_cap": 5}] if "markets" in url else {})
    monkeypatch.setattr(crypto.apewisdom, "trending", lambda *a, **k: [])
    m = crypto.snapshot()["majors"][0]
    assert m["ath"] == 100 and m["ath_change_pct"] == -10 and m["ath_date"] == "2026-01-02"


# ============================================================= demo paths ==
def test_demo_history_agrees_with_the_demo_tiles():
    from stockfinder.engine import ta
    from stockfinder.seed.demo_v2 import PULSE
    for t in PULSE["sectors"][:4]:
        c = bars.closes(bars.demo_bars(t["symbol"], "1y"))
        assert ta.change(c, 1) == pytest.approx(t["day"], abs=0.02) and ta.change(c, 21) == pytest.approx(t["m1"], abs=0.02)
    btc = bars.demo_bars("BTC-USD", "1y")
    assert any(date.fromisoformat(b["t"]).weekday() >= 5 for b in btc)
