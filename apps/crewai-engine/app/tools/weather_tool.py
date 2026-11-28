"""
weather_tool.py — Shared Typed Weather Tool (Open-Meteo Live -> District Cache Fallback).

Spec Section 2.2:
  - Primary: Open-Meteo API (api.open-meteo.com, 4s timeout)
  - Attribution required: "Weather data by Open-Meteo.com (CC-BY 4.0)"
  - Fallback: data/cached_district_weather.json
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from app.schemas import ToolResponse, WeatherData, WeatherDayForecast

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_ATTRIBUTION = "Weather data by Open-Meteo.com (CC-BY 4.0)"
WEATHER_TIMEOUT_SECONDS = 4.0


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_weather_cache() -> dict[str, Any]:
    with open(DATA_DIR / "cached_district_weather.json", encoding="utf-8") as f:
        return json.load(f)


def _resolve_district_baseline(
    lat: float | None,
    lng: float | None,
    district: str | None,
) -> tuple[str, dict[str, Any]]:
    cache = _load_weather_cache()
    districts: dict[str, dict[str, Any]] = cache.get("districts", {})

    if district:
        norm = district.strip().lower()
        for name, entry in districts.items():
            if name.lower() == norm or norm in name.lower():
                return name, entry

    if lat is not None and lng is not None and districts:
        nearest_name = min(
            districts.keys(),
            key=lambda name: math.hypot(
                float(districts[name]["lat"]) - float(lat),
                float(districts[name]["lng"]) - float(lng),
            ),
        )
        return nearest_name, districts[nearest_name]

    default_name = "Dharwad" if "Dharwad" in districts else next(iter(districts.keys()))
    return default_name, districts[default_name]


def fetch_weather(
    lat: float | None = None,
    lng: float | None = None,
    district: str = "Dharwad",
    days: int = 3,
) -> ToolResponse[WeatherData]:
    """
    Fetch weather forecast for a location/district with automatic offline fallback.
    """
    clamped_days = max(1, min(int(days), 7))
    resolved_district, baseline = _resolve_district_baseline(lat, lng, district)
    target_lat = float(lat if lat is not None else baseline["lat"])
    target_lng = float(lng if lng is not None else baseline["lng"])

    try:
        resp = httpx.get(
            OPEN_METEO_URL,
            params={
                "latitude": target_lat,
                "longitude": target_lng,
                "hourly": (
                    "temperature_2m,relative_humidity_2m,"
                    "precipitation_probability,precipitation,soil_moisture_0_to_7cm"
                ),
                "daily": (
                    "temperature_2m_max,temperature_2m_min,"
                    "precipitation_sum,precipitation_probability_max,et0_fao_evapotranspiration"
                ),
                "forecast_days": clamped_days,
                "timezone": "Asia/Kolkata",
            },
            timeout=WEATHER_TIMEOUT_SECONDS,
        )
        if resp.status_code == 200:
            payload = resp.json()
            daily = payload.get("daily", {})
            hourly = payload.get("hourly", {})

            dates = daily.get("time", [])
            t_mins = daily.get("temperature_2m_min", [])
            t_maxs = daily.get("temperature_2m_max", [])
            rains = daily.get("precipitation_sum", [])
            probs = daily.get("precipitation_probability_max", [])
            et0s = daily.get("et0_fao_evapotranspiration", [])

            if dates and t_mins and t_maxs:
                forecasts: list[WeatherDayForecast] = []
                for idx, d_str in enumerate(dates[:clamped_days]):
                    forecasts.append(
                        WeatherDayForecast(
                            date=str(d_str),
                            temp_min_c=float(t_mins[idx] or 0.0),
                            temp_max_c=float(t_maxs[idx] or 0.0),
                            rain_mm=float(rains[idx] or 0.0) if idx < len(rains) else 0.0,
                            rain_prob_pct=float(probs[idx] or 0.0) if idx < len(probs) else 0.0,
                            et0_mm=float(et0s[idx] or 3.5) if idx < len(et0s) else 3.5,
                        )
                    )

                hourly_probs = [float(p or 0.0) for p in (hourly.get("precipitation_probability") or [])[:12]]
                hourly_hum = [float(h or 60.0) for h in (hourly.get("relative_humidity_2m") or [])[:24]]
                hourly_sm = [float(s or 0.22) for s in (hourly.get("soil_moisture_0_to_7cm") or [])[:24]]

                rain_12h = max(hourly_probs) if hourly_probs else forecasts[0].rain_prob_pct
                rain_72h = max((f.rain_prob_pct for f in forecasts[:3]), default=rain_12h)

                return ToolResponse[WeatherData](
                    tool_name="get_weather",
                    source="open_meteo_live",
                    fetched_at=_now_utc_iso(),
                    is_fallback=False,
                    attribution=OPEN_METEO_ATTRIBUTION,
                    data=WeatherData(
                        lat=round(target_lat, 6),
                        lng=round(target_lng, 6),
                        district=resolved_district,
                        days=clamped_days,
                        temp_min_c=forecasts[0].temp_min_c,
                        temp_max_c=forecasts[0].temp_max_c,
                        humidity_pct=round(sum(hourly_hum) / len(hourly_hum), 1) if hourly_hum else 60.0,
                        rain_mm_24h=forecasts[0].rain_mm,
                        rain_prob_12h_pct=round(rain_12h, 1),
                        rain_prob_72h_pct=round(rain_72h, 1),
                        et0_mm_day=forecasts[0].et0_mm,
                        soil_moisture_0_27cm=round(sum(hourly_sm) / len(hourly_sm), 3) if hourly_sm else 0.22,
                        daily_forecast=forecasts,
                    ),
                )
    except Exception:
        pass  # Fall through cleanly to offline district snapshot

    today = datetime.now(timezone.utc).date()
    fallback_forecasts = [
        WeatherDayForecast(
            date=(today + timedelta(days=i)).isoformat(),
            temp_min_c=float(baseline["temp_min_c"]),
            temp_max_c=float(baseline["temp_max_c"]),
            rain_mm=float(baseline["rain_mm_24h"]),
            rain_prob_pct=float(baseline["rain_prob_72h_pct"] if i > 0 else baseline["rain_prob_12h_pct"]),
            et0_mm=float(baseline["et0_mm_day"]),
        )
        for i in range(clamped_days)
    ]

    return ToolResponse[WeatherData](
        tool_name="get_weather",
        source="cached_district_weather",
        fetched_at=_now_utc_iso(),
        is_fallback=True,
        attribution=f"{OPEN_METEO_ATTRIBUTION} (cached district fallback)",
        data=WeatherData(
            lat=round(target_lat, 6),
            lng=round(target_lng, 6),
            district=resolved_district,
            days=clamped_days,
            temp_min_c=float(baseline["temp_min_c"]),
            temp_max_c=float(baseline["temp_max_c"]),
            humidity_pct=float(baseline["humidity_pct"]),
            rain_mm_24h=float(baseline["rain_mm_24h"]),
            rain_prob_12h_pct=float(baseline["rain_prob_12h_pct"]),
            rain_prob_72h_pct=float(baseline["rain_prob_72h_pct"]),
            et0_mm_day=float(baseline["et0_mm_day"]),
            soil_moisture_0_27cm=float(baseline["soil_moisture_0_27cm"]),
            daily_forecast=fallback_forecasts,
        ),
    )
