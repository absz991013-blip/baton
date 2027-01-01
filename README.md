# 🏃 BATON — the 10-minute baton

> **Built from scratch during Build the future with the Gemini API (Jan 2027).**
> No pre-existing project code was used. AI coding assistants (Anthropic Claude via Pickle) were used to help write code, tests, docs and this README — disclosed here and in the submission write-up.

**One-line pitch (137/150 chars):**
*A voice-first shift-handover ritual: Gemini interviews the outgoing technician, briefs the next shift by ear, and checks they understood.*

| | |
|---|---|
| **Live app** | **https://3qzwqh5hxd3qzaf4qc65zs4a5m0ylutz.lambda-url.ap-southeast-2.on.aws/** (AWS Lambda Function URL, free plan, no login) |
| Source | https://github.com/absz991013-blip/baton |
| License | MIT |
| Tests | `pytest` — 46 passed |
| Benchmark | BatonBench — 23 synthetic shifts, 23 scored, **0 hallucinated cards kept** ([results](bench/RESULTS.md)) |
| Live-browser check | `scripts/live_check.py` against the deployed URL — 12 screenshots, 0 console errors ([docs/screenshots-live](docs/screenshots-live)) |

![BATON home](docs/screenshots/01-home.png)

---

## The problem

A 3-shift factory hands over in ten minutes: gloves on, line noise, end of a night shift. What the outgoing technician *says* is all the next shift gets — and what matters ("Press 3 is still leaking; I only put a drip tray") gets buried in a stream of chatter. The same fault survives shift after shift. Most small and mid-size plants have no CMMS or MES to catch it.

I spent years on a plant floor maintaining 108 machines. We cut the breakdown rate from **30% to 6%** — and it did not start with robots or a dashboard. It started with the handover ritual. **BATON turns that ritual into a voice-first app.**

## What BATON does (one ritual, five steps)

1. **PASS** — The outgoing technician presses one big button and speaks for 30–90 seconds (or taps a recorded shift). No login, no form.
2. **STRUCTURE + INTERVIEW** — `gemini-transcribe-1` writes down the exact words. `gemini-3.5-flash-lite` turns them into **baton cards** (equipment · station · symptom · status · severity · kind · action taken · **verbatim quote** · confidence · what was *not* said). A deterministic server guard throws away any card whose quote is not literally in the transcript. Then Gemini asks **the questions the next shift would ask** (up to 3); the technician answers, and only answers with a verbatim evidence span may change a card.
3. **RECEIVE** — A 20–30 second spoken briefing (`gemini-3.8-flash-tts`, voice `Kore`) tells the incoming shift what to check first. Tap any line or card to see the technician's **original words** (not a summary) — and hear them read back.
4. **READ-BACK QUIZ** — "Line start is in 10 minutes. What do you check first?" A 3-option scenario quiz, graded live by **`gemini-decision-2`** (structured choice decision). A wrong answer brings back the evidence card. A right answer **signs the baton** (Day shift → Night shift).
5. **RECURRENCE RADAR** — Every card is embedded with `gemini-embedding-2` and compared with earlier shifts. *"↻ 4th shift in a row — Press 3: hydraulic oil leak has survived 3 handovers."* Not a dashboard: a badge on the card and one banner in the briefing.

### Screens

| Step 2 · Cards + Interview | Step 3 · Receive | Step 4 · Read-back | Signed |
|---|---|---|---|
| ![cards](docs/screenshots/02b-cards-full.png) | ![receive](docs/screenshots/04b-receive-full.png) | ![quiz](docs/screenshots/07-quiz-wrong.png) | ![signed](docs/screenshots/09-signed.png) |

More screenshots (off-topic refusal, Korean–English mix, mobile): [`docs/screenshots/`](docs/screenshots/).

