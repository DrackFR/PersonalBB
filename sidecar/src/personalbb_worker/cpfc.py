"""CPFC: commodity price forecasts, consensus and the futures curve, with the latest actual prices (docs/cpfc.md).

GET /api/cpfc   the World Bank Commodity Markets Outlook table (annual, April and October), the EIA Short-Term Energy
                Outlook prices averaged by year, and the latest monthly price of the World Bank Pink Sheet per commodity

/api/cpfc shows the forecasts of two institutions as each publishes them. EIA annual averages are computed here from
the monthly values and only for years with all twelve months; years that include forecast months are flagged. The
World Bank table and Pink Sheet are nominal US dollars. A commodity a source does not cover stays blank.

GET /api/cpfc/consensus   one row per commodity and year: World Bank, EIA STEO, the ECB Survey of Professional
                          Forecasters (oil only: the Brent price some fifty banks and institutes assume, with their
                          range), the Dallas Fed Energy Survey (WTI and Henry Hub at year end) and the futures curve
                          (average of the listed months of each calendar year, market-implied, not a forecast).
The `consensus` column is computed here: the simple mean of the annual-average forecasts available (World Bank, EIA,
ECB SPF; the Dallas Fed figure is a year-end level and the futures are prices, so neither enters it). Bank research
price targets are paid. Fixtures mode: synthetic, labelled FIXTURE.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from . import commcurve, config, fixtures
from .net import SourceError, now_iso
from .sources import eia_outlook, energyfeeds, energymkts, wbcmo, wbpink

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


# ------------------------------------------------------------------ consensus and futures-implied prices

# (id, pt, en, unit, World Bank CMO name, EIA STEO code, futures root, factor from the quoted unit to `unit`)
CONSENSUS = (
    ("brent", "Petróleo Brent", "Brent crude", "US$/bbl", "Crude oil, Brent", "BREPUUS", "BZ", 1.0),
    ("wti", "Petróleo WTI", "WTI crude", "US$/bbl", None, "WTIPUUS", "CL", 1.0),
    ("henry_hub", "Gás Henry Hub", "Henry Hub gas", "US$/MMBtu", "Natural gas, United States", "NGHHUUS", "NG", 1.0),
    ("ttf", "Gás Europa (TTF)", "European gas (TTF)", "US$/MMBtu", "Natural gas, Europe", None, "TTF", None),
    ("lng_japan", "GNL Japão", "LNG Japan", "US$/MMBtu", "Liquefied natural gas, Japan", None, None, 1.0),
    ("coal", "Carvão Austrália", "Coal Australia", "US$/t", "Coal, Australia", None, None, 1.0),
    ("gold", "Ouro", "Gold", "US$/oz", "Gold", None, "GC", 1.0),
    ("silver", "Prata", "Silver", "US$/oz", "Silver", None, "SI", 1.0),
    ("copper", "Cobre", "Copper", "US$/t", "Copper", None, "HG", 2204.62262),
    ("aluminium", "Alumínio", "Aluminium", "US$/t", "Aluminum", None, "ALI", 1.0),
    ("maize", "Milho", "Maize", "US$/t", "Maize", None, "ZC", 0.393683),
    ("soybeans", "Soja", "Soybeans", "US$/t", "Soybeans", None, "ZS", 0.367437),
    ("wheat", "Trigo HRW", "Wheat HRW", "US$/t", "Wheat, United States, HRW", None, "KE", 0.367437),
    ("sugar", "Açúcar bruto", "Raw sugar", "US$/kg", "Sugar, World", None, "SB", 0.0220462),
    ("coffee", "Café arábica", "Arabica coffee", "US$/kg", "Coffee, Arabica", None, "KC", 0.0220462),
)
MMBTU_PER_MWH = 3.412141633


def calendar_means(rows: list[dict], factor: float) -> dict:
    """{year: {avg, months}} of the listed month contracts of a strip."""
    by: dict = {}
    for r in rows:
        if r.get("value") is not None and r.get("month"):
            by.setdefault(r["month"][:4], []).append(r["value"] * factor)
    return {y: {"avg": round(sum(v) / len(v), 4), "months": len(v)} for y, v in sorted(by.items())}


def consensus_of(values: list[float]) -> dict | None:
    if not values:
        return None
    return {"mean": round(sum(values) / len(values), 4), "n": len(values), "low": min(values), "high": max(values)}


def consensus_rows(years: list[str], wb: dict | None, steo_rows: list[dict], spf: dict | None, dallas: dict | None,
                   strips: dict) -> list[dict]:
    """One row per commodity of CONSENSUS with what each source says for each of `years`."""
    wb_rows = {_key(r["name"]): r for r in (wb or {}).get("rows", [])}
    steo_by = {r["id"]: r for r in steo_rows}
    spf_by = {x["period"]: x for x in (spf or {}).get("rows", []) if len(x["period"]) == 4}
    out = []
    for cid, pt, en, unit, wb_name, code, root, _ in CONSENSUS:
        wb_row = wb_rows.get(_key(wb_name)) if wb_name else None
        steo = steo_by.get(code) if code else None
        cells = {}
        for y in years:
            cell = {"wb": (wb_row or {}).get("values", {}).get(y), "steo": (steo or {}).get("values", {}).get(y),
                    "spf": spf_by.get(y) if cid == "brent" else None, "dallas": None,
                    "futures": strips.get(cid, {}).get(y)}
            if dallas and cid in ("wti", "henry_hub"):
                block = dallas.get(cid) or {}
                offset = int(y) - int(dallas.get("year") or 0)
                cell["dallas"] = block.get("year_end") if offset == 0 else block.get("two_years") if offset == 2 else None
            annual = [v for v in (cell["wb"], cell["steo"], (cell["spf"] or {}).get("median")) if v is not None]
            cell["consensus"] = consensus_of(annual)
            cells[y] = cell
        out.append({"id": cid, "name_pt": pt, "name_en": en, "unit": unit, "root": root, "years": cells})
    return out


def _fixture_strips() -> dict:
    y = date.today().year
    return {cid: {str(y + i): {"avg": 80.0 - i, "months": 12} for i in range(3)} for cid, *_ in CONSENSUS}


def _strips(errors: list) -> dict:
    """{commodity id: {year: {avg, months}}} from the listed contracts of each futures root."""
    fx = None

    def one(spec):
        cid, root, factor = spec[0], spec[6], spec[7]
        try:
            rows = commcurve.curve(root)["points"]  # only contracts with a fresh price
        except (SourceError, KeyError, ValueError, LookupError) as e:
            return cid, None, f"{root}: {e}"
        return cid, (rows, factor), None

    out = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for cid, got, error in pool.map(one, [c for c in CONSENSUS if c[6]]):
            if error:
                errors.append(error)
                continue
            rows, factor = got
            if factor is None:  # TTF: EUR/MWh -> US$/MMBtu at the current rate
                if fx is None:
                    bars = energyfeeds.attempt(errors, energyfeeds.yahoo_bars, ("EURUSD=X",))
                    series = (bars[0].get("EURUSD=X") if bars else None) or {}
                    fx = series[max(series)] if series else 0
                if not fx:
                    continue
                factor = fx / MMBTU_PER_MWH
            out[cid] = calendar_means(rows, factor)
    return out


def h_consensus(q):
    fx = config.MODE == "fixtures"
    errors: list = []
    sources: dict = {}

    def take(name: str, url: str | None, fn):
        try:
            data, ingested, stale = fn()
            sources[name] = {"source": fixtures.SOURCE if fx else name, "url": url, "ingested_at": ingested, "stale": stale, "error": None}
            return data
        except (SourceError, ValueError, KeyError, LookupError, OSError) as e:
            sources[name] = {"source": name, "url": url, "ingested_at": None, "stale": True, "error": str(e)}
            return None

    year = 2030 if fx else date.today().year
    years = [str(year + i) for i in range(3)]
    wb = take("World Bank (CMO)", wbcmo.PAGE, (lambda: (_fixture_wb(), now_iso(), False)) if fx else wbcmo.forecasts)
    steo = take("EIA STEO", eia_outlook.STEO_PAGE, (lambda: (_fixture_steo(), now_iso(), False)) if fx else eia_outlook.steo)
    spf = take("ECB SPF", energymkts.SPF_PAGE, energymkts.spf_oil)
    dallas = take("Dallas Fed Energy Survey", energymkts.DES_INDEX, energymkts.dallas_survey)
    strips = _fixture_strips() if fx else _strips(errors)
    if strips:
        sources["Futuros / futures"] = {"source": fixtures.SOURCE if fx else "Yahoo Finance · ICE", "url": None, "ingested_at": now_iso(),
                                        "stale": False, "error": None}
    if wb is None and steo is None and spf is None and not strips:
        raise SourceError(wbcmo.SOURCE, sources["World Bank (CMO)"]["error"] or "sem dados / no data")
    rows = consensus_rows(years, wb, annual_steo(steo) if steo else [], spf, dallas, strips)
    return {"years": years, "rows": rows, "spf": spf, "dallas": dallas, "errors": errors, "sources": sources, "computed": True, "fixture": fx}


ROUTES_GET = [(r"^/api/cpfc$", h_cpfc), (r"^/api/cpfc/consensus$", h_consensus)]
