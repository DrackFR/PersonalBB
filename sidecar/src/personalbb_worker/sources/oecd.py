"""OECD Data Explorer SDMX API (sdmx.oecd.org, free, no key) as SERIES.

Id: OECD:<FLOW>.<value of each dimension, in the flow's key order>. <FLOW> is a short alias for the flows worth
having at hand (CLI, CPI, QNA, UNE, FIN, KEI, EO, BTS, CS, MON, IND — see FLOWS), or any dataflow of the catalogue:
the part after '@' when it is unique (DF_PRICES_ALL), else the full id with '.' for '@' (DSD_PRICES.DF_PRICES_ALL).
e.g. OECD:CLI.USA.M.LI.IX._Z.AA.IX._Z.H (composite leading indicator, United States).
Data come as SDMX-JSON 1.0 (format=jsondata), latest version of the flow (empty version in the flow reference).
The API allows about 20 queries a minute and 60 an hour per IP: requests are spaced 3 s apart, data are cached
12 h (monthly/quarterly) to 7 d (annual), the catalogue and key structures a week.
Search = the OECD dataflow catalogue (≈1 500 flows) plus the curated ids. Terms: OECD terms and conditions (free
reuse with attribution, CC BY 4.0 for most data).
"""

import json
import urllib.parse
from datetime import date

from .. import net
from ..kvcache import cached
from ..net import SourceError, cached_file, get_bytes
from . import sdmx

SOURCE = "OECD"
PREFIX = "OECD"
KEY = None
API = "https://sdmx.oecd.org/public/rest"
STRUCT_ACCEPT = "application/vnd.sdmx.structure+json; charset=utf-8; version=1.0"
WEEK = 7 * 86400
net.MIN_INTERVAL.setdefault(SOURCE, 3.0)  # ≈20 queries a minute

_STES = ["REF_AREA", "FREQ", "MEASURE", "UNIT_MEASURE", "ACTIVITY", "ADJUSTMENT", "TRANSFORMATION", "TIME_HORIZ",
         "METHODOLOGY"]
# alias → (agency, dataflow id, key dimensions or None = read from the structure, label pt)
FLOWS = {
    "CLI": ("OECD.SDD.STES", "DSD_STES@DF_CLI", _STES, "Indicadores antecedentes compostos (CLI)"),
    "FIN": ("OECD.SDD.STES", "DSD_STES@DF_FINMARK", _STES, "Mercado financeiro: juros curto/longo, ações, câmbio real"),
    "BTS": ("OECD.SDD.STES", "DSD_STES@DF_BTS", _STES, "Sondagens empresariais (confiança)"),
    "CS": ("OECD.SDD.STES", "DSD_STES@DF_CS", _STES, "Sondagens do consumidor (confiança)"),
    "MON": ("OECD.SDD.STES", "DSD_STES@DF_MONAGG", _STES, "Agregados monetários"),
    "IND": ("OECD.SDD.STES", "DSD_STES@DF_INDSERV", _STES, "Produção, vendas e encomendas"),
    "KEI": ("OECD.SDD.STES", "DSD_KEI@DF_KEI", None, "Indicadores econômicos de curto prazo (KEI)"),
    "CPI": ("OECD.SDD.TPS", "DSD_PRICES@DF_PRICES_ALL",
            ["REF_AREA", "FREQ", "METHODOLOGY", "MEASURE", "UNIT_MEASURE", "EXPENDITURE", "ADJUSTMENT", "TRANSFORMATION"],
            "Preços ao consumidor (CPI/HICP)"),
    "QNA": ("OECD.SDD.NAD", "DSD_NAMAIN1@DF_QNA",
            ["FREQ", "ADJUSTMENT", "REF_AREA", "SECTOR", "COUNTERPART_SECTOR", "TRANSACTION", "INSTR_ASSET", "ACTIVITY",
             "EXPENDITURE", "UNIT_MEASURE", "PRICE_BASE", "TRANSFORMATION", "TABLE_IDENTIFIER"],
            "Contas nacionais trimestrais (PIB)"),
    "UNE": ("OECD.SDD.TPS", "DSD_LFS@DF_IALFS_UNE_M",
            ["REF_AREA", "MEASURE", "UNIT_MEASURE", "TRANSFORMATION", "ADJUSTMENT", "SEX", "AGE", "ACTIVITY", "FREQ"],
            "Desemprego mensal"),
    "EO": ("OECD.ECO.MAD", "DSD_EO@DF_EO", ["REF_AREA", "MEASURE", "FREQ"], "Economic Outlook (com projeções)"),
}
# id, label pt, label en. The first six are EXAMPLES (verified live 2026-11-09).
CATALOGUE = [
    ("OECD:CLI.USA.M.LI.IX._Z.AA.IX._Z.H", "CLI OCDE — Estados Unidos", "OECD CLI — United States"),
    ("OECD:CPI.USA.M.N.CPI.PA._T.N.GY", "Inflação ao consumidor EUA (a/a)", "US CPI inflation, y/y"),
    ("OECD:QNA.Q.Y.USA.S1.S1.B1GQ._Z._Z._Z.PC.L.G1.T0102", "PIB real EUA (var. trimestral)", "US real GDP, q/q"),
    ("OECD:UNE.USA.UNE_LF_M.PT_LF_SUB._Z.Y._T.Y_GE15._Z.M", "Desemprego EUA (OCDE, dessaz.)", "US unemployment rate (SA)"),
    ("OECD:FIN.USA.M.IRLT.PA._Z._Z._Z._Z.N", "Juro de longo prazo EUA (10 anos)", "US long-term interest rate"),
    ("OECD:EO.USA.GDPV_ANNPCT.A", "PIB real EUA — Economic Outlook (com projeções)", "US real GDP growth — Economic Outlook"),
    ("OECD:CLI.G20.M.LI.IX._Z.AA.IX._Z.H", "CLI OCDE — G20", "OECD CLI — G20"),
    ("OECD:CLI.BRA.M.LI.IX._Z.AA.IX._Z.H", "CLI OCDE — Brasil", "OECD CLI — Brazil"),
    ("OECD:FIN.USA.M.IR3TIB.PA._Z._Z._Z._Z.N", "Juro de curto prazo EUA (3 meses)", "US short-term interest rate"),
    ("OECD:CPI.OECD.M.N.CPI.PA._T.N.GY", "Inflação ao consumidor OCDE (a/a)", "OECD CPI inflation, y/y"),
    ("OECD:EO.BRA.GDPV_ANNPCT.A", "PIB real Brasil — Economic Outlook (com projeções)", "Brazil real GDP growth — Economic Outlook"),
]
EXAMPLES = CATALOGUE[:6]


