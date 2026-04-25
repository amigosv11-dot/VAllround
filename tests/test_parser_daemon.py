import unittest
import asyncio
from unittest.mock import patch, MagicMock, AsyncMock
import sys

# Mocking external modules if necessary (as per memory instructions)
sys.modules['telegram'] = MagicMock()
sys.modules['telegram.ext'] = MagicMock()
sys.modules['httpx'] = MagicMock()
sys.modules['anthropic'] = MagicMock()
sys.modules['google'] = MagicMock()
sys.modules['google.genai'] = MagicMock()
sys.modules['dotenv'] = MagicMock()

from src.orchestrator.parser_daemon import ParserDaemon

class TestParserDaemon(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.messages = []
        async def mock_send_message(text):
            self.messages.append(text)
        self.daemon = ParserDaemon(mock_send_message)

    @patch('src.orchestrator.parser_daemon.ask_claude', new_callable=AsyncMock)
    @patch('src.orchestrator.parser_daemon.ask_gemini', new_callable=AsyncMock)
    @patch('src.orchestrator.parser_daemon.httpx.AsyncClient.get', new_callable=AsyncMock)
    async def test_daemon_start_and_stop(self, mock_get, mock_gemini, mock_claude):
        # Mock Wiki fetch to return fake image
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "query": {
                "pages": {
                    "123": {
                        "imageinfo": [{"url": "http://fake.url/image.jpg", "extmetadata": {"ObjectName": {"value": "Fake desc"}}}]
                    }
                }
            }
        }
        mock_get.return_value = mock_resp

        # Mock Claude and Gemini responses
        mock_claude.return_value = {"status": "ok", "text": "Claude Output", "model": "claude"}
        mock_gemini.return_value = {"status": "ok", "text": "Gemini Output", "model": "gemini"}

        await self.daemon.start()

        # Allow daemon loop to run at least once
        await asyncio.sleep(0.1)

        # Stop daemon
        await self.daemon.stop()

        self.assertIn("🟢 Парсер запущен.", self.messages)
        self.assertIn("🔴 Парсер остановлен.", self.messages)
        self.assertTrue(self.daemon._stop_event.is_set())
        self.assertIsNone(self.daemon._task)

    @patch('src.orchestrator.parser_daemon.ask_claude', new_callable=AsyncMock)
    @patch('src.orchestrator.parser_daemon.httpx.AsyncClient.get', new_callable=AsyncMock)
    async def test_quota_exhaustion(self, mock_get, mock_claude):
        # Mock Wiki fetch
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {}
        mock_get.return_value = mock_resp

        # Mock Claude Quota Exception
        mock_claude.return_value = {"status": "error", "error": "429 Quota Exceeded"}

        await self.daemon.start()

        # Let it run and hit the quota exception
        await asyncio.sleep(0.1)

        # Stop daemon to clean up the task and sleep cleanly
        await self.daemon.stop()

        self.assertTrue(any("Квоты исчерпаны" in msg for msg in self.messages))

if __name__ == "__main__":
    unittest.main()
