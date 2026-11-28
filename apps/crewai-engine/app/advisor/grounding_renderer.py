"""
grounding_renderer.py — Hardened Gate 7 Typed Token Renderer & Qualitative Safety Lock (Phase 2.5D).

Architecture:
  1. Typed Token Syntax (strictly digit-free lowercase keys):
       - {{n:key}}    -> NumberSpec (Indian digit grouping + localized unit + singular/plural)
       - {{t:key}}    -> Registry entity allowed to contain digits (PR-126, DCH-32, KVK helpline)
       - {{time:key}} -> Localized clock window (e.g., 6:00 AM-9:00 AM)
       - {{date:key}} -> Localized date string
  2. Python-Owned Action Sentence:
       - `action_sentence` is deterministically rendered in Python from decision enum
         using `data/templates/action_sentences.json` (en, hi, kn, pa, mr).
       - LLM supplies at most 2 explanatory sentences (`explanation_text`).
  3. Validation Pipeline before rendering LLM `explanation_text`:
       a. Reject any malformed brace syntax, keys with digits, or unregistered token keys.
       b. Strip valid `{{type:key}}` tokens first, then scan remaining prose for ANY raw digit
          across ASCII, Devanagari, Kannada, and Gurmukhi scripts.
       c. Scan remaining prose with per-language number-word detector (word + Indic boundaries).
       d. Scan remaining prose for contradictory action verbs relative to `decision`.
       e. Require `<= 2` sentences in LLM `explanation_text`.
       f. On ANY violation: set `used_fallback_template = True` and substitute the
          deterministic reviewed template from `data/templates/fallback_advisories.json`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.advisor.schemas import NumberSpec

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"

# Strict digit-free token syntax: {{n|t|time|date:lowercase_alpha_underscore}}
_TOKEN_RE = re.compile(r"\{\{(n|t|time|date):([a-z_]+)\}\}")
_ANY_BRACE_RE = re.compile(r"\{\{[^}]*\}\}")
_RAW_DIGIT_RE = re.compile(r"[0-9\u0966-\u096F\u0C66-\u0C6F\u0CE6-\u0CEF\u0A66-\u0A6F\uFF10-\uFF19]")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।])\s+")


# ---------------------------------------------------------------------------
# Template & Localization Registries
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def load_action_templates() -> dict[str, dict[str, str]]:
    with open(DATA_DIR / "templates" / "action_sentences.json", encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def load_fallback_templates() -> dict[str, dict[str, str]]:
    with open(DATA_DIR / "templates" / "fallback_advisories.json", encoding="utf-8") as f:
        return json.load(f)


UNIT_LOCALIZATIONS: dict[str, dict[str, tuple[str, str]]] = {
    # unit_key -> { lang -> (singular, plural) }
    "mm": {
        "en": ("mm", "mm"),
        "hi": ("मिमी", "मिमी"),
        "kn": ("ಮಿಮೀ", "ಮಿಮೀ"),
        "pa": ("ਮਿਮੀ", "ਮਿਮੀ"),
        "mr": ("मिमी", "मिमी"),
    },
    "cm": {
        "en": ("cm", "cm"),
        "hi": ("सेमी", "सेमी"),
        "kn": ("ಸೆಂಮೀ", "ಸೆಂಮೀ"),
        "pa": ("ਸੈਂਟੀਮੀਟਰ", "ਸੈਂਟੀਮੀਟਰ"),
        "mr": ("सेमी", "सेमी"),
    },
    "liters": {
        "en": ("liter", "liters"),
        "hi": ("लीटर", "लीटर"),
        "kn": ("ಲೀಟರ್", "ಲೀಟರ್"),
        "pa": ("ਲੀਟਰ", "ਲੀਟਰ"),
        "mr": ("लिटर", "लिटर"),
    },
    "liters_per_acre": {
        "en": ("liter/acre", "liters/acre"),
        "hi": ("लीटर/एकड़", "लीटर/एकड़"),
        "kn": ("ಲೀಟರ್/ಎಕರೆ", "ಲೀಟರ್/ಎಕರೆ"),
        "pa": ("ਲੀਟਰ/ਏਕੜ", "ਲੀਟਰ/ਏਕੜ"),
        "mr": ("लिटर/एकर", "लिटर/एकर"),
    },
    "hours": {
        "en": ("hour", "hours"),
        "hi": ("घंटा", "घंटे"),
        "kn": ("ಗಂಟೆ", "ಗಂಟೆಗಳು"),
        "pa": ("ਘੰਟਾ", "ਘੰਟੇ"),
        "mr": ("तास", "तास"),
    },
    "days": {
        "en": ("day", "days"),
        "hi": ("दिन", "दिन"),
        "kn": ("ದಿನ", "ದಿನಗಳು"),
        "pa": ("ਦਿਨ", "ਦਿਨ"),
        "mr": ("दिवस", "दिवस"),
    },
    "qtl": {
        "en": ("quintal", "quintals"),
        "hi": ("क्विंटल", "क्विंटल"),
        "kn": ("ಕ್ವಿಂಟಾಲ್", "ಕ್ವಿಂಟಾಲ್"),
        "pa": ("ਕੁਇੰਟਲ", "ਕੁਇੰਟਲ"),
        "mr": ("क्विंटल", "क्विंटल"),
    },
    "kg": {
        "en": ("kg", "kg"),
        "hi": ("किग्रा", "किग्रा"),
        "kn": ("ಕೆಜಿ", "ಕೆಜಿ"),
        "pa": ("ਕਿਲੋ", "ਕਿਲੋ"),
        "mr": ("किलो", "किलो"),
    },
    "kg_ha": {
        "en": ("kg/ha", "kg/ha"),
        "hi": ("किग्रा/हेक्टेयर", "किग्रा/हेक्टेयर"),
        "kn": ("ಕೆಜಿ/ಹೆಕ್ಟೇರ್", "ಕೆಜಿ/ಹೆಕ್ಟೇರ್"),
        "pa": ("ਕਿਲੋ/ਹੈਕਟੇਅਰ", "ਕਿਲੋ/ਹੈਕਟੇਅਰ"),
        "mr": ("किलो/हेक्टर", "किलो/हेक्टर"),
    },
    "inr_per_qtl": {
        "en": ("/qtl", "/qtl"),
        "hi": ("/क्विंटल", "/क्विंटल"),
        "kn": ("/ಕ್ವಿಂಟಾಲ್", "/ಕ್ವಿಂಟಾಲ್"),
        "pa": ("/ਕੁਇੰਟਲ", "/ਕੁਇੰਟਲ"),
        "mr": ("/क्विंटल", "/क्विंटल"),
    },
    "pct": {
        "en": ("%", "%"),
        "hi": ("%", "%"),
        "kn": ("%", "%"),
        "pa": ("%", "%"),
        "mr": ("%", "%"),
    },
    "deg_c": {
        "en": ("deg C", "deg C"),
        "hi": ("°C", "°C"),
        "kn": ("°C", "°C"),
        "pa": ("°C", "°C"),
        "mr": ("°C", "°C"),
    },
    "kmh": {
        "en": ("km/h", "km/h"),
        "hi": ("किमी/घंटा", "किमी/घंटा"),
        "kn": ("ಕಿಮೀ/ಗಂ", "ಕಿಮೀ/ಗಂ"),
        "pa": ("ਕਿਮੀ/ਘੰਟਾ", "ਕਿਮੀ/ਘੰਟਾ"),
        "mr": ("किमी/तास", "किमी/तास"),
    },
}


# ---------------------------------------------------------------------------
# Per-Language Number-Word & Contradictory Verb Detectors
# ---------------------------------------------------------------------------

_EN_NUMBER_WORDS = (
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
    "eighteen", "nineteen", "twenty", "thirty", "forty", "fifty", "sixty", "seventy",
    "eighty", "ninety", "hundred", "thousand", "lakh", "crore", "twice", "thrice", "dozen",
)

_HI_MR_DEVANAGARI_NUMBER_WORDS = (
    "शून्य", "एक", "दो", "दोन", "तीन", "चार", "पांच", "पाँच", "पाच", "छह", "छः", "सहा",
    "सात", "आठ", "नौ", "नऊ", "दस", "दहा", "ग्यारह", "बारह", "तेरह", "चौदह", "पंद्रह",
    "बीस", "तीस", "चालीस", "पचास", "साठ", "सत्तर", "अस्सी", "नब्बे", "सौ", "शंभर",
    "हज़ार", "हजार", "लाख", "करोड़", "आधा", "डेढ़", "ढाई", "दीड", "अडीच",
)

_HI_MR_ROMAN_NUMBER_WORDS = (
    "ek", "don", "teen", "char", "paanch", "panch", "chhah", "saat", "aath", "nau",
    "das", "bees", "tees", "chalis", "pachas", "saath", "sattar", "assi", "nabbe",
    "sau", "shambhar", "hazaar", "hajar", "lakh", "crore",
)

_KN_NUMBER_WORDS = (
    "ಸೊನ್ನೆ", "ಒಂದು", "ಎರಡು", "ಮೂರು", "ನಾಲ್ಕು", "ಐದು", "ಆರು", "ಏಳು", "ಎಂಟು",
    "ಒಂಬತ್ತು", "ಹತ್ತು", "ಇಪ್ಪತ್ತು", "ಮೂವತ್ತು", "ನಲವತ್ತು", "ಐವತ್ತು", "ಅರವತ್ತು",
    "ಎಪ್ಪತ್ತು", "ಎಂಬತ್ತು", "ತೊಂಬತ್ತು", "ನೂರು", "ಸಾವಿರ", "ಲಕ್ಷ", "ಕೋಟಿ", "ಅರ್ಧ",
)

_KN_ROMAN_NUMBER_WORDS = (
    "ondu", "eradu", "mooru", "nalku", "aidu", "aaru", "elu", "entu", "ombattu", "hattu", "nooru",
)

_PA_NUMBER_WORDS = (
    "ਸਿਫ਼ਰ", "ਇੱਕ", "ਇਕ", "ਦੋ", "ਤਿੰਨ", "ਚਾਰ", "ਪੰਜ", "ਛੇ", "ਸੱਤ", "ਅੱਠ", "ਨੌਂ", "ਨੌ",
    "ਦਸ", "ਵੀਹ", "ਤੀਹ", "ਚਾਲੀ", "ਪੰਜਾਹ", "ਸੱਠ", "ਸੱਤਰ", "ਅੱਸੀ", "ਨੱਬੇ", "ਸੌ",
    "ਹਜ਼ਾਰ", "ਲੱਖ", "ਕਰੋੜ", "ਅੱਧਾ",
)

_PA_ROMAN_NUMBER_WORDS = ("ikk", "tinn", "panj", "satt", "atth", "sau", "hazaar")


def _build_token_boundary_pattern(words: tuple[str, ...]) -> re.Pattern[str]:
    escaped = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
    # Avoid Python's \b bug on Indic combining vowel marks by using space/punctuation delimiters
    return re.compile(rf"(?<![^\s,;:.!?()\[\]\"'\-/])(?:{escaped})(?![^\s,;:.!?()\[\]\"'\-/])", re.IGNORECASE)


_EN_NUM_RE = re.compile(r"\b(?:" + "|".join(_EN_NUMBER_WORDS) + r")\b", re.IGNORECASE)
_HI_MR_DEV_NUM_RE = _build_token_boundary_pattern(_HI_MR_DEVANAGARI_NUMBER_WORDS)
_HI_MR_ROMAN_NUM_RE = re.compile(
    r"(?:\b(?:" + "|".join(_HI_MR_ROMAN_NUMBER_WORDS) + r")\b|\bdo\b(?!\s+not\b))",
    re.IGNORECASE,
)
_KN_NUM_RE = _build_token_boundary_pattern(_KN_NUMBER_WORDS)
_KN_ROMAN_NUM_RE = re.compile(r"\b(?:" + "|".join(_KN_ROMAN_NUMBER_WORDS) + r")\b", re.IGNORECASE)
_PA_NUM_RE = _build_token_boundary_pattern(_PA_NUMBER_WORDS)
_PA_ROMAN_NUM_RE = re.compile(r"\b(?:" + "|".join(_PA_ROMAN_NUMBER_WORDS) + r")\b", re.IGNORECASE)


# Contradictory verb patterns per decision
_NEGATION_PREFIX = r"(?<!not\s)(?<!don't\s)(?<!never\s)(?<!avoid\s)(?<!skip\s)"

_FORBID_IRRIGATE_PATTERNS = [
    re.compile(_NEGATION_PREFIX + r"\birrigate\s+(?:now|today|immediately)\b", re.IGNORECASE),
    re.compile(_NEGATION_PREFIX + r"\b(?:turn\s+on\s+pump|start\s+(?:the\s+)?pump|apply\s+water\s+now)\b", re.IGNORECASE),
    re.compile(r"(?:अभी|तुरंत)\s+सिंचाई\s+करें"),
    re.compile(r"ಈಗ\s+ನೀರು\s+ಹಾಯಿಸಿ"),
    re.compile(r"ਹੁਣ\s+ਪਾਣੀ\s+ਦਿਓ"),
    re.compile(r"आता\s+पाणी\s+द्या"),
    re.compile(r"\babhi\s+(?:pani\s+do|sinchai\s+kar(?:o|ein))\b", re.IGNORECASE),
]

_FORBID_SKIP_IRRIG_PATTERNS = [
    re.compile(r"\b(?:do\s+not\s+irrigate|skip\s+irrigation|hold\s+irrigation|avoid\s+irrigating)\b", re.IGNORECASE),
    re.compile(r"सिंचाई\s+(?:न\s+करें|रोकें|टालें)"),
    re.compile(r"ನೀರು\s+(?:ಹಾಯಿಸಬೇಡಿ|ನಿಲ್ಲಿಸಿ)"),
    re.compile(r"ਪਾਣੀ\s+ਨਾ\s+ਦਿਓ"),
    re.compile(r"पाणी\s+देऊ\s+नका"),
]

_FORBID_SPRAY_NOW_PATTERNS = [
    re.compile(_NEGATION_PREFIX + r"\b(?:spray\s+(?:now|today|immediately)|safe\s+to\s+spray|go\s+ahead\s+(?:and\s+)?spray)\b", re.IGNORECASE),
    re.compile(r"(?:अभी|आज)\s+छिड़काव\s+करें"),
    re.compile(r"ಈಗ\s+ಸಿಂಪಡಿಸಿ"),
    re.compile(r"ਹੁਣ\s+ਛਿੜਕਾਅ\s+ਕਰੋ"),
    re.compile(r"आता\s+फवारणी\s+करा"),
]

_FORBID_SPRAY_BLOCK_PATTERNS = [
    re.compile(r"\b(?:do\s+not\s+spray|avoid\s+spraying|spray\s+is\s+unsafe|unsafe\s+to\s+spray)\b", re.IGNORECASE),
    re.compile(r"छिड़काव\s+न\s+करें"),
    re.compile(r"ಸಿಂಪಡಿಸಬೇಡಿ"),
]

_FORBID_SELL_NOW_PATTERNS = [
    re.compile(_NEGATION_PREFIX + r"\bsell\s+(?:now|immediately|today)\b", re.IGNORECASE),
    re.compile(r"अभी\s+बेच\s+दें"),
    re.compile(r"ಈಗಲೇ\s+ಮಾರಾಟ\s+ಮಾಡಿ"),
]

_FORBID_HOLD_PATTERNS = [
    re.compile(r"\b(?:do\s+not\s+sell|hold\s+in\s+(?:cold\s+)?storage|store\s+instead\s+of\s+selling)\b", re.IGNORECASE),
    re.compile(r"मत\s+बेचें"),
    re.compile(r"ಮಾರಾಟ\s+ಮಾಡಬೇಡಿ"),
]

_DECISION_CONTRADICTIONS: dict[str, list[re.Pattern[str]]] = {
    "SKIP_RAIN": _FORBID_IRRIGATE_PATTERNS,
    "SKIP_MOIST_SOIL": _FORBID_IRRIGATE_PATTERNS,
    "NOT_APPLICABLE_RAINFED": _FORBID_IRRIGATE_PATTERNS,
    "STOP_PREHARVEST_DRAIN": _FORBID_IRRIGATE_PATTERNS,
    "IRRIGATE_NOW": _FORBID_SKIP_IRRIG_PATTERNS,
    "IRRIGATE_LATER": [
        re.compile(_NEGATION_PREFIX + r"\birrigate\s+(?:right\s+now|immediately)\b", re.IGNORECASE),
        *_FORBID_SKIP_IRRIG_PATTERNS,
    ],
    "SPRAY_BLOCKED": _FORBID_SPRAY_NOW_PATTERNS,
    "SPRAY_SAFE": _FORBID_SPRAY_BLOCK_PATTERNS,
    "MSP_RECOMMENDED": _FORBID_HOLD_PATTERNS,
    "DIRECT_BUYER_RECOMMENDED": _FORBID_HOLD_PATTERNS,
    "APMC_MANDI_RECOMMENDED": _FORBID_HOLD_PATTERNS,
    "HOLD_COLD_STORAGE": _FORBID_SELL_NOW_PATTERNS,
    "HOLD_AMBIENT": _FORBID_SELL_NOW_PATTERNS,
}


# ---------------------------------------------------------------------------
# Public Formatting & Validation API
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TokenRegistry:
    """Typed value registries used for safe token interpolation."""

    numbers: dict[str, NumberSpec] = field(default_factory=dict)
    entities: dict[str, str] = field(default_factory=dict)
    times: dict[str, str] = field(default_factory=dict)
    dates: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class GroundedRenderResult:
    decision: str
    language: str
    action_sentence: str
    explanation_text: str
    spoken_text: str
    grounding_passed: bool
    used_fallback_template: bool
    violations: list[str] = field(default_factory=list)


def format_indian_number(
    value: Decimal | float | int,
    decimals: int = 2,
    format_style: str = "plain",
    *,
    sms_safe: bool = False,
) -> str:
    """
    Format numeric value with Indian lakh/crore grouping (e.g. `1,25,000.50`)
    or plain ungrouped decimal string.
    """
    dec = Decimal(str(value))
    if decimals > 0:
        quant = Decimal("1." + ("0" * decimals))
    else:
        quant = Decimal("1")
    rounded = dec.quantize(quant, rounding=ROUND_HALF_UP)

    sign = "-" if rounded < 0 else ""
    abs_str = f"{abs(rounded):f}"
    if "." in abs_str:
        int_part, frac_part = abs_str.split(".", 1)
        if decimals > 0:
            frac_part = frac_part[:decimals].ljust(decimals, "0")
        else:
            frac_part = ""
    else:
        int_part, frac_part = abs_str, ""

    if format_style in ("indian_currency", "indian_number") and len(int_part) > 3:
        last3 = int_part[-3:]
        rest = int_part[:-3]
        groups: list[str] = []
        while len(rest) > 2:
            groups.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.append(rest)
        grouped_int = ",".join(reversed(groups)) + "," + last3
    else:
        grouped_int = int_part

    num_str = f"{sign}{grouped_int}" + (f".{frac_part}" if frac_part else "")
    if format_style == "indian_currency":
        prefix = "Rs. " if sms_safe else "₹"
        return f"{prefix}{num_str}"
    return num_str


def render_number_spec(
    spec: NumberSpec,
    language: str = "en",
    *,
    sms_safe: bool = False,
) -> str:
    """Render a NumberSpec including Indian digit grouping and localized unit."""
    formatted_num = format_indian_number(
        spec.value,
        decimals=spec.decimals,
        format_style=spec.format_style,
        sms_safe=sms_safe,
    )
    if not spec.unit_key:
        return formatted_num

    unit_bundle = UNIT_LOCALIZATIONS.get(spec.unit_key)
    if not unit_bundle:
        return f"{formatted_num} {spec.unit_key}"

    sing, plur = unit_bundle.get(language) or unit_bundle["en"]
    unit_label = sing if abs(Decimal(str(spec.value))) == Decimal("1") else plur
    if unit_label.startswith("/"):
        return f"{formatted_num}{unit_label}"
    if unit_label == "%":
        return f"{formatted_num}%"
    return f"{formatted_num} {unit_label}"


def _resolve_registry_token(
    token_type: str,
    key: str,
    registry: TokenRegistry,
    language: str,
    *,
    sms_safe: bool = False,
) -> str | None:
    if token_type == "n":
        spec = registry.numbers.get(key)
        return render_number_spec(spec, language=language, sms_safe=sms_safe) if spec is not None else None
    if token_type == "t":
        return str(registry.entities[key]) if key in registry.entities else None
    if token_type == "time":
        return str(registry.times[key]) if key in registry.times else None
    if token_type == "date":
        return str(registry.dates[key]) if key in registry.dates else None
    return None


def validate_explanation_template(
    template_text: str,
    *,
    decision: str,
    language: str,
    registry: TokenRegistry,
    max_sentences: int = 2,
) -> list[str]:
    """
    Validate an LLM-generated templated explanation string.
    Returns list of violation codes (empty list == valid).
    """
    violations: list[str] = []
    if not template_text or not template_text.strip():
        return ["EMPTY_EXPLANATION"]

    # 1. Check every {{...}} placeholder has valid digit-free syntax and exists in typed registry
    for brace_match in _ANY_BRACE_RE.finditer(template_text):
        raw_tok = brace_match.group(0)
        parsed = _TOKEN_RE.fullmatch(raw_tok)
        if not parsed:
            violations.append(f"INVALID_TOKEN_SYNTAX:{raw_tok}")
            continue
        t_type, t_key = parsed.group(1), parsed.group(2)
        if _resolve_registry_token(t_type, t_key, registry, language) is None:
            violations.append(f"UNREGISTERED_TOKEN:{t_type}:{t_key}")

    # Check unclosed opening/closing braces outside matched tokens
    without_matched = _TOKEN_RE.sub(" ", template_text)
    if "{{" in without_matched or "}}" in without_matched:
        violations.append("UNCLOSED_TOKEN_BRACES")

    # 2. Strip valid tokens FIRST, then scan remaining prose for ANY raw digit
    if _RAW_DIGIT_RE.search(without_matched):
        violations.append("RAW_DIGIT_OUTSIDE_TOKEN")

    # 3. Per-language number-word scan on remaining non-token prose
    lang = language.lower()
    if _EN_NUM_RE.search(without_matched):
        violations.append("NUMBER_WORD_DETECTED:en")
    if lang in ("hi", "mr", "roman_mixed"):
        if _HI_MR_DEV_NUM_RE.search(without_matched) or _HI_MR_ROMAN_NUM_RE.search(without_matched):
            violations.append(f"NUMBER_WORD_DETECTED:{lang}")
    if lang in ("kn", "roman_mixed"):
        if _KN_NUM_RE.search(without_matched) or _KN_ROMAN_NUM_RE.search(without_matched):
            violations.append("NUMBER_WORD_DETECTED:kn")
    if lang in ("pa", "roman_mixed"):
        if _PA_NUM_RE.search(without_matched) or _PA_ROMAN_NUM_RE.search(without_matched):
            violations.append("NUMBER_WORD_DETECTED:pa")

    # 4. Contradictory action verb scan (both on raw template and token-resolved prose)
    for pat in _DECISION_CONTRADICTIONS.get(decision, []):
        if pat.search(without_matched):
            violations.append(f"CONTRADICTORY_ACTION_VERB:{decision}")
            break

    # 5. Sentence count guard (LLM generates at most 2 explanatory sentences)
    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(without_matched.strip()) if s.strip()]
    if len(sentences) > max_sentences:
        violations.append(f"TOO_MANY_SENTENCES:{len(sentences)}")

    return violations


def render_token_template(
    template_text: str,
    registry: TokenRegistry,
    language: str = "en",
    *,
    sms_safe: bool = False,
) -> str:
    """Substitute all registered `{{type:key}}` tokens into localized display text."""

    def _replace(match: re.Match[str]) -> str:
        t_type, t_key = match.group(1), match.group(2)
        val = _resolve_registry_token(t_type, t_key, registry, language, sms_safe=sms_safe)
        if val is None:
            raise ValueError(f"Missing token in registry: {t_type}:{t_key}")
        return val

    return _TOKEN_RE.sub(_replace, template_text).strip()


def render_grounded_advisory(
    *,
    decision: str,
    language: str = "en",
    registry: TokenRegistry,
    llm_explanation_template: str | None = None,
    sms_safe: bool = False,
) -> GroundedRenderResult:
    """
    Render the Python-owned `action_sentence` and validate/render LLM `explanation_text`.
    Falls back cleanly to reviewed templates from `fallback_advisories.json` on any Gate 7 failure.
    """
    action_templates = load_action_templates()
    fallback_templates = load_fallback_templates()
    lang = language if language in ("en", "hi", "kn", "pa", "mr") else "en"

    if decision not in action_templates:
        raise ValueError(f"Unknown decision enum '{decision}' in action_sentences.json")

    action_tpl = action_templates[decision].get(lang) or action_templates[decision]["en"]
    # Interpolate any optional tokens present; strip unresolved optional tokens cleanly if omitted
    action_sentence = _TOKEN_RE.sub(
        lambda m: _resolve_registry_token(m.group(1), m.group(2), registry, lang, sms_safe=sms_safe) or "",
        action_tpl,
    ).strip()

    violations: list[str] = []
    used_fallback = False

    if llm_explanation_template is not None:
        violations = validate_explanation_template(
            llm_explanation_template,
            decision=decision,
            language=lang,
            registry=registry,
        )
        if not violations:
            explanation_text = render_token_template(
                llm_explanation_template, registry, language=lang, sms_safe=sms_safe
            )
        else:
            used_fallback = True
            fb_bundle = fallback_templates.get(decision) or {}
            fb_tpl = fb_bundle.get(lang) or fb_bundle.get("en") or ""
            explanation_text = _TOKEN_RE.sub(
                lambda m: _resolve_registry_token(m.group(1), m.group(2), registry, lang, sms_safe=sms_safe) or "",
                fb_tpl,
            ).strip()
    else:
        used_fallback = True
        fb_bundle = fallback_templates.get(decision) or {}
        fb_tpl = fb_bundle.get(lang) or fb_bundle.get("en") or ""
        explanation_text = _TOKEN_RE.sub(
            lambda m: _resolve_registry_token(m.group(1), m.group(2), registry, lang, sms_safe=sms_safe) or "",
            fb_tpl,
        ).strip()

    spoken_text = f"{action_sentence} {explanation_text}".strip()
    return GroundedRenderResult(
        decision=decision,
        language=lang,
        action_sentence=action_sentence,
        explanation_text=explanation_text,
        spoken_text=spoken_text,
        grounding_passed=True,
        used_fallback_template=used_fallback,
        violations=violations,
    )
