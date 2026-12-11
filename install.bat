@echo off
rem Sets up the project in its own .venv folder. Nothing is installed globally.
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1

echo [1/4] Python environment
if not exist ".venv\Scripts\python.exe" (
    py -3.12 -m venv .venv || goto no_python
)
".venv\Scripts\python" -m pip install --quiet --disable-pip-version-check -r requirements.txt || goto failed

echo [2/4] Map data and analysis
for /f "delims=" %%f in ('.venv\Scripts\python scripts\config_value.py paths.geopackage') do set "GPKG=%%f"
if not exist "%GPKG%" (
    ".venv\Scripts\python" src\nablus_ev\prep.py || goto failed
    ".venv\Scripts\python" src\nablus_ev\mcda.py || goto failed
)

echo [3/4] Language models (Ollama)
where ollama >nul 2>&1 || goto no_ollama
for /f "delims=" %%m in ('.venv\Scripts\python scripts\config_value.py llm.default_model rag.embedding_model') do (
    ollama show %%m >nul 2>&1 || ollama pull %%m || goto no_ollama
)

echo [4/4] Search index of the regulations
for /f "delims=" %%f in ('.venv\Scripts\python scripts\config_value.py paths.rag_vectors') do set "VECTORS=%%f"
if not exist "%VECTORS%" (
    ".venv\Scripts\python" scripts\build_index.py || goto failed
)

echo.
echo Done. Start the app with run.bat
pause
exit /b 0

:no_python
echo.
echo Python 3.12 was not found. Install it from https://www.python.org/downloads/ and run install.bat again.
pause
exit /b 1

:no_ollama
echo.
echo Ollama is not ready. The map and tables will work, but the assistant will not.
echo Install it from https://ollama.com/download, start it, and run install.bat again.
pause
exit /b 1

:failed
echo.
echo Something went wrong. Read the message above, then run install.bat again.
pause
exit /b 1
