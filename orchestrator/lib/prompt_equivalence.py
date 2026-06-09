"""
Prompt equivalence checker — verify that per-model prompt variants ask the
SAME thing semantically.

The problem: a stress test that gives the literal same string to qwen3-coder,
claude-sonnet, deepseek-r1, and gpt-5 is NOT a fair benchmark — each model's
training shapes how it interprets instructions. claude-sonnet expects XML
tags; qwen-coder expects markdown + explicit JSON markers; deepseek-r1
expects thinking-mode prompts; gpt-5-codex parses XML-like tool-tag blocks.

Therefore the stress test must use per-model prompt variants. But variants
introduce a new failure mode: variants that mean DIFFERENT things end up
being measured against each other. We need a meta-model to verify
equivalence.

Pipeline:
  canonical_prompt (the human-authored intent in eval/golden/intents.json)
       │
       ▼
  [generate]  per-model variant via Claude Sonnet
       │
       ▼
  [check]    Claude Opus reads canonical + variant → equivalence_score 0-1
       │
       ▼
   score ≥ 0.85  →  variant saved as eval/prompts/<intent_id>/<model_id>.md
   score < 0.85  →  iterate with diff feedback

Cost: every check costs ~$0.01 (Opus reads ~2K tokens). Total budget for
adding 1 new model to the cascade across 16 golden intents: ~$0.16.

The equivalence checker is itself a judge — tracked in eval/judges.json as
`meta.prompt_equivalence`. Its verdicts are logged as kind=meta_eval events
so we can see drift: if its agreement with manual review degrades, we swap.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

from . import devlog, litellm_client

ROOT = Path(__file__).resolve().parents[2]
PROMPTS_DIR = ROOT / "eval" / "prompts"

EQUIVALENCE_SYSTEM = """You verify semantic equivalence between two prompts that ask a model to generate the same UI feature. Models have different training so the SURFACE form may differ, but the INTENT must be identical.

Compare on these axes and score each 0-1:
  task        — same feature being requested?
  scope       — same components in scope?
  constraints — same color mode, framework, accessibility floor, responsive expectations?
  output      — same output format expectation (JSON file tree, single component, etc)?
  difficulty  — same implicit difficulty (vague vs detailed; minimal vs feature-rich)?

Return strict JSON:
{
  "equivalence_score": 0.0-1.0,        // weighted: task 0.3 scope 0.2 constraints 0.2 output 0.2 difficulty 0.1
  "task": 0.0-1.0,
  "scope": 0.0-1.0,
  "constraints": 0.0-1.0,
  "output": 0.0-1.0,
  "difficulty": 0.0-1.0,
  "diff_summary": "<= 200 chars: what differs",
  "recommendation": "accept" | "iterate" | "reject",
  "iterate_hint": "<= 150 chars: what to change in variant to match canonical (if iterate)"
}

Threshold: accept if equivalence_score >= 0.85 AND all axes >= 0.70."""


@dataclass
class EquivalenceVerdict:
    score: float
    task: float
    scope: float
    constraints: float
    output: float
    difficulty: float
    diff_summary: str
    recommendation: str
    iterate_hint: str

    @property
    def passes(self) -> bool:
        return (self.score >= 0.85
                and min(self.task, self.scope, self.constraints,
                        self.output, self.difficulty) >= 0.70)


def check(canonical_prompt: str, variant_prompt: str, *,
          feature_id: str = "",
          checker_model: str = "adjudicator") -> EquivalenceVerdict:
    """Verify that variant_prompt asks the same thing as canonical_prompt.

    Args:
        canonical_prompt: the human-authored intent from intents.json
        variant_prompt:   the model-specific rewritten prompt to verify
        feature_id:       for devlog scoping (use intent_id + model_id)
        checker_model:    logical model name (adjudicator = Claude Opus by default)
    """
    prompt = (
        "Canonical prompt:\n"
        "─────────────────\n"
        f"{canonical_prompt}\n"
        "─────────────────\n\n"
        "Variant prompt (for a different model family):\n"
        "─────────────────\n"
        f"{variant_prompt}\n"
        "─────────────────\n\n"
        "Score equivalence per the rubric. Output strict JSON only."
    )

    t0 = time.time()
    result, _meta = litellm_client.call_json(
        role="meta.prompt_equivalence",
        model=checker_model,
        prompt=prompt,
        system=EQUIVALENCE_SYSTEM,
        feature_id=feature_id,
        temperature=0.1,
        est_cost=0.01,
    )
    latency_ms = int((time.time() - t0) * 1000)

    verdict = EquivalenceVerdict(
        score=float(result.get("equivalence_score", 0)),
        task=float(result.get("task", 0)),
        scope=float(result.get("scope", 0)),
        constraints=float(result.get("constraints", 0)),
        output=float(result.get("output", 0)),
        difficulty=float(result.get("difficulty", 0)),
        diff_summary=str(result.get("diff_summary", ""))[:200],
        recommendation=str(result.get("recommendation", "iterate")),
        iterate_hint=str(result.get("iterate_hint", ""))[:150],
    )

    devlog.append(
        kind="meta_eval", actor="meta.prompt_equivalence",
        ref_type="feature", ref_id=feature_id,
        content={
            "dimension": "prompt_equivalence",
            "checker_model": checker_model,
            "latency_ms": latency_ms,
            "verdict": {
                "score": verdict.score,
                "axes": {
                    "task": verdict.task, "scope": verdict.scope,
                    "constraints": verdict.constraints,
                    "output": verdict.output,
                    "difficulty": verdict.difficulty,
                },
                "diff_summary": verdict.diff_summary,
                "recommendation": verdict.recommendation,
                "passes": verdict.passes,
            },
        },
    )
    return verdict


def load_variant(intent_id: str, model_id: str) -> str | None:
    """Load eval/prompts/<intent_id>/<model_id>.md if present.

    Returns the prompt text or None when no variant exists yet.
    Stress test should call this first; if None, fall back to canonical
    intent from intents.json AND log a decision.
    """
    p = PROMPTS_DIR / intent_id / f"{model_id.replace('/', '_').replace(':', '-')}.md"
    if not p.exists():
        return None
    return p.read_text(encoding="utf-8")


def save_variant(intent_id: str, model_id: str, prompt: str,
                 verdict: EquivalenceVerdict) -> Path:
    """Save a verified variant. Embeds the verdict as front-matter for audit."""
    out = PROMPTS_DIR / intent_id / f"{model_id.replace('/', '_').replace(':', '-')}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    body = (
        f"<!-- equivalence_score: {verdict.score:.3f} "
        f"task={verdict.task:.2f} scope={verdict.scope:.2f} "
        f"constraints={verdict.constraints:.2f} output={verdict.output:.2f} "
        f"difficulty={verdict.difficulty:.2f} -->\n"
        f"<!-- recommendation: {verdict.recommendation} -->\n"
        f"<!-- diff: {verdict.diff_summary} -->\n\n"
        f"{prompt.strip()}\n"
    )
    out.write_text(body, encoding="utf-8")
    return out
