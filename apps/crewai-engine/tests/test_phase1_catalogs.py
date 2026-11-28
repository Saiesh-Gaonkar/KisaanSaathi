"""
test_phase1_catalogs.py — Phase 1 validation for data catalogs and Firestore v2.1 migration helpers.
"""

import json
from pathlib import Path

from scripts.migrate_firestore_v2 import (
    build_batch_migration,
    build_bid_migration,
    build_user_migration,
    compute_trip1_price,
    get_demo_seed_plot,
    get_demo_seed_routes,
    normalize_location,
    resolve_crop,
)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def test_crop_catalog_nine_crops_and_agronomy():
    with open(DATA_DIR / "crop_catalog.json", encoding="utf-8") as f:
        catalog = json.load(f)

    expected = {
        "tomato",
        "onion",
        "green_chilli",
        "potato",
        "paddy",
        "maize",
        "cotton",
        "banana",
        "turmeric",
        "wheat",
        "mustard",
        "bajra",
        "gram",
    }
    assert set(catalog.keys()) == expected
    for crop_id, meta in catalog.items():
        assert "post_harvest" in meta
        assert "agronomy" in meta
        assert len(meta["agronomy"]["disease_labels"]) >= 3
        assert "healthy" in meta["agronomy"]["disease_labels"]
        assert meta["post_harvest"]["default_sigma"] > 0


def test_treatment_library_covers_all_catalog_diseases():
    with open(DATA_DIR / "crop_catalog.json", encoding="utf-8") as f:
        catalog = json.load(f)
    with open(DATA_DIR / "treatment_library.json", encoding="utf-8") as f:
        library = json.load(f)

    treatments = library["treatments"]
    for crop_id, meta in catalog.items():
        for label in meta["agronomy"]["disease_labels"]:
            assert label in treatments, f"Missing treatment for {crop_id}:{label}"
            entry = treatments[label]
            for lang in ("en", "kn", "hi", "mr"):
                assert lang in entry["localized_summary"]


def test_mandi_fee_schedules_modes():
    with open(DATA_DIR / "mandi_fee_schedules.json", encoding="utf-8") as f:
        schedules = json.load(f)

    ka = schedules["modes"]["karnataka_statutory"]
    assert ka["tau_cess"] == 0.0
    assert ka["mu_commission"] == 0.0
    assert ka["omega_weighing_hamali"] == 15.0
    assert ka["statutory_bearer"] == "BUYER"

    pt = schedules["modes"]["passthrough_estimate"]
    assert pt["tau_cess"] == 0.015
    assert pt["mu_commission"] == 0.0225
    assert pt["omega_weighing_hamali"] == 15.0


def test_rationale_templates_cover_four_languages():
    with open(DATA_DIR / "rationale_templates.json", encoding="utf-8") as f:
        templates = json.load(f)

    required_templates = {
        "direct_for_mandi_backhaul",
        "direct_ex_farm",
        "direct_for_mandi_standard",
        "direct_for_mandi_split_load",
        "apmc_mandi_backhaul",
        "apmc_mandi_standard",
        "cold_storage_hold",
    }
    assert required_templates.issubset(templates.keys())
    for tpl_id, langs in templates.items():
        for lang in ("en", "kn", "hi", "mr"):
            assert lang in langs and langs[lang], f"Missing {lang} in {tpl_id}"


def test_fallback_weather_soil_and_prices_exist():
    with open(DATA_DIR / "cached_mandi_prices.json", encoding="utf-8") as f:
        prices = json.load(f)
    with open(DATA_DIR / "cached_district_weather.json", encoding="utf-8") as f:
        weather = json.load(f)
    with open(DATA_DIR / "district_soil_health.json", encoding="utf-8") as f:
        soil = json.load(f)

    assert len(prices["crops"]) == 13
    assert {"wheat", "mustard", "bajra", "gram"}.issubset(prices["crops"].keys())
    assert "Dharwad" in weather["districts"]
    assert "Dharwad" in soil["districts"]
    for dist_soil in soil["districts"].values():
        for key in ("ph", "ec_ds_m", "oc_pct", "n_kg_ha", "p_kg_ha", "k_kg_ha", "s_ppm", "zn_ppm", "fe_ppm", "b_ppm", "mn_ppm", "cu_ppm"):
            assert key in dist_soil


