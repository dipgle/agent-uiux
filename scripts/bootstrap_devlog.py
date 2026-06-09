#!/usr/bin/env python3
"""
Fresh-clone bootstrap — create logs/devlog.sqlite from eval/schema.sql.

Idempotent: safe to re-run. Will NOT clobber existing data.

Run:
    python3 scripts/bootstrap_devlog.py
"""
from __future__ import annotations
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "logs" / "devlog.sqlite"
SCHEMA = ROOT / "eval" / "schema.sql"


def main() -> int:
    if not SCHEMA.exists():
        print(f"ERROR: {SCHEMA} missing", file=sys.stderr)
        return 2

    DB.parent.mkdir(parents=True, exist_ok=True)
    is_fresh = not DB.exists()

    with sqlite3.connect(DB) as db:
        db.executescript(SCHEMA.read_text())

    with sqlite3.connect(DB) as db:
        n_tables = db.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table'"
        ).fetchone()[0]
        n_views = db.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='view'"
        ).fetchone()[0]
        n_events = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        n_ucs = db.execute("SELECT COUNT(*) FROM use_cases").fetchone()[0]

    state = "created" if is_fresh else "updated"
    print(f"logs/devlog.sqlite {state} — {n_tables} tables, {n_views} views, "
          f"{n_events} events, {n_ucs} use_cases.")

    if n_ucs == 0:
        print("\nNext: seed initial UCs by running:")
        print("  python3 scripts/seed_ucs.py")

    return 0


if __name__ == "__main__":
    sys.exit(main())
