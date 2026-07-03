@echo off
rem AI Directive — Windows launcher.
rem Double-click to check/install prerequisites and start the app.
rem (Right-click -> "Run as administrator" also works; the script only asks
rem for elevation when something actually needs installing.)
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\install-windows.ps1" %*
echo.
pause
