"""PVMO: solar PV spot and module prices from public sources.

Sources (keyless, formats checked on 2026-12-12):
  EIA "Monthly Solar Photovoltaic Module Shipments" table 3: average value (US$ per peak watt) of the modules shipped by
      US manufacturers and importers; annual from 2006 and monthly. EIA suspended the report: the data end in 2024-09.
  Comex Stat: Brazil's imports of NCM 85414300 (cells assembled in modules), FOB US$ and kg by month.
  UN Comtrade (preview API): China's exports of HS 854143 to the world by year, US$ and kg.
  Our World in Data "solar-pv-prices": long history of the module cost per watt (IRENA / Nemet), yearly.
  InfoLink Consulting's public weekly spot page (sources/pvspot.py): polysilicon, wafer, cell and module quotes, with
      the history this app has collected itself.
The customs and shipment unit values are not quotes: they are the average customs or shipment value of whatever mix crossed the border. US$/Wp
from US$/kg is computed with WATTS_PER_KG (about what a current 550-620 Wp module gives per kilogram) and marked so.
Daily indices, InfoLink's padlocked regional rows and premium history, and PVInsights, OPIS and BNEF quotes are paid
and not shown.
ROUTES_GET: /api/pvmo."""

from datetime import date, timedelta

from .kvcache import cached
from .net import SourceError, cached_file, get_json, post_json
from .sources import eia_outlook, pvspot
from .sources import energyfeeds as feeds

EIA = "EIA"
EIA_URL = "https://www.eia.gov/renewable/monthly/solar_photo/xls/pv_table3.xlsx"
EIA_PAGE = "https://www.eia.gov/renewable/monthly/solar_photo/"
COMEX = "Comex Stat"
COMEX_URL = "https://api-comexstat.mdic.gov.br/general"
COMEX_PAGE = "https://comexstat.mdic.gov.br/"
NCM = "85414300"
COMTRADE = "UN Comtrade"
COMTRADE_URL = "https://comtradeapi.un.org/public/v1/preview/C/A/HS"
COMTRADE_PAGE = "https://comtradeplus.un.org/"
WATTS_PER_KG = 20.0
MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
DAY = 86400


def parse_eia(wb: dict) -> dict:
    """{annual: [[year, US$/Wp, shipments MWp]], monthly: [[YYYY-MM, US$/Wp, MWp]], derived: [year]} of table 3: an
    annual row has the year and three numbers; a row with only a year opens its monthly block, whose rows start with a
    month name. The table stops giving annual rows after 2021, so a year with twelve months and no annual row is summed
    from them (value / peak kW) and listed in ``derived``."""
    rows = next(iter(wb.values()), {})
    annual, monthly, year = [], [], None
    blocks: dict = {}
    for r in sorted(rows):
        cells = [rows[r][c] for c in sorted(rows[r])]
        if not cells:
            continue
        head, rest = cells[0], cells[1:]
        if isinstance(head, float) and 2000 <= head <= 2100:
            year = int(head)
            if len(rest) >= 3 and all(isinstance(x, float) for x in rest[:3]):
                annual.append([str(year), round(rest[2], 4), round(rest[0] / 1000, 1)])
            continue
        name = str(head).strip().lower()
        if year and name in MONTHS and len(rest) >= 3 and all(isinstance(x, float) for x in rest[:3]):
            monthly.append([f"{year}-{MONTHS.index(name) + 1:02d}", round(rest[2], 4), round(rest[0] / 1000, 1)])
            blocks.setdefault(str(year), []).append((rest[0], rest[1]))
    given = {a[0] for a in annual}
    derived = sorted(y for y, m in blocks.items() if y not in given and len(m) == 12 and sum(kw for kw, _ in m) > 0)
    for y in derived:
        kw, value = sum(m[0] for m in blocks[y]), sum(m[1] for m in blocks[y])
        annual.append([y, round(value / kw, 4), round(kw / 1000, 1)])
    annual.sort()
    if not annual and not monthly:
        raise SourceError(EIA, "tabela de módulos mudou de formato / module table format changed")
    return {"annual": annual, "monthly": sorted(monthly), "derived": derived}


def parse_comex(resp) -> list:
    """[[YYYY-MM, US$/kg, FOB US$ million, thousand tonnes]] of the module imports."""
    rows = ((resp or {}).get("data") or {}).get("list") if isinstance(resp, dict) else None
    if rows is None:
        raise SourceError(COMEX, "formato da resposta mudou / response format changed")
    acc: dict = {}
    for r in rows:
        try:
            key = f"{int(r['year']):04d}-{int(r.get('monthNumber', r.get('month'))):02d}"
            fob, kg = float(r["metricFOB"]), float(r["metricKG"])
        except (KeyError, TypeError, ValueError):
            raise SourceError(COMEX, "linha sem valor / row without value") from None
        cell = acc.setdefault(key, [0.0, 0.0])
        cell[0] += fob
        cell[1] += kg
    return [[k, round(v / kg, 4), round(v / 1e6, 2), round(kg / 1e6, 2)] for k, (v, kg) in sorted(acc.items()) if kg > 0]


