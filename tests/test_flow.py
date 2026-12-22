"""Smart money and earnings depth: option maths, payoffs, insider and Congress
records, confluence and earnings reactions.

Offline with a temp SQLite per test. Expected values are worked out by hand or
taken from Hull's "Options, Futures, and Other Derivatives"."""
import math
import os
import tempfile
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from stockfinder import cache, db, server
from stockfinder.engine import earnings_lab as el
from stockfinder.engine import flow
from stockfinder.engine import options_lab as ol
from stockfinder.sources import apify, earnings_moves, sec

TODAY = date(2026, 12, 21)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    old = db.DB_PATH
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    monkeypatch.setattr(server, "DEMO_MODE", True)
    ol.clear()
    flow._closes.clear()
    cache.invalidate("demo:flow:", "live:flow:")
    cache.clear() if hasattr(cache, "clear") else None
    yield
    db.DB_PATH = old


# ========================================================= Black-Scholes ===
def test_bs_matches_hull_and_parity():
    assert ol.bs_price("call", 42, 40, .5, .10, .20) == pytest.approx(4.76, abs=.005)
    assert ol.bs_price("put", 42, 40, .5, .10, .20) == pytest.approx(0.81, abs=.005)
    for k in (60, 100, 150):
        c, p = (ol.bs_price(x, 100, k, .7, .05, .4, .02) for x in ("call", "put"))
        assert c - p == pytest.approx(100 * math.exp(-.02 * .7) - k * math.exp(-.05 * .7), abs=1e-9)


def test_greeks_match_hull_and_finite_differences():
    a = (49, 50, 20 / 52, .05, .20)
    g = ol.bs_greeks("call", *a)
    assert g["delta"] == pytest.approx(.522, abs=.001) and g["gamma"] == pytest.approx(.066, abs=.001)
    assert g["vega"] * 100 == pytest.approx(12.1, abs=.05) and g["theta"] * 365 == pytest.approx(-4.31, abs=.01)
    for kind in ("call", "put"):
        s, k, t, r, v = a
        f = lambda s=s, t=t, v=v: ol.bs_price(kind, s, k, t, r, v, .03)  # noqa: E731
        g = ol.bs_greeks(kind, *a, .03)
        assert g["delta"] == pytest.approx((f(s=s + .01) - f(s=s - .01)) / .02, abs=1e-4)
        assert g["vega"] == pytest.approx((f(v=v + .005) - f(v=v - .005)), abs=1e-4)
        assert g["theta"] == pytest.approx((f(t=t - .001) - f(t=t + .001)) / .002 / 365, abs=1e-4)


def test_implied_vol_round_trip_and_impossible_prices():
    for kind, k, v in (("call", 120, .35), ("put", 80, .9), ("call", 100, .12)):
        px = ol.bs_price(kind, 100, k, .25, .04, v)
        assert ol.implied_vol(kind, px, 100, k, .25, .04) == pytest.approx(v, abs=1e-4)
    assert ol.implied_vol("call", 5, 100, 90, .25, .04) is None       # below intrinsic
    assert ol.implied_vol("call", 101, 100, 90, .25, .04) is None     # above the stock itself


# ================================================================ chains ===
NOW = datetime(2026, 12, 21, 21, 0, tzinfo=timezone.utc)              # 4 PM ET


def chain(days=30, spot=100.0, vol=.4, strikes=range(70, 131, 5), oi=lambda k, side: 100, junk=False):
    exp = (NOW + timedelta(days=days)).date()
    t = days / 365

    def side(kind):
        out = []
        for k in strikes:
            px = ol.bs_price(kind, spot, k, t, .04, vol)
            out.append({"strike": k, "bid": 0 if junk else px * .99, "ask": 0 if junk else px * 1.01, "lastPrice": px,
                        "volume": 10, "openInterest": oi(k, kind), "impliedVolatility": 1e-5 if junk else vol})
        return out
    ts = int(datetime(exp.year, exp.month, exp.day, tzinfo=timezone.utc).timestamp())
    return {"optionChain": {"result": [{"quote": {"regularMarketPrice": spot}, "expirationDates": [ts],
                                        "options": [{"expirationDate": ts, "calls": side("call"), "puts": side("put")}]}]}}


