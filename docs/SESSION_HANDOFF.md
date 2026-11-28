# KisaanSaathi v2.1 — Session Handoff & Test Guide

> **For Antigravity IDE / New Laptop Agent:** Read this file first before modifying code or running deploys. This captures the exact state after **Phases 1–5 implementation & verification** on branch `Test_1`.

---

## 1. Current Branch & Repository State
* **Git Remote:** `https://github.com/RainJafarImam/KisaanSaathi1.git`
* **Active Branch:** `Test_1` (intentionally **not** merged/pushed to `main` yet until live testing completes on the new machine)
* **Firebase / GCP Project ID:** `kisaansaathi-28cec` (`asia-south1` for Firestore / Cloud Functions / Cloud Tasks; `global` for Gemini)

---

## 2. New Laptop Setup (Manual Secret Files Required)
Because `.gitignore` protects credentials, copy these **gitignored** files from the previous laptop into the exact same relative paths before booting the app:

1. `apps/crewai-engine/.env`
2. `apps/web-portal/.env`
3. `apps/crewai-engine/kisaansaathi-28cec-firebase-adminsdk-fbsvc-1a3452a524.json`
4. `kisaansaathi-28cec-firebase-adminsdk-fbsvc-1a3452a524.json` (root copy, if running scripts from root)

*(Check `GOOGLE_APPLICATION_CREDENTIALS` in `apps/crewai-engine/.env` if your repo folder path changed on the new laptop — update it to the local path or filename inside `apps/crewai-engine/`.)*

### Install Dependencies
```bash
# Backend (Python 3.11+ / 3.13)
cd apps/crewai-engine
pip install -r requirements.txt

# Web Portal
cd ../web-portal
npm install

# Cloud Functions v2
cd ../functions
npm install

# Firestore Rules Emulator Tests (Gate 6)
cd ../../tests/security_rules
npm install
```

---

## 3. Architecture Implemented (Phases 1–5)

### Phase 1 — Data Catalogs & Firestore Migration
* **Catalogs (`apps/crewai-engine/data/`):**
  * `crop_catalog.json` (9 crops: `tomato`, `onion`, `green_chilli`, `potato`, `paddy`, `maize`, `cotton`, `banana`, `turmeric`)
  * `mandi_fee_schedules.json` (`karnataka_statutory` vs `passthrough_estimate`)
  * `treatment_library.json` (ICAR-style curated treatments keyed by catalog `disease_label`)
  * `rationale_templates.json` (`en`, `kn`, `hi`, `mr`)
  * Offline fallbacks: `cached_district_weather.json`, `district_soil_health.json`, `cached_mandi_prices.json`, `local_distance_matrix.json`
* **Migration Script:** `apps/crewai-engine/scripts/migrate_firestore_v2.py` (`--dry-run` / `--apply`)

### Phase 2 — Native CrewAI + Gemini SDK + Shared Tools + MCP
* **LLM Config:** `apps/crewai-engine/app/config.py` using native `crewai.llms.providers.gemini.GeminiCompletion` (`google-genai`, model `gemini-3.5-flash-lite`, zero LiteLLM), supporting `GOOGLE_GENAI_USE_VERTEXAI` toggle (`true` -> `global`, `false` -> AI Studio key).
* **5 Shared Tools (`apps/crewai-engine/app/tools/`):**
  * `weather_tool.py` (`fetch_weather`, Open-Meteo -> district cache fallback)
  * `soil_tool.py` (`fetch_soil_profile`, plot override -> ISRIC SoilGrids -> SHC district baseline)
  * `market_tools.py` (`fetch_mandi_prices`, Agmarknet -> cached fallback + `karnataka_statutory`/`passthrough_estimate`)
  * `simulate_tool.py` (`run_simulate_net_realization`)
  * `disease_tool.py` (`run_diagnose_leaf`, `< 0.70` confidence KVK abstain, curated treatment lookup only, `> 60%` 12h rain spray block)
