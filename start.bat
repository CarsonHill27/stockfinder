@echo off
setlocal EnableDelayedExpansion
title StockFinder
cd /d "%~dp0"

echo ============================================================
echo   StockFinder - starting up
echo ============================================================
echo.

REM --- Find Python -------------------------------------------------------
set "PY="
py -3 --version >nul 2>&1 && set "PY=py -3"
if not defined PY ( python --version >nul 2>&1 && set "PY=python" )
if not defined PY (
  echo   [X] Python was not found on this PC.
  echo.
  echo   Install Python 3.10 or newer from:
  echo       https://www.python.org/downloads/
  echo.
  echo   IMPORTANT: on the first installer screen, tick
  echo       "Add python.exe to PATH"
  echo   then re-run this file.
  echo.
  pause
  exit /b 1
)
for /f "tokens=2" %%v in ('%PY% --version 2^>^&1') do set "PYVER=%%v"
echo   [1/3] Python !PYVER! found.

REM --- Virtual environment ----------------------------------------------
REM Kept OUTSIDE this folder on purpose: it holds thousands of small files and
REM this project lives in OneDrive, which would sync every one of them and can
REM lock files mid-install.
set "APPDIR=%LOCALAPPDATA%\StockFinder"
set "VENV=%APPDIR%\venv"
set "STAMP=%APPDIR%\.installed"

if not exist "%VENV%\Scripts\python.exe" (
  echo   [2/3] Creating virtual environment ^(first run only^)...
  %PY% -m venv "%VENV%"
  if errorlevel 1 ( echo   [X] Could not create virtual environment. & pause & exit /b 1 )
  if exist "%STAMP%" del "%STAMP%"
) else (
  echo   [2/3] Virtual environment ready.
)
set "VPY=%VENV%\Scripts\python.exe"

REM --- Dependencies ------------------------------------------------------
set "NEEDINSTALL="
if not exist "%STAMP%" set "NEEDINSTALL=1"
if exist "%STAMP%" ( findstr /C:"installed-v2" "%STAMP%" >nul || set "NEEDINSTALL=1" )
if defined NEEDINSTALL (
  echo   [3/3] Installing dependencies ^(first run only^)...
  "%VPY%" -m pip install --upgrade pip --quiet
  if errorlevel 1 ( echo   [X] pip upgrade failed. & pause & exit /b 1 )
  "%VPY%" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo.
    echo   [X] Dependency install failed - see the error above.
    echo.
    echo   If it mentions building a package from source, that package has no
    echo   wheel for Python !PYVER! and you have no C++ build tools. Try:
    echo     1^) Delete "%APPDIR%" and re-run this file, or
    echo     2^) Install Python 3.12 or 3.13 and re-run.
    echo.
    pause
    exit /b 1
  )
  "%VPY%" -m pip install -r requirements-desktop.txt
  if errorlevel 1 echo   [!] Desktop window/tray packages failed - using an Edge app window instead.
  echo installed-v2> "%STAMP%"
) else (
  echo   [3/3] Dependencies ready.
)

if not exist "config.yaml" (
  copy /y "config.example.yaml" "config.yaml" >nul
  echo       Created config.yaml - edit it to tune subreddits and weights.
)

echo.
echo   Launching the StockFinder window... (this console shows logs/errors)
echo   Tip: build_exe.bat makes a proper StockFinder.exe you can pin to the taskbar.
echo.
"%VPY%" launcher.py

echo.
echo   StockFinder has stopped.
pause
