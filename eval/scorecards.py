#!/usr/bin/env python3
"""
Generate per-model and per-judge scorecards from stress_test results.

Produces:
  eval/scorecards/generators/<role>/<model>.md  — capability matrix per generator
  eval/scorecards/judges/<judge_id>.md          — bias profile + calibration
  eval/scorecards/agreement_matrix.md           — pairwise Cohen's kappa
  eval/scorecards/summary.md                    — leaderboard

Key concept: every actor — automated metric, LLM judge, human reviewer — is
a first-class judge with tracked verdict history. NO judge is "ground truth".
The agreement matrix surfaces drift: when judge X consistently disagrees
with the panel, that's a calibration signal, not necessarily a "wrong" judge.

Usage:
    python3 eval/scorecards.py                # regenerate all
    python3 eval/scorecards.py --since 30     # last 30 days only
    python3 eval/scorecards.py --judge auto.lighthouse  # one judge
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean, median

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "orchestrator"))

DB = ROOT / "logs" / "devlog.sqlite"
OUT = ROOT / "eval" / "scorecards"
JUDGES_JSON = ROOT / "eval" / "judges.json"
INTENTS_JSON = ROOT / "eval" / "golden" / "intents.json"


def _stress_cells(since_iso: str | None = None) -> list[dict]:
    if not DB.exists():
        return []
    with sqlite3.connect(DB) as db:
        q = "SELECT content FROM events WHERE kind='stress_cell'"
        params: tuple = ()
        if since_iso:
            q += " AND ts >= ?"
            params = (since_iso,)
        rows = db.execute(q, params).fetchall()
    return [json.loads(r[0]) for r in rows]


def _judge_verdicts(since_iso: str | None = None) -> list[dict]:
    """Pull every kind=eval_tier{1,2,3} event with its judge label."""
    if not DB.exists():
        return []
    with sqlite3.connect(DB) as db:
        q = ("SELECT actor, ref_id, content FROM events "
             "WHERE kind IN ('eval_tier1','eval_tier2','eval_tier3')")
        params: tuple = ()
        if since_iso:
            q += " AND ts >= ?"
            params = (since_iso,)
        rows = db.execute(q, params).fetchall()
    out = []
    for actor, ref_id, content in rows:
        try:
            c = json.loads(content)
            out.append({"judge": actor, "feature_id": ref_id, **c})
        except Exception:
            continue
    return out


def _md_table(headers: list[str], rows: list[list[str]]) -> str:
    sep = " | ".join(["---"] * len(headers))
    out = ["| " + " | ".join(headers) + " |", "| " + sep + " |"]
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return "\n".join(out)


def generator_scorecards(cells: list[dict]) -> None:
    """One MD per (role, model) — pass rate × category, cost, latency."""
    bucket: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for cell in cells:
        combo = cell["combo"]
        for role in ("researcher", "planner", "executor", "reviewer"):
            model = combo.get(role)
            if model:
                bucket[(role, model)].append(cell)

    base = OUT / "generators"
    base.mkdir(parents=True, exist_ok=True)
    summary_rows: list[list[str]] = []

    for (role, model), runs in bucket.items():
        per_cat: dict[str, list[dict]] = defaultdict(list)
        per_diff: dict[str, list[dict]] = defaultdict(list)
        for r in runs:
            per_cat[r["intent_category"]].append(r)
            per_diff[r["intent_difficulty"]].append(r)

        n = len(runs)
        meets = sum(1 for r in runs if r["result"]["meets_expected"])
        builds = sum(1 for r in runs if r["result"]["build_pass"])
        avg_cost = mean([r["result"]["total_cost_usd"] for r in runs]) if runs else 0
        avg_lat = mean([r["result"]["total_latency_ms"] for r in runs]) if runs else 0

        cat_rows: list[list[str]] = []
        for cat in sorted(per_cat.keys()):
            cat_runs = per_cat[cat]
            cat_rows.append([
                cat, str(len(cat_runs)),
                f"{sum(1 for r in cat_runs if r['result']['build_pass'])/len(cat_runs):.0%}",
                f"{sum(1 for r in cat_runs if r['result']['meets_expected'])/len(cat_runs):.0%}",
                f"${mean(r['result']['total_cost_usd'] for r in cat_runs):.4f}",
            ])

        diff_rows: list[list[str]] = []
        for diff in ("trivial", "easy", "medium", "hard", "edge"):
            d_runs = per_diff.get(diff, [])
            if not d_runs:
                continue
            diff_rows.append([
                diff, str(len(d_runs)),
                f"{sum(1 for r in d_runs if r['result']['build_pass'])/len(d_runs):.0%}",
                f"{sum(1 for r in d_runs if r['result']['meets_expected'])/len(d_runs):.0%}",
            ])

        md = f"""# Scorecard — `{role}` × `{model}`

