"""Kenneth French Data Library factor returns, preserved in source percentage units."""

import calendar
import csv
from datetime import date
from functools import lru_cache
import io
import math
import random
import zipfile

from .. import config, net

SOURCE = "Kenneth R. French Data Library"
BASE = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
TTL = 86400
FILES = {
    ("US", "D", "3F"): "F-F_Research_Data_Factors_daily",
    ("US", "M", "3F"): "F-F_Research_Data_Factors",
    ("US", "D", "5F"): "F-F_Research_Data_5_Factors_2x3_daily",
    ("US", "M", "5F"): "F-F_Research_Data_5_Factors_2x3",
    ("US", "D", "MOM"): "F-F_Momentum_Factor_daily",
    ("US", "M", "MOM"): "F-F_Momentum_Factor",
    ("DEV", "D", "3F"): "Developed_3_Factors_Daily",
    ("DEV", "D", "5F"): "Developed_5_Factors_Daily",
    ("DEV", "D", "MOM"): "Developed_Mom_Factor_Daily",
    ("EM", "M", "5F"): "Emerging_5_Factors",
    ("EM", "M", "MOM"): "Emerging_MOM_Factor",
}
FACTORS = {
    "3F": ("MKT", "SMB", "HML", "RF"),
    "5F": ("MKT", "SMB", "HML", "RMW", "CMA", "RF"),
    "MOM": ("MOM",),
}
ALIASES = {"RM-RF": "MKT", "MKT-RF": "MKT", "WML": "MOM"}
MISSING = {-99.99, -999.0}


def _obs_date(raw, freq):
    width = 8 if freq == "D" else 6
    if len(raw) != width or not raw.isascii() or not raw.isdecimal():
        return None
    year, month = int(raw[:4]), int(raw[4:6])
    try:
        day = int(raw[6:8]) if freq == "D" else calendar.monthrange(year, month)[1]
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def parse_zip(path, freq: str, model: str) -> dict:
    expected = FACTORS[model]
    try:
        with zipfile.ZipFile(path) as archive:
            members = [n for n in archive.namelist() if n.lower().endswith(".csv")]
            if len(members) != 1:
                raise ValueError("expected a single CSV")
            with archive.open(members[0]) as member:
                reader = csv.reader(io.TextIOWrapper(member, encoding="latin-1"))
                rows = _parse_rows(reader, freq, expected)
    except (OSError, zipfile.BadZipFile, ValueError) as exc:
        raise net.SourceError(SOURCE, f"arquivo de fatores inválido / invalid factors file ({exc})") from exc
    if not rows:
        raise net.SourceError(SOURCE, "arquivo de fatores vazio / empty factors file")
    return {"factors": list(expected), "rows": [rows[key] for key in sorted(rows)]}


def _parse_rows(reader, freq, expected):
    columns, rows = {}, {}
    for raw in reader:
        if not raw:
            continue
        cells = [v.strip().upper() for v in raw]
        names = {ALIASES.get(name, name): i for i, name in enumerate(cells)}
        if not columns and all(f in names for f in expected):
            columns = {f: names[f] for f in expected}
            continue
        day = _obs_date(cells[0], freq)
        if not columns or not day:
            if rows:  # The first dated block ends before annual summaries and footnotes.
                break
            continue
        row = {"date": day}
        for factor, i in columns.items():
            value = float(cells[i]) if i < len(cells) and cells[i] else None
            row[factor] = value if value is not None and math.isfinite(value) and value not in MISSING else None
        rows[day] = row
    return rows


@lru_cache(maxsize=len(FILES))
def _read(path, fetched_at, freq, model):
    return parse_zip(path, freq, model)


def series(region: str, freq: str, model: str) -> dict:
    file = FILES.get((region, freq, model))
    if not file:
        raise ValueError("série Fama–French indisponível / unsupported Fama–French series")
    url = f"{BASE}{file}_CSV.zip"
    if config.MODE == "fixtures":
        from . import nefin
        dates = nefin.synthetic()["dates"]
        keys = FACTORS[model]
        rngs = {f: random.Random(f"{region}-{f}") for f in keys}
        rows = [{"date": d, **{f: rngs[f].gauss(0, 0.8) if f != "RF" else 0.02 for f in keys}}
                for d in dates]
        if freq == "M":
            monthly = {}
            for row in rows:
                day = _obs_date(row["date"][:7].replace("-", ""), "M")
                monthly[day] = {**row, "date": day}
            rows = list(monthly.values())
        return {"factors": list(keys), "rows": rows, "source": "PersonalBB fixtures", "url": None,
                "region": region, "frequency": freq, "model": model, "unit": "percent", "stale": False}
    path, meta = net.cached_file(url, SOURCE, f"{file}.zip", TTL)
    return {**_read(path, meta["fetched_at"], freq, model), "source": SOURCE, "url": url,
            "region": region, "frequency": freq, "model": model, "unit": "percent",
            "ingested_at": meta["fetched_at"], "stale": bool(meta.get("stale"))}
