# UI/UX Pipeline — Local Ollama Only

**Mục tiêu**: Dựng FE (HTML/CSS/React/Vue) end-to-end bằng model local 100%, không gọi cloud API. 4 roles phân công rõ ràng, samples lấy từ web free.

## 1. Roles & Models

| # | Vai | Model chính | RAM | Lý do |
|---|---|---|---|---|
| 1 | **Researcher** (so sánh + tìm mẫu) | `qwen2.5-vl:7b` + `qwen3:8b` | 5+5 GB | VL đọc screenshot Dribbble/v0/Stitch; qwen3 reason text scraped |
| 2 | **Planner** (lên kịch bản) | `qwen3:32b-thinking` HOẶC `deepseek-r1:14b` | 20 / 9 GB | Thinking-mode → component tree, user flow, edge cases |
| 3 | **Executor** (thực thi code) | `qwen3-coder:30b` (MoE) | 19 GB | RL-trained SWE-Bench, MoE chạy ~7B speed, tool-call native |
| 4 | **Reviewer** | `deepseek-r1:14b` | 9 GB | Khác family → tránh groupthink; reason a11y/perf |
| + | Autocomplete | `qwen2.5-coder:3b-base` | 2 GB | FIM tokens, latency <100ms |
| + | Embed | `nomic-embed-text` | 0.3 GB | Semantic @codebase search |

## 2. Pull models

```bash
ollama pull qwen2.5-vl:7b
ollama pull qwen3:8b
ollama pull qwen3:32b           # hoặc dùng deepseek-r1:14b
ollama pull deepseek-r1:14b
ollama pull qwen3-coder:30b
ollama pull qwen2.5-coder:3b-base
ollama pull nomic-embed-text
```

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
[3 Executor] spec.md → tạo file FE + Playwright screenshot
   │
   ▼
[4 Reviewer] diff + screenshot + spec → critique.json
   │
   ├─ approved → DONE
   └─ rejected → loop về [3] với critique.json (max 3 lần)
```

## 4. Nguồn mẫu free

**AI generators** (lấy code mẫu trực tiếp):
- v0.dev — Vercel free tier, shadcn output
- bolt.new — full-stack scaffold 1 prompt
- stitch.withgoogle.com — Google free, text/image → code
- shadcnstudio.com — MCP builder
- 21st.dev — community shadcn
- flyonui.com — Tailwind MCP generator

**Component libraries** (clone pattern):
- flowbite.com/blocks
- daisyui.com/components
- ui.aceternity.com
- magicui.design
- hyperui.dev
- ui.shadcn.com

**Visual refs** (vision model parse):
- dribbble.com
- awwwards.com
- mobbin.com
- godly.website

## 5. Hardware constraint (Mac 32GB)

**Strategy A — Sequential swap** (đơn giản, chậm):
```bash
ollama stop <prev_model> && ollama run <next_model>
```

**Strategy B — Co-loaded pair** (recommended):
- Always: `qwen3-coder:30b` (19GB) + `deepseek-r1:14b` (9GB) = exec+review live
- Swap-in: VL → Planner → quay lại exec+review

**Strategy C — 2 Ollama instances** (64GB+ hoặc 2 máy):
```bash
OLLAMA_HOST=:11434 ollama serve &  # heavy: executor + reviewer
OLLAMA_HOST=:11435 ollama serve &  # researcher + planner
```

## 6. Orchestrator

| Tool | Khi nào dùng |
|---|---|
| **CrewAI** | Python, role-based, native Ollama, dễ define 4 roles |
| **LangGraph** | Workflow có loop/branch (reviewer reject → back to executor) |
| **Bash + curl** | 50 dòng script tuần tự gọi `/api/generate` |
| **n8n** | No-code UI |

Đề xuất: **CrewAI define roles + LangGraph define reviewer loop**.

Sample CrewAI snippet:
```python
from crewai import Agent, Task, Crew
from langchain_ollama import ChatOllama

llm_exec = ChatOllama(model="qwen3-coder:30b", base_url="http://localhost:11434")
llm_review = ChatOllama(model="deepseek-r1:14b", base_url="http://localhost:11434")

researcher = Agent(role="Researcher", goal="Find 5 UI samples", llm=llm_exec, tools=[scrape_tool, vision_tool])
planner = Agent(role="Planner", goal="Write component spec", llm=ChatOllama(model="qwen3:32b"))
executor = Agent(role="Executor", goal="Implement React component", llm=llm_exec, tools=[file_tool, browser_tool])
reviewer = Agent(role="Reviewer", goal="Critique a11y, perf, brand", llm=llm_review)

