@echo off
chcp 65001 >nul
echo ========================================================
echo    Сборка автономной среды Python 3.11 (Требует интернет)
echo ========================================================
if exist python_portable (
    echo Папка python_portable уже существует. Очистите ее для пересборки.
    goto :install_deps
)

echo [1/4] Скачивание портативного Python 3.11.8...
curl -o python.zip https://www.python.org/ftp/python/3.11.8/python-3.11.8-embed-amd64.zip
mkdir python_portable
tar -xf python.zip -C python_portable
del python.zip

echo [2/4] Настройка pip...
curl -o get-pip.py https://bootstrap.pypa.io/get-pip.py
powershell -Command "(Get-Content python_portable\python311._pth) -replace '#import site', 'import site' | Set-Content python_portable\python311._pth"
python_portable\python.exe get-pip.py
del get-pip.py

:install_deps
echo [3/4] Установка зависимостей из requirements.txt...
if exist requirements.txt (
    python_portable\python.exe -m pip install -r requirements.txt
) else (
    echo Файл requirements.txt не найден, пропускаем установку пакетов.
)

echo ========================================================
echo ГОТОВО! Теперь папку можно переносить на ПК без интернета.
echo ========================================================
pause