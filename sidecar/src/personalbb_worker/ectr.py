"""ECTR: trade — latest, historical flows, concentration, value-added flows and sectors (PersonalBB Economics Trade).

Every route is public economic data (no personal input) and answers in USD million unless it says otherwise.

  /api/econ/trade/meta           areas, industries, display groups, years per dataset
  /api/econ/trade/va             Value Added – Flows: N-column Sankey from OECD TiVA IMGRVA (EXGRVA for the sector split)
  /api/econ/trade/vasectors      Value Added – Sectors: value added by source industry × exporting industry, DVA/FVA
  /api/econ/trade/latest         latest month: totals (OECD DF_IMTS, SA), MoM, YoY, YTD, top partners (Census / Comex
                                 Stat / IMF IMTS)
  /api/econ/trade/history        IMF IMTS reporter × partner series (annual / quarterly / monthly) + partner ranking
  /api/econ/trade/concentration  HHI and top-N shares by partner (OECD BIMTS or IMF IMTS) or by HS2 chapter (BIMTS)

Heavy first loads run in a background thread: a route waits up to WAIT seconds, then answers
{"status": "loading", "retry_ms": …} and the UI asks again (the thread keeps filling the caches). Answers that finished
are kept KEEP seconds in memory; the source caches (kv namespace "ectr") keep the data 12 h to 30 days.
Method, formulas and limits: docs/econ-ectr.md.
"""

import re
import threading
import time
from datetime import date

from . import dsetgeo
from .kvcache import cached
from .net import SourceError, now_iso, post_json
from .sources import census_trade as census
from .sources import comexdest, comexstat
from .sources import imf_imts as imf
from .sources import oecd_tiva as tiva

WAIT = 8.0         # seconds a request waits for its background build before answering "loading"
KEEP = 300.0       # a finished answer is served from memory this long
RETRY_AFTER = 60.0  # a build that failed on a source is not retried before this
MAX_TOP = 15
UNIT = "USD mn"
BRAND = "Computed by PersonalBB using data from"
BRAND_PT = "Calculado pelo PersonalBB com dados de"

# ------------------------------------------------------------------ labels

# short names for the Sankey and titles (en, pt); other economies use dsetgeo names, then the OECD label
SHORT = {
    "USA": ("US", "EUA"), "CHN": ("China", "China"), "GBR": ("UK", "Reino Unido"), "KOR": ("Korea", "Coreia do Sul"),
    "EU27_2020": ("EU27", "UE27"), "W": ("World", "Mundo"), "TWN": ("Chinese Taipei", "Taipé Chinesa"),
    "HKG": ("Hong Kong", "Hong Kong"), "RUS": ("Russia", "Rússia"), "VNM": ("Vietnam", "Vietnã"), "LAO": ("Laos", "Laos"),
    "COD": ("DR Congo", "RD Congo"), "BRN": ("Brunei", "Brunei"), "TUR": ("Türkiye", "Turquia"),
    "SVK": ("Slovakia", "Eslováquia"), "CZE": ("Czechia", "Tchéquia"), "CIV": ("Côte d'Ivoire", "Costa do Marfim"),
    "WXD": ("Rest of the World", "Resto do mundo"), "WXOECD": ("Non-OECD", "Não OCDE"), "OECD": ("OECD", "OCDE"),
    "EU28": ("EU28", "UE28"), "EU15": ("EU15", "UE15"), "EU28XEU15": ("EU28 ex-EU15", "UE28 exceto UE15"),
    "EA21": ("Euro Area", "Zona do euro"), "G20": ("G20", "G20"), "APEC": ("APEC", "APEC"), "ASEAN": ("ASEAN", "ASEAN"),
    "MERCOSUR": ("Mercosur", "Mercosul"), "NAFTA": ("NAFTA", "NAFTA"), "A": ("Americas", "Américas"),
    "A2": ("Northern America", "América do Norte"), "A9": ("Latin America & Caribbean", "América Latina e Caribe"),
    "E": ("Europe", "Europa"), "F": ("Africa", "África"), "F4": ("Northern Africa", "Norte da África"),
    "F6": ("Sub-Saharan Africa", "África Subsaariana"), "O": ("Oceania", "Oceania"), "S": ("Asia", "Ásia"),
    "S2": ("Eastern Asia", "Ásia Oriental"), "S3": ("Western Asia", "Ásia Ocidental"), "S4": ("Central Asia", "Ásia Central"),
    "S7": ("Southern Asia", "Sul da Ásia"), "S8": ("South-eastern Asia", "Sudeste Asiático"), "D": ("Domestic", "Doméstico"),
    "A2_X": ("Northern America n.e.s.", "América do Norte n.e."), "A7_X": ("South America n.e.s.", "América do Sul n.e."),
    "A9_X": ("Latin America n.e.s.", "América Latina n.e."), "E_O": ("Other Europe", "Outros da Europa"),
    "F4_X": ("Northern Africa n.e.s.", "Norte da África n.e."), "F6_X": ("Sub-Saharan Africa n.e.s.", "África Subsaariana n.e."),
    "O_O": ("Other Oceania", "Outros da Oceania"), "S2_X": ("Eastern Asia n.e.s.", "Ásia Oriental n.e."),
    "S3_X": ("Western Asia n.e.s.", "Ásia Ocidental n.e."), "S4_X": ("Central Asia n.e.s.", "Ásia Central n.e."),
    "S7_X": ("Southern Asia n.e.s.", "Sul da Ásia n.e."), "S8_X": ("South-eastern Asia n.e.s.", "Sudeste Asiático n.e."),
    "G001": ("World", "Mundo"), "G998": ("European Union", "União Europeia"), "ALL": ("All", "Todos"),
    "OTHER": ("Other", "Outros"),
}
REST_OF_REGION = {"A2_X", "A7_X", "A9_X", "E_O", "F4_X", "F6_X", "O_O", "S2_X", "S3_X", "S4_X", "S7_X", "S8_X", "WXD"}

# display groups of the 50 TiVA leaf industries (Sankey "Exporting Industry" / "Value Added Industry")
GROUPS = [
    ("AGRI", "Agriculture & Fishing", "Agropecuária e pesca", ["A01", "A02", "A03"]),
    ("MINE", "Mining & Energy", "Mineração e energia", ["B05", "B06", "B07", "B08", "B09"]),
    ("FOOD", "Food Products", "Alimentos e bebidas", ["C10T12"]),
    ("TEXT", "Textile Products", "Têxteis e vestuário", ["C13T15"]),
    ("WOOD", "Wood & Paper", "Madeira e papel", ["C16", "C17_18"]),
    ("PETR", "Refined Petroleum", "Derivados de petróleo", ["C19"]),
    ("CHEM", "Chemicals & Pharma", "Químicos e farmacêuticos", ["C20", "C21"]),
    ("PLAS", "Plastics & Minerals", "Plásticos e minerais não metálicos", ["C22", "C23"]),
    ("METL", "Metals", "Metais e produtos de metal", ["C241_2431", "C242_2432", "C25"]),
    ("ELEC", "Electrical Equipment", "Equipamentos elétricos e eletrônicos", ["C26", "C27"]),
    ("MACH", "Other Machinery", "Outras máquinas", ["C28"]),
    ("TRAN", "Transport Equipment", "Equipamentos de transporte", ["C29", "C301", "C302T309"]),
    ("OMAN", "Other Manufacturing", "Outras manufaturas", ["C31T33"]),
    ("UTIL", "Utilities", "Energia elétrica, água e resíduos", ["D", "E"]),
    ("CONS", "Construction", "Construção", ["F"]),
    ("TRAD", "Wholesale & Retail", "Comércio", ["G"]),
    ("TRSP", "Transport & Storage", "Transporte e armazenagem", ["H49", "H50", "H51", "H52", "H53"]),
    ("INFO", "Information & Communication", "Informação e comunicação", ["J58T60", "J61", "J62_63"]),
    ("FINA", "Finance & Insurance", "Finanças e seguros", ["K"]),
    ("BUSI", "Business Services", "Serviços às empresas", ["L", "M", "N"]),
    ("OSVC", "Other Services", "Outros serviços", ["I", "O", "P", "Q", "R", "S", "T"]),
]
GROUP_OF = {k: g[0] for g in GROUPS for k in g[3]}
GROUP_LABEL = {g[0]: (g[1], g[2]) for g in GROUPS}
BROAD = [("AGR", "Agriculture", "Agropecuária", "A"), ("MIN", "Mining", "Mineração", "B"),
         ("MAN", "Manufacturing", "Indústria de transformação", "C"), ("UTL", "Utilities", "Utilidades", "DE"),
         ("CON", "Construction", "Construção", "F"), ("SRV", "Services", "Serviços", "GHIJKLMNOPQRST")]
BROAD_LABEL = {b[0]: (b[1], b[2]) for b in BROAD}


def broad_of(leaf: str) -> str:
    return next(b[0] for b in BROAD if leaf[0] in b[3])


