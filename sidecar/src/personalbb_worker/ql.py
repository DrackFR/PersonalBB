"""QL: read-only SQL console over the worker's sqlite cache (SQL, not BQL).

Security model, in layers (each one alone blocks writes):
  1. A separate connection opened with the URI `mode=ro` (SQLite refuses every write to the file)
     and PRAGMA query_only=ON.
  2. One statement only, starting with SELECT or WITH; comments are allowed, a second statement is not
     (Python's sqlite3 refuses it too).
  3. An authorizer callback that allows only SELECT, READ, FUNCTION and RECURSIVE actions. ATTACH,
     DETACH, PRAGMA (including pragma_* table functions), INSERT/UPDATE/DELETE, CREATE/DROP/ALTER,
     transactions and savepoints are denied while the statement is compiled, before it runs. A few
     functions are denied by name (load_extension, fts3_tokenizer…), and SQLite's LENGTH limit stops
     randomblob()/printf() memory bombs.
  4. The `kv` table is never readable from a query. When the SQL names `kv_public`, a filtered TEMP
     copy is built first: keys that look like credentials (token, secret, password, api key…) and values
     that carry a token/api_key parameter are left out. Connector secrets live in Windows Credential
     Manager / the environment (secrets.py), not in sqlite — the code paths that write kv were checked —
     so this filter is a second line, and as a last one any cell that contains the current value of a
     connector secret is replaced by "[redacted]".
  5. Limits: rows (default 1000, at most 5000), cell text (4000 characters shown), wall time (progress
     handler, 8 s), SQL length.
"""

import math
import sqlite3
import time

from . import config, store

MAX_ROWS = 5000
DEFAULT_ROWS = 1000
MAX_SQL = 20_000
TIMEOUT_S = 8.0
CELL_MAX = 4000
LENGTH_LIMIT = 64 * 1024 * 1024  # largest string/blob a query may produce (cached JSON rows can be a few MB)

KV_VIEW = "kv_public"
# Keys of kv rows that must never be shown (GLOB patterns on lower(k)), and value markers of a credential.
SECRET_KEY_GLOBS = ("*token*", "*secret*", "*passw*", "*api?key*", "*apikey*", "*credential*", "*bearer*", "*authoriz*",
                    "*private*", "vault:*", "license:*", "session*", "settings*", "sync:*")
SECRET_VALUE_LIKES = ("%token=%", "%api_key=%", "%apikey=%", "%x-finnhub-token%", "%-api-key%", "%authorization%",
                      "%password%")

_ALLOWED_ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
                    getattr(sqlite3, "SQLITE_RECURSIVE", 33)}
_DENIED_FUNCTIONS = {"load_extension", "fts3_tokenizer", "readfile", "writefile", "edit", "fts5", "sqlite_offset"}
_DENIED_TABLES = {"kv", "sqlite_dbpage", "dbstat"}
# Words that never start or appear in a read-only query (REPLACE is left out: it is also a string function).
_WRITE_WORDS = {"INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER", "ATTACH", "DETACH", "PRAGMA", "VACUUM", "REINDEX",
                "ANALYZE", "BEGIN", "COMMIT", "ROLLBACK", "SAVEPOINT", "RELEASE"}

EXAMPLES = [
    ("Últimos preços por ticker / Last price per ticker",
     "SELECT ticker, max(date) AS last_date, count(*) AS bars FROM price_bar GROUP BY ticker ORDER BY bars DESC"),
    ("Notícias com ticker / Tagged news",
     "SELECT coalesce(published_at, collected_at) AS at, source, title, tickers FROM news_item "
     "WHERE tickers <> '[]' ORDER BY at DESC LIMIT 50"),
    ("Receita líquida (DRE 3.01) / Net revenue",
     "SELECT cd_cvm, dt_refer, versao, value FROM fundamental_fact WHERE statement='DRE' AND cd_conta='3.01' "
     "AND doc='DFP' ORDER BY dt_refer DESC LIMIT 50"),
    ("Caixa por conta / Cash by account",
     "SELECT account, currency, round(sum(amount), 2) AS cash FROM ledger_txn GROUP BY account, currency"),
    ("Cache kv (sem segredos) / kv cache (no secrets)",
     f"SELECT k, bytes FROM {KV_VIEW} ORDER BY bytes DESC LIMIT 30"),
]


