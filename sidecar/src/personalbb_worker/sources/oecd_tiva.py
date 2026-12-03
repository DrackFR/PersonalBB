"""OECD trade statistics for ECTR (keyless SDMX, CSV answers, checked live 2026-12-03).

TiVA (Trade in Value Added, 2026 edition, agency OECD.STI.PIE) is served ONLY by the "sti-public" host; on
sdmx.oecd.org/public/rest its dataflows are external-reference stubs and data queries answer HTTP 500:

  https://sdmx.oecd.org/sti-public/rest/data/OECD.STI.PIE,DSD_TIVA_IMGRVA@DF_IMGRVA,/IMGRVA.USA.CHN..<leaves>.USD.A
      ?startPeriod=2024&endPeriod=2024          (Accept: application/vnd.sdmx.data+csv; charset=utf-8)

  IMGRVA  MEASURE.IMPORTING_AREA.VALUE_ADDED_SOURCE_AREA.EXPORTING_AREA.EXPORTING_ACTIVITY.UNIT.FREQ
          value added from VALUE_ADDED_SOURCE_AREA embedded in IMPORTING_AREA's gross imports from EXPORTING_AREA of
          the products of EXPORTING_ACTIVITY
  EXGRVA  MEASURE.VALUE_ADDED_SOURCE_AREA.VALUE_ADDED_SOURCE_ACTIVITY.EXPORTING_AREA.EXPORTING_ACTIVITY.UNIT.FREQ
          the same, embedded in EXPORTING_AREA's gross exports to the world, with the source industry
  MAINLV  MEASURE.REF_AREA.ACTIVITY.COUNTERPART_AREA.UNIT.FREQ (EXGR, EXGR_DVA, EXGR_FVA … by partner)

Values are USD with UNIT_MULT=6 (USD million), years 1995, 2000, 2005, 2010, 2015, 2020-2024. 124 areas (83 economies,
13 rest-of-region codes, aggregates) and 80 ISIC Rev.4 activities: 50 leaves sum exactly to _T (checked on the live
cube, as are the aggregate → leaf sets in AGG below; the codelist's own parents are not reliable: C241_2431 and C16
point at C). IMGRVA: importer W answers 0 (aggregate importers mean extra-group imports), exporter aggregates are plain
sums (OECD + WXOECD = W exactly). EXGRVA: exporter aggregates are EXTRA-group exports (EU27_2020 7,343 against 13,698
for its members, W = 0; China's VA in C26 exports, 2024), so they are never summed with their members here.

The same module reads two OECD merchandise-trade flows of the public host for ECTR: DF_IMTS (monthly totals against
the world, seasonally adjusted and not, USD_EXC billion) and BIMTS HS2017 2-digit (balanced bilateral annual trade by
HS chapter, 1995-2024, USD million). The OECD allows about 20 queries a minute and 60 an hour per IP: calls are spaced
3 s apart under the same "OECD" source name as sources/oecd.py (one pacing, one breaker, one SOURCES switch), TiVA
data are cached 30 days keyed by the dataflow version (TiVA changes only with a new edition; the server itself sends
Cache-Control max-age=2592000), structures a week. Terms: OECD terms and conditions (CC BY 4.0 for most data).
"""

import csv
import io
import json
import re

from .. import net
from ..kvcache import cached
from ..net import SourceError, get_bytes

