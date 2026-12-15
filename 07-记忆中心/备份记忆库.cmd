@echo off
setlocal
chcp 65001 >nul
"%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -B -X utf8 "%~dp0pair_backup.py" backup
set "RC=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %RC%
