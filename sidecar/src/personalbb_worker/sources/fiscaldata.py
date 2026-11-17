"""US Treasury FiscalData (api.fiscaldata.treasury.gov) — SERIES FISCAL:<code>, keyless.

Codes: DEBT / DEBT_PUBLIC / DEBT_INTRAGOV (Debt to the Penny, daily), TGA (Daily Treasury Statement operating cash
balance, daily), RATE_* (average interest rates on Treasury securities, monthly), MTS_RECEIPTS / MTS_OUTLAYS /
MTS_DEFICIT / MTS_DEFICIT_12M (Monthly Treasury Statement table 1; deficit positive, surplus negative). Amounts
are converted to US$ billions.

TGA: the DTS changed layout twice — "Federal Reserve Account" (closing balance in close_today_bal) until Sep 2021,
"Treasury General Account (TGA)" until Apr 2022, then "Treasury General Account (TGA) Closing Balance" whose
"today" figure sits in open_today_bal. MTS table 1 lists every month of the current and the previous fiscal year
in each monthly report: the month of the report is the row with that month's name and the highest line code.
"""

import math
import unicodedata
import urllib.parse
from datetime import date, timedelta

from ..kvcache import cached
from ..net import SourceError, get_json

SOURCE = "FiscalData"
PREFIX = "FISCAL"
KEY = None
KEY_REQUIRED = False
API = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service"
SITE = "https://fiscaldata.treasury.gov/datasets"
TTL = {"D": 6 * 3600, "M": 12 * 3600}
PAGE_SIZE = 10000
MAX_PAGES = 10
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]
TGA_ACCOUNTS = {"Federal Reserve Account", "Treasury General Account (TGA)", "Treasury General Account (TGA) Closing Balance"}

DEBT_EP = ("v2/accounting/od/debt_to_penny", "debt-to-the-penny")
RATE_EP = ("v2/accounting/od/avg_interest_rates", "average-interest-rates-treasury-securities")
DTS_EP = ("v1/accounting/dts/operating_cash_balance", "daily-treasury-statement")
MTS_EP = ("v1/accounting/mts/mts_table_1", "monthly-treasury-statement")

# code: kind, column or security, label pt, label en, unit, freq
CODES = {
    "DEBT": ("debt", "tot_pub_debt_out_amt", "Dívida pública federal total", "Total public debt outstanding", "US$ bi", "D"),
    "DEBT_PUBLIC": ("debt", "debt_held_public_amt", "Dívida em poder do público", "Debt held by the public", "US$ bi", "D"),
    "DEBT_INTRAGOV": ("debt", "intragov_hold_amt", "Dívida intragovernamental", "Intragovernmental holdings", "US$ bi", "D"),
    "TGA": ("tga", None, "Caixa do Tesouro no Fed (TGA, saldo de fechamento)", "Treasury General Account closing balance", "US$ bi", "D"),
    "RATE_BILLS": ("rate", "Treasury Bills", "Juro médio — T-bills", "Average interest rate — Treasury bills", "%", "M"),
    "RATE_NOTES": ("rate", "Treasury Notes", "Juro médio — T-notes", "Average interest rate — Treasury notes", "%", "M"),
    "RATE_BONDS": ("rate", "Treasury Bonds", "Juro médio — T-bonds", "Average interest rate — Treasury bonds", "%", "M"),
    "RATE_TIPS": ("rate", "Treasury Inflation-Protected Securities (TIPS)", "Juro médio — TIPS", "Average interest rate — TIPS", "%", "M"),
    "RATE_FRN": ("rate", "Treasury Floating Rate Notes (FRN)", "Juro médio — FRN", "Average interest rate — FRNs", "%", "M"),
    "RATE_MKT": ("rate", "Total Marketable", "Juro médio — dívida negociável", "Average interest rate — total marketable", "%", "M"),
    "RATE_NONMKT": ("rate", "Total Non-marketable", "Juro médio — dívida não negociável", "Average interest rate — total non-marketable", "%", "M"),
    "RATE_TOTAL": ("rate", "Total Interest-bearing Debt", "Juro médio — dívida total com juros", "Average interest rate — total interest-bearing debt", "%", "M"),
    "MTS_RECEIPTS": ("mts", "current_month_gross_rcpt_amt", "Receitas federais do mês (MTS)", "Federal receipts, month (MTS)", "US$ bi", "M"),
    "MTS_OUTLAYS": ("mts", "current_month_gross_outly_amt", "Despesas federais do mês (MTS)", "Federal outlays, month (MTS)", "US$ bi", "M"),
    "MTS_DEFICIT": ("mts", "current_month_dfct_sur_amt", "Déficit federal do mês (+ = déficit)", "Federal deficit, month (+ = deficit)", "US$ bi", "M"),
    "MTS_DEFICIT_12M": ("mts12", "current_month_dfct_sur_amt", "Déficit federal em 12 meses (+ = déficit)", "Federal deficit, 12-month sum (+ = deficit)", "US$ bi", "M"),
}
EXAMPLES = [
    ("FISCAL:DEBT", "Dívida pública federal total", "Total public debt"),
    ("FISCAL:TGA", "Caixa do Tesouro no Fed (TGA)", "Treasury General Account"),
    ("FISCAL:RATE_TOTAL", "Juro médio da dívida", "Average interest rate on debt"),
    ("FISCAL:MTS_DEFICIT", "Déficit federal do mês", "Monthly federal deficit"),
    ("FISCAL:MTS_DEFICIT_12M", "Déficit federal em 12 meses", "12-month federal deficit"),
]