SOURCE = "OECD"
STI = "https://sdmx.oecd.org/sti-public/rest"
PUBLIC = "https://sdmx.oecd.org/public/rest"
AGENCY = "OECD.STI.PIE"
FLOWS = {"IMGRVA": "DSD_TIVA_IMGRVA@DF_IMGRVA", "EXGRVA": "DSD_TIVA_EXGRVA@DF_EXGRVA", "MAINLV": "DSD_TIVA_MAINLV@DF_MAINLV"}
IMTS_FLOW = "OECD.SDD.TPS,DSD_IMTS@DF_IMTS,"
BIMTS_FLOW = "OECD.SDD.TPS,DSD_BIMTS@DF_BIMTS_HS2017_2D,"
BIMTS_STRUCT = f"{PUBLIC}/dataflow/OECD.SDD.TPS/DSD_BIMTS@DF_BIMTS_HS2017_2D/latest?references=all"
PAGE = "https://data-explorer.oecd.org/vis?df[ds]=dsDisseminateFinalDMZ&df[id]=DSD_TIVA_IMGRVA%40DF_IMGRVA&df[ag]=OECD.STI.PIE"
IMTS_PAGE = "https://data-explorer.oecd.org/vis?df[ds]=dsDisseminateFinalDMZ&df[id]=DSD_IMTS%40DF_IMTS&df[ag]=OECD.SDD.TPS"
BIMTS_PAGE = "https://data-explorer.oecd.org/vis?df[ds]=dsDisseminateFinalDMZ&df[id]=DSD_BIMTS%40DF_BIMTS_HS2017_2D&df[ag]=OECD.SDD.TPS"
CSV_ACCEPT = "application/vnd.sdmx.data+csv; charset=utf-8"
STRUCT_ACCEPT = "application/vnd.sdmx.structure+json; charset=utf-8; version=1.0"
TTL = 30 * 86400
STRUCT_TTL = 7 * 86400
IMTS_TTL = 12 * 3600
net.MIN_INTERVAL.setdefault(SOURCE, 3.0)  # ≈20 queries a minute (shared with sources/oecd.py)

LEAVES = ("A01 A02 A03 B05 B06 B07 B08 B09 C10T12 C13T15 C16 C17_18 C19 C20 C21 C22 C23 C241_2431 C242_2432 C25 C26 C27 "
          "C28 C29 C301 C302T309 C31T33 D E F G H49 H50 H51 H52 H53 I J58T60 J61 J62_63 K L M N O P Q R S T").split()
GOODS = [k for k in LEAVES if k[0] in "ABC"]
SERVICES = [k for k in LEAVES if k[0] not in "ABC"]


def _span(a: str, b: str) -> list[str]:
    return LEAVES[LEAVES.index(a):LEAVES.index(b) + 1]


# aggregate activity → its leaves (each checked against the live 2024 cube: the leaves sum to the aggregate)
AGG = {
    "_T": list(LEAVES), "A": _span("A01", "A03"), "A01_02": ["A01", "A02"], "B": _span("B05", "B09"),
    "B05_06": ["B05", "B06"], "B07_08": ["B07", "B08"], "C": _span("C10T12", "C31T33"), "C16T18": ["C16", "C17_18"],
    "C19T23": _span("C19", "C23"), "C20_21": ["C20", "C21"], "C24": ["C241_2431", "C242_2432"],
    "C24_25": ["C241_2431", "C242_2432", "C25"], "C26_27": ["C26", "C27"], "C29_30": ["C29", "C301", "C302T309"],
    "C30": ["C301", "C302T309"], "D_E": ["D", "E"], "GTN": _span("G", "N"), "GTI": _span("G", "I"), "H": _span("H49", "H53"),
    "J": _span("J58T60", "J62_63"), "JTN": _span("J58T60", "N"), "M_N": ["M", "N"], "OTT": _span("O", "T"),
    "OTQ": ["O", "P", "Q"], "RTT": ["R", "S", "T"], "R_S": ["R", "S"], "BTE": _span("B05", "E"), "FTT": _span("F", "T"),
    "GTT": _span("G", "T"), "INFO": ["C26", "J58T60", "J61", "J62_63"],
}
AGG_PARENT = {"A": "_T", "B": "_T", "C": "_T", "D_E": "_T", "F": "_T", "GTN": "_T", "OTT": "_T", "A01_02": "A", "B05_06": "B",
              "B07_08": "B", "C16T18": "C", "C19T23": "C", "C20_21": "C19T23", "C24_25": "C", "C24": "C24_25", "C26_27": "C",
              "C29_30": "C", "C30": "C29_30", "GTI": "GTN", "H": "GTI", "JTN": "GTN", "J": "JTN", "M_N": "JTN", "OTQ": "OTT",
              "RTT": "OTT", "R_S": "RTT", "BTE": "_T", "FTT": "_T", "GTT": "_T", "INFO": "_T"}
