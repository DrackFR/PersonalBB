"""World Bank Indicators API v2 (keyless): World Development Indicators by country, for SERIES.

Id: WB:<INDICATOR>.<COUNTRY> — the last dot-segment is the country, ISO-3 (BRA, USA), ISO-2 (BR) or a World Bank
aggregate (WLD world, EUU European Union, LCN Latin America & Caribbean, HIC high income…). The API is
case-insensitive, so the upper-cased ids SERIES sends work as they are; the WDI catalogue (cached a week) restores
the 27 lower-case indicator codes (per_allsp.*, social protection) for display and links.

search() looks through the WDI catalogue (≈1 500 indicators, source=2): every term must match the name or the code,
the most used macro indicators first. A term naming a country (an ISO-3 code typed in capitals, a one-word country
name, Brasil/EUA…) picks the country of the returned ids; otherwise they point at Brazil (.BRA), this terminal's
home market — swap the suffix for any other country. Data: CC BY 4.0 (World Bank terms of use for datasets).
"""

import re
import unicodedata
import urllib.parse
from datetime import date

from ..kvcache import cached
from ..net import SourceError, get_json

SOURCE = "World Bank"
PREFIX = "WB"
KEY = None
API = "https://api.worldbank.org/v2"
LABEL = "World Bank WDI"
DAY = 86400
EXAMPLES = [
    ("WB:NY.GDP.MKTP.KD.ZG.BRA", "PIB real, var. % a/a — Brasil", "Real GDP growth — Brazil"),
    ("WB:FP.CPI.TOTL.ZG.WLD", "Inflação ao consumidor, % a/a — mundo", "Consumer price inflation — world"),
    ("WB:NY.GDP.PCAP.CD.USA", "PIB per capita, US$ correntes — EUA", "GDP per capita, current US$ — United States"),
    ("WB:SL.UEM.TOTL.ZS.BRA", "Desemprego, % da força de trabalho (OIT) — Brasil", "Unemployment, % of labour force (ILO) — Brazil"),
    ("WB:NE.EXP.GNFS.ZS.CHN", "Exportações de bens e serviços, % do PIB — China", "Exports of goods and services, % of GDP — China"),
    ("WB:BX.KLT.DINV.WD.GD.ZS.BR", "IDP, entradas líquidas, % do PIB — Brasil (código ISO-2)", "FDI net inflows, % of GDP — Brazil (ISO-2 code)"),
]

# Ranked first in search(): the indicators a macro terminal reaches for most.
POPULAR = [
    "NY.GDP.MKTP.KD.ZG", "NY.GDP.MKTP.CD", "NY.GDP.PCAP.CD", "NY.GDP.PCAP.KD.ZG", "NY.GDP.PCAP.PP.CD", "FP.CPI.TOTL.ZG",
    "NY.GDP.DEFL.KD.ZG", "SL.UEM.TOTL.ZS", "SP.POP.TOTL", "SP.POP.GROW", "NE.EXP.GNFS.ZS", "NE.IMP.GNFS.ZS",
    "NE.TRD.GNFS.ZS", "BN.CAB.XOKA.GD.ZS", "BX.KLT.DINV.WD.GD.ZS", "GC.DOD.TOTL.GD.ZS", "GC.REV.XGRT.GD.ZS",
    "GC.XPN.TOTL.GD.ZS", "FR.INR.RINR", "FR.INR.LEND", "FM.LBL.BMNY.GD.ZS", "FS.AST.PRVT.GD.ZS", "PA.NUS.FCRF",
    "FI.RES.TOTL.CD", "NE.GDI.TOTL.ZS", "NY.GNS.ICTR.ZS", "NV.IND.MANF.ZS", "SI.POV.GINI", "SP.DYN.LE00.IN",
]
_POP_RANK = {c: i for i, c in enumerate(POPULAR)}
# Search words that name a country but are not World Bank country names.
COUNTRY_WORDS = {"brasil": "BRA", "brazil": "BRA", "eua": "USA", "usa": "USA", "mundo": "WLD", "mundial": "WLD",
                 "china": "CHN", "alemanha": "DEU", "japao": "JPN", "mexico": "MEX", "argentina": "ARG", "chile": "CHL",
                 "india": "IND", "franca": "FRA", "italia": "ITA", "espanha": "ESP", "canada": "CAN", "russia": "RUS",
                 "colombia": "COL", "peru": "PER", "uruguai": "URY", "paraguai": "PRY", "coreia": "KOR",
                 "reino-unido": "GBR", "uk": "GBR", "zona-do-euro": "EMU", "ue": "EUU", "latam": "LCN"}