LEAF_SHORT = {
    "A01": ("Crop & Animal Production", "Agricultura e pecuária"), "A02": ("Forestry", "Silvicultura"),
    "A03": ("Fishing & Aquaculture", "Pesca e aquicultura"), "B05": ("Coal Mining", "Carvão mineral"),
    "B06": ("Crude Oil & Natural Gas", "Petróleo e gás natural"), "B07": ("Metal Ores", "Minerais metálicos"),
    "B08": ("Other Mining", "Outros minerais"), "B09": ("Mining Support Services", "Apoio à mineração"),
    "C10T12": ("Food, Beverages & Tobacco", "Alimentos, bebidas e fumo"),
    "C13T15": ("Textiles, Apparel & Leather", "Têxteis, vestuário e couro"), "C16": ("Wood Products", "Produtos de madeira"),
    "C17_18": ("Paper & Printing", "Papel e impressão"), "C19": ("Coke & Refined Petroleum", "Coque e refino de petróleo"),
    "C20": ("Chemicals", "Químicos"), "C21": ("Pharmaceuticals", "Farmacêuticos"), "C22": ("Rubber & Plastics", "Borracha e plástico"),
    "C23": ("Non-metallic Minerals", "Minerais não metálicos"), "C241_2431": ("Iron & Steel", "Siderurgia"),
    "C242_2432": ("Non-ferrous Metals", "Metais não ferrosos"), "C25": ("Fabricated Metal Products", "Produtos de metal"),
    "C26": ("Computers & Electronics", "Informática e eletrônicos"), "C27": ("Electrical Equipment", "Material elétrico"),
    "C28": ("Machinery n.e.c.", "Máquinas e equipamentos"), "C29": ("Motor Vehicles", "Veículos automotores"),
    "C301": ("Ships & Boats", "Navios e embarcações"),
    "C302T309": ("Aircraft, Rail & Other Transport", "Aeronaves, ferroviário e outros"),
    "C31T33": ("Furniture & Other Manufacturing", "Móveis e outras manufaturas"), "D": ("Electricity & Gas", "Eletricidade e gás"),
    "E": ("Water & Waste", "Água e resíduos"), "F": ("Construction", "Construção"),
    "G": ("Wholesale & Retail Trade", "Comércio atacadista e varejista"), "H49": ("Land Transport", "Transporte terrestre"),
    "H50": ("Water Transport", "Transporte aquaviário"), "H51": ("Air Transport", "Transporte aéreo"),
    "H52": ("Warehousing", "Armazenagem"), "H53": ("Postal & Courier", "Correios e entregas"),
    "I": ("Accommodation & Food Services", "Alojamento e alimentação"), "J58T60": ("Publishing & Broadcasting", "Edição e radiodifusão"),
    "J61": ("Telecommunications", "Telecomunicações"), "J62_63": ("IT Services", "Serviços de TI"),
    "K": ("Finance & Insurance", "Finanças e seguros"), "L": ("Real Estate", "Imobiliário"),
    "M": ("Professional Services", "Serviços profissionais"), "N": ("Administrative Services", "Serviços administrativos"),
    "O": ("Public Administration", "Administração pública"), "P": ("Education", "Educação"),
    "Q": ("Health & Social Work", "Saúde e assistência social"), "R": ("Arts & Entertainment", "Artes e entretenimento"),
    "S": ("Other Services", "Outros serviços"), "T": ("Household Activities", "Serviços domésticos"),
}
AGG_SHORT = {
    "_T": ("Goods and Services", "bens e serviços"), "A": ("Agricultural Goods", "bens agropecuários"),
    "B": ("Mining Products", "produtos da mineração"), "C": ("Manufactures", "manufaturados"),
    "C26_27": ("Electronics & Electrical Equipment", "eletrônicos e material elétrico"),
    "C29_30": ("Transport Equipment", "equipamentos de transporte"), "C20_21": ("Chemicals & Pharmaceuticals", "químicos e farmacêuticos"),
    "C24": ("Basic Metals", "metais básicos"), "C24_25": ("Metals & Metal Products", "metais e produtos de metal"),
    "D_E": ("Utilities", "utilidades"), "GTN": ("Business Services", "serviços empresariais"), "FTT": ("Services", "serviços"),
    "INFO": ("Information Industries", "indústrias da informação"), "BTE": ("Industry (ex. Construction)", "indústria (exceto construção)"),
}
SECTOR_PHRASE = {"GOODS": ("Goods", "de bens"), "SERVICES": ("Services", "de serviços"), "A": ("Agriculture", "agropecuário"),
                 "B": ("Mining", "de mineração"), "C": ("Manufacturing", "manufatureiro"), "D_E": ("Utilities", "de utilidades"),
                 "F": ("Construction", "de construção"), "GTN": ("Business Services", "de serviços empresariais"),
                 "FTT": ("Services", "de serviços")}
INDUSTRY_PHRASE = {"GOODS": ("All Goods", "todos os bens"), "ALL": ("Goods and Services", "bens e serviços"),
                   "SERVICES": ("Services", "serviços")}

COLS = ["va", "vasec", "vaind", "exp", "ind", "expsec", "imp"]
COL_LABEL = {"va": ("Value Added Country", "País do valor adicionado"), "vasec": ("Value Added Sector", "Setor do valor adicionado"),
             "vaind": ("Value Added Industry", "Indústria do valor adicionado"), "exp": ("Exporter", "Exportador"),
             "ind": ("Exporting Industry", "Indústria exportadora"), "expsec": ("Export Sector", "Setor exportador"),
             "imp": ("Importer", "Importador")}


def _geo(iso3: str) -> dict | None:
    iso2 = dsetgeo.BY_ISO3.get(iso3)
    return dsetgeo.COUNTRIES.get(iso2) if iso2 else None


def area_label(code: str, fallback: str | None = None) -> tuple[str, str]:
    """(en, pt) short name of an area code (TiVA, IMF, BIMTS or ISO3)."""
    if code in SHORT:
        return SHORT[code]
    g = _geo(code)
    if g:
        return g["en"], g["pt"]
    name = fallback or code
    return name, name


def leaf_label(code: str, oecd: dict | None = None) -> tuple[str, str]:
    if code in LEAF_SHORT:
        return LEAF_SHORT[code]
    if code in AGG_SHORT:
        return AGG_SHORT[code]
    name = (oecd or {}).get(code) or code
    return name, name


def _poss(name: str) -> str:
    return f"{name}'" if name.endswith("s") else f"{name}'s"


def _pct(a, b) -> float | None:
    if a is None or b is None or not b:
        return None
    return round((a / b - 1) * 100, 2)


def _r(v, n=1):
    return None if v is None else round(v, n)


# ------------------------------------------------------------------ parameters

def iso3_of(text: str | None, default: str, allow: tuple[str, ...] = ()) -> str:
    """ISO3 (or one of `allow`) from ISO3, ISO2 or a name; ValueError when unknown."""
    s = (text or default).strip()
    up = s.upper()
    if up in allow:
        return up
    if up in ("EU", "EU27", "EU27_2020") and "EU27_2020" in allow:
        return "EU27_2020"
    if up in ("ALL", "WORLD", "W", "G001") and "ALL" in allow:
        return "ALL"
    if re.fullmatch(r"[A-Z]{3}", up):
        return up
    if re.fullmatch(r"[A-Z]{2}", up) and up in dsetgeo.COUNTRIES:
        return dsetgeo.COUNTRIES[up]["iso3"]
    iso2 = dsetgeo.find(s)
    if iso2 and iso2 in dsetgeo.COUNTRIES:
        return dsetgeo.COUNTRIES[iso2]["iso3"]
    raise ValueError(f"país desconhecido: {s} (use ISO3, ex.: USA) / unknown country: {s} (use ISO3, e.g. USA)")


def _tiva_area(text: str | None, default: str) -> str:
    s = (text or default).strip().upper()
    if s in ("ALL", "WORLD", "*"):
        return "ALL"
    if s in ("EU", "EU27"):
        return "EU27_2020"
    if re.fullmatch(r"[A-Z0-9_]{1,10}", s):
        if len(s) == 2 and s in dsetgeo.COUNTRIES:
            return dsetgeo.COUNTRIES[s]["iso3"]
        return s
    return iso3_of(s, default)


def _int(q: dict, name: str, default: int | None, lo: int, hi: int) -> int | None:
    raw = q.get(name)
    if raw in (None, ""):
        return default
    try:
        v = int(raw)
    except ValueError:
        raise ValueError(f"{name}: número inteiro / {name}: integer") from None
    if not lo <= v <= hi:
        raise ValueError(f"{name}: entre {lo} e {hi} / {name}: between {lo} and {hi}")
    return v


def _flag(q: dict, name: str, default: bool) -> bool:
    raw = str(q.get(name) or "").strip().lower()
    if not raw:
        return default
    return raw not in ("0", "false", "no", "off", "n")


def va_params(q: dict) -> dict:
    """Validated Value Added parameters (codes are checked against the TiVA structure later, in the build)."""
    cols_raw = [c.strip().lower() for c in (q.get("cols") or "va,exp,ind,imp").split(",") if c.strip()]
    bad = [c for c in cols_raw if c not in COLS]
    if bad:
        raise ValueError(f"cols: {', '.join(COLS)} (desconhecido: {', '.join(bad)}) / cols: {', '.join(COLS)} (unknown: {', '.join(bad)})")
    cols = [c for c in COLS if c in cols_raw]
    if len(cols) < 2:
        raise ValueError("cols: ao menos duas colunas / cols: at least two columns")
    industry = (q.get("industry") or "GOODS").strip().upper()
    va_sector = (q.get("va_sector") or "ALL").strip().upper()
    for name, v in (("industry", industry), ("va_sector", va_sector)):
        if not re.fullmatch(r"[A-Z0-9_]{1,12}", v):
            raise ValueError(f"{name}: código ISIC da TiVA, GOODS, SERVICES ou ALL / {name}: a TiVA ISIC code, GOODS, SERVICES or ALL")
    return {"importer": _tiva_area(q.get("importer"), "USA"), "va": _tiva_area(q.get("va"), "CHN"),
            "exporter": _tiva_area(q.get("exporter"), "ALL"), "industry": industry, "va_sector": va_sector,
            "top": _int(q, "top", 5, 1, MAX_TOP), "year": _int(q, "year", None, 1990, 2100), "eu": _flag(q, "eu", True),
            "cols": cols}


def _leaves_for(code: str, what: str) -> list[str]:
    if code in ("ALL", "_T"):
        return list(tiva.LEAVES)
    if code == "GOODS":
        return list(tiva.GOODS)
    if code == "SERVICES":
        return list(tiva.SERVICES)
    try:
        return tiva.leaves_of(code)
    except KeyError:
        raise ValueError(f"{what}: código {code} desconhecido (veja /api/econ/trade/meta) / {what}: unknown code {code} "
                         f"(see /api/econ/trade/meta)") from None


def _industry_phrase(code: str, oecd_acts: dict) -> tuple[str, str]:
    if code in INDUSTRY_PHRASE:
        return INDUSTRY_PHRASE[code]
    en, pt = leaf_label(code, oecd_acts)
    return en, pt.lower() if code in AGG_SHORT else pt


# ------------------------------------------------------------------ background builds

_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()


def _copy_error(e: Exception) -> Exception:
    if isinstance(e, SourceError):
        msg = str(e)
        prefix = f"{e.source}: "
        err = SourceError(e.source, msg[len(prefix):] if msg.startswith(prefix) else msg, e.status)
        err.retry_after = getattr(e, "retry_after", None)
        return err
    if isinstance(e, (ValueError, LookupError)):
        return type(e)(str(e))
    return e


def _work(job: dict, build) -> None:
    try:
        job["result"] = build()
    except Exception as e:  # noqa: BLE001 — handed to the request that waits (or polls) for it
        job["error"] = e
    finally:
        job["ended"] = time.time()
        job["done"] = True
        job["event"].set()


def answer(key: str, build, wait: float | None = None) -> dict:
    """The build's result when it finishes within `wait` seconds (default WAIT), else {"status": "loading"}.
    One build per key at a time; a result is kept KEEP s; a source failure is re-raised for RETRY_AFTER s."""
    now = time.time()
    with _jobs_lock:
        for k in [k for k, j in _jobs.items() if j["done"] and now - j["ended"] > 3600]:
            _jobs.pop(k, None)
        job = _jobs.get(key)
        if job and job["done"]:
            if job["error"] is None and now - job["ended"] < KEEP:
                return job["result"]
            if isinstance(job["error"], SourceError) and now - job["ended"] < RETRY_AFTER:
                raise _copy_error(job["error"])
            job = None
        if job is None:
            job = {"done": False, "event": threading.Event(), "result": None, "error": None, "started": now, "ended": 0.0}
            _jobs[key] = job
            threading.Thread(target=_work, args=(job, build), name=f"ectr-{key[:48]}", daemon=True).start()
    if job["event"].wait(WAIT if wait is None else wait):
        if job["error"] is not None:
            raise _copy_error(job["error"])
        return job["result"]
    return {"status": "loading", "retry_ms": 1500, "since": round(time.time() - job["started"], 1),
            "message": "carregando dados da fonte (primeira consulta) / loading source data (first request)"}


def _key(name: str, q: dict) -> str:
    return name + "|" + "&".join(f"{k}={q[k]}" for k in sorted(q))


# ------------------------------------------------------------------ Value Added: the cube

