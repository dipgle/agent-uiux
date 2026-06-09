-- Ported from agent-mv (video) project — adapted for UI/UX pipeline.
-- Extend logs/devlog.sqlite with UI/UX pipeline eval VIEWs.
-- Run: sqlite3 logs/devlog.sqlite < eval/schema.sql
-- Idempotent — CREATE TABLE IF NOT EXISTS + DROP VIEW IF EXISTS before recreate.

-- ─── Core tables (PRESERVE — have live data) ────────────────────────────────

-- The events shape MUST match orchestrator/lib/devlog.py:append() — it writes
-- columns (ts, kind, actor, ref_type, ref_id, content). session_id is optional.
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER REFERENCES sessions(id),
    ts          TEXT    NOT NULL,
    kind        TEXT    NOT NULL,
    actor       TEXT,
    ref_type    TEXT,
    ref_id      TEXT,
    content     TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id);
CREATE INDEX IF NOT EXISTS idx_events_ref     ON events(ref_type, ref_id);
CREATE INDEX IF NOT EXISTS idx_events_kind    ON events(kind);

CREATE TABLE IF NOT EXISTS sessions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    ended_at   TEXT,
    summary    TEXT
);

CREATE TABLE IF NOT EXISTS use_cases (
    id            TEXT PRIMARY KEY,
    title         TEXT NOT NULL,
    actor         TEXT,
    preconditions TEXT,
    main_flow     TEXT,
    alt_flow      TEXT,
    status        TEXT NOT NULL DEFAULT 'draft',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS test_cases (
    id          TEXT PRIMARY KEY,
    use_case_id TEXT REFERENCES use_cases(id),
    title       TEXT NOT NULL,
    steps       TEXT,
    expected    TEXT,
    status      TEXT NOT NULL DEFAULT 'pending',
    last_run_at TEXT,
    last_result TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_test_cases_uc ON test_cases(use_case_id);

CREATE TABLE IF NOT EXISTS test_runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    test_case_id TEXT NOT NULL REFERENCES test_cases(id),
    session_id   INTEGER REFERENCES sessions(id),
    ts           TEXT NOT NULL,
    result       TEXT NOT NULL,
    notes        TEXT
);
CREATE INDEX IF NOT EXISTS idx_test_runs_tc ON test_runs(test_case_id);

-- ─── Views: drop before recreate so schema changes take effect ───────────────

DROP VIEW IF EXISTS model_runs;
DROP VIEW IF EXISTS model_scores_daily;
DROP VIEW IF EXISTS swap_candidates;
DROP VIEW IF EXISTS feature_quality;
DROP VIEW IF EXISTS proposals;
DROP VIEW IF EXISTS proposals_pending;
DROP VIEW IF EXISTS proposal_decisions;
DROP VIEW IF EXISTS canary_trials;
DROP VIEW IF EXISTS outcomes;
DROP VIEW IF EXISTS eval_tier1;
DROP VIEW IF EXISTS eval_tier2;
DROP VIEW IF EXISTS eval_tier3;
DROP VIEW IF EXISTS cost_per_feature;
DROP VIEW IF EXISTS cost_per_role_daily;
DROP VIEW IF EXISTS breaker_events;
DROP VIEW IF EXISTS champions;
DROP VIEW IF EXISTS recent_failures;
DROP VIEW IF EXISTS stale_use_cases;

-- ─── model_runs — core view for every model call ────────────────────────────
-- Extends original with granular cost breakdown (cloud / compute / electricity).
-- kind='model_run' events must include content.cost.* for the cost fields.
CREATE VIEW model_runs AS
SELECT
    id,
    ts,
    actor                                                   AS role,
    ref_id                                                  AS feature_id,
    json_extract(content, '$.model')                        AS model,
    json_extract(content, '$.tier')                         AS tier,
    json_extract(content, '$.channel')                      AS channel,
    CAST(json_extract(content, '$.latency_ms') AS INTEGER)  AS latency_ms,
    -- cost_usd: flat field (legacy) OR cost.total_usd (structured)
    COALESCE(
        CAST(json_extract(content, '$.cost.total_usd')   AS REAL),
        CAST(json_extract(content, '$.cost_usd')         AS REAL)
    )                                                       AS cost_usd,
    CAST(json_extract(content, '$.cost.cloud_usd')       AS REAL) AS cost_cloud_usd,
    CAST(json_extract(content, '$.cost.compute_usd')     AS REAL) AS cost_compute_usd,
    CAST(json_extract(content, '$.cost.electricity_usd') AS REAL) AS cost_electricity_usd,
    CAST(json_extract(content, '$.accepted') AS INTEGER)    AS accepted,
    CAST(json_extract(content, '$.metrics.iter') AS INTEGER) AS iter,
    json_extract(content, '$.prompt_hash')                  AS prompt_hash,
    json_extract(content, '$.output_hash')                  AS output_hash,
    json_extract(content, '$.metrics')                      AS metrics_json
FROM events
WHERE kind = 'model_run';

-- ─── model_scores_daily — per-(role, model, day) scorecard ──────────────────
-- Includes cost breakdown + p50/p95 latency percentiles.
-- Note: SQLite lacks PERCENTILE_CONT; p50/p95 are approximated via AVG/MAX
-- since the full dataset is small. Replace with a percentile UDF if needed.
CREATE VIEW model_scores_daily AS
SELECT
    role,
    model,
    tier,
    DATE(ts)                    AS day,
    COUNT(*)                    AS sample_n,
    AVG(CAST(accepted AS REAL)) AS pass_rate,
    AVG(latency_ms)             AS avg_latency_ms,
    -- p50 approximated as the median bucket (AVG for small N is acceptable)
    AVG(latency_ms)             AS p50_latency_ms,
    MAX(latency_ms)             AS p95_latency_ms,  -- upper bound; true p95 needs UDF
    SUM(cost_usd)               AS total_cost_usd,
    SUM(cost_cloud_usd)         AS total_cloud_usd,
    SUM(cost_compute_usd)       AS total_compute_usd,
    SUM(cost_electricity_usd)   AS total_electricity_usd,
    AVG(CAST(iter AS REAL))     AS avg_iters
FROM model_runs
GROUP BY role, model, tier, DATE(ts);

-- ─── swap_candidates — proposed/canary/promoted/rejected ────────────────────
-- kind='swap_candidate' events emitted by the supervisor.
CREATE VIEW swap_candidates AS
SELECT
    id,
    ts,
    json_extract(content, '$.role')           AS role,
    json_extract(content, '$.incumbent')      AS incumbent,
    json_extract(content, '$.challenger')     AS challenger,
    json_extract(content, '$.primary_metric') AS primary_metric,
    CAST(json_extract(content, '$.delta_pct') AS REAL)   AS delta_pct,
    CAST(json_extract(content, '$.sample_n')  AS INTEGER) AS sample_n,
    json_extract(content, '$.status')         AS status,
    json_extract(content, '$.reason')         AS reason
FROM events
WHERE kind = 'swap_candidate';

-- ─── proposals — supervisor swap proposals ──────────────────────────────────
CREATE VIEW proposals AS
SELECT
    id,
    ts,
    json_extract(content, '$.id')            AS proposal_id,
    json_extract(content, '$.category')      AS category,
    json_extract(content, '$.priority')      AS priority,
    json_extract(content, '$.title')         AS title,
    json_extract(content, '$.risk')          AS risk,
    json_extract(content, '$.auto_promotable') AS auto_promotable,
    CAST(json_extract(content, '$.impact.cost_per_feature_delta_usd') AS REAL)
                                             AS cost_delta_usd,
    CAST(json_extract(content, '$.impact.latency_delta_pct')  AS REAL) AS latency_delta_pct,
    CAST(json_extract(content, '$.impact.build_pass_delta_pct') AS REAL) AS build_pass_delta_pct
FROM events
WHERE kind = 'proposal';

-- Proposals that have not yet received a proposal_decision event.
CREATE VIEW proposals_pending AS
SELECT p.* FROM proposals p
WHERE NOT EXISTS (
    SELECT 1 FROM events d
    WHERE d.kind = 'proposal_decision'
      AND d.ref_id = p.proposal_id
);

-- Decisions log: who decided, when, what.
CREATE VIEW proposal_decisions AS
SELECT
    ref_id                                       AS proposal_id,
    actor                                        AS decided_by,
    ts                                           AS decided_at,
    json_extract(content, '$.decision')          AS decision,
    json_extract(content, '$.reason')            AS reason
FROM events
WHERE kind = 'proposal_decision';

-- ─── canary_trials — in-flight and completed canary runs ────────────────────
CREATE VIEW canary_trials AS
SELECT
    ref_id                                            AS proposal_id,
    ts,
    CAST(json_extract(content, '$.traffic_pct') AS INTEGER) AS traffic_pct,
    CAST(json_extract(content, '$.days')        AS INTEGER) AS days,
    json_extract(content, '$.verdict')                AS verdict,
    json_extract(content, '$.metrics')                AS metrics_json
FROM events
WHERE kind = 'canary';

-- ─── outcomes — Lighthouse + axe ground truth per feature ───────────────────
-- Logged after a feature is deployed/published by the outcome-fetch worker.
-- UI/UX metrics: lighthouse_score, axe_violations, build_pass, bundle_kb.
CREATE VIEW outcomes AS
SELECT
    ref_id                                                       AS feature_id,
    actor                                                        AS checked_by,
    ts                                                           AS fetched_at,
    CAST(json_extract(content, '$.lighthouse_score')  AS REAL)   AS lighthouse_score,
    CAST(json_extract(content, '$.lighthouse_perf')   AS REAL)   AS lighthouse_perf,
    CAST(json_extract(content, '$.lighthouse_a11y')   AS REAL)   AS lighthouse_a11y,
    CAST(json_extract(content, '$.axe_violations')    AS INTEGER) AS axe_violations,
    CAST(json_extract(content, '$.build_pass')        AS INTEGER) AS build_pass,
    CAST(json_extract(content, '$.ts_errors')         AS INTEGER) AS ts_errors,
    CAST(json_extract(content, '$.bundle_kb')         AS REAL)    AS bundle_kb,
    json_extract(content, '$.notes')                             AS notes
FROM events
WHERE kind = 'outcome';

-- ─── eval_tier1/2/3 — structured eval results per tier ──────────────────────
-- Each kind stores dimension-level scores emitted by evaluator agents.
CREATE VIEW eval_tier1 AS
SELECT
    actor                                        AS evaluator,
    ref_id                                       AS feature_id,
    ts,
    json_extract(content, '$.dimension')         AS dimension,
    CAST(json_extract(content, '$.score') AS REAL)   AS score,
    CAST(json_extract(content, '$.pass')  AS INTEGER) AS pass,
    json_extract(content, '$.notes')             AS notes
FROM events
WHERE kind = 'eval_tier1';

CREATE VIEW eval_tier2 AS
SELECT
    actor                                        AS evaluator,
    ref_id                                       AS feature_id,
    ts,
    json_extract(content, '$.dimension')         AS dimension,
    CAST(json_extract(content, '$.score') AS REAL)   AS score,
    CAST(json_extract(content, '$.pass')  AS INTEGER) AS pass,
    json_extract(content, '$.notes')             AS notes
FROM events
WHERE kind = 'eval_tier2';

CREATE VIEW eval_tier3 AS
SELECT
    actor                                        AS evaluator,
    ref_id                                       AS feature_id,
    ts,
    json_extract(content, '$.dimension')         AS dimension,
    CAST(json_extract(content, '$.score') AS REAL)   AS score,
    CAST(json_extract(content, '$.pass')  AS INTEGER) AS pass,
    json_extract(content, '$.notes')             AS notes
FROM events
WHERE kind = 'eval_tier3';

-- ─── cost_per_feature — total spend grouped by feature (ref_id) ─────────────
-- role_breakdown_json aggregates cost per actor/role for that feature.
CREATE VIEW cost_per_feature AS
SELECT
    ref_id                                                          AS feature_id,
    SUM(CAST(json_extract(content, '$.cost.total_usd')       AS REAL)) AS total_usd,
    SUM(CAST(json_extract(content, '$.cost.cloud_usd')       AS REAL)) AS cloud_usd,
    SUM(CAST(json_extract(content, '$.cost.compute_usd')     AS REAL)) AS compute_usd,
    SUM(CAST(json_extract(content, '$.cost.electricity_usd') AS REAL)) AS electricity_usd,
    COUNT(*)                                                        AS n_calls,
    -- JSON object: {"role": total_usd, ...} — computed via group_concat trick.
    -- Each call emits one (actor, cost) pair; dashboard aggregates further.
    json_group_object(
        actor,
        CAST(json_extract(content, '$.cost.total_usd') AS REAL)
    )                                                               AS role_breakdown_json
FROM events
WHERE kind = 'model_run'
  AND ref_id != ''
GROUP BY ref_id;

-- ─── cost_per_role_daily — spend per role per day ───────────────────────────
CREATE VIEW cost_per_role_daily AS
SELECT
    actor                                                           AS role,
    DATE(ts)                                                        AS day,
    COUNT(*)                                                        AS n_calls,
    SUM(CAST(json_extract(content, '$.cost.total_usd')       AS REAL)) AS total_usd,
    SUM(CAST(json_extract(content, '$.cost.cloud_usd')       AS REAL)) AS cloud_usd,
    SUM(CAST(json_extract(content, '$.cost.compute_usd')     AS REAL)) AS compute_usd,
    SUM(CAST(json_extract(content, '$.cost.electricity_usd') AS REAL)) AS electricity_usd
FROM events
WHERE kind = 'model_run'
GROUP BY actor, DATE(ts);

-- ─── breaker_events — circuit breaker trips by the supervisor ───────────────
-- Derived from kind='decision' events where actor='circuit_breaker'.
CREATE VIEW breaker_events AS
SELECT
    id,
    ts,
    ref_id                                       AS feature_id,
    json_extract(content, '$.model')             AS model,
    json_extract(content, '$.role')              AS role,
    json_extract(content, '$.reason')            AS reason,
    json_extract(content, '$.action')            AS action,
    json_extract(content, '$.window_s')          AS window_s,
    CAST(json_extract(content, '$.fail_n') AS INTEGER) AS fail_n
FROM events
WHERE kind = 'decision'
  AND actor = 'circuit_breaker';

-- ─── champions — latest champion snapshot per role ───────────────────────────
-- Emitted by the supervisor as kind='champion_snapshot'.
-- If no events exist yet the view returns 0 rows (intentional).
CREATE VIEW champions AS
SELECT
    actor                                        AS role,
    ts                                           AS snapshot_at,
    json_extract(content, '$.model')             AS model,
    json_extract(content, '$.tier')              AS tier,
    CAST(json_extract(content, '$.pass_rate')   AS REAL)    AS pass_rate,
    CAST(json_extract(content, '$.avg_cost_usd') AS REAL)   AS avg_cost_usd,
    CAST(json_extract(content, '$.sample_n')    AS INTEGER) AS sample_n,
    json_extract(content, '$.promoted_from')     AS promoted_from,
    json_extract(content, '$.notes')             AS notes
FROM events
WHERE kind = 'champion_snapshot'
  AND id IN (
    -- Latest snapshot per role.
    SELECT MAX(id) FROM events
    WHERE kind = 'champion_snapshot'
    GROUP BY actor
  );

-- ─── recent_failures — model_runs with accepted=0 in last 7 days ─────────────
CREATE VIEW recent_failures AS
SELECT
    id,
    ts,
    role,
    feature_id,
    model,
    tier,
    latency_ms,
    cost_usd,
    metrics_json
FROM model_runs
WHERE accepted = 0
  AND ts > datetime('now', '-7 days')
ORDER BY ts DESC;

-- ─── stale_use_cases — UCs with no events for 14+ days ──────────────────────
-- A UC is stale when its last linked event (by ref_id=UC.id) is older
-- than 14 days, or when the UC has never had a linked event at all.
CREATE VIEW stale_use_cases AS
SELECT
    uc.id,
    uc.title,
    uc.status,
    uc.actor,
    uc.created_at,
    COALESCE(MAX(e.ts), uc.created_at) AS last_activity,
    CAST(
        (julianday('now') - julianday(COALESCE(MAX(e.ts), uc.created_at)))
        AS INTEGER
    )                                   AS days_idle
FROM use_cases uc
LEFT JOIN events e ON e.ref_id = uc.id
WHERE uc.status NOT IN ('done', 'cancelled')
GROUP BY uc.id
HAVING days_idle >= 14
ORDER BY days_idle DESC;
