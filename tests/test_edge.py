"""Edge lab and trade lab: the maths against hand-worked values, no lookahead,
agreement with the report card, tags, weekly notes and routes. Temp DB, no network."""
import json
import os
import sqlite3
import statistics
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stockfinder import cache, db  # noqa: E402
from stockfinder.engine import edge, journal, market_calendar as mc, report_card as rc, trade_lab as tl  # noqa: E402

UTC = timezone.utc
NOW = datetime(2026, 6, 26, 21, 0, tzinfo=UTC)          # a Friday, after the close


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    old = db.DB_PATH
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    db._latest_memo.clear()
    monkeypatch.setattr(journal, "_now", lambda: NOW)
    monkeypatch.setattr(journal, "_demo_mode", lambda: False)
    edge._data.clear()
    cache.invalidate("demo:edge")
    cache.invalidate("live:edge")
    yield
    db.DB_PATH = old
    db._latest_memo.clear()
    edge._data.clear()


def B(o, h, lo, c, t="2026-01-05"):
    return {"t": t, "o": o, "h": h, "l": lo, "c": c, "v": 1}


def days_from(d, n):
    out = []
    while len(out) < n:
        if mc.is_trading_day(d):
            out.append(d)
        d += timedelta(days=1)
    return out


# ============================================================ statistics ======
def test_rank_corr_and_p_value():
    assert edge.rank_corr([1, 2, 3, 4], [10, 20, 30, 45]) == pytest.approx(1)
    assert edge.rank_corr([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1)
    assert edge.rank_corr([1, 2, 3], [2, 2, 2]) is None
    assert edge.t_pvalue(2.262, 9) == pytest.approx(0.05, abs=0.001)          # textbook table
    assert edge.t_pvalue(12.706, 1) == pytest.approx(0.05, abs=0.001)
    assert edge.t_pvalue(0, 9) == pytest.approx(1)


def test_newey_west_never_flatters():
    xs = [0.1, 0.2, 0.15, 0.3, 0.05, 0.1, 0.25, 0.2]
    plain = statistics.fmean(xs) / (statistics.stdev(xs) / len(xs) ** 0.5)
    assert abs(edge.nw_t(xs, 2)) <= plain * 1.0001
    assert edge.nw_t([1.0, 2.0], 1) is None


def test_multiple_testing_correction():
    # Benjamini-Hochberg at 10%: thresholds .025 .05 .075 .1
    assert edge.bh_survivors({"a": 0.02, "b": 0.045, "c": 0.09, "d": 0.5}, 0.1) == {"a", "b"}
    assert edge.bh_survivors({"a": 0.09, "b": 0.4, "c": None}, 0.1) == set()


def test_partial_corr_removes_a_copy():
    import random
    r = random.Random(1)
    x = [r.random() for _ in range(120)]
    noise = [r.random() for _ in range(120)]
    copy = [a + 0.3 * r.random() for a in x]
    y = [a + 0.3 * b for a, b in zip(x, noise)]
    px, pc = edge.partial_corrs([x, copy], y)
    assert px > 0.5 and abs(pc) < 0.3 and edge.rank_corr(copy, y) > 0.7


def test_small_groups_only_report_their_size():
    s = edge.summ([1.0] * 5, [1, 2, 3, 4, 5])
    assert s["n"] == 5 and s["mean"] is None and s["lo"] is None


# =============================================================== exits ========
def test_stop_wins_when_a_day_touches_both():
    path = [B(100, 101, 99, 100), B(100, 111, 94, 105)]
    assert edge.simulate(path, 100, False, 1, stop=95, target=110) == (1, 95, "stop")


def test_gap_through_stop_fills_at_the_open():
    path = [B(100, 101, 99, 100), B(90, 92, 88, 91)]
    k, px, why = edge.simulate(path, 100, False, 1, stop=95)
    assert (k, px) == (1, 90) and why.startswith("stop")


def test_entry_day_range_before_the_buy_is_ignored():
    path = [B(100, 120, 80, 100), B(100, 101, 99, 100.5)]
    assert edge.simulate(path, 100, False, 1, stop=95, target=110)[2] == "time"
    assert edge.simulate(path, 100, True, 1, stop=95, target=110)[2] == "stop"    # bought at the open: it counts


def test_trailing_stop_uses_yesterdays_high():
    path = [B(100, 100, 100, 100), B(101, 120, 101, 119), B(118, 119, 107, 110)]
    k, px, why = edge.simulate(path, 100, False, 2, trail_pct=10)
    assert k == 2 and px == pytest.approx(108) and why == "trail"


def test_excursion_bounds():
    path = [B(100, 130, 70, 101), B(101, 108, 97, 103), B(104, 150, 50, 102)]
    hi, lo, k = edge.excursion(path, 100, False, 105)      # sold mid-session on the last day
    assert (hi, lo, k) == (108, 97, 1)


# ========================================================= the signal study ===
def test_agrees_with_the_report_card():
    d = edge.load(True, NOW)
    mine = d.select(edge._buy, 10)["calls"]
    theirs = rc._demo_track_calls(NOW, 10, d.cost)["calls"]
    a = sorted((o["ticker"], round(o["net"], 1)) for o in mine)
    b = sorted((c["ticker"], round(c["excess_net_pct"], 1)) for c in theirs)
    assert len(a) == len(b) > 20 and [x[0] for x in a] == [x[0] for x in b]
    assert all(abs(x[1] - y[1]) <= 0.11 for x, y in zip(a, b))


def test_market_state_ignores_the_future():
    ds = days_from(date(2025, 6, 2), 200)
    px = [100 + i * 0.3 + (i % 7) for i in range(200)]
    bars = [B(p, p + 1, p - 1, p, d.isoformat()) for p, d in zip(px, ds)]
    crash = bars[:150] + [B(p / 3, p / 3, p / 3, p / 3, d.isoformat()) for p, d in zip(px[150:], ds[150:])]
    now = datetime(2026, 12, 1, tzinfo=UTC)
    one, two = edge.regimes(edge.Tape(bars, now)), edge.regimes(edge.Tape(crash, now))
    assert all(one[d] == two[d] for d in ds[:150] if d in one)
    assert any(one[d] != two[d] for d in ds[150:] if d in one)


def test_holdout_periods_do_not_touch():
    d = edge.load(True, NOW)
    k, calls, _ = edge.exit_calls(d)
    train, test = edge.split_calls(d, calls, k)
    first = min(calls[i]["e_day"] for i in test)
    assert train and test
    assert all(d.cal.add(calls[i]["e_day"], k) < first for i in train)


def test_study_is_finite_and_hides_small_groups():
    d = edge.load(True, NOW)
    st, ex, ca = edge.study(d), edge.exits(d), edge.explorer(d)
    json.dumps([st, ex, ca], allow_nan=False)
    for dim in st["conditions"]["dims"]:
        for row in dim["rows"]:
            for c in row["cells"].values():
                assert c["mean"] is None or c["n"] >= st["min_n"]
    assert all(c["mfe"] is None or c["mfe"] >= c["mae"] for c in ca["calls"])


def test_empty_history_is_not_an_error():
    d = edge.Data([], {}, NOW, 10, 0.2, lambda ids: {})
    for fn in (edge.study, edge.exits, edge.explorer):
        json.dumps(fn(d), allow_nan=False)


def test_demo_scans_stay_out_of_live_results(monkeypatch):
    with db.get_conn() as c:
        for demo in (1, 0):
            cur = c.execute("INSERT INTO scans (ran_at, kind, summary) VALUES (?,?,?)", ("2026-06-01T15:00:00+00:00", "full", json.dumps({"used_demo": bool(demo)})))
            c.execute("INSERT INTO signals (scan_id, ran_at, ticker, rating, score, price) VALUES (?,?,?,?,?,?)",
                      (cur.lastrowid, "2026-06-01T15:00:00+00:00", "DEMO" if demo else "REAL", "Buy", 80, 10))
    monkeypatch.setattr(rc, "_demo_mode", lambda: False)
    assert {r["ticker"] for r in rc._signal_rows()} == {"REAL"}


# ============================================================== trade lab =====
def plan(tk="ABC", opened=date(2026, 5, 4), entry=100.0, stop=90.0, target=130.0, exit_px=None, closed=None, **kw):
    e = journal.create_entry({"ticker": tk, "action": "buy", "account": "real", "entry": entry, "stop": stop, "target": target,
                              "horizon_days": 30, "thesis": "a written reason for this", "emotion": "calm", "confidence": 3,
                              "checklist": {c["id"]: True for c in journal.checklist_def()}, **kw})
    with db.get_conn() as c:
        c.execute("UPDATE journal SET created_at=? WHERE id=?", (datetime(*opened.timetuple()[:3], 18, tzinfo=UTC).isoformat(), e["id"]))
        if exit_px:
            c.execute("UPDATE journal SET exit_price=?, closed_at=?, status='closed' WHERE id=?",
                      (exit_px, datetime(*closed.timetuple()[:3], 18, tzinfo=UTC).isoformat(), e["id"]))
    return journal.get_entry(e["id"])


def series(start, closes, spread=1.0):
    return [B(c, c + spread, c - spread, c, d.isoformat()) for c, d in zip(closes, days_from(start, len(closes)))]


def test_trade_measured_by_hand():
    ds = days_from(date(2026, 5, 4), 5)
    e = plan(exit_px=110, closed=ds[4])
    bars = series(ds[0], [100, 96, 118, 112, 110] + [115] * 12)
    t = tl.measure(e, lambda _: bars)
    assert t["r"] == 1.0 and t["ret"] == 10.0
    assert t["mfe_r"] == 1.9 and t["mae_r"] == -0.5            # high 119, low 95, risk 10
    assert t["left_r"] == 0.9
    assert t["entry_eff"] == round(19 / 24 * 100) and t["exit_eff"] == round(15 / 24 * 100)


def test_stopped_then_recovered():
    ds = days_from(date(2026, 5, 4), 3)
    e = plan(exit_px=90, closed=ds[2])
    t = tl.measure(e, lambda _: series(ds[0], [100, 95, 90.5] + [96, 101, 131] + [128] * 10))
    assert t["r"] == -1.0 and t["after"]["stopped"] and t["after"]["back_to_entry"] and t["after"]["hit_target"]
    assert t["plan_r"] == -1.0
    assert t["scales"][2.0] == 3.0                             # twice the room: reached the target


def test_short_is_a_mirror_image():
    ds = days_from(date(2026, 5, 4), 3)
    e = plan(action="sell", stop=110.0, target=80.0, exit_px=90, closed=ds[2])
    t = tl.measure(e, lambda _: series(ds[0], [100, 97, 90] + [92] * 12))
    assert t["side"] == "short" and t["r"] == 1.0 and t["ret"] == 10.0 and t["mfe_r"] == 1.0


def test_plain_sells_passes_and_split_prices():
    assert tl.measure(plan(action="pass"), lambda _: []) is None
    assert tl.measure(plan(action="sell", stop=None), lambda _: []) is None
    ds = days_from(date(2026, 5, 4), 3)
    t = tl.measure(plan(exit_px=110, closed=ds[2]), lambda _: series(ds[0], [10] * 15))
    assert t["r"] == 1.0 and t["mfe_r"] is None and t["no_path"]


def fake(r, mistakes=(), plan_r=None, **kw):
    t = {"id": 1, "ticker": "X", "side": "long", "account": "real", "opened": "2026-05-04T18:00:00+00:00", "closed": "2026-05-08T18:00:00+00:00",
         "r": r, "ret": r, "plan_r": plan_r, "mistakes": list(mistakes), "tagged": [], "setups": [], "emotion": "calm", "confidence": 3,
         "plan_followed": None, "checklist": 90, "weekday": 0, "days": 4, "mfe_r": None, "mae_r": None, "after": None, "scales": None,
         "left_r": None, "entry_eff": None, "exit_eff": None, "no_path": None}
    return {**t, **kw}


def test_mistake_cost_and_leak():
    ts = [fake(1.0) for _ in range(6)] + [fake(-1.0, ["chased"]) for _ in range(3)] + [fake(2.0, ["cut_winner"], 3.0) for _ in range(3)]
    rows = {r["id"]: r for r in tl._mistakes(ts)["rows"]}
    base = (6 * 1 + 3 * 2) / 9                                 # exit mistakes don't disqualify an entry
    assert rows["chased"]["cost_r"] == pytest.approx(3 * (-1 - base), abs=0.01)
    assert rows["cut_winner"]["cost_r"] == -3.0
    leak = tl._leak(ts)
    assert leak["found"] and leak["id"] == "chased" and leak["small"] and leak["compared"] == 2
    assert not tl._leak(ts[:8])["found"]                       # two examples aren't a habit


def test_summary_numbers():
    s = tl.summary([fake(r) for r in [2, -1, -1, 2, -1, -1, -1, 2, 2, 1]])
    h = s["head"]
    assert h["expectancy"] == 0.4 and h["win_rate"] == 50 and h["payoff"] == 1.8 and h["loss_streak"] == 3
    assert h["max_dd_r"] == 3.0 and h["profit_factor"] == 1.8 and h["breakeven"] == 36
    assert sum(b["n"] for b in s["hist"]) == 10
    few = tl.summary([fake(2), fake(-1)])["head"]
    assert few["expectancy"] is None and few["win_rate"] is None


def test_summary_of_nothing():
    json.dumps(tl.summary([]), allow_nan=False)


def test_tags_round_trip():
    t = tl.add_tag("setup", "  Gap   fill ")
    e = plan(setup_tags=["breakout", t["id"]])
    assert e["setup_tags"] == ["breakout", "gap_fill"]
    with pytest.raises(journal.JournalError):
        plan(setup_tags=["nope"])
    with pytest.raises(tl.LabError):
        tl.add_tag("setup", "Breakout")
    tl.remove_tag("setup", "gap_fill")
    assert journal.get_entry(e["id"])["setup_tags"] == ["breakout", "gap_fill"]        # old entries keep it
    assert next(x for x in tl.tags()["setup"] if x["id"] == "gap_fill")["hidden"]


def test_old_journal_gains_tag_columns():
    plan()
    con = sqlite3.connect(db.DB_PATH)
    for col in ("setup_tags", "mistake_tags"):
        con.execute(f"ALTER TABLE journal DROP COLUMN {col}")
    con.commit()
    con.close()
    journal.init_tables()
    journal.init_tables()
    e = journal.list_entries()[0]
    assert e["ticker"] == "ABC" and e["setup_tags"] == [] and e["mistake_tags"] == []


def test_weekly_review_and_focus_carries_over():
    wk = date(2026, 6, 15)
    plan(opened=wk, exit_px=80, closed=date(2026, 6, 17))
    w = tl.save_week(wk, {"focus": "smaller size", "grade": 4}, lambda _: [])
    assert w["total_r"] == -2.0 and w["answers"]["grade"] == 4 and w["at_save"]["closed"] == 1
    assert [b["what"] for b in w["breaks"]] == [["Held past the stop"]]
    nxt = tl.week_review(wk + timedelta(days=7), lambda _: [])
    assert nxt["last_focus"]["text"] == "smaller size" and nxt["opened"] == []
    for bad in ({}, {"grade": 9, "focus": "x"}, {"kept_focus": "maybe", "focus": "x"}):
        with pytest.raises(tl.LabError):
            tl.save_week(wk, bad, lambda _: [])
    with pytest.raises(tl.LabError):
        tl.clean_week("2030-01-07")


def test_weekly_notes_from_demo_do_not_show_live(monkeypatch):
    monkeypatch.setattr(journal, "_demo_mode", lambda: True)
    tl.save_week(date(2026, 6, 15), {"focus": "demo"}, lambda _: [])
    monkeypatch.setattr(journal, "_demo_mode", lambda: False)
    assert tl._saved_weeks() == {}


# ================================================================ odds ========
def test_first_touch():
    bars = [B(100, 100, 100, 100), B(100, 104, 97, 102), B(102, 111, 101, 110), B(94, 95, 90, 91)]
    assert tl.first_touch(bars, 0, 10, 5, 3) == ("up", 2)
    assert tl.first_touch(bars, 0, 10, 2, 3) == ("down", 1)
    assert tl.first_touch(bars, 0, 3, 2, 3) == ("both", 1)
    assert tl.first_touch(bars, 0, 50, 50, 3) == ("none", 3)
    assert tl.first_touch(bars, 2, 10, 5, 1) == ("down", 1)       # gapped below


def test_odds_shares_and_checks():
    import random
    r, p, closes = random.Random(3), 100.0, []
    for _ in range(900):
        p *= 1 + r.gauss(0, 0.02)
        closes.append(p)
    bars = series(date(2023, 1, 3), closes, spread=0.5)
    o = tl.odds(bars, 100, 110, 95, 30)
    assert o["rr"] == 2.0 and o["breakeven"] == pytest.approx(33.3)
    assert o["target"] + o["stop"] + o["neither"] == pytest.approx(100, abs=0.2)
    assert o["lo"] <= o["target"] <= o["hi"] and o["independent"] < o["n"] / 10
    assert abs(o["target"] - 33) < 15                           # a random walk sits near break-even
    assert tl.odds(bars[:70], 100, 110, 95, 30)["target"] is None
    with pytest.raises(tl.LabError):
        tl.odds(bars, 100, 110, 105, 30)


# ================================================================ routes ======
def test_routes(monkeypatch):
    from fastapi.testclient import TestClient
    from stockfinder import server
    monkeypatch.setattr(server, "DEMO_MODE", True)
    monkeypatch.setattr(journal, "_demo_mode", lambda: True)
    monkeypatch.setattr(journal, "_now", lambda: datetime.now(UTC))
    c = TestClient(server.app, base_url="http://127.0.0.1:8000")
    t = c.get("/api/edge/trades").json()
    assert t["closed"] >= t["min_trades"] and t["leak"]["found"]
    rep = c.get(f"/api/edge/replay/{t['trades'][-1]['id']}").json()
    assert 0 < rep["at"] < len(rep["bars"]) - 1
    assert c.get("/api/edge/replay/99999").status_code == 404
    assert len(c.get("/api/edge/weeks").json()["weeks"]) > 3
    assert c.get("/api/edge/week/nonsense").status_code == 400
    assert c.post("/api/edge/week/2026-06-15", json={"focus": "x" * 9000}).json()["review"]["answers"]["focus"] == "x" * 500
    assert c.post("/api/edge/tags", json={"kind": "other", "label": "a"}).status_code == 400
    assert c.post("/api/edge/tags", json={"kind": "mistake", "label": "Late night"}).json()["tag"]["id"] == "late_night"
    assert c.delete("/api/edge/tags/mistake/chased").status_code == 400
    assert c.get("/api/edge/odds?ticker=NVDA&entry=100&target=110&stop=95").json()["n"] > 100
    for q in ("ticker=NVDA&entry=nan&target=110&stop=95", "ticker=$$&entry=1&target=2&stop=0.5", "ticker=NVDA&entry=100&target=110&stop=105"):
        r = c.get("/api/edge/odds?" + q)
        assert r.status_code == 400 and r.json()["error"]
    for q in ("hold=0", "hold=abc", "stop_kind=magic", "stop_kind=pct&stop=-1", "target=inf"):
        assert c.get("/api/edge/exit?" + q).status_code == 400


# ------------------------------------------------------ found in review -------
@pytest.mark.parametrize("action,entry,target,exit_px,cut", [
    ("buy", 100.0, 120.0, 108.0, True), ("buy", 100.0, 100.0, 108.0, False), ("buy", 100.0, 95.0, 108.0, False),
    ("sell", 100.0, 80.0, 92.0, True), ("sell", 100.0, 100.0, 92.0, False)])
def test_cut_winner_needs_room_to_the_target(action, entry, target, exit_px, cut):
    side = "long" if action == "buy" else "short"
    t = {"tagged": [], "stop": 90.0, "emotion": "calm", "checklist": 100, "side": side, "late_stop": False, "no_path": False,
         "r": 0.8, "after": {"hit_target": True}, "exit": exit_px, "entry": entry, "target": target}
    assert ("cut_winner" in tl._auto_mistakes(t, {"thesis": "a long enough thesis"}, {})) is cut


def test_plan_that_expires_before_its_first_session():
    ds = days_from(date(2026, 5, 4), 1)
    e = plan(exit_px=110, closed=ds[0], horizon_days=1)
    e["created_at"] = "2026-05-01T23:00:00+00:00"               # Friday evening
    t = tl.measure(e, lambda _: series(ds[0], [110] + [150] * 15))
    assert t["plan_r"] <= 1.0
