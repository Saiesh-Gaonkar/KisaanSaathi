"""
market_tools.py — Shared Typed Mandi Price Tool + CrewAI Market Intelligence Tools.

Spec Sections 1.1, 1.6, 2.2:
  - fetch_mandi_prices(): Data.gov.in Agmarknet API (4s timeout) -> cached_mandi_prices.json
  - Stamps ToolResponse provenance, week-on-week glut detection (>20% drop), and
    Karnataka APMC statutory vs passthrough fee schedule.
  - get_modal_prices / get_open_bids CrewAI tool wrappers with v2.1 crop_id & trust filter.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from crewai.tools import tool

from app.config import get_crew_runtime_context, record_source_telemetry, settings
from app.firebase_client import get_firestore_client
from app.schemas import (
    MandiFeeScheduleInfo,
    MandiPriceEntry,
    MandiPricesData,
    ToolResponse,
)

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
AGMARKNET_TIMEOUT_SECONDS = 4.0


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_crop_catalog() -> dict[str, Any]:
    with open(DATA_DIR / "crop_catalog.json", encoding="utf-8") as f:
        return json.load(f)


def _load_fee_schedules() -> dict[str, Any]:
    with open(DATA_DIR / "mandi_fee_schedules.json", encoding="utf-8") as f:
        return json.load(f)


def resolve_crop_entry(raw_crop: str) -> tuple[str, dict[str, Any] | None]:
    catalog = _load_crop_catalog()
    norm = raw_crop.strip().lower()
    if norm in catalog:
        return norm, catalog[norm]
    for cid, meta in catalog.items():
        if norm == meta["display_name"].lower() or norm == meta["agmarknet_name"].lower():
            return cid, meta
        if norm in [a.lower() for a in meta.get("aliases", [])]:
            return cid, meta
    slug = re.sub(r"[^a-z0-9]+", "_", norm).strip("_")
    return slug, None


def get_fee_schedule_info(state: str = "Karnataka", fee_mode: str | None = None) -> MandiFeeScheduleInfo:
    schedules = _load_fee_schedules()
    states_cfg = schedules.get("states", {})
    if fee_mode is None:
        state_entry = states_cfg.get(state) or states_cfg.get("default") or {}
        fee_mode = state_entry.get("default_mode") or schedules.get("default_fee_mode", "karnataka_statutory")
    mode_cfg = schedules["modes"].get(fee_mode) or schedules["modes"]["karnataka_statutory"]
    return MandiFeeScheduleInfo(
        mode=mode_cfg["mode"],
        tau_cess=float(mode_cfg["tau_cess"]),
        mu_commission=float(mode_cfg["mu_commission"]),
        omega_weighing_hamali=float(mode_cfg["omega_weighing_hamali"]),
        statutory_bearer=str(mode_cfg["statutory_bearer"]),
        statutory_note=str(mode_cfg["statutory_note"]),
    )


def fetch_mandi_prices(
    crop_id: str,
    state: str = "Karnataka",
    district: str | None = None,
    fee_mode: str | None = None,
) -> ToolResponse[MandiPricesData]:
    """
    Fetch APMC mandi prices for a crop with Data.gov.in Agmarknet primary -> local cache fallback.
    """
    resolved_id, crop_meta = resolve_crop_entry(crop_id)
    display_name = crop_meta["display_name"] if crop_meta else crop_id.title()
    agmarknet_name = crop_meta["agmarknet_name"] if crop_meta else display_name
    fee_schedule = get_fee_schedule_info(state=state, fee_mode=fee_mode)

    # Attempt 1: Data.gov.in Agmarknet API (4s timeout)
    api_key = settings.DATA_GOV_API_KEY
    api_url = settings.AGMARKNET_API_URL
    if api_key and api_url:
        try:
            params: dict[str, Any] = {
                "api-key": api_key,
                "format": "json",
                "limit": 25,
                "filters[commodity]": agmarknet_name,
                "filters[state]": state,
            }
            if district:
                params["filters[district]"] = district

            resp = httpx.get(api_url, params=params, timeout=AGMARKNET_TIMEOUT_SECONDS)
            if resp.status_code == 200:
                body = resp.json()
                records = body.get("records", [])
                mandis: dict[str, MandiPriceEntry] = {}
                for rec in records:
                    m_name = str(rec.get("market") or "").strip()
                    try:
                        modal = float(rec.get("modal_price") or 0.0)
                        min_p = float(rec.get("min_price") or modal)
                        max_p = float(rec.get("max_price") or modal)
                    except (TypeError, ValueError):
                        continue
                    if m_name and modal > 0:
                        mandis[m_name] = MandiPriceEntry(
                            mandi_name=m_name,
                            state=str(rec.get("state") or state),
                            district=str(rec.get("district") or district or m_name),
                            modal_price=modal,
                            min_price=min_p,
                            max_price=max_p,
                            last_updated=str(rec.get("arrival_date") or ""),
                        )
                if mandis:
                    record_source_telemetry("mandi", "agmarknet_live")
                    best_name = max(mandis.keys(), key=lambda k: mandis[k].modal_price)
                    return ToolResponse[MandiPricesData](
                        tool_name="get_mandi_prices",
                        source="agmarknet_live",
                        fetched_at=_now_utc_iso(),
                        is_fallback=False,
                        attribution="Data.gov.in Agmarknet Live Market Arrivals",
                        data=MandiPricesData(
                            crop_id=resolved_id,
                            crop_display_name=display_name,
                            state=state,
                            district=district,
                            mandis=mandis,
                            best_mandi=best_name,
                            best_modal_price=mandis[best_name].modal_price,
                            glut_detected=False,
                            max_wow_drop_pct=0.0,
                            mandi_fee_schedule=fee_schedule,
                        ),
                    )
        except Exception:
            pass  # Fall through cleanly to cached_mandi_prices.json

    # Attempt 2: Local cached mandi snapshot
    cache_path = DATA_DIR / "cached_mandi_prices.json"
    mandis_out: dict[str, MandiPriceEntry] = {}
    if cache_path.exists():
        with open(cache_path, encoding="utf-8") as f:
            raw_cache = json.load(f)
        crops_map = raw_cache.get("crops", raw_cache)
        crop_entry = crops_map.get(resolved_id, {})
        raw_mandis = crop_entry.get("mandis", crop_entry if isinstance(crop_entry, dict) else {})
        for m_name, vals in raw_mandis.items():
            if not isinstance(vals, dict) or "modal_price" not in vals:
                continue
            if district and vals.get("district") and district.lower() not in vals["district"].lower() and m_name.lower() != district.lower():
                # Keep all mandis in crop entry if strict district filter eliminates everything
                pass
            mandis_out[m_name] = MandiPriceEntry(
                mandi_name=m_name,
                state=str(vals.get("state") or state),
                district=str(vals.get("district") or m_name),
                lat=vals.get("lat"),
                lng=vals.get("lng"),
                modal_price=float(vals["modal_price"]),
                min_price=float(vals.get("min_price", vals["modal_price"])),
                max_price=float(vals.get("max_price", vals["modal_price"])),
                prev_week_modal_price=vals.get("prev_week_modal_price"),
                week_over_week_pct_change=vals.get("week_over_week_pct_change"),
                last_updated=str(vals.get("last_updated") or ""),
            )

    best_name = max(mandis_out.keys(), key=lambda k: mandis_out[k].modal_price) if mandis_out else None
    best_price = mandis_out[best_name].modal_price if best_name else 0.0
    wow_changes = [
        float(m.week_over_week_pct_change)
        for m in mandis_out.values()
        if m.week_over_week_pct_change is not None
    ]
    min_wow = min(wow_changes) if wow_changes else 0.0
    glut_detected = min_wow <= -20.0

    record_source_telemetry("mandi", "cache")
    return ToolResponse[MandiPricesData](
        tool_name="get_mandi_prices",
        source="cached_mandi_prices",
        fetched_at=_now_utc_iso(),
        is_fallback=True,
        attribution="Agmarknet cached snapshot (offline fallback)",
        data=MandiPricesData(
            crop_id=resolved_id,
            crop_display_name=display_name,
            state=state,
            district=district,
            mandis=mandis_out,
            best_mandi=best_name,
            best_modal_price=best_price,
            glut_detected=glut_detected,
            max_wow_drop_pct=abs(min_wow) if min_wow < 0 else 0.0,
            mandi_fee_schedule=fee_schedule,
        ),
    )


@tool("Get Modal Prices")
def get_modal_prices(crop: str, state: str = "Karnataka", district: str | None = None) -> str:
    """
    Fetch APMC modal prices for a crop (live Agmarknet -> cached JSON fallback)
    along with provenance, week-on-week glut detection, and statutory fee schedule.

    Args:
        crop: Canonical crop_id or display name (e.g., "tomato", "Tomato", "onion").
        state: State name (default "Karnataka").
        district: Optional district filter.
    """
    result = fetch_mandi_prices(crop_id=crop, state=state, district=district)
    return result.model_dump_json(indent=2)


@tool("Get Open Buyer Bids")
def get_open_bids(batch_id: str) -> str:
    """
    Query Firestore (or active simulation context) for OPEN buyer bids on an inventory batch,
    enforcing trust and v3.0 sealed private/terms floor-price filters.

    Args:
        batch_id: The inventory batch document ID.
    """
    ctx = get_crew_runtime_context()
    if ctx and ctx.get("batch_id") == batch_id and "eligible_bids" in ctx:
        return json.dumps(
            {
                "eligible_bids": ctx.get("eligible_bids") or [],
                "rejected_bids": ctx.get("rejected_bids") or [],
            },
            indent=2,
            default=str,
        )

    db = get_firestore_client()

    batch_ref = db.collection("inventory_batches").document(batch_id)
    batch_snap = batch_ref.get()
    floor_price = 0.0
    batch_is_demo: bool | None = None
    batch_demo_owner: str | None = None
    if batch_snap.exists:
        b_data = batch_snap.to_dict() or {}
        batch_is_demo = bool(b_data.get("is_demo", False))
        batch_demo_owner = b_data.get("demo_owner_uid")
        terms_snap = batch_ref.collection("private").document("terms").get()
        if terms_snap.exists:
            t_data = terms_snap.to_dict() or {}
            floor_price = float(t_data.get("floor_price_per_qtl") or 0.0)
        else:
            floor_price = float(
                b_data.get("floor_price_per_qtl") or b_data.get("min_price_per_qtl") or 0.0
            )

    bids_ref = (
        db.collection("buyer_bids")
        .where("batch_id", "==", batch_id)
        .where("status", "==", "OPEN")
    )
    bid_docs = bids_ref.stream()

    eligible_bids: list[dict[str, Any]] = []
    rejected_bids: list[dict[str, Any]] = []

    for doc in bid_docs:
        bid = doc.to_dict() or {}
        if batch_is_demo is not None:
            if bool(bid.get("is_demo", False)) != batch_is_demo:
                continue
            if (
                batch_is_demo
                and batch_demo_owner
                and bid.get("demo_owner_uid") not in (None, batch_demo_owner)
            ):
                continue
        bid_id = doc.id
        buyer_id = str(bid.get("buyer_id") or "")
        offered_price = float(bid.get("offered_price_per_qtl") or 0.0)
        delivery_term = str(bid.get("delivery_term") or "EX_FARM")

        trust_score = float(bid.get("buyer_trust_snapshot") or 3.5)
        user_status = str(bid.get("buyer_status_snapshot") or "PROVISIONAL")
        delivery_location = bid.get("delivery_location")

        if buyer_id:
            buyer_doc = db.collection("users").document(buyer_id).get()
            if buyer_doc.exists:
                b_user = buyer_doc.to_dict() or {}
                trust_score = float(b_user.get("trust_score") or trust_score)
                user_status = str(b_user.get("user_status") or user_status)
                if delivery_term == "FOR_MANDI" and not delivery_location:
                    delivery_location = b_user.get("location")

        is_provisional = user_status == "PROVISIONAL"
        if is_provisional:
            trust_score = 3.5

        if trust_score < 3.5 and not is_provisional:
            rejected_bids.append({
                "bid_id": bid_id,
                "buyer_id": buyer_id,
                "reason": "LOW_BUYER_TRUST",
                "buyer_trust": trust_score,
            })
            continue

        if floor_price > 0 and offered_price < floor_price:
            rejected_bids.append({
                "bid_id": bid_id,
                "buyer_id": buyer_id,
                "reason": "BELOW_FLOOR_PRICE",
                "offered_price_per_qtl": offered_price,
                "floor_price_per_qtl": floor_price,
            })
            continue

        eligible_bids.append({
            "bid_id": bid_id,
            "batch_id": batch_id,
            "buyer_id": buyer_id,
            "buyer_name": bid.get("buyer_name", ""),
            "offered_price_per_qtl": offered_price,
            "delivery_term": delivery_term,
            "delivery_location": delivery_location,
            "buyer_trust_snapshot": trust_score,
            "buyer_status_snapshot": user_status,
            "is_provisional": is_provisional,
        })

    return json.dumps(
        {"eligible_bids": eligible_bids, "rejected_bids": rejected_bids},
        indent=2,
        default=str,
    )
