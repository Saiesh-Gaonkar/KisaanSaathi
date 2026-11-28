"""
disease_tool.py — Multimodal Leaf Disease Diagnosis with Strict Guardrails.

Spec Section 2.2:
  1. Classifier (gemini-3.5-flash-lite) outputs ONLY crop_id, disease_label (enum from
     crop_catalog.json), confidence (0.0-1.0), and severity.
  2. Confidence Threshold (< 0.70): Reject diagnosis, do NOT suggest chemicals,
     emit mandatory KVK escalation.
  3. Curated Treatment Library Only: Never let LLM invent pesticide names or dosages;
     look up disease_label in data/treatment_library.json.
  4. Rain Spray Guard: Calls get_weather; if rain_prob_12h_pct > 60%, instructs farmer
     NOT to spray today.
  5. Always appends mandatory KVK advisory.
"""

from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from google.genai import types

from app.config import settings
from app.schemas import CropDiseaseClassification, LeafDiagnosisData, ToolResponse
from app.tools.weather_tool import fetch_weather

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
CONFIDENCE_THRESHOLD = 0.70
RAIN_PROB_SPRAY_BLOCK_PCT = 60.0
KVK_ADVISORY = (
    "Consult your local Krishi Vigyan Kendra (KVK) or Taluk Agriculture Officer "
    "before chemical application."
)

LOW_CONFIDENCE_ADVICE = {
    "en": (
        "Image confidence is below 70% ({conf_pct}%). No chemical treatment is recommended. "
        "Please capture a clearer close-up photo in natural daylight and consult your local "
        "Krishi Vigyan Kendra (KVK) or Taluk Agriculture Officer."
    ),
    "kn": (
        "ಚಿತ್ರದ ಸ್ಪಷ್ಟತೆ 70% ಕ್ಕಿಂತ ಕಡಿಮೆ ಇದೆ ({conf_pct}%). ಯಾವುದೇ ರಾಸಾಯನಿಕ ಔಷಧವನ್ನು ಶಿಫಾರಸು ಮಾಡಲಾಗುವುದಿಲ್ಲ. "
        "ದಯವಿಟ್ಟು ಹಗಲಿನ ಬೆಳಕಿನಲ್ಲಿ ಸ್ಪಷ್ಟ ಫೋಟೋ ತೆಗೆಯಿರಿ ಮತ್ತು ನಿಮ್ಮ ಹತ್ತಿರದ ಕೃಷಿ ವಿಜ್ಞಾನ ಕೇಂದ್ರ (KVK) ಅಥವಾ ತಾಲ್ಲೂಕು ಕೃಷಿ ಅಧಿಕಾರಿಯನ್ನು ಸಂಪರ್ಕಿಸಿ."
    ),
    "hi": (
        "फोटो की स्पष्टता 70% से कम है ({conf_pct}%)। कोई रासायनिक दवा की सलाह नहीं दी जा रही है। "
        "कृपया दिन के उजाले में साफ फोटो लें और अपने स्थानीय कृषि विज्ञान केंद्र (KVK) या कृषि अधिकारी से संपर्क करें।"
    ),
    "mr": (
        "फोटोची स्पष्टता 70% पेक्षा कमी आहे ({conf_pct}%)। कोणतेही रासायनिक औषध सुचवले जात नाही. "
        "कृपया दिवसाच्या प्रकाशात स्पष्ट फोटो काढा आणि आपल्या स्थानिक कृषी विज्ञान केंद्र (KVK) किंवा कृषी अधिकाऱ्याचा सल्ला घ्या."
    ),
}

RAIN_SPRAY_WARNING = {
    "en": "DO NOT SPRAY TODAY: {rain_prob:.0f}% rain probability within the next 12 hours may wash away treatment. ",
    "kn": "ಇಂದು ಸಿಂಪಡಿಸಬೇಡಿ: ಮುಂದಿನ 12 ಗಂಟೆಗಳಲ್ಲಿ {rain_prob:.0f}% ಮಳೆ ಸಾಧ್ಯತೆ ಇರುವುದರಿಂದ ಔಷಧಿ ತೊಳೆದುಹೋಗಬಹುದು. ",
    "hi": "आज छिड़काव न करें: अगले 12 घंटों में {rain_prob:.0f}% बारिश की संभावना से दवा धुल सकती है। ",
    "mr": "आज फवारणी करू नका: पुढील 12 तासांत {rain_prob:.0f}% पावसाची शक्यता असल्याने औषध वाहून जाऊ शकते. ",
}


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_crop_catalog() -> dict[str, Any]:
    with open(DATA_DIR / "crop_catalog.json", encoding="utf-8") as f:
        return json.load(f)


def _load_treatment_library() -> dict[str, Any]:
    with open(DATA_DIR / "treatment_library.json", encoding="utf-8") as f:
        return json.load(f)


def _classify_leaf_with_gemini(
    image_bytes: bytes | None,
    image_gcs_uri: str | None,
    mime_type: str,
    crop_hint: str | None,
) -> CropDiseaseClassification:
    catalog = _load_crop_catalog()
    allowed_labels_text = "\n".join(
        f"- {cid}: {', '.join(meta['agronomy']['disease_labels'])}"
        for cid, meta in catalog.items()
    )

    prompt = (
        "You are a plant pathology image classifier for Indian agriculture.\n"
        "Classify the crop leaf image into ONLY one allowed crop_id and one matching disease_label.\n"
        "Do NOT prescribe pesticides or treatments.\n"
        f"Crop hint (if provided by farmer): {crop_hint or 'none'}\n"
        f"Allowed crop_id -> disease_label enums:\n{allowed_labels_text}\n"
        "Return honest confidence between 0.0 and 1.0 (use < 0.70 if blurry, dark, or uncertain)."
    )

    parts: list[Any] = [prompt]
    if image_bytes:
        parts.append(types.Part.from_bytes(data=image_bytes, mime_type=mime_type))
    elif image_gcs_uri:
        parts.append(types.Part.from_uri(file_uri=image_gcs_uri, mime_type=mime_type))
    else:
        raise ValueError("Either image_base64/image_bytes or image_gcs_uri must be provided.")

    client = settings.get_genai_client()
    response = client.models.generate_content(
        model=settings.GEMINI_MODEL,
        contents=parts,
        config=types.GenerateContentConfig(
            temperature=0.1,
            response_mime_type="application/json",
            response_schema=CropDiseaseClassification,
        ),
    )
    return CropDiseaseClassification.model_validate_json(response.text)


