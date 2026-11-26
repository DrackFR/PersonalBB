"""DSET: library of real datasets, each a small cube (dimensions x period) read from its publisher, and the pivot over it.

/api/dset                 catalogue: id, title, category, source, frequency, tabs, arguments, and — once a dataset was opened on
                          this machine — its real first and last period, when it was downloaded and how late it runs
/api/dset/<id>            one pivot: rows = a dimension (with its groups), columns = periods (or a second dimension), one measure
/api/dset/<id>/audit      provenance: series ids, conversions, reconciliation against the publisher's totals, revisions seen

Aggregation is two steps: each series is first brought to the asked frequency (sum for flows, mean for rates and prices, last
for stocks), then series are added across members. Prices and indices are never added: their total is missing. A period
whose native observations are incomplete is marked partial; a missing value is null, never zero."""

import json
import re
import time
from datetime import date

from . import dsetcubes, store
from .net import SourceError, now_iso

ORDER = {"H": 0, "D": 1, "W": 2, "M": 3, "Q": 4, "A": 5}
FREQ_NAME = {"D": ["Diária", "Daily"], "W": ["Semanal", "Weekly"], "M": ["Mensal", "Monthly"], "Q": ["Trimestral", "Quarterly"], "A": ["Anual", "Annual"]}
DEFAULT_COLS = {"D": 30, "W": 26, "M": 24, "Q": 12, "A": 10}
MAX_COLS = 400
REV_KEEP = 200


# ------------------------------------------------------------------ periods

def bucket(p: str, freq: str, to: str) -> str:
    """Period `p` of frequency `freq` seen at frequency `to` (coarser or equal)."""
    if freq == to or ORDER[to] <= ORDER[freq]:
        return p
    y = p[:4]
    if to == "A":
        return y
    if freq == "Q":
        return p
    m = int(p[5:7])
    if to == "Q":
        return f"{y}-Q{(m + 2) // 3}"
    if to == "M":
        return p[:7]
    if to == "W":
        d = date.fromisoformat(p)
        return date.fromordinal(d.toordinal() + 6 - d.weekday()).isoformat()  # week ending on Sunday
    return p


