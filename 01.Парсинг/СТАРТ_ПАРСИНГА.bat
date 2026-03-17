@echo off
:: Устанавливаем кодировку UTF-8 для отображения кириллицы
chcp 65001 >nul

:: Переходим в папку, где лежит сам файл .bat
cd /d "%~dp0"

echo ========================================================
echo   ЗАПУСК ПАРСЕРА АРХИВА
echo ========================================================

:: Проверяем наличие Python
if not exist "python_portable\python.exe" (
    echo ОШИБКА: Не нашел файл python_portable\python.exe
    echo Текущая папка: %CD%
    pause
    exit /b
)

:: Запуск основного скрипта
echo Использую портативный Python...
".\python_portable\python.exe" "archive_resume_parser.py"

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [!] Скрипт завершился с ошибкой (код %ERRORLEVEL%)
)

echo.
echo ========================================================
echo   Работа завершена. Нажмите любую клавишу...
pause
