"""
transactions.py — Server-authoritative Firestore v3.0 transactional handlers.

Covers:
  - Batch publishing (POST /batches/{batch_id}/publish: DRAFT/PENDING_SIMULATION -> LISTED_ACTIVE)
  - Atomic simulation lock acquisition (90s stale takeover + 60s auto_bid_debounce + private/terms)
  - Simulation artifact persistence (simulation_runs/{run_id}, advisory/latest, privacy-safe notifications)
  - Runtime kill switch & daily quota enforcement (config/runtime)
  - Idempotency key tracking (idempotency_keys/{key})
  - Atomic deal booking (/deals) with bid_revision check, same-realm guard, secrets/{farmer,buyer,verifier},
    competing bids -> NOT_SELECTED, and immutable audit_log
  - Role-enforced PIN custody verification (/deals/{id}/verify-pin) with 5-attempt lockout & OTP expiry
  - Farmer payment confirmation (/deals/{id}/confirm-payment) without immediate payment_defaults penalty
  - Atomic deal cancellation (/deals/{id}/cancel) restoring batch & route
  - Post-fulfillment Bayesian review updates (/deals/{id}/review) incl. buyer_to_transporter
  - Server-only Telegram deep-link tokens (telegram_links + telegram_identities)
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, TypeVar

from fastapi import HTTPException

from app.formulas import (
    check_bid_eligibility,
    compute_bayesian_trust_score,
    compute_net_realization,
    resolve_max_trips,
)
from app.security import (
    enforce_demo_access,
    enforce_same_demo_realm,
    generate_otp_pin,
    generate_telegram_token,
    hash_otp_pin,
    hash_telegram_token,
    is_anonymous_token,
    is_cloud_tasks_token,
    verify_otp_pin,
)

T = TypeVar("T")
STALE_SIMULATION_LOCK_SECONDS = 90
AUTO_BID_DEBOUNCE_SECONDS = 60
TELEGRAM_TOKEN_TTL_SECONDS = 600
OTP_TTL_HOURS = 48
DEAL_PICKUP_DEADLINE_HOURS = 48
MAX_PIN_ATTEMPTS = 5
PIN_LOCKOUT_MINUTES = 30
IDEMPOTENCY_TTL_HOURS = 24


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def to_utc_datetime(val: Any) -> datetime | None:
    """Normalize Firestore Timestamp, datetime, or ISO-8601 string into UTC datetime."""
    if val is None:
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo is not None else val.replace(tzinfo=timezone.utc)
    if hasattr(val, "ToDatetime"):
        dt = val.ToDatetime()
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    if isinstance(val, str):
        try:
            cleaned = val.replace("Z", "+00:00")
            dt = datetime.fromisoformat(cleaned)
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def run_in_transaction(db: Any, callback: Callable[[Any], T]) -> T:
    """
    Execute `callback(txn)` inside an atomic Firestore transaction.
    Supports both production google-cloud-firestore Client and in-memory test doubles.
    """
    txn = db.transaction()
    try:
        from firebase_admin import firestore as fb_firestore
        from google.cloud.firestore_v1.transaction import Transaction as RealTransaction

        if isinstance(txn, RealTransaction):
            @fb_firestore.transactional
            def _run(t):
                return callback(t)

            return _run(txn)
    except ImportError:
        pass

    with txn:
        return callback(txn)


def _write_audit_log(
    txn: Any,
    db: Any,
    *,
    actor_uid: str,
    action: str,
    target_path: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    now: datetime,
) -> None:
    """Append an immutable server-only audit_log entry."""
    log_id = f"log_{uuid.uuid4().hex[:16]}"
    log_ref = db.collection("audit_log").document(log_id)
    txn.set(
        log_ref,
        {
            "log_id": log_id,
            "actor_uid": actor_uid,
            "action": action,
            "target_path": target_path,
            "before": before,
            "after": after,
            "created_at": now,
        },
    )


def build_safe_notification(
    *,
    user_id: str,
    notif_type: str,
    title: str,
    body: str,
    is_demo: bool,
    demo_owner_uid: str | None,
    now: datetime,
    channel: str = "in_app",
) -> dict[str, Any]:
    """
    Construct a privacy-safe notification document.
    Spec §3.6 & Gate 6 #8: strictly forbidden from containing rival buyer prices or IDs.
    """
    notif_id = f"notif_{uuid.uuid4().hex[:14]}"
    return {
        "notification_id": notif_id,
        "user_id": user_id,
        "type": notif_type,
        "channel": channel,
        "title": title,
        "body": body,
        "read": False,
        "dispatched_at": now,
        "is_demo": is_demo,
        "demo_owner_uid": demo_owner_uid,
        "created_at": now,
    }


def check_and_consume_runtime_quota(
    db: Any,
    is_demo: bool,
    now: datetime | None = None,
) -> None:
    """
    Enforce config/runtime llm_kill_switch & daily_sim_limit_real/demo when present.
    No-op if config/runtime document has not been provisioned yet.
    """
    current_time = now or utc_now()
    runtime_ref = db.collection("config").document("runtime")
    day_key = current_time.strftime("%Y-%m-%d")
    counter_field = "simulate_demo" if is_demo else "simulate_real"
    limit_field = "daily_sim_limit_demo" if is_demo else "daily_sim_limit_real"

    def _txn(txn: Any) -> None:
        snap = runtime_ref.get(transaction=txn)
        if not snap.exists:
            return
        cfg = dict(snap.to_dict() or {})
        if cfg.get("llm_kill_switch"):
            raise HTTPException(
                status_code=503,
                detail="AI simulation is temporarily paused by runtime kill switch.",
            )

        daily_limit = cfg.get(limit_field)
        counters = dict(cfg.get("usage_counters") or {})
        day_counters = dict(counters.get(day_key) or {})
        used = int(day_counters.get(counter_field) or 0)
        if daily_limit is not None and used >= int(daily_limit):
            raise HTTPException(
                status_code=429,
                detail=f"Daily simulation quota ({daily_limit}) reached for {'demo' if is_demo else 'live'} realm.",
            )

        day_counters[counter_field] = used + 1
        counters[day_key] = day_counters
        txn.update(runtime_ref, {"usage_counters": counters, "updated_at": current_time})

    run_in_transaction(db, _txn)


def claim_idempotency_key(
    db: Any,
    *,
    endpoint: str,
    uid: str,
    idempotency_key: str | None,
    payload: dict[str, Any],
    now: datetime | None = None,
) -> tuple[str | None, dict[str, Any] | None]:
    """
    Optional Idempotency-Key deduplication via idempotency_keys/{doc_id}.
    Returns (doc_id, cached_response_if_completed_else_None).
    """
    if not idempotency_key or not idempotency_key.strip():
        return None, None
    current_time = now or utc_now()
    raw_id = f"{endpoint}:{uid}:{idempotency_key.strip()}"
    doc_id = hashlib.sha256(raw_id.encode("utf-8")).hexdigest()[:32]
    req_hash = hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    key_ref = db.collection("idempotency_keys").document(doc_id)

    def _txn(txn: Any) -> tuple[str | None, dict[str, Any] | None]:
        snap = key_ref.get(transaction=txn)
        if snap.exists:
            existing = dict(snap.to_dict() or {})
            exp = to_utc_datetime(existing.get("expires_at"))
            if exp is None or exp > current_time:
                if existing.get("request_hash") != req_hash:
                    raise HTTPException(
                        status_code=409,
                        detail="Idempotency-Key already used with a different request payload.",
                    )
                if existing.get("response_body") is not None:
                    return doc_id, dict(existing["response_body"])
        txn.set(
            key_ref,
            {
                "endpoint": endpoint,
                "uid": uid,
                "request_hash": req_hash,
                "response_hash": None,
                "response_body": None,
                "expires_at": current_time + timedelta(hours=IDEMPOTENCY_TTL_HOURS),
                "created_at": current_time,
            },
        )
        return doc_id, None

    return run_in_transaction(db, _txn)


def save_idempotency_response(
    db: Any,
    doc_id: str | None,
    response_body: dict[str, Any],
) -> None:
    if not doc_id:
        return
    resp_hash = hashlib.sha256(
        json.dumps(response_body, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    db.collection("idempotency_keys").document(doc_id).set(
        {"response_hash": resp_hash, "response_body": response_body},
        merge=True,
    )


def publish_batch_atomic(
    db: Any,
    batch_id: str,
    decoded_token: dict[str, Any],
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Spec v3.0 Decision 1: Server-authoritative POST /batches/{batch_id}/publish.
    Transitions DRAFT / PENDING_SIMULATION -> LISTED_ACTIVE after verifying ownership & private/terms.
    """
    caller_uid = str(decoded_token["uid"])
    is_anon = is_anonymous_token(decoded_token)
    current_time = now or utc_now()
    batch_ref = db.collection("inventory_batches").document(batch_id)
    terms_ref = batch_ref.collection("private").document("terms")

    def _txn(txn: Any) -> dict[str, Any]:
        batch_snap = batch_ref.get(transaction=txn)
        if not batch_snap.exists:
            raise HTTPException(status_code=404, detail=f"Batch '{batch_id}' not found.")
        data = dict(batch_snap.to_dict() or {})

        is_demo = bool(data.get("is_demo", False))
        demo_owner_uid = data.get("demo_owner_uid")
        enforce_demo_access(decoded_token, is_demo, demo_owner_uid)

        farmer_id = str(data.get("farmer_id") or "")
        if not (caller_uid == farmer_id or (is_anon and is_demo and (demo_owner_uid in (None, caller_uid)))):
            raise HTTPException(
                status_code=403,
                detail="Only the owning farmer (or owning demo session) can publish this batch.",
            )

        status = str(data.get("status") or "")
        if status == "LISTED_ACTIVE":
            return {
                "batch_id": batch_id,
                "status": "LISTED_ACTIVE",
                "message": "Batch is already LISTED_ACTIVE.",
            }
        if status not in ("DRAFT", "PENDING_SIMULATION"):
            raise HTTPException(
                status_code=409,
                detail=f"Cannot publish batch in status '{status}'. Expected DRAFT or PENDING_SIMULATION.",
            )

        terms_snap = terms_ref.get(transaction=txn)
        if not terms_snap.exists and data.get("floor_price_per_qtl") is None and data.get("min_price_per_qtl") is None:
            raise HTTPException(
                status_code=400,
                detail="private/terms (floor_price_per_qtl & exact_pickup_location) must exist before publishing.",
            )

        txn.update(batch_ref, {"status": "LISTED_ACTIVE", "updated_at": current_time})
        _write_audit_log(
            txn,
            db,
            actor_uid=caller_uid,
            action="PUBLISH_BATCH",
            target_path=f"inventory_batches/{batch_id}",
            before={"status": status},
            after={"status": "LISTED_ACTIVE"},
            now=current_time,
        )
        return {
            "batch_id": batch_id,
            "status": "LISTED_ACTIVE",
            "message": "Batch published to marketplace.",
        }

    return run_in_transaction(db, _txn)


