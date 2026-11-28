"""
water_balance.py — Deterministic Daily Soil-Water Balance for Upland Crops (Phase 2.5B).

Implements FAO-56 root-zone depletion tracking with:
  - Immediate rainfed guard (NOT_APPLICABLE_RAINFED)
  - Piecewise-linear Kc(d) and linearly interpolated root depth Zr(d)
  - TAW / RAW from texture_class (FC, WP) & crop MAD fraction
  - High-confidence historical depletion reconstruction when last_irrigated_at is known
  - Low-confidence volumetric soil moisture proxy fallback ONLY when last_irrigated_at is unknown
  - 48h decision horizon where only forecast rain prob >= 50% and >= 5.0mm suppresses irrigation
  - Gross pump volume conversion via Decimal app.units helpers
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.agronomy._helpers import (
    check_irrigation_window,
    compute_crop_stage_kc_root,
    get_crop_agronomy,
    load_agronomy_constants,
    normalize_texture_class,
    parse_date,
)
from app.units import AmbiguousUnitError, area_to_acres, liters_to_pump_hours, mm_to_liters_per_acre


@dataclass(frozen=True)
class WaterBalanceResult:
    """Deterministic daily water-balance output."""

    crop_id: str
    decision: str
    stage: str
    days_after_sowing: int
    kc: float
    root_depth_m: float
    texture_class: str
    taw_mm: float
    raw_mm: float
    depletion_today_mm: float
    depletion_24h_dry_mm: float
    depletion_48h_dry_mm: float
    depletion_24h_with_rain_mm: float
    depletion_48h_with_rain_mm: float
    target_depletion_mm: float
    gross_irrigation_mm: float
    irrigation_efficiency: float
    liters_per_acre: float
    total_liters: float
    liters_per_local_unit: float | None
    local_area_unit: str | None
    pump_hours: float | None
    recommended_window: str | None
    confidence: str
    soil_moisture_is_proxy: bool
    warnings: list[str] = field(default_factory=list)


def _blend_soil_moisture(
    root_depth_m: float,
    sm_9_27: float | None,
    sm_27_81: float | None,
) -> float:
    """
    Blend Open-Meteo volumetric soil moisture layers for the active root depth Zr:
      - Shallow roots (Zr <= 0.35 m) or single layer -> 9-27 cm layer
      - Deeper roots (Zr > 0.35 m) -> depth-weighted blend of 9-27 cm (top 0.27 m)
        and 27-81 cm (remaining Zr - 0.27 m)
    """
    if sm_9_27 is None and sm_27_81 is None:
        return 0.20
    if sm_9_27 is None:
        return float(sm_27_81)  # type: ignore[arg-type]
    if root_depth_m <= 0.35 or sm_27_81 is None:
        return float(sm_9_27)

    top_weight = 0.27 / root_depth_m
    deep_weight = max(0.0, root_depth_m - 0.27) / root_depth_m
    return (top_weight * float(sm_9_27)) + (deep_weight * float(sm_27_81))


def compute_water_balance(
    *,
    crop_id: str,
    sowing_date: date | str,
    irrigation_type: str,
    texture_class: str,
    daily_history: list[dict[str, Any]] | None = None,
    forecast_48h: list[dict[str, Any]] | None = None,
    last_irrigated_at: date | str | None = None,
    irrigation_events: list[dict[str, Any]] | None = None,
    soil_moisture_9_27cm: float | None = None,
    soil_moisture_27_81cm: float | None = None,
    today: date | str | None = None,
    area_acres: float | Decimal = 1.0,
    local_area_unit: str | None = None,
    state_code: str = "KA",
    pump_discharge_lph: float | Decimal | None = None,
    current_hour_local: int | None = None,
    electricity_windows: list[dict[str, Any]] | None = None,
) -> WaterBalanceResult:
    """
    Compute upland crop root-zone depletion and 48-hour irrigation recommendation.
    """
    constants = load_agronomy_constants()
    agro = get_crop_agronomy(crop_id)
    today_dt = parse_date(today) if today is not None else date.today()
    sowing_dt = parse_date(sowing_date)
    das = max(0, (today_dt - sowing_dt).days)

    stage, kc_today, zr_today = compute_crop_stage_kc_root(crop_id, das)
    norm_texture = normalize_texture_class(texture_class)
    hydraulic = constants["soil_hydraulic_properties"][norm_texture]
    fc = float(hydraulic["fc_m3_m3"])
    wp = float(hydraulic["wp_m3_m3"])
    mad = float(agro["mad_fraction"])
    p_thresh = float(agro.get("effective_rain_threshold_mm", 5.0))

    taw_today = round((fc - wp) * 1000.0 * zr_today, 4)
    raw_today = round(taw_today * mad, 4)

    irrig_mode = irrigation_type.strip().lower()
    fcst_list = list(forecast_48h or [])

    # ── Guard 1: Rainfed plots never trigger pump volume computation ──
    if irrig_mode == "rainfed":
        fcst_rain_48h = sum(
            float(d.get("rain_mm") or 0.0)
            for d in fcst_list[:2]
            if float(d.get("rain_prob_pct") or 0.0) >= 50.0
        )
        warnings = ["RAINFED_MOISTURE_DEFICIT_DRY_SPELL_RISK"] if fcst_rain_48h < 5.0 else ["RAINFED_MONITOR_RAINFALL"]
        return WaterBalanceResult(
            crop_id=crop_id,
            decision="NOT_APPLICABLE_RAINFED",
            stage=stage,
            days_after_sowing=das,
            kc=kc_today,
            root_depth_m=zr_today,
            texture_class=norm_texture,
            taw_mm=round(taw_today, 2),
            raw_mm=round(raw_today, 2),
            depletion_today_mm=0.0,
            depletion_24h_dry_mm=0.0,
            depletion_48h_dry_mm=0.0,
            depletion_24h_with_rain_mm=0.0,
            depletion_48h_with_rain_mm=0.0,
            target_depletion_mm=0.0,
            gross_irrigation_mm=0.0,
            irrigation_efficiency=0.0,
            liters_per_acre=0.0,
            total_liters=0.0,
            liters_per_local_unit=None,
            local_area_unit=local_area_unit,
            pump_hours=None,
            recommended_window=None,
            confidence="high",
            soil_moisture_is_proxy=False,
            warnings=warnings,
        )

    eff_map = constants["irrigation_efficiency"]
    if irrig_mode not in eff_map:
        raise ValueError(f"Unsupported irrigation_type '{irrigation_type}'. Expected one of {list(eff_map.keys()) + ['rainfed']}")
    efficiency = float(eff_map[irrig_mode])

    warnings: list[str] = []

    # Map recorded irrigation events by date
    event_mm_by_date: dict[date, float] = {}
    for ev in irrigation_events or []:
        ev_raw_date = ev.get("date") or ev.get("irrigated_at")
        if ev_raw_date:
            ev_dt = parse_date(ev_raw_date)
            event_mm_by_date[ev_dt] = event_mm_by_date.get(ev_dt, 0.0) + float(
                ev.get("net_mm") or ev.get("irrigation_mm") or 0.0
            )

    # ── Depletion State Reconstruction ──
    if last_irrigated_at is not None:
        reset_dt = max(sowing_dt, parse_date(last_irrigated_at))
        confidence = "high"
        soil_moisture_is_proxy = False
        depletion = 0.0

        if reset_dt < today_dt:
            hist_by_date: dict[date, dict[str, Any]] = {}
            for row in daily_history or []:
                row_dt = parse_date(row["date"])
                hist_by_date[row_dt] = row

            sorted_hist_dates = sorted(d for d in hist_by_date if reset_dt < d <= today_dt)
            if sorted_hist_dates and (sorted_hist_dates[0] - reset_dt).days > 1:
                avg_et0 = sum(float(hist_by_date[d].get("et0_mm", 4.0)) for d in sorted_hist_dates) / len(sorted_hist_dates)
                gap_cur = reset_dt + timedelta(days=1)
                confidence = "medium"
                warnings.append("IRRIGATION_GAP_BEYOND_LOOKBACK_EXTRAPOLATED")
                while gap_cur < sorted_hist_dates[0]:
                    gap_das = max(0, (gap_cur - sowing_dt).days)
                    _, g_kc, g_zr = compute_crop_stage_kc_root(crop_id, gap_das)
                    g_taw = (fc - wp) * 1000.0 * g_zr
                    g_etc = g_kc * avg_et0
                    depletion = max(0.0, min(g_taw, depletion + g_etc - event_mm_by_date.get(gap_cur, 0.0)))
                    gap_cur += timedelta(days=1)

            for step_dt in sorted_hist_dates:
                row = hist_by_date[step_dt]
                step_das = max(0, (step_dt - sowing_dt).days)
                _, step_kc, step_zr = compute_crop_stage_kc_root(crop_id, step_das)
                step_taw = (fc - wp) * 1000.0 * step_zr

                et0 = float(row.get("et0_mm") or 0.0)
                rain = float(row.get("rain_mm") or 0.0)
                irrig = float(row.get("irrigation_mm") or 0.0) + event_mm_by_date.get(step_dt, 0.0)

                etc = step_kc * et0
                p_eff = 0.0 if rain < p_thresh else min(rain, depletion + etc)
                depletion = max(0.0, min(step_taw, depletion + etc - p_eff - irrig))
    else:
        theta = _blend_soil_moisture(zr_today, soil_moisture_9_27cm, soil_moisture_27_81cm)
        depletion = max(0.0, min(fc - wp, fc - theta)) * 1000.0 * zr_today
        confidence = "low"
        soil_moisture_is_proxy = True
        warnings.append("LAST_IRRIGATED_UNKNOWN_USING_REGIONAL_PROXY")

    # ── 48-Hour Forward Projection ──
    default_et0 = 4.0
    if daily_history:
        default_et0 = float(daily_history[-1].get("et0_mm") or 4.0)

    def _forecast_day(idx: int, prev_dry: float, prev_wet: float) -> tuple[float, float, bool]:
        step_das = das + idx + 1
        _, f_kc, f_zr = compute_crop_stage_kc_root(crop_id, step_das)
        f_taw = (fc - wp) * 1000.0 * f_zr
        if idx < len(fcst_list):
            f_row = fcst_list[idx]
            f_et0 = float(f_row.get("et0_mm") if f_row.get("et0_mm") is not None else default_et0)
            f_rain = float(f_row.get("rain_mm") or 0.0)
            f_prob = float(f_row.get("rain_prob_pct") or 0.0)
        else:
            f_et0 = default_et0
            f_rain = 0.0
            f_prob = 0.0

        f_etc = f_kc * f_et0
        dry_next = min(f_taw, prev_dry + f_etc)

        qualifies = f_rain >= p_thresh and f_prob >= 50.0
        p_qual = (f_rain * (f_prob / 100.0)) if qualifies else 0.0
        p_fcst_eff = min(p_qual, prev_wet + f_etc)
        wet_next = max(0.0, min(f_taw, prev_wet + f_etc - p_fcst_eff))
        return dry_next, wet_next, qualifies

    d24_dry, d24_wet, q1 = _forecast_day(0, depletion, depletion)
    d48_dry, d48_wet, q2 = _forecast_day(1, d24_dry, d24_wet)
    has_qualifying_rain = q1 or q2

    # ── 4-Branch Decision Tree ──
    is_safe_now, recommended_window, defer_reason = check_irrigation_window(
        current_hour_local=current_hour_local,
        state_code=state_code,
        electricity_windows=electricity_windows,
    )

    if d24_dry >= raw_today:
        if has_qualifying_rain and d48_wet < raw_today:
            decision = "SKIP_RAIN"
            target_depletion = 0.0
            rec_window = None
        elif is_safe_now:
            decision = "IRRIGATE_NOW"
            target_depletion = depletion if depletion > 0.0 else d24_dry
            rec_window = recommended_window
        else:
            decision = "IRRIGATE_LATER"
            target_depletion = depletion if depletion > 0.0 else d24_dry
            rec_window = recommended_window
            if defer_reason:
                warnings.append(defer_reason)
    elif d48_dry >= raw_today:
        if has_qualifying_rain and d48_wet < raw_today:
            decision = "SKIP_RAIN"
            target_depletion = 0.0
            rec_window = None
        else:
            decision = "IRRIGATE_LATER"
            target_depletion = d24_dry
            # Prefer tomorrow's first safe window
            _, next_win, _ = check_irrigation_window(
                current_hour_local=22,
                state_code=state_code,
                electricity_windows=electricity_windows,
            )
            rec_window = next_win if "Tomorrow" in next_win else f"Tomorrow {next_win}"
    else:
        decision = "SKIP_MOIST_SOIL"
        target_depletion = 0.0
        rec_window = None

    # ── Gross Volume & Pump Hours Conversion (Decimal-safe) ──
    if target_depletion > 0.0:
        gross_mm_dec = (Decimal(str(target_depletion)) / Decimal(str(efficiency))).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        liters_acre_dec = mm_to_liters_per_acre(gross_mm_dec)
        total_liters_dec = (liters_acre_dec * Decimal(str(area_acres))).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        pump_hours_dec = liters_to_pump_hours(total_liters_dec, pump_discharge_lph)

        liters_local: float | None = None
        if local_area_unit:
            try:
                unit_in_acres = area_to_acres(1, local_area_unit, state_code=state_code)
                liters_local = float(
                    (liters_acre_dec * unit_in_acres).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                )
            except (AmbiguousUnitError, ValueError):
                liters_local = None

        gross_mm_out = float(gross_mm_dec)
        liters_acre_out = float(liters_acre_dec)
        total_liters_out = float(total_liters_dec)
        pump_hours_out = float(pump_hours_dec) if pump_hours_dec is not None else None
    else:
        gross_mm_out = 0.0
        liters_acre_out = 0.0
        total_liters_out = 0.0
        liters_local = None
        pump_hours_out = None

    return WaterBalanceResult(
        crop_id=crop_id,
        decision=decision,
        stage=stage,
        days_after_sowing=das,
        kc=round(kc_today, 4),
        root_depth_m=round(zr_today, 4),
        texture_class=norm_texture,
        taw_mm=round(taw_today, 2),
        raw_mm=round(raw_today, 2),
        depletion_today_mm=round(depletion, 2),
        depletion_24h_dry_mm=round(d24_dry, 2),
        depletion_48h_dry_mm=round(d48_dry, 2),
        depletion_24h_with_rain_mm=round(d24_wet, 2),
        depletion_48h_with_rain_mm=round(d48_wet, 2),
        target_depletion_mm=round(target_depletion, 2),
        gross_irrigation_mm=gross_mm_out,
        irrigation_efficiency=efficiency,
        liters_per_acre=liters_acre_out,
        total_liters=total_liters_out,
        liters_per_local_unit=liters_local,
        local_area_unit=local_area_unit,
        pump_hours=pump_hours_out,
        recommended_window=rec_window,
        confidence=confidence,
        soil_moisture_is_proxy=soil_moisture_is_proxy,
        warnings=warnings,
    )
