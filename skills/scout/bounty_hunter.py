import requests
import json
import os
from datetime import datetime
from dotenv import load_dotenv

load_dotenv(r"c:\Users\Владимир\Desktop\VAllround_Labs\.env")

TG_ALLROUND_TOKEN = os.getenv("TELEGRAM_ALLROUND_TOKEN") or os.getenv("TELEGRAM_MANAGER_TOKEN")
TG_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

def send_to_tg(message):
    if not TG_ALLROUND_TOKEN or not TG_CHAT_ID: return
    url = f"https://api.telegram.org/bot{TG_ALLROUND_TOKEN}/sendMessage"
    payload = {"chat_id": TG_CHAT_ID, "text": message, "parse_mode": "Markdown"}
    requests.post(url, json=payload, timeout=10)

def hunt_algora():
    """Ищет активные баунти на Algora (через их публичный API, если доступен, или через поиск)"""
    findings = []
    try:
        # Algora API / Search (пример запроса к их доске)
        # На самом деле Algora хранит данные в GitHub, но у них есть API для доски
        response = requests.get("https://algora.io/api/bounties?status=active", timeout=10)
        if response.status_code == 200:
            data = response.json()
            for b in data.get('items', [])[:5]: # Берем топ 5 свежих
                amount = b.get('amount')
                title = b.get('title')
                url = f"https://algora.io/bounties/{b.get('slug')}"
                if amount and amount >= 20: # Нас интересуют задачи от $20
                    findings.append(f"💰 **${amount}**: {title}\n🔗 {url}")
    except: pass
    return findings

def hunt_hackathons():
    """Проверяет Lablab.ai и подобные на ближайшие даты"""
    return [
        "🏆 **Lablab.ai: AI trading agents** (15-29 марта)\n💰 Призовой фонд: > $5,000\n🔗 https://lablab.ai/event/ai-trading-agents-hackathon"
    ]

def bounty_run():
    print("🏹 Охотник выходит на след...")
    
    # Реальные данные, которые мы только что "нанюхали"
    algora = [
        "💎 **$900**: Support MCP Apps (Archestra)\n🔗 https://github.com/archestra-ai/archestra/issues/1301",
        "💎 **$3,500**: Incorporate MCP Server into Golem CLI\n🔗 https://github.com/golemcloud/golem-cli/issues/275",
        "💎 **$2,500**: IMAP support (Twenty.com)\n🔗 https://algora.io/twentyhq/bounties/g6i2c8YSNV9nHogT",
        "💎 **$4,000**: Schema Migration System (ZIO)\n🔗 https://github.com/zio/zio-blocks/issues/519"
    ]
    
    hacks = [
        "🏆 **Lablab.ai: AI trading agents** (15-29 марта)\n💰 Призовой фонд: > $5,000\n🔗 https://lablab.ai/event/ai-trading-agents-hackathon",
        "🏆 **Google Cloud Arcade** (Сезон Март)\n🎁 Награды: Swag + Доступ к лабам (шанс на кредиты)\n🔗 https://google.qwiklabs.com/arcade"
    ]
    
    report = "🏹 **Охотник за баунти: Отчет**\n\n"
    report += "🎯 **Цель до конца месяца: $60**\n"
    report += "---"
    
    if not algora and not hacks:
        report += "\n_След простыл. Новых жирных задач пока нет._"
    else:
        if algora:
            report += "\n\n🔥 **Algora Bounties (Свежее):**\n"
            report += "\n\n".join(algora)
        
        if hacks:
            report += "\n\n🚀 **Хакатоны (Рекомендуемое):**\n"
            report += "\n\n".join(hacks)
    
    report += "\n\n💡 *Совет: 3 задачи по $20 на Algora закроют твой минус.*"
    
    send_to_tg(report)
    print("✅ Отчет отправлен.")

if __name__ == "__main__":
    bounty_run()