def _tiva_context(p: dict) -> tuple[dict, list[int], int]:
    st, _, _ = tiva.structure()
    years = tiva.years()
    year = p["year"] or years[-1]
    if year not in years:
        raise ValueError(f"ano {year} fora da edição TiVA ({', '.join(map(str, years))}) / year {year} not in the TiVA "
                         f"edition ({', '.join(map(str, years))})")
    for name in ("importer", "va", "exporter"):
        code = p[name]
        if code != "ALL" and code not in st["areas"]:
            raise ValueError(f"{name}: área {code} fora da TiVA (veja /api/econ/trade/meta) / {name}: area {code} is "
                             f"not in TiVA (see /api/econ/trade/meta)")
    if p["va"] == "ALL" and p["exporter"] == "ALL":
        raise ValueError("escolha um país de valor adicionado ou um exportador (não ambos 'ALL') / choose a value-added "
                         "country or an exporter (not both 'ALL')")
    return st, years, year


def _base(p: dict, year: int, kleaves: list[str]) -> dict:
    """Free-dimension nodes and their flows by exporting leaf: {free, nodes [{code, members}], base {node: {k: v}},
    totals {node: v}, missing, measure, ingested_at, stale}."""
    i, c, e = p["importer"], p["va"], p["exporter"]
    measure = "EXGRVA" if i == "ALL" else "IMGRVA"
    free = "exp" if c != "ALL" else "va"
    cub, ingested, stale = tiva.cube(measure, i, c, "", year) if free == "exp" else tiva.cube(measure, i, "", e, year)
    areas = cub["areas"]
    idx = {k: n for n, k in enumerate(cub.get("leaves") or tiva.LEAVES)}
    if free == "exp" and e != "ALL":
        members = [e] if e in areas else []
    else:
        members = [a for a in areas if a not in tiva.AREA_AGGREGATES]
    grouped = p["eu"] and len(members) > 1
    # the chosen areas keep their own node: grouping them would hide the flow the diagram is about (the VA country's
    # direct exports, or the exporter's domestic value added)
    keep = {i, c, e}

    def node_of(a):
        return "EU27_2020" if grouped and a in tiva.EU27 and a not in keep else a

    base: dict[str, dict[str, float]] = {}
    member_base: dict[str, dict[str, float]] = {}
    member_of: dict[str, list[str]] = {}
    missing = 0
    for a in members:
        row = areas.get(a) or [None] * len(idx)
        n = node_of(a)
        member_of.setdefault(n, []).append(a)
        acc = base.setdefault(n, {})
        mine = member_base.setdefault(a, {})
        for k in kleaves:
            v = row[idx[k]] if k in idx and idx[k] < len(row) else None
            if v is None:
                missing += 1
                continue
            acc[k] = acc.get(k, 0.0) + v
            mine[k] = v
    totals = {n: sum(b.values()) for n, b in base.items()}
    return {"free": free, "measure": measure, "base": base, "totals": totals, "members": member_of, "missing": missing,
            "member_base": member_base, "ingested_at": ingested, "stale": stale}


def _eu_rest(p: dict, b: dict) -> bool:
    """True when the EU27 node stands for the other members only: a chosen EU area kept its own node."""
    return "EU27_2020" in b["members"] and any(
        a in tiva.EU27 and a in b["members"] for a in (p["importer"], p["va"], p["exporter"]))


def _top(totals: dict[str, float], n: int) -> tuple[list[str], list[str]]:
    """(top n codes by value, the rest) — zero and negative values never make the top."""
    ranked = sorted((c for c, v in totals.items() if v > 0), key=lambda c: -totals[c])
    top = ranked[:n]
    return top, [c for c in totals if c not in top]


def _mix(p: dict, year: int, kleaves: list[str], b: dict, top: list[str], other: list[str]) -> tuple[dict, list[str], str, bool]:
    """Share of each value-added SOURCE leaf in each (exporter node, exporting leaf): {node: {k: [share per leaf]}}.

    VA(c,s,e,k,i) = EXGRVA(c,s,e,k) × IMGRVA(i,c,e,k) / EXGRVA(c,_T,e,k) — exact for one exporter (TiVA's value-added
    content per dollar of e's exports of k does not depend on the destination); the EU27 node uses EU27_2020's world
    exports (EXGRVA aggregates are extra-group exports) and "Other" weighs each remaining exporter's own mix at
    section level (A, B, C, D_E, F, GTN, OTT) by its flow of each leaf (approximations, said in the notes). The "EU27
    (other members)" node (a chosen EU area kept its own node) weighs each remaining member's own leaf mix by its flow
    instead: exact, and without the kept member's exports that dominate the aggregate's mix."""
    c = p["va"]
    eu_rest = "EU27_2020" in top and _eu_rest(p, b)
    eu_members = sorted(b["members"]["EU27_2020"]) if eu_rest else []
    req = [n for n in top if not (eu_rest and n == "EU27_2020")] + eu_members
    sp, ingested, stale = tiva.split(c, req, kleaves, year)
    areas = sp["areas"]
    out, notes = {}, []
    for n in top:
        out[n] = {}
        for k in kleaves:
            if eu_rest and n == "EU27_2020":
                out[n][k] = _blend(eu_members, k, b, lambda m, k=k: _norm((areas.get(m) or {}).get(k)))
            else:
                out[n][k] = _norm((areas.get(n) or {}).get(k))
    if other:
        secs = sorted({tiva.SECTION_OF[k] for k in kleaves})
        sc, ing2, st2 = tiva.split_sections(c, secs, year)
        ingested, stale = min(ingested, ing2), stale or st2
        sareas = sc["areas"]
        members = [m for n in other for m in b["members"].get(n, [])]
        mixes = {m: {sec: _norm((sareas.get(m) or {}).get(sec)) for sec in secs} for m in members}
        out["OTHER"] = {k: _blend(members, k, b, lambda m, k=k: mixes[m][tiva.SECTION_OF[k]]) for k in kleaves}
        notes.append("O nó 'Outros' usa a composição por setor de origem de cada exportador restante no nível de seção "
                     "(A, B, C, D_E, F, GTN, OTT) (aproximação) / the 'Other' node uses each remaining exporter's source-sector "
                     "mix at section level (A, B, C, D_E, F, GTN, OTT) (approximation)")
    if "EU27_2020" in top and not eu_rest:
        notes.append("O nó UE27 usa a composição das exportações extra-UE da UE27 (aproximação) / the EU27 node uses the "
                     "source-sector mix of EU27's extra-EU exports (approximation)")
    aggs = [n for n in top if n in tiva.AREA_AGGREGATES and n != "EU27_2020"]
    if aggs:
        names = ", ".join(aggs)
        notes.append(f"Exportador agregado ({names}): a composição vem das exportações do grupo para fora dele "
                     f"(aproximação) / aggregate exporter ({names}): the mix comes from the group's exports outside the "
                     f"group (approximation)")
    return out, notes, ingested, stale


def _blend(members: list[str], k: str, b: dict, mix_of) -> list[float] | None:
    """The source-leaf mix of several exporters' flows of leaf k: each member's own mix (mix_of(m)) weighed by its flow."""
    acc, wsum = [0.0] * len(tiva.LEAVES), 0.0
    for m in members:
        v, mx = b["member_base"].get(m, {}).get(k), mix_of(m)
        if not v or mx is None:
            continue
        wsum += v
        for i, x in enumerate(mx):
            acc[i] += v * x
    return [x / wsum for x in acc] if wsum > 0 else None


def _norm(row) -> list[float] | None:
    if not row:
        return None
    vals = [v if v and v > 0 else 0.0 for v in row]
    tot = sum(vals)
    return [v / tot for v in vals] if tot > 0 else None


def _atoms(p: dict, b: dict, top: list[str], other: list[str], kleaves: list[str], mix: dict | None,
           sleaves: list[str] | None) -> tuple[list, int]:
    """[(free node, k, s or None, value)] and the number of (node, k) cells without a sector mix."""
    atoms, nomix = [], 0
    nodes = [(n, [n]) for n in top] + ([("OTHER", other)] if other else [])
    for n, parts in nodes:
        for k in kleaves:
            v = sum(b["base"].get(x, {}).get(k, 0.0) for x in parts)
            if not v:
                continue
            if mix is None:
                atoms.append((n, k, None, v))
                continue
            m = (mix.get(n) or {}).get(k)
            if m is None:
                nomix += 1
                if sleaves is None or len(sleaves) == len(tiva.LEAVES):
                    atoms.append((n, k, "?", v))
                continue
            for si, s in enumerate(tiva.LEAVES):
                if sleaves is not None and s not in sleaves:
                    continue
                if m[si]:
                    atoms.append((n, k, s, v * m[si]))
    return atoms, nomix


def _rank_codes(atoms: list, key, n: int) -> tuple[set, dict]:
    tot: dict[str, float] = {}
    for a in atoms:
        code = key(a)
        tot[code] = tot.get(code, 0.0) + a[3]
    top, _ = _top(tot, n)
    return set(top), tot


