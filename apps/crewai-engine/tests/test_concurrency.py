"""
test_concurrency.py — Gate 3 & Gate 6 #8: v3.0 Concurrency, Debounce, Sealed Bids & Anti-Collusion.

Covers:
  - 2 concurrent POST /simulate calls -> 1x 200, 1x 409
  - Stale SIMULATING lock (> 90s) cleanly taken over; advisory/latest + simulation_runs written, no public leak
  - auto_bid_debounce within 60s -> 202 Accepted (skipped_debounced)
  - 0 eligible bids -> CrewAI skipped (0 tokens), status LISTED_ACTIVE, simulation_state AWAITING_BIDS
  - POST /batches/{batch_id}/publish transitions DRAFT/PENDING_SIMULATION -> LISTED_ACTIVE
  - Exceeding 5 /simulate calls/min from Anonymous Demo UID -> 429 Too Many Requests
  - Anonymous token rejected on is_demo=False (403) and mismatched demo_owner_uid (403); real user rejected on is_demo=True (403)
  - 2 concurrent POST /deals calls -> 1x 200, 1x 409; hashes strictly in secrets/verifier; competing bids -> NOT_SELECTED
  - FOR_MANDI PIN flow: 5-attempt lockout -> 429 DISPUTED; valid flow + farmer_to_transporter + buyer_to_transporter ratings
  - EX_FARM PIN flow: Buyer verifies farmgate (FULFILLED); transporter review rejected (400); 3-deal promotion [5.0, 5.0, 4.0] -> 4.08
  - POST /deals/{id}/confirm-payment DISPUTED does NOT increment payment_defaults_count; POST /deals/{id}/cancel restores batch & route
  - Bid revision mismatch & expired bid rejected (409); cross-realm batch/bid/route rejected (403)
  - Telegram single-use token (telegram_links + telegram_identities; zero private/profile writes)
  - APP_CHECK_ENFORCED toggle & config/runtime kill switch / daily quotas
  - Gate 6 #8: Zero rival bidder price/ID leaks in notifications or advisories
"""

from __future__ import annotations

import copy
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import anyio
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.security import limiter


# ──────────────────────────────────────────────
# Thread-Safe In-Memory Transactional Firestore Double
# ──────────────────────────────────────────────

class FakeDocSnapshot:
    def __init__(self, doc_id: str, data: dict | None):
        self.id = doc_id
        self._data = copy.deepcopy(data)

    @property
    def exists(self) -> bool:
        return self._data is not None

    def to_dict(self) -> dict | None:
        return copy.deepcopy(self._data) if self._data is not None else None


class FakeQuery:
    def __init__(self, db: "FakeFirestore", path: str, filters: list[tuple[str, str, object]] | None = None):
        self._db = db
        self._path = path
        self._filters = filters or []

    def where(self, field: str, op: str, value: object) -> "FakeQuery":
        return FakeQuery(self._db, self._path, self._filters + [(field, op, value)])

    def _matches(self, doc: dict) -> bool:
        for field, op, val in self._filters:
            if op == "==" and doc.get(field) != val:
                return False
        return True

    def stream(self, transaction=None) -> list[FakeDocSnapshot]:
        return self.get(transaction=transaction)

    def get(self, transaction=None) -> list[FakeDocSnapshot]:
        col = self._db._collections.get(self._path, {})
        results: list[FakeDocSnapshot] = []
        for doc_id, data in list(col.items()):
            if self._matches(data):
                results.append(FakeDocSnapshot(doc_id, data))
        return results


class FakeDocRef:
    def __init__(self, db: "FakeFirestore", col_path: str, doc_id: str):
        self._db = db
        self._col_path = col_path
        self.id = doc_id

    @property
    def full_path(self) -> str:
        return f"{self._col_path}/{self.id}"

    def collection(self, sub_name: str) -> "FakeCollectionRef":
        return FakeCollectionRef(self._db, f"{self.full_path}/{sub_name}")

    def get(self, transaction=None) -> FakeDocSnapshot:
        col = self._db._collections.get(self._col_path, {})
        return FakeDocSnapshot(self.id, col.get(self.id))

    def set(self, data: dict, merge: bool = False) -> None:
        with self._db._lock:
            col = self._db._collections.setdefault(self._col_path, {})
            if merge and self.id in col:
                col[self.id].update(copy.deepcopy(data))
            else:
                col[self.id] = copy.deepcopy(data)

    def update(self, updates: dict) -> None:
        with self._db._lock:
            col = self._db._collections.setdefault(self._col_path, {})
            if self.id not in col:
                raise KeyError(f"Document {self.full_path} does not exist")
            col[self.id].update(copy.deepcopy(updates))


class FakeCollectionRef(FakeQuery):
    def document(self, doc_id: str) -> FakeDocRef:
        return FakeDocRef(self._db, self._path, doc_id)


class FakeTransaction:
    def __init__(self, db: "FakeFirestore"):
        self._db = db
        self._ops: list[tuple[str, FakeDocRef, dict, bool]] = []

    def __enter__(self) -> "FakeTransaction":
        self._db._txn_lock.acquire()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        try:
            if exc_type is None:
                for op, ref, data, merge in self._ops:
                    if op == "set":
                        ref.set(data, merge=merge)
                    elif op == "update":
                        ref.update(data)
        finally:
            self._ops.clear()
            self._db._txn_lock.release()

    def set(self, ref: FakeDocRef, data: dict, merge: bool = False) -> None:
        self._ops.append(("set", ref, copy.deepcopy(data), merge))

    def update(self, ref: FakeDocRef, data: dict) -> None:
        self._ops.append(("update", ref, copy.deepcopy(data), False))


class FakeFirestore:
    def __init__(self):
        self._collections: dict[str, dict[str, dict]] = {}
        self._lock = threading.RLock()
        self._txn_lock = threading.RLock()

    def collection(self, name: str) -> FakeCollectionRef:
        return FakeCollectionRef(self, name)

    def transaction(self) -> FakeTransaction:
        return FakeTransaction(self)