def acquire_simulation_lock(
    db: Any,
    batch_id: str,
    decoded_token: dict[str, Any],
    trigger: str = "manual",
    now: datetime | None = None,
) -> tuple[str, dict[str, Any], str | None]:
    """
    Atomically acquire a simulation lock on `inventory_batches/{batch_id}`.
    Decision 1: accepts DRAFT, PENDING_SIMULATION, or LISTED_ACTIVE.
    Reads farmer-only `private/terms` in memory (never copies floor/location back to public batch).
    Returns ("LOCKED", batch_data, lock_id) or ("SKIP_DEBOUNCED", batch_data, None).
    """
    current_time = now or utc_now()
    batch_ref = db.collection("inventory_batches").document(batch_id)
    terms_ref = batch_ref.collection("private").document("terms")

    def _txn(txn: Any) -> tuple[str, dict[str, Any], str | None]:
        snap = batch_ref.get(transaction=txn)
        if not snap.exists:
            raise HTTPException(status_code=404, detail=f"Batch '{batch_id}' not found.")

        data = dict(snap.to_dict() or {})
        enforce_demo_access(
            decoded_token,
            bool(data.get("is_demo", False)),
            data.get("demo_owner_uid"),
        )

        terms_snap = terms_ref.get(transaction=txn)
        if terms_snap.exists:
            terms_data = dict(terms_snap.to_dict() or {})
            data["_resolved_floor_price_per_qtl"] = float(terms_data.get("floor_price_per_qtl") or 0.0)
            if terms_data.get("exact_pickup_location"):
                data["_exact_pickup_location"] = terms_data["exact_pickup_location"]
        else:
            data["_resolved_floor_price_per_qtl"] = float(
                data.get("floor_price_per_qtl")
                if data.get("floor_price_per_qtl") is not None
                else data.get("min_price_per_qtl", 0.0)
            )
            data["_exact_pickup_location"] = data.get("location") or data.get("farmer_location")

        status = str(data.get("status") or "")
        started_at = to_utc_datetime(data.get("simulation_started_at"))

        if status == "SIMULATING":
            is_stale = (
                started_at is None
                or (current_time - started_at).total_seconds() >= STALE_SIMULATION_LOCK_SECONDS
            )
            if not is_stale:
                raise HTTPException(
                    status_code=409,
                    detail="Simulation is already in progress for this batch.",
                )
        elif status not in ("DRAFT", "PENDING_SIMULATION", "LISTED_ACTIVE"):
            raise HTTPException(
                status_code=409,
                detail=f"Cannot simulate batch in status '{status}'. Expected DRAFT, PENDING_SIMULATION, or LISTED_ACTIVE.",
            )

        last_sim = to_utc_datetime(data.get("last_simulated_at"))
        if (
            trigger == "auto_bid_debounce"
            and last_sim is not None
            and (current_time - last_sim).total_seconds() < AUTO_BID_DEBOUNCE_SECONDS
        ):
            return "SKIP_DEBOUNCED", data, None

        lock_id = str(uuid.uuid4())
        txn.update(
            batch_ref,
            {
                "status": "SIMULATING",
                "simulation_state": "SIMULATING",
                "simulation_lock_id": lock_id,
                "simulation_started_at": current_time,
                "updated_at": current_time,
            },
        )
        return "LOCKED", data, lock_id

    return run_in_transaction(db, _txn)


def release_simulation_lock_on_error(
    db: Any,
    batch_id: str,
    previous_status: str,
    lock_id: str | None,
) -> None:
    """Restore batch status cleanly if pipeline fails while holding a lock."""
    batch_ref = db.collection("inventory_batches").document(batch_id)
    fallback_status = (
        previous_status
        if previous_status in ("DRAFT", "PENDING_SIMULATION", "LISTED_ACTIVE")
        else "PENDING_SIMULATION"
    )
    now = utc_now()

    def _txn(txn: Any) -> None:
        snap = batch_ref.get(transaction=txn)
        if not snap.exists:
            return
        data = snap.to_dict() or {}
        if lock_id and data.get("simulation_lock_id") != lock_id:
            return
        txn.update(
            batch_ref,
            {
                "status": fallback_status,
                "simulation_state": "FAILED",
                "simulation_lock_id": None,
                "updated_at": now,
            },
        )

    run_in_transaction(db, _txn)


