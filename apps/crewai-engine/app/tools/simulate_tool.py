"""
simulate_tool.py — Shared Typed Net-Realization Simulation Tool (REST + MCP).

Evaluates DIRECT_BUYER, APMC_MANDI, and conditional COLD_STORAGE channels
deterministically using app/formulas.py, crop_catalog.json,
mandi_fee_schedules.json, routing_tools, get_mandi_prices, and
rationale_templates.json (Gate 7 grounded).
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

from app.formulas import (
    GLUT_TRIGGER_THRESHOLD,
    check_bid_eligibility,
    compute_net_realization,
    resolve_max_trips,
)
from app.grounding import render_rationale
from app.schemas import (
    MandiFeeMode,
    RecommendationCard,
    SimulateNetRealizationData,
    ToolResponse,
)
from app.tools.market_tools import fetch_mandi_prices, resolve_crop_entry
from app.tools.routing_tools import is_route_eligible_for_batch

DEFAULT_APMC_TARIFF_PER_KM = 15.0
GLUT_TRIGGER_PCT = GLUT_TRIGGER_THRESHOLD * 100.0


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(a)), 1)


def _evaluate_option(
    *,
    channel_type: str,
    channel_name: str,
    delivery_term: str,
    quantity_qtl: float,
    price_per_qtl: float,
    distance_km: float,
    tariff_per_km: float,
    capacity_qtl: float | None,
    is_backhaul: bool,
    shrinkage_rate_pct: float,
    buyer_trust: float,
    buyer_status: str,
    transporter_trust: float,
    fee_mode: MandiFeeMode | None,
    state: str,
    surcharges: dict[str, float] | None = None,
    bid_id: str | None = None,
    buyer_id: str | None = None,
    route_id: str | None = None,
    transporter_id: str | None = None,
    hold_days: int = 0,
    cold_rent_monthly: float = 0.0,
    storage_shrinkage_pct_mo: float = 0.0,
    crop_id: str | None = None,
) -> tuple[RecommendationCard | None, str | None]:
    """
    Compute deterministic RecommendationCard strictly via app/formulas.py.
    Returns (card, rejection_reason).
    """
    effective_distance = 0.0 if delivery_term == "EX_FARM" else max(0.0, float(distance_km))
    effective_backhaul = False if delivery_term == "EX_FARM" else bool(is_backhaul)

    try:
        breakdown = compute_net_realization(
            quantity_qtl=quantity_qtl,
            price_per_qtl=price_per_qtl,
            distance_km=effective_distance,
            tariff_per_km=tariff_per_km,
            is_backhaul=effective_backhaul,
            delivery_term=delivery_term,
            shrinkage_rate_percent=shrinkage_rate_pct,
            buyer_trust_score=buyer_trust,
            transporter_trust_score=transporter_trust,
            capacity_qtl=capacity_qtl,
            surcharges=surcharges,
            buyer_status=buyer_status,
            channel_type=channel_type,
            state=state,
            fee_mode=fee_mode,
            hold_days=hold_days,
            cold_rent_monthly=cold_rent_monthly,
            storage_shrinkage_pct_per_month=storage_shrinkage_pct_mo,
            crop_id=crop_id,
        )
    except ValueError as err:
        if str(err) == "EXCEEDS_MAX_TRIPS":
            return None, "EXCEEDS_MAX_TRIPS"
        raise

    if channel_type == "COLD_STORAGE":
        tpl_id = "cold_storage_hold"
    elif delivery_term == "EX_FARM":
        tpl_id = "direct_ex_farm"
    elif channel_type == "APMC_MANDI":
        tpl_id = "apmc_mandi_backhaul" if effective_backhaul else "apmc_mandi_standard"
    elif breakdown.trips_required > 1:
        tpl_id = "direct_for_mandi_split_load"
    elif effective_backhaul:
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
        "distance_km": effective_distance,
        "trips_required": breakdown.trips_required,
        "hold_days": hold_days,
        "is_backhaul": effective_backhaul,
    }
    rat = render_rationale(tpl_id, formula_vals, channel_name)

    return RecommendationCard(
        rank=1,
        channel_type=channel_type,  # type: ignore[arg-type]
        channel_name=channel_name,
        delivery_term=delivery_term,  # type: ignore[arg-type]
        mandi_fee_mode=breakdown.mandi_fee_mode,  # type: ignore[arg-type]
        statutory_note=breakdown.statutory_note,
        bid_id=bid_id,
        buyer_id=buyer_id,
        route_id=route_id,
        transporter_id=transporter_id,
        dispatch_mode=breakdown.dispatch_mode,  # type: ignore[arg-type]
        trips_required=breakdown.trips_required,
        hold_days=hold_days,
        distance_km=effective_distance,
        is_backhaul=effective_backhaul,
        gross_revenue=breakdown.gross_revenue,
        c_logistics=breakdown.c_logistics,
        c_mandi=breakdown.c_mandi,
        c_shrinkage=breakdown.c_shrinkage,
        c_holding=breakdown.c_holding,
        p_trust=breakdown.p_trust,
        buyer_penalty=breakdown.buyer_penalty,
        transporter_penalty=breakdown.transporter_penalty,
        net_realization=breakdown.net_realization,
        effective_price_per_qtl=breakdown.effective_price_per_qtl,
        rationale_template_id=rat["rationale_template_id"],
        economic_rationale=rat["economic_rationale"],
        economic_rationale_localized=rat["economic_rationale_localized"],
        warnings=list(breakdown.warnings),
    ), None


def run_simulate_net_realization(
    crop_id: str,
    quantity_qtl: float,
    floor_price_per_qtl: float = 0.0,
    state: str = "Karnataka",
    district: str = "Dharwad",
    origin_lat: float = 15.3647,
    origin_lng: float = 75.1240,
    fee_mode: MandiFeeMode | None = None,
    bids: list[dict[str, Any]] | None = None,
    routes: list[dict[str, Any]] | None = None,
    batch_id: str | None = None,
) -> ToolResponse[SimulateNetRealizationData]:
    """
    Deterministic simulation across DIRECT_BUYER, APMC_MANDI, and conditional COLD_STORAGE.
    """
    resolved_id, crop_meta = resolve_crop_entry(crop_id)
    if crop_meta:
        ph = crop_meta["post_harvest"]
        sigma = float(ph["default_sigma"])
        max_storage_days = int(ph["max_cold_storage_days"])
        rent_range = ph["cold_storage_inr_qtl_mo"]
        cold_rent = round((rent_range[0] + rent_range[1]) / 2.0, 2)
        storage_shrink = float(ph["storage_shrinkage_pct_per_month"])
    else:
        sigma = 1.0
        max_storage_days = 0
        cold_rent = 100.0
        storage_shrink = 3.0

    mandi_resp = fetch_mandi_prices(crop_id=resolved_id, state=state, district=district, fee_mode=fee_mode)
    active_fee_mode = mandi_resp.data.mandi_fee_schedule.mode

    candidate_cards: list[RecommendationCard] = []
    rejected_bids: list[dict[str, Any]] = []
    global_warnings: list[str] = []

    routes = routes or []
    bids = bids or []
    batch_loc_ctx = {"lat": origin_lat, "lng": origin_lng}

    # ── 1. DIRECT_BUYER bids ──
    for bid in bids:
        b_id = str(bid.get("bid_id") or "")
        buyer_id = str(bid.get("buyer_id") or "")
        buyer_name = str(bid.get("buyer_name") or "Direct Buyer")
        price = float(bid.get("offered_price_per_qtl") or 0.0)
        term = str(bid.get("delivery_term") or "EX_FARM")
        b_trust = float(bid.get("buyer_trust_snapshot") if bid.get("buyer_trust_snapshot") is not None else 3.5)
        b_status = str(bid.get("buyer_status_snapshot") or "PROVISIONAL")

        eligible, rej_reason, _ = check_bid_eligibility(
            offered_price_per_qtl=price,
            floor_price_per_qtl=floor_price_per_qtl,
            buyer_trust_score=b_trust,
            buyer_status=b_status,
        )
        if not eligible and rej_reason:
            rejected_bids.append({"bid_id": b_id, "buyer_id": buyer_id, "reason": rej_reason})
            continue

        if term == "EX_FARM":
            card, _ = _evaluate_option(
                channel_type="DIRECT_BUYER",
                channel_name=buyer_name,
                delivery_term="EX_FARM",
                quantity_qtl=quantity_qtl,
                price_per_qtl=price,
                distance_km=0.0,
                tariff_per_km=0.0,
                capacity_qtl=quantity_qtl,
                is_backhaul=False,
                shrinkage_rate_pct=sigma,
                buyer_trust=b_trust,
                buyer_status=b_status,
                transporter_trust=5.0,
                fee_mode=active_fee_mode,
                state=state,
                bid_id=b_id or None,
                buyer_id=buyer_id or None,
                crop_id=resolved_id,
            )
            if card:
                candidate_cards.append(card)
        else:
            matching_routes = [
                r for r in routes
                if is_route_eligible_for_batch(
                    r,
                    batch_location=batch_loc_ctx,
                    delivery_location=bid.get("delivery_location"),
                )
            ]
            if not matching_routes:
                if "NO_ELIGIBLE_TRANSPORTER_FOR_MANDI" not in global_warnings:
                    global_warnings.append("NO_ELIGIBLE_TRANSPORTER_FOR_MANDI")
                continue
            for r in matching_routes:
                r_dist = float(r.get("declared_distance_km") or r.get("distance_km") or 0.0)
                if r_dist <= 0 and bid.get("delivery_location"):
                    dloc = bid["delivery_location"]
                    if isinstance(dloc, dict) and "lat" in dloc and "lng" in dloc:
                        r_dist = _haversine_km(origin_lat, origin_lng, float(dloc["lat"]), float(dloc["lng"]))
                card, rej = _evaluate_option(
                    channel_type="DIRECT_BUYER",
                    channel_name=buyer_name,
                    delivery_term="FOR_MANDI",
                    quantity_qtl=quantity_qtl,
                    price_per_qtl=price,
                    distance_km=r_dist or 50.0,
                    tariff_per_km=float(r.get("tariff_per_km") or DEFAULT_APMC_TARIFF_PER_KM),
                    capacity_qtl=float(r.get("capacity_qtl") or 40.0),
                    is_backhaul=bool(r.get("is_backhaul", False)),
                    shrinkage_rate_pct=sigma,
                    buyer_trust=b_trust,
                    buyer_status=b_status,
                    transporter_trust=float(r.get("transporter_trust_snapshot") or 4.0),
                    fee_mode=active_fee_mode,
                    state=state,
                    surcharges=r.get("surcharges"),
                    bid_id=b_id or None,
                    buyer_id=buyer_id or None,
                    route_id=r.get("route_id"),
                    transporter_id=r.get("transporter_id"),
                    crop_id=resolved_id,
                )
                if card:
                    candidate_cards.append(card)
                elif rej:
                    rejected_bids.append({"bid_id": b_id, "route_id": r.get("route_id"), "reason": rej})

    # ── 2. APMC_MANDI Comparison Anchor ──
    best_mandi_name = mandi_resp.data.best_mandi or f"{district} APMC"
    mandi_entry = mandi_resp.data.mandis.get(best_mandi_name) if mandi_resp.data.mandis else None
    mandi_price = float(mandi_entry.modal_price if mandi_entry else 2000.0)
    mandi_dist = 25.0
    if mandi_entry and mandi_entry.lat is not None and mandi_entry.lng is not None:
        mandi_dist = max(10.0, _haversine_km(origin_lat, origin_lng, mandi_entry.lat, mandi_entry.lng))

    max_allowed_trips = resolve_max_trips(crop_id=resolved_id)
    best_route = None
    for r in routes:
        cap = float(r.get("capacity_qtl") or 40.0)
        if math.ceil(quantity_qtl / max(cap, 1.0)) <= max_allowed_trips:
            best_route = r
            break

    apmc_card, _ = _evaluate_option(
        channel_type="APMC_MANDI",
        channel_name=f"{best_mandi_name} APMC Mandi",
        delivery_term="FOR_MANDI",
        quantity_qtl=quantity_qtl,
        price_per_qtl=mandi_price,
        distance_km=float(best_route.get("declared_distance_km") or mandi_dist) if best_route else mandi_dist,
        tariff_per_km=float(best_route.get("tariff_per_km") or DEFAULT_APMC_TARIFF_PER_KM) if best_route else DEFAULT_APMC_TARIFF_PER_KM,
        capacity_qtl=float(best_route.get("capacity_qtl") or quantity_qtl) if best_route else quantity_qtl,
        is_backhaul=bool(best_route.get("is_backhaul", False)) if best_route else False,
        shrinkage_rate_pct=sigma,
        buyer_trust=5.0,
        buyer_status="VERIFIED",
        transporter_trust=float(best_route.get("transporter_trust_snapshot") or 4.5) if best_route else 4.5,
        fee_mode=active_fee_mode,
        state=state,
        surcharges=best_route.get("surcharges") if best_route else None,
        route_id=best_route.get("route_id") if best_route else None,
        transporter_id=best_route.get("transporter_id") if best_route else None,
        crop_id=resolved_id,
    )
    if apmc_card:
        candidate_cards.append(apmc_card)

    # ── 3. Conditional COLD_STORAGE Channel ──
    best_immediate_eff = max((c.effective_price_per_qtl for c in candidate_cards), default=0.0)
    glut_triggered = mandi_resp.data.glut_detected or mandi_resp.data.max_wow_drop_pct >= GLUT_TRIGGER_PCT
    below_floor = floor_price_per_qtl > 0 and best_immediate_eff < floor_price_per_qtl
    if max_storage_days >= 21 and (glut_triggered or below_floor):
        hold_days = min(30, max_storage_days)
        expected_recovery_price = round(max(mandi_price * 1.18, floor_price_per_qtl or mandi_price * 1.18), 2)
        cs_card, _ = _evaluate_option(
            channel_type="COLD_STORAGE",
            channel_name=f"{district} Cold Storage Hold",
            delivery_term="FOR_MANDI",
            quantity_qtl=quantity_qtl,
            price_per_qtl=expected_recovery_price,
            distance_km=15.0,
            tariff_per_km=DEFAULT_APMC_TARIFF_PER_KM,
            capacity_qtl=quantity_qtl,
            is_backhaul=False,
            shrinkage_rate_pct=sigma,
            buyer_trust=5.0,
            buyer_status="VERIFIED",
            transporter_trust=4.5,
            fee_mode=active_fee_mode,
            state=state,
            hold_days=hold_days,
            cold_rent_monthly=cold_rent,
            storage_shrinkage_pct_mo=storage_shrink,
        )
        if cs_card:
            candidate_cards.append(cs_card)

    candidate_cards.sort(key=lambda c: c.net_realization, reverse=True)
    for idx, card in enumerate(candidate_cards, start=1):
        card.rank = idx

    return ToolResponse[SimulateNetRealizationData](
        tool_name="simulate_net_realization",
        source="formulas_deterministic_v2",
        fetched_at=_now_utc_iso(),
        is_fallback=mandi_resp.is_fallback,
        attribution="Deterministic Python formulas.py + Karnataka APMC Schedule",
        data=SimulateNetRealizationData(
            batch_id=batch_id,
            crop_id=resolved_id,
            quantity_qtl=quantity_qtl,
            fee_mode=active_fee_mode,
            recommendations=candidate_cards,
            rejected_bids=rejected_bids,
            warnings=global_warnings,
        ),
    )
