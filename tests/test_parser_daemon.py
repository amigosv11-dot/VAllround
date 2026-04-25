import unittest
import asyncio
import sys
from unittest.mock import MagicMock, AsyncMock, patch

# Mock dependencies
class MockTelegram:
    Update = MagicMock()
    ReplyKeyboardMarkup = MagicMock()
    class ext:
        Application = MagicMock()
        CommandHandler = MagicMock()
        MessageHandler = MagicMock()
        filters = MagicMock()
        ContextTypes = MagicMock()

sys.modules['telegram'] = MockTelegram
sys.modules['telegram.ext'] = MockTelegram.ext
sys.modules['httpx'] = MagicMock()
sys.modules['google'] = MagicMock()
sys.modules['google.genai'] = MagicMock()
sys.modules['anthropic'] = MagicMock()
sys.modules['dotenv'] = MagicMock()
sys.modules['aiohttp'] = MagicMock()

from src.orchestrator.parser_daemon import ParserDaemon
from src.orchestrator.bot import post_init, post_stop, parse_start, parse_stop

class TestParserDaemon(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self):
        self.send_cb = AsyncMock()
        self.chat_id = 12345
        self.daemon = ParserDaemon(self.send_cb, self.chat_id)

        self.mock_app = MagicMock()
        self.mock_app.bot_data = {}
        self.mock_app.bot = MagicMock()
        self.mock_app.bot.send_message = self.send_cb

        self.mock_update = MagicMock()
        self.mock_update.message.reply_text = AsyncMock()

        self.mock_context = MagicMock()
        self.mock_context.application = self.mock_app

    async def test_daemon_start_stop(self):
        self.assertIsNone(self.daemon._task)
        self.daemon.start()
        self.assertIsNotNone(self.daemon._task)
        self.assertFalse(self.daemon._stop_event.is_set())

        self.daemon.stop()
        self.assertTrue(self.daemon._stop_event.is_set())

        # yield control to the loop so that cancel can take effect
        await asyncio.sleep(0)
        self.assertTrue(self.daemon._task.cancelled() or self.daemon._task.done())

    async def test_chunked_send(self):
        text = "a" * 5000
        await self.daemon._chunked_send(text)
        self.assertEqual(self.send_cb.call_count, 2)

    async def test_bot_integration(self):
        await post_init(self.mock_app)
        self.assertIn("daemon", self.mock_app.bot_data)
        self.assertIsInstance(self.mock_app.bot_data["daemon"], ParserDaemon)

        daemon = self.mock_app.bot_data["daemon"]

        await parse_start(self.mock_update, self.mock_context)
        self.mock_update.message.reply_text.assert_called_with("🟢 Парсер запущен.")
        self.assertIsNotNone(daemon._task)
        self.assertFalse(daemon._stop_event.is_set())

        await parse_stop(self.mock_update, self.mock_context)
        self.mock_update.message.reply_text.assert_called_with("🔴 Парсер остановлен.")
        self.assertTrue(daemon._stop_event.is_set())

        await post_stop(self.mock_app)

    def tearDown(self):
        if self.daemon._task and not self.daemon._task.done():
            self.daemon._task.cancel()

if __name__ == "__main__":
    unittest.main()
