"""Alert rules (edge detection, firing, backtest), the alert inbox and the
watchlist desk. Temp DB, hand-made bars, no network."""
import os
import sqlite3
import sys
import tempfile
import threading
from datetime import date, datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stockfinder import db, integrations, server  # noqa: E402
from stockfinder.engine import alerts, bars, rules, watchdesk  # noqa: E402
from stockfinder.sources import market  # noqa: E402

NOW = datetime(2026, 12, 16, 16, 0, tzinfo=timezone.utc)      # a Wednesday, 11:00 in New York


def mk(closes, end=date(2026, 12, 16), vol=1000.0, highs=None):
    """Weekday bars ending on `end`; open = previous close, high/low hug the close."""
    days, d = [], end
    while len(days) < len(closes):
        if d.weekday() < 5:
            days.append(d.isoformat())
        d -= timedelta(days=1)
    days.reverse()
    return [{"t": t, "o": closes[i - 1] if i else c, "h": highs[i] if highs else c, "l": c, "c": float(c), "v": vol}
            for i, (t, c) in enumerate(zip(days, closes))]


class World:
    """Fake market: bars per ticker; the quote is the last close."""
    def __init__(self):
        self.bars = {"SPY": mk([100.0] * 300)}

    def get(self, tk, rng="1y", demo=None):
        return self.bars.get(tk.upper(), [])

    def quote(self, tk, use_cache=True):
        b = self.get(tk)
        return {"ticker": tk, "price": b[-1]["c"], "day_change_pct": (b[-1]["c"] / b[-2]["c"] - 1) * 100} if len(b) > 1 else None


@pytest.fixture(autouse=True)
def world(monkeypatch):
    old = db.DB_PATH
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    w = World()
    monkeypatch.setattr(server, "DEMO_MODE", False)
    monkeypatch.setattr(bars, "get", w.get)
    monkeypatch.setattr(market, "quote", w.quote)
    monkeypatch.setattr(rules, "_today_et", lambda: date(2026, 12, 16))
    monkeypatch.setattr(rules, "_earnings_map", lambda r: None)
    monkeypatch.setattr(rules, "_now", lambda: NOW)
    w.sent = []
    monkeypatch.setattr(integrations, "notify", lambda *a, **k: w.sent.append(a) or {})
    yield w
    db.DB_PATH = old


def rule(conds, scope="ticker", val="AAA", **kw):
    return rules.create({"scope": scope, "scope_value": val, "conds": conds, **kw})


def scan(rows, demo=False, at=None):
    sid = db.save_scan("full", {"used_demo": demo}, rows)
    if at:
        with db.get_conn() as c:
            c.execute("UPDATE scans SET ran_at=? WHERE id=?", (at.isoformat(), sid))
    db._latest_memo.clear()
    return sid


CROSS = [{"type": "price_cross", "dir": "above", "level": 100}]


def tape_of(closes, **kw):
    return rules.Tape(mk(closes, **kw), mk([100.0] * len(closes)))


def ev(cond, closes, mem=None, i=None, **facts):
    """One condition on hand-made closes."""
    c = rules.clean_cond(cond)
    t = tape_of(closes)
    return rules.CONDS[c["type"]].fn(c, rules.Facts("AAA", t, len(closes) - 1 if i is None else i, **facts), {} if mem is None else mem)


# ================================================================ crossing ==
def test_cross_fires_once_on_the_transition_and_survives_restart(world):
    rule(CROSS, cooldown_h=0)
    at = NOW
    fired = []
    for px in (105, 95, 97, 101, 102, 103):
        world.bars["AAA"] = mk([90.0, px])
        fired.append(len(rules.check(False, at)))         # each check reloads all state from the DB
        at += timedelta(minutes=5)
    # 105 is the first look (already above: not a crossing); only 97 -> 101 counts
    assert fired == [0, 0, 0, 1, 0, 0]
    a = db.list_alerts()
    assert len(a) == 1 and "101.00" in a[0]["message"] and a[0]["price"] == 101


def test_missing_data_is_never_a_transition(world):
    rule(CROSS, cooldown_h=0)
    seq = [mk([90.0, 95]), [], [], mk([90.0, 96]), [], mk([90.0, 104])]
    out = []
    for i, b in enumerate(seq):
        world.bars["AAA"] = b
        out.append(len(rules.check(False, NOW + timedelta(minutes=5 * i))))
    assert out == [0, 0, 0, 0, 0, 1]                       # a real 96 -> 104 cross still counts across the gap


def test_touching_the_level_keeps_the_previous_side():
    mem = {}
    seen = [ev(CROSS[0], [90, px], mem)[0] for px in (99, 100, 99, 100, 101)]
    assert seen == [False, False, False, False, True]
    mem = {}
    assert [ev(CROSS[0], [90, px], mem)[0] for px in (101, 100, 101)] == [False, False, False]