def build_va(p: dict) -> dict:
    st, years, year = _tiva_context(p)
    oecd_acts = st["activities"]
    kleaves = _leaves_for(p["industry"], "industry")
    sleaves = None if p["va_sector"] == "ALL" else _leaves_for(p["va_sector"], "va_sector")
    cols = list(p["cols"])
    notes = []
    need_split = sleaves is not None or "vasec" in cols or "vaind" in cols
    if need_split and p["va"] == "ALL":
        if sleaves is not None:
            raise ValueError("va_sector exige um único país de valor adicionado / va_sector needs one value-added country")
        cols = [c for c in cols if c not in ("vasec", "vaind")]
        need_split = False
        notes.append("Colunas de setor/indústria do valor adicionado exigem um único país de origem: omitidas / value-added "
                     "sector and industry columns need one source country: left out")
        if len(cols) < 2:
            raise ValueError("cols: ao menos duas colunas / cols: at least two columns")
    b = _base(p, year, kleaves)
    top, other = _top(b["totals"], p["top"])
    rest_total = sum(b["totals"].get(x, 0.0) for x in other)
    if rest_total <= 0:
        other = []
    mix, ingested, stale = None, b["ingested_at"], b["stale"]
    sources = [f"DF_{b['measure']}"]
    if need_split and top:
        mix, mnotes, ing2, st2 = _mix(p, year, kleaves, b, top, other)
        notes += mnotes
        sources.append("DF_EXGRVA")
        ingested, stale = min(ingested, ing2), stale or st2
    atoms, nomix = _atoms(p, b, top, other, kleaves, mix, sleaves)
    if nomix:
        notes.append(f"{nomix} células sem composição por setor de origem (fora do recorte) / {nomix} cells without a "
                     f"source-sector mix (outside the selection)")
    if b["missing"]:
        notes.append(f"{b['missing']} células ausentes no cubo da OCDE (tratadas como ausentes, nunca zero) / {b['missing']} "
                     f"cells missing in the OECD cube (left out, never zero)")
    total = sum(a[3] for a in atoms)
    n = p["top"]
    k_groups = {GROUP_OF[k] for k in kleaves}
    ind_leaf = len(k_groups) == 1
    s_groups = {GROUP_OF[s] for s in (sleaves or tiva.LEAVES)}
    s_leaf = len(s_groups) == 1
    ind_top, _ = _rank_codes(atoms, lambda a: a[1] if ind_leaf else GROUP_OF[a[1]], n)
    vaind_top, _ = _rank_codes(atoms, lambda a: "?" if a[2] in (None, "?") else (a[2] if s_leaf else GROUP_OF[a[2]]), n) if mix else (set(), {})
    all_goods = all(k in tiva.GOODS for k in kleaves)
    other_ind = ("Other Small Value Goods", "Outros bens de menor valor") if all_goods else ("Other Industries", "Outras indústrias")
    other_va_ind = ("Other Industries", "Outras indústrias")

    def code_of(col: str, a) -> str:
        n_free, k, s, _v = a
        if col == "va":
            return n_free if b["free"] == "va" else p["va"]
        if col == "exp":
            return n_free if b["free"] == "exp" else p["exporter"]
        if col == "imp":
            return "W" if p["importer"] == "ALL" else p["importer"]
        if col == "ind":
            g = k if ind_leaf else GROUP_OF[k]
            return g if g in ind_top else "OTHER"
        if col == "expsec":
            return broad_of(k)
        if col == "vasec":
            return "?" if s in (None, "?") else broad_of(s)
        if col == "vaind":
            if s in (None, "?"):
                return "?"
            g = s if s_leaf else GROUP_OF[s]
            return g if g in vaind_top else "OTHER"
        raise KeyError(col)

    def label_of(col: str, code: str) -> tuple[str, str]:
        if code == "?":
            return "Unallocated", "Não alocado"
        if col in ("va", "exp", "imp"):
            if code == "OTHER":
                return SHORT["OTHER"]
            if code == "EU27_2020" and _eu_rest(p, b):
                return "EU27 (other members)", "UE27 (demais membros)"
            return area_label(code, (st["areas"].get(code) or {}).get("label"))
        if col in ("ind", "vaind"):
            if code == "OTHER":
                return other_ind if col == "ind" else other_va_ind
            return GROUP_LABEL.get(code) or leaf_label(code, oecd_acts)
        return BROAD_LABEL.get(code, (code, code))

    node_val: dict[tuple[str, str], float] = {}
    link_val: dict[tuple[str, str, str, str], float] = {}
    for a in atoms:
        codes = [code_of(col, a) for col in cols]
        for col, code in zip(cols, codes):
            node_val[(col, code)] = node_val.get((col, code), 0.0) + a[3]
        for j in range(len(cols) - 1):
            lk = (cols[j], codes[j], cols[j + 1], codes[j + 1])
            link_val[lk] = link_val.get(lk, 0.0) + a[3]
    nodes = []
    for col in cols:
        ranked = sorted(((code, v) for (c2, code), v in node_val.items() if c2 == col), key=lambda t: -t[1])
        for rank, (code, v) in enumerate(ranked, 1):
            en, pt = label_of(col, code)
            item = {"id": f"{col}:{code}", "col": col, "code": code, "label": en, "label_pt": pt, "value": _r(v),
                    "share": _r(v / total * 100, 2) if total else None, "rank": rank, "other": code in ("OTHER", "?")}
            if col in ("exp", "va") and code in b["members"] and len(b["members"][code]) > 1:
                item["members"] = sorted(b["members"][code])
            if col in ("exp", "va") and code == "EU27_2020" and _eu_rest(p, b):
                item["rest"] = True  # the other members only: no TiVA code to filter on (EU27_2020 includes the kept one)
            if col == "ind" and code != "OTHER" and not ind_leaf:
                item["leaves"] = [k for k in kleaves if GROUP_OF[k] == code]
            if col == "vaind" and code not in ("OTHER", "?") and not s_leaf:
                # a display group (ELEC, TRAD…) is not a TiVA code: the UI maps the leaves to one, or leaves it unclickable
                item["leaves"] = [s for s in (sleaves or tiva.LEAVES) if GROUP_OF.get(s) == code]
            nodes.append(item)
    links = [{"source": f"{c1}:{a1}", "target": f"{c2}:{a2}", "value": _r(v)} for (c1, a1, c2, a2), v in
             sorted(link_val.items(), key=lambda t: -t[1]) if v > 0]
    title, title_pt = _va_title(p, oecd_acts, st)
    src = f"OECD TiVA {st.get('name', '').split('(TiVA)')[-1].split(':')[0].strip() or '2026 edition'} ({', '.join(sources)} v{st['version']})"
    if p["importer"] == "ALL":
        notes.append("Importador 'Todos': valor adicionado embutido nas exportações brutas ao mundo (EXGRVA) / importer "
                     "'All': value added embedded in gross exports to the world (EXGRVA)")
    elif p["importer"] in tiva.AREA_AGGREGATES:
        notes.append("Importador agregado: a TiVA mede as importações de fora do grupo / aggregate importer: TiVA measures "
                     "imports from outside the group")
    notes.append("Modelo: indicadores TiVA estimados pela OCDE a partir de tabelas insumo-produto inter-países, não dados "
                 "aduaneiros / model: TiVA indicators are OECD estimates from inter-country input-output tables, not customs data")
    return {
        "status": "ok", "title": title, "title_pt": title_pt, "year": year, "years_available": years, "unit": UNIT,
        "columns": [{"key": c, "label": COL_LABEL[c][0], "label_pt": COL_LABEL[c][1]} for c in cols],
        "nodes": nodes, "links": links, "total": _r(total), "top": n,
        "other_rule": f"Top {n} por valor em cada coluna; o resto fica em Outros / top {n} by value in each column; the rest is grouped as Other",
        "params": {**p, "cols": cols, "year": year}, "edition": {"version": st["version"], "name": st.get("name")},
        "notes": notes, "source": f"{BRAND} {src}", "source_pt": f"{BRAND_PT} {src}", "source_url": tiva.PAGE,
        "ingested_at": ingested, "stale": stale, "error": None,
    }


def _va_title(p: dict, oecd_acts: dict, st: dict) -> tuple[str, str]:
    def nm(code):
        return area_label(code, (st["areas"].get(code) or {}).get("label"))
    ind_en, ind_pt = _industry_phrase(p["industry"], oecd_acts)
    src_en, src_pt = ("All Countries", "todos os países") if p["va"] == "ALL" else nm(p["va"])
    en = f"Value Added From {src_en}"
    pt = f"Valor adicionado de origem {src_pt}"
    if p["va_sector"] != "ALL":
        s_en, s_pt = SECTOR_PHRASE.get(p["va_sector"]) or leaf_label(p["va_sector"], oecd_acts)
        en = f"Value Added From {_poss(src_en)} {s_en} Sector"
        pt = f"Valor adicionado do setor {s_pt} de origem {src_pt}"
    if p["importer"] == "ALL":
        en += f" Embedded in World Imports of {ind_en}"
        pt += f" embutido nas importações mundiais de {ind_pt}"
    else:
        imp_en, imp_pt = nm(p["importer"])
        en += f" Embedded in {_poss(imp_en)} Imports of {ind_en}"
        pt += f" embutido nas importações de {ind_pt} — importador: {imp_pt}"
    if p["exporter"] != "ALL":
        exp_en, exp_pt = nm(p["exporter"])
        en += f" From {exp_en}"
        pt += f", exportador: {exp_pt}"
    return en, pt


def h_va(q: dict) -> dict:
    """Value Added – Flows: Sankey of value added from a source country through exporters and exporting industries to
    an importer (OECD TiVA IMGRVA; EXGRVA when a value-added sector column or filter is asked). Answers
    {"status":"loading"} while a first download runs.

    q: importer= ISO3 or ALL (USA); va= value-added source area or ALL (CHN); exporter= ALL or area (ALL); industry=
    GOODS|SERVICES|ALL|TiVA ISIC code (GOODS); va_sector= ALL|ISIC code (ALL); top= 1-15 (5); year= TiVA year (latest);
    eu= 1|0 EU27 as one node (1); cols= va,vasec,vaind,exp,ind,expsec,imp (va,exp,ind,imp)"""
    p = va_params(q)
    return answer(_key("va", {**p, "cols": ",".join(p["cols"])}), lambda: build_va(p))


# ------------------------------------------------------------------ Value Added – Sectors

