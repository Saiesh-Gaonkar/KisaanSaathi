"""
advisor/llm_explainer.py — Low-Latency Grounded Gemini Explanation Generator (Phase 2.5F).

Uses native google-genai SDK (`settings.get_genai_client()` on gemini-3.5-flash-lite)
with `thinking_level="minimal"` to synthesize 1-2 short qualitative sentences referencing ONLY
registered Gate 7 tokens (`{{n:...}}`, `{{t:...}}`, `{{time:...}}`, `{{date:...}}`).

Never passes untrusted user prompt-injection directives or raw numeric math inputs that encourage
numeral hallucination; every generated string is still strictly verified by Gate 7
(`render_grounded_advisory` / `validate_explanation_template`).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

from google.genai import types

from app.advisor.grounding_renderer import TokenRegistry
from app.config import settings

_LANG_LABELS: dict[str, str] = {
    "en": "English",
    "hi": "Hindi (Devanagari script)",
    "kn": "Kannada (Kannada script)",
    "pa": "Punjabi (Gurmukhi script)",
    "mr": "Marathi (Devanagari script)",
}

_DECISION_CUES: dict[str, tuple[str, str]] = {
    "IRRIGATE_NOW": (
        "Root-zone moisture depletion has reached the irrigation threshold and no qualifying rainfall is expected soon. Irrigate now to protect yield.",
        "Do NOT say skip irrigation, do not irrigate, hold irrigation, or wait.",
    ),
    "IRRIGATE_LATER": (
        "Irrigation will be needed shortly during the cooler scheduled time window to reduce evaporation loss and match power availability.",
        "Do NOT tell the farmer to irrigate right now or immediately, and do NOT say skip irrigation.",
    ),
    "SKIP_RAIN": (
        "Qualifying rainfall is expected in the forecast period to keep root-zone moisture safe, so skip irrigation today and inspect field moisture afterward.",
        "Do NOT tell the farmer to irrigate now, irrigate today, turn on pump, or start pump.",
    ),
    "SKIP_MOIST_SOIL": (
        "Current root-zone moisture remains sufficient for crop water demand, so pause before the next watering cycle.",
        "Do NOT tell the farmer to irrigate now, irrigate today, or start pump.",
    ),
    "NOT_APPLICABLE_RAINFED": (
        "Rainfed cultivation relies on natural rainfall rather than pumped water; conserve field moisture.",
        "Do NOT tell the farmer to irrigate now or turn on pump.",
    ),
    "STOP_PREHARVEST_DRAIN": (
        "Crop is nearing harvest readiness, so drain standing water to support uniform grain ripening and field access.",
        "Do NOT tell the farmer to irrigate now or apply water now.",
    ),
    "SPRAY_SAFE": (
        "Wind speed, temperature, and short-term rain outlook are favorable during the safe spray window; confirm approved agrochemical product and dose with KVK helpline.",
        "Do NOT say spray is unsafe, avoid spraying, or do not spray, and NEVER name a pesticide brand or chemical dosage.",
    ),
    "SPRAY_BLOCKED": (
        "Unfavorable wind, high heat, or expected rain makes spraying unsafe right now due to drift or wash-off risk; consult KVK helpline before choosing product or timing.",
        "Do NOT say safe to spray, spray now, spray today, or go ahead and spray, and NEVER name a pesticide brand or chemical dosage.",
    ),
    "MSP_RECOMMENDED": (
        "Government MSP procurement delivers strong net realization after transport and handling while avoiding buyer default risk; confirm procurement center slot availability.",
        "Do NOT say do not sell, avoid selling, or hold in cold storage, and NEVER write the word 'zero'.",
    ),
    "APMC_MANDI_RECOMMENDED": (
        "Nearby APMC mandi sale gives stronger expected net realization after transport, handling, and shrinkage deductions than holding today; check arrival timing.",
        "Do NOT say do not sell or hold in storage instead of selling.",
    ),
    "DIRECT_BUYER_RECOMMENDED": (
        "Direct buyer settlement returns strong deterministic net realization after transport and risk adjustments; verify custody PIN at handover.",
        "Do NOT say do not sell or hold in storage instead of selling.",
    ),
    "HOLD_COLD_STORAGE": (
        "Cold storage adds monthly facility rent, shrinkage, and working-capital interest reflected in the break-even threshold; past price moves do not guarantee future rates.",
        "Do NOT tell the farmer to sell now or sell immediately.",
    ),
    "HOLD_AMBIENT": (
        "On-farm godown storage avoids commercial cold-storage rent while factoring in shrinkage and interest in the break-even rate; historical trends are not forecasts.",
        "Do NOT tell the farmer to sell now or sell immediately.",
    ),
    "NPK_ADVISORY": (
        "Nutrient recommendation reflects Soil Health Card fertility status and regional agronomic practice; apply nitrogen in split doses per KVK guidance.",
        "Keep strictly qualitative except for allowed tokens.",
    ),
}

_SYSTEM_INSTRUCTION = (
    "You are an agronomy explanation writer for Indian farmers. "
    "Write strictly 1 or 2 concise plain sentences in the requested target language. "
    "Do NOT use bullet points, markdown, or headings.\n"
    "CRITICAL GROUNDING RULES (must never break):\n"
    "1. NEVER write ANY digits anywhere (no 0-9, no ०-९, no ೦-೯, no ੦-੯).\n"
    "2. NEVER write ANY spelled-out number words in ANY language "
    "(no zero, one, two, three, four, five, six, seven, eight, nine, ten, twelve, "
    "twenty, thirty, forty, fifty, hundred, thousand, lakh, crore, twice, thrice, dozen, "
    "ek, do, teen, चार, एक, दो, तीन, ಒಂದು, ಎರಡು, ಮೂರು, ਇੱਕ, ਦੋ, ਤਿੰਨ, etc.). "
    "Instead write qualitative words like 'today', 'this stage', 'shortly', 'soon', 'upcoming period', 'several hours', 'adequate moisture'.\n"
    "3. ONLY use exact placeholders listed in ALLOWED_TOKENS (copy spelling & braces verbatim, or omit tokens completely). "
    "NEVER invent new {{...}} tokens and NEVER mention chemical brands or dosages.\n"
    "4. Strictly obey the ACTION_CONSISTENCY constraint so you never contradict the core action."
)


@dataclass(frozen=True)
class ExplanationGenerationResult:
    template_text: str
    latency_ms: float
    prompt_token_count: int = 0
    thoughts_token_count: int = 0
    candidates_token_count: int = 0
    total_token_count: int = 0
    error: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def _format_allowed_tokens(registry: TokenRegistry) -> str:
    tokens: list[str] = []
    for k in sorted(registry.entities.keys()):
        tokens.append(f"{{{{t:{k}}}}} (text label for {k})")
    for k in sorted(registry.numbers.keys()):
        tokens.append(f"{{{{n:{k}}}}} (computed value for {k} with localized unit)")
    for k in sorted(registry.times.keys()):
        tokens.append(f"{{{{time:{k}}}}} (safe time window)")
    for k in sorted(registry.dates.keys()):
        tokens.append(f"{{{{date:{k}}}}} (target date)")
    return ", ".join(tokens) if tokens else "NONE (write purely qualitative prose with zero tokens)"


def _summarize_qualitative_context(decision: str, context: dict[str, Any] | None) -> str:
    if not context:
        return "Standard field conditions apply."
    hints: list[str] = []
    if context.get("stage"):
        hints.append(f"growth_stage={context['stage']}")
    if context.get("confidence"):
        hints.append(f"soil_tracking_confidence={context['confidence']}")
    if context.get("ppsw_warning"):
        hints.append("state_groundwater_transplanting_notice=present")
    if context.get("reasons"):
        # e.g., spray window reason codes like HIGH_WIND, RAIN_PROB_HIGH (qualitative only)
        hints.append(f"weather_factors={','.join(str(r) for r in context['reasons'])}")
    if context.get("soil_moisture_is_proxy"):
        hints.append("moisture_estimated_from_satellite_proxy=true")
    return "; ".join(hints) if hints else "Standard deterministic thresholds evaluated."


def generate_grounded_explanation(
    *,
    decision: str,
    language: str,
    registry: TokenRegistry,
    context: dict[str, Any] | None = None,
    temperature: float = 0.1,
    thinking_level: str = "minimal",
) -> ExplanationGenerationResult:
    """
    Call live `gemini-3.5-flash-lite` once to produce a 1-2 sentence templated explanation.
    """
    lang_label = _LANG_LABELS.get(language, "English")
    cue, constraint = _DECISION_CUES.get(
        decision,
        ("Summarize why this agricultural recommendation is safe and practical.", "Stay consistent with the decision."),
    )
    allowed_tokens_str = _format_allowed_tokens(registry)
    qual_context = _summarize_qualitative_context(decision, context)

    user_prompt = (
        f"TARGET_LANGUAGE: {lang_label}\n"
        f"DECISION: {decision}\n"
        f"AGRONOMIC_REASON: {cue}\n"
        f"QUALITATIVE_CONTEXT: {qual_context}\n"
        f"ALLOWED_TOKENS: {allowed_tokens_str}\n"
        f"ACTION_CONSISTENCY: {constraint}\n"
        "Output 1 or 2 short plain sentences ONLY. Zero digits and zero spelled-out number words."
    )

    client = settings.get_genai_client()
    t0 = time.perf_counter()
    try:
        response = client.models.generate_content(
            model=settings.GEMINI_MODEL,
            contents=user_prompt,
            config=types.GenerateContentConfig(
                http_options=types.HttpOptions(timeout=10000),
                system_instruction=_SYSTEM_INSTRUCTION,
                temperature=temperature,
                max_output_tokens=300,
                thinking_config=settings.build_thinking_config(thinking_level),
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            ),
        )
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        text = " ".join((response.text or "").strip().split())
        meta = getattr(response, "usage_metadata", None)
        p_tok = int(getattr(meta, "prompt_token_count", 0) or 0) if meta else 0
        th_tok = int(getattr(meta, "thoughts_token_count", 0) or 0) if meta else 0
        c_tok = int(getattr(meta, "candidates_token_count", 0) or 0) if meta else 0
        tot_tok = int(getattr(meta, "total_token_count", 0) or (p_tok + th_tok + c_tok)) if meta else 0
        return ExplanationGenerationResult(
            template_text=text,
            latency_ms=latency_ms,
            prompt_token_count=p_tok,
            thoughts_token_count=th_tok,
            candidates_token_count=c_tok,
            total_token_count=tot_tok,
        )
    except Exception as exc:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return ExplanationGenerationResult(
            template_text="",
            latency_ms=latency_ms,
            error=str(exc),
        )


def make_llm_explanation_callback(
    telemetry_log: list[ExplanationGenerationResult] | None = None,
    *,
    thinking_level: str = "minimal",
    temperature: float = 0.1,
) -> Callable[[str, TokenRegistry, str, dict[str, Any] | None], str | None]:
    """
    Build a callback compatible with `handle_advisor_turn(..., llm_explanation_fn=...)`
    that calls live Gemini and optionally appends token/latency telemetry per call.
    """

    def _callback(
        decision: str,
        registry: TokenRegistry,
        language: str = "en",
        context: dict[str, Any] | None = None,
    ) -> str | None:
        res = generate_grounded_explanation(
            decision=decision,
            language=language,
            registry=registry,
            context=context,
            temperature=temperature,
            thinking_level=thinking_level,
        )
        if telemetry_log is not None:
            telemetry_log.append(res)
        return res.template_text or None

    return _callback
