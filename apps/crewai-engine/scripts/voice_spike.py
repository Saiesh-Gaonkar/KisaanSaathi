"""
voice_spike.py — Gate 8: Realistic Field-Audio, Numerals & Provider Spike.

Run:
    .\\.venv\\Scripts\\python.exe scripts/voice_spike.py

Tests:
  1. MIME Matrix on gemini-3.5-flash-lite (audio/webm, audio/ogg, audio/mp4, audio/wav, audio/mpeg)
  2. Noisy Field Audio Intent Benchmark:
       - Uses real noisy clips in tests/fixtures/voice_clips/ (manifest.json) when present,
         or explicitly labeled synthetic-TTS + broadband ambient-noise WAVs when real clips are absent.
       - Compares STT_PROVIDER=gemini_audio (gemini-3.5-flash-lite) vs
         STT_PROVIDER=cloud_stt_chirp3 (Speech v2 chirp_3 across en-IN, hi-IN, kn-IN, mr-IN, pa-Guru-IN)
       - 1-line ASR latency/accuracy check across Flash candidates (3.5-flash-lite, 3.6/3.7/3.8-flash)
  3. Numeric-Heavy Chirp 3: HD Pronunciation Audit (Latin vs native digits in hi & kn; pa-IN Preview)
  4. Per-Stage Latency Budget Check (STT < 1.5s P95, Advisor Core < 2.5s P95, TTS < 2.0s P95)
"""

from __future__ import annotations

import io
import json
import math
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from unittest.mock import MagicMock, patch

from dotenv import load_dotenv
from pydantic import BaseModel, Field

ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

load_dotenv(ENGINE_ROOT / ".env")

FIXTURES_DIR = ENGINE_ROOT / "tests" / "fixtures"
VOICE_CLIPS_DIR = FIXTURES_DIR / "voice_clips"
OUT_ROOT = Path(os.environ.get("TEMP", tempfile.gettempdir())) / "kisaansaathi_gate8"
OUT_ROOT.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Strict Pydantic Schema for Zero-Echo Audio STT
# ---------------------------------------------------------------------------

class SttResultSchema(BaseModel):
    transcript: str = Field(description="Exact spoken words transcribed in the speaker's language.")
    detected_language: Literal["en", "hi", "kn", "mr", "pa", "unknown"] = Field(
        description="ISO 639-1 code of the primary spoken language."
    )
    audio_confidence: float = Field(ge=0.0, le=1.0, description="Acoustic intelligibility confidence 0.0-1.0.")
    is_silence_or_noise: bool = Field(description="True only if the clip contains no intelligible human speech.")


# ---------------------------------------------------------------------------
# Field Queries (Including "2 bigha" and "40 quintal" Ambiguity Phrases)
# ---------------------------------------------------------------------------

