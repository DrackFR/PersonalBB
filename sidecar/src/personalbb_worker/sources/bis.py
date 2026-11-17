"""BIS statistics (stats.bis.org SDMX API v1, free, no key) as SERIES.

Id: BIS:<FLOW>.<value of each dimension, in the flow's key order>, e.g. BIS:WS_CBPOL.D.BR (Selic, daily). The
'WS_' of the flow may be left out (BIS:CBPOL.D.BR). Useful flows: WS_CBPOL policy rates, WS_SPP / WS_DPP / WS_CPP
property prices, WS_CREDIT_GAP credit-to-GDP gaps, WS_TC total credit, WS_DSR debt service ratios, WS_EER effective
exchange rates, WS_XRU dollar exchange rates, WS_GLI global liquidity, WS_LONG_CPI consumer prices, WS_CBTA central
bank total assets. SDMX-JSON is negotiated with the Accept header (format=jsondata answers 406). The key is checked
against the flow's structure first: a key with too many parts makes the API ignore it and send the whole flow.
Search = the flow list plus the curated ids. Terms: BIS terms of use (free reuse with attribution).
"""

import json
from datetime import date

from ..kvcache import cached
from ..net import SourceError, get_bytes
from . import sdmx

SOURCE = "BIS"
PREFIX = "BIS"
KEY = None
API = "https://stats.bis.org/api/v1"
DATA_ACCEPT = {"Accept": "application/vnd.sdmx.data+json;version=1.0.0"}
STRUCT_ACCEPT = {"Accept": "application/vnd.sdmx.structure+json;version=1.0.0"}
WEEK = 7 * 86400
# Data portal topic of each flow (for the human page).
TOPICS = {"WS_CBPOL": "CBPOL", "WS_EER": "EER", "WS_XRU": "XRU", "WS_SPP": "RPP", "WS_DPP": "RPP", "WS_CPP": "CPP",
          "WS_CREDIT_GAP": "CREDIT_GAPS", "WS_TC": "TOTAL_CREDIT", "WS_DSR": "DSR", "WS_GLI": "GLI",
          "WS_LONG_CPI": "CPI", "WS_CBTA": "CBTA", "WS_CBS_PUB": "CBS", "WS_LBS_D_PUB": "LBS",
          "WS_DEBT_SEC2_PUB": "IDS", "WS_NA_SEC_C3": "DSS", "WS_NA_SEC_DSS": "DSS", "WS_OTC_DERIV2": "OTC_DER",
          "WS_DER_OTC_TOV": "DER", "WS_XTD_DERIV": "XTD_DER"}
UNITS = {"WS_CBPOL": "% a.a.", "WS_DSR": "% da renda", "WS_CREDIT_GAP": "% do PIB (hiato: p.p.)"}
# id, label pt, label en. The first six are EXAMPLES (verified live 2026-11-09).
CATALOGUE = [
    ("BIS:WS_CBPOL.D.BR", "Juro básico Brasil (Selic meta, diário)", "Brazil policy rate (daily)"),
    ("BIS:WS_CBPOL.D.US", "Juro básico EUA (Fed funds, ponto médio)", "US policy rate (daily)"),
    ("BIS:WS_SPP.Q.BR.R.628", "Preços de imóveis residenciais Brasil (real, 2010=100)", "Brazil residential property prices, real"),
    ("BIS:WS_CREDIT_GAP.Q.BR.P.A.C", "Hiato crédito/PIB Brasil", "Brazil credit-to-GDP gap"),
    ("BIS:WS_EER.M.R.B.BR", "Câmbio efetivo real Brasil (cesta ampla)", "Brazil real effective exchange rate (broad)"),
    ("BIS:WS_TC.Q.BR.P.A.M.770.A", "Crédito total ao setor privado Brasil (% PIB)", "Brazil total credit to private sector (% GDP)"),
    ("BIS:WS_CBPOL.D.XM", "Juro básico zona do euro (BCE)", "Euro-area policy rate (ECB)"),
    ("BIS:WS_CBPOL.D.GB", "Juro básico Reino Unido", "UK policy rate"),
    ("BIS:WS_CBPOL.D.JP", "Juro básico Japão", "Japan policy rate"),
    ("BIS:WS_CBPOL.D.CN", "Juro básico China", "China policy rate"),
    ("BIS:WS_SPP.Q.US.R.628", "Preços de imóveis residenciais EUA (real, 2010=100)", "US residential property prices, real"),
    ("BIS:WS_CREDIT_GAP.Q.US.P.A.C", "Hiato crédito/PIB EUA", "US credit-to-GDP gap"),
    ("BIS:WS_CREDIT_GAP.Q.CN.P.A.C", "Hiato crédito/PIB China", "China credit-to-GDP gap"),
    ("BIS:WS_DSR.Q.BR.P", "Comprometimento de renda com dívida Brasil (setor privado)", "Brazil debt service ratio"),
    ("BIS:WS_EER.M.R.B.US", "Câmbio efetivo real EUA (cesta ampla)", "US real effective exchange rate (broad)"),
    ("BIS:WS_XRU.D.BR.BRL.A", "Real por dólar (BIS, diário)", "BRL per USD (daily)"),
    ("BIS:WS_GLI.Q.USD.3P.N.A.I.B.USD", "Crédito em dólar a não residentes fora dos EUA (liquidez global)", "USD credit to non-banks outside the US"),
    ("BIS:WS_LONG_CPI.M.BR.771", "Inflação ao consumidor Brasil (BIS, a/a)", "Brazil CPI inflation, y/y"),
]
EXAMPLES = CATALOGUE[:6]


