"""
mcp_server.py — Authenticated, Rate-Limited, Stateless Model Context Protocol Server (Phase 2.5C).

Dev / Demo tooling only (never exposed to Hermes).
Mounted at /mcp with:
  - Bearer authentication (MCP_API_TOKEN or Firebase ID Token) -> 401 on missing/invalid auth
  - Distributed Firestore sliding-window rate limiting -> 429 on quota overflow
  - Strictly stateless, identity-free tools ONLY:
      get_weather, get_district_soil, get_mandi_prices,
      compute_irrigation_math, compute_spray_window, compute_hold_breakeven
    Zero tool accepts `uid`, `user_id`, `plot_id`, or `batch_id`.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import asdict
from decimal import Decimal
from typing import Any, Literal

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from fastmcp import FastMCP

from app.agronomy import compute_water_balance, evaluate_spray_window
from app.config import settings
from app.firebase_client import verify_id_token
from app.formulas import compute_hold_breakeven as _compute_hold_breakeven_decimal
from app.rate_limit import enforce_rate_limit
from app.schemas import MandiFeeMode
from app.tools.market_tools import fetch_mandi_prices
from app.tools.soil_tools import get_district_soil as _get_district_soil
from app.tools.weather_tools import fetch_weather_with_history

mcp = FastMCP(
    name="KisaanSaathi Stateless Tools",
    instructions=(
        "Stateless, identity-free agronomy, weather, district soil, mandi price, "
        "and post-harvest break-even tools for dev/demo MCP clients. Never accepts PII or user IDs."
    ),
)


def _json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


@mcp.tool()
def get_weather(
    lat: float | None = None,
    lng: float | None = None,
    state_code: str = "KA",
    district_code: str | None = None,
    district: str | None = None,
) -> dict[str, Any]:
    """Fetch cached 14-day weather window (past_days=7 + forecast_days=7) with freshness metadata."""
    return fetch_weather_with_history(
        lat=lat,
        lng=lng,
        state_code=state_code,
        district_code=district_code,
        district=district,
    ).model_dump()


@mcp.tool()
def get_district_soil(
    state_code: str,
    district_code: str,
) -> dict[str, Any]:
    """Fetch district Soil Health Card (SHC) defaults with {source, year, verified} provenance."""
    return _get_district_soil(state_code=state_code, district_code=district_code).model_dump()


@mcp.tool()
def get_mandi_prices(
    crop_id: str,
    state: str = "Karnataka",
    district: str | None = None,
    fee_mode: MandiFeeMode | None = None,
) -> dict[str, Any]:
    """Fetch APMC mandi modal prices, week-on-week glut status, and statutory fee schedule."""
    return fetch_mandi_prices(
        crop_id=crop_id,
        state=state,
        district=district,
        fee_mode=fee_mode,
    ).model_dump()


@mcp.tool()
def compute_irrigation_math(
    crop_id: str,
    sowing_date: str,
    irrigation_type: str,
    texture_class: str,
    daily_history: list[dict[str, Any]] | None = None,
    forecast_48h: list[dict[str, Any]] | None = None,
    last_irrigated_at: str | None = None,
    soil_moisture_9_27cm: float | None = None,
    soil_moisture_27_81cm: float | None = None,
    area_acres: float = 1.0,
    local_area_unit: str | None = None,
    state_code: str = "KA",
    pump_discharge_lph: float | None = None,
    current_hour_local: int | None = None,
    today: str | None = None,
) -> dict[str, Any]:
    """Run deterministic FAO-56 soil-water balance and gross pump volume calculation."""
    res = compute_water_balance(
        crop_id=crop_id,
        sowing_date=sowing_date,
        irrigation_type=irrigation_type,
        texture_class=texture_class,
        daily_history=daily_history,
        forecast_48h=forecast_48h,
        last_irrigated_at=last_irrigated_at,
        soil_moisture_9_27cm=soil_moisture_9_27cm,
        soil_moisture_27_81cm=soil_moisture_27_81cm,
        area_acres=area_acres,
        local_area_unit=local_area_unit,
        state_code=state_code,
        pump_discharge_lph=pump_discharge_lph,
        current_hour_local=current_hour_local,
        today=today,
    )
    return _json_safe(asdict(res))


@mcp.tool()
def compute_spray_window(
    wind_kmh: float | None = None,
    temp_c: float | None = None,
    rain_prob_6h_pct: float | None = None,
    hourly_forecast: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Evaluate weather-only spray safety thresholds (wind, heat, 6h rain) with KVK escalation."""
    res = evaluate_spray_window(
        wind_kmh=wind_kmh,
        temp_c=temp_c,
        rain_prob_6h_pct=rain_prob_6h_pct,
        hourly_forecast=hourly_forecast,
    )
    return _json_safe(asdict(res))


