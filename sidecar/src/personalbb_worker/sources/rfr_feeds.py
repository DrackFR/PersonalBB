"""Overnight risk-free reference rates and policy rates from central banks' own keyless data services (checked live
2026-12-12). Every fetcher returns [(ISO day, % a.a.)] oldest first; parsers are pure and tested on trimmed samples.

  ECB data portal   SDMX csvdata. €STR: EST/B.EU000A2X2A25.WT (volume-weighted trimmed mean, published T+1 08:00 CET).
                    Deposit facility rate: FM/B.U2.EUR.4F.KR.DFR.LEV — one row per *change* (date of change), so it is
                    a step series that callers carry forward.
  Bank of England   IADB CSV export. SONIA: IUDSOIA (published T+1 09:00 UK). Bank Rate: IUDBEDR (daily level).
  SNB data portal   cube snbgwdzid (CSV, ';'): D0 = SARON (fixing at the close of the SIX trading day) and LZ (SNB policy
                    rate), daily.
  Bank of Canada    Valet JSON. CORRA: AVG.INTWO; target for the overnight rate: V39079; 2-year benchmark bond yield
                    BD.CDN.2YR.DQ.YLD (CanDeal data, shown for reference only, as the Bank's terms say).
  Bank of Japan     Time-series data search API (getDataCode, JSON). TONA = FM01 STRDCLUCON (uncollateralized
                    overnight call rate, average). The API returns one value per calendar day (null on holidays).
  NY Fed            Markets Data API: SOFR / EFFR / OBFR history (rates/<secured|unsecured>/<id>/last/N) and the
                    published SOFR averages and index (SOFRAI: 30/90/180-day compounded averages).

Not available keyless: AONIA (the RBA's statistics tables answer HTTP 403 to automated clients) — callers say so.
"""

import csv
import io
import json
import re
from datetime import date, datetime

from ..net import SourceError, get_bytes, get_json

ECB_API = "https://data-api.ecb.europa.eu/service/data"
ECB_ESTR = "EST/B.EU000A2X2A25.WT"
ECB_DFR = "FM/B.U2.EUR.4F.KR.DFR.LEV"
ECB_PAGE = "https://data.ecb.europa.eu/data/datasets/EST"
BOE_IADB = "https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp"
BOE_PAGE = "https://www.bankofengland.co.uk/markets/sonia-benchmark"
SNB_CUBE = "https://data.snb.ch/api/cube/{cube}/data/csv/en"
SNB_PAGE = "https://data.snb.ch/en/topics/ziredev/cube/snbgwdzid"
BOC_VALET = "https://www.bankofcanada.ca/valet/observations/{series}/json"
BOC_PAGE = "https://www.bankofcanada.ca/rates/interest-rates/corra/"
BOJ_API = "https://www.stat-search.boj.or.jp/api/v1/getDataCode"
BOJ_PAGE = "https://www.stat-search.boj.or.jp/"
NYFED_API = "https://markets.newyorkfed.org/api/rates"
NYFED_PAGE = "https://www.newyorkfed.org/markets/reference-rates"
RBA_PAGE = "https://www.rba.gov.au/statistics/cash-rate/"

NYFED_PATHS = {"SOFR": "secured/sofr", "EFFR": "unsecured/effr", "OBFR": "unsecured/obfr", "TGCR": "secured/tgcr",
               "BGCR": "secured/bgcr", "SOFRAI": "secured/sofrai"}
_NUM = re.compile(r"^-?\d+(\.\d+)?$")


def _num(x) -> float | None:
    if x is None:
        return None
    s = str(x).strip()
    return float(s) if _NUM.match(s) else None


# ------------------------------------------------------------------ parsers (pure)

def parse_ecb_csv(text: str) -> list[tuple[str, float]]:
    """ECB csvdata → [(TIME_PERIOD, OBS_VALUE)], sorted; rows without a value are dropped."""
    rows = list(csv.DictReader(io.StringIO(text.lstrip("﻿"))))
    if rows and ("TIME_PERIOD" not in rows[0] or "OBS_VALUE" not in rows[0]):
        raise SourceError("ECB", "csvdata sem TIME_PERIOD/OBS_VALUE / csvdata without TIME_PERIOD/OBS_VALUE")
    out = [(r["TIME_PERIOD"][:10], _num(r["OBS_VALUE"])) for r in rows]
    return sorted((d, v) for d, v in out if v is not None)


def parse_iadb(text: str) -> dict[str, list[tuple[str, float]]]:
    """BoE IADB CSV (DATE,<code>,<code>…; '01 Dec 2026') → {code: [(day, value)]}."""
    lines = [r for r in csv.reader(io.StringIO(text.lstrip("﻿"))) if r]
    if not lines or lines[0][0].strip().upper() != "DATE":
        raise SourceError("Bank of England", "IADB: resposta inesperada / unexpected answer")
    head = [h.strip() for h in lines[0][1:]]
    out: dict[str, list[tuple[str, float]]] = {h: [] for h in head}
    for r in lines[1:]:
        day = datetime.strptime(r[0].strip(), "%d %b %Y").date().isoformat()
        for h, x in zip(head, r[1:]):
            v = _num(x)
            if v is not None:
                out[h].append((day, v))
    return {h: sorted(v) for h, v in out.items()}


