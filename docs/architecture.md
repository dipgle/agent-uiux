# Architecture — UI/UX Multi-Agent Pipeline

Stack 4 roles, local-first, hybrid escalation. Tham khảo [PLAYBOOK.md](../PLAYBOOK.md) cho overview ngắn.

## 1. Roles & Models (Tier B = local frontier mặc định)

| # | Vai | Model chính | RAM | Lý do |
|---|---|---|---|---|
| 1 | **Researcher** | `qwen2.5-vl:7b` + `qwen3:8b` | 5+5 GB | VL đọc screenshot mẫu, qwen3 reason text |
| 2 | **Planner** | `qwen3:32b-thinking` HOẶC `deepseek-r1:14b` | 20 / 9 GB | Thinking → component tree, edge cases |
| 3 | **Executor** | `qwen3-coder:30b` (MoE) | 19 GB | RL-trained SWE-Bench, MoE tốc độ 7B |
| 4 | **Reviewer** | `deepseek-r1:14b` | 9 GB | Khác family executor → tránh groupthink |
| + | Autocomplete | `qwen2.5-coder:3b-base` | 2 GB | FIM tokens, latency <100ms |
| + | Embed | `nomic-embed-text` | 0.3 GB | Semantic @codebase |

## 2. Tier năng lực (cho cascade hybrid)

| Tier | Model | Vai phù hợp |
|---|---|---|
| **S — Frontier Cloud** | Claude Opus 4.7, GPT-5, Gemini 3 Pro | Architect, Adjudicator, taste arbiter |
| **A — Strong Cloud** | Claude Sonnet 4.6, GPT-5 Codex | Executor escalation, Reviewer escalation |
| **A− — Free API** | Groq Llama-3.3, Cerebras, OpenRouter free, DeepSeek-V3 | Fallback trước khi đốt $ |
| **B — Local Frontier** | qwen3-coder:30b, deepseek-r1, qwen3:32b | Default 4 roles |
| **C — Local Fast** | qwen3:8b, qwen-coder:3b-base, VL:7b | Autocomplete, Researcher bulk |
| **W — Web chat farm** *(optional)* | Claude.ai/ChatGPT/Gemini free via browser | Adjudicator vote frontier free |

## 3. Workflow

```
User intent
   │
   ▼
[1 Researcher] scrape 5–8 mẫu free → vision parse → pattern.json
   │
   ▼
[2 Planner] pattern.json + intent → spec.md (wireframe, props, states)
   │
   ▼
[3 Executor] spec.md → file FE + Playwright screenshot
   │
   ▼
[4 Reviewer] diff + screenshot + spec → critique.json
   │
   ├─ approved → DONE
   └─ rejected → loop về [3] với critique.json (max 3 lần)
   │
[Adjudicator] (optional)
   └─ Executor ≠ Reviewer? → Claude Opus / web chat 3-way vote
```

## 4. Cascade escalation

```
Local B (qwen3-coder/r1) → try N=2 lần
   │
   ├─ pass → DONE ($0)
   └─ fail → Tier A− (Groq/Cerebras free API)
        │
        ├─ pass → DONE ($0)
        └─ fail → Tier A (Claude Sonnet via API/CLI)
             │
             ├─ pass → DONE (~$0.10)
             └─ fail → Tier S (Claude Opus / GPT-5)
                  └─ pass → DONE (~$1.00)
```

## 5. Map role → CLI/API/Local

| Role | Default | Escalation | Channel khuyến nghị |
|---|---|---|---|
| Researcher (bulk) | local VL+qwen3 | Gemini Flash free API | API (parallel) |
| Planner (1 shot) | qwen3:32b | Claude Opus | CLI HOẶC API |
| Executor (iterate live) | qwen3-coder:30b | Claude Sonnet | CLI (live edit) |
| Executor (batch) | qwen3-coder:30b | Claude Sonnet | API (parallel) |
| Reviewer (JSON output) | deepseek-r1:14b | Claude Opus | API |
| Adjudicator (judgment) | — | Claude Opus | CLI (manual) |
| Architect (occasional) | — | Claude Opus | CLI |
| Autocomplete | qwen-coder:3b-base | (never) | Local only |

## 6. Hardware strategy (Mac 32GB)

- **A. Sequential swap**: `ollama stop X && ollama run Y`
- **B. Co-loaded pair** (recommended): qwen3-coder:30b (19GB) + deepseek-r1:14b (9GB) thường trực
- **C. 2 Ollama instances**: heavy box port 11434 + light box port 11435

## 7. Nguồn mẫu free (cho Researcher)

- **AI generators**: v0.dev, bolt.new, stitch.withgoogle.com, shadcnstudio.com, 21st.dev, flyonui.com
- **Component libs**: flowbite.com/blocks, daisyui.com, ui.aceternity.com, magicui.design, hyperui.dev, ui.shadcn.com
- **Visual refs**: dribbble.com, awwwards.com, mobbin.com, godly.website

## 8. Orchestrator stack

| Layer | Tool | Config path |
|---|---|---|
| IDE inline | Continue.dev | `.continue/config.yaml` |
| Multi-agent | CrewAI + LangGraph | `orchestrator/` |
| Router | LiteLLM proxy | `infra/litellm.yaml` |
| Browser tool | Playwright + Cline | (cho Researcher scrape + Executor screenshot) |

## 9. Evaluation pipeline

Mọi call đi qua wrapper logging → `logs/devlog.sqlite` events table (kind=`model_run`) + VIEW `model_runs`/`swap_candidates` (xem `eval/schema.sql`).

- Cadence: per-run → daily roll-up → weekly scorecard → monthly canary → quarterly review.
- Swap criteria: ≥30 sample, ≥15% primary metric gain, no >5% regression, canary 1 tuần @ 20% traffic.

## 10. Web chat farm (optional)

MCP server `mcp/web-chat-router/` (sketch sau khi Phase 0 stable). 3 adapter khởi điểm: Perplexity + LMArena + HuggingChat (zero ToS risk).

## 11. Phase rollout

| Phase | Scope | Effort |
|---|---|---|
| 0 | LiteLLM + Ollama + Tier F free API + Continue.dev | 1 ngày |
| 1 | CrewAI 4 roles + golden eval set | 3 ngày |
| 2 | Dashboard + auto-discovery + champion/challenger | 1 tuần |
| 3 | Web chat router MVP (3 adapter) | 3 ngày |
| 4 | Web chat farm scale + account pool | 2 tuần (chỉ nếu ROI rõ) |
