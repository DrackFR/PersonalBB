"""Named, versioned user cases in the state database (PLAN plans, CIX index definitions), after dcf.py's saved cases.

Each save is a new version of a name; versions are never overwritten. A save with base_version refuses to land on top
of a newer version (someone else's save) instead of silently replacing it. Rows carry the payload's schema version
(`schema`) so a later worker can migrate old payloads when it reads them (migrate(payload, schema) -> payload).
Deleting a name removes all of its versions.
"""

import json
import re
import sqlite3

from . import store
from .net import now_iso

MAX_VERSIONS = 50          # oldest versions beyond this are pruned on save
MAX_NAMES = 500


class NamedCases:
    def __init__(self, table: str, schema: int, name_rx: str = r"^.{1,80}$", name_hint: str = "até 80 caracteres",
                 upper: bool = False, migrate=None):
        if not re.fullmatch(r"[a-z_]+", table):
            raise ValueError("table")
        self.table, self.schema, self.rx, self.hint, self.upper = table, schema, re.compile(name_rx), name_hint, upper
        self.migrate = migrate
        self._ready: set[int] = set()

    def _db(self) -> sqlite3.Connection:
        conn = store.db()
        if id(conn) not in self._ready:
            conn.execute(f"""CREATE TABLE IF NOT EXISTS {self.table} (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, version INTEGER NOT NULL,
                schema INTEGER NOT NULL, payload_json TEXT NOT NULL, summary_json TEXT, note TEXT,
                created_at TEXT NOT NULL, UNIQUE (name, version))""")
            conn.commit()
            self._ready.add(id(conn))
        return conn

    def name(self, raw) -> str:
        n = str(raw or "").strip()
        if self.upper:
            n = n.upper()
        if not n or not self.rx.fullmatch(n):
            raise ValueError(f"nome inválido ({self.hint}) / invalid name ({self.hint})")
        return n

    def _load(self, r: dict) -> dict:
        d = dict(r)
        payload = json.loads(d.pop("payload_json"))
        if self.migrate and d["schema"] != self.schema:
            payload = self.migrate(payload, d["schema"])
        d["payload"] = payload
        d["summary"] = json.loads(d.pop("summary_json")) if d.get("summary_json") else None
        return d

    def save(self, raw_name, payload: dict, summary: dict | None = None, base_version=None, note=None) -> dict:
        name = self.name(raw_name)
        if not isinstance(payload, dict):
            raise ValueError("definição deve ser um objeto / definition must be an object")
        conn = self._db()
        for _ in range(3):
            latest = conn.execute(f"SELECT MAX(version) FROM {self.table} WHERE name=?", (name,)).fetchone()[0] or 0
            if latest == 0:
                n = conn.execute(f"SELECT COUNT(DISTINCT name) FROM {self.table}").fetchone()[0]
                if n >= MAX_NAMES:
                    raise ValueError(f"limite de {MAX_NAMES} nomes salvos — apague algum / limit of {MAX_NAMES} saved names — delete one")
            if base_version not in (None, "") and int(base_version) != latest:
                raise ValueError(f"conflito: '{name}' já está na versão {latest} (você editou a {int(base_version)}) — "
                                 f"recarregue ou salve com outro nome; nada foi sobrescrito / conflict: '{name}' is already at version {latest} (you edited {int(base_version)}) — reload or save under another name; nothing was overwritten")
            created = now_iso()
            try:
                cur = conn.execute(
                    f"INSERT INTO {self.table} (name, version, schema, payload_json, summary_json, note, created_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (name, latest + 1, self.schema, json.dumps(payload, ensure_ascii=False),
                     json.dumps(summary, ensure_ascii=False) if summary else None, (str(note or "")[:500] or None), created))
                conn.execute(f"DELETE FROM {self.table} WHERE name=? AND version<=?", (name, latest + 1 - MAX_VERSIONS))
                conn.commit()
                return {"id": cur.lastrowid, "name": name, "version": latest + 1, "created_at": created,
                        "previous_versions": latest, "summary": summary}
            except sqlite3.IntegrityError:
                conn.rollback()  # a concurrent save took this version number: take the next one
        raise ValueError("não foi possível gravar (concorrência) / could not save (concurrency)")

    def get(self, raw_name, version=None) -> dict:
        name = self.name(raw_name)
        conn = self._db()
        if version not in (None, ""):
            r = conn.execute(f"SELECT * FROM {self.table} WHERE name=? AND version=?", (name, int(version))).fetchone()
        else:
            r = conn.execute(f"SELECT * FROM {self.table} WHERE name=? ORDER BY version DESC LIMIT 1", (name,)).fetchone()
        if not r:
            raise LookupError(f"'{name}' não encontrado / '{name}' not found")
        return self._load(r)

    def versions(self, raw_name) -> list[dict]:
        name = self.name(raw_name)
        rows = self._db().execute(f"SELECT id, name, version, schema, summary_json, note, created_at FROM {self.table} "
                                  "WHERE name=? ORDER BY version DESC", (name,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["summary"] = json.loads(d.pop("summary_json")) if d.get("summary_json") else None
            out.append(d)
        return out

    def list(self) -> list[dict]:
        """Latest version of every name, newest first, with its version count."""
        rows = self._db().execute(
            f"SELECT t.*, c.n AS versions FROM {self.table} t JOIN (SELECT name, MAX(version) AS v, COUNT(*) AS n "
            f"FROM {self.table} GROUP BY name) c ON c.name=t.name AND c.v=t.version ORDER BY t.created_at DESC").fetchall()
        return [self._load(r) for r in rows]

    def delete(self, raw_name) -> dict:
        name = self.name(raw_name)
        conn = self._db()
        n = conn.execute(f"DELETE FROM {self.table} WHERE name=?", (name,)).rowcount
        conn.commit()
        if not n:
            raise LookupError(f"'{name}' não encontrado / '{name}' not found")
        return {"ok": True, "name": name, "deleted_versions": n}
