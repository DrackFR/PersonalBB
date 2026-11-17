"""DBnomics (api.db.nomics.world/v22, keyless): ~90 statistical providers behind one API — IMF (IFS, WEO, BOP),
OECD, Eurostat, ECB, BIS, ILO, WTO, AMECO, World Bank, national statistics offices — for SERIES.

Id: DBN:<PROVIDER>.<DATASET>.<SERIES> (split on the first two dots; the series code keeps its own dots), e.g.
DBN:ECB.EXR.D.USD.EUR.SP00.A. SERIES upper-cases ids, but DBnomics codes are case-sensitive (Eurostat/ei_bsco_m,
IMF/WEO:latest/BRA.NGDP_RPCH.pcent_change), so the original spelling is restored: providers from /providers,
datasets from the dataset search (when two datasets differ only in case — Eurostat keeps an old EI_BSCO_M next
to ei_bsco_m — the most recently indexed wins), series by trying the code as given, in lower case, then the
dataset's series search. Resolutions are remembered (kv dbn:real:…), and ids returned by search() are known at once.

Characters outside [A-Za-z0-9_.-] are written _XHH_ (UTF-8 bytes in hex): '@' → _X40_, ':' → _X3A_,
'/' → _X2F_; a '.' inside a provider or dataset code is _X2E_. Ids with '-' are valid SERIES ids but CALC formulas
accept only [A-Z0-9_.]: calc_id() gives the equivalent id with '-' as _X2D_, which series() also reads.

Data keep their original providers' licences and terms (each provider's terms_of_use URL is in /providers);
DBnomics (CEPREMAP) itself asks for attribution and the original source to be cited.
"""

import json
import re
import unicodedata
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from .. import store
from ..kvcache import cached
from ..net import SourceError, get_json

SOURCE = "DBnomics"
PREFIX = "DBN"
KEY = None
API = "https://api.db.nomics.world/v22"
SITE = "https://db.nomics.world"
DAY = 86400
EXAMPLES = [
    ("DBN:ECB.EXR.D.USD.EUR.SP00.A", "Euro em dólares — referência diária do BCE", "EUR/USD — ECB daily reference rate"),
    ("DBN:EUROSTAT.EI_BSCO_M.M.BS-CSMCI.SA.BAL.EA20", "Confiança do consumidor, zona do euro (Eurostat, saldo)",
     "Consumer confidence, euro area (Eurostat, balance)"),
    ("DBN:IMF.WEO_X3A_LATEST.BRA.NGDP_RPCH.PCENT_CHANGE", "PIB real, var. % — Brasil (FMI WEO, edição mais recente)",
     "Real GDP growth — Brazil (IMF WEO, latest vintage)"),
    ("DBN:OECD.DSD_KEI_X40_DF_KEI.BRA.M.CP.GR._Z._Z.GY", "Preços ao consumidor, var. % a/a — Brasil (OCDE KEI)",
     "Consumer prices, % y/y — Brazil (OECD KEI)"),
]
FREQ = {"annual": "A", "quarterly": "Q", "monthly": "M", "weekly": "W", "daily": "D", "business-daily": "D",
        "bi-annual": "Q", "semi-annual": "Q", "bimonthly": "M", "bi-monthly": "M"}
FREQ_CODE = {"A": "A", "Y": "A", "Q": "Q", "M": "M", "W": "W", "D": "D", "B": "D", "S": "Q", "H": "Q"}
TTL = {"A": 7 * DAY, "Q": DAY, "M": 12 * 3600, "W": 12 * 3600, "D": 6 * 3600}
_KEEP = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_")
_ESC = re.compile(r"_X([0-9A-F]{2})_")