def _token_decoder(token: str) -> dict:
    # Tokens formatted as "anon:<uid>" or "user:<uid>"
    if token.startswith("anon:"):
        uid = token.split(":", 1)[1]
        return {"uid": uid, "firebase": {"sign_in_provider": "anonymous"}}
    if token.startswith("user:"):
        uid = token.split(":", 1)[1]
        return {"uid": uid, "firebase": {"sign_in_provider": "password"}}
    raise ValueError("Invalid test token")


@pytest.fixture(autouse=True)
def reset_limiter():
    limiter._storage.reset()
    yield
    limiter._storage.reset()


@pytest.fixture
def fake_db():
    db = FakeFirestore()
    now = datetime.now(timezone.utc)
    future = now + timedelta(hours=48)
    loc = {
        "state_code": "KA",
        "state": "Karnataka",
        "district_code": "KA_DWD",
        "district": "Dharwad",
        "village": "Hubballi",
        "lat": 15.3647,
        "lng": 75.1240,
        "geohash": "tdr2u",
        "source": "gps",
    }

    # Live non-demo users
    db.collection("users").document("farmer_1").set({
        "uid": "farmer_1",
        "role": "farmer",
        "name": "Ramesh",
        "user_status": "PROVISIONAL",
        "trust_score": 3.5,
        "rating_sum": 0.0,
        "rating_count": 0,
        "completed_deals_count": 0,
        "payment_defaults_count": 0,
        "is_demo": False,
        "demo_owner_uid": None,
        "schema_version": "3.0",
    })
    db.collection("users").document("buyer_1").set({
        "uid": "buyer_1",
        "role": "wholesaler",
        "name": "FreshMart",
        "user_status": "PROVISIONAL",
        "trust_score": 3.5,
        "rating_sum": 0.0,
        "rating_count": 0,
        "completed_deals_count": 0,
        "payment_defaults_count": 0,
        "is_demo": False,
        "demo_owner_uid": None,
        "schema_version": "3.0",
    })
    db.collection("users").document("buyer_2").set({
        "uid": "buyer_2",
        "role": "wholesaler",
        "name": "Rival Agro",
        "user_status": "VERIFIED",
        "trust_score": 4.4,
        "rating_sum": 22.0,
        "rating_count": 5,
        "completed_deals_count": 5,
        "payment_defaults_count": 0,
        "is_demo": False,
        "demo_owner_uid": None,
        "schema_version": "3.0",
    })
    db.collection("users").document("transporter_1").set({
        "uid": "transporter_1",
        "role": "transporter",
        "name": "Express Haulage",
        "user_status": "VERIFIED",
        "trust_score": 4.2,
        "rating_sum": 12.0,
        "rating_count": 3,
        "completed_deals_count": 3,
        "payment_defaults_count": 0,
        "is_demo": False,
        "demo_owner_uid": None,
        "schema_version": "3.0",
    })

    # Demo batch (batch_1) owned by anon session 'demo_farmer_session'
    db.collection("inventory_batches").document("batch_1").set({
        "batch_id": "batch_1",
        "farmer_id": "demo_farmer_session_farmer",
        "crop_id": "tomato",
        "variety": "Vaishali Red",
        "quantity_qtl": 40.0,
        "input_unit": "qtl",
        "lot_policy": "WHOLE_LOT",
        "status": "PENDING_SIMULATION",
        "simulation_state": "IDLE",
        "bid_count": 1,
        "location": loc,
        "is_demo": True,
        "demo_owner_uid": "demo_farmer_session",
        "schema_version": "3.0",
    })
    db.collection("inventory_batches").document("batch_1").collection("private").document("terms").set({
        "batch_id": "batch_1",
        "farmer_id": "demo_farmer_session_farmer",
        "floor_price_per_qtl": 1800.0,
        "exact_pickup_location": loc,
        "is_demo": True,
        "demo_owner_uid": "demo_farmer_session",
        "schema_version": "3.0",
    })
    db.collection("buyer_bids").document("bid_for_mandi").set({
        "bid_id": "bid_for_mandi",
        "batch_id": "batch_1",
        "farmer_id": "demo_farmer_session_farmer",
        "buyer_id": "demo_farmer_session_buyer",
        "offered_price_per_qtl": 2000.0,
        "delivery_term": "FOR_MANDI",
        "delivery_location": loc,
        "bid_revision": 0,
        "expires_at": future,
        "status": "OPEN",
        "is_demo": True,
        "demo_owner_uid": "demo_farmer_session",
        "schema_version": "3.0",
    })
    db.collection("transporter_routes").document("route_1").set({
        "route_id": "route_1",
        "transporter_id": "demo_farmer_session_trans",
        "capacity_qtl": 60.0,
        "origin_location": loc,
        "destination_location": loc,
        "available_from": now - timedelta(hours=2),
        "available_until": future,
        "declared_distance_km": 98.0,
        "tariff_per_km": 15.0,
        "is_backhaul": True,
        "surcharges": {"cleaning_charge": 300.0, "labour_charge": 600.0, "maintenance_charge": 400.0},
        "transporter_trust_snapshot": 4.2,
        "status": "AVAILABLE",
        "is_demo": True,
        "demo_owner_uid": "demo_farmer_session",
        "schema_version": "3.0",
    })

    # Live (is_demo=False) batch + bids + route for non-anon tests
    db.collection("inventory_batches").document("batch_live").set({
        "batch_id": "batch_live",
        "farmer_id": "farmer_1",
        "crop_id": "tomato",
        "variety": "Vaishali Red",
        "quantity_qtl": 40.0,
        "input_unit": "qtl",
        "lot_policy": "WHOLE_LOT",
        "status": "LISTED_ACTIVE",
        "simulation_state": "IDLE",
        "bid_count": 2,
        "location": loc,
        "is_demo": False,
        "demo_owner_uid": None,
        "schema_version": "3.0",
    })
    db.collection("inventory_batches").document("batch_live").collection("private").document("terms").set({
        "batch_id": "batch_live",
        "farmer_id": "farmer_1",
        "floor_price_per_qtl": 1800.0,
        "exact_pickup_location": loc,
        "is_demo": False,
        "demo_owner_uid": None,
        "schema_version": "3.0",
    })
    db.collection("buyer_bids").document("bid_live_1").set({
        "bid_id": "bid_live_1",
        "batch_id": "batch_live",
        "farmer_id": "farmer_1",
        "buyer_id": "buyer_1",
        "offered_price_per_qtl": 2000.0,
        "delivery_term": "FOR_MANDI",
        "delivery_location": loc,
        "bid_revision": 0,
        "expires_at": future,
        "status": "OPEN",
        "is_demo": False,
        "demo_owner_uid": None,
        "schema_version": "3.0",
    })
    db.collection("buyer_bids").document("bid_live_2").set({
        "bid_id": "bid_live_2",
        "batch_id": "batch_live",
        "farmer_id": "farmer_1",
        "buyer_id": "buyer_2",
        "offered_price_per_qtl": 1920.0,
        "delivery_term": "EX_FARM",
        "delivery_location": None,
        "bid_revision": 0,
        "expires_at": future,
        "status": "OPEN",
        "is_demo": False,
        "demo_owner_uid": None,
        "schema_version": "3.0",
    })
    db.collection("transporter_routes").document("route_live_1").set({
        "route_id": "route_live_1",
        "transporter_id": "transporter_1",
        "capacity_qtl": 60.0,
        "origin_location": loc,
        "destination_location": loc,
        "available_from": now - timedelta(hours=2),
        "available_until": future,
        "declared_distance_km": 98.0,
        "tariff_per_km": 15.0,
        "is_backhaul": True,
        "surcharges": {"cleaning_charge": 300.0, "labour_charge": 600.0, "maintenance_charge": 400.0},
        "transporter_trust_snapshot": 4.2,
        "status": "AVAILABLE",
        "is_demo": False,
        "demo_owner_uid": None,
        "schema_version": "3.0",
    })
    return db