def test_chain_recovers_the_volatility_it_was_built_with():
    e = ol.expiry_stats(ol.parse_chain(chain()), NOW, .04)
    assert e["days"] == pytest.approx(30, abs=.1)
    assert e["atm_iv"] == pytest.approx(40, abs=.3) and abs(e["skew25"]) < .5
    assert e["forward"] == pytest.approx(100 * math.exp(.04 * 30 / 365), abs=.05)
    # an at-the-money straddle is worth about 0.8 standard deviations
    assert e["move_pct"] / e["sd_pct"] == pytest.approx(.8, abs=.02)


def test_junk_chains_give_blanks_not_nonsense():
    for bad in (None, {}, {"optionChain": {"result": []}}, {"optionChain": {"result": [{"quote": {}}]}}):
        assert ol.parse_chain(bad) is None
    e = ol.expiry_stats(ol.parse_chain(chain(junk=True)), NOW, .04)
    assert e["atm_iv"] is None and e["quoted_pct"] == 0 and e["skew25"] is None
    assert ol.expiry_stats(ol.parse_chain(chain(days=-3)), NOW) is None


def test_max_pain_by_hand():
    rows = [{"k": k, "c": {"oi": c}, "p": {"oi": p}} for k, c, p in ((90, 10, 0), (100, 20, 20), (110, 0, 30))]
    # settle 90: puts 20*10 + 30*20 = 800; settle 100: calls 100 + puts 300 = 400; settle 110: calls 200 + 200 = 400
    assert ol.max_pain(rows) == 100
    assert ol.max_pain([{"k": 90, "c": {"oi": 0}, "p": None}]) is None


def test_walls_sit_on_their_own_side_of_the_price():
    big = {("call", 115): 900, ("put", 85): 800, ("call", 80): 5000}
    e = ol.expiry_stats(ol.parse_chain(chain(oi=lambda k, s: big.get((s, k), 50))), NOW, .04)
    assert e["call_wall"] == 115 and e["put_wall"] == 85


def test_iv30_and_window_iv_use_total_variance():
    exps = [{"days": 20, "t": 20 / 365, "atm_iv": 30.0}, {"days": 40, "t": 40 / 365, "atm_iv": 40.0}]
    # variance-days: .09*20 = 1.8 and .16*40 = 6.4, so 4.1 at 30 days
    assert ol.iv_at_days(exps) == pytest.approx(100 * math.sqrt(4.1 / 30), abs=.01)
    assert ol.forward_ivs(exps) == [30.0, pytest.approx(100 * math.sqrt(4.6 / 20), abs=.01)]
    assert ol.iv_at_days([{"days": 200, "atm_iv": 30.0}]) is None
    falling = [{"t": .05, "atm_iv": 90.0}, {"t": .06, "atm_iv": 40.0}]
    assert ol.forward_ivs(falling)[1] is None


def test_dealer_gamma_sign_follows_the_stated_assumption():
    def net(side):
        e = ol.expiry_stats(ol.parse_chain(chain(oi=lambda k, s: 100 if s == side else 0)), NOW, .04)
        return ol.dealer_gamma([e], 100)
    assert net("call")["net_per_1pct"] > 0 > net("put")["net_per_1pct"] and net("call")["assumption"]


def test_iv_rank_waits_for_enough_days():
    few = ol.iv_rank([{"iv30": 30.0}] * 19, 35)
    assert few["days"] == 19 and few["rank"] is None
    r = ol.iv_rank([{"iv30": 20.0 + i} for i in range(21)], 25)       # 20..40
    assert r["rank"] == 25 and r["percentile"] == pytest.approx(100 * 5 / 21, abs=.1)


def test_iv_history_keeps_one_row_a_day():
    ol.save_iv("nvda", "2026-12-18", 40, 30, 100)
    ol.save_iv("NVDA", "2026-12-18", 42, 31, 101)
    ol.save_iv("NVDA", "2026-12-21", 44, 31, 102)
    assert [(h["day"], h["iv30"]) for h in ol.iv_history("NVDA")] == [("2026-12-18", 42), ("2026-12-21", 44)]


