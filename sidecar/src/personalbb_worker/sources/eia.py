"""EIA (US Energy Information Administration) API v2 — SERIES EIA:<alias> or EIA:<APIv1 series id>.

Aliases (EIA:WTI, EIA:BRENT, EIA:HENRYHUB, EIA:CRUDESTOCKS, EIA:GASOLINE, EIA:ELECPRICE…) map to a v2 route with
its facets and data column; they use only letters so CALC formulas can reference them. Any other code is read as
an APIv1 series id (EIA:PET.RWTC.D, EIA:NG.RNGWHHD.W, EIA:ELEC.PRICE.US-ALL.M) through v2's /seriesid
translation. Key required (EIA_API_KEY, free). One response holds at most 5 000 rows: the newest are asked
first. Dates: daily/weekly = the day, monthly = first day, quarterly = first day of the quarter, annual = 31 Dec.
"""

import math
import re
import unicodedata
import urllib.parse
from datetime import date, timedelta

from .. import config, secrets
from ..kvcache import cached
from ..net import SourceError, get_json

SOURCE = "EIA"
PREFIX = "EIA"
KEY = "EIA_API_KEY"
KEY_REQUIRED = True
API = "https://api.eia.gov/v2"
TTL = {"D": 6 * 3600, "W": 12 * 3600, "M": 12 * 3600, "Q": 12 * 3600, "A": 7 * 86400}
FREQ = {"daily": "D", "weekly": "W", "monthly": "M", "quarterly": "Q", "annual": "A"}
FREQ_NAME = {v: k for k, v in FREQ.items()}
DNAV = "https://www.eia.gov/dnav/{db}/hist/LeafHandler.ashx?n={db_up}&s={s}&f={f}"

# alias: route, frequency, data column, facets, label pt, label en, unit, page
ALIASES = {
    "WTI": ("petroleum/pri/spt", "D", "value", {"series": "RWTC"},
        "Petróleo WTI spot (Cushing)", "WTI crude oil spot (Cushing, OK)", "US$/barril", "PET:RWTC"),
    "BRENT": ("petroleum/pri/spt", "D", "value", {"series": "RBRTE"},
        "Petróleo Brent spot (Europa)", "Brent crude oil spot (Europe)", "US$/barril", "PET:RBRTE"),
    "HENRYHUB": ("natural-gas/pri/fut", "D", "value", {"series": "RNGWHHD"},
        "Gás natural Henry Hub spot", "Henry Hub natural gas spot", "US$/MMBtu", "NG:RNGWHHD"),
    "CRUDESTOCKS": ("petroleum/stoc/wstk", "W", "value", {"series": "WCESTUS1"},
        "Estoques comerciais de petróleo (ex-SPR)", "Commercial crude oil stocks excl. SPR", "mil barris", "PET:WCESTUS1"),
    "SPR": ("petroleum/stoc/wstk", "W", "value", {"series": "WCSSTUS1"},
        "Reserva estratégica de petróleo (SPR)", "Strategic Petroleum Reserve stocks", "mil barris", "PET:WCSSTUS1"),
    "CUSHING": ("petroleum/stoc/wstk", "W", "value", {"series": "W_EPC0_SAX_YCUOK_MBBL"},
        "Estoques de petróleo em Cushing", "Cushing, OK crude oil stocks", "mil barris", "PET:W_EPC0_SAX_YCUOK_MBBL"),
    "GASSTOCKS": ("petroleum/stoc/wstk", "W", "value", {"series": "WGTSTUS1"},
        "Estoques de gasolina", "Total motor gasoline stocks", "mil barris", "PET:WGTSTUS1"),
    "DISTSTOCKS": ("petroleum/stoc/wstk", "W", "value", {"series": "WDISTUS1"},
        "Estoques de destilados", "Distillate fuel oil stocks", "mil barris", "PET:WDISTUS1"),
    "CRUDEPROD": ("petroleum/sum/sndw", "W", "value", {"series": "WCRFPUS2"},
        "Produção de petróleo (semanal)", "Crude oil field production (weekly)", "mil barris/dia", "PET:WCRFPUS2"),
    "REFUTIL": ("petroleum/sum/sndw", "W", "value", {"series": "WPULEUS3"},
        "Utilização das refinarias", "Refinery utilization", "%", "PET:WPULEUS3"),
    "GASOLINE": ("petroleum/pri/gnd", "W", "value", {"series": "EMM_EPMR_PTE_NUS_DPG"},
        "Gasolina comum no varejo (média EUA)", "Regular gasoline retail price (US)", "US$/galão", "PET:EMM_EPMR_PTE_NUS_DPG"),
    "DIESEL": ("petroleum/pri/gnd", "W", "value", {"series": "EMD_EPD2D_PTE_NUS_DPG"},
        "Diesel no varejo (média EUA)", "On-highway diesel retail price (US)", "US$/galão", "PET:EMD_EPD2D_PTE_NUS_DPG"),
    "NGSTORAGE": ("natural-gas/stor/wkly", "W", "value", {"series": "NW2_EPG0_SWO_R48_BCF"},
        "Estoques de gás natural (Lower 48)", "Working gas in storage, Lower 48", "bcf", "NG:NW2_EPG0_SWO_R48_BCF"),
    "ELECPRICE": ("electricity/retail-sales", "M", "price", {"stateid": "US", "sectorid": "ALL"},
        "Preço médio da eletricidade no varejo (EUA)", "Average retail electricity price (US, all sectors)", "cents/kWh", None),
    "ELECGEN": ("electricity/electric-power-operational-data", "M", "generation", {"location": "US", "sectorid": "99", "fueltypeid": "ALL"},
        "Geração líquida de eletricidade (EUA)", "Net electricity generation (US, all fuels)", "mil MWh", None),
}
EXAMPLES = [
    ("EIA:WTI", "Petróleo WTI spot", "WTI crude spot"),
    ("EIA:BRENT", "Petróleo Brent spot", "Brent crude spot"),
    ("EIA:HENRYHUB", "Gás natural Henry Hub", "Henry Hub natural gas"),
    ("EIA:CRUDESTOCKS", "Estoques de petróleo (ex-SPR)", "Crude oil stocks excl. SPR"),
    ("EIA:GASOLINE", "Gasolina no varejo", "Retail gasoline"),
    ("EIA:ELECPRICE", "Preço da eletricidade no varejo", "Retail electricity price"),
]
_V1 = re.compile(r"^[A-Z0-9_]+(\.[A-Z0-9_\-]+)+$")


