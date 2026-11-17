"""BEA (US Bureau of Economic Analysis) national accounts — SERIES BEA:<dataset>.<table>.<line>[.<freq>].

<dataset> is NIPA or NIUNDERLYINGDETAIL, <table> the BEA TableName (T10101 = NIPA table 1.1.1, U20405 = an
underlying-detail table), <line> either the table's line number (1) or, steadier, the BEA SeriesCode shown on that line (A191RL = real GDP growth): line
numbers move when BEA restructures a table, series codes do not. <freq> is Q, A or M (default M for the monthly
tables of section 2 — T206xx, T207xx, T208xx — Q otherwise). Examples: BEA:NIPA.T10101.A191RL.Q,
BEA:NIPA.T20804.DPCCRG.M. Key required (BEA_API_KEY, free). Dates: quarter → first day of the quarter,
month → first day, year → 31 Dec. search(): the curated table below plus, with a key, BEA's own NIPA table list.
"""

import math
import re
import unicodedata
import urllib.parse
from datetime import date, timedelta

from .. import config, secrets
from ..kvcache import cached
from ..net import SourceError, get_json

SOURCE = "BEA"
PREFIX = "BEA"
KEY = "BEA_API_KEY"
KEY_REQUIRED = True
API = "https://apps.bea.gov/api/data"
PAGE = "https://apps.bea.gov/iTable/?reqid=19&step=2&isuri=1&categories=survey"
DATASETS = {"NIPA": "NIPA", "NIUNDERLYINGDETAIL": "NIUnderlyingDetail"}
TTL = {"A": 7 * 86400, "Q": 12 * 3600, "M": 12 * 3600}
WEEK = 7 * 86400
_CODE = re.compile(r"^([A-Z]+)\.([TU][0-9A-Z]+)\.([0-9A-Z]+)(?:\.([QAM]))?$")

# code (after BEA:), label pt, label en, unit, freq
CATALOG = [
    ("NIPA.T10101.A191RL.Q", "PIB real — variação trimestral anualizada", "Real GDP, % change at annual rate", "% a.a.", "Q"),
    ("NIPA.T10101.A191RL.A", "PIB real — variação anual", "Real GDP, annual % change", "%", "A"),
    ("NIPA.T10101.DPCERL.Q", "Consumo pessoal real — variação trimestral anualizada", "Real PCE, % change at annual rate", "% a.a.", "Q"),
    ("NIPA.T10105.A191RC.Q", "PIB nominal (taxa anual)", "Nominal GDP (SAAR)", "US$ {m} a.a.", "Q"),
    ("NIPA.T10106.A191RX.Q", "PIB real em dólares encadeados (taxa anual)", "Real GDP, chained dollars (SAAR)", "US$ {m} encadeados a.a.", "Q"),
    ("NIPA.T10104.A191RD.Q", "Deflator do PIB (índice de preços)", "GDP price index", "índice", "Q"),
    ("NIPA.T20804.DPCERG.M", "Índice de preços PCE", "PCE price index", "índice", "M"),
    ("NIPA.T20804.DPCCRG.M", "Núcleo do PCE (ex-alimentos e energia)", "Core PCE price index (less food and energy)", "índice", "M"),
    ("NIPA.T20600.A065RC.M", "Renda pessoal (taxa anual)", "Personal income (SAAR)", "US$ {m} a.a.", "M"),
    ("NIPA.T20600.A067RC.M", "Renda pessoal disponível (taxa anual)", "Disposable personal income (SAAR)", "US$ {m} a.a.", "M"),
    ("NIPA.T20600.A072RC.M", "Taxa de poupança pessoal (% da renda disponível)", "Personal saving rate (% of DPI)", "%", "M"),
    ("NIPA.T20600.DPCERC.M", "Consumo pessoal nominal (PCE, taxa anual)", "Personal consumption expenditures (SAAR)", "US$ {m} a.a.", "M"),
    ("NIPA.T20806.DPCERX.M", "Consumo pessoal real (PCE, dólares encadeados)", "Real PCE, chained dollars (SAAR)", "US$ {m} encadeados a.a.", "M"),
]
_BY_CODE = {c[0]: c for c in CATALOG}
EXAMPLES = [
    ("BEA:NIPA.T10101.A191RL.Q", "PIB real, variação % anualizada", "Real GDP, % change SAAR"),
    ("BEA:NIPA.T20804.DPCCRG.M", "Núcleo do PCE, índice", "Core PCE price index"),
    ("BEA:NIPA.T20600.A072RC.M", "Taxa de poupança pessoal", "Personal saving rate"),
    ("BEA:NIPA.T20600.A065RC.M", "Renda pessoal", "Personal income"),
]
_MULT = {"0": "", "3": " (mil)", "6": " (milhões)", "9": " (bilhões)"}
_SCALE = {"0": "", "3": "mil", "6": "mi", "9": "bi"}  # curated units: "{m}" = the scale BEA reports (UNIT_MULT 6 → "mi")


