"""
security/voice_guards.py — Sub-Phase 3A Security, Budget, Magic-Byte & EXIF Guards.

Implements:
  - Mandatory Firebase App Check verification on voice, TTS, and SHC upload endpoints
    (never silently bypassed in production when K_SERVICE or ENVIRONMENT=production is set)
  - Layered per-UID and per-IP (hashed client IP from leftmost X-Forwarded-For hop) rate limits
  - Firestore `config/runtime` kill switch & daily caps (30s in-memory TTL cache + atomic increments)
  - Container magic-byte inspection for audio (WebM, Ogg, MP4/M4A, WAV, MP3) and images (JPEG, PNG, WebP)
  - In-memory Pillow re-encoding to strip all EXIF / GPS metadata on SHC uploads
"""

from __future__ import annotations

import hashlib
import io
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import Header, HTTPException, Request
from PIL import Image, ImageOps

import app.security as security_pkg
from app.config import settings
from app.rate_limit import enforce_rate_limit
from app.transactions import run_in_transaction, utc_now

IST = timezone(timedelta(hours=5, minutes=30))

MIN_AUDIO_BYTES = 500
MAX_AUDIO_BYTES = 5 * 1024 * 1024  # 5 MB
MIN_IMAGE_BYTES = 64
MAX_IMAGE_BYTES = 8 * 1024 * 1024  # 8 MB

RUNTIME_CACHE_TTL_SECONDS = 30.0
DEFAULT_DAILY_VOICE_TURN_CAP = 500
DEFAULT_DAILY_TTS_CHAR_CAP = 150_000

_AUDIO_MIME_ALIASES = {
    "audio/webm": "audio/webm",
    "video/webm": "audio/webm",
    "audio/ogg": "audio/ogg",
    "application/ogg": "audio/ogg",
    "audio/mp4": "audio/mp4",
    "video/mp4": "audio/mp4",
    "audio/m4a": "audio/mp4",
    "audio/x-m4a": "audio/mp4",
    "audio/wav": "audio/wav",
    "audio/x-wav": "audio/wav",
    "audio/wave": "audio/wav",
    "audio/mpeg": "audio/mpeg",
    "audio/mp3": "audio/mpeg",
}

_IMAGE_MIME_ALIASES = {
    "image/jpeg": "image/jpeg",
    "image/jpg": "image/jpeg",
    "image/png": "image/png",
    "image/webp": "image/webp",
}

_RUNTIME_CACHE_LOCK = threading.Lock()
_RUNTIME_CACHE: dict[int, tuple[float, dict[str, Any]]] = {}


@dataclass(frozen=True)
class RuntimeVoiceCaps:
    voice_enabled: bool
    daily_voice_turn_cap: int
    daily_tts_char_cap: int
    daily_voice_turns_used: int
    daily_tts_chars_used: int
    usage_date_ist: str


def is_production_runtime() -> bool:
    """Return True when running in Cloud Run (`K_SERVICE`) or explicit production env."""
    if os.environ.get("K_SERVICE", "").strip():
        return True
    return os.environ.get("ENVIRONMENT", "").strip().lower() == "production"


def verify_voice_app_check(x_firebase_appcheck: str | None) -> dict[str, Any] | None:
    """
    Verify X-Firebase-AppCheck via Firebase Admin SDK.
    Never silently bypasses when `is_production_runtime()` is True or `APP_CHECK_ENFORCED=true`.
    """
    if not is_production_runtime() and not settings.APP_CHECK_ENFORCED:
        return None
    if not x_firebase_appcheck or not x_firebase_appcheck.strip():
        raise HTTPException(status_code=401, detail="Missing X-Firebase-AppCheck header.")
    try:
        return security_pkg.verify_app_check_token(x_firebase_appcheck.strip())
    except Exception as exc:
        raise HTTPException(status_code=403, detail="Invalid or expired App Check token.") from exc


def require_voice_app_check(
    x_firebase_appcheck: str | None = Header(default=None, alias="X-Firebase-AppCheck"),
) -> dict[str, Any] | None:
    """FastAPI dependency enforcing Firebase App Check on voice, TTS, and SHC endpoints."""
    return verify_voice_app_check(x_firebase_appcheck)


