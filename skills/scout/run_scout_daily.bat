@echo off
set "PYTHON_EXE=c:\Users\Владимир\Desktop\VAllround_Labs\.venv\Scripts\python.exe"
set "SCRIPT_PATH=c:\Users\Владимир\Desktop\VAllround_Labs\skills\scout\money_scout.py"

:loop
rem Проверяем время (формат HH:MM)
for /f "tokens=1,2 delims=: " %%a in ("%time%") do (
    set "hour=%%a"
    set "minute=%%b"
)

rem Если сейчас 20:00 или 20:01
if "%hour%"=="20" (
    if "%minute%"=="00" (
        echo [%date% %time%] Running daily scout sync...
        "%PYTHON_EXE%" "%SCRIPT_PATH%"
        rem Ждем 65 секунд, чтобы не запустить повторно в ту же минуту
        timeout /t 65 /nobreak
    )
)

rem Ждем 30 секунд перед следующей проверкой
timeout /t 30 /nobreak
goto loop
