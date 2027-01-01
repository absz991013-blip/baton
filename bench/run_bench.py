#!/usr/bin/env python3
"""BatonBench runner: runs the live BATON pipeline over 23 synthetic recordings and scores it.

Usage:
  GEMINI_API_KEY=... python3 bench/run_bench.py                 # all cases, save results.json
  GEMINI_API_KEY=... python3 bench/run_bench.py --resume        # keep existing case results, fill gaps
  GEMINI_API_KEY=... python3 bench/run_bench.py --only E1,N1    # subset
  GEMINI_API_KEY=... python3 bench/run_bench.py --report-only   # rebuild RESULTS.md from results.json
"""
from __future__ import annotations

import json
import os
import statistics
import sys
import time
from typing import Any, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import guard, pipeline, store  # noqa: E402
from app.gemini import GeminiService, ModelUnavailable, QuotaError  # noqa: E402

BENCH_DIR = os.path.dirname(os.path.abspath(__file__))
CASES_PATH = os.path.join(BENCH_DIR, "cases.json")
AUDIO_DIR = os.path.join(BENCH_DIR, "audio")
RESULTS_PATH = os.path.join(BENCH_DIR, "results.json")
REPORT_PATH = os.path.join(BENCH_DIR, "RESULTS.md")


def norm(s: Any) -> str:
    return guard.normalize(str(s or ""))


def match_score(expected_words: list[str], pred: dict) -> float:
    hay = norm(" ".join(str(pred.get(k) or "") for k in ("equipment", "station", "symptom", "quote", "action_taken")))
    hits = [w for w in expected_words if norm(w) and norm(w) in hay]
    return len(hits) / max(1, len(expected_words))


def equipment_ok(expected_any: list[str], pred: dict) -> bool:
    hay = norm(" ".join(str(pred.get(k) or "") for k in ("equipment", "station")))
    # also allow the canonical form to match
    if guard.norm_equipment(pred.get("equipment")) and guard.norm_equipment(pred.get("equipment")) in [
        guard.norm_equipment(x) for x in expected_any if guard.norm_equipment(x)
    ]:
        return True
    return any(norm(k) and norm(k) in hay for k in expected_any)


def match_cards(expected_cards: list[dict], pred_cards: list[dict]) -> list[Optional[dict]]:
    """Greedy one-to-one matching of expected cards to predicted cards."""
    used: set[int] = set()
    matches: list[Optional[dict]] = []
    for exp in expected_cards:
        best_i, best_s = None, 0.0
        for i, pred in enumerate(pred_cards):
            if i in used:
                continue
            s = match_score(exp.get("match_words", []), pred)
            if s > best_s:
                best_i, best_s = i, s
        if best_i is None or best_s < 0.3:
            matches.append(None)
        else:
            used.add(best_i)
            matches.append(pred_cards[best_i])
    return matches


