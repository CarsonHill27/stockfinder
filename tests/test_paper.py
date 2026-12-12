"""Paper trading: ledger math, rejections, stats, auto-trader rules, routes.

Every test gets its own temp SQLite file and fake in-memory quotes — no network,
and the real config.yaml is never written.
"""
import copy
import os
import sys
import tempfile
from datetime import timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stockfinder import config, db  # noqa: E402
from stockfinder.engine import paper  # noqa: E402


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    """Temp DB, zero slippage, default auto config, market 'open' — all restored after."""
    old_path = db.DB_PATH
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    db._latest_memo.clear()
    saved = copy.deepcopy(config.CONFIG["paper"])
    config.CONFIG["paper"]["slippage_bps"] = 0
    config.CONFIG["paper"]["starting_cash"] = 10000.0
    config.CONFIG["paper"]["auto"].update(config.DEFAULTS["paper"]["auto"])
    monkeypatch.setattr(paper, "_session", lambda: "open")

    def no_write(patch):  # never touch the real config.yaml
        raise AssertionError("save_user_config must be monkeypatched in tests")
    monkeypatch.setattr(config, "save_user_config", no_write)
    yield
    config.CONFIG["paper"].clear()
    config.CONFIG["paper"].update(saved)
    db.DB_PATH = old_path
    db._latest_memo.clear()


class Quotes:
    """Mutable fake quote feed: q.prices['AAPL'] = 120 moves the market."""

    def __init__(self, **prices):
        self.prices = {"SPY": 500.0, **prices}

    def __call__(self, t):
        p = self.prices.get(t.upper())
        return {"ticker": t.upper(), "price": p} if p is not None else None


def _pos(state, tk):
    return next((p for p in state["positions"] if p["ticker"] == tk), None)


def _later(monkeypatch, days):
    base = paper._now()
    monkeypatch.setattr(paper, "_now", lambda: base + timedelta(days=days))


# --- ledger math -------------------------------------------------------------
def test_buy_then_sell_math():
    q = Quotes(AAPL=100.0)
    res = paper.trade("aapl", "buy", q, shares=10)
    t = res["trade"]
    assert (t["ticker"], t["side"], t["shares"], t["price"], t["value"]) == ("AAPL", "buy", 10, 100.0, 1000.0)
    assert t["pnl"] is None and res["note"] is None
    s = paper.state(q)
    assert s["account"]["cash"] == 9000.0 and s["account"]["equity"] == 10000.0
    q.prices["AAPL"] = 120.0
    s = paper.state(q)
    p = _pos(s, "AAPL")
    assert p["value"] == 1200.0 and p["pnl"] == 200.0 and p["pnl_pct"] == 20.0
    assert s["account"]["unrealized"] == 200.0 and s["account"]["pnl"] == 200.0
    sell = paper.trade("AAPL", "sell", q, shares=10)["trade"]
    assert sell["pnl"] == 200.0 and sell["value"] == 1200.0
    s = paper.state(q)
    assert s["positions"] == [] and s["account"]["cash"] == 10200.0
    assert s["account"]["realized"] == 200.0 and s["account"]["pnl_pct"] == 2.0


def test_dollar_buy_fractional_shares():
    q = Quotes(NVDA=300.0)
    t = paper.trade("NVDA", "buy", q, dollars=1000)["trade"]
    assert t["shares"] == 3.3333          # floored to 4 dp, never overspends
    assert t["value"] == 999.99


def test_average_cost_multiple_buys_and_partial_sell():
    q = Quotes(MSFT=100.0)
    paper.trade("MSFT", "buy", q, shares=10)
    q.prices["MSFT"] = 130.0
    paper.trade("MSFT", "buy", q, shares=20)            # avg = (1000+2600)/30 = 120
    p = _pos(paper.state(q), "MSFT")
    assert p["shares"] == 30 and p["avg_cost"] == 120.0
    q.prices["MSFT"] = 150.0
    t = paper.trade("MSFT", "sell", q, shares=12)["trade"]
    assert t["pnl"] == 360.0                            # (150-120)*12
    p = _pos(paper.state(q), "MSFT")
    assert p["shares"] == 18 and p["avg_cost"] == 120.0  # avg unchanged by a sell


