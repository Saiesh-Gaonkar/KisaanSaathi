"""
migrate_firestore_v2.py — Firestore v2.1 Schema Migration & Demo Seeder.

Spec Section 3.7:
  Supports --dry-run (default) and --apply:
    1. users: Split PII (email, phone, soil_profile) into users/{uid}/private/profile,
       normalize location into Unified Object, reset PROVISIONAL users (<3 deals)
       to trust_score=3.5, rating_sum=0.0, rating_count=0, stamp is_demo & v2.1.
    2. inventory_batches: Rename crop -> crop_id + crop_display_name,
       farmer_location -> location (fixing Bengaluru/Hubballi GPS mismatch),
       min_price_per_qtl -> floor_price_per_qtl, null ai_recommendations -> [],
       add rejected_bids=[], plot_id=None, convert string created_at -> Timestamp,
       remove legacy handshake_*/locked_* fields.
    3. buyer_bids: Backfill delivery_location (Unified Object for FOR_MANDI, None for
       EX_FARM), buyer_status_snapshot, is_demo, schema_version="2.1".
    4. transporter_routes & deals_and_reviews: Normalize any legacy docs if present.
    5. Demo Seed: Persist is_demo=True transporter_routes and sample
       users/demo_farmer_uid/plots/plot_demo_1 directly into live Firestore.

Usage:
  python scripts/migrate_firestore_v2.py --dry-run
  python scripts/migrate_firestore_v2.py --apply
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

# Ensure app package is importable when invoked as a script
ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

load_dotenv(ENGINE_ROOT / ".env")

DATA_DIR = ENGINE_ROOT / "data"
DELTA_BACKHAUL = 0.275
SCHEMA_VERSION = "2.1"

CITY_ANCHORS: dict[str, dict[str, Any]] = {
    "hubballi": {
        "state": "Karnataka",
        "district": "Dharwad",
        "village": "Hubballi",
        "lat": 15.3647,
        "lng": 75.1240,
    },
    "dharwad": {
        "state": "Karnataka",
        "district": "Dharwad",
        "village": "Dharwad",
        "lat": 15.4589,
        "lng": 75.0078,
    },
    "belagavi": {
        "state": "Karnataka",
        "district": "Belagavi",
        "village": "Belagavi",
        "lat": 15.8497,
        "lng": 74.4977,
    },
    "kolar": {
        "state": "Karnataka",
        "district": "Kolar",
        "village": "Kolar",
        "lat": 13.1367,
        "lng": 78.1292,
    },
    "bengaluru": {
        "state": "Karnataka",
        "district": "Bengaluru Urban",
        "village": "Bengaluru",
        "lat": 12.9716,
        "lng": 77.5946,
    },
    "bangalore": {
        "state": "Karnataka",
        "district": "Bengaluru Urban",
        "village": "Bengaluru",
        "lat": 12.9716,
        "lng": 77.5946,
    },
    "banglore": {
        "state": "Karnataka",
        "district": "Bengaluru Urban",
        "village": "Bengaluru",
        "lat": 12.9716,
        "lng": 77.5946,
    },
    "madiwala": {
        "state": "Karnataka",
        "district": "Bengaluru Urban",
        "village": "Madiwala, Bengaluru",
        "lat": 12.9229,
        "lng": 77.6237,
    },
    "kudlu": {
        "state": "Karnataka",
        "district": "Bengaluru Urban",
        "village": "Kudlu Gate, Bengaluru",
        "lat": 12.8877,
        "lng": 77.6427,
    },
    "whitefield": {
        "state": "Karnataka",
        "district": "Bengaluru Urban",
        "village": "Whitefield, Bengaluru",
        "lat": 12.9698,
        "lng": 77.7500,
    },
    "electronic city": {
        "state": "Karnataka",
        "district": "Bengaluru Urban",
        "village": "Electronic City, Bengaluru",
        "lat": 12.8407,
        "lng": 77.6764,
    },
    "kalyan nagar": {
        "state": "Karnataka",
        "district": "Bengaluru Urban",
        "village": "Kalyan Nagar, Bengaluru",
        "lat": 13.0191,
        "lng": 77.6465,
    },
    "koppal": {
        "state": "Karnataka",
        "district": "Koppal",
        "village": "Koppal",
        "lat": 15.3456,
        "lng": 76.1543,
    },
    "gadag": {
        "state": "Karnataka",
        "district": "Gadag",
        "village": "Gadag",
        "lat": 15.4315,
        "lng": 75.6355,
    },
    "haveri": {
        "state": "Karnataka",
        "district": "Haveri",
        "village": "Haveri",
        "lat": 14.7951,
        "lng": 75.3991,
    },
    "belur": {
        "state": "Karnataka",
        "district": "Hassan",
        "village": "Chikkanahalli, Belur",
        "lat": 13.1623,
        "lng": 75.8648,
    },
    "hassan": {
        "state": "Karnataka",
        "district": "Hassan",
        "village": "Hassan",
        "lat": 13.0068,
        "lng": 76.0996,
    },
}


def load_crop_catalog() -> dict[str, Any]:
    with open(DATA_DIR / "crop_catalog.json", encoding="utf-8") as f:
        return json.load(f)


def resolve_crop(raw_crop: str | None, catalog: dict[str, Any]) -> tuple[str, str, bool]:
    """
    Resolve legacy crop string to (crop_id, crop_display_name, is_supported_enum).
    """
    if not raw_crop or not str(raw_crop).strip():
        return "tomato", "Tomato", True

    cleaned = str(raw_crop).strip()
    lower = cleaned.lower()

    if lower in catalog:
        return lower, catalog[lower]["display_name"], True

    for crop_id, meta in catalog.items():
        if lower == meta["display_name"].lower() or lower == meta["agmarknet_name"].lower():
            return crop_id, meta["display_name"], True
        if lower in [a.lower() for a in meta.get("aliases", [])]:
            return crop_id, meta["display_name"], True

    slug = re.sub(r"[^a-z0-9]+", "_", lower).strip("_") or "unknown"
    return slug, cleaned, False


def _detect_city_anchor(text: str) -> dict[str, Any] | None:
    lower = text.lower()
    # Check specific sub-localities before city names
    priority_order = [
        "madiwala",
        "kudlu",
        "whitefield",
        "electronic city",
        "kalyan nagar",
        "belur",
        "belagavi",
        "hubballi",
        "dharwad",
        "kolar",
        "koppal",
        "gadag",
        "haveri",
        "hassan",
        "bengaluru",
        "bangalore",
        "banglore",
    ]
    for key in priority_order:
        if key in lower:
            return CITY_ANCHORS[key]
    return None


def _is_hubballi_fallback_coords(lat: float | None, lng: float | None) -> bool:
    if lat is None or lng is None:
        return False
    return abs(float(lat) - 15.3647) < 0.01 and abs(float(lng) - 75.1240) < 0.01


def normalize_location(raw_loc: Any, fallback_city: str = "Hubballi") -> dict[str, Any]:
    """
    Convert any legacy location shape into the Unified Location Object:
      { state, district, village, formatted_address, lat, lng }
    Fixes the Bengaluru/Hubballi GPS mismatch and missing coordinate cases.
    """
    if isinstance(raw_loc, str):
        raw_loc = {"formatted_address": raw_loc}
    elif not isinstance(raw_loc, dict):
        raw_loc = {}

    formatted_address = str(
        raw_loc.get("formatted_address")
        or raw_loc.get("address")
        or raw_loc.get("village_or_district")
        or ""
    ).strip()

    raw_lat = raw_loc.get("lat", raw_loc.get("latitude"))
    raw_lng = raw_loc.get("lng", raw_loc.get("longitude"))

    lat = float(raw_lat) if isinstance(raw_lat, (int, float)) else None
    lng = float(raw_lng) if isinstance(raw_lng, (int, float)) else None

    anchor = _detect_city_anchor(
        f"{formatted_address} {raw_loc.get('village', '')} {raw_loc.get('district', '')}"
    )

    # Fix Hubballi hardcoded fallback coords accidentally attached to a non-Hubballi address
    if anchor and anchor["district"] != "Dharwad" and _is_hubballi_fallback_coords(lat, lng):
        lat = anchor["lat"]
        lng = anchor["lng"]

    # Backfill missing coords
    if lat is None or lng is None:
        chosen = anchor or CITY_ANCHORS.get(fallback_city.lower(), CITY_ANCHORS["hubballi"])
        lat = chosen["lat"]
        lng = chosen["lng"]

    chosen_meta = anchor or CITY_ANCHORS.get(fallback_city.lower(), CITY_ANCHORS["hubballi"])

    state = str(raw_loc.get("state") or chosen_meta["state"]).strip()
    district = str(raw_loc.get("district") or chosen_meta["district"]).strip()
    village = str(raw_loc.get("village") or chosen_meta["village"]).strip()

    if not formatted_address:
        formatted_address = f"{village}, {district}, {state}"

    return {
        "state": state,
        "district": district,
        "village": village,
        "formatted_address": formatted_address,
        "lat": round(float(lat), 6),
        "lng": round(float(lng), 6),
    }


def parse_timestamp(val: Any) -> datetime | None:
    """Convert ISO strings into UTC datetime for Firestore Timestamp storage."""
    if val is None:
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    if isinstance(val, str):
        cleaned = val.strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(cleaned)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def is_demo_user_id(uid: str, doc_data: dict[str, Any]) -> bool:
    if doc_data.get("is_demo") is True:
        return True
    return uid.startswith("demo_") or uid in {"farmer_2", "buyer_2", "transporter_2"}


def build_user_migration(
    uid: str,
    data: dict[str, Any],
    server_ts_sentinel: Any,
    delete_sentinel: Any,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    Compute (public_user_updates, private_profile_payload) for users/{uid}.
    """
    is_demo = is_demo_user_id(uid, data)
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
            # Solve trust = (10.5 + rating_sum) / (3 + rating_count)
            rating_sum = round(max(0.0, trust_score * (3 + rating_count) - 10.5), 2)

    normalized_loc = normalize_location(data.get("location"))

    created_at_val = data.get("created_at")
    parsed_created = parse_timestamp(created_at_val) if isinstance(created_at_val, str) else created_at_val
    if parsed_created is None:
        parsed_created = server_ts_sentinel

    public_updates: dict[str, Any] = {
        "uid": data.get("uid") or uid,
        "role": data.get("role") or "farmer",
        "name": data.get("name") or "KisaanSaathi Member",
        "location": normalized_loc,
        "preferred_language": data.get("preferred_language") or "en",
        "user_status": user_status,
        "trust_score": trust_score,
        "rating_sum": rating_sum,
        "rating_count": rating_count,
        "completed_deals_count": deals_count,
        "is_demo": is_demo,
        "schema_version": SCHEMA_VERSION,
        "created_at": parsed_created,
        "updated_at": server_ts_sentinel,
    }

    # Remove private PII keys from public users/{uid}
    for pii_key in ("email", "phone", "soil_profile", "telegram_chat_id", "telegram_linked_at"):
        if pii_key in data:
            public_updates[pii_key] = delete_sentinel

    private_payload: dict[str, Any] = {
        "email": data.get("email") or "",
        "phone": data.get("phone"),
        "soil_profile": data.get("soil_profile"),
        "updated_at": server_ts_sentinel,
    }
    if "telegram_chat_id" in data:
        private_payload["telegram_chat_id"] = data["telegram_chat_id"]
    if "telegram_linked_at" in data:
        private_payload["telegram_linked_at"] = data["telegram_linked_at"]

    return public_updates, private_payload


