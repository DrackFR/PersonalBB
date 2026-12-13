"""Keyless energy files read by the energy screens (NRGP, DOE, ELXN, CARX, OPEC, BIOM, STORM). Every format was
checked on the live files on 2026-12-12.

- EIA dnav spreadsheets (petroleum and natural gas tables, BIFF .xls): spot prices, weekly petroleum status, gas
  storage, rotary rigs (EIA republishes Baker Hughes' counts), refinery utilisation. eia_bulk.parse_xls reads them.
- EIA "Wholesale electricity market data" (ICE day-ahead / real-time peak prices by hub), one xlsx per year.
- EIA Monthly Energy Review tables 10.4a/b: biodiesel and renewable diesel.
- NRC power reactor status (percent of licensed power per unit and day, last 365 days).
- NHC active tropical cyclones and NASA EONET open natural events.
- ONS thermal variable costs (CVU, one row per plant and week) and load interruptions.
- ANP open data: crude processed by Brazilian refineries, ethanol and biodiesel production.
- UNFCCC CDM database of project activities and issuances (8 MB xlsx).

Each function returns (data, ingested_at, stale) from the kv cache (keys "nrg:…"). In fixtures mode nothing is read:
a small deterministic set is returned (source FIXTURE)."""

import csv
import io
import json
import math
import random
import re
import unicodedata
import zipfile
from datetime import date, timedelta
from xml.etree import ElementTree

from .. import config, fixtures
from ..kvcache import cached
from ..net import SourceError, cached_file, get_bytes, get_json, now_iso
from . import anp, ccee, eexeua, eia_bulk, eia_outlook, energycharts, jodi, ons_power, owid, wbpink, yahoofut

EIA = "EIA"
XLS_URL = "https://www.eia.gov/dnav/{db}/xls/{name}.xls"
ICE_URL = "https://www.eia.gov/electricity/wholesale/xls/ice_electric-{year}.xlsx"
ICE_ARCHIVE = "https://www.eia.gov/electricity/wholesale/xls/archive/ice_electric-{year}final.xlsx"
ICE_PAGE = "https://www.eia.gov/electricity/wholesale/"
MER_URL = "https://www.eia.gov/totalenergy/data/browser/csv.php?tbl={table}"
MER_PAGE = "https://www.eia.gov/totalenergy/data/monthly/"
NRC_URL = "https://www.nrc.gov/reading-rm/doc-collections/event-status/reactor-status/powerreactorstatusforlast365days.txt"
NRC_PAGE = "https://www.nrc.gov/reading-rm/doc-collections/event-status/reactor-status/"
NHC_URL = "https://www.nhc.noaa.gov/CurrentStorms.json"
NHC_PAGE = "https://www.nhc.noaa.gov/"
EONET_URL = "https://eonet.gsfc.nasa.gov/api/v3/events?status=open&limit=600"
EONET_PAGE = "https://eonet.gsfc.nasa.gov/"
ONS_BASE = "https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/"
CVU_URL = ONS_BASE + "cvu_usitermica_se/CVU_USINA_TERMICA_{year}.csv"
CVU_PAGE = "https://dados.ons.org.br/dataset/cvu-usitermica"
INTERRUPT_URL = ONS_BASE + "interrupcao_carga/INTERRUPCAO_CARGA.csv"
INTERRUPT_PAGE = "https://dados.ons.org.br/dataset/interrupcao_carga"
ANP = "ANP"
ANP_PPPD = "https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos/processamento-de-petroleo-e-producao-de-derivados"
ANP_BIO = "https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos/producao-de-biocombustiveis"
CDM_URL = "https://cdm.unfccc.int/Statistics/Public/files/Database%20for%20PAs%20and%20PoAs.xlsx"
CDM_PAGE = "https://cdm.unfccc.int/Statistics/Public/index.html"
CDM = "UNFCCC CDM"

H = 3600
MONTHS_PT = {m: i + 1 for i, m in enumerate(("JAN", "FEV", "MAR", "ABR", "MAI", "JUN", "JUL", "AGO", "SET", "OUT", "NOV", "DEZ"))}


def fixture_mode() -> bool:
    return config.MODE == "fixtures"


def _fx(data):
    return data, now_iso(), False


def _serial(v) -> str | None:
    """Excel serial date (1900 system) to ISO."""
    if isinstance(v, (int, float)) and 1 < v < 90000:
        return (date(1899, 12, 30) + timedelta(days=int(v))).isoformat()
    return None


def prov(source: str, url: str | None, ingested_at: str | None, stale: bool) -> dict:
    """Provenance block of a route answer (FIXTURE in fixtures mode)."""
    if fixture_mode():
        return {"source": fixtures.SOURCE, "url": None, "ingested_at": ingested_at, "stale": False, "fixture": True}
    return {"source": source, "url": url, "ingested_at": ingested_at, "stale": bool(stale), "fixture": False}


def attempt(errors: list, fn, *args):
    """fn(*args), or None with the reason appended to `errors`: one source down never blanks a whole panel."""
    try:
        return fn(*args)
    except SourceError as e:
        errors.append(str(e))
        return None


def _f(v) -> float | None:
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    s = str(v or "").strip()
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        x = float(s)
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).upper().strip()


def _walk(seed: str, start: date, step: int, level: float, sigma: float, end: date | None = None) -> dict[str, float]:
    """Synthetic series for fixtures mode: {ISO day: value}, deterministic per seed."""
    rng = random.Random(seed)
    out, d, v = {}, start, level
    end = end or date.today() - timedelta(days=3)
    while d <= end:
        out[d.isoformat()] = round(v, 4)
        v *= math.exp(rng.gauss(0, sigma))
        v += (level - v) * 0.02
        d += timedelta(days=step)
    return out


# ------------------------------------------------------------------ EIA spreadsheets

