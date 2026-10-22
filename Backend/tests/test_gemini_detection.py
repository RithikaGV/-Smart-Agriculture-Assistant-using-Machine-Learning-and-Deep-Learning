import io
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient
from PIL import Image

from app.api.v1.ml import GeminiAlternative, GeminiLeafAnalysis, call_gemini
from app.schemas.schemas import DiseasePredictionResponse
from app.core.config import settings
from app.main import app


class TestGeminiDiseaseDetection(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.image_bytes = self.make_test_image()

    @staticmethod
    def make_test_image():
        image_buffer = io.BytesIO()
        Image.new("RGB", (24, 24), "green").save(image_buffer, format="PNG")
        return image_buffer.getvalue()

    @staticmethod
    def sample_analysis():
        return DiseasePredictionResponse(
            name="Tomato - Early blight",
            scientificName="Alternaria solani (visual estimate)",
            confidence=82,
            predictionStatus="Likely visual match; verify before treatment",
            isConfident=True,
            cause="Visual pattern is consistent with early blight.",
            visibleSymptoms=["Dark concentric spots"],
            preventiveMeasures=["Confirm on multiple leaves before treatment."],
            alternatives=[{"name": "Septoria leaf spot", "confidence": 12}],
            plantType="Tomato",
            isLeafImage=True,
        )

    def test_uploaded_image_uses_gemini_response(self):
        with patch("app.api.v1.ml.call_gemini", new_callable=AsyncMock, return_value=self.sample_analysis()):
            response = self.client.post(
                "/api/v1/ml/predict-disease",
                files={"file": ("leaf.png", self.image_bytes, "image/png")},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["name"], "Tomato - Early blight")
        self.assertEqual(response.json()["confidence"], 82)
        self.assertEqual(response.json()["visibleSymptoms"], ["Dark concentric spots"])

    def test_image_url_uses_gemini_response(self):
        with (
            patch("app.api.v1.ml.fetch_image_from_url", new_callable=AsyncMock, return_value=self.image_bytes),
            patch("app.api.v1.ml.call_gemini", new_callable=AsyncMock, return_value=self.sample_analysis()),
        ):
            response = self.client.post(
                "/api/v1/ml/predict-disease-json",
                json={"image_url": "https://example.com/leaf.png"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["plantType"], "Tomato")

    def test_missing_gemini_key_returns_setup_error(self):
        with patch.object(settings, "GEMINI_API_KEY", ""):
            response = self.client.post(
                "/api/v1/ml/predict-disease",
                files={"file": ("leaf.png", self.image_bytes, "image/png")},
            )

        self.assertEqual(response.status_code, 503)
        self.assertIn("GEMINI_API_KEY", response.json()["detail"])

    def test_gemini_request_keeps_key_server_side_and_sends_image_json(self):
        analysis = GeminiLeafAnalysis(
            plantType="Tomato",
            disease="Early blight",
            scientificName="Alternaria solani (visual estimate)",
            confidence=82,
            predictionStatus="Likely visual match; verify before treatment",
            isConfident=True,
            cause="Visual pattern is consistent with early blight.",
            visibleSymptoms=["Dark concentric spots"],
            preventiveMeasures=["Confirm on multiple leaves before treatment."],
            alternatives=[GeminiAlternative(name="Septoria leaf spot", confidence=12)],
            isLeafImage=True,
        )
        api_response = MagicMock()
        api_response.status_code = 200
        api_response.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": analysis.model_dump_json()}]}}]
        }
        mock_client = AsyncMock()
        mock_client.__aenter__.return_value = mock_client
        mock_client.__aexit__.return_value = None
        mock_client.post.return_value = api_response

        async def run_request():
            with (
                patch.object(settings, "GEMINI_API_KEY", "test-key"),
                patch("app.api.v1.ml.httpx.AsyncClient", return_value=mock_client),
            ):
                return await call_gemini(self.image_bytes, "image/png")

        import asyncio

        prediction = asyncio.run(run_request())
        args, kwargs = mock_client.post.await_args
        self.assertEqual(
            args[0],
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent",
        )
        self.assertEqual(kwargs["headers"]["x-goog-api-key"], "test-key")
        self.assertEqual(kwargs["json"]["generationConfig"]["responseMimeType"], "application/json")
        image_part = kwargs["json"]["contents"][0]["parts"][1]["inlineData"]
        self.assertEqual(image_part["mimeType"], "image/png")
        self.assertEqual(prediction.name, "Tomato - Early blight")


if __name__ == "__main__":
    unittest.main()