#!/usr/bin/env python3
"""
Ported from agent-mv (video) project — adapted for UI/UX pipeline.

Supervisor — daily cost roll-up with forecast + alerting.
Aggregates model_run cost events; groups by feature and role (no per-modality
breakdown). Outputs JSON + appends a markdown summary to the daily report.

Output: eval/reports/cost-rollup-<YYYY-MM-DD>.json + markdown block appended
to eval/reports/daily-<YYYY-MM-DD>.md.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib import devlog  # noqa: E402

DEVLOG = Path("logs/devlog.sqlite")
REPORTS = Path("eval/reports")
MAX_PER_MONTH = float(os.environ.get("MAX_COST_PER_MONTH_USD", "500.00"))

WEBHOOK_URL: str = os.environ.get("COST_ALERT_WEBHOOK_URL", "").strip()
ALERT_THRESHOLD_PCT: float = float(os.environ.get("COST_ALERT_THRESHOLD_PCT", "75"))

ALERT_LEVELS = [
    (100.0, "CRITICAL"),
    (90.0,  "WARN"),
    (75.0,  "INFO"),
]

# UI/UX pipeline roles (no visual/audio roles from video project).
PIPELINE_ROLES = [
    "researcher", "planner", "executor", "reviewer", "adjudicator", "architect",
]


# ─── Aggregation queries ───────────────────────────────────────────────────────

def cost_per_feature(db: sqlite3.Connection, days: int = 30) -> list[dict]:
    rows = db.execute(f"""
        SELECT
            ref_id                                                    AS feature_id,
            SUM(CAST(json_extract(content,'$.cost.total_usd') AS REAL))      AS total_usd,
            SUM(CAST(json_extract(content,'$.cost.cloud_usd') AS REAL))      AS cloud_usd,
            SUM(CAST(json_extract(content,'$.cost.compute_usd') AS REAL))    AS compute_usd,
            SUM(CAST(json_extract(content,'$.cost.electricity_usd') AS REAL))AS elec_usd,
            SUM(CAST(json_extract(content,'$.latency_ms') AS REAL))/1000.0   AS total_s,
            COUNT(*)                                                  AS n_calls
        FROM events
        WHERE kind='model_run' AND ref_id != ''
          AND ts > datetime('now', '-{days} days')
        GROUP BY ref_id
        ORDER BY total_usd DESC
        LIMIT 50
    """).fetchall()
    cols = ["feature_id", "total_usd", "cloud_usd", "compute_usd",
            "elec_usd", "total_s", "n_calls"]
    return [dict(zip(cols, r)) for r in rows]


def cost_per_role(db: sqlite3.Connection, days: int = 30) -> list[dict]:
    """Group by pipeline role (actor field) instead of modality."""
    rows = db.execute(f"""
        SELECT
            actor                                                     AS role,
            COUNT(*)                                                  AS n,
            SUM(CAST(json_extract(content,'$.cost.total_usd') AS REAL))      AS total_usd,
            AVG(CAST(json_extract(content,'$.cost.total_usd') AS REAL))      AS avg_usd
        FROM events
        WHERE kind='model_run'
          AND ts > datetime('now', '-{days} days')
        GROUP BY role
        ORDER BY total_usd DESC
    """).fetchall()
    cols = ["role", "n", "total_usd", "avg_usd"]
    return [dict(zip(cols, r)) for r in rows]


def cost_per_model(db: sqlite3.Connection, days: int = 30) -> list[dict]:
    rows = db.execute(f"""
        SELECT
            json_extract(content,'$.model')                           AS model,
            json_extract(content,'$.tier')                            AS tier,
            COUNT(*)                                                  AS n,
            SUM(CAST(json_extract(content,'$.cost.total_usd') AS REAL))      AS total_usd,
            AVG(CAST(json_extract(content,'$.cost.total_usd') AS REAL))      AS avg_usd
        FROM events
        WHERE kind='model_run'
          AND ts > datetime('now', '-{days} days')
        GROUP BY model, tier
        ORDER BY total_usd DESC
    """).fetchall()
    cols = ["model", "tier", "n", "total_usd", "avg_usd"]
    return [dict(zip(cols, r)) for r in rows]


def month_to_date(db: sqlite3.Connection) -> dict:
    row = db.execute("""
        SELECT
            COALESCE(SUM(CAST(json_extract(content,'$.cost.total_usd') AS REAL)), 0) AS spent,
            COUNT(DISTINCT ref_id) AS features,
            COUNT(*) AS calls
        FROM events
        WHERE kind='model_run'
          AND strftime('%Y-%m', ts) = strftime('%Y-%m','now')
    """).fetchone()
    return {
        "spent_usd": float(row[0]),
        "features": int(row[1]),
        "calls": int(row[2]),
        "cap_usd": MAX_PER_MONTH,
        "remaining_usd": MAX_PER_MONTH - float(row[0]),
        "burn_rate_pct": float(row[0]) / MAX_PER_MONTH * 100 if MAX_PER_MONTH else 0,
    }


# ─── Forecast ──────────────────────────────────────────────────────────────────

def forecast_monthly(db: sqlite3.Connection) -> dict:
    """Project current 7-day burn rate to end of current month."""
    rows = db.execute("""
        SELECT DATE(ts) AS day,
               SUM(CAST(json_extract(content,'$.cost.total_usd') AS REAL)) AS day_usd
        FROM events
        WHERE kind='model_run'
          AND ts > datetime('now', '-7 days')
        GROUP BY day
        ORDER BY day
    """).fetchall()

    day_totals = [float(r[1] or 0) for r in rows]
    days_sampled = len(day_totals)
    daily_rate = sum(day_totals) / max(days_sampled, 1)

    mtd_row = db.execute("""
        SELECT COALESCE(SUM(CAST(json_extract(content,'$.cost.total_usd') AS REAL)), 0)
        FROM events
        WHERE kind='model_run'
          AND strftime('%Y-%m', ts) = strftime('%Y-%m','now')
    """).fetchone()
    mtd_spent = float(mtd_row[0] if mtd_row else 0)

    today = date.today()
    if today.month == 12:
        days_in_month = 31
    else:
        days_in_month = (
            date(today.year, today.month + 1, 1) - date(today.year, today.month, 1)
        ).days
    days_remaining = days_in_month - today.day
    monthly_projection = mtd_spent + days_remaining * daily_rate

    return {
        "monthly_projection_usd": round(monthly_projection, 4),
        "daily_rate_usd": round(daily_rate, 4),
        "days_remaining": days_remaining,
        "days_sampled": days_sampled,
        "mtd_spent_usd": round(mtd_spent, 4),
    }


def forecast_per_feature(db: sqlite3.Connection) -> dict:
    """Moving average of last 10 completed features (replaces per-video avg)."""
    rows = db.execute("""
        SELECT ref_id,
               SUM(CAST(json_extract(content,'$.cost.total_usd') AS REAL)) AS total_usd
        FROM events
        WHERE kind='model_run' AND ref_id != ''
        GROUP BY ref_id
        ORDER BY MAX(ts) DESC
        LIMIT 10
    """).fetchall()

    costs = [float(r[1] or 0) for r in rows]
    n = len(costs)

    return {
        "per_feature_avg_usd": round(sum(costs) / n, 4) if n else 0.0,
        "n_features": n,
        "min_usd": round(min(costs), 4) if costs else 0.0,
        "max_usd": round(max(costs), 4) if costs else 0.0,
    }


def eta_to_cap(mtd_spent: float, daily_rate: float) -> float | None:
    remaining = MAX_PER_MONTH - mtd_spent
    if daily_rate <= 0 or remaining <= 0:
        return None
    return round(remaining / daily_rate, 1)


# ─── Alerting ──────────────────────────────────────────────────────────────────

def _last_alert_ts(db: sqlite3.Connection) -> datetime | None:
    row = db.execute("""
        SELECT MAX(ts) FROM events WHERE kind = 'cost_alert_sent'
    """).fetchone()
    if row and row[0]:
        try:
            raw = row[0].replace(" ", "T")
            if not raw.endswith("Z"):
                raw += "+00:00"
            return datetime.fromisoformat(raw)
        except ValueError:
            return None
    return None


def _send_webhook(payload_text: str) -> bool:
    if not WEBHOOK_URL:
        return False
    payload = json.dumps({"text": payload_text}).encode("utf-8")
    req = urllib.request.Request(
        WEBHOOK_URL,
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status < 400
    except urllib.error.URLError as exc:
        print(f"[cost_rollup] Webhook POST failed: {exc}", file=sys.stderr)
        return False


def maybe_send_alert(db: sqlite3.Connection, mtd: dict, forecast: dict) -> None:
    """Send alert if burn threshold crossed and 24h de-dup window has elapsed."""
    burn_pct = mtd["burn_rate_pct"]

    active_level: str | None = None
    for threshold, level in ALERT_LEVELS:
        if burn_pct >= threshold:
            active_level = level
            break

    if active_level is None:
        return

    last_ts = _last_alert_ts(db)
    now_utc = datetime.now(timezone.utc)
    if last_ts is not None:
        elapsed_h = (now_utc - last_ts).total_seconds() / 3600
        if elapsed_h < 24:
            print(
                f"[cost_rollup] Alert suppressed (last sent {elapsed_h:.1f}h ago).",
                file=sys.stderr,
            )
            return

    spent = mtd["spent_usd"]
    cap = mtd["cap_usd"]
    proj = forecast["monthly_projection_usd"]
    daily = forecast["daily_rate_usd"]
    eta = eta_to_cap(spent, daily)

    eta_str = f", ETA to cap: {eta:.0f} days" if eta is not None else ""
    msg = (
        f"[{active_level}] Budget alert: ${spent:.2f} / ${cap:.2f} "
        f"({burn_pct:.1f}%) — current rate ${daily:.2f}/day projects "
        f"${proj:.2f} by month-end{eta_str}"
    )
    print(f"[cost_rollup] {msg}", file=sys.stderr)

    devlog.append(
        kind="cost_alert_sent",
        actor="supervisor",
        ref_type="system",
        ref_id=date.today().isoformat(),
        content={
            "level": active_level,
            "burn_pct": round(burn_pct, 2),
            "spent_usd": round(spent, 4),
            "cap_usd": cap,
            "monthly_projection_usd": round(proj, 4),
            "daily_rate_usd": round(daily, 4),
            "eta_days_to_cap": eta,
            "message": msg,
        },
    )

    if active_level == "CRITICAL":
        devlog.append(
            kind="emergency",
            actor="supervisor",
            ref_type="system",
            ref_id=date.today().isoformat(),
            content={
                "type": "cost_over_budget",
                "spent_usd": round(spent, 4),
                "cap_usd": cap,
                "burn_pct": round(burn_pct, 2),
                "message": msg,
            },
        )

    if WEBHOOK_URL:
        if not _send_webhook(msg):
            print(
                "[cost_rollup] Webhook delivery failed; alert recorded in devlog only.",
                file=sys.stderr,
            )
    else:
        print(
            "[cost_rollup] No COST_ALERT_WEBHOOK_URL set; alert logged to devlog only.",
            file=sys.stderr,
        )


# ─── Report writer ─────────────────────────────────────────────────────────────

def write_report(metrics: dict) -> tuple[Path, Path]:
    """
    Write cost-rollup-<date>.json and append a ## Cost rollup block to
    daily-<date>.md. Returns (json_path, md_path).
    """
    REPORTS.mkdir(parents=True, exist_ok=True)
    today = date.today().isoformat()
    json_path = REPORTS / f"cost-rollup-{today}.json"
    daily_md_path = REPORTS / f"daily-{today}.md"

    # Write structured JSON for downstream tooling.
    json_path.write_text(json.dumps(metrics, indent=2, default=str))

    mtd = metrics["month_to_date"]
    fc_monthly = metrics["forecast_monthly"]
    fc_feature = metrics["forecast_per_feature"]
    eta = eta_to_cap(mtd["spent_usd"], fc_monthly["daily_rate_usd"])

    md_parts = [
        "",
        "---",
        "## Cost rollup",
        "",
        "### Month-to-date budget",
        "",
        f"- **Spent**: ${mtd['spent_usd']:.4f}",
        f"- **Cap**:   ${mtd['cap_usd']:.2f}",
        f"- **Remaining**: ${mtd['remaining_usd']:.4f}",
        f"- **Burn**: {mtd['burn_rate_pct']:.1f}%",
        f"- Features this month: {mtd['features']}, calls: {mtd['calls']}",
        "",
        "### Forecast",
        "",
        f"- Monthly projection: ${fc_monthly['monthly_projection_usd']:.2f} "
        f"(at ${fc_monthly['daily_rate_usd']:.2f}/day, "
        f"based on {fc_monthly['days_sampled']} days of data)",
        f"- Per-feature moving avg (last 10): ${fc_feature['per_feature_avg_usd']:.4f} "
        f"({fc_feature['n_features']} features; "
        f"range ${fc_feature['min_usd']:.4f}–${fc_feature['max_usd']:.4f})",
    ]

    if eta is not None:
        md_parts.append(f"- ETA to cap: {eta:.0f} days at current rate")
    else:
        md_parts.append("- ETA to cap: N/A (daily rate = 0 or budget not at risk)")

    md_parts += [
        "",
        "### Top spend per feature (last 30d)",
        "",
        "| Feature | Total $ | Cloud $ | Compute $ | Elec $ | Sec | Calls |",
        "|---|---|---|---|---|---|---|",
    ]
    for v in metrics["per_feature"][:10]:
        md_parts.append(
            f"| `{v['feature_id']}` | ${v['total_usd']:.4f} | "
            f"${v['cloud_usd']:.4f} | ${v['compute_usd']:.4f} | "
            f"${v['elec_usd']:.4f} | {int(v['total_s'])} | {v['n_calls']} |"
        )

    md_parts += [
        "",
        "### Spend per role (last 30d)",
        "",
        "| Role | N | Total $ | Avg $ |",
        "|---|---|---|---|",
    ]
    for r in metrics["per_role"]:
        md_parts.append(
            f"| {r['role'] or '?'} | {r['n']} | "
            f"${r['total_usd']:.4f} | ${r['avg_usd']:.4f} |"
        )

    md_parts += [
        "",
        "### Spend per model (last 30d)",
        "",
        "| Model | Tier | N | Total $ | Avg $ |",
        "|---|---|---|---|---|",
    ]
    for r in metrics["per_model"][:15]:
        md_parts.append(
            f"| `{r['model'] or '?'}` | {r['tier'] or '?'} | {r['n']} | "
            f"${r['total_usd']:.4f} | ${r['avg_usd']:.4f} |"
        )

    md_parts.append("")

    # Append to daily report if it exists, otherwise create it.
    md_block = "\n".join(md_parts)
    if daily_md_path.exists():
        with daily_md_path.open("a") as fh:
            fh.write(md_block)
    else:
        daily_md_path.write_text(md_block)

    return json_path, daily_md_path


# ─── Entry point ───────────────────────────────────────────────────────────────

def main():
    if not DEVLOG.exists():
        print(f"DEVLOG not found: {DEVLOG} — run from project root", file=sys.stderr)
        sys.exit(1)

    with sqlite3.connect(DEVLOG) as db:
        metrics = {
            "per_feature": cost_per_feature(db),
            "per_role": cost_per_role(db),
            "per_model": cost_per_model(db),
            "month_to_date": month_to_date(db),
            "forecast_monthly": forecast_monthly(db),
            "forecast_per_feature": forecast_per_feature(db),
        }

        maybe_send_alert(db, metrics["month_to_date"], metrics["forecast_monthly"])

    json_path, _ = write_report(metrics)
    print(f"Cost rollup: {json_path}")

    devlog.append(
        kind="cost_summary",
        actor="supervisor",
        ref_type="system",
        ref_id=date.today().isoformat(),
        content={
            "report_path": str(json_path),
            "month_to_date_usd": metrics["month_to_date"]["spent_usd"],
            "burn_rate_pct": metrics["month_to_date"]["burn_rate_pct"],
            "monthly_projection_usd": metrics["forecast_monthly"]["monthly_projection_usd"],
            "per_feature_avg_usd": metrics["forecast_per_feature"]["per_feature_avg_usd"],
        },
    )


if __name__ == "__main__":
    main()
