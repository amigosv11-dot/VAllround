import asyncio
from unittest.mock import AsyncMock, patch
import os
import sys

# Set test config before importing
sys.modules['google'] = type('MockModule', (), {'genai': type('MockGenAI', (), {'Client': type('MockGenAIClient', (), {})})})
sys.modules['dotenv'] = type('MockDotenv', (), {'load_dotenv': lambda x: None})
os.environ['GEMINI_API_KEY'] = 'mock_key'
os.environ['TELEGRAM_IMPORTANT_TOKEN'] = 'mock_token'
os.environ['TELEGRAM_CHAT_ID'] = '123'

from src.orchestrator.daemon import ParserDaemon

async def test_daemon():
    print('Testing daemon...')
    callback = AsyncMock()
    daemon = ParserDaemon(callback)

    # Mock ask_gemini
    async def mock_ask_gemini(contents, model=None):
        return {'text': 'Test response', 'status': 'ok'}

    with patch('src.orchestrator.daemon.ask_gemini', new=mock_ask_gemini):
        # We also need to mock the httpx client slightly to return valid-ish responses
        class MockResponse:
            def __init__(self, content, json_data):
                self.content = content
                self._json_data = json_data
            def raise_for_status(self): pass
            def json(self): return self._json_data

        class MockAsyncClient:
            def __init__(self, *args, **kwargs):
                self.is_closed = False
            async def get(self, url, params=None):
                if 'query' in url:
                    return MockResponse(None, {
                        'query': {
                            'pages': {
                                '1': {
                                    'imageinfo': [{'url': 'http://test.com/img.jpg'}]
                                }
                            }
                        }
                    })
                return MockResponse(b'image data', None)
            async def aclose(self):
                self.is_closed = True

        daemon.client = MockAsyncClient()

        # Override run to catch error
        original_run = daemon._run
        async def wrap_run():
            try:
                await original_run()
            except Exception as e:
                import traceback
                traceback.print_exc()
        daemon._run = wrap_run

        daemon.start()
        await asyncio.sleep(0.5) # let loop run
        await daemon.stop()

    print('Daemon stopped gracefully.')

asyncio.run(test_daemon())
