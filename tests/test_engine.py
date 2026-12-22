"""Unit tests for the StockFinder engine. Run: python -m pytest -q  (or python tests/test_engine.py)"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stockfinder.nlp.tickers import extract_tickers
from stockfinder.nlp import sentiment
from stockfinder.engine import scoring, degen, portfolio


def test_ticker_extraction_precision():
    text = "I YOLO'd my whole DD into $GME and NVDA calls, CEO said moon. IMO USA."
    found = set(extract_tickers(text))
    assert "GME" in found        # cashtag
    assert "NVDA" in found       # known ticker
    assert "YOLO" not in found   # slang blocked
    assert "DD" not in found and "CEO" not in found and "IMO" not in found and "USA" not in found


def test_cashtag_beats_blocklist_when_unknown():
    # $ROPE-style unknown cashtag accepted; bare 'IT' (english) rejected
    found = extract_tickers("bought $ZVZZT today, IT was fun")
    assert "ZVZZT" in found
    assert "IT" not in found


def test_sentiment_direction():
    assert sentiment.score_text("to the moon, bullish, tendies, printing gains") > 0.3
    assert sentiment.score_text("bagholder, rugged, bankruptcy, dumping, worthless") < -0.3


def test_composite_score_bounds_and_monotonic():
    low = scoring.composite_score(mentions=1, max_mentions=100, prior_mentions=1,
                                  social_sentiment=-0.8, news_sentiment=-0.5, momentum=-0.6)
    high = scoring.composite_score(mentions=90, max_mentions=100, prior_mentions=10,
                                   social_sentiment=0.8, news_sentiment=0.6, momentum=0.7)
    assert 0 <= low["score"] <= 100 and 0 <= high["score"] <= 100
    assert high["score"] > low["score"]


def test_rating_thresholds():
    assert scoring.rating(80) == "Strong Buy"
    assert scoring.rating(62) == "Buy"
    assert scoring.rating(48) == "Watch"
    assert scoring.rating(10) == "Avoid"


def test_degen_detection_and_risk():
    assert degen.is_degen_candidate(price=0.42, mentions=8, degen_mentions=8,
                                    rel_volume=4.0, velocity_spike=True, squeeze_chatter=True)
    assert not degen.is_degen_candidate(price=500, mentions=2, degen_mentions=0,
                                        rel_volume=1.0, velocity_spike=False, squeeze_chatter=False)
    r = degen.risk_score(price=0.42, market_cap=3e7, shares_float=7e7,
                         rel_volume=4.0, chg_1mo=-50, social_sentiment=-0.3)
    assert r["risk_score"] >= 70 and r["risk_tier"] in ("HIGH", "EXTREME")


def test_portfolio_math():
    tmp = tempfile.mkdtemp()
    # point the DB at a temp file
    from stockfinder import db
    db.DB_PATH = os.path.join(tmp, "t.db")
    db.init_db()
    db.add_holding("AAPL", 10, 100.0)
    fake = lambda t: {"ticker": t, "price": 150.0, "day_change_pct": 2.0}
    pf = portfolio.value_portfolio(quote_fn=fake)
    h = pf["holdings"][0]
    assert h["market_value"] == 1500.0
    assert h["unrealized"] == 500.0
    assert abs(h["unrealized_pct"] - 50.0) < 1e-6
    assert pf["totals"]["positions"] == 1


def _fresh_db():
    from stockfinder import db
    d = tempfile.mkdtemp()
    db.DB_PATH = os.path.join(d, "t.db")
    db.init_db()
    return db


def test_log_alert_reports_new_vs_duplicate():
    """Regression: _fire used to diff len(list_alerts()), which silently broke
    past the 200-row query cap and killed cron notifications forever."""
    db = _fresh_db()
    assert db.log_alert("AAPL", "take_profit", "up", 1.0) is True
    assert db.log_alert("AAPL", "take_profit", "up", 1.0) is False  # de-duped
    # still correct when the log is far past the 200-row listing cap
    for i in range(230):
        db.log_alert(f"T{i}", "stop_loss", "down", 1.0)
    assert db.log_alert("BRAND_NEW", "stop_loss", "down", 1.0) is True


def test_prior_mentions_uses_latest_stored_scan():
    """Regression: OFFSET 1 compared against two scans ago, lagging velocity."""
    db = _fresh_db()
    db.save_scan("full", {}, [{"ticker": "GME", "mentions": 5, "score": 50}])
    assert db.prior_mentions("GME") == 5
    db.save_scan("full", {}, [{"ticker": "GME", "mentions": 40, "score": 70}])
    assert db.prior_mentions("GME") == 40   # newest, not the 5 from before


def test_performance_evaluates_forward_returns():
    from datetime import datetime, timedelta, timezone
    from stockfinder.engine import performance
    db = _fresh_db()
    old = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
    with db.get_conn() as conn:
        conn.execute(
            """INSERT INTO signals (ran_at,ticker,score,rating,price,mentions,detail)
               VALUES (?,?,?,?,?,?,?)""", (old, "AAPL", 80, "Strong Buy", 100.0, 9, "{}"))
        conn.execute(
            """INSERT INTO signals (ran_at,ticker,score,rating,price,mentions,detail)
               VALUES (?,?,?,?,?,?,?)""", (old, "XYZ", 46, "Watch", 50.0, 4, "{}"))
    prices = {"AAPL": 150.0, "XYZ": 40.0}
    res = performance.evaluate(lambda t: {"price": prices[t]}, min_age_hours=1)
    by = {b["rating"]: b for b in res["buckets"]}
    assert by["Strong Buy"]["avg_return"] == 50.0      # 100 -> 150
    assert by["Strong Buy"]["win_rate"] == 100.0
    assert by["Watch"]["avg_return"] == -20.0          # 50 -> 40
    assert res["overall"]["total_calls"] == 2
    assert res["overall"]["win_rate"] == 50.0


def test_performance_handles_empty_history():
    from stockfinder.engine import performance
    _fresh_db()
    res = performance.evaluate(lambda t: {"price": 1.0})
    assert res["buckets"] == [] and res["note"]


def test_quote_cache_has_ttl_and_is_clearable():
    """Regression: an unbounded lru_cache froze prices for the process lifetime."""
    from stockfinder.sources import market
    market.clear_cache()
    calls = {"n": 0}

    def fake(_t):
        calls["n"] += 1
        return {"ticker": "X", "price": calls["n"]}

    orig, market._fetch_quote = market._fetch_quote, fake
    try:
        assert market.quote("X")["price"] == 1
        assert market.quote("X")["price"] == 1     # served from cache
        market.clear_cache()
        assert market.quote("X")["price"] == 2     # refetched after clear
        assert market.quote("X", use_cache=False)["price"] == 3
    finally:
        market._fetch_quote = orig
        market.clear_cache()



def test_spearman_and_pearson_math():
    from stockfinder.engine import tuning
    xs = [1, 2, 3, 4, 5]
    assert abs(tuning.pearson(xs, [2, 4, 6, 8, 10]) - 1.0) < 1e-9      # perfect linear
    assert abs(tuning.pearson(xs, [10, 8, 6, 4, 2]) + 1.0) < 1e-9      # perfect inverse
    # monotonic but non-linear: Spearman sees 1.0, Pearson does not
    ys = [1, 4, 9, 16, 100]
    assert abs(tuning.spearman(xs, ys) - 1.0) < 1e-9
    assert tuning.pearson(xs, ys) < 0.98
    assert tuning.spearman([1, 1, 1], [1, 2, 3]) == 0.0                # no variance


def _obs(comp_vals, rets):
    """Build observation rows from a dict of component->list and a return list."""
    from stockfinder.engine import tuning
    out = []
    for i, r in enumerate(rets):
        comps = {c: comp_vals[c][i] for c in tuning.COMPONENTS}
        out.append({"ticker": f"T{i}", "called_at": f"2026-01-{(i % 27) + 1:02d}T00:00:00+00:00",
                    "components": comps, "return_pct": r, "age_days": 5.0,
                    "daily_return_pct": r / 5.0})
    return out


def test_tuner_finds_the_predictive_component():
    """Plant a signal in price_momentum only; the tuner must weight it highest."""
    import random
    from stockfinder.engine import tuning
    rng = random.Random(3)
    n = 120
    rets = [rng.uniform(-20, 20) for _ in range(n)]
    comp = {c: [rng.random() for _ in range(n)] for c in tuning.COMPONENTS}
    # momentum tracks the realised return; everything else stays noise
    comp["price_momentum"] = [min(1, max(0, 0.5 + r / 50 + rng.gauss(0, .05))) for r in rets]
    res = tuning.suggest(_obs(comp, rets),
                         current={c: 0.2 for c in tuning.COMPONENTS})
    assert res["ok"], res.get("reason")
    best = max(res["suggested"], key=res["suggested"].get)
    assert best == "price_momentum", res["suggested"]
    corr = {c["component"]: c["spearman"] for c in res["correlations"]}
    assert corr["price_momentum"] > 0.8
    assert abs(sum(res["suggested"].values()) - 1.0) < 1e-6


def test_tuner_respects_floor_and_shrinkage():
    import random
    from stockfinder.engine import tuning
    rng = random.Random(11)
    n = 400
    rets = [rng.uniform(-20, 20) for _ in range(n)]
    comp = {c: [rng.random() for _ in range(n)] for c in tuning.COMPONENTS}
    comp["price_momentum"] = [min(1, max(0, 0.5 + r / 45)) for r in rets]
    current = {c: 0.2 for c in tuning.COMPONENTS}
    res = tuning.suggest(_obs(comp, rets), current=current)
    # every component keeps at least the floor, even the pure-noise ones
    assert min(res["suggested"].values()) >= tuning.WEIGHT_FLOOR - 1e-6
    # shrinkage caps how far a single run can move
    assert res["step"] <= tuning.MAX_STEP + 1e-9
    moved = abs(res["suggested"]["price_momentum"] - current["price_momentum"])
    assert moved < 0.5, "one run should nudge, not lurch"


def test_tuner_refuses_thin_data():
    import random
    from stockfinder.engine import tuning
    rng = random.Random(5)
    n = 10
    rets = [rng.uniform(-5, 5) for _ in range(n)]
    comp = {c: [rng.random() for _ in range(n)] for c in tuning.COMPONENTS}
    res = tuning.suggest(_obs(comp, rets))
    assert res["ok"] is False and "at least" in res["reason"]
    assert res["suggested"] == res["current"]      # unchanged


def test_tuner_leaves_weights_alone_when_nothing_predicts():
    """All components anti-correlated with returns -> refuse, don't invent a fit."""
    import random
    from stockfinder.engine import tuning
    rng = random.Random(9)
    n = 80
    rets = [rng.uniform(-20, 20) for _ in range(n)]
    comp = {c: [min(1, max(0, 0.5 - r / 45 + rng.gauss(0, .02))) for r in rets]
            for c in tuning.COMPONENTS}
    res = tuning.suggest(_obs(comp, rets))
    assert res["ok"] is False
    assert "positive relationship" in res["reason"]


