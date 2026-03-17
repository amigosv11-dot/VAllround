@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ========================================================
echo   Установка pypdf в портативный Python
echo ========================================================

if not exist "Scripts\pip.exe" (
    echo ОШИБКА: pip.exe не найден в папке %CD%\Scripts
    echo Убедитесь, что вы распаковали Python правильно.
    pause
    exit /b
)

echo Устанавливаю pypdf...
"Scripts\pip.exe" install pypdf google-api-python-client google-auth-oauthlib
echo.
echo ГОТОВО! Теперь можно запускать парсер.
pause
