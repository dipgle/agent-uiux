# Cài đặt — Linux (Ubuntu/Debian)

## Yêu cầu hệ thống

| Thành phần | Mức tối thiểu | Khuyến nghị |
|---|---|---|
| OS | Ubuntu 22.04 / Debian 12 | Ubuntu 24.04 |
| GPU | NVIDIA 24 GB VRAM (3090/4090) | RTX 4090 / 5090 |
| RAM | 32 GB | 64 GB+ |
| CUDA | 12.1+ | 12.4+ |
| Storage | 100 GB free | 300 GB+ NVMe |

> **CPU-only**: support nhưng rất chậm. qwen3-coder:30b CPU ~120s/component vs ~3s trên GPU.

## Bước 1 — Cài system deps

```bash
sudo apt update
sudo apt install -y python3.11 python3.11-venv python3-pip \
                    sqlite3 git curl build-essential nodejs npm
```

## Bước 2 — Cài NVIDIA driver + CUDA (nếu có GPU)

```bash
# Driver
sudo apt install -y nvidia-driver-550

# CUDA 12.4 toolkit
wget https://developer.download.nvidia.com/compute/cuda/12.4.0/local_installers/cuda-repo-ubuntu2204-12-4-local_12.4.0-550.54.14-1_amd64.deb
sudo dpkg -i cuda-repo-ubuntu2204-12-4-local_12.4.0-550.54.14-1_amd64.deb
sudo apt update
sudo apt install -y cuda-toolkit-12-4

# Verify
nvidia-smi
nvcc --version
```

Reboot sau khi cài driver.

## Bước 3 — Cài Ollama

```bash
curl -fsSL https://ollama.com/install.sh | sh
```

Verify:
```bash
ollama --version
systemctl status ollama  # nếu cài qua systemd
```

## Bước 4 — Clone repo + setup

```bash
mkdir -p ~/dev && cd ~/dev
git clone <repo-url> uiux
cd uiux

chmod +x infra/ollama-setup.sh run.sh scripts/check_env.py
./infra/ollama-setup.sh
```

## Bước 5 — Python venv + deps

```bash
python3.11 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
playwright install chromium  # optional
playwright install-deps      # cài system libs cho Chromium
```

## Bước 6 — Cấu hình `.env`

```bash
cp .env.example .env
# Edit như bước 6 INSTALL-MAC.md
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

## Bước 9 — Khởi động services

Cách 1 — terminal riêng (dev):
```bash
# T1
ollama serve

# T2
cd ~/dev/uiux && source venv/bin/activate
litellm --config infra/litellm.yaml --port 4000
```

Cách 2 — systemd (prod):
```bash
sudo tee /etc/systemd/system/uiux-litellm.service > /dev/null <<EOF
[Unit]
Description=uiux LiteLLM router
After=network.target ollama.service

[Service]
Type=simple
User=$USER
WorkingDirectory=$HOME/dev/uiux
Environment="PATH=$HOME/dev/uiux/venv/bin:/usr/bin"
ExecStart=$HOME/dev/uiux/venv/bin/litellm --config infra/litellm.yaml --port 4000
Restart=on-failure

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now uiux-litellm
```

## Bước 10 — Smoke test

```bash
cd ~/dev/uiux && source venv/bin/activate
./run.sh pipeline \
    --intent "Dashboard analytics SaaS, dark mode, Tailwind, 4 KPI cards + bar chart" \
    --feature-id SMOKE-001 \
    --design-system design-system.example.json
```

## Bước 11 — Setup cron

```bash
crontab -e
0 2 * * * cd $HOME/dev/uiux && bash orchestrator/cron/daily.sh > logs/cron-daily.log 2>&1
0 9 * * 1 cd $HOME/dev/uiux && bash orchestrator/cron/weekly.sh > logs/cron-weekly.log 2>&1
```

## Troubleshooting

| Lỗi | Cách khắc phục |
|---|---|
| `nvidia-smi: command not found` | Driver chưa cài — bước 2 |
| `CUDA out of memory` khi load qwen3-coder | Giảm `OLLAMA_NUM_PARALLEL=1` hoặc swap model nhỏ hơn |
| `ollama: connection refused` | `systemctl start ollama` hoặc `ollama serve` thủ công |
| `playwright: browsers not found` | `playwright install chromium && playwright install-deps` |
| `litellm: ImportError redis` | `pip install redis` nếu bật cache redis trong infra/litellm.yaml |
| Sqlite `database is locked` | Nhiều process viết cùng lúc — giảm parallel hoặc bật WAL: `sqlite3 logs/devlog.sqlite "PRAGMA journal_mode=WAL"` |

## Đặc thù NVIDIA

- Co-loaded Executor (qwen3-coder:30b ~19GB VRAM) + Reviewer (deepseek-r1:14b ~9GB VRAM) = 28GB → cần RTX 4090 (24GB) chỉ load 1 model, swap; cần A6000 (48GB) / 2x4090 / RTX 6000 Ada (48GB) để co-loaded
- Smoke pipeline 1 component: ~5-8s trên RTX 4090
- Researcher VL parallel batch trên 4090: ~12 ref/min
