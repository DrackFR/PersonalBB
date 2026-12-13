"""OECD: short-term indicators of OECD members and large partners, side by side (docs/oecdboard.md).

GET /api/oecd                      latest value, period and change of each indicator for each country
GET /api/oecd/series?area=&id=     the monthly (GDP: quarterly) history of one indicator for one country

Source: OECD Data Explorer SDMX (free, no key; CC BY 4.0). One query per dataflow for every country: composite leading,
business and consumer confidence indices (DF_CLI), 10-year and 3-month rates and share prices (DF_FINMARK), CPI y/y,
harmonised unemployment rate and real GDP q/q. The API limits calls per hour, so results are cached 12 h. A country or
indicator without data stays blank; a failing dataflow leaves its columns empty with the error. Fixtures mode: synthetic.
"""
from __future__ import annotations

import csv
import io
from datetime import date

from . import config, fixtures
from .kvcache import cached
from .net import SourceError, get_bytes
from .sources import oecd as _oecd  # sets the request spacing of the OECD source

SOURCE = _oecd.SOURCE
PAGE = "https://data-explorer.oecd.org/"
BASE = "https://sdmx.oecd.org/public/rest/data"
TTL = 12 * 3600
YEARS = 3
AREAS = (
    "AUS AUT BEL CAN CHL COL CRI CZE DNK EST FIN FRA DEU GRC HUN ISL IRL ISR ITA JPN KOR LVA LTU LUX MEX NLD NZL NOR "
    "POL PRT SVK SVN ESP SWE CHE TUR GBR USA BRA CHN IND IDN ZAF OECD G20 EA20 EA21").split()
NAMES = {
    "AUS": ("Austrália", "Australia"), "AUT": ("Áustria", "Austria"), "BEL": ("Bélgica", "Belgium"),
    "CAN": ("Canadá", "Canada"), "CHL": ("Chile", "Chile"), "COL": ("Colômbia", "Colombia"),
    "CRI": ("Costa Rica", "Costa Rica"), "CZE": ("Tchéquia", "Czechia"), "DNK": ("Dinamarca", "Denmark"),
    "EST": ("Estônia", "Estonia"), "FIN": ("Finlândia", "Finland"), "FRA": ("França", "France"),
    "DEU": ("Alemanha", "Germany"), "GRC": ("Grécia", "Greece"), "HUN": ("Hungria", "Hungary"),
    "ISL": ("Islândia", "Iceland"), "IRL": ("Irlanda", "Ireland"), "ISR": ("Israel", "Israel"), "ITA": ("Itália", "Italy"),
    "JPN": ("Japão", "Japan"), "KOR": ("Coreia do Sul", "South Korea"), "LVA": ("Letônia", "Latvia"),
    "LTU": ("Lituânia", "Lithuania"), "LUX": ("Luxemburgo", "Luxembourg"), "MEX": ("México", "Mexico"),
    "NLD": ("Países Baixos", "Netherlands"), "NZL": ("Nova Zelândia", "New Zealand"), "NOR": ("Noruega", "Norway"),
    "POL": ("Polônia", "Poland"), "PRT": ("Portugal", "Portugal"), "SVK": ("Eslováquia", "Slovakia"),
    "SVN": ("Eslovênia", "Slovenia"), "ESP": ("Espanha", "Spain"), "SWE": ("Suécia", "Sweden"),
    "CHE": ("Suíça", "Switzerland"), "TUR": ("Turquia", "Turkey"), "GBR": ("Reino Unido", "United Kingdom"),
    "USA": ("Estados Unidos", "United States"), "BRA": ("Brasil", "Brazil"), "CHN": ("China", "China"),
    "IND": ("Índia", "India"), "IDN": ("Indonésia", "Indonesia"), "ZAF": ("África do Sul", "South Africa"),
    "OECD": ("OCDE", "OECD"), "G20": ("G20", "G20"), "EA20": ("Zona do euro", "Euro area"),
    "EA21": ("Zona do euro", "Euro area"),
}
# dataflow key template -> {indicator id: value of the column that tells indicators apart}
QUERIES = {
    "cli": ("OECD.SDD.STES,DSD_STES@DF_CLI,/{a}.M.LI+BCICP+CCICP.IX._Z.AA.IX._Z.H", "MEASURE",
            {"cli": "LI", "bci": "BCICP", "cci": "CCICP"}),
    "fin": ("OECD.SDD.STES,DSD_STES@DF_FINMARK,/{a}.M.IR3TIB+IRLT+SHARE......", "MEASURE",
            {"y10": "IRLT", "r3m": "IR3TIB", "shares": "SHARE"}),
    "cpi": ("OECD.SDD.TPS,DSD_PRICES@DF_PRICES_ALL,/{a}.M.N.CPI.PA._T.N.GY", "MEASURE", {"cpi": "CPI"}),
    "une": ("OECD.SDD.TPS,DSD_LFS@DF_IALFS_UNE_M,/{a}.UNE_LF_M.PT_LF_SUB._Z.Y._T.Y_GE15._Z.M", "MEASURE",
            {"une": "UNE_LF_M"}),
    "gdp": ("OECD.SDD.NAD,DSD_NAMAIN1@DF_QNA,/Q.Y.{a}.S1.S1.B1GQ._Z._Z._Z.PC.L.G1.T0102", "TRANSACTION", {"gdp": "B1GQ"}),
}
INDICATORS = [
    ("cli", "Indicador antecedente (CLI)", "Leading indicator (CLI)", "index"),
    ("bci", "Confiança empresarial", "Business confidence", "index"),
    ("cci", "Confiança do consumidor", "Consumer confidence", "index"),
    ("gdp", "PIB real t/t (%)", "Real GDP q/q (%)", "pct"),
    ("cpi", "IPC a/a (%)", "CPI y/y (%)", "pct"),
    ("une", "Desemprego (%)", "Unemployment (%)", "pct"),
    ("r3m", "Juro 3 meses (%)", "3-month rate (%)", "pct"),
    ("y10", "Juro 10 anos (%)", "10-year rate (%)", "pct"),
    ("shares", "Ações, a/a (%)", "Share prices y/y (%)", "pct_calc"),
]
NOTES = [
    "Índices de confiança e CLI: 100 = média de longo prazo. Ações a/a calculada do índice mensal. / "
    "Confidence and CLI: 100 = long-run average. Share prices y/y computed from the monthly index.",
]


