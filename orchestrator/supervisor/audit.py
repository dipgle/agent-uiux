#!/usr/bin/env python3
"""
Ported from agent-mv (video) project — adapted for UI/UX pipeline.

Supervisor Job A — System audit (daily cron).
Detects recent model failures, stale UCs, untested TCs, cost-per-feature
trends, circuit-breaker status, and champion changes.

Output: eval/reports/daily-<YYYY-MM-DD>.md + devlog events.
"""

from __future__ import annotations
import json
import sqlite3
import sys
from datetime import date
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib import devlog  # noqa: E402

DEVLOG = Path("logs/devlog.sqlite")
REPORTS = Path("eval/reports")
DAYS_WINDOW = 7        # rolling window for trend analysis
STALE_UC_DAYS = 14     # UC not touched in this many days → stale
BREAKERS_FILE = Path("eval/breakers.json")


# ─── Recent failures (model_runs with accepted=0) ──────────────────────────
def detect_failures(db: sqlite3.Connection) -> list[dict]:
    rows = db.execute(f"""
        SELECT
            actor                                                AS role,
            json_extract(content,'$.model')                      AS model,
            COUNT(*)                                             AS n,
            SUM(CAST(json_extract(content,'$.accepted') AS INTEGER)) AS accepted_n,
            AVG(CAST(json_extract(content,'$.latency_ms') AS REAL)) AS avg_ms
        FROM events
        WHERE kind='model_run'
          AND ts > datetime('now', ?)
        GROUP BY role, model
        HAVING n >= 3 AND accepted_n = 0
        ORDER BY n DESC
        LIMIT 10
    """, (f"-{DAYS_WINDOW} days",)).fetchall()
    cols = ["role", "model", "n", "accepted_n", "avg_ms"]
    return [dict(zip(cols, r)) for r in rows]


# ─── Stale UCs (not touched in N days) ─────────────────────────────────────
def detect_stale_ucs(db: sqlite3.Connection) -> list[dict]:
    rows = db.execute(f"""
        SELECT
            uc.id                          AS uc_id,
            uc.title                       AS title,
            uc.status                      AS status,
            MAX(e.ts)                      AS last_event_ts
        FROM use_cases uc
        LEFT JOIN events e ON e.ref_id = uc.id
        WHERE uc.status NOT IN ('done', 'cancelled')
        GROUP BY uc.id
        HAVING last_event_ts IS NULL
           OR last_event_ts < datetime('now', ?)
        ORDER BY last_event_ts ASC
        LIMIT 20
    """, (f"-{STALE_UC_DAYS} days",)).fetchall()
    cols = ["uc_id", "title", "status", "last_event_ts"]
    return [dict(zip(cols, r)) for r in rows]


# ─── Untested TCs (no test_runs row) ───────────────────────────────────────
def detect_untested_tcs(db: sqlite3.Connection) -> list[dict]:
    rows = db.execute("""
        SELECT
            tc.id         AS tc_id,
            tc.title      AS title,
            tc.use_case_id AS uc_id
        FROM test_cases tc
        LEFT JOIN test_runs tr ON tr.test_case_id = tc.id
        WHERE tr.id IS NULL
        ORDER BY tc.id
        LIMIT 20
    """).fetchall()
    cols = ["tc_id", "title", "uc_id"]
    return [dict(zip(cols, r)) for r in rows]


# ─── Cost-per-feature trend ─────────────────────────────────────────────────
def detect_cost_trend(db: sqlite3.Connection) -> list[dict]:
    rows = db.execute(f"""
        SELECT
            ref_id                                                    AS feature_id,
            SUM(CAST(json_extract(content,'$.cost.total_usd') AS REAL)) AS total_usd,
            COUNT(*)                                                  AS n_calls
        FROM events
        WHERE kind='model_run' AND ref_id != ''
          AND ts > datetime('now', ?)
        GROUP BY ref_id
        ORDER BY total_usd DESC
        LIMIT 10
    """, (f"-{DAYS_WINDOW} days",)).fetchall()
    cols = ["feature_id", "total_usd", "n_calls"]
    return [dict(zip(cols, r)) for r in rows]


# ─── Breaker status from eval/breakers.json ────────────────────────────────
def detect_breaker_status() -> list[dict]:
    if not BREAKERS_FILE.exists():
        return []
    try:
        data: dict[str, Any] = json.loads(BREAKERS_FILE.read_text())
    except Exception:
        return []
    out = []
    for name, state in data.items():
        out.append({
            "breaker": name,
            "state": state.get("state", "unknown"),
            "failures": state.get("failures", 0),
            "last_failure": state.get("last_failure"),
        })
    return out