def _norm(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower()


def _num(v) -> float | None:
    try:
        x = float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _rows(endpoint: str, params: dict) -> list[dict]:
    """Every row of a filtered query (pages of PAGE_SIZE, at most MAX_PAGES)."""
    out = []
    for page in range(1, MAX_PAGES + 1):
        q = urllib.parse.urlencode({**params, "page[size]": PAGE_SIZE, "page[number]": page})
        d = get_json(f"{API}/{endpoint}?{q}", SOURCE, timeout=90)
        if not isinstance(d, dict) or "data" not in d:
            raise SourceError(SOURCE, str((d or {}).get("message") or (d or {}).get("error") or "resposta inesperada / unexpected response")[:200])
        out += d["data"]
        if page >= int((d.get("meta") or {}).get("total-pages") or 1):
            break
    return out


# ------------------------------------------------------------------ parsers (pure)

def parse_debt(rows: list[dict], column: str) -> list[dict]:
    by = {r["record_date"]: _num(r.get(column)) for r in rows if r.get("record_date")}
    return [{"date": d, "value": None if v is None else v / 1e9} for d, v in sorted(by.items())]


def parse_tga(rows: list[dict]) -> list[dict]:
    """Closing TGA balance per day (US$ millions in the DTS → billions)."""
    by = {}
    for r in rows:
        if r.get("account_type") in TGA_ACCOUNTS and r.get("record_date"):
            v = _num(r.get("close_today_bal"))
            if v is None:
                v = _num(r.get("open_today_bal"))
            by[r["record_date"]] = None if v is None else v / 1e3
    return [{"date": d, "value": v} for d, v in sorted(by.items())]


def parse_rate(rows: list[dict], security: str) -> list[dict]:
    by = {r["record_date"][:7] + "-01": _num(r.get("avg_interest_rate_amt")) for r in rows
          if r.get("security_desc") == security and r.get("record_date")}
    return [{"date": d, "value": v} for d, v in sorted(by.items())]


def parse_mts(rows: list[dict], column: str) -> list[dict]:
    """One value per monthly report: the row named after the report's month with the highest line code."""
    best: dict[str, tuple[int, float | None]] = {}
    for r in rows:
        rd = r.get("record_date") or ""
        if len(rd) < 7 or r.get("record_type_cd", "MTH") != "MTH":
            continue
        if (r.get("classification_desc") or "").strip() != MONTHS[int(rd[5:7]) - 1]:
            continue
        line = int(_num(r.get("line_code_nbr")) or 0)
        key = rd[:7] + "-01"
        if key not in best or line > best[key][0]:
            v = _num(r.get(column))
            best[key] = (line, None if v is None else v / 1e9)
    return [{"date": d, "value": v} for d, (_, v) in sorted(best.items())]


def rolling12(obs: list[dict]) -> list[dict]:
    """12-month sums over consecutive months (a gap or a missing value restarts the window)."""
    out, window, prev = [], [], None
    for o in obs:
        y, m = int(o["date"][:4]), int(o["date"][5:7])
        idx = y * 12 + m
        if prev is not None and idx != prev + 1 or o["value"] is None:
            window = []
        prev = idx
        if o["value"] is None:
            continue
        window = (window + [o["value"]])[-12:]
        if len(window) == 12:
            out.append({"date": o["date"], "value": sum(window)})
    return out


# ------------------------------------------------------------------ fetch

def _start(years: int, extra_days: int = 0) -> str:
    return (date.today() - timedelta(days=round(365.25 * years) + extra_days)).isoformat()


def _fetch(code: str, years: int) -> list[dict]:
    kind, col, *_ = CODES[code]
    if kind == "debt":
        rows = _rows(DEBT_EP[0], {"fields": f"record_date,{col}", "filter": f"record_date:gte:{_start(years)}", "sort": "record_date"})
        return parse_debt(rows, col)
    if kind == "tga":
        rows = _rows(DTS_EP[0], {"fields": "record_date,account_type,close_today_bal,open_today_bal",
                                 "filter": f"record_date:gte:{_start(years)}", "sort": "record_date"})
        return parse_tga(rows)
    if kind == "rate":
        rows = _rows(RATE_EP[0], {"fields": "record_date,security_desc,avg_interest_rate_amt",
                                  "filter": f"record_date:gte:{_start(years, 31)}", "sort": "record_date"})
        return parse_rate(rows, col)
    extra = 400 if kind == "mts12" else 31
    rows = _rows(MTS_EP[0], {"fields": f"record_date,classification_desc,record_type_cd,line_code_nbr,{col}",
                             "filter": f"record_type_cd:eq:MTH,record_date:gte:{_start(years, extra)}", "sort": "record_date"})
    obs = parse_mts(rows, col)
    return rolling12(obs) if kind == "mts12" else obs


def trim(obs: list[dict], years: int) -> list[dict]:
    cut = (date.today() - timedelta(days=round(365.25 * years))).isoformat()
    return [o for o in obs if o["date"] >= cut]


def series(code: str, years: int) -> dict:
    real = code.strip().upper()
    spec = CODES.get(real)
    if not spec:
        raise LookupError(f"FiscalData: código {code} desconhecido — use um de: {', '.join(CODES)} / FiscalData: unknown code {code}; use one of: {', '.join(CODES)}")
    kind, _col, pt, _en, unit, freq = spec
    obs, ingested, stale = cached(f"fiscal:{real}:{years}", TTL[freq], lambda: _fetch(real, years))
    page = {"debt": DEBT_EP, "tga": DTS_EP, "rate": RATE_EP}.get(kind, MTS_EP)[1]
    return {"id": f"{PREFIX}:{code}", "label": pt, "unit": unit, "freq": freq, "obs": trim(obs, years), "source": SOURCE,
            "url": f"{SITE}/{page}/", "ingested_at": ingested, "stale": stale, "error": None}


def search(text: str, limit: int = 20) -> list[dict]:
    terms = _norm(text).split()
    if not terms:
        return []
    out = []
    for code, (kind, col, pt, en, unit, freq) in CODES.items():
        if all(t in _norm(f"{code} {pt} {en} {kind} {col or ''} tesouro treasury fiscal") for t in terms):
            out.append({"id": f"{PREFIX}:{code}", "code": code, "name": pt, "source": SOURCE, "freq": freq, "unit": unit,
                        "updated": None, "active": True})
    return out[:limit]


def test() -> str:
    q = urllib.parse.urlencode({"fields": "record_date,tot_pub_debt_out_amt", "sort": "-record_date", "page[size]": 1})
    d = get_json(f"{API}/{DEBT_EP[0]}?{q}", SOURCE)
    r = ((d or {}).get("data") or [{}])[0]
    v = _num(r.get("tot_pub_debt_out_amt"))
    if v is None:
        raise SourceError(SOURCE, "resposta sem observações / response without observations")
    return f"dívida pública total US$ {v / 1e12:.3f} tri em {r.get('record_date')}"
