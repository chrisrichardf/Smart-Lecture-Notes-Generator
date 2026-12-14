@echo off
REM Double-click this file (or type run.bat) to start the app. Works even when PowerShell scripts are blocked.
setlocal
cd /d "%~dp0"
set PORT=8000

REM 1) First run: create the virtual environment and install packages.
if not exist ".venv\Scripts\python.exe" (
  echo Setting up for the first time, this takes a few minutes...
  py -3 -m venv .venv 2>nul || python -m venv .venv
  if not exist ".venv\Scripts\python.exe" (
    echo.
    echo Python was not found. Install Python 3.11 or newer from https://www.python.org/downloads/
    echo and tick "Add python.exe to PATH" during setup, then run this file again.
    pause
    exit /b 1
  )
  ".venv\Scripts\python" -m pip install --upgrade pip
  ".venv\Scripts\python" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo.
    echo Installing packages failed. Check your internet connection and run this file again.
    pause
    exit /b 1
  )
)

REM 2) Already running? Just open it.
".venv\Scripts\python" -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:%PORT%/api/health', timeout=2); sys.exit(0)" 2>nul
if not errorlevel 1 (
  echo The app is already running. Opening http://edumind.localhost:%PORT%
  start "" http://edumind.localhost:%PORT%
  exit /b 0
)

REM 3) Port taken by some other program? Use 8001 instead.
".venv\Scripts\python" -c "import socket,sys; s=socket.socket(); r=s.connect_ex(('127.0.0.1',%PORT%)); sys.exit(0 if r else 1)"
if errorlevel 1 set PORT=8001

echo Starting on http://edumind.localhost:%PORT%  (close this window or press Ctrl+C to stop)
REM Open the browser only once the app answers (checks every second for up to 90 seconds).
start "" /b ".venv\Scripts\python" open_when_ready.py %PORT%
".venv\Scripts\python" -m uvicorn main:app --port %PORT%
if errorlevel 1 pause
