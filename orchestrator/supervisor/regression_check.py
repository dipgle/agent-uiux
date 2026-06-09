#!/usr/bin/env python3
"""
Ported from agent-mv (video) project — adapted for UI/UX pipeline.

Regression detection — baseline snapshot + drift comparison against
eval/snapshots/ baseline. UI/UX baseline metrics: build_pass_rate,
avg_ts_errors, avg_bundle_kb, avg_axe_violations, avg_lighthouse_score,
avg_iters, avg_latency_ms, avg_cost_usd.

Subcommands:
  snapshot    Create golden baseline from last 30 days (or refresh existing)
  check       Compare last 7 days vs baseline, flag >5% regressions (default)
  list-baselines  List all existing baseline snapshots

Usage:
  python regression_check.py snapshot [--force]
  python regression_check.py check
  python regression_check.py list-baselines

Output:
  - eval/golden_regression/baseline.json: mean/stddev per (evaluator, dimension)
  - eval/snapshots/baseline_<date>.json: aggregate UI/UX metric snapshot
  - eval/reports/regression_<date>.md: findings report
  - kind='regression_detected' events per finding
"""

from __future__ import annotations
import argparse
import json
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib import devlog  # noqa: E402

DEVLOG = Path("logs/devlog.sqlite")
BASELINE_DIR = Path("eval/golden_regression")
SNAPSHOTS_DIR = Path("eval/snapshots")
REPORTS = Path("eval/reports")

DAYS_BASELINE = 30
DAYS_CHECK = 7
REGRESSION_THRESHOLD_PCT = 5.0  # >5% drop = regression


def list_baselines() -> list[dict]:
    """List all baseline snapshots in eval/golden_regression/."""
    if not BASELINE_DIR.exists():
        return []
    baselines = []
    for f in sorted(BASELINE_DIR.glob("*.json")):
        if f.name == "baseline.json":
            continue
        try:
            data = json.loads(f.read_text())
            baselines.append({
                "file": f.name,
                "snapshot_at": data.get("snapshot_at"),
                "keys": len(data.get("baseline", {})),
            })
        except Exception:
            pass
    return baselines