def test_apply_weights_persists_and_hot_swaps():
    import tempfile as _tf
    from pathlib import Path
    import yaml
    from stockfinder.engine import tuning
    from stockfinder.config import CONFIG

    tmp = Path(_tf.mkdtemp())
    orig_root, tuning.ROOT = tuning.ROOT, tmp
    before = dict(CONFIG["weights"])
    try:
        target = {"mention_volume": .1, "mention_velocity": .1, "social_sentiment": .2,
                  "news_sentiment": .1, "price_momentum": .5}
        out = tuning.apply_weights(target)
        assert out["ok"]
        written = yaml.safe_load((tmp / "config.yaml").read_text())
        assert abs(written["weights"]["price_momentum"] - 0.5) < 1e-6
        # mutated in place, so modules holding a CONFIG reference see it live
        assert abs(CONFIG["weights"]["price_momentum"] - 0.5) < 1e-6
        assert abs(sum(CONFIG["weights"].values()) - 1.0) < 1e-6
    finally:
        tuning.ROOT = orig_root
        CONFIG["weights"].clear(); CONFIG["weights"].update(before)



def test_yahoo_chart_parsing_without_pandas():
    """Market data now parses Yahoo's JSON directly, so no pandas/numpy needed.
    Regression guard: pandas has no wheel on brand-new Pythons and building it
    from source needs MSVC, which broke installs on Python 3.14."""
    import sys
    from stockfinder.sources import market
    market.clear_cache()

    closes = [100.0 + i for i in range(70)]          # steady climb 100 -> 169
    payload = {"chart": {"result": [{
        "meta": {"regularMarketPrice": 169.0, "fiftyTwoWeekHigh": 180.0,
                 "fiftyTwoWeekLow": 90.0},
        "indicators": {"quote": [{"close": closes,
                                  "volume": [1_000_000] * 69 + [3_000_000]}]},
    }]}}

    class FakeResp:
        status_code = 200
        def json(self): return payload

    import requests
    orig = requests.get
    requests.get = lambda *a, **k: FakeResp()
    try:
        q = market.quote("TEST", use_cache=False)
    finally:
        requests.get = orig

    assert q is not None
    assert q["price"] == 169.0
    assert q["year_high"] == 180.0
    assert len(q["spark"]) == 60                      # sparkline series present
    assert abs(q["chg_5d"] - (169 / 164 - 1) * 100) < 1e-6
    assert q["rel_volume"] > 1.0                      # volume spike detected
    assert market.momentum_score(q) > 0               # climbing => positive momentum
    # the whole point: this ran without importing the heavy compiled stack
    assert "pandas" not in sys.modules and "numpy" not in sys.modules


