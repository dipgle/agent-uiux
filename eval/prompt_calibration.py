#!/usr/bin/env python3
"""
Per-model prompt variant generator + calibrator.

Adds a new candidate model to the cascade without breaking benchmark
fairness. For each golden intent, generates a model-family-tuned prompt,
then verifies semantic equivalence via lib.prompt_equivalence.

The fairness problem (why this exists):
  Models with different training interpret the SAME prompt differently.
  qwen3-coder expects markdown headers; claude-sonnet expects XML tags;
  deepseek-r1 needs thinking-mode activation; gpt-5-codex parses tool tags.
  A "fair" stress benchmark must use prompts that elicit the SAME intent
  across models — meaning per-model rewrites verified by a meta-judge.

Usage:
    python3 eval/prompt_calibration.py --new-model executor-paid
        # generates eval/prompts/<intent_id>/executor-paid.md for all golden
        # intents, verifies equivalence, writes only those that pass

    python3 eval/prompt_calibration.py --new-model executor-paid \\
        --intent G-003 --iterate 3
        # focus on one intent, retry up to 3 times if equivalence fails

    python3 eval/prompt_calibration.py --audit
        # re-verify all existing variants against current canonical text
        # (run after editing intents.json)

Cost estimate: ~$0.04 per (intent × model) for generate+verify (Sonnet write
+ Opus check). Full 16-intent calibration of one new model: ~$0.64.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "orchestrator"))

from lib import devlog, litellm_client, prompt_equivalence  # noqa: E402

INTENTS_JSON = ROOT / "eval" / "golden" / "intents.json"


GENERATE_SYSTEM = """You rewrite a UI generation prompt for a specific target LLM model so that the SEMANTIC INTENT is preserved while the SURFACE FORM matches what that model family is trained on.

You will be given:
  - the canonical prompt (what we want generated)
  - the target model family + its preferred prompt style

Rewrite the canonical prompt so the target model interprets it identically. The intent, scope, constraints, output format expectation, and implicit difficulty MUST be preserved. Only the framing changes.

Surface-form hints:
  - claude family   → conversational; use XML-like tags for structure (<task>, <constraints>, <output>)
  - gpt family      → numbered list of requirements; explicit "Output JSON" marker
  - qwen-coder      → markdown headers; code-block-heavy; explicit JSON schema example
  - deepseek-r1     → terse imperatives; activate thinking mode with "Reason step-by-step"
  - gemini family   → bullet lists with explicit examples; long-context tolerant
  - local Tier B    → shorter context; strip examples; pack constraints densely
  - groq/cerebras   → terse — these are speed-tier; brevity matters

