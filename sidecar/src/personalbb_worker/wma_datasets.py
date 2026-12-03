"""WMA datasets: the catalogue and one loader per dataset family. A loader returns a *panel* (see wma_engine) built
from public, keyless sources; raw pulls are cached in the kv namespace "wma" (wma:src:…).

Sources used here directly (the rest live in sources/*.py):
  IBGE SIDRA   https://apisidra.ibge.gov.br/values/t/<table>/…   IPCA/IPCA-15/INPC (7060/7062/7063 + 1419/1705/1100),
               GDP (1846 nominal, 5932 volume); metadata https://servicodados.ibge.gov.br/api/v3/agregados/<t>/metadados
  Eurostat     https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/<dataset>  HICP indices
               (prc_hicp_minr, ECOICOP 2 "coicop18"), item weights (prc_hicp_iw), official euro-area contributions
               (prc_hicp_ctr), GDP contributions (namq_10_gdp)
  FRED         sources/fred.public_many (keyless fredgraph.csv): US CPI (NSA), GDP contributions, payrolls
  BLS          relative importance of the 8 CPI major groups, December 2014–2025 (hardcoded below: bls.gov refuses
               generic user agents; values read from the published tables)
"""

from __future__ import annotations

import importlib
import importlib.util
import urllib.parse
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import admission
from . import wma_engine as E
from .kvcache import cached
from .net import SourceError, get_json, now_iso
from .sources import census_retail, fred, mospi, onsuk, statjp
from .sources.sdmx import jsonstat_series

SIDRA = "https://apisidra.ibge.gov.br/values"
SIDRA_META = "https://servicodados.ibge.gov.br/api/v3/agregados/{t}/metadados"
SIDRA_SOURCE = "IBGE SIDRA"
ESTAT = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data"
ESTAT_SOURCE = "Eurostat"
SRC_TTL = 12 * 3600       # recent source pulls
PAST_TTL = 30 * 86400     # closed years (SIDRA per-year pulls)
META_TTL = 7 * 86400
SIDRA_TIMEOUT = 120       # SIDRA answers a query it has not cached in up to ~80 s (seen 2026-12-03)
POOL = 4


def L(pt: str, en: str | None = None) -> list[str]:
    return [pt, en if en is not None else pt]


def node(i, parent, label, ticker=None, **kw) -> dict:
    return {"id": str(i), "parent": None if parent is None else str(parent), "label": label, "ticker": ticker, **kw}


def _pool_map(fn, items):
    """Parallel map that carries the request's cancel token into the pool threads."""
    items = list(items)
    if len(items) <= 1:
        return [fn(x) for x in items]
    with ThreadPoolExecutor(max_workers=POOL) as ex:
        return list(ex.map(admission.carry(fn), items))


def _de(src_pt: str) -> str:
    """'de' contracted with a leading article: 'o IBGE' → 'do IBGE', 'a BLS' → 'da BLS'."""
    for art, c in (("o ", "do "), ("a ", "da "), ("os ", "dos "), ("as ", "das ")):
        if src_pt.startswith(art):
            return c + src_pt[len(art):]
    return "de " + src_pt


def _meta(source: str, src_pt: str, src_en: str, ingested_at=None, stale=False, notes=None) -> dict:
    return {"source": source, "source_line": [f"Calculado pelo PersonalBB com dados {_de(src_pt)}",
                                              f"Computed by PersonalBB using data from {src_en}"],
            "ingested_at": ingested_at or now_iso(), "stale": bool(stale), "notes": notes or []}


def _oldest(*xs):
    xs = [x for x in xs if x]
    return min(xs) if xs else None


# ------------------------------------------------------------------ IBGE SIDRA

def _sval(v):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None  # "...", "-", "X": not available, never zero


def sidra_meta(table: int) -> dict:
    """{"cats": {class_id: [[code, name, level]]}, "first": YYYYMM|YYYYQQ, "last": …} of a SIDRA table (cached 7 d)."""
    def fetch():
        d = get_json(SIDRA_META.format(t=table), SIDRA_SOURCE, timeout=60)
        if not isinstance(d, dict) or not d.get("classificacoes"):
            raise SourceError(SIDRA_SOURCE, f"metadados da tabela {table} inválidos / invalid metadata for table {table}")
        per = d.get("periodicidade") or {}
        return {"cats": {str(c["id"]): [[str(x["id"]), x.get("nome") or "", x.get("nivel")] for x in c.get("categorias") or []]
                         for c in d["classificacoes"]}, "first": per.get("inicio"), "last": per.get("fim")}
    return cached(f"wma:src:sidra:meta:{table}", META_TTL, fetch)[0]


def parse_sidra(rows) -> list[list]:
    """SIDRA /values with /h/n/f/c → [[variable, period code, category code, value|None]]."""
    if not isinstance(rows, list):
        raise SourceError(SIDRA_SOURCE, "resposta inesperada / unexpected answer")
    out = []
    for r in rows:
        if not isinstance(r, dict) or "V" not in r:
            continue
        if not str(r.get("D2C") or "").isdigit():
            continue  # header row (when /h/n was not honoured)
        out.append([str(r.get("D2C")), str(r.get("D3C")), str(r.get("D4C")), _sval(r.get("V"))])
    return out


def sidra_values(table: int, variables: list[int], period: str, cls: str, codes: list[str], ttl: float) -> list[list]:
    codes_s = ",".join(codes)
    url = (f"{SIDRA}/t/{table}/n1/all/v/{','.join(map(str, variables))}/p/{period}/c{cls}/{codes_s}/h/n/f/c")
    key = f"wma:src:sidra:{table}:{period}:{zlib.crc32((codes_s + str(variables)).encode()):08x}"
    return cached(key, ttl, lambda: parse_sidra(get_json(url, SIDRA_SOURCE, timeout=SIDRA_TIMEOUT)))


def sidra_month(code: str) -> str:
    return f"{code[:4]}-{code[4:6]}-01"


def sidra_quarter(code: str) -> str:
    return f"{code[:4]}-{(int(code[4:6]) - 1) * 3 + 1:02d}-01"


# ------------------------------------------------------------------ IPCA family (Brazil)

IPCA_GROUPS_EN = {"7169": "All items", "7170": "Food and beverages", "7445": "Housing", "7486": "Household articles",
                  "7558": "Apparel", "7625": "Transportation", "7660": "Health and personal care",
                  "7712": "Personal expenses", "7766": "Education", "7786": "Communication"}
IPCA_CFG = {
    # tables: (table, …) oldest first; variables (monthly change, 12-month change, monthly weight)
    "BR.IPCA": {"tables": [1419, 7060], "v": (63, 2265, 66)},
    "BR.IPCA15": {"tables": [1705, 7062], "v": (355, 1120, 357)},
    "BR.INPC": {"tables": [1100, 7063], "v": (44, 2292, 45)},
}
IPCA_MAX_LEVEL = 3   # general (0), group (1), subgroup (2), item (3); sub-items (4) are left out


def ipca_tree(cats: list[list], table: int) -> list[dict]:
    """c315 categories → tree from the name prefixes ("1.", "11.", "1101."), levels ≤ IPCA_MAX_LEVEL."""
    nodes, by_prefix, root = [], {}, None
    for code, name, level in cats:
        if level is not None and level > IPCA_MAX_LEVEL:
            continue
        if root is None and (level == 0 or "geral" in name.lower()):
            root = code
            nodes.append(node(code, None, L("Índice geral", "All items"), f"SIDRA:{table}/{code}"))
            continue
        prefix, _, label = name.partition(".")
        if not prefix.isdigit() or len(prefix) > 4:
            continue
        by_prefix[prefix] = code
        parent = root if len(prefix) == 1 else by_prefix.get(prefix[:1] if len(prefix) == 2 else prefix[:2])
        if parent is None:
            continue
        label = label.strip()
        nodes.append(node(code, parent, L(label, IPCA_GROUPS_EN.get(code, label)), f"SIDRA:{table}/{code}"))
    if root is None:
        raise SourceError(SIDRA_SOURCE, f"tabela {table} sem índice geral / table {table} without the general index")
    return nodes


