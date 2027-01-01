"""BATON HTTP server: FastAPI app serving the single-ritual UI and the Gemini-backed API.

All Gemini calls happen here, server-side. The browser never sees an API key.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import time
from typing import Any, Optional

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, guard, pipeline, store
from .gemini import GeminiService, ModelUnavailable, QuotaError, RateLimiter

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("baton")

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
SAMPLES_DIR = os.path.join(config.data_dir(), "samples")

ALLOWED_MIME = {
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/m4a": ".m4a",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/wave": ".wav",
    "audio/aac": ".aac",
    "audio/flac": ".flac",
}
EXT_MIME = {".webm": "audio/webm", ".ogg": "audio/ogg", ".m4a": "audio/mp4", ".mp3": "audio/mpeg",
            ".wav": "audio/wav", ".aac": "audio/aac", ".flac": "audio/flac"}


class AnswersBody(BaseModel):
    session_id: Optional[str] = None
    transcript: Optional[str] = None
    cards: Optional[list[dict]] = None
    questions: Optional[list[dict]] = None
    answers: list[dict] = Field(default_factory=list)


class SessionBody(BaseModel):
    session_id: Optional[str] = None
    cards: Optional[list[dict]] = None


class GradeBody(BaseModel):
    source: str = "session"  # "session" | "sample"
    id: Optional[str] = None
    quiz: Optional[dict] = None
    ticket: Optional[str] = None
    selected_index: int


def _make_ticket(quiz: dict) -> str:
    """Opaque base64 ticket carrying the answer key so the server stays stateless."""
    payload = {
        "question": quiz["question"],
        "options": quiz["options"],
        "correct_index": quiz["correct_index"],
        "explanation": quiz.get("explanation"),
        "evidence_card_id": quiz.get("evidence_card_id"),
        "evidence_quote": quiz.get("evidence_quote"),
        "evidence_equipment": quiz.get("evidence_equipment"),
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _read_ticket(ticket: str) -> Optional[dict]:
    try:
        raw = base64.urlsafe_b64decode(ticket.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
        if isinstance(data, dict) and isinstance(data.get("options"), list) and isinstance(data.get("correct_index"), int):
            return data
    except (ValueError, TypeError):
        pass
    return None


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _mime_for(upload: UploadFile) -> str:
    ct = (upload.content_type or "").split(";")[0].strip().lower()
    if ct in ALLOWED_MIME:
        return ct
    ext = os.path.splitext(upload.filename or "")[1].lower()
    if ext in EXT_MIME:
        return EXT_MIME[ext]
    return ct or "application/octet-stream"


def create_app(service: Optional[GeminiService] = None) -> FastAPI:
    app = FastAPI(title="BATON", docs_url=None, redoc_url=None)
    svc = service or GeminiService()
    sessions = store.SessionStore()
    samples = store.SampleStore()
    history = store.load_history()
    limiter = RateLimiter(60.0)

    app.state.svc = svc
    app.state.sessions = sessions
    app.state.samples = samples
    app.state.history = history
    app.state.limiter = limiter

    # ---------- error handlers ----------

    @app.exception_handler(QuotaError)
    async def _quota_handler(_req: Request, exc: QuotaError):
        return JSONResponse(status_code=429, content={
            "detail": "The free Gemini budget for today is used up. Try a recorded shift, or come back tomorrow (KST).",
            "code": "daily_budget",
        })

    @app.exception_handler(ModelUnavailable)
    async def _unavailable_handler(_req: Request, exc: ModelUnavailable):
        return JSONResponse(status_code=503, content={
            "detail": "Gemini is busy right now. Please try again in a few seconds, or replay a recorded shift.",
            "code": "model_unavailable",
        })

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(_req: Request, exc: RequestValidationError):
        return JSONResponse(status_code=422, content={"detail": "Invalid request.", "code": "validation"})

    # ---------- rate limiting ----------

    def _check_ip(request: Request) -> None:
        if not limiter.allow("ip:" + _client_ip(request), config.IP_RPM):
            raise HTTPException(status_code=429, detail="Too many requests in a minute. Try again in a moment.")

    def _check_session(session: dict) -> None:
        if not limiter.allow("s:" + session["id"], config.SESSION_RPM):
            raise HTTPException(status_code=429, detail="This session has made a lot of requests. Wait a moment or replay a recorded shift.")

    # ---------- helpers ----------

    def _sample_audio_bytes(sample_id: str, audio_url: str) -> tuple[bytes, str]:
        filename = os.path.basename(audio_url)
        path = os.path.join(SAMPLES_DIR, filename)
        if not os.path.exists(path):
            raise HTTPException(status_code=404, detail="Sample audio not found.")
        mime = EXT_MIME.get(os.path.splitext(filename)[1].lower(), "audio/mpeg")
        with open(path, "rb") as f:
            return f.read(), mime

    def _run_handover(audio: bytes, mime: str) -> dict:
        transcript, t_model, t_ms = svc.transcribe(audio, mime)
        meta: dict[str, Any] = {"transcribe": {"model": t_model, "ms": t_ms}}
        structure = pipeline.build_cards(svc, transcript)
        meta["structure"] = structure.pop("meta")
        questions: list[dict] = []
        recurrence: dict = {"alerts": [], "meta": {}}
        if structure["has_handover"] and structure["cards"]:
            q = pipeline.build_questions(svc, transcript, structure["cards"])
            questions = q["questions"]
            meta["questions"] = q["meta"]
            recurrence = pipeline.find_recurrence(svc, structure["cards"], history, sessions.recent_cards())
            meta["recurrence"] = recurrence.pop("meta")
        return {
            "transcript": transcript,
            "structure": structure,
            "questions": questions,
            "recurrence": recurrence,
            "meta": meta,
        }

    # ---------- endpoints ----------

    @app.get("/api/health")
    def health():
        return {
            "ok": True,
            "app": config.APP_NAME,
            "keyConfigured": svc.configured,
            "models": config.MODELS,
            "fallbacks": config.FALLBACKS,
            "budget": svc.budget.snapshot(),
            "samples": samples.ids(),
            "historyShifts": len(history),
        }

    @app.get("/api/samples")
    def samples_list():
        return {"samples": samples.list_public()}

    @app.get("/api/samples/{sample_id}")
    def sample_get(sample_id: str):
        sample = samples.get(sample_id)
        if not sample:
            raise HTTPException(status_code=404, detail="Unknown recorded shift.")
        return store.public_sample_payload(sample)

    @app.post("/api/handover")
    async def handover(request: Request, audio: UploadFile = File(...)):
        _check_ip(request)
        data = await audio.read()
        if len(data) < 300:
            raise HTTPException(status_code=400, detail="The recording is empty.")
        if len(data) > config.MAX_AUDIO_BYTES:
            raise HTTPException(status_code=413, detail="Recording is too large. Max 4 MB (about 90 seconds).")
        mime = _mime_for(audio)
        if mime not in ALLOWED_MIME:
            raise HTTPException(status_code=415, detail=f"Unsupported audio type: {mime}")
        result = _run_handover(data, mime)
        session = sessions.create(
            audio=data,
            audio_mime=mime,
            transcript=result["transcript"],
            structure=result["structure"],
            questions=result["questions"],
            recurrence=result["recurrence"],
            qa=[],
            cards_final=None,
            quiz=None,
            brief=None,
            meta=result["meta"],
        )
        if result["structure"]["cards"]:
            sessions.add_recent_cards(result["structure"]["cards"], "live session")
        return {
            "session_id": session["id"],
            "audio_url": f"/api/audio/{session['id']}",
            "transcript": session["transcript"],
            "structure": session["structure"],
            "questions": session["questions"],
            "recurrence": session["recurrence"],
            "meta": session["meta"],
        }

    @app.post("/api/samples/{sample_id}/live")
    def sample_live(sample_id: str, request: Request):
        _check_ip(request)
        sample = samples.get(sample_id)
        if not sample:
            raise HTTPException(status_code=404, detail="Unknown recorded shift.")
        audio, mime = _sample_audio_bytes(sample_id, sample.get("audio_url", f"/samples/{sample_id}.mp3"))
        result = _run_handover(audio, mime)
        session = sessions.create(
            audio=None,
            audio_mime=mime,
            transcript=result["transcript"],
            structure=result["structure"],
            questions=result["questions"],
            recurrence=result["recurrence"],
            qa=[],
            cards_final=None,
            quiz=None,
            brief=None,
            meta=result["meta"],
        )
        return {
            "session_id": session["id"],
            "audio_url": sample.get("audio_url"),
            "transcript": session["transcript"],
            "structure": session["structure"],
            "questions": session["questions"],
            "recurrence": session["recurrence"],
            "meta": session["meta"],
        }

    @app.get("/api/audio/{session_id}")
    def session_audio(session_id: str):
        session = sessions.get(session_id)
        if not session or not session.get("audio"):
            raise HTTPException(status_code=404, detail="Audio not found.")
        return Response(content=session["audio"], media_type=session.get("audio_mime") or "audio/webm")

    @app.post("/api/interview")
    def interview(body: AnswersBody, request: Request):
        _check_ip(request)
        session = sessions.get(body.session_id) if body.session_id else None
        if body.session_id and not session:
            raise HTTPException(status_code=404, detail="Session expired. Please pass the baton again.")
        if session is not None:
            _check_session(session)
            transcript = session["transcript"]
            cards = session.get("cards_final") or session["structure"]["cards"]
            questions = session.get("questions", [])
        else:
            if not body.cards or not body.transcript:
                raise HTTPException(status_code=404, detail="Session expired. Please pass the baton again.")
            transcript = body.transcript
            cards = body.cards
            questions = body.questions or []
        if not cards:
            return {"cards": [], "applied": [], "rejected": [], "meta": {"model": None, "ms": 0}}
        q_by_id = {q["id"]: q for q in questions}
        qa = []
        for item in body.answers:
            q = q_by_id.get(item.get("question_id"))
            answer = (item.get("answer") or "").strip()
            if not answer:
                continue
            target = q["target_card_id"] if q else item.get("target_card_id")
            qtext = q["question"] if q else item.get("question", "")
            if not target:
                continue
            qa.append({
                "question_id": item.get("question_id"),
                "target_card_id": target,
                "question": qtext,
                "answer": answer[:500],
            })
        result = pipeline.apply_interview(svc, transcript, cards, qa)
        if session is not None:
            session["cards_final"] = result["cards"]
            session["qa"] = (session.get("qa") or []) + qa
        return {
            "cards": result["cards"],
            "applied": result["applied"],
            "rejected": result.get("rejected", []),
            "meta": result["meta"],
        }

    @app.post("/api/brief")
    def brief(body: SessionBody, request: Request):
        _check_ip(request)
        session = sessions.get(body.session_id) if body.session_id else None
        if body.session_id and not session:
            raise HTTPException(status_code=404, detail="Session expired. Please pass the baton again.")
        if session is not None:
            _check_session(session)
            if session.get("brief"):
                b = session["brief"]
                return {
                    "script": b["script"],
                    "audio_url": f"/api/brief/{session['id']}.wav" if b.get("audio") else None,
                    "audio_data_url": ("data:audio/wav;base64," + base64.b64encode(b["audio"]).decode("ascii")) if b.get("audio") else None,
                    "voice": b.get("voice"),
                    "meta": b.get("meta", {}),
                }
            cards = session.get("cards_final") or session["structure"]["cards"]
        else:
            if body.cards is None:
                raise HTTPException(status_code=404, detail="Session expired. Please pass the baton again.")
            cards = body.cards
        result = pipeline.build_brief(svc, cards, with_audio=True)
        audio_data_url = None
        if result.get("audio"):
            audio_data_url = "data:audio/wav;base64," + base64.b64encode(result["audio"]).decode("ascii")
        if session is not None:
            session["brief"] = {"script": result["script"], "audio": result["audio"], "voice": result["voice"], "meta": result["meta"]}
        return {
            "script": result["script"],
            "audio_url": f"/api/brief/{session['id']}.wav" if session is not None and result.get("audio") else None,
            "audio_data_url": audio_data_url,
            "voice": result["voice"],
            "meta": result["meta"],
        }

    @app.get("/api/brief/{session_id}.wav")
    def brief_audio(session_id: str):
        session = sessions.get(session_id)
        if not session or not session.get("brief") or not session["brief"].get("audio"):
            raise HTTPException(status_code=404, detail="Brief audio not found.")
        return Response(content=session["brief"]["audio"], media_type="audio/wav")

    @app.post("/api/quiz")
    def quiz(body: SessionBody, request: Request):
        _check_ip(request)
        session = sessions.get(body.session_id) if body.session_id else None
        if body.session_id and not session:
            raise HTTPException(status_code=404, detail="Session expired. Please pass the baton again.")
        if session is not None:
            _check_session(session)
            cards_for_quiz = session.get("cards_final") or session["structure"]["cards"]
            if session.get("quiz") is None:
                result = pipeline.build_quiz(svc, cards_for_quiz)
                session["quiz"] = result["quiz"]
                session["quiz_meta"] = result["meta"]
            q = session.get("quiz")
            meta = session.get("quiz_meta", {})
        else:
            if body.cards is None:
                raise HTTPException(status_code=404, detail="Session expired. Please pass the baton again.")
            cards_for_quiz = body.cards
            result = pipeline.build_quiz(svc, cards_for_quiz)
            q = result["quiz"]
            meta = result["meta"]
        if not q:
            return {"quiz": None, "ticket": None, "meta": meta}
        ev_id = q.get("evidence_card_id") or q["options"][q["correct_index"]].get("card_id")
        ev_card = next((c for c in cards_for_quiz if c["id"] == ev_id), None)
        ticket_quiz = {**q, "evidence_quote": ev_card.get("quote") if ev_card else None,
                       "evidence_equipment": ev_card.get("equipment") if ev_card else None}
        return {
            "quiz": {"question": q["question"], "options": [{"text": o["text"]} for o in q["options"]]},
            "ticket": _make_ticket(ticket_quiz),
            "meta": meta,
        }

    @app.post("/api/quiz/grade")
    def quiz_grade(body: GradeBody, request: Request):
        _check_ip(request)
        session = None
        if body.source == "sample":
            sample = samples.get(body.id or "")
            if not sample or not sample.get("quiz"):
                raise HTTPException(status_code=404, detail="Unknown recorded shift.")
            quiz_full = sample["quiz"]
            cards = sample.get("cards_after") or sample["structure"]["cards"]
            limiter_key = "ip:" + _client_ip(request)
        else:
            session = sessions.get(body.id) if body.id else None
            quiz_full = None
            if body.quiz and isinstance(body.quiz.get("options"), list):
                quiz_full = body.quiz
            elif body.ticket:
                quiz_full = _read_ticket(body.ticket)
            elif session is not None and session.get("quiz"):
                quiz_full = session["quiz"]
            if quiz_full is None:
                raise HTTPException(status_code=404, detail="Quiz not found. Please reload the ritual.")
            if session is not None:
                _check_session(session)
                cards = session.get("cards_final") or session["structure"]["cards"]
                limiter_key = "s:" + session["id"]
            else:
                cards = []
                limiter_key = "ip:" + _client_ip(request)
        if not limiter.allow(limiter_key, config.SESSION_RPM):
            raise HTTPException(status_code=429, detail="Too many requests in a minute. Try again in a moment.")
        result = pipeline.grade_quiz(svc, quiz_full, body.selected_index)
        ev_card = next((c for c in cards if c["id"] == result.get("evidence_card_id")), None)
        if ev_card is None and cards:
            ev_card = guard.priority_sorted(cards)[0]
        result["evidence_quote"] = (ev_card.get("quote") if ev_card else None) or quiz_full.get("evidence_quote")
        result["evidence_equipment"] = (ev_card.get("equipment") if ev_card else None) or quiz_full.get("evidence_equipment")
        result["explanation"] = quiz_full.get("explanation")
        return result

    @app.post("/api/recurrence")
    def recurrence(body: SessionBody, request: Request):
        _check_ip(request)
        session = sessions.get(body.session_id) if body.session_id else None
        if session is not None:
            return session.get("recurrence") or {"alerts": [], "meta": {}}
        if body.cards is not None:
            return pipeline.find_recurrence(svc, body.cards, history, sessions.recent_cards())
        raise HTTPException(status_code=404, detail="Session expired.")

    @app.get("/")
    def index():
        return FileResponse(os.path.join(STATIC_DIR, "index.html"))

    @app.get("/favicon.ico")
    def favicon():
        path = os.path.join(STATIC_DIR, "favicon.svg")
        if os.path.exists(path):
            return FileResponse(path, media_type="image/svg+xml")
        return Response(status_code=204)

    if os.path.isdir(os.path.join(STATIC_DIR)):
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    if os.path.isdir(SAMPLES_DIR):
        app.mount("/samples", StaticFiles(directory=SAMPLES_DIR), name="samples")

    return app


app = create_app()