Output strict JSON:
{
  "variant_prompt": "<the rewritten prompt as plain text>"
}"""


def _family_hint(model_id: str) -> str:
    m = model_id.lower()
    if "claude" in m:
        return "claude family"
    if "gpt" in m or "codex" in m:
        return "gpt family"
    if "qwen3-coder" in m or "qwen-coder" in m:
        return "qwen-coder"
    if "deepseek-r1" in m:
        return "deepseek-r1"
    if "gemini" in m:
        return "gemini family"
    if "groq" in m or "cerebras" in m:
        return "groq/cerebras"
    if "ollama" in m or m in {"researcher-text", "researcher-vision",
                              "planner", "executor", "reviewer"}:
        return "local Tier B"
    return "unknown family — default to neutral concise form"


def generate_variant(canonical: str, model_id: str, *,
                     iterate_hint: str | None = None,
                     feature_id: str = "") -> str:
    family = _family_hint(model_id)
    iter_clause = (f"\n\nPrior attempt diverged: {iterate_hint}. "
                   f"Fix by aligning more tightly to canonical."
                   if iterate_hint else "")
    prompt = (
        f"Target model: `{model_id}`\n"
        f"Target family: {family}\n\n"
        f"Canonical prompt:\n─────\n{canonical}\n─────"
        f"{iter_clause}\n\n"
        f"Rewrite for the target. Output JSON {{variant_prompt: \"...\"}}."
    )
    result, _meta = litellm_client.call_json(
        role="meta.prompt_generator",
        model="executor-paid",  # Sonnet — cheaper than Opus for rewrites
        prompt=prompt,
        system=GENERATE_SYSTEM,
        feature_id=feature_id,
        temperature=0.3,
        est_cost=0.005,
    )
    return str(result.get("variant_prompt", "")).strip()


def calibrate_one(intent_id: str, intent_text: str, model_id: str,
                  max_iters: int = 3) -> bool:
    """Generate + verify a variant for (intent_id, model_id). Save if it passes.

    Returns True if a passing variant was saved.
    """
    iter_hint: str | None = None
    feature_id = f"calibration-{intent_id}-{model_id}"
    for attempt in range(1, max_iters + 1):
        variant = generate_variant(intent_text, model_id,
                                   iterate_hint=iter_hint,
                                   feature_id=feature_id)
        if not variant:
            print(f"  [{intent_id} → {model_id}] attempt {attempt}: empty variant, abort")
            return False
        verdict = prompt_equivalence.check(intent_text, variant,
                                           feature_id=feature_id)
        print(f"  [{intent_id} → {model_id}] attempt {attempt}: "
              f"score={verdict.score:.2f} "
              f"axes(task={verdict.task:.2f} scope={verdict.scope:.2f} "
              f"cons={verdict.constraints:.2f} out={verdict.output:.2f} "
              f"diff={verdict.difficulty:.2f}) "
              f"→ {verdict.recommendation}")
        if verdict.passes:
            path = prompt_equivalence.save_variant(intent_id, model_id, variant, verdict)
            print(f"  [{intent_id} → {model_id}] SAVED {path.relative_to(ROOT)}")
            return True
        iter_hint = verdict.iterate_hint or verdict.diff_summary

    devlog.log_decision(
        actor="meta.prompt_calibration", feature_id=feature_id,
        decision="calibration_failed",
        rationale=f"{max_iters} attempts; last score={verdict.score:.2f}",
    )
    print(f"  [{intent_id} → {model_id}] FAILED after {max_iters} attempts")
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--new-model", required=False,
                    help="logical model name (matches infra/litellm.yaml)")
    ap.add_argument("--intent", default=None,
                    help="restrict to one intent id (e.g. G-003)")
    ap.add_argument("--iterate", type=int, default=3,
                    help="max iterations before giving up per cell")
    ap.add_argument("--audit", action="store_true",
                    help="re-verify all existing variants; do not generate new ones")
    args = ap.parse_args()

    corpus = json.loads(INTENTS_JSON.read_text())["intents"]
    if args.intent:
        corpus = [i for i in corpus if i["id"] == args.intent]
        if not corpus:
            print(f"intent {args.intent} not in corpus", file=sys.stderr)
            return 2

    if args.audit:
        # Walk existing eval/prompts/, re-verify each against canonical.
        prompts_dir = ROOT / "eval" / "prompts"
        if not prompts_dir.exists():
            print("no variants to audit")
            return 0
        n_total = n_pass = 0
        for intent in corpus:
            d = prompts_dir / intent["id"]
            if not d.exists():
                continue
            for variant_path in d.glob("*.md"):
                n_total += 1
                model_id = variant_path.stem
                v = variant_path.read_text(encoding="utf-8")
                # Strip front-matter comments before re-verify.
                body = "\n".join(l for l in v.splitlines()
                                 if not l.startswith("<!--"))
                verdict = prompt_equivalence.check(
                    intent["intent"], body,
                    feature_id=f"audit-{intent['id']}-{model_id}")
                tag = "OK" if verdict.passes else "DRIFT"
                print(f"  {tag} {intent['id']} → {model_id}: "
                      f"score={verdict.score:.2f}")
                if verdict.passes:
                    n_pass += 1
        print(f"\nAudit: {n_pass}/{n_total} variants still equivalent")
        return 0 if n_pass == n_total else 1

    if not args.new_model:
        print("--new-model required (or use --audit)", file=sys.stderr)
        return 2

    print(f"Calibrating prompts for `{args.new_model}` "
          f"({_family_hint(args.new_model)})")
    print(f"Corpus: {len(corpus)} intent(s); max {args.iterate} iters per cell\n")
    n_pass = 0
    for intent in corpus:
        if calibrate_one(intent["id"], intent["intent"],
                         args.new_model, max_iters=args.iterate):
            n_pass += 1
    print(f"\nDone: {n_pass}/{len(corpus)} intents calibrated for {args.new_model}")
    return 0 if n_pass == len(corpus) else 1


if __name__ == "__main__":
    sys.exit(main())