# ------------------------------------------------------------------ statement checks

def _tokens(sql: str):
    """Yield (kind, text, end) outside comments — kind in word/ident/str/num/punct; raises on unterminated tokens."""
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if c.isspace():
            i += 1
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j < 0 else j + 1
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            if j < 0:
                raise ValueError("comentário /* sem fim / unterminated comment")
            i = j + 2
        elif c in "'\"`[":
            close = "]" if c == "[" else c
            j = i + 1
            buf = []
            while True:
                if j >= n:
                    raise ValueError("texto ou identificador sem fim / unterminated string or identifier")
                if sql[j] == close:
                    if close != "]" and j + 1 < n and sql[j + 1] == close:  # doubled quote
                        buf.append(close)
                        j += 2
                        continue
                    break
                buf.append(sql[j])
                j += 1
            yield ("str" if c == "'" else "ident"), "".join(buf), j + 1
            i = j + 1
        elif c.isalpha() or c == "_":
            j = i
            while j < n and (sql[j].isalnum() or sql[j] in "_$"):
                j += 1
            yield "word", sql[i:j], j
            i = j
        elif c.isdigit():
            j = i
            while j < n and (sql[j].isalnum() or sql[j] == "."):
                j += 1
            yield "num", sql[i:j], j
            i = j
        else:
            yield "punct", c, i + 1
            i += 1


def check_sql(sql: str) -> str:
    """The statement cut after its last token (trailing ';' and comments dropped), or ValueError
    when it is not exactly one SELECT/WITH query."""
    sql = (sql or "").strip()
    if not sql:
        raise ValueError("escreva uma consulta SELECT / write a SELECT query")
    if len(sql) > MAX_SQL:
        raise ValueError(f"consulta longa demais (máx. {MAX_SQL} caracteres) / query too long")
    toks = list(_tokens(sql))
    while toks and toks[-1][:2] == ("punct", ";"):  # trailing semicolons are fine…
        toks.pop()
    if any(t[:2] == ("punct", ";") for t in toks):  # …anything after one is a second statement
        raise ValueError("só uma instrução por vez / only one statement at a time")
    if not toks:
        raise ValueError("escreva uma consulta SELECT / write a SELECT query")
    if toks[0][0] != "word" or toks[0][1].upper() not in ("SELECT", "WITH"):
        raise ValueError("só consultas SELECT ou WITH (somente leitura) / only SELECT or WITH queries (read-only)")
    for kind, text, _ in toks:
        if kind == "word" and text.upper() in _WRITE_WORDS:
            raise ValueError(f"'{text.upper()}' não é permitido: o QL é somente leitura / not allowed: QL is read-only")
    return sql[:toks[-1][2]]


# ------------------------------------------------------------------ connection

def _db_uri() -> str:
    store.db()  # make sure the file, its tables and the WAL exist (a read-only open cannot create them)
    return store.ro_uri(store._DB_PATH.resolve())  # UNC-safe (file:////server/share/…), C11


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_db_uri(), uri=True, timeout=5, check_same_thread=False)
    try:
        conn.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, LENGTH_LIMIT)
    except AttributeError:  # Python < 3.11: the authorizer still denies ATTACH
        pass
    return conn


def _kv_filter_sql() -> str:
    keys = " OR ".join(f"lower(k) GLOB '{g}'" for g in SECRET_KEY_GLOBS)
    vals = " OR ".join(f"v LIKE '{p}'" for p in SECRET_VALUE_LIKES)
    return f"NOT ({keys}) AND NOT ({vals})"


def _build_kv_public(conn: sqlite3.Connection, kv_key=None) -> None:
    """kv_key: optional predicate on (key, value); rows it rejects stay out too (the AI assistant's key classes)."""
    if kv_key is None:
        conn.execute(f"CREATE TEMP TABLE {KV_VIEW} AS SELECT k, v, length(v) AS bytes FROM main.kv WHERE {_kv_filter_sql()}")
        return
    conn.create_function("pbb_kv_key_ok", 2, lambda k, v: 1 if kv_key(k, v) else 0)
    try:
        conn.execute(f"CREATE TEMP TABLE {KV_VIEW} AS SELECT k, v, length(v) AS bytes FROM main.kv "
                     f"WHERE {_kv_filter_sql()} AND pbb_kv_key_ok(k, v)")
    finally:
        conn.create_function("pbb_kv_key_ok", 2, None)  # gone before the caller's statement runs


