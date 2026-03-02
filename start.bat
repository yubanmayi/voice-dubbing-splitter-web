@echo off
setlocal
chcp 65001 >nul

set "SCRIPT_DIR=%~dp0"
pushd "%SCRIPT_DIR%"

set "PYTHON=%SCRIPT_DIR%.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
  echo Python virtual environment not found.
  echo Please run install.bat first.
  pause
  popd
  exit /b 1
)

echo Checking dependencies...
"%PYTHON%" -c "import gradio, faster_whisper, imageio_ffmpeg" >nul 2>&1
if errorlevel 1 (
  echo Missing dependencies in .venv.
  echo Please run install.bat first.
  pause
  popd
  exit /b 1
)

echo Starting web app...
set "PORT=7860"
for /f %%P in ('powershell -NoProfile -Command "$start=7860; $end=7890; for($p=$start;$p -le $end;$p++){ try { $l=[System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Any,$p); $l.Start(); $l.Stop(); Write-Output $p; break } catch {} }"') do set "PORT=%%P"
if "%PORT%"=="" set "PORT=7860"

echo Frontend URL: http://127.0.0.1:%PORT%
start "" cmd /c "timeout /t 2 >nul && start \"\" \"http://127.0.0.1:%PORT%\""

"%PYTHON%" "%SCRIPT_DIR%web_app.py" --host 0.0.0.0 --port %PORT% --no-browser

if errorlevel 1 (
  echo Web app exited with an error. Check logs above.
  pause
)

popd
endlocal
