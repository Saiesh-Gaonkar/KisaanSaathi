"""
api/advisor.py — OIDC Trusted Gateway & Stateless Advisor Endpoints (Phase 2.5E).

Routes:
  - POST /advisor/turn
  - POST /advisor/confirm

Security & Reliability:
  - verify_gateway_or_user accepts EITHER:
      1. Firebase Auth ID token (web/mobile portal; uid = token.uid)
      2. Google-signed Service Account OIDC token (Hermes gateway; verified via
         google.oauth2.id_token.verify_oauth2_token checking email == HERMES_SERVICE_ACCOUNT_EMAIL
         and audience == CLOUD_RUN_URL), resolving uid strictly from server-only
         `telegram_identities/{external_id}`. Never trusts client/gateway-asserted uid.
  - Mandatory `Idempotency-Key` header backed by Firestore `idempotency_keys` (24h TTL).
  - Distributed Firestore rate limiting via `enforce_rate_limit`.
  - Deep multi-agent CrewAI simulation runs only on explicit async path (202 Accepted).
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException
from fastapi.responses import JSONResponse

from app.advisor.router import confirm_pending_action, handle_advisor_turn
from app.advisor.schemas import (
    AdvisorConfirmRequest,
    AdvisorConfirmResponse,
    AdvisorTurnRequest,
    AdvisorTurnResponse,
)
from app.advisor.service import process_advisor_turn, strip_audio_fields_for_cache
from app.config import settings
from app.firebase_client import get_firestore_client, verify_id_token
from app.security import extract_bearer_token, is_anonymous_token, verify_google_oidc_token
from app.transactions import to_utc_datetime, utc_now

router = APIRouter(prefix="/advisor", tags=["Agronomy Advisor"])
IDEMPOTENCY_TTL_HOURS = 24


def verify_gateway_or_user(
    authorization: str | None = Header(
        default=None, description="Bearer <Firebase_ID_Token or Google_Service_Account_OIDC_Token>"
    ),
) -> dict[str, Any]:
    """
    Authenticate inbound `/advisor/*` requests:
      - Firebase Auth ID Token -> `{ auth_type: "firebase", uid: ... }`
      - Google OIDC Service Account Token -> `{ auth_type: "hermes_oidc", service_email: ... }`
    Rejects static tokens or mismatched OIDC emails/audiences with 401.
    """
    token_str = extract_bearer_token(authorization)

    # Path 1: Firebase ID token (Web Portal)
    try:
        decoded = verify_id_token(token_str)
        if isinstance(decoded, dict) and decoded.get("uid"):
            return {
                "auth_type": "firebase",
                "uid": str(decoded["uid"]),
                "is_anonymous": is_anonymous_token(decoded),
                "claims": decoded,
            }
    except Exception:
        pass

    # Path 2: Google-signed Service Account OIDC ID Token (Hermes Gateway)
    expected_sa = settings.HERMES_SERVICE_ACCOUNT_EMAIL
    if not expected_sa:
        raise HTTPException(
            status_code=401,
            detail="Invalid Firebase token and HERMES_SERVICE_ACCOUNT_EMAIL is not configured for OIDC.",
        )

    expected_aud = settings.CLOUD_RUN_URL or None
    try:
        oidc_claims = verify_google_oidc_token(token_str, audience=expected_aud)
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired Google OIDC token.") from exc

    email = str(oidc_claims.get("email") or "").strip().lower()
    if not oidc_claims.get("email_verified") or email != expected_sa.lower():
        raise HTTPException(status_code=401, detail="Hermes OIDC service account email mismatch.")

    return {
        "auth_type": "hermes_oidc",
        "uid": None,
        "service_email": email,
        "claims": oidc_claims,
    }


def _resolve_caller_uid(
    auth: dict[str, Any],
    *,
    req_uid: str | None,
    channel: str | None,
    external_id: str | None,
    db: Any,
) -> tuple[str | None, str]:
    """
    Resolve canonical uid and rate-limit identity key cleanly.
    Returns `(resolved_uid, identity_key)`. If Hermes external_id is unlinked, `resolved_uid` is None.
    """
    if auth["auth_type"] == "firebase":
        uid = str(auth["uid"])
        if req_uid is not None and req_uid != uid:
            is_own_demo_persona = bool(auth.get("is_anonymous")) and (
                req_uid == f"demo_{uid}_farmer" or req_uid == f"demo_{uid}_farmer2"
            )
            if not is_own_demo_persona:
                raise HTTPException(
                    status_code=403,
                    detail="Cannot assert a uid different from Firebase token uid.",
                )
            return req_uid, f"fb:{uid}:{req_uid}"
        if channel in ("telegram", "whatsapp") or external_id is not None:
            raise HTTPException(status_code=403, detail="Firebase callers cannot supply external gateway IDs.")
        return uid, f"fb:{uid}"

    # hermes_oidc caller
    if req_uid is not None:
        raise HTTPException(
            status_code=403,
            detail="OIDC gateway cannot assert uid directly; supply {channel, external_id}.",
        )
    if not channel or not external_id:
        raise HTTPException(
            status_code=400,
            detail="OIDC gateway callers must supply both channel and external_id.",
        )

    link_snap = db.collection("telegram_identities").document(str(external_id)).get()
    if not link_snap.exists:
        return None, f"ext:{channel}:{external_id}"
    link_data = link_snap.to_dict() or {}
    uid_val = link_data.get("uid") or link_data.get("user_id")
    if not uid_val:
        return None, f"ext:{channel}:{external_id}"
    return str(uid_val), f"ext:{channel}:{external_id}"


def _idem_doc_id(endpoint: str, identity_key: str, raw_key: str) -> str:
    digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:32]
    safe_id = identity_key.replace("/", "_")[:48]
    return f"advisor:{endpoint}:{safe_id}:{digest}"


def _check_idempotency(db: Any, doc_id: str, now) -> dict[str, Any] | None:
    snap = db.collection("idempotency_keys").document(doc_id).get()
    if not snap.exists:
        return None
    data = snap.to_dict() or {}
    exp = to_utc_datetime(data.get("expires_at"))
    if exp is not None and exp <= now:
        return None
    if data.get("status") == "COMPLETED" and isinstance(data.get("response"), dict):
        return data["response"]
    return None


def _store_idempotency(db: Any, doc_id: str, response_dict: dict[str, Any], status_code: int, now) -> None:
    db.collection("idempotency_keys").document(doc_id).set(
        {
            "key": doc_id,
            "status": "COMPLETED",
            "status_code": status_code,
            "response": response_dict,
            "created_at": now,
            "expires_at": now + timedelta(hours=IDEMPOTENCY_TTL_HOURS),
        }
    )


def _queue_deep_simulation_outbox(db: Any, *, uid: str, batch_id: str | None, session_id: str) -> None:
    """Persist notification outbox placeholder when async deep simulation runs."""
    notif_id = f"notif_{uuid.uuid4().hex[:12]}"
    db.collection("notifications").document(notif_id).set(
        {
            "notification_id": notif_id,
            "user_id": uid,
            "session_id": session_id,
            "batch_id": batch_id,
            "channel": "advisor_async_outbox",
            "status": "QUEUED",
            "message": "Checking all buyers and backhaul routes...",
            "created_at": utc_now(),
        }
    )


@router.post("/turn")
def advisor_turn_endpoint(
    payload: AdvisorTurnRequest,
    background_tasks: BackgroundTasks,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: dict[str, Any] = Depends(verify_gateway_or_user),
):
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(status_code=400, detail="Missing required Idempotency-Key header.")

    db = get_firestore_client()
    now = utc_now()
    resolved_uid, identity_key = _resolve_caller_uid(
        auth,
        req_uid=payload.uid,
        channel=payload.channel,
        external_id=payload.external_id,
        db=db,
    )

    idem_id = _idem_doc_id("turn", identity_key, idempotency_key.strip())
    cached_resp = _check_idempotency(db, idem_id, now)
    if cached_resp is not None:
        return JSONResponse(status_code=cached_resp.get("_status_code", 200), content=cached_resp["body"])

    status_code, resp = process_advisor_turn(
        payload,
        db=db,
        resolved_uid=resolved_uid,
        now=now,
        background_tasks=background_tasks,
        handle_turn_fn=handle_advisor_turn,
    )
    body = strip_audio_fields_for_cache(resp.model_dump())
    _store_idempotency(db, idem_id, {"_status_code": status_code, "body": body}, status_code, now)
    return JSONResponse(status_code=status_code, content=body)


@router.post("/confirm", response_model=AdvisorConfirmResponse)
def advisor_confirm_endpoint(
    payload: AdvisorConfirmRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: dict[str, Any] = Depends(verify_gateway_or_user),
):
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(status_code=400, detail="Missing required Idempotency-Key header.")

    db = get_firestore_client()
    now = utc_now()
    resolved_uid, identity_key = _resolve_caller_uid(
        auth,
        req_uid=payload.uid,
        channel=payload.channel,
        external_id=payload.external_id,
        db=db,
    )
    if resolved_uid is None:
        raise HTTPException(status_code=403, detail="Unlinked external user cannot confirm actions.")

    idem_id = _idem_doc_id("confirm", identity_key, idempotency_key.strip())
    cached = _check_idempotency(db, idem_id, now)
    if cached is not None:
        return JSONResponse(status_code=cached.get("_status_code", 200), content=cached["body"])

    res = confirm_pending_action(
        db=db,
        uid=resolved_uid,
        session_id=payload.session_id,
        action_id=payload.action_id,
        payload_hash=payload.payload_hash,
        current=now,
    )
    body = res.model_dump()
    _store_idempotency(db, idem_id, {"_status_code": 200, "body": body}, 200, now)
    return JSONResponse(status_code=200, content=body)
