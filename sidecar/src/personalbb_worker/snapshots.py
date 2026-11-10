"""SNAP: reproducible exports — a JSON snapshot of what a panel showed, fingerprinted with SHA-256.

The stored document is canonical JSON (sorted keys, no spaces, UTF-8):
  {"schema": "personalbb.snapshot/1", "fn", "security", "tails", "command", "title", "note",
   "header", "rows", "status": {source, event, published, ingested, base, badge, badgeText},
   "meta", "app_version", "build", "build_info", "execution" | "executions", "created_at"}
`sha256` is the SHA-256 of exactly those bytes, and the JSON download is those bytes, so
`sha256sum snap-12-W.json` (or Get-FileHash) reproduces the fingerprint. GET …/verify recomputes it.
The CSV download is a derived view (metadata in '# ' lines, then the table); it is not what is hashed.
`build` is manifest.build_id() (never null: git commit with "-dirty", the installed bundle's stamp, or "unknown");
`build_info` says where it came from. Two fingerprints, kept apart (C12):
  - document: `sha256` above, the integrity of these bytes;
  - execution: `execution.fingerprint` (`executions[]` when the exported table comes from several answers, e.g. FIN
    BPA + BPP), what is needed to recompute the panel's numbers (manifest.py). The panel sends the manifest(s) its
    exporter declared (View.setExport → body.manifests, each checked against its fingerprint); without any the
    snapshot carries a minimal manifest marked complete=false. Snapshots saved before C12 have neither key.
"""

import csv
import hashlib
import io
import json
import math
import re

from . import __version__, manifest, store
from .docviewer import Raw
from .net import now_iso

SCHEMA = "personalbb.snapshot/1"
MAX_ROWS = 100_000
MAX_COLS = 500
MAX_CELL = 20_000
MAX_BYTES = 25 * 1024 * 1024
MAX_SNAPSHOTS = 5000
STATUS_KEYS = ("source", "event", "published", "ingested", "base", "badge", "badgeText")
FN_RX = re.compile(r"^[A-Z0-9]{1,12}$")
SEC_RX = re.compile(r"^[A-Z0-9][A-Z0-9.\-^:]{0,29}$")


def _db():
    conn = store.db()
    conn.execute("CREATE TABLE IF NOT EXISTS snapshot (id INTEGER PRIMARY KEY AUTOINCREMENT, fn TEXT NOT NULL, security TEXT, "
                 "command TEXT NOT NULL, title TEXT, source TEXT, created_at TEXT NOT NULL, rows INTEGER NOT NULL, cols INTEGER NOT NULL, "
                 "bytes INTEGER NOT NULL, sha256 TEXT NOT NULL, doc TEXT NOT NULL)")
    return conn


def build_id() -> str:
    """Build id of this worker (manifest.build_id: git commit, `-dirty` when the tree had changes; the stamp written
    by package.ps1 in the installed app; else "unknown"). Never None."""
    return manifest.build_id()


MAX_MANIFESTS = 20


def _checked(m) -> dict:
    """One manifest a panel sent: JSON, at most 256 KB, and matching its own fingerprint (else a 400)."""
    if not isinstance(m, dict):
        raise ValueError("manifest deve ser um objeto / manifest must be an object")
    try:
        size = len(json.dumps(m, allow_nan=False))
    except TypeError:
        raise ValueError("manifest deve ser JSON / manifest must be JSON") from None
    except ValueError:  # NaN / Infinity: not JSON, and the fingerprint could not be checked
        raise ValueError("manifest com NaN ou Infinito (não é JSON) / manifest contains NaN or Infinity "
                         "(not JSON)") from None
    if size > 262144:
        raise ValueError("manifest grande demais (máx. 256 KB) / manifest too large (max 256 KB)")
    if not manifest.verify(m)["ok"]:
        raise ValueError("manifest não confere com o fingerprint / manifest does not match its fingerprint")
    return m


def execution_manifests(body: dict, fn: str, security, tails, rows: int, cols: int, status: dict) -> dict:
    """{"execution": m} or {"executions": [m, …]}: the manifest(s) the panel's exporter declared (body.manifests;
    body.manifest is accepted for one), each checked against its fingerprint; none → a minimal manifest marked
    complete=false (only the table is reproducible by its hash)."""
    ms = body.get("manifests")
    if ms is None:
        ms = [] if body.get("manifest") is None else [body["manifest"]]
    if not isinstance(ms, list) or len(ms) > MAX_MANIFESTS:
        raise ValueError(f"manifests deve ser uma lista de até {MAX_MANIFESTS} / manifests must be a list of up to "
                         f"{MAX_MANIFESTS}")
    ms = [_checked(m) for m in ms]
    if len(ms) > 1:
        return {"executions": ms}
    if ms:
        return {"execution": ms[0]}
    out = manifest.execution(f"snapshot:{fn}", module="ui", params={"fn": fn, "security": security, "tails": tails},
                             inputs=[], coverage={"rows": rows, "cols": cols, **{k: status[k] for k in ("source", "ingested")
                                                                                if k in status}})
    out["complete"] = False
    out["note"] = ("o painel não declarou o manifesto do cálculo: só a tabela é reprodutível pelo hash / the panel "
                   "declared no calculation manifest: only the table is reproducible by its hash")
    return {"execution": out}


