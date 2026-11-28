"""
schemas.py — Shared Pydantic v2 schemas across tools, MCP, CrewAI, and FastAPI.
"""

from __future__ import annotations

from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")

CropId = Literal[
    "tomato",
    "onion",
    "green_chilli",
    "potato",
    "paddy",
    "maize",
    "cotton",
    "banana",
    "turmeric",
    "wheat",
    "mustard",
    "bajra",
    "gram",
]

ChannelType = Literal["DIRECT_BUYER", "APMC_MANDI", "COLD_STORAGE"]
DeliveryTerm = Literal["EX_FARM", "FOR_MANDI"]
MandiFeeMode = Literal["karnataka_statutory", "passthrough_estimate"]


class UnifiedLocation(BaseModel):
    state_code: str = "KA"
    state: str = "Karnataka"
    district_code: str = "KA_DWD"
    district: str = "Dharwad"
    taluk: str | None = None
    village: str = "Hubballi"
    pincode: str | None = None
    nearest_mandi_id: str | None = None
    formatted_address: str = ""
    lat: float
    lng: float
    geohash: str = "tdr2u"
    source: Literal["gps", "geocode", "manual"] = "manual"


class ToolResponse(BaseModel, Generic[T]):
    """Mandatory provenance envelope for every external/domain tool (Spec §2.1)."""

    tool_name: str
    source: str
    fetched_at: str
    is_fallback: bool
    attribution: str | None = None
    data: T


class WeatherDayForecast(BaseModel):
    date: str
    temp_min_c: float
    temp_max_c: float
    rain_mm: float
    rain_prob_pct: float
    et0_mm: float


class WeatherData(BaseModel):
    lat: float
    lng: float
    district: str
    days: int
    temp_min_c: float
    temp_max_c: float
    humidity_pct: float
    rain_mm_24h: float
    rain_prob_12h_pct: float
    rain_prob_72h_pct: float
    et0_mm_day: float
    soil_moisture_0_27cm: float
    daily_forecast: list[WeatherDayForecast] = Field(default_factory=list)


class SoilProfileData(BaseModel):
    lat: float
    lng: float
    district: str
    soil_type: str
    texture: str
    ph: float
    ec_ds_m: float
    oc_pct: float
    n_kg_ha: float
    p_kg_ha: float
    k_kg_ha: float
    s_ppm: float | None = None
    zn_ppm: float | None = None
    fe_ppm: float | None = None
    b_ppm: float | None = None
    mn_ppm: float | None = None
    cu_ppm: float | None = None
    plot_id: str | None = None


class MandiPriceEntry(BaseModel):
    mandi_name: str
    state: str
    district: str
    lat: float | None = None
    lng: float | None = None
    modal_price: float
    min_price: float
    max_price: float
    prev_week_modal_price: float | None = None
    week_over_week_pct_change: float | None = None
    last_updated: str


class MandiFeeScheduleInfo(BaseModel):
    mode: MandiFeeMode
    tau_cess: float
    mu_commission: float
    omega_weighing_hamali: float
    statutory_bearer: str
    statutory_note: str


class MandiPricesData(BaseModel):
    crop_id: str
    crop_display_name: str
    state: str
    district: str | None = None
    mandis: dict[str, MandiPriceEntry]
    best_mandi: str | None = None
    best_modal_price: float = 0.0
    glut_detected: bool = False
    max_wow_drop_pct: float = 0.0
    mandi_fee_schedule: MandiFeeScheduleInfo