def test_market_handles_garbage_payload():
    from stockfinder.sources import market
    market.clear_cache()

    class Bad:
        status_code = 200
        def json(self): return {"chart": {"result": []}}

    import requests
    orig = requests.get
    requests.get = lambda *a, **k: Bad()
    try:
        assert market.quote("NOPE", use_cache=False) is None
    finally:
        requests.get = orig



def test_reddit_parses_comments_and_dedupes_listings():
    """Comments are where most tickers are named; and the same post appears in
    hot AND rising AND new, so it must not be counted three times."""
    from stockfinder.sources import reddit
    import requests

    listing = {"data": {"children": [
        {"data": {"title": "$GME squeeze", "selftext": "moon", "score": 10,
                  "num_comments": 5, "permalink": "/r/x/1", "created_utc": 1.0}},
    ], "after": None}}
    comments = {"data": {"children": [
        {"data": {"body": "loaded $AMC calls", "score": 7,
                  "permalink": "/r/x/c1", "created_utc": 2.0}},
        {"data": {"body": "[deleted]", "score": 0,
                  "permalink": "/r/x/c2", "created_utc": 3.0}},
    ]}}

    class R:
        status_code = 200
        def __init__(self, payload): self._p = payload
        def json(self): return self._p

    def fake_get(url, **kw):
        return R(comments if "/comments.json" in url else listing)

    orig = requests.get
    requests.get = fake_get
    try:
        out = reddit.fetch_posts(["x"], listings=["hot", "rising", "new"],
                                 limit=10, include_comments=True)
    finally:
        requests.get = orig

    kinds = [p["kind"] for p in out]
    assert "comment" in kinds, "comments must be ingested"
    # the identical submission came back from 3 listings -> kept once
    assert sum(1 for p in out if p["kind"] == "post") == 1
    assert not any("[deleted]" in p["text"] for p in out)


def test_stocktwits_uses_explicit_sentiment_and_tags():
    from stockfinder.sources import stocktwits
    import requests

    payload = {"messages": [
        {"id": 1, "body": "long and strong", "likes": {"total": 3},
         "entities": {"sentiment": {"basic": "Bullish"}},
         "symbols": [{"symbol": "AMD"}]},
        {"id": 2, "body": "this is done", "likes": {"total": 1},
         "entities": {"sentiment": {"basic": "Bearish"}},
         "symbols": [{"symbol": "TSLA"}]},
    ]}

    class R:
        status_code = 200
        def json(self): return payload

    orig = requests.get
    requests.get = lambda *a, **k: R()
    try:
        msgs = stocktwits.symbol_stream("AMD")
    finally:
        requests.get = orig

    assert len(msgs) == 2
    assert msgs[0]["explicit_sentiment"] == "Bullish"
    assert msgs[0]["tagged_symbols"] == ["AMD"]
    assert msgs[1]["tagged_symbols"] == ["TSLA"]


def test_explicit_sentiment_overrides_weak_text_tone():
    """A curt 'long and strong' barely registers on VADER; the author's own
    Bullish tag should still drive the score."""
    from stockfinder.scan import _aggregate_social
    from collections import defaultdict
    from stockfinder.scan import _blank_agg

    agg = defaultdict(_blank_agg)
    _aggregate_social([{
        "kind": "stocktwit", "sub": "stocktwits", "title": "", "text": "adding here",
        "explicit_sentiment": "Bullish", "tagged_symbols": ["AMD"],
        "score": 1, "url": "u"}], set(), agg, "stocktwits")
    assert agg["AMD"]["stocktwits_mentions"] == 1
    assert agg["AMD"]["explicit_bull"] == 1
    assert agg["AMD"]["sentiments"][0] >= 0.55


