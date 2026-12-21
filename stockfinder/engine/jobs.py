"""Background scan runner + auto-scan scheduler.

v1 ran a scan inside the HTTP request, so the button spun for minutes with no
idea what was happening, and auto-scanning needed cron/Task Scheduler. v2 runs
scans on a worker thread that publishes progress, and a scheduler thread that
fires scans on an interval (optionally only during US market hours) — so the
tray app can sit there all day watching the tape and pinging your phone.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from ..config import CONFIG
from . import market_calendar

try:  # Windows Pythons ship without tz data unless `tzdata` is installed
    from zoneinfo import ZoneInfo
    _ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover
    _ET = None


def now_et() -> datetime:
    if _ET is not None:
        return datetime.now(_ET)
    # Fallback: US DST runs 2nd Sunday of March → 1st Sunday of November
    utc = datetime.now(timezone.utc)
    y = utc.year
    mar = datetime(y, 3, 8, 7, tzinfo=timezone.utc)
    mar += timedelta(days=(6 - mar.weekday()) % 7)
    nov = datetime(y, 11, 1, 6, tzinfo=timezone.utc)
    nov += timedelta(days=(6 - nov.weekday()) % 7)
    off = -4 if mar <= utc < nov else -5
    return utc + timedelta(hours=off)


def market_session(dt: datetime | None = None) -> str:
    """'overnight' | 'pre' | 'open' | 'post' | 'closed' — 23/5 sessions, NYSE
    holidays and early closes (see market_calendar)."""
    return market_calendar.session(dt or now_et())


def session_payload(dt: datetime | None = None) -> dict[str, Any]:
    """Body of GET /api/session."""
    d = market_calendar.to_et(dt or now_et())
    inf = market_calendar.info(d)
    return {"session": inf["session"], "label": inf["label"], "note": inf["note"],
            "next_open": inf["next_open"], "trading_date": inf["trading_date"],
            "et_time": d.strftime("%a %H:%M ET"),
            "holidays": market_calendar.upcoming_holidays(d.date(), 4)}


class ScanRunner:
    """One scan at a time, with progress anyone can poll."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.state: dict[str, Any] = {"running": False, "step": "", "started": None,
                                      "finished": None, "error": None, "depth": None,
                                      "trigger": None, "log": []}
        self.result: dict[str, Any] = {}
        self.listeners: list[Callable[[dict], None]] = []

    def _progress(self, msg: str) -> None:
        self.state["step"] = msg
        self.state["log"] = (self.state["log"] + [
            {"t": round(time.time() - (self.state["started"] or time.time()), 1),
             "msg": msg}])[-30:]

    def start(self, demo: bool, depth: str | None, trigger: str = "manual") -> bool:
        if not self.lock.acquire(blocking=False):
            return False
        self.state.update(running=True, step="Starting…", started=time.time(),
                          finished=None, error=None, depth=depth, trigger=trigger, log=[])

        def _go():
            from ..scan import run_scan
            try:
                res = run_scan(demo=demo, depth=depth, progress=self._progress)
                self.result = res
                for fn in list(self.listeners):
                    try:
                        fn(res)
                    except Exception:
                        pass
                self.state["step"] = "Done"
            except Exception as e:  # surface it to the UI instead of dying quietly
                import traceback
                traceback.print_exc()
                self.state["error"] = f"{type(e).__name__}: {e}"
                self.state["step"] = "Failed"
            finally:
                self.state["running"] = False
                self.state["finished"] = time.time()
                self.lock.release()

        threading.Thread(target=_go, daemon=True, name="scan").start()
        return True

    def status(self) -> dict[str, Any]:
        s = dict(self.state)
        if s.get("started"):
            end = s.get("finished") or time.time()
            s["elapsed"] = round(end - s["started"], 1)
        return s


runner = ScanRunner()


# extra periodic jobs registered by feature modules (called ~every 5 min; best if they catch their own errors)
TICKS: list[Callable[[], Any]] = []


class Scheduler:
    def __init__(self, demo_flag: Callable[[], bool]) -> None:
        self.demo_flag = demo_flag
        self.last_auto: float = 0.0
        self.next_due: float | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def should_run_now(self) -> bool:
        sc = CONFIG["schedule"]
        if not sc.get("auto_scan"):
            self.next_due = None
            return False
        every = max(5, int(sc.get("every_minutes", 30))) * 60
        due = self.last_auto + every
        self.next_due = due
        if time.time() < due:
            return False
        if sc.get("market_hours_only", True):
            sess = market_session()
            if sess == "closed":
                return False
            if sess in ("pre", "post") and not sc.get("extended_hours"):
                return False
            if sess == "overnight" and not sc.get("overnight"):
                return False
        return True

    def loop(self) -> None:
        last_gaps = 0.0
        while not self._stop.wait(20):
            # extended-hours / gap watcher: every 5 min whenever any session is live
            if time.time() - last_gaps > 300:
                last_gaps = time.time()
                try:
                    from . import gaps
                    gaps.tick(demo=self.demo_flag())
                except Exception:
                    pass
                for fn in list(TICKS):
                    try:
                        fn()
                    except Exception:
                        pass
            try:
                if self.should_run_now() and not runner.state["running"]:
                    if runner.start(self.demo_flag(), CONFIG["schedule"].get("depth"),
                                    trigger="auto"):
                        self.last_auto = time.time()
            except Exception:
                pass

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        # first auto-scan waits one interval after launch instead of firing on boot
        self.last_auto = time.time() - 60 * max(5, int(CONFIG["schedule"].get("every_minutes", 30))) + 90
        self._thread = threading.Thread(target=self.loop, daemon=True, name="scheduler")
        self._thread.start()

    def info(self) -> dict[str, Any]:
        sc = CONFIG["schedule"]
        now = now_et()
        inf = market_calendar.info(now)
        return {"auto_scan": bool(sc.get("auto_scan")), "every_minutes": sc.get("every_minutes"),
                "depth": sc.get("depth"), "market_hours_only": sc.get("market_hours_only"),
                "session": inf["session"], "et_time": now.strftime("%a %H:%M ET"),
                "next_due_in_s": max(0, int(self.next_due - time.time())) if self.next_due else None,
                "overnight": bool(sc.get("overnight")),
                "session_label": inf["label"], "session_note": inf["note"]}
