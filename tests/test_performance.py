"""Slow or blocked sources shouldn't hold up the pages and scans that use them."""
import threading
from datetime import datetime, timedelta, timezone

import pytest
import requests

from stockfinder import db
from stockfinder.engine import bars, report_card as rc, risk
from stockfinder.sources import earnings_moves, http, news, reddit, sec


class Resp:
    def __init__(self, status=200, payload=None, headers=None):
        self.status_code, self._p, self.headers = status, payload, headers or {}

    def json(self):
        return self._p


@pytest.fixture(autouse=True)
def fresh():
    db.init_db()

    def reset():
        reddit.clear_block()
        http.slow_hosts.clear()
        earnings_moves._surprise_cache.clear()
        earnings_moves._hist_cache.clear()
        bars.clear()
        risk._bars_cache.clear()
    reset()
    yield
    reset()


def _count_get(monkeypatch, reply):
    calls = []

    def get(url, **kw):
        calls.append(url)
        r = reply(url)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(requests, "get", get)
    return calls


SUBS = [f"sub{i}" for i in range(30)]


def test_reddit_stops_asking_once_rate_limited(monkeypatch):
    calls = _count_get(monkeypatch, lambda u: Resp(429, headers={"x-ratelimit-reset": "293"}))
    assert reddit.fetch_posts(SUBS, listings=["hot"], limit=5, include_comments=True) == []
    assert len(calls) <= reddit._RATE_WORKERS
    n = len(calls)
    reddit.fetch_posts(SUBS, listings=["hot"], limit=5)          # the degen subs, moments later
    assert len(calls) == n


def test_reddit_asks_again_after_the_reset(monkeypatch):
    _count_get(monkeypatch, lambda u: Resp(429, headers={"x-ratelimit-reset": "30"}))
    reddit.fetch_posts(["x"], listings=["hot"], limit=5, include_comments=False)
    now = reddit.time.time()
    monkeypatch.setattr(reddit.time, "time", lambda: now + 31)
    calls = _count_get(monkeypatch, lambda u: Resp(200, {"data": {"children": []}}))
    reddit.fetch_posts(["x"], listings=["hot"], limit=5, include_comments=False)
    assert calls


def test_reddit_gives_up_when_every_sub_is_refused_but_not_for_one_private_sub(monkeypatch):
    calls = _count_get(monkeypatch, lambda u: Resp(403))
    reddit.fetch_posts(SUBS, listings=["hot"], limit=5, include_comments=True)
    assert len(calls) < 20
    reddit.clear_block()
    ok = {"data": {"children": [], "after": None}}
    calls = _count_get(monkeypatch, lambda u: Resp(403) if "/sub3/" in u else Resp(200, ok))
    reddit.fetch_posts(SUBS, listings=["hot"], limit=5, include_comments=False)
    assert len(calls) == len(SUBS)


def test_reddit_stalling_counts_as_a_block(monkeypatch):
    calls = _count_get(monkeypatch, lambda u: requests.ReadTimeout())
    reddit.fetch_posts(SUBS, listings=["hot"], limit=5, include_comments=True)
    assert len(calls) <= 2 * reddit._RATE_WORKERS


