"""CNPJ registry of listed companies and their groups (Receita Federal open data), ingested once a month.

What is kept (filtered, never the whole country): the CNPJ roots (first 8 digits) of every CVM registrant that is not
cancelled ("listed"), plus their group found in the partner file (Sócios): legal-entity partners of a listed company
(parents), companies in which a listed company is a partner (subsidiaries / investees), the other companies of those
parents (siblings) and the investees of the subsidiaries — at most CAP_PER_NODE per node. For that set: the company
row (Empresas: name, legal nature, capital, size), every establishment (Estabelecimentos: HQ / branch, status, CNAE,
address — phone and e-mail columns are dropped on reading) and the legal-entity partnerships. Natural-person partners
(QSA) are kept only for the listed roots themselves and shown only for the company being viewed (route /qsa, never
sent to ASK, never searchable).

Pipeline (POST /api/cnpj/ingest {confirm: true}; one job at a time, cancellable, resumable):
  1. download each zip of the month into DATA_DIR/cnpj/zip/<month>/ with HTTP Range resume (sources/cnpj_rf.py);
  2. stream its CSV, transcoded to UTF-8, in 128 MB pieces through DuckDB (pack "bigdata": read_csv + filter) into a
     scratch DuckDB file — Sócios first (to know the group), then Empresas and Estabelecimentos;
  3. delete the zip unless keep_zips (peak disk ≈ the largest zip, 2.3 GB, + one 128 MB piece + the scratch file);
  4. copy the filtered rows into DATA_DIR/cnpj/cnpj.sqlite (stdlib: reading needs no pack) and swap it in atomically.
A `parts` list ingests a slice (e.g. ["Socios1", "Empresas1", "Estabelecimentos1"]); the result is marked partial.
"""

import contextlib
import json
import os
import re
import shutil
import sqlite3
import threading
from pathlib import Path

from . import config, packs, store
from .net import SourceError, now_iso
from .sources import cnpj_rf

OWN_DATABASE = "cnpj/cnpj.sqlite"  # schema.py: DDL here is for that file (under DATA_DIR)
PACK = "bigdata"
CAP_PER_NODE = 500
MAX_LIST = 200

_job_lock = threading.Lock()
_cancel = threading.Event()
_job: dict = {"state": "idle"}

# Own file DATA_DIR/cnpj/cnpj.sqlite (never the state database): table -> columns, created by _ddl() (like sdr.py)
_SQLITE_TABLES = {
    "cnpj_meta": "k TEXT PRIMARY KEY, v TEXT",
    "cnpj_listed": "root TEXT PRIMARY KEY",
    "cnpj_empresa": "root TEXT PRIMARY KEY, razao TEXT, natureza TEXT, qualif_resp TEXT, capital REAL, porte TEXT, ente TEXT",
    "cnpj_estab": "cnpj TEXT PRIMARY KEY, root TEXT NOT NULL, matriz INTEGER, fantasia TEXT, situacao TEXT, data_situacao TEXT, "
                  "motivo TEXT, data_inicio TEXT, cnae TEXT, cnae_sec TEXT, tipo_logradouro TEXT, logradouro TEXT, numero TEXT, "
                  "complemento TEXT, bairro TEXT, cep TEXT, uf TEXT, municipio TEXT, pais TEXT, cidade_exterior TEXT",
    "cnpj_socio": "root TEXT NOT NULL, tipo TEXT, nome TEXT, doc TEXT, qualif TEXT, data_entrada TEXT, pais TEXT",
    "cnpj_edge": "child TEXT NOT NULL, parent_cnpj TEXT NOT NULL, parent_root TEXT NOT NULL, parent_name TEXT, qualif TEXT, "
                 "data_entrada TEXT",
    "cnpj_code": "kind TEXT NOT NULL, code TEXT NOT NULL, descr TEXT, PRIMARY KEY (kind, code)",
}
_SQLITE_INDEXES = {"cnpj_estab": ("root",), "cnpj_socio": ("root",), "cnpj_edge": ("child", "parent_root")}