def build_vasectors(p: dict) -> dict:
    if p["va"] == "ALL":
        raise ValueError("va: escolha um país de valor adicionado / va: choose one value-added country")
    st, years, year = _tiva_context(p)
    oecd_acts = st["activities"]
    kleaves = _leaves_for(p["industry"], "industry")
    sleaves = None if p["va_sector"] == "ALL" else _leaves_for(p["va_sector"], "va_sector")
    b = _base(p, year, kleaves)
    top, other = _top(b["totals"], p["top"])
    if sum(b["totals"].get(x, 0.0) for x in other) <= 0:
        other = []
    notes = []
    if not top:
        raise LookupError(f"sem fluxos de valor adicionado para este recorte em {year} / no value-added flows for this "
                          f"selection in {year}")
    mix, mnotes, ing2, st2 = _mix(p, year, kleaves, b, top, other)
    notes += mnotes
    atoms, nomix = _atoms(p, b, top, other, kleaves, mix, sleaves)
    total = sum(a[3] for a in atoms)
    by_s, by_g, by_b, by_k, matrix = {}, {}, {}, {}, {}
    by_exp = {}
    for n_free, k, s, v in atoms:
        s = s or "?"
        by_s[s] = by_s.get(s, 0.0) + v
        gs = GROUP_OF.get(s, "?")
        gk = GROUP_OF[k]
        by_g[gs] = by_g.get(gs, 0.0) + v
        by_b[broad_of(s) if s != "?" else "?"] = by_b.get(broad_of(s) if s != "?" else "?", 0.0) + v
        by_k[gk] = by_k.get(gk, 0.0) + v
        matrix[(gs, gk)] = matrix.get((gs, gk), 0.0) + v
        by_exp[n_free] = by_exp.get(n_free, 0.0) + v

    def share(v):
        return _r(v / total * 100, 2) if total else None

    def row(code, v, kind):
        if code == "?":
            en, pt = "Unallocated", "Não alocado"
        elif kind == "leaf":
            en, pt = leaf_label(code, oecd_acts)
        elif kind == "group":
            en, pt = GROUP_LABEL[code]
        else:
            en, pt = BROAD_LABEL[code]
        out = {"code": code, "label": en, "label_pt": pt, "value": _r(v), "share": share(v)}
        if kind == "leaf" and code != "?":
            out.update(group=GROUP_OF[code], broad=broad_of(code), oecd_label=oecd_acts.get(code))
        return out

    g_rows = [row(g, v, "group") for g, v in sorted(by_g.items(), key=lambda t: -t[1])]
    k_rows = [row(g, v, "group") for g, v in sorted(by_k.items(), key=lambda t: -t[1])]
    m_rows = [r["code"] for r in g_rows]
    m_cols = [r["code"] for r in k_rows]
    # exporters with DVA / FVA (MAINLV) for the same activity selection and destination
    exp_rows, ingested, stale = [], min(b["ingested_at"], ing2), b["stale"] or st2
    acts = _mainlv_acts(p["industry"])
    partner = "W" if p["importer"] == "ALL" else p["importer"]
    ml = {}
    # the "EU27 (other members)" node leaves out the kept member: its gross exports are its members' own, not EU27_2020's
    eu_rest = "EU27_2020" in top and _eu_rest(p, b)
    eu_members = sorted(b["members"]["EU27_2020"]) if eu_rest else []
    if acts and b["free"] == "exp":
        try:
            ml_areas = [n for n in top if not (eu_rest and n == "EU27_2020")] + eu_members
            ml, ing3, st3 = tiva.mainlv(["EXGR", "EXGR_DVA", "EXGR_FVA"], ml_areas, acts, partner, year)
            ingested, stale = min(ingested, ing3), stale or st3
        except SourceError as e:
            notes.append(f"DVA/FVA indisponível: {e} / DVA/FVA unavailable: {e}")
    elif not acts:
        notes.append("DVA/FVA só para GOODS, SERVICES, ALL ou um código ISIC / DVA/FVA only for GOODS, SERVICES, ALL or one ISIC code")
    for n_free, v in sorted(by_exp.items(), key=lambda t: -t[1]):
        en, pt = (("EU27 (other members)", "UE27 (demais membros)") if n_free == "EU27_2020" and _eu_rest(p, b)
                  else area_label(n_free, (st["areas"].get(n_free) or {}).get("label")))
        parts = [] if n_free == "OTHER" else eu_members if eu_rest and n_free == "EU27_2020" else [n_free]
        gross, dva, fva = (_sum_areas(ml.get(m, {}), parts, acts) for m in ("EXGR", "EXGR_DVA", "EXGR_FVA"))
        if fva is None and gross is not None and dva is not None:
            fva = gross - dva  # MAINLV has EXGR_FVA by partner only against W; EXGR = EXGR_DVA + EXGR_FVA
        exp_rows.append({"code": n_free, "label": en, "label_pt": pt, "value": _r(v), "share": share(v),
                         "gross_exports": _r(gross), "va_content_pct": _r(v / gross * 100, 2) if gross else None,
                         "dva": _r(dva), "dva_pct": _r(dva / gross * 100, 2) if gross and dva is not None else None,
                         "fva": _r(fva), "fva_pct": _r(fva / gross * 100, 2) if gross and fva is not None else None,
                         "members": sorted(b["members"].get(n_free, [])) if len(b["members"].get(n_free, [])) > 1 else None})
    title, title_pt = _va_title(p, oecd_acts, st)
    notes.append("Setor de origem: VA(c,s,e,k,i) = EXGRVA(c,s,e,k) × IMGRVA(i,c,e,k) / EXGRVA(c,_T,e,k) / source sector: "
                 "VA(c,s,e,k,i) = EXGRVA(c,s,e,k) × IMGRVA(i,c,e,k) / EXGRVA(c,_T,e,k)")
    notes.append("DVA/FVA: parcela do valor adicionado doméstico/estrangeiro nas exportações brutas do exportador ao "
                 "importador (MAINLV); FVA por parceiro = EXGR − EXGR_DVA (a OCDE publica EXGR_FVA por parceiro só contra o "
                 "mundo) / DVA/FVA: domestic/foreign value-added share of the exporter's gross exports to the importer "
                 "(MAINLV); FVA by partner = EXGR − EXGR_DVA (the OECD publishes EXGR_FVA by partner only against the world)")
    src = f"OECD TiVA 2026 edition (DF_{b['measure']}, DF_EXGRVA, DF_MAINLV v{st['version']})"
    return {
        "status": "ok", "title": title, "title_pt": title_pt, "year": year, "years_available": years, "unit": UNIT,
        "total": _r(total), "top": p["top"],
        "by_sector": [row(s, v, "leaf") for s, v in sorted(by_s.items(), key=lambda t: -t[1])],
        "by_group": g_rows, "by_broad": [row(x, v, "broad" if x != "?" else "leaf") for x, v in sorted(by_b.items(), key=lambda t: -t[1])],
        "by_exporting_industry": k_rows,
        "matrix": {"rows": [{"code": c, "label": GROUP_LABEL.get(c, ("Unallocated", ""))[0], "label_pt": GROUP_LABEL.get(c, ("", "Não alocado"))[1]} for c in m_rows],
                   "cols": [{"code": c, "label": GROUP_LABEL[c][0], "label_pt": GROUP_LABEL[c][1]} for c in m_cols],
                   "values": [[_r(matrix.get((r, c), 0.0)) for c in m_cols] for r in m_rows],
                   "row_dim": "value_added_industry", "col_dim": "exporting_industry"},
        "by_exporter": exp_rows, "params": {**p, "year": year, "cols": None}, "notes": notes,
        "source": f"{BRAND} {src}", "source_pt": f"{BRAND_PT} {src}", "source_url": tiva.PAGE,
        "ingested_at": ingested, "stale": stale, "error": None,
    }


def _mainlv_acts(industry: str) -> list[str] | None:
    if industry == "GOODS":
        return ["A", "B", "C"]
    if industry in ("ALL", "_T"):
        return ["_T"]
    if industry == "SERVICES":
        return ["D_E", "FTT"]
    if industry in tiva.LEAVES or industry in tiva.AGG:
        return [industry]
    return None


def _sum_acts(by_act: dict | None, acts: list[str] | None) -> float | None:
    if not by_act or not acts or any(a not in by_act for a in acts):
        return None
    return sum(by_act[a] for a in acts)


def _sum_areas(by_area: dict, areas: list[str], acts: list[str] | None) -> float | None:
    """One MAINLV measure summed over areas and activities; None when any area lacks it (or no area)."""
    vals = [_sum_acts(by_area.get(a), acts) for a in areas]
    return None if not vals or any(v is None for v in vals) else sum(vals)


def h_vasectors(q: dict) -> dict:
    """Value Added – Sectors: value added from one country by SOURCE industry (50 TiVA leaves, display groups, broad
    sectors), a source × exporting-industry matrix, and per exporter the value-added content and DVA/FVA shares.

    q: importer= ISO3 or ALL (USA); va= value-added source area (CHN); exporter= ALL or area (ALL); industry=
    GOODS|SERVICES|ALL|ISIC code (GOODS); va_sector= ALL|ISIC code (ALL); top= 1-10 exporters (5); year= TiVA year
    (latest); eu= 1|0 (1)"""
    p = va_params({**q, "cols": "va,exp"})
    p["top"] = min(p["top"], 10)
    return answer(_key("vasectors", {**p, "cols": ""}), lambda: build_vasectors(p))


# ------------------------------------------------------------------ Latest

def _ytd(series: dict, latest: str) -> tuple[float | None, float | None]:
    """(sum Jan..latest month, same months a year earlier); None when a month is missing."""
    y, m = int(latest[:4]), int(latest[5:7])
    cur = [series.get(f"{y}-{i:02d}") for i in range(1, m + 1)]
    pri = [series.get(f"{y - 1}-{i:02d}") for i in range(1, m + 1)]
    return (sum(cur) if all(v is not None for v in cur) else None, sum(pri) if all(v is not None for v in pri) else None)


def _prev_month(p: str) -> str:
    y, m = int(p[:4]), int(p[5:7])
    return f"{y - 1}-12" if m == 1 else f"{y}-{m - 1:02d}"


def _year_ago(p: str) -> str:
    return f"{int(p[:4]) - 1}{p[4:]}"


def totals_block(x_sa: dict, m_sa: dict, x_nsa: dict, m_nsa: dict) -> dict | None:
    """Latest month, MoM (adjusted when there is an adjusted series), YoY and YTD (not adjusted) for exports, imports
    and the balance. Series are {"YYYY-MM": USD mn}."""
    sa = bool(x_sa and m_sa)
    xs, ms = (x_sa, m_sa) if sa else (x_nsa, m_nsa)
    common = sorted(set(xs) & set(ms))
    if not common:
        return None
    last = common[-1]
    prev = _prev_month(last)
    xn, mn = (x_nsa or xs), (m_nsa or ms)

    def flow(s, n):
        v, pv = s.get(last), s.get(prev)
        ytd, ytd_p = _ytd(n, last)
        return {"value": _r(v), "prior_month": _r(pv), "mom_pct": _pct(v, pv), "year_ago": _r(n.get(_year_ago(last))),
                "yoy_pct": _pct(n.get(last), n.get(_year_ago(last))), "ytd": _r(ytd), "ytd_prior": _r(ytd_p),
                "ytd_pct": _pct(ytd, ytd_p)}

    ex, im = flow(xs, xn), flow(ms, mn)

    def diff(a, b):
        return None if a is None or b is None else a - b
    bal = diff(xs.get(last), ms.get(last))
    bal_p = diff(xs.get(prev), ms.get(prev))
    bal_y = diff(xn.get(_year_ago(last)), mn.get(_year_ago(last)))
    bal_n = diff(xn.get(last), mn.get(last))
    ytd_b = diff(ex["ytd"], im["ytd"])
    ytd_bp = diff(ex["ytd_prior"], im["ytd_prior"])
    series = [{"period": p, "exports": _r(xs.get(p)), "imports": _r(ms.get(p)), "balance": _r(diff(xs.get(p), ms.get(p)))}
              for p in common[-25:]]
    return {"period": last, "adjusted": sa, "basis": {"month_mom": "SA" if sa else "NSA", "yoy_ytd": "NSA" if (x_nsa and m_nsa) else ("SA" if sa else "NSA")},
            "exports": ex, "imports": im,
            "balance": {"value": _r(bal), "prior_month": _r(bal_p), "change": _r(diff(bal, bal_p)), "year_ago": _r(bal_y),
                        "yoy_change": _r(diff(bal_n, bal_y)), "ytd": _r(ytd_b), "ytd_prior": _r(ytd_bp)},
            "series": series}


def _partner_rows(rows: dict, latest: str, world_x: float | None, world_m: float | None, ytd_rows: bool = True) -> list[dict]:
    """rows: {iso3 or code: {"label", "label_pt", "X": {ym: v}, "M": {ym: v}}} → top partners of the latest month."""
    out = []
    ya = _year_ago(latest)
    for code, r in rows.items():
        x, m = r["X"].get(latest), r["M"].get(latest)
        if x is None and m is None:
            continue
        tot = (x or 0.0) + (m or 0.0)
        yx, ym = (_ytd(r["X"], latest) if ytd_rows else (None, None)), (_ytd(r["M"], latest) if ytd_rows else (None, None))
        out.append({"iso3": r.get("iso3"), "code": code, "label": r["label"], "label_pt": r["label_pt"], "exports": _r(x),
                    "imports": _r(m), "balance": _r(x - m) if x is not None and m is not None else None, "total": _r(tot),
                    "share_exports": _r(x / world_x * 100, 2) if x is not None and world_x else None,
                    "share_imports": _r(m / world_m * 100, 2) if m is not None and world_m else None,
                    "exports_yoy_pct": _pct(x, r["X"].get(ya)), "imports_yoy_pct": _pct(m, r["M"].get(ya)),
                    "ytd_exports": _r(yx[0]), "ytd_imports": _r(ym[0]),
                    "ytd_exports_pct": _pct(yx[0], yx[1]), "ytd_imports_pct": _pct(ym[0], ym[1])})
    out.sort(key=lambda r: -(r["total"] or 0))
    for i, r in enumerate(out, 1):
        r["rank"] = i
    return out


