from collections import defaultdict
from datetime import datetime, timedelta, timezone

from stockfinder import db, scan
from stockfinder.engine import degen, scoring
from stockfinder.nlp.tickers import extract_tickers


def test_cashtags_count_once_and_override_blocklist():
    assert extract_tickers("$AAPL $aapl $F $AI AI $BRK.B NVDA") == [
        "AAPL", "AAPL", "F", "AI", "BRK.B", "NVDA"]


def test_tone_is_local_and_reposts_and_repeated_tags_count_once():
    agg = defaultdict(scan._blank_agg)
    posts = [{"text": "Buy $AAPL $AAPL, sell $TSLA"}, {"text": "buy $aapl $aapl, SELL $TSLA"}]
    scan._aggregate_social(posts, set(), agg, "reddit")
    assert agg["AAPL"]["mentions"] == agg["TSLA"]["mentions"] == 1
    assert agg["AAPL"]["sentiments"][0] > 0 > agg["TSLA"]["sentiments"][0]
    assert agg["AAPL"]["source_counts"] == {"reddit": 1}


def test_news_has_its_own_sample():
    agg = defaultdict(scan._blank_agg)
    news = [{"title": "NVDA beats estimates while MSFT missed", "link": link} for link in ("a", "b")]
    assert scan._aggregate_news(news, agg) == 2
    assert not agg["NVDA"]["sentiments"]
    combined = scan._unique_news(agg["NVDA"]["headlines"] + news)
    assert scan._news_tone("NVDA", combined)[1] == 1
    assert scan._news_tone("NVDA", combined)[0] > 0 > scan._news_tone("MSFT", combined)[0]


def test_velocity_uses_comparable_counts_only():
    assert scoring.norm_velocity(0, 8) == 0
    assert scoring.norm_velocity(40, 0) == 0.5
    a = scan._blank_agg()
    a["source_counts"] = {"reddit": 4, "news": 200}
    assert scan._velocity_sample(a, {"reddit": 2, "stocktwits": 20}) == (4, 2, ["reddit"])
    a.update(ape_mentions=8, ape_mentions_24h=6)
    assert scan._velocity_sample(a, {"reddit": 2}) == (8, 6, ["apewisdom"])


def test_history_excludes_wrong_depth_demo_and_outside_window(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "history.db")
    db.init_db()
    now = datetime.now(timezone.utc)
    for hours, demo, depth in [(23, False, "quick"), (24, True, "quick"),
                               (24, False, "deep"), (4, False, "quick")]:
        stamp = (now - timedelta(hours=hours)).isoformat()
        monkeypatch.setattr(db, "now_iso", lambda: stamp)
        db.save_scan("full", {"depth": depth, "used_demo": demo},
                     [{"ticker": "AMD", "source_counts": {"reddit": hours}}])
    assert db.daily_source_counts("quick", now)[1] == {"AMD": {"reddit": 23}}
    assert db.daily_source_counts("standard", now) == (None, {})


def test_broad_etfs_do_not_follow_leveraged_products_into_degen():
    signals = dict(price=500, mentions=500, degen_mentions=0, rel_volume=1,
                   velocity_spike=True, squeeze_chatter=False, unusual_calls=True)
    assert not degen.is_degen_candidate(**signals, instrument=degen.instrument_type("SPY"))
    assert degen.is_degen_candidate(**signals, instrument=degen.instrument_type("TQQQ"))
