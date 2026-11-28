"""
test_agronomy.py — Gate 2.5B verification tests for deterministic agronomy modules.

Hand-verified fixtures covering:
  - Daily day-by-day soil-water balance D_t reconstruction (tomato clay_loam drip)
  - 30%-rain probability non-suppression vs. >=50% qualifying rain SKIP_RAIN
  - Rainfed plot guard (NOT_APPLICABLE_RAINFED)
  - Unknown last_irrigated_at fallback -> low-confidence volumetric soil moisture proxy
  - Midday heat (11:00-16:00) deferral -> IRRIGATE_LATER
  - Paddy AWD (transplanted 14d drain vs. DSR 10d drain, flowering continuous water, PPSW check, missing_slot)
  - Spray window blocks (wind < 3 km/h, wind > 15 km/h, temp > 35 C, rain >= 40% in 6h) + KVK escalation
  - Seasonal risks (wheat terminal heat >= 35C, frost <= 4C, tomato/potato late-blight 24h cool-humid window)
  - Regional NPK advisor (verified vs. indicative provenance + >730-day stale SHC warning)
"""

from __future__ import annotations

import pytest

from app.agronomy import (
    compute_paddy_awd,
    compute_water_balance,
    evaluate_seasonal_risks,
    evaluate_spray_window,
    recommend_npk,
)


