"""Fetch the data items of a request from the worker (no pandas here).

Each catalogue item names an adapter for its point value and/or its history:

  bdp    GET /api/xl/bdp?sec=<id>&fld=F1,F2…&fmt=json   one call per id for every bdp field of the request (≤ 12)
  bdh    GET /api/xl/bdh?sec=<id>&fld=…&start&end&per    one call per id for every bdh field sharing the window
  bds    GET /api/xl/bds?sec=<id>&fld=F&fmt=json         a table per id (dividends): date / value / extra columns
  table  GET <path> once                                  one table for every id (index members, Tesouro, DI1)
  json   GET <path with {id}> per id                      a value at a dotted path, or rows for a history

Identical calls are made once per request; distinct calls run on a bounded thread pool. A failure for one id is
recorded in that item's errors and does not stop the others; only WorkerNotRunning aborts the request.
"""

from __future__ import annotations

import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from .dates import month_end, period_key
from .errors import PQLError, WorkerNotRunning

BDP_MAX_FIELDS = 12
MAX_DAYS_PARAM = 540
META_KEYS = ("source", "ingested_at", "stale", "date", "base_date", "anbima_date", "as_of", "basis", "unit", "method", "pit",
             "source_used", "tenor", "note")


class ItemData:
    """Raw result of one bound data item: rows of {ID, [DATE], value, extra…}, per-id errors and metadata."""

    def __init__(self, item, mode: str):
        self.item, self.mode = item, mode
        self.rows: list[dict] = []
        self.errors: dict[str, str] = {}
        self.meta: dict = {"item": item.name, "params": {k: _show(v) for k, v in item.params.items() if v is not None},
                           "kind": mode}
        self.extra = list(item.spec["source"][("history" if mode == "series" else "point")].get("extra", []))


def _show(v):
    return v if isinstance(v, (str, int, float, bool)) else repr(v)


def dig(obj, path: str):
    """Value at a dotted path; integer parts index lists (-1 = last)."""
    cur = obj
    for part in (path.split(".") if path else []):
        if cur is None:
            return None
        if isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return None
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def table_rows(d, rows_path: str | None, columns: bool = False) -> list:
    """Rows of a route answer: the list at rows_path, or (columns=True) the worker's {columns, rows} table as dicts."""
    if columns:
        cols = (d or {}).get("columns") or []
        return [dict(zip(cols, r)) for r in (d or {}).get("rows") or []]
    rows = dig(d, rows_path) if rows_path else d
    return rows if isinstance(rows, list) else []


def worker_value(item, name: str):
    """The value the worker expects for an item parameter (catalogue `values` may map labels to worker values)."""
    v = item.params.get(name)
    p = next((p for p in item.spec.get("params", []) if p["name"] == name), {})
    vals = p.get("values")
    if isinstance(vals, dict) and v is not None:
        return vals.get(v, v)
    return v


def _fill(template, item, sid: str | None, quote_id: bool):
    if not isinstance(template, str):
        return template
    out = template
    if "{id}" in out:
        out = out.replace("{id}", urllib.parse.quote(sid, safe=":^") if quote_id else sid)
    for p in item.spec.get("params", []):
        key = "{" + p["name"] + "}"
        if key in out:
            v = worker_value(item, p["name"])
            out = out.replace(key, "" if v is None else str(v))
    return out


def _query(spec: dict, item, sid: str | None) -> dict:
    q = {k: _fill(v, item, sid, False) for k, v in (spec.get("query") or {}).items()}
    return {k: v for k, v in q.items() if v not in (None, "")}


def _msg(e: Exception) -> str:
    if isinstance(e, PQLError) and isinstance(e.payload, dict) and e.payload.get("error"):
        return str(e.payload["error"])
    return str(e)


def native_currency(sid: str) -> str | None:
    s = sid.upper()
    if ":" in s or s.startswith("^"):
        return None
    if s.endswith(".US") or s.endswith(".CRYPTO") or "-USD" in s:
        return "USD"
    if "." in s:
        return None
    return "BRL"