* **Surfaces:** FastAPI router `app/tools_router.py` (`/tools/*`) + FastMCP mounted at `/mcp/` (`app/mcp_server.py`).
* **Numeric Grounding:** `apps/crewai-engine/app/grounding.py` (`verify_numeric_grounding` + `render_rationale`).

### Phase 3 — Transactional Backend, Security Rules & Cloud Functions Debounce
* **Deterministic Finance:** `apps/crewai-engine/app/formulas.py` (gross, backhaul/split-load logistics + itemized surcharges, Karnataka/passthrough mandi deductions, shrinkage, holding cost, Bayesian trust penalty `C=3.5, m=3`).
* **Auth & Rate Limiting:** `apps/crewai-engine/app/security.py` (Firebase ID token auth, `enforce_demo_access`, salted SHA-256 OTP hashing, `slowapi` rate limiting).
* **Transactional Handlers:** `apps/crewai-engine/app/transactions.py` & `app/main.py`:
  * `POST /simulate` (atomic `SIMULATING` lock, 90s stale takeover, 60s `auto_bid_debounce`, 0-bid guard)
  * `POST /deals` (salted OTP hashes on parent doc + isolated `secrets/farmer` and `secrets/buyer`)
  * `POST /deals/{deal_id}/verify-pin` (EX_FARM buyer `farmgate`; FOR_MANDI transporter `farmgate` -> `scale`; supports `(is_anon and is_demo)` demo sessions)
  * `POST /deals/{deal_id}/review` (post-`FULFILLED` Bayesian trust update + `PROVISIONAL -> VERIFIED` promotion)
  * `POST /auth/telegram-link-token` & `POST /auth/telegram-link-complete`
* **Security Rules & Indexes:** `firestore.rules` (synced to `apps/web-portal/firestore.rules`), `firestore.indexes.json`, `firebase.json`.
* **Cloud Functions v2 (`apps/functions/`):** `asia-south1` `onDocumentCreated` trigger on `buyer_bids/{bidId}` using Cloud Tasks 60s task deduplication (`src/debounce.ts`, `src/index.ts`).

### Phase 4 — Web Portal Parity (`apps/web-portal/`)
* Synchronized `src/types/index.ts`, `src/data/cropCatalog.ts`, `src/services/demoFallbackMath.ts`, `src/components/shared/LocationPicker.tsx`
* Split public/private profile (`createUserProfile` writes PII to `users/{uid}/private/profile`), live `aiSimulation.ts` client, `useRealtime.ts` (`authUid`-aware listeners), idempotent `seedDatabase()` in `src/seed/seedData.ts`, dashboards (`FarmerDashboard.tsx`, `BatchDetailView.tsx`, `WholesalerDashboard.tsx`, `TransporterDashboard.tsx`).

### Phase 5 — Verification Gates & Voice Spike
* **Pytest Suite (`apps/crewai-engine/tests/`):** 52 passing tests (`test_formulas.py`, `test_frontend_parity.py`, `test_grounding.py`, `test_concurrency.py`, `test_llm_provider_toggle.py`, `test_phase1_catalogs.py`, `test_routing_tools.py`, `test_strategy_tools.py`, `test_tools_and_mcp.py`).
* **Gate 4 & Voice Spike Scripts (`apps/crewai-engine/scripts/`):** `benchmark_gate4.py`, `voice_spike_benchmark.py`, and report in `docs/voice_spike_report.md`.
* **Gate 6 Emulator Audit:** `tests/security_rules/firestore_rules.test.mjs` (5/5 pass against Firebase Firestore Emulator).

---

