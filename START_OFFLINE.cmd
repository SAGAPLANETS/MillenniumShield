@echo off
setlocal
cd /d "%~dp0"
py -3.12 -c "import sys,sqlite3; assert sys.version_info[:2]==(3,12); assert sqlite3.sqlite_version_info >= (3,37,0); print('Python:',sys.version);print('SQLite:',sqlite3.sqlite_version)" >nul 2>&1
if errorlevel 1 (
  echo Python 3.12 with SQLite STRICT support is required. No download or installation is performed.
  echo Install an approved local Python 3.12 runtime, then reopen this launcher.
  pause
  exit /b 2
)
echo Offline workbench: http://127.0.0.1:8766
echo Press Ctrl+C to stop. Market collection, account access and notifications are disabled.
py -3.12 -m development.assembly.app --port 8766
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" echo Startup or runtime failed. Port 8766 may be occupied. See message above.
pause
exit /b %RESULT%
