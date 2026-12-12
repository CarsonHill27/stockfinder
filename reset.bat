@echo off
title Reset StockFinder environment
echo.
echo   This deletes StockFinder's Python environment at:
echo       %LOCALAPPDATA%\StockFinder
echo.
echo   Your portfolio, watchlist, alerts and settings are NOT touched -
echo   those live in this folder ^(data\ and config.yaml^).
echo.
choice /c YN /m "   Delete the environment and start clean"
if errorlevel 2 goto :eof
rmdir /s /q "%LOCALAPPDATA%\StockFinder"
echo.
echo   Done. Run start.bat ^(or build_exe.bat^) again.
echo.
pause
