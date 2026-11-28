"""
config.py — Native Google Gen AI SDK & CrewAI >= 1.15.0 runtime configuration.

Spec Section 0.1 & 0.2:
  - Locked model: gemini-3.5-flash-lite
  - Native CrewAI Google Gen AI SDK provider (NO LiteLLM vertex_ai/... strings)
  - Explicit thinking_level: "medium" (Market & Logistics) / "high" (Strategist)
  - Environment-only provider toggle via GOOGLE_GENAI_USE_VERTEXAI=true|false
"""

from __future__ import annotations

import contextvars
import os
from contextlib import contextmanager
from typing import Any, Iterator

from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_GCP_PROJECT = "kisaansaathi-28cec"
DEFAULT_VERTEX_LOCATION = "global"
DEFAULT_AGMARKNET_URL = "https://api.data.gov.in/resource/9ef84268-d588-465a-a308-a864a43d0070"


@contextmanager
def _isolated_env(overrides: dict[str, str | None]) -> Iterator[None]:
    """Temporarily adjust env vars so GeminiCompletion picks the exact requested backend."""
    previous: dict[str, str | None] = {k: os.environ.get(k) for k in overrides}
    try:
        for key, val in overrides.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        yield
    finally:
        for key, prev_val in previous.items():
            if prev_val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = prev_val


