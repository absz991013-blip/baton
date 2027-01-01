"""Unit tests for the deterministic guardrails (no network, no Gemini)."""
from __future__ import annotations

from app import guard

TRANSCRIPT = (
    "Night shift, this is Day shift. Press three has a hydraulic oil leak near the main cylinder. "
    "I put a drip tray under it, but it is still open. Conveyor two motor is running hot and I am monitoring it."
)


def card(**kw):
    base = {
        "equipment": "Press 3", "station": None, "symptom": "hydraulic oil leak",
        "status": "open", "severity": "high", "kind": "leak", "action_taken": None,
        "quote": "Press three has a hydraulic oil leak near the main cylinder.", "confidence": 0.9,
    }
    base.update(kw)
    return base


def test_normalize_forgives_case_and_punctuation():
    assert guard.normalize("Press THREE, has a leak!") == "press three has a leak"
    assert guard.normalize("3번 프레스에서 유압 누유가 있어요.") == "3번 프레스에서 유압 누유가 있어요"


def test_is_grounded_requires_verbatim_span():
    assert guard.is_grounded("press three has a hydraulic oil leak", TRANSCRIPT)
    assert guard.is_grounded("still open conveyor motor", TRANSCRIPT) is False  # words skipped, not verbatim
    assert guard.is_grounded("Press three has an oil leak", TRANSCRIPT) is False  # paraphrase
    assert guard.is_grounded("ok", TRANSCRIPT) is False  # too short


def test_grounded_card_survives_and_ungrounded_is_dropped():
    raw = {"has_handover": True, "cards": [
        card(),
        card(quote="Press nine is about to explode."),           # not in transcript
        card(equipment="Press 3", symptom="x", status="broken"),  # invalid enum
        card(quote="Conveyor two motor is running hot", symptom="Motor running hot", equipment="Conveyor 2", status="monitoring", severity="medium", kind="temperature"),
    ]}
    out = guard.validate_structure(raw, TRANSCRIPT)
    assert out["has_handover"] is True
    assert [c["equipment"] for c in out["cards"]] == ["Press 3", "Conveyor 2"]
    reasons = sorted(d["reason"] for d in out["dropped"])
    assert reasons == ["invalid_field", "quote_not_in_transcript"]
    assert all(c["quote"] in TRANSCRIPT for c in out["cards"])


def test_missing_fields_are_computed():
    out = guard.validate_structure({"has_handover": True, "cards": [card()]}, TRANSCRIPT)
    c = out["cards"][0]
    assert set(c["missing"]) == {"station", "action_taken"}
    assert c["id"] == "c1"
    assert c["needs_confirmation"] is False


def test_off_topic_returns_zero_cards_even_if_model_insists():
    raw = {"has_handover": False, "cards": [card()]}
    out = guard.validate_structure(raw, "Hey, did you watch the game last night? What a finish.")
    assert out["has_handover"] is False
    assert out["cards"] == []
    assert out["dropped"][0]["reason"] == "no_handover"


def test_silence_is_not_handover():
    out = guard.validate_structure({"has_handover": True, "cards": [card()]}, "   ")
    assert out["has_handover"] is False
    assert out["cards"] == []
    assert out["dropped"][0]["reason"] == "no_speech"


def test_contradiction_marks_both_cards_needs_confirmation():
    raw = {"has_handover": True, "cards": [
        card(status="closed", quote="Press three has a hydraulic oil leak near the main cylinder.", action_taken="fixed"),
        card(status="open", quote="I put a drip tray under it, but it is still open.", symptom="hydraulic oil leak"),
    ]}
    out = guard.validate_structure(raw, TRANSCRIPT)
    assert len(out["cards"]) == 2
    assert out["contradictions"]
    assert all(c["needs_confirmation"] for c in out["cards"])


