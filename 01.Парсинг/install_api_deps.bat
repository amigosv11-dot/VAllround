@echo off
chcp 65001 >nul
echo ========================================================
echo   Установка библиотек для Google Drive API и PDF
echo ========================================================

REM Используем ваш путь к pip
set PIP_PATH=Scripts\pip.exe

if not exist %PIP_PATH% (
    echo ОШИБКА: pip.exe не найден в папке Scripts!
    pause
    exit /b
)

%PIP_PATH% install pypdf google-api-python-client google-auth-httplib2 google-auth-oauthlib

echo.
echo ГОТОВО! Библиотеки установлены.
pause
