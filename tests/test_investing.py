"""Investing mode: lot math, sales (FIFO / HIFO / specific), holding periods,
wash-sale windows, drift & rebalance plans, DCA dates & projections, the
demo-leak guard, tick alerts and routes. Temp DB per test, fake quotes, and
config.yaml is never written."""
import copy
import os
import sys
import tempfile
from datetime import date, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stockfinder import config, db, server  # noqa: E402
from stockfinder.engine import investing as inv  # noqa: E402

TODAY = date(2026, 12, 12)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    old_path, old_demo = db.DB_PATH, server.DEMO_MODE
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    server.DEMO_MODE = False
    saved = copy.deepcopy(config.CONFIG["investing"])
    config.CONFIG["investing"].update({"targets": [], "rebalance_band_pct": 5.0, "dca_amount": 0.0,
                                       "dca_frequency": "biweekly", "notify_rebalance": True})
    config.CONFIG["investing"].pop("dca_start", None)
    monkeypatch.setattr(inv, "_today", lambda: TODAY)

    def no_write(patch):
        raise AssertionError("save_user_config must be monkeypatched in tests")
    monkeypatch.setattr(config, "save_user_config", no_write)
    yield
    config.CONFIG["investing"].clear()
    config.CONFIG["investing"].update(saved)
    db.DB_PATH, server.DEMO_MODE = old_path, old_demo


class Q:
    def __init__(self, **p):
        self.p = p

    def __call__(self, t):
        v = self.p.get(t.upper())
        return {"ticker": t.upper(), "price": v} if v else None


def d(days_ago):
    return (TODAY - timedelta(days=days_ago)).isoformat()


# ----------------------------------------------------------------- lots --
def test_add_lot_and_lot_math():
    q = Q(VTI=120.0)
    r = inv.add_lot("taxable", "vti", 10, 100, d(100), "first", q)
    lot = r["lot"]
    assert lot["ticker"] == "VTI" and lot["cost_basis"] == 1000.0
    assert lot["value"] == 1200.0 and lot["gain"] == 200.0 and lot["gain_pct"] == 20.0
    assert lot["term"] == "short" and lot["days_to_long"] == 366 - 100
    s = inv.summary(q)
    assert s["totals"]["value"] == 1200.0 and s["totals"]["cost"] == 1000.0 and s["totals"]["pct_long_term"] == 0
    assert s["accounts"][0]["account"] == "taxable" and s["holdings"][0]["shares"] == 10


def test_add_lot_price_from_quote_and_validation():
    q = Q(VTI=250.0)
    assert inv.add_lot("roth_ira", "VTI", 2, None, None, "", q)["lot"]["price"] == 250.0
    with pytest.raises(inv.InvestError):
        inv.add_lot("brokerage", "VTI", 1, 1, None, "", q)
    with pytest.raises(inv.InvestError):
        inv.add_lot("taxable", "VTI", 0, 1, None, "", q)
    with pytest.raises(inv.InvestError):
        inv.add_lot("taxable", "VTI", 1, 1, (TODAY + timedelta(days=1)).isoformat(), "", q)
    with pytest.raises(inv.InvestError):
        inv.add_lot("taxable", "NOPE", 1, None, None, "", q)   # no quote, no price
    with pytest.raises(inv.InvestError):
        inv.add_lot("taxable", "bad ticker!", 1, 1, None, "", q)


def test_delete_lot_removes_sales_too():
    q = Q(VTI=100.0)
    lid = inv.add_lot("taxable", "VTI", 5, 90, d(400), "", q)["lot"]["id"]
    inv.sell(account="taxable", ticker="VTI", shares=2, quote_fn=q)
    assert inv.delete_lot(lid)
    assert inv.summary(q)["lots"] == [] and inv.summary(q)["sales"] == []
    with pytest.raises(inv.InvestError):
        inv.delete_lot(lid)


# ------------------------------------------------------- holding period --
def test_exactly_one_year_is_short_term():
    bought = date(2025, 12, 12)
    assert inv.term_for(bought, date(2026, 12, 12)) == "short"     # anniversary = still short
    assert inv.term_for(bought, date(2026, 12, 13)) == "long"
    assert inv.long_term_date(bought) == date(2026, 12, 13)
    # leap day
    assert inv.long_term_date(date(2024, 2, 29)) == date(2025, 3, 1)


