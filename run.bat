@echo off
rem Opens the app in the browser. Close this window to stop it.
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv\Scripts\streamlit.exe" (
    echo Run install.bat first.
    pause
    exit /b 1
)
".venv\Scripts\streamlit" run app.py
pause
