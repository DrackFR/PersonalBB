"""ANEEL SIGA: every generation project of Brazil (operating, under construction, not started), open data CSV, no key.

One 8 MB file, refreshed by ANEEL about once a month (column DatGeracaoConjuntoDados); read once and reduced to capacity
by technology x phase, by state and by operation year. MdaPotenciaOutorgadaKw is the granted power and
MdaPotenciaFiscalizadaKw the power ANEEL has inspected in operation, both with a decimal comma. Distributed generation
(rooftop) is not in SIGA. Checked live on 2026-11-25: 25 046 rows, UTF-8 (it was Latin-1 before: both are read).
"""

import csv
import io

from ..net import SourceError, get_bytes

SOURCE = "ANEEL"
URL = ("https://dadosabertos.aneel.gov.br/dataset/6d90b77c-c5f5-4d81-bdec-7bc619494bb9/resource/"
       "11ec447d-698d-4ab8-977f-b424d5deee6a/download/siga-empreendimentos-geracao.csv")
PAGE = "https://dadosabertos.aneel.gov.br/dataset/siga-sistema-de-informacoes-de-geracao-da-aneel"
TTL = 7 * 86400
COLUMNS = ("DatGeracaoConjuntoDados", "SigUFPrincipal", "SigTipoGeracao", "DscFaseUsina", "DscOrigemCombustivel",
           "DatEntradaOperacao", "MdaPotenciaOutorgadaKw", "MdaPotenciaFiscalizadaKw")
PHASES = {"operação": "operating", "construção": "building", "construção não iniciada": "not_started"}
TYPES = {"UHE": "hydro", "PCH": "small_hydro", "CGH": "small_hydro", "EOL": "wind", "UFV": "solar", "UTN": "nuclear"}


def number(s: str) -> float | None:
    """"1.400,00" / "3972,00" / ",00" -> float; None when empty or not a number."""
    s = (s or "").strip().replace(".", "").replace(",", ".")
    if not s:
        return None
    try:
        return float("0" + s if s.startswith(".") else s)
    except ValueError:
        return None


def tech(kind: str, origin: str) -> str:
    kind = kind.strip().upper()
    if kind == "UTE":
        return "biomass" if origin.strip().lower().startswith("biomassa") else "thermal"
    return TYPES.get(kind, "other")


def reduce(data: bytes) -> dict:
    """{date, rows, phases: {tech: {phase: [units, GW]}}, states: {uf: {phase: GW}}, years: {tech: {year: GW}}}: granted
    power, or the inspected power of a plant in operation when there is one."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    reader = csv.reader(io.StringIO(text), delimiter=";")
    header = [h.strip() for h in next(reader, [])]
    if any(c not in header for c in COLUMNS):
        raise SourceError(SOURCE, "formato do SIGA mudou: faltam colunas / SIGA format changed: missing columns")
    at = {c: header.index(c) for c in COLUMNS}
    phases: dict = {}
    states: dict = {}
    years: dict = {}
    day, n = None, 0
    for row in reader:
        if len(row) < len(header):
            continue
        ph = PHASES.get(row[at["DscFaseUsina"]].strip().lower())
        if ph is None:
            continue
        granted = number(row[at["MdaPotenciaOutorgadaKw"]])
        seen = number(row[at["MdaPotenciaFiscalizadaKw"]]) if ph == "operating" else None
        kw = seen if seen else granted
        if kw is None:
            continue
        day = day or row[at["DatGeracaoConjuntoDados"]].strip()[:10] or None
        n += 1
        gw = kw / 1e6
        k = tech(row[at["SigTipoGeracao"]], row[at["DscOrigemCombustivel"]])
        cell = phases.setdefault(k, {}).setdefault(ph, [0, 0.0])
        cell[0] += 1
        cell[1] += gw
        uf = row[at["SigUFPrincipal"]].strip()[:2].upper()
        if uf:
            st = states.setdefault(uf, {})
            st[ph] = st.get(ph, 0.0) + gw
        y = row[at["DatEntradaOperacao"]].strip()[:4]
        if ph == "operating" and y.isdigit():
            ys = years.setdefault(k, {})
            ys[y] = ys.get(y, 0.0) + gw
    if not n:
        raise SourceError(SOURCE, "SIGA sem usinas / SIGA without plants")
    return {"date": day, "rows": n, "phases": phases, "states": states, "years": years}


def fetch() -> dict:
    return reduce(get_bytes(URL, SOURCE, timeout=120))
