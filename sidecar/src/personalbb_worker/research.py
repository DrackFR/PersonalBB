"""Read-only data API for research notebooks (marimo / JupyterLab), stdlib only.

Opens the same SQLite file the worker writes (PERSONALBB_STATE_DIR/personalbb.sqlite)
with a read-only URI, so a notebook can never alter the store. Every function
returns a list of dicts; pass as_frame=True to get a pandas DataFrame instead,
which only works if pandas happens to be installed in the notebook's env (it is
imported lazily, never here at module level).

    import sys; sys.path.insert(0, "sidecar/src")
    from personalbb_worker import research as r
    r.prices("PETR4", start="2024-01-01")
    r.facts("PETR4", statement="DRE", as_of="2024-03-31")   # point-in-time
"""

import json
import os
import sqlite3
import subprocess
from datetime import date, datetime, timezone
from pathlib import Path

COTAHIST_SOURCE = "B3 COTAHIST (manual)"  # same string as sources.cotahist.SOURCE (wins on overlap)
FIXTURE_TICKER = "DEMO3"
REPO_ROOT = Path(__file__).resolve().parents[3]

# Tests or notebooks may point this at another file; None = follow the env like store.py.
DB_PATH: Path | None = None


def db_path() -> Path:
    if DB_PATH is not None:
        return Path(DB_PATH)
    from . import config  # same binding as store.py (PERSONALBB_STATE_DIR read at first import)
    return config.STATE_DIR / "personalbb.sqlite"


