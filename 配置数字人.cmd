@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
if exist "runtime\python.exe" (
  "runtime\python.exe" -B -X utf8 configure_presenter.py
) else (
  ".venv\Scripts\python.exe" -B -X utf8 configure_presenter.py
)
pause
