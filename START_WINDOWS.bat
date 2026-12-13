@echo off
setlocal
title Pocket Analyzer AI PRO V7 - AUTO PILOT DEMO
cd /d "%~dp0"
echo ==========================================
echo   POCKET ANALYZER AI PRO V7 - AUTO PILOT DEMO
echo ==========================================
where py >nul 2>nul
if errorlevel 1 (
  echo Python 3 launcher not found. Install Python 3.10+ and enable Add Python to PATH.
  pause
  exit /b 1
)
echo Installing requirements...
py -3 -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 (
  echo Could not install packages. Check internet and retry.
  pause
  exit /b 1
)
echo Starting server. Keep this window open.
echo Open http://127.0.0.1:5000
start "" http://127.0.0.1:5000
py -3 "%~dp0app.py"
echo.
echo Server stopped or failed. Read the error above.
pause
endlocal