# fixtures: level of the series used by the screens (everything else gets 1 000)
_FIX_LEVEL = {"RWTC": 80, "RBRTE": 84, "RNGWHHD": 3.1, "WCESTUS1": 430000, "WPULEUS3": 92, "MOPUEUS2": 91,
              "NW2_EPG0_SWO_R48_BCF": 3200, "WCRFPUS2": 13500, "E_ERTRR0_XR0_NUS_C": 590,
              "WGIRIUS2": 17000, "MGIRIUS2": 17000, "MOCLEUS2": 18000}
_FIX_KEYS = {
    "PET_PRI_SPT_S1_D": ["RWTC", "RBRTE", "EER_EPMRU_PF4_Y35NY_DPG", "EER_EPMRU_PF4_RGC_DPG", "EER_EPMRR_PF4_Y05LA_DPG",
                         "EER_EPD2F_PF4_Y35NY_DPG", "EER_EPD2DXL0_PF4_Y35NY_DPG", "EER_EPD2DXL0_PF4_RGC_DPG",
                         "EER_EPD2DC_PF4_Y05LA_DPG", "EER_EPJK_PF4_RGC_DPG", "EER_EPLLPA_PF4_Y44MB_DPG"],
    "NG_PRI_FUT_S1_D": ["RNGWHHD"],
    "PET_SUM_SNDW_DCUS_NUS_W": ["WCRFPUS2", "WCRRIUS2", "WGIRIUS2", "WPULEUS3", "WCRIMUS2", "WCREXUS2", "WTTIMUS2", "WTTEXUS2",
                                "WRPUPUS2", "WGFUPUS2", "WDIUPUS2", "WKJUPUS2", "WGFRPUS2", "WDIRPUS2", "WKJRPUS2",
                                "WCRNTUS2", "W_EPOOXE_YOP_NUS_MBBLD", "W_EPOOXE_SAE_NUS_MBBL", "W_EPOOXE_YIR_NUS_MBBLD",
                                "W_EPOOXE_EEX_NUS-Z00_MBBLD"],
    "PET_PNP_WIUP_DCU_NUS_W": ["WPULEUS3", "WGIRIUS2"],
    "PET_STOC_WSTK_DCU_NUS_W": ["WCESTUS1", "WCSSTUS1", "WGTSTUS1", "WDISTUS1", "WKJSTUS1",
                                "WRESTUS1", "WPRSTUS1", "WTTSTUS1", "WTESTUS1"],
    "NG_STOR_WKLY_S1_W": ["NW2_EPG0_SWO_R48_BCF", "NW2_EPG0_SWO_R31_BCF", "NW2_EPG0_SWO_R32_BCF", "NW2_EPG0_SWO_R33_BCF",
                          "NW2_EPG0_SWO_R34_BCF", "NW2_EPG0_SWO_R35_BCF", "NW2_EPG0_SSO_R33_BCF", "NW2_EPG0_SNO_R33_BCF"],
    "NG_ENR_DRILL_S1_M": ["E_ERTRR0_XR0_NUS_C", "E_ERTRRO_XR0_NUS_C", "E_ERTRRG_XR0_NUS_C", "E_ERTRR0_XR0_RUSON_C",
                          "E_ERTRR0_XR0_RUSOF_C"],
    "PET_PNP_UNC_DCU_NUS_M": ["MGIRIUS2", "MOCLEUS2", "MOPUEUS2"],
}


def _fixture_xls(name: str, first: str) -> dict:
    step = 1 if name.endswith("_D") else 7 if name.endswith("_W") else 30
    start = date.fromisoformat(f"{first[:4]}-01-05")
    out = {}
    for k in _FIX_KEYS.get(name, []):
        level = _FIX_LEVEL.get(k, 2.4 if k.startswith("EER_") else 1000)
        out[k] = {"label": k, "obs": _walk(f"{name}:{k}", start, step, level, 0.015 if step < 30 else 0.02)}
    return out


def eia_xls(db: str, name: str, first: str = "2019", ttl: float = 6 * H) -> tuple[dict, str, bool]:
    """{series key: {label, obs: {YYYY-MM-DD: value}}} of one dnav table ("pet" or "ng")."""
    if db not in ("pet", "ng") or not re.fullmatch(r"[A-Z0-9_\-]+", name):
        raise ValueError("planilha EIA inválida / invalid EIA spreadsheet")
    if fixture_mode():
        return _fx(_fixture_xls(name, first))

    def fetch():
        path, _ = cached_file(XLS_URL.format(db=db, name=name), EIA, f"{name}.xls", ttl)
        return eia_bulk.parse_xls(path.read_bytes(), first)
    return cached(f"nrg:eia:{name}:{first}", ttl, fetch)


def xls_page(db: str, name: str) -> str:
    return f"https://www.eia.gov/dnav/{db}/{name.lower()}.htm"


# ------------------------------------------------------------------ EIA wholesale electricity (ICE hubs)

HUBS = {
    "PJM WH Real Time Peak": ("PJM_WEST", "PJM Oeste", "PJM West"),
    "Indiana Hub RT Peak": ("INDIANA", "Indiana Hub (MISO)", "Indiana Hub (MISO)"),
    "Nepool MH DA LMP Peak": ("NEPOOL", "Nova Inglaterra (Mass Hub)", "New England (Mass Hub)"),
    "NP15 EZ Gen DA LMP Peak": ("NP15", "Califórnia Norte (NP15)", "Northern California (NP15)"),
    "SP15 EZ Gen DA LMP Peak": ("SP15", "Califórnia Sul (SP15)", "Southern California (SP15)"),
    "Mid C Peak": ("MIDC", "Mid-Columbia (Noroeste)", "Mid-Columbia (Northwest)"),
    "Palo Verde Peak": ("PALOVERDE", "Palo Verde (Sudoeste)", "Palo Verde (Southwest)"),
    "ERCOT North 345KV Peak": ("ERCOT_N", "ERCOT Norte (Texas)", "ERCOT North (Texas)"),
}