def snapshot(force: bool = False) -> Path:
    """
    Create a golden baseline snapshot from devlog.

    Queries eval_tier1 and eval_tier2 events from the last DAYS_BASELINE days,
    groups by (evaluator, dimension), computes mean/stddev/count.
    Also writes an aggregate UI/UX metrics snapshot to eval/snapshots/.

    Refuses to overwrite existing baseline unless --force.
    """
    if not DEVLOG.exists():
        raise FileNotFoundError(f"Devlog not found: {DEVLOG}")

    BASELINE_DIR.mkdir(parents=True, exist_ok=True)
    SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)

    baseline_path = BASELINE_DIR / "baseline.json"
    if baseline_path.exists() and not force:
        existing = json.loads(baseline_path.read_text())
        snapshot_at = existing.get("snapshot_at")
        if snapshot_at:
            snapshot_date = date.fromisoformat(snapshot_at)
            age_days = (date.today() - snapshot_date).days
            if age_days < 7:
                print(f"Baseline already exists ({age_days}d old). Use --force to overwrite.")
                return baseline_path

    with sqlite3.connect(DEVLOG) as db:
        # Per-dimension scores from tier1/tier2 eval events.
        score_rows = db.execute(f"""
            SELECT
                actor                                          AS evaluator,
                json_extract(content, '$.dimension')           AS dimension,
                CAST(json_extract(content, '$.score') AS REAL) AS score
            FROM events
            WHERE kind IN ('eval_tier1', 'eval_tier2')
              AND ts > datetime('now', ?)
              AND json_extract(content, '$.score') IS NOT NULL
        """, (f"-{DAYS_BASELINE} days",)).fetchall()

        # Aggregate UI/UX metrics from model_run events.
        agg_row = db.execute(f"""
            SELECT
                COUNT(*) AS n_runs,
                AVG(CAST(json_extract(content, '$.latency_ms') AS REAL))    AS avg_latency_ms,
                AVG(CAST(json_extract(content, '$.cost_usd') AS REAL))      AS avg_cost_usd
            FROM events
            WHERE kind='model_run'
              AND ts > datetime('now', ?)
        """, (f"-{DAYS_BASELINE} days",)).fetchone()

        # Build pass rate from tier1 eval events.
        build_rows = db.execute(f"""
            SELECT
                CAST(json_extract(content, '$.pass') AS INTEGER) AS pass_flag
            FROM events
            WHERE kind='eval_tier1'
              AND ts > datetime('now', ?)
              AND json_extract(content, '$.pass') IS NOT NULL
        """, (f"-{DAYS_BASELINE} days",)).fetchall()

        # Raw Tier-1 signals for bundle/axe/lighthouse/ts_errors baselines.
        tier1_raw = db.execute(f"""
            SELECT
                CAST(json_extract(content, '$.raw.ts_errors') AS REAL)         AS ts_errors,
                CAST(json_extract(content, '$.raw.bundle_kb') AS REAL)          AS bundle_kb,
                CAST(json_extract(content, '$.raw.axe_violations') AS INTEGER)  AS axe_violations,
                CAST(json_extract(content, '$.raw.lighthouse_score') AS REAL)   AS lighthouse_score
            FROM events
            WHERE kind='eval_tier1'
              AND ts > datetime('now', ?)
        """, (f"-{DAYS_BASELINE} days",)).fetchall()

    # Compute per-dimension baseline (same as video port).
    grouped: dict[str, list[float]] = {}
    for evaluator, dimension, score in score_rows:
        if evaluator is None or dimension is None:
            continue
        key = f"{evaluator}::{dimension}"
        grouped.setdefault(key, []).append(score)

    baseline_data: dict[str, dict[str, Any]] = {}
    for key, scores in grouped.items():
        if len(scores) < 2:
            continue
        mean = sum(scores) / len(scores)
        variance = sum((x - mean) ** 2 for x in scores) / (len(scores) - 1)
        baseline_data[key] = {
            "mean": round(mean, 4),
            "stddev": round(variance ** 0.5, 4),
            "n": len(scores),
        }

    # Compute aggregate UI/UX metric snapshot.
    n_runs, avg_latency, avg_cost = agg_row if agg_row else (0, 0.0, 0.0)
    build_flags = [r[0] for r in build_rows if r[0] is not None]
    build_pass_rate = (
        sum(build_flags) / len(build_flags) if build_flags else None
    )

    def _avg(vals: list) -> float | None:
        clean = [v for v in vals if v is not None]
        return round(sum(clean) / len(clean), 4) if clean else None

    ts_errors_vals  = [r[0] for r in tier1_raw]
    bundle_kb_vals  = [r[1] for r in tier1_raw]
    axe_vals        = [r[2] for r in tier1_raw]
    lh_vals         = [r[3] for r in tier1_raw]

    aggregate = {
        "build_pass_rate": round(build_pass_rate, 4) if build_pass_rate is not None else None,
        "avg_ts_errors": _avg(ts_errors_vals),
        "avg_bundle_kb": _avg(bundle_kb_vals),
        "avg_axe_violations": _avg(axe_vals),
        "avg_lighthouse_score": _avg(lh_vals),
        "avg_latency_ms": round(avg_latency, 2) if avg_latency else None,
        "avg_cost_usd": round(avg_cost, 6) if avg_cost else None,
        "n_runs": n_runs,
    }

    snapshot_data = {
        "snapshot_at": date.today().isoformat(),
        "baseline": baseline_data,
        "aggregate": aggregate,
    }

    baseline_path.write_text(json.dumps(snapshot_data, indent=2))
    archive_name = f"baseline_{date.today().isoformat()}.json"
    (BASELINE_DIR / archive_name).write_text(json.dumps(snapshot_data, indent=2))

    # Also write to snapshots dir for auto_promote.py to reference.
    snap_name = f"baseline_{date.today().isoformat()}.json"
    (SNAPSHOTS_DIR / snap_name).write_text(json.dumps(snapshot_data, indent=2))

    print(f"Baseline snapshot created: {baseline_path}")
    print(f"  Dimension keys: {len(baseline_data)}")
    print(f"  Archived: {BASELINE_DIR / archive_name}")
    print(f"  Aggregate: build_pass_rate={aggregate['build_pass_rate']}  "
          f"avg_lighthouse={aggregate['avg_lighthouse_score']}")
    return baseline_path


