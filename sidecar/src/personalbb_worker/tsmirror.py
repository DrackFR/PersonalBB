"""Remote copy of the local time-series store (BACKLOG PL-2, docs/tsstore-mirror.md).

The local store (PL-1, `config.DATA_DIR / "tsstore"`) stays the primary copy and the app works fully offline. This
module copies its *closed* partitions to the account's Supabase project, so the history survives the loss of the
computer and a second computer can fetch it. Nothing here runs unless the user turned the mirror on, is signed in
with the vault unlocked, and the administrator gave the account a cap (pbb_admin_ts_set_cap).

Where the data go: each partition file is one object in the private Storage bucket of the accounts project, under a
random per-account prefix and an opaque name (`<prefix>/<object id>`, the id an HMAC of path and content). A small
row per object (`pbb.ts_object`, migration 20261127120000_pbb_tsmirror.sql) holds its size, the SHA-256 of the stored
bytes, its state and the partition's metadata. The worker never holds a Storage credential: the Edge Function
`pbb-tsstore` signs upload / download URLs after the database checked the app session (pbb_ts_authorize).

Privacy: partitions of a dataset the catalogue marks `personal` (or of an unknown dataset) are sealed here with the
mirror key before they leave — contents and metadata — so the server sees only sizes, times and counts. Public
datasets are stored as they are (their metadata in plain JSON), still under opaque names. The mirror key is random,
kept on this computer (Credential Manager / Keychain, TSMIRROR_KEY) and in the account vault as the hidden item
VAULT_TSMIRROR_KEY (encrypted with the vault key, re-encrypted with it on a password change by vault.rekey). Without
the vault (an administrator reset the password and no computer still has the key) the sealed objects cannot be read.

Rules this module keeps:
  * Upload is idempotent and resumable: object ids and sealed bytes are deterministic, the server reserves room
    before an upload (pbb_ts_begin) and accepts an object only when Storage holds exactly the reserved size
    (pbb_ts_commit); an interrupted upload is simply begun again on the next pass.
  * Every download is checked twice: SHA-256 of the stored bytes, then (sealed) the tag, then the SHA-256 of the
    partition against its catalogue metadata. A mismatch is rejected and never registered.
  * Budget: a soft limit warns, a hard limit stops uploading. Neither ever deletes anything.
  * Remote deletion happens only in `prune`, an explicit, logged request (never from the background pass), and only
    for objects the local catalogue positively marks `superseded` (or `dropped`, when the user allowed it). An object
    missing locally is never evidence: a local store that suddenly looks empty is reported, not propagated. The
    server adds its own guards (at most retire_daily_max a day; objects stay restorable for retire_grace_days).
  * Background work runs on its own thread, at most one job at a time, and never inside a request handler. Nothing
    starts in fixtures mode or under a dev/test profile, and a dev/test profile refuses the production project.

Interface assumed from PL-1 (StoreAPI below): changed_since, read_partition, partition, register_partition, dataset,
bytes_by_dataset. Until PL-1's module provides them, ContractStore implements them over the on-disk contract.

Routes: GET /api/tsmirror/status; POST /api/tsmirror/settings, /sync, /restore, /prune.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import sqlite3
import threading
import time
import traceback
from pathlib import Path
from typing import Callable, Protocol

from . import config, net

OWN_DATABASE = "tsmirror.sqlite"  # schema.py: DDL here is for that file (under STATE_DIR)

SOURCE = "PersonalBB espelho"  # net source name: its own stats and circuit breaker, apart from sign-in calls
FUNCTION = "pbb-tsstore"
PRODUCTION_URL = "https://afspvnkjhddzpspdonhg.supabase.co"
# Supabase Pro, read on 2026-11-27 (docs/tsstore-mirror.md): 100 GB of Storage included, then $0.0213 per GB-month.
PRO_STORAGE_BYTES = 100 * 1000 ** 3
DEFAULTS = {"enabled": 0, "hard_bytes": PRO_STORAGE_BYTES, "soft_pct": 80, "prune_dropped": 0,
            "interval_s": 900, "tick_bytes": 512 * 1024 ** 2}
BATCH = 64  # objects per server call (pbb_ts_begin / commit / authorize)
MAX_META = 6000  # characters of metadata per object (server limit 8192)
_SFX = os.environ.get("PERSONALBB_SESSION_SUFFIX", "")
KEY_SECRET = f"TSMIRROR_KEY{_SFX}"
VAULT_ITEM = "VAULT_TSMIRROR_KEY"  # hidden vault item (vault.LOCAL_ONLY prefix: never served as an API key)
PATH_RE = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*\Z")
SHA_RE = re.compile(r"^[0-9a-f]{64}\Z")
MAGIC = b"PBBTS1"


class Off(Exception):
    """The mirror cannot run here now; `reason` names why (shown by the status route)."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason, self.detail = reason, detail


# ------------------------------------------------------------------ PL-1 seam

class StoreAPI(Protocol):
    """What the mirror needs from the local store (PL-1). Rows are catalogue rows as dicts: path (relative, forward
    slashes), dataset, day, state ('open' | 'closed' | 'superseded' | 'dropped'), format, bytes, rows, sha256,
    min_ts, max_ts, closed_at, schema_version."""

    def changed_since(self, cursor: str | None, limit: int = 500) -> tuple[list[dict], str | None]:
        """Partitions that are closed, superseded or dropped and changed after `cursor` (None = from the start),
        oldest change first, and the cursor to pass next time (None when the store cannot keep one: the mirror then
        receives everything every time and deduplicates)."""

    def read_partition(self, path: str) -> bytes:
        """The bytes of a closed (or superseded) partition file."""

    def partition(self, path: str) -> dict | None:
        """The catalogue row of one path, or None."""

    def register_partition(self, row: dict, data: bytes) -> None:
        """Store a partition fetched from the mirror: check sha256(data) == row['sha256'], write the file at
        row['path'] (never over a different closed file) and add its catalogue row. Raises ValueError otherwise."""

    def dataset(self, dataset_id: str) -> dict | None:
        """The dataset row (id, title, schema_version, retention, sources, personal), or None when unknown."""

    def bytes_by_dataset(self) -> dict[str, int]:
        """Bytes of the closed partitions, per dataset."""


