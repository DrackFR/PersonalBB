"""Personal data in the account: encrypted off-site backup and one-machine-at-a-time sync (docs/cloud-sync.md).

What travels: only what the user wrote (SYNC_TABLES, KV_KEYS, the strategy files in STATE_DIR/algos, the RMS
attachment files in STATE_DIR/rms/files — chunked, within BIN_BUDGET, see BIN_DIR). Market data,
caches and indexes stay on each computer and rebuild themselves. Every catalogued table is classified here; an
unclassified PERSONAL or NEVER table fails test_cloudsync (PUBLIC tables are public data and always stay local).

  * Snapshot: each table is cut into pages (rows in rowid / primary-key order, at most PAGE_ROWS rows or PAGE_BYTES
    of JSON). A page's id is a keyed hash of its content (HMAC under the data key), so an unchanged page has the same
    id in every snapshot and is uploaded once; the server cannot compute or confirm ids. A version is an encrypted
    manifest listing the tables, their columns and DDL, and the page ids.
  * Encryption: the construction of vault.py (HMAC-SHA256 keystream + HMAC-SHA256 tag over version, label, nonce and
    ciphertext; standard library only) under subkeys of a random 32-byte data key. Pages are zlib-compressed first.
    Every page is checked on download: its tag, then its id recomputed from the content.
  * Data key: made once per account, kept on each computer (secure store, CLOUD_DATA_KEY) and in the account vault as
    the hidden item VAULT_DATA_KEY, encrypted with the vault key — so a password change re-encrypts it with the vault
    in the same server call (vault.rekey). Optionally also under a recovery code the user writes down (for a lost
    computer AND a password reset by an administrator, when the vault cannot be opened any more). The server keeps a
    tag of the key (key_check) and refuses nothing, but a computer with another key stops instead of mixing data.
  * Sync, for one computer at a time: the server keeps a head version. This computer remembers the version its data
    was last equal to (base) and a digest of its data then. Every TICK_S: if the account moved on and this computer
    did not change anything, the account version is applied here; if this computer changed and the account did not,
    a new version is uploaded (once the data stopped changing for one tick, or after PUSH_AFTER_S); if both changed,
    nothing happens until the user chooses (resolve "local" / "remote"). Nothing is lost either way: the side not
    kept is stored as a "side" version (kept 30 days) and a plain copy goes to STATE_DIR/backups/cloud/.
  * Backup history: every upload is a version; the server keeps the head, the 5 newest, one per day for 14 days and
    one per month for 6 months (pbb.data_retain), within 150 MB per account.
  * Off until the user turns it on (POST /api/cloud/enable), per computer; only while signed in with the vault key on
    this computer. The database file is bound to the first account that turns it on (cloud:owner): another account
    signed in on the same Windows user never uploads this one's ledger.

Routes: GET /api/cloud/status; POST /api/cloud/{enable,disable,sync,backup,resolve,restore,recovery,recovery/remove,
recover,purge}.
"""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets as _random
import sqlite3
import threading
import time
import zlib
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, config, secrets, store
from .net import SourceError

# ------------------------------------------------------------------ what travels

# The user's own tables. Their rows are replaced as a whole when a version is applied.
SYNC_TABLES = (
    "ledger_txn",                                    # store: the ledger
    "thesis", "thesis_review",                       # THES
    "decision",                                      # DECJ
    "dcf_case", "plan_case", "cix_def",              # saved DCF cases, PLAN cases, CIX definitions
    "opt_task",                                      # POPT saved optimisation tasks
    "chart_drawing",                                 # chart drawings
    "paper_order",                                   # paper trading
    "alert_watch", "alert_item",                     # ALRT watch list and its log (read / hidden marks)
    "salt_rule", "salt_trigger",                     # SALT rules and what they fired
    "monitor_formula",                               # W formula columns
    "air_watch", "ivhist_watch",                     # AIR and HIVG watch lists
    "news_source_state",                             # NEWS sources turned on/off
    "snapshot",                                      # SNAP saved snapshots
    "routine",                                       # routines (scripts)
    "ai_conv", "ai_memory", "ai_usage",              # ASK conversations, memory, spending (monthly budget)
    "ai_panel", "ai_panel_version", "ai_report", "ai_debate", "ai_inbox", "ai_schedule",
    # RMS research (docs/rms.md): notes, versions, comments, UD_* fields and their history, KPI log, saved searches.
    # rms_attachment rows carry metadata + extracted text; the files themselves travel as BIN_DIR chunks (newest
    # first, within BIN_BUDGET). rms_fts stays local and follows the rows (rms.ensure_index).
    "rms_doc", "rms_doc_ticker", "rms_doc_version", "rms_attachment", "rms_comment",
    "rms_field_def", "rms_field_value", "rms_kpi", "rms_search",
    # ALOC model portfolios (allocation.py): models, sleeves, members, the user's position tags, target history
    "alloc_model", "alloc_sleeve", "alloc_member", "alloc_tag", "alloc_target_log",
    "regs_sub",                                      # REGS saved subscriptions
)