def test_sell_all_and_lot_reset():
    q = Quotes(KO=50.0)
    paper.trade("KO", "buy", q, shares=4)
    t = paper.trade("KO", "sell", q)["trade"]           # neither dollars nor shares = all
    assert t["shares"] == 4
    assert _pos(paper.state(q), "KO") is None
    q.prices["KO"] = 80.0
    paper.trade("KO", "buy", q, shares=1)
    p = _pos(paper.state(q), "KO")
    assert p["avg_cost"] == 80.0 and p["shares"] == 1   # fresh lot, old cost forgotten


def test_slippage_direction():
    config.CONFIG["paper"]["slippage_bps"] = 50          # 0.5%
    q = Quotes(AMD=200.0)
    b = paper.trade("AMD", "buy", q, shares=1)["trade"]
    s = paper.trade("AMD", "sell", q, shares=1)["trade"]
    assert b["price"] == 201.0 and s["price"] == 199.0
    assert s["pnl"] == -2.0                             # round trip costs the spread


@pytest.mark.parametrize("kwargs,msg", [
    (dict(ticker="ZZZZ", side="buy", dollars=100), "No price"),
    (dict(ticker="AAPL", side="buy", dollars=20000), "Not enough cash"),
    (dict(ticker="AAPL", side="buy", dollars=-5), r"more than \$0"),
    (dict(ticker="AAPL", side="buy", shares=0), "more than 0"),
    (dict(ticker="AAPL", side="buy"), "how much"),
    (dict(ticker="AAPL", side="hold", shares=1), "Side"),
    (dict(ticker="", side="buy", shares=1), "valid ticker"),
    (dict(ticker="AAPL", side="sell", shares=1), "don't hold"),
])
def test_rejections(kwargs, msg):
    q = Quotes(AAPL=100.0)
    with pytest.raises(paper.PaperError, match=msg):
        paper.trade(quote_fn=q, **kwargs)
    with db.get_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM paper_trades").fetchone()[0] == 0


def test_cannot_sell_more_than_held():
    q = Quotes(AAPL=100.0)
    paper.trade("AAPL", "buy", q, shares=2)
    with pytest.raises(paper.PaperError, match="only hold"):
        paper.trade("AAPL", "sell", q, shares=3)


def test_closed_market_note(monkeypatch):
    q = Quotes(AAPL=100.0)
    monkeypatch.setattr(paper, "_session", lambda: "closed")
    assert paper.trade("AAPL", "buy", q, shares=1)["note"] == "filled at last price — market closed"
    monkeypatch.setattr(paper, "_session", lambda: "overnight")
    assert "extended-hours" in paper.trade("AAPL", "buy", q, shares=1)["note"]


# --- stats ---------------------------------------------------------------------
def test_win_rate_and_trades_closed():
    q = Quotes(A=10.0, B=10.0, C=10.0)
    for tk in "ABC":
        paper.trade(tk, "buy", q, shares=10)
    q.prices.update(A=12.0, B=8.0, C=11.0)
    for tk in "ABC":
        paper.trade(tk, "sell", q)
    a = paper.state(q)["account"]
    assert a["trades_closed"] == 3 and a["win_rate"] == 66.7
    assert paper.state(q)["trades"][0]["ticker"] == "C"     # newest first


def test_win_rate_none_without_closed_trades():
    q = Quotes(A=10.0)
    paper.trade("A", "buy", q, shares=1)
    a = paper.state(q)["account"]
    assert a["win_rate"] is None and a["trades_closed"] == 0


