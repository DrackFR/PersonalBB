"""Local, deliberately content-free task telemetry."""
import json
import math
import re
import threading
import uuid
from collections import Counter
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from . import ai, store
from .net import now_iso

PHASES = ("task_start", "plan_built", "tools_selected", "first_useful", "workspace_create", "workspace_edit",
          "workspace_restore", "workspace_undo", "error", "cancel", "task_finish", "onboarding_step",
          "onboarding_done", "onboarding_dismissed")
ALLOWED_META_KEYS = frozenset({"panel_count", "block_count", "op_count", "step", "goal", "cache_hits", "partial",
    "cancelled", "allow_portfolio_used", "workspace_version", "conflict", "onboarding_step", "onboarding_action",
    "mode", "source_count"})
_ENUMS = frozenset({"normal", "fast", "deep", "auto", "manual", "start", "next", "back", "skip", "done",
                    "dismissed", "create", "edit", "restore", "undo", "workspace", "research", "analysis",
                    "overview", "complete", "success", "error", "cancelled", "unknown"})
_RUN = re.compile(r"^[0-9a-f]{16}$")
_ID = re.compile(r"^[a-z][a-z0-9_-]{0,47}$")
_TICKER = re.compile(r"[a-z]{4,6}\d{1,2}", re.I)
_lock = threading.Lock()


def _db():
    # Checking the actual connection avoids stale connection IDs after test DB resets.
    conn = store.db()
    with _lock:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ai_task_event'").fetchone():
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS ai_task_event (
              id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, ts TEXT NOT NULL, day TEXT NOT NULL,
              phase TEXT NOT NULL, flow TEXT, status TEXT, tools TEXT, data_ms INTEGER, model_ms INTEGER,
              render_ms INTEGER, cost_provider REAL, cost_estimated REAL, error_code TEXT, meta TEXT);
            CREATE INDEX IF NOT EXISTS ix_ai_task_event_run ON ai_task_event(run_id);
            CREATE INDEX IF NOT EXISTS ix_ai_task_event_day ON ai_task_event(day);
            """)
    return conn


def new_run_id() -> str:
    return uuid.uuid4().hex[:16]


def _identifier(value):
    if not isinstance(value, str) or not _ID.fullmatch(value) or _TICKER.search(value):
        return None
    if any(s in value for s in ("secret", "token", "apikey", "api_key", "password", "sk-")):
        return None
    return value


def _tools(values):
    result = []
    if not isinstance(values, list):
        return result
    for value in values[:32]:
        if not isinstance(value, str):
            continue
        if "/" in value or "?" in value or "#" in value:
            path = urlsplit(value).path
            parts = path.split("/")
            # Only the static first route segment; later segments may be user data.
            value = parts[2] if len(parts) > 2 and parts[1] == "api" else ""
            clean = _identifier(value)
            clean = "/api/" + clean if clean else None
        else:
            clean = _identifier(value)
        if clean and clean not in result:
            result.append(clean)
    return result


def _meta(value):
    if not isinstance(value, dict):
        return {}
    out = {}
    for key in ALLOWED_META_KEYS:
        v = value.get(key)
        if isinstance(v, bool):
            out[key] = v
        elif isinstance(v, int) and 0 <= v <= 1000000:
            out[key] = v
        elif isinstance(v, str) and v in _ENUMS:
            out[key] = v
    return out


def _milliseconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return min(int(value), 86_400_000)


def _cost(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        v = float(value)
        return v if math.isfinite(v) and 0 <= v <= 1e9 else None
    except OverflowError:
        return None


def record_event(run_id: str, phase: str, *, flow=None, status=None, tools=None, data_ms=None, model_ms=None,
                 render_ms=None, cost_provider=None, cost_estimated=None, error_code=None, meta=None) -> dict:
    if not isinstance(run_id, str) or not _RUN.fullmatch(run_id):
        raise ValueError("run_id inválido / invalid run_id")
    if phase not in PHASES:
        raise ValueError("fase inválida / invalid phase")
    conn = _db()
    cur = conn.execute("""INSERT INTO ai_task_event
      (run_id, ts, day, phase, flow, status, tools, data_ms, model_ms, render_ms, cost_provider, cost_estimated,
       error_code, meta) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
      (run_id, now_iso(), ai._today(), phase, _identifier(flow), _identifier(status), json.dumps(_tools(tools)),
       _milliseconds(data_ms), _milliseconds(model_ms), _milliseconds(render_ms), _cost(cost_provider),
       _cost(cost_estimated), _identifier(error_code), json.dumps(_meta(meta))))
    conn.commit()
    return {"ok": True, "run_id": run_id, "id": cur.lastrowid}


def _bound(value, default, maximum):
    try:
        return max(1, min(int(value), maximum))
    except (ValueError, TypeError, OverflowError):
        return default


