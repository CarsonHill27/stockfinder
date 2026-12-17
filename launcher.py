#!/usr/bin/env python3
"""StockFinder desktop app — the entry point for StockFinder.exe.

What it does, in order:
  1. If StockFinder is already running, focus that window and exit
     (so a pinned taskbar icon never starts a second copy).
  2. Start the local API server on 127.0.0.1 (never reachable from your network).
  3. Put an icon in the system tray: open, scan now, auto-scan toggle, quit.
     Sell alerts / new Strong Buys show up as Windows notifications from here.
  4. Open the dashboard in its own native window (pywebview → Edge WebView2).
     Because the window belongs to StockFinder.exe, pinning the exe to the
     taskbar pins *this* window. Closing it hides to the tray and keeps scanning.

Fallbacks: no pywebview → Edge "app mode" window → default browser.

Flags:  --tray      start hidden in the tray (used by "launch at startup")
        --browser   use your browser instead of the app window
        --server    headless: API server only, no window, no tray
"""
from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

HOST = "127.0.0.1"


# ------------------------------------------------------------------ plumbing --
def _fix_stdio(log_path: Path) -> None:
    """A windowed .exe has no console: sys.stdout is None and the first print
    (or uvicorn's logger) would crash. Point both streams at a log file."""
    if sys.stdout is None or sys.stderr is None:
        fh = open(log_path, "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or fh
        sys.stderr = sys.stderr or fh


def _port_is_ours(port: int) -> bool:
    try:
        import requests
        r = requests.get(f"http://{HOST}:{port}/api/health", timeout=1.5)
        return r.ok and r.json().get("app") == "stockfinder"
    except Exception:
        return False


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((HOST, port))
            return True
        except OSError:
            return False


def _pick_port(preferred: int) -> int:
    for p in range(preferred, preferred + 20):
        if _port_free(p):
            return p
    return preferred


def _network_ok() -> bool:
    """Live if *any* core source answers (Reddit alone can be blocked now).

    All three are tried at the same time and the first good answer wins, so a
    normal launch waits ~0.3 s here instead of up to 18 s when one is slow."""
    import requests
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
    urls = ("https://query1.finance.yahoo.com/v8/finance/chart/SPY?range=1d",
            "https://apewisdom.io/api/v1.0/filter/all-stocks/page/1",
            "https://www.reddit.com/r/stocks/hot.json?limit=1")

    def probe(url):
        try:
            r = requests.get(url, timeout=4, headers={"User-Agent": "Mozilla/5.0 stockfinder"})
            return r.status_code < 500
        except Exception:
            return False
    pool = ThreadPoolExecutor(max_workers=3)
    pending = {pool.submit(probe, u) for u in urls}
    try:
        while pending:
            done, pending = wait(pending, timeout=5, return_when=FIRST_COMPLETED)
            if not done:
                return False
            if any(f.result() for f in done):
                return True
        return False
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _find_edge() -> str | None:
    for p in (os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
              os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
              os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe")):
        if os.path.exists(p):
            return p
    return shutil.which("msedge") or shutil.which("chrome") or shutil.which("google-chrome")


def _icon_image():
    """Tray icon: the bundled PNG, or a drawn fallback."""
    from PIL import Image, ImageDraw
    for base in (Path(getattr(sys, "_MEIPASS", "")), Path(__file__).parent):
        p = base / "stockfinder" / "web" / "icons" / "icon-256.png"
        if p.exists():
            return Image.open(p)
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, 62, 62), 14, fill=(19, 24, 36))
    d.line([(12, 46), (26, 32), (36, 40), (52, 18)], fill=(76, 141, 255), width=6)
    return img