def build_batch_migration(
    batch_id: str,
    data: dict[str, Any],
    user_demo_map: dict[str, bool],
    crop_catalog: dict[str, Any],
    server_ts_sentinel: Any,
    delete_sentinel: Any,
) -> tuple[dict[str, Any], str | None]:
    """
    Compute updates for inventory_batches/{batch_id}.
    Returns (updates_dict, optional_warning).
    """
    raw_crop = data.get("crop_id") or data.get("crop") or data.get("crop_display_name")
    crop_id, crop_display_name, is_supported = resolve_crop(raw_crop, crop_catalog)
    warning = None
    if not is_supported:
        warning = (
            f"Batch {batch_id} uses legacy crop '{raw_crop}' (mapped to crop_id='{crop_id}') "
            "which is outside the 9-crop v2.1 enum."
        )

    raw_loc = data.get("location") if "location" in data else data.get("farmer_location")
    normalized_loc = normalize_location(raw_loc)

    floor_price = data.get("floor_price_per_qtl")
    if floor_price is None:
        floor_price = data.get("min_price_per_qtl", 0.0)

    ai_recs = data.get("ai_recommendations")
    if ai_recs is None or not isinstance(ai_recs, list):
        ai_recs = []

    sim_state = data.get("simulation_state")
    if not sim_state:
        sim_state = "COMPLETED" if len(ai_recs) > 0 else "IDLE"

    farmer_id = str(data.get("farmer_id") or "")
    is_demo = bool(
        data.get("is_demo") is True
        or user_demo_map.get(farmer_id, False)
        or "demo" in batch_id
    )

    created_at_val = data.get("created_at")
    parsed_created = parse_timestamp(created_at_val) if isinstance(created_at_val, str) else created_at_val
    if parsed_created is None:
        parsed_created = server_ts_sentinel

    updates: dict[str, Any] = {
        "batch_id": data.get("batch_id") or batch_id,
        "farmer_id": farmer_id,
        "farmer_name": data.get("farmer_name") or "",
        "plot_id": data.get("plot_id"),
        "crop_id": crop_id,
        "crop_display_name": crop_display_name,
        "variety": data.get("variety") or "Standard",
        "quantity_qtl": float(data.get("quantity_qtl") or 0.0),
        "floor_price_per_qtl": float(floor_price or 0.0),
        "harvest_date": data.get("harvest_date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "location": normalized_loc,
        "status": data.get("status") or "PENDING_SIMULATION",
        "simulation_state": sim_state,
        "rejected_bids": data.get("rejected_bids") if isinstance(data.get("rejected_bids"), list) else [],
        "ai_recommendations": ai_recs,
        "is_demo": is_demo,
        "schema_version": SCHEMA_VERSION,
        "created_at": parsed_created,
        "updated_at": server_ts_sentinel,
    }

    legacy_keys = (
        "crop",
        "farmer_location",
        "min_price_per_qtl",
        "handshake_farmer_pin",
        "handshake_transporter_pin",
        "handshake_buyer_pin",
        "locked_buyer_id",
        "locked_transporter_id",
        "matched_at",
    )
    for k in legacy_keys:
        if k in data:
            updates[k] = delete_sentinel

    return updates, warning


def build_bid_migration(
    bid_id: str,
    data: dict[str, Any],
    user_docs: dict[str, dict[str, Any]],
    batch_demo_map: dict[str, bool],
    server_ts_sentinel: Any,
) -> dict[str, Any]:
    buyer_id = str(data.get("buyer_id") or "")
    batch_id = str(data.get("batch_id") or "")
    delivery_term = str(data.get("delivery_term") or "EX_FARM")

    buyer_profile = user_docs.get(buyer_id, {})
    buyer_status = data.get("buyer_status_snapshot") or buyer_profile.get("user_status") or "PROVISIONAL"

    if delivery_term == "FOR_MANDI":
        raw_delivery_loc = data.get("delivery_location") or buyer_profile.get("location")
        delivery_location = normalize_location(raw_delivery_loc)
    else:
        delivery_location = None

    is_demo = bool(
        data.get("is_demo") is True
        or is_demo_user_id(buyer_id, buyer_profile)
        or batch_demo_map.get(batch_id, False)
    )

    created_at_val = data.get("created_at")
    parsed_created = parse_timestamp(created_at_val) if isinstance(created_at_val, str) else created_at_val
    if parsed_created is None:
        parsed_created = server_ts_sentinel

    return {
        "bid_id": data.get("bid_id") or bid_id,
        "batch_id": batch_id,
        "buyer_id": buyer_id,
        "buyer_name": data.get("buyer_name") or buyer_profile.get("name") or "",
        "offered_price_per_qtl": float(data.get("offered_price_per_qtl") or 0.0),
        "delivery_term": delivery_term,
        "delivery_location": delivery_location,
        "buyer_trust_snapshot": float(data.get("buyer_trust_snapshot") or 3.5),
        "buyer_status_snapshot": buyer_status,
        "status": data.get("status") or "OPEN",
        "is_demo": is_demo,
        "schema_version": SCHEMA_VERSION,
        "created_at": parsed_created,
        "updated_at": server_ts_sentinel,
    }


def compute_trip1_price(
    distance_km: float,
    tariff_per_km: float,
    is_backhaul: bool,
    cleaning_charge: float,
    labour_charge: float,
    maintenance_charge: float,
) -> float:
    discount = DELTA_BACKHAUL if is_backhaul else 0.0
    freight = distance_km * tariff_per_km * (1.0 - discount)
    return round(freight + cleaning_charge + labour_charge + maintenance_charge, 2)


def get_demo_seed_routes(server_ts_sentinel: Any) -> dict[str, dict[str, Any]]:
    r1_surcharges = {"cleaning_charge": 300.0, "labour_charge": 600.0, "maintenance_charge": 400.0}
    r2_surcharges = {"cleaning_charge": 250.0, "labour_charge": 450.0, "maintenance_charge": 300.0}

    return {
        "route_demo_1": {
            "route_id": "route_demo_1",
            "transporter_id": "demo_transporter_uid",
            "transporter_name": "Raju Gounder (Express Haulage)",
            "vehicle_type": "Tata 407 (3.5T)",
            "capacity_qtl": 45.0,
            "origin_location": normalize_location("Hubballi APMC Gate, Dharwad, Karnataka"),
            "destination_location": normalize_location("Belagavi APMC Yard, Belagavi, Karnataka"),
            "declared_distance_km": 98.0,
            "tariff_per_km": 14.5,
            "is_backhaul": True,
            "surcharges": r1_surcharges,
            "estimated_trip1_price": compute_trip1_price(98.0, 14.5, True, **r1_surcharges),
            "transporter_trust_snapshot": 4.9,
            "status": "AVAILABLE",
            "claimed_batch_id": None,
            "is_demo": True,
            "schema_version": SCHEMA_VERSION,
            "created_at": server_ts_sentinel,
            "updated_at": server_ts_sentinel,
        },
        "route_demo_2": {
            "route_id": "route_demo_2",
            "transporter_id": "transporter_2",
            "transporter_name": "Mahesh Transport Services",
            "vehicle_type": "Mahindra Bolero Pickup (1.7T)",
            "capacity_qtl": 20.0,
            "origin_location": normalize_location("Dharwad Market Yard, Dharwad, Karnataka"),
            "destination_location": normalize_location("Hubballi APMC Amargol, Hubballi, Karnataka"),
            "declared_distance_km": 22.0,
            "tariff_per_km": 18.0,
            "is_backhaul": False,
            "surcharges": r2_surcharges,
            "estimated_trip1_price": compute_trip1_price(22.0, 18.0, False, **r2_surcharges),
            "transporter_trust_snapshot": 4.2,
            "status": "AVAILABLE",
            "claimed_batch_id": None,
            "is_demo": True,
            "schema_version": SCHEMA_VERSION,
            "created_at": server_ts_sentinel,
            "updated_at": server_ts_sentinel,
        },
    }


def get_demo_seed_plot(server_ts_sentinel: Any) -> dict[str, Any]:
    return {
        "plot_id": "plot_demo_1",
        "user_id": "demo_farmer_uid",
        "plot_name": "Navalgund Plot 1 (Red Soil Drip)",
        "location": normalize_location("Navalgund Taluk, Hubballi Mandi Road, Dharwad District, Karnataka"),
        "area_acres": 3.5,
        "irrigation_type": "drip",
        "current_crop_id": "tomato",
        "sowing_date": "2026-09-15",
        "soil_profile": None,
        "is_demo": True,
        "schema_version": SCHEMA_VERSION,
        "created_at": server_ts_sentinel,
        "updated_at": server_ts_sentinel,
    }


def _hash_pin(pin: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{pin}".encode("utf-8")).hexdigest()


def run_migration(apply_changes: bool = False) -> dict[str, Any]:
    from google.cloud.firestore_v1 import DELETE_FIELD, SERVER_TIMESTAMP
    from app.firebase_client import get_firestore_client

    db = get_firestore_client()
    crop_catalog = load_crop_catalog()

    summary: dict[str, Any] = {
        "mode": "APPLY" if apply_changes else "DRY_RUN",
        "users_migrated": 0,
        "private_profiles_written": 0,
        "batches_migrated": 0,
        "bids_migrated": 0,
        "routes_migrated": 0,
        "deals_migrated": 0,
        "demo_routes_seeded": 0,
        "demo_plots_seeded": 0,
        "warnings": [],
    }

    # ── 1. Migrate users -> public + private/profile ──
    user_docs: dict[str, dict[str, Any]] = {}
    user_demo_map: dict[str, bool] = {}

    print("\n[1/5] Scanning users...")
    for doc in db.collection("users").stream():
        data = doc.to_dict() or {}
        user_docs[doc.id] = data
        pub_updates, priv_payload = build_user_migration(
            doc.id, data, SERVER_TIMESTAMP, DELETE_FIELD
        )
        user_demo_map[doc.id] = pub_updates["is_demo"]
        user_docs[doc.id]["user_status"] = pub_updates["user_status"]
        user_docs[doc.id]["location"] = pub_updates["location"]

        old_loc = data.get("location")
        new_loc = pub_updates["location"]
        gps_fixed = (
            isinstance(old_loc, dict)
            and (
                old_loc.get("latitude") != new_loc["lat"]
                or old_loc.get("longitude") != new_loc["lng"]
            )
        )
        print(
            f"  user/{doc.id}: status={pub_updates['user_status']} trust={pub_updates['trust_score']} "
            f"is_demo={pub_updates['is_demo']} district={new_loc['district']}"
            + (" [GPS_FIXED]" if gps_fixed else "")
        )

        if apply_changes:
            user_ref = db.collection("users").document(doc.id)
            user_ref.set(pub_updates, merge=True)
            priv_ref = user_ref.collection("private").document("profile")
            # Preserve existing telegram_chat_id if already linked
            priv_existing = priv_ref.get()
            if priv_existing.exists:
                existing_priv = priv_existing.to_dict() or {}
                if "telegram_chat_id" in existing_priv:
                    priv_payload.setdefault("telegram_chat_id", existing_priv["telegram_chat_id"])
                if "telegram_linked_at" in existing_priv:
                    priv_payload.setdefault("telegram_linked_at", existing_priv["telegram_linked_at"])
            else:
                priv_payload.setdefault("telegram_chat_id", None)
                priv_payload.setdefault("telegram_linked_at", None)
            priv_ref.set(priv_payload, merge=True)

        summary["users_migrated"] += 1
        summary["private_profiles_written"] += 1

    # ── 2. Migrate inventory_batches ──
    batch_demo_map: dict[str, bool] = {}
    print("\n[2/5] Scanning inventory_batches...")
    for doc in db.collection("inventory_batches").stream():
        data = doc.to_dict() or {}
        updates, warning = build_batch_migration(
            doc.id, data, user_demo_map, crop_catalog, SERVER_TIMESTAMP, DELETE_FIELD
        )
        batch_demo_map[doc.id] = updates["is_demo"]
        if warning:
            summary["warnings"].append(warning)
            print(f"  [WARN] {warning}")

        print(
            f"  batch/{doc.id}: crop_id={updates['crop_id']} floor={updates['floor_price_per_qtl']} "
            f"sim_state={updates['simulation_state']} district={updates['location']['district']} "
            f"is_demo={updates['is_demo']}"
        )
        if apply_changes:
            db.collection("inventory_batches").document(doc.id).set(updates, merge=True)
        summary["batches_migrated"] += 1

    # ── 3. Migrate buyer_bids ──
    print("\n[3/5] Scanning buyer_bids...")
    for doc in db.collection("buyer_bids").stream():
        data = doc.to_dict() or {}
        updates = build_bid_migration(
            doc.id, data, user_docs, batch_demo_map, SERVER_TIMESTAMP
        )
        print(
            f"  bid/{doc.id}: term={updates['delivery_term']} "
            f"buyer_status={updates['buyer_status_snapshot']} is_demo={updates['is_demo']}"
        )
        if apply_changes:
            db.collection("buyer_bids").document(doc.id).set(updates, merge=True)
        summary["bids_migrated"] += 1

    # ── 4. Normalize existing transporter_routes & deals_and_reviews ──
    print("\n[4/5] Scanning transporter_routes & deals_and_reviews...")
    for doc in db.collection("transporter_routes").stream():
        data = doc.to_dict() or {}
        if data.get("schema_version") == SCHEMA_VERSION and "origin_location" in data:
            continue
        is_backhaul = bool(data.get("is_backhaul", False))
        dist = float(data.get("declared_distance_km") or data.get("distance_km") or 0.0)
        tariff = float(data.get("tariff_per_km") or 0.0)
        surcharges = data.get("surcharges") or {
            "cleaning_charge": float(data.get("cleaning_charge") or 0.0),
            "labour_charge": float(data.get("labour_charge") or 0.0),
            "maintenance_charge": float(data.get("maintenance_charge") or 0.0),
        }
        updates = {
            "route_id": doc.id,
            "origin_location": normalize_location(data.get("origin_location") or data.get("origin")),
            "destination_location": normalize_location(
                data.get("destination_location") or data.get("destination")
            ),
            "declared_distance_km": dist,
            "surcharges": surcharges,
            "estimated_trip1_price": compute_trip1_price(
                dist,
                tariff,
                is_backhaul,
                surcharges["cleaning_charge"],
                surcharges["labour_charge"],
                surcharges["maintenance_charge"],
            ),
            "is_demo": bool(data.get("is_demo") is True or user_demo_map.get(str(data.get("transporter_id")), False)),
            "schema_version": SCHEMA_VERSION,
            "updated_at": SERVER_TIMESTAMP,
        }
        for legacy_k in ("origin", "destination", "distance_km", "cleaning_charge", "labour_charge", "maintenance_charge", "total_vehicle_price"):
            if legacy_k in data:
                updates[legacy_k] = DELETE_FIELD
        print(f"  route/{doc.id}: normalized v2.1")
        if apply_changes:
            db.collection("transporter_routes").document(doc.id).set(updates, merge=True)
        summary["routes_migrated"] += 1

    for doc in db.collection("deals_and_reviews").stream():
        data = doc.to_dict() or {}
        pins = data.get("verification_pins") or {}
        if "farmgate_otp" in pins or "scale_otp" in pins:
            salt = doc.id
            f_otp = str(pins.get("farmgate_otp") or "")
            s_otp = str(pins.get("scale_otp") or "")
            new_pins = {
                "farmgate_otp_hash": _hash_pin(f_otp, salt) if f_otp else pins.get("farmgate_otp_hash"),
                "scale_otp_hash": _hash_pin(s_otp, salt) if s_otp else pins.get("scale_otp_hash"),
                "farmgate_verified": bool(pins.get("farmgate_verified", False)),
                "scale_verified": bool(pins.get("scale_verified", False)),
                "farmgate_verified_at": pins.get("farmgate_verified_at"),
                "scale_verified_at": pins.get("scale_verified_at"),
            }
            print(f"  deal/{doc.id}: isolating plaintext OTPs into secrets/")
            if apply_changes:
                deal_ref = db.collection("deals_and_reviews").document(doc.id)
                deal_ref.set(
                    {
                        "verification_pins": new_pins,
                        "schema_version": SCHEMA_VERSION,
                        "updated_at": SERVER_TIMESTAMP,
                    },
                    merge=True,
                )
                if f_otp:
                    deal_ref.collection("secrets").document("farmer").set(
                        {"farmgate_otp": f_otp, "created_at": SERVER_TIMESTAMP},
                        merge=True,
                    )
                if s_otp and data.get("delivery_term") != "EX_FARM":
                    deal_ref.collection("secrets").document("buyer").set(
                        {"scale_otp": s_otp, "created_at": SERVER_TIMESTAMP},
                        merge=True,
                    )
            summary["deals_migrated"] += 1

    # ── 5. Seed demo transporter_routes & demo_farmer_uid plot ──
    print("\n[5/5] Seeding demo routes & demo plot...")
    demo_routes = get_demo_seed_routes(SERVER_TIMESTAMP)
    for route_id, route_doc in demo_routes.items():
        print(
            f"  seed route/{route_id}: {route_doc['origin_location']['village']} -> "
            f"{route_doc['destination_location']['village']} (backhaul={route_doc['is_backhaul']}, "
            f"trip1=Rs {route_doc['estimated_trip1_price']})"
        )
        if apply_changes:
            db.collection("transporter_routes").document(route_id).set(route_doc, merge=True)
        summary["demo_routes_seeded"] += 1

    demo_plot = get_demo_seed_plot(SERVER_TIMESTAMP)
    print(
        f"  seed users/demo_farmer_uid/plots/plot_demo_1: crop={demo_plot['current_crop_id']} "
        f"area={demo_plot['area_acres']}ac irrigation={demo_plot['irrigation_type']}"
    )
    if apply_changes:
        db.collection("users").document("demo_farmer_uid").collection("plots").document("plot_demo_1").set(
            demo_plot, merge=True
        )
    summary["demo_plots_seeded"] += 1

    print("\n=== Migration Summary ===")
    print(json.dumps(summary, indent=2))
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="KisaanSaathi Firestore v2.1 Migration")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true", help="Inspect changes without writing (default)")
    group.add_argument("--apply", action="store_true", help="Apply migration writes to Firestore")
    args = parser.parse_args()

    run_migration(apply_changes=bool(args.apply))


if __name__ == "__main__":
    main()