def parse_ice(data: bytes, year: int) -> dict:
    """{hub id: {delivery day: [weighted average $/MWh, high, low, MWh]}}."""
    try:
        cells = wbpink.sheet(data, str(year), f"{year}final", source=EIA)
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as e:
        raise SourceError(EIA, f"planilha ICE ilegível ({type(e).__name__}) / unreadable ICE workbook ({type(e).__name__})") from None
    head = {c: str(v).lower() for (r, c), v in cells.items() if r == 0}
    want = {"hub": "price hub", "start": "delivery start", "avg": "wtd avg", "high": "high price", "low": "low price", "vol": "daily volume"}
    col = {k: next((c for c, h in head.items() if h.startswith(w)), None) for k, w in want.items()}
    if any(col[k] is None for k in ("hub", "start", "avg")):
        raise SourceError(EIA, "formato da planilha ICE mudou / ICE workbook format changed")
    out: dict = {}
    for r in range(1, max(r for r, _ in cells) + 1):
        hub = HUBS.get(str(cells.get((r, col["hub"])) or "").strip())
        day = _serial(cells.get((r, col["start"])))
        avg = cells.get((r, col["avg"]))
        if not hub or not day or not isinstance(avg, float):
            continue
        get = lambda k: cells.get((r, col[k])) if col[k] is not None else None  # noqa: E731
        out.setdefault(hub[0], {})[day] = [avg, get("high"), get("low"), get("vol")]
    if not out:
        raise SourceError(EIA, "planilha ICE sem preços / ICE workbook without prices")
    return out


def ice_electric(year: int) -> tuple[dict, str, bool]:
    if fixture_mode():
        start = date(year, 1, 2)
        end = min(date(year, 12, 31), date.today() - timedelta(days=10))
        return _fx({h[0]: {d: [v, v, v, 800.0] for d, v in _walk(f"ice:{h[0]}:{year}", start, 1, 55, 0.06, end).items()}
                    for h in HUBS.values()})
    past = year < date.today().year
    ttl = 30 * 24 * H if past else 24 * H

    def fetch():
        url = (ICE_ARCHIVE if past else ICE_URL).format(year=year)
        try:
            path, _ = cached_file(url, EIA, f"ice_electric-{year}.xlsx", ttl)
        except SourceError:
            if not past:
                raise
            path, _ = cached_file(ICE_URL.format(year=year), EIA, f"ice_electric-{year}.xlsx", ttl)
        return parse_ice(path.read_bytes(), year)
    return cached(f"nrg:ice:{year}", ttl, fetch)


# ------------------------------------------------------------------ EIA biodiesel and renewable diesel

# Monthly Energy Review series: (table, MSN) -> key
MER_SERIES = {"BDPRMUS": "biodiesel", "BDTCMUS": "biodiesel_use", "B1PRMUS": "renewable", "B1TCMUS": "renewable_use"}


def parse_mer(data: bytes) -> dict:
    """{key: {YYYY-MM: million gallons}} of the MER_SERIES of one Monthly Energy Review CSV (month 13 = annual total,
    skipped; "Not Available" is blank)."""
    reader = csv.reader(io.StringIO(data.decode("utf-8-sig", "replace")))
    header = [h.strip() for h in next(reader, [])]
    if header[:3] != ["MSN", "YYYYMM", "Value"]:
        raise SourceError(EIA, "formato do CSV do MER mudou / MER CSV format changed")
    out: dict[str, dict[str, float]] = {}
    for row in reader:
        if len(row) < 3 or row[0] not in MER_SERIES:
            continue
        ym, x = row[1].strip(), _f(row[2])
        if x is not None and len(ym) == 6 and ym.isdigit() and 1 <= int(ym[4:]) <= 12:
            out.setdefault(MER_SERIES[row[0]], {})[f"{ym[:4]}-{ym[4:]}"] = x
    return out


def mer_biofuels() -> tuple[dict, str, bool]:
    if fixture_mode():
        start = date(date.today().year - 5, 1, 15)
        return _fx({key: {d[:7]: v for d, v in _walk("mer:" + key, start, 30, level, 0.03).items()}
                    for key, level in (("biodiesel", 140), ("biodiesel_use", 135), ("renewable", 280), ("renewable_use", 290))})

    def fetch():
        out: dict = {}
        for table in ("T10.04A", "T10.04B"):
            path, _ = cached_file(MER_URL.format(table=table), EIA, f"mer_{table}.csv", 24 * H)
            out.update(parse_mer(path.read_bytes()))
        if not out:
            raise SourceError(EIA, "CSV do MER sem as séries esperadas / MER CSV without the expected series")
        return out
    return cached("nrg:eia:mer_biofuels", 24 * H, fetch)


# ------------------------------------------------------------------ NRC reactor status

def parse_nrc(text: str) -> dict:
    """{date, units: [{unit, power, since}], days: {day: [units, offline, mean power %]}}; `since` = first day of the
    current run of days below 100 %."""
    by_day: dict[str, dict[str, float]] = {}
    for line in text.splitlines()[1:]:
        parts = line.split("|")
        if len(parts) < 3:
            continue
        m = re.match(r"\s*(\d{1,2})/(\d{1,2})/(\d{4})", parts[0])
        power = _f(parts[2])
        if not m or power is None:
            continue
        day = f"{m.group(3)}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
        by_day.setdefault(day, {})[parts[1].strip()] = power
    if not by_day:
        raise SourceError("NRC", "arquivo de status vazio / empty reactor status file")
    days = sorted(by_day)
    last = days[-1]
    units = []
    for unit, power in by_day[last].items():
        since = None
        if power < 100:
            for d in reversed(days):
                p = by_day[d].get(unit)
                if p is None or p >= 100:
                    break
                since = d
        units.append({"unit": unit, "power": power, "since": since})
    return {"date": last, "units": sorted(units, key=lambda u: (u["power"], u["unit"])),
            "days": {d: [len(u), sum(1 for p in u.values() if p == 0), round(sum(u.values()) / len(u), 2)] for d, u in sorted(by_day.items())}}


