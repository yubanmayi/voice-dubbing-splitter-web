@echo off
setlocal
chcp 65001 >nul

set "SCRIPT_DIR=%~dp0"
pushd "%SCRIPT_DIR%"

echo [1/3] Creating virtual environment...
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  if errorlevel 1 (
    echo Failed to create .venv. Make sure Python is installed.
    pause
    popd
    exit /b 1
  )
) else (
  echo .venv already exists.
)

set "PYTHON=%SCRIPT_DIR%.venv\Scripts\python.exe"
echo [2/3] Upgrading pip...
"%PYTHON%" -m pip install --upgrade pip

echo [3/3] Installing dependencies...
"%PYTHON%" -m pip install -r "%SCRIPT_DIR%requirements.txt"
if errorlevel 1 (
  echo Dependency installation failed.
  pause
  popd
  exit /b 1
)

echo Install completed. Now run start.bat to open frontend.
pause
popd
endlocal