def canonical(doc: dict) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def _text(v, n: int, what: str) -> str | None:
    if v is None or v == "":
        return None
    if not isinstance(v, (str, int, float)) or isinstance(v, bool):
        raise ValueError(f"{what} deve ser texto / {what} must be text")
    return str(v)[:n]


def _cell(v):
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, str):
        if len(v) > MAX_CELL:
            raise ValueError(f"célula com mais de {MAX_CELL} caracteres / cell longer than {MAX_CELL} characters")
        return v
    raise ValueError("células devem ser texto, número, booleano ou nulo / cells must be text, number, boolean or null")


def build_doc(body) -> dict:
    """Validate a POST body and return the snapshot document (without created_at/sha)."""
    if not isinstance(body, dict):
        raise ValueError("corpo deve ser um objeto JSON / body must be a JSON object")
    fn = str(body.get("fn") or "").strip().upper()
    if not FN_RX.match(fn):
        raise ValueError("fn inválida / invalid fn")
    security = (str(body.get("security") or "").strip().upper()) or None
    if security and not SEC_RX.match(security):
        raise ValueError("security inválido / invalid security")
    tails = body.get("tails") or []
    if not isinstance(tails, list) or len(tails) > 30 or not all(isinstance(x, str) and len(x) <= 80 for x in tails):
        raise ValueError("tails deve ser uma lista de até 30 textos / tails must be a list of up to 30 strings")
    header = body.get("header")
    if not isinstance(header, list) or not 1 <= len(header) <= MAX_COLS:
        raise ValueError(f"header deve ter de 1 a {MAX_COLS} colunas / header must have 1-{MAX_COLS} columns")
    header = [_text(h, 200, "header") or "" for h in header]
    rows = body.get("rows")
    if not isinstance(rows, list) or len(rows) > MAX_ROWS:
        raise ValueError(f"rows deve ser uma lista de até {MAX_ROWS} linhas / rows must be a list of up to {MAX_ROWS} rows")
    clean_rows = []
    for r in rows:
        if not isinstance(r, list) or len(r) != len(header):
            raise ValueError("cada linha deve ser uma lista do tamanho do header / each row must be a list as long as the header")
        clean_rows.append([_cell(c) for c in r])
    status = body.get("status") or {}
    if not isinstance(status, dict):
        raise ValueError("status deve ser um objeto / status must be an object")
    status = {k: _text(status.get(k), 500, k) for k in STATUS_KEYS if status.get(k) not in (None, "")}
    meta = body.get("meta") or {}
    if not isinstance(meta, dict):
        raise ValueError("meta deve ser um objeto / meta must be an object")
    try:
        if len(json.dumps(meta, allow_nan=False)) > 65536:
            raise ValueError("meta grande demais (máx. 64 KB) / meta too large (max 64 KB)")
    except TypeError:
        raise ValueError("meta deve ser JSON / meta must be JSON") from None
    command = " ".join(x for x in [security or "", fn, *tails] if x)
    return {"schema": SCHEMA, "fn": fn, "security": security, "tails": tails, "command": command,
            "title": _text(body.get("title"), 200, "title"), "note": _text(body.get("note"), 1000, "note"),
            "header": header, "rows": clean_rows, "status": status, "meta": meta,
            "app_version": __version__, "client_version": _text(body.get("client_version"), 40, "client_version"),
            "build": build_id(), "build_info": manifest.provenance(),
            **execution_manifests(body, fn, security, tails, len(clean_rows), len(header), status)}


def save(body) -> dict:
    doc = build_doc(body)
    doc["created_at"] = now_iso()
    raw = canonical(doc)
    if len(raw) > MAX_BYTES:
        raise ValueError(f"snapshot grande demais ({len(raw) // 1_048_576} MB; máx. {MAX_BYTES // 1_048_576} MB) / snapshot too large")
    conn = _db()
    if store.one("SELECT COUNT(*) AS n FROM snapshot")["n"] >= MAX_SNAPSHOTS:
        raise ValueError(f"limite de {MAX_SNAPSHOTS} snapshots — exclua antigos em SNAP / at most {MAX_SNAPSHOTS} snapshots")
    sha = hashlib.sha256(raw).hexdigest()
    with conn:
        cur = conn.execute("INSERT INTO snapshot(fn, security, command, title, source, created_at, rows, cols, bytes, sha256, doc) "
                           "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                           (doc["fn"], doc["security"], doc["command"], doc["title"], doc["status"].get("source"), doc["created_at"],
                            len(doc["rows"]), len(doc["header"]), len(raw), sha, raw.decode("utf-8")))
    return {"ok": True, "id": cur.lastrowid, "sha256": sha, "bytes": len(raw), "created_at": doc["created_at"], "command": doc["command"]}