# DuckDB scratch tables of a load (the work file, deleted after it)
_WORK_TABLES = {
    "rf_listed": "root VARCHAR PRIMARY KEY",
    "rf_expanded": "root VARCHAR PRIMARY KEY",
    "rf_socios": "cnpj_basico VARCHAR, identificador_socio VARCHAR, nome_socio VARCHAR, cnpj_cpf_socio VARCHAR, "
                 "qualificacao_socio VARCHAR, data_entrada VARCHAR, pais VARCHAR",
    "rf_empresas": "cnpj_basico VARCHAR, razao_social VARCHAR, natureza_juridica VARCHAR, qualificacao_responsavel VARCHAR, "
                   "capital_social VARCHAR, porte_empresa VARCHAR, ente_federativo VARCHAR",
    "rf_estab": ", ".join(f"{c} VARCHAR" for c in cnpj_rf.COLUMNS["Estabelecimentos"][:21]),
}


def _ddl(tables: dict, indexes: dict | None = None) -> list[str]:
    out = [f"CREATE TABLE IF NOT EXISTS {name} ({cols})" for name, cols in tables.items()]
    for t, cols in (indexes or {}).items():
        out += [f"CREATE INDEX IF NOT EXISTS ix_{t}_{c} ON {t}({c})" for c in cols]
    return out


_KEEP = {  # columns copied from each file (contacts, representatives and age bands are never read)
    "Socios": ["cnpj_basico", "identificador_socio", "nome_socio", "cnpj_cpf_socio", "qualificacao_socio", "data_entrada", "pais"],
    "Empresas": cnpj_rf.COLUMNS["Empresas"],
    "Estabelecimentos": cnpj_rf.COLUMNS["Estabelecimentos"][:21],
}
_TABLE = {"Socios": "rf_socios", "Empresas": "rf_empresas", "Estabelecimentos": "rf_estab"}


# ------------------------------------------------------------------ paths and state

def root_dir() -> Path:
    return config.DATA_DIR / "cnpj"


def db_path() -> Path:
    return root_dir() / "cnpj.sqlite"


def _state_path() -> Path:
    return root_dir() / "state.json"


def _work_path(month: str) -> Path:
    return root_dir() / f"work-{month}.duckdb"


def _zip_dir(month: str) -> Path:
    return root_dir() / "zip" / month


def _load_state() -> dict:
    try:
        s = json.loads(_state_path().read_text("utf-8"))
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(s: dict) -> None:
    p = _state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(s, ensure_ascii=False, indent=1), "utf-8")
    os.replace(tmp, p)


def _dir_bytes(p: Path) -> int:
    if not p.exists():
        return 0
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def disk() -> dict:
    r = root_dir()
    zips = _dir_bytes(r / "zip")
    work = sum(_dir_bytes(f) for f in r.glob("work-*")) if r.exists() else 0
    dbb = _dir_bytes(db_path())
    try:
        free = shutil.disk_usage(r if r.exists() else config.DATA_DIR).free
    except OSError:
        free = None
    return {"zips_bytes": zips, "work_bytes": work, "db_bytes": dbb, "total_bytes": zips + work + dbb, "free_bytes": free,
            "download_gb_month": round(sum(cnpj_rf.APPROX_GB.values()), 2),
            "peak_note": "pico ≈ maior zip (2,3 GB) + pedaço de 128 MB + arquivo de trabalho; zips apagados após a carga "
                         "(keep_zips=false) / peak ≈ largest zip (2.3 GB) + a 128 MB piece + the work file; zips deleted after loading"}


# ------------------------------------------------------------------ pack

def require_pack() -> None:
    """packs.require("bigdata"), also when this checkout's packs.json does not list the pack yet."""
    try:
        packs.require(PACK)
    except packs.PackMissing:
        raise
    except (ValueError, KeyError, OSError) as e:
        raise packs.PackMissing(PACK, {}, "O pacote “bigdata” (duckdb) não está disponível / the “bigdata” pack (duckdb) is not "
                                          f"available: {e}") from None


def pack_available() -> bool:
    try:
        return packs.available(PACK)
    except (ValueError, KeyError, OSError):
        return False


# ------------------------------------------------------------------ the job

def job() -> dict:
    return dict(_job)


def _set(**kw) -> None:
    _job.update(kw)


def listed_roots() -> list[str]:
    rows = store.rows("SELECT cnpj, situation FROM company WHERE cnpj IS NOT NULL")
    if not rows and config.MODE != "fixtures":
        from .sources import cvm
        cvm.load_cadastro()
        rows = store.rows("SELECT cnpj, situation FROM company WHERE cnpj IS NOT NULL")
    out = set()
    for r in rows:
        if (r.get("situation") or "").upper().startswith("CANCEL"):
            continue
        c = re.sub(r"\D", "", r["cnpj"] or "")
        if len(c) == 14:
            out.add(c[:8])
    return sorted(out)