class Settings:
    """Dynamic environment-backed settings supporting runtime toggle tests."""

    @property
    def GOOGLE_GENAI_USE_VERTEXAI(self) -> bool:
        raw = os.environ.get("GOOGLE_GENAI_USE_VERTEXAI")
        if raw is not None:
            return raw.strip().lower() in ("true", "1", "yes")
        # Legacy fallback if only LLM_PROVIDER was set
        return os.environ.get("LLM_PROVIDER", "false").strip().lower() == "vertex_ai"

    @property
    def GOOGLE_CLOUD_PROJECT(self) -> str:
        return (
            os.environ.get("GOOGLE_CLOUD_PROJECT")
            or os.environ.get("VERTEX_AI_PROJECT")
            or os.environ.get("FIREBASE_PROJECT_ID")
            or DEFAULT_GCP_PROJECT
        )

    @property
    def GOOGLE_CLOUD_LOCATION(self) -> str:
        return os.environ.get("GOOGLE_CLOUD_LOCATION") or DEFAULT_VERTEX_LOCATION

    @property
    def GEMINI_MODEL(self) -> str:
        return os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)

    @property
    def GEMINI_API_KEY(self) -> str:
        return os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or ""

    @property
    def GOOGLE_APPLICATION_CREDENTIALS(self) -> str:
        return os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "")

    @property
    def FIREBASE_PROJECT_ID(self) -> str:
        return os.environ.get("FIREBASE_PROJECT_ID", DEFAULT_GCP_PROJECT)

    @property
    def GOOGLE_MAPS_API_KEY(self) -> str:
        return os.environ.get("GOOGLE_MAPS_API_KEY", "")

    @property
    def DATA_GOV_API_KEY(self) -> str:
        explicit = os.environ.get("DATA_GOV_API_KEY", "").strip()
        if explicit:
            return explicit
        legacy = os.environ.get("AGMARKNET_API_URL", "").strip()
        if legacy and not legacy.startswith(("http://", "https://")):
            return legacy
        return ""

    @property
    def AGMARKNET_API_URL(self) -> str:
        val = os.environ.get("AGMARKNET_API_URL", "").strip()
        if val.startswith(("http://", "https://")):
            return val
        return DEFAULT_AGMARKNET_URL

    @property
    def BOT_WEBHOOK_SECRET(self) -> str:
        return os.environ.get("BOT_WEBHOOK_SECRET", "")

    @property
    def TELEGRAM_BOT_USERNAME(self) -> str:
        return os.environ.get("TELEGRAM_BOT_USERNAME", "KisaanSaathiBot")

    @property
    def TASKS_INVOKER_SA_EMAIL(self) -> str:
        return os.environ.get("TASKS_INVOKER_SA_EMAIL", "").strip()

    @property
    def CLOUD_TASKS_AUDIENCE(self) -> str:
        return (
            os.environ.get("CLOUD_TASKS_AUDIENCE", "").strip()
            or os.environ.get("CREWAI_ENGINE_URL", "").strip()
        ).rstrip("/")

    @property
    def INTERNAL_TASKS_SECRET(self) -> str:
        return os.environ.get("INTERNAL_TASKS_SECRET", "").strip()

    @property
    def APP_CHECK_ENFORCED(self) -> bool:
        return os.environ.get("APP_CHECK_ENFORCED", "false").strip().lower() in (
            "true",
            "1",
            "yes",
        )

    @property
    def OPEN_METEO_API_KEY(self) -> str:
        return os.environ.get("OPEN_METEO_API_KEY", "").strip()

    @property
    def OPEN_METEO_BASE_URL(self) -> str:
        val = os.environ.get("OPEN_METEO_BASE_URL", "").strip()
        return val or "https://api.open-meteo.com/v1/forecast"

    @property
    def GOOGLE_WEATHER_API_KEY(self) -> str:
        return os.environ.get("GOOGLE_WEATHER_API_KEY", "").strip()

    @property
    def GOOGLE_WEATHER_FALLBACK_ENABLED(self) -> bool:
        return os.environ.get("GOOGLE_WEATHER_FALLBACK_ENABLED", "false").strip().lower() in (
            "true",
            "1",
            "yes",
        )

    @property
    def MCP_API_TOKEN(self) -> str:
        return os.environ.get("MCP_API_TOKEN", "").strip()

    @property
    def MCP_RATE_LIMIT_PER_MIN(self) -> int:
        try:
            return max(1, int(os.environ.get("MCP_RATE_LIMIT_PER_MIN", "30")))
        except ValueError:
            return 30

    @property
    def HERMES_SERVICE_ACCOUNT_EMAIL(self) -> str:
        return os.environ.get("HERMES_SERVICE_ACCOUNT_EMAIL", "").strip()

    @property
    def CLOUD_RUN_URL(self) -> str:
        return (
            os.environ.get("CLOUD_RUN_URL", "").strip()
            or os.environ.get("CREWAI_ENGINE_URL", "").strip()
        ).rstrip("/")

    @property
    def ADVISOR_RATE_LIMIT_PER_MIN(self) -> int:
        try:
            return max(1, int(os.environ.get("ADVISOR_RATE_LIMIT_PER_MIN", "20")))
        except ValueError:
            return 20

    @property
    def ADVISOR_USE_LLM_EXPLANATIONS(self) -> bool:
        return os.environ.get("ADVISOR_USE_LLM_EXPLANATIONS", "false").strip().lower() in (
            "true",
            "1",
            "yes",
        )

    @property
    def STT_PROVIDER(self) -> str:
        val = os.environ.get("STT_PROVIDER", "gemini_audio").strip().lower()
        return val if val in ("gemini_audio", "cloud_stt_chirp3") else "gemini_audio"

    @property
    def CLOUD_STT_LOCATION(self) -> str:
        return os.environ.get("CLOUD_STT_LOCATION", "us").strip() or "us"

    @property
    def TTS_PROVIDER(self) -> str:
        val = os.environ.get("TTS_PROVIDER", "cloud_tts_chirp3").strip().lower()
        return val or "cloud_tts_chirp3"

    @property
    def TTS_TIMEOUT_SECONDS(self) -> float:
        try:
            return max(0.5, float(os.environ.get("TTS_TIMEOUT_SECONDS", "3.0")))
        except ValueError:
            return 3.0

    @property
    def TTS_ALLOW_PREVIEW_PA(self) -> bool:
        return os.environ.get("TTS_ALLOW_PREVIEW_PA", "true").strip().lower() in (
            "true",
            "1",
            "yes",
        )

    @property
    def VOICE_UID_RATE_LIMIT_PER_MIN(self) -> int:
        try:
            return max(1, int(os.environ.get("VOICE_UID_RATE_LIMIT_PER_MIN", "15")))
        except ValueError:
            return 15

    @property
    def VOICE_IP_RATE_LIMIT_PER_MIN(self) -> int:
        try:
            return max(1, int(os.environ.get("VOICE_IP_RATE_LIMIT_PER_MIN", "30")))
        except ValueError:
            return 30

    @property
    def CORS_ORIGINS(self) -> list[str]:
        raw = os.environ.get("CORS_ORIGINS", "").strip()
        if raw:
            origins = [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]
            if origins:
                return origins
        return [
            "http://localhost:5173",
            "http://localhost:3000",
            "http://127.0.0.1:5173",
            "http://127.0.0.1:3000",
            "https://kisaansaathi-28cec.web.app",
            "https://kisaansaathi-28cec.firebaseapp.com",
        ]

    @staticmethod
    def build_thinking_config(thinking_level: str = "medium") -> types.ThinkingConfig:
        level_map = {
            "minimal": types.ThinkingLevel.MINIMAL,
            "low": types.ThinkingLevel.LOW,
            "medium": types.ThinkingLevel.MEDIUM,
            "high": types.ThinkingLevel.HIGH,
        }
        norm = thinking_level.strip().lower()
        if norm not in level_map:
            raise ValueError(
                f"Invalid thinking_level '{thinking_level}'. Expected one of {list(level_map)}"
            )
        return types.ThinkingConfig(
            include_thoughts=True,
            thinking_level=level_map[norm],
        )

    def get_crewai_llm(
        self,
        thinking_level: str = "medium",
        temperature: float = 0.1,
    ):
        """
        Instantiate CrewAI's native GeminiCompletion (google-genai SDK) directly.
        Never falls back to LiteLLM.
        """
        from crewai import LLM
        from crewai.llms.providers.gemini.completion import GeminiCompletion

        model_name = self.GEMINI_MODEL
        if not model_name.startswith("gemini/"):
            crewai_model = f"gemini/{model_name}"
        else:
            crewai_model = model_name

        thinking_config = self.build_thinking_config(thinking_level)
        use_vertex = self.GOOGLE_GENAI_USE_VERTEXAI

        if use_vertex:
            env_mask = {
                "GOOGLE_GENAI_USE_VERTEXAI": "true",
                "GOOGLE_CLOUD_PROJECT": self.GOOGLE_CLOUD_PROJECT,
                "GOOGLE_CLOUD_LOCATION": self.GOOGLE_CLOUD_LOCATION,
                "GEMINI_API_KEY": None,
                "GOOGLE_API_KEY": None,
            }
            with _isolated_env(env_mask):
                llm = LLM(
                    model=crewai_model,
                    use_vertexai=True,
                    project=self.GOOGLE_CLOUD_PROJECT,
                    location=self.GOOGLE_CLOUD_LOCATION,
                    temperature=temperature,
                    thinking_config=thinking_config,
                )
        else:
            api_key = self.GEMINI_API_KEY
            env_mask = {
                "GOOGLE_GENAI_USE_VERTEXAI": "false",
                "GOOGLE_CLOUD_PROJECT": None,
                "GOOGLE_CLOUD_LOCATION": None,
                "GEMINI_API_KEY": api_key or None,
                "GOOGLE_API_KEY": None,
            }
            with _isolated_env(env_mask):
                llm = LLM(
                    model=crewai_model,
                    use_vertexai=False,
                    api_key=api_key or "missing-key-placeholder",
                    temperature=temperature,
                    thinking_config=thinking_config,
                )

        if not isinstance(llm, GeminiCompletion):
            raise RuntimeError(
                f"Expected native GeminiCompletion, got {type(llm).__name__} (LiteLLM fallback is forbidden)."
            )
        return llm

    _genai_clients: dict[tuple[bool, str, str, str], genai.Client] = {}

    def get_genai_client(self) -> genai.Client:
        """Return a native google-genai Client honoring GOOGLE_GENAI_USE_VERTEXAI (cached per config)."""
        key = (
            self.GOOGLE_GENAI_USE_VERTEXAI,
            self.GOOGLE_CLOUD_PROJECT if self.GOOGLE_GENAI_USE_VERTEXAI else "",
            self.GOOGLE_CLOUD_LOCATION if self.GOOGLE_GENAI_USE_VERTEXAI else "",
            "" if self.GOOGLE_GENAI_USE_VERTEXAI else self.GEMINI_API_KEY,
        )
        client = self._genai_clients.get(key)
        if client is not None:
            return client

        if self.GOOGLE_GENAI_USE_VERTEXAI:
            client = genai.Client(
                vertexai=True,
                project=self.GOOGLE_CLOUD_PROJECT,
                location=self.GOOGLE_CLOUD_LOCATION,
            )
        else:
            client = genai.Client(
                vertexai=False,
                api_key=self.GEMINI_API_KEY,
            )
        self._genai_clients[key] = client
        return client


