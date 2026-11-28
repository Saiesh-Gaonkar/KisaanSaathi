"""
units.py — Pure-Python Decimal bidirectional unit converters (Phase 2.5A).

Area → acres, Weight → quintals, Water volume helpers.
All conversions are Decimal-precise with ROUND_HALF_UP.
"""

from __future__ import annotations

import json
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


class AmbiguousUnitError(ValueError):
    """Raised when a unit conversion requires state_code but none was provided."""
    pass


# ---------------------------------------------------------------------------
# Area → acres conversion factors
# ---------------------------------------------------------------------------

_AREA_TO_ACRES: dict[str, Decimal] = {
    "acre": Decimal("1"),
    "hectare": Decimal("2.47105"),
    "guntha": Decimal("0.025"),      # KA / MH
    "killa": Decimal("1.0"),         # PB / HR (1 killa ≈ 1 acre)
}


def _load_region_config(state_code: str) -> dict[str, Any]:
    """Load region config.json for state-specific unit overrides."""
    path = DATA_DIR / "regions" / state_code / "config.json"
    if path.exists():
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {}


def area_to_acres(
    value: Decimal | float | int | str,
    unit: str,
    state_code: str | None = None,
) -> Decimal:
    """
    Convert an area value to acres.

    Args:
        value: Numeric value to convert.
        unit: One of 'acre', 'hectare', 'guntha', 'killa', 'bigha'.
        state_code: Required for 'bigha' (state-specific conversion).

    Returns:
        Decimal value in acres, rounded to 4 decimal places.

    Raises:
        AmbiguousUnitError: If unit is 'bigha' and state_code is not provided.
        ValueError: If unit is unknown.
    """
    val = Decimal(str(value))
    unit_lower = unit.strip().lower()

    if unit_lower == "bigha":
        if not state_code:
            raise AmbiguousUnitError(
                "Cannot convert 'bigha' without state_code — "
                "bigha size varies by state (0.33 to 1.6 acres)."
            )
        config = _load_region_config(state_code)
        bigha_to_acre = config.get("bigha_to_acre")
        if bigha_to_acre is None:
            raise AmbiguousUnitError(
                f"No bigha_to_acre defined for state_code='{state_code}'. "
                f"Check data/regions/{state_code}/config.json."
            )
        factor = Decimal(str(bigha_to_acre))
    elif unit_lower in _AREA_TO_ACRES:
        factor = _AREA_TO_ACRES[unit_lower]
    else:
        raise ValueError(f"Unknown area unit: '{unit}'. Supported: {list(_AREA_TO_ACRES.keys()) + ['bigha']}")

    return (val * factor).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def acres_to_area(
    value_acres: Decimal | float | int | str,
    target_unit: str,
    state_code: str | None = None,
) -> Decimal:
    """Convert acres back to target area unit."""
    val = Decimal(str(value_acres))
    target_lower = target_unit.strip().lower()

    if target_lower == "bigha":
        if not state_code:
            raise AmbiguousUnitError("Cannot convert to 'bigha' without state_code.")
        config = _load_region_config(state_code)
        bigha_to_acre = config.get("bigha_to_acre")
        if bigha_to_acre is None:
            raise AmbiguousUnitError(f"No bigha_to_acre for state_code='{state_code}'.")
        factor = Decimal(str(bigha_to_acre))
    elif target_lower in _AREA_TO_ACRES:
        factor = _AREA_TO_ACRES[target_lower]
    else:
        raise ValueError(f"Unknown area unit: '{target_unit}'.")

    if factor == 0:
        raise ValueError("Conversion factor is zero.")
    return (val / factor).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------
# Weight → quintals conversion factors
# ---------------------------------------------------------------------------

_WEIGHT_TO_QTL: dict[str, Decimal] = {
    "qtl": Decimal("1"),
    "quintal": Decimal("1"),
    "kg": Decimal("0.01"),
    "ton": Decimal("10"),
    "tonne": Decimal("10"),
    "maund": Decimal("0.40"),        # Standard maund ≈ 40 kg = 0.40 qtl
}


def weight_to_quintals(
    value: Decimal | float | int | str,
    unit: str,
    state_code: str | None = None,
) -> Decimal:
    """
    Convert a weight value to quintals.

    Args:
        value: Numeric value.
        unit: One of 'qtl', 'quintal', 'kg', 'ton', 'tonne', 'maund'.
        state_code: Optional. For state-specific maund override.

    Returns:
        Decimal value in quintals, rounded to 4 decimal places.
    """
    val = Decimal(str(value))
    unit_lower = unit.strip().lower()

    if unit_lower == "maund" and state_code:
        config = _load_region_config(state_code)
        maund_override = config.get("maund_to_qtl")
        factor = Decimal(str(maund_override)) if maund_override else _WEIGHT_TO_QTL["maund"]
    elif unit_lower in _WEIGHT_TO_QTL:
        factor = _WEIGHT_TO_QTL[unit_lower]
    else:
        raise ValueError(f"Unknown weight unit: '{unit}'. Supported: {list(_WEIGHT_TO_QTL.keys())}")

    return (val * factor).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def quintals_to_weight(
    value_qtl: Decimal | float | int | str,
    target_unit: str,
    state_code: str | None = None,
) -> Decimal:
    """Convert quintals to target weight unit."""
    val = Decimal(str(value_qtl))
    target_lower = target_unit.strip().lower()

    if target_lower == "maund" and state_code:
        config = _load_region_config(state_code)
        maund_override = config.get("maund_to_qtl")
        factor = Decimal(str(maund_override)) if maund_override else _WEIGHT_TO_QTL["maund"]
    elif target_lower in _WEIGHT_TO_QTL:
        factor = _WEIGHT_TO_QTL[target_lower]
    else:
        raise ValueError(f"Unknown weight unit: '{target_unit}'.")

    if factor == 0:
        raise ValueError("Conversion factor is zero.")
    return (val / factor).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------
# Water volume helpers
# ---------------------------------------------------------------------------

# 1 mm of rain/irrigation over 1 acre = 4046.86 litres
_MM_TO_LITERS_PER_ACRE = Decimal("4046.86")


def mm_to_liters_per_acre(mm: Decimal | float | int | str) -> Decimal:
    """Convert mm of water depth to litres per acre."""
    return (Decimal(str(mm)) * _MM_TO_LITERS_PER_ACRE).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def liters_to_pump_hours(
    liters: Decimal | float | int | str,
    pump_discharge_lph: Decimal | float | int | str | None,
) -> Decimal | None:
    """
    Convert litres to pump running hours.

    Returns None if pump_discharge_lph is None or zero (farmer hasn't set pump capacity).
    """
    if pump_discharge_lph is None:
        return None
    discharge = Decimal(str(pump_discharge_lph))
    if discharge <= 0:
        return None
    return (Decimal(str(liters)) / discharge).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
