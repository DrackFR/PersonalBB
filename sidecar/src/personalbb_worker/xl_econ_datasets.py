"""Spreadsheet views of the economics routes also catalogued by PQL."""

from __future__ import annotations

import json
from functools import lru_cache

from .pbq.lib.pql import catalog
from .xl import XLError


@lru_cache(maxsize=1)
def datasets() -> dict[str, dict]:
    return {item["name"].upper(): item for item in catalog.items().values() if "excel" in item}


def _wma(payload):
    total = payload.get("total") or {}
    nodes = [(True, total)] if total else []
    nodes.extend((False, node) for node in payload.get("nodes", []))
    for headline, node in nodes:
        for period, value in zip(payload["periods"], node["values"]):
            yield {"period": period, "id": node["id"], "parent": node.get("parent"), "label": node.get("label"),
                   "ticker": node.get("ticker"), "value": value, "unit": payload.get("unit"), "headline": headline,
                   "weight": node.get("weight"), "weight_date": node.get("weight_date"),
                   "is_residual": node.get("is_residual")}


def _ecfc(payload):
    for section in payload.get("sections", []):
        for row in section["rows"]:
            for column, cell in zip(payload["columns"], row["cells"]):
                yield {"period": column["key"], "section": section["id"], "indicator": row["id"], "label": row["label"],
                       "unit": row["unit"], "basis": row.get("basis"), "series": row.get("series"), **cell}


def _forecasts(payload):
    for forecast in payload.get("forecasts", []):
        context = {k: v for k, v in forecast.items() if k != "points"}
        for point in forecast["points"]:
            yield {**context, **point}


def _wes(payload):
    for row in payload.get("rows", []):
        if row["kind"] != "series":
            continue
        flags = row.get("flags") or []
        context = {k: row.get(k) for k in ("id", "parent", "label", "ticker", "source", "unit", "unit_native",
                                          "freq_native", "group", "error")}
        for i, (period, value) in enumerate(zip(payload["periods"], row["values"])):
            yield {"period": period, **context, "value": value, "flag": flags[i] if i < len(flags) else None}


def _tree_rows(nodes, parent=None):
    for node in nodes:
        series = {("series_id" if k == "id" else k): v for k, v in (node.get("series") or {}).items()}
        yield {**{k: v for k, v in node.items() if k not in ("children", "series")}, "parent": parent, **series}
        yield from _tree_rows(node.get("children") or [], node["id"])


def _tree(payload):
    return _tree_rows(payload["tree"])


def _events(payload):
    figures = ("survey", "actual", "prior", "revised", "consensus", "xcheck", "xprior")
    for event in payload["events"]:
        values = {key: value for key, value in event.items() if key not in figures}
        for key in figures:
            figure = event.get(key) or {}
            values[key] = figure.get("value")
            values.update({f"{key}_{k}": v for k, v in figure.items() if k != "value"})
        yield values


def _matrix(payload):
    matrix = payload["matrix"]
    for row, values in zip(matrix["rows"], matrix["values"]):
        for col, value in zip(matrix["cols"], values):
            yield {"value_added_industry": row["code"], "exporting_industry": col["code"], "value": value}


def _trade_totals(payload):
    totals = payload.get("totals") or {}
    for flow in ("exports", "imports", "balance"):
        if totals.get(flow):
            yield {"period": totals["period"], "flow": flow, **totals[flow],
                   "adjusted": totals.get("adjusted"), "basis": totals.get("basis")}


_TABLES = {"@wma": _wma, "@ecfc": _ecfc, "@forecasts": _forecasts, "@wes": _wes, "@tree": _tree,
           "@events": _events, "@matrix": _matrix, "@trade_totals": _trade_totals}


def _rows(value):
    if isinstance(value, list):
        return [dict(v) if isinstance(v, dict) else {"value": v} for v in value]
    if isinstance(value, dict) and value:
        if all(isinstance(v, dict) for v in value.values()):
            return [{"key": key, **v} for key, v in value.items()]
        return [dict(value)]
    return []


def _ready(value, fid, *, check_loading=True):
    if not isinstance(value, dict):
        return
    if check_loading and value.get("status") == "loading":
        raise XLError(f"{fid}: dados em preparação, recalcule com PBRefresh / data loading, recalculate with PBRefresh")
    if value.get("status") == "error":
        raise XLError(f"{fid}: {value.get('error') or 'fonte indisponível / source unavailable'}")


def _cell(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")) if isinstance(value, (dict, list)) else value


def table(fid, q):
    from . import app

    item = datasets()[fid]
    source = item["source"]["point"]
    views = item["excel"]
    view = str(q.get("view") or "").strip().lower() or next(iter(views))
    if view not in views:
        options = ", ".join(views)
        raise XLError(f"{fid}: view deve ser uma de {options} / view must be one of {options}")
    query = {}
    for api_key, template in source.get("query", {}).items():
        value = q.get(api_key, q.get(template[1:-1]))
        if value not in (None, ""):
            query[api_key] = str(value)
    path = source["path"]
    handler, groups = app._match("GET", app.ROUTES_GET, path)
    payload = handler(query, *groups)
    # FEDS keeps serving the cached observations while a terminal backfill fills the remaining dates.
    _ready(payload, fid, check_loading=fid != "ECO_FEDSENT")
    section = views[view]
    if section in _TABLES:
        rows = list(_TABLES[section](payload))
    else:
        value = payload
        for part in section.split("."):
            _ready(value, fid, check_loading=value is not payload)
            value = value.get(part) if isinstance(value, dict) else None
        rows = _rows(value)
    if not rows:
        _ready(payload, fid)
    for row in rows:
        for key in ("source", "unit", "stale"):
            if isinstance(payload.get(key), (str, bool)):
                row.setdefault(key, payload[key])
    cols = list(dict.fromkeys(k for row in rows for k in row))
    convert = (q.get("fmt") or "").lower() != "json"
    values = [[_cell(row.get(col)) if convert else row.get(col) for col in cols] for row in rows]
    meta = {key: payload[key] for key in ("source", "sources", "unit", "ingested_at", "stale", "status", "fixture",
                                         "error", "errors", "notes") if key in payload}
    return "ECO", cols, values, {"dataset": path, "view": view, **meta}