def test_demo_analysis_is_never_saved():
    d = ol.analyse("NVDA")
    assert d["available"] and d["demo"] and d["iv_history"]
    assert ol.iv_history("NVDA") == [] and ol.snapshot_iv("NVDA") is False


# =============================================================== payoffs ===
def L(kind, side, strike, price, qty=1, iv=None):
    return {"kind": kind, "side": side, "strike": strike, "price": price, "qty": qty, "iv": iv}


def pay(*legs, **kw):
    return ol.payoff(100, list(legs), kw.pop("days", 30), kw.pop("iv", 40), rate=4, **kw)


@pytest.mark.parametrize("legs,name,be,gain,loss", [
    ([L("call", 1, 100, 4)], "Long call", [104], None, -400),
    ([L("put", 1, 100, 4)], "Long put", [96], 9600, -400),
    ([L("call", -1, 100, 4)], "Uncovered short call", [104], 400, None),
    ([L("stock", 1, None, 100), L("call", -1, 105, 2)], "Covered call", [98], 700, -9800),
    ([L("stock", 1, None, 100), L("put", 1, 95, 2)], "Protective put", [102], None, -700),
    ([L("call", 1, 100, 4), L("call", -1, 110, 1)], "Bull call spread", [103], 700, -300),
    ([L("put", 1, 100, 4), L("put", -1, 90, 1)], "Bear put spread", [97], 700, -300),
    ([L("call", 1, 100, 4), L("put", 1, 100, 3)], "Long straddle", [93, 107], None, -700),
    ([L("put", 1, 85, 1), L("put", -1, 90, 2), L("call", -1, 110, 2), L("call", 1, 115, 1)], "Iron condor", [88, 112], 200, -300),
])
def test_known_payoffs(legs, name, be, gain, loss):
    r = pay(*legs)
    assert r["name"] == name and r["breakevens"] == pytest.approx(be)
    assert r["max_gain"] == gain and r["gain_unlimited"] == (gain is None)
    assert r["max_loss"] == loss and r["loss_unlimited"] == (loss is None)


def test_probability_of_profit_against_the_closed_form():
    r = pay(L("call", 1, 100, 4))
    v, t = .4, 30 / 365
    want = ol.ncdf((math.log(100 / 104) + (.04 - v * v / 2) * t) / (v * math.sqrt(t)))
    assert r["pop"] == pytest.approx(100 * want, abs=.1)
    assert pay(L("call", -1, 100, 4))["pop"] == pytest.approx(100 - r["pop"], abs=.15)
    assert pay(L("call", 1, 100, 4), hv=20)["pop_hv"] < r["pop"]


def test_time_and_volatility_sliders():
    px = ol.bs_price("call", 100, 100, 30 / 365, .04, .4)
    leg = L("call", 1, 100, px, iv=40)
    assert pay(leg)["value_now"] == pytest.approx(0, abs=.5)
    assert pay(leg, forward_days=15)["value_now"] < -50
    assert pay(leg, iv_shift=-40)["value_now"] < -50 < 50 < pay(leg, iv_shift=40)["value_now"]
    end = pay(leg, forward_days=30)
    assert all(a == pytest.approx(b, abs=.02) for _, a, b in end["curve"])


def test_uncovered_calls_are_called_out_and_covered_ones_are_not():
    text = lambda r: " ".join(r["notes"]).lower()  # noqa: E731
    assert "no upper limit" in text(pay(L("call", -1, 110, 1)))
    assert "no upper limit" not in text(pay(L("stock", 1, None, 100), L("call", -1, 110, 1)))
    assert "no upper limit" in text(pay(L("stock", 1, None, 100), L("call", -1, 110, 1, qty=2)))


