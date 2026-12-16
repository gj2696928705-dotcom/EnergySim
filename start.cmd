@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto setup
if not exist "web\dist\index.html" goto setup
echo EnergySim  http://127.0.0.1:8765/  ^(Ctrl+C to stop^)
".venv\Scripts\python.exe" -m uvicorn backend.api:app --host 127.0.0.1 --port 8765
exit /b %errorlevel%
:setup
echo Missing Python environment or web bundle. See README.md for setup.
exit /b 1
