# BATON — submission pack (draft for review; nothing submitted yet)

Prepared 2027-01-02 KST. All text below is English and ready to paste, but **do not submit until the user approves** (submission is a hard-to-undo step). Demo video is not recorded yet; script below.

---

## 1. Form fields

**Team name:** `BATON` (solo — Jeonghyeon Park / parkjh99)

**One-line pitch (≤150 chars):**
`A voice-first shift-handover ritual: Gemini interviews the outgoing technician, briefs the next shift by ear, and checks they understood.`

**Live working app URL:**
`https://3qzwqh5hxd3qzaf4qc65zs4a5m0ylutz.lambda-url.ap-southeast-2.on.aws/`

**Public GitHub repository:**
`https://github.com/absz991013-blip/baton`

**Focus area:** The future of work

**Demo video link:** *(to record — script in §3)*

**Which Gemini models and Google tools did you use?** Gemini model · Gemini API · Google AI Studio · Other tool or framework (FastAPI, AWS Lambda, vanilla JS)

---

## 2. Project description (problem solved, who it helps, how it works)

Every shift change in a factory is a ten-minute handover. Gloves are on, the line is noisy, and the outgoing technician is tired. The next shift inherits a stream of spoken words and tries to work out what to check first. Important details ("Press 3 is still leaking — I only put a drip tray under it") get lost, and the same fault survives shift after shift. Small and mid-size plants rarely have a CMMS or MES to catch it.

I maintained 108 machines on a plant floor and helped cut the breakdown rate from 30% to 6%. It did not start with robots or a dashboard — it started with the handover ritual. BATON turns that ritual into a voice-first web app that works on any phone with no login.

Who it helps: three-shift production technicians, maintenance leads, and plant managers in small and mid-size manufacturing who need the next shift to know the few things that matter — and to prove they understood them.

How it works (one screen, five steps):
1. **Pass** — the outgoing technician presses one big button and speaks for 30–90 seconds (or taps a recorded shift).
2. **Structure + Interview** — Gemini transcribes the exact words, turns them into baton cards (equipment, station, symptom, status, severity, kind, action taken, a verbatim quote, confidence, and what was not said). A deterministic server guard discards any card whose quote is not literally in the transcript. Gemini then asks up to three questions the next shift would ask; only answers with a verbatim evidence span may update a card.
3. **Receive** — the incoming shift hears a 20–30 second spoken briefing of what to check first, and can tap any line to see (and hear) the technician's original words.
4. **Read-back quiz** — a ten-second scenario question ("Line start is in 10 minutes. What do you check first?"), graded live by Gemini Decision 2. A wrong answer brings back the evidence card; a right answer signs the baton.
5. **Recurrence radar** — every card is embedded and compared with earlier shifts: "4th shift in a row — Press 3: hydraulic oil leak has survived 3 handovers."

Guarantees: off-topic chatter or pure noise produces zero cards; contradictions are flagged "Needs confirmation"; nothing is marked closed without the technician's own clear words. All data is synthetic — no real plant recordings or personal data.

---

## 3. How we used the Gemini API and Google tools (150–300 words)

> Word count is checked below; edit and re-count if changed.

BATON calls the Gemini API at runtime from a server-side Python backend (FastAPI), using the official google-genai SDK. The browser never sees an API key.

Every live handover runs five Gemini models in sequence. gemini-transcribe-1 converts the technician's recording into verbatim text in English, Korean or a mix of both. gemini-3.5-flash-lite uses JSON-schema structured output to build the baton cards, write the next shift's interview questions, merge grounded answers into the cards, draft the 20–30 second briefing and generate the read-back quiz. gemini-3.8-flash-tts speaks the briefing aloud with the Kore voice. gemini-decision-2 (Decisions API, structured choice) grades the technician's quiz answer live and returns a confidence; a deterministic answer key cross-checks it. gemini-embedding-2 embeds each card and compares it with three earlier shifts to detect a recurring fault.

The Gemini output is never trusted blindly. A deterministic guard keeps a card only when its quote is a verbatim span of the transcript, enforces fixed status/severity/kind vocabularies, flags contradictions, and requires a clear closure cue before an item can be marked closed. Off-topic recordings yield zero cards. If a model is busy, the ritual still completes through fallback models and deterministic brief, quiz and grading paths.

Google AI Studio issued the free-tier API key used for development and judging. No starter template, no paid Google Cloud resources and no third-party APIs are used. Open-source: FastAPI, Uvicorn, Pydantic, python-multipart, google-genai; benchmark tooling: edge-tts and Playwright. An AI coding assistant (Anthropic Claude via Pickle) helped write code, tests and docs; this is disclosed in the README. All recordings, people and machines in samples and the 23-case BatonBench are synthetic.

