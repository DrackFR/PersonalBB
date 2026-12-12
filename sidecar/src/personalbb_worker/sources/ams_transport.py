"""USDA AMS Grain Transportation data on agtransport.usda.gov (Socrata, keyless; checked live 2026-12-12).

  https://agtransport.usda.gov/resource/<id>.json?$select=…&$where=…&$order=…&$limit=…
    deqi-uken  downbound grain barge spot rates, % of tariff, weekly, 7 Mississippi River System locations
    7spn-fbua  the same market in US$ per short ton, by river segment, weekly
    svms-9yya  one-month-ahead barge rates (% of tariff), uuhv-5etw three months ahead
    t8ts-gakx  Columbia–Snake downbound barge rates, US$ per ton, monthly
    v85y-3hep  grain basis by market and commodity, weekly (cash bid − futures), collected by AMS from GeoGrain
    j6ns-hzra  ocean freight for soybeans from Brazilian ports to China and Germany, US$/t, quarterly
    i4ty-m7hq  Brazilian truck rate for exported soybeans, weighted average, monthly
AMS publishes these as open data of the Grain Transportation Report."""

import math
import random
import urllib.parse
from datetime import date, timedelta

from .. import config
from ..kvcache import cached
from ..net import SourceError, get_json

SOURCE = "USDA AMS"
BASE = "https://agtransport.usda.gov/resource"
PAGE = "https://agtransport.usda.gov/"
TTL = 12 * 3600
LIMIT = 50000

DATASETS = {
    "spot": ("deqi-uken", "date"), "ton": ("7spn-fbua", "date"), "fwd1": ("svms-9yya", "date"), "fwd3": ("uuhv-5etw", "date"),
    "pnw": ("t8ts-gakx", "date"), "basis": ("v85y-3hep", "date"), "ocean_br": ("j6ns-hzra", "quarter_ending_date"),
    "truck_br": ("i4ty-m7hq", "month_year"),
}


def url(dataset: str, since: date, extra: str = "") -> str:
    ds, col = DATASETS[dataset]
    q = {"$where": f"{col} >= '{since.isoformat()}'" + (f" AND {extra}" if extra else ""), "$order": f"{col} ASC", "$limit": LIMIT}
    return f"{BASE}/{ds}.json?" + urllib.parse.urlencode(q)


def rows(dataset: str, years: int, extra: str = "") -> tuple[list[dict], str | None, bool]:
    """Raw rows of the last `years` years, cached."""
    if dataset not in DATASETS:
        raise ValueError(f"dataset: {' '.join(DATASETS)}")
    since = date.today() - timedelta(days=365 * years)
    if config.MODE == "fixtures":
        return synthetic(dataset, since), None, False

    def fetch():
        got = get_json(url(dataset, since, extra), SOURCE, timeout=90)
        if not isinstance(got, list):
            raise SourceError(SOURCE, "resposta inesperada do AgTransport / unexpected AgTransport response")
        return got

    return cached(f"barg:{dataset}:{years}:{extra}", TTL, fetch)


def _f(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def series(data: list[dict], key: str, value: str, date_col: str = "date") -> dict[str, list[tuple[str, float]]]:
    """{key value: [(YYYY-MM-DD, value)] oldest first}; rows without a value are left out (never zero)."""
    out: dict[str, dict[str, float]] = {}
    for r in data:
        k, d, v = str(r.get(key) or "").strip(), str(r.get(date_col) or "")[:10], _f(r.get(value))
        if k and d and v is not None:
            out.setdefault(k, {})[d] = v
    return {k: sorted(v.items()) for k, v in out.items()}


# ------------------------------------------------------------------ fixtures mode

LOCATIONS = ["Twin Cities", "Mid-Mississippi", "Lower Illinois River", "St. Louis", "Cincinnati", "Lower Ohio", "Cairo-Memphis"]


def synthetic(dataset: str, since: date) -> list[dict]:
    rng = random.Random(dataset)
    out: list[dict] = []
    today = date.today()
    d = since
    while d <= today:
        if dataset in ("spot", "fwd1", "fwd3"):
            for i, loc in enumerate(LOCATIONS):
                out.append({"date": d.isoformat(), "location": loc, "rate": str(round(350 + 30 * i + 60 * rng.random(), 1))})
        elif dataset == "ton":
            for i, loc in enumerate(("Dubuque – Genoa", "Keithsburg – Savanna", "St. Louis – Cairo")):
                out.append({"date": d.isoformat(), "river_system_location": loc, "price_per_ton": str(round(25 + 3 * i + rng.random(), 2))})
        elif dataset == "pnw":
            for port in ("Lewiston, ID", "Dalles,OR"):
                out.append({"date": d.isoformat(), "ports": port, "price_per_ton": str(round(18 + rng.random(), 2))})
        elif dataset == "basis":
            for market in ("Gulf - Louisiana", "Iowa"):
                for com in ("Corn", "Soybeans"):
                    out.append({"date": d.isoformat(), "market_name": market, "market_type": "Elevator Bid", "commodity": com,
                                "bid": str(round(4 + rng.random(), 2)), "futures_price": "4.5", "basis": str(round(rng.random() - 0.3, 2))})
        elif dataset == "ocean_br":
            for dest in ("China", "Germany"):
                out.append({"quarter_ending_date": d.isoformat(), "port": "Santos", "destination": dest, "rate": str(round(35 + 3 * rng.random(), 2))})
        elif dataset == "truck_br":
            out.append({"month_year": d.isoformat(), "freight_price": str(round(8 + rng.random(), 2)), "index": "100"})
        d += timedelta(days=91 if dataset == "ocean_br" else 30 if dataset in ("pnw", "truck_br") else 7)
    return out
