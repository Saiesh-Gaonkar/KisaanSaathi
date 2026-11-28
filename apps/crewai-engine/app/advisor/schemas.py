"""
advisor/schemas.py — Shared Pydantic v2 schemas for the Stateless Advisor Router (Phase 2.5).

Defines PendingAction, NumberSpec, DataFreshness, ProvenanceSummary,
AdvisorTurnRequest, and AdvisorTurnResponse.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


# ---------------------------------------------------------------------------
# Shared typed-token and provenance models
# ---------------------------------------------------------------------------

class NumberSpec(BaseModel):
    """Typed numeric token for grounding-safe rendering."""
    value: Decimal | float | int
    unit_key: str | None = None
    decimals: int = 2
    format_style: Literal["indian_currency", "indian_number", "plain"] = "plain"


class DataFreshness(BaseModel):
    """Tracks staleness of upstream data sources."""
    weather_fetched_at: str | None = None
    weather_age_min: float | None = None
    weather_is_stale: bool = False
    soil_profile_age_days: int | None = None
    soil_profile_is_stale: bool = False
    mandi_fetched_at: str | None = None


class ProvenanceSummary(BaseModel):
    """Compact provenance metadata (never raw multi-day blobs; protects 1 MiB cap)."""
    tool_name: str
    source: str
    fetched_at: str
    is_fallback: bool = False
    verified: bool = False
    key_scalars: dict[str, Any] = Field(default_factory=dict)


class PendingAction(BaseModel):
    """
    Server-generated confirmation-required action.
    The client must echo action_id + payload_hash in POST /advisor/confirm
    to execute the write.
    """
    action_id: str
    action_type: Literal[
        "SAVE_SOIL_PROFILE",
        "CONFIRM_IRRIGATION",
        "CONFIRM_SPRAY",
        "SAVE_PLOT",
    ]
    summary: str
    payload: dict[str, Any] = Field(default_factory=dict)
    payload_hash: str = ""
    expires_at: str = ""
    consumed: bool = False

    def compute_payload_hash(self) -> str:
        """SHA-256 of canonical JSON payload."""
        canonical = json.dumps(self.payload, sort_keys=True, default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def model_post_init(self, __context: Any) -> None:
        if not self.payload_hash and self.payload:
            self.payload_hash = self.compute_payload_hash()


# ---------------------------------------------------------------------------
# Advisor Turn Request / Response
# ---------------------------------------------------------------------------

IrrigationDecision = Literal[
    "IRRIGATE_NOW",
    "IRRIGATE_LATER",
    "SKIP_RAIN",
    "SKIP_MOIST_SOIL",
    "NOT_APPLICABLE_RAINFED",
    "STOP_PREHARVEST_DRAIN",
]

AdvisorIntent = Literal[
    "IRRIGATION_CHECK",
    "SPRAY_WINDOW",
    "SELL_OR_HOLD",
    "SOIL_HEALTH",
    "SHC_SCAN",
    "SEASONAL_RISK",
    "PLOT_SETUP",
    "CONFIRM_ACTION",
    "PESTICIDE_DOSE_REFUSAL",
    "LOAN_SUBSIDY_OUT_OF_SCOPE",
    "GREETING",
    "UNKNOWN",
]

SmsEncoding = Literal["GSM-7", "UCS-2"]


class AdvisorTurnRequest(BaseModel):
    """Inbound turn from portal (Firebase Auth) or Hermes (OIDC gateway)."""
    # Caller identity — exactly one of uid or (channel + external_id).
    uid: str | None = None
    channel: Literal["web", "telegram", "whatsapp"] | None = None
    external_id: str | None = None

    session_id: str | None = None
    text: str | None = None
    image_base64: str | None = None
    image_gcs_uri: str | None = None
    location_override: dict[str, Any] | None = None
    plot_id: str | None = None
    batch_id: str | None = None
    standing_water_observed: bool | None = None
    language: str | None = None
    deep_simulation: bool = False


class CardSummary(BaseModel):
    """Structured card for rich clients (web/app)."""
    title: str = ""
    subtitle: str = ""
    fields: dict[str, Any] = Field(default_factory=dict)


class AdvisorTurnResponse(BaseModel):
    """Full advisor response envelope."""
    session_id: str
    turn_id: str | None = None
    language: str = "en"
    intent: AdvisorIntent = "UNKNOWN"
    confidence: float = 0.0
    action_sentence: str = ""
    explanation_text: str = ""
    spoken_text: str = ""
    card_summary: CardSummary = Field(default_factory=CardSummary)
    sms_preview: str = ""
    sms_encoding: SmsEncoding = "GSM-7"
    sms_segments: int = 1
    data_freshness: DataFreshness = Field(default_factory=DataFreshness)
    pending_action: PendingAction | None = None
    escalation: str | None = None
    warnings: list[str] = Field(default_factory=list)
    provenance: list[ProvenanceSummary] = Field(default_factory=list)
    grounding_passed: bool = True
    used_fallback_template: bool = False
    # Voice / Multimodal extensions (optional, backwards-compatible with Phase 2.5)
    transcript: str | None = None
    detected_language: str | None = None
    audio_confidence: float | None = None
    suggested_language_switch: str | None = None
    needs_transcript_confirmation: bool = False
    include_audio: bool = False
    audio_base64: str | None = None
    audio_mime_type: str | None = None
    tts_status: str | None = None


class AdvisorConfirmRequest(BaseModel):
    """Single-use payload-hashed confirmation payload for POST /advisor/confirm."""

    session_id: str
    action_id: str
    payload_hash: str = Field(min_length=64, max_length=64)
    uid: str | None = None
    channel: Literal["web", "telegram", "whatsapp"] | None = None
    external_id: str | None = None


class AdvisorConfirmResponse(BaseModel):
    """Server-authoritative confirmation result."""

    session_id: str
    action_id: str
    action_type: str
    status: Literal["CONFIRMED"] = "CONFIRMED"
    written_paths: list[str] = Field(default_factory=list)
    message: str
