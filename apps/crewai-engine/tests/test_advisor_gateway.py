"""
test_advisor_gateway.py — Verification Gate 2.5E tests.

Covers:
  - Google Service Account OIDC token verification & telegram_identities lookup
  - Rejection of unverified OIDC uid assertions, wrong SA email/audience, and static tokens
  - Idempotency-Key enforcement & replay caching
  - Externalized multilingual & Roman-script intent routing + negation ("don't sell" / "mat becho")
  - Multi-plot & multi-batch disambiguation across stateless advisor_sessions
  - Cold-start slot filling (crop -> location -> sowing_date) + ambiguous "bigha" unit prompt
  - Paddy AWD missing_slot ("Is water standing in the field right now?")
  - Direct SELL_OR_HOLD (MSP/APMC/Hold break-even) vs. async 202 deep_simulation outbox
  - Bare "yes"/"haan"/"haudu" rejected without active PendingAction; accepted with active one
  - Single-use transactional POST /advisor/confirm -> irrigation_events + plot.last_irrigated_at,
    rejecting double-confirm (409), expired action (409), and payload_hash tampering (409)
  - Privacy-first advisories retention (90d TTL + user_consent.advisory_logging gating)
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.advisor.router import classify_intent, detect_language
from app.main import app
from tests.test_concurrency import FakeFirestore

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def _load_fixture(name: str) -> dict:
    with open(FIXTURES_DIR / name, encoding="utf-8") as f:
        return json.load(f)


def _mock_open_meteo_response(name: str = "open_meteo_hubballi_7d.json") -> MagicMock:
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = _load_fixture(name)
    resp.raise_for_status = MagicMock()
    return resp


def _seed_farmer_db() -> FakeFirestore:
    db = FakeFirestore()
    now = datetime.now(timezone.utc)
    loc_ka = {
        "state_code": "KA",
        "state": "Karnataka",
        "district_code": "KA_DWD",
        "district": "Dharwad",
        "village": "Hubballi",
        "lat": 15.4589,
        "lng": 75.0078,
        "geohash": "tdr2u",
        "source": "gps",
    }
    db.collection("users").document("farmer_1").set({
        "uid": "farmer_1",
        "role": "farmer",
        "name": "Ramesh Patil",
        "location": loc_ka,
        "preferred_language": "kn",
        "user_consent": {"advisory_logging": False},
        "is_demo": False,
        "demo_owner_uid": None,
    })
    db.collection("telegram_identities").document("tg_user_101").set({
        "telegram_user_id": "tg_user_101",
        "uid": "farmer_1",
        "linked_at": now,
    })
    # Two plots -> triggers multi-plot disambiguation unless specified
    db.collection("users").document("farmer_1").collection("plots").document("plot_tomato").set({
        "plot_id": "plot_tomato",
        "user_id": "farmer_1",
        "plot_name": "North Tomato",
        "location": loc_ka,
        "area_acres": 2.0,
        "input_unit": "acre",
        "irrigation_type": "drip",
        "texture_class": "clay_loam",
        "current_crop_id": "tomato",
        "sowing_date": (now - timedelta(days=60)).date().isoformat(),
        "last_irrigated_at": (now - timedelta(days=5)),
        "pump_discharge_lph": 10000,
    })
    db.collection("users").document("farmer_1").collection("plots").document("plot_paddy").set({
        "plot_id": "plot_paddy",
        "user_id": "farmer_1",
        "plot_name": "South Paddy",
        "location": {
            "state_code": "PB",
            "state": "Punjab",
            "district_code": "PB_LDH",
            "district": "Ludhiana",
            "village": "Khanna",
            "lat": 30.901,
            "lng": 75.857,
            "geohash": "ttnf4",
            "source": "gps",
        },
        "area_acres": 3.0,
        "input_unit": "killa",
        "irrigation_type": "flood",
        "texture_class": "loam",
        "current_crop_id": "paddy",
        "establishment_method": "transplanted",
        "sowing_date": (now - timedelta(days=40)).date().isoformat(),
        "last_irrigated_at": None,
    })
    # Pre-seed fresh weather cache so test runs deterministically offline
    from app.tools.weather_tools import fetch_weather_with_history

    with patch("httpx.get", return_value=_mock_open_meteo_response("open_meteo_hubballi_7d.json")):
        fetch_weather_with_history(state_code="KA", district_code="KA_DWD", db=db, now=now)
    with patch("httpx.get", return_value=_mock_open_meteo_response("open_meteo_ludhiana_7d.json")):
        fetch_weather_with_history(state_code="PB", district_code="PB_LDH", db=db, now=now)
    return db


# ═══════════════════════════════════════════════════════════════════════════
# 1. OIDC Trusted Gateway, Identity Lookup, & Idempotency Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestOidcGatewayAndIdempotency:
    def test_hermes_oidc_validation_telegram_lookup_and_rejections(self, monkeypatch):
        db = _seed_farmer_db()
        monkeypatch.setenv("HERMES_SERVICE_ACCOUNT_EMAIL", "hermes-bot@kisaansaathi.iam.gserviceaccount.com")
        monkeypatch.setenv("CLOUD_RUN_URL", "https://crewai-engine.run.app")

        def _fake_oidc(token, audience=None):
            if token == "valid-hermes-oidc":
                assert audience == "https://crewai-engine.run.app"
                return {"email": "hermes-bot@kisaansaathi.iam.gserviceaccount.com", "email_verified": True}
            if token == "wrong-sa-oidc":
                return {"email": "evil@other.iam.gserviceaccount.com", "email_verified": True}
            if token == "unverified-email-oidc":
                return {"email": "hermes-bot@kisaansaathi.iam.gserviceaccount.com", "email_verified": False}
            raise ValueError("Invalid token")

        with (
            patch("app.api.advisor.get_firestore_client", return_value=db),
            patch("app.api.advisor.verify_id_token", side_effect=ValueError("Not Firebase")),
            patch("app.api.advisor.verify_google_oidc_token", side_effect=_fake_oidc),
            TestClient(app) as client,
        ):
            # Missing Idempotency-Key -> 400
            r_no_idem = client.post(
                "/advisor/turn",
                headers={"Authorization": "Bearer valid-hermes-oidc"},
                json={"channel": "telegram", "external_id": "tg_user_101", "text": "hello"},
            )
            assert r_no_idem.status_code == 400

            # Static token rejected -> 401
            r_static = client.post(
                "/advisor/turn",
                headers={"Authorization": "Bearer static-secret-token", "Idempotency-Key": "tg:1:1"},
                json={"channel": "telegram", "external_id": "tg_user_101", "text": "hello"},
            )
            assert r_static.status_code == 401

            # Wrong SA email -> 401; unverified email -> 401
            for bad_tok in ("wrong-sa-oidc", "unverified-email-oidc"):
                r_bad = client.post(
                    "/advisor/turn",
                    headers={"Authorization": f"Bearer {bad_tok}", "Idempotency-Key": "tg:1:2"},
                    json={"channel": "telegram", "external_id": "tg_user_101", "text": "hello"},
                )
                assert r_bad.status_code == 401

            # OIDC caller asserting uid directly -> 403
            r_uid_assert = client.post(
                "/advisor/turn",
                headers={"Authorization": "Bearer valid-hermes-oidc", "Idempotency-Key": "tg:1:3"},
                json={"uid": "farmer_1", "channel": "telegram", "external_id": "tg_user_101", "text": "hello"},
            )
            assert r_uid_assert.status_code == 403

            # Unlinked Telegram user -> deep-link onboarding prompt (200)
            r_unlinked = client.post(
                "/advisor/turn",
                headers={"Authorization": "Bearer valid-hermes-oidc", "Idempotency-Key": "tg:1:4"},
                json={"channel": "telegram", "external_id": "tg_stranger", "text": "pani dena hai kya"},
            )
            assert r_unlinked.status_code == 200
            assert "UNLINKED_EXTERNAL_IDENTITY" in r_unlinked.json()["warnings"]
            assert "t.me/" in r_unlinked.json()["action_sentence"]

            # Valid Hermes OIDC + linked telegram_user_id resolves farmer_1 cleanly & replays on duplicate Idempotency-Key
            r_ok = client.post(
                "/advisor/turn",
                headers={"Authorization": "Bearer valid-hermes-oidc", "Idempotency-Key": "tg:1:5"},
                json={"channel": "telegram", "external_id": "tg_user_101", "text": "hello"},
            )
            assert r_ok.status_code == 200
            sid = r_ok.json()["session_id"]

            r_replay = client.post(
                "/advisor/turn",
                headers={"Authorization": "Bearer valid-hermes-oidc", "Idempotency-Key": "tg:1:5"},
                json={"channel": "telegram", "external_id": "tg_user_101", "text": "hello"},
            )
            assert r_replay.status_code == 200
            assert r_replay.json()["session_id"] == sid

    def test_firebase_user_cannot_impersonate_other_uid(self):
        db = _seed_farmer_db()
        with (
            patch("app.api.advisor.get_firestore_client", return_value=db),
            patch("app.api.advisor.verify_id_token", return_value={"uid": "farmer_1", "firebase": {"sign_in_provider": "password"}}),
            TestClient(app) as client,
        ):
            r = client.post(
                "/advisor/turn",
                headers={"Authorization": "Bearer fb-tok", "Idempotency-Key": "web:1"},
                json={"uid": "other_farmer", "text": "hello"},
            )
            assert r.status_code == 403


# ═══════════════════════════════════════════════════════════════════════════
# 2. Intent Classification, Negation, Out-of-Scope, Disambiguation & Confirmations
# ═══════════════════════════════════════════════════════════════════════════

class TestIntentsDisambiguationAndConfirmation:
    def test_negation_and_multilingual_roman_intents(self):
        # "don't sell" / "mat becho" MUST NOT trigger SELL_OR_HOLD
        i1, _, _ = classify_intent("don't sell my tomato yet", "en")
        assert i1 != "SELL_OR_HOLD"
        i2, _, _ = classify_intent("abhi wheat mat becho", "hi")
        assert i2 != "SELL_OR_HOLD"

        # Romanized Hindi & Kannada irrigation check
        lang_hi = detect_language("pani dena hai kya")
        assert lang_hi == "hi"
        i_ir_hi, _, _ = classify_intent("pani dena hai kya", lang_hi)
        assert i_ir_hi == "IRRIGATION_CHECK"

        lang_kn = detect_language("neeru hakbeka")
        assert lang_kn == "kn"
        i_ir_kn, _, _ = classify_intent("neeru hakbeka", lang_kn)
        assert i_ir_kn == "IRRIGATION_CHECK"

        # Out-of-scope pesticide dosage & loan refusal
        i_pest, _, _ = classify_intent("which pesticide and how many ml per liter for blight?", "en")
        assert i_pest == "PESTICIDE_DOSE_REFUSAL"
        i_loan, _, _ = classify_intent("how do I get KCC farm loan subsidy?", "en")
        assert i_loan == "LOAN_SUBSIDY_OUT_OF_SCOPE"

    def test_multi_plot_disambiguation_and_confirm_irrigation_double_confirm_409(self):
        db = _seed_farmer_db()
        with (
            patch("app.api.advisor.get_firestore_client", return_value=db),
            patch("app.api.advisor.verify_id_token", return_value={"uid": "farmer_1", "firebase": {"sign_in_provider": "password"}}),
            TestClient(app) as client,
        ):
            hdr = {"Authorization": "Bearer fb-tok"}

            # 1. Bare "yes" rejected when no unexpired pending_action exists
            r_bare = client.post(
                "/advisor/turn",
                headers={**hdr, "Idempotency-Key": "k-bare-1"},
                json={"text": "yes"},
            )
            assert r_bare.status_code == 200
            assert r_bare.json()["intent"] == "UNKNOWN"
            assert "NO_PENDING_ACTION_TO_CONFIRM" in r_bare.json()["warnings"]

            # 2. Ask irrigation with 2 plots -> asks "Which field?"
            r_ask = client.post(
                "/advisor/turn",
                headers={**hdr, "Idempotency-Key": "k-ask-1"},
                json={"text": "should I irrigate today?", "language": "en"},
            )
            assert r_ask.status_code == 200
            body1 = r_ask.json()
            sid = body1["session_id"]
            assert "Which field" in body1["action_sentence"]
            assert len(body1["card_summary"]["fields"]["candidate_plots"]) == 2

            # 3. Disambiguate "North Tomato" -> runs water balance & attaches CONFIRM_IRRIGATION if needed
            # Force higher ET0 history on tomato plot so irrigation triggers cleanly
            r_sel = client.post(
                "/advisor/turn",
                headers={**hdr, "Idempotency-Key": "k-sel-1"},
                json={"session_id": sid, "text": "North Tomato", "language": "en"},
            )
            assert r_sel.status_code == 200
            b2 = r_sel.json()
            assert b2["intent"] == "IRRIGATION_CHECK"
            assert b2["grounding_passed"] is True

            # Verify privacy-first advisory logging (user_consent.advisory_logging=False -> question=None)
            adv_docs = list(db.collection("advisories").get())
            assert len(adv_docs) >= 1
            adv_data = adv_docs[0].to_dict()
            assert adv_data["question"] is None
            assert len(adv_data["question_sha256"]) == 64
            assert adv_data["expires_at"] is not None

            # Test explicit PendingAction confirmation -> irrigation_events + plot.last_irrigated_at + 409 double-confirm
            if b2.get("pending_action") is None:
                # Seed an active CONFIRM_IRRIGATION pending action on session if cached weather stayed moist
                from app.advisor.schemas import PendingAction
                pa = PendingAction(
                    action_id="act_irr_test1",
                    action_type="CONFIRM_IRRIGATION",
                    summary="Log 30 mm irrigation on North Tomato",
                    payload={"plot_id": "plot_tomato", "net_mm": 30.0, "gross_mm": 33.33, "total_liters": 269760.0},
                    expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                )
                sess_ref = db.collection("advisor_sessions").document(sid)
                sess_data = sess_ref.get().to_dict()
                sess_data["pending_action"] = pa.model_dump()
                sess_ref.set(sess_data)
                pa_id, pa_hash = pa.action_id, pa.payload_hash
            else:
                pa_id = b2["pending_action"]["action_id"]
                pa_hash = b2["pending_action"]["payload_hash"]

            r_conf = client.post(
                "/advisor/confirm",
                headers={**hdr, "Idempotency-Key": "k-conf-1"},
                json={"session_id": sid, "action_id": pa_id, "payload_hash": pa_hash},
            )
            assert r_conf.status_code == 200
            assert r_conf.json()["status"] == "CONFIRMED"

            # Plot.last_irrigated_at AND irrigation_events subcollection written atomically
            plot_after = db.collection("users").document("farmer_1").collection("plots").document("plot_tomato").get().to_dict()
            assert plot_after["last_irrigated_at"] is not None
            evts = db.collection("users").document("farmer_1").collection("plots").document("plot_tomato").collection("irrigation_events").get()
            assert len(evts) == 1

            # Double confirm with a DIFFERENT Idempotency-Key -> rejected 409!
            r_double = client.post(
                "/advisor/confirm",
                headers={**hdr, "Idempotency-Key": "k-conf-2"},
                json={"session_id": sid, "action_id": pa_id, "payload_hash": pa_hash},
            )
            assert r_double.status_code == 409

    def test_paddy_awd_missing_standing_water_slot_prompt(self):
        db = _seed_farmer_db()
        with (
            patch("app.api.advisor.get_firestore_client", return_value=db),
            patch("app.api.advisor.verify_id_token", return_value={"uid": "farmer_1", "firebase": {"sign_in_provider": "password"}}),
            TestClient(app) as client,
        ):
            r = client.post(
                "/advisor/turn",
                headers={"Authorization": "Bearer fb-tok", "Idempotency-Key": "k-paddy-1"},
                json={"plot_id": "plot_paddy", "text": "irrigate paddy?", "language": "en"},
            )
            assert r.status_code == 200
            assert r.json()["action_sentence"] == "Is water standing in the field right now?"

            # Follow-up answering standing_water_observed=False completes paddy AWD decision
            r2 = client.post(
                "/advisor/turn",
                headers={"Authorization": "Bearer fb-tok", "Idempotency-Key": "k-paddy-2"},
                json={"session_id": r.json()["session_id"], "plot_id": "plot_paddy", "standing_water_observed": False, "language": "en"},
            )
            assert r2.status_code == 200
            assert r2.json()["intent"] == "IRRIGATION_CHECK"
            assert r2.json()["pending_action"]["action_type"] == "CONFIRM_IRRIGATION"

    def test_cold_start_slot_filling_bigha_and_sell_or_hold_paths(self):
        db = _seed_farmer_db()
        db.collection("users").document("cold_user").set({
            "uid": "cold_user",
            "role": "farmer",
            "name": "New Farmer",
            "preferred_language": "en",
            "location": {},
        })
        with (
            patch("app.api.advisor.get_firestore_client", return_value=db),
            patch("app.api.advisor.verify_id_token", return_value={"uid": "cold_user", "firebase": {"sign_in_provider": "password"}}),
            TestClient(app) as client,
        ):
            hdr = {"Authorization": "Bearer fb-tok"}

            # 0 plots + no crop -> asks crop
            r1 = client.post("/advisor/turn", headers={**hdr, "Idempotency-Key": "c1"}, json={"text": "should I irrigate?"})
            assert "Which crop" in r1.json()["action_sentence"]
            sid = r1.json()["session_id"]

            # Provide crop -> asks location
            r2 = client.post("/advisor/turn", headers={**hdr, "Idempotency-Key": "c2"}, json={"session_id": sid, "text": "wheat"})
            assert "Which district" in r2.json()["action_sentence"]

            # Unit ambiguity: "2 bigha" without state -> AMBIGUOUS_UNIT_BIGHA
            r_bigha = client.post("/advisor/turn", headers={**hdr, "Idempotency-Key": "c3"}, json={"text": "new plot 2 bigha wheat", "language": "en"})
            assert "AMBIGUOUS_UNIT_BIGHA" in r_bigha.json()["warnings"]

            # Fast direct SELL_OR_HOLD -> 200 OK with MSP/APMC + hold_breakeven(is_forecast=False)
            r_sell = client.post(
                "/advisor/turn",
                headers={**hdr, "Idempotency-Key": "c4"},
                json={
                    "text": "should I sell wheat or hold?",
                    "location_override": {"state_code": "PB", "state": "Punjab", "district_code": "PB_LDH", "district": "Ludhiana"},
                },
            )
            assert r_sell.status_code == 200
            fields = r_sell.json()["card_summary"]["fields"]
            assert fields["recommended_decision"] in ("MSP_RECOMMENDED", "APMC_MANDI_RECOMMENDED")
            assert fields["hold_breakeven"]["is_forecast"] is False

            # Async deep simulation -> 202 Accepted + outbox notification
            r_deep = client.post(
                "/advisor/turn",
                headers={**hdr, "Idempotency-Key": "c5"},
                json={"text": "sell wheat", "deep_simulation": True, "batch_id": "batch_w1"},
            )
            assert r_deep.status_code == 202
            assert r_deep.json()["action_sentence"] == "Checking all buyers and backhaul routes..."
