"""Screener language, score decomposition, similar setups, buzz and degen maths.

Temp SQLite per test, prices passed in or monkeypatched, no network."""
import os
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stockfinder import db  # noqa: E402
from stockfinder.config import CONFIG  # noqa: E402
from stockfinder.engine import buzzlab, degen, explain, screener, setups  # noqa: E402

CTX = {"held": {"NVDA"}, "watched": {"KO"}, "streaks": {}, "new": None}
W = {"mention_volume": 0.25, "mention_velocity": 0.20, "social_sentiment": 0.25, "news_sentiment": 0.15,
     "price_momentum": 0.15, "smart_money": 0.10}


@pytest.fixture(autouse=True)
def fresh():
    old = db.DB_PATH
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    screener._ctx_memo.clear()
    yield
    db.DB_PATH = old
    screener._ctx_memo.clear()


def row(tk="NVDA", **kw):
    r = {"ticker": tk, "score": 70, "rating": "Buy", "mentions": 30, "prior_mentions": 10, "social_sentiment": 0.4,
         "market_cap": 2e10, "sector": "Technology", "is_degen": False, "price": 100.0,
         "tech": {"rsi": 35, "trend": 3, "trend_label": "Uptrend"}}
    r.update(kw)
    return r


def ok(q, r=None):
    return screener.compile(q).match(r or row(), CTX)


# ========================================================== the language ====
@pytest.mark.parametrize("q,want", [
    ("score > 60", True), ("score > 70", False), ("score >= 70", True), ("rsi < 40 and trend = up", True),
    ("sector in (tech, energy)", True), ("sector in (energy)", False), ("not degen", True), ("degen", False),
    ("market_cap > 10b", True), ("market_cap < 500m", False), ("rsi between 30 and 40", True), ("rsi between 36 and 40", False),
    ("mentions > prior_mentions * 2", True), ("mentions > prior_mentions * 3", False), ("held", True), ("watched", False),
    ("rating >= buy", True), ("rating >= strong_buy", False), ("SCORE > 60 AND NOT DEGEN", True),
])
def test_conditions(q, want):
    assert ok(q) is want


def test_and_binds_tighter_than_or():
    # a or (b and c), so the failing c doesn't matter
    assert ok("score > 60 or rsi < 40 and mentions > 999")
    assert not ok("(score > 60 or rsi < 40) and mentions > 999")
    assert not ok("not score > 60 and rsi < 40")       # (not score > 60) and …
    assert ok("not (score > 60 and mentions > 999)")


def test_missing_numbers_never_match_even_negated():
    r = row(tech=None)
    for q in ("rsi < 40", "rsi >= 40", "not rsi < 40", "not (rsi < 40)", "rsi != 40", "rsi between 0 and 100"):
        assert not ok(q, r), q
    assert screener.compile("rsi < 40").test(r, CTX) is None
    assert ok("rsi is missing", r) and not ok("rsi is missing")
    # the known half can still decide the result
    assert ok("score > 60 or rsi < 40", r)
    assert screener.compile("score > 99 and rsi < 40").test(r, CTX) is False


def test_dividing_by_zero_is_unknown_not_a_crash():
    assert screener.compile("score / prior_mentions > 1").test(row(prior_mentions=0), CTX) is None


def test_bare_old_row_matches_nothing_and_does_not_crash():
    for p in screener.PRESETS:
        assert screener.compile(p["q"]).match({"ticker": "OLD"}, {"held": set(), "watched": set(), "streaks": {}, "new": None}) is False


@pytest.mark.parametrize("q,at", [
    ("score > 60 and trendd = up", "trendd"), ("score > 60 & rsi", "&"), ("score > 60 rsi < 4", "rsi"), ("score > abc", "abc")])
def test_errors_point_at_the_culprit(q, at):
    with pytest.raises(screener.ScreenError) as e:
        screener.compile(q)
    assert e.value.pos == q.index(at)
    assert e.value.msg


