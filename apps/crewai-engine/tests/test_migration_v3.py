"""Unit tests for Firestore v3.0 migration transformations (no live DB required)."""

from datetime import datetime, timedelta, timezone

from scripts.migrate_firestore_v3 import (
    SCHEMA_VERSION,
    build_batch_v3,
    build_bid_v3,
    build_deal_v3,
    build_route_v3,
    build_user_v3,
    classify_demo_realm,
    load_crop_catalog,
)

SENTINEL_TS = "<SERVER_TS>"
SENTINEL_DEL = "<DELETE>"


def test_classify_demo_realm_uses_auth_list():
    real_uids = {"real_farmer_123"}
    anon_uids = {"anon_session_abc"}

    assert classify_demo_realm("real_farmer_123", {}, real_uids, anon_uids) == (False, None)
    assert classify_demo_realm("anon_session_abc", {}, real_uids, anon_uids) == (
        True,
        "anon_session_abc",
    )
    assert classify_demo_realm("demo_farmer_uid", {}, real_uids, anon_uids) == (True, None)
    assert classify_demo_realm("farmer_2", {}, real_uids, anon_uids) == (True, None)


def test_build_user_v3_splits_pii_and_isolates_telegram():
    legacy_user = {
        "uid": "u_real_1",
        "name": "Ravi Kumar",
        "role": "farmer",
        "email": "ravi@example.com",
        "phone": "+919876543210",
        "telegram_chat_id": "99887766",
        "location": "Hubballi, Dharwad, Karnataka",
        "user_status": "VERIFIED",
        "trust_score": 4.7,
        "completed_deals_count": 5,
        "created_at": "2026-10-01T10:00:00Z",
    }
    res = build_user_v3(
        "u_real_1",
        legacy_user,
        real_auth_uids={"u_real_1"},
        anon_auth_uids=set(),
        server_ts_sentinel=SENTINEL_TS,
        delete_sentinel=SENTINEL_DEL,
    )
    pub = res["public"]
    priv = res["private"]
    tg = res["telegram_identity"]

    assert pub["schema_version"] == SCHEMA_VERSION
    assert pub["is_demo"] is False
    assert pub["payment_defaults_count"] == 0
    assert pub["location"]["state_code"] == "KA"
    assert pub["location"]["district_code"] == "KA_DWD"
    assert len(pub["location"]["geohash"]) == 5
    for deleted_key in ("email", "phone", "telegram_chat_id"):
        assert pub[deleted_key] == SENTINEL_DEL

    assert priv["email"] == "ravi@example.com"
    assert priv["telegram_chat_id"] == SENTINEL_DEL
    assert priv["schema_version"] == SCHEMA_VERSION
    assert tg == {
        "chat_id": "99887766",
        "uid": "u_real_1",
        "linked_at": SENTINEL_TS,
        "is_demo": False,
        "schema_version": SCHEMA_VERSION,
        "updated_at": SENTINEL_TS,
    }


def test_build_batch_v3_seals_terms_rounds_location_and_moves_advisory():
    catalog = load_crop_catalog()
    legacy_batch = {
        "batch_id": "b_1",
        "farmer_id": "u_real_1",
        "farmer_name": "Ravi Kumar",
        "crop": "tomatoes",
        "variety": "Vaishali",
        "quantity_qtl": 35,
        "floor_price_per_qtl": 2200,
        "location": {
            "state": "Karnataka",
            "district": "Dharwad",
            "village": "Hubballi",
            "lat": 15.364712,
            "lng": 75.124034,
        },
        "ai_recommendations": [{"channel_type": "DIRECT_BUYER", "net_realization": 74000}],
        "rejected_bids": [{"bid_id": "bad_1", "reason": "BELOW_FLOOR"}],
        "status": "LISTED_ACTIVE",
        "created_at": "2026-10-05T08:00:00Z",
    }
    res = build_batch_v3(
        "b_1",
        legacy_batch,
        real_auth_uids={"u_real_1"},
        anon_auth_uids=set(),
        user_demo_map={"u_real_1": False},
        bid_count_map={"b_1": 3},
        crop_catalog=catalog,
        server_ts_sentinel=SENTINEL_TS,
        delete_sentinel=SENTINEL_DEL,
    )
    pub = res["public"]
    terms = res["private_terms"]
    adv = res["advisory_latest"]

    assert pub["crop_id"] == "tomato"
    assert pub["bid_count"] == 3
    assert pub["lot_policy"] == "WHOLE_LOT"
    assert pub["input_unit"] == "qtl"
    assert pub["location"]["lat"] == 15.36
    assert pub["location"]["lng"] == 75.12
    assert pub["floor_price_per_qtl"] == SENTINEL_DEL
    assert pub["ai_recommendations"] == SENTINEL_DEL
    assert pub["farmer_name"] == SENTINEL_DEL

    assert terms["floor_price_per_qtl"] == 2200.0
    assert terms["exact_pickup_location"]["lat"] == 15.364712
    assert adv is not None and len(adv["recommendations"]) == 1