def nrc_status() -> tuple[dict, str, bool]:
    if fixture_mode():
        days = _walk("nrc", date.today() - timedelta(days=120), 1, 92, 0.01)
        return _fx({"date": max(days), "units": [{"unit": "Exemplo 1", "power": 0.0, "since": sorted(days)[-9]},
                                                  {"unit": "Exemplo 2", "power": 100.0, "since": None}],
                    "days": {d: [94, 3, min(100.0, v)] for d, v in days.items()}})
    return cached("nrg:nrc", 6 * H, lambda: parse_nrc(get_bytes(NRC_URL, "NRC", timeout=60).decode("utf-8", "replace")))


# ------------------------------------------------------------------ NHC and EONET

def parse_nhc(d) -> list[dict]:
    try:
        rows = d["activeStorms"]
    except (KeyError, TypeError):
        raise SourceError("NHC", "resposta ilegível / unreadable answer") from None
    out = []
    for r in rows:
        lat, lon = _f(r.get("latitudeNumeric")), _f(r.get("longitudeNumeric"))
        if lat is None or lon is None:
            continue
        out.append({"id": r.get("id"), "name": r.get("name"), "class": r.get("classification"), "kt": _f(r.get("intensity")),
                    "hpa": _f(r.get("pressure")), "lat": lat, "lon": lon, "moving_deg": _f(r.get("movementDir")),
                    "moving_kt": _f(r.get("movementSpeed")), "updated": r.get("lastUpdate"),
                    "url": ((r.get("publicAdvisory") or {}).get("url"))})
    return out


def nhc() -> tuple[list, str, bool]:
    if fixture_mode():
        return _fx([{"id": "al992026", "name": "Exemplo", "class": "HU", "kt": 90.0, "hpa": 968.0, "lat": 26.5, "lon": -91.0,
                     "moving_deg": 320.0, "moving_kt": 9.0, "updated": now_iso(), "url": None}])
    return cached("nrg:nhc", 30 * 60, lambda: parse_nhc(get_json(NHC_URL, "NHC")))


def parse_eonet(d) -> list[dict]:
    try:
        events = d["events"]
    except (KeyError, TypeError):
        raise SourceError("EONET", "resposta ilegível / unreadable answer") from None
    out = []
    for e in events:
        geo = e.get("geometry") or []
        if not geo:
            continue
        g = geo[-1]
        c = g.get("coordinates")
        if g.get("type") != "Point" or not c or len(c) < 2:
            continue
        out.append({"id": e.get("id"), "title": e.get("title"), "kind": ((e.get("categories") or [{}])[0]).get("id"),
                    "lat": float(c[1]), "lon": float(c[0]), "date": str(g.get("date") or "")[:10],
                    "magnitude": g.get("magnitudeValue"), "unit": g.get("magnitudeUnit"),
                    "url": ((e.get("sources") or [{}])[0]).get("url")})
    return out


def eonet() -> tuple[list, str, bool]:
    if fixture_mode():
        return _fx([{"id": "EONET_FIX", "title": "Exemplo: incêndio", "kind": "wildfires", "lat": 29.9, "lon": -93.9,
                     "date": (date.today() - timedelta(days=2)).isoformat(), "magnitude": 500.0, "unit": "acres", "url": None}])
    return cached("nrg:eonet", 3 * H, lambda: parse_eonet(get_json(EONET_URL, "EONET", timeout=60)))


# ------------------------------------------------------------------ ONS thermal costs and load interruptions

def _rows(data: bytes, need: tuple[str, ...], source: str):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    reader = csv.reader(io.StringIO(text), delimiter=";")
    header = [fold(h) for h in next(reader, [])]
    want = [fold(c) for c in need]
    if any(c not in header for c in want):
        raise SourceError(source, "formato do arquivo mudou: faltam colunas / file format changed: missing columns")
    idx = [header.index(c) for c in want]
    for row in reader:
        if len(row) > max(idx):
            yield [row[i].strip() for i in idx]


def parse_cvu(data: bytes) -> dict:
    """{week: {start, end, plants: {code: [name, subsystem, CVU R$/MWh]}}} of the last week of the file (its highest
    revision wins)."""
    weeks: dict[str, dict] = {}
    for start, end, rev, code, sub, name, cvu in _rows(data, ("dat_iniciosemana", "dat_fimsemana", "num_revisao",
                                                              "cod_usinaplanejamento", "id_subsistema", "nom_usina", "val_cvu"), "ONS"):
        x = _f(cvu)
        if x is None:
            continue
        w = weeks.setdefault(start[:10], {"start": start[:10], "end": end[:10], "plants": {}, "rev": {}})
        r = int(_f(rev) or 0)
        if r >= w["rev"].get(code, -1):
            w["rev"][code] = r
            w["plants"][code] = [name, sub, x]
    if not weeks:
        raise SourceError("ONS", "arquivo de CVU vazio / empty CVU file")
    last = weeks[max(weeks)]
    return {"start": last["start"], "end": last["end"], "plants": last["plants"]}


def cvu() -> tuple[dict, str, bool]:
    if fixture_mode():
        return _fx({"start": (date.today() - timedelta(days=4)).isoformat(), "end": (date.today() + timedelta(days=2)).isoformat(),
                    "plants": {"47": ["TERMORIO", "SE", 260.0], "96": ["TERMOPE", "NE", 190.0], "212": ["MARANHAO3", "N", 120.0],
                               "1": ["ANGRA 1", "SE", 31.0]}})

    def fetch():
        year = date.today().year
        try:
            path, _ = cached_file(CVU_URL.format(year=year), "ONS", f"cvu_{year}.csv", 12 * H)
        except SourceError:
            if date.today().month != 1:
                raise
            path, _ = cached_file(CVU_URL.format(year=year - 1), "ONS", f"cvu_{year - 1}.csv", 12 * H)
        return parse_cvu(path.read_bytes())
    return cached("nrg:ons:cvu", 12 * H, fetch)


