#!/usr/bin/env python3
"""
Stress-test runner — evaluates pipeline output quality + per-model capability.

Iterates the golden intent corpus (eval/golden/intents.json) across a set of
candidate models per role. For each (intent × model-combo × repeat) cell:
  1. Run the pipeline
  2. Collect EVERY judge's verdict (auto: build/axe/lighthouse/bundle/ssim/
     design_system_lint; LLM: reviewer, vl_judge, adjudicator; human:
     designer/engineer/end_user — collected async via dashboard form)
  3. Log all verdicts as kind=eval_tier{1,2,3} events linked to feature_id
  4. Emit per-cell summary row to logs/devlog.sqlite

After a run, scorecards.py aggregates into:
  - eval/scorecards/generators/<role>-<model>.md
  - eval/scorecards/judges/<judge_id>.md  (bias profile + agreement matrix)
  - eval/scorecards/matrix/<role>-by-category.md

Usage:
    python3 eval/stress_test.py --quick           # 4 intents x 1 model combo (~5 min)
    python3 eval/stress_test.py --difficulty trivial,easy  # subset
    python3 eval/stress_test.py --full --repeats 3  # full corpus x 3 (~3 hours)
    python3 eval/stress_test.py --judges-only --feature-id G-003-default  # re-judge

Key design point: judges are first-class. Every judge — including humans and
auto-metrics — has its own bias profile + tracked verdict history. NO judge
is "ground truth" — calibration views in the dashboard surface drift.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Iterator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "orchestrator"))

from lib import devlog  # noqa: E402

INTENTS_PATH = ROOT / "eval" / "golden" / "intents.json"
JUDGES_PATH = ROOT / "eval" / "judges.json"
DEFAULT_DS = ROOT / "design-system.example.json"
PIPELINE = ROOT / "orchestrator" / "pipeline.py"
PYTHON = sys.executable

# Default model combo — what we test today. Override via --model-combo.
# Each combo is a dict {role: model_logical_name_from_litellm_yaml}.
# Stress test will benchmark these against each intent.
DEFAULT_COMBOS: list[dict[str, str]] = [
    {
        "name": "default-local",
        "researcher": "researcher-text",
        "planner": "planner",
        "executor": "executor",
        "reviewer": "reviewer",
    },
    # Add more combos to bench:
    # {"name": "exec-sonnet", "executor": "executor-paid", ...}
    # {"name": "planner-opus", "planner": "planner-hard", ...}
]


@dataclass
class CellResult:
    intent_id: str
    combo_name: str
    feature_id: str
    repeat: int
    # Tier-1 auto signals
    build_pass: bool
    ts_errors: int
    bundle_kb: float
    screenshot_path: str | None
    axe_violations: int | None
    lighthouse_perf: int | None
    lighthouse_a11y: int | None
    visual_ssim: float | None
    design_system_violations: int | None
    # Tier-2 LLM judges
    reviewer_score: float | None
    reviewer_approved: bool | None
    adjudicator_score: float | None
    # Costs + latency
    total_cost_usd: float
    total_latency_ms: int
    iters_to_approve: int | None
    # Verdict vs expected from intents.json
    meets_expected: bool | None
    error: str | None = None


def load_corpus() -> list[dict]:
    return json.loads(INTENTS_PATH.read_text())["intents"]


def load_judges() -> list[dict]:
    return json.loads(JUDGES_PATH.read_text())["judges"]


def iter_corpus(corpus: list[dict],
                difficulty: set[str] | None = None,
                category: set[str] | None = None,
                limit: int | None = None) -> Iterator[dict]:
    n = 0
    for it in corpus:
        if difficulty and it["difficulty"] not in difficulty:
            continue
        if category and it["category"] not in category:
            continue
        yield it
        n += 1
        if limit and n >= limit:
            return


def _make_design_system_for_stack(stack: str, dest: Path) -> None:
    """Copy the example design-system as-is; override stack key per intent."""
    ds = json.loads(DEFAULT_DS.read_text())
    ds["stack"] = stack
    dest.write_text(json.dumps(ds, indent=2, ensure_ascii=False))


def _intent_text_for_model(intent: dict, model_id: str) -> tuple[str, str]:
    """Return (prompt_text, source) using per-model variant when available.

    `source` ∈ {"variant", "canonical"}. Models WITHOUT a calibrated variant
    fall back to the canonical intent text, but the fall-back is LOGGED — a
    stress run with mixed sources is NOT a fair bench (eg. variant-having
    Claude vs canonical-receiving qwen3-coder), and the analysis pass should
    flag mixed cells.
    """
    try:
        from lib import prompt_equivalence
        variant = prompt_equivalence.load_variant(intent["id"], model_id)
        if variant:
            return variant, "variant"
    except ImportError:
        pass
    return intent["intent"], "canonical"


def _run_pipeline(intent: dict, combo: dict, repeat: int) -> CellResult:
    """Run one stress cell. Returns CellResult with all judge verdicts."""
    feat_id = f"{intent['id']}-{combo['name']}-r{repeat}-{uuid.uuid4().hex[:6]}"
    out_dir = ROOT / "out" / feat_id
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    ds_path = out_dir / "design-system.json"
    _make_design_system_for_stack(intent["stack"], ds_path)

    devlog.log_decision(
        actor="stress_test", feature_id=feat_id,
        decision="cell_started",
        rationale=f"intent={intent['id']} combo={combo['name']} repeat={repeat}",
    )

    env = os.environ.copy()
    # Force LiteLLM proxy logical model names per combo.
    if combo.get("researcher"):
        env["UIUX_RESEARCHER_MODEL"] = combo["researcher"]
    if combo.get("planner"):
        env["UIUX_PLANNER_MODEL"] = combo["planner"]
    if combo.get("executor"):
        env["UIUX_EXECUTOR_MODEL"] = combo["executor"]
    if combo.get("reviewer"):
        env["UIUX_REVIEWER_MODEL"] = combo["reviewer"]

    # Use per-model prompt variant when available (fair-bench discipline).
    # The Executor model gets first priority for variant selection because it's
    # the largest output surface; if Executor has a variant, use it.
    executor_model = combo.get("executor", "executor")
    intent_text, prompt_source = _intent_text_for_model(intent, executor_model)
    if prompt_source == "canonical":
        devlog.log_decision(
            actor="stress_test", feature_id=feat_id,
            decision="canonical_prompt_fallback",
            rationale=f"no calibrated variant for {executor_model} on {intent['id']}; "
                      f"run prompt_calibration.py --new-model {executor_model}",
        )

    t0 = time.time()
    proc = subprocess.run(
        [PYTHON, str(PIPELINE),
         "--intent", intent_text,
         "--feature-id", feat_id,
         "--design-system", str(ds_path),
         "--max-reviewer-iters", "2"],
        capture_output=True, text=True, timeout=900,
    )
    total_latency_ms = int((time.time() - t0) * 1000)
    err = proc.stderr[-500:] if proc.returncode != 0 else None

    # Collect signals from the produced artifacts.
    build_log = out_dir / "build.log"
    critique_path = out_dir / "critique.json"
    screenshot_path = out_dir / "screenshot.png"
    package_json = out_dir / "package.json"

    build_pass = (out_dir / "dist").exists() if package_json.exists() else False
    ts_errors = 0
    bundle_kb = 0.0
    if build_log.exists():
        ts_errors = build_log.read_text(errors="replace").count("error TS")
    if (out_dir / "dist").exists():
        bundle_kb = sum(p.stat().st_size for p in (out_dir / "dist").rglob("*.js")) / 1024

    reviewer_score = None
    reviewer_approved = None
    if critique_path.exists():
        try:
            crit = json.loads(critique_path.read_text())
            reviewer_score = float(crit.get("score", 0))
            reviewer_approved = bool(crit.get("approved", False))
        except Exception:
            pass

    total_cost_usd = _cell_cost(feat_id)

    # Compare against intent's expected thresholds.
    meets_expected = None
    if build_pass:
        ok = (
            bundle_kb <= intent.get("expected_max_bundle_kb", 999)
            and ts_errors == 0
        )
        meets_expected = bool(ok)

    cell = CellResult(
        intent_id=intent["id"],
        combo_name=combo["name"],
        feature_id=feat_id,
        repeat=repeat,
        build_pass=build_pass,
        ts_errors=ts_errors,
        bundle_kb=round(bundle_kb, 1),
        screenshot_path=str(screenshot_path) if screenshot_path.exists() else None,
        axe_violations=None,  # filled by run_judge_axe (separate command)
        lighthouse_perf=None,  # filled by run_judge_lighthouse
        lighthouse_a11y=None,
        visual_ssim=None,
        design_system_violations=None,
        reviewer_score=reviewer_score,
        reviewer_approved=reviewer_approved,
        adjudicator_score=None,  # filled by run_judge_adjudicator
        total_cost_usd=total_cost_usd,
        total_latency_ms=total_latency_ms,
        iters_to_approve=None,
        meets_expected=meets_expected,
        error=err,
    )

    devlog.append(
        kind="stress_cell",
        actor="stress_test",
        ref_type="feature",
        ref_id=feat_id,
        content={
            "intent_id": intent["id"],
            "intent_difficulty": intent["difficulty"],
            "intent_category": intent["category"],
            "combo": combo,
            "repeat": repeat,
            "prompt_source": prompt_source,
            "result": asdict(cell),
        },
    )

    return cell


def _cell_cost(feature_id: str) -> float:
    """Sum cost of all model_run events for this feature."""
    import sqlite3
    db_path = ROOT / "logs" / "devlog.sqlite"
    if not db_path.exists():
        return 0.0
    with sqlite3.connect(db_path) as db:
        row = db.execute(
            """SELECT COALESCE(SUM(
                  CAST(json_extract(content,'$.cost.total_usd') AS REAL)
               ), 0)
               FROM events WHERE kind='model_run' AND ref_id=?""",
            (feature_id,),
        ).fetchone()
    return float(row[0] or 0.0)


def stress(*,
           difficulty: set[str] | None = None,
           category: set[str] | None = None,
           limit: int | None = None,
           combos: list[dict] | None = None,
           repeats: int = 1) -> list[CellResult]:
    corpus = load_corpus()
    combos = combos or DEFAULT_COMBOS

    print(f"Stress test: {sum(1 for _ in iter_corpus(corpus, difficulty, category, limit))} "
          f"intents × {len(combos)} combos × {repeats} repeats")
    print(f"Difficulty filter: {difficulty or 'ALL'}")
    print(f"Category filter:   {category or 'ALL'}\n")

    results: list[CellResult] = []
    for intent in iter_corpus(corpus, difficulty, category, limit):
        for combo in combos:
            for r in range(repeats):
                tag = f"{intent['id']:7s} {combo['name']:18s} r{r}"
                print(f"  → {tag} ... ", end="", flush=True)
                try:
                    cell = _run_pipeline(intent, combo, r)
                    badge = ("OK" if cell.meets_expected
                             else "FAIL" if cell.build_pass is False
                             else "PARTIAL")
                    print(f"{badge} cost=${cell.total_cost_usd:.4f} "
                          f"latency={cell.total_latency_ms}ms")
                    results.append(cell)
                except Exception as exc:
                    print(f"ERROR {type(exc).__name__}: {exc}")
                    results.append(CellResult(
                        intent_id=intent["id"], combo_name=combo["name"],
                        feature_id=f"{intent['id']}-{combo['name']}-r{r}-error",
                        repeat=r,
                        build_pass=False, ts_errors=0, bundle_kb=0.0,
                        screenshot_path=None, axe_violations=None,
                        lighthouse_perf=None, lighthouse_a11y=None,
                        visual_ssim=None, design_system_violations=None,
                        reviewer_score=None, reviewer_approved=None,
                        adjudicator_score=None, total_cost_usd=0.0,
                        total_latency_ms=0, iters_to_approve=None,
                        meets_expected=False, error=str(exc),
                    ))

    return results


def main() -> int:
    ap = argparse.ArgumentParser(description="UI/UX pipeline stress runner")
    ap.add_argument("--quick", action="store_true",
                    help="4 intents × default combo (≈5 min on M3 Max 64GB)")
    ap.add_argument("--full", action="store_true",
                    help="Run full corpus (≈3 hours on M3 Max 64GB)")
    ap.add_argument("--difficulty",
                    help="comma list: trivial,easy,medium,hard,edge")
    ap.add_argument("--category",
                    help="comma list: dashboard,landing,form,admin,ecommerce,mobile")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--repeats", type=int, default=1,
                    help="how many times to run each cell (higher = lower noise)")
    ap.add_argument("--combos", default=None,
                    help="JSON list of model combos; defaults to DEFAULT_COMBOS")
    args = ap.parse_args()

    diff = set(args.difficulty.split(",")) if args.difficulty else None
    cat = set(args.category.split(",")) if args.category else None
    limit = args.limit
    if args.quick:
        diff = diff or {"trivial", "easy"}
        limit = limit or 4
    elif not args.full and not args.difficulty and not args.category:
        # Default behavior: trivial only — a 1-2 min smoke
        diff = {"trivial"}

    combos = json.loads(args.combos) if args.combos else None

    results = stress(difficulty=diff, category=cat, limit=limit,
                     combos=combos, repeats=args.repeats)

    summary = {
        "total_cells": len(results),
        "build_pass_rate": sum(1 for r in results if r.build_pass) / max(len(results), 1),
        "meets_expected_rate": sum(1 for r in results if r.meets_expected) / max(len(results), 1),
        "total_cost_usd": round(sum(r.total_cost_usd for r in results), 4),
        "total_latency_s": round(sum(r.total_latency_ms for r in results) / 1000, 1),
    }
    print("\n" + "─" * 60)
    print(json.dumps(summary, indent=2))
    devlog.append(
        kind="stress_summary", actor="stress_test",
        ref_type="run", ref_id=f"stress-{int(time.time())}",
        content=summary,
    )
    return 0 if summary["build_pass_rate"] > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
