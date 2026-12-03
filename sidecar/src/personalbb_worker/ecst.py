"""ECON (ECST): economic statistics by country and a series browser.

Country view: Brazil = curated BCB SGS indicators, United States = FRED (free key), any country = IMF
World Economic Outlook annual table with projections flagged. Search: the BCB open-data catalogue (SGS
series), the Ipeadata catalogue (≈4 000 series, refreshed weekly) and FRED search (with a key). Every
result opens in SERIES, which also reads the ids defined here (IPEA:, IMF:) and the FX fixings (PTAX:, ECB:).
"""

import json
import time
import unicodedata
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import config, fixtures, fx, store
from .kvcache import cached
from .net import SourceError, cached_file, get_json, now_iso
from .sources import bcb

IPEA = "Ipeadata"
IPEA_API = "https://www.ipeadata.gov.br/api/odata4"
IMF = "IMF WEO"
IMF_API = "https://www.imf.org/external/datamapper/api/v1"
CKAN = "BCB dados abertos"
CKAN_API = "https://dadosabertos.bcb.gov.br/api/3/action/package_search"
WEEK = 7 * 86400

# group, id, label pt, label en, change kind: "pp" (difference) for rates and ratios, "pct" for levels
EMBI_BR = "IPEA:JPM366_EMBI366"

