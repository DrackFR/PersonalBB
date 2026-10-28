"""Two official daily government-yield files used by YIELDS (no key).

Japan: Ministry of Finance JGB par yields 1Y … 40Y, current month (jgbcme.csv).
UK: Bank of England IADB nominal zero-coupon gilt yields at 5 (IUDSNZC) and 10 years (IUDMNZC)."""

import csv
import io
from datetime import date, datetime, timedelta

from ..net import get_bytes

MOF = "MoF Japan"
MOF_URL = "https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/jgbcme.csv"
BOE = "Bank of England"
BOE_URL = "https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp"
BOE_SERIES = {"IUDSNZC": 5.0, "IUDMNZC": 10.0}


def _get(url: str) -> str:
    return get_bytes(url, MOF if "mof.go.jp" in url else BOE).decode("utf-8", "replace")


def parse_mof(text: str) -> dict:
    """{"tenors": [[label, years]…], "rows": {iso date: [values]}} from the MoF CSV (title line, header, rows, notes)."""
    lines = list(csv.reader(io.StringIO(text)))
    head_i = next(i for i, r in enumerate(lines) if r and r[0].strip() == "Date")
    head = [h.strip() for h in lines[head_i][1:] if h.strip()]
    tenors = [[h, float(h.rstrip("Y"))] for h in head]
    rows = {}
    for r in lines[head_i + 1:]:
        if not r or "/" not in r[0]:
            continue
        y, m, d = r[0].strip().split("/")
        rows[f"{int(y):04d}-{int(m):02d}-{int(d):02d}"] = [float(x) if x.strip() not in ("", "-") else None for x in r[1:len(head) + 1]]
    return {"tenors": tenors, "rows": dict(sorted(rows.items()))}


def jgb() -> dict:
    return parse_mof(_get(MOF_URL))


def parse_boe(text: str) -> dict:
    lines = list(csv.reader(io.StringIO(text)))
    head = [h.strip() for h in lines[0][1:]]
    tenors = [[h, BOE_SERIES.get(h)] for h in head]
    rows = {}
    for r in lines[1:]:
        if r and r[0].strip():
            day = datetime.strptime(r[0].strip(), "%d %b %Y").date().isoformat()
            rows[day] = [float(x) if x.strip() else None for x in r[1:len(head) + 1]]
    return {"tenors": tenors, "rows": dict(sorted(rows.items()))}


def gilts(days: int = 60) -> dict:
    start = (date.today() - timedelta(days=days)).strftime("%d/%b/%Y")
    q = (f"?csv.x=yes&Datefrom={start}&Dateto=now&SeriesCodes={','.join(BOE_SERIES)}"
         "&CSVF=TN&UsingCodes=Y&VPD=Y&VFD=N")
    return parse_boe(_get(BOE_URL + q))