def test_max_drawdown():
    assert paper.max_drawdown_pct([100, 120, 90, 130, 117]) == 25.0
    assert paper.max_drawdown_pct([100, 101, 102]) == 0.0


def test_drawdown_and_spy_in_state(monkeypatch):
    q = Quotes(A=100.0)
    paper.reset(10000, q)                       # spy_start = 500
    paper.trade("A", "buy", q, shares=100)      # all-in
    q.prices["A"] = 80.0
    _later(monkeypatch, 1)
    paper.state(q)                              # snapshot at 8000
    q.prices.update(A=110.0, SPY=550.0)
    _later(monkeypatch, 2)
    s = paper.state(q)
    a = s["account"]
    assert a["max_drawdown_pct"] == 20.0
    assert a["spy_pct"] == 10.0 and a["pnl_pct"] == 10.0 and a["vs_spy_pct"] == 0.0
    assert [e["equity"] for e in s["equity_curve"]] == [10000.0, 8000.0, 11000.0]
    assert s["equity_curve"][-1]["spy"] == 11000.0   # SPY scaled to starting cash


def test_snapshot_throttled_to_30_minutes(monkeypatch):
    q = Quotes()
    paper.reset(10000, q)
    paper.state(q)
    paper.state(q)
    assert len(paper.state(q)["equity_curve"]) == 1
    _later(monkeypatch, 0.03)                   # ~43 minutes
    assert len(paper.state(q)["equity_curve"]) == 2


def test_equity_curve_downsampled():
    q = Quotes()
    paper.reset(10000, q)
    with db.get_conn() as conn:
        conn.executemany("INSERT INTO paper_equity (ts, equity, cash, spy) VALUES (?,?,?,?)",
                         [(f"2000-01-01T00:{i // 60:02d}:{i % 60:02d}+00:00", 10000 + i, 10000, 500)
                          for i in range(1200)])
    assert len(paper.state(q)["equity_curve"]) == 500


def test_reset():
    q = Quotes(A=10.0)
    paper.trade("A", "buy", q, shares=5)
    acct = paper.reset(2500, q)
    assert acct["spy_start"] == 500.0
    s = paper.state(q)
    assert s["trades"] == [] and s["positions"] == []
    assert s["account"]["cash"] == 2500.0 and s["account"]["starting_cash"] == 2500.0
    with pytest.raises(paper.PaperError):
        paper.reset(-1, q)


def test_positions_carry_source_reason_and_days(monkeypatch):
    q = Quotes(A=10.0)
    paper.trade("A", "buy", q, shares=1, source="auto", reason="Strong Buy · score 90")
    _later(monkeypatch, 3)
    paper.trade("A", "buy", q, shares=1)        # manual add doesn't relabel the lot
    p = _pos(paper.state(q), "A")
    assert p["source"] == "auto" and p["reason"].startswith("Strong Buy")
    assert p["days_held"] == 3.0


# --- auto-trader -------------------------------------------------------------------
def _sig(tk, score=80, rating="Strong Buy", degen=False):
    return {"ticker": tk, "score": score, "rating": rating, "is_degen": degen}


def _auto(**kw):
    config.CONFIG["paper"]["auto"].update(enabled=True, **kw)


def test_auto_disabled_does_nothing():
    q = Quotes(A=10.0)
    assert paper.run_auto([_sig("A")], q) == []
    assert len(paper.run_auto([_sig("A")], q, force=True)) == 1   # force bypasses


