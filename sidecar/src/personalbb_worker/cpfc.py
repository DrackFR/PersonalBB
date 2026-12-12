"""CPFC: commodity price forecasts (World Bank CMO and EIA STEO), with the latest actual prices (docs/cpfc.md).

GET /api/cpfc   the World Bank Commodity Markets Outlook table (annual, April and October), the EIA Short-Term Energy
                Outlook prices averaged by year, and the latest monthly price of the World Bank Pink Sheet per commodity

These are forecasts of two institutions, not market prices or a consensus. EIA annual averages are computed here from
the monthly values and only for years with all twelve months; years that include forecast months are flagged. The
World Bank table and Pink Sheet are nominal US dollars. A commodity a source does not cover stays blank. Fixtures mode:
synthetic, labelled FIXTURE.
"""
from __future__ import annotations

import re

from . import config, fixtures
from .net import SourceError
from .sources import eia_outlook, wbcmo, wbpink

# EIA STEO series, unit, and the Pink Sheet / CMO commodity it corresponds to
STEO_PRICES = (
    ("BREPUUS", "Petróleo Brent", "Brent crude oil", "US$/bbl", "Crude oil, Brent"),
    ("WTIPUUS", "Petróleo WTI", "WTI crude oil", "US$/bbl", None),
    ("NGHHUUS", "Gás natural Henry Hub", "Henry Hub natural gas", "US$/MMBtu", "Natural gas, United States"),
)
# CMO names that the Pink Sheet spells differently
PINK_NAMES = {
    "Coal, Australia": "Coal, Australian", "Natural gas, United States": "Natural gas, US",
    "Bananas, United States": "Banana, US", "Oranges": "Orange", "Shrimp": "Shrimps, Mexican",
    "Iron ore": "Iron ore, cfr spot", "Cotton": "Cotton, A Index", "Rice, Thailand, 5%": "Rice, Thai 5%",
    "Wheat, United States, HRW": "Wheat, US HRW", "Tea, average": "Tea, avg 3 auctions", "Tobacco": "Tobacco, US import u.v.",
    "Logs, Africa": "Logs, Cameroon", "Logs, S.E. Asia": "Logs, Malaysian", "Sawnwood, S.E. Asia": "Sawnwood, Malaysian",
    "Urea, E. Europe": "Urea",
}
STALE_MONTHS = 12  # a Pink Sheet series that stopped this long before the newest month has no "latest price"
NOTE = ("Projeções do Banco Mundial e da EIA; não são preços de mercado nem consenso. / World Bank and EIA forecasts; "
        "not market prices or a consensus.")


def _key(name: str) -> str:
    return re.sub(r"[^a-z]", "", name.lower())


def annual_steo(data: dict) -> list[dict]:
    """[{id, pt, en, unit, wb, values: {year: average}, forecast: [years with forecast months]}] from parse_steo."""
    start = data.get("forecast_from") or "9999-99"
    out = []
    for code, pt, en, unit, wb in STEO_PRICES:
        monthly = (data.get("series") or {}).get(code) or {}
        by_year: dict[str, list[float]] = {}
        for month, value in monthly.items():
            if value is not None:
                by_year.setdefault(month[:4], []).append(value)
        values = {y: round(sum(v) / len(v), 2) for y, v in sorted(by_year.items()) if len(v) == 12}
        if values:
            out.append({"id": code, "pt": pt, "en": en, "unit": unit, "wb": wb, "values": values,
                        "forecast": [y for y in values if f"{y}-12" >= start]})
    return out


def _months_apart(a: str, b: str) -> int:
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])


def latest_prices(rows: list[dict], pink: dict) -> list[dict]:
    """The CMO rows with `last` = {month, value} of the matching Pink Sheet commodity, when there is a current one."""
    by_key = {_key(name): series for name, series in pink.items()}
    newest = max((m for series in pink.values() for m in (series.get("obs") or {})), default=None)
    out = []
    for row in rows:
        series = by_key.get(_key(PINK_NAMES.get(row["name"], row["name"]))) if row["kind"] == "price" else None
        obs = (series or {}).get("obs") or {}
        month = max(obs) if obs else None
        if month and _months_apart(month, newest) >= STALE_MONTHS:
            month = None
        out.append({**row, "last": None if month is None else {"month": month, "value": round(obs[month], 2)}})
    return out


# ------------------------------------------------------------------ fixtures (synthetic, labelled FIXTURE)

def _fixture_wb() -> dict:
    years = ["2028", "2029", "2030", "2031", "2032"]
    names = (("Crude oil, Brent", "$/bbl", "Energy", 80.0), ("Natural gas, United States", "$/mmbtu", "Energy", 3.0),
             ("Copper", "$/mt", "Metals and minerals", 9000.0), ("Gold", "$/toz", "Precious metals", 2500.0),
             ("Soybeans", "$/mt", "Food", 450.0), ("Energy", None, None, 100.0))
    rows = []
    for name, unit, group, base in names:
        values = {y: round(base * (1 + (i - 2) / 25), 2) for i, y in enumerate(years)}
        rows.append({"name": name, "unit": unit, "group": group, "kind": "price" if unit else "index", "values": values,
                     "chg": {y: 4.0 for y in years[2:]}, "prev": {y: round(values[y] * 0.97, 2) for y in years[2:4]}})
    return {"years": years, "forecast_years": years[2:], "prev_years": years[2:4], "previous": "April 2030",
            "release": "October 2030", "url": None, "rows": rows}


def _fixture_steo() -> dict:
    months = [f"{y}-{m:02d}" for y in (2029, 2030, 2031) for m in range(1, 13)]
    return {"issue": "2030-06", "forecast_from": "2030-06",
            "series": {code: {m: base + i / 10 for i, m in enumerate(months)}
                       for code, base in (("BREPUUS", 80.0), ("WTIPUUS", 76.0), ("NGHHUUS", 3.0))}}


def h_cpfc(q):
    fx = config.MODE == "fixtures"
    sources: dict = {}

    def take(name: str, url: str | None, fn):
        try:
            data, ingested, stale = fn()
            sources[name] = {"source": fixtures.SOURCE if fx else name, "url": url, "ingested_at": ingested, "stale": stale,
                             "error": None}
            return data
        except (SourceError, ValueError, KeyError, LookupError, OSError) as e:
            sources[name] = {"source": name, "url": url, "ingested_at": None, "stale": True, "error": str(e)}
            return None

    wb = take("World Bank (CMO)", wbcmo.PAGE, (lambda: (_fixture_wb(), None, False)) if fx else wbcmo.forecasts)
    steo = take("EIA STEO", eia_outlook.STEO_PAGE, (lambda: (_fixture_steo(), None, False)) if fx else eia_outlook.steo)
    pink = take("Pink Sheet", wbpink.PAGE,
                (lambda: ({"Crude oil, Brent": {"obs": {"2030-05": 81.5}}, "Copper": {"obs": {"2030-05": 9100.0}}}, None, False))
                if fx else wbpink.monthly)
    if wb is None and steo is None:
        raise SourceError(wbcmo.SOURCE, sources["World Bank (CMO)"]["error"] or sources["EIA STEO"]["error"])
    return {"wb": None if wb is None else {**wb, "rows": latest_prices(wb["rows"], pink or {})},
            "steo": None if steo is None else {"issue": steo.get("issue"), "forecast_from": steo.get("forecast_from"),
                                               "rows": annual_steo(steo)},
            "sources": sources, "note": NOTE, "fixture": fx}


ROUTES_GET = [(r"^/api/cpfc$", h_cpfc)]