def run_diagnose_leaf(
    image_base64: str | None = None,
    image_bytes: bytes | None = None,
    image_gcs_uri: str | None = None,
    mime_type: str = "image/jpeg",
    crop_hint: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    district: str = "Dharwad",
    classifier_override: CropDiseaseClassification | None = None,
) -> ToolResponse[LeafDiagnosisData]:
    """
    Diagnose leaf photo using multimodal classifier + curated ICAR treatment library + Rain Spray Guard.
    """
    catalog = _load_crop_catalog()
    library = _load_treatment_library()
    treatments = library.get("treatments", {})

    source = "gemini_vision_curated_library"
    is_fallback = False

    try:
        if classifier_override is not None:
            clf = classifier_override
            source = "curated_classifier_override"
        else:
            raw_bytes = image_bytes
            if raw_bytes is None and image_base64:
                raw_bytes = base64.b64decode(image_base64)
            clf = _classify_leaf_with_gemini(raw_bytes, image_gcs_uri, mime_type, crop_hint)
    except Exception:
        # Graceful abstain fallback if vision API is unavailable or image unreadable
        fallback_crop = crop_hint if crop_hint in catalog else "tomato"
        clf = CropDiseaseClassification(
            crop_id=fallback_crop,  # type: ignore[arg-type]
            disease_label="unknown",
            confidence=0.0,
            severity="unknown",
        )
        source = "vision_unavailable_kvk_abstain"
        is_fallback = True

    allowed_for_crop = set(catalog.get(clf.crop_id, {}).get("agronomy", {}).get("disease_labels", []))
    label_valid = clf.disease_label in allowed_for_crop and clf.disease_label in treatments

    # ── Guardrail 1: Confidence threshold (< 0.70) or unknown/mismatched label ──
    if clf.confidence < CONFIDENCE_THRESHOLD or not label_valid:
        conf_pct = round(clf.confidence * 100.0, 1)
        localized = {
            lang: tpl.format(conf_pct=conf_pct)
            for lang, tpl in LOW_CONFIDENCE_ADVICE.items()
        }
        return ToolResponse[LeafDiagnosisData](
            tool_name="diagnose_leaf",
            source=source,
            fetched_at=_now_utc_iso(),
            is_fallback=is_fallback,
            attribution=library.get("source"),
            data=LeafDiagnosisData(
                crop_id=clf.crop_id,
                disease_label=clf.disease_label if label_valid else "unknown",
                confidence=round(clf.confidence, 3),
                severity=clf.severity,
                treatment_id=None,
                chemical_active=None,
                dosage=None,
                phi_days=None,
                cultural_controls=[],
                spray_weather_checked=False,
                spray_safe_now=None,
                rain_prob_12h_pct=None,
                escalated_to_kvk=True,
                kvk_advisory=KVK_ADVISORY,
                localized_advice=localized,
            ),
        )

    # ── Guardrail 2: Curated Treatment Library Lookup Only ──
    trt = treatments[clf.disease_label]
    spray_rain_sensitive = bool(trt.get("spray_rain_sensitive", False))
    spray_weather_checked = False
    spray_safe_now: bool | None = None
    rain_prob_12h: float | None = None

    localized = dict(trt.get("localized_summary", {}))

    # ── Guardrail 3: Rain Spray Guard (> 60% rain prob in 12h) ──
    if spray_rain_sensitive:
        weather_resp = fetch_weather(lat=lat, lng=lng, district=district, days=1)
        spray_weather_checked = True
        rain_prob_12h = float(weather_resp.data.rain_prob_12h_pct)
        spray_safe_now = rain_prob_12h <= RAIN_PROB_SPRAY_BLOCK_PCT
        if not spray_safe_now:
            for lang, warn_tpl in RAIN_SPRAY_WARNING.items():
                prefix = warn_tpl.format(rain_prob=rain_prob_12h)
                localized[lang] = prefix + localized.get(lang, "")

    return ToolResponse[LeafDiagnosisData](
        tool_name="diagnose_leaf",
        source=source,
        fetched_at=_now_utc_iso(),
        is_fallback=is_fallback,
        attribution=library.get("source"),
        data=LeafDiagnosisData(
            crop_id=clf.crop_id,
            disease_label=clf.disease_label,
            confidence=round(clf.confidence, 3),
            severity=clf.severity,
            treatment_id=str(trt["treatment_id"]),
            chemical_active=str(trt["chemical_active"]),
            dosage=str(trt["dosage"]),
            phi_days=int(trt["phi_days"]),
            cultural_controls=list(trt.get("cultural_controls", [])),
            spray_weather_checked=spray_weather_checked,
            spray_safe_now=spray_safe_now,
            rain_prob_12h_pct=rain_prob_12h,
            escalated_to_kvk=False,
            kvk_advisory=KVK_ADVISORY,
            localized_advice=localized,
        ),
    )
