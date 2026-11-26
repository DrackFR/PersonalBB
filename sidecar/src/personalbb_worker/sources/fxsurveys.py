"""Published exchange-rate forecasts, keyless (every one checked live on 2026-11-25). Each parser keeps the publication's own
period and averaging; nothing is interpolated here.

ECB Survey of Professional Forecasters, individual answers: SPF_individual_forecasts.zip (1.6 MB, one CSV per round since
  1999Q1). Block ASSUMPTIONS, column USD = dollars per euro assumed by the anonymous forecaster FCT_SOURCE for a calendar
  quarter or year (average).
ECB / Eurosystem staff projections, data set MPD: series MPD.{Q,A}.US.EXR.N.<exercise>.0000 = dollars per euro behind each
  exercise (W = March, G = June, S = September, A = December; quarterly or annual average). A technical assumption (the
  rate of the weeks before the cut-off, held constant), not a view.
BCRA, Relevamiento de Expectativas de Mercado: history workbook, sheet "Base de Datos Completa", variable "Tipo de cambio
  nominal" (pesos per dollar, average of the month; the year = its December).
OECD Economic Outlook, EXCHUD (currency units per dollar, average): constant at a recent level — a technical assumption.
IMF World Economic Outlook: implied average rate = NGDP / NGDPD (constant real effective rates), and PPPEX (currency
  units per international dollar).
IMF International Liquidity (IL): official reserves without gold, monthly, dollars.
"""

import csv
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, timedelta

from ..net import SourceError, get_bytes

ECB, BCRA, OECD, IMF = "ECB", "BCRA", "OECD", "IMF"
SPF_URL = "https://www.ecb.europa.eu/stats/prices/indic/forecast/shared/files/SPF_individual_forecasts.zip"
SPF_PAGE = "https://www.ecb.europa.eu/stats/ecb_surveys/survey_of_professional_forecasters/html/index.en.html"
MPD_URL = "https://data-api.ecb.europa.eu/service/data/MPD/Q+A.US.EXR.N..0000?format=csvdata"
MPD_PAGE = "https://data.ecb.europa.eu/data/datasets/MPD"
REM_URL = "https://www.bcra.gob.ar/archivos/Pdfs/PublicacionesEstadisticas/informes/relevamiento-expectativas-mercado-historico.xlsx"
REM_PAGE = "https://www.bcra.gob.ar/relevamiento-expectativas-mercado-rem/"
EO_URL = "https://sdmx.oecd.org/public/rest/data/OECD.ECO.MAD,DSD_EO@DF_EO,/{areas}.EXCHUD.Q+A?startPeriod={y}&format=csvfile"
EO_PAGE = "https://www.oecd.org/en/publications/oecd-economic-outlook_16097408.html"
WEO_URL = "https://api.imf.org/external/sdmx/2.1/data/IMF.RES,WEO/{areas}.NGDP+NGDPD+PPPEX.A?startPeriod={y0}&endPeriod={y1}"
WEO_PAGE = "https://www.imf.org/en/Publications/WEO"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


# ------------------------------------------------------------------ ECB SPF

def spf_date(round_: str) -> str:
    """A round's publication, to the month: the survey runs in the first month of the quarter."""
    return f"{round_[:4]}-{(int(round_[5]) - 1) * 3 + 1:02d}-25"


def parse_spf_round(text: str) -> dict[str, dict[str, float]]:
    """{forecaster id: {"2026Q3": usd per eur, "2027": …}} of one round's CSV."""
    out: dict[str, dict[str, float]] = {}
    rows = csv.reader(io.StringIO(text))
    col = None
    inside = False
    for r in rows:
        first = r[0].strip() if r else ""
        if first.upper().startswith("ASSUMPTIONS"):
            inside, col = True, None
            continue
        if not inside:
            continue
        if first == "TARGET_PERIOD":
            col = {h.strip(): i for i, h in enumerate(r)}
            continue
        if col is None or not re.fullmatch(r"\d{4}(Q[1-4])?", first):
            continue
        i = col.get("USD")
        try:
            v = float(r[i]) if i is not None and i < len(r) and r[i].strip() else None
        except ValueError:
            v = None
        if v and 0.5 < v < 2.5:
            out.setdefault(r[col["FCT_SOURCE"]].strip(), {})[first] = v
    return out


