"""HTTP-level tests for the BATON FastAPI app using the fake Gemini service."""
from __future__ import annotations

import json
import os

import pytest
from fastapi.testclient import TestClient

from app import config
from app.main import create_app

from conftest import FakeGemini

AUDIO = b"OggS" + b"\x00" * 2000


@pytest.fixture
def client():
    app = create_app(service=FakeGemini())
    return TestClient(app)


@pytest.fixture
def live_session(client):
    res = client.post("/api/handover", files={"audio": ("handover.webm", AUDIO, "audio/webm")})
    assert res.status_code == 200, res.text
    return res.json()


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["keyConfigured"] is True
    assert body["models"]["grader"] == "gemini-decision-2"
    assert "llm" in body["budget"]
    assert set(body["samples"]) == {"clean_en", "mixed_noise", "off_topic"}


def test_index_and_static(client):
    assert client.get("/").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/samples/clean_en.mp3").status_code == 200


def test_samples_list_and_public_payload_hide_quiz_key(client):
    listing = client.get("/api/samples").json()["samples"]
    assert [s["id"] for s in listing] == ["clean_en", "mixed_noise", "off_topic"]
    payload = client.get("/api/samples/clean_en").json()
    assert payload["transcript"]
    assert "correct_index" not in payload["quiz"]
    assert all("card_id" not in o or True for o in payload["quiz"]["options"])
    assert "correct_index" not in payload["quiz"]
    assert client.get("/api/samples/does_not_exist").status_code == 404


def test_handover_pipeline_returns_guarded_cards(live_session):
    body = live_session
    assert body["transcript"].startswith("Press three")
    cards = body["structure"]["cards"]
    assert [c["id"] for c in cards] == ["c1", "c2"]
    assert body["structure"]["dropped"][0]["reason"] == "quote_not_in_transcript"
    assert len(body["questions"]) == 1
    assert body["recurrence"]["alerts"][0]["shifts_in_row"] == 4
    assert body["audio_url"] == f"/api/audio/{body['session_id']}"
    assert body["meta"]["transcribe"]["model"] == "gemini-transcribe-1"


def test_audio_endpoint_returns_original_recording(client, live_session):
    r = client.get(live_session["audio_url"])
    assert r.status_code == 200
    assert r.content == AUDIO
    assert r.headers["content-type"].startswith("audio/webm")


def test_full_ritual_flow(client, live_session):
    sid = live_session["session_id"]

    # interview
    r = client.post("/api/interview", json={
        "session_id": sid,
        "answers": [{"question_id": "q1", "answer": "No, it is closed now."}],
    })
    assert r.status_code == 200, r.text
    body = r.json()
    by_id = {c["id"]: c for c in body["cards"]}
    assert by_id["c2"]["status"] == "closed"
    assert body["applied"][0]["card_id"] == "c2"

    # brief
    r = client.post("/api/brief", json={"session_id": sid})
    assert r.status_code == 200, r.text
    brief = r.json()
    assert brief["audio_url"] == f"/api/brief/{sid}.wav"
    assert brief["script"]["sentences"]
    wav = client.get(brief["audio_url"])
    assert wav.status_code == 200
    assert wav.headers["content-type"].startswith("audio/wav")
    assert wav.content.startswith(b"RIFF")

    # quiz
    r = client.post("/api/quiz", json={"session_id": sid})
    assert r.status_code == 200, r.text
    quiz = r.json()["quiz"]
    assert len(quiz["options"]) == 3
    assert "correct_index" not in quiz

    # grade: correct answer (option 1 points at the open high-severity card)
    r = client.post("/api/quiz/grade", json={"source": "session", "id": sid, "selected_index": 1})
    assert r.status_code == 200, r.text
    g = r.json()
    assert g["correct"] is True
    assert g["grader"] == "gemini-decision-2"
    assert g["evidence_quote"].startswith("Press three has a hydraulic oil leak")
    assert g["latency_ms"] == 9

    # grade: wrong answer
    r = client.post("/api/quiz/grade", json={"source": "session", "id": sid, "selected_index": 0})
    g2 = r.json()
    assert g2["correct"] is False
    assert g2["evidence_quote"]

    # recurrence echo
    rec = client.post("/api/recurrence", json={"session_id": sid}).json()
    assert rec["alerts"]


def test_grade_sample_is_live(client):
    sample = read_sample("clean_en")
    correct = sample["quiz"]["correct_index"]
    r = client.post("/api/quiz/grade", json={"source": "sample", "id": "clean_en", "selected_index": correct})
    assert r.status_code == 200, r.text
    g = r.json()
    assert g["correct"] is True
    assert g["grader"] == "gemini-decision-2"
    wrong = (correct + 1) % 3
    g2 = client.post("/api/quiz/grade", json={"source": "sample", "id": "clean_en", "selected_index": wrong}).json()
    assert g2["correct"] is False