def _accept() -> dict:
    return {"Accept": STRUCT_ACCEPT}


# ------------------------------------------------------------------ dataflow catalogue

_cat_mem: dict = {"epoch": None, "by_id": {}, "by_df": {}, "rows": []}


def index_flows(flows: list[dict]) -> dict:
    """Catalogue stubs → {"by_id": {ID: flow}, "by_df": {DF part: flow, only when unique}, "rows": [flow]}; each flow
    {"agency", "id", "name", "token"} where token is the shortest id form usable after OECD:."""
    by_id, df_count = {}, {}
    for f in flows:
        fid = f.get("id") or ""
        if not fid or fid.upper() in by_id:
            continue
        by_id[fid.upper()] = {"agency": f.get("agencyID") or "", "id": fid, "name": sdmx._name(f) or fid}
        df = fid.split("@")[-1].upper()
        df_count[df] = df_count.get(df, 0) + 1
    by_df = {}
    for up, f in by_id.items():
        df = up.split("@")[-1]
        f["token"] = df if df_count[df] == 1 else up.replace("@", ".")
        if df_count[df] == 1:
            by_df[df] = f
    return {"by_id": by_id, "by_df": by_df, "rows": list(by_id.values())}


def catalogue() -> dict:
    p, meta = cached_file(f"{API}/dataflow/all/all/latest?detail=allstubs", SOURCE, "dataflows.json", WEEK,
                          headers=_accept())
    if _cat_mem["epoch"] != meta.get("fetched_epoch"):
        flows = (json.loads(p.read_text("utf-8")).get("data") or {}).get("dataflows") or []
        _cat_mem.update(epoch=meta.get("fetched_epoch"), **index_flows(flows))
    return _cat_mem


def resolve(parts: list[str]) -> tuple[str, str, list[str] | None, int, str]:
    """(agency, dataflow id, dims or None, number of id parts naming the flow, flow label) for OECD:<parts>."""
    head = parts[0].upper()
    if head in FLOWS:
        agency, fid, dims, label = FLOWS[head]
        return agency, fid, dims, 1, label
    cat = catalogue()
    if len(parts) > 1 and f"{head}@{parts[1].upper()}" in cat["by_id"]:
        f = cat["by_id"][f"{head}@{parts[1].upper()}"]
        return f["agency"], f["id"], None, 2, f["name"]
    f = cat["by_df"].get(head) or (cat["by_id"].get(head) if "@" not in head else None)
    if f:
        return f["agency"], f["id"], None, 1, f["name"]
    raise LookupError(f"OECD: fluxo {parts[0]} desconhecido — use {', '.join(FLOWS)} ou um fluxo do catálogo (ECON <termos>) / OECD: unknown flow {parts[0]} — use {', '.join(FLOWS)} or a catalog flow (ECON <terms>)")


def dims(agency: str, fid: str) -> list[str]:
    """Key dimensions of a dataflow, from its data structure (cached 7 d)."""
    def fetch():
        raw = get_bytes(f"{API}/dataflow/{agency}/{fid}/latest?references=datastructure", SOURCE, headers=_accept())
        return sdmx.structure_dims(json.loads(raw.decode("utf-8")))

    out = cached(f"oecd:dsd:{agency}:{fid}", WEEK, fetch)[0]
    if not out:
        raise LookupError(f"OECD: estrutura de {fid} indisponível / OECD: structure of {fid} unavailable")
    return out


