#!/usr/bin/env python3
"""Build the cached "recorded shift" samples by running the real BATON pipeline.

Each sample is a synthetic recording in data/samples/*.mp3. This script runs the
full live Gemini pipeline once (transcribe -> structure -> questions -> scripted
interview -> brief script + TTS -> quiz -> recurrence) and stores the result in
data/samples/<id>.json so judges get an instant first-tap experience without
burning free-tier quota. The read-back quiz is still graded live at runtime.

Usage: GEMINI_API_KEY=... python3 scripts/build_samples.py [id ...]
"""
from __future__ import annotations

import datetime
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import config, pipeline, store  # noqa: E402
from app.gemini import GeminiService  # noqa: E402

SAMPLES_DIR = os.path.join(ROOT, "data", "samples")

# Plausible answers an outgoing technician would give to the scripted questions.
SCRIPTED_ANSWERS = {
    "clean_en": {
        "c1": "The conveyor two motor is on Line A. I slowed the line down and I am watching it every thirty minutes.",
        "c2": "Yes, press three is still open. I put a drip tray under it and tagged it out, and maintenance has been called.",
    },
    "mixed_noise": {
        "c1": "아직 열려 있어요. 드립 트레이만 놓았고 조치는 아직 못 했어요. 계속 새고 있습니다.",
        "c2": "라인 A 컨베이어 모터는 아직 원인을 못 찾았어요. 계속 지켜보고 있습니다.",
    },
}


def duration(path: str) -> float:
    import subprocess
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
        stdout=subprocess.PIPE, text=True,
    )
    try:
        return round(float(res.stdout.strip()), 1)
    except ValueError:
        return 0.0


def build_one(svc: GeminiService, sid: str, history: list[dict], kst: str) -> dict:
    spec = json.load(open(os.path.join(SAMPLES_DIR, f"{sid}.spec.json"), encoding="utf-8"))
    audio_path = os.path.join(SAMPLES_DIR, f"{sid}.mp3")
    audio = open(audio_path, "rb").read()

    meta: dict = {}
    transcript, t_model, t_ms = svc.transcribe(audio, "audio/mpeg")
    meta["transcribe"] = {"model": t_model, "ms": t_ms}
    print(f"[{sid}] transcript ({t_model}, {t_ms} ms): {transcript[:110]}…")

    structure = pipeline.build_cards(svc, transcript)
    meta["structure"] = structure.pop("meta")

    questions: list[dict] = []
    interview = {"answers": [], "applied": []}
    cards_after = structure["cards"]
    recurrence: dict = {"alerts": []}
    brief = None
    quiz = None

    if structure["has_handover"] and structure["cards"]:
        q = pipeline.build_questions(svc, transcript, structure["cards"])
        questions = q["questions"]
        meta["questions"] = q["meta"]

        answers_map = SCRIPTED_ANSWERS.get(sid, {})
        qa = []
        for qq in questions:
            ans = answers_map.get(qq["target_card_id"]) or answers_map.get(qq["id"])
            if not ans:
                card = next((c for c in structure["cards"] if c["id"] == qq["target_card_id"]), None)
                if card:
                    ans = f"It is still open. {card.get('equipment') or 'The item'} has not been fixed yet."
            if not ans:
                continue
            qa.append({"question_id": qq["id"], "target_card_id": qq["target_card_id"], "question": qq["question"], "answer": ans})
        if qa:
            res = pipeline.apply_interview(svc, transcript, structure["cards"], qa)
            cards_after = res["cards"]
            interview = {"answers": qa, "applied": res.get("applied", [])}
            meta["interview"] = res["meta"]

        recurrence = pipeline.find_recurrence(svc, cards_after, history, [])
        meta["recurrence"] = recurrence.pop("meta")

        b = pipeline.build_brief(svc, cards_after, with_audio=True)
        meta["brief"] = b["meta"]
        brief_audio_url = None
        if b.get("audio"):
            wav_name = f"{sid}-brief.wav"
            with open(os.path.join(SAMPLES_DIR, wav_name), "wb") as f:
                f.write(b["audio"])
            brief_audio_url = f"/samples/{wav_name}"
        brief = {
            "script": b["script"],
            "voice": b["voice"],
            "audio_url": brief_audio_url,
            "meta": b["meta"],
        }

        qz = pipeline.build_quiz(svc, cards_after)
        meta["quiz"] = qz["meta"]
        quiz = qz["quiz"]
        if quiz:
            quiz = {**quiz, "evidence_card_id": quiz.get("evidence_card_id") or quiz["options"][quiz["correct_index"]].get("card_id")}

    payload = {
        "id": sid,
        "title": spec.get("title", sid),
        "blurb": spec.get("blurb", ""),
        "audio_url": f"/samples/{sid}.mp3",
        "audio_seconds": duration(audio_path),
        "generated_at": kst,
        "transcript": transcript,
        "structure": structure,
        "questions": questions,
        "interview": interview,
        "cards_after": cards_after,
        "brief": brief,
        "quiz": quiz,
        "recurrence": recurrence,
        "meta": meta,
    }
    out = os.path.join(SAMPLES_DIR, f"{sid}.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print(f"[{sid}] cards={len(structure['cards'])} dropped={len(structure['dropped'])} questions={len(questions)} "
          f"applied={len(interview['applied'])} alerts={len(recurrence['alerts'])} brief={'yes' if brief and brief.get('audio_url') else 'no'} "
          f"quiz={'yes' if quiz else 'no'} -> {os.path.relpath(out, ROOT)}")
    return payload


def write_index() -> None:
    items = []
    for name in sorted(os.listdir(SAMPLES_DIR)):
        if not name.endswith(".spec.json"):
            continue
        spec = json.load(open(os.path.join(SAMPLES_DIR, name), encoding="utf-8"))
        sid = spec["id"]
        data_path = os.path.join(SAMPLES_DIR, f"{sid}.json")
        seconds = None
        if os.path.exists(data_path):
            seconds = json.load(open(data_path, encoding="utf-8")).get("audio_seconds")
        items.append({
            "id": sid,
            "title": spec.get("title"),
            "blurb": spec.get("blurb"),
            "audio_url": f"/samples/{sid}.mp3",
            "audio_seconds": seconds,
        })
    order = {"clean_en": 0, "mixed_noise": 1, "off_topic": 2}
    items.sort(key=lambda x: order.get(x["id"], 99))
    with open(os.path.join(SAMPLES_DIR, "index.json"), "w", encoding="utf-8") as f:
        json.dump({"samples": items}, f, ensure_ascii=False, indent=1)
    print("index.json ->", [i["id"] for i in items])


def main() -> None:
    wanted = sys.argv[1:]
    svc = GeminiService()
    if not svc.configured:
        raise SystemExit("GEMINI_API_KEY is not set in the environment.")
    history = store.load_history()
    kst = datetime.datetime.utcnow() + datetime.timedelta(hours=9)
    kst_str = kst.strftime("%Y-%m-%d %H:%M")
    all_ids = [n[:-len(".spec.json")] for n in sorted(os.listdir(SAMPLES_DIR)) if n.endswith(".spec.json")]
    for sid in (wanted or all_ids):
        build_one(svc, sid, history, kst_str)
        time.sleep(1.5)
    write_index()
    print("daily budget used:", json.dumps(svc.budget.snapshot(), ensure_ascii=False))


if __name__ == "__main__":
    main()
