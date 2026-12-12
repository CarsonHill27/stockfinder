#!/usr/bin/env python3
"""Run a StockFinder scan on a schedule and (optionally) send notifications.

v2 note: you usually don't need this any more — the desktop app has a built-in
scheduler (Settings → Auto-scan) and pushes alerts to Discord / ntfy / Windows
notifications. This script is kept for headless use (a server, cron, Task
Scheduler):  */30 13-20 * * 1-5   cd /path/to/stockfinder && python scheduled_scan.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from stockfinder.scan import run_scan


def notify(alerts: list[dict]) -> None:
    """Sell alerts are also pushed by the scan itself to every channel set up in
    Settings → Notifications (Discord / ntfy / desktop). This just prints them."""
    for a in alerts:
        print(f"  {a['ticker']}: {a['message']}")


def main() -> None:
    result = run_scan(demo=False, notify=notify)
    s = result["summary"]
    print(f"[scan] {s['tickers_found']} tickers, {s['degen_count']} degen, "
          f"{len(result['alerts_fired'])} alerts "
          f"({'DEMO' if s['used_demo'] else 'LIVE'})")


if __name__ == "__main__":
    main()