def parse_interruptions(data: bytes, since: str) -> dict:
    """{events: [{id, at, subsystems, states, mw, mwh, minutes}], months: {YYYY-MM: [events, MWh]}} since `since`; one
    event = one disturbance code (its rows are one per agent and state)."""
    events: dict[str, dict] = {}
    for code, at, sub, uf, mw, minutes, mwh in _rows(data, ("cod_perturbacao", "din_interrupcaocarga", "id_subsistema", "id_estado",
                                                            "val_cargainterrompida_mw", "val_tempomedio_minutos",
                                                            "val_energianaosuprida_mwh"), "ONS"):
        if at[:10] < since:
            continue
        e = events.setdefault(code, {"id": code, "at": at[:16], "subsystems": [], "states": [], "mw": 0.0, "mwh": 0.0, "minutes": 0.0})
        e["at"] = min(e["at"], at[:16])
        if sub and sub not in e["subsystems"]:
            e["subsystems"].append(sub)
        if uf and uf not in e["states"]:
            e["states"].append(uf)
        e["mw"] += _f(mw) or 0.0
        e["mwh"] += _f(mwh) or 0.0
        e["minutes"] = max(e["minutes"], _f(minutes) or 0.0)
    months: dict[str, list] = {}
    for e in events.values():
        for k in ("mw", "mwh", "minutes"):
            e[k] = round(e[k], 1)
        m = months.setdefault(e["at"][:7], [0, 0.0])
        m[0] += 1
        m[1] = round(m[1] + e["mwh"], 1)
    return {"events": sorted(events.values(), key=lambda e: e["at"], reverse=True), "months": dict(sorted(months.items()))}


def interruptions() -> tuple[dict, str, bool]:
    since = (date.today() - timedelta(days=400)).isoformat()
    if fixture_mode():
        d = (date.today() - timedelta(days=40)).isoformat()
        return _fx({"events": [{"id": "EX/2026", "at": f"{d} 14:00", "subsystems": ["SE"], "states": ["SP"], "mw": 820.0,
                                "mwh": 410.0, "minutes": 30.0}], "months": {d[:7]: [1, 410.0]}})
    return cached("nrg:ons:interrupt", 24 * H,
                  lambda: parse_interruptions(get_bytes(INTERRUPT_URL, "ONS", timeout=90), since))


# ------------------------------------------------------------------ ANP refining and biofuels

def anp_link(page: str, stem: str) -> str:
    """The newest CSV of that name on an ANP open-data page (the year in the file name moves)."""
    html = get_bytes(page, ANP, timeout=60).decode("utf-8", "replace")
    found = sorted(set(re.findall(r'href="(https://www\.gov\.br/anp/[^"]*' + re.escape(stem) + r'[^"]*\.csv)"', html)))
    if not found:
        raise SourceError(ANP, f"arquivo {stem} não encontrado na página / file {stem} not found on the page")
    return found[-1]


def parse_refining(data: bytes, since: int) -> dict:
    """{refineries: {name: {uf, obs: {YYYY-MM: m3}}}, feed: {feedstock: {YYYY-MM: m3}}} of the crude processed."""
    out: dict[str, dict] = {}
    feed: dict[str, dict] = {}
    for year, month, uf, name, kind, qty in _rows(data, ("ANO", "MÊS", "UNIDADE DA FEDERAÇÃO", "REFINARIA", "MATÉRIA PRIMA", "PROCESSADO"), ANP):
        m = MONTHS_PT.get(fold(month)[:3])
        x = _f(qty)
        if not m or x is None or not year.isdigit() or int(year) < since:
            continue
        p = f"{year}-{m:02d}"
        r = out.setdefault(name, {"uf": uf, "obs": {}})
        r["obs"][p] = r["obs"].get(p, 0.0) + x
        k = feed.setdefault(kind, {})
        k[p] = k.get(p, 0.0) + x
    if not out:
        raise SourceError(ANP, "arquivo de processamento vazio / empty processing file")
    return {"refineries": out, "feed": feed}


def anp_refining() -> tuple[dict, str, bool]:
    since = date.today().year - 5
    if fixture_mode():
        series = {p[:7]: round(v) for p, v in _walk("anprefining", date(since, 1, 15), 30, 1.8e6, 0.03).items()}
        return _fx({"refineries": {"REPLAN": {"uf": "SÃO PAULO", "obs": series}, "REDUC": {"uf": "RIO DE JANEIRO", "obs": {k: v * 0.5 for k, v in series.items()}}},
                    "feed": {"PETRÓLEO NACIONAL": {k: v * 1.4 for k, v in series.items()}}})

    def fetch():
        url = anp_link(ANP_PPPD, "processamento-petroleo-m3-")
        path, _ = cached_file(url, ANP, "anp_processamento.csv", 24 * H)
        return parse_refining(path.read_bytes(), since)
    return cached("nrg:anp:refining", 24 * H, fetch)


def parse_ethanol(data: bytes, since: int) -> dict:
    """{YYYY-MM: {ANIDRO|HIDRATADO|REGION:…: m3}}."""
    out: dict[str, dict[str, float]] = {}
    for year, month, region, kind, qty in _rows(data, ("ANO", "MÊS", "GRANDE REGIÃO", "PRODUTO", "PRODUÇÃO"), ANP):
        m = MONTHS_PT.get(fold(month)[:3])
        x = _f(qty)
        if not m or x is None or not year.isdigit() or int(year) < since:
            continue
        cell = out.setdefault(f"{year}-{m:02d}", {})
        for k in (fold(kind), "R:" + fold(region).replace("REGIAO ", "")):
            cell[k] = cell.get(k, 0.0) + x
    if not out:
        raise SourceError(ANP, "arquivo de etanol vazio / empty ethanol file")
    return dict(sorted(out.items()))


