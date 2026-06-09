# Golden Set — UI/UX Pipeline

Fixed tasks used to benchmark candidate models. **Do not modify** once added — modifying golden defeats the purpose.

## Structure

```
golden/
├── 01_button_variants.json     # Component spec → expected JSX
├── 02_form_login.json
├── 03_dashboard_card.json
├── 04_table_responsive.json
├── 05_modal_focus_trap.json
├── 06_dark_mode_toggle.json
├── 07_data_viz_chart.json
├── 08_landing_hero.json
└── ...
```

Each JSON:
```json
{
  "id": "GOLD-01",
  "role": "executor",
  "intent": "Button component with 3 variants (primary, secondary, ghost)...",
  "spec": "...full spec.md content...",
  "expected_metrics": {
    "build_pass": true,
    "lint_errors": 0,
    "ts_errors": 0,
    "a11y_min": 90,
    "lighthouse_perf_min": 90
  }
}
```

## Smoke test

Run candidate against golden set:
```bash
python eval/smoke_test.py --model ollama/qwen3-coder:30b --golden eval/golden/
```

Pass threshold: ≥80% golden tasks meet expected_metrics → eligible for canary.