# sections: the 7 aggregates that partition the 50 leaves (for the section-level EXGRVA cube)
SECTIONS = ("A", "B", "C", "D_E", "F", "GTN", "OTT")
SECTION_OF = {k: sec for sec in SECTIONS for k in (AGG.get(sec) or [sec])}
AREA_AGGREGATES = {"W", "OECD", "WXOECD", "APEC", "ASEAN", "EU27_2020", "EU28", "EU15", "EU28XEU15", "EA21", "G20", "MERCOSUR",
                   "NAFTA", "A", "A2", "A9", "E", "F", "F4", "F6", "O", "S", "S2", "S3", "S4", "S7", "S8", "D"}
EU27 = ("AUT BEL BGR HRV CYP CZE DNK EST FIN FRA DEU GRC HUN IRL ITA LVA LTU LUX MLT NLD POL PRT ROU SVK SVN ESP "
        "SWE").split()


def leaf_parent(code: str) -> str:
    """The smallest aggregate of AGG holding a leaf (the section: A, B, C, D_E, …), for trees."""
    best = "_T"
    for agg, ls in AGG.items():
        if code in ls and len(ls) < len(AGG[best]):
            best = agg
    return best


def leaves_of(code: str) -> list[str]:
    """Leaves under an activity code (a leaf is its own list); KeyError when unknown."""
    if code in LEAVES:
        return [code]
    return list(AGG[code])


# ------------------------------------------------------------------ CSV answers

def parse_csv(data: bytes) -> tuple[list[str], list[list[str]]]:
    """SDMX-CSV 1.0 answer → (header, rows). A body that is not SDMX-CSV raises SourceError (never parsed in part)."""
    text = data.decode("utf-8-sig", "replace")
    if not text.strip():
        return [], []
    rows = list(csv.reader(io.StringIO(text)))
    head = [h.strip() for h in rows[0]] if rows else []
    if "OBS_VALUE" not in head or "TIME_PERIOD" not in head:
        raise SourceError(SOURCE, "resposta não é SDMX-CSV (sem OBS_VALUE/TIME_PERIOD) / answer is not SDMX-CSV (no OBS_VALUE/TIME_PERIOD)")
    return head, [r for r in rows[1:] if len(r) >= len(head) - 1 and any(r)]


def to_mn(raw: str, mult: str | None) -> float | None:
    """OBS_VALUE scaled to millions with UNIT_MULT (6 = millions, 9 = billions); empty or NaN → None."""
    raw = (raw or "").strip()
    if not raw or raw.upper() == "NAN":
        return None
    try:
        v = float(raw)
    except ValueError:
        return None
    try:
        m = int(mult) if mult not in (None, "") else 6
    except ValueError:
        m = 6
    return v * (10 ** (m - 6))


def get_csv(url: str) -> tuple[list[str], list[list[str]]]:
    """One CSV query. 404 (NoRecordsFound) is an empty answer, 429 gets the OECD limit spelled out."""
    try:
        raw = get_bytes(url, SOURCE, timeout=120, headers={"Accept": CSV_ACCEPT, "Accept-Encoding": "gzip"})
    except SourceError as e:
        if e.status == 404:
            return [], []
        if e.status == 429:
            raise SourceError(SOURCE, "limite de consultas da OCDE atingido (≈20/min, 60/h) — tente mais tarde / OECD query limit "
                                      "reached (≈20/min, 60/h) — try again later", 429) from None
        raise
    return parse_csv(raw)


def rows_by(head: list[str], rows: list[list[str]], dims: list[str]):
    """Yield (tuple of dim values, TIME_PERIOD, value in millions) for every row. An empty answer yields nothing; a
    header without an expected dimension raises SourceError (format change), never a bare ValueError."""
    if not head:
        return
    gone = [d for d in dims if d not in head]
    if gone:
        raise SourceError(SOURCE, f"resposta sem as colunas {', '.join(gone)} / answer without the columns {', '.join(gone)}")
    ix = [head.index(d) for d in dims]
    it, iv = head.index("TIME_PERIOD"), head.index("OBS_VALUE")
    im = head.index("UNIT_MULT") if "UNIT_MULT" in head else None
    for r in rows:
        if len(r) <= max(ix + [it, iv]):
            continue
        yield tuple(r[i].strip() for i in ix), r[it].strip(), to_mn(r[iv], r[im] if im is not None and im < len(r) else None)