# spellings of Census / Comex Stat that dsetgeo does not know (rows keep the publisher's name either way)
NAME_ISO3 = {"democratic republic of congo": "COD", "cote d'ivore": "CIV", "cape verde": "CPV", "cabo verde": "CPV",
             "gambia": "GMB", "puerto rico": "PRI", "marshall islands": "MHL", "palestine": "PSE", "eswatini": "SWZ",
             "maldives": "MDV", "liechtenstein": "LIE", "burundi": "BDI", "lesotho": "LSO", "faroe islands": "FRO",
             "greenland": "GRL", "cayman islands": "CYM", "bermuda": "BMU", "san marino": "SMR", "monaco": "MCO",
             "kiribati": "KIR", "seychelles": "SYC", "central african republic": "CAF", "saint lucia": "LCA",
             "st lucia": "LCA", "grenada": "GRD", "virgin islands (usa)": "VIR", "virgin islands (uk)": "VGB",
             "isle of man": "IMN", "french polynesia": "PYF", "tonga": "TON", "vanuatu": "VUT", "martinique": "MTQ",
             "guadeloupe": "GLP", "reunion": "REU", "mayotte": "MYT", "french guyana": "GUF", "sint maarten": "SXM",
             "turks and caicos islands": "TCA", "republic of yemen": "YEM", "samoa": "WSM", "bhutan": "BTN",
             "andorra": "AND", "solomon islands": "SLB", "dominica": "DMA", "dominica island": "DMA",
             "swaziland": "SWZ", "comoros": "COM", "guinea-bissau": "GNB", "st kitts and nevis": "KNA",
             "saint christopher and nevis": "KNA", "st vincent and the grenadines": "VCT",
             "saint vicent and the granadines": "VCT", "british virgin islands": "VGB", "anguilla": "AIA",
             "montserrat": "MSR", "french guiana": "GUF", "palau": "PLW", "micronesia": "FSM", "guam": "GUM",
             "american samoa": "ASM", "americana samoa": "ASM", "turks and caicos, islands": "TCA", "niue": "NIU",
             "cook islands": "COK", "vatican city": "VAT"}


def _iso_of_name(name: str) -> str | None:
    known = NAME_ISO3.get(name.strip().lower())
    if known:
        return known
    iso2 = dsetgeo.find(name)
    return dsetgeo.COUNTRIES[iso2]["iso3"] if iso2 in dsetgeo.COUNTRIES else None


def _partners_census() -> dict:
    d, ingested, stale = census.monthly()
    latest = d["latest"]
    rows = {}
    for code, rec in d["countries"].items():
        if not code.isdigit() or int(code) < 1000:
            continue
        iso3 = _iso_of_name(rec["name"])
        en, pt = area_label(iso3, rec["name"]) if iso3 else (rec["name"], rec["name"])
        rows[code] = {"iso3": iso3, "label": en, "label_pt": pt, "X": rec["E"], "M": rec["I"]}
    w = d["countries"].get(census.WORLD_NSA) or {"E": {}, "I": {}}
    groups = []
    eu = d["countries"].get(census.EU)
    if eu:
        groups.append({"code": "EU", "label": "European Union", "label_pt": "União Europeia", "exports": _r(eu["E"].get(latest)),
                       "imports": _r(eu["I"].get(latest)), "exports_yoy_pct": _pct(eu["E"].get(latest), eu["E"].get(_year_ago(latest))),
                       "imports_yoy_pct": _pct(eu["I"].get(latest), eu["I"].get(_year_ago(latest)))})
    return {"source": "US Census Bureau (country.xlsx, NSA)", "source_url": census.PAGE, "period": latest,
            "rows": _partner_rows(rows, latest, w["E"].get(latest), w["I"].get(latest)), "groups": groups,
            "world": {"exports": _r(w["E"].get(latest)), "imports": _r(w["I"].get(latest))},
            "totals_nsa": {"X": w["E"], "M": w["I"]}, "ingested_at": ingested, "stale": stale}


def _comex(flow: str, start: str, end: str) -> tuple[dict, str, bool]:
    body = {"flow": flow, "monthDetail": True, "period": {"from": start, "to": end}, "filters": [], "details": ["country"],
            "metrics": ["metricFOB"]}
    return cached(f"ectr:comex:{flow}:{start}:{end}", comexstat.TTL,
                  lambda: comexdest.parse(post_json(f"{comexstat.URL}?language=en", body, comexstat.SOURCE, idempotent=True)))


def _partners_comex() -> dict:
    today = date.today()
    # two years back: in January the latest month is last December, whose year-ago month and prior-year YTD are two
    # calendar years back
    start, end = f"{today.year - 2}-01", f"{today.year}-{today.month:02d}"
    x, ing1, st1 = _comex("export", start, end)
    m, ing2, st2 = _comex("import", start, end)
    names = set(x) | set(m)
    rows, wx, wm = {}, {}, {}
    for name in names:
        iso3 = _iso_of_name(name)
        en, pt = area_label(iso3, name) if iso3 else (name, name)
        rx = {p: v[0] / 1e6 for p, v in (x.get(name) or {}).items()}
        rm = {p: v[0] / 1e6 for p, v in (m.get(name) or {}).items()}
        for p, v in rx.items():
            wx[p] = wx.get(p, 0.0) + v
        for p, v in rm.items():
            wm[p] = wm.get(p, 0.0) + v
        rows[iso3 or name] = {"iso3": iso3, "label": en, "label_pt": pt, "X": rx, "M": rm}
    periods = sorted(set(wx) & set(wm))
    if not periods:
        raise SourceError(comexstat.SOURCE, "Comex Stat sem meses publicados / Comex Stat without published months")
    latest = periods[-1]
    return {"source": "Comex Stat (MDIC/SECEX), FOB", "source_url": comexstat.PAGE, "period": latest,
            "rows": _partner_rows(rows, latest, wx.get(latest), wm.get(latest)), "groups": [],
            "world": {"exports": _r(wx.get(latest)), "imports": _r(wm.get(latest))},
            "totals_nsa": {"X": wx, "M": wm}, "ingested_at": min(ing1, ing2), "stale": st1 or st2}


def _partners_imf(country: str) -> dict:
    start = f"{date.today().year - 2}-01"
    d, ingested, stale = imf.partners(country, "M", start)
    x = d.get(imf.EXPORTS) or {}
    m, ind = imf.imports_of(d)
    wx, wm = x.get(imf.WORLD) or {}, m.get(imf.WORLD) or {}
    periods = sorted(set(wx) & set(wm))
    if not periods:
        raise LookupError(f"IMF IMTS sem dados mensais de {country} / IMF IMTS has no monthly data for {country}")
    latest = periods[-1]
    rows = {}
    for code in set(x) | set(m):
        if not imf.is_country(code):
            continue
        en, pt = area_label(code)
        rows[code] = {"iso3": code, "label": en, "label_pt": pt, "X": x.get(code) or {}, "M": m.get(code) or {}}
    return {"source": f"IMF IMTS (exports FOB, imports {'CIF' if ind == imf.IMPORTS_CIF else 'FOB'}, NSA)", "source_url": imf.PAGE,
            "period": latest, "rows": _partner_rows(rows, latest, wx.get(latest), wm.get(latest)), "groups": [],
            "world": {"exports": _r(wx.get(latest)), "imports": _r(wm.get(latest))}, "totals_nsa": {"X": wx, "M": wm},
            "ingested_at": ingested, "stale": stale}


def build_latest(country: str, top: int) -> dict:
    notes, errors, sources = [], [], []
    today = date.today()
    en, pt = area_label(country)
    totals, partners = None, None
    ingested, stale = [], False
    # partners first (Census / Comex Stat / IMF): their not-adjusted totals back up the OECD totals
    try:
        partners = _partners_census() if country == "USA" else _partners_comex() if country == "BRA" else _partners_imf(country)
        ingested.append(partners["ingested_at"])
        stale = stale or partners["stale"]
        sources.append({"name": partners["source"], "url": partners["source_url"], "as_of": partners["period"], "part": "partners"})
    except (SourceError, LookupError) as e:
        errors.append(f"parceiros / partners: {e}")
    try:
        d, ing, st = tiva.imts_totals([country], f"{today.year - 2}-01")
        o = d.get(country) or {}
        x, m = o.get("X") or {}, o.get("M") or {}
        if x and m:
            totals = totals_block(x.get("Y") or {}, m.get("Y") or {}, x.get("N") or {}, m.get("N") or {})
            ingested.append(ing)
            stale = stale or st
            if totals:
                totals["source"] = "OECD IMTS (DF_IMTS), goods, USD"
                sources.append({"name": "OECD International Merchandise Trade Statistics (DF_IMTS)", "url": tiva.IMTS_PAGE,
                                "as_of": totals["period"], "part": "totals"})
    except SourceError as e:
        errors.append(f"OCDE IMTS / OECD IMTS: {e}")
    if totals is None:
        nsa = (partners or {}).get("totals_nsa")
        if nsa:
            totals = totals_block({}, {}, nsa["X"], nsa["M"])
            if totals:
                totals["source"] = (partners or {}).get("source")
                notes.append("Totais sem ajuste sazonal (a OCDE não cobre este país no DF_IMTS) / totals not seasonally "
                             "adjusted (OECD DF_IMTS does not cover this country)")
    if partners:
        partners = {k: v for k, v in partners.items() if k != "totals_nsa"}
        partners["rows"] = partners["rows"][:top]
    if totals is None and partners is None:
        raise SourceError("IMF", "; ".join(errors) or "sem dados / no data")
    if totals and partners and totals["period"] != partners["period"]:
        notes.append(f"Totais até {totals['period']}, parceiros até {partners['period']} (fontes com defasagens diferentes) / "
                     f"totals to {totals['period']}, partners to {partners['period']} (sources lag differently)")
    if country not in ("USA", "BRA"):
        notes.append("Importações por parceiro CIF (FMI); exportações FOB / partner imports CIF (IMF); exports FOB")
    src = ", ".join(s["name"] for s in sources)
    return {"status": "ok", "country": country, "label": en, "label_pt": pt, "unit": UNIT, "totals": totals, "partners": partners,
            "as_of": {"totals": (totals or {}).get("period"), "partners": (partners or {}).get("period")},
            "sources": sources, "notes": notes, "errors": errors, "source": f"{BRAND} {src}", "source_pt": f"{BRAND_PT} {src}",
            "ingested_at": min(ingested) if ingested else now_iso(), "stale": stale, "error": "; ".join(errors) or None}


def h_latest(q: dict) -> dict:
    """Latest month of goods trade: exports, imports and balance with MoM (seasonally adjusted, OECD DF_IMTS), YoY and
    YTD vs prior YTD (not adjusted), last 25 months, and the top partners of the latest month (US: Census country.xlsx;
    Brazil: Comex Stat; others: IMF IMTS), each with its own as-of date.

    q: country= ISO3 or ISO2 (USA); top= partners listed, 1-60 (15)"""
    country = iso3_of(q.get("country"), "USA")
    top = _int(q, "top", 15, 1, 60)
    return answer(f"latest|{country}|{top}", lambda: build_latest(country, top))