crew = Crew(agents=[researcher, planner, executor, reviewer], tasks=[...])
crew.kickoff(inputs={"intent": "Dashboard analytics SaaS"})
```

## 7. Continue.dev config (IDE layer cho vai 3+4)

```yaml
models:
  - name: Executor
    provider: ollama
    model: qwen3-coder:30b
    roles: [chat, edit, apply, agent]
  - name: Reviewer
    provider: ollama
    model: deepseek-r1:14b
    roles: [chat]
  - name: Autocomplete
    provider: ollama
    model: qwen2.5-coder:3b-base
    roles: [autocomplete]
  - name: Embed
    provider: ollama
    model: nomic-embed-text
    roles: [embed]
```

Researcher + Planner chạy **ngoài IDE** qua CrewAI script (cần vision + multi-step).

## 8. Quick start

```bash
# 1. Pull all models
bash setup.sh

# 2. Boot Ollama
ollama serve &

# 3. Run pipeline với intent
python pipeline.py --intent "Landing page SaaS analytics, dark mode, Tailwind"

# Output: ./out/<timestamp>/
#   ├─ pattern.json
#   ├─ spec.md
#   ├─ src/
#   └─ screenshot.png
```

## 9. Quy tắc vàng

1. **Không dùng instruct model cho autocomplete** — phải `:base` variant (có FIM tokens).
2. **Reviewer phải khác family executor** — tránh đồng tình lỗi.
3. **Ưu tiên MoE** (qwen3-coder) cho agent loop — latency thấp dù model lớn.
4. **Vision chỉ cho Researcher** — Executor không cần, dùng text spec từ Planner.
5. **Không hold 4 model cùng lúc trên 32GB** — chia 2 cluster (alive + on-demand).

## 10. Hybrid extension — thêm cloud model (Claude / Codex / GPT)

**Quan trọng**: cloud có thể gọi qua **CLI hoặc API đều được**, mix tự do trong cùng pipeline. Chọn theo loại task, không theo thói quen.

### 10.1 CLI mode (interactive)
| Tool | Backend | Mạnh ở |
|---|---|---|
| `claude` (Claude Code) | Anthropic | Tool-use sandbox, MCP, agentic edit, sub-agents |
| `codex` (Codex CLI) | OpenAI | Terminal/shell, ffmpeg/bash, diff/patch |
| `aider` | Claude/GPT/local | Pair-programming, git-aware commit |
| `gemini` CLI | Google | Long-context whole-repo review |

→ Dùng khi: dev đang gõ phím trong terminal, muốn agent tự edit file + chạy test.

### 10.2 API mode (programmatic)
| SDK | Dùng khi |
|---|---|
| `anthropic` (Python/TS) | Orchestrator script gọi Claude trong CrewAI/LangGraph |
| `openai` | Tương tự cho GPT-5/Codex |
| **LiteLLM proxy** `:4000` | Unified gateway, route logical name → Ollama HOẶC Claude HOẶC GPT |
| OpenRouter | Pay-as-you-go, 1 key cho hàng chục model |

→ Dùng khi: pipeline tự động batch nhiều shot/component, cần structured output JSON, parallel calls.

### 10.3 Tier năng lực (rút gọn)
| Tier | Model | Vai phù hợp |
|---|---|---|
| S — Frontier | Claude Opus 4.7, GPT-5, Gemini 3 Pro | Architect, Adjudicator, taste arbiter |
| A — Strong cloud | Claude Sonnet 4.6, GPT-5 Codex | Executor escalation, Reviewer escalation |
| B — Local frontier | qwen3-coder:30b, deepseek-r1, qwen3:32b | Default 4 roles cũ |
| C — Local fast | qwen3:8b, qwen-coder:3b-base, VL:7b | Autocomplete, Researcher bulk, Embed |

### 10.4 Map role → CLI/API/Local
| Role | Default | Escalation | Khuyến nghị channel |
|---|---|---|---|
| Researcher (bulk parallel) | local VL+qwen3 | Gemini Flash | **API** (CLI không parallel-friendly) |
| Planner (1 shot/feature) | qwen3:32b | Claude Opus | **CLI HOẶC API** đều OK |
| Executor (iterate live) | qwen3-coder:30b | Claude Sonnet | **CLI** ưu thế (live edit + retry) |
| Executor (batch render) | qwen3-coder:30b | Claude Sonnet | **API** (parallel shot) |
| Reviewer (structured check) | deepseek-r1 | Claude Opus | **API** (JSON output dễ parse) |
| Adjudicator (judgment) | — | Claude Opus only | **CLI** (manual, occasional) |
| Architect (occasional) | — | Claude Opus only | **CLI** |
| Autocomplete | qwen-coder:3b-base | (never) | Local only — latency critical |

### 10.5 Cascade escalation rule
```
Local Tier B  →  try N=2 lần
   │
   ├─ pass → DONE (0$)
   └─ fail → Tier A (Claude Sonnet via API/CLI)
        │
        ├─ pass → DONE (~$0.10)
        └─ fail → Tier S (Claude Opus / GPT-5)
             └─ pass → DONE (~$1.00)
