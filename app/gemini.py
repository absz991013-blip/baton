"""Thin, defensive wrapper around the official Google GenAI SDK (google-genai).

Everything the app asks of Gemini goes through this single module so that:
  * the API key stays server-side (read once from the environment),
  * every call has a timeout, bounded retries with jittered backoff and a fallback model,
  * a per-day app budget protects the free-tier quota during judging,
  * callers receive a uniform {data, model, latency_ms} or a typed error.
"""
from __future__ import annotations

import json
import logging
import os
import random
import threading
import time
from typing import Any, Callable, Optional

from google import genai
from google.genai import types

from . import config
from . import schemas

log = logging.getLogger("baton.gemini")


class QuotaError(Exception):
    """The app-level daily budget or the upstream daily quota is exhausted."""


class ModelUnavailable(Exception):
    """Every model in the chain failed for this request."""

    def __init__(self, message: str, detail: str = ""):
        super().__init__(message)
        self.detail = detail


def _err_text(exc: Exception) -> str:
    msg = str(exc)
    code = getattr(exc, "code", None)
    status = getattr(exc, "status", None)
    bits = [type(exc).__name__]
    if code:
        bits.append(str(code))
    if status:
        bits.append(str(status))
    text = " ".join(bits) + ": " + msg
    return text[:500]


def _is_daily_quota(text: str) -> bool:
    t = text.lower()
    return "perday" in t.replace("_", "") or "per day" in t or "daily" in t


def _is_transient(text: str) -> bool:
    t = text.lower()
    return any(k in t for k in ("429", "resource_exhausted", "500", "503", "504", "unavailable",
                                "deadline", "timeout", "timed out", "high demand", "overloaded"))


class DailyBudget:
    """A tiny persistent per-day call counter keyed by bucket name."""

    def __init__(self, state_dir: Optional[str] = None):
        self.state_dir = state_dir or config.state_dir()
        self.path = os.path.join(self.state_dir, "daily.json")
        self._lock = threading.Lock()
        self._data = self._load()

    def _today(self) -> str:
        return time.strftime("%Y-%m-%d")

    def _load(self) -> dict:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and self._today() in data:
                return data
        except (OSError, ValueError):
            pass
        return {self._today(): {}}

    def _save(self) -> None:
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._data, f)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def snapshot(self) -> dict:
        with self._lock:
            used = dict(self._data.get(self._today(), {}))
        return {
            bucket: {"used": used.get(bucket, 0), "limit": limit}
            for bucket, limit in config.DAILY_BUDGETS.items()
        }

    def bump(self, bucket: str, n: int = 1) -> None:
        with self._lock:
            day = self._today()
            if day not in self._data:
                self._data = {day: {}}
            self._data[day][bucket] = self._data[day].get(bucket, 0) + n
            self._save()

    def check(self, bucket: str) -> None:
        limit = config.DAILY_BUDGETS.get(bucket)
        if limit is None:
            return
        with self._lock:
            used = self._data.get(self._today(), {}).get(bucket, 0)
        if used >= limit:
            raise QuotaError(f"Daily free-tier budget for '{bucket}' is used up ({used}/{limit}).")


