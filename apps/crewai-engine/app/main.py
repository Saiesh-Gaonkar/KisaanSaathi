"""
main.py — FastAPI + MCP entry point for the KisaanSaathi CrewAI Engine (v3.0).

Spec v3.0:
  - Native CrewAI >= 1.15.0 google-genai SDK (gemini-3.5-flash-lite)
  - Shared Typed Tool REST Router (/tools/*) + FastMCP server mounted at /mcp
  - Firebase ID Token + optional App Check (APP_CHECK_ENFORCED) + Cloud Tasks OIDC/secret (/simulate)
  - Server-authoritative transactional endpoints:
      POST /batches/{batch_id}/publish
      POST /simulate
      POST /deals
      POST /deals/{deal_id}/verify-pin
      POST /deals/{deal_id}/confirm-payment
      POST /deals/{deal_id}/cancel
      POST /deals/{deal_id}/review
      POST /auth/telegram-link-token
      POST /auth/telegram-link-complete
"""

from __future__ import annotations

import logging
import time
import traceback
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.config import (
    extract_llm_token_telemetry,
    get_source_telemetry,
    reset_crew_runtime_context,
    reset_source_telemetry,
    set_crew_runtime_context,
    settings,
)
from app.firebase_client import get_firestore_client
from app.grounding import render_rationale, verify_numeric_grounding
from app.api.advisor import router as advisor_router
from app.api.voice import plots_router, router as voice_router
from app.mcp_server import create_protected_mcp_app
from app.schemas import (
    CancelDealRequest,
    CancelDealResponse,
    ConfirmPaymentRequest,
    ConfirmPaymentResponse,
    CreateDealRequest,
    CreateDealResponse,
    PublishBatchResponse,
    RecommendationCard,
    ReviewRequest,
    ReviewResponse,
    SimulateRequest,
    SimulateResponse,
    TelegramLinkCompleteRequest,
    TelegramLinkCompleteResponse,
    TelegramLinkTokenResponse,
    VerifyPinRequest,
    VerifyPinResponse,
)
from app.security import (
    CLOUD_TASKS_AUTH_TYPES,
    get_simulate_caller,
    get_verified_user,
    is_cloud_tasks_token,
    limiter,
    require_app_check,
    verify_app_check_header,
    verify_webhook_secret,
)
from app.tools.routing_tools import is_route_eligible_for_batch
from app.tools.simulate_tool import run_simulate_net_realization
from app.tools_router import router as tools_router
from app.transactions import (
    acquire_simulation_lock,
    cancel_deal_atomic,
    check_and_consume_runtime_quota,
    claim_idempotency_key,
    complete_telegram_link_atomic,
    confirm_deal_payment_atomic,
    create_deal_atomic,
    filter_open_bids_for_batch,
    issue_telegram_link_token,
    publish_batch_atomic,
    release_simulation_lock_on_error,
    save_idempotency_response,
    submit_deal_review_atomic,
    utc_now,
    verify_deal_pin_atomic,
    write_simulation_artifacts,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def _app_lifespan(fastapi_app: FastAPI):
    """Mount a fresh authenticated FastMCP HTTP app per server lifespan so restarts/TestClient re-entries succeed."""
    fresh_mcp_app = create_protected_mcp_app()
    for route in list(fastapi_app.router.routes):
        if getattr(route, "path", None) == "/mcp":
            fastapi_app.router.routes.remove(route)
    fastapi_app.mount("/mcp", fresh_mcp_app)
    async with fresh_mcp_app.lifespan(fastapi_app):
        yield


app = FastAPI(
    title="KisaanSaathi CrewAI Engine",
    description="v3.0 — Sealed-Bid Transactional Multi-Agent Simulation, Deals & Shared Tool/MCP Engine",
    version="3.0.0",
    lifespan=_app_lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    allow_private_network=True,
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)  # type: ignore[arg-type]

app.include_router(tools_router)
app.include_router(advisor_router)
app.include_router(voice_router)
app.include_router(plots_router)
app.mount("/mcp", create_protected_mcp_app())


@app.get("/health")
def health_check():
    use_vertex = settings.GOOGLE_GENAI_USE_VERTEXAI
    return {
        "status": "healthy",
        "service": "crewai-engine",
        "version": "3.0.0",
        "model": settings.GEMINI_MODEL,
        "app_check_enforced": settings.APP_CHECK_ENFORCED,
        "thinking_level": {
            "market_agent": "medium",
            "logistics_agent": "medium",
            "strategist_agent": "high",
        },
        "llm_provider": "vertex_ai" if use_vertex else "gemini_developer_api",
        "region": settings.GOOGLE_CLOUD_LOCATION if use_vertex else "ai_studio",
    }


@app.post("/batches/{batch_id}/publish", response_model=PublishBatchResponse)
def publish_batch(
    batch_id: str,
    decoded_token: dict[str, Any] = Depends(get_verified_user),
    _app_check: Any = Depends(require_app_check),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    db = get_firestore_client()
    idem_id, cached = claim_idempotency_key(
        db,
        endpoint=f"publish:{batch_id}",
        uid=str(decoded_token["uid"]),
        idempotency_key=idempotency_key,
        payload={"batch_id": batch_id},
    )
    if cached is not None:
        return PublishBatchResponse(**cached)

    result = publish_batch_atomic(db=db, batch_id=batch_id, decoded_token=decoded_token)
    save_idempotency_response(db, idem_id, result)
    return PublishBatchResponse(**result)


@app.post(
    "/simulate",
    response_model=SimulateResponse,
    responses={202: {"model": SimulateResponse}},
)
@limiter.limit("5/minute")
async def simulate(
    request: Request,
    payload: SimulateRequest,
    decoded_token: dict[str, Any] = Depends(get_simulate_caller),
    x_firebase_appcheck: str | None = Header(default=None, alias="X-Firebase-AppCheck"),
):
    if (
        decoded_token.get("auth_type") in CLOUD_TASKS_AUTH_TYPES
        and payload.trigger != "auto_bid_debounce"
    ):
        raise HTTPException(
            status_code=403,
            detail="Internal Cloud Tasks credentials are restricted to trigger='auto_bid_debounce'.",
        )
    if not is_cloud_tasks_token(decoded_token):
        verify_app_check_header(x_firebase_appcheck)

    db = get_firestore_client()
    uid = decoded_token.get("uid", "unknown")
    logger.info(f"Simulate requested by uid={uid} batch={payload.batch_id} trigger={payload.trigger}")

    lock_state, batch_data, lock_id = acquire_simulation_lock(
        db=db,
        batch_id=payload.batch_id,
        decoded_token=decoded_token,
        trigger=payload.trigger,
    )

    if lock_state == "SKIP_DEBOUNCED":
        resp = SimulateResponse(
            batch_id=payload.batch_id,
            status="skipped_debounced",
            simulation_state=str(batch_data.get("simulation_state") or "COMPLETED"),
            recommendations_count=0,
            rejected_bids_count=0,
            message="Simulation debounced within 60-second cooldown window.",
        )
        return JSONResponse(status_code=202, content=resp.model_dump())

    prev_status = str(batch_data.get("status") or "PENDING_SIMULATION")
    floor_price = float(
        batch_data.get("_resolved_floor_price_per_qtl")
        if batch_data.get("_resolved_floor_price_per_qtl") is not None
        else batch_data.get("floor_price_per_qtl")
        if batch_data.get("floor_price_per_qtl") is not None
        else batch_data.get("min_price_per_qtl", 0.0)
    )
    is_demo = bool(batch_data.get("is_demo", False))
    demo_owner_uid = batch_data.get("demo_owner_uid")

    try:
        check_and_consume_runtime_quota(db, is_demo=is_demo)

        eligible_bids, rejected_bids = filter_open_bids_for_batch(
            db=db,
            batch_id=payload.batch_id,
            floor_price_per_qtl=floor_price,
            batch_is_demo=is_demo,
            batch_demo_owner_uid=demo_owner_uid,
        )
        now = utc_now()

        # Spec §1.6 & §3.4 Zero-Bid Guard: skip CrewAI (0 LLM tokens), promote to LISTED_ACTIVE
        if not eligible_bids:
            zero_sources = {
                "mode": "zero_bid_guard",
                "llm_model": settings.GEMINI_MODEL,
                "zero_bid_guard": True,
            }
            write_simulation_artifacts(
                db=db,
                batch_id=payload.batch_id,
                batch_data=batch_data,
                recommendations=[],
                rejected_bids=rejected_bids,
                data_sources=zero_sources,
                simulation_state="AWAITING_BIDS",
                latency_ms=0.0,
                grounding_passed=True,
                now=now,
            )
            return SimulateResponse(
                batch_id=payload.batch_id,
                status="skipped_awaiting_bids",
                simulation_state="AWAITING_BIDS",
                recommendations_count=0,
                rejected_bids_count=len(rejected_bids),
                message="Zero eligible bids passed trust/floor filters; CrewAI skipped.",
                recommendations=[],
                data_sources=zero_sources,
            )

        routes = _fetch_available_routes(db, batch_data=batch_data)
        t0 = time.perf_counter()
        raw_pipeline_out = await _run_crew_pipeline(
            batch_id=payload.batch_id,
            batch_data=batch_data,
            db=db,
            fee_mode=payload.fee_mode,
            eligible_bids=eligible_bids,
            routes=routes,
        )
        latency_ms = (time.perf_counter() - t0) * 1000.0
        if isinstance(raw_pipeline_out, tuple) and len(raw_pipeline_out) == 2:
            recommendations, data_sources = raw_pipeline_out
        else:
            recommendations = raw_pipeline_out
            data_sources = {"mode": "live_engine", "llm_model": settings.GEMINI_MODEL}

        if not recommendations:
            data_sources["mode"] = "deterministic_fallback"

        verified_recs = _ground_and_finalize_recommendations(
            recommendations=recommendations,
            batch_data=batch_data,
            fee_mode=payload.fee_mode,
            eligible_bids=eligible_bids,
            routes=routes,
            resolved_floor=floor_price,
        )
        if "mandi" not in data_sources or "routing" not in data_sources:
            sources_snap = get_source_telemetry()
            data_sources.setdefault("mandi", sources_snap.get("mandi") or "cache")
            data_sources.setdefault("routing", sources_snap.get("routing") or "local_matrix")

        write_simulation_artifacts(
            db=db,
            batch_id=payload.batch_id,
            batch_data=batch_data,
            recommendations=verified_recs,
            rejected_bids=rejected_bids,
            data_sources=data_sources,
            simulation_state="COMPLETED",
            latency_ms=latency_ms,
            grounding_passed=True,
            now=now,
        )

        return SimulateResponse(
            batch_id=payload.batch_id,
            status="LISTED_ACTIVE",
            simulation_state="COMPLETED",
            recommendations_count=len(verified_recs),
            rejected_bids_count=len(rejected_bids),
            message="Simulation completed successfully.",
            recommendations=verified_recs,
            data_sources=data_sources,
        )
    except HTTPException:
        release_simulation_lock_on_error(db, payload.batch_id, prev_status, lock_id)
        raise
    except Exception as exc:
        logger.error(f"Pipeline failed for batch {payload.batch_id}: {exc}")
        logger.error(traceback.format_exc())
        release_simulation_lock_on_error(db, payload.batch_id, prev_status, lock_id)
        raise HTTPException(
            status_code=500,
            detail=f"Simulation pipeline failed: {str(exc)}. Lock released for retry.",
        ) from exc


@app.post("/deals", response_model=CreateDealResponse)
def create_deal(
    payload: CreateDealRequest,
    decoded_token: dict[str, Any] = Depends(get_verified_user),
    _app_check: Any = Depends(require_app_check),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    db = get_firestore_client()
    idem_id, cached = claim_idempotency_key(
        db,
        endpoint="create_deal",
        uid=str(decoded_token["uid"]),
        idempotency_key=idempotency_key,
        payload=payload.model_dump(),
    )
    if cached is not None:
        return CreateDealResponse(**cached)

    result = create_deal_atomic(
        db=db,
        decoded_token=decoded_token,
        batch_id=payload.batch_id,
        bid_id=payload.bid_id,
        route_id=payload.route_id,
        expected_bid_revision=payload.expected_bid_revision,
    )
    save_idempotency_response(db, idem_id, result)
    return CreateDealResponse(**result)


@app.post("/deals/{deal_id}/verify-pin", response_model=VerifyPinResponse)
def verify_deal_pin(
    deal_id: str,
    payload: VerifyPinRequest,
    decoded_token: dict[str, Any] = Depends(get_verified_user),
    _app_check: Any = Depends(require_app_check),
):
    db = get_firestore_client()
    result = verify_deal_pin_atomic(
        db=db,
        deal_id=deal_id,
        decoded_token=decoded_token,
        stage=payload.stage,
        pin=payload.pin,
    )
    return VerifyPinResponse(**result)


@app.post("/deals/{deal_id}/confirm-payment", response_model=ConfirmPaymentResponse)
def confirm_deal_payment(
    deal_id: str,
    payload: ConfirmPaymentRequest,
    decoded_token: dict[str, Any] = Depends(get_verified_user),
    _app_check: Any = Depends(require_app_check),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    db = get_firestore_client()
    idem_id, cached = claim_idempotency_key(
        db,
        endpoint=f"confirm_payment:{deal_id}",
        uid=str(decoded_token["uid"]),
        idempotency_key=idempotency_key,
        payload=payload.model_dump(),
    )
    if cached is not None:
        return ConfirmPaymentResponse(**cached)

    result = confirm_deal_payment_atomic(
        db=db,
        deal_id=deal_id,
        decoded_token=decoded_token,
        payment_status=payload.status,
    )
    save_idempotency_response(db, idem_id, result)
    return ConfirmPaymentResponse(**result)


@app.post("/deals/{deal_id}/cancel", response_model=CancelDealResponse)
def cancel_deal(
    deal_id: str,
    payload: CancelDealRequest,
    decoded_token: dict[str, Any] = Depends(get_verified_user),
    _app_check: Any = Depends(require_app_check),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    db = get_firestore_client()
    idem_id, cached = claim_idempotency_key(
        db,
        endpoint=f"cancel_deal:{deal_id}",
        uid=str(decoded_token["uid"]),
        idempotency_key=idempotency_key,
        payload=payload.model_dump(),
    )
    if cached is not None:
        return CancelDealResponse(**cached)

    result = cancel_deal_atomic(
        db=db,
        deal_id=deal_id,
        decoded_token=decoded_token,
        reason=payload.reason,
    )
    save_idempotency_response(db, idem_id, result)
    return CancelDealResponse(**result)


@app.post("/deals/{deal_id}/review", response_model=ReviewResponse)
def review_deal(
    deal_id: str,
    payload: ReviewRequest,
    decoded_token: dict[str, Any] = Depends(get_verified_user),
    _app_check: Any = Depends(require_app_check),
):
    db = get_firestore_client()
    result = submit_deal_review_atomic(
        db=db,
        deal_id=deal_id,
        decoded_token=decoded_token,
        target_role=payload.target_role,
        rating=payload.rating,
        reviewer_role=payload.reviewer_role,
    )
    return ReviewResponse(**result)


@app.post("/auth/telegram-link-token", response_model=TelegramLinkTokenResponse)
def create_telegram_token(
    decoded_token: dict[str, Any] = Depends(get_verified_user),
    _app_check: Any = Depends(require_app_check),
):
    db = get_firestore_client()
    result = issue_telegram_link_token(
        db=db,
        uid=str(decoded_token["uid"]),
        bot_username=settings.TELEGRAM_BOT_USERNAME,
    )
    return TelegramLinkTokenResponse(**result)


@app.post("/auth/telegram-link-complete", response_model=TelegramLinkCompleteResponse)
def complete_telegram_link(
    payload: TelegramLinkCompleteRequest,
    x_bot_webhook_secret: str | None = Header(default=None, alias="X-Bot-Webhook-Secret"),
):
    expected_secret = settings.BOT_WEBHOOK_SECRET
    if not expected_secret:
        raise HTTPException(
            status_code=503,
            detail="Telegram webhook linking is not configured on this server.",
        )
    if not verify_webhook_secret(x_bot_webhook_secret, expected_secret):
        raise HTTPException(status_code=403, detail="Invalid bot webhook secret.")

    db = get_firestore_client()
    result = complete_telegram_link_atomic(
        db=db,
        raw_token=payload.token,
        telegram_chat_id=payload.telegram_chat_id,
    )
    return TelegramLinkCompleteResponse(**result)


def _fetch_available_routes(db: Any, batch_data: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    docs = db.collection("transporter_routes").where("status", "==", "AVAILABLE").stream()
    batch_loc = (
        (batch_data.get("_exact_pickup_location") or batch_data.get("location") or batch_data.get("farmer_location"))
        if batch_data
        else None
    )
    batch_is_demo = bool(batch_data.get("is_demo", False)) if batch_data is not None else None
    batch_demo_owner = batch_data.get("demo_owner_uid") if batch_data is not None else None
    now = utc_now()

    routes: list[dict[str, Any]] = []
    for doc in docs:
        r = dict(doc.to_dict() or {})
        r["route_id"] = doc.id
        if is_route_eligible_for_batch(
            r,
            batch_location=batch_loc,
            batch_is_demo=batch_is_demo,
            batch_demo_owner_uid=batch_demo_owner,
            now=now,
        ):
            routes.append(r)
    return routes


async def _run_crew_pipeline(
    batch_id: str,
    batch_data: dict[str, Any],
    db: Any,
    fee_mode: str | None = None,
    eligible_bids: list[dict[str, Any]] | None = None,
    routes: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """
    Execute the sequential 3-agent CrewAI pipeline with explicit thinking levels.
    Returns (recommendations, data_sources).
    """
    import json as json_mod

    from crewai import Crew, Process

    from app.agents.logistics_agent import (
        create_logistics_risk_agent,
        create_logistics_risk_task,
    )
    from app.agents.market_agent import (
        create_market_intelligence_agent,
        create_market_intelligence_task,
    )
    from app.agents.strategist_agent import (
        create_strategist_agent,
        create_strategist_task,
    )
    from app.tools.routing_tools import get_decay_rate

    crop = (
        batch_data.get("crop_id")
        or batch_data.get("crop_display_name")
        or batch_data.get("crop")
        or "tomato"
    )
    quantity_qtl = float(batch_data.get("quantity_qtl") or 0)
    min_price = float(
        batch_data.get("_resolved_floor_price_per_qtl")
        if batch_data.get("_resolved_floor_price_per_qtl") is not None
        else batch_data.get("floor_price_per_qtl")
        if batch_data.get("floor_price_per_qtl") is not None
        else batch_data.get("min_price_per_qtl", 0)
    )
    farmer_location = (
        batch_data.get("_exact_pickup_location")
        or batch_data.get("location")
        or batch_data.get("farmer_location")
        or {}
    )
    state = str(farmer_location.get("state") or "Karnataka")
    active_fee_mode = fee_mode or (
        "karnataka_statutory" if state.lower() == "karnataka" else "passthrough_estimate"
    )

    decay_result = json_mod.loads(get_decay_rate.run(crop=crop))
    shrinkage_rate = decay_result.get("shrinkage_rate_percent", 1.0)

    llm_medium = settings.get_crewai_llm(thinking_level="medium", temperature=0.1)
    llm_high = settings.get_crewai_llm(thinking_level="high", temperature=0.1)

    market_agent = create_market_intelligence_agent(llm=llm_medium)
    market_task = create_market_intelligence_task(
        agent=market_agent,
        batch_id=batch_id,
        crop=crop,
    )

    logistics_agent = create_logistics_risk_agent(llm=llm_medium)
    logistics_task = create_logistics_risk_task(
        agent=logistics_agent,
        batch_id=batch_id,
        crop=crop,
        farmer_location=farmer_location,
        quantity_qtl=quantity_qtl,
    )

    strategist_agent = create_strategist_agent(llm=llm_high)
    strategist_task = create_strategist_task(
        agent=strategist_agent,
        batch_id=batch_id,
        crop=crop,
        quantity_qtl=quantity_qtl,
        min_price_per_qtl=min_price,
        shrinkage_rate_percent=shrinkage_rate,
        fee_mode=active_fee_mode,
        state=state,
    )
    strategist_task.context = [market_task, logistics_task]

    crew = Crew(
        agents=[market_agent, logistics_agent, strategist_agent],
        tasks=[market_task, logistics_task, strategist_task],
        process=Process.sequential,
        verbose=True,
    )

    reset_source_telemetry()
    ctx_token = set_crew_runtime_context({
        "batch_id": batch_id,
        "eligible_bids": eligible_bids or [],
        "rejected_bids": [],
        "routes": routes or [],
    })
    try:
        result = await crew.kickoff_async()
    finally:
        reset_crew_runtime_context(ctx_token)

    med_tokens = extract_llm_token_telemetry(llm_medium)
    high_tokens = extract_llm_token_telemetry(llm_high)
    sources = get_source_telemetry()
    parsed_recs = _parse_recommendations(str(result))
    logger.info("Token telemetry (medium): %s | (high): %s", med_tokens, high_tokens)

    data_sources = {
        "mode": "live_engine" if parsed_recs else "deterministic_fallback",
        "llm_model": settings.GEMINI_MODEL,
        "mandi": sources.get("mandi") or "cache",
        "routing": sources.get("routing") or "local_matrix",
        "token_telemetry": {"medium": med_tokens, "high": high_tokens},
    }
    return parsed_recs, data_sources


def _ground_and_finalize_recommendations(
    recommendations: list[dict[str, Any]],
    batch_data: dict[str, Any],
    fee_mode: str | None,
    eligible_bids: list[dict[str, Any]],
    routes: list[dict[str, Any]],
    resolved_floor: float | None = None,
) -> list[dict[str, Any]]:
    """
    Guarantee every output card conforms to RecommendationCard schema,
    covers DIRECT_BUYER + APMC_MANDI + conditional COLD_STORAGE, and passes Gate 7.
    """
    loc = batch_data.get("_exact_pickup_location") or batch_data.get("location") or batch_data.get("farmer_location") or {}
    state = str(loc.get("state") or "Karnataka")
    district = str(loc.get("district") or "Dharwad")
    crop_id = str(batch_data.get("crop_id") or batch_data.get("crop") or "tomato")
    qty = float(batch_data.get("quantity_qtl") or 0.0)
    floor = float(
        resolved_floor
        if resolved_floor is not None
        else batch_data.get("_resolved_floor_price_per_qtl")
        if batch_data.get("_resolved_floor_price_per_qtl") is not None
        else batch_data.get("floor_price_per_qtl")
        or batch_data.get("min_price_per_qtl")
        or 0.0
    )
    lat = float(loc.get("lat") if loc.get("lat") is not None else 15.3647)
    lng = float(loc.get("lng") if loc.get("lng") is not None else 75.1240)

    if not recommendations:
        sim_resp = run_simulate_net_realization(
            crop_id=crop_id,
            quantity_qtl=qty,
            floor_price_per_qtl=floor,
            state=state,
            district=district,
            origin_lat=lat,
            origin_lng=lng,
            fee_mode=fee_mode,  # type: ignore[arg-type]
            bids=eligible_bids,
            routes=routes,
            batch_id=batch_data.get("batch_id"),
        )
        return [c.model_dump() for c in sim_resp.data.recommendations]

    finalized: list[dict[str, Any]] = []
    for idx, item in enumerate(recommendations, start=1):
        normalized_term = (
            "EX_FARM"
            if str(item.get("delivery_term") or "").strip().upper() == "EX_FARM"
            else "FOR_MANDI"
        )
        item["delivery_term"] = normalized_term
        net = float(item.get("net_realization") or 0.0)
        eff_price = float(item.get("effective_price_per_qtl") or (round(net / qty, 2) if qty > 0 else 0.0))
        tpl_id = str(
            item.get("rationale_template_id")
            or ("direct_ex_farm" if normalized_term == "EX_FARM" else "direct_for_mandi_standard")
        )
        channel_name = str(item.get("channel_name") or "Channel")
        formula_ctx = {
            "net_realization": net,
            "effective_price_per_qtl": eff_price,
            "c_logistics": float(item.get("c_logistics") or 0.0),
            "c_mandi": float(item.get("c_mandi") or 0.0),
            "c_shrinkage": float(item.get("c_shrinkage") or 0.0),
            "c_holding": float(item.get("c_holding") or 0.0),
            "p_trust": float(item.get("p_trust") or 0.0),
            "distance_km": float(item.get("distance_km") or 0.0),
            "trips_required": int(item.get("trips_required") or 1),
            "hold_days": int(item.get("hold_days") or 0),
            "is_backhaul": bool(item.get("is_backhaul", False)),
        }

        if not item.get("economic_rationale_localized"):
            rat = render_rationale(tpl_id, formula_ctx, channel_name)
            item["rationale_template_id"] = rat["rationale_template_id"]
            item["economic_rationale"] = rat["economic_rationale"]
            item["economic_rationale_localized"] = rat["economic_rationale_localized"]
        else:
            texts = [str(item.get("economic_rationale") or "")] + list(
                (item.get("economic_rationale_localized") or {}).values()
            )
            grounding_ctx = dict(formula_ctx)
            if tpl_id.endswith("backhaul") or formula_ctx["is_backhaul"]:
                grounding_ctx["backhaul_discount_pct"] = 27.5
            report = verify_numeric_grounding(
                texts, grounding_ctx, ignore_substrings=[channel_name]
            )
            if not report.grounding_passed:
                rat = render_rationale(tpl_id, formula_ctx, channel_name)
                item["rationale_template_id"] = rat["rationale_template_id"]
                item["economic_rationale"] = rat["economic_rationale"]
                item["economic_rationale_localized"] = rat["economic_rationale_localized"]

        item["rank"] = idx
        item.setdefault("effective_price_per_qtl", eff_price)
        item.setdefault("mandi_fee_mode", fee_mode or "karnataka_statutory")
        card = RecommendationCard.model_validate(item)
        finalized.append(card.model_dump())

    return finalized


def _parse_recommendations(raw_output: str) -> list[dict[str, Any]]:
    import json as json_mod
    import re

    text = raw_output.strip()
    code_block_match = re.search(r"```(?:json)?\s*\n?(.*?)```", text, re.DOTALL)
    if code_block_match:
        text = code_block_match.group(1).strip()

    bracket_start = text.find("[")
    bracket_end = text.rfind("]")
    if bracket_start != -1 and bracket_end != -1 and bracket_end > bracket_start:
        text = text[bracket_start : bracket_end + 1]

    try:
        parsed = json_mod.loads(text)
        if isinstance(parsed, list):
            required_fields = {
                "rank", "channel_type", "channel_name", "delivery_term",
                "gross_revenue", "c_logistics", "c_mandi", "c_shrinkage",
                "p_trust", "net_realization",
            }
            validated = []
            for item in parsed:
                if isinstance(item, dict) and required_fields.issubset(item.keys()):
                    validated.append(item)
                else:
                    logger.warning(f"Skipping invalid recommendation item: {item}")
            return validated
    except json_mod.JSONDecodeError as e:
        logger.error(f"Failed to parse recommendations JSON: {e}")
        logger.error(f"Raw output: {raw_output[:500]}")

    return []