def parse(text: str, column: str, wanted: dict[str, str]) -> dict[str, dict[str, list[list]]]:
    """{indicator: {area: [[period, value]]}} of a csvfile answer."""
    by_code = {code: ind for ind, code in wanted.items()}
    out: dict[str, dict[str, dict[str, float]]] = {}
    for r in csv.DictReader(io.StringIO(text)):
        ind, area, period = by_code.get(r.get(column)), r.get("REF_AREA"), r.get("TIME_PERIOD")
        if not ind or not area or not period:
            continue
        try:
            value = float(r.get("OBS_VALUE") or "")
        except ValueError:
            continue
        out.setdefault(ind, {}).setdefault(area, {})[period] = round(value, 3)
    return {ind: {a: [[p, s[p]] for p in sorted(s)] for a, s in areas.items()} for ind, areas in out.items()}


def yoy_series(points: list[list]) -> list[list]:
    """Year-on-year change (%) of a monthly index."""
    by = dict(points)
    out = []
    for p, v in points:
        prior = by.get(f"{int(p[:4]) - 1}{p[4:]}")
        if prior:
            out.append([p, round((v / prior - 1) * 100, 2)])
    return out


def merge_euro(data: dict[str, dict[str, list[list]]]) -> None:
    """The euro area changed composition (20 members until 2025, 21 from 2026) and dataflows switch codes at different
    times: each indicator keeps, under EA20, the series that ends latest."""
    for series in data.values():
        new = series.pop("EA21", None)
        if new and (not series.get("EA20") or new[-1][0] > series["EA20"][-1][0]):
            series["EA20"] = new


