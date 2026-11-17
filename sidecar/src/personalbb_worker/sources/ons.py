"""ONS (Operador Nacional do Sistema Elétrico) daily electric load by subsystem, open data (no key).

File per year on ONS's public S3 bucket (dados.ons.org.br dataset "carga_energia_di"), layout checked against the live
2010 and 2026 files on 2026-11-02: `;`-separated, UTF-8, header
  id_subsistema;nom_subsistema;din_instante;val_cargaenergiamwmed
one row per subsystem (N, NE, S, SE = Sudeste/Centro-Oeste) and day (YYYY-MM-DD), the day's average load in MWmed
with a `.` decimal point. SIN (the interconnected system) is the sum of the four, only on days that have all four.

Past years are kept 30 days in the download cache, the current year 6 h (ONS adds the previous day each morning).
Fixtures mode serves a deterministic synthetic load (trend, yearly season, weekends) labelled FIXTURE.
"""

import csv
import io
import math
import random
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from .. import config, fixtures
from ..net import SourceError, cached_file

SOURCE = "ONS"
URL = "https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/carga_energia_di/CARGA_ENERGIA_{year}.csv"
PAGE = "https://dados.ons.org.br/dataset/carga-energia"
FIRST_YEAR = 2000
SUBSYSTEMS = {"SE": ("Sudeste/Centro-Oeste", "Southeast/Center-West"), "S": ("Sul", "South"),
              "NE": ("Nordeste", "Northeast"), "N": ("Norte", "North")}
SIN = "SIN"
COLUMNS = ("id_subsistema", "din_instante", "val_cargaenergiamwmed")
TTL_CURRENT = 6 * 3600
TTL_PAST = 30 * 86400


def parse(data: bytes) -> dict[str, dict[str, float]]:
    """{day: {subsystem: MWmed}} from one yearly file."""
    reader = csv.reader(io.StringIO(data.decode("utf-8-sig", "replace")), delimiter=";")
    header = [h.strip().lower() for h in next(reader, [])]
    if any(c not in header for c in COLUMNS):
        raise SourceError(SOURCE, "formato do arquivo de carga mudou: faltam colunas / load file format changed: missing columns")
    i_sub, i_day, i_val = (header.index(c) for c in COLUMNS)
    out: dict[str, dict[str, float]] = {}
    for row in reader:
        if len(row) <= max(i_sub, i_day, i_val):
            continue
        sub, day, val = row[i_sub].strip().upper(), row[i_day].strip()[:10], row[i_val].strip()
        if sub not in SUBSYSTEMS or not val:
            continue
        try:
            x = float(val.replace(",", "."))
            date.fromisoformat(day)
        except ValueError:
            raise SourceError(SOURCE, f"valor inválido no arquivo de carga: {day[:12]!r} {val[:20]!r} / invalid value in the load file: {day[:12]!r} {val[:20]!r}") from None
        if math.isfinite(x):
            out.setdefault(day, {})[sub] = x
    return out


@lru_cache(maxsize=32)
def _parsed(path: str, fetched_at: str) -> dict:
    return parse(Path(path).read_bytes())


def _year(y: int) -> tuple[dict, dict]:
    ttl = TTL_CURRENT if y >= date.today().year else TTL_PAST
    path, meta = cached_file(URL.format(year=y), SOURCE, f"carga_energia_{y}.csv", ttl)
    return _parsed(str(path), meta["fetched_at"]), meta


def table(by_day: dict[str, dict[str, float]]) -> dict:
    """Columns per subsystem plus SIN, ascending by day (a subsystem missing on a day is None there)."""
    days = sorted(by_day)
    out: dict = {"dates": days}
    for s in SUBSYSTEMS:
        out[s] = [by_day[d].get(s) for d in days]
    out[SIN] = [sum(by_day[d][s] for s in SUBSYSTEMS) if all(s in by_day[d] for s in SUBSYSTEMS) else None for d in days]
    return out


def synthetic(start: date, end: date) -> dict[str, dict[str, float]]:
    rng = random.Random(1999)
    base = {"SE": 38000.0, "S": 11000.0, "NE": 10500.0, "N": 6000.0}
    out, d = {}, start
    while d <= end:
        years = (d - date(2015, 1, 1)).days / 365.25
        season = math.cos(2 * math.pi * (d.timetuple().tm_yday - 30) / 365.25)
        weekend = 0.88 if d.weekday() == 6 else 0.94 if d.weekday() == 5 else 1.0
        out[d.isoformat()] = {s: round(b * (1 + 0.02 * years) * (1 + 0.05 * season) * weekend * (1 + rng.gauss(0, 0.015)), 3)
                              for s, b in base.items()}
        d += timedelta(days=1)
    return out


def load(years: int) -> dict:
    """Daily table for the last `years` calendar years (the current one included) plus provenance."""
    today = date.today()
    first = max(FIRST_YEAR, today.year - years)
    if config.MODE == "fixtures":
        return {**table(synthetic(date(first, 1, 1), today - timedelta(days=1))), "fixture": True,
                "meta": {"source": fixtures.SOURCE, "url": None, "fetched_at": None, "stale": False}}
    by_day: dict = {}
    fetched, stale = [], False
    for y in range(first, today.year + 1):
        try:
            rows, meta = _year(y)
        except SourceError:
            if y == today.year and today.month == 1:  # the new year's file appears a few days into January
                continue
            raise
        by_day.update(rows)
        fetched.append(meta["fetched_at"])
        stale = stale or bool(meta.get("stale"))
    if not by_day:
        raise SourceError(SOURCE, "arquivos de carga vazios / empty load files")
    return {**table(by_day), "fixture": False,
            "meta": {"source": SOURCE, "url": PAGE, "fetched_at": min(fetched), "stale": stale}}
