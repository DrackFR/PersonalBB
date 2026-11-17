"""HDSI: institutional holders of a US stock from SEC Form 13F, and each manager's reported portfolio.

Source: the SEC's quarterly Form 13F data sets (sources/edgar13f.py), public domain. Managers with over US$100M in
13(f) securities report their long US-listed equity positions (plus listed options and some convertibles) within 45
days of each quarter end; the SEC publishes every filing of three months in one ~100 MB zip.

Build (POST /api/13f/build, a background job, one at a time): scrape the data-sets page, download the newest set
(and the one before when asked for, or when its zip is still on disk) by a streaming write to a temp file renamed into
raw/sec_edgar/13f/, read INFOTABLE.tsv from the zip on disk as a stream, and load a SEPARATE sqlite file under
DATA_DIR/sec13f/ (a re-downloadable public cache; the user's state database is never touched). The new file is built
beside the old one and renamed over it at the end, so readers never see a half-built base. GET routes never download
or write anything (ASK and MCP clients may call them): before the first build they answer state "not_built".

Rules applied while loading:
  * VALUE is in dollars for filings made from 2023-01-03 on and in thousands before (by FILING_DATE).
  * Several INFOTABLE rows of one (filing, CUSIP) — split by other managers or discretion — are summed.
  * Rows with PUTCALL (listed options) are kept apart: they never count in shares, value or the ranking; the panel
    shows the put/call value next to each holder.
  * SSHPRNAMTTYPE PRN (principal amount: convertibles) adds to value but not to shares.
  * Amendments, per filer CIK and report period, in filing order: an original 13F-HR or a 13F-HR/A RESTATEMENT
    replaces everything before it; a 13F-HR/A NEW HOLDINGS adds its rows. An amendment without a type is taken as a
    restatement. Rules run over every set loaded, so an amendment in the newer set fixes a filing in the older one.
    13F-NT (notice: holdings reported by another manager) has no holdings.
  * The reporting period of a set is the most common PERIODOFREPORT of its original 13F-HR filings (late filings for
    older quarters stay in the base but are not ranked). Change vs the previous quarter needs the previous set.
Ticker -> CUSIP: union of the newest Fails-to-Deliver files (latest symbol per CUSIP); ?cusip= overrides.
Fixtures mode builds the same pipeline offline from a tiny synthetic zip (FICTIONAL managers and issuers, labelled).

Routes are exposed via ROUTES_GET / ROUTES_POST for app.py to mount.
"""

import contextlib
import io
import os
import re
import sqlite3
import sys
import threading
import time
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

from . import config, net
from .net import SourceError, now_iso
from .sources import edgar13f as src

SOURCE = "SEC EDGAR — Form 13F data sets"
FIXTURE_SOURCE = "FIXTURE (sintético) — 13F"
DOLLARS_FROM = "2023-01-03"  # filings from this date report VALUE in dollars, before in thousands
FTD_FILES = 12
KEEP_SETS = 2
SCHEMA = 1
_BR = re.compile(r"^[A-Z]{4}\d{1,2}[A-Z]?$")
_CUSIP = re.compile(r"^[0-9A-Z]{8}[0-9]$")


def _fixtures() -> bool:
    return config.MODE == "fixtures"


def db_path() -> Path:
    return config.DATA_DIR / "sec13f" / ("thirteenf_fixture.sqlite" if _fixtures() else "thirteenf.sqlite")


def zip_folder() -> Path:
    return net.raw_root() / "sec_edgar" / "13f"


# ------------------------------------------------------------------ job state

_job_lock = threading.Lock()  # held while a build runs
_state_lock = threading.Lock()
_job: dict = {"state": "idle"}


def _set_job(**kw) -> None:
    with _state_lock:
        _job.update(kw, updated_at=now_iso())


def job() -> dict:
    with _state_lock:
        return dict(_job)


# ------------------------------------------------------------------ schema / build

def _ddl() -> str:
    """Tables of the build database (its own file, never personalbb.sqlite: kept inside a function so nothing that scans
    module-level DDL strings runs it against the state database)."""
    return """
CREATE TABLE f13_meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE f13_dataset (name TEXT PRIMARY KEY, url TEXT, start TEXT, "end" TEXT, label TEXT, role TEXT, bytes INTEGER,
  main_period TEXT, filings INTEGER, rows_read INTEGER, rows_skipped INTEGER, loaded_at TEXT);
CREATE TABLE f13_submission (id INTEGER PRIMARY KEY, accession TEXT UNIQUE NOT NULL, cik INTEGER, manager TEXT, form TEXT,
  filing_date TEXT, period TEXT, is_amendment INTEGER, amendment_no INTEGER, amendment_type TEXT, report_type TEXT,
  dataset TEXT, value_mult INTEGER, effective INTEGER NOT NULL DEFAULT 0, total_value INTEGER, positions INTEGER);
CREATE TABLE f13_holding (sub_id INTEGER NOT NULL, cusip TEXT NOT NULL, value INTEGER, shares INTEGER, prn INTEGER,
  put_value INTEGER, call_value INTEGER, put_shares INTEGER, call_shares INTEGER);
CREATE TABLE f13_issuer (cusip TEXT PRIMARY KEY, name TEXT, class TEXT, figi TEXT);
CREATE TABLE f13_ftd (cusip TEXT PRIMARY KEY, symbol TEXT, skey TEXT, description TEXT, last_date TEXT);
"""


INDEXES = """
CREATE INDEX f13_holding_cusip ON f13_holding(cusip, sub_id);
CREATE INDEX f13_holding_sub ON f13_holding(sub_id);
CREATE INDEX f13_submission_cik ON f13_submission(cik, period);
CREATE INDEX f13_submission_period ON f13_submission(period, effective);
CREATE INDEX f13_ftd_skey ON f13_ftd(skey, last_date);
"""


def _int(v) -> int:
    v = (v or "").strip().replace(",", "")
    if not v:
        return 0
    try:
        return int(v)
    except ValueError:
        try:
            return int(round(float(v)))
        except ValueError:
            return 0