# Personal or private tables that stay on this computer, and why. PUBLIC tables (ai_exposure) always stay.
LOCAL_TABLES = {
    "air_track": "posições gravadas por este computador (refeitas pelo AIR)",
    "bi_feed_state": "estado de coleta dos feeds do BI neste computador (ETag, última leitura; o liga/desliga de cada feed fica local)",
    "regs_feed_state": "estado de coleta dos feeds do REGS neste computador (ETag, última leitura, marca d'água dos espelhos do BI; o liga/desliga de cada feed fica local)",
    "ivhist_b3": "dados de mercado capturados por este computador",
    "brapi_ticker_cache": "cache de respostas públicas da brapi (tickers/resolve, cobertura, dicionário), refeito sob demanda",
    "nse_pdoc": "índice de busca, refeito a partir do log do ALRT",
    "nse_pfts": "índice de busca, refeito a partir do log do ALRT",
    "nse_state": "estado do índice de busca",
    "ai_workflow": "sincronizado pelas preferências da conta (pbb.askwf)",
    "ai_reservation": "reservas de orçamento em andamento",
    "ai_task_event": "rastreamento de diagnóstico",
    "hermes_brief": "entregas diárias deste computador",
    "brief_edition": "edições do BRIEF montadas por este computador (refeitas a partir das notícias)",
    "datawire_story": "matérias do Fio de dados geradas por este computador a partir de dados públicos",
    "datawire_state": "estado dos geradores do Fio de dados neste computador",
    "routine_run": "histórico de execuções deste computador",
    "kv_access": "estatística do cache",
    "brapi_opt_hist_usage": "cota do provedor neste computador",
    "kv": "só as chaves de KV_KEYS viajam",
    "schema_capability": "metadados do esquema",
    "rms_fts": "índice de busca do RMS, refeito a partir de rms_doc (rms.ensure_index)",
    "rms_quant_snap": "notas quantitativas derivadas, registradas pelas montagens deste computador (variação 1M)",
    # ALTD: 8-K KPIs (refeitos sob demanda) com as entradas manuais e o consenso capturado por este computador; as
    # coletas diárias de apps, rankings e lojas também são deste computador
    "altd_kpi": "KPIs lidos dos 8-K (refeitos sob demanda) e entradas manuais do ALTD neste computador",
    "altd_consensus": "consenso capturado por este computador (ALTD) e entradas manuais",
    "altd_app_rank": "paradas de apps capturadas por este computador (ALTD)",
    "altd_app_stat": "contadores de apps capturados por este computador (ALTD)",
    "altd_web_rank": "rankings Tranco capturados por este computador (ALTD)",
    "altd_store_count": "contagens do All the Places capturadas por este computador (ALTD)",
    "altd_atp_run": "execuções do All the Places lidas por este computador (ALTD)",
}

KV_KEYS = ("geqs:saved", "hermes:settings", "ai:watch")  # saved GEQS screens, HERMES and AI-watch settings
FILE_DIRS = ("algos",)                                     # under STATE_DIR: the user's ALGO strategies (*.py)
FILE_SKIP = ("AlgorithmImports.py", "_AlgorithmImports_shim.py")  # written by lean.catalogue.user_dir itself
FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\.py\Z")
# Binary files, in chunks: the RMS attachment store (STATE_DIR/rms/files/<sha256 of the bytes>). Only files an
# rms_attachment row points to travel, newest attachment first, within BIN_BUDGET per version (an unchanged file keeps
# its chunk ids, so it is uploaded once); the rest stays on the computer that has it. Applying a version only adds
# files (checked against their name's sha256) and never deletes one: a file left out for size is not a deleted file.
BIN_DIR = "rms/files"
BIN_RE = re.compile(r"^[0-9a-f]{64}\Z")
BIN_CHUNK = 2 * 1024 * 1024       # raw bytes per page: sealed ≈ 2.7 MB, under PUT_BYTES and the server's 8 MB per call
BIN_BUDGET = 64 * 1024 * 1024     # raw attachment bytes per version (the account keeps 150 MB with history)

PAGE_ROWS = 1000
PAGE_BYTES = 192 * 1024
TICK_S = 60
FIRST_TICK_S = 3
PUSH_AFTER_S = 5 * 60    # a computer that keeps changing still uploads this often
VAULT_CHECK_S = 3600     # how often the vault copy of the data key is checked (a vault reset drops it)
PUT_BATCH = 48           # blobs per upload call (server: 64, 8 MB)
PUT_BYTES = 6 * 1024 * 1024
GET_BATCH = 48           # blobs per download call (server: 64)
LOCAL_KEEP = 10          # plain copies kept in STATE_DIR/backups/cloud
FORMAT = 1

_SFX = os.environ.get("PERSONALBB_SESSION_SUFFIX", "")
KEY_SECRET = f"CLOUD_DATA_KEY{_SFX}"
VAULT_ITEM = "VAULT_DATA_KEY"   # vault.LOCAL_ONLY prefix: never listed or served as a connector key
OWNER_KV = "cloud:owner"
_lock = threading.RLock()
_poller = {"started": False}
_mem: dict = {}  # per username: last server answer and the previous tick's digest (not persisted)


class Off(Exception):
    """Sync cannot run here: `reason` is disabled / isolated / signed_out / locked / off / owner / need_key."""

    def __init__(self, reason: str, message: str = ""):
        super().__init__(message or reason)
        self.reason, self.message = reason, message


# ------------------------------------------------------------------ crypto

def _sub(dk: bytes, label: str) -> bytes:
    return hmac.new(dk, b"pbbdata|" + label.encode(), hashlib.sha256).digest()


def key_check(dk: bytes) -> str:
    return base64.urlsafe_b64encode(_sub(dk, "check")[:24]).decode()


def blob_id(dk: bytes, plain: bytes) -> str:
    return hmac.new(_sub(dk, "id"), plain, hashlib.sha256).hexdigest()[:32]


_LABEL_RE = re.compile(r"^[a-z0-9-]{1,64}\Z")


def _keystream(key: bytes, nonce: bytes, n: int) -> bytes:
    base = hmac.new(key, digestmod=hashlib.sha256)
    out = bytearray()
    i = 0
    while len(out) < n:
        h = base.copy()
        h.update(nonce + i.to_bytes(8, "big"))
        out += h.digest()
        i += 1
    return bytes(out[:n])


def _xor(a: bytes, b: bytes) -> bytes:
    return (int.from_bytes(a, "big") ^ int.from_bytes(b, "big")).to_bytes(len(a), "big") if a else b""


def _tag(dk: bytes, label: str, nonce: bytes, ct: bytes) -> bytes:
    if not _LABEL_RE.match(label):
        raise ValueError(f"rótulo inválido: {label!r}")
    return hmac.new(_sub(dk, "mac"), b"d1|" + label.encode() + b"|" + nonce + ct, hashlib.sha256).digest()


def seal(dk: bytes, label: str, plain: bytes) -> str:
    nonce = os.urandom(16)
    ct = _xor(plain, _keystream(_sub(dk, "enc"), nonce, len(plain)))
    return "d1." + base64.urlsafe_b64encode(nonce + ct + _tag(dk, label, nonce, ct)).decode()


def unseal(dk: bytes, label: str, blob) -> bytes:
    """The plaintext, or ValueError (a blob of the wrong type, label or key: the server's answer is not trusted)."""
    if not isinstance(blob, str) or not blob.startswith("d1."):
        raise ValueError(f"{label}: bloco cifrado inválido / invalid encrypted block")
    try:
        raw = base64.urlsafe_b64decode(blob[3:].encode())
    except ValueError as e:
        raise ValueError(f"{label}: bloco cifrado inválido / invalid encrypted block") from e
    if len(raw) < 48:
        raise ValueError(f"{label}: bloco cifrado inválido / invalid encrypted block")
    nonce, ct, tag = raw[:16], raw[16:-32], raw[-32:]
    if not hmac.compare_digest(tag, _tag(dk, label, nonce, ct)):
        raise ValueError(f"{label}: não confere com a chave dos dados / does not match the data key")
    return _xor(ct, _keystream(_sub(dk, "enc"), nonce, len(ct)))


