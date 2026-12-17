@echo off
rem Double-click this file to run the GhostBug demo.
cd /d "%~dp0"
title GhostBug demo

if not exist ".venv\Scripts\python.exe" (
    echo First run: setting up Python environment, this takes a minute...
    py -3 -m venv .venv || (echo Python 3 is not installed. Get it from https://www.python.org/downloads/ & pause & exit /b 1)
    ".venv\Scripts\python.exe" -m pip install --quiet -e ".[dev]" || (echo Installing packages failed. & pause & exit /b 1)
)

".venv\Scripts\python.exe" -m examples.demo %*
pause
