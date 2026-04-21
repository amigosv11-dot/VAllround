import sys
import unittest
import asyncio

# Mock external dependencies for tests without internet access
class MockBot:
    async def send_message(self, chat_id, text, disable_web_page_preview=False):
        pass

class MockClaudeTask:
    def __init__(self, res):
        self.res = res
    def __await__(self):
        yield
        return self.res

class MockSysModules:
    def __init__(self):
        self.mocks = {}

    def start(self):
        # Create minimal mocks
        self.mocks['httpx'] = type('MockHttpx', (), {})()

        # Claude mock
        claude_mock = type('MockClaudeWorker', (), {})()
        self.ask_claude_called = 0
        def mock_ask_claude(*args, **kwargs):
            self.ask_claude_called += 1
            async def inner():
                return {"text": "claude response", "model": "mock", "status": "ok"}
            return inner()
        claude_mock.ask_claude = mock_ask_claude
        self.mocks['src.worker.claude_worker'] = claude_mock

        # Vision mock
        vision_mock = type('MockVisionWorker', (), {})()
        self.process_pdf_called = 0
        def mock_process_pdf(*args, **kwargs):
            self.process_pdf_called += 1
            async def inner():
                return {"text": "gemini response", "model": "mock", "status": "error", "error": "quota exceeded"}
            return inner()
        vision_mock.process_pdf_from_url = mock_process_pdf
        vision_mock.ask_gemini = lambda *args, **kwargs: None
        self.mocks['src.worker.vision'] = vision_mock

        for k, v in self.mocks.items():
            sys.modules[k] = v

    def stop(self):
        for k in self.mocks.keys():
            if k in sys.modules:
                del sys.modules[k]

class TestParserDaemon(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sys_mocks = MockSysModules()
        self.sys_mocks.start()

        from src.orchestrator.parser_daemon import ParserDaemon
        self.bot = MockBot()
        self.daemon = ParserDaemon(self.bot, 123)
        self.daemon.loop_interval = 0.1 # fast loop for test

        # Override fetch to avoid network
        async def mock_fetch(*args, **kwargs):
            return ["http://example.com/image.jpg"]
        self.daemon._fetch_wikimedia_images = mock_fetch

    async def asyncTearDown(self):
        self.daemon.stop()
        self.sys_mocks.stop()

    async def test_quota_handling(self):
        self.daemon.start()
        await asyncio.sleep(0.2)

        # The daemon should process one image, hit the Gemini quota error, and stop itself
        self.assertFalse(self.daemon.is_running)

        # Wait a bit to ensure task finishes
        if self.daemon._task:
            try:
                await self.daemon._task
            except asyncio.CancelledError:
                pass

        self.assertEqual(self.sys_mocks.ask_claude_called, 1)
        self.assertEqual(self.sys_mocks.process_pdf_called, 1)

if __name__ == '__main__':
    unittest.main()
