@echo off
chcp 65001 >nul
title Автономный скрипт

if not exist "python_portable\python.exe" (
    echo ОШИБКА: Портативный Python не найден! 
    echo Пожалуйста, скопируйте папку python_portable с рабочего ПК.
    pause
    exit /b
)

echo Запуск скрипта...
:: Замените main.py на имя вашего реального скрипта
python_portable\python.exe main.py
pause