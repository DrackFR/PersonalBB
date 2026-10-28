"""US Treasury daily par yield curves (home.treasury.gov CSV, one file per year; official, no key).

Nominal: constant-maturity par yields 1 month … 30 years. Real: TIPS par yields 5 … 30 years."""

import csv
import io
import re

from ..net import get_bytes

SOURCE = "US Treasury"
URL = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve"
TYPES = {"nominal": "daily_treasury_yield_curve", "real": "daily_treasury_real_yield_curve"}


def _get(kind: str, year: int) -> str:
    url = (f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{year}/all"
           f"?type={TYPES[kind]}&field_tdr_date_value={year}&page&_format=csv")
    return get_bytes(url, SOURCE).decode("utf-8-sig")


def tenor_years(label: str) -> float | None:
    """'1 Mo' → 1/12, '1.5 Month' → 0.125, '10 Yr' / '10 YR' → 10."""
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*(mo|month|yr|year)", label, re.I)
    if not m:
        return None
    n = float(m.group(1))
    return n / 12 if m.group(2).lower().startswith("mo") else n


def parse(text: str) -> dict:
    """{"tenors": [[label, years]…], "rows": {iso date: [value or None per tenor]}}."""
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return {"tenors": [], "rows": {}}
    head = rows[0][1:]
    tenors = [[h.strip(), tenor_years(h)] for h in head]
    out = {}
    for r in rows[1:]:
        if not r or not r[0].strip():
            continue
        m, d, y = r[0].strip().split("/")
        out[f"{y}-{m}-{d}"] = [float(x) if x.strip() else None for x in r[1:len(head) + 1]]
    return {"tenors": tenors, "rows": dict(sorted(out.items()))}


def year(kind: str, y: int) -> dict:
    return parse(_get(kind, y))
