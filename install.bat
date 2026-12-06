@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title LocalCut AI - Install

echo ============================================
echo   LocalCut AI - installation
echo ============================================
echo.

set "PYTHON="
where py >nul 2>nul
if %errorlevel%==0 (
  py -3.13 -c "import sys" >nul 2>nul && set "PYTHON=py -3.13"
  if not defined PYTHON py -3.12 -c "import sys" >nul 2>nul && set "PYTHON=py -3.12"
  if not defined PYTHON py -3.11 -c "import sys" >nul 2>nul && set "PYTHON=py -3.11"
)
if not defined PYTHON (
  python -c "import sys" >nul 2>nul && set "PYTHON=python"
)
if not defined PYTHON (
  echo [ERROR] Python 3.11-3.13 was not found.
  echo Install Python from https://www.python.org/downloads/ and enable "Add to PATH".
  pause
  exit /b 1
)

echo Using: %PYTHON%
if not exist "backend\.venv\Scripts\python.exe" (
  echo Creating virtual environment...
  %PYTHON% -m venv "backend\.venv"
  if errorlevel 1 goto :error
)

set "VENVPY=%CD%\backend\.venv\Scripts\python.exe"
echo Installing Python dependencies (may take a few minutes)...
"%VENVPY%" -m pip install --upgrade pip wheel
if errorlevel 1 goto :error
"%VENVPY%" -m pip install -r "backend\requirements.txt"
if errorlevel 1 goto :error

where nvidia-smi >nul 2>nul
if not errorlevel 1 (
  echo Installing CUDA runtime libraries for GPU transcription...
  "%VENVPY%" -m pip install -r "backend\requirements-gpu.txt"
)

echo Checking FFmpeg...
"%VENVPY%" -c "import sys; sys.path.insert(0, 'backend'); from app.services.ffmpeg_utils import find_ffmpeg; p=find_ffmpeg(); print('FFmpeg binary:', p); sys.exit(0 if p else 1)"
if errorlevel 1 (
  echo [ERROR] No FFmpeg binary found. Reinstall dependencies and run install.bat again.
  goto :error
)

where npm >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Node.js / npm not found. Install Node.js 20+ from https://nodejs.org/
  pause
  exit /b 1
)

echo Installing frontend dependencies...
pushd frontend
call npm install
if errorlevel 1 (
  popd
  goto :error
)
echo Building frontend...
call npm run build
if errorlevel 1 (
  popd
  goto :error
)
popd

echo.
echo ============================================
echo   AI runtime setup (Ollama + Whisper)
echo   First run downloads about 2 GB.
echo ============================================
if /I "%LOCALCUT_SKIP_AI%"=="1" (
  echo Skipped: LOCALCUT_SKIP_AI=1
  goto :after_ai
)

powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\setup_ollama.ps1"
if errorlevel 1 (
  echo.
  echo [WARN] Ollama could not be set up automatically.
  echo        The app will work with heuristic analysis.
  echo        Details: data\logs\setup-ollama.log
)

echo Preparing Whisper model (small)...
"%VENVPY%" "scripts\predownload_whisper.py" small
if errorlevel 1 (
  echo [WARN] Whisper pre-download failed; it will download on first use.
)

:after_ai
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\create_shortcut.ps1"
if errorlevel 1 echo [WARN] Could not create the desktop shortcut.

echo.
echo ============================================
echo   Installation finished. Starting LocalCut AI...
echo ============================================
call "start.bat"
exit /b 0

:error
echo.
echo [ERROR] Installation failed. See messages above.
pause
exit /b 1