def test_broad_headlines_are_mined_for_tickers():
    """Regression: market_headlines() existed but was never called, so broad
    news never contributed any ticker discovery."""
    from collections import defaultdict
    from stockfinder.scan import _aggregate_news, _blank_agg

    agg = defaultdict(_blank_agg)
    hits = _aggregate_news([
        {"title": "NVDA beats earnings, raises guidance",
         "summary": "Record revenue", "link": "l1", "source": "Demo"},
        {"title": "Broad market drifts lower", "summary": "no tickers here",
         "link": "l2", "source": "Demo"},
    ], agg)
    assert hits >= 1
    assert agg["NVDA"]["news_mentions"] >= 1
    assert "news" in agg["NVDA"]["sources"]
    assert agg["NVDA"]["headlines"]


def test_depth_presets_widen_the_scan():
    from stockfinder.config import DEPTH_PRESETS
    q, s, d, m = (DEPTH_PRESETS[k] for k in ("quick", "standard", "deep", "max"))
    assert len(q["listings"]) < len(d["listings"]) <= len(m["listings"])
    assert q["include_comments"] is False and s["include_comments"] is True
    assert d["pages"] >= s["pages"] and m["pages"] >= d["pages"]
    assert m["min_mentions"] <= s["min_mentions"]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    passed = 0
    for fn in fns:
        try:
            fn(); print(f"  ✓ {fn.__name__}"); passed += 1
        except AssertionError as e:
            print(f"  ✗ {fn.__name__}  {e}")
        except Exception as e:
            print(f"  ✗ {fn.__name__}  ERROR: {e}")
    print(f"\n{passed}/{len(fns)} tests passed")
    sys.exit(0 if passed == len(fns) else 1)


# ============================================================ v2 tests =====
def test_apify_placeholders_fill_and_splice():
    from stockfinder.sources import apify
    ctx = apify.placeholder_context(["nvda", "tsla"])
    out = apify._fill({"searchTerms": "{cashtags}", "q": "{cashtag_query}",
                       "mixed": ["fixed", "{tickers}"], "d": "{today}"}, ctx)
    assert out["searchTerms"] == ["$NVDA", "$TSLA"]
    assert out["q"] == "$NVDA OR $TSLA"
    assert out["mixed"] == ["fixed", "NVDA", "TSLA"]     # spliced, not nested
    assert len(out["d"]) == 10


def test_apify_normalises_different_actor_schemas():
    from stockfinder.sources import apify
    tweet = {"text": "$NVDA ripping", "likeCount": 10, "retweetCount": 5,
             "url": "https://x.com/a/1", "author": {"userName": "bob"},
             "entities": {"symbols": [{"text": "NVDA"}]}}
    tt = {"text": "buying $GME #stocks", "diggCount": "1.2K", "playCount": 50000,
          "webVideoUrl": "https://tiktok.com/v/1", "authorMeta": {"name": "jay"}}
    rd = {"title": "TSLA DD", "body": "long", "upVotes": 40, "url": "/r/stocks/x",
          "communityName": "r/stocks", "dataType": "comment"}
    a = apify.normalise_social(tweet, "x")
    b = apify.normalise_social(tt, "tiktok")
    c = apify.normalise_social(rd, "reddit")
    assert a["score"] == 20 and a["author"] == "bob" and a["tagged_symbols"] == ["NVDA"]
    assert b["score"] == 1200 and b["views"] == 50000 and b["author"] == "jay"
    assert c["kind"] == "comment" and c["sub"] == "stocks" and c["url"].startswith("https://www.reddit.com")
    assert apify.normalise_social({"foo": 1}, "x") is None


def test_apify_trade_normaliser_handles_congress_and_finviz():
    from stockfinder.sources import apify
    cong = {"Ticker": "NVDA", "Transaction": "Purchase", "First_Name": "Jane",
            "Last_Name": "Doe", "Amount": "$15,001 - $50,000", "Transaction_Date": "2026-11-20"}
    fv = {"ticker": "sofi", "transaction": "Buy", "owner": "Anthony Noto",
          "relationship": "CEO", "value": "471,000", "date": "Dec 05"}
    bad = {"ticker": "not a ticker!!"}
    t1 = apify.normalise_trade(cong, "congress")
    t2 = apify.normalise_trade(fv, "insider")
    assert t1["side"] == "buy" and t1["who"] == "Jane Doe" and abs(t1["amount_usd"] - 32500.5) < 1
    assert t2["ticker"] == "SOFI" and t2["side"] == "buy" and t2["amount_usd"] == 471000
    assert apify.normalise_trade(bad, "insider") is None
    assert apify.normalise_trade({"symbol": "KO", "type": "Sale (Full)"}, "congress")["side"] == "sell"
    real = apify.normalise_trade({"Ticker": "AAPL", "Transaction_Type": "S (partial)", "House": "Senate",
                                  "First_Name": "A", "Last_Name": "B", "Amount_Range": "$1,001 - $15,000"}, "congress")
    assert real["side"] == "sell" and real["role"] == "Senate"
    assert apify.normalise_trade({"Ticker": "NVDA", "Transaction_Type": "P"}, "congress")["side"] == "buy"


def test_apify_cache_roundtrip_and_due_logic():
    _fresh_db()
    from stockfinder import db
    from stockfinder.sources import apify
    job = {"every_minutes": 60}
    assert apify._job_due("j1", job)
    db.apify_save_run("j1", True, 2, None, [{"ticker": "AAA"}])
    assert not apify._job_due("j1", job)
    assert db.apify_last_ok("j1")["items"] == [{"ticker": "AAA"}]
    db.apify_save_run("j1", False, 0, "boom", [])
    assert apify._job_due("j1", job)               # failures retry next time
    assert db.apify_last_ok("j1")["items"] == [{"ticker": "AAA"}]  # last good kept


