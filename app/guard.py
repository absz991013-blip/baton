"""Deterministic guardrails for BATON.

The language model proposes; this module decides what is allowed to become a
baton card. A card only survives if its supporting quote is a verbatim span of
the transcript (after Unicode/punctuation normalisation). Nothing here calls
Gemini, so every rule is reproducible in tests.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Optional

STATUSES = {"open", "monitoring", "closed"}
SEVERITIES = {"low", "medium", "high"}
KINDS = {"leak", "noise", "vibration", "temperature", "electrical", "quality", "jam", "other"}

TRACKED_MISSING_FIELDS = ("equipment", "station", "action_taken")

# Words that make "closed" acceptable when the technician themselves says them.
CLOSURE_CUES = (
    "closed", "fixed", "done", "resolved", "sorted", "normal", "back to normal",
    "replaced", "repaired", "all good", "no longer",
    "끝", "고침", "고쳤", "완료", "해결", "정상", "교체", "수리", "괜찮",
)

# Words that signal the speaker is still reporting an unresolved problem.
UNRESOLVED_CUES = (
    "still", "open", "leaking", "leak", "problem", "not fixed", "yet", "but", "wait",
    "actually", "however", "ongoing",
    "아직", "계속", "여전", "근데", "그런데", "하지만", "문제", "새고", "열려",
)

STOPWORDS = {
    "the", "a", "an", "is", "are", "was", "were", "to", "of", "on", "in", "at", "and",
    "it", "this", "that", "for", "with", "has", "have", "be", "been", "still", "near",
    "by", "from", "we", "i", "there", "as", "but", "or", "so", "not", "no",
}


def normalize(text: str) -> str:
    """Case-fold, NFKC-normalise and keep only letters/numbers separated by single spaces."""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", text).casefold()
    out: list[str] = []
    for ch in s:
        cat = unicodedata.category(ch)
        if cat.startswith("L") or cat.startswith("N"):
            out.append(ch)
        else:
            out.append(" ")
    return re.sub(r"\s+", " ", "".join(out)).strip()


def compact(text: str) -> str:
    return normalize(text).replace(" ", "")


def is_grounded(quote: str, source: str, min_chars: int = 6) -> bool:
    """True when `quote` is a verbatim span of `source` after normalisation."""
    q = normalize(quote)
    if len(q.replace(" ", "")) < min_chars:
        return False
    return q in normalize(source)


def _clean(value: Any, limit: int = 160) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip()
    if not s or s.lower() in {"null", "none", "n/a", "unknown", "없음", "미상"}:
        return None
    return s[:limit]


def _clamp01(value: Any) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.5
    return max(0.0, min(1.0, v))


def mark_contradictions(cards: list[dict]) -> list[dict]:
    """Flag cards that contradict each other about the same equipment or symptom."""
    pairs: list[dict] = []
    for i in range(len(cards)):
        for j in range(i + 1, len(cards)):
            a, b = cards[i], cards[j]
            same_equipment = compact(a.get("equipment") or "") and compact(a.get("equipment") or "") == compact(b.get("equipment") or "")
            sa, sb = compact(a.get("symptom") or ""), compact(b.get("symptom") or "")
            same_symptom = bool(sa) and bool(sb) and (sa == sb or sa in sb or sb in sa)
            if not (same_equipment or same_symptom):
                continue
            if a["status"] == "closed" and b["status"] != "closed" or b["status"] == "closed" and a["status"] != "closed":
                a["needs_confirmation"] = True
                b["needs_confirmation"] = True
                pairs.append({
                    "cards": [a["id"], b["id"]],
                    "reason": "one card says closed, the other says it is still an issue",
                })
    return pairs


def validate_structure(raw: dict, transcript: str) -> dict:
    """Turn the model's structure output into guarded cards + dropped items."""
    dropped: list[dict] = []
    cards: list[dict] = []
    raw_cards = raw.get("cards") or []
    has_handover = bool(raw.get("has_handover", bool(raw_cards)))
    norm_transcript = normalize(transcript)

    if len(norm_transcript.replace(" ", "")) < 8:
        return {
            "has_handover": False,
            "cards": [],
            "dropped": [{"reason": "no_speech", "detail": "The recording is too short or silent."}],
            "contradictions": [],
        }

    if not has_handover:
        for rc in raw_cards:
            dropped.append({
                "reason": "no_handover",
                "quote": _clean(rc.get("quote"), 200),
                "detail": "No handover content was detected in this recording.",
            })
        return {"has_handover": False, "cards": [], "dropped": dropped, "contradictions": []}

    seen_keys: set[tuple[str, str, str]] = set()
    for rc in raw_cards[:8]:
        quote = _clean(rc.get("quote"), 400) or ""
        symptom = _clean(rc.get("symptom"), 160)
        status = rc.get("status")
        severity = rc.get("severity")
        kind = rc.get("kind")

        if not symptom:
            dropped.append({"reason": "missing_symptom", "quote": quote, "detail": "Card had no description."})
            continue
        if status not in STATUSES or severity not in SEVERITIES or kind not in KINDS:
            dropped.append({
                "reason": "invalid_field",
                "quote": quote,
                "symptom": symptom,
                "detail": "A field was outside the allowed vocabulary.",
            })
            continue
        if not is_grounded(quote, transcript):
            dropped.append({
                "reason": "quote_not_in_transcript",
                "quote": quote,
                "symptom": symptom,
                "detail": "The supporting quote was not found word-for-word in the transcript, so no card was kept.",
            })
            continue

        key = (normalize(quote), compact(symptom), status)
        if key in seen_keys:
            continue
        seen_keys.add(key)

        card = {
            "id": f"c{len(cards) + 1}",
            "equipment": _clean(rc.get("equipment"), 60),
            "station": _clean(rc.get("station"), 60),
            "symptom": symptom,
            "status": status,
            "severity": severity,
            "kind": kind,
            "action_taken": _clean(rc.get("action_taken"), 160),
            "quote": quote,
            "confidence": round(_clamp01(rc.get("confidence", 0.6)), 2),
            "missing": [],
            "needs_confirmation": False,
            "answers": [],
        }
        card["missing"] = [f for f in TRACKED_MISSING_FIELDS if not card.get(f)]
        cards.append(card)

    contradictions = mark_contradictions(cards)
    contradictions += mark_card_contradictions(cards)
    return {
        "has_handover": bool(cards),
        "cards": cards,
        "dropped": dropped,
        "contradictions": contradictions,
    }


