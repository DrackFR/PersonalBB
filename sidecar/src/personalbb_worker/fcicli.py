"""FCI and CLI: financial-conditions indices, OECD leading indicators and free business surveys (docs/fcicli.md).

GET /api/fci        financial conditions: Chicago Fed NFCI and ANFCI, St. Louis Fed STLFSI4, Kansas City Fed KCFSI
                    (all from FRED) and the ECB's CISS systemic-stress index for the euro area.
GET /api/cli        OECD composite leading indicator, business confidence and consumer confidence by country (OECD
                    SDMX, amplitude adjusted, long-run average = 100).
GET /api/bizsurvey  regional Fed manufacturing surveys, the Chicago Fed activity index, Michigan consumer sentiment,
                    ifo Business Climate and China's official (NBS) manufacturing PMI via DBnomics.

S&P Global / Caixin PMIs are licensed data and are not here; the surveys above are the free substitutes, and they are
not PMIs except where the name says so. The percentile of the latest value within the window shown, the 3-month
change and the CLI phase are computed here. Phase: above 100 and rising "expansion", above and falling "downturn",
below and falling "slowdown", below and rising "recovery".
"""
from __future__ import annotations

import csv
import io
import math
from datetime import date, timedelta

from . import config, fixtures, macrofetch
from .kvcache import cached
from .net import SourceError, get_bytes
from .sources import dbnomics, fred, ifo

ECB_URL = "https://data-api.ecb.europa.eu/service/data/CISS/D.U2.Z0Z.4F.EC.SS_CIN.IDX?startPeriod={start}&format=csvdata"
ECB_PAGE = "https://data.ecb.europa.eu/data/datasets/CISS"
OECD_URL = ("https://sdmx.oecd.org/public/rest/data/OECD.SDD.STES,DSD_STES@DF_CLI,/{areas}.M.{measure}.IX._Z.AA.IX._Z.H"
            "?startPeriod={start}&format=csvfile")
OECD_PAGE = "https://data-explorer.oecd.org/vis?df[ds]=dsDisseminateFinalDMZ&df[id]=DSD_STES%40DF_CLI&df[ag]=OECD.SDD.STES"
CHINA_PMI = "NBS.M_A0B01.A0B0101"
CHINA_PAGE = "https://db.nomics.world/NBS/M_A0B01/A0B0101"
FRED_PAGE = "https://fred.stlouisfed.org/series/{id}"
YEARS = 10

# id, pt, en, unit, how to read pt, en
FCI_SERIES = (
    ("NFCI", "NFCI — condições financeiras (Fed de Chicago)", "NFCI — financial conditions (Chicago Fed)", "índice",
     "Acima de 0 = condições mais apertadas que a média histórica", "Above 0 = tighter than the historical average"),
    ("ANFCI", "ANFCI — NFCI ajustado ao ciclo", "ANFCI — NFCI adjusted for the cycle", "índice",
     "Acima de 0 = mais apertado do que o ciclo econômico explica", "Above 0 = tighter than the economy would imply"),
    ("STLFSI4", "STLFSI — estresse financeiro (Fed de St. Louis)", "STLFSI — financial stress (St. Louis Fed)", "índice",
     "Acima de 0 = estresse acima da média", "Above 0 = above-average stress"),
    ("KCFSI", "KCFSI — estresse financeiro (Fed de Kansas City)", "KCFSI — financial stress (Kansas City Fed)", "índice",
     "Acima de 0 = estresse acima da média", "Above 0 = above-average stress"),
)
CISS = ("CISS", "CISS — estresse sistêmico, zona do euro (BCE)", "CISS — systemic stress, euro area (ECB)", "0 a 1",
        "Quanto mais perto de 1, maior o estresse", "The closer to 1, the higher the stress")

