"""FHLDU: reverse lookup of public Form N-PORT fund holdings in local DuckDB files."""

from contextlib import closing
from pathlib import Path
import re
import shutil
import tempfile
import threading
import zipfile

from . import config, net, packs
from .sources import edgar, edgar13f, edgarnport as src

OWN_DATABASE = "nport/<quarter>.duckdb"  # schema.py: one immutable cache database per SEC quarterly release
QUARTER = re.compile(r"[0-9]{4}Q[1-4]")
FIXTURE_RELEASE = "2026Q3"
_lock = threading.Lock()
_job = {"state": "idle"}


def _folder():
    return Path(config.DATA_DIR) / ("nport-fixtures" if config.MODE == "fixtures" else "nport")


def _quarter(raw) -> str:
    key = str(raw or "").replace(" ", "").upper()
    if key and not QUARTER.fullmatch(key):
        raise ValueError("trimestre no formato AAAAQn / quarter format YYYYQn")
    return key


def _loaded() -> list[str]:
    return sorted((p.stem for p in _folder().glob("*.duckdb") if QUARTER.fullmatch(p.stem)), reverse=True)


def _symbol(value: str) -> str:
    return re.sub(r"[.\s/-]+", ".", re.sub(r"(\.US| US)$", "", value.strip().upper()))


def _identifier(raw: str, kind: str) -> tuple[str, str]:
    value = raw.strip().upper()
    if kind not in ("AUTO", "CUSIP", "ISIN", "TICKER"):
        raise ValueError("tipo de identificador inválido / invalid identifier type")
    for label, pattern in (("ISIN", r"[A-Z]{2}[A-Z0-9]{9}[0-9]"), ("CUSIP", r"[A-Z0-9*@#]{9}")):
        if kind in ("AUTO", label) and re.fullmatch(pattern, value):
            return label, value
    symbol = _symbol(value)
    if kind in ("AUTO", "TICKER") and re.fullmatch(r"[A-Z0-9][A-Z0-9.]{0,19}", symbol):
        return "TICKER", symbol
    raise ValueError("informe ticker, CUSIP ou ISIN / enter a ticker, CUSIP or ISIN")


def _stage(archive, folder):
    with zipfile.ZipFile(archive) as z:
        names = {Path(n).name.upper(): n for n in z.namelist()}
        for table in src.MEMBERS:
            name = f"{table}.TSV"
            if name not in names:
                raise ValueError(f"N-PORT: {name} ausente / missing")
            with z.open(names[name]) as raw, (folder / name).open("wb") as target:
                shutil.copyfileobj(raw, target, src.CHUNK)


