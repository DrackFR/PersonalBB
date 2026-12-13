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

Term rates, bills and linker indices (added 2026-12-12, same keyless rules):
  ECB data portal   EST/B..CR — the ECB's compounded €STR average rates, one series per tenor (benchmark item ISIN):
                    EU000A2QQF16 1W, …F24 1M, …F32 3M, …F40 6M, …F57 12M (published each TARGET day, backward-looking).
                    FM/M.U2.EUR.RT.MM.EURIBOR<1M|3M|6M|1Y>D_.HSTA — EURIBOR monthly averages (EMMI data; daily
                    fixings are not on the portal).
  US Treasury       daily_treasury_bill_rates CSV (one file per year): 4, 6, 8, 13, 17, 26 and 52-week bills, bank
                    discount and coupon-equivalent rates of the day's closing bids.
  ANBIMA            ima_completo.txt ('@'-separated, Latin-1, the latest session): IMA family indices — IRF-M, IMA-B (the
                    NTN-B linker index), IMA-B 5, IMA-B 5+, IMA-S, IMA-Geral: number index, returns, duration (DU),
                    market value, yield. Free download from anbima.com.br.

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
UST_BILLS = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{year}/all"
             "?type=daily_treasury_bill_rates&field_tdr_date_value={year}&page&_format=csv")
UST_BILLS_PAGE = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_bill_rates"
ECB_ESTR_AVG = "EST/B..CR"
ESTR_AVG_ISIN = {"EU000A2QQF16": "1W", "EU000A2QQF24": "1M", "EU000A2QQF32": "3M", "EU000A2QQF40": "6M", "EU000A2QQF57": "12M"}
ECB_EURIBOR = "FM/M.U2.EUR.RT.MM.EURIBOR1MD_+EURIBOR3MD_+EURIBOR6MD_+EURIBOR1YD_.HSTA"
EURIBOR_ID = {"EURIBOR1MD_": "1M", "EURIBOR3MD_": "3M", "EURIBOR6MD_": "6M", "EURIBOR1YD_": "12M"}
ANBIMA_IMA = "https://www.anbima.com.br/informacoes/ima/arqs/ima_completo.txt"
JPX_SETTLE_PAGE = "https://www.jpx.co.jp/english/markets/derivatives/settlement-price/index.html"
JPX_BASE = "https://www.jpx.co.jp"
ANBIMA_IMA_PAGE = "https://www.anbima.com.br/pt_br/informar/precos-e-indices/indices/ima.htm"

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


def parse_ecb_by(text: str, column: str) -> dict[str, list[tuple[str, float]]]:
    """ECB csvdata with several series → {value of `column` (e.g. BENCHMARK_ITEM, INSTRUMENT…): [(day, value)]}."""
    rows = list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))
    out: dict[str, list[tuple[str, float]]] = {}
    for r in rows:
        if column not in r or "TIME_PERIOD" not in r:
            raise SourceError("ECB", f"csvdata sem {column} / csvdata without {column}")
        v = _num(r.get("OBS_VALUE"))
        if v is not None:
            out.setdefault(r[column], []).append((r["TIME_PERIOD"][:10], v))
    return {k: sorted(v) for k, v in out.items()}


_BILL_HEAD = re.compile(r"^\s*(\d+)\s+WEEKS?\s+(BANK DISCOUNT|COUPON EQUIVALENT)\s*$", re.I)


def parse_ust_bills(text: str) -> dict:
    """Treasury daily bill rates CSV → {"weeks": [4, 6, …], "rows": {day: {weeks: {"discount", "coupon_eq"}}}}."""
    rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    if not rows or rows[0][0].strip().lower() != "date":
        raise SourceError("US Treasury", "CSV de bills inesperado / unexpected bills CSV")
    cols = []
    for h in rows[0][1:]:
        m = _BILL_HEAD.match(h)
        cols.append((int(m.group(1)), "discount" if m.group(2).upper().startswith("BANK") else "coupon_eq") if m else None)
    out: dict[str, dict] = {}
    for r in rows[1:]:
        if not r or "/" not in r[0]:
            continue
        mo, d, y = r[0].strip().split("/")
        day = f"{y}-{mo}-{d}"
        rec: dict[int, dict] = {}
        for c, x in zip(cols, r[1:]):
            if c is None:
                continue
            rec.setdefault(c[0], {"discount": None, "coupon_eq": None})[c[1]] = _num(x)
        out[day] = rec
    weeks = sorted({c[0] for c in cols if c})
    return {"weeks": weeks, "rows": dict(sorted(out.items()))}


def _br_num(x: str) -> float | None:
    s = (x or "").strip().replace(".", "").replace(",", ".")
    return float(s) if _NUM.match(s) else None


IMA_FIELDS = {"Número Índice": "index", "Variação Diária(%)": "d1", "Variação Mensal(%)": "mtd", "Variação Anual(%)": "ytd",
              "Variação Últimos 12 Meses(%)": "m12", "Variação Últimos 24 Meses(%)": "m24", "Duration(d.u.)": "duration_du",
              "Peso(Geral)(%)": "weight", "Carteira a Mercado(R$ mil)": "market_value", "PMR": "pmr", "Convexidade": "convexity",
              "Yield": "yield", "Redemption Yield": "redemption_yield"}