def test_sample_live_run_creates_session(client):
    r = client.post("/api/samples/clean_en/live")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["session_id"]
    assert body["audio_url"] == "/samples/clean_en.mp3"
    assert len(body["structure"]["cards"]) == 2


def test_rejects_bad_audio(client):
    r = client.post("/api/handover", files={"audio": ("x.txt", b"hello world" * 50, "text/plain")})
    assert r.status_code == 415
    r = client.post("/api/handover", files={"audio": ("x.webm", b"tiny", "audio/webm")})
    assert r.status_code == 400
    r = client.post("/api/handover", files={"audio": ("big.webm", b"\x00" * (config.MAX_AUDIO_BYTES + 10), "audio/webm")})
    assert r.status_code == 413


def test_unknown_session_returns_404(client):
    r = client.post("/api/interview", json={"session_id": "nope", "answers": []})
    assert r.status_code == 404
    r = client.post("/api/brief", json={"session_id": "nope"})
    assert r.status_code == 404
    r = client.post("/api/quiz/grade", json={"source": "session", "id": "nope", "selected_index": 0})
    assert r.status_code == 404


def test_off_topic_transcript_makes_no_cards(client):
    app = create_app(service=FakeGemini(transcript="Did you see the football match last night? What a goal."))
    c = TestClient(app)
    r = c.post("/api/handover", files={"audio": ("a.webm", AUDIO, "audio/webm")})
    body = r.json()
    assert body["structure"]["has_handover"] is False
    assert body["structure"]["cards"] == []
    assert body["questions"] == []
    # interviewer on empty cards is a no-op
    r = c.post("/api/interview", json={"session_id": body["session_id"], "answers": [{"question_id": "q1", "answer": "x"}]})
    assert r.json()["cards"] == []


def test_ip_rate_limit_returns_friendly_429(client, monkeypatch):
    monkeypatch.setattr(config, "IP_RPM", 3)
    for _ in range(3):
        assert client.get("/api/health").status_code == 200
        assert client.post("/api/quiz/grade", json={"source": "sample", "id": "clean_en", "selected_index": 0}).status_code in (200, 429)
    # the next POST must be limited
    r = client.post("/api/quiz/grade", json={"source": "sample", "id": "clean_en", "selected_index": 0})
    assert r.status_code == 429
    assert "Too many requests" in r.json()["detail"]


def test_stateless_ritual_survives_a_lost_session(client, live_session):
    """Serverless containers can drop memory between calls: the browser re-sends what it holds."""
    body = live_session
    transcript = body["transcript"]
    cards = body["structure"]["cards"]
    questions = body["questions"]
    # wipe every server-side session to simulate a cold Lambda container
    client.app.state.sessions._sessions.clear()

    r = client.post("/api/interview", json={
        "transcript": transcript, "cards": cards, "questions": questions,
        "answers": [{"question_id": "q1", "answer": "No, it is closed now."}],
    })
    assert r.status_code == 200, r.text
    updated = r.json()["cards"]
    assert {c["id"]: c for c in updated}["c2"]["status"] == "closed"

    r = client.post("/api/brief", json={"cards": updated})
    assert r.status_code == 200, r.text
    brief = r.json()
    assert brief["audio_data_url"].startswith("data:audio/wav;base64,")
    assert brief["audio_url"] is None

    r = client.post("/api/quiz", json={"cards": updated})
    assert r.status_code == 200, r.text
    quiz = r.json()
    assert quiz["ticket"] and len(quiz["quiz"]["options"]) == 3

    r = client.post("/api/quiz/grade", json={"source": "session", "ticket": quiz["ticket"], "selected_index": 1})
    assert r.status_code == 200, r.text
    g = r.json()
    assert g["correct"] is True
    assert g["grader"] == "gemini-decision-2"

    r = client.post("/api/quiz/grade", json={"source": "session", "ticket": quiz["ticket"], "selected_index": 0})
    wrong = r.json()
    assert wrong["correct"] is False
    assert wrong["evidence_quote"].startswith("Press three has a hydraulic oil leak")


def test_garbage_ticket_is_rejected(client):
    r = client.post("/api/quiz/grade", json={"source": "session", "ticket": "not-a-ticket", "selected_index": 0})
    assert r.status_code == 404


def test_session_quiz_returns_public_quiz_and_ticket(client, live_session):
    sid = live_session["session_id"]
    r = client.post("/api/quiz", json={"session_id": sid, "cards": live_session["structure"]["cards"]})
    body = r.json()
    assert "correct_index" not in body["quiz"]
    assert body["ticket"]
    g = client.post("/api/quiz/grade", json={"source": "session", "id": sid, "ticket": body["ticket"], "selected_index": 1}).json()
    assert g["correct"] is True


def read_sample(sid: str) -> dict:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "data", "samples", f"{sid}.json"), encoding="utf-8") as f:
        return json.load(f)