def test_old_memory_is_forgotten_rather_than_compared(world):
    rule(CROSS, cooldown_h=0)
    world.bars["AAA"] = mk([90.0, 95])
    rules.check(False, NOW)
    world.bars["AAA"] = mk([90.0, 120])
    assert rules.check(False, NOW + timedelta(days=30)) == []


def test_editing_the_level_starts_fresh_but_renaming_does_not(world):
    r = rule(CROSS, cooldown_h=0)
    world.bars["AAA"] = mk([90.0, 95])
    rules.check(False, NOW)
    rules.update(r["id"], {"name": "Renamed"})
    world.bars["AAA"] = mk([90.0, 101])
    assert len(rules.check(False, NOW)) == 1
    rules.update(r["id"], {"conds": [{"type": "price_cross", "dir": "above", "level": 90}]})
    assert rules.check(False, NOW) == []


def test_cross_and_volume_confirming_later_the_same_day(world):
    rule(CROSS + [{"type": "vol", "x": 2}], cooldown_h=0)
    b = mk([90.0] * 24 + [95.0])
    world.bars["AAA"] = b
    rules.check(False, NOW)
    b = mk([90.0] * 24 + [101.0])
    world.bars["AAA"] = b
    assert rules.check(False, NOW) == []                   # crossed, volume not there yet
    b[-1]["v"] = 2500.0
    assert len(rules.check(False, NOW)) == 1               # same day, still above: now both hold
    world.bars["AAA"] = mk([90.0] * 24 + [101.0, 102.0], end=date(2026, 12, 17))
    world.bars["AAA"][-1]["v"] = 9000.0
    assert rules.check(False, NOW + timedelta(days=1)) == []   # next day the crossing is old news


# ================================================================== firing ==
def test_level_rule_repeat_modes(world):
    lvl = [{"type": "price_level", "dir": "above", "level": 100}]
    ids = {m: rule(lvl, repeat=m, cooldown_h=2, name=m)["id"] for m in ("rearm", "once", "while_true")}
    got = {m: [] for m in ids}
    for h, px in enumerate([105, 106, 107, 95, 105, 106]):       # one check an hour
        world.bars["AAA"] = mk([90.0, px])
        f = [x["rule_id"] for x in rules.check(False, NOW + timedelta(hours=h))]
        for m, i in ids.items():
            got[m].append(int(i in f))
    assert got["rearm"] == [1, 0, 0, 0, 1, 0]
    assert got["once"] == [1, 0, 0, 0, 0, 0]
    assert got["while_true"] == [1, 0, 1, 0, 1, 0]
    # all three logged at the first check: same ticker, same day, different rules
    assert len(db.list_alerts()) == 6


def test_cooldown_swallows_a_quick_second_event(world):
    rule(CROSS, cooldown_h=24)
    out = []
    for h, px in enumerate([95, 101, 95, 101]):
        world.bars["AAA"] = mk([90.0, px])
        out.append(len(rules.check(False, NOW + timedelta(hours=h))))
    assert out == [0, 1, 0, 0]


def test_skip_first_expiry_disabled_and_snooze(world):
    lvl = [{"type": "price_level", "dir": "above", "level": 100}]
    world.bars["AAA"] = mk([90.0, 105])
    rule(lvl, skip_first=True, name="quiet")
    rule(lvl, expires_on="2026-12-15", name="expired")
    rule(lvl, enabled=False, name="off")
    s = rule(lvl, name="snoozed")
    rules.action(s["id"], "snooze", 3)
    assert rules.check(False, NOW) == []
    # still true when the snooze ends, so it rings then
    assert [x["rule"] for x in rules.check(False, NOW + timedelta(hours=4))] == ["snoozed"]
    st = {r["name"]: r["status"] for r in rules.listing()["rules"]}
    assert st == {"quiet": "armed", "expired": "expired", "off": "off", "snoozed": "snoozed"}


def test_three_valued_logic():
    c = rules.combine
    assert c([True, None], "all") is None and c([False, None], "all") is False and c([True, True], "all") is True
    assert c([True, None], "any") is True and c([False, None], "any") is None and c([False, False], "any") is False


