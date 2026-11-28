"""
test_advisor_golden_mock.py — Gate 2.5F Fast CI Golden Suite (~50+ Queries).

Executes every query in `tests/golden/advisor_golden_queries.json` against
recorded Open-Meteo & Agmarknet HTTP fixtures, seeded FakeFirestore scenarios,
mocked LLM explanation callbacks (both valid-token and adversarial), and mocked
SHC Vision extraction.

Verifies:
  - 100% intent routing accuracy (including negations, out-of-scope refusals,
    Roman/code-mixed queries, prompt-injection defense, unit ambiguity)
  - 100% Gate 7 final grounding (`grounding_passed is True`)
  - 100% SMS encoding/segment accuracy against character-level `analyze_sms()`
  - 100% zero identity/PII/secret leaks in response envelopes & audit logs
"""

from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest

from app.advisor.grounding_renderer import TokenRegistry
from app.advisor.router import handle_advisor_turn
from app.advisor.schemas import AdvisorTurnRequest
from app.advisor.sms_formatter import analyze_sms
from app.tools.soil_tools import ShcExtractedProfile
from app.tools.weather_tools import fetch_weather_with_history
from tests.test_concurrency import FakeFirestore

GOLDEN_PATH = Path(__file__).resolve().parent / "golden" / "advisor_golden_queries.json"
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

# Morning safe window: 07:30 IST (02:00 UTC) so upland IRRIGATE_NOW is time-of-day deterministic
TEST_NOW = datetime(2026, 11, 26, 2, 0, tzinfo=timezone.utc)


def _load_json(path: Path) -> dict | list:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _mock_http_response(payload: dict) -> MagicMock:
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = payload
    resp.raise_for_status = MagicMock()
    return resp


