"""
routing_tools.py — CrewAI Tools for the Logistics & Risk Agent.

Spec Sections 1.7, 2.2, 3.3:
  1. get_distance        — Google Routes -> OSRM -> Local matrix fallback (4s timeout)
  2. get_decay_rate      — Lookup crop shrinkage & storage metadata in data/crop_catalog.json
                           (with horticultural_decay.json fallback for legacy crops)
  3. get_available_routes — Query Firestore transporter_routes (status == "AVAILABLE")
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from crewai.tools import tool

from app.config import get_crew_runtime_context, record_source_telemetry, settings
from app.firebase_client import get_firestore_client

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
ROUTING_TIMEOUT_SECONDS = 4.0


@tool("Get Distance Between Locations")
def get_distance(origin: str, destination: str) -> str:
    """
    Get distance in km and duration between two locations using 3-tier fallback:
      1. Google Routes / Distance Matrix API (4s timeout)
      2. OSRM public API (4s timeout)
      3. Local distance matrix JSON (last resort)

    Args:
        origin: Origin location name or "lat,lng" coordinates.
        destination: Destination location name or "lat,lng" coordinates.
    """
    google_key = settings.GOOGLE_MAPS_API_KEY
    if google_key:
        try:
            result = _google_routes_distance(origin, destination, google_key)
            if result:
                record_source_telemetry("routing", str(result.get("source") or "google_routes"))
                return json.dumps(result)
        except Exception:
            pass

    try:
        result = _osrm_distance(origin, destination)
        if result:
            record_source_telemetry("routing", str(result.get("source") or "osrm"))
            return json.dumps(result)
    except Exception:
        pass

    result = _local_matrix_distance(origin, destination)
    record_source_telemetry("routing", str(result.get("source") or "local_matrix"))
    return json.dumps(result)


def _google_routes_distance(
    origin: str, destination: str, api_key: str
) -> dict[str, Any] | None:
    """Call Google Maps Distance Matrix API (4s timeout)."""
    url = "https://maps.googleapis.com/maps/api/distancematrix/json"
    resp = httpx.get(
        url,
        params={
            "origins": origin,
            "destinations": destination,
            "key": api_key,
            "units": "metric",
        },
        timeout=ROUTING_TIMEOUT_SECONDS,
    )
    if resp.status_code != 200:
        return None

    data = resp.json()
    rows = data.get("rows", [])
    if not rows:
        return None

    elements = rows[0].get("elements", [])
    if not elements or elements[0].get("status") != "OK":
        return None

    element = elements[0]
    distance_m = element["distance"]["value"]
    duration_s = element["duration"]["value"]

    return {
        "distance_km": round(distance_m / 1000.0, 1),
        "duration_hr": round(duration_s / 3600.0, 2),
        "source": "google_routes",
    }


def _osrm_distance(origin: str, destination: str) -> dict[str, Any] | None:
    """Call public OSRM routing API (4s timeout) for 'lat,lng' coordinates."""
    try:
        orig_parts = origin.split(",")
        dest_parts = destination.split(",")
        if len(orig_parts) == 2 and len(dest_parts) == 2:
            orig_coord = f"{float(orig_parts[1].strip())},{float(orig_parts[0].strip())}"
            dest_coord = f"{float(dest_parts[1].strip())},{float(dest_parts[0].strip())}"
        else:
            return None
    except (ValueError, IndexError):
        return None

    url = f"http://router.project-osrm.org/route/v1/driving/{orig_coord};{dest_coord}"
    resp = httpx.get(url, params={"overview": "false"}, timeout=ROUTING_TIMEOUT_SECONDS)

    if resp.status_code != 200:
        return None

    data = resp.json()
    routes = data.get("routes", [])
    if not routes:
        return None

    route = routes[0]
    distance_m = route.get("distance", 0)
    duration_s = route.get("duration", 0)

    return {
        "distance_km": round(distance_m / 1000.0, 1),
        "duration_hr": round(duration_s / 3600.0, 2),
        "source": "osrm",
    }


def _normalize_city_alias(raw: str) -> str:
    city = _extract_city_name(raw)
    cleaned = city
    for token in ("APMC", "Mandi", "Market", "Yard"):
        cleaned = cleaned.replace(token, " ")
    cleaned = " ".join(cleaned.split()).strip()
    alias_map = {
        "bangalore": "Bengaluru",
        "bengaluru urban": "Bengaluru",
        "hubli": "Hubballi",
        "belgaum": "Belagavi",
    }
    return alias_map.get(cleaned.lower(), cleaned or city)


def _local_matrix_distance(origin: str, destination: str) -> dict[str, Any]:
    """Look up distance from local_distance_matrix.json (bidirectional key check)."""
    matrix_path = DATA_DIR / "local_distance_matrix.json"
    if not matrix_path.exists():
        return {
            "error": f"No distance data for {origin} -> {destination}",
            "distance_km": 0.0,
            "duration_hr": 0.0,
            "source": "none",
        }

    with open(matrix_path, encoding="utf-8") as f:
        matrix = json.load(f)

    origin_city = _normalize_city_alias(origin)
    dest_city = _normalize_city_alias(destination)

    for key in [f"{origin_city}-{dest_city}", f"{dest_city}-{origin_city}"]:
        if key in matrix:
            entry = matrix[key]
            return {
                "distance_km": entry["distance_km"],
                "duration_hr": entry["duration_hr"],
                "source": "local_matrix",
            }

    return {
        "error": f"No distance data for {origin_city} -> {dest_city}",
        "distance_km": 0.0,
        "duration_hr": 0.0,
        "source": "none",
    }


def _extract_city_name(location: str) -> str:
    """Extract city name from address string or preserve 'lat,lng' coords."""
    parts = location.split(",")
    if len(parts) == 2:
        try:
            float(parts[0].strip())
            float(parts[1].strip())
            return location
        except ValueError:
            pass
    return parts[0].strip()


@tool("Get Crop Decay Rate")
def get_decay_rate(crop: str) -> str:
    """
    Look up post-harvest shrinkage rate and cold storage metadata from crop_catalog.json
    (falling back to horticultural_decay.json for legacy crops).

    Args:
        crop: Crop ID or display name (e.g., "tomato", "Tomato", "Onion").
    """
    catalog_path = DATA_DIR / "crop_catalog.json"
    if catalog_path.exists():
        with open(catalog_path, encoding="utf-8") as f:
            catalog = json.load(f)
        norm = crop.strip().lower()
        matched_id = None
        if norm in catalog:
            matched_id = norm
        else:
            for cid, meta in catalog.items():
                if norm == meta["display_name"].lower() or norm in [a.lower() for a in meta.get("aliases", [])]:
                    matched_id = cid
                    break

        if matched_id:
            ph = catalog[matched_id]["post_harvest"]
            rate_range = ph["shrinkage_pct_per_100km"]
            midpoint = round((rate_range[0] + rate_range[1]) / 2.0, 4)
            return json.dumps({
                "crop": crop,
                "crop_id": matched_id,
                "shrinkage_rate_percent": midpoint,
                "range": rate_range,
                "max_cold_storage_days": ph["max_cold_storage_days"],
                "cold_storage_inr_qtl_mo": ph["cold_storage_inr_qtl_mo"],
                "storage_shrinkage_pct_per_month": ph["storage_shrinkage_pct_per_month"],
                "source": "crop_catalog.json",
            })

    decay_path = DATA_DIR / "horticultural_decay.json"
    if decay_path.exists():
        with open(decay_path, encoding="utf-8") as f:
            decay_data = json.load(f)
        if crop in decay_data:
            rate_range = decay_data[crop]["shrinkage_rate_percent_per_100km"]
            midpoint = (rate_range[0] + rate_range[1]) / 2.0
            return json.dumps({
                "crop": crop,
                "shrinkage_rate_percent": midpoint,
                "range": rate_range,
                "source": "horticultural_decay.json",
            })

    return json.dumps({
        "crop": crop,
        "shrinkage_rate_percent": 1.0,
        "source": "default_fallback",
        "note": f"No decay data for '{crop}', using default 1.0%",
    })


_GEOHASH_BASE32 = "0123456789bcdefghjkmnpqrstuvwxyz"
MAX_ROUTE_PROXIMITY_KM = 40.0


def encode_geohash(lat: float, lng: float, precision: int = 5) -> str:
    """Encode WGS-84 (lat, lng) into a base32 geohash string."""
    lat_interval = [-90.0, 90.0]
    lng_interval = [-180.0, 180.0]
    geohash: list[str] = []
    bits = [16, 8, 4, 2, 1]
    bit = 0
    ch = 0
    even = True

    while len(geohash) < precision:
        if even:
            mid = (lng_interval[0] + lng_interval[1]) / 2.0
            if lng > mid:
                ch |= bits[bit]
                lng_interval[0] = mid
            else:
                lng_interval[1] = mid
        else:
            mid = (lat_interval[0] + lat_interval[1]) / 2.0
            if lat > mid:
                ch |= bits[bit]
                lat_interval[0] = mid
            else:
                lat_interval[1] = mid
        even = not even
        if bit < 4:
            bit += 1
        else:
            geohash.append(_GEOHASH_BASE32[ch])
            bit = 0
            ch = 0
    return "".join(geohash)


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance between two coordinates in kilometers."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(a)), 2)


def _parse_utc_dt(val: Any) -> datetime | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo is not None else val.replace(tzinfo=timezone.utc)
    if hasattr(val, "ToDatetime"):
        dt = val.ToDatetime()
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    if isinstance(val, str):
        try:
            dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _coords_from_loc(loc: Any) -> tuple[float, float] | None:
    if not isinstance(loc, dict):
        return None
    lat = loc.get("lat")
    lng = loc.get("lng")
    if isinstance(lat, (int, float)) and isinstance(lng, (int, float)) and (lat != 0 or lng != 0):
        return float(lat), float(lng)
    return None


def is_route_eligible_for_batch(
    route: dict[str, Any],
    batch_location: dict[str, Any] | None = None,
    delivery_location: dict[str, Any] | None = None,
    *,
    batch_is_demo: bool | None = None,
    batch_demo_owner_uid: str | None = None,
    batch_dispatch_deadline: datetime | None = None,
    now: datetime | None = None,
    max_distance_km: float = MAX_ROUTE_PROXIMITY_KM,
) -> bool:
    """
    Spec v3.0 §3.4 Spatial & Temporal Matching Contract:
      1. status == 'AVAILABLE'
      2. Temporal window: available_until > now, available_from <= dispatch_deadline (when set)
      3. Same-realm check (is_demo + demo_owner_uid)
      4. Proximity <= 40 km between route origin & batch location (and route dest & delivery location)
    """
    if str(route.get("status") or "AVAILABLE") != "AVAILABLE":
        return False

    if batch_is_demo is not None:
        r_demo = bool(route.get("is_demo", False))
        if r_demo != bool(batch_is_demo):
            return False
        if r_demo and batch_demo_owner_uid and route.get("demo_owner_uid") not in (None, batch_demo_owner_uid):
            return False

    current_time = now or datetime.now(timezone.utc)
    avail_until = _parse_utc_dt(route.get("available_until"))
    if avail_until is not None and avail_until <= current_time:
        return False

    avail_from = _parse_utc_dt(route.get("available_from"))
    if avail_from is not None and batch_dispatch_deadline is not None and avail_from > batch_dispatch_deadline:
        return False

    batch_coords = _coords_from_loc(batch_location)
    origin_coords = _coords_from_loc(route.get("origin_location"))
    if batch_coords and origin_coords:
        if haversine_km(batch_coords[0], batch_coords[1], origin_coords[0], origin_coords[1]) > max_distance_km:
            return False

    dest_target = _coords_from_loc(delivery_location)
    route_dest = _coords_from_loc(route.get("destination_location"))
    if dest_target and route_dest:
        if haversine_km(dest_target[0], dest_target[1], route_dest[0], route_dest[1]) > max_distance_km:
            return False

    return True


@tool("Get Available Transporter Routes")
def get_available_routes(origin_area: str) -> str:
    """
    Query Firestore (or active simulation context) for AVAILABLE transporter routes.

    Args:
        origin_area: Farmer district/village context string.
    """
    ctx = get_crew_runtime_context()
    if ctx and isinstance(ctx.get("routes"), list):
        formatted: list[dict[str, Any]] = []
        for route in ctx["routes"]:
            origin_loc = route.get("origin_location") or {}
            dest_loc = route.get("destination_location") or {}
            surcharges = route.get("surcharges") or {}
            formatted.append({
                "route_id": route.get("route_id", ""),
                "transporter_id": route.get("transporter_id", ""),
                "transporter_name": route.get("transporter_name", ""),
                "vehicle_type": route.get("vehicle_type", ""),
                "capacity_qtl": float(route.get("capacity_qtl") or 0.0),
                "origin": origin_loc.get("village") or origin_loc.get("district") or route.get("origin", ""),
                "destination": dest_loc.get("village") or dest_loc.get("district") or route.get("destination", ""),
                "origin_location": origin_loc,
                "destination_location": dest_loc,
                "distance_km": float(route.get("declared_distance_km") or route.get("distance_km") or 0.0),
                "is_backhaul": bool(route.get("is_backhaul", False)),
                "tariff_per_km": float(route.get("tariff_per_km") or 0.0),
                "surcharges": {
                    "cleaning_charge": float(surcharges.get("cleaning_charge", 0.0)),
                    "labour_charge": float(surcharges.get("labour_charge", 0.0)),
                    "maintenance_charge": float(surcharges.get("maintenance_charge", 0.0)),
                },
                "estimated_trip1_price": float(route.get("estimated_trip1_price") or 0.0),
                "transporter_trust_snapshot": float(route.get("transporter_trust_snapshot") or 3.5),
            })
        return json.dumps(formatted, indent=2, default=str)

    db = get_firestore_client()
    route_docs = (
        db.collection("transporter_routes")
        .where("status", "==", "AVAILABLE")
        .stream()
    )

    routes: list[dict[str, Any]] = []
    for doc in route_docs:
        route = doc.to_dict() or {}
        origin_loc = route.get("origin_location") or {}
        dest_loc = route.get("destination_location") or {}
        surcharges = route.get("surcharges") or {}

        origin_label = (
            origin_loc.get("village")
            or origin_loc.get("district")
            or route.get("origin", "")
        )
        dest_label = (
            dest_loc.get("village")
            or dest_loc.get("district")
            or route.get("destination", "")
        )

        routes.append({
            "route_id": doc.id,
            "transporter_id": route.get("transporter_id", ""),
            "transporter_name": route.get("transporter_name", ""),
            "vehicle_type": route.get("vehicle_type", ""),
            "capacity_qtl": float(route.get("capacity_qtl") or 0.0),
            "origin": origin_label,
            "destination": dest_label,
            "origin_location": origin_loc,
            "destination_location": dest_loc,
            "distance_km": float(route.get("declared_distance_km") or route.get("distance_km") or 0.0),
            "is_backhaul": bool(route.get("is_backhaul", False)),
            "tariff_per_km": float(route.get("tariff_per_km") or 0.0),
            "surcharges": {
                "cleaning_charge": float(surcharges.get("cleaning_charge", route.get("cleaning_charge", 0.0))),
                "labour_charge": float(surcharges.get("labour_charge", route.get("labour_charge", 0.0))),
                "maintenance_charge": float(surcharges.get("maintenance_charge", route.get("maintenance_charge", 0.0))),
            },
            "estimated_trip1_price": float(route.get("estimated_trip1_price") or route.get("total_vehicle_price") or 0.0),
            "transporter_trust_snapshot": float(route.get("transporter_trust_snapshot") or 3.5),
        })

    return json.dumps(routes, indent=2, default=str)
