#!/usr/bin/env python3
"""Build every synthetic audio asset for BATON (samples + BatonBench).

All speech is neural TTS (edge-tts), all machine noise is synthesised by ffmpeg.
No human voice recordings and no company data are used.

Usage:  python3 scripts/build_audio.py [samples] [bench] [--force]
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys

import edge_tts

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLES_DIR = os.path.join(ROOT, "data", "samples")
BENCH_DIR = os.path.join(ROOT, "bench")
BENCH_AUDIO = os.path.join(BENCH_DIR, "audio")

SAMPLES = [
    {
        "id": "clean_en",
        "title": "Clean English handover",
        "blurb": "Day → Night · Press 3 leak + Conveyor 2 motor",
        "voice": "en-US-GuyNeural",
        "noise": "none",
        "speech": (
            "Night shift, this is Day shift handing over. Conveyor two motor is running hot. "
            "The temperature alarm went off twice this afternoon, so I slowed the line down and I am monitoring it. "
            "Press three has a hydraulic oil leak near the main cylinder. I put a drip tray underneath and tagged it out, "
            "but it is still open. Everything else is running normal."
        ),
    },
    {
        "id": "mixed_noise",
        "title": "Korean–English mix over machine noise",
        "blurb": "4th shift in a row for Press 3 · mixing Korean + English with factory hum",
        "voice": "ko-KR-InJoonNeural",
        "noise": "hum",
        "speech": (
            "Night shift, Day shift 인계합니다. 3번 프레스에서 hydraulic oil leak 있어요. "
            "오일이 main cylinder 근처에서 계속 새고 있고, 아직 open이에요. Drip tray는 놨어요. "
            "그리고 Line A conveyor motor에서 이상한 소리가 나요. 아직 원인은 못 찾았어요. 확인 부탁해요."
        ),
    },
    {
        "id": "off_topic",
        "title": "Off-topic chatter (no handover)",
        "blurb": "A recording with zero handover content — watch BATON refuse to invent cards",
        "voice": "en-US-JennyNeural",
        "noise": "none",
        "speech": (
            "Hey, did you watch the game last night? What a finish. Also, remember we need to order coffee "
            "for the break room. Anyway, the weather is supposed to be cold this weekend, so drive safe on your way home."
        ),
    },
]


def run(cmd: list[str]) -> None:
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"command failed: {' '.join(cmd)}\n{res.stderr[-800:]}")


async def synth(speech: str, voice: str, out_path: str) -> None:
    communicate = edge_tts.Communicate(speech, voice)
    await communicate.save(out_path)


def duration(path: str) -> float:
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
        stdout=subprocess.PIPE, text=True,
    )
    return float(res.stdout.strip())


def mix_noise(voice_path: str, out_path: str, profile: str) -> None:
    dur = duration(voice_path)
    if profile == "none":
        run(["ffmpeg", "-y", "-i", voice_path, "-codec:a", "libmp3lame", "-b:a", "64k", out_path])
        return
    if profile == "hum":
        bed_volume, white_volume, lowpass = 0.22, 0.05, 700
    elif profile == "heavy":
        bed_volume, white_volume, lowpass = 0.55, 0.22, 900
    else:
        raise ValueError(profile)
    filter_complex = (
        f"[2:a]volume={bed_volume}[low];"
        f"[3:a]volume={white_volume}[high];"
        f"[1:a]volume=0.22[hum];"
        f"[low][high][hum]amix=inputs=3:normalize=0[bed];"
        f"[0:a]volume=1.0[v];"
        f"[v][bed]amix=inputs=2:duration=first:dropout_transition=0,alimiter=limit=0.95[out]"
    )
    run([
        "ffmpeg", "-y", "-i", voice_path,
        "-f", "lavfi", "-t", f"{dur:.2f}", "-i", f"anoisesrc=color=brown:amplitude=0.6:duration={dur:.2f},lowpass=f={lowpass}",
        "-f", "lavfi", "-t", f"{dur:.2f}", "-i", f"anoisesrc=color=pink:amplitude=0.5:duration={dur:.2f},highpass=f=700,lowpass=f=5000",
        "-f", "lavfi", "-t", f"{dur:.2f}", "-i", f"sine=frequency=58:duration={dur:.2f}",
        "-filter_complex", filter_complex, "-map", "[out]",
        "-codec:a", "libmp3lame", "-b:a", "64k", out_path,
    ])


def noise_only(out_path: str, seconds: float = 8.0) -> None:
    run([
        "ffmpeg", "-y", "-f", "lavfi", "-t", f"{seconds}", "-i",
        "anoisesrc=color=pink:amplitude=0.5:duration=8,lowpass=f=2500,volume=0.8",
        "-codec:a", "libmp3lame", "-b:a", "64k", out_path,
    ])


def build_one(spec: dict, out_path: str, tmp_dir: str, force: bool) -> None:
    if os.path.exists(out_path) and not force:
        print("skip", os.path.basename(out_path))
        return
    speech = spec.get("speech") or ""
    if not speech:
        noise_only(out_path)
        print("noise", os.path.basename(out_path))
        return
    raw = os.path.join(tmp_dir, f"{spec['id']}_raw.mp3")
    asyncio.run(synth(speech, spec["voice"], raw))
    mix_noise(raw, out_path, spec.get("noise", "none"))
    os.remove(raw)
    print("built", os.path.basename(out_path), f"{duration(out_path):.1f}s")


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    force = "--force" in sys.argv
    targets = set(args) or {"samples", "bench"}
    os.makedirs(SAMPLES_DIR, exist_ok=True)
    os.makedirs(BENCH_AUDIO, exist_ok=True)
    tmp_dir = os.path.join(ROOT, ".tmp_audio")
    os.makedirs(tmp_dir, exist_ok=True)

    if "samples" in targets:
        for spec in SAMPLES:
            out = os.path.join(SAMPLES_DIR, f"{spec['id']}.mp3")
            spec_full = {**spec, "id": spec["id"]}
            build_one(spec_full, out, tmp_dir, force)
            # keep the sample spec next to the audio for cache building
            with open(os.path.join(SAMPLES_DIR, f"{spec['id']}.spec.json"), "w", encoding="utf-8") as f:
                json.dump(spec, f, ensure_ascii=False, indent=1)

    if "bench" in targets:
        cases = json.load(open(os.path.join(BENCH_DIR, "cases.json"), encoding="utf-8"))["cases"]
        for case in cases:
            out = os.path.join(BENCH_AUDIO, f"{case['id']}.mp3")
            build_one({**case, "id": case["id"]}, out, tmp_dir, force)

    try:
        os.rmdir(tmp_dir)
    except OSError:
        pass


if __name__ == "__main__":
    main()