def test_apewisdom_parse_and_velocity():
    from stockfinder.sources import apewisdom
    rows = apewisdom.parse({"results": [
        {"rank": 1, "ticker": "GME", "name": "GameStop", "mentions": "300",
         "upvotes": 900, "rank_24h_ago": 8, "mentions_24h_ago": "100"},
        {"rank": 2, "ticker": "BTC.X", "mentions": 50, "mentions_24h_ago": 0}]})
    assert rows[0]["mention_change_pct"] == 200.0 and rows[0]["rank_change"] == 7
    assert rows[1]["ticker"] == "BTC" and rows[1]["mention_change_pct"] is None
    assert apewisdom.parse(None) == [] and apewisdom.parse({"oops": 1}) == []


def test_form4_parser_keeps_only_open_market_trades():
    from stockfinder.sources import sec
    xml = """<ownershipDocument><issuer><issuerTradingSymbol>sofi</issuerTradingSymbol></issuer>
      <reportingOwner><reportingOwnerId><rptOwnerName>NOTO ANTHONY</rptOwnerName></reportingOwnerId>
      <reportingOwnerRelationship><isOfficer>1</isOfficer><officerTitle>CEO</officerTitle></reportingOwnerRelationship></reportingOwner>
      <nonDerivativeTable>
        <nonDerivativeTransaction><transactionDate><value>2026-12-01</value></transactionDate>
          <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
          <transactionAmounts><transactionShares><value>10000</value></transactionShares>
          <transactionPricePerShare><value>9.5</value></transactionPricePerShare></transactionAmounts></nonDerivativeTransaction>
        <nonDerivativeTransaction><transactionCoding><transactionCode>M</transactionCode></transactionCoding>
          <transactionAmounts><transactionShares><value>5</value></transactionShares></transactionAmounts></nonDerivativeTransaction>
        <nonDerivativeTransaction><transactionDate><value>2026-12-02</value></transactionDate>
          <transactionCoding><transactionCode>S</transactionCode></transactionCoding>
          <transactionAmounts><transactionShares><value>100</value></transactionShares>
          <transactionPricePerShare><value>10</value></transactionPricePerShare></transactionAmounts></nonDerivativeTransaction>
      </nonDerivativeTable></ownershipDocument>"""
    tr = sec.parse_form4(xml)
    assert [t["side"] for t in tr] == ["buy", "sell"]
    assert tr[0]["ticker"] == "SOFI" and tr[0]["role"] == "CEO" and tr[0]["amount_usd"] == 95000
    assert sec.parse_form4("<not xml") == []


def test_options_chain_summary_flags_unusual_calls():
    from stockfinder.sources import yahoo_plus
    chain = {"optionChain": {"result": [{"quote": {"regularMarketPrice": 100},
        "options": [{"expirationDate": 1, "calls": [
            {"strike": 110, "volume": 5000, "openInterest": 200, "lastPrice": 1.2, "impliedVolatility": 0.8},
            {"strike": 120, "volume": 100, "openInterest": 5000, "lastPrice": 0.3}],
          "puts": [{"strike": 90, "volume": 400, "openInterest": 3000, "lastPrice": 0.9}]}]}]}}
    s = yahoo_plus.summarise_chain(chain)
    assert s["unusual_count"] == 1 and s["unusual"][0]["side"] == "call"
    assert s["unusual"][0]["premium"] == 5000 * 1.2 * 100
    assert s["flow_skew"] > 0.5 and s["call_put_ratio"] == round(5100 / 400, 2)
    assert yahoo_plus.summarise_chain({}) == {}


def test_quote_summary_parser():
    from stockfinder.sources import yahoo_plus
    payload = {"quoteSummary": {"result": [{
        "defaultKeyStatistics": {"shortPercentOfFloat": {"raw": 0.245}, "floatShares": {"raw": 4.2e8}},
        "financialData": {"targetMeanPrice": {"raw": 30.0}, "recommendationMean": {"raw": 2.1},
                          "recommendationKey": "buy", "numberOfAnalystOpinions": {"raw": 9}},
        "price": {"shortName": "GameStop", "marketCap": {"raw": 1.0e10}},
        "calendarEvents": {"earnings": {"earningsDate": [{"raw": 1800000000}]}}}]}}
    f = yahoo_plus.parse_summary(payload)
    assert f["short_pct_float"] == 24.5 and f["shares_float"] == 4.2e8
    assert f["target_mean"] == 30.0 and f["rec_key"] == "buy" and f["earnings_date"] == 1800000000
    assert yahoo_plus.parse_summary({"quoteSummary": {"result": None}}) == {}


def test_smart_money_combines_and_stays_neutral_without_data():
    from stockfinder.engine import smart_money
    empty = smart_money.combine()
    assert empty["smart_money"] == 0.0 and empty["smart_sources"] == 0
    bullish = smart_money.combine(
        insider=[{"side": "buy", "amount_usd": 900_000}, {"side": "buy", "amount_usd": 300_000}],
        flow={"call_volume": 9000, "put_volume": 1000, "flow_skew": 0.8, "unusual_count": 2,
              "unusual_call_premium": 2e6, "unusual_put_premium": 1e5, "call_put_ratio": 9},
        fundamentals={"rec_mean": 1.6, "analysts": 20, "target_mean": 150}, price=100)
    bearish = smart_money.combine(
        insider=[{"side": "sell", "amount_usd": 9e6}] * 6,
        flow={"call_volume": 500, "put_volume": 5000, "flow_skew": -0.8, "unusual_count": 1,
              "unusual_call_premium": 0, "unusual_put_premium": 1e6})
    assert bullish["smart_money"] > 0.4 and bullish["smart_notes"]
    assert bearish["smart_money"] < 0
    assert -1 <= bearish["smart_money"] <= 1


