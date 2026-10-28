"""B3 "Boletim Diário do Mercado" (BDI) tables — free, no login.

The BDI page (arquivos.b3.com.br/bdi/) reads its tables from a JSON API, checked live
on 2026-10-28:

  POST /bdi/table/{name}/{date}/{dateFinal}/{page}/{take}[?filter=<base64 code>]
       body {} -> {"table": {"columns": [{name, friendlyNamePt, ...}], "values": [[...]],
                             "pageCount": n, ...}, "status": int, "lastUpdateDate": iso}
       `filter` is base64 of one instrument code, matched exactly (case-insensitive; "PETR"
       returns nothing, "PETR4" only PETR4). take > ~1000 -> HTTP 400.
       Tables with history accept a date range; outside the published window the
       values list is simply empty.
  GET  /bdi/table/workday -> "YYYY-MM-DDT00:00:00" (last session with published tables).

Tables used here (names from GET /bdi/table/classifications):
  BTBLendingOpenPosition  Empréstimo de ativos — posições em aberto (D-1, ~21 sessions)
  BTBLoanBalance          Empréstimos registrados no dia + taxas doadora/tomadora (~21 sessions)
  InstrumentsEquities     Cadastro de instrumentos (ações, BDRs, opções...) (~21 sessions)
  ConsolidatedRecords     Renda fixa — negociação consolidada (debêntures, CRI, CRA...; ~18 months)

Raw pages are cached in sqlite (own table, created lazily) with source + ingested_at;
a failed refresh serves the stale copy.
"""

import base64
import json
import threading
import time
from datetime import date, timedelta

from .. import config, store
from ..calendar_br import is_business_day
from ..net import SourceError, get_json, now_iso
from .httppost import post_json

SOURCE = "B3 BDI"
BASE = "https://arquivos.b3.com.br/bdi"
TAKE = 1000
RECENT_TTL = 6 * 3600
PAST_TTL = 30 * 86400

SCHEMA = """
CREATE TABLE IF NOT EXISTS bdi_raw (
  k TEXT PRIMARY KEY, payload_json TEXT NOT NULL, fetched_epoch REAL NOT NULL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL
);
"""
_local = threading.local()


def _now() -> float:  # patched in tests
    return time.time()


def _db():
    conn = store.db()
    if getattr(_local, "ready", None) is not conn:
        conn.executescript(SCHEMA)
        _local.ready = conn
    return conn


def day(v) -> str | None:
    """'2026-10-26T00:00:00' -> '2026-10-26'."""
    return v[:10] if isinstance(v, str) and len(v) >= 10 else None


def parse(payload: dict) -> dict:
    """One API page -> {"columns", "labels", "rows" (dicts), "page_count", "status", "last_update"}."""
    t = (payload or {}).get("table") or {}
    cols = [c.get("name") for c in t.get("columns") or []]
    labels = {c.get("name"): c.get("friendlyNamePt") for c in t.get("columns") or []}
    rows = [dict(zip(cols, v)) for v in t.get("values") or [] if isinstance(v, list)]
    return {"columns": cols, "labels": labels, "rows": rows, "page_count": int(t.get("pageCount") or 0),
            "status": (payload or {}).get("status"), "last_update": (payload or {}).get("lastUpdateDate")}


def _url(name: str, d0: str, d1: str, page: int, take: int, code: str | None) -> str:
    url = f"{BASE}/table/{name}/{d0}/{d1}/{page}/{take}"
    if code:
        url += "?filter=" + base64.b64encode(code.upper().encode()).decode()
    return url


def table(name: str, d0: str, d1: str | None = None, code: str | None = None, *, take: int = TAKE,
          max_pages: int = 6, force: bool = False) -> dict:
    """All pages (up to max_pages) of a BDI table for a date range and optional instrument code."""
    d1 = d1 or d0
    key = f"{name}|{d0}|{d1}|{(code or '').upper()}|{take}"
    ttl = PAST_TTL if d1 < (date.today() - timedelta(days=5)).isoformat() else RECENT_TTL
    conn = _db()
    row = conn.execute("SELECT * FROM bdi_raw WHERE k=?", (key,)).fetchone()
    if row and not force and _now() - row["fetched_epoch"] < ttl:
        return {**json.loads(row["payload_json"]), "source": row["source"], "ingested_at": row["ingested_at"],
                "stale": False, "error": None}
    try:
        if config.MODE == "fixtures":
            raise SourceError(SOURCE, "offline (fixtures mode)")
        first = parse(post_json(_url(name, d0, d1, 1, take, code), {}, SOURCE))
        rows, pages = list(first["rows"]), first["page_count"]
        for p in range(2, min(pages, max_pages) + 1):
            rows += parse(post_json(_url(name, d0, d1, p, take, code), {}, SOURCE))["rows"]
    except SourceError as e:
        if row:
            return {**json.loads(row["payload_json"]), "source": row["source"], "ingested_at": row["ingested_at"],
                    "stale": True, "error": str(e)}
        raise
    data = {"columns": first["columns"], "labels": first["labels"], "rows": rows, "pages": pages,
            "truncated": pages > max_pages, "status": first["status"], "last_update": first["last_update"]}
    ingested = now_iso()
    conn.execute("INSERT OR REPLACE INTO bdi_raw VALUES (?,?,?,?,?)",
                 (key, json.dumps(data, ensure_ascii=False), _now(), SOURCE, ingested))
    conn.commit()
    return {**data, "source": SOURCE, "ingested_at": ingested, "stale": False, "error": None}


def previous_session(d: date) -> date:
    d -= timedelta(days=1)
    while not is_business_day(d):
        d -= timedelta(days=1)
    return d


def workday() -> str:
    """Last session with published BDI tables (B3 publishes D-1 files the next morning)."""
    k = "bdi:workday"
    hit = store.kv_get(k)
    if hit:
        epoch, d = hit.split("|", 1)
        if _now() - float(epoch) < 3600:
            return d
    try:
        if config.MODE == "fixtures":
            raise SourceError(SOURCE, "offline (fixtures mode)")
        d = day(get_json(f"{BASE}/table/workday", SOURCE)) or ""
    except (SourceError, ValueError):
        d = ""
    if not d:
        d = previous_session(date.today()).isoformat()
    store.kv_set(k, f"{_now()}|{d}")
    return d
