"""
advisor/service.py — Shared Single-Process Advisor Turn Service Layer (Phase 3A).

Called directly by BOTH `POST /advisor/turn` and `POST /advisor/voice-turn`
(zero self-HTTP calls). Also handles server-only `advisor_sessions/{sid}/turns/{tid}`
persistence (24h TTL) for turn-bound TTS and strips `audio_base64` before
writing idempotency records.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from app.advisor.llm_explainer import make_llm_explanation_callback
from app.advisor.router import handle_advisor_turn
from app.advisor.schemas import AdvisorTurnRequest, AdvisorTurnResponse, CardSummary
from app.advisor.sms_formatter import format_sms_preview
from app.config import settings
from app.rate_limit import enforce_rate_limit
from app.transactions import utc_now

TURN_TTL_HOURS = 24


def persist_turn_record(
    db: Any,
    *,
    session_id: str,
    turn_id: str,
    uid: str,
    spoken_text: str,
    language: str,
    intent: str,
    grounding_passed: bool,
    now: datetime,
) -> None:
    """Persist completed turn under `advisor_sessions/{sid}/turns/{tid}` (24h TTL)."""
    if not session_id or not turn_id:
        return
    turn_ref = (
        db.collection("advisor_sessions")
        .document(session_id)
        .collection("turns")
        .document(turn_id)
    )
    turn_ref.set(
        {
            "turn_id": turn_id,
            "session_id": session_id,
            "uid": uid,
            "spoken_text": spoken_text,
            "language": language,
            "intent": intent,
            "grounding_passed": grounding_passed,
            "created_at": now,
            "expires_at": now + timedelta(hours=TURN_TTL_HOURS),
        }
    )


def strip_audio_fields_for_cache(body: dict[str, Any]) -> dict[str, Any]:
    """Never store base64 audio blobs inside `idempotency_keys` Firestore documents."""
    cleaned = dict(body)
    cleaned.pop("audio_base64", None)
    cleaned.pop("audio_mime_type", None)
    cleaned["include_audio"] = False
    cleaned["audio_base64"] = None
    cleaned["audio_mime_type"] = None
    return cleaned


def _queue_deep_simulation_outbox(
    db: Any,
    *,
    uid: str,
    batch_id: str | None,
    session_id: str,
) -> None:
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


def process_advisor_turn(
    payload: AdvisorTurnRequest,
    *,
    db: Any,
    resolved_uid: str | None,
    now: datetime | None = None,
    background_tasks: Any | None = None,
    llm_explanation_fn: Any | None = None,
    enforce_turn_rate_limit: bool = True,
    handle_turn_fn: Any | None = None,
) -> tuple[int, AdvisorTurnResponse]:
    """
    Shared deterministic + lightweight advisor turn execution service.
    Called directly by `POST /advisor/turn` and `POST /advisor/voice-turn`.
    """
    current = now or utc_now()

    if resolved_uid is None:
        bot_name = settings.TELEGRAM_BOT_USERNAME
        msg = f"Your Telegram account is not linked yet. Please link via the portal or open https://t.me/{bot_name}?start=link"
        sms = format_sms_preview(msg, language="en", prefer_gsm7_for_english=True)
        resp = AdvisorTurnResponse(
            session_id=payload.session_id or f"sess_{uuid.uuid4().hex[:12]}",
            language=payload.language or "en",
            intent="UNKNOWN",
            confidence=1.0,
            action_sentence=msg,
            explanation_text="",
            spoken_text=msg,
            card_summary=CardSummary(
                title="Account Linking Required",
                fields={"deep_link": f"https://t.me/{bot_name}?start=link"},
            ),
            sms_preview=sms.text,
            sms_encoding=sms.encoding,
            sms_segments=sms.segments,
            warnings=["UNLINKED_EXTERNAL_IDENTITY"],
        )
        return 200, resp

    if enforce_turn_rate_limit:
        enforce_rate_limit(
            bucket_prefix="advisor_turn",
            subject_id=resolved_uid,
            limit=settings.ADVISOR_RATE_LIMIT_PER_MIN,
            window_seconds=60,
            db=db,
            now=current,
        )

    turn_id = f"turn_{uuid.uuid4().hex[:12]}"

    if payload.deep_simulation:
        sid = payload.session_id or f"sess_{uuid.uuid4().hex[:12]}"
        interim = "Checking all buyers and backhaul routes..."
        sms = format_sms_preview(
            interim,
            language=payload.language or "en",
            prefer_gsm7_for_english=True,
        )
        if background_tasks is not None:
            background_tasks.add_task(
                _queue_deep_simulation_outbox,
                db,
                uid=resolved_uid,
                batch_id=payload.batch_id,
                session_id=sid,
            )
        else:
            _queue_deep_simulation_outbox(
                db,
                uid=resolved_uid,
                batch_id=payload.batch_id,
                session_id=sid,
            )

        resp = AdvisorTurnResponse(
            session_id=sid,
            turn_id=turn_id,
            language=payload.language or "en",
            intent="SELL_OR_HOLD",
            confidence=0.95,
            action_sentence=interim,
            explanation_text="Results will arrive in your notifications once multi-agent optimization completes.",
            spoken_text=interim,
            card_summary=CardSummary(
                title="Deep Simulation Queued",
                fields={"batch_id": payload.batch_id, "async": True},
            ),
            sms_preview=sms.text,
            sms_encoding=sms.encoding,
            sms_segments=sms.segments,
        )
        persist_turn_record(
            db,
            session_id=sid,
            turn_id=turn_id,
            uid=resolved_uid,
            spoken_text=resp.spoken_text,
            language=resp.language,
            intent=resp.intent,
            grounding_passed=resp.grounding_passed,
            now=current,
        )
        return 202, resp

    llm_cb = (
        llm_explanation_fn
        if llm_explanation_fn is not None
        else (make_llm_explanation_callback() if settings.ADVISOR_USE_LLM_EXPLANATIONS else None)
    )
    runner = handle_turn_fn or handle_advisor_turn
    resp = runner(
        payload,
        db=db,
        resolved_uid=resolved_uid,
        now=current,
        llm_explanation_fn=llm_cb,
    )
    resp = resp.model_copy(update={"turn_id": turn_id})
    persist_turn_record(
        db,
        session_id=resp.session_id,
        turn_id=turn_id,
        uid=resolved_uid,
        spoken_text=resp.spoken_text,
        language=resp.language,
        intent=resp.intent,
        grounding_passed=resp.grounding_passed,
        now=current,
    )
    return 200, resp
