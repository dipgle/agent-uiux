#!/usr/bin/env python3
"""Pipeline entry point for the UI/UX 5-role multi-agent pipeline.

Ported from agent-mv (video). UI/UX strips 6-modality split (no
image/video/voice/music/caption/lipsync) — uses single text-LLM
Executor that emits FE code.

Usage:
    python orchestrator/pipeline.py \\
        --intent "Dashboard analytics SaaS, dark mode, Tailwind, 4 KPI cards" \\
        --feature-id UC-DEMO-001 \\
        --design-system design-system.example.json \\
        [--role researcher|planner|executor|reviewer]  # run only one role
        [--max-reviewer-iters 3]
        [--reference-json out/UC-DEMO-001/reference.json]  # manual fallback
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import traceback
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

sys.path.insert(0, str(Path(__file__).parent))

from lib import devlog, litellm_client, cost_gate, circuit_breaker, eval_hook


# ─── System prompts ────────────────────────────────────────────────────────────

PLANNER_SYSTEM = """You are the Planner in a UI/UX code-generation pipeline.
Given a user intent, reference patterns, and a design-system spec, produce a
complete component specification in Markdown.

Required sections (ALL must be present):
1. ## Overview — one paragraph, audience + goal
2. ## Component Tree — hierarchical list of components with nesting
3. ## Props Table — markdown table: Component | Prop | Type | Default | Notes
4. ## State Matrix — table: State | Type | Initial | Transitions
5. ## Accessibility Notes — WCAG checklist items relevant to this component
6. ## Edge Cases — at least 3 bullet points
7. ## Stack Notes — confirm stack (React+TS or HTML+Tailwind) and any caveats

Be concise. No code — spec only. Design-system tokens (color, font, spacing)
must be referenced by name, not hardcoded."""

EXECUTOR_SYSTEM = """You are the Executor in a UI/UX code-generation pipeline.
Given a spec.md and a design-system, output a COMPLETE, BUILDABLE file tree.

Output strict JSON:
{
  "files": [
    {"path": "src/components/MyComponent.tsx", "content": "...full file content..."},
    {"path": "src/App.tsx", "content": "..."},
    {"path": "package.json", "content": "..."},
    {"path": "tsconfig.json", "content": "..."},
    {"path": "tailwind.config.js", "content": "..."},
    {"path": "index.html", "content": "..."}
  ]
}

Rules:
- Use only design-system tokens (never hardcode hex/px values from the tokens)
- All components must be accessible (ARIA roles, labels, keyboard nav)
- package.json must include a "build" script and a "dev" script
- TypeScript: zero errors expected; use strict mode
- Tailwind: use design-system classes via @layer or direct token names
- If stack is HTML+Tailwind: no React; use vanilla JS where needed"""

REVIEWER_SYSTEM = """You are the Reviewer in a UI/UX code-generation pipeline.
Given a spec, generated source files, build results, and a screenshot path,
critique the output across 5 dimensions.

Output strict JSON:
{
  "approved": true|false,
  "score": 1-5,
  "issues": [
    {
      "category": "a11y|perf|brand|code_quality|ux_taste",
      "rule": "short rule name",
      "severity": "critical|major|minor",
      "fix_suggestion": "one-line fix"
    }
  ],
  "dimension_scores": {
    "a11y": 1-5,
    "perf": 1-5,
    "brand": 1-5,
    "code_quality": 1-5,
    "ux_taste": 1-5
  },
  "summary": "one paragraph critique"
}

