@echo off
setlocal
chcp 65001 >nul
if not exist "%~dp0memory.db" (
 echo SQLite database missing
 pause
 exit /b 2
)
"D:\ProgramData\anaconda3\Library\bin\sqlite3.exe" -readonly -header -column "%~dp0memory.db" -cmd "SELECT id, layer, scope, title, status, version FROM active ORDER BY id DESC;"