def write_simulation_artifacts(
    db: Any,
    *,
    batch_id: str,
    batch_data: dict[str, Any],
    recommendations: list[dict[str, Any]],
    rejected_bids: list[dict[str, Any]],
    data_sources: dict[str, Any],
    simulation_state: str,
    latency_ms: float = 0.0,
    grounding_passed: bool = True,
    now: datetime | None = None,
) -> str:
    """
    Spec v3.0 §3.2:
      - Persist private simulation history to inventory_batches/{batch_id}/simulation_runs/{run_id}
      - Mirror latest recommendation payload to inventory_batches/{batch_id}/advisory/latest
      - Update public inventory_batches/{batch_id} with status/simulation_state ONLY (no floor/recs)
      - Emit a privacy-safe farmer notification (no competing buyer prices/IDs)
    """
    current_time = now or utc_now()
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    farmer_id = str(batch_data.get("farmer_id") or "")
    is_demo = bool(batch_data.get("is_demo", False))
    demo_owner_uid = batch_data.get("demo_owner_uid")

    telemetry = data_sources.get("token_telemetry") or {}
    med = telemetry.get("medium") or {}
    high = telemetry.get("high") or {}
    prompt_tokens = int(med.get("prompt_token_count", 0)) + int(high.get("prompt_token_count", 0))
    thinking_tokens = int(med.get("thoughts_token_count", 0)) + int(high.get("thoughts_token_count", 0))
    output_tokens = int(med.get("candidates_token_count", 0)) + int(high.get("candidates_token_count", 0))

    run_doc = {
        "run_id": run_id,
        "batch_id": batch_id,
        "farmer_id": farmer_id,
        "recommendations": recommendations,
        "rejected_bids": rejected_bids,
        "data_sources": data_sources,
        "model": str(data_sources.get("llm_model") or "gemini-3.5-flash-lite"),
        "thinking_level": {"market_agent": "medium", "logistics_agent": "medium", "strategist_agent": "high"},
        "prompt_tokens": prompt_tokens,
        "thinking_tokens": thinking_tokens,
        "output_tokens": output_tokens,
        "latency_ms": round(float(latency_ms), 2),
        "grounding_passed": grounding_passed,
        "input_snapshot": {
            "crop_id": batch_data.get("crop_id"),
            "quantity_qtl": batch_data.get("quantity_qtl"),
        },
        "is_demo": is_demo,
        "demo_owner_uid": demo_owner_uid,
        "created_at": current_time,
    }

    advisory_doc = {
        "run_id": run_id,
        "batch_id": batch_id,
        "farmer_id": farmer_id,
        "simulation_state": simulation_state,
        "recommendations": recommendations,
        "rejected_bids": rejected_bids,
        "data_sources": data_sources,
        "is_demo": is_demo,
        "demo_owner_uid": demo_owner_uid,
        "created_at": current_time,
        "updated_at": current_time,
    }

    batch_ref = db.collection("inventory_batches").document(batch_id)
    run_ref = batch_ref.collection("simulation_runs").document(run_id)
    advisory_ref = batch_ref.collection("advisory").document("latest")

    batch_ref.update(
        {
            "status": "LISTED_ACTIVE",
            "simulation_state": simulation_state,
            "simulation_lock_id": None,
            "last_simulated_at": current_time,
            "updated_at": current_time,
        }
    )
    run_ref.set(run_doc)
    advisory_ref.set(advisory_doc)

    if farmer_id:
        crop_label = str(batch_data.get("crop_id") or "crop").replace("_", " ").title()
        msg = (
            f"Your {crop_label} batch is listed and awaiting eligible buyer bids."
            if simulation_state == "AWAITING_BIDS"
            else f"AI channel analysis ready for your {crop_label} batch ({len(recommendations)} channel options ranked)."
        )
        notif = build_safe_notification(
            user_id=farmer_id,
            notif_type="SIMULATION_READY",
            title=f"{crop_label} Simulation Update",
            body=msg,
            is_demo=is_demo,
            demo_owner_uid=demo_owner_uid,
            now=current_time,
        )
        db.collection("notifications").document(notif["notification_id"]).set(notif)

    return run_id