class TestWaterBalance:
    """Hand-verified daily FAO-56 soil-water balance fixtures."""

    def _base_history(self):
        # 5 days since last_irrigated_at = 2026-11-10 -> mid-season tomato (kc=1.15, Zr=0.70)
        # Nov 11: 9.2 (rain 3.0 < 5.0 -> Peff=0) -> D=9.2
        # Nov 12: +9.2 -> D=18.4
        # Nov 13: +9.2 - 6.0 (rain 6.0 >= 5.0) -> D=21.6
        # Nov 14: +11.5 -> D=33.1
        # Nov 15: +11.5 -> D_today = 44.6 mm (TAW = 119.0 mm, RAW = 47.6 mm)
        return [
            {"date": "2026-11-11", "et0_mm": 8.0, "rain_mm": 3.0},
            {"date": "2026-11-12", "et0_mm": 8.0, "rain_mm": 0.0},
            {"date": "2026-11-13", "et0_mm": 8.0, "rain_mm": 6.0},
            {"date": "2026-11-14", "et0_mm": 10.0, "rain_mm": 0.0},
            {"date": "2026-11-15", "et0_mm": 10.0, "rain_mm": 0.0},
        ]

    def test_day_by_day_depletion_and_30pct_rain_never_suppresses(self):
        # Day +1 Et0=5.0 -> ETc=5.75 -> D_24h_dry = 44.6 + 5.75 = 50.35 >= RAW(47.6)
        # Even 30mm rain at 30% prob MUST NOT suppress irrigation -> IRRIGATE_NOW
        res = compute_water_balance(
            crop_id="tomato",
            sowing_date="2026-09-01",
            today="2026-11-15",
            irrigation_type="drip",
            texture_class="clay_loam",
            last_irrigated_at="2026-11-10",
            daily_history=self._base_history(),
            forecast_48h=[
                {"date": "2026-11-16", "et0_mm": 5.0, "rain_mm": 30.0, "rain_prob_pct": 30.0},
                {"date": "2026-11-17", "et0_mm": 5.0, "rain_mm": 0.0, "rain_prob_pct": 10.0},
            ],
            area_acres=2.0,
            local_area_unit="guntha",
            state_code="KA",
            pump_discharge_lph=10000,
            current_hour_local=8,  # within KA morning 06:00-11:00 and outside midday 11-16
        )
        assert res.stage == "mid_season"
        assert res.kc == 1.15
        assert res.root_depth_m == 0.70
        assert res.taw_mm == 119.0
        assert res.raw_mm == 47.6
        assert res.depletion_today_mm == 44.6
        assert res.depletion_24h_dry_mm == 50.35
        assert res.decision == "IRRIGATE_NOW"
        assert res.confidence == "high"
        assert res.soil_moisture_is_proxy is False
        assert res.gross_irrigation_mm == 49.56
        assert res.liters_per_acre == 200562.38
        assert res.total_liters == 401124.76
        assert res.pump_hours == 40.11
        assert res.liters_per_local_unit == 5014.06  # 1 guntha = 0.025 acre

    def test_midday_heat_defers_to_irrigate_later(self):
        res = compute_water_balance(
            crop_id="tomato",
            sowing_date="2026-09-01",
            today="2026-11-15",
            irrigation_type="drip",
            texture_class="clay_loam",
            last_irrigated_at="2026-11-10",
            daily_history=self._base_history(),
            forecast_48h=[
                {"date": "2026-11-16", "et0_mm": 5.0, "rain_mm": 0.0, "rain_prob_pct": 0.0},
                {"date": "2026-11-17", "et0_mm": 5.0, "rain_mm": 0.0, "rain_prob_pct": 0.0},
            ],
            state_code="KA",
            current_hour_local=13,  # midday heat 11:00-16:00
        )
        assert res.decision == "IRRIGATE_LATER"
        assert "MIDDAY_HEAT_EVAPORATION_LOSS" in res.warnings
        assert res.recommended_window == "17:00-21:00"

    def test_qualifying_70pct_rain_skips_irrigation(self):
        # 20mm @ 70% = 14mm effective -> D_24h_wet = 50.35 - 14.0 = 36.35; D_48h_wet = 42.10 < 47.6 -> SKIP_RAIN
        res = compute_water_balance(
            crop_id="tomato",
            sowing_date="2026-09-01",
            today="2026-11-15",
            irrigation_type="drip",
            texture_class="clay_loam",
            last_irrigated_at="2026-11-10",
            daily_history=self._base_history(),
            forecast_48h=[
                {"date": "2026-11-16", "et0_mm": 5.0, "rain_mm": 20.0, "rain_prob_pct": 70.0},
                {"date": "2026-11-17", "et0_mm": 5.0, "rain_mm": 0.0, "rain_prob_pct": 20.0},
            ],
            state_code="KA",
            current_hour_local=8,
        )
        assert res.depletion_24h_with_rain_mm == 36.35
        assert res.depletion_48h_with_rain_mm == 42.1
        assert res.decision == "SKIP_RAIN"
        assert res.gross_irrigation_mm == 0.0
        assert res.total_liters == 0.0

    def test_rainfed_guard_returns_not_applicable(self):
        res = compute_water_balance(
            crop_id="bajra",
            sowing_date="2026-07-01",
            today="2026-07-25",
            irrigation_type="rainfed",
            texture_class="sandy_loam",
            forecast_48h=[{"date": "2026-07-26", "et0_mm": 5.5, "rain_mm": 0.0, "rain_prob_pct": 10.0}],
        )
        assert res.decision == "NOT_APPLICABLE_RAINFED"
        assert res.gross_irrigation_mm == 0.0
        assert res.liters_per_acre == 0.0
        assert res.pump_hours is None
        assert "RAINFED_MOISTURE_DEFICIT_DRY_SPELL_RISK" in res.warnings

    def test_unknown_last_irrigated_uses_blended_soil_moisture_proxy(self):
        # tomato mid-season Zr=0.70, clay_loam FC=0.36
        # theta_blend = (0.27*0.22 + 0.43*0.28)/0.70; D = (0.36*0.70 - 0.1798)*1000 = 72.20 mm
        res = compute_water_balance(
            crop_id="tomato",
            sowing_date="2026-09-01",
            today="2026-11-15",
            irrigation_type="drip",
            texture_class="clay_loam",
            last_irrigated_at=None,
            soil_moisture_9_27cm=0.22,
            soil_moisture_27_81cm=0.28,
            forecast_48h=[
                {"date": "2026-11-16", "et0_mm": 5.0, "rain_mm": 0.0, "rain_prob_pct": 0.0},
                {"date": "2026-11-17", "et0_mm": 5.0, "rain_mm": 0.0, "rain_prob_pct": 0.0},
            ],
            pump_discharge_lph=None,
            current_hour_local=8,
        )
        assert res.confidence == "low"
        assert res.soil_moisture_is_proxy is True
        assert "LAST_IRRIGATED_UNKNOWN_USING_REGIONAL_PROXY" in res.warnings
        assert res.depletion_today_mm == 72.2
        assert res.pump_hours is None  # no pump discharge configured