# FRED id, pt, en, group, zero line (None when the level has no natural zero)
SURVEYS = (
    ("GACDISA066MSFRBNY", "Empire State (Fed de Nova York), atividade geral", "Empire State (NY Fed), general business", "fed", 0),
    ("GACDFSA066MSFRBPHI", "Fed da Filadélfia, atividade geral", "Philadelphia Fed, general activity", "fed", 0),
    ("BACTSAMFRBDAL", "Fed de Dallas, atividade geral (manufatura)", "Dallas Fed, general business activity", "fed", 0),
    ("CFNAI", "CFNAI — atividade nacional (Fed de Chicago)", "CFNAI — national activity (Chicago Fed)", "us", 0),
    ("UMCSENT", "Confiança do consumidor (Michigan)", "Consumer sentiment (Michigan)", "us", None),
)

CLI_AREAS = (("USA", "Estados Unidos", "United States"), ("CHN", "China", "China"), ("DEU", "Alemanha", "Germany"),
             ("JPN", "Japão", "Japan"), ("GBR", "Reino Unido", "United Kingdom"), ("FRA", "França", "France"),
             ("ITA", "Itália", "Italy"), ("ESP", "Espanha", "Spain"), ("CAN", "Canadá", "Canada"),
             ("AUS", "Austrália", "Australia"), ("BRA", "Brasil", "Brazil"), ("MEX", "México", "Mexico"),
             ("IND", "Índia", "India"), ("IDN", "Indonésia", "Indonesia"), ("KOR", "Coreia do Sul", "South Korea"),
             ("TUR", "Turquia", "Turkey"), ("ZAF", "África do Sul", "South Africa"), ("G7", "G7", "G7"),
             ("G20", "G20", "G20"))
MEASURES = {"cli": "LI", "business": "BCICP", "consumer": "CCICP"}
NOTE_PMI = ("PMIs da S&P Global/Caixin são dados licenciados e não estão aqui; a confiança empresarial da OCDE e as "
            "sondagens abaixo são substitutos gratuitos. / S&P Global and Caixin PMIs are licensed and not included; OECD "
            "business confidence and the surveys below are free substitutes.")


def _err(source: str, e: Exception) -> dict:
    return {"source": source, "ingested_at": None, "stale": True, "error": str(e)}


def _fixture(seed: int, n: int, step: int, base: float, amp: float) -> list[list]:
    end = macrofetch._today() - timedelta(days=step)
    return [[(end - timedelta(days=step * (n - 1 - i))).isoformat(), round(base + amp * math.sin((i + seed) / 7), 3)]
            for i in range(n)]


def stats(obs: list[list]) -> dict:
    """last value and date, change on the observation ~3 months before, percentile within the window."""
    if not obs:
        return {"last": None, "last_date": None, "chg_3m": None, "percentile": None}
    day, value = obs[-1]
    cut = (date.fromisoformat(day) - timedelta(days=88)).isoformat()
    before = [v for d, v in obs if d <= cut]
    return {"last": value, "last_date": day, "chg_3m": round(value - before[-1], 3) if before else None,
            "percentile": round(100 * sum(1 for _, v in obs if v <= value) / len(obs), 1)}


def thin(obs: list[list], limit: int = 600) -> list[list]:
    """At most `limit` points, keeping the last one (charts do not need ten years of daily values)."""
    if len(obs) <= limit:
        return obs
    step = math.ceil(len(obs) / limit)
    return obs[::-1][::step][::-1]


def phase(value: float | None, change: float | None) -> str | None:
    if value is None or change is None:
        return None
    if value >= 100:
        return "expansion" if change >= 0 else "downturn"
    return "recovery" if change >= 0 else "slowdown"


# ------------------------------------------------------------------ parsing (pure)

def parse_ciss(text: str) -> list[list]:
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        try:
            out.append([row["TIME_PERIOD"], float(row["OBS_VALUE"])])
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(out)


def parse_oecd(text: str) -> dict[str, list[list]]:
    """OECD CSV → {area: [["YYYY-MM-01", value], …]} oldest first."""
    out: dict[str, list[list]] = {}
    for row in csv.DictReader(io.StringIO(text)):
        try:
            area, period, value = row["REF_AREA"], row["TIME_PERIOD"], float(row["OBS_VALUE"])
        except (KeyError, TypeError, ValueError):
            continue
        out.setdefault(area, []).append([f"{period[:7]}-01", round(value, 3)])
    return {a: sorted(v) for a, v in out.items()}


