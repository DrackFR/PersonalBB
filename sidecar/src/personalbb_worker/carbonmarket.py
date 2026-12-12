"""CARX: carbon price, emissions by country and CDM projects.

Sources (keyless): EEX primary auctions of EU allowances (price of the auction, not the secondary market), Our World
in Data (CO2 per country from the Global Carbon Budget; share of emissions under a carbon tax or ETS from the World
Bank's carbon pricing data) and the UNFCCC CDM database (projects registered and CERs issued).

Voluntary-market and other compliance prices have no free redistributable series and are not shown. Emissions by
sector and by company stay in /api/co2 (Climate TRACE). ROUTES_GET: /api/carx/price, /countries, /cdm."""

from datetime import date

from . import energymath as m
from .sources import energyfeeds as feeds
from .sources import owid

FIRST_YEAR = 2020  # the EEX public report files start in 2020
EEX_PAGE = "https://www.eex.com/en/markets/environmentals/eu-ets-auctions"

ISO2 = {"CN": ("China", "China"), "IN": ("Índia", "India"), "BR": ("Brasil", "Brazil"), "VN": ("Vietnã", "Vietnam"),
        "MX": ("México", "Mexico"), "KR": ("Coreia do Sul", "South Korea"), "ID": ("Indonésia", "Indonesia"),
        "MY": ("Malásia", "Malaysia"), "TH": ("Tailândia", "Thailand"), "CL": ("Chile", "Chile"), "CO": ("Colômbia", "Colombia"),
        "PE": ("Peru", "Peru"), "PH": ("Filipinas", "Philippines"), "ZA": ("África do Sul", "South Africa"),
        "AR": ("Argentina", "Argentina"), "TR": ("Turquia", "Turkey"), "PK": ("Paquistão", "Pakistan"), "EG": ("Egito", "Egypt"),
        "IL": ("Israel", "Israel"), "HN": ("Honduras", "Honduras"), "GT": ("Guatemala", "Guatemala"), "EC": ("Equador", "Ecuador"),
        "UY": ("Uruguai", "Uruguay"), "KE": ("Quênia", "Kenya"), "UG": ("Uganda", "Uganda"), "LK": ("Sri Lanka", "Sri Lanka")}


def auction_points(rows: list) -> list[dict]:
    """Auctions with a clearing price (cancelled ones have none), one per day: the volume-weighted price."""
    days: dict[str, list] = {}
    for r in rows:
        price, volume = r.get("price"), r.get("volume")
        if price is None or not r.get("date"):
            continue
        d = days.setdefault(r["date"], [0.0, 0.0, 0.0, 0])
        w = volume or 0.0
        d[0] += price * w
        d[1] += w
        d[2] += price
        d[3] += 1
    return [{"date": day, "price": (pv / v) if v else s / n, "volume": v or None, "revenue": pv if v else None}
            for day, (pv, v, s, n) in sorted(days.items())]


def year_stats(points: list[dict]) -> list[dict]:
    out: dict[str, dict] = {}
    for p in points:
        y = out.setdefault(p["date"][:4], {"year": p["date"][:4], "prices": [], "volume": 0.0, "revenue": 0.0})
        y["prices"].append(p["price"])
        y["volume"] += p["volume"] or 0.0
        y["revenue"] += p["revenue"] or 0.0
    return [{"year": y["year"], "auctions": len(y["prices"]), "avg": sum(y["prices"]) / len(y["prices"]), "min": min(y["prices"]),
             "max": max(y["prices"]), "volume": y["volume"] or None, "revenue": y["revenue"] or None}
            for _, y in sorted(out.items())]


def h_price(q):
    errors: list = []
    rows, when, stale = [], [], False
    for year in range(FIRST_YEAR, date.today().year + 1):
        got = feeds.attempt(errors, feeds.eua_auctions, year)
        if got is None:
            continue
        data, ingested, old = got
        rows.extend(data)
        when.append(ingested)
        stale = stale or old
    points = auction_points(rows)
    if not points:
        raise feeds.SourceError("EEX", "; ".join(errors) or "sem leilões / no auctions")
    last = m.changes({p["date"]: p["price"] for p in points})
    return {"last": last, "points": [[p["date"], round(p["price"], 2), p["volume"]] for p in points], "years": year_stats(points),
            "unit": "EUR/tCO2", "errors": errors, **feeds.prov("EEX (leilões primários / primary auctions)", EEX_PAGE, min(when), stale)}


