# TODO

Actionable checklist only — no discussion. See [PLAN.md](PLAN.md) for context
and [docs/decision-log.md](docs/decision-log.md) for the why.

## Now (post-foundation polish)

- [ ] Wire Researcher real Playwright scraping (dribbble + v0 + awwwards + shadcn) — replace LLM-only URL suggest. ~3 hours.
- [ ] Wire Tier-1 axe-core + Lighthouse calls into `eval_hook.run_tier1` (currently accepts signals but Playwright axe injection: TODO).
- [ ] Run `regression_check.py snapshot` once after 30+ model_runs land to establish baseline.
- [ ] First real cron install: `crontab -e` + add `daily.sh` 02:00 + `weekly.sh` Mon 09:00.

## Next (stubs → real)

- [ ] Adjudicator 3-way Opus vote — currently `pipeline.py:adjudicate()` logs a `manual_review` decision; implement parallel call to adjudicator + adjudicator-paid + architect, majority verdict.
- [ ] `auto_promote.py` real config mutation — port `lib/config_mutator.py` from agent-mv (344 LOC) so canary promotions actually swap `infra/litellm.yaml` weights instead of just writing champion snapshots.
- [ ] Tier-2 Reviewer panel ensemble — port `lib/eval_tier2.py` from agent-mv (713 LOC) for 4-model panel vote on a11y / perf / brand / code_quality / ux_taste.
- [ ] `lib/outcomes.py` richer outcome client — port from agent-mv (350 LOC) for Lighthouse CI + axe-core programmatic API instead of file-scan fallback.

## Later (nice-to-have)

- [ ] `lib/checkpoint.py` failure-resume — port from agent-mv if any UI/UX feature spend exceeds $1; current pipeline is fast enough to re-run on failure.
- [ ] `supervisor/calibrate_{hook,panel}.py` — eval weight calibration from outcome feedback; only useful once Tier-3 outcome data is flowing.
- [ ] `mcp/web-chat-router/` MCP server scaffold — Adjudicator vote via free web chat (3 adapter: Perplexity + LMArena + HuggingChat).
- [ ] `docs/runbook.md` / `docs/cost-tuning.md` / `docs/eval-tuning.md` — port operational docs from agent-mv (15K+ LOC each).
- [ ] Windows support — `INSTALL-WIN.md`, `run.ps1`, `daily.ps1`, `weekly.ps1`, `infra/setup.ps1`.
- [ ] `infra/ollama-setup.sh` richer setup — agent-mv setup.sh handles Python venv + deps + GPU detection; current uiux script only pulls Ollama models.