def test_reddit_waits_out_a_brief_limit(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(reddit.time, "time", lambda: clock[0])
    monkeypatch.setattr(reddit.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(reddit, "_RATE_WORKERS", 1)
    first = [Resp(429, headers={"retry-after": "6"})]
    calls = _count_get(monkeypatch, lambda u: first.pop() if first else Resp(200, {"data": {"children": []}}))
    reddit.fetch_posts(SUBS, listings=["hot"], limit=5, include_comments=False)
    assert len(calls) == len(SUBS)


def test_two_private_subs_are_not_a_block(monkeypatch):
    _count_get(monkeypatch, lambda u: Resp(403))
    reddit.fetch_posts(["a", "b"], listings=["hot", "new", "rising", "top"], limit=5, include_comments=True)
    assert not reddit.blocked()


def test_a_short_limit_does_not_cut_a_long_block_short(monkeypatch):
    reddit._note(Resp(429, headers={"retry-after": "500"}), "u")
    until = reddit._block["until"]
    reddit._note(Resp(429, headers={"retry-after": "5"}), "u")
    assert reddit._block["until"] == until


def test_timeouts_in_flight_together_count_once():
    g, u = http.HostGate(), "https://slow.example/x"
    t = http.time.time()
    for _ in range(4):
        g.timed_out(u, t)
    assert g.is_open(u)
    g.timed_out(u, http.time.time() + 1)
    assert not g.is_open(u)


def test_a_partial_earnings_week_is_not_kept(monkeypatch):
    from stockfinder.sources import calendars
    calendars._cache.clear()
    day = {"data": {"rows": [{"symbol": "AAA"}]}}
    replies = [None]
    monkeypatch.setattr(calendars, "nasdaq_json", lambda *a: replies.pop() if replies else day)
    part = calendars.upcoming(7)
    assert len(calendars.upcoming(7)) == len(part) + 1
    calendars._cache.clear()


def test_a_failed_cik_download_is_not_repeated_per_ticker(monkeypatch):
    n = []
    monkeypatch.setattr(sec, "_ciks", (0.0, {}))
    monkeypatch.setattr(sec, "_load_ciks", lambda: n.append(1) or {})
    assert sec.cik_map() == sec.cik_map() == {} and len(n) == 1


def test_silent_nasdaq_is_skipped_after_a_couple_of_timeouts(monkeypatch):
    calls = _count_get(monkeypatch, lambda u: requests.ReadTimeout())
    for tk in ("AAA", "BBB", "CCC", "DDD", "EEE"):
        assert earnings_moves.surprises(tk) == []
    assert len(calls) == 2


def test_nasdaq_outage_is_not_remembered_as_no_history(monkeypatch):
    _count_get(monkeypatch, lambda u: requests.ReadTimeout())
    assert earnings_moves.past_moves("AAA")["history"] == []
    http.slow_hosts.clear()
    monkeypatch.setattr(earnings_moves, "surprises", lambda t: [{"date": "2026-10-20", "surprise_pct": 3.0}])
    monkeypatch.setattr(earnings_moves, "daily_closes", lambda *a: [("2026-10-19", 100.0), ("2026-10-21", 110.0)])
    assert earnings_moves.past_moves("AAA")["avg_abs_move"] == 10.0


def test_one_answer_clears_the_timeout_count(monkeypatch):
    replies = iter([requests.ReadTimeout(), Resp(200, {"data": None}), requests.ReadTimeout(), Resp(200, {"data": None})])
    calls = _count_get(monkeypatch, lambda u: next(replies))
    for tk in ("AAA", "BBB", "CCC", "DDD"):
        earnings_moves.surprises(tk)
    assert len(calls) == 4


def test_a_dead_news_feed_is_skipped_and_the_others_still_load(monkeypatch):
    calls = _count_get(monkeypatch, lambda u: requests.ReadTimeout())
    for i in range(4):
        assert news._parse_feed(f"https://dead.example/{i}") == []
    assert len(calls) == 2
    news._parse_feed("https://alive.example/rss")
    assert len(calls) == 3


FORM = """<ownershipDocument><issuer><issuerTradingSymbol>ZZZ</issuerTradingSymbol></issuer>
<nonDerivativeTable><nonDerivativeTransaction><transactionCoding><transactionCode>P</transactionCode></transactionCoding>
<transactionDate><value>2026-12-01</value></transactionDate><transactionAmounts><transactionShares><value>10</value></transactionShares>
<transactionPricePerShare><value>5</value></transactionPricePerShare></transactionAmounts></nonDerivativeTransaction></nonDerivativeTable>
</ownershipDocument>"""


def test_filed_form4s_survive_a_restart(monkeypatch):
    day = (datetime.now(timezone.utc) - timedelta(days=3)).date().isoformat()
    subs = {"filings": {"recent": {"form": ["4"], "filingDate": [day], "accessionNumber": ["9-9-perf"], "primaryDocument": ["x/f.xml"]}}}
    fetched = []

    def get(url, as_json=True):
        fetched.append(url)
        return subs if as_json else FORM
    monkeypatch.setattr(sec, "_get", get)
    monkeypatch.setattr(sec, "cik_map", lambda: {"ZZZ": 7})
    seen = []
    for _ in range(2):
        monkeypatch.setattr(sec, "_cache", sec.TTLCache(60))     # what a restart forgets
        monkeypatch.setattr(sec, "_forms", sec.TTLCache(60))
        seen.append(sec.insider_activity("ZZZ")["trades"])
    assert seen[0] == seen[1] and seen[0][0]["amount_usd"] == 50
    assert sum(u.endswith("f.xml") for u in fetched) == 1


def test_an_error_page_is_not_stored_as_an_empty_filing(monkeypatch):
    day = datetime.now(timezone.utc).date().isoformat()
    subs = {"filings": {"recent": {"form": ["4"], "filingDate": [day], "accessionNumber": ["9-9-err"], "primaryDocument": ["f.xml"]}}}
    body = ["<html>busy</html>"]
    monkeypatch.setattr(sec, "_get", lambda url, as_json=True: subs if as_json else body[0])
    monkeypatch.setattr(sec, "cik_map", lambda: {"ZZZ": 7})
    for want in (0, 1):
        monkeypatch.setattr(sec, "_cache", sec.TTLCache(60))
        monkeypatch.setattr(sec, "_forms", sec.TTLCache(60))
        assert len(sec.insider_activity("ZZZ")["trades"]) == want
        body[0] = FORM


def test_walk_forward_prices_are_fetched_side_by_side(monkeypatch):
    """The labels need a year of prices per ticker; one at a time that took half a minute."""
    from stockfinder.engine import tuning
    now = datetime(2026, 12, 22, 21, tzinfo=timezone.utc)
    old, recent = now - timedelta(days=60), now - timedelta(days=1)
    rows = [{"ticker": f"T{i}", "called_at": old.isoformat(), "called_dt": old, "price_then": 10.0, "components": {}} for i in range(6)]
    rows.append({**rows[0], "ticker": "NEW", "called_dt": recent, "called_at": recent.isoformat()})
    monkeypatch.setattr(tuning, "_component_rows", lambda *a: rows)
    asked, together = [], threading.Barrier(3, timeout=5)

    def bars_fn(tk):
        asked.append(tk)
        if tk != "SPY":
            together.wait()        # breaks unless at least three are in flight at once
        return []
    books = rc.Books([], bars_fn)
    tuning.collect_horizon_observations(rc.horizon_labeler(None, None, now, 10, books=books), now, 10)
    assert not together.broken
    assert sorted(asked) == ["SPY"] + [f"T{i}" for i in range(6)]      # not NEW: its window is still open


def test_report_card_reuses_the_bars_a_scan_downloaded(monkeypatch):
    b = [{"t": "2026-12-21", "o": 1.0, "h": 1.0, "l": 1.0, "c": 1.0, "v": 5.0}]
    bars.put("ZZZ", "1y", b)
    monkeypatch.setattr(risk, "_fetch_bars", lambda *a: pytest.fail("downloaded again"))
    assert risk.daily_bars("ZZZ", demo=False, rng="1y") == b


def test_model_comparison_is_reused_until_the_next_scan(monkeypatch):
    from stockfinder import routes_models
    n = []
    monkeypatch.setattr(routes_models.models, "compare", lambda: n.append(1) or {"run": len(n), "results": results})
    results = [{"n": 1, "eligible": 1}]
    db.save_scan("full", {}, [])
    assert routes_models.api_models() == routes_models.api_models() == {"run": 1, "results": results}
    db.save_scan("full", {}, [])
    assert routes_models.api_models()["run"] == 2
    db.save_scan("full", {}, [])
    results = [{"n": 0, "eligible": 3}]           # prices didn't load, so don't hold on to it
    assert routes_models.api_models()["run"] == 3
    assert routes_models.api_models()["run"] == 4