def norm(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower()


# ------------------------------------------------------------------ ids

def enc(code: str, keep: str = "") -> str:
    """A DBnomics code in the id alphabet (upper case; other characters as _XHH_ per UTF-8 byte)."""
    out = []
    for ch in code:
        if ch in _KEEP or ch in keep:
            out.append(ch.upper())
        else:
            out.extend(f"_X{b:02X}_" for b in ch.encode("utf-8"))
    return "".join(out)


def dec(code: str) -> str:
    """Undo enc() except for case. An _XHH_ that would give a letter, digit or '_' is literal text, not an escape."""
    buf, pos = bytearray(), 0
    for m in _ESC.finditer(code):
        b = int(m.group(1), 16)
        if chr(b) in _KEEP:
            continue
        buf += code[pos:m.start()].encode("utf-8")
        buf.append(b)
        pos = m.end()
    buf += code[pos:].encode("utf-8")
    return buf.decode("utf-8", errors="replace")


def make_id(provider: str, dataset: str, series_code: str, calc: bool = False) -> str:
    keep = "" if calc else "-"
    return f"{PREFIX}:{enc(provider, keep)}.{enc(dataset, keep)}.{enc(series_code, keep + '.')}"


def calc_id(sid: str) -> str:
    """The same series with '-' escaped, for CALC formulas ([A-Z0-9_.] only)."""
    return sid.replace("-", "_X2D_")


def split(code: str) -> tuple[str, str, str]:
    """'PROVIDER.DATASET.SERIES' (as SERIES sends it) → decoded upper-case parts."""
    parts = code.strip().split(".", 2)
    if len(parts) != 3 or not all(parts):
        raise ValueError("DBN:<provedor>.<dataset>.<série>, ex.: DBN:ECB.EXR.D.USD.EUR.SP00.A / DBN:<provider>.<dataset>.<series>, e.g. DBN:ECB.EXR.D.USD.EUR.SP00.A")
    return tuple(dec(p).upper() for p in parts)  # type: ignore[return-value]


# ------------------------------------------------------------------ HTTP

def _url(path: str, **params) -> str:
    return f"{API}/{path}" + (f"?{urllib.parse.urlencode(params)}" if params else "")


def _q(code: str) -> str:
    return urllib.parse.quote(code, safe="")


def _get(path: str, soft: bool = False, **params) -> dict | None:
    """JSON of an API path, or None when DBnomics answers 404 (unknown provider, dataset or series) — or, with
    soft (full-text queries), 400: its search engine rejects some characters (':' in WEO:2025-04)."""
    try:
        return get_json(_url(path, **params), SOURCE, timeout=90)
    except SourceError as e:
        if e.status == 404 or (soft and e.status == 400):
            return None
        raise


def _words(code: str) -> str:
    """A code as full-text query words ('WEO:2025-04' → 'WEO 2025 04')."""
    return " ".join(re.split(r"[^A-Za-z0-9_]+", code)).strip()


# ------------------------------------------------------------------ case restoration

def providers() -> dict[str, dict]:
    """Provider code → {"name", "region", "terms", "website"}; cached a week."""
    def fetch():
        d = _get("providers", limit=1000) or {}
        return {p["code"]: {"name": p.get("name") or p["code"], "region": p.get("region"),
                            "terms": p.get("terms_of_use"), "website": p.get("website")}
                for p in (d.get("providers") or {}).get("docs") or [] if p.get("code")}

    data, _, _ = cached("dbn:providers", 7 * DAY, fetch)
    return data


def real_provider(up: str) -> str:
    p = next((k for k in providers() if k.upper() == up.upper()), None)
    if p is None:
        raise LookupError(f"DBnomics: provedor {up} desconhecido (veja db.nomics.world) / DBnomics: provider {up} unknown (see db.nomics.world)")
    return p


def real_dataset(provider: str, up: str) -> str:
    """Original code of a dataset given in upper case; cached 30 days."""
    up = up.upper()

    def fetch():
        d = _get("search", soft=True, q=_words(up), limit=50) or {}
        same = [x for x in (d.get("results") or {}).get("docs") or []
                if x.get("provider_code") == provider and (x.get("code") or "").upper() == up]
        if same:
            return max(same, key=lambda x: x.get("indexed_at") or "")["code"]
        # 'WEO:latest' is an alias DBnomics redirects to the newest vintage (WEO:2025-04); 'weo:latest' is a 400.
        for cand in dict.fromkeys([up, re.sub(r"LATEST$", "latest", up), up.lower()]):
            if _get(f"series/{_q(provider)}/{_q(cand)}", soft=True, limit=1, observations="false", metadata="false") is not None:
                return cand
        raise LookupError(f"DBnomics: dataset {up} não encontrado em {provider} / DBnomics: dataset {up} not found in {provider}")

    data, _, _ = cached(f"dbn:ds:{provider}:{up}", 30 * DAY, fetch)
    return data


def _memo_key(p: str, d: str, s: str) -> str:
    return f"dbn:real:{p.upper()}/{d.upper()}/{s.upper()}"


def remember(p: str, d: str, s: str) -> None:
    store.kv_set(_memo_key(p, d, s), json.dumps([p, d, s]))


def _download(p: str, d: str, s: str) -> tuple[str, dict]:
    """(real series code, API answer with observations) for a series code in its real or upper case."""
    base = f"series/{_q(p)}/{_q(d)}"
    s_up = s.upper()
    for cand in dict.fromkeys([s, s_up, s.lower()]):
        doc = _get(f"{base}/{_q(cand)}", observations=1)
        if doc and (doc.get("series") or {}).get("docs"):
            return cand, doc
    found = _get(base, soft=True, q=_words(s_up), limit=50, observations="false", metadata="false") or {}
    real = next((x["series_code"] for x in (found.get("series") or {}).get("docs") or []
                 if (x.get("series_code") or "").upper() == s_up), None)
    if real:
        doc = _get(f"{base}/{_q(real)}", observations=1)
        if doc and (doc.get("series") or {}).get("docs"):
            return real, doc
    raise LookupError(f"DBnomics: série {s_up} não encontrada em {p}/{d} / DBnomics: series {s_up} not found in {p}/{d}")


# ------------------------------------------------------------------ parsing

def _freq(s: dict) -> str:
    f = FREQ.get((s.get("@frequency") or "").lower())
    if f:
        return f
    for k, v in (s.get("dimensions") or {}).items():
        if k.lower() in ("freq", "frequency") and isinstance(v, str) and v.upper() in FREQ_CODE:
            return FREQ_CODE[v.upper()]
    first = (s.get("period") or [""])[0]
    return "A" if re.fullmatch(r"\d{4}", first) else "Q" if "Q" in first else "D" if len(first) == 10 else "M"


def period_start(period: str) -> str | None:
    """First day of a DBnomics period: 2025, 2025-Q2, 2025-05, 2025-W05, 2025-S2/H2, 2025-05-14."""
    p = (period or "").strip().upper()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", p):
        return p
    if re.fullmatch(r"\d{4}", p):
        return f"{p}-01-01"
    m = re.fullmatch(r"(\d{4})-(\d{2})", p)
    if m:
        return f"{p}-01"
    m = re.fullmatch(r"(\d{4})-Q([1-4])", p)
    if m:
        return f"{m.group(1)}-{3 * int(m.group(2)) - 2:02d}-01"
    m = re.fullmatch(r"(\d{4})-[SH]([12])", p)
    if m:
        return f"{m.group(1)}-{'01' if m.group(2) == '1' else '07'}-01"
    m = re.fullmatch(r"(\d{4})-W(\d{2})", p)
    if m:
        try:
            return date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1).isoformat()
        except ValueError:
            return None
    return None