def test_build_bid_route_and_deal_v3():
    created_dt = datetime(2026, 10, 5, 12, 0, tzinfo=timezone.utc)
    bid_updates = build_bid_v3(
        "bid_1",
        {
            "batch_id": "b_1",
            "buyer_id": "u_buyer_1",
            "buyer_name": "Spoofed Name",
            "offered_price_per_qtl": 2400,
            "delivery_term": "EX_FARM",
            "buyer_trust_snapshot": 4.9,
            "created_at": created_dt,
        },
        batch_farmer_map={"b_1": "u_real_1"},
        batch_demo_map={"b_1": False},
        real_auth_uids={"u_buyer_1", "u_real_1"},
        anon_auth_uids=set(),
        user_demo_map={"u_buyer_1": False},
        server_ts_sentinel=SENTINEL_TS,
        delete_sentinel=SENTINEL_DEL,
    )
    assert bid_updates["farmer_id"] == "u_real_1"
    assert bid_updates["bid_revision"] == 0
    assert bid_updates["expires_at"] == created_dt + timedelta(hours=48)
    assert bid_updates["buyer_name"] == SENTINEL_DEL
    assert bid_updates["buyer_trust_snapshot"] == SENTINEL_DEL

    route_updates = build_route_v3(
        "route_1",
        {
            "transporter_id": "u_trans_1",
            "transporter_name": "Spoofed Carrier",
            "origin": "Hubballi, Dharwad, Karnataka",
            "destination": "Belagavi, Karnataka",
            "distance_km": 95,
            "tariff_per_km": 15,
            "is_backhaul": True,
            "capacity_qtl": 45,
            "created_at": created_dt,
        },
        real_auth_uids={"u_trans_1"},
        anon_auth_uids=set(),
        user_demo_map={"u_trans_1": False},
        server_ts_sentinel=SENTINEL_TS,
        delete_sentinel=SENTINEL_DEL,
    )
    assert route_updates["transporter_name"] == SENTINEL_DEL
    assert route_updates["origin_location"]["district_code"] == "KA_DWD"
    assert route_updates["available_until"] == created_dt + timedelta(days=7)

    deal_res = build_deal_v3(
        "deal_1",
        {
            "farmer_id": "u_real_1",
            "buyer_id": "u_buyer_1",
            "farmer_name": "Ravi",
            "delivery_term": "FOR_MANDI",
            "verification_pins": {
                "farmgate_otp": "1234",
                "scale_otp": "5678",
                "farmgate_verified": True,
                "scale_verified": False,
            },
            "created_at": created_dt,
        },
        real_auth_uids={"u_real_1", "u_buyer_1"},
        anon_auth_uids=set(),
        user_demo_map={"u_real_1": False},
        server_ts_sentinel=SENTINEL_TS,
        delete_sentinel=SENTINEL_DEL,
    )
    assert deal_res["public"]["verification_pins"] == SENTINEL_DEL
    assert deal_res["public"]["farmer_name"] == SENTINEL_DEL
    assert deal_res["public"]["verification_status"]["farmgate_verified"] is True
    assert deal_res["public"]["ratings"]["buyer_to_transporter"] is None
    assert deal_res["verifier"]["farmgate_otp_hash"] is not None
    assert deal_res["verifier"]["scale_otp_hash"] is not None
    assert deal_res["farmer_otp"] == "1234"
    assert deal_res["buyer_otp"] == "5678"