Approve only if score >= 4 AND no critical issues.
Flag any deviation from the design-system tokens as a brand issue.
Flag any missing ARIA roles / labels as critical a11y issues."""


# ─── Reference sources (kickoff.md §4) ───────────────────────────────────────

REFERENCE_SOURCES = [
    "https://v0.dev",
    "https://ui.shadcn.com/examples",
    "https://flowbite.com/blocks/",
    "https://daisyui.com/components/",
    "https://tailwindui.com/components/preview",
    "https://bolt.new",
    "https://dribbble.com/search/dashboard-ui",
    "https://www.awwwards.com/websites/",
]


# ─── Role: Researcher ─────────────────────────────────────────────────────────

def researcher(
    intent: str,
    design_system: dict,
    feature_id: str,
    *,
    manual_ref: str | None = None,
    out_dir: Path,
) -> dict:
    """Find 5-8 UI references and emit pattern.json.

    If manual_ref is given: load JSON, log source, return immediately.
    Otherwise: call researcher-text LLM to identify likely-good sources,
    stub screenshots (Playwright scrape is future work).
    On VL score miss (top-1 <3): escalate to researcher-vision or researcher-bulk.
    """
    breaker = circuit_breaker.get("role:researcher")
    if breaker.is_open():
        devlog.log_decision("orchestrator", feature_id,
                            decision="researcher_skipped",
                            rationale="circuit breaker open")
        pattern_path = out_dir / "pattern.json"
        if pattern_path.exists():
            return json.loads(pattern_path.read_text())
        return {"refs": [], "note": "researcher circuit breaker open — no cache"}

    out_dir.mkdir(parents=True, exist_ok=True)
    pattern_path = out_dir / "pattern.json"

    if manual_ref:
        devlog.log_source("researcher", manual_ref,
                          "manual reference JSON provided by caller",
                          feature_id=feature_id)
        data = json.loads(Path(manual_ref).read_text())
        pattern_path.write_text(json.dumps(data, indent=2, ensure_ascii=False))
        devlog.log_asset(feature_id, "pattern", str(pattern_path))
        breaker.record_success()
        return data

    # Prefer Playwright real scrape when available; LLM-suggest is the fallback.
    try:
        from lib import playwright_scraper
        playwright_scraper.scrape_to_pattern_json(
            intent=intent, feature_id=feature_id, out_dir=out_dir,
            n_target=6, require_recent=2,
        )
        data = json.loads(pattern_path.read_text())
        if data.get("refs"):
            breaker.record_success()
            return data
        devlog.log_decision("researcher", feature_id,
                            decision="scraper_returned_empty",
                            rationale="falling back to LLM-suggest")
    except ImportError:
        devlog.log_decision("researcher", feature_id,
                            decision="playwright_missing",
                            rationale="install: pip install playwright && playwright install chromium")
    except Exception as exc:
        devlog.log_decision("researcher", feature_id,
                            decision="scraper_error",
                            rationale=f"{type(exc).__name__}: {exc}")

    stack = design_system.get("stack", "React+TS")
    prompt = (
        f"Intent: {intent}\n"
        f"Stack: {stack}\n"
        f"Design tokens: {json.dumps(design_system.get('tokens', {}), ensure_ascii=False)[:400]}\n\n"
        f"From this source list:\n"
        + "\n".join(f"- {u}" for u in REFERENCE_SOURCES)
        + "\n\nIdentify 5-8 specific pages/components that best match the intent. "
        "For each, provide: url (exact deep link if possible), vl_caption (describe "
        "what the UI looks like), vl_score (1-5: how well it matches the intent). "
        "Output JSON: {\"refs\": [{\"url\", \"vl_caption\", \"vl_score\", "
        "\"screenshot_path\": null}]}"
    )

    try:
        result, meta = litellm_client.call_json(
            role="researcher",
            model="researcher-text",
            prompt=prompt,
            feature_id=feature_id,
            est_cost=0.001,
        )
        breaker.record_success()
    except Exception as exc:
        breaker.record_failure()
        devlog.log_decision("researcher", feature_id,
                            decision="researcher_text_failed",
                            rationale=str(exc))
        raise

    refs = result.get("refs", [])
    for ref in refs:
        devlog.log_source("researcher", ref.get("url", ""),
                          ref.get("vl_caption", "")[:120],
                          feature_id=feature_id)

    # Escalate if top-1 VL score is too low
    top_score = max((r.get("vl_score", 0) for r in refs), default=0)
    if top_score < 3:
        devlog.log_decision("researcher", feature_id,
                            decision="escalate_researcher_vision",
                            rationale=f"top vl_score={top_score} < 3")
        try:
            result2, _ = litellm_client.call_json(
                role="researcher",
                model="researcher-vision",
                prompt=prompt,
                feature_id=feature_id,
                est_cost=0.005,
            )
            if result2.get("refs"):
                refs = result2["refs"]
                for ref in refs:
                    devlog.log_source("researcher", ref.get("url", ""),
                                      ref.get("vl_caption", "")[:120],
                                      feature_id=feature_id)
        except Exception:
            # Fall through with what we have
            pass

    pattern = {"intent": intent, "refs": refs}
    pattern_path.write_text(json.dumps(pattern, indent=2, ensure_ascii=False))
    devlog.log_asset(feature_id, "pattern", str(pattern_path))
    return pattern


# ─── Role: Planner ────────────────────────────────────────────────────────────

_PLANNER_REQUIRED_SECTIONS = [
    "## Overview",
    "## Component Tree",
    "## Props Table",
    "## State Matrix",
    "## Accessibility Notes",
    "## Edge Cases",
    "## Stack Notes",
]


def _planner_completeness(spec: str) -> int:
    """Score spec completeness 1-5 by checking required section headers."""
    found = sum(1 for s in _PLANNER_REQUIRED_SECTIONS if s in spec)
    total = len(_PLANNER_REQUIRED_SECTIONS)
    ratio = found / total
    if ratio >= 1.0:
        return 5
    if ratio >= 0.85:
        return 4
    if ratio >= 0.70:
        return 3
    if ratio >= 0.50:
        return 2
    return 1


def planner(
    intent: str,
    pattern: dict,
    design_system: dict,
    feature_id: str,
) -> str:
    """Generate spec.md from intent + reference pattern + design-system.

    Uses thinking-mode planner model. Self-scores completeness 1-5;
    escalates to planner-hard (Opus) if score <=3.
    """
    breaker = circuit_breaker.get("role:planner")
    if breaker.is_open():
        devlog.log_decision("orchestrator", feature_id,
                            decision="planner_skipped",
                            rationale="circuit breaker open")
        spec_path = Path("out") / feature_id / "spec.md"
        if spec_path.exists():
            return spec_path.read_text()
        raise RuntimeError("Planner circuit breaker open and no cached spec.md")

    out_dir = Path("out") / feature_id
    out_dir.mkdir(parents=True, exist_ok=True)

    refs_summary = "\n".join(
        f"- {r.get('url', '')} — {r.get('vl_caption', '')}"
        for r in pattern.get("refs", [])[:6]
    )
    prompt = (
        f"Intent: {intent}\n\n"
        f"Reference patterns:\n{refs_summary}\n\n"
        f"Design system:\n"
        f"  Stack: {design_system.get('stack', 'React+TS')}\n"
        f"  Tokens: {json.dumps(design_system.get('tokens', {}), ensure_ascii=False)[:600]}\n"
        f"  Voice: {json.dumps(design_system.get('voice', {}), ensure_ascii=False)[:200]}\n\n"
        "Write a complete component specification following all 7 required sections."
    )

    try:
        spec, meta = litellm_client.call(
            role="planner",
            model="planner",
            prompt=prompt,
            system=PLANNER_SYSTEM,
            feature_id=feature_id,
            temperature=0.2,
            max_tokens=6000,
            est_cost=0.003,
        )
        breaker.record_success()
    except Exception as exc:
        breaker.record_failure()
        raise

    score = _planner_completeness(spec)
    devlog.log_decision("planner", feature_id,
                        decision=f"planner_completeness_score_{score}",
                        rationale=f"sections found: "
                                  f"{[s for s in _PLANNER_REQUIRED_SECTIONS if s in spec]}")

    if score <= 3:
        devlog.log_decision("planner", feature_id,
                            decision="escalate_planner_hard",
                            rationale=f"completeness score {score} <= 3")
        try:
            spec2, _ = litellm_client.call(
                role="planner",
                model="planner-hard",
                prompt=prompt,
                system=PLANNER_SYSTEM,
                feature_id=feature_id,
                temperature=0.1,
                max_tokens=8000,
                est_cost=0.05,
            )
            spec = spec2
        except Exception as exc:
            devlog.log_decision("planner", feature_id,
                                decision="planner_hard_failed_using_original",
                                rationale=str(exc))

    spec_path = out_dir / "spec.md"
    spec_path.write_text(spec, encoding="utf-8")
    devlog.log_asset(feature_id, "spec", str(spec_path))
    return spec


# ─── Role: Executor ───────────────────────────────────────────────────────────

def _write_files(files: list[dict], out_dir: Path) -> None:
    for f in files:
        path = out_dir / f["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f["content"], encoding="utf-8")


def _run_build(out_dir: Path) -> tuple[bool, int, float]:
    """Run npm install + npm run build. Returns (build_pass, ts_errors, bundle_kb)."""
    build_log_path = out_dir / "build.log"
    env = {**os.environ, "CI": "true"}

    with open(build_log_path, "w") as log_fh:
        install = subprocess.run(
            ["npm", "install", "--prefer-offline"],
            cwd=out_dir,
            stdout=log_fh,
            stderr=log_fh,
            env=env,
            timeout=120,
        )
        if install.returncode != 0:
            return False, 0, 0.0

        build = subprocess.run(
            ["npm", "run", "build"],
            cwd=out_dir,
            stdout=log_fh,
            stderr=log_fh,
            env=env,
            timeout=180,
        )

    log_text = build_log_path.read_text(errors="replace")
    ts_errors = len(re.findall(r"error TS\d+", log_text))
    build_pass = build.returncode == 0

    bundle_kb = 0.0
    dist_dir = out_dir / "dist"
    if dist_dir.exists():
        js_files = list(dist_dir.rglob("*.js"))
        bundle_kb = sum(f.stat().st_size for f in js_files) / 1024

    return build_pass, ts_errors, bundle_kb


def _playwright_screenshot(out_dir: Path, feature_id: str) -> Path | None:
    """Boot dev server on a free port, take 1280x720 screenshot, kill server."""
    screenshot_path = out_dir / "screenshot.png"
    script = f"""