def extract_llm_token_telemetry(llm: Any) -> dict[str, int]:
    """
    Extract prompt, thoughts, and candidate token counts from a native GeminiCompletion
    or token-usage summary dict for Gate 4 benchmarking.
    """
    summary: dict[str, Any] = {}
    if hasattr(llm, "get_token_usage_summary"):
        raw = llm.get_token_usage_summary()
        if isinstance(raw, dict):
            summary = raw
        elif hasattr(raw, "model_dump"):
            summary = raw.model_dump()
    elif isinstance(llm, dict):
        summary = llm

    prompt_tokens = int(summary.get("prompt_token_count") or summary.get("prompt_tokens") or 0)
    thoughts_tokens = int(
        summary.get("thoughts_token_count") or summary.get("reasoning_tokens") or 0
    )
    candidates_tokens = int(
        summary.get("candidates_token_count")
        or max(0, int(summary.get("completion_tokens") or 0) - thoughts_tokens)
    )
    total_tokens = int(
        summary.get("total_token_count")
        or summary.get("total_tokens")
        or (prompt_tokens + thoughts_tokens + candidates_tokens)
    )

    return {
        "prompt_token_count": prompt_tokens,
        "thoughts_token_count": thoughts_tokens,
        "candidates_token_count": candidates_tokens,
        "total_token_count": total_tokens,
    }


_source_telemetry_var: contextvars.ContextVar[dict[str, str] | None] = contextvars.ContextVar(
    "ks_source_telemetry", default=None
)
_crew_runtime_var: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "ks_crew_runtime", default=None
)


def reset_source_telemetry() -> None:
    _source_telemetry_var.set({})


def record_source_telemetry(key: str, value: str) -> None:
    cur = dict(_source_telemetry_var.get() or {})
    cur[key] = value
    _source_telemetry_var.set(cur)


def get_source_telemetry() -> dict[str, str]:
    return dict(_source_telemetry_var.get() or {})


def set_crew_runtime_context(ctx: dict[str, Any] | None) -> contextvars.Token:
    return _crew_runtime_var.set(ctx)


def get_crew_runtime_context() -> dict[str, Any] | None:
    return _crew_runtime_var.get()


def reset_crew_runtime_context(token: contextvars.Token) -> None:
    _crew_runtime_var.reset(token)


settings = Settings()