def parse_comtrade(payload, year: int) -> list | None:
    for r in (payload or {}).get("data") or []:
        value, kg = r.get("primaryValue"), r.get("netWgt")
        if r.get("partnerCode") == 0 and r.get("motCode") in (0, None) and r.get("customsCode") in ("C00", None) \
                and r.get("partner2Code") in (0, None) and value and kg:
            return [str(year), round(value / kg, 4), round(value / 1e9, 2), round(kg / 1e6, 1)]
    return None


def _fixture() -> dict:
    today = date.today()
    months = [f"{d.year}-{d.month:02d}" for d in (today.replace(day=1) - timedelta(days=30 * n) for n in range(24, 0, -1))]
    return {"eia": {"annual": [["2022", 0.32, 27000.0], ["2023", 0.33, 33000.0]], "monthly": [["2024-08", 0.30, 2500.0], ["2024-09", 0.29, 3700.0]]},
            "br": [[k, round(2.0 - i * 0.02, 3), 90.0, 45.0] for i, k in enumerate(months)],
            "cn": [["2023", 4.1, 35.0, 8500.0], ["2024", 2.6, 26.0, 10000.0]],
            "world": [[y, v] for y, v in (("2010", 2.0), ("2015", 0.7), ("2020", 0.27), ("2023", 0.19))]}


def eia_data() -> tuple[dict, str, bool]:
    def fetch():
        path, _ = cached_file(EIA_URL, EIA, "pv_table3.xlsx", 30 * DAY)
        try:
            return parse_eia(eia_outlook.workbook(path.read_bytes()))
        except SourceError:
            raise
        except Exception as e:  # noqa: BLE001 — a damaged workbook is a source problem
            raise SourceError(EIA, f"planilha ilegível ({type(e).__name__}) / unreadable workbook") from None
    return cached("nrg:pv:eia", 30 * DAY, fetch)


def brazil_imports() -> tuple[list, str, bool]:
    today = date.today()
    end = today.replace(day=1) - timedelta(days=1)

    def fetch():
        body = {"flow": "import", "monthDetail": True, "period": {"from": f"{today.year - 5}-01", "to": f"{end.year}-{end.month:02d}"},
                "filters": [{"filter": "ncm", "values": [NCM]}], "details": [], "metrics": ["metricFOB", "metricKG"]}
        return parse_comex(post_json(COMEX_URL, body, COMEX, idempotent=True))
    return cached(f"nrg:pv:comex:{end.year}{end.month:02d}", DAY, fetch)


def china_exports(errors: list) -> tuple[list, str | None, bool]:
    """One yearly call per year (the preview API answers one period at a time comfortably); a year without data yet is
    simply absent."""
    rows, stamps, stale = [], [], False
    for year in range(date.today().year - 5, date.today().year):
        def fetch(year=year):
            url = f"{COMTRADE_URL}?period={year}&reporterCode=156&cmdCode=854143&flowCode=X&partnerCode=0"
            return parse_comtrade(get_json(url, COMTRADE, timeout=40), year) or []
        got = feeds.attempt(errors, cached, f"nrg:pv:comtrade:{year}", 30 * DAY, fetch)
        if not got:
            continue
        data, ingested, old = got
        if data:
            rows.append(data)
            stamps.append(ingested)
            stale = stale or old
    return rows, min(stamps, default=None), stale


def world_history(errors: list) -> list:
    got = feeds.attempt(errors, feeds.owid_chart, "solar-pv-prices")
    if not got:
        return []
    rows = got["rows"].get("OWID_WRL") or {}
    return [[str(y), round(v[0], 4)] for y, v in sorted(rows.items(), key=lambda x: int(x[0])) if v and v[0] is not None]


def _stat(points: list) -> dict:
    """Last value and change over one year of a monthly or yearly [[key, value, …]] series."""
    if not points:
        return {"last": None, "date": None, "y_pct": None}
    last_key, last = points[-1][0], points[-1][1]
    year = f"{int(last_key[:4]) - 1}{last_key[4:]}"
    prev = next((p[1] for p in points if p[0] == year), None)
    return {"last": last, "date": last_key, "y_pct": (last / prev - 1) * 100 if prev else None}


