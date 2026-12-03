"""European Central Bank forecasts through the ECB Data Portal API, keyless (checked live on 2026-12-03).

Survey of Professional Forecasters, aggregate (quarterly rounds in January, April, July, October):
  https://data-api.ecb.europa.eu/service/data/SPF/Q.U2.HICP+CORE+RGDP+UNEM.POINT..Q.AVG
  key SPF.Q.U2.<topic>.<breakdown>.<horizon>.Q.<source>: topic HICP (headline HICP inflation), CORE (HICP excluding energy
  and food), RGDP (real GDP growth), UNEM (unemployment rate); breakdown POINT = the point forecast, bins such as
  TN1_0 / FN1_0TN0_6 / F0_0T0_4 = the probability (%) given to an interval; horizon = a calendar year (annual
  averages), LT (five years ahead) or rolling P9M / P21M. Only FCT_SOURCE=AVG (the mean over forecasters) is published.
  TIME_PERIOD is the survey round for calendar-year horizons.
Eurosystem / ECB staff macroeconomic projections (MPD; March, June, September, December):
  https://data-api.ecb.europa.eu/service/data/MPD/<freq>.U2.<item>.<denom>.<exercise>.0000
  exercise = season letter + year (W March, G June, S September, A December; S26 = September 2026). Items used: YER real
  GDP, PCR / GCR / ITR / XTR / MTR private consumption, government consumption, investment, exports, imports (growth),
  HIC HICP, HEF HICP excluding food and energy, URX unemployment rate, CAN current account (% of GDP), SED budget
  balance (% of GDP), MAL government debt (% of GDP), STN / LTN short and long rates (market-based assumptions).
  OBS_STATUS A = actual, F = projection.
"""

import csv
import io
import re
from datetime import date

from ..kvcache import cached
from ..net import SourceError, get_bytes

SOURCE = "ECB"
API = "https://data-api.ecb.europa.eu/service/data"
SPF_PAGE = "https://www.ecb.europa.eu/stats/ecb_surveys/survey_of_professional_forecasters/html/index.en.html"
MPD_PAGE = "https://data.ecb.europa.eu/data/datasets/MPD"
TTL = 12 * 3600
SPF_TOPICS = ("HICP", "CORE", "RGDP", "UNEM")
MPD_ITEMS = ("YER", "PCR", "GCR", "ITR", "XTR", "MTR", "HIC", "HEF", "URX", "CAN", "SED", "MAL", "STN", "LTN")
MPD_QUARTERLY = ("YER", "HIC", "HEF", "URX", "STN", "LTN")
DENOMS = ("A", "F", "I")  # annual growth rate, percentage (ratio / rate level), interest rate; quarterly YER is P (q/q)
EXERCISE = {"W": "03-10", "G": "06-08", "S": "09-10", "A": "12-12"}  # season letter -> usual publication day


def _csv(url: str) -> list[dict]:
    text = get_bytes(url, SOURCE, timeout=90).decode("utf-8", "replace")
    if not text.startswith("KEY") and "TIME_PERIOD" not in text[:400]:
        raise SourceError(SOURCE, "resposta do BCE não é CSV / ECB answer is not CSV")
    return list(csv.DictReader(io.StringIO(text)))