def norm(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower()


def unit_of(name: str) -> str:
    """The unit World Bank writes in the indicator name: its first parenthetical ('GDP growth (annual %)' → 'annual %';
    'Unemployment, total (% of total labor force) (modeled ILO estimate)' → '% of total labor force')."""
    m = re.search(r"\(([^()]*)\)", name or "")
    return m.group(1).strip() if m else ""


def _wb(path: str, **params):
    """GET a v2 endpoint as JSON: (page header, rows). The API answers errors with HTTP 200 and a message list."""
    q = urllib.parse.urlencode({"format": "json", **params})
    d = get_json(f"{API}/{path}?{q}", SOURCE, timeout=60)
    if isinstance(d, list) and d and isinstance(d[0], dict) and "message" in d[0]:
        msg = "; ".join(str(m.get("value") or m.get("key")) for m in d[0]["message"] if isinstance(m, dict))
        raise LookupError(f"World Bank: {msg or 'parâmetro inválido / invalid parameter'}")
    if not isinstance(d, list) or len(d) < 2 or not isinstance(d[0], dict):
        raise SourceError(SOURCE, "resposta inesperada / unexpected response")
    return d[0], d[1] or []


# ------------------------------------------------------------------ catalogues

def countries() -> dict[str, dict]:
    """ISO-3 (or aggregate code) → {"name", "iso2", "region", "aggregate"}; cached 30 days."""
    def fetch():
        _, rows = _wb("country", per_page=500)
        return {r["id"]: {"name": (r.get("name") or r["id"]).strip(), "iso2": r.get("iso2Code") or "",
                          "region": ((r.get("region") or {}).get("value") or "").strip(),
                          "aggregate": ((r.get("region") or {}).get("value") or "").strip() == "Aggregates"}
                for r in rows if r.get("id")}

    data, _, _ = cached("wb:countries", 30 * DAY, fetch)
    return data


def resolve_country(code: str) -> str | None:
    """ISO-3/aggregate code for an ISO-3 or ISO-2 code, else None."""
    cs = countries()
    up = code.upper()
    if up in cs:
        return up
    return next((k for k, v in cs.items() if v["iso2"].upper() == up), None)


def catalog() -> list[dict]:
    """WDI indicators: [{"id", "name", "unit", "topics"}]; cached a week (the source note is dropped)."""
    def fetch():
        _, rows = _wb("source/2/indicator", per_page=5000)
        return [{"id": r["id"], "name": (r.get("name") or r["id"]).strip(), "unit": (r.get("unit") or "").strip(),
                 "topics": ", ".join((t.get("value") or "").strip() for t in r.get("topics") or [] if isinstance(t, dict))}
                for r in rows if r.get("id")]

    data, _, _ = cached("wb:wdi-catalog", 7 * DAY, fetch)
    return data


def real_indicator(code: str) -> str:
    """Original spelling of an indicator id (the catalogue knows the lower-case ones); unknown → as given."""
    try:
        cat = catalog()
    except SourceError:
        return code
    up = code.upper()
    return next((r["id"] for r in cat if r["id"].upper() == up), code)


# ------------------------------------------------------------------ series

def _date(period: str) -> tuple[str, str] | None:
    """('A'|'Q'|'M', ISO date) for '2025', '2025Q1', '2025M01'."""
    p = (period or "").strip().upper()
    if re.fullmatch(r"\d{4}", p):
        return "A", f"{p}-12-31"
    m = re.fullmatch(r"(\d{4})Q([1-4])", p)
    if m:
        return "Q", f"{m.group(1)}-{3 * int(m.group(2)) - 2:02d}-01"
    m = re.fullmatch(r"(\d{4})M(\d{2})", p)
    if m:
        return "M", f"{m.group(1)}-{m.group(2)}-01"
    return None


def parse(rows: list[dict]) -> dict:
    """Indicator rows of one country → {"name", "indicator", "country", "iso3", "freq", "obs": [[date, value], …]},
    ascending, without the empty years before the first and after the last value."""
    obs, freq = [], None
    for r in rows:
        d = _date(r.get("date"))
        if not d:
            continue
        freq = freq or d[0]
        v = r.get("value")
        obs.append([d[1], float(v) if v is not None else None])
    obs.sort()
    while obs and obs[-1][1] is None:
        obs.pop()
    while obs and obs[0][1] is None:
        obs.pop(0)
    first = rows[0] if rows else {}
    return {"name": ((first.get("indicator") or {}).get("value") or "").strip(),
            "indicator": (first.get("indicator") or {}).get("id"), "country": ((first.get("country") or {}).get("value") or "").strip(),
            "iso3": first.get("countryiso3code") or None, "freq": freq or "A", "obs": obs}


def trim(obs: list, freq: str, years: int) -> list:
    """Observations of the last `years` years; annual series keep at least 15 years."""
    n = max(years, 15) if freq == "A" else years
    t = date.today()
    cutoff = date(t.year - n, t.month, min(t.day, 28)).isoformat()
    return [o for o in obs if o[0] >= cutoff]


def split(code: str) -> tuple[str, str]:
    ind, _, ctry = code.strip().rpartition(".")
    if not ind or not re.fullmatch(r"[A-Za-z0-9]{2,3}", ctry):
        raise ValueError("WB:<indicador>.<país ISO-3/ISO-2>, ex.: WB:NY.GDP.MKTP.KD.ZG.BRA / WB:<indicator>.<country ISO-3/ISO-2>, e.g. WB:NY.GDP.MKTP.KD.ZG.BRA")
    return ind, ctry


def series(code: str, years: int) -> dict:
    ind, ctry = split(code)
    try:
        iso = resolve_country(ctry)
    except SourceError:
        iso = ctry.upper()  # country list unreachable: the API takes ISO-2 and ISO-3 alike
    if iso is None:
        raise LookupError(f"World Bank: país ou agregado {ctry} desconhecido (use ISO-3, ex.: BRA, USA, WLD) / unknown country or aggregate {ctry} (use ISO-3, e.g. BRA, USA, WLD)")

    def fetch():
        try:
            head, rows = _wb(f"country/{iso}/indicator/{urllib.parse.quote(ind)}", per_page=20000)
        except LookupError:
            raise LookupError(f"World Bank: indicador {ind} desconhecido (ou sem dados para {iso}) / unknown indicator {ind} (or no data for {iso})") from None
        if not rows:
            raise LookupError(f"World Bank: sem dados de {ind} para {iso} / no {ind} data for {iso}")
        return {**parse(rows), "lastupdated": head.get("lastupdated")}

    data, ingested, stale = cached(f"wb:{ind.upper()}.{iso}", 7 * DAY, fetch)
    real = data.get("indicator") or real_indicator(ind)
    obs = trim(data["obs"], data["freq"], years)
    try:
        iso2 = countries().get(iso, {}).get("iso2")
    except SourceError:
        iso2 = None
    url = f"https://data.worldbank.org/indicator/{real}" + (f"?locations={iso2}" if iso2 else "")
    return {"id": f"{PREFIX}:{code}", "label": f"{data['name'] or real} — {data['country'] or iso}",
            "unit": unit_of(data["name"]), "freq": data["freq"], "obs": [{"date": d, "value": v} for d, v in obs],
            "source": LABEL, "url": url, "ingested_at": ingested, "stale": stale, "error": None}


# ------------------------------------------------------------------ search

def _country_term(tokens: list[str]) -> tuple[str | None, list[str]]:
    """(country picked by a search token, the other tokens)."""
    try:
        cs = countries()
    except SourceError:
        cs = {}
    names = {norm(v["name"]): k for k, v in cs.items() if " " not in v["name"] and "," not in v["name"]}
    for i, tok in enumerate(tokens):
        n = norm(tok)
        iso = (tok.upper() if len(tok) == 3 and tok.isupper() and tok.upper() in cs else None) \
            or COUNTRY_WORDS.get(n) or names.get(n)
        if iso and len(tokens) > 1:
            return iso, tokens[:i] + tokens[i + 1:]
    return None, tokens


def search(text: str, limit: int = 20) -> list[dict]:
    iso, tokens = _country_term((text or "").split())
    terms = [norm(t) for t in tokens]
    if not terms:
        return []
    iso = iso or "BRA"
    try:
        cname = countries().get(iso, {}).get("name") or iso
    except SourceError:
        cname = iso
    hits = [r for r in catalog() if all(t in norm(f"{r['name']} {r['id']} {r['topics']}") for t in terms)]
    hits.sort(key=lambda r: (_POP_RANK.get(r["id"], len(POPULAR)), len(r["name"]), r["name"]))
    return [{"id": f"{PREFIX}:{r['id'].upper()}.{iso}", "code": f"{r['id'].upper()}.{iso}", "name": f"{r['name']} — {cname}",
             "source": LABEL, "freq": "A", "unit": r["unit"] or unit_of(r["name"]), "updated": None, "active": True}
            for r in hits[:limit]]


def test() -> str:
    _, rows = _wb("country/BRA/indicator/NY.GDP.MKTP.KD.ZG", mrnev=1)
    if not rows or not isinstance(rows[0].get("value"), (int, float)):
        raise SourceError(SOURCE, "resposta sem dados / response has no data")
    r = rows[0]
    return f"PIB real do Brasil {r['value']:.2f}% em {r.get('date')} (WDI)"