def _load_set(conn: sqlite3.Connection, zpath: Path, info: dict, role: str, progress) -> dict:
    """Submissions, cover pages and the aggregated INFOTABLE of one data set into the build database."""
    issuers: defaultdict[str, Counter] = defaultdict(Counter)
    figis: dict[str, str] = {}
    with zipfile.ZipFile(zpath) as z:
        subs: dict[str, dict] = {}
        for r in src.tsv_rows(z, "SUBMISSION.tsv"):
            acc = r.get("ACCESSION_NUMBER", "").strip()
            if acc:
                subs[acc] = {"cik": _int(r.get("CIK")), "form": (r.get("SUBMISSIONTYPE") or "").strip().upper(),
                             "filing_date": src.sec_date(r.get("FILING_DATE")), "period": src.sec_date(r.get("PERIODOFREPORT"))}
        for r in src.tsv_rows(z, "COVERPAGE.tsv"):
            s = subs.get(r.get("ACCESSION_NUMBER", "").strip())
            if s is None:
                continue
            s["manager"] = (r.get("FILINGMANAGER_NAME") or "").strip()
            s["is_amendment"] = 1 if (r.get("ISAMENDMENT") or "").strip().upper() in ("Y", "YES", "TRUE", "1") else 0
            s["amendment_no"] = _int(r.get("AMENDMENTNO")) or None
            s["amendment_type"] = (r.get("AMENDMENTTYPE") or "").strip().upper() or None
            s["report_type"] = (r.get("REPORTTYPE") or "").strip().upper() or None
            s["period"] = s["period"] or src.sec_date(r.get("REPORTCALENDARORQUARTER"))
        ids: dict[str, tuple[int, int]] = {}
        known = {row[0] for row in conn.execute("SELECT accession FROM f13_submission")}
        for acc, s in subs.items():
            if acc in known:  # the same filing in two sets (should not happen): first load wins
                continue
            if s["form"].endswith("/A"):
                s["is_amendment"] = 1
            mult = 1 if (s["filing_date"] or "9999") >= DOLLARS_FROM else 1000
            cur = conn.execute(
                "INSERT INTO f13_submission (accession, cik, manager, form, filing_date, period, is_amendment, amendment_no, "
                "amendment_type, report_type, dataset, value_mult) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (acc, s["cik"], s.get("manager"), s["form"], s["filing_date"], s["period"], s.get("is_amendment", 0),
                 s.get("amendment_no"), s.get("amendment_type"), s.get("report_type"), info["name"], mult))
            ids[acc] = (cur.lastrowid, mult)
        originals = Counter(s["period"] for s in subs.values() if s["form"] == "13F-HR" and s["period"])
        main = originals.most_common(1)[0][0] if originals else None

        # INFOTABLE: aggregated per (filing, CUSIP) while the rows of one filing are contiguous (they are, in practice);
        # a filing that shows up again later is marked dirty and re-aggregated in SQL at the end.
        flushed: set[str] = set()
        dirty: set[int] = set()
        acc_cur, buf = None, {}
        read = skipped = 0
        sql = "INSERT INTO f13_holding VALUES (?,?,?,?,?,?,?,?,?)"

        def flush():
            if acc_cur is None or not buf:
                return
            sid = ids[acc_cur][0]
            conn.executemany(sql, [(sid, c, *v) for c, v in buf.items()])

        t_last = time.monotonic()
        for r in src.tsv_rows(z, "INFOTABLE.tsv"):
            read += 1
            acc = r.get("ACCESSION_NUMBER", "").strip()
            if acc != acc_cur:
                flush()
                if acc_cur is not None:
                    flushed.add(acc_cur)
                acc_cur, buf = acc, {}
                if acc in flushed and acc in ids:
                    dirty.add(ids[acc][0])
            if acc not in ids:
                skipped += 1
                continue
            cusip = (r.get("CUSIP") or "").strip().upper()
            if not cusip:
                skipped += 1
                continue
            mult = ids[acc][1]
            value = _int(r.get("VALUE")) * mult
            amt = _int(r.get("SSHPRNAMT"))
            prn = (r.get("SSHPRNAMTTYPE") or "").strip().upper() == "PRN"
            pc = (r.get("PUTCALL") or "").strip().upper()
            v = buf.get(cusip)
            if v is None:
                v = buf[cusip] = [0, 0, 0, 0, 0, 0, 0]  # value, shares, prn, put_value, call_value, put_sh, call_sh
            if pc == "PUT":
                v[3] += value
                v[5] += amt
            elif pc == "CALL":
                v[4] += value
                v[6] += amt
            else:
                v[0] += value
                if prn:
                    v[2] += amt
                else:
                    v[1] += amt
            # Filers spell issuers their own way ("BERKSHIREHATHAWAYCLASSCLASSB"): the most common spelling wins.
            issuers[cusip][((r.get("NAMEOFISSUER") or "").strip(), (r.get("TITLEOFCLASS") or "").strip())] += 1
            if cusip not in figis and (r.get("FIGI") or "").strip():
                figis[cusip] = r["FIGI"].strip()
            if read % 50000 == 0 and progress and time.monotonic() - t_last > 0.5:
                t_last = time.monotonic()
                progress(rows=read)
        flush()
    if dirty:
        marks = ",".join("?" * len(dirty))
        conn.execute("DROP TABLE IF EXISTS f13_agg")
        conn.execute(f"CREATE TABLE f13_agg AS SELECT sub_id, cusip, SUM(value) value, SUM(shares) shares, SUM(prn) prn, "
                     f"SUM(put_value) pv, SUM(call_value) cv, SUM(put_shares) ps, SUM(call_shares) cs FROM f13_holding "
                     f"WHERE sub_id IN ({marks}) GROUP BY sub_id, cusip", tuple(dirty))
        conn.execute(f"DELETE FROM f13_holding WHERE sub_id IN ({marks})", tuple(dirty))
        conn.execute("INSERT INTO f13_holding SELECT * FROM f13_agg")
        conn.execute("DROP TABLE f13_agg")
    conn.executemany("INSERT OR IGNORE INTO f13_issuer VALUES (?,?,?,?)",
                     [(c, *cnt.most_common(1)[0][0], figis.get(c)) for c, cnt in issuers.items()])
    conn.execute("INSERT INTO f13_dataset VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                 (info["name"], info.get("url"), info.get("start"), info.get("end"), info.get("label"), role,
                  zpath.stat().st_size, main, len(ids), read, skipped, now_iso()))
    if progress:
        progress(rows=read)
    return {"name": info["name"], "main_period": main, "filings": len(ids), "rows": read, "skipped": skipped}


