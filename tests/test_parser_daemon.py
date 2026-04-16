import unittest
import asyncio
import sys
from unittest.mock import MagicMock

# Mock dependencies
mock_modules = ['httpx', 'telegram', 'telegram.ext', 'pydantic', 'fastapi', 'google', 'google.genai', 'google.genai.types', 'google.genai.errors', 'dotenv']
for m in mock_modules:
    sys.modules[m] = MagicMock()

from src.orchestrator.parser_daemon import ParserDaemon

class TestParserDaemon(unittest.IsolatedAsyncioTestCase):
    async def test_start_stop(self):
        daemon = ParserDaemon()

        # Prevent the loop from actually running
        async def mock_run_loop():
            while daemon.is_running:
                await asyncio.sleep(0.01)

        daemon._run_loop = mock_run_loop

        res_start = await daemon.start()
        self.assertEqual(res_start, "Парсинг запущен.")
        self.assertTrue(daemon.is_running)

        res_start_again = await daemon.start()
        self.assertEqual(res_start_again, "Парсер уже запущен.")
        self.assertTrue(daemon.is_running)

        res_stop = await daemon.stop()
        self.assertEqual(res_stop, "Парсинг остановлен.")
        self.assertFalse(daemon.is_running)

        res_stop_again = await daemon.stop()
        self.assertEqual(res_stop_again, "Парсер не запущен.")
        self.assertFalse(daemon.is_running)

if __name__ == '__main__':
    unittest.main()