class RecommendationCard(BaseModel):
    rank: int
    channel_type: ChannelType
    channel_name: str
    delivery_term: DeliveryTerm
    mandi_fee_mode: MandiFeeMode = "karnataka_statutory"
    statutory_note: str = ""
    bid_id: str | None = None
    buyer_id: str | None = None
    route_id: str | None = None
    transporter_id: str | None = None
    dispatch_mode: Literal["SINGLE_TRIP", "SPLIT_LOAD", "FARMGATE_PICKUP", "COLD_HOLD"] = "SINGLE_TRIP"
    trips_required: int = 1
    hold_days: int = 0
    distance_km: float = 0.0
    is_backhaul: bool = False
    gross_revenue: float
    c_logistics: float
    c_mandi: float
    c_shrinkage: float
    c_holding: float = 0.0
    p_trust: float
    buyer_penalty: float = 0.0
    transporter_penalty: float = 0.0
    net_realization: float
    effective_price_per_qtl: float
    rationale_template_id: str
    economic_rationale: str
    economic_rationale_localized: dict[str, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class SimulateNetRealizationData(BaseModel):
    batch_id: str | None = None
    crop_id: str
    quantity_qtl: float
    fee_mode: MandiFeeMode
    recommendations: list[RecommendationCard]
    rejected_bids: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class CropDiseaseClassification(BaseModel):
    """Structured output schema for Gemini Vision classifier only (no treatment text)."""

    crop_id: CropId
    disease_label: str
    confidence: float = Field(ge=0.0, le=1.0)
    severity: Literal["low", "moderate", "high", "unknown"] = "unknown"


class LeafDiagnosisData(BaseModel):
    crop_id: str
    disease_label: str
    confidence: float
    severity: Literal["low", "moderate", "high", "unknown"]
    treatment_id: str | None = None
    chemical_active: str | None = None
    dosage: str | None = None
    phi_days: int | None = None
    cultural_controls: list[str] = Field(default_factory=list)
    spray_weather_checked: bool = False
    spray_safe_now: bool | None = None
    rain_prob_12h_pct: float | None = None
    escalated_to_kvk: bool = False
    kvk_advisory: str
    localized_advice: dict[str, str] = Field(default_factory=dict)


# ──────────────────────────────────────────────
# FastAPI Phase 3 Server-Authoritative Endpoint Schemas (Spec §3.4)
# ──────────────────────────────────────────────

class SimulateRequest(BaseModel):
    batch_id: str
    trigger: Literal["manual", "auto_bid_debounce"] = "manual"
    fee_mode: MandiFeeMode | None = None


class SimulateResponse(BaseModel):
    batch_id: str
    status: str
    simulation_state: str = "COMPLETED"
    recommendations_count: int = 0
    rejected_bids_count: int = 0
    message: str
    recommendations: list[dict[str, Any]] = Field(default_factory=list)
    data_sources: dict[str, Any] = Field(default_factory=dict)


class PublishBatchResponse(BaseModel):
    batch_id: str
    status: str
    message: str


class CreateDealRequest(BaseModel):
    batch_id: str
    bid_id: str
    route_id: str | None = None
    expected_bid_revision: int | None = None


class CreateDealResponse(BaseModel):
    deal_id: str
    batch_id: str
    bid_id: str
    bid_revision_locked: int = 0
    route_id: str | None = None
    delivery_term: DeliveryTerm
    trips_required: int
    status: str
    agreed_price_per_qtl: float
    agreed_net_realization_estimate: float
    message: str


class ConfirmPaymentRequest(BaseModel):
    status: Literal["FARMER_CONFIRMED_RECEIVED", "DISPUTED"]


class ConfirmPaymentResponse(BaseModel):
    deal_id: str
    status: str
    payment_status: str
    message: str


class CancelDealRequest(BaseModel):
    reason: str = ""


class CancelDealResponse(BaseModel):
    deal_id: str
    batch_id: str
    route_id: str | None = None
    status: str
    message: str


class VerifyPinRequest(BaseModel):
    stage: Literal["farmgate", "scale"]
    pin: str = Field(min_length=4, max_length=10)


class VerifyPinResponse(BaseModel):
    deal_id: str
    batch_id: str
    stage: Literal["farmgate", "scale"]
    status: str
    farmgate_verified: bool
    scale_verified: bool
    message: str


class ReviewRequest(BaseModel):
    target_role: Literal["buyer", "farmer", "transporter"]
    rating: float = Field(ge=1.0, le=5.0)
    reviewer_role: Literal["farmer", "buyer"] | None = None


class ReviewResponse(BaseModel):
    deal_id: str
    target_uid: str
    target_role: str
    rating: float
    new_trust_score: float
    new_user_status: str
    completed_deals_count: int
    rating_sum: float
    rating_count: int
    message: str


class TelegramLinkTokenResponse(BaseModel):
    deep_link: str
    expires_in_seconds: int = 600
    expires_at: str


class TelegramLinkCompleteRequest(BaseModel):
    token: str = Field(min_length=8)
    telegram_chat_id: str = Field(min_length=1)


class TelegramLinkCompleteResponse(BaseModel):
    uid: str
    telegram_chat_id: str
    linked_at: str
    message: str