def _row(sid) -> dict:
    _db()
    row = store.one("SELECT * FROM snapshot WHERE id=?", (int(sid),))
    if not row:
        raise LookupError(f"snapshot {sid} não existe / snapshot {sid} not found")
    return row


def _meta(r: dict) -> dict:
    return {k: r[k] for k in ("id", "fn", "security", "command", "title", "source", "created_at", "rows", "cols", "bytes", "sha256")}


def listing() -> dict:
    _db()
    items = [_meta(r) for r in store.rows("SELECT id, fn, security, command, title, source, created_at, rows, cols, bytes, sha256 "
                                          "FROM snapshot ORDER BY id DESC")]
    return {"items": items, "total_bytes": sum(i["bytes"] for i in items), "schema": SCHEMA, "app_version": __version__,
            "build": build_id()}


def verify(r: dict) -> dict:
    """Document integrity (SHA-256 of the stored bytes) and, when the document carries one, the execution
    manifest's own fingerprint (manifest.verify). ok = the bytes match (the manifest check is reported apart)."""
    raw = r["doc"].encode("utf-8")
    sha = hashlib.sha256(raw).hexdigest()
    out = {"id": r["id"], "sha256": r["sha256"], "recomputed": sha, "ok": sha == r["sha256"], "bytes": len(raw)}
    try:
        doc = json.loads(raw)
        ex, exs = doc.get("execution"), doc.get("executions")
    except (ValueError, AttributeError):
        ex = exs = None
    if ex is not None:
        out["execution"] = manifest.verify(ex)
    if isinstance(exs, list):
        out["executions"] = [manifest.verify(m) for m in exs]
    return out


def h_list(q):
    return listing()


def h_one(q, sid):
    r = _row(sid)
    return {**_meta(r), "document": json.loads(r["doc"]), "verify": verify(r)}


def h_verify(q, sid):
    return verify(_row(sid))


def to_csv(doc: dict, r: dict) -> bytes:
    buf = io.StringIO()
    st = doc.get("status") or {}
    meta = [f"PersonalBB snapshot {r['id']} · {doc['command']}", f"created_at {doc['created_at']}", f"sha256 {r['sha256']} (JSON document)",
            f"app_version {doc.get('app_version')}" + (f" · build {doc['build']}" if doc.get("build") else "")]
    meta += [f"{k} {st[k]}" for k in STATUS_KEYS if st.get(k)]
    for m in meta:
        buf.write(f"# {m}\r\n")
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(doc["header"])
    w.writerows(doc["rows"])
    return ("﻿" + buf.getvalue()).encode("utf-8")


def h_download(q, sid, fmt):
    r = _row(sid)
    name = f"snap-{r['id']}-{r['fn']}-{r['created_at'][:10]}.{fmt}"
    headers = {"Content-Disposition": f'attachment; filename="{name}"', "X-Content-SHA256": r["sha256"], "Cache-Control": "no-store"}
    if fmt == "json":
        return Raw(r["doc"].encode("utf-8"), "application/json; charset=utf-8", headers)
    return Raw(to_csv(json.loads(r["doc"]), r), "text/csv; charset=utf-8", headers)


def delete(ids) -> dict:
    if not isinstance(ids, list):
        raise ValueError("ids deve ser uma lista / ids must be a list")
    clean = [int(i) for i in ids if (isinstance(i, int) and not isinstance(i, bool)) or (isinstance(i, str) and i.isdigit())][:5000]
    conn = _db()
    with conn:
        n = conn.execute(f"DELETE FROM snapshot WHERE id IN ({','.join('?' * len(clean))})", clean).rowcount if clean else 0
    return {"ok": True, "deleted": n}


ROUTES_GET = [
    (r"^/api/snapshots$", h_list),
    (r"^/api/snapshots/(\d+)$", h_one),
    (r"^/api/snapshots/(\d+)/verify$", h_verify),
    (r"^/api/snapshots/(\d+)\.(json|csv)$", h_download),
]
ROUTES_POST = [
    (r"^/api/snapshot$", save),
    (r"^/api/snapshots/delete$", lambda body: delete(body.get("ids"))),
]
