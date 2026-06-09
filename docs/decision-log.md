# Decision Log — agent-uiux

Records important decisions, alternatives considered, and the reasoning behind
each. Append at the bottom; never edit historical entries.

---

## 2026-06-09 — Adopt agent-mv architecture pattern

**Decision:** Port the full agent-mv (video) project architecture into agent-uiux:
5-role pipeline with Supervisor cron, cost-centric metric (cloud + compute +
electricity), cascade fallback B → A− → A → S, circuit breaker per service,
champion/challenger auto-promote, eval HTTP + dashboard, cross-platform
hygiene.

**Trigger:** Author signal "dụng phương án bên /agent-mv" after initial
agent-uiux scaffold (`infra/litellm.yaml`, stub `pipeline.py`, basic
`eval/dashboard.html`) was found thinner than the same-family video sibling
that had already shipped Phase 1.

**Skipped (intentionally, video-specific):** `lib/comfy_client.py`,
`lib/c2pa.py`, `lib/stock_music.py`, `lib/moderation.py`, `lib/eval_brand.py`,
`lib/eval_tier2.py` (motion/audio dimensions), `supervisor/calibrate_panel.py`,
`supervisor/calibrate_hook.py`. Also skipped the 6-modality executor split
(image / video / voice / music / caption / lipsync) — UI/UX has a single
text-LLM Executor that emits FE code.

**Replaced (UI/UX-specific):**
- `MAX_PER_VIDEO` → `MAX_PER_FEATURE`
- video brand-example.json → `design-system.example.json` (tokens/voice/principles/stack)
- video Tier-2 dimensions (motion/narrative/pacing/audio) → UI/UX dimensions
  (build / a11y / perf / brand / code_quality / ux_taste)
- video Tier-3 outcome from YouTube/TikTok/IG analytics → Lighthouse + axe
  reports scanned from `out/*/`
- video `runway/pika/sora/elevenlabs/suno` cascade rows → removed
- video scan endpoints (ComfyUI Manager, Civitai, Reddit r/StableDiffusion)
  → replaced with shadcn-ui releases + arxiv cs.HC/cs.SE/cs.PL

**Result:** 8 waves landed in one session.
- Wave 0: backfilled `docs/kickoff.md` + seeded UC-001..005 active + TC-001..005 RED
- Wave 1: `orchestrator/lib/` 6 core modules
- Wave 2: `orchestrator/supervisor/` 8 modules + `orchestrator/cron/{daily,weekly}.sh`
- Wave 3: `eval/schema.sql` 17 views + `eval/serve.py` 16 endpoints + `eval/dashboard.html` 12 tabs
- Wave 4: `orchestrator/pipeline.py` 895 LOC
- Wave 5: HANDOFF + CHANGELOG + CONTRIBUTING + design-system.example.json + check_env.py + run.sh
- Wave 6: INSTALL-MAC.md + INSTALL-LINUX.md
- Wave 7: smoke verification (lib imports OK, supervisor imports OK, schema applies OK, pipeline `--help` OK, serve.py endpoints 200)
- Wave 8: PLAN.md + memory/active-context.md + 103 events in devlog

**Acceptance:**
- [x] `python3 orchestrator/pipeline.py --help` runs without ImportError
- [x] `./run.sh check` reports environment correctly (exit 1 on Py<3.10)
- [x] `python3 eval/serve.py --port 4001` boots; `/health` + `/eval/overview` + `/eval/cost-rollup` + `/eval/tier/{1,2,3}` + `/eval/feature/<id>` all return 200
- [x] `sqlite3 logs/devlog.sqlite` 17 views present, existing data intact
- [x] 6 internal test_runs flipped GREEN (TC-WAVE-1..7 import/schema/HTTP)
- [x] kickoff.md non-empty, UCs UC-001..005 active

**Related:**
- [PLAYBOOK.md](../PLAYBOOK.md) — design quick read
- [HANDOFF.md](../HANDOFF.md) — read-order for new dev/AI
- [CHANGELOG.md](../CHANGELOG.md) version 0.2.0 line
- agent-mv project at `github.com/dipgle/agent-mv` for the reference pattern

---

## 2026-06-09 — Adopt Apache 2.0 license

**Decision:** Use Apache 2.0 for agent-uiux source. Mirrors agent-mv's license
choice and matches the commercial-OK discipline already baked into
`lib/cost_gate.py` (`COMMERCIAL_MODE=1` default).

**Alternatives considered:**
- MIT: simpler but lacks patent grant; rejected — multi-model pipeline touches
  enough patentable surface that explicit patent grant is the safer floor.
- AGPL: would force downstream forks to publish; rejected as too aggressive for
  a tooling library.

**Acceptance:**
- [x] LICENSE file present at repo root
- [x] README.md license section points at LICENSE
- [x] No model weights or model code bundled; all third-party deps remain under
      their own licenses (Qwen / DeepSeek / shadcn-ui).