import asyncio, subprocess, sys, time, socket
from playwright.async_api import async_playwright

def free_port():
    s = socket.socket()
    s.bind(('', 0))
    port = s.getsockname()[1]
    s.close()
    return port

async def main():
    port = free_port()
    server = subprocess.Popen(
        ['npm', 'run', 'dev', '--', '--port', str(port)],
        cwd={str(out_dir)!r},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(4)
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            page = await browser.new_page(viewport={{'width': 1280, 'height': 720}})
            await page.goto(f'http://localhost:{{port}}', timeout=15000)
            await page.screenshot(path={str(screenshot_path)!r}, full_page=False)
            await browser.close()
    finally:
        server.terminate()

asyncio.run(main())
"""
    tmp = out_dir / "_screenshot_runner.py"
    tmp.write_text(script, encoding="utf-8")
    try:
        subprocess.run(
            [sys.executable, str(tmp)],
            timeout=60,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        tmp.unlink(missing_ok=True)
        return screenshot_path if screenshot_path.exists() else None
    except Exception:
        tmp.unlink(missing_ok=True)
        return None


def executor(
    spec: str,
    design_system: dict,
    feature_id: str,
    *,
    iter_idx: int = 0,
    critique: dict | None = None,
) -> dict:
    """Generate FE file tree, build, screenshot.

    Returns {build_pass, ts_errors, bundle_kb, screenshot_path, files}.
    On build failure: escalate via cascade (executor-fallback-fast → executor-paid).
    """
    breaker = circuit_breaker.get("role:executor")
    if breaker.is_open():
        devlog.log_decision("orchestrator", feature_id,
                            decision="executor_skipped",
                            rationale="circuit breaker open")
        raise RuntimeError("Executor circuit breaker open")

    out_dir = Path("out") / feature_id
    out_dir.mkdir(parents=True, exist_ok=True)

    critique_block = ""
    if critique:
        critique_block = (
            f"\n\nPrior Reviewer critique (fix these issues):\n"
            f"{json.dumps(critique, indent=2, ensure_ascii=False)[:1200]}"
        )

    prompt = (
        f"Spec:\n{spec}\n\n"
        f"Design system:\n"
        f"  Stack: {design_system.get('stack', 'React+TS')}\n"
        f"  Tokens: {json.dumps(design_system.get('tokens', {}), ensure_ascii=False)[:800]}"
        f"{critique_block}\n\n"
        "Generate the complete, buildable file tree as JSON."
    )

    model_cascade = ["executor", "executor-fallback-fast", "executor-paid"]
    model = model_cascade[min(iter_idx, len(model_cascade) - 1)]
    est_costs = [0.002, 0.008, 0.04]
    est_cost = est_costs[min(iter_idx, len(est_costs) - 1)]

    try:
        result, meta = litellm_client.call_json(
            role="executor",
            model=model,
            prompt=prompt,
            system=EXECUTOR_SYSTEM,
            feature_id=feature_id,
            temperature=0.1,
            est_cost=est_cost,
        )
        breaker.record_success()
    except Exception as exc:
        breaker.record_failure()
        raise

    files = result.get("files", [])
    _write_files(files, out_dir)
    devlog.log_asset(feature_id, "component", str(out_dir / "src"),
                     quality={"file_count": len(files)})

    build_pass, ts_errors, bundle_kb = False, 0, 0.0
    if (out_dir / "package.json").exists():
        try:
            build_pass, ts_errors, bundle_kb = _run_build(out_dir)
        except Exception as exc:
            devlog.log_decision("executor", feature_id,
                                decision="build_runner_error",
                                rationale=str(exc))

    devlog.log_asset(feature_id, "build", str(out_dir / "build.log"),
                     quality={
                         "build_pass": build_pass,
                         "ts_errors": ts_errors,
                         "bundle_kb": round(bundle_kb, 1),
                     })

    screenshot_path: str | None = None
    if build_pass:
        shot = _playwright_screenshot(out_dir, feature_id)
        if shot:
            screenshot_path = str(shot)
            devlog.log_asset(feature_id, "screenshot", screenshot_path)

    # Escalate on build fail if we still have cascade headroom
    if not build_pass and iter_idx < 2:
        next_model = model_cascade[iter_idx + 1]
        devlog.log_decision("executor", feature_id,
                            decision=f"escalate_{model}_to_{next_model}",
                            rationale=f"build_pass=False ts_errors={ts_errors}")

    return {
        "build_pass": build_pass,
        "ts_errors": ts_errors,
        "bundle_kb": round(bundle_kb, 1),
        "screenshot_path": screenshot_path,
        "files": [f["path"] for f in files],
        "model_used": meta.get("model_used", model),
    }


# ─── Role: Reviewer ───────────────────────────────────────────────────────────

def reviewer(
    spec: str,
    executor_result: dict,
    design_system: dict,
    feature_id: str,
    *,
    iter_idx: int = 0,
) -> dict:
    """Critique a11y, perf, brand, code_quality, ux_taste.

    Runs Tier-1 auto checks first, then calls reviewer LLM.
    Returns {approved, issues, score, dimension_scores}.
    Writes out/<feature>/critique.json.
    """
    breaker = circuit_breaker.get("role:reviewer")
    if breaker.is_open():
        devlog.log_decision("orchestrator", feature_id,
                            decision="reviewer_skipped",
                            rationale="circuit breaker open")
        return {"approved": False, "score": 0, "issues": [],
                "note": "reviewer circuit breaker open"}

    out_dir = Path("out") / feature_id

    tier1_result = eval_hook.run_tier1(
        feature_id,
        build_pass=executor_result.get("build_pass", False),
        ts_errors=executor_result.get("ts_errors", 0),
        bundle_kb=executor_result.get("bundle_kb", 0.0),
    )

    screenshot_note = ""
    if executor_result.get("screenshot_path"):
        screenshot_note = f"\nScreenshot taken at: {executor_result['screenshot_path']}"

    prompt = (
        f"Spec summary:\n{spec[:1500]}\n\n"
        f"Generated files: {executor_result.get('files', [])}\n"
        f"Build result: build_pass={executor_result.get('build_pass')}, "
        f"ts_errors={executor_result.get('ts_errors')}, "
        f"bundle_kb={executor_result.get('bundle_kb')}"
        f"{screenshot_note}\n\n"
        f"Tier-1 auto scores: {json.dumps(tier1_result.get('signals', {}))}\n\n"
        f"Design system tokens: {json.dumps(design_system.get('tokens', {}), ensure_ascii=False)[:400]}\n"
        f"Design voice: {json.dumps(design_system.get('voice', {}), ensure_ascii=False)[:200]}\n\n"
        "Critique the output. Approve only if score >= 4 and no critical issues."
    )

    try:
        critique, meta = litellm_client.call_json(
            role="reviewer",
            model="reviewer",
            prompt=prompt,
            system=REVIEWER_SYSTEM,
            feature_id=feature_id,
            temperature=0.2,
            est_cost=0.002,
        )
        breaker.record_success()
    except Exception as exc:
        breaker.record_failure()
        raise

    devlog.log_eval(
        tier="tier2",
        dimension="ux_taste",
        feature_id=feature_id,
        evaluator=meta.get("model_used", "reviewer"),
        result={
            "approved": critique.get("approved", False),
            "score": critique.get("score", 0),
            "iter_idx": iter_idx,
        },
    )

    critique_path = out_dir / "critique.json"
    critique_path.write_text(json.dumps(critique, indent=2, ensure_ascii=False))
    devlog.log_asset(feature_id, "critique", str(critique_path))
    return critique


# ─── Role: Adjudicator ────────────────────────────────────────────────────────

def adjudicate(
    spec: str,
    executor_iters: list[dict],
    reviewer_iters: list[dict],
    feature_id: str,
) -> dict:
    """3-way Opus vote when Executor and Reviewer disagree after max iters.

    STUB: logs decision only, returns manual_review verdict.
    Future: call adjudicator model 3x (executor POV, reviewer POV, independent read)
    and take majority vote.
    """
    devlog.log_decision(
        "adjudicator", feature_id,
        decision="adjudicator_invoked",
        rationale=(
            f"After {len(executor_iters)} executor iter(s) and "
            f"{len(reviewer_iters)} reviewer iter(s), no approval reached. "
            f"Final reviewer score: {reviewer_iters[-1].get('score') if reviewer_iters else 'n/a'}. "
            f"STUB: returning manual_review."
        ),
    )
    # STUB — future: litellm_client.call_json x3 with adjudicator model, majority vote
    return {
        "verdict": "manual_review",
        "executor_iters": len(executor_iters),
        "reviewer_iters": len(reviewer_iters),
        "final_score": reviewer_iters[-1].get("score") if reviewer_iters else None,
        "note": "Adjudicator 3-way vote not yet implemented. Manual review required.",
    }


# ─── Design-system validation ─────────────────────────────────────────────────

_DS_REQUIRED_KEYS = ("stack", "tokens")


def _load_design_system(path: str) -> dict:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"design-system not found: {path}")
    ds = json.loads(p.read_text())
    missing = [k for k in _DS_REQUIRED_KEYS if k not in ds]
    if missing:
        raise ValueError(f"design-system missing required keys: {missing}")
    return ds


# ─── Summary table ────────────────────────────────────────────────────────────

def _print_summary(
    feature_id: str,
    role_times: dict[str, float],
    executor_iters: list[dict],
    final_critique: dict | None,
    verdict: str,
) -> None:
    print("\n" + "=" * 60)
    print(f"  SUMMARY — {feature_id}")
    print("=" * 60)
    print(f"  Verdict: {verdict.upper()}")
    print()
    print("  Latency per role:")
    for role, elapsed in role_times.items():
        print(f"    {role:<20} {elapsed:.1f}s")
    print()
    print("  Executor iterations:")
    for i, er in enumerate(executor_iters):
        print(f"    iter {i}: build_pass={er.get('build_pass')}  "
              f"ts_errors={er.get('ts_errors')}  "
              f"bundle_kb={er.get('bundle_kb')}  "
              f"model={er.get('model_used', '?')}")
    if final_critique:
        print(f"\n  Final reviewer score: {final_critique.get('score', '?')}/5")
        issues = final_critique.get("issues", [])
        if issues:
            print(f"  Issues ({len(issues)}):")
            for iss in issues[:5]:
                print(f"    [{iss.get('severity', '?')}] "
                      f"{iss.get('category', '?')}: {iss.get('rule', '?')}")
    budget = cost_gate.remaining_budget(feature_id)
    print(f"\n  Cost: feature spent=${budget['feature_spent_usd']:.4f} "
          f"remaining=${budget['feature_remaining_usd']:.4f}")
    print("=" * 60)


# ─── Main ─────────────────────────────────────────────────────────────────────

def main() -> None:
    ap = argparse.ArgumentParser(
        description="UI/UX 5-role multi-agent pipeline (ported from agent-mv)"
    )
    ap.add_argument("--intent", required=True,
                    help="Free-text UI intent, e.g. 'Dashboard analytics SaaS, dark mode'")
    ap.add_argument("--feature-id", required=True,
                    help="Unique feature ID, e.g. UC-DEMO-001")
    ap.add_argument("--design-system", default="design-system.example.json",
                    help="Path to design-system JSON (must have 'stack' + 'tokens')")
    ap.add_argument("--out", default="./out",
                    help="Output root directory (default: ./out)")
    ap.add_argument("--role",
                    choices=["researcher", "planner", "executor", "reviewer"],
                    default=None,
                    help="Run only one role (for debugging)")
    ap.add_argument("--max-reviewer-iters", type=int, default=3,
                    help="Max Executor→Reviewer loops before adjudication (default 3)")
    ap.add_argument("--reference-json", default=None,
                    help="Path to manual reference.json (skips Researcher LLM call)")
    args = ap.parse_args()

    feature_id = args.feature_id
    out_dir = Path(args.out) / feature_id
    out_dir.mkdir(parents=True, exist_ok=True)

    design_system = _load_design_system(args.design_system)
    devlog.log_decision("orchestrator", feature_id,
                        decision="pipeline_start",
                        rationale=f"intent={args.intent!r} stack={design_system.get('stack')}")

    role_times: dict[str, float] = {}
    executor_iters: list[dict] = []
    reviewer_iters: list[dict] = []
    verdict = "pending"

    # ── Single-role mode ──────────────────────────────────────────────────
    if args.role:
        if args.role == "researcher":
            t0 = time.time()
            pattern = researcher(args.intent, design_system, feature_id,
                                 manual_ref=args.reference_json, out_dir=out_dir)
            print(f"[researcher] pattern.json written. refs={len(pattern.get('refs', []))}")
        elif args.role == "planner":
            pattern_path = out_dir / "pattern.json"
            pattern = json.loads(pattern_path.read_text()) if pattern_path.exists() else {}
            t0 = time.time()
            spec = planner(args.intent, pattern, design_system, feature_id)
            print(f"[planner] spec.md written ({len(spec)} chars)")
        elif args.role == "executor":
            spec_path = out_dir / "spec.md"
            spec = spec_path.read_text() if spec_path.exists() else args.intent
            t0 = time.time()
            result = executor(spec, design_system, feature_id)
            print(f"[executor] build_pass={result['build_pass']} "
                  f"ts_errors={result['ts_errors']} bundle_kb={result['bundle_kb']}")
        elif args.role == "reviewer":
            spec_path = out_dir / "spec.md"
            spec = spec_path.read_text() if spec_path.exists() else ""
            exec_path = out_dir / "executor_result.json"
            exec_result = (json.loads(exec_path.read_text()) if exec_path.exists()
                           else {"build_pass": False, "ts_errors": 0, "bundle_kb": 0})
            t0 = time.time()
            critique = reviewer(spec, exec_result, design_system, feature_id)
            print(f"[reviewer] approved={critique.get('approved')} score={critique.get('score')}")
        return

    # ── Full pipeline ─────────────────────────────────────────────────────

    # Step 1: Researcher
    print(f"[1/4] Researcher: {feature_id}")
    t0 = time.time()
    try:
        pattern = researcher(args.intent, design_system, feature_id,
                             manual_ref=args.reference_json, out_dir=out_dir)
    except Exception as exc:
        print(f"  [WARN] Researcher failed: {exc} — continuing with empty pattern")
        pattern = {"refs": []}
    role_times["researcher"] = time.time() - t0
    print(f"  refs found: {len(pattern.get('refs', []))}")

    # Step 2: Planner
    print(f"[2/4] Planner: generating spec.md...")
    t0 = time.time()
    try:
        spec = planner(args.intent, pattern, design_system, feature_id)
    except Exception as exc:
        print(f"  [ERROR] Planner failed: {exc}")
        devlog.log_decision("orchestrator", feature_id,
                            decision="pipeline_abort",
                            rationale=f"planner failed: {exc}")
        sys.exit(1)
    role_times["planner"] = time.time() - t0
    print(f"  spec.md: {len(spec)} chars, "
          f"completeness={_planner_completeness(spec)}/5")

    # Step 3+4: Executor → Reviewer loop (max max_reviewer_iters)
    critique: dict | None = None
    for iter_idx in range(args.max_reviewer_iters):
        print(f"[3/4] Executor (iter {iter_idx + 1}/{args.max_reviewer_iters})...")
        t0 = time.time()
        try:
            exec_result = executor(
                spec, design_system, feature_id,
                iter_idx=iter_idx,
                critique=critique,
            )
        except Exception as exc:
            print(f"  [ERROR] Executor failed: {exc}")
            devlog.log_decision("orchestrator", feature_id,
                                decision="executor_error",
                                rationale=f"iter={iter_idx} error={exc}")
            break
        role_times[f"executor_iter{iter_idx}"] = time.time() - t0
        executor_iters.append(exec_result)

        (out_dir / "executor_result.json").write_text(
            json.dumps(exec_result, indent=2, ensure_ascii=False)
        )
        print(f"  build_pass={exec_result['build_pass']}  "
              f"ts_errors={exec_result['ts_errors']}  "
              f"bundle_kb={exec_result['bundle_kb']}")

        print(f"[4/4] Reviewer (iter {iter_idx + 1})...")
        t0 = time.time()
        try:
            critique = reviewer(
                spec, exec_result, design_system, feature_id,
                iter_idx=iter_idx,
            )
        except Exception as exc:
            print(f"  [ERROR] Reviewer failed: {exc}")
            devlog.log_decision("orchestrator", feature_id,
                                decision="reviewer_error",
                                rationale=f"iter={iter_idx} error={exc}")
            break
        role_times[f"reviewer_iter{iter_idx}"] = time.time() - t0
        reviewer_iters.append(critique)

        approved = critique.get("approved", False)
        score = critique.get("score", 0)
        print(f"  approved={approved}  score={score}/5")

        if approved:
            verdict = "approved"
            break
    else:
        verdict = "adjudicator_deferred"

    # Adjudicate if loop exhausted without approval
    if verdict == "adjudicator_deferred":
        print("[ADJ] Max iters reached — invoking Adjudicator...")
        adj = adjudicate(spec, executor_iters, reviewer_iters, feature_id)
        print(f"  verdict={adj['verdict']}")
        verdict = adj["verdict"]

    _print_summary(feature_id, role_times, executor_iters, critique, verdict)

    devlog.log_outcome(feature_id, "pipeline", {
        "verdict": verdict,
        "executor_iters": len(executor_iters),
        "reviewer_iters": len(reviewer_iters),
        "final_score": critique.get("score") if critique else None,
    })

    sys.exit(0 if verdict == "approved" else 1)


if __name__ == "__main__":
    main()