def test_auto_entries_filters_and_order():
    _auto(ratings=["Strong Buy"], min_score=70, position_usd=1000, max_positions=10)
    q = Quotes(A=10.0, B=20.0, C=30.0, D=40.0, E=50.0)
    rows = [_sig("A", 75), _sig("B", 90), _sig("C", 65),              # C under min_score
            _sig("D", 95, rating="Buy"), _sig("E", 99, degen=True)]   # D wrong rating, E degen
    acts = paper.run_auto({"all": rows, "scan_id": 7}, q)
    assert [a["ticker"] for a in acts] == ["B", "A"]
    assert acts[0]["side"] == "buy" and acts[0]["shares"] == 50.0
    assert acts[0]["reason"] == "Strong Buy · score 90"
    s = paper.state(q)
    assert {p["source"] for p in s["positions"]} == {"auto"}
    with db.get_conn() as conn:
        assert conn.execute("SELECT DISTINCT scan_id FROM paper_trades").fetchone()[0] == 7
    # second pass: already held → no duplicates
    assert paper.run_auto({"all": rows}, q) == []


def test_auto_allow_degen_and_buy_rating():
    _auto(ratings=["Strong Buy", "Buy"], allow_degen=True, min_score=0)
    q = Quotes(D=40.0, E=50.0)
    acts = paper.run_auto([_sig("D", 60, rating="Buy"), _sig("E", 70, degen=True)], q)
    assert sorted(a["ticker"] for a in acts) == ["D", "E"]


def test_auto_max_positions_and_cash():
    _auto(position_usd=4000, max_positions=2)
    q = Quotes(A=10.0, B=10.0, C=10.0)
    acts = paper.run_auto([_sig("A", 90), _sig("B", 85), _sig("C", 80)], q)
    assert [a["ticker"] for a in acts] == ["A", "B"]          # capped at 2
    config.CONFIG["paper"]["auto"]["max_positions"] = 10
    acts = paper.run_auto([_sig("A", 90), _sig("B", 85), _sig("C", 80)], q)
    assert acts == []                                          # only $2000 cash left < $4000


def test_auto_max_positions_ignores_manual():
    _auto(position_usd=1000, max_positions=1)
    q = Quotes(A=10.0, M=10.0)
    paper.trade("M", "buy", q, shares=1)
    assert [a["ticker"] for a in paper.run_auto([_sig("A")], q)] == ["A"]


def _open_auto(q, tk="A"):
    _auto(position_usd=1000)
    paper.run_auto([_sig(tk)], q)
    assert _pos(paper.state(q), tk)


def test_exit_take_profit():
    q = Quotes(A=10.0)
    _open_auto(q)
    q.prices["A"] = 12.13
    acts = paper.run_auto([_sig("A")], q)
    assert acts == [{"ticker": "A", "side": "sell", "shares": 100.0, "price": 12.13,
                     "reason": "Take profit +21.3%"}]
    assert paper.state(q)["trades"][0]["pnl"] == 213.0


def test_exit_stop_loss():
    q = Quotes(A=10.0)
    _open_auto(q)
    q.prices["A"] = 9.16
    acts = paper.run_auto([_sig("A")], q)
    assert acts[0]["side"] == "sell" and acts[0]["reason"] == "Stop loss -8.4%"


def test_exit_max_hold(monkeypatch):
    q = Quotes(A=10.0)
    _open_auto(q)
    _later(monkeypatch, 9)
    assert [a for a in paper.run_auto([_sig("A")], q) if a["side"] == "sell"] == []
    _later(monkeypatch, 10.5)
    acts = paper.run_auto([_sig("A")], q)
    assert acts[0]["side"] == "sell" and "Held 10 days" in acts[0]["reason"]
    assert len(acts) == 1          # not re-bought in the same pass


def test_exit_on_downgrade_and_dropout():
    q = Quotes(A=10.0, B=10.0)
    _auto(position_usd=1000)
    paper.run_auto([_sig("A"), _sig("B")], q)
    acts = paper.run_auto([_sig("A", rating="Watch"), _sig("Z", 50)], q)
    reasons = {a["ticker"]: a["reason"] for a in acts}
    assert reasons == {"A": "Downgraded to Watch", "B": "Dropped out of the scan"}
    # rule off → positions kept
    paper.run_auto([_sig("A"), _sig("B")], q)
    config.CONFIG["paper"]["auto"]["exit_on_downgrade"] = False
    assert paper.run_auto([_sig("A", rating="Watch")], q) == []