def build(eia: dict | None, br: list, cn: list, world: list) -> dict:
    series = []
    if eia:
        series.append({"id": "eia_m", "name_pt": "EUA: valor médio dos embarques (mensal)", "name_en": "US: average shipment value (monthly)",
                       "unit": "US$/Wp", "computed": False, "points": [p[:2] for p in eia["monthly"]], **_stat(eia["monthly"])})
        since = min(eia.get("derived") or [], default=None)
        series.append({"id": "eia_a", "name_pt": "EUA: valor médio dos embarques (anual)" + (f", somado dos meses desde {since}" if since else ""),
                       "name_en": "US: average shipment value (annual)" + (f", summed from months since {since}" if since else ""),
                       "unit": "US$/Wp", "computed": bool(since), "points": [p[:2] for p in eia["annual"]], **_stat(eia["annual"])})
    if br:
        series.append({"id": "br_kg", "name_pt": "Brasil: importação de módulos, FOB por kg", "name_en": "Brazil: module imports, FOB per kg",
                       "unit": "US$/kg", "computed": True, "points": [p[:2] for p in br], **_stat(br)})
        wp = [[p[0], round(p[1] / WATTS_PER_KG, 4)] for p in br]
        series.append({"id": "br_wp", "name_pt": "Brasil: importação, US$/Wp estimado", "name_en": "Brazil: imports, estimated US$/Wp",
                       "unit": "US$/Wp", "computed": True, "points": wp, **_stat(wp)})
    if cn:
        series.append({"id": "cn_kg", "name_pt": "China: exportação de módulos, FOB por kg", "name_en": "China: module exports, FOB per kg",
                       "unit": "US$/kg", "computed": True, "points": [p[:2] for p in cn], **_stat(cn)})
        wp = [[p[0], round(p[1] / WATTS_PER_KG, 4)] for p in cn]
        series.append({"id": "cn_wp", "name_pt": "China: exportação, US$/Wp estimado", "name_en": "China: exports, estimated US$/Wp",
                       "unit": "US$/Wp", "computed": True, "points": wp, **_stat(wp)})
    if world:
        series.append({"id": "world", "name_pt": "Mundo: custo do módulo (IRENA / Nemet)", "name_en": "World: module cost (IRENA / Nemet)",
                       "unit": "US$/Wp", "computed": False, "points": world, **_stat(world)})
    return {"series": series, "imports_br": [{"month": p[0], "usd_kg": p[1], "usd_m": p[2], "kt": p[3]} for p in br[-36:]],
            "exports_cn": [{"year": p[0], "usd_kg": p[1], "usd_bn": p[2], "kt": p[3]} for p in cn],
            "watts_per_kg": WATTS_PER_KG}


# The four headline quotes: (stage id, words the item must have, Portuguese, English).
HEADLINES = (("poly", ("Mono-grade polysilicon (USD)",), "Polissilício", "Polysilicon"),
             ("wafer", ("Wafer", "(USD)"), "Wafer tipo N", "N-type wafer"),
             ("cell", ("TOPCon Cell - China export", "(USD)"), "Célula TOPCon (exportação)", "TOPCon cell (export)"),
             ("module", ("Mono TOPCon Module (USD)",), "Módulo TOPCon", "TOPCon module"))


def spot_block(errors: list) -> dict | None:
    """This week's visible InfoLink quotes, their collected history and one headline per stage of the chain."""
    got = feeds.attempt(errors, pvspot.spot)
    if not got:
        return None
    snap, history, ingested, stale = got
    heads = []
    for key, words, pt, en in HEADLINES:
        row = next((r for r in snap["rows"] if all(w in r["item"] for w in words)), None)
        if row:
            heads.append({"id": key, "name_pt": pt, "name_en": en, **{k: row[k] for k in ("item", "unit", "currency", "avg", "chg_pct")}})
    return {"date": snap["date"], "rows": snap["rows"], "headlines": heads, "history": {r["item"]: history.get(r["item"], [])
            for r in snap["rows"]}, "source": "InfoLink Consulting", "url": pvspot.URL, "ingested_at": ingested, "stale": bool(stale)}


def h_pvmo(q):
    errors: list = []
    stamps, stale = [], False
    if feeds.fixture_mode():
        d = _fixture()
        eia, br, cn, world = d["eia"], d["br"], d["cn"], d["world"]
    else:
        eia, br = None, []
        for fn, name in ((eia_data, "eia"), (brazil_imports, "br")):
            got = feeds.attempt(errors, fn)
            if not got:
                continue
            if name == "eia":
                eia = got[0]
            else:
                br = got[0]
            stamps.append(got[1])
            stale = stale or got[2]
        cn, when, old = china_exports(errors)
        stale = stale or old
        world = world_history(errors)
    spot = spot_block(errors)
    if not (eia or br or cn or world or spot):
        raise SourceError("EIA · Comex Stat · UN Comtrade", "; ".join(errors) or "sem dados / no data")
    return {**build(eia, br, cn, world), "spot": spot, "eia_end": eia["monthly"][-1][0] if eia and eia["monthly"] else None, "errors": errors,
            **feeds.prov("InfoLink · EIA · Comex Stat · UN Comtrade · OWID", EIA_PAGE, min(stamps, default=None), stale),
            "links": [{"name": "InfoLink", "url": pvspot.URL}, {"name": EIA, "url": EIA_PAGE}, {"name": COMEX, "url": COMEX_PAGE}, {"name": COMTRADE, "url": COMTRADE_PAGE}]}


ROUTES_GET = [(r"^/api/pvmo$", h_pvmo)]
