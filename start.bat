@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title LocalCut AI

set "URL=http://127.0.0.1:8765"

if not exist "backend\.venv\Scripts\python.exe" (
  echo Run install.bat first.
  pause
  exit /b 1
)

if not exist "frontend\dist\index.html" (
  echo Frontend is not built. Building now...
  pushd frontend
  call npm install
  call npm run build
  popd
  if not exist "frontend\dist\index.html" (
    echo Failed to build frontend.
    pause
    exit /b 1
  )
)

echo Starting local AI runtime...
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\start_ollama.ps1"

if exist "data\server.pid" (
  set /p PID=<data\server.pid
  tasklist /FI "PID eq %PID%" 2>nul | find "%PID%" >nul
  if not errorlevel 1 (
    echo Server is already running.
    start "" "%URL%"
    exit /b 0
  )
  del "data\server.pid" >nul 2>nul
)

if not exist "data\logs" mkdir "data\logs"
echo Starting local server...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$root = '%CD%'; $p = Start-Process -FilePath (Join-Path $root 'backend\.venv\Scripts\python.exe') -ArgumentList 'run.py' -WorkingDirectory (Join-Path $root 'backend') -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $root 'data\logs\server.out.log') -RedirectStandardError (Join-Path $root 'data\logs\server.err.log'); Set-Content -Path (Join-Path $root 'data\server.pid') -Value $p.Id -Encoding ascii"

echo Waiting for the server to become ready...
powershell -NoProfile -ExecutionPolicy Bypass -Command "for($i=0;$i -lt 120;$i++){ try { $r = Invoke-WebRequest -UseBasicParsing -Uri '%URL%/api/health' -TimeoutSec 2; if($r.StatusCode -eq 200){ exit 0 } } catch {} Start-Sleep -Milliseconds 500 }; exit 1"
if errorlevel 1 (
  echo.
  echo [ERROR] Server did not start. Log output:
  if exist "data\logs\server.err.log" type "data\logs\server.err.log"
  pause
  exit /b 1
)

echo Ready: %URL%
start "" "%URL%"
exit /b 0