def test_lot_view_boundary_and_days_to_long():
    q = Q(VTI=100.0)
    a = inv.add_lot("taxable", "VTI", 1, 90, "2025-12-12", "", q)["lot"]   # today is the anniversary
    b = inv.add_lot("taxable", "VTI", 1, 90, "2025-12-11", "", q)["lot"]
    assert a["term"] == "short" and a["days_to_long"] == 1
    assert b["term"] == "long" and b["days_to_long"] == 0


# ------------------------------------------------------------------ sales --
def _three_lots(q):
    ids = []
    for days, px in ((800, 50.0), (500, 80.0), (100, 70.0)):
        ids.append(inv.add_lot("taxable", "VTI", 10, px, d(days), "", q)["lot"]["id"])
    return ids


def test_fifo_sale_spans_lots():
    q = Q(VTI=100.0)
    ids = _three_lots(q)
    r = inv.sell(account="taxable", ticker="VTI", shares=15, quote_fn=q)
    assert [p["lot_id"] for p in r["lots"]] == ids[:2]
    assert [p["shares"] for p in r["lots"]] == [10, 5]
    assert r["gain"] == pytest.approx(10 * 50 + 5 * 20)
    assert r["term"] == "long" and r["long_term_gain"] == 600.0
    lots = {l["id"]: l for l in inv.summary(q)["lots"]}
    assert ids[0] not in lots and lots[ids[1]]["shares"] == 5


def test_hifo_and_specific_lot():
    q = Q(VTI=100.0)
    ids = _three_lots(q)
    h = inv.preview_sale(account="taxable", ticker="VTI", shares=10, method="hifo", quote_fn=q)
    assert h["lots"][0]["lot_id"] == ids[1]
    s = inv.sell(account="taxable", ticker="VTI", method="specific", lots=[{"id": ids[2], "shares": 4}], quote_fn=q)
    assert s["term"] == "short" and s["gain"] == 120.0 and s["short_term_gain"] == 120.0
    assert any("short-term" in n for n in s["notes"])
    assert any("Waiting until" in n for n in s["notes"])
    with pytest.raises(inv.InvestError):
        inv.sell(account="taxable", ticker="VTI", method="specific", lots=[{"id": ids[2], "shares": 7}], quote_fn=q)


def test_mixed_term_and_oversell_and_multi_account():
    q = Q(VTI=100.0)
    _three_lots(q)
    r = inv.preview_sale(account="taxable", ticker="VTI", shares=30, quote_fn=q)
    assert r["term"] == "mixed"
    with pytest.raises(inv.InvestError):
        inv.preview_sale(account="taxable", ticker="VTI", shares=31, quote_fn=q)
    inv.add_lot("roth_ira", "VTI", 1, 90, d(10), "", q)
    with pytest.raises(inv.InvestError):           # held in two accounts, none chosen
        inv.preview_sale(ticker="VTI", shares=1, quote_fn=q)
    roth = inv.preview_sale(account="roth_ira", ticker="VTI", shares=1, quote_fn=q)
    assert roth["tax_advantaged"] and "don't create a taxable gain" in roth["notes"][0]


# -------------------------------------------------------------- wash sale --
def test_wash_sale_window_before():
    q = Q(BND=70.0)
    old = inv.add_lot("taxable", "BND", 10, 80, d(400), "", q)["lot"]["id"]
    inv.add_lot("taxable", "BND", 1, 72, d(30), "", q)          # exactly 30 days before -> flagged
    r = inv.preview_sale(account="taxable", ticker="BND", method="specific", lots=[{"id": old}], quote_fn=q)
    assert r["gain"] < 0 and r["wash_sale"] and r["wash_sale"]["matches"][0]["days"] == -30
    assert "substantially identical" in r["wash_sale"]["message"]


def test_wash_sale_window_31_days_not_flagged():
    q = Q(BND=70.0)
    old = inv.add_lot("taxable", "BND", 10, 80, d(400), "", q)["lot"]["id"]
    inv.add_lot("taxable", "BND", 1, 72, d(31), "", q)
    r = inv.preview_sale(account="taxable", ticker="BND", method="specific", lots=[{"id": old}], quote_fn=q)
    assert r["wash_sale"] is None


