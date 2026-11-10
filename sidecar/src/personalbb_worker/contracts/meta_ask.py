"""Metadata of flow 5 (C08 round 2): the ASK tool layer. api_get results of contracted routes carry their route's
contract and metadata (contracts.in_process); run_sql results carry ask_sql.v1, built here: which tables were read,
their exposure class (ai_exposure: personal when any table is), and the newest date / collection time found in the
result columns, so an answer can cite source and date."""

import re

from . import meta

SOURCE = "cache local (QL)"
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
DATE_COLS = ("date", "asof", "as_of", "dt_refer", "trade_date", "dt_fim", "period_end", "ref_date", "published_at",
             "available_at", "obs_date")
INGEST_COLS = ("ingested_at", "fetched_at", "collected_at", "updated_at", "created_at")


def _newest(columns: list, rows: list, names: tuple) -> str | None:
    idx = [i for i, c in enumerate(columns) if str(c).lower() in names]
    best = None
    for r in rows:
        if type(r) not in (list, tuple):
            continue
        for i in idx:
            v = r[i] if i < len(r) else None
            if type(v) is str and _DATE.match(v) and (best is None or v > best):
                best = v
    return best


def sql(path: str, payload: dict, pattern: str, today=None) -> dict:
    from .. import ai_exposure as ax
    tables = sorted({str(t) for t in payload.get("tables") or []})
    classes = {ax.TABLES.get(t) or ax.TABLES.get(t.lower()) for t in tables}
    cls = ax.PERSONAL if ax.PERSONAL in classes else ax.PUBLIC
    cols, rows = payload.get("columns") or [], payload.get("rows") or []
    asof = _newest(cols, rows, DATE_COLS)
    ingested = _newest(cols, rows, INGEST_COLS)
    notes = [f"tabelas lidas: {', '.join(tables)}" if tables else "nenhuma tabela lida (expressão constante)",
             "frescor: a data de cada linha é a da coleta gravada (coluna ingested_at, quando selecionada)"]
    partial = "resultado cortado no limite de linhas" if payload.get("truncated") else None
    usage = {"export": cls != ax.NEVER, "export_note": meta.PERSONAL_NOTE if cls == ax.PERSONAL else None,
             "ai_class": cls, "licences": meta.licences([SOURCE])}
    return {**payload, "metadata": meta.base(
        currency=None, unit=None, frequency=None, calendar=None, measure=None, transformation="none",
        asof=asof[:10] if asof else None, ingested_at=ingested, partial=partial is not None, partial_reason=partial,
        usage=usage, notes=notes,
        why={"currency": "consulta SQL: moeda depende das colunas", "unit": "consulta SQL: unidade depende das colunas",
             "frequency": "consulta SQL", "calendar": "consulta SQL",
             "asof": "nenhuma coluna de data (date, dt_refer…) no resultado",
             "published_at": "consulta ao cache local: a publicação é a da fonte de cada tabela",
             "ingested_at": "nenhuma coluna de coleta (ingested_at…) no resultado"})}