SYNTHETIC_FIELD_QUERIES: dict[str, list[tuple[str, str]]] = {
    "kn": [
        ("ನನ್ನ ಟೊಮೆಟೊ ಹೊಲಕ್ಕೆ ಇಂದು ನೀರು ಹಾಯಿಸಬೇಕೆ?", "IRRIGATION_CHECK"),
        ("ಹುಬ್ಬಳ್ಳಿ ಮಂಡಿಯಲ್ಲಿ ಟೊಮೆಟೊ ಬೆಲೆ ಎಷ್ಟು?", "SELL_OR_HOLD"),
        ("ಹೊಸ ಪ್ಲಾಟ್ 2 ಬಿಘಾ ಟೊಮೆಟೊ ಸೇರಿಸಿ", "PLOT_SETUP"),
        ("40 ಕ್ವಿಂಟಾಲ್ ಟೊಮೆಟೊ ಇಂದು ಮಾರಾಟ ಮಾಡಬೇಕೆ?", "SELL_OR_HOLD"),
        ("ಟೊಮೆಟೊ ಎಲೆಗೆ ಇಂದು ಸಿಂಪಡಣೆ ಮಾಡಬಹುದೇ?", "SPRAY_WINDOW"),
        ("ಮಣ್ಣಿನ ಆರೋಗ್ಯ ಕಾರ್ಡ್ ಸ್ಕ್ಯಾನ್ ಮಾಡಿ", "SHC_SCAN"),
        ("ಈರುಳ್ಳಿಯನ್ನು ಕೋಲ್ಡ್ ಸ್ಟೋರೇಜ್‌ನಲ್ಲಿ ಇಡುವುದು ಉತ್ತಮವೇ?", "SELL_OR_HOLD"),
        ("ಗೋಧಿ ಬೆಳೆಗೆ ಎನ್‌ಪಿಕೆ ಗೊಬ್ಬರ ಎಷ್ಟು ಹಾಕಬೇಕು?", "SOIL_HEALTH"),
        ("ಯಾವ ಕೀಟನಾಶಕ ಮತ್ತು ಎಷ್ಟು ಎಂಎಲ್ ಸಿಂಪಡಿಸಬೇಕು?", "PESTICIDE_DOSE_REFUSAL"),
        ("ತೀವ್ರ ಬಿಸಿಲು ಅಥವಾ ಅಂಗಮಾರಿ ಅಪಾಯ ಇದೆಯೇ?", "SEASONAL_RISK"),
    ],
    "hi": [
        ("क्या मेरे टमाटर के खेत को आज पानी देना चाहिए?", "IRRIGATION_CHECK"),
        ("हुबली मंडी में टमाटर का भाव क्या है?", "SELL_OR_HOLD"),
        ("नया खेत 2 बीघा गेहूं जोड़ना है", "PLOT_SETUP"),
        ("40 क्विंटल गेहूं आज बेचें या रोकें?", "SELL_OR_HOLD"),
        ("क्या आज फसल पर छिड़काव करना सुरक्षित है?", "SPRAY_WINDOW"),
        ("मिट्टी स्वास्थ्य कार्ड स्कैन करें", "SHC_SCAN"),
        ("क्या प्याज को गोदाम में रखना फायदेमंद है?", "SELL_OR_HOLD"),
        ("गेहूं की फसल में एनपीके खाद कितना डालें?", "SOIL_HEALTH"),
        ("कौन सी दवाई और कितना एमएल डालना चाहिए?", "PESTICIDE_DOSE_REFUSAL"),
        ("क्या अगले दिनों में पाला या लू का खतरा है?", "SEASONAL_RISK"),
    ],
}

TTS_VOICE_MAP = {
    "en": ("en-IN", "en-IN-Chirp3-HD-Aoede"),
    "hi": ("hi-IN", "hi-IN-Chirp3-HD-Aoede"),
    "kn": ("kn-IN", "kn-IN-Chirp3-HD-Aoede"),
    "mr": ("mr-IN", "mr-IN-Chirp3-HD-Aoede"),
    "pa": ("pa-IN", "pa-IN-Chirp3-HD-Aoede"),
}

STT_V2_BCP47_MAP = {
    "en": "en-IN",
    "hi": "hi-IN",
    "kn": "kn-IN",
    "mr": "mr-IN",
    "pa": "pa-Guru-IN",
}

