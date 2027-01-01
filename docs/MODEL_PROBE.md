# BATON — free-tier model probe (real calls)

Probed on **2027-01-02 KST** with the free-tier `Default Gemini API Key` (Google AI Studio, `Default Gemini Project`) using the official `google-genai` Python SDK (`v1beta`). Raw output: [`model_probe.json`](./model_probe.json). Reproduce with `python3 scripts/probe_models.py`.

The free tier is shared capacity, so the same model can answer in 1–3 s at one moment and return 503/504 at another. BATON is designed around that: one fast primary per task, a fallback chain, bounded retries with jittered backoff, and deterministic fallbacks for the last step.

| Model | Task in BATON | Probe result (2027-01-02 KST) | Other observations (same day) | Verdict |
|---|---|---|---|---|
| `gemini-3.5-flash-lite` | structure cards, interview questions, interview updates, brief script, quiz generation | **OK · 1.89 s** ("OK") | 0.8–1.9 s across 100+ calls in BatonBench; one 503 seen | **Primary LLM** |
| `gemini-3.8-flash` | LLM fallback (thinkingBudget=0) | 504 DEADLINE after 43.7 s | 2.82 s OK earlier the same day | Fallback only |
| `gemini-helium` | LLM fallback #2 (thinkingBudget=0) | **OK · 2.01 s** | 503 once earlier | Fallback only |
| `gemini-3.5-flash` | not used | OK · 3.13 s (thinkingBudget=0) | 503 once earlier; 14.4 s with default thinking | Not needed |
| `gemini-4-helium` | not used | OK · 15.36 s | 29.3 s in an earlier probe | Too slow for the ritual |
| `gemini-4-hydrogen` | not used | 504 DEADLINE after 44.6 s | 45 s timeout before | Excluded |
| `gemini-transcribe-1` | speech → transcript (verbatim, keeps language) | **OK · 0.50 s** · 348 chars | 0.37–0.81 s in BatonBench; public limit 300 RPD | **Primary ASR** |
| `gemini-3.5-transcribe` | ASR fallback | **OK · 0.58 s** · 348 chars | same output | Fallback |
| `gemini-3.8-flash-tts` | 20–30 s briefing voice (`Kore`) | **OK · 2.85 s** · `audio/wav` 226 KB | 4.0–5.3 s for full briefings | **Primary TTS** |
| `gemini-3.8-flash-lite-tts` | TTS fallback | **OK · 2.26 s** · `audio/wav` 247 KB | — | Fallback |
| `gemini-embedding-2` | recurrence radar embeddings | **OK · 0.34 s** · 3072 dims, batch of 2 | EN↔KO same-issue cosine **0.876** | **Primary embeddings** |
| `gemini-decision-2` | read-back quiz grading (structured `decisions.create`) | **OK · 0.77 s** · `choice="wrong"`, confidence 0.981 | 0.13–1.5 s; public limit 200 RPM / 10,000 RPD | **Primary grader** |

Notes
- `gemini-decision-2` is **not** called through `generateContent` (the API returns 404 `not supported for generateContent`); it is called through the SDK's `client.decisions.create(...)` (`POST /v1beta/decisions`) with one `choice` question (`correct` / `wrong`) and a rubric. This was verified with a real call.
- `gemini-embedding-2` accepts a batch only when each input is a `Content` object (a plain list of strings returned a single embedding in our test).
- All models are current (no Gemini 2.5, no Gemini 4 Argon). Live API models (`gemini-live-1`, `gemini-live-duplex-1`) are deliberately not used in the core: their free limits (20 RPD / 5 RPD) would be burned by judges in minutes.
- Free-tier data may be used by Google to improve products, so BATON sends only synthetic recordings — never real plant or personal data.
