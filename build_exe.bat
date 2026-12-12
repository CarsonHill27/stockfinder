@echo off
setlocal EnableDelayedExpansion
title Build StockFinder.exe
cd /d "%~dp0"

echo ============================================================
echo   Building StockFinder.exe  (v2 desktop app)
echo ============================================================
echo.
echo   Packages StockFinder into one .exe with its own window and
echo   tray icon. Python is needed for this build step only.
echo.

REM --- Is an old copy running? It would lock StockFinder.exe ------------
tasklist /FI "IMAGENAME eq StockFinder.exe" 2>nul | find /I "StockFinder.exe" >nul
if not errorlevel 1 (
  echo   [!] StockFinder.exe is running ^(check the system tray^).
  echo       Press any key to close it and continue, or close this window to cancel.
  pause >nul
  taskkill /IM StockFinder.exe /F >nul 2>&1
  timeout /t 2 >nul
)

REM --- Find Python -------------------------------------------------------
set "PY="
py -3 --version >nul 2>&1 && set "PY=py -3"
if not defined PY ( python --version >nul 2>&1 && set "PY=python" )
if not defined PY (
  echo   [X] Python not found. Install from https://www.python.org/downloads/
  echo       and tick "Add python.exe to PATH", then re-run.
  pause
  exit /b 1
)

REM --- Build OUTSIDE OneDrive (OneDrive locks files mid-build) ----------
set "APPDIR=%LOCALAPPDATA%\StockFinder"
set "VENV=%APPDIR%\venv"
set "WORK=%APPDIR%\build"
set "DIST=%APPDIR%\dist"

if not exist "%VENV%\Scripts\python.exe" (
  echo   Creating build environment...
  %PY% -m venv "%VENV%"
  if errorlevel 1 ( echo   [X] Could not create virtual environment. & pause & exit /b 1 )
)
set "VPY=%VENV%\Scripts\python.exe"

echo   [1/5] Upgrading pip...
"%VPY%" -m pip install --upgrade pip --quiet
if errorlevel 1 ( echo   [X] pip upgrade failed. & pause & exit /b 1 )

echo   [2/5] Installing core dependencies...
"%VPY%" -m pip install -r requirements.txt --quiet
if errorlevel 1 (
  echo   [X] Core dependency install failed - see the error above.
  echo       Try deleting "%APPDIR%" and re-running.
  pause
  exit /b 1
)

echo   [3/5] Installing desktop shell ^(window + tray^)...
"%VPY%" -m pip install -r requirements-desktop.txt --quiet
if errorlevel 1 (
  echo   [!] Desktop shell failed to install. The app will still work, but
  echo       opens in an Edge app window instead of its own native window.
)

echo   [4/5] Installing PyInstaller...
"%VPY%" -m pip install --upgrade pyinstaller pyinstaller-hooks-contrib --quiet
if errorlevel 1 ( echo   [X] PyInstaller install failed. & pause & exit /b 1 )

echo   [5/5] Packaging ^(a minute or two^)...
"%VENV%\Scripts\pyinstaller.exe" StockFinder.spec --noconfirm --clean --log-level WARN ^
    --workpath "%WORK%" --distpath "%DIST%"
if errorlevel 1 (
  echo.
  echo   [X] Build failed - see the error above.
  pause
  exit /b 1
)
if not exist "%DIST%\StockFinder.exe" (
  echo   [X] Build reported success but no .exe was produced.
  pause
  exit /b 1
)

copy /y "%DIST%\StockFinder.exe" "StockFinder.exe" >nul
if errorlevel 1 ( echo   [X] Could not copy the .exe here ^(is it still running?^). & pause & exit /b 1 )

echo.
echo ============================================================
echo   Done:  %CD%\StockFinder.exe
echo ============================================================
echo.
echo   PIN IT:  launch StockFinder.exe, then right-click its taskbar
echo            icon and choose "Pin to taskbar".  (It also adds itself
echo            to the Start menu on first launch.)
echo.
echo   Keep StockFinder.exe, config.yaml and the data\ folder together.
echo.
choice /M "Launch StockFinder now"
if not errorlevel 2 start "" "%CD%\StockFinder.exe"