def _norm(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower()


def _num(v) -> float | None:
    try:
        x = float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _key() -> str:
    key = config.BEA_API_KEY
    if not key:
        raise SourceError(SOURCE, secrets.no_key_text(KEY) if secrets.isolated() else f"sem chave — cadastre {KEY} em SOURCES / no key — register {KEY} in SOURCES")
    return key


def parse_code(code: str) -> tuple[str, str, str, str]:
    """(DataSetName, TableName, line selector, freq) for 'NIPA.T10101.A191RL.Q'."""
    m = _CODE.match(code.strip().upper())
    if not m or m.group(1) not in DATASETS:
        raise LookupError("BEA:<NIPA|NIUNDERLYINGDETAIL>.<tabela>.<linha ou código>[.Q|A|M], ex.: BEA:NIPA.T10101.A191RL.Q / BEA:<NIPA|NIUNDERLYINGDETAIL>.<table>.<line or code>[.Q|A|M], e.g.: BEA:NIPA.T10101.A191RL.Q")
    ds, table, sel, freq = m.groups()
    if not freq:
        freq = "M" if table[:4] in ("T206", "T207", "T208") else "Q"
    return DATASETS[ds], table, sel, freq


def period_date(tp: str) -> str | None:
    """BEA TimePeriod → date: 2024Q3 → 2024-07-01, 2024M07 → 2024-07-01, 2024 → 2024-12-31."""
    tp = (tp or "").strip().upper()
    m = re.match(r"^(\d{4})(?:([QM])(\d{1,2}))?$", tp)
    if not m:
        return None
    y, kind, n = m.group(1), m.group(2), m.group(3)
    if not kind:
        return f"{y}-12-31"
    n = int(n)
    if kind == "Q" and 1 <= n <= 4:
        return f"{y}-{3 * n - 2:02d}-01"
    if kind == "M" and 1 <= n <= 12:
        return f"{y}-{n:02d}-01"
    return None


def _error(d: dict) -> str | None:
    """BEA's error description (at BEAAPI.Error or BEAAPI.Results.Error; a dict or a list of them), else None."""
    api = d.get("BEAAPI") or {}
    res = api.get("Results")
    err = api.get("Error") or (res.get("Error") if isinstance(res, dict) else None)
    if not err:
        return None
    if isinstance(err, list):
        err = err[0] if err else {}
    if isinstance(err, dict):
        detail = err.get("ErrorDetail")
        desc = err.get("APIErrorDescription") or (detail.get("Description") if isinstance(detail, dict) else None)
        return str(desc or err.get("APIErrorCode") or "erro")[:200]
    return str(err)[:200]


def _results(d: dict) -> dict:
    msg = _error(d)
    if msg:
        low = msg.lower()
        if "userid" in low or "user id" in low or "api key" in low:
            raise SourceError(SOURCE, "chave BEA_API_KEY inválida ou não ativada (ative pelo e-mail da BEA) / invalid or unactivated BEA_API_KEY (activate it via the BEA e-mail)")
        if "limit" in low or "exceed" in low or "throttl" in low:
            raise SourceError(SOURCE, f"limite de uso da API BEA: {msg} / BEA API usage limit: {msg}")
        raise LookupError(f"BEA: {msg}")
    res = (d.get("BEAAPI") or {}).get("Results")
    if isinstance(res, list):
        res = res[0] if res else {}
    return res or {}


def parse(rows: list[dict], sel: str) -> tuple[dict, list[dict]]:
    """(first matching row, ascending obs) for a line number or a SeriesCode."""
    if sel.isdigit():
        mine = [r for r in rows if str(r.get("LineNumber", "")).strip() == sel]
    else:
        mine = [r for r in rows if str(r.get("SeriesCode", "")).upper() == sel]
        lines = sorted({int(r["LineNumber"]) for r in mine if str(r.get("LineNumber", "")).isdigit()})
        if len(lines) > 1:  # the same series shown twice in a table: keep its first line
            mine = [r for r in mine if str(r.get("LineNumber")) == str(lines[0])]
    by_date = {}
    for r in mine:
        dt = period_date(r.get("TimePeriod"))
        if dt:
            by_date[dt] = _num(r.get("DataValue"))
    return (mine[0] if mine else {}), [{"date": k, "value": v} for k, v in sorted(by_date.items())]


def _years(years: int, freq: str) -> list[int]:
    n = max(years, 15) if freq == "A" else years
    y = date.today().year
    return list(range(y - n, y + 1))


def _fetch(ds: str, table: str, sel: str, freq: str, years: int) -> dict:
    params = {"UserID": _key(), "method": "GetData", "DataSetName": ds, "TableName": table, "Frequency": freq,
              "Year": ",".join(str(y) for y in _years(years, freq)), "ResultFormat": "JSON"}
    res = _results(get_json(f"{API}?{urllib.parse.urlencode(params)}", SOURCE, timeout=60))
    first, obs = parse(res.get("Data") or [], sel)
    if not obs:
        raise LookupError(f"BEA: {table} linha/série {sel} sem dados ({freq}) / BEA: {table} line/series {sel} has no data ({freq})")
    mult = str(first.get("UNIT_MULT", "0")).strip()
    unit = (first.get("CL_UNIT") or "") + _MULT.get(mult, "")
    return {"label": f"{first.get('LineDescription') or sel} — {table}", "unit": unit.strip(), "mult": mult, "obs": obs,
            "series_code": first.get("SeriesCode"), "line": first.get("LineNumber")}


def trim(obs: list[dict], years: int, freq: str) -> list[dict]:
    years = max(years, 15) if freq == "A" else years
    cut = (date.today() - timedelta(days=round(365.25 * years))).isoformat()
    return [o for o in obs if o["date"] >= cut]


def series(code: str, years: int) -> dict:
    ds, table, sel, freq = parse_code(code)
    _key()
    norm_code = f"{ds.upper()}.{table}.{sel}.{freq}"
    data, ingested, stale = cached(f"bea:{norm_code}:{years}", TTL[freq], lambda: _fetch(ds, table, sel, freq, years))
    known = _BY_CODE.get(norm_code)
    unit = known[3].replace("{m}", _SCALE.get(data.get("mult", "0"), "")).replace("  ", " ") if known else data["unit"]
    return {"id": f"{PREFIX}:{code}", "label": known[1] if known else data["label"], "unit": unit, "freq": freq,
            "obs": trim(data["obs"], years, freq), "source": SOURCE, "url": PAGE, "ingested_at": ingested, "stale": stale,
            "error": None}


def _tables() -> list[dict]:
    params = {"UserID": _key(), "method": "GetParameterValues", "DataSetName": "NIPA", "ParameterName": "TableName",
              "ResultFormat": "JSON"}
    data, _, _ = cached("bea:tables:NIPA", WEEK, lambda: _results(
        get_json(f"{API}?{urllib.parse.urlencode(params)}", SOURCE, timeout=60)).get("ParamValue") or [])
    return data


def search(text: str, limit: int = 20) -> list[dict]:
    terms = _norm(text).split()
    if not terms:
        return []
    out = []
    for code, pt, en, unit, freq in CATALOG:
        if all(t in _norm(f"{code} {pt} {en}") for t in terms):
            out.append({"id": f"{PREFIX}:{code}", "code": code, "name": pt, "source": SOURCE, "freq": freq, "unit": unit,
                        "updated": None, "active": True})
    if config.BEA_API_KEY:
        for t in _tables():
            name, desc = str(t.get("TableName") or "").upper(), str(t.get("Description") or "")
            if name and all(x in _norm(f"{name} {desc}") for x in terms):
                freq = "M" if "(M)" in desc else "Q" if "(Q)" in desc else "A"
                code = f"NIPA.{name}.1.{freq}"
                out.append({"id": f"{PREFIX}:{code}", "code": code, "name": f"{desc} — linha 1", "source": SOURCE,
                            "freq": freq, "unit": None, "updated": None, "active": True})
    seen, uniq = set(), []
    for r in out:
        if r["id"] not in seen:
            seen.add(r["id"])
            uniq.append(r)
    return uniq[:limit]


def test() -> str:
    y = date.today().year
    params = {"UserID": _key(), "method": "GetData", "DataSetName": "NIPA", "TableName": "T10101", "Frequency": "Q",
              "Year": f"{y - 1},{y}", "ResultFormat": "JSON"}
    res = _results(get_json(f"{API}?{urllib.parse.urlencode(params)}", SOURCE))
    _, obs = parse(res.get("Data") or [], "A191RL")
    obs = [o for o in obs if o["value"] is not None]
    if not obs:
        raise SourceError(SOURCE, "resposta sem observações / response without observations")
    d = obs[-1]["date"]
    return f"PIB real {d[:4]}T{(int(d[5:7]) + 2) // 3}: {obs[-1]['value']}% a.a."
