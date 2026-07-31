@echo off
REM One-command launcher for the Research Agent on Windows.
REM See backend/run.py for details.

cd /d "%~dp0.."
if exist ".venv\Scripts\python.exe" (
    .venv\Scripts\python.exe backend\run.py %*
) else (
    python backend\run.py %*
)
