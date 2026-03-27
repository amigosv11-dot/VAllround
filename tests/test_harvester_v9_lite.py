import unittest
from unittest.mock import MagicMock, patch, mock_open
import queue
import os
import sys

# Ensure the root directory is in the path so we can import harvester_v9_lite
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

# Define Mock Exception Classes
class MockResourceExhausted(Exception):
    pass

class MockPermissionDenied(Exception):
    pass

# Mocking external dependencies before importing harvester_v9_lite
mock_google = MagicMock()
mock_genai = MagicMock()
mock_exceptions = MagicMock()
mock_exceptions.ResourceExhausted = MockResourceExhausted
mock_exceptions.PermissionDenied = MockPermissionDenied

sys.modules['google'] = mock_google
sys.modules['google.generativeai'] = mock_genai
sys.modules['google.api_core'] = MagicMock()
sys.modules['google.api_core.exceptions'] = mock_exceptions
sys.modules['requests'] = MagicMock()
sys.modules['dotenv'] = MagicMock()

# Mock QuotaManager before importing harvester_v9_lite
mock_quota_manager_module = MagicMock()
sys.modules['quota_manager'] = mock_quota_manager_module

# We must ensure that harvester_v9_lite sees our Mock exceptions when it does 'from google.api_core import exceptions'
import harvester_v9_lite
# Overwrite the exceptions in the module itself to be sure
harvester_v9_lite.exceptions.ResourceExhausted = MockResourceExhausted
harvester_v9_lite.exceptions.PermissionDenied = MockPermissionDenied

from harvester_v9_lite import worker_process

class TestWorkerProcess(unittest.TestCase):
    def setUp(self):
        self.f_queue = MagicMock()
        self.k_queue = MagicMock()
        self.res_queue = MagicMock()
        self.worker_id = 1

    @patch("harvester_v9_lite.genai")
    @patch("harvester_v9_lite.QuotaManager")
    def test_worker_process_fallback_exception(self, MockQuotaManager, MockGenai):
        # Setup mocks
        mock_qm = MockQuotaManager.return_value
        mock_qm.can_process.return_value = True

        # Mock k_queue to return a key and then stop
        self.k_queue.get.return_value = ("key1", "fake_key")

        # Mock f_queue to return one file path and then raise queue.Empty
        self.f_queue.get_nowait.side_effect = ["test_file.txt", queue.Empty()]

        # Mock os.path.exists to return True
        with patch("os.path.exists", return_value=True):
            # Mock open to raise an exception
            with patch("builtins.open", side_effect=Exception("Simulated file read error")):
                # Run the worker process
                worker_process(self.f_queue, self.k_queue, self.res_queue, self.worker_id)

        # Verify that the exception was caught and sent to res_queue
        self.res_queue.put.assert_any_call(("db", "test_file.txt", "ERROR", "Simulated file read error"))

    @patch("harvester_v9_lite.genai")
    @patch("harvester_v9_lite.QuotaManager")
    def test_worker_process_permission_denied(self, MockQuotaManager, MockGenai):
        # Setup mocks
        mock_qm = MockQuotaManager.return_value
        mock_qm.can_process.return_value = True

        # Mock k_queue to return a key
        self.k_queue.get.return_value = ("key1", "fake_key")

        # Mock f_queue to return one file path
        self.f_queue.get_nowait.return_value = "test_file.txt"

        # Mock os.path.exists to return True
        with patch("os.path.exists", return_value=True):
            # Mock open to succeed
            with patch("builtins.open", mock_open(read_data="some content")):
                # Mock genai to raise PermissionDenied
                mock_model = MockGenai.GenerativeModel.return_value
                mock_model.generate_content.side_effect = MockPermissionDenied("Permission Denied")

                # Run the worker process
                worker_process(self.f_queue, self.k_queue, self.res_queue, self.worker_id)

        # Verify that the PermissionDenied was caught and sent to res_queue as alert
        self.res_queue.put.assert_any_call(("alert", "🚨 КРИТИЧЕСКОЕ: [W1] ОШИБКА ДОСТУПА (403/PermissionDenied) на key1! Ключ не валиден или нет биллинга. Воркер убит."))
        # Verify file was put back in queue
        self.f_queue.put.assert_any_call("test_file.txt")

if __name__ == "__main__":
    unittest.main()