def _value_label(labels, dim: str, code: str) -> str | None:
    table = (labels or {}).get(dim)
    if isinstance(table, dict):
        return table.get(code)
    if isinstance(table, list):  # some datasets list [code, label] pairs
        return next((x[1] for x in table if isinstance(x, list) and len(x) == 2 and x[0] == code), None)
    return None


def unit_of(s: dict, dataset: dict | None) -> str:
    """Label of the series' unit dimension (UNIT, unit, UNIT_MEASURE…), or ''."""
    dims_labels = (dataset or {}).get("dimensions_labels") or {}
    for k, v in (s.get("dimensions") or {}).items():
        name = f"{k} {dims_labels.get(k) or ''}".lower()
        if k.lower() in ("unit", "units", "unit_measure", "unit_of_measure", "unit_mult_measure") or "unit of measure" in name:
            return _value_label((dataset or {}).get("dimensions_values_labels"), k, v) or str(v)
    return ""


def parse(doc: dict) -> dict:
    """API answer for one series → {"label", "unit", "freq", "obs": [[date, value], …], "dataset_name", "provider_name",
    "indexed_at"}; annual observations dated YYYY-12-31, the others on the period's first day."""
    s = doc["series"]["docs"][0]
    freq = _freq(s)
    periods, values = s.get("period") or [], s.get("value") or []
    starts = s.get("period_start_day") or [None] * len(periods)
    obs = []
    for per, st, v in zip(periods, starts, values):
        day = f"{per[:4]}-12-31" if freq == "A" else (st or period_start(per))
        if not day:
            continue
        obs.append([day, float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None])
    obs.sort()
    while obs and obs[-1][1] is None:
        obs.pop()
    ds = doc.get("dataset") or {}
    return {"label": " ".join((s.get("series_name") or s.get("series_code") or "").split()), "unit": unit_of(s, ds),
            "freq": freq, "obs": obs, "dataset_name": ds.get("name") or s.get("dataset_name"),
            "provider_name": (doc.get("provider") or {}).get("name"), "indexed_at": s.get("indexed_at")}


def trim(obs: list, freq: str, years: int) -> list:
    n = max(years, 15) if freq == "A" else years
    t = date.today()
    cutoff = date(t.year - n, t.month, min(t.day, 28)).isoformat()
    return [o for o in obs if o[0] >= cutoff]


# ------------------------------------------------------------------ series

def resolve(code: str) -> tuple[str, str, str]:
    """(provider, dataset, series) in their original case, for a received id code; the series part may still be the
    upper-case form when it was never fetched (series() settles it)."""
    p_up, d_up, s_up = split(code)
    hit = store.kv_get(_memo_key(p_up, d_up, s_up))
    if hit:
        p, d, s = json.loads(hit)
        return p, d, s
    p = real_provider(p_up)
    return p, real_dataset(p, d_up), s_up


