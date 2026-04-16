import unittest
from unittest.mock import patch, AsyncMock, MagicMock
import httpx
from src.worker.bangladesh_agent import fetch_bangladesh_images, analyze_bangladesh_images

class TestBangladeshAgent(unittest.IsolatedAsyncioTestCase):

    @patch("httpx.AsyncClient.get")
    async def test_fetch_bangladesh_images(self, mock_get):
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "query": {
                "pages": {
                    "123": {
                        "title": "File:Bangladesh_Image_1.jpg",
                        "imageinfo": [{"url": "http://example.com/img1.jpg"}]
                    },
                    "456": {
                        "title": "File:Bangladesh_Image_2.jpg",
                        "imageinfo": [{"url": "http://example.com/img2.jpg"}]
                    }
                }
            }
        }
        mock_get.return_value = mock_response

        images = await fetch_bangladesh_images(limit=2)

        self.assertEqual(len(images), 2)
        self.assertEqual(images[0]["title"], "File:Bangladesh_Image_1.jpg")
        self.assertEqual(images[0]["url"], "http://example.com/img1.jpg")
        self.assertEqual(images[1]["title"], "File:Bangladesh_Image_2.jpg")
        self.assertEqual(images[1]["url"], "http://example.com/img2.jpg")

    @patch("src.worker.bangladesh_agent.process_image_from_bytes")
    @patch("httpx.AsyncClient.get")
    @patch("src.worker.bangladesh_agent.fetch_bangladesh_images")
    async def test_analyze_bangladesh_images(self, mock_fetch, mock_get, mock_process):
        # Mock fetch results
        mock_fetch.return_value = [
            {"title": "File:Test.jpg", "url": "http://example.com/test.jpg"}
        ]

        # Mock image download
        mock_response = MagicMock()
        mock_response.content = b"fake image bytes"
        mock_get.return_value = mock_response

        # Mock Gemini analysis
        mock_process.return_value = {"text": "A busy street in Dhaka.", "status": "ok"}

        results = await analyze_bangladesh_images(limit=1)

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["title"], "File:Test.jpg")
        self.assertEqual(results[0]["description"], "A busy street in Dhaka.")
        self.assertEqual(results[0]["status"], "ok")

        # Verify correct prompt usage
        mock_process.assert_called_once()
        call_kwargs = mock_process.call_args.kwargs
        self.assertIn("Ты — эксперт по локациям и постановке сцен", call_kwargs["prompt"])
        self.assertEqual(call_kwargs["image_bytes"], b"fake image bytes")

    @patch("src.worker.bangladesh_agent.fetch_bangladesh_images")
    @patch("httpx.AsyncClient.get")
    async def test_analyze_bangladesh_images_download_error(self, mock_get, mock_fetch):
        # Mock fetch results
        mock_fetch.return_value = [
            {"title": "File:Test.jpg", "url": "http://example.com/test.jpg"}
        ]

        # Mock image download error
        mock_get.side_effect = httpx.RequestError("Network error")

        results = await analyze_bangladesh_images(limit=1)

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["title"], "File:Test.jpg")
        self.assertEqual(results[0]["description"], "")
        self.assertEqual(results[0]["status"], "error")
        self.assertIn("Network error", results[0]["error"])

if __name__ == "__main__":
    unittest.main()
