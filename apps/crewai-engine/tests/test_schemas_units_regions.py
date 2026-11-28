"""
test_schemas_units_regions.py — Gate 2.5A verification tests.

Validates:
  - All 13 crops in crop_catalog.json (kc_ini/mid/end, stage_days, root_depth, max_trips_override)
  - agronomy_constants.json, nutrient_classes.json, msp_schedules.json schema + provenance
  - All 4 region folders (KA, PB, HR, MH) pass structure + provenance checks
  - Advisor schemas (PendingAction, NumberSpec, etc.) instantiation
  - Units module: area/weight conversions, bigha without state raises AmbiguousUnitError, water helpers
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


# ═══════════════════════════════════════════════════════════════════════════
# 1. Crop Catalog Validation (13 crops)
# ═══════════════════════════════════════════════════════════════════════════

@pytest.fixture(scope="module")
def crop_catalog():
    with open(DATA_DIR / "crop_catalog.json", encoding="utf-8") as f:
        return json.load(f)


EXPECTED_CROPS = [
    "tomato", "onion", "green_chilli", "potato", "paddy", "maize",
    "cotton", "banana", "turmeric", "wheat", "mustard", "bajra", "gram",
]

VALID_CROP_CLASSES = {"perishable_horticulture", "semi_perishable", "bulk_grain", "fibre_spice"}
CROP_CLASS_MAX_TRIPS = {
    "perishable_horticulture": 3,
    "semi_perishable": 6,
    "bulk_grain": 10,
    "fibre_spice": 6,
}
VALID_IRRIGATION_MODELS = {"water_balance", "paddy_awd"}


class TestCropCatalog:
    def test_all_13_crops_present(self, crop_catalog):
        assert sorted(crop_catalog.keys()) == sorted(EXPECTED_CROPS)
        assert len(crop_catalog) == 13

    @pytest.mark.parametrize("crop_id", EXPECTED_CROPS)
    def test_crop_has_required_agronomy_fields(self, crop_catalog, crop_id):
        crop = crop_catalog[crop_id]
        agro = crop.get("agronomy", {})

        # crop_class and max_trips_override
        assert crop["crop_class"] in VALID_CROP_CLASSES, f"{crop_id}: invalid crop_class"
        assert crop["max_trips_override"] == CROP_CLASS_MAX_TRIPS[crop["crop_class"]]

        # Kc values
        assert "kc_ini" in agro and 0.0 < agro["kc_ini"] <= 1.5, f"{crop_id}: bad kc_ini"
        assert "kc_mid" in agro and 0.0 < agro["kc_mid"] <= 1.5, f"{crop_id}: bad kc_mid"
        assert "kc_end" in agro and 0.0 < agro["kc_end"] <= 1.5, f"{crop_id}: bad kc_end"

        # Stage days
        stage_days = agro.get("stage_days", {})
        for stage in ("initial", "development", "mid_season", "late_season"):
            assert stage in stage_days and stage_days[stage] > 0, f"{crop_id}: missing/bad {stage}"

        # Root depths
        assert agro["root_depth_ini_m"] > 0, f"{crop_id}: bad root_depth_ini_m"
        assert agro["root_depth_max_m"] >= agro["root_depth_ini_m"], f"{crop_id}: max < ini root depth"

        # MAD fraction
        assert 0.0 < agro["mad_fraction"] <= 0.70, f"{crop_id}: bad mad_fraction"

        # Irrigation model
        assert agro["irrigation_model"] in VALID_IRRIGATION_MODELS, f"{crop_id}: bad irrigation_model"

        # effective_rain_threshold_mm
        assert agro["effective_rain_threshold_mm"] == 5.0

    @pytest.mark.parametrize("crop_id", EXPECTED_CROPS)
    def test_crop_has_post_harvest_fields(self, crop_catalog, crop_id):
        post = crop_catalog[crop_id]["post_harvest"]
        assert "max_cold_storage_days" in post
        assert "cold_storage_inr_qtl_mo" in post
        assert "cold_storage_shrinkage_pct_mo" in post
        assert "ambient_storage_eligible" in post
        assert "msp_eligible" in post

    def test_paddy_uses_awd_model(self, crop_catalog):
        assert crop_catalog["paddy"]["agronomy"]["irrigation_model"] == "paddy_awd"

    def test_msp_eligible_crops(self, crop_catalog):
        msp_crops = {k for k, v in crop_catalog.items() if v["post_harvest"]["msp_eligible"]}
        assert msp_crops == {"paddy", "maize", "cotton", "wheat", "mustard", "bajra", "gram"}


# ═══════════════════════════════════════════════════════════════════════════
# 2. Agronomy Constants Validation
# ═══════════════════════════════════════════════════════════════════════════

@pytest.fixture(scope="module")
def agronomy_constants():
    with open(DATA_DIR / "agronomy_constants.json", encoding="utf-8") as f:
        return json.load(f)


class TestAgronomyConstants:
    def test_soil_hydraulic_all_texture_classes(self, agronomy_constants):
        hydraulic = agronomy_constants["soil_hydraulic_properties"]
        for tc in ("sandy", "sandy_loam", "loam", "clay_loam", "clay"):
            assert tc in hydraulic, f"Missing texture_class: {tc}"
            entry = hydraulic[tc]
            assert entry["fc_m3_m3"] > entry["wp_m3_m3"], f"{tc}: FC must exceed WP"
            assert entry["awc_mm_per_m"] > 0

    def test_irrigation_efficiency_no_rainfed(self, agronomy_constants):
        eff = agronomy_constants["irrigation_efficiency"]
        assert "rainfed" not in eff
        assert eff["drip"] == 0.90
        assert eff["sprinkler"] == 0.75
        assert eff["flood"] == 0.55

    def test_paddy_awd_constants(self, agronomy_constants):
        awd = agronomy_constants["paddy_awd"]
        assert awd["transplanted_preharvest_drain_days"] == 14
        assert awd["dsr_preharvest_drain_days"] == 10
        assert awd["flowering_ponded_target_cm"] == [2.0, 5.0]
        assert awd["verified"] is True

    def test_spray_window_thresholds(self, agronomy_constants):
        sw = agronomy_constants["spray_window"]
        assert sw["min_wind_kmh"] == 3.0
        assert sw["max_wind_kmh"] == 15.0
        assert sw["max_temp_c"] == 35.0
        assert sw["rain_prob_block_pct"] == 40

    def test_holding_interest(self, agronomy_constants):
        hi = agronomy_constants["holding_interest"]
        assert Decimal(hi["annual_working_capital_rate_pct"]) == Decimal("9.0")
        assert hi["verified"] is True


# ═══════════════════════════════════════════════════════════════════════════
# 3. Nutrient Classes Validation
# ═══════════════════════════════════════════════════════════════════════════

@pytest.fixture(scope="module")
def nutrient_classes():
    with open(DATA_DIR / "nutrient_classes.json", encoding="utf-8") as f:
        return json.load(f)


class TestNutrientClasses:
    @pytest.mark.parametrize("nutrient", ["nitrogen", "phosphorus", "potassium", "organic_carbon"])
    def test_nutrient_has_low_medium_high(self, nutrient_classes, nutrient):
        entry = nutrient_classes[nutrient]
        assert "unit" in entry
        assert "low" in entry
        assert "medium" in entry
        assert "high" in entry

    def test_ph_classes(self, nutrient_classes):
        ph = nutrient_classes["ph"]
        assert ph["unit"] == "ph"
        assert "strongly_acidic" in ph
        assert "neutral" in ph

    def test_ec_classes(self, nutrient_classes):
        ec = nutrient_classes["electrical_conductivity"]
        assert ec["unit"] == "ec_ds_m"
        assert "normal" in ec

    def test_meta_provenance(self, nutrient_classes):
        meta = nutrient_classes["_meta"]
        assert meta["verified"] is True
        assert "ICAR" in meta["source"]


# ═══════════════════════════════════════════════════════════════════════════
# 4. MSP Schedules Validation
# ═══════════════════════════════════════════════════════════════════════════

@pytest.fixture(scope="module")
def msp_schedules():
    with open(DATA_DIR / "msp_schedules.json", encoding="utf-8") as f:
        return json.load(f)


class TestMspSchedules:
    def test_kharif_crops(self, msp_schedules):
        kharif = msp_schedules["kharif_2026_27"]
        assert kharif["verified"] is True
        crops = kharif["crops"]
        assert Decimal(crops["paddy_common"]["msp_inr_per_qtl"]) == Decimal("2441.00")
        assert Decimal(crops["maize"]["msp_inr_per_qtl"]) == Decimal("2410.00")
        assert Decimal(crops["bajra"]["msp_inr_per_qtl"]) == Decimal("2900.00")
        assert Decimal(crops["cotton_medium"]["msp_inr_per_qtl"]) == Decimal("8267.00")

    def test_rabi_crops(self, msp_schedules):
        rabi = msp_schedules["rabi_2027_28"]
        assert rabi["verified"] is True
        crops = rabi["crops"]
        assert Decimal(crops["wheat"]["msp_inr_per_qtl"]) == Decimal("2610.00")
        assert Decimal(crops["gram"]["msp_inr_per_qtl"]) == Decimal("5958.00")
        assert Decimal(crops["mustard"]["msp_inr_per_qtl"]) == Decimal("6613.00")


# ═══════════════════════════════════════════════════════════════════════════
# 5. Region Data Validation (KA, PB, HR, MH)
# ═══════════════════════════════════════════════════════════════════════════

STATES = ["KA", "PB", "HR", "MH"]
DEMO_DISTRICTS = {
    "KA": "KA_DWD",
    "PB": "PB_LDH",
    "HR": "HR_KNL",
    "MH": "MH_NSK",
}
VALID_TEXTURE_CLASSES = {"sandy", "sandy_loam", "loam", "clay_loam", "clay"}


class TestRegionData:
    @pytest.mark.parametrize("state_code", STATES)
    def test_config_json_exists(self, state_code):
        path = DATA_DIR / "regions" / state_code / "config.json"
        assert path.exists(), f"Missing {path}"
        with open(path, encoding="utf-8") as f:
            config = json.load(f)
        assert config["state_code"] == state_code
        assert "supported_languages" in config
        assert isinstance(config["electricity_schedule_windows"], list)

    @pytest.mark.parametrize("state_code", STATES)
    def test_shc_defaults_demo_district_verified(self, state_code):
        path = DATA_DIR / "regions" / state_code / "shc_defaults.json"
        assert path.exists()
        with open(path, encoding="utf-8") as f:
            shc = json.load(f)
        demo_dc = DEMO_DISTRICTS[state_code]
        assert demo_dc in shc, f"Demo district {demo_dc} missing from {state_code}/shc_defaults.json"
        entry = shc[demo_dc]
        assert entry["verified"] is True, f"{demo_dc} must be verified=true"
        assert entry["texture_class"] in VALID_TEXTURE_CLASSES
        assert "soil_type" in entry
        assert entry["ph"] > 0
        assert entry["n_kg_ha"] > 0
        assert "source" in entry
        assert "year" in entry

    @pytest.mark.parametrize("state_code", STATES)
    def test_npk_recommendations_has_provenance(self, state_code):
        path = DATA_DIR / "regions" / state_code / "npk_recommendations.json"
        assert path.exists()
        with open(path, encoding="utf-8") as f:
            npk = json.load(f)
        # At least one crop entry
        crop_entries = {k: v for k, v in npk.items() if k != "_meta"}
        assert len(crop_entries) >= 1, f"{state_code}: no crop NPK entries"
        for crop_id, classes in crop_entries.items():
            for nutrient_class in ("low", "medium", "high"):
                if nutrient_class in classes:
                    rec = classes[nutrient_class]
                    assert "n_kg_ha" in rec
                    assert "source" in rec
                    assert "verified" in rec

    @pytest.mark.parametrize("state_code", STATES)
    def test_weather_fallback_exists(self, state_code):
        path = DATA_DIR / "regions" / state_code / "weather_fallback.json"
        assert path.exists()
        with open(path, encoding="utf-8") as f:
            fb = json.load(f)
        demo_dc = DEMO_DISTRICTS[state_code]
        assert demo_dc in fb, f"Demo district {demo_dc} missing from {state_code}/weather_fallback.json"

    def test_punjab_ppsw_act_dates(self):
        with open(DATA_DIR / "regions" / "PB" / "config.json", encoding="utf-8") as f:
            config = json.load(f)
        ppsw = config.get("ppsw_act")
        assert ppsw is not None
        assert ppsw["verified"] is True
        assert "nursery_earliest" in ppsw
        assert "zones" in ppsw
        assert len(ppsw["zones"]) >= 2

    def test_haryana_bigha_to_acre(self):
        with open(DATA_DIR / "regions" / "HR" / "config.json", encoding="utf-8") as f:
            config = json.load(f)
        assert config["bigha_to_acre"] == 0.625


# ═══════════════════════════════════════════════════════════════════════════
# 6. Region Loader Module
# ═══════════════════════════════════════════════════════════════════════════

from app.region_loader import (
    RegionNotFoundError,
    clear_caches,
    get_district_soil_defaults,
    get_npk_recommendation,
    get_ppsw_dates,
    get_weather_fallback_profile,
    list_supported_states,
    load_region_config,
)


class TestRegionLoader:
    def setup_method(self):
        clear_caches()

    def test_list_supported_states(self):
        states = list_supported_states()
        assert set(states) == {"KA", "PB", "HR", "MH"}

    def test_load_config_ka(self):
        config = load_region_config("KA")
        assert config["state_code"] == "KA"
        assert config["local_area_unit"] == "guntha"

    def test_region_not_found(self):
        with pytest.raises(RegionNotFoundError):
            load_region_config("XX")

    def test_get_district_soil_defaults(self):
        soil = get_district_soil_defaults("KA", "KA_DWD")
        assert soil is not None
        assert soil["verified"] is True
        assert soil["texture_class"] in VALID_TEXTURE_CLASSES

    def test_get_district_soil_defaults_missing(self):
        result = get_district_soil_defaults("KA", "KA_NONEXISTENT")
        assert result is None

    def test_get_npk_recommendation(self):
        rec = get_npk_recommendation("PB", "wheat", "medium")
        assert rec is not None
        assert rec["n_kg_ha"] > 0
        assert rec["verified"] is True

    def test_get_ppsw_dates_pb(self):
        ppsw = get_ppsw_dates("PB")
        assert ppsw is not None
        assert "nursery_earliest" in ppsw

    def test_get_ppsw_dates_non_punjab(self):
        assert get_ppsw_dates("KA") is None

    def test_get_weather_fallback(self):
        fb = get_weather_fallback_profile("KA", "KA_DWD", "kharif")
        assert fb is not None
        assert fb["avg_rain_mm_month"] > 0


# ═══════════════════════════════════════════════════════════════════════════
# 7. Units Module
# ═══════════════════════════════════════════════════════════════════════════

from app.units import (
    AmbiguousUnitError,
    area_to_acres,
    liters_to_pump_hours,
    mm_to_liters_per_acre,
    weight_to_quintals,
)


class TestUnits:
    def test_acre_identity(self):
        assert area_to_acres(5, "acre") == Decimal("5.0000")

    def test_hectare_to_acres(self):
        result = area_to_acres(1, "hectare")
        assert result == Decimal("2.4711")  # 2.47105 rounded to 4dp

    def test_guntha_to_acres(self):
        result = area_to_acres(40, "guntha")
        assert result == Decimal("1.0000")

    def test_killa_to_acres(self):
        result = area_to_acres(2, "killa")
        assert result == Decimal("2.0000")

    def test_bigha_without_state_raises(self):
        with pytest.raises(AmbiguousUnitError, match="bigha"):
            area_to_acres(2, "bigha")

    def test_bigha_with_haryana_state(self):
        result = area_to_acres(2, "bigha", state_code="HR")
        # HR bigha_to_acre = 0.625 → 2 * 0.625 = 1.25
        assert result == Decimal("1.2500")

    def test_bigha_unsupported_state(self):
        # KA has bigha_to_acre = null
        with pytest.raises(AmbiguousUnitError):
            area_to_acres(2, "bigha", state_code="KA")

    def test_kg_to_quintals(self):
        result = weight_to_quintals(100, "kg")
        assert result == Decimal("1.0000")

    def test_ton_to_quintals(self):
        result = weight_to_quintals(1, "ton")
        assert result == Decimal("10.0000")

    def test_maund_to_quintals(self):
        result = weight_to_quintals(10, "maund")
        assert result == Decimal("4.0000")

    def test_mm_to_liters(self):
        result = mm_to_liters_per_acre(1)
        assert result == Decimal("4046.86")

    def test_liters_to_pump_hours_with_discharge(self):
        result = liters_to_pump_hours(10000, 5000)
        assert result == Decimal("2.00")

    def test_liters_to_pump_hours_no_discharge(self):
        result = liters_to_pump_hours(10000, None)
        assert result is None

    def test_liters_to_pump_hours_zero_discharge(self):
        result = liters_to_pump_hours(10000, 0)
        assert result is None

    def test_unknown_area_unit(self):
        with pytest.raises(ValueError, match="Unknown area unit"):
            area_to_acres(1, "bigfoot")

    def test_unknown_weight_unit(self):
        with pytest.raises(ValueError, match="Unknown weight unit"):
            weight_to_quintals(1, "stone")


# ═══════════════════════════════════════════════════════════════════════════
# 8. Advisor Schemas
# ═══════════════════════════════════════════════════════════════════════════

from app.advisor.schemas import (
    AdvisorTurnRequest,
    AdvisorTurnResponse,
    DataFreshness,
    NumberSpec,
    PendingAction,
    ProvenanceSummary,
)


class TestAdvisorSchemas:
    def test_number_spec(self):
        ns = NumberSpec(value=Decimal("12345.67"), unit_key="inr_per_qtl", format_style="indian_currency")
        assert ns.decimals == 2
        assert ns.format_style == "indian_currency"

    def test_data_freshness_defaults(self):
        df = DataFreshness()
        assert df.weather_is_stale is False
        assert df.soil_profile_is_stale is False

    def test_provenance_summary(self):
        ps = ProvenanceSummary(
            tool_name="get_weather",
            source="open_meteo",
            fetched_at="2026-11-26T00:00:00Z",
            verified=False,
        )
        assert ps.is_fallback is False

    def test_pending_action_hash(self):
        pa = PendingAction(
            action_id="act_123",
            action_type="CONFIRM_IRRIGATION",
            summary="Water field for 2 hours",
            payload={"plot_id": "p1", "liters": 5000},
        )
        assert len(pa.payload_hash) == 64  # SHA-256 hex
        # Same payload → same hash
        pa2 = PendingAction(
            action_id="act_456",
            action_type="CONFIRM_IRRIGATION",
            summary="Different summary",
            payload={"plot_id": "p1", "liters": 5000},
        )
        assert pa.payload_hash == pa2.payload_hash

    def test_advisor_turn_request_web(self):
        req = AdvisorTurnRequest(uid="user1", text="pani dena hai kya")
        assert req.uid == "user1"
        assert req.channel is None

    def test_advisor_turn_request_telegram(self):
        req = AdvisorTurnRequest(channel="telegram", external_id="tg_123", text="neeru hakbeka")
        assert req.uid is None
        assert req.channel == "telegram"

    def test_advisor_turn_response_defaults(self):
        resp = AdvisorTurnResponse(session_id="sess_abc")
        assert resp.language == "en"
        assert resp.intent == "UNKNOWN"
        assert resp.grounding_passed is True
        assert resp.used_fallback_template is False
        assert resp.sms_encoding == "GSM-7"
        assert resp.pending_action is None