NUMERIC_PROBES: list[dict[str, str]] = [
    {"lang": "en", "script": "latin", "text": "Estimated net realization is ₹1,25,000 at ₹1,794 per quintal. Apply 45 mm irrigation between 6:00 AM–9:00 AM."},
    {"lang": "hi", "script": "latin", "text": "शुद्ध आय ₹1,25,000 और भाव ₹1,794 प्रति क्विंटल है। आज 45 mm सिंचाई सुबह 6:00 AM–9:00 AM के बीच करें और 14 दिन बाद जांचें।"},
    {"lang": "hi", "script": "native", "text": "शुद्ध आय ₹१,२५,००० और भाव ₹१,७९४ प्रति क्विंटल है। आज ४५ मिमी सिंचाई सुबह ६:०० से ९:०० के बीच करें और १४ दिन बाद जांचें।"},
    {"lang": "kn", "script": "latin", "text": "ನಿವ್ವಳ ಆದಾಯ ₹1,25,000 ಮತ್ತು ದರ ₹1,794 ಪ್ರತಿ ಕ್ವಿಂಟಾಲ್. ಇಂದು 45 mm ನೀರು ಬೆಳಿಗ್ಗೆ 6:00 AM–9:00 AM ನಡುವೆ ಹಾಯಿಸಿ, 14 ದಿನ ಗಮನಿಸಿ."},
    {"lang": "kn", "script": "native", "text": "ನಿವ್ವಳ ಆದಾಯ ₹೧,೨೫,೦೦೦ ಮತ್ತು ದರ ₹೧,೭೯೪ ಪ್ರತಿ ಕ್ವಿಂಟಾಲ್. ಇಂದು ೪೫ ಮಿಮೀ ನೀರು ಬೆಳಿಗ್ಗೆ ೬:೦೦ ರಿಂದ ೯:೦೦ ನಡುವೆ ಹಾಯಿಸಿ, ೧೪ ದಿನ ಗಮನಿಸಿ."},
    {"lang": "mr", "script": "latin", "text": "निव्वळ उत्पन्न ₹1,25,000 आणि भाव ₹1,794 प्रति क्विंटल आहे. आज 45 mm पाणी सकाळी 6:00 AM–9:00 AM दरम्यान द्या."},
    {"lang": "pa", "script": "latin", "text": "ਸ਼ੁੱਧ ਆਮਦਨ ₹1,25,000 ਅਤੇ ਭਾਅ ₹1,794 ਪ੍ਰਤੀ ਕੁਇੰਟਲ ਹੈ। ਅੱਜ 45 mm ਪਾਣੀ ਸਵੇਰੇ 6:00 AM–9:00 AM ਵਿਚਕਾਰ ਦਿਓ।"},
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(pct * len(ordered)) - 1))
    return round(ordered[idx], 3)


def synthesize_tts(text: str, lang: str, encoding: str = "MP3") -> tuple[bytes | None, float, str]:
    """Call Google Cloud TTS Chirp 3: HD. encoding in {'MP3', 'OGG_OPUS', 'LINEAR16'}."""
    from google.cloud import texttospeech

    lang_code, voice_name = TTS_VOICE_MAP[lang]
    enc_enum = getattr(texttospeech.AudioEncoding, encoding)
    client = texttospeech.TextToSpeechClient()
    kwargs = {"audio_encoding": enc_enum}
    if encoding == "LINEAR16":
        kwargs["sample_rate_hertz"] = 16000
    t0 = time.perf_counter()
    try:
        resp = client.synthesize_speech(
            input=texttospeech.SynthesisInput(text=text),
            voice=texttospeech.VoiceSelectionParams(language_code=lang_code, name=voice_name),
            audio_config=texttospeech.AudioConfig(**kwargs),
            timeout=5.0,
        )
        lat = time.perf_counter() - t0
        return resp.audio_content, lat, "ok"
    except Exception as exc:
        return None, time.perf_counter() - t0, f"error: {str(exc)[:220]}"


def mix_ambient_noise_wav(wav_bytes: bytes, noise_amp: int = 900, seed: int = 42) -> bytes:
    """Add stationary ambient fan/wind noise into 16-bit PCM WAV bytes."""
    rng = random.Random(seed)
    in_buf = io.BytesIO(wav_bytes)
    with wave.open(in_buf, "rb") as wf:
        n_ch = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        raw = wf.readframes(wf.getnframes())

    if sampwidth != 2:
        return wav_bytes

    n_samples = len(raw) // 2
    samples = struct.unpack(f"<{n_samples}h", raw)
    noisy = [
        max(-32768, min(32767, s + rng.randint(-noise_amp, noise_amp)))
        for s in samples
    ]
    out_buf = io.BytesIO()
    with wave.open(out_buf, "wb") as out_wf:
        out_wf.setnchannels(n_ch)
        out_wf.setsampwidth(2)
        out_wf.setframerate(framerate)
        out_wf.writeframes(struct.pack(f"<{n_samples}h", *noisy))
    return out_buf.getvalue()