def parse_snb_cube(text: str) -> dict[str, list[tuple[str, float]]]:
    """SNB cube CSV (two header lines, a blank line, then "Date";"D0";"Value") → {D0 code: [(day, value)]}."""
    lines = text.lstrip("﻿").splitlines()
    start = next((i for i, l in enumerate(lines) if l.replace('"', "").startswith("Date;")), None)
    if start is None:
        raise SourceError("SNB", "cubo sem cabeçalho Date / cube without a Date header")
    out: dict[str, list[tuple[str, float]]] = {}
    for r in csv.reader(lines[start + 1:], delimiter=";"):
        if len(r) < 3:
            continue
        v = _num(r[2])
        if v is not None:
            out.setdefault(r[1], []).append((r[0][:10], v))
    return {k: sorted(v) for k, v in out.items()}


def parse_valet(payload: dict, series: str) -> list[tuple[str, float]]:
    obs = payload.get("observations")
    if not isinstance(obs, list):
        raise SourceError("Bank of Canada", "Valet sem observations / Valet without observations")
    out = [(o["d"], _num((o.get(series) or {}).get("v"))) for o in obs if o.get("d")]
    return sorted((d, v) for d, v in out if v is not None)


def parse_boj(payload: dict, code: str) -> list[tuple[str, float]]:
    """BoJ getDataCode JSON → [(day, value)]; SURVEY_DATES are yyyymmdd (daily) or yyyymm (monthly, day 1)."""
    if payload.get("STATUS") != 200:
        raise SourceError("Bank of Japan", f"API: {payload.get('MESSAGE') or payload.get('STATUS')}")
    for s in payload.get("RESULTSET") or []:
        if s.get("SERIES_CODE") != code:
            continue
        vals = s.get("VALUES") or {}
        out = []
        for d, v in zip(vals.get("SURVEY_DATES") or [], vals.get("VALUES") or []):
            if v is None:
                continue
            ds = str(d)
            day = f"{ds[:4]}-{ds[4:6]}-{ds[6:8] if len(ds) >= 8 else '01'}"
            out.append((day, float(v)))
        return sorted(out)
    raise SourceError("Bank of Japan", f"série {code} ausente / series {code} missing")


def parse_nyfed(payload: dict) -> list[dict]:
    """NY Fed refRates → [{"date", "rate", "target_from", "target_to", "avg30", "avg90", "avg180", "index"}]."""
    out = []
    for r in payload.get("refRates") or []:
        if not r.get("effectiveDate"):
            continue
        out.append({"date": r["effectiveDate"], "rate": _num(r.get("percentRate")),
                    "target_from": _num(r.get("targetRateFrom")), "target_to": _num(r.get("targetRateTo")),
                    "avg30": _num(r.get("average30day")), "avg90": _num(r.get("average90day")),
                    "avg180": _num(r.get("average180day")), "index": _num(r.get("index"))})
    return sorted(out, key=lambda r: r["date"])


# ------------------------------------------------------------------ fetchers

def ecb(key: str, start: date) -> list[tuple[str, float]]:
    url = f"{ECB_API}/{key}?format=csvdata&startPeriod={start.isoformat()}"
    return parse_ecb_csv(get_bytes(url, "ECB", timeout=40).decode("utf-8", "replace"))


def ecb_dfr_changes() -> list[tuple[str, float]]:
    """Every change of the deposit facility rate since 1999 (a few dozen rows)."""
    return parse_ecb_csv(get_bytes(f"{ECB_API}/{ECB_DFR}?format=csvdata", "ECB", timeout=40).decode("utf-8", "replace"))


def boe(codes: list[str], start: date) -> dict[str, list[tuple[str, float]]]:
    q = (f"?csv.x=yes&Datefrom={start.strftime('%d/%b/%Y')}&Dateto=now&SeriesCodes={','.join(codes)}"
         "&CSVF=TN&UsingCodes=Y&VPD=Y&VFD=N")
    return parse_iadb(get_bytes(BOE_IADB + q, "Bank of England", timeout=60).decode("utf-8", "replace"))


def snb(cube: str, start: date) -> dict[str, list[tuple[str, float]]]:
    url = SNB_CUBE.format(cube=cube) + f"?fromDate={start.isoformat()}"
    return parse_snb_cube(get_bytes(url, "SNB", timeout=60).decode("utf-8", "replace"))


def boc(series: str, start: date) -> list[tuple[str, float]]:
    url = BOC_VALET.format(series=series) + f"?start_date={start.isoformat()}"
    return parse_valet(get_json(url, "Bank of Canada", timeout=40), series)


def boj(db: str, code: str, start: date) -> list[tuple[str, float]]:
    url = f"{BOJ_API}?format=json&lang=en&db={db}&code={code}&startDate={start:%Y%m}"
    raw = get_bytes(url, "Bank of Japan", timeout=40)
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except ValueError:
        raise SourceError("Bank of Japan", "API: resposta não é JSON / answer is not JSON") from None
    return parse_boj(payload, code)


def nyfed(rate: str, last: int) -> list[dict]:
    if rate not in NYFED_PATHS:
        raise ValueError(f"rate: {', '.join(NYFED_PATHS)}")
    last = max(1, min(int(last), 2500))
    return parse_nyfed(get_json(f"{NYFED_API}/{NYFED_PATHS[rate]}/last/{last}.json", "NY Fed", timeout=40))
