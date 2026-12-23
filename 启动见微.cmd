@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
title Jianwei AI
if exist "runtime\python.exe" (
  "runtime\python.exe" -B -X utf8 launch.py
) else (
  if not exist ".venv\Scripts\python.exe" (
    py -3 -m venv .venv || goto failed
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto failed
  )
  ".venv\Scripts\python.exe" -B -X utf8 launch.py
)
if errorlevel 1 goto failed
exit /b 0
:failed
echo Cannot start Jianwei. Check the error message above.
pause
exit /b 1

