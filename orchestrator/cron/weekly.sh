#!/usr/bin/env bash
# Supervisor weekly cron — runs at 09:00 Mon local.
# Add to crontab:
#   0 9 * * 1 cd /path/to/uiux && bash orchestrator/cron/weekly.sh > logs/cron-weekly.log 2>&1

set -euo pipefail
cd "$(dirname "$0")/../.."

if [ -f venv/bin/activate ]; then
    source venv/bin/activate
fi

echo "=== $(date) — weekly cron start ==="

# 1. External scan (HF + arxiv + pricing + OpenRouter + shadcn + GitHub)
python orchestrator/supervisor/scan.py

# 2. Generate improvement proposals from scan findings
python orchestrator/supervisor/propose.py

# 3. Regression check against golden_regression baseline
python orchestrator/supervisor/regression_check.py check || true  # exit 2 on regressions, non-fatal

# 4. Evolve champion / anti-pattern library
python orchestrator/supervisor/evolve_champions.py

# 5. Run auto-promotion (evaluate canaries that finished over the weekend)
python orchestrator/supervisor/auto_promote.py

echo "=== $(date) — weekly cron done ==="
