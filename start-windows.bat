@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  py -3.11 -m venv .venv
  if errorlevel 1 (
    python -m venv .venv
    if errorlevel 1 goto fail
  )
)
.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
if errorlevel 1 goto fail
start "" /b powershell.exe -NoProfile -Command "for ($i=0; $i -lt 45; $i++) { try { if ((Invoke-RestMethod 'http://127.0.0.1:8000/api/health' -TimeoutSec 1).status -eq 'ok') { Start-Process 'http://127.0.0.1:8000/'; exit } } catch {}; Start-Sleep -Milliseconds 500 }"
.venv\Scripts\python.exe -m backend.app
if not errorlevel 1 exit /b 0
:fail
echo MediaForge could not start. Check the error above.
pause
exit /b 1