# ------------------------------------------------------------------ Historical flows

def _imf_partner(text: str | None) -> str:
    s = (text or "CHN").strip().upper()
    if s in ("ALL", "WORLD", "W", "G001"):
        return imf.WORLD
    if s in ("EU", "EU27", "G998"):
        return "G998"
    return iso3_of(s, "CHN")


def build_history(reporter: str, partner: str, flow: str, freq: str, rank_n: int) -> dict:
    d, ingested, stale = imf.pair(reporter, partner, freq)
    x = d.get(imf.EXPORTS) or {}
    m, ind = imf.imports_of(d)
    if not x and not m:
        raise LookupError(f"IMF IMTS sem dados para {reporter}–{partner} ({freq}) / IMF IMTS has no data for "
                          f"{reporter}–{partner} ({freq})")
    periods = sorted(set(x) | set(m))
    series = []
    for p in periods:
        xv, mv = x.get(p), m.get(p)
        bal = xv - mv if xv is not None and mv is not None else None
        series.append({"period": p, "exports": _r(xv, 3), "imports": _r(mv, 3), "balance": _r(bal, 3),
                       "value": _r({"X": xv, "M": mv, "B": bal}[flow], 3)})
    vals = [(s["period"], s["value"]) for s in series if s["value"] is not None]
    last = vals[-1] if vals else (None, None)
    step = {"A": 1, "Q": 4, "M": 12}[freq]
    prev_year = next((v for p, v in vals if p == _shift(last[0], freq, step)), None) if last[0] else None
    summary = {"period": last[0], "value": last[1], "yoy_pct": _pct(last[1], prev_year) if flow != "B" else None,
               "yoy_change": _r(last[1] - prev_year, 3) if last[1] is not None and prev_year is not None else None}
    # partner ranking over time (annual, every partner of the reporter)
    ranking, notes = None, []
    try:
        ranking, ing2, st2 = _ranking(reporter, flow, partner, rank_n)
        ingested, stale = min(ingested, ing2), stale or st2
    except (SourceError, LookupError) as e:
        notes.append(f"ranking de parceiros indisponível: {e} / partner ranking unavailable: {e}")
    if ind != imf.IMPORTS_CIF:
        notes.append("Importações FOB (o país não publica CIF) / imports FOB (the country does not publish CIF)")
    else:
        notes.append("Saldo = exportações FOB − importações CIF (base do FMI) / balance = exports FOB − imports CIF (IMF basis)")
    ren, rpt = area_label(reporter)
    pen, ppt = area_label(partner)
    src = "IMF International Trade in Goods (IMTS)"
    return {"status": "ok", "reporter": reporter, "partner": partner, "reporter_label": ren, "reporter_label_pt": rpt,
            "partner_label": pen, "partner_label_pt": ppt, "flow": flow, "freq": freq, "unit": UNIT,
            "title": f"{ren} {'Exports to' if flow == 'X' else 'Imports from' if flow == 'M' else 'Trade Balance with'} {pen}",
            "title_pt": f"{rpt}: {'exportações para' if flow == 'X' else 'importações de' if flow == 'M' else 'saldo comercial com'} {ppt}",
            "series": series, "summary": summary, "ranking": ranking, "notes": notes,
            "source": f"{BRAND} {src}", "source_pt": f"{BRAND_PT} {src}", "source_url": imf.PAGE,
            "ingested_at": ingested, "stale": stale, "error": None}


def _shift(period: str, freq: str, step: int) -> str:
    if freq == "A":
        return str(int(period) - step)
    if freq == "M":
        y, m = int(period[:4]), int(period[5:7]) - step
        while m < 1:
            y, m = y - 1, m + 12
        return f"{y}-{m:02d}"
    y, qn = int(period[:4]), int(period[-1]) - step
    while qn < 1:
        y, qn = y - 1, qn + 4
    return f"{y}-Q{qn}"


RANK_YEARS = 25


def _annual_partners(reporter: str) -> tuple[dict, str, bool]:
    return imf.partners(reporter, "A", str(date.today().year - RANK_YEARS))


def _ranking(reporter: str, flow: str, partner: str, n: int) -> tuple[dict, str, bool]:
    d, ingested, stale = _annual_partners(reporter)
    x = d.get(imf.EXPORTS) or {}
    m, _ = imf.imports_of(d)
    src = {"X": x, "M": m}.get(flow)
    if src is None:  # balance: rank by total trade
        src = {}
        for code in set(x) | set(m):
            yrs = set((x.get(code) or {})) | set((m.get(code) or {}))
            src[code] = {y: (x.get(code) or {}).get(y, 0.0) + (m.get(code) or {}).get(y, 0.0) for y in yrs}
    world = src.get(imf.WORLD) or {}
    years = sorted(world)
    if not years:
        raise LookupError(f"sem série anual mundial de {reporter} / no annual world series for {reporter}")
    countries = {c: s for c, s in src.items() if imf.is_country(c)}
    last = years[-1]
    lead = sorted((c for c in countries if countries[c].get(last)), key=lambda c: -countries[c][last])[:n]
    if imf.is_country(partner) and partner not in lead and partner in countries:
        lead.append(partner)
    ranks_by_year = {}
    for y in years:
        order = sorted((c for c in countries if (countries[c].get(y) or 0) > 0), key=lambda c: -countries[c][y])
        ranks_by_year[y] = {c: i for i, c in enumerate(order, 1)}
    rows = []
    for c in lead:
        en, pt = area_label(c)
        vals = [countries[c].get(y) for y in years]
        rows.append({"iso3": c, "label": en, "label_pt": pt, "values": [_r(v, 3) for v in vals],
                     "shares": [_r(v / world[y] * 100, 2) if v is not None and world.get(y) else None for v, y in zip(vals, years)],
                     "ranks": [ranks_by_year[y].get(c) for y in years]})
    basis = {"X": "exports", "M": "imports"}.get(flow, "total trade (exports + imports)")
    return {"years": years, "basis": basis, "rows": rows, "world": [_r(world.get(y), 3) for y in years]}, ingested, stale


def h_history(q: dict) -> dict:
    """Historical goods flows between a reporter and a partner (IMF IMTS: annual from 1948, monthly from 1971) and the
    reporter's partner ranking over the last 25 years (annual: values, shares of the world total, ranks).

    q: reporter= ISO3 (USA); partner= ISO3, EU or ALL (CHN); flow= X|M|B (X); freq= A|Q|M (A); rank= partners in the
    ranking, 3-20 (10)"""
    reporter = iso3_of(q.get("reporter") or q.get("country"), "USA")
    partner = _imf_partner(q.get("partner"))
    flow = (q.get("flow") or "X").strip().upper()
    if flow not in ("X", "M", "B"):
        raise ValueError("flow: X | M | B")
    freq = (q.get("freq") or "A").strip().upper()
    if freq not in ("A", "Q", "M"):
        raise ValueError("freq: A | Q | M")
    n = _int(q, "rank", 10, 3, 20)
    return answer(f"history|{reporter}|{partner}|{flow}|{freq}|{n}", lambda: build_history(reporter, partner, flow, freq, n))


# ------------------------------------------------------------------ Trade concentration

HHI_BANDS = [(1000, "unconcentrated", "Não concentrado", "Unconcentrated"),
             (1800, "moderate", "Moderadamente concentrado", "Moderately concentrated"),
             (10001, "high", "Altamente concentrado", "Highly concentrated")]
EXCLUDED_PARTNERS = {"W", "WXD", "G001"}


def hhi_band(h: float | None) -> dict | None:
    if h is None:
        return None
    for lim, code, pt, en in HHI_BANDS:
        if h < lim:
            return {"code": code, "label": en, "label_pt": pt}
    return None


def concentration(values: dict[str, float]) -> dict:
    """HHI (shares in %, 0-10,000) and top-N shares of a {partner: value} map (positive values only)."""
    vals = {k: v for k, v in values.items() if v and v > 0}
    total = sum(vals.values())
    if total <= 0:
        return {"total": None, "hhi": None, "n": 0, "ranked": []}
    ranked = sorted(vals.items(), key=lambda t: -t[1])
    shares = [v / total * 100 for _, v in ranked]
    return {"total": total, "hhi": sum(s * s for s in shares), "n": len(ranked), "ranked": ranked, "shares": shares,
            "top1": shares[0], "top3": sum(shares[:3]), "top5": sum(shares[:5]), "top10": sum(shares[:10])}


def _partner_label(code: str, bl: dict) -> tuple[str, str]:
    return area_label(code, bl.get(code))


