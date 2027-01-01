#!/usr/bin/env python3
"""Probe candidate Gemini models on the free tier with real calls and write docs/model_probe.json.

Usage: GEMINI_API_KEY=... python3 scripts/probe_models.py
"""
from __future__ import annotations

import base64
import json
import os
import sys
import time
import urllib.request

from google import genai
from google.genai import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEY = os.environ.get("GEMINI_API_KEY", "")
OUT = os.path.join(ROOT, "docs", "model_probe.json")
SAMPLE = os.path.join(ROOT, "data", "samples", "clean_en.mp3")

results: list[dict] = []


def record(name: str, task: str, **kw) -> None:
    row = {"model": name, "task": task, **kw}
    results.append(row)
    print(json.dumps(row, ensure_ascii=False), flush=True)


def client(timeout_s: int):
    return genai.Client(api_key=KEY, http_options=types.HttpOptions(api_version="v1beta", timeout=timeout_s * 1000))


def probe_text(model: str, timeout_s: int, thinking: int | None = None):
    t0 = time.time()
    try:
        cfg = dict(max_output_tokens=256)
        if thinking is not None:
            cfg["thinking_config"] = types.ThinkingConfig(thinking_budget=thinking)
        c = client(timeout_s)
        r = c.models.generate_content(
            model=model, contents="Reply with exactly: OK", config=types.GenerateContentConfig(**cfg)
        )
        record(model, "text", ok=True, sec=round(time.time() - t0, 2), text=(r.text or "").strip()[:40])
    except Exception as e:  # noqa: BLE001
        record(model, "text", ok=False, sec=round(time.time() - t0, 2), error=(type(e).__name__ + ": " + str(e))[:220])


def probe_transcribe(model: str):
    t0 = time.time()
    try:
        data = open(SAMPLE, "rb").read()
        part = types.Part.from_bytes(data=data, mime_type="audio/mpeg")
        c = client(60)
        r = c.models.generate_content(
            model=model,
            contents=[types.Content(role="user", parts=[part, types.Part.from_text(text="Transcribe the speech verbatim.")])],
            config=types.GenerateContentConfig(temperature=0.0),
        )
        text = (r.text or "").strip()
        record(model, "transcribe", ok=True, sec=round(time.time() - t0, 2), chars=len(text), preview=text[:90])
    except Exception as e:  # noqa: BLE001
        record(model, "transcribe", ok=False, sec=round(time.time() - t0, 2), error=(type(e).__name__ + ": " + str(e))[:220])


def probe_tts(model: str):
    t0 = time.time()
    try:
        c = client(60)
        r = c.models.generate_content(
            model=model,
            contents="First, check Press three for a hydraulic oil leak near the main cylinder.",
            config=types.GenerateContentConfig(
                response_modalities=["AUDIO"],
                speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Kore"))),
            ),
        )
        part = next(p for p in r.candidates[0].content.parts if p.inline_data)
        record(model, "tts", ok=True, sec=round(time.time() - t0, 2), mime=part.inline_data.mime_type, bytes=len(part.inline_data.data))
    except Exception as e:  # noqa: BLE001
        record(model, "tts", ok=False, sec=round(time.time() - t0, 2), error=(type(e).__name__ + ": " + str(e))[:220])


def probe_embed(model: str):
    t0 = time.time()
    try:
        contents = [types.Content(role="user", parts=[types.Part.from_text(text=t)]) for t in [
            "Press 3 | leak | hydraulic oil leak near the main cylinder",
            "3번 프레스 | leak | 유압 오일 누유",
        ]]
        c = client(30)
        r = c.models.embed_content(model=model, contents=contents)
        vecs = [e.values for e in r.embeddings]
        dot = sum(a * b for a, b in zip(vecs[0], vecs[1]))
        na = sum(a * a for a in vecs[0]) ** 0.5
        nb = sum(b * b for b in vecs[1]) ** 0.5
        record(model, "embedding", ok=True, sec=round(time.time() - t0, 2), dims=len(vecs[0]), n=len(vecs),
               cosine_en_ko=round(dot / (na * nb), 3))
    except Exception as e:  # noqa: BLE001
        record(model, "embedding", ok=False, sec=round(time.time() - t0, 2), error=(type(e).__name__ + ": " + str(e))[:220])


def probe_decision(model: str = "gemini-decision-2"):
    t0 = time.time()
    try:
        c = client(30)
        r = c.decisions.create(
            model=model, api_version="v1beta",
            input="Card: Press 3 hydraulic oil leak, open. Quiz: what to check first? A) Press 3 leak B) Line 2 normal. Worker answered: B",
            questions={"grade": {"type": "choice",
                                 "criteria": {"correct": "Worker chose A, the open Press 3 leak", "wrong": "Worker chose B"},
                                 "instructions": "Decide whether the technician's answer matches the correct option."}},
        )
        ans = r.answers.get("grade")
        record(model, "decision", ok=True, sec=round(time.time() - t0, 2), choice=getattr(ans, "choice", None),
               confidence=round(float(getattr(ans, "confidence", 0) or 0), 3))
    except Exception as e:  # noqa: BLE001
        record(model, "decision", ok=False, sec=round(time.time() - t0, 2), error=(type(e).__name__ + ": " + str(e))[:220])


def main() -> None:
    if not KEY:
        raise SystemExit("GEMINI_API_KEY is not set.")
    probe_text("gemini-3.5-flash-lite", 30)
    probe_text("gemini-3.5-flash", 45, thinking=0)
    probe_text("gemini-3.8-flash", 45, thinking=0)
    probe_text("gemini-helium", 45, thinking=0)
    probe_text("gemini-4-helium", 45, thinking=0)
    probe_text("gemini-4-hydrogen", 45, thinking=0)
    probe_transcribe("gemini-transcribe-1")
    probe_transcribe("gemini-3.5-transcribe")
    probe_tts("gemini-3.8-flash-tts")
    probe_tts("gemini-3.8-flash-lite-tts")
    probe_embed("gemini-embedding-2")
    probe_decision("gemini-decision-2")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({"probed_at_kst": time.strftime("%Y-%m-%d %H:%M", time.gmtime(time.time() + 9 * 3600)),
               "tier": "free", "results": results}, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
