"""Eurostat dissemination API (free, no key): any dataset of the Eurostat database as a SERIES.

Id: ESTAT:<DATASET>.<value of each dimension, in the dataset's order, time excluded>, e.g.
ESTAT:PRC_HICP_MINR.M.RCH_A.TOTAL.EA (HICP euro area, annual rate). Dataset codes are lower case at Eurostat
(prc_hicp_minr); the id is upper-cased by the caller and restored here. The SDMX 2.1 path with a positional key
answers JSON-stat 2.0 (format=JSON). A bare dataset id (what search returns) answers with the key template.
Search = the public table of contents (≈10 000 datasets and tables), cached a week, every term must match.
Reuse: free, with attribution (Commission Decision 2011/833/EU).
"""

import json
import re
import xml.etree.ElementTree as ET
from datetime import date

from ..kvcache import cached
from ..net import SourceError, cached_file, get_bytes
from . import sdmx

SOURCE = "Eurostat"
PREFIX = "ESTAT"
KEY = None
API = "https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1"
TOC = "https://ec.europa.eu/eurostat/api/dissemination/catalogue/toc/txt?lang=en"
PAGE = "https://ec.europa.eu/eurostat/databrowser/view/{ds}/default/table?lang=en"
WEEK = 7 * 86400

# id, label pt, label en. The first six are EXAMPLES (verified live 2026-11-09).
CATALOGUE = [
    ("ESTAT:PRC_HICP_MINR.M.RCH_A.TOTAL.EA", "HICP zona do euro (variação anual)", "Euro-area HICP, annual rate"),
    ("ESTAT:UNE_RT_M.M.SA.TOTAL.PC_ACT.T.EA21", "Desemprego zona do euro (dessaz.)", "Euro-area unemployment rate (SA)"),
    ("ESTAT:NAMQ_10_GDP.Q.CLV_PCH_PRE.SCA.B1GQ.EA", "PIB zona do euro (var. trimestral real)", "Euro-area real GDP, q/q"),
    ("ESTAT:ERT_BIL_EUR_D.D.AVG.NAC.USD", "Euro em dólares (referência diária)", "EUR/USD daily reference rate"),
    ("ESTAT:IRT_LT_MCBY_M.M.MCBY.DE", "Juro de 10 anos Alemanha (critério de Maastricht)", "Germany 10-year yield (Maastricht)"),
    ("ESTAT:GOV_10DD_EDPT1.A.PC_GDP.S13.GD.EU27_2020", "Dívida pública UE (% PIB)", "EU government debt (% GDP)"),
    ("ESTAT:PRC_HICP_MINR.M.RCH_A.TOTAL.EU27_2020", "HICP União Europeia (variação anual)", "EU HICP, annual rate"),
    ("ESTAT:PRC_HICP_MINR.M.RCH_A.TOTAL.DE", "HICP Alemanha (variação anual)", "Germany HICP, annual rate"),
    ("ESTAT:UNE_RT_M.M.SA.TOTAL.PC_ACT.T.EU27_2020", "Desemprego União Europeia (dessaz.)", "EU unemployment rate (SA)"),
    ("ESTAT:NAMQ_10_GDP.Q.CLV_PCH_PRE.SCA.B1GQ.EU27_2020", "PIB União Europeia (var. trimestral real)", "EU real GDP, q/q"),
    ("ESTAT:IRT_LT_MCBY_M.M.MCBY.IT", "Juro de 10 anos Itália (critério de Maastricht)", "Italy 10-year yield (Maastricht)"),
    ("ESTAT:IRT_LT_MCBY_M.M.MCBY.FR", "Juro de 10 anos França (critério de Maastricht)", "France 10-year yield (Maastricht)"),
    ("ESTAT:ERT_BIL_EUR_D.D.AVG.NAC.BRL", "Euro em reais (referência diária)", "EUR/BRL daily reference rate"),
]
EXAMPLES = CATALOGUE[:6]
# Short Portuguese units for the commonest unit codes (others keep Eurostat's English label).
UNITS = {"RCH_A": "% a/a", "RCH_M": "% m/m", "RCH_A_AVG": "% a/a (média)", "PC_ACT": "% da força de trabalho",
         "CLV_PCH_PRE": "% t/t", "CLV_PCH_SM": "% a/a", "PC_GDP": "% PIB", "CP_MEUR": "€ milhões",
         "CP_MNAC": "milhões (moeda nacional)", "MCBY": "% a.a.", "I15": "índice 2015=100", "I25": "índice 2025=100"}


def _url(ds: str) -> str:
    return PAGE.format(ds=ds)


def dims(ds: str) -> list[str]:
    """Dimension ids of a dataset, in key order (time excluded), from its data structure definition (cached 7 d)."""
    def fetch():
        raw = get_bytes(f"{API}/datastructure/ESTAT/{ds.upper()}?references=none", SOURCE, timeout=60)
        root = ET.fromstring(raw)
        found = [(int(e.get("position") or 0), e.get("id")) for e in root.iter() if e.tag.endswith("}Dimension")]
        return [i for _, i in sorted(found) if i]

    try:
        return cached(f"estat:dsd:{ds}", WEEK, fetch)[0]
    except SourceError as e:
        if e.status == 404:
            raise LookupError(f"Eurostat: conjunto de dados {ds} não existe / dataset {ds} does not exist") from None
        raise


def _hint(ds: str) -> str:
    try:
        d = dims(ds)
    except (SourceError, LookupError, ET.ParseError):
        return f"{PREFIX}:{ds.upper()}.<valor de cada dimensão>"
    return sdmx.template(PREFIX, ds.upper(), d)