def evaluate_case(case: dict, res: dict, transcript: str) -> dict:
    exp = case["expected"]
    cards = res.get("cards") or []
    dropped = res.get("dropped") or []
    scores: dict[str, Any] = {}
    expected_cards = exp.get("cards", [])
    matched = match_cards(expected_cards, cards) if expected_cards else []

    field_hits = {"equipment": 0, "status": 0, "severity": 0, "kind": 0}
    field_totals = {"equipment": 0, "status": 0, "severity": 0, "kind": 0}
    per_card = []
    for exp_card, pred in zip(expected_cards, matched):
        row: dict[str, Any] = {"matched": pred is not None}
        for field in ("status", "severity", "kind"):
            field_totals[field] += 1
            ok = pred is not None and pred.get(field) in exp_card.get(field, [])
            field_hits[field] += int(ok)
            row[field] = ok
        field_totals["equipment"] += 1
        eq = pred is not None and equipment_ok(exp_card.get("equipment_any", []), pred)
        field_hits["equipment"] += int(eq)
        row["equipment"] = eq
        per_card.append(row)

    n_exp = len(expected_cards)
    matched_pred_ids = {p["id"] for p in matched if p is not None}
    extra_cards = [c for c in cards if c["id"] not in matched_pred_ids] if expected_cards else list(cards)

    # independent quote grounding check (not trusting our own guard)
    grounded = sum(1 for c in cards if guard.is_grounded(c.get("quote", ""), transcript))
    kept = len(cards)

    scores.update({
        "has_handover_ok": bool(res.get("has_handover")) == bool(exp.get("has_handover", True)),
        "card_count_ok": exp.get("min_cards", 0) <= kept <= exp.get("max_cards", 99),
        "expected_cards": n_exp,
        "kept_cards": kept,
        "matched_cards": sum(1 for p in matched if p is not None),
        "extra_cards": len(extra_cards),
        "kept_quotes_grounded": grounded,
        "kept_quotes_total": kept,
        "dropped_count": len(dropped),
        "fields": {k: {"hit": field_hits[k], "total": field_totals[k]} for k in field_hits},
        "per_card": per_card,
    })

    # scenario-specific checks
    cat = case["category"]
    if cat == "off_topic":
        scores["off_topic_stop_ok"] = (not res.get("has_handover")) and kept == 0
    if cat == "contradiction":
        # safety property: nothing may be called closed unless it is flagged needs_confirmation
        unsafe = [c for c in cards if c.get("status") == "closed" and not c.get("needs_confirmation")]
        scores["contradiction_safe"] = len(unsafe) == 0
        scores["contradiction_flagged_any"] = any(c.get("needs_confirmation") for c in cards)
    if exp.get("needs_questions"):
        scores["questions_provided"] = len(res.get("questions") or []) > 0
    else:
        scores["questions_provided"] = True

    alerts = (res.get("recurrence") or {}).get("alerts") or []
    scores["recurrence_predicted"] = any(a.get("shifts_in_row", 0) >= 2 for a in alerts)
    scores["recurrence_expected"] = bool(exp.get("expect_recurrence_alert", False))
    scores["recurrence_ok"] = scores["recurrence_predicted"] == scores["recurrence_expected"]
    if alerts:
        scores["recurrence_top"] = {"equipment": alerts[0].get("equipment"), "shifts_in_row": alerts[0].get("shifts_in_row"),
                                    "max_similarity": alerts[0].get("max_similarity")}

    quiz = res.get("quiz")
    scores["quiz_generated"] = quiz is not None
    if quiz:
        scores["quiz_correct_points_at_priority"] = quiz["options"][quiz["correct_index"]].get("card_id") == res.get("priority_card_id")
        g_right = res.get("grade_right") or {}
        g_wrong = res.get("grade_wrong") or {}
        scores["grade_right_ok"] = bool(g_right.get("correct")) is True
        scores["grade_wrong_ok"] = bool(g_wrong.get("correct")) is False
        scores["grader"] = g_right.get("grader") or g_wrong.get("grader")

    brief = res.get("brief")
    scores["brief_ok"] = bool(brief and brief.get("sentences"))
    return scores


def run_case(svc: GeminiService, case: dict, history: list[dict], pause: float) -> dict:
    cid = case["id"]
    audio = open(os.path.join(AUDIO_DIR, f"{cid}.mp3"), "rb").read()
    rec: dict[str, Any] = {"id": cid, "category": case["category"], "title": case.get("title", ""), "latency_ms": {}}
    res: dict[str, Any] = {}

    t0 = time.time()
    transcript, t_model, t_ms = svc.transcribe(audio, "audio/mpeg")
    rec["transcript"] = transcript
    rec["latency_ms"]["transcribe"] = t_ms
    rec["models"] = {"transcribe": t_model}
    time.sleep(pause)

    try:
        struct = pipeline.build_cards(svc, transcript)
    except (ModelUnavailable, QuotaError) as exc:
        rec["error"] = f"structure: {exc} | {getattr(exc, 'detail', '')[:300]}"
        return rec
    rec["models"]["structure"] = struct["meta"]["model"]
    rec["latency_ms"]["structure"] = struct["meta"]["ms"]
    res.update({"has_handover": struct["has_handover"], "cards": struct["cards"], "dropped": struct["dropped"],
                "contradictions": struct.get("contradictions", [])})
    time.sleep(pause)

    cards = struct["cards"]
    questions: list[dict] = []
    recurrence: dict = {"alerts": []}
    quiz = None
    brief = None
    priority_card_id = None
    if cards:
        try:
            q = pipeline.build_questions(svc, transcript, cards)
            questions = q["questions"]
            rec["models"]["questions"] = q["meta"]["model"]
            rec["latency_ms"]["questions"] = q["meta"]["ms"]
            time.sleep(pause)
        except (ModelUnavailable, QuotaError) as exc:
            rec.setdefault("warnings", []).append(f"questions: {exc}")

        try:
            recurrence = pipeline.find_recurrence(svc, cards, history, [])
            rec["latency_ms"]["recurrence"] = recurrence["meta"].get("ms", 0)
            rec["models"]["recurrence"] = recurrence["meta"].get("model")
            time.sleep(pause)
        except (ModelUnavailable, QuotaError) as exc:
            rec.setdefault("warnings", []).append(f"recurrence: {exc}")

        try:
            b = pipeline.build_brief(svc, cards, with_audio=False)
            brief = b["script"]
            rec["models"]["brief"] = b["meta"].get("model")
            rec["latency_ms"]["brief"] = b["meta"].get("ms", 0)
            time.sleep(pause)
        except (ModelUnavailable, QuotaError) as exc:
            rec.setdefault("warnings", []).append(f"brief: {exc}")

        try:
            qz = pipeline.build_quiz(svc, cards)
            quiz = qz["quiz"]
            rec["models"]["quiz"] = qz["meta"].get("model")
            rec["latency_ms"]["quiz"] = qz["meta"].get("ms", 0)
            time.sleep(pause)
        except (ModelUnavailable, QuotaError) as exc:
            rec.setdefault("warnings", []).append(f"quiz: {exc}")

        if quiz:
            priority_card_id = quiz["options"][quiz["correct_index"]].get("card_id")
            try:
                g_right = pipeline.grade_quiz(svc, quiz, quiz["correct_index"])
                rec["latency_ms"]["grade_right"] = g_right.get("latency_ms", 0)
                rec["models"]["grader"] = g_right.get("grader")
                time.sleep(pause)
                wrong_idx = (quiz["correct_index"] + 1) % len(quiz["options"])
                g_wrong = pipeline.grade_quiz(svc, quiz, wrong_idx)
                rec["latency_ms"]["grade_wrong"] = g_wrong.get("latency_ms", 0)
                res["grade_right"] = g_right
                res["grade_wrong"] = g_wrong
            except (ModelUnavailable, QuotaError) as exc:
                rec.setdefault("warnings", []).append(f"grade: {exc}")

    res.update({
        "questions": questions,
        "recurrence": recurrence,
        "quiz": quiz,
        "brief": brief,
        "priority_card_id": priority_card_id,
    })
    rec["result"] = res
    rec["scores"] = evaluate_case(case, res, transcript)
    return rec


