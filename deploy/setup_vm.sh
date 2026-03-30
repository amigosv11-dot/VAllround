#!/bin/bash
# ============================================
# VAllround v3 — Скрипт начальной настройки ВМ
# Запускать от root: sudo bash setup_vm.sh <role>
# Роли: orchestrator | worker | gateway
# ============================================

set -e

ROLE="${1:-worker}"
APP_DIR="/home/vallround/VAllround"
VENV_DIR="$APP_DIR/.venv"

echo "=========================================="
echo "  VAllround v3 — Установка ($ROLE)"
echo "=========================================="

# 1. Обновление системы
echo "[1/6] Обновление системы..."
apt-get update -qq && apt-get upgrade -y -qq

# 2. Установка зависимостей
echo "[2/6] Установка пакетов..."
apt-get install -y -qq python3 python3-venv python3-pip git curl wget

# 3. Создание пользователя (если нет)
if ! id -u vallround &>/dev/null; then
    echo "[3/6] Создание пользователя vallround..."
    useradd -m -s /bin/bash vallround
else
    echo "[3/6] Пользователь vallround уже существует"
fi

# 4. Виртуальное окружение
echo "[4/6] Создание venv..."
sudo -u vallround python3 -m venv "$VENV_DIR"
sudo -u vallround "$VENV_DIR/bin/pip" install -q -r "$APP_DIR/requirements.txt"

# 5. Установка systemd-сервисов
echo "[5/6] Установка systemd-сервисов..."
if [ "$ROLE" = "orchestrator" ]; then
    cp "$APP_DIR/deploy/systemd/vallround-bot.service" /etc/systemd/system/
    cp "$APP_DIR/deploy/systemd/vallround-api.service" /etc/systemd/system/
    systemctl daemon-reload
    systemctl enable --now vallround-bot vallround-api
    echo "  ✅ Запущены: vallround-bot, vallround-api"
elif [ "$ROLE" = "worker" ] || [ "$ROLE" = "gateway" ]; then
    cp "$APP_DIR/deploy/systemd/vallround-worker.service" /etc/systemd/system/
    systemctl daemon-reload
    systemctl enable --now vallround-worker
    echo "  ✅ Запущен: vallround-worker"
fi

# 6. Проверка
echo "[6/6] Проверка..."
sleep 3
if [ "$ROLE" = "orchestrator" ]; then
    systemctl status vallround-bot --no-pager -l || true
    systemctl status vallround-api --no-pager -l || true
else
    systemctl status vallround-worker --no-pager -l || true
fi

echo ""
echo "=========================================="
echo "  ✅ Установка завершена!"
echo "  Роль: $ROLE"
echo "  Папка: $APP_DIR"
echo "=========================================="
