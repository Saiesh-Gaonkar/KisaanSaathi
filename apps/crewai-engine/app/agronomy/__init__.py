"""
agronomy — Deterministic agronomy math modules (Phase 2.5B).

All hydraulic, crop evapotranspiration, paddy AWD, spray safety, seasonal
hazard, and NPK nutrient balance calculations execute deterministically in Python.
"""

from app.agronomy.npk_advisor import NpkRecommendation, recommend_npk
from app.agronomy.paddy_awd import PaddyAwdResult, compute_paddy_awd
from app.agronomy.seasonal_risks import SeasonalRiskAlert, SeasonalRiskReport, evaluate_seasonal_risks
from app.agronomy.spray_window import SprayWindowResult, evaluate_spray_window
from app.agronomy.water_balance import WaterBalanceResult, compute_water_balance

__all__ = [
    "WaterBalanceResult",
    "compute_water_balance",
    "PaddyAwdResult",
    "compute_paddy_awd",
    "SprayWindowResult",
    "evaluate_spray_window",
    "SeasonalRiskAlert",
    "SeasonalRiskReport",
    "evaluate_seasonal_risks",
    "NpkRecommendation",
    "recommend_npk",
]
