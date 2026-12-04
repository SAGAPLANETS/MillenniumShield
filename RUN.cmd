@echo off
setlocal
cd /d "%~dp0"
set "MS_PYTHON=%USERPROFILE%\.vfox\sdks\python\python.exe"
if not exist "%MS_PYTHON%" (
  set "MS_PYTHON="
  for /f "delims=" %%P in ('where python.exe 2^>nul') do if not defined MS_PYTHON set "MS_PYTHON=%%P"
)
if not defined MS_PYTHON (
  echo Local Python was not found.
  pause
  exit /b 2
)
"%MS_PYTHON%" -B -X utf8 -m development.assembly.integrated_rest_run %*
set "MS_EXIT=%ERRORLEVEL%"
exit /b %MS_EXIT%
