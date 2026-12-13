"""Keyless physical-market sources behind the energy screens beyond the EIA dnav tables: grades, hubs, coal, biofuel
credits, LNG cargoes, weekly releases and the producers' price survey. Formats checked on the live files on 2026-12-12.

- EIA "Daily Prices" page (today-in-energy): spot crude and products of the last close, and next-day natural gas, power
  and spark spread for ten US regions. The page holds one day only, so every reading is kept (kv nrg:eiahubs) and the
  history grows from there.
- National Gas (Britain's transmission operator, open data): the System Average Price of the gas traded for each day,
  p/kWh. The one free daily physical European gas price found.
- EIA coal weekly: spot coal by basin (US$/short ton), five weeks per file, kept the same way (kv nrg:coalwk).
- Alberta Economic Dashboard: monthly WTI, Western Canadian Select and the differential.
- B3 historical series of CBIOs (Brazil's RenovaBio carbon credit): trades, prices, volume. B3 states the data are its
  property, for information only: personal use, not redistributed.
- ICE public product pages (icefut): daily settlements of API2 Rotterdam coal and of the RIN futures (US biofuel
  credits, D4 and D6 OPIS, D5 ICE). Delayed, personal use.
- DOE / FECM "Natural Gas Imports and Exports Monthly": every US LNG cargo with date, terminal, destination, tanker and
  volume (xlsx linked from the year page; the file name changes each month).
- Dallas Fed Energy Survey: the WTI and Henry Hub prices that E&P and service firms expect (quarterly).
- ECB Survey of Professional Forecasters (individual answers, public zip): the oil price that some fifty banks and
  institutes assume, by quarter and year (mean, median, range computed here).
- TradingView calendar (tradingview_calendar): weekly API and EIA petroleum figures and the Baker Hughes rig counts,
  with the market consensus when there is one. Unofficial, personal use.

Every function returns (data, ingested_at, stale) from the kv cache. In fixtures mode nothing is read: a small
deterministic set is returned (source FIXTURE)."""

import base64
import csv
import io
import json
import re
import time
import zipfile
from datetime import date, timedelta
from html import unescape
from xml.etree import ElementTree

from .. import net, store
from ..kvcache import cached
from ..net import SourceError, cached_file, get_bytes, get_json, now_iso
from . import eia_outlook, icefut, tradingview_calendar as tvcal, wbpink
from .energyfeeds import _f, _fx, _serial, _walk, fixture_mode

EIA = "EIA"
H = 3600

# ------------------------------------------------------------------ EIA daily prices (one day per reading)

TIE_URL = "https://www.eia.gov/todayinenergy/prices.php"
TIE_KEY = "nrg:eiahubs"
TIE_KEEP = 800  # days of history kept

# region on the page -> (id, gas pricing point, power pricing point), as the page's own legend table names them
REGIONS = {
    "New England": ("NEWENG", "Algonquin Citygate", "Mass Hub (ISO-NE)"),
    "New York City": ("NYC", "Transco Zone 6 NY", "NYISO Zone J"),
    "Mid-Atlantic": ("MIDATL", "TETCO M3", "PJM Western Hub"),
    "Midwest": ("MIDWEST", "Chicago Citygate", "MISO Illinois Hub"),
    "Louisiana": ("HENRY", "Henry Hub", "Entergy"),
    "Houston": ("HOUSTON", "Houston Ship Channel", "Houston Zone"),
    "Southwest": ("SANJUAN", "El Paso San Juan", "Palo Verde"),
    "Southern CA": ("SOCAL", "SoCal Border", "CAISO SP15"),
    "Northern CA": ("PGE", "PG&E Citygate", "CAISO NP15"),
    "Northwest": ("SUMAS", "Northwest Sumas", "Mid-Columbia"),
}

_GROUPS = (("Crude Oil", "crude", "US$/bbl"), ("Gasoline", "gasoline", "US$/gal"), ("Heating Oil", "heating_oil", "US$/gal"),
           ("Low-Sulfur Diesel", "diesel", "US$/gal"), ("Propane", "propane", "US$/gal"))


def _cells(row: str) -> list[str]:
    return [re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", c))).strip()
            for c in re.findall(r"<t[hd][^>]*>.*?</t[hd]>", row, re.S)]