def test_wash_sale_cross_account_ira_and_gain_not_flagged():
    q = Q(BND=70.0)
    old = inv.add_lot("taxable", "BND", 10, 80, d(400), "", q)["lot"]["id"]
    inv.add_lot("roth_ira", "BND", 1, 72, d(5), "", q)
    r = inv.preview_sale(account="taxable", ticker="BND", method="specific", lots=[{"id": old}], quote_fn=q)
    assert r["wash_sale"] and "IRA" in r["wash_sale"]["message"]
    q.p["BND"] = 90.0       # at a gain: no wash-sale question
    r2 = inv.preview_sale(account="taxable", ticker="BND", method="specific", lots=[{"id": old}], quote_fn=q)
    assert r2["wash_sale"] is None


def test_wash_sale_buy_after_the_sale():
    q = Q(BND=70.0)
    inv.add_lot("taxable", "BND", 10, 80, d(400), "", q)
    inv.sell(account="taxable", ticker="BND", shares=10, date_=d(20), price=70, quote_fn=q)
    assert inv.summary(q)["sales"][0]["wash_sale"] is False
    r = inv.add_lot("taxable", "BND", 1, 71, d(0), "", q)          # 20 days after the loss sale
    assert r["wash_sale"]["flag"] and r["wash_sale"]["sale_date"] == d(20)
    assert inv.summary(q)["sales"][0]["wash_sale"] is True       # re-checked retroactively


def test_tax_advantaged_loss_never_flagged():
    q = Q(BND=70.0)
    old = inv.add_lot("roth_ira", "BND", 10, 80, d(400), "", q)["lot"]["id"]
    inv.add_lot("roth_ira", "BND", 1, 72, d(3), "", q)
    r = inv.preview_sale(account="roth_ira", ticker="BND", method="specific", lots=[{"id": old}], quote_fn=q)
    assert r["wash_sale"] is None


# ------------------------------------------------------- drift & plans --
T3 = [{"ticker": "VTI", "pct": 60}, {"ticker": "VXUS", "pct": 30}, {"ticker": "BND", "pct": 10}]


def test_allocation_drift_and_band():
    a = inv.allocation({"VTI": 66, "VXUS": 26, "BND": 8}, T3, 5.0)
    rows = {r["ticker"]: r for r in a["rows"]}
    assert rows["VTI"]["drift"] == 6.0 and rows["VTI"]["status"] == "over"
    assert rows["VXUS"]["drift"] == -4.0 and not rows["VXUS"]["out_of_band"]
    assert a["needs_rebalance"] and a["max_drift"] == 6.0
    edge = inv.allocation({"VTI": 65, "VXUS": 25, "BND": 10}, T3, 5.0)   # exactly at the band: ok
    assert not edge["needs_rebalance"]
    un = inv.allocation({"VTI": 90, "GME": 10}, [{"ticker": "VTI", "pct": 100}], 5.0)
    assert {r["ticker"]: r["status"] for r in un["rows"]}["GME"] == "no_target"
    assert inv.allocation({"VTI": 1}, [], 5.0)["needs_rebalance"] is False


def test_cash_only_plan_never_sells_and_reduces_drift():
    vals = {"VTI": 6600, "VXUS": 2600, "BND": 800}
    p = inv.cash_only_plan(vals, T3, 1000, {"VTI": 100, "VXUS": 50, "BND": 70})
    assert p["sells"] == [] and all(b["amount"] > 0 for b in p["buys"])
    assert sum(b["amount"] for b in p["buys"]) == pytest.approx(1000, abs=0.01)
    assert "VTI" not in {b["ticker"] for b in p["buys"]}            # overweight gets nothing
    assert p["max_drift_after"] < p["max_drift_before"]
    # enough cash to fully rebalance: lands exactly on target
    full = inv.cash_only_plan(vals, T3, p["cash_to_full"], {})
    assert full["max_drift_after"] == pytest.approx(0, abs=0.01)
    # water-filling: the most underweight (BND, 8 vs 10 -> 80% of target) fills first with little cash
    small = inv.cash_only_plan(vals, T3, 50, {})
    assert [b["ticker"] for b in small["buys"]] == ["BND"]
    assert inv.cash_only_plan(vals, T3, 0, {})["buys"] == []