class ContractStore:
    """StoreAPI straight over the on-disk contract (`tsstore/catalogue.sqlite` + partition files), for use until PL-1's
    module exposes the functions itself. It keeps no change cursor (every call lists everything)."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.db = self.root / "catalogue.sqlite"

    def _conn(self, write: bool = False) -> sqlite3.Connection | None:
        if not self.db.exists():
            return None
        uri = f"file:{self.db.as_posix()}" + ("" if write else "?mode=ro")
        c = sqlite3.connect(uri, uri=True, timeout=30)
        c.row_factory = sqlite3.Row
        return c

    def _file(self, path: str) -> Path:
        if not isinstance(path, str) or not PATH_RE.match(path) or ".." in path.split("/"):
            raise ValueError(f"caminho de partição inválido / invalid partition path: {path!r}")
        return self.root / Path(*path.split("/"))

    def changed_since(self, cursor, limit=500):
        c = self._conn()
        if c is None:
            return [], None
        with c:
            rows = c.execute("SELECT * FROM partition WHERE state IN ('closed','superseded','dropped') "
                             "ORDER BY path").fetchall()
        c.close()
        return [dict(r) for r in rows], None

    def read_partition(self, path):
        return self._file(path).read_bytes()

    def partition(self, path):
        c = self._conn()
        if c is None:
            return None
        r = c.execute("SELECT * FROM partition WHERE path = ?", (path,)).fetchone()
        c.close()
        return dict(r) if r else None

    def register_partition(self, row, data):
        if hashlib.sha256(data).hexdigest() != row.get("sha256"):
            raise ValueError("sha256 não confere / sha256 mismatch")
        f = self._file(row["path"])
        have = self.partition(row["path"])
        if have and have.get("sha256") == row["sha256"] and f.exists():
            return
        if have and have.get("state") == "closed" and have.get("sha256") != row["sha256"]:
            raise ValueError(f"{row['path']}: já existe outra versão fechada / another closed version exists")
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f.name + ".part")
        tmp.write_bytes(data)
        os.replace(tmp, f)
        c = self._conn(write=True)
        if c is None:
            raise ValueError("catálogo ausente / no catalogue")
        cols = ("path", "dataset", "day", "state", "format", "bytes", "rows", "sha256", "min_ts", "max_ts",
                "closed_at", "schema_version")
        with c:
            c.execute(f"INSERT OR REPLACE INTO partition ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                      tuple(row.get(k) for k in cols))
        c.close()

    def dataset(self, dataset_id):
        c = self._conn()
        if c is None:
            return None
        r = c.execute("SELECT * FROM dataset WHERE id = ?", (dataset_id,)).fetchone()
        c.close()
        return dict(r) if r else None

    def bytes_by_dataset(self):
        c = self._conn()
        if c is None:
            return {}
        rows = c.execute("SELECT dataset, COALESCE(SUM(bytes), 0) FROM partition WHERE state = 'closed' "
                         "GROUP BY dataset").fetchall()
        c.close()
        return {r[0]: int(r[1]) for r in rows}


class LocalStore:
    """StoreAPI over PL-1's module (tsstore.py): every read and write goes through the store's own functions, so its
    lock, write journal, sha256 checks and change sequence apply. The cursor is the store's `seq`, kept as text."""

    def __init__(self, module):
        self.ts = module

    def changed_since(self, cursor, limit=500):
        try:
            after = int(cursor or 0)
        except (TypeError, ValueError):
            after = 0  # a cursor of another format (the contract adapter kept none): from the start, deduplicated
        got = self.ts.changed_partitions(after, limit)
        return got["partitions"], str(got["cursor"])

    def read_partition(self, path):
        try:
            return self.ts.open_partition(path)
        except LookupError as e:  # superseded and already deleted here, or dropped: nothing to upload
            raise ValueError(str(e)) from None

    def partition(self, path):
        return self.ts.partition_row(path)

    def register_partition(self, row, data):
        self.ts.register_partition(row["path"], data, row)

    def dataset(self, dataset_id):
        return next((d for d in self.ts.datasets() if d["id"] == dataset_id), None)

    def bytes_by_dataset(self):  # the files on disk, the open day included (the mirror only asks "is the store empty?")
        return {d: int(v["bytes"]) for d, v in self.ts.bytes_by_dataset().items()}


def default_store() -> StoreAPI:
    """PL-1's module through LocalStore; the contract adapter only where that module is missing."""
    try:
        from . import tsstore  # PL-1
    except ImportError:
        return ContractStore(config.DATA_DIR / "tsstore")
    return LocalStore(tsstore)


# ------------------------------------------------------------------ crypto (standard library, like vault.py)

def _sub(key: bytes, label: str) -> bytes:
    return hmac.new(key, f"tsmirror|{label}".encode(), hashlib.sha256).digest()


def key_check(key: bytes) -> str:
    return base64.urlsafe_b64encode(_sub(key, "check")[:24]).decode()


def object_id(key: bytes, path: str, sha256: str) -> str:
    return hmac.new(_sub(key, "id"), f"{path}\n{sha256}".encode(), hashlib.sha256).hexdigest()[:32]