def _data_url(flow: str, key: str, start=None, end=None) -> str:
    q = []
    if start is not None:
        q.append(f"startPeriod={start}")
    if end is not None:
        q.append(f"endPeriod={end}")
    return f"{STI}/data/{AGENCY},{FLOWS[flow]},/{key}" + (f"?{'&'.join(q)}" if q else "")


# ------------------------------------------------------------------ structure (labels, allowed codes, version)

def parse_structure(msg: dict) -> dict:
    """TiVA structure answer → {version, areas {code: {label, parent}}, activities {code: label}, area_order, time}."""
    d = (msg or {}).get("data") or {}
    flows = d.get("dataflows") or []
    if not flows:
        raise SourceError(SOURCE, "estrutura TiVA sem dataflow / TiVA structure without a dataflow")
    cls = {c.get("id"): c for c in d.get("codelists") or []}
    allowed, time_range = {}, None
    for cc in d.get("contentConstraints") or []:
        for reg in cc.get("cubeRegions") or []:
            for kv in reg.get("keyValues") or []:
                if kv.get("values") and (cc.get("type") == "Allowed" or kv["id"] not in allowed):
                    allowed[kv["id"]] = list(kv["values"])
                if kv.get("id") == "TIME_PERIOD" and kv.get("timeRange"):
                    tr = kv["timeRange"]
                    time_range = [str((tr.get("startPeriod") or {}).get("period", ""))[:4], str((tr.get("endPeriod") or {}).get("period", ""))[:4]]
    area_cl = {c["id"]: c for c in (cls.get("CL_AREA") or {}).get("codes") or []}
    act_cl = {c["id"]: c for c in (cls.get("CL_ACTIVITY_ISIC4") or {}).get("codes") or []}
    area_codes = allowed.get("IMPORTING_AREA") or allowed.get("EXPORTING_AREA") or list(area_cl)
    act_codes = allowed.get("EXPORTING_ACTIVITY") or list(act_cl)
    if not area_codes or not act_codes:
        raise SourceError(SOURCE, "estrutura TiVA sem áreas/atividades / TiVA structure without areas/activities")
    areas = {c: {"label": (area_cl.get(c) or {}).get("name") or c, "parent": (area_cl.get(c) or {}).get("parent")} for c in area_codes}
    acts = {c: (act_cl.get(c) or {}).get("name") or c for c in act_codes}
    return {"version": str(flows[0].get("version") or ""), "name": flows[0].get("name") or "", "areas": areas,
            "area_order": list(area_codes), "activities": acts, "time": time_range}


def structure() -> tuple[dict, str, bool]:
    def fetch():
        raw = get_bytes(f"{STI}/dataflow/{AGENCY}/{FLOWS['IMGRVA']}/latest?references=all", SOURCE, timeout=90,
                        headers={"Accept": STRUCT_ACCEPT, "Accept-Encoding": "gzip"})
        try:
            msg = json.loads(raw.decode("utf-8"))
        except ValueError:
            raise SourceError(SOURCE, "estrutura TiVA não é JSON / TiVA structure is not JSON") from None
        return parse_structure(msg)
    return cached("ectr:tiva:struct:v1", STRUCT_TTL, fetch)


def version() -> str:
    return structure()[0].get("version") or "0"


def years() -> list[int]:
    """Years the edition publishes (one small probe series: US imports of China's value added, all years)."""
    ver = version()

    def fetch():
        head, rows = get_csv(_data_url("IMGRVA", "IMGRVA.USA.CHN.W._T.USD.A"))
        got = sorted({int(p[:4]) for _, p, v in rows_by(head, rows, []) if v is not None and p[:4].isdigit()})
        if not got:
            raise SourceError(SOURCE, "TiVA: sem anos publicados / TiVA: no published years")
        return got
    return cached(f"ectr:tiva:years:v{ver}", TTL, fetch)[0]


