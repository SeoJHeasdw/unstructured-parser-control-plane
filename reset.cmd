@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem Unstructured Data Console - delete processed documents, results, review requests and agent history (Windows).
rem Keeps the installation, .env, model connection settings and the original document folders.
rem All logic lives in scripts\console.py. This file only runs it with backend\.venv.
pushd "%~dp0" || exit /b 1
if /i "%~1"=="--help" goto :help
if /i "%~1"=="-h" goto :help
if not exist "%~dp0backend\.venv\Scripts\python.exe" (
  echo [error] Not set up yet. Run setup.cmd first.
  popd
  if "%~1"=="" pause
  exit /b 1
)
"%~dp0backend\.venv\Scripts\python.exe" "%~dp0scripts\console.py" reset %*
set "RESULT=%errorlevel%"
popd
if "%~1"=="" pause
exit /b %RESULT%

:help
echo Usage: reset.cmd [--yes]
echo   Deletes the console data in runtime\ (or DOCOPS_RUNTIME_DIR): documents, uploaded copies,
echo   parse results, review requests, agent call history and chunking runs.
echo   Keeps the installation, .env, model connection settings (runtime\settings)
echo   and the files in your original document folders.
echo   It lists what will be deleted and asks you to type yes.
echo   --yes  delete without asking
echo Close the console (Ctrl+C in its window) and OpenCode first.
popd
exit /b 0