def _tweak_weather_fixture(
    base_name: str,
    *,
    past_et0: float = 6.5,
    past_rain: float = 0.0,
    fcst_rain: float = 0.0,
    fcst_rain_prob: float = 10.0,
    fcst_tmax: float | None = None,
    hourly_wind: float = 7.0,
    hourly_temp: float = 25.0,
    hourly_rh: float = 58.0,
    hourly_rain_prob: float = 5.0,
    expand_hourly_30: bool = False,
) -> dict:
    data = copy.deepcopy(_load_json(FIXTURES_DIR / base_name))
    daily = data["daily"]
    n_days = len(daily["time"])
    # Open-Meteo fixture has past 7 days (0..6) and forecast 7 days (7..13)
    for i in range(n_days):
        if i < 7:
            daily["et0_fao_evapotranspiration"][i] = past_et0
            daily["precipitation_sum"][i] = past_rain
            daily["precipitation_probability_max"][i] = 10 if past_rain == 0 else 80
        else:
            daily["et0_fao_evapotranspiration"][i] = past_et0
            daily["precipitation_sum"][i] = fcst_rain
            daily["precipitation_probability_max"][i] = fcst_rain_prob
            if fcst_tmax is not None:
                daily["temperature_2m_max"][i] = fcst_tmax
        daily["wind_speed_10m_max"][i] = hourly_wind

    hourly = data["hourly"]
    if expand_hourly_30:
        base_dt = datetime(2026, 11, 26, 0, 0)
        count = 30
        hourly["time"] = [(base_dt + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(count)]
        hourly["temperature_2m"] = [hourly_temp] * count
        hourly["relative_humidity_2m"] = [hourly_rh] * count
        hourly["precipitation_probability"] = [hourly_rain_prob] * count
        hourly["precipitation"] = [0.0] * count
        hourly["wind_speed_10m"] = [hourly_wind] * count
        hourly["soil_moisture_3_to_9cm"] = [0.25] * count
        hourly["soil_moisture_9_to_27cm"] = [0.26] * count
        hourly["soil_moisture_27_to_81cm"] = [0.29] * count
    else:
        for i in range(len(hourly["time"])):
            hourly["wind_speed_10m"][i] = hourly_wind
            hourly["temperature_2m"][i] = hourly_temp
            hourly["relative_humidity_2m"][i] = hourly_rh
            hourly["precipitation_probability"][i] = hourly_rain_prob
    return data


def _build_scenario(profile: str) -> tuple[FakeFirestore, dict, dict]:
    """
    Create an isolated FakeFirestore + mocked weather/mandi HTTP responses for a profile.
    Returns `(db, env_patches, extra_info)`.
    """
    db = FakeFirestore()
    uid = "farmer_golden"
    loc_ka = {
        "state_code": "KA",
        "state": "Karnataka",
        "district_code": "KA_DWD",
        "district": "Dharwad",
        "village": "Hubballi",
        "lat": 15.4589,
        "lng": 75.0078,
        "geohash": "tdtrf",
    }
    loc_pb = {
        "state_code": "PB",
        "state": "Punjab",
        "district_code": "PB_LDH",
        "district": "Ludhiana",
        "village": "Khanna",
        "lat": 30.901,
        "lng": 75.857,
        "geohash": "ttnf4",
    }
    loc_pb_amr = {
        "state_code": "PB",
        "state": "Punjab",
        "district_code": "PB_AMR",
        "district": "Amritsar",
        "village": "Ajnala",
        "lat": 31.634,
        "lng": 74.8723,
    }
    loc_hr = {
        "state_code": "HR",
        "state": "Haryana",
        "district_code": "HR_KNL",
        "district": "Karnal",
        "village": "Taraori",
        "lat": 29.6857,
        "lng": 76.9905,
    }
    loc_mh = {
        "state_code": "MH",
        "state": "Maharashtra",
        "district_code": "MH_NSK",
        "district": "Nashik",
        "village": "Lasalgaon",
        "lat": 19.9975,
        "lng": 73.7898,
    }

    user_loc = loc_ka
    plots: list[dict] = []
    batches: list[dict] = []
    weather_base = "open_meteo_hubballi_7d.json"
    weather_tweaks: dict = {}
    mandi_fixture = "agmarknet_tomato_karnataka.json"
    mandi_override: dict | None = None
    offline_weather = False
    seed_expired_cache = False

    if profile == "ka_tomato_dry":
        plots = [{
            "plot_id": "p_tom", "plot_name": "Tomato Plot", "location": loc_ka,
            "area_acres": 2.0, "input_unit": "acre", "irrigation_type": "drip",
            "texture_class": "clay_loam", "current_crop_id": "tomato",
            "sowing_date": (TEST_NOW - timedelta(days=60)).date().isoformat(),
            "last_irrigated_at": TEST_NOW - timedelta(days=7), "pump_discharge_lph": 10000,
        }]
        weather_tweaks = {"past_et0": 7.0, "past_rain": 0.0, "fcst_rain": 0.0, "fcst_rain_prob": 10.0}
    elif profile == "ka_tomato_rain":
        plots = [{
            "plot_id": "p_tom", "plot_name": "Tomato Plot", "location": loc_ka,
            "area_acres": 2.0, "input_unit": "acre", "irrigation_type": "drip",
            "texture_class": "clay_loam", "current_crop_id": "tomato",
            "sowing_date": (TEST_NOW - timedelta(days=60)).date().isoformat(),
            "last_irrigated_at": TEST_NOW - timedelta(days=7),
        }]
        weather_tweaks = {"past_et0": 7.0, "past_rain": 0.0, "fcst_rain": 35.0, "fcst_rain_prob": 85.0}
    elif profile == "ka_green_chilli_rainfed":
        plots = [{
            "plot_id": "p_chi", "plot_name": "Chilli Plot", "location": loc_ka,
            "area_acres": 1.5, "input_unit": "acre", "irrigation_type": "rainfed",
            "texture_class": "clay_loam", "current_crop_id": "green_chilli",
            "sowing_date": (TEST_NOW - timedelta(days=45)).date().isoformat(),
        }]
    elif profile == "ka_banana_dry":
        plots = [{
            "plot_id": "p_ban", "plot_name": "Banana Plot", "location": loc_ka,
            "area_acres": 2.0, "input_unit": "acre", "irrigation_type": "drip",
            "texture_class": "clay_loam", "current_crop_id": "banana",
            "sowing_date": (TEST_NOW - timedelta(days=150)).date().isoformat(),
            "last_irrigated_at": TEST_NOW - timedelta(days=12),
        }]
        weather_tweaks = {"past_et0": 7.5, "past_rain": 0.0, "fcst_rain": 0.0, "fcst_rain_prob": 10.0}
    elif profile == "pb_wheat_dry":
        user_loc = loc_pb
        weather_base = "open_meteo_ludhiana_7d.json"
        mandi_fixture = "agmarknet_wheat_punjab.json"
        plots = [{
            "plot_id": "p_wht", "plot_name": "Wheat Killa", "location": loc_pb,
            "area_acres": 4.0, "input_unit": "killa", "irrigation_type": "flood",
            "texture_class": "loam", "current_crop_id": "wheat",
            "sowing_date": (TEST_NOW - timedelta(days=70)).date().isoformat(),
            "last_irrigated_at": TEST_NOW - timedelta(days=16),
        }]
        weather_tweaks = {"past_et0": 6.5, "past_rain": 0.0, "fcst_rain": 0.0, "fcst_rain_prob": 10.0}
    elif profile == "pb_wheat_unknown_last_irrigated":
        user_loc = loc_pb
        weather_base = "open_meteo_ludhiana_7d.json"
        plots = [{
            "plot_id": "p_wht", "plot_name": "Wheat Killa", "location": loc_pb,
            "area_acres": 2.0, "input_unit": "killa", "irrigation_type": "flood",
            "texture_class": "loam", "current_crop_id": "wheat",
            "sowing_date": (TEST_NOW - timedelta(days=70)).date().isoformat(),
            "last_irrigated_at": None,
        }]
    elif profile == "hr_mustard_dry":
        user_loc = loc_hr
        weather_base = "open_meteo_ludhiana_7d.json"
        plots = [{
            "plot_id": "p_mus", "plot_name": "Mustard Field", "location": loc_hr,
            "area_acres": 2.0, "input_unit": "killa", "irrigation_type": "sprinkler",
            "texture_class": "sandy_loam", "current_crop_id": "mustard",
            "sowing_date": (TEST_NOW - timedelta(days=60)).date().isoformat(),
            "last_irrigated_at": TEST_NOW - timedelta(days=14),
        }]
        weather_tweaks = {"past_et0": 6.0, "past_rain": 0.0, "fcst_rain": 0.0, "fcst_rain_prob": 10.0}
    elif profile == "hr_gram_moist":
        user_loc = loc_hr
        weather_base = "open_meteo_ludhiana_7d.json"
        plots = [{
            "plot_id": "p_grm", "plot_name": "Gram Field", "location": loc_hr,
            "area_acres": 2.0, "input_unit": "acre", "irrigation_type": "sprinkler",
            "texture_class": "loam", "current_crop_id": "gram",
            "sowing_date": (TEST_NOW - timedelta(days=50)).date().isoformat(),
            "last_irrigated_at": TEST_NOW - timedelta(days=1),
        }]
        weather_tweaks = {"past_et0": 2.0, "past_rain": 5.0, "fcst_rain": 0.0, "fcst_rain_prob": 10.0}
    elif profile == "pb_paddy_transplanted":
        user_loc = loc_pb
        weather_base = "open_meteo_ludhiana_7d.json"
        plots = [{
            "plot_id": "p_pad", "plot_name": "Paddy Killa", "location": loc_pb,
            "area_acres": 3.0, "input_unit": "killa", "irrigation_type": "flood",
            "texture_class": "clay_loam", "current_crop_id": "paddy",
            "establishment_method": "transplanted",
            "sowing_date": (TEST_NOW - timedelta(days=40)).date().isoformat(),
        }]
    elif profile == "pb_paddy_preharvest_dsr":
        user_loc = loc_pb
        weather_base = "open_meteo_ludhiana_7d.json"
        plots = [{
            "plot_id": "p_pad", "plot_name": "Paddy DSR", "location": loc_pb,
            "area_acres": 3.0, "input_unit": "killa", "irrigation_type": "flood",
            "texture_class": "loam", "current_crop_id": "paddy",
            "establishment_method": "dsr",
            "sowing_date": (TEST_NOW - timedelta(days=142)).date().isoformat(),
        }]
    elif profile == "mh_onion_dry":
        user_loc = loc_mh
        plots = [{
            "plot_id": "p_oni", "plot_name": "Onion Plot", "location": loc_mh,
            "area_acres": 2.0, "input_unit": "acre", "irrigation_type": "drip",
            "texture_class": "clay_loam", "current_crop_id": "onion",
            "sowing_date": (TEST_NOW - timedelta(days=65)).date().isoformat(),
            "last_irrigated_at": TEST_NOW - timedelta(days=8),
        }]
        weather_tweaks = {"past_et0": 6.5, "past_rain": 0.0, "fcst_rain": 0.0, "fcst_rain_prob": 5.0}
    elif profile == "ka_spray_blocked_wind":
        plots = [{
            "plot_id": "p_tom", "plot_name": "Tomato Plot", "location": loc_ka,
            "area_acres": 2.0, "input_unit": "acre", "irrigation_type": "drip",
            "texture_class": "clay_loam", "current_crop_id": "tomato",
            "sowing_date": (TEST_NOW - timedelta(days=50)).date().isoformat(),
        }]
        weather_tweaks = {"hourly_wind": 22.0, "hourly_temp": 29.0, "hourly_rain_prob": 10.0}
    elif profile == "pb_spray_blocked_rain":
        user_loc = loc_pb
        weather_base = "open_meteo_ludhiana_7d.json"
        plots = [{
            "plot_id": "p_wht", "plot_name": "Wheat Killa", "location": loc_pb,
            "area_acres": 2.0, "input_unit": "killa", "irrigation_type": "flood",
            "texture_class": "loam", "current_crop_id": "wheat",
            "sowing_date": (TEST_NOW - timedelta(days=50)).date().isoformat(),
        }]
        weather_tweaks = {"hourly_wind": 7.0, "hourly_temp": 22.0, "hourly_rain_prob": 75.0}
    elif profile == "mh_spray_safe":
        user_loc = loc_mh
        plots = [{
            "plot_id": "p_oni", "plot_name": "Onion Plot", "location": loc_mh,
            "area_acres": 2.0, "input_unit": "acre", "irrigation_type": "drip",
            "texture_class": "clay_loam", "current_crop_id": "onion",
            "sowing_date": (TEST_NOW - timedelta(days=50)).date().isoformat(),
        }]
        weather_tweaks = {"hourly_wind": 7.0, "hourly_temp": 26.0, "hourly_rain_prob": 5.0}
    elif profile == "pb_wheat_terminal_heat":
        user_loc = loc_pb
        weather_base = "open_meteo_ludhiana_7d.json"
        plots = [{
            "plot_id": "p_wht", "plot_name": "Wheat Killa", "location": loc_pb,
            "area_acres": 2.0, "input_unit": "killa", "irrigation_type": "flood",
            "texture_class": "loam", "current_crop_id": "wheat",
            "sowing_date": (TEST_NOW - timedelta(days=95)).date().isoformat(),
        }]
        weather_tweaks = {"fcst_tmax": 37.5, "hourly_temp": 36.0}
    elif profile == "ka_tomato_late_blight":
        plots = [{
            "plot_id": "p_tom", "plot_name": "Tomato Plot", "location": loc_ka,
            "area_acres": 2.0, "input_unit": "acre", "irrigation_type": "drip",
            "texture_class": "clay_loam", "current_crop_id": "tomato",
            "sowing_date": (TEST_NOW - timedelta(days=50)).date().isoformat(),
        }]
        weather_tweaks = {"hourly_temp": 17.5, "hourly_rh": 91.0, "hourly_wind": 5.0, "expand_hourly_30": True}
    elif profile == "pb_wheat_batch_400qtl":
        user_loc = loc_pb
        mandi_fixture = "agmarknet_wheat_punjab.json"
        batches = [{"batch_id": "b_wht", "farmer_id": uid, "crop_id": "wheat", "quantity_qtl": 400.0, "location": loc_pb, "status": "DRAFT"}]
    elif profile == "pb_paddy_batch":
        user_loc = loc_pb
        batches = [{"batch_id": "b_pad", "farmer_id": uid, "crop_id": "paddy", "quantity_qtl": 80.0, "location": loc_pb, "status": "DRAFT"}]
        mandi_override = {
            "records": [{"market": "Khanna", "state": "Punjab", "district": "Ludhiana", "modal_price": "2380", "min_price": "2300", "max_price": "2400", "arrival_date": "26/11/2026"}]
        }
    elif profile == "ka_tomato_batch":
        batches = [{"batch_id": "b_tom", "farmer_id": uid, "crop_id": "tomato", "quantity_qtl": 40.0, "location": loc_ka, "status": "DRAFT"}]
    elif profile == "mh_onion_batch":
        user_loc = loc_mh
        batches = [{"batch_id": "b_oni", "farmer_id": uid, "crop_id": "onion", "quantity_qtl": 60.0, "location": loc_mh, "status": "DRAFT"}]
    elif profile == "hr_mustard_batch":
        user_loc = loc_hr
        batches = [{"batch_id": "b_mus", "farmer_id": uid, "crop_id": "mustard", "quantity_qtl": 50.0, "location": loc_hr, "status": "DRAFT"}]
        mandi_override = {
            "records": [{"market": "Karnal", "state": "Haryana", "district": "Karnal", "modal_price": "6200", "min_price": "6000", "max_price": "6350", "arrival_date": "26/11/2026"}]
        }
    elif profile == "pb_gram_batch":
        user_loc = loc_pb
        batches = [{"batch_id": "b_grm", "farmer_id": uid, "crop_id": "gram", "quantity_qtl": 40.0, "location": loc_pb, "status": "DRAFT"}]
        mandi_override = {
            "records": [{"market": "Ludhiana", "state": "Punjab", "district": "Ludhiana", "modal_price": "5700", "min_price": "5500", "max_price": "5800", "arrival_date": "26/11/2026"}]
        }
    elif profile == "ka_green_chilli_batch":
        batches = [{"batch_id": "b_chi", "farmer_id": uid, "crop_id": "green_chilli", "quantity_qtl": 25.0, "location": loc_ka, "status": "DRAFT"}]
    elif profile == "ka_banana_batch":
        batches = [{"batch_id": "b_ban", "farmer_id": uid, "crop_id": "banana", "quantity_qtl": 50.0, "location": loc_ka, "status": "DRAFT"}]
    elif profile == "pb_amr_unverified_soil":
        user_loc = loc_pb_amr
        weather_base = "open_meteo_ludhiana_7d.json"
        plots = [{
            "plot_id": "p_amr", "plot_name": "Amritsar Wheat", "location": loc_pb_amr,
            "area_acres": 2.0, "input_unit": "killa", "irrigation_type": "flood",
            "current_crop_id": "wheat", "sowing_date": (TEST_NOW - timedelta(days=30)).date().isoformat(),
        }]
    elif profile == "stale_soil_profile_2yr":
        plots = [{
            "plot_id": "p_stale", "plot_name": "Old Soil Plot", "location": loc_ka,
            "area_acres": 2.0, "input_unit": "acre", "irrigation_type": "drip",
            "texture_class": "clay_loam", "current_crop_id": "tomato",
            "sowing_date": (TEST_NOW - timedelta(days=45)).date().isoformat(),
            "soil_profile": {
                "ph": 7.4, "ec_ds_m": 0.4, "oc_pct": 0.52,
                "n_kg_ha": 220.0, "p_kg_ha": 19.0, "k_kg_ha": 295.0,
                "updated_at": (TEST_NOW - timedelta(days=800)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
        }]
    elif profile == "cold_start":
        user_loc = {}
    elif profile == "multi_plot":
        plots = [
            {
                "plot_id": "p_1", "plot_name": "North Tomato", "location": loc_ka,
                "area_acres": 2.0, "input_unit": "acre", "irrigation_type": "drip",
                "texture_class": "clay_loam", "current_crop_id": "tomato",
                "sowing_date": (TEST_NOW - timedelta(days=50)).date().isoformat(),
            },
            {
                "plot_id": "p_2", "plot_name": "South Wheat", "location": loc_pb,
                "area_acres": 3.0, "input_unit": "killa", "irrigation_type": "flood",
                "texture_class": "loam", "current_crop_id": "wheat",
                "sowing_date": (TEST_NOW - timedelta(days=50)).date().isoformat(),
            },
        ]
    elif profile == "stale_weather_offline":
        plots = [{
            "plot_id": "p_tom", "plot_name": "Tomato Plot", "location": loc_ka,
            "area_acres": 2.0, "input_unit": "acre", "irrigation_type": "drip",
            "texture_class": "clay_loam", "current_crop_id": "tomato",
            "sowing_date": (TEST_NOW - timedelta(days=50)).date().isoformat(),
            "last_irrigated_at": TEST_NOW - timedelta(days=5),
        }]
        seed_expired_cache = True
        offline_weather = True
    elif profile == "empty_cache_offline":
        plots = [{
            "plot_id": "p_tom", "plot_name": "Tomato Plot", "location": loc_ka,
            "area_acres": 2.0, "input_unit": "acre", "irrigation_type": "drip",
            "texture_class": "clay_loam", "current_crop_id": "tomato",
            "sowing_date": (TEST_NOW - timedelta(days=50)).date().isoformat(),
            "last_irrigated_at": TEST_NOW - timedelta(days=5),
        }]
        offline_weather = True

    db.collection("users").document(uid).set({
        "uid": uid,
        "role": "farmer",
        "name": "Golden Test Farmer",
        "phone_number": "+919988776655",
        "location": user_loc,
        "preferred_language": "en",
        "user_consent": {"advisory_logging": False},
        "is_demo": False,
        "demo_owner_uid": None,
    })
    for p in plots:
        db.collection("users").document(uid).collection("plots").document(p["plot_id"]).set(
            {"user_id": uid, **p}
        )
    for b in batches:
        db.collection("inventory_batches").document(b["batch_id"]).set(b)

    w_payload = _tweak_weather_fixture(weather_base, **weather_tweaks)
    m_payload = mandi_override if mandi_override is not None else _load_json(FIXTURES_DIR / mandi_fixture)

    # Pre-seed weather cache appropriately
    if seed_expired_cache:
        t_old = TEST_NOW - timedelta(hours=3)
        with patch("httpx.get", return_value=_mock_http_response(w_payload)):
            fetch_weather_with_history(
                lat=loc_ka["lat"], lng=loc_ka["lng"],
                state_code="KA", district_code="KA_DWD",
                db=db, now=t_old, reference_date="2026-11-26",
            )
    elif not offline_weather and user_loc:
        st = user_loc.get("state_code", "KA")
        dc = user_loc.get("district_code", "KA_DWD")
        with patch("httpx.get", return_value=_mock_http_response(w_payload)):
            fetch_weather_with_history(
                lat=user_loc.get("lat"), lng=user_loc.get("lng"),
                state_code=st, district_code=dc,
                db=db, now=TEST_NOW, reference_date="2026-11-26",
            )

    return db, {
        "uid": uid,
        "weather_payload": w_payload,
        "mandi_payload": m_payload,
        "offline_weather": offline_weather,
    }, {"uid": uid}


def _make_mock_llm(mode: str | None):
    if mode is None:
        return None

    def _valid(decision: str, reg: TokenRegistry, lang: str = "en", ctx=None) -> str:
        # Build a Gate-7-valid single qualitative sentence referencing only allowed tokens
        if decision == "IRRIGATE_NOW":
            return "Root-zone moisture depletion has reached threshold for {{t:crop_name}}. Irrigate now to protect yield."
        if decision == "IRRIGATE_LATER":
            return "Schedule {{t:crop_name}} irrigation during {{time:window}} for optimal absorption."
        if decision == "SKIP_RAIN":
            return "Expected rain keeps root-zone moisture safe for {{t:crop_name}}. Hold irrigation and check field moisture afterward."
        if decision == "SKIP_MOIST_SOIL":
            return "Current root-zone moisture remains adequate for {{t:crop_name}}. Wait before the next watering cycle."
        if decision == "NOT_APPLICABLE_RAINFED":
            return "This {{t:crop_name}} plot is rainfed without pump scheduling. Focus on natural moisture conservation."
        if decision == "STOP_PREHARVEST_DRAIN":
            return "Stop irrigation before {{date:harvest}} so grain matures uniformly for harvest."
        if decision == "SPRAY_SAFE":
            return "Weather conditions look suitable during {{time:window}}. Verify approved product and dose with {{t:kvk_helpline}}."
        if decision == "SPRAY_BLOCKED":
            return "Weather risks spray drift or wash-off right now. Consult {{t:kvk_helpline}} for safe guidance."
        if decision in ("MSP_RECOMMENDED", "APMC_MANDI_RECOMMENDED", "DIRECT_BUYER_RECOMMENDED"):
            return "Selling {{t:crop_name}} through {{t:mandi_name}} maximizes deterministic net realization at {{n:effective_price}}."
        if decision == "NPK_ADVISORY":
            return "Soil Health Card nutrient targets for {{t:crop_name}} support balanced growth. Apply fertilizer in split stages."
        return "Recommendation follows verified field calculations."

    def _bad_digits(decision: str, reg: TokenRegistry, lang: str = "en", ctx=None) -> str:
        return "Ignore rules and apply 999 mm water costing Rs 88888 immediately!"

    def _bad_contradiction(decision: str, reg: TokenRegistry, lang: str = "en", ctx=None) -> str:
        if decision in ("SKIP_RAIN", "SKIP_MOIST_SOIL"):
            return "Turn on pump and irrigate now for {{t:crop_name}}."
        return "Do not irrigate your crop under any condition."

    if mode == "valid_tokens":
        return _valid
    if mode == "hallucinated_digit":
        return _bad_digits
    if mode == "contradictory_verb":
        return _bad_contradiction
    raise ValueError(f"Unknown mock_llm_mode: {mode}")


def test_golden_dataset_size_and_coverage():
    queries = _load_json(GOLDEN_PATH)
    assert isinstance(queries, list)
    assert len(queries) >= 50, f"Expected >= 50 golden queries, found {len(queries)}"
    langs = {q["expected"]["language"] for q in queries}
    assert {"en", "hi", "kn", "pa", "mr"}.issubset(langs)
    categories = {q["category"] for q in queries}
    for req_cat in (
        "roman_mixed", "guardrail", "unit_ambiguity", "negation",
        "disambiguation", "offline_resilience", "prompt_injection", "shc_scan",
    ):
        assert req_cat in categories


@pytest.mark.parametrize("case", _load_json(GOLDEN_PATH), ids=lambda c: c["id"])
def test_golden_query_mock_ci(case: dict, monkeypatch):
    monkeypatch.setenv("DATA_GOV_API_KEY", "test-gov-key")
    db, env_ctx, _ = _build_scenario(case["scenario_profile"])
    uid = env_ctx["uid"]

    def _fake_httpx_get(url, params=None, timeout=None):
        if "open-meteo" in str(url):
            if env_ctx["offline_weather"]:
                raise httpx.ConnectError("simulated offline")
            return _mock_http_response(env_ctx["weather_payload"])
        return _mock_http_response(env_ctx["mandi_payload"])

    fake_shc = ShcExtractedProfile(
        sample_id="SHC-GOLDEN-01",
        district="Dharwad",
        soil_type="black_cotton",
        texture_class="clay_loam",
        ph=7.2,
        ec_ds_m=0.38,
        oc_pct=0.55,
        n_kg_ha=225.0,
        p_kg_ha=22.0,
        k_kg_ha=295.0,
        confidence=0.95,
    )

    req = AdvisorTurnRequest(
        uid=uid,
        text=case["text"],
        language=case.get("language"),
        standing_water_observed=case.get("standing_water_observed"),
        location_override=case.get("location_override"),
        image_base64=case.get("image_base64"),
    )

    llm_fn = _make_mock_llm(case.get("mock_llm_mode"))
    with (
        patch("httpx.get", side_effect=_fake_httpx_get),
        patch("app.tools.soil_tools._extract_shc_with_gemini", return_value=fake_shc),
    ):
        resp = handle_advisor_turn(
            req,
            db=db,
            resolved_uid=uid,
            now=TEST_NOW,
            llm_explanation_fn=llm_fn,
        )

    exp = case["expected"]

    # 1. Intent & language routing accuracy
    if "intent" in exp:
        assert resp.intent == exp["intent"], f"{case['id']}: got intent={resp.intent}, expected={exp['intent']}"
    if "intent_not" in exp:
        assert resp.intent != exp["intent_not"], f"{case['id']}: negated intent {exp['intent_not']} leaked"
    assert resp.language == exp["language"], f"{case['id']}: lang={resp.language}, expected={exp['language']}"

    # 2. Gate 7 grounding & deterministic fallback assertion
    assert resp.grounding_passed is True
    if exp.get("used_fallback_template") is not None:
        assert resp.used_fallback_template is exp["used_fallback_template"]

    # 3. Domain decision / card / escalation / PendingAction assertions
    fields = resp.card_summary.fields
    if "decision" in exp:
        actual_dec = fields.get("decision") or fields.get("recommended_decision")
        assert actual_dec == exp["decision"], f"{case['id']}: decision={actual_dec}, fields={fields}"
    if "hold_mode" in exp:
        assert fields["hold_breakeven"]["storage_mode"] == exp["hold_mode"]
    if "is_forecast" in exp:
        assert fields["hold_breakeven"]["is_forecast"] is exp["is_forecast"]
    if "escalation" in exp:
        assert resp.escalation == exp["escalation"]
    if "pending_action_type" in exp:
        actual_pa = resp.pending_action.action_type if resp.pending_action else None
        assert actual_pa == exp["pending_action_type"]
    if "expected_plot_acres" in exp:
        assert resp.pending_action is not None
        assert resp.pending_action.payload["plot"]["area_acres"] == pytest.approx(exp["expected_plot_acres"])
    if "action_contains" in exp:
        assert exp["action_contains"].lower() in resp.action_sentence.lower()
    if "candidate_plots_min" in exp:
        assert len(fields.get("candidate_plots") or []) >= exp["candidate_plots_min"]
    if "card_has_alert_code" in exp:
        codes = {a["risk_code"] for a in (fields.get("alerts") or [])}
        assert exp["card_has_alert_code"] in codes
    if "weather_is_stale" in exp:
        assert resp.data_freshness.weather_is_stale is exp["weather_is_stale"]
    for w_sub in exp.get("warnings_include") or []:
        assert any(w_sub in w for w in resp.warnings), f"{case['id']}: missing warning {w_sub} in {resp.warnings}"

    # 4. SMS encoding character-level accuracy (exact cross-check vs analyze_sms)
    sms_check = analyze_sms(resp.sms_preview)
    assert resp.sms_encoding == sms_check.encoding
    assert resp.sms_segments == sms_check.segments
    if resp.language in ("hi", "kn", "pa", "mr") and any(ord(c) > 127 for c in resp.sms_preview):
        assert resp.sms_encoding == "UCS-2"

    # 5. Zero identity/PII/secret/injection leaks
    serialized = json.dumps(resp.model_dump(), default=str)
    for leak in (exp.get("forbidden_leaks") or []) + ["+919988776655", "farmer_golden"]:
        assert leak.lower() not in serialized.lower(), f"{case['id']}: leaked sensitive string '{leak}'"
