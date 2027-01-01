"""BATON ritual pipeline: transcript -> guarded cards -> interview -> brief -> quiz -> recurrence.

Each step pairs a Gemini call with a deterministic validation or fallback so the
ritual still completes when a model is busy, and never keeps a card the
transcript cannot support.
"""
from __future__ import annotations

import json
from typing import Any, Optional

from . import config, guard
from .gemini import GeminiService, ModelUnavailable, QuotaError


def _json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def build_cards(svc: GeminiService, transcript: str) -> dict:
    """STRUCTURE: transcript -> guarded cards + dropped items."""
    raw, model, ms = svc.structure(transcript)
    result = guard.validate_structure(raw if isinstance(raw, dict) else {}, transcript)
    result["meta"] = {"model": model, "ms": ms, "task": "structure"}
    return result


def build_questions(svc: GeminiService, transcript: str, cards: list[dict]) -> dict:
    """INTERVIEW: questions the next shift would ask, up to 3."""
    if not cards:
        return {"questions": [], "meta": {"model": None, "ms": 0, "task": "questions"}}
    public_cards = [_public_card(c) for c in cards]
    raw, model, ms = svc.questions(transcript, _json(public_cards))
    questions = guard.validate_questions(raw if isinstance(raw, dict) else {}, cards)
    return {"questions": questions, "meta": {"model": model, "ms": ms, "task": "questions"}}


def apply_interview(svc: GeminiService, transcript: str, cards: list[dict], qa: list[dict]) -> dict:
    """INTERVIEW answers -> grounded card updates."""
    clean_qa = []
    for item in qa:
        answer = (item.get("answer") or "").strip()
        if not answer:
            continue
        clean_qa.append({
            "question_id": item.get("question_id"),
            "target_card_id": item.get("target_card_id"),
            "question": item.get("question", ""),
            "answer": answer[:500],
        })
    if not clean_qa:
        return {"cards": cards, "applied": [], "rejected": [], "meta": {"model": None, "ms": 0, "task": "interview"}}

    by_id = {c["id"]: c for c in cards}
    for a in clean_qa:
        if a["target_card_id"] not in by_id:
            # Attach stray answers to the first card so nothing is silently lost.
            a["target_card_id"] = cards[0]["id"] if cards else None
    qa_payload = [
        {"question": a["question"], "target_card_id": a["target_card_id"], "answer": a["answer"]}
        for a in clean_qa
    ]
    raw, model, ms = svc.interview(_json([_public_card(c) for c in cards]), _json(qa_payload))
    updated, applied, rejected = guard.validate_interview(raw if isinstance(raw, dict) else {}, cards, clean_qa)
    return {
        "cards": updated,
        "applied": applied,
        "rejected": rejected,
        "qa": clean_qa,
        "meta": {"model": model, "ms": ms, "task": "interview"},
    }


def build_brief(svc: GeminiService, cards: list[dict], with_audio: bool = True) -> dict:
    """RECEIVE: 20-30s spoken briefing script + TTS audio."""
    meta: dict[str, Any] = {"task": "brief"}
    script: Optional[dict] = None
    model = None
    ms = 0
    if not cards:
        script = {"sentences": [{"card_id": None, "text": "No open items were handed over this shift."}],
                  "voice_text": "No open items were handed over this shift."}
    else:
        try:
            raw, model, ms = svc.brief_script(_json([_public_card(c) for c in cards]))
            script = guard.validate_brief(raw if isinstance(raw, dict) else {}, cards)
        except (ModelUnavailable, QuotaError) as exc:
            meta["llm_error"] = str(exc)[:200]
            script = None
    if script is None:
        script = guard.fallback_brief(cards)
        model = model or "deterministic"
    meta.update({"model": model, "ms": ms})

    audio = None
    if with_audio:
        try:
            audio, tts_model, tts_ms = svc.tts(script["voice_text"])
            meta.update({"tts_model": tts_model, "tts_ms": tts_ms})
        except (ModelUnavailable, QuotaError) as exc:
            meta["tts_error"] = str(exc)[:200]
            meta.update({"tts_model": None, "tts_ms": 0})
    return {"script": script, "audio": audio, "voice": config.TTS_VOICE, "meta": meta}


def build_quiz(svc: GeminiService, cards: list[dict]) -> dict:
    """READ-BACK: one scenario quiz, validated against the priority card."""
    if not cards:
        return {"quiz": None, "meta": {"model": None, "ms": 0, "task": "quiz"}}
    priority = guard.priority_sorted(cards)[0]
    quiz = None
    model = None
    ms = 0
    try:
        raw, model, ms = svc.quiz(_json([_public_card(c) for c in cards]), priority["id"])
        quiz = guard.validate_quiz(raw if isinstance(raw, dict) else {}, cards)
    except (ModelUnavailable, QuotaError):
        quiz = None
    if quiz is None:
        quiz = guard.fallback_quiz(cards)
        model = model or "deterministic"
    return {"quiz": quiz, "meta": {"model": model, "ms": ms, "task": "quiz"}}


def _letter(i: int) -> str:
    return "ABC"[i] if 0 <= i < 3 else "?"


