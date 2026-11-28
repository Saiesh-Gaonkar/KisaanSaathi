"""
soil_tools.py — Multi-Region District SHC Lookup & SHC Photo Vision Tool (Phase 2.5C).

Capabilities:
  - get_district_soil(state_code, district_code): stateless regional SHC defaults with provenance
  - extract_shc_photo(image_bytes_or_gcs_uri): structured gemini-3.5-flash-lite OCR extraction
    returning PendingAction(action_type="SAVE_SOIL_PROFILE", 5-min expiry, SHA-256 hash).
    Never writes directly to Firestore.
"""

from __future__ import annotations

import base64
import uuid
from datetime import datetime, timedelta
from typing import Any, Literal

from google.genai import types
from pydantic import BaseModel, Field

from app.advisor.schemas import PendingAction
from app.config import settings
from app.region_loader import get_district_soil_defaults
from app.schemas import ToolResponse
from app.transactions import utc_now

SHC_CONFIRMATION_TTL_MINUTES = 5


class DistrictSoilData(BaseModel):
    state_code: str
    district_code: str
    district: str
    soil_type: str
    texture_class: str
    ph: float
    ec_ds_m: float
    oc_pct: float
    n_kg_ha: float
    p_kg_ha: float
    k_kg_ha: float
    s_ppm: float | None = None
    zn_ppm: float | None = None
    fe_ppm: float | None = None
    b_ppm: float | None = None
    mn_ppm: float | None = None
    cu_ppm: float | None = None
    source: str
    year: int
    verified: bool
    is_indicative: bool


class ShcExtractedProfile(BaseModel):
    """Structured schema for Gemini Vision Soil Health Card (SHC) extraction."""

    sample_id: str | None = None
    district: str | None = None
    soil_type: Literal["black_cotton", "alluvial", "red_loamy"] | None = None
    texture_class: Literal["sandy", "sandy_loam", "loam", "clay_loam", "clay"] | None = None
    ph: float | None = Field(default=None, ge=0.0, le=14.0)
    ec_ds_m: float | None = Field(default=None, ge=0.0)
    oc_pct: float | None = Field(default=None, ge=0.0)
    n_kg_ha: float | None = Field(default=None, ge=0.0)
    p_kg_ha: float | None = Field(default=None, ge=0.0)
    k_kg_ha: float | None = Field(default=None, ge=0.0)
    s_ppm: float | None = Field(default=None, ge=0.0)
    zn_ppm: float | None = Field(default=None, ge=0.0)
    fe_ppm: float | None = Field(default=None, ge=0.0)
    b_ppm: float | None = Field(default=None, ge=0.0)
    mn_ppm: float | None = Field(default=None, ge=0.0)
    cu_ppm: float | None = Field(default=None, ge=0.0)
    test_date: str | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


def get_district_soil(
    state_code: str,
    district_code: str,
) -> ToolResponse[DistrictSoilData]:
    """
    Stateless district-level Soil Health Card (SHC) default lookup with provenance.
    """
    st_upper = state_code.strip().upper()
    dc_upper = district_code.strip().upper()
    entry = get_district_soil_defaults(st_upper, dc_upper)
    if not entry:
        raise ValueError(f"District '{dc_upper}' not found in data/regions/{st_upper}/shc_defaults.json")

    verified = bool(entry.get("verified", False))
    source = str(entry.get("source") or f"SHC District Baseline ({st_upper})")
    year = int(entry.get("year") or 2025)

    return ToolResponse[DistrictSoilData](
        tool_name="get_district_soil",
        source=source,
        fetched_at=utc_now().strftime("%Y-%m-%dT%H:%M:%SZ"),
        is_fallback=not verified,
        attribution=source,
        data=DistrictSoilData(
            state_code=st_upper,
            district_code=dc_upper,
            district=str(entry.get("district") or dc_upper),
            soil_type=str(entry["soil_type"]),
            texture_class=str(entry["texture_class"]),
            ph=float(entry["ph"]),
            ec_ds_m=float(entry["ec_ds_m"]),
            oc_pct=float(entry["oc_pct"]),
            n_kg_ha=float(entry["n_kg_ha"]),
            p_kg_ha=float(entry["p_kg_ha"]),
            k_kg_ha=float(entry["k_kg_ha"]),
            s_ppm=entry.get("s_ppm"),
            zn_ppm=entry.get("zn_ppm"),
            fe_ppm=entry.get("fe_ppm"),
            b_ppm=entry.get("b_ppm"),
            mn_ppm=entry.get("mn_ppm"),
            cu_ppm=entry.get("cu_ppm"),
            source=source,
            year=year,
            verified=verified,
            is_indicative=not verified,
        ),
    )


def _extract_usage_counts(response: Any) -> dict[str, int]:
    meta = getattr(response, "usage_metadata", None)
    if meta is None:
        return {
            "prompt_token_count": 0,
            "thoughts_token_count": 0,
            "candidates_token_count": 0,
            "total_token_count": 0,
        }
    prompt = int(getattr(meta, "prompt_token_count", 0) or 0)
    thoughts = int(getattr(meta, "thoughts_token_count", 0) or 0)
    candidates = int(getattr(meta, "candidates_token_count", 0) or 0)
    total = int(getattr(meta, "total_token_count", 0) or (prompt + thoughts + candidates))
    return {
        "prompt_token_count": prompt,
        "thoughts_token_count": thoughts,
        "candidates_token_count": candidates,
        "total_token_count": total,
    }