def _close_day(s: str) -> str | None:
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{2})\b", s)
    if not m:
        return None
    try:
        return date(2000 + int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return None


def parse_today(page: str) -> dict:
    """{close, spot: [{group, area, unit, price}], regions: [{id, gas, power, spark, …}]} of the Daily Prices page."""
    close, spot, regions = None, [], []
    for table in re.findall(r"<table.*?</table>", page, re.S):
        head = re.match(r"<table[^>]*>", table).group(0)
        rows = [_cells(r) for r in re.findall(r"<tr.*?</tr>", table, re.S)]
        if 'summary="Spot Petroleum Prices"' in head:
            group = unit = None
            for c in rows:
                if len(c) == 1 and "Close" in c[0] and close is None:
                    close = _close_day(c[0])
                if len(c) == 1 and c[0].startswith("Retail"):
                    break
                if len(c) == 4 and c[0] != "Product":
                    hit = next((g for g in _GROUPS if c[0].startswith(g[0])), None)
                    group, unit = (hit[1], hit[2]) if hit else (None, None)
                    area, price, pct = c[1], c[2], c[3]
                elif len(c) == 3:
                    area, price, pct = c
                else:
                    continue
                if group and _f(price) is not None:
                    spot.append({"group": group, "area": area, "unit": unit, "price": _f(price), "d_pct": _f(pct)})
        elif 'summary="Spot Natural Gas and Electric' in head:
            for c in rows:
                if len(c) == 6 and c[0] in REGIONS:
                    rid, gp, pp = REGIONS[c[0]]
                    regions.append({"id": rid, "region": c[0], "gas_point": gp, "power_point": pp, "gas": _f(c[1]), "gas_d_pct": _f(c[2]),
                                    "power": _f(c[3]), "power_d_pct": _f(c[4]), "spark": _f(c[5])})
    if not spot and not regions:
        raise SourceError(EIA, "formato da página de preços diários mudou / daily prices page format changed")
    return {"close": close, "spot": spot, "regions": regions}


def _merge_history(key: str, days: dict, keep: int) -> dict:
    """{day: value} kept across readings (kv), newest reading winning."""
    try:
        old = json.loads(store.kv_get(key) or "{}")
    except ValueError:
        old = {}
    merged = {**old, **days}
    merged = {d: merged[d] for d in sorted(merged)[-keep:]}
    if merged != old:
        store.kv_set(key, json.dumps(merged))
    return merged


def eia_today() -> tuple[dict, str, bool]:
    """The last day read plus "history": {region id: {day: [gas, power]}} of every day read so far."""
    if fixture_mode():
        day = (date.today() - timedelta(days=2)).isoformat()
        regions = [{"id": rid, "region": name, "gas_point": gp, "power_point": pp, "gas": 2.5 + i / 10, "gas_d_pct": 0.5,
                    "power": 35.0 + i, "power_d_pct": -0.4, "spark": 17.5 + i / 10} for i, (name, (rid, gp, pp)) in enumerate(REGIONS.items())]
        spot = [{"group": "crude", "area": a, "unit": "US$/bbl", "price": p, "d_pct": -0.2}
                for a, p in (("WTI", 80.0), ("Brent", 84.0), ("Louisiana Light", 82.5))]
        hist = {r["id"]: {d: [r["gas"], r["power"]] for d in _walk("tie", date.today() - timedelta(days=40), 1, 1, 0.02)} for r in regions}
        return _fx({"close": day, "spot": spot, "regions": regions, "history": hist})

    def fetch():
        return parse_today(get_bytes(TIE_URL, EIA, timeout=30).decode("utf-8", "replace"))
    data, ingested, stale = cached("nrg:eiatoday", 6 * H, fetch)
    day = data.get("close") or ingested[:10]
    kept = _merge_history(TIE_KEY, {day: {r["id"]: [r["gas"], r["power"]] for r in data["regions"]}}, TIE_KEEP)
    history: dict = {}
    for d, by_region in kept.items():
        for rid, v in by_region.items():
            history.setdefault(rid, {})[d] = v
    return {**data, "history": history}, ingested, stale


# ------------------------------------------------------------------ National Gas: the British physical price

NGAS = "National Gas"
NGAS_URL = ("https://data.nationalgas.com/api/find-gas-data-download?applicableFor=Y&dateFrom={start}&dateTo={end}"
            "&dateType=GASDAY&latestFlag=Y&ids={item}&type=CSV")
NGAS_PAGE = "https://data.nationalgas.com/find-gas-data"
SAP_ITEM = "PUBOB603"  # System Average Price of the day's trades, pence per kWh
KWH_PER_MMBTU = 293.07107


def parse_ngas(raw: bytes) -> dict:
    """{gas day: value} of a data-item CSV (columns "Applicable For" dd/mm/yyyy and "Value"); the latest publication wins."""
    rows = csv.DictReader(io.StringIO(raw.decode("utf-8-sig", "replace")))
    if not rows.fieldnames or "Value" not in rows.fieldnames or "Applicable For" not in rows.fieldnames:
        raise SourceError(NGAS, "formato do CSV mudou / CSV format changed")
    seen: dict = {}
    for r in rows:
        m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", (r.get("Applicable For") or "").strip())
        v = _f(r.get("Value"))
        if not m or v is None:
            continue
        day = f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
        stamp = r.get("Applicable At") or ""
        key = (stamp[6:10], stamp[3:5], stamp[:2], stamp[11:])
        if day not in seen or key > seen[day][0]:
            seen[day] = (key, v)
    return {d: v for d, (_, v) in sorted(seen.items())}


def nbp_sap(days: int = 370) -> tuple[dict, str, bool]:
    """{gas day: p/kWh} of the British System Average Price."""
    if fixture_mode():
        return _fx(_walk("sap", date.today() - timedelta(days=days), 1, 3.0, 0.02))

    def fetch():
        url = NGAS_URL.format(start=(date.today() - timedelta(days=days)).isoformat(), end=date.today().isoformat(), item=SAP_ITEM)
        got = parse_ngas(get_bytes(url, NGAS, timeout=60))
        if not got:
            raise SourceError(NGAS, "sem preços no período / no prices in the period")
        return got
    return cached(f"nrg:sap:{days}", 6 * H, fetch)


# ------------------------------------------------------------------ EIA coal weekly

COAL_URL = "https://www.eia.gov/coal/markets/coal_markets_json.php"
COAL_PAGE = "https://www.eia.gov/coal/markets/"
COAL_KEY = "nrg:coalwk"
# key in the file -> (id, name pt, name en). Uinta stopped being assessed in April 2024 (the file repeats the last value).
COAL_BASINS = {"CENTRAL_APP": ("CAPP", "Apalaches Central (12.500 Btu)", "Central Appalachia (12,500 Btu)"),
               "NORTHERN_APP": ("NAPP", "Apalaches Norte (13.000 Btu)", "Northern Appalachia (13,000 Btu)"),
               "ILLIOIS_BASIN": ("ILB", "Bacia de Illinois (11.800 Btu)", "Illinois Basin (11,800 Btu)"),
               "POWDER_RIVER_BASIN": ("PRB", "Powder River (8.800 Btu)", "Powder River Basin (8,800 Btu)")}


def _us_date(s) -> str | None:
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})", str(s or "").strip())
    if not m:
        return None
    y = int(m.group(3))
    try:
        return date(y if y > 99 else 2000 + y, int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return None


def parse_coal(payload) -> dict:
    """{"short_ton": {week: {basin id: US$}}, "mmbtu": {…}}; rows that are not weeks (the "change" row) are skipped."""
    try:
        block = payload["data"][0]
        tables = {"short_ton": block["snl_dpst"], "mmbtu": block["snl_mmbtu"]}
    except (KeyError, IndexError, TypeError):
        raise SourceError(EIA, "formato do JSON de carvão mudou / coal JSON format changed") from None
    out = {}
    for unit, rows in tables.items():
        weeks = {}
        for r in rows:
            day = _us_date(r.get("WEEK_ENDING_DATE"))
            vals = {COAL_BASINS[k][0]: _f(v) for k, v in r.items() if k in COAL_BASINS and _f(v) is not None}
            if day and vals:
                weeks[day] = vals
        out[unit] = weeks
    if not out["short_ton"]:
        raise SourceError(EIA, "JSON de carvão sem semanas / coal JSON without weeks")
    return out


def coal_weekly() -> tuple[dict, str, bool]:
    if fixture_mode():
        start = date.today() - timedelta(days=7 * 30)
        weeks = sorted(_walk("coal", start, 7, 1, 0.02))
        st = {d: {"CAPP": 88.0, "NAPP": 68.0, "ILB": 56.0, "PRB": 14.6} for d in weeks}
        return _fx({"short_ton": st, "mmbtu": {d: {k: round(v / 25, 3) for k, v in r.items()} for d, r in st.items()}})

    def fetch():
        return parse_coal(get_json(COAL_URL, EIA, timeout=30))
    data, ingested, stale = cached("nrg:coaljson", 12 * H, fetch)
    return {unit: _merge_history(f"{COAL_KEY}:{unit}", data[unit], 260) for unit in ("short_ton", "mmbtu")}, ingested, stale


# ------------------------------------------------------------------ Alberta: WCS

ALBERTA = "Alberta Economic Dashboard"
ALBERTA_URL = "https://api.economicdata.alberta.ca/data?table=OilPrices"
ALBERTA_PAGE = "https://economicdashboard.alberta.ca/dashboard/oil-prices/"


def parse_alberta(payload) -> dict:
    """{"WTI"|"WCS"|"Differential": {YYYY-MM: US$/bbl}}; the API spells the key "Type " with a trailing space."""
    out: dict = {}
    for r in payload if isinstance(payload, list) else []:
        kind = str(r.get("Type ") or r.get("Type") or "").strip()
        v, day = _f(r.get("Value")), str(r.get("Date") or "")[:7]
        if kind and v is not None and re.fullmatch(r"\d{4}-\d{2}", day):
            out.setdefault(kind, {})[day] = v
    if "WCS" not in out:
        raise SourceError(ALBERTA, "resposta sem WCS / response without WCS")
    return out


def alberta_oil() -> tuple[dict, str, bool]:
    if fixture_mode():
        start = date.today() - timedelta(days=30 * 40)
        wti = {d[:7]: v for d, v in _walk("ab:wti", start, 30, 78, 0.03).items()}
        return _fx({"WTI": wti, "WCS": {d: round(v - 13, 2) for d, v in wti.items()}, "Differential": {d: 13.0 for d in wti}})

    def fetch():
        return parse_alberta(get_json(ALBERTA_URL, ALBERTA, timeout=30))
    return cached("nrg:alberta:oil", 24 * H, fetch)


# ------------------------------------------------------------------ B3: CBIO

B3 = "B3"
B3_CBIO = "B3 CBIO"  # its own pacing: the other B3 readers are not slowed down
CBIO_URL = "https://sistemaswebb3-balcao.b3.com.br/historicalSeriesProxy/historicalSeriesCall/"
CBIO_PAGE = "https://www.b3.com.br/pt_br/market-data-e-indices/servicos-de-dados/market-data/historico/renda-fixa/cbio/"
# B3's "idInformation" values for CBIO
CBIO_KIND = {"stock": 1, "deposits": 2, "trades": 3, "retired": 4}


net.MIN_INTERVAL.setdefault(B3_CBIO, 2.0)  # B3 answers an empty body to requests in quick succession


def _b3_call(method: str, params: dict) -> bytes:
    token = base64.b64encode(json.dumps(params, separators=(",", ":")).encode()).decode()
    url = f"{CBIO_URL}{method}/{token}"
    raw = get_bytes(url, B3_CBIO, timeout=45)
    if not raw.strip():
        time.sleep(3)
        raw = get_bytes(url, B3_CBIO, timeout=45)
    if not raw.strip():
        raise SourceError(B3, "resposta vazia (limite de requisições) / empty answer (request limit)")
    return raw


def _br(v) -> float | None:
    """A pt-BR number: "485.718" is 485 718 and "26,492927" has a decimal comma."""
    return _f(str(v or "").strip().replace(".", "").replace(",", "."))


def parse_cbio(raw: bytes) -> dict:
    """{YYYY-MM-DD: [last cells as numbers]} of a GetDownload answer (base64 text of a ';' CSV, latin-1, pt-BR
    numbers). Rows are keyed by their date; the header row gives the column names."""
    try:
        text = base64.b64decode(raw.strip().strip(b'"'), validate=True).decode("latin-1")
    except (ValueError, UnicodeDecodeError):
        raise SourceError(B3, "resposta do CBIO ilegível / unreadable CBIO response") from None
    rows = list(csv.reader(io.StringIO(text), delimiter=";"))
    head = next((i for i, r in enumerate(rows) if r and r[0].strip() == "Data"), None)
    if head is None:
        raise SourceError(B3, "formato do CSV do CBIO mudou / CBIO CSV format changed")
    names = [c.strip() for c in rows[head]]
    out = {}
    for r in rows[head + 1:]:
        m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", (r[0] if r else "").strip())
        if m:
            out[f"{m.group(3)}-{m.group(2)}-{m.group(1)}"] = {n: _br(v) for n, v in zip(names[1:], r[1:]) if _br(v) is not None}
    return {"columns": names, "rows": out}


def cbio_trades(since: date) -> tuple[dict, str, bool]:
    """{day: {trades, volume (CBIOs), low, avg, high, value (R$)}} of definitive CBIO trades since `since`."""
    if fixture_mode():
        walk = _walk("cbio", since, 1, 55, 0.02)
        return _fx({d: {"trades": 140.0, "volume": 520000.0, "low": round(v * 0.96, 2), "avg": v, "high": round(v * 1.03, 2),
                        "value": round(v * 520000, 2)} for d, v in walk.items()})

    def fetch():
        raw = _b3_call("GetDownload", {"language": "pt-br", "asset": "CBIO", "idInformation": CBIO_KIND["trades"],
                                       "dateInitial": since.isoformat(), "dateFinal": date.today().isoformat()})
        got = parse_cbio(raw)
        cols = got["columns"]

        def col(*words):
            return next((c for c in cols if all(w in c for w in words)), None)
        pick = {"trades": col("Neg"), "low": col("M", "nimo"), "avg": col("dio"), "high": col("ximo"), "value": col("Financeiro")}
        totals = [c for c in cols if c.strip() == "Total"]
        out = {}
        for d, r in got["rows"].items():
            if d < since.isoformat():
                continue
            row = {k: r.get(v) for k, v in pick.items() if v}
            row["volume"] = r.get(totals[-1]) if totals else None
            out[d] = row
        if not out:
            raise SourceError(B3, "sem negócios de CBIO no período / no CBIO trades in the period")
        return out
    return cached(f"nrg:cbio:trades:{since.isoformat()}", 6 * H, fetch)


def cbio_totals(kind: str, since: date) -> tuple[dict, str, bool]:
    """{day: total CBIOs} of B3's custody stock ("stock") or of the retirements by day ("retired")."""
    if fixture_mode():
        return _fx({d: round(v) for d, v in _walk(f"cbio:{kind}", since, 1, 2e7 if kind == "stock" else 2e5, 0.01).items()})

    def fetch():
        raw = _b3_call("GetDownload", {"language": "pt-br", "asset": "CBIO", "idInformation": CBIO_KIND[kind],
                                       "dateInitial": since.isoformat(), "dateFinal": date.today().isoformat()})
        got = parse_cbio(raw)
        total = next((c for c in reversed(got["columns"]) if c.startswith("Totaliza")), None)
        out = {d: r[total] for d, r in got["rows"].items() if total in r and d >= since.isoformat()}
        if not out:
            raise SourceError(B3, "arquivo do CBIO sem totais / CBIO file without totals")
        return out
    return cached(f"nrg:cbio:{kind}:{since.isoformat()}", 6 * H, fetch)


# ------------------------------------------------------------------ ICE public pages: coal API2 and RIN futures

# (id, productId, hubId, name pt, name en, unit)
ICE_SERIES = {
    "API2": (517, 681, "Carvão API2 Roterdã (futuro)", "API2 Rotterdam coal (future)", "US$/t"),
    "RIN_D4": (21781, 24559, "RIN D4, diesel de biomassa (futuro)", "D4 RIN, biomass-based diesel (future)", "US$/RIN"),
    "RIN_D5": (30514, 30464, "RIN D5, biocombustível avançado (futuro)", "D5 RIN, advanced biofuel (future)", "US$/RIN"),
    "RIN_D6": (20499, 23576, "RIN D6, etanol de milho (futuro)", "D6 RIN, corn ethanol (future)", "US$/RIN"),
}


def ice_series(sid: str) -> tuple[dict, str, bool]:
    """{contract: "YYYY-MM", last, date, history: {day: settlement}} of the nearest listed contract of an ICE series."""
    product, hub = ICE_SERIES[sid][:2]
    if fixture_mode():
        level = 110 if sid == "API2" else 1.4
        h = _walk(f"ice:{sid}", date.today() - timedelta(days=500), 1, level, 0.015)
        month = date.today().replace(day=28) + timedelta(days=10)
        return _fx({"contract": month.strftime("%Y-%m"), "history": h, "date": max(h), "last": h[max(h)]})

    def fetch():
        rows = icefut._get("contract-data", {"productId": product, "hubId": hub}) or []
        # the raw list, not parse_strip: a thin contract has no last trade but still has daily settlements
        first = next((r for r in rows if re.fullmatch(r"[A-Z][a-z]{2}\d{2}", r.get("marketStrip") or "")), None)
        if not first:
            raise SourceError(icefut.SOURCE, f"{sid}: sem contrato listado / no listed contract")
        bars = dict(icefut.history(first["marketId"]))
        if not bars:
            raise SourceError(icefut.SOURCE, f"{sid}: sem histórico / no history")
        m = re.fullmatch(r"([A-Z][a-z]{2})(\d{2})", first["marketStrip"])
        month = f"20{m.group(2)}-{icefut._MONTHS[m.group(1)]:02d}"
        day = max(bars)
        return {"contract": month, "history": bars, "date": day, "last": bars[day]}
    return cached(f"nrg:iceseries:{sid}", 6 * H, fetch)


# ------------------------------------------------------------------ DOE: US LNG cargoes

DOE = "DOE / FECM"
LNG_YEAR_PAGE = "https://www.energy.gov/hgeo/articles/natural-gas-imports-and-exports-monthly-{year}"
LNG_COLS = ("date", "company", "docket", "term", "activity", "gas_type", "supplier", "mode", "tanker", "terminal", "country", "mmcf")


def lng_link(page: str) -> str | None:
    """The workbook of export details on a year page (the longest span: "Details (Jan 2016 - …)")."""
    links = [unescape(u) for u in re.findall(r'href="([^"]+\.xlsx)"', page)]
    wanted = [u for u in links if "LNG" in u and "Export" in u and "Detail" in u]
    wanted.sort(key=lambda u: "2016" in u)
    if not wanted:
        return None
    return wanted[-1] if wanted[-1].startswith("http") else f"https://www.energy.gov{wanted[-1]}"


def parse_lng(data: bytes) -> list[list]:
    """Cargo rows [date, company, docket, term, activity, gas type, supplier, mode, tanker, terminal, country, MMcf]."""
    try:
        cells = wbpink.sheet(data, "By Vessel and ISO Container", source=DOE)
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as e:
        raise SourceError(DOE, f"planilha de GNL ilegível ({type(e).__name__}) / unreadable LNG workbook ({type(e).__name__})") from None
    head = {c: str(v).strip().lower() for (r, c), v in cells.items() if r == 0}
    want = ("arrival", "compan", "docket number", "docket term", "activity", "gas type", "supplier", "mode", "tanker", "point of", "country", "volume")
    col = [next((c for c, h in head.items() if w in h), None) for w in want]
    if any(col[i] is None for i in (0, 9, 10, 11)):
        raise SourceError(DOE, "formato da planilha de GNL mudou / LNG workbook format changed")
    out = []
    for r in range(1, max(r for r, _ in cells) + 1):
        day = _serial(cells.get((r, col[0])))
        vol = cells.get((r, col[11]))
        if not day or not isinstance(vol, float):
            continue
        row = [day] + [str(cells.get((r, c)) or "").strip() if c is not None else "" for c in col[1:11]] + [round(vol, 2)]
        out.append(row)
    if not out:
        raise SourceError(DOE, "planilha de GNL sem cargas / LNG workbook without cargoes")
    out.sort(key=lambda x: x[0])
    return out


def lng_cargoes(since_year: int) -> tuple[dict, str, bool]:
    """{"url": workbook, "rows": cargo rows from January of since_year}."""
    if fixture_mode():
        rows = []
        day = date.today() - timedelta(days=100)
        for i in range(120):
            d = day - timedelta(days=200) + timedelta(days=i * 3)
            if d > date.today() - timedelta(days=60):
                break
            rows.append([d.isoformat(), "Cheniere (FIXTURE)", "14-00-LNG", "Long-Term", "Exports", "LNG", "", "Vessel", f"TANKER {i % 7}",
                         ["Sabine Pass, Louisiana", "Corpus Christi, Texas", "Calcasieu Pass, Louisiana"][i % 3],
                         ["Netherlands", "Japan", "Brazil", "China", "France"][i % 5], 3300.0 + i])
        return _fx({"url": None, "rows": rows})

    def fetch():
        link = None
        for year in (date.today().year, date.today().year - 1):
            try:
                link = lng_link(get_bytes(LNG_YEAR_PAGE.format(year=year), DOE, timeout=40).decode("utf-8", "replace"))
            except SourceError:
                continue
            if link:
                break
        if not link:
            raise SourceError(DOE, "link da planilha de GNL não encontrado / LNG workbook link not found")
        path, _ = cached_file(link, DOE, "lng-export-details.xlsx", 24 * H)
        rows = [r for r in parse_lng(path.read_bytes()) if r[0] >= f"{since_year}-01-01"]
        return {"url": link, "rows": rows}
    return cached(f"nrg:lng:{since_year}", 24 * H, fetch)


# ------------------------------------------------------------------ Dallas Fed Energy Survey: expected prices

DALLAS = "Dallas Fed Energy Survey"
DES_INDEX = "https://www.dallasfed.org/research/surveys/des"


def page_text(page: str) -> str:
    page = re.sub(r"<(script|style)\b.*?</\1>", " ", page, flags=re.S)
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", page)))


def parse_des(text: str) -> dict | None:
    """{wti: {year_end, two_years, five_years}, henry_hub: {…}, year, range: [lo, hi]} from a survey's text."""
    money = r"\$\s?(\d+(?:\.\d+)?)"
    wti = re.search(rf"expect a West Texas Intermediate \(WTI\) oil price of {money} per barrel at year-end (\d{{4}})", text)
    hh = re.search(rf"Henry Hub natural gas price of {money} per [^.]*?\(MMBtu\) at year-end", text)
    if not wti:
        return None
    out = {"year": int(wti.group(2)), "wti": {"year_end": float(wti.group(1))}, "henry_hub": {}}
    rng = re.search(rf"responses ranged from {money} to {money} per barrel", text)
    if rng:
        out["range"] = [float(rng.group(1)), float(rng.group(2))]
    later = re.search(rf"WTI oil price of {money} per barrel two years from now and {money} per barrel five years", text)
    if later:
        out["wti"].update(two_years=float(later.group(1)), five_years=float(later.group(2)))
    if hh:
        out["henry_hub"]["year_end"] = float(hh.group(1))
    later = re.search(rf"Henry Hub gas price of {money} per MMBtu two years from now and {money} per MMBtu five", text)
    if later:
        out["henry_hub"].update(two_years=float(later.group(1)), five_years=float(later.group(2)))
    return out


def dallas_survey() -> tuple[dict, str, bool]:
    """The latest survey that states price expectations, with its URL."""
    if fixture_mode():
        y = date.today().year
        return _fx({"year": y, "edition": f"{y}-Q3", "url": None, "range": [65.0, 110.0],
                    "wti": {"year_end": 85.0, "two_years": 80.0, "five_years": 82.0},
                    "henry_hub": {"year_end": 3.3, "two_years": 3.8, "five_years": 4.2}})

    def fetch():
        index = get_bytes(DES_INDEX, DALLAS, timeout=30).decode("utf-8", "replace")
        editions = sorted(set(re.findall(r'href="(?:https://www\.dallasfed\.org)?/research/surveys/des/(20\d\d)/(\d\d0\d)"', index)), reverse=True)
        for year, ed in editions[:3]:
            url = f"{DES_INDEX}/{year}/{ed}"
            got = parse_des(page_text(get_bytes(url, DALLAS, timeout=30).decode("utf-8", "replace")))
            if got:
                return {**got, "edition": f"{year}-Q{int(ed[2:])}", "url": url}
        raise SourceError(DALLAS, "pesquisa sem expectativas de preço / survey without price expectations")
    return cached("nrg:dallasfed", 24 * H, fetch)


# ------------------------------------------------------------------ ECB Survey of Professional Forecasters: oil

ECB = "ECB SPF"
SPF_URL = "https://www.ecb.europa.eu/stats/prices/indic/forecast/shared/files/SPF_individual_forecasts.zip"
SPF_PAGE = "https://www.ecb.europa.eu/stats/ecb_surveys/survey_of_professional_forecasters/html/index.en.html"


def parse_spf_oil(text: str) -> list[dict]:
    """[{period, n, mean, median, low, high}] of the oil price the forecasters assume (US$ per barrel, Brent), from the
    ASSUMPTIONS block of one round's file."""
    by: dict = {}
    inside = False
    cols = None
    for row in csv.reader(io.StringIO(text)):
        first = (row[0] if row else "").strip()
        if first == "ASSUMPTIONS":
            inside, cols = True, None
        elif not inside:
            continue
        elif first == "TARGET_PERIOD":
            cols = [c.strip() for c in row]
        elif not first:
            break
        elif cols and "OIL" in cols:
            i = cols.index("OIL")
            v = _f(row[i]) if len(row) > i and row[i].strip() else None
            if v is not None and v > 0:
                by.setdefault(first, []).append(v)
    out = []
    for period, values in by.items():
        values.sort()
        n = len(values)
        median = values[n // 2] if n % 2 else (values[n // 2 - 1] + values[n // 2]) / 2
        out.append({"period": period, "n": n, "mean": round(sum(values) / n, 2), "median": round(median, 2), "low": values[0], "high": values[-1]})
    return sorted(out, key=lambda x: x["period"])


def spf_oil() -> tuple[dict, str, bool]:
    """{"round": "2026Q3", "rows": [...]} of the latest survey round."""
    if fixture_mode():
        y = date.today().year
        rows = [{"period": p, "n": 45, "mean": v, "median": v - 0.5, "low": v - 15, "high": v + 20}
                for p, v in ((f"{y}Q4", 88.0), (f"{y + 1}", 82.0), (f"{y + 2}", 79.0))]
        return _fx({"round": f"{y}Q3", "rows": rows})

    def fetch():
        path, _ = cached_file(SPF_URL, ECB, "spf-individual.zip", 24 * H)
        try:
            with zipfile.ZipFile(path) as z:
                names = sorted(n for n in z.namelist() if re.fullmatch(r"\d{4}Q\d\.csv", n))
                text = z.read(names[-1]).decode("latin-1")
        except (zipfile.BadZipFile, IndexError, KeyError) as e:
            raise SourceError(ECB, f"arquivo da pesquisa ilegível ({type(e).__name__}) / unreadable survey file ({type(e).__name__})") from None
        rows = parse_spf_oil(text)
        if not rows:
            raise SourceError(ECB, "pesquisa sem hipótese de petróleo / survey without an oil assumption")
        return {"round": names[-1][:-4], "rows": rows}
    return cached("nrg:spf:oil", 24 * H, fetch)


# ------------------------------------------------------------------ weekly releases (TradingView calendar)

# calendar title -> (id, agency group, name pt, name en, unit)
WEEKLY = {
    "API Crude Oil Stock Change": ("api_crude", "api", "Petróleo, variação de estoques", "Crude oil stock change", "mi bbl"),
    "API Cushing Number": ("api_cushing", "api", "Cushing, variação de estoques", "Cushing stock change", "mi bbl"),
    "API Gasoline Stocks": ("api_gasoline", "api", "Gasolina, variação de estoques", "Gasoline stock change", "mi bbl"),
    "API Distillate Stocks": ("api_distillate", "api", "Destilados, variação de estoques", "Distillate stock change", "mi bbl"),
    "API Heating Oil": ("api_heating", "api", "Óleo de aquecimento, variação", "Heating oil change", "mi bbl"),
    "API Crude Imports": ("api_imports", "api", "Importação de petróleo, variação", "Crude imports change", "mi b/d"),
    "API Product Imports": ("api_prodimports", "api", "Importação de derivados, variação", "Product imports change", "mi b/d"),
    "API Crude Runs": ("api_runs", "api", "Refino (crude runs), variação", "Crude runs change", "mi b/d"),
    "EIA Crude Oil Stocks Change": ("eia_crude", "eia", "Petróleo, variação de estoques", "Crude oil stock change", "mi bbl"),
    "EIA Cushing Crude Oil Stocks Change": ("eia_cushing", "eia", "Cushing, variação de estoques", "Cushing stock change", "mi bbl"),
    "EIA Gasoline Stocks Change": ("eia_gasoline", "eia", "Gasolina, variação de estoques", "Gasoline stock change", "mi bbl"),
    "EIA Distillate Stocks Change": ("eia_distillate", "eia", "Destilados, variação de estoques", "Distillate stock change", "mi bbl"),
    "EIA Refinery Utilization Change": ("eia_utilisation", "eia", "Utilização das refinarias, variação", "Refinery utilisation change", "p.p."),
    "EIA Natural Gas Stocks Change": ("eia_gas", "eia", "Gás natural em estoque, variação", "Natural gas storage change", "bcf"),
    "Baker Hughes Oil Rig Count": ("rigs_oil", "rigs", "Sondas de petróleo (EUA)", "US oil rigs", "sondas"),
    "Baker Hughes Gas Rig Count": ("rigs_gas", "rigs", "Sondas de gás (EUA)", "US gas rigs", "sondas"),
}
WEEKLY_KEY = "nrg:weekly"
CHUNK = 45  # days per calendar request: the endpoint cuts an answer at about 2 000 events


def weekly_rows(events: list[dict]) -> dict:
    """{id: {day: [actual, consensus, previous]}} of the WEEKLY events."""
    out: dict = {}
    for e in events:
        meta = WEEKLY.get(e["title"])
        if not meta:
            continue
        vals = [e[k]["value"] if e.get(k) else None for k in ("actual", "forecast", "previous")]
        if any(v is not None for v in vals):
            out.setdefault(meta[0], {})[e["date"]] = vals
    return out


def _fixture_weekly() -> dict:
    monday = date.today() - timedelta(days=date.today().weekday())
    out: dict = {}
    for i, (_title, meta) in enumerate(WEEKLY.items()):
        base = 450 if meta[0] == "rigs_oil" else 125 if meta[0] == "rigs_gas" else 0
        for w in range(30, -2, -1):
            d = (monday - timedelta(days=7 * w) + timedelta(days=2)).isoformat()
            actual = None if w < 0 else base + ((w * 7 + i) % 9) - 4
            out.setdefault(meta[0], {})[d] = [actual, None if base else 1.0, None if w < 0 else base + ((w * 5 + i) % 7) - 3]
    return out


def weekly_releases(weeks_back: int = 26) -> tuple[dict, str, bool]:
    """{id: {day: [actual, consensus, previous]}} of the last `weeks_back` weeks and the next two. Older weeks read
    before stay in kv (nrg:weekly), so only the recent chunk is read again."""
    if fixture_mode():
        return _fx(_fixture_weekly())
    today = date.today()

    def chunk(start: date, end: date, ttl: float):
        def fetch():
            return weekly_rows(tvcal.events(start, end, ["US"]))
        return cached(f"nrg:weekly:{start.isoformat()}:{(end - start).days}", ttl, fetch)

    recent, ingested, stale = chunk(today - timedelta(days=31), today + timedelta(days=13), 2 * H)
    try:
        kept = json.loads(store.kv_get(WEEKLY_KEY) or "{}")
    except ValueError:
        kept = {}
    have = min((min(v) for v in kept.values() if v), default=today.isoformat())
    wanted = today - timedelta(weeks=weeks_back)
    older: dict = {}
    if date.fromisoformat(have) > wanted + timedelta(days=10):  # first use: read the older weeks once
        end = today - timedelta(days=32)
        while end > wanted:
            start = max(wanted, end - timedelta(days=CHUNK - 1))
            try:
                got = chunk(start, end, 30 * 24 * H)[0]
            except SourceError:
                break
            for k, v in got.items():
                older.setdefault(k, {}).update(v)
            end = start - timedelta(days=1)
    merged: dict = {}
    for part in (kept, older, recent):
        for k, v in part.items():
            merged.setdefault(k, {}).update(v)
    limit = (today - timedelta(weeks=104)).isoformat()
    merged = {k: {d: x for d, x in sorted(v.items()) if d >= limit} for k, v in merged.items()}
    if merged != kept:
        store.kv_set(WEEKLY_KEY, json.dumps(merged))
    return merged, ingested, stale


# ------------------------------------------------------------------ STEO balance tables (world oil, US gas)

# code -> (STEO table, name pt, name en, unit)
BALANCE = {
    "papr_world": ("3atab", "Oferta mundial de líquidos", "World liquids supply", "mi b/d"),
    "patc_world": ("3atab", "Consumo mundial de líquidos", "World liquids consumption", "mi b/d"),
    "t3_stchange_world": ("3atab", "Retirada líquida de estoques (mundo)", "Net world inventory withdrawals", "mi b/d"),
    "papr_opec": ("3atab", "Oferta da OPEP", "OPEC supply", "mi b/d"),
    "papr_nonopec": ("3atab", "Oferta fora da OPEP", "Non-OPEC supply", "mi b/d"),
    "patc_oecd": ("3atab", "Consumo OCDE", "OECD consumption", "mi b/d"),
    "patc_non_oecd": ("3atab", "Consumo fora da OCDE", "Non-OECD consumption", "mi b/d"),
    "patc_us": ("3atab", "Consumo EUA", "US consumption", "mi b/d"),
    "patc_ch": ("3atab", "Consumo China", "China consumption", "mi b/d"),
    "pasc_oecd_t3": ("3atab", "Estoques comerciais OCDE", "OECD commercial inventories", "mi bbl"),
    "papr_us": ("3btab", "Oferta EUA", "US supply", "mi b/d"),
    "papr_br": ("3btab", "Oferta Brasil", "Brazil supply", "mi b/d"),
    "papr_ca": ("3btab", "Oferta Canadá", "Canada supply", "mi b/d"),
    "papr_gy": ("3btab", "Oferta Guiana", "Guyana supply", "mi b/d"),
    "papr_rs": ("3btab", "Oferta Rússia", "Russia supply", "mi b/d"),
    "papr_ch": ("3btab", "Oferta China", "China supply", "mi b/d"),
    "ngprpus": ("5atab", "Produção de gás seco", "Dry gas production", "bcf/d"),
    "ngtcpus": ("5atab", "Consumo total de gás", "Total gas consumption", "bcf/d"),
    "ngepcon": ("5atab", "Queima em usinas (power burn)", "Power burn (electric power)", "bcf/d"),
    "ngrcpus": ("5atab", "Residencial", "Residential", "bcf/d"),
    "ngccpus": ("5atab", "Comercial", "Commercial", "bcf/d"),
    "nginx": ("5atab", "Industrial", "Industrial", "bcf/d"),
    "nglppus": ("5atab", "Consumo na produção e plantas", "Lease and plant fuel", "bcf/d"),
    "ngacpus": ("5atab", "Dutos e distribuição", "Pipeline and distribution", "bcf/d"),
    "ngexpus_lng": ("5atab", "Exportação de GNL (bruta)", "LNG gross exports", "bcf/d"),
    "ngexpus_pipe": ("5atab", "Exportação por duto", "Pipeline gross exports", "bcf/d"),
}


def parse_balance(data: bytes) -> dict:
    """{issue, forecast_from, series: {code: {YYYY-MM: value}}} of the BALANCE rows of the STEO workbook."""
    wb = eia_outlook.workbook(data, {"Dates", *(v[0] for v in BALANCE.values())})
    issue = last = None
    for r in wb.get("Dates", {}).values():
        label = str(r.get(0) or "")
        if label.startswith("Forecast Month"):
            issue = str(r.get(3) or "") or None
        if label.startswith("Last Historical Month") and isinstance(r.get(3), float):
            last = int(r[3])
    series: dict = {}
    for table in {v[0] for v in BALANCE.values()}:
        rows = wb.get(table) or {}
        years, months = rows.get(3, {}), rows.get(4, {})
        cols, y = {}, None
        for c in range(2, max(months, default=1) + 1):
            if isinstance(years.get(c), float):
                y = int(years[c])
            m = eia_outlook.MONTHS.get(str(months.get(c) or "").strip()[:3])
            if y and m:
                cols[c] = f"{y}-{m:02d}"
        for r in rows.values():
            code = str(r.get(0) or "").strip().lower()
            if code in BALANCE and BALANCE[code][0] == table and code not in series and cols:
                series[code] = {k: r[c] for c, k in cols.items() if isinstance(r.get(c), float)}
    if "papr_world" not in series and "ngtcpus" not in series:
        raise SourceError(EIA, "formato das tabelas do STEO mudou / STEO tables format changed")
    nxt = None
    if last:
        y, mth = divmod(last, 100)
        nxt = f"{y + mth // 12}-{mth % 12 + 1:02d}"
    return {"issue": issue, "forecast_from": nxt, "series": series}


def steo_balance() -> tuple[dict, str, bool]:
    if fixture_mode():
        start = date(date.today().year - 3, 1, 15)
        end = date(date.today().year + 1, 12, 15)
        level = {"papr_world": 104.0, "patc_world": 103.5, "t3_stchange_world": 0.4, "pasc_oecd_t3": 2800.0, "ngtcpus": 90.0,
                 "ngepcon": 36.0, "ngprpus": 107.0, "ngexpus_lng": 15.0}
        return _fx({"issue": "Fixture", "forecast_from": date.today().isoformat()[:7],
                    "series": {c: {d[:7]: v for d, v in _walk("bal:" + c, start, 30, level.get(c, 10.0), 0.01, end).items()} for c in BALANCE}})

    def fetch():
        path, _ = cached_file(eia_outlook.STEO_URL, EIA, "steo_m.xlsx", 24 * H)
        return parse_balance(path.read_bytes())
    return cached("nrg:steo:balance", 24 * H, fetch)


def test() -> str:
    data, _, _ = eia_today()
    return f"EIA preços diários {data.get('close')}: {len(data['regions'])} regiões, {len(data['spot'])} preços"