def test_auto_never_sells_manual_positions():
    _auto(stop_loss_pct=5)
    q = Quotes(A=10.0)
    paper.trade("A", "buy", q, shares=10)
    q.prices["A"] = 5.0
    assert paper.run_auto([_sig("A", rating="Avoid")], q) == []


def test_regular_hours_only_gating(monkeypatch):
    _auto(regular_hours_only=True)
    q = Quotes(A=10.0)
    monkeypatch.setattr(paper, "_session", lambda: "post")
    assert paper.run_auto([_sig("A")], q) == []
    assert len(paper.run_auto([_sig("A")], q, force=True)) == 1
    config.CONFIG["paper"]["auto"]["regular_hours_only"] = False
    q.prices["B"] = 5.0
    assert [a["ticker"] for a in paper.run_auto([_sig("A"), _sig("B")], q)] == ["B"]


def test_on_scan_swallows_errors(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("nope")
    monkeypatch.setattr(paper, "run_auto", boom)
    monkeypatch.setattr(paper, "quote_fn_for_app", lambda: Quotes())
    paper.on_scan({"all": []})          # must not raise
    with db.get_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM paper_equity").fetchone()[0] == 1


def test_scan_rows_shapes():
    rows, sid = paper._scan_rows({"scan": {"id": 3}, "rows": [_sig("A")]})
    assert sid == 3 and rows[0]["ticker"] == "A"
    rows, sid = paper._scan_rows({"recommendations": [_sig("A")], "degen_plays": [_sig("B")]})
    assert [r["ticker"] for r in rows] == ["A", "B"] and sid is None


# --- demo seed -------------------------------------------------------------------
def test_demo_seed_is_deterministic_and_alive(monkeypatch):
    from stockfinder import server
    from stockfinder.seed import demo_paper
    qf = demo_paper.wrap(server._demo_quote)
    assert qf("SPY")["price"] == demo_paper.SPY_PRICE
    assert demo_paper.seed_if_empty(qf) is False          # not demo mode → no-op
    monkeypatch.setattr(server, "DEMO_MODE", True)        # demo accounts only live in demo mode
    assert demo_paper.seed_if_empty(qf, force=True) is True
    s = paper.state(qf)
    a = s["account"]
    assert a["trades_closed"] >= 4 and 0 < a["win_rate"] < 100
    assert a["max_drawdown_pct"] > 0 and a["spy_pct"] is not None
    assert {p["source"] for p in s["positions"]} == {"auto", "manual"}
    assert len(s["equity_curve"]) > 50
    first = [(t["ticker"], t["side"], t["shares"]) for t in s["trades"]]
    assert demo_paper.seed_if_empty(qf, force=True) is False   # only once
    paper.reset(None, qf)
    assert demo_paper.seed_if_empty(qf, force=True) is False   # a reset stays empty
    # same output on a brand-new DB
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t2.db")
    db.init_db()
    demo_paper.seed_if_empty(qf, force=True)
    assert [(t["ticker"], t["side"], t["shares"]) for t in paper.state(qf)["trades"]] == first


# --- routes ------------------------------------------------------------------------
@pytest.fixture
def client(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from stockfinder import routes_paper, server
    q = Quotes(AAPL=100.0, NVDA=50.0)
    monkeypatch.setattr(paper, "quote_fn_for_app", lambda: q)
    monkeypatch.setattr(server, "DEMO_MODE", False)
    saved = []

    def fake_save(patch):
        saved.append(patch)
        config.CONFIG["paper"]["auto"].update(patch["paper"]["auto"])
        return config.CONFIG
    monkeypatch.setattr(config, "save_user_config", fake_save)
    app = FastAPI()
    app.include_router(routes_paper.router)
    c = TestClient(app)
    c.q, c.saved = q, saved
    return c


def test_route_get_and_trade(client):
    r = client.get("/api/paper")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"account", "positions", "trades", "equity_curve", "auto", "session"}
    assert body["account"]["cash"] == 10000.0 and body["session"] == "open"
    r = client.post("/api/paper/trade", json={"ticker": "AAPL", "side": "buy", "dollars": 500})
    assert r.status_code == 200 and r.json()["ok"] and r.json()["trade"]["shares"] == 5
    assert "note" not in r.json()
    r = client.post("/api/paper/trade", json={"ticker": "AAPL", "side": "sell"})
    assert r.json()["trade"]["shares"] == 5
    r = client.post("/api/paper/trade", json={"ticker": "AAPL", "side": "buy", "dollars": 1e9})
    assert r.status_code == 400 and "cash" in r.json()["error"]
    r = client.post("/api/paper/trade", json={"ticker": "AAPL", "side": "buy", "dollars": "abc"})
    assert r.status_code == 400 and r.json()["error"]


def test_route_reset(client):
    client.post("/api/paper/trade", json={"ticker": "AAPL", "side": "buy", "shares": 1})
    assert client.post("/api/paper/reset", json={"starting_cash": 5000}).json() == {"ok": True}
    assert client.get("/api/paper").json()["account"]["starting_cash"] == 5000.0
    assert client.post("/api/paper/reset", json={"starting_cash": 0}).status_code == 400
    assert client.post("/api/paper/reset").json() == {"ok": True}      # no body = default


def test_route_auto_validation(client):
    r = client.post("/api/paper/auto", json={"enabled": "true", "min_score": "75",
                                             "max_positions": 5.0, "ratings": ["Buy", "Strong Buy"],
                                             "bogus": 1})
    assert r.status_code == 200
    auto = r.json()["auto"]
    assert auto["enabled"] is True and auto["min_score"] == 75.0 and auto["max_positions"] == 5
    assert client.saved[-1] == {"paper": {"auto": {"enabled": True, "min_score": 75.0,
                                                   "max_positions": 5,
                                                   "ratings": ["Strong Buy", "Buy"]}}}
    n = len(client.saved)
    for bad in ({"ratings": ["Avoid"]}, {"ratings": []}, {"enabled": "maybe"},
                {"max_positions": 2.5}, {"min_score": 150}, {"position_usd": "x"}):
        r = client.post("/api/paper/auto", json=bad)
        assert r.status_code == 400 and r.json()["error"], bad
    assert len(client.saved) == n                       # nothing saved on bad input


def test_route_run_auto(client):
    assert client.post("/api/paper/run-auto").status_code == 400     # no scan yet
    db.save_scan("full", {}, [{"ticker": "NVDA", "score": 88, "rating": "Strong Buy",
                               "is_degen": False}])
    r = client.post("/api/paper/run-auto")                            # works even when disabled
    assert r.status_code == 200
    acts = r.json()["actions"]
    assert acts[0]["ticker"] == "NVDA" and acts[0]["side"] == "buy"


def test_demo_account_never_leaks_into_live(monkeypatch):
    """An account made offline (fake prices) is wiped the first time the app is live."""
    import os, tempfile
    from stockfinder import db, server
    from stockfinder.engine import paper
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db"); db.init_db()
    qf = lambda t: {"price": 100.0}
    monkeypatch.setattr(server, "DEMO_MODE", True)
    paper.trade("AAPL", "buy", qf, dollars=500)
    assert db.kv_get(paper.ACCOUNT_KEY).get("demo") is True
    monkeypatch.setattr(server, "DEMO_MODE", False)
    st = paper.state(qf)
    assert st["positions"] == [] and st["trades"] == [] and st["account"]["cash"] == st["account"]["starting_cash"]
    assert not db.kv_get(paper.ACCOUNT_KEY).get("demo")
