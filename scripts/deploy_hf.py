#!/usr/bin/env python3
"""Deploy BATON to a free Hugging Face Docker Space (CPU basic, no card required).

Secrets needed in the environment:
  HF_WRITE_TOKEN    HF token with write access (from the user's vault)
  GEMINI_API_KEY    free-tier Gemini API key (set as a Space secret, never printed)

Usage: python3 scripts/deploy_hf.py [--skip-secret] [--watch-only]
"""
from __future__ import annotations

import os
import sys
import time

from huggingface_hub import HfApi

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> None:
    token = os.environ.get("HF_WRITE_TOKEN", "")
    gemini_key = os.environ.get("GEMINI_API_KEY", "")
    if not token:
        raise SystemExit("HF_WRITE_TOKEN is not set.")
    api = HfApi(token=token)
    who = api.whoami()
    user = who.get("name") or who.get("user") or ""
    repo_id = f"{user}/baton"
    url = f"https://{user}-baton.hf.space"
    print("HF user:", user, "| space:", repo_id, "| url:", url)

    watch_only = "--watch-only" in sys.argv
    if not watch_only:
        api.create_repo(repo_id=repo_id, repo_type="space", space_sdk="docker", private=False, exist_ok=True)
        print("space repo ready")
        for f in ("Dockerfile", "requirements.txt"):
            api.upload_file(path_or_fileobj=os.path.join(ROOT, f), path_in_repo=f, repo_id=repo_id, repo_type="space")
        api.upload_file(path_or_fileobj=os.path.join(ROOT, "deploy", "hf", "README.md"), path_in_repo="README.md",
                        repo_id=repo_id, repo_type="space")
        api.upload_folder(folder_path=os.path.join(ROOT, "app"), path_in_repo="app", repo_id=repo_id, repo_type="space",
                          ignore_patterns=["__pycache__", "*.pyc"])
        api.upload_folder(folder_path=os.path.join(ROOT, "data"), path_in_repo="data", repo_id=repo_id, repo_type="space",
                          ignore_patterns=["__pycache__", "*.pyc"])
        print("files uploaded")

        if "--skip-secret" not in sys.argv:
            if not gemini_key:
                raise SystemExit("GEMINI_API_KEY is not set; cannot create the Space secret.")
            api.add_space_secret(repo_id=repo_id, key="GEMINI_API_KEY", value=gemini_key,
                                 description="Free-tier Gemini API key (server-side only)")
            print("space secret GEMINI_API_KEY set (value not shown)")

    # watch the build
    for i in range(60):
        info = api.space_info(repo_id=repo_id)
        runtime = getattr(info, "runtime", None)
        stage = getattr(runtime, "stage", None)
        raw = getattr(runtime, "raw", None) if runtime else None
        print(f"[{i}] stage={stage} raw={raw}")
        stage_s = str(stage)
        if "RUNNING" in stage_s:
            print("SPACE RUNNING:", url)
            return
        if "BUILD_ERROR" in stage_s or "RUNTIME_ERROR" in stage_s:
            print("build/runtime error; check the Space logs page.")
            return
        time.sleep(10)
    print("timed out waiting for the Space build; check", f"https://huggingface.co/spaces/{repo_id}")


if __name__ == "__main__":
    main()