def _f(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x else None


def round_key(p: str) -> str:
    """'2026-Q4' -> '2026Q4'."""
    return (p or "").replace("-", "")


def round_date(rnd: str) -> str:
    """Publication month of an SPF round (end of the first month of the quarter)."""
    return f"{rnd[:4]}-{(int(rnd[5]) - 1) * 3 + 1:02d}-28"


def mpd_date(code: str) -> str | None:
    m = re.fullmatch(r"([GSAW])(\d{2})", code or "")
    return f"20{m.group(2)}-{EXERCISE[m.group(1)]}" if m else None


# ------------------------------------------------------------------ SPF

def parse_spf_points(rows: list[dict]) -> dict[str, dict[str, dict[str, float]]]:
    """{topic: {horizon: {round: mean point forecast}}}."""
    out: dict[str, dict[str, dict[str, float]]] = {}
    for r in rows:
        if r.get("FCT_BREAKDOWN") != "POINT" or r.get("FCT_TOPIC") not in SPF_TOPICS:
            continue
        v = _f(r.get("OBS_VALUE"))
        rnd = round_key(r.get("TIME_PERIOD"))
        if v is None or not re.fullmatch(r"\d{4}Q[1-4]", rnd):
            continue
        out.setdefault(r["FCT_TOPIC"], {}).setdefault(r.get("FCT_HORIZON") or "", {})[rnd] = v
    if not out:
        raise SourceError(SOURCE, "SPF sem previsões pontuais / SPF without point forecasts")
    return out


def spf_points() -> tuple[dict, str, bool]:
    start = f"{date.today().year - 5}-Q1"
    url = f"{API}/SPF/Q.U2.{'+'.join(SPF_TOPICS)}.POINT..Q.AVG?startPeriod={start}&format=csvdata&detail=dataonly"
    return cached("ecfc:ecbspf:points:v1", TTL, lambda: parse_spf_points(_csv(url)))


def latest_spf_round(points: dict) -> str | None:
    """The latest survey round, read from the calendar-year horizons only (for the rolling P9M / P21M horizons the period
    is the target quarter, not the round)."""
    rounds = {rnd for hz in points.values() for h, per in hz.items() if re.fullmatch(r"\d{4}", h) for rnd in per}
    return max(rounds) if rounds else None


def negative_bin(code: str) -> bool:
    """True when a probability bin lies wholly below zero: TN1_0 (< -1.0), FN1_0TN0_6, FN0_5TN0_1 …"""
    return bool(re.fullmatch(r"(TN\d+_\d+|FN\d+_\d+TN\d+_\d+)", code or ""))


def parse_bins(rows: list[dict]) -> dict:
    """{"round", "bins": {code: probability %}} of the latest round in the answer."""
    by_round: dict[str, dict[str, float]] = {}
    for r in rows:
        code = r.get("FCT_BREAKDOWN") or ""
        v = _f(r.get("OBS_VALUE"))
        if v is None or code in ("POINT", "SUM"):
            continue
        by_round.setdefault(round_key(r.get("TIME_PERIOD")), {})[code] = v
    if not by_round:
        raise SourceError(SOURCE, "SPF sem distribuição de probabilidade / SPF without a probability distribution")
    rnd = max(by_round)
    return {"round": rnd, "bins": by_round[rnd]}


def spf_bins(topic: str, horizon: str) -> tuple[dict, str, bool]:
    if topic not in SPF_TOPICS or not re.fullmatch(r"\d{4}", horizon or ""):
        raise ValueError("tópico/horizonte inválido / invalid topic/horizon")
    url = f"{API}/SPF/Q.U2.{topic}..{horizon}.Q.AVG?lastNObservations=1&format=csvdata&detail=dataonly"
    return cached(f"ecfc:ecbspf:bins:v1:{topic}:{horizon}", TTL, lambda: parse_bins(_csv(url)))


def prob_negative(bins: dict) -> float | None:
    """Probability (%) of a negative outcome: the sum of the bins wholly below zero (None without bins)."""
    b = bins.get("bins") or {}
    return round(sum(v for k, v in b.items() if negative_bin(k)), 4) if b else None


# ------------------------------------------------------------------ MPD (staff projections)

def parse_mpd_annual(rows: list[dict]) -> dict[str, dict[str, dict[str, float]]]:
    """{exercise: {item: {year: value}}} of every exercise in the answer."""
    out: dict[str, dict[str, dict[str, float]]] = {}
    for r in rows:
        ex, item, p = r.get("PD_SEAS_EX") or "", r.get("PD_ITEM") or "", r.get("TIME_PERIOD") or ""
        v = _f(r.get("OBS_VALUE"))
        if v is None or not mpd_date(ex) or item not in MPD_ITEMS or not re.fullmatch(r"\d{4}", p) or r.get("SERIES_DENOM") not in DENOMS:
            continue
        out.setdefault(ex, {}).setdefault(item, {})[p] = v
    if not out:
        raise SourceError(SOURCE, "MPD sem projeções / MPD without projections")
    return out


def parse_mpd_quarterly(rows: list[dict]) -> dict[str, dict]:
    """{item: {"denom": code, "values": {"2026Q4": value}, "status": {"2026Q4": "A"|"F"}}} of one exercise."""
    out: dict[str, dict] = {}
    for r in rows:
        item, p = r.get("PD_ITEM") or "", round_key(r.get("TIME_PERIOD"))
        v = _f(r.get("OBS_VALUE"))
        if v is None or item not in MPD_ITEMS or not re.fullmatch(r"\d{4}Q[1-4]", p) or r.get("SERIES_DENOM") not in DENOMS + ("P",):
            continue
        x = out.setdefault(item, {"denom": r.get("SERIES_DENOM"), "values": {}, "status": {}})
        x["values"][p] = v
        x["status"][p] = r.get("OBS_STATUS") or ""
    return out


def latest_exercise(annual: dict) -> str | None:
    dated = [(mpd_date(k), k) for k in annual if mpd_date(k)]
    return max(dated)[1] if dated else None


def mpd() -> tuple[dict, str, bool]:
    """{"exercises": {code: {item: {year: value}}} (annual, every exercise with years from five years ago), "latest",
    "quarterly": {item: …} of the latest exercise}."""
    y0 = date.today().year - 5

    def fetch():
        annual = parse_mpd_annual(_csv(f"{API}/MPD/A.U2.{'+'.join(MPD_ITEMS)}...0000?startPeriod={y0}&format=csvdata&detail=dataonly"))
        ex = latest_exercise(annual)
        quarterly = {}
        if ex:
            try:
                quarterly = parse_mpd_quarterly(_csv(f"{API}/MPD/Q.U2.{'+'.join(MPD_QUARTERLY)}..{ex}.0000?format=csvdata"))
            except SourceError:
                quarterly = {}
        return {"exercises": annual, "latest": ex, "quarterly": quarterly}
    return cached("ecfc:mpd:v1", TTL, fetch)


def test() -> str:
    pts, _, _ = spf_points()
    rnd = latest_spf_round(pts)
    return f"ECB SPF round {rnd}: HICP {rnd[:4] if rnd else '?'} = {((pts.get('HICP') or {}).get(rnd[:4] if rnd else '', {}) or {}).get(rnd or '')}"
