@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" scripts\local.py %*
if errorlevel 1 goto failed
exit /b 0
:failed
echo Local startup failed.
pause
exit /b 1