def test_contradiction_inside_one_quote_marks_needs_confirmation():
    transcript = "Press three oil leak is fixed, it is closed now. Wait, actually the same press three still has oil leaking. Leave it open."
    raw = {"has_handover": True, "cards": [card(status="open", quote="Press three oil leak is fixed, it is closed now. Wait, actually the same press three still has oil leaking. Leave it open.")]}
    out = guard.validate_structure(raw, transcript)
    assert len(out["cards"]) == 1
    assert out["cards"][0]["needs_confirmation"] is True
    assert out["contradictions"][0]["reason"].startswith("the same statement")


def test_normal_quotes_are_not_flagged_as_contradictions():
    assert guard.quote_has_contradiction("I put a drip tray underneath and tagged it out, but it is still open.") is False
    assert guard.quote_has_contradiction("Press 3 is fixed and closed now.") is False
    assert guard.quote_has_contradiction("3번 프레스 조치 완료했어요. 아직 오일 새고 있어요.") is True
    # "안 고쳤어요" means NOT fixed: it must not count as a closure word
    assert guard.has_closure_cue("아직 안 고쳤어요") is False
    assert guard.quote_has_contradiction("이상한 소리가 나요. 아직 안 고쳤어요.") is False
    assert guard.has_closure_cue("It is not fixed yet") is False


def test_questions_capped_and_must_target_existing_cards():
    cards = [{"id": "c1"}, {"id": "c2"}]
    raw = {"questions": [
        {"target_card_id": "c1", "question": "When was it first seen?"},
        {"target_card_id": "c9", "question": "Ghost card question?"},
        {"target_card_id": "c1", "question": "when was it first seen?"},  # duplicate
        {"target_card_id": "c2", "question": "Did you lock it out?"},
        {"target_card_id": "c2", "question": "Has maintenance been called?"},
        {"target_card_id": "c1", "question": "Is it still open right now?"},
    ]}
    qs = guard.validate_questions(raw, cards)
    assert len(qs) == 3
    assert all(q["target_card_id"] in {"c1", "c2"} for q in qs)
    assert [q["id"] for q in qs] == ["q1", "q2", "q3"]


def test_interview_requires_grounded_evidence_and_closure_cue():
    cards = guard.validate_structure({"has_handover": True, "cards": [
        card(status="monitoring", quote="Conveyor two motor is running hot", symptom="Motor running hot", equipment="Conveyor 2", severity="medium", kind="temperature"),
        card(),
    ]}, TRANSCRIPT)["cards"]
    answers = [
        {"question_id": "q1", "target_card_id": "c1", "question": "Is the motor still hot?", "answer": "No, it is closed now."},
        {"question_id": "q2", "target_card_id": "c2", "question": "What did you do about the leak?", "answer": "I put a drip tray under it, nothing else."},
    ]
    raw = {"updates": [
        {"card_id": "c1", "status": "closed", "action_taken": "watching every hour", "note": "closed", "evidence": "it is closed now"},
        {"card_id": "c2", "status": "closed", "evidence": "I put a drip tray under it"},   # no closure cue
        {"card_id": "c2", "status": "open", "evidence": "not in the answer at all"},       # ungrounded evidence
    ]}
    updated, applied, rejected = guard.validate_interview(raw, cards, answers)
    by_id = {c["id"]: c for c in updated}
    assert by_id["c1"]["status"] == "closed"
    assert by_id["c1"]["needs_confirmation"] is False
    assert by_id["c1"]["action_taken"] == "watching every hour"
    assert len(by_id["c1"]["answers"]) == 1
    assert by_id["c2"]["status"] == "open"  # neither rejected update was applied
    reasons = sorted(r["reason"] for r in rejected)
    assert reasons == ["closed_without_clear_confirmation", "evidence_not_in_answer"]
    assert applied[0]["card_id"] == "c1"


def test_priority_order_open_high_first():
    cards = [
        {"id": "a", "status": "closed", "severity": "high", "confidence": 1.0},
        {"id": "b", "status": "monitoring", "severity": "high", "confidence": 1.0},
        {"id": "c", "status": "open", "severity": "low", "confidence": 1.0},
        {"id": "d", "status": "open", "severity": "high", "confidence": 0.5},
        {"id": "e", "status": "open", "severity": "high", "confidence": 0.9},
    ]
    assert [c["id"] for c in guard.priority_sorted(cards)] == ["e", "d", "c", "b", "a"]


