"""
strategy_tools.py — CrewAI Tools for the Lead Economic Strategist Agent.

Spec Sections 1.1–1.5 & Gate 7:
  1. compute_channel_economics — Calls formulas.py + renders Gate 7 localized rationale
  2. rank_channels             — Sorts all computed channels by Net Realization
"""

from __future__ import annotations

import json
from typing import Any

from crewai.tools import tool

from app.formulas import compute_net_realization
from app.grounding import render_rationale


def _normalize_delivery_term(delivery_term: str | None) -> str:
    """Normalize LLM-supplied delivery terms to the v2.1 enum ('EX_FARM' | 'FOR_MANDI')."""
    return "EX_FARM" if str(delivery_term or "").strip().upper() == "EX_FARM" else "FOR_MANDI"


@tool("Compute Channel Economics")
def compute_channel_economics(
    quantity_qtl: float,
    price_per_qtl: float,
    distance_km: float,
    tariff_per_km: float,
    is_backhaul: bool,
    delivery_term: str,
    shrinkage_rate_percent: float,
    buyer_trust_score: float,
    transporter_trust_score: float,
    channel_type: str,
    channel_name: str,
    buyer_id: str,
    transporter_id: str,
    capacity_qtl: float = 0.0,
    buyer_status: str = "VERIFIED",
    fee_mode: str = "karnataka_statutory",
    state: str = "Karnataka",
    bid_id: str = "null",
    route_id: str = "null",
    hold_days: int = 0,
    cold_rent_monthly: float = 0.0,
    storage_shrinkage_pct_per_month: float = 0.0,
) -> str:
    """
    Compute the full economic breakdown for a single sales channel option.
    Calls deterministic formulas.py and produces Gate-7 grounded rationales.
    """
    cap = capacity_qtl if capacity_qtl > 0 else None
    normalized_term = _normalize_delivery_term(delivery_term)
    try:
        breakdown = compute_net_realization(
            quantity_qtl=quantity_qtl,
            price_per_qtl=price_per_qtl,
            distance_km=distance_km,
            tariff_per_km=tariff_per_km,
            is_backhaul=is_backhaul,
            delivery_term=normalized_term,
            shrinkage_rate_percent=shrinkage_rate_percent,
            buyer_trust_score=buyer_trust_score,
            transporter_trust_score=transporter_trust_score,
            capacity_qtl=cap,
            buyer_status=buyer_status,
            channel_type=channel_type,
            state=state,
            fee_mode=fee_mode,
            hold_days=hold_days,
            cold_rent_monthly=cold_rent_monthly,
            storage_shrinkage_pct_per_month=storage_shrinkage_pct_per_month,
        )
    except ValueError as exc:
        return json.dumps({"rejected": True, "reason": str(exc)})

    eff_dist = 0.0 if normalized_term == "EX_FARM" else max(0.0, float(distance_km))
    eff_backhaul = False if normalized_term == "EX_FARM" else bool(is_backhaul)

    if channel_type == "COLD_STORAGE":
        tpl_id = "cold_storage_hold"
    elif normalized_term == "EX_FARM":
        tpl_id = "direct_ex_farm"
    elif channel_type == "APMC_MANDI":
        tpl_id = "apmc_mandi_backhaul" if eff_backhaul else "apmc_mandi_standard"
    elif breakdown.trips_required > 1:
        tpl_id = "direct_for_mandi_split_load"
    elif eff_backhaul:
        tpl_id = "direct_for_mandi_backhaul"
    else:
        tpl_id = "direct_for_mandi_standard"

    formula_vals = {
        "net_realization": breakdown.net_realization,
        "effective_price_per_qtl": breakdown.effective_price_per_qtl,
        "c_logistics": breakdown.c_logistics,
        "c_mandi": breakdown.c_mandi,
        "c_shrinkage": breakdown.c_shrinkage,
        "c_holding": breakdown.c_holding,
        "p_trust": breakdown.p_trust,
        "distance_km": eff_dist,
        "trips_required": breakdown.trips_required,
        "hold_days": hold_days,
        "is_backhaul": eff_backhaul,
    }
    rat = render_rationale(tpl_id, formula_vals, channel_name)

    result = {
        "channel_type": channel_type,
        "channel_name": channel_name,
        "delivery_term": normalized_term,
        "mandi_fee_mode": breakdown.mandi_fee_mode,
        "statutory_note": breakdown.statutory_note,
        "bid_id": bid_id if bid_id and bid_id != "null" else None,
        "buyer_id": buyer_id if buyer_id and buyer_id != "null" else None,
        "route_id": route_id if route_id and route_id != "null" else None,
        "transporter_id": transporter_id if transporter_id and transporter_id != "null" else None,
        "dispatch_mode": breakdown.dispatch_mode,
        "trips_required": breakdown.trips_required,
        "hold_days": hold_days,
        "distance_km": eff_dist,
        "is_backhaul": eff_backhaul,
        "gross_revenue": breakdown.gross_revenue,
        "c_logistics": breakdown.c_logistics,
        "c_mandi": breakdown.c_mandi,
        "c_shrinkage": breakdown.c_shrinkage,
        "c_holding": breakdown.c_holding,
        "p_trust": breakdown.p_trust,
        "buyer_penalty": breakdown.buyer_penalty,
        "transporter_penalty": breakdown.transporter_penalty,
        "net_realization": breakdown.net_realization,
        "effective_price_per_qtl": breakdown.effective_price_per_qtl,
        "rationale_template_id": rat["rationale_template_id"],
        "economic_rationale": rat["economic_rationale"],
        "economic_rationale_localized": rat["economic_rationale_localized"],
        "warnings": list(breakdown.warnings),
    }

    return json.dumps(result, indent=2)


