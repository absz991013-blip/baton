"""In-memory session store, seed shift history and cached sample rituals."""
from __future__ import annotations

import copy
import json
import os
import threading
import time
import uuid
from typing import Any, Optional

from . import config

SESSION_TTL_S = 2 * 3600
MAX_SESSIONS = 200


class SessionStore:
    def __init__(self):
        self._sessions: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._recent_cards: list[dict] = []

    def create(self, **fields: Any) -> dict:
        sid = uuid.uuid4().hex[:12]
        now = time.time()
        session = {"id": sid, "created": now, **fields}
        with self._lock:
            self._sessions[sid] = session
            self._evict()
        return session

    def get(self, sid: str) -> Optional[dict]:
        with self._lock:
            s = self._sessions.get(sid)
            if s is None:
                return None
            if time.time() - s["created"] > SESSION_TTL_S:
                self._sessions.pop(sid, None)
                return None
            return s

    def _evict(self) -> None:
        now = time.time()
        stale = [k for k, v in self._sessions.items() if now - v["created"] > SESSION_TTL_S]
        for k in stale:
            self._sessions.pop(k, None)
        while len(self._sessions) > MAX_SESSIONS:
            oldest = min(self._sessions.items(), key=lambda kv: kv[1]["created"])[0]
            self._sessions.pop(oldest, None)

    def add_recent_cards(self, cards: list[dict], shift: str) -> None:
        with self._lock:
            for c in cards:
                self._recent_cards.append({
                    "shift": shift,
                    "equipment": c.get("equipment"),
                    "kind": c.get("kind"),
                    "symptom": c.get("symptom"),
                    "quote": c.get("quote"),
                })
            if len(self._recent_cards) > config.RECENT_SESSION_CARD_LIMIT:
                self._recent_cards = self._recent_cards[-config.RECENT_SESSION_CARD_LIMIT:]

    def recent_cards(self) -> list[dict]:
        with self._lock:
            return list(self._recent_cards)

    def count(self) -> int:
        with self._lock:
            return len(self._sessions)


def load_history() -> list[dict]:
    path = os.path.join(config.data_dir(), "shift_history.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        shifts = data.get("shifts", [])
        return sorted(shifts, key=lambda s: s.get("order", 0))
    except (OSError, ValueError):
        return []


class SampleStore:
    """Cached results of real Gemini runs over bundled synthetic recordings."""

    def __init__(self):
        self._samples: dict[str, dict] = {}
        self._order: list[str] = []
        self._load()

    def _load(self) -> None:
        index_path = os.path.join(config.data_dir(), "samples", "index.json")
        try:
            with open(index_path, "r", encoding="utf-8") as f:
                index = json.load(f)
        except (OSError, ValueError):
            return
        for item in index.get("samples", []):
            sid = item.get("id")
            path = os.path.join(config.data_dir(), "samples", f"{sid}.json")
            try:
                with open(path, "r", encoding="utf-8") as f:
                    payload = json.load(f)
            except (OSError, ValueError):
                continue
            payload.setdefault("id", sid)
            payload["title"] = item.get("title", payload.get("title", sid))
            payload["blurb"] = item.get("blurb", payload.get("blurb", ""))
            payload["audio_url"] = item.get("audio_url", payload.get("audio_url", f"/samples/{sid}.mp3"))
            self._samples[sid] = payload
            self._order.append(sid)

    def list_public(self) -> list[dict]:
        out = []
        for sid in self._order:
            s = self._samples[sid]
            out.append({
                "id": sid,
                "title": s["title"],
                "blurb": s["blurb"],
                "audio_url": s["audio_url"],
                "cards": len((s.get("cards_after") or s.get("structure", {}).get("cards") or [])),
                "seconds": s.get("audio_seconds"),
            })
        return out

    def get(self, sid: str) -> Optional[dict]:
        s = self._samples.get(sid)
        return copy.deepcopy(s) if s else None

    def ids(self) -> list[str]:
        return list(self._order)


def public_sample_payload(sample: dict) -> dict:
    """Strip answer keys before a sample payload goes to the browser."""
    s = copy.deepcopy(sample)
    quiz = s.get("quiz")
    if isinstance(quiz, dict):
        s["quiz"] = {
            "question": quiz.get("question"),
            "options": [{"text": o.get("text"), "card_id": o.get("card_id")} for o in quiz.get("options", [])],
        }
    return s