class GeminiService:
    """All Gemini calls used at runtime by BATON."""

    def __init__(self, api_key: Optional[str] = None, state_dir: Optional[str] = None, client: Any = None):
        self._api_key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")
        self._client = client
        self._clients: dict[int, Any] = {}
        self.budget = DailyBudget(state_dir)
        self._lock = threading.Lock()

    # ---------- plumbing ----------

    @property
    def configured(self) -> bool:
        return bool(self._api_key) or self._client is not None

    def _get_client(self, timeout_s: int):
        if self._client is not None:
            return self._client
        with self._lock:
            if timeout_s not in self._clients:
                self._clients[timeout_s] = genai.Client(
                    api_key=self._api_key,
                    http_options=types.HttpOptions(api_version="v1beta", timeout=timeout_s * 1000),
                )
            return self._clients[timeout_s]

    def _run(
        self,
        bucket: str,
        models: list[str],
        call: Callable[[str], Any],
        timeout_s: int = 30,
        attempts_per_model: int = 2,
    ) -> tuple[Any, str, int]:
        """Run `call(model)` over a model chain with retries and budget protection."""
        if not self.configured:
            raise ModelUnavailable("Gemini API key is not configured on the server.")
        self.budget.check(bucket)
        last: Optional[Exception] = None
        last_text = ""
        for model in models:
            for attempt in range(attempts_per_model):
                t0 = time.time()
                try:
                    result = call(model)
                    self.budget.bump(bucket)
                    return result, model, int((time.time() - t0) * 1000)
                except Exception as exc:  # noqa: BLE001 - SDK raises several error classes
                    text = _err_text(exc)
                    last, last_text = exc, text
                    log.warning("gemini call failed bucket=%s model=%s attempt=%d: %s", bucket, model, attempt + 1, text[:180])
                    if _is_daily_quota(text):
                        raise QuotaError("Gemini free-tier daily quota reached for this model.") from exc
                    if not _is_transient(text):
                        break  # try next model only if the error is not a hard client error
                    if attempt + 1 < attempts_per_model:
                        time.sleep(1.0 * (attempt + 1) + random.uniform(0, 0.5))
                # small cooling gap before trying the fallback model
            if last is not None and _is_transient(last_text) is False:
                break
        raise ModelUnavailable("Gemini is busy right now. Please try again in a moment.", last_text)

    # ---------- model helpers ----------

    def _json_call(
        self,
        bucket: str,
        system: str,
        user: str,
        schema: Any,
        temperature: float = 0.2,
        timeout_s: int = 28,
    ) -> tuple[dict, str, int]:
        models = [config.MODELS["llm"]] + config.FALLBACKS["llm"]

        def call(model: str):
            client = self._get_client(timeout_s)
            kwargs: dict[str, Any] = dict(
                system_instruction=system,
                response_mime_type="application/json",
                response_schema=schema,
                temperature=temperature,
            )
            if model != config.MODELS["llm"]:
                kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
            resp = client.models.generate_content(
                model=model,
                contents=[types.Content(role="user", parts=[types.Part.from_text(text=user)])],
                config=types.GenerateContentConfig(**kwargs),
            )
            text = resp.text or ""
            return json.loads(text)

        return self._run(bucket, models, call, timeout_s=timeout_s, attempts_per_model=3)

    # ---------- public API ----------

    def transcribe(self, audio: bytes, mime_type: str) -> tuple[str, str, int]:
        def call(model: str):
            client = self._get_client(45)
            part = types.Part.from_bytes(data=audio, mime_type=mime_type)
            prompt = (
                "Transcribe this shift-handover recording verbatim. Keep the speaker's original words and "
                "language (English, Korean or a mix of both). Do not translate, summarize, correct or add "
                "anything. If there is only noise or no speech, return an empty string."
            )
            resp = client.models.generate_content(
                model=model,
                contents=[types.Content(role="user", parts=[part, types.Part.from_text(text=prompt)])],
                config=types.GenerateContentConfig(temperature=0.0),
            )
            text = (resp.text or "").strip()
            # Some responses prefix a label; strip it conservatively.
            for prefix in ("Transcript:", "Transcription:", "전사:", "받아쓰기:"):
                if text.startswith(prefix):
                    text = text[len(prefix):].strip()
            return text[: config.MAX_TRANSCRIPT_CHARS]

        models = [config.MODELS["transcribe"]] + config.FALLBACKS.get("transcribe", [])
        text, model, ms = self._run("transcribe", models, call, timeout_s=45, attempts_per_model=1)
        return text, model, ms

    def structure(self, transcript: str) -> tuple[dict, str, int]:
        system = (
            "You are BATON, a shift-handover structurer for factory technicians. You convert a spoken shift "
            "handover into 'baton cards' that the next shift can trust.\n"
            "Hard rules:\n"
            "1. Every card is about a machine, station, line or task the speaker explicitly mentions.\n"
            "2. 'quote' MUST be copied word-for-word from the transcript: one contiguous span of the "
            "speaker's own words, with no ellipsis, no paraphrase and no added words. Keep the speaker's "
            "original language (English, Korean or mixed).\n"
            "3. Never invent equipment, numbers or facts. If the speaker did not say it, use null.\n"
            "4. status: 'closed' ONLY if the speaker says it is fixed, done, resolved, back to normal or "
            "closed. 'monitoring' if they are watching it. Otherwise 'open'.\n"
            "5. severity: 'high' for leaks, safety risk, stops, smoke, lockout or line stop; 'medium' for "
            "problems that affect quality or need action this shift; 'low' for minor notes.\n"
            "6. kind: one of leak, noise, vibration, temperature, electrical, quality, jam, other.\n"
            "7. If the recording has no handover content (chatter, noise, unrelated talk, a sound test), "
            "return has_handover=false and an empty cards list.\n"
            "8. One card per distinct issue. If the same machine has two separate problems, make two cards.\n"
            "9. Do not give advice, diagnoses or safety procedures."
        )
        user = f'TRANSCRIPT:\n"""\n{transcript}\n"""'
        data, model, ms = self._json_call("llm", system, user, schemas.StructureResponse, temperature=0.1)
        return data, model, ms

    def questions(self, transcript: str, cards_json: str) -> tuple[dict, str, int]:
        system = (
            "You are BATON. The next shift has read the baton cards below. Ask the OUTGOING technician up to "
            "3 short questions that the NEXT shift would ask to close real gaps before the handover is "
            "signed.\n"
            "Rules: each question targets one existing card id; prioritise (a) missing action taken, "
            "(b) unclear or conflicting current status, (c) location or station not said, (d) whether the "
            "area was made safe. Do not ask what is already answered. Plain shop-floor language, at most 18 "
            "words per question, no advice. If nothing important is missing, return fewer or zero questions."
        )
        user = f'TRANSCRIPT:\n"""\n{transcript}\n"""\n\nCARDS:\n{cards_json}'
        data, model, ms = self._json_call("llm", system, user, schemas.QuestionsResponse, temperature=0.3)
        return data, model, ms

    def interview(self, cards_json: str, qa_json: str) -> tuple[dict, str, int]:
        system = (
            "You are BATON. The outgoing technician answered the next shift's questions. Use ONLY their "
            "answers to update the baton cards.\n"
            "Rules: for each answered card you may return one update with: status (only if the answer "
            "clearly says the machine is fixed, closed or done -> 'closed'; still an issue -> 'open'; "
            "being watched -> 'monitoring'), action_taken (only if the answer states an action, short), "
            "note (one-line summary), and 'evidence': a word-for-word span copied from the technician's "
            "answer that supports the update. Never invent. If an answer gives no usable update, omit it."
        )
        user = f"CARDS:\n{cards_json}\n\nQUESTIONS AND ANSWERS:\n{qa_json}"
        data, model, ms = self._json_call("llm", system, user, schemas.InterviewResponse, temperature=0.1)
        return data, model, ms

    def brief_script(self, cards_json: str) -> tuple[dict, str, int]:
        system = (
            "You are BATON. Write the 20 to 30 second SPOKEN briefing the outgoing technician leaves for "
            "the incoming shift. It will be read aloud by a text-to-speech voice.\n"
            "Rules: 3 to 6 short sentences, at most 75 words total. Plain spoken language, no markdown, no "
            "lists, no filler. Open with the single most urgent open item ('First, check ...'). Cover only "
            "the cards given, ordered by what to check first: open + high severity, then other open items, "
            "then monitoring, then closed items briefly as already handled. Each sentence names one "
            "card_id (null only for a short transition). Do not add advice, diagnoses or safety procedures "
            "that are not in the cards. Never mention being an AI. Address the listener as 'Night shift'. "
            "Write the whole briefing in the same language the cards are written in (Korean cards -> Korean "
            "briefing). Never say words like 'card', 'card one' or any card id out loud - the listener only "
            "hears spoken sentences."
        )
        user = f"CARDS:\n{cards_json}"
        data, model, ms = self._json_call("llm", system, user, schemas.BriefScript, temperature=0.4)
        return data, model, ms

    def quiz(self, cards_json: str, priority_card_id: str) -> tuple[dict, str, int]:
        system = (
            "You are BATON. Create ONE ten-second read-back scenario quiz for the incoming technician, "
            "based only on the baton cards.\n"
            "Rules: write a short scenario question (at most 30 words) asking what to check FIRST at the "
            "start of the shift. Give exactly 3 options (each at most 14 words); each option links to a "
            "card_id from the list when it describes a card. The CORRECT option must be the one linked to "
            f"card '{priority_card_id}'. correct_index is the index (0-2) of that option. Distractors must "
            "be plausible but wrong (a closed or normal item, or a lower priority item). explanation is "
            "one sentence quoting that card's own words. No advice beyond the cards."
        )
        user = f"CARDS:\n{cards_json}"
        data, model, ms = self._json_call("llm", system, user, schemas.QuizResponse, temperature=0.5)
        return data, model, ms

    def grade_answer(self, input_text: str, criteria: dict[str, str], instructions: str) -> tuple[dict, str, int]:
        questions = {
            "grade": {
                "type": "choice",
                "criteria": criteria,
                "instructions": instructions,
            }
        }

        def call(model: str):
            client = self._get_client(25)
            resp = client.decisions.create(
                model=model,
                input=input_text,
                questions=questions,
                api_version="v1beta",
            )
            answers = resp.answers or {}
            ans = answers.get("grade")
            if ans is None:
                raise ValueError("Decision response had no 'grade' answer")
            choice = getattr(ans, "choice", None)
            if choice is None and isinstance(ans, dict):
                choice = ans.get("choice")
            conf = getattr(ans, "confidence", None)
            if conf is None and isinstance(ans, dict):
                conf = ans.get("confidence")
            return {"choice": choice, "confidence": float(conf) if conf is not None else 0.0}

        choice, model, ms = self._run("decision", [config.MODELS["grader"]], call, timeout_s=25, attempts_per_model=2)
        return choice, model, ms

    def embed(self, texts: list[str]) -> tuple[list[list[float]], str, int]:
        def call(model: str):
            client = self._get_client(30)
            contents = [types.Content(role="user", parts=[types.Part.from_text(text=t[:2000])]) for t in texts]
            resp = client.models.embed_content(model=model, contents=contents)
            return [list(e.values) for e in resp.embeddings]

        vectors, model, ms = self._run("embedding", [config.MODELS["embedding"]], call, timeout_s=30, attempts_per_model=2)
        return vectors, model, ms

    def tts(self, text: str) -> tuple[bytes, str, int]:
        def call(model: str):
            client = self._get_client(40)
            resp = client.models.generate_content(
                model=model,
                contents=text[:1500],
                config=types.GenerateContentConfig(
                    response_modalities=["AUDIO"],
                    speech_config=types.SpeechConfig(
                        voice_config=types.VoiceConfig(
                            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=config.TTS_VOICE)
                        )
                    ),
                ),
            )
            parts = resp.candidates[0].content.parts
            for p in parts:
                if getattr(p, "inline_data", None) is not None and p.inline_data.data:
                    return bytes(p.inline_data.data)
            raise ValueError("TTS response had no audio")

        models = [config.MODELS["tts"]] + config.FALLBACKS.get("tts", [])
        audio, model, ms = self._run("tts", models, call, timeout_s=40, attempts_per_model=1)
        return audio, model, ms


class RateLimiter:
    """In-memory sliding-window limiter (per IP and per session)."""

    def __init__(self, window_s: float = 60.0):
        self.window_s = window_s
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int) -> bool:
        now = time.time()
        with self._lock:
            hits = [t for t in self._hits.get(key, []) if now - t < self.window_s]
            if len(hits) >= limit:
                self._hits[key] = hits
                return False
            hits.append(now)
            self._hits[key] = hits
            return True

    def remaining(self, key: str, limit: int) -> int:
        now = time.time()
        with self._lock:
            hits = [t for t in self._hits.get(key, []) if now - t < self.window_s]
            return max(0, limit - len(hits))
