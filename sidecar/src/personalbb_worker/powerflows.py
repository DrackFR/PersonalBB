"""FLSW: electricity flows; UOUT: unavailable capacity of Brazilian plants.

Sources (keyless): ONS open data (interchange between subsystems; hourly operational availability by plant), EIA-930
(demand, net generation and net interchange of every US balancing authority) and energy-charts.info (European
cross-border physical flows, ENTSO-E data, CC BY 4.0).

Signs: a Brazilian link "A>B" is positive when power goes from A to B. A US interchange is positive when the area is a
net exporter. A European partner flow is positive when the country imports from it (energy-charts convention).
"Unavailable" (computed) is installed capacity minus ONS operational availability: maintenance, forced outages and, for
hydro, loss of head; it is not an outage notice and carries no cause.
ROUTES_GET: /api/flsw/br, /api/flsw/eu, /api/flsw/us, /api/elxn/avail."""

from datetime import date, timedelta

from . import energymath as m
from .net import now_iso
from .sources import energycharts, gridfeeds as grid
from .sources import energyfeeds as feeds

EU_COUNTRIES = {"DE": ("Alemanha", "Germany"), "FR": ("França", "France"), "ES": ("Espanha", "Spain"), "IT": ("Itália", "Italy"),
                "NL": ("Países Baixos", "Netherlands"), "PL": ("Polônia", "Poland"), "PT": ("Portugal", "Portugal"),
                "AT": ("Áustria", "Austria"), "BE": ("Bélgica", "Belgium"), "CH": ("Suíça", "Switzerland"), "DK": ("Dinamarca", "Denmark")}
SUB_NAMES = {"N": "Norte", "NE": "Nordeste", "SE": "Sudeste/CO", "S": "Sul"}


def _mean(values) -> float | None:
    have = [v for v in values if v is not None]
    return sum(have) / len(have) if have else None


def _series(days: dict) -> dict:
    rows = m.pairs(days)
    values = [v for _, v in rows]
    return {"date": rows[-1][0], "last": rows[-1][1], "avg7": _mean(values[-7:]), "avg30": _mean(values[-30:]),
            "points": [[d, v] for d, v in rows[-90:]]}


def br_links(data: dict) -> list[dict]:
    out = []
    for link, days in sorted(data.items()):
        origin, dest = link.split(">")
        if not days:
            continue
        out.append({"id": link, "from": SUB_NAMES.get(origin, origin), "to": SUB_NAMES.get(dest, dest), **_series(days)})
    return out


def h_br(q):
    errors: list = []
    got = feeds.attempt(errors, grid.interchange)
    if not got:
        raise feeds.SourceError(grid.ONS, "; ".join(errors) or "sem dados / no data")
    data, ingested, stale = got
    return {"links": br_links(data), "unit": "MW médios / average MW", "errors": errors,
            **feeds.prov("ONS dados abertos (intercâmbio)", grid.FLOW_PAGE, ingested, stale)}


def eu_partners(cbpf: dict) -> list[dict]:
    out = []
    for name, row in cbpf.items():
        daily = row.get("daily") or {}
        if not daily:
            continue
        s = _series(daily)
        out.append({"name": name, **s, "now": row.get("last"), "at": row.get("at")})
    return sorted(out, key=lambda x: -abs(x["avg7"] or 0))


def h_eu(q):
    c = str(q.get("c") or "DE").upper()
    if c not in EU_COUNTRIES:
        raise ValueError(f"c: {' '.join(EU_COUNTRIES)}")
    errors: list = []
    if feeds.fixture_mode():
        got = ({p: {"daily": {d: v / 1000 for d, v in feeds._walk(f"flsw:{c}:{p}", date.today() - timedelta(days=30), 1, 900, 0.1).items()},
                    "last": 0.9, "at": None} for p in ("France", "Austria", "Poland")}, now_iso(), False)
    else:
        got = feeds.attempt(errors, energycharts.cbpf, c.lower(), 30)
    if not got:
        raise feeds.SourceError(energycharts.SOURCE, "; ".join(errors) or "sem dados / no data")
    data, ingested, stale = got
    rows = eu_partners(data)
    return {"country": c, "countries": [{"id": k, "name_pt": pt, "name_en": en} for k, (pt, en) in EU_COUNTRIES.items()],
            "rows": rows, "net_avg7": sum(r["avg7"] or 0 for r in rows) if rows else None, "unit": "GW", "errors": errors,
            **feeds.prov("energy-charts.info (ENTSO-E, CC BY 4.0)", energycharts.PAGE, ingested, stale)}


def us_rows(data: dict) -> list[dict]:
    """One row per balancing authority: 7-day averages and the net interchange series."""
    out = []
    for ba, days in data.items():
        keys = sorted(days)[-7:]
        demand, gen, inter = (_mean(days[d][i] for d in keys) for i in range(3))
        if demand is None and inter is None:
            continue
        out.append({"id": ba, "name": grid.BA_NAMES.get(ba, ba), "date": keys[-1], "demand": demand, "generation": gen, "interchange": inter,
                    "points": [[d, days[d][2]] for d in sorted(days)[-90:] if days[d][2] is not None]})
    return sorted(out, key=lambda x: -(x["demand"] or 0))


def h_us(q):
    errors: list = []
    got = feeds.attempt(errors, grid.us_balance)
    if not got:
        raise feeds.SourceError(grid.EIA, "; ".join(errors) or "sem dados / no data")
    data, ingested, stale = got
    return {"rows": us_rows(data), "unit": "MW médios / average MW", "errors": errors,
            **feeds.prov("EIA-930 Hourly Electric Grid Monitor", grid.EIA930_PAGE, ingested, stale)}


def avail_summary(data: dict) -> dict:
    by: dict = {}
    for p in data["plants"]:
        cell = by.setdefault(p.get("fuel") or p.get("type") or "?", [0.0, 0.0])
        cell[0] += p["installed"]
        cell[1] += p["unavailable"]
    fuels = [{"fuel": k, "installed": round(i, 1), "unavailable": round(u, 1), "share": u / i * 100 if i else None}
             for k, (i, u) in sorted(by.items(), key=lambda kv: -kv[1][1])]
    installed = sum(f["installed"] for f in fuels)
    unavailable = sum(f["unavailable"] for f in fuels)
    return {"fuels": fuels, "installed": installed, "unavailable": unavailable,
            "share": unavailable / installed * 100 if installed else None}


def h_avail(q):
    errors: list = []
    got = feeds.attempt(errors, grid.availability)
    if not got:
        raise feeds.SourceError(grid.ONS, "; ".join(errors) or "sem dados / no data")
    data, ingested, stale = got
    return {"date": data["date"], **avail_summary(data), "plants": data["plants"][:150], "n_plants": len(data["plants"]),
            "days": data["days"], "unit": "MW", "computed": True, "errors": errors,
            **feeds.prov("ONS dados abertos (disponibilidade de usinas)", grid.AVAIL_PAGE, ingested, stale)}


ROUTES_GET = [
    (r"^/api/flsw/br$", h_br),
    (r"^/api/flsw/eu$", h_eu),
    (r"^/api/flsw/us$", h_us),
    (r"^/api/elxn/avail$", h_avail),
]