def check() -> tuple[int, Path]:
    """
    Compare last DAYS_CHECK days vs baseline.
    Flags dimensions where mean dropped >REGRESSION_THRESHOLD_PCT.

    Returns (exit_code, report_path):
      exit_code=0: no regression
      exit_code=2: regression detected
    """
    if not DEVLOG.exists():
        print(f"Devlog not found: {DEVLOG}")
        return 1, Path("eval/reports/regression_error.md")

    baseline_path = BASELINE_DIR / "baseline.json"
    if not baseline_path.exists():
        msg = "No baseline snapshot. Run `python regression_check.py snapshot` first."
        print(f"Warning: {msg}")
        return 1, Path("eval/reports/regression_error.md")

    baseline = json.loads(baseline_path.read_text())
    baseline_data = baseline.get("baseline", {})
    baseline_agg = baseline.get("aggregate", {})

    # Per-dimension score comparison.
    with sqlite3.connect(DEVLOG) as db:
        score_rows = db.execute(f"""
            SELECT
                actor                                          AS evaluator,
                json_extract(content, '$.dimension')           AS dimension,
                CAST(json_extract(content, '$.score') AS REAL) AS score
            FROM events
            WHERE kind IN ('eval_tier1', 'eval_tier2')
              AND ts > datetime('now', ?)
              AND json_extract(content, '$.score') IS NOT NULL
        """, (f"-{DAYS_CHECK} days",)).fetchall()

        # Recent aggregate UI/UX metrics.
        agg_row = db.execute(f"""
            SELECT
                COUNT(*) AS n_runs,
                AVG(CAST(json_extract(content, '$.latency_ms') AS REAL)) AS avg_latency_ms,
                AVG(CAST(json_extract(content, '$.cost_usd') AS REAL))   AS avg_cost_usd
            FROM events
            WHERE kind='model_run'
              AND ts > datetime('now', ?)
        """, (f"-{DAYS_CHECK} days",)).fetchone()

        build_rows = db.execute(f"""
            SELECT CAST(json_extract(content, '$.pass') AS INTEGER) AS pass_flag
            FROM events
            WHERE kind='eval_tier1'
              AND ts > datetime('now', ?)
              AND json_extract(content, '$.pass') IS NOT NULL
        """, (f"-{DAYS_CHECK} days",)).fetchall()

        tier1_raw = db.execute(f"""
            SELECT
                CAST(json_extract(content, '$.raw.ts_errors') AS REAL)         AS ts_errors,
                CAST(json_extract(content, '$.raw.bundle_kb') AS REAL)          AS bundle_kb,
                CAST(json_extract(content, '$.raw.axe_violations') AS INTEGER)  AS axe_violations,
                CAST(json_extract(content, '$.raw.lighthouse_score') AS REAL)   AS lighthouse_score
            FROM events
            WHERE kind='eval_tier1'
              AND ts > datetime('now', ?)
        """, (f"-{DAYS_CHECK} days",)).fetchall()

    # Per-dimension regressions.
    grouped: dict[str, list[float]] = {}
    for evaluator, dimension, score in score_rows:
        if evaluator is None or dimension is None:
            continue
        key = f"{evaluator}::{dimension}"
        grouped.setdefault(key, []).append(score)

    regressions = []
    for key, scores in grouped.items():
        if len(scores) < 3:
            continue
        if key not in baseline_data:
            continue
        base_mean = baseline_data[key]["mean"]
        recent_mean = sum(scores) / len(scores)
        drop_pct = (
            (base_mean - recent_mean) / base_mean * 100
            if base_mean != 0 else 0.0
        )
        if drop_pct > REGRESSION_THRESHOLD_PCT:
            regressions.append({
                "key": key,
                "baseline_mean": base_mean,
                "recent_mean": round(recent_mean, 4),
                "drop_pct": round(drop_pct, 2),
                "recent_n": len(scores),
            })
            devlog.append(
                kind="regression_detected",
                actor="supervisor",
                ref_type="system",
                ref_id=key,
                content={
                    "key": key,
                    "baseline_mean": base_mean,
                    "recent_mean": recent_mean,
                    "drop_pct": drop_pct,
                    "sample_n": len(scores),
                    "checked_at": date.today().isoformat(),
                },
            )

    # Aggregate metric regressions: build_pass_rate, lighthouse, axe.
    def _avg(vals: list) -> float | None:
        clean = [v for v in vals if v is not None]
        return sum(clean) / len(clean) if clean else None

    build_flags = [r[0] for r in build_rows if r[0] is not None]
    recent_build_pass = sum(build_flags) / len(build_flags) if build_flags else None
    lh_recent = _avg([r[3] for r in tier1_raw])
    axe_recent = _avg([r[2] for r in tier1_raw])

    # Check build_pass_rate regression.
    base_bpr = baseline_agg.get("build_pass_rate")
    if base_bpr and recent_build_pass is not None and base_bpr > 0:
        drop = (base_bpr - recent_build_pass) / base_bpr * 100
        if drop > REGRESSION_THRESHOLD_PCT:
            key = "aggregate::build_pass_rate"
            regressions.append({
                "key": key,
                "baseline_mean": base_bpr,
                "recent_mean": round(recent_build_pass, 4),
                "drop_pct": round(drop, 2),
                "recent_n": len(build_flags),
            })
            devlog.append(
                kind="regression_detected",
                actor="supervisor",
                ref_type="system",
                ref_id=key,
                content={
                    "key": key,
                    "baseline_mean": base_bpr,
                    "recent_mean": recent_build_pass,
                    "drop_pct": drop,
                    "sample_n": len(build_flags),
                    "checked_at": date.today().isoformat(),
                },
            )

    # Write report.
    REPORTS.mkdir(parents=True, exist_ok=True)
    report_path = REPORTS / f"regression_{date.today().isoformat()}.md"

    parts = [
        f"# Regression Check — {date.today().isoformat()}",
        "",
        f"Baseline: {baseline.get('snapshot_at')}",
        f"Check window: last {DAYS_CHECK} days",
        f"Threshold: >{REGRESSION_THRESHOLD_PCT}% drop = regression",
        "",
    ]

    if regressions:
        parts.append(f"## Regressions detected: {len(regressions)}\n")
        parts.append("| Key | Baseline | Recent | Drop % | N |")
        parts.append("|---|---|---|---|---|")
        for r in regressions:
            parts.append(
                f"| `{r['key']}` | {r['baseline_mean']} | {r['recent_mean']} | "
                f"{r['drop_pct']}% | {r['recent_n']} |"
            )
    else:
        parts.append("No regressions detected.")

    parts.append("")
    report_path.write_text("\n".join(parts))

    print(f"Regression report: {report_path}")
    print(f"  Findings: {len(regressions)}")

    return (2 if regressions else 0), report_path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Regression detection: baseline snapshot + drift check"
    )
    subparsers = parser.add_subparsers(dest="command")

    snap_p = subparsers.add_parser("snapshot", help="Create baseline snapshot")
    snap_p.add_argument("--force", action="store_true",
                        help="Overwrite existing baseline even if <7 days old")

    subparsers.add_parser("check", help="Check for regressions vs baseline")
    subparsers.add_parser("list-baselines", help="List all baseline snapshots")

    args = parser.parse_args()

    try:
        if args.command == "snapshot":
            snapshot(force=args.force)
            sys.exit(0)
        elif args.command == "check":
            exit_code, _ = check()
            sys.exit(exit_code)
        elif args.command == "list-baselines":
            baselines = list_baselines()
            if baselines:
                print(f"Baseline snapshots in {BASELINE_DIR}:")
                for b in baselines:
                    print(f"  {b['file']:40} {b['snapshot_at']} (keys={b['keys']})")
            else:
                print(f"No baselines found in {BASELINE_DIR}")
            sys.exit(0)
        else:
            exit_code, _ = check()
            sys.exit(exit_code)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
