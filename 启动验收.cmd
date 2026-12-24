@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
title Jianwei - offline test 8766
if exist "runtime\python.exe" (
  "runtime\python.exe" -B -X utf8 preview.py
) else (
  ".venv\Scripts\python.exe" -B -X utf8 preview.py
)
if errorlevel 1 pause
