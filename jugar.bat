@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
where py >nul 2>&1
if %errorlevel%==0 (
    py -3 terminochi.py
) else (
    python terminochi.py
)
if errorlevel 1 pause
