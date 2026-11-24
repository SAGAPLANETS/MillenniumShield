@echo off
setlocal
cd /d "%~dp0"
py -3.12 -c "import sys,sqlite3; assert sys.version_info[:2]==(3,12); assert sqlite3.sqlite_version_info >= (3,37,0)"
if errorlevel 1 exit /b 2
if /I "%~1"=="collect" goto collect
if not "%~1"=="" goto usage
rem Default: DNS / TCP / verified TLS ONLY. No market GET, no policy changes.
py -3.12 -m development.assembly.real_data_ignition --precheck-only
exit /b %ERRORLEVEL%
:collect
if "%~2"=="" goto usage
rem Only a separately approved new batch record may be supplied here.
py -3.12 -m development.assembly.real_data_ignition --authorize-6-gets --approval-record "%~2"
exit /b %ERRORLEVEL%
:usage
echo Precheck: RUN_OKX_ONCE.cmd
echo After a NEW explicit 6-GET approval: RUN_OKX_ONCE.cmd collect APPROVED_RECORD
echo No requests have been authorized by this launcher itself.
exit /b 2
