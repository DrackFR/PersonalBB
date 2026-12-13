"""IFS AIR / IFS AUTO / IFS RETAIL: industry statistics from public sources.

air     US airline passengers, on-time share and cargo ton-miles (BTS), and the
        Brazilian domestic market (ANAC: RPK, ASK, load factor, passengers, share by airline).
auto    US light and heavy vehicle sales (BTS, BEA figures), Brazil production, sales and exports (ANFAVEA / Fenabrave
        through BCB SGS) and EU registrations by country and power source (ACEA press releases).
retail  US retail and food services sales by kind of business (Census MRTS, seasonally adjusted) and Brazil's retail
        volume index (IBGE PMC).

Every block says its source and date; a source that fails leaves its block with `error` and the others served. Changes
(y/y, versus the previous observation) are computed here from the published levels and marked `computed` by the UI;
for the PMC the y/y is IBGE's own. Missing observations are None, never zero. Fixtures mode: synthetic series, no
network. Routes: GET /api/indstats/air|auto|retail (public data only).
"""

import random
from datetime import date, timedelta

from . import config
from .net import SourceError, now_iso
from .sources import anac, census_retail, industry, sidra_pmc

PAGES = {"air": ("Aviação: estatísticas do setor", "Airlines: industry statistics"),
         "auto": ("Veículos: estatísticas do setor", "Autos: industry statistics"),
         "retail": ("Varejo: estatísticas do setor", "Retail: industry statistics")}
CENSUS_CODES = [  # NAICS as written in the MRTS file
    ("44X72", "Varejo e alimentação, total", "Retail and food services, total"),
    ("441", "Veículos e peças", "Motor vehicles and parts"), ("442,443", "Móveis e eletrônicos", "Furniture and electronics"),
    ("444", "Material de construção e jardim", "Building materials and garden"), ("445", "Alimentos e bebidas", "Food and beverage"),
    ("446", "Saúde e cuidados pessoais", "Health and personal care"), ("447", "Postos de combustível", "Gasoline stations"),
    ("448", "Vestuário", "Clothing"), ("451", "Esporte, hobby e livros", "Sporting goods, hobby and books"),
    ("452", "Lojas de departamento e atacarejo", "General merchandise"), ("453", "Lojas diversas", "Miscellaneous retailers"),
    ("454", "Comércio sem loja (online)", "Nonstore retailers (online)"), ("722", "Bares e restaurantes", "Food services and drinking places")]
SGS_AUTO = [(1378, "br_sales", "Vendas totais (ANFAVEA)", "Total sales (ANFAVEA)"),
            (1379, "br_domestic", "Vendas internas (ANFAVEA)", "Domestic sales (ANFAVEA)"),
            (1373, "br_production", "Produção (ANFAVEA)", "Production (ANFAVEA)"),
            (1380, "br_exports", "Exportações (ANFAVEA)", "Exports (ANFAVEA)"),
            (7384, "br_dealers", "Vendas das concessionárias (Fenabrave)", "Dealer sales (Fenabrave)")]
ACEA_MONTHS = 13
ACEA_TOTALS = ("EUROPEAN UNION", "EU + EFTA + UK", "EFTA")


def _ymd(s: str) -> str:
    return s if len(s) == 10 else f"{s[:7]}-01"


def summary(points: list, share: bool = False, daily: bool = False) -> dict:
    """{last: [date, value] | None, pop, yoy}: changes against the previous observation and the same period one year
    before (daily series: the same weekday 52 weeks before). Ratios as decimals; shares as differences."""
    clean = [(d, v) for d, v in points if v is not None]
    if not clean:
        return {"last": None, "pop": None, "yoy": None}
    by = dict(clean)
    day, value = clean[-1]
    if daily:
        before = (date.fromisoformat(day) - timedelta(weeks=52)).isoformat()
        year_ago = by.get(before)
    else:
        year_ago = next((v for d, v in reversed(clean[:-1]) if d[:7] == f"{int(day[:4]) - 1}{day[4:7]}"), None)
    prev = clean[-2][1] if len(clean) > 1 else None

    def change(base):
        if base is None or (not share and base == 0):
            return None
        return round(value - base, 6) if share else round(value / base - 1, 6)

    return {"last": [day, value], "pop": change(prev), "yoy": change(year_ago)}


def series(sid: str, pt: str, en: str, points: list, unit_pt: str = "", unit_en: str = "", share: bool = False,
           daily: bool = False, computed: bool = False, yoy: float | None = None) -> dict:
    pts = [[_ymd(d), v] for d, v in points]
    s = summary(pts, share, daily)
    if yoy is not None:
        s["yoy"] = yoy
    return {"id": sid, "pt": pt, "en": en, "unit_pt": unit_pt, "unit_en": unit_en or unit_pt, "share": share,
            "daily": daily, "computed": computed, "points": pts, **s}


