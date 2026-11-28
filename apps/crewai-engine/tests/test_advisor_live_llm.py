"""
test_advisor_live_llm.py — Gate 2.5F Stochastic Live-LLM Benchmark (`@pytest.mark.slow`).

Runs 20 stochastic trials per representative query against LIVE `gemini-3.5-flash-lite`
(via Vertex AI / configured `settings.get_genai_client()`):
  Fast Path (`P95 < 4.0s`):
    1. Fast Irrigation (`IRRIGATION_CHECK` -> `IRRIGATE_NOW`)
    2. Paddy AWD (`IRRIGATION_CHECK` on paddy with `standing_water_observed=False`)
    3. Spray Window (`SPRAY_WINDOW` -> `SPRAY_SAFE`)
    4. Direct Sell/Hold + MSP (`SELL_OR_HOLD` on PB wheat)
  Heavy Path (`P95 < 12.0s`):
    5. SHC Vision (`SHC_SCAN` multimodal OCR via live `gemini-3.5-flash-lite`)

Asserts & Reports:
  - `final_safe_grounding_rate == 100%` (zero ungrounded numbers/prose leak to farmer)
  - `first_pass_grounding_rate >= 90%` (passes WITHOUT deterministic fallback template)
  - Fast Path P95 < 4.0s, Heavy Path P95 < 12.0s
  - Average `prompt_tokens`, `thoughts_tokens`, and `candidates_tokens`

Run command:
  pytest tests/test_advisor_live_llm.py -m slow -v -s
"""

from __future__ import annotations

import base64
import io
import json
import math
import time
from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from PIL import Image, ImageDraw, ImageFont

from app.advisor.llm_explainer import ExplanationGenerationResult, make_llm_explanation_callback
from app.advisor.router import handle_advisor_turn
from app.advisor.schemas import AdvisorTurnRequest
from app.advisor.sms_formatter import analyze_sms
from app.config import settings
from app.tools import soil_tools
from tests.test_advisor_golden_mock import _build_scenario, _mock_http_response

TRIALS_PER_SCENARIO = 20


def _percentile(values: list[float], pct: float) -> float:
    assert values
    ordered = sorted(values)
    idx = min(len(ordered) - 1, math.ceil(pct * len(ordered)) - 1)
    return ordered[max(0, idx)]


def _build_synthetic_shc_base64() -> str:
    """Create a compact, crisp synthetic Soil Health Card JPEG image in memory."""
    img = Image.new("RGB", (640, 360), color=(252, 252, 246))
    draw = ImageDraw.Draw(img)
    try:
        font_title = ImageFont.load_default(size=20)
        font_body = ImageFont.load_default(size=16)
    except TypeError:
        font_title = ImageFont.load_default()
        font_body = ImageFont.load_default()

    draw.rectangle([(8, 8), (632, 352)], outline=(40, 110, 50), width=3)
    draw.text((20, 18), "GOVERNMENT OF INDIA - SOIL HEALTH CARD", fill=(20, 80, 30), font=font_title)
    lines = [
        "Sample ID: SHC-2026-DWD-01",
        "District: Dharwad | State: Karnataka",
        "Soil Type: black_cotton | Texture: clay_loam",
        "pH: 7.4 | EC: 0.45 dS/m | Organic Carbon (OC): 0.58 %",
        "Available Nitrogen (N): 210 kg/ha",
        "Available Phosphorus (P): 18 kg/ha",
        "Available Potassium (K): 290 kg/ha",
        "Test Date: 2026-10-15",
    ]
    y = 58
    for line in lines:
        draw.text((22, y), line, fill=(20, 20, 20), font=font_body)
        y += 34

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _warmup_gemini_client() -> float:
    t0 = time.perf_counter()
    client = settings.get_genai_client()
    from google.genai import types

    _ = client.models.generate_content(
        model=settings.GEMINI_MODEL,
        contents="Reply OK",
        config=types.GenerateContentConfig(
            max_output_tokens=16,
            thinking_config=settings.build_thinking_config("minimal"),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        ),
    )
    return round((time.perf_counter() - t0) * 1000.0, 2)