def parse_anbima_ima(text: str) -> dict:
    """ANBIMA ima_completo.txt → {"date": ISO, "rows": [{"index": name, "level", "d1", …, "duration_du", "yield"}]} (the
    TOTAIS block: one row per IMA sub-index)."""
    head, out, day = None, [], None
    for line in text.splitlines():
        parts = line.split("@")
        if len(parts) < 3 or parts[0] != "1":
            if head and parts and parts[0] not in ("1", ""):
                break  # the next block (per-title detail) starts
            continue
        if parts[1].startswith("Data de Refer"):
            if head is not None:
                break
            head = parts
            continue
        if head is None or "/" not in parts[1]:
            continue
        dd, mm, yy = parts[1].split("/")
        day = f"{yy}-{mm}-{dd}"
        rec = {"name": parts[2].strip()}
        for h, x in zip(head[3:], parts[3:]):
            key = IMA_FIELDS.get(h.strip())
            if key:
                rec["level" if key == "index" else key] = _br_num(x)
        out.append(rec)
    if not out:
        raise SourceError("ANBIMA", "arquivo IMA sem totais / IMA file without totals")
    return {"date": day, "rows": out}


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


def ust_bills(year: int) -> dict:
    return parse_ust_bills(get_bytes(UST_BILLS.format(year=year), "US Treasury", timeout=60).decode("utf-8-sig", "replace"))


def ecb_estr_averages(start: date) -> dict[str, list[tuple[str, float]]]:
    """{"1W": [(day, %)], "1M": …} — the ECB's compounded €STR averages."""
    text = get_bytes(f"{ECB_API}/{ECB_ESTR_AVG}?format=csvdata&startPeriod={start.isoformat()}", "ECB", timeout=40).decode("utf-8", "replace")
    by = parse_ecb_by(text, "BENCHMARK_ITEM")
    return {ESTR_AVG_ISIN[k]: v for k, v in by.items() if k in ESTR_AVG_ISIN}


def ecb_euribor_monthly(start: date) -> dict[str, list[tuple[str, float]]]:
    text = get_bytes(f"{ECB_API}/{ECB_EURIBOR}?format=csvdata&startPeriod={start:%Y-%m}", "ECB", timeout=40).decode("utf-8", "replace")
    by = parse_ecb_by(text, "PROVIDER_FM_ID")
    return {EURIBOR_ID[k]: v for k, v in by.items() if k in EURIBOR_ID}


def anbima_ima() -> dict:
    return parse_anbima_ima(get_bytes(ANBIMA_IMA, "ANBIMA", timeout=60).decode("latin-1"))


# ------------------------------------------------------------------ JPX (OSE) settlement prices: JGB and TONA futures

_JPX_LINK = re.compile(r'href="(/english/markets/derivatives/settlement-price/[^"]+/rb_e(\d{8})\.csv)"')
JPX_KEEP = ("FUT_JBL_", "FUT_JBM_", "FUT_JBS_", "FUT_TOA3M_")


def parse_jpx_link(html: str) -> tuple[str, str] | None:
    """The settlement-price page → (path of the latest rb_e<YYYYMMDD>.csv, ISO date) or None."""
    m = _JPX_LINK.search(html)
    return (m.group(1), f"{m.group(2)[:4]}-{m.group(2)[4:6]}-{m.group(2)[6:]}") if m else None


def parse_jpx_settle(text: str, keep=JPX_KEEP) -> list[dict]:
    """JPX daily settlement CSV (Issue Code, Issue Name, Put/Call, Contract Month, Strike, Settlement Price, …, Days until
    Maturity, Underlying Name) → the futures rows whose issue name starts with one of `keep`."""
    out = []
    for r in csv.reader(io.StringIO(text.lstrip("\ufeff"))):
        if len(r) < 12 or not r[1].startswith(keep):
            continue
        settle = _num(r[5])
        if settle is None:
            continue
        out.append({"code": r[0].strip(), "name": r[1].strip(), "product": r[1].rsplit("_", 1)[0][4:], "month": f"{r[3][:4]}-{r[3][4:6]}",
                    "last_trade": f"20{r[1][-6:-4]}-{r[1][-4:-2]}-{r[1][-2:]}", "settle": settle,
                    "days": int(r[10]) if r[10].strip().isdigit() else None, "underlying": r[11].strip()})
    return out


def jpx_settlements() -> dict:
    """{"date", "rows"}: JGB (5/10/20-year, 10-year mini) and 3-month TONA futures of JPX's latest settlement file."""
    link = parse_jpx_link(get_bytes(JPX_SETTLE_PAGE, "JPX", timeout=30).decode("utf-8", "replace"))
    if not link:
        raise SourceError("JPX", "página de ajustes sem CSV / settlement page without a CSV")
    text = get_bytes(JPX_BASE + link[0], "JPX", timeout=90).decode("utf-8", "replace")
    rows = parse_jpx_settle(text)
    if not rows:
        raise SourceError("JPX", "CSV de ajustes sem futuros de JGB / settlement CSV without JGB futures")
    return {"date": link[1], "rows": rows}
