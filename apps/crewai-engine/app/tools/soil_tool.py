"""
soil_tool.py — Shared Typed Soil Profile Tool.

Spec Section 2.2 Priority Order:
  1. User Plot SHC card override (users/{user_id}/plots/{plot_id}.soil_profile)
  2. Live ISRIC SoilGrids REST API (rest.isric.org, 4s timeout) merged with district NPK
  3. District SHC 12-param baseline JSON (data/district_soil_health.json)
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from app.schemas import SoilProfileData, ToolResponse

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
ISRIC_SOILGRIDS_URL = "https://rest.isric.org/soilgrids/v2.0/properties/query"
SOIL_TIMEOUT_SECONDS = 4.0

DISTRICT_ANCHORS = {
    "Dharwad": (15.4589, 75.0078),
    "Belagavi": (15.8497, 74.4977),
    "Kolar": (13.1367, 78.1292),
    "Bengaluru": (12.9716, 77.5946),
    "Gadag": (15.4315, 75.6355),
    "Haveri": (14.7951, 75.3991),
    "Koppal": (15.3456, 76.1543),
    "Hassan": (13.0068, 76.0996),
}


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_soil_cache() -> dict[str, Any]:
    with open(DATA_DIR / "district_soil_health.json", encoding="utf-8") as f:
        return json.load(f)


def _resolve_district(
    lat: float | None,
    lng: float | None,
    district: str | None,
) -> tuple[str, dict[str, Any]]:
    cache = _load_soil_cache()
    districts: dict[str, dict[str, Any]] = cache.get("districts", {})

    if district:
        norm = district.strip().lower()
        for name, entry in districts.items():
            if name.lower() == norm or norm in name.lower():
                return name, entry

    if lat is not None and lng is not None:
        nearest = min(
            DISTRICT_ANCHORS.keys(),
            key=lambda name: math.hypot(
                DISTRICT_ANCHORS[name][0] - float(lat),
                DISTRICT_ANCHORS[name][1] - float(lng),
            ),
        )
        if nearest in districts:
            return nearest, districts[nearest]

    default_name = "Dharwad" if "Dharwad" in districts else next(iter(districts.keys()))
    return default_name, districts[default_name]


def _classify_texture(clay_pct: float | None, sand_pct: float | None) -> str | None:
    if clay_pct is None or sand_pct is None:
        return None
    if clay_pct >= 40.0:
        return "Clay"
    if clay_pct >= 27.0 and sand_pct <= 45.0:
        return "Clay Loam"
    if sand_pct >= 52.0:
        return "Sandy Loam"
    return "Loam"


def _try_plot_override(user_id: str | None, plot_id: str | None) -> dict[str, Any] | None:
    if not user_id or not plot_id:
        return None
    try:
        from app.firebase_client import get_firestore_client

        db = get_firestore_client()
        snap = (
            db.collection("users")
            .document(user_id)
            .collection("plots")
            .document(plot_id)
            .get()
        )
        if snap.exists:
            data = snap.to_dict() or {}
            sp = data.get("soil_profile")
            if isinstance(sp, dict) and sp:
                return sp
    except Exception:
        return None
    return None


def fetch_soil_profile(
    lat: float | None = None,
    lng: float | None = None,
    district: str = "Dharwad",
    user_id: str | None = None,
    plot_id: str | None = None,
) -> ToolResponse[SoilProfileData]:
    """
    Resolve soil profile following Section 2.2 priority:
      1. Plot SHC override -> 2. ISRIC SoilGrids REST API -> 3. District SHC JSON.
    """
    resolved_district, baseline = _resolve_district(lat, lng, district)
    anchor_lat, anchor_lng = DISTRICT_ANCHORS.get(resolved_district, (15.4589, 75.0078))
    target_lat = float(lat if lat is not None else anchor_lat)
    target_lng = float(lng if lng is not None else anchor_lng)

    # ── Priority 1: Plot SHC override ──
    override = _try_plot_override(user_id, plot_id)
    if override:
        return ToolResponse[SoilProfileData](
            tool_name="get_soil_profile",
            source="user_plot_shc_override",
            fetched_at=_now_utc_iso(),
            is_fallback=False,
            attribution="Farmer Soil Health Card (SHC) plot override",
            data=SoilProfileData(
                lat=round(target_lat, 6),
                lng=round(target_lng, 6),
                district=resolved_district,
                soil_type=str(override.get("soil_type") or baseline["soil_type"]),
                texture=str(override.get("texture") or baseline["texture"]),
                ph=float(override.get("ph", baseline["ph"])),
                ec_ds_m=float(override.get("ec", override.get("ec_ds_m", baseline["ec_ds_m"]))),
                oc_pct=float(override.get("oc", override.get("oc_pct", baseline["oc_pct"]))),
                n_kg_ha=float(override.get("n", override.get("n_kg_ha", baseline["n_kg_ha"]))),
                p_kg_ha=float(override.get("p", override.get("p_kg_ha", baseline["p_kg_ha"]))),
                k_kg_ha=float(override.get("k", override.get("k_kg_ha", baseline["k_kg_ha"]))),
                s_ppm=baseline.get("s_ppm"),
                zn_ppm=baseline.get("zn_ppm"),
                fe_ppm=baseline.get("fe_ppm"),
                b_ppm=baseline.get("b_ppm"),
                mn_ppm=baseline.get("mn_ppm"),
                cu_ppm=baseline.get("cu_ppm"),
                plot_id=plot_id,
            ),
        )

    # ── Priority 2: ISRIC SoilGrids REST API ──
    try:
        resp = httpx.get(
            ISRIC_SOILGRIDS_URL,
            params=[
                ("lat", target_lat),
                ("lon", target_lng),
                ("property", "phh2o"),
                ("property", "soc"),
                ("property", "clay"),
                ("property", "sand"),
                ("depth", "0-5cm"),
                ("value", "mean"),
            ],
            timeout=SOIL_TIMEOUT_SECONDS,
        )
        if resp.status_code == 200:
            layers = resp.json().get("properties", {}).get("layers", [])
            parsed_vals: dict[str, float] = {}
            for layer in layers:
                prop_name = layer.get("name")
                depths = layer.get("depths", [])
                if prop_name and depths:
                    mean_val = depths[0].get("values", {}).get("mean")
                    if isinstance(mean_val, (int, float)):
                        parsed_vals[prop_name] = float(mean_val)

            if "phh2o" in parsed_vals or "soc" in parsed_vals:
                ph_val = round(parsed_vals["phh2o"] / 10.0, 2) if "phh2o" in parsed_vals else float(baseline["ph"])
                oc_val = round(parsed_vals["soc"] / 100.0, 2) if "soc" in parsed_vals else float(baseline["oc_pct"])
                clay_pct = parsed_vals["clay"] / 10.0 if "clay" in parsed_vals else None
                sand_pct = parsed_vals["sand"] / 10.0 if "sand" in parsed_vals else None
                texture = _classify_texture(clay_pct, sand_pct) or str(baseline["texture"])

                return ToolResponse[SoilProfileData](
                    tool_name="get_soil_profile",
                    source="isric_soilgrids_live",
                    fetched_at=_now_utc_iso(),
                    is_fallback=False,
                    attribution="ISRIC SoilGrids v2.0 (CC-BY 4.0) merged with Karnataka SHC NPK baselines",
                    data=SoilProfileData(
                        lat=round(target_lat, 6),
                        lng=round(target_lng, 6),
                        district=resolved_district,
                        soil_type=str(baseline["soil_type"]),
                        texture=texture,
                        ph=ph_val,
                        ec_ds_m=float(baseline["ec_ds_m"]),
                        oc_pct=oc_val,
                        n_kg_ha=float(baseline["n_kg_ha"]),
                        p_kg_ha=float(baseline["p_kg_ha"]),
                        k_kg_ha=float(baseline["k_kg_ha"]),
                        s_ppm=baseline.get("s_ppm"),
                        zn_ppm=baseline.get("zn_ppm"),
                        fe_ppm=baseline.get("fe_ppm"),
                        b_ppm=baseline.get("b_ppm"),
                        mn_ppm=baseline.get("mn_ppm"),
                        cu_ppm=baseline.get("cu_ppm"),
                        plot_id=plot_id,
                    ),
                )
    except Exception:
        pass  # Fall through cleanly to district SHC JSON

    # ── Priority 3: District SHC JSON Fallback ──
    return ToolResponse[SoilProfileData](
        tool_name="get_soil_profile",
        source="district_soil_health_fallback",
        fetched_at=_now_utc_iso(),
        is_fallback=True,
        attribution="Karnataka Soil Health Card (SHC) 12-parameter district baseline",
        data=SoilProfileData(
            lat=round(target_lat, 6),
            lng=round(target_lng, 6),
            district=resolved_district,
            soil_type=str(baseline["soil_type"]),
            texture=str(baseline["texture"]),
            ph=float(baseline["ph"]),
            ec_ds_m=float(baseline["ec_ds_m"]),
            oc_pct=float(baseline["oc_pct"]),
            n_kg_ha=float(baseline["n_kg_ha"]),
            p_kg_ha=float(baseline["p_kg_ha"]),
            k_kg_ha=float(baseline["k_kg_ha"]),
            s_ppm=baseline.get("s_ppm"),
            zn_ppm=baseline.get("zn_ppm"),
            fe_ppm=baseline.get("fe_ppm"),
            b_ppm=baseline.get("b_ppm"),
            mn_ppm=baseline.get("mn_ppm"),
            cu_ppm=baseline.get("cu_ppm"),
            plot_id=plot_id,
        ),
    )
