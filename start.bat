@echo off
title Coconut Studio helper
cd /d "%~dp0"
set PY=engines\pyenv\Scripts\python.exe
if exist config.json (
  for /f "usebackq tokens=*" %%a in (`powershell -NoProfile -Command "(Get-Content config.json | ConvertFrom-Json).engines"`) do set ENG=%%a
)
if defined ENG set PY=%ENG%\pyenv\Scripts\python.exe
if not exist "%PY%" (
  echo The helper isn't set up yet. Right-click setup.ps1 and choose "Run with PowerShell".
  pause
  exit /b 1
)
echo Coconut Studio helper - leave this window open (minimise it). Close it to stop.
"%PY%" -I server.py %*
pause
