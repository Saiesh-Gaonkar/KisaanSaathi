"""
test_grounding.py — Gate 7: Numeric Grounding & Template Audit (Spec v2.1 §4).

Verifies:
  - 100% of all 7 templates in data/rationale_templates.json across all 4 languages
    (en, kn, hi, mr) pass verify_numeric_grounding() when populated by formulas.py.
  - Sample multi-tool advisory answers pass grounding_passed == True.
  - Any hallucinated/ungrounded number reliably fails grounding_passed == False.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.formulas import compute_net_realization
from app.grounding import render_rationale, verify_numeric_grounding
from app.tools.simulate_tool import run_simulate_net_realization

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def test_gate7_all_templates_all_languages_ground_against_formulas():
    with open(DATA_DIR / "rationale_templates.json", encoding="utf-8") as f:
        templates = json.load(f)

    # Generate formula-backed numeric scenarios covering every template type
    surcharges = {"cleaning_charge": 300.0, "labour_charge": 600.0, "maintenance_charge": 400.0}

    scen_backhaul = compute_net_realization(
        quantity_qtl=40.0,
        price_per_qtl=2000.0,
        distance_km=98.0,
        tariff_per_km=15.0,
        is_backhaul=True,
        delivery_term="FOR_MANDI",
        shrinkage_rate_percent=1.5,
        buyer_trust_score=4.5,
        transporter_trust_score=4.0,
        capacity_qtl=60.0,
        surcharges=surcharges,
    )
    scen_ex_farm = compute_net_realization(
        quantity_qtl=40.0,
        price_per_qtl=1950.0,
        distance_km=0.0,
        tariff_per_km=0.0,
        is_backhaul=False,
        delivery_term="EX_FARM",
        shrinkage_rate_percent=1.5,
        buyer_trust_score=3.5,
        transporter_trust_score=5.0,
        buyer_status="PROVISIONAL",
    )
    scen_split = compute_net_realization(
        quantity_qtl=40.0,
        price_per_qtl=2000.0,
        distance_km=100.0,
        tariff_per_km=15.0,
        is_backhaul=False,
        delivery_term="FOR_MANDI",
        shrinkage_rate_percent=1.5,
        buyer_trust_score=4.5,
        transporter_trust_score=4.0,
        capacity_qtl=25.0,
        surcharges=surcharges,
    )
    scen_cold = compute_net_realization(
        quantity_qtl=40.0,
        price_per_qtl=2000.0,
        distance_km=15.0,
        tariff_per_km=15.0,
        is_backhaul=False,
        delivery_term="FOR_MANDI",
        shrinkage_rate_percent=0.3,
        buyer_trust_score=5.0,
        transporter_trust_score=4.5,
        channel_type="COLD_STORAGE",
        hold_days=30,
        cold_rent_monthly=82.5,
        storage_shrinkage_pct_per_month=2.0,
    )

    contexts = {
        "direct_for_mandi_backhaul": (scen_backhaul, 98.0, 0, True),
        "direct_ex_farm": (scen_ex_farm, 0.0, 0, False),
        "direct_for_mandi_standard": (scen_split, 100.0, 0, False),
        "direct_for_mandi_split_load": (scen_split, 100.0, 0, False),
        "apmc_mandi_backhaul": (scen_backhaul, 98.0, 0, True),
        "apmc_mandi_standard": (scen_split, 100.0, 0, False),
        "cold_storage_hold": (scen_cold, 15.0, 30, False),
    }

    assert set(contexts.keys()) == set(templates.keys())

    for tpl_id, (bd, dist, hold_days, is_bh) in contexts.items():
        vals = {
            "net_realization": bd.net_realization,
            "effective_price_per_qtl": bd.effective_price_per_qtl,
            "c_logistics": bd.c_logistics,
            "c_mandi": bd.c_mandi,
            "c_shrinkage": bd.c_shrinkage,
            "c_holding": bd.c_holding,
            "p_trust": bd.p_trust,
            "distance_km": dist,
            "trips_required": bd.trips_required,
            "hold_days": hold_days,
            "is_backhaul": is_bh,
        }
        rendered = render_rationale(tpl_id, vals, "Belagavi FreshMart")
        assert rendered["grounding_passed"] is True
        assert set(rendered["economic_rationale_localized"].keys()) == {"kn", "hi", "mr"}


def test_gate7_advisory_and_simulation_cards_pass_grounding():
    sim = run_simulate_net_realization(
        crop_id="onion",
        quantity_qtl=40.0,
        floor_price_per_qtl=1800.0,
        bids=[
            {
                "bid_id": "b1",
                "buyer_id": "buyer_1",
                "buyer_name": "FreshMart",
                "offered_price_per_qtl": 2000.0,
                "delivery_term": "EX_FARM",
                "buyer_trust_snapshot": 4.5,
                "buyer_status_snapshot": "VERIFIED",
            }
        ],
        routes=[
            {
                "route_id": "r1",
                "transporter_id": "t1",
                "capacity_qtl": 60.0,
                "declared_distance_km": 98.0,
                "tariff_per_km": 15.0,
                "is_backhaul": True,
                "surcharges": {"cleaning_charge": 300, "labour_charge": 600, "maintenance_charge": 400},
                "transporter_trust_snapshot": 4.5,
            }
        ],
    )
    for card in sim.data.recommendations:
        card_dict = card.model_dump()
        if card.is_backhaul:
            card_dict["backhaul_discount_pct"] = 27.5
        texts = [card.economic_rationale] + list(card.economic_rationale_localized.values())
        report = verify_numeric_grounding(texts, card_dict, ignore_substrings=[card.channel_name])
        assert report.grounding_passed is True, report.details

    # Advisory prose grounded against weather/mandi tool_outputs
    tool_outputs = [
        {"tool_name": "get_weather", "data": {"rain_prob_12h_pct": 18.0, "temp_max_c": 31.2}},
        {"tool_name": "get_mandi_prices", "data": {"best_modal_price": 2400.0}},
    ]
    good_advisory = "Rain probability in next 12h is 18.0% with 31.2°C high; Hubballi modal price is Rs 2400/qtl."
    assert verify_numeric_grounding(good_advisory, tool_outputs).grounding_passed is True


def test_gate7_hallucinated_number_fails_audit():
    tool_outputs = [{"best_modal_price": 2400.0, "net_realization": 74772.50}]
    bad_advisory = "Mandi price jumped to Rs 3150/qtl yielding Rs 98000 net!"
    report = verify_numeric_grounding(bad_advisory, tool_outputs)
    assert report.grounding_passed is False
    assert 3150.0 in report.ungrounded_numbers
    assert 98000.0 in report.ungrounded_numbers