# --------------------------------------------------------------------- main ---
def main() -> None:
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--tray", action="store_true")
    ap.add_argument("--browser", action="store_true")
    ap.add_argument("--server", action="store_true")
    args, _ = ap.parse_known_args()

    from stockfinder.config import CONFIG, DATA_DIR, ROOT
    _fix_stdio(DATA_DIR / "stockfinder.log")

    preferred = int(CONFIG["app"].get("port", 8765))

    # 1. single instance --------------------------------------------------
    if _port_is_ours(preferred):
        url = f"http://{HOST}:{preferred}"
        try:
            import requests
            requests.post(url + "/api/ui/show", timeout=2)
        except Exception:
            pass
        if args.browser:
            webbrowser.open(url)
        return

    # 2. server -----------------------------------------------------------
    # check the network while the heavy imports load, instead of one after the other
    net: dict = {}
    probe = threading.Thread(target=lambda: net.update(live=_network_ok()), daemon=True)
    probe.start()
    import uvicorn
    from stockfinder import integrations, server

    port = _pick_port(preferred)
    url = f"http://{HOST}:{port}"
    probe.join(6)
    live = bool(net.get("live"))
    server.DEMO_MODE = not live
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] StockFinder {url} "
          f"({'LIVE' if live else 'DEMO'}) data={ROOT}")

    uv = uvicorn.Server(uvicorn.Config(server.app, host=HOST, port=port,
                                       log_level="warning", log_config=None))
    threading.Thread(target=uv.run, daemon=True, name="api").start()
    for _ in range(100):           # wait until it accepts connections
        if not _port_free(port):
            break
        time.sleep(0.05)

    if args.server:
        print("Headless mode — Ctrl+C to stop.")
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            return

    # first frozen launch: drop a Start-menu shortcut so it's searchable/pinnable
    if getattr(sys, "frozen", False) and os.name == "nt":
        marker = DATA_DIR / ".shortcut_done"
        if not marker.exists():
            def _mk():
                from stockfinder import desktop_os
                if desktop_os.make_shortcut(desktop_os.start_menu_dir() / "StockFinder.lnk"):
                    marker.write_text("1")
            threading.Thread(target=_mk, daemon=True).start()

    # 3. tray ---------------------------------------------------------------
    state = {"window": None, "quitting": False, "tray": None}

    def show_window():
        w = state["window"]
        if w is not None:
            try:
                w.show()
                w.restore()
            except Exception:
                pass
        else:
            webbrowser.open(url)

    server.SHOW_WINDOW = show_window

    def quit_app(*_):
        state["quitting"] = True
        try:
            if state["tray"]:
                state["tray"].stop()
        except Exception:
            pass
        w = state["window"]
        if w is not None:
            try:
                w.destroy()
                return
            except Exception:
                pass
        os._exit(0)

    try:
        import pystray

        def scan_now(*_):
            from stockfinder.engine import jobs
            jobs.runner.start(server.DEMO_MODE, CONFIG["schedule"].get("depth"), "tray")
            if state["tray"]:
                state["tray"].notify("Scan started — you'll get a toast if anything fires.",
                                     "StockFinder")

        def toggle_auto(*_):
            from stockfinder.config import save_user_config
            save_user_config({"schedule": {"auto_scan": not CONFIG["schedule"].get("auto_scan")}})

        menu = pystray.Menu(
            pystray.MenuItem("Open StockFinder", lambda *_: show_window(), default=True),
            pystray.MenuItem("Scan now", scan_now),
            pystray.MenuItem("Auto-scan", toggle_auto,
                             checked=lambda _: bool(CONFIG["schedule"].get("auto_scan"))),
            pystray.MenuItem("Open in browser", lambda *_: webbrowser.open(url)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", quit_app))
        tray = pystray.Icon("StockFinder", _icon_image(), "StockFinder", menu)
        state["tray"] = tray
        tray.run_detached()

        def toast(title: str, body: str) -> None:
            try:
                tray.notify(body[:250], title[:60])
            except Exception:
                pass
        integrations.desktop_notifier = toast
    except Exception as e:  # tray is a nicety, never a blocker
        print(f"Tray unavailable: {e}")

    # 4. window -------------------------------------------------------------
    if not args.browser:
        try:
            import webview  # pywebview
            class DesktopApi:
                """Called from the page as window.pywebview.api.* (F11 → fullscreen)."""
                def toggle_fullscreen(self):
                    try:
                        state["window"].toggle_fullscreen()
                        return True
                    except Exception:
                        return False

            win = webview.create_window(
                "StockFinder", url, width=1600, height=960, min_size=(980, 640),
                background_color="#0D0A1C", text_select=True, js_api=DesktopApi(),
                maximized=bool(CONFIG["app"].get("start_maximized", True)),
                hidden=args.tray or bool(CONFIG["app"].get("start_minimized")))
            state["window"] = win

            def on_closing():
                if state["quitting"] or not CONFIG["app"].get("close_to_tray", True) \
                        or state["tray"] is None:
                    return True
                try:
                    # hide off the GUI thread: this handler runs inside the
                    # WinForms close event, and re-entering it can deadlock
                    threading.Timer(0.05, win.hide).start()
                    if state["tray"] and not state.get("hinted"):
                        state["hinted"] = True
                        state["tray"].notify("Still running in the tray — right-click the "
                                             "icon to quit.", "StockFinder")
                except Exception:
                    return True
                return False   # cancel the close: hide to tray instead
            win.events.closing += on_closing

            storage = Path(os.environ.get("LOCALAPPDATA", str(DATA_DIR))) / "StockFinder" / "webview"
            storage.mkdir(parents=True, exist_ok=True)
            webview.start(private_mode=False, storage_path=str(storage))
            # window destroyed (Quit, or closed with close_to_tray off) → exit
            state["quitting"] = True
            try:
                if state["tray"]:
                    state["tray"].stop()
            except Exception:
                pass
            os._exit(0)
        except Exception as e:
            print(f"Native window unavailable ({e}); falling back to app-mode browser.")

    if not args.tray:
        edge = None if args.browser else _find_edge()
        if edge:
            prof = Path(os.environ.get("LOCALAPPDATA", str(DATA_DIR))) / "StockFinder" / "edge"
            subprocess.Popen([edge, f"--app={url}", f"--user-data-dir={prof}",
                              "--window-size=1600,960"]
                             + (["--start-maximized"] if CONFIG["app"].get("start_maximized", True) else []))
        else:
            webbrowser.open(url)

    try:
        while not state["quitting"]:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    os._exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        import traceback
        traceback.print_exc()
        try:
            from stockfinder.config import DATA_DIR
            (DATA_DIR / "crash.log").write_text(traceback.format_exc())
        except Exception:
            pass
        if sys.stdin and sys.stdin.isatty():
            input(f"\nStockFinder failed to start: {e}\nPress Enter to close…")
        sys.exit(1)
