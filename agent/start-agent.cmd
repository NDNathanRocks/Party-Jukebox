@echo off
rem Party Jukebox home agent. Double-click to run, or let install-startup.ps1 run it at login.
rem Restarts itself if it ever exits.
title Party Jukebox agent
cd /d "%~dp0"
set PY=%~dp0..\.venv\Scripts\python.exe
if not exist "%PY%" (
  echo First run: setting up Python environment...
  powershell -ExecutionPolicy Bypass -File "%~dp0setup.ps1"
)
:loop
"%PY%" -m jukebox_agent %*
echo Agent stopped. Restarting in 5 seconds... (close this window to stop it)
timeout /t 5 /nobreak >nul
goto loop