def load_ipca(spec: dict, opts: dict) -> dict:
    cfg = IPCA_CFG[spec["id"]]
    vm, vy, vw = cfg["v"]
    cur = cfg["tables"][-1]
    meta_cur = sidra_meta(cur)
    nodes = ipca_tree(meta_cur["cats"]["315"], cur)
    ids = [n["id"] for n in nodes]
    jobs = []
    for t in cfg["tables"]:
        meta = meta_cur if t == cur else sidra_meta(t)
        have = {c[0] for c in meta["cats"].get("315", [])}
        codes = [c for c in ids if c in have]
        first, last = int(meta["first"]), int(meta["last"])
        for y in range(first // 100, last // 100 + 1):
            a, b = max(first, y * 100 + 1), min(last, y * 100 + 12)
            ttl = PAST_TTL if y < date.today().year - 1 else SRC_TTL
            jobs.append((t, f"{a}-{b}", codes, ttl))
    got = _pool_map(lambda j: sidra_values(j[0], [vm, vy, vw], j[1], "315", j[2], j[3]), jobs)
    series = {str(vm): {}, str(vy): {}, str(vw): {}}
    ingested, stale = [], False
    for rows, ing, st in got:
        ingested.append(ing)
        stale = stale or st
        for var, per, code, v in rows:
            if var in series and v is not None:
                series[var].setdefault(code, {})[sidra_month(per)] = v
    allp = [p for s in series.values() for c in s.values() for p in c]
    if not allp:
        raise SourceError(SIDRA_SOURCE, f"{spec['id']}: SIDRA sem dados / SIDRA returned no data")
    periods = E.period_range(min(allp), max(allp), "M")
    s = {"rate:mom": {}, "rate:yoy": {}, "weight": {}}
    for kind, var in (("rate:mom", vm), ("rate:yoy", vy), ("weight", vw)):
        for c in ids:
            if c in series[str(var)]:
                s[kind][c] = E.align(series[str(var)][c], periods, "M")
    root = nodes[0]["id"]
    notes = [L("Contribuição mensal = peso mensal do IBGE × variação mensal / 100 (exata). Acumulada em 12 meses: "
               "contribuições mensais compostas pela variação do índice geral (exata salvo arredondamento).",
               "Monthly contribution = IBGE monthly weight × monthly change / 100 (exact). 12-month: monthly "
               "contributions compounded with the headline's monthly change (exact up to rounding)."),
             L(f"Tabelas SIDRA {', '.join(map(str, cfg['tables']))} (itens de 2012–2019 seguem a cesta da POF "
               f"anterior; códigos que não existem nela ficam em branco antes de 2020).",
               f"SIDRA tables {', '.join(map(str, cfg['tables']))} (2012–2019 items follow the previous POF basket; "
               f"codes it lacks are blank before 2020).")]
    return {"family": "rates", "freq": "M", "periods": periods, "root": root, "nodes": nodes, "s": s,
            "lags": {"mom": 1, "yoy": 12}, "base_tr": "mom", "residual": True,
            **_meta("IBGE SIDRA", "o IBGE (SIDRA)", "IBGE (SIDRA)", _oldest(*ingested), stale, notes)}


# ------------------------------------------------------------------ US CPI (BLS via FRED + relative importance)

US_CPI_GROUPS = [  # FRED id (NSA), BLS code, pt, en
    ("CPIFABNS", "SAF", "Alimentos e bebidas", "Food and beverages"),
    ("CPIHOSNS", "SAH", "Habitação", "Housing"),
    ("CPIAPPNS", "SAA", "Vestuário", "Apparel"),
    ("CPITRNNS", "SAT", "Transporte", "Transportation"),
    ("CPIMEDNS", "SAM", "Saúde", "Medical care"),
    ("CPIRECNS", "SAR", "Recreação", "Recreation"),
    ("CPIEDUNS", "SAE", "Educação e comunicação", "Education and communication"),
    ("CPIOGSNS", "SAG", "Outros bens e serviços", "Other goods and services"),
]
# Relative importance (% of all items), CPI-U U.S. city average, December of each year, in the order above.
# Read from the BLS tables "Relative importance of components in the Consumer Price Indexes" (usri_2014–2016.txt,
# relative-importance/2017–2019.txt, 2020–2025.htm). December y's table carries the weights used from January y+1
# (price-updated to December), so it is the chain link of year y+1. Update once a year (each January release).
US_CPI_RI = {
    2014: (15.272, 42.173, 3.343, 15.289, 7.716, 5.750, 7.062, 3.394),
    2015: (14.973, 42.235, 3.101, 15.259, 8.375, 5.734, 7.145, 3.177),
    2016: (14.649, 42.634, 3.034, 15.318, 8.539, 5.663, 6.984, 3.178),
    2017: (14.359, 41.772, 3.018, 16.537, 8.673, 5.737, 6.707, 3.198),
    2018: (14.314, 42.202, 2.959, 16.348, 8.682, 5.694, 6.596, 3.204),
    2019: (14.794, 42.107, 2.810, 15.738, 8.833, 5.821, 6.770, 3.127),
    2020: (15.157, 42.385, 2.663, 15.160, 8.870, 5.797, 6.810, 3.159),
    2021: (14.259, 42.363, 2.458, 18.182, 8.487, 5.108, 6.406, 2.737),
    2022: (14.376, 44.384, 2.479, 16.744, 8.108, 5.385, 5.845, 2.677),
    2023: (14.409, 45.065, 2.512, 15.898, 8.004, 5.307, 5.906, 2.899),
    2024: (14.526, 44.201, 2.480, 16.571, 8.273, 5.292, 5.732, 2.925),
    2025: (14.539, 44.469, 2.368, 16.316, 8.423, 5.137, 5.846, 2.902),
}


def dec_regimes(periods: list[str], weights_by_year: dict[int, dict[str, float]]) -> list[dict]:
    """Chain-linked regimes: weights of year y (shares of 1) linked at December y−1. After December of the last weight
    year a regime without weights closes the table: later months get blank contributions and weights (never last
    year's weights carried forward) until that year's weights are added."""
    pos = {p: i for i, p in enumerate(periods)}
    regs = []
    for y in sorted(weights_by_year):
        link = f"{y - 1:04d}-12-01"
        start = pos.get(link)
        if start is None:
            if periods and link < periods[0]:
                start = -1 - (int(periods[0][:4]) - y)  # before the data: no link values, contributions blank
            else:
                continue
        regs.append({"start": start, "w": weights_by_year[y], "label": str(y)})
    regs.sort(key=lambda r: r["start"])
    if weights_by_year:
        end = pos.get(f"{max(weights_by_year):04d}-12-01")
        if end is not None:
            regs.append({"start": end, "w": {}, "label": "none"})
    return regs


def load_us_cpi(spec: dict, opts: dict) -> dict:
    ids = ["CPIAUCNS"] + [g[0] for g in US_CPI_GROUPS]
    data, ingested, stale = fred.public_many(ids, "2013-01-01")
    if not data.get("CPIAUCNS"):
        raise SourceError("FRED", "CPIAUCNS sem observações / CPIAUCNS has no observations")
    last = max(d for d, _ in data["CPIAUCNS"])
    periods = E.period_range("2013-01-01", last, "M")
    nodes = [node("CPIAUCNS", None, L("Índice geral", "All items"), "FRED:CPIAUCNS")]
    nodes += [node(f, "CPIAUCNS", L(pt, en), f"FRED:{f}", code=f"CUUR0000{code}") for f, code, pt, en in US_CPI_GROUPS]
    s = {"level": {i: E.align(data.get(i) or [], periods, "M") for i in ids}}
    wy = {y + 1: {g[0]: ri[k] / 100.0 for k, g in enumerate(US_CPI_GROUPS)} for y, ri in US_CPI_RI.items()}
    regimes = dec_regimes(periods, wy)
    gaps = [p[:7] for p, v in zip(periods, s["level"]["CPIAUCNS"]) if v is None and p <= last]
    notes = [L("Contribuições pelo método de encadeamento anual da BLS: importância relativa de dezembro (pesos do ano "
               "seguinte, atualizados por preços) × variação do grupo, com o elo em dezembro (exato salvo arredondamento).",
               "Contributions with the BLS annual chain-linking: December relative importance (next year's weights, "
               "price-updated) × group change, linked at December (exact up to rounding)."),
             L("Pesos = importância relativa da BLS em dezembro (tabela embutida 2014–2025; atualizar a cada janeiro).",
               "Weights = BLS December relative importance (built-in table 2014–2025; update each January).")]
    y_new = max(wy) + 1   # first year without BLS weights in the built-in table
    if last >= f"{y_new:04d}-01-01":
        notes.append(L(f"Tabela de importância relativa sem os pesos de {y_new}: as contribuições e os pesos a partir de "
                       f"jan/{y_new} ficam em branco até a tabela ser atualizada.",
                       f"The relative importance table has no {y_new} weights yet: contributions and weights from "
                       f"Jan-{y_new} are blank until the table is updated."))
    if gaps:
        notes.append(L(f"Sem índice publicado em {', '.join(gaps)} (paralisação do governo dos EUA): as variações que "
                       f"dependem desses meses ficam em branco.",
                       f"No published index for {', '.join(gaps)} (US government shutdown): changes that need those "
                       f"months are left blank."))
    return {"family": "index", "freq": "M", "periods": periods, "root": "CPIAUCNS", "nodes": nodes, "s": s,
            "regimes": regimes, "lags": {"mom": 1, "yoy": 12}, "unit_level": "index", "residual": True,
            **_meta("FRED", "a BLS (via FRED) e das tabelas de importância relativa da BLS",
                    "the BLS (via FRED) and BLS relative importance tables", ingested, stale, notes)}


# ------------------------------------------------------------------ Eurostat HICP (ECOICOP 2)

HICP_DIVS = [
    ("CP01", "Alimentos e bebidas não alcoólicas", "Food and non-alcoholic beverages"),
    ("CP02", "Bebidas alcoólicas, tabaco e narcóticos", "Alcoholic beverages, tobacco and narcotics"),
    ("CP03", "Vestuário e calçados", "Clothing and footwear"),
    ("CP04", "Habitação, água, eletricidade, gás e outros combustíveis", "Housing, water, electricity, gas and other fuels"),
    ("CP05", "Mobiliário, equipamentos e manutenção do lar", "Furnishings, household equipment and routine maintenance"),
    ("CP06", "Saúde", "Health"),
    ("CP07", "Transportes", "Transport"),
    ("CP08", "Informação e comunicação", "Information and communication"),
    ("CP09", "Lazer, esporte e cultura", "Recreation, sport and culture"),
    ("CP10", "Serviços de educação", "Education services"),
    ("CP11", "Restaurantes e alojamento", "Restaurants and accommodation services"),
    ("CP12", "Seguros e serviços financeiros", "Insurance and financial services"),
    ("CP13", "Cuidados pessoais, proteção social e diversos", "Personal care, social protection and miscellaneous"),
]
HICP_GEO = {"EA.HICP": "EA", "DE.HICP": "DE", "FR.HICP": "FR", "IT.HICP": "IT", "ES.HICP": "ES"}
HICP_START = 2000


def estat(ds: str, params: list[tuple[str, str]], ttl: float = SRC_TTL) -> tuple[list, str, bool]:
    """Eurostat statistics API (JSON-stat 2.0) → ([[{dim: code}, [[period, value]]]], ingested_at, stale)."""
    url = f"{ESTAT}/{ds}?{urllib.parse.urlencode(params)}"

    def fetch():
        d = get_json(url, ESTAT_SOURCE, timeout=90)
        if not isinstance(d, dict) or "value" not in d:
            raise SourceError(ESTAT_SOURCE, f"{ds}: resposta sem valores / answer without values")
        _, groups = jsonstat_series(d)
        return [[{k: v[0] for k, v in g["dims"].items()}, [[p, v] for p, v in g["obs"] if v is not None]] for g in groups]
    key = f"wma:src:estat:{ds}:{zlib.crc32(url.encode()):08x}"
    return cached(key, ttl, fetch)


def load_hicp(spec: dict, opts: dict) -> dict:
    geo = HICP_GEO[spec["id"]]
    codes = ["TOTAL"] + [d[0] for d in HICP_DIVS]
    cp = [("coicop18", c) for c in codes]
    idx, ing1, st1 = estat("prc_hicp_minr", [("geo", geo), ("unit", "I25")] + cp + [("sinceTimePeriod", f"{HICP_START}-01")])
    iw, ing2, st2 = estat("prc_hicp_iw", [("geo", geo)] + cp + [("sinceTimePeriod", str(HICP_START))])
    ctr, ing3, st3 = [], None, False
    if geo == "EA":
        try:
            ctr, ing3, st3 = estat("prc_hicp_ctr", [("geo", geo)] + cp[1:] + [("sinceTimePeriod", f"{HICP_START}-01")])
        except SourceError:
            ctr = []
    levels = {g[0].get("coicop18"): dict(g[1]) for g in idx}
    if not levels.get("TOTAL"):
        raise SourceError(ESTAT_SOURCE, f"HICP {geo}: sem índice geral / no all-items index")
    allp = [p for s in levels.values() for p in s]
    periods = E.period_range(min(allp) + "-01", max(allp) + "-01", "M")
    s = {"level": {c: E.align({p + "-01": v for p, v in levels.get(c, {}).items()}, periods, "M") for c in codes}}
    weights = {g[0].get("coicop18"): dict(g[1]) for g in iw}
    tot_w = weights.get("TOTAL") or {}
    wy: dict[int, dict[str, float]] = {}
    for c in codes[1:]:
        for y, v in (weights.get(c) or {}).items():
            if v is not None and str(y).isdigit():
                wy.setdefault(int(y), {})[c] = v / (tot_w.get(y) or 1000.0)
    regimes = dec_regimes(periods, wy)
    if ctr:
        s["contrib:yoy"] = {g[0].get("coicop18"): E.align({p + "-01": v for p, v in g[1]}, periods, "M") for g in ctr
                            if g[0].get("coicop18") in codes}
    name = dict(EA="zona do euro", DE="Alemanha", FR="França", IT="Itália", ES="Espanha")[geo]
    nodes = [node("TOTAL", None, L("Índice geral", "All items"), f"ESTAT:prc_hicp_minr/{geo}/TOTAL")]
    nodes += [node(c, "TOTAL", L(pt, en), f"ESTAT:prc_hicp_minr/{geo}/{c}",
                   tickers={"contribution:yoy": f"ESTAT:prc_hicp_ctr/{geo}/{c}"} if ctr else None)
              for c, pt, en in HICP_DIVS]
    notes = [L("Contribuições calculadas pelo PersonalBB com o método de encadeamento do HICP (pesos anuais do Eurostat, "
               "atualizados por preços até dezembro, elo em dezembro). Antes de 2012 os pesos não eram atualizados por "
               "preços: aproximação, o resíduo mostra a diferença.",
               "Contributions computed by PersonalBB with the HICP chain-linking method (Eurostat annual item weights, "
               "price-updated to December, December link). Before 2012 weights were not price-updated: an "
               "approximation; the residual row shows the gap."),
             L("Índices 2025=100 publicados com 2 casas: o resíduo inclui esse arredondamento.",
               "Indices 2025=100 are published with 2 decimals: the residual includes that rounding.")]
    if ctr:
        notes.insert(0, L("Variação anual: contribuições oficiais do Eurostat (prc_hicp_ctr) onde publicadas.",
                          "Annual rate: official Eurostat contributions (prc_hicp_ctr) where published."))
    last_div = max((max(levels[c]) for c in codes[1:] if levels.get(c)), default="")
    if max(levels["TOTAL"]) > last_div:
        notes.append(L("O último mês tem só a estimativa rápida do índice geral (sem divisões).",
                       "The latest month has only the flash all-items estimate (no divisions)."))
    return {"family": "index", "freq": "M", "periods": periods, "root": "TOTAL", "nodes": nodes, "s": s,
            "regimes": regimes, "lags": {"mom": 1, "yoy": 12}, "unit_level": "index (2025=100)", "residual": True,
            **_meta("Eurostat", f"o Eurostat (HICP, {name})", f"Eurostat (HICP, {dict(EA='euro area', DE='Germany', FR='France', IT='Italy', ES='Spain')[geo]})",
                    _oldest(ing1, ing2, ing3), st1 or st2 or st3, notes)}


# ------------------------------------------------------------------ UK CPI / CPIH (ONS official contributions)

# division: (code, pt, en, index, annual rate, monthly rate, contribution annual, contribution monthly, weight ‰)
ONS_CFG = {
    "GB.CPI": {"root": ("D7BT", "D7G7", "D7OE", "CHZQ"), "rounding": ("E8PS", "E8PR"), "divs": [
        ("01", "Alimentos e bebidas não alcoólicas", "Food & non-alcoholic beverages", "D7BU", "D7G8", "D7JH", "WUMA", "WULE", "CHZR"),
        ("02", "Bebidas alcoólicas e tabaco", "Alcohol & tobacco", "D7BV", "D7G9", "D7JI", "WUMB", "WULK", "CHZS"),
        ("03", "Vestuário e calçados", "Clothing & footwear", "D7BW", "D7GA", "D7JJ", "WUMC", "WULL", "CHZT"),
        ("04", "Habitação e serviços domésticos", "Housing & household services", "D7BX", "D7GB", "D7JK", "WUMD", "WULM", "CHZU"),
        ("05", "Móveis e utilidades domésticas", "Furniture & household goods", "D7BY", "D7GC", "D7JL", "WUMP", "WULO", "CHZV"),
        ("06", "Saúde", "Health", "D7BZ", "D7GD", "D7JM", "WUMQ", "WULP", "CHZW"),
        ("07", "Transportes", "Transport", "D7C2", "D7GE", "D7JN", "WUMW", "WULQ", "CHZX"),
        ("08", "Comunicação", "Communication", "D7C3", "D7GF", "D7JO", "WUMX", "WULR", "CHZY"),
        ("09", "Lazer e cultura", "Recreation & culture", "D7C4", "D7GG", "D7JP", "WUNC", "WULS", "CHZZ"),
        ("10", "Educação", "Education", "D7C5", "D7GH", "D7JQ", "WUND", "WULT", "CJUU"),
        ("11", "Restaurantes e hotéis", "Restaurants & hotels", "D7C6", "D7GI", "D7JR", "WUNE", "WULY", "CJUV"),
        ("12", "Bens e serviços diversos", "Misc goods & services", "D7C7", "D7GJ", "D7JS", "WUNG", "WULZ", "CJUW")]},
    "GB.CPIH": {"root": ("L522", "L55O", "L59C", "L5CY"), "rounding": ("L5GO", "L5GN"), "divs": [
        ("01", "Alimentos e bebidas não alcoólicas", "Food & non-alcoholic beverages", "L523", "L55P", "L59D", "L5H5", "L5GR", "L5CZ"),
        ("02", "Bebidas alcoólicas e tabaco", "Alcohol & tobacco", "L524", "L55Q", "L59E", "L5H6", "L5GS", "L5D2"),
        ("03", "Vestuário e calçados", "Clothing & footwear", "L525", "L55R", "L59F", "L5H7", "L5GT", "L5D3"),
        ("04", "Habitação e serviços domésticos (com custos de moradia do proprietário)", "Housing & household services (incl. owner occupiers' housing costs)",
         "L5PG", "L55S", "L59G", "L5H8", "L5GU", "L5D4"),
        ("05", "Móveis e utilidades domésticas", "Furniture & household goods", "L527", "L55T", "L59H", "L5H9", "L5GV", "L5D5"),
        ("06", "Saúde", "Health", "L528", "L55U", "L59I", "L5HA", "L5GW", "L5D6"),
        ("07", "Transportes", "Transport", "L529", "L55V", "L59J", "L5HB", "L5GX", "L5D7"),
        ("08", "Comunicação", "Communication", "L52A", "L55W", "L59K", "L5HC", "L5GY", "L5D8"),
        ("09", "Lazer e cultura", "Recreation & culture", "L52B", "L55X", "L59L", "L5HD", "L5GZ", "L5D9"),
        ("10", "Educação", "Education", "L52C", "L55Y", "L59M", "L5HE", "L5H2", "L5DA"),
        ("11", "Restaurantes e hotéis", "Restaurants & hotels", "L52D", "L55Z", "L59N", "L5HF", "L5H3", "L5DB"),
        ("12", "Bens e serviços diversos", "Misc goods & services", "L52E", "L562", "L59O", "L5HG", "L5H4", "L5DC")]},
}


def load_ons(spec: dict, opts: dict) -> dict:
    cfg = ONS_CFG[spec["id"]]
    r_idx, r_ann, r_mon, r_w = cfg["root"]
    rnd_a, rnd_m = cfg["rounding"]
    want = [r_idx, r_ann, r_mon, r_w, rnd_a, rnd_m] + [c for d in cfg["divs"] for c in d[3:]]
    data, meta = onsuk.series(want)
    if not data.get(r_ann, {}).get("monthly"):
        raise SourceError(onsuk.SOURCE, f"{r_ann} sem dados / {r_ann} has no data")
    allp = [p for c in (r_idx, r_ann) for p in data.get(c, {}).get("monthly", {})]
    periods = E.period_range(min(allp), max(allp), "M")

    def m(c):
        return E.align(data.get(c, {}).get("monthly", {}), periods, "M")

    def annual(c):  # weights (‰, a year) → % for every month of the year
        a = data.get(c, {}).get("annual", {})
        return [a[p[:4]] / 10.0 if p[:4] in a else None for p in periods]

    root = "00"
    nodes = [node(root, None, L("Índice geral", "All items"), f"ONS:{r_idx}",
                  tickers={"contribution:yoy": f"ONS:{r_ann}", "contribution:mom": f"ONS:{r_mon}", "growth:yoy": f"ONS:{r_ann}",
                           "growth:mom": f"ONS:{r_mon}", "level": f"ONS:{r_idx}", "weight": f"ONS:{r_w}"})]
    s = {"level": {root: m(r_idx)}, "rate:yoy": {root: m(r_ann)}, "rate:mom": {root: m(r_mon)},
         "contrib:yoy": {}, "contrib:mom": {}, "weight": {}}
    for code, pt, en, ci, ra, rm, ca, cm, w in cfg["divs"]:
        nodes.append(node(code, root, L(pt, en), f"ONS:{ca}",
                          tickers={"contribution:yoy": f"ONS:{ca}", "contribution:mom": f"ONS:{cm}", "growth:yoy": f"ONS:{ra}",
                                   "growth:mom": f"ONS:{rm}", "level": f"ONS:{ci}", "weight": f"ONS:{w}"}))
        s["level"][code], s["rate:yoy"][code], s["rate:mom"][code] = m(ci), m(ra), m(rm)
        s["contrib:yoy"][code], s["contrib:mom"][code], s["weight"][code] = m(ca), m(cm), annual(w)
    nodes.append(node("RND", root, L("Efeito de arredondamento (ONS)", "Rounding effect (ONS)"), f"ONS:{rnd_a}", residual=True,
                      tickers={"contribution:yoy": f"ONS:{rnd_a}", "contribution:mom": f"ONS:{rnd_m}"}))
    s["contrib:yoy"]["RND"], s["contrib:mom"]["RND"] = m(rnd_a), m(rnd_m)
    notes = [L("Contribuições oficiais do ONS (sem cálculo): somadas ao efeito de arredondamento dão a taxa publicada.",
               "Official ONS contributions (no calculation): with the rounding effect they add up to the published rate."),
             L("Pesos anuais do ONS (partes por mil, mostrados em %).", "ONS annual weights (parts per thousand, shown in %).")]
    return {"family": "index", "freq": "M", "periods": periods, "root": root, "nodes": nodes, "s": s,
            "lags": {"mom": 1, "yoy": 12}, "unit_level": "index (2015=100)", "residual": False,
            **_meta(onsuk.SOURCE, "o Office for National Statistics (contribuições oficiais)",
                    "the Office for National Statistics (official contributions)", meta.get("fetched_at"), meta.get("stale"), notes)}


# ------------------------------------------------------------------ India CPI (MOSPI)

# 2012 base, All India Combined weights (MOSPI). id, MOSPI group name, pt, en, weight, subgroups [(id, name, pt, en, w)]
IN12 = [
    ("1", "Food and Beverages", "Alimentos e bebidas", "Food and Beverages", 45.86, [
        ("1.01", "Cereals and Products", "Cereais e derivados", "Cereals and Products", 9.67),
        ("1.02", "Meat and Fish", "Carnes e peixes", "Meat and Fish", 3.61),
        ("1.03", "Egg", "Ovos", "Egg", 0.43),
        ("1.04", "Milk and Products", "Leite e derivados", "Milk and Products", 6.61),
        ("1.05", "Oils and Fats", "Óleos e gorduras", "Oils and Fats", 3.56),
        ("1.06", "Fruits", "Frutas", "Fruits", 2.89),
        ("1.07", "Vegetables", "Hortaliças", "Vegetables", 6.04),
        ("1.08", "Pulses and Products", "Leguminosas e derivados", "Pulses and Products", 2.38),
        ("1.09", "Sugar and Confectionery", "Açúcar e confeitaria", "Sugar and Confectionery", 1.36),
        ("1.10", "Spices", "Especiarias", "Spices", 2.50),
        ("1.11", "Non-alcoholic Beverages", "Bebidas não alcoólicas", "Non-alcoholic Beverages", 1.26),
        ("1.12", "Prepared Meals, Snacks, Sweets etc.", "Refeições prontas, lanches e doces", "Prepared Meals, Snacks, Sweets etc.", 5.55)]),
    ("2", "Pan, Tobacco and Intoxicants", "Pan, tabaco e intoxicantes", "Pan, Tobacco and Intoxicants", 2.38, []),
    ("3", "Clothing and Footwear", "Vestuário e calçados", "Clothing and Footwear", 6.53, [
        ("3.01", "Clothing", "Vestuário", "Clothing", 5.58),
        ("3.02", "Footwear", "Calçados", "Footwear", 0.95)]),
    ("4", "Housing", "Habitação", "Housing", 10.07, []),
    ("5", "Fuel and Light", "Combustíveis e iluminação", "Fuels And Lighting", 6.84, []),
    ("6", "Miscellaneous", "Diversos", "Miscellaneous", 28.32, [
        ("6.01", "Household Goods and Services", "Bens e serviços domésticos", "Household Goods and Services", 3.80),
        ("6.02", "Health", "Saúde", "Health", 5.89),
        ("6.03", "Transport and Communication", "Transporte e comunicação", "Transport and Communication", 8.59),
        ("6.04", "Recreation and Amusement", "Recreação e diversão", "Recreation and Amusement", 1.68),
        ("6.05", "Education", "Educação", "Education", 4.46),
        ("6.06", "Personal Care and Effects", "Cuidados pessoais", "Personal Care and Effects", 3.89)]),
]
IN12_FIRST_YEAR = 2013


def load_in_cpi(spec: dict, opts: dict) -> dict:
    years = list(range(IN12_FIRST_YEAR, mospi.LAST_2012 + 1))
    got = _pool_map(mospi.cpi2012_year, years)
    nodes = [node("0", None, L("Índice geral", "All Items"), "MOSPI:2012/0")]
    match, base_w = {("General", "General-Overall"): "0"}, {}
    for gid, gname, pt, en, w, subs in IN12:
        nodes.append(node(gid, "0", L(pt, en), f"MOSPI:2012/{gid}"))
        match[(gname, f"{gname}-Overall")] = gid
        base_w[gid] = w
        for sid, sname, spt, sen, sw in subs:
            nodes.append(node(sid, gid, L(spt, sen), f"MOSPI:2012/{sid}"))
            match[(gname, sname)] = sid
            base_w[sid] = sw
    lv: dict[str, dict[str, float]] = {}
    status: dict[str, str] = {}
    ingested, stale = [], False
    for rows, ing, st in got:
        ingested.append(ing)
        stale = stale or st
        for per, grp, sub, idx, _infl, stt in rows:
            nid = match.get((grp, sub))
            if nid and idx is not None:
                lv.setdefault(nid, {})[per] = idx
                if nid == "0":
                    status[per] = stt
    if not lv.get("0"):
        raise SourceError(mospi.SOURCE, "IPC Índia (base 2012) sem índice geral / India CPI (2012 base) without the general index")
    periods = E.period_range(min(lv["0"]), max(lv["0"]), "M")
    s = {"level": {i: E.align(lv.get(i, {}), periods, "M") for i in [n["id"] for n in nodes]}}
    regimes = [{"start": -10 ** 9, "w": {k: v / 100.0 for k, v in base_w.items()}, "link_tot": 100.0,
                "link": {k: 100.0 for k in base_w}, "label": "2012"}]
    prov = sorted(p[:7] for p, st in status.items() if st and st != "F")
    notes = [L("Método padrão \"simples\": contribuição = peso da base 2012 × variação do "
               "grupo / 100; não soma exatamente o índice geral (a linha branca é o índice publicado). O método "
               "\"exato\" usa o Laspeyres de base fixa: peso × variação do índice do grupo ÷ índice geral anterior.",
               "Default \"simple\" method: contribution = 2012-base weight × group "
               "change / 100; it does not add up exactly to the headline (the white line is the published index). "
               "The \"exact\" method uses the fixed-base Laspeyres: weight × change of the group index ÷ previous "
               "all-items index."),
             L("Série de base 2012 encerrada em dez/2025; a base 2024 está em \"IN.CPI24\".",
               "The 2012-base series ended in Dec-2025; the 2024 base is \"IN.CPI24\".")]
    if prov:
        notes.append(L(f"Índices provisórios: {', '.join(prov)}.", f"Provisional indices: {', '.join(prov)}."))
    return {"family": "index", "freq": "M", "periods": periods, "root": "0", "nodes": nodes, "s": s,
            "regimes": regimes, "base_weight": base_w, "default_method": "simple", "lags": {"mom": 1, "yoy": 12},
            "unit_level": "index (2012=100)", "residual": True,
            **_meta(mospi.SOURCE, "o Ministério de Estatística da Índia (MOSPI/NSO)",
                    "India's Ministry of Statistics (MOSPI/NSO)", _oldest(*ingested), stale, notes)}


# 2024 base divisions (code → pt, en, weight, All India Combined; PIB release of 12-Feb-2026). Code 13 = division 12.
IN24 = [
    ("01", "Alimentos e bebidas", "Food and beverages", 36.753),
    ("02", "Paan, tabaco e intoxicantes", "Paan, tobacco and intoxicants", 2.989),
    ("03", "Vestuário e calçados", "Clothing and footwear", 6.383),
    ("04", "Habitação, água, eletricidade, gás e outros combustíveis", "Housing, water, electricity, gas and other fuels", 17.665),
    ("05", "Mobiliário, equipamentos e manutenção do lar", "Furnishings, household equipment and maintenance", 4.469),
    ("06", "Saúde", "Health", 6.100),
    ("07", "Transportes", "Transport", 8.796),
    ("08", "Informação e comunicação", "Information and communication", 3.609),
    ("09", "Lazer, esporte e cultura", "Recreation, sport and culture", 1.516),
    ("10", "Serviços de educação", "Education services", 3.333),
    ("11", "Restaurantes e alojamento", "Restaurants and accommodation services", 3.348),
    ("13", "Cuidados pessoais, proteção social e diversos", "Personal care, social protection and miscellaneous", 5.038),
]
IN24_FIRST = (2025, 1)


def load_in_cpi24(spec: dict, opts: dict) -> dict:
    today = date.today()
    months, (y, m) = [], IN24_FIRST
    while (y, m) <= (today.year, today.month):
        months.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    got = _pool_map(lambda ym: mospi.cpi2024_month(*ym), months)
    lv: dict[str, dict[str, float]] = {}
    ingested, stale = [], False
    for rows, ing, st in got:
        ingested.append(ing)
        stale = stale or st
        for per, code, _name, idx, _infl in rows:
            if idx is not None:
                lv.setdefault(code or "0", {})[per] = idx
    if not lv.get("0"):
        raise SourceError(mospi.SOURCE, "IPC Índia (base 2024) sem índice geral / India CPI (2024 base) without the general index")
    periods = E.period_range(min(lv["0"]), max(lv["0"]), "M")
    nodes = [node("0", None, L("Índice geral", "CPI (General)"), "MOSPI:2024/0")]
    nodes += [node(c, "0", L(pt, en), f"MOSPI:2024/{c}") for c, pt, en, _ in IN24]
    s = {"level": {n["id"]: E.align(lv.get(n["id"], {}), periods, "M") for n in nodes}}
    w = {c: wt / 100.0 for c, _, _, wt in IN24}
    regimes = [{"start": -10 ** 9, "w": w, "link_tot": 100.0, "link": {c: 100.0 for c in w}, "label": "2024"}]
    notes = [L("Laspeyres de base fixa (2024=100): contribuição = peso × variação do índice da divisão ÷ índice geral "
               "anterior. Pesos da nota do PIB de 12/02/2026 (Combinado). Dados desde jan/2025: variação anual desde jan/2026.",
               "Fixed-base Laspeyres (2024=100): contribution = weight × change of the division index ÷ previous "
               "all-items index. Weights from the PIB release of 12-Feb-2026 (Combined). Data since Jan-2025: annual "
               "rates from Jan-2026.")]
    return {"family": "index", "freq": "M", "periods": periods, "root": "0", "nodes": nodes, "s": s,
            "regimes": regimes, "lags": {"mom": 1, "yoy": 12}, "unit_level": "index (2024=100)", "residual": True,
            **_meta(mospi.SOURCE, "o Ministério de Estatística da Índia (MOSPI/NSO)",
                    "India's Ministry of Statistics (MOSPI/NSO)", _oldest(*ingested), stale, notes)}


# ------------------------------------------------------------------ Japan CPI (Stat Japan)

JP_GROUPS = [
    ("0002", "Alimentação", "Food"), ("0045", "Habitação", "Housing"),
    ("0054", "Combustível, luz e água", "Fuel, light & water charges"),
    ("0060", "Móveis e utensílios domésticos", "Furniture & household utensils"),
    ("0082", "Vestuário e calçados", "Clothes & footwear"), ("0107", "Saúde", "Medical care"),
    ("0111", "Transporte e comunicação", "Transportation & communication"), ("0118", "Educação", "Education"),
    ("0122", "Cultura e lazer", "Culture & recreation"), ("0145", "Diversos", "Miscellaneous"),
]
JP_SWITCH = "2026-01-01"   # 2025-base file from here (it starts in Jan-2025, so annual rates from Jan-2026)


def _jp_part(d: dict, base: int, periods: list[str], nodes: list[dict]) -> dict:
    codes = ["0001"] + [g[0] for g in JP_GROUPS]
    s = {"level": {c: E.align({p: r.get(c) for p, r in d["rows"].items()}, periods, "M") for c in codes}}
    wt = d["weights"].get("0001") or sum(d["weights"].get(c) or 0 for c in codes[1:])
    w = {c: d["weights"][c] / wt for c in codes[1:] if d["weights"].get(c) and wt}
    if len(w) < len(codes) - 1:  # fall back on the weights per 10 000
        w = {c: (d["w10000"].get(c) or 0) / 10000.0 for c in codes[1:]}
    reg = [{"start": -10 ** 9, "w": w, "link_tot": 100.0, "link": {c: 100.0 for c in w}, "label": str(base)}]
    return {"family": "index", "freq": "M", "periods": periods, "root": "0001", "nodes": nodes, "s": s,
            "regimes": reg, "lags": {"mom": 1, "yoy": 12}, "unit_level": f"index ({base}=100)", "residual": True}


def load_jp_cpi(spec: dict, opts: dict) -> dict:
    codes = ["0001"] + [g[0] for g in JP_GROUPS]
    nodes = [node("0001", None, L("Índice geral", "All items"), "STATJP:0001")]
    nodes += [node(c, "0001", L(pt, en), f"STATJP:{c}") for c, pt, en in JP_GROUPS]
    d20, m20 = statjp.table(2020, codes)
    d25, m25 = statjp.table(2025, codes)
    last = max(list(d20["rows"]) + list(d25["rows"]))
    periods = E.period_range(min(d20["rows"]), last, "M")
    notes = [L("Laspeyres de base fixa: base 2020 até dez/2025 e base 2025 a partir de jan/2026 (como a Stat Japan "
               "publica); pesos = ponderações em ienes de cada base. Nível = índice da base em vigor.",
               "Fixed-base Laspeyres: 2020 base through Dec-2025 and 2025 base from Jan-2026 (as Stat Japan publishes); "
               "weights = each base's yen weights. Level = index of the base in force.")]
    return {"family": "splice", "freq": "M", "periods": periods, "root": "0001", "nodes": nodes,
            "parts": [{"from": periods[0], "panel": _jp_part(d20, 2020, periods, nodes)},
                      {"from": JP_SWITCH, "panel": _jp_part(d25, 2025, periods, nodes)}],
            "lags": {"mom": 1, "yoy": 12}, "unit_level": "index",
            **_meta(statjp.SOURCE, "o Statistics Bureau of Japan", "the Statistics Bureau of Japan",
                    _oldest(m20.get("fetched_at"), m25.get("fetched_at")), m20.get("stale") or m25.get("stale"), notes)}


# ------------------------------------------------------------------ US real GDP contributions (BEA via FRED)

US_GDP = [  # id, parent, contribution id, growth id, pt, en
    ("GDP", None, None, "A191RL1Q225SBEA", "PIB real", "Real GDP"),
    ("PCE", "GDP", "DPCERY2Q224SBEA", "DPCERL1Q225SBEA", "Consumo das famílias", "Personal consumption expenditures"),
    ("GOODS", "PCE", "DGDSRY2Q224SBEA", "DGDSRL1Q225SBEA", "Bens", "Goods"),
    ("DUR", "GOODS", "DDURRY2Q224SBEA", "DDURRL1Q225SBEA", "Bens duráveis", "Durable goods"),
    ("NDUR", "GOODS", "DNDGRY2Q224SBEA", "DNDGRL1Q225SBEA", "Bens não duráveis", "Nondurable goods"),
    ("SERV", "PCE", "DSERRY2Q224SBEA", "DSERRL1Q225SBEA", "Serviços", "Services"),
    ("GPDI", "GDP", "A006RY2Q224SBEA", "A006RL1Q225SBEA", "Investimento privado bruto", "Gross private domestic investment"),
    ("FIX", "GPDI", "A007RY2Q224SBEA", "A007RL1Q225SBEA", "Investimento fixo", "Fixed investment"),
    ("NRES", "FIX", "A008RY2Q224SBEA", "A008RL1Q225SBEA", "Não residencial", "Nonresidential"),
    ("RES", "FIX", "A011RY2Q224SBEA", "A011RL1Q225SBEA", "Residencial", "Residential"),
    ("INV", "GPDI", "A014RY2Q224SBEA", None, "Variação de estoques privados", "Change in private inventories"),
    ("NX", "GDP", "A019RY2Q224SBEA", None, "Exportações líquidas", "Net exports of goods and services"),
    ("EXP", "NX", "A020RY2Q224SBEA", "A020RL1Q158SBEA", "Exportações", "Exports"),
    ("IMP", "NX", "A021RY2Q224SBEA", "A021RL1Q158SBEA", "Importações", "Imports"),
    ("GOV", "GDP", "A822RY2Q224SBEA", "A822RL1Q225SBEA", "Governo (consumo e investimento)", "Government consumption and investment"),
    ("FED", "GOV", "A823RY2Q224SBEA", "A823RL1Q225SBEA", "Federal", "Federal"),
    ("SL", "GOV", "A829RY2Q224SBEA", "A829RL1Q225SBEA", "Estadual e local", "State and local"),
]


def load_us_gdp(spec: dict, opts: dict) -> dict:
    ids = sorted({x for r in US_GDP for x in r[2:4] if x})
    data, ingested, stale = fred.public_many(ids, "1990-01-01")
    head = data.get("A191RL1Q225SBEA") or []
    if not head:
        raise SourceError("FRED", "A191RL1Q225SBEA sem observações / A191RL1Q225SBEA has no observations")
    periods = E.period_range(head[0][0], max(d for d, _ in head), "Q")
    nodes, s = [], {"contrib:saar": {}, "rate:saar": {}}
    for nid, parent, cid, gid, pt, en in US_GDP:
        tick = {"contribution:saar": f"FRED:{cid}" if cid else f"FRED:{gid}"}
        if gid:
            tick["growth:saar"] = f"FRED:{gid}"
        nodes.append(node(nid, parent, L(pt, en), f"FRED:{cid or gid}", tickers=tick))
        if cid:
            s["contrib:saar"][nid] = E.align(data.get(cid) or [], periods, "Q")
        if gid:
            s["rate:saar"][nid] = E.align(data.get(gid) or [], periods, "Q")
    notes = [L("Contribuições oficiais do BEA (tabela NIPA 1.1.2) à variação trimestral anualizada do PIB real; a linha "
               "branca é o crescimento publicado (1 casa decimal), o resíduo é arredondamento.",
               "Official BEA contributions (NIPA table 1.1.2) to the annualized quarterly change in real GDP; the white "
               "line is the published growth (1 decimal), the residual is rounding.")]
    return {"family": "index", "freq": "Q", "periods": periods, "root": "GDP", "nodes": nodes, "s": s,
            "lags": {"saar": 1}, "residual": True,
            **_meta("FRED", "o BEA (via FRED)", "the BEA (via FRED)", ingested, stale, notes)}


# ------------------------------------------------------------------ euro-area GDP contributions (Eurostat)

EA_GDP = [  # na_item, parent, pt, en
    ("B1GQ", None, "PIB", "GDP"),
    ("P3", "B1GQ", "Consumo final", "Final consumption expenditure"),
    ("P31_S14_S15", "P3", "Famílias e ISFLSF", "Households and NPISH"),
    ("P3_S13", "P3", "Governo", "General government"),
    ("P5G", "B1GQ", "Formação bruta de capital", "Gross capital formation"),
    ("P51G", "P5G", "Formação bruta de capital fixo", "Gross fixed capital formation"),
    ("P52_P53", "P5G", "Variação de estoques (e objetos de valor)", "Changes in inventories (and valuables)"),
    ("P6", "B1GQ", "Exportações", "Exports of goods and services"),
    ("P7", "B1GQ", "Importações", "Imports of goods and services"),
]
EA_GDP_GEO = "EA21"


def load_ea_gdp(spec: dict, opts: dict) -> dict:
    params = [("geo", EA_GDP_GEO), ("s_adj", "SCA")] + [("unit", u) for u in ("CON_PPCH_PRE", "CON_PPCH_SM", "CLV_PCH_PRE", "CLV_PCH_SM")]
    params += [("na_item", r[0]) for r in EA_GDP] + [("sinceTimePeriod", "1995-Q1")]
    rows, ing, st = estat("namq_10_gdp", params)
    by = {(g[0].get("unit"), g[0].get("na_item")): {E.norm_period(f"{p[:4]}-{(int(p[-1]) - 1) * 3 + 1:02d}", "Q"): v
                                                    for p, v in g[1]} for g in rows}
    allp = [p for v in by.values() for p in v]
    if not allp:
        raise SourceError(ESTAT_SOURCE, "namq_10_gdp sem dados / namq_10_gdp returned no data")
    periods = E.period_range(min(allp), max(allp), "Q")
    s = {"contrib:qoq": {}, "contrib:yoy": {}, "rate:qoq": {}, "rate:yoy": {}}
    for item, *_ in EA_GDP:
        for tr, cu, gu in (("qoq", "CON_PPCH_PRE", "CLV_PCH_PRE"), ("yoy", "CON_PPCH_SM", "CLV_PCH_SM")):
            if (cu, item) in by and item != "B1GQ":
                s[f"contrib:{tr}"][item] = E.align(by[(cu, item)], periods, "Q")
            if (gu, item) in by:
                s[f"rate:{tr}"][item] = E.align(by[(gu, item)], periods, "Q")
    for tr, cu in (("qoq", "CON_PPCH_PRE"), ("yoy", "CON_PPCH_SM")):  # total: 2-decimal contribution of GDP itself
        c = E.align(by.get((cu, "B1GQ"), {}), periods, "Q")
        g = s[f"rate:{tr}"].get("B1GQ") or [None] * len(periods)
        s[f"rate:{tr}"]["B1GQ"] = [a if a is not None else b for a, b in zip(c, g)]
    nodes = [node(i, p, L(pt, en), f"ESTAT:namq_10_gdp/{EA_GDP_GEO}/{i}") for i, p, pt, en in EA_GDP]
    notes = [L("Contribuições oficiais do Eurostat (namq_10_gdp, dessazonalizado): trimestral (CON_PPCH_PRE) e "
               "interanual (CON_PPCH_SM). Importações entram com sinal negativo.",
               "Official Eurostat contributions (namq_10_gdp, seasonally adjusted): quarter on quarter (CON_PPCH_PRE) "
               "and year on year (CON_PPCH_SM). Imports enter with a negative sign.")]
    return {"family": "index", "freq": "Q", "periods": periods, "root": "B1GQ", "nodes": nodes, "s": s,
            "lags": {"qoq": 1, "yoy": 4}, "residual": True,
            **_meta("Eurostat", "o Eurostat (contas nacionais trimestrais)", "Eurostat (quarterly national accounts)", ing, st, notes)}


# ------------------------------------------------------------------ Brazil GDP, supply side (SIDRA 1846 + 5932)

BR_GDP = [  # c11255 code, parent, pt, en
    ("90707", None, "PIB a preços de mercado", "GDP at market prices"),
    ("90687", "90707", "Agropecuária", "Agriculture"),
    ("90691", "90707", "Indústria", "Industry"),
    ("90692", "90691", "Indústrias extrativas", "Mining and quarrying"),
    ("90693", "90691", "Indústrias de transformação", "Manufacturing"),
    ("90695", "90691", "Eletricidade, gás, água e resíduos", "Electricity, gas, water and waste"),
    ("90694", "90691", "Construção", "Construction"),
    ("90696", "90707", "Serviços", "Services"),
    ("90697", "90696", "Comércio", "Trade"),
    ("90698", "90696", "Transporte, armazenagem e correio", "Transport, storage and mail"),
    ("90699", "90696", "Informação e comunicação", "Information and communication"),
    ("90700", "90696", "Atividades financeiras e seguros", "Financial and insurance activities"),
    ("90702", "90696", "Atividades imobiliárias", "Real estate"),
    ("90701", "90696", "Outras atividades de serviços", "Other services"),
    ("90703", "90696", "Adm., saúde e educação públicas", "Public administration, health and education"),
    ("90706", "90707", "Impostos líquidos sobre produtos", "Taxes on products, net"),
]


def load_br_gdp(spec: dict, opts: dict) -> dict:
    codes = [r[0] for r in BR_GDP]
    nom, ing1, st1 = sidra_values(1846, [585], "all", "11255", codes, SRC_TTL)
    vol, ing2, st2 = sidra_values(5932, [6561], "all", "11255", codes, SRC_TTL)
    n: dict[str, dict[str, float]] = {}
    g: dict[str, dict[str, float]] = {}
    for var, per, code, v in nom:
        if v is not None:
            n.setdefault(code, {})[sidra_quarter(per)] = v
    for var, per, code, v in vol:
        if v is not None:
            g.setdefault(code, {})[sidra_quarter(per)] = v
    allp = [p for s in list(n.values()) + list(g.values()) for p in s]
    if not allp:
        raise SourceError(SIDRA_SOURCE, "PIB (SIDRA 1846/5932) sem dados / GDP (SIDRA 1846/5932) returned no data")
    periods = E.period_range(min(allp), max(allp), "Q")
    s = {"nominal": {c: E.align(n.get(c, {}), periods, "Q") for c in codes},
         "rate:yoy": {c: E.align(g.get(c, {}), periods, "Q") for c in codes}}
    nodes = [node(c, p, L(pt, en), f"SIDRA:5932/{c}", tickers={"level": f"SIDRA:1846/{c}", "weight": f"SIDRA:1846/{c}"})
             for c, p, pt, en in BR_GDP]
    notes = [L("Aproximação do PersonalBB: contribuição = participação nominal no PIB 4 trimestres antes (SIDRA 1846) × "
               "crescimento real interanual (SIDRA 5932). Volumes encadeados não são aditivos: o resíduo mostra a diferença.",
               "PersonalBB approximation: contribution = nominal share of GDP four quarters earlier (SIDRA 1846) × real "
               "year-on-year growth (SIDRA 5932). Chain-linked volumes are not additive: the residual shows the gap.")]
    return {"family": "share", "freq": "Q", "periods": periods, "root": "90707", "nodes": nodes, "s": s,
            "lags": {"yoy": 4}, "unit_level": "BRL mn", "residual": True,
            **_meta(SIDRA_SOURCE, "o IBGE (Contas Nacionais Trimestrais, SIDRA)", "IBGE (quarterly national accounts, SIDRA)",
                    _oldest(ing1, ing2), st1 or st2, notes)}


# ------------------------------------------------------------------ US payrolls by supersector (BLS CES via FRED)

US_NFP = [  # FRED id, parent, pt, en
    ("PAYEMS", None, "Total não agrícola", "Total nonfarm"),
    ("USPRIV", "PAYEMS", "Setor privado", "Total private"),
    ("USGOOD", "USPRIV", "Produção de bens", "Goods-producing"),
    ("USMINE", "USGOOD", "Mineração e extração de madeira", "Mining and logging"),
    ("USCONS", "USGOOD", "Construção", "Construction"),
    ("MANEMP", "USGOOD", "Indústria de transformação", "Manufacturing"),
    ("CES0800000001", "USPRIV", "Serviços privados", "Private service-providing"),
    ("USTPU", "CES0800000001", "Comércio, transporte e utilidades", "Trade, transportation, and utilities"),
    ("USINFO", "CES0800000001", "Informação", "Information"),
    ("USFIRE", "CES0800000001", "Atividades financeiras", "Financial activities"),
    ("USPBS", "CES0800000001", "Serviços profissionais e empresariais", "Professional and business services"),
    ("USEHS", "CES0800000001", "Educação e saúde", "Education and health services"),
    ("USLAH", "CES0800000001", "Lazer e hospitalidade", "Leisure and hospitality"),
    ("USSERV", "CES0800000001", "Outros serviços", "Other services"),
    ("USGOVT", "PAYEMS", "Governo", "Government"),
]


def load_us_nfp(spec: dict, opts: dict) -> dict:
    ids = [r[0] for r in US_NFP]
    data, ingested, stale = fred.public_many(ids, "2000-01-01")
    if not data.get("PAYEMS"):
        raise SourceError("FRED", "PAYEMS sem observações / PAYEMS has no observations")
    periods = E.period_range(data["PAYEMS"][0][0], max(d for d, _ in data["PAYEMS"]), "M")
    nodes = [node(i, p, L(pt, en), f"FRED:{i}") for i, p, pt, en in US_NFP]
    s = {"level": {i: E.align(data.get(i) or [], periods, "M") for i in ids}}
    notes = [L("Emprego (milhares, dessazonalizado) da pesquisa CES da BLS. Variações por setor somam a variação do "
               "total; os dois últimos meses são preliminares.",
               "Employment (thousands, seasonally adjusted) from the BLS CES survey. Sector changes add up to the "
               "total change; the last two months are preliminary.")]
    return {"family": "levels", "freq": "M", "periods": periods, "root": "PAYEMS", "nodes": nodes, "s": s,
            "tr": {"chg": [1, 1, "chg"], "mom": [1, 1, "pct"], "yoy": [1, 12, "pct"]}, "unit_level": "thous.",
            "residual": False, **_meta("FRED", "a BLS (via FRED)", "the BLS (via FRED)", ingested, stale, notes)}


# ------------------------------------------------------------------ US consumer spend (public proxy / Second Measure)

SPEND_SECTORS = [  # NAICS code, parent, pt, en
    ("441", None, "Veículos e peças", "Motor Vehicle and Parts Dealers"),
    ("4411,4412", "441", "Concessionárias de veículos", "Automobile and Other Motor Vehicle Dealers"),
    ("4413", "441", "Autopeças, acessórios e pneus", "Automotive Parts, Accessories, and Tire Stores"),
    ("442", None, "Móveis e decoração", "Furniture and Home Furnishings Stores"),
    ("443", None, "Eletrônicos e eletrodomésticos", "Electronics and Appliance Stores"),
    ("444", None, "Materiais de construção e jardinagem", "Building Material and Garden Equipment and Supplies Dealers"),
    ("4441", "444", "Materiais de construção", "Building Material and Supplies Dealers"),
    ("445", None, "Alimentos e bebidas (lojas)", "Food and Beverage Stores"),
    ("4451", "445", "Supermercados e mercearias", "Grocery Stores"),
    ("4453", "445", "Lojas de bebidas alcoólicas", "Beer, Wine, and Liquor Stores"),
    ("446", None, "Saúde e cuidados pessoais", "Health and Personal Care Stores"),
    ("44611", "446", "Farmácias e drogarias", "Pharmacies and Drug Stores"),
    ("447", None, "Postos de combustível", "Gasoline Stations"),
    ("448", None, "Vestuário e acessórios", "Clothing and Clothing Accessories Stores"),
    ("4481", "448", "Lojas de roupas", "Clothing Stores"),
    ("4482", "448", "Lojas de calçados", "Shoe Stores"),
    ("451", None, "Artigos esportivos, hobby, música e livros", "Sporting Goods, Hobby, Musical Instrument, and Book Stores"),
    ("452", None, "Lojas de mercadorias em geral", "General Merchandise Stores"),
    ("4522", "452", "Lojas de departamento", "Department Stores"),
    ("4523", "452", "Outras lojas de mercadorias em geral", "Other General Merchandise Stores"),
    ("452311", "4523", "Clubes de atacado e hipermercados", "Warehouse Clubs and Supercenters"),
    ("452319", "4523", "Demais lojas de mercadorias em geral", "All Other General Merchandise Stores"),
    ("453", None, "Lojas diversas", "Miscellaneous Store Retailers"),
    ("454", None, "Varejo sem loja (online e outros)", "Nonstore Retailers"),
    ("4541", "454", "Comércio eletrônico e venda por correio", "Electronic Shopping and Mail-Order Houses"),
    ("722", None, "Restaurantes e bares", "Food Services and Drinking Places"),
]
SPEND_TR_M = {"mom": [1, 1, "pct"], "qoq": [3, 3, "pct"], "yoy": [1, 12, "pct"], "t3m": [3, 12, "pct"]}
SPEND_TR_D = {"wow": [7, 7, "pct"], "mom": [28, 28, "pct"], "qoq": [91, 91, "pct"], "yoy": [7, 364, "pct"],
              "t28d": [28, 364, "pct"], "t91d": [91, 364, "pct"]}
SM_MODULE = "secondmeasure"   # personalbb_worker.secondmeasure (ALTD session), optional
SM_START_DAYS = 3 * 366 + 455


def second_measure():
    """The PersonalBB Second Measure module when it exists and exposes spend_index(group_by, tier, start), else None."""
    name = f"{__package__}.{SM_MODULE}"
    try:
        spec = importlib.util.find_spec(name)
    except (ImportError, ValueError):
        spec = None
    if spec is None:
        return None
    try:
        mod = importlib.import_module(name)
    except Exception:  # noqa: BLE001 — a broken optional module must not break the public proxy
        return None
    return mod if callable(getattr(mod, "spend_index", None)) else None


def load_us_spend(spec: dict, opts: dict) -> dict:
    """The daily PersonalBB Second Measure index when that module is installed and has a feed, else the public monthly
    Census proxy. spend_index raises LookupError when no panel feed is imported (the agreed contract with ALTD); a
    KeyError / IndexError is a bug and propagates."""
    sm = second_measure()
    if sm is not None:
        group, tier = opts.get("group") or "sector", opts.get("tier") or None
        start = (date.today() - timedelta(days=SM_START_DAYS)).isoformat()
        try:
            d = sm.spend_index(group, tier, start)
        except LookupError as e:
            if isinstance(e, (KeyError, IndexError)):
                raise
            out = load_spend_monthly(opts.get("group") or "sector")
            out["notes"] = [L("PersonalBB Second Measure sem feed de painel importado: mostrando o proxy público mensal do Census.",
                              "PersonalBB Second Measure has no imported panel feed: showing the public monthly Census proxy.")] + out["notes"]
            return out
        return load_spend_daily(d, group)
    return load_spend_monthly(opts.get("group") or "sector")


def load_spend_monthly(group: str) -> dict:
    data, info = census_retail.levels()
    T = census_retail.TOTAL
    if not data.get(T):
        raise SourceError(census_retail.SOURCE, "varejo sem total / retail without the total")
    periods = E.period_range(min(data[T]), max(data[T]), "M")
    lv = {c: E.align(data.get(c, {}), periods, "M") for c in [T] + [r[0] for r in SPEND_SECTORS]}
    root = T
    nodes = [node(T, None, L("Gasto do consumidor (varejo e alimentação)", "Consumer Spend (retail and food services)"),
                  f"CENSUS:MRTS/{T}")]
    s = {"level": {T: lv[T]}}
    if group == "channel":
        nodes.append(node("ONLINE", T, L("Online (varejo sem loja, NAICS 454)", "Online (nonstore retailers, NAICS 454)"),
                          "CENSUS:MRTS/454", channel="online"))
        nodes.append(node("INSTORE", T, L("Lojas físicas (demais setores)", "In-store (all other sectors)"),
                          f"CENSUS:MRTS/{T}-454", channel="in-store"))
        s["level"]["ONLINE"] = lv["454"]
        s["level"]["INSTORE"] = [t - o if t is not None and o is not None else None for t, o in zip(lv[T], lv["454"])]
        for code, parent, pt, en in SPEND_SECTORS:
            if code == "454":
                continue
            par = parent if parent else "INSTORE"
            if parent == "454":
                par = "ONLINE"
            nodes.append(node(code, par, L(pt, en), f"CENSUS:MRTS/{code}", naics=code))
            s["level"][code] = lv[code]
    else:
        for code, parent, pt, en in SPEND_SECTORS:
            nodes.append(node(code, parent or T, L(pt, en), f"CENSUS:MRTS/{code}", naics=code,
                              channel="online" if code.startswith("454") else "in-store"))
            s["level"][code] = lv[code]
    notes = [L("Proxy público: vendas mensais do varejo e alimentação fora de casa do Census (MRTS/MARTS), sem ajuste "
               "sazonal, em US$ milhões — não são dados de transações com cartão. Pesos = participação de cada setor "
               "no total do período de comparação; no primeiro nível as contribuições somam exatamente o total. Alguns "
               "setores publicam só parte dos subsetores: ao abrir um deles, o resíduo mostra o restante.",
               "Public proxy: Census monthly retail and food services sales (MRTS/MARTS), not seasonally adjusted, US$ "
               "millions — not card-transaction data. Weights = each sector's share of the comparison window's total; "
               "top-level contributions add up exactly to the total. Some sectors publish only part of their "
               "sub-sectors: drilling into one, the residual row shows the rest."),
             L("3M/3M% = soma de 3 meses contra os 3 meses anteriores; T3M-YoY% = soma de 3 meses contra os mesmos 3 "
               "meses do ano anterior.",
               "3M/3M% = 3-month sum against the previous 3 months; T3M-YoY% = 3-month sum against the same 3 months a "
               "year earlier.")]
    if info.get("advance"):
        notes.append(L(f"{info['advance'][:7]}: estimativa antecipada (MARTS); subsetores sem estimativa antecipada ficam em branco.",
                       f"{info['advance'][:7]}: advance estimate (MARTS); sub-sectors without an advance estimate are blank."))
    return {"family": "levels", "freq": "M", "periods": periods, "root": root, "nodes": nodes, "s": s,
            "tr": SPEND_TR_M, "unit_level": "USD mn", "residual": True, "group": group, "advance": info.get("advance"),
            **_meta(census_retail.SOURCE, "o US Census Bureau (vendas mensais do varejo)", "the US Census Bureau (monthly retail trade)",
                    info.get("fetched_at"), info.get("stale"), notes)}


def load_spend_daily(d: dict, group: str) -> dict:
    """Panel of the Second Measure spend_index answer d. synthetic: true (the DEMO feed) is carried to the response, which
    the UI marks DEMO, with a note first: those numbers are never shown as real data."""
    raw_nodes = d.get("nodes") or []
    daily = d.get("daily") or {}
    roots = [n for n in raw_nodes if n.get("parent") in (None, "")]
    if not raw_nodes or len(roots) != 1:
        raise SourceError("PersonalBB Second Measure", "árvore de nós inválida / invalid node tree")
    dates = [r[0] for v in daily.values() for r in v]
    if not dates:
        raise SourceError("PersonalBB Second Measure", "sem dados diários / no daily data")
    periods = E.period_range(min(dates), max(dates), "D")
    nodes, s, prov = [], {"level": {}}, set()
    for n in raw_nodes:
        lab = n.get("label")
        lab = list(lab) if isinstance(lab, (list, tuple)) else L(str(lab or n["id"]), str(lab or n["id"]))
        nid = str(n["id"])
        nodes.append(node(nid, n.get("parent") or None, lab, f"SM:{nid}", naics=n.get("naics"), channel=n.get("channel")))
        rows = daily.get(n["id"]) or daily.get(nid) or []
        s["level"][nid] = E.align([(r[0], r[1]) for r in rows], periods, "D")
        prov.update(r[0][:10] for r in rows if len(r) > 2 and r[2])
    root = str(roots[0]["id"])
    nodes.sort(key=lambda x: x["id"] != root)
    notes = [L("Índice diário PersonalBB Second Measure (gasto sem ajuste sazonal). Janelas móveis: WoW = 7 dias contra "
               "os 7 anteriores; MoM = 28 contra 28; QoQ = 91 contra 91; YoY = 7 dias contra os mesmos 7 dias 364 dias "
               "antes; T28D/T91D-YoY = 28/91 dias contra 364 dias antes. Qualquer dia faltando na janela deixa o valor em "
               "branco. Contribuição = variação do nó ÷ total da janela de comparação (soma exatamente o total).",
               "PersonalBB Second Measure daily index (spend, not seasonally adjusted). Rolling windows: WoW = 7 days "
               "against the previous 7; MoM = 28 against 28; QoQ = 91 against 91; YoY = 7 days against the same 7 days "
               "364 days earlier; T28D/T91D-YoY = 28/91 days against 364 days earlier. Any missing day in a window "
               "blanks the value. Contribution = change of the node ÷ total of the comparison window (adds up exactly).")]
    synthetic = bool(d.get("synthetic"))
    feed_notes = []   # the module's own notes ({"pt", "en"}); with a synthetic feed they start with its DEMO warning
    for n in d.get("notes") or []:
        if isinstance(n, dict) and n.get("pt") and n.get("en"):
            feed_notes.append(L(str(n["pt"]), str(n["en"])))
        elif isinstance(n, (list, tuple)) and len(n) == 2:
            feed_notes.append(L(str(n[0]), str(n[1])))
    if synthetic and not feed_notes:
        feed_notes.append(L("DEMO: o único feed importado é sintético — estes números não são dados reais.",
                            "DEMO: the only imported feed is synthetic — these numbers are not real data."))
    notes = feed_notes + notes
    return {"family": "levels", "freq": "D", "synthetic": synthetic, "periods": periods, "root": root, "nodes": nodes, "s": s,
            "tr": SPEND_TR_D, "unit_level": "USD", "residual": False, "group": group,
            "tiers": d.get("tiers") or [], "tier": d.get("tier"),
            "provisional_from": min(prov) if prov else None, "title_override": d.get("title"),
            **_meta("PersonalBB Second Measure", d.get("source") or "transações de consumidores (PersonalBB Second Measure)",
                    d.get("source") or "consumer transactions (PersonalBB Second Measure)", d.get("ingested_at"),
                    d.get("stale"), notes)}


# ------------------------------------------------------------------ catalogue

DIMS_ALL = ["contribution", "growth", "level", "weight"]
DATASETS: dict[str, dict] = {}


def _ds(i, name, country, category, freq, transforms, default_transform, dims, source, heat, adj, loader, **kw):
    DATASETS[i] = {"id": i, "name": list(name), "country": country, "category": category, "freq": freq,
                   "transforms": transforms, "default_transform": default_transform, "dims": dims, "source": source,
                   "heat": heat, "adj": adj, "loader": loader, **kw}


_CPI_TR = ["mom", "yoy"]
_ds("BR.IPCA", ("IPCA Brasil", "Brazil IPCA"), "BR", "Prices", "M", _CPI_TR, "yoy", ["contribution", "growth", "weight"],
    "IBGE (SIDRA 7060/1419)", "inflation", "NSA", load_ipca)
_ds("BR.IPCA15", ("IPCA-15 Brasil", "Brazil IPCA-15"), "BR", "Prices", "M", _CPI_TR, "yoy", ["contribution", "growth", "weight"],
    "IBGE (SIDRA 7062/1705)", "inflation", "NSA", load_ipca)
_ds("BR.INPC", ("INPC Brasil", "Brazil INPC"), "BR", "Prices", "M", _CPI_TR, "yoy", ["contribution", "growth", "weight"],
    "IBGE (SIDRA 7063/1100)", "inflation", "NSA", load_ipca)
_ds("US.CPI", ("CPI EUA", "US CPI"), "US", "Prices", "M", _CPI_TR, "yoy", DIMS_ALL,
    "BLS (via FRED) + BLS relative importance", "inflation", "NSA", load_us_cpi)
for _id, _pt, _en in (("EA.HICP", "HICP zona do euro", "Euro Area HICP"), ("DE.HICP", "HICP Alemanha", "Germany HICP"),
                      ("FR.HICP", "HICP França", "France HICP"), ("IT.HICP", "HICP Itália", "Italy HICP"),
                      ("ES.HICP", "HICP Espanha", "Spain HICP")):
    _ds(_id, (_pt, _en), _id[:2] if _id[:2] != "EA" else "EU", "Prices", "M", _CPI_TR, "yoy", DIMS_ALL,
        "Eurostat (prc_hicp_minr, prc_hicp_iw" + (", prc_hicp_ctr)" if _id == "EA.HICP" else ")"), "inflation", "NSA", load_hicp)
_ds("GB.CPI", ("CPI Reino Unido", "UK CPI"), "GB", "Prices", "M", _CPI_TR, "yoy", DIMS_ALL, "ONS (MM23)", "inflation", "NSA", load_ons)
_ds("GB.CPIH", ("CPIH Reino Unido", "UK CPIH"), "GB", "Prices", "M", _CPI_TR, "yoy", DIMS_ALL, "ONS (MM23)", "inflation", "NSA", load_ons)
_ds("IN.CPI", ("IPC Índia", "India CPI"), "IN", "Prices", "M", _CPI_TR, "yoy", DIMS_ALL, "MOSPI (2012 base)", "inflation", "NSA",
    load_in_cpi, methods=["simple", "exact"], default_method="simple")
_ds("IN.CPI24", ("IPC Índia (base 2024)", "India CPI (2024 base)"), "IN", "Prices", "M", _CPI_TR, "yoy", DIMS_ALL,
    "MOSPI (2024 base)", "inflation", "NSA", load_in_cpi24)
_ds("JP.CPI", ("IPC Japão", "Japan CPI"), "JP", "Prices", "M", _CPI_TR, "yoy", DIMS_ALL, "Statistics Bureau of Japan",
    "inflation", "NSA", load_jp_cpi)
_ds("US.GDP", ("PIB real EUA", "US Real GDP"), "US", "Activity", "Q", ["saar"], "saar", ["contribution", "growth"],
    "BEA (via FRED)", "growth", "", load_us_gdp)
_ds("EA.GDP", ("PIB real zona do euro", "Euro Area Real GDP"), "EU", "Activity", "Q", ["qoq", "yoy"], "qoq",
    ["contribution", "growth"], "Eurostat (namq_10_gdp)", "growth", "SA", load_ea_gdp)
_ds("BR.GDP", ("PIB real Brasil (oferta)", "Brazil Real GDP (supply side)"), "BR", "Activity", "Q", ["yoy"], "yoy", DIMS_ALL,
    "IBGE (SIDRA 1846/5932)", "growth", "NSA", load_br_gdp)
_ds("US.NFP", ("Emprego não agrícola EUA", "US Nonfarm Payrolls"), "US", "Labor", "M", ["chg", "mom", "yoy"], "chg", DIMS_ALL,
    "BLS CES (via FRED)", "growth", "SA", load_us_nfp)
_ds("US.SPEND", ("Gasto do consumidor EUA", "US Consumer Spend"), "US", "Consumer", "M", ["mom", "qoq", "yoy", "t3m"], "t3m",
    DIMS_ALL, "US Census Bureau (MRTS/MARTS), public proxy", "growth", "NSA", load_us_spend, groups=["sector", "channel"],
    ttl=6 * 3600)


def catalogue() -> list[dict]:
    """The Browse list. US.SPEND switches to the daily Second Measure transforms when that module is present."""
    sm = second_measure() is not None
    out = []
    for d in DATASETS.values():
        row = {k: v for k, v in d.items() if k not in ("loader", "name", "ttl")}
        row["title"] = list(d["name"])
        if d["id"] == "US.SPEND" and sm:
            row.update(freq="D", transforms=list(SPEND_TR_D), default_transform="t91d",
                       source="PersonalBB Second Measure", title=["Gasto do consumidor EUA (PersonalBB Second Measure)",
                                                                  "US Consumer Spend (PersonalBB Second Measure)"])
        out.append(row)
    return out


def load(ds: str, opts: dict) -> dict:
    spec = DATASETS.get(ds)
    if spec is None:
        raise LookupError(f"conjunto desconhecido: {ds} / unknown dataset: {ds}")
    return spec["loader"](spec, opts)
