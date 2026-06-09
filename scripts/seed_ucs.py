#!/usr/bin/env python3
"""
Seed the canonical UC-001..005 + TC-001..005 (RED) into logs/devlog.sqlite.

Mirrors docs/use-cases.md + docs/test-cases.md. Run once on fresh clone.

Idempotent: re-running won't duplicate (uses INSERT OR REPLACE on PK).
"""
from __future__ import annotations
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "logs" / "devlog.sqlite"

NOW = datetime.now(timezone.utc).isoformat(timespec="seconds")

USE_CASES = [
    ("UC-001", "Researcher tìm 5-8 reference từ free sources",
     "qwen2.5-vl:7b + qwen3:8b (Gemini Flash escalation)",
     "Intent non-empty; Playwright + sources reachable",
     "1) parse intent -> keywords; 2) scrape dribbble/v0/bolt/awwwards/shadcn; 3) VL rank; 4) top 5-8 -> pattern.json",
     "Playwright fail -> manual reference.json; VL miss -> escalate Gemini Flash"),
    ("UC-002", "Planner sinh spec.md (component tree + props + states + edge cases)",
     "qwen3:32b-thinking (Opus escalation)",
     "pattern.json exists (UC-001 done)",
     "1) load intent + pattern + design-system; 2) thinking-mode tree; 3) write spec.md; 4) self-score completeness",
     "completeness<=3 -> escalate Opus; token>32K -> split feature"),
    ("UC-003", "Executor sinh FE files + Playwright screenshot",
     "qwen3-coder:30b MoE (Sonnet escalation)",
     "spec.md exists; design-system.json loaded",
     "1) load spec; 2) gen file tree; 3) npm build; 4) Playwright screenshot 1280x720",
     "build fail -> escalate Sonnet (Tier A) 2 iter; still fail -> Opus"),
    ("UC-004", "Reviewer chấm a11y/perf/brand -> critique.json (loop max 3)",
     "deepseek-r1:14b (Opus escalation)",
     "Executor done (build pass, screenshot taken)",
     "1) load spec+diff+screenshot; 2) R1 critique a11y/perf/brand/code; 3) write critique.json; 4) approved=DONE, rejected=loop UC-003",
     "3 iter fail -> Adjudicator Opus 3-way; FP>20% -> swap family"),
    ("UC-005", "Supervisor cron daily/weekly: audit + propose + auto-promote champion",
     "orchestrator/supervisor scripts (cron-driven)",
     ">=30 rows in model_runs view; champions/ has incumbent",
     "daily: audit+cost_rollup+fetch_outcomes; weekly: scan+regression_check+propose+auto_promote+evolve_champions",
     "smoke<80% golden -> reject; cost over cap -> breaker open 24h"),
]

TEST_CASES = [
    ("TC-001", "UC-001", "Researcher returns >=5 patterns + VL caption",
     "1) pipeline --role researcher; 2) assert pattern.json; 3) len>=5; 4) keys url/screenshot/vl_caption/vl_score>=3",
     "all assertions pass; model_runs rows added role=researcher"),
    ("TC-002", "UC-002", "Planner sinh spec.md có component_tree + props + a11y_notes",
     "1) seed pattern.json; 2) pipeline --role planner; 3) spec.md >=300 lines; 4) regex match sections; 5) completeness>=4",
     "all assertions pass"),
    ("TC-003", "UC-003", "Executor build pass + screenshot cho AnalyticsKpiCard",
     "1) seed spec; 2) pipeline --role executor; 3) file exists; 4) npm build exit 0; 5) screenshot >10KB; 6) build_pass=1",
     "all assertions pass"),
    ("TC-004", "UC-004", "Reviewer phát hiện a11y missing alt -> critique approved=false",
     "1) seed src/ thiếu alt; 2) seed screenshot+spec; 3) pipeline --role reviewer; 4) critique.json exists; 5) approved==false; 6) issues có img-alt",
     "all assertions pass"),
    ("TC-005", "UC-005", "daily.sh chạy không lỗi + viết daily-<date>.md",
     "1) seed >=30 mock runs; 2) bash daily.sh; 3) exit 0; 4) daily-YYYY-MM-DD.md >=50 lines; 5) sections Cost/Failures/Stale; 6) devlog note refId=supervisor:daily",
     "all assertions pass"),
]


def main() -> int:
    if not DB.exists():
        print(f"ERROR: {DB} missing — run scripts/bootstrap_devlog.py first",
              file=sys.stderr)
        return 2

    with sqlite3.connect(DB) as db:
        for uc in USE_CASES:
            db.execute(
                """INSERT OR REPLACE INTO use_cases
                   (id, title, actor, preconditions, main_flow, alt_flow,
                    status, created_at, updated_at)
                   VALUES (?,?,?,?,?,?, 'active', ?, ?)""",
                (*uc, NOW, NOW),
            )
        for tc in TEST_CASES:
            db.execute(
                """INSERT OR REPLACE INTO test_cases
                   (id, use_case_id, title, steps, expected,
                    status, created_at, updated_at)
                   VALUES (?,?,?,?,?, 'pending', ?, ?)""",
                (*tc, NOW, NOW),
            )
            db.execute(
                """INSERT INTO test_runs (test_case_id, ts, result, notes)
                   VALUES (?, ?, 'fail', 'RED: no implementation yet')""",
                (tc[0], NOW),
            )

        n_ucs = db.execute("SELECT COUNT(*) FROM use_cases").fetchone()[0]
        n_tcs = db.execute("SELECT COUNT(*) FROM test_cases").fetchone()[0]
        n_runs = db.execute("SELECT COUNT(*) FROM test_runs").fetchone()[0]

    print(f"Seeded: {n_ucs} use_cases, {n_tcs} test_cases, {n_runs} test_runs (RED).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
