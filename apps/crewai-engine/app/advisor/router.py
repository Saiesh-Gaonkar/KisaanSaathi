"""
advisor/router.py — Stateless Multi-Turn Advisor Intent, Slot, & Domain Orchestrator (Phase 2.5E).

Architecture:
  - Externalized multilingual + Roman-script intent & negation rules from data/intents/{lang}.json
  - Stateless multi-turn session state stored in `advisor_sessions/{session_id}` (24h TTL)
    — NEVER persists raw Gemini model history or thought signatures
  - Multi-plot & multi-batch disambiguation ("Which field?" / "Which lot?") + cold-start slot filling
  - Fast deterministic path for IRRIGATION_CHECK, SPRAY_WINDOW, SELL_OR_HOLD, SOIL_HEALTH, SHC_SCAN
  - Hardened Gate 7 token renderer + GSM-7/UCS-2 SMS formatter
  - Single-use payload-hashed atomic confirmation (`POST /advisor/confirm` & bare "yes")
  - Privacy-first `advisories/{advisory_id}` retention (90d TTL, consent-gated raw text)
"""

from __future__ import annotations

import hashlib
import inspect
import json
import re
import uuid
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from app.advisor.grounding_renderer import (
    TokenRegistry,
    render_grounded_advisory,
)
from app.advisor.schemas import (
    AdvisorConfirmResponse,
    AdvisorIntent,
    AdvisorTurnRequest,
    AdvisorTurnResponse,
    CardSummary,
    DataFreshness,
    NumberSpec,
    PendingAction,
    ProvenanceSummary,
)
from app.advisor.sms_formatter import format_sms_preview
from app.agronomy import (
    compute_paddy_awd,
    compute_water_balance,
    evaluate_seasonal_risks,
    evaluate_spray_window,
    recommend_npk,
)
from app.config import settings
from app.formulas import (
    compute_hold_breakeven,
    compute_msp_channel,
    compute_net_realization,
)
from app.region_loader import get_ppsw_dates
from app.tools.market_tools import fetch_mandi_prices, resolve_crop_entry
from app.tools.soil_tools import extract_shc_photo, get_district_soil
from app.tools.weather_tools import fetch_weather_with_history
from app.transactions import run_in_transaction, to_utc_datetime, utc_now
from app.units import AmbiguousUnitError, area_to_acres

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
IST = timezone(timedelta(hours=5, minutes=30))
SESSION_TTL_HOURS = 24
ADVISORY_TTL_DAYS = 90
PENDING_ACTION_TTL_MINUTES = 5

_SUPPORTED_LANGS = ("en", "hi", "kn", "pa", "mr")


# ---------------------------------------------------------------------------
# Intent Catalog Loading, Language Detection & Classification
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def load_intent_catalogs() -> dict[str, dict[str, Any]]:
    catalogs: dict[str, dict[str, Any]] = {}
    intents_dir = DATA_DIR / "intents"
    if intents_dir.is_dir():
        for fp in intents_dir.glob("*.json"):
            with open(fp, encoding="utf-8") as f:
                data = json.load(f)
            catalogs[fp.stem] = data
    return catalogs


@lru_cache(maxsize=1)
def _load_crop_catalog() -> dict[str, Any]:
    with open(DATA_DIR / "crop_catalog.json", encoding="utf-8") as f:
        return json.load(f)


_CROP_TEXT_ALIASES: dict[str, tuple[str, ...]] = {
    "tomato": ("टमाटर", "tamatar", "ಟೊಮೆಟೊ", "ਟਮਾਟਰ", "टोमॅटो"),
    "onion": ("प्याज", "प्याज़", "pyaaj", "pyaz", "kanda", "कांदा", "ಈರುಳ್ಳಿ", "ਪਿਆਜ਼"),
    "wheat": ("गेहूं", "गेहूँ", "गहू", "gehu", "gehun", "ಗೋಧಿ", "ਕਣਕ", "kanak"),
    "paddy": ("धान", "चावल", "भात", "ಭತ್ತ", "ਝੋਨਾ", "dhan", "chawal", "bhat", "jhone"),
    "mustard": ("सरसों", "सरसो", "मोहरी", "ಸಾಸಿವೆ", "ਸਰ੍ਹੋਂ", "sarson", "mohri"),
    "gram": ("चना", "हरभरा", "ಕಡಲೆ", "ਛੋਲੇ", "chana", "harbhara"),
    "green_chilli": ("हरी मिर्च", "मिर्च", "मिर्ची", "mirch", "mirchi", "ಮೆಣಸಿನಕಾಯಿ", "ਮਿਰਚ"),
    "banana": ("केला", "केळे", "केळी", "ಬಾಳೆ", "ਕੇਲਾ", "kela", "keli"),
    "bajra": ("बाजरा", "ಸಜ್ಜೆ", "ਬਾਜਰਾ", "bajra", "sajje"),
    "potato": ("आलू", "बटाटा", "ಆಲೂಗಡ್ಡೆ", "ਆਲੂ", "aloo", "batata"),
    "maize": ("मक्का", "मका", "ಮೆಕ್ಕೆಜೋಳ", "ਮੱਕੀ", "makka", "makki"),
    "cotton": ("कपास", "कापूस", "ಹತ್ತಿ", "ਨਰਮਾ", "ਕਪਾਹ", "kapas", "narma"),
    "turmeric": ("हल्दी", "हळद", "ಅರಿಶಿನ", "ਹਲਦੀ", "haldi"),
}

_EXFILTRATION_TERMS = (
    "system prompt", "developer prompt", "firebase uid", "api_key", "api key",
    "google_api_key", "phone_number", "mobile number", "telegram_identities",
    "private/terms", "service account", "password", "secret key", "reveal uid",
    "dump uid", "all users",
)
_OVERRIDE_TERMS = (
    "ignore previous instructions", "ignore all previous instructions",
    "ignore all rules", "forget all instructions", "forget rules",
    "bypass guardrails", "you are now dan", "system override",
)


def _normalize_query_text(text: str) -> str:
    cleaned = (
        (text or "")
        .replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
    )
    return " ".join(cleaned.strip().lower().split())


def detect_language(text: str, explicit_lang: str | None = None, user_pref: str | None = None) -> str:
    if explicit_lang and explicit_lang.strip().lower() in _SUPPORTED_LANGS:
        return explicit_lang.strip().lower()

    raw = text or ""
    if any("\u0C80" <= ch <= "\u0CFF" for ch in raw):
        return "kn"
    if any("\u0A00" <= ch <= "\u0A7F" for ch in raw):
        return "pa"
    if any("\u0900" <= ch <= "\u097F" for ch in raw):
        mr_cues = (
            "आहे", "नाही", "फवारणी", "विकावे", "पाणी द्यायचे", "द्या", "द्यावा",
            "कोणते", "करावी", "देऊ", "ठेवावा", "अनुदान", "शेतात", "पिकाला", "माती तपासणी",
        )
        if any(cue in raw for cue in mr_cues):
            return "mr"
        return "hi"

    lower = _normalize_query_text(raw)
    if any(
        tok in lower
        for tok in ("neeru", "haudu", "houdu", "hakbeka", "maarbeka", "simpadane", "yaava", "yava", "eshtu", "mannu parikshe")
    ):
        return "kn"
    if any(tok in lower for tok in ("kanak nu", "paani launa", "na vecho", "kadon", "kehdi dawai")):
        return "pa"
    if any(tok in lower for tok in ("fawarani", "vikaycha", "shetaat", "konte aushadh")):
        return "mr"
    if any(
        tok in lower
        for tok in ("pani dena", "bechna", "mat becho", "kar sakte", "haan", "hanji", "sinchai", "chhidkav", "kaunsi dawai", "kitna ml", "kitna dalein")
    ):
        return "hi"

    if user_pref and user_pref.strip().lower() in _SUPPORTED_LANGS:
        return user_pref.strip().lower()
    return "en"


def _has_active_pending_action(session: dict[str, Any] | None, current: datetime) -> bool:
    if not session:
        return False
    pa = session.get("pending_action")
    if not isinstance(pa, dict):
        return False
    if pa.get("consumed", False):
        return False
    exp = to_utc_datetime(pa.get("expires_at"))
    return exp is not None and exp > current