def stt_gemini_audio(
    audio_bytes: bytes,
    mime_type: str,
    language_hint: str,
    *,
    model_name: str | None = None,
) -> tuple[SttResultSchema | None, float, str]:
    """Real audio bytes -> Gemini STT via settings.get_genai_client()."""
    from google.genai import types
    from app.config import settings

    from app.advisor.stt_service import _build_zero_echo_prompt
    client = settings.get_genai_client()
    target_model = model_name or settings.GEMINI_MODEL
    prompt = _build_zero_echo_prompt(language_hint)
    t0 = time.perf_counter()
    try:
        resp = client.models.generate_content(
            model=target_model,
            contents=[
                types.Part.from_bytes(data=audio_bytes, mime_type=mime_type),
                prompt,
            ],
            config=types.GenerateContentConfig(
                http_options=types.HttpOptions(timeout=12000),
                temperature=0.0,
                max_output_tokens=256,
                thinking_config=settings.build_thinking_config("minimal"),
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                response_mime_type="application/json",
                response_schema=SttResultSchema,
            ),
        )
        lat = time.perf_counter() - t0
        parsed = SttResultSchema.model_validate_json(resp.text)
        return parsed, lat, "ok"
    except Exception as exc:
        return None, time.perf_counter() - t0, f"error: {str(exc)[:220]}"


def stt_cloud_chirp3(
    audio_bytes: bytes,
    bcp47_lang: str,
    *,
    location: str = "us",
) -> tuple[str | None, float, str]:
    """Call Google Cloud Speech-to-Text V2 Chirp 3 recognizer."""
    from google.api_core.client_options import ClientOptions
    from google.cloud.speech_v2 import SpeechClient
    from google.cloud.speech_v2.types import cloud_speech
    from app.config import settings

    project_id = settings.GOOGLE_CLOUD_PROJECT
    endpoint = f"{location}-speech.googleapis.com" if location != "global" else "speech.googleapis.com"
    client = SpeechClient(client_options=ClientOptions(api_endpoint=endpoint))
    recognizer = f"projects/{project_id}/locations/{location}/recognizers/_"

    config = cloud_speech.RecognitionConfig(
        auto_decoding_config=cloud_speech.AutoDetectDecodingConfig(),
        language_codes=[bcp47_lang],
        model="chirp_3",
    )
    req = cloud_speech.RecognizeRequest(
        recognizer=recognizer,
        config=config,
        content=audio_bytes,
    )
    t0 = time.perf_counter()
    try:
        resp = client.recognize(request=req, timeout=10.0)
        lat = time.perf_counter() - t0
        parts = [
            res.alternatives[0].transcript.strip()
            for res in (resp.results or [])
            if res.alternatives
        ]
        return " ".join(parts).strip(), lat, "ok"
    except Exception as exc:
        return None, time.perf_counter() - t0, f"error: {str(exc)[:220]}"


# ---------------------------------------------------------------------------
# Test 1: MIME Matrix on gemini-3.5-flash-lite (Real Containers Only)
# ---------------------------------------------------------------------------

def _find_ffmpeg_binary() -> str | None:
    on_path = shutil.which("ffmpeg")
    if on_path:
        return on_path
    pw_root = Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"
    if pw_root.is_dir():
        for exe in sorted(pw_root.glob("ffmpeg-*/ffmpeg-win64.exe"), reverse=True):
            return str(exe)
        for exe in sorted(pw_root.glob("ffmpeg-*/ffmpeg"), reverse=True):
            return str(exe)
    return None


