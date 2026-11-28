# 🌾 KisaanSathi (किसान साथी)

### *Voice-First Farm Advisor Agent & Multi-Agent Agricultural Exchange — Problem Statement Alignment & Current Achievements*

---

## 📌 Executive Summary

**KisaanSathi** is an agricultural AI platform built to bridge the **Voice-First Farm Advisor Agent** problem statement: giving smallholder farmers localized, tool-grounded advice on **crops, irrigation, weather, soil health, selling channels, and leaf disease detection**, backed by real-time marketplace execution.

This repository (`KisaanSaathi1`) implements the **complete deterministic agronomy & economic computation core, live external tool-calling layer (REST `/tools/*` + FastMCP `/mcp`), multimodal leaf disease diagnosis with safety guardrails, multi-agent CrewAI selling simulator (`gemini-3.5-flash-lite`), Firebase/Firestore v3 transactional marketplace, and Cloud Functions v2 orchestration**, alongside the **advisor contracts, grounded multilingual templates (`en`, `hi`, `kn`, `mr`, `pa`), and voice latency spike** for the conversational WhatsApp/voice advisor gateway.

---

## 📑 Table of Contents

1. [Problem Statement](#1-problem-statement)
2. [Achievement Scorecard: Built vs. In-Progress](#2-achievement-scorecard-built-vs-in-progress)
3. [System Architecture](#3-system-architecture)
4. [Tool Calling: Weather, Soil Health & Market Prices](#4-tool-calling-weather-soil-health--market-prices)
5. [Crop, Irrigation & Selling Advisory Engines](#5-crop-irrigation--selling-advisory-engines)
6. [Bonus Feature: Leaf Photo Crop Disease Detection](#6-bonus-feature-leaf-photo-crop-disease-detection)
7. [Local-Language Voice & WhatsApp Progress](#7-local-language-voice--whatsapp-progress)
8. [Tripartite Web Portal, Cloud Functions & Security (`v3.0`)](#8-tripartite-web-portal-cloud-functions--security-v30)
9. [Repository Structure](#9-repository-structure)
10. [Setup & Verified Tests](#10-setup--verified-tests)

---

## 1. Problem Statement

> **Voice-First Farm Advisor Agent:** Build an AI agent that farmers can talk to in their local language. The agent should use tool calling to fetch live weather, soil health data and market prices, and give crop, irrigation and selling advice through voice or WhatsApp. Crop disease detection from a leaf photo can be added as a bonus feature.

---

## 2. Achievement Scorecard: Built vs. In-Progress

| Problem Statement Pillar | Status | What We Have Achieved in Codebase |
| :--- | :--- | :--- |
| **Tool Calling: Live Weather** | ✅ **Implemented** | Open-Meteo live 14-day window (`past_days=7` + `forecast_days=7`, ET0, wind, RH, 3-depth soil moisture) via `POST /tools/weather`, `fetch_weather_with_history`, and MCP `get_weather`, with Firestore `weather_cache/{geohash}`, optional Google Weather fallback, and regional seasonal fallbacks (`KA`, `PB`, `HR`, `MH`). |
| **Tool Calling: Soil Health Data** | ✅ **Implemented** | Priority-resolved soil profile via `POST /tools/soil` & MCP `get_district_soil`: (1) farmer plot SHC override (`users/{uid}/plots/{plotId}`), (2) live ISRIC SoilGrids v2.0 REST API, (3) 12-parameter district SHC defaults (`KA`, `PB`, `HR`, `MH`), plus `extract_shc_photo` Gemini Vision OCR for Soil Health Cards. |
| **Tool Calling: Market Prices** | ✅ **Implemented** | Data.gov.in Agmarknet API (`4s` timeout) → `cached_mandi_prices.json` fallback via `POST /tools/mandi-prices`, MCP `get_mandi_prices`, and CrewAI `get_modal_prices` with week-on-week glut detection ($\ge 20\%$ drop), Karnataka statutory vs. passthrough fee modes, and official CCEA/PIB MSP schedules. |
| **Irrigation Advice** | ✅ **Implemented (Engine + MCP)** | Deterministic FAO-56 root-zone soil-water balance (`compute_water_balance`), rainfed guards, 48h rain suppression, dedicated Paddy Alternate Wetting & Drying (`compute_paddy_awd`) with Punjab PPSW Act date compliance, regional electricity feeder window checks, and `Decimal` liter/pump-hour converters (`compute_irrigation_math`). |
| **Crop & Nutrient Advice** | ✅ **Implemented (Engine + MCP)** | 13-crop catalog (`crop_catalog.json`), ICAR-threshold SHC classification & state-specific NPK dosage advisor (`recommend_npk`), weather-only foliar spray safety (`evaluate_spray_window` / MCP `compute_spray_window`), and crop-stage hazard alerts (`evaluate_seasonal_risks` for wheat terminal heat, frost, and tomato/potato late blight). |
| **Selling Advice** | ✅ **Implemented (End-to-End)** | 3-agent CrewAI pipeline (`gemini-3.5-flash-lite` via native `google-genai`) + deterministic `formulas.py` (`run_simulate_net_realization`) ranking `DIRECT_BUYER` (`EX_FARM`/`FOR_MANDI`), `APMC_MANDI`, and conditional `COLD_STORAGE`, plus `HOLD_AMBIENT`/`COLD_STORAGE` break-even (`compute_hold_breakeven`) & `compute_msp_channel`, grounded in `en`/`kn`/`hi`/`mr`. |
| **Bonus: Leaf Photo Crop Disease Detection** | ✅ **Implemented (API + Guardrails)** | `POST /tools/diagnose-leaf` (`run_diagnose_leaf`) using Gemini Vision structured classification constrained to `crop_catalog.json` enums, `< 0.70` confidence KVK abstention, curated ICAR/UAS-Dharwad treatment lookup (`treatment_library.json`), and automatic `> 60%` 12h rain spray block. |
| **Local-Language Support (`en`, `kn`, `hi`, `mr`, `pa`)** | 🟡 **Partial / Backend + Portal** | Deterministic `action_sentences.json` & `fallback_advisories.json` templates in English, Hindi, Kannada, Punjabi, and Marathi (`grounding_renderer.py` with cross-script digit/number-word leak locks); localized rationales & disease/spray advisories (`en`, `kn`, `hi`, `mr`); portal language switcher (`Navbar.tsx`, `BatchDetailView.tsx`). |
| **Voice & WhatsApp Conversational Channel** | 🟡 **In Progress (Contracts + Spike Ready)** | `AdvisorTurnRequest` (with `channel: "web" \| "telegram" \| "whatsapp"`), `AdvisorTurnResponse`, confirmation-gated `PendingAction` (`app/advisor/schemas.py`), `grounding_renderer.py`, GSM-7/UCS-2 `sms_formatter.py`, Telegram account-linking endpoints, and voice architecture benchmark (`voice_spike_benchmark.py` / `docs/voice_spike_report.md`) are built. Live `POST /advisor/turn`, WhatsApp webhook, and live STT/TTS bot runtime remain to be wired. |

---

## 3. System Architecture

```mermaid
flowchart TB
    subgraph Clients ["Client & Channel Surfaces"]
        Portal["Web Portal (apps/web-portal)<br/>React 19 + TypeScript + Vite"]
        MCPClient["Stateless Tool / MCP Clients<br/>(/tools/* & /mcp)"]
        FutureBot["Planned Voice / WhatsApp Gateway<br/>(AdvisorTurnRequest: web / whatsapp / telegram)"]
    end

    subgraph Cloud_Firebase ["Firebase & Cloud Functions v2 (asia-south1)"]
        Auth["Firebase Auth + App Check<br/>(Email, Google, Anonymous Demo)"]
        Firestore[("Cloud Firestore (v3.0)<br/>users, plots, inventory_batches,<br/>private/terms, advisory/latest,<br/>deals, secrets, audit_log, weather_cache")]
        Functions["Cloud Functions v2 (apps/functions)<br/>onBidCreated (Cloud Tasks 60s debounce)<br/>sweepExpiredDeals & sweepExpiredBidsAndRoutes"]
    end

    subgraph Engine ["FastAPI + CrewAI + Agronomy Engine (apps/crewai-engine)"]
        API["FastAPI Server (app/main.py)<br/>/simulate, /deals/*, /batches/*/publish, /auth/telegram-*"]
        ToolsRouter["Typed Tools Router (/tools/*)<br/>& Bearer-Protected FastMCP (/mcp)"]
        Crew["Sequential 3-Agent CrewAI (gemini-3.5-flash-lite)<br/>Market Analyst -> Logistics Analyst -> Lead Strategist"]
        Agro["Deterministic Agronomy & Finance<br/>formulas.py, units.py, grounding.py,<br/>water_balance, paddy_awd, npk_advisor, spray_window, seasonal_risks"]
    end

    subgraph External ["Live External Feeds & Offline Fallbacks"]
        OpenMeteo["Open-Meteo API -> Google Weather -> Regional JSON"]
        SoilGrids["Plot SHC -> ISRIC SoilGrids v2.0 -> District SHC JSON"]
        Agmarknet["Data.gov.in Agmarknet -> cached_mandi_prices.json"]
        Maps["Google Maps Routes -> OSRM -> local_distance_matrix.json"]
        Gemini["Google GenAI SDK (Vertex AI global / AI Studio)<br/>gemini-3.5-flash-lite (Vision + CrewAI)"]
    end

    Portal <-->|"onSnapshot + Auth"| Firestore
    Portal -->|"HTTPS + ID Token"| API
    Functions -->|"Cloud Tasks OIDC POST /simulate"| API
    MCPClient <-->|"Bearer Auth + Rate Limit"| ToolsRouter
    FutureBot -.->|"Next Milestone (/advisor/turn)"| Engine
    API --> Crew
    API --> Firestore
    ToolsRouter --> Agro
    Crew <--> Gemini
    ToolsRouter --> OpenMeteo
    ToolsRouter --> SoilGrids
    ToolsRouter --> Agmarknet
    Crew --> Maps
    Crew --> Agro
```

### Core Engineering Invariants

1. **Zero LLM Math (`app/formulas.py`, `app/agronomy/*`, `app/units.py`):** Large language models never compute rupees, water volumes, pump hours, NPK doses, or break-even prices. All financial and agronomic math runs in deterministic Python using `Decimal` (`ROUND_HALF_UP`).
2. **Gate-7 Numeric Grounding & Typed-Token Safety (`app/grounding.py`, `app/advisor/grounding_renderer.py`):** Every numeric literal in farmer-facing English and regional (`kn`, `hi`, `mr`) rationales is verified against tool/formula outputs within `±0.01` tolerance. In `app/advisor/grounding_renderer.py`, Python owns the deterministic `action_sentence` (`en`, `hi`, `kn`, `pa`, `mr`), while LLM explanatory prose is restricted to `<= 2` sentences using digit-free typed tokens (`{{n:key}}`, `{{t:key}}`, `{{time:key}}`, `{{date:key}}`), scanning across ASCII, Devanagari, Kannada, and Gurmukhi digits plus localized number words and contradictory action verbs before falling back to reviewed templates (`data/templates/fallback_advisories.json`).
3. **Zero-Hallucination Disease & Pesticide Safety (`app/tools/disease_tool.py`):** Gemini Vision outputs only an allowed `crop_id`, `disease_label`, `confidence`, and `severity`. Recommendations are strictly looked up from `data/treatment_library.json`, abstain below `70%` confidence, check 12-hour rainfall before suggesting foliar sprays, and always attach Krishi Vigyan Kendra (KVK) escalation guidance.
4. **Native Google GenAI SDK (`app/config.py`):** Uses CrewAI `>= 1.15.0`'s native `GeminiCompletion` (`google-genai`, locked to `gemini-3.5-flash-lite`) with explicit `thinking_level` (`"medium"` for Market & Logistics agents, `"high"` for Strategist) and environment-toggled Vertex AI (`GOOGLE_GENAI_USE_VERTEXAI=true|false`).

---

## 4. Tool Calling: Weather, Soil Health & Market Prices

All external tools return a standardized `ToolResponse[T]` envelope (`tool_name`, `source`, `fetched_at`, `is_fallback`, `attribution`, `data`) and are exposed via **FastAPI REST (`POST /tools/*`, rate-limited at `20/min`)** and a **Bearer-authenticated, Firestore sliding-window rate-limited FastMCP server mounted at `/mcp`**.

### A. Live Weather Tools (`weather_tool.py` & `weather_tools.py`)
- **REST (`POST /tools/weather`):** Queries Open-Meteo (`4s` timeout) for hourly temperature, RH, precipitation probability, soil moisture (`0–7 cm`), and daily `ET0`, falling back to `data/cached_district_weather.json`.
- **14-Day Agronomy Window (`fetch_weather_with_history` / MCP `get_weather`):**
  - Single Open-Meteo request (`past_days=7`, `forecast_days=7`) including `et0_fao_evapotranspiration`, `wind_speed_10m`, RH, precipitation, and multi-depth soil moisture (`3–9 cm`, `9–27 cm`, `27–81 cm`).
  - Cached in Firestore `weather_cache/{geohash}` with explicit `expires_at > now` validation (`60 min` TTL).
  - Fallback hierarchy: valid cache → live Open-Meteo → optional Google Weather API (`GOOGLE_WEATHER_FALLBACK_ENABLED`) → disclosed stale cache → seasonal district fallback (`data/regions/{KA,PB,HR,MH}/weather_fallback.json`).

### B. Soil Health Data Tools (`soil_tool.py` & `soil_tools.py`)
- **REST (`POST /tools/soil`):** Resolves soil properties (`soil_type`, `texture`, `pH`, `EC`, `OC`, `N/P/K`, and micronutrients `S, Zn, Fe, B, Mn, Cu`) in priority order:
  1. Farmer's saved plot Soil Health Card (`users/{uid}/plots/{plot_id}.soil_profile`).
  2. Live **ISRIC SoilGrids v2.0** REST API (`rest.isric.org`, `4s` timeout) merged with district NPK baselines.
  3. 12-parameter District SHC baseline (`data/district_soil_health.json`).
- **MCP `get_district_soil`:** Stateless district SHC lookup across `KA`, `PB`, `HR`, `MH` (`data/regions/{state}/shc_defaults.json`) carrying `{source, year, verified}` provenance.
- **SHC Photo OCR (`extract_shc_photo`):** Parses photos of Government of India Soil Health Cards using `gemini-3.5-flash-lite` structured output (`ShcExtractedProfile`) and wraps results in a confirmation-gated `PendingAction(action_type="SAVE_SOIL_PROFILE")` with a 5-minute expiry and SHA-256 payload hash.

### C. Market Prices & MSP Tools (`market_tools.py`, `formulas.py`)
- **REST (`POST /tools/mandi-prices`), MCP `get_mandi_prices`, & CrewAI `get_modal_prices`:**
  - Queries **Data.gov.in Agmarknet API** (`4s` timeout) and falls back cleanly to `data/cached_mandi_prices.json`.
  - Computes **week-over-week glut detection** (`glut_detected = True` when modal price drops $\ge 20\%$).
  - Applies state-aware statutory fee schedules (`data/mandi_fee_schedules.json`):
    - **`karnataka_statutory` (default in Karnataka):** Under Karnataka APMC Act 1966 §§ 65(2) & 78(1), statutory market cess (`τ_cess`) and commission (`μ_commission`) are borne by the buyer (`0.0` farmer deduction), deducting only weighing/hamali (`₹15/qtl`).
    - **`passthrough_estimate` (non-KA states or stress-test mode):** Deducts `1.5%` cess + `2.25%` commission + `₹15/qtl` hamali.
- **Official MSP Lookup (`get_msp_entry` & `compute_msp_channel`):** Evaluates sovereign Minimum Support Price procurement (`data/msp_schedules.json`) for Kharif 2026–27 (`paddy`, `maize`, `bajra`, `cotton`) and Rabi 2027–28 (`wheat`, `gram`, `mustard`).

---

## 5. Crop, Irrigation & Selling Advisory Engines

### A. Irrigation Advisory (`app/agronomy/water_balance.py` & `paddy_awd.py`)
- **Upland FAO-56 Root-Zone Water Balance (`compute_water_balance` / MCP `compute_irrigation_math`):**
  - Reconstructs daily root-zone depletion $D_t$ using piecewise-linear crop coefficients $K_c(d)$, interpolated root depth $Z_r(d)$, soil texture `TAW`/`RAW`, and `last_irrigated_at` (falling back to a low-confidence depth-weighted volumetric soil moisture proxy if `last_irrigated_at` is unknown).
  - Evaluates a **48-hour forecast horizon** with four explicit decisions: `IRRIGATE_NOW`, `IRRIGATE_LATER`, `SKIP_RAIN` (triggered only when forecast rain probability $\ge 50\%$ and rain $\ge 5.0\text{ mm}$), `SKIP_MOIST_SOIL`, plus immediate `NOT_APPLICABLE_RAINFED` guard.
  - Checks regional agricultural feeder windows (`KA`, `PB`, `HR`, `MH`) and converts net depth into **gross liters, liters per local land unit (`guntha`, `killa`, `bigha`, `hectare`), and borewell pump hours**.
- **Paddy Alternate Wetting & Drying (`compute_paddy_awd`):**
  - Handles establishment saturation (`0–15` DAT/DSR), vegetative AWD dry-down cycles, continuous ponding at flowering (`2–5 cm`), pre-harvest drain cutoffs (`14` days transplanted / `10` days DSR → `STOP_PREHARVEST_DRAIN`), missing-slot prompts (`standing_water_observed`), and **Punjab Preservation of Sub-Soil Water (PPSW) Act** transplanting date validation (`regions/PB/config.json`).

### B. Crop, Nutrient, Spray & Hazard Advisory (`app/agronomy/`)
- **13-Crop Catalog (`data/crop_catalog.json` & `apps/web-portal/src/data/cropCatalog.ts`):**
  - Perishable horticulture (`tomato`, `green_chilli`, `banana`), semi-perishable (`onion`, `potato`), bulk grains (`paddy`, `maize`, `wheat`, `mustard`, `bajra`, `gram`), and fibre/spice (`cotton`, `turmeric`).
- **NPK Fertilizer Dose Advisor (`recommend_npk`):** Classifies N/P/K/OC/pH/EC against ICAR bounds (`nutrient_classes.json`), retrieves state-calibrated doses (`regions/{state}/npk_recommendations.json`), flags soil tests older than `730` days (`SOIL_TEST_STALE_OVER_2_YEARS`), and marks unverified district baselines as indicative.
- **Weather-Only Spray Window (`evaluate_spray_window` / MCP `compute_spray_window`):** Blocks spraying on high drift wind, low wind thermal inversion, high temperature evaporation, or $\ge 40\%$ 6-hour rain probability, and scans upcoming hours for the next safe window while escalating product/dose choice to KVK.
- **Seasonal Hazard Alerts (`evaluate_seasonal_risks`):** Detects wheat terminal heat ($\ge 35^\circ\text{C}$ during grain filling), frost/fog ($\le 4^\circ\text{C}$), and tomato/potato late-blight conducive windows ($10\text{–}22^\circ\text{C}$ and $\text{RH} \ge 85\%$ for 24h+).

### C. Selling Advisor & Multi-Agent Simulation (`app/main.py`, `app/agents/`, `app/tools/simulate_tool.py`, `app/formulas.py`)
- **Sequential 3-Agent CrewAI Pipeline (`POST /simulate`):**
  1. **Market Intelligence Analyst:** Gathers Agmarknet/cached modal prices and filters `OPEN` `buyer_bids` against `private/terms` floor prices, bid expiry, same-realm isolation (`demo` vs `live`), and buyer trust ($\ge 3.5\star$ or `PROVISIONAL`).
  2. **Logistics & Risk Analyst:** Fetches crop shrinkage rates, evaluates transporter routes (`Google Maps` → `OSRM` → `local_distance_matrix.json`), and checks split-load feasibility (`perishable_horticulture` max 3 trips, `semi_perishable`/`fibre_spice` max 6, `bulk_grain` max 10).
  3. **Lead Economic Strategist:** Invokes deterministic `compute_channel_economics` & `rank_channels` across **three channels**:
     - `DIRECT_BUYER` (`EX_FARM` pickup or `FOR_MANDI` delivered)
     - `APMC_MANDI` benchmark anchor
     - Conditional `COLD_STORAGE` (triggered when glut $\ge 20\%$ or best immediate price falls below the farmer's floor price)
- **Zero-Bid Guard & Idempotent Locking:** Skips CrewAI completely (`0` LLM tokens) when zero eligible bids pass filters (`simulation_state: "AWAITING_BIDS"`), enforces atomic `SIMULATING` locks with 90s stale takeover and 60s `auto_bid_debounce`, and writes recommendations privately to `inventory_batches/{batchId}/advisory/latest` and `simulation_runs/{runId}`.
- **Hold vs. Sell Break-Even (`compute_hold_breakeven` / MCP `compute_hold_breakeven`):** Computes exact `Decimal` break-even selling price and required uplift % for both `COLD_STORAGE` and `HOLD_AMBIENT` (godown) storage, explicitly flagging historical mandi trends as `is_forecast=False`.
- **Bayesian Trust Score (`compute_bayesian_trust_score`):** $S_{\text{new}} = \text{clamp}\left(\frac{3.5 \times 3 + \text{rating\_sum}}{3 + \text{rating\_count}}, 1.0, 5.0\right)$, promoting `PROVISIONAL` users to `VERIFIED` after 3 completed deals.

---

## 6. Bonus Feature: Leaf Photo Crop Disease Detection

Implemented in [`apps/crewai-engine/app/tools/disease_tool.py`](apps/crewai-engine/app/tools/disease_tool.py) and exposed at `POST /tools/diagnose-leaf`:

1. **Constrained Vision Classification:** Accepts `image_base64` or `image_gcs_uri` (+ optional `crop_hint`) and calls `gemini-3.5-flash-lite` with `response_schema=CropDiseaseClassification`, restricting output to known `crop_catalog.json` `disease_labels`.
2. **Confidence Abstention (`< 0.70`):** Any prediction below `70%` confidence (or an invalid/unavailable vision response) immediately abstains from recommending chemicals, marks `escalated_to_kvk=True`, and returns localized guidance (`en`, `kn`, `hi`, `mr`) asking for a clearer daylight close-up and KVK consultation.
3. **Curated ICAR Treatment Library Only:** Never allows the LLM to invent pesticide molecules or doses; looks up `treatment_id`, `chemical_active`, `dosage`, `phi_days` (pre-harvest interval), and `cultural_controls` strictly from [`data/treatment_library.json`](apps/crewai-engine/data/treatment_library.json).
4. **Live Rain Spray Guard:** For `spray_rain_sensitive` treatments, automatically invokes `fetch_weather`; if `rain_prob_12h_pct > 60%`, prepends a localized **DO NOT SPRAY TODAY** alert (`spray_safe_now=False`).

---

## 7. Local-Language Voice & WhatsApp Progress

What is built today toward the conversational experience, and what remains next:

- **Built Foundation:**
  - **Unified Conversational Contracts & Grounded Rendering (`app/advisor/`):**
    - `schemas.py`: `AdvisorTurnRequest` (supporting `channel: "web" | "telegram" | "whatsapp"`, `text`, `image_base64`, `image_gcs_uri`, `plot_id`, `batch_id`, `language`), `AdvisorTurnResponse` (`action_sentence`, `explanation_text`, `spoken_text`, `sms_preview`, `sms_encoding`, `sms_segments`, `data_freshness`, `provenance`, `pending_action`), and SHA-256 confirmation-gated `PendingAction` models (`SAVE_SOIL_PROFILE`, `CONFIRM_IRRIGATION`, `CONFIRM_SPRAY`, `SAVE_PLOT`).
    - `grounding_renderer.py`: Typed-token numeric/unit localization (`en`, `hi`, `kn`, `pa`, `mr`), cross-script raw-digit & number-word leak checks, and reviewed fallback templates (`data/templates/`).
    - `sms_formatter.py`: Exact 3GPP GSM 03.38 (`GSM-7`) vs. `UCS-2` character-level encoding & segment calculator for concise SMS/alert fallbacks.
  - **Voice Spike Benchmark (`scripts/voice_spike_benchmark.py` & `docs/voice_spike_report.md`):** Benchmarks Kannada (`kn-IN`), Hindi (`hi-IN`), and Marathi (`mr-IN`) agricultural queries comparing Cloud STT v2 (`Chirp 3`) vs. native `gemini-3.5-flash-lite` audio input + Cloud Text-to-Speech.
  - **Bot Identity Linking (`POST /auth/telegram-link-token`, `/auth/telegram-link-complete`):** Server-authoritative single-use hashed deep-link tokens (`telegram_links` & `telegram_identities`).
  - **Multilingual Output Support (`en`, `hi`, `kn`, `mr`, `pa`):** Pre-grounded rationale/disease/spray templates (`en`, `kn`, `hi`, `mr`), 5-language advisor action templates (`en`, `hi`, `kn`, `pa`, `mr`), and portal UI language selector.
- **Remaining Work to Complete End-to-End Voice & WhatsApp UX:**
  - Implement and mount the `POST /advisor/turn` & `POST /advisor/confirm` intent-routing endpoints consuming the existing weather, soil, agronomy, disease, and simulation tools.
  - Deploy the messaging/voice channel gateway (WhatsApp Business Cloud API / Twilio webhook + live STT/TTS audio handling) and wire GCP `speech.googleapis.com` / `texttospeech.googleapis.com`.
  - Add in-portal conversational chat, voice recorder, and leaf-photo upload UI components in `apps/web-portal/`.

---

## 8. Tripartite Web Portal, Cloud Functions & Security (`v3.0`)

- **Web Portal (`apps/web-portal/`, React 19 + TypeScript + Vite + Tailwind CSS):**
  - **Role Dashboards:** `FarmerDashboard.tsx`, `BatchDetailView.tsx`, `WholesalerDashboard.tsx`, `TransporterDashboard.tsx`.
  - **Farm Plots & Multi-Unit Support:** Farmers manage plots (`users/{uid}/plots/{plotId}`) with irrigation type (`drip`, `sprinkler`, `flood`, `rainfed`), sowing date, soil profile, `LocationPicker.tsx` (India bounding-box validation + geohashing), and local units (`acre`, `hectare`, `bigha`, `guntha`; `qtl`, `kg`, `ton`, `maund`).
  - **Sealed-Bid Privacy & Server-Authoritative Transactions:** Floor price and exact pickup GPS stay isolated in `inventory_batches/{batchId}/private/terms`; AI recommendations stay in `advisory/latest`; deal booking (`POST /deals`), PIN verification (`POST /deals/{id}/verify-pin`), payment confirmation (`POST /deals/{id}/confirm-payment`), deal cancellation (`POST /deals/{id}/cancel`), and reviews (`POST /deals/{id}/review`) all execute via atomic Firestore transactions (`app/transactions.py`) with salted SHA-256 OTP hashes in `secrets/verifier` and immutable `audit_log` entries.
  - **1-Click Demo Mode:** Works with anonymous Firebase auth (isolated per-session `is_demo`/`demo_owner_uid` realm) or local demo fallback math (`demoFallbackMath.ts`) with persona switching (`Switch Role`), `Seed Data`, and `Clean Data` buttons.
- **Cloud Functions v2 (`apps/functions/`, `asia-south1`):**
  - `onBidCreated`: Increments `bid_count` and schedules a Cloud Tasks job with a 60-second deduplication window calling `POST /simulate` (`trigger: "auto_bid_debounce"`).
  - `sweepExpiredDeals` & `sweepExpiredBidsAndRoutes`: Scheduled every 15 minutes to expire stale deals past `48h` pickup deadlines and stale open bids/routes.
- **Firestore Security Rules & Indexes (`firestore.rules`, `firestore.indexes.json`, `tests/security_rules/firestore_rules.test.mjs`):**
  - Enforces strict field-level allowlists, same-realm (`is_demo`) isolation, owner-only `private/terms` and `advisory/latest` access, and zero client access to `secrets/verifier`, `audit_log`, or `idempotency_keys`.

---

## 9. Repository Structure

```text
KisaanSaathi1/
├── README.md                                  # Project overview, problem alignment & status
├── firebase.json                              # Firestore rules, indexes, functions & emulator config
├── firestore.rules                            # Production Firestore v3.0 security rules
├── firestore.indexes.json                     # Composite Firestore indexes
├── troubleshootai.md                          # GCP & Vertex AI setup notes
│
├── apps/
│   ├── crewai-engine/                         # FastAPI + MCP + CrewAI + Agronomy Backend
│   │   ├── app/
│   │   │   ├── main.py                        # FastAPI endpoints (/simulate, /deals/*, /batches/*, /auth/*, /mcp)
│   │   │   ├── tools_router.py                # Shared REST router (/tools/weather, /soil, /mandi-prices, /simulate, /diagnose-leaf)
│   │   │   ├── mcp_server.py                  # Bearer-auth & rate-limited FastMCP server (/mcp)
│   │   │   ├── config.py                      # Native google-genai / CrewAI config (gemini-3.5-flash-lite)
│   │   │   ├── schemas.py                     # Shared Pydantic v2 tool & API contracts
│   │   │   ├── formulas.py                    # Deterministic Net Realization, MSP, Hold Breakeven & Bayesian Trust math
│   │   │   ├── grounding.py                   # Gate-7 numeric grounding & en/kn/hi/mr template renderer
│   │   │   ├── transactions.py                # Atomic Firestore v3.0 transactions, locks, PINs & audit log
│   │   │   ├── security.py                    # Firebase Auth, App Check, Cloud Tasks OIDC, OTP hashing, slowapi
│   │   │   ├── rate_limit.py                  # Firestore sliding-window distributed rate limiter
│   │   │   ├── region_loader.py               # KA / PB / HR / MH regional config & defaults loader
│   │   │   ├── units.py                       # Decimal area, weight & water volume unit converters
│   │   │   ├── firebase_client.py             # Firebase Admin SDK singleton
│   │   │   ├── advisor/                       # schemas.py, grounding_renderer.py, sms_formatter.py
│   │   │   ├── agents/                        # market_agent.py, logistics_agent.py, strategist_agent.py
│   │   │   ├── agronomy/                      # water_balance.py, paddy_awd.py, npk_advisor.py, spray_window.py, seasonal_risks.py
│   │   │   └── tools/                         # weather_tool(s).py, soil_tool(s).py, market_tools.py, routing_tools.py, simulate_tool.py, disease_tool.py, strategy_tools.py
│   │   ├── data/                              # 13-crop catalog, MSP schedules, treatment library, rationale/action templates, fee schedules, decay, cached fallbacks
│   │   │   ├── templates/                     # action_sentences.json & fallback_advisories.json (en, hi, kn, pa, mr)
│   │   │   └── regions/{KA,PB,HR,MH}/         # State configs, SHC defaults, NPK recommendations, weather fallbacks
│   │   ├── scripts/                           # benchmark_gate4.py, migrate_firestore_v2.py, migrate_firestore_v3.py, voice_spike_benchmark.py
│   │   ├── tests/                             # Unit/integration tests + offline API fixtures
│   │   ├── Dockerfile
│   │   ├── requirements.txt
│   │   └── .env.example
│   │
│   ├── functions/                             # Cloud Functions v2 (TypeScript, asia-south1)
│   │   ├── src/                               # index.ts, debounce.ts, sweeps.ts
│   │   └── test/                              # debounce.test.mjs, sweeps.test.mjs
│   │
│   └── web-portal/                            # React 19 + TypeScript + Vite Web Portal
│       ├── src/
│       │   ├── App.tsx, types/index.ts, data/cropCatalog.ts
│       │   ├── context/AuthContext.tsx, hooks/useRealtime.ts
│       │   ├── services/                      # firebase.ts, aiSimulation.ts, demoFallbackMath.ts
│       │   ├── seed/seedData.ts
│       │   └── components/                    # farmer/, wholesaler/, transporter/, shared/ (incl. LocationPicker.tsx)
│       ├── firestore.rules
│       ├── .env.example
│       └── package.json
│
├── docs/
│   ├── GEMINI_LLM_AGENT_GUIDELINES.md         # Vertex AI / GenAI SDK & zero-hallucination guidelines
│   ├── SESSION_HANDOFF.md                     # Detailed multi-phase engineering handoff
│   └── voice_spike_report.md                  # Kannada / Hindi / Marathi voice benchmark report
│
└── tests/
    └── security_rules/                        # Firebase Firestore Rules emulator test suite
```

---

## 10. Setup & Verified Tests

### 1. Backend Engine (`apps/crewai-engine`)

Prerequisites: **Python 3.11+**, and a Firebase/GCP service account key (for Vertex AI or Firestore). See [`docs/GEMINI_LLM_AGENT_GUIDELINES.md`](docs/GEMINI_LLM_AGENT_GUIDELINES.md) for credential details.

```bash
cd apps/crewai-engine
python -m venv .venv

# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env
```

Run the backend test suite (verified **213 passed**):

```bash
pytest -q
```

Start the FastAPI + MCP server:

```bash
uvicorn app.main:app --reload --port 8000
```

- Health check: `http://localhost:8000/health`
- Swagger UI: `http://localhost:8000/docs`
- Mounted FastMCP endpoint: `http://localhost:8000/mcp`

### 2. Cloud Functions v2 (`apps/functions`)

```bash
cd apps/functions
npm install
npm test
```

### 3. Web Portal (`apps/web-portal`)

```bash
cd apps/web-portal
npm install
cp .env.example .env   # Optional: leave blank for Demo Mode fallback
npm run dev            # Runs Vite dev server (default http://localhost:5173)
```

- Build & lint scripts: `npm run build` (`tsc -b && vite build`) and `npm run lint` (`oxlint`).

---

<div align="center">
  <sub>Built for Indian Farmers • Powered by CrewAI, Google GenAI (`gemini-3.5-flash-lite`), FastAPI, FastMCP, React & Firebase</sub>
</div>
