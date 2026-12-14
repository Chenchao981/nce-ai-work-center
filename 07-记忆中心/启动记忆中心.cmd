@echo off
setlocal
chcp 65001 >nul
set "PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\pythonw.exe"
if not exist "%PY%" (
 echo Python runtime is missing.
 pause
 exit /b 2
)
start "" "%PY%" -B -X utf8 "%~dp0serve.py"
