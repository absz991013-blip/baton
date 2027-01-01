#!/usr/bin/env python3
"""Drive the BATON UI in headless Chromium and capture walkthrough screenshots.

Usage: python3 scripts/ui_shots.py [base_url] [out_dir]
Requires: pip install playwright && playwright install chromium
"""
from __future__ import annotations

import os
import sys
import time

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8010"
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(ROOT, "docs", "screenshots")


def shot(page, name: str) -> None:
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, name)
    page.screenshot(path=path, full_page=False)
    print("saved", os.path.relpath(path, ROOT))


def wait_visible(page, selector: str, timeout: int = 20000) -> None:
    page.wait_for_selector(selector, state="visible", timeout=timeout)


def main() -> None:
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
        page = ctx.new_page()
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))

        page.goto(BASE + "/", wait_until="networkidle")
        wait_visible(page, ".sample-card")
        page.wait_for_timeout(400)
        shot(page, "01-home.png")
        full_home = os.path.join(OUT, "01b-home-full.png")
        page.screenshot(path=full_home, full_page=True)
        print("saved", os.path.relpath(full_home, ROOT))

        # --- sample 1: clean English ---
        page.click('.sample-card[data-sample="clean_en"]')
        wait_visible(page, "#stepCards")
        page.wait_for_timeout(500)
        shot(page, "02-cards.png")
        page.screenshot(path=os.path.join(OUT, "02b-cards-full.png"), full_page=True)

        # open transcript
        page.click("#transcriptToggle")
        page.wait_for_timeout(200)
        page.click("#transcriptToggle")

        # attach scripted interview answers
        if page.is_visible("#interviewBox"):
            page.click("#attachBtn")
            page.wait_for_timeout(500)
            shot(page, "03-cards-applied.png")
            page.screenshot(path=os.path.join(OUT, "03b-cards-applied-full.png"), full_page=True)

        page.click("#toReceiveBtn")
        wait_visible(page, "#stepReceive")
        page.wait_for_timeout(700)
        shot(page, "04-receive.png")
        page.screenshot(path=os.path.join(OUT, "04b-receive-full.png"), full_page=True)

        # select a sentence to show original words
        page.click("#briefSentences .sentence")
        page.wait_for_timeout(400)
        shot(page, "05-quote.png")

        page.click("#toQuizBtn")
        wait_visible(page, "#stepQuiz")
        page.wait_for_timeout(300)
        shot(page, "06-quiz.png")

        def wait_graded():
            page.wait_for_function(
                "() => { const el = document.querySelector('#quizResult .qr-title'); return el && !el.textContent.includes('Grading'); }",
                timeout=30000,
            )
            page.wait_for_timeout(350)

        got_correct = False
        first_wrong_shot = False
        order = [0, 1, 2]
        try:
            import json
            sample = json.load(open(os.path.join(ROOT, "data", "samples", "clean_en.json"), encoding="utf-8"))
            correct_i = sample["quiz"]["correct_index"]
            wrong_i = (correct_i + 1) % 3
            order = [wrong_i, correct_i, (correct_i + 2) % 3]
        except Exception:
            pass
        for i in order:
            page.click(f'#quizOptions .quiz-option[data-i="{i}"]')
            page.wait_for_selector("#quizResult:not([hidden]) .qr-title", timeout=20000)
            wait_graded()
            text = page.inner_text("#quizResult")
            print(f"option {i}:", text[:90].replace("\n", " | "))
            if "Understood" in text:
                got_correct = True
                page.wait_for_timeout(300)
                shot(page, "08-quiz-correct.png")
                break
            if not first_wrong_shot:
                shot(page, "07-quiz-wrong.png")
                first_wrong_shot = True
            page.click("#quizRetry")
            page.wait_for_timeout(400)
        assert got_correct, "quiz never graded correct"
        page.wait_for_selector("#quizSignBtn", timeout=20000)
        page.click("#quizSignBtn")
        wait_visible(page, "#stepSigned")
        page.wait_for_timeout(600)
        shot(page, "09-signed.png")

        # --- sample 3: off topic ---
        page.click("#homeBtn")
        wait_visible(page, ".sample-card")
        page.click('.sample-card[data-sample="off_topic"]')
        wait_visible(page, "#stepCards")
        page.wait_for_timeout(500)
        shot(page, "10-off-topic.png")

        # --- sample 2: mixed Korean + noise ---
        page.click("#cardsBack")
        wait_visible(page, ".sample-card")
        page.click('.sample-card[data-sample="mixed_noise"]')
        wait_visible(page, "#stepCards")
        page.wait_for_timeout(500)
        shot(page, "11-mixed-cards.png")
        page.click("#toReceiveBtn")
        wait_visible(page, "#stepReceive")
        page.wait_for_timeout(700)
        shot(page, "12-mixed-receive.png")

        # --- mobile ---
        mctx = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        mp = mctx.new_page()
        mp.on("pageerror", lambda e: errors.append(f"mobile pageerror: {e}"))
        mp.goto(BASE + "/", wait_until="networkidle")
        mp.wait_for_selector(".sample-card")
        mp.wait_for_timeout(400)
        mp.screenshot(path=os.path.join(OUT, "13-mobile-home.png"))
        mp.click('.sample-card[data-sample="clean_en"]')
        mp.wait_for_selector("#stepCards", state="visible", timeout=20000)
        mp.wait_for_timeout(500)
        mp.screenshot(path=os.path.join(OUT, "14-mobile-cards.png"))
        mp.click("#toReceiveBtn")
        mp.wait_for_selector("#stepReceive", state="visible", timeout=20000)
        mp.wait_for_timeout(500)
        mp.screenshot(path=os.path.join(OUT, "15-mobile-receive.png"))
        mp.click("#toQuizBtn")
        mp.wait_for_selector("#stepQuiz", state="visible", timeout=20000)
        mp.wait_for_timeout(300)
        mp.screenshot(path=os.path.join(OUT, "16-mobile-quiz.png"))
        mctx.close()

        browser.close()
    print("errors:", errors if errors else "none")


if __name__ == "__main__":
    main()
