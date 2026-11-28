"""
weather_tools.py — Cached 14-Day Weather Window Tool (past_days=7 + forecast_days=7) (Phase 2.5C).

Capabilities:
  - Single Open-Meteo /v1/forecast request with past_days=7, forecast_days=7,
    et0_fao_evapotranspiration, wind_speed_10m, RH, rain/prob, and soil moisture
    at 3-9 cm, 9-27 cm, and 27-81 cm depths
  - Supports commercial Open-Meteo plan (OPEN_METEO_API_KEY, OPEN_METEO_BASE_URL)
  - Optional env-gated Google Weather API fallback (GOOGLE_WEATHER_FALLBACK_ENABLED + KEY)
  - Offline regional fallback via data/regions/{state_code}/weather_fallback.json
  - Firestore weather_cache/{geohash} with EXPLICIT `expires_at > now` check on every read
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.config import settings
from app.firebase_client import get_firestore_client
from app.region_loader import get_weather_fallback_profile, load_weather_fallback
from app.schemas import ToolResponse
from app.tools.routing_tools import encode_geohash
from app.transactions import to_utc_datetime, utc_now

IST = timezone(timedelta(hours=5, minutes=30))
OPEN_METEO_ATTRIBUTION = "Weather data by Open-Meteo.com (CC-BY 4.0)"
WEATHER_TIMEOUT_SECONDS = 5.0
DEFAULT_CACHE_TTL_MINUTES = 60

DISTRICT_DEFAULT_COORDS: dict[str, tuple[str, float, float, str]] = {
    "KA_DWD": ("KA", 15.4589, 75.0078, "Dharwad"),
    "KA_BLG": ("KA", 15.8497, 74.4977, "Belagavi"),
    "KA_KLR": ("KA", 13.1367, 78.1292, "Kolar"),
    "KA_BLR": ("KA", 12.9716, 77.5946, "Bengaluru Urban"),
    "PB_LDH": ("PB", 30.9010, 75.8573, "Ludhiana"),
    "PB_AMR": ("PB", 31.6340, 74.8723, "Amritsar"),
    "PB_PTA": ("PB", 30.3398, 76.3869, "Patiala"),
    "HR_KNL": ("HR", 29.6857, 76.9905, "Karnal"),
    "HR_HSR": ("HR", 29.1492, 75.7217, "Hisar"),
    "MH_NSK": ("MH", 19.9975, 73.7898, "Nashik"),
    "MH_PUN": ("MH", 18.5204, 73.8567, "Pune"),
}


class DailyWeatherPoint(BaseModel):
    date: str
    temp_min_c: float
    temp_max_c: float
    rain_mm: float = 0.0
    rain_prob_pct: float = 0.0
    et0_mm: float = 3.5
    wind_max_kmh: float = 8.0


class HourlyWeatherPoint(BaseModel):
    time: str
    temp_c: float
    humidity_pct: float
    rain_mm: float = 0.0
    rain_prob_pct: float = 0.0
    wind_kmh: float = 8.0


class WeatherWindowData(BaseModel):
    lat: float
    lng: float
    geohash: str
    state_code: str
    district_code: str
    district: str
    today: str
    past_daily: list[DailyWeatherPoint] = Field(default_factory=list)
    forecast_daily: list[DailyWeatherPoint] = Field(default_factory=list)
    next_48h_forecast: list[DailyWeatherPoint] = Field(default_factory=list)
    hourly_forecast: list[HourlyWeatherPoint] = Field(default_factory=list)
    soil_moisture_3_to_9cm: float | None = None
    soil_moisture_9_to_27cm: float | None = None
    soil_moisture_27_to_81cm: float | None = None
    current_temp_c: float = 25.0
    current_humidity_pct: float = 60.0
    current_wind_kmh: float = 8.0
    rain_prob_12h_pct: float = 0.0
    rain_prob_48h_pct: float = 0.0
    weather_fetched_at: str
    weather_age_min: float = 0.0
    weather_is_stale: bool = False
    warnings: list[str] = Field(default_factory=list)


def _season_for_month(month: int) -> str:
    if 6 <= month <= 10:
        return "kharif"
    if month in (11, 12, 1, 2):
        return "rabi"
    return "summer"


def _resolve_location(
    lat: float | None,
    lng: float | None,
    state_code: str,
    district_code: str | None,
    district: str | None,
) -> tuple[str, str, str, float, float]:
    norm_state = (state_code or "KA").strip().upper()
    norm_dc = (district_code or "").strip().upper()

    if norm_dc in DISTRICT_DEFAULT_COORDS:
        st, d_lat, d_lng, d_name = DISTRICT_DEFAULT_COORDS[norm_dc]
        return st, norm_dc, district or d_name, float(lat if lat is not None else d_lat), float(lng if lng is not None else d_lng)

    if district:
        d_lower = district.strip().lower()
        for dc, (st, d_lat, d_lng, d_name) in DISTRICT_DEFAULT_COORDS.items():
            if d_lower == d_name.lower() or d_lower in d_name.lower():
                return st, dc, d_name, float(lat if lat is not None else d_lat), float(lng if lng is not None else d_lng)

    # Pick first district in requested state as default anchor
    for dc, (st, d_lat, d_lng, d_name) in DISTRICT_DEFAULT_COORDS.items():
        if st == norm_state:
            return st, norm_dc or dc, district or d_name, float(lat if lat is not None else d_lat), float(lng if lng is not None else d_lng)

    return norm_state, norm_dc or "KA_DWD", district or "Dharwad", float(lat if lat is not None else 15.4589), float(lng if lng is not None else 75.0078)


def parse_open_meteo_payload(
    payload: dict[str, Any],
    *,
    lat: float,
    lng: float,
    geohash: str,
    state_code: str,
    district_code: str,
    district: str,
    fetched_at_dt: datetime,
    reference_date: str | None = None,
) -> WeatherWindowData:
    """Parse Open-Meteo past_days=7 + forecast_days=7 JSON into WeatherWindowData."""
    daily = payload.get("daily") or {}
    hourly = payload.get("hourly") or {}

    dates = [str(d) for d in (daily.get("time") or [])]
    if not dates:
        raise ValueError("Open-Meteo response missing daily.time series")

    t_mins = daily.get("temperature_2m_min") or []
    t_maxs = daily.get("temperature_2m_max") or []
    rains = daily.get("precipitation_sum") or []
    probs = daily.get("precipitation_probability_max") or []
    et0s = daily.get("et0_fao_evapotranspiration") or []
    winds = daily.get("wind_speed_10m_max") or []

    all_daily: list[DailyWeatherPoint] = []
    for idx, d_str in enumerate(dates):
        all_daily.append(
            DailyWeatherPoint(
                date=d_str,
                temp_min_c=float(t_mins[idx]) if idx < len(t_mins) and t_mins[idx] is not None else 18.0,
                temp_max_c=float(t_maxs[idx]) if idx < len(t_maxs) and t_maxs[idx] is not None else 30.0,
                rain_mm=float(rains[idx]) if idx < len(rains) and rains[idx] is not None else 0.0,
                rain_prob_pct=float(probs[idx]) if idx < len(probs) and probs[idx] is not None else 0.0,
                et0_mm=float(et0s[idx]) if idx < len(et0s) and et0s[idx] is not None else 3.5,
                wind_max_kmh=float(winds[idx]) if idx < len(winds) and winds[idx] is not None else 8.0,
            )
        )

    anchor_date = reference_date or fetched_at_dt.astimezone(IST).date().isoformat()
    if anchor_date in dates:
        today_idx = dates.index(anchor_date)
    elif len(all_daily) >= 8:
        today_idx = len(all_daily) - 7
    else:
        today_idx = 0

    today_str = all_daily[today_idx].date
    past_daily = all_daily[:today_idx]
    forecast_daily = all_daily[today_idx:]
    next_48h = [d for d in forecast_daily if d.date > today_str][:2]
    if not next_48h:
        next_48h = forecast_daily[:2]

    h_times = [str(t) for t in (hourly.get("time") or [])]
    h_temp = hourly.get("temperature_2m") or []
    h_rh = hourly.get("relative_humidity_2m") or []
    h_rain = hourly.get("precipitation") or []
    h_prob = hourly.get("precipitation_probability") or []
    h_wind = hourly.get("wind_speed_10m") or []
    h_sm_3_9 = hourly.get("soil_moisture_3_to_9cm") or []
    h_sm_9_27 = hourly.get("soil_moisture_9_to_27cm") or []
    h_sm_27_81 = hourly.get("soil_moisture_27_to_81cm") or []

    # Start hourly window at `today_str` 00:00 (or beginning if timestamps omit date)
    h_start = 0
    for idx, t_str in enumerate(h_times):
        if t_str.startswith(today_str):
            h_start = idx
            break

    hourly_forecast: list[HourlyWeatherPoint] = []
    for idx in range(h_start, min(len(h_times), h_start + 72)):
        hourly_forecast.append(
            HourlyWeatherPoint(
                time=h_times[idx],
                temp_c=float(h_temp[idx]) if idx < len(h_temp) and h_temp[idx] is not None else 25.0,
                humidity_pct=float(h_rh[idx]) if idx < len(h_rh) and h_rh[idx] is not None else 60.0,
                rain_mm=float(h_rain[idx]) if idx < len(h_rain) and h_rain[idx] is not None else 0.0,
                rain_prob_pct=float(h_prob[idx]) if idx < len(h_prob) and h_prob[idx] is not None else 0.0,
                wind_kmh=float(h_wind[idx]) if idx < len(h_wind) and h_wind[idx] is not None else 8.0,
            )
        )

    def _pick_soil_val(series: list[Any], idx_hint: int) -> float | None:
        for i in range(idx_hint, -1, -1):
            if i < len(series) and isinstance(series[i], (int, float)):
                return round(float(series[i]), 4)
        for v in series:
            if isinstance(v, (int, float)):
                return round(float(v), 4)
        return None

    sm_3_9 = _pick_soil_val(h_sm_3_9, h_start)
    sm_9_27 = _pick_soil_val(h_sm_9_27, h_start)
    sm_27_81 = _pick_soil_val(h_sm_27_81, h_start)

    rain_12h = max((h.rain_prob_pct for h in hourly_forecast[:12]), default=forecast_daily[0].rain_prob_pct)
    rain_48h = max((d.rain_prob_pct for d in next_48h), default=rain_12h)
    cur_h = hourly_forecast[0] if hourly_forecast else None

    return WeatherWindowData(
        lat=round(lat, 6),
        lng=round(lng, 6),
        geohash=geohash,
        state_code=state_code,
        district_code=district_code,
        district=district,
        today=today_str,
        past_daily=past_daily,
        forecast_daily=forecast_daily,
        next_48h_forecast=next_48h,
        hourly_forecast=hourly_forecast,
        soil_moisture_3_to_9cm=sm_3_9,
        soil_moisture_9_to_27cm=sm_9_27,
        soil_moisture_27_to_81cm=sm_27_81,
        current_temp_c=cur_h.temp_c if cur_h else forecast_daily[0].temp_max_c,
        current_humidity_pct=cur_h.humidity_pct if cur_h else 60.0,
        current_wind_kmh=cur_h.wind_kmh if cur_h else forecast_daily[0].wind_max_kmh,
        rain_prob_12h_pct=round(rain_12h, 1),
        rain_prob_48h_pct=round(rain_48h, 1),
        weather_fetched_at=fetched_at_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        weather_age_min=0.0,
        weather_is_stale=False,
    )


def _fetch_open_meteo_live(lat: float, lng: float) -> dict[str, Any]:
    params: dict[str, Any] = {
        "latitude": lat,
        "longitude": lng,
        "past_days": 7,
        "forecast_days": 7,
        "timezone": "Asia/Kolkata",
        "hourly": (
            "temperature_2m,relative_humidity_2m,precipitation_probability,"
            "precipitation,wind_speed_10m,soil_moisture_3_to_9cm,"
            "soil_moisture_9_to_27cm,soil_moisture_27_to_81cm"
        ),
        "daily": (
            "temperature_2m_max,temperature_2m_min,precipitation_sum,"
            "precipitation_probability_max,et0_fao_evapotranspiration,wind_speed_10m_max"
        ),
    }
    if settings.OPEN_METEO_API_KEY:
        params["apikey"] = settings.OPEN_METEO_API_KEY

    resp = httpx.get(
        settings.OPEN_METEO_BASE_URL,
        params=params,
        timeout=WEATHER_TIMEOUT_SECONDS,
    )
    resp.raise_for_status()
    return resp.json()


def _try_google_weather_fallback(
    *,
    lat: float,
    lng: float,
    geohash: str,
    state_code: str,
    district_code: str,
    district: str,
    current: datetime,
) -> WeatherWindowData | None:
    if not (settings.GOOGLE_WEATHER_FALLBACK_ENABLED and settings.GOOGLE_WEATHER_API_KEY):
        return None
    try:
        resp = httpx.get(
            "https://weather.googleapis.com/v1/forecast/days:lookup",
            params={
                "key": settings.GOOGLE_WEATHER_API_KEY,
                "location.latitude": lat,
                "location.longitude": lng,
                "days": 7,
            },
            timeout=WEATHER_TIMEOUT_SECONDS,
        )
        if resp.status_code != 200:
            return None
        days = resp.json().get("forecastDays") or []
        if not days:
            return None
        fc_daily: list[DailyWeatherPoint] = []
        today_d = current.astimezone(IST).date()
        for idx, item in enumerate(days[:7]):
            d_str = (today_d + timedelta(days=idx)).isoformat()
            tmax = float(((item.get("maxTemperature") or {}).get("degrees")) or 30.0)
            tmin = float(((item.get("minTemperature") or {}).get("degrees")) or 18.0)
            day_part = item.get("daytimeForecast") or {}
            prob = float((((day_part.get("precipitation") or {}).get("probability") or {}).get("percent")) or 0.0)
            rain_mm = float((((day_part.get("precipitation") or {}).get("qpf") or {}).get("quantity")) or 0.0)
            wind = float((((day_part.get("wind") or {}).get("speed") or {}).get("value")) or 8.0)
            fc_daily.append(
                DailyWeatherPoint(
                    date=d_str,
                    temp_min_c=tmin,
                    temp_max_c=tmax,
                    rain_mm=rain_mm,
                    rain_prob_pct=prob,
                    et0_mm=4.0,
                    wind_max_kmh=wind,
                )
            )
        return WeatherWindowData(
            lat=round(lat, 6),
            lng=round(lng, 6),
            geohash=geohash,
            state_code=state_code,
            district_code=district_code,
            district=district,
            today=today_d.isoformat(),
            past_daily=[],
            forecast_daily=fc_daily,
            next_48h_forecast=fc_daily[1:3] if len(fc_daily) >= 3 else fc_daily[:2],
            hourly_forecast=[],
            weather_fetched_at=current.strftime("%Y-%m-%dT%H:%M:%SZ"),
            weather_age_min=0.0,
            weather_is_stale=False,
            warnings=["GOOGLE_WEATHER_FALLBACK_NO_HISTORY"],
        )
    except Exception:
        return None


def _build_regional_fallback(
    *,
    lat: float,
    lng: float,
    geohash: str,
    state_code: str,
    district_code: str,
    district: str,
    current: datetime,
    warnings: list[str],
) -> WeatherWindowData:
    season = _season_for_month(current.month)
    profile = None
    try:
        profile = get_weather_fallback_profile(state_code, district_code, season)
        if profile is None:
            state_fb = load_weather_fallback(state_code)
            first_key = next(iter(state_fb.keys()), None)
            if first_key:
                profile = state_fb[first_key].get(season)
    except Exception:
        profile = None

    profile = profile or {
        "avg_rain_mm_month": 30.0,
        "avg_temp_min_c": 18.0,
        "avg_temp_max_c": 30.0,
        "avg_humidity_pct": 60.0,
        "avg_et0_mm_day": 4.0,
    }
    daily_rain = round(float(profile["avg_rain_mm_month"]) / 30.0, 2)
    tmin = float(profile["avg_temp_min_c"])
    tmax = float(profile["avg_temp_max_c"])
    rh = float(profile["avg_humidity_pct"])
    et0 = float(profile["avg_et0_mm_day"])
    today_d = current.astimezone(IST).date()

    past_daily = [
        DailyWeatherPoint(
            date=(today_d - timedelta(days=7 - i)).isoformat(),
            temp_min_c=tmin,
            temp_max_c=tmax,
            rain_mm=daily_rain,
            rain_prob_pct=0.0,
            et0_mm=et0,
        )
        for i in range(7)
    ]
    forecast_daily = [
        DailyWeatherPoint(
            date=(today_d + timedelta(days=i)).isoformat(),
            temp_min_c=tmin,
            temp_max_c=tmax,
            rain_mm=daily_rain,
            rain_prob_pct=20.0,
            et0_mm=et0,
        )
        for i in range(7)
    ]

    return WeatherWindowData(
        lat=round(lat, 6),
        lng=round(lng, 6),
        geohash=geohash,
        state_code=state_code,
        district_code=district_code,
        district=district,
        today=today_d.isoformat(),
        past_daily=past_daily,
        forecast_daily=forecast_daily,
        next_48h_forecast=forecast_daily[1:3],
        hourly_forecast=[],
        current_temp_c=tmax,
        current_humidity_pct=rh,
        current_wind_kmh=8.0,
        rain_prob_12h_pct=20.0,
        rain_prob_48h_pct=20.0,
        weather_fetched_at=current.strftime("%Y-%m-%dT%H:%M:%SZ"),
        weather_age_min=0.0,
        weather_is_stale=True,
        warnings=list(warnings) + ["OFFLINE_REGIONAL_WEATHER_FALLBACK"],
    )


def fetch_weather_with_history(
    *,
    lat: float | None = None,
    lng: float | None = None,
    state_code: str = "KA",
    district_code: str | None = None,
    district: str | None = None,
    db: Any | None = None,
    now: datetime | None = None,
    cache_ttl_minutes: int = DEFAULT_CACHE_TTL_MINUTES,
    force_refresh: bool = False,
    reference_date: str | None = None,
    use_cache: bool = True,
) -> ToolResponse[WeatherWindowData]:
    """
    Fetch 14-day weather window (past_days=7 + forecast_days=7) using Firestore
    `weather_cache/{geohash}` with explicit `expires_at > now` validation.
    """
    current = now or utc_now()
    resolved_state, resolved_dc, resolved_name, target_lat, target_lng = _resolve_location(
        lat, lng, state_code, district_code, district
    )
    geohash = encode_geohash(target_lat, target_lng, precision=5)

    firestore_db = db
    if firestore_db is None and use_cache:
        try:
            firestore_db = get_firestore_client()
        except Exception:
            firestore_db = None

    stale_cached_payload: dict[str, Any] | None = None
    stale_age_min: float = 0.0

    # ── 1. Read weather_cache/{geohash} and explicitly verify expires_at > now ──
    if firestore_db is not None and use_cache:
        try:
            snap = firestore_db.collection("weather_cache").document(geohash).get()
            if snap.exists:
                doc_data = snap.to_dict() or {}
                fetched_dt = to_utc_datetime(doc_data.get("fetched_at"))
                expires_dt = to_utc_datetime(doc_data.get("expires_at"))
                age_min = (
                    round(max(0.0, (current - fetched_dt).total_seconds() / 60.0), 2)
                    if fetched_dt is not None
                    else 0.0
                )
                payload_dict = doc_data.get("data")
                if isinstance(payload_dict, dict):
                    if expires_dt is not None and expires_dt > current and not force_refresh:
                        model = WeatherWindowData.model_validate(payload_dict)
                        model = model.model_copy(
                            update={"weather_age_min": age_min, "weather_is_stale": False}
                        )
                        return ToolResponse[WeatherWindowData](
                            tool_name="get_weather",
                            source="open_meteo_cached",
                            fetched_at=model.weather_fetched_at,
                            is_fallback=False,
                            attribution=OPEN_METEO_ATTRIBUTION,
                            data=model,
                        )
                    # Expired (or force_refresh): retain only in case live fetch fails
                    stale_cached_payload = payload_dict
                    stale_age_min = age_min
        except Exception:
            pass

    # ── 2. Live Open-Meteo Single Request (past_days=7, forecast_days=7) ──
    warnings: list[str] = []
    try:
        raw_om = _fetch_open_meteo_live(target_lat, target_lng)
        window_data = parse_open_meteo_payload(
            raw_om,
            lat=target_lat,
            lng=target_lng,
            geohash=geohash,
            state_code=resolved_state,
            district_code=resolved_dc,
            district=resolved_name,
            fetched_at_dt=current,
            reference_date=reference_date,
        )
        if firestore_db is not None and use_cache:
            try:
                firestore_db.collection("weather_cache").document(geohash).set(
                    {
                        "geohash": geohash,
                        "state_code": resolved_state,
                        "district_code": resolved_dc,
                        "fetched_at": current,
                        "expires_at": current + timedelta(minutes=cache_ttl_minutes),
                        "data": window_data.model_dump(),
                    }
                )
            except Exception:
                pass
        return ToolResponse[WeatherWindowData](
            tool_name="get_weather",
            source="open_meteo_live",
            fetched_at=window_data.weather_fetched_at,
            is_fallback=False,
            attribution=OPEN_METEO_ATTRIBUTION,
            data=window_data,
        )
    except Exception:
        warnings.append("OPEN_METEO_UNAVAILABLE")

    # ── 3. Optional Google Weather API fallback ──
    gw = _try_google_weather_fallback(
        lat=target_lat,
        lng=target_lng,
        geohash=geohash,
        state_code=resolved_state,
        district_code=resolved_dc,
        district=resolved_name,
        current=current,
    )
    if gw is not None:
        return ToolResponse[WeatherWindowData](
            tool_name="get_weather",
            source="google_weather_fallback",
            fetched_at=gw.weather_fetched_at,
            is_fallback=True,
            attribution="Google Weather API fallback",
            data=gw,
        )

    # ── 4. Disclose stale expired cache if live failed ──
    if stale_cached_payload is not None:
        model = WeatherWindowData.model_validate(stale_cached_payload)
        model = model.model_copy(
            update={
                "weather_age_min": stale_age_min,
                "weather_is_stale": True,
                "warnings": list(model.warnings) + warnings + ["WEATHER_CACHE_EXPIRED_STALE"],
            }
        )
        return ToolResponse[WeatherWindowData](
            tool_name="get_weather",
            source="open_meteo_cache_stale",
            fetched_at=model.weather_fetched_at,
            is_fallback=True,
            attribution=f"{OPEN_METEO_ATTRIBUTION} (stale cache disclosure)",
            data=model,
        )

    # ── 5. Regional seasonal fallback (data/regions/{state_code}/weather_fallback.json) ──
    fb = _build_regional_fallback(
        lat=target_lat,
        lng=target_lng,
        geohash=geohash,
        state_code=resolved_state,
        district_code=resolved_dc,
        district=resolved_name,
        current=current,
        warnings=warnings,
    )
    return ToolResponse[WeatherWindowData](
        tool_name="get_weather",
        source="weather_fallback_regional",
        fetched_at=fb.weather_fetched_at,
        is_fallback=True,
        attribution=f"{resolved_state} Regional Weather Fallback",
        data=fb,
    )
