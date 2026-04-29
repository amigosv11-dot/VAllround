import sys
import unittest
from unittest.mock import AsyncMock, patch

# Mock sys modules
sys.modules['aiohttp'] = __import__('unittest.mock').mock.MagicMock()
sys.modules['google.cloud.firestore'] = __import__('unittest.mock').mock.MagicMock()
sys.modules['google.cloud'] = __import__('unittest.mock').mock.MagicMock()
sys.modules['google'] = __import__('unittest.mock').mock.MagicMock()
sys.modules['fastapi'] = __import__('unittest.mock').mock.MagicMock()
sys.modules['pydantic'] = __import__('unittest.mock').mock.MagicMock()
sys.modules['httpx'] = __import__('unittest.mock').mock.MagicMock()
sys.modules['dotenv'] = __import__('unittest.mock').mock.MagicMock()
sys.modules['telegram'] = __import__('unittest.mock').mock.MagicMock()
sys.modules['telegram.ext'] = __import__('unittest.mock').mock.MagicMock()
sys.modules['anthropic'] = __import__('unittest.mock').mock.MagicMock()
sys.modules['google.genai'] = __import__('unittest.mock').mock.MagicMock()


from src.orchestrator.parser_daemon import ParserDaemon
import asyncio

class TestParserDaemon(unittest.IsolatedAsyncioTestCase):
    async def test_start_stop(self):
        send_message_mock = AsyncMock()
        daemon = ParserDaemon(send_message=send_message_mock, chat_id=123)

        # Мокируем _run_loop, чтобы не делать реальных запросов и не зацикливаться
        with patch.object(daemon, '_run_loop', new_callable=AsyncMock) as mock_run_loop:
            mock_run_loop.side_effect = lambda: asyncio.sleep(10)

            await daemon.start()
            self.assertFalse(daemon._stop_event.is_set())

            # Даем циклу событий запуститься
            await asyncio.sleep(0)

            await daemon.stop()
            self.assertTrue(daemon._stop_event.is_set())

            # Даем задачам завершиться
            await asyncio.sleep(0)

        # Проверяем, что были отправлены сообщения о запуске и остановке
        self.assertEqual(send_message_mock.call_count, 2)

    def tearDown(self):
        # Очищаем моки из sys.modules
        mocked_modules = ['aiohttp', 'google.cloud.firestore', 'google.cloud', 'google',
                          'fastapi', 'pydantic', 'httpx', 'dotenv', 'telegram', 'telegram.ext',
                          'anthropic', 'google.genai']
        for mod in mocked_modules:
            sys.modules.pop(mod, None)

if __name__ == '__main__':
    unittest.main()
