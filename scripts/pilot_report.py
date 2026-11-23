"""Local pilot report (PBB-21..22): aggregate exported task telemetry into pilot KPIs, with a strict privacy gate.

    python scripts/pilot_report.py --strict --input personalbb-telemetry.json
    python scripts/pilot_report.py --input exports/ --format json --output pilot.json
    python scripts/pilot_report.py --input a.json b.json --format md

Reads ONLY the files / folders named with --input: the exports that ASK -> Ajustes -> "Telemetria local" -> "Exportar
JSON" (aitrace.export_bundle) writes, or a raw JSON list of such events. It never looks for data on its own, never opens
%LOCALAPPDATA%\\PersonalBB (inputs inside it are refused), never touches the network and uploads nothing. Python stdlib
only; it does not import personalbb_worker, so it can run on any PC without the app. The report contains aggregates
only: no file names, no run ids, no event values; the privacy summary names fields and counts, never the offending value.

Privacy gate: every event is validated against the rules of sidecar/src/personalbb_worker/aitrace.py (kept in sync by
test_pilot_report). Unknown keys, free text, tickers, API keys, e-mail addresses, user paths and out-of-range numbers are
stripped (or the event dropped) and counted as violations. With --strict any violation makes the run fail (exit 3), prints
the summary to stderr and writes no report.

Exit codes: 0 ok, 2 unreadable / invalid input or usage, 3 privacy violations under --strict.
"""
import argparse
import json
import math
import os
import re
import sys
from collections import Counter
from pathlib import Path

# --- contract with aitrace.py (test_pilot_report asserts these equal the worker's) ------------------------------------
PHASES = ("task_start", "plan_built", "tools_selected", "first_useful", "workspace_create", "workspace_edit",
          "workspace_restore", "workspace_undo", "error", "cancel", "task_finish", "onboarding_step",
          "onboarding_done", "onboarding_dismissed")
ALLOWED_META_KEYS = frozenset({"panel_count", "block_count", "op_count", "step", "goal", "cache_hits", "partial",
    "cancelled", "allow_portfolio_used", "workspace_version", "conflict", "onboarding_step", "onboarding_action",
    "mode", "source_count"})
ENUMS = frozenset({"normal", "fast", "deep", "auto", "manual", "start", "next", "back", "skip", "done",
                   "dismissed", "create", "edit", "restore", "undo", "workspace", "research", "analysis",
                   "overview", "complete", "success", "error", "cancelled", "unknown"})
RUN_RE = re.compile(r"^[0-9a-f]{16}$")
ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,47}$")
TICKER_RE = re.compile(r"[a-z]{4,6}\d{1,2}", re.I)
SECRET_MARKERS = ("secret", "token", "apikey", "api_key", "password", "sk-")
MAX_MS = 86_400_000
MAX_META_INT = 1_000_000

EVENT_KEYS = frozenset({"id", "run_id", "ts", "day", "phase", "flow", "status", "tools", "data_ms", "model_ms",
                        "render_ms", "cost_provider", "cost_estimated", "error_code", "meta"})
ENVELOPE_KEYS = frozenset({"schema", "schema_version", "exported_at", "generated_at", "days", "count", "privacy_note",
                           "external_share_confirmed", "summary", "events"})
LATENCY_FIELDS = ("data_ms", "model_ms", "render_ms")
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})?$")
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# --- content classifiers (names only ever reach the report, never the matched text) -----------------------------------
SECRET_RE = re.compile(r"sk-[A-Za-z0-9_\-]{4,}|api[_-]?key|secret|token|passw(or)?d|bearer\s|\b[A-Z][A-Z0-9]*_(KEY|TOKEN|SECRET)\b",
                       re.I)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PATH_RE = re.compile(r"[A-Za-z]:[\\/]|\\\\|\\Users\\|(^|[\s\"'=])/(Users|home|root|var|etc|tmp)/|(^|[\s\"'=])~/", re.I)
CAPS_RE = re.compile(r"\b[A-Z]{3,5}\b")

