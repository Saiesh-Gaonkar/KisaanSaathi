"""
test_tools_and_mcp.py — Verification Gate 2.5C & Phase 2 Shared Tools, Cache Freshness, SHC Vision,
Distributed Rate Limiter, and Authenticated Stateless MCP Server.
"""

from __future__ import annotations

import asyncio
import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.advisor.schemas import PendingAction
from app.grounding import render_rationale, verify_numeric_grounding
from app.main import app
from app.mcp_server import mcp
from app.rate_limit import enforce_rate_limit
from app.schemas import CropDiseaseClassification, ToolResponse, WeatherData
from app.tools.disease_tool import run_diagnose_leaf
from app.tools.market_tools import fetch_mandi_prices
from app.tools.routing_tools import get_decay_rate, get_distance
from app.tools.soil_tool import fetch_soil_profile
from app.tools.soil_tools import ShcExtractedProfile, extract_shc_photo, get_district_soil
from app.tools.weather_tool import fetch_weather
from app.tools.weather_tools import fetch_weather_with_history
from tests.test_concurrency import FakeFirestore

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def _load_fixture(name: str) -> dict:
    with open(FIXTURES_DIR / name, encoding="utf-8") as f:
        return json.load(f)


def _mock_httpx_response(payload: dict, status_code: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    resp.raise_for_status = MagicMock()
    return resp


# ═══════════════════════════════════════════════════════════════════════════
# Phase 2 Baseline Gate Tests (/tools/* + Fallbacks + Leaf Guard + Gate 7)
# ═══════════════════════════════════════════════════════════════════════════

def test_gate5_all_external_apis_blocked_fallback_cleanly():
    with patch("httpx.get", side_effect=httpx.ConnectError("network blocked")):
        w = fetch_weather(lat=15.3647, lng=75.1240, district="Dharwad", days=3)
        assert w.is_fallback is True
        assert w.source == "cached_district_weather"
        assert w.fetched_at.endswith("Z")
        assert len(w.data.daily_forecast) == 3

        s = fetch_soil_profile(lat=15.3647, lng=75.1240, district="Dharwad")
        assert s.is_fallback is True
        assert s.source == "district_soil_health_fallback"
        assert s.data.ph > 0

        m = fetch_mandi_prices(crop_id="onion", state="Karnataka", district="Dharwad")
        assert m.is_fallback is True
        assert m.source == "cached_mandi_prices"
        assert m.data.glut_detected is True
        assert m.data.mandi_fee_schedule.mode == "karnataka_statutory"

        dist = json.loads(get_distance.run(origin="Hubballi", destination="Belagavi"))
        assert dist["source"] == "local_matrix"
        assert dist["distance_km"] == 98.0


def test_gate5_diagnose_leaf_low_confidence_guardrail():
    low_conf = CropDiseaseClassification(
        crop_id="tomato",
        disease_label="tomato_early_blight",
        confidence=0.52,
        severity="moderate",
    )
    resp = run_diagnose_leaf(
        crop_hint="tomato",
        district="Dharwad",
        classifier_override=low_conf,
    )
    assert resp.data.confidence == 0.52
    assert resp.data.treatment_id is None
    assert resp.data.chemical_active is None
    assert resp.data.dosage is None
    assert resp.data.escalated_to_kvk is True
    assert "Krishi Vigyan Kendra (KVK)" in resp.data.kvk_advisory


def test_gate5_diagnose_leaf_rain_spray_guard():
    high_conf = CropDiseaseClassification(
        crop_id="tomato",
        disease_label="tomato_early_blight",
        confidence=0.91,
        severity="moderate",
    )
    with patch("app.tools.disease_tool.fetch_weather") as mock_weather:
        mock_weather.return_value = ToolResponse[WeatherData](
            tool_name="get_weather",
            source="mock_rain",
            fetched_at="2026-11-26T00:00:00Z",
            is_fallback=False,
            data=WeatherData(
                lat=15.36,
                lng=75.12,
                district="Dharwad",
                days=1,
                temp_min_c=19.0,
                temp_max_c=27.0,
                humidity_pct=88.0,
                rain_mm_24h=14.0,
                rain_prob_12h_pct=75.0,
                rain_prob_72h_pct=80.0,
                et0_mm_day=2.5,
                soil_moisture_0_27cm=0.35,
            ),
        )
        resp = run_diagnose_leaf(
            crop_hint="tomato",
            district="Dharwad",
            classifier_override=high_conf,
        )

    assert resp.data.treatment_id == "trt_tomato_early_blight"
    assert resp.data.escalated_to_kvk is False
    assert resp.data.spray_weather_checked is True
    assert resp.data.spray_safe_now is False
    assert resp.data.rain_prob_12h_pct == 75.0
    assert "DO NOT SPRAY TODAY" in resp.data.localized_advice["en"]


def test_gate7_grounding_and_localized_templates():
    formula_out = {
        "net_realization": 74772.50,
        "effective_price_per_qtl": 1869.31,
        "c_logistics": 2387.50,
        "c_mandi": 600.00,
        "c_shrinkage": 1200.00,
        "c_holding": 0.0,
        "p_trust": 1040.00,
        "distance_km": 98.0,
        "trips_required": 1,
        "hold_days": 0,
        "is_backhaul": True,
    }
    res = render_rationale(
        "direct_for_mandi_backhaul",
        formula_out,
        "FreshMart Wholesaler (Belagavi)",
    )
    assert res["grounding_passed"] is True
    for lang in ("kn", "hi", "mr"):
        assert "74772.50" in res["economic_rationale_localized"][lang]

    bad = verify_numeric_grounding(
        ["Recommended rate yields Rs 99999.00 guaranteed!"],
        formula_out,
    )
    assert bad.grounding_passed is False
    assert 99999.0 in bad.ungrounded_numbers


def test_rest_tools_parity():
    with patch("httpx.get", side_effect=httpx.ConnectError("offline test")), TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["model"] == "gemini-3.5-flash-lite"

        r_w = client.post("/tools/weather", json={"district": "Dharwad", "days": 2})
        assert r_w.status_code == 200
        assert r_w.json()["tool_name"] == "get_weather"
        assert r_w.json()["is_fallback"] is True

        r_s = client.post("/tools/soil", json={"district": "Kolar"})
        assert r_s.status_code == 200
        assert r_s.json()["tool_name"] == "get_soil_profile"
        assert r_s.json()["data"]["district"] == "Kolar"

        r_m = client.post("/tools/mandi-prices", json={"crop_id": "tomato", "state": "Karnataka"})
        assert r_m.status_code == 200
        assert r_m.json()["data"]["mandi_fee_schedule"]["mode"] == "karnataka_statutory"

        r_sim = client.post(
            "/tools/simulate",
            json={
                "crop_id": "onion",
                "quantity_qtl": 40,
                "floor_price_per_qtl": 1800,
                "district": "Dharwad",
                "bids": [
                    {
                        "bid_id": "b1",
                        "buyer_id": "u1",
                        "buyer_name": "Demo Buyer",
                        "offered_price_per_qtl": 2000,
                        "delivery_term": "EX_FARM",
                        "buyer_trust_snapshot": 4.5,
                        "buyer_status_snapshot": "VERIFIED",
                    }
                ],
                "routes": [],
            },
        )
        assert r_sim.status_code == 200
        recs = r_sim.json()["data"]["recommendations"]
        assert any(c["channel_type"] == "DIRECT_BUYER" for c in recs)
        assert any(c["channel_type"] == "APMC_MANDI" for c in recs)
        assert any(c["channel_type"] == "COLD_STORAGE" for c in recs)

        r_diag = client.post(
            "/tools/diagnose-leaf",
            json={
                "crop_hint": "tomato",
                "district": "Dharwad",
                "classifier_override": {
                    "crop_id": "tomato",
                    "disease_label": "tomato_early_blight",
                    "confidence": 0.52,
                    "severity": "low",
                },
            },
        )
        assert r_diag.status_code == 200
        assert r_diag.json()["data"]["escalated_to_kvk"] is True


def test_get_decay_rate_supports_nine_crops():
    res = json.loads(get_decay_rate.run(crop="green_chilli"))
    assert res["crop_id"] == "green_chilli"
    assert res["shrinkage_rate_percent"] == 2.25
    assert res["max_cold_storage_days"] == 28


# ═══════════════════════════════════════════════════════════════════════════
# Phase 2.5C Tests — Recorded Fixtures, Cache Expiry, SHC Vision, Rate Limit & MCP
# ═══════════════════════════════════════════════════════════════════════════

class TestWeatherToolsAndFreshness:
    def test_open_meteo_recorded_fixture_hubballi_past_days_7(self, monkeypatch):
        fixture = _load_fixture("open_meteo_hubballi_7d.json")
        db = FakeFirestore()
        now = datetime(2026, 11, 26, 4, 30, tzinfo=timezone.utc)
        monkeypatch.setenv("OPEN_METEO_API_KEY", "test-commercial-key")
        monkeypatch.setenv("OPEN_METEO_BASE_URL", "https://customer-api.open-meteo.com/v1/forecast")

        captured = {}

        def _fake_get(url, params=None, timeout=None):
            captured["url"] = url
            captured["params"] = params
            return _mock_httpx_response(fixture)

        with patch("httpx.get", side_effect=_fake_get):
            res = fetch_weather_with_history(
                state_code="KA",
                district_code="KA_DWD",
                db=db,
                now=now,
                reference_date="2026-11-26",
            )

        assert captured["url"] == "https://customer-api.open-meteo.com/v1/forecast"
        assert captured["params"]["past_days"] == 7
        assert captured["params"]["forecast_days"] == 7
        assert captured["params"]["apikey"] == "test-commercial-key"
        assert res.source == "open_meteo_live"
        assert res.is_fallback is False
        assert res.data.weather_is_stale is False
        assert len(res.data.past_daily) == 7
        assert res.data.past_daily[0].date == "2026-11-19"
        assert res.data.past_daily[3].rain_mm == 8.2
        assert len(res.data.forecast_daily) == 7
        assert res.data.next_48h_forecast[0].date == "2026-11-27"
        assert res.data.soil_moisture_3_to_9cm == 0.21
        assert res.data.soil_moisture_9_to_27cm == 0.25
        assert res.data.soil_moisture_27_to_81cm == 0.29

    def test_open_meteo_recorded_fixture_ludhiana(self):
        fixture = _load_fixture("open_meteo_ludhiana_7d.json")
        db = FakeFirestore()
        now = datetime(2026, 11, 26, 4, 30, tzinfo=timezone.utc)

        with patch("httpx.get", return_value=_mock_httpx_response(fixture)):
            res = fetch_weather_with_history(
                state_code="PB",
                district_code="PB_LDH",
                db=db,
                now=now,
                reference_date="2026-11-26",
            )

        assert res.source == "open_meteo_live"
        assert len(res.data.past_daily) == 7
        assert res.data.soil_moisture_9_to_27cm == 0.21
        assert res.data.forecast_daily[0].temp_min_c == 8.4

    def test_firestore_cache_hit_when_fresh_and_refetch_when_expired(self):
        fixture = _load_fixture("open_meteo_hubballi_7d.json")
        db = FakeFirestore()
        t0 = datetime(2026, 11, 26, 3, 0, tzinfo=timezone.utc)

        # 1. Populate cache at t0 (expires at t0 + 60 min)
        with patch("httpx.get", return_value=_mock_httpx_response(fixture)):
            first = fetch_weather_with_history(
                state_code="KA", district_code="KA_DWD", db=db, now=t0, reference_date="2026-11-26"
            )
        assert first.source == "open_meteo_live"

        # 2. Within TTL (t0 + 20 min): MUST read cache without network call
        t_fresh = t0 + timedelta(minutes=20)
        with patch("httpx.get", side_effect=AssertionError("Should not call live Open-Meteo while cache is fresh")):
            cached = fetch_weather_with_history(
                state_code="KA", district_code="KA_DWD", db=db, now=t_fresh
            )
        assert cached.source == "open_meteo_cached"
        assert cached.data.weather_is_stale is False
        assert cached.data.weather_age_min == 20.0

        # 3. Past TTL (t0 + 65 min, doc STILL exists in Firestore): MUST re-fetch live!
        t_expired = t0 + timedelta(minutes=65)
        with patch("httpx.get", return_value=_mock_httpx_response(fixture)) as mock_get:
            refreshed = fetch_weather_with_history(
                state_code="KA", district_code="KA_DWD", db=db, now=t_expired, reference_date="2026-11-26"
            )
        assert mock_get.call_count == 1
        assert refreshed.source == "open_meteo_live"
        assert refreshed.data.weather_is_stale is False

        # 4. If expired AND live Open-Meteo fails -> disclose stale cache explicitly!
        t_expired_again = t_expired + timedelta(minutes=65)
        with patch("httpx.get", side_effect=httpx.ConnectError("timeout")):
            stale = fetch_weather_with_history(
                state_code="KA", district_code="KA_DWD", db=db, now=t_expired_again
            )
        assert stale.source == "open_meteo_cache_stale"
        assert stale.is_fallback is True
        assert stale.data.weather_is_stale is True
        assert "WEATHER_CACHE_EXPIRED_STALE" in stale.data.warnings

    def test_offline_open_meteo_regional_weather_fallback(self):
        db = FakeFirestore()
        now = datetime(2026, 11, 26, 5, 0, tzinfo=timezone.utc)
        with patch("httpx.get", side_effect=httpx.ConnectError("offline")):
            res = fetch_weather_with_history(
                state_code="PB", district_code="PB_LDH", db=db, now=now
            )
        assert res.source == "weather_fallback_regional"
        assert res.is_fallback is True
        assert res.data.weather_is_stale is True
        assert "OFFLINE_REGIONAL_WEATHER_FALLBACK" in res.data.warnings
        assert len(res.data.past_daily) == 7
        assert len(res.data.forecast_daily) == 7

    def test_agmarknet_recorded_fixtures_punjab_and_karnataka(self, monkeypatch):
        monkeypatch.setenv("DATA_GOV_API_KEY", "test-gov-key")
        pb_fix = _load_fixture("agmarknet_wheat_punjab.json")
        ka_fix = _load_fixture("agmarknet_tomato_karnataka.json")

        with patch("httpx.get", return_value=_mock_httpx_response(pb_fix)):
            pb = fetch_mandi_prices(crop_id="wheat", state="Punjab", district="Ludhiana")
        assert pb.source == "agmarknet_live"
        assert pb.is_fallback is False
        assert pb.data.best_mandi == "Jagraon"
        assert pb.data.best_modal_price == 2585.0
        assert pb.data.mandi_fee_schedule.mode == "passthrough_estimate"

        with patch("httpx.get", return_value=_mock_httpx_response(ka_fix)):
            ka = fetch_mandi_prices(crop_id="tomato", state="Karnataka", district="Dharwad")
        assert ka.source == "agmarknet_live"
        assert ka.data.best_mandi == "Hubballi"
        assert ka.data.best_modal_price == 2150.0
        assert ka.data.mandi_fee_schedule.mode == "karnataka_statutory"


class TestSoilToolsAndShcVision:
    def test_get_district_soil_verified_vs_indicative(self):
        ka = get_district_soil("KA", "KA_DWD")
        assert ka.data.verified is True
        assert ka.data.is_indicative is False
        assert ka.is_fallback is False
        assert ka.data.texture_class == "clay_loam"

        pb_unverified = get_district_soil("PB", "PB_AMR")
        assert pb_unverified.data.verified is False
        assert pb_unverified.data.is_indicative is True
        assert pb_unverified.is_fallback is True

    def test_extract_shc_photo_returns_pending_action_never_writes_firestore(self):
        now = datetime(2026, 11, 26, 6, 0, tzinfo=timezone.utc)
        extracted = ShcExtractedProfile(
            sample_id="SHC-KA-2026-8812",
            district="Dharwad",
            soil_type="black_cotton",
            texture_class="clay_loam",
            ph=7.3,
            ec_ds_m=0.35,
            oc_pct=0.58,
            n_kg_ha=240.0,
            p_kg_ha=26.0,
            k_kg_ha=305.0,
            confidence=0.94,
        )
        fake_client = MagicMock()
        fake_client.models.generate_content.return_value = SimpleNamespace(
            text=extracted.model_dump_json()
        )

        with patch("app.tools.soil_tools.settings.get_genai_client", return_value=fake_client):
            action = extract_shc_photo(
                b"fake-jpeg-bytes",
                plot_id="plot_1",
                now=now,
            )

        assert isinstance(action, PendingAction)
        assert action.action_type == "SAVE_SOIL_PROFILE"
        assert action.consumed is False
        assert len(action.payload_hash) == 64
        assert action.expires_at == "2026-11-26T06:05:00Z"
        assert action.payload["plot_id"] == "plot_1"
        assert action.payload["soil_profile"]["ph"] == 7.3
        assert action.payload["soil_profile"]["texture_class"] == "clay_loam"


class TestRateLimitAndMcpSecurity:
    def test_firestore_distributed_rate_limiter_sliding_window_and_expiry(self):
        db = FakeFirestore()
        t0 = datetime(2026, 11, 26, 7, 0, tzinfo=timezone.utc)

        r1 = enforce_rate_limit("mcp", "user_1", limit=2, window_seconds=60, db=db, now=t0)
        r2 = enforce_rate_limit("mcp", "user_1", limit=2, window_seconds=60, db=db, now=t0 + timedelta(seconds=10))
        assert r1.allowed is True and r1.remaining == 1
        assert r2.allowed is True and r2.remaining == 0

        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc_info:
            enforce_rate_limit("mcp", "user_1", limit=2, window_seconds=60, db=db, now=t0 + timedelta(seconds=20))
        assert exc_info.value.status_code == 429

        # After expiry (doc still exists in FakeFirestore), quota cleanly resets
        r_after = enforce_rate_limit("mcp", "user_1", limit=2, window_seconds=60, db=db, now=t0 + timedelta(minutes=3))
        assert r_after.allowed is True
        assert r_after.count == 1

    def test_mcp_rejects_unauthenticated_401_and_rate_limits_429(self, monkeypatch):
        db = FakeFirestore()
        monkeypatch.setenv("MCP_API_TOKEN", "dev-mcp-secret-token")
        monkeypatch.setenv("MCP_RATE_LIMIT_PER_MIN", "2")

        with (
            patch("app.rate_limit.get_firestore_client", return_value=db),
            patch("app.mcp_server.verify_id_token", side_effect=ValueError("bad jwt")),
            TestClient(app) as client,
        ):
            # Missing header -> 401
            r_missing = client.post("/mcp/", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            assert r_missing.status_code == 401

            # Bad Bearer token -> 401
            r_bad = client.post(
                "/mcp/",
                headers={"Authorization": "Bearer wrong-token"},
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            assert r_bad.status_code == 401

            # Valid MCP_API_TOKEN allowed twice (real MCP initialize -> 200), then 429 on 3rd call
            headers = {
                "Authorization": "Bearer dev-mcp-secret-token",
                "Accept": "application/json, text/event-stream",
            }
            payload = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest", "version": "1.0"},
                },
            }
            ok1 = client.post("/mcp/", headers=headers, json=payload)
            ok2 = client.post("/mcp/", headers=headers, json=payload)
            assert ok1.status_code == 200
            assert ok2.status_code == 200

            blocked = client.post("/mcp/", headers=headers, json=payload)
            assert blocked.status_code == 429

    def test_mcp_schema_audit_zero_identity_arguments(self):
        forbidden_params = {"uid", "user_id", "plot_id", "batch_id", "owner_uid", "farmer_id", "buyer_id"}

        async def _inspect_tools():
            tools = await mcp.list_tools()
            return tools

        tools = asyncio.run(_inspect_tools())
        tool_names = {t.name for t in tools}
        assert tool_names == {
            "get_weather",
            "get_district_soil",
            "get_mandi_prices",
            "compute_irrigation_math",
            "compute_spray_window",
            "compute_hold_breakeven",
        }

        for tool_obj in tools:
            params = tool_obj.parameters or {}
            props = set((params.get("properties") or {}).keys())
            overlap = forbidden_params.intersection(props)
            assert not overlap, f"MCP tool '{tool_obj.name}' exposes forbidden identity params: {overlap}"
