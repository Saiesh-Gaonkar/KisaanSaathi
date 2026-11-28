"""
grounding.py — Gate 7 Numeric Grounding & Localized Template Renderer.

Spec Section 1.5 & Gate 7:
  - Extracts every numeric literal (int, float, currency, %) from rationales
    and advisory text.
  - Verifies every number exists verbatim (within ±0.01 rounding tolerance) in
    the recorded tool_outputs[] or formulas.py output dictionary.
  - Renders localized farmer rationales (en, kn, hi, mr) directly in Python
    from data/rationale_templates.json so LLMs never generate currency numbers.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# Matches integers or decimals cleanly (never truncating decimals via regex backtracking)
_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9_.])(\d{1,3}(?:,\d{3})+|\d+)(?:(?=\.\d)\.(\d+)|(?!\.\d))(?![A-Za-z0-9_])"
)


@dataclass(frozen=True)
class GroundingReport:
    grounding_passed: bool
    extracted_numbers: list[float]
    ungrounded_numbers: list[float]
    details: str


def extract_numbers_from_text(text: str) -> list[float]:
    """Extract all numeric values from prose (ignoring identifiers like batch_1 or bid_101)."""
    if not text:
        return []
    found: list[float] = []
    for match in _NUMBER_RE.finditer(text):
        whole = match.group(1).replace(",", "")
        frac = match.group(2)
        num_str = f"{whole}.{frac}" if frac is not None else whole
        try:
            found.append(float(num_str))
        except ValueError:
            continue
    return found


def collect_allowed_numbers(payload: Any) -> list[float]:
    """Recursively collect every numeric value from tool_outputs / formula dictionaries."""
    numbers: list[float] = []

    def _walk(node: Any) -> None:
        if isinstance(node, bool):
            return
        if isinstance(node, (int, float)):
            numbers.append(float(node))
        elif isinstance(node, dict):
            for v in node.values():
                _walk(v)
        elif isinstance(node, (list, tuple, set)):
            for item in node:
                _walk(item)

    _walk(payload)
    return numbers


def verify_numeric_grounding(
    texts: list[str] | str,
    ground_truth: Any,
    tolerance: float = 0.01,
    ignore_substrings: list[str] | None = None,
) -> GroundingReport:
    """
    Assert that every numeric value in `texts` matches at least one number in
    `ground_truth` within ±`tolerance` (default 0.01).
    """
    text_list = [texts] if isinstance(texts, str) else list(texts)
    extracted: list[float] = []
    for raw_t in text_list:
        cleaned_t = raw_t
        if ignore_substrings:
            for sub in ignore_substrings:
                if sub:
                    cleaned_t = cleaned_t.replace(sub, " ")
        extracted.extend(extract_numbers_from_text(cleaned_t))

    allowed = collect_allowed_numbers(ground_truth)
    ungrounded: list[float] = []

    for num in extracted:
        if not any(abs(num - ref) <= tolerance for ref in allowed):
            ungrounded.append(num)

    passed = len(ungrounded) == 0
    details = (
        "All numeric claims grounded against deterministic tool/formula outputs."
        if passed
        else f"Ungrounded numeric value(s) detected: {ungrounded}"
    )
    return GroundingReport(
        grounding_passed=passed,
        extracted_numbers=extracted,
        ungrounded_numbers=ungrounded,
        details=details,
    )


def _load_templates() -> dict[str, dict[str, str]]:
    with open(DATA_DIR / "rationale_templates.json", encoding="utf-8") as f:
        return json.load(f)


def render_rationale(
    template_id: str,
    formula_values: dict[str, Any],
    channel_name: str,
) -> dict[str, Any]:
    """
    Interpolate English + localized (kn, hi, mr) rationale templates purely in Python
    and validate Gate 7 grounding before returning.
    """
    templates = _load_templates()
    if template_id not in templates:
        raise ValueError(f"Unknown rationale template_id: '{template_id}'")

    tpl_bundle = templates[template_id]

    format_ctx: dict[str, Any] = {
        "channel_name": channel_name,
        "net_realization": f"{float(formula_values.get('net_realization', 0.0)):.2f}",
        "effective_price_per_qtl": f"{float(formula_values.get('effective_price_per_qtl', 0.0)):.2f}",
        "c_logistics": f"{float(formula_values.get('c_logistics', 0.0)):.2f}",
        "c_mandi": f"{float(formula_values.get('c_mandi', 0.0)):.2f}",
        "c_shrinkage": f"{float(formula_values.get('c_shrinkage', 0.0)):.2f}",
        "c_holding": f"{float(formula_values.get('c_holding', 0.0)):.2f}",
        "p_trust": f"{float(formula_values.get('p_trust', 0.0)):.2f}",
        "distance_km": f"{float(formula_values.get('distance_km', 0.0)):.1f}",
        "trips_required": int(formula_values.get("trips_required", 1)),
        "hold_days": int(formula_values.get("hold_days", 0)),
    }

    rendered = {
        lang: pattern.format(**format_ctx)
        for lang, pattern in tpl_bundle.items()
    }

    # Include static template constants that correspond to deterministic formula rules
    ground_truth_ctx = dict(formula_values)
    if template_id.endswith("backhaul") or formula_values.get("is_backhaul"):
        ground_truth_ctx.setdefault("backhaul_discount_pct", 27.5)
    if template_id == "direct_ex_farm":
        ground_truth_ctx.setdefault("c_logistics", 0.0)
        ground_truth_ctx.setdefault("c_mandi", 0.0)

    report = verify_numeric_grounding(
        list(rendered.values()),
        ground_truth_ctx,
        ignore_substrings=[channel_name],
    )
    if not report.grounding_passed:
        raise ValueError(f"Template '{template_id}' failed Gate 7 grounding: {report.details}")

    return {
        "rationale_template_id": template_id,
        "economic_rationale": rendered["en"],
        "economic_rationale_localized": {
            lang: text for lang, text in rendered.items() if lang != "en"
        },
        "grounding_passed": True,
    }