def extract_client_ip(request: Request | None) -> str:
    """Extract client IP using leftmost X-Forwarded-For hop, falling back to socket peer."""
    if request is None:
        return "unknown"
    xff = request.headers.get("x-forwarded-for") or request.headers.get("X-Forwarded-For")
    if xff:
        leftmost = xff.split(",", 1)[0].strip()
        if leftmost:
            return leftmost
    if request.client and request.client.host:
        return str(request.client.host)
    return "unknown"


def hash_client_ip(ip_addr: str) -> str:
    """Return irreversible short SHA-256 hash so raw client IP is never written to Firestore."""
    return hashlib.sha256(ip_addr.strip().encode("utf-8")).hexdigest()[:24]


def enforce_voice_rate_limits(
    *,
    uid: str,
    request: Request | None,
    db: Any,
    now: datetime | None = None,
    bucket_tag: str = "voice",
    uid_limit: int | None = None,
    ip_limit: int | None = None,
) -> None:
    """Enforce both per-UID and hashed per-IP sliding-window limits in `rate_limits/{bucket}`."""
    current = now or utc_now()
    eff_uid_limit = uid_limit or settings.VOICE_UID_RATE_LIMIT_PER_MIN
    eff_ip_limit = ip_limit or settings.VOICE_IP_RATE_LIMIT_PER_MIN

    enforce_rate_limit(
        bucket_prefix=f"{bucket_tag}_uid",
        subject_id=uid,
        limit=eff_uid_limit,
        window_seconds=60,
        db=db,
        now=current,
    )
    ip_hash = hash_client_ip(extract_client_ip(request))
    enforce_rate_limit(
        bucket_prefix=f"{bucket_tag}_ip",
        subject_id=ip_hash,
        limit=eff_ip_limit,
        window_seconds=60,
        db=db,
        now=current,
    )


def clear_runtime_config_cache() -> None:
    """Clear in-memory `config/runtime` 30s TTL cache (used by tests & writes)."""
    with _RUNTIME_CACHE_LOCK:
        _RUNTIME_CACHE.clear()


def _today_ist_str(now: datetime) -> str:
    aware = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    return aware.astimezone(IST).date().isoformat()


def _parse_runtime_caps(raw: dict[str, Any], ist_day: str) -> RuntimeVoiceCaps:
    stored_day = str(raw.get("voice_usage_date") or "")
    same_day = stored_day == ist_day
    voice_enabled = bool(raw.get("voice_enabled", True)) and not bool(raw.get("llm_kill_switch", False))
    return RuntimeVoiceCaps(
        voice_enabled=voice_enabled,
        daily_voice_turn_cap=max(0, int(raw.get("daily_voice_turn_cap", DEFAULT_DAILY_VOICE_TURN_CAP))),
        daily_tts_char_cap=max(0, int(raw.get("daily_tts_char_cap", DEFAULT_DAILY_TTS_CHAR_CAP))),
        daily_voice_turns_used=max(0, int(raw.get("daily_voice_turns_used", 0))) if same_day else 0,
        daily_tts_chars_used=max(0, int(raw.get("daily_tts_chars_used", 0))) if same_day else 0,
        usage_date_ist=ist_day,
    )


def get_runtime_voice_caps(
    db: Any,
    *,
    now: datetime | None = None,
    bypass_cache: bool = False,
) -> RuntimeVoiceCaps:
    """Read `config/runtime` with a 30s in-memory TTL cache."""
    current = now or utc_now()
    ist_day = _today_ist_str(current)
    db_key = id(db)
    mono_now = time.monotonic()

    if not bypass_cache:
        with _RUNTIME_CACHE_LOCK:
            cached = _RUNTIME_CACHE.get(db_key)
            if cached is not None and (mono_now - cached[0]) < RUNTIME_CACHE_TTL_SECONDS:
                return _parse_runtime_caps(cached[1], ist_day)

    snap = db.collection("config").document("runtime").get()
    raw = dict(snap.to_dict() or {}) if snap.exists else {}
    with _RUNTIME_CACHE_LOCK:
        _RUNTIME_CACHE[db_key] = (mono_now, raw)
    return _parse_runtime_caps(raw, ist_day)