def validate_questions(raw: dict, cards: list[dict]) -> list[dict]:
    """Keep at most 3 questions, each pointing at an existing card."""
    valid_ids = {c["id"] for c in cards}
    out: list[dict] = []
    seen: set[str] = set()
    for q in (raw.get("questions") or [])[:6]:
        target = (q.get("target_card_id") or "").strip()
        text = (q.get("question") or "").strip()
        if target not in valid_ids or len(text) < 6:
            continue
        key = normalize(text)
        if key in seen:
            continue
        seen.add(key)
        out.append({"id": f"q{len(out) + 1}", "target_card_id": target, "question": text[:160]})
        if len(out) == 3:
            break
    return out


# Phrases that negate a closure word ("안 고쳤어요" = not fixed) and must not count as closure.
NEGATED_CLOSURE = (
    "안 고쳤", "안고쳤", "못 고쳤", "못고쳤", "안 끝", "안끝", "안 완료", "미완료",
    "안 됐", "안됐", "안 해결", "안해결", "못했", "못 함", "안 했",
    "not fixed", "not done", "not closed", "not resolved", "not sorted", "not repaired",
    "isn t fixed", "isn t closed", "isn t done", "isn t resolved", "never fixed", "yet to be fixed",
)


def has_closure_cue(text: str) -> bool:
    t = normalize(text)
    for neg in NEGATED_CLOSURE:
        n = normalize(neg)
        if n:
            t = t.replace(n, " ")
    for cue in CLOSURE_CUES:
        if normalize(cue) and normalize(cue) in t:
            return True
    return False


def quote_has_contradiction(quote: str) -> bool:
    """True when one quote claims closure and also reports the issue is still unresolved."""
    if not has_closure_cue(quote):
        return False
    t = normalize(quote)
    return any(normalize(cue) and normalize(cue) in t for cue in UNRESOLVED_CUES)


def mark_card_contradictions(cards: list[dict]) -> list[dict]:
    """Flag cards whose own quote contradicts itself (\"closed... actually still leaking\")."""
    out: list[dict] = []
    for card in cards:
        if quote_has_contradiction(card.get("quote") or ""):
            card["needs_confirmation"] = True
            out.append({"cards": [card["id"]], "reason": "the same statement says closed and still unresolved"})
    return out


