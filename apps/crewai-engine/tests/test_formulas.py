"""
test_formulas.py — Gate 1: Financial, Trust & Channel Accuracy (Spec v2.1 Section 4).

Tests exact assertions for all Gate 1 Fixtures:
  - Fixture A1: FOR_MANDI Single-Trip Backhaul (passthrough_estimate) -> 71772.50 (1794.31/qtl)
  - Fixture A2: Same inputs (karnataka_statutory) -> 74772.50 (1869.31/qtl)
  - Fixture B:  EX_FARM Zeroing + PROVISIONAL buyer override -> 76830.00
  - Fixture C:  FOR_MANDI Split-Load Multi-Trip Backhaul (capacity=30) -> 68972.50
  - Fixture D:  Hard Rejections (BELOW_FLOOR_PRICE, LOW_BUYER_TRUST, EXCEEDS_MAX_TRIPS) & Zero-Bid Skip
  - Fixture E:  Bayesian Trust Update (ratings [5.0, 5.0, 4.0] -> 4.08, VERIFIED)
  - Fixture F:  COLD_STORAGE Channel (c_holding == 4000.00, c_mandi == 0.00)
"""

from decimal import Decimal

import pytest

from app.formulas import (
    CostBreakdown,
    HoldBreakevenResult,
    MspChannelBreakdown,
    check_bid_eligibility,
    compute_bayesian_trust_score,
    compute_gross_revenue,
    compute_hold_breakeven,
    compute_holding_cost,
    compute_logistics_cost,
    compute_mandi_cost,
    compute_msp_channel,
    compute_net_realization,
    compute_shrinkage_cost,
    compute_trust_penalties,
    resolve_max_trips,
)
from app.tools.simulate_tool import run_simulate_net_realization

FIXTURE_SURCHARGES = {"cleaning_charge": 300.0, "labour_charge": 600.0, "maintenance_charge": 400.0}