def _authorizer(action, arg1, arg2, dbname, source):
    # FTS5 reads `PRAGMA data_version` (a change counter, no argument) when a statement first touches one of its
    # tables. Denied, no FTS table is readable at all, and on SQLite < 3.47 the denial comes before any table read,
    # so the caller sees "vtable constructor failed" instead of the table's own refusal. Statements cannot write
    # PRAGMA themselves (check_sql), and the tables FTS5 then reads still go through SQLITE_READ below.
    if action == sqlite3.SQLITE_PRAGMA and arg1 == "data_version" and arg2 is None:
        return sqlite3.SQLITE_OK
    if action not in _ALLOWED_ACTIONS:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() in _DENIED_FUNCTIONS:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_READ and (arg1 or "").lower() in _DENIED_TABLES and dbname != "temp":
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def _secret_values() -> list[str]:
    """Current values of the connector secrets (kept in memory for this call only, never logged)."""
    from . import secrets
    out = []
    for name in sorted(config.SECRET_NAMES):
        try:
            v, _ = secrets.lookup(name)
        except Exception:
            continue
        if v and len(v) >= 6:
            out.append(v)
    return out


def _cell(v, secrets_: list[str]):
    """JSON-safe, size-capped cell; (value, redacted, truncated)."""
    if isinstance(v, bytes):
        return f"<blob {len(v)} bytes>", False, False
    if isinstance(v, str):
        if any(s in v for s in secrets_):
            return "[redacted]", True, False
        if len(v) > CELL_MAX:
            return v[:CELL_MAX] + "…", False, True
    elif isinstance(v, float) and not math.isfinite(v):  # NaN / ±Inf are not JSON (C08)
        return None, False, False
    return v, False, False


# ------------------------------------------------------------------ query

def run(sql: str, limit: int = DEFAULT_ROWS, deny_tables: set[str] | None = None, allow_table=None,
        kv_key=None, params: dict | None = None) -> dict:
    """deny_tables: extra tables this caller may not read. allow_table: a predicate on every table the statement
    reads (checked by the authorizer, so subqueries, CTEs and FTS shadow tables count too); False denies.
    kv_key: a predicate on kv rows (key, value); kv_public keeps only the rows it accepts. The AI assistant passes
    the last two (ai_exposure.py): unclassified, personal-without-permission and never-readable data stay out.
    params: named values bound to the statement (`:sec` in AI panels, aipanels.py); bound values are data only, so
    the authorizer and every check above apply unchanged."""
    stmt = check_sql(sql)
    limit = max(1, min(int(limit or DEFAULT_ROWS), MAX_ROWS))
    conn = _connect()
    t0 = time.perf_counter()
    try:
        uses_kv = any(kind in ("word", "ident") and text.lower() == KV_VIEW for kind, text, _ in _tokens(stmt))
        if uses_kv:
            _build_kv_public(conn, kv_key)
        conn.execute("PRAGMA query_only=ON")
        deadline = time.monotonic() + TIMEOUT_S
        conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 2000)
        extra = {t.lower() for t in deny_tables or ()}

        def authorizer(action, a1, a2, dbn, src):
            if action == sqlite3.SQLITE_READ and ((a1 or "").lower() in extra
                                                  or (allow_table is not None and not allow_table(a1 or ""))):
                return sqlite3.SQLITE_DENY
            return _authorizer(action, a1, a2, dbn, src)
        conn.set_authorizer(authorizer if extra or allow_table is not None else _authorizer)
        try:
            cur = conn.execute(stmt, params) if params is not None else conn.execute(stmt)
            columns = [d[0] for d in cur.description or []]
            raw = cur.fetchmany(limit + 1)
        except sqlite3.DatabaseError as e:
            msg = str(e)
            if "not authorized" in msg or "is prohibited" in msg:
                raise ValueError("operação não permitida: o QL só lê tabelas (sem ATTACH, PRAGMA, escrita ou a tabela kv — "
                                 f"use {KV_VIEW}) / not allowed: QL only reads tables") from None
            if "interrupted" in msg:
                raise ValueError(f"consulta interrompida após {TIMEOUT_S:.0f} s / query interrupted after {TIMEOUT_S:.0f} s") from None
            if isinstance(e, sqlite3.ProgrammingError):
                raise ValueError(msg) from None
            raise ValueError(f"SQL: {msg}") from None
    finally:
        conn.close()
    elapsed = round((time.perf_counter() - t0) * 1000, 1)
    secrets_ = _secret_values()
    rows, redacted, truncated_cells = [], 0, 0
    for r in raw[:limit]:
        out = []
        for v in r:
            val, red, cut = _cell(v, secrets_)
            redacted += red
            truncated_cells += cut
            out.append(val)
        rows.append(out)
    return {"sql": stmt, "columns": columns, "rows": rows, "row_count": len(rows), "truncated": len(raw) > limit,
            "limit": limit, "elapsed_ms": elapsed, "redacted_cells": redacted, "truncated_cells": truncated_cells,
            "kv_public": uses_kv}