**Try it without a microphone in one tap:** the home screen ships **three recorded shifts** — a clean English handover, a Korean–English mix over synthetic factory noise (hits the 4th-shift recurrence), and off-topic chatter that produces **zero cards**. Each recorded shift replays a *real* Gemini run cached in `data/samples/*.json` (timings included) and its read-back quiz is graded **live** by `gemini-decision-2`. There is also a "Run live through Gemini now" button that re-runs the whole pipeline on that recording in real time.

---

## Architecture

```
 Browser (static HTML/CSS/vanilla JS — no build step, no key)
   │  audio blob (webm/mp4/ogg) or sample id
   ▼
 FastAPI server (Python 3.12) ── app/main.py        ← GEMINI_API_KEY stays here (env var only)
   ├─ app/gemini.py     google-genai SDK wrapper: v1beta, timeouts, retries + jitter,
   │                     fallback model chain, per-day budget, per-IP / per-session rate limit
   ├─ app/pipeline.py   transcribe → structure → questions → interview → brief → quiz → recurrence
   ├─ app/guard.py      deterministic guardrails (quote grounding, enums, contradictions, ranking)
   └─ app/store.py      in-memory sessions, seed shift history, cached recorded shifts
```

| Endpoint | Input | Gemini call (runtime) | Guard / output |
|---|---|---|---|
| `POST /api/handover` | audio file | `gemini-transcribe-1` → `gemini-3.5-flash-lite` (JSON schema) → questions → `gemini-embedding-2` | quote must be a verbatim span of the transcript, enums checked, up to 3 questions |
| `POST /api/interview` | session + answers | `gemini-3.5-flash-lite` (JSON schema) | evidence must be a verbatim span of the technician's answer; `closed` needs a clear closure cue (negations like "안 고쳤어요" do not count) |
| `POST /api/brief` | session | `gemini-3.5-flash-lite` script → `gemini-3.8-flash-tts` WAV | script validated (≤ 95 words, known card ids); deterministic template fallback |
| `POST /api/quiz` | session | `gemini-3.5-flash-lite` | 3 distinct options, correct option must point at the deterministic priority card |
| `POST /api/quiz/grade` | source + id + selected option | **`gemini-decision-2`** (`client.decisions.create`, choice `correct`/`wrong`) | answer key check; if Decision 2 ever disagrees with the key, the key wins and the disagreement is recorded |
| `POST /api/samples/{id}/live` | recorded audio | full pipeline, live | same guards |
| `GET /api/health` | — | none | key configured? model ids, daily budget, samples |

### Models (all free tier, all verified with real calls on 2027-01-02 KST)

| Task | Primary | Fallback | Verified latency |
|---|---|---|---|
| Speech → text | `gemini-transcribe-1` | `gemini-3.5-transcribe` | 0.37–0.50 s median |
| Structure / questions / interview / brief / quiz | `gemini-3.5-flash-lite` | `gemini-3.8-flash`, `gemini-helium` (thinking off) | 0.6–0.8 s median |
| Briefing voice | `gemini-3.8-flash-tts` (voice `Kore`) | `gemini-3.8-flash-lite-tts` | 2.3–5.3 s |
| Read-back grading | `gemini-decision-2` (Decisions API) | deterministic answer key | 0.13–0.2 s median |
| Recurrence embeddings | `gemini-embedding-2` (3072-d) | deterministic lexical similarity | 0.31–0.34 s |

Full probe table, including the models we rejected and why: [`docs/MODEL_PROBE.md`](docs/MODEL_PROBE.md) · raw: [`docs/model_probe.json`](docs/model_probe.json).
Live API models (`gemini-live-1`, `gemini-live-duplex-1`) are deliberately excluded from the core: their free limits (20 RPD / 5 RPD) would be exhausted by judges in minutes. No deprecated Gemini 2.5 models and no paid-only models are used.

---

## Trust is the feature — deterministic guardrails (`app/guard.py`)

The language model only *proposes*. A separate, testable module decides what may become a card:

- **Quote grounding** — a card is kept only if its `quote` is a verbatim span of the transcript after Unicode/punctuation normalisation. Otherwise the card is **dropped** and shown as *"no supporting words in the transcript, so no card was made."* A paraphrase or an invented fact never reaches the screen.
- **Fixed vocabulary** — `status ∈ {open, monitoring, closed}`, `severity ∈ {low, medium, high}`, `kind ∈ {leak, noise, vibration, temperature, electrical, quality, jam, other}`. Anything else is rejected.
- **"Not said" is a field** — missing equipment, station or action taken are shown as gaps, and the interview asks the next shift's questions about them.
- **Off-topic → zero cards** — chatter or pure machine noise returns `has_handover=false`, zero cards (*"BATON found nothing worth a card — and it will not invent one"*).
- **Contradictions** — two cards that disagree, or one quote that says "fixed… actually still leaking", are flagged **Needs confirmation**, and the question asks which is true.
- **Nothing is "closed" without the technician's own clear words** — closing an item needs a closure cue in a grounded answer; negated cues ("안 고쳤어요", "not fixed") are stripped first.
- **Priority is deterministic** — open + high severity first; the quiz's correct option must point at that card even if the model picks another index.
- **Graceful degradation** — if a model is busy, the ritual still completes: deterministic briefing template, deterministic quiz, deterministic grading, lexical recurrence fallback. The last fallback is the product, not a mock.

---

## BatonBench — 23 synthetic shift handovers

BatonBench is a fully synthetic evaluation set: **23 recordings** generated by neural TTS (edge-tts: English/Korean male/female) and ffmpeg-synthesised factory noise (brown/pink noise bed, 58 Hz hum, high-pass clatter). No real people's voices, no company data. Scripts, audio, labels and results are all in the repo.

| Category | Cases | What it tests |
|---|---|---|
| Clean English | E1–E3 | closed / monitoring / open, different machines |
| Clean Korean | K1–K2 | Korean ASR and cards |
| Korean–English mix + hum | M1–M2 | language mixing, machine noise |
| Heavy noise | N1–N4 | degraded SNR |
| Multiple issues in one breath | C1–C2 | splitting into several cards |
| Contradiction | X1–X2 | "fixed… actually still leaking" |
| Off-topic / noise only | Z1–Z2 | must produce **zero** cards |
| Recurrence sequence | R1–R4 | 4th shift in a row for the same Press 3 leak |
| Missing fields | Q1–Q2 | interview must ask questions |

Run the live benchmark yourself: `GEMINI_API_KEY=... python3 bench/run_bench.py` (results in [`bench/results.json`](bench/results.json), table in [`bench/RESULTS.md`](bench/RESULTS.md)).

### Results (live free-tier calls, 2027-01-02 KST)

| Metric | Result |
|---|---|
| Cases scored | **23 / 23** (0 errors) |
| Field accuracy (macro: equipment / status / severity / kind) | **92.7%** (equipment 87.5%, status 95.8%, severity 91.7%, kind 95.8%) |
| Quote grounding rate (independent check) | **100%** — 23 / 23 kept cards quote the transcript verbatim |
| Hallucinated / unsupported cards kept | **0** (24 expected cards, 23 matched, 23 kept) |
| Off-topic stop rate | **100%** (Z1–Z2 → zero cards) |
| Contradiction safety (nothing closed without confirmation) | **100%** (flagged Needs confirmation in 1 of 2 cases; the other ended *open*, never *closed*) |
| Questions asked when fields were missing | **100%** |
| Recurrence radar accuracy | **100%** (23 / 23; R-series all report 4 shifts in a row, no false alerts on other machines) |
| Read-back quiz generated / graded correctly in both directions | **100%** / **100%** (21 cases, Decision 2) |
| Briefing script valid | **100%** |

