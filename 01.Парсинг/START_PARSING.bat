@echo off
setlocal
cd /d "%~dp0"

echo ========================================================
echo   ARCHIVE PARSER STARTUP
echo ========================================================

set PY_EXE=python_portable\python.exe
set SCRIPT=archive_resume_parser.py

if not exist "%PY_EXE%" (
    echo ERROR: Cannot find %PY_EXE%
    echo Current folder is: %CD%
    pause
    exit /b
)

if not exist "%SCRIPT%" (
    echo ERROR: Cannot find script: %SCRIPT%
    pause
    exit /b
)

echo Starting python...
"%PY_EXE%" "%SCRIPT%"

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [!] Completed with error code: %ERRORLEVEL%
)

echo.
echo ========================================================
echo   Done.
pause
