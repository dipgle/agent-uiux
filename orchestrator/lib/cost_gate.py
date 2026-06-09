"""
Cost gate — hard budget cap per feature + cascade fallback.

Used inline by pipeline.py / litellm_client before each model call:

    model = cost_gate.gate(feature_id, intended="executor", est_cost=0.05)
    # ^ may return a downgraded model name if budget tight

Configurable via env:
    MAX_COST_PER_FEATURE_USD   (default 5.00)
    MAX_COST_PER_DAY_USD       (default 50.00)
    MAX_COST_PER_MONTH_USD     (default 500.00)

Cascade philosophy:
    Local Tier B (Ollama)
      → Tier A- legit free (Groq/Cerebras/Codestral/OpenRouter free)
      → Tier A paid (Sonnet/Haiku/Gemini Pro)
      → Tier S paid (Opus/GPT-5/Gemini-3-Pro — Adjudicator/Architect only)

Ported from agent-mv (video) project. UI/UX strips visual/audio cascade
(no flux/wan/runway/elevenlabs/suno); keeps text-LLM cascade + web chat
routing + Codex pool discipline.
"""

from __future__ import annotations
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import devlog

DEVLOG_PATH = Path("logs/devlog.sqlite")

MAX_PER_FEATURE = float(os.environ.get("MAX_COST_PER_FEATURE_USD", "5.00"))
MAX_PER_DAY = float(os.environ.get("MAX_COST_PER_DAY_USD", "50.00"))
MAX_PER_MONTH = float(os.environ.get("MAX_COST_PER_MONTH_USD", "500.00"))


# ─── Cascade chains ──────────────────────────────────────────────────────────
COST_CASCADE: dict[str, str | None] = {
    # ── Adjudicator / Architect (Tier S) — Codex pool first then paid Opus ───
    "adjudicator":                 "adjudicator-paid",
    "adjudicator-paid":            "reviewer-paid",
    "architect":                   "adjudicator-paid",

    # ── Reviewer chain ───────────────────────────────────────────────────
    "reviewer-paid":               "reviewer-fallback",
    "reviewer-fallback":           "reviewer",
    "reviewer":                    None,  # local DeepSeek-R1 — cannot downgrade

    # ── Executor chain — prefer free fast first ──────────────────────────
    "executor-paid":               "executor-fallback-fast",   # Sonnet → Groq
    "executor-fallback-fast":      "code-fallback",            # Groq → Codestral free
    "code-fallback":               "executor",                  # Codestral → local Qwen
    "executor":                    None,                        # local — no downgrade

    # ── Planner chain ────────────────────────────────────────────────────
    "planner-hard":                "planner-fallback-longctx", # Opus → Gemini Flash free
    "planner-fallback-longctx":    "planner",                   # Gemini → local Qwen32
    "planner":                     None,

    # ── Researcher chain ─────────────────────────────────────────────────
    "researcher-bulk":             "researcher-text",
    "researcher-vision":           "researcher-text",
    "researcher-text":             None,
}


class BudgetExceeded(Exception):
    """Raised when no cheaper fallback exists and budget is blown."""
    pass


# ─── Web Chat Router (Tier W) ────────────────────────────────────────────────
# web_chat/* calls are cost=0 (free anon web UI). Soft quota tracked in
# eval/web_chat_quota.json — also enforced client-side in MCP server
# (mcp/web-chat-router — not yet scaffolded for uiux).
WEB_CHAT_QUOTA_PER_HOUR = int(os.environ.get("WCR_QUOTA_PER_HOUR", "10"))
WEB_CHAT_QUOTA_FILE = Path("eval/web_chat_quota.json")


def _load_web_chat_quota() -> dict:
    if not WEB_CHAT_QUOTA_FILE.exists():
        return {}
    try:
        return json.loads(WEB_CHAT_QUOTA_FILE.read_text())
    except Exception:
        return {}


def _hour_window() -> str:
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    return now.isoformat()


def is_web_chat(model: str) -> bool:
    return model.startswith("web_chat/")


def check_web_chat_quota(provider: str) -> bool:
    state = _load_web_chat_quota()
    entry = state.get(provider)
    if not entry or entry.get("windowStart") != _hour_window():
        return True
    return int(entry.get("count", 0)) < WEB_CHAT_QUOTA_PER_HOUR


# ─── Budget bookkeeping ──────────────────────────────────────────────────────
def _spent_per_feature(feature_id: str) -> float:
    with sqlite3.connect(DEVLOG_PATH) as db:
        row = db.execute(
            """SELECT COALESCE(SUM(CAST(json_extract(content,'$.cost.total_usd') AS REAL)), 0)
               FROM events
               WHERE kind='model_run' AND ref_id=?""",
            (feature_id,)
        ).fetchone()
    return float(row[0] or 0)