def parse_request(body: dict) -> dict:
    if not body.get("confirm"):
        raise ValueError("CNPJ: confirme o download (≈ 7,6 GB por mês) / confirm the download (≈ 7.6 GB a month)")
    allowed = set(cnpj_rf.parts())
    sel = body.get("parts") or None
    if sel is not None:
        if not isinstance(sel, list) or not all(isinstance(p, str) and p in allowed for p in sel):
            raise ValueError("CNPJ: parts = nomes como Socios1, Empresas1, Estabelecimentos1 / names like Socios1")
    month = body.get("month")
    if month is not None and not re.match(r"^\d{4}-\d{2}$", str(month)):
        raise ValueError("CNPJ: month = AAAA-MM / YYYY-MM")
    extra = [re.sub(r"\D", "", str(x))[:8] for x in body.get("roots") or []]
    if any(len(x) != 8 for x in extra):
        raise ValueError("CNPJ: roots = raízes de 8 dígitos / 8-digit roots")
    return {"parts": sel, "month": month, "keep_zips": bool(body.get("keep_zips")), "roots": extra,
            "listed": body.get("listed", True) is not False}


def start(req: dict, run_async: bool = True) -> dict:
    require_pack()
    if not _job_lock.acquire(blocking=False):
        raise ValueError("CNPJ: uma carga já está em andamento / a load is already running")
    _cancel.clear()
    _job.clear()
    _job.update({"state": "running", "started": now_iso(), "finished": None, "error": None, "step": "início",
                 "part": None, "done_bytes": 0, "total_bytes": None, "request": {k: v for k, v in req.items() if k != "roots"}})

    def run():
        try:
            ingest(req)
            _set(state="done", finished=now_iso(), step="pronto / done")
        except InterruptedError:
            _set(state="cancelled", finished=now_iso())
        except Exception as e:  # noqa: BLE001 — reported in the job
            _set(state="error", finished=now_iso(), error=f"{type(e).__name__}: {e}")
        finally:
            _job_lock.release()
    if run_async:
        threading.Thread(target=run, name="cnpj-ingest", daemon=True).start()
    else:
        run()
    return {"job": job()}


def _connect_work(month: str):
    require_pack()
    import duckdb  # pack "bigdata"
    p = _work_path(month)
    p.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(p))
    for ddl in _ddl(_WORK_TABLES):
        con.execute(ddl)
    return con


