@echo off
title Coconut Studio setup
set "CS_URL=https://github.com/__REPO__/releases/latest/download/coconut-studio.zip"
if defined COCONUT_TEST_URL set "CS_URL=%COCONUT_TEST_URL%"
set "CS_DIR=%TEMP%\coconut-studio-setup"
if exist "%CS_DIR%" rmdir /s /q "%CS_DIR%"
mkdir "%CS_DIR%"
echo Getting the newest Coconut Studio...
curl.exe -fsSL --retry 5 -o "%CS_DIR%\p.zip" "%CS_URL%" || goto bad
powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -LiteralPath $env:CS_DIR\p.zip -DestinationPath $env:CS_DIR\p -Force" || goto bad
powershell -NoProfile -ExecutionPolicy Bypass -File "%CS_DIR%\p\setup.ps1" %* || goto bad
rmdir /s /q "%CS_DIR%"
if not defined COCONUT_TEST_URL pause
exit /b 0
:bad
echo.
echo   It didn't finish. Open this file again: it goes on where it stopped.
echo   If it stops at the same place twice, send a picture of this window.
if not defined COCONUT_TEST_URL pause
exit /b 1