def resolve_effective(conn: sqlite3.Connection) -> None:
    """Flag the filings whose holdings count, per (filer CIK, period), by the amendment rules (module docstring)."""
    groups: dict[tuple, list] = defaultdict(list)
    for sid, cik, period, fdate, acc, form, amend, atype in conn.execute(
            "SELECT id, cik, period, filing_date, accession, form, is_amendment, amendment_type FROM f13_submission "
            "WHERE form LIKE '13F-HR%' AND period IS NOT NULL"):
        groups[(cik, period)].append((fdate or "", acc, sid, bool(amend) or form.endswith("/A"), atype))
    eff: list[int] = []
    for items in groups.values():
        items.sort()
        cur: list[int] = []
        for _, _, sid, amend, atype in items:
            if amend and atype == "NEW HOLDINGS":
                cur.append(sid)
            else:
                cur = [sid]
        eff += cur
    conn.execute("UPDATE f13_submission SET effective = 0")
    conn.executemany("UPDATE f13_submission SET effective = 1 WHERE id = ?", [(i,) for i in eff])


def _finish(conn: sqlite3.Connection, ftd: dict, loaded: list[dict], fixture: bool, ftd_files: list[str]) -> None:
    conn.executemany("INSERT OR REPLACE INTO f13_ftd VALUES (?,?,?,?,?)",
                     [(c, r["symbol"], src.symbol_key(r["symbol"]), r.get("description"), r["date"]) for c, r in ftd.items()])
    resolve_effective(conn)
    for stmt in filter(None, (x.strip() for x in INDEXES.split(";"))):  # executescript would commit the build
        conn.execute(stmt)
    conn.execute("UPDATE f13_submission SET total_value = t.v, positions = t.n FROM (SELECT sub_id, SUM(value) v, "
                 "SUM(value > 0 OR shares > 0 OR prn > 0) n FROM f13_holding GROUP BY sub_id) t WHERE t.sub_id = f13_submission.id")
    latest = loaded[0]["main_period"] if loaded else None
    prev = next((x["main_period"] for x in loaded[1:] if x["main_period"] and x["main_period"] != latest), None)
    meta = {"schema": str(SCHEMA), "built_at": now_iso(), "latest_period": latest or "", "previous_period": prev or "",
            "latest_set": loaded[0]["name"] if loaded else "", "fixture": "1" if fixture else "0",
            "ftd_files": ",".join(ftd_files), "source": FIXTURE_SOURCE if fixture else SOURCE}
    conn.executemany("INSERT OR REPLACE INTO f13_meta VALUES (?,?)", list(meta.items()))
    conn.execute("ANALYZE")


def _replace(tmp: Path, dest: Path, tries: int = 50) -> None:
    """Rename the finished build over the live file; on Windows a reader holding it open makes this fail briefly."""
    for i in range(tries):
        try:
            os.replace(tmp, dest)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.2)


ORPHAN_AGE_NT = 120  # s: on Windows a running build holds its file open (unlink fails); a closed one is an orphan
ORPHAN_AGE = 6 * 3600  # elsewhere an open file can be unlinked: only files untouched for hours


def sweep_building(dest: Path | None = None) -> list[str]:
    """Delete leftover '<db>.<pid>.building' files: ours (same pid; called before our build opens its own), and other
    workers' orphans (a worker killed mid-build, or a failed swap). Another worker's build in progress is left alone:
    on Windows sqlite holds its file open, so the unlink fails, and a just-closed file waiting for its swap is younger
    than ORPHAN_AGE_NT; elsewhere only files older than ORPHAN_AGE go. Dev slots share the data dir, hence the care.
    Never creates anything. Returns the names removed."""
    dest = dest or db_path()
    if not dest.parent.is_dir():
        return []
    mine = dest.with_name(dest.name + f".{os.getpid()}.building")
    min_age = ORPHAN_AGE_NT if os.name == "nt" else ORPHAN_AGE
    gone = []
    for old in dest.parent.glob(dest.name + ".*.building"):
        try:
            if old == mine or time.time() - old.stat().st_mtime > min_age:
                old.unlink()
                gone.append(old.name)
        except OSError:
            continue
    return gone


