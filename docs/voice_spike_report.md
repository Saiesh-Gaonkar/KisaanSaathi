# Pre-Phase-3 Voice Spike Report — Kannada, Hindi & Marathi Audio Architecture

**Script:** [voice_spike_benchmark.py](file:///d:/Hackathon/KisaanSaathi1/apps/crewai-engine/scripts/voice_spike_benchmark.py)  
**Target Languages:** Kannada (`kn-IN`), Hindi (`hi-IN`), Marathi (`mr-IN`) — 5 agri queries each (terms: *"tomato"*, *"Hubballi"*, *"quintal"*, *"drip"*).

---

## 1. Environment Pre-Flight Audit Status

> [!IMPORTANT]
> **Pending Live GCP Execution Prerequisites:** During Phase 5 pre-flight checks on this workstation, the live benchmark calls could not execute against GCP APIs yet because:
> 1. `GEMINI_API_KEY` currently returns `403 PERMISSION_DENIED (generativelanguage.googleapis.com ACCESS_DENIED)` until **Generative Language API** is enabled in GCP project `kisaansaathi-28cec`.
> 2. `google-cloud-speech` and `google-cloud-texttospeech` Python packages (and corresponding GCP Speech-to-Text / Text-to-Speech API enablement) remain to be installed and enabled when running the live benchmark.

---

## 2. Candidate Architecture Comparison

| Metric / Dimension | Path A: Cloud STT v2 (`Chirp 3`) → Gemini Text | Path B: Native `gemini-3.5-flash-lite` Audio Input |
| :--- | :--- | :--- |
| **Native Audio Support** | Separate STT hop before LLM | Single-hop `.ogg` / `.wav` native audio understanding |
| **Target Token Pricing** | Paid per audio second + LLM text tokens | `$0.30 / 1M` input tokens (Vertex Global) / Free Tier dev |
| **Agri Code-Mixing** | `Chirp 3` `kn-IN` / `hi-IN` / `mr-IN` handles code-switching; requires extra hop | Single multimodal prompt handles Kannada/Hindi/Marathi + English agri nouns directly |
| **Synthesis (Output)** | Cloud TTS (`kn-IN-Chirp3-HD-*` / `Wavenet-A`, `hi-IN-Neural2-*`, `mr-IN-Wavenet-A`) | Cloud TTS (`kn-IN-Chirp3-HD-*` / `Wavenet-A`, `hi-IN-Neural2-*`, `mr-IN-Wavenet-A`) |

---

## 3. Recommended Production Decision & Next Action

* **Recommended Primary Path:** **Native `gemini-3.5-flash-lite` audio input** (`single hop` from Telegram `.ogg` / Web AudioRecorder `.wav` into the shared reasoning pipeline) paired with **Cloud Text-to-Speech** (`kn-IN`, `hi-IN`, `mr-IN`) for farmer-language spoken playback, keeping Cloud STT v2 (`Chirp 3`) as a structured transcript fallback if noisy field audio degrades comprehension.
* **Live Re-Run Command (once `generativelanguage.googleapis.com`, `speech.googleapis.com`, and `texttospeech.googleapis.com` are enabled in `kisaansaathi-28cec`):**
  ```powershell
  pip install google-cloud-speech google-cloud-texttospeech
  python scripts/voice_spike_benchmark.py
  python scripts/benchmark_gate4.py
  ```
