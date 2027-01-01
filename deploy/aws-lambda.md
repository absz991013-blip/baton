# Deploying BATON on AWS Lambda (Function URL) — the live deployment

**Live URL:** https://3qzwqh5hxd3qzaf4qc65zs4a5m0ylutz.lambda-url.ap-southeast-2.on.aws/

Deployed 2027-01-02 KST on the existing AWS Free-plan account (region `ap-southeast-2`), **no new account, no card, no paid resources** — Lambda and the Function URL sit inside the AWS Free Tier / free-plan credits.

## What is running

| Item | Value |
|---|---|
| Function | `baton` — `arn:aws:lambda:ap-southeast-2:849855597866:function:baton` |
| Runtime | Python 3.12 · x86_64 · handler `lambda_handler.handler` (Mangum ASGI adapter) |
| Memory / timeout | 512 MB / 60 s |
| Trigger | Function URL (payload v2), auth `NONE` (public, no login), buffered |
| Package | `build/lambda/baton-lambda.zip` (13.6 MB): `app/`, `data/`, `lambda_handler.py` + pinned wheels from `requirements.txt` + `mangum` |
| Configuration | Environment variable `GEMINI_API_KEY` (encrypted at rest by Lambda, server-side only) |
| Ephemeral state | Sessions in memory per container; `/tmp/baton-state/daily.json` for the daily budget counter |
| Static content | Served by the same function (`/`, `/static/*`, `/samples/*`) |

## Stateless design for serverless

A Lambda container can be frozen or replaced between requests, so the browser never depends on the server remembering a session:

- `POST /api/handover` is one call and returns everything step 2 needs (transcript, guarded cards, questions, recurrence). The browser keeps the audio as a local blob URL for playback.
- `POST /api/interview` accepts the transcript, cards, questions and answers directly (a `session_id` is optional).
- `POST /api/brief` accepts the cards and returns the script plus the WAV as a `data:` URL when no server session exists.
- `POST /api/quiz` returns the public quiz and an opaque base64 **ticket** holding the answer key and evidence quote; `POST /api/quiz/grade` reads that ticket (and still grades live with `gemini-decision-2`).
- Recorded shifts (`/api/samples/*`) are fully static/cached.

## How it was deployed (manual console, because no AWS CLI credentials exist in the workspace)

1. Built the package: `bash scripts/build_lambda.sh`.
2. Lambda → Create function → Author from scratch: name `baton`, runtime Python 3.12, x86_64, auto-created role, Function URL enabled (auth NONE, buffered).
3. Code → Update from `.zip` → `build/lambda/baton-lambda.zip`.
4. Runtime settings → handler `lambda_handler.handler`.
5. Configuration → General → memory 512 MB, timeout 1 min.
6. Configuration → Environment variables → `GEMINI_API_KEY` (value filled from the vault, never printed).
7. Verified `GET /api/health` → `keyConfigured: true`, then a full browser walkthrough (`scripts/live_check.py`) — recorded-shift replay, live handover, briefing audio, wrong/right quiz grading and the signed screen all passed with zero console errors.

## Known limits of this host

- The per-day budget counter (`DAILY_BUDGETS`) lives in `/tmp` per container: it is a best-effort guard across instances, not a global quota. Traffic is low (judging), and the cached recorded shifts keep the expensive calls off the hot path.
- The per-IP / per-session rate limiter is in-memory per container for the same reason.
- Cold start: ~1–4 s for the first request after idle (package import); warm requests are 0.3–0.7 s before the Gemini call.
- Logs go to CloudWatch Logs (`/aws/lambda/baton`) with the default 7-day/never-expire policy of the free plan; no transcript content is logged by the app.
