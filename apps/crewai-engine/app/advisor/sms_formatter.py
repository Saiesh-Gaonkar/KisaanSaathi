"""
sms_formatter.py — Exact GSM 03.38 / UCS-2 Character-Level SMS Encoding Detector (Phase 2.5D).

Inspects the FINAL rendered SMS string character-by-character against:
  - GSM 03.38 Basic Character Set (1 septet per character)
  - GSM 03.38 Basic Character Set Extension Table (^ { } \\ [ ~ ] | € \\f = 2 septets)
  - Otherwise falls back to UCS-2 (70 UTF-16 code units single part, 67 concatenated)

Never assumes encoding from language code; exact characters control encoding and segment math.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

SmsEncodingType = Literal["GSM-7", "UCS-2"]

# 3GPP TS 23.038 Section 6.2.1 GSM 7-bit default alphabet (1 septet each)
GSM7_BASIC_CHARS: frozenset[str] = frozenset(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ"
    "ÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿"
    "abcdefghijklmnopqrstuvwxyzäöñüà"
)

# 3GPP TS 23.038 Section 6.2.1.1 GSM 7-bit extension table (ESC 0x1B + char = 2 septets)
GSM7_EXTENSION_CHARS: frozenset[str] = frozenset("^{}\\[~]|€\f")

GSM7_SINGLE_LIMIT = 160
GSM7_CONCAT_LIMIT = 153
UCS2_SINGLE_LIMIT = 70
UCS2_CONCAT_LIMIT = 67


@dataclass(frozen=True)
class SmsAnalysis:
    text: str
    encoding: SmsEncodingType
    unit_count: int          # septets for GSM-7, UTF-16 code units for UCS-2
    single_part_max: int     # 160 for GSM-7, 70 for UCS-2
    segments: int
    fits_single_part: bool
    non_gsm7_chars: tuple[str, ...] = ()


def sanitize_english_for_gsm7(text: str) -> str:
    """
    Replace common non-GSM-7 typography in English templates (₹, °, curly quotes, dashes)
    with GSM-7 equivalents so English alerts fit cleanly into 160-septet SMS parts.
    """
    replacements = {
        "₹": "Rs.",
        "°": " ",
        "‘": "'",
        "’": "'",
        "“": '"',
        "”": '"',
        "—": "-",
        "–": "-",
        "…": "...",
        "`": "'",
    }
    out = text
    for bad, good in replacements.items():
        out = out.replace(bad, good)
    # Collapse double spaces around degree replacement like "35 C"
    out = " ".join(out.split())
    return out


def analyze_sms(text: str) -> SmsAnalysis:
    """
    Inspect every character of the rendered SMS string to determine exact GSM-7 vs UCS-2
    encoding, septet/character count, and segment count.
    """
    if not text:
        return SmsAnalysis(
            text="",
            encoding="GSM-7",
            unit_count=0,
            single_part_max=GSM7_SINGLE_LIMIT,
            segments=1,
            fits_single_part=True,
        )

    septets = 0
    bad_chars: list[str] = []
    for ch in text:
        if ch in GSM7_BASIC_CHARS:
            septets += 1
        elif ch in GSM7_EXTENSION_CHARS:
            septets += 2
        else:
            if ch not in bad_chars:
                bad_chars.append(ch)

    if not bad_chars:
        segments = 1 if septets <= GSM7_SINGLE_LIMIT else math.ceil(septets / GSM7_CONCAT_LIMIT)
        return SmsAnalysis(
            text=text,
            encoding="GSM-7",
            unit_count=septets,
            single_part_max=GSM7_SINGLE_LIMIT,
            segments=segments,
            fits_single_part=septets <= GSM7_SINGLE_LIMIT,
            non_gsm7_chars=(),
        )

    # UCS-2 counts UTF-16 code units (BMP chars = 1, supplementary Unicode chars = 2)
    ucs2_units = len(text.encode("utf-16-be")) // 2
    segments = 1 if ucs2_units <= UCS2_SINGLE_LIMIT else math.ceil(ucs2_units / UCS2_CONCAT_LIMIT)
    return SmsAnalysis(
        text=text,
        encoding="UCS-2",
        unit_count=ucs2_units,
        single_part_max=UCS2_SINGLE_LIMIT,
        segments=segments,
        fits_single_part=ucs2_units <= UCS2_SINGLE_LIMIT,
        non_gsm7_chars=tuple(bad_chars),
    )


def format_sms_preview(
    text: str,
    *,
    language: str = "en",
    prefer_gsm7_for_english: bool = False,
) -> SmsAnalysis:
    """
    Build SMS preview and analyze final rendered characters.
    If `prefer_gsm7_for_english=True` and `language == 'en'`, sanitizes ₹/°/smart-quotes
    to GSM-7 safe equivalents before analyzing characters.
    """
    rendered = sanitize_english_for_gsm7(text) if (prefer_gsm7_for_english and language == "en") else text
    return analyze_sms(rendered)
