@echo off
setlocal
cd /d "%~dp0"
if "%~1"=="" (
  py -3.12 -m development.assembly.win01_recovery
) else (
  py -3.12 -m development.assembly.win01_recovery --live-database "%~1"
)
set "RESULT=%ERRORLEVEL%"
echo Zero-GET audit exit code: %RESULT%.
echo The report includes the real exception stack and one evidence ZIP.
echo AUTH_EXHAUSTED: no market requests are authorized by this entry.
pause
exit /b %RESULT%