@pytest.mark.parametrize("q", ["", "   ", "score >", "(score > 1", "score > 1)", "score", "and", "score > > 1", "sector in ()",
                               "score > 1 and", '"abc', "x" * 5000, "(" * 400 + "score > 1" + ")" * 400, "not " * 500 + "degen",
                               "score > " + "-" * 400 + "1", "__import__('os').system('x')", "rsi.__class__ > 1", "score > 1; degen"])
def test_garbage_is_refused_cleanly(q):
    with pytest.raises(screener.ScreenError):
        screener.compile(q)


def test_every_preset_and_field_compiles():
    for p in screener.PRESETS:
        screener.compile(p["q"])
    for f in screener.catalogue([row()], CTX):
        if f["type"] == "num":
            screener.compile(f"{f['key']} > 1").match(row(), CTX)


def test_run_reports_funnel_near_misses_and_moves():
    rows = [row("A", score=80), row("B", score=50), row("C", score=80, tech=None), row("D", score=10, tech={"rsi": 90})]
    out = screener.run("score > 60 and rsi < 40", rows, CTX, prev=[row("B", score=90), row("A", score=10)])
    assert out["tickers"] == ["A"] and out["total"] == 4
    assert [(f["pass"], f["fail"], f["unknown"]) for f in out["funnel"]] == [(2, 2, 0), (2, 1, 1)]
    assert {n["ticker"]: n["unknown"] for n in out["near"]} == {"B": False, "C": True}
    assert out["entered"] == ["A"] and out["left"] == ["B"]
    assert [(m["key"], m["n"]) for m in out["missing"]] == [("rsi", 1)]


def test_saved_screens_round_trip():
    a = screener.save("Mine", "score > 60")
    with pytest.raises(screener.ScreenError):
        screener.save("mine", "score > 1")              # same name, different case
    with pytest.raises(screener.ScreenError):
        screener.save("Bad", "score >")
    screener.save("Renamed", "score > 65", a["id"])
    assert [(s["name"], s["q"]) for s in screener.saved()] == [("Renamed", "score > 65")]
    assert screener.counts(screener.saved(), [row(), row("B", score=1)], CTX)[0]["count"] == 1
    assert screener.delete(a["id"]) and not screener.delete(a["id"])


# ====================================================== why this score ======
def scored(vals, **kw):
    comps = dict(zip(explain.COMPONENTS, vals))
    total = sum(W[k] for k in comps)
    return row(components=comps, score=round(sum(comps[k] * W[k] for k in comps) / total * 100, 1), **kw)


def test_points_match_hand_values_and_sum_exactly():
    r = scored([0.8, 0.5, 0.7, 0.5, 0.9, 0.5])
    d = explain.decompose(r)
    # weights total 1.10: volume is .8*.25/1.1 = 18.18, momentum .9*.15/1.1 = 12.27
    by = {p["key"]: p for p in d["parts"]}
    assert by["mention_volume"]["points"] == pytest.approx(18.2, abs=0.11)
    assert by["price_momentum"]["points"] == pytest.approx(12.3, abs=0.11)
    assert d["exact"] and round(sum(p["points"] for p in d["parts"]), 1) == r["score"]
    assert round(sum(p["vs_neutral"] for p in d["parts"]), 1) == round(r["score"] - 50, 1)


def test_parts_always_sum_for_many_profiles():
    import random
    rng = random.Random(4)
    for _ in range(300):
        r = scored([round(rng.random(), 3) for _ in range(6)])
        assert round(sum(p["points"] for p in explain.decompose(r)["parts"]), 1) == r["score"]