def test_migration_helpers_fix_gps_split_pii_and_normalize():
    # Bengaluru address accidentally carrying Hubballi GPS (15.3647, 75.124)
    loc = normalize_location({
        "address": "Hosur Rd, Kudlu Gate, Bengaluru, Karnataka 560068",
        "latitude": 15.3647,
        "longitude": 75.124,
    })
    assert loc["district"] == "Bengaluru Urban"
    assert abs(loc["lat"] - 12.8877) < 0.05
    assert abs(loc["lng"] - 77.6427) < 0.05

    # User PII split & PROVISIONAL reset
    pub, priv = build_user_migration(
        "uid_test_1",
        {
            "uid": "uid_test_1",
            "role": "farmer",
            "name": "Test Farmer",
            "email": "secret@example.com",
            "user_status": "PROVISIONAL",
            "trust_score": 3.0,
            "completed_deals_count": 1,
            "location": {"village_or_district": "Hubballi"},
            "created_at": "2026-09-20T10:00:00Z",
        },
        server_ts_sentinel="SERVER_TS",
        delete_sentinel="DELETE",
    )
    assert pub["email"] == "DELETE"
    assert priv["email"] == "secret@example.com"
    assert pub["trust_score"] == 3.5
    assert pub["rating_sum"] == 0.0
    assert pub["rating_count"] == 0
    assert pub["location"]["district"] == "Dharwad"

    # Batch migration
    with open(DATA_DIR / "crop_catalog.json", encoding="utf-8") as f:
        catalog = json.load(f)
    batch_updates, warning = build_batch_migration(
        "batch_1",
        {
            "farmer_id": "demo_farmer_uid",
            "crop": "Green Chilli",
            "min_price_per_qtl": 3500,
            "quantity_qtl": 20,
            "ai_recommendations": None,
            "farmer_location": {"address": "Kolar", "latitude": 13.1367, "longitude": 78.1292},
            "created_at": "2026-09-21T08:00:00Z",
            "handshake_farmer_pin": "1234",
        },
        user_demo_map={"demo_farmer_uid": True},
        crop_catalog=catalog,
        server_ts_sentinel="SERVER_TS",
        delete_sentinel="DELETE",
    )
    assert warning is None
    assert batch_updates["crop_id"] == "green_chilli"
    assert batch_updates["floor_price_per_qtl"] == 3500.0
    assert batch_updates["ai_recommendations"] == []
    assert batch_updates["rejected_bids"] == []
    assert batch_updates["handshake_farmer_pin"] == "DELETE"
    assert batch_updates["is_demo"] is True

    # Bid migration
    bid_updates = build_bid_migration(
        "bid_1",
        {
            "batch_id": "batch_1",
            "buyer_id": "buyer_2",
            "offered_price_per_qtl": 3600,
            "delivery_term": "FOR_MANDI",
        },
        user_docs={"buyer_2": {"user_status": "PROVISIONAL", "location": {"address": "Hubballi"}}},
        batch_demo_map={"batch_1": True},
        server_ts_sentinel="SERVER_TS",
    )
    assert bid_updates["delivery_location"]["district"] == "Dharwad"
    assert bid_updates["buyer_status_snapshot"] == "PROVISIONAL"

    # Demo route backhaul calculation
    routes = get_demo_seed_routes("SERVER_TS")
    assert routes["route_demo_1"]["estimated_trip1_price"] == compute_trip1_price(
        98.0, 14.5, True, 300.0, 600.0, 400.0
    )
    plot = get_demo_seed_plot("SERVER_TS")
    assert plot["current_crop_id"] == "tomato"

    # Legacy crop resolution check
    c_id, c_disp, supported = resolve_crop("Garlic", catalog)
    assert c_id == "garlic"
    assert supported is False
