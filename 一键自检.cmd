@echo off
setlocal
chcp 65001 >nul
set "PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not exist "%PY%" (
  echo Python runtime missing.
  exit /b 2
)
"%PY%" -X utf8 -B "%~dp004-工具\verify.py"
set "RC=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %RC%
