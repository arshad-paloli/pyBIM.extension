@echo off
rem ---------------------------------------------------------------------
rem  Detail Tracer - engine setup
rem  Creates an isolated Python virtual environment and installs
rem  numpy, opencv-contrib-python and pymupdf into it.
rem
rem  usage: setup_engine.bat "<path to python.exe or empty>" "<venv folder>"
rem ---------------------------------------------------------------------
setlocal
set "BASEPY=%~1"
set "VENV=%~2"
if "%VENV%"=="" set "VENV=%APPDATA%\DetailTracer\venv"

set "PYCMD="
if defined BASEPY set PYCMD="%BASEPY%"
if not defined PYCMD (
  where py >nul 2>nul && set "PYCMD=py -3"
)
if not defined PYCMD set "PYCMD=python"

echo.
echo Using Python launcher: %PYCMD%
%PYCMD% --version
if errorlevel 1 (
  echo.
  echo Python 3 was not found. Install Python 3.10 - 3.12 from python.org
  echo ^(tick "Add python.exe to PATH"^), then run Setup Engine again.
  goto :fail
)

echo.
echo Creating virtual environment in "%VENV%" ...
%PYCMD% -m venv "%VENV%"
if errorlevel 1 goto :fail

echo.
echo Installing packages ^(this downloads about 150 MB^) ...
"%VENV%\Scripts\python.exe" -m pip install --upgrade pip
"%VENV%\Scripts\python.exe" -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 goto :fail

echo.
echo ===================================================
echo   Detail Tracer engine installed successfully.
echo   You can close this window and use "Trace to Detail".
echo ===================================================
pause
exit /b 0

:fail
echo.
echo ***  Setup FAILED - see messages above.  ***
pause
exit /b 1
