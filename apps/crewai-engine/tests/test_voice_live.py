r"""
test_voice_live.py — Sub-Phase 3A Live Vertex Gemini STT + Cloud TTS Chirp 3: HD Sanity Test.

Marked `@pytest.mark.slow` so standard `pytest` runs remain zero-cost and offline.
Run explicitly via:
    .\.venv\Scripts\python.exe -m pytest tests/test_voice_live.py -m slow -v -s
"""

from __future__ import annotations

import base64

import pytest
from google.cloud import texttospeech

from app.advisor.stt_service import transcribe_audio
from app.advisor.tts_service import synthesize_spoken_text


@pytest.mark.slow
def test_live_2clip_vertex_stt_and_cloud_tts_chirp3():
    # Clip 1: English WAV via Cloud TTS -> Vertex Gemini STT round-trip + Cloud TTS reply
    tts_client = texttospeech.TextToSpeechClient()
    en_audio = tts_client.synthesize_speech(
        input=texttospeech.SynthesisInput(text="Should I irrigate my tomato field today?"),
        voice=texttospeech.VoiceSelectionParams(language_code="en-IN", name="en-IN-Chirp3-HD-Aoede"),
        audio_config=texttospeech.AudioConfig(
            audio_encoding=texttospeech.AudioEncoding.LINEAR16,
            sample_rate_hertz=16000,
        ),
        timeout=5.0,
    ).audio_content
    assert len(en_audio) > 500

    stt_en = transcribe_audio(en_audio, mime_type="audio/wav", language_hint="en")
    print(f"[LIVE STT EN] transcript={stt_en.transcript!r} lang={stt_en.detected_language} conf={stt_en.audio_confidence}")
    assert not stt_en.is_silence_or_noise
    assert "tomato" in stt_en.transcript.lower() or "irrigate" in stt_en.transcript.lower()

    # Clip 2: Hindi WAV via Cloud TTS -> Vertex Gemini STT + Chirp 3 HD Hindi & Kannada TTS synthesis
    hi_audio = tts_client.synthesize_speech(
        input=texttospeech.SynthesisInput(text="गेहूं के लिए आज मंडी भाव क्या है?"),
        voice=texttospeech.VoiceSelectionParams(language_code="hi-IN", name="hi-IN-Chirp3-HD-Aoede"),
        audio_config=texttospeech.AudioConfig(
            audio_encoding=texttospeech.AudioEncoding.LINEAR16,
            sample_rate_hertz=16000,
        ),
        timeout=5.0,
    ).audio_content
    stt_hi = transcribe_audio(hi_audio, mime_type="audio/wav", language_hint="hi")
    print(f"[LIVE STT HI] transcript={stt_hi.transcript!r} lang={stt_hi.detected_language} conf={stt_hi.audio_confidence}")
    assert not stt_hi.is_silence_or_noise
    assert len(stt_hi.transcript.strip()) > 3

    tts_kn = synthesize_spoken_text("ಟೊಮೆಟೊ ಬೆಳೆಗೆ ಇಂದು ಬೆಳಿಗ್ಗೆ 45 mm ನೀರು ಕೊಡಿ.", language="kn")
    print(f"[LIVE TTS KN] status={tts_kn.tts_status} voice={tts_kn.voice_name} lat={tts_kn.latency_ms}ms")
    assert tts_kn.tts_status == "ok"
    assert tts_kn.audio_base64 is not None
    decoded = base64.b64decode(tts_kn.audio_base64)
    assert len(decoded) > 1000
