@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title LocalCut AI - Stop

if exist "data\server.pid" (
  set /p PID=<data\server.pid
  echo Stopping server process %PID%...
  taskkill /PID %PID% /T /F >nul 2>nul
  del "data\server.pid" >nul 2>nul
)

for /f "tokens=5" %%p in ('netstat -ano ^| findstr :8765 ^| findstr LISTENING') do (
  taskkill /PID %%p /T /F >nul 2>nul
)

if exist "data\ollama.pid" (
  set /p OLLAMA_PID=<data\ollama.pid
  echo Stopping Ollama process %OLLAMA_PID%...
  taskkill /PID %OLLAMA_PID% /T /F >nul 2>nul
  del "data\ollama.pid" >nul 2>nul
)

echo LocalCut AI stopped.
timeout /t 2 >nul
exit /b 0
