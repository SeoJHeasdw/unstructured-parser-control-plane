@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
if not exist "%~dp0backend\.venv\Scripts\python.exe" (
  echo [error] Not set up yet. Run setup.cmd first.
  popd
  if "%~1"=="" pause
  exit /b 1
)
if "%~1"=="" (
  "%~dp0backend\.venv\Scripts\python.exe" "%~dp0scripts\console.py" gov-reset --help
  popd
  pause
  exit /b 1
)
"%~dp0backend\.venv\Scripts\python.exe" "%~dp0scripts\console.py" gov-reset %*
set "RESULT=%errorlevel%"
popd
exit /b %RESULT%
