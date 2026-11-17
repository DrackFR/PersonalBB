"""BLS (US Bureau of Labor Statistics) time series — SERIES BLS:<series id>, e.g. BLS:CUUR0000SA0.

API v2 (POST JSON). The key (BLS_API_KEY) is optional: without it the API runs with v1 limits — 25 queries a
day, 10 years per query, no catalogue (series names) — so names come from the curated table below; with a key,
500 queries a day, 20 years per query and `catalog: true` titles. Periods: M01–M12 monthly, Q01–Q04 quarterly,
S01/S02 semiannual (dated Jan/Jul, freq "Q"), A01 annual; the annual averages M13/Q05/S03 are dropped when the
sub-annual values exist and used as the annual series otherwise. There is no search API: search() reads the
curated table.
"""

import math
import unicodedata
from datetime import date, timedelta

from .. import config
from ..kvcache import cached
from ..net import SourceError, post_json

SOURCE = "BLS"
PREFIX = "BLS"
KEY = "BLS_API_KEY"
KEY_REQUIRED = False  # optional: without it, v1 limits (25 queries/day, 10 years per query, no names)
API = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
TTL = {"A": 7 * 86400}
TTL_DEFAULT = 12 * 3600

# code, label pt, label en, unit, freq
CATALOG = [
    ("CUUR0000SA0", "CPI-U, índice cheio (sem ajuste)", "CPI-U all items (NSA)", "1982-84=100", "M"),
    ("CUSR0000SA0", "CPI-U, índice cheio (dessazonalizado)", "CPI-U all items (SA)", "1982-84=100", "M"),
    ("CUUR0000SA0L1E", "CPI-U núcleo, ex-alimentos e energia (sem ajuste)", "Core CPI-U, less food and energy (NSA)", "1982-84=100", "M"),
    ("CUSR0000SA0L1E", "CPI-U núcleo, ex-alimentos e energia (dessazonalizado)", "Core CPI-U, less food and energy (SA)", "1982-84=100", "M"),
    ("CUSR0000SA0E", "CPI-U energia", "CPI-U energy (SA)", "1982-84=100", "M"),
    ("CUSR0000SAF1", "CPI-U alimentos", "CPI-U food (SA)", "1982-84=100", "M"),
    ("CUSR0000SAH1", "CPI-U moradia (shelter)", "CPI-U shelter (SA)", "1982-84=100", "M"),
    ("CUSR0000SASLE", "CPI-U serviços ex-energia", "CPI-U services less energy services (SA)", "1982-84=100", "M"),
    ("CWUR0000SA0", "CPI-W, índice cheio", "CPI-W all items (NSA)", "1982-84=100", "M"),
    ("SUUR0000SA0", "CPI-U encadeado (C-CPI-U)", "Chained CPI-U (NSA)", "dez/1999=100", "M"),
    ("WPUFD4", "PPI demanda final (sem ajuste)", "PPI final demand (NSA)", "nov/2009=100", "M"),
    ("WPSFD4", "PPI demanda final (dessazonalizado)", "PPI final demand (SA)", "nov/2009=100", "M"),
    ("WPSFD49104", "PPI núcleo, ex-alimentos, energia e comércio", "PPI final demand less foods, energy and trade (SA)", "abr/2010=100", "M"),
    ("CES0000000001", "Emprego não agrícola (payroll)", "Total nonfarm payrolls (SA)", "mil pessoas", "M"),
    ("CES0500000001", "Emprego privado (payroll)", "Total private payrolls (SA)", "mil pessoas", "M"),
    ("CES3000000001", "Emprego na indústria de transformação", "Manufacturing payrolls (SA)", "mil pessoas", "M"),
    ("CES0500000003", "Salário médio por hora, setor privado", "Average hourly earnings, private (SA)", "US$/hora", "M"),
    ("CES0500000002", "Jornada semanal média, setor privado", "Average weekly hours, private (SA)", "horas", "M"),
    ("LNS14000000", "Taxa de desemprego (U-3)", "Unemployment rate U-3 (SA)", "%", "M"),
    ("LNS13327709", "Taxa de desemprego ampla (U-6)", "Unemployment rate U-6 (SA)", "%", "M"),
    ("LNS11300000", "Taxa de participação na força de trabalho", "Labor force participation rate (SA)", "%", "M"),
    ("LNS12300000", "Razão emprego/população", "Employment-population ratio (SA)", "%", "M"),
    ("JTS000000000000000JOL", "Vagas abertas (JOLTS)", "Job openings, JOLTS (SA)", "mil", "M"),
    ("JTS000000000000000QUR", "Taxa de pedidos de demissão (JOLTS)", "Quits rate, JOLTS (SA)", "%", "M"),
    ("CIU2010000000000A", "ECI remuneração total, setor privado (12 meses)", "ECI total compensation, private (12-month % change)", "% 12m", "Q"),
    ("CIU2020000000000A", "ECI salários, setor privado (12 meses)", "ECI wages and salaries, private (12-month % change)", "% 12m", "Q"),
    ("PRS85006092", "Produtividade do trabalho, setor não agrícola", "Nonfarm business labor productivity (% change, SAAR)", "% a.a.", "Q"),
    ("EIUIR", "Preços de importação, total", "Import price index, all imports (NSA)", "2000=100", "M"),
]
_BY_CODE = {c[0]: c for c in CATALOG}
SURVEYS = {"CU": "CPI-U", "CW": "CPI-W", "SU": "C-CPI-U", "AP": "preços médios", "WP": "PPI (commodities)",
           "PC": "PPI (indústrias)", "CE": "CES (payroll)", "SM": "CES estadual", "LN": "CPS (domicílios)",
           "LA": "LAUS (desemprego local)", "JT": "JOLTS", "CI": "ECI", "CM": "ECEC", "PR": "produtividade",
           "EI": "preços de importação/exportação", "EN": "QCEW"}