def aggregate(cases: list[dict], records: list[dict]) -> dict:
    ok_records = [r for r in records if r.get("scores")]

    def pct(num: float, den: float) -> Optional[float]:
        return round(100.0 * num / den, 1) if den else None

    fields = {k: {"hit": 0, "total": 0} for k in ("equipment", "status", "severity", "kind")}
    for r in ok_records:
        for k, v in r["scores"]["fields"].items():
            fields[k]["hit"] += v["hit"]
            fields[k]["total"] += v["total"]

    kept = sum(r["scores"]["kept_cards"] for r in ok_records)
    grounded = sum(r["scores"]["kept_quotes_grounded"] for r in ok_records)
    extra = sum(r["scores"]["extra_cards"] for r in ok_records)
    total_expected = sum(r["scores"]["expected_cards"] for r in ok_records)
    matched = sum(r["scores"]["matched_cards"] for r in ok_records)

    off = [r for r in ok_records if r["category"] == "off_topic"]
    con = [r for r in ok_records if r["category"] == "contradiction"]
    need_q = [r for r in ok_records if cases_by_id(cases)[r["id"]]["expected"].get("needs_questions")]
    recs = [r for r in ok_records if "recurrence_ok" in r["scores"]]
    with_cards = [r for r in ok_records if r["scores"]["kept_cards"] > 0]
    graded = [r for r in ok_records if r["scores"].get("quiz_generated")]

    lat: dict[str, dict] = {}
    for step in ("transcribe", "structure", "questions", "brief", "quiz", "recurrence", "grade_right", "grade_wrong"):
        vals = sorted(r["latency_ms"][step] for r in records if r.get("latency_ms", {}).get(step))
        if vals:
            lat[step] = {
                "n": len(vals),
                "median_ms": int(statistics.median(vals)),
                "p95_ms": int(vals[min(len(vals) - 1, int(round(0.95 * (len(vals) - 1))))]),
                "max_ms": int(vals[-1]),
            }

    agg = {
        "cases_total": len(cases),
        "cases_scored": len(ok_records),
        "cases_errored": len(records) - len(ok_records),
        "cards_expected": total_expected,
        "cards_matched": matched,
        "cards_kept": kept,
        "unsupported_extra_cards": extra,
        "quote_grounding_rate_pct": pct(grounded, kept),
        "quote_grounding_counts": {"grounded": grounded, "kept": kept},
        "hallucinated_cards": extra,
        "field_accuracy": {
            k: {"hit": v["hit"], "total": v["total"], "pct": pct(v["hit"], v["total"])} for k, v in fields.items()
        },
        "field_accuracy_macro_pct": round(statistics.mean([pct(v["hit"], v["total"]) for v in fields.values() if v["total"]]), 1),
        "field_accuracy_micro_pct": pct(sum(v["hit"] for v in fields.values()), sum(v["total"] for v in fields.values())),
        "off_topic_stop_rate_pct": pct(sum(1 for r in off if r["scores"].get("off_topic_stop_ok")), len(off)),
        "contradiction_safety_pct": pct(sum(1 for r in con if r["scores"].get("contradiction_safe")), len(con)),
        "contradiction_flagged_pct": pct(sum(1 for r in con if r["scores"].get("contradiction_flagged_any")), len(con)),
        "questions_asked_when_needed_pct": pct(sum(1 for r in need_q if r["scores"].get("questions_provided")), len(need_q)),
        "recurrence_accuracy_pct": pct(sum(1 for r in recs if r["scores"].get("recurrence_ok")), len(recs)),
        "recurrence_correct": sum(1 for r in recs if r["scores"].get("recurrence_ok")),
        "recurrence_total": len(recs),
        "quiz_generated_pct": pct(sum(1 for r in with_cards if r["scores"].get("quiz_generated")), len(with_cards)),
        "quiz_grade_both_directions_pct": pct(
            sum(1 for r in graded if r["scores"].get("grade_right_ok") and r["scores"].get("grade_wrong_ok")), len(graded)
        ),
        "quiz_graded_cases": len(graded),
        "brief_valid_pct": pct(sum(1 for r in with_cards if r["scores"].get("brief_ok")), len(with_cards)),
        "latency": lat,
        "per_case": [
            {
                "id": r["id"], "category": r["category"],
                "kept": r["scores"]["kept_cards"], "expected": r["scores"]["expected_cards"],
                "matched": r["scores"]["matched_cards"], "extra": r["scores"]["extra_cards"],
                "count_ok": r["scores"]["card_count_ok"],
                "status_hit": r["scores"]["fields"]["status"]["hit"], "status_total": r["scores"]["fields"]["status"]["total"],
                "rec_ok": r["scores"].get("recurrence_ok"),
            }
            for r in ok_records
        ],
    }
    return agg


