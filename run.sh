#!/usr/bin/env bash
# Convenience entry point for macOS/Linux.
#   ./run.sh setup            -> infra/ollama-setup.sh
#   ./run.sh check            -> scripts/check_env.py
#   ./run.sh pipeline ARGS    -> orchestrator/pipeline.py ARGS
#   ./run.sh audit            -> orchestrator/supervisor/audit.py
#   ./run.sh cost             -> orchestrator/supervisor/cost_rollup.py
#   ./run.sh outcomes         -> orchestrator/supervisor/fetch_outcomes.py
#   ./run.sh scan             -> orchestrator/supervisor/scan.py
#   ./run.sh propose          -> orchestrator/supervisor/propose.py
#   ./run.sh regression       -> orchestrator/supervisor/regression_check.py
#   ./run.sh promote          -> orchestrator/supervisor/auto_promote.py
#   ./run.sh evolve           -> orchestrator/supervisor/evolve_champions.py
#   ./run.sh cron-daily       -> orchestrator/cron/daily.sh
#   ./run.sh cron-weekly      -> orchestrator/cron/weekly.sh
#   ./run.sh dashboard        -> python eval/serve.py
#   ./run.sh devlog           -> sqlite3 logs/devlog.sqlite

set -euo pipefail
cd "$(dirname "$0")"

if [ -f venv/bin/activate ]; then
    source venv/bin/activate
fi

cmd="${1:-}"
shift || true

PY="${PYTHON:-python3}"

case "$cmd" in
    setup)        bash infra/ollama-setup.sh ;;
    bootstrap)    "$PY" scripts/bootstrap_devlog.py && "$PY" scripts/seed_ucs.py ;;
    check)        "$PY" scripts/check_env.py "$@" ;;
    pipeline)     "$PY" orchestrator/pipeline.py "$@" ;;
    audit)        "$PY" orchestrator/supervisor/audit.py "$@" ;;
    cost)         "$PY" orchestrator/supervisor/cost_rollup.py "$@" ;;
    outcomes)     "$PY" orchestrator/supervisor/fetch_outcomes.py "$@" ;;
    scan)         "$PY" orchestrator/supervisor/scan.py "$@" ;;
    propose)      "$PY" orchestrator/supervisor/propose.py "$@" ;;
    regression)   "$PY" orchestrator/supervisor/regression_check.py "$@" ;;
    promote)      "$PY" orchestrator/supervisor/auto_promote.py "$@" ;;
    evolve)       "$PY" orchestrator/supervisor/evolve_champions.py "$@" ;;
    stress)       "$PY" eval/stress_test.py "$@" ;;
    scorecards)   "$PY" eval/scorecards.py "$@" ;;
    cron-daily)   bash orchestrator/cron/daily.sh ;;
    cron-weekly)  bash orchestrator/cron/weekly.sh ;;
    dashboard)    "$PY" eval/serve.py "$@" ;;
    devlog)       sqlite3 logs/devlog.sqlite "${@:-}" ;;
    *)
        echo "Usage: ./run.sh <command> [args]"
        echo ""
        echo "Commands:"
        echo "  setup        Install Ollama models (first run)"
        echo "  bootstrap    Create devlog.sqlite + seed UC-001..005 (first run)"
        echo "  check        Verify environment"
        echo "  pipeline     Render a feature (FE files + screenshot)"
        echo "  audit        Daily audit (failures/stale/breakers/cost)"
        echo "  cost         Daily cost roll-up"
        echo "  outcomes     Pull Lighthouse + axe reports from out/*/"
        echo "  scan         External scan (HF/arxiv/pricing)"
        echo "  propose      Generate improvement proposals"
        echo "  regression   Re-run champions on golden_regression set"
        echo "  promote      Run auto-promotion canaries"
        echo "  evolve       Snapshot champion state per role"
        echo "  stress       Run stress-test corpus (--quick / --full / --difficulty)"
        echo "  scorecards   Generate per-model + per-judge scorecards from stress runs"
        echo "  cron-daily   Run daily cron now"
        echo "  cron-weekly  Run weekly cron now"
        echo "  dashboard    Serve eval HTTP dashboard"
        echo "  devlog       Open sqlite3 on logs/devlog.sqlite"
        exit 1
        ;;
esac