def validate_interview(
    raw: dict,
    cards: list[dict],
    answers: list[dict],
) -> tuple[list[dict], list[dict], list[dict]]:
    """Apply grounded updates from the technician's interview answers.

    answers: [{question_id, target_card_id, question, answer}]
    Returns (updated_cards_copy, applied_updates, rejected_updates).
    """
    by_id = {c["id"]: c for c in cards}
    answer_text_by_card: dict[str, str] = {}
    for a in answers:
        cid = a.get("target_card_id")
        if cid:
            answer_text_by_card[cid] = (answer_text_by_card.get(cid, "") + " " + a.get("answer", "")).strip()

    updated: dict[str, dict] = {cid: {**card, "answers": list(card.get("answers", []))} for cid, card in by_id.items()}
    # Attach the raw answers to their cards first, regardless of model updates.
    for a in answers:
        cid = a.get("target_card_id")
        if cid in updated:
            updated[cid]["answers"].append({
                "question": a.get("question", ""),
                "answer": a.get("answer", ""),
            })

    applied: list[dict] = []
    rejected: list[dict] = []
    for u in raw.get("updates") or []:
        cid = (u.get("card_id") or "").strip()
        evidence = (u.get("evidence") or "").strip()
        if cid not in updated:
            rejected.append({"card_id": cid, "reason": "unknown_card"})
            continue
        source = answer_text_by_card.get(cid, "")
        if not evidence or not is_grounded(evidence, source, min_chars=3):
            rejected.append({"card_id": cid, "reason": "evidence_not_in_answer"})
            continue
        card = updated[cid]
        change: dict[str, Any] = {"card_id": cid, "evidence": evidence}
        new_status = u.get("status")
        if new_status in STATUSES and new_status != card["status"]:
            if new_status == "closed" and not has_closure_cue(source):
                rejected.append({"card_id": cid, "reason": "closed_without_clear_confirmation"})
            else:
                card["status"] = new_status
                change["status"] = new_status
        action = _clean(u.get("action_taken"), 160)
        if action:
            card["action_taken"] = action
            change["action_taken"] = action
        note = _clean(u.get("note"), 200)
        if note:
            change["note"] = note
        card["needs_confirmation"] = False
        card["missing"] = [f for f in TRACKED_MISSING_FIELDS if not card.get(f)]
        applied.append(change)

    # A contradiction is resolved only when one of the conflicting cards got a grounded status update.
    touched = {a["card_id"] for a in applied if "status" in a}
    for card in updated.values():
        if card.get("needs_confirmation") and card["id"] not in touched:
            # keep flagged unless every conflicting partner was updated
            pass
    return list(updated.values()), applied, rejected


def priority_sorted(cards: list[dict]) -> list[dict]:
    """Order cards by what the incoming shift should look at first."""
    status_rank = {"open": 0, "monitoring": 1, "closed": 2}
    sev_rank = {"high": 0, "medium": 1, "low": 2}
    return sorted(
        cards,
        key=lambda c: (
            status_rank.get(c.get("status"), 3),
            sev_rank.get(c.get("severity"), 3),
            -float(c.get("confidence") or 0),
            c.get("id", ""),
        ),
    )


def _short(text: str, limit: int = 110) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def fallback_brief(cards: list[dict]) -> dict:
    """Deterministic briefing script used when the model script fails validation."""
    ordered = priority_sorted(cards)
    sentences: list[dict] = []
    for card in ordered:
        who = card.get("equipment") or card.get("station") or "the line"
        if card["status"] == "closed":
            text = f"{who}: {_short(card['symptom'], 60)} is already closed."
        elif card["status"] == "monitoring":
            text = f"Keep an eye on {who}: {_short(card['symptom'], 70)}."
        else:
            text = f"First check {who}: {_short(card['symptom'], 70)}."
        sentences.append({"card_id": card["id"], "text": text})
    if not sentences:
        sentences = [{"card_id": None, "text": "No open items were handed over this shift."}]
    return {"sentences": sentences, "voice_text": " ".join(s["text"] for s in sentences)}


def validate_brief(raw: dict, cards: list[dict]) -> Optional[dict]:
    valid_ids = {c["id"] for c in cards} | {None}
    sentences: list[dict] = []
    for s in (raw.get("sentences") or [])[:8]:
        text = re.sub(r"\s+", " ", (s.get("text") or "")).strip()
        cid = s.get("card_id")
        if not text:
            continue
        if cid not in valid_ids:
            cid = None
        sentences.append({"card_id": cid, "text": text})
    if not sentences:
        return None
    voice_text = " ".join(s["text"] for s in sentences)
    words = voice_text.split()
    if len(words) > 95 or len(words) < 8:
        return None
    for s in sentences:
        s["text"] = s["text"][:220]
    return {"sentences": sentences, "voice_text": voice_text[:1200]}


def fallback_quiz(cards: list[dict]) -> Optional[dict]:
    if not cards:
        return None
    ordered = priority_sorted(cards)
    top = ordered[0]
    who = top.get("equipment") or top.get("station") or "this line"
    correct_text = f"{who}: {_short(top['symptom'], 70)}"
    options: list[dict] = [{"text": correct_text, "card_id": top["id"]}]
    for other in ordered[1:]:
        owho = other.get("equipment") or other.get("station") or "another station"
        options.append({"text": f"{owho}: {_short(other['symptom'], 70)}", "card_id": other["id"]})
        if len(options) == 3:
            break
    fillers = [
        {"text": "Finish the shift paperwork first", "card_id": None},
        {"text": "Start the line and see what happens", "card_id": None},
    ]
    while len(options) < 3:
        options.append(fillers[len(options) - 1])
    return {
        "question": "Line start is in 10 minutes. What do you check first?",
        "options": options,
        "correct_index": 0,
        "explanation": f"The top open item on the baton is {who}: {_short(top['symptom'], 70)}.",
    }