def _read(days, run_id=None, flow=None, limit=None):
    days = _bound(days, 30, 3650)
    since = (datetime.fromisoformat(ai._today()).date() - timedelta(days=days - 1)).isoformat()
    sql, args = "SELECT * FROM ai_task_event WHERE day>=?", [since]
    if run_id is not None:
        if not isinstance(run_id, str) or not _RUN.fullmatch(run_id):
            raise ValueError("run_id inválido / invalid run_id")
        sql += " AND run_id=?"
        args.append(run_id)
    if flow is not None:
        sql += " AND flow=?"
        args.append(_identifier(flow))
    sql += " ORDER BY id DESC"
    if limit is not None:
        sql += " LIMIT ?"
        args.append(_bound(limit, 200, 10000))
    rows = []
    for row in _db().execute(sql, args):
        item = dict(row)
        item["tools"] = json.loads(item["tools"] or "[]")
        item["meta"] = json.loads(item["meta"] or "{}")
        rows.append(item)
    return rows


def events(days: int = 30, run_id: str | None = None, flow: str | None = None, limit: int = 200) -> list[dict]:
    return _read(days, run_id, flow, limit)


def _percentiles(values):
    values = sorted(values)
    def percentile(p):
        if not values:
            return None
        pos = (len(values) - 1) * p
        lo, hi = math.floor(pos), math.ceil(pos)
        return values[lo] + (values[hi] - values[lo]) * (pos - lo)
    return {"p50": percentile(.5), "p95": percentile(.95)}


def summary(days: int = 30) -> dict:
    rows = _read(days)
    runs = {}
    for row in reversed(rows):
        runs.setdefault(row["run_id"], []).append(row)
    phases = Counter(r["phase"] for r in rows)
    flows = Counter(next((r["flow"] for r in rr if r["flow"]), None) for rr in runs.values())
    flows.pop(None, None)
    latencies = []
    for rr in runs.values():
        start = next((r for r in rr if r["phase"] == "task_start"), None)
        useful = next((r for r in rr if r["phase"] == "first_useful"), None)
        if start and useful:
            try:
                ms = (datetime.fromisoformat(useful["ts"].replace("Z", "+00:00")) -
                      datetime.fromisoformat(start["ts"].replace("Z", "+00:00"))).total_seconds() * 1000
                if ms >= 0:
                    latencies.append(ms)
            except ValueError:
                pass
    has = lambda rr, phase: any(r["phase"] == phase for r in rr)
    return {"total_runs": len(runs), "completed": sum(has(r, "task_finish") for r in runs.values()),
            "errored": sum(has(r, "error") for r in runs.values()), "cancelled": sum(has(r, "cancel") for r in runs.values()),
            "by_phase": dict(phases), "by_flow": dict(flows),
            **{name: _percentiles([r[name] for r in rows if r[name] is not None])
               for name in ("data_ms", "model_ms", "render_ms")},
            "first_useful_ms": _percentiles(latencies),
            "cost_provider_total": sum(r["cost_provider"] or 0 for r in rows),
            "cost_estimated_total": sum(r["cost_estimated"] or 0 for r in rows),
            "workspace": {p: phases["workspace_" + p] for p in ("create", "edit", "restore", "undo")},
            "onboarding": {p: phases["onboarding_" + p] for p in ("step", "done", "dismissed")}}


def export_bundle(days: int = 30, confirm: bool = False) -> dict:
    days = _bound(days, 30, 3650)
    return {"schema": "personalbb.telemetry/1", "exported_at": now_iso(), "days": days,
            "privacy_note": "Somente local por padrão; compartilhar exige confirmação / Local only by default; sharing requires confirmation",
            "external_share_confirmed": confirm is True, "summary": summary(days), "events": _read(days)}


def clear() -> dict:
    conn = _db()
    count = conn.execute("DELETE FROM ai_task_event").rowcount
    conn.commit()
    return {"ok": True, "deleted": count}


def h_events(q: dict | None = None) -> dict:
    """GET /api/ai/telemetry: resumo e eventos locais / local summary and events."""
    q = q or {}
    return {"summary": summary(q.get("days", 30)), "events": events(q.get("days", 30), q.get("run_id"),
                                                               q.get("flow"), q.get("limit", 200))}


def h_export(q: dict | None = None) -> dict:
    """GET /api/ai/telemetry/export: exportação local / local export; confirm=1 for sharing."""
    q = q or {}
    return export_bundle(q.get("days", 30), q.get("confirm") == "1")


def h_event(body: dict) -> dict:
    """POST /api/ai/telemetry/event: registra evento sanitizado / record a sanitized event."""
    if not isinstance(body, dict):
        raise ValueError("corpo inválido / invalid body")
    run_id = body.get("run_id") if "run_id" in body else new_run_id()
    allowed = ("flow", "status", "tools", "data_ms", "model_ms", "render_ms", "error_code", "meta")
    return record_event(run_id, body.get("phase"), **{k: body[k] for k in allowed if k in body})


def h_clear(body: dict) -> dict:
    """POST /api/ai/telemetry/clear: apaga eventos / delete events."""
    return clear()


ROUTES_GET = [(r"^/api/ai/telemetry$", h_events), (r"^/api/ai/telemetry/export$", h_export)]
ROUTES_POST = [(r"^/api/ai/telemetry/event$", h_event), (r"^/api/ai/telemetry/clear$", h_clear)]