# ------------------------------------------------------------------ schema browser

def _shadow_names(conn) -> set[str]:
    out = set()
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND sql LIKE 'CREATE VIRTUAL TABLE%'"):
        out |= {f"{name}_{s}" for s in ("data", "idx", "content", "docsize", "config", "segments", "segdir", "stat")}
    return out


def schema(counts: bool = True) -> dict:
    conn = _connect()
    try:
        conn.execute("PRAGMA query_only=ON")
        shadow = _shadow_names(conn)
        objs = conn.execute("SELECT name, type, sql FROM sqlite_master WHERE type IN ('table','view') "
                            "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
        budget = time.monotonic() + 3.0
        tables = []
        for name, typ, sql in objs:
            if name in shadow:
                continue
            q = name.replace('"', '""')
            cols = [{"name": c[1], "type": c[2] or "", "pk": bool(c[5]), "notnull": bool(c[3])}
                    for c in conn.execute(f'PRAGMA table_info("{q}")')]
            n = None
            blocked = name.lower() in _DENIED_TABLES
            if counts and not blocked and time.monotonic() < budget:
                try:
                    n = conn.execute(f'SELECT COUNT(*) FROM "{q}"').fetchone()[0]
                except sqlite3.DatabaseError:
                    n = None
            tables.append({"name": name, "type": "virtual" if (sql or "").upper().startswith("CREATE VIRTUAL") else typ,
                           "columns": cols, "rows": n, "blocked": blocked,
                           "note": f"bloqueada: use {KV_VIEW} / blocked: use {KV_VIEW}" if blocked else None})
        if any(t["name"] == "kv" for t in tables):
            tables.append({"name": KV_VIEW, "type": "filtered copy", "rows": None, "blocked": False,
                           "columns": [{"name": "k", "type": "TEXT", "pk": False, "notnull": True},
                                       {"name": "v", "type": "TEXT", "pk": False, "notnull": True},
                                       {"name": "bytes", "type": "INTEGER", "pk": False, "notnull": False}],
                           "note": "kv sem chaves/valores com cara de credencial / kv without credential-like keys or values"})
        tables.sort(key=lambda t: t["name"])
    finally:
        conn.close()
    return {"tables": tables, "examples": [{"label": a, "sql": b} for a, b in EXAMPLES],
            "limits": {"max_rows": MAX_ROWS, "default_rows": DEFAULT_ROWS, "timeout_s": TIMEOUT_S, "cell_max": CELL_MAX,
                       "max_sql": MAX_SQL},
            "engine": f"SQLite {sqlite3.sqlite_version}", "read_only": True}


def h_ql(q):
    return run(q.get("sql") or "", int(q.get("limit") or DEFAULT_ROWS))


def h_schema(q):
    return schema(counts=q.get("counts") != "0")


ROUTES_GET = [
    (r"^/api/ql$", h_ql),
    (r"^/api/ql/schema$", h_schema),
]
ROUTES_POST: list = []