def series(code: str, years: int) -> dict:
    p_up, d_up, s_up = split(code)
    key = f"dbn:{p_up}/{d_up}/{s_up}"
    freq_hint = store.kv_get(f"dbn:freq:{key}")

    def fetch():
        p, d, s = resolve(code)
        real, doc = _download(p, d, s)
        remember(p, d, real)
        return {"provider": p, "dataset": d, "series": real, **parse(doc)}

    data, ingested, stale = cached(key, TTL.get(freq_hint or "", 12 * 3600), fetch)
    if freq_hint != data["freq"]:
        store.kv_set(f"dbn:freq:{key}", data["freq"])
    p, d, s = data["provider"], data["dataset"], data["series"]
    return {"id": f"{PREFIX}:{code}", "label": data["label"], "unit": data["unit"], "freq": data["freq"],
            "obs": [{"date": dd, "value": v} for dd, v in trim(data["obs"], data["freq"], years)],
            "source": f"DBnomics · {data.get('provider_name') or p} ({d})",
            "url": f"{SITE}/{_q(p)}/{urllib.parse.quote(d, safe=':')}/{urllib.parse.quote(s, safe=':')}",
            "ingested_at": ingested, "stale": stale, "error": None}


# ------------------------------------------------------------------ search

def _row_freq(x: dict) -> str | None:
    for k, v in (x.get("dimensions") or {}).items():
        if k.lower() in ("freq", "frequency") and isinstance(v, str) and v.upper() in FREQ_CODE:
            return FREQ_CODE[v.upper()]
    first = norm((x.get("series_name") or "").split()[0] if x.get("series_name") else "")
    return {"annual": "A", "annually": "A", "quarterly": "Q", "monthly": "M", "weekly": "W", "daily": "D"}.get(first)


def _datasets(text: str) -> list[dict]:
    """Datasets with series matching the text, in DBnomics' relevance order, those not indexed for 2 years last."""
    d = _get("search", soft=True, q=text, limit=20) or {}
    docs = [x for x in (d.get("results") or {}).get("docs") or [] if x.get("nb_matching_series")]
    old = f"{date.today().year - 2}-{date.today():%m-%d}"
    return sorted(docs, key=lambda x: (x.get("indexed_at") or "") < old)


def search(text: str, limit: int = 20) -> list[dict]:
    """Series whose name matches the text, from the best-matching datasets (DBnomics' own full-text search),
    interleaved so the first rows cover several datasets."""
    text = " ".join((text or "").split())
    if not text:
        return []

    terms = norm(text).split()

    def fetch():
        dsets = _datasets(text)[:6]

        def one(x):
            try:
                found = _get(f"series/{_q(x['provider_code'])}/{_q(x['code'])}", soft=True, q=text, limit=max(limit, 20),
                             observations="false", metadata="false") or {}
            except SourceError:
                return []
            # DBnomics also matches words of the dataset's metadata: keep series whose own name or code has every
            # term (like the Ipeadata search), the shortest names (headline series, fewest breakdowns) first.
            rows = [{"p": x["provider_code"], "d": x["code"], "s": s["series_code"], "name": s.get("series_name"),
                     "freq": _row_freq(s), "updated": (s.get("indexed_at") or x.get("indexed_at") or "")[:10] or None}
                    for s in (found.get("series") or {}).get("docs") or [] if s.get("series_code")
                    and all(t in norm(f"{s.get('series_name')} {s['series_code']}") for t in terms)]
            return sorted(rows, key=lambda r: len(r["name"] or r["s"]))

        with ThreadPoolExecutor(max_workers=4) as pool:
            lists = list(pool.map(one, dsets))
        rows = []
        for i in range(max((len(x) for x in lists), default=0)):
            rows += [lst[i] for lst in lists if i < len(lst)]
        return rows

    rows, _, _ = cached(f"dbn:search:{norm(text)}", DAY, fetch)
    out = []
    for r in rows[:limit]:
        remember(r["p"], r["d"], r["s"])
        sid = make_id(r["p"], r["d"], r["s"])
        out.append({"id": sid, "code": sid.split(":", 1)[1], "name": " ".join((r["name"] or r["s"]).split()),
                    "source": f"DBnomics · {r['p']} {r['d']}", "freq": r["freq"], "unit": None, "updated": r["updated"],
                    "active": True})
    return out


def test() -> str:
    d = _get("series/ECB/EXR/M.USD.EUR.SP00.A", observations=1, metadata="false")
    s = ((d or {}).get("series") or {}).get("docs") or []
    if not s or not s[0].get("value"):
        raise SourceError(SOURCE, "resposta sem dados / response without data")
    return f"EUR/USD média mensal BCE {s[0]['value'][-1]} em {s[0]['period'][-1]} (via DBnomics)"
