"""NEFIN-USP risk factors (nefin.com.br — Núcleo de Pesquisa em Economia Financeira da FEA-USP): daily market excess
return (Rm − Rf), size (SMB), value (HML), momentum (WML), illiquidity (IML) and the risk-free rate (Rf).

File: https://nefin.com.br/nefindata/risk-factors/nefin_factors.csv. Its layout was taken from the third-party PyPI
loader `nefin` 0.1.0 (not NEFIN's own; file list pinned 2026-09-14) — the data is NEFIN-USP's alone: a leading
unnamed row-number column, then Date (YYYY-MM-DD), Rm_minus_Rf, SMB, HML, WML, IML and Risk_Free — daily returns as
decimal fractions, from 2001-01-02. NEFIN updates the file at most weekly.

The raw file sits in the download cache (a stale copy is served while the site is down) and is parsed once per
download. Whatever shows these numbers must carry ATTRIBUTION. Fixtures mode serves a synthetic series in the same
shape, labelled FIXTURE.
"""

import csv
import io
import math
import random
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from .. import config, fixtures
from ..calendar_br import is_business_day
from ..net import SourceError, cached_file

SOURCE = "NEFIN-USP"
URL = "https://nefin.com.br/nefindata/risk-factors/nefin_factors.csv"
ATTRIBUTION = "Fonte: NEFIN-USP"
TTL = 86400
FACTORS = ("MKT", "SMB", "HML", "WML", "IML")
SERIES = FACTORS + ("RF",)
# Lower-cased header -> series id. NEFIN's own header first; the others are the nefin package's snake_case names.
HEADER = {"rm_minus_rf": "MKT", "smb": "SMB", "hml": "HML", "wml": "WML", "iml": "IML", "risk_free": "RF"}
FIRST_FIXTURE_DAY = date(2001, 1, 2)


def _number(s: str) -> float | None:
    s = (s or "").strip().strip('"')
    if not s or s.upper() in ("NA", "NAN", "NULL", "-"):
        return None
    try:
        x = float(s.replace(",", ".")) if s.count(",") == 1 and "." not in s else float(s)
    except ValueError:
        raise SourceError(SOURCE, f"valor não numérico no arquivo de fatores: {s[:20]!r} / non-numeric value in the factors file: {s[:20]!r}") from None
    return x if math.isfinite(x) else None


def _day(s: str) -> str:
    s = (s or "").strip().strip('"')
    try:
        if "/" in s:
            d, m, y = s.split("/")
            return date(int(y), int(m), int(d)).isoformat()
        return date.fromisoformat(s[:10]).isoformat()
    except ValueError:
        raise SourceError(SOURCE, f"data inválida no arquivo de fatores: {s[:20]!r} / invalid date in the factors file: {s[:20]!r}") from None


def parse(data: bytes) -> dict:
    """{"dates": [...], "MKT": [...], …, "RF": [...]} sorted by date (a repeated date keeps its last row)."""
    text = data.decode("utf-8-sig", "replace")
    first = text.split("\n", 1)[0]
    reader = csv.reader(io.StringIO(text), delimiter=";" if first.count(";") > first.count(",") else ",")
    header = [h.strip().strip('"').lower() for h in next(reader, [])]
    if "date" not in header:
        raise SourceError(SOURCE, "formato do arquivo de fatores mudou: sem a coluna Date / factors file format changed: no Date column")
    cols = {HEADER[h]: i for i, h in enumerate(header) if h in HEADER}
    missing = [s for s in SERIES if s not in cols]
    if missing:
        raise SourceError(SOURCE, f"formato do arquivo de fatores mudou: faltam {', '.join(missing)} / factors file format changed: missing {', '.join(missing)}")
    i_date = header.index("date")
    by_day: dict[str, list[float | None]] = {}
    for row in reader:
        if len(row) <= max(i_date, *cols.values()) or not row[i_date].strip():
            continue
        by_day[_day(row[i_date])] = [_number(row[cols[s]]) for s in SERIES]
    if not by_day:
        raise SourceError(SOURCE, "arquivo de fatores vazio / empty factors file")
    dates = sorted(by_day)
    out = {"dates": dates, **{s: [by_day[d][k] for d in dates] for k, s in enumerate(SERIES)}}
    rf = sorted(abs(x) for x in out["RF"] if x is not None)
    if rf and rf[len(rf) // 2] > 0.005:  # a daily rate above 0.5% means percent units, not fractions: refuse to guess
        raise SourceError(SOURCE, "escala inesperada no arquivo de fatores (esperava frações diárias) / unexpected scale in the factors file (expected daily fractions)")
    return out


@lru_cache(maxsize=2)
def _parsed(path: str, fetched_at: str) -> dict:
    return parse(Path(path).read_bytes())


def synthetic(today: date | None = None) -> dict:
    """Deterministic FIXTURE series in NEFIN's shape (business days from 2001-01-02 to today)."""
    rng = random.Random(2001)
    vols = {"MKT": 0.014, "SMB": 0.006, "HML": 0.006, "WML": 0.007, "IML": 0.005}
    drift = {"MKT": 0.0002, "SMB": -0.00005, "HML": 0.0001, "WML": 0.0003, "IML": 0.00008}
    out: dict = {"dates": [], **{s: [] for s in SERIES}}
    d, end = FIRST_FIXTURE_DAY, today or date.today()
    while d <= end:
        if is_business_day(d):
            out["dates"].append(d.isoformat())
            mkt = rng.gauss(drift["MKT"], vols["MKT"])
            for f in FACTORS:
                beta = {"SMB": 0.15, "HML": -0.1, "WML": -0.2, "IML": 0.1}.get(f, 1.0)
                x = mkt if f == "MKT" else beta * mkt + rng.gauss(drift[f], vols[f])
                out[f].append(round(x, 8))
            out["RF"].append(round((1 + 0.10 + 0.04 * math.sin(d.toordinal() / 900)) ** (1 / 252) - 1, 8))
        d += timedelta(days=1)
    return out


def factors() -> dict:
    """The daily table plus provenance: meta {source, url, fetched_at, stale}, fixture flag and attribution."""
    if config.MODE == "fixtures":
        return {**synthetic(), "meta": {"source": fixtures.SOURCE, "url": None, "fetched_at": None, "stale": False},
                "fixture": True, "attribution": f"{fixtures.SOURCE} — no formato do NEFIN-USP"}
    path, meta = cached_file(URL, SOURCE, "nefin_factors.csv", TTL)
    return {**_parsed(str(path), meta["fetched_at"]),
            "meta": {"source": SOURCE, "url": URL, "fetched_at": meta["fetched_at"], "stale": bool(meta.get("stale"))},
            "fixture": False, "attribution": ATTRIBUTION}
