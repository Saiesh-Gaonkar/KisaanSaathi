"""
seed_live_marketplace_for_farmer.py — Idempotent Live Firestore (v3.0) Seeder for Farmer Saiesh Gaonkar.

Adds verified live wholesalers, live transporters, live AVAILABLE transporter routes
(standard & backhaul), farmer plots, listed harvest batches + private floor terms,
and sealed OPEN wholesaler bids matching Firestore v3.0 security rules.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import firebase_admin
from firebase_admin import credentials, firestore

ENGINE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ENGINE_DIR))

from app.tools.routing_tools import encode_geohash  # noqa: E402

FARMER_UID = "r1ZbY84AWoRDTixxEffNB3wUEs72"


def _loc(
    *,
    state_code: str,
    state: str,
    district_code: str,
    district: str,
    taluk: str,
    village: str,
    pincode: str,
    nearest_mandi_id: str,
    formatted_address: str,
    lat: float,
    lng: float,
) -> dict:
    return {
        "state_code": state_code,
        "state": state,
        "district_code": district_code,
        "district": district,
        "taluk": taluk,
        "village": village,
        "pincode": pincode,
        "nearest_mandi_id": nearest_mandi_id,
        "formatted_address": formatted_address,
        "lat": float(lat),
        "lng": float(lng),
        "geohash": encode_geohash(lat, lng, 5),
        "source": "geocode",
    }


def _coarse(loc: dict) -> dict:
    lat = round(float(loc["lat"]), 2)
    lng = round(float(loc["lng"]), 2)
    return {
        **loc,
        "lat": lat,
        "lng": lng,
        "geohash": encode_geohash(lat, lng, 5),
    }


def main() -> None:
    cred_path = ENGINE_DIR / "kisaansaathi-28cec-firebase-adminsdk-fbsvc-1a3452a524.json"
    cred = credentials.Certificate(str(cred_path))
    try:
        firebase_admin.get_app()
    except ValueError:
        firebase_admin.initialize_app(cred, {"projectId": "kisaansaathi-28cec"})

    db = firestore.client()
    now_utc = datetime.now(timezone.utc)

    farmer_snap = db.collection("users").document(FARMER_UID).get()
    if not farmer_snap.exists:
        raise RuntimeError(f"Farmer document users/{FARMER_UID} does not exist.")
    farmer_data = farmer_snap.to_dict() or {}
    print(f"Target farmer verified: {farmer_data.get('name')} ({FARMER_UID})")

    hubballi = _loc(
        state_code="KA",
        state="Karnataka",
        district_code="KA_DWD",
        district="Dharwad",
        taluk="Hubballi",
        village="Hubballi",
        pincode="580025",
        nearest_mandi_id="apmc_hubballi_amaragol",
        formatted_address="Amargol APMC Yard, Hubballi, Dharwad, Karnataka 580025",
        lat=15.3647,
        lng=75.1240,
    )
    dharwad = _loc(
        state_code="KA",
        state="Karnataka",
        district_code="KA_DWD",
        district="Dharwad",
        taluk="Dharwad",
        village="Dharwad",
        pincode="580001",
        nearest_mandi_id="apmc_dharwad",
        formatted_address="PB Road Agri Market, Dharwad, Karnataka 580001",
        lat=15.4589,
        lng=75.0078,
    )
    belagavi = _loc(
        state_code="KA",
        state="Karnataka",
        district_code="KA_BGM",
        district="Belagavi",
        taluk="Belagavi",
        village="Belagavi APMC",
        pincode="590010",
        nearest_mandi_id="apmc_belagavi",
        formatted_address="Central APMC Yard, Belagavi, Karnataka 590010",
        lat=15.8497,
        lng=74.4977,
    )
    haveri = _loc(
        state_code="KA",
        state="Karnataka",
        district_code="KA_HVR",
        district="Haveri",
        taluk="Byadgi",
        village="Byadgi",
        pincode="581106",
        nearest_mandi_id="apmc_byadgi",
        formatted_address="Byadgi Mandi Road, Haveri, Karnataka 581106",
        lat=14.7951,
        lng=75.4004,
    )
    koppal = _loc(
        state_code="KA",
        state="Karnataka",
        district_code="KA_KPL",
        district="Koppal",
        taluk="Gangavathi",
        village="Gangavathi",
        pincode="583227",
        nearest_mandi_id="apmc_gangavathi",
        formatted_address="Highway Agro Freight Terminal, Koppal, Karnataka 583227",
        lat=15.3456,
        lng=76.1543,
    )
    kolar = _loc(
        state_code="KA",
        state="Karnataka",
        district_code="KA_KLR",
        district="Kolar",
        taluk="Kolar",
        village="Kolar APMC",
        pincode="563101",
        nearest_mandi_id="apmc_kolar",
        formatted_address="Kolar Tomato APMC Yard, Kolar, Karnataka 563101",
        lat=13.1367,
        lng=78.1292,
    )
    bengaluru = _loc(
        state_code="KA",
        state="Karnataka",
        district_code="KA_BLR",
        district="Bengaluru Urban",
        taluk="Yeshwanthpur",
        village="Yeshwanthpur APMC",
        pincode="560022",
        nearest_mandi_id="apmc_bengaluru_yeshwanthpur",
        formatted_address="Yeshwanthpur APMC Complex, Bengaluru, Karnataka 560022",
        lat=13.0250,
        lng=77.5480,
    )
    pune = _loc(
        state_code="MH",
        state="Maharashtra",
        district_code="MH_PUN",
        district="Pune",
        taluk="Gultekdi",
        village="Gultekdi Market Yard",
        pincode="411037",
        nearest_mandi_id="apmc_pune_gultekdi",
        formatted_address="Sri Chhatrapati Shivaji Market Yard, Pune, Maharashtra 411037",
        lat=18.4871,
        lng=73.8689,
    )

    # ------------------------------------------------------------------
    # 1. Seed 5 Live Wholesalers & 6 Live Transporters (v3.0, is_demo=False)
    # ------------------------------------------------------------------
    marketplace_users = [
        # Wholesalers
        {
            "uid": "buyer_ka_freshmart",
            "name": "FreshMart Agro Traders (Belagavi)",
            "role": "wholesaler",
            "location": belagavi,
            "preferred_language": "en",
            "user_status": "VERIFIED",
            "trust_score": 4.8,
            "rating_sum": 163.2,
            "rating_count": 34,
            "completed_deals_count": 34,
            "email": "procurement@freshmart-agro.in",
        },
        {
            "uid": "buyer_ka_hubballi_exports",
            "name": "Hubballi Commodity Exports Pvt Ltd",
            "role": "wholesaler",
            "location": hubballi,
            "preferred_language": "kn",
            "user_status": "VERIFIED",
            "trust_score": 4.7,
            "rating_sum": 103.4,
            "rating_count": 22,
            "completed_deals_count": 22,
            "email": "buying@hubballicommodities.in",
        },
        {
            "uid": "buyer_ka_kolar_mandi",
            "name": "Sri Venkateshwara Tomato Guild",
            "role": "wholesaler",
            "location": kolar,
            "preferred_language": "kn",
            "user_status": "VERIFIED",
            "trust_score": 4.6,
            "rating_sum": 82.8,
            "rating_count": 18,
            "completed_deals_count": 18,
            "email": "mandi@svtomatoguild.in",
        },
        {
            "uid": "buyer_ka_bengaluru_retail",
            "name": "Namma Basket Fresh Supply",
            "role": "wholesaler",
            "location": bengaluru,
            "preferred_language": "en",
            "user_status": "VERIFIED",
            "trust_score": 4.9,
            "rating_sum": 200.9,
            "rating_count": 41,
            "completed_deals_count": 41,
            "email": "sourcing@nammabasket.in",
        },
        {
            "uid": "buyer_mh_pune_wholesale",
            "name": "Sahyadri Fresh Wholesale Hub",
            "role": "wholesaler",
            "location": pune,
            "preferred_language": "mr",
            "user_status": "VERIFIED",
            "trust_score": 4.5,
            "rating_sum": 67.5,
            "rating_count": 15,
            "completed_deals_count": 15,
            "email": "trade@sahyadrifresh.in",
        },
        # Transporters
        {
            "uid": "trans_ka_express",
            "name": "Express Agri Haulage (Dharwad)",
            "role": "transporter",
            "location": dharwad,
            "preferred_language": "en",
            "user_status": "VERIFIED",
            "trust_score": 4.9,
            "rating_sum": 156.8,
            "rating_count": 32,
            "completed_deals_count": 32,
            "email": "dispatch@expressagri.in",
        },
        {
            "uid": "trans_ka_malnad",
            "name": "Malnad Cold Chain Carriers",
            "role": "transporter",
            "location": haveri,
            "preferred_language": "kn",
            "user_status": "VERIFIED",
            "trust_score": 4.7,
            "rating_sum": 89.3,
            "rating_count": 19,
            "completed_deals_count": 19,
            "email": "fleet@malnadcoldchain.in",
        },
        {
            "uid": "trans_ka_tungabhadra",
            "name": "Tungabhadra Transport Co-op",
            "role": "transporter",
            "location": koppal,
            "preferred_language": "kn",
            "user_status": "VERIFIED",
            "trust_score": 4.5,
            "rating_sum": 63.0,
            "rating_count": 14,
            "completed_deals_count": 14,
            "email": "coop@tungabhadrahaul.in",
        },
        {
            "uid": "trans_ka_kittur",
            "name": "Kittur Rani Express Fleet",
            "role": "transporter",
            "location": belagavi,
            "preferred_language": "kn",
            "user_status": "VERIFIED",
            "trust_score": 4.8,
            "rating_sum": 129.6,
            "rating_count": 27,
            "completed_deals_count": 27,
            "email": "ops@kitturfleet.in",
        },
        {
            "uid": "trans_ka_deccan",
            "name": "Deccan Highway Reefer Fleet",
            "role": "transporter",
            "location": hubballi,
            "preferred_language": "hi",
            "user_status": "VERIFIED",
            "trust_score": 4.6,
            "rating_sum": 96.6,
            "rating_count": 21,
            "completed_deals_count": 21,
            "email": "bookings@deccanreefer.in",
        },
        {
            "uid": "trans_ka_coastal",
            "name": "Coastal Konkan Agri Logistics",
            "role": "transporter",
            "location": bengaluru,
            "preferred_language": "en",
            "user_status": "VERIFIED",
            "trust_score": 4.7,
            "rating_sum": 75.2,
            "rating_count": 16,
            "completed_deals_count": 16,
            "email": "cargo@coastalkonkan.in",
        },
    ]

    for mu in marketplace_users:
        email = mu["email"]
        pub_doc = {
            "uid": mu["uid"],
            "role": mu["role"],
            "name": mu["name"],
            "location": mu["location"],
            "preferred_language": mu["preferred_language"],
            "user_status": mu["user_status"],
            "trust_score": mu["trust_score"],
            "rating_sum": mu["rating_sum"],
            "rating_count": mu["rating_count"],
            "completed_deals_count": mu["completed_deals_count"],
            "payment_defaults_count": 0,
            "is_demo": False,
            "demo_owner_uid": None,
            "schema_version": "3.0",
            "created_at": firestore.SERVER_TIMESTAMP,
            "updated_at": firestore.SERVER_TIMESTAMP,
        }
        priv_doc = {
            "email": email,
            "phone": None,
            "soil_profile": None,
            "is_demo": False,
            "demo_owner_uid": None,
            "schema_version": "3.0",
            "created_at": firestore.SERVER_TIMESTAMP,
            "updated_at": firestore.SERVER_TIMESTAMP,
        }
        db.collection("users").document(mu["uid"]).set(pub_doc, merge=True)
        db.collection("users").document(mu["uid"]).collection("private").document("profile").set(priv_doc, merge=True)

    print(f"Seeded {sum(1 for u in marketplace_users if u['role'] == 'wholesaler')} live wholesalers & {sum(1 for u in marketplace_users if u['role'] == 'transporter')} live transporters.")

    # ------------------------------------------------------------------
    # 2. Seed 8 Live AVAILABLE Transporter Routes (is_demo=False)
    # ------------------------------------------------------------------
    avail_from = now_utc - timedelta(hours=2)
    avail_until = now_utc + timedelta(days=10)

    def _trip1_price(dist_km: float, tariff: float, backhaul: bool, surcharges: dict) -> float:
        factor = 0.65 if backhaul else 1.0
        base = dist_km * tariff * factor
        return round(base + sum(surcharges.values()), 2)

    routes_spec = [
        ("route_ka_hubballi_belagavi_backhaul", "trans_ka_kittur", "Eicher 14ft Backhaul Truck", 80.0, hubballi, belagavi, 98.0, 18.0, True, {"cleaning_charge": 250.0, "labour_charge": 500.0, "maintenance_charge": 350.0}),
        ("route_ka_hubballi_apmc_pickup", "trans_ka_express", "Mahindra Bolero Pickup", 30.0, hubballi, hubballi, 14.0, 22.0, False, {"cleaning_charge": 150.0, "labour_charge": 350.0, "maintenance_charge": 200.0}),
        ("route_ka_hubballi_dharwad_shuttle", "trans_ka_express", "Tata 407 Farm Tempo (Backhaul)", 45.0, hubballi, dharwad, 22.0, 20.0, True, {"cleaning_charge": 200.0, "labour_charge": 400.0, "maintenance_charge": 250.0}),
        ("route_ka_hubballi_haveri_backhaul", "trans_ka_malnad", "16ft Covered Eicher (Backhaul)", 65.0, hubballi, haveri, 76.0, 21.0, True, {"cleaning_charge": 250.0, "labour_charge": 450.0, "maintenance_charge": 300.0}),
        ("route_ka_hubballi_koppal_bulk", "trans_ka_tungabhadra", "Ashok Leyland 6-Wheeler", 100.0, hubballi, koppal, 135.0, 26.0, False, {"cleaning_charge": 300.0, "labour_charge": 600.0, "maintenance_charge": 400.0}),
        ("route_ka_hubballi_bengaluru_reefer", "trans_ka_coastal", "20ft Reefer Backhaul Carrier", 120.0, hubballi, bengaluru, 410.0, 30.0, True, {"cleaning_charge": 400.0, "labour_charge": 800.0, "maintenance_charge": 600.0}),
        ("route_ka_hubballi_kolar_backhaul", "trans_ka_malnad", "Heavy Agro Container (Backhaul)", 140.0, hubballi, kolar, 465.0, 32.0, True, {"cleaning_charge": 450.0, "labour_charge": 850.0, "maintenance_charge": 650.0}),
        ("route_ka_hubballi_pune_highway", "trans_ka_deccan", "10-Wheeler Highway Backhaul", 150.0, hubballi, pune, 415.0, 34.0, True, {"cleaning_charge": 500.0, "labour_charge": 900.0, "maintenance_charge": 700.0}),
    ]

    for (rid, tid, vtype, cap, orig, dest, dist, tariff, backhaul, surcharges) in routes_spec:
        route_doc = {
            "route_id": rid,
            "transporter_id": tid,
            "vehicle_type": vtype,
            "capacity_qtl": cap,
            "origin_location": orig,
            "destination_location": dest,
            "declared_distance_km": dist,
            "tariff_per_km": tariff,
            "is_backhaul": backhaul,
            "surcharges": surcharges,
            "estimated_trip1_price": _trip1_price(dist, tariff, backhaul, surcharges),
            "available_from": avail_from,
            "available_until": avail_until,
            "expires_at": avail_until,
            "status": "AVAILABLE",
            "claimed_batch_id": None,
            "is_demo": False,
            "demo_owner_uid": None,
            "schema_version": "3.0",
            "created_at": firestore.SERVER_TIMESTAMP,
            "updated_at": firestore.SERVER_TIMESTAMP,
        }
        db.collection("transporter_routes").document(rid).set(route_doc, merge=True)

    print(f"Seeded {len(routes_spec)} live AVAILABLE transporter routes.")

    # ------------------------------------------------------------------
    # 3. Seed 2 Hubballi Plots for Saiesh Gaonkar (so Voice Agent + Batch Registration have plot context)
    # ------------------------------------------------------------------
    sow_45 = (now_utc - timedelta(days=45)).date().isoformat()
    sow_75 = (now_utc - timedelta(days=75)).date().isoformat()
    last_irr_5d = now_utc - timedelta(days=5)

    plots_spec = [
        {
            "plot_id": "plot_saiesh_tomato",
            "user_id": FARMER_UID,
            "plot_name": "Hubballi Tomato Plot",
            "location": hubballi,
            "area_acres": 2.5,
            "area_value": 2.5,
            "input_unit": "acre",
            "irrigation_type": "drip",
            "pump_discharge_lph": 10000,
            "soil_label": "black_soil",
            "soil_type": "black_cotton",
            "texture_class": "clay_loam",
            "current_crop_id": "tomato",
            "sowing_date": sow_45,
            "establishment_method": None,
            "last_irrigated_at": last_irr_5d,
            "soil_profile": None,
            "is_demo": False,
            "demo_owner_uid": None,
            "schema_version": "3.0",
            "created_at": firestore.SERVER_TIMESTAMP,
            "updated_at": firestore.SERVER_TIMESTAMP,
        },
        {
            "plot_id": "plot_saiesh_onion",
            "user_id": FARMER_UID,
            "plot_name": "Dharwad Onion Plot",
            "location": dharwad,
            "area_acres": 3.0,
            "area_value": 3.0,
            "input_unit": "acre",
            "irrigation_type": "sprinkler",
            "pump_discharge_lph": 12000,
            "soil_label": "black_soil",
            "soil_type": "black_cotton",
            "texture_class": "clay_loam",
            "current_crop_id": "onion",
            "sowing_date": sow_75,
            "establishment_method": None,
            "last_irrigated_at": last_irr_5d,
            "soil_profile": None,
            "is_demo": False,
            "demo_owner_uid": None,
            "schema_version": "3.0",
            "created_at": firestore.SERVER_TIMESTAMP,
            "updated_at": firestore.SERVER_TIMESTAMP,
        },
    ]

    for pdoc in plots_spec:
        db.collection("users").document(FARMER_UID).collection("plots").document(pdoc["plot_id"]).set(pdoc, merge=True)

    print(f"Seeded {len(plots_spec)} live plots for {FARMER_UID}.")

    # ------------------------------------------------------------------
    # 4. Seed 2 Listed Active Harvest Batches + Private Terms + 6 Wholesaler Bids for Saiesh Gaonkar
    # ------------------------------------------------------------------
    today_iso = now_utc.date().isoformat()
    batches_spec = [
        {
            "batch_id": "batch_saiesh_tomato_01",
            "plot_id": "plot_saiesh_tomato",
            "crop_id": "tomato",
            "variety": "Vaishali Red",
            "quantity_qtl": 40.0,
            "floor_price_per_qtl": 1950.0,
            "location": hubballi,
            "bid_count": 3,
        },
        {
            "batch_id": "batch_saiesh_onion_01",
            "plot_id": "plot_saiesh_onion",
            "crop_id": "onion",
            "variety": "Nashik Red",
            "quantity_qtl": 65.0,
            "floor_price_per_qtl": 2200.0,
            "location": dharwad,
            "bid_count": 3,
        },
    ]

    for b in batches_spec:
        batch_doc = {
            "batch_id": b["batch_id"],
            "farmer_id": FARMER_UID,
            "plot_id": b["plot_id"],
            "crop_id": b["crop_id"],
            "variety": b["variety"],
            "custom_variety": None,
            "quantity_qtl": b["quantity_qtl"],
            "input_unit": "qtl",
            "lot_policy": "WHOLE_LOT",
            "harvest_date": today_iso,
            "location": _coarse(b["location"]),
            "status": "LISTED_ACTIVE",
            "simulation_state": "IDLE",
            "bid_count": b["bid_count"],
            "is_demo": False,
            "demo_owner_uid": None,
            "schema_version": "3.0",
            "created_at": firestore.SERVER_TIMESTAMP,
            "updated_at": firestore.SERVER_TIMESTAMP,
        }
        terms_doc = {
            "batch_id": b["batch_id"],
            "farmer_id": FARMER_UID,
            "floor_price_per_qtl": b["floor_price_per_qtl"],
            "exact_pickup_location": b["location"],
            "is_demo": False,
            "demo_owner_uid": None,
            "schema_version": "3.0",
            "created_at": firestore.SERVER_TIMESTAMP,
            "updated_at": firestore.SERVER_TIMESTAMP,
        }
        db.collection("inventory_batches").document(b["batch_id"]).set(batch_doc, merge=True)
        db.collection("inventory_batches").document(b["batch_id"]).collection("private").document("terms").set(terms_doc, merge=True)

    bid_expiry = now_utc + timedelta(days=5)
    bids_spec = [
        ("bid_saiesh_tom_1", "batch_saiesh_tomato_01", "buyer_ka_freshmart", 2350.0, "FOR_MANDI", belagavi),
        ("bid_saiesh_tom_2", "batch_saiesh_tomato_01", "buyer_ka_hubballi_exports", 2180.0, "EX_FARM", None),
        ("bid_saiesh_tom_3", "batch_saiesh_tomato_01", "buyer_ka_bengaluru_retail", 2520.0, "FOR_MANDI", bengaluru),
        ("bid_saiesh_oni_1", "batch_saiesh_onion_01", "buyer_mh_pune_wholesale", 2680.0, "FOR_MANDI", pune),
        ("bid_saiesh_oni_2", "batch_saiesh_onion_01", "buyer_ka_freshmart", 2410.0, "EX_FARM", None),
        ("bid_saiesh_oni_3", "batch_saiesh_onion_01", "buyer_ka_kolar_mandi", 2590.0, "FOR_MANDI", kolar),
    ]

    for (bid_id, batch_id, buyer_id, price, term, dest_loc) in bids_spec:
        bid_doc = {
            "bid_id": bid_id,
            "batch_id": batch_id,
            "farmer_id": FARMER_UID,
            "buyer_id": buyer_id,
            "offered_price_per_qtl": price,
            "delivery_term": term,
            "delivery_location": dest_loc if term == "FOR_MANDI" else None,
            "bid_revision": 0,
            "expires_at": bid_expiry,
            "status": "OPEN",
            "is_demo": False,
            "demo_owner_uid": None,
            "schema_version": "3.0",
            "created_at": firestore.SERVER_TIMESTAMP,
            "updated_at": firestore.SERVER_TIMESTAMP,
        }
        db.collection("buyer_bids").document(bid_id).set(bid_doc, merge=True)

    print(f"Seeded {len(batches_spec)} live LISTED_ACTIVE batches & {len(bids_spec)} live sealed OPEN bids for Saiesh Gaonkar.")


if __name__ == "__main__":
    main()
