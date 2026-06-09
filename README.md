# agent-uiux

Local-first multi-agent pipeline that turns short UI intent + a design system into runnable FE code (TS+React+Vite+Tailwind+shadcn) — with Reviewer critique loops, automatic build verification, Playwright screenshot, and a cost-centric self-improving Supervisor.

Sibling to [agent-mv](https://github.com/dipgle/agent-mv) (the video-generation pipeline) — same architecture pattern adapted from 6-modality video to single-modality web UI.

```
intent + design-system
      │
      ▼
[1 Researcher]  scrape 5-8 references (free sources: dribbble, v0.dev, shadcn libs, awwwards)
      │ → out/<feature>/pattern.json
      ▼
[2 Planner]     thinking-mode → component tree + props + states + a11y notes
      │ → out/<feature>/spec.md
      ▼
[3 Executor]    generate FE files + npm build + Playwright screenshot 1280×720
      │ → out/<feature>/{src/, screenshot.png, build.log}
      ▼
[4 Reviewer]    critique a11y + perf + brand + code_quality   (loop max 3)
      │ → out/<feature>/critique.json
      ▼   approved → DONE
   [Adjudicator]  (Opus 3-way vote if Executor ≠ Reviewer after 3 iters)

[5 Supervisor]  cron daily + weekly: audit / cost rollup / external scan / propose / canary / auto-promote
```

## Why this exists

- **Local-first.** Ollama (qwen3-coder:30b MoE Executor + deepseek-r1:14b Reviewer + qwen3:32b Planner + qwen2.5-vl:7b Researcher) handles ≥95% of features at ~$0 marginal cost (electricity only).
- **Cost-centric metric.** Every model call logs `cloud_usd + compute_usd + electricity_usd`. Cost gate enforces $5/feature, $50/day, $500/month caps with cascade fallback (Tier B → Tier A- free clouds → Tier A paid → Tier S Opus, Adjudicator only).
- **Reviewer family ≠ Executor family** (DeepSeek-R1 vs Qwen3-Coder) — avoids the classic groupthink failure where same-family models echo each other's mistakes.
- **Supervisor 5th role.** Daily audit + cost rollup; weekly external scan (HF trending, arxiv cs.HC/cs.SE/cs.PL, LiteLLM pricing diff, shadcn release notes), proposal generation, canary promotion (≥30 sample, ≥15% gain, ≤5% regression).
- **Champion / challenger discipline.** Auto-promote keeps the production cascade fresh without manual model audit.
- **Devlog SQLite is source of truth.** Every model call, decision, source, artifact, eval result lands in `logs/devlog.sqlite`. Dashboard at `:4001` polls it.

## Quick start

| OS | Guide |
|---|---|
| macOS (Apple Silicon) | [docs/INSTALL-MAC.md](docs/INSTALL-MAC.md) |
| Linux (Ubuntu/Debian) | [docs/INSTALL-LINUX.md](docs/INSTALL-LINUX.md) |
| Windows | TODO — port from agent-mv pattern |

7-step summary (after install):

```bash
./run.sh bootstrap                                      # 1. create devlog + seed UC-001..005
./run.sh setup                                          # 2. pull Ollama models (~80GB)
ollama serve &                                          # 3. local models
litellm --config infra/litellm.yaml --port 4000 &       # 4. proxy
cp .env.example .env                                    # 5. fill cloud keys (optional)
./run.sh check                                          # 6. verify env
./run.sh pipeline \
    --intent "Dashboard analytics SaaS, dark mode, Tailwind, 4 KPI cards + chart" \
    --feature-id DEMO-001 \
    --design-system design-system.example.json          # 7. render
open out/DEMO-001/screenshot.png
```

> **Hardware floor**: 32 GB RAM minimum (qwen3-coder:30b is 19 GB on its own;
> co-loaded with deepseek-r1:14b = 28 GB). Test on the recommended hardware
> before reporting issues. 16 GB Mac/Linux *will* run Ollama but will
> swap-thrash on the 30B Executor.

## What runs out of the box

✅ Devlog SQLite tracking every model call + cost breakdown
✅ LiteLLM router with B → A− → A → S cascade
✅ Cost gate + circuit breaker + cascade fallback
✅ Supervisor cron daily + weekly (audit / cost / scan / propose / regression / canary / evolve)
✅ Eval HTTP server (`:4001`) with 16 endpoints + 12-tab dashboard
✅ 5-role pipeline (Researcher → Planner → Executor → Reviewer + Adjudicator stub)

⚠ Researcher uses LLM-suggested URLs (Playwright real scrape: stub — `--reference-json` manual fallback works)
⚠ Adjudicator 3-way Opus vote logged as decision; auto-call deferred
⚠ `auto_promote.py` logs decisions + writes champion snapshots, but does NOT yet mutate `infra/litellm.yaml` weights (deferred to next iteration)
⚠ axe-core + Lighthouse Tier-1 wiring stub (`eval_hook.run_tier1` accepts signals; CI hook to inject them: TODO)

## Layout

```
.
├── CLAUDE.md                  AI assistant rules (TDD + devlog discipline)
├── HANDOFF.md                 Read-order for new dev/AI
├── PLAYBOOK.md                Design quick read (1 page)
├── design-system.example.json Example design-system JSON
├── docs/
│   ├── kickoff.md             Vision / actor / success / constraints / UCs
│   ├── architecture.md        5 roles + tier system + workflow
│   ├── conventions.md         Model selection + privacy + eval discipline
│   ├── use-cases.md           UC-001..005 mirror of sqlite use_cases
│   ├── test-cases.md          TC-001..005 mirror of sqlite test_cases
│   ├── INSTALL-MAC.md         macOS install
│   └── INSTALL-LINUX.md       Ubuntu/Debian install
├── infra/
│   ├── litellm.yaml           Logical-name → provider mapping + cascade
│   ├── ollama-setup.sh        Pull all Ollama models
│   └── models.md              Model inventory
├── orchestrator/
│   ├── pipeline.py            5-role entry point
│   ├── lib/                   devlog · litellm_client · cost · cost_gate ·
│   │                          circuit_breaker · eval_hook
│   ├── supervisor/            audit · cost_rollup · fetch_outcomes · scan ·
│   │                          propose · regression_check · auto_promote ·
│   │                          evolve_champions
│   └── cron/                  daily.sh · weekly.sh
├── eval/
│   ├── schema.sql             17 views over devlog
│   ├── serve.py               HTTP API :4001
│   ├── dashboard.html         12-tab vanilla-JS dashboard
│   ├── golden/                Pinned regression intent set
│   └── reports/               (gitignored) supervisor outputs
├── logs/                      (gitignored) devlog.sqlite + cron logs
├── memory/                    (gitignored) per-session resumable state
└── scripts/
    └── check_env.py           Cross-platform env validator
```

## License

Apache 2.0 — see [LICENSE](LICENSE).

## Related

- [agent-mv](https://github.com/dipgle/agent-mv) — the sibling video-generation pipeline this is patterned after.
- The 4 model families used (Qwen, DeepSeek, Anthropic, OpenAI) and shadcn-ui all under their own respective licenses.