# ------------------------------------------------------------------ cubes

def cube(measure: str, importer: str, va: str, exporter: str, year: int) -> tuple[dict, str, bool]:
    """{area: [value per LEAVES]} for the one free area dimension ("" in va or exporter), USD million.

    measure IMGRVA: value added from `va` embedded in `importer`'s imports from `exporter`, by exporting leaf industry.
    measure EXGRVA: the same in `exporter`'s gross exports to the world (importer ignored), source industry = total."""
    if (va == "") == (exporter == ""):
        raise ValueError("cubo TiVA: exatamente uma dimensão livre (va ou exporter) / TiVA cube: exactly one free dimension (va or exporter)")
    leaves = "+".join(LEAVES)
    if measure == "IMGRVA":
        key = f"IMGRVA.{importer}.{va}.{exporter}.{leaves}.USD.A"
        free = "VALUE_ADDED_SOURCE_AREA" if va == "" else "EXPORTING_AREA"
    elif measure == "EXGRVA":
        key = f"EXGRVA.{va}._T.{exporter}.{leaves}.USD.A"
        free = "VALUE_ADDED_SOURCE_AREA" if va == "" else "EXPORTING_AREA"
    else:
        raise ValueError(f"medida TiVA desconhecida: {measure} / unknown TiVA measure: {measure}")
    ver = version()
    idx = {k: i for i, k in enumerate(LEAVES)}
    act_dim = "EXPORTING_ACTIVITY"

    def fetch():
        head, rows = get_csv(_data_url(measure, key, year, year))
        out: dict[str, list] = {}
        for (area, act), period, v in rows_by(head, rows, [free, act_dim]):
            if period[:4] != str(year) or act not in idx:
                continue
            out.setdefault(area, [None] * len(LEAVES))[idx[act]] = None if v is None else round(v, 4)
        return {"leaves": list(LEAVES), "areas": out, "rows": len(rows)}
    who = f"{importer if measure == 'IMGRVA' else 'W'}:{va or '*'}:{exporter or '*'}"
    return cached(f"ectr:tiva:v{ver}:{measure}:{who}:{year}", TTL, fetch)


def split(va: str, exporters: list[str], kleaves: list[str], year: int, free_va: list[str] | None = None) -> tuple[dict, str, bool]:
    """EXGRVA by value-added SOURCE industry: {area: {k: [value per LEAVES of s]}} (USD million).

    With `free_va` None: va fixed, one row per exporter in `exporters` (include "W" for the residual "Other").
    With `free_va` a list: exporter = exporters[0] fixed, one row per value-added source area in free_va."""
    ver = version()
    ks = "+".join(kleaves)
    ss = "+".join(LEAVES)
    if free_va is None:
        key = f"EXGRVA.{va}.{ss}.{'+'.join(exporters)}.{ks}.USD.A"
        free = "EXPORTING_AREA"
        tag = f"{va}:{'+'.join(sorted(exporters))}"
    else:
        key = f"EXGRVA.{'+'.join(free_va)}.{ss}.{exporters[0]}.{ks}.USD.A"
        free = "VALUE_ADDED_SOURCE_AREA"
        tag = f"{'+'.join(sorted(free_va))}:{exporters[0]}"
    idx = {k: i for i, k in enumerate(LEAVES)}
    kset = set(kleaves)

    def fetch():
        head, rows = get_csv(_data_url("EXGRVA", key, year, year))
        out: dict[str, dict[str, list]] = {}
        for (area, s, k), period, v in rows_by(head, rows, [free, "VALUE_ADDED_SOURCE_ACTIVITY", "EXPORTING_ACTIVITY"]):
            if period[:4] != str(year) or s not in idx or k not in kset:
                continue
            out.setdefault(area, {}).setdefault(k, [None] * len(LEAVES))[idx[s]] = None if v is None else round(v, 4)
        return {"leaves": list(LEAVES), "areas": out, "rows": len(rows)}
    kid = _kset_id(kleaves)
    return cached(f"ectr:tiva:v{ver}:EXGRVA-S:{tag}:{kid}:{year}", TTL, fetch)


