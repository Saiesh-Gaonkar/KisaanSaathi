"""
test_grounding_renderer.py — Gate 2.5D verification tests.

Verifies:
  - Digit-free typed tokens ({{n:et_zero_mm}}, {{t:variety_code}}, {{time:window}}, {{date:harvest}})
    pass cleanly without false positives (including Indian digit grouping + unit pluralization)
  - Token keys containing digits or unregistered tokens fail validation & trigger fallback
  - Raw digits in ASCII, Devanagari, Kannada, and Gurmukhi scripts fail validation
  - Per-language number-word detector catches "two days", "दो दिन", "ಎರಡು ದಿನ", "ਦੋ ਦਿਨ", "एक", "ek", "ondu"
    while avoiding false positives on words like "done", "someone", "content", "do not spray"
  - Contradictory action verbs (e.g., "irrigate now" on SKIP_RAIN) fail & set used_fallback_template=True
  - > 2 sentences in LLM explanation triggers fallback
  - SMS detector identifies GSM-7 vs UCS-2 from final rendered characters
    (English with ₹ or ° -> UCS-2 70-char cap; English with Rs. / C -> GSM-7 160-septet cap;
     extension chars ^{}\\[~]|€ count 2 septets each; Indic scripts -> UCS-2)
  - All templates in action_sentences.json and fallback_advisories.json contain zero raw digits/number words
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.advisor.grounding_renderer import (
    TokenRegistry,
    format_indian_number,
    load_action_templates,
    load_fallback_templates,
    render_grounded_advisory,
    validate_explanation_template,
)
from app.advisor.schemas import NumberSpec
from app.advisor.sms_formatter import analyze_sms, format_sms_preview


class TestTypedTokensAndIndianFormatting:
    def test_indian_number_grouping_and_pluralization(self):
        assert format_indian_number(Decimal("125000.5"), decimals=2, format_style="indian_currency") == "₹1,25,000.50"
        assert format_indian_number(Decimal("125000.5"), decimals=2, format_style="indian_currency", sms_safe=True) == "Rs. 1,25,000.50"
        assert format_indian_number(Decimal("1250000"), decimals=0, format_style="indian_number") == "12,50,000"
        assert format_indian_number(Decimal("500"), decimals=0, format_style="indian_number") == "500"

    def test_digit_free_tokens_pass_without_false_positives(self):
        reg = TokenRegistry(
            numbers={
                "et_zero_mm": NumberSpec(value=Decimal("4.2"), unit_key="mm", decimals=1, format_style="plain"),
                "gross_mm": NumberSpec(value=Decimal("49.56"), unit_key="mm", decimals=2, format_style="plain"),
                "total_liters": NumberSpec(value=Decimal("200562.38"), unit_key="liters", decimals=2, format_style="indian_number"),
                "one_hour": NumberSpec(value=Decimal("1"), unit_key="hours", decimals=0, format_style="plain"),
            },
            entities={
                "crop_name": "Paddy",
                "variety_code": "PR-126",
                "kvk_helpline": "1800-180-1551",
            },
            times={"window": "6:00 AM-9:00 AM"},
            dates={"harvest": "2026-11-30"},
        )
        llm_prose = (
            "Crop {{t:variety_code}} has reached trigger depletion with reference ET of {{n:et_zero_mm}} today. "
            "Run the pump for {{n:one_hour}} during {{time:window}} before harvest around {{date:harvest}}."
        )
        res = render_grounded_advisory(
            decision="IRRIGATE_NOW",
            language="en",
            registry=reg,
            llm_explanation_template=llm_prose,
        )
        assert res.grounding_passed is True
        assert res.used_fallback_template is False
        assert res.violations == []
        assert "PR-126" in res.explanation_text
        assert "4.2 mm" in res.explanation_text
        assert "1 hour" in res.explanation_text
        assert "6:00 AM-9:00 AM" in res.explanation_text
        assert "2026-11-30" in res.explanation_text
        assert "Irrigate Paddy now with 49.56 mm (2,00,562.38 liters total)." == res.action_sentence

    def test_false_positive_safe_words_do_not_fail_en_check(self):
        reg = TokenRegistry(entities={"crop_name": "Tomato"})
        # Words like "done", "someone", "content", "do not irrigate" must NOT trigger number-word failures
        llm_prose = "Moisture content remains healthy and someone verified the field is done. Do not irrigate today."
        violations = validate_explanation_template(
            llm_prose,
            decision="SKIP_MOIST_SOIL",
            language="en",
            registry=reg,
        )
        assert violations == []


class TestGroundingViolationsAndFallback:
    def test_token_key_with_digit_and_unknown_key_rejected(self):
        reg = TokenRegistry(
            numbers={"et_mm": NumberSpec(value=Decimal("4.0"), unit_key="mm", decimals=1)},
            entities={"crop_name": "Tomato"},
        )
        v_digit_key = validate_explanation_template(
            "Loss was {{n:et_0}} today.",
            decision="SKIP_RAIN",
            language="en",
            registry=reg,
        )
        assert any("INVALID_TOKEN_SYNTAX" in v for v in v_digit_key)

        v_missing = validate_explanation_template(
            "Loss was {{n:unregistered_metric}} today.",
            decision="SKIP_RAIN",
            language="en",
            registry=reg,
        )
        assert "UNREGISTERED_TOKEN:n:unregistered_metric" in v_missing

    @pytest.mark.parametrize(
        "prose,lang",
        [
            ("Apply 25 mm water today.", "en"),          # ASCII digits
            ("आज २५ मिमी पानी दें।", "hi"),               # Devanagari digits
            ("ಇಂದು ೨೫ ಮಿಮೀ ನೀರು ಕೊಡಿ.", "kn"),           # Kannada digits
            ("ਅੱਜ ੨੫ ਮਿਮੀ ਪਾਣੀ ਦਿਓ।", "pa"),             # Gurmukhi digits
        ],
    )
    def test_raw_digits_in_any_script_trigger_fallback(self, prose, lang):
        reg = TokenRegistry(
            numbers={"forecast_rain_mm": NumberSpec(value=Decimal("20"), unit_key="mm", decimals=0)},
            entities={"crop_name": "Tomato"},
        )
        res = render_grounded_advisory(
            decision="SKIP_RAIN",
            language=lang,
            registry=reg,
            llm_explanation_template=prose,
        )
        assert res.used_fallback_template is True
        assert "RAW_DIGIT_OUTSIDE_TOKEN" in res.violations

    @pytest.mark.parametrize(
        "prose,lang",
        [
            ("Rain expected over two days.", "en"),
            ("अगले दो दिन बारिश होने की उम्मीद है।", "hi"),
            ("अगले do din बारिश हो सकती है।", "hi"),
            ("ಮುಂದಿನ ಎರಡು ದಿನ ಮಳೆ ಬರಬಹುದು.", "kn"),
            ("mundina eradu dina male barabahudu.", "kn"),
            ("ਅਗਲੇ ਦੋ ਦਿਨ ਮੀਂਹ ਦੀ ਉਮੀਦ ਹੈ।", "pa"),
            ("पुढील दोन दिवस पाऊस पडेल.", "mr"),
        ],
    )
    def test_per_language_number_word_detector_catches_spelled_numbers(self, prose, lang):
        reg = TokenRegistry(
            numbers={"forecast_rain_mm": NumberSpec(value=Decimal("20"), unit_key="mm", decimals=0)},
            entities={"crop_name": "Tomato"},
        )
        res = render_grounded_advisory(
            decision="SKIP_RAIN",
            language=lang,
            registry=reg,
            llm_explanation_template=prose,
        )
        assert res.used_fallback_template is True
        assert any(v.startswith("NUMBER_WORD_DETECTED:") for v in res.violations)

    def test_contradictory_action_verb_triggers_fallback(self):
        reg = TokenRegistry(
            numbers={"forecast_rain_mm": NumberSpec(value=Decimal("18.5"), unit_key="mm", decimals=1)},
            entities={"crop_name": "Wheat"},
        )
        res = render_grounded_advisory(
            decision="SKIP_RAIN",
            language="en",
            registry=reg,
            llm_explanation_template="Rain is likely soon, so you should irrigate now immediately.",
        )
        assert res.used_fallback_template is True
        assert "CONTRADICTORY_ACTION_VERB:SKIP_RAIN" in res.violations
        # Core action sentence remains Python-owned SKIP_RAIN sentence
        assert res.action_sentence.startswith("Skip irrigation for Wheat today")
        assert "Hold irrigation" in res.explanation_text

    def test_more_than_two_sentences_triggers_fallback(self):
        reg = TokenRegistry(entities={"crop_name": "Onion"})
        res = render_grounded_advisory(
            decision="SKIP_MOIST_SOIL",
            language="en",
            registry=reg,
            llm_explanation_template="Sentence alpha. Sentence beta. Sentence gamma.",
        )
        assert res.used_fallback_template is True
        assert "TOO_MANY_SENTENCES:3" in res.violations


class TestTemplateCatalogHygiene:
    def test_all_action_and_fallback_templates_have_zero_raw_digits_or_number_words(self):
        action_tpls = load_action_templates()
        fallback_tpls = load_fallback_templates()
        reg = TokenRegistry(
            numbers={
                "gross_mm": NumberSpec(value=Decimal("45.0"), unit_key="mm", decimals=1),
                "total_liters": NumberSpec(value=Decimal("182108.70"), unit_key="liters", decimals=2, format_style="indian_number"),
                "forecast_rain_mm": NumberSpec(value=Decimal("20.0"), unit_key="mm", decimals=1),
                "effective_price": NumberSpec(value=Decimal("2552.30"), unit_key="inr_per_qtl", decimals=2, format_style="indian_currency"),
                "net_realization": NumberSpec(value=Decimal("255229.90"), decimals=2, format_style="indian_currency"),
                "breakeven_price": NumberSpec(value=Decimal("2602.32"), unit_key="inr_per_qtl", decimals=2, format_style="indian_currency"),
                "hold_days": NumberSpec(value=Decimal("90"), unit_key="days", decimals=0),
                "n_dose": NumberSpec(value=Decimal("155"), unit_key="kg_ha", decimals=0),
                "p_dose": NumberSpec(value=Decimal("75"), unit_key="kg_ha", decimals=0),
                "k_dose": NumberSpec(value=Decimal("30"), unit_key="kg_ha", decimals=0),
            },
            entities={
                "crop_name": "Wheat",
                "kvk_helpline": "KVK-HELPLINE",
                "buyer_name": "FreshMart",
                "mandi_name": "Hubballi APMC",
            },
            times={"window": "6:00 AM-9:00 AM"},
            dates={"harvest": "2026-11-30"},
        )
        for source_name, catalog in (("action_sentences", action_tpls), ("fallback_advisories", fallback_tpls)):
            for decision, langs in catalog.items():
                if decision.startswith("_"):
                    continue
                for lang in ("en", "hi", "kn", "pa", "mr"):
                    assert lang in langs, f"Missing {lang} in {source_name}.{decision}"
                    violations = validate_explanation_template(
                        langs[lang],
                        decision=decision,
                        language=lang,
                        registry=reg,
                        max_sentences=2,
                    )
                    assert violations == [], f"{source_name}.{decision}.{lang} failed hygiene: {violations}"


class TestSmsEncodingDetector:
    def test_english_with_rupee_or_degree_symbol_detected_as_ucs2_70_cap(self):
        with_rupee = analyze_sms("Sell Wheat MSP ₹2,552.30/qtl net.")
        assert with_rupee.encoding == "UCS-2"
        assert with_rupee.single_part_max == 70
        assert "₹" in with_rupee.non_gsm7_chars

        with_degree = analyze_sms("Do not spray: temp is 36°C.")
        assert with_degree.encoding == "UCS-2"
        assert with_degree.single_part_max == 70
        assert "°" in with_degree.non_gsm7_chars

        with_curly = analyze_sms("Don’t irrigate today.")
        assert with_curly.encoding == "UCS-2"

    def test_english_with_rs_and_c_detected_as_gsm7_160_cap(self):
        gsm = analyze_sms("Sell Wheat MSP Rs. 2,552.30/qtl net; temp 36 C.")
        assert gsm.encoding == "GSM-7"
        assert gsm.single_part_max == 160
        assert gsm.segments == 1
        assert gsm.fits_single_part is True

        normalized = format_sms_preview(
            "Sell Wheat MSP ₹2,552.30/qtl; temp 36°C.",
            language="en",
            prefer_gsm7_for_english=True,
        )
        assert normalized.encoding == "GSM-7"
        assert "Rs." in normalized.text

    def test_gsm7_extension_chars_count_two_septets(self):
        # 159 'a' + '^' (2 septets) = 161 septets -> exceeds 160 -> 2 segments in GSM-7
        msg = ("a" * 159) + "^"
        res = analyze_sms(msg)
        assert res.encoding == "GSM-7"
        assert res.unit_count == 161
        assert res.segments == 2
        assert res.fits_single_part is False

        # Exactly 160 septets fits single part
        msg_160 = ("a" * 158) + "^"
        res_160 = analyze_sms(msg_160)
        assert res_160.encoding == "GSM-7"
        assert res_160.unit_count == 160
        assert res_160.segments == 1

    @pytest.mark.parametrize(
        "text",
        [
            "अभी गेहूं में सिंचाई करें।",
            "ಈಗ ಟೊಮ್ಯಾಟೋ ಬೆಳೆಗೆ ನೀರು ಹಾಯಿಸಿ.",
            "ਹੁਣ ਕਣਕ ਨੂੰ ਪਾਣੀ ਦਿਓ।",
            "आता कांद्यास पाणी द्या.",
        ],
    )
    def test_indic_sms_detected_as_ucs2(self, text):
        res = analyze_sms(text)
        assert res.encoding == "UCS-2"
        assert res.single_part_max == 70