BR_PANEL = [
    ("Atividade|Activity", "SGS:24364", "IBC-Br dessazonalizado", "IBC-Br (seasonally adjusted)", "pct"),
    ("Atividade|Activity", "SGS:4380", "PIB mensal (R$ correntes)", "Monthly GDP (current BRL)", "pct"),
    ("Atividade|Activity", "SGS:7326", "PIB — variação real anual", "GDP — real growth (annual)", "pp"),
    ("Preços|Prices", "SGS:433", "IPCA mensal", "IPCA m/m", "pp"),
    ("Preços|Prices", "SGS:13522", "IPCA 12 meses", "IPCA 12 months", "pp"),
    ("Preços|Prices", "SGS:11428", "IPCA itens livres", "IPCA market prices", "pp"),
    ("Preços|Prices", "SGS:4449", "IPCA monitorados", "IPCA regulated prices", "pp"),
    ("Preços|Prices", "SGS:10844", "IPCA serviços", "IPCA services", "pp"),
    ("Preços|Prices", "SGS:4466", "IPCA núcleo MS", "IPCA core (trimmed mean, smoothed)", "pp"),
    ("Preços|Prices", "SGS:188", "INPC mensal", "INPC m/m", "pp"),
    ("Preços|Prices", "SGS:189", "IGP-M mensal", "IGP-M m/m", "pp"),
    ("Preços|Prices", "SGS:190", "IGP-DI mensal", "IGP-DI m/m", "pp"),
    ("Juros|Rates", "SGS:432", "Selic meta", "Selic target", "pp"),
    ("Juros|Rates", "SGS:4189", "Selic efetiva (mês, anualizada)", "Effective Selic (month, annualised)", "pp"),
    ("Juros|Rates", "SGS:4389", "CDI anualizado (252)", "CDI annualised (252)", "pp"),
    ("Juros|Rates", "SGS:256", "TJLP", "TJLP", "pp"),
    ("Juros|Rates", "SGS:20714", "Juros médios do crédito", "Average lending rate", "pp"),
    ("Crédito e emprego|Credit and labour", "SGS:20539", "Saldo de crédito total", "Total credit outstanding", "pct"),
    ("Crédito e emprego|Credit and labour", "SGS:21082", "Inadimplência do crédito", "Credit default rate", "pp"),
    ("Crédito e emprego|Credit and labour", "SGS:24369", "Taxa de desocupação (PNAD)", "Unemployment rate (PNAD)", "pp"),
    ("Setor externo|External", "SGS:1", "Dólar PTAX venda", "USD PTAX (ask)", "pct"),
    ("Setor externo|External", "SGS:21619", "Euro PTAX venda", "EUR PTAX (ask)", "pct"),
    ("Setor externo|External", "SGS:13621", "Reservas internacionais", "International reserves", "pct"),
    ("Setor externo|External", "SGS:22707", "Balança comercial (mês)", "Trade balance (month)", "pp"),
    ("Setor externo|External", "SGS:22701", "Transações correntes (mês)", "Current account (month)", "pp"),
    ("Setor externo|External", "SGS:23079", "Transações correntes 12m", "Current account 12m", "pp"),
    ("Setor externo|External", "SGS:22885", "IDP (mês)", "Direct investment in Brazil (month)", "pp"),
    ("Fiscal|Fiscal", "SGS:4513", "Dívida líquida do setor público", "Public sector net debt", "pp"),
    ("Fiscal|Fiscal", "SGS:13762", "Dívida bruta do governo geral", "General government gross debt", "pp"),
    ("Fiscal|Fiscal", "SGS:5793", "NFSP primário 12m (+ = déficit)", "Primary borrowing req. 12m (+ = deficit)", "pp"),
    ("Fiscal|Fiscal", "SGS:5727", "NFSP nominal 12m (+ = déficit)", "Nominal borrowing req. 12m (+ = deficit)", "pp"),
    ("Crédito soberano|Sovereign credit", EMBI_BR, "EMBI+ Risco-Brasil (série encerrada)",
     "EMBI+ Brazil sovereign spread (discontinued)", "level"),
]
US_PANEL = [  # group, id, label pt, label en, kind, unit (fred.CATALOG only knows the MACRO US tiles)
    ("Juros|Rates", "FRED:FEDFUNDS", "Fed funds efetiva", "Effective fed funds", "pp", "%"),
    ("Juros|Rates", "FRED:DGS2", "Treasury 2 anos", "2-year Treasury", "pp", "%"),
    ("Juros|Rates", "FRED:DGS10", "Treasury 10 anos", "10-year Treasury", "pp", "%"),
    ("Juros|Rates", "FRED:T10Y2Y", "Inclinação 10a–2a", "10y–2y spread", "pp", "pp"),
    ("Preços|Prices", "FRED:CPIAUCSL", "CPI (índice)", "CPI (index)", "pct", "1982-84=100"),
    ("Preços|Prices", "FRED:PCEPILFE", "Núcleo do PCE (índice)", "Core PCE (index)", "pct", "2017=100"),
    ("Atividade e emprego|Activity and labour", "FRED:GDPC1", "PIB real (trimestral, anualizado)", "Real GDP (quarterly, SAAR)", "pct", "US$ bi 2017"),
    ("Atividade e emprego|Activity and labour", "FRED:INDPRO", "Produção industrial", "Industrial production", "pct", "2017=100"),
    ("Atividade e emprego|Activity and labour", "FRED:PAYEMS", "Emprego não agrícola", "Nonfarm payrolls", "pp", "mil"),
    ("Atividade e emprego|Activity and labour", "FRED:UNRATE", "Desemprego", "Unemployment rate", "pp", "%"),
    ("Mercados|Markets", "FRED:DTWEXBGS", "Dólar amplo", "Broad dollar index", "pct", "índice"),
    ("Mercados|Markets", "FRED:VIXCLS", "VIX", "VIX", "pp", "pts"),
]
# WEO indicator, label pt, label en, unit
WEO = [
    ("NGDP_RPCH", "PIB real (variação %)", "Real GDP growth (%)", "%"),
    ("PCPIPCH", "Inflação média (%)", "Inflation, average (%)", "%"),
    ("PCPIEPCH", "Inflação fim de período (%)", "Inflation, end of period (%)", "%"),
    ("LUR", "Desemprego (%)", "Unemployment (%)", "%"),
    ("BCA_NGDPD", "Conta corrente (% PIB)", "Current account (% GDP)", "% PIB"),
    ("GGXCNL_NGDP", "Resultado nominal do governo (% PIB)", "Government net lending (% GDP)", "% PIB"),
    ("GGXWDG_NGDP", "Dívida bruta do governo (% PIB)", "Government gross debt (% GDP)", "% PIB"),
    ("NGDPD", "PIB nominal (US$ bi)", "GDP, current prices (US$ bn)", "US$ bi"),
    ("NGDPDPC", "PIB per capita (US$)", "GDP per capita (US$)", "US$"),
]
ALIASES = {"BR": "BRA", "BRASIL": "BRA", "BRAZIL": "BRA", "US": "USA", "EUA": "USA", "UK": "GBR", "UE": "EU",
           "MUNDO": "WEOWORLD", "WORLD": "WEOWORLD"}
