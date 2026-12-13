"""Portfolio investment flows outside the US TIC data (keyless).

* Japan, Ministry of Finance, "International Transactions in Securities" (weekly, designated major investors): net
  purchases by residents of foreign securities and by non-residents of Japanese securities. 100 million yen; positive =
  net acquisition. The CSV is Shift-JIS (CP932) with full-width separators in the week labels.
* Euro area, ECB balance of payments (BPS, monthly): net acquisition of foreign equity and debt securities by euro
  area residents (assets) and net incurrence of liabilities (purchases by non-residents). Millions of euros.
"""
import csv
import io
import re
from datetime import date

from ..kvcache import cached
from ..net import SourceError, get_bytes

MOF_SOURCE = "Japan MoF"
MOF_PAGE = "https://www.mof.go.jp/english/policy/international_policy/reference/itn_transactions_in_securities/index.htm"
MOF_URL = "https://www.mof.go.jp/policy/international_policy/reference/itn_transactions_in_securities/week.csv"
ECB_SOURCE = "ECB (BoP)"
ECB_PAGE = "https://data.ecb.europa.eu/main-figures/balance-payments"
ECB_API = "https://data-api.ecb.europa.eu/service/data/BPS"
TTL = 12 * 3600
# column of each net figure in a data row (0 = the week label)
MOF_COLS = {"out_equity": 3, "out_bonds": 6, "out_bills": 10, "out_total": 11,
            "in_equity": 14, "in_bonds": 17, "in_bills": 21, "in_total": 22}
ECB_FIELDS = {("A", "F5"): "out_equity", ("A", "F3"): "out_debt", ("L", "F5"): "in_equity", ("L", "F3"): "in_debt"}


def _num(text: str) -> float | None:
    t = str(text or "").replace(",", "").strip()
    try:
        return float(t)
    except ValueError:
        return None


def week_end(label: str, previous_year: int | None = None) -> str | None:
    """'2026．11．29〜12．5' -> '2026-12-05' (the last day of the week)."""
    parts = re.split(r"[〜～~]", label)
    if len(parts) != 2:
        return None
    a, b = [int(x) for x in re.findall(r"\d+", parts[0])], [int(x) for x in re.findall(r"\d+", parts[1])]
    year = a[0] if len(a) == 3 else previous_year
    if year is None or len(a) < 2 or len(b) < 2:
        return None
    try:
        if len(b) == 3:
            return date(b[0], b[1], b[2]).isoformat()
        return date(year + (1 if b[0] < a[-2] else 0), b[0], b[1]).isoformat()
    except ValueError:
        return None


def parse_mof(blob: bytes) -> list[dict]:
    """[{week_end, out_equity, ...}] oldest first, in billions of yen."""
    text = blob.decode("cp932", "replace")
    out, year = [], None
    for row in csv.reader(io.StringIO(text)):
        if not row or "〜" not in row[0] and "～" not in row[0]:
            continue
        day = week_end(row[0], year)
        if not day or len(row) <= max(MOF_COLS.values()):
            continue
        year = int(day[:4])
        values = {k: _num(row[i]) for k, i in MOF_COLS.items()}
        out.append({"week_end": day, **{k: None if v is None else round(v / 10, 1) for k, v in values.items()}})
    if not out:
        raise SourceError(MOF_SOURCE, "o CSV semanal mudou de formato / the weekly CSV layout changed")
    return sorted(out, key=lambda r: r["week_end"])


def parse_ecb(text: str) -> dict[str, dict[str, float]]:
    """{month: {field: billions of euros}} of a BPS csvdata answer."""
    out: dict[str, dict[str, float]] = {}
    for r in csv.DictReader(io.StringIO(text)):
        field = ECB_FIELDS.get((r.get("ACCOUNTING_ENTRY"), r.get("INSTR_ASSET")))
        month, value = r.get("TIME_PERIOD"), _num(r.get("OBS_VALUE"))
        if field and month and value is not None:
            out.setdefault(month, {})[field] = round(value / 1000, 1)
    return out


def japan() -> tuple[list[dict], str, bool]:
    return cached("flows:mof", TTL, lambda: parse_mof(get_bytes(
        MOF_URL, MOF_SOURCE, timeout=60, headers={"User-Agent": "Mozilla/5.0 (PersonalBB)"}))[-260:])


def euro_area(start: str) -> tuple[dict, str, bool]:
    def fetch():
        out: dict[str, dict[str, float]] = {}
        for instrument, maturity in (("F5", "_Z"), ("F3", "T")):
            url = (f"{ECB_API}/M.N.U2.W1.S1.S1.T.A+L.FA.P.{instrument}.{maturity}.EUR._T.M.N.ALL?"
                   f"startPeriod={start}&format=csvdata&detail=dataonly")
            for month, fields in parse_ecb(get_bytes(url, ECB_SOURCE, timeout=60).decode("utf-8", "replace")).items():
                out.setdefault(month, {}).update(fields)
        if not out:
            raise SourceError(ECB_SOURCE, "resposta sem séries / answer without series")
        return out

    return cached(f"flows:ecb:{start}", TTL, fetch)