@pytest.mark.parametrize("legs", [None, [], ["x"], [L("bond", 1, 100, 1)], [L("call", 2, 100, 1)], [L("call", 1, 0, 1)],
                                  [L("call", 1, 100, -1)], [L("call", 1, 100, float("nan"))], [L("call", 1, 100, 1, qty=1.5)],
                                  [L("call", 1, 100, 1)] * 9])
def test_bad_legs_are_refused(legs):
    with pytest.raises(ol.LabError):
        ol.payoff(100, legs, 30, 40)


# ================================================================ Form 4 ===
def form4(code="P", shares=1000, after=5000, box="", note="", extra=""):
    ad = "A" if code == "P" else "D"
    return f"""<ownershipDocument><issuer><issuerTradingSymbol>SOFI</issuerTradingSymbol></issuer>{box}
<reportingOwner><reportingOwnerId><rptOwnerName>DOE JANE</rptOwnerName></reportingOwnerId>
<reportingOwnerRelationship><isDirector>1</isDirector></reportingOwnerRelationship></reportingOwner>
<nonDerivativeTable><nonDerivativeTransaction><transactionDate><value>2026-12-01</value></transactionDate>
<transactionCoding><transactionCode>{code}</transactionCode><footnoteId id="F1"/></transactionCoding>
<transactionAmounts><transactionShares><value>{shares}</value></transactionShares>
<transactionPricePerShare><value>10</value></transactionPricePerShare>
<transactionAcquiredDisposedCode><value>{ad}</value></transactionAcquiredDisposedCode></transactionAmounts>
<postTransactionAmounts><sharesOwnedFollowingTransaction><value>{after}</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
<ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature>
</nonDerivativeTransaction></nonDerivativeTable>{extra}<footnotes><footnote id="F1">{note}</footnote></footnotes></ownershipDocument>"""


def test_form4_stake_change():
    b = sec.parse_form4(form4())[0]
    assert b["owned_after"] == 5000 and b["stake_change_pct"] == 25 and b["ownership"] == "direct"      # 4000 → 5000
    s = sec.parse_form4(form4("S", 1000, 3000))[0]
    assert s["side"] == "sell" and s["stake_change_pct"] == -25                                           # 4000 → 3000
    n = sec.parse_form4(form4("P", 1000, 1000))[0]
    assert n["new_position"] is True and n["stake_change_pct"] is None


def test_form4_trading_plan_evidence():
    plan = lambda **k: sec.parse_form4(form4("S", **k))[0]["plan_10b5_1"]  # noqa: E731
    assert plan() is None
    assert plan(box="<aff10b5One>1</aff10b5One>") is True and plan(box="<aff10b5One>0</aff10b5One>") is False
    assert plan(note="Sold under a Rule 10b5-1 trading plan adopted in May.") is True
    assert plan(note="This sale was not made pursuant to a 10b5-1 plan.") is None


def test_form4_sale_tied_to_an_option_exercise():
    m = "<derivativeTable><derivativeTransaction><transactionCoding><transactionCode>M</transactionCode></transactionCoding></derivativeTransaction></derivativeTable>"
    assert sec.parse_form4(form4("S", extra=m))[0]["with_exercise"] is True
    assert sec.parse_form4(form4("S"))[0]["with_exercise"] is False


def test_report_dates_from_8k_acceptance_times():
    subs = {"filings": {"recent": {
        "form": ["8-K", "8-K", "8-K", "10-Q", "8-K"], "items": ["2.02,9.01", "2.02", "5.02", "", "2.02"],
        "filingDate": ["2026-10-28", "2026-07-22", "2026-07-01", "2026-06-30", "2026-04-22"],
        "acceptanceDateTime": ["2026-10-27T20:05:00.000Z", "2026-07-22T10:45:00.000Z", "", "", "2026-04-22T16:00:00.000Z"]}}}
    assert sec.parse_report_dates(subs) == [
        {"date": "2026-10-27", "when": "AMC"},          # 4:05 PM ET, though filed under the next day
        {"date": "2026-07-22", "when": "BMO"}, {"date": "2026-04-22", "when": ""}]
    assert sec.parse_report_dates(None) == [] == sec.parse_report_dates({"filings": {}})