def _mock_rec_card(bid_id: str = "bid_for_mandi", route_id: str = "route_1"):
    return {
        "rank": 1,
        "channel_type": "DIRECT_BUYER",
        "channel_name": "FreshMart",
        "delivery_term": "FOR_MANDI",
        "mandi_fee_mode": "karnataka_statutory",
        "statutory_note": "KA APMC Act",
        "bid_id": bid_id,
        "buyer_id": "buyer_1",
        "route_id": route_id,
        "transporter_id": "transporter_1",
        "dispatch_mode": "SINGLE_TRIP",
        "trips_required": 1,
        "distance_km": 98.0,
        "is_backhaul": True,
        "gross_revenue": 80000.0,
        "c_logistics": 2365.75,
        "c_mandi": 600.0,
        "c_shrinkage": 1176.0,
        "c_holding": 0.0,
        "p_trust": 1200.0,
        "buyer_penalty": 1200.0,
        "transporter_penalty": 0.0,
        "net_realization": 74658.25,
        "effective_price_per_qtl": 1866.46,
        "rationale_template_id": "direct_for_mandi_backhaul",
        "economic_rationale": "",
        "economic_rationale_localized": {},
        "warnings": [],
    }


def test_concurrent_simulate_calls_and_stale_lock_takeover(fake_db):
    release_gate = threading.Event()
    entered_pipeline = threading.Event()

    async def slow_crew(*args, **kwargs):
        entered_pipeline.set()
        await anyio.to_thread.run_sync(release_gate.wait, 2.0)
        return [_mock_rec_card()], {"llm_model": "gemini-3.5-flash-lite"}

    with (
        patch("app.main.get_firestore_client", return_value=fake_db),
        patch("app.security.verify_id_token", side_effect=_token_decoder),
        patch("app.main._run_crew_pipeline", side_effect=slow_crew),
        TestClient(app) as client,
    ):
        def call_sim():
            return client.post(
                "/simulate",
                json={"batch_id": "batch_1", "trigger": "manual"},
                headers={"Authorization": "Bearer anon:demo_farmer_session"},
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(call_sim)
            assert entered_pipeline.wait(timeout=2.0)
            f2 = pool.submit(call_sim)
            res2 = f2.result(timeout=2.0)
            release_gate.set()
            res1 = f1.result(timeout=2.0)

        statuses = sorted([res1.status_code, res2.status_code])
        assert statuses == [200, 409]

        # v3.0: Recommendations live in advisory/latest & simulation_runs, NOT public inventory_batches
        pub_batch = fake_db.collection("inventory_batches").document("batch_1").get().to_dict()
        assert "ai_recommendations" not in pub_batch
        latest = (
            fake_db.collection("inventory_batches")
            .document("batch_1")
            .collection("advisory")
            .document("latest")
            .get()
            .to_dict()
        )
        assert latest["simulation_state"] == "COMPLETED"
        assert len(latest["recommendations"]) == 1

        # Test stale SIMULATING lock (> 90s) is cleanly taken over
        fake_db.collection("inventory_batches").document("batch_1").update({
            "status": "SIMULATING",
            "simulation_started_at": datetime.now(timezone.utc) - timedelta(seconds=120),
            "last_simulated_at": None,
        })

    async def fast_crew(*args, **kwargs):
        return [_mock_rec_card()], {"llm_model": "gemini-3.5-flash-lite"}

    with (
        patch("app.main.get_firestore_client", return_value=fake_db),
        patch("app.security.verify_id_token", side_effect=_token_decoder),
        patch("app.main._run_crew_pipeline", side_effect=fast_crew),
        TestClient(app) as client,
    ):
        takeover = client.post(
            "/simulate",
            json={"batch_id": "batch_1", "trigger": "manual"},
            headers={"Authorization": "Bearer anon:demo_farmer_session"},
        )
        assert takeover.status_code == 200
        assert takeover.json()["status"] == "LISTED_ACTIVE"

        debounced = client.post(
            "/simulate",
            json={"batch_id": "batch_1", "trigger": "auto_bid_debounce"},
            headers={"Authorization": "Bearer anon:demo_farmer_session"},
        )
        assert debounced.status_code == 202
        assert debounced.json()["status"] == "skipped_debounced"


def test_zero_bid_guard_skips_crewai(fake_db):
    fake_db.collection("buyer_bids").document("bid_for_mandi").update({"status": "NOT_SELECTED"})

    crew_mock = AsyncMock()
    with (
        patch("app.main.get_firestore_client", return_value=fake_db),
        patch("app.security.verify_id_token", side_effect=_token_decoder),
        patch("app.main._run_crew_pipeline", crew_mock),
        TestClient(app) as client,
    ):
        res = client.post(
            "/simulate",
            json={"batch_id": "batch_1"},
            headers={"Authorization": "Bearer anon:demo_farmer_session"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "skipped_awaiting_bids"
        assert body["simulation_state"] == "AWAITING_BIDS"
        assert crew_mock.call_count == 0

        batch = fake_db.collection("inventory_batches").document("batch_1").get().to_dict()
        assert batch["status"] == "LISTED_ACTIVE"
        assert batch["simulation_state"] == "AWAITING_BIDS"
        assert "ai_recommendations" not in batch


def test_publish_batch_and_simulate_draft(fake_db):
    fake_db.collection("inventory_batches").document("batch_draft").set({
        "batch_id": "batch_draft",
        "farmer_id": "farmer_1",
        "crop_id": "tomato",
        "variety": "Vaishali Red",
        "quantity_qtl": 30.0,
        "status": "DRAFT",
        "simulation_state": "IDLE",
        "bid_count": 0,
        "location": {"state_code": "KA", "state": "Karnataka", "district": "Dharwad", "village": "Hubballi", "lat": 15.36, "lng": 75.12},
        "is_demo": False,
        "demo_owner_uid": None,
        "schema_version": "3.0",
    })
    fake_db.collection("inventory_batches").document("batch_draft").collection("private").document("terms").set({
        "batch_id": "batch_draft",
        "farmer_id": "farmer_1",
        "floor_price_per_qtl": 1900.0,
        "exact_pickup_location": {"lat": 15.36, "lng": 75.12, "state": "Karnataka"},
        "is_demo": False,
        "demo_owner_uid": None,
        "schema_version": "3.0",
    })

    with (
        patch("app.main.get_firestore_client", return_value=fake_db),
        patch("app.security.verify_id_token", side_effect=_token_decoder),
        TestClient(app) as client,
    ):
        # Other user cannot publish -> 403
        forbidden = client.post(
            "/batches/batch_draft/publish",
            headers={"Authorization": "Bearer user:buyer_1"},
        )
        assert forbidden.status_code == 403

        # Owning farmer publishes DRAFT -> LISTED_ACTIVE
        pub = client.post(
            "/batches/batch_draft/publish",
            headers={"Authorization": "Bearer user:farmer_1", "Idempotency-Key": "pub-key-1"},
        )
        assert pub.status_code == 200
        assert pub.json()["status"] == "LISTED_ACTIVE"

        # Simulate also accepts DRAFT directly (0 bids -> promotes to LISTED_ACTIVE)
        fake_db.collection("inventory_batches").document("batch_draft").update({"status": "DRAFT"})
        sim = client.post(
            "/simulate",
            json={"batch_id": "batch_draft"},
            headers={"Authorization": "Bearer user:farmer_1"},
        )
        assert sim.status_code == 200
        assert sim.json()["simulation_state"] == "AWAITING_BIDS"


def test_rate_limit_exceeding_five_simulate_calls_returns_429(fake_db):
    async def fast_crew(*args, **kwargs):
        return [_mock_rec_card()], {"llm_model": "gemini-3.5-flash-lite"}

    # Align demo_owner_uid with demo_spam_uid so rate limit test hits 5 allowed + 6th 429
    fake_db.collection("inventory_batches").document("batch_1").update({"demo_owner_uid": "demo_spam_uid"})
    fake_db.collection("buyer_bids").document("bid_for_mandi").update({"demo_owner_uid": "demo_spam_uid"})
    fake_db.collection("transporter_routes").document("route_1").update({"demo_owner_uid": "demo_spam_uid"})

    with (
        patch("app.main.get_firestore_client", return_value=fake_db),
        patch("app.security.verify_id_token", side_effect=_token_decoder),
        patch("app.main._run_crew_pipeline", side_effect=fast_crew),
        TestClient(app) as client,
    ):
        for i in range(5):
            r = client.post(
                "/simulate",
                json={"batch_id": "batch_1"},
                headers={"Authorization": "Bearer anon:demo_spam_uid"},
            )
            assert r.status_code == 200, f"Call {i+1} failed unexpectedly: {r.text}"

        r6 = client.post(
            "/simulate",
            json={"batch_id": "batch_1"},
            headers={"Authorization": "Bearer anon:demo_spam_uid"},
        )
        assert r6.status_code == 429


def test_anonymous_and_cross_session_demo_isolation(fake_db):
    with (
        patch("app.main.get_firestore_client", return_value=fake_db),
        patch("app.security.verify_id_token", side_effect=_token_decoder),
        TestClient(app) as client,
    ):
        # Anon user rejected on is_demo=False -> 403
        r1 = client.post(
            "/simulate",
            json={"batch_id": "batch_live"},
            headers={"Authorization": "Bearer anon:demo_farmer_session"},
        )
        assert r1.status_code == 403

        # Anon user rejected on another session's demo batch -> 403
        r2 = client.post(
            "/simulate",
            json={"batch_id": "batch_1"},
            headers={"Authorization": "Bearer anon:other_judge_session"},
        )
        assert r2.status_code == 403

        # Real non-anon user rejected on is_demo=True batch -> 403
        r3 = client.post(
            "/simulate",
            json={"batch_id": "batch_1"},
            headers={"Authorization": "Bearer user:farmer_1"},
        )
        assert r3.status_code == 403


def test_concurrent_deals_secrets_verifier_and_transporter_ratings(fake_db):
    with (
        patch("app.main.get_firestore_client", return_value=fake_db),
        patch("app.security.verify_id_token", side_effect=_token_decoder),
        TestClient(app) as client,
    ):
        def book():
            return client.post(
                "/deals",
                json={
                    "batch_id": "batch_live",
                    "bid_id": "bid_live_1",
                    "route_id": "route_live_1",
                    "expected_bid_revision": 0,
                },
                headers={"Authorization": "Bearer user:farmer_1"},
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(book)
            f2 = pool.submit(book)
            r1 = f1.result(timeout=2.0)
            r2 = f2.result(timeout=2.0)

        codes = sorted([r1.status_code, r2.status_code])
        assert codes == [200, 409]
        deal_resp = r1.json() if r1.status_code == 200 else r2.json()
        deal_id = deal_resp["deal_id"]

        # Parent deal doc has NO OTP hashes; verifier doc holds salted hashes
        deal_doc = fake_db.collection("deals_and_reviews").document(deal_id).get().to_dict()
        assert "verification_pins" not in deal_doc
        assert deal_doc["verification_status"]["farmgate_verified"] is False
        assert deal_doc["payment_status"] == "PENDING"

        # Competing bid became generic NOT_SELECTED (no rejection reason leak)
        competing = fake_db.collection("buyer_bids").document("bid_live_2").get().to_dict()
        assert competing["status"] == "NOT_SELECTED"

        verifier = fake_db.collection("deals_and_reviews").document(deal_id).collection("secrets").document("verifier").get().to_dict()
        assert "$" in verifier["farmgate_otp_hash"]

        farm_pin = fake_db.collection("deals_and_reviews").document(deal_id).collection("secrets").document("farmer").get().to_dict()["farmgate_otp"]
        scale_pin = fake_db.collection("deals_and_reviews").document(deal_id).collection("secrets").document("buyer").get().to_dict()["scale_otp"]

        # Premature review before FULFILLED -> 403
        premature = client.post(
            f"/deals/{deal_id}/review",
            json={"target_role": "buyer", "rating": 5.0},
            headers={"Authorization": "Bearer user:farmer_1"},
        )
        assert premature.status_code == 403

        # Wrong caller role attempting transporter PIN verification -> 403
        wrong_role = client.post(
            f"/deals/{deal_id}/verify-pin",
            json={"stage": "farmgate", "pin": farm_pin},
            headers={"Authorization": "Bearer user:farmer_1"},
        )
        assert wrong_role.status_code == 403

        # Transporter verifies farmgate -> PICKUP_VERIFIED
        ok1 = client.post(
            f"/deals/{deal_id}/verify-pin",
            json={"stage": "farmgate", "pin": farm_pin},
            headers={"Authorization": "Bearer user:transporter_1"},
        )
        assert ok1.status_code == 200
        assert ok1.json()["status"] == "PICKUP_VERIFIED"

        # Transporter verifies scale -> FULFILLED
        ok2 = client.post(
            f"/deals/{deal_id}/verify-pin",
            json={"stage": "scale", "pin": scale_pin},
            headers={"Authorization": "Bearer user:transporter_1"},
        )
        assert ok2.status_code == 200
        assert ok2.json()["status"] == "FULFILLED"

        # Farmer rates buyer + transporter; Buyer ALSO rates transporter (Decision 3!)
        rev_b = client.post(
            f"/deals/{deal_id}/review",
            json={"target_role": "buyer", "rating": 5.0},
            headers={"Authorization": "Bearer user:farmer_1"},
        )
        assert rev_b.status_code == 200
        assert rev_b.json()["rating_count"] == 1

        rev_tf = client.post(
            f"/deals/{deal_id}/review",
            json={"target_role": "transporter", "rating": 5.0},
            headers={"Authorization": "Bearer user:farmer_1"},
        )
        assert rev_tf.status_code == 200
        assert rev_tf.json()["rating_count"] == 4

        rev_tb = client.post(
            f"/deals/{deal_id}/review",
            json={"target_role": "transporter", "rating": 4.0},
            headers={"Authorization": "Bearer user:buyer_1"},
        )
        assert rev_tb.status_code == 200
        assert rev_tb.json()["rating_count"] == 5

        # Duplicate buyer_to_transporter blocked -> 409
        dup_tb = client.post(
            f"/deals/{deal_id}/review",
            json={"target_role": "transporter", "rating": 3.0},
            headers={"Authorization": "Bearer user:buyer_1"},
        )
        assert dup_tb.status_code == 409


def test_pin_lockout_confirm_payment_disputed_and_cancel(fake_db):
    with (
        patch("app.main.get_firestore_client", return_value=fake_db),
        patch("app.security.verify_id_token", side_effect=_token_decoder),
        TestClient(app) as client,
    ):
        # Book EX_FARM deal (bid_live_2)
        d1 = client.post(
            "/deals",
            json={"batch_id": "batch_live", "bid_id": "bid_live_2", "expected_bid_revision": 0},
            headers={"Authorization": "Bearer user:farmer_1"},
        )
        assert d1.status_code == 200
        deal_cancel_id = d1.json()["deal_id"]

        # Test cancel restores batch -> LISTED_ACTIVE
        c_res = client.post(
            f"/deals/{deal_cancel_id}/cancel",
            json={"reason": "Buyer rescheduled"},
            headers={"Authorization": "Bearer user:farmer_1"},
        )
        assert c_res.status_code == 200
        assert c_res.json()["status"] == "CANCELLED"
        assert fake_db.collection("inventory_batches").document("batch_live").get().to_dict()["status"] == "LISTED_ACTIVE"

        # Book FOR_MANDI deal using a new OPEN bid on the restored batch and test 5 failed PIN attempts -> 429 DISPUTED
        fake_db.collection("buyer_bids").document("bid_live_3").set({
            "bid_id": "bid_live_3",
            "batch_id": "batch_live",
            "farmer_id": "farmer_1",
            "buyer_id": "buyer_1",
            "offered_price_per_qtl": 2050.0,
            "delivery_term": "FOR_MANDI",
            "bid_revision": 0,
            "status": "OPEN",
            "is_demo": False,
            "demo_owner_uid": None,
        })
        d2 = client.post(
            "/deals",
            json={"batch_id": "batch_live", "bid_id": "bid_live_3", "route_id": "route_live_1", "expected_bid_revision": 0},
            headers={"Authorization": "Bearer user:farmer_1"},
        )
        assert d2.status_code == 200
        deal_lock_id = d2.json()["deal_id"]

        for _ in range(4):
            bad = client.post(
                f"/deals/{deal_lock_id}/verify-pin",
                json={"stage": "farmgate", "pin": "0000"},
                headers={"Authorization": "Bearer user:transporter_1"},
            )
            assert bad.status_code == 400

        fifth = client.post(
            f"/deals/{deal_lock_id}/verify-pin",
            json={"stage": "farmgate", "pin": "0000"},
            headers={"Authorization": "Bearer user:transporter_1"},
        )
        assert fifth.status_code == 429
        assert fake_db.collection("deals_and_reviews").document(deal_lock_id).get().to_dict()["status"] == "DISPUTED"

        # Setup a FULFILLED EX_FARM deal and test confirm-payment DISPUTED does NOT increment payment_defaults_count
        fake_db.collection("inventory_batches").document("batch_pay").set({
            "batch_id": "batch_pay", "farmer_id": "farmer_1", "crop_id": "tomato",
            "quantity_qtl": 20.0, "status": "LISTED_ACTIVE", "is_demo": False, "demo_owner_uid": None,
        })
        fake_db.collection("buyer_bids").document("bid_pay").set({
            "bid_id": "bid_pay", "batch_id": "batch_pay", "farmer_id": "farmer_1", "buyer_id": "buyer_1",
            "offered_price_per_qtl": 2100.0, "delivery_term": "EX_FARM", "bid_revision": 0,
            "status": "OPEN", "is_demo": False, "demo_owner_uid": None,
        })
        d3 = client.post(
            "/deals",
            json={"batch_id": "batch_pay", "bid_id": "bid_pay", "expected_bid_revision": 0},
            headers={"Authorization": "Bearer user:farmer_1"},
        )
        pay_deal_id = d3.json()["deal_id"]
        farm_pin = fake_db.collection("deals_and_reviews").document(pay_deal_id).collection("secrets").document("farmer").get().to_dict()["farmgate_otp"]
        client.post(f"/deals/{pay_deal_id}/verify-pin", json={"stage": "farmgate", "pin": farm_pin}, headers={"Authorization": "Bearer user:buyer_1"})

        # Transporter review on EX_FARM -> 400 (Decision 3)
        ex_trans = client.post(
            f"/deals/{pay_deal_id}/review",
            json={"target_role": "transporter", "rating": 5.0},
            headers={"Authorization": "Bearer user:farmer_1"},
        )
        assert ex_trans.status_code == 400

        # Non-farmer confirm-payment -> 403
        bad_pay = client.post(
            f"/deals/{pay_deal_id}/confirm-payment",
            json={"status": "DISPUTED"},
            headers={"Authorization": "Bearer user:buyer_1"},
        )
        assert bad_pay.status_code == 403

        # Farmer disputes payment -> deal becomes DISPUTED, buyer payment_defaults_count stays 0
        dispute = client.post(
            f"/deals/{pay_deal_id}/confirm-payment",
            json={"status": "DISPUTED"},
            headers={"Authorization": "Bearer user:farmer_1"},
        )
        assert dispute.status_code == 200
        assert dispute.json()["status"] == "DISPUTED"
        assert dispute.json()["payment_status"] == "DISPUTED"
        assert fake_db.collection("users").document("buyer_1").get().to_dict()["payment_defaults_count"] == 0


def test_ex_farm_pin_flow_and_bayesian_promotion(fake_db):
    deal_ratings = [5.0, 5.0, 4.0]
    with (
        patch("app.main.get_firestore_client", return_value=fake_db),
        patch("app.security.verify_id_token", side_effect=_token_decoder),
        TestClient(app) as client,
    ):
        for idx, r_val in enumerate(deal_ratings):
            b_id = f"batch_ex_{idx}"
            bid_id = f"bid_ex_{idx}"
            fake_db.collection("inventory_batches").document(b_id).set({
                "batch_id": b_id,
                "farmer_id": "farmer_1",
                "crop_id": "tomato",
                "quantity_qtl": 40.0,
                "status": "LISTED_ACTIVE",
                "location": {"state": "Karnataka", "district": "Dharwad", "village": "Hubballi", "lat": 15.36, "lng": 75.12},
                "is_demo": False,
                "demo_owner_uid": None,
            })
            fake_db.collection("buyer_bids").document(bid_id).set({
                "bid_id": bid_id,
                "batch_id": b_id,
                "farmer_id": "farmer_1",
                "buyer_id": "buyer_1",
                "offered_price_per_qtl": 1950.0,
                "delivery_term": "EX_FARM",
                "bid_revision": 0,
                "status": "OPEN",
                "is_demo": False,
                "demo_owner_uid": None,
            })

            d_res = client.post(
                "/deals",
                json={"batch_id": b_id, "bid_id": bid_id, "expected_bid_revision": 0},
                headers={"Authorization": "Bearer user:farmer_1"},
            )
            assert d_res.status_code == 200
            d_id = d_res.json()["deal_id"]
            assert not fake_db.collection("deals_and_reviews").document(d_id).collection("secrets").document("buyer").get().exists

            farm_pin = fake_db.collection("deals_and_reviews").document(d_id).collection("secrets").document("farmer").get().to_dict()["farmgate_otp"]

            r_farmer = client.post(
                f"/deals/{d_id}/verify-pin",
                json={"stage": "farmgate", "pin": farm_pin},
                headers={"Authorization": "Bearer user:farmer_1"},
            )
            assert r_farmer.status_code == 403

            r_buyer = client.post(
                f"/deals/{d_id}/verify-pin",
                json={"stage": "farmgate", "pin": farm_pin},
                headers={"Authorization": "Bearer user:buyer_1"},
            )
            assert r_buyer.status_code == 200
            assert r_buyer.json()["status"] == "FULFILLED"

            rev_res = client.post(
                f"/deals/{d_id}/review",
                json={"target_role": "buyer", "rating": r_val},
                headers={"Authorization": "Bearer user:farmer_1"},
            )
            assert rev_res.status_code == 200

        buyer_final = fake_db.collection("users").document("buyer_1").get().to_dict()
        assert buyer_final["rating_sum"] == 14.0
        assert buyer_final["rating_count"] == 3
        assert buyer_final["completed_deals_count"] == 3
        assert buyer_final["trust_score"] == 4.08
        assert buyer_final["user_status"] == "VERIFIED"


def test_bid_revision_mismatch_expired_bid_and_cross_realm(fake_db):
    with (
        patch("app.main.get_firestore_client", return_value=fake_db),
        patch("app.security.verify_id_token", side_effect=_token_decoder),
        TestClient(app) as client,
    ):
        # Revision mismatch -> 409
        rev_err = client.post(
            "/deals",
            json={"batch_id": "batch_live", "bid_id": "bid_live_2", "expected_bid_revision": 2},
            headers={"Authorization": "Bearer user:farmer_1"},
        )
        assert rev_err.status_code == 409

        # Cross-realm mixing (live batch + demo route) -> 403
        mix_err = client.post(
            "/deals",
            json={"batch_id": "batch_live", "bid_id": "bid_live_1", "route_id": "route_1", "expected_bid_revision": 0},
            headers={"Authorization": "Bearer user:farmer_1"},
        )
        assert mix_err.status_code == 403

        # Expired bid -> 409
        fake_db.collection("buyer_bids").document("bid_live_2").update({
            "expires_at": datetime.now(timezone.utc) - timedelta(minutes=5),
        })
        exp_err = client.post(
            "/deals",
            json={"batch_id": "batch_live", "bid_id": "bid_live_2", "expected_bid_revision": 0},
            headers={"Authorization": "Bearer user:farmer_1"},
        )
        assert exp_err.status_code == 409


def test_telegram_link_token_and_completion_v3(fake_db, monkeypatch):
    monkeypatch.setenv("BOT_WEBHOOK_SECRET", "super-secret-bot-hook")
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "KisaanSaathiAgriBot")

    with (
        patch("app.main.get_firestore_client", return_value=fake_db),
        patch("app.security.verify_id_token", side_effect=_token_decoder),
        TestClient(app) as client,
    ):
        tok_res = client.post(
            "/auth/telegram-link-token",
            headers={"Authorization": "Bearer user:farmer_1"},
        )
        assert tok_res.status_code == 200
        raw_token = tok_res.json()["deep_link"].split("?start=", 1)[1]

        bad_hook = client.post(
            "/auth/telegram-link-complete",
            json={"token": raw_token, "telegram_chat_id": "99887766"},
            headers={"X-Bot-Webhook-Secret": "wrong-secret"},
        )
        assert bad_hook.status_code == 403

        ok_hook = client.post(
            "/auth/telegram-link-complete",
            json={"token": raw_token, "telegram_chat_id": "99887766"},
            headers={"X-Bot-Webhook-Secret": "super-secret-bot-hook"},
        )
        assert ok_hook.status_code == 200
        assert ok_hook.json()["uid"] == "farmer_1"

        # v3.0: stored in server-only telegram_identities/{id}, NOT private/profile
        tg_identity = fake_db.collection("telegram_identities").document("99887766").get().to_dict()
        assert tg_identity["uid"] == "farmer_1"
        assert not fake_db.collection("users/farmer_1/private").document("profile").get().exists

        replay = client.post(
            "/auth/telegram-link-complete",
            json={"token": raw_token, "telegram_chat_id": "99887766"},
            headers={"X-Bot-Webhook-Secret": "super-secret-bot-hook"},
        )
        assert replay.status_code == 409


def test_app_check_toggle_and_runtime_quota_and_kill_switch(fake_db, monkeypatch):
    monkeypatch.setenv("APP_CHECK_ENFORCED", "true")

    with (
        patch("app.main.get_firestore_client", return_value=fake_db),
        patch("app.security.verify_id_token", side_effect=_token_decoder),
        patch("app.security.verify_app_check_token", side_effect=lambda t: {"app_id": "web"} if t == "good-ac" else (_ for _ in ()).throw(ValueError("bad"))),
        TestClient(app) as client,
    ):
        missing = client.post("/batches/batch_live/publish", headers={"Authorization": "Bearer user:farmer_1"})
        assert missing.status_code == 401

        bad = client.post(
            "/batches/batch_live/publish",
            headers={"Authorization": "Bearer user:farmer_1", "X-Firebase-AppCheck": "bad-ac"},
        )
        assert bad.status_code == 401

        good = client.post(
            "/batches/batch_live/publish",
            headers={"Authorization": "Bearer user:farmer_1", "X-Firebase-AppCheck": "good-ac"},
        )
        assert good.status_code == 200

        # config/runtime kill switch -> 503
        fake_db.collection("config").document("runtime").set({"llm_kill_switch": True})
        killed = client.post(
            "/simulate",
            json={"batch_id": "batch_live"},
            headers={"Authorization": "Bearer user:farmer_1", "X-Firebase-AppCheck": "good-ac"},
        )
        assert killed.status_code == 503

        # Daily quota exceeded -> 429
        day_key = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        fake_db.collection("config").document("runtime").set({
            "llm_kill_switch": False,
            "daily_sim_limit_real": 1,
            "usage_counters": {day_key: {"simulate_real": 1}},
        })
        quota = client.post(
            "/simulate",
            json={"batch_id": "batch_live"},
            headers={"Authorization": "Bearer user:farmer_1", "X-Firebase-AppCheck": "good-ac"},
        )
        assert quota.status_code == 429


def test_gate6_no_rival_bid_leak_in_notifications_or_advisories(fake_db):
    async def fast_crew(*args, **kwargs):
        return [_mock_rec_card(bid_id="bid_live_1", route_id="route_live_1")], {"llm_model": "gemini-3.5-flash-lite"}

    with (
        patch("app.main.get_firestore_client", return_value=fake_db),
        patch("app.security.verify_id_token", side_effect=_token_decoder),
        patch("app.main._run_crew_pipeline", side_effect=fast_crew),
        TestClient(app) as client,
    ):
        sim = client.post(
            "/simulate",
            json={"batch_id": "batch_live"},
            headers={"Authorization": "Bearer user:farmer_1"},
        )
        assert sim.status_code == 200

        deal = client.post(
            "/deals",
            json={
                "batch_id": "batch_live",
                "bid_id": "bid_live_1",
                "route_id": "route_live_1",
                "expected_bid_revision": 0,
            },
            headers={"Authorization": "Bearer user:farmer_1"},
        )
        assert deal.status_code == 200

    # Gate 6 #8: Assert no notification ever leaks competing offered_price_per_qtl or rival buyer_ids
    notifs = fake_db.collection("notifications").get()
    assert len(notifs) >= 2
    for snap in notifs:
        payload = snap.to_dict() or {}
        serialized = str(payload)
        assert "offered_price_per_qtl" not in payload
        assert "2000" not in serialized
        assert "1920" not in serialized
        if payload.get("user_id") == "buyer_2":
            assert "buyer_1" not in serialized


def test_cloud_tasks_oidc_and_secret_auth_for_simulate_only(fake_db, monkeypatch):
    monkeypatch.setenv("TASKS_INVOKER_SA_EMAIL", "tasks-invoker@kisaansaathi-28cec.iam.gserviceaccount.com")
    monkeypatch.setenv("CLOUD_TASKS_AUDIENCE", "https://crewai-engine.example.run.app")
    monkeypatch.setenv("INTERNAL_TASKS_SECRET", "internal-tasks-shared-secret")

    async def fast_crew(*args, **kwargs):
        return [_mock_rec_card(bid_id="bid_live_1", route_id="route_live_1")], {"llm_model": "gemini-3.5-flash-lite"}

    def fake_oidc(token: str, audience: str | None = None) -> dict:
        if token == "valid-oidc-token" and audience == "https://crewai-engine.example.run.app":
            return {
                "email": "tasks-invoker@kisaansaathi-28cec.iam.gserviceaccount.com",
                "email_verified": True,
                "aud": audience,
                "sub": "1122334455",
            }
        if token == "wrong-sa-oidc":
            return {
                "email": "attacker@other-project.iam.gserviceaccount.com",
                "email_verified": True,
                "aud": audience,
                "sub": "999999",
            }
        raise ValueError("Invalid OIDC token")

    with (
        patch("app.main.get_firestore_client", return_value=fake_db),
        patch("app.security.verify_id_token", side_effect=_token_decoder),
        patch("app.security.verify_google_oidc_token", side_effect=fake_oidc),
        patch("app.main._run_crew_pipeline", side_effect=fast_crew),
        TestClient(app) as client,
    ):
        manual_oidc = client.post(
            "/simulate",
            json={"batch_id": "batch_live", "trigger": "manual"},
            headers={"Authorization": "Bearer valid-oidc-token"},
        )
        assert manual_oidc.status_code == 403

        bad_sa = client.post(
            "/simulate",
            json={"batch_id": "batch_live", "trigger": "auto_bid_debounce"},
            headers={"Authorization": "Bearer wrong-sa-oidc"},
        )
        assert bad_sa.status_code == 401

        deals_oidc = client.post(
            "/deals",
            json={"batch_id": "batch_live", "bid_id": "bid_live_1"},
            headers={"Authorization": "Bearer valid-oidc-token"},
        )
        assert deals_oidc.status_code == 401

        ok_oidc = client.post(
            "/simulate",
            json={"batch_id": "batch_live", "trigger": "auto_bid_debounce"},
            headers={"Authorization": "Bearer valid-oidc-token"},
        )
        assert ok_oidc.status_code == 200
        assert ok_oidc.json()["status"] == "LISTED_ACTIVE"

        bad_secret = client.post(
            "/simulate",
            json={"batch_id": "batch_live", "trigger": "auto_bid_debounce"},
            headers={"X-Internal-Tasks-Secret": "wrong-secret"},
        )
        assert bad_secret.status_code == 401

        manual_secret = client.post(
            "/simulate",
            json={"batch_id": "batch_live", "trigger": "manual"},
            headers={"X-Internal-Tasks-Secret": "internal-tasks-shared-secret"},
        )
        assert manual_secret.status_code == 403

        ok_secret = client.post(
            "/simulate",
            json={"batch_id": "batch_live", "trigger": "auto_bid_debounce"},
            headers={"X-Internal-Tasks-Secret": "internal-tasks-shared-secret"},
        )
        assert ok_secret.status_code == 202
        assert ok_secret.json()["status"] == "skipped_debounced"


def test_gate5_post_simulate_fallback_drill_with_blocked_external_apis(fake_db, monkeypatch):
    """Gate 5: POST /simulate returns 200 with cache mandi + local_matrix routing when APIs fail."""
    import httpx
    import app.main as main_mod

    monkeypatch.setenv("DATA_GOV_API_KEY", "")
    monkeypatch.setenv("AGMARKNET_API_URL", "")
    monkeypatch.setenv("GOOGLE_MAPS_API_KEY", "")

    async def fake_crew_pipeline(
        *,
        batch_id,
        batch_data,
        db,
        fee_mode=None,
        eligible_bids=None,
        routes=None,
    ):
        from app.config import get_source_telemetry, reset_source_telemetry
        from app.tools.market_tools import fetch_mandi_prices
        from app.tools.routing_tools import get_distance

        reset_source_telemetry()
        fetch_mandi_prices(crop_id="tomato", state="Karnataka", district="Dharwad", fee_mode=fee_mode)
        get_distance.run(origin="Hubballi", destination="Belagavi")
        sources = get_source_telemetry()
        return [], {
            "mode": "deterministic_fallback",
            "llm_model": "gemini-3.5-flash-lite",
            "mandi": sources.get("mandi", "cache"),
            "routing": sources.get("routing", "local_matrix"),
        }

    with (
        patch("httpx.get", side_effect=httpx.TimeoutException("simulated timeout")),
        patch("app.main.get_firestore_client", return_value=fake_db),
        patch(
            "app.security.verify_id_token",
            return_value={
                "uid": "demo_farmer_session",
                "firebase": {"sign_in_provider": "anonymous"},
            },
        ),
        patch.object(main_mod, "_run_crew_pipeline", side_effect=fake_crew_pipeline),
        TestClient(app) as client,
    ):
        resp = client.post(
            "/simulate",
            json={"batch_id": "batch_1", "trigger": "manual", "fee_mode": "karnataka_statutory"},
            headers={"Authorization": "Bearer fake-token"},
        )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["simulation_state"] == "COMPLETED"
    assert body["recommendations_count"] >= 2
    assert body["data_sources"]["mandi"] == "cache"
    assert body["data_sources"]["routing"] == "local_matrix"
