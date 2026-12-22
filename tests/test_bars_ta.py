"""Shared price bars and indicators: parsing, caching, demo data, and maths checked by hand."""
import os

import pytest

from stockfinder import db
from stockfinder.engine import bars, brokerage, journal, ta


def _payload(days, closes, **meta):
    return {"timestamp": [1_700_000_000 + 86400 * d for d in days], "meta": meta,
            "indicators": {"quote": [{"open": closes, "high": closes, "low": closes, "close": closes,
                                      "volume": [10] * len(closes)}]}}


@pytest.fixture(autouse=True)
def fresh():
    bars.clear()
    yield
    bars.clear()


def test_parse_skips_holes_and_merges_repeated_day():
    res = _payload([0, 1, 2, 2], [10.0, None, 12.0, 12.5])
    out = bars.parse_chart(res)
    assert [b["c"] for b in out] == [10.0, 12.5]


def test_longer_range_answers_shorter(monkeypatch):
    calls = []

    def fake(tk, rng):
        calls.append(rng)
        return [{"t": str(i), "o": 1, "h": 1, "l": 1, "c": i, "v": 1} for i in range(520)]
    monkeypatch.setattr(bars, "_fetch", fake)
    assert len(bars.get("X", "2y", demo=False)) == 520
    assert len(bars.get("x", "1y", demo=False)) == 260
    assert calls == ["2y"]


def test_failed_fetch_is_not_cached(monkeypatch):
    monkeypatch.setattr(bars, "_fetch", lambda tk, rng: [])
    assert bars.get("X", demo=False) == []
    monkeypatch.setattr(bars, "_fetch", lambda tk, rng: [{"t": "a", "c": 1}])
    assert bars.get("X", demo=False)


def test_demo_bars_are_valid_candles_and_end_at_the_quote():
    from stockfinder.seed.sample_data import SAMPLE_QUOTES
    b = bars.get("NVDA", "2y", demo=True)
    assert len(b) == 520 and b == bars.get("NVDA", "2y", demo=True)
    assert all(x["l"] <= min(x["o"], x["c"]) and x["h"] >= max(x["o"], x["c"]) for x in b)
    assert b[-1]["c"] == SAMPLE_QUOTES["NVDA"]["price"]
    assert (b[-1]["c"] / b[-2]["c"] - 1) * 100 == pytest.approx(SAMPLE_QUOTES["NVDA"]["day_change_pct"], abs=0.01)


def test_moving_averages():
    assert ta.sma([1, 2, 3, 4], 2) == [None, 1.5, 2.5, 3.5]
    assert ta.ema([2, 4, 6], 2) == [None, 3.0, 5.0]        # seed 3, then 6*2/3 + 3*1/3


def test_rsi_edges():
    up = ta.rsi([float(i) for i in range(20)])
    assert up[13] is None and up[-1] == 100
    assert ta.rsi([5.0] * 20)[-1] == 50                     # flat isn't overbought
    assert ta.rsi([float(-i) + 50 for i in range(20)])[-1] == 0


def test_macd_lines_up_with_input():
    xs = [100 + i * 0.5 for i in range(60)]
    line, sig, hist = ta.macd(xs)
    assert len(line) == len(sig) == len(hist) == 60
    assert line[24] is None and line[25] is not None
    assert sig[32] is None and sig[33] is not None


def test_atr_counts_gaps():
    b = [{"h": 11, "l": 9, "c": 10}] * 14 + [{"h": 21, "l": 19, "c": 20}]
    assert ta.atr(b, 14)[-1] == pytest.approx((13 * 2 + 11) / 14)


def test_snapshot_reads_an_uptrend():
    b = [{"t": str(i), "o": p, "h": p * 1.01, "l": p * 0.99, "c": p, "v": 100} for i in range(260)
         for p in [100 * 1.002 ** i]]
    flat = [{**x, "c": 100.0} for x in b]
    s = ta.snapshot(b, flat)
    assert s["trend_label"] == "Uptrend" and s["vs_sma200"] > 0
    assert s["rs_1m"] == pytest.approx((1.002 ** 21 - 1) * 100, abs=0.1)
    assert ta.snapshot(b[:10]) is None


def test_broker_columns_added_even_if_asked_before_holdings_exists(tmp_path, monkeypatch):
    """A fresh install could answer /api/brokerage before db.init_db ran, then 500 forever."""
    monkeypatch.setattr(db, "DB_PATH", os.path.join(tmp_path, "t.db"))
    brokerage.init_tables()
    db.init_db()
    assert brokerage.summary()["accounts"] == []


def test_demo_journal_seeds_once_when_two_pages_load_together(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    monkeypatch.setattr(db, "DB_PATH", os.path.join(tmp_path, "t.db"))
    db.init_db()
    monkeypatch.setattr(journal, "_demo_mode", lambda: True)
    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda _: journal.seed_demo_if_empty(), range(8)))
    assert got.count(True) == 1


def test_live_history_ignores_demo_scans(tmp_path, monkeypatch):
    """A demo scan's made-up chatter must not feed velocity or history once the app is live."""
    from stockfinder import server
    from stockfinder.engine import story
    monkeypatch.setattr(db, "DB_PATH", os.path.join(tmp_path, "t.db"))
    db.init_db()
    row = {"ticker": "NVDA", "score": 60, "rating": "Buy", "price": 1.0}
    db.save_scan("full", {"used_demo": False}, [{**row, "mentions": 7}])
    db.save_scan("full", {"used_demo": True}, [{**row, "mentions": 500}])
    monkeypatch.setattr(server, "DEMO_MODE", False)
    assert db.prior_mentions("NVDA") == 7
    assert [r["mentions"] for r in db.mention_series("NVDA")] == [7]
    assert len(db.ticker_history("NVDA")) == 1
    with db.get_conn() as conn:
        assert len(story._signals(conn, "NVDA")) == 1
    monkeypatch.setattr(server, "DEMO_MODE", True)
    assert db.prior_mentions("NVDA") == 500


def test_relative_strength_uses_the_same_dates_for_coins():
    from datetime import date, timedelta
    from stockfinder.engine import ta
    d0 = date(2026, 1, 1)
    daily = [{"t": (d0 + timedelta(days=i)).isoformat(), "o": 1, "h": 100 + i, "l": 100 + i, "c": 100.0 + i, "v": 1} for i in range(200)]
    weekdays = [b for b in daily if date.fromisoformat(b["t"]).weekday() < 5]
    s = ta.snapshot(daily, weekdays)
    assert abs(s["rs_1m"]) < 0.1 and abs(s["rs_3m"]) < 0.1
    # comparing with SPY leaves the other readings alone
    alone = ta.snapshot(daily)
    assert all(s[k] == v for k, v in alone.items() if not k.startswith("rs_") and k in s)