def test_change_steps_sum_to_the_score_change():
    a, b = scored([0.2, 0.5, 0.5, 0.5, 0.5, 0.5]), scored([0.8, 0.5, 0.4, 0.5, 0.5, 0.5])
    c = explain.change(b, a)
    st = {s["key"]: s["delta"] for s in c["steps"]}
    assert not c["reweighted"] and c["delta"] == round(b["score"] - a["score"], 1)
    assert round(sum(st.values()), 1) == c["delta"]
    assert st["mention_volume"] == pytest.approx(0.6 * .25 / 1.1 * 100, abs=0.11)
    assert st["social_sentiment"] == pytest.approx(-0.1 * .25 / 1.1 * 100, abs=0.11)
    assert st["mention_velocity"] == 0


def test_old_weights_are_recovered_and_shown_as_their_own_step(monkeypatch):
    old = scored([0.9, 0.2, 0.5, 0.5, 0.5, 0.5])
    explain.remember_weights()
    monkeypatch.setitem(CONFIG, "weights", {**W, "mention_volume": 0.05, "mention_velocity": 0.40})
    explain.remember_weights()
    w, exact = explain.weights_for(old)
    assert exact and w["mention_volume"] == 0.25
    new = {**old, "score": round(sum(explain.points(old["components"], CONFIG["weights"]).values()), 1)}
    c = explain.change(new, old)
    st = {s["key"]: s["delta"] for s in c["steps"]}
    assert c["reweighted"] and st["_weights"] == c["delta"] < 0


def test_unexplainable_score_is_flagged_not_forced():
    d = explain.decompose(row(components=dict.fromkeys(explain.COMPONENTS, 0.5), score=90))
    assert d["exact"] is False and d["score"] == 50.0 and d["stored"] == 90


def test_next_rating_routes_reach_the_threshold():
    r = scored([0.5] * 6)
    n = explain.next_rating(r, explain.decompose(r), 100)
    buy = CONFIG["thresholds"]["buy"]
    assert n["next"]["rating"] == "Buy" and n["next"]["gap"] == buy - 50
    for route in n["routes"]:
        if route["possible"]:
            comps = {**r["components"], route["key"]: route["to"] / 100}
            assert sum(explain.points(comps, W).values()) == pytest.approx(buy, abs=0.1)
    top = scored([1.0] * 6)
    assert explain.next_rating(top, explain.decompose(top))["next"] is None


def test_gate_states():
    assert explain.gate(row(rating_capped={"from": "Buy", "to": "Watch", "reason": "x"}))["state"] == "capped"
    assert explain.gate(row())["state"] == "unknown"
    assert explain.gate(row(is_degen=True, quality={"score": 10}))["state"] == "degen"


def test_rows_without_components_explain_nothing():
    assert explain.explain(row()) is None


# ============================================================ history =======
def store(day, tk="NVDA", demo=False, **kw):
    r = scored([0.6, 0.5, 0.6, 0.5, 0.6, 0.5], **{"ticker": tk, **kw})
    sid = db.save_scan("full", {"used_demo": demo}, [r])
    ts = datetime(day.year, day.month, day.day, 15, tzinfo=timezone.utc).isoformat()
    with db.get_conn() as c:
        c.execute("UPDATE signals SET ran_at=? WHERE scan_id=?", (ts, sid))
        c.execute("UPDATE scans SET ran_at=? WHERE id=?", (ts, sid))
    return r


NOW = datetime(2026, 12, 1, 20, tzinfo=timezone.utc)


def test_demo_scans_never_count_as_history():
    store(date(2026, 9, 1), demo=True)
    assert setups.weekly_setups(now=NOW) == []
    assert buzzlab.daily_history(["NVDA"], now=datetime(2026, 9, 5, tzinfo=timezone.utc)) == {}
    r = store(date(2026, 9, 2), price=111.0)
    assert explain.previous_row(r) is None                   # only a demo scan came before
    assert screener.last_scans()[1] == []
    store(date(2026, 9, 3), price=120.0)
    assert screener.last_scans()[1][0]["price"] == 111.0