def check_runtime_voice_budget(
    db: Any,
    *,
    now: datetime | None = None,
    check_voice_turn: bool = False,
    tts_chars_needed: int = 0,
) -> RuntimeVoiceCaps:
    """
    Verify global kill switch (`voice_enabled`) and daily caps before invoking Vertex STT or Cloud TTS.
    Raises HTTP 503 with a text-only fallback hint when tripped.
    """
    current = now or utc_now()
    caps = get_runtime_voice_caps(db, now=current)

    if not caps.voice_enabled:
        raise HTTPException(
            status_code=503,
            detail="Voice advisor is temporarily paused for maintenance. Please type your question for text advice.",
        )
    if check_voice_turn and caps.daily_voice_turns_used >= caps.daily_voice_turn_cap:
        raise HTTPException(
            status_code=503,
            detail="Daily voice capacity reached. Please type your question for instant text advice.",
        )
    if tts_chars_needed > 0 and (caps.daily_tts_chars_used + tts_chars_needed) > caps.daily_tts_char_cap:
        raise HTTPException(
            status_code=503,
            detail="Daily spoken audio budget reached. Text advisory remains available.",
        )
    return caps


def record_runtime_voice_usage(
    db: Any,
    *,
    now: datetime | None = None,
    voice_turns_delta: int = 0,
    tts_chars_delta: int = 0,
) -> RuntimeVoiceCaps:
    """Atomically increment daily voice turn / TTS char counters on `config/runtime` and refresh cache."""
    current = now or utc_now()
    ist_day = _today_ist_str(current)
    runtime_ref = db.collection("config").document("runtime")

    def _txn(txn: Any) -> dict[str, Any]:
        snap = runtime_ref.get(transaction=txn)
        raw = dict(snap.to_dict() or {}) if snap.exists else {}
        same_day = str(raw.get("voice_usage_date") or "") == ist_day

        turns_used = int(raw.get("daily_voice_turns_used", 0)) if same_day else 0
        chars_used = int(raw.get("daily_tts_chars_used", 0)) if same_day else 0

        turns_cap = int(raw.get("daily_voice_turn_cap", DEFAULT_DAILY_VOICE_TURN_CAP))
        chars_cap = int(raw.get("daily_tts_char_cap", DEFAULT_DAILY_TTS_CHAR_CAP))

        if not bool(raw.get("voice_enabled", True)) or bool(raw.get("llm_kill_switch", False)):
            raise HTTPException(
                status_code=503,
                detail="Voice advisor is temporarily paused for maintenance. Please type your question for text advice.",
            )
        if voice_turns_delta > 0 and (turns_used + voice_turns_delta) > turns_cap:
            raise HTTPException(
                status_code=503,
                detail="Daily voice capacity reached. Please type your question for instant text advice.",
            )
        if tts_chars_delta > 0 and (chars_used + tts_chars_delta) > chars_cap:
            raise HTTPException(
                status_code=503,
                detail="Daily spoken audio budget reached. Text advisory remains available.",
            )

        updated = dict(raw)
        updated.setdefault("voice_enabled", True)
        updated.setdefault("daily_voice_turn_cap", turns_cap)
        updated.setdefault("daily_tts_char_cap", chars_cap)
        updated["voice_usage_date"] = ist_day
        updated["daily_voice_turns_used"] = turns_used + max(0, voice_turns_delta)
        updated["daily_tts_chars_used"] = chars_used + max(0, tts_chars_delta)
        updated["updated_at"] = current
        txn.set(runtime_ref, updated, merge=True) if snap.exists else txn.set(runtime_ref, updated)
        return updated

    updated_doc = run_in_transaction(db, _txn)
    with _RUNTIME_CACHE_LOCK:
        _RUNTIME_CACHE[id(db)] = (time.monotonic(), updated_doc)
    return _parse_runtime_caps(updated_doc, ist_day)


def _normalize_declared_mime(declared_mime: str | None, aliases: dict[str, str]) -> str | None:
    if not declared_mime:
        return None
    base = declared_mime.split(";", 1)[0].strip().lower()
    if not base or base == "application/octet-stream":
        return None
    return aliases.get(base, base)


