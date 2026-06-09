#!/usr/bin/env python3
"""
Ported from agent-mv (video) project — adapted for UI/UX pipeline.

Supervisor Job B — External scan (weekly cron). Scans HuggingFace trending
(text/code models), arxiv (cs.SE/cs.PL/cs.HC), LiteLLM pricing diffs,
OpenRouter free-tier changes, and shadcn-ui release notes.

Sources scanned:
  1. HuggingFace trending (text-generation, text2text-generation, token-classification)
  2. arxiv recent (cs.SE / cs.PL / cs.HC) filtered by UI/UX-relevant keywords
  3. LiteLLM pricing changes (model_prices.json diff vs cached)
  4. OpenRouter free-tier changes
  5. shadcn-ui release notes (GitHub releases API)
  6. GitHub trending UI/UX / component-library repos

Every consulted URL is logged via devlog.log_source() per Question Discipline
rule. Findings are written to eval/benchmarks/external_sources_<YYYY-MM-DD>.json
and as events kind='external_finding'.

Environment:
  HF_TOKEN  — optional HuggingFace API token; falls back to anonymous (lower ratelimit)
  GH_TOKEN  — optional GitHub personal access token; greatly increases ratelimit
"""

from __future__ import annotations
import json
import os
import re
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib import devlog  # noqa: E402

BENCHMARKS = Path("eval/benchmarks")
REPORTS = Path("eval/reports")

MAX_RETRIES = 2
RETRY_DELAYS = [2, 8]


def _hf_headers() -> dict[str, str]:
    token = os.environ.get("HF_TOKEN", "")
    if token:
        return {"Authorization": f"Bearer {token}"}
    return {}


def _gh_headers() -> dict[str, str]:
    token = os.environ.get("GH_TOKEN", "")
    headers: dict[str, str] = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


# ─── 1. HuggingFace trending ──────────────────────────────────────────────────

def scan_hf_trending(categories: list[str]) -> list[dict]:
    """Use HuggingFace API to list trending models per UI/UX-relevant category."""
    findings = []
    for cat in categories:
        url = (
            f"https://huggingface.co/api/models?"
            f"{urlencode({'pipeline_tag': cat, 'sort': 'trendingScore', 'limit': 10})}"
        )
        try:
            r = requests.get(url, headers=_hf_headers(), timeout=20)
            r.raise_for_status()
            items = r.json()
        except Exception as e:
            devlog.append("scan_error", "supervisor", "system", "hf",
                          {"category": cat, "error": str(e)})
            continue

        for it in items:
            model_id = it.get("modelId") or it.get("id")
            if not model_id:
                continue
            findings.append({
                "source": "huggingface",
                "category": cat,
                "model_id": model_id,
                "downloads_24h": it.get("downloads", 0),
                "likes": it.get("likes", 0),
                "url": f"https://huggingface.co/{model_id}",
            })
        devlog.log_source(
            "supervisor",
            url=url,
            takeaway=f"HF trending {cat}: top {len(items)} models",
        )
        time.sleep(1)
    return findings


# ─── 2. arxiv recent papers ───────────────────────────────────────────────────

def scan_arxiv(days: int = 7) -> list[dict]:
    """Pull recent arxiv papers in cs.SE / cs.PL / cs.HC with UI/UX keywords."""
    keywords = [
        "component", "accessibility", "design system",
        "ui generation", "frontend", "code generation",
        "efficient", "low-latency",
    ]
    # Include cs.HC (Human-Computer Interaction) alongside cs.SE and cs.PL.
    categories = ["cs.HC", "cs.SE", "cs.PL"]
    findings = []
    for cat in categories:
        for kw in keywords:
            encoded_kw = kw.replace(" ", "+")
            url = (
                f"http://export.arxiv.org/api/query?"
                f"search_query=cat:{cat}+AND+abs:{encoded_kw}&start=0&max_results=5"
                f"&sortBy=submittedDate&sortOrder=descending"
            )
            try:
                r = requests.get(url, timeout=20)
                r.raise_for_status()
            except Exception as e:
                devlog.append("scan_error", "supervisor", "system", "arxiv",
                              {"category": cat, "keyword": kw, "error": str(e)})
                time.sleep(2)
                continue

            entries = re.findall(r"<entry>(.*?)</entry>", r.text, re.DOTALL)
            for e in entries[:3]:
                title = re.search(r"<title>(.*?)</title>", e, re.DOTALL)
                id_ = re.search(r"<id>(.*?)</id>", e, re.DOTALL)
                summary = re.search(r"<summary>(.*?)</summary>", e, re.DOTALL)
                if title and id_:
                    findings.append({
                        "source": "arxiv",
                        "category": cat,
                        "keyword": kw,
                        "title": title.group(1).strip(),
                        "url": id_.group(1).strip(),
                        "summary": (
                            (summary.group(1).strip()[:300] + "...")
                            if summary else ""
                        ),
                    })
            devlog.log_source(
                "supervisor",
                url=url,
                takeaway=f"arxiv {cat} kw='{kw}': {len(entries)} recent",
            )
            time.sleep(2)  # arxiv ratelimit
    return findings


