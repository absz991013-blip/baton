"""Pydantic response schemas handed to Gemini structured output."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

Status = Literal["open", "monitoring", "closed"]
Severity = Literal["low", "medium", "high"]
Kind = Literal[
    "leak", "noise", "vibration", "temperature", "electrical", "quality", "jam", "other"
]


class RawCard(BaseModel):
    equipment: Optional[str] = Field(default=None, description="Machine or equipment name exactly as spoken, e.g. 'Press 3'")
    station: Optional[str] = Field(default=None, description="Line, cell or area, e.g. 'Line A'")
    symptom: str = Field(description="Short neutral description of the issue or note, in the speaker's language")
    status: Status
    severity: Severity
    kind: Kind
    action_taken: Optional[str] = Field(default=None, description="What the speaker already did, or null")
    quote: str = Field(description="Word-for-word contiguous span copied from the transcript that supports this card")
    confidence: float = Field(description="0.0 to 1.0 confidence that this card is stated in the transcript")


class StructureResponse(BaseModel):
    has_handover: bool = Field(description="True only if the transcript contains real shift-handover content")
    cards: list[RawCard]


class RawQuestion(BaseModel):
    target_card_id: str = Field(description="Card id this question is about, e.g. c1")
    question: str = Field(description="Short question the next shift would ask the outgoing technician")


class QuestionsResponse(BaseModel):
    questions: list[RawQuestion]


class RawUpdate(BaseModel):
    card_id: str
    status: Optional[Status] = Field(default=None, description="New status only if the answer clearly states it")
    action_taken: Optional[str] = Field(default=None, description="Action the technician says was taken, or null")
    note: Optional[str] = Field(default=None, description="One-line summary of the answer")
    evidence: str = Field(description="Word-for-word span copied from the technician's answer that supports this update")


class InterviewResponse(BaseModel):
    updates: list[RawUpdate]


class BriefSentence(BaseModel):
    card_id: Optional[str] = Field(default=None, description="Card id this sentence is about, or null for a transition")
    text: str


class BriefScript(BaseModel):
    sentences: list[BriefSentence]


class QuizOption(BaseModel):
    text: str = Field(description="Answer option text, at most 14 words")
    card_id: Optional[str] = Field(default=None, description="Card id this option refers to, or null")


class QuizResponse(BaseModel):
    question: str = Field(description="Short scenario question asking what to check first")
    options: list[QuizOption] = Field(description="Exactly three options")
    correct_index: int = Field(description="Index (0-2) of the correct option")
    explanation: str = Field(description="One sentence quoting the card's own words")
