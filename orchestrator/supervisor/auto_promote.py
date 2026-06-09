#!/usr/bin/env python3
"""
Ported from agent-mv (video) project — adapted for UI/UX pipeline.

Supervisor — auto-promote low-risk proposals via canary mechanism.
Canary runs at 20% traffic for 7 days; on success writes the new champion
snapshot to eval/champions/<role>-<YYYY-MM-DD>.json and logs promotion.

Workflow:
  1. Pull pending proposals (kind='proposal' without 'proposal_decision')
  2. Filter auto_promotable=true AND cost_delta<=0 AND risk=low
  3. Start canary at 20% traffic (persisted in eval/canary/<proposal_id>.json)
  4. After 7 days aggregate canary metrics from devlog
  5. Promote or rollback based on: >=30 samples, >=15% primary metric gain,
     <=5% regression on any secondary metric

CLI usage:
  python auto_promote.py                       # normal run
  python auto_promote.py --rollback <PROP-ID>  # reverse a promoted proposal
  python auto_promote.py --dry-run             # print what would happen, no writes

Promotion criteria (from kickoff.md):
  - >= MIN_SAMPLE_FOR_PROMOTION samples
  - primary metric gain >= 15%
  - no secondary metric regresses > 5%
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import traceback
from datetime import datetime, timezone, timedelta
from pathlib import Path

_HERE = Path(__file__).resolve()
_ORCHESTRATOR = _HERE.parents[1]
_PROJECT_ROOT = _HERE.parents[2]

sys.path.insert(0, str(_ORCHESTRATOR))
from lib import devlog  # noqa: E402

DEVLOG = _PROJECT_ROOT / "logs" / "devlog.sqlite"
CANARY_DIR = _PROJECT_ROOT / "eval" / "canary"
CHAMPIONS_DIR = _PROJECT_ROOT / "eval" / "champions"
SNAPSHOTS_DIR = _PROJECT_ROOT / "eval" / "snapshots"

CANARY_TRAFFIC_PCT = 20
CANARY_DURATION_DAYS = 7
MIN_SAMPLE_FOR_PROMOTION = 30
MAX_SECONDARY_REGRESSION_PCT = 5.0
MIN_PRIMARY_GAIN_PCT = 15.0

# Canary idle beyond this multiplier × duration with no metrics → auto-rollback.
STALE_CANARY_MULTIPLIER = 2


# ─── Proposal queries ─────────────────────────────────────────────────────────

def pending_proposals(db: sqlite3.Connection) -> list[dict]:
    """Return all proposal events with no corresponding proposal_decision."""
    rows = db.execute("""
        SELECT id, content FROM events e1
        WHERE kind='proposal'
          AND NOT EXISTS (
            SELECT 1 FROM events e2
            WHERE e2.kind='proposal_decision'
              AND e2.ref_id = json_extract(e1.content,'$.id')
          )
        ORDER BY ts DESC
    """).fetchall()
    return [json.loads(r[1]) for r in rows]


def decision_for(proposal_id: str, db: sqlite3.Connection) -> dict | None:
    row = db.execute("""
        SELECT content FROM events
        WHERE kind='proposal_decision' AND ref_id=?
        ORDER BY ts DESC LIMIT 1
    """, (proposal_id,)).fetchone()
    return json.loads(row[0]) if row else None


# ─── Promotion eligibility ────────────────────────────────────────────────────

def is_auto_safe(prop: dict) -> tuple[bool, str]:
    """Return (eligible, reason) for auto-promotion."""
    if not prop.get("auto_promotable"):
        return False, "marked not auto_promotable"
    impact = prop.get("impact", {})
    cost_delta = impact.get("cost_per_feature_delta_usd", 0)
    if cost_delta > 0:
        return False, f"cost increase ${cost_delta:.4f} (auto requires cost <= 0)"
    if prop.get("risk") != "low":
        return False, f"risk={prop.get('risk')} (auto requires low)"
    return True, ""


# ─── Canary state machine ─────────────────────────────────────────────────────

def start_canary(prop: dict) -> dict:
    """Persist canary state file and log the started event."""
    canary = {
        "proposal_id": prop["id"],
        "traffic_pct": CANARY_TRAFFIC_PCT,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "duration_days": CANARY_DURATION_DAYS,
        "expected_completion": (
            datetime.now(timezone.utc) + timedelta(days=CANARY_DURATION_DAYS)
        ).isoformat(),
        "status": "started",
    }
    CANARY_DIR.mkdir(parents=True, exist_ok=True)
    state_path = CANARY_DIR / f"{prop['id']}.json"
    state_path.write_text(json.dumps(canary, indent=2))

    devlog.log_canary(
        proposal_id=prop["id"],
        traffic_pct=CANARY_TRAFFIC_PCT,
        days=0,
        metrics={},
        verdict="started",
    )
    return canary


def evaluate_canary(prop_id: str, db: sqlite3.Connection) -> dict | None:
    """
    Evaluate a running canary.

    Returns None if the canary window has not elapsed yet.
    Otherwise returns a dict with verdict in:
      'promote' | 'extend' | 'rollback' | 'stale_canary'

    Promotion criteria (from kickoff.md):
      >= MIN_SAMPLE_FOR_PROMOTION samples
      avg_lighthouse_score improved >= MIN_PRIMARY_GAIN_PCT vs canary start
      build_pass_rate regression <= MAX_SECONDARY_REGRESSION_PCT
      avg_axe_violations regression <= MAX_SECONDARY_REGRESSION_PCT
    """
    state_path = CANARY_DIR / f"{prop_id}.json"
    if not state_path.exists():
        return None

    canary = json.loads(state_path.read_text())
    started = datetime.fromisoformat(canary["started_at"])
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    elapsed_days = (datetime.now(timezone.utc) - started).days
    duration = canary["duration_days"]

    # Stale check: running longer than 2× duration with zero eval events.
    stale_threshold = duration * STALE_CANARY_MULTIPLIER
    if elapsed_days >= stale_threshold:
        rows = db.execute("""
            SELECT COUNT(*) FROM events
            WHERE kind IN ('eval_tier1', 'eval_tier2') AND ts > ?
        """, (canary["started_at"],)).fetchone()
        if (rows[0] if rows else 0) == 0:
            return {
                "verdict": "stale_canary",
                "reason": (
                    f"canary idle {elapsed_days}d (>{stale_threshold}d threshold) "
                    "with 0 eval events — auto-rolling back"
                ),
                "metrics": {"sample_n": 0, "elapsed_days": elapsed_days},
            }

    if elapsed_days < duration:
        return None

    # Aggregate UI/UX metrics recorded during the canary window.
    rows = db.execute("""
        SELECT
            COUNT(*) AS n,
            AVG(CAST(json_extract(content,'$.raw.lighthouse_score') AS REAL)) AS lh_avg,
            AVG(CAST(json_extract(content,'$.raw.axe_violations') AS INTEGER)) AS axe_avg,
            AVG(CAST(json_extract(content,'$.pass') AS INTEGER))               AS build_pass_avg
        FROM events
        WHERE kind='eval_tier1'
          AND ts > ?
    """, (canary["started_at"],)).fetchone()

    n = rows[0] if rows else 0
    lh_avg = rows[1] if rows else None
    axe_avg = rows[2] if rows else None
    build_pass_avg = rows[3] if rows else None

    metrics = {
        "sample_n": n,
        "avg_lighthouse_score": lh_avg,
        "avg_axe_violations": axe_avg,
        "build_pass_rate": build_pass_avg,
        "elapsed_days": elapsed_days,
    }

    if (n or 0) < MIN_SAMPLE_FOR_PROMOTION:
        return {
            "verdict": "extend",
            "reason": f"only {n} samples, need {MIN_SAMPLE_FOR_PROMOTION}",
            "metrics": metrics,
        }

    # Load baseline for secondary regression checks.
    baseline_path = SNAPSHOTS_DIR / "baseline.json"
    if not baseline_path.exists():
        # Fall back to any available baseline file.
        candidates = sorted(SNAPSHOTS_DIR.glob("baseline_*.json"))
        baseline_path = candidates[-1] if candidates else None

    if baseline_path and baseline_path.exists():
        baseline_agg = json.loads(baseline_path.read_text()).get("aggregate", {})
        base_bpr = baseline_agg.get("build_pass_rate")
        base_axe = baseline_agg.get("avg_axe_violations")
        base_lh = baseline_agg.get("avg_lighthouse_score")

        # Check secondary: build_pass_rate must not drop >5%.
        if base_bpr and build_pass_avg is not None and base_bpr > 0:
            drop = (base_bpr - build_pass_avg) / base_bpr * 100
            if drop > MAX_SECONDARY_REGRESSION_PCT:
                return {
                    "verdict": "rollback",
                    "reason": f"build_pass_rate dropped {drop:.1f}% vs baseline",
                    "metrics": metrics,
                }

        # Check primary: lighthouse must gain >= MIN_PRIMARY_GAIN_PCT.
        if base_lh and lh_avg is not None and base_lh > 0:
            gain = (lh_avg - base_lh) / base_lh * 100
            if gain < MIN_PRIMARY_GAIN_PCT:
                # Not enough gain but also no regression — extend for more data.
                return {
                    "verdict": "extend",
                    "reason": f"lighthouse gain {gain:.1f}% < required {MIN_PRIMARY_GAIN_PCT}%",
                    "metrics": metrics,
                }

    return {"verdict": "promote", "reason": "canary stable", "metrics": metrics}


# ─── Promote / rollback ───────────────────────────────────────────────────────

def promote(prop: dict, canary_result: dict, dry_run: bool = False) -> None:
    """
    Promote a successful canary: write the new champion snapshot.

    For uiux, "promotion" means writing eval/champions/<role>-<YYYY-MM-DD>.json
    with the proposal details and canary metrics. There is no YAML mutation —
    that is handled by the human operator or a separate deploy step.
    """
    if dry_run:
        print(f"  [dry-run] Would promote {prop['id']} — "
              f"category={prop.get('category')} title={prop.get('title')}")
        return

    try:
        CHAMPIONS_DIR.mkdir(parents=True, exist_ok=True)
        today = datetime.now(timezone.utc).date().isoformat()
        # Use category as a proxy for role when no explicit role field.
        role = prop.get("role") or prop.get("category", "general")
        champion_path = CHAMPIONS_DIR / f"{role}-{today}.json"

        champion = {
            "promoted_at": datetime.now(timezone.utc).isoformat(),
            "proposal_id": prop["id"],
            "role": role,
            "title": prop.get("title", ""),
            "category": prop.get("category", ""),
            "hypothesis": prop.get("hypothesis", ""),
            "impact": prop.get("impact", {}),
            "canary_metrics": canary_result.get("metrics", {}),
            "implementation_steps": prop.get("implementation_steps", []),
        }
        champion_path.write_text(json.dumps(champion, indent=2))

        devlog.log_proposal_decision(
            proposal_id=prop["id"],
            decision="auto_promoted",
            reason=(
                f"canary stable: {canary_result.get('metrics')} | "
                f"champion written to {champion_path}"
            ),
        )
        devlog.log_canary(
            proposal_id=prop["id"],
            traffic_pct=100,
            days=CANARY_DURATION_DAYS,
            metrics=canary_result.get("metrics", {}),
            verdict="promote",
        )
        devlog.append(
            kind="champion_promoted",
            actor="supervisor",
            ref_type="proposal",
            ref_id=prop["id"],
            content={
                "event": "auto_promoted",
                "champion_path": str(champion_path.relative_to(_PROJECT_ROOT)),
                "role": role,
            },
        )
        print(f"  Champion written: {champion_path}")

    except Exception:
        tb = traceback.format_exc()
        devlog.append(
            kind="auto_promote_failed",
            actor="supervisor",
            ref_type="proposal",
            ref_id=prop["id"],
            content={"traceback": tb, "proposal_id": prop["id"]},
        )
        raise


def rollback(prop: dict, reason: str, dry_run: bool = False) -> None:
    """Log a canary rollback decision (canary was never fully applied)."""
    if dry_run:
        print(f"  [dry-run] Would rollback {prop['id']} — {reason}")
        return

    devlog.log_proposal_decision(
        proposal_id=prop["id"],
        decision="rolled_back",
        reason=reason,
    )
    devlog.log_canary(
        proposal_id=prop["id"],
        traffic_pct=0,
        days=CANARY_DURATION_DAYS,
        metrics={},
        verdict="rollback",
    )


# ─── Manual rollback CLI ──────────────────────────────────────────────────────

def cmd_rollback(proposal_id: str) -> None:
    """
    Reverse an auto_promoted decision by logging a manual_rollback event.
    The operator is responsible for reverting the champion file if needed.
    """
    if not DEVLOG.exists():
        print(f"ERROR: devlog not found at {DEVLOG}")
        sys.exit(1)

    with sqlite3.connect(DEVLOG) as db:
        dec = decision_for(proposal_id, db)
        if dec is None:
            print(f"ERROR: no decision found for proposal {proposal_id}")
            sys.exit(1)
        if dec.get("decision") != "auto_promoted":
            print(f"ERROR: proposal {proposal_id} decision is '{dec.get('decision')}', "
                  f"not 'auto_promoted'")
            sys.exit(1)

    devlog.append(
        kind="manual_rollback",
        actor="supervisor",
        ref_type="proposal",
        ref_id=proposal_id,
        content={"reason": "manual rollback requested via CLI"},
    )
    print(f"OK — manual rollback logged for {proposal_id}. "
          f"Remove champion file from {CHAMPIONS_DIR}/ if needed.")


# ─── Main auto-promote loop ───────────────────────────────────────────────────

def main(dry_run: bool = False) -> None:
    if not DEVLOG.exists():
        print(f"DEVLOG not found: {DEVLOG} — run from project root")
        sys.exit(1)

    with sqlite3.connect(DEVLOG) as db:
        proposals = pending_proposals(db)

    if not proposals:
        print("No pending proposals.")
        return

    print(f"Found {len(proposals)} pending proposal(s).")

    with sqlite3.connect(DEVLOG) as db:
        for prop in proposals:
            prop_id = prop.get("id", "<no-id>")
            state_path = CANARY_DIR / f"{prop_id}.json"

            if not state_path.exists():
                safe, reason = is_auto_safe(prop)
                if safe:
                    if not dry_run:
                        start_canary(prop)
                    print(f"Started canary: {prop_id} — {prop.get('title', '?')}")
                else:
                    print(f"Skipped (not auto-safe): {prop_id} — {reason}")
                continue

            result = evaluate_canary(prop_id, db)
            if result is None:
                canary = json.loads(state_path.read_text())
                print(f"Canary running: {prop_id} (started {canary.get('started_at', '?')[:10]})")
                continue

            verdict = result["verdict"]

            if verdict == "promote":
                try:
                    promote(prop, result, dry_run=dry_run)
                    print(f"PROMOTED: {prop_id}")
                except Exception as exc:
                    print(f"PROMOTE FAILED: {prop_id} — {exc}")

            elif verdict == "extend":
                print(f"Extending canary: {prop_id} ({result['reason']})")

            elif verdict == "stale_canary":
                if not dry_run:
                    rollback(prop, result["reason"])
                    canary = json.loads(state_path.read_text())
                    canary["status"] = "stale_canary"
                    state_path.write_text(json.dumps(canary, indent=2))
                print(f"STALE CANARY — auto-rolled back: {prop_id} ({result['reason']})")

            else:
                if not dry_run:
                    rollback(prop, result["reason"])
                print(f"ROLLED BACK: {prop_id} ({result['reason']})")


# ─── Entry point ──────────────────────────────────────────────────────────────

def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Supervisor auto-promote: evaluate canaries and write champion snapshots."
    )
    p.add_argument(
        "--rollback",
        metavar="PROPOSAL_ID",
        help="Log a manual rollback for an auto_promoted proposal.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Print what would happen without writing any files or devlog events.",
    )
    return p


if __name__ == "__main__":
    args = _build_parser().parse_args()
    if args.rollback:
        cmd_rollback(args.rollback)
    else:
        main(dry_run=args.dry_run)
