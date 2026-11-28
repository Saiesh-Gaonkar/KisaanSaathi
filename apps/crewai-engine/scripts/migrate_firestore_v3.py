"""
KisaanSaathi Firestore v3.0 Database Migration Script.

Migrates legacy v2.x documents to Firestore Architecture v3.0:
  - Dynamic real vs. demo classification via Firebase Auth (`auth.list_users()`)
  - Version-gated (`schema_version == "3.0"` skipped cleanly)
  - Structured JSON migration report + mandatory backup guidance
  - Safe `--dry-run` default (pass `--apply` explicitly only after approval)

Data Moves (Spec §7.1):
  1. `users/{uid}` -> splits PII to `users/{uid}/private/profile`, isolates
     `telegram_chat_id` into `telegram_identities/{chat_id}`, normalizes
     13-field `location`, backfills `rating_sum`, `rating_count`,
     `payment_defaults_count`, and `demo_owner_uid`.
  2. `inventory_batches/{id}` -> moves `floor_price_per_qtl`/`min_price_per_qtl`
     and exact GPS to `private/terms`, rounds public `location` to ~1 km (2 decimals),
     moves non-empty `ai_recommendations`/`rejected_bids` to `advisory/latest`,
     deletes legacy & spoofable keys, backfills `lot_policy`, `input_unit`, `bid_count`.
  3. `buyer_bids/{id}` -> backfills `farmer_id`, `bid_revision=0`, `expires_at`,
     normalizes `delivery_location`, drops `buyer_name` and stale trust snapshots.
  4. `transporter_routes/{id}` -> backfills `available_from`, `available_until`,
     `expires_at`, normalizes v3.0 locations, drops `transporter_name` & snapshots.
  5. `deals_and_reviews/{id}` -> extracts `verification_pins` into public
     `verification_status` + server-only `secrets/verifier`, backfills `payment_status`,
     `bid_revision_locked`, `ratings.buyer_to_transporter`, drops spoofable names.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
ENGINE_ROOT = SCRIPT_DIR.parent
for _p in (str(ENGINE_ROOT), str(SCRIPT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.tools.routing_tools import encode_geohash  # noqa: E402
from migrate_firestore_v2 import (  # noqa: E402
    compute_trip1_price,
    load_crop_catalog,
    normalize_location as v2_normalize_location,
    parse_timestamp,
    resolve_crop,
)

SCHEMA_VERSION = "3.0"

STATE_CODE_MAP: dict[str, str] = {
    "karnataka": "KA",
    "maharashtra": "MH",
    "andhra pradesh": "AP",
    "telangana": "TG",
    "tamil nadu": "TN",
    "kerala": "KL",
    "madhya pradesh": "MP",
    "uttar pradesh": "UP",
    "gujarat": "GJ",
    "rajasthan": "RJ",
}

DISTRICT_CODE_MAP: dict[str, str] = {
    "dharwad": "KA_DWD",
    "belagavi": "KA_BGM",
    "bengaluru urban": "KA_BLR",
    "kolar": "KA_KLR",
    "koppal": "KA_KPL",
    "gadag": "KA_GDG",
    "haveri": "KA_HVR",
    "hassan": "KA_HSN",
}


def _hash_pin(pin: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{pin}".encode("utf-8")).hexdigest()


def _state_code_for(state: str) -> str:
    return STATE_CODE_MAP.get(state.strip().lower(), "KA")


def _district_code_for(state_code: str, district: str) -> str:
    known = DISTRICT_CODE_MAP.get(district.strip().lower())
    if known:
        return known
    slug = "".join(ch for ch in district.upper() if ch.isalnum())[:6] or "DIST"
    return f"{state_code}_{slug}"


def normalize_location_v3(raw_loc: Any, fallback_city: str = "Hubballi") -> dict[str, Any]:
    """Normalize any location shape into the strict 13-field v3.0 UnifiedLocation."""
    base = v2_normalize_location(raw_loc, fallback_city=fallback_city)
    raw_dict = raw_loc if isinstance(raw_loc, dict) else {}

    state = base["state"]
    state_code = str(raw_dict.get("state_code") or _state_code_for(state)).strip().upper()
    district = base["district"]
    district_code = str(
        raw_dict.get("district_code") or _district_code_for(state_code, district)
    ).strip().upper()

    lat = round(float(base["lat"]), 6)
    lng = round(float(base["lng"]), 6)
    raw_source = str(raw_dict.get("source") or "geocode").lower()
    source = raw_source if raw_source in {"gps", "geocode", "manual"} else "geocode"

    return {
        "state_code": state_code,
        "state": state,
        "district_code": district_code,
        "district": district,
        "taluk": raw_dict.get("taluk"),
        "village": base["village"],
        "pincode": raw_dict.get("pincode"),
        "nearest_mandi_id": raw_dict.get("nearest_mandi_id"),
        "formatted_address": base["formatted_address"],
        "lat": lat,
        "lng": lng,
        "geohash": encode_geohash(lat, lng, precision=5),
        "source": source,
    }


def round_coarse_location_v3(exact_loc: dict[str, Any]) -> dict[str, Any]:
    """Round coordinates to ~1.1 km (2 decimals) for public marketplace docs."""
    coarse = dict(exact_loc)
    lat = round(float(exact_loc["lat"]), 2)
    lng = round(float(exact_loc["lng"]), 2)
    coarse["lat"] = lat
    coarse["lng"] = lng
    coarse["geohash"] = encode_geohash(lat, lng, precision=5)
    return coarse


def _to_datetime_or_sentinel(val: Any, fallback: Any) -> Any:
    if val is None:
        return fallback
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    if isinstance(val, str):
        parsed = parse_timestamp(val)
        return parsed if parsed is not None else fallback
    # Preserve Firestore Timestamp / DatetimeWithNanoseconds as-is
    return val


def classify_demo_realm(
    owner_uid: str,
    doc_data: dict[str, Any],
    real_auth_uids: set[str],
    anon_auth_uids: set[str],
    known_user_demo_map: dict[str, bool] | None = None,
) -> tuple[bool, str | None]:
    """
    Determine `(is_demo, demo_owner_uid)` dynamically from Firebase Auth records.

    Real non-anonymous UIDs are authoritative (`is_demo=False`). Anonymous Auth
    UIDs and orphaned seed IDs (`demo_*`, `farmer_2`, etc.) become `is_demo=True`.
    """
    if owner_uid in real_auth_uids and doc_data.get("is_demo") is not True:
        return False, None

    if owner_uid in anon_auth_uids:
        return True, str(doc_data.get("demo_owner_uid") or owner_uid)

    if (
        doc_data.get("is_demo") is True
        or owner_uid.startswith("demo_")
        or owner_uid in {"farmer_2", "buyer_2", "transporter_2"}
        or (known_user_demo_map and known_user_demo_map.get(owner_uid, False))
    ):
        existing_owner = doc_data.get("demo_owner_uid")
        return True, str(existing_owner) if existing_owner else None

    # Default legacy non-listed user IDs conservatively if not in Auth list when Auth populated
    if real_auth_uids and owner_uid not in real_auth_uids:
        return True, str(doc_data.get("demo_owner_uid")) if doc_data.get("demo_owner_uid") else None

    return False, None


def build_user_v3(
    uid: str,
    data: dict[str, Any],
    real_auth_uids: set[str],
    anon_auth_uids: set[str],
    server_ts_sentinel: Any,
    delete_sentinel: Any,
    existing_private: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute public, private, and optional telegram_identities payloads for `users/{uid}`."""
    is_demo, demo_owner_uid = classify_demo_realm(uid, data, real_auth_uids, anon_auth_uids)
    user_status = str(data.get("user_status") or "PROVISIONAL")
    deals_count = int(data.get("completed_deals_count") or 0)

    if user_status == "PROVISIONAL" and deals_count < 3:
        trust_score = 3.5
        rating_sum = 0.0
        rating_count = 0
    else:
        raw_trust = float(data.get("trust_score") or 3.5)
        trust_score = min(5.0, max(1.0, round(raw_trust, 2)))
        if "rating_sum" in data and "rating_count" in data:
            rating_sum = float(data["rating_sum"])
            rating_count = int(data["rating_count"])
        else:
            rating_count = max(deals_count, 3) if user_status == "VERIFIED" else deals_count
            rating_sum = round(max(0.0, trust_score * (3 + rating_count) - 10.5), 2)

    loc_v3 = normalize_location_v3(data.get("location"))
    created_at = _to_datetime_or_sentinel(data.get("created_at"), server_ts_sentinel)

    public_updates: dict[str, Any] = {
        "uid": data.get("uid") or uid,
        "role": data.get("role") or "farmer",
        "user_status": user_status,
        "name": data.get("name") or "KisaanSaathi Member",
        "location": loc_v3,
        "preferred_language": data.get("preferred_language") or "en",
        "trust_score": trust_score,
        "rating_sum": rating_sum,
        "rating_count": rating_count,
        "completed_deals_count": deals_count,
        "payment_defaults_count": int(data.get("payment_defaults_count") or 0),
        "is_demo": is_demo,
        "demo_owner_uid": demo_owner_uid,
        "schema_version": SCHEMA_VERSION,
        "created_at": created_at,
        "updated_at": server_ts_sentinel,
    }
    for pii_key in ("email", "phone", "soil_profile", "telegram_chat_id", "telegram_linked_at"):
        if pii_key in data:
            public_updates[pii_key] = delete_sentinel

    priv_src = existing_private or {}
    private_updates: dict[str, Any] = {
        "phone": data.get("phone") if data.get("phone") is not None else priv_src.get("phone"),
        "soil_profile": (
            data.get("soil_profile")
            if data.get("soil_profile") is not None
            else priv_src.get("soil_profile")
        ),
        "is_demo": is_demo,
        "demo_owner_uid": demo_owner_uid,
        "schema_version": SCHEMA_VERSION,
        "created_at": _to_datetime_or_sentinel(
            priv_src.get("created_at") or data.get("created_at"), server_ts_sentinel
        ),
        "updated_at": server_ts_sentinel,
    }
    email_val = data.get("email") or priv_src.get("email")
    if email_val:
        private_updates["email"] = email_val
    for legacy_tg_key in ("telegram_chat_id", "telegram_linked_at"):
        if legacy_tg_key in priv_src or legacy_tg_key in data:
            private_updates[legacy_tg_key] = delete_sentinel

    chat_id = data.get("telegram_chat_id") or priv_src.get("telegram_chat_id")
    telegram_identity = None
    if chat_id is not None and str(chat_id).strip():
        chat_id_str = str(chat_id).strip()
        telegram_identity = {
            "chat_id": chat_id_str,
            "uid": uid,
            "linked_at": _to_datetime_or_sentinel(
                data.get("telegram_linked_at") or priv_src.get("telegram_linked_at"),
                server_ts_sentinel,
            ),
            "is_demo": is_demo,
            "schema_version": SCHEMA_VERSION,
            "updated_at": server_ts_sentinel,
        }

    return {
        "public": public_updates,
        "private": private_updates,
        "telegram_identity": telegram_identity,
    }