def connect() -> sqlite3.Connection:
    """Fresh read-only connection (sees everything committed so far). Never opens a file SQLite would damage even
    read-only (an empty main file next to a -wal with data: store.damaged_reason; docs/recovery.md)."""
    from .store import damaged_reason, ro_uri  # file-system checks only; no worker connection is opened
    p = db_path()
    reason = damaged_reason(p)  # raises store.DatabaseNotReady while another process is creating the file
    if reason:
        raise sqlite3.DatabaseError(f"store not opened: {reason}. See docs/recovery.md")
    if not p.exists():
        raise FileNotFoundError(f"store not found: {p} — start the worker once (scripts/dev.ps1 worker) "
                                "or set PERSONALBB_STATE_DIR")
    conn = sqlite3.connect(ro_uri(p.resolve()), uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def _rows(sql: str, params=()) -> list[dict]:
    conn = connect()
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def tables() -> list[str]:
    return [r["name"] for r in _rows("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]


def _columns(table: str) -> list[str]:
    return [r["name"] for r in _rows(f'PRAGMA table_info("{table}")')]


def _frame(rows: list[dict], as_frame: bool):
    if not as_frame:
        return rows
    try:
        import pandas as pd  # optional, notebook env only
    except ImportError as e:
        raise ImportError("as_frame=True needs pandas in the notebook env (e.g. uvx --with pandas marimo edit); "
                          "the worker itself never depends on it") from e
    return pd.DataFrame(rows)


def _d(x) -> str | None:
    return None if x is None else (x.isoformat() if isinstance(x, (date, datetime)) else str(x))


# ------------------------------------------------------------------ prices

def _adjust(bars: list[dict], divs: list[dict]) -> list[dict]:
    """Same back-adjustment as app.adjusted: factor (1 - D/P) on dates <= last cum date."""
    by_date = {b["date"]: b for b in bars}
    factors = [(d["ex_date"], 1 - d["rate"] / by_date[d["ex_date"]]["close"]) for d in divs
               if d.get("ex_date") in by_date and d.get("rate") and by_date[d["ex_date"]]["close"]]
    out = []
    for b in bars:
        f = 1.0
        for dt, fac in factors:
            if b["date"] <= dt:
                f *= fac
        out.append({**b, "adj_close": round(b["close"] * f, 4) if b["close"] is not None else None})
    return out


def prices(ticker: str, start=None, end=None, adjusted=False, as_frame: bool = False):
    """Daily bars merged across sources; COTAHIST (manual) wins on overlapping dates.

    adjusted: False | True | list of {ex_date, rate}. Dividends are not stored in
    the sqlite store yet, so True only adjusts the DEMO3 fixture; pass your own
    list to adjust a real ticker.
    """
    t = ticker.upper()
    divs = adjusted if isinstance(adjusted, list) else []
    if t == FIXTURE_TICKER:
        from . import fixtures  # stdlib only; synthetic company for offline notebooks
        bars = [{**b, "source": fixtures.SOURCE, "ingested_at": None} for b in fixtures.bars()]
        if adjusted is True:
            divs = fixtures.dividends()
    else:
        rows = _rows("SELECT date, open, high, low, close, volume, source, ingested_at FROM price_bar WHERE ticker=? "
                     "ORDER BY date, CASE WHEN source=? THEN 0 ELSE 1 END", (t, COTAHIST_SOURCE))
        merged = {}
        for r in rows:
            merged.setdefault(r["date"], r)
        bars = [merged[d] for d in sorted(merged)]
    s, e = _d(start), _d(end)
    if adjusted is not False:
        bars = _adjust(bars, divs)  # adjust over full history, then slice
    bars = [b for b in bars if (not s or b["date"] >= s) and (not e or b["date"] <= e)]
    return _frame(bars, as_frame)


# ------------------------------------------------------------------ fundamentals

def _cd_cvm(ticker_or_cd_cvm) -> str:
    v = str(ticker_or_cd_cvm).strip()
    if v.isdigit():
        return str(int(v))
    sec = _rows("SELECT cd_cvm FROM security WHERE ticker=? AND cd_cvm IS NOT NULL LIMIT 1", (v.upper(),))
    if not sec:
        raise LookupError(f"{v.upper()}: no CVM code in the local security table (open DESC in the terminal first)")
    return sec[0]["cd_cvm"]


def facts(ticker_or_cd_cvm, statement=None, doc=None, as_of=None, latest_only: bool = True, as_frame: bool = False):
    """CVM statement lines. With as_of, only rows with available_at <= as_of are
    visible (rows with unknown availability are excluded — conservative PIT).
    latest_only keeps, per (doc, statement, dt_refer, ordem, cd_conta, period), the highest
    versao visible at that time, i.e. what you could have known then."""
    cd = _cd_cvm(ticker_or_cd_cvm)
    sql = "SELECT * FROM fundamental_fact WHERE cd_cvm=?"
    params: list = [cd]
    if statement:
        sql += " AND statement=?"
        params.append(statement.upper())
    if doc:
        sql += " AND doc=?"
        params.append(doc.upper())
    if as_of is not None:
        bound = _d(as_of)
        if len(bound) == 10:  # a bare date includes that whole day
            bound += "￿"
        sql += " AND available_at IS NOT NULL AND available_at <= ?"
        params.append(bound)
    rows = _rows(sql + " ORDER BY doc, statement, dt_refer, ordem, cd_conta, versao", params)
    if latest_only:
        keep = {}
        for r in rows:  # ordered by versao ascending, so the last one wins
            keep[(r["doc"], r["statement"], r["dt_refer"], r["ordem"], r["cd_conta"], r["dt_ini"], r["dt_fim"])] = r
        rows = list(keep.values())
    return _frame(rows, as_frame)


def screen_metrics(year: int, as_frame: bool = False):
    """Per-company metrics behind EQS for a fiscal year, flattened into columns."""
    out = []
    for r in _rows("SELECT year, cd_cvm, name, metrics_json, available_at, source, ingested_at "
                   "FROM screen_metric WHERE year=? ORDER BY name", (int(year),)):
        m = json.loads(r.pop("metrics_json") or "{}")
        out.append({**r, **m})
    return _frame(out, as_frame)


def macro(series: str, start=None, end=None, as_frame: bool = False):
    """Stored observations of SGS:<code> or FRED:<id> (a bare number means SGS)."""
    sid = series.strip().upper()
    if sid.isdigit():
        sid = f"SGS:{sid}"
    sql, params = "SELECT series, date, value, source, ingested_at FROM macro_obs WHERE series=?", [sid]
    if start:
        sql += " AND date >= ?"
        params.append(_d(start))
    if end:
        sql += " AND date <= ?"
        params.append(_d(end))
    return _frame(_rows(sql + " ORDER BY date", params), as_frame)


def ledger(as_frame: bool = False):
    """Append-only transaction ledger (reversals included, as stored)."""
    return _frame(_rows("SELECT * FROM ledger_txn ORDER BY trade_date, id"), as_frame)


def estimates(ticker=None, include_deleted: bool = False, as_frame: bool = False):
    """Own estimates (table `estimate`); empty if the table does not exist yet."""
    if "estimate" not in tables():
        return _frame([], as_frame)
    cols = set(_columns("estimate"))
    sql, params = "SELECT * FROM estimate WHERE 1=1", []
    if ticker:
        sql += " AND ticker=?"
        params.append(ticker.upper())
    if "deleted" in cols and not include_deleted:
        sql += " AND COALESCE(deleted, 0)=0"
    order = [c for c in ("ticker", "metric", "period", "as_of", "id") if c in cols]
    if order:
        sql += " ORDER BY " + ", ".join(order)
    return _frame(_rows(sql, params), as_frame)


# ------------------------------------------------------------------ reproducibility

def git_sha() -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"], capture_output=True, text=True,
                           timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0:
            return None
        return r.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def snapshot(path) -> dict:
    """Write a JSON manifest (row counts, max ingested_at per table, git SHA, time)
    describing the data a notebook ran against, and return it."""
    conn = connect()
    try:
        info = {}
        for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                                    "ORDER BY name").fetchall():
            cols = {r[1] for r in conn.execute(f'PRAGMA table_info("{name}")')}
            t = {"rows": conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]}
            for c in ("ingested_at", "created_at"):
                if c in cols:
                    t[f"max_{c}"] = conn.execute(f'SELECT MAX("{c}") FROM "{name}"').fetchone()[0]
            info[name] = t
    finally:
        conn.close()
    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "db_path": str(db_path()),
        "mode": os.environ.get("PERSONALBB_MODE", "live"),
        "git_sha": git_sha(),
        "tables": info,
    }
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest
