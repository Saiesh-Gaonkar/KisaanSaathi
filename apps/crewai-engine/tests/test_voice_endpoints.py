"""
test_voice_endpoints.py — Sub-Phase 3A Verification Gate Tests.

Covers every Gate 3A security, voice/STT/TTS, SHC privacy, and Plot server-derivation invariant:
  1. Missing/invalid X-Firebase-AppCheck rejected (401/403) + zero bypass when K_SERVICE set
  2. config/runtime kill switch (voice_enabled=False) & daily caps return 503 with text-only hint
  3. Layered per-UID & per-IP (hashed X-Forwarded-For) rate limits return 429 without storing raw IPs
  4. Fake MIME headers / invalid magic bytes rejected (400); valid headers across WebM/Ogg/MP4/WAV/MP3 accepted
  5. EXIF GPS tags verified completely stripped from SHC uploads via Pillow + PendingAction(SAVE_SOIL_PROFILE)
  6. POST /advisor/tts bound strictly to {session_id, turn_id}: rejects arbitrary text (422) & cross-user turns (403)
  7. TTS never falls back to en-IN on unsupported language or 3.0s timeout (returns audio_base64=None, tts_status="text_only")
  8. Selected language pill wins (e.g. hi pill + mr audio -> replies in hi + suggested_language_switch="mr")
  9. Silence / low audio_confidence returns polite retry without calling domain tools; 0.45..0.75 flags confirmation
 10. idempotency_keys doc verified to contain ZERO audio_base64 even when include_audio=true
 11. Multi-plot "मैंने कल पानी दिया" resolves exact Asia/Kolkata date in PendingAction + confirms atomically
 12. POST /plots, PATCH /plots/{id}, POST /plots/{id}/irrigation-events compute soil_type/texture_class/area_acres/geohash server-side
"""

from __future__ import annotations

import base64
import io
import json
import struct
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.advisor.stt_service import SttResult, _build_zero_echo_prompt
from app.advisor.tts_service import cap_spoken_text
from app.main import app
from app.security.voice_guards import (
    clear_runtime_config_cache,
    hash_client_ip,
    inspect_audio_magic_bytes,
)
from app.tools.routing_tools import encode_geohash
from app.tools.soil_tools import ShcExtractedProfile
from tests.test_advisor_gateway import _seed_farmer_db
from tests.test_concurrency import FakeFirestore

TEST_NOW = datetime(2026, 11, 26, 2, 0, tzinfo=timezone.utc)  # 07:30 IST on 26 Nov 2026


def _make_wav_bytes(size: int = 1200) -> bytes:
    header = b"RIFF" + struct.pack("<I", size - 8) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16) + b"data" + struct.pack("<I", size - 44)
    return (header + b"\x01\x00" * ((size - len(header)) // 2))[:size]


def _make_webm_bytes(size: int = 800) -> bytes:
    return b"\x1a\x45\xdf\xa3" + b"\x42\x86\x81\x01" + b"\x00" * (size - 8)


def _make_ogg_bytes(size: int = 800) -> bytes:
    return b"OggS" + b"\x00\x02" + b"\x00" * (size - 6)


def _make_mp4_bytes(size: int = 800) -> bytes:
    return b"\x00\x00\x00\x18ftypmp42" + b"\x00" * (size - 12)


def _make_mp3_bytes(size: int = 800) -> bytes:
    return b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" * ((size - 10) // 4)


def _make_jpeg_with_gps_exif() -> bytes:
    """Create a valid RGB JPEG containing real Camera Make + GPS Latitude/Longitude EXIF tags."""
    img = Image.new("RGB", (64, 64), color=(34, 139, 34))
    exif = Image.Exif()
    exif[271] = "TestPhoneVendor"  # Make
    exif[272] = "PixelFieldTest"   # Model
    exif[0x8825] = {
        1: "N",
        2: (15.0, 27.0, 32.04),
        3: "E",
        4: (75.0, 0.0, 28.08),
    }
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    raw = buf.getvalue()
    # Sanity check our test image truly carries EXIF & GPS tags before upload
    with Image.open(io.BytesIO(raw)) as verify_img:
        ex = verify_img.getexif()
        assert len(ex) > 0
        assert 0x8825 in ex or ex.get_ifd(0x8825)
    return raw


@pytest.fixture(autouse=True)
def _clean_runtime_cache():
    clear_runtime_config_cache()
    yield
    clear_runtime_config_cache()


# ═══════════════════════════════════════════════════════════════════════════
# 1. App Check, Kill Switch, Daily Caps & Per-UID / Per-IP Rate Limits
# ═══════════════════════════════════════════════════════════════════════════

class TestVoiceSecurityGuards:
    def test_app_check_required_and_cannot_be_bypassed_in_production(self, monkeypatch):
        db = _seed_farmer_db()
        monkeypatch.setenv("APP_CHECK_ENFORCED", "true")

        with (
            patch("app.api.voice.get_firestore_client", return_value=db),
            patch("app.api.advisor.verify_id_token", return_value={"uid": "farmer_1", "firebase": {"sign_in_provider": "password"}}),
            patch("app.security.verify_app_check_token", side_effect=ValueError("bad app check")),
            TestClient(app) as client,
        ):
            # Missing App Check -> 401 across voice-turn, tts, shc-upload
            r1 = client.post(
                "/advisor/voice-turn",
                headers={"Authorization": "Bearer tok", "Idempotency-Key": "ac-1"},
                files={"audio": ("q.wav", _make_wav_bytes(), "audio/wav")},
                data={"language": "en"},
            )
            assert r1.status_code == 401

            r2 = client.post(
                "/advisor/tts",
                headers={"Authorization": "Bearer tok"},
                json={"session_id": "s1", "turn_id": "t1"},
            )
            assert r2.status_code == 401

            r3 = client.post(
                "/advisor/shc-upload",
                headers={"Authorization": "Bearer tok"},
                files={"image": ("shc.jpg", _make_jpeg_with_gps_exif(), "image/jpeg")},
            )
            assert r3.status_code == 401

            # Invalid App Check -> 403
            r4 = client.post(
                "/advisor/tts",
                headers={"Authorization": "Bearer tok", "X-Firebase-AppCheck": "bogus-token"},
                json={"session_id": "s1", "turn_id": "t1"},
            )
            assert r4.status_code == 403

            # Even if APP_CHECK_ENFORCED=false, K_SERVICE (Cloud Run prod) NEVER bypasses App Check
            monkeypatch.setenv("APP_CHECK_ENFORCED", "false")
            monkeypatch.setenv("K_SERVICE", "crewai-engine")
            r5 = client.post(
                "/advisor/voice-turn",
                headers={"Authorization": "Bearer tok", "Idempotency-Key": "ac-2"},
                files={"audio": ("q.wav", _make_wav_bytes(), "audio/wav")},
                data={"language": "en"},
            )
            assert r5.status_code == 401

    def test_runtime_kill_switch_and_daily_caps_return_503(self):
        db = _seed_farmer_db()
        db.collection("config").document("runtime").set({
            "voice_enabled": False,
            "daily_voice_turn_cap": 500,
            "daily_tts_char_cap": 150000,
        })

        with (
            patch("app.api.voice.get_firestore_client", return_value=db),
            patch("app.api.advisor.verify_id_token", return_value={"uid": "farmer_1", "firebase": {"sign_in_provider": "password"}}),
            TestClient(app) as client,
        ):
            r = client.post(
                "/advisor/voice-turn",
                headers={"Authorization": "Bearer tok", "Idempotency-Key": "kill-1"},
                files={"audio": ("q.wav", _make_wav_bytes(), "audio/wav")},
                data={"language": "hi"},
            )
            assert r.status_code == 503
            assert "text" in r.json()["detail"].lower()

            # Exhausted daily voice turn cap -> 503
            clear_runtime_config_cache()
            with patch("app.security.voice_guards.utc_now", return_value=TEST_NOW), patch("app.api.voice.utc_now", return_value=TEST_NOW):
                db.collection("config").document("runtime").set({
                    "voice_enabled": True,
                    "voice_usage_date": "2026-11-26",
                    "daily_voice_turn_cap": 2,
                    "daily_voice_turns_used": 2,
                    "daily_tts_char_cap": 150000,
                })
                r_cap = client.post(
                    "/advisor/voice-turn",
                    headers={"Authorization": "Bearer tok", "Idempotency-Key": "kill-2"},
                    files={"audio": ("q.wav", _make_wav_bytes(), "audio/wav")},
                    data={"language": "hi"},
                )
                assert r_cap.status_code == 503

    def test_per_ip_rate_limit_triggers_429_with_hashed_ip(self, monkeypatch):
        db = _seed_farmer_db()
        monkeypatch.setenv("VOICE_IP_RATE_LIMIT_PER_MIN", "2")
        monkeypatch.setenv("VOICE_UID_RATE_LIMIT_PER_MIN", "20")

        # Seed valid turn owned by multiple users to isolate per-IP cap
        for uid in ("farmer_a", "farmer_b", "farmer_c"):
            db.collection("advisor_sessions").document(f"s_{uid}").collection("turns").document(f"t_{uid}").set({
                "turn_id": f"t_{uid}",
                "session_id": f"s_{uid}",
                "uid": uid,
                "spoken_text": "Safe to irrigate.",
                "language": "en",
                "expires_at": datetime.now(timezone.utc) + timedelta(hours=12),
            })

        def _uid_from_token(tok: str):
            return {"uid": tok, "firebase": {"sign_in_provider": "password"}}

        with (
            patch("app.api.voice.get_firestore_client", return_value=db),
            patch("app.api.advisor.verify_id_token", side_effect=_uid_from_token),
            patch("app.api.voice.synthesize_spoken_text") as mock_tts,
            TestClient(app) as client,
        ):
            mock_tts.return_value = type(
                "T",
                (),
                {
                    "audio_base64": "ZmFrZQ==",
                    "audio_mime_type": "audio/mpeg",
                    "tts_provider": "cloud_tts_chirp3",
                    "tts_status": "ok",
                    "voice_name": "en-IN-Chirp3-HD-Aoede",
                    "latency_ms": 12.0,
                    "warning": None,
                },
            )()
            raw_ip = "203.0.113.42"
            assert client.post(
                "/advisor/tts",
                headers={"Authorization": "Bearer farmer_a", "X-Forwarded-For": f"{raw_ip}, 10.0.0.1"},
                json={"session_id": "s_farmer_a", "turn_id": "t_farmer_a"},
            ).status_code == 200
            assert client.post(
                "/advisor/tts",
                headers={"Authorization": "Bearer farmer_b", "X-Forwarded-For": f"{raw_ip}, 10.0.0.1"},
                json={"session_id": "s_farmer_b", "turn_id": "t_farmer_b"},
            ).status_code == 200

            # 3rd request from same leftmost IP even under different UID -> 429
            r_limited = client.post(
                "/advisor/tts",
                headers={"Authorization": "Bearer farmer_c", "X-Forwarded-For": f"{raw_ip}, 10.0.0.1"},
                json={"session_id": "s_farmer_c", "turn_id": "t_farmer_c"},
            )
            assert r_limited.status_code == 429

            # Confirm raw IP never exists anywhere in rate_limits keys
            rl_keys = list(db._collections.get("rate_limits", {}).keys())
            assert rl_keys
            assert all(raw_ip not in k for k in rl_keys)
            assert any(hash_client_ip(raw_ip) in k for k in rl_keys)


# ═══════════════════════════════════════════════════════════════════════════
# 2. Magic-Byte Validation & EXIF GPS Stripping
# ═══════════════════════════════════════════════════════════════════════════

class TestMagicBytesAndExifStrip:
    def test_all_five_audio_magic_bytes_and_fake_mime_rejection(self):
        assert inspect_audio_magic_bytes(_make_webm_bytes(), "audio/webm;codecs=opus")[0] == "audio/webm"
        assert inspect_audio_magic_bytes(_make_ogg_bytes(), "audio/ogg;codecs=opus")[0] == "audio/ogg"
        assert inspect_audio_magic_bytes(_make_mp4_bytes(), "audio/mp4")[0] == "audio/mp4"
        assert inspect_audio_magic_bytes(_make_wav_bytes(), "audio/wav")[0] == "audio/wav"
        assert inspect_audio_magic_bytes(_make_mp3_bytes(), "audio/mpeg")[0] == "audio/mpeg"

        db = _seed_farmer_db()
        with (
            patch("app.api.voice.get_firestore_client", return_value=db),
            patch("app.api.advisor.verify_id_token", return_value={"uid": "farmer_1", "firebase": {"sign_in_provider": "password"}}),
            TestClient(app) as client,
        ):
            # Text disguised with audio/webm header -> 400
            r_fake = client.post(
                "/advisor/voice-turn",
                headers={"Authorization": "Bearer tok", "Idempotency-Key": "mb-1"},
                files={"audio": ("fake.webm", b"plain text payload not audio" * 40, "audio/webm")},
                data={"language": "en"},
            )
            assert r_fake.status_code == 400

            # WAV bytes falsely declared as audio/mp4 -> 400
            r_mismatch = client.post(
                "/advisor/voice-turn",
                headers={"Authorization": "Bearer tok", "Idempotency-Key": "mb-2"},
                files={"audio": ("fake.m4a", _make_wav_bytes(), "audio/mp4")},
                data={"language": "en"},
            )
            assert r_mismatch.status_code == 400

    def test_shc_upload_strips_exif_gps_and_rejects_bad_magic_bytes(self):
        db = _seed_farmer_db()
        gps_jpeg = _make_jpeg_with_gps_exif()
        captured_bytes: list[bytes] = []

        def _fake_extract_shc(img_bytes: bytes, *, mime_type: str = "image/jpeg", plot_id: str | None = None, now=None):
            captured_bytes.append(img_bytes)
            from app.tools.soil_tools import extract_shc_photo

            return extract_shc_photo(
                img_bytes,
                mime_type=mime_type,
                plot_id=plot_id,
                extractor_override=ShcExtractedProfile(
                    n_kg_ha=195.0, p_kg_ha=22.0, k_kg_ha=180.0, ph=7.1, oc_pct=0.65, confidence=0.92
                ),
                now=now,
            )

        with (
            patch("app.api.voice.get_firestore_client", return_value=db),
            patch("app.api.advisor.verify_id_token", return_value={"uid": "farmer_1", "firebase": {"sign_in_provider": "password"}}),
            patch("app.api.voice.extract_shc_photo", side_effect=_fake_extract_shc),
            TestClient(app) as client,
        ):
            # Bad image magic bytes rejected with 400
            r_bad = client.post(
                "/advisor/shc-upload",
                headers={"Authorization": "Bearer tok"},
                files={"image": ("fake.jpg", b"not-an-image" * 30, "image/jpeg")},
                data={"plot_id": "plot_tomato", "language": "en"},
            )
            assert r_bad.status_code == 400

            # Valid EXIF+GPS JPEG -> PendingAction created, soil_profile NOT auto-written
            r_ok = client.post(
                "/advisor/shc-upload",
                headers={"Authorization": "Bearer tok"},
                files={"image": ("shc.jpg", gps_jpeg, "image/jpeg")},
                data={"plot_id": "plot_tomato", "language": "en"},
            )
            assert r_ok.status_code == 200
            body = r_ok.json()
            assert body["intent"] == "SHC_SCAN"
            assert body["pending_action"]["action_type"] == "SAVE_SOIL_PROFILE"

            # Verify stripped image forwarded to Gemini contains ZERO EXIF / GPS tags
            assert len(captured_bytes) == 1
            with Image.open(io.BytesIO(captured_bytes[0])) as clean_img:
                clean_exif = clean_img.getexif()
                assert len(clean_exif) == 0
                assert clean_exif.get_ifd(0x8825) == {}
            assert b"TestPhoneVendor" not in captured_bytes[0]
            assert b"PixelFieldTest" not in captured_bytes[0]

            # Never auto-writes soil_profile before /advisor/confirm
            plot_after = db.collection("users").document("farmer_1").collection("plots").document("plot_tomato").get().to_dict()
            assert "soil_profile" not in plot_after


# ═══════════════════════════════════════════════════════════════════════════
# 3. Turn-Bound TTS, Zero en-IN Fallback, Language Precedence & Cache Hygiene
# ═══════════════════════════════════════════════════════════════════════════

class TestVoiceTurnAndTts:
    def test_zero_echo_stt_prompt_contains_no_example_queries(self):
        prompt = _build_zero_echo_prompt("kn")
        assert "tomato" not in prompt.lower()
        assert "irrigate" not in prompt.lower()
        assert "example" not in prompt.lower()

    def test_tts_caps_sentences_rejects_arbitrary_text_422_and_cross_user_403(self):
        capped = cap_spoken_text("First sentence. Second sentence. Third sentence. Fourth sentence dropped.")
        assert "Fourth" not in capped

        db = _seed_farmer_db()
        db.collection("advisor_sessions").document("sess_f1").collection("turns").document("turn_f1").set({
            "turn_id": "turn_f1",
            "session_id": "sess_f1",
            "uid": "farmer_1",
            "spoken_text": "Irrigate 25 mm tomorrow morning between 06:00 and 11:00.",
            "language": "en",
            "expires_at": datetime.now(timezone.utc) + timedelta(hours=12),
        })

        with (
            patch("app.api.voice.get_firestore_client", return_value=db),
            patch("app.api.advisor.verify_id_token", return_value={"uid": "farmer_1", "firebase": {"sign_in_provider": "password"}}),
            TestClient(app) as client,
        ):
            # Arbitrary text payload rejected 422
            r_arb = client.post(
                "/advisor/tts",
                headers={"Authorization": "Bearer tok"},
                json={"session_id": "sess_f1", "turn_id": "turn_f1", "text": "Arbitrary spoofed text"},
            )
            assert r_arb.status_code == 422

        # Cross-user turn access rejected 403
        with (
            patch("app.api.voice.get_firestore_client", return_value=db),
            patch("app.api.advisor.verify_id_token", return_value={"uid": "other_farmer", "firebase": {"sign_in_provider": "password"}}),
            TestClient(app) as client,
        ):
            r_other = client.post(
                "/advisor/tts",
                headers={"Authorization": "Bearer tok"},
                json={"session_id": "sess_f1", "turn_id": "turn_f1"},
            )
            assert r_other.status_code == 403

    def test_tts_never_falls_back_to_en_in_on_unsupported_lang_or_3s_timeout(self, monkeypatch):
        db = _seed_farmer_db()
        db.collection("advisor_sessions").document("s_kn").collection("turns").document("t_ta").set({
            "turn_id": "t_ta",
            "session_id": "s_kn",
            "uid": "farmer_1",
            "spoken_text": "Tamil unsupported text",
            "language": "ta",
            "expires_at": datetime.now(timezone.utc) + timedelta(hours=12),
        })
        db.collection("advisor_sessions").document("s_kn").collection("turns").document("t_kn").set({
            "turn_id": "t_kn",
            "session_id": "s_kn",
            "uid": "farmer_1",
            "spoken_text": "ಇಂದು ಟೊಮೆಟೊ ಬೆಳೆಗೆ ನೀರು ಕೊಡಿ.",
            "language": "kn",
            "expires_at": datetime.now(timezone.utc) + timedelta(hours=12),
        })
        monkeypatch.setenv("TTS_TIMEOUT_SECONDS", "0.5")

        def _slow_tts(*args, **kwargs):
            time.sleep(0.9)
            return b"MP3DATA"

        with (
            patch("app.api.voice.get_firestore_client", return_value=db),
            patch("app.api.advisor.verify_id_token", return_value={"uid": "farmer_1", "firebase": {"sign_in_provider": "password"}}),
            patch("app.advisor.tts_service._synthesize_sync", side_effect=_slow_tts) as mock_synth,
            TestClient(app) as client,
        ):
            r_unsup = client.post(
                "/advisor/tts",
                headers={"Authorization": "Bearer tok"},
                json={"session_id": "s_kn", "turn_id": "t_ta"},
            )
            assert r_unsup.status_code == 200
            assert r_unsup.json()["audio_base64"] is None
            assert r_unsup.json()["tts_status"] == "text_only"
            mock_synth.assert_not_called()  # NEVER invoked en-IN!

            r_to = client.post(
                "/advisor/tts",
                headers={"Authorization": "Bearer tok"},
                json={"session_id": "s_kn", "turn_id": "t_kn"},
            )
            assert r_to.status_code == 200
            assert r_to.json()["audio_base64"] is None
            assert r_to.json()["tts_status"] == "text_only"
            assert r_to.json()["warning"] == "TTS_TIMEOUT"

    def test_language_pill_wins_silence_skips_tools_and_idempotency_strips_audio(self):
        db = _seed_farmer_db()

        with (
            patch("app.api.voice.get_firestore_client", return_value=db),
            patch("app.api.advisor.verify_id_token", return_value={"uid": "farmer_1", "firebase": {"sign_in_provider": "password"}}),
            TestClient(app) as client,
        ):
            # A) Hindi pill wins even when Marathi detected -> returns language="hi", suggested_language_switch="mr"
            mr_stt = SttResult(
                transcript="टमाटर को आज पानी दे?",
                detected_language="mr",
                audio_confidence=0.68,  # triggers needs_transcript_confirmation too!
                is_silence_or_noise=False,
                provider="gemini_audio",
                model="gemini-3.5-flash-lite",
                latency_ms=110.0,
                mime_type="audio/webm",
            )
            fake_mp3 = b"ID3" + b"\x00" * 50
            with (
                patch("app.api.voice.transcribe_audio", return_value=mr_stt),
                patch("app.advisor.tts_service._synthesize_sync", return_value=fake_mp3),
            ):
                r_hi = client.post(
                    "/advisor/voice-turn",
                    headers={"Authorization": "Bearer tok", "Idempotency-Key": "vt-lang-1"},
                    files={"audio": ("q.webm", _make_webm_bytes(), "audio/webm")},
                    data={"language": "hi", "plot_id": "plot_tomato", "include_audio": "true"},
                )
            assert r_hi.status_code == 200
            b_hi = r_hi.json()
            assert b_hi["language"] == "hi"
            assert b_hi["suggested_language_switch"] == "mr"
            assert b_hi["needs_transcript_confirmation"] is True
            assert b_hi["turn_id"]
            assert b_hi["audio_base64"] == base64.b64encode(fake_mp3).decode("ascii")

            # Verify idempotency_keys doc has ZERO audio_base64
            idem_docs = db._collections.get("idempotency_keys", {})
            assert len(idem_docs) == 1
            stored_doc = next(iter(idem_docs.values()))
            assert stored_doc["response"]["body"]["audio_base64"] is None
            assert stored_doc["response"]["body"]["include_audio"] is False

            # Verify turn was persisted for /advisor/tts playback
            turn_doc = (
                db.collection("advisor_sessions")
                .document(b_hi["session_id"])
                .collection("turns")
                .document(b_hi["turn_id"])
                .get()
                .to_dict()
            )
            assert turn_doc is not None
            assert turn_doc["uid"] == "farmer_1"
            assert turn_doc["language"] == "hi"

            # B) Silence/noise (<0.45) skips domain router cleanly
            noise_stt = SttResult(
                transcript="",
                detected_language="unknown",
                audio_confidence=0.12,
                is_silence_or_noise=True,
                provider="gemini_audio",
                model="gemini-3.5-flash-lite",
                latency_ms=80.0,
                mime_type="audio/wav",
            )
            with (
                patch("app.api.voice.transcribe_audio", return_value=noise_stt),
                patch("app.advisor.service.handle_advisor_turn") as mock_router,
            ):
                r_noise = client.post(
                    "/advisor/voice-turn",
                    headers={"Authorization": "Bearer tok", "Idempotency-Key": "vt-noise-1"},
                    files={"audio": ("noise.wav", _make_wav_bytes(), "audio/wav")},
                    data={"language": "kn"},
                )
            assert r_noise.status_code == 200
            assert "LOW_AUDIO_CONFIDENCE" in r_noise.json()["warnings"]
            mock_router.assert_not_called()


# ═══════════════════════════════════════════════════════════════════════════
# 4. Multi-Plot "Kal" Asia/Kolkata Date Confirmation + Server Plot Endpoints
# ═══════════════════════════════════════════════════════════════════════════

class TestKalDateAndPlotEndpoints:
    def test_multi_plot_kal_irrigation_resolves_ist_date_and_confirms(self):
        db = _seed_farmer_db()
        kal_stt = SttResult(
            transcript="मैंने कल पानी दिया",
            detected_language="hi",
            audio_confidence=0.92,
            is_silence_or_noise=False,
            provider="gemini_audio",
            model="gemini-3.5-flash-lite",
            latency_ms=105.0,
            mime_type="audio/ogg",
        )
        with (
            patch("app.api.voice.get_firestore_client", return_value=db),
            patch("app.api.advisor.get_firestore_client", return_value=db),
            patch("app.api.advisor.verify_id_token", return_value={"uid": "farmer_1", "firebase": {"sign_in_provider": "password"}}),
            patch("app.api.voice.utc_now", return_value=TEST_NOW),
            patch("app.api.advisor.utc_now", return_value=TEST_NOW),
            TestClient(app) as client,
        ):
            # Turn 1: no plot selected across 2 plots -> asks Which field?
            with patch("app.api.voice.transcribe_audio", return_value=kal_stt):
                r1 = client.post(
                    "/advisor/voice-turn",
                    headers={"Authorization": "Bearer tok", "Idempotency-Key": "kal-1"},
                    files={"audio": ("kal.ogg", _make_ogg_bytes(), "audio/ogg")},
                    data={"language": "hi"},
                )
            assert r1.status_code == 200
            b1 = r1.json()
            assert "Which field" in b1["action_sentence"]
            sid = b1["session_id"]

            # Turn 2: select "North Tomato" -> returns PendingAction for 25 Nov 2026 (TEST_NOW is 26 Nov 2026 IST)
            r2 = client.post(
                "/advisor/turn",
                headers={"Authorization": "Bearer tok", "Idempotency-Key": "kal-2"},
                json={"session_id": sid, "text": "North Tomato", "language": "hi"},
            )
            assert r2.status_code == 200
            b2 = r2.json()
            pa = b2["pending_action"]
            assert pa is not None
            assert pa["action_type"] == "CONFIRM_IRRIGATION"
            assert "25 Nov 2026" in pa["summary"]
            assert pa["payload"]["irrigated_date"] == "2026-11-25"
            assert b2["turn_id"]  # typed turn also bound for /advisor/tts

            # Confirm action atomically
            rc = client.post(
                "/advisor/confirm",
                headers={"Authorization": "Bearer tok", "Idempotency-Key": "kal-confirm-1"},
                json={"session_id": sid, "action_id": pa["action_id"], "payload_hash": pa["payload_hash"]},
            )
            assert rc.status_code == 200
            assert any("irrigation_events" in p for p in rc.json()["written_paths"])

    def test_plots_crud_derives_soil_area_geohash_server_side_and_logs_irrigation(self):
        db = _seed_farmer_db()
        with (
            patch("app.api.voice.get_firestore_client", return_value=db),
            patch("app.api.advisor.verify_id_token", return_value={"uid": "farmer_1", "firebase": {"sign_in_provider": "password"}}),
            TestClient(app) as client,
        ):
            # Submit farmer words + forged derived fields; server must override derived fields
            r_create = client.post(
                "/plots",
                headers={"Authorization": "Bearer tok"},
                json={
                    "plot_name": "Ludhiana Wheat CRI",
                    "crop_id": "wheat",
                    "sowing_date": "2026-11-05",
                    "soil_label": "black_soil",
                    "area_value": 4.0,
                    "input_unit": "killa",
                    "irrigation_type": "flood",
                    "district_code": "PB_LDH",
                    "lat": 30.901,
                    "lng": 75.857,
                    "geohash": "forged_hash",
                    "area_acres": 999.0,
                    "texture_class": "sandy",
                },
            )
            assert r_create.status_code == 201
            created = r_create.json()
            assert created["soil_type"] == "black_cotton"
            assert created["texture_class"] == "clay_loam"
            assert created["area_acres"] == 4.0  # killa in PB == 1 acre
            assert created["location"]["state_code"] == "PB"
            assert created["location"]["district_code"] == "PB_LDH"
            assert created["location"]["geohash"] == encode_geohash(30.901, 75.857, 5)
            assert created["location"]["geohash"] != "forged_hash"

            pid = created["plot_id"]

            # PATCH updates location & guntha -> recomputes area_acres & geohash
            r_patch = client.patch(
                f"/plots/{pid}",
                headers={"Authorization": "Bearer tok"},
                json={
                    "soil_label": "alluvial",
                    "area_value": 40.0,
                    "input_unit": "guntha",
                    "state_code": "KA",
                    "district_code": "KA_DWD",
                    "lat": 15.4589,
                    "lng": 75.0078,
                },
            )
            assert r_patch.status_code == 200
            patched = r_patch.json()
            assert patched["area_acres"] == 1.0  # 40 guntha == 1 acre
            assert patched["texture_class"] == "loam"
            assert patched["location"]["geohash"] == encode_geohash(15.4589, 75.0078, 5)

            # POST /plots/{id}/irrigation-events logs event & updates last_irrigated_at
            r_irr = client.post(f"/plots/{pid}/irrigation-events", headers={"Authorization": "Bearer tok"}, json={})
            assert r_irr.status_code == 200
            irr_body = r_irr.json()
            assert irr_body["plot_id"] == pid
            assert "IST" in irr_body["irrigated_at_ist"]
            saved_plot = db.collection("users").document("farmer_1").collection("plots").document(pid).get().to_dict()
            assert saved_plot["last_irrigated_at"] is not None


def test_gate8_asr_nlu_and_scenario2_wheat_fixes(monkeypatch):
    monkeypatch.delenv("DATA_GOV_API_KEY", raising=False)
    from app.advisor.router import classify_intent, handle_advisor_turn
    from app.advisor.schemas import AdvisorTurnRequest
    from tests.test_advisor_golden_mock import TEST_NOW, _build_scenario, _mock_http_response

    # Real ASR transcripts observed in Gate 8 must classify accurately (safety refusal never falls to SPRAY_WINDOW)
    assert classify_intent("ಯಾವ ಕೀಟನಾಶಕವನ್ನು ಎಷ್ಟು ಎಂ ಎಲ್ ಸಿಂಪಡಿಸಬೇಕು?", "kn")[0] == "PESTICIDE_DOSE_REFUSAL"
    assert classify_intent("ಮನ್ನಿನ ಆರೋಗ್ಯ ಕಾರ್ಡ್ ಸ್ಕ್ಯಾನ್ ಮಾಡಿ", "kn")[0] == "SHC_SCAN"
    assert classify_intent("ಹೊಸ ಪ್ಲಾಟ್ ಎರಡು ಬಿಘಾ ಟೊಮೆಟೊ ಸೇಲ್ ಇದೆ", "kn")[0] == "PLOT_SETUP"
    assert classify_intent("Hubballi mandiyalli tomato bele eshtu?", "kn")[0] == "SELL_OR_HOLD"
    assert classify_intent("tomato yelighe indu simpedane madabahude", "kn")[0] == "SPRAY_WINDOW"
    assert classify_intent("40 quintal gehun aaj beche ya roke", "hi")[0] == "SELL_OR_HOLD"
    assert classify_intent("mitti swasthya card scan karen", "hi")[0] == "SHC_SCAN"
    assert classify_intent("Kapus ko godam me rakhna faydemand hai?", "hi")[0] == "SELL_OR_HOLD"
    assert classify_intent("Kya agle dino mein pala ya loo ka khatra hai?", "hi")[0] == "SEASONAL_RISK"

    # Explicit wheat SELL_OR_HOLD when farmer owns tomato + onion open batches evaluates wheat MSP vs APMC cleanly
    db, env_ctx, _ = _build_scenario("ka_tomato_dry")
    uid = env_ctx["uid"]
    db.collection("inventory_batches").document("b_tom").set(
        {"batch_id": "b_tom", "farmer_id": uid, "crop_id": "tomato", "quantity_qtl": 40.0, "status": "LISTED_ACTIVE"}
    )
    db.collection("inventory_batches").document("b_oni").set(
        {"batch_id": "b_oni", "farmer_id": uid, "crop_id": "onion", "quantity_qtl": 80.0, "status": "DRAFT"}
    )
    with patch("app.advisor.router.fetch_mandi_prices") as mock_mandi:
        from app.tools.market_tools import fetch_mandi_prices
        # Exercise offline cache lookup directly by clearing DATA_GOV_API_KEY
        mock_mandi.side_effect = lambda crop_id, state="Karnataka", district=None: fetch_mandi_prices(crop_id=crop_id, state=state, district=district)
        resp = handle_advisor_turn(
            AdvisorTurnRequest(uid=uid, text="40 क्विंटल गेहूं आज बेचें या रोकें?", language="hi"),
            db=db,
            resolved_uid=uid,
            now=TEST_NOW,
        )
    assert resp.intent == "SELL_OR_HOLD"
    assert resp.card_summary.fields.get("recommended_decision") == "MSP_RECOMMENDED"

    # Ludhiana wheat at 21 DAS flags CRI critical stage
    db2, env_ctx2, _ = _build_scenario("pb_wheat_dry")
    uid2 = env_ctx2["uid"]
    db2.collection("users").document(uid2).collection("plots").document("p_wht").update(
        {"sowing_date": (TEST_NOW - timedelta(days=21)).date().isoformat(), "last_irrigated_at": None}
    )
    with patch("httpx.get", return_value=_mock_http_response(env_ctx2["weather_payload"])):
        resp2 = handle_advisor_turn(
            AdvisorTurnRequest(uid=uid2, text="क्या आज गेहूं में पानी देना है?", language="hi"),
            db=db2,
            resolved_uid=uid2,
            now=TEST_NOW,
        )
    assert resp2.card_summary.fields.get("critical_stage") == "CRI (Crown Root Initiation)"
    assert "WHEAT_CRI_CRITICAL_STAGE" in resp2.warnings


def test_cors_private_network_preflight_for_hosted_web_app():
    with TestClient(app) as client:
        res = client.options(
            "/advisor/voice-turn",
            headers={
                "Origin": "https://kisaansaathi-28cec.web.app",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,x-firebase-appcheck,idempotency-key",
                "Access-Control-Request-Private-Network": "true",
            },
        )
    assert res.status_code == 200
    assert res.headers.get("access-control-allow-origin") == "https://kisaansaathi-28cec.web.app"
    assert res.headers.get("access-control-allow-private-network") == "true"