def build_from(zips: list[tuple[Path, dict]], ftd: dict, fixture: bool = False, progress=None,
               ftd_files: list[str] = ()) -> dict:
    """Load data sets (newest first: [(zip path, dataset info)]) and a CUSIP->symbol map into a new database file and
    swap it in. Synchronous; the POST route runs it on a thread through run_build."""
    dest = db_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + f".{os.getpid()}.building")
    sweep_building(dest)
    conn = sqlite3.connect(tmp, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode=OFF")
        conn.execute("PRAGMA synchronous=OFF")
        conn.execute("PRAGMA cache_size=-200000")
        conn.execute("PRAGMA temp_store=FILE")
        conn.executescript(_ddl())
        conn.execute("BEGIN")
        loaded = []
        for i, (zp, info) in enumerate(zips):
            if progress:
                progress(phase=f"load {info['name']}", rows=0)
            loaded.append(_load_set(conn, zp, info, "latest" if i == 0 else "previous", progress))
        if progress:
            progress(phase="index")
        _finish(conn, ftd, loaded, fixture, list(ftd_files))
        conn.execute("COMMIT")
        conn.execute("PRAGMA journal_mode=DELETE")
    except BaseException:
        conn.close()
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
    conn.close()
    if progress:
        progress(phase="swap")
    try:
        _replace(tmp, dest)
    except BaseException:  # the live base stays as it was; never leave a full-size orphan behind
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
    return {"datasets": loaded, "db_bytes": dest.stat().st_size}


# ------------------------------------------------------------------ fixtures (synthetic, offline)

def make_zip(tables: dict[str, list[dict]]) -> bytes:
    """A 13F-style zip from {member name: rows}; columns from the first row of each table."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, rows in tables.items():
            cols = list(rows[0]) if rows else []
            lines = ["\t".join(cols)] + ["\t".join(str(r.get(c, "")) for c in cols) for r in rows]
            z.writestr(name, "\n".join(lines) + "\n")
    return out.getvalue()


FIXTURE_ISSUERS = [("000000DM1", "DEMO", "DEMONSTRACAO CORP (FICTICIA)"), ("000000FC2", "FICT", "FICTICIA INDUSTRIES (FICTICIA)"),
                   ("000000TS3", "TEST", "TESTE HOLDINGS (FICTICIA)")]


def fixture_tables(period: str, filed: str, prefix: str, scale: float) -> dict[str, list[dict]]:
    """Synthetic data set: four FICTIONAL managers holding three FICTIONAL issuers."""
    mon = {"03": "MAR", "06": "JUN", "09": "SEP", "12": "DEC"}
    p = f"{period[8:]}-{mon.get(period[5:7], 'JUN')}-{period[:4]}"
    f = f"{filed[8:]}-{['JAN','FEB','MAR','APR','MAY','JUN','JUL','AUG','SEP','OCT','NOV','DEC'][int(filed[5:7]) - 1]}-{filed[:4]}"
    managers = [(9000001, "GESTORA FICTICIA ALFA (FIXTURE)"), (9000002, "GESTORA FICTICIA BETA (FIXTURE)"),
                (9000003, "GESTORA FICTICIA GAMA (FIXTURE)"), (9000004, "GESTORA FICTICIA DELTA (FIXTURE)")]
    subs, cover, info = [], [], []
    for i, (cik, name) in enumerate(managers):
        acc = f"{prefix}-{i:06d}"
        subs.append({"ACCESSION_NUMBER": acc, "FILING_DATE": f, "SUBMISSIONTYPE": "13F-HR", "CIK": cik, "PERIODOFREPORT": p})
        cover.append({"ACCESSION_NUMBER": acc, "REPORTCALENDARORQUARTER": p, "ISAMENDMENT": "N", "AMENDMENTNO": "",
                      "AMENDMENTTYPE": "", "FILINGMANAGER_NAME": name, "REPORTTYPE": "13F HOLDINGS REPORT"})
        for j, (cusip, _, issuer) in enumerate(FIXTURE_ISSUERS):
            if (i + j) % 4 == 3:
                continue
            sh = int((i + 1) * (j + 2) * 100000 * scale)
            info.append({"ACCESSION_NUMBER": acc, "INFOTABLE_SK": len(info) + 1, "NAMEOFISSUER": issuer, "TITLEOFCLASS": "COM",
                         "CUSIP": cusip, "FIGI": "", "VALUE": sh * (50 + 10 * j), "SSHPRNAMT": sh, "SSHPRNAMTTYPE": "SH",
                         "PUTCALL": "", "INVESTMENTDISCRETION": "SOLE", "OTHERMANAGER": "", "VOTING_AUTH_SOLE": sh,
                         "VOTING_AUTH_SHARED": 0, "VOTING_AUTH_NONE": 0})
        if i == 1:
            info.append({**info[-1], "INFOTABLE_SK": len(info) + 1, "CUSIP": FIXTURE_ISSUERS[0][0],
                         "NAMEOFISSUER": FIXTURE_ISSUERS[0][2], "VALUE": 250000, "SSHPRNAMT": 5000, "PUTCALL": "Put"})
    return {"SUBMISSION.tsv": subs, "COVERPAGE.tsv": cover, "INFOTABLE.tsv": info}


def _fixture_build(progress) -> dict:
    folder = zip_folder()
    folder.mkdir(parents=True, exist_ok=True)
    sets = [({"name": "fixture_latest_form13f.zip", "start": "2026-06-01", "end": "2026-08-31", "label": "FIXTURE 2026 Q2"},
             fixture_tables("2026-06-30", "2026-08-10", "0009999999-26", 1.0)),
            ({"name": "fixture_previous_form13f.zip", "start": "2026-03-01", "end": "2026-05-31", "label": "FIXTURE 2026 Q1"},
             fixture_tables("2026-03-31", "2026-05-12", "0009999998-26", 0.8))]
    zips = []
    for info, tables in sets:
        p = folder / info["name"]
        net._atomic_write(p, make_zip(tables))
        zips.append((p, {**info, "url": None}))
    ftd = {c: {"symbol": s, "description": d, "date": "2026-10-15"} for c, s, d in FIXTURE_ISSUERS}
    return build_from(zips, ftd, fixture=True, progress=progress, ftd_files=["fixture"])


# ------------------------------------------------------------------ live build job

def _local_zip(info: dict) -> Path | None:
    p = zip_folder() / info["name"]
    if not p.is_file():
        return None
    try:
        with zipfile.ZipFile(p) as z:
            z.namelist()
        return p
    except (zipfile.BadZipFile, OSError):
        return None


def build(refresh: bool = False, previous: bool | None = None, progress=None) -> dict:
    """The whole build: listing, downloads, FTD map, load, swap. previous: True = also the set before the newest
    (another ~100 MB), None = only when its zip is already on disk, False = never."""
    progress = progress or (lambda **kw: None)
    if _fixtures():
        return _fixture_build(progress)
    progress(phase="listing")
    sets = src.fetch_listing(ttl=0 if refresh else 12 * 3600)
    latest = sets[0]
    want = [latest]
    if len(sets) > 1 and previous is not False and (previous or _local_zip(sets[1])):
        want.append(sets[1])
    cur = _read_meta()
    if (not refresh and cur and cur.get("latest_set") == latest["name"] and cur.get("fixture") != "1"
            and (len(want) == 1 or cur.get("previous_period"))):
        return {"up_to_date": True, "latest_set": latest["name"]}
    zips = []
    for info in want:
        p = _local_zip(info)
        if p is None:
            p = zip_folder() / info["name"]
            progress(phase=f"download {info['name']}", bytes_done=0, bytes_total=0)
            src.download(info["url"], p, progress=lambda done, total: progress(bytes_done=done, bytes_total=total))
        zips.append((p, info))
    progress(phase="ftd")
    ftd, used = src.fetch_ftd_map(zip_folder(), FTD_FILES, ttl_listing=0 if refresh else 12 * 3600)
    out = build_from(zips, ftd, progress=progress, ftd_files=used)
    keep = {info["name"].lower() for info in sets[:KEEP_SETS]}
    for old in zip_folder().glob("*_form13f.zip"):  # older sets are not used any more
        if old.name.lower() not in keep:
            with contextlib.suppress(OSError):
                old.unlink()
                old.with_name(old.name + net.META_SUFFIX).unlink()
    return out


_PATHISH = re.compile(r"""(?:\b[A-Za-z]:[\\/]|\\\\|~[\\/]|/(?:Users|home|root|tmp|var|private|mnt|Volumes)/)[^'"\n]*""")


def _job_error(e: BaseException) -> str:
    """The failure as /api/13f/status shows it (a public route: ASK and MCP read it): no local file paths, which name
    the Windows user folder. An OSError keeps its type, errno and system message (strerror has no file name); any other
    text is scrubbed of path-shaped parts. The full text goes to the worker's own log only."""
    if isinstance(e, OSError):
        detail = e.strerror or "erro de E/S"
        if e.errno is not None:
            detail = f"errno {e.errno}: {detail}"
        return f"{type(e).__name__}: falha de arquivo na base 13F ({detail})"
    return f"{type(e).__name__}: {_PATHISH.sub('<caminho local>', str(e))}"


def run_build(refresh: bool = False, previous: bool | None = None) -> None:
    """Thread body: runs build() under the job lock and records the outcome in the job state."""
    try:
        def progress(**kw):
            _set_job(**kw)
        out = build(refresh, previous, progress)
        _set_job(state="done", phase="done", finished_at=now_iso(), result=out, error=None)
    except SourceError as e:
        _set_job(state="error", finished_at=now_iso(), error=str(e))
    except Exception as e:  # noqa: BLE001 — the job reports any failure instead of dying silently
        print(f"13F build failed: {type(e).__name__}: {e}", file=sys.stderr, flush=True)  # local log only
        _set_job(state="error", finished_at=now_iso(), error=_job_error(e))
    finally:
        _job_lock.release()


def start_build(refresh: bool = False, previous: bool | None = None) -> dict:
    if not _job_lock.acquire(blocking=False):
        return {**status(), "started": False, "message": "já existe uma construção em andamento / a build is already in progress"}
    with _state_lock:
        _job.clear()
        _job.update(state="running", phase="starting", started_at=now_iso(), bytes_done=0, bytes_total=0, rows=0,
                    error=None, refresh=refresh, previous=previous, updated_at=now_iso())
    try:
        threading.Thread(target=run_build, args=(refresh, previous), daemon=True, name="13f-build").start()
    except BaseException:
        _job_lock.release()
        raise
    return {**status(), "started": True}


# ------------------------------------------------------------------ read side (no side effects)

def _ro() -> sqlite3.Connection | None:
    """Read-only connection to the built base, or None when there is none. Never creates the file or its folder."""
    p = db_path()
    if not p.is_file():
        return None
    try:
        conn = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("SELECT 1 FROM f13_meta LIMIT 1")
        return conn
    except sqlite3.Error:
        return None


@contextlib.contextmanager
def _reader():
    conn = _ro()
    try:
        yield conn
    finally:
        if conn is not None:
            conn.close()


def _read_meta() -> dict | None:
    with _reader() as conn:
        if conn is None:
            return None
        return {r["k"]: r["v"] for r in conn.execute("SELECT k, v FROM f13_meta")}


def status() -> dict:
    """Build state, base contents and the running job; touches nothing."""
    j = job()
    with _reader() as conn:
        if conn is None:
            base = None
        else:
            meta = {r["k"]: r["v"] for r in conn.execute("SELECT k, v FROM f13_meta")}
            sets = [dict(r) for r in conn.execute("SELECT name, label, start, \"end\", role, bytes, main_period, filings, "
                                                  "rows_read, loaded_at FROM f13_dataset ORDER BY \"end\" DESC")]
            base = {"built_at": meta.get("built_at"), "latest_period": meta.get("latest_period") or None,
                    "previous_period": meta.get("previous_period") or None, "datasets": sets,
                    "fixture": meta.get("fixture") == "1", "source": meta.get("source"),
                    "filings": conn.execute("SELECT COUNT(*) FROM f13_submission").fetchone()[0],
                    "managers": conn.execute("SELECT COUNT(DISTINCT cik) FROM f13_submission WHERE effective = 1").fetchone()[0],
                    "ftd_cusips": conn.execute("SELECT COUNT(*) FROM f13_ftd").fetchone()[0],
                    "ftd_files": [x for x in (meta.get("ftd_files") or "").split(",") if x],
                    "db_bytes": db_path().stat().st_size}
    state = "building" if j.get("state") == "running" else "ready" if base else "error" if j.get("state") == "error" else "not_built"
    out = {"state": state, "base": base, "job": j if j.get("state") != "idle" else None,
           "fixture": _fixtures(), "source": FIXTURE_SOURCE if _fixtures() else SOURCE}
    if base is None:
        out["download"] = {"approx_bytes": src.APPROX_ZIP_BYTES, "how": "POST /api/13f/build",
                           "note": "Base 13F ainda não construída: o download (~100 MB por trimestre, da SEC) só começa "
                                   "quando você pedir (POST /api/13f/build; {\"previous\": true} inclui o trimestre anterior "
                                   "para a variação)."}
    return out


def _not_built(extra: dict | None = None) -> dict:
    return {**status(), "rows": [], **(extra or {})}


def us_symbol(ticker: str) -> str:
    """'AAPL.US' / 'AAPL US' / 'aapl' -> 'AAPL'; Brazilian and other non-US ids are refused."""
    t = (ticker or "").strip().upper()
    if t.endswith(".US") or t.endswith(" US"):
        t = t[:-3]
    elif "." in t and t.rsplit(".", 1)[1] in ("SA", "YF", "CRYPTO", "CR", "PERP", "CIX", "BR"):
        raise ValueError(f"{ticker}: 13F cobre só ações listadas nos EUA (ex.: AAPL US) / {ticker}: 13F covers only US-listed stocks (e.g. AAPL US)")
    if _BR.match(t) or t.endswith(".SA"):
        raise ValueError(f"{ticker}: 13F cobre só ações listadas nos EUA (ex.: AAPL US); para B3 use HDS / FHLD")
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-/]{0,9}", t):
        raise ValueError(f"{ticker}: ticker inválido (ex.: AAPL US) / {ticker}: invalid ticker (e.g. AAPL US)")
    return t


def _cusip(conn, ticker: str, override: str | None, period: str | None) -> tuple[str, str]:
    if override:
        c = override.strip().upper()
        if not _CUSIP.match(c):
            raise ValueError(f"{override}: CUSIP inválido (9 caracteres, ex.: 037833100) / {override}: invalid CUSIP (9 characters, e.g. 037833100)")
        return c, "manual"
    key = src.symbol_key(ticker)
    cands = [r["cusip"] for r in conn.execute("SELECT cusip FROM f13_ftd WHERE skey = ? ORDER BY last_date DESC", (key,))]
    if not cands:
        raise LookupError(f"{ticker}: CUSIP não encontrado nos arquivos de fails-to-deliver da SEC; informe ?cusip= / {ticker}: CUSIP not found in the SEC fails-to-deliver files; provide ?cusip=")
    for c in cands:  # a reused symbol: the CUSIP that 13F filers actually report this quarter
        if conn.execute("SELECT 1 FROM f13_holding h JOIN f13_submission s ON s.id = h.sub_id WHERE h.cusip = ? "
                        "AND s.effective = 1 AND s.period = ? LIMIT 1", (c, period)).fetchone():
            return c, "ftd"
    return cands[0], "ftd"


def _positions_by_cik(conn, cusip: str, period: str | None) -> dict[int, dict]:
    out: dict[int, dict] = {}
    if not period:
        return out
    for r in conn.execute(
            "SELECT s.cik, s.manager, s.filing_date, s.accession, s.form, s.is_amendment, s.amendment_type, "
            "h.value, h.shares, h.prn, h.put_value, h.call_value, h.put_shares, h.call_shares "
            "FROM f13_holding h JOIN f13_submission s ON s.id = h.sub_id WHERE h.cusip = ? AND s.effective = 1 AND s.period = ? "
            "ORDER BY s.filing_date", (cusip, period)):
        p = out.setdefault(r["cik"], {"cik": r["cik"], "value": 0, "shares": 0, "prn": 0, "put_value": 0, "call_value": 0,
                                      "put_shares": 0, "call_shares": 0, "filings": []})
        for k in ("value", "shares", "prn", "put_value", "call_value", "put_shares", "call_shares"):
            p[k] += r[k] or 0
        p.update(manager=r["manager"], filed=r["filing_date"], accession=r["accession"])
        p["filings"].append({"accession": r["accession"], "form": r["form"], "filed": r["filing_date"],
                             "amendment_type": r["amendment_type"] if r["is_amendment"] else None})
    return out


def _filers(conn, period: str | None) -> set[int]:
    if not period:
        return set()
    return {r[0] for r in conn.execute("SELECT DISTINCT cik FROM f13_submission WHERE effective = 1 AND period = ?", (period,))}


def _link(cik: int, accession: str) -> str:
    return f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/"


def holders(ticker: str, cusip: str | None = None, limit: int = 50) -> dict:
    sym = us_symbol(ticker)
    limit = max(1, min(int(limit), 500))
    with _reader() as conn:
        if conn is None:
            return _not_built({"ticker": sym})
        meta = {r["k"]: r["v"] for r in conn.execute("SELECT k, v FROM f13_meta")}
        period, prev = meta.get("latest_period") or None, meta.get("previous_period") or None
        c, how = _cusip(conn, sym, cusip, period)
        iss = conn.execute("SELECT name, class FROM f13_issuer WHERE cusip = ?", (c,)).fetchone()
        mapped = conn.execute("SELECT symbol FROM f13_ftd WHERE cusip = ?", (c,)).fetchone()
        cur = _positions_by_cik(conn, c, period)
        before = _positions_by_cik(conn, c, prev) if prev else {}
        prev_filers = _filers(conn, prev) if prev else set()
        cur_filers = _filers(conn, period)
    long_ = {k: p for k, p in cur.items() if p["value"] > 0 or p["shares"] > 0 or p["prn"] > 0}
    total_value = sum(p["value"] for p in long_.values())
    total_shares = sum(p["shares"] for p in long_.values())
    rows = []
    for p in sorted(long_.values(), key=lambda p: (-p["value"], -p["shares"])):
        b = before.get(p["cik"])
        if not prev:
            change, tag = None, None
        elif b and (b["shares"] or b["value"]):
            change = p["shares"] - b["shares"]
            tag = "up" if change > 0 else "down" if change < 0 else "same"
        elif p["cik"] in prev_filers:
            change, tag = p["shares"], "new"
        else:
            change, tag = None, "no_prev_filing"
        amended = [f for f in p["filings"] if f["amendment_type"]]
        rows.append({"cik": p["cik"], "manager": p["manager"], "period": period, "filed": p["filed"],
                     "accession": p["accession"], "link": _link(p["cik"], p["accession"]), "shares": p["shares"],
                     "prn": p["prn"] or None, "value_usd": p["value"],
                     "pct_of_reported": p["value"] / total_value if total_value else None,
                     "prev_shares": b["shares"] if b else (0 if tag == "new" else None), "change_shares": change,
                     "change_pct": (change / b["shares"]) if (b and b["shares"] and change is not None) else None,
                     "change": tag, "put_value_usd": p["put_value"] or None, "call_value_usd": p["call_value"] or None,
                     "amended": bool(amended), "amendments": [f["amendment_type"] for f in amended]})
    exits = []
    if prev:
        for k, b in before.items():
            if k not in long_ and k in cur_filers and (b["shares"] or b["value"]):
                exits.append({"cik": k, "manager": b["manager"], "prev_shares": b["shares"], "prev_value_usd": b["value"]})
        exits.sort(key=lambda x: -x["prev_value_usd"])
    prev_long = [b for b in before.values() if b["value"] > 0 or b["shares"] > 0]
    opt_only = [p for k, p in cur.items() if k not in long_]
    notes = ["Form 13F: posições compradas em ações dos EUA de gestoras com mais de US$100 milhões; trimestral, entregue "
             "até 45 dias após o fim do trimestre. Não inclui vendas a descoberto, nem investidores abaixo do limite.",
             "Valores em US$ como declarados (preço do fim do trimestre). Opções (puts/calls) ficam fora de ações, valor e % "
             "— aparecem à parte.",
             "Emendas: RESTATEMENT substitui o original; NEW HOLDINGS soma ao original."]
    if not prev:
        notes.append("Sem o trimestre anterior na base: variação indisponível (construa com o trimestre anterior).")
    if how == "ftd":
        notes.append(f"CUSIP {c} pelo símbolo {mapped['symbol'] if mapped else sym} nos arquivos de fails-to-deliver da SEC; "
                     "use ?cusip= se estiver errado.")
    return {"ticker": sym, "cusip": c, "cusip_from": how, "issuer": iss["name"] if iss else None,
            "class": iss["class"] if iss else None, "period": period, "previous_period": prev, "state": "ready",
            "holders": len(rows), "total_value_usd": total_value, "total_shares": total_shares,
            "prev_holders": len(prev_long) if prev else None,
            "prev_total_shares": sum(b["shares"] for b in prev_long) if prev else None,
            "prev_total_value_usd": sum(b["value"] for b in prev_long) if prev else None,
            "new_holders": sum(1 for r in rows if r["change"] == "new") if prev else None, "exits": exits[:25],
            "exits_count": len(exits) if prev else None,
            "options": {"put_value_usd": sum(p["put_value"] for p in cur.values()),
                        "call_value_usd": sum(p["call_value"] for p in cur.values()),
                        "put_holders": sum(1 for p in cur.values() if p["put_value"]),
                        "call_holders": sum(1 for p in cur.values() if p["call_value"]),
                        "options_only_managers": len(opt_only)},
            "rows": rows[:limit], "truncated": len(rows) > limit, "notes": notes,
            "source": meta.get("source"), "fixture": meta.get("fixture") == "1", "built_at": meta.get("built_at")}


def _prev_quarter(period: str) -> str:
    """'YYYY-MM' of the calendar quarter end before the quarter of `period` ('2026-06-30' -> '2026-03')."""
    y, m = int(period[:4]), int(period[5:7])
    q = (m - 1) // 3  # 0..3: quarter index of `period`
    return f"{y - 1:04d}-12" if q == 0 else f"{y:04d}-{q * 3:02d}"


def manager(cik: int, limit: int = 50, period: str | None = None) -> dict:
    limit = max(1, min(int(limit), 1000))
    with _reader() as conn:
        if conn is None:
            return _not_built({"cik": cik})
        meta = {r["k"]: r["v"] for r in conn.execute("SELECT k, v FROM f13_meta")}
        # Only complete periods: one whose effective filings are all NEW HOLDINGS amendments (their original sits in a
        # set that was not loaded) holds a few added positions, not the portfolio.
        periods = [r[0] for r in conn.execute(
            "SELECT period FROM f13_submission WHERE cik = ? AND effective = 1 GROUP BY period "
            "HAVING SUM(CASE WHEN is_amendment = 1 AND amendment_type = 'NEW HOLDINGS' THEN 0 ELSE 1 END) > 0 "
            "ORDER BY period DESC", (cik,))]
        if not periods:
            name = conn.execute("SELECT manager, form FROM f13_submission WHERE cik = ? ORDER BY filing_date DESC", (cik,)).fetchone()
            if name and conn.execute("SELECT 1 FROM f13_submission WHERE cik = ? AND effective = 1", (cik,)).fetchone():
                raise LookupError(f"CIK {cik} ({name['manager']}): só emendas NEW HOLDINGS na base, sem o 13F-HR original "
                                  f"(construa com o trimestre anterior) / CIK {cik} ({name['manager']}): only NEW HOLDINGS amendments in the database, without the original 13F-HR (build with the previous quarter)")
            if name:
                raise LookupError(f"CIK {cik} ({name['manager']}): sem 13F-HR com posições na base ({name['form']}) / CIK {cik} ({name['manager']}): no 13F-HR with positions in the database ({name['form']})")
            raise LookupError(f"CIK {cik}: nenhum 13F na base (gestoras com > US$100M; confira o CIK) / CIK {cik}: no 13F in the database (managers with > US$100M; check the CIK)")
        per = period if period in periods else periods[0]
        want = _prev_quarter(per)  # only the adjacent quarter counts as "previous"
        prev_per = next((p for p in periods if p[:7] == want), None)

        def portfolio(p):
            subs = [dict(r) for r in conn.execute(
                "SELECT id, accession, manager, form, filing_date, is_amendment, amendment_type, amendment_no FROM f13_submission "
                "WHERE cik = ? AND period = ? AND effective = 1 ORDER BY filing_date", (cik, p))]
            ids = [s["id"] for s in subs]
            marks = ",".join("?" * len(ids))
            pos = {r["cusip"]: dict(r) for r in conn.execute(
                f"SELECT h.cusip, SUM(h.value) value, SUM(h.shares) shares, SUM(h.prn) prn, SUM(h.put_value) put_value, "
                f"SUM(h.call_value) call_value FROM f13_holding h WHERE h.sub_id IN ({marks}) GROUP BY h.cusip", ids)}
            return subs, pos

        subs, pos = portfolio(per)
        prev_pos = portfolio(prev_per)[1] if prev_per else {}
        cusips = list(pos)
        names, syms = {}, {}
        for i in range(0, len(cusips), 500):
            part = cusips[i:i + 500]
            marks = ",".join("?" * len(part))
            names.update({r["cusip"]: (r["name"], r["class"]) for r in conn.execute(
                f"SELECT cusip, name, class FROM f13_issuer WHERE cusip IN ({marks})", part)})
            syms.update({r["cusip"]: r["symbol"] for r in conn.execute(f"SELECT cusip, symbol FROM f13_ftd WHERE cusip IN ({marks})", part)})
    long_ = [p for p in pos.values() if p["value"] or p["shares"] or p["prn"]]
    total = sum(p["value"] for p in long_)
    rows = []
    for p in sorted(long_, key=lambda p: -p["value"]):
        b = prev_pos.get(p["cusip"])
        if b and not (b["value"] or b["shares"] or b["prn"]):  # only options last quarter: a new long position
            b = None
        change = (p["shares"] - (b["shares"] or 0)) if b else (p["shares"] if prev_per else None)
        rows.append({"cusip": p["cusip"], "ticker": syms.get(p["cusip"]), "issuer": names.get(p["cusip"], (None, None))[0],
                     "class": names.get(p["cusip"], (None, None))[1], "shares": p["shares"], "prn": p["prn"] or None,
                     "value_usd": p["value"], "pct_of_portfolio": p["value"] / total if total else None,
                     "prev_shares": (b["shares"] if b else 0) if prev_per else None, "change_shares": change,
                     "change": None if not prev_per else "new" if not b else "up" if change > 0 else "down" if change < 0 else "same",
                     "put_value_usd": p["put_value"] or None, "call_value_usd": p["call_value"] or None})
    sold = sorted(({"cusip": c, "ticker": syms.get(c), "prev_shares": b["shares"], "prev_value_usd": b["value"]}
                   for c, b in prev_pos.items() if c not in pos and (b["value"] or b["shares"])), key=lambda x: -x["prev_value_usd"])
    last = subs[-1]
    return {"cik": cik, "manager": last["manager"], "period": per, "previous_period": prev_per, "periods": periods,
            "filed": last["filing_date"], "positions": len(rows), "total_value_usd": total,
            "filings": [{"accession": s["accession"], "form": s["form"], "filed": s["filing_date"],
                         "amendment_type": s["amendment_type"] if s["is_amendment"] else None,
                         "link": _link(cik, s["accession"])} for s in subs],
            "options": {"put_value_usd": sum(p["put_value"] or 0 for p in pos.values()),
                        "call_value_usd": sum(p["call_value"] or 0 for p in pos.values())},
            "rows": rows[:limit], "truncated": len(rows) > limit, "sold_out": sold[:25] if prev_per else [],
            "state": "ready", "source": meta.get("source"), "fixture": meta.get("fixture") == "1",
            "built_at": meta.get("built_at")}


def managers(q: str = "", limit: int = 30) -> dict:
    limit = max(1, min(int(limit), 200))
    q = (q or "").strip()
    with _reader() as conn:
        if conn is None:
            return _not_built({"q": q})
        meta = {r["k"]: r["v"] for r in conn.execute("SELECT k, v FROM f13_meta")}
        period = meta.get("latest_period") or None
        base = ("SELECT s.cik, s.manager, MAX(s.period) period, MAX(s.filing_date) filed, "
                "SUM(CASE WHEN s.period = ? THEN s.total_value END) value, SUM(CASE WHEN s.period = ? THEN s.positions END) "
                "positions FROM f13_submission s WHERE s.effective = 1 ")
        if not q:
            rows = conn.execute(base + "AND s.period = ? GROUP BY s.cik ORDER BY value DESC LIMIT ?", (period, period, period, limit))
        elif q.isdigit():
            rows = conn.execute(base + "AND s.cik = ? GROUP BY s.cik", (period, period, int(q)))
        else:
            like = "%" + q.upper().replace("%", "").replace("_", "") + "%"
            rows = conn.execute(base + "AND upper(s.manager) LIKE ? GROUP BY s.cik ORDER BY value DESC NULLS LAST LIMIT ?",
                                (period, period, like, limit))
        out = [dict(r) for r in rows]
    return {"q": q, "period": period, "rows": out, "state": "ready", "source": meta.get("source"),
            "fixture": meta.get("fixture") == "1"}


# ------------------------------------------------------------------ routes

def _lim(q: dict, default: int) -> int:
    v = (q.get("limit") or "").strip()
    return int(v) if v.isdigit() else default


def h_status(q):
    """13F base state: not_built / building / ready / error, data sets loaded, periods, build job progress.

    q: (none) — read only: never downloads; POST /api/13f/build starts the build"""
    return {**status(), "generated_at": now_iso()}


def h_holders(q, ticker):
    """Institutional (13F) holders of a US stock: managers ranked by reported value, with shares, % of the reported
    total, change vs the previous quarter, put/call value and amendment notes.

    q: cusip= 9-character CUSIP overriding the ticker map; limit= rows (default 50, max 500)"""
    return {**holders(ticker, q.get("cusip") or None, _lim(q, 50)), "generated_at": now_iso()}


def h_manager(q, cik):
    """A 13F manager's reported portfolio for its latest quarter: positions by value with issuer, CUSIP, ticker,
    % of portfolio and change vs its previous quarter; positions sold out.

    q: limit= rows (default 50, max 1000); period= YYYY-MM-DD report period loaded in the base"""
    return {**manager(int(cik), _lim(q, 50), q.get("period") or None), "generated_at": now_iso()}


def h_managers(q):
    """Search 13F managers by name (or CIK); without q, the largest by reported value in the latest quarter.

    q: q= part of the manager name or a CIK; limit= rows (default 30, max 200)"""
    return {**managers(q.get("q") or "", _lim(q, 30)), "generated_at": now_iso()}


def h_build(body, *_):
    """Start the background build of the 13F base (downloads ~100 MB per quarter from the SEC, once).

    body: refresh= true re-reads the SEC listing and rebuilds even when up to date; previous= true also loads the
    quarter before (for the change column; ~100 MB more), false never"""
    body = body if isinstance(body, dict) else {}
    prev = body.get("previous")
    return start_build(bool(body.get("refresh")), None if prev is None else bool(prev))


ROUTES_GET = [
    (r"^/api/13f/status$", h_status),
    (r"^/api/13f/holders/([A-Za-z0-9.\- ]{1,16})$", h_holders),
    (r"^/api/13f/manager/(\d{1,10})$", h_manager),
    (r"^/api/13f/managers$", h_managers),
]
ROUTES_POST = [
    (r"^/api/13f/build$", h_build),
]
