import asyncio
import unittest
import sys
from unittest.mock import patch, MagicMock, AsyncMock

# Mock third-party dependencies that might not be installed
for mod in ['httpx', 'google', 'google.cloud', 'google.cloud.firestore', 'google.genai', 'google.genai.types', 'aiohttp', 'pydantic', 'pydantic_settings', 'PIL', 'anthropic', 'dotenv']:
    try:
        __import__(mod)
    except ImportError:
        sys.modules[mod] = MagicMock()

from src.orchestrator.parser_daemon import ParserDaemon

class TestParserDaemon(unittest.IsolatedAsyncioTestCase):
    async def test_start_stop(self):
        daemon = ParserDaemon()
        self.assertFalse(daemon.is_running)
        await daemon.start()
        self.assertTrue(daemon.is_running)
        self.assertIsNotNone(daemon._task)
        await daemon.stop()
        self.assertFalse(daemon.is_running)

    @patch('src.orchestrator.parser_daemon.asyncio.sleep', new_callable=AsyncMock)
    @patch('src.orchestrator.parser_daemon.ask_claude', new_callable=AsyncMock)
    @patch('src.orchestrator.parser_daemon.ask_gemini', new_callable=AsyncMock)
    async def test_quota_halts_cycle(self, mock_gemini, mock_claude, mock_sleep):
        mock_claude.return_value = {"response": "quota exceeded"}
        mock_gemini.return_value = {"response": "ok"}

        daemon = ParserDaemon()

        # Override the inner sleep so it doesn't actually sleep and just stops
        async def mock_sleep_func(delay):
            if delay == 5 * 3600:
                await daemon.stop()

        mock_sleep.side_effect = mock_sleep_func

        await daemon.start()
        await daemon._task

        mock_sleep.assert_any_call(5 * 3600)

    @patch('src.orchestrator.parser_daemon.asyncio.sleep', new_callable=AsyncMock)
    @patch('src.orchestrator.parser_daemon.ask_claude', new_callable=AsyncMock)
    @patch('src.orchestrator.parser_daemon.ask_gemini', new_callable=AsyncMock)
    async def test_timeout_continues_cycle(self, mock_gemini, mock_claude, mock_sleep):
        mock_claude.side_effect = asyncio.TimeoutError()
        mock_gemini.return_value = {"response": "ok"}

        daemon = ParserDaemon()

        async def mock_sleep_func(delay):
            # Stop immediately when the first loop sleep happens to avoid infinite loop
            await daemon.stop()

        mock_sleep.side_effect = mock_sleep_func

        await daemon.start()
        await daemon._task

        self.assertTrue(mock_claude.called)
        self.assertTrue(mock_gemini.called)

# Cleanup mocks
for mod in ['httpx', 'google', 'google.cloud', 'google.cloud.firestore', 'google.genai', 'google.genai.types', 'aiohttp', 'pydantic', 'pydantic_settings', 'PIL', 'anthropic', 'dotenv']:
    if mod in sys.modules and isinstance(sys.modules[mod], MagicMock):
        del sys.modules[mod]

if __name__ == '__main__':
    unittest.main()