def test_full_plan_sells_with_tax_notes():
    q = Q(VTI=100.0, VXUS=50.0, BND=70.0)
    inv.add_lot("taxable", "VTI", 50, 60, d(100), "", q)     # short-term gain lot
    inv.add_lot("taxable", "VTI", 16, 90, d(800), "", q)     # long-term small gain
    inv.add_lot("401k", "VTI", 10, 95, d(800), "", q)        # tax-advantaged: sold first
    inv.add_lot("taxable", "VXUS", 40, 50, d(800), "", q)
    inv.add_lot("taxable", "BND", 10, 70, d(800), "", q)
    p = inv.full_plan(*_vals_lots(q), band=5.0, today=TODAY)
    sells = p["sell_lots"]
    assert sells[0]["account"] == "401k"
    assert any(s.get("short_term_flag") for s in sells) or p["taxable_gain"]["short"] == 0
    assert abs(sum(t["amount"] for t in p["trades"] if t["action"] == "buy")
               - sum(t["amount"] for t in p["trades"] if t["action"] == "sell")) < 2
    assert all(abs(r["drift"]) < 0.01 for r in p["after"]["rows"])


def _vals_lots(q):
    b = inv._book(q, TODAY)
    return b["values"], T3, 0.0, b["lots"], b["prices"]


def test_full_plan_flags_short_term_gains():
    q = Q(VTI=100.0, VXUS=50.0, BND=70.0)
    inv.add_lot("taxable", "VTI", 80, 60, d(100), "", q)
    inv.add_lot("taxable", "VXUS", 20, 50, d(800), "", q)
    p = inv.full_plan(*_vals_lots(q), band=5.0, today=TODAY)
    assert p["taxable_gain"]["short"] > 0
    assert any("short-term" in n for n in p["notes"])
    assert all(s["short_term_flag"] for s in p["sell_lots"])


# -------------------------------------------------------------------- DCA --
def test_dca_dates_per_frequency():
    t = date(2026, 12, 12)   # a Saturday
    w = inv.contribution_dates("weekly", 6, None, t)
    assert w[0] == date(2026, 12, 18) and all((b - a).days == 7 for a, b in zip(w, w[1:]))
    bw = inv.contribution_dates("biweekly", 6, "2027-01-15", t)
    assert bw[0] == date(2027, 1, 15) and bw[1] == date(2027, 1, 29) and len(bw) == 6
    past = inv.contribution_dates("biweekly", 2, "2026-11-27", t)          # anchor rolls forward
    assert past == [date(2026, 12, 25), date(2027, 1, 8)]
    sm = inv.contribution_dates("semimonthly", 6, None, t)
    assert sm == [date(2026, 12, 15), date(2026, 12, 31), date(2027, 1, 15), date(2027, 1, 31),
                  date(2027, 2, 15), date(2027, 2, 28)]
    m = inv.contribution_dates("monthly", 3, "2027-01-31", t)
    assert m == [date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31)]
    assert inv.contribution_dates("monthly", 2, None, t) == [date(2027, 1, 1), date(2027, 2, 1)]
    with pytest.raises(inv.InvestError):
        inv.contribution_dates("daily", 3, None, t)


def test_projection_math():
    p = inv.projection(100, "monthly", 0, years=(1, 10), rates=(0.0, 12.0))
    assert p["rows"][0]["contributed"] == 1200 and p["rows"][0]["values"]["0"] == 1200
    rp = 1.12 ** (1 / 12) - 1
    assert p["rows"][1]["values"]["12"] == pytest.approx(100 * ((1 + rp) ** 120 - 1) / rp, abs=0.01)
    assert "not a forecast" in p["note"]
    w = inv.projection(100, "monthly", 1000, years=(10,), rates=(7.0,))
    assert w["rows"][0]["with_current"]["7"] == pytest.approx(w["rows"][0]["values"]["7"] + 1000 * 1.07 ** 10, abs=0.02)


def test_dca_plan_split_is_drift_aware():
    q = Q(VTI=100.0, VXUS=50.0, BND=70.0)
    inv.add_lot("taxable", "VTI", 66, 90, d(800), "", q)
    inv.add_lot("taxable", "VXUS", 52, 45, d(800), "", q)
    inv.add_lot("taxable", "BND", 11, 70, d(800), "", q)
    config.CONFIG["investing"]["targets"] = T3
    p = inv.dca_plan(q, 500, "biweekly")
    assert len(p["dates"]) == 6
    first = {x["ticker"] for x in p["dates"][0]["split"]}
    assert "VTI" not in first
    assert all(abs(sum(x["amount"] for x in r["split"]) - 500) < 0.02 for r in p["dates"])
    assert p["dates"][-1]["max_drift_after"] < p["dates"][0]["max_drift_after"]


