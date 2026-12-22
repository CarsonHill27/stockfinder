"""Scan-time scores and point-in-time model comparison. No real quotes."""
from datetime import datetime, timezone

import pytest

from stockfinder import db
from stockfinder.engine import models


def test_attention_is_separate_and_no_evidence_is_visible():
    row = {"score": 70, "rating": "Buy", "mentions": 400, "velocity_available": True,
           "components": {"mention_volume": 1, "mention_velocity": 1},
           "social_sentiment": 0, "news_sentiment": 0}
    models.annotate([row])
    assert (row["score"], row["rating"]) == (70, "Buy")
    m = row["models"]
    assert m["attention"] == 100
    assert m["opportunity"] == 50 and m["confidence"] == 0
    assert "Social" in m["missing"] and "News" in m["missing"]
    observed = models.score(dict(row, social_count=5, news_count=2))
    assert observed["opportunity"] == 50 and observed["confidence"] == 15
    assert "Social" in observed["evidence"]


def test_profiles_and_opportunity_contributions():
    row = {"quality_score": 90, "price": 20, "momentum": -.5, "momentum_available": True, "risk_score": 62,
           "tech": {"rs_1m": 10}, "options": {"flow_skew": -.5}, "rel_volume": .3}
    m = models.score(row)
    assert m["risk"] == 62
    assert m["long_term"] > m["opportunity"] > m["day"]
    assert m["opportunity"] == 50 + sum(m["contributions"].values())
    assert "Quality" in m["bull"] and "Momentum" in m["bear"]
    assert all(sum(w.values()) == 100 for w in models.WEIGHTS.values())


@pytest.fixture
def history(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "lab.db")
    db.init_db()
    monkeypatch.setattr(models.rc, "_demo_mode", lambda: False)

    def save(when, tickers, demo=False, legacy=False):
        rows = [{"ticker": t, "score": 100 - i, "price": 100, "quality_score": 10 * i}
                for i, t in enumerate(tickers)]
        if not legacy:
            models.annotate(rows)
        sid = db.save_scan("full", {"used_demo": demo}, rows)
        with db.get_conn() as conn:
            conn.execute("UPDATE scans SET ran_at=? WHERE id=?", (when, sid))
    return save


def test_comparison_freezes_picks_and_requires_matched_future_opens(history):
    history("2026-03-02T13:00:00+00:00", "X", demo=True)
    history("2026-03-02T14:00:00+00:00", "X", legacy=True)
    history("2026-03-02T15:00:00+00:00", "ABCDEF")
    history("2026-03-02T22:00:00+00:00", "Y")

    def candles(ticker):
        if ticker == "C":
            return []
        change = {"A": -10, "F": 10, "SPY": 1}.get(ticker, 0)
        return [{"t": "2026-03-02", "o": 40}, {"t": "2026-03-03", "o": 100},
                {"t": "2026-03-04", "o": 100 + change}]

    now = datetime(2026, 3, 4, 15, tzinfo=timezone.utc)
    study = models.compare(now, candles)
    assert study["scans"] == 1
    assert study["sessions"] == [{"id": 3, "day": "2026-03-03"}]
    data = {(r["key"], r["horizon"]): r for r in study["results"]}
    baseline = data["baseline", 1]
    assert baseline["n"] == 4 and baseline["eligible"] == 5
    assert baseline["avg_return"] == -2.5 and baseline["avg_excess"] == -3.5
    assert data["opportunity", 1]["avg_return"] == 2.5
    assert data["opportunity", 5]["avg_return"] is None
    absent = models.compare(now, lambda tk: [] if tk == "SPY" else candles(tk))
    assert all(r["n"] == 0 for r in absent["results"])


def test_replay_uses_frozen_scores_and_live_scans_only(history, monkeypatch):
    monkeypatch.setattr(models.rc, "_now", lambda: datetime(2026, 3, 3, 17, tzinfo=timezone.utc))
    history("2026-03-02T15:00:00+00:00", "A", demo=True)
    history("2026-03-02T16:00:00+00:00", "B")
    history("2026-03-04T16:00:00+00:00", "C")
    monkeypatch.setattr(models, "score", lambda _: pytest.fail("recomputed score"))
    monkeypatch.setattr(models.bars, "get", lambda *a, **kw: pytest.fail("refreshed prices"))
    assert models.replay(1) is None
    assert models.replay(3) is None
    saved = models.replay(2)["rows"][0]
    assert saved["ticker"] == "B" and saved["score"] == 100
    assert saved["models"]["opportunity"] == 35
    monkeypatch.setattr(models.rc, "_demo_mode", lambda: True)
    assert models.replay(2) is None


def test_pending_and_demo_never_fetch(history, monkeypatch):
    history("2026-03-02T15:00:00+00:00", "ABCDEF")
    def fail(ticker):
        pytest.fail(f"unexpected request for {ticker}")
    pending = models.compare(datetime(2026, 3, 4, 14, tzinfo=timezone.utc), fail)
    assert all(r["eligible"] == 0 for r in pending["results"])
    monkeypatch.setattr(models.rc, "_demo_mode", lambda: True)
    assert models.compare(datetime(2026, 4, 1, tzinfo=timezone.utc), fail)["scans"] == 0
