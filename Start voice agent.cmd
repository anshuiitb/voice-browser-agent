@echo off
rem Double-click this to start the voice agent without a terminal.
cd /d "%~dp0"
if not exist .venv\Scripts\pythonw.exe uv sync
start "" .venv\Scripts\pythonw.exe main.py %*
