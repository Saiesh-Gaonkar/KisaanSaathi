"""
region_loader.py — Multi-region data loader (Phase 2.5A).

Loads config.json, shc_defaults.json, npk_recommendations.json,
and weather_fallback.json from data/regions/{state_code}/.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SUPPORTED_STATES = ("KA", "PB", "HR", "MH")


class RegionNotFoundError(ValueError):
    """Raised when a state_code has no data/regions/{state_code}/ directory."""
    pass


def _region_dir(state_code: str) -> Path:
    """Return the path to data/regions/{state_code}/; raise if missing."""
    state_upper = state_code.strip().upper()
    d = DATA_DIR / "regions" / state_upper
    if not d.is_dir():
        raise RegionNotFoundError(
            f"No region data found for state_code='{state_upper}'. "
            f"Available: {list(SUPPORTED_STATES)}. "
            f"Expected directory: {d}"
        )
    return d


def _load_json(path: Path) -> dict[str, Any]:
    """Load a JSON file, returning empty dict if missing."""
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

@lru_cache(maxsize=8)
def load_region_config(state_code: str) -> dict[str, Any]:
    """Load data/regions/{state_code}/config.json."""
    return _load_json(_region_dir(state_code) / "config.json")


@lru_cache(maxsize=8)
def load_shc_defaults(state_code: str) -> dict[str, Any]:
    """Load data/regions/{state_code}/shc_defaults.json."""
    return _load_json(_region_dir(state_code) / "shc_defaults.json")


def get_district_soil_defaults(
    state_code: str, district_code: str
) -> dict[str, Any] | None:
    """
    Get SHC default profile for a specific district.

    Returns None if district_code not found in that state's shc_defaults.
    """
    defaults = load_shc_defaults(state_code)
    return defaults.get(district_code)


@lru_cache(maxsize=8)
def load_npk_recommendations(state_code: str) -> dict[str, Any]:
    """Load data/regions/{state_code}/npk_recommendations.json."""
    return _load_json(_region_dir(state_code) / "npk_recommendations.json")


def get_npk_recommendation(
    state_code: str, crop_id: str, nutrient_class: str
) -> dict[str, Any] | None:
    """
    Get NPK dose recommendation for (crop_id, nutrient_class) in a state.

    Args:
        state_code: 'KA', 'PB', 'HR', or 'MH'.
        crop_id: e.g. 'wheat', 'paddy'.
        nutrient_class: 'low', 'medium', or 'high'.

    Returns:
        Dict with n_kg_ha, p_kg_ha, k_kg_ha, source, year, verified.
        None if no recommendation exists for this combo.
    """
    recs = load_npk_recommendations(state_code)
    crop_recs = recs.get(crop_id)
    if not crop_recs:
        return None
    return crop_recs.get(nutrient_class)


@lru_cache(maxsize=8)
def load_weather_fallback(state_code: str) -> dict[str, Any]:
    """Load data/regions/{state_code}/weather_fallback.json."""
    return _load_json(_region_dir(state_code) / "weather_fallback.json")


def get_weather_fallback_profile(
    state_code: str, district_code: str, season: str
) -> dict[str, Any] | None:
    """
    Get fallback weather profile for a district and season.

    Args:
        state_code: 'KA', 'PB', 'HR', or 'MH'.
        district_code: e.g. 'KA_DWD', 'PB_LDH'.
        season: 'kharif', 'rabi', or 'summer'.

    Returns:
        Dict with avg_rain_mm_month, avg_temp_max_c, etc., or None.
    """
    fallback = load_weather_fallback(state_code)
    district_data = fallback.get(district_code)
    if not district_data:
        return None
    return district_data.get(season)


def get_ppsw_dates(state_code: str, year: int | None = None) -> dict[str, Any] | None:
    """
    Get Punjab PPSW Act transplanting dates from PB/config.json.
    Returns None if state_code is not 'PB' or no ppsw_act entry.
    """
    if state_code.upper() != "PB":
        return None
    config = load_region_config("PB")
    ppsw = config.get("ppsw_act")
    if not ppsw:
        return None
    if year and ppsw.get("year") != year:
        return None
    return ppsw


def list_supported_states() -> list[str]:
    """Return list of supported state codes."""
    return list(SUPPORTED_STATES)


def clear_caches() -> None:
    """Clear all LRU caches (useful in tests)."""
    load_region_config.cache_clear()
    load_shc_defaults.cache_clear()
    load_npk_recommendations.cache_clear()
    load_weather_fallback.cache_clear()