def filter_open_bids_for_batch(
    db: Any,
    batch_id: str,
    floor_price_per_qtl: float,
    *,
    batch_is_demo: bool | None = None,
    batch_demo_owner_uid: str | None = None,
    now: datetime | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Fetch all OPEN buyer_bids for `batch_id` and apply Spec §1.6 + v3.0 expiry & realm filters.
    Returns (eligible_bids, rejected_bids).
    """
    current_time = now or utc_now()
    bid_docs = list(
        db.collection("buyer_bids")
        .where("batch_id", "==", batch_id)
        .where("status", "==", "OPEN")
        .stream()
    )

    eligible: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    for doc in bid_docs:
        bid = dict(doc.to_dict() or {})
        bid_id = doc.id

        # Same-realm invariant (never mix demo and live bids)
        if batch_is_demo is not None:
            b_demo = bool(bid.get("is_demo", False))
            if b_demo != bool(batch_is_demo):
                continue
            if b_demo and batch_demo_owner_uid and bid.get("demo_owner_uid") not in (None, batch_demo_owner_uid):
                continue

        expires_at = to_utc_datetime(bid.get("expires_at"))
        if expires_at is not None and expires_at <= current_time:
            rejected.append({
                "bid_id": bid_id,
                "buyer_id": str(bid.get("buyer_id") or ""),
                "reason": "BID_EXPIRED",
            })
            continue

        buyer_id = str(bid.get("buyer_id") or "")
        offered = float(bid.get("offered_price_per_qtl") or 0.0)
        term = str(bid.get("delivery_term") or "EX_FARM")

        raw_trust = float(bid.get("buyer_trust_snapshot") if bid.get("buyer_trust_snapshot") is not None else 3.5)
        user_status = str(bid.get("buyer_status_snapshot") or "PROVISIONAL")
        buyer_name = str(bid.get("buyer_name") or "")
        delivery_location = bid.get("delivery_location")

        if buyer_id:
            buyer_doc = db.collection("users").document(buyer_id).get()
            if buyer_doc.exists:
                b_user = buyer_doc.to_dict() or {}
                if b_user.get("trust_score") is not None:
                    raw_trust = float(b_user["trust_score"])
                if b_user.get("user_status"):
                    user_status = str(b_user["user_status"])
                if b_user.get("name"):
                    buyer_name = str(b_user["name"])
                if term == "FOR_MANDI" and not delivery_location:
                    delivery_location = b_user.get("location")

        ok, rej_reason, eff_trust = check_bid_eligibility(
            offered_price_per_qtl=offered,
            floor_price_per_qtl=floor_price_per_qtl,
            buyer_trust_score=raw_trust,
            buyer_status=user_status,
        )
        if not ok and rej_reason:
            rejected.append({
                "bid_id": bid_id,
                "buyer_id": buyer_id,
                "reason": rej_reason,
                "buyer_trust": raw_trust,
                "offered_price_per_qtl": offered,
            })
            continue

        eligible.append({
            "bid_id": bid_id,
            "batch_id": batch_id,
            "buyer_id": buyer_id,
            "buyer_name": buyer_name or "Direct Buyer",
            "offered_price_per_qtl": offered,
            "delivery_term": term,
            "delivery_location": delivery_location,
            "buyer_trust_snapshot": eff_trust,
            "buyer_status_snapshot": user_status,
            "is_provisional": user_status == "PROVISIONAL",
        })

    return eligible, rejected


def create_deal_atomic(
    db: Any,
    decoded_token: dict[str, Any],
    batch_id: str,
    bid_id: str,
    route_id: str | None = None,
    expected_bid_revision: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Spec v3.0 §4 POST /deals:
      Inside one atomic transaction:
        - Confirms same-realm invariant across batch, bid, and route
        - Confirms batch.status == LISTED_ACTIVE, bid.status == OPEN, bid.expires_at > now,
          bid.bid_revision == expected_bid_revision (when supplied or v3.0)
        - Reads exact_pickup_location from private/terms and recommendation_snapshot from advisory/latest
        - Stores OTP hashes ONLY in secrets/verifier (allow read, write: if false)
        - Stores plaintext PINs in secrets/farmer and secrets/buyer (FOR_MANDI only)
        - Marks batch MATCHED_IN_TRANSIT, bid ACCEPTED, competing bids NOT_SELECTED, route CLAIMED
        - Appends immutable audit_log + privacy-safe notifications
    """
    caller_uid = str(decoded_token["uid"])
    is_anon = is_anonymous_token(decoded_token)
    current_time = now or utc_now()

    batch_ref = db.collection("inventory_batches").document(batch_id)
    terms_ref = batch_ref.collection("private").document("terms")
    advisory_ref = batch_ref.collection("advisory").document("latest")
    bid_ref = db.collection("buyer_bids").document(bid_id)
    competing_query = (
        db.collection("buyer_bids")
        .where("batch_id", "==", batch_id)
        .where("status", "==", "OPEN")
    )

    def _txn(txn: Any) -> dict[str, Any]:
        batch_snap = batch_ref.get(transaction=txn)
        if not batch_snap.exists:
            raise HTTPException(status_code=404, detail=f"Batch '{batch_id}' not found.")
        batch_data = dict(batch_snap.to_dict() or {})

        is_demo = bool(batch_data.get("is_demo", False))
        demo_owner_uid = batch_data.get("demo_owner_uid")
        enforce_demo_access(decoded_token, is_demo, demo_owner_uid)

        farmer_id = str(batch_data.get("farmer_id") or "")
        if caller_uid != farmer_id and not (is_anon and is_demo):
            raise HTTPException(
                status_code=403,
                detail="Only the owning farmer (or an active demo session on demo batches) can book deals.",
            )

        if batch_data.get("status") != "LISTED_ACTIVE":
            raise HTTPException(
                status_code=409,
                detail=f"Batch '{batch_id}' is in status '{batch_data.get('status')}', expected LISTED_ACTIVE.",
            )

        bid_snap = bid_ref.get(transaction=txn)
        if not bid_snap.exists:
            raise HTTPException(status_code=404, detail=f"Bid '{bid_id}' not found.")
        bid_data = dict(bid_snap.to_dict() or {})

        if bid_data.get("batch_id") != batch_id:
            raise HTTPException(status_code=400, detail="Bid does not belong to the specified batch.")
        if bid_data.get("status") != "OPEN":
            raise HTTPException(
                status_code=409,
                detail=f"Bid '{bid_id}' is no longer OPEN (current: {bid_data.get('status')}).",
            )

        bid_exp = to_utc_datetime(bid_data.get("expires_at"))
        if bid_exp is not None and bid_exp <= current_time:
            raise HTTPException(status_code=409, detail=f"Bid '{bid_id}' has expired.")

        bid_rev = int(bid_data.get("bid_revision") or 0)
        if expected_bid_revision is not None and bid_rev != int(expected_bid_revision):
            raise HTTPException(
                status_code=409,
                detail=f"Bid revision mismatch (expected {expected_bid_revision}, current {bid_rev}).",
            )

        realm_records: list[tuple[str, dict[str, Any]]] = [
            ("batch", batch_data),
            ("bid", bid_data),
        ]

        delivery_term = str(bid_data.get("delivery_term") or "EX_FARM")
        route_data: dict[str, Any] | None = None
        route_ref = None
        if delivery_term == "FOR_MANDI":
            if not route_id:
                raise HTTPException(status_code=400, detail="route_id is required for FOR_MANDI deals.")
            route_ref = db.collection("transporter_routes").document(route_id)
            route_snap = route_ref.get(transaction=txn)
            if not route_snap.exists:
                raise HTTPException(status_code=404, detail=f"Route '{route_id}' not found.")
            route_data = dict(route_snap.to_dict() or {})
            if route_data.get("status") != "AVAILABLE":
                raise HTTPException(
                    status_code=409,
                    detail=f"Route '{route_id}' is no longer AVAILABLE.",
                )
            realm_records.append(("route", route_data))

        enforce_same_demo_realm(realm_records)

        # Read remaining docs BEFORE any writes in this transaction
        terms_snap = terms_ref.get(transaction=txn)
        advisory_snap = advisory_ref.get(transaction=txn)
        buyer_id = str(bid_data.get("buyer_id") or "")
        buyer_user_snap = (
            db.collection("users").document(buyer_id).get(transaction=txn) if buyer_id else None
        )
        competing_snaps = list(competing_query.get(transaction=txn))

        exact_pickup_location = (
            (terms_snap.to_dict() or {}).get("exact_pickup_location")
            if terms_snap.exists
            else None
        ) or batch_data.get("location")

        rec_snapshot = None
        if advisory_snap.exists:
            for card in (advisory_snap.to_dict() or {}).get("recommendations") or []:
                if isinstance(card, dict) and card.get("bid_id") == bid_id:
                    if delivery_term == "EX_FARM" or card.get("route_id") in (None, route_id):
                        rec_snapshot = card
                        break

        buyer_trust = float(bid_data.get("buyer_trust_snapshot") or 3.5)
        buyer_status = str(bid_data.get("buyer_status_snapshot") or "PROVISIONAL")
        if buyer_user_snap is not None and buyer_user_snap.exists:
            b_user = buyer_user_snap.to_dict() or {}
            if b_user.get("trust_score") is not None:
                buyer_trust = float(b_user["trust_score"])
            if b_user.get("user_status"):
                buyer_status = str(b_user["user_status"])

        quantity_qtl = float(batch_data.get("quantity_qtl") or 0.0)
        offered_price = float(bid_data.get("offered_price_per_qtl") or 0.0)
        state = str((batch_data.get("location") or {}).get("state") or "Karnataka")
        shrinkage = 1.5

        if delivery_term == "EX_FARM":
            breakdown = compute_net_realization(
                quantity_qtl=quantity_qtl,
                price_per_qtl=offered_price,
                distance_km=0.0,
                tariff_per_km=0.0,
                is_backhaul=False,
                delivery_term="EX_FARM",
                shrinkage_rate_percent=shrinkage,
                buyer_trust_score=buyer_trust,
                transporter_trust_score=5.0,
                buyer_status=buyer_status,
                state=state,
            )
            eff_route_id = None
            transporter_id = None
        else:
            assert route_data is not None
            distance_km = float(route_data.get("declared_distance_km") or route_data.get("distance_km") or 50.0)
            tariff = float(route_data.get("tariff_per_km") or 15.0)
            capacity = float(route_data.get("capacity_qtl") or quantity_qtl)
            is_backhaul = bool(route_data.get("is_backhaul", False))
            surcharges = route_data.get("surcharges")
            trans_trust = float(route_data.get("transporter_trust_snapshot") or 4.0)
            crop_id = str(batch_data.get("crop_id") or "tomato")
            allowed_trips = resolve_max_trips(crop_id=crop_id)
            try:
                breakdown = compute_net_realization(
                    quantity_qtl=quantity_qtl,
                    price_per_qtl=offered_price,
                    distance_km=distance_km,
                    tariff_per_km=tariff,
                    is_backhaul=is_backhaul,
                    delivery_term="FOR_MANDI",
                    shrinkage_rate_percent=shrinkage,
                    buyer_trust_score=buyer_trust,
                    transporter_trust_score=trans_trust,
                    capacity_qtl=capacity,
                    surcharges=surcharges,
                    buyer_status=buyer_status,
                    state=state,
                    crop_id=crop_id,
                    max_trips=allowed_trips,
                )
            except ValueError as err:
                raise HTTPException(status_code=400, detail=str(err)) from err
            if breakdown.trips_required > allowed_trips:
                raise HTTPException(status_code=400, detail="EXCEEDS_MAX_TRIPS")
            eff_route_id = route_id
            transporter_id = str(route_data.get("transporter_id") or "")

        deal_id = f"deal_{uuid.uuid4().hex[:12]}"
        farmgate_otp = generate_otp_pin()
        scale_otp = generate_otp_pin() if delivery_term == "FOR_MANDI" else None
        otp_expires_at = current_time + timedelta(hours=OTP_TTL_HOURS)
        pickup_deadline = current_time + timedelta(hours=DEAL_PICKUP_DEADLINE_HOURS)

        deal_ref = db.collection("deals_and_reviews").document(deal_id)
        deal_doc = {
            "deal_id": deal_id,
            "batch_id": batch_id,
            "bid_id": bid_id,
            "bid_revision_locked": bid_rev,
            "route_id": eff_route_id,
            "crop_id": batch_data.get("crop_id") or "tomato",
            "quantity_qtl": quantity_qtl,
            "farmer_id": farmer_id,
            "buyer_id": buyer_id,
            "transporter_id": transporter_id,
            "delivery_term": delivery_term,
            "trips_required": breakdown.trips_required,
            "agreed_price_per_qtl": offered_price,
            "agreed_net_realization_estimate": breakdown.net_realization,
            "exact_pickup_location": exact_pickup_location,
            "recommendation_snapshot": rec_snapshot,
            "status": "MATCHED",
            "matched_at": current_time,
            "pickup_deadline": pickup_deadline,
            "verification_status": {
                "farmgate_verified": False,
                "scale_verified": False,
                "farmgate_verified_at": None,
                "scale_verified_at": None,
            },
            "payment_status": "PENDING",
            "payment_confirmed_at": None,
            "ratings": {
                "farmer_to_buyer": None,
                "buyer_to_farmer": None,
                "farmer_to_transporter": None,
                "buyer_to_transporter": None,
            },
            "is_demo": is_demo,
            "demo_owner_uid": demo_owner_uid,
            "schema_version": "3.0",
            "created_at": current_time,
            "updated_at": current_time,
        }
        txn.set(deal_ref, deal_doc)

        # Isolated secrets: farmer, buyer (FOR_MANDI only), and server-only verifier
        txn.set(
            deal_ref.collection("secrets").document("farmer"),
            {"farmgate_otp": farmgate_otp, "expires_at": otp_expires_at},
        )
        if delivery_term == "FOR_MANDI" and scale_otp is not None:
            txn.set(
                deal_ref.collection("secrets").document("buyer"),
                {"scale_otp": scale_otp, "expires_at": otp_expires_at},
            )
        txn.set(
            deal_ref.collection("secrets").document("verifier"),
            {
                "farmgate_otp_hash": hash_otp_pin(farmgate_otp),
                "scale_otp_hash": hash_otp_pin(scale_otp) if scale_otp else None,
                "farmgate_attempts": 0,
                "scale_attempts": 0,
                "locked_until": None,
                "otp_expires_at": otp_expires_at,
            },
        )

        txn.update(batch_ref, {"status": "MATCHED_IN_TRANSIT", "updated_at": current_time})
        txn.update(bid_ref, {"status": "ACCEPTED", "updated_at": current_time})

        for c_snap in competing_snaps:
            if c_snap.id != bid_id:
                txn.update(
                    db.collection("buyer_bids").document(c_snap.id),
                    {"status": "NOT_SELECTED", "updated_at": current_time},
                )
                comp_buyer = str((c_snap.to_dict() or {}).get("buyer_id") or "")
                if comp_buyer:
                    comp_notif = build_safe_notification(
                        user_id=comp_buyer,
                        notif_type="BID_NOT_SELECTED",
                        title="Batch Allocation Closed",
                        body="Another offer was selected for this produce batch.",
                        is_demo=is_demo,
                        demo_owner_uid=demo_owner_uid,
                        now=current_time,
                    )
                    txn.set(
                        db.collection("notifications").document(comp_notif["notification_id"]),
                        comp_notif,
                    )

        if route_ref is not None:
            txn.update(
                route_ref,
                {"status": "CLAIMED", "claimed_batch_id": batch_id, "updated_at": current_time},
            )

        if buyer_id:
            win_notif = build_safe_notification(
                user_id=buyer_id,
                notif_type="BID_ACCEPTED",
                title="Offer Accepted",
                body=f"Your bid was accepted for batch {batch_id}. Check Deals for pickup instructions.",
                is_demo=is_demo,
                demo_owner_uid=demo_owner_uid,
                now=current_time,
            )
            txn.set(db.collection("notifications").document(win_notif["notification_id"]), win_notif)

        _write_audit_log(
            txn,
            db,
            actor_uid=caller_uid,
            action="CREATE_DEAL",
            target_path=f"deals_and_reviews/{deal_id}",
            before=None,
            after={
                "batch_id": batch_id,
                "bid_id": bid_id,
                "bid_revision_locked": bid_rev,
                "route_id": eff_route_id,
                "status": "MATCHED",
            },
            now=current_time,
        )

        return {
            "deal_id": deal_id,
            "batch_id": batch_id,
            "bid_id": bid_id,
            "bid_revision_locked": bid_rev,
            "route_id": eff_route_id,
            "delivery_term": delivery_term,
            "trips_required": breakdown.trips_required,
            "status": "MATCHED",
            "agreed_price_per_qtl": offered_price,
            "agreed_net_realization_estimate": breakdown.net_realization,
            "message": "Deal booked atomically and isolated custody PINs issued.",
        }

    return run_in_transaction(db, _txn)


def verify_deal_pin_atomic(
    db: Any,
    deal_id: str,
    decoded_token: dict[str, Any],
    stage: str,
    pin: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Spec v3.0 §4 POST /deals/{deal_id}/verify-pin:
      - Reads hashes/attempt counters from deals_and_reviews/{deal_id}/secrets/verifier
      - Enforces otp_expires_at > now and max 5 failed attempts (lockout + DISPUTED on breach)
      - FOR_MANDI: transporter verifies 'farmgate' -> PICKUP_VERIFIED, then 'scale' -> FULFILLED
      - EX_FARM:   buyer verifies 'farmgate' -> FULFILLED
    """
    caller_uid = str(decoded_token["uid"])
    is_anon = is_anonymous_token(decoded_token)
    current_time = now or utc_now()
    deal_ref = db.collection("deals_and_reviews").document(deal_id)
    verifier_ref = deal_ref.collection("secrets").document("verifier")

    def _txn(txn: Any) -> dict[str, Any]:
        deal_snap = deal_ref.get(transaction=txn)
        if not deal_snap.exists:
            raise HTTPException(status_code=404, detail=f"Deal '{deal_id}' not found.")
        deal = dict(deal_snap.to_dict() or {})

        is_demo = bool(deal.get("is_demo", False))
        enforce_demo_access(decoded_token, is_demo, deal.get("demo_owner_uid"))

        deal_status = str(deal.get("status") or "")
        if deal_status in ("CANCELLED", "EXPIRED"):
            raise HTTPException(status_code=409, detail=f"Cannot verify PIN for deal in status '{deal_status}'.")
        if deal_status == "DISPUTED":
            raise HTTPException(status_code=429, detail="Deal is locked in DISPUTED status after PIN failures.")

        verifier_snap = verifier_ref.get(transaction=txn)
        verifier_data = dict(verifier_snap.to_dict() or {}) if verifier_snap.exists else {}
        legacy_pins = dict(deal.get("verification_pins") or {})
        ver_status = dict(deal.get("verification_status") or legacy_pins)

        if verifier_snap.exists:
            otp_exp = to_utc_datetime(verifier_data.get("otp_expires_at"))
            if otp_exp is not None and current_time > otp_exp:
                raise HTTPException(status_code=410, detail="Deal OTP PINs have expired.")
            locked_until = to_utc_datetime(verifier_data.get("locked_until"))
            if locked_until is not None and locked_until > current_time:
                raise HTTPException(
                    status_code=429,
                    detail="PIN verification temporarily locked due to failed attempts.",
                )

        delivery_term = str(deal.get("delivery_term") or "EX_FARM")
        batch_id = str(deal.get("batch_id") or "")
        batch_ref = db.collection("inventory_batches").document(batch_id)

        if delivery_term == "EX_FARM":
            if stage != "farmgate":
                raise HTTPException(status_code=400, detail="EX_FARM deals complete at stage='farmgate'.")
            if caller_uid != deal.get("buyer_id") and not (is_anon and is_demo):
                raise HTTPException(
                    status_code=403,
                    detail="Only the assigned buyer may verify EX_FARM farmgate pickup PIN.",
                )
            if ver_status.get("farmgate_verified"):
                raise HTTPException(status_code=409, detail="Farmgate PIN already verified.")
            expected_hash = verifier_data.get("farmgate_otp_hash") or legacy_pins.get("farmgate_otp_hash")
        else:
            if caller_uid != deal.get("transporter_id") and not (is_anon and is_demo):
                raise HTTPException(
                    status_code=403,
                    detail="Only the assigned transporter may verify FOR_MANDI custody PINs.",
                )
            if stage == "farmgate":
                if ver_status.get("farmgate_verified"):
                    raise HTTPException(status_code=409, detail="Farmgate PIN already verified.")
                expected_hash = verifier_data.get("farmgate_otp_hash") or legacy_pins.get("farmgate_otp_hash")
            elif stage == "scale":
                if not ver_status.get("farmgate_verified"):
                    raise HTTPException(
                        status_code=400,
                        detail="Farmgate PIN must be verified before scale weighbridge verification.",
                    )
                if ver_status.get("scale_verified"):
                    raise HTTPException(status_code=409, detail="Scale PIN already verified.")
                expected_hash = verifier_data.get("scale_otp_hash") or legacy_pins.get("scale_otp_hash")
            else:
                raise HTTPException(status_code=400, detail=f"Unsupported PIN stage '{stage}'.")

        if not verify_otp_pin(pin, expected_hash):
            attempt_key = "farmgate_attempts" if stage == "farmgate" else "scale_attempts"
            attempts = int(verifier_data.get(attempt_key) or 0) + 1
            if verifier_snap.exists:
                updates: dict[str, Any] = {attempt_key: attempts}
                if attempts >= MAX_PIN_ATTEMPTS:
                    updates["locked_until"] = current_time + timedelta(minutes=PIN_LOCKOUT_MINUTES)
                    txn.update(deal_ref, {"status": "DISPUTED", "updated_at": current_time})
                    _write_audit_log(
                        txn,
                        db,
                        actor_uid=caller_uid,
                        action="PIN_LOCKOUT_DISPUTED",
                        target_path=f"deals_and_reviews/{deal_id}",
                        before={"status": deal_status},
                        after={"status": "DISPUTED", attempt_key: attempts},
                        now=current_time,
                    )
                txn.update(verifier_ref, updates)
            if attempts >= MAX_PIN_ATTEMPTS:
                return {
                    "_error_status": 429,
                    "_error_detail": f"Max PIN attempts ({MAX_PIN_ATTEMPTS}) exceeded; deal escalated to DISPUTED.",
                }
            return {
                "_error_status": 400,
                "_error_detail": f"Invalid {stage} PIN.",
            }

        # Valid PIN path
        if delivery_term == "EX_FARM":
            ver_status["farmgate_verified"] = True
            ver_status["scale_verified"] = True
            ver_status["farmgate_verified_at"] = current_time
            ver_status["scale_verified_at"] = current_time
            new_status = "FULFILLED"
            deal_updates: dict[str, Any] = {"status": new_status, "updated_at": current_time}
            if deal.get("verification_status") is not None or verifier_snap.exists:
                deal_updates["verification_status"] = ver_status
            else:
                deal_updates["verification_pins"] = ver_status
            txn.update(deal_ref, deal_updates)
            txn.update(batch_ref, {"status": "FULFILLED", "updated_at": current_time})
            _write_audit_log(
                txn,
                db,
                actor_uid=caller_uid,
                action="VERIFY_PIN_EX_FARM",
                target_path=f"deals_and_reviews/{deal_id}",
                before={"status": deal_status},
                after={"status": new_status},
                now=current_time,
            )
            return {
                "deal_id": deal_id,
                "batch_id": batch_id,
                "stage": stage,
                "status": new_status,
                "farmgate_verified": True,
                "scale_verified": True,
                "message": "EX_FARM farmgate custody verified; deal fulfilled.",
            }

        if stage == "farmgate":
            ver_status["farmgate_verified"] = True
            ver_status["farmgate_verified_at"] = current_time
            new_status = "PICKUP_VERIFIED"
            deal_updates = {"status": new_status, "updated_at": current_time}
            if deal.get("verification_status") is not None or verifier_snap.exists:
                deal_updates["verification_status"] = ver_status
            else:
                deal_updates["verification_pins"] = ver_status
            txn.update(deal_ref, deal_updates)
            _write_audit_log(
                txn,
                db,
                actor_uid=caller_uid,
                action="VERIFY_PIN_FARMGATE",
                target_path=f"deals_and_reviews/{deal_id}",
                before={"status": deal_status},
                after={"status": new_status},
                now=current_time,
            )
            return {
                "deal_id": deal_id,
                "batch_id": batch_id,
                "stage": stage,
                "status": new_status,
                "farmgate_verified": True,
                "scale_verified": bool(ver_status.get("scale_verified", False)),
                "message": "Farmgate pickup PIN verified; transit underway.",
            }

        ver_status["scale_verified"] = True
        ver_status["scale_verified_at"] = current_time
        new_status = "FULFILLED"
        deal_updates = {"status": new_status, "updated_at": current_time}
        if deal.get("verification_status") is not None or verifier_snap.exists:
            deal_updates["verification_status"] = ver_status
        else:
            deal_updates["verification_pins"] = ver_status
        txn.update(deal_ref, deal_updates)
        txn.update(batch_ref, {"status": "FULFILLED", "updated_at": current_time})
        _write_audit_log(
            txn,
            db,
            actor_uid=caller_uid,
            action="VERIFY_PIN_SCALE",
            target_path=f"deals_and_reviews/{deal_id}",
            before={"status": deal_status},
            after={"status": new_status},
            now=current_time,
        )
        return {
            "deal_id": deal_id,
            "batch_id": batch_id,
            "stage": stage,
            "status": new_status,
            "farmgate_verified": True,
            "scale_verified": True,
            "message": "Weighbridge scale PIN verified; deal fulfilled.",
        }

    result = run_in_transaction(db, _txn)
    if "_error_status" in result:
        raise HTTPException(
            status_code=int(result["_error_status"]),
            detail=str(result["_error_detail"]),
        )
    return result


def confirm_deal_payment_atomic(
    db: Any,
    deal_id: str,
    decoded_token: dict[str, Any],
    payment_status: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Spec v3.0 Decision 3 POST /deals/{deal_id}/confirm-payment:
      - Farmer-only (or active matching demo session) on FULFILLED deals
      - FARMER_CONFIRMED_RECEIVED: marks payment confirmed
      - DISPUTED: sets deal.payment_status='DISPUTED' and deal.status='DISPUTED' + audit_log,
        WITHOUT incrementing payment_defaults_count immediately.
    """
    caller_uid = str(decoded_token["uid"])
    is_anon = is_anonymous_token(decoded_token)
    current_time = now or utc_now()
    deal_ref = db.collection("deals_and_reviews").document(deal_id)

    def _txn(txn: Any) -> dict[str, Any]:
        snap = deal_ref.get(transaction=txn)
        if not snap.exists:
            raise HTTPException(status_code=404, detail=f"Deal '{deal_id}' not found.")
        deal = dict(snap.to_dict() or {})

        is_demo = bool(deal.get("is_demo", False))
        enforce_demo_access(decoded_token, is_demo, deal.get("demo_owner_uid"))

        farmer_id = str(deal.get("farmer_id") or "")
        if caller_uid != farmer_id and not (is_anon and is_demo):
            raise HTTPException(
                status_code=403,
                detail="Only the owning farmer may confirm or dispute settlement payment.",
            )

        deal_status = str(deal.get("status") or "")
        if deal_status != "FULFILLED":
            raise HTTPException(
                status_code=409,
                detail=f"Payment confirmation requires FULFILLED deal status (current: {deal_status}).",
            )

        updates: dict[str, Any] = {
            "payment_status": payment_status,
            "updated_at": current_time,
        }
        new_deal_status = deal_status
        if payment_status == "FARMER_CONFIRMED_RECEIVED":
            updates["payment_confirmed_at"] = current_time
        elif payment_status == "DISPUTED":
            new_deal_status = "DISPUTED"
            updates["status"] = "DISPUTED"

        txn.update(deal_ref, updates)
        _write_audit_log(
            txn,
            db,
            actor_uid=caller_uid,
            action="CONFIRM_PAYMENT",
            target_path=f"deals_and_reviews/{deal_id}",
            before={"status": deal_status, "payment_status": deal.get("payment_status")},
            after={"status": new_deal_status, "payment_status": payment_status},
            now=current_time,
        )
        return {
            "deal_id": deal_id,
            "status": new_deal_status,
            "payment_status": payment_status,
            "message": f"Deal payment status updated to {payment_status}.",
        }

    return run_in_transaction(db, _txn)


def cancel_deal_atomic(
    db: Any,
    deal_id: str,
    decoded_token: dict[str, Any],
    reason: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Spec v3.0 §4 POST /deals/{deal_id}/cancel:
      - Allowed before FULFILLED (MATCHED or PICKUP_VERIFIED) by farmer or buyer party
      - Marks deal CANCELLED, restores batch -> LISTED_ACTIVE and route -> AVAILABLE
      - Appends audit_log entry
    """
    caller_uid = str(decoded_token["uid"])
    is_anon = is_anonymous_token(decoded_token)
    current_time = now or utc_now()
    deal_ref = db.collection("deals_and_reviews").document(deal_id)

    def _txn(txn: Any) -> dict[str, Any]:
        snap = deal_ref.get(transaction=txn)
        if not snap.exists:
            raise HTTPException(status_code=404, detail=f"Deal '{deal_id}' not found.")
        deal = dict(snap.to_dict() or {})

        is_demo = bool(deal.get("is_demo", False))
        enforce_demo_access(decoded_token, is_demo, deal.get("demo_owner_uid"))

        farmer_id = str(deal.get("farmer_id") or "")
        buyer_id = str(deal.get("buyer_id") or "")
        if caller_uid not in (farmer_id, buyer_id) and not (is_anon and is_demo):
            raise HTTPException(
                status_code=403,
                detail="Only the farmer or buyer on this deal can cancel it.",
            )

        deal_status = str(deal.get("status") or "")
        if deal_status not in ("MATCHED", "PICKUP_VERIFIED"):
            raise HTTPException(
                status_code=409,
                detail=f"Cannot cancel deal in status '{deal_status}'.",
            )

        batch_id = str(deal.get("batch_id") or "")
        route_id = deal.get("route_id")
        batch_ref = db.collection("inventory_batches").document(batch_id) if batch_id else None
        route_ref = db.collection("transporter_routes").document(route_id) if route_id else None

        batch_snap = batch_ref.get(transaction=txn) if batch_ref is not None else None
        route_snap = route_ref.get(transaction=txn) if route_ref is not None else None

        txn.update(
            deal_ref,
            {"status": "CANCELLED", "cancellation_reason": reason[:200], "updated_at": current_time},
        )
        if batch_ref is not None and batch_snap is not None and batch_snap.exists:
            txn.update(batch_ref, {"status": "LISTED_ACTIVE", "updated_at": current_time})
        if route_ref is not None and route_snap is not None and route_snap.exists:
            txn.update(
                route_ref,
                {"status": "AVAILABLE", "claimed_batch_id": None, "updated_at": current_time},
            )

        _write_audit_log(
            txn,
            db,
            actor_uid=caller_uid,
            action="CANCEL_DEAL",
            target_path=f"deals_and_reviews/{deal_id}",
            before={"status": deal_status},
            after={"status": "CANCELLED", "reason": reason[:200]},
            now=current_time,
        )
        return {
            "deal_id": deal_id,
            "batch_id": batch_id,
            "route_id": route_id,
            "status": "CANCELLED",
            "message": "Deal cancelled; batch and route restored to active marketplace.",
        }

    return run_in_transaction(db, _txn)


def submit_deal_review_atomic(
    db: Any,
    deal_id: str,
    decoded_token: dict[str, Any],
    target_role: str,
    rating: float,
    reviewer_role: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Spec v3.0 Decision 3 POST /deals/{deal_id}/review:
      - Rejects (403) unless deal.status == FULFILLED and both custody gates verified
      - Supports farmer_to_buyer, buyer_to_farmer, farmer_to_transporter, and buyer_to_transporter (FOR_MANDI only)
      - Recomputes Bayesian trust_score (C=3.5, m=3) & promotes PROVISIONAL -> VERIFIED at deals >= 3
    """
    caller_uid = str(decoded_token["uid"])
    is_anon = is_anonymous_token(decoded_token)
    current_time = now or utc_now()
    deal_ref = db.collection("deals_and_reviews").document(deal_id)

    def _txn(txn: Any) -> dict[str, Any]:
        deal_snap = deal_ref.get(transaction=txn)
        if not deal_snap.exists:
            raise HTTPException(status_code=404, detail=f"Deal '{deal_id}' not found.")
        deal = dict(deal_snap.to_dict() or {})

        is_demo = bool(deal.get("is_demo", False))
        enforce_demo_access(decoded_token, is_demo, deal.get("demo_owner_uid"))

        ver_status = deal.get("verification_status") or deal.get("verification_pins") or {}
        if (
            deal.get("status") != "FULFILLED"
            or not ver_status.get("farmgate_verified")
            or not ver_status.get("scale_verified")
        ):
            raise HTTPException(
                status_code=403,
                detail="Reviews are allowed only after deal status reaches FULFILLED.",
            )

        farmer_id = str(deal.get("farmer_id") or "")
        buyer_id = str(deal.get("buyer_id") or "")
        transporter_id = deal.get("transporter_id")
        delivery_term = str(deal.get("delivery_term") or "EX_FARM")
        ratings = dict(deal.get("ratings") or {})

        demo_bypass = is_anon and is_demo
        if target_role == "buyer" and (caller_uid == farmer_id or (demo_bypass and reviewer_role in (None, "farmer"))):
            slot = "farmer_to_buyer"
            target_uid = buyer_id
        elif target_role == "farmer" and (caller_uid == buyer_id or (demo_bypass and reviewer_role in (None, "buyer"))):
            slot = "buyer_to_farmer"
            target_uid = farmer_id
        elif target_role == "transporter":
            if delivery_term == "EX_FARM" or not transporter_id:
                raise HTTPException(status_code=400, detail="EX_FARM deals have no transporter to rate.")
            target_uid = str(transporter_id)
            if caller_uid == farmer_id:
                slot = "farmer_to_transporter"
            elif caller_uid == buyer_id:
                slot = "buyer_to_transporter"
            elif demo_bypass:
                if reviewer_role == "buyer":
                    slot = "buyer_to_transporter"
                elif reviewer_role == "farmer":
                    slot = "farmer_to_transporter"
                elif ratings.get("farmer_to_transporter") is None:
                    slot = "farmer_to_transporter"
                else:
                    slot = "buyer_to_transporter"
            else:
                raise HTTPException(status_code=403, detail="Caller is not authorized for this review target.")
        else:
            raise HTTPException(status_code=403, detail="Caller is not authorized for this review target.")

        if ratings.get(slot) is not None:
            raise HTTPException(status_code=409, detail=f"Review already submitted for '{slot}'.")

        target_ref = db.collection("users").document(target_uid)
        target_snap = target_ref.get(transaction=txn)
        if not target_snap.exists:
            raise HTTPException(status_code=404, detail=f"Target user '{target_uid}' not found.")
        user_data = dict(target_snap.to_dict() or {})

        new_sum = round(float(user_data.get("rating_sum") or 0.0) + float(rating), 2)
        new_count = int(user_data.get("rating_count") or 0) + 1
        prev_deals = int(user_data.get("completed_deals_count") or 0)
        new_deals = prev_deals + 1
        new_trust = compute_bayesian_trust_score(new_sum, new_count)
        prev_status = str(user_data.get("user_status") or "PROVISIONAL")
        new_status = "VERIFIED" if new_deals >= 3 else prev_status

        ratings[slot] = float(rating)
        txn.update(deal_ref, {"ratings": ratings, "updated_at": current_time})
        txn.update(
            target_ref,
            {
                "rating_sum": new_sum,
                "rating_count": new_count,
                "completed_deals_count": new_deals,
                "trust_score": new_trust,
                "user_status": new_status,
                "updated_at": current_time,
            },
        )
        _write_audit_log(
            txn,
            db,
            actor_uid=caller_uid,
            action="SUBMIT_REVIEW",
            target_path=f"deals_and_reviews/{deal_id}",
            before={"slot": slot, "prev_trust": user_data.get("trust_score")},
            after={"slot": slot, "rating": float(rating), "new_trust": new_trust},
            now=current_time,
        )

        return {
            "deal_id": deal_id,
            "target_uid": target_uid,
            "target_role": target_role,
            "rating": float(rating),
            "new_trust_score": new_trust,
            "new_user_status": new_status,
            "completed_deals_count": new_deals,
            "rating_sum": new_sum,
            "rating_count": new_count,
            "message": "Review recorded and Bayesian trust score updated.",
        }

    return run_in_transaction(db, _txn)


def issue_telegram_link_token(
    db: Any,
    uid: str,
    bot_username: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Generate 10-minute single-use Telegram deep-link token in server-only telegram_links/{hash}."""
    current_time = now or utc_now()
    expires_at = current_time + timedelta(seconds=TELEGRAM_TOKEN_TTL_SECONDS)
    raw_token, token_hash = generate_telegram_token()

    db.collection("telegram_links").document(token_hash).set(
        {
            "uid": uid,
            "used": False,
            "created_at": current_time,
            "expires_at": expires_at,
        }
    )

    clean_bot = bot_username.lstrip("@")
    return {
        "deep_link": f"https://t.me/{clean_bot}?start={raw_token}",
        "expires_in_seconds": TELEGRAM_TOKEN_TTL_SECONDS,
        "expires_at": expires_at.isoformat(),
    }


def complete_telegram_link_atomic(
    db: Any,
    raw_token: str,
    telegram_chat_id: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Spec v3.0 §3.1 & §3.6:
      Verify & consume single-use token from telegram_links/{token_hash} and bind
      telegram_identities/{telegram_user_id} -> { uid, linked_at }.
      Never writes telegram_chat_id onto users/{uid}/private/profile.
    """
    current_time = now or utc_now()
    token_hash = hash_telegram_token(raw_token)
    token_ref = db.collection("telegram_links").document(token_hash)
    tg_id = str(telegram_chat_id).strip()
    identity_ref = db.collection("telegram_identities").document(tg_id)

    def _txn(txn: Any) -> dict[str, Any]:
        snap = token_ref.get(transaction=txn)
        if not snap.exists:
            raise HTTPException(status_code=404, detail="Invalid Telegram link token.")

        t_data = dict(snap.to_dict() or {})
        if t_data.get("used"):
            raise HTTPException(status_code=409, detail="Telegram link token has already been used.")

        expires_at = to_utc_datetime(t_data.get("expires_at"))
        if expires_at is not None and current_time > expires_at:
            raise HTTPException(status_code=410, detail="Telegram link token has expired.")

        uid = str(t_data.get("uid") or "")
        if not uid:
            raise HTTPException(status_code=400, detail="Malformed link token.")

        txn.update(token_ref, {"used": True, "used_at": current_time})
        txn.set(
            identity_ref,
            {
                "uid": uid,
                "telegram_chat_id": tg_id,
                "linked_at": current_time,
                "updated_at": current_time,
            },
        )
        _write_audit_log(
            txn,
            db,
            actor_uid=uid,
            action="LINK_TELEGRAM",
            target_path=f"telegram_identities/{tg_id}",
            before=None,
            after={"uid": uid},
            now=current_time,
        )

        return {
            "uid": uid,
            "telegram_chat_id": tg_id,
            "linked_at": current_time.isoformat(),
            "message": "Telegram identity bound to server-only telegram_identities.",
        }

    return run_in_transaction(db, _txn)
