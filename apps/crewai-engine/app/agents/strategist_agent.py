"""
strategist_agent.py — Lead Economic Strategist Agent (Agent 3 of 3)

Spec v2.1 §§ 1.3–1.6, 3.3:
  - allow_delegation = True
  - Evaluates DIRECT_BUYER, APMC_MANDI, and conditional COLD_STORAGE combinations
  - Passes each combination into deterministic formulas.py wrappers
  - Returns full v2.1 RecommendationCard schema ranked by Net Realization
"""

from __future__ import annotations

from crewai import Agent, Task

from app.tools.strategy_tools import compute_channel_economics, rank_channels


def create_strategist_agent(llm) -> Agent:
    """Create the Lead Economic Strategist Agent (thinking_level='high')."""
    return Agent(
        role="Lead Economic Strategist",
        goal=(
            "Determine the optimal sales channel for the farmer's crop batch across "
            "DIRECT_BUYER, APMC_MANDI, and conditional COLD_STORAGE channels by evaluating "
            "every viable bid-route combination with 'Compute Channel Economics' and "
            "'Rank Channels By Net Realization'. Never compute rupee figures yourself."
        ),
        backstory=(
            "You are the chief agricultural economist at KisaanSaathi, responsible "
            "for the final recommendation that directly impacts farmer livelihoods. "
            "You combine market intelligence and logistics data to evaluate every "
            "possible sales channel with statutory transparency under Karnataka APMC law "
            "and Gate-7 numeric grounding."
        ),
        tools=[compute_channel_economics, rank_channels],
        llm=llm,
        allow_delegation=False,
        verbose=True,
    )


def create_strategist_task(
    agent: Agent,
    batch_id: str,
    crop: str,
    quantity_qtl: float,
    min_price_per_qtl: float,
    shrinkage_rate_percent: float,
    fee_mode: str = "karnataka_statutory",
    state: str = "Karnataka",
) -> Task:
    """Create the Strategist Task producing v2.1 RecommendationCard[] JSON."""
    return Task(
        description=(
            f"Produce the final ranked ai_recommendations for batch '{batch_id}' "
            f"({quantity_qtl} qtl of {crop}, floor price Rs {min_price_per_qtl}/qtl, "
            f"state={state}, fee_mode={fee_mode}).\n\n"
            "Steps:\n"
            "1. Evaluate ALL viable channels from previous agents' outputs:\n"
            "   - DIRECT_BUYER: each eligible buyer bid. For EX_FARM bids, distance_km=0, "
            "tariff_per_km=0, transporter_id='null', transporter_trust_score=5.0. "
            "For FOR_MANDI bids, pair with each transporter route <= 3 split-load trips.\n"
            "   - APMC_MANDI: benchmark modal price from modal_prices paired with best eligible route.\n"
            "   - COLD_STORAGE: include when max_cold_storage_days >= 21 and either glut_detected is true "
            "or best immediate effective price < floor price.\n\n"
            "2. For EACH combination, call 'Compute Channel Economics' with:\n"
            f"   - quantity_qtl={quantity_qtl}, shrinkage_rate_percent={shrinkage_rate_percent}\n"
            f"   - fee_mode='{fee_mode}', state='{state}'\n"
            "   - bid_id, route_id, capacity_qtl, buyer_status, is_backhaul, distance_km, tariff_per_km.\n\n"
            "3. Call 'Rank Channels By Net Realization' with the JSON array of computed results.\n\n"
            "CRITICAL RULES:\n"
            "- NEVER compute rupee numbers yourself.\n"
            "- NEVER drop any numeric or localized field produced by the tools.\n"
            "- Return ONLY the raw JSON array."
        ),
        expected_output=(
            "A valid JSON array of v2.1 RecommendationCard objects sorted descending by net_realization, "
            "containing: rank, channel_type, channel_name, delivery_term, mandi_fee_mode, statutory_note, "
            "bid_id, buyer_id, route_id, transporter_id, dispatch_mode, trips_required, distance_km, "
            "is_backhaul, gross_revenue, c_logistics, c_mandi, c_shrinkage, c_holding, p_trust, "
            "buyer_penalty, transporter_penalty, net_realization, effective_price_per_qtl, "
            "rationale_template_id, economic_rationale, economic_rationale_localized, warnings."
        ),
        agent=agent,
    )
