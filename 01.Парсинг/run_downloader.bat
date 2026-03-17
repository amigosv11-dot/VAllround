@echo off
chcp 65001 >nul
title Архивный Загрузчик (Автономный)

if not exist "python_portable\python.exe" (
    echo ОШИБКА: Портативный Python не найден! 
    echo Сначала запустите build_env.bat на ПК с интернетом.
    pause
    exit /b
)

echo Запуск загрузчика...
python_portable\python.exe FINAL_ARCHIVE_PARSER.py
pause