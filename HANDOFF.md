# Handoff — Context cho dev / AI mới nhận project

Mở file này TRƯỚC khi đụng code. Cấu trúc theo thứ tự đọc.

## 1. TL;DR

Multi-agent local-first UI/UX pipeline (5 roles: Researcher → Planner → Executor → Reviewer + Supervisor cron). Sinh FE (HTML/CSS/React/Vue) từ intent text + reference scrape. Ported approach from agent-mv (video) project.

Skeleton chạy được đến mức:
- ✅ Devlog SQLite tracking mọi model call + cost (cloud + compute + electricity)
- ✅ LiteLLM router với cascade B → A− → A → S
- ✅ Cost gate enforces cap per feature/day/month + cascade fallback
- ✅ Circuit breaker per service (LLM timeout, build fail loop, Playwright fail)
- ✅ Supervisor cron (daily audit + cost rollup; weekly scan + propose + auto-promote + regression check)
- ✅ Eval HTTP serve + dashboard skeleton
- ⚠ Researcher scraping = stub (Playwright wrapper TBD; manual `reference.json` fallback works)
- ⚠ Adjudicator role = log decision only, chưa auto-call Opus
- ⚠ MCP web-chat-router chưa scaffold (defer)

## 2. Đọc theo thứ tự

| # | File | Mục đích |
|---|---|---|
| 1 | [README.md](README.md) | Overview + quick start (TBD — port từ video) |
| 2 | [PLAYBOOK.md](PLAYBOOK.md) | Design quick read (1 trang) |
| 3 | [docs/architecture.md](docs/architecture.md) | 5 roles, tier system, workflow chi tiết |
| 4 | [docs/conventions.md](docs/conventions.md) | Quy tắc vàng — model selection, hybrid, eval, privacy |
| 5 | [docs/kickoff.md](docs/kickoff.md) | Vision / actor / success / non-goals / constraints / UCs |
| 6 | [CLAUDE.md](CLAUDE.md) | AI assistant rules (init-project template) |
| 7 | [infra/models.md](infra/models.md) | Model inventory + role mapping |
| 8 | [orchestrator/pipeline.py](orchestrator/pipeline.py) | Entry point — đọc code đây để hiểu flow |
| 9 | [orchestrator/lib/](orchestrator/lib/) | Helper libs (devlog, litellm_client, cost, cost_gate, circuit_breaker, eval_hook) |
| 10 | [orchestrator/supervisor/](orchestrator/supervisor/) | 5th role — autonomous daily/weekly improvements |
| 11 | [eval/schema.sql](eval/schema.sql) | SQL VIEWs cho dashboard |

## 3. Việc cần làm để chạy được end-to-end

### Phase 0 — Setup (1-3 giờ)
1. Chạy `infra/ollama-setup.sh` (Mac/Linux) → pull all models
2. Boot 2 services: Ollama + LiteLLM
3. Copy `.env.example` → `.env`, điền keys nếu cần cloud escalation
4. `python scripts/check_env.py --verbose` → verify all deps green

### Phase 1 — Researcher real scraping (2-4 giờ)
Hiện Researcher manual fill `out/<feature>/reference.json`. Để auto:

| Source | Action |
|---|---|
| `dribbble.com` | Playwright headless click "popular" → screenshot 12 thumbnails → VL caption |
| `v0.dev` | Cookie-based session → list community generations → fetch HTML |
| `bolt.new` | Same pattern qua public templates page |
| `awwwards.com` + `godly.website` | Static scrape (Cheerio-equivalent in BeautifulSoup) |
| `ui.shadcn.com` + `hyperui.dev` + `flowbite.com/blocks` | Static scrape — components đã có HTML public |

### Phase 2 — Smoke test (30 phút)
```bash
python orchestrator/pipeline.py \
    --intent "Dashboard analytics SaaS, dark mode, Tailwind, 4 KPI cards + chart" \
    --feature-id SMOKE-001
```
Nếu chạy đến `out/SMOKE-001/screenshot.png` không lỗi = Phase 0+1 thành công. Critique không bắt buộc pass ở smoke.

### Phase 3 — Real feature (1-2 ngày tinh chỉnh)
- Tinh chỉnh prompt template trong `pipeline.py` PLANNER_SYSTEM / EXECUTOR_SYSTEM
- Tạo `design-system.json` riêng (clone `design-system.example.json`)
- Add reference set vào `eval/golden/` để regression catch breakage
- Iterate khi Reviewer reject

## 4. Stub-marked components (cần fill khi mở rộng)

| Component | Trạng thái | File |
|---|---|---|
| Researcher Playwright scrape | manual fill JSON | `orchestrator/pipeline.py:researcher()` |
| Adjudicator auto-call Opus | log decision only | `orchestrator/pipeline.py:main()` cuối |
| Web chat router MCP | chưa build | (xem `docs/architecture.md` Section 10) |
| Auto-discovery cron | partial (scan.py) | `eval/discover.sh` TBD |
| Dashboard data fetch | UI có, API skeleton OK | `eval/dashboard.html` ↔ `eval/serve.py` |

## 5. AI assistant hand-off pattern

Project có `CLAUDE.md` với rules cứng cho AI assistant (TDD, devlog everything, use-case first, question discipline). Khi mở project trong Claude Code / Cursor / Cline:

1. AI tự read `CLAUDE.md` + `docs/kickoff.md`
2. Nếu `kickoff.md` trống → AI sẽ chạy discovery dialog (vision/actor/success/non-goals/constraints/UCs)
3. Sau discovery, AI vào TDD cycle: RED (write failing test) → GREEN (minimum code) → REFACTOR
4. Mọi step log vào `logs/devlog.sqlite` qua MCP project-agent

→ **Bạn không phải dạy AI từ đầu.** Cứ chat tự nhiên ("thêm role brand-checker", "fix Reviewer false-positive trên axe rule color-contrast"), AI sẽ tự đọc context + execute.

## 6. MCP project-agent

`.mcp.json` đăng ký 1 MCP server tên `project-agent` (Rust binary). Tools available:
- `get_context_brief` — load active UCs + warnings (gọi đầu session)
- `next_task`, `scan_health`, `log_event`
- `create_use_case`, `create_test_case`, `record_test_run`
- `list_use_cases`, `list_test_cases`, `recent_events`

AI assistant tự dùng các tools này. Bạn không cần gọi tay.

## 7. Constraint quan trọng (vi phạm = pipeline vỡ)

| Constraint | Lý do |
|---|---|
| Autocomplete model PHẢI là `:base` variant | Instruct model không có FIM tokens → autocomplete sai |
| Reviewer family KHÁC Executor family | Cùng family hay đồng tình lỗi nhau |
| `design-system.json` immutable trong 1 feature run | Token consistency check không pass nếu mid-run swap |
| Devlog events kind=`source` BẮT BUỘC khi consult external URL | Question Discipline rule (xem CLAUDE.md) |
| KHÔNG paste client design system vào free web chat | Privacy + train data leak |
| Code comments in English | Convention (memory: code-comments-english) |

## 8. Khi stuck

1. `cat memory/active-context.md` — xem session trước làm gì
2. `sqlite3 logs/devlog.sqlite "SELECT ts, kind, content FROM events ORDER BY id DESC LIMIT 20"` — gần đây làm gì
3. `cat docs/decision-log.md` — quyết định đã chốt
4. `cat docs/testing-knowledge.md` — edge case đã biết
5. Hỏi AI assistant (Claude / GPT / Cursor / Cline) — đã có CLAUDE.md hướng dẫn

## 9. Supervisor (vai 5) — đã ship

Module supervisor autonomous chạy daily + weekly cron:
- `supervisor/audit.py` — recent failures, stale UCs, untested TCs, breaker status
- `supervisor/cost_rollup.py` — per-feature/role/model spend rollup
- `supervisor/fetch_outcomes.py` — pull Lighthouse + axe reports from `out/*/`
- `supervisor/scan.py` — HF/arxiv/LiteLLM-pricing/shadcn release notes scan
- `supervisor/propose.py` — LLM-generated improvement proposals
- `supervisor/regression_check.py` — re-run champions on `eval/golden_regression/`
- `supervisor/auto_promote.py` — canary 20% → 100% promotion
- `supervisor/evolve_champions.py` — snapshot champion state per role

Cost tracking là first-class: mỗi `model_run` event có `cost.cloud_usd + compute_usd + electricity_usd`. Cost gate ở `lib/cost_gate.py` enforces cap per feature/day/month với cascade fallback.

Setup cron để supervisor chạy auto:
```bash
crontab -e
0 2 * * * cd <project> && bash orchestrator/cron/daily.sh > logs/cron-daily.log 2>&1
0 9 * * 1 cd <project> && bash orchestrator/cron/weekly.sh > logs/cron-weekly.log 2>&1
```

Outputs vào `eval/reports/`:
- `daily-YYYY-MM-DD.md` — daily audit + cost rollup
- `cost-rollup-YYYY-MM-DD.json` — structured cost data
- `scan-YYYY-MM-DD.json` — weekly external scan
- `improvement_queue.md` — pending proposals sorted by priority

Stub phần còn lại (real implementation cần dev fill):
- `auto_promote.py` apply config thay đổi qua mutate `infra/litellm.yaml` weights — đã skeleton; verify trên 1 promotion thực tế
- `propose.py` LLM call route qua `planner` local; cho proposal phức tạp escalate `planner-hard` (Opus)
- `regression_check.py` cần baseline snapshot — chạy `regression_check.py snapshot` 1 lần khởi điểm

## 10. Phase roadmap

| Phase | Status | Effort |
|---|---|---|
| 0. Setup script + Ollama models | ✅ DONE | — |
| 1. Cost tracking + Supervisor cron foundation | ✅ DONE (port from agent-mv) | — |
| 2. Researcher real Playwright scraping | ⏳ TODO | 2-4 giờ |
| 3. Real FE feature end-to-end | ⏳ TODO | 1-2 ngày |
| 4. Outcome API client (Lighthouse CI + axe-core wired) → calibrate eval | ⏳ TODO | 2 ngày |
| 5. Tier 2 reviewer panel ensemble (4 model) | ⏳ TODO | 2 ngày |
| 6. Auto_promote.py: actually mutate litellm.yaml weights + roll back | ⏳ TODO | 2 ngày |
| 7. Eval dashboard data endpoint hardening | ⏳ TODO | 1 ngày |
| 8. Web chat router MCP (Adjudicator vote free) | 🔮 future | 3 ngày |
| 9. Cross-platform install hardening (Win + ARM Linux) | 🔮 future | 3 ngày |
