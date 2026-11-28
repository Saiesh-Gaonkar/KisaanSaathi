"""
paddy_awd.py — Dedicated Paddy Alternate Wetting & Drying (AWD) Scheduler (Phase 2.5B).

Implements ICAR-IIRR / PAU Package of Practices paddy scheduling:
  - Establishment (0-15 DAT/DSR): shallow saturated 2 cm
  - Vegetative AWD: dry-down aeration cycle up to safe 15 cm perched depth threshold,
    irrigating to 5 cm only when surface water has disappeared & dry-down elapsed
    (skipping on qualifying >= 50% forecast rain)
  - Flowering / Panicle Initiation: continuous 2-5 cm ponded water (IRRIGATE_NOW if dry)
  - Pre-harvest drain cutoff: 14 days before maturity for transplanted, 10 days for DSR
  - Punjab Preservation of Sub-Soil Water (PPSW) Act date compliance check
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from app.agronomy._helpers import load_agronomy_constants, load_crop_catalog, parse_date
from app.region_loader import get_ppsw_dates
from app.units import liters_to_pump_hours, mm_to_liters_per_acre


@dataclass(frozen=True)
class PaddyAwdResult:
    decision: str | None
    stage: str
    establishment_method: Literal["transplanted", "dsr"]
    days_since_establishment: int
    days_to_harvest: int
    preharvest_drain_days: int
    target_depth_cm: float
    gross_irrigation_mm: float
    liters_per_acre: float
    total_liters: float
    pump_hours: float | None
    missing_slot: str | None = None
    slot_prompt: str | None = None
    ppsw_compliant: bool | None = None
    ppsw_earliest_date: str | None = None
    warnings: list[str] = field(default_factory=list)


def _check_punjab_ppsw(
    est_date: date,
    establishment_method: str,
    district_code: str,
) -> tuple[bool | None, str | None, list[str]]:
    """Verify Punjab PPSW Act statutory transplanting window from data/regions/PB/config.json."""
    ppsw = get_ppsw_dates("PB")
    if not ppsw:
        return None, None, []

    zones = ppsw.get("zones") or {}
    matched_earliest: str | None = None
    for zone_cfg in zones.values():
        districts = zone_cfg.get("districts") or []
        if district_code in districts:
            matched_earliest = str(zone_cfg["transplant_earliest"])
            break
    if matched_earliest is None:
        for zone_cfg in zones.values():
            if "DEFAULT" in (zone_cfg.get("districts") or []):
                matched_earliest = str(zone_cfg["transplant_earliest"])
                break

    if not matched_earliest:
        return None, None, []

    earliest_dt = parse_date(matched_earliest)
    # Normalize year comparison so statutory month/day check holds across kharif seasons
    earliest_this_year = date(est_date.year, earliest_dt.month, earliest_dt.day)

    warnings: list[str] = []
    if establishment_method == "transplanted" and date(est_date.year, 3, 1) <= est_date < earliest_this_year:
        warnings.append("PUNJAB_PPSW_ACT_EARLY_TRANSPLANT")
        return False, earliest_this_year.isoformat(), warnings

    return True, earliest_this_year.isoformat(), warnings


def compute_paddy_awd(
    *,
    establishment_method: Literal["transplanted", "dsr"],
    sowing_or_transplant_date: date | str,
    standing_water_observed: bool | None,
    days_since_last_irrigation: int | None = None,
    forecast_rain_48h: list[dict[str, Any]] | None = None,
    state_code: str = "PB",
    district_code: str = "PB_LDH",
    today: date | str | None = None,
    maturity_days: int | None = None,
    area_acres: float | Decimal = 1.0,
    pump_discharge_lph: float | Decimal | None = None,
    irrigation_type: str = "flood",
    awd_drydown_days: int = 3,
) -> PaddyAwdResult:
    """
    Deterministic paddy AWD irrigation decision.
    """
    constants = load_agronomy_constants()
    awd_cfg = constants["paddy_awd"]
    paddy_agro = load_crop_catalog()["paddy"]["agronomy"]

    today_dt = parse_date(today) if today is not None else date.today()
    est_dt = parse_date(sowing_or_transplant_date)
    days_elapsed = max(0, (today_dt - est_dt).days)

    total_days = int(
        maturity_days
        if maturity_days is not None
        else sum(int(v) for v in paddy_agro["stage_days"].values())
    )
    drain_days = (
        int(awd_cfg["dsr_preharvest_drain_days"])
        if establishment_method == "dsr"
        else int(awd_cfg["transplanted_preharvest_drain_days"])
    )
    days_to_harvest = max(0, total_days - days_elapsed)

    warnings: list[str] = []
    ppsw_compliant: bool | None = None
    ppsw_earliest: str | None = None
    if state_code.strip().upper() == "PB":
        ppsw_compliant, ppsw_earliest, ppsw_warns = _check_punjab_ppsw(
            est_dt, establishment_method, district_code
        )
        warnings.extend(ppsw_warns)

    def _compute_volumes(depth_cm: float) -> tuple[float, float, float, float | None]:
        if depth_cm <= 0.0:
            return 0.0, 0.0, 0.0, None
        eff = float(constants["irrigation_efficiency"].get(irrigation_type, 0.55))
        net_mm = Decimal(str(depth_cm * 10.0))
        gross_mm = (net_mm / Decimal(str(eff))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        lpa = mm_to_liters_per_acre(gross_mm)
        total_l = (lpa * Decimal(str(area_acres))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        pump_h = liters_to_pump_hours(total_l, pump_discharge_lph)
        return float(gross_mm), float(lpa), float(total_l), (float(pump_h) if pump_h is not None else None)

    # ── 1. Pre-Harvest Drain Cutoff ──
    if days_to_harvest <= drain_days:
        return PaddyAwdResult(
            decision="STOP_PREHARVEST_DRAIN",
            stage="preharvest_drain",
            establishment_method=establishment_method,
            days_since_establishment=days_elapsed,
            days_to_harvest=days_to_harvest,
            preharvest_drain_days=drain_days,
            target_depth_cm=0.0,
            gross_irrigation_mm=0.0,
            liters_per_acre=0.0,
            total_liters=0.0,
            pump_hours=None,
            ppsw_compliant=ppsw_compliant,
            ppsw_earliest_date=ppsw_earliest,
            warnings=warnings,
        )

    est_days = int(awd_cfg.get("establishment_saturation_days", 15))
    flowering_start = int(paddy_agro["stage_days"]["initial"]) + int(paddy_agro["stage_days"]["development"])

    fcst_list = list(forecast_rain_48h or [])
    qualifying_rain_mm = sum(
        float(d.get("rain_mm") or 0.0) * (float(d.get("rain_prob_pct") or 0.0) / 100.0)
        for d in fcst_list[:2]
        if float(d.get("rain_mm") or 0.0) >= 5.0 and float(d.get("rain_prob_pct") or 0.0) >= 50.0
    )

    # Determine agronomic paddy stage
    if days_elapsed <= est_days:
        stage = "establishment"
    elif days_elapsed < flowering_start:
        stage = "vegetative_awd"
    else:
        stage = "flowering_critical"

    # ── 2. Missing Standing Water Slot Check ──
    if standing_water_observed is None:
        return PaddyAwdResult(
            decision="NEEDS_INPUT",
            stage=stage,
            establishment_method=establishment_method,
            days_since_establishment=days_elapsed,
            days_to_harvest=days_to_harvest,
            preharvest_drain_days=drain_days,
            target_depth_cm=0.0,
            gross_irrigation_mm=0.0,
            liters_per_acre=0.0,
            total_liters=0.0,
            pump_hours=None,
            missing_slot="standing_water_observed",
            slot_prompt="Is water standing in the field right now?",
            ppsw_compliant=ppsw_compliant,
            ppsw_earliest_date=ppsw_earliest,
            warnings=warnings,
        )

    # ── 3. Stage-Specific AWD Rules ──
    if stage == "flowering_critical":
        if not standing_water_observed:
            target_cm = float(awd_cfg["flowering_ponded_target_cm"][1])  # maintain 2-5 cm ponded water
            g_mm, lpa, tot_l, p_h = _compute_volumes(target_cm)
            return PaddyAwdResult(
                decision="IRRIGATE_NOW",
                stage=stage,
                establishment_method=establishment_method,
                days_since_establishment=days_elapsed,
                days_to_harvest=days_to_harvest,
                preharvest_drain_days=drain_days,
                target_depth_cm=target_cm,
                gross_irrigation_mm=g_mm,
                liters_per_acre=lpa,
                total_liters=tot_l,
                pump_hours=p_h,
                ppsw_compliant=ppsw_compliant,
                ppsw_earliest_date=ppsw_earliest,
                warnings=warnings,
            )
        return PaddyAwdResult(
            decision="SKIP_MOIST_SOIL",
            stage=stage,
            establishment_method=establishment_method,
            days_since_establishment=days_elapsed,
            days_to_harvest=days_to_harvest,
            preharvest_drain_days=drain_days,
            target_depth_cm=0.0,
            gross_irrigation_mm=0.0,
            liters_per_acre=0.0,
            total_liters=0.0,
            pump_hours=None,
            ppsw_compliant=ppsw_compliant,
            ppsw_earliest_date=ppsw_earliest,
            warnings=warnings,
        )

    if stage == "establishment":
        if standing_water_observed:
            decision = "SKIP_MOIST_SOIL"
            target_cm = 0.0
        elif qualifying_rain_mm >= 10.0:
            decision = "SKIP_RAIN"
            target_cm = 0.0
        else:
            decision = "IRRIGATE_NOW"
            target_cm = float(awd_cfg.get("establishment_ponded_cm", 2.0))
        g_mm, lpa, tot_l, p_h = _compute_volumes(target_cm)
        return PaddyAwdResult(
            decision=decision,
            stage=stage,
            establishment_method=establishment_method,
            days_since_establishment=days_elapsed,
            days_to_harvest=days_to_harvest,
            preharvest_drain_days=drain_days,
            target_depth_cm=target_cm,
            gross_irrigation_mm=g_mm,
            liters_per_acre=lpa,
            total_liters=tot_l,
            pump_hours=p_h,
            ppsw_compliant=ppsw_compliant,
            ppsw_earliest_date=ppsw_earliest,
            warnings=warnings,
        )

    # vegetative_awd
    if standing_water_observed:
        decision = "SKIP_MOIST_SOIL"
        target_cm = 0.0
    elif qualifying_rain_mm >= 10.0:
        decision = "SKIP_RAIN"
        target_cm = 0.0
    elif days_since_last_irrigation is not None and days_since_last_irrigation < awd_drydown_days:
        decision = "SKIP_MOIST_SOIL"
        target_cm = 0.0
    else:
        decision = "IRRIGATE_NOW"
        target_cm = float(awd_cfg.get("awd_irrigate_to_cm", 5.0))

    g_mm, lpa, tot_l, p_h = _compute_volumes(target_cm)
    return PaddyAwdResult(
        decision=decision,
        stage=stage,
        establishment_method=establishment_method,
        days_since_establishment=days_elapsed,
        days_to_harvest=days_to_harvest,
        preharvest_drain_days=drain_days,
        target_depth_cm=target_cm,
        gross_irrigation_mm=g_mm,
        liters_per_acre=lpa,
        total_liters=tot_l,
        pump_hours=p_h,
        ppsw_compliant=ppsw_compliant,
        ppsw_earliest_date=ppsw_earliest,
        warnings=warnings,
    )