def days_of(p: str, freq: str) -> int:
    if freq in ("D", "H"):
        return 1
    if freq == "W":
        return 7
    if freq == "M":
        y, m = int(p[:4]), int(p[5:7])
        return (date(y + m // 12, m % 12 + 1, 1) - date(y, m, 1)).days
    if freq == "Q":
        y, q = int(p[:4]), int(p[-1])
        return (date(y + q // 4, q % 4 * 3 + 1, 1) - date(y, q * 3 - 2, 1)).days
    return 366 if (int(p[:4]) % 4 == 0 and int(p[:4]) % 100 != 0) or int(p[:4]) % 400 == 0 else 365


def expected(b: str, freq: str, to: str) -> int | None:
    """Native periods a complete bucket holds (None when the calendar does not say: business days, weeks in a month)."""
    if freq == to:
        return 1
    if freq == "M":
        return {"Q": 3, "A": 12}.get(to)
    if freq == "Q":
        return 4 if to == "A" else None
    return None


def norm_bound(text: str | None, end: bool) -> str | None:
    """A date-range bound (YYYY, YYYY-MM or YYYY-MM-DD) as a comparable day."""
    if not text:
        return None
    t = text.strip()
    if re.fullmatch(r"\d{4}", t):
        return f"{t}-12-31" if end else f"{t}-01-01"
    if re.fullmatch(r"\d{4}-\d{2}", t):
        return f"{t}-31" if end else f"{t}-01"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t):
        return t
    raise ValueError("data: AAAA, AAAA-MM ou AAAA-MM-DD / date: YYYY, YYYY-MM or YYYY-MM-DD")


def in_range(p: str, freq: str, lo: str | None, hi: str | None) -> bool:
    """A period overlaps [lo, hi]."""
    if freq == "A":
        a, b = f"{p}-01-01", f"{p}-12-31"
    elif freq == "Q":
        q = int(p[-1])
        a, b = f"{p[:4]}-{q * 3 - 2:02d}-01", f"{p[:4]}-{q * 3:02d}-31"
    elif freq == "M":
        a, b = f"{p}-01", f"{p}-31"
    else:
        a = b = p[:10]
    return (lo is None or b >= lo) and (hi is None or a <= hi)


# ------------------------------------------------------------------ pivot (pure)

def time_agg(obs: dict[str, float], freq: str, to: str, how: str) -> dict[str, tuple[float, int, int]]:
    """{bucket: (value, native periods, days)} of one series."""
    acc: dict[str, list] = {}
    for p in sorted(obs):
        acc.setdefault(bucket(p, freq, to), []).append((p, obs[p]))
    out = {}
    for b, pts in acc.items():
        days = sum(days_of(p, freq) for p, _ in pts)
        if how == "sum":
            v = sum(x for _, x in pts)
        elif how == "mean":
            v = sum(x * days_of(p, freq) for p, x in pts) / days
        else:
            v = pts[-1][1]
        out[b] = (v, len(pts), days)
    return out


def measure_of(cube: dict, mid: str) -> dict:
    m = cube["measures"].get(mid)
    if not m:
        raise ValueError(f"medida desconhecida: {mid} / unknown measure: {mid}")
    return m


def _base(m: dict, mid: str) -> list[str]:
    if "ratio" in m:
        return list(m["ratio"][:2])
    return [m.get("of", mid)]


def pivot(cube: dict, measure: str, rows: str, cols: str = "period", freq: str | None = None, start: str | None = None, end: str | None = None,
          filters: dict[str, set] | None = None, ncols: int | None = None) -> dict:
    """{columns, rows, total, periods} — see the module docstring for the arithmetic."""
    dims, native = cube["dims"], cube["freq"]
    names = list(dims)
    if rows not in dims:
        raise ValueError(f"dimensão desconhecida: {rows} / unknown dimension: {rows}")
    if cols != "period" and (cols not in dims or cols == rows):
        raise ValueError(f"coluna desconhecida: {cols} / unknown column: {cols}")
    to = freq or native
    if to not in ORDER or ORDER[to] < ORDER[native]:
        raise ValueError(f"frequência {to}: o dado é {native} / frequency {to}: the data is {native}")
    m = measure_of(cube, measure)
    base = _base(m, measure)
    how, across = m.get("time", "sum"), m.get("across", "sum")
    filters = filters or {}
    for d in filters:
        if d not in dims:
            raise ValueError(f"filtro desconhecido: {d} / unknown filter: {d}")
    ri, ci = names.index(rows), (names.index(cols) if cols != "period" else None)
    fi = [(names.index(d), want) for d, want in filters.items() if want]
    lo, hi = norm_bound(start, False), norm_bound(end, True)
    allp = sorted({p for keys, vals in cube["rows"] for b in base for p in vals.get(b, ()) if in_range(p, native, lo, hi)})
    buckets = sorted({bucket(p, native, to) for p in allp})
    if lo is None and cols == "period":
        buckets = buckets[-(ncols or DEFAULT_COLS[to]):]
    if len(buckets) > MAX_COLS:
        buckets = buckets[-MAX_COLS:]
    keep = set(buckets)
    cells: dict[tuple, dict[str, list]] = {}   # (row, col) -> base measure -> [sum, count, days]
    seen: dict[str, set] = {}
    for keys, vals in cube["rows"]:
        if any(keys[i] not in want for i, want in fi):
            continue
        for b in base:
            obs = {p: v for p, v in (vals.get(b) or {}).items() if v is not None and bucket(p, native, to) in keep and in_range(p, native, lo, hi)}
            if not obs:
                continue
            for p in obs:
                seen.setdefault(bucket(p, native, to), set()).add(p)
            got = time_agg(obs, native, to, how)
            if ci is None:
                items = [(bk, v, days) for bk, (v, n, days) in got.items()]
            else:  # one column per member: the whole range is one bucket
                whole = time_agg({p: v for p, v in obs.items()}, native, "A", how)
                vs = list(whole.values())
                if how == "sum":
                    v = sum(x[0] for x in vs)
                elif how == "mean":
                    v = sum(x[0] * x[2] for x in vs) / sum(x[2] for x in vs)
                else:
                    v = whole[max(whole)][0]
                items = [(keys[ci], v, sum(x[2] for x in vs))]
            for col, v, days in items:
                c = cells.setdefault((keys[ri], col), {}).setdefault(b, [0.0, 0, 0])
                c[0] += v
                c[1] += 1
                c[2] = max(c[2], days)
    if ci is None:
        columns = [{"key": b, "label": b, "partial": (e := expected(b, native, to)) is not None and len(seen.get(b, ())) < e, "forecast": bool(cube.get("forecast") and b >= cube["forecast"])}
                   for b in buckets]
    else:
        used = {c for _, c in cells}
        columns = [{"key": k, "label": v, "partial": False, "forecast": False} for k, v in dims[cols]["members"].items() if k in used]
    colkeys = [c["key"] for c in columns]

    def value(cell: dict | None):
        if not cell:
            return None
        if "ratio" in m:
            n, d = cell.get(base[0]), cell.get(base[1])
            if not n or not d or not d[0]:
                return None
            return n[0] / d[0] * m["ratio"][2]
        c = cell.get(base[0])
        if not c:
            return None
        v = c[0] if across == "sum" or c[1] == 1 else c[0] / c[1] if across == "mean" else None
        if v is None:
            return None
        v *= m.get("factor", 1.0)
        return v / c[2] if m.get("perday") else v

    def merge(keys_: list[str]) -> list:
        out = []
        for col in colkeys:
            acc: dict[str, list] = {}
            for k in keys_:
                for b, c in (cells.get((k, col)) or {}).items():
                    a = acc.setdefault(b, [0.0, 0, 0])
                    a[0] += c[0]
                    a[1] += c[1]
                    a[2] = max(a[2], c[2])
            out.append(value(acc))
        return out
    members = dims[rows]["members"]
    present = [k for k in members if any((k, col) in cells for col in colkeys)]
    additive = dims[rows].get("additive", True) and ("ratio" in m or across in ("sum",))
    groups = dims[rows].get("groups") or {}
    digits = m.get("digits", 0)

    def rnd(vs):
        return [None if v is None else round(v, digits + 2) for v in vs]
    out_rows = []
    for g in [*groups, None]:
        kids = [k for k in present if (members[k].get("parent") if groups else None) == g] if groups else (present if g is None else [])
        if not kids:
            continue
        if g is not None:
            out_rows.append({"key": f"g:{g}", "label": groups[g], "depth": 1, "group": True, "values": rnd(merge(kids)) if additive else [None] * len(colkeys)})
        for k in kids:
            out_rows.append({"key": k, "label": [members[k]["pt"], members[k]["en"]], "depth": 2 if g is not None else 1, "group": False, "parent": f"g:{g}" if g is not None else None,
                             "values": rnd(merge([k])), "link": members[k].get("link")})
    total = {"key": "total", "label": ["Total", "Total"], "depth": 0, "values": rnd(merge(present))} if additive and present else None
    for r in [*out_rows, *([total] if total else [])]:
        vs = [v for v in r["values"] if v is not None]
        r["sum"] = round(sum(vs), digits + 2) if vs and how == "sum" and "ratio" not in m and not m.get("perday") and across == "sum" else None
        r["mean"] = round(sum(vs) / len(vs), digits + 2) if vs else None
    return {"columns": columns, "rows": out_rows, "total": total, "first": allp[0] if allp else None, "last": allp[-1] if allp else None}


def span(cube: dict) -> tuple[str | None, str | None]:
    ps = [p for _, vals in cube["rows"] for obs in vals.values() for p in (min(obs, default=None), max(obs, default=None)) if p]
    return (min(ps), max(ps)) if ps else (None, None)


# ------------------------------------------------------------------ revisions and coverage seen on this machine

def _totals(cube: dict) -> tuple[str, dict[str, float]]:
    mid = next(iter(cube["measures"]))
    m = cube["measures"][mid]
    base = _base(m, mid)[0]
    out: dict[str, float] = {}
    for _, vals in cube["rows"]:
        for p, v in (vals.get(base) or {}).items():
            if v is not None:
                out[p] = out.get(p, 0.0) + v
    return base, {p: round(v, 6) for p, v in out.items()}


def _prefs(key: str) -> dict:
    try:
        d = json.loads(store.kv_get(key) or "{}")
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def diff_revisions(old: dict[str, float], new: dict[str, float], when: str) -> list[dict]:
    """Periods present in both snapshots whose total changed by more than rounding."""
    out = []
    for p in sorted(set(old) & set(new)):
        a, b = old[p], new[p]
        if abs(a - b) > 1e-6 * max(1.0, abs(a), abs(b)):
            out.append({"period": p, "old": a, "new": b, "seen": when})
    return out


def note_load(did: str, tag: str, cube: dict) -> None:
    """Remember coverage and, when the publisher's file changed, which totals were revised (cache bookkeeping only)."""
    first, last = span(cube)
    ing = cube["meta"].get("ingested")
    info = _prefs(f"dset:info:{did}")
    if info.get("ingested") != ing or info.get("last") != last:
        store.kv_set(f"dset:info:{did}", json.dumps({"first": first, "last": last, "ingested": ing, "freq": cube["freq"], "series": len(cube["rows"])}))
    key = f"dset:rev:{did}:{tag}"
    rec = _prefs(key)
    if rec.get("ingested") == ing:
        return
    base, now = _totals(cube)
    revs = diff_revisions(rec.get("totals") or {}, now, now_iso()) if rec.get("base") == base else []
    store.kv_set(key, json.dumps({"ingested": ing, "base": base, "totals": now, "revisions": (revs + (rec.get("revisions") or []))[:REV_KEEP],
                                  "since": rec.get("since") or now_iso()}))


def lag_days(last: str | None, freq: str) -> int | None:
    """Days from the end of the newest period to today."""
    if not last:
        return None
    try:
        if freq == "A":
            end = date(int(last[:4]), 12, 31)
        elif freq == "Q":
            q = int(last[-1])
            end = date.fromordinal(date(int(last[:4]) + q // 4, q % 4 * 3 + 1, 1).toordinal() - 1)
        elif freq == "M":
            y, m = int(last[:4]), int(last[5:7])
            end = date.fromordinal(date(y + m // 12, m % 12 + 1, 1).toordinal() - 1)
        else:
            end = date.fromisoformat(last[:10])
    except ValueError:
        return None
    n = (date.today() - end).days
    return n if n >= 0 else None  # a running or projected period has no lag


# ------------------------------------------------------------------ routes

def _spec(did: str) -> dict:
    s = dsetcubes.SPECS.get(did.upper())
    if not s:
        raise LookupError(f"DSET: dataset {did.upper()} não existe / DSET: dataset {did.upper()} does not exist")
    return s


def card(did: str, s: dict) -> dict:
    info = _prefs(f"dset:info:{did}")
    return {"id": did, "title": s["title"], "category": s["category"], "source": s["source"], "url": s["url"], "freq": s["freq"], "about": s["about"], "lag_text": s["lag"],
            "license": s["license"], "keywords": s.get("keywords", []), "link": s.get("link"), "first": info.get("first"), "last": info.get("last"), "ingested": info.get("ingested"),
            "series": info.get("series"), "lag_days": lag_days(info.get("last"), info.get("freq") or s["freq"]), "key": s.get("key"),
            "tabs": [{"id": t["id"], "label": t["label"]} for t in s["tabs"]] + [{"id": "audit", "label": ["Auditoria", "Audit"]}],
            "args": [{"id": a["id"], "label": a["label"], "options": a["options"], "default": a["default"]} for a in s.get("args", [])]}


def h_catalogue(q):
    """The dataset library: every entry has a real source. first/last/ingested are what this machine downloaded (null = not opened yet)."""
    return {"datasets": [card(k, s) for k, s in dsetcubes.SPECS.items()], "categories": [{"id": k, "label": v} for k, v in dsetcubes.CATEGORIES.items()],
            "freqs": [{"id": k, "label": v} for k, v in FREQ_NAME.items()]}


def _args(s: dict, q) -> dict:
    out = {}
    for a in s.get("args", []):
        v = q.get(a["id"]) or a["default"]
        hit = next((o[0] for o in a["options"] if o[0].upper() == v.upper()), None)  # a typed command arrives in capitals
        if hit is None:
            raise ValueError(f"{a['id']}: opção inválida / {a['id']}: invalid option")
        out[a["id"]] = hit
    return out


def _fold(key: str) -> str:
    """Member keys as a typed command carries them: capitals, spaces as underscores."""
    return key.upper().replace(" ", "_")


def _filters(q, cube: dict, tab: dict) -> dict[str, set]:
    """f=dim:key|key;dim:key plus the tab's own fixed filters and the default of single-choice dimensions."""
    out: dict[str, set] = {}
    for part in (q.get("f") or "").split(";"):
        d, _, keys = part.partition(":")
        d = d.lower()
        if d and keys:
            if d not in cube["dims"]:
                continue
            want: set = set()
            names = {_fold(m): m for m in cube["dims"][d]["members"]}
            for k in keys.split("|"):
                if k.lower().startswith("g:"):
                    want |= {m for m, v in cube["dims"][d]["members"].items() if (v.get("parent") or "").upper() == k[2:].upper()}
                else:
                    want.add(names.get(_fold(k), k))
            if not want:
                raise ValueError(f"{d}: grupo desconhecido / {d}: unknown group")
            bad = want - set(cube["dims"][d]["members"])
            if bad:
                raise ValueError(f"{d}: valor desconhecido {sorted(bad)[0]} / {d}: unknown value {sorted(bad)[0]}")
            out[d] = want
    for d, k in (tab.get("set") or {}).items():
        if d in cube["dims"]:
            out[d] = {k} if isinstance(k, str) else set(k)
    return out


def pick_cube(cubes: list[dict], rows: str | None, wanted: list[str]) -> dict:
    """The first cube of the tab with the asked row dimension and filter dimensions."""
    for c in cubes:
        if (rows is None or rows in c["dims"]) and all(d in c["dims"] for d in wanted):
            return c
    for c in cubes:
        if rows is None or rows in c["dims"]:
            return c
    raise ValueError(f"dimensão desconhecida: {rows} / unknown dimension: {rows}")


def _load(did: str, s: dict, tab: dict, args: dict) -> list[dict]:
    cubes = s["load"](tab["id"], args)
    if not cubes or not any(c["rows"] for c in cubes):
        raise SourceError(s["source"], "sem dados / no data")
    note_load(did, f"{tab['id']}:{'-'.join(args[k] for k in sorted(args))}", cubes[0])
    return cubes


def h_dataset(q, did):
    """One pivot. tab, measure, rows, cols (period or a dimension), freq (D W M Q A), start, end, n (columns when no start),
    f=dim:key|key;dim:key (g:<group> = every member of it), plus the dataset's own arguments."""
    did = did.upper()
    s = _spec(did)
    tab = next((t for t in s["tabs"] if t["id"] == (q.get("tab") or s["tabs"][0]["id"])), None)
    if not tab:
        raise ValueError(f"aba desconhecida: {q.get('tab')} / unknown tab: {q.get('tab')}")
    args = _args(s, q)
    started = time.monotonic()
    cubes = _load(did, s, tab, args)
    fdims = [p.partition(":")[0] for p in (q.get("f") or "").split(";") if ":" in p]
    rows = q.get("rows") or tab["rows"]
    cube = pick_cube(cubes, rows, [d for d in fdims if any(d in c["dims"] for c in cubes)])
    allowed = [m for m in (tab.get("measures") or cube["measures"]) if m in cube["measures"]]
    measure = q.get("measure") or allowed[0]
    if measure not in allowed:
        if measure not in {m for c in cubes for m in c["measures"]}:
            raise ValueError(f"medida desconhecida: {measure} / unknown measure: {measure}")
        measure = allowed[0]
    filters = _filters(q, cube, tab)
    cols = q.get("cols") or "period"
    forced = []
    for d, spec in cube["dims"].items():  # overlapping members (a total beside its parts) are never added up
        if spec.get("single") and d not in (rows, cols) and not filters.get(d):
            filters[d] = {spec["single"] if spec["single"] in spec["members"] else next(iter(spec["members"]))}
            forced.append(d)
    try:
        n = int(q.get("n") or 0) or None
    except ValueError:
        raise ValueError("n: inteiro / n: integer") from None
    freq = q.get("freq") or None
    if freq and (freq not in ORDER or ORDER[freq] < ORDER[cube["freq"]]):
        freq = None
    p = pivot(cube, measure, rows, cols, freq, q.get("start"), q.get("end"), filters, n)
    m = cube["measures"][measure]
    meta = cube["meta"]
    fixed = set(tab.get("set") or {})
    return {**card(did, s), "tab": tab["id"], "args_now": args, "measure": measure,
            "measures": [{"id": k, "label": cube["measures"][k]["label"], "unit": cube["measures"][k]["unit"]} for k in allowed],
            "unit": m["unit"], "digits": m.get("digits", 0), "time": m.get("time", "sum"), "additive": m.get("across", "sum") == "sum" or "ratio" in m,
            "rows_dim": rows, "cols_dim": cols, "freq_now": freq or cube["freq"], "freqs": [f for f in ORDER if f != "H" and ORDER[f] >= ORDER[cube["freq"]]],
            "dims": [{"id": d, "label": v["label"], "fixed": d in fixed, "single": bool(v.get("single")), "selected": sorted(filters.get(d) or []),
                      "groups": [{"key": f"g:{k}", "label": x} for k, x in (v.get("groups") or {}).items()],
                      "members": [{"key": k, "label": [x["pt"], x["en"]], "parent": x.get("parent")} for k, x in v["members"].items()]} for d, v in cube["dims"].items()],
            "row_dims": sorted({d for c in cubes for d in c["dims"] if d not in fixed}, key=lambda d: (d != tab["rows"], d)),
            "row_labels": {d: v["label"] for c in cubes for d, v in c["dims"].items()},
            **p, "source_now": meta["source"], "url_now": meta["url"], "ingested_now": meta["ingested"], "stale": bool(meta.get("stale")), "published": meta.get("published"),
            "notes": meta.get("notes") or [], "missing": meta.get("missing") or [], "ms": round((time.monotonic() - started) * 1000)}


def h_audit(q, did):
    """Provenance of a dataset tab: series, conversions, reconciliation with the publisher's totals, revisions seen here."""
    did = did.upper()
    s = _spec(did)
    tab = next((t for t in s["tabs"] if t["id"] == (q.get("tab") or s["tabs"][0]["id"])), s["tabs"][0])
    args = _args(s, q)
    cubes = _load(did, s, tab, args)
    c = cubes[0]
    rec = _prefs(f"dset:rev:{did}:{tab['id']}:{'-'.join(args[k] for k in sorted(args))}")
    first, last = span(c)
    conv = [{"measure": m["label"], "unit": m["unit"], "rule": m["rule"]} for x in cubes for m in x["measures"].values() if m.get("rule")]
    return {**card(did, s), "tab": "audit", "of": tab["id"], "args_now": args, "series_list": [x for y in cubes for x in (y["meta"].get("series") or [])][:400], "checks": [x for y in cubes for x in (y["meta"].get("checks") or [])],
            "conversions": conv, "revisions": rec.get("revisions") or [], "revisions_since": rec.get("since"), "revision_base": rec.get("base"),
            "n_series": sum(len(x["rows"]) for x in cubes), "first": first, "last": last, "lag_days": lag_days(last, c["freq"]),
            "source_now": c["meta"]["source"], "url_now": c["meta"]["url"], "ingested_now": c["meta"]["ingested"], "stale": bool(c["meta"].get("stale")), "published": c["meta"].get("published"),
            "notes": c["meta"].get("notes") or [], "missing": c["meta"].get("missing") or []}


ROUTES_GET = [
    (r"^/api/dset$", h_catalogue),
    (r"^/api/dset/([A-Za-z0-9]{2,12})$", h_dataset),
    (r"^/api/dset/([A-Za-z0-9]{2,12})/audit$", h_audit),
]
ROUTES_POST: list = []