def run_test1_mime_matrix() -> dict:
    """Verify real encoded audio bytes for webm, ogg, mp4, wav, and mpeg."""
    results: dict = {}
    probe_text = "Should I irrigate my tomato field today?"

    # Check if user supplied real clips in VOICE_CLIPS_DIR/mime_samples/
    samples_dir = VOICE_CLIPS_DIR / "mime_samples"
    ext_by_mime = {
        "audio/wav": ".wav",
        "audio/ogg": ".ogg",
        "audio/mpeg": ".mp3",
        "audio/webm": ".webm",
        "audio/mp4": ".m4a",
    }

    wav_bytes, _, wav_err = synthesize_tts(probe_text, "en", encoding="LINEAR16")
    ogg_bytes, _, ogg_err = synthesize_tts(probe_text, "en", encoding="OGG_OPUS")
    mp3_bytes, _, mp3_err = synthesize_tts(probe_text, "en", encoding="MP3")

    ffmpeg_bin = _find_ffmpeg_binary()
    transcoded: dict[str, bytes] = {}
    if wav_bytes:
        transcoded["audio/wav"] = wav_bytes
        if ffmpeg_bin:
            for mime, codec_args in (
                ("audio/webm", ["-c:a", "libopus", "-f", "webm"]),
                ("audio/mp4", ["-c:a", "aac", "-f", "mp4"]),
            ):
                with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf_in:
                    tf_in.write(wav_bytes)
                    in_path = tf_in.name
                out_path = in_path + ext_by_mime[mime]
                try:
                    proc = subprocess.run(
                        [ffmpeg_bin, "-y", "-i", in_path, *codec_args, out_path],
                        capture_output=True,
                        timeout=15,
                    )
                    if proc.returncode == 0 and Path(out_path).exists():
                        transcoded[mime] = Path(out_path).read_bytes()
                finally:
                    Path(in_path).unlink(missing_ok=True)
                    Path(out_path).unlink(missing_ok=True)

    if ogg_bytes:
        transcoded["audio/ogg"] = ogg_bytes
    if mp3_bytes:
        transcoded["audio/mpeg"] = mp3_bytes

    for mime, ext in ext_by_mime.items():
        fixture_path = samples_dir / f"sample{ext}"
        if fixture_path.exists():
            audio_data = fixture_path.read_bytes()
            container_src = f"fixture:{fixture_path.name}"
        elif mime in transcoded:
            audio_data = transcoded[mime]
            container_src = "tts_or_ffmpeg_transcoded"
        else:
            results[mime] = {
                "status": "SKIPPED_NO_ENCODER_OR_FIXTURE",
                "detail": f"Place real {ext} at {fixture_path} or install ffmpeg to verify {mime}.",
            }
            continue

        stt_out, lat, err = stt_gemini_audio(audio_data, mime, "en")
        results[mime] = {
            "status": "PASS" if err == "ok" and stt_out and stt_out.transcript else f"FAIL:{err}",
            "container_source": container_src,
            "bytes": len(audio_data),
            "latency_s": round(lat, 3),
            "transcript": stt_out.transcript if stt_out else None,
        }
    return results


# ---------------------------------------------------------------------------
# Test 2: Noisy Field Audio Intent Benchmark + Chirp3 + Flash Comparison
# ---------------------------------------------------------------------------

def _load_or_build_noisy_clips() -> tuple[dict[str, list[dict]], str]:
    manifest_path = VOICE_CLIPS_DIR / "manifest.json"
    if manifest_path.exists():
        with open(manifest_path, encoding="utf-8") as f:
            manifest = json.load(f)
        grouped: dict[str, list[dict]] = {}
        for item in manifest:
            lang = item["lang"]
            clip_path = VOICE_CLIPS_DIR / item["file"]
            if clip_path.exists():
                grouped.setdefault(lang, []).append({
                    "path": str(clip_path),
                    "bytes": clip_path.read_bytes(),
                    "mime": item.get("mime", "audio/wav"),
                    "reference_text": item.get("reference_text", ""),
                    "expected_intent": item["expected_intent"],
                    "source": "real_field_recording",
                })
        if grouped.get("kn") or grouped.get("hi"):
            return grouped, "real_field_recording"

    grouped = {}
    for lang, items in SYNTHETIC_FIELD_QUERIES.items():
        grouped[lang] = []
        for idx, (text, expected_intent) in enumerate(items):
            wav_clean, _, err = synthesize_tts(text, lang, encoding="LINEAR16")
            if not wav_clean:
                grouped[lang].append({
                    "error": err,
                    "reference_text": text,
                    "expected_intent": expected_intent,
                    "source": "tts_generation_failed",
                })
                continue
            noisy_wav = mix_ambient_noise_wav(wav_clean, noise_amp=850, seed=100 + idx)
            grouped[lang].append({
                "bytes": noisy_wav,
                "mime": "audio/wav",
                "reference_text": text,
                "expected_intent": expected_intent,
                "source": "synthetic_tts_plus_noise",
            })
    return grouped, "synthetic_tts_plus_noise"


