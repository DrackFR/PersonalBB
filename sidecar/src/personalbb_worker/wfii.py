"""WFII: foreign portfolio investment into and out of US securities, by country (docs/wfii.md).

GET /api/wfii                  major holders of US Treasuries; per country, foreign holdings of US long-term securities
                               with net purchases (1 and 12 months, by asset class); and US holdings of foreign securities
GET /api/wfii/country?name=    one country's monthly history
GET /api/wfii/global           cross-border portfolio flows outside the US: Japan (weekly, MoF) and the euro area
                               (monthly, ECB balance of payments), in billions of local currency

Source: US Treasury TIC (sources/tic.py). US$ millions, except the Treasury holders table (US$ billions). Positive net
purchases mean the holder bought more than it sold. The 12-month sums are computed here and stay blank when a month of
the window is missing. Brazil's foreign flow into B3 is another screen (FLOW). Fixtures mode: synthetic.
"""
from __future__ import annotations

from datetime import date, timedelta

from . import config, fixtures
from .net import SourceError
from .sources import portflows, tic

# rows of the country tables that are sums, memos or breakdowns, not countries
_AGGREGATES = ("Total", "Memo:", "All Countries", "Grand Total", "Of Which", "Of which", "International", "Country")
NOTE = ("O país é o do custodiante ou da contraparte, não necessariamente o do dono final (Bélgica, Cayman e Luxemburgo "
        "concentram dinheiro de terceiros). / Countries are those of the custodian or counterparty, not necessarily the "
        "final owner.")


def is_country(name: str) -> bool:
    return not name.startswith(_AGGREGATES)


def _sum(values: list) -> float | None:
    return None if not values or any(v is None for v in values) else round(sum(values), 1)


def summarise(data: dict) -> dict:
    """{"month", "rows": [{country, pos, net_1m, net_12m, valchg_12m, <asset>_net_12m…}], "total": row} of a parsed
    country table; countries ordered by position."""
    fields, months = data["fields"], data["months"]
    month, window = months[-1], months[-12:]
    at = {f: i for i, f in enumerate(fields)}
    assets = [f[:-4] for f in fields if f.endswith("_pos") and f != "total_pos"]

    def row(name: str) -> dict | None:
        series = data["countries"].get(name) or {}
        if month not in series:
            return None

        def over(field: str, span: list[str]):
            i = at.get(field)
            return None if i is None else _sum([series.get(m, [None] * len(fields))[i] for m in span])

        out = {"country": name, "pos": series[month][at["total_pos"]], "net_1m": series[month][at["total_net"]],
               "net_12m": over("total_net", window), "valchg_12m": over("total_valchg", window)}
        for asset in assets:
            out[f"{asset}_pos"] = series[month][at[f"{asset}_pos"]]
            out[f"{asset}_net_12m"] = over(f"{asset}_net", window)
        return out

    rows = [r for name in data["countries"] if is_country(name) and (r := row(name))]
    rows.sort(key=lambda r: -(r["pos"] if r["pos"] is not None else -1))
    return {"month": month, "assets": assets, "rows": rows,
            "total": row("Grand Total") or row("All Countries")}


def holders_view(data: dict) -> dict:
    values = lambda v: {"value": v[0], "chg_1m": _diff(v, 1), "chg_12m": _diff(v, 12)} if v else None
    return {"month": data["months"][0], "months": data["months"],
            "rows": [{"country": r["country"], **values(r["values"]), "history": r["values"]} for r in data["rows"]],
            "total": values(data["total"]), "official": values(data["official"])}


def _diff(values: list, back: int) -> float | None:
    """Change of a newest-first list against the value `back` months earlier."""
    if len(values) <= back or values[0] is None or values[back] is None:
        return None
    return round(values[0] - values[back], 1)


# ------------------------------------------------------------------ fixtures (synthetic, labelled FIXTURE)

def _fixture(name: str) -> dict:
    months = [f"2030-{m:02d}" for m in range(1, 13)] + [f"2031-{m:02d}" for m in range(1, 7)]
    countries = ["Japan", "United Kingdom", "China, Mainland", "Canada", "Brazil", "Cayman Islands", "Belgium",
                 "Luxembourg", "France", "Ireland", "Taiwan", "India"]
    if name == "holders":
        return {"months": months[::-1][:13], "total": [9000.0 - 10 * i for i in range(13)],
                "official": [3500.0 - 5 * i for i in range(13)],
                "rows": [{"country": c, "values": [1000.0 - 60 * k - i for i in range(13)]} for k, c in enumerate(countries)]}
    assets = ["treas", "agcy", "corp", "eqty"] if name == "inflows" else ["govt_bond", "corp_bond", "eqty"]
    fields = [f"{a}_{m}" for a in ["total", *assets] for m in ("pos", "net", "valchg")]
    rows = {c: {m: [float(100000 - 5000 * k + 100 * i) if f.endswith("pos") else float((i + k) % 5 - 2) * 100
                    for f in fields] for i, m in enumerate(months)} for k, c in enumerate(countries + ["Grand Total"])}
    return {"fields": fields, "months": months, "countries": rows}