```

### 10.6 LiteLLM proxy config (1 endpoint cho cả local + cloud)
```yaml
model_list:
  - model_name: planner
    litellm_params:
      model: ollama/qwen3:32b
      api_base: http://localhost:11434
  - model_name: planner-hard
    litellm_params:
      model: anthropic/claude-opus-4-7
  - model_name: executor
    litellm_params:
      model: ollama/qwen3-coder:30b
  - model_name: executor-fallback
    litellm_params:
      model: anthropic/claude-sonnet-4-6
  - model_name: reviewer-senior
    litellm_params:
      model: anthropic/claude-opus-4-7
litellm_settings:
  max_budget: 50          # USD/month cap
  cache: true             # Anthropic prompt caching ON
```

Orchestrator (CrewAI/LangGraph) gọi tên logical `planner/executor/reviewer-senior` — LiteLLM route theo escalation rule, swap local↔cloud không sửa code.

### 10.7 Quy tắc vàng hybrid
1. **Local-first cascade** — luôn try local trước, escalate có rule rõ.
2. **Frontier chỉ cho judgment** — Opus không dùng gen `<li>`.
3. **Autocomplete TUYỆT ĐỐI local** — cloud 200-500ms phá UX.
4. **Spend cap qua LiteLLM** — cap $5/feature, hard stop.
5. **Cache aggressive** — Claude prompt caching 90% discount; cache style guide + repo tree.
6. **CLI/API tự do trong cùng pipeline** — Planner CLI, Executor API, Reviewer API, Adjudicator CLI — 1 API key dùng chung.

## 11. Model Evaluation & Continuous Improvement

Mục tiêu: pipeline tự đo từng model qua mỗi run → so sánh alt → swap khi tốt hơn → output cải thiện theo thời gian. KHÔNG dựa cảm tính "model X hot trên Twitter".

### 11.1 Metrics theo role

| Role | Primary metric | Secondary | Cách đo |
|---|---|---|---|
| Researcher | Refs usefulness 1-5 (Planner chấm) | latency, cost | Planner field trong spec.md |
| Planner | Executor first-pass success % | spec completeness 1-5, latency, cost | Executor không reject lần 1? |
| Executor | Build pass %, lint pass %, TS errors=0 | iterations to accept, latency, cost | CI hook auto |
| Reviewer | True-positive rate (lỗi thật) | false-positive rate, agreement w/ Adjudicator | Adjudicator + manual sample audit |
| Adjudicator | Override rate, time-to-decision | — | Log mỗi tie-break |
| Autocomplete | Acceptance rate (user gõ ≥3 chars match) | latency p95 <100ms | Continue.dev telemetry |

### 11.2 Storage — SQLite local `./eval.sqlite`

```sql
CREATE TABLE runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,
  feature_id TEXT,
  role TEXT NOT NULL,         -- researcher|planner|executor|reviewer|adjudicator|autocomplete
  model TEXT NOT NULL,        -- e.g. "ollama/qwen3-coder:30b"
  channel TEXT,               -- cli|api|local
  prompt_hash TEXT,
  output_hash TEXT,
  metrics_json TEXT,          -- {build_pass:1, lint_errors:0, ...}
  accepted INTEGER,           -- 0/1
  iters INTEGER,
  latency_ms INTEGER,
  cost_usd REAL DEFAULT 0
);

CREATE TABLE model_scores (
  role TEXT, model TEXT, week TEXT,
  pass_rate REAL, avg_iters REAL,
  p50_latency_ms INTEGER, p95_latency_ms INTEGER,
  total_cost_usd REAL, sample_n INTEGER,
  PRIMARY KEY (role, model, week)
);

CREATE TABLE swap_candidates (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  role TEXT, incumbent TEXT, challenger TEXT,
  primary_metric TEXT, delta_pct REAL,
  sample_n INTEGER, status TEXT,    -- proposed|canary|promoted|rejected
  started_ts INTEGER, decided_ts INTEGER
);
```

Mỗi step trong pipeline append 1 row `runs`. Orchestrator wrapper:
```python
def call_model(role, model, prompt):
    t0 = time.time()
    out = litellm.completion(model=model, messages=[{"role":"user","content":prompt}])
    db.append_run(role=role, model=model, prompt_hash=h(prompt),
                  output_hash=h(out), latency_ms=int((time.time()-t0)*1000),
                  cost_usd=out._cost)
    return out
