import base64
import io
import ipaddress
import json
import math
import socket
from urllib.parse import urlsplit
import httpx
from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, Field, ValidationError
from PIL import Image
from app.core.config import settings
from app.schemas.schemas import DiseasePredictionResponse

router = APIRouter(prefix="/ml", tags=["ml"])
MAX_IMAGE_BYTES = 10 * 1024 * 1024

class ImageUrlPredictRequest(BaseModel):
    image_url: str


class GeminiAlternative(BaseModel):
    name: str
    confidence: float = Field(ge=0, le=100)


class GeminiLeafAnalysis(BaseModel):
    plantType: str
    disease: str
    scientificName: str
    confidence: float = Field(ge=0, le=100)
    predictionStatus: str
    isConfident: bool
    cause: str
    visibleSymptoms: list[str]
    preventiveMeasures: list[str]
    alternatives: list[GeminiAlternative]
    isLeafImage: bool


GEMINI_SYSTEM_PROMPT = """You are a careful plant pathologist reviewing one plant image.
Analyze only visible evidence. Identify the plant and the most likely disease or
healthy state. Do not invent pathogens, symptoms, or scientific names. If the
image is not a plant leaf, is too unclear, or evidence is insufficient, say so
and do not force a disease diagnosis. Distinguish visual screening from a lab
diagnosis. Give conservative prevention guidance and advise expert confirmation
before chemical treatment. The confidence number is your rough visual estimate,
not a calibrated probability. Never mention 'Gemini', 'Google', or that you are
an AI model in any part of the response; present all findings as direct visual
pathology screening observations. Return only the requested JSON object."""


GEMINI_RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "plantType": {"type": "STRING"},
        "disease": {"type": "STRING"},
        "scientificName": {"type": "STRING"},
        "confidence": {"type": "NUMBER", "minimum": 0, "maximum": 100},
        "predictionStatus": {"type": "STRING"},
        "isConfident": {"type": "BOOLEAN"},
        "cause": {"type": "STRING"},
        "visibleSymptoms": {"type": "ARRAY", "items": {"type": "STRING"}},
        "preventiveMeasures": {"type": "ARRAY", "items": {"type": "STRING"}},
        "alternatives": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "name": {"type": "STRING"},
                    "confidence": {"type": "NUMBER", "minimum": 0, "maximum": 100},
                },
                "required": ["name", "confidence"],
            },
        },
        "isLeafImage": {"type": "BOOLEAN"},
    },
    "required": [
        "plantType",
        "disease",
        "scientificName",
        "confidence",
        "predictionStatus",
        "isConfident",
        "cause",
        "visibleSymptoms",
        "preventiveMeasures",
        "alternatives",
        "isLeafImage",
    ],
}


def validate_image_url(image_url: str) -> None:
    try:
        parsed = urlsplit(image_url)
        hostname = parsed.hostname
        parsed_port = parsed.port
    except ValueError as error:
        raise HTTPException(status_code=400, detail="Image URL is malformed.") from error

    if parsed.scheme not in {"http", "https"} or not hostname or parsed.username or parsed.password:
        raise HTTPException(status_code=400, detail="Image URL must be a valid HTTP or HTTPS URL.")

    try:
        port = parsed_port or (443 if parsed.scheme == "https" else 80)
        addresses = {
            ipaddress.ip_address(result[4][0])
            for result in socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        }
    except (OSError, ValueError) as error:
        raise HTTPException(status_code=400, detail="Image URL host could not be resolved.") from error

    if not addresses or any(not address.is_global for address in addresses):
        raise HTTPException(status_code=400, detail="Image URL must resolve to a public host.")


async def fetch_image_from_url(image_url: str) -> bytes:
    validate_image_url(image_url)
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
            async with client.stream("GET", image_url, headers={"Accept": "image/*"}) as response:
                if 300 <= response.status_code < 400:
                    raise HTTPException(status_code=400, detail="Image URL redirects; provide a direct image URL.")
                if response.status_code >= 400:
                    raise HTTPException(status_code=502, detail=f"Image URL fetch failed with HTTP {response.status_code}.")

                content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                if content_type and not content_type.startswith("image/") and content_type != "application/octet-stream":
                    raise HTTPException(status_code=400, detail="Image URL must point to an image.")

                contents = bytearray()
                async for chunk in response.aiter_bytes():
                    contents.extend(chunk)
                    if len(contents) > MAX_IMAGE_BYTES:
                        raise HTTPException(status_code=413, detail="Image must be 10 MB or smaller.")
    except HTTPException:
        raise
    except httpx.TimeoutException as error:
        raise HTTPException(status_code=504, detail="Timed out while fetching image URL.") from error
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail="Could not fetch the image URL.") from error

    return bytes(contents)