def _load(name: str) -> tuple[dict | None, dict]:
    try:
        if config.MODE == "fixtures":
            return _fixture(name), {"source": fixtures.SOURCE, "url": None, "ingested_at": None, "stale": False, "error": None}
        data, ingested, stale = tic.table(name)
        return data, {"source": tic.SOURCE, "url": tic.FILES[name], "ingested_at": ingested, "stale": stale, "error": None}
    except (SourceError, ValueError, KeyError) as e:
        return None, {"source": tic.SOURCE, "url": tic.FILES[name], "ingested_at": None, "stale": True, "error": str(e)}


def h_wfii(q):
    out, sources = {}, {}
    for name in ("holders", "inflows", "outflows"):
        data, sources[name] = _load(name)
        out[name] = None if data is None else holders_view(data) if name == "holders" else summarise(data)
    if all(v is None for v in out.values()):
        raise SourceError(tic.SOURCE, sources["holders"]["error"])
    return {**out, "sources": sources, "note": NOTE, "page": tic.PAGE, "fixture": config.MODE == "fixtures"}


def h_country(q):
    name = q.get("name") or ""
    name = (name[0] if isinstance(name, list) else name).strip()
    if not name:
        raise ValueError("informe o país: ?name=Brazil / give the country: ?name=Brazil")
    out, sources, found = {"country": name}, {}, False
    for key in ("inflows", "outflows"):
        data, sources[key] = _load(key)
        match = None if data is None else next((n for n in data["countries"] if n.lower() == name.lower()), None)
        if match is None:
            out[key] = None
            continue
        found, out["country"] = True, match
        series = data["countries"][match]
        out[key] = {"fields": data["fields"], "rows": [[m, *series[m]] for m in data["months"] if m in series]}
    holders, sources["holders"] = _load("holders")
    row = None if holders is None else next((r for r in holders["rows"] if r["country"].lower() == name.lower()), None)
    out["treasury_holdings"] = None if row is None else [[m, v] for m, v in zip(holders["months"], row["values"])][::-1]
    if not found and row is None:
        if any(s.get("error") for s in sources.values()):
            raise SourceError(tic.SOURCE, next(s["error"] for s in sources.values() if s.get("error")))
        raise LookupError(f"país não encontrado no TIC: {name} / country not in the TIC tables: {name}")
    return {**out, "sources": sources, "note": NOTE, "page": tic.PAGE, "fixture": config.MODE == "fixtures"}


def rolling(rows: list[dict], fields: list[str], n: int) -> dict:
    """Sum of the last n rows per field; None when a value of the window is missing."""
    window = rows[-n:]
    return {f: _sum([r.get(f) for r in window]) if len(window) == n else None for f in fields}


def _global_fixture(today: date):
    weeks = [{"week_end": (today - timedelta(days=7 * i)).isoformat(), **{k: float((i % 5 - 2) * 100) for k in
              portflows.MOF_COLS}} for i in range(60, 0, -1)]
    months = {}
    y, m = today.year - 2, today.month
    for _ in range(24):
        months[f"{y}-{m:02d}"] = {f: float((m % 4 - 1) * 10) for f in portflows.ECB_FIELDS.values()}
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return weeks, months


def h_global(q):
    today = date.today()
    sources: dict = {}

    def load(key, source, url, fn):
        try:
            data, ingested, stale = fn()
            sources[key] = {"source": source, "url": url, "ingested_at": ingested, "stale": stale, "error": None}
            return data
        except (SourceError, ValueError, KeyError) as e:
            sources[key] = {"source": source, "url": url, "ingested_at": None, "stale": True, "error": str(e)}
            return None

    if config.MODE == "fixtures":
        weeks, months = _global_fixture(today)
        for key in ("japan", "euro"):
            sources[key] = {"source": fixtures.SOURCE, "url": None, "ingested_at": None, "stale": False, "error": None}
    else:
        weeks = load("japan", portflows.MOF_SOURCE, portflows.MOF_PAGE, portflows.japan)
        months = load("euro", portflows.ECB_SOURCE, portflows.ECB_PAGE,
                      lambda: portflows.euro_area(f"{today.year - 5}-01"))
    if not weeks and not months:
        raise SourceError("WFII", "; ".join(s["error"] for s in sources.values() if s.get("error")))
    japan = euro = None
    if weeks:
        fields = list(portflows.MOF_COLS)
        japan = {"currency": "JPY", "rows": weeks[-156:], "last_4w": rolling(weeks, fields, 4),
                 "last_52w": rolling(weeks, fields, 52), "fields": fields}
    if months:
        fields = list(portflows.ECB_FIELDS.values())
        rows = [{"month": m, **{f: months[m].get(f) for f in fields}} for m in sorted(months)]
        euro = {"currency": "EUR", "rows": rows, "last_12m": rolling(rows, fields, 12), "fields": fields}
    return {"japan": japan, "euro": euro, "sources": sources, "fixture": config.MODE == "fixtures"}


ROUTES_GET = [(r"^/api/wfii$", h_wfii), (r"^/api/wfii/country$", h_country), (r"^/api/wfii/global$", h_global)]