# ------------------------------------------------------------------ series

def _url(agency: str, fid: str, key: str = "") -> str:
    q = {"df[ds]": "dsDisseminateFinalDMZ", "df[id]": fid, "df[ag]": agency}
    if key:
        q["dq"] = key
    return "https://data-explorer.oecd.org/vis?" + urllib.parse.urlencode(q)


def parse(msg: dict) -> dict:
    """SDMX-JSON answer for one key → cache payload {label, unit, freq, obs}."""
    found = sdmx.sdmx_series(msg)
    if not found:
        return sdmx.payload("", "", None, [])
    s = found[0]
    obs, pfreq = sdmx.to_obs(s["obs"])
    freq = sdmx.freq_of((s["dims"].get("FREQ") or s["attrs"].get("FREQ") or ("",))[0]) or pfreq
    return sdmx.payload(sdmx.sdmx_label(s), sdmx.sdmx_unit(s), freq, obs)


def _fetch(agency: str, fid: str, key: str, start: int) -> dict:
    raw = get_bytes(f"{API}/data/{agency},{fid},/{key}?startPeriod={start}&format=jsondata", SOURCE, timeout=90)
    return parse(json.loads(raw.decode("utf-8"))) if raw.strip() else sdmx.payload("", "", None, [])


def series(code: str, years: int) -> dict:
    parts = sdmx.split_key(code, PREFIX)
    agency, fid, dl, used, flabel = resolve(parts)
    head = ".".join(parts[:used])
    dl = dl or dims(agency, fid)
    keyparts = [p.upper() for p in parts[used:]]
    if len(keyparts) != len(dl):
        what, what_en = (("informe a chave da série", "provide the series key") if not keyparts else
                         (f"a chave tem {len(keyparts)} dimensões, {fid} usa {len(dl)}",
                          f"the key has {len(keyparts)} dimensions, {fid} uses {len(dl)}"))
        tpl = sdmx.template(PREFIX, head.upper(), dl)
        raise ValueError(f"OECD {flabel}: {what} — {tpl} (veja os valores em {_url(agency, fid)})"
                         f" / OECD {flabel}: {what_en} — {tpl} (see the values at {_url(agency, fid)})")
    key = ".".join(keyparts)
    freq = sdmx.freq_of(keyparts[dl.index("FREQ")]) if "FREQ" in dl else None
    start = sdmx.start_year(years, freq)
    try:
        data, ingested, stale = cached(f"oecd:{fid}.{key}:{start}", sdmx.ttl(freq), lambda: _fetch(agency, fid, key, start))
    except SourceError as e:
        if e.status == 404:
            raise LookupError(f"OECD: sem dados para {fid} {key} / OECD: no data for {fid} {key}") from None
        if e.status == 400:
            raise LookupError(f"OECD rejeitou a chave {key} de {fid} / OECD rejected key {key} of {fid}") from None
        if e.status == 429:
            raise SourceError(SOURCE, "limite de consultas da OCDE atingido (≈20/min, 60/h) — tente mais tarde / OECD query limit reached (≈20/min, 60/h) — try again later", 429) from None
        raise
    return sdmx.result(PREFIX, code, data, years, SOURCE, _url(agency, fid, key), ingested, stale)


# ------------------------------------------------------------------ search, test

def search(text: str, limit: int = 20) -> list[dict]:
    terms = sdmx.norm(text).split()
    if not terms:
        return []
    out = sdmx.search_rows(CATALOGUE, terms, SOURCE, "oecd ocde")
    cat = catalogue()
    for a, (_, fid, _, label) in FLOWS.items():
        en = (cat["by_id"].get(fid.upper()) or {}).get("name", "")
        if all(t in sdmx.norm(f"{label} {en} {fid} {a}") for t in terms):
            out.append({"id": f"OECD:{a}", "code": a, "name": f"{label} — {fid}", "source": SOURCE, "freq": None,
                        "unit": None, "updated": None, "active": True})
    hits = [f for f in cat["rows"] if all(t in sdmx.norm(f"{f['name']} {f['id']}") for t in terms)]
    hits.sort(key=lambda f: (not f["agency"].startswith("OECD"), len(f["name"]), f["id"]))
    seen = {r["id"] for r in out}
    for f in hits:
        sid = f"{PREFIX}:{f['token']}"
        if sid not in seen:
            seen.add(sid)
            out.append({"id": sid, "code": f["token"], "name": f["name"], "source": SOURCE, "freq": None, "unit": None,
                        "updated": None, "active": True})
    return out[:limit]


def test() -> str:
    d = _fetch("OECD.SDD.STES", "DSD_STES@DF_CLI", "USA.M.LI.IX._Z.AA.IX._Z.H", date.today().year - 1)
    obs = [o for o in d["obs"] if o[1] is not None]
    if not obs:
        raise SourceError(SOURCE, "resposta sem observações / response without observations")
    return f"CLI EUA {round(obs[-1][1], 2)} em {obs[-1][0][:7]}"