class TestPaddyAwd:
    """Dedicated Paddy AWD + Punjab PPSW Act tests."""

    def test_punjab_ppsw_warns_before_zone_date(self):
        # PB_LDH is Zone 2 (transplant_earliest = June 5); transplanting May 25 triggers PPSW warning
        res = compute_paddy_awd(
            establishment_method="transplanted",
            sowing_or_transplant_date="2026-05-25",
            today="2026-06-20",
            standing_water_observed=False,
            days_since_last_irrigation=4,
            state_code="PB",
            district_code="PB_LDH",
        )
        assert res.ppsw_compliant is False
        assert "PUNJAB_PPSW_ACT_EARLY_TRANSPLANT" in res.warnings
        assert res.stage == "vegetative_awd"
        assert res.decision == "IRRIGATE_NOW"
        assert res.target_depth_cm == 5.0

    def test_vegetative_awd_missing_standing_water_prompts_slot(self):
        res = compute_paddy_awd(
            establishment_method="transplanted",
            sowing_or_transplant_date="2026-06-10",
            today="2026-07-05",
            standing_water_observed=None,
            state_code="PB",
            district_code="PB_LDH",
        )
        assert res.ppsw_compliant is True
        assert res.stage == "vegetative_awd"
        assert res.missing_slot == "standing_water_observed"
        assert res.slot_prompt == "Is water standing in the field right now?"

    def test_flowering_requires_continuous_water(self):
        res = compute_paddy_awd(
            establishment_method="transplanted",
            sowing_or_transplant_date="2026-06-10",
            today="2026-08-25",  # day 76 -> flowering_critical
            standing_water_observed=False,
            state_code="PB",
            district_code="PB_LDH",
        )
        assert res.stage == "flowering_critical"
        assert res.decision == "IRRIGATE_NOW"
        assert res.target_depth_cm == 5.0

    def test_preharvest_drain_transplanted_14d_vs_dsr_10d(self):
        # 150-day total cycle: day 137 => 13 days left
        # Transplanted (14d cutoff) -> STOP_PREHARVEST_DRAIN
        res_tp = compute_paddy_awd(
            establishment_method="transplanted",
            sowing_or_transplant_date="2026-06-10",
            today="2026-10-25",  # 137 days elapsed, 13 days to harvest <= 14
            standing_water_observed=False,
            maturity_days=150,
            state_code="PB",
            district_code="PB_LDH",
        )
        assert res_tp.decision == "STOP_PREHARVEST_DRAIN"
        assert res_tp.preharvest_drain_days == 14

        # DSR at 13 days left (> 10d cutoff) does NOT stop yet, whereas at 9 days left it DOES
        res_dsr_before = compute_paddy_awd(
            establishment_method="dsr",
            sowing_or_transplant_date="2026-06-10",
            today="2026-10-25",  # 13 days left > 10d cutoff
            standing_water_observed=False,
            maturity_days=150,
            state_code="PB",
            district_code="PB_LDH",
        )
        assert res_dsr_before.decision == "IRRIGATE_NOW"
        assert res_dsr_before.preharvest_drain_days == 10

        res_dsr_drain = compute_paddy_awd(
            establishment_method="dsr",
            sowing_or_transplant_date="2026-06-10",
            today="2026-10-29",  # 9 days left <= 10d cutoff
            standing_water_observed=False,
            maturity_days=150,
            state_code="PB",
            district_code="PB_LDH",
        )
        assert res_dsr_drain.decision == "STOP_PREHARVEST_DRAIN"


