"""23/5 market sessions, NYSE holidays/early closes, scheduler gating, /api/session payload."""
from datetime import date, datetime, timezone

import pytest

from stockfinder.config import CONFIG
from stockfinder.engine import jobs
from stockfinder.engine import market_calendar as mc


def S(y, m, d, hh, mm=0):
    return jobs.market_session(datetime(y, m, d, hh, mm))


# ---------------------------------------------------------------- weekday windows
@pytest.mark.parametrize("hh,mm,want", [
    (0, 0, "overnight"), (3, 59, "overnight"),
    (4, 0, "pre"), (9, 29, "pre"),
    (9, 30, "open"), (15, 59, "open"),
    (16, 0, "post"), (19, 59, "post"),
    (20, 0, "closed"), (20, 30, "closed"), (20, 59, "closed"),   # 8-9 PM break
    (21, 0, "overnight"), (23, 59, "overnight"),
])
def test_tuesday_windows(hh, mm, want):
    assert S(2026, 12, 15, hh, mm) == want          # Tue Dec 15 2026


def test_weekend_edges():
    assert S(2026, 12, 13, 22) == "overnight"       # Sun night → Mon session
    assert S(2026, 12, 13, 20, 59) == "closed"      # Sun before overnight starts
    assert S(2026, 12, 13, 2) == "closed"           # Sun early morning
    assert S(2026, 12, 11, 22) == "closed"          # Fri night: no overnight into Sat
    assert S(2026, 12, 11, 20, 30) == "closed"
    assert S(2026, 12, 14, 2) == "overnight"        # Mon 2 AM (from Sun 9 PM)
    for hh in (0, 3, 4, 10, 16, 21, 23):
        assert S(2026, 12, 12, hh) == "closed"      # Saturday all day


def test_thanksgiving_2026():
    for hh in (2, 5, 10, 14, 17, 20):
        assert S(2026, 11, 26, hh) == "closed"      # holiday daytime
    assert S(2026, 11, 25, 22) == "closed"          # Wed night: next day is a holiday
    assert S(2026, 11, 25, 17) == "post"            # Wed itself is a normal day
    assert S(2026, 11, 26, 22) == "overnight"       # Thu night → Fri trades
    assert S(2026, 11, 27, 2) == "overnight"


def test_early_closes():
    assert S(2026, 11, 27, 12, 59) == "open"
    assert S(2026, 11, 27, 13, 30) == "post"        # early close 1 PM
    assert S(2026, 11, 27, 17, 30) == "closed"      # late session ends 5 PM
    assert S(2026, 12, 24, 14) == "post"
    assert S(2026, 12, 24, 16, 59) == "post"
    assert S(2026, 12, 24, 17) == "closed"
    assert S(2026, 12, 24, 22) == "closed"          # Christmas tomorrow
    assert S(2026, 12, 25, 12) == "closed"
    assert S(2026, 12, 27, 21, 30) == "overnight"   # Sun after Christmas → Mon 28th


def test_monday_holiday_and_observed_dates():
    assert S(2027, 1, 17, 22) == "closed"           # Sun before MLK Day
    assert S(2027, 1, 18, 2) == "closed"            # MLK Day
    assert S(2027, 1, 18, 22) == "overnight"        # MLK evening → Tue
    assert S(2027, 12, 24, 10) == "closed"          # Christmas observed (Fri)
    assert S(2027, 12, 23, 22) == "closed"
    assert mc.is_trading_day(date(2028, 1, 3))      # Jan 1 2028 Sat: no observed holiday
    assert S(2028, 7, 3, 13, 30) == "post"          # early close before July 4


def test_default_is_now(monkeypatch):
    monkeypatch.setattr(jobs, "now_et", lambda: datetime(2026, 12, 14, 10, 0))
    assert jobs.market_session() == "open"


def test_tz_aware_input_converted_to_et():
    if mc._ET is None:
        pytest.skip("no tz data")
    # 15:00 UTC on Dec 15 2026 = 10:00 EST
    assert mc.session(datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc)) == "open"
    # 02:00 UTC Tue = 21:00 EST Mon
    assert mc.session(datetime(2026, 12, 15, 2, 0, tzinfo=timezone.utc)) == "overnight"


# ---------------------------------------------------------------- calendar helpers
def test_trading_day_helpers():
    assert mc.next_trading_day(date(2026, 12, 11)) == date(2026, 12, 14)
    assert mc.next_trading_day(date(2026, 12, 24)) == date(2026, 12, 28)
    assert mc.prev_trading_day(date(2026, 11, 27)) == date(2026, 11, 25)
    assert mc.close_time(date(2026, 12, 24)).hour == 13
    assert mc.close_time(date(2026, 12, 23)).hour == 16


@pytest.mark.parametrize("dt,want", [
    (datetime(2026, 12, 12, 15, 40), "2026-12-14"),   # Sat → Mon
    (datetime(2026, 12, 11, 22), "2026-12-14"),       # Fri night → Mon
    (datetime(2026, 12, 13, 22), "2026-12-14"),       # Sun overnight → Mon
    (datetime(2026, 12, 14, 2), "2026-12-14"),        # Mon overnight tail
    (datetime(2026, 12, 14, 17), "2026-12-14"),       # Mon after-hours
    (datetime(2026, 12, 14, 20, 30), "2026-12-15"),   # break → next day
    (datetime(2026, 12, 14, 21, 30), "2026-12-15"),   # Mon overnight → Tue
    (datetime(2026, 11, 26, 12), "2026-11-27"),       # holiday → next day
    (datetime(2026, 12, 24, 18), "2026-12-28"),       # after early close, Xmas next
])
def test_trading_date(dt, want):
    assert mc.info(dt)["trading_date"] == want


