"""
advisor/stt_service.py — Switchable Audio Speech-to-Text Service (Phase 3A).

Providers (via settings.STT_PROVIDER):
  - "gemini_audio" (default): Vertex AI Gemini via settings.get_genai_client()
  - "cloud_stt_chirp3": Google Cloud Speech-to-Text V2 Chirp 3 (en-IN, hi-IN, kn-IN, mr-IN, pa-Guru-IN)

Privacy & Safety Rules:
  - Enforces 500 B <= len(audio_bytes) <= 5 MB
  - Zero-Echo prompt (strict Pydantic schema; ZERO example farmer sentences in prompt)
  - Never logs or persists raw audio bytes; clears transient buffers in `finally:` blocks
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Literal

from google.genai import types
from pydantic import BaseModel, Field

from app.config import settings

logger = logging.getLogger(__name__)

MIN_AUDIO_BYTES = 500
MAX_AUDIO_BYTES = 5 * 1024 * 1024

STT_V2_BCP47_MAP: dict[str, str] = {
    "en": "en-IN",
    "hi": "hi-IN",
    "kn": "kn-IN",
    "mr": "mr-IN",
    "pa": "pa-Guru-IN",
}

_SUPPORTED_HINTS = frozenset({"en", "hi", "kn", "mr", "pa"})


class SttTranscription(BaseModel):
    """Strict structured STT response schema (Zero-Echo prompt)."""

    transcript: str = Field(
        default="",
        description="Verbatim transcription of spoken words, or empty string if silence/unintelligible.",
    )
    detected_language: Literal["en", "kn", "hi", "mr", "pa", "unknown"] = Field(
        default="unknown",
        description="Primary spoken language code detected in the audio.",
    )
    audio_confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Estimated acoustic clarity and transcription confidence between 0.0 and 1.0.",
    )
    is_silence_or_noise: bool = Field(
        default=False,
        description="True when the recording contains only silence, static, or non-speech background noise.",
    )


@dataclass(frozen=True)
class SttResult:
    transcript: str
    detected_language: str
    audio_confidence: float
    is_silence_or_noise: bool
    provider: str
    model: str
    latency_ms: float
    mime_type: str
    warning: str | None = None


def _build_zero_echo_prompt(language_hint: str) -> str:
    """
    Build a strictly structural STT prompt with zero example utterances/sentences
    so Gemini never echoes prompt examples during silence or noisy audio.
    """
    hint = language_hint if language_hint in _SUPPORTED_HINTS else "unknown"
    return (
        "Transcribe the spoken user audio verbatim into the JSON response schema.\n"
        f"Language prior hint (use only as a weak prior; report the actual spoken language in detected_language): {hint}.\n"
        "Script rules: write Kannada in Kannada script, Hindi and Marathi in Devanagari script, "
        "Punjabi in Gurmukhi script, and English words or measurements in Latin script with ASCII digits.\n"
        "If the clip contains only silence, breathing, or background noise with no clear speech, "
        "set is_silence_or_noise=true, audio_confidence<=0.2, and transcript=\"\".\n"
        "Do not translate, summarize, or answer the speaker."
    )


def _transcribe_with_gemini(
    audio_bytes: bytes,
    *,
    mime_type: str,
    language_hint: str,
) -> SttResult:
    client = settings.get_genai_client()
    model_name = settings.GEMINI_MODEL
    prompt = _build_zero_echo_prompt(language_hint)
    t0 = time.perf_counter()

    buf = bytearray(audio_bytes)
    try:
        response = client.models.generate_content(
            model=model_name,
            contents=[
                types.Part.from_bytes(data=bytes(buf), mime_type=mime_type),
                prompt,
            ],
            config=types.GenerateContentConfig(
                http_options=types.HttpOptions(timeout=12000),
                temperature=0.0,
                max_output_tokens=256,
                thinking_config=settings.build_thinking_config("minimal"),
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                response_mime_type="application/json",
                response_schema=SttTranscription,
            ),
        )
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        parsed = SttTranscription.model_validate_json(response.text)
        transcript = parsed.transcript.strip()
        is_noise = bool(parsed.is_silence_or_noise or not transcript)
        conf = float(parsed.audio_confidence)
        if not transcript:
            conf = min(conf, 0.2)
        return SttResult(
            transcript=transcript,
            detected_language=parsed.detected_language,
            audio_confidence=conf,
            is_silence_or_noise=is_noise,
            provider="gemini_audio",
            model=model_name,
            latency_ms=latency_ms,
            mime_type=mime_type,
        )
    finally:
        for i in range(len(buf)):
            buf[i] = 0
        buf.clear()


def _transcribe_with_cloud_chirp3(
    audio_bytes: bytes,
    *,
    mime_type: str,
    language_hint: str,
) -> SttResult:
    from google.api_core.client_options import ClientOptions
    from google.cloud.speech_v2 import SpeechClient
    from google.cloud.speech_v2.types import cloud_speech

    hint = language_hint if language_hint in STT_V2_BCP47_MAP else "en"
    bcp47 = STT_V2_BCP47_MAP[hint]
    location = settings.CLOUD_STT_LOCATION
    endpoint = f"{location}-speech.googleapis.com" if location != "global" else "speech.googleapis.com"

    client = SpeechClient(client_options=ClientOptions(api_endpoint=endpoint))
    recognizer = f"projects/{settings.GOOGLE_CLOUD_PROJECT}/locations/{location}/recognizers/_"

    t0 = time.perf_counter()
    buf = bytearray(audio_bytes)
    try:
        req = cloud_speech.RecognizeRequest(
            recognizer=recognizer,
            config=cloud_speech.RecognitionConfig(
                auto_decoding_config=cloud_speech.AutoDetectDecodingConfig(),
                language_codes=[bcp47],
                model="chirp_3",
            ),
            content=bytes(buf),
        )
        resp = client.recognize(request=req, timeout=8.0)
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        parts: list[str] = []
        confs: list[float] = []
        for res in getattr(resp, "results", []) or []:
            alts = getattr(res, "alternatives", []) or []
            if alts:
                parts.append(str(alts[0].transcript or "").strip())
                if getattr(alts[0], "confidence", 0.0):
                    confs.append(float(alts[0].confidence))

        transcript = " ".join(p for p in parts if p).strip()
        is_noise = not bool(transcript)
        avg_conf = (sum(confs) / len(confs)) if confs else (0.85 if transcript else 0.15)
        return SttResult(
            transcript=transcript,
            detected_language=hint if transcript else "unknown",
            audio_confidence=round(min(1.0, max(0.0, avg_conf)), 3),
            is_silence_or_noise=is_noise,
            provider="cloud_stt_chirp3",
            model="chirp_3",
            latency_ms=latency_ms,
            mime_type=mime_type,
        )
    finally:
        for i in range(len(buf)):
            buf[i] = 0
        buf.clear()


def transcribe_audio(
    audio_bytes: bytes,
    *,
    mime_type: str,
    language_hint: str = "en",
) -> SttResult:
    """
    Transcribe raw audio bytes in memory via configured `STT_PROVIDER`.
    Never logs raw audio or base64 data.
    """
    if len(audio_bytes) < MIN_AUDIO_BYTES or len(audio_bytes) > MAX_AUDIO_BYTES:
        raise ValueError(
            f"Audio byte size {len(audio_bytes)} outside allowed range [{MIN_AUDIO_BYTES}, {MAX_AUDIO_BYTES}]."
        )

    provider = settings.STT_PROVIDER
    hint = language_hint.strip().lower() if language_hint else "en"
    if hint not in _SUPPORTED_HINTS:
        hint = "en"

    if provider == "cloud_stt_chirp3":
        return _transcribe_with_cloud_chirp3(audio_bytes, mime_type=mime_type, language_hint=hint)
    return _transcribe_with_gemini(audio_bytes, mime_type=mime_type, language_hint=hint)