class Fetcher:
    def __init__(self, svc, today: date | None = None):
        self.svc = svc
        self.today = today or date.today()
        self._calls: dict[tuple, object] = {}

    # -------------------------------------------------------------- calls
    @staticmethod
    def _key(path: str, query: dict) -> tuple:
        return path, tuple(sorted((k, str(v)) for k, v in query.items()))

    def _run(self, keys: list[tuple]):
        todo = [k for k in dict.fromkeys(keys) if k not in self._calls]
        if not todo:
            return

        def one(k):
            path, q = k
            try:
                return self.svc.transport.get(path, dict(q), self.svc.timeout)
            except WorkerNotRunning:
                raise
            except PQLError as e:
                return e
            except Exception as e:  # noqa: BLE001 — a fake transport or a bug: keep it per id
                return PQLError(f"{type(e).__name__}: {e}", None, path)

        workers = max(1, min(int(self.svc.max_workers), len(todo)))
        if workers == 1:
            results = [one(k) for k in todo]
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                results = list(pool.map(one, todo))
        for k, r in zip(todo, results):
            self._calls[k] = r

    def result(self, path: str, query: dict):
        return self._calls[self._key(path, query)]

    # -------------------------------------------------------------- planning
    def run(self, items: list, ids: list[str]) -> dict[tuple, ItemData]:
        out: dict[tuple, ItemData] = {}
        plans = []  # (ItemData, spec, [(sid|None, key)])
        bdp_groups: dict[tuple, list] = {}
        bdh_groups: dict[tuple, list] = {}
        for it in items:
            mode = it.mode()
            d = ItemData(it, mode)
            out[it.key()] = d
            spec = it.spec["source"]["history" if mode == "series" else "point"]
            ad = spec["adapter"]
            if ad == "bdp":
                q = _query(spec, it, None)
                bdp_groups.setdefault(tuple(sorted(q.items())), []).append((d, spec))
            elif ad == "bdh":
                s, e = it.params["dates"].resolve(self.today)
                q = {**_query(spec, it, None), "start": s.isoformat(), "end": e.isoformat(),
                     "per": it.params.get("per") or "D"}
                bdh_groups.setdefault(tuple(sorted(q.items())), []).append((d, spec))
            elif ad == "table":
                path, q = _fill(spec["path"], it, None, True), _query(spec, it, None)
                plans.append((d, spec, [(None, self._key(path, q))]))
            else:  # bds / json: one call per id
                calls = []
                for sid in ids:
                    if ad == "bds":
                        path, q = "/api/xl/bds", {"sec": sid, "fld": spec["field"], "fmt": "json", **_query(spec, it, sid)}
                    else:
                        path, q = _fill(spec["path"], it, sid, True), _query(spec, it, sid)
                    if mode == "series":
                        s, e = it.params["dates"].resolve(self.today)
                        if spec.get("start"):
                            q[spec["start"]] = s.isoformat()
                        if spec.get("end"):
                            q[spec["end"]] = e.isoformat()
                        if spec.get("days"):
                            q[spec["days"]] = str(max(7, min(MAX_DAYS_PARAM, (self.today - s).days + 1)))
                    calls.append((sid, self._key(path, q)))
                plans.append((d, spec, calls))
        grouped = []  # (kind, [(ItemData, spec)], {sid: [keys…]}, field chunks)
        for q, members in bdp_groups.items():
            fields = list(dict.fromkeys(spec["field"] for _, spec in members))
            chunks = [fields[i:i + BDP_MAX_FIELDS] for i in range(0, len(fields), BDP_MAX_FIELDS)]
            calls = {sid: [(c, self._key("/api/xl/bdp", {"sec": sid, "fld": ",".join(c), "fmt": "json", **dict(q)}))
                           for c in chunks] for sid in ids}
            grouped.append(("bdp", members, calls))
        for q, members in bdh_groups.items():
            fields = list(dict.fromkeys(spec["field"] for _, spec in members))
            chunks = [fields[i:i + BDP_MAX_FIELDS] for i in range(0, len(fields), BDP_MAX_FIELDS)]
            calls = {sid: [(c, self._key("/api/xl/bdh", {"sec": sid, "fld": ",".join(c), "fmt": "json", **dict(q)}))
                           for c in chunks] for sid in ids}
            grouped.append(("bdh", members, calls))

        keys = [k for _, _, calls in plans for _, k in calls]
        keys += [k for _, _, calls in grouped for lst in calls.values() for _, k in lst]
        self._run(keys)

        for d, spec, calls in plans:
            ad = spec["adapter"]
            if ad == "table":
                self._extract_table(d, spec, ids, self._calls[calls[0][1]], calls[0][1][0])
            else:
                for sid, k in calls:
                    self._extract_one(d, spec, sid, self._calls[k], k[0])
        for kind, members, calls in grouped:
            for sid, lst in calls.items():
                for chunk, k in lst:
                    r = self._calls[k]
                    for d, spec in members:
                        if spec["field"] in chunk:
                            (self._extract_bdp if kind == "bdp" else self._extract_bdh)(d, spec, sid, r)
        for d in out.values():
            if d.item.spec.get("provider"):
                d.meta["provider"] = d.item.spec["provider"]
            if d.mode == "point":  # every id gets a row (None when it failed), in universe order
                have = {r["ID"] for r in d.rows}
                d.rows += [{"ID": sid, "value": None, **{x: None for x in d.extra}} for sid in ids if sid not in have]
                order = {sid: i for i, sid in enumerate(ids)}
                d.rows.sort(key=lambda r: order.get(r["ID"], len(order)))
            if d.mode == "series":
                self._post_series(d)
            if d.item.params.get("currency") and d.item.spec.get("money"):
                self._convert(d)
        return out

    # -------------------------------------------------------------- extraction
    def _meta(self, d: ItemData, r, path: str):
        d.meta.setdefault("routes", [])
        if path not in d.meta["routes"]:
            d.meta["routes"].append(path)
        if not isinstance(r, dict):
            return
        for k in META_KEYS:
            v = r.get(k)
            if v is None or v == "":
                continue
            if k == "stale":
                d.meta["stale"] = bool(d.meta.get("stale")) or bool(v)
            elif k == "ingested_at":
                d.meta["ingested_at"] = max(str(v), str(d.meta.get("ingested_at") or ""))
            elif k == "source":
                if not isinstance(v, str):  # structured source descriptors stay in the dataset's payload
                    continue
                srcs = d.meta.setdefault("sources", [])
                if v not in srcs:
                    srcs.append(v)
                d.meta["source"] = " + ".join(srcs)
            else:
                d.meta.setdefault(k, v)

    def _extract_bdp(self, d: ItemData, spec, sid, r):
        f = spec["field"]
        self._meta(d, r, "/api/xl/bdp")
        if isinstance(r, Exception):
            d.errors[sid] = _msg(r)
            return
        if f in (r.get("errors") or {}):
            d.errors[sid] = str(r["errors"][f])
        d.rows.append({"ID": sid, "value": (r.get("values") or {}).get(f)})

    def _extract_bdh(self, d: ItemData, spec, sid, r):
        f = spec["field"]
        self._meta(d, r, "/api/xl/bdh")
        if isinstance(r, Exception):
            d.errors[sid] = _msg(r)
            return
        cols = r.get("columns") or []
        if f not in cols:
            d.errors[sid] = f"{f} missing from the answer"
            return
        i = cols.index(f)
        n = 0
        for row in r.get("rows") or []:
            if row[i] is not None:
                d.rows.append({"ID": sid, "DATE": str(row[0])[:10], "value": row[i]})
                n += 1
        if not n:
            d.errors[sid] = f"no data between {r.get('start')} and {r.get('end')}"

    def _extract_table(self, d: ItemData, spec, ids, r, path):
        self._meta(d, r, path)
        if isinstance(r, Exception):
            for sid in ids:
                d.errors[sid] = _msg(r)
            return
        rows = table_rows(r, spec.get("rows"), bool(spec.get("columns")))
        by = {}
        for row in rows:
            if isinstance(row, dict) and row.get(spec["id"]) is not None:
                by.setdefault(str(row[spec["id"]]).upper(), row)
        for sid in ids:
            row = by.get(sid.upper())
            if row is None:
                d.errors[sid] = f"{sid} is not in {path} ({spec.get('table_label') or 'table'})"
                continue
            d.rows.append({"ID": sid, "value": dig(row, spec["value"]), **{x: row.get(x) for x in d.extra}})

    def _extract_one(self, d: ItemData, spec, sid, r, path):
        self._meta(d, r, path.split("?")[0] if spec["adapter"] == "json" else path)
        if isinstance(r, Exception):
            d.errors[sid] = _msg(r)
            return
        if d.mode == "point":
            d.rows.append({"ID": sid, "value": dig(r, spec["value"]), **{x: dig(r, x) for x in d.extra}})
            return
        rows = table_rows(r, spec.get("rows"), spec["adapter"] == "bds")
        s, e = d.item.params["dates"].resolve(self.today)
        s, e = s.isoformat(), e.isoformat()
        n = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            dt = row.get(spec["date"])
            if not dt:
                continue
            dt = month_end(str(dt)) if spec.get("date_format") == "month" else str(dt)[:10]
            if not s <= dt <= e:
                continue
            v = dig(row, spec["value"])
            if v is None and not spec.get("keep_null"):
                continue
            d.rows.append({"ID": sid, "DATE": dt, "value": v, **{x: row.get(x) for x in d.extra}})
            n += 1
        if not n:
            d.errors[sid] = f"no data between {s} and {e}"

    # -------------------------------------------------------------- series post-processing
    def _post_series(self, d: ItemData):
        rows = sorted(d.rows, key=lambda r: (r["ID"], r["DATE"]))
        spec = d.item.spec["source"]["history"]
        per = d.item.params.get("per")
        if per and per != "D" and spec["adapter"] != "bdh":
            out, last_key = [], None
            for r in rows:  # keep the last observation of each period, dated by it
                k = (r["ID"], period_key(r["DATE"], per))
                if out and k == last_key:
                    out[-1] = r
                else:
                    out.append(r)
                last_key = k
            rows = out
        if d.item.params.get("fill") == "prev" and rows:
            dates = sorted({r["DATE"] for r in rows})
            by: dict[str, dict] = {}
            for r in rows:
                by.setdefault(r["ID"], {})[r["DATE"]] = r
            filled = []
            for sid, obs in by.items():
                prev = None
                for dt in dates:
                    if dt in obs:
                        prev = obs[dt]
                        filled.append(prev)
                    elif prev is not None:
                        filled.append({**prev, "DATE": dt})
            rows = filled
            d.meta["fill"] = "prev"
        d.rows = rows

    # -------------------------------------------------------------- currency
    def _fx(self, ccy: str, start: str, end: str) -> list[tuple[str, float]]:
        """BRL per unit of ccy (PTAX selling rate, BCB), ascending [(date, rate)]."""
        if ccy == "BRL":
            return [("0000-00-00", 1.0)]
        q = {"sec": f"PTAX:{ccy}", "fld": "PX_LAST", "fmt": "json", "start": start, "end": end, "per": "D"}
        k = self._key("/api/xl/bdh", q)
        self._run([k])
        r = self._calls[k]
        if isinstance(r, Exception):
            raise r
        return [(row[0], row[1]) for row in r.get("rows") or [] if row[1]]

    def _convert(self, d: ItemData):
        target = d.item.params["currency"]
        dates = [r["DATE"] for r in d.rows if "DATE" in r]
        end = max(dates) if dates else self.today.isoformat()
        start = min(dates) if dates else end
        # a few days back so the first date has a PTAX fixing before it
        start = date.fromordinal(date.fromisoformat(start).toordinal() - 10).isoformat()
        cache: dict[str, list] = {}

        def rate(ccy, dt):
            if ccy not in cache:
                cache[ccy] = self._fx(ccy, start, end)
            pts = cache[ccy]
            if ccy == "BRL":
                return 1.0
            best = None
            for pd_, v in pts:  # last fixing on or before dt
                if pd_ <= dt:
                    best = v
                else:
                    break
            return best

        out = []
        for r in d.rows:
            src = native_currency(r["ID"])
            v = r.get("value")
            if src is None:
                d.errors.setdefault(r["ID"], f"currency of {r['ID']} unknown: not converted to {target}")
                out.append({**r, "value": None})
                continue
            if src == target or not isinstance(v, (int, float)) or isinstance(v, bool):
                out.append(r)
                continue
            dt = r.get("DATE") or end
            try:
                a, b = rate(src, dt), rate(target, dt)
            except PQLError as e:
                d.errors.setdefault(r["ID"], f"PTAX for {target}/{src}: {_msg(e)}")
                out.append({**r, "value": None})
                continue
            out.append({**r, "value": v * a / b if a and b else None})
        d.rows = out
        d.meta["currency"] = target
        d.meta["fx"] = "PTAX (BCB), selling rate of the observation date or the last fixing before it"
