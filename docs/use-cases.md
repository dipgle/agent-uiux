# Use Cases

Human-readable mirror of the `use_cases` table in `logs/devlog.sqlite`.
The sqlite table is source of truth; this file is for review + onboarding.

Conventions:
- ID format: `UC-001`, `UC-002`, … zero-padded.
- Status: `draft` → `active` → `done` (or `deprecated`).
- Every UC has ≥1 test case in [test-cases.md](./test-cases.md).

---

## UC-001 — Researcher tìm 5–8 reference từ free sources

- **Actor:** Researcher agent (qwen2.5-vl:7b + qwen3:8b local; Gemini Flash escalation)
- **Status:** active
- **Preconditions:** Intent text non-empty; Playwright + nguồn list (PLAYBOOK §4) reachable
- **Main flow:**
  1. Parse intent → topic keywords (e.g. "dashboard analytics SaaS dark mode")
  2. Query `dribbble.com`, `v0.dev`, `bolt.new`, `awwwards.com`, `shadcn libs` via Playwright
  3. Screenshot 8–12 candidate cards; VL model rank theo intent fit
  4. Top 5–8 → `out/<feature>/pattern.json` (URL + screenshot path + VL caption)
  5. log_event kind=artifact refId=pattern.json
- **Alt flow / errors:**
  - Playwright fail → fallback manual `reference.json` (user fills)
  - VL miss all (top-1 score <3/5) → escalate Gemini Flash
- **Test cases:** TC-001

## UC-002 — Planner sinh spec.md (component tree + props + states + edge cases)

- **Actor:** Planner (qwen3:32b-thinking; Opus escalation)
- **Status:** active
- **Preconditions:** `pattern.json` exists (UC-001 done)
- **Main flow:**
  1. Load intent + pattern.json + design-system.json
  2. Thinking-mode reason 3-tier component tree (page → section → atom)
  3. Output `out/<feature>/spec.md`: tree diagram, props table, state matrix, a11y notes, edge cases
  4. Log spec_completeness self-score 1–5
- **Alt flow / errors:**
  - Spec completeness ≤3 → escalate Opus (Tier S)
  - Token over 32K → split feature into sub-features
- **Test cases:** TC-002

## UC-003 — Executor sinh FE files + Playwright screenshot

- **Actor:** Executor (qwen3-coder:30b MoE; Sonnet escalation)
- **Status:** active
- **Preconditions:** spec.md exists; design-system.json loaded
- **Main flow:**
  1. Load spec.md + design-system.json
  2. Generate file tree: `src/pages/...`, `src/components/...`, `src/styles/...`
  3. `npm install` + `npm run build` → CI hook record build_pass
  4. Boot dev server :5173 → Playwright headless screenshot 1280x720
  5. Output `out/<feature>/{src/, screenshot.png, build.log}`
  6. log_event kind=artifact mỗi file
- **Alt flow / errors:**
  - Build fail / TS errors >0 → escalate Sonnet (Tier A), max 2 iter
  - Still fail → escalate Opus (Tier S)
- **Test cases:** TC-003

## UC-004 — Reviewer chấm a11y/perf/brand → critique.json (loop max 3)

- **Actor:** Reviewer (deepseek-r1:14b; Opus escalation)
- **Status:** active
- **Preconditions:** Executor done (build pass, screenshot taken)
- **Main flow:**
  1. Load spec.md + diff + screenshot + design-system.json
  2. R1 critique theo rubric: a11y (axe-core), perf (bundle size, Lighthouse), brand (token compliance), code quality (TS strictness, dead code)
  3. Output `critique.json`: `{approved: bool, issues: [...], score: 1-5}`
  4. Approved → DONE; Rejected → loop về UC-003 với critique.json (max 3 iter)
  5. Sau 3 iter chưa pass → escalate Adjudicator Opus (3-way vote nếu Executor ≠ Reviewer agree)
- **Alt flow / errors:**
  - Reviewer false-positive rate >20% (Adjudicator override) → swap family (R1 → Llama-3.3)
  - Adjudicator tied → log + manual flag, không tự promote
- **Test cases:** TC-004

## UC-005 — Supervisor cron daily/weekly: audit + propose + auto-promote champion

- **Actor:** Supervisor (orchestrator/supervisor scripts, cron-driven)
- **Status:** active
- **Preconditions:** ≥30 run rows trong `model_runs` view; `champions/` đã có incumbent record
- **Main flow (daily 02:00):**
  1. `audit.py` → recent failures, stale UCs, untested TCs → write `eval/reports/daily-<date>.md`
  2. `cost_rollup.py` → aggregate cost per role per day → check vs budget cap
  3. `fetch_outcomes.py` → pull Lighthouse / build pass rate / iter count → feed back vào model_runs
- **Main flow (weekly Mon 09:00):**
  1. `scan.py` → check Ollama library + HF trending → smoke test new candidates trên golden set
  2. `regression_check.py` → re-run champion trên `eval/golden_regression/` ensure no drift
  3. `propose.py` → identify swap candidates (≥30 sample, ≥15% gain, <5% regression any secondary)
  4. `auto_promote.py` → flip canary 20% traffic; nếu sau 1 tuần vẫn giữ gain → 100% promote
  5. `evolve_champions.py` → snapshot champion state vào `eval/champions/<role>-<date>.json`
- **Alt flow / errors:**
  - Smoke test pass rate <80% trên golden → reject candidate, log `swap_candidates.status='rejected'`
  - Cost rollup vượt budget cap → circuit breaker open → block Tier A/S escalation 24h
- **Test cases:** TC-005
