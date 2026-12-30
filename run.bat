@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo First-time setup: creating the Python environment...
  python -m venv .venv
  if not exist .venv\Scripts\python.exe (
    echo.
    echo Python was not found. Install Python 3.11 or newer from python.org and tick "Add to PATH".
    pause
    exit /b 1
  )
)
rem Install packages the first time, and again whenever requirements.txt changes
fc /b requirements.txt .venv\requirements.installed >nul 2>&1
if errorlevel 1 (
  echo Installing or updating packages... this can take a few minutes.
  .venv\Scripts\python -m pip install -r requirements.txt && copy /y requirements.txt .venv\requirements.installed >nul
  if errorlevel 1 (
    echo.
    echo Setup failed. Check your internet connection, then run this file again.
    pause
    exit /b 1
  )
)
if not exist .env copy .env.example .env
.venv\Scripts\python -m streamlit run app.py
pause