def test_congress_feed_keeps_both_dates():
    row = {"ticker": "NVDA", "type": "Purchase", "representative": "A B", "amount": "$1,001 - $15,000"}
    a = apify.normalise_trade({**row, "transactionDate": "2026-10-01", "disclosure_date": "2026-11-20"}, "congress")
    assert a["date"] == "2026-10-01" and a["disclosed"] == "2026-11-20" and a["trade_date_known"]
    b = apify.normalise_trade({**row, "disclosure_date": "2026-11-20"}, "congress")
    assert b["date"] == "2026-11-20" and b["trade_date_known"] is False


# =============================================================== records ===
def T(who="Jane Doe", day="2026-12-01", side="buy", tk="SOFI", usd=1000.0, **kw):
    return {"ticker": tk, "who": who, "date": day, "side": side, "amount_usd": usd, "shares": usd / 10, "price": 10,
            "source": "sec", "role": "Director", **kw}


def test_events_merge_fills_and_feeds():
    ev = flow.to_events([T(usd=1000, owned_after=5100), T(usd=2000, owned_after=5300),
                         T("DOE JANE A", usd=3000, source="finviz")], TODAY)
    assert len(ev) == 1 and ev[0]["usd"] == 3000 and ev[0]["fills"] == 2 and ev[0]["source"] == "sec"
    assert ev[0]["stake_change_pct"] == 6.0             # 5000 → 5300
    assert flow.to_events([T(day="2027-01-05"), T(day="?"), T(side="hold"), T(who="")], TODAY) == []
    assert flow.parse_day("Dec 30", TODAY) == "2025-12-30" and flow.parse_day("12/05/2026") == "2026-12-05"


def test_clusters_need_two_people_within_the_window():
    c = flow.clusters(flow.to_events([T("Jane Doe", "2026-10-01"), T("John Roe", "2026-10-31")], TODAY))
    assert len(c) == 1 and c[0]["n"] == 2 and (c[0]["start"], c[0]["end"]) == ("2026-10-01", "2026-10-31")
    assert flow.clusters(flow.to_events([T("Jane Doe", "2026-10-01"), T("John Roe", "2026-11-01")], TODAY)) == []
    assert flow.clusters(flow.to_events([T(day="2026-10-01"), T(day="2026-10-05")], TODAY)) == []
    assert flow.clusters(flow.to_events([T("A Bee", side="sell"), T("C Dee", side="sell")], TODAY)) == []


def test_conviction_orders_trades_sensibly():
    base = {"side": "buy", "role": "Director", "usd": 50_000, "stake_change_pct": 1}
    sc = lambda **k: flow.conviction({**base, **k}, [])["score"]  # noqa: E731
    assert sc(role="CEO", usd=2e6, stake_change_pct=30) > sc() > 0 > sc(side="sell")
    assert sc(side="sell") < sc(side="sell", with_exercise=True) < sc(side="sell", plan=True) <= 0
    assert flow.role_weight("Executive Vice President")[0] < flow.role_weight("President & CEO")[0]


def test_monthly_net_covers_empty_months():
    m = flow.months_net(flow.to_events([T(usd=500), T("John Roe", "2026-10-02", "sell", usd=200)], TODAY), 3, TODAY)
    assert m == [["2026-10", 0, 200], ["2026-11", 0, 0], ["2026-12", 500, 0]]


