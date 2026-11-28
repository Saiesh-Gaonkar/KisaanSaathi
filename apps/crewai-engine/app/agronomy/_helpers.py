"""
Shared helpers for deterministic agronomy modules.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.region_loader import load_region_config

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
IST = timezone(timedelta(hours=5, minutes=30))

_TEXTURE_ALIASES = {
    "sand": "sandy",
    "sandy": "sandy",
    "sandy loam": "sandy_loam",
    "sandy_loam": "sandy_loam",
    "sandy clay loam": "clay_loam",
    "loam": "loam",
    "clay loam": "clay_loam",
    "clay_loam": "clay_loam",
    "clay": "clay",
    "heavy clay": "clay",
}


@lru_cache(maxsize=1)
def load_crop_catalog() -> dict[str, Any]:
    with open(DATA_DIR / "crop_catalog.json", encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def load_agronomy_constants() -> dict[str, Any]:
    with open(DATA_DIR / "agronomy_constants.json", encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def load_nutrient_classes() -> dict[str, Any]:
    with open(DATA_DIR / "nutrient_classes.json", encoding="utf-8") as f:
        return json.load(f)


def parse_date(val: date | datetime | str) -> date:
    """Parse date, datetime, YYYY-MM-DD, or ISO-8601 string into a date."""
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    raw = str(val).strip()
    if "T" in raw:
        raw = raw.split("T", 1)[0]
    return date.fromisoformat(raw[:10])


def normalize_texture_class(raw_texture: str | None) -> str:
    """Map display or legacy soil texture labels to canonical texture_class keys."""
    if not raw_texture:
        return "loam"
    key = " ".join(raw_texture.strip().lower().replace("-", "_").split())
    if key in _TEXTURE_ALIASES:
        return _TEXTURE_ALIASES[key]
    underscored = key.replace(" ", "_")
    return _TEXTURE_ALIASES.get(underscored, "loam")


def get_crop_agronomy(crop_id: str) -> dict[str, Any]:
    """Return the `agronomy` block from crop_catalog.json or raise ValueError."""
    catalog = load_crop_catalog()
    key = crop_id.strip().lower()
    if key not in catalog:
        raise ValueError(f"Unknown crop_id '{crop_id}' in crop_catalog.json")
    return catalog[key]["agronomy"]


def compute_crop_stage_kc_root(crop_id: str, days_after_sowing: int) -> tuple[str, float, float]:
    """
    Compute FAO-56 stage name, piecewise-linear crop coefficient Kc(d),
    and linearly interpolated root depth Zr(d) in meters.
    """
    agro = get_crop_agronomy(crop_id)
    sd = agro["stage_days"]
    d_ini = int(sd["initial"])
    d_dev = int(sd["development"])
    d_mid = int(sd["mid_season"])
    d_late = max(1, int(sd["late_season"]))

    kc_ini = float(agro["kc_ini"])
    kc_mid = float(agro["kc_mid"])
    kc_end = float(agro["kc_end"])
    zr_ini = float(agro["root_depth_ini_m"])
    zr_max = float(agro["root_depth_max_m"])

    d = max(0, int(days_after_sowing))

    if d <= d_ini:
        return "initial", round(kc_ini, 4), round(zr_ini, 4)

    if d <= d_ini + d_dev:
        frac = (d - d_ini) / max(1, d_dev)
        kc = kc_ini + frac * (kc_mid - kc_ini)
        zr = zr_ini + frac * (zr_max - zr_ini)
        return "development", round(kc, 4), round(zr, 4)

    if d <= d_ini + d_dev + d_mid:
        return "mid_season", round(kc_mid, 4), round(zr_max, 4)

    late_elapsed = d - (d_ini + d_dev + d_mid)
    frac_late = min(1.0, late_elapsed / d_late)
    kc = kc_mid + frac_late * (kc_end - kc_mid)
    return "late_season", round(kc, 4), round(zr_max, 4)


def _window_bounds(win: dict[str, Any]) -> tuple[int, int, str]:
    start_h = int(win.get("start_hour", str(win.get("start", "06:00")).split(":")[0]))
    end_h = int(win.get("end_hour", str(win.get("end", "11:00")).split(":")[0]))
    start_lbl = str(win.get("start") or f"{start_h:02d}:00")
    end_lbl = str(win.get("end") or f"{end_h:02d}:00")
    return start_h, end_h, f"{start_lbl}-{end_lbl}"


def _hour_in_window(hour: int, start_h: int, end_h: int) -> bool:
    if start_h <= end_h:
        return start_h <= hour < end_h
    return hour >= start_h or hour < end_h


def check_irrigation_window(
    current_hour_local: int | None,
    state_code: str | None = None,
    electricity_windows: list[dict[str, Any]] | None = None,
) -> tuple[bool, str, str | None]:
    """
    Check if `current_hour_local` is safe from midday heat (11:00-16:00)
    and inside regional agricultural electricity supply windows.

    Returns (is_safe_now, recommended_window_label, defer_reason).
    """
    windows = electricity_windows
    if windows is None and state_code:
        try:
            cfg = load_region_config(state_code)
            windows = cfg.get("electricity_schedule_windows") or []
        except Exception:
            windows = []

    windows = windows or [
        {"start": "06:00", "end": "11:00", "start_hour": 6, "end_hour": 11},
        {"start": "17:00", "end": "21:00", "start_hour": 17, "end_hour": 21},
    ]

    parsed = [_window_bounds(w) for w in windows]
    hour = datetime.now(IST).hour if current_hour_local is None else int(current_hour_local) % 24

    def _safe_label(start_h: int, end_h: int) -> str:
        # Clip away midday heat 11:00-16:00 if a feeder overlaps slightly
        eff_start = start_h
        eff_end = end_h
        if start_h < 11 < end_h and end_h <= 16:
            eff_end = 11
        elif 11 <= start_h < 16 < end_h:
            eff_start = 16
        return f"{eff_start:02d}:00-{eff_end:02d}:00"

    in_midday_heat = 11 <= hour < 16
    matching = [lbl for s, e, lbl in parsed if _hour_in_window(hour, s, e)]

    if not in_midday_heat and matching:
        return True, matching[0], None

    # Find next safe window after current hour
    for s, e, _ in parsed:
        if s >= 16 or (hour < s and not (11 <= s < 16)):
            return False, _safe_label(s, e), (
                "MIDDAY_HEAT_EVAPORATION_LOSS" if in_midday_heat else "OUTSIDE_ELECTRICITY_WINDOW"
            )

    s0, e0, _ = parsed[0]
    return False, f"Tomorrow {_safe_label(s0, e0)}", (
        "MIDDAY_HEAT_EVAPORATION_LOSS" if in_midday_heat else "OUTSIDE_ELECTRICITY_WINDOW"
    )