def parse_biodiesel_br(data: bytes) -> dict:
    """{YYYY-MM: m3 of biodiesel}."""
    out: dict[str, float] = {}
    for year, month, qty in _rows(data, ("ANO", "MÊS", "PRODUÇÃO"), ANP):
        m = MONTHS_PT.get(fold(month)[:3])  # "JAN" in the old file, "Janeiro" in the new one
        x = _f(qty)
        if m and x is not None and year.isdigit():
            p = f"{year}-{m:02d}"
            out[p] = out.get(p, 0.0) + x
    if not out:
        raise SourceError(ANP, "arquivo de biodiesel vazio / empty biodiesel file")
    return dict(sorted(out.items()))


def anp_biofuels() -> tuple[dict, str, bool]:
    since = date.today().year - 5
    if fixture_mode():
        eth = {p[:7]: {"ANIDRO": v, "HIDRATADO": v * 1.6, "R:SUDESTE": v * 2} for p, v in _walk("anpeth", date(since, 1, 15), 30, 1e6, 0.1).items()}
        return _fx({"ethanol": eth, "biodiesel": {p[:7]: v for p, v in _walk("anpbio", date(since, 1, 15), 30, 7.5e5, 0.03).items()}})

    def fetch():
        eth_path, _ = cached_file(anp_link(ANP_BIO, "producao-etanol-anidro-hidratado-m3-"), ANP, "anp_etanol.csv", 24 * H)
        bio: dict[str, float] = {}
        html = get_bytes(ANP_BIO, ANP, timeout=60).decode("utf-8", "replace")
        urls = sorted(set(re.findall(r'href="(https://www\.gov\.br/anp/[^"]*producao-biodiesel-m3-[^"]*\.csv)"', html)))
        for i, url in enumerate(urls):
            path, _ = cached_file(url, ANP, f"anp_biodiesel_{i}.csv", 24 * H)
            bio.update(parse_biodiesel_br(path.read_bytes()))
        return {"ethanol": parse_ethanol(eth_path.read_bytes(), since),
                "biodiesel": {k: v for k, v in sorted(bio.items()) if k >= f"{since}-01"}}
    return cached("nrg:anp:biofuels", 24 * H, fetch)


# ------------------------------------------------------------------ UNFCCC CDM

def _sheet_rows(wb: dict, name: str) -> tuple[dict[str, int], list[dict]]:
    rows = wb.get(name) or {}
    order = sorted(rows)
    if not order:
        raise SourceError(CDM, f"planilha {name} não encontrada / sheet {name} not found")
    head = {str(v).strip(): c for c, v in rows[order[0]].items()}
    return head, [rows[r] for r in order[1:]]


def _col(head: dict[str, int], start: str) -> int:
    for label, c in head.items():
        if label.lower().startswith(start.lower()):
            return c
    raise SourceError(CDM, f"coluna {start} não encontrada / column {start} not found")


def reduce_cdm(wb: dict) -> dict:
    """Aggregates of the CDM database: counts and ex-ante reductions of registered activities by host, project type and
    registration year, issued CERs by host and year, and the registered Brazilian activities."""
    head, rows = _sheet_rows(wb, "CDM activities")
    c_ref, c_title, c_kind = _col(head, "CDM project reference"), _col(head, "Registration project title"), _col(head, "Project type")
    c_status, c_simple, c_host = _col(head, "Website project status"), _col(head, "Simplified project status"), _col(head, "List of host")
    c_red, c_date = _col(head, "Amount Of Reductions"), _col(head, "Date of EB decision")
    hosts: dict[str, list] = {}
    kinds: dict[str, list] = {}
    years: dict[str, int] = {}
    status: dict[str, int] = {}
    brazil: list = []
    n = 0
    for r in rows:
        st = str(r.get(c_simple) or "").strip()
        if st:
            status[st] = status.get(st, 0) + 1
        if str(r.get(c_status) or "").strip() != "Registered":
            continue
        n += 1
        red = r.get(c_red) if isinstance(r.get(c_red), float) else 0.0
        host = str(r.get(c_host) or "").strip().split(",")[0] or "?"
        kind = str(r.get(c_kind) or "").strip() or "?"
        for table, key in ((hosts, host), (kinds, kind)):
            cell = table.setdefault(key, [0, 0.0])
            cell[0] += 1
            cell[1] += red
        y = _serial(r.get(c_date))
        if y:
            years[y[:4]] = years.get(y[:4], 0) + 1
        if "BR" in str(r.get(c_host) or "").split(","):
            brazil.append({"ref": int(r[c_ref]) if isinstance(r.get(c_ref), float) else None, "title": str(r.get(c_title) or "").strip(),
                           "type": kind, "status": st, "reductions": red or None, "registered": y})
    ih, issued = _sheet_rows(wb, "Issuances")
    i_host, i_date, i_units = _col(ih, "HostParty"), _col(ih, "Issuance date"), _col(ih, "Units - Total")
    by_host: dict[str, float] = {}
    by_year: dict[str, float] = {}
    for r in issued:
        units = r.get(i_units)
        if not isinstance(units, float):
            continue
        host = str(r.get(i_host) or "").strip().split(",")[0] or "?"
        by_host[host] = by_host.get(host, 0.0) + units
        y = _serial(r.get(i_date))
        if y:
            by_year[y[:4]] = by_year.get(y[:4], 0.0) + units
    if not n:
        raise SourceError(CDM, "nenhum projeto registrado / no registered project")
    return {"registered": n, "hosts": hosts, "types": kinds, "years": dict(sorted(years.items())), "status": status,
            "issued_by_host": by_host, "issued_by_year": dict(sorted(by_year.items())),
            "brazil": sorted(brazil, key=lambda x: -(x["reductions"] or 0))}