## 4. Verified Passing Commands (Before Transfer)
All of these exited `0` after our final edits:
* `cd apps/crewai-engine && pytest -v` -> **52 passed** (offline/mocked external APIs + `FakeFirestore` double)
* `cd apps/functions && npm test` -> **`tsc` + 1/1 passed**
* `cd apps/web-portal && npx tsc -b && npm run lint && npm run build` -> **`0` errors** (`5` non-blocking `oxlint` warnings; use `RAYON_NUM_THREADS=1 UV_THREADPOOL_SIZE=1` if building on low-RAM Windows)
* `cd tests/security_rules && npx firebase-tools emulators:exec --project kisaansaathi-rules-audit --only firestore "node --test firestore_rules.test.mjs"` -> **5 passed, 0 failed** (needs JDK 17/21+ on `PATH`)
* `cd apps/crewai-engine && python scripts/migrate_firestore_v2.py --dry-run` -> **Exited 0** (`17` users, `9` batches, `1` bid, `2` demo routes, `1` demo plot)

---

## 5. Open Blockers & Remaining Tasks (Pick Up Here!)

1. **Unblock Live Gemini API (`403 PERMISSION_DENIED`):**
   * Currently both `GEMINI_API_KEY` and `GCP_AUTH_KEY` fail on `generativelanguage.googleapis.com` with `403 PERMISSION_DENIED` (`ACCESS_DENIED`).
   * **Action:** Enable **Generative Language API** (`generativelanguage.googleapis.com`) in GCP Console for `kisaansaathi-28cec` (or swap in an unrestricted Google AI Studio key in `apps/crewai-engine/.env`), then run:
     ```bash
     cd apps/crewai-engine
     python scripts/benchmark_gate4.py
     ```
2. **Fix Cloud Tasks -> `POST /simulate` Auth Before Deploying Cloud Functions:**
   * `apps/functions/src/debounce.ts` dispatches `POST /simulate` with an OIDC ID token (`TASKS_INVOKER_SA_EMAIL`), while `POST /simulate` (`apps/crewai-engine/app/security.py` `get_verified_user`) currently accepts only Firebase Auth ID tokens.
   * **Action:** Add an internal Cloud Tasks OIDC token / shared service secret check in `app/security.py` for `/simulate` (`trigger="auto_bid_debounce"`).
3. **Optional Voice Spike Live Run:**
   * Install `pip install google-cloud-speech google-cloud-texttospeech`, enable Cloud Speech & TTS APIs in `kisaansaathi-28cec`, and run `python scripts/voice_spike_benchmark.py`.
4. **Optional Env Vars in `apps/crewai-engine/.env` & `apps/web-portal/.env`:**
   * `BOT_WEBHOOK_SECRET` is blank (`/auth/telegram-link-complete` returns `503` until set).
   * `GOOGLE_MAPS_API_KEY` is blank (OSRM/local fallback works cleanly without it).
   * `VITE_CREWAI_ENGINE_URL` defaults to `http://localhost:8000` (set for deployed Cloud Run URL).
5. **Apply Live Migration & Deploy to Firebase (Once Tested Locally):**
   * Enable **Anonymous Sign-In** in Firebase Console -> Authentication -> Sign-in method (needed for live Demo Mode).
   * Run `cd apps/crewai-engine && python scripts/migrate_firestore_v2.py --apply` (note: 3 legacy live batches use `Garlic`/`Ginger` outside the 9-crop client rule enum).
   * Run `firebase login` and deploy `firestore.rules`, `firestore.indexes.json`, and `apps/functions`.
6. **Note on Pre-v2.1 Root Scratch Scripts in `apps/crewai-engine/`:**
   * Ignore or clean up legacy scratch scripts (`test_all_auth.py`, `test_run.py`, `inspect_agent_outputs.py`, `verify_phase2_plan.py`) — they predate the v2.1 refactor; active suites are in `apps/crewai-engine/tests/` and `apps/crewai-engine/scripts/`.

---

## 6. Quick Local Run Commands on the New Laptop
Terminal 1 (Backend):
```bash
cd apps/crewai-engine
uvicorn app.main:app --reload --port 8000
```
Terminal 2 (Frontend):
```bash
cd apps/web-portal
npm run dev
```