class TestSprayWindowSeasonalRisksAndNpk:
    """Spray window thresholds, seasonal hazard detectors, and regional NPK tests."""

    def test_spray_window_safe_vs_all_block_thresholds(self):
        safe = evaluate_spray_window(wind_kmh=8.0, temp_c=26.0, rain_prob_6h_pct=15.0)
        assert safe.spray_safe is True
        assert safe.decision == "SPRAY_SAFE"
        assert safe.escalation == "KVK_FOR_PRODUCT_AND_DOSE"

        calm_inv = evaluate_spray_window(wind_kmh=2.0, temp_c=24.0, rain_prob_6h_pct=10.0)
        assert calm_inv.spray_safe is False
        assert "WIND_TOO_LOW_THERMAL_INVERSION" in calm_inv.block_reasons
        assert calm_inv.escalation == "KVK_FOR_PRODUCT_AND_DOSE"

        high_wind = evaluate_spray_window(wind_kmh=18.0, temp_c=26.0, rain_prob_6h_pct=10.0)
        assert high_wind.spray_safe is False
        assert "WIND_TOO_HIGH_DRIFT" in high_wind.block_reasons

        hot = evaluate_spray_window(wind_kmh=8.0, temp_c=37.0, rain_prob_6h_pct=10.0)
        assert hot.spray_safe is False
        assert "TEMP_TOO_HIGH_EVAPORATION" in hot.block_reasons

        rainy = evaluate_spray_window(wind_kmh=8.0, temp_c=26.0, rain_prob_6h_pct=45.0)
        assert rainy.spray_safe is False
        assert "RAIN_RISK_WITHIN_6H" in rainy.block_reasons

    def test_seasonal_risks_wheat_heat_frost_and_late_blight(self):
        heat = evaluate_seasonal_risks(
            crop_id="wheat",
            stage="mid_season",
            daily_forecast=[{"temp_max_c": 36.2, "temp_min_c": 18.0}],
        )
        assert heat.has_high_risk is True
        assert any(a.risk_code == "TERMINAL_HEAT_RISK" for a in heat.alerts)

        frost = evaluate_seasonal_risks(
            crop_id="mustard",
            stage="development",
            daily_forecast=[{"temp_max_c": 17.0, "temp_min_c": 3.0}],
        )
        assert any(a.risk_code == "FROST_FOG_RISK" for a in frost.alerts)

        blight_hours = [{"temp_c": 16.5, "humidity_pct": 90.0} for _ in range(24)]
        blight = evaluate_seasonal_risks(crop_id="potato", hourly_forecast=blight_hours)
        assert any(a.risk_code == "LATE_BLIGHT_WEATHER_WINDOW" for a in blight.alerts)

    def test_npk_advisor_verified_indicative_and_stale_shc(self):
        # Verified district (PB_LDH) + verified crop (wheat) -> is_indicative=False
        # Low N (210 <= 280), Low P (22 <= 25), Medium K (108.1 <= 265 <= 280)
        rec = recommend_npk(
            state_code="PB",
            district_code="PB_LDH",
            crop_id="wheat",
            area_acres=2.47105,  # exactly 1.0000 hectare
        )
        assert rec.n_class == "low"
        assert rec.p_class == "low"
        assert rec.k_class == "medium"
        assert rec.n_kg_ha == 155.0
        assert rec.p_kg_ha == 75.0
        assert rec.k_kg_ha == 30.0
        assert rec.total_n_kg == 155.0
        assert rec.total_p_kg == 75.0
        assert rec.total_k_kg == 30.0
        assert rec.is_indicative is False

        # Unverified district + >730-day stale plot soil test -> is_indicative + SOIL_TEST_STALE_OVER_2_YEARS
        stale = recommend_npk(
            state_code="PB",
            district_code="PB_AMR",
            crop_id="gram",
            soil_profile={
                "n_kg_ha": 200.0,
                "p_kg_ha": 20.0,
                "k_kg_ha": 180.0,
                "oc_pct": 0.45,
                "ph": 7.6,
                "ec_ds_m": 0.4,
                "updated_at": "2024-01-01",
                "verified": False,
            },
            today="2026-11-26",
        )
        assert stale.is_indicative is True
        assert stale.soil_profile_is_stale is True
        assert "SOIL_TEST_STALE_OVER_2_YEARS" in stale.warnings
        assert "INDICATIVE_REGIONAL_RECOMMENDATION" in stale.warnings
