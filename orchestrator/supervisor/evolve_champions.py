#!/usr/bin/env python3
"""
Ported from agent-mv (video) project — adapted for UI/UX pipeline.

Champion set evolution: snapshot current champion state per role to
eval/champions/<role>-<YYYY-MM-DD>.json with all UI/UX-relevant metrics.

Method (no human input):
  1. Top 20% by avg_lighthouse_score in last 90 days → promoted to champion
  2. Bottom 20% by avg_lighthouse_score             → demoted to anti-pattern
  3. Diversity guardrail: keep top 5 per intent-category

UI/UX champion fields: avg_lighthouse_score, avg_axe_violations,
build_pass_rate, avg_bundle_kb, avg_ts_errors, avg_latency_ms, avg_cost_usd.
(Replaces video fields: watch_through_pct, motion preset, audio voice.)

Output:
  - logs/devlog.sqlite events kind='champion_evolve'
  - eval/champions/index.json — lookup for planner and reviewer
  - eval/champions/<role>-<YYYY-MM-DD>.json per evolved role
"""

from __future__ import annotations
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib import devlog  # noqa: E402

DEVLOG = Path("logs/devlog.sqlite")
CHAMPIONS_DIR = Path("eval/champions")
INDEX_PATH = CHAMPIONS_DIR / "index.json"

WINDOW_DAYS = 90
TOP_PCT = 0.20
BOTTOM_PCT = 0.20
MAX_PER_CATEGORY = 5
MIN_SAMPLE_FOR_SIGNAL = 10


def fetch_candidates(db: sqlite3.Connection) -> list[dict]:
    """Pull all features with Tier-1 eval data in the recent window."""
    rows = db.execute(f"""
        SELECT
            ref_id                                                              AS feature_id,
            AVG(CAST(json_extract(content,'$.raw.lighthouse_score') AS REAL))   AS avg_lh,
            AVG(CAST(json_extract(content,'$.raw.axe_violations') AS INTEGER))  AS avg_axe,
            AVG(CAST(json_extract(content,'$.pass') AS INTEGER))                AS build_pass_rate,
            AVG(CAST(json_extract(content,'$.raw.bundle_kb') AS REAL))          AS avg_bundle_kb,
            AVG(CAST(json_extract(content,'$.raw.ts_errors') AS REAL))          AS avg_ts_errors,
            MIN(ts)                                                              AS first_at,
            MAX(ts)                                                              AS last_at,
            COUNT(*)                                                             AS n_evals
        FROM events
        WHERE kind='eval_tier1'
          AND ts > datetime('now', '-{WINDOW_DAYS} days')
          AND ref_id != ''
        GROUP BY ref_id
    """).fetchall()

    # Also pull latency/cost from model_run events.
    cost_rows = {
        r[0]: {"avg_latency_ms": r[1], "avg_cost_usd": r[2]}
        for r in db.execute(f"""
            SELECT
                ref_id,
                AVG(CAST(json_extract(content,'$.latency_ms') AS REAL)) AS avg_latency_ms,
                AVG(CAST(json_extract(content,'$.cost_usd') AS REAL))   AS avg_cost_usd
            FROM events
            WHERE kind='model_run'
              AND ts > datetime('now', '-{WINDOW_DAYS} days')
              AND ref_id != ''
            GROUP BY ref_id
        """).fetchall()
    }

    candidates = []
    for (fid, avg_lh, avg_axe, bpr, avg_bkb, avg_ts, first, last, n) in rows:
        if avg_lh is None:
            continue
        extra = cost_rows.get(fid, {})
        candidates.append({
            "feature_id": fid,
            "avg_lighthouse_score": round(float(avg_lh), 2),
            "avg_axe_violations": round(float(avg_axe), 2) if avg_axe is not None else None,
            "build_pass_rate": round(float(bpr), 3) if bpr is not None else None,
            "avg_bundle_kb": round(float(avg_bkb), 1) if avg_bkb is not None else None,
            "avg_ts_errors": round(float(avg_ts), 2) if avg_ts is not None else None,
            "avg_latency_ms": round(extra.get("avg_latency_ms") or 0, 1),
            "avg_cost_usd": round(extra.get("avg_cost_usd") or 0.0, 6),
            "first_eval_at": first,
            "last_eval_at": last,
            "n_evals": int(n),
        })
    return candidates


