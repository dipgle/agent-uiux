#!/usr/bin/env bash
# Ported from agent-mv (video) project — adapted for UI/UX pipeline.
# Supervisor daily cron — runs at 02:00 local.
# Add to crontab:
#   0 2 * * * cd /path/to/uiux && bash orchestrator/cron/daily.sh > logs/cron-daily.log 2>&1

set -euo pipefail
cd "$(dirname "$0")/../.."

# Activate venv if present.
if [ -f venv/bin/activate ]; then
    source venv/bin/activate
fi

echo "=== $(date) — daily cron start ==="

# 1. System audit (recent failures, stale UCs, untested TCs, breaker status)
python orchestrator/supervisor/audit.py

# 2. Cost roll-up (appends ## Cost rollup block to today's daily report)
python orchestrator/supervisor/cost_rollup.py

# 3. Fetch CI outcomes (lighthouse + axe reports from out/*/)
python orchestrator/supervisor/fetch_outcomes.py

# 4. Auto-promote canaries + regression check
# auto_promote.py + regression_check.py handled by separate cron entries
python orchestrator/supervisor/auto_promote.py

echo "=== $(date) — daily cron done ==="
