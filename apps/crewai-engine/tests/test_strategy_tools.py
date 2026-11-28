"""
test_strategy_tools.py — Unit tests for v2.1 strategy tools & Gate 7 grounding.
"""

import json

from app.schemas import RecommendationCard
from app.tools.strategy_tools import compute_channel_economics, rank_channels


class TestComputeChannelEconomics:
    """Test the channel economics computation wrapper with KA statutory & passthrough modes."""

    def test_karnataka_statutory_scenario(self):
        result = json.loads(compute_channel_economics.run(
            quantity_qtl=40.0,
            price_per_qtl=2000.0,
            distance_km=100.0,
            tariff_per_km=15.0,
            is_backhaul=False,
            delivery_term="FOR_MANDI",
            shrinkage_rate_percent=1.5,
            buyer_trust_score=4.5,
            transporter_trust_score=4.0,
            channel_type="APMC_MANDI",
            channel_name="Hubballi (Amaragol)",
            buyer_id="null",
            transporter_id="uid_321",
            fee_mode="karnataka_statutory",
        ))

        assert result["gross_revenue"] == 80000.0
        assert result["c_logistics"] == 2300.0
        assert result["c_mandi"] == 600.0
        assert result["c_shrinkage"] == 1200.0
        assert result["p_trust"] == 640.0  # Regulated APMC buyer=5.0 (0), transporter=4.0 (640)
        assert result["net_realization"] == 75260.0
        assert result["mandi_fee_mode"] == "karnataka_statutory"
        assert result["buyer_id"] is None
        assert result["transporter_id"] == "uid_321"
        assert "kn" in result["economic_rationale_localized"]

    def test_passthrough_mode_scenario(self):
        result = json.loads(compute_channel_economics.run(
            quantity_qtl=40.0,
            price_per_qtl=2000.0,
            distance_km=100.0,
            tariff_per_km=15.0,
            is_backhaul=False,
            delivery_term="FOR_MANDI",
            shrinkage_rate_percent=1.5,
            buyer_trust_score=4.5,
            transporter_trust_score=4.0,
            channel_type="DIRECT_BUYER",
            channel_name="Solapur Buyer",
            buyer_id="b1",
            transporter_id="uid_321",
            fee_mode="passthrough_estimate",
        ))

        assert result["c_mandi"] == 3600.0
        assert result["p_trust"] == 1040.0
        assert result["net_realization"] == 71860.0

    def test_ex_farm_no_mandi_or_transport_cost(self):
        result = json.loads(compute_channel_economics.run(
            quantity_qtl=40.0,
            price_per_qtl=1800.0,
            distance_km=100.0,
            tariff_per_km=15.0,
            is_backhaul=True,
            delivery_term="EX_FARM",
            shrinkage_rate_percent=1.5,
            buyer_trust_score=4.0,
            transporter_trust_score=4.0,
            channel_type="DIRECT_BUYER",
            channel_name="Test Buyer",
            buyer_id="uid_456",
            transporter_id="null",
        ))

        assert result["c_mandi"] == 0.0
        assert result["c_logistics"] == 0.0
        assert result["c_shrinkage"] == 0.0
        assert result["delivery_term"] == "EX_FARM"
        assert result["dispatch_mode"] == "FARMGATE_PICKUP"
        assert result["transporter_id"] is None


class TestRankChannels:
    """Test the ranking tool and v2.1 field preservation."""

    def test_ranks_by_net_realization_descending(self):
        channels = [
            {
                "channel_type": "APMC_MANDI",
                "channel_name": "Low",
                "net_realization": 50000.0,
                "effective_price_per_qtl": 1250.0,
                "gross_revenue": 80000.0,
                "c_logistics": 2000.0,
                "c_mandi": 600.0,
                "c_shrinkage": 1000.0,
                "p_trust": 500.0,
                "delivery_term": "FOR_MANDI",
                "buyer_id": None,
                "transporter_id": "t1",
            },
            {
                "channel_type": "DIRECT_BUYER",
                "channel_name": "High",
                "net_realization": 70000.0,
                "effective_price_per_qtl": 1750.0,
                "gross_revenue": 80000.0,
                "c_logistics": 0.0,
                "c_mandi": 0.0,
                "c_shrinkage": 0.0,
                "p_trust": 200.0,
                "delivery_term": "EX_FARM",
                "buyer_id": "b1",
                "transporter_id": None,
            },
        ]
        result = json.loads(rank_channels.run(channel_results_json=json.dumps(channels)))

        assert len(result) == 2
        assert result[0]["rank"] == 1
        assert result[0]["channel_name"] == "High"
        assert result[0]["net_realization"] == 70000.0
        assert result[1]["rank"] == 2
        assert result[1]["channel_name"] == "Low"

    def test_output_has_all_required_v2_fields(self):
        channels = [
            {
                "channel_type": "APMC_MANDI",
                "channel_name": "Test",
                "net_realization": 60000.0,
                "effective_price_per_qtl": 1500.0,
                "gross_revenue": 80000.0,
                "c_logistics": 2000.0,
                "c_mandi": 600.0,
                "c_shrinkage": 1000.0,
                "p_trust": 500.0,
                "delivery_term": "FOR_MANDI",
                "buyer_id": None,
                "transporter_id": "t1",
            },
        ]
        result = json.loads(rank_channels.run(channel_results_json=json.dumps(channels)))

        required_fields = {
            "rank",
            "channel_type",
            "channel_name",
            "delivery_term",
            "mandi_fee_mode",
            "gross_revenue",
            "c_logistics",
            "c_mandi",
            "c_shrinkage",
            "c_holding",
            "p_trust",
            "net_realization",
            "effective_price_per_qtl",
            "rationale_template_id",
            "economic_rationale",
            "economic_rationale_localized",
        }
        assert required_fields.issubset(result[0].keys())

    def test_empty_array(self):
        result = json.loads(rank_channels.run(channel_results_json="[]"))
        assert result == []

    def test_cold_storage_delivery_term_normalized_for_schema(self):
        computed = json.loads(compute_channel_economics.run(
            quantity_qtl=40.0,
            price_per_qtl=2600.0,
            distance_km=15.0,
            tariff_per_km=15.0,
            is_backhaul=False,
            delivery_term="COLD_STORAGE",
            shrinkage_rate_percent=1.5,
            buyer_trust_score=5.0,
            transporter_trust_score=4.5,
            channel_type="COLD_STORAGE",
            channel_name="State Cold Storage Kolar",
            buyer_id="null",
            transporter_id="null",
            hold_days=21,
            cold_rent_monthly=140.0,
            storage_shrinkage_pct_per_month=3.0,
        ))
        assert computed["delivery_term"] == "FOR_MANDI"
        ranked = json.loads(rank_channels.run(channel_results_json=json.dumps([computed])))
        card = RecommendationCard.model_validate(ranked[0])
        assert card.channel_type == "COLD_STORAGE"
        assert card.delivery_term == "FOR_MANDI"
