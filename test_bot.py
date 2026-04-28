import asyncio
from telegram.ext import Application
import sys

# Mock token to prevent failing
import os
os.environ["TELEGRAM_IMPORTANT_TOKEN"] = "mock_token"
os.environ["TELEGRAM_CHAT_ID"] = "1234"

from src.orchestrator.bot import post_init, post_stop

async def run_test():
    app = Application.builder().token("mock").build()

    # Test post_init
    await post_init(app)
    assert "daemon" in app.bot_data
    daemon = app.bot_data["daemon"]

    # Mock send_message_callback instead of bot.send_message
    async def mock_callback(text):
        print(f"Mocked send message called with: {text}")
    daemon.send_message_callback = mock_callback

    print("Daemon created successfully")

    # Check start logic
    await daemon.start()
    assert not daemon._stop_event.is_set()
    assert daemon._task is not None
    print("Daemon started successfully")

    # Check stop logic
    await post_stop(app)
    assert daemon._stop_event.is_set()
    assert daemon._task is None
    print("Daemon stopped successfully")

asyncio.run(run_test())