def _block(bid: str, pt: str, en: str, source: str, url: str, build) -> dict:
    """Run one source's builder; a provider failure becomes the block's error."""
    out = {"id": bid, "pt": pt, "en": en, "source": source, "url": url, "series": [], "fetched_at": None,
           "stale": False, "error": None}
    try:
        out.update(build())
    except (SourceError, LookupError) as e:
        out["error"] = str(e)
    return out


def _since() -> int:
    return date.today().year - 6


# ------------------------------------------------------------------ air

def _bts_air():
    data, at, stale = industry.bts(_since())
    cargo_d, cargo_i = dict(data["cargo_domestic"]), dict(data["cargo_international"])
    cargo = [[d, round((cargo_d[d] + cargo_i[d]) / 1e6, 1)] for d in sorted(cargo_d) if d in cargo_i]
    millions = lambda key: [[d, round(v / 1e6, 2)] for d, v in data[key]]
    return {"fetched_at": at, "stale": stale, "series": [
        series("us_pax", "Passageiros, total", "Passengers, total", millions("pax_total"), "milhões", "million"),
        series("us_pax_dom", "Passageiros domésticos", "Domestic passengers", millions("pax_domestic"), "milhões", "million"),
        series("us_pax_int", "Passageiros internacionais", "International passengers", millions("pax_international"), "milhões", "million"),
        series("us_on_time", "Voos no horário", "On-time flights", data["on_time"], "%", share=True),
        series("us_cargo", "Carga aérea (dom. + int.)", "Air cargo (dom. + intl.)", cargo, "milhões de t-milha", "million ton-miles", computed=True)]}


def _anac():
    data, at, stale = anac.load()
    mkt = data["market_domestic"]
    col = lambda key: [[p["date"], p.get(key)] for p in mkt]
    load = [[d, None if v is None else round(v / 100, 4)] for d, v in col("load_factor")]
    shares = []
    for gid, info in anac.AIRLINES.items():
        pts = (data.get("groups", {}).get(gid) or {}).get("points") or []
        if pts and pts[-1].get("dom_rpk_share") is not None:
            name = info.get("name") or gid
            shares.append(series(f"share_{gid}", f"Participação doméstica: {name}", f"Domestic share: {name}",
                                 [[p["date"], None if p.get("dom_rpk_share") is None else round(p["dom_rpk_share"] / 100, 4)]
                                  for p in pts], "%", share=True, computed=True))
    return {"fetched_at": at, "stale": stale, "series": [
        series("br_rpk", "Demanda doméstica (RPK)", "Domestic demand (RPK)", col("rpk_m"), "milhões de pax-km", "million pax-km"),
        series("br_ask", "Oferta doméstica (ASK)", "Domestic capacity (ASK)", col("ask_m"), "milhões de assento-km", "million seat-km"),
        series("br_load", "Taxa de ocupação doméstica", "Domestic load factor", load, "%", share=True, computed=True),
        series("br_pax", "Passageiros pagos domésticos", "Domestic paying passengers", col("passengers_k"), "mil", "thousand"),
        *shares]}


def air() -> list[dict]:
    return [
        _block("us", "Estados Unidos (BTS)", "United States (BTS)", "BTS Monthly Transportation Statistics", industry.BTS_PAGE, _bts_air),
        _block("br", "Brasil (ANAC)", "Brazil (ANAC)", "ANAC Dados Estatísticos", "https://www.gov.br/anac/pt-br/assuntos/dados-e-estatisticas", _anac),
    ]


# ------------------------------------------------------------------ auto

def _bts_auto():
    data, at, stale = industry.bts(_since())
    autos, trucks = dict(data["autos"]), dict(data["light_trucks"])
    light = [[d, autos[d] + trucks[d]] for d in sorted(autos) if d in trucks]
    sa, st = dict(data["autos_saar"]), dict(data["light_trucks_saar"])
    saar = [[d, round((sa[d] + st[d]) / 1e6, 2)] for d in sorted(sa) if d in st]
    thousands = lambda pts: [[d, round(v / 1000, 1)] for d, v in pts]
    return {"fetched_at": at, "stale": stale, "series": [
        series("us_light", "Veículos leves (carros + comerciais leves)", "Light vehicles (cars + light trucks)", thousands(light), "mil unidades", "thousand units", computed=True),
        series("us_saar", "Leves, taxa anualizada dessaz.", "Light vehicles, seasonally adjusted annual rate", saar, "milhões/ano", "million/year", computed=True),
        series("us_autos", "Carros de passeio", "Cars", thousands(data["autos"]), "mil unidades", "thousand units"),
        series("us_trucks", "Comerciais leves", "Light trucks", thousands(data["light_trucks"]), "mil unidades", "thousand units"),
        series("us_heavy", "Caminhões pesados", "Heavy trucks", thousands(data["heavy_trucks"]), "mil unidades", "thousand units")]}