def latest(chart: dict, code: str) -> tuple[int | None, list]:
    rows = chart["rows"].get(code) or {}
    for year in sorted(rows, key=int, reverse=True):
        if any(v is not None for v in rows[year]):
            return int(year), rows[year]
    return None, []


def value_at(chart: dict, code: str, year: int, i: int = 0) -> float | None:
    rows = chart["rows"].get(code) or {}
    row = rows.get(year) or rows.get(str(year))
    return row[i] if row and i < len(row) else None


def country_rows(co2: dict, per_capita: dict | None, coverage: dict | None) -> list[dict]:
    out = []
    for code, (pt, en) in owid.COUNTRIES.items():
        year, row = latest(co2, code)
        if not year or row[0] is None:
            continue
        total = row[0]
        prev, five = value_at(co2, code, year - 1), value_at(co2, code, year - 5)
        pc = latest(per_capita, code)[1] if per_capita else []
        cy, cov = latest(coverage, code) if coverage else (None, [])
        cov = list(cov) + [None] * (3 - len(cov))
        out.append({"code": code, "name_pt": pt, "name_en": en, "year": year, "mt": total / 1e6,
                    "y_pct": (total / prev - 1) * 100 if prev else None, "y5_pct": (total / five - 1) * 100 if five else None,
                    "per_capita": pc[0] if pc else None, "covered_pct": cov[0], "tax_pct": cov[1], "ets_pct": cov[2],
                    "coverage_year": cy,
                    "points": [[int(y), round(v[0] / 1e6, 2)] for y, v in sorted((co2["rows"].get(code) or {}).items(), key=lambda x: int(x[0]))
                               if v[0] is not None and int(y) >= 1990]})
    return sorted(out, key=lambda r: -r["mt"])


def h_countries(q):
    errors: list = []
    charts = {key: feeds.attempt(errors, feeds.owid_chart, slug)
              for key, slug in (("co2", "annual-co2-emissions-per-country"), ("pc", "co2-emissions-per-capita"),
                                ("cov", "carbon-tax-trading-coverage"))}
    if not charts["co2"]:
        raise feeds.SourceError("Our World in Data", "; ".join(errors) or "sem dados / no data")
    meta = charts["co2"]["meta"]
    return {"rows": country_rows(charts["co2"], charts["pc"], charts["cov"]), "errors": errors,
            **feeds.prov("Our World in Data (Global Carbon Budget · World Bank)", meta["url"], meta["fetched_at"], meta["stale"])}


def _top(table: dict, names: dict | None = None, limit: int = 15) -> list[dict]:
    out = []
    for key, (count, reductions) in table.items():
        pt, en = (names or {}).get(key, (key, key))
        out.append({"id": key, "name_pt": pt, "name_en": en, "projects": count, "reductions": reductions})
    return sorted(out, key=lambda x: (-x["projects"], x["id"]))[:limit]


def h_cdm(q):
    data, ingested, stale = feeds.cdm()
    hosts = _top(data["hosts"], ISO2)
    for h in hosts:
        h["issued"] = data["issued_by_host"].get(h["id"])
    br = data["brazil"]
    return {"registered": data["registered"], "status": data["status"], "hosts": hosts, "types": _top(data["types"]),
            "years": data["years"], "issued_by_year": data["issued_by_year"],
            "issued_total": sum(data["issued_by_host"].values()), "brazil_total": len(br), "brazil": br[:200],
            **feeds.prov("UNFCCC CDM database", feeds.CDM_PAGE, ingested, stale)}


ROUTES_GET = [
    (r"^/api/carx/price$", h_price),
    (r"^/api/carx/countries$", h_countries),
    (r"^/api/carx/cdm$", h_cdm),
]
