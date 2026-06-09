#!/usr/bin/env python3
"""
Ported from agent-mv (video) project — adapted for UI/UX pipeline.

Eval HTTP server — JSON endpoints for dashboard.html.

Pure-stdlib (http.server + sqlite3), no framework deps.
Read-only against logs/devlog.sqlite + its VIEWs.

CORS:
  Every response includes Access-Control-Allow-Origin: * so dashboard.html
  opened via file:// can fetch without a proxy.

Auth mode (set EVAL_SERVE_TOKEN):
  - Token missing in env → localhost-only (127.0.0.1 forced, no auth)
  - Token set → any --host accepted; every request needs
    Authorization: Bearer <token>
  - /health is always public.

Run:
    python eval/serve.py                # localhost :4001
    python eval/serve.py --port 4001
    EVAL_SERVE_TOKEN=secret python eval/serve.py --host 0.0.0.0

Endpoints:
    GET /                              → eval/dashboard.html
    GET /health                        → {ok, schema_version, uptime_s, ...}
    GET /eval/overview                 → high-level KPI card
    GET /eval/runs                     → paginated model_runs
    GET /eval/cost-rollup              → month-to-date cost summary
    GET /eval/cost-per-feature         → cost_per_feature view
    GET /eval/cost-per-role-daily      → cost_per_role_daily view
    GET /eval/proposals                → pending proposals queue
    GET /eval/canary-trials            → in-flight canary trials
    GET /eval/outcomes                 → recent outcomes (Lighthouse/axe)
    GET /eval/recent-failures          → model_runs accepted=0, last 7d
    GET /eval/stale-ucs                → stale_use_cases view
    GET /eval/champions                → champions view (latest per role)
    GET /eval/swap-candidates          → swap_candidates view
    GET /eval/breakers                 → breaker_events (last 30d)
    GET /eval/tier1                    → eval_tier1 (last 50)
    GET /eval/tier2                    → eval_tier2 (last 50)
    GET /eval/tier3                    → eval_tier3 (last 50)
    GET /eval/feature/<feature_id>     → combined view for one feature
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import logging
import logging.handlers
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.parse
from datetime import date, datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

# ─── Paths ───────────────────────────────────────────────────────────────────

ROOT = Path(__file__).resolve().parents[1]
DEVLOG = ROOT / "logs" / "devlog.sqlite"
DASHBOARD = ROOT / "eval" / "dashboard.html"
LOG_DIR = ROOT / "logs"
ACCESS_LOG = LOG_DIR / "eval_serve_access.log"

SCHEMA_VERSION = 1
DEFAULT_PORT = 4001  # 4000 is LiteLLM
MAX_COST_PER_MONTH_USD = float(os.environ.get("MAX_COST_PER_MONTH_USD", "50.00"))

# Endpoints that skip auth even when EVAL_SERVE_TOKEN is set.
_PUBLIC_PATHS = frozenset({"/", "/dashboard.html", "/health"})

# ─── Rate-limit state ────────────────────────────────────────────────────────

_rl_lock = threading.Lock()
_rl_auth: dict[str, collections.deque] = {}
_rl_unauth: dict[str, collections.deque] = {}
_RL_AUTH_MAX = 120
_RL_UNAUTH_MAX = 12
_RL_WINDOW_S = 60

_SERVER_START = time.monotonic()

_req_timestamps: collections.deque = collections.deque()
_req_ts_lock = threading.Lock()


# ─── Auth helpers ────────────────────────────────────────────────────────────

def _token_from_env() -> str | None:
    t = os.environ.get("EVAL_SERVE_TOKEN", "").strip()
    return t or None


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()[:8]


def _check_auth(handler: "Handler", expected: str | None) -> bool:
    parsed = urllib.parse.urlparse(handler.path)
    if parsed.path in _PUBLIC_PATHS:
        return True
    if expected is None:
        return True
    auth = handler.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return False
    return auth[7:].strip() == expected


# ─── Rate limiting ────────────────────────────────────────────────────────────

def _client_ip(handler: "Handler") -> str:
    xff = handler.headers.get("X-Forwarded-For", "")
    return xff.split(",")[0].strip() if xff else handler.client_address[0]


def _check_rate_limit(ip: str, *, authenticated: bool) -> bool:
    bucket = _rl_auth if authenticated else _rl_unauth
    limit = _RL_AUTH_MAX if authenticated else _RL_UNAUTH_MAX
    now = time.monotonic()
    with _rl_lock:
        dq = bucket.setdefault(ip, collections.deque())
        cutoff = now - _RL_WINDOW_S
        while dq and dq[0] < cutoff:
            dq.popleft()
        if len(dq) >= limit:
            return False
        dq.append(now)
        return True


# ─── Access logger ────────────────────────────────────────────────────────────

def _build_access_logger() -> logging.Logger:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("eval_serve_access")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        h = logging.handlers.RotatingFileHandler(
            ACCESS_LOG,
            maxBytes=10 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        h.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(h)
    return logger


_ACCESS_LOGGER = _build_access_logger()


def _log_access(
    method: str,
    path: str,
    status: int,
    latency_ms: float,
    nbytes: int,
    ip: str,
    token_hash: str,
) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    _ACCESS_LOGGER.info(
        "[%s] %s %s %d %.1f %d %s %s",
        ts, method, path, status, latency_ms, nbytes, ip, token_hash,
    )


# ─── SQLite helper ────────────────────────────────────────────────────────────

def _q(sql: str, params: tuple = ()) -> list[dict]:
    """Execute a read-only query and return rows as dicts."""
    with sqlite3.connect(f"file:{DEVLOG}?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        return [dict(r) for r in db.execute(sql, params).fetchall()]


def _q1(sql: str, params: tuple = ()) -> dict:
    """Return first row or empty dict."""
    rows = _q(sql, params)
    return rows[0] if rows else {}


# ─── Endpoint handlers ────────────────────────────────────────────────────────

def get_health() -> dict:
    uptime = time.monotonic() - _SERVER_START
    now = time.monotonic()
    with _req_ts_lock:
        cutoff = now - 60.0
        while _req_timestamps and _req_timestamps[0] < cutoff:
            _req_timestamps.popleft()
        last_min = len(_req_timestamps)
    # Pull git SHA from overview if available for footer.
    sha: str | None = None
    try:
        sha_path = ROOT / ".git" / "HEAD"
        if sha_path.exists():
            head = sha_path.read_text().strip()
            if head.startswith("ref: "):
                ref_path = ROOT / ".git" / head[5:]
                if ref_path.exists():
                    sha = ref_path.read_text().strip()[:7]
            else:
                sha = head[:7]
    except Exception:
        pass
    return {
        "ok": True,
        "schema_version": SCHEMA_VERSION,
        "uptime_s": round(uptime, 1),
        "requests_last_min": last_min,
        "sha": sha,
    }


def get_overview() -> dict:
    """High-level KPI card: pass rate, cost today/month, active proposals."""
    mtd = _q1("""
        SELECT
            COALESCE(SUM(CAST(json_extract(content,'$.cost.total_usd') AS REAL)), 0) AS spent_mtd,
            COUNT(*) AS total_runs,
            COALESCE(AVG(CAST(json_extract(content,'$.accepted') AS REAL)), 0) AS pass_rate,
            COUNT(DISTINCT ref_id) AS features_touched
        FROM events
        WHERE kind = 'model_run'
          AND strftime('%Y-%m', ts) = strftime('%Y-%m', 'now')
    """)
    today_cost = _q1("""
        SELECT COALESCE(SUM(CAST(json_extract(content,'$.cost.total_usd') AS REAL)), 0) AS today_usd
        FROM events
        WHERE kind = 'model_run' AND DATE(ts) = DATE('now')
    """)
    active_proposals = _q1("""
        SELECT COUNT(*) AS n FROM proposals_pending
    """)
    in_flight_canaries = _q1("""
        SELECT COUNT(*) AS n FROM canary_trials
        WHERE verdict IN ('started', 'extend')
    """)
    # Build pass rate from outcomes (last 30 days).
    build_pass = _q1("""
        SELECT
            COALESCE(AVG(CAST(json_extract(content,'$.build_pass') AS REAL)), 0) AS build_pass_rate
        FROM events
        WHERE kind = 'outcome'
          AND ts > datetime('now', '-30 days')
    """)
    return {
        "total_runs_mtd": int(mtd.get("total_runs") or 0),
        "pass_rate_mtd": round(float(mtd.get("pass_rate") or 0), 4),
        "features_touched_mtd": int(mtd.get("features_touched") or 0),
        "cost_today_usd": round(float(today_cost.get("today_usd") or 0), 4),
        "cost_mtd_usd": round(float(mtd.get("spent_mtd") or 0), 4),
        "cap_usd": MAX_COST_PER_MONTH_USD,
        "active_proposals": int(active_proposals.get("n") or 0),
        "in_flight_canaries": int(in_flight_canaries.get("n") or 0),
        "build_pass_rate_30d": round(float(build_pass.get("build_pass_rate") or 0), 4),
    }


def get_runs(qs: dict[str, list[str]]) -> list[dict]:
    """
    Paginated model_runs.

    Query params:
        limit  (default 50, max 200)
        offset (default 0)
        role   (filter by actor/role)
        feature_id
    """
    limit = min(int((qs.get("limit") or ["50"])[0]), 200)
    offset = int((qs.get("offset") or ["0"])[0])
    role = (qs.get("role") or [""])[0]
    feature_id = (qs.get("feature_id") or [""])[0]

    conditions = []
    params: list[object] = []
    if role:
        conditions.append("role = ?")
        params.append(role)
    if feature_id:
        conditions.append("feature_id = ?")
        params.append(feature_id)

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    params += [limit, offset]

    return _q(f"""
        SELECT id, ts, role, feature_id, model, tier, channel,
               latency_ms, cost_usd, cost_cloud_usd, cost_compute_usd,
               cost_electricity_usd, accepted, iter, prompt_hash, output_hash
        FROM model_runs
        {where}
        ORDER BY id DESC
        LIMIT ? OFFSET ?
    """, tuple(params))


def get_cost_rollup() -> dict:
    """Month-to-date budget + 7-day burn rate + forecast."""
    mtd = _q1("""
        SELECT
            COALESCE(SUM(CAST(json_extract(content,'$.cost.total_usd')       AS REAL)), 0) AS spent,
            COALESCE(SUM(CAST(json_extract(content,'$.cost.cloud_usd')       AS REAL)), 0) AS cloud,
            COALESCE(SUM(CAST(json_extract(content,'$.cost.compute_usd')     AS REAL)), 0) AS compute,
            COALESCE(SUM(CAST(json_extract(content,'$.cost.electricity_usd') AS REAL)), 0) AS electricity,
            COUNT(*) AS calls,
            COUNT(DISTINCT ref_id) AS features
        FROM events
        WHERE kind = 'model_run'
          AND strftime('%Y-%m', ts) = strftime('%Y-%m', 'now')
    """)
    daily_rows = _q("""
        SELECT DATE(ts) AS day,
               SUM(CAST(json_extract(content,'$.cost.total_usd') AS REAL)) AS day_usd
        FROM events
        WHERE kind = 'model_run' AND ts > datetime('now', '-7 days')
        GROUP BY day ORDER BY day
    """)
    daily_rate = (
        sum(r["day_usd"] or 0 for r in daily_rows) / max(len(daily_rows), 1)
        if daily_rows else 0.0
    )
    today = date.today()
    if today.month == 12:
        days_in_month = 31
    else:
        days_in_month = (
            date(today.year, today.month + 1, 1) - date(today.year, today.month, 1)
        ).days
    days_remaining = days_in_month - today.day

    spent = float(mtd.get("spent") or 0)
    monthly_projection = spent + days_remaining * daily_rate
    remaining = MAX_COST_PER_MONTH_USD - spent
    eta_days = (remaining / daily_rate) if daily_rate > 0 and remaining > 0 else None

    return {
        "spent_usd": round(spent, 4),
        "cloud_usd": round(float(mtd.get("cloud") or 0), 4),
        "compute_usd": round(float(mtd.get("compute") or 0), 4),
        "electricity_usd": round(float(mtd.get("electricity") or 0), 4),
        "cap_usd": MAX_COST_PER_MONTH_USD,
        "burn_rate_pct": round(spent / MAX_COST_PER_MONTH_USD * 100 if MAX_COST_PER_MONTH_USD else 0, 2),
        "daily_rate_usd": round(daily_rate, 4),
        "monthly_projection_usd": round(monthly_projection, 4),
        "eta_days_to_cap": round(eta_days, 1) if eta_days is not None else None,
        "calls": int(mtd.get("calls") or 0),
        "features": int(mtd.get("features") or 0),
        "days_remaining": days_remaining,
    }


def get_cost_per_feature(qs: dict[str, list[str]]) -> list[dict]:
    limit = min(int((qs.get("limit") or ["50"])[0]), 200)
    return _q("""
        SELECT * FROM cost_per_feature
        ORDER BY total_usd DESC
        LIMIT ?
    """, (limit,))


def get_cost_per_role_daily() -> list[dict]:
    return _q("""
        SELECT * FROM cost_per_role_daily
        WHERE day >= DATE('now', '-30 days')
        ORDER BY day DESC, total_usd DESC
    """)


def get_proposals() -> list[dict]:
    return _q("SELECT * FROM proposals_pending ORDER BY priority ASC, ts DESC LIMIT 30")


def get_canary_trials() -> list[dict]:
    return _q("""
        SELECT * FROM canary_trials
        WHERE verdict IN ('started', 'extend')
           OR ts > datetime('now', '-7 days')
        ORDER BY ts DESC LIMIT 30
    """)


def get_outcomes(qs: dict[str, list[str]]) -> list[dict]:
    feature_id = (qs.get("feature_id") or [""])[0]
    limit = min(int((qs.get("limit") or ["50"])[0]), 200)
    if feature_id:
        return _q("""
            SELECT * FROM outcomes WHERE feature_id = ? ORDER BY fetched_at DESC LIMIT ?
        """, (feature_id, limit))
    return _q("""
        SELECT * FROM outcomes ORDER BY fetched_at DESC LIMIT ?
    """, (limit,))


def get_recent_failures() -> list[dict]:
    return _q("""
        SELECT * FROM recent_failures ORDER BY ts DESC LIMIT 50
    """)


def get_stale_ucs() -> list[dict]:
    return _q("SELECT * FROM stale_use_cases ORDER BY days_idle DESC")


def get_champions() -> list[dict]:
    return _q("SELECT * FROM champions ORDER BY role")


def get_swap_candidates(qs: dict[str, list[str]]) -> list[dict]:
    status = (qs.get("status") or [""])[0]
    if status:
        return _q("""
            SELECT * FROM swap_candidates WHERE status = ? ORDER BY ts DESC LIMIT 30
        """, (status,))
    return _q("SELECT * FROM swap_candidates ORDER BY ts DESC LIMIT 30")


def get_breakers() -> list[dict]:
    return _q("""
        SELECT * FROM breaker_events
        WHERE ts > datetime('now', '-30 days')
        ORDER BY ts DESC LIMIT 50
    """)


def get_tier(tier: int) -> list[dict]:
    """Return latest 50 rows from eval_tier1/2/3."""
    assert tier in (1, 2, 3)
    return _q(f"""
        SELECT * FROM eval_tier{tier}
        ORDER BY ts DESC LIMIT 50
    """)


def get_feature(feature_id: str) -> dict:
    """Combined view for one feature: runs, outcomes, tiers, cost."""
    runs = _q("""
        SELECT id, ts, role, model, tier, latency_ms, cost_usd,
               accepted, metrics_json
        FROM model_runs WHERE feature_id = ? ORDER BY ts DESC LIMIT 100
    """, (feature_id,))

    outcomes_rows = _q("""
        SELECT * FROM outcomes WHERE feature_id = ? ORDER BY fetched_at DESC LIMIT 20
    """, (feature_id,))

    tier1 = _q("""
        SELECT * FROM eval_tier1 WHERE feature_id = ? ORDER BY ts DESC LIMIT 20
    """, (feature_id,))
    tier2 = _q("""
        SELECT * FROM eval_tier2 WHERE feature_id = ? ORDER BY ts DESC LIMIT 20
    """, (feature_id,))
    tier3 = _q("""
        SELECT * FROM eval_tier3 WHERE feature_id = ? ORDER BY ts DESC LIMIT 20
    """, (feature_id,))

    cost = _q1("""
        SELECT * FROM cost_per_feature WHERE feature_id = ?
    """, (feature_id,))

    return {
        "feature_id": feature_id,
        "runs": runs,
        "outcomes": outcomes_rows,
        "eval_tier1": tier1,
        "eval_tier2": tier2,
        "eval_tier3": tier3,
        "cost": cost,
    }


# ─── Route table ──────────────────────────────────────────────────────────────
# Values are either callables (no qs arg) or None (handled inline in do_GET).

ROUTES: dict[str, object] = {
    "/eval/overview":           get_overview,
    "/eval/cost-rollup":        get_cost_rollup,
    "/eval/cost-per-role-daily": get_cost_per_role_daily,
    "/eval/proposals":          get_proposals,
    "/eval/canary-trials":      get_canary_trials,
    "/eval/recent-failures":    get_recent_failures,
    "/eval/stale-ucs":          get_stale_ucs,
    "/eval/champions":          get_champions,
    "/eval/breakers":           get_breakers,
}

# Routes that receive qs (query string dict) as argument.
ROUTES_QS: dict[str, object] = {
    "/eval/runs":               get_runs,
    "/eval/cost-per-feature":   get_cost_per_feature,
    "/eval/outcomes":           get_outcomes,
    "/eval/swap-candidates":    get_swap_candidates,
}


# ─── Request handler ──────────────────────────────────────────────────────────

class Handler(BaseHTTPRequestHandler):
    _auth_token: str | None = None

    def log_message(self, fmt: str, *args: object) -> None:
        pass  # suppress default stderr; access log handles it

    def handle(self) -> None:
        self._t0 = time.monotonic()
        super().handle()

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._add_cors()
        self.send_header("Content-Length", "0")
        self.end_headers()
        self._record(204, 0)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        ip = _client_ip(self)
        token = self._auth_token

        if not _check_auth(self, token):
            self._json({"error": "Unauthorized"}, 401)
            return

        authed = token is None or _check_auth(self, token)
        if not _check_rate_limit(ip, authenticated=authed):
            self._json({"error": "Too Many Requests"}, 429)
            return

        # Health — always public.
        if path == "/health":
            self._json(get_health())
            return

        # Static dashboard HTML.
        if path in ("/", "/dashboard.html"):
            self._file(DASHBOARD, "text/html; charset=utf-8")
            return

        # Routes with no query-string args.
        if path in ROUTES:
            try:
                data = ROUTES[path]()  # type: ignore[operator]
            except Exception as exc:
                self._json({"error": str(exc)}, 500)
                return
            self._json(data)
            return

        # Routes that receive qs dict.
        if path in ROUTES_QS:
            try:
                data = ROUTES_QS[path](qs)  # type: ignore[operator]
            except Exception as exc:
                self._json({"error": str(exc)}, 500)
                return
            self._json(data)
            return

        # /eval/tier/<1|2|3>
        m = re.fullmatch(r"/eval/tier/([123])", path)
        if m:
            try:
                data = get_tier(int(m.group(1)))
            except Exception as exc:
                self._json({"error": str(exc)}, 500)
                return
            self._json(data)
            return

        # /eval/feature/<feature_id>
        m2 = re.fullmatch(r"/eval/feature/([^/]+)", path)
        if m2:
            fid = urllib.parse.unquote(m2.group(1))
            try:
                data = get_feature(fid)
            except Exception as exc:
                self._json({"error": str(exc)}, 500)
                return
            self._json(data)
            return

        # Fallback: serve static files under eval/.
        if path.startswith("/eval/"):
            candidate = ROOT / path.lstrip("/")
            if candidate.is_file():
                ct = "text/html; charset=utf-8" if candidate.suffix == ".html" else "application/octet-stream"
                self._file(candidate, ct)
                return

        self._raw(404, b"404 Not Found")

    # ─── Response helpers ─────────────────────────────────────────────────────

    def _add_cors(self) -> None:
        # Always allow * so dashboard.html opened from file:// works.
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")

    def _json(self, data: object, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self._add_cors()
        self.end_headers()
        self.wfile.write(body)
        self._record(status, len(body))

    def _file(self, path: Path, content_type: str) -> None:
        if not path.exists():
            self._raw(404, b"404")
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._add_cors()
        self.end_headers()
        self.wfile.write(body)
        self._record(200, len(body))

    def _raw(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self._record(status, len(body))

    def _record(self, status: int, nbytes: int) -> None:
        t0 = getattr(self, "_t0", time.monotonic())
        latency_ms = (time.monotonic() - t0) * 1000
        with _req_ts_lock:
            _req_timestamps.append(time.monotonic())
            cutoff = time.monotonic() - 60.0
            while _req_timestamps and _req_timestamps[0] < cutoff:
                _req_timestamps.popleft()
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            raw = auth[7:].strip()
            th = _token_hash(raw) if raw else "none"
        else:
            th = "none"
        parsed_path = urllib.parse.urlparse(self.path).path
        _log_access(
            self.command or "?",
            parsed_path,
            status,
            latency_ms,
            nbytes,
            _client_ip(self),
            th,
        )


# ─── Entry point ──────────────────────────────────────────────────────────────

def main() -> None:
    ap = argparse.ArgumentParser(description="UI/UX eval dashboard server")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args()

    if not DEVLOG.exists():
        print(f"DEVLOG not found: {DEVLOG}. Run from project root.", file=sys.stderr)
        sys.exit(1)
    if not DASHBOARD.exists():
        print(f"Dashboard HTML not found: {DASHBOARD}", file=sys.stderr)
        sys.exit(1)

    token = _token_from_env()
    if token is None:
        effective_host = "127.0.0.1"
        if args.host not in ("127.0.0.1", "localhost", "::1"):
            print(
                "EVAL_SERVE_TOKEN not set — ignoring --host, binding 127.0.0.1 (localhost-only).",
                file=sys.stderr,
            )
    else:
        effective_host = args.host

    Handler._auth_token = token
    os.chdir(ROOT)

    mode = "localhost-only" if token is None else "auth-required"
    print(f"UI/UX eval server  http://{effective_host}:{args.port}/  [{mode}]", file=sys.stderr)
    if token:
        print(f"  Token hash: {_token_hash(token)}...", file=sys.stderr)
    print(f"  Access log: {ACCESS_LOG}", file=sys.stderr)

    HTTPServer((effective_host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "orchestrator"))
    try:
        from _console import ensure_utf8  # type: ignore[import]
        ensure_utf8()
    except ImportError:
        pass
    main()
