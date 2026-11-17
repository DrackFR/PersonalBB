"""ANP retail fuel prices (Levantamento de Preços de Combustíveis), open data files — there is no API.

History: one file per semester, "Série Histórica de Preços de Combustíveis e de GLP", automotive fuels ("ca"):
  …/shpc/dsas/ca/ca-YYYY-0S.csv  up to 2021, then zipped: ca-YYYY-0S.zip (2022-1 is precos-semestrais-ca.zip)
Recent weeks: …/shpc/qus/ultimas-4-semanas-gasolina-etanol.csv and ultimas-4-semanas-diesel-gnv.csv.
Each file is `;`-separated, one row per station and product collected, with (among others) the columns
  Regiao - Sigla; Estado - Sigla; …; Produto; Data da Coleta (DD/MM/AAAA); Valor de Venda (R$, decimal comma); …
Older files are Latin-1, newer UTF-8: both are read. A zip may hold one or both semesters: every CSV inside is read.

A semester file has ~500 thousand rows, so each file is reduced once per download to weekly averages per product and
state — the survey runs Sunday to Saturday, so a week is keyed by its Sunday — and that reduction is what is cached.
Past semesters are kept 60 days, the current one and the 4-week files 1 day. Fixtures mode is synthetic (FIXTURE).
"""

import csv
import io
import math
import random
import zipfile
from datetime import date, timedelta
from pathlib import Path

from .. import config, fixtures
from ..kvcache import cached
from ..net import SourceError, cached_file

SOURCE = "ANP"
BASE = "https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos/arquivos/shpc"
PAGE = "https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos/serie-historica-de-precos-de-combustiveis"
RECENT = ("ultimas-4-semanas-gasolina-etanol.csv", "ultimas-4-semanas-diesel-gnv.csv")
FIRST_YEAR = 2004
TTL_RECENT = 86400
TTL_PAST = 60 * 86400
BR = "BR"
UFS = ("AC", "AL", "AM", "AP", "BA", "CE", "DF", "ES", "GO", "MA", "MG", "MS", "MT", "PA", "PB", "PE", "PI", "PR", "RJ",
       "RN", "RO", "RR", "RS", "SC", "SE", "SP", "TO")
PRODUCTS = {
    "GASOLINA": ("Gasolina comum", "Gasoline"), "GASOLINA ADITIVADA": ("Gasolina aditivada", "Premium gasoline"),
    "ETANOL": ("Etanol hidratado", "Hydrous ethanol"), "DIESEL": ("Diesel", "Diesel"),
    "DIESEL S10": ("Diesel S10", "Diesel S10"), "GNV": ("GNV", "CNG"),
}
COLUMNS = {"estado - sigla": "uf", "produto": "product", "data da coleta": "day", "valor de venda": "price"}


def semester_url(year: int, half: int) -> str:
    if year < 2022:
        return f"{BASE}/dsas/ca/ca-{year}-0{half}.csv"
    if (year, half) == (2022, 1):
        return f"{BASE}/dsas/ca/precos-semestrais-ca.zip"
    return f"{BASE}/dsas/ca/ca-{year}-0{half}.zip"


def week_of(d: date) -> str:
    """The Sunday that starts the ANP survey week holding `d`."""
    return (d - timedelta(days=(d.weekday() + 1) % 7)).isoformat()


def _texts(data: bytes):
    """Decoded CSV text(s): the file itself, or every .csv inside a zip."""
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = [n for n in z.namelist() if n.lower().endswith(".csv")]
            if not names:
                raise SourceError(SOURCE, "arquivo zip sem CSV / zip file has no CSV")
            for n in names:
                yield _decode(z.read(n))
    else:
        yield _decode(data)


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _price(s: str) -> float | None:
    s = s.strip().replace(".", "").replace(",", ".") if "," in s else s.strip()
    try:
        x = float(s)
    except ValueError:
        return None
    return x if math.isfinite(x) and x > 0 else None