# ─── Champion changes ───────────────────────────────────────────────────────
def detect_champion_changes(db: sqlite3.Connection) -> list[dict]:
    rows = db.execute(f"""
        SELECT
            ref_id        AS feature_id,
            content       AS content_raw,
            ts
        FROM events
        WHERE kind='champion_change'
          AND ts > datetime('now', ?)
        ORDER BY ts DESC
        LIMIT 10
    """, (f"-{DAYS_WINDOW} days",)).fetchall()
    out = []
    for feature_id, content_raw, ts in rows:
        try:
            c = json.loads(content_raw)
        except Exception:
            c = {}
        out.append({"feature_id": feature_id, "ts": ts, **c})
    return out


# ─── Report writer ───────────────────────────────────────────────────────────
def write_report(findings: dict) -> Path:
    REPORTS.mkdir(parents=True, exist_ok=True)
    today = date.today().isoformat()
    report_path = REPORTS / f"daily-{today}.md"

    parts = [
        f"# Daily audit — {today}",
        "",
        f"Window: last {DAYS_WINDOW} days. Generated by supervisor/audit.py.",
        "",
    ]

    # -- Cost rollup section placeholder (cost_rollup.py appends its own block)
    parts += ["## Cost rollup", "", "_see cost-rollup-{today}.json_", ""]

    # -- Recent failures
    parts += ["## Recent failures", ""]
    if findings["failures"]:
        parts.append("| Role | Model | N runs | Accepted | Avg ms |")
        parts.append("|---|---|---|---|---|")
        for f in findings["failures"]:
            parts.append(
                f"| {f['role']} | `{f['model']}` | {f['n']} | {f['accepted_n']} "
                f"| {int(f['avg_ms'] or 0)} |"
            )
    else:
        parts.append("_no fully-failing model runs_")

    # -- Stale UCs
    parts += ["", "## Stale UCs", ""]
    if findings["stale_ucs"]:
        parts.append("| UC | Title | Status | Last event |")
        parts.append("|---|---|---|---|")
        for u in findings["stale_ucs"]:
            parts.append(
                f"| {u['uc_id']} | {u['title']} | {u['status']} "
                f"| {u['last_event_ts'] or 'never'} |"
            )
    else:
        parts.append("_no stale UCs_")

    # -- Untested TCs
    parts += ["", "## Untested TCs", ""]
    if findings["untested_tcs"]:
        parts.append("| TC | UC | Title |")
        parts.append("|---|---|---|")
        for t in findings["untested_tcs"]:
            parts.append(f"| {t['tc_id']} | {t['uc_id']} | {t['title']} |")
    else:
        parts.append("_all test cases have at least one run_")

    # -- Breaker status
    parts += ["", "## Breaker status", ""]
    if findings["breakers"]:
        parts.append("| Breaker | State | Failures | Last failure |")
        parts.append("|---|---|---|---|")
        for b in findings["breakers"]:
            parts.append(
                f"| {b['breaker']} | **{b['state']}** | {b['failures']} "
                f"| {b['last_failure'] or '-'} |"
            )
    else:
        parts.append("_no breakers file or all closed_")

    # -- Champion changes
    parts += ["", "## Champion changes", ""]
    if findings["champion_changes"]:
        for c in findings["champion_changes"]:
            parts.append(
                f"- `{c['feature_id']}` at {c['ts']}: "
                f"{c.get('from_variant','?')} → {c.get('to_variant','?')}"
            )
    else:
        parts.append("_no champion changes this period_")

    parts.append("")
    report_path.write_text("\n".join(parts))
    return report_path


def main():
    if not DEVLOG.exists():
        print(f"DEVLOG not found: {DEVLOG} — run from project root")
        sys.exit(1)

    with sqlite3.connect(DEVLOG) as db:
        findings = {
            "failures": detect_failures(db),
            "stale_ucs": detect_stale_ucs(db),
            "untested_tcs": detect_untested_tcs(db),
            "cost_trend": detect_cost_trend(db),
            "breakers": detect_breaker_status(),
            "champion_changes": detect_champion_changes(db),
        }

    report_path = write_report(findings)
    print(f"Audit report: {report_path}")

    devlog.append(
        kind="audit_summary",
        actor="supervisor",
        ref_type="system",
        ref_id=date.today().isoformat(),
        content={
            "report_path": str(report_path),
            "failure_n": len(findings["failures"]),
            "stale_uc_n": len(findings["stale_ucs"]),
            "untested_tc_n": len(findings["untested_tcs"]),
            "open_breakers": sum(
                1 for b in findings["breakers"] if b["state"] == "open"
            ),
            "champion_changes_n": len(findings["champion_changes"]),
        },
    )


if __name__ == "__main__":
    main()