def cdm() -> tuple[dict, str, bool]:
    if fixture_mode():
        return _fx({"registered": 3, "hosts": {"CN": [2, 500000.0], "BR": [1, 100000.0]}, "types": {"Wind": [2, 300000.0], "Hydro": [1, 300000.0]},
                    "years": {"2008": 2, "2012": 1}, "status": {"Registered": 3}, "issued_by_host": {"CN": 1e6},
                    "issued_by_year": {"2020": 1e6},
                    "brazil": [{"ref": 8, "title": "Exemplo aterro", "type": "Landfill gas", "status": "Registered", "reductions": 100000.0, "registered": "2004-11-18"}]})

    def fetch():
        path, _ = cached_file(CDM_URL, CDM, "cdm_database.xlsx", 14 * 24 * H)
        try:
            wb = eia_outlook.workbook(path.read_bytes(), {"CDM activities", "Issuances"})
        except (zipfile.BadZipFile, KeyError, SourceError) as e:
            raise SourceError(CDM, f"planilha ilegível ({type(e).__name__}) / unreadable workbook ({type(e).__name__})") from None
        return reduce_cdm(wb)
    return cached("nrg:cdm", 7 * 24 * H, fetch)


# ------------------------------------------------------------------ existing connectors, with a fixtures mode

def yahoo_bars(symbols: tuple[str, ...], rng: str = "2y") -> tuple[dict, str, bool]:
    """{symbol: {YYYY-MM-DD: close}} of Yahoo front-month futures and FX."""
    if fixture_mode():
        level = {"TTF=F": 30.0, "JKM=F": 11.0, "NG=F": 3.1, "EURUSD=X": 1.1, "GBPUSD=X": 1.3, "BRL=X": 5.4, "GC=F": 4000.0, "HG=F": 5.0}
        start = date.today() - timedelta(days=500)
        return _fx({s: _walk("yf:" + s, start, 1, level.get(s, 80.0), 0.015) for s in symbols})

    def fetch():
        got = yahoofut.spark(symbols, rng, "1d")
        out = {s: dict(got[s]["bars"]) for s in symbols if s in got and got[s]["bars"]}
        if not out:
            raise SourceError("Yahoo Finance", "sem cotações de futuros / no futures quotes")
        return out
    return cached(f"nrg:yf:{rng}:{','.join(symbols)}", H, fetch)


def pink_monthly() -> tuple[dict, str, bool]:
    """World Bank Pink Sheet: {commodity: {unit, obs: {YYYY-MM: price}}}."""
    if fixture_mode():
        names = {"Coal, Australian": ("$/mt", 110), "Coal, South African": ("$/mt", 95), "Crude oil, average": ("$/bbl", 80),
                 "Natural gas, US": ("$/mmbtu", 3), "Natural gas, Europe": ("$/mmbtu", 11),
                 "Liquefied natural gas, Japan": ("$/mmbtu", 12), "Crude oil, Dubai": ("$/bbl", 79)}
        return _fx({n: {"unit": u, "obs": {d[:7]: v for d, v in _walk("pink:" + n, date(2018, 1, 15), 30, lv, 0.04).items()}}
                    for n, (u, lv) in names.items()})
    return wbpink.monthly()


def anp_pumps() -> dict:
    return anp.weekly(0)


def ccee_month(ym: str) -> tuple[dict, str | None, bool]:
    """{day: {SE|S|NE|N: [24 hourly PLD]}} of one month YYYYMM."""
    if fixture_mode():
        y, m = int(ym[:4]), int(ym[4:6])
        rng = random.Random("pld:" + ym)
        d, out = date(y, m, 1), {}
        while d.month == m and d <= date.today():
            out[d.isoformat()] = {s: [round(max(58.0, rng.gauss(220 + i * 8, 40)), 2) for i in range(24)] for s in ("SE", "S", "NE", "N")}
            d += timedelta(days=1)
        return (out, now_iso(), False) if out else ({}, None, False)
    return ccee.month(ym)


_SUBS = ("SE", "S", "NE", "N")


def ons_balance(n: int = 1) -> tuple[dict, dict]:
    """({sub: {day: [hydro, thermal, wind, solar, load]}} in MW average, meta)."""
    if fixture_mode():
        start = date.today() - timedelta(days=400)
        base = [_walk("onsbal", start, 1, 1000, 0.03)]
        return ({s: {d: [v * 30, v * 6, v * 8, v * 5, v * 49] for d, v in base[0].items()} for s in _SUBS},
                {"source": fixtures.SOURCE, "url": None, "fetched_at": None, "stale": False})
    return ons_power.balance(n)


def ons_table(kind: str, n: int = 1) -> tuple[dict, dict]:
    """({day: {sub: value}}, meta) of reservoirs ("ear", % of capacity) or marginal cost ("cmo", R$/MWh)."""
    if fixture_mode():
        start = date.today() - timedelta(days=400)
        w = _walk("ons:" + kind, start, 1, 55 if kind == "ear" else 210, 0.01 if kind == "ear" else 0.05)
        return ({d: {s: min(v, 100.0) if kind == "ear" else v for s in _SUBS} for d, v in w.items()},
                {"source": fixtures.SOURCE, "url": None, "fetched_at": None, "stale": False})
    return ons_power.merged(kind, n)


def eua_auctions(year: int) -> tuple[list, str, bool]:
    """EEX EU allowance primary auctions of one year: [{date, name, status, price EUR/tCO2, volume, …}]."""
    if fixture_mode():
        w = _walk(f"eua:{year}", date(year, 1, 7), 3, 70, 0.02, min(date(year, 12, 31), date.today() - timedelta(days=2)))
        return _fx([{"date": d, "name": "EU ETS", "status": "successful", "price": v, "volume": 3000000, "bids": 5500000, "bidders": 20}
                    for d, v in w.items()])
    return eexeua.auctions(year)


