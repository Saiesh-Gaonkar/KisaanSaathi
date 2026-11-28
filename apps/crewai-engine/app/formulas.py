"""
formulas.py — Deterministic Math Module for KisaanSaathi (Spec v2.1 Section 1).

ALL monetary, risk, split-load, mandi fee, holding cost, and Bayesian trust
calculations flow through this module. No LLM or agent computes rupee figures.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
_D2 = Decimal("0.01")

# ──────────────────────────────────────────────
# Locked Constants (Spec §1.2)
# ──────────────────────────────────────────────
TAU_CESS: float = 0.015                 # Passthrough market cess rate (0.0 in KA statutory)
MU_COMMISSION: float = 0.0225           # Passthrough commission rate (0.0 in KA statutory)
DELTA_BACKHAUL: float = 0.275           # Backhaul discount factor (Trip 1 only)
KAPPA_BUYER: float = 0.05               # Buyer default risk weight
KAPPA_TRANSPORTER: float = 0.04         # Transporter damage weight
BAYESIAN_PRIOR_MEAN: float = 3.5        # Prior trust mean (C)
BAYESIAN_PRIOR_WEIGHT: int = 3          # Prior sample weight (m)
MIN_VERIFIED_TRUST: float = 3.5         # Minimum verified buyer trust (S_min)
MAX_TRIPS_SPLIT_LOAD: int = 3           # Default maximum split-load trips (N_max)
CROP_CLASS_MAX_TRIPS: dict[str, int] = {
    "perishable_horticulture": 3,
    "semi_perishable": 6,
    "bulk_grain": 10,
    "fibre_spice": 6,
}
OMEGA_WEIGHING_HAMALI: float = 15.0     # Rs/qtl weighing & hamali
LABOR_RATE: float = 20.0                # Fallback flat labor Rs/qtl
GLUT_TRIGGER_THRESHOLD: float = 0.20    # 20% WoW modal drop threshold


@dataclass(frozen=True)
class CostBreakdown:
    """Immutable deterministic result of a full net-realization calculation."""

    gross_revenue: float
    c_logistics: float
    c_mandi: float
    c_shrinkage: float
    p_trust: float
    net_realization: float
    c_holding: float = 0.0
    buyer_penalty: float = 0.0
    transporter_penalty: float = 0.0
    effective_price_per_qtl: float = 0.0
    trips_required: int = 1
    dispatch_mode: str = "SINGLE_TRIP"
    mandi_fee_mode: str = "karnataka_statutory"
    statutory_note: str = ""
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class MspChannelBreakdown:
    """Immutable Decimal breakdown for sovereign MSP procurement."""

    crop_id: str
    grade: str
    season: str
    marketing_year: str
    msp_source: str
    msp_verified: bool
    procurement_center_name: str
    delivery_term: str
    quantity_qtl: Decimal
    msp_price_per_qtl: Decimal
    trips_required: int
    dispatch_mode: str
    gross_revenue: Decimal
    c_logistics: Decimal
    c_hamali: Decimal
    c_mandi_cess: Decimal
    c_mandi_commission: Decimal
    c_shrinkage: Decimal
    buyer_penalty: Decimal
    transporter_penalty: Decimal
    p_trust: Decimal
    net_realization: Decimal
    effective_price_per_qtl: Decimal
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class HoldBreakevenResult:
    """Immutable Decimal break-even calculation for COLD_STORAGE or HOLD_AMBIENT."""

    crop_id: str
    storage_mode: Literal["COLD_STORAGE", "HOLD_AMBIENT"]
    quantity_qtl: Decimal
    current_price_per_qtl: Decimal
    hold_days: int
    rent_monthly_per_qtl: Decimal
    storage_shrinkage_pct_mo: Decimal
    annual_interest_rate_pct: Decimal
    rent_cost: Decimal
    shrinkage_cost_at_breakeven: Decimal
    interest_cost: Decimal
    logistics_cost: Decimal
    total_holding_cost: Decimal
    baseline_net_realization: Decimal
    breakeven_net_realization: Decimal
    breakeven_price_per_qtl: Decimal
    required_price_uplift_per_qtl: Decimal
    required_price_uplift_pct: Decimal
    recent_mandi_trend_pct: Decimal | None = None
    is_forecast: Literal[False] = False
    trend_note: str = "Historical week-over-week mandi trend only (is_forecast=False; never a prediction)."
    warnings: list[str] = field(default_factory=list)


@lru_cache(maxsize=1)
def _load_crop_catalog_cached() -> dict[str, Any]:
    path = DATA_DIR / "crop_catalog.json"
    if path.exists():
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {}


@lru_cache(maxsize=1)
def _load_msp_schedules_cached() -> dict[str, Any]:
    path = DATA_DIR / "msp_schedules.json"
    if path.exists():
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {}


@lru_cache(maxsize=1)
def _load_agronomy_constants_cached() -> dict[str, Any]:
    path = DATA_DIR / "agronomy_constants.json"
    if path.exists():
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {}


def resolve_max_trips(
    *,
    crop_id: str | None = None,
    crop_class: str | None = None,
    max_trips: int | None = None,
) -> int:
    """Resolve max split-load trip ceiling respecting per-crop_class overrides."""
    if max_trips is not None:
        return max(1, int(max_trips))
    if crop_id:
        catalog = _load_crop_catalog_cached()
        entry = catalog.get(crop_id.strip().lower())
        if entry:
            if entry.get("max_trips_override") is not None:
                return int(entry["max_trips_override"])
            c_cls = entry.get("crop_class")
            if c_cls in CROP_CLASS_MAX_TRIPS:
                return CROP_CLASS_MAX_TRIPS[c_cls]
    if crop_class and crop_class in CROP_CLASS_MAX_TRIPS:
        return CROP_CLASS_MAX_TRIPS[crop_class]
    return MAX_TRIPS_SPLIT_LOAD


def get_msp_entry(crop_id: str, grade: str | None = None) -> dict[str, Any] | None:
    """Look up official MSP entry from msp_schedules.json for a crop."""
    schedules = _load_msp_schedules_cached()
    norm = crop_id.strip().lower()
    grade_norm = (grade or "").strip().lower()

    candidate_keys = [norm]
    if norm == "paddy":
        candidate_keys = ["paddy_grade_a"] if grade_norm == "grade_a" else ["paddy_common"]
    elif norm == "cotton":
        candidate_keys = ["cotton_long"] if grade_norm in ("long", "long_staple") else ["cotton_medium"]

    for season_key, season_cfg in schedules.items():
        if season_key.startswith("_") or not isinstance(season_cfg, dict):
            continue
        crops = season_cfg.get("crops") or {}
        for ck in candidate_keys:
            if ck in crops:
                item = crops[ck]
                return {
                    "msp_key": ck,
                    "grade": str(item.get("grade") or grade or "standard"),
                    "msp_inr_per_qtl": Decimal(str(item["msp_inr_per_qtl"])),
                    "season": str(season_cfg.get("season") or season_key),
                    "marketing_year": str(season_cfg.get("marketing_year") or ""),
                    "source": str(season_cfg.get("source") or "CCEA Notification"),
                    "verified": bool(season_cfg.get("verified", True)),
                }
    return None


@lru_cache(maxsize=1)
def _load_fee_schedules_cached() -> dict[str, Any]:
    path = DATA_DIR / "mandi_fee_schedules.json"
    if path.exists():
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {
        "default_fee_mode": "karnataka_statutory",
        "modes": {
            "karnataka_statutory": {
                "mode": "karnataka_statutory",
                "tau_cess": 0.0,
                "mu_commission": 0.0,
                "omega_weighing_hamali": OMEGA_WEIGHING_HAMALI,
                "statutory_bearer": "BUYER",
                "statutory_note": "Karnataka APMC Act 1966 §§ 65(2) & 78(1).",
            },
            "passthrough_estimate": {
                "mode": "passthrough_estimate",
                "tau_cess": TAU_CESS,
                "mu_commission": MU_COMMISSION,
                "omega_weighing_hamali": OMEGA_WEIGHING_HAMALI,
                "statutory_bearer": "FARMER_PASSTHROUGH",
                "statutory_note": "Worst-case passthrough estimate (1.5% cess + 2.25% commission + Rs 15/qtl hamali).",
            },
        },
        "states": {
            "Karnataka": {"default_mode": "karnataka_statutory"},
            "default": {"default_mode": "karnataka_statutory"},
        },
    }


def resolve_mandi_rates(
    state: str = "Karnataka",
    fee_mode: str | None = None,
) -> tuple[str, float, float, float, str, str]:
    """Return (mode, tau_cess, mu_commission, omega_weighing, statutory_bearer, statutory_note)."""
    schedules = _load_fee_schedules_cached()
    states_cfg = schedules.get("states", {})
    if fee_mode is None:
        state_entry = states_cfg.get(state) or states_cfg.get("default") or {}
        fee_mode = state_entry.get("default_mode") or schedules.get(
            "default_fee_mode", "karnataka_statutory"
        )
    modes = schedules.get("modes", {})
    mode_cfg = modes.get(fee_mode) or modes.get("karnataka_statutory") or {}
    return (
        str(mode_cfg.get("mode", fee_mode)),
        float(mode_cfg.get("tau_cess", 0.0)),
        float(mode_cfg.get("mu_commission", 0.0)),
        float(mode_cfg.get("omega_weighing_hamali", OMEGA_WEIGHING_HAMALI)),
        str(mode_cfg.get("statutory_bearer", "BUYER")),
        str(mode_cfg.get("statutory_note", "")),
    )


# ──────────────────────────────────────────────
# Pure Equations (Spec §1.4 & §1.6)
# ──────────────────────────────────────────────

def compute_gross_revenue(quantity_qtl: float, price_per_qtl: float) -> float:
    """Spec §1.4-1: Gross = Q * P_bid/modal."""
    return round(float(quantity_qtl) * float(price_per_qtl), 2)


def compute_trips_required(quantity_qtl: float, capacity_qtl: float | None) -> int:
    """Spec §1.4-2: trips_required = ceil(Q / capacity_qtl)."""
    if capacity_qtl is None or capacity_qtl <= 0:
        return 1
    return max(1, math.ceil(float(quantity_qtl) / float(capacity_qtl)))


def compute_logistics_cost(
    distance_km: float,
    tariff_per_km: float,
    is_backhaul: bool,
    quantity_qtl: float,
    capacity_qtl: float | None = None,
    surcharges: dict[str, float] | None = None,
    delivery_term: str = "FOR_MANDI",
    channel_type: str = "DIRECT_BUYER",
    *,
    crop_id: str | None = None,
    max_trips: int | None = None,
) -> float:
    """
    Spec §1.4-3:
      - EX_FARM: strictly 0.0
      - FOR_MANDI / APMC_MANDI / COLD_STORAGE:
        C_freight = [D * T_base * (1 - delta_trip1)] + [(trips - 1) * D * T_base]
        C_surcharges = trips * (cleaning + labour + maintenance) if itemized else Q * 20.0
    """
    if delivery_term == "EX_FARM":
        return 0.0

    eff_dist = max(0.0, float(distance_km))
    trips = compute_trips_required(quantity_qtl, capacity_qtl)
    allowed_trips = resolve_max_trips(crop_id=crop_id, max_trips=max_trips)
    if trips > allowed_trips:
        raise ValueError("EXCEEDS_MAX_TRIPS")

    delta_trip1 = DELTA_BACKHAUL if is_backhaul else 0.0
    c_freight = (eff_dist * float(tariff_per_km) * (1.0 - delta_trip1)) + (
        (trips - 1) * eff_dist * float(tariff_per_km)
    )

    if surcharges is not None:
        trip_surcharge = (
            float(surcharges.get("cleaning_charge", 0.0))
            + float(surcharges.get("labour_charge", 0.0))
            + float(surcharges.get("maintenance_charge", 0.0))
        )
        c_surcharges = trips * trip_surcharge
    elif channel_type == "COLD_STORAGE" and eff_dist <= 0:
        c_surcharges = 0.0
    else:
        c_surcharges = float(quantity_qtl) * LABOR_RATE

    return round(c_freight + c_surcharges, 2)


def compute_mandi_cost(
    gross_revenue: float,
    quantity_qtl: float,
    delivery_term: str,
    state: str = "Karnataka",
    fee_mode: str | None = None,
    channel_type: str = "DIRECT_BUYER",
) -> float:
    """
    Spec §1.1 & §1.4-4:
      - Zero on EX_FARM or COLD_STORAGE.
      - Parameterized by state & fee_mode ('karnataka_statutory' default in KA, or 'passthrough_estimate').
    """
    if delivery_term == "EX_FARM" or channel_type == "COLD_STORAGE":
        return 0.0

    _, tau_eff, mu_eff, omega_weighing, _, _ = resolve_mandi_rates(
        state=state, fee_mode=fee_mode
    )
    return round(
        (float(gross_revenue) * (tau_eff + mu_eff)) + (float(quantity_qtl) * omega_weighing),
        2,
    )


def compute_mandi_deductions(
    gross_revenue: float,
    quantity_qtl: float,
    delivery_term: str,
    state: str = "Karnataka",
    fee_mode: str | None = None,
    channel_type: str = "DIRECT_BUYER",
) -> float:
    """Alias for compute_mandi_cost preserving backward call sites."""
    return compute_mandi_cost(
        gross_revenue=gross_revenue,
        quantity_qtl=quantity_qtl,
        delivery_term=delivery_term,
        state=state,
        fee_mode=fee_mode,
        channel_type=channel_type,
    )


def compute_shrinkage_cost(
    quantity_qtl: float,
    distance_km: float,
    shrinkage_rate_percent: float,
    price_per_qtl: float,
    delivery_term: str = "FOR_MANDI",
    *,
    weather_risk_multiplier: float | Decimal = Decimal("1.0"),
) -> float:
    """
    Spec §1.4-5:
      - Zero on EX_FARM or D <= 0.
      - C_shrinkage = Q * (D / 100) * (sigma_crop / 100) * P_bid/modal * weather_risk_multiplier
    """
    if delivery_term == "EX_FARM" or distance_km <= 0:
        return 0.0
    raw = (
        Decimal(str(quantity_qtl))
        * (Decimal(str(distance_km)) / Decimal("100"))
        * (Decimal(str(shrinkage_rate_percent)) / Decimal("100"))
        * Decimal(str(price_per_qtl))
        * Decimal(str(weather_risk_multiplier))
    )
    return float(raw.quantize(_D2, rounding=ROUND_HALF_UP))


def compute_holding_cost(
    quantity_qtl: float,
    expected_price_per_qtl: float,
    hold_days: int,
    cold_rent_monthly: float,
    storage_shrinkage_pct_per_month: float,
    channel_type: str = "COLD_STORAGE",
) -> float:
    """
    Spec §1.4-6 (COLD_STORAGE only):
      C_holding = (Q * R_monthly * (d_hold / 30)) + (Q * P_expected * (sigma_storage / 100) * (d_hold / 30))
    """
    if channel_type != "COLD_STORAGE" or hold_days <= 0:
        return 0.0
    months = float(hold_days) / 30.0
    rent = float(quantity_qtl) * float(cold_rent_monthly) * months
    storage_loss = (
        float(quantity_qtl)
        * float(expected_price_per_qtl)
        * (float(storage_shrinkage_pct_per_month) / 100.0)
        * months
    )
    return round(rent + storage_loss, 2)


def compute_trust_penalties(
    gross_revenue: float,
    buyer_trust_score: float,
    transporter_trust_score: float,
    *,
    buyer_status: str = "VERIFIED",
    delivery_term: str = "FOR_MANDI",
    channel_type: str = "DIRECT_BUYER",
) -> tuple[float, float, float]:
    """
    Spec §1.4-7:
      - Clamp trust scores to [1.0, 5.0].
      - If buyer_status == 'PROVISIONAL', override S_buyer = 3.5.
      - For APMC_MANDI / COLD_STORAGE, S_buyer = 5.0 (buyer_penalty = 0.0).
      - On EX_FARM, transporter_penalty = 0.0.
    Returns (buyer_penalty, transporter_penalty, total_p_trust).
    """
    gross = float(gross_revenue)
    if channel_type in ("APMC_MANDI", "COLD_STORAGE"):
        eff_buyer_trust = 5.0
    elif buyer_status == "PROVISIONAL":
        eff_buyer_trust = 3.5
    else:
        eff_buyer_trust = min(5.0, max(1.0, float(buyer_trust_score)))

    buyer_penalty = round(
        gross * max(0.0, (5.0 - eff_buyer_trust) / 5.0) * KAPPA_BUYER,
        2,
    )

    if delivery_term == "EX_FARM":
        transporter_penalty = 0.0
    else:
        eff_trans_trust = min(5.0, max(1.0, float(transporter_trust_score)))
        transporter_penalty = round(
            gross * max(0.0, (5.0 - eff_trans_trust) / 5.0) * KAPPA_TRANSPORTER,
            2,
        )

    total = round(buyer_penalty + transporter_penalty, 2)
    return buyer_penalty, transporter_penalty, total


def compute_trust_penalty(
    gross_revenue: float,
    buyer_trust_score: float,
    transporter_trust_score: float,
    *,
    buyer_status: str = "VERIFIED",
    delivery_term: str = "FOR_MANDI",
    channel_type: str = "DIRECT_BUYER",
) -> float:
    """Return total trust penalty P_trust."""
    _, _, total = compute_trust_penalties(
        gross_revenue=gross_revenue,
        buyer_trust_score=buyer_trust_score,
        transporter_trust_score=transporter_trust_score,
        buyer_status=buyer_status,
        delivery_term=delivery_term,
        channel_type=channel_type,
    )
    return total


def check_bid_eligibility(
    offered_price_per_qtl: float,
    floor_price_per_qtl: float,
    buyer_trust_score: float,
    buyer_status: str,
) -> tuple[bool, str | None, float]:
    """
    Spec §1.6 Hard-Rejection Gates:
      - Trust < 3.5 AND user_status != PROVISIONAL -> LOW_BUYER_TRUST
      - floor > 0 and offered < floor -> BELOW_FLOOR_PRICE
    Returns (is_eligible, rejection_reason, effective_trust_score).
    """
    is_provisional = str(buyer_status) == "PROVISIONAL"
    eff_trust = 3.5 if is_provisional else min(5.0, max(1.0, float(buyer_trust_score)))

    if not is_provisional and float(buyer_trust_score) < MIN_VERIFIED_TRUST:
        return False, "LOW_BUYER_TRUST", float(buyer_trust_score)

    if float(floor_price_per_qtl) > 0 and float(offered_price_per_qtl) < float(floor_price_per_qtl):
        return False, "BELOW_FLOOR_PRICE", eff_trust

    return True, None, eff_trust


def compute_bayesian_trust_score(rating_sum: float, rating_count: int) -> float:
    """
    Spec §1.4-9:
      S_new = clamp(round(((3.5 * 3) + rating_sum) / (3 + rating_count), 2), 1.0, 5.0)
    """
    raw = ((BAYESIAN_PRIOR_MEAN * BAYESIAN_PRIOR_WEIGHT) + float(rating_sum)) / (
        BAYESIAN_PRIOR_WEIGHT + int(rating_count)
    )
    return max(1.0, min(5.0, round(raw, 2)))


def compute_net_realization(
    quantity_qtl: float,
    price_per_qtl: float,
    distance_km: float,
    tariff_per_km: float,
    is_backhaul: bool,
    delivery_term: str,
    shrinkage_rate_percent: float,
    buyer_trust_score: float,
    transporter_trust_score: float,
    *,
    capacity_qtl: float | None = None,
    surcharges: dict[str, float] | None = None,
    buyer_status: str = "VERIFIED",
    channel_type: str = "DIRECT_BUYER",
    state: str = "Karnataka",
    fee_mode: str | None = None,
    hold_days: int = 0,
    cold_rent_monthly: float = 0.0,
    storage_shrinkage_pct_per_month: float = 0.0,
    crop_id: str | None = None,
    max_trips: int | None = None,
    weather_risk_multiplier: float | Decimal = Decimal("1.0"),
) -> CostBreakdown:
    """
    Master deterministic calculation covering DIRECT_BUYER, APMC_MANDI, and COLD_STORAGE.
    Raises ValueError('EXCEEDS_MAX_TRIPS') if trips_required > per-crop limit on transport channels.
    """
    resolved_mode, _, _, _, _, statutory_note = resolve_mandi_rates(
        state=state, fee_mode=fee_mode
    )
    gross = compute_gross_revenue(quantity_qtl, price_per_qtl)
    warnings: list[str] = []
    allowed_trips = resolve_max_trips(crop_id=crop_id, max_trips=max_trips)

    if delivery_term == "EX_FARM":
        trips_required = 1
        dispatch_mode = "FARMGATE_PICKUP"
    else:
        trips_required = compute_trips_required(quantity_qtl, capacity_qtl)
        if trips_required > allowed_trips:
            raise ValueError("EXCEEDS_MAX_TRIPS")
        if channel_type == "COLD_STORAGE":
            dispatch_mode = "COLD_HOLD"
        elif trips_required > 1:
            dispatch_mode = "SPLIT_LOAD"
            warnings.append("SPLIT_LOAD_REQUIRED")
        else:
            dispatch_mode = "SINGLE_TRIP"

    c_logistics = compute_logistics_cost(
        distance_km=distance_km,
        tariff_per_km=tariff_per_km,
        is_backhaul=is_backhaul,
        quantity_qtl=quantity_qtl,
        capacity_qtl=capacity_qtl,
        surcharges=surcharges,
        delivery_term=delivery_term,
        channel_type=channel_type,
        crop_id=crop_id,
        max_trips=allowed_trips,
    )

    c_mandi = compute_mandi_cost(
        gross_revenue=gross,
        quantity_qtl=quantity_qtl,
        delivery_term=delivery_term,
        state=state,
        fee_mode=resolved_mode,
        channel_type=channel_type,
    )

    c_shrinkage = compute_shrinkage_cost(
        quantity_qtl=quantity_qtl,
        distance_km=distance_km,
        shrinkage_rate_percent=shrinkage_rate_percent,
        price_per_qtl=price_per_qtl,
        delivery_term=delivery_term,
        weather_risk_multiplier=weather_risk_multiplier,
    )

    c_holding = compute_holding_cost(
        quantity_qtl=quantity_qtl,
        expected_price_per_qtl=price_per_qtl,
        hold_days=hold_days,
        cold_rent_monthly=cold_rent_monthly,
        storage_shrinkage_pct_per_month=storage_shrinkage_pct_per_month,
        channel_type=channel_type,
    )

    buyer_penalty, transporter_penalty, p_trust = compute_trust_penalties(
        gross_revenue=gross,
        buyer_trust_score=buyer_trust_score,
        transporter_trust_score=transporter_trust_score,
        buyer_status=buyer_status,
        delivery_term=delivery_term,
        channel_type=channel_type,
    )

    net = round(
        gross - c_logistics - c_mandi - c_shrinkage - c_holding - p_trust,
        2,
    )
    eff_price = round(net / float(quantity_qtl), 2) if quantity_qtl > 0 else 0.0

    return CostBreakdown(
        gross_revenue=gross,
        c_logistics=c_logistics,
        c_mandi=c_mandi,
        c_shrinkage=c_shrinkage,
        p_trust=p_trust,
        net_realization=net,
        c_holding=c_holding,
        buyer_penalty=buyer_penalty,
        transporter_penalty=transporter_penalty,
        effective_price_per_qtl=eff_price,
        trips_required=trips_required,
        dispatch_mode=dispatch_mode,
        mandi_fee_mode=resolved_mode,
        statutory_note=statutory_note,
        warnings=warnings,
    )


def compute_msp_channel(
    *,
    crop_id: str,
    quantity_qtl: Decimal | float | int | str,
    distance_km: Decimal | float | int | str = Decimal("15"),
    tariff_per_km: Decimal | float | int | str = Decimal("15"),
    capacity_qtl: Decimal | float | int | str | None = None,
    surcharges: dict[str, Decimal | float | int | str] | None = None,
    is_backhaul: bool = False,
    delivery_term: str = "FOR_MANDI",
    transporter_trust_score: Decimal | float | int | str = Decimal("4.5"),
    shrinkage_rate_percent: Decimal | float | int | str | None = None,
    weather_risk_multiplier: Decimal | float | int | str = Decimal("1.0"),
    hamali_per_qtl: Decimal | float | int | str = Decimal("15.00"),
    grade: str | None = None,
    procurement_center_name: str = "MSP Procurement Center",
    max_trips: int | None = None,
) -> MspChannelBreakdown:
    """
    Compute all-Decimal MSP_PROCUREMENT Net Realization:
      Gross(MSP * Q) - C_logistics - C_hamali - C_shrinkage - Transporter_Penalty
      with buyer_penalty = 0.00 and mandi_cess = 0.00, mandi_commission = 0.00.
    """
    msp = get_msp_entry(crop_id, grade=grade)
    if msp is None:
        raise ValueError(f"MSP_NOT_ELIGIBLE:{crop_id}")

    q_dec = Decimal(str(quantity_qtl))
    if q_dec <= 0:
        raise ValueError("quantity_qtl must be positive")

    msp_price: Decimal = msp["msp_inr_per_qtl"]
    gross = (q_dec * msp_price).quantize(_D2, rounding=ROUND_HALF_UP)

    warnings: list[str] = []
    allowed_trips = resolve_max_trips(crop_id=crop_id, max_trips=max_trips)

    catalog = _load_crop_catalog_cached()
    crop_meta = catalog.get(crop_id.strip().lower()) or {}
    default_sigma = Decimal(str((crop_meta.get("post_harvest") or {}).get("default_sigma", 0.05)))
    eff_sigma = Decimal(str(shrinkage_rate_percent)) if shrinkage_rate_percent is not None else default_sigma

    if delivery_term == "EX_FARM":
        trips_required = 1
        dispatch_mode = "FARMGATE_PICKUP"
        c_logistics = Decimal("0.00")
        c_hamali = Decimal("0.00")
        c_shrinkage = Decimal("0.00")
        transporter_penalty = Decimal("0.00")
    else:
        cap_val = float(Decimal(str(capacity_qtl))) if capacity_qtl is not None else None
        trips_required = compute_trips_required(float(q_dec), cap_val)
        if trips_required > allowed_trips:
            raise ValueError("EXCEEDS_MAX_TRIPS")
        dispatch_mode = "SPLIT_LOAD" if trips_required > 1 else "SINGLE_TRIP"
        if trips_required > 1:
            warnings.append("SPLIT_LOAD_REQUIRED")

        eff_dist = max(Decimal("0"), Decimal(str(distance_km)))
        tariff_dec = Decimal(str(tariff_per_km))
        delta_1 = Decimal(str(DELTA_BACKHAUL)) if is_backhaul else Decimal("0")
        c_freight = (eff_dist * tariff_dec * (Decimal("1") - delta_1)) + (
            Decimal(trips_required - 1) * eff_dist * tariff_dec
        )
        if surcharges is not None:
            trip_surcharge = (
                Decimal(str(surcharges.get("cleaning_charge", 0)))
                + Decimal(str(surcharges.get("labour_charge", 0)))
                + Decimal(str(surcharges.get("maintenance_charge", 0)))
            )
            c_surcharges = Decimal(trips_required) * trip_surcharge
        else:
            c_surcharges = q_dec * Decimal(str(LABOR_RATE))
        c_logistics = (c_freight + c_surcharges).quantize(_D2, rounding=ROUND_HALF_UP)

        c_hamali = (q_dec * Decimal(str(hamali_per_qtl))).quantize(_D2, rounding=ROUND_HALF_UP)

        if eff_dist > 0:
            c_shrinkage = (
                q_dec
                * (eff_dist / Decimal("100"))
                * (eff_sigma / Decimal("100"))
                * msp_price
                * Decimal(str(weather_risk_multiplier))
            ).quantize(_D2, rounding=ROUND_HALF_UP)
        else:
            c_shrinkage = Decimal("0.00")

        eff_trans = min(Decimal("5"), max(Decimal("1"), Decimal(str(transporter_trust_score))))
        transporter_penalty = (
            gross * ((Decimal("5") - eff_trans) / Decimal("5")) * Decimal(str(KAPPA_TRANSPORTER))
        ).quantize(_D2, rounding=ROUND_HALF_UP)

    c_mandi_cess = Decimal("0.00")
    c_mandi_commission = Decimal("0.00")
    buyer_penalty = Decimal("0.00")
    p_trust = transporter_penalty

    net_realization = (
        gross - c_logistics - c_hamali - c_shrinkage - p_trust
    ).quantize(_D2, rounding=ROUND_HALF_UP)
    eff_price = (net_realization / q_dec).quantize(_D2, rounding=ROUND_HALF_UP)

    return MspChannelBreakdown(
        crop_id=crop_id.strip().lower(),
        grade=msp["grade"],
        season=msp["season"],
        marketing_year=msp["marketing_year"],
        msp_source=msp["source"],
        msp_verified=msp["verified"],
        procurement_center_name=procurement_center_name,
        delivery_term=delivery_term,
        quantity_qtl=q_dec.quantize(_D2, rounding=ROUND_HALF_UP),
        msp_price_per_qtl=msp_price.quantize(_D2, rounding=ROUND_HALF_UP),
        trips_required=trips_required,
        dispatch_mode=dispatch_mode,
        gross_revenue=gross,
        c_logistics=c_logistics,
        c_hamali=c_hamali,
        c_mandi_cess=c_mandi_cess,
        c_mandi_commission=c_mandi_commission,
        c_shrinkage=c_shrinkage,
        buyer_penalty=buyer_penalty,
        transporter_penalty=transporter_penalty,
        p_trust=p_trust,
        net_realization=net_realization,
        effective_price_per_qtl=eff_price,
        warnings=warnings,
    )


def compute_hold_breakeven(
    *,
    crop_id: str,
    quantity_qtl: Decimal | float | int | str,
    current_price_per_qtl: Decimal | float | int | str,
    hold_days: int,
    storage_mode: Literal["COLD_STORAGE", "HOLD_AMBIENT"] = "COLD_STORAGE",
    cold_rent_monthly: Decimal | float | int | str | None = None,
    annual_interest_rate_pct: Decimal | float | int | str | None = None,
    current_net_realization: Decimal | float | int | str | None = None,
    extra_logistics_cost: Decimal | float | int | str = Decimal("0.00"),
    recent_mandi_trend_pct: Decimal | float | int | str | None = None,
) -> HoldBreakevenResult:
    """
    Compute exact Decimal break-even selling price for holding crop vs. selling today.
    Supports both COLD_STORAGE (rent + storage shrinkage + working-capital interest)
    and HOLD_AMBIENT (farmer godown, Rs 0 rent + ambient shrinkage + interest).
    Recent mandi movement is strictly flagged `is_forecast=False`.
    """
    q_dec = Decimal(str(quantity_qtl))
    p_now = Decimal(str(current_price_per_qtl))
    if q_dec <= 0:
        raise ValueError("quantity_qtl must be positive")
    if hold_days <= 0:
        raise ValueError("hold_days must be positive")

    crop_key = crop_id.strip().lower()
    catalog = _load_crop_catalog_cached()
    crop_meta = catalog.get(crop_key)
    if not crop_meta:
        raise ValueError(f"Unknown crop_id '{crop_id}'")
    ph = crop_meta["post_harvest"]

    warnings: list[str] = []
    if storage_mode == "HOLD_AMBIENT":
        if not ph.get("ambient_storage_eligible", False):
            raise ValueError(f"AMBIENT_STORAGE_NOT_ELIGIBLE:{crop_key}")
        rent_mo = Decimal("0.00")
        shrink_pct_mo = Decimal(str(ph.get("ambient_storage_shrinkage_pct_mo") or 0.0))
    else:
        max_cold = int(ph.get("max_cold_storage_days") or 0)
        if max_cold <= 0:
            raise ValueError(f"COLD_STORAGE_NOT_SUPPORTED:{crop_key}")
        if hold_days > max_cold:
            warnings.append("EXCEEDS_MAX_COLD_STORAGE_DAYS")
        if cold_rent_monthly is not None:
            rent_mo = Decimal(str(cold_rent_monthly))
        else:
            r_range = ph["cold_storage_inr_qtl_mo"]
            rent_mo = (Decimal(str(r_range[0])) + Decimal(str(r_range[1]))) / Decimal("2")
        shrink_pct_mo = Decimal(
            str(ph.get("cold_storage_shrinkage_pct_mo") or ph.get("storage_shrinkage_pct_per_month") or 0.0)
        )

    if annual_interest_rate_pct is not None:
        rate_pct = Decimal(str(annual_interest_rate_pct))
    else:
        constants = _load_agronomy_constants_cached()
        rate_pct = Decimal(
            str((constants.get("holding_interest") or {}).get("annual_working_capital_rate_pct", "9.0"))
        )

    baseline_net = (
        Decimal(str(current_net_realization)).quantize(_D2, rounding=ROUND_HALF_UP)
        if current_net_realization is not None
        else (q_dec * p_now).quantize(_D2, rounding=ROUND_HALF_UP)
    )
    principal = (q_dec * p_now).quantize(_D2, rounding=ROUND_HALF_UP)

    months = Decimal(hold_days) / Decimal("30")
    rent_cost = (q_dec * rent_mo * months).quantize(_D2, rounding=ROUND_HALF_UP)
    interest_cost = (
        principal * (rate_pct / Decimal("100")) * (Decimal(hold_days) / Decimal("365"))
    ).quantize(_D2, rounding=ROUND_HALF_UP)
    logistics_cost = Decimal(str(extra_logistics_cost)).quantize(_D2, rounding=ROUND_HALF_UP)

    shrink_frac = (shrink_pct_mo / Decimal("100")) * months
    if shrink_frac >= Decimal("1"):
        raise ValueError("STORAGE_SHRINKAGE_EXCEEDS_100_PCT")

    breakeven_price = (
        (baseline_net + rent_cost + interest_cost + logistics_cost)
        / (q_dec * (Decimal("1") - shrink_frac))
    ).quantize(_D2, rounding=ROUND_HALF_UP)

    shrink_cost_be = (q_dec * breakeven_price * shrink_frac).quantize(_D2, rounding=ROUND_HALF_UP)
    total_holding_cost = (rent_cost + shrink_cost_be + interest_cost + logistics_cost).quantize(
        _D2, rounding=ROUND_HALF_UP
    )
    be_net = ((q_dec * breakeven_price) - total_holding_cost).quantize(_D2, rounding=ROUND_HALF_UP)

    uplift_qtl = (breakeven_price - p_now).quantize(_D2, rounding=ROUND_HALF_UP)
    uplift_pct = (
        ((uplift_qtl / p_now) * Decimal("100")).quantize(_D2, rounding=ROUND_HALF_UP)
        if p_now > 0
        else Decimal("0.00")
    )
    trend_dec = (
        Decimal(str(recent_mandi_trend_pct)).quantize(_D2, rounding=ROUND_HALF_UP)
        if recent_mandi_trend_pct is not None
        else None
    )

    return HoldBreakevenResult(
        crop_id=crop_key,
        storage_mode=storage_mode,
        quantity_qtl=q_dec.quantize(_D2, rounding=ROUND_HALF_UP),
        current_price_per_qtl=p_now.quantize(_D2, rounding=ROUND_HALF_UP),
        hold_days=int(hold_days),
        rent_monthly_per_qtl=rent_mo.quantize(_D2, rounding=ROUND_HALF_UP),
        storage_shrinkage_pct_mo=shrink_pct_mo,
        annual_interest_rate_pct=rate_pct,
        rent_cost=rent_cost,
        shrinkage_cost_at_breakeven=shrink_cost_be,
        interest_cost=interest_cost,
        logistics_cost=logistics_cost,
        total_holding_cost=total_holding_cost,
        baseline_net_realization=baseline_net,
        breakeven_net_realization=be_net,
        breakeven_price_per_qtl=breakeven_price,
        required_price_uplift_per_qtl=uplift_qtl,
        required_price_uplift_pct=uplift_pct,
        recent_mandi_trend_pct=trend_dec,
        is_forecast=False,
        warnings=warnings,
    )
