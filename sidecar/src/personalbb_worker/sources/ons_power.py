"""ONS open data (no key) beyond the load of ons.py: reservoirs, marginal cost, hourly balance and renewable curtailment.

Files of the public S3 bucket, `;`-separated UTF-8 with a `.` decimal point, checked live on 2026-11-25:
- EAR (stored hydro energy) EAR_DIARIO_SUBSISTEMA_{year}.csv: per day and subsystem, the maximum and the verified MWmonth
  and the percentage. SIN = sum of the verified / sum of the maximum, only on days with the four subsystems.
- CMO (marginal cost of operation, weekly) CMO_SEMANAL_{year}.csv: R$/MWh per week and subsystem.
- Balance BALANCO_ENERGIA_SUBSISTEMA_{year}.csv (4 MB): hourly MWmed of hydro, thermal (nuclear included), wind, solar,
  load and interchange, per subsystem and SIN; reduced to daily averages of days with at least MIN_HOURS hours.
- Curtailment RESTRICAO_COFF_EOLICA_{Y}_{MM}.csv and ...FOTOVOLTAICA... (44 + 22 MB a month): one row per plant and half
  hour with the energy not generated because of an ONS order (val_geracaonaorealizadaapurada, MWmed of the half hour) and
  the reason: REL = external unavailability, CNF = reliability (grid), ENE = energy (no demand for it). Reduced to GWh by
  day x reason and by state; the file itself is not kept. The current month is provisional until ONS closes it.
"""

import csv
import io
import math
from datetime import date
from functools import lru_cache
from pathlib import Path

from ..net import SourceError, cached_file, get_bytes

SOURCE = "ONS"
BASE = "https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/"
EAR = BASE + "ear_subsistema_di/EAR_DIARIO_SUBSISTEMA_{year}.csv"
CMO = BASE + "cmo_se/CMO_SEMANAL_{year}.csv"
BALANCE = BASE + "balanco_energia_subsistema_ho/BALANCO_ENERGIA_SUBSISTEMA_{year}.csv"
CURTAIL = {"wind": BASE + "restricao_coff_eolica_tm/RESTRICAO_COFF_EOLICA_{y}_{m:02d}.csv",
           "solar": BASE + "restricao_coff_fotovoltaica_tm/RESTRICAO_COFF_FOTOVOLTAICA_{y}_{m:02d}.csv"}
PAGES = {"ear": "https://dados.ons.org.br/dataset/ear-diario-por-subsistema",
         "cmo": "https://dados.ons.org.br/dataset/cmo-semanal",
         "mix": "https://dados.ons.org.br/dataset/balanco-energia-subsistema",
         "curtailment": "https://dados.ons.org.br/dataset/restricao_coff_eolica_usi"}
SUBS = ("SE", "S", "NE", "N")
SIN = "SIN"
MIX = ("hydro", "thermal", "wind", "solar", "load")
REASONS = ("REL", "CNF", "ENE")
TTL_CURRENT = 6 * 3600
TTL_PAST = 30 * 86400
MIN_HOURS = 20


def _rows(data: bytes, need: tuple[str, ...], what: str):
    reader = csv.reader(io.TextIOWrapper(io.BytesIO(data), encoding="utf-8-sig", errors="replace", newline=""), delimiter=";")
    header = [h.strip().lower() for h in next(reader, [])]
    if any(c not in header for c in need):
        raise SourceError(SOURCE, f"formato do arquivo {what} mudou: faltam colunas / {what} file format changed: missing columns")
    idx = [header.index(c) for c in need]
    top = max(idx)
    for row in reader:
        if len(row) > top:
            yield [row[i].strip() for i in idx]


def _f(s: str) -> float | None:
    if not s:
        return None
    try:
        x = float(s.replace(",", "."))
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def parse_ear(data: bytes) -> dict[str, dict[str, float]]:
    """{day: {subsystem and SIN: % of the maximum}}."""
    raw: dict[str, dict[str, tuple[float, float, float]]] = {}
    for sub, day, mx, ver, p in _rows(data, ("id_subsistema", "ear_data", "ear_max_subsistema", "ear_verif_subsistema_mwmes",
                                             "ear_verif_subsistema_percentual"), "EAR"):
        a, b, c = _f(mx), _f(ver), _f(p)
        if sub in SUBS and a and b is not None and c is not None:
            raw.setdefault(day[:10], {})[sub] = (a, b, c)
    out = {}
    for day, d in raw.items():
        out[day] = {s: v[2] for s, v in d.items()}
        if all(s in d for s in SUBS):
            out[day][SIN] = round(100 * sum(v[1] for v in d.values()) / sum(v[0] for v in d.values()), 4)
    return out


def parse_cmo(data: bytes) -> dict[str, dict[str, float]]:
    """{week's reference day: {subsystem: R$/MWh}}."""
    out: dict[str, dict[str, float]] = {}
    for sub, day, v in _rows(data, ("id_subsistema", "din_instante", "val_cmomediasemanal"), "CMO"):
        x = _f(v)
        if sub in SUBS and x is not None:
            out.setdefault(day[:10], {})[sub] = x
    return out