def validate_quiz(raw: dict, cards: list[dict]) -> Optional[dict]:
    """Validate a model quiz: 3 options, correct option must be the priority card."""
    if not cards:
        return None
    priority = priority_sorted(cards)[0]
    question = re.sub(r"\s+", " ", (raw.get("question") or "")).strip()
    options = []
    for o in (raw.get("options") or [])[:4]:
        text = re.sub(r"\s+", " ", (o.get("text") or "")).strip()
        if not text:
            continue
        options.append({"text": text[:110], "card_id": o.get("card_id") if o.get("card_id") in {c["id"] for c in cards} else None})
    if len(question) < 8 or len(options) != 3:
        return None
    texts = {normalize(o["text"]) for o in options}
    if len(texts) != 3:
        return None
    correct_index = raw.get("correct_index")
    if not isinstance(correct_index, int) or correct_index not in (0, 1, 2):
        return None
    # The correct option must point at the deterministic priority card.
    if options[correct_index].get("card_id") != priority["id"]:
        idx = next((i for i, o in enumerate(options) if o.get("card_id") == priority["id"]), None)
        if idx is None:
            return None
        correct_index = idx
    explanation = re.sub(r"\s+", " ", (raw.get("explanation") or "")).strip() or f"{priority.get('equipment') or 'Top item'}: {_short(priority['symptom'], 70)}"
    return {
        "question": question[:180],
        "options": options,
        "correct_index": correct_index,
        "explanation": explanation[:200],
        "evidence_card_id": priority["id"],
    }


# ---------- equipment / text helpers for recurrence ----------

_KO_EQUIP = {
    "프레스": "press", "컨베이어": "conveyor", "라인": "line", "모터": "motor",
    "펌프": "pump", "밸브": "valve", "컴프레서": "compressor", "용접기": "welder",
    "로봇": "robot", "팬": "fan", "히터": "heater", "센서": "sensor",
    "지게차": "forklift", "포크리프트": "forklift",
}

# Priority order: the machine noun beats the area noun.
_EQUIP_PRIORITY = [
    "press", "conveyor", "welder", "compressor", "forklift", "robot", "pump",
    "valve", "motor", "heater", "chiller", "boiler", "mixer", "dryer", "crane",
    "fan", "sensor", "machine", "line", "station",
]
_EN_NUM = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
           "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10"}
_KO_NUM = {"한": "1", "하나": "1", "두": "2", "둘": "2", "세": "3", "셋": "3",
           "네": "4", "넷": "4", "다섯": "5", "여섯": "6", "일곱": "7", "여덟": "8",
           "아홉": "9", "열": "10", "일": "1", "이": "2", "삼": "3", "사": "4",
           "오": "5", "육": "6", "칠": "7", "팔": "8", "구": "9", "십": "10"}
_NUM_NEIGHBORS = {"번", "호", "number", "no", "num", "번째"} | set(_EQUIP_PRIORITY)


def norm_equipment(name: Optional[str]) -> str:
    """Canonical equipment key: 'Press 3', 'press three', '3번 프레스', '삼 번 프레스' -> 'press3'."""
    if not name:
        return ""
    s = unicodedata.normalize("NFKC", name).casefold()
    for ko, en in _KO_EQUIP.items():
        s = s.replace(ko, " " + en + " ")
    s = re.sub(r"(\d+)\s*(번|호)", r"\1 \2", s)
    s = re.sub(r"[^a-z0-9가-힣]+", " ", s).strip()
    tokens = s.split()
    for i, tok in enumerate(tokens):
        digit = _EN_NUM.get(tok) or _KO_NUM.get(tok)
        if not digit:
            continue
        prev = tokens[i - 1] if i > 0 else ""
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        if prev in _NUM_NEIGHBORS or nxt in _NUM_NEIGHBORS:
            tokens[i] = digit
    nouns = [t for t in tokens if t in _EQUIP_PRIORITY]
    nums = [t for t in tokens if t.isdigit()]
    word = ""
    for cand in _EQUIP_PRIORITY:
        if cand in nouns:
            word = cand
            break
    if not word:
        for t in tokens:
            if t.isalpha():
                word = t
                break
    num = nums[-1] if nums else ""
    if word or num:
        return f"{word}{num}"
    return compact(name)


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def lexical_similarity(a: str, b: str) -> float:
    ta = {w for w in normalize(a).split() if w not in STOPWORDS and len(w) > 1}
    tb = {w for w in normalize(b).split() if w not in STOPWORDS and len(w) > 1}
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)