def weekdays(n, start=date(2026, 1, 5)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def test_returns_since_trade_and_since_public():
    days = weekdays(100)
    px = [100.0] * 5 + [110.0] * 5 + [121.0] * 90
    spy = [100.0] * 10 + [105.0] * 90
    e = {"date": days[2], "disclosed": days[6], "date_known": True}
    m = flow.price_marks(e, (days, px), (days, spy))
    assert m["since"] == 21 and m["since_x"] == 16
    assert m["pub"] == 10 and m["pub_x"] == 5            # entry is the close after disclosure
    assert m["fwd"] == 10 and m["lag"] == 6              # calendar days
    late = flow.price_marks({**e, "disclosed": days[60]}, (days, px), (days, spy))
    assert late["pub"] == 0 and late["fwd"] is None      # three months haven't passed
    unknown = flow.price_marks({**e, "date_known": False}, (days, px), (days, spy))
    assert unknown["since"] is None and unknown["lag"] is None and unknown["pub"] == 10
    assert flow.price_marks({**e, "date": "2020-01-02"}, (days, px), (days, spy))["since"] is None


def test_member_record_measures_buys_only():
    xs = [{"who": "Rep. X", "key": "x", "role": "House", "ticker": t, "side": s, "usd": 10, "date": "2026-10-01",
           "lag": lag, "since_x": r, "pub_x": r, "fwd_x": None}
          for t, s, lag, r in (("A", "buy", 10, 4.0), ("A", "buy", 50, -2.0), ("B", "sell", 46, 99.0))]
    v = flow.member_view(xs, {"A": "Tech"})
    assert v["since"] == {"n": 2, "mean": 1.0, "median": 1.0, "hit": 50}
    assert v["lag"] == 46 and v["late"] == 2 and v["top"][0] == ("A", 2) and v["fwd"]["n"] == 0
    assert dict(v["sectors"]) == {"Tech": 2, "Unknown": 1}


def test_agreement():
    a = lambda *x: flow.agreement(dict(zip(flow.CHANNELS, [None if v is None else {"x": v} for v in x])))  # noqa: E731
    assert a(.5, .3, None, 0)["kind"] == "bull" and a(-.5, -.3, None, None)["kind"] == "bear"
    assert a(.5, -.3, None, None)["kind"] == "conflict" and a(.5, None, 0, None)["kind"] == "single"
    assert a(.1, -.1, None, None)["kind"] == "flat" and a(.5, .3, None, None)["covered"] == 2


def test_stored_trades_improve_but_never_degrade():
    full, part = flow.to_events([T(usd=3000)], TODAY), flow.to_events([T(usd=1000, source="finviz")], TODAY)
    assert flow.remember("insider", part) == 1 and flow.remember("insider", full) == 1
    assert flow.remember("insider", part) == 0
    assert [e["usd"] for e in flow.recall("insider", "SOFI")] == [3000]


# ============================================================== earnings ===
def ebars(closes, opens=None):
    return [{"t": d, "o": (opens or {}).get(i, c), "h": c, "l": c, "c": c, "v": 1} for i, (d, c) in enumerate(zip(weekdays(len(closes)), closes))]


def test_reaction_uses_the_right_session():
    cl = [100.0] * 11 + [110.0, 121.0] + [133.1] * 30
    bars, spy = ebars(cl, {11: 104.0, 12: 115.5}), ebars([50.0] * len(cl))
    day = bars[11]["t"]
    bmo, amc, unk = (el.reaction(bars, spy, day, w) for w in ("BMO", "AMC", ""))
    assert (bmo["gap"], bmo["move"], bmo["reaction_day"]) == (4, 10, day)
    assert (amc["gap"], amc["move"], amc["reaction_day"]) == (5, 10, bars[12]["t"])
    assert unk["move"] == 21 and unk["gap"] is None and unk["reaction_day"] is None
    assert bmo["drift5"] == 21 == bmo["drift5_x"] and bmo["runup10"] == 0


def test_unfinished_windows_stay_blank():
    bars = ebars([100.0] * 14)
    r = el.reaction(bars, bars, bars[11]["t"], "BMO")
    assert r["move"] == 0 and r["drift5"] is None and r["drift20_x"] is None
    assert el.reaction(bars, bars, bars[13]["t"], "AMC") is None       # tomorrow hasn't happened
    assert el.reaction(bars, bars, "2027-06-01", "BMO") is None


def test_merge_reports():
    got = el.merge_reports([{"date": "2026-10-27", "when": "AMC"}, {"date": "2026-10-05", "when": "BMO"}, {"date": "2026-07-22", "when": ""}],
                           [{"date": "2026-10-28", "eps": 1.1, "eps_est": 1.0, "surprise_pct": 10.0}, {"date": "2026-04-22", "eps": 1, "eps_est": 1, "surprise_pct": 0}], "BMO")
    assert [(r["date"], r["when"]) for r in got] == [("2026-10-27", "AMC"), ("2026-07-22", "BMO"), ("2026-04-22", "BMO")]
    assert got[0]["eps"] == 1.1 and "timing_assumed" not in got[0] and got[1]["timing_assumed"]


def test_summary_counts():
    rows = [{"move": m, "surprise_pct": s, "gap": g, "runup10": None, "drift5_x": d}
            for m, s, g, d in ((-5, 3, -6, -1), (8, 2, 4, 2), (2, -1, 1, -3), (-4, -2, -2, None))]
    s = el.summarise(rows)
    assert (s["n"], s["up"], s["avg_abs"], s["best"], s["worst"]) == (4, 2, 4.75, 8, -5)
    assert (s["beats"], s["beat_fell"], s["misses"], s["miss_rose"], s["streak"]) == (2, 1, 2, 1, 2)
    assert (s["gap_n"], s["gap_held"]) == (4, 3)                         # the first one faded from -6 to -5
    assert (s["drift_n"], s["drift_same"], s["drift_avg"]) == (3, 2, 0)   # +1, +2, -3
    assert el.summarise([]) == {"n": 0}
    assert not any(r["enough"] for r in el.drift_table(rows))


def test_post_report_quotes_do_not_replace_the_saved_implied_move():
    at = lambda h, m=0: datetime(2026, 12, 21, h, m, tzinfo=timezone.utc)  # noqa: E731   (ET is UTC-5)
    ok = earnings_moves.quotes_predate_report
    assert ok("2026-12-21", "BMO", at(13)) and not ok("2026-12-21", "BMO", at(16))
    assert ok("2026-12-21", "AMC", at(20)) and not ok("2026-12-18", "AMC", at(13))
    earnings_moves.snapshot("KO", "2020-01-02", "BMO", {"implied_move_pct": 1.0, "spot": 50}, None)
    with db.get_conn() as c:
        assert c.execute("SELECT COUNT(*) FROM earnings_snapshots").fetchone()[0] == 0


# ================================================================ routes ===
@pytest.fixture
def client():
    from stockfinder.routes_flow import router
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_demo_endpoints_are_full_and_store_nothing(client):
    get = lambda u: client.get("/api/flow/" + u).json()  # noqa: E731
    ins, con, cf, se = get("insiders"), get("congress"), get("confluence"), get("earnings")
    assert all(x["demo"] is True for x in (ins, con, cf, se))
    assert ins["totals"]["clusters"] and con["members"] and cf["rows"] and se["n"] and se["reports"] > 100
    assert all("demo" in e["who"].lower() for e in [*ins["events"], *con["events"]])
    assert get("insiders/SOFI")["events"] and get("earnings/AMD")["history"]
    assert get("options/NVDA")["selected"]["rows"] and get("options/BBIG")["available"] is False
    assert flow.recall("insider") == [] == flow.recall("congress")
    with db.get_conn() as c:
        assert c.execute("SELECT COUNT(*) FROM earnings_snapshots").fetchone()[0] == 0


def test_exposure_uses_the_holding(client):
    db.add_holding("AMD", 10, 100)
    x = client.get("/api/flow/earnings/AMD").json()
    e = x["exposure"]
    assert e["shares"] == 10 and e["implied_usd"] == pytest.approx(e["value"] * x["implied"]["implied_move_pct"] / 100, abs=.02)


def test_routes_validate(client):
    for u in ("options/%3Cimg%3E", "options/NVDA?expiry=soon", "insiders/1234567", "earnings/AMD?date=2026-13-40"):
        r = client.get("/api/flow/" + u)
        assert r.status_code == 400 and r.json()["error"]
    assert client.post("/api/flow/payoff", content="nope").status_code == 400
    assert client.post("/api/flow/payoff", json={"spot": 100, "days": 30, "legs": []}).status_code == 400
    ok = client.post("/api/flow/payoff", json={"spot": 100, "days": 30, "iv": 40, "legs": [L("call", 1, 100, 4)]})
    assert ok.status_code == 200 and ok.json()["breakevens"] == [104]


# ------------------------------------------------------ found in review -------
def test_sec_outage_is_not_remembered_and_filings_are_read_once(monkeypatch):
    sec._cache = sec.TTLCache(3600)
    sec._forms = sec.TTLCache(3600)
    monkeypatch.setattr(sec, "cik_map", lambda: {})
    assert sec.insider_activity("ABC")["incomplete"]
    monkeypatch.setattr(sec, "cik_map", lambda: {"BRK-B": 1})
    day = date.today().isoformat()
    subs = {"filings": {"recent": {"form": ["4", "4"], "filingDate": [day, day], "accessionNumber": ["1-1", "2-2"],
                                   "primaryDocument": ["a.xml", "b.xml"]}}}
    calls, down = [], {"b.xml"}

    def get(url, as_json=True):
        calls.append(url)
        return subs if as_json else None if url.split("/")[-1] in down else form4()
    monkeypatch.setattr(sec, "_get", get)
    first = sec.insider_activity("BRK.B")
    assert first["incomplete"] and len(first["trades"]) == 1
    down.clear()
    again = sec.insider_activity("BRK.B")
    assert not again["incomplete"] and len(again["trades"]) == 2
    assert sum(u.endswith("a.xml") for u in calls) == 1


def test_leftover_demo_scan_is_not_live_data(monkeypatch):
    from stockfinder.engine import market_lab
    from stockfinder.engine.jobs import runner
    monkeypatch.setattr(runner, "result", None)
    db.save_scan("full", {"used_demo": True}, [{"ticker": "FAKE", "rating": "Buy", "score": 70}])
    monkeypatch.setattr(server, "_latest_rows", lambda: [{"ticker": "FAKE"}])
    assert flow._scan_rows() and market_lab._rows()
    monkeypatch.setattr(server, "DEMO_MODE", False)
    assert flow._scan_rows() == [] == market_lab._rows()


def test_daily_jobs_retry_later_and_then_stop(monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr(flow.time, "time", lambda: clock["t"])
    jobs, runs = {}, []
    for _ in range(40):
        if flow._due(jobs, "iv:A"):
            flow._attempt(jobs, "iv:A", lambda: runs.append(1))
        if flow._due(jobs, "iv:B"):
            flow._attempt(jobs, "iv:B", lambda: runs.append("b") or True)
        clock["t"] += 300
    assert runs.count(1) == 4 and runs.count("b") == 1


def test_unquoted_chain_is_not_worth_saving():
    assert ol._well_quoted([{"days": 28, "quoted_pct": 80}, {"days": 35, "quoted_pct": 60}, {"days": 2, "quoted_pct": 0}])
    assert not ol._well_quoted([{"days": 28, "quoted_pct": 0}, {"days": 35, "quoted_pct": 90}]) and not ol._well_quoted([])


def test_yahoo_symbols():
    from stockfinder.sources.http import yahoo_symbol
    assert [yahoo_symbol(x) for x in ("BRK.B", "shop.to", "VOD.L", "DX-Y.NYB", "AAPL")] == ["BRK-B", "SHOP.TO", "VOD.L", "DX-Y.NYB", "AAPL"]


def test_names_without_reports_do_not_block_the_season_pool(monkeypatch):
    from stockfinder.engine import bars
    monkeypatch.setattr(server, "DEMO_MODE", False)
    monkeypatch.setattr(el, "_nothing", el.TTLCache(3600))
    monkeypatch.setattr(el, "_calendar", lambda: [])
    monkeypatch.setattr(bars, "get", lambda *a, **k: [])
    asked = []
    monkeypatch.setattr(sec, "report_dates", lambda t: asked.append(t) or [])
    monkeypatch.setattr(earnings_moves, "surprises", lambda t: [])
    for t in ("AAA", "BBB", "CCC"):
        db.add_watch(t)
    for _ in range(4):
        el.season(max_new=1)
    assert sorted(asked) == ["AAA", "BBB", "CCC"]
