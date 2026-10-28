"""ECB data portal (SDMX REST; free, no key): euro foreign-exchange reference rates and euro-area yield curves.

EXR: units of currency per 1 EUR, set by concertation at ≈14:10 CET and published at ≈16:00 CET on TARGET
business days. Information only, not for transactions (ECB terms).
YC: daily Svensson spot curves of euro-area central government bonds — AAA-rated issuers (G_N_A) or all
issuers (G_N_C) — at fixed maturities."""

import json
from datetime import date

from ..net import SourceError, get_bytes

SOURCE = "ECB"
URL = "https://data.ecb.europa.eu/data/datasets/EXR"
API = "https://data-api.ecb.europa.eu/service/data/EXR"
YC_API = "https://data-api.ecb.europa.eu/service/data/YC"
YC_URL = "https://www.ecb.europa.eu/stats/financial_markets_and_interest_rates/euro_area_yield_curves/html/index.en.html"
YC_TENORS = {"3M": 0.25, "6M": 0.5, "1Y": 1, "2Y": 2, "3Y": 3, "5Y": 5, "7Y": 7, "10Y": 10, "15Y": 15, "20Y": 20, "30Y": 30}


def _get(url: str) -> dict | None:
    """Parsed SDMX-JSON, or None when the window has no observations (the API answers 200 with an empty body)."""
    raw = get_bytes(url, SOURCE, timeout=60)
    return json.loads(raw) if raw.strip() else None


def by_dimension(d: dict, dim_id: str) -> tuple[dict[str, dict[str, float]], dict[str, str]]:
    """SDMX-JSON → ({value of `dim_id`: {date: observation}}, {value: name})."""
    dims = d["structure"]["dimensions"]
    dim = next(x for x in dims["series"] if x["id"] == dim_id)
    pos = dims["series"].index(dim)
    days = [v["id"] for v in dims["observation"][0]["values"]]
    out: dict[str, dict[str, float]] = {}
    names: dict[str, str] = {}
    for key, s in d["dataSets"][0]["series"].items():
        c = dim["values"][int(key.split(":")[pos])]
        names[c["id"]] = c.get("name") or c["id"]
        obs = out.setdefault(c["id"], {})
        for i, vals in s.get("observations", {}).items():
            if vals and vals[0] is not None:
                obs[days[int(i)]] = float(vals[0])
    return {c: dict(sorted(v.items())) for c, v in out.items()}, names


def parse(d: dict) -> tuple[dict[str, dict[str, float]], dict[str, str]]:
    """EXR SDMX-JSON → ({ccy: {date: rate}}, {ccy: name})."""
    return by_dimension(d, "CURRENCY")


def yield_curve(start: date, issuers: str = "A") -> dict[str, dict[str, float]]:
    """{tenor ("10Y"): {date: spot yield %}} for AAA (A) or all (C) euro-area government issuers since `start`."""
    key = f"B.U2.EUR.4F.G_N_{issuers}.SV_C_YM." + "+".join(f"SR_{t}" for t in YC_TENORS)
    d = _get(f"{YC_API}/{key}?startPeriod={start.isoformat()}&format=jsondata")
    if not d:
        return {}
    series, _ = by_dimension(d, "DATA_TYPE_FM")
    return {k.removeprefix("SR_"): v for k, v in series.items()}


def rates(ccys: list[str], start: date, end: date | None = None) -> tuple[dict[str, dict[str, float]], dict[str, str]]:
    """Daily reference rates of the given currencies (empty list = all) between two dates."""
    key = "+".join(sorted(c for c in ccys if c != "EUR"))
    url = f"{API}/D.{key}.EUR.SP00.A?startPeriod={start.isoformat()}&format=jsondata"
    if end:
        url += f"&endPeriod={end.isoformat()}"
    try:
        d = _get(url)
    except SourceError as e:
        if e.status == 404:  # SDMX "no results" (unknown currency)
            return {}, {}
        raise
    return parse(d) if d else ({}, {})