```

### 11.3 Cadence

| Cadence | Action |
|---|---|
| Per-run | Auto write `runs` (wrapper) |
| Daily 02:00 | Roll-up → `model_scores` (week bucket) + audit 5 sample failures |
| Weekly Mon 09:00 | Generate scorecard `./eval/scorecard.md` + flag underperformers |
| Monthly | Pull new Ollama tags + HF trending → smoke test → canary candidate |
| Quarterly | Deprecate stale models, full review, archive old `runs` |

### 11.4 Swap criteria (champion/challenger)

Challenger thay incumbent CHỈ khi đủ **4 điều kiện**:
1. ≥30 sample runs cùng role, cùng feature distribution
2. ≥15% improvement primary metric (pass_rate cho Executor, …)
3. KHÔNG regression >5% trên bất kỳ secondary metric (latency, cost)
4. Canary 1 tuần @ 20% traffic vẫn giữ gain

Rejected case auto-log `swap_candidates.status='rejected'` + reason → tránh re-test trùng.

### 11.5 LiteLLM weight routing (live A/B)

```yaml
model_list:
  - model_name: executor
    litellm_params:
      model: ollama/qwen3-coder:30b
      weight: 80                          # champion
  - model_name: executor
    litellm_params:
      model: ollama/qwen3.5-coder:32b     # challenger (giả lập)
      weight: 20                          # canary 20% traffic
```

Sau 100 runs → SQL query compare → promote/reject.

### 11.6 Auto-discovery cron

`./scripts/discover.sh` weekly:
```bash
# 1. Check new model releases
curl -s https://ollama.com/library | jq '.models[] | select(.pulls_24h > 1000) .name' > new.txt
# 2. Smoke test mỗi candidate trên 5 fixed tasks (golden set ./eval/golden/)
for model in $(cat new.txt); do
  ollama pull "$model"
  python smoke_test.py --model "$model" --golden ./eval/golden/ \
    > "./eval/smoke/${model//\//_}.json"
done
# 3. Promote candidate pass ≥80% golden → swap_candidates(status='canary')
python promote.py --pass-threshold 0.8
```

Cloud model: subscribe Anthropic/OpenAI changelog RSS → trigger same flow.

### 11.7 Symptom → Swap action

| Triệu chứng | Hành động đề xuất |
|---|---|
| Executor avg iters >2 | Try newer Qwen-coder; escalate Sonnet sớm hơn; thử DeepSeek-Coder |
| Reviewer false-positive >20% | Swap family (R1 → Llama-3.3); strict prompt; thêm Adjudicator vote |
| Planner spec rỗng >30% | Switch sang thinking-model; tăng context window; escalate Opus |
| Researcher miss key pattern | Thêm Gemini Flash (vol cao); upgrade VL:7b → VL:32b |
| Autocomplete accept <30% | Thử base variant nhỏ hơn (1.5b); xét fine-tune trên codebase |
| Cost cloud >cap | Tăng N retry local trước escalate; cache aggressive; thử DeepSeek-V3 thay Sonnet |

### 11.8 Output quality tracking (cuối cùng — sản phẩm)

Đo chất lượng **FE output** thực tế chứ không chỉ model metric:
- Lighthouse: performance, a11y, best-practices, SEO (auto chạy mỗi PR)
- Visual regression: Playwright screenshot diff vs Figma/spec target
- Bundle size delta
- Time-to-interactive
- User feedback score (1-5 nếu có user test)

Track theo `feature_id` → ghép join với `runs.model` → biết model nào đẻ ra component Lighthouse score cao nhất.

### 11.9 Dashboard `./eval/dashboard.html`

1 file vanilla JS poll SQLite qua HTTP endpoint (pattern lightweight, no framework):
- Leaderboard mỗi role: pass_rate × cost × latency scatter
- 7-day trend per (role, model)
- Swap candidates queue + canary status
- Recent failures: click → xem prompt + output side-by-side
- Cost burndown vs budget cap

### 11.10 Quy tắc vàng evaluation

1. **Mọi call đi qua wrapper logging** — không có "untracked call" trong pipeline.
2. **Golden set bất biến** — 5–10 task fixed, run mỗi candidate. Không sửa golden chỉ để model mới pass.
3. **Primary metric phải khách quan** — build pass, test pass, Lighthouse score. KHÔNG "vibe tốt hơn".
4. **Canary trước promote** — không bao giờ swap 100% traffic ngay.
5. **Save failure verbatim** — prompt + output đầy đủ để debug + dùng làm regression test sau.
6. **Reject reason rõ ràng** — `swap_candidates.status='rejected', reason='latency_regression_8pct'` để 6 tháng sau re-test biết tại sao.