def test_composite_score_includes_smart_money_neutrally():
    base = scoring.composite_score(mentions=10, max_mentions=10, prior_mentions=5,
                                   social_sentiment=.3, news_sentiment=.1, momentum=.2)
    up = scoring.composite_score(mentions=10, max_mentions=10, prior_mentions=5,
                                 social_sentiment=.3, news_sentiment=.1, momentum=.2,
                                 smart_money=0.9)
    assert base["components"]["smart_money"] == 0.5
    assert up["score"] > base["score"]


def test_degen_uses_short_interest_and_dilution():
    assert degen.is_degen_candidate(price=50, mentions=10, degen_mentions=1, rel_volume=1,
                                    velocity_spike=False, squeeze_chatter=False,
                                    short_pct_float=35, unusual_calls=True)
    r = degen.risk_score(price=3, market_cap=1e8, shares_float=None, rel_volume=None,
                         chg_1mo=None, social_sentiment=0, short_pct_float=40, dilution_risk=True)
    assert any("dilution" in x for x in r["risk_reasons"])
    assert any("short" in x for x in r["risk_reasons"])


def test_tuner_backfills_new_components_for_old_history():
    _fresh_db()
    import json
    from stockfinder import db
    from stockfinder.engine import tuning
    old = {"ticker": "OLD", "components": {c: 0.5 for c in tuning.COMPONENTS if c != "smart_money"}}
    with db.get_conn() as conn:
        conn.execute("INSERT INTO signals (scan_id, ran_at, ticker, price, detail) VALUES (1,?,?,?,?)",
                     ("2026-01-01T00:00:00+00:00", "OLD", 10.0, json.dumps(old)))
    obs = tuning.collect_horizon_observations(
        lambda t, called, px: {"return_pct": 10.0, "label_end": "2026-01-15T00:00:00+00:00"})
    assert obs and obs[0]["components"]["smart_money"] == 0.5


def test_fear_greed_and_regime():
    from stockfinder.sources import macro
    fg = macro.parse_fear_greed({"fear_and_greed": {"score": 72.4, "rating": "greed",
                                                    "previous_1_week": 60}})
    assert fg["score"] == 72.4 and fg["rating"] == "Greed" and fg["week_ago"] == 60
    assert macro.parse_fear_greed({}) is None
    tiles = [{"symbol": "^GSPC", "m1": 3.0}, {"symbol": "^VIX", "price": 14},
             {"symbol": "^RUT", "m1": 5.0}]
    assert macro.regime(tiles, fg)["label"] == "Risk-on"


def test_nasdaq_earnings_parser():
    from stockfinder.sources import calendars
    rows = calendars.parse_nasdaq({"data": {"rows": [
        {"symbol": "amd", "name": "AMD", "time": "time-after-hours", "epsForecast": "$0.92",
         "marketCap": "$210,000,000,000"},
        {"symbol": "XYZ", "time": "time-pre-market", "epsForecast": "($0.10)"}]}}, "2026-12-12")
    assert rows[0]["ticker"] == "AMD" and rows[0]["when"] == "AMC" and rows[0]["eps_est"] == 0.92
    assert rows[1]["when"] == "BMO" and rows[1]["eps_est"] == -0.10


def test_market_session_windows():
    from datetime import datetime
    from stockfinder.engine import jobs
    assert jobs.market_session(datetime(2026, 12, 11, 10, 0)) == "open"      # Fri
    assert jobs.market_session(datetime(2026, 12, 11, 7, 0)) == "pre"
    assert jobs.market_session(datetime(2026, 12, 11, 17, 0)) == "post"
    assert jobs.market_session(datetime(2026, 12, 12, 12, 0)) == "closed"    # Sat


def test_settings_save_merges_and_hot_swaps(tmp_path=None):
    import tempfile as _tf
    from pathlib import Path
    import yaml
    from stockfinder import config
    tmp = Path(_tf.mkdtemp())
    orig_root = config.ROOT
    before = {k: dict(v) if isinstance(v, dict) else v for k, v in config.CONFIG.items()}
    config.ROOT = tmp
    try:
        (tmp / "config.yaml").write_text("reddit:\n  post_limit: 33\n")
        config.save_user_config({"schedule": {"auto_scan": True, "every_minutes": 15}})
        written = yaml.safe_load((tmp / "config.yaml").read_text())
        assert written["reddit"]["post_limit"] == 33           # untouched keys survive
        assert written["schedule"]["every_minutes"] == 15
        assert config.CONFIG["schedule"]["auto_scan"] is True  # hot-swapped in place
        assert config.masked("apify_api_abcdef1234") == "••••••••"   # set, but reveals nothing
    finally:
        config.ROOT = orig_root
        for k, v in before.items():
            if isinstance(v, dict):
                config.CONFIG[k].clear(); config.CONFIG[k].update(v)


def test_demo_scan_end_to_end_v2():
    _fresh_db()
    from stockfinder.scan import run_scan
    res = run_scan(demo=True, depth="quick")
    rows = {r["ticker"]: r for r in res["all"]}
    assert res["summary"]["used_demo"] is True
    assert "smart_money" in rows["SOFI"]["components"]
    assert rows["MULN"]["dilution_risk"] is True
    assert rows["GME"]["short_pct_float"] == 24.5