def test_brief_validation_rejects_too_long_and_unknown_ids():
    cards = [{"id": "c1"}]
    ok = guard.validate_brief({"sentences": [{"card_id": "c1", "text": "First, check Press three for the hydraulic oil leak."}]}, cards)
    assert ok and ok["sentences"][0]["card_id"] == "c1"
    assert guard.validate_brief({"sentences": [{"card_id": "c1", "text": "word " * 100}]}, cards) is None
    bad_stub = guard.validate_brief({"sentences": [{"card_id": "zzz", "text": "First, check the press and keep the drip tray in place."}]}, cards)
    assert bad_stub["sentences"][0]["card_id"] is None


def test_quiz_correct_index_is_corrected_to_priority_card():
    cards = [
        {"id": "c1", "equipment": "Press 3", "symptom": "oil leak", "status": "open", "severity": "high", "confidence": 0.9},
        {"id": "c2", "equipment": "Conveyor 2", "symptom": "hot motor", "status": "monitoring", "severity": "medium", "confidence": 0.9},
    ]
    raw = {"question": "Line start is in 10 minutes. What do you check first?",
           "options": [{"text": "Conveyor motor", "card_id": "c2"}, {"text": "Oil leak on Press 3", "card_id": "c1"}, {"text": "Paperwork", "card_id": None}],
           "correct_index": 0, "explanation": "Press 3 leak."}
    quiz = guard.validate_quiz(raw, cards)
    assert quiz["correct_index"] == 1
    assert quiz["evidence_card_id"] == "c1"


def test_quiz_rejects_duplicate_options_and_missing_priority():
    cards = [{"id": "c1", "equipment": "Press 3", "symptom": "oil leak", "status": "open", "severity": "high", "confidence": 0.9}]
    dup = {"question": "What first?", "options": [{"text": "Same", "card_id": "c1"}, {"text": "same", "card_id": None}, {"text": "Other", "card_id": None}], "correct_index": 0, "explanation": "x"}
    assert guard.validate_quiz(dup, cards) is None
    no_priority = {"question": "What first?", "options": [{"text": "A", "card_id": "zz"}, {"text": "B", "card_id": None}, {"text": "C", "card_id": None}], "correct_index": 0, "explanation": "x"}
    assert guard.validate_quiz(no_priority, cards) is None


def test_fallback_quiz_and_brief_use_priority_card():
    cards = [
        {"id": "c1", "equipment": "Conveyor 2", "symptom": "hot motor", "status": "monitoring", "severity": "medium", "confidence": 0.9, "quote": "q1"},
        {"id": "c2", "equipment": "Press 3", "symptom": "oil leak", "status": "open", "severity": "high", "confidence": 0.9, "quote": "q2"},
    ]
    quiz = guard.fallback_quiz(cards)
    assert quiz["options"][quiz["correct_index"]]["card_id"] == "c2"
    assert len(quiz["options"]) == 3
    brief = guard.fallback_brief(cards)
    assert brief["sentences"][0]["card_id"] == "c2"
    assert "Press 3" in brief["sentences"][0]["text"]


def test_norm_equipment_handles_korean_and_english_number_words():
    assert guard.norm_equipment("Press 3") == "press3"
    assert guard.norm_equipment("press three") == "press3"
    assert guard.norm_equipment("3번 프레스") == "press3"
    assert guard.norm_equipment("삼 번 프레스") == "press3"
    assert guard.norm_equipment("Press number three") == "press3"
    assert guard.norm_equipment("Line A conveyor motor") == "conveyor"
    assert guard.norm_equipment("Forklift number two") == "forklift2"
    assert guard.norm_equipment("2번 프레스") == "press2"
    assert guard.norm_equipment(None) == ""


def test_cosine():
    assert guard.cosine([1, 0], [1, 0]) == 1.0
    assert guard.cosine([1, 0], [0, 1]) == 0.0
    assert guard.cosine([], [1]) == 0.0
