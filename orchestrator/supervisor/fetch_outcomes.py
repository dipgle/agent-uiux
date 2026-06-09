#!/usr/bin/env python3
"""
Ported from agent-mv (video) project — adapted for UI/UX pipeline.

Scans out/<feature_id>/ dirs for CI-generated lighthouse-report.json and
axe-report.json (Tier-3 ground truth) and emits kind=outcome devlog events.
If those files don't exist yet (CI not wired), no-ops gracefully.

Schedule:
    daily at 03:00 (after audit + cost rollup):
        0 3 * * * cd /path/to/uiux && python orchestrator/supervisor/fetch_outcomes.py

CLI:
    python orchestrator/supervisor/fetch_outcomes.py              # scan all out/*/
    python orchestrator/supervisor/fetch_outcomes.py --feature X  # single feature
    python orchestrator/supervisor/fetch_outcomes.py --force       # re-emit even if recent
"""

from __future__ import annotations
import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib import devlog  # noqa: E402

DEVLOG = Path("logs/devlog.sqlite")
OUT_DIR = Path("out")
REFRESH_DAYS = 1   # don't re-emit within this window unless --force

# CI report filenames expected inside each out/<feature_id>/ dir.
CI_REPORTS = ["lighthouse-report.json", "axe-report.json"]


def _last_outcome_ts(db: sqlite3.Connection, feature_id: str) -> datetime | None:
    """Return timestamp of the most recent outcome event for this feature."""
    row = db.execute("""
        SELECT MAX(ts) FROM events
        WHERE kind='outcome' AND ref_id=?
    """, (feature_id,)).fetchone()
    if row and row[0]:
        try:
            raw = row[0].replace(" ", "T")
            if not raw.endswith("Z"):
                raw += "+00:00"
            return datetime.fromisoformat(raw)
        except ValueError:
            return None
    return None


def _is_fresh(db: sqlite3.Connection, feature_id: str) -> bool:
    """Return True if an outcome was logged within REFRESH_DAYS."""
    last = _last_outcome_ts(db, feature_id)
    if last is None:
        return False
    age_days = (datetime.now(timezone.utc) - last).days
    return age_days < REFRESH_DAYS


def scan_features(force: bool = False) -> list[str]:
    """Return feature_ids that have at least one CI report and need a refresh."""
    if not OUT_DIR.exists():
        return []
    candidates = []
    for feature_dir in sorted(OUT_DIR.iterdir()):
        if not feature_dir.is_dir():
            continue
        has_report = any((feature_dir / fname).exists() for fname in CI_REPORTS)
        if has_report:
            candidates.append(feature_dir.name)
    return candidates


def ingest_feature(db: sqlite3.Connection, feature_id: str, force: bool) -> int:
    """
    Read CI reports for one feature and emit outcome events.
    Returns number of outcome events emitted.
    """
    if not force and _is_fresh(db, feature_id):
        return 0

    feature_dir = OUT_DIR / feature_id
    emitted = 0

    for fname in CI_REPORTS:
        report_path = feature_dir / fname
        if not report_path.exists():
            continue
        try:
            data = json.loads(report_path.read_text())
        except Exception as exc:
            print(f"[fetch_outcomes] Could not parse {report_path}: {exc}",
                  file=sys.stderr)
            continue

        # Derive a short source tag from the filename (e.g. "lighthouse", "axe").
        source = fname.replace("-report.json", "")

        devlog.append(
            kind="outcome",
            actor=f"ci:{source}",
            ref_type="feature",
            ref_id=feature_id,
            content={
                "source": source,
                "report_file": str(report_path),
                "data": data,
            },
        )
        emitted += 1

    return emitted


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--feature", help="Ingest a single feature_id")
    ap.add_argument("--force", action="store_true",
                    help="Re-emit even within freshness window")
    args = ap.parse_args()

    if not DEVLOG.exists():
        print(f"DEVLOG missing: {DEVLOG} — run from project root")
        sys.exit(1)

    if not OUT_DIR.exists():
        print("[fetch_outcomes] out/ dir not found — CI not yet wired, skipping.")
        devlog.append(
            kind="outcomes_summary",
            actor="supervisor",
            ref_type="system",
            ref_id=datetime.now(timezone.utc).date().isoformat(),
            content={"features_n": 0, "outcomes_emitted": 0, "note": "out/ missing"},
        )
        return

    if args.feature:
        feature_dirs = [args.feature]
    else:
        feature_dirs = scan_features(force=args.force)

    if not feature_dirs:
        print("[fetch_outcomes] No CI reports found in out/ — skipping.")
        devlog.append(
            kind="outcomes_summary",
            actor="supervisor",
            ref_type="system",
            ref_id=datetime.now(timezone.utc).date().isoformat(),
            content={"features_n": 0, "outcomes_emitted": 0,
                     "note": "no CI reports found"},
        )
        return

    print(f"[fetch_outcomes] Scanning {len(feature_dirs)} feature(s)...")
    total_emitted = 0

    with sqlite3.connect(DEVLOG) as db:
        for feature_id in feature_dirs:
            n = ingest_feature(db, feature_id, force=args.force)
            total_emitted += n
            if n:
                print(f"  {feature_id}: {n} outcome event(s) emitted")
            else:
                print(f"  {feature_id}: skipped (fresh or no reports)")

    print(f"[fetch_outcomes] Done — {total_emitted} outcome event(s) total.")

    devlog.append(
        kind="outcomes_summary",
        actor="supervisor",
        ref_type="system",
        ref_id=datetime.now(timezone.utc).date().isoformat(),
        content={
            "features_n": len(feature_dirs),
            "outcomes_emitted": total_emitted,
        },
    )


if __name__ == "__main__":
    main()