MIN_TASK_RUNS = 20          # below this, the rate gates report "insufficient data"
MIN_ONBOARDING_CLOSED = 5
GATES = (  # id, label, comparison, threshold, mandatory
    ("completion_rate", "Task completion rate / Taxa de conclusão", ">=", 0.80, True),
    ("error_rate", "Task error rate / Taxa de erro", "<=", 0.10, True),
    ("render_p95_ms", "render_ms p95", "<=", 2000, False),
    ("data_p95_ms", "data_ms p95", "<=", 5000, False),
    ("conflict_rate", "Workspace conflict rate / Taxa de conflito", "<=", 0.10, False),
    ("undo_recovery_rate", "Undo recovery rate / Recuperação por desfazer", ">=", 0.95, False),
    ("onboarding_completion_rate", "Onboarding completion rate / Conclusão do onboarding", ">=", 0.60, False),
    ("privacy_violations", "Privacy violations / Violações de privacidade", "==", 0, True),
)


class InputError(Exception):
    """Unreadable or structurally invalid input (exit 2)."""


def classify(value, loose=True) -> str:
    """Kind of content in a string: secret, email, path, ticker or free_text."""
    s = value if isinstance(value, str) else str(value)
    if SECRET_RE.search(s):
        return "secret"
    if EMAIL_RE.search(s):
        return "email"
    if PATH_RE.search(s):
        return "path"
    if TICKER_RE.search(s) or (loose and CAPS_RE.search(s)):
        return "ticker"
    return "free_text"


def _leaves(obj, depth=0):
    """Strings (and dict keys) inside any JSON value, bounded."""
    if depth > 6:
        return
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                yield k
            yield from _leaves(v, depth + 1)
    elif isinstance(obj, list):
        for v in obj[:200]:
            yield from _leaves(v, depth + 1)


def _identifier_ok(value) -> bool:
    return (isinstance(value, str) and bool(ID_RE.fullmatch(value)) and not TICKER_RE.search(value)
            and not any(m in value for m in SECRET_MARKERS))


def _safe_name(name) -> str:
    """A key may be named in the report only when it cannot itself carry data."""
    return name if _identifier_ok(name) else "<other>"


class Violations:
    def __init__(self):
        self.by_kind = Counter()
        self.by_field = Counter()
        self.events_affected = 0
        self.events_dropped = 0
        self._hit = False

    def add(self, kind: str, field: str):
        self.by_kind[kind] += 1
        self.by_field[field] += 1
        self._hit = True

    def end_event(self):
        if self._hit:
            self.events_affected += 1
        self._hit = False

    def total(self) -> int:
        return sum(self.by_kind.values())

    def as_dict(self) -> dict:
        return {"total": self.total(), "events_affected": self.events_affected, "events_dropped": self.events_dropped,
                "by_kind": _sorted(self.by_kind), "by_field": _sorted(self.by_field)}


def _sorted(counter) -> dict:
    return {k: v for k, v in sorted(counter.items(), key=lambda kv: (-kv[1], str(kv[0])))}


# --- sanitising one event --------------------------------------------------------------------------------------------
def _number(value, maximum):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value if 0 <= value <= maximum else None


def _clean_meta(meta, v: Violations) -> dict:
    if meta is None:
        return {}
    if not isinstance(meta, dict):
        v.add("invalid_value", "meta")
        return {}
    out = {}
    for key, value in meta.items():
        label = "meta." + _safe_name(key)
        if key not in ALLOWED_META_KEYS:
            v.add("forbidden_key", label)
            for kind in sorted({classify(s) for s in _leaves(value)}):
                v.add(kind, label)
            continue
        if isinstance(value, bool):
            out[key] = value
        elif isinstance(value, int) and 0 <= value <= MAX_META_INT:
            out[key] = value
        elif isinstance(value, str) and value in ENUMS:
            out[key] = value
        else:
            kinds = {classify(s) for s in _leaves(value)} if isinstance(value, (str, list, dict)) else set()
            v.add(sorted(kinds)[0] if kinds else "invalid_value", label)
    return out


def _clean_tools(tools, v: Violations) -> list:
    if tools is None:
        return []
    if not isinstance(tools, list):
        v.add("invalid_value", "tools")
        return []
    out = []
    for value in tools[:32]:
        name = value[5:] if isinstance(value, str) and value.startswith("/api/") else value
        if _identifier_ok(name):
            if value not in out:
                out.append(value)
        else:
            v.add(classify(value) if isinstance(value, str) else "invalid_value", "tools")
    if len(tools) > 32:
        v.add("invalid_value", "tools")
    return out