def _kset_id(kleaves: list[str]) -> str:
    s = set(kleaves)
    if s == set(LEAVES):
        return "ALL"
    if s == set(GOODS):
        return "GOODS"
    if s == set(SERVICES):
        return "SERVICES"
    return "+".join(k for k in LEAVES if k in s)


def split_sections(va: str, sections: list[str], year: int) -> tuple[dict, str, bool]:
    """EXGRVA by value-added SOURCE leaf for EVERY exporter at section level (A, B, C, D_E, F, GTN, OTT):
    {exporter: {section: [value per LEAVES of s]}} (USD million). Independent of the importer, so one cached cube per
    value-added country, year and set of sections serves every view (≈124 × 50 rows per section)."""
    ver = version()
    secs = [x for x in SECTIONS if x in set(sections)]
    key = f"EXGRVA.{va}.{'+'.join(LEAVES)}..{'+'.join(secs)}.USD.A"
    idx = {k: i for i, k in enumerate(LEAVES)}
    sset = set(secs)

    def fetch():
        head, rows = get_csv(_data_url("EXGRVA", key, year, year))
        out: dict[str, dict[str, list]] = {}
        for (area, s, k), period, v in rows_by(head, rows, ["EXPORTING_AREA", "VALUE_ADDED_SOURCE_ACTIVITY", "EXPORTING_ACTIVITY"]):
            if period[:4] != str(year) or s not in idx or k not in sset or area in AREA_AGGREGATES:
                continue
            out.setdefault(area, {}).setdefault(k, [None] * len(LEAVES))[idx[s]] = None if v is None else round(v, 4)
        return {"leaves": list(LEAVES), "areas": out, "rows": len(rows)}
    return cached(f"ectr:tiva:v{ver}:EXGRVA-SEC:{va}:{'+'.join(secs)}:{year}", TTL, fetch)


def mainlv(measures: list[str], areas: list[str], activities: list[str], partner: str, year: int) -> tuple[dict, str, bool]:
    """MAINLV principal indicators: {measure: {area: {activity: value}}} (USD million) for one counterpart area."""
    ver = version()
    key = f"{'+'.join(measures)}.{'+'.join(areas)}.{'+'.join(activities)}.{partner}.USD.A"

    def fetch():
        head, rows = get_csv(_data_url("MAINLV", key, year, year))
        out: dict = {}
        for (m, a, act), period, v in rows_by(head, rows, ["MEASURE", "REF_AREA", "ACTIVITY"]):
            if period[:4] == str(year) and v is not None:
                out.setdefault(m, {}).setdefault(a, {})[act] = round(v, 4)
        return out
    return cached(f"ectr:tiva:v{ver}:MAINLV:{key}:{year}", TTL, fetch)


# ------------------------------------------------------------------ merchandise trade (public host)

def imts_totals(areas: list[str], start: str) -> tuple[dict, str, bool]:
    """DF_IMTS monthly goods exports/imports against the world: {area: {"X"|"M": {"Y"|"N": {"YYYY-MM": USD mn}}}}.
    Y = seasonally adjusted, N = not adjusted. Areas the flow does not cover are simply absent (51 areas)."""
    key = f"{'+'.join(areas)}.W.X+M.C.M.USD_EXC.Y+N.N"

    def fetch():
        head, rows = get_csv(f"{PUBLIC}/data/{IMTS_FLOW}/{key}?startPeriod={start}")
        out: dict = {}
        for (a, f, adj), period, v in rows_by(head, rows, ["REF_AREA", "TRADE_FLOW", "ADJUSTMENT"]):
            if v is not None and re.fullmatch(r"\d{4}-\d{2}", period):
                out.setdefault(a, {}).setdefault(f, {}).setdefault(adj, {})[period] = round(v, 3)
        return out
    return cached(f"ectr:imts:{key}:{start}", IMTS_TTL, fetch)


