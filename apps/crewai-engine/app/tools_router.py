"""
tools_router.py — FastAPI REST Router for the 5 Shared Tools.

Spec Section 2 & 3.4:
  - POST /tools/weather
  - POST /tools/soil
  - POST /tools/mandi-prices
  - POST /tools/simulate
  - POST /tools/diagnose-leaf
  - Rate-limited via slowapi (20 tool calls/min per UID/IP)
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app.schemas import (
    CropDiseaseClassification,
    LeafDiagnosisData,
    MandiFeeMode,
    MandiPricesData,
    SimulateNetRealizationData,
    SoilProfileData,
    ToolResponse,
    WeatherData,
)
from app.security import limiter
from app.tools.disease_tool import run_diagnose_leaf
from app.tools.market_tools import fetch_mandi_prices
from app.tools.simulate_tool import run_simulate_net_realization
from app.tools.soil_tool import fetch_soil_profile
from app.tools.weather_tool import fetch_weather

router = APIRouter(prefix="/tools", tags=["Shared Tools"])


class WeatherRequest(BaseModel):
    lat: float | None = None
    lng: float | None = None
    district: str = "Dharwad"
    days: int = Field(default=3, ge=1, le=7)


class SoilRequest(BaseModel):
    lat: float | None = None
    lng: float | None = None
    district: str = "Dharwad"
    user_id: str | None = None
    plot_id: str | None = None


class MandiPricesRequest(BaseModel):
    crop_id: str
    state: str = "Karnataka"
    district: str | None = None
    fee_mode: MandiFeeMode | None = None


class SimulateToolRequest(BaseModel):
    crop_id: str
    quantity_qtl: float = Field(gt=0)
    floor_price_per_qtl: float = Field(default=0.0, ge=0)
    state: str = "Karnataka"
    district: str = "Dharwad"
    origin_lat: float = 15.3647
    origin_lng: float = 75.1240
    fee_mode: MandiFeeMode | None = None
    bids: list[dict[str, Any]] = Field(default_factory=list)
    routes: list[dict[str, Any]] = Field(default_factory=list)
    batch_id: str | None = None


class DiagnoseLeafRequest(BaseModel):
    image_base64: str | None = None
    image_gcs_uri: str | None = None
    mime_type: str = "image/jpeg"
    crop_hint: str | None = None
    lat: float | None = None
    lng: float | None = None
    district: str = "Dharwad"
    classifier_override: CropDiseaseClassification | None = None


@router.post("/weather", response_model=ToolResponse[WeatherData])
@limiter.limit("20/minute")
def weather_endpoint(request: Request, payload: WeatherRequest) -> ToolResponse[WeatherData]:
    return fetch_weather(lat=payload.lat, lng=payload.lng, district=payload.district, days=payload.days)


@router.post("/soil", response_model=ToolResponse[SoilProfileData])
@limiter.limit("20/minute")
def soil_endpoint(request: Request, payload: SoilRequest) -> ToolResponse[SoilProfileData]:
    return fetch_soil_profile(
        lat=payload.lat,
        lng=payload.lng,
        district=payload.district,
        user_id=payload.user_id,
        plot_id=payload.plot_id,
    )


@router.post("/mandi-prices", response_model=ToolResponse[MandiPricesData])
@limiter.limit("20/minute")
def mandi_prices_endpoint(request: Request, payload: MandiPricesRequest) -> ToolResponse[MandiPricesData]:
    return fetch_mandi_prices(
        crop_id=payload.crop_id,
        state=payload.state,
        district=payload.district,
        fee_mode=payload.fee_mode,
    )


@router.post("/simulate", response_model=ToolResponse[SimulateNetRealizationData])
@limiter.limit("20/minute")
def simulate_endpoint(request: Request, payload: SimulateToolRequest) -> ToolResponse[SimulateNetRealizationData]:
    return run_simulate_net_realization(
        crop_id=payload.crop_id,
        quantity_qtl=payload.quantity_qtl,
        floor_price_per_qtl=payload.floor_price_per_qtl,
        state=payload.state,
        district=payload.district,
        origin_lat=payload.origin_lat,
        origin_lng=payload.origin_lng,
        fee_mode=payload.fee_mode,
        bids=payload.bids,
        routes=payload.routes,
        batch_id=payload.batch_id,
    )


@router.post("/diagnose-leaf", response_model=ToolResponse[LeafDiagnosisData])
@limiter.limit("20/minute")
def diagnose_leaf_endpoint(request: Request, payload: DiagnoseLeafRequest) -> ToolResponse[LeafDiagnosisData]:
    return run_diagnose_leaf(
        image_base64=payload.image_base64,
        image_gcs_uri=payload.image_gcs_uri,
        mime_type=payload.mime_type,
        crop_hint=payload.crop_hint,
        lat=payload.lat,
        lng=payload.lng,
        district=payload.district,
        classifier_override=payload.classifier_override,
    )