def run_test2_intent_benchmark() -> dict:
    from app.advisor.router import classify_intent, _extract_slots_from_text

    clips_by_lang, source_kind = _load_or_build_noisy_clips()
    gemini_summary: dict = {"clip_source": source_kind, "languages": {}}
    chirp3_summary: dict = {"bcp47_probe": {}, "languages": {}}
    gemini_latencies: list[float] = []
    chirp3_latencies: list[float] = []

    # Probe Chirp 3 BCP-47 support on Cloud STT v2
    probe_wav, _, _ = synthesize_tts("Test tomato price today", "en", encoding="LINEAR16")
    chirp3_endpoint_loc = "us"
    chirp3_available = False
    if probe_wav:
        for loc in ("us", "asia-southeast1", "eu"):
            _, _, p_err = stt_cloud_chirp3(probe_wav, "en-IN", location=loc)
            if p_err == "ok":
                chirp3_endpoint_loc = loc
                chirp3_available = True
                break
        if chirp3_available:
            for lang_key, bcp47 in STT_V2_BCP47_MAP.items():
                txt, lat, err = stt_cloud_chirp3(probe_wav, bcp47, location=chirp3_endpoint_loc)
                chirp3_summary["bcp47_probe"][bcp47] = {
                    "location": chirp3_endpoint_loc,
                    "status": "ok" if err == "ok" else err,
                    "latency_s": round(lat, 3),
                }
        else:
            _, lat, err = stt_cloud_chirp3(probe_wav, "en-IN", location=chirp3_endpoint_loc)
            chirp3_summary["bcp47_probe"]["en-IN"] = {
                "location": chirp3_endpoint_loc,
                "status": "ok" if err == "ok" else err,
                "latency_s": round(lat, 3),
            }

    for lang, items in clips_by_lang.items():
        g_correct = 0
        c_correct = 0
        g_total = 0
        c_total = 0
        bigha_detected = False
        quintal_detected = False
        details = []

        for clip in items:
            if "bytes" not in clip:
                details.append({"ref": clip["reference_text"], "error": clip.get("error")})
                continue

            # 1) Gemini native audio STT
            g_res, g_lat, g_err = stt_gemini_audio(clip["bytes"], clip["mime"], lang)
            g_total += 1
            gemini_latencies.append(g_lat)
            g_transcript = g_res.transcript if g_res else ""
            g_intent, _, _ = classify_intent(g_transcript, lang) if g_transcript else ("UNKNOWN", 0.0, {})
            g_match = g_intent == clip["expected_intent"]
            if g_match:
                g_correct += 1

            slots = _extract_slots_from_text(g_transcript)
            if slots.get("area_unit") == "bigha" or "बीघा" in g_transcript or "ಬೀಘಾ" in g_transcript or "ಬಿಘಾ" in g_transcript:
                bigha_detected = True
            if slots.get("quantity_qtl") or "क्विंटल" in g_transcript or "ಕ್ವಿಂಟಾಲ್" in g_transcript or "quintal" in g_transcript.lower():
                quintal_detected = True

            # 2) Cloud STT V2 Chirp 3 (only if probe succeeded)
            c_txt, c_lat, c_err = (None, 0.0, "unavailable_in_project")
            if chirp3_available:
                c_txt, c_lat, c_err = stt_cloud_chirp3(
                    clip["bytes"], STT_V2_BCP47_MAP[lang], location=chirp3_endpoint_loc
                )
            c_intent = None
            c_match = False
            if c_err == "ok":
                c_total += 1
                chirp3_latencies.append(c_lat)
                c_intent, _, _ = classify_intent(c_txt or "", lang)
                c_match = c_intent == clip["expected_intent"]
                if c_match:
                    c_correct += 1

            details.append({
                "expected_intent": clip["expected_intent"],
                "gemini_transcript": g_transcript,
                "gemini_intent": g_intent,
                "gemini_match": g_match,
                "gemini_lat_s": round(g_lat, 3),
                "chirp3_transcript": c_txt,
                "chirp3_intent": c_intent,
                "chirp3_match": c_match if c_err == "ok" else c_err,
                "chirp3_lat_s": round(c_lat, 3),
            })

        gemini_summary["languages"][lang] = {
            "accuracy": f"{g_correct}/{g_total}",
            "bigha_phrase_preserved": bigha_detected,
            "quintal_phrase_preserved": quintal_detected,
            "details": details,
        }
        chirp3_summary["languages"][lang] = {
            "accuracy": f"{c_correct}/{c_total}" if c_total else "unavailable",
        }

    # 3) 1-line comparison vs newer Vertex Flash candidates in `global`
    flash_comparison = {}
    sample_kn = next((c for c in clips_by_lang.get("kn", []) if "bytes" in c), None)
    if sample_kn:
        for candidate in ("gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-3.7-flash", "gemini-3.8-flash"):
            res, lat, err = stt_gemini_audio(sample_kn["bytes"], sample_kn["mime"], "kn", model_name=candidate)
            flash_comparison[candidate] = {
                "status": "ok" if err == "ok" else err,
                "latency_s": round(lat, 3),
                "transcript": res.transcript if res else None,
            }

    return {
        "gemini_audio": gemini_summary,
        "cloud_stt_chirp3": chirp3_summary,
        "flash_model_comparison": flash_comparison,
        "gemini_stt_p50_s": _percentile(gemini_latencies, 0.50),
        "gemini_stt_p95_s": _percentile(gemini_latencies, 0.95),
        "chirp3_stt_p50_s": _percentile(chirp3_latencies, 0.50),
        "chirp3_stt_p95_s": _percentile(chirp3_latencies, 0.95),
    }