# --------------------------------------------------------------- settings --
def test_settings_validation_and_save(monkeypatch):
    saved = {}
    monkeypatch.setattr(config, "save_user_config", lambda patch: saved.update(patch) or config.CONFIG)
    with pytest.raises(inv.InvestError):
        inv.save_settings({"targets": [{"ticker": "VTI", "pct": 60}, {"ticker": "BND", "pct": 30}]})
    with pytest.raises(inv.InvestError):
        inv.save_settings({"targets": [{"ticker": "VTI", "pct": 50}, {"ticker": "VTI", "pct": 50}]})
    with pytest.raises(inv.InvestError):
        inv.save_settings({"rebalance_band_pct": 0})
    with pytest.raises(inv.InvestError):
        inv.save_settings({"dca_frequency": "daily"})
    inv.save_settings({"targets": [{"ticker": "vti", "pct": 70}, {"ticker": "BND", "pct": 30}], "dca_amount": 250})
    assert saved["investing"]["targets"][0] == {"ticker": "VTI", "pct": 70}
    assert inv.save_settings({"targets": []}) is not None   # empty = allowed
    assert inv.clean_targets([{"ticker": "A", "pct": 33.3}, {"ticker": "B", "pct": 33.3}, {"ticker": "C", "pct": 33.4}])


def test_default_targets_empty():
    assert config.DEFAULTS["investing"]["targets"] == []
    assert inv.settings()["targets"] == []


# ----------------------------------------------------- demo & leak guard --
def test_demo_seed_and_never_leaks_into_live(monkeypatch):
    from stockfinder.seed import demo_invest
    saved = {}
    monkeypatch.setattr(config, "save_user_config", lambda patch: saved.update(patch) or config.CONFIG)
    assert demo_invest.seed_if_empty() is False          # live mode: no seeding
    server.DEMO_MODE = True
    assert demo_invest.seed_if_empty() is True
    assert demo_invest.seed_if_empty() is False          # only when empty
    qf = inv.quote_fn_for_app()
    s = inv.summary(qf)
    assert s["settings"]["targets_sample"] and s["allocation"]["needs_rebalance"]
    assert any(l["term"] == "short" for l in s["lots"]) and any(l["term"] == "long" for l in s["lots"])
    assert {a["account"] for a in s["accounts"]} == {"401k", "roth_ira", "taxable"}
    assert s["totals"]["missing_prices"] == []
    inv.add_lot("taxable", "VTI", 1, 100, None, "", qf)     # a lot added in demo mode is demo too
    inv.save_settings({"dca_amount": 99})                  # demo settings -> kv, not config.yaml
    assert saved == {}
    server.DEMO_MODE = False                               # first time live: everything demo is wiped
    s2 = inv.summary(Q())
    assert s2["lots"] == [] and s2["sales"] == [] and s2["settings"]["targets"] == []
    assert db.kv_get(inv.DEMO_SETTINGS_KEY) is None


def test_live_lots_survive_purge():
    q = Q(VTI=100.0)
    inv.add_lot("taxable", "VTI", 1, 90, d(10), "", q)
    assert inv.purge_demo_if_live() is False
    assert len(inv.summary(q)["lots"]) == 1


# ------------------------------------------------------------------- tick --
def test_tick_alerts_once_per_day_and_skips_demo(monkeypatch):
    q = Q(VTI=100.0, BND=70.0)
    monkeypatch.setattr(inv, "quote_fn_for_app", lambda: q)
    inv.add_lot("taxable", "VTI", 90, 90, d(800), "", q)
    inv.add_lot("taxable", "BND", 10, 70, d(800), "", q)
    config.CONFIG["investing"]["targets"] = [{"ticker": "VTI", "pct": 70}, {"ticker": "BND", "pct": 30}]
    monkeypatch.setattr("stockfinder.integrations.notify", lambda *a, **k: {})
    inv.tick()
    al = [a for a in db.list_alerts() if a["kind"] == "rebalance"]
    assert len(al) == 1 and al[0]["ticker"] == "PORTFOLIO" and "BND" in al[0]["message"]
    inv.tick()
    assert len([a for a in db.list_alerts() if a["kind"] == "rebalance"]) == 1
    config.CONFIG["investing"]["notify_rebalance"] = False
    db.kv_set(inv.ALERT_KEY, {})
    inv.tick()
    server.DEMO_MODE = True
    config.CONFIG["investing"]["notify_rebalance"] = True
    inv.tick()                                              # demo: never alerts, never raises
    assert len([a for a in db.list_alerts() if a["kind"] == "rebalance"]) == 1