class TestGate1Fixtures:
    """Exact verification against Spec §4 Gate 1 numeric fixtures."""

    def test_fixture_a1_for_mandi_backhaul_passthrough(self):
        b = compute_net_realization(
            quantity_qtl=40.0,
            price_per_qtl=2000.0,
            distance_km=100.0,
            tariff_per_km=15.0,
            is_backhaul=True,
            delivery_term="FOR_MANDI",
            shrinkage_rate_percent=1.5,
            buyer_trust_score=4.5,
            transporter_trust_score=4.0,
            capacity_qtl=60.0,
            surcharges=FIXTURE_SURCHARGES,
            buyer_status="VERIFIED",
            fee_mode="passthrough_estimate",
        )
        assert isinstance(b, CostBreakdown)
        assert b.gross_revenue == 80000.00
        assert b.c_logistics == 2387.50
        assert b.c_mandi == 3600.00
        assert b.c_shrinkage == 1200.00
        assert b.p_trust == 1040.00
        assert b.net_realization == 71772.50
        assert b.effective_price_per_qtl == 1794.31
        assert b.trips_required == 1
        assert b.dispatch_mode == "SINGLE_TRIP"

    def test_fixture_a2_for_mandi_backhaul_karnataka_statutory(self):
        b = compute_net_realization(
            quantity_qtl=40.0,
            price_per_qtl=2000.0,
            distance_km=100.0,
            tariff_per_km=15.0,
            is_backhaul=True,
            delivery_term="FOR_MANDI",
            shrinkage_rate_percent=1.5,
            buyer_trust_score=4.5,
            transporter_trust_score=4.0,
            capacity_qtl=60.0,
            surcharges=FIXTURE_SURCHARGES,
            buyer_status="VERIFIED",
            fee_mode="karnataka_statutory",
        )
        assert b.c_mandi == 600.00
        assert b.net_realization == 74772.50
        assert b.effective_price_per_qtl == 1869.31
        assert b.mandi_fee_mode == "karnataka_statutory"

    def test_fixture_b_ex_farm_zeroing_and_provisional_override(self):
        b = compute_net_realization(
            quantity_qtl=40.0,
            price_per_qtl=1950.0,
            distance_km=100.0,
            tariff_per_km=15.0,
            is_backhaul=True,
            delivery_term="EX_FARM",
            shrinkage_rate_percent=1.5,
            buyer_trust_score=0.0,  # Must override to 3.5 for PROVISIONAL
            transporter_trust_score=4.0,
            buyer_status="PROVISIONAL",
        )
        assert b.gross_revenue == 78000.00
        assert b.c_logistics == 0.00
        assert b.c_mandi == 0.00
        assert b.c_shrinkage == 0.00
        assert b.transporter_penalty == 0.00
        assert b.buyer_penalty == 1170.00
        assert b.p_trust == 1170.00
        assert b.net_realization == 76830.00

    def test_fixture_c_split_load_multi_trip_backhaul(self):
        b = compute_net_realization(
            quantity_qtl=40.0,
            price_per_qtl=2000.0,
            distance_km=100.0,
            tariff_per_km=15.0,
            is_backhaul=True,
            delivery_term="FOR_MANDI",
            shrinkage_rate_percent=1.5,
            buyer_trust_score=4.5,
            transporter_trust_score=4.0,
            capacity_qtl=30.0,
            surcharges=FIXTURE_SURCHARGES,
            buyer_status="VERIFIED",
            fee_mode="passthrough_estimate",
        )
        assert b.trips_required == 2
        assert b.dispatch_mode == "SPLIT_LOAD"
        assert "SPLIT_LOAD_REQUIRED" in b.warnings
        assert b.c_logistics == 5187.50
        assert b.net_realization == 68972.50

    def test_fixture_d_hard_rejections(self):
        # Sub-floor bid
        ok_floor, rej_floor, _ = check_bid_eligibility(1700.0, 1800.0, 4.5, "VERIFIED")
        assert ok_floor is False
        assert rej_floor == "BELOW_FLOOR_PRICE"

        # Low trust verified buyer
        ok_trust, rej_trust, _ = check_bid_eligibility(2000.0, 1800.0, 3.2, "VERIFIED")
        assert ok_trust is False
        assert rej_trust == "LOW_BUYER_TRUST"

        # Exceeds max split-load trips (40 / 10 = 4 > 3)
        with pytest.raises(ValueError, match="EXCEEDS_MAX_TRIPS"):
            compute_net_realization(
                quantity_qtl=40.0,
                price_per_qtl=2000.0,
                distance_km=100.0,
                tariff_per_km=15.0,
                is_backhaul=False,
                delivery_term="FOR_MANDI",
                shrinkage_rate_percent=1.5,
                buyer_trust_score=4.5,
                transporter_trust_score=4.0,
                capacity_qtl=10.0,
            )

        # Tool simulation reports rejection reasons cleanly
        sim = run_simulate_net_realization(
            crop_id="tomato",
            quantity_qtl=40.0,
            floor_price_per_qtl=1800.0,
            bids=[
                {
                    "bid_id": "b_subfloor",
                    "buyer_id": "u1",
                    "buyer_name": "Low Offer",
                    "offered_price_per_qtl": 1700.0,
                    "delivery_term": "EX_FARM",
                    "buyer_trust_snapshot": 4.5,
                    "buyer_status_snapshot": "VERIFIED",
                },
                {
                    "bid_id": "b_lowtrust",
                    "buyer_id": "u2",
                    "buyer_name": "Low Trust",
                    "offered_price_per_qtl": 2000.0,
                    "delivery_term": "EX_FARM",
                    "buyer_trust_snapshot": 3.2,
                    "buyer_status_snapshot": "VERIFIED",
                },
                {
                    "bid_id": "b_oversize",
                    "buyer_id": "u3",
                    "buyer_name": "Small Truck",
                    "offered_price_per_qtl": 2100.0,
                    "delivery_term": "FOR_MANDI",
                    "buyer_trust_snapshot": 4.5,
                    "buyer_status_snapshot": "VERIFIED",
                },
            ],
            routes=[
                {
                    "route_id": "r_tiny",
                    "transporter_id": "t1",
                    "capacity_qtl": 10.0,
                    "tariff_per_km": 15.0,
                    "declared_distance_km": 100.0,
                    "is_backhaul": False,
                    "surcharges": FIXTURE_SURCHARGES,
                }
            ],
        )
        reasons = {r["reason"] for r in sim.data.rejected_bids}
        assert {"BELOW_FLOOR_PRICE", "LOW_BUYER_TRUST", "EXCEEDS_MAX_TRIPS"}.issubset(reasons)

    def test_fixture_e_bayesian_trust_update(self):
        ratings = [5.0, 5.0, 4.0]
        rating_sum = sum(ratings)
        rating_count = len(ratings)
        assert rating_sum == 14.0
        assert rating_count == 3
        score = compute_bayesian_trust_score(rating_sum=rating_sum, rating_count=rating_count)
        assert score == 4.08

    def test_fixture_f_cold_storage_channel(self):
        c_holding = compute_holding_cost(
            quantity_qtl=40.0,
            expected_price_per_qtl=2000.0,
            hold_days=15,
            cold_rent_monthly=120.0,
            storage_shrinkage_pct_per_month=4.0,
            channel_type="COLD_STORAGE",
        )
        assert c_holding == 4000.00
        c_mandi = compute_mandi_cost(
            gross_revenue=80000.0,
            quantity_qtl=40.0,
            delivery_term="FOR_MANDI",
            channel_type="COLD_STORAGE",
        )
        assert c_mandi == 0.00


