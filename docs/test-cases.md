# Test Cases

Human-readable mirror of the `test_cases` table in `logs/devlog.sqlite`.
The sqlite table is source of truth.

Conventions:
- ID format: `TC-001`, `TC-002`, … zero-padded.
- Every TC linked to exactly 1 UC.
- Status reflects latest `test_runs` row: `pending | pass | fail | skipped`.

---

## UC-001 — Researcher

### TC-001 — Researcher returns ≥5 patterns + VL caption for "dashboard analytics SaaS"

- **Use case:** UC-001
- **Status:** pending (RED expected at first run)
- **Steps:**
  1. `python orchestrator/pipeline.py --intent "dashboard analytics SaaS, dark mode, Tailwind" --feature-id TC-001 --role researcher`
  2. Assert `out/TC-001/pattern.json` exists
  3. Parse JSON, assert `len(patterns) >= 5`
  4. Assert each pattern có keys: `url`, `screenshot_path`, `vl_caption`, `vl_score (≥3)`
- **Expected:** All 4 assertions pass; `model_runs` rows added with role=researcher
- **Last run:** — (no implementation yet)
- **Last result:** —

## UC-002 — Planner

### TC-002 — Planner sinh spec.md có component_tree + props_table + a11y_notes

- **Use case:** UC-002
- **Status:** pending
- **Steps:**
  1. Seed `out/TC-002/pattern.json` từ TC-001 pass-state
  2. `python orchestrator/pipeline.py --role planner --feature-id TC-002`
  3. Assert `out/TC-002/spec.md` exists, ≥300 lines
  4. Assert regex match: `^## Component tree`, `^## Props`, `^## States`, `^## A11y`, `^## Edge cases`
  5. Parse spec_completeness self-score from `model_runs.metrics_json`, assert ≥4
- **Expected:** All assertions pass
- **Last run:** —
- **Last result:** —

## UC-003 — Executor

### TC-003 — Executor build pass + screenshot existed cho component "AnalyticsKpiCard"

- **Use case:** UC-003
- **Status:** pending
- **Steps:**
  1. Seed `out/TC-003/spec.md` (AnalyticsKpiCard atomic component)
  2. `python orchestrator/pipeline.py --role executor --feature-id TC-003`
  3. Assert `out/TC-003/src/components/AnalyticsKpiCard.tsx` exists
  4. Run `npm run build` in `out/TC-003/`, assert exit code 0
  5. Assert `out/TC-003/screenshot.png` exists, size >10KB
  6. Parse `model_runs.metrics_json`, assert `build_pass=1`, `ts_errors=0`
- **Expected:** All assertions pass
- **Last run:** —
- **Last result:** —

## UC-004 — Reviewer

### TC-004 — Reviewer phát hiện a11y issue (missing alt) → critique.json approved=false

- **Use case:** UC-004
- **Status:** pending
- **Steps:**
  1. Seed `out/TC-004/src/` với img tag thiếu `alt` attribute
  2. Seed `out/TC-004/screenshot.png` + `spec.md`
  3. `python orchestrator/pipeline.py --role reviewer --feature-id TC-004`
  4. Assert `out/TC-004/critique.json` exists
  5. Parse JSON, assert `approved == false`
  6. Assert `issues` array có ≥1 item với `category="a11y"` + `rule="img-alt"`
- **Expected:** All assertions pass (Reviewer phải catch lỗi cố ý seed)
- **Last run:** —
- **Last result:** —

## UC-005 — Supervisor

### TC-005 — daily.sh chạy không lỗi + viết eval/reports/daily-<date>.md

- **Use case:** UC-005
- **Status:** pending
- **Steps:**
  1. Seed ≥30 mock `model_runs` rows (script `eval/seed_mock.py`)
  2. `bash orchestrator/cron/daily.sh`
  3. Assert exit code 0
  4. Assert `eval/reports/daily-$(date +%Y-%m-%d).md` exists, ≥50 lines
  5. Assert file chứa section `## Cost rollup`, `## Recent failures`, `## Stale UCs`
  6. Verify `logs/devlog.sqlite` có new event kind=note refId=supervisor:daily
- **Expected:** All assertions pass
- **Last run:** —
- **Last result:** —
