import asyncio
import unittest
from unittest.mock import patch, MagicMock, AsyncMock

# Mock dependencies that might be missing or problematic
import sys
sys.modules['httpx'] = MagicMock()
sys.modules['src.worker.claude_worker'] = MagicMock()
sys.modules['src.worker.vision'] = MagicMock()

from src.orchestrator.parser_daemon import ParserDaemon


class TestParserDaemon(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.daemon = ParserDaemon()
        self.daemon.interval_seconds = 0.1  # Make it fast for testing

    async def test_start_stop(self):
        self.daemon.start()
        self.assertTrue(self.daemon.is_running)
        self.assertIsNotNone(self.daemon._task)

        self.daemon.stop()
        self.assertFalse(self.daemon.is_running)
        self.assertIsNone(self.daemon._task)

    @patch('src.orchestrator.parser_daemon.ask_claude', new_callable=AsyncMock)
    @patch('src.orchestrator.parser_daemon.ask_gemini', new_callable=AsyncMock)
    @patch.object(ParserDaemon, 'fetch_wikimedia_image', new_callable=AsyncMock)
    async def test_run_cycle_quota_exhaustion(self, mock_fetch_image, mock_ask_gemini, mock_ask_claude):
        # Simulate quota exhaustion for Claude
        mock_ask_claude.return_value = {"text": "quota exceeded", "status": "error"}

        # Start daemon but replace run_cycle with our test
        self.daemon.is_running = True

        await self.daemon._run_cycle()

        self.assertTrue(mock_ask_claude.called)
        # Should break after claude quota exhaustion
        self.assertFalse(mock_ask_gemini.called)
        self.assertFalse(mock_fetch_image.called)

    @patch('src.orchestrator.parser_daemon.ask_claude', new_callable=AsyncMock)
    @patch('src.orchestrator.parser_daemon.ask_gemini', new_callable=AsyncMock)
    @patch.object(ParserDaemon, 'fetch_wikimedia_image', new_callable=AsyncMock)
    async def test_run_cycle_success(self, mock_fetch_image, mock_ask_gemini, mock_ask_claude):
        mock_ask_claude.return_value = {"text": "success", "status": "ok"}
        mock_ask_gemini.return_value = {"text": "success", "status": "ok"}
        mock_fetch_image.return_value = "http://example.com/image.png"

        # Override asyncio.sleep to break the loop after one cycle
        original_sleep = asyncio.sleep
        async def mock_sleep(seconds):
            self.daemon.is_running = False

        with patch('asyncio.sleep', mock_sleep):
            self.daemon.is_running = True
            await self.daemon._run_cycle()

        self.assertTrue(mock_ask_claude.called)
        self.assertTrue(mock_ask_gemini.called)
        self.assertTrue(mock_fetch_image.called)

if __name__ == '__main__':
    unittest.main()