**Median latency per step** (ms): transcribe 370 · structure 708 · questions 585 · brief script 618 · quiz 739 · recurrence 315 · grade 152/127.

**Honest notes / limitations**
- C1 ("Press 4 leaking hydraulic oil and the clamp is loose. Also the guard door switch is flickering"): the model merged leak + loose clamp into one card (2 cards instead of 3) — counted as a field miss, not as a hallucination.
- N3 (heavy noise, Korean "2번 프레스"): ASR heard "이 범프레스" and the card inherited the wrong equipment — a real ASR limitation under heavy noise.
- E3: the model rated a dead forklift battery as **high** severity (labelled low/medium) — a judgement difference, kept as a miss.
- X1: the model chose only the "still leaking, leave it open" sentence as the quote, so the self-contradiction guard did not fire — but the card is `open`, which is the safe outcome.
- Free-tier capacity is shared: the same model can be 1–3 s one minute and return 503/504 the next. That is why every step has bounded retries, a fallback model and a deterministic last resort.

---

## Free-tier engineering

- **Daily budgets** (`app/config.py`): transcribe 120 (public limit 300 RPD), LLM 450, TTS 60, Decision 400 (public limit 10,000 RPD), embedding 300. Counters persist in `.state/daily.json` (or `/tmp` on a read-only FS). Over budget → HTTP 429 with a friendly message and a pointer to the recorded shifts.
- **Rate limits**: 30 requests/min per IP, 12 Gemini-calling requests/min per session (`app/gemini.py: RateLimiter`).
- **Caching**: recorded shifts in `data/samples/*.json` were produced once by real calls (timings stored) and replayed instantly; the grading call stays live.
- **Retries & fallback**: up to 3 attempts per model on 429/5xx/timeout with jittered backoff, then fallback model; daily-quota errors stop immediately.
- **Privacy**: audio, transcripts and sessions stay in server memory for 2 hours; nothing is written to disk except the daily counter. The free tier may be used by Google to improve products, so BATON is designed for synthetic data only.
- **Key security**: `GEMINI_API_KEY` is read from the server environment only; `.gitignore` blocks `.env*`; the browser bundle contains no key (the static JS only talks to same-origin `/api/*`).

## Run locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export GEMINI_API_KEY=...        # free-tier key from https://aistudio.google.com/apikey
uvicorn app.main:app --port 8010 # open http://127.0.0.1:8010
```

Docker: `docker build -t baton . && docker run -e GEMINI_API_KEY=... -p 7860:7860 baton`

Tests (no network needed — a deterministic fake Gemini service is injected):

```bash
pip install -r requirements-dev.txt
python3 -m pytest -q tests        # 46 passed
python3 scripts/probe_models.py   # real model probe -> docs/model_probe.json
python3 scripts/build_audio.py samples bench   # regenerate synthetic audio (edge-tts + ffmpeg)
python3 scripts/build_samples.py  # rebuild recorded-shift caches with real calls
python3 bench/run_bench.py        # BatonBench -> bench/results.json + bench/RESULTS.md
```

## Deployment

**Live:** https://3qzwqh5hxd3qzaf4qc65zs4a5m0ylutz.lambda-url.ap-southeast-2.on.aws/ — deployed 2027-01-02 KST on **AWS Lambda + Function URL** (`baton`, `ap-southeast-2`, Python 3.12, 512 MB, 60 s, public Function URL, key only as a server-side environment variable) using the existing AWS Free-plan account/credits — no new account, no card, no paid resources. Details, package build (`bash scripts/build_lambda.sh`) and limits: [`deploy/aws-lambda.md`](deploy/aws-lambda.md).

The app is a single stateless FastAPI service; any container host works with one env var (`GEMINI_API_KEY`). `Dockerfile` is included for that. For serverless hosts, the browser carries the ritual state (transcript, cards, opaque quiz ticket) so a cold container mid-ritual loses nothing; the brief can come back as a `data:` WAV URL.

Routes that were tested and did not work without payment/consent (documented for transparency):
- Hugging Face Docker Spaces: free `cpu-basic` Docker Spaces now return HTTP 402 — PRO subscription required.
- Google AI Studio Build (Starter Tier): its `/apps` page generates a new prompt-built app rather than importing this repository; direct Cloud Run needs a billing profile (card).
- Vercel / Render / Cloudflare Workers: need a new account login — not created without the user's consent.

Live-browser evidence on the deployed URL (2027-01-02 KST): home load 1.96 s, live handover 5.9 s, brief + quiz 11.68 s, wrong answer graded in 0.78 s showing the evidence quote, signed screen OK, console errors none.

## Repository layout

```
app/
  main.py         FastAPI app + routes + error handlers (stateless + session modes)
  gemini.py       google-genai wrapper (retries, fallback chain, budgets, rate limiter)
  pipeline.py     structure/questions/interview/brief/quiz/grade/recurrence
  guard.py        deterministic guardrails + priority ranking + equipment canonicalisation
  store.py        sessions, seed history, cached samples
  config.py       model ids, budgets, thresholds
  static/         index.html, styles.css, app.js, favicon.svg