def ingest(archive: Path, database: Path) -> None:
    packs.require("bigdata")
    import duckdb

    database.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ingest-", dir=database.parent) as tmp:
        folder = Path(tmp)
        _stage(archive, folder)
        candidate = folder / "build"
        with closing(duckdb.connect(str(candidate))) as db:
            for table in src.MEMBERS:
                relation = db.read_csv(str(folder / f"{table}.TSV"), delimiter="\t", header=True, all_varchar=True,
                                       quotechar="", escapechar="", null_padding=True)
                relation.create_view(table)
            db.execute("""
                CREATE TABLE nport_filings AS
                WITH snapshots AS (
                    SELECT s.accession_number, r.cik, r.registrant_name, f.series_id, f.series_name, s.sub_type,
                           try_strptime(s.filing_date, ['%d-%b-%Y', '%Y-%m-%d'])::DATE AS filed,
                           try_strptime(s.report_date, ['%d-%b-%Y', '%Y-%m-%d'])::DATE AS reported
                    FROM submission s JOIN fund_reported_info f USING (accession_number)
                    LEFT JOIN registrant r USING (accession_number)
                    WHERE s.sub_type IN ('NPORT-P','NPORT-P/A')
                )
                SELECT * FROM snapshots WHERE reported IS NOT NULL
                QUALIFY row_number() OVER (
                    PARTITION BY coalesce(nullif(series_id, ''), nullif(cik || ':' || series_name, ':'), accession_number)
                    ORDER BY reported DESC, filed DESC NULLS LAST, (sub_type = 'NPORT-P/A') DESC, accession_number DESC
                ) = 1
            """)
            db.execute("""
                CREATE TABLE nport_holdings AS
                SELECT h.accession_number, h.holding_id, h.issuer_name,
                       CASE WHEN upper(trim(h.issuer_cusip)) NOT IN ('', 'N/A', '000000000', '999999999')
                            THEN upper(trim(h.issuer_cusip)) END AS cusip,
                       try_cast(h.balance AS DOUBLE) AS balance, upper(trim(h.unit)) AS unit,
                       try_cast(h.currency_value AS DOUBLE) AS value_usd,
                       try_cast(h.percentage AS DOUBLE) / 100 AS weight,
                       upper(trim(h.payoff_profile)) AS payoff
                FROM fund_reported_holding h JOIN nport_filings USING (accession_number)
            """)
            db.execute("""
                CREATE TABLE nport_holding_ids AS
                SELECT DISTINCT i.holding_id, upper(trim(i.identifier_isin)) AS isin,
                    regexp_replace(regexp_replace(upper(trim(i.identifier_ticker)), '([.]US| US)$', ''),
                                   '[. /-]+', '.', 'g') AS ticker
                FROM identifiers i SEMI JOIN nport_holdings USING (holding_id)
                WHERE i.identifier_isin IS NOT NULL OR i.identifier_ticker IS NOT NULL
            """)
            if not db.execute("SELECT 1 FROM nport_holdings LIMIT 1").fetchone():
                raise ValueError("N-PORT: arquivo sem posições válidas / archive has no valid holdings")
            db.execute("CHECKPOINT")
        candidate.replace(database)


def _set_job(**values):
    with _lock:
        _job.update(values)


def _build(requested):
    try:
        releases = {FIXTURE_RELEASE: None} if config.MODE == "fixtures" else src.listing()
        quarter = requested or next(iter(releases))
        if quarter not in releases:
            raise ValueError(f"{quarter}: trimestre indisponível na SEC / release unavailable at SEC")
        _set_job(quarter=quarter)
        archive = _folder() / f"{quarter}.zip"
        database = _folder() / f"{quarter}.duckdb"
        if not database.is_file():
            if config.MODE == "fixtures":
                src.fixture(archive)
            else:
                src.download(releases[quarter], archive, lambda done, total: _set_job(bytes=done, total=total))
            _set_job(state="ingesting")
            try:
                ingest(archive, database)
            except zipfile.BadZipFile:
                archive.unlink(missing_ok=True)  # A CRC failure can pass the central-directory check.
                raise
        _set_job(state="ready")
    except net.SourceError as exc:
        _set_job(state="failed", error=str(exc))
    except Exception as exc:  # Keep worker/provider inputs out of background-job error messages.
        message = str(exc) if type(exc) is ValueError else type(exc).__name__
        _set_job(state="failed", error=f"Falha N-PORT / N-PORT build failed: {message}")


def h_build(body, *_):
    packs.require("bigdata")
    quarter = _quarter(body.get("quarter"))
    with _lock:
        if _job["state"] not in ("downloading", "ingesting"):
            _job.clear()
            _job.update(state="downloading", quarter=quarter, bytes=0, total=0)
            threading.Thread(target=_build, args=(quarter,), daemon=True, name="nport-build").start()
        return dict(_job)


def h_status(q):
    packs.require("bigdata")
    with _lock:
        job = dict(_job)
    return {"quarters": _loaded(), "job": job, "fixture": config.MODE == "fixtures"}