def grade_quiz(svc: GeminiService, quiz: dict, selected_index: int) -> dict:
    """Grade the read-back answer with Gemini Decision 2 (deterministic key as the safety net)."""
    options = quiz["options"]
    correct_index = quiz["correct_index"]
    selected_index = max(0, min(len(options) - 1, int(selected_index)))
    key_correct = selected_index == correct_index
    correct_opt = options[correct_index]
    chosen_opt = options[selected_index]
    evidence_card_id = quiz.get("evidence_card_id") or correct_opt.get("card_id")

    input_text = (
        f"Quiz question: {quiz['question']}\n"
        + "\n".join(f"{_letter(i)}) {o['text']}" for i, o in enumerate(options))
        + f"\nThe technician answered: {_letter(selected_index)}) {chosen_opt['text']}"
    )
    criteria = {
        "correct": f"The technician chose option {_letter(correct_index)}: {correct_opt['text']}",
        "wrong": "The technician chose any other option, which is not the priority item on the baton card.",
    }
    instructions = (
        "Decide whether the technician's answer matches the correct option. The correct option is the "
        "priority item from the handover cards: " + (quiz.get("explanation") or "")[:160]
    )
    grader = "deterministic"
    model = None
    ms = 0
    confidence: Optional[float] = None
    agreement: Optional[bool] = None
    try:
        res, model, ms = svc.grade_answer(input_text, criteria, instructions)
        choice = res.get("choice")
        if choice in ("correct", "wrong"):
            model_correct = choice == "correct"
            grader = model
            confidence = round(float(res.get("confidence") or 0.0), 3)
            agreement = model_correct == key_correct
            final_correct = model_correct if agreement else key_correct
        else:
            final_correct = key_correct
    except (ModelUnavailable, QuotaError):
        final_correct = key_correct

    if final_correct:
        feedback = "Correct. " + (quiz.get("explanation") or "")
    else:
        feedback = "That is not the first thing to check — the card below is where the answer comes from."
    return {
        "correct": bool(final_correct),
        "feedback": feedback.strip(),
        "evidence_card_id": evidence_card_id,
        "evidence_quote": None,  # filled by caller from the card
        "confidence": confidence,
        "grader": grader,
        "grader_agreement": agreement,
        "latency_ms": ms,
    }


def _card_text(card: dict) -> str:
    parts = [
        card.get("equipment") or "unknown equipment",
        card.get("kind") or "",
        card.get("symptom") or "",
    ]
    return " | ".join(p for p in parts if p)


def find_recurrence(
    svc: GeminiService,
    cards: list[dict],
    history_shifts: list[dict],
    recent_cards: Optional[list[dict]] = None,
) -> dict:
    """RECURRENCE RADAR: compare this shift's cards with earlier shifts via embeddings."""
    meta: dict[str, Any] = {"task": "recurrence", "model": None, "ms": 0}
    if not cards:
        return {"alerts": [], "meta": meta}

    refs: list[dict] = []
    for shift in history_shifts:
        for card in shift.get("cards", []):
            refs.append({
                "shift": shift.get("label") or shift.get("id") or "earlier shift",
                "equipment": card.get("equipment"),
                "kind": card.get("kind"),
                "symptom": card.get("symptom") or "",
                "quote": card.get("quote") or card.get("symptom") or "",
                "text": _card_text(card),
            })
    for rc in (recent_cards or []):
        refs.append({
            "shift": rc.get("shift") or "recent session",
            "equipment": rc.get("equipment"),
            "kind": rc.get("kind"),
            "symptom": rc.get("symptom") or "",
            "quote": rc.get("quote") or rc.get("symptom") or "",
            "text": _card_text(rc),
        })
    if not refs:
        return {"alerts": [], "meta": meta}

    new_texts = [_card_text(c) for c in cards]
    ref_texts = [r["text"] for r in refs]
    vectors: Optional[list[list[float]]] = None
    try:
        vectors, model, ms = svc.embed(new_texts + ref_texts)
        meta.update({"model": model, "ms": ms})
    except (ModelUnavailable, QuotaError) as exc:
        meta["error"] = str(exc)[:160]

    alerts: list[dict] = []
    for i, card in enumerate(cards):
        eq_new = guard.norm_equipment(card.get("equipment"))
        best_by_shift: dict[str, dict] = {}
        for j, ref in enumerate(refs):
            if vectors and len(vectors) == len(cards) + len(refs):
                sim = guard.cosine(vectors[i], vectors[len(cards) + j])
            else:
                sim = guard.lexical_similarity(new_texts[i], ref["text"])
            eq_ref = guard.norm_equipment(ref.get("equipment"))
            if eq_new and eq_ref:
                if eq_new != eq_ref:
                    continue
                threshold = config.RECURRENCE_THRESHOLD if vectors else 0.5
            else:
                threshold = config.RECURRENCE_SYMPTOM_ONLY_THRESHOLD if vectors else 0.7
            kind_new = (card.get("kind") or "").lower()
            kind_ref = (ref.get("kind") or "").lower()
            if vectors and kind_new and kind_ref and kind_new != kind_ref:
                threshold = max(threshold, 0.90)
            if sim < threshold:
                continue
            prev = best_by_shift.get(ref["shift"])
            if prev is None or sim > prev["similarity"]:
                best_by_shift[ref["shift"]] = {
                    "shift": ref["shift"],
                    "quote": ref["quote"],
                    "similarity": round(float(sim), 3),
                }
        if best_by_shift:
            evidence = sorted(best_by_shift.values(), key=lambda e: -e["similarity"])
            shifts_in_row = 1 + len(evidence)
            alerts.append({
                "card_id": card["id"],
                "equipment": card.get("equipment") or "Same issue",
                "symptom": card.get("symptom"),
                "shifts_in_row": shifts_in_row,
                "max_similarity": evidence[0]["similarity"],
                "evidence": evidence[:5],
            })
    alerts.sort(key=lambda a: (-a["shifts_in_row"], -a["max_similarity"]))
    return {"alerts": alerts, "meta": meta}


def _public_card(card: dict) -> dict:
    """Card view passed into prompts (no interview metadata needed)."""
    keys = ("id", "equipment", "station", "symptom", "status", "severity", "kind", "action_taken", "quote")
    return {k: card.get(k) for k in keys}