def _norm(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower()


def _num(v) -> float | None:
    try:
        x = float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _key() -> str:
    key = config.EIA_API_KEY
    if not key:
        raise SourceError(SOURCE, secrets.no_key_text(KEY) if secrets.isolated() else f"sem chave — cadastre {KEY} em SOURCES / no key — save {KEY} in SOURCES")
    return key


def period_date(p: str, freq: str) -> str | None:
    p = (p or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", p):
        return p
    if re.match(r"^\d{4}-\d{2}$", p):
        return f"{p}-01"
    m = re.match(r"^(\d{4})-?Q([1-4])$", p.upper())
    if m:
        return f"{m.group(1)}-{3 * int(m.group(2)) - 2:02d}-01"
    if re.match(r"^\d{4}$", p):
        return f"{p}-12-31" if freq in ("A", "") else f"{p}-01-01"
    return None


def _start(freq: str, years: int) -> str:
    d = date.today() - timedelta(days=round(365.25 * (max(years, 15) if freq == "A" else years)) + 7)
    if freq == "A":
        return str(d.year)
    if freq == "Q":
        return f"{d.year}-Q{(d.month + 2) // 3}"
    return d.strftime("%Y-%m") if freq == "M" else d.isoformat()


def _params(freq: str, column: str, facets: dict, years: int, length: int = 5000) -> list[tuple[str, str]]:
    p = [("api_key", _key()), ("frequency", FREQ_NAME[freq]), ("data[0]", column)]
    p += [(f"facets[{k}][]", v) for k, v in facets.items()]
    if years:
        p.append(("start", _start(freq, years)))
    p += [("sort[0][column]", "period"), ("sort[0][direction]", "desc"), ("offset", "0"), ("length", str(length))]
    return p


def _get(url: str, code: str) -> dict:
    """GET a v2 URL (it carries the key: never quoted); 404 = unknown series, 401/403 = bad key."""
    try:
        return get_json(url, SOURCE, timeout=60)
    except SourceError as e:
        if e.status == 404:
            raise LookupError(f"EIA: série {code} não encontrada / series {code} not found") from None
        if e.status in (401, 403):
            raise SourceError(SOURCE, "chave EIA_API_KEY inválida ou bloqueada / EIA_API_KEY is invalid or blocked", e.status) from None
        raise


def _response(d: dict, code: str) -> dict:
    err = d.get("error")
    if err:
        msg = (err.get("message") if isinstance(err, dict) else str(err))[:200]
        if "api_key" in msg.lower() or "api key" in msg.lower():
            raise SourceError(SOURCE, "chave EIA_API_KEY inválida / EIA_API_KEY is invalid")
        raise LookupError(f"EIA: {code}: {msg}")
    return d.get("response") or {}


def parse(resp: dict, column: str, freq: str | None) -> tuple[str, list[dict], dict]:
    """(freq, ascending obs, first row) from a v2 `response` block."""
    freq = freq or FREQ.get(str(resp.get("frequency") or "").lower(), "")
    rows = resp.get("data") or []
    by_date = {}
    for r in rows:
        dt = period_date(str(r.get("period", "")), freq)
        if dt:
            by_date[dt] = _num(r.get(column if column in r else "value"))
    if not freq:
        freq = "M"
    return freq, [{"date": k, "value": v} for k, v in sorted(by_date.items())], (rows[0] if rows else {})


def _unit(row: dict, column: str) -> str:
    return str(row.get(f"{column}-units") or row.get("units") or row.get("unit") or "")


def _fetch_alias(alias: str, years: int) -> dict:
    route, freq, column, facets, pt, _en, unit, _page = ALIASES[alias]
    q = urllib.parse.urlencode(_params(freq, column, facets, years))
    resp = _response(_get(f"{API}/{route}/data/?{q}", alias), alias)
    freq, obs, _ = parse(resp, column, freq)
    if not obs:
        raise LookupError(f"EIA: {alias} sem observações / {alias} has no observations")
    return {"label": pt, "unit": unit, "freq": freq, "obs": obs}


def _v1_freq(code: str) -> str | None:
    return {"D": "D", "W": "W", "M": "M", "Q": "Q", "A": "A"}.get(code.rsplit(".", 1)[-1]) if "." in code else None


def _fetch_v1(code: str, years: int) -> dict:
    freq = _v1_freq(code)
    p = [("api_key", _key())]
    if freq and years:
        p.append(("start", _start(freq, years)))
    p += [("sort[0][column]", "period"), ("sort[0][direction]", "desc"), ("offset", "0"), ("length", "5000")]
    resp = _response(_get(f"{API}/seriesid/{urllib.parse.quote(code)}?{urllib.parse.urlencode(p)}", code), code)
    freq, obs, first = parse(resp, "value", freq)
    if not obs:
        raise LookupError(f"EIA: série {code} não encontrada / series {code} not found")
    label = first.get("series-description") or first.get("seriesDescription") or first.get("name") or code
    return {"label": str(label), "unit": _unit(first, "value"), "freq": freq, "obs": obs}


def _page(code: str) -> str:
    alias = ALIASES.get(code)
    ref = alias[7] if alias else None
    if ref is None and not alias and code.count(".") >= 2 and code.split(".")[0] in ("PET", "NG"):
        ref = f"{code.split('.')[0]}:{code.split('.')[1]}"
    if ref:
        db, s = ref.split(":")
        f = alias[1] if alias else code.rsplit(".", 1)[-1]
        return DNAV.format(db=db.lower(), db_up=db, s=s, f=f)
    if alias:
        return f"https://www.eia.gov/opendata/browser/{alias[0]}"
    return "https://www.eia.gov/opendata/browser/"


def trim(obs: list[dict], years: int, freq: str) -> list[dict]:
    years = max(years, 15) if freq == "A" else years
    cut = (date.today() - timedelta(days=round(365.25 * years))).isoformat()
    return [o for o in obs if o["date"] >= cut]


def series(code: str, years: int) -> dict:
    real = code.strip().upper()
    alias = ALIASES.get(real)
    if not alias and not _V1.match(real):
        raise LookupError(f"EIA: código {code} desconhecido — use um apelido ({', '.join(ALIASES)}) ou um id APIv1 (PET.RWTC.D) / unknown code {code} — use an alias ({', '.join(ALIASES)}) or an APIv1 id (PET.RWTC.D)")
    _key()
    freq_hint = alias[1] if alias else (_v1_freq(real) or "M")
    span = max(years, 15) if freq_hint == "A" else years
    fetch = (lambda: _fetch_alias(real, span)) if alias else (lambda: _fetch_v1(real, span))
    data, ingested, stale = cached(f"eia:{real}:{span}", TTL.get(freq_hint, 12 * 3600), fetch)
    return {"id": f"{PREFIX}:{code}", "label": data["label"], "unit": data["unit"], "freq": data["freq"],
            "obs": trim(data["obs"], years, data["freq"]), "source": SOURCE, "url": _page(real),
            "ingested_at": ingested, "stale": stale, "error": None}


def search(text: str, limit: int = 20) -> list[dict]:
    terms = _norm(text).split()
    if not terms:
        return []
    out = []
    for alias, (route, freq, _c, facets, pt, en, unit, _p) in ALIASES.items():
        hay = _norm(f"{alias} {pt} {en} {route} {' '.join(facets.values())}")
        if all(t in hay for t in terms):
            out.append({"id": f"{PREFIX}:{alias}", "code": alias, "name": pt, "source": SOURCE, "freq": freq, "unit": unit,
                        "updated": None, "active": True})
    return out[:limit]


def test() -> str:
    route, freq, column, facets, *_ = ALIASES["WTI"]
    q = urllib.parse.urlencode(_params(freq, column, facets, 0, length=5))
    _, obs, _ = parse(_response(_get(f"{API}/{route}/data/?{q}", "WTI"), "WTI"), column, freq)
    obs = [o for o in obs if o["value"] is not None]
    if not obs:
        raise SourceError(SOURCE, "resposta sem observações / response has no observations")
    return f"WTI US$ {obs[-1]['value']}/barril em {obs[-1]['date']}"