---

## 4. Demo video script (target 100–116 seconds, English voice + burned-in subtitles, no face)

| Time | Visual | Voice-over |
|---|---|---|
| 0:00–0:12 | Title card "BATON — the 10-minute baton", then home screen with the big PASS THE BATON button | "Three-shift plants hand over in ten minutes. I cut 108 machines' breakdown rate from 30 percent to 6 percent. It started with the handover itself." |
| 0:12–0:22 | Home → tap "Try a recorded shift" (Clean English) | "BATON is a voice-first handover ritual. One tap replays a real Gemini run — no microphone, no login." |
| 0:22–0:42 | Step 2 cards: Press 3 leak card + Conveyor 2 card, quote block, transcript toggle; tap "Show what the night shift learned" | "Gemini transcribes the technician's exact words, then builds baton cards. Every card keeps a verbatim quote. If the quote is not in the transcript, the server throws the card away." |
| 0:42–0:55 | Interview question + answer applied; "4th shift in a row" badge visible on Press 3 | "Gemini asks the questions the next shift would ask. It also notices Press 3 has leaked for four shifts in a row." |
| 0:55–1:10 | Step 3 Receive: play the spoken briefing (CC captions show the sentences), tap a line → original words panel | "The next shift hears a 25-second briefing, and can tap any line to see the technician's own words — not a summary." |
| 1:10–1:28 | Step 4 quiz: answer wrong → red option + evidence quote → Try again → correct → Sign the baton | "A ten-second scenario quiz checks understanding. Gemini Decision 2 grades it live; a wrong answer brings back the evidence card." |
| 1:28–1:40 | Off-topic recording → "No handover content" with zero cards | "And when there is nothing to hand over, BATON invents nothing." |
| 1:40–1:55 | Signed screen → GitHub README with BatonBench table → live URL | "23 synthetic shifts: 92.7 percent field accuracy, 100 percent quote grounding, zero hallucinated cards kept. Live app, MIT source and the benchmark are linked below." |

Recording checklist: 1080p, full-screen browser, hidden dock, quiet room, English voice-over (TTS or own voice), burn English subtitles, show working app before 0:20, keep ≤ 120 s.

---

## 5. Pre-submit 8-point checklist (status as of 2027-01-02)

| # | Item | Status |
|---|---|---|
| 1 | Public live app URL, no login/paywall, works incognito | ✅ `https://3qzwqh5hxd3qzaf4qc65zs4a5m0ylutz.lambda-url.ap-southeast-2.on.aws/` — verified via headless browser; incognito/other-network check still to repeat before submit |
| 2 | Public GitHub repo + README, MIT, built-from-scratch statement, disclosures | ✅ `https://github.com/absz991013-blip/baton` |
| 3 | Demo video 60–120 s, English or English subtitles, working app shown within 20 s | ⏳ not recorded yet (script above) |
| 4 | Runtime Gemini API calls on current models via official SDK | ✅ 5 models called live at runtime (`gemini-transcribe-1`, `gemini-3.5-flash-lite`, `gemini-3.8-flash-tts`, `gemini-decision-2`, `gemini-embedding-2`), verified in production |
| 5 | No hardcoded keys in repo or client bundle | ✅ scanned; key is only a server env var / Lambda env var (vault-filled) |
| 6 | Live app and video stay online through judging (to Jan 15 / Jan 18) | ⏳ keep Lambda & URL untouched; video after upload |
| 7 | Write-up 150–300 words discloses Gemini integration + open-source + AI assistant; no starter template | ✅ drafted above (word count verified in repo build script) |
| 8 | Team/eligibility accurate; Official Rules checkbox | ⏳ user confirms at final submit |

**Optional X post (not posted; needs user approval):**
`My entry for Build the future with the Gemini API — BATON: a voice-first shift-handover ritual where Gemini interviews the outgoing technician, briefs the next shift by ear, and checks they understood. <live URL> <repo URL>`

---

## 6. Remaining steps after this draft

1. Record/edit the demo video (≤120 s, 1080p, English narration + subtitles) and upload (unlisted or public with signed-out playback test) — **user approval needed**.
2. Incognito test of the live URL + repo links on a second network/device.
3. Paste form fields, run the 8-point checklist once more, then **user approves final Submit**.
4. Keep the Lambda function and recorded-shift assets online until judging ends (Jan 15, fallback Jan 18, 2027).