def _sql_str(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def _read_csv_sql(path: Path, kind: str) -> str:
    cols = ", ".join(f"'{c}': 'VARCHAR'" for c in cnpj_rf.COLUMNS[kind])
    return (f"read_csv({_sql_str(path.as_posix())}, delim=';', header=false, quote='\"', escape='\"', all_varchar=true, "
            f"columns={{{cols}}}, ignore_errors=true, null_padding=true)")


def _filter(kind: str) -> str:
    if kind == "Socios":
        return "identificador_socio = '1' OR cnpj_basico IN (SELECT root FROM rf_listed)"
    return "cnpj_basico IN (SELECT root FROM rf_expanded)"


def load_piece(con, kind: str, csv_path: Path) -> int:
    """Insert the rows of one CSV piece that pass the filter; the number inserted."""
    keep = ", ".join(_KEEP[kind])
    before = con.execute(f"SELECT count(*) FROM {_TABLE[kind]}").fetchone()[0]
    con.execute(f"INSERT INTO {_TABLE[kind]} SELECT {keep} FROM {_read_csv_sql(csv_path, kind)} WHERE {_filter(kind)}")
    return con.execute(f"SELECT count(*) FROM {_TABLE[kind]}").fetchone()[0] - before


def expand(con) -> int:
    """Fill `expanded` from `listed` and the legal-entity partnerships in `socios`; its size."""
    cap = CAP_PER_NODE
    con.execute("DELETE FROM rf_expanded")
    con.execute("CREATE OR REPLACE TEMP TABLE pj AS SELECT DISTINCT cnpj_basico AS child, substr(cnpj_cpf_socio, 1, 8) AS parent "
                "FROM rf_socios WHERE identificador_socio = '1' AND length(cnpj_cpf_socio) IN (8, 14)")
    con.execute("CREATE OR REPLACE TEMP TABLE g_parent AS SELECT DISTINCT parent AS root FROM pj WHERE child IN (SELECT root FROM rf_listed)")
    capped = ("SELECT child AS root FROM (SELECT child, row_number() OVER (PARTITION BY parent ORDER BY child) AS rn FROM pj "
              "WHERE parent IN (SELECT root FROM {src})) WHERE rn <= " + str(cap))
    con.execute("CREATE OR REPLACE TEMP TABLE g_child AS " + capped.format(src="rf_listed"))
    con.execute("CREATE OR REPLACE TEMP TABLE g_sib AS " + capped.format(src="g_parent"))
    con.execute("CREATE OR REPLACE TEMP TABLE g_child2 AS " + capped.format(src="g_child"))
    con.execute("INSERT INTO rf_expanded SELECT DISTINCT root FROM (SELECT root FROM rf_listed UNION SELECT root FROM g_parent "
                "UNION SELECT root FROM g_child UNION SELECT root FROM g_sib UNION SELECT root FROM g_child2)")
    return con.execute("SELECT count(*) FROM rf_expanded").fetchone()[0]


def _progress(done, total):
    _set(done_bytes=done, total_bytes=total)


def ingest(req: dict) -> dict:
    """The whole pipeline (job thread, or a test calling it directly)."""
    require_pack()
    month = req.get("month") or cnpj_rf.latest_month()
    state = _load_state()
    if state.get("month") != month or state.get("request_parts") != req.get("parts"):
        state = {"month": month, "request_parts": req.get("parts"), "parts": {}, "started": now_iso()}
    _save_state(state)
    sel = req.get("parts") or cnpj_rf.parts()
    order = [p for k in cnpj_rf.BIG for p in sel if p.startswith(k) and p[len(k):].isdigit()]
    con = _connect_work(month)
    try:
        roots = (listed_roots() if req.get("listed", True) else []) + list(req.get("roots") or [])
        con.execute("DELETE FROM rf_listed")
        con.executemany("INSERT OR IGNORE INTO rf_listed VALUES (?)", [(r,) for r in sorted(set(roots))])
        tmp = root_dir() / "piece.csv"
        expanded_done = False
        for name in order:
            kind = next(k for k in cnpj_rf.BIG if name.startswith(k))
            if kind != "Socios" and not expanded_done:
                _set(step="grupo / group")
                state["expanded"] = expand(con)
                _save_state(state)
                expanded_done = True
            ps = state["parts"].setdefault(name, {})
            if ps.get("loaded"):
                continue
            _set(step=f"download {name}", part=name, done_bytes=0, total_bytes=None)
            zp = cnpj_rf.download(month, name, _zip_dir(month) / f"{name}.zip", cancel=_cancel.is_set, progress=_progress)
            ps["zip_bytes"] = zp.stat().st_size
            _set(step=f"filtro {name} (duckdb)")
            n = 0
            con.execute("BEGIN TRANSACTION")
            try:
                for piece in cnpj_rf.member_chunks(zp):
                    if _cancel.is_set():
                        raise InterruptedError("cancelado / cancelled")
                    tmp.write_bytes(piece)
                    n += load_piece(con, kind, tmp)
                con.execute("COMMIT")
            except BaseException:
                con.execute("ROLLBACK")
                raise
            finally:
                with contextlib.suppress(OSError):
                    tmp.unlink()
            ps.update(loaded=True, rows=n, at=now_iso())
            _save_state(state)
            if not req.get("keep_zips"):
                with contextlib.suppress(OSError):
                    zp.unlink()
        if not expanded_done:
            state["expanded"] = expand(con)
        _set(step="tabelas de códigos / code tables")
        codes = []
        for name, kind in (("Cnaes", "cnae"), ("Naturezas", "natureza"), ("Qualificacoes", "qualif"),
                           ("Municipios", "municipio"), ("Motivos", "motivo"), ("Paises", "pais")):
            try:
                codes += [(kind, c, d) for c, d in cnpj_rf.read_small(cnpj_rf.small_file(month, name))]
            except (SourceError, ValueError, OSError) as e:
                state.setdefault("warnings", []).append(f"{name}: {e}")
        _set(step="banco local / local database")
        info = export(con, month, codes, partial=req.get("parts") is not None, parts=order)
        state.update(done=now_iso(), result=info)
        _save_state(state)
    finally:
        con.close()
    with contextlib.suppress(OSError):
        _work_path(month).unlink()
        _work_path(month).with_name(_work_path(month).name + ".wal").unlink()
    if not req.get("keep_zips"):
        shutil.rmtree(_zip_dir(month), ignore_errors=True)
    return info


def _money(s) -> float | None:
    try:
        return float(str(s).replace(".", "").replace(",", ".")) if s not in (None, "") else None
    except ValueError:
        return None


def export(con, month: str, codes: list, partial: bool, parts: list) -> dict:
    """Copy the filtered rows into a fresh cnpj.sqlite (built aside, then renamed over the old one)."""
    out = db_path()
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".new")
    with contextlib.suppress(OSError):
        tmp.unlink()
    db = sqlite3.connect(tmp)
    try:
        for ddl in _ddl(_SQLITE_TABLES, _SQLITE_INDEXES):
            db.execute(ddl)

        def copy(sql: str, insert: str, fix=None) -> int:
            cur = con.execute(sql)
            n = 0
            while rows := cur.fetchmany(20000):
                db.executemany(insert, [fix(r) for r in rows] if fix else rows)
                n += len(rows)
            return n
        counts = {}
        counts["listed"] = copy("SELECT root FROM rf_listed", "INSERT OR IGNORE INTO cnpj_listed VALUES (?)")
        counts["empresa"] = copy(
            "SELECT DISTINCT ON (cnpj_basico) cnpj_basico, razao_social, natureza_juridica, qualificacao_responsavel, "
            "capital_social, porte_empresa, ente_federativo FROM rf_empresas",
            "INSERT OR REPLACE INTO cnpj_empresa VALUES (?,?,?,?,?,?,?)", lambda r: (*r[:4], _money(r[4]), *r[5:]))
        counts["estab"] = copy(
            "SELECT cnpj_basico || cnpj_ordem || cnpj_dv, cnpj_basico, matriz_filial, nome_fantasia, situacao_cadastral, "
            "data_situacao, motivo_situacao, data_inicio, cnae_principal, cnae_secundaria, tipo_logradouro, logradouro, numero, "
            "complemento, bairro, cep, uf, municipio, pais, cidade_exterior FROM rf_estab",
            "INSERT OR REPLACE INTO cnpj_estab VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            lambda r: (r[0], r[1], int(r[2]) if (r[2] or "").isdigit() else None, *r[3:]))
        # partners: legal entities of every kept root; natural persons / foreigners of the listed roots only
        counts["socio"] = copy(
            "SELECT cnpj_basico, identificador_socio, nome_socio, cnpj_cpf_socio, qualificacao_socio, data_entrada, pais "
            "FROM rf_socios WHERE (identificador_socio = '1' AND cnpj_basico IN (SELECT root FROM rf_expanded)) "
            "OR cnpj_basico IN (SELECT root FROM rf_listed)",
            "INSERT INTO cnpj_socio VALUES (?,?,?,?,?,?,?)")
        counts["edge"] = copy(
            "SELECT DISTINCT cnpj_basico, cnpj_cpf_socio, substr(cnpj_cpf_socio, 1, 8), nome_socio, qualificacao_socio, data_entrada "
            "FROM rf_socios WHERE identificador_socio = '1' AND length(cnpj_cpf_socio) IN (8, 14) AND "
            "(cnpj_basico IN (SELECT root FROM rf_expanded) OR substr(cnpj_cpf_socio, 1, 8) IN (SELECT root FROM rf_expanded))",
            "INSERT INTO cnpj_edge VALUES (?,?,?,?,?,?)")
        db.executemany("INSERT OR REPLACE INTO cnpj_code VALUES (?,?,?)", codes)
        counts["codes"] = len(codes)
        meta = {"month": month, "built_at": now_iso(), "partial": "1" if partial else "0", "parts": ",".join(parts),
                "counts": json.dumps(counts), "source": cnpj_rf.PAGE}
        db.executemany("INSERT OR REPLACE INTO cnpj_meta VALUES (?,?)", list(meta.items()))
        db.commit()
    finally:
        db.close()
    os.replace(tmp, out)
    return {"month": month, "counts": counts, "partial": partial, "db_bytes": out.stat().st_size}


# ------------------------------------------------------------------ reading (stdlib)

@contextlib.contextmanager
def _reader():
    conn = None
    if db_path().is_file():
        try:
            conn = sqlite3.connect(f"file:{db_path().as_posix()}?mode=ro", uri=True, timeout=10)
            conn.row_factory = sqlite3.Row
            conn.execute("SELECT 1 FROM cnpj_meta LIMIT 1")
        except sqlite3.Error:
            if conn is not None:
                conn.close()
            conn = None
    try:
        yield conn
    finally:
        if conn is not None:
            conn.close()


def _meta(conn) -> dict:
    m = {r["k"]: r["v"] for r in conn.execute("SELECT k, v FROM cnpj_meta")}
    with contextlib.suppress(ValueError, TypeError):
        m["counts"] = json.loads(m.get("counts") or "{}")
    m["partial"] = m.get("partial") == "1"
    return m


def _no_data() -> LookupError:
    e = LookupError("CNPJ: base da Receita ainda não carregada — use Carregar no painel (≈ 7,6 GB por mês, pacote bigdata) / "
                    "Receita data not loaded yet — use Load in the panel (≈ 7.6 GB a month, bigdata pack)")
    e.status, e.payload = 404, {"error": str(e), "not_loaded": True}
    return e


def _code(conn, kind: str, code) -> str | None:
    if code in (None, ""):
        return None
    r = conn.execute("SELECT descr FROM cnpj_code WHERE kind=? AND code=?", (kind, str(code))).fetchone()
    if r is None and str(code).isdigit():
        r = conn.execute("SELECT descr FROM cnpj_code WHERE kind=? AND code=?", (kind, str(code).lstrip("0") or "0")).fetchone()
    return r["descr"] if r else None


def _target(q: str) -> tuple[str, str | None]:
    """(root8, cnpj14 or None) of a ticker / CNPJ / CNPJ root / LEI."""
    s = re.sub(r"[.\-/\s]", "", str(q or ""))
    if s.isdigit() and len(s) == 8:
        return s, None
    from . import secmaster
    cnpj, _name = secmaster.cnpj_of(q)
    if not cnpj:
        raise LookupError(f"CNPJ: sem CNPJ conhecido para {q} (cadastro CVM) / no known CNPJ for {q} (CVM registry)")
    return cnpj[:8], cnpj


def _tickers(root: str) -> list[str]:
    out = []
    for r in store.rows("SELECT ticker, cnpj FROM security WHERE cnpj IS NOT NULL"):
        if re.sub(r"\D", "", r["cnpj"] or "")[:8] == root:
            out.append(r["ticker"])
    return sorted(out)[:6]


def company(q: str) -> dict:
    root, cnpj = _target(q)
    with _reader() as conn:
        if conn is None:
            raise _no_data()
        meta = _meta(conn)
        emp = conn.execute("SELECT * FROM cnpj_empresa WHERE root=?", (root,)).fetchone()
        estabs = conn.execute("SELECT * FROM cnpj_estab WHERE root=?", (root,)).fetchall()
        if emp is None and not estabs:
            e = LookupError(f"CNPJ: raiz {root} fora da base carregada ({'parcial' if meta['partial'] else meta.get('month')}) / "
                            f"root {root} not in the loaded data")
            raise e
        hq = next((e for e in estabs if cnpj and e["cnpj"] == cnpj), None) or next((e for e in estabs if e["matriz"] == 1), None)
        by_sit: dict[str, int] = {}
        by_uf: dict[str, int] = {}
        for e in estabs:
            sit = cnpj_rf.SITUACAO.get((e["situacao"] or "").zfill(2), e["situacao"] or "—")
            by_sit[sit] = by_sit.get(sit, 0) + 1
            if sit == "ATIVA" and e["uf"]:
                by_uf[e["uf"]] = by_uf.get(e["uf"], 0) + 1
        hqd = None
        if hq is not None:
            sec_codes = [c for c in (hq["cnae_sec"] or "").split(",") if c.strip()]
            hqd = {"cnpj": hq["cnpj"], "fantasia": hq["fantasia"] or None,
                   "situacao": cnpj_rf.SITUACAO.get((hq["situacao"] or "").zfill(2), hq["situacao"]),
                   "data_situacao": _date(hq["data_situacao"]), "motivo": _code(conn, "motivo", hq["motivo"]),
                   "data_inicio": _date(hq["data_inicio"]),
                   "cnae": {"code": hq["cnae"], "descr": _code(conn, "cnae", hq["cnae"])},
                   "cnae_sec": [{"code": c, "descr": _code(conn, "cnae", c)} for c in sec_codes[:30]],
                   "address": " ".join(x for x in (hq["tipo_logradouro"], hq["logradouro"], hq["numero"], hq["complemento"]) if x) or None,
                   "bairro": hq["bairro"] or None, "cep": hq["cep"] or None, "uf": hq["uf"] or None,
                   "municipio": _code(conn, "municipio", hq["municipio"]) or hq["municipio"]}
        partners = conn.execute("SELECT tipo, count(*) AS n FROM cnpj_socio WHERE root=? GROUP BY tipo", (root,)).fetchall()
        counts = {r["tipo"]: r["n"] for r in partners}
        listed = conn.execute("SELECT 1 FROM cnpj_listed WHERE root=?", (root,)).fetchone() is not None
        out = {
            "root": root, "cnpj": (hq["cnpj"] if hq is not None else cnpj), "tickers": _tickers(root), "listed": listed,
            "razao": emp["razao"] if emp else None,
            "natureza": {"code": emp["natureza"], "descr": _code(conn, "natureza", emp["natureza"])} if emp else None,
            "capital": emp["capital"] if emp else None,
            "porte": cnpj_rf.PORTE.get(emp["porte"] or "", emp["porte"]) if emp else None,
            "hq": hqd,
            "establishments": {"total": len(estabs), "by_status": by_sit,
                               "active_by_uf": dict(sorted(by_uf.items(), key=lambda kv: -kv[1])[:27])},
            "partners": {"legal_entities": counts.get("1", 0), "natural_persons": counts.get("2", 0) if listed else None,
                         "foreign": counts.get("3", 0) if listed else None},
            "month": meta.get("month"), "partial": meta["partial"], "built_at": meta.get("built_at"),
            "source": "Receita Federal — Dados Abertos CNPJ", "source_url": meta.get("source"),
        }
    return out


def _date(s) -> str | None:
    s = str(s or "")
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if len(s) == 8 and s.isdigit() and s != "00000000" else None


def qsa(q: str) -> dict:
    """Partners of the viewed company (natural persons only for listed roots). Never indexed, never sent to ASK."""
    root, _ = _target(q)
    with _reader() as conn:
        if conn is None:
            raise _no_data()
        meta = _meta(conn)
        listed = conn.execute("SELECT 1 FROM cnpj_listed WHERE root=?", (root,)).fetchone() is not None
        rows = conn.execute("SELECT * FROM cnpj_socio WHERE root=? ORDER BY tipo, nome", (root,)).fetchall()
        kind = {"1": "PJ", "2": "PF", "3": "EXT"}
        out = [{"type": kind.get(r["tipo"], r["tipo"]), "name": r["nome"],
                "doc": r["doc"] if r["tipo"] == "1" else (r["doc"] or None),  # CPF arrives masked by the Receita (***123456**)
                "qualification": _code(conn, "qualif", r["qualif"]) or r["qualif"], "since": _date(r["data_entrada"]),
                "country": _code(conn, "pais", r["pais"]) if r["pais"] else None} for r in rows[:MAX_LIST]]
    return {"root": root, "listed": listed, "partners": out, "total": len(rows), "month": meta.get("month"),
            "partial": meta["partial"],
            "note": None if listed else "pessoas físicas só são guardadas para companhias listadas / natural persons are kept "
                                       "for listed companies only",
            "source": "Receita Federal — Dados Abertos CNPJ (QSA)"}


def group(q: str) -> dict:
    """Legal-entity group of a root: parents (PJ partners), subsidiaries / investees, siblings (other investees of the
    parents). Natural persons never appear here."""
    root, _ = _target(q)
    with _reader() as conn:
        if conn is None:
            raise _no_data()
        meta = _meta(conn)

        def name(r8: str) -> str | None:
            e = conn.execute("SELECT razao FROM cnpj_empresa WHERE root=?", (r8,)).fetchone()
            if e:
                return e["razao"]
            p = conn.execute("SELECT parent_name FROM cnpj_edge WHERE parent_root=? LIMIT 1", (r8,)).fetchone()
            return p["parent_name"] if p else None

        def node(r8: str, **kw) -> dict:
            listed = conn.execute("SELECT 1 FROM cnpj_listed WHERE root=?", (r8,)).fetchone() is not None
            return {"root": r8, "name": name(r8), "listed": listed, "tickers": _tickers(r8) if listed else [], **kw}

        parents = conn.execute("SELECT parent_root, parent_cnpj, parent_name, qualif, data_entrada FROM cnpj_edge WHERE child=? "
                               "ORDER BY parent_name LIMIT ?", (root, MAX_LIST)).fetchall()
        children = conn.execute("SELECT child, qualif, data_entrada FROM cnpj_edge WHERE parent_root=? GROUP BY child "
                                "ORDER BY child LIMIT ?", (root, MAX_LIST)).fetchall()
        prts = [r["parent_root"] for r in parents]
        sib = []
        if prts:
            marks = ",".join("?" * len(prts))
            sib = conn.execute(f"SELECT child, parent_root FROM cnpj_edge WHERE parent_root IN ({marks}) AND child <> ? "
                               f"GROUP BY child ORDER BY child LIMIT ?", (*prts, root, MAX_LIST)).fetchall()
        out = {
            "root": root, "name": name(root),
            "parents": [_named(node(r["parent_root"], cnpj=r["parent_cnpj"], qualification=_code(conn, "qualif", r["qualif"]),
                                    since=_date(r["data_entrada"])), r["parent_name"]) for r in parents],
            "children": [node(r["child"], qualification=_code(conn, "qualif", r["qualif"]), since=_date(r["data_entrada"]))
                         for r in children],
            "siblings": [node(r["child"], via=r["parent_root"]) for r in sib],
            "month": meta.get("month"), "partial": meta["partial"], "cap": MAX_LIST,
            "source": "Receita Federal — Dados Abertos CNPJ (sócios pessoa jurídica)",
        }
    return out


def _named(n: dict, fallback: str | None) -> dict:
    n["name"] = n["name"] or fallback
    return n


def status(check: bool = False) -> dict:
    with _reader() as conn:
        meta = _meta(conn) if conn is not None else None
    st = _load_state()
    out = {"loaded": meta, "job": job(), "resume": {"month": st.get("month"),
                                                     "parts_loaded": sorted(p for p, v in (st.get("parts") or {}).items() if v.get("loaded"))},
           "disk": disk(), "pack": {"name": PACK, "available": pack_available()}, "source_url": cnpj_rf.PAGE}
    if check:
        try:
            out["latest_month"] = cnpj_rf.latest_month()
        except SourceError as e:
            out["latest_error"] = str(e)
        out["update_available"] = bool(out.get("latest_month") and (not meta or meta.get("month") != out["latest_month"]
                                                                     or meta.get("partial")))
    return out


# ------------------------------------------------------------------ routes

def _flag(q, k) -> bool:
    return str((q or {}).get(k) or "").strip() not in ("", "0")


def h_status(q):
    return status(check=_flag(q, "check"))


def h_company(q, ident):
    return company(ident)


def h_qsa(q, ident):
    return qsa(ident)


def h_group(q, ident):
    return group(ident)


def h_ingest(body):
    return start(parse_request(body or {}))


def h_cancel(_body):
    _cancel.set()
    return {"cancelling": _job.get("state") == "running", "job": job()}


def h_clear(body):
    """Deletes the downloaded zips and the scratch file (not the loaded database unless all=true)."""
    if not (body or {}).get("confirm"):
        raise ValueError("CNPJ: confirme / confirm")
    if _job.get("state") == "running":
        raise ValueError("CNPJ: espere a carga terminar / wait for the load to finish")
    shutil.rmtree(root_dir() / "zip", ignore_errors=True)
    for f in root_dir().glob("work-*") if root_dir().exists() else []:
        with contextlib.suppress(OSError):
            f.unlink()
    if (body or {}).get("all"):
        with contextlib.suppress(OSError):
            db_path().unlink()
            _state_path().unlink()
    return {"disk": disk()}


ROUTES_GET = [
    (r"^/api/cnpj/status$", h_status),
    (r"^/api/cnpj/([A-Za-z0-9.\-]+)/qsa$", h_qsa),
    (r"^/api/cnpj/([A-Za-z0-9.\-]+)/group$", h_group),
    (r"^/api/cnpj/([A-Za-z0-9.\-]+)$", h_company),
]
ROUTES_POST = [
    (r"^/api/cnpj/ingest$", h_ingest),
    (r"^/api/cnpj/cancel$", h_cancel),
    (r"^/api/cnpj/clear$", h_clear),
]