def build_batch_v3(
    batch_id: str,
    data: dict[str, Any],
    real_auth_uids: set[str],
    anon_auth_uids: set[str],
    user_demo_map: dict[str, bool],
    bid_count_map: dict[str, int],
    crop_catalog: dict[str, Any],
    server_ts_sentinel: Any,
    delete_sentinel: Any,
) -> dict[str, Any]:
    """Compute public, `private/terms`, and optional `advisory/latest` for `inventory_batches/{id}`."""
    raw_crop = data.get("crop_id") or data.get("crop") or data.get("crop_display_name")
    crop_id, _crop_display, is_supported = resolve_crop(raw_crop, crop_catalog)
    warning = None
    if not is_supported:
        warning = (
            f"Batch {batch_id} uses legacy crop '{raw_crop}' mapped to crop_id='{crop_id}' "
            "outside the canonical 9-crop catalog."
        )

    farmer_id = str(data.get("farmer_id") or "")
    is_demo, demo_owner_uid = classify_demo_realm(
        farmer_id, data, real_auth_uids, anon_auth_uids, user_demo_map
    )

    raw_loc = data.get("location") if "location" in data else data.get("farmer_location")
    exact_loc = normalize_location_v3(raw_loc)
    coarse_loc = round_coarse_location_v3(exact_loc)

    floor_price = data.get("floor_price_per_qtl")
    if floor_price is None:
        floor_price = data.get("min_price_per_qtl", 0.0)
    floor_float = float(floor_price or 0.0)

    ai_recs = data.get("ai_recommendations")
    if not isinstance(ai_recs, list):
        ai_recs = []
    rejected_bids = data.get("rejected_bids")
    if not isinstance(rejected_bids, list):
        rejected_bids = []

    sim_state = str(data.get("simulation_state") or ("COMPLETED" if ai_recs else "IDLE"))
    created_at = _to_datetime_or_sentinel(data.get("created_at"), server_ts_sentinel)

    variety = str(data.get("variety") or "Standard")
    custom_variety = data.get("custom_variety")
    if variety == "other" and not custom_variety:
        custom_variety = "Local Variety"

    bid_count = max(int(data.get("bid_count") or 0), int(bid_count_map.get(batch_id, 0)))

    public_updates: dict[str, Any] = {
        "batch_id": data.get("batch_id") or batch_id,
        "farmer_id": farmer_id,
        "plot_id": data.get("plot_id"),
        "crop_id": crop_id,
        "variety": variety,
        "custom_variety": custom_variety,
        "quantity_qtl": float(data.get("quantity_qtl") or 0.0),
        "input_unit": data.get("input_unit") or "qtl",
        "lot_policy": data.get("lot_policy") or "WHOLE_LOT",
        "bid_count": bid_count,
        "harvest_date": data.get("harvest_date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "location": coarse_loc,
        "status": data.get("status") or "DRAFT",
        "simulation_state": sim_state,
        "is_demo": is_demo,
        "demo_owner_uid": demo_owner_uid,
        "schema_version": SCHEMA_VERSION,
        "created_at": created_at,
        "updated_at": server_ts_sentinel,
    }

    keys_to_delete = (
        "floor_price_per_qtl",
        "min_price_per_qtl",
        "ai_recommendations",
        "rejected_bids",
        "farmer_location",
        "farmer_name",
        "crop",
        "crop_display_name",
        "handshake_farmer_pin",
        "handshake_transporter_pin",
        "handshake_buyer_pin",
        "locked_buyer_id",
        "locked_transporter_id",
        "matched_at",
    )
    for k in keys_to_delete:
        if k in data:
            public_updates[k] = delete_sentinel

    private_terms: dict[str, Any] = {
        "batch_id": batch_id,
        "farmer_id": farmer_id,
        "floor_price_per_qtl": floor_float,
        "exact_pickup_location": exact_loc,
        "is_demo": is_demo,
        "demo_owner_uid": demo_owner_uid,
        "schema_version": SCHEMA_VERSION,
        "created_at": created_at,
        "updated_at": server_ts_sentinel,
    }

    advisory_latest = None
    if ai_recs or rejected_bids:
        advisory_latest = {
            "run_id": f"migrated_{batch_id}",
            "batch_id": batch_id,
            "farmer_id": farmer_id,
            "simulation_state": sim_state,
            "recommendations": ai_recs,
            "rejected_bids": rejected_bids,
            "is_demo": is_demo,
            "demo_owner_uid": demo_owner_uid,
            "schema_version": SCHEMA_VERSION,
            "created_at": created_at,
            "updated_at": server_ts_sentinel,
        }

    return {
        "public": public_updates,
        "private_terms": private_terms,
        "advisory_latest": advisory_latest,
        "warning": warning,
    }


def build_bid_v3(
    bid_id: str,
    data: dict[str, Any],
    batch_farmer_map: dict[str, str],
    batch_demo_map: dict[str, bool],
    real_auth_uids: set[str],
    anon_auth_uids: set[str],
    user_demo_map: dict[str, bool],
    server_ts_sentinel: Any,
    delete_sentinel: Any,
) -> dict[str, Any]:
    """Compute v3.0 sealed `buyer_bids/{bid_id}` updates and delete legacy snapshots."""
    batch_id = str(data.get("batch_id") or "")
    buyer_id = str(data.get("buyer_id") or "")
    farmer_id = str(data.get("farmer_id") or batch_farmer_map.get(batch_id) or "")
    delivery_term = str(data.get("delivery_term") or "EX_FARM")

    if delivery_term == "FOR_MANDI" and data.get("delivery_location"):
        delivery_location = normalize_location_v3(data.get("delivery_location"))
    elif delivery_term == "FOR_MANDI":
        delivery_location = normalize_location_v3({})
    else:
        delivery_location = None

    is_demo, demo_owner_uid = classify_demo_realm(
        buyer_id, data, real_auth_uids, anon_auth_uids, user_demo_map
    )
    if not is_demo and batch_demo_map.get(batch_id, False):
        is_demo = True

    created_at = _to_datetime_or_sentinel(data.get("created_at"), server_ts_sentinel)
    expires_raw = data.get("expires_at")
    if expires_raw is None:
        base_dt = (
            created_at
            if isinstance(created_at, datetime)
            else datetime.now(timezone.utc)
        )
        expires_at: Any = base_dt + timedelta(hours=48)
    else:
        expires_at = _to_datetime_or_sentinel(expires_raw, datetime.now(timezone.utc) + timedelta(hours=48))

    raw_status = str(data.get("status") or "OPEN")
    normalized_status = "NOT_SELECTED" if raw_status == "REJECTED" else raw_status

    updates: dict[str, Any] = {
        "bid_id": data.get("bid_id") or bid_id,
        "batch_id": batch_id,
        "farmer_id": farmer_id,
        "buyer_id": buyer_id,
        "offered_price_per_qtl": float(data.get("offered_price_per_qtl") or 0.0),
        "delivery_term": delivery_term,
        "delivery_location": delivery_location,
        "bid_revision": int(data.get("bid_revision") or 0),
        "expires_at": expires_at,
        "status": normalized_status,
        "is_demo": is_demo,
        "demo_owner_uid": demo_owner_uid,
        "schema_version": SCHEMA_VERSION,
        "created_at": created_at,
        "updated_at": server_ts_sentinel,
    }
    for legacy_k in ("buyer_name", "buyer_trust_snapshot", "buyer_status_snapshot"):
        if legacy_k in data:
            updates[legacy_k] = delete_sentinel

    return updates


def build_route_v3(
    route_id: str,
    data: dict[str, Any],
    real_auth_uids: set[str],
    anon_auth_uids: set[str],
    user_demo_map: dict[str, bool],
    server_ts_sentinel: Any,
    delete_sentinel: Any,
) -> dict[str, Any]:
    """Compute v3.0 `transporter_routes/{route_id}` updates and drop spoofable fields."""
    transporter_id = str(data.get("transporter_id") or "")
    is_demo, demo_owner_uid = classify_demo_realm(
        transporter_id, data, real_auth_uids, anon_auth_uids, user_demo_map
    )

    is_backhaul = bool(data.get("is_backhaul", False))
    dist = float(data.get("declared_distance_km") or data.get("distance_km") or 0.0)
    tariff = float(data.get("tariff_per_km") or 0.0)
    surcharges = data.get("surcharges") or {
        "cleaning_charge": float(data.get("cleaning_charge") or 0.0),
        "labour_charge": float(data.get("labour_charge") or 0.0),
        "maintenance_charge": float(data.get("maintenance_charge") or 0.0),
    }

    created_at = _to_datetime_or_sentinel(data.get("created_at"), server_ts_sentinel)
    base_dt = created_at if isinstance(created_at, datetime) else datetime.now(timezone.utc)
    avail_from = _to_datetime_or_sentinel(data.get("available_from"), base_dt)
    avail_until = _to_datetime_or_sentinel(
        data.get("available_until") or data.get("expires_at"),
        base_dt + timedelta(days=7),
    )

    updates: dict[str, Any] = {
        "route_id": data.get("route_id") or route_id,
        "transporter_id": transporter_id,
        "vehicle_type": data.get("vehicle_type") or "Truck",
        "capacity_qtl": float(data.get("capacity_qtl") or 0.0),
        "origin_location": normalize_location_v3(
            data.get("origin_location") or data.get("origin")
        ),
        "destination_location": normalize_location_v3(
            data.get("destination_location") or data.get("destination")
        ),
        "available_from": avail_from,
        "available_until": avail_until,
        "expires_at": avail_until,
        "declared_distance_km": dist,
        "tariff_per_km": tariff,
        "is_backhaul": is_backhaul,
        "surcharges": surcharges,
        "estimated_trip1_price": compute_trip1_price(
            dist,
            tariff,
            is_backhaul,
            float(surcharges.get("cleaning_charge", 0.0)),
            float(surcharges.get("labour_charge", 0.0)),
            float(surcharges.get("maintenance_charge", 0.0)),
        ),
        "status": data.get("status") or "AVAILABLE",
        "claimed_batch_id": data.get("claimed_batch_id"),
        "is_demo": is_demo,
        "demo_owner_uid": demo_owner_uid,
        "schema_version": SCHEMA_VERSION,
        "created_at": created_at,
        "updated_at": server_ts_sentinel,
    }
    for legacy_k in (
        "transporter_name",
        "transporter_trust_snapshot",
        "origin",
        "destination",
        "distance_km",
        "cleaning_charge",
        "labour_charge",
        "maintenance_charge",
        "total_vehicle_price",
    ):
        if legacy_k in data:
            updates[legacy_k] = delete_sentinel

    return updates


def build_deal_v3(
    deal_id: str,
    data: dict[str, Any],
    real_auth_uids: set[str],
    anon_auth_uids: set[str],
    user_demo_map: dict[str, bool],
    server_ts_sentinel: Any,
    delete_sentinel: Any,
) -> dict[str, Any]:
    """Compute public `deals_and_reviews/{deal_id}`, `secrets/verifier`, and optional plaintext OTPs."""
    farmer_id = str(data.get("farmer_id") or "")
    is_demo, demo_owner_uid = classify_demo_realm(
        farmer_id, data, real_auth_uids, anon_auth_uids, user_demo_map
    )

    pins = data.get("verification_pins") or {}
    existing_ver = data.get("verification_status") or {}

    f_otp = str(pins.get("farmgate_otp") or "")
    s_otp = str(pins.get("scale_otp") or "")

    f_hash = (
        _hash_pin(f_otp, deal_id)
        if f_otp
        else pins.get("farmgate_otp_hash") or existing_ver.get("farmgate_otp_hash")
    )
    s_hash = (
        _hash_pin(s_otp, deal_id)
        if s_otp
        else pins.get("scale_otp_hash") or existing_ver.get("scale_otp_hash")
    )

    verification_status = {
        "farmgate_verified": bool(
            existing_ver.get("farmgate_verified", pins.get("farmgate_verified", False))
        ),
        "scale_verified": bool(
            existing_ver.get("scale_verified", pins.get("scale_verified", False))
        ),
        "farmgate_verified_at": existing_ver.get("farmgate_verified_at")
        or pins.get("farmgate_verified_at"),
        "scale_verified_at": existing_ver.get("scale_verified_at")
        or pins.get("scale_verified_at"),
    }

    created_at = _to_datetime_or_sentinel(data.get("created_at"), server_ts_sentinel)
    base_dt = created_at if isinstance(created_at, datetime) else datetime.now(timezone.utc)
    pickup_deadline = _to_datetime_or_sentinel(
        data.get("pickup_deadline"),
        base_dt + timedelta(hours=72),
    )

    ratings = dict(data.get("ratings") or {})
    ratings.setdefault("farmer_to_buyer", None)
    ratings.setdefault("buyer_to_farmer", None)
    ratings.setdefault("farmer_to_transporter", None)
    ratings.setdefault("buyer_to_transporter", None)

    public_updates: dict[str, Any] = {
        "deal_id": data.get("deal_id") or deal_id,
        "bid_revision_locked": int(data.get("bid_revision_locked") or 0),
        "pickup_deadline": pickup_deadline,
        "verification_status": verification_status,
        "payment_status": data.get("payment_status") or "PENDING",
        "ratings": ratings,
        "is_demo": is_demo,
        "demo_owner_uid": demo_owner_uid,
        "schema_version": SCHEMA_VERSION,
        "created_at": created_at,
        "updated_at": server_ts_sentinel,
    }
    if data.get("exact_pickup_location"):
        public_updates["exact_pickup_location"] = normalize_location_v3(
            data.get("exact_pickup_location")
        )
    for legacy_k in (
        "verification_pins",
        "farmer_name",
        "buyer_name",
        "transporter_name",
        "crop_display_name",
    ):
        if legacy_k in data:
            public_updates[legacy_k] = delete_sentinel

    verifier_secret = {
        "farmgate_otp_hash": f_hash,
        "scale_otp_hash": s_hash,
        "farmgate_attempts": 0,
        "scale_attempts": 0,
        "locked_out": False,
        "otp_expires_at": pickup_deadline,
        "created_at": created_at,
    }

    return {
        "public": public_updates,
        "verifier": verifier_secret,
        "farmer_otp": f_otp or None,
        "buyer_otp": s_otp or None,
    }


def _fetch_auth_uid_sets() -> tuple[set[str], set[str]]:
    """Fetch non-anonymous and anonymous UIDs dynamically from Firebase Auth."""
    from firebase_admin import auth as fb_auth

    real_uids: set[str] = set()
    anon_uids: set[str] = set()
    try:
        for user_record in fb_auth.list_users().iterate_all():
            if user_record.provider_data and len(user_record.provider_data) > 0:
                real_uids.add(user_record.uid)
            else:
                anon_uids.add(user_record.uid)
    except Exception as exc:
        print(f"[WARN] Could not list Firebase Auth users cleanly: {exc}")
    return real_uids, anon_uids


def run_migration(apply_changes: bool = False) -> dict[str, Any]:
    from google.cloud.firestore_v1 import DELETE_FIELD, SERVER_TIMESTAMP
    from app.firebase_client import get_firestore_client

    db = get_firestore_client()
    crop_catalog = load_crop_catalog()

    if apply_changes:
        print(
            "[PRE-FLIGHT] Reminder: Ensure `gcloud firestore export gs://kisaansaathi-28cec-backups/...` "
            "completed before applying v3.0 migration writes."
        )

    real_auth_uids, anon_auth_uids = _fetch_auth_uid_sets()
    summary: dict[str, Any] = {
        "schema_target": SCHEMA_VERSION,
        "mode": "APPLY" if apply_changes else "DRY_RUN",
        "auth_real_uids_count": len(real_auth_uids),
        "auth_anon_uids_count": len(anon_auth_uids),
        "users_migrated": 0,
        "users_skipped_v3": 0,
        "telegram_identities_migrated": 0,
        "batches_migrated": 0,
        "batches_skipped_v3": 0,
        "bids_migrated": 0,
        "bids_skipped_v3": 0,
        "routes_migrated": 0,
        "routes_skipped_v3": 0,
        "deals_migrated": 0,
        "deals_skipped_v3": 0,
        "warnings": [],
        "actions": [],
    }

    def log_action(collection: str, doc_id: str, action: str, details: dict[str, Any] | None = None):
        entry = {"collection": collection, "doc_id": doc_id, "action": action}
        if details:
            entry["details"] = details
        summary["actions"].append(entry)

    # Pre-scan buyer_bids for bid_count & batch linkage
    bid_count_map: dict[str, int] = {}
    raw_bids: list[tuple[str, dict[str, Any]]] = []
    for snap in db.collection("buyer_bids").stream():
        bdata = snap.to_dict() or {}
        raw_bids.append((snap.id, bdata))
        b_id = str(bdata.get("batch_id") or "")
        if b_id and bdata.get("status", "OPEN") in {"OPEN", "ACCEPTED"}:
            bid_count_map[b_id] = bid_count_map.get(b_id, 0) + 1

    # 1. Users -> public + private/profile + telegram_identities
    user_demo_map: dict[str, bool] = {}
    for snap in db.collection("users").stream():
        data = snap.to_dict() or {}
        if data.get("schema_version") == SCHEMA_VERSION:
            user_demo_map[snap.id] = bool(data.get("is_demo", False))
            summary["users_skipped_v3"] += 1
            log_action("users", snap.id, "SKIP_ALREADY_V3")
            continue

        priv_ref = snap.reference.collection("private").document("profile")
        priv_snap = priv_ref.get()
        priv_existing = priv_snap.to_dict() if priv_snap.exists else None

        res = build_user_v3(
            snap.id,
            data,
            real_auth_uids,
            anon_auth_uids,
            SERVER_TIMESTAMP,
            DELETE_FIELD,
            existing_private=priv_existing,
        )
        user_demo_map[snap.id] = res["public"]["is_demo"]
        log_action(
            "users",
            snap.id,
            "MIGRATE_V3",
            {
                "is_demo": res["public"]["is_demo"],
                "has_telegram_identity": res["telegram_identity"] is not None,
            },
        )
        if apply_changes:
            wb = db.batch()
            wb.set(snap.reference, res["public"], merge=True)
            wb.set(priv_ref, res["private"], merge=True)
            if res["telegram_identity"]:
                tg_doc = res["telegram_identity"]
                wb.set(
                    db.collection("telegram_identities").document(tg_doc["chat_id"]),
                    tg_doc,
                    merge=True,
                )
            wb.commit()

        summary["users_migrated"] += 1
        if res["telegram_identity"]:
            summary["telegram_identities_migrated"] += 1

    # 2. Inventory Batches -> public + private/terms + advisory/latest
    batch_farmer_map: dict[str, str] = {}
    batch_demo_map: dict[str, bool] = {}
    for snap in db.collection("inventory_batches").stream():
        data = snap.to_dict() or {}
        batch_farmer_map[snap.id] = str(data.get("farmer_id") or "")
        if data.get("schema_version") == SCHEMA_VERSION:
            batch_demo_map[snap.id] = bool(data.get("is_demo", False))
            summary["batches_skipped_v3"] += 1
            log_action("inventory_batches", snap.id, "SKIP_ALREADY_V3")
            continue

        res = build_batch_v3(
            snap.id,
            data,
            real_auth_uids,
            anon_auth_uids,
            user_demo_map,
            bid_count_map,
            crop_catalog,
            SERVER_TIMESTAMP,
            DELETE_FIELD,
        )
        batch_demo_map[snap.id] = res["public"]["is_demo"]
        if res["warning"]:
            summary["warnings"].append(res["warning"])
        log_action(
            "inventory_batches",
            snap.id,
            "MIGRATE_V3",
            {
                "crop_id": res["public"]["crop_id"],
                "bid_count": res["public"]["bid_count"],
                "has_advisory": res["advisory_latest"] is not None,
                "is_demo": res["public"]["is_demo"],
            },
        )
        if apply_changes:
            wb = db.batch()
            wb.set(snap.reference, res["public"], merge=True)
            wb.set(
                snap.reference.collection("private").document("terms"),
                res["private_terms"],
                merge=True,
            )
            if res["advisory_latest"]:
                wb.set(
                    snap.reference.collection("advisory").document("latest"),
                    res["advisory_latest"],
                    merge=True,
                )
            wb.commit()
        summary["batches_migrated"] += 1

    # 3. Buyer Bids
    for bid_id, data in raw_bids:
        if data.get("schema_version") == SCHEMA_VERSION:
            summary["bids_skipped_v3"] += 1
            log_action("buyer_bids", bid_id, "SKIP_ALREADY_V3")
            continue

        updates = build_bid_v3(
            bid_id,
            data,
            batch_farmer_map,
            batch_demo_map,
            real_auth_uids,
            anon_auth_uids,
            user_demo_map,
            SERVER_TIMESTAMP,
            DELETE_FIELD,
        )
        log_action(
            "buyer_bids",
            bid_id,
            "MIGRATE_V3",
            {"farmer_id": updates["farmer_id"], "is_demo": updates["is_demo"]},
        )
        if apply_changes:
            db.collection("buyer_bids").document(bid_id).set(updates, merge=True)
        summary["bids_migrated"] += 1

    # 4. Transporter Routes
    for snap in db.collection("transporter_routes").stream():
        data = snap.to_dict() or {}
        if data.get("schema_version") == SCHEMA_VERSION:
            summary["routes_skipped_v3"] += 1
            log_action("transporter_routes", snap.id, "SKIP_ALREADY_V3")
            continue

        updates = build_route_v3(
            snap.id,
            data,
            real_auth_uids,
            anon_auth_uids,
            user_demo_map,
            SERVER_TIMESTAMP,
            DELETE_FIELD,
        )
        log_action("transporter_routes", snap.id, "MIGRATE_V3", {"is_demo": updates["is_demo"]})
        if apply_changes:
            snap.reference.set(updates, merge=True)
        summary["routes_migrated"] += 1

    # 5. Deals & Reviews -> verification_status + secrets/verifier
    for snap in db.collection("deals_and_reviews").stream():
        data = snap.to_dict() or {}
        if data.get("schema_version") == SCHEMA_VERSION:
            summary["deals_skipped_v3"] += 1
            log_action("deals_and_reviews", snap.id, "SKIP_ALREADY_V3")
            continue

        res = build_deal_v3(
            snap.id,
            data,
            real_auth_uids,
            anon_auth_uids,
            user_demo_map,
            SERVER_TIMESTAMP,
            DELETE_FIELD,
        )
        log_action(
            "deals_and_reviews",
            snap.id,
            "MIGRATE_V3",
            {"is_demo": res["public"]["is_demo"]},
        )
        if apply_changes:
            wb = db.batch()
            wb.set(snap.reference, res["public"], merge=True)
            wb.set(
                snap.reference.collection("secrets").document("verifier"),
                res["verifier"],
                merge=True,
            )
            if res["farmer_otp"]:
                wb.set(
                    snap.reference.collection("secrets").document("farmer"),
                    {"farmgate_otp": res["farmer_otp"], "created_at": SERVER_TIMESTAMP},
                    merge=True,
                )
            if res["buyer_otp"] and data.get("delivery_term") != "EX_FARM":
                wb.set(
                    snap.reference.collection("secrets").document("buyer"),
                    {"scale_otp": res["buyer_otp"], "created_at": SERVER_TIMESTAMP},
                    merge=True,
                )
            wb.commit()
        summary["deals_migrated"] += 1

    print(json.dumps(summary, indent=2, default=str))
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="KisaanSaathi Firestore v3.0 Migration")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--dry-run", action="store_true", help="Inspect changes without writing (default)"
    )
    group.add_argument(
        "--apply", action="store_true", help="Apply migration writes to Firestore"
    )
    args = parser.parse_args()
    run_migration(apply_changes=bool(args.apply))


if __name__ == "__main__":
    main()
