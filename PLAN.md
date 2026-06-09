# PLAN — uiux

## Current goal

**Adopt agent-mv (video) approach** — 5-role multi-agent local-first pipeline với cost gate + circuit breaker + Supervisor cron + champion/challenger. Decided 2026-06-09 per user signal "dụng phương án bên /agent-mv". Backfilled bootstrap + ported foundation in this session.

## Status — 2026-06-09 (Hà session)

### ✅ Done (8 waves planned, 5 fully complete)

| Wave | Scope | Files |
|---|---|---|
| 0 | Kickoff backfill + UC-001..005 seed + RED runs + decision events | `docs/kickoff.md`, `docs/use-cases.md`, `docs/test-cases.md`, sqlite `use_cases`/`test_cases`/`test_runs` rows |
| 1 | orchestrator/lib/ core 5 modules | `orchestrator/lib/{devlog,litellm_client,cost,cost_gate,circuit_breaker,eval_hook}.py` |
| 2 | Supervisor 8 modules + 2 cron scripts | `orchestrator/supervisor/{audit,cost_rollup,fetch_outcomes,scan,propose,regression_check,auto_promote,evolve_champions}.py`, `orchestrator/cron/{daily,weekly}.sh` |
| 5 | Project hygiene | `HANDOFF.md`, `CHANGELOG.md`, `CONTRIBUTING.md`, `design-system.example.json`, `scripts/check_env.py`, `run.sh` |
| 6 | Cross-platform install docs | `docs/INSTALL-MAC.md`, `docs/INSTALL-LINUX.md` |

### ✅ Also done in this session

| Wave | Scope | Files |
|---|---|---|
| 3 | Eval stack rebuild | `eval/schema.sql` (17 views, applied to live devlog), `eval/serve.py` (HTTP :4001, 16+ endpoints), `eval/dashboard.html` (KPI + burndown + champions + proposals + canary + failures + stale + breakers + Tier-1/2/3 hist) |
| 4 | Pipeline rewrite | `orchestrator/pipeline.py` 895 LOC: researcher/planner/executor/reviewer/adjudicate(stub)/main; PLANNER + EXECUTOR + REVIEWER system prompts; cascade via cost_gate; circuit_breaker per role |
| 7 | Smoke validation | `./run.sh check` → exit 1 correctly on Python 3.9 (need 3.10+); serve.py boot → 5 endpoints return 200; pipeline `--help` works; lib + supervisor imports OK |
| 8 | Final state | This PLAN.md refreshed; `memory/active-context.md` snapshot; 98 events in devlog; UC counts 5 active, TC counts 5 RED + 6 internal-validation TC-WAVE-* PASS |

## Active decisions

- **Adopted agent-mv approach** — 5-role + Supervisor cron + cost-centric metric. Skipped video-specific modules: comfy_client / c2pa / stock_music / moderation / eval_brand / eval_tier2 motion+audio / calibrate_panel / calibrate_hook.
- **UI/UX dimensions** (replaces video motion/narrative/pacing): build / a11y / perf / brand / code_quality / ux_taste.
- **Design system spec format** = JSON (mirror video brand-example.json structure). File: `design-system.example.json`.
- **Cost cap**: $5/feature, $50/day, $500/month (env-overridable).
- **Cascade**: Local Tier B → Tier A− (Groq/Cerebras/Codestral/OpenRouter free) → Tier A (Sonnet/Haiku) → Tier S (Opus/GPT-5, Adjudicator only).
- **Reviewer family ≠ Executor family** — Reviewer = deepseek-r1, Executor = qwen3-coder (avoid groupthink).
- **`code-comments-english`** rule globally enforced.

## Next-up after Waves 3+4 land

1. Run `python3 orchestrator/pipeline.py --help` — verify imports clean.
2. Run `./run.sh check --verbose` — environment smoke.
3. Run `sqlite3 :memory: < eval/schema.sql` — schema clean.
4. Boot LiteLLM proxy + ollama → try pipeline on intent "Dashboard analytics SaaS, dark mode, Tailwind, 4 KPI cards" with feature-id SMOKE-001 → expect Researcher → Planner → Executor → Reviewer chain to emit model_run events.
5. After GREEN smoke: flip TC-001..005 from `fail` to `pass` (or partial) in sqlite + record_test_run rows. Update docs/test-cases.md status.
6. Setup cron: add daily.sh + weekly.sh entries via `crontab -e`.

## Deferred (post-foundation)

- MCP `mcp/web-chat-router/` scaffold (Adjudicator vote free via web chat).
- Researcher real Playwright scraping (currently stub — uses manual `reference.json` fallback).
- Adjudicator auto-call Opus 3-way vote when Reviewer ≠ Executor agree (currently logs decision only).
- Eval Tier-2 reviewer panel ensemble (4-model vote).
- Auto-promote real config mutation (currently logs decision + writes champion snapshot; doesn't actually swap litellm.yaml weights yet).

## Temporary notes

- Bootstrap dialog was skipped at first scaffold session (10:07 UTC this morning) — backfilled in this session 20:43+ UTC with PLAYBOOK.md + agent-mv adaptations as the implicit kickoff source.
- `decision-log.md` currently inherits init-project template entries (HARD RULE 6/7); should be cleaned up + replaced with uiux-specific decisions in next session.
- Bash session reads of `infra/litellm.yaml` triggered cred-scanner false positives on env-var refs + non-secret placeholder master_key. No real secret exposed.
