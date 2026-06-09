"""
Ported from agent-mv (video) project — adapted for UI/UX pipeline.

Adapted: replaced all video hook signals (motion/scene-cuts/face/audio/voice)
with UI/UX Tier-1 auto checks (build, ts_errors, bundle_size, axe violations,
Lighthouse); replaced video Tier-2 dimensions (motion/narrative/pacing) with
UI/UX dimensions (build, a11y, perf, brand, code_quality, ux_taste). Tier-3
is manual rating or Lighthouse field-data outcome. Public API shape preserved:
register hook, run hook by tier, log via devlog.log_eval.

Tier summary:
  Tier-1 — automatic (no LLM): build_pass, ts_errors, bundle_size,
            axe_violations, lighthouse_score
  Tier-2 — Reviewer LLM critique on dimensions: a11y / perf / brand /
            code_quality / ux_taste
  Tier-3 — manual rating OR Lighthouse field data outcome
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import devlog

# ─── Dimensions ───────────────────────────────────────────────────────────────

DIMENSIONS = ("build", "a11y", "perf", "brand", "code_quality", "ux_taste")

PASS_THRESHOLD = 7.0  # /10 — applies to Tier-1 aggregate and Tier-2 scores

# ─── Tier-1: automatic signal thresholds ─────────────────────────────────────

# Limits applied to Tier-1 signals before scoring.
# Overridable per-project via eval/tier1_config.json.
_DEFAULT_T1_CONFIG = {
    "bundle_size_kb_warn": 500,    # above this → score degrades
    "bundle_size_kb_fail": 1000,   # above this → score 0
    "axe_violations_warn": 3,
    "axe_violations_fail": 10,
    "lighthouse_score_pass": 70,   # 0-100; below this → score 0
    "ts_errors_pass": 0,           # any TypeScript error → fail build
}

_T1_CONFIG_PATH = Path("eval/tier1_config.json")


def _load_t1_config() -> dict:
    if _T1_CONFIG_PATH.exists():
        try:
            return {**_DEFAULT_T1_CONFIG, **json.loads(_T1_CONFIG_PATH.read_text())}
        except Exception:
            pass
    return _DEFAULT_T1_CONFIG


# ─── Tier-1 signal scorers ────────────────────────────────────────────────────

def _score_build(build_pass: bool) -> float:
    return 10.0 if build_pass else 0.0


def _score_ts_errors(ts_errors: int) -> float:
    return 10.0 if ts_errors == 0 else max(0.0, 10.0 - ts_errors * 2)


def _score_bundle_size(bundle_kb: float, cfg: dict) -> float:
    if bundle_kb >= cfg["bundle_size_kb_fail"]:
        return 0.0
    if bundle_kb >= cfg["bundle_size_kb_warn"]:
        # Linear decay from warn to fail threshold.
        warn = cfg["bundle_size_kb_warn"]
        fail = cfg["bundle_size_kb_fail"]
        return 10.0 * (1.0 - (bundle_kb - warn) / (fail - warn))
    return 10.0


def _score_axe(axe_violations: int, cfg: dict) -> float:
    if axe_violations >= cfg["axe_violations_fail"]:
        return 0.0
    if axe_violations >= cfg["axe_violations_warn"]:
        warn = cfg["axe_violations_warn"]
        fail = cfg["axe_violations_fail"]
        return 10.0 * (1.0 - (axe_violations - warn) / (fail - warn))
    return 10.0


def _score_lighthouse(lh_score: float, cfg: dict) -> float:
    if lh_score < cfg["lighthouse_score_pass"]:
        return 0.0
    return lh_score / 10.0  # 0-100 → 0-10


# ─── Tier-1 entry point ───────────────────────────────────────────────────────

def run_tier1(
    feature_id: str,
    *,
    build_pass: bool,
    ts_errors: int = 0,
    bundle_kb: float = 0.0,
    axe_violations: int = 0,
    lighthouse_score: float = 0.0,
) -> dict:
    """
    Run all Tier-1 auto checks and return a scored result dict.

    All inputs are pre-computed by the caller (build runner / Playwright / CI).
    This function only aggregates and logs.
    """
    cfg = _load_t1_config()

    signals = {
        "build":      _score_build(build_pass),
        "ts_errors":  _score_ts_errors(ts_errors),
        "bundle_size": _score_bundle_size(bundle_kb, cfg),
        "axe":        _score_axe(axe_violations, cfg),
        "lighthouse": _score_lighthouse(lighthouse_score, cfg),
    }

    # Equal weights for now; calibration can update eval/tier1_weights.json
    # in the same pattern as video's hook_weights.json.
    weights = {k: 1.0 / len(signals) for k in signals}
    score = sum(weights[k] * v for k, v in signals.items())

    result = {
        "pass": score >= PASS_THRESHOLD,
        "tier1_score": round(score, 2),
        "threshold": PASS_THRESHOLD,
        "signals": {k: round(v, 2) for k, v in signals.items()},
        "raw": {
            "build_pass": build_pass,
            "ts_errors": ts_errors,
            "bundle_kb": bundle_kb,
            "axe_violations": axe_violations,
            "lighthouse_score": lighthouse_score,
        },
    }

    devlog.log_eval("tier1", "build", feature_id, "auto", result)
    return result


# ─── Tier-2: LLM judge ───────────────────────────────────────────────────────

@dataclass
class Tier2Hook:
    """A registered Tier-2 evaluation hook for a specific dimension."""
    dimension: str
    fn: Callable[[str, dict], dict]  # (feature_id, context) -> score dict


_tier2_hooks: dict[str, Tier2Hook] = {}


def register_tier2(dimension: str, fn: Callable[[str, dict], dict]) -> None:
    """
    Register a Tier-2 evaluation function for a dimension.

    `fn` receives (feature_id, context: dict) and must return:
        {"score": float (0-10), "pass": bool, "critique": str, ...}
    """
    if dimension not in DIMENSIONS:
        raise ValueError(f"Unknown dimension {dimension!r}. Valid: {DIMENSIONS}")
    _tier2_hooks[dimension] = Tier2Hook(dimension=dimension, fn=fn)


def run_tier2(feature_id: str, dimension: str, context: dict) -> dict:
    """
    Run a registered Tier-2 hook and log the result.

    `context` typically contains the rendered component source, spec,
    screenshot path, and Tier-1 results for the Reviewer LLM to critique.
    """
    if dimension not in _tier2_hooks:
        raise KeyError(f"No Tier-2 hook registered for dimension {dimension!r}")

    hook = _tier2_hooks[dimension]
    result = hook.fn(feature_id, context)

    # Normalise: ensure 'pass' key exists.
    if "pass" not in result:
        result["pass"] = result.get("score", 0.0) >= PASS_THRESHOLD

    devlog.log_eval("tier2", dimension, feature_id,
                    context.get("model", "reviewer"), result)
    return result


def run_tier2_all(feature_id: str, context: dict) -> dict[str, dict]:
    """Run all registered Tier-2 hooks and return results keyed by dimension."""
    return {dim: run_tier2(feature_id, dim, context) for dim in _tier2_hooks}


# ─── Tier-3: manual rating / field outcome ───────────────────────────────────

def record_tier3(
    feature_id: str,
    *,
    dimension: str = "ux_taste",
    score: float,
    evaluator: str = "human",
    notes: str = "",
    outcome_data: dict | None = None,
) -> dict:
    """
    Record a Tier-3 manual rating or Lighthouse field-data outcome.

    `score` is on the same 0-10 scale as Tier-1/2.
    `outcome_data` holds raw field data (e.g. CLS, LCP from real-user monitoring).
    """
    result = {
        "score": round(score, 2),
        "pass": score >= PASS_THRESHOLD,
        "notes": notes,
        "outcome_data": outcome_data or {},
    }
    devlog.log_eval("tier3", dimension, feature_id, evaluator, result)
    return result