# ------------------------------------------------------------------ fetch

def _fred(series_id: str) -> tuple[list[list], dict]:
    s = fred.series(series_id, YEARS)
    obs = [[o["date"], o["value"]] for o in s["obs"] if o["value"] is not None]
    return obs, {"source": s["source"], "ingested_at": s["ingested_at"], "stale": s["stale"], "error": s.get("error")}


def _ciss() -> tuple[list[list], dict]:
    start = (macrofetch._today() - timedelta(days=365 * YEARS)).isoformat()

    def fetch():
        obs = parse_ciss(get_bytes(ECB_URL.format(start=start), "ECB", timeout=60).decode("utf-8", "replace"))
        if not obs:
            raise SourceError("ECB", "CISS sem observações / CISS without observations")
        return obs

    obs, ingested, stale = cached(f"fci:ciss:{start[:7]}", 12 * 3600, fetch)
    return obs, {"source": "ECB", "ingested_at": ingested, "stale": stale, "error": None}


def h_fci(q):
    fx = config.MODE == "fixtures"
    rows = []
    for i, (sid, pt, en, unit, how_pt, how_en) in enumerate((*FCI_SERIES, CISS)):
        try:
            if fx:
                obs, meta = _fixture(i, 260, 7, 0.2 if sid == "CISS" else -0.3, 0.1 if sid == "CISS" else 0.4), {
                    "source": fixtures.SOURCE, "ingested_at": None, "stale": False, "error": None}
            else:
                obs, meta = _ciss() if sid == "CISS" else _fred(sid)
        except (SourceError, ValueError, KeyError) as e:
            obs, meta = [], _err("ECB" if sid == "CISS" else "FRED", e)
        rows.append({"id": sid, "name_pt": pt, "name_en": en, "unit": unit, "read_pt": how_pt, "read_en": how_en,
                     **stats(obs), "obs": thin(obs), "url": ECB_PAGE if sid == "CISS" else FRED_PAGE.format(id=sid), **meta})
    return {"series": rows, "window_years": YEARS, "fixture": fx}


def _oecd(measure: str) -> tuple[dict, dict]:
    start = f"{macrofetch._today().year - 5}-01"
    areas = "+".join(a for a, _, _ in CLI_AREAS)

    def fetch():
        url = OECD_URL.format(areas=areas, measure=measure, start=start)
        data = parse_oecd(get_bytes(url, "OECD", timeout=90).decode("utf-8", "replace"))
        if not data:
            raise SourceError("OECD", f"{measure}: resposta sem observações / answer without observations")
        return data

    data, ingested, stale = cached(f"cli:oecd:{measure}:{start}", 12 * 3600, fetch)
    return data, {"source": "OECD", "url": OECD_PAGE, "ingested_at": ingested, "stale": stale, "error": None}


def h_cli(q):
    fx = config.MODE == "fixtures"
    data, sources = {}, {}
    for key, measure in MEASURES.items():
        try:
            if fx:
                data[key] = {a: [[f"{d[:7]}-01", v] for d, v in _fixture(i + len(key), 48, 30, 100, 1.5)]
                             for i, (a, _, _) in enumerate(CLI_AREAS)}
                sources[key] = {"source": fixtures.SOURCE, "url": None, "ingested_at": None, "stale": False, "error": None}
            else:
                data[key], sources[key] = _oecd(measure)
        except (SourceError, ValueError, KeyError) as e:
            data[key], sources[key] = {}, _err("OECD", e)
    rows = []
    for code, pt, en in CLI_AREAS:
        obs = data["cli"].get(code) or []
        s = stats(obs)
        row = {"code": code, "name_pt": pt, "name_en": en, "cli": s["last"], "cli_month": (s["last_date"] or "")[:7] or None,
               "cli_chg_3m": s["chg_3m"], "phase": phase(s["last"], s["chg_3m"]), "obs": obs}
        for key in ("business", "consumer"):
            x = stats(data[key].get(code) or [])
            row[key], row[f"{key}_month"], row[f"{key}_chg_3m"] = x["last"], (x["last_date"] or "")[:7] or None, x["chg_3m"]
        rows.append(row)
    return {"rows": rows, "sources": sources, "note": NOTE_PMI, "fixture": fx}