**Sample size:** {n} runs
**Build-pass rate:** {builds/n:.0%}
**Meets-expected rate:** {meets/n:.0%}
**Avg cost / run:** ${avg_cost:.4f}
**Avg latency / run:** {avg_lat/1000:.1f} s

## Per-category capability

{_md_table(["category", "n", "build_pass%", "meets_expected%", "avg_cost"], cat_rows) if cat_rows else "_(no data yet)_"}

## Per-difficulty capability

{_md_table(["difficulty", "n", "build_pass%", "meets_expected%"], diff_rows) if diff_rows else "_(no data yet)_"}

## Interpretation

- This judge has its own bias — pair these numbers with the agreement matrix at `eval/scorecards/agreement_matrix.md`.
- Promote to champion only if ≥30 samples, ≥15% gain vs incumbent, ≤5% regression any secondary (kickoff.md criteria).
"""
        path = base / f"{role}__{model.replace('/', '_').replace(':', '-')}.md"
        path.write_text(md)
        summary_rows.append([
            f"`{role}`", f"`{model}`", str(n),
            f"{builds/n:.0%}", f"{meets/n:.0%}", f"${avg_cost:.4f}",
        ])

    summary = f"""# Generator Leaderboard

{_md_table(["role", "model", "n", "build_pass%", "meets_expected%", "avg_cost"], summary_rows) if summary_rows else "_(no stress cells yet — run `python3 eval/stress_test.py --quick`)_"}
"""
    (OUT / "generator_leaderboard.md").write_text(summary)


def judge_scorecards(verdicts: list[dict]) -> None:
    """One MD per judge — verdict count, bias profile, latest calibration vs panel."""
    base = OUT / "judges"
    base.mkdir(parents=True, exist_ok=True)
    judges_meta = {j["id"]: j for j in json.loads(JUDGES_JSON.read_text())["judges"]}

    by_judge: dict[str, list[dict]] = defaultdict(list)
    for v in verdicts:
        by_judge[v["judge"]].append(v)

    summary_rows: list[list[str]] = []
    for judge_id, verds in by_judge.items():
        meta = judges_meta.get(judge_id, {})
        n = len(verds)
        avg_score = None
        scores = [v.get("score") for v in verds if isinstance(v.get("score"), (int, float))]
        if scores:
            avg_score = mean(scores)

        md = f"""# Judge — `{judge_id}`

**Kind:** {meta.get('kind', '?')}
**Model:** `{meta.get('model', '?')}`
**Dimensions:** {', '.join(meta.get('dimensions', []))}
**Bias profile:** _{meta.get('bias_profile', 'unknown')}_
**Weight in panel:** {meta.get('weight_in_panel', '?')}

## Verdict history (this period)

- N verdicts: **{n}**
- Mean score: **{avg_score:.2f}** _(scale: per `verdict_type` = {meta.get('verdict_type', '?')})_

## Calibration

See `eval/scorecards/agreement_matrix.md` for how this judge agrees with the rest of the panel. If this judge's pairwise kappa is consistently <0.4, it's drifting — either re-tune its prompt (LLM judge) or down-weight it (auto judge).

## Notes

- This judge has bias by design (see profile above). The fix when output trends bad isn't always to swap the judge — sometimes it's to add a second judge whose bias is orthogonal.
"""
        path = base / f"{judge_id.replace('.', '__')}.md"
        path.write_text(md)
        summary_rows.append([
            f"`{judge_id}`", meta.get("kind", "?"), str(n),
            f"{avg_score:.2f}" if avg_score is not None else "—",
            str(meta.get("weight_in_panel", "?")),
        ])

    summary = f"""# Judge Panel

Every actor that emits a verdict — automated, LLM, human — is a judge. None is ground truth.

{_md_table(["judge_id", "kind", "n_verdicts", "mean_score", "panel_weight"], summary_rows) if summary_rows else "_(no judge verdicts yet)_"}

## Panel composition principles

