# Models Inventory — UI/UX Pipeline

Map model logical name → physical → role.

## Local (Ollama)

| Logical | Physical | Role | Size | Notes |
|---|---|---|---|---|
| `planner` | `ollama/qwen3:32b` | Planner | 20 GB | Thinking mode enable |
| `executor` | `ollama/qwen3-coder:30b` | Executor | 19 GB | MoE 3.3B active |
| `reviewer` | `ollama/deepseek-r1:14b` | Reviewer | 9 GB | Different family from executor |
| `researcher-vision` | `ollama/qwen2.5-vl:7b` | Researcher (VL) | 5 GB | Screenshot parse |
| `researcher-text` | `ollama/qwen3:8b` | Researcher (text) | 5 GB | Scraped text reason |
| `autocomplete` | `ollama/qwen2.5-coder:3b-base` | Autocomplete | 2 GB | FIM tokens, base variant |
| `embed` | `ollama/nomic-embed-text` | Embed | 0.3 GB | Semantic @codebase |

## Free Cloud API (Tier A−)

| Logical | Provider | Free quota | Use |
|---|---|---|---|
| `executor-fallback-fast` | Groq Llama-3.3-70B | 14K req/day | Executor escalation 1 |
| `planner-fallback-longctx` | OpenRouter Gemini Flash:free | rate-limited | Planner escalation, long context |
| `reviewer-fallback` | Cerebras Llama-3.3-70B | 8K req/day | Reviewer escalation 1 |

## Paid Cloud (Tier A)

| Logical | Provider | Use |
|---|---|---|
| `executor-paid` | Anthropic Claude Sonnet 4.6 | Executor escalation 2 |
| `reviewer-paid` | Anthropic Claude Sonnet 4.6 | Reviewer escalation 2 |

## Frontier (Tier S — Adjudicator + Architect ONLY)

| Logical | Provider | Use |
|---|---|---|
| `adjudicator` | Anthropic Claude Opus 4.7 | Tie-break Executor ≠ Reviewer |
| `architect` | Anthropic Claude Opus 4.7 | Architecture decisions |

## Champion / Challenger queue

Currently no canary. Add via `swap_candidates` table when new model emerges.

## Update log

| Date | Change | Reason |
|---|---|---|
| 2026-06-09 | Initial inventory | Bootstrap |
