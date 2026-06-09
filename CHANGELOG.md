# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

(Working towards v0.3.0: Real Tier-1 axe + Lighthouse; Multi-shot N=3 + VL judge.)

## [0.3.0-alpha] — 2026-06-09 (Quality Push begins)

### Added — output quality discipline
- **`orchestrator/lib/playwright_scraper.py`** — Researcher now actually visits dribbble / awwwards / godly / shadcn-blocks via Playwright, screenshots them, captions via VL (qwen2.5-vl). Replaces the LLM-suggest-a-URL theater. Recency floor: ≥2 refs must come from "recent" sources (dribbble_recent / awwwards_trending / godly_grid). Falls back to LLM-suggest when Playwright not installed (logged decision, not silent).
- **`eval/golden/intents.json`** — 16 frozen stress-test intents across 5 difficulty levels (trivial → edge) × 6 categories (dashboard / landing / form / admin / ecommerce / mobile). Each intent has explicit thresholds: min Lighthouse perf/a11y, max axe violations, max bundle KB, expected component count.
- **`eval/judges.json`** — 15 first-class judges (automated metric / LLM / human), each with its own dimensions, verdict type, **bias profile**, and panel weight. NO judge is "ground truth"; every actor that emits a verdict is a model with its own failure modes.
- **`eval/stress_test.py`** — runs corpus × model combos × repeats. Logs every judge's verdict against every cell. CLI: `--quick` (4 cells, ≈5 min), `--full` (≈3 hours), `--difficulty trivial,easy`, `--category dashboard,landing`.
- **`eval/scorecards.py`** — aggregates stress results into:
  - per-generator scorecard (`role × model` capability matrix)
  - per-judge scorecard (verdict count, bias profile, panel weight)
  - **pairwise judge agreement matrix (Cohen's κ)** — surfaces drift when a judge consistently disagrees with the panel
- **`./run.sh stress` + `./run.sh scorecards`** — new wrappers
- `eval/scorecards/` gitignored (regenerated per-installation)

### Added — fresh-clone bootstrap
- `scripts/bootstrap_devlog.py` — idempotent create `logs/devlog.sqlite` from `eval/schema.sql`
- `scripts/seed_ucs.py` — seed UC-001..005 active + TC-001..005 RED
- `./run.sh bootstrap` — convenience wrapper
- README, INSTALL-MAC, INSTALL-LINUX updated with bootstrap step

### Fixed
- **`eval/schema.sql` events table mismatch** — fresh clones crashed on `devlog.append()` because schema dropped the `ref_type` + `session_id` columns that `lib/devlog.py` writes. Restored matching shape with `CREATE TABLE IF NOT EXISTS` + 3 indexes.
- `infra/litellm.yaml` master_key changed from `sk-…` placeholder (cred-scanner false positive) to `os.environ/LITELLM_MASTER_KEY` env-var reference.

### Added — benchmark fairness layer
- **`orchestrator/lib/prompt_equivalence.py`** — meta-judge that verifies per-model prompt variants ask the same thing semantically. Returns score 0-1 with per-axis breakdown (task / scope / constraints / output / difficulty). Variants saved only when ≥0.85 overall AND ≥0.70 on every axis.
- **`eval/prompt_calibration.py`** — per-model prompt variant generator. CLI: `--new-model executor-paid` walks all 16 golden intents, generates a variant tuned to that model's family (Claude family expects XML tags, qwen-coder expects markdown headers, deepseek-r1 expects terse imperatives, etc.), then verifies equivalence. Variants stored in `eval/prompts/<intent_id>/<model_id>.md`. `--audit` re-verifies all variants against current canonical (run after editing `intents.json`).
- **`stress_test.py` honors variants** — loads `eval/prompts/<intent>/<executor_model>.md` when present; falls back to canonical with logged decision so mixed-source cells are flagged in scorecards (not silently averaged).
- New judge `meta.prompt_equivalence` added to `eval/judges.json` (16 judges total). This judge gates the EVALUATION SETUP itself — without it, the benchmark is biased toward whichever model the canonical prompt happens to suit.

### Concept
- **Every agent (AI model OR human) that emits a verdict is a first-class judge** with its own tracked bias profile. Pairwise Cohen's κ tracked over time → judge drift visible in dashboard.
- Stress test treats output quality + per-model capability + per-judge calibration as ONE measurement system. A win cell requires generator AND judge panel agreement.
- Recency floor forces Researcher to ground in 2026 design language (≥2 refs <30 days old), not training-data aesthetic.
- **Models trained differently interpret the same prompt differently.** Standard bench practice (same prompt to every model) is unfair — measures how well a prompt happens to fit, not capability. The prompt-equivalence layer keeps the bench fair when adding new models to the cascade.

## [0.2.0] — 2026-06-09

### Added
- Adopted **agent-mv** (video) project approach: 5-role pipeline + Supervisor cron + cost gate + circuit breaker + champion/challenger auto-promote
- `orchestrator/lib/` core helpers: devlog, litellm_client, cost, cost_gate, circuit_breaker, eval_hook (ported from agent-mv with text-only adaptations)
- `orchestrator/supervisor/` daily-side: audit, cost_rollup, fetch_outcomes
- `orchestrator/supervisor/` weekly-side: scan, propose, regression_check, auto_promote, evolve_champions
- `orchestrator/cron/daily.sh` + `orchestrator/cron/weekly.sh`
- Backfilled `docs/kickoff.md` with vision/actor/success/non-goals/constraints
- Seeded UC-001..005 + TC-001..005 (RED) into `logs/devlog.sqlite`
- `HANDOFF.md`, `CONTRIBUTING.md`, `design-system.example.json`
- `scripts/check_env.py` cross-platform environment validator
- `run.sh` convenience entry point

### Changed
- `eval/schema.sql` extended with view aliases compatible with cost-tracking schema
- Pipeline cost tracking: every model_run event now records `cost.cloud_usd + compute_usd + electricity_usd`

### Skipped (video-specific, intentionally not ported)
- ComfyUI workflows + comfy_client.py (no visual gen in UI/UX)
- c2pa.py (video provenance metadata)
- stock_music.py / eval_brand.py (audio + brand-video specific)
- moderation.py audio rails
- calibrate_panel.py / calibrate_hook.py (video-eval signal weights)

## [0.1.0] — 2026-06-09 (earlier)

### Added
- Initial scaffold (UC-less): `infra/litellm.yaml`, `infra/ollama-setup.sh`, `infra/models.md`
- `orchestrator/pipeline.py` v0 stub
- `.continue/config.yaml` for IDE integration
- `eval/schema.sql` + `eval/dashboard.html` + `eval/golden/` skeleton
- `docs/architecture.md` + `docs/conventions.md`
- `PLAYBOOK.md` defining 4-role pipeline + cascade + evaluation discipline

### Known gaps (addressed in 0.2.0)
- No Supervisor role (5th role)
- No cost gate / circuit breaker
- No champion/challenger machinery
- kickoff.md template-only
- No UCs / TCs seeded
