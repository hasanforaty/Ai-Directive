@echo off
rem AI Directive — full Windows launcher (everything, hands-off).
rem Like "AI Directive.bat" but ALSO installs/starts Docker Desktop, which
rem enables web search (bundled SearXNG) and the agent code sandbox.
rem Note: Docker Desktop's very first install may need a reboot (WSL2) and a
rem one-time license acceptance in its window — the script tells you if so;
rem just double-click this file again afterwards.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\install-windows.ps1" -WithDocker %*
echo.
pause