@tool("Rank Channels By Net Realization")
def rank_channels(channel_results_json: str) -> str:
    """
    Take a JSON array of channel economic results and rank them by
    Net Realization (highest first). Preserves Gate-7 grounded templates.
    """
    try:
        channels: list[dict[str, Any]] = json.loads(channel_results_json)
    except json.JSONDecodeError:
        return json.dumps({"error": "Invalid JSON input for ranking"})

    valid = [c for c in channels if isinstance(c, dict) and not c.get("rejected")]
    if not valid:
        return json.dumps([])

    sorted_channels = sorted(
        valid,
        key=lambda c: float(c.get("net_realization", 0.0)),
        reverse=True,
    )

    ranked: list[dict[str, Any]] = []
    for i, ch in enumerate(sorted_channels, start=1):
        rationale = ch.get("economic_rationale")
        if not rationale:
            tpl_id = ch.get("rationale_template_id") or (
                "direct_ex_farm" if ch.get("delivery_term") == "EX_FARM" else "direct_for_mandi_standard"
            )
            rat = render_rationale(
                tpl_id,
                {
                    "net_realization": ch.get("net_realization", 0.0),
                    "effective_price_per_qtl": ch.get("effective_price_per_qtl", 0.0),
                    "c_logistics": ch.get("c_logistics", 0.0),
                    "c_mandi": ch.get("c_mandi", 0.0),
                    "c_shrinkage": ch.get("c_shrinkage", 0.0),
                    "c_holding": ch.get("c_holding", 0.0),
                    "p_trust": ch.get("p_trust", 0.0),
                    "distance_km": ch.get("distance_km", 0.0),
                    "trips_required": ch.get("trips_required", 1),
                    "hold_days": ch.get("hold_days", 0),
                    "is_backhaul": ch.get("is_backhaul", False),
                },
                str(ch.get("channel_name", "Unknown")),
            )
            ch["rationale_template_id"] = rat["rationale_template_id"]
            ch["economic_rationale"] = rat["economic_rationale"]
            ch["economic_rationale_localized"] = rat["economic_rationale_localized"]

        ranked.append({
            "rank": i,
            "channel_type": ch.get("channel_type", "DIRECT_BUYER"),
            "channel_name": ch.get("channel_name", "Unknown"),
            "delivery_term": _normalize_delivery_term(ch.get("delivery_term")),
            "mandi_fee_mode": ch.get("mandi_fee_mode", "karnataka_statutory"),
            "statutory_note": ch.get("statutory_note", ""),
            "bid_id": ch.get("bid_id"),
            "buyer_id": ch.get("buyer_id"),
            "route_id": ch.get("route_id"),
            "transporter_id": ch.get("transporter_id"),
            "dispatch_mode": ch.get("dispatch_mode", "SINGLE_TRIP"),
            "trips_required": int(ch.get("trips_required", 1)),
            "hold_days": int(ch.get("hold_days", 0)),
            "distance_km": float(ch.get("distance_km", 0.0)),
            "is_backhaul": bool(ch.get("is_backhaul", False)),
            "gross_revenue": float(ch.get("gross_revenue", 0.0)),
            "c_logistics": float(ch.get("c_logistics", 0.0)),
            "c_mandi": float(ch.get("c_mandi", 0.0)),
            "c_shrinkage": float(ch.get("c_shrinkage", 0.0)),
            "c_holding": float(ch.get("c_holding", 0.0)),
            "p_trust": float(ch.get("p_trust", 0.0)),
            "buyer_penalty": float(ch.get("buyer_penalty", 0.0)),
            "transporter_penalty": float(ch.get("transporter_penalty", 0.0)),
            "net_realization": float(ch.get("net_realization", 0.0)),
            "effective_price_per_qtl": float(ch.get("effective_price_per_qtl", 0.0)),
            "rationale_template_id": ch.get("rationale_template_id", "direct_ex_farm"),
            "economic_rationale": ch["economic_rationale"],
            "economic_rationale_localized": ch.get("economic_rationale_localized", {}),
            "warnings": ch.get("warnings", []),
        })

    return json.dumps(ranked, indent=2, ensure_ascii=False)
