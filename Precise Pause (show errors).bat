@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Precise Pause is not installed here yet - run PrecisePause-Setup.bat first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" precise_pause.py
pause