def flows() -> dict[str, dict]:
    """{FLOW: {"id", "name", "version"}} of the BIS dataflows (cached 7 d)."""
    def fetch():
        raw = get_bytes(f"{API}/dataflow/BIS/all/latest", SOURCE, headers=STRUCT_ACCEPT)
        found = (json.loads(raw.decode("utf-8")).get("data") or {}).get("dataflows") or []
        return {f["id"].upper(): {"id": f["id"], "name": sdmx._name(f) or f["id"], "version": f.get("version")}
                for f in found if f.get("id")}

    return cached("bis:flows", WEEK, fetch)[0]


def resolve(flow: str) -> dict:
    fl = flows()
    f = fl.get(flow.upper()) or fl.get(f"WS_{flow.upper()}")
    if not f:
        raise LookupError(f"BIS: fluxo {flow} desconhecido — ex.: WS_CBPOL, WS_SPP, WS_CREDIT_GAP, WS_EER, WS_TC / unknown flow {flow} — e.g. WS_CBPOL, WS_SPP, WS_CREDIT_GAP, WS_EER, WS_TC")
    return f


def dims(flow: str) -> list[str]:
    """Key dimensions of a flow, from its data structure (cached 7 d)."""
    def fetch():
        raw = get_bytes(f"{API}/dataflow/BIS/{flow}/latest?references=datastructure", SOURCE, headers=STRUCT_ACCEPT)
        return sdmx.structure_dims(json.loads(raw.decode("utf-8")))

    out = cached(f"bis:dsd:{flow}", WEEK, fetch)[0]
    if not out:
        raise LookupError(f"BIS: estrutura de {flow} indisponível / structure of {flow} unavailable")
    return out


def _url(flow: str, version: str | None, key: str = "") -> str:
    topic = TOPICS.get(flow)
    if not topic:
        return "https://data.bis.org/topics"
    return f"https://data.bis.org/topics/{topic}/BIS,{flow},{version or '1.0'}/{key}" if key else f"https://data.bis.org/topics/{topic}"


def parse(msg: dict, flow: str = "") -> dict:
    """SDMX-JSON answer for one key → cache payload {label, unit, freq, obs}."""
    found = sdmx.sdmx_series(msg)
    if not found:
        return sdmx.payload("", "", None, [])
    s = found[0]
    obs, pfreq = sdmx.to_obs(s["obs"])
    freq = sdmx.freq_of((s["dims"].get("FREQ") or ("",))[0]) or pfreq
    title = next((s["attrs"][a][1] for a in ("TITLE", "TITLE_TS") if (s["attrs"].get(a) or ("", ""))[1]), "")
    label = f"{s['flow']} — {title}" if title and s["flow"] and s["flow"].lower() not in title.lower() else title
    return sdmx.payload(label or sdmx.sdmx_label(s), sdmx.sdmx_unit(s) or UNITS.get(flow, ""), freq, obs)


def _fetch(flow: str, key: str, start: int | None = None, last: int | None = None) -> dict:
    q = f"startPeriod={start}" if start else f"lastNObservations={last or 1}"
    raw = get_bytes(f"{API}/data/{flow}/{key}/all?{q}", SOURCE, timeout=90, headers=DATA_ACCEPT)
    return parse(json.loads(raw.decode("utf-8")), flow) if raw.strip() else sdmx.payload("", "", None, [])


def series(code: str, years: int) -> dict:
    parts = sdmx.split_key(code, PREFIX)
    f = resolve(parts[0])
    flow = f["id"]
    dl = dims(flow)
    keyparts = [p.upper() for p in parts[1:]]
    if len(keyparts) != len(dl):
        what = "informe a chave da série" if not keyparts else f"a chave tem {len(keyparts)} dimensões, {flow} usa {len(dl)}"
        what_en = "provide the series key" if not keyparts else f"the key has {len(keyparts)} dimensions, {flow} uses {len(dl)}"
        tpl = sdmx.template(PREFIX, parts[0].upper(), dl)
        raise ValueError(f"BIS {f['name']}: {what} — {tpl} / BIS {f['name']}: {what_en} — {tpl}")
    key = ".".join(keyparts)
    freq = sdmx.freq_of(keyparts[dl.index("FREQ")]) if "FREQ" in dl else None
    start = sdmx.start_year(years, freq)
    try:
        data, ingested, stale = cached(f"bis:{flow}.{key}:{start}", sdmx.ttl(freq), lambda: _fetch(flow, key, start))
    except SourceError as e:
        if e.status == 404:
            raise LookupError(f"BIS: sem dados para {flow} {key} / no data for {flow} {key}") from None
        if e.status == 400:
            raise LookupError(f"BIS rejeitou a chave {key} de {flow} / BIS rejected key {key} of {flow}") from None
        raise
    return sdmx.result(PREFIX, code, data, years, SOURCE, _url(flow, f.get("version"), key), ingested, stale)


def search(text: str, limit: int = 20) -> list[dict]:
    terms = sdmx.norm(text).split()
    if not terms:
        return []
    out = sdmx.search_rows(CATALOGUE, terms, SOURCE, "bis bri")
    seen = {r["id"] for r in out}
    for f in sorted(flows().values(), key=lambda f: f["id"]):
        sid = f"{PREFIX}:{f['id'].upper()}"
        if sid not in seen and all(t in sdmx.norm(f"{f['name']} {f['id']}") for t in terms):
            seen.add(sid)
            out.append({"id": sid, "code": f["id"], "name": f["name"], "source": SOURCE, "freq": None, "unit": None,
                        "updated": None, "active": True})
    return out[:limit]


def test() -> str:
    d = _fetch("WS_CBPOL", "M.US", last=1)
    obs = [o for o in d["obs"] if o[1] is not None]
    if not obs:
        raise SourceError(SOURCE, "resposta sem observações / response has no observations")
    return f"juro básico EUA {obs[-1][1]} % em {obs[-1][0][:7]}"