def sanitize_event(raw, v: Violations):
    """The validated copy of one raw event, or None (counted as dropped). Offending fields are removed, not echoed."""
    if not isinstance(raw, dict):
        v.add("invalid_event", "event")
        v.events_dropped += 1
        v.end_event()
        return None
    ev = {}
    for key, value in raw.items():
        if key not in EVENT_KEYS:
            label = _safe_name(key)
            v.add("forbidden_key", label)
            for kind in sorted({classify(s) for s in _leaves(value)}):
                v.add(kind, label)
    run_id, phase = raw.get("run_id"), raw.get("phase")
    if not isinstance(run_id, str) or not RUN_RE.fullmatch(run_id):
        v.add(classify(run_id) if isinstance(run_id, str) else "invalid_value", "run_id")
        v.events_dropped += 1
        v.end_event()
        return None
    if phase not in PHASES:
        v.add(classify(phase) if isinstance(phase, str) else "invalid_value", "phase")
        v.events_dropped += 1
        v.end_event()
        return None
    ev["run_id"], ev["phase"] = run_id, phase
    for key, rx in (("ts", TS_RE), ("day", DAY_RE)):
        value = raw.get(key)
        if value is None:
            ev[key] = None
        elif isinstance(value, str) and rx.fullmatch(value):
            ev[key] = value
        else:
            ev[key] = None
            v.add(classify(value) if isinstance(value, str) else "invalid_value", key)
    for key in ("flow", "status", "error_code"):
        value = raw.get(key)
        if value is None:
            ev[key] = None
        elif _identifier_ok(value):
            ev[key] = value
        else:
            ev[key] = None
            v.add(classify(value) if isinstance(value, str) else "invalid_value", key)
    ev["tools"] = _clean_tools(raw.get("tools"), v)
    for key in LATENCY_FIELDS:
        value = raw.get(key)
        ev[key] = None if value is None else _number(value, MAX_MS)
        if value is not None and ev[key] is None:
            v.add("invalid_value", key)
    for key in ("cost_provider", "cost_estimated"):
        value = raw.get(key)
        ev[key] = None if value is None else _number(value, 1e9)
        if value is not None and ev[key] is None:
            v.add("invalid_value", key)
    ev["meta"] = _clean_meta(raw.get("meta"), v)
    v.end_event()
    return ev


# --- reading inputs --------------------------------------------------------------------------------------------------
def _real_folder() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "PersonalBB"


def _inside(path: Path, folder: Path) -> bool:
    p = Path(os.path.normcase(str(path.resolve()))).parts
    f = Path(os.path.normcase(str(folder.resolve()))).parts
    return p[:len(f)] == f


def collect_files(inputs) -> list:
    real = _real_folder()
    files = []
    for item in inputs:
        raw = str(item)
        if raw.startswith("\\\\") or _inside(Path(raw), real):
            raise InputError("input refused: the real PersonalBB folder (or a network path) is never read; "
                             "export the JSON from the app and pass that file / entrada recusada")
        path = Path(raw)
        if path.is_dir():
            found = sorted(p for p in path.glob("*.json") if p.is_file())
            if not found:
                raise InputError(f"no .json files in folder: {path.name} / nenhum .json na pasta")
            for p in found:
                if _inside(p, real):
                    raise InputError("input refused: symlink/file inside the real PersonalBB folder / entrada recusada")
            files.extend(found)
        elif path.is_file():
            files.append(path)
        else:
            raise InputError(f"input not found: {path.name} / entrada não encontrada")
    unique, seen = [], set()
    for p in files:
        key = os.path.normcase(str(p.resolve()))
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique


def load_json(path: Path):
    if path.stat().st_size > 128 * 1024 * 1024:
        raise InputError(f"file too large: {path.name}")
    text = path.read_bytes().decode("utf-8-sig", errors="replace")
    if not text.strip():
        raise InputError(f"empty file: {path.name} / arquivo vazio")
    try:
        return json.loads(text)
    except ValueError as exc:
        raise InputError(f"invalid JSON in {path.name}: {type(exc).__name__} / JSON inválido") from None


