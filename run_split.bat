@echo off
setlocal
chcp 65001 >nul

if "%~1"=="" (
  echo Usage:
  echo   Drag an audio file onto this .bat
  echo   or run: run_split.bat "D:\path\audio.mp3"
  pause
  exit /b 1
)

set "INPUT=%~1"
set "SCRIPT_DIR=%~dp0"
set "PYTHON=python"

if exist "%SCRIPT_DIR%.venv\Scripts\python.exe" (
  set "PYTHON=%SCRIPT_DIR%.venv\Scripts\python.exe"
)

%PYTHON% "%SCRIPT_DIR%split_voice.py" --input "%INPUT%" --model medium --language zh --format wav
if errorlevel 1 (
  echo.
  echo Split failed. Check errors above.
) else (
  echo.
  echo Split finished.
)
pause