def parse(d: dict) -> dict:
    """JSON-stat answer for one key → cache payload {label, unit, freq, obs}."""
    title, groups = sdmx.jsonstat_series(d)
    if not groups:
        return sdmx.payload(title, "", None, [])
    g = groups[0]
    obs, pfreq = sdmx.to_obs(g["obs"])
    freq = sdmx.freq_of((g["dims"].get("freq") or ("",))[0]) or pfreq
    u, cur = g["dims"].get("unit"), g["dims"].get("currency")
    if u and u[0] == "NAC" and cur:  # exchange rates: national currency per euro
        unit = f"{cur[0]} por EUR"
    elif u:
        unit = UNITS.get(u[0]) or u[1]
    else:  # datasets without a unit dimension (e.g. irt_lt_mcby_m): a known code in another dimension
        unit = next((UNITS[c] for c, _ in g["dims"].values() if c in UNITS), "")
    parts = [lab for dim, (c, lab) in g["dims"].items() if dim not in ("freq", "unit") and lab]
    label = f"{title} — {' · '.join(parts)}" if parts else title
    return sdmx.payload(label, unit, freq, obs)


def _fetch(ds: str, key: str, start: int) -> dict:
    raw = get_bytes(f"{API}/data/{ds}/{key}?format=JSON&startPeriod={start}", SOURCE, timeout=90)
    return parse(json.loads(raw.decode("utf-8"))) if raw.strip() else sdmx.payload("", "", None, [])


def series(code: str, years: int) -> dict:
    parts = sdmx.split_key(code, PREFIX)
    ds = parts[0].lower()
    if len(parts) == 1:
        raise ValueError(f"Eurostat {ds}: informe a chave da série — {_hint(ds)} (veja os valores em {_url(ds)}) / Eurostat {ds}: provide the series key — {_hint(ds)} (see the values at {_url(ds)})")
    key = ".".join(p.upper() for p in parts[1:])
    freq = sdmx.freq_of(parts[1])  # every Eurostat dataset starts with freq
    start = sdmx.start_year(years, freq)
    try:
        data, ingested, stale = cached(f"estat:{ds}.{key}:{start}", sdmx.ttl(freq), lambda: _fetch(ds, key, start))
    except SourceError as e:
        m = re.search(r"label['\"]?\s*:\s*['\"](.*?)['\"]\s*\}", e.detail or "")
        detail = m.group(1) if m else ""
        if e.status == 404:
            raise LookupError(f"Eurostat: conjunto de dados {ds} não existe ou não tem dados para {key} / dataset {ds} does not exist or has no data for {key}") from None
        if e.status == 400:
            if "NB_FILTERS" in detail:
                raise LookupError(f"Eurostat {ds}: número de dimensões errado — use {_hint(ds)} / Eurostat {ds}: wrong number of dimensions — use {_hint(ds)}") from None
            raise LookupError(f"Eurostat {ds}: chave {key} inválida" + (f" ({detail[:200]})" if detail else "")
                                      + f" / Eurostat {ds}: invalid key {key}" + (f" ({detail[:200]})" if detail else "")) from None
        raise
    return sdmx.result(PREFIX, code, data, years, SOURCE, _url(ds), ingested, stale)


# ------------------------------------------------------------------ search (table of contents)

_toc_mem: dict = {"epoch": None, "rows": []}


def parse_toc(text: str) -> list[dict]:
    """Eurostat TOC (tab-separated, quoted) → one row per dataset/table code."""
    rows, seen = [], set()
    for line in text.splitlines()[1:]:
        cols = [c.strip().strip('"').strip() for c in line.split("\t")]
        if len(cols) < 7 or cols[2] not in ("dataset", "table") or not cols[1] or cols[1] in seen:
            continue
        seen.add(cols[1])
        upd = cols[3].split(".")
        end = sdmx.period_date(cols[6])
        rows.append({"id": f"{PREFIX}:{cols[1].upper()}", "code": cols[1], "name": cols[0], "source": SOURCE,
                     "freq": end[1] if end else None, "unit": None,
                     "updated": f"{upd[2]}-{upd[1]}-{upd[0]}" if len(upd) == 3 else None, "active": True,
                     "_end": cols[6], "_text": sdmx.norm(f"{cols[0]} {cols[1]}")})
    return rows


def toc() -> list[dict]:
    p, meta = cached_file(TOC, SOURCE, "toc.txt", WEEK)
    if _toc_mem["epoch"] != meta.get("fetched_epoch"):
        _toc_mem.update(epoch=meta.get("fetched_epoch"), rows=parse_toc(p.read_text("utf-8")))
    return _toc_mem["rows"]


def search(text: str, limit: int = 20) -> list[dict]:
    terms = sdmx.norm(text).split()
    if not terms:
        return []
    out = sdmx.search_rows(CATALOGUE, terms, SOURCE, "eurostat europa ue eu")
    hits = [r for r in toc() if all(t in r["_text"] for t in terms)]
    # Datasets still updated first, then the shorter (more general) titles.
    hits.sort(key=lambda r: (-int(r["_end"][:4]) if r["_end"][:4].isdigit() else 0, len(r["name"]), r["code"]))
    out += [{k: v for k, v in r.items() if not k.startswith("_")} for r in hits]
    return out[:limit]


def test() -> str:
    d = _fetch("prc_hicp_minr", "M.RCH_A.TOTAL.EA", date.today().year - 1)
    obs = [o for o in d["obs"] if o[1] is not None]
    if not obs:
        raise SourceError(SOURCE, "resposta sem observações / response has no observations")
    return f"HICP zona do euro {obs[-1][1]} % a/a em {obs[-1][0][:7]}"