# Recovery code: 25 Crockford base32 characters (125 bits), shown once in groups of five.
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024, "dklen": 32}


def new_recovery_code() -> str:
    s = "".join(_random.choice(_CROCKFORD) for _ in range(25))
    return "-".join(s[i:i + 5] for i in range(0, 25, 5))


def _norm_code(code: str) -> str:
    c = re.sub(r"[\s-]", "", code or "").upper().replace("O", "0").replace("I", "1").replace("L", "1")
    if len(c) != 25 or any(ch not in _CROCKFORD for ch in c):
        raise ValueError("código de recuperação inválido (25 caracteres) / invalid recovery code (25 characters)")
    return c


def _recovery_key(code: str, username: str) -> bytes:
    salt = f"personalbb-data-recovery|{username.strip().lower()}".encode()
    return hashlib.scrypt(_norm_code(code).encode(), salt=salt, **_SCRYPT)


# ------------------------------------------------------------------ snapshot of this computer's data

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _enc_value(v):
    return {"$b": base64.b64encode(v).decode()} if isinstance(v, (bytes, bytearray, memoryview)) else v


def _dec_value(v):
    if isinstance(v, dict):
        if set(v) == {"$b"} and isinstance(v["$b"], str):
            return base64.b64decode(v["$b"])
        raise ValueError("valor inválido no snapshot / invalid value in the snapshot")
    if v is not None and not isinstance(v, (int, float, str)):
        raise ValueError("valor inválido no snapshot / invalid value in the snapshot")
    return v


def _dumps(doc) -> bytes:
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "surrogatepass")


def _loads(data: bytes):
    return json.loads(data.decode("utf-8", "surrogatepass"))


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _table_info(conn, table: str) -> tuple[list[str], list[str], bool] | None:
    """(columns, DDL statements of the table and its indexes/triggers, without_rowid) or None when absent."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
    if not row:
        return None
    cols = [r[1] for r in conn.execute(f"PRAGMA table_info({_q(table)})").fetchall()]
    ddl = [row[0]] + [r[0] for r in conn.execute(
        "SELECT sql FROM sqlite_master WHERE tbl_name=? AND type IN ('index','trigger') AND sql IS NOT NULL "
        "ORDER BY type, name", (table,)).fetchall()]
    return cols, ddl, bool(re.search(r"\)\s*WITHOUT\s+ROWID\s*$", row[0] or "", re.I))


def _order(conn, table: str, without_rowid: bool) -> str:
    if not without_rowid:
        return "rowid"
    pk = sorted((r[5], r[1]) for r in conn.execute(f"PRAGMA table_info({_q(table)})").fetchall() if r[5])
    return ", ".join(_q(c) for _, c in pk) or "1"


class Snapshot:
    """This computer's data as pages (id -> compressed plaintext) and the manifest describing them."""

    def __init__(self):
        self.pages: dict[str, bytes] = {}
        self.manifest: dict = {"format": FORMAT, "tables": {}, "kv": None, "files": {}}
        self.plain_bytes = 0
        self.bins_skipped = 0  # attachment files left on this computer (over BIN_BUDGET)

    def add(self, dk: bytes, doc) -> str:
        plain = _dumps(doc)
        bid = blob_id(dk, plain)
        if bid not in self.pages:
            self.pages[bid] = zlib.compress(plain, 6)
        self.plain_bytes += len(plain)
        return bid

    def digest(self) -> str:
        m = self.manifest
        core = {"tables": {t: {"cols": v["cols"], "pages": v["pages"]} for t, v in sorted(m["tables"].items())},
                "kv": m["kv"], "files": dict(sorted(m["files"].items()))}
        if m.get("bins"):  # only when there are any: a computer without attachments keeps its earlier digest
            core["bins"] = dict(sorted(m["bins"].items()))
        return hashlib.sha256(_dumps(core)).hexdigest()

    def empty(self) -> bool:
        m = self.manifest
        return not m["kv"] and not m["files"] and not m.get("bins") and not any(t["rows"] for t in m["tables"].values())

    def refs(self) -> list[str]:
        m = self.manifest
        ids = [p for t in m["tables"].values() for p in t["pages"]] + list(m["files"].values()) + _bin_ids(m)
        return sorted(set(ids + ([m["kv"]] if m["kv"] else [])))


def _bin_ids(manifest: dict) -> list:
    return [i for chunks in (manifest.get("bins") or {}).values() if isinstance(chunks, list) for i in chunks]


def _file_roots() -> dict[str, Path]:
    return {d: config.STATE_DIR / d for d in FILE_DIRS}


def collect(dk: bytes) -> Snapshot:
    """Read the user's data in one read transaction (a consistent picture while the worker keeps writing)."""
    snap = Snapshot()
    with closing(store.connect(timeout=30)) as conn:
        conn.execute("BEGIN")
        try:
            for table in SYNC_TABLES:
                info = _table_info(conn, table)
                if info is None:
                    continue
                cols, ddl, without_rowid = info
                entry = {"cols": cols, "ddl": ddl, "pages": [], "rows": 0}
                sel = f"SELECT {', '.join(_q(c) for c in cols)} FROM {_q(table)} ORDER BY {_order(conn, table, without_rowid)}"
                page, size = [], 0
                for r in conn.execute(sel):
                    row = [_enc_value(v) for v in r]
                    page.append(row)
                    size += len(_dumps(row))
                    entry["rows"] += 1
                    if len(page) >= PAGE_ROWS or size >= PAGE_BYTES:
                        entry["pages"].append(snap.add(dk, {"t": table, "c": cols, "r": page}))
                        page, size = [], 0
                if page:
                    entry["pages"].append(snap.add(dk, {"t": table, "c": cols, "r": page}))
                snap.manifest["tables"][table] = entry
            marks = ",".join("?" * len(KV_KEYS))
            kv = {r[0]: r[1] for r in conn.execute(f"SELECT k, v FROM kv WHERE k IN ({marks}) ORDER BY k", KV_KEYS)}
            if kv:
                snap.manifest["kv"] = snap.add(dk, {"kv": kv})
            shas = []  # attachment files the synced rms_attachment rows point to, newest attachment first
            if "rms_attachment" in SYNC_TABLES and conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rms_attachment'").fetchone():
                shas = [r[0] for r in conn.execute("SELECT sha256 FROM rms_attachment GROUP BY sha256 "
                                                   "ORDER BY MAX(id) DESC") if isinstance(r[0], str) and BIN_RE.match(r[0])]
        finally:
            conn.execute("ROLLBACK")
    _collect_bins(dk, snap, shas)
    for name, root in _file_roots().items():
        if not root.is_dir():
            continue
        for p in sorted(root.iterdir()):
            if p.is_file() and FILE_RE.match(p.name) and p.name not in FILE_SKIP:
                try:
                    text = p.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                rel = f"{name}/{p.name}"
                snap.manifest["files"][rel] = snap.add(dk, {"f": rel, "d": text})
    return snap