EXAMPLES = [
    ("BLS:CUUR0000SA0", "CPI-U, índice", "CPI-U, index"),
    ("BLS:CES0000000001", "Emprego não agrícola (payroll)", "Nonfarm payrolls"),
    ("BLS:LNS14000000", "Taxa de desemprego", "Unemployment rate"),
    ("BLS:JTS000000000000000JOL", "Vagas abertas (JOLTS)", "Job openings (JOLTS)"),
    ("BLS:CIU2020000000000A", "ECI salários, 12 meses", "ECI wages, 12-month change"),
]


def _norm(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower()


def _num(v) -> float | None:
    try:
        x = float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def period_date(year: str, period: str) -> tuple[str, str] | None:
    """(date, kind) for a BLS period: kind M/Q/S/A for regular observations, "avg" for annual averages
    (M13, Q05, S03), None for anything unknown."""
    y, p = int(year), (period or "").upper()
    try:
        n = int(p[1:])
    except ValueError:
        return None
    if p[0] == "M":
        return (f"{y}-12-31", "avg") if n == 13 else (f"{y}-{n:02d}-01", "M") if 1 <= n <= 12 else None
    if p[0] == "Q":
        return (f"{y}-12-31", "avg") if n == 5 else (f"{y}-{3 * n - 2:02d}-01", "Q") if 1 <= n <= 4 else None
    if p[0] == "S":
        return (f"{y}-12-31", "avg") if n == 3 else (f"{y}-{1 if n == 1 else 7:02d}-01", "S") if n in (1, 2) else None
    if p[0] == "A" and n == 1:
        return f"{y}-12-31", "A"
    return None


def parse(data: list[dict]) -> tuple[str, list[dict]]:
    """(freq, ascending obs) from one series' `data` list (newest first, as BLS sends it)."""
    by_kind: dict[str, dict] = {}
    for d in data:
        pd = period_date(d.get("year", "0"), d.get("period", ""))
        if pd:
            by_kind.setdefault(pd[1], {})[pd[0]] = _num(d.get("value"))
    main = max((k for k in ("M", "Q", "S") if k in by_kind), key=lambda k: len(by_kind[k]), default=None)
    if main is None:
        main = "A" if "A" in by_kind else "avg" if "avg" in by_kind else None
    if main is None:
        return "M", []
    obs = [{"date": d, "value": v} for d, v in sorted(by_kind[main].items())]
    return {"M": "M", "Q": "Q", "S": "Q", "A": "A", "avg": "A"}[main], obs


def _check(d: dict, code: str) -> dict:
    """The series block of a response; SourceError for refusals, LookupError for unknown series."""
    msgs = [str(m) for m in (d.get("message") or [])]
    low = " ".join(msgs).lower()
    if d.get("status") != "REQUEST_SUCCEEDED":
        if "threshold" in low or "daily" in low:
            raise SourceError(SOURCE, "limite diário de consultas da BLS atingido (sem chave: 25/dia; com chave: 500/dia) / BLS daily query limit reached (without a key: 25/day; with a key: 500/day)")
        if "key" in low:
            raise SourceError(SOURCE, "chave BLS_API_KEY inválida ou não ativada / BLS_API_KEY invalid or not activated")
        raise SourceError(SOURCE, "; ".join(msgs)[:200] or "consulta não processada / query not processed")
    series = ((d.get("Results") or {}).get("series") or [{}])[0]
    if not series.get("data") and ("invalid series" in low or "does not exist" in low):
        raise LookupError(f"BLS: série {code} não encontrada / BLS: series {code} not found")
    return series


def _label(code: str, catalog: dict | None) -> tuple[str, str]:
    if code in _BY_CODE:
        return _BY_CODE[code][1], _BY_CODE[code][3]
    title = (catalog or {}).get("series_title")
    if title:
        return title, ""
    return f"BLS {SURVEYS.get(code[:2], '')} {code}".replace("  ", " "), ""


def _fetch(code: str, chunks: int) -> dict:
    key = config.BLS_API_KEY
    span = 20 if key else 10
    end = date.today().year
    rows, catalog = [], None
    for i in range(chunks):
        hi = end - i * span
        body = {"seriesid": [code], "startyear": str(hi - span + 1), "endyear": str(hi)}
        if key:
            body.update(registrationkey=key, catalog=True)
        s = _check(post_json(API, body, SOURCE, idempotent=True), code)
        catalog = catalog or s.get("catalog")
        if not s.get("data"):
            if i == 0:
                raise LookupError(f"BLS: série {code} sem observações / BLS: series {code} has no observations")
            break
        rows += s["data"]
    freq, obs = parse(rows)
    label, unit = _label(code, catalog)
    return {"label": label, "unit": unit, "freq": freq, "obs": obs}


def trim(obs: list[dict], years: int, freq: str) -> list[dict]:
    years = max(years, 15) if freq == "A" else years
    cut = (date.today() - timedelta(days=round(365.25 * years))).isoformat()
    return [o for o in obs if o["date"] >= cut]


def series(code: str, years: int) -> dict:
    real = code.strip().upper()
    known = _BY_CODE.get(real)
    freq_hint = known[4] if known else "M"
    want = max(years, 15) if freq_hint == "A" else years
    span = 20 if config.BLS_API_KEY else 10
    chunks = max(1, min(3, math.ceil(want / span)))
    data, ingested, stale = cached(f"bls:{real}:{chunks}:{'k' if config.BLS_API_KEY else 'n'}",
                                   TTL.get(freq_hint, TTL_DEFAULT), lambda: _fetch(real, chunks))
    return {"id": f"{PREFIX}:{code}", "label": data["label"], "unit": data["unit"], "freq": data["freq"],
            "obs": trim(data["obs"], years, data["freq"]), "source": SOURCE,
            "url": f"https://data.bls.gov/timeseries/{real}", "ingested_at": ingested, "stale": stale, "error": None}


def search(text: str, limit: int = 20) -> list[dict]:
    terms = _norm(text).split()
    if not terms:
        return []
    out = []
    for code, pt, en, unit, freq in CATALOG:
        hay = _norm(f"{code} {pt} {en} {SURVEYS.get(code[:2], '')}")
        if all(t in hay for t in terms):
            out.append({"id": f"{PREFIX}:{code}", "code": code, "name": pt, "source": SOURCE, "freq": freq, "unit": unit,
                        "updated": None, "active": True})
    return out[:limit]


def test() -> str:
    y = date.today().year
    body = {"seriesid": ["CUUR0000SA0"], "startyear": str(y - 1), "endyear": str(y)}
    key = config.BLS_API_KEY
    if key:
        body["registrationkey"] = key
    s = _check(post_json(API, body, SOURCE, idempotent=True), "CUUR0000SA0")
    _, obs = parse(s.get("data") or [])
    obs = [o for o in obs if o["value"] is not None]
    if not obs:
        raise SourceError(SOURCE, "resposta sem observações / response has no observations")
    mode = "com chave" if key else "sem chave: 25 consultas/dia, 10 anos por consulta"
    return f"CPI-U {obs[-1]['value']} em {obs[-1]['date'][:7]} ({mode})"