def bimts(country: str, flow: str, year: int) -> tuple[dict, str, bool]:
    """BIMTS HS2 × partner for one country, flow and year: {hs: {partner: USD mn}} (balanced values, ADJUSTMENT=B).
    flow "X": the country's exports (REF_AREA = country); "M": every exporter's exports to it (COUNTERPART = country)."""
    key = f"{country}..X.C._Z..A.USD_EXC.B" if flow == "X" else f".{country}.X.C._Z..A.USD_EXC.B"
    side = "COUNTERPART_AREA" if flow == "X" else "REF_AREA"

    def fetch():
        head, rows = get_csv(f"{PUBLIC}/data/{BIMTS_FLOW}/{key}?startPeriod={year}&endPeriod={year}")
        out: dict = {}
        for (p, hs), period, v in rows_by(head, rows, [side, "PRODUCT_HS"]):
            if period[:4] == str(year) and v:
                out.setdefault(hs, {})[p] = round(v, 4)
        return out
    return cached(f"ectr:bimts:v1:{country}:{flow}:{year}", TTL, fetch)


def bimts_totals(country: str, flow: str, start: int) -> tuple[dict, str, bool]:
    """BIMTS all-products totals by partner and year: {year: {partner: USD mn}}."""
    key = f"{country}..X.C._Z._T.A.USD_EXC.B" if flow == "X" else f".{country}.X.C._Z._T.A.USD_EXC.B"
    side = "COUNTERPART_AREA" if flow == "X" else "REF_AREA"

    def fetch():
        head, rows = get_csv(f"{PUBLIC}/data/{BIMTS_FLOW}/{key}?startPeriod={start}")
        out: dict = {}
        for (p,), period, v in rows_by(head, rows, [side]):
            if v and period[:4].isdigit():
                out.setdefault(period[:4], {})[p] = round(v, 4)
        return out
    return cached(f"ectr:bimts:v1:T:{country}:{flow}:{start}", TTL, fetch)


def bimts_labels() -> tuple[dict, str, bool]:
    """{"hs": {code: label}, "areas": {code: label}, "time": [first, last]} from the BIMTS HS2 structure (weekly)."""
    def fetch():
        raw = get_bytes(BIMTS_STRUCT, SOURCE, timeout=90, headers={"Accept": STRUCT_ACCEPT, "Accept-Encoding": "gzip"})
        try:
            d = (json.loads(raw.decode("utf-8")).get("data") or {})
        except ValueError:
            raise SourceError(SOURCE, "estrutura BIMTS não é JSON / BIMTS structure is not JSON") from None
        hs, areas, time_range = {}, {}, None
        for c in d.get("codelists") or []:
            if c.get("id") == "CL_PRODUCT_HS2017":
                hs = {x["id"]: x.get("name") or x["id"] for x in c.get("codes") or [] if x.get("id") == "_T" or len(x.get("id", "")) == 7}
            elif c.get("id") == "CL_AREA":
                for x in c.get("codes") or []:
                    areas.setdefault(x["id"], x.get("name") or x["id"])
        for cc in d.get("contentConstraints") or []:
            for reg in cc.get("cubeRegions") or []:
                for kv in reg.get("keyValues") or []:
                    if kv.get("id") == "TIME_PERIOD" and kv.get("timeRange"):
                        tr = kv["timeRange"]
                        time_range = [str((tr.get("startPeriod") or {}).get("period", ""))[:4], str((tr.get("endPeriod") or {}).get("period", ""))[:4]]
        if not hs:
            raise SourceError(SOURCE, "estrutura BIMTS sem capítulos HS / BIMTS structure without HS chapters")
        return {"hs": hs, "areas": areas, "time": time_range}
    return cached("ectr:bimts:struct:v1", STRUCT_TTL, fetch)


def test() -> str:
    head, rows = get_csv(_data_url("IMGRVA", "IMGRVA.USA.CHN.W._T.USD.A"))
    got = sorted((p, v) for _, p, v in rows_by(head, rows, []) if v is not None)
    if not got:
        raise SourceError(SOURCE, "TiVA sem observações / TiVA without observations")
    return f"VA chinês nas importações dos EUA {got[-1][0]}: US$ {got[-1][1]:,.0f} mi"