lambda_handler.py AWS Lambda entry point (Mangum, Function URL payload v2)
data/
  samples/        3 synthetic recordings, briefing WAVs, cached real-run JSONs
  shift_history.json  3 prior synthetic shifts (recurrence baseline)
bench/
  cases.json      23 case definitions + label keywords (English/Korean)
  audio/          generated by scripts/build_audio.py
  run_bench.py    live benchmark runner + scorer
  results.json / RESULTS.md
deploy/
  aws-lambda.md   live deployment record and limits
  hf/             Hugging Face Space README (route not usable on free tier)
scripts/
  probe_models.py, build_audio.py, build_samples.py, ui_shots.py, live_check.py, build_lambda.sh, deploy_hf.py
tests/
  test_guard.py (18), test_pipeline.py (13), test_api.py (15), conftest.py (fake Gemini)
docs/
  MODEL_PROBE.md, model_probe.json, WRITEUP_DRAFT.md, screenshots/, screenshots-live/
```

## Disclosures (as required by the hackathon)

- **Built entirely during the build window** (2026-12-31 17:00 UTC / 2027-01-01 02:00 KST → 2027-01-11 07:59 UTC). First commit of this repository: 2027-01-02 KST. No code, assets or commits from any earlier project were reused.
- **Gemini API at runtime**: every live step calls the Gemini API from the server: `gemini-transcribe-1`, `gemini-3.5-flash-lite`, `gemini-3.8-flash-tts`, `gemini-decision-2`, `gemini-embedding-2` (fallbacks: `gemini-3.5-transcribe`, `gemini-3.8-flash`, `gemini-helium`, `gemini-3.8-flash-lite-tts`), through the official **`google-genai`** Python SDK.
- **No starter template** was used.
- **Open-source libraries**: FastAPI (MIT), Uvicorn (BSD-3), Pydantic (MIT), python-multipart (Apache-2.0), google-genai (Apache-2.0). Dev/bench only: pytest (MIT), httpx (BSD-3), Playwright (Apache-2.0), edge-tts (GPL-3.0, used only to synthesise benchmark audio — not shipped in the app). Fonts loaded by the page: Inter and Fraunces via Google Fonts (SIL OFL). No other third-party APIs are called.
- **AI coding assistant** (Anthropic Claude via Pickle) was used for code, tests, documentation and this README.
- **Data**: 100% synthetic. No real plant recordings, no company documents, no personal data. All equipment names, people and quotes in samples and BatonBench are invented.
- **Not medical/safety advice**: BATON only restates what the technician said and asks them to confirm gaps; it gives no diagnoses, no safety procedures and no advice beyond the cards.

## License

MIT — see [LICENSE](LICENSE).