def _br_auto():
    got, ats, stale, errors = [], [], False, []
    for code, sid, pt, en in SGS_AUTO:
        try:
            pts, at, st = industry.sgs(code, _since())
        except SourceError as e:
            errors.append(str(e))
            continue
        ats.append(at)
        stale = stale or st
        got.append(series(sid, pt, en, [[d, round(v / 1000, 1)] for d, v in pts], "mil unidades", "thousand units"))
    if not got:
        raise SourceError("BCB", "; ".join(errors))
    return {"fetched_at": min(ats), "stale": stale, "series": got, "error": "; ".join(errors) or None}


def acea_tables(releases: dict) -> tuple[dict, list]:
    """releases {(year, month): parsed PDF} -> ({country: {"YYYY-MM-01": total, ...}, "bev:<country>": ...},
    latest month's rows). Each release also gives the same month of the year before."""
    hist: dict[str, dict] = {}
    for (y, m), parsed in sorted(releases.items()):
        for row in parsed.get("month", []):
            for key, pair in (("", row["total"]), ("bev:", row["bev"])):
                if pair:
                    by = hist.setdefault(key + row["name"], {})
                    by[f"{y}-{m:02d}-01"] = pair[0]
                    by.setdefault(f"{y - 1}-{m:02d}-01", pair[1])
    latest = releases[max(releases)].get("month", []) if releases else []
    return hist, latest


def _eu_auto():
    releases, ats, stale, errors = {}, [], False, []
    for y, m in industry.acea_months(date.today(), ACEA_MONTHS):
        try:
            data, at, st = industry.acea(y, m)
        except SourceError as e:
            errors.append(str(e))
            continue
        releases[(y, m)] = data
        ats.append(at)
        stale = stale or st
    if not releases:
        raise SourceError("ACEA", errors[0] if errors else "sem release / no release")
    return {"fetched_at": min(ats), "stale": stale, **eu_blocks(releases)}


def eu_blocks(releases: dict) -> dict:
    hist, latest = acea_tables(releases)
    pts = lambda key, scale=1000: [[d, round(v / scale, 1)] for d, v in sorted(hist.get(key, {}).items())]
    out = [series(f"eu_{i}", pt, en, pts(key), "mil unidades", "thousand units") for i, (key, pt, en) in enumerate((
        ("EUROPEAN UNION", "União Europeia", "European Union"), ("EU + EFTA + UK", "UE + EFTA + Reino Unido", "EU + EFTA + UK"),
        ("Germany", "Alemanha", "Germany"), ("France", "França", "France"), ("Italy", "Itália", "Italy"),
        ("Spain", "Espanha", "Spain"), ("United Kingdom", "Reino Unido", "United Kingdom"))) if hist.get(key)]
    bev, total = hist.get("bev:EUROPEAN UNION", {}), hist.get("EUROPEAN UNION", {})
    share = [[d, round(bev[d] / total[d], 4)] for d in sorted(bev) if total.get(d)]
    if share:
        out.append(series("eu_bev", "Participação dos elétricos a bateria (UE)", "Battery-electric share (EU)", share, "%", share=True, computed=True))
    rows = []
    for r in latest:
        cur, prior = r["total"]
        rows.append({"name": r["name"], "total": cur, "prior": prior, "yoy": round(cur / prior - 1, 6) if prior else None,
                     "bev": r["bev"][0] if r["bev"] else None,
                     "bev_share": round(r["bev"][0] / cur, 4) if r["bev"] and cur else None,
                     "phev": r["phev"][0] if r["phev"] else None, "is_total": r["name"] in ACEA_TOTALS})
    month = f"{max(releases)[0]}-{max(releases)[1]:02d}-01" if releases else None
    return {"series": out, "table": {"month": month, "rows": rows}}


def auto() -> list[dict]:
    return [
        _block("us", "Estados Unidos (BTS/BEA)", "United States (BTS/BEA)", "BTS Monthly Transportation Statistics (BEA)", industry.BTS_PAGE, _bts_auto),
        _block("br", "Brasil (ANFAVEA / Fenabrave)", "Brazil (ANFAVEA / Fenabrave)", "ANFAVEA e Fenabrave via BCB SGS", industry.SGS_PAGE, _br_auto),
        _block("eu", "Europa: emplacamentos (ACEA)", "Europe: registrations (ACEA)", "ACEA monthly press releases", industry.ACEA_PAGE, _eu_auto),
    ]


