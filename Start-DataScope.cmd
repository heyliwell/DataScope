@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Install DataScope first. See README.md.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m datascope
if errorlevel 1 pause
