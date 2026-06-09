# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

(Working towards Phase 2: Researcher real Playwright scraping.)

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
