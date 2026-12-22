"""Windows niceties: Start-menu / Desktop shortcuts and launch-at-startup.

Shortcuts are created through PowerShell's WScript.Shell COM object so we don't
need pywin32 (another compiled dependency). A shortcut pointing at
StockFinder.exe is what you right-click → *Pin to taskbar*; because the window
belongs to the exe itself (pywebview), the pinned icon and the running window
are the same taskbar button.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

APP_NAME = "StockFinder"


def is_windows() -> bool:
    return os.name == "nt"


def exe_target() -> tuple[str, str, str]:
    """(target, arguments, working_dir) that launches the app windowlessly."""
    from .config import APP_DIR
    if getattr(sys, "frozen", False):
        return sys.executable, "", str(Path(sys.executable).parent)
    pyw = Path(sys.executable).with_name("pythonw.exe")
    py = str(pyw if pyw.exists() else sys.executable)
    return py, f'"{APP_DIR / "launcher.py"}"', str(APP_DIR)


def icon_path() -> str:
    from .config import APP_DIR
    if getattr(sys, "frozen", False):
        return sys.executable          # the icon is embedded in the exe
    for p in (APP_DIR / "stockfinder" / "web" / "icons" / "stockfinder.ico",
              Path(getattr(sys, "_MEIPASS", ".")) / "stockfinder" / "web" / "icons" / "stockfinder.ico",
              Path(__file__).parent / "web" / "icons" / "stockfinder.ico"):
        if p.exists():
            return str(p)
    return ""


def _ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def make_shortcut(lnk_path: Path, extra_args: str = "") -> bool:
    if not is_windows():
        return False
    target, args, wd = exe_target()
    args = (args + " " + extra_args).strip()
    icon = icon_path()
    script = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut(" + _ps_quote(str(lnk_path)) + ");"
        "$s.TargetPath=" + _ps_quote(target) + ";"
        "$s.Arguments=" + _ps_quote(args) + ";"
        "$s.WorkingDirectory=" + _ps_quote(wd) + ";"
        + ("$s.IconLocation=" + _ps_quote(icon + ",0") + ";" if icon else "")
        + "$s.Description='StockFinder - stock signal scanner';$s.Save()")
    try:
        lnk_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-Command", script], check=True, capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=30)
        return lnk_path.exists()
    except Exception:
        return False


def start_menu_dir() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def startup_dir() -> Path:
    return start_menu_dir() / "Startup"


def desktop_dir() -> Path:
    home = Path(os.environ.get("USERPROFILE", str(Path.home())))
    for d in (home / "OneDrive" / "Desktop", home / "Desktop"):
        if d.exists():
            return d
    return home / "Desktop"


def install_shortcuts() -> dict:
    return {"start_menu": make_shortcut(start_menu_dir() / f"{APP_NAME}.lnk"),
            "desktop": make_shortcut(desktop_dir() / f"{APP_NAME}.lnk")}


def set_startup(enabled: bool) -> bool:
    lnk = startup_dir() / f"{APP_NAME}.lnk"
    if not is_windows():
        return False
    if enabled:
        return make_shortcut(lnk, "--tray")
    try:
        if lnk.exists():
            lnk.unlink()
        return True
    except Exception:
        return False