class TestAdditionalFormulaBoundaries:
    """Pure building-block checks & trust clamping [1.0, 5.0]."""

    def test_trust_scores_clamped_to_one_five_bounds(self):
        b_pen, t_pen, total = compute_trust_penalties(
            gross_revenue=80000.0,
            buyer_trust_score=0.0,        # clamped to 1.0
            transporter_trust_score=6.0,  # clamped to 5.0
            buyer_status="VERIFIED",
            delivery_term="FOR_MANDI",
        )
        # Buyer: 80000 * ((5 - 1) / 5) * 0.05 = 3200.0
        assert b_pen == 3200.0
        assert t_pen == 0.0
        assert total == 3200.0

    def test_fallback_labor_without_itemized_surcharges(self):
        cost = compute_logistics_cost(
            distance_km=100.0,
            tariff_per_km=15.0,
            is_backhaul=False,
            quantity_qtl=40.0,
        )
        assert cost == 2300.0

    def test_shrinkage_formula_precision(self):
        assert compute_gross_revenue(40.0, 2000.0) == 80000.0
        assert compute_shrinkage_cost(40.0, 100.0, 1.5, 2000.0) == 1200.0


class TestPhase25BFormulaExtensions:
    """Gate 2.5B verification: per-crop max_trips, weather multiplier, MSP_PROCUREMENT, HOLD_AMBIENT & COLD_STORAGE."""

    def test_bulk_grain_400_qtl_wheat_max_trips_override(self):
        assert resolve_max_trips(crop_id="wheat") == 10
        assert resolve_max_trips(crop_id="tomato") == 3

        # Perishable tomato 400 qtl / 60 qtl = 7 trips > 3 -> rejected
        with pytest.raises(ValueError, match="EXCEEDS_MAX_TRIPS"):
            compute_net_realization(
                quantity_qtl=400.0,
                price_per_qtl=2000.0,
                distance_km=50.0,
                tariff_per_km=15.0,
                is_backhaul=False,
                delivery_term="FOR_MANDI",
                shrinkage_rate_percent=1.5,
                buyer_trust_score=4.5,
                transporter_trust_score=4.5,
                capacity_qtl=60.0,
                crop_id="tomato",
            )

        # Bulk grain wheat 400 qtl / 60 qtl = 7 trips <= 10 -> succeeds
        b = compute_net_realization(
            quantity_qtl=400.0,
            price_per_qtl=2610.0,
            distance_km=50.0,
            tariff_per_km=15.0,
            is_backhaul=False,
            delivery_term="FOR_MANDI",
            shrinkage_rate_percent=0.05,
            buyer_trust_score=4.5,
            transporter_trust_score=4.5,
            capacity_qtl=60.0,
            crop_id="wheat",
            fee_mode="passthrough_estimate",
        )
        assert b.trips_required == 7
        assert b.dispatch_mode == "SPLIT_LOAD"
        assert "SPLIT_LOAD_REQUIRED" in b.warnings
        assert b.net_realization > 0

    def test_weather_risk_multiplier_on_transit_shrinkage(self):
        base = compute_shrinkage_cost(40.0, 100.0, 1.5, 2000.0)
        elevated = compute_shrinkage_cost(40.0, 100.0, 1.5, 2000.0, weather_risk_multiplier=Decimal("1.25"))
        assert base == 1200.00
        assert elevated == 1500.00

    def test_msp_procurement_channel_wheat_exact_decimal(self):
        msp = compute_msp_channel(
            crop_id="wheat",
            quantity_qtl=Decimal("100"),
            distance_km=Decimal("20"),
            tariff_per_km=Decimal("15"),
            capacity_qtl=Decimal("60"),
            surcharges=FIXTURE_SURCHARGES,
            is_backhaul=False,
            delivery_term="FOR_MANDI",
            transporter_trust_score=Decimal("4.5"),
            hamali_per_qtl=Decimal("15.00"),
        )
        assert isinstance(msp, MspChannelBreakdown)
        assert msp.msp_price_per_qtl == Decimal("2610.00")
        assert msp.trips_required == 2
        assert msp.gross_revenue == Decimal("261000.00")
        assert msp.c_logistics == Decimal("3200.00")
        assert msp.c_hamali == Decimal("1500.00")
        assert msp.c_mandi_cess == Decimal("0.00")
        assert msp.c_mandi_commission == Decimal("0.00")
        assert msp.buyer_penalty == Decimal("0.00")
        assert msp.c_shrinkage == Decimal("26.10")
        assert msp.transporter_penalty == Decimal("1044.00")
        assert msp.net_realization == Decimal("255229.90")
        assert msp.effective_price_per_qtl == Decimal("2552.30")

    def test_msp_non_eligible_crop_raises(self):
        with pytest.raises(ValueError, match="MSP_NOT_ELIGIBLE"):
            compute_msp_channel(crop_id="tomato", quantity_qtl=20)

    def test_hold_breakeven_ambient_wheat_90d(self):
        res = compute_hold_breakeven(
            crop_id="wheat",
            quantity_qtl=Decimal("100"),
            current_price_per_qtl=Decimal("2500.00"),
            hold_days=90,
            storage_mode="HOLD_AMBIENT",
            recent_mandi_trend_pct=Decimal("-2.50"),
        )
        assert isinstance(res, HoldBreakevenResult)
        assert res.storage_mode == "HOLD_AMBIENT"
        assert res.rent_monthly_per_qtl == Decimal("0.00")
        assert res.rent_cost == Decimal("0.00")
        assert res.interest_cost == Decimal("5547.95")
        assert res.breakeven_price_per_qtl == Decimal("2602.32")
        assert res.recent_mandi_trend_pct == Decimal("-2.50")
        assert res.is_forecast is False

    def test_hold_breakeven_ambient_rejected_for_tomato(self):
        with pytest.raises(ValueError, match="AMBIENT_STORAGE_NOT_ELIGIBLE"):
            compute_hold_breakeven(
                crop_id="tomato",
                quantity_qtl=40,
                current_price_per_qtl=1800,
                hold_days=10,
                storage_mode="HOLD_AMBIENT",
            )

    def test_hold_breakeven_cold_storage_potato_midpoint_rent(self):
        res = compute_hold_breakeven(
            crop_id="potato",
            quantity_qtl=Decimal("100"),
            current_price_per_qtl=Decimal("1500.00"),
            hold_days=30,
            storage_mode="COLD_STORAGE",
            recent_mandi_trend_pct=Decimal("4.20"),
        )
        # Catalog cold_storage_inr_qtl_mo for potato is [80, 100] -> exact midpoint 90.00
        assert res.rent_monthly_per_qtl == Decimal("90.00")
        assert res.rent_cost == Decimal("9000.00")
        assert res.interest_cost == Decimal("1109.59")
        assert res.breakeven_price_per_qtl == Decimal("1625.48")
        assert res.is_forecast is False

