# Per-model prompt variants

Each subdirectory is named by golden intent ID (`G-001` … `G-016`). Inside, each `.md` file is a calibrated prompt variant for one logical model name (matches `infra/litellm.yaml`).

## Why this exists

Models trained differently interpret the same prompt differently. Giving the literal canonical intent string to qwen3-coder, claude-sonnet-4-6, deepseek-r1, and gpt-5 is NOT a fair benchmark — each will project the prompt through its own training prior. Sometimes the prompt suits one model's style perfectly; sometimes it suits none. Either way the bench reads as "model X is best" when really "the prompt suits model X".

Solution: per-model variants that preserve semantic intent while changing surface form to match what the model family expects. A meta-judge (`meta.prompt_equivalence`, see `eval/judges.json`) verifies equivalence before a variant is saved.

## Adding a new model to the cascade

```bash
python3 eval/prompt_calibration.py --new-model executor-paid
```

This walks every intent in `eval/golden/intents.json`, generates a variant with Claude Sonnet rewriting the canonical prompt into the new model's preferred style, then checks equivalence with Claude Opus. Variants that score ≥0.85 overall AND ≥0.70 on every axis (task, scope, constraints, output, difficulty) are saved here.

Cost: ~$0.04 per (intent × model) → ~$0.64 for one new model across the 16-intent corpus.

## Auditing after intents change

When you edit `intents.json` (canonical prompt changes), re-verify existing variants:

```bash
python3 eval/prompt_calibration.py --audit
```

Any variant whose equivalence with the new canonical drops below threshold needs regenerating.

## Stress-test integration

`eval/stress_test.py` automatically picks the per-model variant when present, falling back to the canonical text and logging `decision=canonical_prompt_fallback`. Cells that ran with a fallback are flagged in scorecards as "mixed-source" — those results should not be used for cross-model comparison.

## Hierarchy

The Executor's variant is loaded; Researcher/Planner/Reviewer use the same intent (their roles are about responding to spec.md / pattern.json / source files, not interpreting raw user intent). When per-role variants matter (e.g. distinct Reviewer rubrics per model family), this convention will extend — for now, single variant per intent×model.

## Layout

```
eval/prompts/
├── README.md                      ← you are here
├── G-001/
│   ├── executor.md                ← qwen3-coder:30b variant
│   ├── executor-paid.md           ← claude-sonnet-4-6 variant
│   ├── executor-fallback-fast.md  ← groq llama-3.3-70b variant
│   └── ...
├── G-002/
│   └── ...
└── G-016/
    └── ...
```

Each variant file embeds equivalence verdict as HTML-comment front-matter for audit:

```
<!-- equivalence_score: 0.91 task=0.95 scope=0.92 constraints=0.88 output=0.95 difficulty=0.85 -->
<!-- recommendation: accept -->
<!-- diff: variant adds XML tags around constraints block; canonical uses prose -->

<actual prompt text>
```