def test_tick_never_raises(monkeypatch):
    monkeypatch.setattr(inv, "settings", lambda: 1 / 0)
    inv.tick()


# ----------------------------------------------------------------- routes --
def test_routes(monkeypatch):
    from fastapi.testclient import TestClient
    saved = {}

    def fake_save(patch):
        saved.update(patch)
        config.CONFIG["investing"].update(patch["investing"])
        return config.CONFIG
    monkeypatch.setattr(config, "save_user_config", fake_save)
    q = Q(VTI=100.0, BND=70.0)
    monkeypatch.setattr(inv, "quote_fn_for_app", lambda: q)
    c = TestClient(server.app)
    s = c.get("/api/invest/summary").json()
    assert s["lots"] == [] and s["totals"]["value"] == 0 and s["allocation"]["has_targets"] is False
    r = c.post("/api/invest/lot", json={"account": "taxable", "ticker": "VTI", "shares": 10, "price": 90, "date": d(500)}).json()
    assert r["ok"] and r["lot"]["term"] == "long"
    assert c.post("/api/invest/lot", json={"account": "nope", "ticker": "VTI", "shares": 1}).status_code == 400
    c.post("/api/invest/lot", json={"account": "taxable", "ticker": "BND", "shares": 10, "price": 80, "date": d(500)})
    c.post("/api/invest/lot", json={"account": "roth_ira", "ticker": "BND", "shares": 1, "price": 71, "date": d(3)})
    pv = c.post("/api/invest/sell/preview", json={"account": "taxable", "ticker": "BND", "shares": 10}).json()
    assert pv["gain"] == -100 and pv["wash_sale"]["flag"]
    sold = c.post("/api/invest/sell", json={"account": "taxable", "ticker": "BND", "shares": 4, "method": "fifo"}).json()
    assert sold["ok"] and sold["term"] == "long" and sold["wash_sale"]
    assert c.post("/api/invest/sell", json={"account": "taxable", "ticker": "BND", "shares": 99}).json()["error"]
    bad = c.post("/api/invest/settings", json={"targets": [{"ticker": "VTI", "pct": 50}]})
    assert bad.status_code == 400 and "100" in bad.json()["error"]
    ok = c.post("/api/invest/settings", json={"targets": [{"ticker": "VTI", "pct": 50}, {"ticker": "BND", "pct": 50}],
                                              "dca_amount": 200, "dca_frequency": "monthly"}).json()
    assert ok["ok"] and ok["settings"]["dca_frequency"] == "monthly" and saved
    assert c.get("/api/invest/settings").json()["dca_amount"] == 200
    dca = c.get("/api/invest/dca").json()
    assert len(dca["dates"]) == 6 and dca["projection"]["rows"][0]["contributed"] == 2400
    assert c.get("/api/invest/dca?frequency=daily").status_code == 400
    rb = c.get("/api/invest/rebalance?cash=500").json()
    assert rb["cash_only"]["sells"] == [] and rb["full"]["trades"]
    lid = c.get("/api/invest/summary").json()["lots"][0]["id"]
    assert c.delete(f"/api/invest/lot/{lid}").json()["ok"]
    assert c.delete(f"/api/invest/lot/{lid}").status_code == 400


def test_routes_demo_seeds(monkeypatch):
    from fastapi.testclient import TestClient
    server.DEMO_MODE = True
    c = TestClient(server.app)
    s = c.get("/api/invest/summary").json()
    assert s["demo"] and len(s["lots"]) > 10 and s["cash_plan"]["buys"]
    assert c.get("/api/invest/rebalance").json()["full"]["sell_lots"]
