@echo off
chcp 65001 >nul
echo ========================================================
echo      Сборка портативного Python (нужен интернет)
echo ========================================================
if exist python_portable (
    echo Папка python_portable уже существует.
    goto :done
)

echo [1/4] Скачивание портативного Python...
curl -o python.zip https://www.python.org/ftp/python/3.11.8/python-3.11.8-embed-amd64.zip
mkdir python_portable
tar -xf python.zip -C python_portable
del python.zip

echo [2/4] Загрузка установщика pip...
curl -o get-pip.py https://bootstrap.pypa.io/get-pip.py

echo [3/4] Разблокировка pip в конфигурации...
powershell -Command "(Get-Content python_portable\python311._pth) -replace '#import site', 'import site' | Set-Content python_portable\python311._pth"

echo [4/4] Установка pip...
python_portable\python.exe get-pip.py
del get-pip.py

:done
echo ========================================================
echo ГОТОВО! Базовый Python установлен. 
echo Теперь запустите install_deps.bat для установки библиотек.
echo ========================================================
pause