"""Shared fixtures and a deterministic FakeGemini for tests (no network)."""
from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.gemini import GeminiService  # noqa: E402

TRANSCRIPT = (
    "Press three has a hydraulic oil leak near the main cylinder. I put a drip tray under it, "
    "but it is still open. Conveyor two motor is running hot and I am monitoring it."
)


class FakeBudget:
    def snapshot(self):
        return {"llm": {"used": 0, "limit": 450}}


class FakeGemini(GeminiService):
    """Drop-in replacement for GeminiService. Extends it only to reuse the type."""

    def __init__(self, transcript: str = TRANSCRIPT):
        self._api_key = "fake"
        self._client = object()
        self.budget = FakeBudget()
        self.transcript = transcript
        self.calls: list[str] = []
        self.fail_transcribe = False
        self.grade_override = None  # force "correct" / "wrong" from Decision 2
        self.quiz_correct_index = 0  # deliberately wrong index to test validation

    @property
    def configured(self) -> bool:
        return True

    def transcribe(self, audio, mime_type):
        self.calls.append("transcribe")
        if self.fail_transcribe:
            raise RuntimeError("boom")
        return self.transcript, "gemini-transcribe-1", 12

    def structure(self, transcript):
        self.calls.append("structure")
        if "football" in transcript.lower():
            return {"has_handover": False, "cards": []}, "gemini-3.5-flash-lite", 20
        return {
            "has_handover": True,
            "cards": [
                {
                    "equipment": "Press three", "station": None,
                    "symptom": "Hydraulic oil leak near the main cylinder",
                    "status": "open", "severity": "high", "kind": "leak",
                    "action_taken": "put a drip tray under it",
                    "quote": "Press three has a hydraulic oil leak near the main cylinder. I put a drip tray under it, but it is still open.",
                    "confidence": 0.95,
                },
                {
                    "equipment": "Conveyor two motor", "station": None,
                    "symptom": "Motor is running hot",
                    "status": "monitoring", "severity": "medium", "kind": "temperature",
                    "action_taken": None,
                    "quote": "Conveyor two motor is running hot and I am monitoring it.",
                    "confidence": 0.9,
                },
                {
                    "equipment": "Press nine", "station": None,
                    "symptom": "Fabricated card",
                    "status": "open", "severity": "high", "kind": "other",
                    "action_taken": None,
                    "quote": "Press nine is on fire right now.",
                    "confidence": 0.99,
                },
            ],
        }, "gemini-3.5-flash-lite", 30

    def questions(self, transcript, cards_json):
        self.calls.append("questions")
        return {"questions": [
            {"target_card_id": "c2", "question": "What is the conveyor motor doing now?"},
            {"target_card_id": "c99", "question": "This question points at a ghost card."},
        ]}, "gemini-3.5-flash-lite", 15

    def interview(self, cards_json, qa_json):
        self.calls.append("interview")
        # Try to close c2 with evidence from the answer, plus one hallucinated update.
        return {"updates": [
            {"card_id": "c2", "status": "closed", "action_taken": "watching it every hour", "note": "Now closed",
             "evidence": "No, it is closed now."},
            {"card_id": "c1", "status": "closed", "evidence": "this sentence is not in the answer"},
        ]}, "gemini-3.5-flash-lite", 18

    def brief_script(self, cards_json):
        self.calls.append("brief_script")
        return {"sentences": [
            {"card_id": "c1", "text": "First, check Press three for a hydraulic oil leak and keep the drip tray in place."},
            {"card_id": "c2", "text": "Next, check Conveyor two motor which is running hot and being monitored."},
        ]}, "gemini-3.5-flash-lite", 25

    def quiz(self, cards_json, priority_card_id):
        self.calls.append("quiz")
        # Options: index 0 is the monitoring card, index 1 is the priority card.
        return {"question": "Line start is in ten minutes. What do you check first?",
                "options": [
                    {"text": "Conveyor two motor temperature", "card_id": "c2"},
                    {"text": "Hydraulic oil leak on Press three", "card_id": "c1"},
                    {"text": "Finish the shift paperwork", "card_id": None},
                ],
                "correct_index": self.quiz_correct_index,
                "explanation": "Press three has an open hydraulic oil leak."}, "gemini-3.5-flash-lite", 22

    def grade_answer(self, input_text, criteria, instructions):
        self.calls.append("grade_answer")
        correct_letter = criteria["correct"].split("option ")[1][0]
        answered = input_text.split("The technician answered: ")[1][0]
        choice = "correct" if answered == correct_letter else "wrong"
        if self.grade_override:
            choice = self.grade_override
        return {"choice": choice, "confidence": 0.93}, "gemini-decision-2", 9

    def embed(self, texts):
        self.calls.append("embed")
        vecs = []
        for t in texts:
            tl = t.lower()
            if ("press" in tl or "프레스" in tl) and ("leak" in tl or "누유" in tl or "oil" in tl):
                vecs.append([1.0, 0.0, 0.0])
            elif "conveyor" in tl or "컨베이어" in tl:
                vecs.append([0.0, 1.0, 0.0])
            else:
                vecs.append([0.0, 0.0, 1.0])
        return vecs, "gemini-embedding-2", 5

    def tts(self, text):
        self.calls.append("tts")
        return b"RIFF____WAVEfake-audio-bytes", "gemini-3.8-flash-tts", 40


@pytest.fixture
def fake_service():
    return FakeGemini()