def test_overlapping_checks_fire_once(world):
    rule(CROSS, cooldown_h=0)
    world.bars["AAA"] = mk([90.0, 95])
    rules.check(False, NOW)
    world.bars["AAA"] = mk([90.0, 101])
    ts = [threading.Thread(target=rules.check, args=(False, NOW)) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(db.list_alerts()) == 1 and len(world.sent) == 1


def test_edit_during_a_check_discards_its_stale_state(world, monkeypatch):
    r = rule([{"type": "price_level", "dir": "above", "level": 100}])
    world.bars["AAA"] = mk([90.0, 105])
    real = rules._tapes

    def edit_midway(*a):
        out = real(*a)
        rules.update(r["id"], {"conds": [{"type": "price_level", "dir": "above", "level": 500}]})
        return out
    monkeypatch.setattr(rules, "_tapes", edit_midway)
    assert rules.check(False, NOW) == [] and db.list_alerts() == []


def test_push_respects_switch_and_demo(world):
    lvl = [{"type": "price_level", "dir": "above", "level": 1}]
    world.bars["AAA"] = mk([90.0, 105])
    rule(lvl, push=False)
    assert len(rules.check(False, NOW)) == 1 and world.sent == []
    rule(lvl, note="trim a third")
    assert len(rules.check(False, NOW)) == 1 and len(world.sent) == 1 and "trim a third" in world.sent[0][1]


def test_demo_runs_apart_from_live(world, monkeypatch):
    r = rule([{"type": "price_level", "dir": "above", "level": 1}], repeat="once")
    world.bars["AAA"] = mk([90.0, 105])
    monkeypatch.setattr(server, "DEMO_MODE", True)
    assert rules.tick() == []
    assert len(rules.on_scan({"summary": {"used_demo": True}})) == 1
    assert world.sent == [] and len(rules.inbox()["alerts"]) == 1
    assert rules.listing()["rules"][0]["status"] == "done"
    monkeypatch.setattr(server, "DEMO_MODE", False)
    assert rules.inbox()["alerts"] == [] and db.list_alerts(include_ack=True) == []
    assert rules.listing()["rules"][0]["fires"] == 0       # a "once" rule isn't used up by demo prices
    assert len(rules.check(False, NOW)) == 1 and rules.get_rule(r["id"])["enabled"]


def test_builtin_alerts_from_demo_scans_are_flagged_and_remembered_apart(world):
    db.add_watch("AAA", 100.0)
    alerts.evaluate_watchlist(db.list_watch(), lambda t: {"price": 50.0}, demo=True)
    # the first live look must not compare against the demo price
    assert alerts.evaluate_watchlist(db.list_watch(), lambda t: {"price": 150.0}) == []
    alerts.evaluate_watchlist(db.list_watch(), lambda t: {"price": 120.0}, demo=True)
    assert db.list_alerts() == []                          # not shown while live
    assert db.log_alert("AAA", "target_hit", "live one", 1.0) is True   # not de-duped against the demo row


def test_demo_alerts_never_reach_live_lists(world, monkeypatch):
    from stockfinder.engine import story
    monkeypatch.setattr(server, "DEMO_MODE", True)
    assert db.log_alert("AAA", "gap", "made up", 10.0)      # callers that know nothing about demo
    monkeypatch.setattr(server, "DEMO_MODE", False)
    assert db.log_alert("AAA", "gap", "real", 11.0)
    said = lambda: [a["message"] for a in db.list_alerts(include_ack=True)]   # noqa: E731
    with db.get_conn() as c:
        assert [e["detail"] for e in story._alerts(c, "AAA")] == ["real"]
    assert said() == ["real"] and rules.quality()["total"] == 1
    monkeypatch.setattr(server, "DEMO_MODE", True)
    assert db.purge_demo_alerts() is False and sorted(said()) == ["made up", "real"]
    monkeypatch.setattr(server, "DEMO_MODE", False)
    assert db.purge_demo_alerts() is True and db.purge_demo_alerts() is False
    monkeypatch.setattr(server, "DEMO_MODE", True)
    assert said() == ["real"]


def test_alerts_from_before_the_demo_column_count_as_real(world):
    with db.get_conn() as c:
        c.execute("DROP TABLE alerts_log")
        c.execute("""CREATE TABLE alerts_log (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, ticker TEXT NOT NULL,
                     kind TEXT NOT NULL, message TEXT NOT NULL, price REAL, acknowledged INTEGER DEFAULT 0)""")
        c.execute("INSERT INTO alerts_log (created_at,ticker,kind,message) VALUES (?,'AAA','gap','old')", (db.now_iso(),))
    db.init_db(); db.init_db()
    db.purge_demo_alerts()
    assert [(a["message"], a["demo"]) for a in db.list_alerts()] == [("old", 0)]


# ============================================================== conditions ==
def test_price_conditions():
    assert ev({"type": "day_move", "way": "down", "pct": 5}, [100, 95])[0] is True
    assert ev({"type": "day_move", "way": "up", "pct": 5}, [100, 95])[0] is False
    assert ev({"type": "day_move", "way": "either", "pct": 5.1}, [100, 95])[0] is False
    assert ev({"type": "move_n", "way": "up", "pct": 20, "days": 3}, [100, 105, 110, 120])[0] is True
    assert ev({"type": "move_n", "way": "up", "pct": 20, "days": 4}, [100, 105, 110, 120])[0] is None
    assert ev({"type": "streak", "way": "down", "days": 3}, [9, 10, 9, 8, 7])[0] is True
    assert ev({"type": "streak", "way": "down", "days": 4}, [9, 10, 9, 8, 7])[0] is False
    hi = {"type": "new_high", "kind": "high", "days": 5}
    assert ev(hi, [1, 2, 3, 4, 5, 6])[0] is True and ev(hi, [1, 2, 3, 7, 5, 7])[0] is False
    assert ev(hi, [1, 2, 3])[0] is None
    # 90 from a high of 100: 10% below
    c = [100.0] * 40 + [90.0]
    assert ev({"type": "from_high", "op": "within", "pct": 10}, c)[0] is True
    assert ev({"type": "from_high", "op": "below", "pct": 11}, c)[0] is False


def test_average_and_relative_strength_conditions():
    c = [10.0] * 19 + [12.0]                                # 20-day average = 10.1
    ok, text = ev({"type": "ma_side", "dir": "above", "n": 20, "ma": "sma"}, c)
    assert ok is True and "10.10" in text and "+18.8%" in text
    assert ev({"type": "ma_side", "dir": "above", "n": 21, "ma": "sma"}, c)[0] is None
    t = rules.Tape(mk([100.0] * 10 + [110.0]), mk([100.0] * 10 + [104.0]))      # +10% vs SPY +4%
    f = rules.Facts("AAA", t, 10)
    p = {"type": "rs", "op": "ahead", "days": 10}
    assert rules._c_rs({**p, "pts": 6 - 1e-9}, f, {})[0] is True
    assert rules._c_rs({**p, "pts": 6.1}, f, {})[0] is False


def test_scan_changes_compare_scan_to_scan(world):
    rule([{"type": "rating", "way": "up"}], cooldown_h=0)
    world.bars["AAA"] = mk([90.0, 100])
    out = []
    for i, rating in enumerate(["Watch", "Watch", None, "Buy", "Buy"]):
        if rating:
            scan([{"ticker": "AAA", "rating": rating, "score": 50}], at=NOW)
        else:
            scan([{"ticker": "ZZZ", "rating": "Buy", "score": 50}], at=NOW)    # AAA missing from this scan
        out.append(len(rules.check(False, NOW + timedelta(minutes=i))))
        assert rules.check(False, NOW + timedelta(minutes=i, seconds=30)) == []  # re-checks between scans stay quiet
    assert out == [0, 0, 0, 1, 0]
    assert "Watch to Buy" in db.list_alerts()[0]["message"]


def test_demo_or_old_scans_are_not_live_signals(world):
    rule([{"type": "score", "dir": "above", "level": 10}])
    world.bars["AAA"] = mk([90.0, 100])
    scan([{"ticker": "AAA", "score": 90}], demo=True, at=NOW)
    assert rules.check(False, NOW) == []
    scan([{"ticker": "AAA", "score": 90}], at=NOW - timedelta(days=5))
    assert rules.check(False, NOW) == []
    scan([{"ticker": "AAA", "score": 90}], at=NOW)
    assert len(rules.check(False, NOW)) == 1


def test_sentiment_needs_posts_and_a_real_swing():
    mem, c = {}, {"type": "sentiment", "way": "down"}
    row = lambda s, n=5: {"social_sentiment": s, "mentions": n}  # noqa: E731
    got = [ev(c, [1, 1], mem, row=row(*a))[0] for a in ((.5,), (-.05,), (-.9, 1), (.3,), (-.4,))]
    assert got == [False, False, None, False, True]


def test_earnings_and_target():
    e = {"type": "earnings", "days": 3}
    assert ev(e, [1, 1], earnings={"AAA": "2026-12-19"})[0] is True
    assert ev(e, [1, 1], earnings={"AAA": "2026-12-20"})[0] is False
    assert ev(e, [1, 1], earnings={"BBB": "2026-12-17"})[0] is False
    assert ev(e, [1, 1])[0] is None                         # no calendar is not "no earnings"
    assert ev({"type": "target", "pct": 3}, [90, 100], watch={"target_price": 102.9})[0] is True
    assert ev({"type": "target", "pct": 3}, [90, 100], watch={"target_price": None})[0] is None


@pytest.mark.parametrize("bad", [
    {}, {"conds": []}, {"conds": [{"type": "nope"}]}, {"conds": CROSS, "scope": "ticker", "scope_value": "<b>"},
    {"conds": [{"type": "price_cross", "level": "nan"}]}, {"conds": [{"type": "price_cross", "level": -1}]},
    {"conds": CROSS * 9}, {"conds": CROSS, "cooldown_h": 1e9}, {"conds": CROSS, "expires_on": "soon"},
    {"conds": CROSS, "repeat": "while_true", "cooldown_h": 0}, {"conds": CROSS, "severity": "x"}])
def test_bad_rules_are_refused(bad):
    with pytest.raises(rules.RuleError):
        rules.clean({"scope": "watchlist", **bad})


def test_every_template_is_valid_and_readable():
    m = rules.meta()
    assert len(m["templates"]) >= 12
    for t in m["templates"]:
        assert t["sentence"].startswith("Tell me when") and rules.clean(t["rule"])["name"] == t["rule"]["name"]


# ================================================================ backtest ==
def test_backtest_counts_dates_and_returns_by_hand(world):
    # flat at 90, up through 100 on bar 70, then +1 a day
    c = [90.0] * 70 + [101.0 + i for i in range(30)]
    world.bars["AAA"] = mk(c)
    world.bars["SPY"] = mk([100.0] * 75 + [102.0] * 25)      # SPY gains 2% between bars 74 and 75
    r = rules.backtest({"scope": "ticker", "scope_value": "AAA", "conds": CROSS})
    assert r["testable"] and r["n"] == 1
    hit = r["fires"][0]
    assert hit["date"] == world.bars["AAA"][70]["t"] and hit["price"] == 101
    assert hit["r5"] == round((106 / 101 - 1) * 100, 2) and hit["x5"] == round((106 / 101 - 1) * 100 - 2, 2)
    assert hit["r20"] == round((121 / 101 - 1) * 100, 2)
    s5 = r["stats"][0]
    alld = [(c[i + 5] / c[i] - 1) * 100 for i in range(30, 95)]
    assert s5["n"] == 1 and s5["base_mean"] == round(sum(alld) / len(alld), 2)
    assert r["warnings"]                                      # one event is not evidence


def test_backtest_has_no_lookahead(world):
    import random
    rnd = random.Random(3)
    c = [100.0]
    for _ in range(399):
        c.append(c[-1] * (1 + rnd.gauss(0, .02)))
    conds = [{"type": "ma_cross", "dir": "above", "n": 20, "ma": "ema"}, {"type": "rsi", "dir": "below", "level": 60},
             {"type": "macd", "kind": "bull"}, {"type": "new_high", "kind": "high", "days": 20}, {"type": "squeeze"}]
    full = mk(c)
    for cond in conds:
        rl = rules.clean({"scope": "ticker", "scope_value": "AAA", "conds": [cond], "cooldown_h": 0})
        whole = rules.replay(rl, "AAA", rules.Tape(full), 150)
        assert whole, cond
        cut = 300
        part = rules.replay(rl, "AAA", rules.Tape(full[:cut]), 150)
        assert part == [i for i in whole if i < cut]          # deleting the future changes nothing before it


def test_backtest_agrees_with_live_checks(world):
    import random
    rnd = random.Random(8)
    c = [100.0]
    for _ in range(139):
        c.append(c[-1] * (1 + rnd.gauss(0, .03)))
    b = {"scope": "ticker", "scope_value": "AAA", "conds": [{"type": "ma_cross", "dir": "above", "n": 20, "ma": "sma"}], "cooldown_h": 0}
    full = mk(c)
    rule(b["conds"], cooldown_h=0)
    live = []
    for i in range(60, 140):                                  # one check at each close
        world.bars["AAA"] = full[:i + 1]
        if rules.check(False, datetime.fromisoformat(full[i]["t"]).replace(hour=21, tzinfo=timezone.utc)):
            live.append(i)
    assert live == rules.replay(rules.clean(b), "AAA", rules.Tape(full), 61) and len(live) > 2


def test_backtest_says_what_it_cannot_test(world):
    world.bars["AAA"] = mk([90.0] * 100)
    r = rules.backtest({"scope": "ticker", "scope_value": "AAA", "conds": [{"type": "sentiment", "way": "up"}]})
    assert r["testable"] is False and len(r["skipped"]) == 1
    r = rules.backtest({"scope": "ticker", "scope_value": "AAA", "conds": CROSS + [{"type": "sentiment", "way": "up"}]})
    assert r["testable"] and len(r["skipped"]) == 1 and r["n"] == 0
    assert rules.backtest({"scope": "holdings", "conds": CROSS})["testable"] is False


def test_probe_reads_without_writing(world):
    world.bars["AAA"] = mk([90.0] * 40 + [101.0])
    db.add_watch("AAA")
    db.add_watch("NODATA")
    p = rules.probe({"scope": "watchlist", "conds": CROSS})
    assert [(r["ticker"], r["true"]) for r in p["rows"]] == [("AAA", True), ("NODATA", None)]
    assert db.list_alerts() == [] and rules.listing()["rules"] == []
    with db.get_conn() as c:
        assert c.execute("SELECT COUNT(*) FROM rule_state").fetchone()[0] == 0


def test_ticks_only_run_while_prices_move():
    et = lambda s: datetime.fromisoformat(s)  # noqa: E731
    assert rules._prices_move(et("2026-12-16 11:00")) and rules._prices_move(et("2026-12-16 16:10"))
    assert not rules._prices_move(et("2026-12-16 18:00")) and not rules._prices_move(et("2026-12-19 11:00"))


# =================================================================== inbox ==
def test_inbox_since_bulk_and_snooze(world):
    world.bars["AAA"] = mk([90.0] * 5 + [110.0])
    db.log_alert("AAA", "take_profit", "x", 100.0)
    db.log_alert("RISK", "risk_limit", "y", None)
    with db.get_conn() as c:
        c.execute("UPDATE alerts_log SET created_at=?", ((NOW - timedelta(days=60)).isoformat(),))
    got = {a["ticker"]: a for a in rules.inbox(days=7)["alerts"]}      # old but unread still shows
    assert got["AAA"]["since_pct"] == 10.0 and got["RISK"]["since_pct"] is None and got["RISK"]["severity"] == "high"
    with pytest.raises(rules.RuleError):
        rules.bulk({"action": "snooze", "ids": [got["AAA"]["id"]], "hours": "x"})
    with db.get_conn() as c:       # list_alerts uses the real clock
        c.execute("UPDATE alerts_log SET snoozed_until='2999-01-01' WHERE ticker='AAA'")
    assert [a["ticker"] for a in db.list_alerts()] == ["RISK"]
    r = rules.bulk({"action": "ack", "all": True})
    assert r["n"] == 1 and db.list_alerts() == []
    rules.bulk({"action": "unack", "ids": r["ids"]})
    assert [a["ticker"] for a in db.list_alerts()] == ["RISK"]


def test_quality_measures_the_next_five_days(world):
    world.bars["AAA"] = mk([100.0] * 10 + [100, 101, 102, 103, 104, 110, 90])
    day = world.bars["AAA"][10]["t"]
    db.log_alert("AAA", "gap", "x", 100.0)
    db.log_alert("AAA", "target_hit", "too recent", 90.0)
    with db.get_conn() as c:
        c.execute("UPDATE alerts_log SET created_at=?, acknowledged=1 WHERE kind='gap'", (day + "T18:00:00+00:00",))
        c.execute("UPDATE alerts_log SET created_at=? WHERE kind='target_hit'", (NOW.isoformat(),))
    q = {k["kind"]: k for k in rules.quality()["kinds"]}
    assert q["gap"]["median_move"] == 10.0 and q["gap"]["acked"] == 1 and q["gap"]["median_excess"] == 10.0
    assert q["target_hit"]["moves_n"] == 0 and q["target_hit"]["median_move"] is None


# =============================================================== watchlist ==
def test_since_added_vs_spy_and_split(world):
    world.bars["AAA"] = mk([50.0, 50.0, 55.0])
    world.bars["SPY"] = mk([100.0, 100.0, 104.0])
    t = rules.Tape(world.bars["AAA"], world.bars["SPY"])
    at = world.bars["AAA"][1]["t"] + "T20:00:00+00:00"
    s = watchdesk._since(50.0, None, at, t, None)
    assert (s["pct"], s["vs_spy"], s["days"]) == (10.0, 6.0, 1)
    # stored at $500 before a 10:1 split; bars are split-adjusted, so use the bar
    assert watchdesk._since(500.0, None, at, t, None)["pct"] == 10.0


def test_added_price_is_stamped_live_only(world, monkeypatch):
    world.bars["AAA"] = mk([50.0, 60.0])
    db.add_watch("AAA")
    monkeypatch.setattr(rules, "_now", lambda: datetime.now(timezone.utc))
    monkeypatch.setattr(server, "DEMO_MODE", True)
    assert watchdesk.payload()["rows"][0]["since"]["from"] == 60.0
    assert db.list_watch()[0]["added_price"] is None
    monkeypatch.setattr(server, "DEMO_MODE", False)
    watchdesk.payload()
    w = db.list_watch()[0]
    assert w["added_price"] == 60.0 and w["added_spy"] == 100.0


def test_groups_archive_undo_and_restore(world):
    world.bars["AAA"] = mk([50.0, 60.0])
    db.add_watch("AAA", 70.0, "watch the margin")
    with db.get_conn() as c:
        c.execute("UPDATE watchlist SET created_at='2026-01-05T15:00:00+00:00', added_price=40")
    g = watchdesk.save_group({"name": "Semis"})["id"]
    watchdesk.set_member({"ticker": "AAA", "group": g, "on": True})
    r = rule(CROSS, scope="group", val=g)
    assert rules.scope_tickers(r, []) == ["AAA"]
    monkey = rules._now
    rules._now = lambda: datetime.now(timezone.utc)
    try:
        aid = watchdesk.archive({"ticker": "AAA", "reason": "price", "detail": "40x sales"})["id"]
        assert db.list_watch() == [] and watchdesk.archive_view()["rows"][0]["reason"] == "price"
        # the old undo path: a plain re-add moments later brings everything back
        db.add_watch("AAA")
        watchdesk.on_add("AAA")
        w = db.list_watch()[0]
        assert (w["target_price"], w["note"], w["added_price"], w["created_at"][:10]) == (70.0, "watch the margin", 40, "2026-01-05")
        assert rules.scope_tickers(r, []) == ["AAA"] and watchdesk.archive_view()["rows"] == []
        aid = watchdesk.archive({"ticker": "AAA"})["id"]
        watchdesk.restore({"id": aid})
        assert db.list_watch()[0]["added_price"] == 40
    finally:
        rules._now = monkey
    watchdesk.delete_group({"id": g})
    assert rules.scope_tickers(r, []) == [] and "deleted" in rules.scope_words(r)


def test_verdict_needs_time_and_uses_spy():
    v = lambda pct, spy, d=20: watchdesk.verdict({"pct": pct, "vs_spy": spy, "days": d})  # noqa: E731
    assert v(12, 1) == "flat" and v(12, 8) == "away" and v(1, -9) == "dodged" and v(50, 50, 2) == "early"


def test_readding_keeps_what_isnt_sent_and_applies_what_is():
    from fastapi.testclient import TestClient
    c = TestClient(server.app, base_url="http://127.0.0.1:8000")
    saved = lambda: [(w["target_price"], w["note"]) for w in db.list_watch()]   # noqa: E731
    add = lambda **b: c.post("/api/watchlist/add", json={"ticker": "AAA", **b}).status_code   # noqa: E731
    assert add(target_price="70", note="why") == 200 and saved() == [(70.0, "why")]
    assert add() == 200 and saved() == [(70.0, "why")]                  # the quick-add buttons
    assert add(note="") == 200 and saved() == [(70.0, "")]
    assert add(target_price="", note="new") == 200 and saved() == [(None, "new")]
    assert add(target_price="abc") == 400 and saved() == [(None, "new")]
    db.add_watch("AAA", 70.0, "why")
    watchdesk.update({"ticker": "AAA", "target": "", "note": ""})
    w = db.list_watch()[0]
    assert w["target_price"] is None and w["note"] == ""
    with pytest.raises(rules.RuleError):
        watchdesk.update({"ticker": "AAA", "target": "-5"})


def test_pasted_lists_can_mix_styles():
    assert watchdesk.parse_tickers("NVDA, AMD, TSM\n$PLTR")[0] == ["NVDA", "AMD", "TSM", "PLTR"]
    assert watchdesk.parse_tickers("I think $NVDA is a BUY and $amd too")[0] == ["NVDA", "AMD"]


def test_day_move_uses_the_quotes_own_figure(world, monkeypatch):
    world.bars["AAA"] = mk([100.0, 101])
    monkeypatch.setattr(market, "quote", lambda t, use_cache=True: {"price": 101.0, "day_change_pct": 6.0})
    rule([{"type": "day_move", "way": "up", "pct": 5}])
    assert len(rules.check(False, NOW)) == 1


def test_note_status():
    t = tape_of([100.0] * 60 + [120.0])
    at = (NOW - timedelta(days=20)).isoformat()
    assert watchdesk.note_status({"note": "x", "note_at": at, "created_at": at}, t, NOW)["state"] == "stale"      # +20% since
    flat = tape_of([100.0] * 60)
    assert watchdesk.note_status({"note": "x", "note_at": at, "created_at": at}, flat, NOW)["state"] == "ok"
    assert watchdesk.note_status({"note": " ", "created_at": at}, flat, NOW)["state"] == "none"


@pytest.mark.parametrize("text,want", [
    ("nvda, amd\ntsla", ["NVDA", "AMD", "TSLA"]), ("I like NVDA and AMD", ["I", "NVDA", "AMD"]),
    ("BUY $NVDA $amd NOW", ["NVDA", "AMD"]), ("BRK.B;NVDA;NVDA 12.5 1,000", ["BRK.B", "NVDA"]), ("$1,000", [])])
def test_parse_tickers(text, want):
    assert watchdesk.parse_tickers(text)[0] == want


# ================================================================ plumbing ==
def test_migrates_an_old_database(tmp_path):
    p = tmp_path / "old.db"
    con = sqlite3.connect(p)
    con.executescript("""CREATE TABLE watchlist (id INTEGER PRIMARY KEY, ticker TEXT NOT NULL UNIQUE, target_price REAL, note TEXT DEFAULT '', created_at TEXT NOT NULL);
        CREATE TABLE alerts_log (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, ticker TEXT NOT NULL, kind TEXT NOT NULL, message TEXT NOT NULL, price REAL, acknowledged INTEGER DEFAULT 0);
        INSERT INTO watchlist (ticker, created_at) VALUES ('OLD','2026-12-01T00:00:00+00:00');
        INSERT INTO alerts_log (created_at, ticker, kind, message) VALUES ('2026-12-01T00:00:00+00:00','OLD','gap','m');""")
    con.close()
    db.DB_PATH = str(p)
    db.init_db()
    db.init_db()
    assert db.list_watch()[0]["ticker"] == "OLD" and db.list_alerts()[0]["ticker"] == "OLD"
    assert rules.inbox(days=1)["alerts"][0]["state"] == "active"


def test_routes(world):
    from fastapi.testclient import TestClient
    world.bars["AAA"] = mk([90.0] * 80 + [101.0])
    c = TestClient(server.app)
    assert c.post("/api/watchlist/add", json={"ticker": "<x>"}).status_code == 400
    assert c.post("/api/watchlist/add", json={"ticker": "aaa", "target_price": "105", "note": "n"}).status_code == 200
    assert c.get("/api/watchlist").json()["watchlist"][0]["to_target_pct"] == pytest.approx(3.96, abs=.01)
    r = c.post("/api/rules", json={"scope": "ticker", "scope_value": "aaa", "conds": CROSS}).json()["rule"]
    assert c.post(f"/api/rules/{r['id']}", json={"severity": "high"}).json()["rule"]["severity"] == "high"
    assert c.post(f"/api/rules/{r['id']}/duplicate").json()["rule"]["id"] != r["id"]
    assert c.post("/api/rules/test", json=r).json()["true_n"] == 1
    assert c.post("/api/rules/backtest", json={"rule": r, "years": 1}).json()["n"] == 1
    assert c.post("/api/rules/backtest", json={"rule": r, "years": 9}).status_code == 400
    assert c.post("/api/rules/describe", json={"conds": "x"}).json()["error"]
    assert len(c.get("/api/rules/ticker/AAA").json()["rules"]) == 2
    d = c.get("/api/watchdesk").json()
    assert d["rows"][0]["rules"] == 2 and d["rows"][0]["high"] == 101
    assert c.post("/api/watchdesk/nope", json={}).status_code == 404
    assert c.post("/api/alerts/bulk", json={"action": "ack", "ids": ["1"]}).status_code == 400
    assert c.delete(f"/api/rules/{r['id']}").status_code == 200 and c.delete(f"/api/rules/{r['id']}").status_code == 400
    assert c.delete("/api/watchlist/AAA").json()["ok"] and c.get("/api/watchdesk/archive").json()["rows"][0]["ticker"] == "AAA"


# ------------------------------------------------------ found in review -------
def test_event_on_consecutive_days_or_scans_fires_each_time(world):
    r = rule([{"type": "gap", "way": "up", "pct": 4}], cooldown_h=1)
    base = [100.0] * 60
    fired = []
    for n, (closes, opens) in enumerate([([*base, 100.0], 100.0), ([*base, 100.0, 108.0], 108.0), ([*base, 100.0, 108.0, 117.0], 117.0)]):
        bs = mk(closes, end=date(2026, 12, 14 + n))
        bs[-1]["o"] = opens
        world.bars["AAA"] = bs
        for hour in (0, 2):          # the second look the same day adds nothing
            fired += rules.check(False, NOW + timedelta(days=n - 2, hours=hour))
    assert [f["rule_id"] for f in fired] == [r["id"]] * 2

    rule([{"type": "rating", "way": "up"}], val="BBB", cooldown_h=0)
    ups = []
    for n, rating in enumerate(["Neutral", "Watch", "Buy", "Strong Buy"]):
        scan([{"ticker": "BBB", "rating": rating, "score": 50}], at=NOW + timedelta(days=n - 3))
        for _ in range(2):
            ups += [f for f in rules.check(False, NOW + timedelta(days=n - 3, minutes=5)) if f["ticker"] == "BBB"]
    assert len(ups) == 3


def test_undoing_a_delete_keeps_the_firing_history(world):
    r = rule([{"type": "price_level", "dir": "above", "level": 50}], repeat="once", skip_first=False)
    world.bars["AAA"] = mk([100.0] * 60)
    assert len(rules.check(False, NOW)) == 1
    rules.delete(r["id"])
    back = rules.action(r["id"], "restore")
    assert back["id"] == r["id"] and rules.check(False, NOW + timedelta(days=3)) == []
    with pytest.raises(rules.RuleError):
        rules.action(r["id"], "restore")


def test_readding_a_name_does_not_compare_with_an_old_price(world):
    px = {"v": 50.0}
    db.add_watch("ZZZ", 40.0)
    alerts.evaluate_watchlist(db.list_watch(), lambda t: {"price": px["v"]}, demo=False)
    db.delete_watch("ZZZ")
    px["v"] = 100.0
    db.add_watch("ZZZ", 80.0)
    assert alerts.evaluate_watchlist(db.list_watch(), lambda t: {"price": px["v"]}, demo=False) == []


def test_fresh_restore_keeps_newer_notes(world):
    db.add_watch("YYY", 10.0, "old note")
    aid = db.delete_watch("YYY")
    db.add_watch("YYY", None, "new note")
    watchdesk.restore({"id": aid, "fresh": True})
    w = db.list_watch()[0]
    assert w["note"] == "new note" and w["target_price"] == 10.0


def test_odd_condition_type_is_a_bad_request():
    with pytest.raises(rules.RuleError):
        rules.clean_cond({"type": ["gap"]})