# ─── 3. LiteLLM pricing changes ───────────────────────────────────────────────

PRICING_URL = (
    "https://raw.githubusercontent.com/BerriAI/litellm/main/"
    "model_prices_and_context_window.json"
)


def scan_pricing() -> list[dict]:
    """Pull canonical model price list, diff vs cached snapshot."""
    cache_path = BENCHMARKS / "litellm_prices_cached.json"
    try:
        r = requests.get(PRICING_URL, timeout=30)
        r.raise_for_status()
        current = r.json()
    except Exception as e:
        devlog.append("scan_error", "supervisor", "system", "pricing",
                      {"error": str(e)})
        return []

    devlog.log_source(
        "supervisor",
        url=PRICING_URL,
        takeaway=f"LiteLLM prices: {len(current)} entries",
    )

    findings = []
    if cache_path.exists():
        cached = json.loads(cache_path.read_text())
        for model, info in current.items():
            old = cached.get(model)
            new_in = info.get("input_cost_per_token")
            new_out = info.get("output_cost_per_token")
            if old is None:
                findings.append({
                    "source": "litellm-prices",
                    "model": model,
                    "change": "added",
                    "input_cost_per_token": new_in,
                    "output_cost_per_token": new_out,
                })
                continue
            old_in = old.get("input_cost_per_token")
            old_out = old.get("output_cost_per_token")
            if new_in != old_in or new_out != old_out:
                findings.append({
                    "source": "litellm-prices",
                    "model": model,
                    "change": "modified",
                    "old_input": old_in, "new_input": new_in,
                    "old_output": old_out, "new_output": new_out,
                })

    BENCHMARKS.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(current, indent=2))
    return findings


# ─── 4. OpenRouter free-tier changes ─────────────────────────────────────────

OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"


def scan_openrouter_free() -> list[dict]:
    """Diff OpenRouter free-tier model list vs cached snapshot."""
    cache_path = BENCHMARKS / "openrouter_free_cached.json"
    try:
        r = requests.get(OPENROUTER_MODELS_URL, timeout=20)
        r.raise_for_status()
        data = r.json()
        models = data.get("data", [])
    except Exception as e:
        devlog.append("scan_error", "supervisor", "system", "openrouter",
                      {"error": str(e)})
        return []

    devlog.log_source(
        "supervisor",
        url=OPENROUTER_MODELS_URL,
        takeaway=f"OpenRouter models: {len(models)} total",
    )

    # Free models have pricing of 0 for both prompt and completion.
    free_now: dict[str, dict] = {}
    for m in models:
        pricing = m.get("pricing", {})
        if str(pricing.get("prompt", "1")) == "0" and str(pricing.get("completion", "1")) == "0":
            free_now[m["id"]] = {
                "id": m["id"],
                "name": m.get("name", m["id"]),
                "context_length": m.get("context_length", 0),
            }

    findings = []
    if cache_path.exists():
        cached_ids = set(json.loads(cache_path.read_text()).get("ids", []))
        new_ids = set(free_now) - cached_ids
        removed_ids = cached_ids - set(free_now)
        for mid in new_ids:
            findings.append({
                "source": "openrouter-free",
                "change": "added_free",
                **free_now[mid],
            })
        for mid in removed_ids:
            findings.append({
                "source": "openrouter-free",
                "change": "removed_free",
                "id": mid,
            })

    BENCHMARKS.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps({"ids": list(free_now)}, indent=2))
    return findings


# ─── 5. shadcn-ui release notes ───────────────────────────────────────────────

SHADCN_RELEASES_URL = "https://api.github.com/repos/shadcn-ui/ui/releases"


def scan_shadcn_releases() -> list[dict]:
    """Fetch recent shadcn-ui GitHub releases (past 14 days)."""
    cutoff = date.today() - timedelta(days=14)
    findings = []
    url = f"{SHADCN_RELEASES_URL}?per_page=10"
    for attempt in range(MAX_RETRIES + 1):
        try:
            r = requests.get(url, headers=_gh_headers(), timeout=20)
            if r.status_code in (429, 503):
                if attempt < MAX_RETRIES:
                    time.sleep(RETRY_DELAYS[attempt])
                    continue
                raise Exception(f"Rate limited after {MAX_RETRIES} retries")
            r.raise_for_status()
            releases = r.json()
            break
        except Exception as e:
            if attempt == MAX_RETRIES:
                devlog.append("scan_error", "supervisor", "system", "shadcn",
                              {"error": str(e)})
                return findings
            time.sleep(RETRY_DELAYS[attempt])

    for rel in releases:
        published = rel.get("published_at", "")[:10]
        if published and date.fromisoformat(published) < cutoff:
            continue
        findings.append({
            "source": "shadcn-ui",
            "tag": rel.get("tag_name", ""),
            "name": rel.get("name", ""),
            "published_at": published,
            "url": rel.get("html_url", ""),
            "body_excerpt": (rel.get("body") or "")[:300],
        })

    devlog.log_source(
        "supervisor",
        url=url,
        takeaway=f"shadcn-ui releases: {len(findings)} recent (14d)",
    )
    return findings