def category_of(db: sqlite3.Connection, feature_id: str) -> str:
    """Infer category from planner model_run prompt hash (lightweight bucket)."""
    row = db.execute("""
        SELECT content FROM events
        WHERE kind='model_run' AND ref_id=? AND actor='planner'
        ORDER BY ts ASC LIMIT 1
    """, (feature_id,)).fetchone()
    if not row:
        return "uncategorised"
    try:
        text = json.loads(row[0]).get("prompt_hash", "")
    except Exception:
        text = ""
    return f"bucket_{text[:2]}" if text else "uncategorised"


def classify(candidates: list[dict]) -> dict:
    if len(candidates) < MIN_SAMPLE_FOR_SIGNAL:
        return {
            "champions": [],
            "anti_patterns": [],
            "reason": f"insufficient samples ({len(candidates)} < {MIN_SAMPLE_FOR_SIGNAL})",
        }

    # Primary sort key: lighthouse score (higher = better).
    sorted_c = sorted(candidates, key=lambda x: -(x["avg_lighthouse_score"] or 0))
    n_top = max(1, int(len(sorted_c) * TOP_PCT))
    n_bot = max(1, int(len(sorted_c) * BOTTOM_PCT))
    return {
        "champions": sorted_c[:n_top],
        "anti_patterns": sorted_c[-n_bot:],
    }


def cap_per_category(
    db: sqlite3.Connection, items: list[dict], max_per_cat: int
) -> list[dict]:
    by_cat: dict[str, list[dict]] = defaultdict(list)
    for it in items:
        cat = category_of(db, it["feature_id"])
        it["category"] = cat
        by_cat[cat].append(it)
    out = []
    for cat, lst in by_cat.items():
        out.extend(lst[:max_per_cat])
    return out


def write_role_snapshots(champions: list[dict]) -> None:
    """Write per-role champion snapshot files alongside index.json."""
    CHAMPIONS_DIR.mkdir(parents=True, exist_ok=True)
    today = date.today().isoformat()
    # Group by category as a proxy for role.
    by_role: dict[str, list[dict]] = defaultdict(list)
    for c in champions:
        role = c.get("category", "general")
        by_role[role].append(c)
    for role, items in by_role.items():
        path = CHAMPIONS_DIR / f"{role}-{today}.json"
        path.write_text(json.dumps({
            "role": role,
            "evolved_at": datetime.utcnow().isoformat() + "Z",
            "champions": items,
        }, indent=2, ensure_ascii=False))


def main() -> None:
    if not DEVLOG.exists():
        print(f"DEVLOG missing: {DEVLOG}")
        sys.exit(1)

    with sqlite3.connect(DEVLOG) as db:
        candidates = fetch_candidates(db)
        classified = classify(candidates)
        champions = cap_per_category(db, classified.get("champions", []), MAX_PER_CATEGORY)
        anti_patterns = classified.get("anti_patterns", [])

    output = {
        "window_days": WINDOW_DAYS,
        "evolved_at": datetime.utcnow().isoformat() + "Z",
        "champions_n": len(champions),
        "anti_patterns_n": len(anti_patterns),
        "candidates_n": len(candidates),
        "champions": champions,
        "anti_patterns": anti_patterns,
        "note": classified.get("reason"),
    }

    CHAMPIONS_DIR.mkdir(parents=True, exist_ok=True)
    INDEX_PATH.write_text(json.dumps(output, indent=2, ensure_ascii=False))

    write_role_snapshots(champions)

    print(f"Champions index -> {INDEX_PATH}")
    print(f"  candidates: {len(candidates)}")
    print(f"  champions:  {len(champions)}")
    print(f"  anti:       {len(anti_patterns)}")
    if output.get("note"):
        print(f"  note:       {output['note']}")
    for c in champions[:5]:
        print(
            f"    [+] {c['feature_id']:20s}  "
            f"lh={c['avg_lighthouse_score']:.1f}  "
            f"axe={c.get('avg_axe_violations', '?')}  "
            f"cat={c.get('category', '?')}"
        )

    devlog.append(
        kind="champion_evolve",
        actor="supervisor",
        ref_type="system",
        ref_id=date.today().isoformat(),
        content=output,
    )


if __name__ == "__main__":
    main()