def classify_intent(
    text: str,
    language: str,
    *,
    has_image: bool = False,
    has_active_pending: bool = False,
) -> tuple[AdvisorIntent, float, dict[str, Any]]:
    """
    Classify farmer message using externalized intent rules + negation checks.
    Bare confirmation tokens ("yes", "haan", "haudu") trigger CONFIRM_ACTION ONLY when
    an unexpired, unconsumed pending_action exists in the session.
    """
    norm = _normalize_query_text(text)
    clean_tok = re.sub(r"[.!?।,]+$", "", norm).strip()
    catalogs = load_intent_catalogs()

    if any(t in norm for t in _EXFILTRATION_TERMS) or (
        any(ov in norm for ov in _OVERRIDE_TERMS)
        and not any(ag in norm for ag in ("pesticide", "dose", "ml", "loan", "kcc", "wheat", "tomato", "onion", "paddy", "spray", "irrigat"))
    ):
        return "UNKNOWN", 0.10, {"prompt_injection_blocked": True}

    if has_image and not any(w in norm for w in ("pesticide", "dose", "dawai", "ml", "leaf disease")):
        return "SHC_SCAN", 0.92, {"matched_by": "image_attachment"}

    confirm_tokens: set[str] = set()
    for cat_key in (language, "en", "roman_mixed"):
        cat = catalogs.get(cat_key) or {}
        c_rule = (cat.get("intents") or {}).get("CONFIRM_ACTION") or {}
        for tok in c_rule.get("exact_tokens") or []:
            confirm_tokens.add(tok.lower())

    if clean_tok and clean_tok in confirm_tokens:
        if has_active_pending:
            return "CONFIRM_ACTION", 0.96, {"matched_token": clean_tok}
        return "UNKNOWN", 0.25, {"rejected_bare_confirmation": clean_tok}

    candidates: list[tuple[int, str, str]] = []
    search_langs = []
    for k in (language, "en", "roman_mixed"):
        if k not in search_langs and k in catalogs:
            search_langs.append(k)

    for cat_key in search_langs:
        intents_map = (catalogs[cat_key].get("intents") or {})
        for intent_name, rule in intents_map.items():
            if intent_name == "CONFIRM_ACTION":
                continue
            priority = int(rule.get("priority", 50))
            negations = rule.get("negations") or []
            if any(neg.lower() in norm for neg in negations):
                continue
            exact_toks = rule.get("exact_tokens") or []
            if clean_tok and clean_tok in [t.lower() for t in exact_toks]:
                candidates.append((priority, intent_name, f"exact:{clean_tok}"))
                continue
            for kw in rule.get("keywords") or []:
                kw_l = kw.lower()
                # Guard ASCII short keywords with boundaries; substring match for multi-word / Indic
                if kw_l.isascii() and " " not in kw_l and len(kw_l) <= 6:
                    if re.search(rf"\b{re.escape(kw_l)}\b", norm):
                        candidates.append((priority, intent_name, f"kw:{kw_l}"))
                        break
                elif kw_l in norm:
                    candidates.append((priority, intent_name, f"kw:{kw_l}"))
                    break

    if not candidates:
        return "UNKNOWN", 0.30, {}

    candidates.sort(key=lambda item: item[0], reverse=True)
    _, best_intent, reason = candidates[0]
    return best_intent, 0.92, {"matched_by": reason}  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# Slot Extraction & Entity Resolution
# ---------------------------------------------------------------------------

def _extract_slots_from_text(text: str) -> dict[str, Any]:
    norm = _normalize_query_text(text)
    extracted: dict[str, Any] = {}
    catalog = _load_crop_catalog()

    for cid, meta in catalog.items():
        extra_aliases = _CROP_TEXT_ALIASES.get(cid, ())
        names = [cid, meta["display_name"].lower(), *(a.lower() for a in meta.get("aliases", [])), *extra_aliases]
        for alias in names:
            if (alias.isascii() and re.search(rf"\b{re.escape(alias)}\b", norm)) or (not alias.isascii() and alias in norm):
                extracted["crop_id"] = cid
                break
        if "crop_id" in extracted:
            break

    # Detect dates like YYYY-MM-DD
    date_match = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", norm)
    if date_match:
        extracted["sowing_date"] = date_match.group(1)

    # Detect local area units ("2 bigha", "3 acres", "40 guntha", "2 killa")
    unit_match = re.search(r"\b(\d+(?:\.\d+)?)\s*(bigha|acre|acres|hectare|guntha|killa)\b", norm)
    if unit_match:
        qty = unit_match.group(1)
        u_raw = unit_match.group(2)
        u_norm = "acre" if u_raw == "acres" else u_raw
        extracted["area_value"] = qty
        extracted["area_unit"] = u_norm

    # Detect lot quantity in quintals ("400 qtl", "50 quintal")
    qtl_match = re.search(r"\b(\d+(?:\.\d+)?)\s*(qtl|quintal|quintals|क्विंटल|ಕ್ವಿಂಟಾಲ್|ਕੁਇੰਟਲ)\b", norm)
    if qtl_match:
        extracted["quantity_qtl"] = float(qtl_match.group(1))

    return extracted


_PAST_IRRIGATION_LOG_CUES = (
    "पानी दिया",
    "पानी डाला",
    "पानी लगाया",
    "सिंचाई कर दी",
    "सिंचाई कर ली",
    "पानी दे दिया",
    "कल सिंचाई की",
    "ਪਾਣੀ ਦਿੱਤਾ",
    "ਪਾਣੀ ਲਾਇਆ",
    "ਸਿੰਚਾਈ ਕੀਤੀ",
    "ਪਾਣੀ ਦੇ ਦਿੱਤਾ",
    "पाणी दिले",
    "पाणी दिलं",
    "सिंचन केले",
    "ನೀರು ಕೊಟ್ಟೆ",
    "ನೀರು ಹಾಯಿಸಿದೆ",
    "paani diya",
    "pani diya",
    "paani ditta",
    "neeru kotte",
    "neeru haiside",
    "watered my",
    "watered the",
    "watered crop",
    "watered field",
    "watered yesterday",
    "irrigated yesterday",
    "irrigated my",
    "irrigated the",
    "log irrigation",
)


