"""Pipeline tests with a deterministic fake Gemini service (no network)."""
from __future__ import annotations

import json

from app import pipeline, store
from app.gemini import ModelUnavailable

from conftest import TRANSCRIPT, FakeGemini


class FailingGemini(FakeGemini):
    def structure(self, transcript):
        raise ModelUnavailable("busy")

    def questions(self, transcript, cards_json):
        raise ModelUnavailable("busy")

    def brief_script(self, cards_json):
        raise ModelUnavailable("busy")

    def quiz(self, cards_json, priority_card_id):
        raise ModelUnavailable("busy")

    def tts(self, text):
        raise ModelUnavailable("busy")

    def embed(self, texts):
        raise ModelUnavailable("busy")

    def grade_answer(self, input_text, criteria, instructions):
        raise ModelUnavailable("busy")


def test_structure_keeps_only_grounded_cards(fake_service):
    out = pipeline.build_cards(fake_service, TRANSCRIPT)
    assert out["has_handover"] is True
    assert len(out["cards"]) == 2
    assert out["dropped"][0]["reason"] == "quote_not_in_transcript"
    assert out["meta"]["model"] == "gemini-3.5-flash-lite"


def test_questions_drop_ghost_target(fake_service):
    cards = pipeline.build_cards(fake_service, TRANSCRIPT)["cards"]
    out = pipeline.build_questions(fake_service, TRANSCRIPT, cards)
    assert len(out["questions"]) == 1
    assert out["questions"][0]["target_card_id"] == "c2"


def test_apply_interview_grounds_updates(fake_service):
    cards = pipeline.build_cards(fake_service, TRANSCRIPT)["cards"]
    qa = [{"question_id": "q1", "target_card_id": "c2", "question": "What is the conveyor motor doing now?", "answer": "No, it is closed now."}]
    out = pipeline.apply_interview(fake_service, TRANSCRIPT, cards, qa)
    by_id = {c["id"]: c for c in out["cards"]}
    assert by_id["c2"]["status"] == "closed"
    assert by_id["c1"]["status"] == "open"  # ungrounded update rejected
    assert len(out["applied"]) == 1
    assert out["rejected"][0]["reason"] == "evidence_not_in_answer"


def test_apply_interview_with_no_answers_is_noop(fake_service):
    cards = pipeline.build_cards(fake_service, TRANSCRIPT)["cards"]
    out = pipeline.apply_interview(fake_service, TRANSCRIPT, cards, [{"question_id": "q1", "target_card_id": "c2", "answer": "  "}])
    assert out["cards"] == cards
    assert out["applied"] == []


def test_brief_script_and_audio(fake_service):
    cards = pipeline.build_cards(fake_service, TRANSCRIPT)["cards"]
    out = pipeline.build_brief(fake_service, cards)
    assert out["script"]["voice_text"].startswith("First, check Press three")
    assert out["audio"].startswith(b"RIFF")
    assert out["meta"]["tts_model"] == "gemini-3.8-flash-tts"


def test_quiz_validation_points_at_priority_card(fake_service):
    cards = pipeline.build_cards(fake_service, TRANSCRIPT)["cards"]
    out = pipeline.build_quiz(fake_service, cards)
    q = out["quiz"]
    assert q["correct_index"] == 1  # model said 0, guard corrected to the priority card
    assert q["options"][q["correct_index"]]["card_id"] == "c1"
    assert q["evidence_card_id"] == "c1"


def test_grade_uses_decision_two(fake_service):
    cards = pipeline.build_cards(fake_service, TRANSCRIPT)["cards"]
    quiz = pipeline.build_quiz(fake_service, cards)["quiz"]
    good = pipeline.grade_quiz(fake_service, quiz, quiz["correct_index"])
    assert good["correct"] is True
    assert good["grader"] == "gemini-decision-2"
    assert good["grader_agreement"] is True
    bad = pipeline.grade_quiz(fake_service, quiz, 0)
    assert bad["correct"] is False


