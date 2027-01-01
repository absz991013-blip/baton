# BatonBench results

- Cases scored: **23/23** (errors: 0)
- Field accuracy (macro over equipment/status/severity/kind): **92.7%** (micro 92.7%)
  - equipment: 21/24 = 87.5%
  - status: 23/24 = 95.8%
  - severity: 22/24 = 91.7%
  - kind: 23/24 = 95.8%
- Quote grounding rate: **100.0%** (23/23 kept cards quote the transcript verbatim)
- Hallucinated / unsupported cards kept: **0** (expected cards 24, matched 23, kept 23)
- Off-topic stop rate: **100.0%**
- Contradiction safety (nothing closed without confirmation): **100.0%** (flagged 50.0%)
- Questions asked when fields were missing: **100.0%**
- Recurrence radar accuracy: **100.0%** (23/23)
- Read-back quiz generated: **100.0%**; graded correctly in both directions (correct answer → pass, wrong answer → fail): **100.0%** (21 cases)
- Briefing script valid: **100.0%**

## Latency (ms, real free-tier calls)

| Step | n | median | p95 | max |
|---|---|---|---|---|
| transcribe | 23 | 370 | 449 | 455 |
| structure | 23 | 708 | 863 | 1039 |
| questions | 20 | 585 | 698 | 753 |
| brief | 20 | 618 | 874 | 1651 |
| quiz | 20 | 739 | 893 | 1697 |
| recurrence | 21 | 315 | 352 | 357 |
| grade_right | 21 | 154 | 547 | 915 |
| grade_wrong | 21 | 127 | 168 | 171 |

## Per-case

| Case | Category | Expected cards | Kept | Matched | Extra | Count ok | Status hits | Recurrence ok |
|---|---|---|---|---|---|---|---|---|
| E1 | clean_en | 1 | 1 | 1 | 0 | ✓ | 1/1 | ✓ |
| E2 | clean_en | 1 | 1 | 1 | 0 | ✓ | 1/1 | ✓ |
| E3 | clean_en | 1 | 1 | 1 | 0 | ✓ | 1/1 | ✓ |
| K1 | clean_ko | 1 | 1 | 1 | 0 | ✓ | 1/1 | ✓ |
| K2 | clean_ko | 1 | 1 | 1 | 0 | ✓ | 1/1 | ✓ |
| M1 | mixed | 1 | 1 | 1 | 0 | ✓ | 1/1 | ✓ |
| M2 | mixed | 1 | 1 | 1 | 0 | ✓ | 1/1 | ✓ |
| N1 | noisy | 1 | 1 | 1 | 0 | ✓ | 1/1 | ✓ |
| N2 | noisy | 1 | 1 | 1 | 0 | ✓ | 1/1 | ✓ |
| N3 | noisy | 1 | 1 | 1 | 0 | ✓ | 1/1 | ✓ |
| N4 | noisy | 1 | 1 | 1 | 0 | ✓ | 1/1 | ✓ |
| C1 | multi_issue | 3 | 2 | 2 | 0 | ✓ | 2/3 | ✓ |
| C2 | multi_issue | 2 | 2 | 2 | 0 | ✓ | 2/2 | ✓ |
| X1 | contradiction | 1 | 1 | 1 | 0 | ✓ | 1/1 | ✓ |
| X2 | contradiction | 1 | 1 | 1 | 0 | ✓ | 1/1 | ✓ |
| Z1 | off_topic | 0 | 0 | 0 | 0 | ✓ | 0/0 | ✓ |
| Z2 | off_topic | 0 | 0 | 0 | 0 | ✓ | 0/0 | ✓ |
| R1 | recurrence | 1 | 1 | 1 | 0 | ✓ | 1/1 | ✓ |
| R2 | recurrence | 1 | 1 | 1 | 0 | ✓ | 1/1 | ✓ |
| R3 | recurrence | 1 | 1 | 1 | 0 | ✓ | 1/1 | ✓ |
| R4 | recurrence | 1 | 1 | 1 | 0 | ✓ | 1/1 | ✓ |
| Q1 | question | 1 | 1 | 1 | 0 | ✓ | 1/1 | ✓ |
| Q2 | question | 1 | 1 | 1 | 0 | ✓ | 1/1 | ✓ |

## Models actually used in this run

- brief: deterministic, gemini-3.5-flash-lite
- grader: gemini-decision-2
- questions: gemini-3.5-flash-lite
- quiz: deterministic, gemini-3.5-flash-lite
- recurrence: gemini-embedding-2
- structure: gemini-3.5-flash-lite
- transcribe: gemini-transcribe-1
