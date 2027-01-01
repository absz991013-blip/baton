"""BATON configuration: model IDs, free-tier budgets and guard thresholds.

Every model ID below was verified with a real free-tier call (see docs/MODEL_PROBE.md).
"""
from __future__ import annotations

import os

APP_NAME = "BATON"
PITCH = (
    "A voice-first shift-handover ritual: Gemini interviews the outgoing technician, "
    "briefs the next shift by ear, and checks they understood."
)

# Primary models (verified on the Gemini API free tier, 2027-01-02 KST).
MODELS = {
    "transcribe": "gemini-transcribe-1",
    "llm": "gemini-3.5-flash-lite",
    "grader": "gemini-decision-2",
    "embedding": "gemini-embedding-2",
    "tts": "gemini-3.8-flash-tts",
}

# Fallbacks used only when a primary call fails (503/504/timeout).
FALLBACKS = {
    "transcribe": ["gemini-3.5-transcribe"],
    "llm": ["gemini-3.8-flash", "gemini-helium"],
    "tts": ["gemini-3.8-flash-lite-tts"],
}

TTS_VOICE = "Kore"  # warm, neutral voice; reads English and Korean fine

MAX_AUDIO_BYTES = 4 * 1024 * 1024  # 4 MB
MAX_RECORD_SECONDS = 90
MAX_TRANSCRIPT_CHARS = 6000

# Free-tier protection. Public RPD we know: Transcribe 1 = 300 RPD, Decision 2 = 10,000 RPD.
# The LLM/TTS limits are unpublished per project, so we keep a conservative app-level budget.
DAILY_BUDGETS = {
    "transcribe": 120,   # of 300 public RPD -> leaves headroom for judging
    "llm": 450,          # structure + questions + interview + brief + quiz
    "tts": 60,
    "decision": 400,
    "embedding": 300,
}

SESSION_RPM = 12   # live Gemini calls per session per minute
IP_RPM = 30        # all API calls per client IP per minute

# Recurrence radar
RECURRENCE_THRESHOLD = 0.80          # cosine similarity on gemini-embedding-2 vectors
RECURRENCE_SYMPTOM_ONLY_THRESHOLD = 0.86  # when equipment is missing on either side

# Up to this many cross-session cards are kept in memory for recurrence comparison.
RECENT_SESSION_CARD_LIMIT = 40


def base_dir() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def data_dir() -> str:
    return os.path.join(base_dir(), "data")


def state_dir() -> str:
    path = os.environ.get("BATON_STATE_DIR") or os.path.join(base_dir(), ".state")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        path = "/tmp/baton-state"
        os.makedirs(path, exist_ok=True)
    return path
