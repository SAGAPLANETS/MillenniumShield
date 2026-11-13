@echo off
setlocal
chcp 65001 >nul
rem AEGIS_HOME resolves from H:\MillenniumShield\data\workspaces\w6\<version>.
py -3.12 -B "%~dp0w6_status.py" --home "%~dp0..\..\..\.."
set "RC=%errorlevel%"
echo.
if not "%RC%"=="0" echo W6 status snapshot did not complete. No market or account action taken.
pause
exit /b %RC%