def inspect_audio_magic_bytes(raw_bytes: bytes, declared_mime: str | None = None) -> tuple[str, str]:
    """
    Validate uploaded audio byte size (`500 B <= len <= 5 MB`) and inspect binary container magic bytes.
    Returns `(canonical_mime_type, file_extension)`. Never trusts Content-Type headers alone.
    """
    if len(raw_bytes) < MIN_AUDIO_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"Audio recording too short ({len(raw_bytes)} bytes; minimum {MIN_AUDIO_BYTES} bytes).",
        )
    if len(raw_bytes) > MAX_AUDIO_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Audio recording exceeds {MAX_AUDIO_BYTES // (1024 * 1024)} MB limit.",
        )

    detected: tuple[str, str] | None = None
    if raw_bytes.startswith(b"\x1a\x45\xdf\xa3"):
        detected = ("audio/webm", ".webm")
    elif raw_bytes.startswith(b"OggS"):
        detected = ("audio/ogg", ".ogg")
    elif len(raw_bytes) >= 12 and raw_bytes[4:8] == b"ftyp":
        detected = ("audio/mp4", ".m4a")
    elif len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WAVE":
        detected = ("audio/wav", ".wav")
    elif raw_bytes.startswith(b"ID3") or (len(raw_bytes) >= 2 and raw_bytes[0] == 0xFF and (raw_bytes[1] & 0xE0) == 0xE0):
        detected = ("audio/mpeg", ".mp3")

    if detected is None:
        raise HTTPException(
            status_code=400,
            detail="Unsupported audio container or invalid magic bytes. Allowed: WebM, Ogg, MP4/M4A, WAV, MP3.",
        )

    norm_declared = _normalize_declared_mime(declared_mime, _AUDIO_MIME_ALIASES)
    if norm_declared is not None and norm_declared != detected[0]:
        raise HTTPException(
            status_code=400,
            detail=f"Declared Content-Type '{norm_declared}' does not match binary audio header '{detected[0]}'.",
        )
    return detected


def inspect_and_strip_image_exif(
    raw_bytes: bytes,
    declared_mime: str | None = None,
) -> tuple[bytes, str]:
    """
    Validate SHC image magic bytes (JPEG/PNG/WebP), re-encode in memory via Pillow to
    strip all EXIF/GPS/XMP metadata, and return `(clean_image_bytes, clean_mime)`.
    """
    if len(raw_bytes) < MIN_IMAGE_BYTES:
        raise HTTPException(status_code=400, detail="Uploaded SHC image is empty or corrupted.")
    if len(raw_bytes) > MAX_IMAGE_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"SHC image exceeds {MAX_IMAGE_BYTES // (1024 * 1024)} MB limit.",
        )

    detected: tuple[str, str] | None = None
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        detected = ("image/jpeg", "JPEG")
    elif raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        detected = ("image/png", "PNG")
    elif len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        detected = ("image/webp", "WEBP")

    if detected is None:
        raise HTTPException(
            status_code=400,
            detail="Unsupported image format or invalid magic bytes. Allowed: JPEG, PNG, WebP.",
        )

    norm_declared = _normalize_declared_mime(declared_mime, _IMAGE_MIME_ALIASES)
    if norm_declared is not None and norm_declared != detected[0]:
        raise HTTPException(
            status_code=400,
            detail=f"Declared image Content-Type '{norm_declared}' does not match magic bytes '{detected[0]}'.",
        )

    src_img: Image.Image | None = None
    transposed: Image.Image | None = None
    clean_img: Image.Image | None = None
    out_buf = io.BytesIO()
    try:
        try:
            with Image.open(io.BytesIO(raw_bytes)) as check_img:
                check_img.verify()
            src_img = Image.open(io.BytesIO(raw_bytes))
            src_img.load()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Corrupted or unreadable SHC image file.") from exc

        transposed = ImageOps.exif_transpose(src_img)
        target_fmt = detected[1]
        if target_fmt == "JPEG":
            converted = transposed.convert("RGB") if transposed.mode != "RGB" else transposed
        elif target_fmt == "WEBP":
            converted = transposed.convert("RGBA") if transposed.mode not in ("RGB", "RGBA") else transposed
        else:
            converted = transposed.convert("RGBA") if transposed.mode not in ("RGB", "RGBA", "L") else transposed

        clean_img = Image.new(converted.mode, converted.size)
        clean_img.paste(converted)

        save_kwargs: dict[str, Any] = {}
        if target_fmt == "JPEG":
            save_kwargs = {"quality": 92, "optimize": True}
        elif target_fmt == "WEBP":
            save_kwargs = {"quality": 90}

        clean_img.save(out_buf, format=target_fmt, **save_kwargs)
        return out_buf.getvalue(), detected[0]
    finally:
        for img in (clean_img, transposed, src_img):
            if img is not None:
                try:
                    img.close()
                except Exception:
                    pass
        out_buf.close()
