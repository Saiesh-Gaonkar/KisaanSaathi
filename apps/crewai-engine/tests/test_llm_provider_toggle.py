"""
test_llm_provider_toggle.py — CI Smoke Test (Spec Section 0.1).

Verifies that BOTH:
  - GOOGLE_GENAI_USE_VERTEXAI=true (Vertex AI global endpoint)
  - GOOGLE_GENAI_USE_VERTEXAI=false (Google AI Studio / GEMINI_API_KEY)
instantiate CrewAI's native GeminiCompletion (google-genai SDK) without
falling back to LiteLLM, and honor explicit thinking_level settings.
"""

from crewai.llms.providers.gemini.completion import GeminiCompletion
from google.genai import types

from app.config import extract_llm_token_telemetry, settings


def test_vertex_ai_global_provider_instantiates_native_sdk(monkeypatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "kisaansaathi-28cec")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "global")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    monkeypatch.setenv("GEMINI_API_KEY", "should-be-ignored-in-vertex-mode")

    llm_med = settings.get_crewai_llm(thinking_level="medium")
    llm_high = settings.get_crewai_llm(thinking_level="high")

    assert isinstance(llm_med, GeminiCompletion)
    assert isinstance(llm_high, GeminiCompletion)
    assert llm_med.model == "gemini-3.5-flash-lite"
    assert llm_med.use_vertexai is True
    assert llm_med.project == "kisaansaathi-28cec"
    assert llm_med.location == "global"
    assert llm_med.api_key is None

    assert llm_med.thinking_config.thinking_level == types.ThinkingLevel.MEDIUM
    assert llm_high.thinking_config.thinking_level == types.ThinkingLevel.HIGH


def test_google_ai_studio_provider_instantiates_native_sdk(monkeypatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "false")
    monkeypatch.setenv("GEMINI_API_KEY", "test-ai-studio-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

    llm = settings.get_crewai_llm(thinking_level="medium")

    assert isinstance(llm, GeminiCompletion)
    assert llm.model == "gemini-3.5-flash-lite"
    assert llm.use_vertexai is False
    assert llm.api_key == "test-ai-studio-key"
    assert llm._get_sync_client().vertexai is False
    assert llm.thinking_config.thinking_level == types.ThinkingLevel.MEDIUM


def test_token_telemetry_extracts_thoughts_and_candidates():
    telemetry = extract_llm_token_telemetry({
        "prompt_token_count": 1200,
        "reasoning_tokens": 350,
        "candidates_token_count": 210,
        "total_token_count": 1760,
    })
    assert telemetry == {
        "prompt_token_count": 1200,
        "thoughts_token_count": 350,
        "candidates_token_count": 210,
        "total_token_count": 1760,
    }