def owid_chart(slug: str) -> dict:
    """owid.chart with a fixtures mode: {columns, rows: {code: {year: [values]}}, meta}."""
    if fixture_mode():
        codes = ("OWID_WRL", "BRA", "USA", "CHN", "IND", "OWID_EU27", "DEU", "RUS", "JPN")
        if slug == "levelized-cost-of-energy":
            cols = ["Solar photovoltaic", "Onshore wind", "Offshore wind", "Hydropower"]
            rows = {"OWID_WRL": {y: [0.46 - (y - 2010) * 0.028, 0.11 - (y - 2010) * 0.005, 0.2 - (y - 2010) * 0.008, 0.05]
                                 for y in range(2010, 2025)}}
        else:
            cols = [slug]
            scale = 1e9 if slug == "annual-co2-emissions-per-country" else 4.0
            rows = {c: {y: [scale * (i + 1) / 3 * (1 + (y - 2000) / 100)] for y in range(2000, 2025)} for i, c in enumerate(codes)}
        return {"columns": cols, "rows": rows, "slug": slug, "meta": {"source": fixtures.SOURCE, "url": None, "fetched_at": now_iso(), "stale": False}}
    return owid.chart(slug)


_MONTH_EN = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
STEO_CODES = ("copr_world", "copr_opecplus", "copr_opec", "copr_ag", "copr_cf", "copr_ek", "copr_gb", "copr_ir", "copr_iz",
              "copr_ku", "copr_ly", "copr_ni", "copr_sa", "copr_ve", "copr_aj", "copr_ba", "copr_bx", "copr_kz", "copr_my",
              "copr_mx", "copr_mu", "copr_rs", "copr_od", "copr_su", "coprpus", "copc_opec", "cops_opec", "padi_opec")


def parse_steo_oil(data: bytes) -> dict:
    """{issue, forecast_from, series: {code (lower case): {YYYY-MM: mb/d}}} of STEO table 3d (crude oil production)."""
    wb = eia_outlook.workbook(data, {"Dates", "3dtab"})
    issue = last = None
    for r in wb.get("Dates", {}).values():
        label = str(r.get(0) or "")
        if label.startswith("Forecast Month"):
            issue = str(r.get(3) or "") or None
        if label.startswith("Last Historical Month") and isinstance(r.get(3), float):
            last = int(r[3])
    rows = wb.get("3dtab") or {}
    years, months = rows.get(3, {}), rows.get(4, {})
    cols, y = {}, None
    for c in range(2, max(months, default=1) + 1):
        if isinstance(years.get(c), float):
            y = int(years[c])
        m = str(months.get(c) or "").strip().lower()[:3]
        if y and m in _MONTH_EN:
            cols[c] = f"{y}-{_MONTH_EN.index(m) + 1:02d}"
    series = {}
    for r in rows.values():
        code = str(r.get(0) or "").strip().lower()
        if code in STEO_CODES and cols:
            series[code] = {k: r[c] for c, k in cols.items() if isinstance(r.get(c), float)}
    if "copr_world" not in series:
        raise SourceError(EIA, "formato da tabela 3d do STEO mudou / STEO table 3d format changed")
    nxt = None
    if last:
        yy, mm = divmod(last, 100)
        nxt = f"{yy + mm // 12}-{mm % 12 + 1:02d}"
    return {"issue": issue, "forecast_from": nxt, "series": series}


def steo_oil() -> tuple[dict, str, bool]:
    if fixture_mode():
        start = date(date.today().year - 3, 1, 15)
        end = date(date.today().year + 1, 12, 15)
        level = {"copr_world": 83.0, "copr_opec": 27.0, "copr_opecplus": 42.0, "copr_sa": 9.6, "cops_opec": 3.0, "copc_opec": 31.0}
        return _fx({"issue": "Fixture", "forecast_from": date.today().isoformat()[:7],
                    "series": {c: {d[:7]: v for d, v in _walk("steo:" + c, start, 30, level.get(c, 2.5), 0.01, end).items()} for c in STEO_CODES}})

    def fetch():
        path, _ = cached_file(eia_outlook.STEO_URL, EIA, "steo_m.xlsx", 24 * H)
        return parse_steo_oil(path.read_bytes())
    return cached("nrg:steo:oil", 24 * H, fetch)


def jodi_crude(year: int) -> tuple[dict, str, bool]:
    """{"AREA|CRUDEOIL|INDPROD": {YYYY-MM: kb/d}} of JODI's oil file of one year."""
    if fixture_mode():
        level = {"SA": 9900.0, "IQ": 4200.0, "KW": 2500.0, "DZ": 950.0, "KZ": 1800.0, "RU": 9500.0, "OM": 800.0}
        return _fx({f"{a}|CRUDEOIL|INDPROD": {f"{year}-{m:02d}": v for m in range(1, 9)} for a, v in level.items() if a not in ("IQ", "RU", "OM")})
    return jodi.oil_year(year)


def dayahead(zone: str, days: int = 120) -> tuple[dict, str, bool]:
    """{day: average day-ahead price in EUR/MWh} of a European bidding zone (Fraunhofer ISE energy-charts)."""
    end = date.today()
    start = end - timedelta(days=days)
    if fixture_mode():
        return _fx(_walk("da:" + zone, start, 1, 95, 0.1, end - timedelta(days=1)))
    return energycharts.price(zone, start.isoformat(), end.isoformat())


def test() -> str:
    d, _, _ = eia_xls("ng", "NG_PRI_FUT_S1_D", "2024")
    s = d["RNGWHHD"]["obs"]
    last = max(s)
    return f"Henry Hub US$ {s[last]} /MMBtu em {last}"