def test_watchlist_target_fires_on_cross_only():
    _fresh_db()
    from stockfinder import db
    from stockfinder.engine import alerts
    db.add_watch("AMD", 150.0, "buy the dip")
    prices = iter([160.0, 155.0, 149.0, 148.0])
    qfn = lambda t: {"price": next(prices)}  # noqa: E731
    assert alerts.evaluate_watchlist(db.list_watch(), qfn) == []     # first look, not near
    assert alerts.evaluate_watchlist(db.list_watch(), qfn) == []     # still above
    hit = alerts.evaluate_watchlist(db.list_watch(), qfn)            # crossed 150
    assert hit and hit[0]["kind"] == "target_hit" and "buy the dip" in hit[0]["message"]
    assert alerts.evaluate_watchlist(db.list_watch(), qfn) == []     # no re-fire below


def test_changes_endpoint_diffs_last_two_scans():
    _fresh_db()
    from fastapi.testclient import TestClient
    from stockfinder import db, server
    base = {"rating": "Watch", "score": 50, "mentions": 4, "price": 10}
    db.save_scan("full", {}, [{**base, "ticker": "AAA"}, {**base, "ticker": "BBB", "rating": "Buy", "score": 62}])
    db.save_scan("full", {}, [{**base, "ticker": "AAA", "rating": "Buy", "score": 63, "mentions": 12},
                              {**base, "ticker": "CCC", "score": 55}])
    d = TestClient(server.app).get("/api/changes").json()
    assert d["ready"] and d["upgrades"][0]["ticker"] == "AAA" and d["upgrades"][0]["from"] == "Watch"
    assert d["surges"][0]["ticker"] == "AAA"
    assert [x["ticker"] for x in d["new"]] == ["CCC"]
    assert d["dropped"][0]["ticker"] == "BBB"


# ============================================================ v2.1 tests ====
def test_source_backtest_finds_edge_and_respects_live_scans():
    from datetime import datetime, timezone
    from stockfinder.engine import source_backtest as sb
    rows, prices = [], {}
    dt = datetime(2026, 1, 1, tzinfo=timezone.utc)
    # scan 1 (pre-X era: no x_mentions field) + scan 2 with X live
    for i in range(40):
        tk = f"T{i}"
        on_x = i % 2 == 0
        rows.append({"scan_id": 2, "ticker": tk, "dt": dt, "price_then": 10.0,
                     "d": {"x_mentions": 5 if on_x else 0, "serious_mentions": 1,
                           "degen_mentions": 0, "stocktwits_mentions": 0}})
        prices[tk] = 12.0 + (i % 5) * 0.1 if on_x else 9.5 + (i % 5) * 0.1
    for i in range(20):
        rows.append({"scan_id": 1, "ticker": f"OLD{i}", "dt": dt, "price_then": 10.0,
                     "d": {"serious_mentions": 1, "degen_mentions": 0}})
        prices[f"OLD{i}"] = 10.0
    res = sb.analyse_rows(rows, prices)
    x = next(s for s in res["sources"] if s["key"] == "x")
    assert x["present"]["n"] == 20 and x["absent"]["n"] == 20      # OLD* rows excluded
    assert x["edge"] > 20 and x["verdict"] in ("early", "predictive")
    tt = next(s for s in res["sources"] if s["key"] == "tiktok")
    assert tt["verdict"] == "not enough data"


def test_source_backtest_clips_meme_rockets():
    from datetime import datetime, timezone
    from stockfinder.engine import source_backtest as sb
    rows = [{"scan_id": 1, "ticker": "MOON", "dt": datetime.now(timezone.utc),
             "price_then": 1.0, "d": {}}]
    sb.analyse_rows(rows, {"MOON": 50.0})
    assert rows[0]["ret"] == 300.0


def test_earnings_window_move_and_straddle():
    from stockfinder.sources import earnings_moves as em
    closes = [("2026-11-17", 100.0), ("2026-11-18", 101.0), ("2026-11-20", 110.0)]
    assert em.window_move(closes, "2026-11-19") == round((110 / 101 - 1) * 100, 2)
    assert em.window_move(closes, "2026-11-25") is None
    chain = {"optionChain": {"result": [{"quote": {"regularMarketPrice": 100.2},
        "options": [{"expirationDate": 1800000000,
                     "calls": [{"strike": 100, "bid": 4.0, "ask": 4.4}, {"strike": 105, "bid": 2, "ask": 2.2}],
                     "puts": [{"strike": 100, "bid": 3.6, "ask": 4.0}, {"strike": 95, "lastPrice": 1.5}]}]}]}}
    s = em.straddle_from_chain(chain)
    assert s["strike"] == 100 and s["straddle"] == 8.0
    assert s["implied_move_pct"] == round(8.0 / 100.2 * 100, 2)
    assert em.straddle_from_chain({}) is None


def test_earnings_surprise_parser():
    from stockfinder.sources import earnings_moves as em
    rows = em.parse_surprises({"data": {"earningsSurpriseTable": {"rows": [
        {"fiscalQtrEnd": "Sep 2026", "dateReported": "11/04/2026", "eps": "0.92",
         "consensusForecast": "0.88", "percentageSurprise": "4.55"},
        {"dateReported": "bad"}]}}})
    assert rows == [{"date": "2026-11-04", "eps": 0.92, "eps_est": 0.88, "surprise_pct": 4.55}]
    assert em.parse_surprises(None) == []


def test_earnings_snapshot_upsert_then_settle():
    _fresh_db()
    from stockfinder import db
    db.earnings_snapshot_upsert("AMD", "2026-01-05", "AMC", 100, 7.0, 6.0)
    db.earnings_snapshot_upsert("AMD", "2026-01-05", "AMC", 101, 7.5, 6.0)   # updates pre-report
    rows = db.earnings_unsettled(before="2026-02-01")
    assert len(rows) == 1 and rows[0]["implied_pct"] == 7.5
    db.earnings_settle(rows[0]["id"], -9.3)
    db.earnings_snapshot_upsert("AMD", "2026-01-05", "AMC", 90, 1.0, 6.0)    # frozen once settled
    done = db.earnings_settled()
    assert done[0]["actual_pct"] == -9.3 and done[0]["implied_pct"] == 7.5


