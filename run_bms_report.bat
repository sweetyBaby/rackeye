@echo off
setlocal
REM One-click Windows launcher
cd /d "%~dp0"
python run_bms_report.py
echo.
echo Done. Press any key to exit...
pause >nul