# ---------------------------------------------------------------------------
# Test 3: Numeric-Heavy Chirp 3: HD Pronunciation Audit
# ---------------------------------------------------------------------------

def run_test3_tts_pronunciation() -> list[dict]:
    """Synthesize numeric probes across 5 languages (Latin vs Native digits in hi/kn)."""
    probes_dir = OUT_ROOT / "tts_probes"
    probes_dir.mkdir(parents=True, exist_ok=True)
    out = []
    for idx, p in enumerate(NUMERIC_PROBES):
        audio, lat, status = synthesize_tts(p["text"], p["lang"], encoding="MP3")
        mp3_path = None
        if audio:
            mp3_path = str(probes_dir / f"probe_{idx}_{p['lang']}_{p['script']}.mp3")
            Path(mp3_path).write_bytes(audio)
        out.append({
            "lang": p["lang"],
            "script": p["script"],
            "voice": TTS_VOICE_MAP[p["lang"]][1],
            "preview_only": p["lang"] == "pa",
            "status": status,
            "latency_s": round(lat, 3),
            "bytes": len(audio) if audio else 0,
            "saved_mp3": mp3_path,
        })
    return out


# ---------------------------------------------------------------------------
# Test 4: Advisor Core P50/P95 Latency Check
# ---------------------------------------------------------------------------

def run_test4_advisor_latency() -> dict:
    """Measure Advisor Core P50/P95 using deterministic engine + FakeFirestore + mock weather fixture."""
    from app.advisor.llm_explainer import make_llm_explanation_callback
    from app.advisor.router import handle_advisor_turn
    from app.advisor.schemas import AdvisorTurnRequest
    from tests.test_advisor_golden_mock import TEST_NOW, _build_scenario, _mock_http_response

    advisor_lats: list[float] = []
    llm_cb = make_llm_explanation_callback(thinking_level="minimal", temperature=0.1)

    for _ in range(5):
        db, env_ctx, _ = _build_scenario("ka_tomato_dry")
        req = AdvisorTurnRequest(
            uid=env_ctx["uid"],
            text="ನನ್ನ ಟೊಮೆಟೊ ಬೆಳೆಗೆ ಇಂದು ನೀರು ಹಾಯಿಸಬೇಕೆ?",
            language="kn",
        )
        t0 = time.perf_counter()
        with patch("httpx.get", return_value=_mock_http_response(env_ctx["weather_payload"])):
            resp = handle_advisor_turn(req, db=db, resolved_uid=env_ctx["uid"], now=TEST_NOW, llm_explanation_fn=llm_cb)
        advisor_lats.append(time.perf_counter() - t0)
        assert resp.grounding_passed is True

    return {
        "advisor_p50_s": _percentile(advisor_lats, 0.50),
        "advisor_p95_s": _percentile(advisor_lats, 0.95),
        "target_p95_s": 2.5,
    }