def reduce(data: bytes) -> dict[str, dict[str, dict[str, list[float]]]]:
    """{product: {week Sunday: {UF or BR: [sum of prices, count]}}} from one ANP file."""
    out: dict = {}
    for text in _texts(data):
        reader = csv.reader(io.StringIO(text), delimiter=";")
        header = [h.strip().lower() for h in next(reader, [])]
        idx = {COLUMNS[h]: i for i, h in enumerate(header) if h in COLUMNS}
        if len(idx) < len(COLUMNS):
            raise SourceError(SOURCE, "formato do arquivo de preços mudou: faltam colunas / price file format changed: columns missing")
        top = max(idx.values())
        for row in reader:
            if len(row) <= top:
                continue
            product = row[idx["product"]].strip().upper()
            price = _price(row[idx["price"]])
            if product not in PRODUCTS or price is None:
                continue
            try:
                dd, mm, yy = row[idx["day"]].strip().split("/")
                week = week_of(date(int(yy), int(mm), int(dd)))
            except ValueError:
                continue
            cells = out.setdefault(product, {}).setdefault(week, {})
            for k in (BR, row[idx["uf"]].strip().upper()):
                acc = cells.setdefault(k, [0.0, 0])
                acc[0] += price
                acc[1] += 1
    return out


def _file(url: str, name: str, ttl: float) -> tuple[dict, dict]:
    path, meta = cached_file(url, SOURCE, name, ttl)
    data, _, _ = cached(f"anp:{name}:{meta['fetched_at']}", ttl, lambda: reduce(Path(path).read_bytes()))
    return data, meta


def merge(semesters: list[dict], recent: list[dict]) -> dict:
    """Semester files add up (a week can straddle two semesters); the 4-week files then replace their weeks wholesale,
    since they restate the latest weeks the newest semester file may also hold."""
    out: dict = {}
    for part in semesters:
        for product, weeks in part.items():
            for week, cells in weeks.items():
                mine = out.setdefault(product, {}).setdefault(week, {})
                for k, (total, n) in cells.items():
                    acc = mine.setdefault(k, [0.0, 0])
                    acc[0] += total
                    acc[1] += n
    for part in recent:
        for product, weeks in part.items():
            out.setdefault(product, {}).update(weeks)
    return out


def synthetic(start: date, end: date) -> dict:
    rng = random.Random(2004)
    level = {"GASOLINA": 5.6, "GASOLINA ADITIVADA": 5.8, "ETANOL": 3.9, "DIESEL": 5.9, "DIESEL S10": 6.0, "GNV": 4.6}
    out: dict = {}
    d = date.fromisoformat(week_of(start))
    while d <= end:
        for p in PRODUCTS:
            level[p] *= math.exp(rng.gauss(0.0005, 0.008))
            out.setdefault(p, {})[d.isoformat()] = {k: [round(level[p] * (1 + (0.04 * (i % 5 - 2) if k != BR else 0)), 3), 1]
                                                    for i, k in enumerate((BR, *UFS))}
        d += timedelta(days=7)
    return out


def weekly(years: int) -> dict:
    """Weekly reduction of the last `years` years of semester files plus the 4-week files, with provenance."""
    today = date.today()
    first = max(FIRST_YEAR, today.year - years)
    if config.MODE == "fixtures":
        return {"cells": synthetic(date(first, 1, 1), today), "fixture": True, "errors": [],
                "meta": {"source": fixtures.SOURCE, "url": None, "fetched_at": None, "stale": False}}
    semesters, recent, fetched, stale, errors = [], [], [], False, []
    current = (today.year, 1 if today.month <= 6 else 2)
    for y in range(first, today.year + 1):
        for h in (1, 2):
            if (y, h) > current:
                break
            try:
                data, meta = _file(semester_url(y, h), f"ca-{y}-0{h}", TTL_RECENT if (y, h) == current else TTL_PAST)
            except SourceError as e:
                errors.append(f"{y}-{h}: {e}")  # the running semester's file only appears when it closes
                continue
            semesters.append(data)
            fetched.append(meta["fetched_at"])
            stale = stale or bool(meta.get("stale"))
    for name in RECENT:
        try:
            data, meta = _file(f"{BASE}/qus/{name}", name, TTL_RECENT)
        except SourceError as e:
            errors.append(f"{name}: {e}")
            continue
        recent.append(data)
        fetched.append(meta["fetched_at"])
        stale = stale or bool(meta.get("stale"))
    if not semesters and not recent:
        raise SourceError(SOURCE, "nenhum arquivo de preços disponível / no price file available")
    return {"cells": merge(semesters, recent), "fixture": False, "errors": errors,
            "meta": {"source": SOURCE, "url": PAGE, "fetched_at": min(fetched), "stale": stale}}
