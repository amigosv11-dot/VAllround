import sys
import unittest.mock

# Mock missing third-party dependencies for offline testing
sys.modules['aiohttp'] = type('MockAiohttp', (), {'web': type('MockWeb', (), {'Application': type('MockApp', (), {}), 'run_app': lambda *args, **kwargs: None}), 'test_utils': type('MockTestUtils', (), {'TestClient': type('MockTestClient', (), {'start_server': lambda *args, **kwargs: None})})})
sys.modules['google.cloud.firestore'] = type('MockFirestore', (), {'Client': type('MockClient', (), {})})
sys.modules['fastapi'] = type('MockFastapi', (), {'FastAPI': type('MockFastapiApp', (), {}), 'APIRouter': type('MockRouter', (), {})})
sys.modules['pydantic'] = type('MockPydantic', (), {'BaseModel': type('MockBaseModel', (), {})})
sys.modules['httpx'] = type('MockHttpx', (), {'AsyncClient': type('MockAsyncClient', (), {})})
sys.modules['dotenv'] = type('MockDotenv', (), {'load_dotenv': lambda *args, **kwargs: None})
sys.modules['telegram'] = type('MockTelegram', (), {'Update': type('MockUpdate', (), {}), 'ReplyKeyboardMarkup': type('MockReplyKeyboardMarkup', (), {})})
sys.modules['telegram.ext'] = type('MockTelegramExt', (), {'Application': type('MockApp', (), {}), 'CommandHandler': type('MockCmd', (), {}), 'MessageHandler': type('MockMsg', (), {}), 'filters': type('MockFilters', (), {'Regex': lambda *args, **kwargs: None}), 'ContextTypes': type('MockContext', (), {'DEFAULT_TYPE': None})})
sys.modules['anthropic'] = type('MockAnthropic', (), {})
sys.modules['google'] = type('MockGoogle', (), {'genai': type('MockGenai', (), {'Client': type('MockGenaiClient', (), {})})})

import unittest
test_suite = unittest.TestLoader().discover('.')
unittest.TextTestRunner(verbosity=2).run(test_suite)
