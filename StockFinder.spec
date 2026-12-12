# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for StockFinder v2 (windowed desktop app).

Build on Windows:   build_exe.bat   (or: pyinstaller StockFinder.spec --noconfirm)
"""
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

datas = [
    ('stockfinder/web', 'stockfinder/web'),
    ('config.example.yaml', '.'),
    ('sample_portfolio.csv', '.'),
]
binaries = []
hidden = [
    'uvicorn.logging', 'uvicorn.loops', 'uvicorn.loops.auto',
    'uvicorn.protocols', 'uvicorn.protocols.http', 'uvicorn.protocols.http.auto',
    'uvicorn.protocols.websockets', 'uvicorn.protocols.websockets.auto',
    'uvicorn.lifespan', 'uvicorn.lifespan.on', 'uvicorn.lifespan.off',
    'vaderSentiment', 'feedparser', 'yaml', 'tzdata',
] + collect_submodules('stockfinder')

# Desktop shell — bundled only if installed, so the build never hard-fails on it.
for pkg in ('webview', 'pystray', 'clr_loader', 'pythonnet', 'PIL'):
    try:
        __import__(pkg)
    except Exception:
        continue
    hidden += collect_submodules(pkg)
    datas += collect_data_files(pkg)
    binaries += collect_dynamic_libs(pkg)
try:
    datas += collect_data_files('tzdata')
except Exception:
    pass

a = Analysis(
    ['launcher.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden + ['clr'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['matplotlib', 'tkinter', 'PyQt5', 'PyQt6', 'PySide2', 'PySide6',
              'notebook', 'IPython', 'pandas', 'numpy', 'yfinance', 'scipy'],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='StockFinder',
    icon='stockfinder/web/icons/stockfinder.ico',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,            # UPX-packed exes trip antivirus heuristics; not worth it
    runtime_tmpdir=None,
    console=False,        # a real app: no console window. Logs → data/stockfinder.log
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
