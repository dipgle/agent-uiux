# Cài đặt — macOS (Apple Silicon)

## Yêu cầu hệ thống

| Thành phần | Mức tối thiểu | Khuyến nghị |
|---|---|---|
| OS | macOS 14 Sonoma | macOS 15 Sequoia+ |
| Chip | M1/M2 Pro 32 GB | M3/M4 Max 64 GB+ |
| Storage | 100 GB free | 200 GB+ |
| Network | 50 Mbps | 200 Mbps+ |

> **Intel Mac**: không hỗ trợ — qwen3-coder:30b MoE cần Metal/CUDA, CPU mode quá chậm.

## Bước 1 — Cài Homebrew (nếu chưa có)

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

## Bước 2 — Clone hoặc extract folder

```bash
mkdir -p ~/dev
cd ~/dev
git clone <repo-url> uiux
cd uiux
```

## Bước 3 — Cài tools cơ bản

```bash
brew install python@3.11 sqlite3 git node ollama
```

## Bước 4 — Pull Ollama models

```bash
chmod +x infra/ollama-setup.sh
./infra/ollama-setup.sh
```

Script sẽ pull:
- `qwen2.5-vl:7b` — Researcher vision
- `qwen3:8b` — Researcher text
- `qwen3:32b` — Planner thinking-mode
- `deepseek-r1:14b` — Reviewer
- `qwen3-coder:30b` — Executor MoE
- `qwen2.5-coder:3b-base` — Autocomplete FIM
- `nomic-embed-text` — Embed @codebase

Total ~80 GB. Tốn 30-60 phút tùy network.

## Bước 5 — Python venv + deps

```bash
python3.11 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
playwright install chromium  # optional cho Researcher real scraping
```

## Bước 6 — Cấu hình `.env`

```bash
cp .env.example .env
# Edit .env nếu muốn dùng cloud escalation:
#   ANTHROPIC_API_KEY=...
#   OPENAI_API_KEY=...
#   GROQ_API_KEY=...
#   OPENROUTER_API_KEY=...
#   GOOGLE_API_KEY=...
```

## Bước 7 — Bootstrap devlog + seed UCs

```bash
./run.sh bootstrap
```

Tạo `logs/devlog.sqlite` (6 tables + 17 views) + seed UC-001..005 active + TC-001..005 RED.

## Bước 8 — Verify environment

```bash
./run.sh check --verbose
```

Tất cả `[ OK ]` trừ services chưa boot có thể `[WARN]`.

## Bước 9 — Khởi động services

**Terminal 1** (Ollama):
```bash
ollama serve
```

**Terminal 2** (LiteLLM router):
```bash
cd ~/dev/uiux
source venv/bin/activate
litellm --config infra/litellm.yaml --port 4000
```

(Khi cần, ALL services có thể boot qua tmux/screen session — xem `docs/runbook.md` sau khi port.)

## Bước 10 — Smoke test

```bash
cd ~/dev/uiux
source venv/bin/activate
./run.sh pipeline \
    --intent "Dashboard analytics SaaS, dark mode, Tailwind, 4 KPI cards + bar chart" \
    --feature-id SMOKE-001 \
    --design-system design-system.example.json
```

Output ở `out/SMOKE-001/`:
- `pattern.json` — Researcher 5-8 references
- `spec.md` — Planner component tree
- `src/` — Executor FE files
- `screenshot.png` — Playwright headless render
- `critique.json` — Reviewer chấm

## Bước 11 — Setup cron (autonomous Supervisor)

```bash
crontab -e
# Thêm 2 dòng:
0 2 * * * cd ~/dev/uiux && bash orchestrator/cron/daily.sh > logs/cron-daily.log 2>&1
0 9 * * 1 cd ~/dev/uiux && bash orchestrator/cron/weekly.sh > logs/cron-weekly.log 2>&1
```

## Troubleshooting

| Lỗi | Cách khắc phục |
|---|---|
| `Permission denied: ollama-setup.sh` | `chmod +x infra/ollama-setup.sh` |
| `brew: command not found` | Cài Homebrew (bước 1) |
| Metal out of memory khi load qwen3-coder:30b | `OLLAMA_NUM_PARALLEL=1` env hoặc swap model nhỏ hơn |
| `ollama: connection refused` | Terminal 1 chưa chạy |
| Executor rất chậm (~60s/component) | Verify Metal: `python -c "import torch; print(torch.backends.mps.is_available())"` |
| `litellm: command not found` | `pip install litellm[proxy]` |
| Playwright `chromium not found` | `playwright install chromium` |

## Đặc thù M-series

- Ollama dùng Metal backend tự động
- qwen3-coder:30b MoE trên M3 Max 64GB: ~8s đầu tiên rồi ~3s/component
- Co-loaded Executor+Reviewer (19+9=28GB) thường trực OK trên 32GB+ Mac
- qwen3:32b Planner phải swap-in (không co-loaded với Executor trên 32GB)
- Autocomplete `qwen2.5-coder:3b-base` <100ms latency p95
