"""Bank of Russia, central bank survey workbook (monthly, millions of roubles; keyless).

The BIS total-assets series has no Russia, and the Bank of Russia publishes its full balance sheet only inside the PDF
bulletin. The survey workbook gives the asset side of the monetary balance: net foreign assets, claims on other
depository corporations, net claims on general government and claims on other sectors. Their sum (computed) is used as
a proxy for total assets and labelled as such; net items make it smaller than a gross balance sheet. Stocks are dated
on the first day of the following month, so 2026-11-01 is the end of October.
"""
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, timedelta

from ..kvcache import cached
from ..net import SourceError, get_bytes

SOURCE = "Bank of Russia"
PAGE = "https://www.cbr.ru/eng/statistics/macro_itm/dkfs/"
URL = "https://www.cbr.ru/vfs/eng/statistics/credit_statistics/survey/survey_cb_e.xlsx"
TTL = 24 * 3600
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
# row label (start, lower case) -> field
ROWS = {"net foreign assets": "nfa", "claims on other depository": "odc", "net claims on general government": "govt",
        "claims on other sectors": "other", "monetary base": "base"}
ASSET_ROWS = ("nfa", "odc", "govt", "other")


def _cells(row, strings) -> dict[str, str]:
    out = {}
    for c in row.findall(f"{NS}c"):
        v = c.find(f"{NS}v")
        if v is None or v.text is None:
            continue
        col = re.match(r"[A-Z]+", c.get("r") or "")
        if col:
            out[col.group(0)] = strings[int(v.text)] if c.get("t") == "s" else v.text
    return out


def _month(serial: str) -> str | None:
    """'2026-10' from the Excel serial of 2026-11-01 (a stock dated on the first day is the end of the month before)."""
    try:
        d = date(1899, 12, 30) + timedelta(days=int(float(serial)))
    except (ValueError, OverflowError):
        return None
    return (d - timedelta(days=1)).strftime("%Y-%m")


def parse(blob: bytes) -> dict[str, dict[str, float]]:
    """{field: {month: billions of roubles}} of the first sheet ("Short Form"), plus "assets" (the computed proxy)."""
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
        strings = ["".join(t.text or "" for t in si.iter(f"{NS}t"))
                   for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(f"{NS}si")]
        sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as e:
        raise SourceError(SOURCE, "planilha da pesquisa monetária ilegível / unreadable monetary survey workbook") from e
    rows = [_cells(r, strings) for r in sheet.iter(f"{NS}row")]
    if not rows:
        raise SourceError(SOURCE, "planilha vazia / empty workbook")
    months = {col: _month(v) for col, v in rows[0].items() if col != "A"}
    out: dict[str, dict[str, float]] = {}
    for r in rows[1:]:
        label = str(r.get("A") or "").strip().lower()
        field = next((f for k, f in ROWS.items() if label.startswith(k)), None)
        if not field or field in out:
            continue
        series = {}
        for col, v in r.items():
            if col == "A" or not months.get(col):
                continue
            try:
                series[months[col]] = round(float(v) / 1000, 1)  # millions -> billions
            except ValueError:
                continue
        out[field] = series
    if any(f not in out for f in ASSET_ROWS):
        raise SourceError(SOURCE, "a pesquisa monetária mudou de formato / the monetary survey layout changed")
    common = set.intersection(*(set(out[f]) for f in ASSET_ROWS))
    out["assets"] = {m: round(sum(out[f][m] for f in ASSET_ROWS), 1) for m in sorted(common)}
    return out


def survey() -> tuple[dict, str, bool]:
    """(parse() result, ingested_at, stale)."""
    return cached("cbrt:cbr-survey", TTL, lambda: parse(get_bytes(
        URL, SOURCE, timeout=60, headers={"User-Agent": "Mozilla/5.0 (PersonalBB)"})))