def _survey_row(sid: str, pt: str, en: str, group: str, zero, obs: list[list], meta: dict, url: str) -> dict:
    s = stats(obs)
    prev = obs[-2][1] if len(obs) > 1 else None
    return {"id": sid, "name_pt": pt, "name_en": en, "group": group, "zero": zero, **s,
            "prev": prev, "chg": None if prev is None else round(s["last"] - prev, 3), "obs": obs[-60:], "url": url, **meta}


def h_surveys(q):
    fx = config.MODE == "fixtures"
    ok = {"source": fixtures.SOURCE, "ingested_at": None, "stale": False, "error": None}
    rows = []
    for i, (sid, pt, en, group, zero) in enumerate(SURVEYS):
        try:
            obs, meta = (_fixture(i, 60, 30, 5 if zero == 0 else 60, 8), ok) if fx else _fred(sid)
        except (SourceError, ValueError, KeyError) as e:
            obs, meta = [], _err("FRED", e)
        rows.append(_survey_row(sid, pt, en, group, zero, obs, meta, FRED_PAGE.format(id=sid)))

    try:
        if fx:
            series = {"climate": _fixture(1, 60, 30, 90, 3), "situation": _fixture(2, 60, 30, 89, 3),
                      "expectations": _fixture(3, 60, 30, 91, 3)}
            meta = ok
        else:
            data, ingested, stale = ifo.business_climate(macrofetch._today())
            series = {k: [[f"{r['month']}-01", r[k]] for r in data["rows"] if r[k] is not None]
                      for k in ("climate", "situation", "expectations")}
            meta = {"source": ifo.SOURCE, "ingested_at": ingested, "stale": stale, "error": None}
    except (SourceError, ValueError, KeyError) as e:
        series, meta = {"climate": [], "situation": [], "expectations": []}, _err(ifo.SOURCE, e)
    for key, pt, en in (("climate", "ifo — clima de negócios (Alemanha)", "ifo — business climate (Germany)"),
                        ("situation", "ifo — situação atual", "ifo — current situation"),
                        ("expectations", "ifo — expectativas", "ifo — expectations")):
        rows.append(_survey_row(f"IFO_{key.upper()}", pt, en, "ifo", 100, series[key], meta, ifo.PAGE))

    try:
        if fx:
            obs, meta = _fixture(4, 36, 30, 50, 1.2), ok
        else:
            s = dbnomics.series(CHINA_PMI, 5)
            obs = [[o["date"], o["value"]] for o in s["obs"] if o["value"] is not None]
            meta = {"source": "NBS (via DBnomics)", "ingested_at": s["ingested_at"], "stale": s["stale"], "error": s.get("error")}
    except (SourceError, LookupError, ValueError, KeyError) as e:
        obs, meta = [], _err("NBS (via DBnomics)", e)
    # the mirror can lag the official release by months: say so instead of passing an old reading as current
    if obs and (macrofetch._today() - date.fromisoformat(obs[-1][0])).days > 75:
        meta = {**meta, "stale": True}
    rows.append(_survey_row("CHN_PMI", "China — PMI industrial oficial (NBS)", "China — official manufacturing PMI (NBS)",
                            "china", 50, obs, meta, CHINA_PAGE))
    return {"rows": rows, "note": NOTE_PMI, "fixture": fx}


ROUTES_GET = [(r"^/api/fci$", h_fci), (r"^/api/cli$", h_cli), (r"^/api/bizsurvey$", h_surveys)]