def table(data: dict[str, dict[str, list[list]]]) -> list[dict]:
    rows = []
    for area in AREAS:
        cells = {}
        for ind, *_ in INDICATORS:
            pts = (data.get(ind) or {}).get(area)
            if not pts:
                continue
            last = pts[-1]
            prev = pts[-2] if len(pts) > 1 else None
            cells[ind] = {"v": last[1], "period": last[0], "chg": None if prev is None else round(last[1] - prev[1], 2)}
        if cells:
            pt, en = NAMES[area]
            rows.append({"area": area, "pt": pt, "en": en, "cells": cells})
    return rows


def _fixture(key: str) -> dict:
    wanted = QUERIES[key][2]
    months = [f"{2028 + i // 12}-{i % 12 + 1:02d}" for i in range(30)]
    if key == "gdp":
        months = [f"{2028 + i // 4}-Q{i % 4 + 1}" for i in range(10)]
    return {ind: {a: [[m, round(100 + (j + i) % 7 * 0.3, 2)] for i, m in enumerate(months)] for j, a in
                  enumerate(("USA", "BRA", "DEU", "JPN", "OECD"))} for ind in wanted}


def _load(key: str) -> tuple[dict, str | None, bool]:
    template, column, wanted = QUERIES[key]
    if config.MODE == "fixtures":
        return _fixture(key), None, False
    start = f"{date.today().year - YEARS - (1 if key == 'fin' else 0)}-01"

    def fetch():
        url = f"{BASE}/{template.format(a='+'.join(AREAS))}?startPeriod={start}&format=csvfile&detail=dataonly"
        data = parse(get_bytes(url, SOURCE, timeout=90).decode("utf-8", "replace"), column, wanted)
        if not data:
            raise SourceError(SOURCE, f"{key}: resposta sem observações / answer without observations")
        return data

    return cached(f"oecdboard:{key}:{start}", TTL, fetch)


def load_all() -> tuple[dict, dict]:
    data, sources = {}, {}
    for key in QUERIES:
        try:
            got, ingested, stale = _load(key)
            data.update(got)
            sources[key] = {"source": fixtures.SOURCE if config.MODE == "fixtures" else SOURCE, "url": PAGE,
                            "ingested_at": ingested, "stale": stale, "error": None}
        except (SourceError, ValueError, KeyError) as e:
            sources[key] = {"source": SOURCE, "url": PAGE, "ingested_at": None, "stale": True, "error": str(e)}
    merge_euro(data)
    if "shares" in data:
        data["shares"] = {a: yoy_series(p) for a, p in data["shares"].items()}
    return data, sources


def h_board(q):
    data, sources = load_all()
    if not data:
        raise SourceError(SOURCE, next(s["error"] for s in sources.values() if s["error"]))
    return {"rows": table(data), "indicators": [{"id": i, "pt": p, "en": e, "unit": u} for i, p, e, u in INDICATORS],
            "sources": sources, "notes": NOTES, "fixture": config.MODE == "fixtures"}


def h_series(q):
    area, ind = str(q.get("area") or "").upper(), str(q.get("id") or "").lower()
    key = next((k for k, v in QUERIES.items() if ind in v[2]), None)
    if area not in AREAS or not key:
        raise ValueError("use ?area=BRA&id=cpi (ids: " + ", ".join(i for i, *_ in INDICATORS) + ")")
    got, ingested, stale = _load(key)
    merge_euro(got)
    points = (got.get(ind) or {}).get("EA20" if area == "EA21" else area) or []
    if ind == "shares":
        points = yoy_series(points)
    pt, en = NAMES[area]
    label = next((p, e) for i, p, e, _ in INDICATORS if i == ind)
    return {"area": area, "pt": pt, "en": en, "id": ind, "label_pt": label[0], "label_en": label[1], "points": points,
            "source": fixtures.SOURCE if config.MODE == "fixtures" else SOURCE, "url": PAGE, "ingested_at": ingested,
            "stale": stale, "fixture": config.MODE == "fixtures"}


ROUTES_GET = [(r"^/api/oecd$", h_board), (r"^/api/oecd/series$", h_series)]