def test_info_notes_and_next_open():
    i = mc.info(datetime(2026, 12, 12, 15, 40))
    assert i["session"] == "closed" and i["label"] == "Closed"
    assert i["note"] == "Closed for the weekend"
    assert i["next_open"] == "Mon Dec 14, 9:30 AM ET"
    assert "break" in mc.info(datetime(2026, 12, 15, 20, 30))["note"].lower()
    assert mc.info(datetime(2026, 12, 11, 20, 30))["note"] == "Closed for the weekend"
    assert "Thanksgiving" in mc.info(datetime(2026, 11, 25, 20, 30))["note"]
    assert "Thanksgiving" in mc.info(datetime(2026, 11, 25, 22))["note"]
    assert "Christmas" in mc.info(datetime(2026, 12, 24, 17, 30))["note"]
    assert mc.info(datetime(2026, 11, 26, 12))["note"].startswith("Holiday")
    ov = mc.info(datetime(2026, 11, 26, 22))      # holiday evening, overnight trading
    assert ov["session"] == "overnight" and "liquidity" in ov["note"].lower()
    assert ov["label"] == "Overnight session"
    assert "Early close" in mc.info(datetime(2026, 12, 24, 10))["note"]
    assert mc.info(datetime(2026, 12, 15, 8))["next_open"] == "Tue Dec 15, 9:30 AM ET"
    assert mc.info(datetime(2026, 12, 31, 12))["next_open"] == "Mon Jan 4, 9:30 AM ET"  # no zero-pad


def test_upcoming_holidays():
    h = mc.upcoming_holidays(date(2026, 12, 12), 4)
    assert [x["date"] for x in h] == ["2026-12-24", "2026-12-25", "2027-01-01", "2027-01-18"]
    assert h[0]["kind"] == "early" and h[1]["kind"] == "closed"
    assert all(set(x) == {"date", "name", "kind"} for x in h)
    assert mc.upcoming_holidays(datetime(2026, 12, 12, 9), 1)[0]["date"] == "2026-12-24"


# ---------------------------------------------------------------- scheduler gating
@pytest.fixture
def sched_cfg():
    saved = dict(CONFIG["schedule"])
    CONFIG["schedule"].update(auto_scan=True, every_minutes=5, market_hours_only=True,
                              extended_hours=False, overnight=False)
    yield CONFIG["schedule"]
    CONFIG["schedule"].clear()
    CONFIG["schedule"].update(saved)


def _gate(monkeypatch, sess, **cfg):
    CONFIG["schedule"].update(cfg)
    monkeypatch.setattr(jobs, "market_session", lambda dt=None: sess)
    s = jobs.Scheduler(lambda: True)
    s.last_auto = 0.0                                # long overdue
    return s.should_run_now()


def test_scheduler_gating(monkeypatch, sched_cfg):
    assert _gate(monkeypatch, "open") is True
    assert _gate(monkeypatch, "closed") is False
    assert _gate(monkeypatch, "pre") is False
    assert _gate(monkeypatch, "post") is False
    assert _gate(monkeypatch, "overnight") is False
    assert _gate(monkeypatch, "pre", extended_hours=True) is True
    assert _gate(monkeypatch, "post", extended_hours=True) is True
    assert _gate(monkeypatch, "overnight", extended_hours=True) is False   # needs its own flag
    assert _gate(monkeypatch, "overnight", overnight=True) is True
    assert _gate(monkeypatch, "closed", extended_hours=True, overnight=True) is False
    assert _gate(monkeypatch, "pre", extended_hours=False, overnight=True) is False


def test_scheduler_gating_off_hours_allowed(monkeypatch, sched_cfg):
    assert _gate(monkeypatch, "closed", market_hours_only=False) is True
    assert _gate(monkeypatch, "open", auto_scan=False) is False


def test_scheduler_not_due(monkeypatch, sched_cfg):
    import time
    monkeypatch.setattr(jobs, "market_session", lambda dt=None: "open")
    s = jobs.Scheduler(lambda: True)
    s.last_auto = time.time()
    assert s.should_run_now() is False


def test_scheduler_info_keys(monkeypatch, sched_cfg):
    monkeypatch.setattr(jobs, "now_et", lambda: datetime(2026, 12, 13, 22, 0))
    CONFIG["schedule"]["overnight"] = True
    i = jobs.Scheduler(lambda: True).info()
    for k in ("auto_scan", "every_minutes", "depth", "market_hours_only", "session",
              "et_time", "next_due_in_s", "overnight", "session_label", "session_note"):
        assert k in i
    assert i["overnight"] is True
    assert i["session"] == "overnight" and i["session_label"] == "Overnight session"
    assert i["et_time"] == "Sun 22:00 ET"


# ---------------------------------------------------------------- /api/session payload
def test_session_payload_shape(monkeypatch):
    monkeypatch.setattr(jobs, "now_et", lambda: datetime(2026, 12, 12, 15, 40))
    p = jobs.session_payload()
    assert set(p) == {"session", "label", "note", "next_open", "trading_date", "et_time", "holidays"}
    assert p["session"] == "closed"
    assert p["et_time"] == "Sat 15:40 ET"
    assert p["next_open"] == "Mon Dec 14, 9:30 AM ET"
    assert p["trading_date"] == "2026-12-14"
    assert len(p["holidays"]) == 4
    assert p["holidays"][0] == {"date": "2026-12-24", "name": "Christmas Eve", "kind": "early"}
    import json
    json.dumps(p)                                   # JSON-serialisable


def test_session_payload_explicit_dt():
    p = jobs.session_payload(datetime(2026, 12, 15, 22, 0))
    assert p["session"] == "overnight" and p["trading_date"] == "2026-12-16"
