"""
seasonal_risks.py — Deterministic Crop-Stage Weather Hazard Alerts (Phase 2.5B).

Covers:
  - Wheat terminal heat (>= 35C during grain filling / mid-to-late season)
  - Frost / fog risk (<= 4C across sensitive Rabi/horticultural crops)
  - Potato / Tomato late-blight conducive window (10-22C + RH >= 85% for 24h+)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.agronomy._helpers import get_crop_agronomy


@dataclass(frozen=True)
class SeasonalRiskAlert:
    risk_code: str
    severity: str  # "low" | "moderate" | "high"
    advisory_note: str
    escalation: str | None = None


@dataclass(frozen=True)
class SeasonalRiskReport:
    crop_id: str
    stage: str | None
    alerts: list[SeasonalRiskAlert] = field(default_factory=list)
    has_high_risk: bool = False


def evaluate_seasonal_risks(
    *,
    crop_id: str,
    stage: str | None = None,
    daily_forecast: list[dict[str, Any]] | None = None,
    hourly_forecast: list[dict[str, Any]] | None = None,
) -> SeasonalRiskReport:
    """
    Evaluate deterministic seasonal weather hazards for a crop and growth stage.
    """
    crop_key = crop_id.strip().lower()
    agro = get_crop_agronomy(crop_key)
    known_risks = set(agro.get("seasonal_risks") or [])

    days = list(daily_forecast or [])
    hours = list(hourly_forecast or [])
    alerts: list[SeasonalRiskAlert] = []

    max_temps = [float(d.get("temp_max_c") or 0.0) for d in days if d.get("temp_max_c") is not None]
    min_temps = [float(d.get("temp_min_c") or 99.0) for d in days if d.get("temp_min_c") is not None]
    if hours:
        h_temps = [float(h.get("temp_c", h.get("temperature_2m", 25.0))) for h in hours]
        if h_temps:
            max_temps.append(max(h_temps))
            min_temps.append(min(h_temps))

    # ── 1. Wheat Terminal Heat (>= 35C during grain filling) ──
    grain_fill_stages = {"mid_season", "late_season", "grain_filling", "flowering"}
    if crop_key == "wheat" and (stage is None or stage in grain_fill_stages):
        if any(t >= 35.0 for t in max_temps):
            alerts.append(
                SeasonalRiskAlert(
                    risk_code="TERMINAL_HEAT_RISK",
                    severity="high",
                    advisory_note="Forecast >= 35C during wheat grain filling; consider light irrigation for canopy cooling if soil permits.",
                    escalation=None,
                )
            )

    # ── 2. Frost / Fog Risk (<= 4C) ──
    if any(t <= 4.0 for t in min_temps) and (
        "frost_fog_vegetative" in known_risks
        or crop_key in ("wheat", "mustard", "potato", "gram", "tomato")
    ):
        alerts.append(
            SeasonalRiskAlert(
                risk_code="FROST_FOG_RISK",
                severity="high",
                advisory_note="Minimum temperature <= 4C forecast; light evening irrigation or field bund smoke/mulch protects sensitive foliage from frost.",
                escalation=None,
            )
        )

    # ── 3. Potato / Tomato Late-Blight Cool-Humid Window (10-22C & RH >= 85% for 24h+) ──
    if crop_key in ("potato", "tomato") or "late_blight_cool_humid" in known_risks:
        blight_detected = False
        if hours:
            consec = 0
            for h in hours:
                t = float(h.get("temp_c", h.get("temperature_2m", 99.0)))
                rh = float(h.get("humidity_pct", h.get("relative_humidity_2m", 0.0)))
                if 10.0 <= t <= 22.0 and rh >= 85.0:
                    consec += 1
                    if consec >= 24:
                        blight_detected = True
                        break
                else:
                    consec = 0
        elif days:
            # Fallback if only daily forecast provided: at least 1 full day (24h) within 10-22C mean/band & RH >= 85%
            for d in days:
                t_min = float(d.get("temp_min_c", 99.0))
                t_max = float(d.get("temp_max_c", 99.0))
                rh = float(d.get("humidity_pct", 0.0))
                if 10.0 <= t_min and t_max <= 22.0 and rh >= 85.0:
                    blight_detected = True
                    break

        if blight_detected:
            alerts.append(
                SeasonalRiskAlert(
                    risk_code="LATE_BLIGHT_WEATHER_WINDOW",
                    severity="high",
                    advisory_note="Cool humid spell (10-22C, RH >= 85% for 24h+) favors late blight; inspect lower foliage and consult KVK before preventive spray.",
                    escalation="KVK_FOR_PRODUCT_AND_DOSE",
                )
            )

    return SeasonalRiskReport(
        crop_id=crop_key,
        stage=stage,
        alerts=alerts,
        has_high_risk=any(a.severity == "high" for a in alerts),
    )