def test_one_setup_per_ticker_per_week_and_it_is_the_first():
    for d in range(7, 12):                                    # Mon 7 to Fri 11 Sep
        store(date(2026, 9, d), price=100.0 + d)
    store(date(2026, 9, 14), price=200.0)
    got = setups.weekly_setups(now=NOW)
    assert [g["price"] for g in got] == [107.0, 200.0]


def test_malformed_stored_detail_is_skipped():
    store(date(2026, 9, 1))
    with db.get_conn() as c:
        c.execute("UPDATE signals SET detail='{oops'")
    assert setups.weekly_setups(now=NOW) == []


def test_distance_is_weighted_rms():
    a = dict.fromkeys(explain.COMPONENTS, 0.5)
    assert setups.distance(a, a, W) == 0
    b = {**a, "mention_volume": 0.7}
    assert setups.distance(a, b, W) == pytest.approx((0.25 * 0.04 / 1.10) ** 0.5 * 100)
    assert setups.distance(a, {**a, "news_sentiment": None}, W) is None


def test_recent_setups_are_too_young():
    # ten trading days before Tue 1 Dec 2026, over Thanksgiving, is Mon 16 Nov
    at = lambda d: datetime(2026, 11, d, 15, tzinfo=timezone.utc)  # noqa: E731
    assert setups.old_enough(at(16), NOW) and not setups.old_enough(at(17), NOW)


def weekdays(start, n):
    out, d = [], start
    from stockfinder.engine import market_calendar as mc
    while len(out) < n:
        out.append(d)
        d = mc.next_trading_day(d)
    return out


def bars_from(closes, start=date(2026, 6, 1), v=1000):
    return [{"t": d.isoformat(), "o": c, "h": c, "l": c, "c": c, "v": v} for d, c in zip(weekdays(start, len(closes)), closes)]


def test_outcomes_match_hand_values_and_respect_min_n():
    days = weekdays(date(2026, 6, 1), 120)
    stock = bars_from([100.0 * 1.01 ** i for i in range(120)])
    spy = bars_from([500.0] * 120)
    hits = [{"ticker": "AAA", "price": stock[i]["c"], "ran_at": f"{days[i]}T15:00:00+00:00", "score": 60, "distance": 1.0,
             "_dt": datetime.fromisoformat(f"{days[i]}T15:00:00+00:00")} for i in range(0, 65, 5)]
    fn = lambda tk: spy if tk == "SPY" else stock  # noqa: E731
    h = {x["days"]: x for x in setups.outcomes(hits, fn, NOW)["horizons"]}
    assert h[5]["n"] == len(hits) and h[5]["enough"]
    assert h[5]["ret"]["median"] == pytest.approx((1.01 ** 5 - 1) * 100, abs=0.02)
    assert h[5]["excess"]["mean"] == pytest.approx((1.01 ** 5 - 1) * 100, abs=0.02)
    few = {x["days"]: x for x in setups.outcomes(hits[:5], fn, NOW)["horizons"]}
    assert few[5]["n"] == 5 and not few[5]["enough"] and few[5]["ret"] is None and few[5]["excess"] is None


def test_similar_says_why_when_there_is_no_history():
    d = setups.similar(scored([0.5] * 6), [], demo=False, now=NOW, bars_fn=lambda tk: [])
    assert d["ok"] is False and d["reason"] and d["horizons"] == []


def test_demo_history_is_flagged_and_never_stored():
    hist = setups.demo_history([row("NVDA"), row("SPY")])
    assert hist and all(h["demo"] for h in hist)
    with db.get_conn() as c:
        assert c.execute("SELECT COUNT(*) FROM signals").fetchone()[0] == 0


# =============================================================== buzz =======
def hist(shares, prices):
    return [{"day": f"2026-01-{i + 1:02d}", "mentions": 1, "share": s, "price": p} for i, (s, p) in enumerate(zip(shares, prices))]