def query(database: Path, kind: str, value: str, limit: int) -> dict:
    packs.require("bigdata")
    import duckdb

    with closing(duckdb.connect(str(database), read_only=True)) as db:
        resolved = kind.lower()
        issuer = None
        cusips = [value] if kind == "CUSIP" else []
        isins = [value] if kind == "ISIN" else []
        if kind == "TICKER":
            identifiers = db.execute("""
                SELECT DISTINCT i.isin, h.cusip FROM nport_holding_ids i JOIN nport_holdings h USING (holding_id)
                WHERE i.ticker = ?
            """, [value]).fetchall()
            isins = sorted({i for i, _ in identifiers if i and re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", i)})
            cusips = sorted({c for _, c in identifiers if c and re.fullmatch(r"[A-Z0-9*@#]{9}", c)})
            if not identifiers and config.MODE != "fixtures":
                # The SEC ticker/CIK map identifies the issuer. Only issue-level FTD matches supply CUSIPs.
                try:
                    issuer = edgar.lookup(value.replace(".", "-"))
                except net.SourceError:
                    pass
                symbol = _symbol(issuer["ticker"]) if issuer else value
                try:
                    mapping, _ = edgar13f.fetch_ftd_map(net.raw_root() / "sec_edgar" / "nport-ftd", files=4)
                except net.SourceError as exc:
                    return {"rows": [], "resolved": None, "mapping_error": str(exc)}
                cusips = sorted({c for c, row in mapping.items() if _symbol(row["symbol"]) == symbol})
                resolved = "sec_ftd" if cusips else None
            elif not identifiers:
                resolved = None
        cusips = sorted(set(cusips) | {i[2:11] for i in isins if i.startswith(("US", "CA"))})
        result = db.execute("""
            WITH matched AS (
                SELECT h.* FROM nport_holdings h WHERE coalesce(h.payoff, '') <> 'SHORT'
                  AND (h.cusip IN (SELECT unnest(?::VARCHAR[])) OR EXISTS (
                    SELECT 1 FROM nport_holding_ids i WHERE i.holding_id = h.holding_id AND (
                        i.isin IN (SELECT unnest(?::VARCHAR[]))
                        OR substr(i.isin, 1, 2) IN ('US','CA') AND substr(i.isin, 3, 9) IN (SELECT unnest(?::VARCHAR[]))
                        OR i.ticker = ?
                    )
                  ))
            )
            SELECT f.series_id, f.series_name, f.registrant_name, f.cik, f.accession_number,
                   f.reported::VARCHAR AS reported, f.filed::VARCHAR AS filed, f.sub_type,
                   string_agg(DISTINCT m.cusip, ', ' ORDER BY m.cusip) AS cusips,
                   sum(CASE WHEN upper(m.unit) = 'NS' AND isfinite(m.balance) THEN m.balance END) AS shares,
                   sum(CASE WHEN isfinite(m.value_usd) THEN m.value_usd END) AS value_usd,
                   sum(CASE WHEN isfinite(m.weight) THEN m.weight END) AS weight
            FROM matched m JOIN nport_filings f USING (accession_number)
            GROUP BY ALL ORDER BY value_usd DESC NULLS LAST, f.accession_number LIMIT ?
        """, [cusips, isins, cusips, value if kind == "TICKER" else None, limit])
        keys = [col[0].lower() for col in result.description]
        return {"rows": [dict(zip(keys, row)) for row in result.fetchall()], "resolved": resolved,
                "cusips": cusips, "isins": isins,
                "issuer": {k: issuer[k] for k in ("name", "cik")} if issuer else None}


def h_holdings(q):
    packs.require("bigdata")
    kind, value = _identifier(q.get("id") or "", (q.get("kind") or "AUTO").upper())
    quarter = _quarter(q.get("quarter")) or next(iter(_loaded()), "")
    database = _folder() / f"{quarter}.duckdb"
    base = {"quarter": quarter, "identifier": value, "kind": kind, "source": src.LIST_URL,
            "fixture": config.MODE == "fixtures"}
    if not quarter or not database.is_file():
        return {**base, "needs_download": True, "rows": []}
    limit = max(1, min(int(q.get("limit") or 100), 500))
    return {**base, **query(database, kind, value, limit), "limit": limit}


ROUTES_GET = [(r"^/api/fhldu$", h_holdings), (r"^/api/fhldu/status$", h_status)]
ROUTES_POST = [(r"^/api/fhldu/build$", h_build)]