def get_image_mime_type(contents: bytes) -> str:
    try:
        image = Image.open(io.BytesIO(contents))
        image_format = image.format
        image.verify()
    except Exception as error:
        raise HTTPException(status_code=400, detail=f"Invalid image: {error}") from error

    mime_type = Image.MIME.get(image_format or "")
    if not mime_type:
        raise HTTPException(status_code=400, detail="Unsupported image format.")
    return mime_type


async def predict_image(contents: bytes) -> DiseasePredictionResponse:
    if len(contents) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Image must be 10 MB or smaller.")
    return await call_gemini(contents, get_image_mime_type(contents))


async def call_gemini(contents: bytes, mime_type: str) -> DiseasePredictionResponse:
    if not settings.GEMINI_API_KEY:
        raise HTTPException(
            status_code=503,
            detail="Vision model service is not configured. Please check the backend configuration.",
        )

    endpoint = (
        "https://generativelanguage.googleapis.com/v1beta/"
        f"models/{settings.GEMINI_MODEL}:generateContent"
    )
    request_body = {
        "systemInstruction": {"parts": [{"text": GEMINI_SYSTEM_PROMPT}]},
        "contents": [
            {
                "parts": [
                    {
                        "text": (
                            "Examine this image for plant disease. Return JSON with plantType, disease, "
                            "scientificName, confidence (0-100 estimate), predictionStatus, isConfident, "
                            "cause, visibleSymptoms, preventiveMeasures, alternatives (up to two), "
                            "and isLeafImage. Use 'Unable to determine' instead of guessing when evidence "
                            "is inadequate. Keep advice cautious and specific to what is visible."
                        )
                    },
                    {
                        "inlineData": {
                            "mimeType": mime_type,
                            "data": base64.b64encode(contents).decode("ascii"),
                        }
                    },
                ]
            }
        ],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": GEMINI_RESPONSE_SCHEMA,
            "temperature": 0.1,
            "maxOutputTokens": 8192,
        },
    }

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                endpoint,
                headers={"x-goog-api-key": settings.GEMINI_API_KEY},
                json=request_body,
            )
    except httpx.TimeoutException as error:
        raise HTTPException(status_code=504, detail="Image analysis timed out.") from error
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail="Could not connect to the vision service.") from error

    if response.status_code >= 400:
        raise HTTPException(
            status_code=502,
            detail=f"Vision model service returned HTTP {response.status_code}. Please check service availability.",
        )

    try:
        response_data = response.json()
        response_text = response_data["candidates"][0]["content"]["parts"][0]["text"]
        analysis = GeminiLeafAnalysis.model_validate(json.loads(response_text))
    except (KeyError, IndexError, TypeError, ValueError, ValidationError) as error:
        raise HTTPException(status_code=502, detail="Vision model returned an invalid disease analysis format.") from error

    if not math.isfinite(analysis.confidence):
        raise HTTPException(status_code=502, detail="Vision model returned an invalid confidence estimate.")

    return DiseasePredictionResponse(
        name=f"{analysis.plantType} - {analysis.disease}",
        scientificName=analysis.scientificName,
        confidence=analysis.confidence,
        cause=analysis.cause,
        preventiveMeasures=analysis.preventiveMeasures,
        plantType=analysis.plantType,
        predictionStatus=analysis.predictionStatus,
        isConfident=analysis.isConfident,
        alternatives=[item.model_dump() for item in analysis.alternatives[:2]],
        visibleSymptoms=analysis.visibleSymptoms,
        isLeafImage=analysis.isLeafImage,
    )


@router.post("/predict-disease", response_model=DiseasePredictionResponse)
async def predict_disease(file: UploadFile = File(...)):
    try:
        contents = await file.read()
    except Exception as error:
        raise HTTPException(status_code=400, detail="Could not read uploaded image.") from error
    return await predict_image(contents)


@router.post("/predict-disease-json", response_model=DiseasePredictionResponse)
async def predict_disease_from_url(request: ImageUrlPredictRequest):
    contents = await fetch_image_from_url(request.image_url)
    return await predict_image(contents)
