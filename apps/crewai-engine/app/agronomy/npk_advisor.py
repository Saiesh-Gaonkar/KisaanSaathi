"""
npk_advisor.py — Regional SHC Classification & NPK Dose Advisor (Phase 2.5B).

Classifies soil N/P/K/OC/pH/EC using ICAR thresholds (nutrient_classes.json),
looks up regional crop doses (data/regions/{state_code}/npk_recommendations.json),
tracks provenance (is_indicative = not verified), and flags soil tests > 730 days old.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.agronomy._helpers import load_nutrient_classes, parse_date
from app.region_loader import get_district_soil_defaults, get_npk_recommendation

# 1 hectare = 2.47105 acres (consistent with app/units.py)
_ACRES_TO_HECTARES = Decimal("1") / Decimal("2.47105")
SOIL_TEST_STALE_DAYS = 730


@dataclass(frozen=True)
class NpkRecommendation:
    state_code: str
    district_code: str
    crop_id: str
    area_acres: float
    n_class: str
    p_class: str
    k_class: str
    oc_class: str
    ph_class: str
    ec_class: str
    n_kg_ha: float
    p_kg_ha: float
    k_kg_ha: float
    total_n_kg: float
    total_p_kg: float
    total_k_kg: float
    is_indicative: bool
    soil_profile_age_days: int | None
    soil_profile_is_stale: bool
    sources: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _classify_lmh(value: float, bounds: dict[str, Any]) -> str:
    if value <= float(bounds["low"]["max"]):
        return "low"
    if value <= float(bounds["medium"]["max"]):
        return "medium"
    return "high"


def _classify_ph(ph: float, cfg: dict[str, Any]) -> str:
    if ph < float(cfg["strongly_acidic"]["max"]):
        return "strongly_acidic"
    if ph < float(cfg["moderately_acidic"]["max"]):
        return "moderately_acidic"
    if ph <= float(cfg["neutral"]["max"]):
        return "neutral"
    if ph <= float(cfg["moderately_alkaline"]["max"]):
        return "moderately_alkaline"
    return "strongly_alkaline"


def _classify_ec(ec: float, cfg: dict[str, Any]) -> str:
    if ec <= float(cfg["normal"]["max"]):
        return "normal"
    if ec <= float(cfg["slightly_saline"]["max"]):
        return "slightly_saline"
    if ec <= float(cfg["moderately_saline"]["max"]):
        return "moderately_saline"
    return "highly_saline"


def recommend_npk(
    *,
    state_code: str,
    district_code: str,
    crop_id: str,
    soil_profile: dict[str, Any] | None = None,
    area_acres: float | Decimal = 1.0,
    today: date | str | None = None,
) -> NpkRecommendation:
    """
    Classify SHC parameters and compute crop NPK dose per hectare and total plot.
    """
    classes = load_nutrient_classes()
    today_dt = parse_date(today) if today is not None else date.today()
    warnings: list[str] = []
    sources: list[str] = []

    district_default = get_district_soil_defaults(state_code, district_code) or {}
    if soil_profile is not None:
        soil = soil_profile
        soil_verified = bool(soil.get("verified", True))
        if soil.get("source"):
            sources.append(str(soil["source"]))
    else:
        if not district_default:
            raise ValueError(
                f"No soil_profile provided and no SHC default found for {state_code}/{district_code}"
            )
        soil = district_default
        soil_verified = bool(soil.get("verified", False))
        if soil.get("source"):
            sources.append(str(soil["source"]))

    n_val = float(soil.get("n_kg_ha", district_default.get("n_kg_ha", 220.0)))
    p_val = float(soil.get("p_kg_ha", district_default.get("p_kg_ha", 22.0)))
    k_val = float(soil.get("k_kg_ha", district_default.get("k_kg_ha", 250.0)))
    oc_val = float(soil.get("oc_pct", district_default.get("oc_pct", 0.50)))
    ph_val = float(soil.get("ph", district_default.get("ph", 7.0)))
    ec_val = float(soil.get("ec_ds_m", district_default.get("ec_ds_m", 0.35)))

    n_class = _classify_lmh(n_val, classes["nitrogen"])
    p_class = _classify_lmh(p_val, classes["phosphorus"])
    k_class = _classify_lmh(k_val, classes["potassium"])
    oc_class = _classify_lmh(oc_val, classes["organic_carbon"])
    ph_class = _classify_ph(ph_val, classes["ph"])
    ec_class = _classify_ec(ec_val, classes["electrical_conductivity"])

    # Age / staleness check
    age_days: int | None = None
    is_stale = False
    updated_raw = soil.get("updated_at")
    if updated_raw:
        age_days = max(0, (today_dt - parse_date(updated_raw)).days)
        if age_days > SOIL_TEST_STALE_DAYS:
            is_stale = True
            warnings.append("SOIL_TEST_STALE_OVER_2_YEARS")

    rec_n = get_npk_recommendation(state_code, crop_id, n_class)
    rec_p = get_npk_recommendation(state_code, crop_id, p_class)
    rec_k = get_npk_recommendation(state_code, crop_id, k_class)

    if rec_n is None or rec_p is None or rec_k is None:
        raise ValueError(
            f"No NPK recommendation found in regions/{state_code}/npk_recommendations.json for crop='{crop_id}'"
        )

    n_dose = float(rec_n["n_kg_ha"])
    p_dose = float(rec_p["p_kg_ha"])
    k_dose = float(rec_k["k_kg_ha"])

    npk_verified = bool(rec_n.get("verified")) and bool(rec_p.get("verified")) and bool(rec_k.get("verified"))
    is_indicative = not (soil_verified and npk_verified)
    if is_indicative:
        warnings.append("INDICATIVE_REGIONAL_RECOMMENDATION")

    for rec_entry in (rec_n, rec_p, rec_k):
        src = rec_entry.get("source")
        if src and str(src) not in sources:
            sources.append(str(src))

    area_dec = Decimal(str(area_acres))
    hectares = area_dec * _ACRES_TO_HECTARES
    tot_n = float((Decimal(str(n_dose)) * hectares).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    tot_p = float((Decimal(str(p_dose)) * hectares).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    tot_k = float((Decimal(str(k_dose)) * hectares).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

    return NpkRecommendation(
        state_code=state_code.upper(),
        district_code=district_code,
        crop_id=crop_id,
        area_acres=float(area_dec),
        n_class=n_class,
        p_class=p_class,
        k_class=k_class,
        oc_class=oc_class,
        ph_class=ph_class,
        ec_class=ec_class,
        n_kg_ha=n_dose,
        p_kg_ha=p_dose,
        k_kg_ha=k_dose,
        total_n_kg=tot_n,
        total_p_kg=tot_p,
        total_k_kg=tot_k,
        is_indicative=is_indicative,
        soil_profile_age_days=age_days,
        soil_profile_is_stale=is_stale,
        sources=sources,
        warnings=warnings,
    )
