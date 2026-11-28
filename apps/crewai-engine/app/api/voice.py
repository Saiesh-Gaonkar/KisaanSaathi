"""
api/voice.py — Sub-Phase 3A Hardened Voice, Turn-Bound TTS, SHC & Server-Validated Plot Endpoints.

Routes:
  - POST /advisor/voice-turn   (multipart/form-data: App Check + UID/IP limits + kill switch + STT + shared service)
  - POST /advisor/tts          (application/json: strictly {session_id, turn_id} owned by caller; Chirp 3 HD)
  - POST /advisor/shc-upload   (multipart/form-data: magic bytes + EXIF GPS strip + extract_shc_photo PendingAction)
  - POST /plots                (server-maps soil_label->texture_class, area_acres, state_code, district_code, geohash)
  - PATCH /plots/{plot_id}     (server-recomputes derived agronomic/location fields cleanly)
  - POST /plots/{plot_id}/irrigation-events (server-authoritative atomic irrigation log + last_irrigated_at)
"""

from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.advisor.router import write_irrigation_event_atomic
from app.advisor.schemas import AdvisorTurnRequest, AdvisorTurnResponse, CardSummary
from app.advisor.service import (
    persist_turn_record,
    process_advisor_turn,
    strip_audio_fields_for_cache,
)
from app.advisor.sms_formatter import format_sms_preview
from app.advisor.stt_service import transcribe_audio
from app.advisor.tts_service import synthesize_spoken_text
from app.agronomy._helpers import load_crop_catalog
from app.api.advisor import (
    _check_idempotency,
    _idem_doc_id,
    _resolve_caller_uid,
    _store_idempotency,
    verify_gateway_or_user,
)
from app.firebase_client import get_firestore_client
from app.security import enforce_demo_access, is_anonymous_token
from app.security.voice_guards import (
    check_runtime_voice_budget,
    enforce_voice_rate_limits,
    inspect_and_strip_image_exif,
    inspect_audio_magic_bytes,
    record_runtime_voice_usage,
    require_voice_app_check,
)
from app.tools.routing_tools import encode_geohash
from app.tools.soil_tools import extract_shc_photo, get_district_soil
from app.tools.weather_tools import DISTRICT_DEFAULT_COORDS, _resolve_location
from app.transactions import to_utc_datetime, utc_now
from app.units import AmbiguousUnitError, area_to_acres

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/advisor", tags=["Voice & Multimodal Advisor"])
plots_router = APIRouter(prefix="/plots", tags=["Farmer Plots"])

_SUPPORTED_LANGS = frozenset({"en", "hi", "kn", "mr", "pa"})

_STATE_NAMES: dict[str, str] = {
    "KA": "Karnataka",
    "PB": "Punjab",
    "HR": "Haryana",
    "MH": "Maharashtra",
    "AP": "Andhra Pradesh",
    "TS": "Telangana",
    "TN": "Tamil Nadu",
    "KL": "Kerala",
    "GA": "Goa",
}

_SOIL_LABEL_MAP: dict[str, tuple[str, str]] = {
    "black_soil": ("black_cotton", "clay_loam"),
    "red_soil": ("red_loamy", "sandy_loam"),
    "alluvial": ("alluvial", "loam"),
    "sandy": ("red_loamy", "sandy"),
}


def _retry_prompt_for_low_audio(language: str) -> str:
    messages = {
        "en": "I could not hear that clearly. Please tap the mic and speak closer in a quiet spot.",
        "hi": "मुझे स्पष्ट सुनाई नहीं दिया। कृपया शांत जगह पर माइक के पास थोड़ा स्पष्ट बोलें।",
        "kn": "ನನಗೆ ಸ್ಪಷ್ಟವಾಗಿ ಕೇಳಿಸಲಿಲ್ಲ. ದಯವಿಟ್ಟು ಶಾಂತ ಸ್ಥಳದಲ್ಲಿ ಮೈಕ್ ಹತ್ತಿರ ಮತ್ತೆ ಮಾತನಾಡಿ.",
        "mr": "मला स्पष्ट ऐकू आले नाही. कृपया शांत ठिकाणी माइकजवळ पुन्हा बोला.",
        "pa": "ਮੈਨੂੰ ਸਾਫ਼ ਸੁਣਾਈ ਨਹੀਂ ਦਿੱਤਾ। ਕਿਰਪਾ ਕਰਕੇ ਸ਼ਾਂਤ ਥਾਂ 'ਤੇ ਮਾਈਕ ਦੇ ਨੇੜੇ ਦੁਬਾਰਾ ਬੋਲੋ।",
    }
    return messages.get(language, messages["en"])


