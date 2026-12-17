"""Linked brokerage accounts: SnapTrade signing + defensive parsing (v2 and
legacy shapes), Fidelity / generic CSV import, the Portfolio mirror (upsert,
removal, manual rows untouched), demo isolation and routes. Temp DB per test,
fake HTTP — zero network calls, and config.yaml is never written."""
import base64
import copy
import hashlib
import hmac
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stockfinder import config, db, server  # noqa: E402
from stockfinder.engine import brokerage as bk  # noqa: E402

FIX = Path(__file__).parent / "fixtures"
CID, CKEY = "test-client-id", "test-consumer-key-123"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    old_path, old_demo = db.DB_PATH, server.DEMO_MODE
    db.DB_PATH = os.path.join(tempfile.mkdtemp(), "t.db")
    db.init_db()
    bk._inited_for = None
    server.DEMO_MODE = False
    saved_keys = copy.deepcopy(config.CONFIG["keys"])
    saved_b = copy.deepcopy(config.CONFIG.get("brokerage") or {})
    config.CONFIG["keys"].update(snaptrade_client_id="", snaptrade_consumer_key="", alpaca_key="",
                                 alpaca_secret="", alpaca_paper=False)
    config.CONFIG["brokerage"] = {"auto_sync": True, "sync_minutes": 15, "mirror_to_portfolio": True}
    bk._state.update(syncing=False, last_tick={}, last_manual=0.0)

    def no_write(patch):
        raise AssertionError("save_user_config must be monkeypatched in tests")
    monkeypatch.setattr(config, "save_user_config", no_write)

    def no_net(*a, **k):
        raise AssertionError("tests must not touch the network")
    monkeypatch.setattr(bk.requests, "get", no_net)
    yield
    config.CONFIG["keys"].clear()
    config.CONFIG["keys"].update(saved_keys)
    config.CONFIG["brokerage"] = saved_b
    db.DB_PATH, server.DEMO_MODE = old_path, old_demo
    bk._inited_for = None


def with_snap_keys():
    config.CONFIG["keys"].update(snaptrade_client_id=CID, snaptrade_consumer_key=CKEY)


class Resp:
    def __init__(self, status, body):
        self.status_code, self._b = status, body

    def json(self):
        if isinstance(self._b, Exception):
            raise self._b
        return self._b