# WEO aggregates published alongside the countries.
GROUPS = {"WEOWORLD": "Mundo / World", "ADVEC": "Economias avançadas / Advanced economies",
          "OEMDC": "Emergentes e em desenvolvimento / Emerging and developing", "EURO": "Zona do euro / Euro area",
          "EU": "União Europeia / European Union", "DA": "Ásia emergente / Emerging Asia", "AS5": "ASEAN-5"}


def norm(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower()


# ------------------------------------------------------------------ change helpers (pure)

def minus_year(day: str) -> str:
    """Same calendar day one year earlier (29 Feb → 28 Feb)."""
    y, rest = int(day[:4]) - 1, day[4:]
    return f"{y}-02-28" if rest == "-02-29" else f"{y}{rest}"


def year_ago(obs: list[dict], freq: str) -> dict | None:
    """Observation one year before the last: same month (M), ≈365 days (D), 4 quarters (Q) or previous (A)."""
    if len(obs) < 2:
        return None
    last = obs[-1]["date"]
    if freq == "A":
        return obs[-2]
    target = minus_year(last)
    cands = [o for o in obs if o["date"] <= target]
    if not cands:
        return None
    o = cands[-1]
    # Monthly/quarterly series must hit the same month; daily ones may fall back a few days (weekends).
    if freq in ("M", "Q") and o["date"][:7] != target[:7]:
        return None
    if freq == "D" and (date.fromisoformat(target) - date.fromisoformat(o["date"])).days > 7:
        return None
    return o


def change(a: float | None, b: float | None, kind: str) -> float | None:
    if a is None or b is None:
        return None
    if kind == "pct":
        return (a / b - 1) * 100 if b else None
    return a - b


def infer_freq(obs: list[dict]) -> str:
    if len(obs) < 3:
        return "A"
    tail = obs[-13:]
    gaps = sorted((date.fromisoformat(b["date"]) - date.fromisoformat(a["date"])).days for a, b in zip(tail, tail[1:]))
    g = gaps[len(gaps) // 2]
    return "D" if g <= 7 else "M" if g <= 31 else "Q" if g <= 92 else "A"


def row(spec_id: str, label: list[str], kind: str, s: dict, unit: str | None = None) -> dict:
    obs = [o for o in s.get("obs", []) if o["value"] is not None]
    freq = s.get("freq") or infer_freq(obs)
    last = obs[-1] if obs else None
    prev = obs[-2] if len(obs) > 1 else None
    ago = year_ago(obs, freq)
    n = {"D": 60, "M": 24, "Q": 12}.get(freq, 15)
    return {"id": spec_id, "label": label, "unit": unit if unit is not None else s.get("unit", ""), "freq": freq, "kind": kind,
            "last": last, "prev": prev, "chg": change(last and last["value"], prev and prev["value"], kind),
            "yoy": change(last and last["value"], ago and ago["value"], kind), "spark": [o["value"] for o in obs[-n:]],
            "source": s.get("source"), "ingested_at": s.get("ingested_at"), "stale": s.get("stale", False),
            "error": None if obs else (s.get("error") or "sem observações / no observations")}


# ------------------------------------------------------------------ IMF World Economic Outlook

_imf_mem: dict[str, tuple[float, dict]] = {}


def _imf_file(name: str, path: str, ttl: float = WEEK) -> tuple[dict, dict]:
    p, meta = cached_file(f"{IMF_API}/{path}", IMF, f"{name}.json", ttl)
    hit = _imf_mem.get(name)
    if hit and hit[0] == meta.get("fetched_epoch"):
        return hit[1], meta
    data = json.loads(p.read_text("utf-8"))
    _imf_mem[name] = (meta.get("fetched_epoch"), data)
    return data, meta


def countries() -> dict[str, str]:
    """ISO-3 code (or WEO aggregate) → name."""
    if config.MODE == "fixtures":
        return {"BRA": "Brazil", "USA": "United States", "ARG": "Argentina", "CHN": "China, People's Republic of", **GROUPS}
    try:
        return {**{k: v.get("label") or k for k, v in _imf_file("countries", "countries", 30 * 86400)[0]["countries"].items()},
                **GROUPS}
    except SourceError:
        return {"BRA": "Brazil", "USA": "United States", **GROUPS}


def resolve_country(text: str) -> str | None:
    """ISO-3 code for a query that names a country ('BR', 'USA', 'Argentina', 'China'), else None."""
    t = norm(text).strip()
    if not t:
        return "BRA"
    up = t.upper()
    if up in ALIASES:
        return ALIASES[up]
    cs = countries()
    if up in cs:
        return up
    for code, label in cs.items():
        n = norm(label)
        if t == n or t == n.split(",")[0].strip():
            return code
    return None


def weo(iso3: str) -> dict:
    """WEO annual table: indicators × (last 5 years + 3 projection years)."""
    y = date.today().year
    years = list(range(y - 5, y + 4))
    if config.MODE == "fixtures":
        rows = [{"key": k, "label": [pt, en], "unit": u, "values": {str(yy): round(2 + 0.1 * i + 0.05 * (yy - y), 2) for yy in years}}
                for i, (k, pt, en, u) in enumerate(WEO)]
        return {"iso3": iso3, "name": countries().get(iso3, iso3), "years": [str(x) for x in years], "first_projection": str(y),
                "rows": rows, "source": fixtures.SOURCE, "vintage": None, "ingested_at": None, "stale": False, "fixture": True}
    meta_ind, _ = _imf_file("indicators", "indicators")
    rows, stamps, stale, errors = [], [], False, {}
    for k, pt, en, u in WEO:
        try:
            data, meta = _imf_file(f"weo_{k}", k)
        except SourceError as e:
            errors[k] = str(e)
            continue
        stamps.append(meta["fetched_at"])
        stale |= bool(meta.get("stale"))
        vals = (data.get("values", {}).get(k) or {}).get(iso3) or {}
        rows.append({"key": k, "label": [pt, en], "unit": u, "values": {str(yy): vals.get(str(yy)) for yy in years}})
    if not rows:
        raise SourceError(IMF, "; ".join(errors.values()) or "sem dados / no data")
    info = meta_ind.get("indicators", {}).get(WEO[0][0], {})
    return {"iso3": iso3, "name": countries().get(iso3, iso3), "years": [str(x) for x in years], "first_projection": str(y),
            "rows": rows, "source": IMF, "vintage": info.get("source"), "modified": info.get("last-modified"),
            "url": "https://www.imf.org/external/datamapper", "ingested_at": min(stamps, default=None), "stale": stale, "errors": errors}


def imf_series(code: str) -> dict:
    ind, _, iso3 = code.upper().partition(".")
    spec = next((w for w in WEO if w[0] == ind), None)
    if not iso3:
        raise ValueError("IMF:<indicador>.<país ISO-3>, ex.: IMF:NGDP_RPCH.BRA / IMF:<indicator>.<ISO-3 country>, e.g. IMF:NGDP_RPCH.BRA")
    data, meta = _imf_file(f"weo_{ind}", ind)
    vals = (data.get("values", {}).get(ind) or {}).get(iso3)
    if not vals:
        raise LookupError(f"FMI WEO sem {ind} para {iso3} / IMF WEO has no {ind} for {iso3}")
    y = date.today().year
    return {"id": f"IMF:{ind}.{iso3}", "label": f"{spec[1] if spec else ind} — {countries().get(iso3, iso3)} (projeções ≥ {y})",
            "unit": spec[3] if spec else "", "freq": "A", "obs": [{"date": f"{yy}-12-31", "value": v} for yy, v in sorted(vals.items())],
            "source": IMF, "url": "https://www.imf.org/external/datamapper", "ingested_at": meta["fetched_at"],
            "stale": bool(meta.get("stale")), "error": None}


# ------------------------------------------------------------------ Ipeadata

_ipea_mem: dict = {"epoch": None, "rows": [], "by_code": {}}


def ipea_catalog() -> list[dict]:
    p, meta = cached_file(f"{IPEA_API}/Metadados", IPEA, "metadados.json", WEEK)
    if _ipea_mem["epoch"] != meta.get("fetched_epoch"):
        rows = []
        for x in json.loads(p.read_text("utf-8"))["value"]:
            unit = " ".join(u for u in ((x.get("UNINOME") or "").strip(" -"), (x.get("MULNOME") or "").strip()) if u)
            r = {"id": f"IPEA:{x['SERCODIGO']}", "code": x["SERCODIGO"], "name": x.get("SERNOME") or x["SERCODIGO"],
                 "source": f"Ipeadata · {x.get('FNTSIGLA') or ''}".strip(" ·"), "freq": x.get("PERNOME"), "unit": unit,
                 "updated": (x.get("SERATUALIZACAO") or "")[:10] or None, "active": x.get("SERSTATUS") == "A",
                 "base": x.get("BASNOME"), "country": x.get("PAICODIGO")}
            r["_text"] = norm(f"{r['name']} {r['code']} {x.get('FNTSIGLA') or ''} {unit}")
            rows.append(r)
        _ipea_mem.update(epoch=meta.get("fetched_epoch"), rows=rows, by_code={r["code"].upper(): r for r in rows}, meta=meta)
    return _ipea_mem["rows"]


def ipea_search(terms: list[str], limit: int = 25) -> list[dict]:
    hits = [r for r in ipea_catalog() if all(t in r["_text"] for t in terms)]
    hits.sort(key=lambda r: (not r["active"], r["base"] != "Macroeconômico", len(r["name"]), r["name"]))
    return [{k: v for k, v in r.items() if not k.startswith("_")} for r in hits[:limit]]


def ipea_series(code: str, years: int) -> dict:
    ipea_catalog()
    meta = _ipea_mem["by_code"].get(code.upper())
    if not meta:
        raise LookupError(f"Ipeadata: série {code} não encontrada no catálogo / Ipeadata: series {code} not found in the catalog")
    real = meta["code"]
    sid = f"IPEA:{real}"
    key = store.kv_get(f"ipea:{real}")
    stale, error = False, None
    if not key or time.time() - float(key.split("|")[0]) > 12 * 3600:
        try:
            vals = get_json(f"{IPEA_API}/ValoresSerie(SERCODIGO='{urllib.parse.quote(real)}')", IPEA, timeout=120)["value"]
            levels = {v.get("NIVNOME") or "" for v in vals}
            keep = "Brasil" if "Brasil" in levels else "" if "" in levels else None
            if keep is None:
                raise LookupError(f"Ipeadata: {real} é regional (níveis {', '.join(sorted(levels))}) sem agregado Brasil / Ipeadata: {real} is regional (levels {', '.join(sorted(levels))}) with no Brazil aggregate")
            ingested = now_iso()
            conn = store.db()
            conn.execute("DELETE FROM macro_obs WHERE series=?", (sid,))
            conn.executemany("INSERT OR REPLACE INTO macro_obs VALUES (?,?,?,?,?)",
                             [(sid, v["VALDATA"][:10], v.get("VALVALOR"), IPEA, ingested) for v in vals
                              if (v.get("NIVNOME") or "") == keep and v.get("VALDATA")])
            conn.commit()
            store.kv_set(f"ipea:{real}", f"{time.time()}|{ingested}")
        except SourceError as e:
            stale, error = True, str(e)
    key = store.kv_get(f"ipea:{real}")
    obs = store.rows("SELECT date, value FROM macro_obs WHERE series=? AND date>=? ORDER BY date",
                     (sid, (date.today() - timedelta(days=365 * years)).isoformat()))
    freq = {"Diária": "D", "Mensal": "M", "Trimestral": "Q", "Anual": "A"}.get(meta["freq"] or "", "")
    return {"id": sid, "label": meta["name"], "unit": meta["unit"], "freq": freq, "obs": obs, "source": meta["source"],
            "url": f"http://www.ipeadata.gov.br/ExibeSerie.aspx?serid={real}", "ingested_at": key.split("|")[1] if key else None,
            "stale": stale, "error": error}


# ------------------------------------------------------------------ BCB open-data catalogue (SGS) and FRED search

def sgs_search(text: str, limit: int = 25) -> list[dict]:
    def fetch():
        q = urllib.parse.urlencode({"q": text, "rows": 100, "fl": "name,title,metadata_modified"})
        return get_json(f"{CKAN_API}?{q}", CKAN)["result"]["results"]

    found, _, _ = cached(f"ckan:{norm(text)}", 86400, fetch)
    terms = norm(text).split()
    out = []
    for p in found:
        code = p["name"].split("-")[0]
        # CKAN ranks any-term matches; keep titles that contain every term, like the Ipeadata search.
        if code.isdigit() and all(t in norm(f"{p['title']} {code}") for t in terms) and len(out) < limit:
            out.append({"id": f"SGS:{code}", "code": code, "name": p["title"], "source": "BCB SGS", "freq": None, "unit": None,
                        "updated": (p.get("metadata_modified") or "")[:10] or None, "active": True})
    if out:  # remember titles so SERIES SGS:<code> shows them
        store.db().executemany("INSERT OR REPLACE INTO kv(k, v) VALUES (?, ?)", [(f"sgs-title:{r['code']}", r["name"]) for r in out])
        store.db().commit()
    return out


def fred_search(text: str, limit: int = 20) -> list[dict]:
    if not config.FRED_API_KEY:
        return []
    params = urllib.parse.urlencode({"search_text": text, "api_key": config.FRED_API_KEY, "file_type": "json", "limit": limit,
                                     "order_by": "popularity", "sort_order": "desc"})
    found, _, _ = cached(f"fredsearch:{norm(text)}", 86400,
                         lambda: get_json(f"https://api.stlouisfed.org/fred/series/search?{params}", "FRED").get("seriess", []))
    return [{"id": f"FRED:{s['id']}", "code": s["id"], "name": s.get("title"), "source": "FRED", "freq": s.get("frequency_short"),
             "unit": s.get("units_short"), "updated": (s.get("last_updated") or "")[:10] or None, "active": True} for s in found]


def curated_search(terms: list[str]) -> list[dict]:
    out = []
    for g, sid, pt, en, *_ in [*BR_PANEL, *US_PANEL]:
        if sid == EMBI_BR:
            if all(t in norm(f"{pt} {en} {sid} {g} brasil risco pais jpmorgan") for t in terms):
                out.append({"id": sid, "code": sid.split(":")[1], "name": pt, "source": "Ipeadata · J.P. Morgan",
                            "freq": "D", "unit": "bp", "updated": "2024-08-02", "active": False, "curated": True})
            continue
        sgs = sid.startswith("SGS")
        if all(t in norm(f"{pt} {en} {sid} {g} {'brasil' if sgs else 'eua usa'}") for t in terms):
            out.append({"id": sid, "code": sid.split(":")[1], "name": f"{pt} ({'Brasil' if sgs else 'EUA'})",
                        "source": "BCB SGS" if sgs else "FRED", "freq": bcb.CATALOG.get(sid[4:], ("", "", None))[2] if sgs else None,
                        "unit": bcb.CATALOG.get(sid[4:], ("", None, ""))[1] if sgs else None, "updated": None, "active": True, "curated": True})
    return out


def search(text: str) -> dict:
    terms = norm(text).split()
    if not terms:
        raise ValueError("digite termos de busca, ex.: ECON IPCA serviços / type search terms, e.g. ECON IPCA services")
    results, errors = curated_search(terms), {}
    if config.MODE != "fixtures":
        store.db()
        jobs = {"BCB SGS": lambda: sgs_search(text), IPEA: lambda: ipea_search(terms), "FRED": lambda: fred_search(text)}
        from . import globalseries  # World Bank, DBnomics, Eurostat, OECD, BIS, US agencies, CFTC, Yahoo
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = {name: pool.submit(fn) for name, fn in jobs.items()}
            more = pool.submit(globalseries.search, text)
            for name, f in futs.items():
                try:
                    results += f.result()
                except (SourceError, ValueError, KeyError) as e:
                    errors[name] = str(e)
            extra, extra_errors = more.result()
            results += extra
            errors.update(extra_errors)
    seen, uniq = set(), []
    for r in results:
        if r["id"].upper() not in seen:
            seen.add(r["id"].upper())
            uniq.append(r)
    return {"query": text, "results": uniq, "errors": errors, "fred_key": bool(config.FRED_API_KEY),
            "fixture": config.MODE == "fixtures"}


# ------------------------------------------------------------------ country panels

def country(iso3: str) -> dict:
    from .app import _series  # lazy: app imports this module; _series also serves fixtures
    if iso3 == "BRA":
        specs = [(g, sid, [pt, en], kind, None) for g, sid, pt, en, kind in BR_PANEL]
    elif iso3 == "USA":
        specs = [(g, sid, [pt, en], kind, unit) for g, sid, pt, en, kind, unit in US_PANEL]
    else:
        specs = []

    def one(spec):
        g, sid, label, kind, unit = spec
        try:
            s = _series(sid, 5)
        except (SourceError, ValueError, LookupError) as e:
            s = {"obs": [], "error": str(e), "source": sid.split(":")[0]}
        return g, row(sid, label, kind, s, unit)

    store.db()
    with ThreadPoolExecutor(max_workers=4) as pool:
        done = list(pool.map(one, specs))
    groups: list[dict] = []
    for g, r in done:
        if not groups or groups[-1]["name"] != g.split("|"):
            groups.append({"name": g.split("|"), "rows": []})
        groups[-1]["rows"].append(r)
    stamps = [r["ingested_at"] for _, r in done if r["ingested_at"]]
    return {"iso3": iso3, "name": countries().get(iso3, iso3), "groups": groups, "ingested_at": min(stamps, default=None),
            "source": "BCB SGS" if iso3 == "BRA" else "FRED" if iso3 == "USA" else None}


# ------------------------------------------------------------------ handlers

def series(src: str, code: str, years: int) -> dict:
    """SERIES ids beyond SGS/FRED."""
    if src in ("PTAX", "ECB"):
        return fx.series(src, code, years)
    if src == "IPEA":
        return ipea_series(code, years)
    if src == "IMF":
        return imf_series(code)
    from . import globalseries  # WB:, DBN:, ESTAT:, OECD:, BIS:, BLS:, BEA:, EIA:, FISCAL:, CFTC:, YF:
    if globalseries.has(src):
        return globalseries.series(src, code, years)
    raise ValueError("series id must be SGS:, FRED:, IPEA:, IMF:, PTAX:, ECB: or " + ", ".join(f"{p}:" for p in globalseries.PROVIDERS))


def h_econ(q):
    text = (q.get("q") or "").strip()
    iso3 = resolve_country(text)
    if iso3:
        return {"kind": "country", **country(iso3)}
    return {"kind": "search", **search(text)}


def h_weo(q, iso3):
    iso3 = iso3.upper()
    if iso3 not in countries():
        raise LookupError(f"país {iso3} não está no WEO do FMI / country {iso3} is not in the IMF WEO")
    return weo(iso3)


ROUTES_GET = [
    (r"^/api/econ$", h_econ),
    (r"^/api/econ/weo/([A-Za-z0-9]{2,10})$", h_weo),
]