@mcp.tool()
def compute_hold_breakeven(
    crop_id: str,
    quantity_qtl: float,
    current_price_per_qtl: float,
    hold_days: int,
    storage_mode: Literal["COLD_STORAGE", "HOLD_AMBIENT"] = "COLD_STORAGE",
    cold_rent_monthly: float | None = None,
    annual_interest_rate_pct: float | None = None,
    extra_logistics_cost: float = 0.0,
    recent_mandi_trend_pct: float | None = None,
) -> dict[str, Any]:
    """Compute Decimal break-even selling price for COLD_STORAGE or HOLD_AMBIENT godown hold."""
    res = _compute_hold_breakeven_decimal(
        crop_id=crop_id,
        quantity_qtl=quantity_qtl,
        current_price_per_qtl=current_price_per_qtl,
        hold_days=hold_days,
        storage_mode=storage_mode,
        cold_rent_monthly=cold_rent_monthly,
        annual_interest_rate_pct=annual_interest_rate_pct,
        extra_logistics_cost=extra_logistics_cost,
        recent_mandi_trend_pct=recent_mandi_trend_pct,
    )
    return _json_safe(asdict(res))


def authenticate_mcp_bearer(authorization: str | None) -> str:
    """
    Validate Bearer token for `/mcp`:
      1. Matches configured static dev/tooling secret `MCP_API_TOKEN` (when set), OR
      2. Valid Firebase ID Token via `verify_id_token`
    Returns caller bucket key suffix on success; raises HTTPException(401) otherwise.
    """
    if not authorization:
        raise HTTPException(status_code=401, detail="Missing Authorization header for /mcp.")
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(status_code=401, detail="Authorization for /mcp must be Bearer <token>.")

    token = parts[1].strip()
    configured = settings.MCP_API_TOKEN
    if configured and hmac.compare_digest(token, configured):
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()[:12]
        return f"mcp_token:{digest}"

    try:
        decoded = verify_id_token(token)
        if isinstance(decoded, dict) and decoded.get("uid"):
            return f"uid:{decoded['uid']}"
    except Exception:
        pass

    raise HTTPException(status_code=401, detail="Invalid or expired /mcp Bearer token.")


class ProtectedMcpAsgiApp:
    """ASGI wrapper enforcing Bearer auth + Firestore distributed rate limits on `/mcp`."""

    def __init__(self, inner_app: Any):
        self._inner = inner_app

    @property
    def lifespan(self):
        return self._inner.lifespan

    def __getattr__(self, item: str) -> Any:
        return getattr(self._inner, item)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self._inner(scope, receive, send)
            return

        auth_header: str | None = None
        for k, v in scope.get("headers") or []:
            if k.lower() == b"authorization":
                auth_header = v.decode("latin1")
                break

        try:
            subject = authenticate_mcp_bearer(auth_header)
            enforce_rate_limit(
                bucket_prefix="mcp",
                subject_id=subject,
                limit=settings.MCP_RATE_LIMIT_PER_MIN,
                window_seconds=60,
                raise_on_exceeded=True,
            )
        except HTTPException as exc:
            resp = JSONResponse(
                status_code=exc.status_code,
                content={"detail": exc.detail},
                headers=exc.headers or None,
            )
            await resp(scope, receive, send)
            return

        await self._inner(scope, receive, send)


def create_protected_mcp_app() -> ProtectedMcpAsgiApp:
    """Create a Bearer-authenticated, rate-limited FastMCP ASGI app for mounting at `/mcp`."""
    return ProtectedMcpAsgiApp(mcp.http_app(path="/"))