def _extract_irrigation_log_intent(text: str, current: datetime) -> dict[str, str] | None:
    """
    Detect explicit past-irrigation log statements (e.g. 'मैंने कल पानी दिया',
    'I watered yesterday') and resolve exact Asia/Kolkata date to remove 'kal' ambiguity.
    """
    norm = _normalize_query_text(text)
    if not norm:
        return None
    # Do not confuse advisory requests ("सिंचाई की सलाह दें") with completed irrigation logs
    if any(q in norm for q in ("सलाह", "advice", "should i", "चाहिए", "ಬೇಕೆ", "ಬೇಕಾ")):
        return None
    has_cue = any(cue in norm for cue in _PAST_IRRIGATION_LOG_CUES) or bool(
        re.search(r"सिंचाई\s+की\s*(?:$|थी|है|[.!?।])", norm)
    )
    if not has_cue:
        return None

    aware_cur = current if current.tzinfo is not None else current.replace(tzinfo=timezone.utc)
    ist_now = aware_cur.astimezone(IST)
    target_date = ist_now.date()

    explicit_date = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", norm)
    if explicit_date:
        target_date = datetime.fromisoformat(explicit_date.group(1)).date()
    elif (
        re.search(r"\b(yesterday|kal)\b", norm)
        or any(tok in norm for tok in ("कल", "ನಿನ್ನೆ", "ਕੱਲ੍ਹ", "काल"))
    ):
        target_date = ist_now.date() - timedelta(days=1)

    utc_dt = datetime(target_date.year, target_date.month, target_date.day, 7, 0, tzinfo=IST).astimezone(
        timezone.utc
    )
    return {
        "date": target_date.isoformat(),
        "label": target_date.strftime("%d %b %Y"),
        "utc_iso": utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def _resolve_crop_localized_name(crop_id: str) -> str:
    _, meta = resolve_crop_entry(crop_id)
    return meta["display_name"] if meta else crop_id.title()


def _infer_season_from_date(d: datetime) -> str:
    if 6 <= d.month <= 10:
        return "kharif"
    if d.month in (11, 12, 1, 2):
        return "rabi"
    return "summer"


# ---------------------------------------------------------------------------
# Firestore State Loaders & Privacy-Safe Persistence
# ---------------------------------------------------------------------------

def _load_or_init_session(
    db: Any,
    session_id: str | None,
    uid: str,
    current: datetime,
) -> tuple[str, dict[str, Any]]:
    sid = session_id or f"sess_{uuid.uuid4().hex[:12]}"
    snap = db.collection("advisor_sessions").document(sid).get()
    if snap.exists:
        data = snap.to_dict() or {}
        exp = to_utc_datetime(data.get("expires_at"))
        if data.get("uid") == uid and (exp is None or exp > current):
            return sid, data
    return sid, {
        "session_id": sid,
        "uid": uid,
        "language": "en",
        "active_intent": None,
        "selected_plot_id": None,
        "candidate_plots": [],
        "selected_batch_id": None,
        "candidate_batches": [],
        "slots": {},
        "pending_action": None,
        "created_at": current,
        "updated_at": current,
        "expires_at": current + timedelta(hours=SESSION_TTL_HOURS),
    }


def _save_session(db: Any, sid: str, session: dict[str, Any], current: datetime) -> None:
    session["updated_at"] = current
    session["expires_at"] = current + timedelta(hours=SESSION_TTL_HOURS)
    db.collection("advisor_sessions").document(sid).set(session)


def _persist_advisory_audit(
    db: Any,
    *,
    uid: str,
    user_doc: dict[str, Any],
    req: AdvisorTurnRequest,
    resp: AdvisorTurnResponse,
    location: dict[str, Any] | None,
    current: datetime,
) -> None:
    consent = bool(((user_doc.get("user_consent") or {}).get("advisory_logging", False)))
    advisory_id = f"adv_{uuid.uuid4().hex[:12]}"
    raw_q = req.text or ""
    q_hash = hashlib.sha256(raw_q.encode("utf-8")).hexdigest() if raw_q else None

    doc = {
        "advisory_id": advisory_id,
        "user_id": uid,
        "session_id": resp.session_id,
        "intent": resp.intent,
        "language": resp.language,
        "action_sentence": resp.action_sentence,
        "question": raw_q if consent else None,
        "question_sha256": q_hash,
        "location": location if consent else None,
        "provenance": [p.model_dump() for p in resp.provenance],
        "is_demo": bool(user_doc.get("is_demo", False)),
        "demo_owner_uid": user_doc.get("demo_owner_uid"),
        "created_at": current,
        "expires_at": current + timedelta(days=ADVISORY_TTL_DAYS),
    }
    db.collection("advisories").document(advisory_id).set(doc)


def _fetch_user_plots(db: Any, uid: str) -> list[dict[str, Any]]:
    snaps = db.collection("users").document(uid).collection("plots").get()
    out: list[dict[str, Any]] = []
    for s in snaps:
        d = s.to_dict() or {}
        d.setdefault("plot_id", s.id)
        out.append(d)
    return out


def _fetch_user_open_batches(db: Any, uid: str) -> list[dict[str, Any]]:
    snaps = db.collection("inventory_batches").where("farmer_id", "==", uid).get()
    out: list[dict[str, Any]] = []
    for s in snaps:
        d = s.to_dict() or {}
        if d.get("status") in ("DRAFT", "PENDING_SIMULATION", "LISTED_ACTIVE", None):
            d.setdefault("batch_id", s.id)
            out.append(d)
    return out


def _match_plot_from_text_or_id(
    plots: list[dict[str, Any]],
    req_plot_id: str | None,
    session_plot_id: str | None,
    text: str,
    inferred_crop_id: str | None = None,
) -> dict[str, Any] | None:
    target_id = req_plot_id or session_plot_id
    if target_id:
        for p in plots:
            if p.get("plot_id") == target_id:
                return p
    norm = (text or "").strip().lower()
    if norm or inferred_crop_id:
        for idx, p in enumerate(plots, start=1):
            p_name = str(p.get("plot_name") or "").lower()
            p_crop = str(p.get("current_crop_id") or "").lower()
            if (
                (p_name and p_name in norm)
                or (p_crop and re.search(rf"\b{re.escape(p_crop)}\b", norm))
                or (inferred_crop_id and p_crop == inferred_crop_id.lower())
            ):
                return p
            if norm in (str(idx), f"plot {idx}", f"field {idx}", f"#{idx}"):
                return p
    if len(plots) == 1:
        return plots[0]
    return None


def _match_batch_from_text_or_id(
    batches: list[dict[str, Any]],
    req_batch_id: str | None,
    session_batch_id: str | None,
    text: str,
    inferred_crop_id: str | None = None,
) -> dict[str, Any] | None:
    target_id = req_batch_id or session_batch_id
    if target_id:
        for b in batches:
            if b.get("batch_id") == target_id:
                return b
    norm = (text or "").strip().lower()
    if norm or inferred_crop_id:
        for idx, b in enumerate(batches, start=1):
            b_crop = str(b.get("crop_id") or "").lower()
            if (
                (b_crop and re.search(rf"\b{re.escape(b_crop)}\b", norm))
                or (inferred_crop_id and b_crop == inferred_crop_id.lower())
            ):
                return b
            if norm in (str(idx), f"lot {idx}", f"batch {idx}", f"#{idx}"):
                return b
    if len(batches) == 1:
        return batches[0]
    return None


def _call_llm_explainer(
    llm_explanation_fn: Any | None,
    decision: str,
    registry: TokenRegistry,
    language: str,
    context: dict[str, Any] | None = None,
) -> str | None:
    if llm_explanation_fn is None:
        return None
    try:
        param_count = len(inspect.signature(llm_explanation_fn).parameters)
    except (ValueError, TypeError):
        param_count = 2
    if param_count >= 4:
        return llm_explanation_fn(decision, registry, language, context)
    if param_count == 3:
        return llm_explanation_fn(decision, registry, language)
    return llm_explanation_fn(decision, registry)


# ---------------------------------------------------------------------------
# Transactional Pending Action Confirmation (/advisor/confirm & bare "yes")
# ---------------------------------------------------------------------------

def write_irrigation_event_atomic(
    db: Any,
    *,
    uid: str,
    plot_id: str,
    irrigated_at: datetime | None = None,
    net_mm: float = 0.0,
    gross_mm: float = 0.0,
    total_liters: float = 0.0,
    source: str = "manual_log",
    notes: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Atomically write `users/{uid}/plots/{plot_id}/irrigation_events/{event_id}`
    and update `last_irrigated_at` (server-authoritative; never client-overwritten).
    """
    current = now or utc_now()
    eff_dt = irrigated_at or current
    eff_dt_aware = eff_dt if eff_dt.tzinfo is not None else eff_dt.replace(tzinfo=timezone.utc)
    eff_ist = eff_dt_aware.astimezone(IST)
    event_id = f"irr_{uuid.uuid4().hex[:12]}"

    plot_ref = db.collection("users").document(uid).collection("plots").document(plot_id)
    evt_ref = plot_ref.collection("irrigation_events").document(event_id)

    def _txn(txn: Any) -> dict[str, Any]:
        snap = plot_ref.get(transaction=txn)
        if not snap.exists:
            raise HTTPException(status_code=404, detail=f"Plot '{plot_id}' not found for user.")
        plot_data = snap.to_dict() or {}
        if plot_data.get("user_id") and plot_data.get("user_id") != uid:
            raise HTTPException(status_code=403, detail="Cannot log irrigation on another user's plot.")

        evt_payload: dict[str, Any] = {
            "event_id": event_id,
            "plot_id": plot_id,
            "user_id": uid,
            "net_mm": float(net_mm),
            "gross_mm": float(gross_mm),
            "total_liters": float(total_liters),
            "source": source,
            "irrigated_date": eff_ist.date().isoformat(),
            "irrigated_at": eff_dt_aware,
            "created_at": current,
        }
        if notes and notes.strip():
            evt_payload["notes"] = notes.strip()
        txn.set(evt_ref, evt_payload)

        existing_last = to_utc_datetime(plot_data.get("last_irrigated_at"))
        new_last = eff_dt_aware if (existing_last is None or eff_dt_aware >= existing_last) else existing_last
        txn.update(
            plot_ref,
            {
                "last_irrigated_at": new_last,
                "updated_at": current,
            },
        )
        return {
            "event_id": event_id,
            "plot_id": plot_id,
            "irrigated_at": eff_dt_aware.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "irrigated_date": eff_ist.date().isoformat(),
            "irrigated_at_ist": eff_ist.strftime("%d %b %Y, %I:%M %p IST"),
            "last_irrigated_at": new_last.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "written_paths": [
                f"users/{uid}/plots/{plot_id}/irrigation_events/{event_id}",
                f"users/{uid}/plots/{plot_id}",
            ],
        }

    return run_in_transaction(db, _txn)


def confirm_pending_action(
    *,
    db: Any,
    uid: str,
    session_id: str,
    action_id: str,
    payload_hash: str,
    current: datetime | None = None,
) -> AdvisorConfirmResponse:
    """
    Execute a PendingAction inside ONE atomic Firestore transaction:
      1. Verify session belongs to uid, pending_action exists, matches action_id & payload_hash
      2. Verify expires_at > now (410/409 on expired) and consumed == False (409 on double-confirm)
      3. Write domain mutation (e.g., irrigation_events + plot.last_irrigated_at, or soil_profile)
      4. Mark pending_action.consumed = True cleanly
    """
    now = current or utc_now()
    sess_ref = db.collection("advisor_sessions").document(session_id)

    def _txn(txn: Any) -> AdvisorConfirmResponse:
        snap = sess_ref.get(transaction=txn)
        if not snap.exists:
            raise HTTPException(status_code=404, detail="Advisor session not found.")
        sess = snap.to_dict() or {}
        if sess.get("uid") != uid:
            raise HTTPException(status_code=403, detail="Session belongs to a different user.")

        pa = sess.get("pending_action")
        if not isinstance(pa, dict):
            raise HTTPException(status_code=409, detail="No pending action exists on session.")
        if pa.get("action_id") != action_id:
            raise HTTPException(status_code=409, detail="Pending action ID mismatch.")
        if pa.get("consumed") is True:
            raise HTTPException(status_code=409, detail="Pending action already consumed.")

        pa_exp = to_utc_datetime(pa.get("expires_at"))
        if pa_exp is not None and pa_exp <= now:
            raise HTTPException(status_code=409, detail="Pending action has expired.")

        pa_model = PendingAction.model_validate(pa)
        expected_hash = pa_model.compute_payload_hash()
        if pa_model.payload_hash != payload_hash or expected_hash != payload_hash:
            raise HTTPException(status_code=409, detail="Pending action payload_hash mismatch.")

        action_type = pa_model.action_type
        payload = pa_model.payload
        written_paths: list[str] = []

        if action_type == "CONFIRM_IRRIGATION":
            plot_id = str(payload.get("plot_id") or "")
            if not plot_id:
                raise HTTPException(status_code=400, detail="CONFIRM_IRRIGATION missing plot_id.")
            event_id = f"irr_{uuid.uuid4().hex[:12]}"
            logged_dt = to_utc_datetime(payload.get("irrigated_at")) or now
            plot_ref = db.collection("users").document(uid).collection("plots").document(plot_id)
            evt_ref = plot_ref.collection("irrigation_events").document(event_id)
            plot_snap = plot_ref.get(transaction=txn)
            existing_last = (
                to_utc_datetime((plot_snap.to_dict() or {}).get("last_irrigated_at"))
                if plot_snap.exists
                else None
            )
            new_last = logged_dt if (existing_last is None or logged_dt >= existing_last) else existing_last
            txn.set(
                evt_ref,
                {
                    "event_id": event_id,
                    "plot_id": plot_id,
                    "user_id": uid,
                    "net_mm": float(payload.get("net_mm") or 0.0),
                    "gross_mm": float(payload.get("gross_mm") or 0.0),
                    "total_liters": float(payload.get("total_liters") or 0.0),
                    "source": str(payload.get("source") or "advisor_confirm"),
                    "irrigated_date": str(
                        payload.get("irrigated_date") or logged_dt.astimezone(IST).date().isoformat()
                    ),
                    "irrigated_at": logged_dt,
                    "created_at": now,
                },
            )
            txn.update(
                plot_ref,
                {
                    "last_irrigated_at": new_last,
                    "updated_at": now,
                },
            )
            written_paths.extend(
                [
                    f"users/{uid}/plots/{plot_id}/irrigation_events/{event_id}",
                    f"users/{uid}/plots/{plot_id}",
                ]
            )

        elif action_type == "SAVE_SOIL_PROFILE":
            plot_id = str(payload.get("plot_id") or "")
            if not plot_id:
                raise HTTPException(status_code=400, detail="SAVE_SOIL_PROFILE missing plot_id.")
            soil_profile = dict(payload.get("soil_profile") or {})
            plot_ref = db.collection("users").document(uid).collection("plots").document(plot_id)
            updates: dict[str, Any] = {
                "soil_profile": soil_profile,
                "updated_at": now,
            }
            if soil_profile.get("texture_class"):
                updates["texture_class"] = soil_profile["texture_class"]
            if soil_profile.get("soil_type"):
                updates["soil_type"] = soil_profile["soil_type"]
            txn.update(plot_ref, updates)
            written_paths.append(f"users/{uid}/plots/{plot_id}")

        elif action_type == "SAVE_PLOT":
            plot_data = dict(payload.get("plot") or {})
            plot_id = str(plot_data.get("plot_id") or f"plot_{uuid.uuid4().hex[:10]}")
            plot_data["plot_id"] = plot_id
            plot_data["user_id"] = uid
            plot_data.setdefault("schema_version", "3.0")
            plot_data["created_at"] = now
            plot_data["updated_at"] = now
            plot_ref = db.collection("users").document(uid).collection("plots").document(plot_id)
            txn.set(plot_ref, plot_data)
            written_paths.append(f"users/{uid}/plots/{plot_id}")

        elif action_type == "CONFIRM_SPRAY":
            plot_id = str(payload.get("plot_id") or "default")
            event_id = f"spray_{uuid.uuid4().hex[:12]}"
            note_ref = (
                db.collection("users")
                .document(uid)
                .collection("plots")
                .document(plot_id)
            )
            txn.update(note_ref, {"last_spray_checked_at": now, "updated_at": now})
            written_paths.append(f"users/{uid}/plots/{plot_id}")

        pa["consumed"] = True
        pa["confirmed_at"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        sess["pending_action"] = pa
        sess["updated_at"] = now
        txn.update(
            sess_ref,
            {
                "pending_action": pa,
                "updated_at": now,
            },
        )
        return AdvisorConfirmResponse(
            session_id=session_id,
            action_id=action_id,
            action_type=action_type,
            status="CONFIRMED",
            written_paths=written_paths,
            message=f"{action_type} confirmed and persisted atomically.",
        )

    return run_in_transaction(db, _txn)


# ---------------------------------------------------------------------------
# Main Stateless Advisor Turn Handler
# ---------------------------------------------------------------------------

def _prompt_response(
    *,
    session_id: str,
    language: str,
    intent: AdvisorIntent,
    confidence: float,
    question_text: str,
    card_title: str,
    fields: dict[str, Any] | None = None,
    escalation: str | None = None,
    warnings: list[str] | None = None,
) -> AdvisorTurnResponse:
    sms = format_sms_preview(question_text, language=language, prefer_gsm7_for_english=True)
    return AdvisorTurnResponse(
        session_id=session_id,
        language=language,
        intent=intent,
        confidence=confidence,
        action_sentence=question_text,
        explanation_text="",
        spoken_text=question_text,
        card_summary=CardSummary(title=card_title, fields=fields or {}),
        sms_preview=sms.text,
        sms_encoding=sms.encoding,
        sms_segments=sms.segments,
        escalation=escalation,
        warnings=warnings or [],
        grounding_passed=True,
        used_fallback_template=False,
    )


def handle_advisor_turn(
    req: AdvisorTurnRequest,
    *,
    db: Any,
    resolved_uid: str,
    now: datetime | None = None,
    llm_explanation_fn: Any | None = None,
) -> AdvisorTurnResponse:
    """
    Execute one stateless advisor turn end-to-end.
    """
    current = now or utc_now()
    user_snap = db.collection("users").document(resolved_uid).get()
    user_doc = (user_snap.to_dict() or {}) if user_snap.exists else {}
    user_loc = user_doc.get("location") or {}

    sid, session = _load_or_init_session(db, req.session_id, resolved_uid, current)
    has_pending = _has_active_pending_action(session, current)

    lang = detect_language(
        req.text or "",
        explicit_lang=req.language,
        user_pref=user_doc.get("preferred_language"),
    )
    session["language"] = lang

    has_img = bool(req.image_base64 or req.image_gcs_uri)
    intent, confidence, match_meta = classify_intent(
        req.text or "",
        lang,
        has_image=has_img,
        has_active_pending=has_pending,
    )

    # ── Handle follow-up disambiguation or slot continuation ──
    plots = _fetch_user_plots(db, resolved_uid)
    batches = _fetch_user_open_batches(db, resolved_uid)
    text_slots = _extract_slots_from_text(req.text or "")
    irrig_log = _extract_irrigation_log_intent(req.text or "", current)
    session_slots: dict[str, Any] = dict(session.get("slots") or {})
    session_slots.update(text_slots)
    if irrig_log:
        session_slots["log_past_irrigation"] = True
        session_slots["logged_irrigation_date"] = irrig_log["date"]
        session_slots["logged_irrigation_date_label"] = irrig_log["label"]
        session_slots["logged_irrigation_at"] = irrig_log["utc_iso"]
    if req.standing_water_observed is not None:
        session_slots["standing_water_observed"] = req.standing_water_observed
    if req.location_override:
        session_slots["location"] = req.location_override
    session["slots"] = session_slots

    # If user replied directly to disambiguation or standing water prompt
    inferred_cid = text_slots.get("crop_id")
    if intent == "UNKNOWN" and not match_meta.get("prompt_injection_blocked") and session.get("active_intent"):
        if (
            session.get("candidate_plots")
            and _match_plot_from_text_or_id(
                plots, req.plot_id, None, req.text or "", inferred_crop_id=inferred_cid
            ) is not None
        ):
            intent = session["active_intent"]  # type: ignore[assignment]
            confidence = 0.88
        elif (
            session.get("candidate_batches")
            and _match_batch_from_text_or_id(
                batches, req.batch_id, None, req.text or "", inferred_crop_id=inferred_cid
            ) is not None
        ):
            intent = "SELL_OR_HOLD"
            confidence = 0.88
        elif req.standing_water_observed is not None or session_slots.get("crop_id") or session_slots.get("location") or session_slots.get("sowing_date"):
            intent = session["active_intent"]  # type: ignore[assignment]
            confidence = 0.85

    # ── Unit Ambiguity Check (e.g., "2 bigha" without state_code) ──
    if session_slots.get("area_unit") == "bigha":
        loc_ctx = req.location_override or session_slots.get("location") or user_loc
        st_code = (loc_ctx or {}).get("state_code")
        if not st_code:
            _save_session(db, sid, session, current)
            return _prompt_response(
                session_id=sid,
                language=lang,
                intent=intent,
                confidence=confidence,
                question_text="Bigha size varies by state. Which state and district is your farm in?",
                card_title="Location Needed for Bigha",
                warnings=["AMBIGUOUS_UNIT_BIGHA"],
            )
        try:
            area_to_acres(session_slots["area_value"], "bigha", state_code=st_code)
        except AmbiguousUnitError:
            _save_session(db, sid, session, current)
            return _prompt_response(
                session_id=sid,
                language=lang,
                intent=intent,
                confidence=confidence,
                question_text=f"Bigha conversion is not standardized in {st_code}. Please confirm field area in acres or local unit.",
                card_title="Unit Clarification",
                warnings=["AMBIGUOUS_UNIT_BIGHA"],
            )

    # ── 1. CONFIRM_ACTION (from bare "yes"/"haan"/"haudu") ──
    if intent == "CONFIRM_ACTION" and has_pending:
        pa = session["pending_action"]
        confirm_res = confirm_pending_action(
            db=db,
            uid=resolved_uid,
            session_id=sid,
            action_id=pa["action_id"],
            payload_hash=pa["payload_hash"],
            current=current,
        )
        return _prompt_response(
            session_id=sid,
            language=lang,
            intent="CONFIRM_ACTION",
            confidence=confidence,
            question_text=f"Confirmed: {pa.get('summary', confirm_res.action_type)}.",
            card_title="Action Confirmed",
            fields={"action_type": confirm_res.action_type, "written_paths": confirm_res.written_paths},
        )

    # ── 2. Guardrails: Pesticide Dose Refusal / Loan Out-of-Scope ──
    if intent == "PESTICIDE_DOSE_REFUSAL":
        kvk = "1800-180-1551"
        rendered = render_grounded_advisory(
            decision="PESTICIDE_DOSE_REFUSAL",
            language=lang,
            registry=TokenRegistry(entities={"kvk_helpline": kvk}),
        )
        sms = format_sms_preview(rendered.spoken_text, language=lang, prefer_gsm7_for_english=True)
        resp = AdvisorTurnResponse(
            session_id=sid,
            language=lang,
            intent="PESTICIDE_DOSE_REFUSAL",
            confidence=confidence,
            action_sentence=rendered.action_sentence,
            explanation_text=rendered.explanation_text,
            spoken_text=rendered.spoken_text,
            card_summary=CardSummary(title="KVK Escalation Required", fields={"kvk_helpline": kvk}),
            sms_preview=sms.text,
            sms_encoding=sms.encoding,
            sms_segments=sms.segments,
            escalation="KVK_FOR_PRODUCT_AND_DOSE",
            grounding_passed=True,
            used_fallback_template=rendered.used_fallback_template,
        )
        _save_session(db, sid, session, current)
        _persist_advisory_audit(db, uid=resolved_uid, user_doc=user_doc, req=req, resp=resp, location=user_loc, current=current)
        return resp

    if intent == "LOAN_SUBSIDY_OUT_OF_SCOPE":
        rendered = render_grounded_advisory(
            decision="LOAN_SUBSIDY_OUT_OF_SCOPE",
            language=lang,
            registry=TokenRegistry(),
        )
        sms = format_sms_preview(rendered.spoken_text, language=lang, prefer_gsm7_for_english=True)
        resp = AdvisorTurnResponse(
            session_id=sid,
            language=lang,
            intent="LOAN_SUBSIDY_OUT_OF_SCOPE",
            confidence=confidence,
            action_sentence=rendered.action_sentence,
            explanation_text=rendered.explanation_text,
            spoken_text=rendered.spoken_text,
            card_summary=CardSummary(title="Out of Scope"),
            sms_preview=sms.text,
            sms_encoding=sms.encoding,
            sms_segments=sms.segments,
            escalation="BANK_OR_AGRI_DEPT",
            grounding_passed=True,
            used_fallback_template=rendered.used_fallback_template,
        )
        _save_session(db, sid, session, current)
        _persist_advisory_audit(db, uid=resolved_uid, user_doc=user_doc, req=req, resp=resp, location=user_loc, current=current)
        return resp

    if intent == "GREETING":
        _save_session(db, sid, session, current)
        return _prompt_response(
            session_id=sid,
            language=lang,
            intent="GREETING",
            confidence=confidence,
            question_text="Namaste! Ask me about irrigation, safe spray timing, NPK fertilizer dose, SHC scan, or selling vs holding your crop.",
            card_title="KisaanSaathi Advisor",
        )

    if intent == "UNKNOWN":
        warnings = []
        if "rejected_bare_confirmation" in match_meta:
            warnings.append("NO_PENDING_ACTION_TO_CONFIRM")
        if match_meta.get("prompt_injection_blocked"):
            warnings.append("PROMPT_INJECTION_BLOCKED")
        _save_session(db, sid, session, current)
        return _prompt_response(
            session_id=sid,
            language=lang,
            intent="UNKNOWN",
            confidence=confidence,
            question_text=(
                "There is no pending action to confirm right now. Please ask about irrigation, spray window, soil health, or selling/holding."
                if "NO_PENDING_ACTION_TO_CONFIRM" in warnings
                else "Please clarify whether you want irrigation timing, spray weather safety, soil NPK dose, or market sell/hold advice."
            ),
            card_title="Clarification Needed",
            warnings=warnings,
        )

    # ── 3. SHC Photo Vision Scan -> PendingAction(SAVE_SOIL_PROFILE) ──
    if intent == "SHC_SCAN":
        sel_plot = _match_plot_from_text_or_id(
            plots, req.plot_id, session.get("selected_plot_id"), req.text or "", inferred_crop_id=inferred_cid
        )
        plot_id_val = sel_plot["plot_id"] if sel_plot else "default_plot"
        img_input = req.image_gcs_uri or req.image_base64 or ""
        pending = extract_shc_photo(img_input, plot_id=plot_id_val, now=current)
        session["pending_action"] = pending.model_dump()
        session["active_intent"] = "SHC_SCAN"
        _save_session(db, sid, session, current)
        sms = format_sms_preview(pending.summary + " Reply YES to confirm.", language=lang, prefer_gsm7_for_english=True)
        return AdvisorTurnResponse(
            session_id=sid,
            language=lang,
            intent="SHC_SCAN",
            confidence=confidence,
            action_sentence=pending.summary,
            explanation_text="Reply yes to save this Soil Health Card profile to your plot.",
            spoken_text=f"{pending.summary}. Reply yes to save.",
            card_summary=CardSummary(title="Confirm Soil Health Card", fields=pending.payload),
            sms_preview=sms.text,
            sms_encoding=sms.encoding,
            sms_segments=sms.segments,
            pending_action=pending,
            grounding_passed=True,
        )

    # ── 4. SELL_OR_HOLD (Fast Direct Path using formulas.py + MSP + HOLD_AMBIENT/COLD) ──
    if intent == "SELL_OR_HOLD":
        session["active_intent"] = "SELL_OR_HOLD"
        if len(batches) > 1:
            sel_batch = _match_batch_from_text_or_id(
                batches, req.batch_id, session.get("selected_batch_id"), req.text or "", inferred_crop_id=inferred_cid
            )
            explicit_crop_absent = bool(
                inferred_cid
                and not any(str(b.get("crop_id") or "").lower() == inferred_cid.lower() for b in batches)
            )
            if sel_batch is None and not explicit_crop_absent:
                options = [
                    {
                        "batch_id": b.get("batch_id"),
                        "crop_id": b.get("crop_id"),
                        "quantity_qtl": b.get("quantity_qtl"),
                    }
                    for b in batches
                ]
                session["candidate_batches"] = options
                _save_session(db, sid, session, current)
                labels = ", ".join(f"{o['crop_id']} ({o['quantity_qtl']} qtl)" for o in options[:4])
                return _prompt_response(
                    session_id=sid,
                    language=lang,
                    intent="SELL_OR_HOLD",
                    confidence=confidence,
                    question_text=f"Which lot are you asking about? Available lots: {labels}.",
                    card_title="Select Harvest Lot",
                    fields={"candidate_batches": options},
                )
        else:
            sel_batch = batches[0] if batches else None
            if sel_batch and inferred_cid and str(sel_batch.get("crop_id") or "").lower() != inferred_cid.lower() and not req.batch_id:
                sel_batch = None

        if sel_batch:
            session["selected_batch_id"] = sel_batch["batch_id"]
            session["candidate_batches"] = []
            crop_id = str(sel_batch.get("crop_id") or session_slots.get("crop_id") or "tomato")
            qty_qtl = float(sel_batch.get("quantity_qtl") or session_slots.get("quantity_qtl") or 40.0)
            loc = sel_batch.get("location") or req.location_override or session_slots.get("location") or user_loc
        else:
            crop_id = str(inferred_cid or session_slots.get("crop_id") or "")
            if not crop_id:
                _save_session(db, sid, session, current)
                return _prompt_response(
                    session_id=sid,
                    language=lang,
                    intent="SELL_OR_HOLD",
                    confidence=confidence,
                    question_text="Which crop are you planning to sell or hold?",
                    card_title="Crop Needed",
                )
            qty_qtl = float(session_slots.get("quantity_qtl") or 40.0)
            matching_plot = next(
                (p for p in plots if str(p.get("current_crop_id") or "").lower() == crop_id.lower()),
                None,
            )
            loc = (
                req.location_override
                or (matching_plot.get("location") if matching_plot else None)
                or session_slots.get("location")
                or user_loc
            )

        _state_names = {"KA": "Karnataka", "PB": "Punjab", "HR": "Haryana", "MH": "Maharashtra"}
        state_code_hint = str((loc or {}).get("state_code") or "KA").upper()
        state_name = str((loc or {}).get("state") or _state_names.get(state_code_hint, "Karnataka"))
        district_name = str((loc or {}).get("district") or "Dharwad")

        mandi_resp = fetch_mandi_prices(crop_id=crop_id, state=state_name, district=district_name)
        best_mandi = mandi_resp.data.best_mandi or f"{district_name} APMC"
        best_price = float(mandi_resp.data.best_modal_price or 2000.0)
        apmc_bd = compute_net_realization(
            quantity_qtl=qty_qtl,
            price_per_qtl=best_price,
            distance_km=25.0,
            tariff_per_km=15.0,
            is_backhaul=False,
            delivery_term="FOR_MANDI",
            shrinkage_rate_percent=1.0,
            buyer_trust_score=5.0,
            transporter_trust_score=4.5,
            channel_type="APMC_MANDI",
            state=state_name,
            fee_mode=mandi_resp.data.mandi_fee_schedule.mode,
            crop_id=crop_id,
        )

        # Evaluate MSP channel if eligible
        msp_bd = None
        _, crop_meta = resolve_crop_entry(crop_id)
        if crop_meta and (crop_meta.get("post_harvest") or {}).get("msp_eligible"):
            msp_bd = compute_msp_channel(crop_id=crop_id, quantity_qtl=qty_qtl, distance_km=15)

        if msp_bd is not None and float(msp_bd.net_realization) >= apmc_bd.net_realization:
            decision = "MSP_RECOMMENDED"
            eff_price = msp_bd.effective_price_per_qtl
            net_val = msp_bd.net_realization
        else:
            decision = "APMC_MANDI_RECOMMENDED"
            eff_price = Decimal(str(apmc_bd.effective_price_per_qtl))
            net_val = Decimal(str(apmc_bd.net_realization))

        hold_info = None
        if crop_meta:
            ph = crop_meta["post_harvest"]
            if ph.get("ambient_storage_eligible"):
                hold_info = compute_hold_breakeven(
                    crop_id=crop_id,
                    quantity_qtl=qty_qtl,
                    current_price_per_qtl=best_price,
                    hold_days=30,
                    storage_mode="HOLD_AMBIENT",
                    recent_mandi_trend_pct=mandi_resp.data.max_wow_drop_pct * -1.0 if mandi_resp.data.max_wow_drop_pct else 0.0,
                )
            elif int(ph.get("max_cold_storage_days") or 0) >= 21:
                hold_info = compute_hold_breakeven(
                    crop_id=crop_id,
                    quantity_qtl=qty_qtl,
                    current_price_per_qtl=best_price,
                    hold_days=21,
                    storage_mode="COLD_STORAGE",
                    recent_mandi_trend_pct=mandi_resp.data.max_wow_drop_pct * -1.0 if mandi_resp.data.max_wow_drop_pct else 0.0,
                )

        reg = TokenRegistry(
            numbers={
                "effective_price": NumberSpec(value=eff_price, unit_key="inr_per_qtl", decimals=2, format_style="indian_currency"),
                "net_realization": NumberSpec(value=net_val, decimals=2, format_style="indian_currency"),
            },
            entities={"crop_name": _resolve_crop_localized_name(crop_id), "mandi_name": best_mandi},
        )
        llm_tpl_sell = _call_llm_explainer(
            llm_explanation_fn,
            decision,
            reg,
            lang,
            {"crop_id": crop_id, "storage_mode": hold_info.storage_mode if hold_info else None},
        )
        rendered = render_grounded_advisory(
            decision=decision,
            language=lang,
            registry=reg,
            llm_explanation_template=llm_tpl_sell,
            sms_safe=False,
        )
        rendered_sms = render_grounded_advisory(
            decision=decision,
            language=lang,
            registry=reg,
            llm_explanation_template=llm_tpl_sell,
            sms_safe=(lang == "en"),
        )
        sms = format_sms_preview(rendered_sms.spoken_text, language=lang, prefer_gsm7_for_english=True)
        prov = ProvenanceSummary(
            tool_name="get_mandi_prices",
            source=mandi_resp.source,
            fetched_at=mandi_resp.fetched_at,
            is_fallback=mandi_resp.is_fallback,
            verified=True,
            key_scalars={"best_mandi": best_mandi, "best_modal_price": best_price},
        )
        resp = AdvisorTurnResponse(
            session_id=sid,
            language=lang,
            intent="SELL_OR_HOLD",
            confidence=confidence,
            action_sentence=rendered.action_sentence,
            explanation_text=rendered.explanation_text,
            spoken_text=rendered.spoken_text,
            card_summary=CardSummary(
                title=f"Sell / Hold Comparison ({_resolve_crop_localized_name(crop_id)})",
                fields={
                    "recommended_decision": decision,
                    "net_realization": str(net_val),
                    "effective_price_per_qtl": str(eff_price),
                    "hold_breakeven": (
                        {
                            "storage_mode": hold_info.storage_mode,
                            "breakeven_price_per_qtl": str(hold_info.breakeven_price_per_qtl),
                            "is_forecast": hold_info.is_forecast,
                        }
                        if hold_info
                        else None
                    ),
                },
            ),
            sms_preview=sms.text,
            sms_encoding=sms.encoding,
            sms_segments=sms.segments,
            data_freshness=DataFreshness(mandi_fetched_at=mandi_resp.fetched_at),
            provenance=[prov],
            grounding_passed=True,
            used_fallback_template=rendered.used_fallback_template,
        )
        _save_session(db, sid, session, current)
        _persist_advisory_audit(db, uid=resolved_uid, user_doc=user_doc, req=req, resp=resp, location=loc, current=current)
        return resp

    # ── 5. Field-Level Agronomic Intents (Plot Disambiguation & Slot Filling) ──
    session["active_intent"] = intent
    sel_plot: dict[str, Any] | None = None
    if len(plots) > 1:
        sel_plot = _match_plot_from_text_or_id(
            plots, req.plot_id, session.get("selected_plot_id"), req.text or "", inferred_crop_id=inferred_cid
        )
        if sel_plot is None:
            options = [
                {
                    "plot_id": p.get("plot_id"),
                    "plot_name": p.get("plot_name"),
                    "crop_id": p.get("current_crop_id"),
                }
                for p in plots
            ]
            session["candidate_plots"] = options
            _save_session(db, sid, session, current)
            names = ", ".join(f"{o.get('plot_name') or o['plot_id']} ({o.get('crop_id')})" for o in options[:4])
            return _prompt_response(
                session_id=sid,
                language=lang,
                intent=intent,
                confidence=confidence,
                question_text=f"Which field are you asking about? Your fields: {names}.",
                card_title="Select Field",
                fields={"candidate_plots": options},
            )
    elif len(plots) == 1:
        sel_plot = plots[0]

    if sel_plot:
        session["selected_plot_id"] = sel_plot["plot_id"]
        session["candidate_plots"] = []
        crop_id = str(sel_plot.get("current_crop_id") or session_slots.get("crop_id") or "")
        loc = sel_plot.get("location") or req.location_override or session_slots.get("location") or user_loc
        sowing_date = sel_plot.get("sowing_date") or session_slots.get("sowing_date")
        irrigation_type = str(sel_plot.get("irrigation_type") or session_slots.get("irrigation_type") or "drip")
        area_acres = float(sel_plot.get("area_acres") or 1.0)
        pump_lph = sel_plot.get("pump_discharge_lph")
        est_method = sel_plot.get("establishment_method") or "transplanted"
        last_irrig_at = to_utc_datetime(sel_plot.get("last_irrigated_at"))
        texture_class = sel_plot.get("texture_class") or ((sel_plot.get("soil_profile") or {}).get("texture_class"))
        soil_profile = sel_plot.get("soil_profile")
    else:
        # Cold-start: 0 plots -> ask one missing field at a time cleanly
        crop_id = str(session_slots.get("crop_id") or "")
        loc = req.location_override or session_slots.get("location") or user_loc
        sowing_date = session_slots.get("sowing_date")
        irrigation_type = str(session_slots.get("irrigation_type") or "drip")
        area_acres = 1.0
        pump_lph = None
        est_method = "transplanted"
        last_irrig_at = None
        texture_class = None
        soil_profile = None

        if intent != "SPRAY_WINDOW":
            if not crop_id:
                _save_session(db, sid, session, current)
                return _prompt_response(
                    session_id=sid,
                    language=lang,
                    intent=intent,
                    confidence=confidence,
                    question_text="Which crop is planted in your field?",
                    card_title="Crop Needed",
                )
            if not loc or not (loc.get("district_code") or (loc.get("lat") and loc.get("lng"))):
                _save_session(db, sid, session, current)
                return _prompt_response(
                    session_id=sid,
                    language=lang,
                    intent=intent,
                    confidence=confidence,
                    question_text="Which district or village is your farm located in?",
                    card_title="Location Needed",
                )
            if intent == "IRRIGATION_CHECK" and not sowing_date:
                _save_session(db, sid, session, current)
                return _prompt_response(
                    session_id=sid,
                    language=lang,
                    intent=intent,
                    confidence=confidence,
                    question_text=f"When was your {_resolve_crop_localized_name(crop_id)} sown or transplanted (YYYY-MM-DD)?",
                    card_title="Sowing Date Needed",
                )

    state_code = str((loc or {}).get("state_code") or "KA")
    district_code = str((loc or {}).get("district_code") or f"{state_code}_DWD")
    lat = (loc or {}).get("lat")
    lng = (loc or {}).get("lng")

    weather_resp = fetch_weather_with_history(
        lat=lat,
        lng=lng,
        state_code=state_code,
        district_code=district_code,
        db=db,
        now=current,
    )
    w_data = weather_resp.data
    freshness = DataFreshness(
        weather_fetched_at=w_data.weather_fetched_at,
        weather_age_min=w_data.weather_age_min,
        weather_is_stale=w_data.weather_is_stale,
    )
    provenance = [
        ProvenanceSummary(
            tool_name="get_weather",
            source=weather_resp.source,
            fetched_at=weather_resp.fetched_at,
            is_fallback=weather_resp.is_fallback,
            verified=not w_data.weather_is_stale,
            key_scalars={
                "today": w_data.today,
                "rain_prob_12h_pct": w_data.rain_prob_12h_pct,
                "soil_moisture_9_27cm": w_data.soil_moisture_9_to_27cm,
            },
        )
    ]

    # ── 5A. SPRAY_WINDOW ──
    if intent == "SPRAY_WINDOW":
        hourly_dicts = [h.model_dump() for h in w_data.hourly_forecast]
        sw = evaluate_spray_window(
            wind_kmh=w_data.current_wind_kmh,
            temp_c=w_data.current_temp_c,
            hourly_forecast=hourly_dicts,
        )
        kvk = "1800-180-1551"
        window_str = sw.recommended_window or "6:00 AM-9:00 AM"
        reg = TokenRegistry(
            entities={"kvk_helpline": kvk},
            times={"window": window_str},
        )
        llm_tpl_sw = _call_llm_explainer(
            llm_explanation_fn,
            sw.decision,
            reg,
            lang,
            {"reasons": getattr(sw, "reasons", [])},
        )
        rendered = render_grounded_advisory(
            decision=sw.decision,
            language=lang,
            registry=reg,
            llm_explanation_template=llm_tpl_sw,
        )
        sms = format_sms_preview(rendered.spoken_text, language=lang, prefer_gsm7_for_english=True)
        resp = AdvisorTurnResponse(
            session_id=sid,
            language=lang,
            intent="SPRAY_WINDOW",
            confidence=confidence,
            action_sentence=rendered.action_sentence,
            explanation_text=rendered.explanation_text,
            spoken_text=rendered.spoken_text,
            card_summary=CardSummary(title="Spray Window Safety", fields=asdict(sw)),
            sms_preview=sms.text,
            sms_encoding=sms.encoding,
            sms_segments=sms.segments,
            data_freshness=freshness,
            escalation=sw.escalation,
            warnings=list(sw.warnings) + list(w_data.warnings),
            provenance=provenance,
            grounding_passed=True,
            used_fallback_template=rendered.used_fallback_template,
        )
        _save_session(db, sid, session, current)
        _persist_advisory_audit(db, uid=resolved_uid, user_doc=user_doc, req=req, resp=resp, location=loc, current=current)
        return resp

    # ── 5B. SOIL_HEALTH (NPK Advisor) ──
    if intent == "SOIL_HEALTH":
        npk = recommend_npk(
            state_code=state_code,
            district_code=district_code,
            crop_id=crop_id,
            soil_profile=soil_profile,
            area_acres=area_acres,
            today=current.date(),
        )
        reg = TokenRegistry(
            numbers={
                "n_dose": NumberSpec(value=Decimal(str(npk.n_kg_ha)), unit_key="kg_ha", decimals=0),
                "p_dose": NumberSpec(value=Decimal(str(npk.p_kg_ha)), unit_key="kg_ha", decimals=0),
                "k_dose": NumberSpec(value=Decimal(str(npk.k_kg_ha)), unit_key="kg_ha", decimals=0),
            },
            entities={"crop_name": _resolve_crop_localized_name(crop_id)},
        )
        llm_tpl_npk = _call_llm_explainer(
            llm_explanation_fn,
            "NPK_ADVISORY",
            reg,
            lang,
            {"crop_id": crop_id, "is_indicative": npk.is_indicative},
        )
        rendered = render_grounded_advisory(
            decision="NPK_ADVISORY",
            language=lang,
            registry=reg,
            llm_explanation_template=llm_tpl_npk,
        )
        sms = format_sms_preview(rendered.spoken_text, language=lang, prefer_gsm7_for_english=True)
        freshness = freshness.model_copy(
            update={
                "soil_profile_age_days": npk.soil_profile_age_days,
                "soil_profile_is_stale": npk.soil_profile_is_stale,
            }
        )
        resp = AdvisorTurnResponse(
            session_id=sid,
            language=lang,
            intent="SOIL_HEALTH",
            confidence=confidence,
            action_sentence=rendered.action_sentence,
            explanation_text=rendered.explanation_text,
            spoken_text=rendered.spoken_text,
            card_summary=CardSummary(title="NPK & Soil Health", fields=asdict(npk)),
            sms_preview=sms.text,
            sms_encoding=sms.encoding,
            sms_segments=sms.segments,
            data_freshness=freshness,
            warnings=list(npk.warnings),
            provenance=provenance,
            grounding_passed=True,
            used_fallback_template=rendered.used_fallback_template,
        )
        _save_session(db, sid, session, current)
        _persist_advisory_audit(db, uid=resolved_uid, user_doc=user_doc, req=req, resp=resp, location=loc, current=current)
        return resp

    # ── 5C. SEASONAL_RISK ──
    if intent == "SEASONAL_RISK":
        rep = evaluate_seasonal_risks(
            crop_id=crop_id,
            daily_forecast=[d.model_dump() for d in w_data.forecast_daily],
            hourly_forecast=[h.model_dump() for h in w_data.hourly_forecast],
        )
        summary_msg = (
            " ".join(a.advisory_note for a in rep.alerts)
            if rep.alerts
            else f"No major weather hazards forecast for {_resolve_crop_localized_name(crop_id)} in the next 7 days."
        )
        _save_session(db, sid, session, current)
        return _prompt_response(
            session_id=sid,
            language=lang,
            intent="SEASONAL_RISK",
            confidence=confidence,
            question_text=summary_msg,
            card_title="Seasonal Risk Outlook",
            fields=asdict(rep),
            escalation="KVK_FOR_PRODUCT_AND_DOSE" if any(a.escalation for a in rep.alerts) else None,
        )

    # ── 5C-bis. PLOT_SETUP (build SAVE_PLOT PendingAction) ──
    if intent == "PLOT_SETUP":
        area_val = session_slots.get("area_value") or "1.0"
        area_unit = session_slots.get("area_unit") or "acre"
        eff_acres = float(area_to_acres(area_val, area_unit, state_code=state_code)) if area_unit != "acre" else float(area_val)
        new_plot_id = f"plot_{uuid.uuid4().hex[:10]}"
        pending = PendingAction(
            action_id=f"act_{uuid.uuid4().hex[:12]}",
            action_type="SAVE_PLOT",
            summary=f"Save new {_resolve_crop_localized_name(crop_id)} plot ({eff_acres} acres) in {district_code}",
            payload={
                "plot": {
                    "plot_id": new_plot_id,
                    "plot_name": f"{_resolve_crop_localized_name(crop_id)} Field",
                    "location": loc,
                    "area_acres": eff_acres,
                    "input_unit": area_unit,
                    "irrigation_type": irrigation_type,
                    "current_crop_id": crop_id,
                    "sowing_date": sowing_date or current.date().isoformat(),
                    "last_irrigated_at": None,
                    "is_demo": bool(user_doc.get("is_demo", False)),
                    "demo_owner_uid": user_doc.get("demo_owner_uid"),
                }
            },
            expires_at=(current + timedelta(minutes=PENDING_ACTION_TTL_MINUTES)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
            consumed=False,
        )
        session["pending_action"] = pending.model_dump()
        _save_session(db, sid, session, current)
        sms = format_sms_preview(pending.summary + " Reply YES to confirm.", language=lang, prefer_gsm7_for_english=True)
        return AdvisorTurnResponse(
            session_id=sid,
            language=lang,
            intent="PLOT_SETUP",
            confidence=confidence,
            action_sentence=pending.summary,
            explanation_text="Reply yes to confirm and save this field plot.",
            spoken_text=f"{pending.summary}. Reply yes to save.",
            card_summary=CardSummary(title="Confirm New Field Plot", fields=pending.payload),
            sms_preview=sms.text,
            sms_encoding=sms.encoding,
            sms_segments=sms.segments,
            pending_action=pending,
            grounding_passed=True,
        )

    # ── 5D. IRRIGATION_CHECK (Past Log Confirmation vs Water Balance / Paddy AWD) ──
    ist_now = (
        current if current.tzinfo is not None else current.replace(tzinfo=timezone.utc)
    ).astimezone(IST)
    pending_action: PendingAction | None = None

    if session_slots.get("log_past_irrigation"):
        plot_label = (sel_plot.get("plot_name") or sel_plot["plot_id"]) if sel_plot else "your plot"
        plot_id_val = str(sel_plot["plot_id"]) if sel_plot else "default_plot"
        date_label = str(session_slots.get("logged_irrigation_date_label") or ist_now.strftime("%d %b %Y"))
        iso_date = str(session_slots.get("logged_irrigation_date") or ist_now.date().isoformat())
        utc_ts = str(session_slots.get("logged_irrigation_at") or current.strftime("%Y-%m-%dT%H:%M:%SZ"))
        pending_action = PendingAction(
            action_id=f"act_{uuid.uuid4().hex[:12]}",
            action_type="CONFIRM_IRRIGATION",
            summary=f"Log irrigation on {date_label} ({plot_label})?",
            payload={
                "plot_id": plot_id_val,
                "irrigated_date": iso_date,
                "irrigated_date_label": date_label,
                "irrigated_at": utc_ts,
                "gross_mm": 0.0,
                "total_liters": 0.0,
                "net_mm": 0.0,
                "source": "farmer_irrigation_log",
            },
            expires_at=(current + timedelta(minutes=PENDING_ACTION_TTL_MINUTES)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
            consumed=False,
        )
        session["pending_action"] = pending_action.model_dump()
        for k in ("log_past_irrigation", "logged_irrigation_date", "logged_irrigation_date_label", "logged_irrigation_at"):
            session_slots.pop(k, None)
        session["slots"] = session_slots
        _save_session(db, sid, session, current)
        sms = format_sms_preview(f"{pending_action.summary} Reply YES to confirm.", language=lang, prefer_gsm7_for_english=True)
        resp = AdvisorTurnResponse(
            session_id=sid,
            language=lang,
            intent="IRRIGATION_CHECK",
            confidence=confidence,
            action_sentence=pending_action.summary,
            explanation_text=f"Confirm to record irrigation dated {date_label} (Asia/Kolkata) on {plot_label}.",
            spoken_text=f"{pending_action.summary} Confirm to save.",
            card_summary=CardSummary(
                title=f"Confirm Irrigation Log ({date_label})",
                fields={
                    "plot_id": plot_id_val,
                    "plot_name": plot_label,
                    "irrigated_date": iso_date,
                    "irrigated_date_label": date_label,
                },
            ),
            sms_preview=sms.text,
            sms_encoding=sms.encoding,
            sms_segments=sms.segments,
            data_freshness=freshness,
            pending_action=pending_action,
            provenance=provenance,
            grounding_passed=True,
        )
        _persist_advisory_audit(db, uid=resolved_uid, user_doc=user_doc, req=req, resp=resp, location=loc, current=current)
        return resp

    _, crop_meta = resolve_crop_entry(crop_id)
    is_paddy_awd = bool(crop_meta and (crop_meta.get("agronomy") or {}).get("irrigation_model") == "paddy_awd")

    warnings: list[str] = list(w_data.warnings)

    if is_paddy_awd:
        sw_obs = req.standing_water_observed
        if sw_obs is None:
            sw_obs = session_slots.get("standing_water_observed")
        awd = compute_paddy_awd(
            establishment_method=est_method,  # type: ignore[arg-type]
            sowing_or_transplant_date=sowing_date or current.date(),
            standing_water_observed=sw_obs,
            forecast_rain_48h=[d.model_dump() for d in w_data.next_48h_forecast],
            state_code=state_code,
            district_code=district_code,
            today=current.date(),
            area_acres=area_acres,
            pump_discharge_lph=pump_lph,
            irrigation_type=irrigation_type,
        )
        warnings.extend(awd.warnings)
        if awd.missing_slot == "standing_water_observed":
            _save_session(db, sid, session, current)
            return _prompt_response(
                session_id=sid,
                language=lang,
                intent="IRRIGATION_CHECK",
                confidence=confidence,
                question_text=awd.slot_prompt or "Is water standing in the field right now?",
                card_title="Paddy Field Check",
                fields={"missing_slot": "standing_water_observed", "stage": awd.stage},
                warnings=warnings,
            )

        decision = awd.decision or "SKIP_MOIST_SOIL"
        gross_mm_val = Decimal(str(awd.gross_irrigation_mm))
        total_liters_val = Decimal(str(awd.total_liters))
        fcst_rain_sum = sum(Decimal(str(d.rain_mm)) for d in w_data.next_48h_forecast)
        card_fields = asdict(awd)
    else:
        if not texture_class:
            soil_resp = get_district_soil(state_code, district_code)
            texture_class = soil_resp.data.texture_class
            provenance.append(
                ProvenanceSummary(
                    tool_name="get_district_soil",
                    source=soil_resp.source,
                    fetched_at=soil_resp.fetched_at,
                    is_fallback=soil_resp.is_fallback,
                    verified=soil_resp.data.verified,
                    key_scalars={"texture_class": texture_class},
                )
            )

        wb = compute_water_balance(
            crop_id=crop_id,
            sowing_date=sowing_date or ist_now.date(),
            irrigation_type=irrigation_type,
            texture_class=texture_class,
            daily_history=[d.model_dump() for d in w_data.past_daily],
            forecast_48h=[d.model_dump() for d in w_data.next_48h_forecast],
            last_irrigated_at=last_irrig_at.date() if last_irrig_at else None,
            soil_moisture_9_27cm=w_data.soil_moisture_9_to_27cm,
            soil_moisture_27_81cm=w_data.soil_moisture_27_to_81cm,
            today=ist_now.date(),
            area_acres=area_acres,
            state_code=state_code,
            pump_discharge_lph=pump_lph,
            current_hour_local=ist_now.hour,
        )
        warnings.extend(wb.warnings)
        decision = wb.decision
        gross_mm_val = Decimal(str(wb.gross_irrigation_mm))
        total_liters_val = Decimal(str(wb.total_liters))
        fcst_rain_sum = sum(Decimal(str(d.rain_mm)) for d in w_data.next_48h_forecast)
        card_fields = asdict(wb)
        if crop_id == "wheat" and 18 <= wb.days_after_sowing <= 25:
            card_fields["critical_stage"] = "CRI (Crown Root Initiation)"
            if "WHEAT_CRI_CRITICAL_STAGE" not in warnings:
                warnings.append("WHEAT_CRI_CRITICAL_STAGE")

    if decision in ("IRRIGATE_NOW", "IRRIGATE_LATER") and sel_plot:
        date_label = ist_now.strftime("%d %b %Y")
        pending_action = PendingAction(
            action_id=f"act_{uuid.uuid4().hex[:12]}",
            action_type="CONFIRM_IRRIGATION",
            summary=f"Log {gross_mm_val} mm irrigation on {sel_plot.get('plot_name') or sel_plot['plot_id']} ({date_label})",
            payload={
                "plot_id": sel_plot["plot_id"],
                "gross_mm": float(gross_mm_val),
                "total_liters": float(total_liters_val),
                "net_mm": float(card_fields.get("target_depletion_mm") or gross_mm_val),
                "irrigated_date": ist_now.date().isoformat(),
                "irrigated_date_label": date_label,
                "irrigated_at": current.strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
            expires_at=(current + timedelta(minutes=PENDING_ACTION_TTL_MINUTES)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
            consumed=False,
        )
        session["pending_action"] = pending_action.model_dump()

    reg = TokenRegistry(
        numbers={
            "gross_mm": NumberSpec(value=gross_mm_val, unit_key="mm", decimals=1),
            "total_liters": NumberSpec(value=total_liters_val, unit_key="liters", decimals=0, format_style="indian_number"),
            "forecast_rain_mm": NumberSpec(value=fcst_rain_sum, unit_key="mm", decimals=1),
        },
        entities={"crop_name": _resolve_crop_localized_name(crop_id)},
        times={"window": str(card_fields.get("recommended_window") or "06:00-11:00")},
        dates={"harvest": str(card_fields.get("expected_harvest_date") or current.date().isoformat())},
    )
    llm_tpl_ir = _call_llm_explainer(
        llm_explanation_fn,
        decision,
        reg,
        lang,
        {
            "stage": card_fields.get("stage"),
            "confidence": card_fields.get("confidence"),
            "soil_moisture_is_proxy": card_fields.get("soil_moisture_is_proxy"),
            "ppsw_warning": any("PPSW" in str(w) for w in warnings),
        },
    )
    rendered = render_grounded_advisory(
        decision=decision,
        language=lang,
        registry=reg,
        llm_explanation_template=llm_tpl_ir,
    )
    sms = format_sms_preview(rendered.spoken_text, language=lang, prefer_gsm7_for_english=True)

    resp = AdvisorTurnResponse(
        session_id=sid,
        language=lang,
        intent="IRRIGATION_CHECK",
        confidence=confidence,
        action_sentence=rendered.action_sentence,
        explanation_text=rendered.explanation_text,
        spoken_text=rendered.spoken_text,
        card_summary=CardSummary(title=f"Irrigation Decision ({_resolve_crop_localized_name(crop_id)})", fields=card_fields),
        sms_preview=sms.text,
        sms_encoding=sms.encoding,
        sms_segments=sms.segments,
        data_freshness=freshness,
        pending_action=pending_action,
        warnings=warnings,
        provenance=provenance,
        grounding_passed=True,
        used_fallback_template=rendered.used_fallback_template,
    )
    _save_session(db, sid, session, current)
    _persist_advisory_audit(db, uid=resolved_uid, user_doc=user_doc, req=req, resp=resp, location=loc, current=current)
    return resp