def spf() -> dict[str, dict[str, dict[str, float]]]:
    """{round: {forecaster: {period: value}}} of every round."""
    blob = get_bytes(SPF_URL, ECB, timeout=90)
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile as e:
        raise SourceError(ECB, "arquivo da SPF ilegível / SPF file unreadable") from e
    out = {}
    for n in z.namelist():
        m = re.search(r"(\d{4}Q[1-4])\.csv$", n)
        if m:
            r = parse_spf_round(z.read(n).decode("utf-8", "replace"))
            if r:
                out[m.group(1)] = r
    if not out:
        raise SourceError(ECB, "formato da SPF mudou (sem a coluna USD) / SPF format changed (no USD column)")
    return out


# ------------------------------------------------------------------ ECB staff projections

# The letter is the season of the exercise: winter = March, spring = June, summer = September, autumn = December (checked on
# the observation flags: S26 has actuals up to 2026Q2, so its cut-off is August).
EXERCISE = {"W": "03-10", "G": "06-08", "S": "09-10", "A": "12-12"}


def mpd_date(code: str) -> str | None:
    """'S26' -> '2026-09-10' (the exercise's usual month; the day is approximate)."""
    m = re.fullmatch(r"([GSAW])(\d{2})", code or "")
    return f"20{m.group(2)}-{EXERCISE[m.group(1)]}" if m else None


def parse_mpd(text: str) -> dict[str, dict[str, float]]:
    """{exercise: {"2026Q4": usd per eur, "2027": …}}."""
    out: dict[str, dict[str, float]] = {}
    for r in csv.DictReader(io.StringIO(text)):
        code, p = r.get("PD_SEAS_EX"), (r.get("TIME_PERIOD") or "").replace("-Q", "Q")
        try:
            v = float(r.get("OBS_VALUE") or "")
        except ValueError:
            continue
        if code and mpd_date(code) and re.fullmatch(r"\d{4}(Q[1-4])?", p):
            out.setdefault(code, {})[p] = v
    return out


def mpd() -> dict[str, dict[str, float]]:
    return parse_mpd(get_bytes(MPD_URL, ECB, timeout=60).decode("utf-8", "replace"))


# ------------------------------------------------------------------ BCRA REM

_M = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _sheet_rows(z: zipfile.ZipFile, path: str, shared: list[str]):
    for _, e in ET.iterparse(z.open(path)):
        if e.tag != _M + "row":
            continue
        row = {}
        for c in e.findall(_M + "c"):
            v = c.find(_M + "v")
            if v is not None and v.text is not None:
                row[re.match(r"[A-Z]+", c.get("r")).group()] = shared[int(v.text)] if c.get("t") == "s" else v.text
        yield row
        e.clear()


def excel_day(x: str) -> str | None:
    try:
        return (date(1899, 12, 30) + timedelta(days=int(float(x)))).isoformat()
    except (TypeError, ValueError, OverflowError):
        return None


def parse_rem(blob: bytes) -> dict[str, dict[str, dict]]:
    """{publication date: {"2026-12" (month) | "2027" (year): {"median", "mean", "hi", "lo", "n"}}} — pesos per dollar."""
    z = zipfile.ZipFile(io.BytesIO(blob))
    shared = ["".join(t.text or "" for t in si.iter(_M + "t")) for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(_M + "si")]
    names = re.findall(r'<sheet [^>]*name="([^"]+)"', z.read("xl/workbook.xml").decode("utf-8", "replace"))
    i = next((k for k, n in enumerate(names) if "completa" in n.lower() and "top" not in n.lower()), 1)
    out: dict[str, dict[str, dict]] = {}
    for r in _sheet_rows(z, f"xl/worksheets/sheet{i + 1}.xml", shared):
        if not (r.get("B") or "").lower().startswith("tipo de cambio"):
            continue
        pub, p = excel_day(r.get("A")), r.get("D") or ""
        if re.fullmatch(r"\d{4}", p) and 2000 < int(p) < 2100:
            key = p
        elif re.fullmatch(r"\d{5}", p):
            key = (excel_day(p) or "")[:7]
        else:
            continue  # "next 12 months"
        try:
            v = {"median": float(r["E"]), "mean": float(r["F"]), "hi": float(r["H"]), "lo": float(r["I"]), "n": int(float(r.get("N") or 0))}
        except (KeyError, ValueError):
            continue
        if pub and key:
            out.setdefault(pub, {})[key] = v
    if not out:
        raise SourceError(BCRA, "formato do REM mudou / REM format changed")
    return out