def _collect_bins(dk: bytes, snap: Snapshot, shas: list) -> None:
    """Attachment files as pages of BIN_CHUNK raw bytes ({"b": rel, "i": part, "n": parts, "d": base64}), newest first
    within BIN_BUDGET; a file that is missing or whose bytes do not match its name is never uploaded."""
    root = config.STATE_DIR / BIN_DIR
    bins, used = {}, 0
    for sha in shas:
        p = root / sha
        try:
            size = p.stat().st_size
        except OSError:
            continue  # not on this computer (attached elsewhere, or deleted)
        if used + size > BIN_BUDGET:
            snap.bins_skipped += 1
            continue
        try:
            data = p.read_bytes()
        except OSError:
            continue
        if hashlib.sha256(data).hexdigest() != sha:
            continue
        rel = f"{BIN_DIR}/{sha}"
        n = max(1, -(-len(data) // BIN_CHUNK))
        bins[rel] = [snap.add(dk, {"b": rel, "i": i, "n": n,
                                   "d": base64.b64encode(data[i * BIN_CHUNK:(i + 1) * BIN_CHUNK]).decode()})
                     for i in range(n)]
        used += size
    if bins:
        snap.manifest["bins"] = bins


# ------------------------------------------------------------------ applying a version here

def _check_compatible(manifest: dict, conn) -> None:
    """Refuse a version written by a newer PersonalBB: a table this one does not sync, or a column it lacks, would be
    dropped here and then from the account at the next upload."""
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT or not isinstance(manifest.get("tables"), dict):
        raise ValueError("versão em formato desconhecido: atualize o PersonalBB / unknown version format: update PersonalBB")
    unknown = [t for t in manifest["tables"] if t not in SYNC_TABLES]
    missing = []
    for table, entry in manifest["tables"].items():
        if table in SYNC_TABLES:
            info = _table_info(conn, table)
            if info is not None:
                missing += [f"{table}.{c}" for c in entry.get("cols") or [] if c not in info[0]]
    if unknown or missing:
        raise ValueError("a versão da conta foi gravada por um PersonalBB mais novo (" + ", ".join(unknown + missing)[:200]
                         + "): atualize este computador / the account version was written by a newer PersonalBB: update this computer")


_DDL_RE = re.compile(r"^\s*CREATE\s+(?:UNIQUE\s+)?(TABLE|INDEX|TRIGGER|VIRTUAL\s+TABLE)\s+(?:IF\s+NOT\s+EXISTS\s+)?", re.I)


def _create_from_ddl(conn, table: str, ddl: list) -> None:
    """A table this computer has not created yet (its module never ran here): made from the version's own DDL."""
    for stmt in ddl or []:
        m = _DDL_RE.match(stmt or "")
        if not m:
            raise ValueError(f"{table}: DDL inválido no snapshot / invalid DDL in the snapshot")
        conn.execute(stmt[:m.end()].rstrip() + (" " if "IF NOT EXISTS" in m.group(0).upper() else " IF NOT EXISTS ")
                     + stmt[m.end():])


def _fetch_pages(rpc, sess: dict, dk: bytes, ids: list[str]) -> dict[str, object]:
    """Download, decrypt and verify pages: tag, then the id recomputed from the content."""
    out = {}
    for i in range(0, len(ids), GET_BATCH):
        want = ids[i:i + GET_BATCH]
        got = {b.get("id"): b.get("body") for b in (rpc("pbb_data_blobs", **sess, p_ids=want) or {}).get("blobs") or []
               if isinstance(b, dict)}
        for bid in want:
            if bid not in got:
                raise ValueError(f"bloco {bid[:8]} ausente na conta / block missing from the account")
            plain = zlib.decompress(unseal(dk, bid, got[bid]))
            if not hmac.compare_digest(blob_id(dk, plain), bid):
                raise ValueError(f"bloco {bid[:8]} não confere / block does not match")
            out[bid] = _loads(plain)
    return out


def _save_local_copy(snap: Snapshot, why: str) -> str | None:
    """A plain copy of this computer's data before it is replaced (STATE_DIR/backups/cloud), newest LOCAL_KEEP kept."""
    if snap.empty():
        return None
    d = config.STATE_DIR / "backups" / "cloud"
    d.mkdir(parents=True, exist_ok=True)
    skip = set(_bin_ids(snap.manifest))  # attachment files stay in place on apply: no copy of their bytes needed here
    pages = {bid: _loads(zlib.decompress(data)) for bid, data in snap.pages.items() if bid not in skip}
    name = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{why}.json.gz"
    import gzip
    with gzip.open(d / name, "wb") as f:
        f.write(_dumps({"format": FORMAT, "why": why, "at": _now_iso(), "manifest": snap.manifest, "pages": pages}))
    for old in sorted(d.glob("*.json.gz"))[:-LOCAL_KEEP]:
        try:
            old.unlink()
        except OSError:
            pass
    return str(d / name)


def apply(manifest: dict, pages: dict[str, object]) -> None:
    """Replace this computer's synced tables, kv keys and files with the version's, in one transaction."""
    if not store.writable():
        raise ValueError("o banco local está somente leitura / the local database is read-only")
    with closing(store.connect(timeout=30, isolation_level=None)) as conn:
        _check_compatible(manifest, conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            for table in SYNC_TABLES:
                entry = manifest["tables"].get(table)
                info = _table_info(conn, table)
                if entry is None:
                    if info is not None:
                        conn.execute(f"DELETE FROM {_q(table)}")
                    continue
                if info is None:
                    _create_from_ddl(conn, table, entry.get("ddl"))
                conn.execute(f"DELETE FROM {_q(table)}")
                for bid in entry.get("pages") or []:
                    page = pages[bid]
                    if not isinstance(page, dict) or page.get("t") != table or not isinstance(page.get("r"), list):
                        raise ValueError(f"{table}: página inválida / invalid page")
                    cols = page.get("c") or []
                    sql = (f"INSERT INTO {_q(table)} ({', '.join(_q(c) for c in cols)}) "
                           f"VALUES ({', '.join('?' * len(cols))})")
                    conn.executemany(sql, ([_dec_value(v) for v in r] for r in page["r"]))
            kv = pages[manifest["kv"]].get("kv") if manifest.get("kv") else {}
            if not isinstance(kv, dict):
                raise ValueError("kv inválido / invalid kv")
            for k in KV_KEYS:
                if isinstance(kv.get(k), str):
                    conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES (?, ?)", (k, kv[k]))
                else:
                    conn.execute("DELETE FROM kv WHERE k=?", (k,))
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    _apply_files(manifest.get("files") or {}, pages)
    _apply_bins(manifest.get("bins") or {}, pages)


def _apply_bins(bins: dict, pages: dict) -> None:
    """Write the version's attachment files this computer lacks, each checked against the sha256 in its name. Nothing
    is deleted (see BIN_DIR)."""
    root = config.STATE_DIR / BIN_DIR
    for rel, chunks in bins.items():
        name, _, sha = str(rel).rpartition("/")
        if name != BIN_DIR or not BIN_RE.match(sha) or not isinstance(chunks, list) or not chunks:
            continue
        target = root / sha
        if target.is_file():
            continue  # content-addressed: the same name is the same bytes
        parts = []
        for i, bid in enumerate(chunks):
            doc = pages.get(bid)
            if not isinstance(doc, dict) or doc.get("b") != rel or doc.get("i") != i or doc.get("n") != len(chunks) \
                    or not isinstance(doc.get("d"), str):
                parts = None
                break
            try:
                parts.append(base64.b64decode(doc["d"].encode(), validate=True))
            except ValueError:
                parts = None
                break
        data = b"".join(parts) if parts is not None else None
        if data is None or hashlib.sha256(data).hexdigest() != sha:
            continue  # not a file this version may write
        root.mkdir(parents=True, exist_ok=True)
        tmp = root / f".{sha}.cloud-{os.getpid()}.tmp"
        tmp.write_bytes(data)
        os.replace(tmp, target)


def _apply_files(files: dict, pages: dict) -> None:
    roots = _file_roots()
    wanted: dict[str, set] = {name: set() for name in roots}
    for rel, bid in files.items():
        name, _, fname = str(rel).partition("/")
        doc = pages.get(bid)
        if name not in roots or not FILE_RE.match(fname) or fname in FILE_SKIP or not isinstance(doc, dict) \
                or doc.get("f") != rel or not isinstance(doc.get("d"), str):
            continue  # not a file this version may write
        root = roots[name]
        root.mkdir(parents=True, exist_ok=True)
        target = root / fname
        wanted[name].add(fname)
        if target.exists() and target.read_text(encoding="utf-8", errors="replace") == doc["d"]:
            continue
        tmp = root / f".{fname}.cloud-{os.getpid()}.tmp"
        tmp.write_text(doc["d"], encoding="utf-8")
        os.replace(tmp, target)
    for name, root in roots.items():
        if root.is_dir():
            for p in root.iterdir():
                if p.is_file() and FILE_RE.match(p.name) and p.name not in FILE_SKIP and p.name not in wanted[name]:
                    try:
                        p.read_text(encoding="utf-8")
                    except (OSError, UnicodeDecodeError):
                        continue  # collect() never read it, so no copy of it exists anywhere: leave it alone
                    p.unlink()


# ------------------------------------------------------------------ account context and local state

def _rpc(fn: str, **params):
    from . import license
    return license.rpc(fn, **params)


REAL_AUTH_HOST = "afspvnkjhddzpspdonhg.supabase.co"  # the accounts project (supabase/README.md)


def _session() -> dict:
    from . import license, vault
    if not vault.enabled():
        raise Off("disabled")
    if secrets.isolated() and REAL_AUTH_HOST in license.AUTH_URL:
        # A dev/test worker holds throwaway data: it must never become (or replace) the user's data in the real
        # account. Isolated runs use the fake accounts server (scripts/fake-auth-server.py, PERSONALBB_AUTH_URL).
        raise Off("isolated", "desativado em perfis dev/test com a conta real: use o servidor de contas falso / "
                              "off in dev/test profiles with the real account: use the fake accounts server")
    user, token = license._session()
    if not user or not token:
        raise Off("signed_out")
    if not vault._master():
        raise Off("locked")
    return {"p_username": user, "p_device": license.device_hash(), "p_token": token}


def _state_key(user: str) -> str:
    return f"cloud:state:{user.strip().lower()}{_SFX}"


def _load_state(user: str) -> dict:
    try:
        st = json.loads(store.kv_get(_state_key(user)) or "{}")
    except ValueError:
        st = {}
    return st if isinstance(st, dict) else {}


def _save_state(user: str, st: dict) -> None:
    store.kv_set(_state_key(user), json.dumps(st))


def _local_key() -> bytes | None:
    v = secrets.read_local(KEY_SECRET)
    try:
        dk = base64.b64decode(v) if v else None
    except ValueError:
        return None
    return dk if dk and len(dk) == 32 else None


def _vault_key(sess: dict) -> tuple[bytes | None, bool]:
    """(data key from the account vault, whether the vault opens with this computer's key)."""
    from . import vault
    master = vault._master()
    payload = _rpc("pbb_vault_get", **sess) or {}
    check = payload.get("check") if isinstance(payload, dict) else None
    if not master or (check and check != vault.check_tag(master)):
        return None, False
    for it in payload.get("items") or []:
        if isinstance(it, dict) and it.get("name") == VAULT_ITEM:
            try:
                dk = base64.b64decode(vault.decrypt(master, VAULT_ITEM, it.get("blob")))
            except ValueError:
                return None, True
            return (dk if len(dk) == 32 else None), True
    return None, True


def _vault_store(sess: dict, dk: bytes) -> None:
    from . import vault
    master = vault._master()
    _rpc("pbb_vault_put", **sess, p_check=vault.check_tag(master),
         p_items=[{"name": VAULT_ITEM, "blob": vault.encrypt(master, VAULT_ITEM, base64.b64encode(dk).decode())}])


def _owner() -> str | None:
    return store.kv_get(OWNER_KV)


# ------------------------------------------------------------------ upload / download

def _upload(sess: dict, dk: bytes, snap: Snapshot, expected, kind: str, label: str | None = None) -> dict:
    refs = snap.refs()
    missing = []
    for i in range(0, len(refs), 8192):
        missing += (_rpc("pbb_data_missing", **sess, p_ids=refs[i:i + 8192]) or {}).get("missing") or []
    batch, size = [], 0
    for bid in missing:
        if bid not in snap.pages:
            continue
        body = seal(dk, bid, snap.pages[bid])
        if batch and (len(batch) >= PUT_BATCH or size + len(body) > PUT_BYTES):
            _rpc("pbb_data_put", **sess, p_blobs=batch)
            batch, size = [], 0
        batch.append({"id": bid, "body": body})
        size += len(body)
    if batch:
        _rpc("pbb_data_put", **sess, p_blobs=batch)
    from . import license
    manifest = {**snap.manifest, "app": __version__, "created": _now_iso(), "device": license.device_label()}
    out = _rpc("pbb_data_commit", **sess, p_expected=expected, p_kind=kind,
               p_manifest=seal(dk, "manifest", zlib.compress(_dumps(manifest), 6)), p_refs=refs,
               p_bytes=snap.plain_bytes, p_label=(label or None) and str(label)[:80])
    return out if isinstance(out, dict) else {}


def _download(sess: dict, dk: bytes, gen: int) -> tuple[dict, dict]:
    v = _rpc("pbb_data_get", **sess, p_gen=gen) or {}
    if v.get("ok") is False or not isinstance(v.get("manifest"), str):
        raise ValueError(f"versão {gen} não encontrada na conta / version {gen} not found in the account")
    manifest = _loads(zlib.decompress(unseal(dk, "manifest", v["manifest"])))
    if not isinstance(manifest, dict):
        raise ValueError("manifesto inválido / invalid manifest")
    bins = manifest.get("bins") or {}
    if not isinstance(bins, dict) or any(not isinstance(c, list) for c in bins.values()):
        raise ValueError("manifesto inválido / invalid manifest")
    ids = sorted({p for t in (manifest.get("tables") or {}).values() for p in (t.get("pages") or [])}
                 | set((manifest.get("files") or {}).values()) | ({manifest["kv"]} if manifest.get("kv") else set())
                 | set(_bin_ids(manifest)))
    if any(not isinstance(i, str) or not re.match(r"^[0-9a-f]{32}\Z", i) for i in ids):
        raise ValueError("manifesto inválido / invalid manifest")
    return manifest, _fetch_pages(_rpc, sess, dk, ids)


def _apply_version(sess, dk, gen: int, st: dict, why: str) -> None:
    manifest, pages = _download(sess, dk, gen)
    before = collect(dk)
    st["last_copy"] = _save_local_copy(before, why)
    apply(manifest, pages)
    _forget_server()
    st.update(base_gen=gen, base_digest=collect(dk).digest(), applied_gen=gen, applied_at=_now_iso(),
              last_pull=_now_iso())


def _forget_server() -> None:
    """The server's answer cached for status is out of date after this computer changed the account."""
    for m in _mem.values():
        m["server"] = None


def _committed(st: dict, out: dict, snap: Snapshot) -> None:
    _forget_server()
    st.update(base_gen=out.get("gen"), base_digest=snap.digest(), last_push=_now_iso(), conflict=None,
              dirty_since=None, files_skipped=snap.bins_skipped)


# ------------------------------------------------------------------ the sync step

def _context(require_on: bool = True) -> tuple[dict, bytes, dict]:
    sess = _session()
    user = sess["p_username"]
    st = _load_state(user)
    if require_on and not st.get("enabled"):
        raise Off("off")
    owner = _owner()
    if require_on and owner and owner.lower() != user.lower():
        raise Off("owner", f"os dados deste computador pertencem à conta {owner} / this computer's data belongs to account {owner}")
    dk = _local_key()
    if dk is None:
        raise Off("need_key", "chave dos dados ausente neste computador: ative de novo / data key missing on this computer: turn it on again")
    return sess, dk, st


def tick(force_push: bool = False, label: str | None = None) -> dict:
    """One sync step (see the module docstring). Returns the status."""
    with _lock:
        try:
            sess, dk, st = _context()
        except Off as e:
            return status(off=e)
        user = sess["p_username"]
        mem = _mem.setdefault(user.lower(), {})
        try:
            server = _rpc("pbb_data_state", **sess) or {}
            mem["server"] = server
            if server.get("key_check") is None:
                _rpc("pbb_data_init", **sess, p_key_check=key_check(dk))
                server = mem["server"] = _rpc("pbb_data_state", **sess) or {}
            if server.get("key_check") != key_check(dk):
                st["error"] = ("a conta usa outra chave de dados: use o código de recuperação ou ative de novo / "
                               "the account uses another data key: use the recovery code or turn it on again")
                st["error_code"] = "key_mismatch"
                _save_state(user, st)
                return status()
            _ensure_vault_copy(sess, dk, st)
            head, base = server.get("head"), st.get("base_gen")
            snap = collect(dk)
            digest = snap.digest()
            clean = base is not None and digest == st.get("base_digest")
            if st.get("conflict"):
                st["conflict"]["head"] = head
            elif head is None:
                _push(sess, dk, st, snap, None, "manual" if force_push else "auto", label)
            elif base is None or (base is not None and head < base):
                if snap.empty():
                    _apply_version(sess, dk, head, st, "first-pull")
                else:
                    st["conflict"] = {"kind": "first", "head": head, "at": _now_iso()}
            elif head == base:
                if not clean:
                    stable = mem.get("last_digest") == digest
                    st["dirty_since"] = st.get("dirty_since") or time.time()
                    if force_push or stable or time.time() - st["dirty_since"] >= PUSH_AFTER_S:
                        _push(sess, dk, st, snap, base, "manual" if force_push else "auto", label)
                elif force_push:
                    _push(sess, dk, st, snap, base, "manual", label)
                else:
                    st["dirty_since"] = None  # changed and changed back before an upload
            elif clean:
                _apply_version(sess, dk, head, st, "pull")
            else:
                st["conflict"] = {"kind": "both", "head": head, "at": _now_iso()}
            mem["last_digest"] = digest
            st.update(error=None, error_code=None, last_check=_now_iso())
        except (ValueError, SourceError, OSError, sqlite3.Error, zlib.error) as e:
            st.update(error=str(e)[:300], error_code=getattr(e, "code", None) or "error", last_check=_now_iso())
        _save_state(user, st)
        return status()


def _push(sess, dk, st, snap: Snapshot, expected, kind: str, label=None) -> None:
    out = _upload(sess, dk, snap, expected, kind, label)
    if out.get("ok") is False and out.get("code") == "conflict":
        st["conflict"] = {"kind": "both", "head": out.get("head"), "at": _now_iso()}
        return
    _committed(st, out, snap)


def _ensure_vault_copy(sess, dk, st) -> None:
    """Put the data key back into the account vault when it is missing there (the vault was reset)."""
    if time.time() - st.get("vault_checked", 0) < VAULT_CHECK_S:
        return
    found, opens = _vault_key(sess)
    if opens and found is None:
        _vault_store(sess, dk)
    st["vault_checked"] = time.time()


# ------------------------------------------------------------------ user actions

def enable(force_owner: bool = False) -> dict:
    """Turn on for this computer and the signed-in account. Finds the account's data key (this computer, the vault)
    or makes one when the account has none yet; refuses when the account has data under a key this computer cannot
    get (code need_key: sign in on a computer that has it, or use the recovery code)."""
    with _lock:
        sess = _session()
        user = sess["p_username"]
        owner = _owner()
        if owner and owner.lower() != user.lower() and not force_owner:
            raise Off("owner", f"os dados deste computador pertencem à conta {owner}: confirme para associá-los a {user} / "
                               f"this computer's data belongs to account {owner}: confirm to bind it to {user}")
        server = _rpc("pbb_data_state", **sess) or {}
        dk = _local_key()
        from_vault, opens = _vault_key(sess)
        if server.get("key_check"):
            for cand in (dk, from_vault):
                if cand and key_check(cand) == server["key_check"]:
                    dk = cand
                    break
            else:
                raise Off("need_key", "a conta já tem dados com uma chave que este computador não tem: informe o código de "
                                      "recuperação / the account already has data under a key this computer lacks: enter the recovery code")
        else:
            dk = dk or from_vault or os.urandom(32)
            got = (_rpc("pbb_data_init", **sess, p_key_check=key_check(dk)) or {}).get("key_check")
            if got != key_check(dk):
                again, _ = _vault_key(sess)  # another computer got there first: its key is in the vault by now
                if not again or key_check(again) != got:
                    raise Off("need_key", "outro computador ativou ao mesmo tempo: tente de novo / another computer turned it on at the same time: try again")
                dk = again
        secrets.write_local(KEY_SECRET, base64.b64encode(dk).decode())
        if opens and (from_vault is None or from_vault != dk):
            _vault_store(sess, dk)
        store.kv_set(OWNER_KV, user)
        st = _load_state(user)
        if owner and owner.lower() != user.lower():
            st = {}
        st.update(enabled=True, enabled_at=_now_iso(), vault_checked=time.time() if opens else 0)
        _save_state(user, st)
    start_poller()
    return tick()


def disable() -> dict:
    with _lock:
        sess = _session()
        st = _load_state(sess["p_username"])
        st["enabled"] = False
        _save_state(sess["p_username"], st)
    return status()


def resolve(keep: str) -> dict:
    """End a conflict. "local": this computer's data becomes the account's head. "remote": the account's head is
    applied here, after this computer's data is stored as a side version and as a plain local copy."""
    if keep not in ("local", "remote"):
        raise ValueError("escolha 'local' ou 'remote' / choose 'local' or 'remote'")
    with _lock:
        sess, dk, st = _context()
        server = _rpc("pbb_data_state", **sess) or {}
        head = server.get("head")
        snap = collect(dk)
        if keep == "local":
            out = _upload(sess, dk, snap, head, "manual", "mantido deste computador")
            if out.get("ok") is False:
                raise ValueError(out.get("error") or "conflito / conflict")
            _committed(st, out, snap)
        else:
            if head is None:
                raise ValueError("a conta não tem versão / the account has no version")
            if not snap.empty():
                _upload(sess, dk, snap, None, "side", "deste computador antes de receber a conta")
                _forget_server()
            _apply_version(sess, dk, head, st, "replaced-by-account")
            st.update(conflict=None, dirty_since=None)
        _save_state(sess["p_username"], st)
    return status()


def restore(gen: int) -> dict:
    """Bring back an older version: this computer's data is kept as a side version first, the old version is applied
    here and becomes the account's head (so the other computers follow)."""
    with _lock:
        sess, dk, st = _context()
        server = _rpc("pbb_data_state", **sess) or {}
        snap = collect(dk)
        if not snap.empty():
            _upload(sess, dk, snap, None, "side", "antes de restaurar a versão %d" % gen)
        _apply_version(sess, dk, int(gen), st, f"before-restore-{int(gen)}")
        after = collect(dk)
        out = _upload(sess, dk, after, server.get("head"), "restore", f"restaurada a versão {int(gen)}")
        if out.get("ok") is False:
            raise ValueError(out.get("error") or "conflito / conflict")
        _committed(st, out, after)
        _save_state(sess["p_username"], st)
    return status()


def make_recovery() -> str:
    """A new recovery code (shown once): the data key wrapped under it replaces any earlier one in the account."""
    with _lock:
        sess, dk, _ = _context()
        code = new_recovery_code()
        wrapped = seal(_recovery_key(code, sess["p_username"]), "recovery", dk)
        _rpc("pbb_data_set_recovery", **sess, p_recovery=wrapped)
        return code


def remove_recovery() -> dict:
    with _lock:
        sess, _, _ = _context()
        _rpc("pbb_data_set_recovery", **sess, p_recovery=None)
    return status(refresh=True)


def recover(code: str) -> dict:
    """Get the data key back with the recovery code (this computer has none and the vault cannot give it)."""
    with _lock:
        sess = _session()
        wrapped = (_rpc("pbb_data_recovery", **sess) or {}).get("recovery")
        if not wrapped:
            raise ValueError("a conta não tem código de recuperação / the account has no recovery code")
        try:
            dk = unseal(_recovery_key(code, sess["p_username"]), "recovery", wrapped)
        except ValueError:
            raise ValueError("código de recuperação incorreto / wrong recovery code") from None
        server = _rpc("pbb_data_state", **sess) or {}
        if len(dk) != 32 or server.get("key_check") != key_check(dk):
            raise ValueError("o código abre uma chave antiga, não a da conta / the code opens an old key, not the account's")
        secrets.write_local(KEY_SECRET, base64.b64encode(dk).decode())
        _, opens = _vault_key(sess)
        if opens:
            _vault_store(sess, dk)
    return enable()


def purge() -> dict:
    """Delete the account's personal data (every version) and this computer's key; local data is untouched."""
    with _lock:
        sess = _session()
        _rpc("pbb_data_purge", **sess)
        from . import vault
        master = vault._master()
        _, opens = _vault_key(sess)
        if opens and master:
            _rpc("pbb_vault_put", **sess, p_check=vault.check_tag(master), p_items=[{"name": VAULT_ITEM, "blob": None}])
        secrets.delete_local(KEY_SECRET)
        _save_state(sess["p_username"], {"enabled": False})
        _mem.pop(sess["p_username"].lower(), None)
    return status()


# ------------------------------------------------------------------ status

def _versions(server: dict) -> list[dict]:
    out = []
    for v in server.get("versions") or []:
        if isinstance(v, dict) and isinstance(v.get("gen"), int):
            out.append({k: v.get(k) for k in ("gen", "kind", "created_at", "device", "label", "bytes")})
    return out


def status(off: Off | None = None, refresh: bool = False) -> dict:
    """What the UI shows: on/off and why, the head and this computer's base, a pending conflict, errors, the account's
    versions and quota. Never a key, never data."""
    try:
        sess = _session()
    except Off as e:
        return {"enabled": False, "reason": e.reason, "message": e.message or None}
    user = sess["p_username"]
    st = _load_state(user)
    mem = _mem.setdefault(user.lower(), {})
    if refresh or (st.get("enabled") and not mem.get("server")):
        try:
            mem["server"] = _rpc("pbb_data_state", **sess) or {}
        except (ValueError, SourceError, OSError) as e:
            st["error"] = str(e)[:300]
    server = mem.get("server") or {}
    owner = _owner()
    return {
        "enabled": bool(st.get("enabled")) and off is None,
        "reason": off.reason if off else (None if st.get("enabled") else "off"),
        "message": off.message if off and off.message else None,
        "username": user, "owner": owner, "has_key": _local_key() is not None,
        "head": server.get("head"), "base": st.get("base_gen"), "applied_gen": st.get("applied_gen"),
        "applied_at": st.get("applied_at"), "last_push": st.get("last_push"), "last_pull": st.get("last_pull"),
        "last_check": st.get("last_check"), "conflict": st.get("conflict"), "error": st.get("error"),
        "error_code": st.get("error_code"), "last_copy": st.get("last_copy"),
        "files_skipped": st.get("files_skipped") or 0,  # RMS attachment files over BIN_BUDGET in the last upload
        "recovery": bool(server.get("recovery")), "bytes": server.get("bytes"), "limit": server.get("limit"),
        "versions": _versions(server), "account_has_data": bool(server.get("key_check")),
    }


# ------------------------------------------------------------------ poller

def _loop() -> None:
    time.sleep(FIRST_TICK_S)
    while True:
        try:
            tick()
        except Exception:  # noqa: BLE001 - a background step must never end the loop
            pass
        finally:
            store.close()
        time.sleep(TICK_S)


def start_poller() -> None:
    """Runs only when some account turned it on in this state folder (idempotent; never in fixtures mode, never in
    the unit-test profile, whose tests call tick() themselves)."""
    if config.MODE == "fixtures" or config.PROFILE == "test" or _poller["started"]:
        return
    try:
        if not store.kv_get(OWNER_KV):
            return
    except sqlite3.Error:
        return
    _poller["started"] = True
    threading.Thread(target=_loop, name="cloudsync", daemon=True).start()


# ------------------------------------------------------------------ routes

def _answer(fn):
    try:
        return fn()
    except Off as e:
        return {**status(off=e), "ok": False, "error": e.message or e.reason, "code": e.reason}


def h_status(q):
    return status(refresh=q.get("refresh") == "1")


def h_enable(body):
    return _answer(lambda: enable(bool((body or {}).get("force_owner"))))


def h_disable(body):
    return _answer(disable)


def h_sync(body):
    return _answer(tick)


def h_backup(body):
    return _answer(lambda: tick(force_push=True, label=(body or {}).get("label")))


def h_resolve(body):
    return _answer(lambda: resolve((body or {}).get("keep") or ""))


def h_restore(body):
    gen = (body or {}).get("gen")
    if not isinstance(gen, int) or isinstance(gen, bool) or gen < 1:
        raise ValueError("informe a versão (gen) / give the version (gen)")
    return _answer(lambda: restore(gen))


def h_recovery(body):
    return _answer(lambda: {"ok": True, "code": make_recovery(), **status(refresh=True)})


def h_recovery_remove(body):
    return _answer(remove_recovery)


def h_recover(body):
    return _answer(lambda: recover((body or {}).get("code") or ""))


def h_purge(body):
    if (body or {}).get("confirm") != "APAGAR":
        raise ValueError('confirme com {"confirm": "APAGAR"} / confirm with {"confirm": "APAGAR"}')
    return _answer(purge)


ROUTES_GET = [(r"^/api/cloud/status$", h_status)]
ROUTES_POST = [
    (r"^/api/cloud/enable$", h_enable),
    (r"^/api/cloud/disable$", h_disable),
    (r"^/api/cloud/sync$", h_sync),
    (r"^/api/cloud/backup$", h_backup),
    (r"^/api/cloud/resolve$", h_resolve),
    (r"^/api/cloud/restore$", h_restore),
    (r"^/api/cloud/recovery$", h_recovery),
    (r"^/api/cloud/recovery/remove$", h_recovery_remove),
    (r"^/api/cloud/recover$", h_recover),
    (r"^/api/cloud/purge$", h_purge),
]