def _extract_shc_with_gemini(
    image_bytes_or_gcs_uri: bytes | str,
    *,
    mime_type: str = "image/jpeg",
    usage_out: dict[str, int] | None = None,
) -> ShcExtractedProfile:
    prompt = (
        "You are an OCR parser for Government of India Soil Health Cards (SHC).\n"
        "Extract numeric soil parameters accurately with units matching:\n"
        "- ph (0-14), ec_ds_m (dS/m), oc_pct (%)\n"
        "- n_kg_ha, p_kg_ha, k_kg_ha (kg/ha)\n"
        "- s_ppm, zn_ppm, fe_ppm, b_ppm, mn_ppm, cu_ppm (ppm)\n"
        "- soil_type (black_cotton | alluvial | red_loamy), texture_class (sandy | sandy_loam | loam | clay_loam | clay)\n"
        "Leave unreadable fields as null. Set confidence between 0.0 and 1.0."
    )

    parts: list[Any] = [prompt]
    if isinstance(image_bytes_or_gcs_uri, (bytes, bytearray)):
        parts.append(types.Part.from_bytes(data=bytes(image_bytes_or_gcs_uri), mime_type=mime_type))
    elif isinstance(image_bytes_or_gcs_uri, str):
        val = image_bytes_or_gcs_uri.strip()
        if val.startswith(("gs://", "https://", "http://")):
            parts.append(types.Part.from_uri(file_uri=val, mime_type=mime_type))
        else:
            raw = base64.b64decode(val.split(",", 1)[1] if "," in val else val)
            parts.append(types.Part.from_bytes(data=raw, mime_type=mime_type))
    else:
        raise ValueError("image_bytes_or_gcs_uri must be bytes or GCS URI/base64 string")

    client = settings.get_genai_client()
    response = client.models.generate_content(
        model=settings.GEMINI_MODEL,
        contents=parts,
        config=types.GenerateContentConfig(
            temperature=0.1,
            max_output_tokens=300,
            thinking_config=settings.build_thinking_config("minimal"),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            response_mime_type="application/json",
            response_schema=ShcExtractedProfile,
        ),
    )
    if usage_out is not None:
        usage_out.update(_extract_usage_counts(response))
    return ShcExtractedProfile.model_validate_json(response.text)


def extract_shc_photo(
    image_bytes_or_gcs_uri: bytes | str,
    *,
    mime_type: str = "image/jpeg",
    plot_id: str | None = None,
    extractor_override: ShcExtractedProfile | dict[str, Any] | None = None,
    now: datetime | None = None,
    usage_out: dict[str, int] | None = None,
) -> PendingAction:
    """
    Extract structured Soil Health Card metrics via gemini-3.5-flash-lite and return
    a single-use PendingAction (`action_type="SAVE_SOIL_PROFILE"`, 5-minute TTL, SHA-256 hash).

    NEVER writes directly to Firestore.
    """
    if extractor_override is not None:
        extracted = (
            extractor_override
            if isinstance(extractor_override, ShcExtractedProfile)
            else ShcExtractedProfile.model_validate(extractor_override)
        )
    else:
        extracted = _extract_shc_with_gemini(
            image_bytes_or_gcs_uri, mime_type=mime_type, usage_out=usage_out
        )

    current = now or utc_now()
    expires_at = (current + timedelta(minutes=SHC_CONFIRMATION_TTL_MINUTES)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )

    soil_payload = extracted.model_dump(exclude_none=True)
    soil_payload["source"] = "shc_photo_ocr"
    soil_payload["verified"] = True
    soil_payload["extracted_at"] = current.strftime("%Y-%m-%dT%H:%M:%SZ")

    payload: dict[str, Any] = {
        "plot_id": plot_id,
        "soil_profile": soil_payload,
        "confidence": extracted.confidence,
        "model": settings.GEMINI_MODEL,
    }

    summary_parts: list[str] = []
    if extracted.ph is not None:
        summary_parts.append(f"pH {extracted.ph}")
    if extracted.n_kg_ha is not None:
        summary_parts.append(f"N {extracted.n_kg_ha} kg/ha")
    if extracted.p_kg_ha is not None:
        summary_parts.append(f"P {extracted.p_kg_ha} kg/ha")
    if extracted.k_kg_ha is not None:
        summary_parts.append(f"K {extracted.k_kg_ha} kg/ha")
    summary_text = (
        "Save extracted Soil Health Card (" + ", ".join(summary_parts) + ")"
        if summary_parts
        else "Save extracted Soil Health Card profile"
    )

    return PendingAction(
        action_id=f"act_{uuid.uuid4().hex[:12]}",
        action_type="SAVE_SOIL_PROFILE",
        summary=summary_text,
        payload=payload,
        expires_at=expires_at,
        consumed=False,
    )
