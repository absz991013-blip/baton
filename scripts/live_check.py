#!/usr/bin/env python3
"""End-to-end browser check against a deployed BATON URL (e.g. the AWS Lambda Function URL).

Usage: python3 scripts/live_check.py <base_url> [out_dir]
"""
from __future__ import annotations

import base64
import json
import os
import sys
import time

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else ""
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(ROOT, "docs", "screenshots-live")


def shot(page, name):
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, name)
    page.screenshot(path=path)
    print("saved", os.path.relpath(path, ROOT))


def wait_graded(page):
    page.wait_for_function(
        "() => { const el = document.querySelector('#quizResult .qr-title'); return el && !el.textContent.includes('Grading'); }",
        timeout=45000,
    )
    page.wait_for_timeout(300)


def main():
    if not BASE:
        raise SystemExit("usage: live_check.py <base_url>")
    errors = []
    tickets = []
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page = ctx.new_page()
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))

        def on_response(resp):
            if resp.url.endswith("/api/quiz") and resp.request.method == "POST":
                try:
                    tickets.append(resp.json().get("ticket"))
                except Exception:
                    pass
        page.on("response", on_response)

        t0 = time.time()
        page.goto(BASE + "/", wait_until="networkidle", timeout=60000)
        page.wait_for_selector(".sample-card", timeout=30000)
        page.wait_for_function("() => document.getElementById('healthChip').textContent.includes('online')", timeout=30000)
        print("home loaded in", round(time.time() - t0, 2), "s | chip:", page.inner_text("#healthChip"))
        page.wait_for_timeout(400)
        shot(page, "01-live-home.png")

        # ---- recorded shift (cached replay + live grading) ----
        page.click('.sample-card[data-sample="clean_en"]')
        page.wait_for_selector("#stepCards", state="visible", timeout=30000)
        page.wait_for_timeout(500)
        shot(page, "02-live-sample-cards.png")
        if page.is_visible("#interviewBox"):
            page.click("#attachBtn")
            page.wait_for_timeout(500)
        t = time.time()
        page.click("#toReceiveBtn")
        page.wait_for_selector("#stepReceive", state="visible", timeout=30000)
        page.wait_for_timeout(800)
        shot(page, "03-live-sample-receive.png")
        # check the brief audio element actually has a source
        audio_info = page.evaluate("() => { const a = document.getElementById('briefAudio'); return {src: (a.getAttribute('src')||'').slice(0,30), dur: a.duration}; }")
        print("sample brief audio:", audio_info)

        page.click("#toQuizBtn")
        page.wait_for_selector("#stepQuiz", state="visible", timeout=30000)
        sample = json.load(open(os.path.join(ROOT, "data", "samples", "clean_en.json"), encoding="utf-8"))
        ci = sample["quiz"]["correct_index"]
        t = time.time()
        page.click(f'#quizOptions .quiz-option[data-i="{(ci + 1) % 3}"]')
        page.wait_for_selector("#quizResult:not([hidden]) .qr-title", timeout=30000)
        wait_graded(page)
        print("sample wrong grade:", round(time.time() - t, 2), "s |", page.inner_text("#quizResult")[:120].replace("\n", " | "))
        shot(page, "04-live-sample-quiz-wrong.png")
        page.click("#quizRetry")
        page.wait_for_timeout(400)
        page.click(f'#quizOptions .quiz-option[data-i="{ci}"]')
        page.wait_for_selector("#quizResult:not([hidden]) .qr-title", timeout=30000)
        wait_graded(page)
        page.wait_for_selector("#quizSignBtn", timeout=30000)
        shot(page, "05-live-sample-quiz-correct.png")
        page.click("#quizSignBtn")
        page.wait_for_selector("#stepSigned", state="visible", timeout=30000)
        page.wait_for_timeout(500)
        shot(page, "06-live-signed.png")

        # ---- run a recorded shift LIVE through the deployed pipeline (stateless) ----
        page.click("#homeBtn")
        page.wait_for_selector(".sample-card", timeout=30000)
        page.click('.sample-card[data-sample="mixed_noise"]')
        page.wait_for_selector("#stepCards", state="visible", timeout=30000)
        page.wait_for_timeout(500)
        shot(page, "07-live-mixed-cached-cards.png")

        t = time.time()
        page.click("#ritualNote button")
        page.wait_for_function(
            "() => document.getElementById('ritualNote').textContent.includes('Live run on the bundled recording')",
            timeout=90000,
        )
        page.wait_for_timeout(600)
        print("live handover on deployed server:", round(time.time() - t, 2), "s | note:", page.inner_text("#ritualNote")[:80])
        shot(page, "08-live-run-cards.png")

        t = time.time()
        page.click("#toReceiveBtn")
        page.wait_for_selector("#stepReceive", state="visible", timeout=120000)
        page.wait_for_timeout(800)
        print("live brief+quiz:", round(time.time() - t, 2), "s")
        audio_info = page.evaluate("() => { const a = document.getElementById('briefAudio'); return {src: (a.getAttribute('src')||'').slice(0,30), dur: a.duration}; }")
        print("live brief audio:", audio_info)
        shot(page, "09-live-run-receive.png")

        page.click("#toQuizBtn")
        page.wait_for_selector("#stepQuiz", state="visible", timeout=30000)
        ticket = tickets[-1]
        key = json.loads(base64.urlsafe_b64decode(ticket.encode()).decode())
        ci = key["correct_index"]
        t = time.time()
        page.click(f'#quizOptions .quiz-option[data-i="{(ci + 1) % 3}"]')
        page.wait_for_selector("#quizResult:not([hidden]) .qr-title", timeout=30000)
        wait_graded(page)
        wrong_text = page.inner_text("#quizResult")
        print("live wrong grade:", round(time.time() - t, 2), "s | quote shown:", "Press" in wrong_text or "press" in wrong_text or "프레스" in wrong_text, "|", wrong_text[:140].replace("\n", " | "))
        shot(page, "10-live-run-quiz-wrong.png")
        page.click("#quizRetry")
        page.wait_for_timeout(400)
        page.click(f'#quizOptions .quiz-option[data-i="{ci}"]')
        page.wait_for_selector("#quizResult:not([hidden]) .qr-title", timeout=30000)
        wait_graded(page)
        page.wait_for_selector("#quizSignBtn", timeout=30000)
        shot(page, "11-live-run-quiz-correct.png")
        page.click("#quizSignBtn")
        page.wait_for_selector("#stepSigned", state="visible", timeout=30000)
        page.wait_for_timeout(500)
        shot(page, "12-live-run-signed.png")

        ctx.close()
        browser.close()
    print("console errors:", errors if errors else "none")


if __name__ == "__main__":
    main()
