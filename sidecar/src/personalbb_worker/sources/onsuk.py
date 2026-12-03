"""Office for National Statistics (UK) — consumer price indices dataset MM23 as one CSV (keyless).

https://www.ons.gov.uk/file?uri=/economy/inflationandpriceindices/datasets/consumerpriceindices/current/mm23.csv
≈ 23 MB, ≈ 4 050 series (one column per CDID), refreshed on each CPI release (monthly, mid-month). Rows: "Title",
"CDID", metadata rows, then periods "YYYY", "YYYY Qn", "YYYY MON". The ONS publishes official contributions of each
division to the CPI/CPIH annual and monthly rates (plus a "rounding effect" series), so no calculation is needed:
checked live 2026-12-03, the contributions plus the rounding effect equal the published rate (D7G7) exactly.
Reuse: Open Government Licence v3.0 (attribution). Not to be confused with sources/ons.py (Brazil's power operator).
"""

import csv
import io

from ..net import SourceError, cached_file

SOURCE = "ONS UK"
URL = "https://www.ons.gov.uk/file?uri=/economy/inflationandpriceindices/datasets/consumerpriceindices/current/mm23.csv"
TTL = 12 * 3600
MONTHS = {m: i + 1 for i, m in enumerate(("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"))}
_mem: dict = {}


def parse(text: str, cdids: list[str]) -> dict:
    """→ {cdid: {"title", "unit", "release", "monthly": {YYYY-MM-01: v}, "annual": {YYYY: v}}} for the CDIDs found."""
    rows = csv.reader(io.StringIO(text))
    titles = next(rows, None)
    codes = next(rows, None)
    if not titles or not codes or codes[0].strip().upper() != "CDID":
        raise SourceError(SOURCE, "mm23.csv sem linha CDID / mm23.csv without the CDID row")
    col = {c.strip().upper(): i for i, c in enumerate(codes) if i > 0}
    want = {c: col[c] for c in cdids if c in col}
    out = {c: {"title": titles[i].strip() if i < len(titles) else c, "unit": "", "release": None, "monthly": {},
               "annual": {}} for c, i in want.items()}
    for r in rows:
        if not r:
            continue
        k = r[0].strip()
        if k in ("Unit", "Release Date"):
            for c, i in want.items():
                out[c]["unit" if k == "Unit" else "release"] = r[i].strip() if i < len(r) else ""
            continue
        parts = k.split()
        if not parts or not parts[0].isdigit() or len(parts[0]) != 4:
            continue
        if len(parts) == 1:
            bucket, key = "annual", parts[0]
        elif len(parts) == 2 and parts[1].upper() in MONTHS:
            bucket, key = "monthly", f"{parts[0]}-{MONTHS[parts[1].upper()]:02d}-01"
        else:
            continue  # quarters
        for c, i in want.items():
            v = r[i].strip() if i < len(r) else ""
            if v not in ("", ".", "x", "..", "[x]"):
                try:
                    out[c][bucket][key] = float(v)
                except ValueError:
                    pass
    return out


def series(cdids: list[str]) -> tuple[dict, dict]:
    """The requested CDIDs from the cached mm23.csv; (data, meta with fetched_at and stale)."""
    path, meta = cached_file(URL, SOURCE, "mm23.csv", TTL)
    key = (tuple(sorted(cdids)), meta.get("fetched_epoch"))
    hit = _mem.get(key)
    if hit is None:
        data = parse(path.read_bytes().decode("utf-8", "replace"), [c.upper() for c in cdids])
        if not data:
            raise SourceError(SOURCE, "mm23.csv sem as séries pedidas / mm23.csv without the requested series")
        if len(_mem) >= 4:
            _mem.clear()
        _mem[key] = hit = data
    return hit, meta


def test() -> str:
    d, _ = series(["D7G7"])
    m = d["D7G7"]["monthly"]
    last = max(m)
    return f"CPI Reino Unido {last[:7]}: {m[last]} % a/a"