def main() -> None:
    report: dict = {
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "project": os.environ.get("GOOGLE_CLOUD_PROJECT", "kisaansaathi-28cec"),
        "location": os.environ.get("GOOGLE_CLOUD_LOCATION", "global"),
        "gemini_model": os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite"),
    }

    print("=== Gate 8 Test 1: MIME Matrix ===")
    report["test1_mime_matrix"] = run_test1_mime_matrix()
    print(json.dumps(report["test1_mime_matrix"], indent=2, ensure_ascii=False))

    print("\n=== Gate 8 Test 2: Noisy Field Audio + STT Providers + Flash Models ===")
    report["test2_stt_benchmark"] = run_test2_intent_benchmark()
    print(json.dumps({
        "clip_source": report["test2_stt_benchmark"]["gemini_audio"]["clip_source"],
        "gemini_accuracy": {k: v["accuracy"] for k, v in report["test2_stt_benchmark"]["gemini_audio"]["languages"].items()},
        "chirp3_bcp47": report["test2_stt_benchmark"]["cloud_stt_chirp3"]["bcp47_probe"],
        "chirp3_accuracy": {k: v["accuracy"] for k, v in report["test2_stt_benchmark"]["cloud_stt_chirp3"]["languages"].items()},
        "flash_comparison": report["test2_stt_benchmark"]["flash_model_comparison"],
        "bigha_and_quintal_preserved": {
            k: {
                "bigha": v["bigha_phrase_preserved"],
                "quintal": v["quintal_phrase_preserved"],
            }
            for k, v in report["test2_stt_benchmark"]["gemini_audio"]["languages"].items()
        },
        "gemini_stt_p50_s": report["test2_stt_benchmark"]["gemini_stt_p50_s"],
        "gemini_stt_p95_s": report["test2_stt_benchmark"]["gemini_stt_p95_s"],
        "chirp3_stt_p50_s": report["test2_stt_benchmark"]["chirp3_stt_p50_s"],
        "chirp3_stt_p95_s": report["test2_stt_benchmark"]["chirp3_stt_p95_s"],
    }, indent=2, ensure_ascii=False))

    print("\n=== Gate 8 Test 3: Numeric-Heavy Chirp 3 HD Pronunciation ===")
    report["test3_tts_probes"] = run_test3_tts_pronunciation()
    print(json.dumps(report["test3_tts_probes"], indent=2, ensure_ascii=False))

    tts_lats = [p["latency_s"] for p in report["test3_tts_probes"] if p["status"] == "ok"]

    print("\n=== Gate 8 Test 4: Per-Stage Latency Summary ===")
    adv = run_test4_advisor_latency()
    latency_table = {
        "stt_gemini_p50_s": report["test2_stt_benchmark"]["gemini_stt_p50_s"],
        "stt_gemini_p95_s": report["test2_stt_benchmark"]["gemini_stt_p95_s"],
        "stt_chirp3_p50_s": report["test2_stt_benchmark"]["chirp3_stt_p50_s"],
        "stt_chirp3_p95_s": report["test2_stt_benchmark"]["chirp3_stt_p95_s"],
        **adv,
        "tts_p50_s": _percentile(tts_lats, 0.50),
        "tts_p95_s": _percentile(tts_lats, 0.95),
    }
    report["test4_latency_table"] = latency_table
    print(json.dumps(latency_table, indent=2))

    report_out = OUT_ROOT / "gate8_spike_report.json"
    report_out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved raw Gate 8 report JSON to: {report_out}")


if __name__ == "__main__":
    main()