def test_grade_keeps_answer_key_when_decision_two_disagrees(fake_service):
    cards = pipeline.build_cards(fake_service, TRANSCRIPT)["cards"]
    quiz = pipeline.build_quiz(fake_service, cards)["quiz"]
    fake_service.grade_override = "wrong"
    res = pipeline.grade_quiz(fake_service, quiz, quiz["correct_index"])
    assert res["correct"] is True  # deterministic answer key wins
    assert res["grader_agreement"] is False


def test_recurrence_flags_fourth_press_three_shift(fake_service):
    cards = pipeline.build_cards(fake_service, TRANSCRIPT)["cards"]
    history = store.load_history()
    out = pipeline.find_recurrence(fake_service, cards, history, [])
    alerts = out["alerts"]
    assert len(alerts) == 1
    assert alerts[0]["card_id"] == "c1"
    assert alerts[0]["shifts_in_row"] == 4
    assert {e["shift"] for e in alerts[0]["evidence"]} == {"Day 1 · 06:00", "Night 1 · 18:00", "Day 2 · 06:00"}


def test_recurrence_no_false_alert_for_other_equipment(fake_service):
    cards = [{"id": "c1", "equipment": "Press 7", "kind": "noise", "symptom": "strange noise", "quote": "x"}]
    out = pipeline.find_recurrence(fake_service, cards, store.load_history(), [])
    assert out["alerts"] == []


def test_recurrence_uses_recent_session_cards(fake_service):
    history = store.load_history()
    cards = [{"id": "c1", "equipment": "Press 3", "kind": "leak", "symptom": "hydraulic oil leak", "quote": "x"}]
    out = pipeline.find_recurrence(fake_service, cards, history, [])
    recent = [{"shift": "Live session", "equipment": "Press 3", "kind": "leak", "symptom": "oil leak"}]
    out2 = pipeline.find_recurrence(fake_service, cards, [], recent)
    assert out["alerts"][0]["shifts_in_row"] == 4
    assert out2["alerts"][0]["shifts_in_row"] == 2


def test_recurrence_handles_cross_language_equipment():
    svc = FakeGemini()
    cards = [{"id": "c1", "equipment": "3번 프레스", "kind": "leak", "symptom": "유압 오일 누유", "quote": "x"}]
    out = pipeline.find_recurrence(svc, cards, store.load_history(), [])
    assert out["alerts"] and out["alerts"][0]["shifts_in_row"] == 4


def test_fallbacks_complete_the_ritual_when_gemini_is_down():
    svc = FailingGemini()
    cards = pipeline.build_cards(FakeGemini(), TRANSCRIPT)["cards"]
    brief = pipeline.build_brief(svc, cards)
    assert brief["audio"] is None
    assert brief["script"]["sentences"][0]["card_id"] == "c1"
    quiz = pipeline.build_quiz(svc, cards)
    assert quiz["quiz"]["options"][quiz["quiz"]["correct_index"]]["card_id"] == "c1"
    grade = pipeline.grade_quiz(svc, quiz["quiz"], quiz["quiz"]["correct_index"])
    assert grade["correct"] is True
    assert grade["grader"] == "deterministic"
    rec = pipeline.find_recurrence(svc, cards, store.load_history(), [])
    # embedding is down: the deterministic lexical fallback still matches the seed history
    assert rec["alerts"] and rec["alerts"][0]["shifts_in_row"] == 4
    no_match = pipeline.find_recurrence(svc, [{"id": "c1", "equipment": "Press 7", "kind": "noise", "symptom": "strange noise", "quote": "x"}], store.load_history(), [])
    assert no_match["alerts"] == []
    with_lexical = pipeline.find_recurrence(svc, cards, [{"label": "Day 1", "cards": [
        {"equipment": "Press 3", "kind": "leak", "symptom": "hydraulic oil leak near the main cylinder", "quote": "..."}]}], [])
    assert with_lexical["alerts"] and with_lexical["alerts"][0]["shifts_in_row"] == 2
