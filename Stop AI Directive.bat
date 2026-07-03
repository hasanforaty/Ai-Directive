@echo off
rem AI Directive — stop everything the app started (backend, frontend,
rem app Docker containers) and unload Ollama's models to free RAM.
rem Add --with-ollama to also stop the Ollama daemon itself.
cd /d "%~dp0"
python "scripts\stop.py" %*
echo.
pause