# ─── 6. GitHub trending UI/UX ────────────────────────────────────────────────

def scan_github_trending_uiux() -> list[dict]:
    """Query GitHub API for trending UI/UX and component library repos."""
    findings = []
    topics = [
        "design-system", "component-library", "ui-components",
        "tailwindcss", "accessibility", "headless-ui",
    ]
    week_ago = (date.today() - timedelta(days=7)).isoformat()

    for topic in topics:
        query = f"topic:{topic} pushed:>{week_ago}"
        params = {"q": query, "sort": "stars", "order": "desc", "per_page": 10}
        url = f"https://api.github.com/search/repositories?{urlencode(params)}"

        for attempt in range(MAX_RETRIES + 1):
            try:
                r = requests.get(url, headers=_gh_headers(), timeout=20)
                if r.status_code in (429, 503):
                    if attempt < MAX_RETRIES:
                        time.sleep(RETRY_DELAYS[attempt])
                        continue
                    raise Exception(f"Rate limited after {MAX_RETRIES} retries")
                r.raise_for_status()
                items = r.json().get("items", [])
                for item in items:
                    findings.append({
                        "source": "github",
                        "repo": item.get("full_name", ""),
                        "stars_total": item.get("stargazers_count", 0),
                        "description": (item.get("description") or "")[:200],
                        "topics": item.get("topics", []),
                        "url": item.get("html_url", ""),
                    })
                devlog.log_source(
                    "supervisor",
                    url=url,
                    takeaway=f"GitHub topic={topic}: {len(items)} repos",
                )
                break
            except Exception as e:
                if attempt == MAX_RETRIES:
                    devlog.append("scan_error", "supervisor", "system", "github",
                                  {"topic": topic, "error": str(e)})
                    break
                time.sleep(RETRY_DELAYS[attempt])

        time.sleep(1)

    return findings


# ─── Aggregator ───────────────────────────────────────────────────────────────

def main() -> None:
    BENCHMARKS.mkdir(parents=True, exist_ok=True)
    REPORTS.mkdir(parents=True, exist_ok=True)
    today = date.today().isoformat()

    all_findings: dict[str, list[dict]] = {
        "hf_trending": scan_hf_trending([
            "text-generation",
            "text2text-generation",
            "token-classification",
        ]),
        "arxiv": scan_arxiv(),
        "pricing_changes": scan_pricing(),
        "openrouter_free_changes": scan_openrouter_free(),
        "shadcn_releases": scan_shadcn_releases(),
        "github_trending_uiux": scan_github_trending_uiux(),
    }

    out_path = BENCHMARKS / f"external_sources_{today}.json"
    out_path.write_text(json.dumps(all_findings, indent=2, ensure_ascii=False))

    report_path = REPORTS / f"scan_{today}.md"
    parts = [f"# External scan — {today}", ""]
    for section, items in all_findings.items():
        parts.append(f"## {section}  (n={len(items)})\n")
        for it in items[:10]:
            parts.append(f"- {json.dumps(it, ensure_ascii=False)[:300]}")
        parts.append("")
    report_path.write_text("\n".join(parts))

    # Emit individual external_finding events for downstream consumers.
    for section, items in all_findings.items():
        for it in items:
            devlog.append(
                kind="external_finding",
                actor="supervisor",
                ref_type="system",
                ref_id=today,
                content={"section": section, **it},
            )

    devlog.append(
        kind="scan_summary",
        actor="supervisor",
        ref_type="system",
        ref_id=today,
        content={
            "report_path": str(report_path),
            "data_path": str(out_path),
            "hf_n": len(all_findings["hf_trending"]),
            "arxiv_n": len(all_findings["arxiv"]),
            "pricing_changes_n": len(all_findings["pricing_changes"]),
            "openrouter_n": len(all_findings["openrouter_free_changes"]),
            "shadcn_n": len(all_findings["shadcn_releases"]),
            "github_n": len(all_findings["github_trending_uiux"]),
        },
    )

    print(f"Scan report:      {report_path}")
    print(f"Scan data:        {out_path}")
    print(f"  HF trending:    {len(all_findings['hf_trending'])}")
    print(f"  arxiv:          {len(all_findings['arxiv'])}")
    print(f"  pricing chg:    {len(all_findings['pricing_changes'])}")
    print(f"  openrouter chg: {len(all_findings['openrouter_free_changes'])}")
    print(f"  shadcn:         {len(all_findings['shadcn_releases'])}")
    print(f"  github:         {len(all_findings['github_trending_uiux'])}")


if __name__ == "__main__":
    main()
