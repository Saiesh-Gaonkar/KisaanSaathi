# KisaanSaathi — Gemini LLM & AI Agent Usage Guidelines

This guide captures the exact configuration, credential rules, and agent guardrails verified for `apps/crewai-engine` so you avoid the `401` / `402` / `403` errors and latency/hallucination pitfalls encountered during setup.

---

## 1. Authentication & Provider Mode (`Vertex AI` vs `AI Studio`)

Always route through `settings.get_crewai_llm(...)` or `settings.get_genai_client()` in [`apps/crewai-engine/app/config.py`](../apps/crewai-engine/app/config.py). Never hardcode `genai.Client(...)` or `LLM(...)` directly with ad-hoc env vars.

### Recommended Default (Active & Working): **Vertex AI Global + Service Account ADC**

In `apps/crewai-engine/.env`:

```env
GOOGLE_GENAI_USE_VERTEXAI=true
GOOGLE_CLOUD_PROJECT=kisaansaathi-28cec
GOOGLE_CLOUD_LOCATION=global
GEMINI_MODEL=gemini-3.5-flash-lite
GOOGLE_APPLICATION_CREDENTIALS=<path-to-service-account-json>
```

- **Why this works:** Uses IAM/ADC via your service account JSON against `aiplatform.googleapis.com`, avoiding AI Studio prepayment limits and API-key restriction issues.
- **Do not mix `api_key` with `project`/`location`:** In `google-genai`, passing both `api_key` and `project`/`location` triggers a conflict warning (`Project/location parameters are ignored when using API keys`). `app/config.py` uses `_isolated_env(...)` to keep ADC and API-key modes cleanly separated.

### Why `GOOGLE_GENAI_USE_VERTEXAI=false` (AI Studio) Failed Earlier

| Credential / Key Type | Endpoint | Observed Result | Cause |
| --- | --- | --- | --- |
| Firebase / Web API Key (`AIzaSy...`) | `generativelanguage.googleapis.com` | `403 ACCESS_DENIED` | Key is for Firebase client auth, not Gemini Developer API `generateContent`. |
| Firebase / Web API Key (`AIzaSy...`) | `aiplatform.googleapis.com` | `401 UNAUTHENTICATED` | Vertex AI requires OAuth2/ADC or a Vertex AI Express key, not `AIzaSy...`. |
| New AI Studio Key (`AQ.Ab8...`) | `generativelanguage.googleapis.com` | `402 RESOURCE_EXHAUSTED` | `GET /models` returns `200`, but `generateContent` is blocked because AI Studio prepayment credits are depleted (`https://ai.studio/projects`). |
| New AI Studio Key (`AQ.Ab8...`) | `aiplatform.googleapis.com` | `403 PERMISSION_DENIED` | Key restrictions block `PredictionService.GenerateContent` on `aiplatform.googleapis.com`. |
| **Service Account ADC** (`GOOGLE_GENAI_USE_VERTEXAI=true`) | `aiplatform.googleapis.com` (`global`) | **`200 OK`** | Active & verified for `gemini-3.5-flash-lite`. |

> **Important:** Enabling unrelated Google Cloud APIs (such as **Vector Search API**) does **not** fix `402` prepayment errors on AI Studio or lift API-key restrictions on `aiplatform.googleapis.com`. Keep `GOOGLE_GENAI_USE_VERTEXAI=true` unless you specifically fund AI Studio prepayment credits and switch keys.

---

## 2. How to Call Gemini in Code

1. **CrewAI Agents:**

   ```python
   from app.config import settings

   llm_med = settings.get_crewai_llm(thinking_level="medium", temperature=0.1)
   llm_high = settings.get_crewai_llm(thinking_level="high", temperature=0.1)
   ```

   - Instantiates CrewAI's native `GeminiCompletion` (`google-genai` SDK), **not** LiteLLM.
   - Verify anytime with: `pytest tests/test_llm_provider_toggle.py -v`.

2. **Direct Multimodal / Structured Calls (e.g., Leaf / SHC Classification):**

   ```python
   from app.config import settings

   client = settings.get_genai_client()
   resp = client.models.generate_content(
       model=settings.GEMINI_MODEL,
       contents=parts,
       config=types.GenerateContentConfig(...),
   )
   ```

---

## 3. CrewAI Agent & Latency Rules

- **Keep `allow_delegation=False`** on all sequential agents (`market_agent.py`, `logistics_agent.py`, `strategist_agent.py`) to prevent delegation loops and runaway token usage.
- **Match `thinking_level` to task weight:**
  - Use `thinking_level="medium"` for tool-gathering agents (`market_agent`, `logistics_agent`).
  - Reserve `thinking_level="high"` only for deep multi-channel synthesis (`strategist_agent`), which takes longer (~107s P50 in full 3-agent `benchmark_gate4.py` runs).
  - For conversational / real-time endpoints (`POST /advisor/turn`), use deterministic Python calculations + lightweight single-turn calls (`< 4s` target), reserving the 3-agent CrewAI pipeline for async/heavy market simulation.
- **Stateless Memory Rule:** Never persist raw Gemini chat history or thought signatures across turns. Store only structured slots in `advisor_sessions/{session_id}`.
- **Zero-Bid Guard:** Skip CrewAI completely (`0` tokens) when `0` eligible buyer bids exist.

---

## 4. Zero-Hallucination & Safety Invariants

1. **No LLM Math:** LLMs must **never** compute rupee totals, net realization, water depletion, pump hours, NPK doses, or break-even prices. All math lives in deterministic Python (`app/formulas.py`, `app/agronomy/*`, `app/units.py`) using `Decimal`.
2. **No Invented Pesticides or Dosages:** Leaf diagnosis (`app/tools/disease_tool.py`) classifies `crop_id`, `disease_label`, `confidence`, and `severity` only; treatments come strictly from `data/treatment_library.json` (with `< 0.70` confidence abstention + rain spray blocks + KVK escalation).
3. **Tokenized Grounding (Gate 7):** Python owns core action sentences and numeric tokens; any ungrounded digits or contradictory action verbs trigger deterministic fallback templates.

---

## 5. Quick Pre-Flight Smoke Check

Run inside `apps/crewai-engine` before starting agent work:

```powershell
# 1. Verify native Gemini SDK provider tests
.\.venv\Scripts\python.exe -m pytest tests/test_llm_provider_toggle.py -v

# 2. Verify live Vertex AI Gemini call through app.config.settings
.\.venv\Scripts\python.exe -c "from app.config import settings; c = settings.get_genai_client(); print(c.models.generate_content(model=settings.GEMINI_MODEL, contents='Reply OK').text)"
```

When FastAPI is running (`uvicorn app.main:app --host 127.0.0.1 --port 8000`), `GET /health` must report:

- `"llm_provider": "vertex_ai"`
- `"region": "global"`
- `"model": "gemini-3.5-flash-lite"`