@pytest.mark.slow
def test_live_llm_stochastic_20_trials_per_representative_query(monkeypatch):
    monkeypatch.setenv("DATA_GOV_API_KEY", "test-gov-key")
    test_now = datetime(2026, 11, 26, 2, 0, tzinfo=timezone.utc)
    warmup_ms = _warmup_gemini_client()
    shc_b64 = _build_synthetic_shc_base64()

    scenarios = [
        {
            "name": "Fast Irrigation",
            "path_tier": "fast",
            "scenario_profile": "ka_tomato_dry",
            "text": "Should I irrigate my tomato field today?",
            "language": "en",
            "standing_water_observed": None,
            "image_base64": None,
            "expected_intent": "IRRIGATION_CHECK",
            "expected_decision": "IRRIGATE_NOW",
        },
        {
            "name": "Paddy AWD",
            "path_tier": "fast",
            "scenario_profile": "pb_paddy_transplanted",
            "text": "Should I irrigate paddy now?",
            "language": "en",
            "standing_water_observed": False,
            "image_base64": None,
            "expected_intent": "IRRIGATION_CHECK",
            "expected_decision": "IRRIGATE_NOW",
        },
        {
            "name": "Spray Window",
            "path_tier": "fast",
            "scenario_profile": "ka_tomato_dry",
            "text": "Is weather safe for spraying today?",
            "language": "en",
            "standing_water_observed": None,
            "image_base64": None,
            "expected_intent": "SPRAY_WINDOW",
            "expected_decision": "SPRAY_SAFE",
        },
        {
            "name": "Direct Sell/Hold+MSP",
            "path_tier": "fast",
            "scenario_profile": "pb_wheat_batch_400qtl",
            "text": "Should I sell wheat at MSP or hold in godown?",
            "language": "en",
            "standing_water_observed": None,
            "image_base64": None,
            "expected_intent": "SELL_OR_HOLD",
            "expected_decision": "MSP_RECOMMENDED",
        },
        {
            "name": "SHC Vision",
            "path_tier": "heavy",
            "scenario_profile": "ka_tomato_dry",
            "text": "Scan this Soil Health Card photo",
            "language": "en",
            "standing_water_observed": None,
            "image_base64": shc_b64,
            "expected_intent": "SHC_SCAN",
            "expected_decision": None,
        },
    ]

    fast_latencies_ms: list[float] = []
    heavy_latencies_ms: list[float] = []
    fast_first_pass_total = 0
    fast_trials_total = 0
    all_safe_grounding_total = 0
    all_trials_total = 0
    all_token_rows: list[dict[str, int]] = []
    report_rows: list[dict] = []

    for sc in scenarios:
        sc_latencies: list[float] = []
        sc_first_pass = 0
        sc_safe = 0
        sc_ocr_ok = 0
        sc_tokens: list[dict[str, int]] = []

        for trial_idx in range(TRIALS_PER_SCENARIO):
            db, env_ctx, _ = _build_scenario(sc["scenario_profile"])
            uid = env_ctx["uid"]
            telem_log: list[ExplanationGenerationResult] = []
            shc_usage: dict[str, int] = {}

            def _fake_httpx_get(url, params=None, timeout=None, _env=env_ctx):
                if "open-meteo" in str(url):
                    return _mock_http_response(_env["weather_payload"])
                return _mock_http_response(_env["mandi_payload"])

            real_shc_fn = soil_tools._extract_shc_with_gemini

            def _wrapped_shc(image_bytes_or_gcs_uri, *, mime_type="image/jpeg", usage_out=None, _u=shc_usage):
                return real_shc_fn(image_bytes_or_gcs_uri, mime_type=mime_type, usage_out=_u)

            req = AdvisorTurnRequest(
                uid=uid,
                text=sc["text"],
                language=sc["language"],
                standing_water_observed=sc["standing_water_observed"],
                image_base64=sc["image_base64"],
            )

            llm_cb = make_llm_explanation_callback(telem_log, thinking_level="minimal", temperature=0.1)
            t0 = time.perf_counter()
            with (
                patch("httpx.get", side_effect=_fake_httpx_get),
                patch("app.tools.soil_tools._extract_shc_with_gemini", side_effect=_wrapped_shc),
            ):
                resp = handle_advisor_turn(
                    req,
                    db=db,
                    resolved_uid=uid,
                    now=test_now,
                    llm_explanation_fn=llm_cb if sc["path_tier"] == "fast" else None,
                )
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            sc_latencies.append(elapsed_ms)
            all_trials_total += 1

            assert resp.intent == sc["expected_intent"]
            assert resp.grounding_passed is True
            sms_check = analyze_sms(resp.sms_preview)
            assert resp.sms_encoding == sms_check.encoding
            assert resp.sms_segments == sms_check.segments
            sc_safe += 1
            all_safe_grounding_total += 1

            if sc["path_tier"] == "fast":
                fast_latencies_ms.append(elapsed_ms)
                fast_trials_total += 1
                fields = resp.card_summary.fields
                actual_dec = fields.get("decision") or fields.get("recommended_decision")
                assert actual_dec == sc["expected_decision"]
                if not resp.used_fallback_template:
                    sc_first_pass += 1
                    fast_first_pass_total += 1
                if telem_log:
                    t_item = telem_log[-1]
                    sc_tokens.append({
                        "prompt_token_count": t_item.prompt_token_count,
                        "thoughts_token_count": t_item.thoughts_token_count,
                        "candidates_token_count": t_item.candidates_token_count,
                    })
                    all_token_rows.append(sc_tokens[-1])
            else:
                heavy_latencies_ms.append(elapsed_ms)
                assert resp.pending_action is not None
                assert resp.pending_action.action_type == "SAVE_SOIL_PROFILE"
                sp = resp.pending_action.payload["soil_profile"]
                ocr_good = (
                    abs(float(sp.get("ph") or 0) - 7.4) <= 0.3
                    and abs(float(sp.get("n_kg_ha") or 0) - 210.0) <= 10.0
                    and abs(float(sp.get("k_kg_ha") or 0) - 290.0) <= 15.0
                )
                if ocr_good:
                    sc_ocr_ok += 1
                if shc_usage:
                    sc_tokens.append({
                        "prompt_token_count": shc_usage["prompt_token_count"],
                        "thoughts_token_count": shc_usage["thoughts_token_count"],
                        "candidates_token_count": shc_usage["candidates_token_count"],
                    })
                    all_token_rows.append(sc_tokens[-1])

        avg_p = round(sum(r["prompt_token_count"] for r in sc_tokens) / max(1, len(sc_tokens)), 1)
        avg_th = round(sum(r["thoughts_token_count"] for r in sc_tokens) / max(1, len(sc_tokens)), 1)
        avg_c = round(sum(r["candidates_token_count"] for r in sc_tokens) / max(1, len(sc_tokens)), 1)
        row = {
            "scenario": sc["name"],
            "tier": sc["path_tier"],
            "trials": TRIALS_PER_SCENARIO,
            "final_safe_grounding_pct": round(100.0 * sc_safe / TRIALS_PER_SCENARIO, 1),
            "first_pass_or_ocr_pct": round(
                100.0 * (sc_first_pass if sc["path_tier"] == "fast" else sc_ocr_ok) / TRIALS_PER_SCENARIO,
                1,
            ),
            "p50_ms": round(_percentile(sc_latencies, 0.50), 1),
            "p95_ms": round(_percentile(sc_latencies, 0.95), 1),
            "avg_prompt_tokens": avg_p,
            "avg_thoughts_tokens": avg_th,
            "avg_candidates_tokens": avg_c,
        }
        report_rows.append(row)

    fast_first_pass_pct = 100.0 * fast_first_pass_total / fast_trials_total
    final_safe_pct = 100.0 * all_safe_grounding_total / all_trials_total
    fast_p50_s = _percentile(fast_latencies_ms, 0.50) / 1000.0
    fast_p95_s = _percentile(fast_latencies_ms, 0.95) / 1000.0
    heavy_p50_s = _percentile(heavy_latencies_ms, 0.50) / 1000.0
    heavy_p95_s = _percentile(heavy_latencies_ms, 0.95) / 1000.0
    overall_avg_prompt = round(sum(r["prompt_token_count"] for r in all_token_rows) / max(1, len(all_token_rows)), 1)
    overall_avg_thoughts = round(sum(r["thoughts_token_count"] for r in all_token_rows) / max(1, len(all_token_rows)), 1)
    overall_avg_cand = round(sum(r["candidates_token_count"] for r in all_token_rows) / max(1, len(all_token_rows)), 1)

    summary = {
        "model": settings.GEMINI_MODEL,
        "provider": "vertex_ai" if settings.GOOGLE_GENAI_USE_VERTEXAI else "gemini_developer_api",
        "location": settings.GOOGLE_CLOUD_LOCATION,
        "warmup_ms": warmup_ms,
        "trials_per_scenario": TRIALS_PER_SCENARIO,
        "total_trials": all_trials_total,
        "final_safe_grounding_rate_pct": round(final_safe_pct, 2),
        "first_pass_grounding_rate_pct": round(fast_first_pass_pct, 2),
        "fast_path_p50_s": round(fast_p50_s, 3),
        "fast_path_p95_s": round(fast_p95_s, 3),
        "heavy_path_p50_s": round(heavy_p50_s, 3),
        "heavy_path_p95_s": round(heavy_p95_s, 3),
        "avg_prompt_tokens": overall_avg_prompt,
        "avg_thoughts_tokens": overall_avg_thoughts,
        "avg_candidates_tokens": overall_avg_cand,
        "scenarios": report_rows,
    }
    print("\n=== GATE 2.5F LIVE-LLM BENCHMARK REPORT ===")
    print(json.dumps(summary, indent=2))

    # Required Pass Criteria (Spec 2.5F)
    assert final_safe_pct == 100.0
    assert fast_first_pass_pct >= 90.0, f"first_pass_grounding_rate={fast_first_pass_pct:.1f}% < 90%"
    assert fast_p95_s < 4.0, f"Fast Path P95={fast_p95_s:.3f}s >= 4.0s"
    assert heavy_p95_s < 12.0, f"Heavy Path P95={heavy_p95_s:.3f}s >= 12.0s"
    assert report_rows[-1]["first_pass_or_ocr_pct"] >= 90.0, "SHC Vision OCR accuracy < 90%"