# ---------------------------------------------------------------------------
# Strict Request / Response Schemas
# ---------------------------------------------------------------------------

class VoiceTtsRequest(BaseModel):
    """Strict `{session_id, turn_id}` binding — arbitrary text is forbidden (422)."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=128)
    turn_id: str = Field(min_length=1, max_length=128)
    uid: str | None = None
    channel: Literal["web", "telegram", "whatsapp"] | None = None
    external_id: str | None = None


class VoiceTtsResponse(BaseModel):
    session_id: str
    turn_id: str
    language: str
    audio_base64: str | None = None
    audio_mime_type: str | None = None
    tts_provider: str
    tts_status: Literal["ok", "text_only"]
    voice_name: str | None = None
    latency_ms: float
    warning: str | None = None


SoilLabel = Literal["black_soil", "red_soil", "alluvial", "sandy", "district_default"]
PlotAreaUnit = Literal["acre", "hectare", "bigha", "guntha", "killa"]
IrrigationType = Literal["drip", "sprinkler", "flood", "rainfed"]
EstablishmentMethod = Literal["transplanted", "dsr"]


class PlotCreateRequest(BaseModel):
    """Farmer-friendly plot creation payload (derived fields computed server-side)."""

    model_config = ConfigDict(extra="ignore")

    plot_name: str = Field(min_length=1, max_length=80)
    crop_id: str
    sowing_date: str
    soil_label: SoilLabel = "district_default"
    area_value: float = Field(gt=0, le=10000)
    input_unit: PlotAreaUnit = "acre"
    irrigation_type: IrrigationType = "drip"
    pump_discharge_lph: float | None = Field(default=None, gt=0, le=500000)
    establishment_method: EstablishmentMethod | None = None
    lat: float | None = Field(default=None, ge=6.5, le=37.5)
    lng: float | None = Field(default=None, ge=68.0, le=97.5)
    state_code: str | None = None
    district_code: str | None = None
    district: str | None = None
    village: str | None = None
    uid: str | None = None
    uid: str | None = None

    @field_validator("crop_id")
    @classmethod
    def _validate_crop(cls, val: str) -> str:
        norm = val.strip().lower()
        catalog = load_crop_catalog()
        if norm not in catalog:
            raise ValueError(f"Unsupported crop_id '{val}'.")
        return norm

    @field_validator("sowing_date")
    @classmethod
    def _validate_sowing_date(cls, val: str) -> str:
        cleaned = val.strip()[:10]
        date.fromisoformat(cleaned)
        return cleaned


class PlotUpdateRequest(BaseModel):
    """Farmer-friendly plot partial update (server recomputes derived fields)."""

    model_config = ConfigDict(extra="ignore")

    plot_name: str | None = Field(default=None, min_length=1, max_length=80)
    crop_id: str | None = None
    sowing_date: str | None = None
    soil_label: SoilLabel | None = None
    area_value: float | None = Field(default=None, gt=0, le=10000)
    input_unit: PlotAreaUnit | None = None
    irrigation_type: IrrigationType | None = None
    pump_discharge_lph: float | None = Field(default=None, gt=0, le=500000)
    establishment_method: EstablishmentMethod | None = None
    lat: float | None = Field(default=None, ge=6.5, le=37.5)
    lng: float | None = Field(default=None, ge=68.0, le=97.5)
    state_code: str | None = None
    district_code: str | None = None
    district: str | None = None
    village: str | None = None
    uid: str | None = None

    @field_validator("crop_id")
    @classmethod
    def _validate_crop(cls, val: str | None) -> str | None:
        if val is None:
            return None
        norm = val.strip().lower()
        catalog = load_crop_catalog()
        if norm not in catalog:
            raise ValueError(f"Unsupported crop_id '{val}'.")
        return norm

    @field_validator("sowing_date")
    @classmethod
    def _validate_sowing_date(cls, val: str | None) -> str | None:
        if val is None:
            return None
        cleaned = val.strip()[:10]
        date.fromisoformat(cleaned)
        return cleaned


class IrrigationEventCreateRequest(BaseModel):
    irrigated_at: str | None = None
    net_mm: float = Field(default=0.0, ge=0.0, le=500.0)
    gross_mm: float = Field(default=0.0, ge=0.0, le=500.0)
    total_liters: float = Field(default=0.0, ge=0.0)
    notes: str | None = Field(default=None, max_length=200)
    uid: str | None = None


# ---------------------------------------------------------------------------
# Plot Derivation Helpers (Server-Authoritative)
# ---------------------------------------------------------------------------

def _infer_nearest_district(lat: float, lng: float) -> tuple[str, str, str]:
    best_dc = "KA_DWD"
    best_st = "KA"
    best_name = "Dharwad"
    best_d2 = float("inf")
    for dc, (st, d_lat, d_lng, d_name) in DISTRICT_DEFAULT_COORDS.items():
        d2 = (lat - d_lat) ** 2 + (lng - d_lng) ** 2
        if d2 < best_d2:
            best_d2 = d2
            best_dc = dc
            best_st = st
            best_name = d_name
    return best_st, best_dc, best_name


def _build_server_plot_location(
    *,
    lat: float | None,
    lng: float | None,
    state_code: str | None,
    district_code: str | None,
    district: str | None,
    village: str | None,
) -> dict[str, Any]:
    eff_state = (state_code or "").strip().upper()
    eff_dc = (district_code or "").strip().upper()
    eff_dist = district

    if not eff_dc and lat is not None and lng is not None:
        inferred_st, inferred_dc, inferred_name = _infer_nearest_district(lat, lng)
        eff_state = eff_state or inferred_st
        eff_dc = inferred_dc
        eff_dist = eff_dist or inferred_name

    resolved_state, resolved_dc, resolved_name, resolved_lat, resolved_lng = _resolve_location(
        lat,
        lng,
        eff_state or "KA",
        eff_dc or None,
        eff_dist,
    )
    geohash = encode_geohash(resolved_lat, resolved_lng, precision=5)
    return {
        "state_code": resolved_state,
        "state": _STATE_NAMES.get(resolved_state, resolved_state),
        "district_code": resolved_dc,
        "district": resolved_name,
        "village": (village or resolved_name).strip() or resolved_name,
        "lat": round(float(resolved_lat), 6),
        "lng": round(float(resolved_lng), 6),
        "geohash": geohash,
        "source": "gps" if (lat is not None and lng is not None) else "manual",
    }


def _resolve_soil_classification(
    soil_label: str,
    *,
    state_code: str,
    district_code: str,
) -> tuple[str, str]:
    if soil_label in _SOIL_LABEL_MAP:
        return _SOIL_LABEL_MAP[soil_label]
    try:
        defaults = get_district_soil(state_code, district_code)
        return defaults.data.soil_type, defaults.data.texture_class
    except Exception:
        return "alluvial", "loam"


# ---------------------------------------------------------------------------
# 1. POST /advisor/voice-turn
# ---------------------------------------------------------------------------

@router.post("/voice-turn")
async def advisor_voice_turn_endpoint(
    request: Request,
    audio: UploadFile = File(...),
    language: str = Form("en"),
    session_id: str | None = Form(None),
    plot_id: str | None = Form(None),
    batch_id: str | None = Form(None),
    standing_water_observed: bool | None = Form(None),
    include_audio: bool = Form(False),
    uid: str | None = Form(None),
    channel: Literal["web", "telegram", "whatsapp"] | None = Form(None),
    external_id: str | None = Form(None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    _app_check: Any = Depends(require_voice_app_check),
    auth: dict[str, Any] = Depends(verify_gateway_or_user),
):
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(status_code=400, detail="Missing required Idempotency-Key header.")

    selected_lang = language.strip().lower()
    if selected_lang not in _SUPPORTED_LANGS:
        raise HTTPException(status_code=400, detail=f"Unsupported language '{language}'. Allowed: {sorted(_SUPPORTED_LANGS)}")

    db = get_firestore_client()
    now = utc_now()
    resolved_uid, identity_key = _resolve_caller_uid(
        auth,
        req_uid=uid,
        channel=channel,
        external_id=external_id,
        db=db,
    )

    idem_id = _idem_doc_id("voice_turn", identity_key, idempotency_key.strip())
    cached_resp = _check_idempotency(db, idem_id, now)
    if cached_resp is not None:
        return JSONResponse(status_code=cached_resp.get("_status_code", 200), content=cached_resp["body"])

    if resolved_uid is None:
        status_code, unlinked_resp = process_advisor_turn(
            AdvisorTurnRequest(uid=uid, channel=channel, external_id=external_id, session_id=session_id, language=selected_lang),
            db=db,
            resolved_uid=None,
            now=now,
        )
        body = strip_audio_fields_for_cache(unlinked_resp.model_dump())
        _store_idempotency(db, idem_id, {"_status_code": status_code, "body": body}, status_code, now)
        return JSONResponse(status_code=status_code, content=body)

    enforce_voice_rate_limits(uid=resolved_uid, request=request, db=db, now=now, bucket_tag="voice_turn")
    check_runtime_voice_budget(db, now=now, check_voice_turn=True)

    raw_audio = bytearray()
    try:
        raw_audio.extend(await audio.read())
        detected_mime, _ = inspect_audio_magic_bytes(bytes(raw_audio), audio.content_type)
        stt_res = transcribe_audio(
            bytes(raw_audio),
            mime_type=detected_mime,
            language_hint=selected_lang,
        )
    finally:
        for i in range(len(raw_audio)):
            raw_audio[i] = 0
        raw_audio.clear()

    record_runtime_voice_usage(db, now=now, voice_turns_delta=1)

    suggested_switch: str | None = None
    if (
        stt_res.detected_language in _SUPPORTED_LANGS
        and stt_res.detected_language != selected_lang
        and stt_res.audio_confidence >= 0.65
        and not stt_res.is_silence_or_noise
    ):
        suggested_switch = stt_res.detected_language

    # Silence / unintelligible audio -> polite retry without calling domain tools
    if stt_res.is_silence_or_noise or stt_res.audio_confidence < 0.45 or not stt_res.transcript.strip():
        sid = session_id or f"sess_{uuid.uuid4().hex[:12]}"
        tid = f"turn_{uuid.uuid4().hex[:12]}"
        msg = _retry_prompt_for_low_audio(selected_lang)
        sms = format_sms_preview(msg, language=selected_lang, prefer_gsm7_for_english=True)
        resp = AdvisorTurnResponse(
            session_id=sid,
            turn_id=tid,
            language=selected_lang,
            intent="UNKNOWN",
            confidence=stt_res.audio_confidence,
            action_sentence=msg,
            explanation_text="",
            spoken_text=msg,
            card_summary=CardSummary(title="Audio Unclear", fields={"audio_confidence": stt_res.audio_confidence}),
            sms_preview=sms.text,
            sms_encoding=sms.encoding,
            sms_segments=sms.segments,
            warnings=["LOW_AUDIO_CONFIDENCE"],
            transcript=stt_res.transcript,
            detected_language=stt_res.detected_language,
            audio_confidence=stt_res.audio_confidence,
            suggested_language_switch=suggested_switch,
            needs_transcript_confirmation=False,
            include_audio=False,
        )
        persist_turn_record(
            db,
            session_id=sid,
            turn_id=tid,
            uid=resolved_uid,
            spoken_text=resp.spoken_text,
            language=selected_lang,
            intent=resp.intent,
            grounding_passed=True,
            now=now,
        )
        cached_body = strip_audio_fields_for_cache(resp.model_dump())
        _store_idempotency(db, idem_id, {"_status_code": 200, "body": cached_body}, 200, now)
        return JSONResponse(status_code=200, content=cached_body)

    # Selected language pill ALWAYS wins
    turn_req = AdvisorTurnRequest(
        uid=uid,
        channel=channel,
        external_id=external_id,
        session_id=session_id,
        text=stt_res.transcript,
        plot_id=plot_id,
        batch_id=batch_id,
        standing_water_observed=standing_water_observed,
        language=selected_lang,
    )
    status_code, resp = process_advisor_turn(
        turn_req,
        db=db,
        resolved_uid=resolved_uid,
        now=now,
        enforce_turn_rate_limit=False,  # Already enforced above with tighter UID + IP limits
    )

    needs_confirm = bool(
        (0.45 <= stt_res.audio_confidence < 0.75)
        or resp.pending_action is not None
        or resp.intent in ("SELL_OR_HOLD", "PLOT_SETUP", "SHC_SCAN")
    )
    resp = resp.model_copy(
        update={
            "language": selected_lang,
            "transcript": stt_res.transcript,
            "detected_language": stt_res.detected_language,
            "audio_confidence": stt_res.audio_confidence,
            "suggested_language_switch": suggested_switch,
            "needs_transcript_confirmation": needs_confirm,
            "include_audio": False,
        }
    )

    text_only_body = strip_audio_fields_for_cache(resp.model_dump())
    _store_idempotency(db, idem_id, {"_status_code": status_code, "body": text_only_body}, status_code, now)

    if include_audio and resp.spoken_text:
        tts = synthesize_spoken_text(resp.spoken_text, language=selected_lang, db=db, now=now)
        live_body = dict(text_only_body)
        live_body["include_audio"] = True
        live_body["audio_base64"] = tts.audio_base64
        live_body["audio_mime_type"] = tts.audio_mime_type
        live_body["tts_status"] = tts.tts_status
        return JSONResponse(status_code=status_code, content=live_body)

    return JSONResponse(status_code=status_code, content=text_only_body)


# ---------------------------------------------------------------------------
# 2. POST /advisor/tts (Turn-Bound — Never Arbitrary Text)
# ---------------------------------------------------------------------------

@router.post("/tts", response_model=VoiceTtsResponse)
def advisor_tts_endpoint(
    request: Request,
    payload: VoiceTtsRequest,
    _app_check: Any = Depends(require_voice_app_check),
    auth: dict[str, Any] = Depends(verify_gateway_or_user),
):
    db = get_firestore_client()
    now = utc_now()
    resolved_uid, _ = _resolve_caller_uid(
        auth,
        req_uid=payload.uid,
        channel=payload.channel,
        external_id=payload.external_id,
        db=db,
    )
    if resolved_uid is None:
        raise HTTPException(status_code=403, detail="Unlinked external identity cannot request turn audio.")

    enforce_voice_rate_limits(uid=resolved_uid, request=request, db=db, now=now, bucket_tag="voice_tts")

    turn_ref = (
        db.collection("advisor_sessions")
        .document(payload.session_id)
        .collection("turns")
        .document(payload.turn_id)
    )
    turn_snap = turn_ref.get()
    if not turn_snap.exists:
        raise HTTPException(status_code=404, detail="Advisor turn not found.")

    turn_doc = turn_snap.to_dict() or {}
    if turn_doc.get("uid") != resolved_uid:
        raise HTTPException(status_code=403, detail="Turn does not belong to caller.")

    exp = to_utc_datetime(turn_doc.get("expires_at"))
    if exp is not None and exp <= now:
        raise HTTPException(status_code=404, detail="Advisor turn has expired.")

    spoken_text = str(turn_doc.get("spoken_text") or "").strip()
    lang = str(turn_doc.get("language") or "en").strip().lower()

    tts_res = synthesize_spoken_text(spoken_text, language=lang, db=db, now=now)
    return VoiceTtsResponse(
        session_id=payload.session_id,
        turn_id=payload.turn_id,
        language=lang,
        audio_base64=tts_res.audio_base64,
        audio_mime_type=tts_res.audio_mime_type,
        tts_provider=tts_res.tts_provider,
        tts_status="ok" if tts_res.tts_status == "ok" else "text_only",
        voice_name=tts_res.voice_name,
        latency_ms=tts_res.latency_ms,
        warning=tts_res.warning,
    )


# ---------------------------------------------------------------------------
# 3. POST /advisor/shc-upload (Magic Bytes + EXIF Strip + PendingAction)
# ---------------------------------------------------------------------------

@router.post("/shc-upload", response_model=AdvisorTurnResponse)
async def advisor_shc_upload_endpoint(
    request: Request,
    image: UploadFile = File(...),
    plot_id: str | None = Form(None),
    session_id: str | None = Form(None),
    language: str = Form("en"),
    uid: str | None = Form(None),
    _app_check: Any = Depends(require_voice_app_check),
    auth: dict[str, Any] = Depends(verify_gateway_or_user),
):
    selected_lang = language.strip().lower()
    if selected_lang not in _SUPPORTED_LANGS:
        selected_lang = "en"

    db = get_firestore_client()
    now = utc_now()
    resolved_uid, _ = _resolve_caller_uid(auth, req_uid=uid, channel=None, external_id=None, db=db)
    if resolved_uid is None:
        raise HTTPException(status_code=403, detail="Authenticated user required for SHC upload.")

    enforce_voice_rate_limits(uid=resolved_uid, request=request, db=db, now=now, bucket_tag="shc_upload")
    check_runtime_voice_budget(db, now=now)

    raw_bytes = bytearray()
    stripped_bytes = b""
    try:
        raw_bytes.extend(await image.read())
        stripped_bytes, clean_mime = inspect_and_strip_image_exif(bytes(raw_bytes), image.content_type)
        # Drop raw EXIF-bearing upload immediately
        for i in range(len(raw_bytes)):
            raw_bytes[i] = 0
        raw_bytes.clear()

        target_plot_id = (plot_id or "").strip()
        if not target_plot_id:
            snaps = db.collection("users").document(resolved_uid).collection("plots").get()
            target_plot_id = snaps[0].id if snaps else "default_plot"

        pending = extract_shc_photo(
            stripped_bytes,
            mime_type=clean_mime,
            plot_id=target_plot_id,
            now=now,
        )
    finally:
        for i in range(len(raw_bytes)):
            raw_bytes[i] = 0
        raw_bytes.clear()
        del stripped_bytes

    sid = session_id or f"sess_{uuid.uuid4().hex[:12]}"
    tid = f"turn_{uuid.uuid4().hex[:12]}"
    sess_ref = db.collection("advisor_sessions").document(sid)
    sess_snap = sess_ref.get()
    sess_data = (sess_snap.to_dict() or {}) if sess_snap.exists else {}
    if sess_data and sess_data.get("uid") != resolved_uid:
        sid = f"sess_{uuid.uuid4().hex[:12]}"
        sess_ref = db.collection("advisor_sessions").document(sid)
        sess_data = {}

    sess_data.update(
        {
            "session_id": sid,
            "uid": resolved_uid,
            "language": selected_lang,
            "active_intent": "SHC_SCAN",
            "selected_plot_id": target_plot_id,
            "pending_action": pending.model_dump(),
            "updated_at": now,
            "created_at": sess_data.get("created_at") or now,
        }
    )
    sess_ref.set(sess_data)

    sms = format_sms_preview(f"{pending.summary} Reply YES to save.", language=selected_lang, prefer_gsm7_for_english=True)
    resp = AdvisorTurnResponse(
        session_id=sid,
        turn_id=tid,
        language=selected_lang,
        intent="SHC_SCAN",
        confidence=0.95,
        action_sentence=pending.summary,
        explanation_text="Review extracted soil nutrients and confirm to save onto your plot.",
        spoken_text=f"{pending.summary}. Confirm to save this Soil Health Card profile.",
        card_summary=CardSummary(title="Confirm Soil Health Card", fields=pending.payload),
        sms_preview=sms.text,
        sms_encoding=sms.encoding,
        sms_segments=sms.segments,
        pending_action=pending,
        grounding_passed=True,
        needs_transcript_confirmation=True,
    )
    persist_turn_record(
        db,
        session_id=sid,
        turn_id=tid,
        uid=resolved_uid,
        spoken_text=resp.spoken_text,
        language=selected_lang,
        intent="SHC_SCAN",
        grounding_passed=True,
        now=now,
    )
    return resp


# ---------------------------------------------------------------------------
# 4. Server-Authoritative Plot CRUD & Irrigation Log Endpoints
# ---------------------------------------------------------------------------

@plots_router.post("", status_code=201)
def create_plot_endpoint(
    payload: PlotCreateRequest,
    _app_check: Any = Depends(require_voice_app_check),
    auth: dict[str, Any] = Depends(verify_gateway_or_user),
):
    db = get_firestore_client()
    now = utc_now()
    resolved_uid, _ = _resolve_caller_uid(auth, req_uid=payload.uid, channel=None, external_id=None, db=db)
    if resolved_uid is None:
        raise HTTPException(status_code=403, detail="Authenticated user required.")

    is_anon = is_anonymous_token(auth.get("claims") or {})
    user_snap = db.collection("users").document(resolved_uid).get()
    user_doc = (user_snap.to_dict() or {}) if user_snap.exists else {}
    if user_doc:
        enforce_demo_access(
            auth.get("claims") or {},
            bool(user_doc.get("is_demo", is_anon)),
            user_doc.get("demo_owner_uid") or (resolved_uid if is_anon else None),
        )

    loc = _build_server_plot_location(
        lat=payload.lat,
        lng=payload.lng,
        state_code=payload.state_code,
        district_code=payload.district_code,
        district=payload.district,
        village=payload.village,
    )

    try:
        area_acres = round(
            float(area_to_acres(payload.area_value, payload.input_unit, state_code=loc["state_code"])),
            4,
        )
    except AmbiguousUnitError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    soil_type, texture_class = _resolve_soil_classification(
        payload.soil_label,
        state_code=loc["state_code"],
        district_code=loc["district_code"],
    )

    plot_id = f"plot_{uuid.uuid4().hex[:10]}"
    is_demo = bool(user_doc.get("is_demo", is_anon))
    demo_owner_uid = user_doc.get("demo_owner_uid") or (resolved_uid if is_demo else None)

    plot_doc: dict[str, Any] = {
        "plot_id": plot_id,
        "user_id": resolved_uid,
        "plot_name": payload.plot_name.strip(),
        "location": loc,
        "area_acres": area_acres,
        "area_value": float(payload.area_value),
        "input_unit": payload.input_unit,
        "irrigation_type": payload.irrigation_type,
        "pump_discharge_lph": float(payload.pump_discharge_lph) if payload.pump_discharge_lph is not None else None,
        "soil_label": payload.soil_label,
        "soil_type": soil_type,
        "texture_class": texture_class,
        "current_crop_id": payload.crop_id,
        "sowing_date": payload.sowing_date,
        "establishment_method": payload.establishment_method,
        "last_irrigated_at": None,
        "is_demo": is_demo,
        "demo_owner_uid": demo_owner_uid,
        "schema_version": "3.0",
        "created_at": now,
        "updated_at": now,
    }
    db.collection("users").document(resolved_uid).collection("plots").document(plot_id).set(plot_doc)
    return {
        **plot_doc,
        "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "updated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


@plots_router.patch("/{plot_id}")
def update_plot_endpoint(
    plot_id: str,
    payload: PlotUpdateRequest,
    _app_check: Any = Depends(require_voice_app_check),
    auth: dict[str, Any] = Depends(verify_gateway_or_user),
):
    db = get_firestore_client()
    now = utc_now()
    resolved_uid, _ = _resolve_caller_uid(auth, req_uid=payload.uid, channel=None, external_id=None, db=db)
    if resolved_uid is None:
        raise HTTPException(status_code=403, detail="Authenticated user required.")

    plot_ref = db.collection("users").document(resolved_uid).collection("plots").document(plot_id)
    snap = plot_ref.get()
    if not snap.exists:
        raise HTTPException(status_code=404, detail=f"Plot '{plot_id}' not found.")
    existing = dict(snap.to_dict() or {})

    enforce_demo_access(
        auth.get("claims") or {},
        bool(existing.get("is_demo", False)),
        existing.get("demo_owner_uid"),
    )

    updates: dict[str, Any] = {"updated_at": now}
    if payload.plot_name is not None:
        updates["plot_name"] = payload.plot_name.strip()
    if payload.crop_id is not None:
        updates["current_crop_id"] = payload.crop_id
    if payload.sowing_date is not None:
        updates["sowing_date"] = payload.sowing_date
    if payload.irrigation_type is not None:
        updates["irrigation_type"] = payload.irrigation_type
    if payload.pump_discharge_lph is not None:
        updates["pump_discharge_lph"] = float(payload.pump_discharge_lph)
    if payload.establishment_method is not None:
        updates["establishment_method"] = payload.establishment_method

    cur_loc = dict(existing.get("location") or {})
    if any(
        v is not None
        for v in (payload.lat, payload.lng, payload.state_code, payload.district_code, payload.district, payload.village)
    ):
        loc = _build_server_plot_location(
            lat=payload.lat if payload.lat is not None else cur_loc.get("lat"),
            lng=payload.lng if payload.lng is not None else cur_loc.get("lng"),
            state_code=payload.state_code or cur_loc.get("state_code"),
            district_code=payload.district_code or cur_loc.get("district_code"),
            district=payload.district or cur_loc.get("district"),
            village=payload.village or cur_loc.get("village"),
        )
        updates["location"] = loc
    else:
        loc = cur_loc

    state_for_derivations = str(loc.get("state_code") or "KA")
    dc_for_derivations = str(loc.get("district_code") or f"{state_for_derivations}_DWD")

    if payload.area_value is not None or payload.input_unit is not None:
        eff_val = payload.area_value if payload.area_value is not None else float(existing.get("area_value") or existing.get("area_acres") or 1.0)
        eff_unit = payload.input_unit or str(existing.get("input_unit") or "acre")
        try:
            updates["area_acres"] = round(
                float(area_to_acres(eff_val, eff_unit, state_code=state_for_derivations)),
                4,
            )
        except AmbiguousUnitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        updates["area_value"] = float(eff_val)
        updates["input_unit"] = eff_unit

    if payload.soil_label is not None:
        soil_type, texture_class = _resolve_soil_classification(
            payload.soil_label,
            state_code=state_for_derivations,
            district_code=dc_for_derivations,
        )
        updates["soil_label"] = payload.soil_label
        updates["soil_type"] = soil_type
        updates["texture_class"] = texture_class

    plot_ref.update(updates)
    merged = {**existing, **updates}
    merged["updated_at"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    created_dt = to_utc_datetime(merged.get("created_at"))
    if created_dt is not None:
        merged["created_at"] = created_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    last_dt = to_utc_datetime(merged.get("last_irrigated_at"))
    if last_dt is not None:
        merged["last_irrigated_at"] = last_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return merged


@plots_router.post("/{plot_id}/irrigation-events")
def log_plot_irrigation_event_endpoint(
    plot_id: str,
    payload: IrrigationEventCreateRequest | None = None,
    _app_check: Any = Depends(require_voice_app_check),
    auth: dict[str, Any] = Depends(verify_gateway_or_user),
):
    db = get_firestore_client()
    now = utc_now()
    body = payload or IrrigationEventCreateRequest()
    resolved_uid, _ = _resolve_caller_uid(auth, req_uid=body.uid, channel=None, external_id=None, db=db)
    if resolved_uid is None:
        raise HTTPException(status_code=403, detail="Authenticated user required.")

    plot_ref = db.collection("users").document(resolved_uid).collection("plots").document(plot_id)
    snap = plot_ref.get()
    if not snap.exists:
        raise HTTPException(status_code=404, detail=f"Plot '{plot_id}' not found.")
    plot_data = snap.to_dict() or {}
    enforce_demo_access(
        auth.get("claims") or {},
        bool(plot_data.get("is_demo", False)),
        plot_data.get("demo_owner_uid"),
    )

    body = payload or IrrigationEventCreateRequest()
    irrig_dt = now
    if body.irrigated_at:
        parsed = to_utc_datetime(body.irrigated_at)
        if parsed is None:
            raise HTTPException(status_code=400, detail="Invalid irrigated_at timestamp.")
        irrig_dt = parsed

    return write_irrigation_event_atomic(
        db,
        uid=resolved_uid,
        plot_id=plot_id,
        irrigated_at=irrig_dt,
        net_mm=body.net_mm,
        gross_mm=body.gross_mm,
        total_liters=body.total_liters,
        source="manual_portal_log",
        notes=body.notes,
        now=now,
    )