def _spent_today() -> float:
    with sqlite3.connect(DEVLOG_PATH) as db:
        row = db.execute(
            """SELECT COALESCE(SUM(CAST(json_extract(content,'$.cost.total_usd') AS REAL)), 0)
               FROM events
               WHERE kind='model_run' AND DATE(ts)=DATE('now')"""
        ).fetchone()
    return float(row[0] or 0)


def _spent_this_month() -> float:
    with sqlite3.connect(DEVLOG_PATH) as db:
        row = db.execute(
            """SELECT COALESCE(SUM(CAST(json_extract(content,'$.cost.total_usd') AS REAL)), 0)
               FROM events
               WHERE kind='model_run' AND strftime('%Y-%m', ts)=strftime('%Y-%m','now')"""
        ).fetchone()
    return float(row[0] or 0)


def gate(
    feature_id: str,
    intended: str,
    est_cost: float = 0.0,
    *,
    allow_local_only: bool = False,
) -> str:
    """Return the model name to actually use (possibly downgraded).

    Args:
        feature_id:        current feature being rendered
        intended:          logical model name from litellm.yaml
        est_cost:          rough estimate $; 0 means "we don't know"
        allow_local_only:  force Tier B (skip cloud) — offline mode

    Raises:
        BudgetExceeded when no cheaper fallback exists.
    """
    if is_web_chat(intended):
        return intended

    if allow_local_only:
        m = intended
        while m and not _is_local(m):
            m = COST_CASCADE.get(m)
        if m is None:
            raise BudgetExceeded(f"{intended}: no local fallback exists")
        return m

    spent_feature = _spent_per_feature(feature_id)
    spent_day = _spent_today()
    spent_month = _spent_this_month()

    headroom = min(
        MAX_PER_FEATURE - spent_feature,
        MAX_PER_DAY - spent_day,
        MAX_PER_MONTH - spent_month,
    )

    if est_cost <= headroom:
        return intended

    current = intended
    while current and est_cost > headroom:
        cheaper = COST_CASCADE.get(current)
        if cheaper is None:
            devlog.log_decision(
                "cost_gate", feature_id,
                decision=f"reject_{intended}",
                rationale=f"est ${est_cost:.4f} > headroom ${headroom:.4f}; "
                          f"no fallback from {current}",
            )
            raise BudgetExceeded(
                f"{feature_id}: cannot afford {intended} "
                f"(est ${est_cost:.4f} > headroom ${headroom:.4f}), no cheaper alternative"
            )
        current = cheaper
        est_cost = est_cost * 0.3  # conservative cascade estimate

    devlog.log_decision(
        "cost_gate", feature_id,
        decision=f"downgrade_{intended}_to_{current}",
        rationale=f"feature_spent=${spent_feature:.4f}, day=${spent_day:.4f}, "
                  f"month=${spent_month:.4f}, headroom=${headroom:.4f}",
    )
    return current


def _is_local(model: str) -> bool:
    """Return True if the model runs fully locally with no cloud API cost."""
    return model in {
        "executor", "reviewer", "planner",
        "researcher-text", "researcher-vision",
    }


# ─── Codex pool discipline ────────────────────────────────────────────────────
# Roles allowed to use OpenAI Codex pool (rotated free trial accounts).
# High-volume Executor/Reviewer must NOT touch this pool — would burn it fast.
CODEX_POOL_ALLOWED_ROLES = {"adjudicator", "architect"}


def is_codex_role(model: str) -> bool:
    return model in ("adjudicator", "architect")


def assert_codex_quota_role(role: str) -> None:
    if role not in CODEX_POOL_ALLOWED_ROLES:
        raise BudgetExceeded(
            f"role={role} is not allowed on the Codex pool. "
            f"Allowed: {CODEX_POOL_ALLOWED_ROLES}. "
            f"Use 'executor-fallback-fast' or 'code-fallback' for high-volume."
        )


def remaining_budget(feature_id: str) -> dict:
    """Inspect current spend vs caps. Useful for dashboard."""
    sf = _spent_per_feature(feature_id)
    sd = _spent_today()
    sm = _spent_this_month()
    return {
        "feature_spent_usd": round(sf, 4),
        "feature_remaining_usd": round(MAX_PER_FEATURE - sf, 4),
        "day_spent_usd": round(sd, 4),
        "day_remaining_usd": round(MAX_PER_DAY - sd, 4),
        "month_spent_usd": round(sm, 4),
        "month_remaining_usd": round(MAX_PER_MONTH - sm, 4),
    }


if __name__ == "__main__":
    print(json.dumps(remaining_budget("SMOKE-001"), indent=2))
