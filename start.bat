@echo off
rem Starts Ollama, the pipeline and the interface, skipping whatever already runs.
rem To stop: close the "Document pipeline" and "Document interface" windows.
setlocal
cd /d "%~dp0"
set "URL=http://localhost:8501"

where uv >nul 2>nul || set "PATH=%~dp0..\uv\bin;%PATH%"
where uv >nul 2>nul || (
    echo uv was not found. See the Setup section in README.md.
    pause
    exit /b 1
)

call :responds http://localhost:11434/api/version
if errorlevel 1 (
    where ollama >nul 2>nul || set "PATH=%~dp0..\ollama;%PATH%"
    echo Starting Ollama...
    start "Ollama" /min ollama serve
)

call :running document_extractor.pipeline
if errorlevel 1 (
    echo Starting the pipeline...
    start "Document pipeline" /min cmd /k uv run python -m document_extractor.pipeline
) else echo The pipeline is already running.

call :responds %URL%/_stcore/health
if errorlevel 1 (
    echo Starting the interface...
    rem Headless skips Streamlit's question about an email address.
    start "Document interface" /min cmd /k uv run streamlit run src/document_extractor/app.py --server.port 8501 --server.headless true
) else echo The interface is already running.

for /l %%i in (1,1,60) do (
    call :responds %URL%/_stcore/health
    if not errorlevel 1 goto ready
    ping -n 2 127.0.0.1 >nul
)
echo The interface did not start. Look at the "Document interface" window for the reason.
pause
exit /b 1

:ready
start "" %URL%
exit /b 0

:responds
curl.exe -sf -m 2 -o nul %1
exit /b %errorlevel%

:running
powershell -NoProfile -Command "if (Get-CimInstance Win32_Process -Filter \"Name like 'python%%'\" | Where-Object CommandLine -like '*%1*') { exit 0 } else { exit 1 }"
exit /b %errorlevel%