# ------------------------------------------------------------------ retail

def _census():
    data = census_retail.monthly([c for c, _, _ in CENSUS_CODES], adjusted=True, years=6)
    got = [series(f"us_{c.replace(',', '_')}", pt, en, [[d, round(v / 1000, 2)] for d, v in data.get(c) or []],
                  "US$ bilhões", "US$ billion") for c, pt, en in CENSUS_CODES if data.get(c)]
    if not got:
        raise SourceError("Census", "MRTS sem as atividades / MRTS without the kinds of business")
    return {"fetched_at": census_retail.levels()[1].get("fetched_at"), "series": got}


def _pmc():
    got, ats, stale, errors = [], [], False, []
    for code, (_table, pt, en) in sidra_pmc.CODES.items():
        try:
            s = sidra_pmc.series(code)
        except (SourceError, LookupError) as e:
            errors.append(str(e))
            continue
        stale = stale or s["stale"]
        ats.append(s["fetched_at"])
        points = s["points"][-72:]
        yoy = dict(s["yoy"]).get(points[-1][0]) if points else None
        row = series(f"br_{code}", pt, en, points, "índice", "index", yoy=yoy)
        if yoy is None:
            row["yoy"] = None
        got.append(row)
    if not got:
        raise SourceError("IBGE", "; ".join(errors[:2]))
    return {"fetched_at": min((a for a in ats if a), default=None), "stale": stale, "series": got, "error": "; ".join(errors[:2]) or None}


def retail() -> list[dict]:
    return [
        _block("us", "EUA: vendas do varejo (dessazonalizadas)", "US: retail sales (seasonally adjusted)", "Census MRTS", "https://www.census.gov/retail/", _census),
        _block("br", "Brasil: volume de vendas (PMC)", "Brazil: retail volume index (PMC)", "IBGE PMC (SIDRA)", sidra_pmc.PAGE, _pmc),
    ]


# ------------------------------------------------------------------ fixtures and routes

def _synthetic(page: str) -> list[dict]:
    rng = random.Random(f"indstats:{page}")
    months = [f"{2024 + i // 12}-{i % 12 + 1:02d}-01" for i in range(34)]

    def walk(sid, pt, en, base, share=False):
        v, pts = base, []
        for d in months:
            v *= 1 + rng.gauss(0.004, 0.02)
            pts.append([d, round(min(v, 0.99) if share else v, 4)])
        return series(sid, pt, en, pts, "%" if share else "", share=share)

    names = {"air": [("us_pax", "Passageiros, total", "Passengers, total", 75.0), ("br_rpk", "Demanda doméstica (RPK)", "Domestic demand (RPK)", 9000.0)],
             "auto": [("us_light", "Veículos leves", "Light vehicles", 1300.0), ("br_sales", "Vendas totais", "Total sales", 220.0)],
             "retail": [("us_44X72", "Varejo e alimentação, total", "Retail and food services, total", 700.0), ("br_TOTAL", "Varejo restrito", "Retail trade", 100.0)]}[page]
    blocks = [{"id": sid[:2], "pt": pt, "en": en, "source": "FIXTURE", "url": None, "fetched_at": None, "stale": False,
               "error": None, "series": [walk(sid, pt, en, base)]} for sid, pt, en, base in names]
    if page == "auto":
        rows = [{"name": "EUROPEAN UNION", "total": 900000, "prior": 880000, "yoy": 0.022727, "bev": 200000, "bev_share": 0.2222, "phev": 90000, "is_total": True},
                {"name": "Germany", "total": 250000, "prior": 240000, "yoy": 0.041667, "bev": 60000, "bev_share": 0.24, "phev": 28000, "is_total": False}]
        blocks.append({"id": "eu", "pt": "Europa", "en": "Europe", "source": "FIXTURE", "url": None, "fetched_at": None, "stale": False,
                       "error": None, "series": [walk("eu_0", "União Europeia", "European Union", 900.0)], "table": {"month": months[-1], "rows": rows}})
    return blocks


BUILDERS = {"air": air, "auto": auto, "retail": retail}


def h_page(q, page):
    """GET /api/indstats/<air|auto|retail> -> {page, pt, en, blocks, as_of, fixture}."""
    if page not in BUILDERS:
        raise LookupError(f"página desconhecida: {page} / unknown page: {page}")
    fixture = config.MODE == "fixtures"
    blocks = _synthetic(page) if fixture else BUILDERS[page]()
    pt, en = PAGES[page]
    return {"page": page, "pt": pt, "en": en, "blocks": blocks, "fixture": fixture, "as_of": now_iso()}


ROUTES_GET = [(r"^/api/indstats/(air|auto|retail)$", h_page)]
ROUTES_POST: list = []