class FakeHTTP:
    """Routes by URL path; records every call (to check signing + read-only)."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, timeout=None, headers=None, **kw):
        self.calls.append((url, headers or {}))
        path = url.split("?")[0].replace(bk.SNAP_BASE, "").replace(bk.ALPACA_LIVE, "").replace(bk.ALPACA_SANDBOX, "")
        for k, v in self.routes.items():
            if path == k:
                return v if isinstance(v, Resp) else Resp(200, v)
        return Resp(404, {"detail": "nope"})


def holdings():
    return db.list_holdings()


# ------------------------------------------------------------- signature --
def test_signature_matches_documented_algorithm():
    path, query = "/accounts/all", "clientId=YOUR_CLIENT_ID&timestamp=1715123456"
    canonical = '{"content":null,"path":"/accounts/all","query":"clientId=YOUR_CLIENT_ID&timestamp=1715123456"}'
    expected = base64.b64encode(hmac.new(b"secret", canonical.encode(), hashlib.sha256).digest()).decode()
    assert bk.snap_signature("secret", path, query, None) == expected
    # empty body counts as null; a body is canonicalised with sorted keys, no spaces
    assert bk.snap_signature("secret", path, query, {}) == expected
    canon2 = '{"content":{"a":1,"substring":"AAPL"},"path":"/symbols","query":"clientId=X&timestamp=1"}'
    exp2 = base64.b64encode(hmac.new(b"k", canon2.encode(), hashlib.sha256).digest()).decode()
    assert bk.snap_signature("k", "/symbols", "clientId=X&timestamp=1", {"substring": "AAPL", "a": 1}) == exp2


def test_snap_get_signs_query_without_user_credentials():
    with_snap_keys()
    http = FakeHTTP({"/accounts/all": {"results": []}})
    bk.snap_get("/accounts/all", http=http, clock=lambda: 1715123456.9)
    url, hdr = http.calls[0]
    assert url == f"{bk.SNAP_BASE}/accounts/all?clientId={CID}&timestamp=1715123456"
    assert "userId" not in url and "userSecret" not in url and CKEY not in url
    payload = json.dumps({"content": None, "path": "/accounts/all",
                          "query": f"clientId={CID}&timestamp=1715123456"}, sort_keys=True, separators=(",", ":"))
    assert hdr["Signature"] == base64.b64encode(
        hmac.new(CKEY.encode(), payload.encode(), hashlib.sha256).digest()).decode()


def test_auth_errors_give_fix_hint_and_never_leak_keys():
    with_snap_keys()
    res = bk.sync_provider("snaptrade", http=FakeHTTP({"/accounts/all": Resp(401, {"detail": "bad sig"})}))
    assert not res["ok"] and "401" in res["error"] and "2FA" in res["hint"]
    blob = json.dumps(bk.summary())
    assert CKEY not in blob and CID not in blob
    st = bk.summary()["providers"]["snaptrade"]
    assert st["configured"] is True and st["consumer_key_set"] is True and st["ok"] is False

    class Boom:
        def get(self, url, **kw):
            raise ConnectionError(f"failed to reach {url}")    # exception text holds the clientId
    res = bk.sync_provider("snaptrade", http=Boom())
    assert not res["ok"] and CID not in res["error"] and "ConnectionError" in res["error"]


def test_never_calls_trade_endpoints():
    src = Path(bk.__file__).read_text() + Path(bk.__file__).with_name("..").joinpath("routes_brokerage.py").read_text()
    for bad in ('"/trade', "/orders", "/v2/orders", "place_order", "requests.post", "http.post", "requests.delete", "http.delete"):
        assert bad not in src


# --------------------------------------------------------- snaptrade parse --
V2_ACCOUNTS = {"results": [
    {"kind": "investment", "id": "acc-1", "display_name": "Fidelity Roth IRA", "masked_account_number": "****1234",
     "institution_id": "inst-fid", "status": "open", "net_value": {"amount": "5100.50", "currency": "USD"},
     "is_paper": False, "raw_type": "ROTH IRA"},
    {"kind": "investment", "id": "acc-2", "display_name": "Individual", "masked_account_number": None,
     "net_value": None, "is_paper": False, "raw_type": "Individual"},
    {"kind": "investment", "id": "acc-p", "display_name": "Paper", "is_paper": True},
    {"display_name": "no id → skipped"}, "garbage", None]}

V2_POSITIONS = {"results": [
    {"instrument": {"kind": "etf", "symbol": "VTI", "raw_symbol": "VTI", "description": "Vanguard Total",
                    "currency": "USD"}, "units": "10.5", "price": "300.00", "cost_basis": "250",
     "tax_lots": [{"original_purchase_date": "2025-03-01T00:00:00Z", "quantity": "10.5", "purchased_price": "250",
                   "cost_basis": "2625", "current_value": "3150", "lot_id": "1"}], "cash_equivalent": False},
    {"instrument": {"kind": "mutualfund", "symbol": "SPAXX", "description": "Money market"}, "units": "100",
     "price": "1", "cash_equivalent": True},
    {"instrument": {"kind": "option", "symbol": "AAPL  270115C00200000", "description": "AAPL call"},
     "units": "1", "price": "5.0", "cost_basis": "3.0"},
    {"instrument": {"kind": "stock", "symbol": "NVDA"}, "units": "2", "price": None,
     "tax_lots": [{"quantity": "1", "cost_basis": "100"}, {"quantity": "1", "cost_basis": "140"}]},
    {"instrument": None}, {}],
    "data_freshness": {"as_of": "2026-12-17T15:00:00Z"}}

LEGACY_ACCOUNTS = [{"id": "L1", "name": "Brokerage", "number": "X99887766", "institution_name": "Fidelity",
                    "meta": {"type": "Individual"}, "balance": {"total": {"amount": 1500.0, "currency": "USD"}}}]
LEGACY_POSITIONS = [
    {"symbol": {"symbol": {"symbol": "AAPL", "description": "Apple", "type": {"code": "cs"}}},
     "units": 3, "price": 200.0, "average_purchase_price": 150.0, "open_pnl": 150.0},
    {"symbol": {"symbol": "MSFT"}, "units": "1", "price": "500", "average_purchase_price": None},
    {"symbol": "KO", "units": 2, "price": 70}]


def test_parse_v2_accounts_defensively():
    accts, notes = bk.parse_snap_accounts(V2_ACCOUNTS)
    assert [a["external_id"] for a in accts] == ["acc-1", "acc-2"]
    a = accts[0]
    assert a["value"] == 5100.5 and a["mask"] == "…1234" and a["kind"] == "roth_ira"
    assert accts[1]["value"] is None and accts[1]["kind"] == "taxable"
    assert any("paper" in n.lower() for n in notes)
    assert bk.parse_snap_accounts(None) == ([], []) and bk.parse_snap_accounts({"weird": 1}) == ([], [])


def test_parse_v2_positions_defensively():
    rows, as_of = bk.parse_snap_positions(V2_POSITIONS)
    by = {r["ticker"]: r for r in rows}
    assert as_of == "2026-12-17T15:00:00Z"
    vti = by["VTI"]
    assert vti["shares"] == 10.5 and vti["price"] == 300 and vti["cost_basis_per_share"] == 250
    assert vti["market_value"] == 3150 and vti["bought_at"] == "2025-03-01" and vti["total_gain"] == 525
    assert by["SPAXX"]["is_cash"] is True
    assert by["NVDA"]["cost_basis_per_share"] == 120 and by["NVDA"]["market_value"] is None
    assert by["AAPL  270115C00200000".upper()]["kind"] == "option"
    assert not bk.tradeable(by["AAPL  270115C00200000"]["ticker"], "option")


def test_parse_legacy_shapes():
    accts, _ = bk.parse_snap_accounts(LEGACY_ACCOUNTS)
    assert accts[0]["value"] == 1500 and accts[0]["institution"] == "Fidelity" and accts[0]["mask"] == "…7766"
    rows, _ = bk.parse_snap_positions(LEGACY_POSITIONS)
    by = {r["ticker"]: r for r in rows}
    assert by["AAPL"]["cost_basis_per_share"] == 150 and by["AAPL"]["total_gain"] == 150 and by["AAPL"]["kind"] == "cs"
    assert by["MSFT"]["shares"] == 1 and by["MSFT"]["cost_basis_per_share"] is None
    assert by["KO"]["market_value"] == 140


def test_parse_balances_v2_and_legacy():
    b = bk.parse_snap_balances({"net_value": {"amount": "1000.5", "currency": "USD"},
                                "cash": [{"currency": "USD", "amount": "25.5"}, {"currency": "CAD", "amount": "9"}],
                                "buying_power": [], "data_freshness": {"as_of": "x"}})
    assert b == {"value": 1000.5, "cash": 25.5, "as_of": "x"}
    assert bk.parse_snap_balances([{"currency": {"code": "USD"}, "cash": 12.0, "buying_power": 12}])["cash"] == 12
    assert bk.parse_snap_balances("nonsense") == {"value": None, "cash": None, "as_of": None}


def test_full_snaptrade_sync_mirrors_into_portfolio_and_records_shape():
    with_snap_keys()
    http = FakeHTTP({
        "/accounts/all": V2_ACCOUNTS,
        "/accounts/acc-1/positions/all": V2_POSITIONS,
        "/accounts/acc-1/balances/v2": {"net_value": {"amount": "5200"}, "cash": [{"currency": "USD", "amount": "100"}]},
        "/accounts/acc-2/positions/all": {"results": []},
        "/accounts/acc-2/balances/v2": Resp(500, {"detail": "boom"}),
    })
    res = bk.sync_provider("snaptrade", http=http, quote_fn=lambda t: {"price": 1, "day_change_pct": 1.0})
    assert res["ok"], res
    assert all(u.startswith(bk.SNAP_BASE) for u, _ in http.calls)
    s = bk.summary()
    a1 = next(a for a in s["accounts"] if a["name"] == "Fidelity Roth IRA")
    assert a1["value"] == 5200 and a1["cash"] == 100 and a1["kind"] == "roth_ira"
    assert a1["day_change_est"] is True and a1["day_change"] is not None
    hs = {h["ticker"]: h for h in holdings()}
    assert set(hs) == {"VTI", "NVDA"}                  # cash and options are not mirrored
    assert hs["VTI"]["source"] == "broker:snaptrade" and hs["VTI"]["bought_at"] == "2025-03-01"
    shapes = s["shapes"]["snaptrade"]
    assert "/accounts/all" in shapes and "results" in shapes["/accounts/all"]["shape"]
    assert "5200" not in json.dumps(shapes) and "acc-1" not in json.dumps(shapes)  # keys only, no values
    assert s["held"]["VTI"] == ["Fidelity"]           # institution inferred from "Fidelity Roth IRA"


def test_legacy_endpoint_fallback():
    with_snap_keys()
    http = FakeHTTP({"/api/v1/accounts": LEGACY_ACCOUNTS, "/api/v1/accounts/L1/positions": LEGACY_POSITIONS,
                     "/api/v1/accounts/L1/balances": [{"currency": {"code": "USD"}, "cash": 40}]})
    res = bk.sync_provider("snaptrade", http=http)
    assert res["ok"] and res["positions"] == 3
    a = bk.summary()["accounts"][0]
    assert a["provider_label"] == "Fidelity" and a["cash"] == 40


# ------------------------------------------------------------------ csv --
def fidelity_text():
    return (FIX / "fidelity_positions.csv").read_text(encoding="utf-8-sig")


def test_money_parsing():
    assert bk.num("$1,234.56") == 1234.56 and bk.num("+$12.30") == 12.3 and bk.num("-$5.00") == -5
    assert bk.num("$-50.00") == -50 and bk.num("(7.25)") == -7.25 and bk.num("-1.23%") == -1.23
    assert bk.num("--") is None and bk.num("n/a") is None and bk.num("") is None and bk.num("abc") is None
    assert bk.num({"amount": "3", "currency": "USD"}) == 3 and bk.num(float("nan")) is None


def test_account_kind_mapping():
    assert bk.account_kind("ROTH IRA") == "roth_ira"
    assert bk.account_kind("Individual") == "taxable" and bk.account_kind("Joint WROS") == "taxable"
    assert bk.account_kind("ACME CORP 401(K) PLAN") == "401k" and bk.account_kind("401K") == "401k"
    assert bk.account_kind("Rollover IRA") == "trad_ira" and bk.account_kind("Traditional IRA") == "trad_ira"
    assert bk.account_kind("Health Savings Account") == "hsa" and bk.account_kind("HSA") == "hsa"


def test_parse_fidelity_fixture():
    r = bk.parse_positions_csv(fidelity_text())
    assert r["format"] == "fidelity" and r["as_of"].startswith("2026-12-17T16:05")
    accts = {a["name"]: a for a in r["accounts"]}
    assert set(accts) == {"Individual", "ROTH IRA", "ACME CORP 401(K) PLAN"}
    ind = accts["Individual"]
    assert ind["mask"] == "…6789" and ind["kind"] == "taxable"
    assert ind["cash"] == pytest.approx(1204.18 - 25.0)            # SPAXX core + pending activity
    by = {}
    for p in ind["positions"]:
        by.setdefault(p["ticker"], []).append(p)
    assert by["SPAXX"][0]["is_cash"] and "SPAXX**" not in by
    assert by["AAPL"][0]["shares"] == 12 and by["AAPL"][0]["cost_basis_per_share"] == 185
    assert by["KO"][0]["cost_basis_per_share"] is None and by["KO"][0]["total_gain"] is None    # "--"
    assert len(by["PLTR"]) == 2                                    # cash + margin lines; merged on store
    roth = accts["ROTH IRA"]
    assert roth["kind"] == "roth_ira" and roth["cash"] == 312.55
    assert roth["value"] == pytest.approx(312.55 + 4213.01 + 3065.90)
    k = accts["ACME CORP 401(K) PLAN"]
    assert k["kind"] == "401k" and k["positions"][0]["kind"] == "unlisted"
    # no account number in any stored field
    assert "Z23456789" not in json.dumps(r["accounts"]) and "248123456" not in json.dumps(r["accounts"])


def test_parse_rejects_junk():
    with pytest.raises(bk.BrokerError):
        bk.parse_positions_csv("")
    with pytest.raises(bk.BrokerError):
        bk.parse_positions_csv("hello,world\n1,2\n")
    with pytest.raises(bk.BrokerError):
        bk.parse_positions_csv("Symbol,Quantity\n,\n")


def test_import_fidelity_and_mirror_semantics():
    manual = db.add_holding("AAPL", 1, 100.0, notes="mine")       # manual row must never be touched
    res = bk.import_csv(fidelity_text())
    assert res["ok"] and res["provider"] == "fidelity_csv" and res["accounts"] == 3
    hs = holdings()
    synced = [h for h in hs if h["source"] == "broker:fidelity_csv"]
    assert {h["ticker"] for h in synced} == {"AAPL", "NVDA", "PLTR", "KO", "FXAIX", "VXUS"}
    pltr = next(h for h in synced if h["ticker"] == "PLTR")
    assert pltr["shares"] == 50 and pltr["cost_basis"] == pytest.approx((40 * 65 + 10 * 60) / 50)
    assert pltr["notes"] == "Fidelity · Individual" and pltr["broker_price"] == 62.4
    ko = next(h for h in synced if h["ticker"] == "KO")
    assert ko["cost_basis"] == 71.2                                   # unknown cost → last price, not 0
    # the user's sell rules + peak survive a re-sync
    db.update_holding(pltr["id"], stop_loss_pct=-8.0, peak_price=70.0)
    # second download: PLTR trimmed, KO sold, AAPL unchanged
    text2 = "\n".join(l for l in fidelity_text().splitlines() if ",KO," not in l)
    text2 = text2.replace("Z23456789,Individual,PLTR,PALANTIR TECHNOLOGIES INC CL A,40,", "Z23456789,Individual,PLTR,PALANTIR TECHNOLOGIES INC CL A,30,")
    res2 = bk.import_csv(text2)
    assert res2["removed"] == 1 and res2["added"] == 0
    hs = {(h["ticker"], h["source"]): h for h in holdings()}
    assert ("KO", "broker:fidelity_csv") not in hs
    p2 = hs[("PLTR", "broker:fidelity_csv")]
    assert p2["id"] == pltr["id"] and p2["shares"] == 40 and p2["stop_loss_pct"] == -8.0 and p2["peak_price"] == 70.0
    m = hs[("AAPL", "")]
    assert m["id"] == manual and m["shares"] == 1 and m["cost_basis"] == 100
    s = bk.summary()
    assert s["duplicates"] == ["AAPL"] and s["held"]["AAPL"] == ["Fidelity"]
    assert s["totals"]["accounts"] == 3 and s["totals"]["retirement_value"] > 0
    # portfolio valuation works off the mirror and exposes the source tag
    from stockfinder.engine import portfolio
    vp = portfolio.value_portfolio(lambda t: None)                   # no quotes → broker's last price
    row = next(r for r in vp["holdings"] if r["ticker"] == "VXUS")
    assert row["price"] == 71.3 and row["source"] == "broker:fidelity_csv"
    # disconnect removes synced rows only
    bk.disconnect("fidelity_csv")
    assert [(h["ticker"], h["source"]) for h in holdings()] == [("AAPL", "")]
    assert bk.summary()["accounts"] == []


def test_mirror_toggle_off_removes_synced_rows(monkeypatch):
    bk.import_csv(fidelity_text())
    config.CONFIG["brokerage"]["mirror_to_portfolio"] = False
    assert bk.mirror_holdings("fidelity_csv")["removed"] == 6
    assert holdings() == []


def test_generic_csv_import_uses_quotes():
    res = bk.import_csv((FIX / "generic_positions.csv").read_text(), quote_fn=lambda t: {"price": 10.0})
    assert res["format"] == "generic" and res["positions"] == 2 and res["skipped"] == 2
    hs = {h["ticker"]: h for h in holdings()}
    assert hs["SOFI"]["cost_basis"] == 9.25 and hs["MSFT"]["source"] == "broker:csv"
    a = bk.summary()["accounts"][0]
    assert a["value"] == 1040 and a["provider_label"] == "CSV import"


# ---------------------------------------------------------------- alpaca --
def test_alpaca_provider_and_legacy_adoption():
    config.CONFIG["keys"].update(alpaca_key="AK", alpaca_secret="AS", alpaca_paper=False)
    legacy = db.add_holding("TSLA", 1, 200, notes="alpaca")             # created by the pre-v3 sync
    http = FakeHTTP({"/v2/account": {"account_number": "PA123456", "equity": "1100", "last_equity": "1000",
                                     "cash": "50", "currency": "USD"},
                     "/v2/positions": [{"symbol": "TSLA", "qty": "3", "avg_entry_price": "210",
                                        "current_price": "300", "lastday_price": "290", "market_value": "900",
                                        "unrealized_pl": "270", "asset_class": "us_equity"},
                                       {"symbol": "BTCUSD", "qty": "1", "asset_class": "crypto"}]})
    res = bk.sync_provider("alpaca", http=http)
    assert res["ok"] and res["updated"] == 1 and res["added"] == 0
    assert all(u.startswith(bk.ALPACA_LIVE) for u, _ in http.calls)
    h = db.list_holdings()[0]
    assert h["id"] == legacy and h["shares"] == 3 and h["source"] == "broker:alpaca"
    a = bk.summary()["accounts"][0]
    assert a["day_change"] == 100 and a["name"] == "Alpaca" and a["mask"] == "…3456"
    config.CONFIG["keys"]["alpaca_paper"] = True
    http2 = FakeHTTP({"/v2/account": {}, "/v2/positions": []})
    assert bk.sync_provider("alpaca", http=http2)["ok"]
    assert all(u.startswith(bk.ALPACA_LIVE) for u, _ in http2.calls)   # v3: no sandbox, old flag ignored
    assert holdings() == []                                              # no longer held → removed


def test_alpaca_default_is_live_not_sandbox():
    assert config.DEFAULTS["keys"]["alpaca_paper"] is False
    assert ("keys", "snaptrade_consumer_key") in config.SECRET_PATHS


# ------------------------------------------------------------- scheduling --
def test_tick_syncs_only_during_market_hours(monkeypatch):
    with_snap_keys()
    from stockfinder.engine import jobs
    calls = []
    monkeypatch.setattr(bk, "sync_all", lambda **k: calls.append(k["providers"]))
    monkeypatch.setattr(jobs, "market_session", lambda: "closed")
    bk.tick()
    assert calls == []
    monkeypatch.setattr(jobs, "market_session", lambda: "open")
    bk.tick()
    bk.tick()                                             # within 15 min: no second sync
    assert calls == [["snaptrade"]]
    config.CONFIG["brokerage"]["auto_sync"] = False
    bk._state["last_tick"] = {}
    bk.tick()
    assert len(calls) == 1


# ------------------------------------------------------------------ demo --
def test_demo_seed_is_flagged_and_wiped_when_live():
    from stockfinder.seed import demo_brokerage
    manual = db.add_holding("GME", 1, 20.0)
    server.DEMO_MODE = True
    assert demo_brokerage.seed_if_empty()
    s = bk.summary()
    assert s["demo"] and len(s["accounts"]) == 3 and all(a["demo"] for a in s["accounts"])
    assert {a["kind"] for a in s["accounts"]} == {"taxable", "roth_ira", "hsa"}
    assert s["totals"]["day_change"] is not None and s["totals"]["pnl"] > 0
    assert len([h for h in holdings() if h["source"]]) > 5
    assert not demo_brokerage.seed_if_empty()                       # once
    assert not bk.sync_provider("snaptrade")["ok"]                  # demo never syncs
    server.DEMO_MODE = False
    assert bk.purge_demo_if_live()
    assert bk.summary()["accounts"] == [] and [h["id"] for h in holdings()] == [manual]


# ---------------------------------------------------------------- routes --
def test_routes(monkeypatch):
    from fastapi.testclient import TestClient
    saved = {}

    def fake_save(patch):
        saved.update(patch)
        for sec, vals in patch.items():
            config.CONFIG.setdefault(sec, {}).update(vals)
        return config.CONFIG
    monkeypatch.setattr(config, "save_user_config", fake_save)
    c = TestClient(server.app)
    s = c.get("/api/brokerage").json()
    assert s["accounts"] == [] and s["providers"]["snaptrade"]["configured"] is False and s["read_only"]
    # keys: saved under keys:, reported back only as booleans
    r = c.post("/api/brokerage/settings", json={"snaptrade_client_id": CID, "snaptrade_consumer_key": CKEY,
                                                "sync_minutes": 30, "auto_sync": False}).json()
    assert r["ok"] and saved["keys"] == {"snaptrade_client_id": CID, "snaptrade_consumer_key": CKEY}
    assert saved["brokerage"] == {"auto_sync": False, "sync_minutes": 30}
    assert r["providers"]["snaptrade"]["configured"] is True
    assert CKEY not in json.dumps(c.get("/api/brokerage").json()) and CID not in json.dumps(r)
    # masked value coming back = keep the stored key
    saved.clear()
    c.post("/api/brokerage/settings", json={"snaptrade_consumer_key": "••••••-123"})
    assert "keys" not in saved
    assert c.post("/api/brokerage/settings", json={"sync_minutes": "soon"}).status_code == 400
    # sync with a monkeypatched provider
    monkeypatch.setattr(bk, "fetch_snaptrade", lambda http=None: {"accounts": [
        {"external_id": "a1", "name": "Roth", "kind": "roth_ira", "value": 100.0, "cash": 0.0,
         "positions": [{"ticker": "VTI", "shares": 1.0, "price": 100.0, "cost_basis_per_share": 90.0,
                        "market_value": 100.0, "is_cash": False, "kind": "etf"}]}], "notes": []})
    r = c.post("/api/brokerage/sync?wait=1").json()
    assert r["ok"] and r["results"]["snaptrade"]["added"] == 1
    assert c.post("/api/brokerage/sync?provider=fidelity_csv").status_code == 400
    # background sync start + cooldown
    r = c.post("/api/brokerage/sync").json()
    assert r["started"] is True
    import time
    for _ in range(50):
        if not bk._state["syncing"]:
            break
        time.sleep(0.02)
    assert "Try again" in c.post("/api/brokerage/sync").json()["error"]
    # csv upload
    up = c.post("/api/brokerage/import-csv", files={"file": ("p.csv", (FIX / "fidelity_positions.csv").read_bytes(),
                                                             "text/csv")}).json()
    assert up["ok"] and up["accounts"] == 3
    bad = c.post("/api/brokerage/import-csv", files={"file": ("x.csv", b"nothing here", "text/csv")})
    assert bad.status_code == 400 and "header" in bad.json()["error"]
    s = c.get("/api/brokerage").json()
    assert s["totals"]["accounts"] == 4 and "VTI" in s["held"]
    # old portfolio button still works (Alpaca not configured → friendly error)
    assert "Alpaca" in c.post("/api/alpaca/sync").json()["error"]
    # disconnect
    d = c.post("/api/brokerage/disconnect/snaptrade").json()
    assert d["ok"] and saved["keys"] == {"snaptrade_client_id": "", "snaptrade_consumer_key": ""}
    assert c.post("/api/brokerage/disconnect/robinhood").status_code == 404
    assert c.get("/api/brokerage").json()["totals"]["accounts"] == 3


def test_routes_demo(monkeypatch):
    from fastapi.testclient import TestClient
    server.DEMO_MODE = True
    c = TestClient(server.app)
    s = c.get("/api/brokerage").json()
    assert s["demo"] and s["totals"]["accounts"] == 3 and s["positions"]
    assert c.post("/api/brokerage/sync").json()["ok"] is False


def test_fidelity_csv_skips_junk_symbols_and_handles_bom_crlf_parens():
    from stockfinder.engine import brokerage as bk
    src = ('\ufeffAccount Number,Account Name,Symbol,Description,Quantity,Last Price,Current Value,'
           'Total Gain/Loss Dollar,Cost Basis Total,Average Cost Basis,Type\r\n'
           'X123,Individual,AAPL,"APPLE INC, COMMON",10,$232.10,"$2,321.00",($100.50),"$2,421.50",$242.15,Margin\r\n'
           'X123,Individual,<svg onload=x>,evil,1,$1,$1,,$1,$1,Cash\r\n'
           '\r\n"Date downloaded 12/17/2026 9:00 AM ET"\r\n')
    r = bk.parse_positions_csv(src)
    pos = r["accounts"][0]["positions"]
    assert [p["ticker"] for p in pos] == ["AAPL"]
    assert pos[0]["total_gain"] == -100.5 and pos[0]["cost_basis_per_share"] == 242.15
    assert r["skipped"] >= 1


def test_sell_rules_survive_a_temporary_miss():
    bk.import_csv(fidelity_text())
    ko = next(h for h in holdings() if h["ticker"] == "KO" and h["source"] == "broker:fidelity_csv")
    db.update_holding(ko["id"], stop_loss_pct=-8.0, take_profit_pct=25.0, peak_price=75.0)
    # a download where KO briefly comes back without a quantity → the holding drops out…
    blank = "\n".join(l for l in fidelity_text().splitlines() if ",KO," not in l)
    bk.import_csv(blank)
    assert not [h for h in holdings() if h["ticker"] == "KO" and h["source"] == "broker:fidelity_csv"]
    # …and the next normal download brings it back with its rules intact
    bk.import_csv(fidelity_text())
    ko2 = next(h for h in holdings() if h["ticker"] == "KO" and h["source"] == "broker:fidelity_csv")
    assert ko2["stop_loss_pct"] == -8.0 and ko2["take_profit_pct"] == 25.0 and ko2["peak_price"] == 75.0


def test_options_and_treasuries_count_in_value_but_never_mirror():
    src = ('Account Number,Account Name,Symbol,Description,Quantity,Last Price,Current Value,Cost Basis Total,Average Cost Basis,Type\n'
           'X1,Individual,-AAPL270115C200,AAPL JAN 15 2027 200 CALL,1,$12.50,"$1,250.00","$900.00",$9.00,Margin\n'
           'X1,Individual,912797KX4,UNITED STATES TREAS BILLS,5000,$98.91,"$4,945.50","$4,900.00",$98.00,Cash\n'
           'X1,Individual,AAPL,APPLE INC,1,$200,$200,$150,$150,Cash\n')
    pos = {p["ticker"]: p for p in bk.parse_positions_csv(src)["accounts"][0]["positions"]}
    assert pos["AAPL270115C200"]["kind"] == "option" and pos["AAPL270115C200"]["total_gain"] == 350
    assert pos["912797KX4"]["kind"] == "bond" and pos["912797KX4"]["market_value"] == 4945.5
    assert not bk.tradeable("AAPL270115C200", "option") and not bk.tradeable("912797KX4", "bond")
    bk.import_csv(src)
    assert {h["ticker"] for h in holdings() if h["source"] == "broker:fidelity_csv"} == {"AAPL"}


def test_generic_csv_price_next_to_cost_total_is_the_current_price():
    p = bk.parse_positions_csv("Ticker,Shares,Price,Cost Basis Total\nAAPL,10,190,1500\n")["accounts"][0]["positions"][0]
    assert p["price"] == 190 and p["cost_basis_per_share"] == 150
    p = bk.parse_positions_csv("Ticker,Shares,Price\nAAPL,10,150\n")["accounts"][0]["positions"][0]
    assert p["cost_basis_per_share"] == 150