1. **Diverse families.** Reviewer family ≠ Executor family to avoid same-family agreement bias.
2. **Mix kinds.** Auto + LLM + human. Any one kind alone has predictable failure modes.
3. **Track agreement.** Pairwise Cohen's kappa surfaces drift before it costs releases.
4. **Bias profile is data.** Each judge's bias is logged in `eval/judges.json`; the panel is composed by orthogonal-bias selection.
"""
    (OUT / "judge_panel.md").write_text(summary)


def agreement_matrix(verdicts: list[dict]) -> None:
    """Pairwise Cohen's kappa between every judge pair on shared feature_ids.

    Cohen's kappa κ = (Po - Pe) / (1 - Pe) where Po is observed agreement and
    Pe is expected agreement by chance. Interpretation:
        κ ≥ 0.81  almost perfect
        0.61–0.80 substantial
        0.41–0.60 moderate
        0.21–0.40 fair
        ≤ 0.20    poor (judge drift signal)
    """
    base = OUT
    base.mkdir(parents=True, exist_ok=True)

    by_feat: dict[str, dict[str, str]] = defaultdict(dict)
    for v in verdicts:
        score = v.get("score")
        if score is None:
            continue
        # Bin to 3-class: low (1-2), mid (3), high (4-5)
        if score <= 2:
            cls = "low"
        elif score == 3:
            cls = "mid"
        else:
            cls = "high"
        by_feat[v["feature_id"]][v["judge"]] = cls

    judges = sorted({j for vs in by_feat.values() for j in vs})
    if not judges:
        (base / "agreement_matrix.md").write_text(
            "# Pairwise judge agreement\n\n_(no verdicts yet — run stress_test then re-run scorecards)_\n"
        )
        return

    def kappa(j1: str, j2: str) -> tuple[float, int]:
        pairs: list[tuple[str, str]] = []
        for feat, verds in by_feat.items():
            if j1 in verds and j2 in verds:
                pairs.append((verds[j1], verds[j2]))
        n = len(pairs)
        if n < 5:
            return float("nan"), n
        po = sum(1 for a, b in pairs if a == b) / n
        labels = ["low", "mid", "high"]
        pe = sum(
            (sum(1 for p in pairs if p[0] == lbl) / n) *
            (sum(1 for p in pairs if p[1] == lbl) / n)
            for lbl in labels
        )
        return (po - pe) / max(1 - pe, 0.001), n

    rows: list[list[str]] = []
    for j1 in judges:
        row = [f"`{j1}`"]
        for j2 in judges:
            if j1 == j2:
                row.append("·")
                continue
            k, n = kappa(j1, j2)
            if n < 5:
                row.append(f"_n={n}_")
            else:
                row.append(f"{k:.2f} (n={n})")
        rows.append(row)

    md = f"""# Pairwise judge agreement — Cohen's κ

Rows × columns = judges. Cell = κ on shared feature_ids (binned to low / mid / high score).
Sample size in parens; cells with n<5 are insufficient data, marked `_n=…_`.

**Reading the matrix:**
- κ ≥ 0.81 almost perfect (may signal same-family bias — worth checking)
- 0.41–0.60 moderate (healthy panel diversity)
- ≤ 0.20 poor (judge drift signal — investigate)

{_md_table(["judge"] + [f"`{j}`" for j in judges], rows)}
"""
    (base / "agreement_matrix.md").write_text(md)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", type=int, default=None,
                    help="only include verdicts from last N days")
    ap.add_argument("--judge", default=None,
                    help="filter to one judge_id")
    args = ap.parse_args()

    since_iso = None
    if args.since:
        cutoff = datetime.now(timezone.utc) - timedelta(days=args.since)
        since_iso = cutoff.isoformat()

    cells = _stress_cells(since_iso)
    verdicts = _judge_verdicts(since_iso)
    if args.judge:
        verdicts = [v for v in verdicts if v["judge"] == args.judge]

    OUT.mkdir(parents=True, exist_ok=True)
    generator_scorecards(cells)
    judge_scorecards(verdicts)
    agreement_matrix(verdicts)

    (OUT / "summary.md").write_text(f"""# Scorecard summary

Generated: {datetime.now(timezone.utc).isoformat(timespec='seconds')}
Window: {args.since or 'all-time'} days
Stress cells: {len(cells)}
Judge verdicts: {len(verdicts)}

- [Generator leaderboard](generator_leaderboard.md)
- [Judge panel](judge_panel.md)
- [Pairwise agreement κ](agreement_matrix.md)
- Per-generator drilldown: `generators/`
- Per-judge drilldown: `judges/`
""")
    print(f"Scorecards written to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