def test_divergence_kinds():
    loud = [2.0] * 10 + [5.0] * 3
    d = buzzlab.divergence(hist(loud, [100.0] * 13), 40)
    assert d["kind"] == "loud_flat" and d["ratio"] == pytest.approx(5.05 / 2.05, abs=0.01) and d["price_pct"] == 0
    assert buzzlab.divergence(hist(loud, [100.0] * 10 + [110, 120, 130]), 40)["kind"] == "loud_up"
    quiet = [5.0] * 10 + [1.0] * 3
    assert buzzlab.divergence(hist(quiet, [100.0] * 10 + [110, 120, 130]), 40)["kind"] == "quiet_up"
    assert buzzlab.divergence(hist(loud, [None] * 13), 40)["kind"] == "loud"
    assert buzzlab.divergence(hist([1.0] * 6, [1.0] * 6), 40) is None         # too short
    assert buzzlab.divergence(hist([0.0] * 13, [1.0] * 13), 40) is None


def test_absent_days_count_as_silence():
    for d, tks in ((1, "AB"), (2, "A"), (3, "AB")):
        sid = db.save_scan("full", {}, [row(t, mentions=10) for t in tks])
        with db.get_conn() as c:
            c.execute("UPDATE signals SET ran_at=? WHERE scan_id=?", (f"2026-09-0{d}T15:00:00+00:00", sid))
    h = buzzlab.daily_history(["B"], now=datetime(2026, 9, 5, tzinfo=timezone.utc))["B"]
    assert [x["share"] for x in h] == [50.0, 0.0, 50.0]


def test_platform_mix_and_concentration():
    r = row(mentions=20, serious_mentions=5, degen_mentions=10, stocktwits_mentions=5, subs=["wallstreetbets"])
    m = buzzlab.platform_mix(r)
    assert m["total"] == 20 and {p["key"]: p["pct"] for p in m["parts"]} == {"serious": 25.0, "degen": 50.0, "stocktwits": 25.0}
    assert m["effective"] == round(1 / (0.25 ** 2 + 0.5 ** 2 + 0.25 ** 2), 1)
    c = buzzlab.concentration(r)
    assert c["top_pct"] == 100 and c["one_source"]
    two = buzzlab.concentration({**r, "subs": ["a", "b"], "sample_posts": [{"sub": "a"}] * 2})
    assert two["top"] is None and not two["one_source"]                        # two samples prove nothing
    assert buzzlab.platform_mix({})["parts"] == []


def test_dispersion_needs_enough_posts():
    assert buzzlab.dispersion(row(sample_posts=[{"title": "great buy"}] * 3))["sd"] is None
    assert buzzlab.dispersion(row(sample_posts=[{"title": "great buy"}] * 4))["sd"] == 0
    assert buzzlab.dispersion(row(explicit_bull=3, explicit_bear=1))["tag_bull_pct"] == 75


# ============================================================== degen =======
@pytest.mark.parametrize("kw", [
    dict(price=0.4, market_cap=3e7, shares_float=2e7, rel_volume=6, chg_1mo=120, social_sentiment=-0.5, short_pct_float=35, dilution_risk=True),
    dict(price=3.0, market_cap=2e8, shares_float=2e8, rel_volume=1, chg_1mo=-50, social_sentiment=0.1, short_pct_float=20, dilution_risk=False),
    dict(price=None, market_cap=None, shares_float=None, rel_volume=None, chg_1mo=None, social_sentiment=0.0, short_pct_float=None, dilution_risk=False)])
def test_risk_anatomy_adds_up_to_the_risk_score(kw):
    a = buzzlab.risk_anatomy(row(**kw))
    assert a["score"] == degen.risk_score(**kw)["risk_score"]
    assert a["raw"] == a["base"] + sum(p["points"] for p in a["parts"])
    assert len(a["parts"]) + len(a["clear"]) + len(a["unknown"]) == 8


