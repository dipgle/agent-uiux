# Project Kickoff

> **Backfill note 2026-06-09**: Project bootstrap dialog đã bị skip
> ở session đầu (code scaffold trước khi kickoff). Hà signal "tiếp /uiux"
> + "dùng phương án bên agent-mv" → đây là kickoff backfilled từ
> PLAYBOOK.md + agent-mv (video) decisions. Treat as living.

---

## 1. Vision (one paragraph)

Pipeline đa-agent local-first dựng FE (HTML/CSS/React/Vue) end-to-end
bằng model open-source chạy Ollama, samples scrape từ web free
(v0.dev, dribbble, bolt.new, shadcn libs). Cloud frontier chỉ
escalate khi local fail N=2 lần. **Cost/feature là metric trục chính**
— champion/challenger auto-swap khi challenger ≥15% gain + cost ≤
champion. Mục tiêu: dev 1 người tạo dashboard/landing/admin pages
trong phút, không cần Figma → dev handoff.

## 2. Primary actor(s)

- **Solo full-stack dev** đang tăng tốc FE: gõ intent ngắn ("Dashboard
  analytics SaaS, dark mode, Tailwind") → nhận file FE + screenshot
  Playwright trong <5 phút, không rời terminal.
- **Skill level**: senior fullstack (đọc/sửa được TS+React);
  KHÔNG phải designer (lệ thuộc reference từ Researcher).
- **Hardware**: Mac 32GB unified memory; Ollama co-loaded pair
  (Executor 30B MoE + Reviewer 14B) thường trực.

## 3. Success criteria (measurable)

| Metric | Target |
|---|---|
| Executor first-pass build_pass | ≥70% (local Tier B) |
| Reviewer true-positive rate (lỗi thật / total flag) | ≥80% |
| Cost / feature (median) | ≤$0.10 (≥95% feature stay Tier B) |
| End-to-end latency intent → file FE + screenshot | ≤5 phút |
| Lighthouse a11y score median | ≥90 |
| Pipeline uptime (cron supervisor green) | ≥95%/tuần |

## 4. Non-goals (explicit)

- **Không** tự deploy production (Pipeline chỉ generate; deploy là việc khác)
- **Không** quản design system (design-system.json là input bất biến,
  pipeline không tự tune token)
- **Không** chạy hoàn toàn không có API key — Tier A escalation cần
  Anthropic + OpenAI + Groq + OpenRouter keys
- **Không** thay thế Figma — chỉ generate từ text intent + reference URLs
- **Không** support mobile-native (React Native, Flutter) — chỉ web FE

## 5. Constraints

| Loại | Constraint |
|---|---|
| **Stack** | Python orchestrator + LiteLLM proxy + Ollama; FE output là TS+React HOẶC HTML+Tailwind |
| **Hardware floor** | Mac 32GB / Linux 32GB / Win 32GB (qwen3-coder:30b RAM-bound) |
| **License hygiene** | COMMERCIAL_MODE=1 default → chỉ Apache 2.0 / MIT / CC0 models; COMMERCIAL_MODE=0 cho personal use bật được FLUX.1-dev family etc. |
| **Cost cap** | $5/feature hard, $50/ngày, $500/tháng — cost_gate.py enforce |
| **Privacy** | Mọi prompt + output stored ở `logs/devlog.sqlite` LOCAL ONLY; không telemetry cloud |
| **Approach** | Theo `agent-mv` (video) project pattern — 5 roles + Supervisor cron + cascade + circuit breaker + champion/challenger |

## 6. Initial use cases (seed list)

| ID | Title | Status | Actor | TC seed |
|---|---|---|---|---|
| UC-001 | Researcher tìm 5–8 reference từ free sources | active | local VL+qwen3 | TC-001 |
| UC-002 | Planner sinh spec.md (component tree, props, states, edge cases) | active | qwen3:32b | TC-002 |
| UC-003 | Executor sinh FE files + Playwright screenshot | active | qwen3-coder:30b | TC-003 |
| UC-004 | Reviewer chấm a11y/perf/brand → critique.json (loop max 3) | active | deepseek-r1:14b | TC-004 |
| UC-005 | Supervisor cron daily/weekly: audit + propose + auto-promote champion | active | supervisor scripts | TC-005 |

Mirror đầy đủ ở [use-cases.md](./use-cases.md). Mỗi UC có ≥1 TC
RED trước khi viết implementation code (xem [test-cases.md](./test-cases.md)).

## 7. Open questions

- **Brand spec format**: dùng JSON (như video brand-example.json) hay
  CSS variable file? — DEFAULT JSON với keys `tokens.color`, `tokens.font`,
  `tokens.spacing`, `voice`, `principles`. Revisit nếu user push back.
- **Researcher scraping**: native Playwright vs Firecrawl MCP vs manual
  reference.json fallback? — DEFAULT pipeline.py stub Playwright + manual
  fallback (port từ video pattern).
- **MCP web-chat-router**: defer (port từ video sau khi Phase 0 stable).
