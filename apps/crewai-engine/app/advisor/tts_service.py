"""
advisor/tts_service.py — Hardened Cloud Text-to-Speech Chirp 3: HD Service (Phase 3A).

Rules:
  - Uses Google Cloud Text-to-Speech Chirp 3: HD voices (`Aoede`) via ADC (`TTS_PROVIDER=cloud_tts_chirp3`)
  - Strict language -> voice map:
      en -> en-IN-Chirp3-HD-Aoede (GA)
      hi -> hi-IN-Chirp3-HD-Aoede (GA)
      kn -> kn-IN-Chirp3-HD-Aoede (GA)
      mr -> mr-IN-Chirp3-HD-Aoede (GA)
      pa -> pa-IN-Chirp3-HD-Aoede (Preview, gated by TTS_ALLOW_PREVIEW_PA)
  - NEVER falls back to en-IN for non-English scripts
  - Hard 3.0s timeout + graceful `text_only` degradation (`audio_base64=None`)
  - Caps text to 2-3 sentences / 600 chars / < 4800 UTF-8 bytes and enforces `daily_tts_char_cap`
"""

from __future__ import annotations

import base64
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from google.cloud import texttospeech

from app.config import settings
from app.security.voice_guards import (
    check_runtime_voice_budget,
    record_runtime_voice_usage,
)
from app.transactions import utc_now

logger = logging.getLogger(__name__)

MAX_TTS_SENTENCES = 3
MAX_TTS_CHARS = 600
MAX_TTS_UTF8_BYTES = 4800

GA_CHIRP3_VOICES: dict[str, tuple[str, str]] = {
    "en": ("en-IN", "en-IN-Chirp3-HD-Aoede"),
    "hi": ("hi-IN", "hi-IN-Chirp3-HD-Aoede"),
    "kn": ("kn-IN", "kn-IN-Chirp3-HD-Aoede"),
    "mr": ("mr-IN", "mr-IN-Chirp3-HD-Aoede"),
}

PA_PREVIEW_VOICE: tuple[str, str] = ("pa-IN", "pa-IN-Chirp3-HD-Aoede")

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।])\s+")
_TTS_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="kisaansaathi-tts")


@dataclass(frozen=True)
class TtsResult:
    audio_base64: str | None
    audio_mime_type: str | None
    tts_provider: str
    tts_status: str  # "ok" | "text_only"
    voice_name: str | None
    latency_ms: float
    chars_billed: int = 0
    warning: str | None = None


def cap_spoken_text(text: str) -> str:
    """
    Enforce <= 3 crisp sentences, <= 600 chars, and < 4800 UTF-8 bytes for Cloud TTS Chirp 3: HD.
    """
    cleaned = " ".join((text or "").split()).strip()
    if not cleaned:
        return ""

    sentences = _SENTENCE_SPLIT_RE.split(cleaned)
    if len(sentences) > MAX_TTS_SENTENCES:
        cleaned = " ".join(sentences[:MAX_TTS_SENTENCES]).strip()

    if len(cleaned) > MAX_TTS_CHARS:
        cleaned = cleaned[: MAX_TTS_CHARS - 1].rsplit(" ", 1)[0].strip() or cleaned[:MAX_TTS_CHARS]

    encoded = cleaned.encode("utf-8")
    while len(encoded) > MAX_TTS_UTF8_BYTES and len(cleaned) > 1:
        cleaned = cleaned[:-10].rstrip()
        encoded = cleaned.encode("utf-8")
    return cleaned


def _resolve_voice(language: str) -> tuple[str, str] | None:
    norm = (language or "").strip().lower()
    if norm in GA_CHIRP3_VOICES:
        return GA_CHIRP3_VOICES[norm]
    if norm == "pa" and settings.TTS_ALLOW_PREVIEW_PA:
        return PA_PREVIEW_VOICE
    # Strict policy: NEVER fall back to en-IN for unsupported or disabled non-English languages
    return None


def _synthesize_sync(text: str, lang_code: str, voice_name: str, timeout_s: float) -> bytes:
    client = texttospeech.TextToSpeechClient()
    resp = client.synthesize_speech(
        input=texttospeech.SynthesisInput(text=text),
        voice=texttospeech.VoiceSelectionParams(language_code=lang_code, name=voice_name),
        audio_config=texttospeech.AudioConfig(audio_encoding=texttospeech.AudioEncoding.MP3),
        timeout=timeout_s,
    )
    return bytes(resp.audio_content or b"")


def synthesize_spoken_text(
    spoken_text: str,
    *,
    language: str,
    db: Any | None = None,
    now: datetime | None = None,
) -> TtsResult:
    """
    Synthesize pre-validated advisory `spoken_text` via Cloud TTS Chirp 3: HD.
    Returns `TtsResult(audio_base64=None, tts_status="text_only", ...)` on unsupported locale,
    preview failure, or 3.0s timeout (never falling back to en-IN).
    """
    current = now or utc_now()
    provider = settings.TTS_PROVIDER
    timeout_s = settings.TTS_TIMEOUT_SECONDS
    capped = cap_spoken_text(spoken_text)

    if not capped:
        return TtsResult(
            audio_base64=None,
            audio_mime_type=None,
            tts_provider=provider,
            tts_status="text_only",
            voice_name=None,
            latency_ms=0.0,
            chars_billed=0,
            warning="EMPTY_SPOKEN_TEXT",
        )

    voice_spec = _resolve_voice(language)
    if voice_spec is None:
        return TtsResult(
            audio_base64=None,
            audio_mime_type=None,
            tts_provider=provider,
            tts_status="text_only",
            voice_name=None,
            latency_ms=0.0,
            chars_billed=0,
            warning=f"UNSUPPORTED_TTS_LANGUAGE:{language}",
        )

    lang_code, voice_name = voice_spec
    if db is not None:
        check_runtime_voice_budget(db, now=current, tts_chars_needed=len(capped))

    t0 = time.perf_counter()
    try:
        future = _TTS_EXECUTOR.submit(_synthesize_sync, capped, lang_code, voice_name, timeout_s)
        audio_bytes = future.result(timeout=timeout_s)
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if not audio_bytes:
            return TtsResult(
                audio_base64=None,
                audio_mime_type=None,
                tts_provider=provider,
                tts_status="text_only",
                voice_name=voice_name,
                latency_ms=latency_ms,
                chars_billed=0,
                warning="EMPTY_TTS_AUDIO",
            )

        if db is not None:
            record_runtime_voice_usage(db, now=current, tts_chars_delta=len(capped))

        b64 = base64.b64encode(audio_bytes).decode("ascii")
        return TtsResult(
            audio_base64=b64,
            audio_mime_type="audio/mpeg",
            tts_provider=provider,
            tts_status="ok",
            voice_name=voice_name,
            latency_ms=latency_ms,
            chars_billed=len(capped),
        )
    except FutureTimeoutError:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        logger.warning("Cloud TTS timed out after %.2fs for voice=%s", timeout_s, voice_name)
        return TtsResult(
            audio_base64=None,
            audio_mime_type=None,
            tts_provider=provider,
            tts_status="text_only",
            voice_name=voice_name,
            latency_ms=latency_ms,
            chars_billed=0,
            warning="TTS_TIMEOUT",
        )
    except Exception as exc:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        logger.warning("Cloud TTS failed for voice=%s: %s", voice_name, type(exc).__name__)
        return TtsResult(
            audio_base64=None,
            audio_mime_type=None,
            tts_provider=provider,
            tts_status="text_only",
            voice_name=voice_name,
            latency_ms=latency_ms,
            chars_billed=0,
            warning="TTS_UNAVAILABLE",
        )
