@echo off
setlocal
title J.A.R.V.I.S. Setup
color 0E
cd /d "%~dp0files"
echo.
echo   =============================================
echo      J.A.R.V.I.S.  SETUP
echo      Sit back, sir. I will handle everything.
echo   =============================================
echo.

REM ---------- 1. Use Python 3.12 (installs it if missing) ----------
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if exist "%PY%" goto havepy
for /f "delims=" %%i in ('py -3.12 -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%i"
if exist "%PY%" goto havepy

echo [1/4] Installing Python 3.12 for you (one time only)...
winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements >nul 2>&1
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if exist "%PY%" goto havepy
echo       Trying direct download instead...
curl -L -s -o "%TEMP%\python-setup.exe" https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe
if exist "%TEMP%\python-setup.exe" (
  "%TEMP%\python-setup.exe" /quiet InstallAllUsers=0 PrependPath=0 Include_tcltk=1 Include_pip=1 Include_launcher=0
  del "%TEMP%\python-setup.exe" >nul 2>&1
)
if exist "%PY%" goto havepy
echo.
echo   Could not install Python automatically. Check the internet,
echo   or install Python 3.12 from python.org, then run this again.
pause
exit /b 1

:havepy
echo [1/4] Python ready.

REM ---------- 2. Install Jarvis's parts (one at a time so one failure can't block the rest) ----------
echo [2/4] Installing Jarvis's voice, brain and tools...
"%PY%" -m pip install --quiet --disable-pip-version-check --upgrade pip
"%PY%" -m pip install --quiet --disable-pip-version-check pyinstaller pillow numpy pywin32 pyttsx3
if errorlevel 1 (
  echo.
  echo   The main parts failed to install. Check the internet and run this again.
  pause
  exit /b 1
)
for %%M in (anthropic fal-client edge-tts miniaudio psutil qrcode imageio-ffmpeg SpeechRecognition pyaudio pyautogui) do (
  "%PY%" -m pip install --quiet --disable-pip-version-check %%M >nul 2>&1 || echo       Note: %%M did not install, that feature will be off.
)

REM ---------- 3. Build the app ----------
echo [3/4] Building Jarvis.exe (1-3 minutes)...
taskkill /IM Jarvis.exe >nul 2>&1
timeout /t 2 /nobreak >nul
"%PY%" "%~dp0files\build_exe.py" "%TEMP%\jarvis_dist" "%TEMP%\jarvis_build"

REM ---------- 4. Put it on the Desktop ----------
echo [4/4] Installing Jarvis.exe...
set "DESK=%USERPROFILE%\Desktop"
if not exist "%DESK%" set "DESK=%USERPROFILE%\OneDrive\Desktop"
if not exist "%TEMP%\jarvis_dist\Jarvis.exe" goto failed
copy /y "%TEMP%\jarvis_dist\Jarvis.exe" "%DESK%\Jarvis.exe" >nul
if errorlevel 1 goto failed
rmdir /s /q "%TEMP%\jarvis_dist" >nul 2>&1
rmdir /s /q "%TEMP%\jarvis_build" >nul 2>&1
echo.
echo   =============================================
echo      SUCCESS!  Jarvis.exe is on your Desktop.
echo      You can delete this setup folder now.
echo   =============================================
start "" "%DESK%\Jarvis.exe"
echo.
if /i "%~1"=="auto" exit /b 0
pause
exit /b 0

:failed
echo.
echo   Something went wrong. Take a screenshot of this window
echo   and send it to Claude.
pause
exit /b 1
