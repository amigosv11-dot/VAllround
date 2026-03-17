@echo off
chcp 65001 >nul
title Легкий парсер РД (Автономный)

if not exist "python_portable\python.exe" (
    echo ОШИБКА: Портативный Python не найден! 
    echo Сначала запустите build_env.bat на ПК с интернетом.
    pause
    exit /b
)

echo Запуск парсера...
python_portable\python.exe pdf_scanner.py
pause