def rem() -> dict[str, dict[str, dict]]:
    try:
        return parse_rem(get_bytes(REM_URL, BCRA, timeout=90, headers=UA))
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as e:
        raise SourceError(BCRA, "planilha do REM ilegível / REM workbook unreadable") from e


# ------------------------------------------------------------------ OECD Economic Outlook, IMF WEO

def parse_eo(text: str) -> dict:
    """{"edition", "areas": {area: {"2026Q4": units per dollar, "2027": …}}}."""
    out: dict = {}
    ed = None
    for r in csv.DictReader(io.StringIO(text)):
        p = (r.get("TIME_PERIOD") or "").replace("-Q", "Q")
        try:
            v = float(r.get("OBS_VALUE") or "")
        except ValueError:
            continue
        m = re.search(r"\(([\d.]+)\)", r.get("DATAFLOW") or "")
        ed = ed or (m and m.group(1))
        if v > 0 and re.fullmatch(r"\d{4}(Q[1-4])?", p):
            out.setdefault(r["REF_AREA"], {})[p] = v
    return {"edition": ed, "areas": out}


def eo(areas: list[str], year: int) -> dict:
    return parse_eo(get_bytes(EO_URL.format(areas="+".join(areas), y=year), OECD, timeout=90).decode("utf-8", "replace"))


def parse_weo(xml: str) -> dict:
    """{"published", "areas": {area: {"NGDP"|"NGDPD"|"PPPEX": {"2026": value}}}}."""
    pub = re.search(r'PUBLICATION_DATE="(\d{4}-\d{2}-\d{2})', xml)
    out: dict = {}
    for s in re.finditer(r"<Series ([^>]*)>(.*?)</Series>", xml, re.S):
        a = dict(re.findall(r'(\w+)="([^"]*)"', s.group(1)))
        obs = {}
        for o in re.finditer(r'<Obs [^>]*TIME_PERIOD="(\d{4})"[^>]*OBS_VALUE="([^"]+)"', s.group(2)):
            try:
                obs[o.group(1)] = float(o.group(2))
            except ValueError:
                continue
        if obs and a.get("COUNTRY") and a.get("INDICATOR"):
            out.setdefault(a["COUNTRY"], {})[a["INDICATOR"]] = obs
    if not out:
        raise SourceError(IMF, "resposta da WEO sem séries / WEO answer without series")
    return {"published": pub.group(1) if pub else None, "areas": out}


def weo(areas: list[str], y0: int, y1: int) -> dict:
    return parse_weo(get_bytes(WEO_URL.format(areas="+".join(areas), y0=y0, y1=y1), IMF, timeout=120).decode("utf-8", "replace"))


# ------------------------------------------------------------------ IMF International Liquidity (monthly reserves)

IL_URL = "https://api.imf.org/external/sdmx/2.1/data/IMF.STA,IL/{area}.RXF11_REVS+RGOLDNV_REVS.USD.M?startPeriod={y}"
IL_PAGE = "https://data.imf.org/en/datasets/IMF.STA:IL"


def parse_il(xml: str) -> dict[str, dict[str, float]]:
    """{"RXF11_REVS" (reserves without gold) | "RGOLDNV_REVS": {"2026-10": dollars}}."""
    out: dict[str, dict[str, float]] = {}
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        raise SourceError(IMF, "resposta da IL ilegível / IL answer unreadable") from e
    for s in root.iter():
        if not s.tag.endswith("Series") or s.get("FREQUENCY") != "M":
            continue
        obs = {}
        for o in s:
            m = re.fullmatch(r"(\d{4})-M?(\d{2})", o.get("TIME_PERIOD") or "")
            try:
                if m:
                    obs[f"{m.group(1)}-{m.group(2)}"] = float(o.get("OBS_VALUE") or "")
            except ValueError:
                continue
        if obs:
            out[s.get("INDICATOR")] = obs
    return out


def reserves(area: str, year: int) -> dict[str, dict[str, float]]:
    return parse_il(get_bytes(IL_URL.format(area=area, y=year), IMF, timeout=40).decode("utf-8", "replace"))