def _scan_envelope(payload: dict, v: Violations):
    for key, value in payload.items():
        label = "envelope." + _safe_name(key)
        if key not in ENVELOPE_KEYS:
            v.add("forbidden_key", label)
        if key == "events":
            continue
        for s in _leaves(value):
            kind = classify(s, loose=False)
            if kind != "free_text":
                v.add(kind, label)
    v._hit = False  # envelope hits count as violations, not as an affected event


def events_of(payload, v: Violations) -> list:
    """The raw event list of one parsed file: an export bundle (dict with `events`) or a bare list."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        _scan_envelope(payload, v)
        events = payload.get("events")
        if not isinstance(events, list):
            raise InputError("export has no `events` list / exportação sem lista `events`")
        return events
    raise InputError("JSON must be an export object or a list of events / JSON deve ser objeto ou lista")


def _content_key(ev: dict) -> str:
    return json.dumps({k: ev[k] for k in sorted(ev)}, sort_keys=True, separators=(",", ":"))


# --- statistics ------------------------------------------------------------------------------------------------------
def percentile(sorted_values, p):
    if not sorted_values:
        return None
    pos = (len(sorted_values) - 1) * p
    lo, hi = math.floor(pos), math.ceil(pos)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo)


def _num(x):
    if x is None:
        return None
    x = round(float(x), 2)
    return int(x) if x == int(x) else x


def _rate(n, d):
    return None if not d else round(n / d, 4)


def _latency(values) -> dict:
    values = sorted(values)
    return {"n": len(values), "p50": _num(percentile(values, .5)), "p95": _num(percentile(values, .95))}


def _run_outcome(evs: list) -> str:
    phases = {e["phase"] for e in evs}
    metas = [e["meta"] for e in evs]
    finish = [e for e in evs if e["phase"] == "task_finish"]
    if "cancel" in phases or any(m.get("cancelled") is True for m in metas) or any(e["status"] == "cancelled" for e in evs):
        return "cancelled"
    if "error" in phases or any(e["status"] == "error" for e in finish):
        return "error"
    if finish:
        return "partial" if any(m.get("partial") is True for m in metas) else "completed"
    return "incomplete"


OUTCOMES = ("completed", "partial", "error", "cancelled", "incomplete")
TASK_PHASES = frozenset({"task_start", "task_finish", "error", "cancel"})


def _outcome_block(counter: Counter) -> dict:
    total = sum(counter[o] for o in OUTCOMES)
    out = {"task_runs": total}
    for o in OUTCOMES:
        out[o] = counter[o]
    for o in OUTCOMES:
        out[o + "_rate"] = _rate(counter[o], total)
    return out


def _top(counter, n=10) -> list:
    return [{"name": k, "count": c} for k, c in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:n]]


def aggregate(events: list, files_read: int, raw_events: int, duplicates: int, v: Violations) -> dict:
    order = {p: i for i, p in enumerate(PHASES)}
    events = sorted(events, key=lambda e: (e["ts"] or "", order[e["phase"]]))
    runs = {}
    for e in events:
        runs.setdefault(e["run_id"], []).append(e)
    phases = Counter(e["phase"] for e in events)

    overall, by_flow_outcomes, flow_runs, tool_runs = Counter(), {}, Counter(), Counter()
    portfolio_runs = 0
    for evs in runs.values():
        flow = next((e["flow"] for e in evs if e["flow"]), None) or "unknown"
        flow_runs[flow] += 1
        for tool in {t for e in evs for t in e["tools"]}:
            tool_runs[tool] += 1
        if any(e["meta"].get("allow_portfolio_used") is True for e in evs):
            portfolio_runs += 1
        if any(e["phase"] in TASK_PHASES for e in evs):
            outcome = _run_outcome(evs)
            overall[outcome] += 1
            by_flow_outcomes.setdefault(flow, Counter())[outcome] += 1

    latency = {f: _latency([e[f] for e in events if e[f] is not None]) for f in LATENCY_FIELDS}

    onboarding_events = [e for e in events if e["phase"].startswith("onboarding_")]
    steps = Counter()
    for e in events:
        if e["phase"] == "onboarding_step":
            step = e["meta"].get("onboarding_step", e["meta"].get("step"))
            if isinstance(step, int) and not isinstance(step, bool):
                steps[step] += 1
    mode_name = {"auto": "public_demo", "manual": "manual_keys"}
    modes, done_modes = Counter(), Counter()
    for e in onboarding_events:
        m = mode_name.get(e["meta"].get("mode"), "unknown")
        modes[m] += 1
        if e["phase"] == "onboarding_done":
            done_modes[m] += 1
    done, dismissed = phases["onboarding_done"], phases["onboarding_dismissed"]
    onboarding = {"step_events": phases["onboarding_step"],
                  "by_step": {str(s): steps[s] for s in (1, 2, 3)},
                  "other_steps": sum(c for s, c in steps.items() if s not in (1, 2, 3)),
                  "done": done, "dismissed": dismissed,
                  "completion_rate": _rate(done, done + dismissed),
                  "mode_counts": {k: modes[k] for k in ("public_demo", "manual_keys", "unknown")},
                  "done_mode_counts": {k: done_modes[k] for k in ("public_demo", "manual_keys", "unknown")}}

    def conflicts(phase):
        return sum(1 for e in events if e["phase"] == phase and e["meta"].get("conflict") is True)
    ws_phases = ("create", "edit", "restore", "undo")
    ws = {p: phases["workspace_" + p] for p in ws_phases}
    ws_total = sum(ws.values())
    ws_conflicts = sum(conflicts("workspace_" + p) for p in ws_phases)
    undo_ok = ws["undo"] - conflicts("workspace_undo")
    restore_ok = ws["restore"] - conflicts("workspace_restore")
    workspace = {**ws, "total": ws_total, "conflicts": ws_conflicts, "conflict_rate": _rate(ws_conflicts, ws_total),
                 "undo_recovery_rate": _rate(undo_ok, ws["undo"]), "restore_recovery_rate": _rate(restore_ok, ws["restore"])}

    outcome_block = _outcome_block(overall)
    errors = Counter(e["error_code"] for e in events if e["error_code"])
    report = {
        "schema": "personalbb.pilot-report/1",
        "inputs": {"files": files_read, "events_read": raw_events, "events_duplicate": duplicates,
                   "events_valid": len(events), "events_dropped": v.events_dropped, "runs": len(runs)},
        "tasks": {"overall": outcome_block,
                  "by_flow": {f: _outcome_block(by_flow_outcomes[f]) for f in sorted(by_flow_outcomes)}},
        "latency_ms": latency,
        "onboarding": onboarding,
        "workspace": workspace,
        "portfolio_opt_in": {"runs": portfolio_runs, "share_of_runs": _rate(portfolio_runs, len(runs))},
        "top_flows": _top(flow_runs),
        "top_tools": _top(tool_runs),
        "top_error_codes": _top(errors),
        "cost": {"provider_total": _num(sum(e["cost_provider"] or 0 for e in events)),
                 "estimated_total": _num(sum(e["cost_estimated"] or 0 for e in events))},
        "privacy_violations": v.as_dict(),
    }
    report["gates"] = evaluate_gates(report)
    return report


def evaluate_gates(report: dict) -> dict:
    o = report["tasks"]["overall"]
    values = {"completion_rate": o["completed_rate"], "error_rate": o["error_rate"],
              "render_p95_ms": report["latency_ms"]["render_ms"]["p95"],
              "data_p95_ms": report["latency_ms"]["data_ms"]["p95"],
              "conflict_rate": report["workspace"]["conflict_rate"],
              "undo_recovery_rate": report["workspace"]["undo_recovery_rate"],
              "onboarding_completion_rate": report["onboarding"]["completion_rate"],
              "privacy_violations": report["privacy_violations"]["total"]}
    enough = {"completion_rate": o["task_runs"] >= MIN_TASK_RUNS, "error_rate": o["task_runs"] >= MIN_TASK_RUNS,
              "onboarding_completion_rate":
                  report["onboarding"]["done"] + report["onboarding"]["dismissed"] >= MIN_ONBOARDING_CLOSED}
    items, verdict = [], "go"
    for gid, label, op, threshold, mandatory in GATES:
        value = values[gid]
        if value is None or not enough.get(gid, True):
            status = "insufficient_data"
        else:
            ok = {">=": value >= threshold, "<=": value <= threshold, "==": value == threshold}[op]
            status = "pass" if ok else "fail"
        items.append({"id": gid, "label": label, "value": value, "op": op, "threshold": threshold,
                      "mandatory": mandatory, "status": status})
        if status == "fail":
            verdict = "no-go"
        elif status == "insufficient_data" and mandatory and verdict == "go":
            verdict = "insufficient-data"
    return {"verdict": verdict, "min_task_runs": MIN_TASK_RUNS, "items": items}


# --- building the report from files ----------------------------------------------------------------------------------
def build_report(inputs) -> dict:
    files = collect_files(inputs)
    v = Violations()
    kept, seen_max, raw_total, usable = [], Counter(), 0, 0
    for path in files:
        raw_events = events_of(load_json(path), v)
        usable += 1
        raw_total += len(raw_events)
        local = Counter()
        for raw in raw_events:
            ev = sanitize_event(raw, v)
            if ev is None:
                continue
            key = _content_key(ev)
            local[key] += 1
            # an identical event already seen in an earlier (overlapping) export is the same event; two identical
            # events inside ONE file (same second) are two events: keep the larger multiplicity seen in any file
            if local[key] > seen_max[key]:
                seen_max[key] = local[key]
                kept.append(ev)
    duplicates = raw_total - v.events_dropped - len(kept)
    return aggregate(kept, usable, raw_total, duplicates, v)


# --- rendering -------------------------------------------------------------------------------------------------------
def _pct(x):
    return "n/a" if x is None else f"{x * 100:.1f}%"


def _val(x):
    return "n/a" if x is None else str(x)


def render_md(r: dict) -> str:
    i, o = r["inputs"], r["tasks"]["overall"]
    L = ["# Pilot report / Relatório do piloto", "",
         "Local aggregate of exported task telemetry. No prompts, answers, tickers, keys or account data are in it. / "
         "Agregado local da telemetria exportada; sem conteúdo do usuário.", "",
         f"**Verdict / Veredito:** `{r['gates']['verdict']}`", "",
         "## Inputs / Entradas", "",
         "| Item | Count |", "|---|---:|",
         f"| Files / Arquivos | {i['files']} |", f"| Events read / Eventos lidos | {i['events_read']} |",
         f"| Duplicates / Duplicados | {i['events_duplicate']} |", f"| Valid events / Válidos | {i['events_valid']} |",
         f"| Dropped / Descartados | {i['events_dropped']} |", f"| Distinct runs / Execuções | {i['runs']} |", "",
         "## Go / No-Go gates", "",
         "| Gate | Value | Threshold | Status |", "|---|---:|---:|---|"]
    for g in r["gates"]["items"]:
        value = _pct(g["value"]) if g["id"].endswith("_rate") else _val(g["value"])
        thr = f"{g['op']} {_pct(g['threshold'])}" if g["id"].endswith("_rate") else f"{g['op']} {g['threshold']}"
        L.append(f"| {g['label']} | {value} | {thr} | {g['status']} |")
    L += ["", f"Rate gates need at least {r['gates']['min_task_runs']} task runs (onboarding: {MIN_ONBOARDING_CLOSED} "
          "closed flows). / Taxas exigem amostra mínima.", "",
          "## Tasks / Tarefas", "",
          "| Flow | Runs | Completed | Partial | Error | Cancelled | Incomplete |", "|---|---:|---:|---:|---:|---:|---:|"]
    blocks = [("**all**", o)] + [(f, b) for f, b in r["tasks"]["by_flow"].items()]
    for name, b in blocks:
        L.append(f"| {name} | {b['task_runs']} | {b['completed']} ({_pct(b['completed_rate'])}) | "
                 f"{b['partial']} ({_pct(b['partial_rate'])}) | {b['error']} ({_pct(b['error_rate'])}) | "
                 f"{b['cancelled']} ({_pct(b['cancelled_rate'])}) | {b['incomplete']} ({_pct(b['incomplete_rate'])}) |")
    L += ["", "## Latency / Latência (ms)", "", "| Field | n | p50 | p95 |", "|---|---:|---:|---:|"]
    for f in LATENCY_FIELDS:
        s = r["latency_ms"][f]
        L.append(f"| {f} | {s['n']} | {_val(s['p50'])} | {_val(s['p95'])} |")
    ob = r["onboarding"]
    L += ["", "## Onboarding", "", "| Item | Count |", "|---|---:|",
          *[f"| Step {s} | {ob['by_step'][s]} |" for s in ("1", "2", "3")],
          f"| Done / Concluído | {ob['done']} |", f"| Dismissed / Dispensado | {ob['dismissed']} |",
          f"| Completion rate | {_pct(ob['completion_rate'])} |",
          f"| Public/demo mode events | {ob['mode_counts']['public_demo']} |",
          f"| Manual key mode events | {ob['mode_counts']['manual_keys']} |", ""]
    w = r["workspace"]
    L += ["## Workspace", "", "| Item | Count |", "|---|---:|",
          f"| Create | {w['create']} |", f"| Edit | {w['edit']} |", f"| Restore | {w['restore']} |",
          f"| Undo | {w['undo']} |", f"| Conflicts | {w['conflicts']} |",
          f"| Conflict rate | {_pct(w['conflict_rate'])} |", f"| Undo recovery rate | {_pct(w['undo_recovery_rate'])} |",
          f"| Restore recovery rate | {_pct(w['restore_recovery_rate'])} |", ""]
    p = r["portfolio_opt_in"]
    L += ["## Portfolio opt-in", "", f"Runs with `allow_portfolio_used`: {p['runs']} ({_pct(p['share_of_runs'])} of runs)", ""]
    for title, key in (("Top flows", "top_flows"), ("Top tools", "top_tools"), ("Top error codes", "top_error_codes")):
        L += [f"## {title}", ""]
        L += [f"- `{x['name']}`: {x['count']}" for x in r[key]] or ["- none"]
        L.append("")
    pv = r["privacy_violations"]
    L += ["## Privacy gate", "", f"Violations: **{pv['total']}** (events affected {pv['events_affected']}, "
          f"dropped {pv['events_dropped']}). Values are never printed. / Valores nunca são exibidos."]
    for kind, n in pv["by_kind"].items():
        L.append(f"- kind `{kind}`: {n}")
    for field, n in pv["by_field"].items():
        L.append(f"- field `{field}`: {n}")
    return "\n".join(L) + "\n"


def render(report: dict, fmt: str) -> str:
    if fmt == "json":
        return json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    return render_md(report)


def violation_summary(pv: dict) -> str:
    lines = [f"PRIVACY GATE FAILED: {pv['total']} violation(s) in {pv['events_affected']} event(s), "
             f"{pv['events_dropped']} dropped. No report written. / Gate de privacidade falhou."]
    lines += [f"  kind {k}: {n}" for k, n in pv["by_kind"].items()]
    lines += [f"  field {f}: {n}" for f, n in pv["by_field"].items()]
    lines.append("Inspect the export and re-export; offending values are intentionally not shown.")
    return "\n".join(lines)


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Aggregate exported PersonalBB task telemetry (local, opt-in, no upload).")
    ap.add_argument("--input", nargs="+", required=True, metavar="PATH", help="export file(s) or folder(s) of .json")
    ap.add_argument("--format", choices=("json", "md"), default="md")
    ap.add_argument("--strict", action="store_true", help="exit 3 and write nothing when any privacy violation is found")
    ap.add_argument("--output", metavar="FILE", help="write the report here instead of stdout")
    args = ap.parse_args(argv)
    try:
        report = build_report(args.input)
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error: cannot read input ({type(exc).__name__})", file=sys.stderr)
        return 2
    pv = report["privacy_violations"]
    if pv["total"]:
        if args.strict:
            print(violation_summary(pv), file=sys.stderr)
            return 3
        print(f"warning: {pv['total']} privacy violation(s) stripped (see report); do not share the source export. "
              "/ aviso: violações removidas; não compartilhe a exportação original.", file=sys.stderr)
    text = render(report, args.format)
    if args.output:
        raw_out = str(args.output)
        if raw_out.startswith("\\\\") or _inside(Path(raw_out), _real_folder()):
            print("error: output refused (cannot write inside real PersonalBB folder or UNC path) / saída recusada",
                  file=sys.stderr)
            return 2
        try:
            Path(args.output).write_text(text, encoding="utf-8", newline="\n")
        except OSError as exc:
            print(f"error: cannot write output ({type(exc).__name__})", file=sys.stderr)
            return 2
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
