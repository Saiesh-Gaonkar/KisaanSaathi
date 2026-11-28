"""
benchmark_gate4.py — Gate 4: Latency & Thinking-Token Benchmark (Spec v3.0 §4).

Runs 5 consecutive warm CrewAI simulation cycles on gemini-3.5-flash-lite
(thinking_level="medium"/"high", location=global) against a 3-bid, 3-route batch:
  - Warm P50 and P95 latency (P95 < 10s SLO check)
  - Zero LiteLLM / Pydantic schema errors
  - Explicit logging of prompt_token_count, thoughts_token_count, candidates_token_count
"""

from __future__ import annotations

import asyncio
import json
import math
import sys
import time
from pathlib import Path

ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from app.config import settings  # noqa: E402
from app.main import _ground_and_finalize_recommendations, _run_crew_pipeline  # noqa: E402


async def run_benchmark(runs: int = 5) -> dict:
    sample_batch = {
        "batch_id": "bench_gate4_batch",
        "farmer_id": "demo_farmer_uid",
        "crop_id": "tomato",
        "variety": "Vaishali Red",
        "quantity_qtl": 40.0,
        "floor_price_per_qtl": 1800.0,
        "_resolved_floor_price_per_qtl": 1800.0,
        "location": {
            "state_code": "KA",
            "state": "Karnataka",
            "district_code": "KA_DWD",
            "district": "Dharwad",
            "village": "Hubballi",
            "formatted_address": "Hubballi APMC, Karnataka",
            "lat": 15.3647,
            "lng": 75.1240,
            "geohash": "tdr2u",
            "source": "geocode",
        },
        "is_demo": True,
        "demo_owner_uid": "bench_session",
    }
    sample_bids = [
        {
            "bid_id": "bench_bid_1",
            "buyer_id": "demo_buyer_uid",
            "offered_price_per_qtl": 2150.0,
            "delivery_term": "FOR_MANDI",
            "delivery_location": {
                "state": "Karnataka",
                "district": "Belagavi",
                "village": "Belagavi APMC",
                "formatted_address": "Belagavi APMC, Karnataka",
                "lat": 15.8497,
                "lng": 74.4977,
            },
            "buyer_trust_snapshot": 4.7,
            "buyer_status_snapshot": "VERIFIED",
            "bid_revision": 0,
        },
        {
            "bid_id": "bench_bid_2",
            "buyer_id": "buyer_2",
            "offered_price_per_qtl": 2020.0,
            "delivery_term": "EX_FARM",
            "delivery_location": None,
            "buyer_trust_snapshot": 3.5,
            "buyer_status_snapshot": "PROVISIONAL",
            "bid_revision": 0,
        },
        {
            "bid_id": "bench_bid_3",
            "buyer_id": "buyer_3",
            "offered_price_per_qtl": 2250.0,
            "delivery_term": "FOR_MANDI",
            "delivery_location": {
                "state": "Karnataka",
                "district": "Dharwad",
                "village": "Dharwad",
                "formatted_address": "Dharwad, Karnataka",
                "lat": 15.4589,
                "lng": 75.0078,
            },
            "buyer_trust_snapshot": 4.4,
            "buyer_status_snapshot": "VERIFIED",
            "bid_revision": 0,
        },
    ]
    sample_routes = [
        {
            "route_id": "bench_route_1",
            "transporter_id": "demo_transporter_uid",
            "vehicle_type": "Tata 407 (3.5T)",
            "capacity_qtl": 60.0,
            "declared_distance_km": 98.0,
            "tariff_per_km": 15.0,
            "is_backhaul": True,
            "origin_location": {"lat": 15.3647, "lng": 75.1240, "village": "Hubballi", "district": "Dharwad"},
            "destination_location": {"lat": 15.8497, "lng": 74.4977, "village": "Belagavi", "district": "Belagavi"},
            "surcharges": {"cleaning_charge": 300.0, "labour_charge": 600.0, "maintenance_charge": 400.0},
            "transporter_trust_snapshot": 4.9,
        },
        {
            "route_id": "bench_route_2",
            "transporter_id": "transporter_2",
            "vehicle_type": "Bolero Pickup (1.7T)",
            "capacity_qtl": 20.0,
            "declared_distance_km": 22.0,
            "tariff_per_km": 18.0,
            "is_backhaul": False,
            "origin_location": {"lat": 15.4589, "lng": 75.0078, "village": "Dharwad", "district": "Dharwad"},
            "destination_location": {"lat": 15.3647, "lng": 75.1240, "village": "Hubballi", "district": "Dharwad"},
            "surcharges": {"cleaning_charge": 250.0, "labour_charge": 450.0, "maintenance_charge": 300.0},
            "transporter_trust_snapshot": 4.2,
        },
        {
            "route_id": "bench_route_3",
            "transporter_id": "transporter_3",
            "vehicle_type": "Eicher Pro (4.9T)",
            "capacity_qtl": 45.0,
            "declared_distance_km": 140.0,
            "tariff_per_km": 16.0,
            "is_backhaul": True,
            "origin_location": {"lat": 15.3647, "lng": 75.1240, "village": "Hubballi", "district": "Dharwad"},
            "destination_location": {"lat": 15.4589, "lng": 75.0078, "village": "Dharwad", "district": "Dharwad"},
            "surcharges": {"cleaning_charge": 300.0, "labour_charge": 500.0, "maintenance_charge": 350.0},
            "transporter_trust_snapshot": 4.5,
        },
    ]

    results = []
    latencies_ms = []

    for i in range(1, runs + 1):
        t0 = time.perf_counter()
        recs, data_sources = await _run_crew_pipeline(
            batch_id=sample_batch["batch_id"],
            batch_data=sample_batch,
            db=None,
            fee_mode="karnataka_statutory",
            eligible_bids=sample_bids,
            routes=sample_routes,
        )
        finalized = _ground_and_finalize_recommendations(
            recommendations=recs,
            batch_data=sample_batch,
            fee_mode="karnataka_statutory",
            eligible_bids=sample_bids,
            routes=sample_routes,
            resolved_floor=1800.0,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        latencies_ms.append(elapsed_ms)
        results.append({
            "run": i,
            "elapsed_ms": elapsed_ms,
            "recommendations_count": len(finalized),
            "mode": data_sources.get("mode"),
            "token_telemetry": data_sources.get("token_telemetry", {}),
        })
        print(
            f"Run {i}: {elapsed_ms} ms | mode={data_sources.get('mode')} | "
            f"tokens={json.dumps(data_sources.get('token_telemetry', {}))}"
        )

    sorted_lat = sorted(latencies_ms)
    p50_ms = sorted_lat[min(len(sorted_lat) - 1, math.ceil(0.50 * len(sorted_lat)) - 1)]
    p95_ms = sorted_lat[min(len(sorted_lat) - 1, math.ceil(0.95 * len(sorted_lat)) - 1)]

    return {
        "model": settings.GEMINI_MODEL,
        "provider": "vertex_ai" if settings.GOOGLE_GENAI_USE_VERTEXAI else "gemini_developer_api",
        "location": settings.GOOGLE_CLOUD_LOCATION,
        "runs": runs,
        "p50_ms": p50_ms,
        "p95_ms": p95_ms,
        "passes_10s_slo": p95_ms < 10000.0,
        "details": results,
    }


if __name__ == "__main__":
    summary = asyncio.run(run_benchmark())
    print(json.dumps(summary, indent=2))
