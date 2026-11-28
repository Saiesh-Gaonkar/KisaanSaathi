"""
spray_window.py — Weather-Only Spray Safety Evaluator (Phase 2.5B).

Blocks foliar spray when wind speed creates drift/inversion hazards,
temperature exceeds phytotoxicity threshold, or rain risk occurs within 6 hours.
Always sets escalation='KVK_FOR_PRODUCT_AND_DOSE' — never recommends pesticides or dosages.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.agronomy._helpers import load_agronomy_constants


@dataclass(frozen=True)
class SprayWindowResult:
    decision: str  # "SPRAY_SAFE" | "SPRAY_BLOCKED"
    spray_safe: bool
    block_reasons: list[str]
    wind_kmh: float
    temp_c: float
    max_rain_prob_next_6h_pct: float
    recommended_window: str | None = None
    escalation: str = "KVK_FOR_PRODUCT_AND_DOSE"
    warnings: list[str] = field(default_factory=list)


def _check_conditions(
    wind_kmh: float,
    temp_c: float,
    max_rain_prob_6h: float,
    cfg: dict[str, Any],
) -> list[str]:
    reasons: list[str] = []
    if wind_kmh > float(cfg["max_wind_kmh"]):
        reasons.append("WIND_TOO_HIGH_DRIFT")
    if wind_kmh < float(cfg["min_wind_kmh"]):
        reasons.append("WIND_TOO_LOW_THERMAL_INVERSION")
    if temp_c > float(cfg["max_temp_c"]):
        reasons.append("TEMP_TOO_HIGH_EVAPORATION")
    if max_rain_prob_6h >= float(cfg["rain_prob_block_pct"]):
        reasons.append("RAIN_RISK_WITHIN_6H")
    return reasons


def evaluate_spray_window(
    *,
    wind_kmh: float | None = None,
    temp_c: float | None = None,
    rain_prob_6h_pct: float | None = None,
    hourly_forecast: list[dict[str, Any]] | None = None,
) -> SprayWindowResult:
    """
    Evaluate current and upcoming hourly spray safety conditions.
    Always escalates product/dosage decisions to KVK.
    """
    cfg = load_agronomy_constants()["spray_window"]
    horizon_hrs = int(cfg.get("min_rain_free_hours", 6))

    hours = list(hourly_forecast or [])
    cur_wind = float(
        wind_kmh
        if wind_kmh is not None
        else (hours[0].get("wind_kmh", hours[0].get("wind_speed_10m", 8.0)) if hours else 8.0)
    )
    cur_temp = float(
        temp_c
        if temp_c is not None
        else (hours[0].get("temp_c", hours[0].get("temperature_2m", 26.0)) if hours else 26.0)
    )

    if rain_prob_6h_pct is not None:
        max_rain_prob = float(rain_prob_6h_pct)
    elif hours:
        max_rain_prob = max(
            float(h.get("rain_prob_pct", h.get("precipitation_probability", 0.0)) or 0.0)
            for h in hours[:horizon_hrs]
        )
    else:
        max_rain_prob = 0.0

    block_reasons = _check_conditions(cur_wind, cur_temp, max_rain_prob, cfg)
    spray_safe = len(block_reasons) == 0

    recommended_window: str | None = None
    if not spray_safe and len(hours) > horizon_hrs:
        for idx in range(1, len(hours) - horizon_hrs + 1):
            window_slice = hours[idx : idx + horizon_hrs]
            h0 = window_slice[0]
            w = float(h0.get("wind_kmh", h0.get("wind_speed_10m", 8.0)))
            t = float(h0.get("temp_c", h0.get("temperature_2m", 26.0)))
            r_max = max(
                float(x.get("rain_prob_pct", x.get("precipitation_probability", 0.0)) or 0.0)
                for x in window_slice
            )
            if not _check_conditions(w, t, r_max, cfg):
                recommended_window = str(h0.get("time") or h0.get("hour") or f"+{idx}h")
                break

    return SprayWindowResult(
        decision="SPRAY_SAFE" if spray_safe else "SPRAY_BLOCKED",
        spray_safe=spray_safe,
        block_reasons=block_reasons,
        wind_kmh=round(cur_wind, 2),
        temp_c=round(cur_temp, 2),
        max_rain_prob_next_6h_pct=round(max_rain_prob, 1),
        recommended_window=recommended_window,
        escalation="KVK_FOR_PRODUCT_AND_DOSE",
        warnings=list(block_reasons),
    )