def build_concentration(country: str, flow: str, year: int | None, by: str, source: str, n: int) -> dict:
    notes = []
    labels, ing_l, st_l = tiva.bimts_labels()
    bl = labels.get("areas") or {}
    b_first, b_last = [int(x) for x in (labels.get("time") or ["1995", "2024"])]
    year = year or b_last
    if by == "product":
        if not b_first <= year <= b_last:
            raise ValueError(f"ano: {b_first}-{b_last} para produtos (OECD BIMTS) / year: {b_first}-{b_last} for products (OECD BIMTS)")
        cube, ingested, stale = tiva.bimts(country, flow, year)
        tot_row = {k: v for k, v in (cube.get("_T") or {}).items() if k not in EXCLUDED_PARTNERS}
        overall = concentration(tot_row)
        chapters = {hs: sum(v for k, v in parts.items() if k not in EXCLUDED_PARTNERS) for hs, parts in cube.items() if hs != "_T"}
        prod = concentration(chapters)
        rows = []
        for hs, val in sorted(chapters.items(), key=lambda t: -t[1]):
            c = concentration({k: v for k, v in cube[hs].items() if k not in EXCLUDED_PARTNERS})
            if not c["n"]:
                continue
            tp = c["ranked"][0][0]
            en, pt = _partner_label(tp, bl)
            full = (labels.get("hs") or {}).get(hs, hs)
            rows.append({"hs": hs, "code": hs.replace("HS17_", ""), "label": full.split(";")[0].strip(), "label_full": full,
                         "value": _r(val), "share": _r(val / prod["total"] * 100, 2) if prod["total"] else None,
                         "partner_hhi": _r(c["hhi"], 0), "partner_band": hhi_band(c["hhi"]),
                         "top_partner": {"code": tp, "label": en, "label_pt": pt, "share": _r(c["top1"], 2)},
                         "top3_share": _r(c["top3"], 2), "n_partners": c["n"]})
        for i, r in enumerate(rows, 1):
            r["rank"] = i
        src = "OECD BIMTS (HS2017, 2-digit, balanced)"
        cen, cpt = area_label(country)
        return {"status": "ok", "by": "product", "country": country, "label": cen, "label_pt": cpt, "flow": flow, "year": year,
                "years_available": [b_first, b_last], "unit": UNIT, "total": _r(prod["total"]),
                "hhi": _r(prod["hhi"], 0), "hhi_band": hhi_band(prod["hhi"]), "n_products": prod["n"],
                "top1_share": _r(prod.get("top1"), 2), "top3_share": _r(prod.get("top3"), 2), "top5_share": _r(prod.get("top5"), 2),
                "partner_hhi_all_products": _r(overall["hhi"], 0), "rows": rows,
                "notes": notes + ["HHI por produto: concentração entre capítulos HS2; partner_hhi: concentração de parceiros em cada "
                                  "capítulo / product HHI: concentration across HS2 chapters; partner_hhi: partner concentration "
                                  "within each chapter",
                                  "Faixas de HHI: <1.000 / 1.000-1.800 / >1.800 (limiares DOJ/FTC 2023, só como guia de leitura) / "
                                  "HHI bands: <1,000 / 1,000-1,800 / >1,800 (DOJ/FTC 2023 thresholds, a reading aid only)"],
                "source": f"{BRAND} {src}", "source_pt": f"{BRAND_PT} {src}", "source_url": tiva.BIMTS_PAGE,
                "ingested_at": min(ingested, ing_l), "stale": stale or st_l, "error": None}
    # by partner
    use = source
    if use == "auto":
        use = "bimts" if b_first <= year <= b_last else "imf"
    if use == "bimts":
        if not b_first <= year <= b_last:
            raise ValueError(f"ano: {b_first}-{b_last} na OECD BIMTS (use source=imf para anos recentes) / year: "
                             f"{b_first}-{b_last} in OECD BIMTS (use source=imf for recent years)")
        by_year, ingested, stale = tiva.bimts_totals(country, flow, b_first)
        by_year = {int(y): {k: v for k, v in parts.items() if k not in EXCLUDED_PARTNERS} for y, parts in by_year.items()}
        excluded = None
        src = "OECD BIMTS (balanced, all products)"
        url = tiva.BIMTS_PAGE
    else:
        d, ingested, stale = _annual_partners(country)
        flows = d.get(imf.EXPORTS) if flow == "X" else imf.imports_of(d)[0]
        flows = flows or {}
        by_year = {}
        for code, s in flows.items():
            if not imf.is_country(code):
                continue
            for y, v in s.items():
                if y.isdigit():
                    by_year.setdefault(int(y), {})[code] = v
        excluded = None
        src = "IMF IMTS (reported, annual)"
        url = imf.PAGE
    if year not in by_year:
        avail = sorted(by_year)
        raise LookupError(f"sem dados de {country} em {year} ({src}); anos: {avail[0] if avail else '—'}-{avail[-1] if avail else '—'} / "
                          f"no data for {country} in {year} ({src}); years: {avail[0] if avail else '—'}-{avail[-1] if avail else '—'}")
    c = concentration(by_year[year])
    rows, cum = [], 0.0
    for i, ((code, v), s) in enumerate(zip(c["ranked"], c["shares"]), 1):
        cum += s
        en, pt = _partner_label(code, bl)
        if i <= n:
            rows.append({"rank": i, "code": code, "iso3": code if re.fullmatch(r"[A-Z]{3}", code) else None, "label": en,
                         "label_pt": pt, "value": _r(v), "share": _r(s, 2), "cum_share": _r(cum, 2)})
    hist = []
    for y in sorted(by_year):
        h = concentration(by_year[y])
        if h["n"]:
            tp = h["ranked"][0][0]
            hist.append({"year": y, "hhi": _r(h["hhi"], 0), "top1": tp, "top1_label": _partner_label(tp, bl)[0],
                         "top1_share": _r(h["top1"], 2), "top3_share": _r(h["top3"], 2), "top5_share": _r(h["top5"], 2),
                         "n_partners": h["n"]})
    top1 = c["ranked"][0][0] if c["n"] else None
    cen, cpt = area_label(country)
    if use == "bimts":
        notes.append("OECD BIMTS: comércio bilateral balanceado (espelho conciliado); 'resto do mundo' (WXD) excluído / OECD "
                     "BIMTS: balanced (mirror-reconciled) bilateral trade; 'rest of world' (WXD) left out")
    else:
        notes.append("FMI IMTS: valores declarados pelo país (importações CIF); grupos excluídos / IMF IMTS: values reported "
                     "by the country (imports CIF); groups left out")
    notes.append("Faixas de HHI: <1.000 / 1.000-1.800 / >1.800 (limiares DOJ/FTC 2023, só como guia de leitura) / HHI bands: "
                 "<1,000 / 1,000-1,800 / >1,800 (DOJ/FTC 2023 thresholds, a reading aid only)")
    return {"status": "ok", "by": "partner", "country": country, "label": cen, "label_pt": cpt, "flow": flow, "year": year,
            "source_id": use, "years_available": [min(by_year), max(by_year)], "unit": UNIT, "total": _r(c["total"]),
            "hhi": _r(c["hhi"], 0), "hhi_band": hhi_band(c["hhi"]), "n_partners": c["n"],
            "top1": {"code": top1, "label": _partner_label(top1, bl)[0], "label_pt": _partner_label(top1, bl)[1],
                     "share": _r(c.get("top1"), 2)} if top1 else None,
            "top3_share": _r(c.get("top3"), 2), "top5_share": _r(c.get("top5"), 2), "top10_share": _r(c.get("top10"), 2),
            "rows": rows, "history": hist, "excluded": excluded, "notes": notes,
            "source": f"{BRAND} {src}", "source_pt": f"{BRAND_PT} {src}", "source_url": url,
            "ingested_at": min(ingested, ing_l), "stale": stale or st_l, "error": None}


def h_concentration(q: dict) -> dict:
    """Trade concentration: Herfindahl-Hirschman index (shares in %, 0-10,000) and top-1/3/5/10 shares of a country's
    goods exports or imports by partner (OECD BIMTS balanced, or IMF IMTS for years BIMTS lacks), with the HHI over
    time; or by HS2 chapter (BIMTS) with each chapter's partner HHI and top partner.

    q: country= ISO3 (USA); flow= X|M (M); year= (latest BIMTS year, 2024); by= partner|product (partner); source=
    auto|bimts|imf (auto); top= partners listed, 3-250 (25)"""
    country = iso3_of(q.get("country"), "USA")
    flow = (q.get("flow") or "M").strip().upper()
    if flow not in ("X", "M"):
        raise ValueError("flow: X | M")
    by = (q.get("by") or "partner").strip().lower()
    if by not in ("partner", "product"):
        raise ValueError("by: partner | product")
    source = (q.get("source") or "auto").strip().lower()
    if source not in ("auto", "bimts", "imf"):
        raise ValueError("source: auto | bimts | imf")
    year = _int(q, "year", None, 1948, 2100)
    n = _int(q, "top", 25, 3, 250)
    return answer(f"conc|{country}|{flow}|{year}|{by}|{source}|{n}", lambda: build_concentration(country, flow, year, by, source, n))


# ------------------------------------------------------------------ meta

def build_meta() -> dict:
    st, ing1, st1 = tiva.structure()
    years = tiva.years()
    notes = []
    try:
        bl, ing2, st2 = tiva.bimts_labels()
        bimts_years = [int(x) for x in (bl.get("time") or [])] or None
    except SourceError as e:
        bl, ing2, st2, bimts_years = {}, ing1, False, None
        notes.append(f"BIMTS: {e}")
    areas = []
    for code in st["area_order"]:
        a = st["areas"][code]
        en, pt = area_label(code, a.get("label"))
        kind = "aggregate" if code in tiva.AREA_AGGREGATES else "rest" if code in REST_OF_REGION else "economy"
        groups = []
        if kind == "economy":
            groups.append("WXOECD" if a.get("parent") == "WXOECD" else "OECD")
            if code in tiva.EU27:
                groups.append("EU27_2020")
        areas.append({"code": code, "label": en, "label_pt": pt, "oecd_label": a.get("label"), "kind": kind,
                      "is_aggregate": kind == "aggregate", "groups": groups})
    industries = []
    for code, label in st["activities"].items():
        leaf = code in tiva.LEAVES
        en, pt = leaf_label(code, st["activities"])
        pt = pt[:1].upper() + pt[1:]
        industries.append({"code": code, "label": en, "label_pt": pt, "oecd_label": label, "is_leaf": leaf,
                           "parent": tiva.leaf_parent(code) if leaf else tiva.AGG_PARENT.get(code),
                           "group": GROUP_OF.get(code), "broad": broad_of(code) if leaf else None,
                           "leaves": None if leaf else list(tiva.AGG.get(code, []))})
    countries = sorted(({"iso3": c["iso3"], "label": c["en"], "label_pt": c["pt"]} for c in dsetgeo.COUNTRIES.values()),
                       key=lambda r: r["label"])
    return {
        "status": "ok", "areas": areas, "industries": industries,
        "industry_choices": [{"code": k, "label": v[0], "label_pt": v[1]} for k, v in INDUSTRY_PHRASE.items()],
        "groups": [{"code": g[0], "label": g[1], "label_pt": g[2], "leaves": g[3], "goods": all(k in tiva.GOODS for k in g[3])} for g in GROUPS],
        "broad": [{"code": b[0], "label": b[1], "label_pt": b[2]} for b in BROAD],
        "columns": [{"key": c, "label": COL_LABEL[c][0], "label_pt": COL_LABEL[c][1]} for c in COLS],
        "countries": countries,
        "datasets": {
            "tiva": {"name": st.get("name"), "version": st["version"], "years": years, "unit": UNIT, "url": tiva.PAGE},
            "bimts": {"years": bimts_years, "unit": UNIT, "hs_chapters": len((bl.get("hs") or {})) - 1 if bl.get("hs") else None},
            "imf_imts": {"annual_from": 1948, "monthly_from": 1971, "unit": UNIT, "url": imf.PAGE},
            "oecd_imts": {"freq": "M", "unit": UNIT, "adjusted": True},
            "census": {"freq": "M", "unit": UNIT, "url": census.PAGE, "country": "USA"},
            "comexstat": {"freq": "M", "unit": UNIT, "url": comexstat.PAGE, "country": "BRA"},
        },
        "defaults": {"importer": "USA", "va": "CHN", "exporter": "ALL", "industry": "GOODS", "va_sector": "ALL", "top": 5,
                     "year": years[-1], "cols": ["va", "exp", "ind", "imp"]},
        "notes": notes, "source": f"{BRAND} OECD TiVA, OECD BIMTS/IMTS, IMF IMTS, US Census, Comex Stat",
        "source_pt": f"{BRAND_PT} OCDE TiVA, OCDE BIMTS/IMTS, FMI IMTS, US Census, Comex Stat",
        "ingested_at": min(ing1, ing2), "stale": st1 or st2, "error": None,
    }


def h_meta(q: dict) -> dict:
    """ECTR reference lists: TiVA areas (economies, rest-of-region codes, aggregates, OECD/EU27 membership), the 80
    TiVA industries (labels, parents, leaves, display group, broad sector), display groups, Sankey columns, countries
    for the other tabs, and the years of each dataset.

    q: (none)"""
    return answer("meta", build_meta)


ROUTES_GET = [
    (r"^/api/econ/trade/meta$", h_meta),
    (r"^/api/econ/trade/va$", h_va),
    (r"^/api/econ/trade/vasectors$", h_vasectors),
    (r"^/api/econ/trade/latest$", h_latest),
    (r"^/api/econ/trade/history$", h_history),
    (r"^/api/econ/trade/concentration$", h_concentration),
]