def parse_balance(data: bytes) -> dict[str, dict[str, list[float | None]]]:
    """{subsystem and SIN: {day: daily average MWmed of each MIX column}}; a day with fewer than MIN_HOURS hours is
    dropped (the last one is usually partial)."""
    acc: dict[str, dict[str, list]] = {}
    for sub, t, *vals in _rows(data, ("id_subsistema", "din_instante", "val_gerhidraulica", "val_gertermica", "val_gereolica",
                                      "val_gersolar", "val_carga"), "balanço / balance"):
        if sub not in SUBS and sub != SIN:
            continue
        cell = acc.setdefault(sub, {}).setdefault(t[:10], [0, [0.0] * len(MIX), [0] * len(MIX)])
        cell[0] += 1
        for i, v in enumerate(vals):
            x = _f(v)
            if x is not None:
                cell[1][i] += x
                cell[2][i] += 1
    return {s: {d: [round(sums[i] / cnt[i], 2) if cnt[i] >= MIN_HOURS else None for i in range(len(MIX))]
                for d, (n, sums, cnt) in days.items() if n >= MIN_HOURS} for s, days in acc.items()}


def reduce_curtailment(data: bytes) -> dict:
    """{days: {day: {reason: GWh}}, states: {uf: GWh}, generated: GWh, cut: GWh} of one month's file. Each row is half
    an hour, so GWh = MWmed x 0.5 / 1000."""
    days: dict[str, dict[str, float]] = {}
    states: dict[str, float] = {}
    generated = cut = 0.0
    for uf, t, gen, reason, lost in _rows(data, ("id_estado", "din_instante", "val_geracao", "cod_razaorestricao",
                                                 "val_geracaonaorealizadaapurada"), "de restrição / curtailment"):
        g = _f(gen)
        if g is not None:
            generated += g / 2000
        x = _f(lost)
        day = days.setdefault(t[:10], {})
        if x is None or x <= 0:
            continue
        e = x / 2000
        r = reason if reason in REASONS else "OTHER"
        day[r] = day.get(r, 0.0) + e
        states[uf] = states.get(uf, 0.0) + e
        cut += e
    if not days:
        raise SourceError(SOURCE, "arquivo de restrição vazio / empty curtailment file")
    return {"days": {d: {r: round(v, 4) for r, v in x.items()} for d, x in sorted(days.items())},
            "states": {u: round(v, 4) for u, v in states.items()}, "generated": round(generated, 3), "cut": round(cut, 3)}


@lru_cache(maxsize=24)
def _parsed(kind: str, path: str, fetched_at: str) -> dict:
    return {"ear": parse_ear, "cmo": parse_cmo, "mix": parse_balance}[kind](Path(path).read_bytes())


def years(kind: str, n: int) -> tuple[list[dict], dict]:
    """([parsed year...], meta) of the last n calendar years. January without the new year's file is accepted."""
    tpl = {"ear": EAR, "cmo": CMO, "mix": BALANCE}[kind]
    today = date.today()
    out, fetched, stale = [], [], False
    for y in range(today.year - n + 1, today.year + 1):
        try:
            path, meta = cached_file(tpl.format(year=y), SOURCE, f"{kind}_{y}.csv", TTL_CURRENT if y == today.year else TTL_PAST)
        except SourceError:
            if y == today.year and today.month == 1:
                continue
            raise
        out.append(_parsed(kind, str(path), meta["fetched_at"]))
        fetched.append(meta["fetched_at"])
        stale = stale or bool(meta.get("stale"))
    if not out:
        raise SourceError(SOURCE, "nenhum arquivo do ONS / no ONS file")
    return out, {"source": SOURCE, "url": PAGES[kind], "fetched_at": min(fetched), "stale": stale}


def merged(kind: str, n: int) -> tuple[dict, dict]:
    """Table {day: {sub: value}} of the last n years (EAR and CMO)."""
    parts, meta = years(kind, n)
    out: dict = {}
    for p in parts:
        out.update(p)
    return dict(sorted(out.items())), meta


def balance(n: int) -> tuple[dict, dict]:
    """{sub: {day: [hydro, thermal, wind, solar, load]}} of the last n years."""
    parts, meta = years("mix", n)
    out: dict = {}
    for p in parts:
        for s, days in p.items():
            out.setdefault(s, {}).update(days)
    return {s: dict(sorted(d.items())) for s, d in out.items()}, meta


def curtailment_month(y: int, m: int) -> dict:
    """Both technologies of one month, reduced (downloads about 65 MB: call it in the background)."""
    return {k: reduce_curtailment(get_bytes(tpl.format(y=y, m=m), SOURCE, timeout=180)) for k, tpl in CURTAIL.items()}