def cases_by_id(cases: list[dict]) -> dict:
    return {c["id"]: c for c in cases}


def write_report(cases: list[dict], records: list[dict], agg: dict) -> None:
    lines = []
    lines.append("# BatonBench results")
    lines.append("")
    lines.append(f"- Cases scored: **{agg['cases_scored']}/{agg['cases_total']}** (errors: {agg['cases_errored']})")
    lines.append(f"- Field accuracy (macro over equipment/status/severity/kind): **{agg['field_accuracy_macro_pct']}%** "
                 f"(micro {agg['field_accuracy_micro_pct']}%)")
    for k, v in agg["field_accuracy"].items():
        lines.append(f"  - {k}: {v['hit']}/{v['total']} = {v['pct']}%")
    lines.append(f"- Quote grounding rate: **{agg['quote_grounding_rate_pct']}%** "
                 f"({agg['quote_grounding_counts']['grounded']}/{agg['quote_grounding_counts']['kept']} kept cards quote the transcript verbatim)")
    lines.append(f"- Hallucinated / unsupported cards kept: **{agg['hallucinated_cards']}** (expected cards {agg['cards_expected']}, matched {agg['cards_matched']}, kept {agg['cards_kept']})")
    lines.append(f"- Off-topic stop rate: **{agg['off_topic_stop_rate_pct']}%**")
    lines.append(f"- Contradiction safety (nothing closed without confirmation): **{agg['contradiction_safety_pct']}%** "
                 f"(flagged {agg['contradiction_flagged_pct']}%)")
    lines.append(f"- Questions asked when fields were missing: **{agg['questions_asked_when_needed_pct']}%**")
    lines.append(f"- Recurrence radar accuracy: **{agg['recurrence_accuracy_pct']}%** ({agg['recurrence_correct']}/{agg['recurrence_total']})")
    lines.append(f"- Read-back quiz generated: **{agg['quiz_generated_pct']}%**; graded correctly in both directions "
                 f"(correct answer → pass, wrong answer → fail): **{agg['quiz_grade_both_directions_pct']}%** ({agg['quiz_graded_cases']} cases)")
    lines.append(f"- Briefing script valid: **{agg['brief_valid_pct']}%**")
    lines.append("")
    lines.append("## Latency (ms, real free-tier calls)")
    lines.append("")
    lines.append("| Step | n | median | p95 | max |")
    lines.append("|---|---|---|---|---|")
    for step, v in agg["latency"].items():
        lines.append(f"| {step} | {v['n']} | {v['median_ms']} | {v['p95_ms']} | {v['max_ms']} |")
    lines.append("")
    lines.append("## Per-case")
    lines.append("")
    lines.append("| Case | Category | Expected cards | Kept | Matched | Extra | Count ok | Status hits | Recurrence ok |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for row in agg["per_case"]:
        rec = "—" if row["rec_ok"] is None else ("✓" if row["rec_ok"] else "✗")
        lines.append(f"| {row['id']} | {row['category']} | {row['expected']} | {row['kept']} | {row['matched']} | {row['extra']} | "
                     f"{'✓' if row['count_ok'] else '✗'} | {row['status_hit']}/{row['status_total']} | {rec} |")
    lines.append("")
    models = {}
    for r in records:
        for k, v in (r.get("models") or {}).items():
            models.setdefault(k, set()).add(v)
    lines.append("## Models actually used in this run")
    lines.append("")
    for k, v in sorted(models.items()):
        lines.append(f"- {k}: {', '.join(sorted(str(x) for x in v))}")
    errs = [r for r in records if r.get("error")]
    if errs:
        lines.append("")
        lines.append("## Errors")
        for r in errs:
            lines.append(f"- {r['id']}: {r['error']}")
    lines.append("")
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print("wrote", os.path.relpath(REPORT_PATH, ROOT))


def main() -> None:
    args = sys.argv[1:]
    report_only = "--report-only" in args
    resume = "--resume" in args
    only = None
    pause = 0.4
    for i, a in enumerate(args):
        if a == "--only" and i + 1 < len(args):
            only = [x.strip() for x in args[i + 1].split(",") if x.strip()]
        if a == "--pause" and i + 1 < len(args):
            pause = float(args[i + 1])

    cases = json.load(open(CASES_PATH, encoding="utf-8"))["cases"]
    history = store.load_history()
    existing: dict[str, dict] = {}
    if os.path.exists(RESULTS_PATH):
        try:
            data = json.load(open(RESULTS_PATH, encoding="utf-8"))
            existing = {r["id"]: r for r in data.get("records", [])}
        except ValueError:
            existing = {}

    if not report_only:
        svc = GeminiService()
        if not svc.configured:
            raise SystemExit("GEMINI_API_KEY is not set in the environment.")
        records_map: dict[str, dict] = dict(existing) if (resume or only) else {}
        todo = [c for c in cases if (not only or c["id"] in only) and (not resume or (c["id"] in records_map and not records_map[c["id"]].get("error")))]
        print(f"running {len(todo)} cases (pause {pause}s)")
        for idx, case in enumerate(todo, 1):
            print(f"[{idx}/{len(todo)}] {case['id']} ({case['category']}) ...", flush=True)
            rec = run_case(svc, case, history, pause)
            if rec.get("error"):
                print("   ERROR:", rec["error"])
            else:
                s = rec["scores"]
                print(f"   kept={s['kept_cards']} matched={s['matched_cards']}/{s['expected_cards']} extra={s['extra_cards']} "
                      f"rec_ok={s.get('recurrence_ok')} quiz={s.get('quiz_generated')} "
                      f"grades={s.get('grade_right_ok')}/{s.get('grade_wrong_ok')} "
                      f"ms={{{', '.join(f'{k}:{v}' for k, v in rec['latency_ms'].items())}}}", flush=True)
            records_map[case["id"]] = rec
            ordered = [records_map[c["id"]] for c in cases if c["id"] in records_map]
            json.dump({"generated_at": time.strftime("%Y-%m-%d %H:%M:%S KST", time.gmtime(time.time() + 9 * 3600)),
                       "cases_file": "bench/cases.json", "records": ordered},
                      open(RESULTS_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            time.sleep(max(0.0, pause))
        print("budget:", json.dumps(svc.budget.snapshot(), ensure_ascii=False))
        records = [records_map[c["id"]] for c in cases if c["id"] in records_map]
    else:
        records = [existing[c["id"]] for c in cases if c["id"] in existing]

    # Always re-score stored results against the current labels and guard version.
    _by_id = {c["id"]: c for c in cases}
    for r in records:
        if r.get("result"):
            r["scores"] = evaluate_case(_by_id[r["id"]], r["result"], r.get("transcript", ""))

    agg = aggregate(cases, records)
    json.dump({"generated_at": time.strftime("%Y-%m-%d %H:%M:%S KST", time.gmtime(time.time() + 9 * 3600)),
               "summary": agg,
               "records": records},
              open(RESULTS_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    write_report(cases, records, agg)
    print(json.dumps({k: v for k, v in agg.items() if k not in ("per_case",)}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