def test_rotation_states_and_change_only_alerts():
    _fresh_db()
    from stockfinder.engine import rotation
    pulse = {"indexes": [{"symbol": "^GSPC", "w1": 1.0, "m1": 2.0}],
             "sectors": [{"symbol": "SMH", "label": "Semis", "w1": 5.0, "m1": 6.0},
                         {"symbol": "XLU", "label": "Utilities", "w1": -2.0, "m1": -1.0},
                         {"symbol": "XLE", "label": "Energy", "w1": 4.0, "m1": -2.0},
                         {"symbol": "XLF", "label": "Financials", "w1": 1.5, "m1": 2.5}]}
    states = {r["symbol"]: r["state"] for r in rotation.compute(pulse, threshold=2.5)}
    assert states == {"SMH": "inflow", "XLU": "outflow", "XLE": "reversal_up", "XLF": "neutral"}
    first = rotation.check(pulse)
    assert {e["symbol"] for e in first} == {"SMH", "XLU", "XLE"}
    assert rotation.check(pulse) == []          # unchanged → no repeat alerts
    assert "flowing IN" in rotation.describe(first[0]) or "OUT" in rotation.describe(first[0]) \
        or "UP" in rotation.describe(first[0])


def test_apify_async_run_keeps_partial_results_on_timeout(monkeypatch):
    from stockfinder.sources import apify
    from stockfinder import config
    monkeypatch.setitem(config.CONFIG["apify"], "token", "apify_api_test")
    monkeypatch.setattr(apify.time, "sleep", lambda s: None)

    class R:
        def __init__(self, code, body): self.status_code, self._b, self.text = code, body, ""
        def json(self): return self._b
    calls = {"n": 0}

    def fake_post(url, **kw):
        assert url.endswith("/acts/someone~actor/runs")
        assert kw["params"]["maxItems"] == 5
        return R(201, {"data": {"id": "run1", "defaultDatasetId": "ds1", "status": "RUNNING"}})

    def fake_get(url, **kw):
        if "actor-runs" in url:
            calls["n"] += 1
            return R(200, {"data": {"status": "RUNNING" if calls["n"] < 3 else "TIMED-OUT"}})
        return R(200, [{"text": "$NVDA"}, {"text": "$TSLA"}, "junk"])
    monkeypatch.setattr(apify.requests, "post", fake_post)
    monkeypatch.setattr(apify.requests, "get", fake_get)
    items = apify.run_actor("someone/actor", {}, max_items=5, timeout_secs=30)
    assert [i["text"] for i in items] == ["$NVDA", "$TSLA"] and calls["n"] == 3


def test_new_endpoints_respond_in_demo_mode():
    _fresh_db()
    from fastapi.testclient import TestClient
    from stockfinder import server
    server.DEMO_MODE = True
    try:
        c = TestClient(server.app)
        r = c.get("/api/rotation").json()
        assert any(s["state"] == "inflow" for s in r["sectors"]) and r["log"]
        m = c.post("/api/earnings/moves", json={"rows": [{"ticker": "AMD", "date": "2026-12-12", "when": "AMC"}]}).json()
        assert m["moves"][0]["ratio"] is not None
        res = c.get("/api/earnings/results").json()
        assert res["count"] == 3 and res["moved_more_pct"] is not None
        bt = c.get("/api/backtest/sources").json()
        assert "sources" in bt or "note" in bt
    finally:
        server.DEMO_MODE = False


# ---------------------------------------------------------------- v2.3 speed ---
def test_swr_cache_serves_stale_then_refreshes(tmp_path, monkeypatch):
    import time as _t
    from stockfinder import cache
    calls = []

    def fn():
        calls.append(1)
        return {"n": len(calls)}
    key = "t:swr:%f" % _t.time()
    assert cache.get(key, 60, fn) == {"n": 1}          # miss -> computed
    assert cache.get(key, 60, fn) == {"n": 1}          # fresh hit -> no call
    assert len(calls) == 1
    cache.invalidate(key)
    assert cache.get(key, 60, fn) == {"n": 1}          # stale -> old value instantly
    for _ in range(50):
        if len(calls) == 2:
            break
        _t.sleep(0.02)
    _t.sleep(0.05)
    assert cache.get(key, 60, fn) == {"n": 2}          # background refresh landed


def test_slim_rows_drop_heavy_fields_keep_list_fields():
    from stockfinder import server
    row = {"ticker": "AAA", "score": 70, "sample_posts": [1], "news": [2], "components": {"x": 1},
           "insider_trades": [3], "congress_trades": [4], "risk_reasons": ["r"],
           "spark": [1.23456, 2.0], "subs": ["wsb"]}
    s = server._slim(row)
    assert "sample_posts" not in s and "news" not in s and "components" not in s
    assert s["subs"] == ["wsb"] and s["spark"] == [1.23, 2.0] and s["score"] == 70
    assert server._slim_degen(row)["risk_reasons"] == ["r"]
    assert row["news"] == [2]                           # original untouched


def test_holdings_need_a_real_ticker(monkeypatch, tmp_path):
    import pytest
    from stockfinder import db
    from stockfinder.engine import portfolio
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    db.init_db()
    for bad in ("X'><img src=x>", "", "A B", "WAYTOOLONGTICKER"):
        with pytest.raises(ValueError):
            db.add_holding(bad, 1, 1)
    res = portfolio.import_csv("ticker,shares,cost\nBRK.B,1,400\n$btc-usd,1,60000\n\"X'><b>\",1,1\n")
    assert res == {"added": 2, "skipped": 1}
    assert {h["ticker"] for h in db.list_holdings()} == {"BRK.B", "BTC-USD"}