def test_liquidity():
    b = bars_from([10.0] * 20, v=1_000_000)
    b[-1]["v"] = 5_000_000
    q = buzzlab.liquidity(b, 20_000_000)
    assert q["dollar_vol"] == 10_000_000 and q["rotation_last"] == 25.0 and q["rotation_avg"] == 6.0
    assert buzzlab.liquidity(b, None)["rotation_last"] is None
    assert buzzlab.liquidity(b[:5], 1e6) is None


def test_spikes_are_counted_once_and_measured_from_the_spike_close():
    closes = [10.0] * 5 + [14.0, 15.0] + [9.0] * 25
    ev = buzzlab.spike_events(bars_from(closes), 30)
    assert len(ev) == 1
    e = ev[0]
    assert e["gain"] == 40.0 and e["r1"] == pytest.approx(7.1) and e["r5"] == pytest.approx(-35.7)
    assert e["round_trip"] and e["complete"]
    s = buzzlab.fade_stats(ev)
    assert s["n"] == 1 and s["d5"]["down"] == 100 and s["round_trip"] == 100
    fresh_spike = buzzlab.spike_events(bars_from([10.0] * 5 + [14.0]), 30)
    assert fresh_spike[0]["r1"] is None and buzzlab.fade_stats(fresh_spike)["round_trip"] is None
    assert buzzlab.fade_stats([])["d1"]["median"] is None


# ============================================================= routes =======
@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient
    from stockfinder import routes_screen, server
    rows = [scored([0.6] * 6, ticker="NVDA"), scored([0.7] * 6, ticker="GME", is_degen=True), row("BARE")]
    monkeypatch.setattr(routes_screen, "_state", lambda: (rows, False, "t1"))
    from stockfinder.engine import bars
    monkeypatch.setattr(bars, "get", lambda *a, **k: [])
    monkeypatch.setattr(bars, "many", lambda tks, *a, **k: {})
    routes_screen._memo.clear()
    yield TestClient(server.app, base_url="http://127.0.0.1:8000")
    routes_screen._memo.clear()


def test_routes_run_and_validate(client):
    assert client.get("/api/screen/run", params={"q": "score > 0"}).json()["count"] == 3
    bad = client.get("/api/screen/run", params={"q": "nope > 1"}).json()
    assert bad["ok"] is False and bad["error"]["pos"] == 0
    for body in ("[]", "null", "{", '{"name": 5, "q": "score > 1"}', '{"name": "x", "q": ["a"]}', '{"name": "x", "q": "score >"}'):
        r = client.post("/api/screen/saved", content=body, headers={"content-type": "application/json"})
        assert r.status_code == 400 and r.json()["error"], body
    got = client.post("/api/screen/saved", json={"name": "Mine", "q": "score > 1"}).json()["screen"]
    assert client.get("/api/screen/saved").json()["saved"][0]["count"] == 3
    assert client.delete(f"/api/screen/saved/{got['id']}").json()["ok"]
    assert client.delete(f"/api/screen/saved/{got['id']}").status_code == 404


def test_routes_degrade_with_no_history_or_prices(client):
    e = client.get("/api/screen/explain/nvda").json()
    assert e["ok"] and e["change"] is None and e["demo"] is False
    assert client.get("/api/screen/explain/BARE").json()["ok"] is False
    assert client.get("/api/screen/explain/ZZZZ").json()["ok"] is False
    assert client.get("/api/screen/explain/<script>").status_code in (400, 404)
    s = client.get("/api/screen/similar/NVDA").json()
    assert s["ok"] is False and s["reason"]
    b = client.get("/api/screen/buzz").json()
    assert b["items"] and all(i["div"] is None for i in b["items"])
    g = client.get("/api/screen/degen").json()
    assert g["items"]["GME"]["liquidity"] is None and g["pooled"]["30"]["n"] == 0
    assert client.get("/api/screen/fields").json()["fields"]