def _xor(data: bytes, key: bytes, nonce: bytes) -> bytes:
    """data XOR an HMAC-SHA256 counter-mode keystream (vault.py's construction, computed in bulk)."""
    n = len(data)
    if not n:
        return b""
    stream = b"".join(hmac.digest(key, nonce + i.to_bytes(8, "big"), "sha256") for i in range((n + 31) // 32))[:n]
    return (int.from_bytes(data, "big") ^ int.from_bytes(stream, "big")).to_bytes(n, "big")


def seal(key: bytes, oid: str, data: bytes) -> bytes:
    """MAGIC + nonce + ciphertext + tag. The nonce is derived from the object id (itself from path and content), so
    the same partition always seals to the same bytes: a resumed upload matches its reservation. Equal ciphertexts
    reveal only equal partitions, which the id already does."""
    nonce = hmac.new(_sub(key, "nonce"), oid.encode(), hashlib.sha256).digest()[:16]
    ct = _xor(data, _sub(key, "enc"), nonce)
    tag = hmac.new(_sub(key, "mac"), MAGIC + b"|" + oid.encode() + b"|" + nonce + ct, hashlib.sha256).digest()
    return MAGIC + nonce + ct + tag


def unseal(key: bytes, oid: str, blob: bytes) -> bytes:
    if len(blob) < len(MAGIC) + 48 or not blob.startswith(MAGIC):
        raise ValueError("objeto cifrado inválido / invalid sealed object")
    body = blob[len(MAGIC):]
    nonce, ct, tag = body[:16], body[16:-32], body[-32:]
    want = hmac.new(_sub(key, "mac"), MAGIC + b"|" + oid.encode() + b"|" + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, want):
        raise ValueError("objeto não confere com a chave do espelho / object does not match the mirror key")
    return _xor(ct, _sub(key, "enc"), nonce)


def seal_meta(key: bytes, oid: str, meta: dict) -> str:
    raw = json.dumps(meta, separators=(",", ":"), sort_keys=True).encode()
    nonce = os.urandom(16)
    ct = _xor(raw, _sub(key, "meta-enc"), nonce)
    tag = hmac.new(_sub(key, "meta-mac"), b"m1|" + oid.encode() + b"|" + nonce + ct, hashlib.sha256).digest()
    return "m1." + base64.urlsafe_b64encode(nonce + ct + tag).decode()


def _meta_tag(key: bytes, oid: str, meta: dict) -> str:
    raw = json.dumps({k: v for k, v in meta.items() if k != "tag"}, separators=(",", ":"), sort_keys=True)
    return hmac.new(_sub(key, "plain-meta"), f"{oid}|{raw}".encode(), hashlib.sha256).hexdigest()


def plain_meta(key: bytes, oid: str, meta: dict) -> str:
    """Metadata of a public partition: readable JSON, with a tag under the mirror key, so the server can neither
    swap an object and its SHA-256 together nor move metadata to another object."""
    return json.dumps({**meta, "tag": _meta_tag(key, oid, meta)}, separators=(",", ":"), sort_keys=True)


def open_meta(key: bytes | None, oid: str, kind: str, text: str) -> dict:
    """The partition metadata of a listed object (ValueError when it does not open or is not what this module
    wrote: the server's answer is not trusted)."""
    if kind == "plain":
        meta = json.loads(text)
        if not isinstance(meta, dict) or not key or not isinstance(meta.get("tag"), str)                 or not hmac.compare_digest(meta["tag"], _meta_tag(key, oid, meta)):
            raise ValueError("metadados não conferem com a chave do espelho / metadata does not match the mirror key")
        meta = {k: v for k, v in meta.items() if k != "tag"}
    elif kind == "sealed":
        if not key or not isinstance(text, str) or not text.startswith("m1."):
            raise ValueError("metadados cifrados ilegíveis / unreadable sealed metadata")
        raw = base64.urlsafe_b64decode(text[3:].encode())
        if len(raw) < 48:
            raise ValueError("metadados cifrados inválidos / invalid sealed metadata")
        nonce, ct, tag = raw[:16], raw[16:-32], raw[-32:]
        want = hmac.new(_sub(key, "meta-mac"), b"m1|" + oid.encode() + b"|" + nonce + ct, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, want):
            raise ValueError("metadados não conferem / metadata does not match")
        meta = json.loads(_xor(ct, _sub(key, "meta-enc"), nonce))
    else:
        raise ValueError("tipo de objeto desconhecido / unknown object kind")
    if not isinstance(meta, dict) or not isinstance(meta.get("path"), str) or not PATH_RE.match(meta["path"]) \
            or ".." in meta["path"].split("/") or not SHA_RE.match(str(meta.get("sha256") or "")):
        raise ValueError("metadados inválidos / invalid metadata")
    return meta


META_KEYS = ("path", "dataset", "day", "format", "bytes", "rows", "sha256", "min_ts", "max_ts", "closed_at",
             "schema_version")


# ------------------------------------------------------------------ account plumbing (patched by the tests)

class Account:
    """Session, vault and accounts-project calls. One instance per process; tests replace it."""

    def session(self) -> tuple[str, str, str] | None:
        from . import license
        user, token = license._session()
        return (user, license.device_hash(), token) if user and token else None

    def vault_master(self) -> bytes | None:
        from . import vault
        return vault._master() if vault.enabled() else None

    def base_url(self) -> str:
        from . import license
        return license.AUTH_URL.rstrip("/")

    def rpc(self, fn: str, **params):
        from . import license
        return license.rpc(fn, **params)

    def function(self, body: dict) -> dict:
        from . import license
        out, _ = net.request_json(f"{self.base_url()}/functions/v1/{FUNCTION}", SOURCE, timeout=60, json_body=body,
                                  headers={"apikey": license.AUTH_KEY}, idempotent=True)
        return out if isinstance(out, dict) else {}

    def read_key(self) -> str | None:
        from . import secrets
        return secrets.read_local(KEY_SECRET)

    def write_key(self, value: str) -> None:
        from . import secrets
        secrets.write_local(KEY_SECRET, value)


def _put(url: str, data: bytes) -> None:
    """PUT to a signed upload URL through net's single request path (retries, circuit breaker, download slots, no
    URL in messages). The upload is idempotent: the reservation is the same however often it is sent."""
    req = net._request(SOURCE, url, data=data, method="PUT",
                       headers={"User-Agent": net.USER_AGENT, "Content-Type": "application/octet-stream",
                                "x-upsert": "true"})
    net._send(req, SOURCE, 300, True, net._read_all)
    net.record_ok(SOURCE)


def _get(url: str) -> bytes:
    """GET a signed download URL, bytes exactly as stored (net.get_bytes would gunzip a .gz partition)."""
    req = net._request(SOURCE, url, headers={"User-Agent": net.USER_AGENT, "Accept": "*/*"})
    data, _ = net._send(req, SOURCE, 300, True, net._read_all)
    net.record_ok(SOURCE)
    return data


# ------------------------------------------------------------------ local state (own SQLite file)

# Statements of the mirror's own file, run one by one (a tuple, so no tool mistakes them for state-database DDL).
DDL = (
    "CREATE TABLE IF NOT EXISTS mirror_setting (name TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS mirror_object (object_id TEXT PRIMARY KEY, path TEXT NOT NULL, sha256 TEXT NOT NULL, "
    "dataset TEXT, kind TEXT NOT NULL, bytes INTEGER NOT NULL, stored_sha256 TEXT, remote_state TEXT NOT NULL, "
    "local_state TEXT, seq INTEGER, meta TEXT, error TEXT, updated_at REAL NOT NULL)",
    "CREATE INDEX IF NOT EXISTS ix_mirror_object_path ON mirror_object (path)",
    "CREATE TABLE IF NOT EXISTS mirror_log (id INTEGER PRIMARY KEY, at REAL NOT NULL, action TEXT NOT NULL, "
    "detail TEXT NOT NULL)",
)


class Mirror:
    """One computer's mirror: its own state file, the local store and the account."""

    def __init__(self, db_path: Path, store: StoreAPI | Callable[[], StoreAPI] | None = None,
                 account: Account | None = None, put: Callable = _put, get: Callable = _get,
                 now: Callable[[], float] = time.time):
        self.db_path = Path(db_path)
        self._store = store
        self.account = account or Account()
        self.put, self.get, self.now = put, get, now
        self._db_lock = threading.RLock()
        self._job = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self.state = {"running": None, "last_sync": None, "last_restore": None, "last_error": None,
                      "last_error_at": None, "reason": None, "warnings": [], "remote": None, "failures": 0,
                      "next_at": 0.0, "last_result": None}

    # -------------------------------------------------------------- plumbing

    @property
    def store(self) -> StoreAPI:
        s = self._store
        if s is None:
            s = self._store = default_store()
        return s() if callable(s) and not hasattr(s, "changed_since") else s

    def db(self) -> sqlite3.Connection:
        with self._db_lock:
            if self._conn is None:
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
                c = sqlite3.connect(self.db_path, timeout=30, check_same_thread=False)
                c.row_factory = sqlite3.Row
                for stmt in DDL:
                    c.execute(stmt)
                c.commit()
                self._conn = c
            return self._conn

    def close(self) -> None:
        with self._db_lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def setting(self, name: str):
        r = self.db().execute("SELECT value FROM mirror_setting WHERE name = ?", (name,)).fetchone()
        if r is None:
            return DEFAULTS.get(name)
        try:
            return json.loads(r[0])
        except ValueError:
            return DEFAULTS.get(name)

    def set_setting(self, name: str, value) -> None:
        with self._db_lock, self.db():
            self.db().execute("INSERT OR REPLACE INTO mirror_setting (name, value) VALUES (?, ?)",
                              (name, json.dumps(value)))

    def log(self, action: str, detail: str) -> None:
        with self._db_lock, self.db():
            self.db().execute("INSERT INTO mirror_log (at, action, detail) VALUES (?, ?, ?)",
                              (self.now(), action, detail[:500]))

    def _row(self, oid: str):
        return self.db().execute("SELECT * FROM mirror_object WHERE object_id = ?", (oid,)).fetchone()

    def _upsert(self, oid: str, **cols) -> None:
        cols["updated_at"] = self.now()
        with self._db_lock, self.db():
            if self._row(oid) is None:
                keys = ["object_id", *cols]
                self.db().execute(f"INSERT INTO mirror_object ({', '.join(keys)}) VALUES ({', '.join('?' * len(keys))})",
                                  (oid, *cols.values()))
            else:
                self.db().execute(f"UPDATE mirror_object SET {', '.join(f'{k} = ?' for k in cols)} WHERE object_id = ?",
                                  (*cols.values(), oid))

    # -------------------------------------------------------------- context: on, signed in, key

    def _guard_profile(self) -> None:
        if config.PROFILE in ("dev", "test") and self.account.base_url().rstrip("/") == PRODUCTION_URL:
            raise Off("profile", "um perfil dev/test não usa o projeto de contas real / a dev/test profile never "
                                 "uses the real accounts project")

    def _sess(self) -> dict:
        s = self.account.session()
        if not s:
            raise Off("signed_out")
        user, device, token = s
        return {"p_username": user, "p_device": device, "p_token": token}

    def context(self, create_key: bool = True) -> tuple[dict, bytes, dict]:
        """(session params, mirror key, server status) or Off. Creates the key on first use."""
        if not self.setting("enabled"):
            raise Off("disabled")
        self._guard_profile()
        sess = self._sess()
        owner = self.setting("owner")
        if owner and owner.lower() != sess["p_username"].lower():
            raise Off("other_account", "este computador espelha outra conta / this computer mirrors another account")
        status = self.account.rpc("pbb_ts_status", **sess) or {}
        self.state["remote"] = {k: status.get(k) for k in ("enabled", "cap_bytes", "used_bytes", "project_room_bytes",
                                                           "counts", "last_seq", "retire_grace_days")}
        if not status.get("enabled"):
            raise Off("not_enabled", "o administrador ainda não habilitou a cópia remota desta conta / the "
                                     "administrator has not enabled the remote copy for this account")
        key = self._key(sess, status.get("key_check"), create_key)
        if not status.get("initialised"):
            self.account.rpc("pbb_ts_init", **sess, p_key_check=key_check(key))
        if not owner:
            self.set_setting("owner", sess["p_username"])
        return sess, key, status

    def _vault_key(self, sess: dict, master: bytes | None) -> bytes | None:
        if not master:
            return None
        from . import vault
        payload = self.account.rpc("pbb_vault_get", **sess) or {}
        for it in payload.get("items") or []:
            if isinstance(it, dict) and it.get("name") == VAULT_ITEM:
                try:
                    k = base64.b64decode(vault.decrypt(master, VAULT_ITEM, it.get("blob")))
                except ValueError:
                    return None
                return k if len(k) == 32 else None
        return None

    def _save_to_vault(self, sess: dict, master: bytes | None, key: bytes) -> bool:
        if not master:
            return False
        from . import vault
        try:
            self.account.rpc("pbb_vault_put", **sess, p_check=vault.check_tag(master),
                             p_items=[{"name": VAULT_ITEM, "blob": vault.encrypt(master, VAULT_ITEM,
                                                                                 base64.b64encode(key).decode())}])
            return True
        except (ValueError, net.SourceError) as e:  # the vault was encrypted with another password: keep it local
            self._warn(f"vault: {e}")
            return False

    def _key(self, sess: dict, remote_check: str | None, create: bool) -> bytes:
        """The mirror key: this computer's copy, else the vault's; a new one only when the account has none."""
        local = self.account.read_key()
        try:
            key = base64.b64decode(local) if local else None
        except ValueError:
            key = None
        key = key if key and len(key) == 32 else None
        master = self.account.vault_master()
        if key and (not remote_check or key_check(key) == remote_check):
            if master and not self.state.get("vault_checked"):
                # once per run: the vault may have been reset since (then this computer's copy is the only one)
                vk = self._vault_key(sess, master)
                if vk != key and (vk is not None or not self._save_to_vault(sess, master, key)):
                    self._warn("vault_copy: a chave do espelho não está no cofre da conta / the mirror key is not in "
                               "the account vault")
                self.state["vault_checked"] = True
            return key
        if master is None:
            raise Off("locked", "desbloqueie o cofre com sua senha / unlock the vault with your password")
        from_vault = self._vault_key(sess, master)
        if from_vault and (not remote_check or key_check(from_vault) == remote_check):
            self.account.write_key(base64.b64encode(from_vault).decode())
            self.state["vault_checked"] = True
            return from_vault
        if remote_check:
            raise Off("key_missing", "a cópia remota foi cifrada com uma chave que este computador e o cofre não têm "
                                     "/ the remote copy was sealed with a key neither this computer nor the vault has")
        if not create:
            raise Off("key_missing")
        key = os.urandom(32)
        # claim the account first: if another computer made its key at the same moment, the server keeps that one
        # (key_mismatch) and this key is never saved anywhere, so the vault cannot end up holding the losing key
        self.account.rpc("pbb_ts_init", **sess, p_key_check=key_check(key))
        self.account.write_key(base64.b64encode(key).decode())
        self.state["vault_checked"] = self._save_to_vault(sess, master, key)
        self.log("key", "nova chave do espelho / new mirror key")
        return key

    def _warn(self, text: str) -> None:
        if text not in self.state["warnings"]:
            self.state["warnings"] = (self.state["warnings"] + [text])[-10:]

    # -------------------------------------------------------------- sync (upload)

    def _personal(self, dataset: str | None, cache: dict) -> bool:
        if dataset not in cache:
            info = self.store.dataset(dataset) if dataset else None
            cache[dataset] = True if not info else bool(info.get("personal", 1))  # unknown = personal (fail closed)
        return cache[dataset]

    def scan(self, key: bytes) -> dict:
        """Take the store's changes into the local table: closed partitions become uploads to do, superseded / dropped
        ones are noted (positive evidence for prune). Absence from the store is never recorded as anything."""
        cursor = self.setting("store_cursor")
        personal: dict = {}
        seen = 0
        while True:
            rows, nxt = self.store.changed_since(cursor, 500)
            for r in rows:
                path, sha, st = r.get("path"), r.get("sha256"), r.get("state")
                if not isinstance(path, str) or not PATH_RE.match(path) or not SHA_RE.match(str(sha or "")):
                    continue
                oid = object_id(key, path, sha)
                have = self._row(oid)
                if st == "closed":
                    if have is None:
                        self._upsert(oid, path=path, sha256=sha, dataset=r.get("dataset"),
                                     kind="sealed" if self._personal(r.get("dataset"), personal) else "plain",
                                     bytes=int(r.get("bytes") or 0), remote_state="todo", local_state="closed")
                    elif have["local_state"] != "closed":
                        self._upsert(oid, local_state="closed")
                elif st in ("superseded", "dropped") and have is not None and have["local_state"] != st:
                    self._upsert(oid, local_state=st)
                seen += 1
            if nxt is None or nxt == cursor or not rows:
                break
            cursor = nxt
            self.set_setting("store_cursor", cursor)
        return {"seen": seen}

    def _payload(self, key: bytes, row) -> tuple[bytes, dict]:
        data = self.store.read_partition(row["path"])
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise ValueError(f"{row['path']}: arquivo local não confere com o catálogo / local file does not match "
                             "the catalogue")
        cat = self.store.partition(row["path"]) or {}
        meta = {k: cat.get(k) for k in META_KEYS}
        meta.update(path=row["path"], sha256=row["sha256"], bytes=len(data), dataset=row["dataset"])
        body = seal(key, row["object_id"], data) if row["kind"] == "sealed" else data
        return body, meta

    def upload(self, sess: dict, key: bytes, status: dict) -> dict:
        """Upload what is left to do, in batches, until done, the per-pass byte allowance or a limit is reached."""
        hard = int(self.setting("hard_bytes") or 0)
        soft = hard * int(self.setting("soft_pct") or 80) // 100
        used = int(status.get("used_bytes") or 0)
        server_cap = int(status.get("cap_bytes") or 0)
        cap, limit = (hard, "hard_limit") if hard <= server_cap else (server_cap, "server_cap")
        allowance = int(self.setting("tick_bytes") or DEFAULTS["tick_bytes"])
        res = {"uploaded": 0, "bytes": 0, "present": 0, "errors": 0, "stopped": None}
        mark_superseded = [r["object_id"] for r in self.db().execute(
            "SELECT object_id FROM mirror_object WHERE local_state = 'superseded' AND remote_state = 'stored'")]
        for i in range(0, len(mark_superseded), BATCH):
            self.account.rpc("pbb_ts_mark", **sess, p_ids=mark_superseded[i:i + BATCH], p_state="superseded")
            with self._db_lock, self.db():
                self.db().executemany("UPDATE mirror_object SET remote_state = 'superseded' WHERE object_id = ?",
                                      [(o,) for o in mark_superseded[i:i + BATCH]])
        todo = self.db().execute("SELECT * FROM mirror_object WHERE remote_state IN ('todo', 'pending') "
                                 "AND local_state = 'closed' ORDER BY remote_state DESC, path").fetchall()
        while todo:
            batch, todo = todo[:BATCH], todo[BATCH:]
            items, bodies, held = [], {}, 0
            for row in batch:
                if items and held + int(row["bytes"] or 0) > allowance:
                    res["stopped"] = "pass_allowance"  # memory and time per pass stay bounded; the rest waits
                    break
                try:
                    body, meta = self._payload(key, row)
                    text = seal_meta(key, row["object_id"], meta) if row["kind"] == "sealed" else \
                        plain_meta(key, row["object_id"], meta)
                    if len(text) > MAX_META:
                        raise ValueError(f"{row['path']}: metadados grandes demais / metadata too large")
                except (OSError, ValueError) as e:
                    self._upsert(row["object_id"], error=str(e)[:300])
                    res["errors"] += 1
                    continue
                pending = row["remote_state"] == "pending"
                if not pending and used + len(body) > cap:
                    res["stopped"] = limit
                    break
                bodies[row["object_id"]] = body
                held += len(body)
                items.append({"id": row["object_id"], "kind": row["kind"], "bytes": len(body),
                              "sha256": hashlib.sha256(body).hexdigest(), "meta": text})
                if not pending:
                    used += len(body)
            if items:
                begun = self.account.rpc("pbb_ts_begin", **sess, p_key_check=key_check(key), p_items=items) or {}
                if begun.get("ok") is False:
                    raise Off(begun.get("code") or "refused", begun.get("error") or "")
                go = []
                for it, st in zip(items, begun.get("items") or []):
                    oid = it["id"]
                    if not isinstance(st, dict) or st.get("id") != oid:
                        raise ValueError("resposta inesperada do servidor / unexpected server answer")
                    s = st.get("status")
                    if s == "upload":
                        self._upsert(oid, remote_state="pending", stored_sha256=it["sha256"], bytes=it["bytes"],
                                     error=None)
                        go.append(oid)
                    elif s == "present":
                        self._upsert(oid, remote_state="stored", stored_sha256=it["sha256"], error=None)
                        res["present"] += 1
                    else:  # quota / too_large / conflict: kept to do, reported
                        self._upsert(oid, error=s)
                        res["errors"] += 1
                        if s == "quota":
                            res["stopped"] = "quota"
                for j in range(0, len(go), BATCH):
                    ids = go[j:j + BATCH]
                    signed = self.account.function({"op": "upload", "username": sess["p_username"],
                                                    "device": sess["p_device"], "token": sess["p_token"], "ids": ids})
                    urls = {u.get("id"): u.get("url") for u in signed.get("items") or [] if isinstance(u, dict)}
                    sent = []
                    for oid in ids:
                        if not urls.get(oid):
                            continue
                        try:
                            self.put(urls[oid], bodies[oid])
                            sent.append(oid)
                        except net.SourceError as e:
                            self._upsert(oid, error=str(e)[:300])  # stays pending: the next pass sends it again
                            res["errors"] += 1
                    if sent:
                        done = self.account.rpc("pbb_ts_commit", **sess, p_ids=sent) or {}
                        for st in done.get("items") or []:
                            if not isinstance(st, dict) or st.get("id") not in bodies:
                                continue
                            if st.get("status") in ("stored", "present"):
                                self._upsert(st["id"], remote_state="stored", error=None)
                                res["uploaded"] += 1
                                res["bytes"] += len(bodies[st["id"]])
                            else:
                                self._upsert(st["id"], error=st.get("status"))
                                res["errors"] += 1
                allowance -= sum(len(b) for b in bodies.values())
            if res["stopped"] or allowance <= 0:
                res["stopped"] = res["stopped"] or "pass_allowance"
                break
        if used >= soft:
            self._warn(f"soft_limit: {used} de {hard} bytes / of {hard} bytes")
        res["used_bytes"] = used
        return res

    def pull_remote(self, sess: dict, key: bytes | None) -> int:
        """Bring the local table up to date with the server's list (states, and objects other computers uploaded)."""
        since = int(self.setting("remote_seq") or 0)
        n = 0
        while True:
            page = self.account.rpc("pbb_ts_list", **sess, p_since=since, p_limit=500) or {}
            for it in page.get("items") or []:
                if not isinstance(it, dict) or not re.match(r"^[0-9a-f]{32}\Z", str(it.get("id") or "")):
                    continue
                oid, st, kind = it["id"], str(it.get("state")), str(it.get("kind"))
                have = self._row(oid)
                cols = {"remote_state": st, "stored_sha256": it.get("sha256"), "seq": it.get("seq"),
                        "bytes": int(it.get("bytes") or 0), "meta": it.get("meta"), "kind": kind}
                try:
                    meta = open_meta(key, oid, kind, it.get("meta"))
                except (ValueError, TypeError):
                    if have is None:
                        cols.update(path="?", sha256="?")
                    self._upsert(oid, **cols, error="metadados ilegíveis / unreadable metadata")
                    continue
                if have is None:
                    cols.update(path=meta["path"], sha256=meta["sha256"], dataset=meta.get("dataset"), local_state=None)
                elif have["path"] != meta["path"] or have["sha256"] != meta["sha256"]:
                    cols.update(error="metadados mudaram / metadata changed")
                self._upsert(oid, **cols)
                n += 1
            nxt = int(page.get("next") or since)
            if nxt <= since or not page.get("more"):
                since = max(since, nxt)
                break
            since = nxt
        self.set_setting("remote_seq", since)
        return n

    def sync(self) -> dict:
        """One background pass: scan the store, refresh the remote list, upload. Never deletes anything."""
        sess, key, status = self.context()
        scanned = self.scan(key)
        self.pull_remote(sess, key)
        res = self.upload(sess, key, status)
        if not sum(self.store.bytes_by_dataset().values()):
            n = self.db().execute("SELECT COUNT(*) FROM mirror_object WHERE remote_state IN ('stored', 'superseded')"
                                  ).fetchone()[0]
            if n:
                self._warn(f"local_empty: o armazenamento local está vazio e a cópia remota tem {n} objetos — "
                           f"restaurar? / the local store is empty and the remote copy holds {n} objects — restore?")
        self.state["last_sync"] = self.now()
        self.state["last_result"] = {**scanned, **res}
        return {**scanned, **res}

    # -------------------------------------------------------------- restore

    def restore(self, include_superseded: bool = False) -> dict:
        """Download every remote object the local store does not have (current versions; superseded ones too when
        asked), verify it and hand it to the store. Never overwrites a local partition with other content."""
        sess, key, _ = self.context(create_key=False)
        self.pull_remote(sess, key)
        states = ("stored", "superseded") if include_superseded else ("stored",)
        rows = self.db().execute(f"SELECT * FROM mirror_object WHERE remote_state IN ({', '.join('?' * len(states))}) "
                                 "AND path <> '?' ORDER BY path", states).fetchall()
        want, conflicts = [], 0
        for r in rows:
            have = self.store.partition(r["path"])
            if have and have.get("sha256") == r["sha256"]:
                continue
            if have and have.get("state") == "closed":
                conflicts += 1  # this computer has another closed version of that path: it is never overwritten
                continue
            want.append(r)
        res = {"wanted": len(want), "restored": 0, "rejected": 0, "skipped": 0, "conflicts": conflicts}
        for i in range(0, len(want), BATCH):
            batch = {r["object_id"]: r for r in want[i:i + BATCH]}
            signed = self.account.function({"op": "download", "username": sess["p_username"],
                                            "device": sess["p_device"], "token": sess["p_token"], "ids": list(batch)})
            for u in signed.get("items") or []:
                r = batch.get(u.get("id")) if isinstance(u, dict) else None
                if r is None or not u.get("url"):
                    continue
                try:
                    blob = self.get(u["url"])
                    if hashlib.sha256(blob).hexdigest() != r["stored_sha256"]:
                        raise ValueError("sha256 do objeto não confere / object sha256 mismatch")
                    data = unseal(key, r["object_id"], blob) if r["kind"] == "sealed" else blob
                    if hashlib.sha256(data).hexdigest() != r["sha256"]:
                        raise ValueError("sha256 da partição não confere / partition sha256 mismatch")
                    meta = open_meta(key, r["object_id"], r["kind"], r["meta"])
                    if meta["path"] != r["path"] or meta["sha256"] != r["sha256"]:
                        raise ValueError("metadados mudaram / metadata changed")
                    meta = {k: meta.get(k) for k in META_KEYS}
                    meta["state"] = "closed" if r["remote_state"] == "stored" else "superseded"
                    self.store.register_partition(meta, data)
                    self._upsert(r["object_id"], local_state=meta["state"], error=None)
                    res["restored"] += 1
                except (ValueError, net.SourceError) as e:
                    self._upsert(r["object_id"], error=str(e)[:300])
                    self.log("restore_rejected", f"{r['path']}: {e}")
                    res["rejected"] += 1
        res["skipped"] = len(rows) - len(want) - conflicts
        self.state["last_restore"] = self.now()
        self.log("restore", json.dumps(res))
        return res

    # -------------------------------------------------------------- prune (explicit only)

    def prune(self, dry_run: bool = True, max_fraction: float = 0.25) -> dict:
        """Ask the server to delete remote objects the local catalogue positively marks superseded (or dropped, when
        the user allowed that), then delete those whose grace period is over. Refused when the local store is empty,
        or when the candidates would be more than max_fraction of the remote objects."""
        sess, key, status = self.context(create_key=False)
        self.scan(key)
        self.pull_remote(sess, key)
        states = ("superseded", "dropped") if self.setting("prune_dropped") else ("superseded",)
        cands = self.db().execute(
            f"SELECT object_id, path, local_state FROM mirror_object WHERE local_state IN "
            f"({', '.join('?' * len(states))}) AND remote_state IN ('stored', 'superseded') ORDER BY path",
            states).fetchall()
        remote = self.db().execute("SELECT COUNT(*) FROM mirror_object WHERE remote_state IN ('stored', 'superseded')"
                                   ).fetchone()[0]
        out = {"dry_run": dry_run, "candidates": [{"id": r["object_id"], "path": r["path"], "reason": r["local_state"]}
                                                  for r in cands], "retired": 0, "purged": 0}
        if not sum(self.store.bytes_by_dataset().values()):
            out.update(ok=False, code="local_empty", error="o armazenamento local está vazio: nada é apagado / the "
                                                           "local store is empty: nothing is deleted")
            self.log("prune_refused", "local_empty")
            return out
        if cands and len(cands) > max(1, int(remote * max_fraction)):
            out.update(ok=False, code="too_many", error=f"{len(cands)} de {remote} objetos: acima do limite de "
                                                        f"{max_fraction:.0%} / {len(cands)} of {remote} objects: over "
                                                        f"the {max_fraction:.0%} limit")
            self.log("prune_refused", f"too_many {len(cands)}/{remote}")
            return out
        if dry_run:
            return {**out, "ok": True}
        for reason in states:
            ids = [r["object_id"] for r in cands if r["local_state"] == reason]
            for i in range(0, len(ids), BATCH):
                r = self.account.rpc("pbb_ts_retire", **sess, p_ids=ids[i:i + BATCH], p_reason=reason) or {}
                if r.get("ok") is False:
                    out.update(ok=False, code=r.get("code"), error=r.get("error"))
                    self.log("prune_refused", str(r.get("code")))
                    return out
                out["retired"] += int(r.get("count") or 0)
                with self._db_lock, self.db():
                    self.db().executemany("UPDATE mirror_object SET remote_state = 'retiring' WHERE object_id = ?",
                                          [(o,) for o in ids[i:i + BATCH]])
        self.log("prune_retire", f"{out['retired']} objetos / objects")
        # deletion proper: only what the server says is past its grace period (it checks; we just ask)
        retiring = [r["object_id"] for r in self.db().execute(
            "SELECT object_id FROM mirror_object WHERE remote_state = 'retiring'")]
        for i in range(0, len(retiring), BATCH):
            done = self.account.function({"op": "purge", "username": sess["p_username"], "device": sess["p_device"],
                                          "token": sess["p_token"], "ids": retiring[i:i + BATCH]})
            out["purged"] += int(done.get("count") or 0)
        if out["purged"]:
            self.log("prune_purge", f"{out['purged']} objetos apagados / objects deleted")
        self.pull_remote(sess, key)
        return {**out, "ok": True}

    # -------------------------------------------------------------- status and jobs

    def status(self) -> dict:
        counts = {r[0]: r[1] for r in self.db().execute(
            "SELECT remote_state, COUNT(*) FROM mirror_object GROUP BY remote_state")}
        errors = [{"path": r["path"], "error": r["error"]} for r in self.db().execute(
            "SELECT path, error FROM mirror_object WHERE error IS NOT NULL ORDER BY updated_at DESC LIMIT 20")]
        hard = int(self.setting("hard_bytes") or 0)
        remote = self.state["remote"] or {}
        used = remote.get("used_bytes")
        return {
            "enabled": bool(self.setting("enabled")), "reason": self.state["reason"], "running": self.state["running"],
            "budget": {"hard_bytes": hard, "soft_bytes": hard * int(self.setting("soft_pct") or 80) // 100,
                       "used_bytes": used, "server_cap_bytes": remote.get("cap_bytes"),
                       "project_room_bytes": remote.get("project_room_bytes"),
                       "pct": round(100 * used / hard, 2) if used is not None and hard else None},
            "pending": counts.get("todo", 0) + counts.get("pending", 0), "objects": counts,
            "last_sync": self.state["last_sync"], "last_restore": self.state["last_restore"],
            "last_result": self.state["last_result"], "last_error": self.state["last_error"],
            "last_error_at": self.state["last_error_at"], "warnings": self.state["warnings"], "errors": errors,
            "settings": {k: self.setting(k) for k in ("prune_dropped", "interval_s", "soft_pct")},
            "jobs": {k[5:-7]: v for k, v in self.state.items() if k.startswith("last_") and k.endswith("_result")
                     and k != "last_result"},
            "log": [dict(r) for r in self.db().execute(
                "SELECT at, action, detail FROM mirror_log ORDER BY id DESC LIMIT 20")],
        }

    def run(self, job: str, fn: Callable[[], dict]) -> dict | None:
        """Run one job if none is running (else None). Records the outcome for the status route."""
        if not self._job.acquire(blocking=False):
            return None
        self.state["running"] = job
        try:
            out = fn()
            self.state.update(reason=None, failures=0)
            return out
        except Off as e:
            self.state["reason"] = e.reason
            return {"ok": False, "code": e.reason, "error": e.detail or e.reason}
        except (ValueError, net.SourceError, OSError, sqlite3.Error) as e:
            from . import license
            msg = str(e)[:300]
            self.state.update(last_error=msg, last_error_at=self.now(), failures=self.state["failures"] + 1)
            self.log(f"{job}_error", msg)
            if isinstance(e, license.Refused) and e.code:
                return {"ok": False, "code": e.code, "error": msg}
            return {"ok": False, "code": "error", "error": msg}
        finally:
            self.state["running"] = None
            self._job.release()

    def tick(self) -> None:
        """The background pass: at most every interval_s, backing off after failures (1, 2, 4… minutes, up to 6 h)."""
        if self.now() < self.state["next_at"]:
            return
        out = self.run("sync", self.sync)
        f = self.state["failures"]
        wait = min(6 * 3600, 60 * 2 ** (f - 1)) if f else int(self.setting("interval_s") or 900)
        if out and out.get("code") in ("disabled", "signed_out", "locked", "not_enabled", "profile"):
            wait = int(self.setting("interval_s") or 900)
        self.state["next_at"] = self.now() + wait


# ------------------------------------------------------------------ process-wide instance, poller, routes

_mirror: Mirror | None = None
_poller = {"started": False}
START_DELAY = 180.0
WAKE_EVERY = 60.0


def mirror() -> Mirror:
    global _mirror
    if _mirror is None:
        _mirror = Mirror(config.STATE_DIR / OWN_DATABASE)
    return _mirror


def start_poller() -> None:
    """Background passes while the worker runs. Not in fixtures mode, nor under a dev/test profile (a test drives
    Mirror itself); the pass itself does nothing until the user turned the mirror on."""
    if config.MODE == "fixtures" or config.PROFILE in ("dev", "test") or _poller["started"]:
        return
    _poller["started"] = True

    def loop():
        time.sleep(START_DELAY)
        while True:
            try:
                mirror().tick()
            except Exception:  # noqa: BLE001 — reported through the status route; the poller must survive
                traceback.print_exc()
            time.sleep(WAKE_EVERY)

    threading.Thread(target=loop, name="tsmirror", daemon=True).start()


def _background(job: str, fn: Callable[[Mirror], dict]) -> dict:
    m = mirror()
    if m.state["running"]:
        return {"ok": False, "code": "busy", "running": m.state["running"]}

    def go():
        out = m.run(job, lambda: fn(m))
        if out is not None:
            m.state[f"last_{job}_result"] = out

    threading.Thread(target=go, name=f"tsmirror-{job}", daemon=True).start()
    return {"ok": True, "started": job}


def h_status(q):
    return mirror().status()


def _int(body: dict, name: str, lo: int, hi: int):
    v = body.get(name)
    if v is None:
        return None
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise ValueError(f"{name}: inteiro entre {lo} e {hi} / {name}: integer between {lo} and {hi}")
    return v


def h_settings(body):
    """{enabled?, hard_bytes?, soft_pct?, prune_dropped?, interval_s?, rebind?}. rebind: this computer's mirror
    state follows the account signed in now (the local cache of the other account's list is dropped)."""
    m = mirror()
    body = body or {}
    if "enabled" in body:
        m.set_setting("enabled", 1 if body["enabled"] else 0)
    for name, lo, hi in (("hard_bytes", 0, 10 ** 13), ("soft_pct", 1, 100), ("interval_s", 300, 86400)):
        v = _int(body, name, lo, hi)
        if v is not None:
            m.set_setting(name, v)
    if "prune_dropped" in body:
        m.set_setting("prune_dropped", 1 if body["prune_dropped"] else 0)
    if body.get("rebind"):
        with m._db_lock, m.db():
            m.db().execute("DELETE FROM mirror_object")
            m.db().execute("DELETE FROM mirror_setting WHERE name IN ('owner', 'remote_seq', 'store_cursor', "
                           "'vault_saved')")
        m.log("rebind", "estado local do espelho reiniciado / local mirror state reset")
    m.state["next_at"] = 0.0
    return m.status()


def h_sync(body):
    return _background("sync", lambda m: m.sync())


def h_restore(body):
    inc = bool((body or {}).get("include_superseded"))
    return _background("restore", lambda m: m.restore(include_superseded=inc))


def h_prune(body):
    """Dry run unless {"confirm": "APAGAR"}; runs in the request (small, explicit, and its answer is the report)."""
    body = body or {}
    m = mirror()
    out = m.run("prune", lambda: m.prune(dry_run=body.get("confirm") != "APAGAR"))
    return out if out is not None else {"ok": False, "code": "busy", "running": m.state["running"]}


ROUTES_GET = [(r"^/api/tsmirror/status$", h_status)]
ROUTES_POST = [
    (r"^/api/tsmirror/settings$", h_settings),
    (r"^/api/tsmirror/sync$", h_sync),
    (r"^/api/tsmirror/restore$", h_restore),
    (r"^/api/tsmirror/prune$", h_prune),
]
