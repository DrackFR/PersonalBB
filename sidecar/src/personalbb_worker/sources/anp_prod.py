"""ANP E&P (Produção de Petróleo e Gás Natural): monthly working-interest oil & gas production by concessionaire.

Open data CSVs on gov.br/anp (separate from sources/anp.py which covers retail fuel prices):
  - Index page: https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos/fase-de-desenvolvimento-e-producao
  - Field -> concessionaire working interest (62 KB):
      .../informacoes-sobre-campos/extracao-campo-concessionarios.csv
      Columns: CODIGO_CAMPO,CAMPO,BACIA,AMBIENTE,ESTADO,RODADA,SITUACAO,RAZAO_SOCIAL/CONCESSIONARIO,CNPJ,PARTICIPACAO (%),OPERADOR
  - Offshore production by well (yearly CSV, ~2 MB/yr):
      .../arquivos-producao-de-petroleo-e-gas-natural-nacional/pm/producao-mar-YYYY.csv
  - Onshore production by well (quarterly CSV, ~2 MB/qtr):
      .../arquivos-producao-de-petroleo-e-gas-natural-nacional/pt/YYYY/producao_por_poco_terra_YYYY_Q_trim.csv
      Columns: [Ano],[Mês/Ano],[Estado],[Bacia],[Campo],[Poço],[Ambiente],[Instalação],
               [Produção de Óleo (m³)],[Produção de Condensado (m³)],
               [Produção de Gás Associado (Mm³)],[Produção de Gás Não Associado (Mm³)],...

Units (ANP convention, verified live on 2026-11-26):
  - Oil + condensate: m³/month -> 1 m³ = 6.28981 bbl -> divided by calendar days -> kbbl/d
  - Gas (associated + non-associated): Mm³ = 1,000 m³/month -> divided by days & 1000 -> MMm³/d
  - BOE: 1,000 m³ gas = 1 m³ oil equivalent = 6.28981 boe -> total kboe/d = ((oil_m3 + cond_m3) + gas_Mm3) * 6.28981 / days / 1000
"""

from __future__ import annotations

import calendar
import csv
import io
import re
import unicodedata
from collections import defaultdict
from datetime import date

from ..kvcache import cached
from ..net import SourceError, get_bytes

SOURCE = "ANP Produção"
BASE = ("https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos/arquivos/"
        "arquivos-fase-de-desenvolvimento-e-producao")
CONC_URL = f"{BASE}/informacoes-sobre-campos/extracao-campo-concessionarios.csv"
PAGE = "https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos/fase-de-desenvolvimento-e-producao"
TTL = 86400  # 24 h

BBL_PER_M3 = 6.28981  # ANP standard barrel conversion (also boe per 1,000 m³ = 1 Mm³ gas)

# Explicit reviewable CNPJ -> listed E&P producer mapping.
# Verified live against extracao-campo-concessionarios.csv on 2026-11-26.
PRODUCERS: dict[str, dict] = {
    "PETR4": {
        "name": "Petrobras (Petróleo Brasileiro S.A.)",
        "is_peer": False,
        "entities": [
            {"cnpj": "33000167000101", "name": "Petróleo Brasileiro S.A. - Petrobras"},
        ],
    },
    "PRIO3": {
        "name": "PRIO (PRIO Forte + PRIO Bravo + PRIO Tigris)",
        "is_peer": False,
        "entities": [
            {"cnpj": "08926302000105", "name": "PRIO Forte S.A."},
            {"cnpj": "03255266000173", "name": "PRIO Bravo Ltda."},
            {"cnpj": "06871406000126", "name": "PRIO Tigris S.A."},
        ],
    },
    "RECV3": {
        "name": "PetroReconcavo (PetroReconcavo + Recôncavo Energia SPE)",
        "is_peer": False,
        "entities": [
            {"cnpj": "03342704000130", "name": "PetroReconcavo S.A."},
            {"cnpj": "48700902000167", "name": "Recôncavo Energia SPE S.A."},
        ],
    },
    "BRAV3": {
        "name": "Brava Energia (Brava + 3R subsidiaries + Enauta)",
        "is_peer": False,
        "entities": [
            {"cnpj": "12091809000155", "name": "Brava Energia S.A."},
            {"cnpj": "44186763000144", "name": "3R Potiguar S.A."},
            {"cnpj": "23018639000108", "name": "3R Bahia S.A."},
            {"cnpj": "02857854000114", "name": "3R Petroleum Offshore S.A."},
            {"cnpj": "03605739000115", "name": "3R Pescada S.A."},
            {"cnpj": "09589793000109", "name": "Enauta Petróleo e Gás Ltda."},
        ],
    },
}

CNPJ_TO_PRODUCER: dict[str, str] = {
    e["cnpj"]: pid for pid, info in PRODUCERS.items() for e in info["entities"]
}


def _norm_field(name: str) -> str:
    s = unicodedata.normalize("NFKD", (name or "").strip())
    return "".join(c for c in s if not unicodedata.combining(c)).upper()


def _br_float(s: str) -> float:
    s = (s or "").strip().strip('"')
    if not s:
        return 0.0
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1", "replace")


def parse_concessionarios(raw: bytes) -> dict[str, dict[str, float]]:
    """Parse extracao-campo-concessionarios.csv -> {norm_field_name: {producer_id: wi_fraction (0..1)}}.

    When multiple subsidiaries of the same listed group share a field, their working interests add up (capped at 1.0).
    """
    text = _decode(raw)
    first = text.splitlines()[0] if text else ""
    delim = ";" if first.count(";") > first.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    header = [h.strip().strip('"').upper() for h in next(reader, [])]
    if "CAMPO" not in header or "CNPJ" not in header:
        raise SourceError(SOURCE, "extracao-campo-concessionarios.csv sem CAMPO/CNPJ")

    i_campo = header.index("CAMPO")
    i_cnpj = header.index("CNPJ")
    i_part = next((i for i, h in enumerate(header) if "PARTICIP" in h), None)
    top = max(i for i in (i_campo, i_cnpj, i_part) if i is not None)

    shares: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for row in reader:
        if len(row) <= top:
            continue
        cnpj = re.sub(r"\D", "", row[i_cnpj])
        pid = CNPJ_TO_PRODUCER.get(cnpj)
        if not pid:
            continue
        campo = _norm_field(row[i_campo])
        if not campo:
            continue
        pct = _br_float(row[i_part]) if i_part is not None else 100.0
        frac = max(0.0, min(1.0, pct / 100.0))
        if frac > 0:
            shares[campo][pid] = min(1.0, shares[campo][pid] + frac)
    return {k: dict(v) for k, v in shares.items()}


def parse_production_csv(raw: bytes) -> dict[str, dict[str, list[float]]]:
    """Parse one ANP offshore/onshore production-by-well CSV.

    Returns {ym ('YYYYMM'): {norm_field_name: [oil_plus_cond_m3, gas_mm3]}}.
    """
    text = _decode(raw)
    first = text.splitlines()[0] if text else ""
    delim = ";" if first.count(";") > first.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    raw_header = next(reader, [])
    header = [h.strip().strip("[]").strip().lower() for h in raw_header]

    i_ym = next((i for i, h in enumerate(header) if "mês/ano" in h or "mes/ano" in h), None)
    i_campo = next((i for i, h in enumerate(header) if h == "campo"), None)
    i_oil = next((i for i, h in enumerate(header) if "óleo" in h or "oleo" in h), None)
    i_cond = next((i for i, h in enumerate(header) if "condensado" in h), None)
    i_ga = next((i for i, h in enumerate(header) if "gás associado" in h or "gas associado" in h), None)
    i_gna = next((i for i, h in enumerate(header) if "não associado" in h or "nao associado" in h), None)

    if i_ym is None or i_campo is None or i_oil is None:
        raise SourceError(SOURCE, "CSV de produção ANP mudou: faltam colunas / ANP production CSV columns missing")

    top = max(i for i in (i_ym, i_campo, i_oil, i_cond, i_ga, i_gna) if i is not None)
    out: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))

    for row in reader:
        if len(row) <= top:
            continue
        ma = row[i_ym].strip().strip('"')
        if "/" not in ma:
            continue
        mm, yy = ma.split("/", 1)
        if not (mm.isdigit() and yy.isdigit() and len(yy) == 4):
            continue
        m_int = int(mm)
        if not (1 <= m_int <= 12):
            continue
        ym = f"{yy}{m_int:02d}"
        campo = _norm_field(row[i_campo])
        if not campo:
            continue
        oil = _br_float(row[i_oil]) + (_br_float(row[i_cond]) if i_cond is not None else 0.0)
        gas = (_br_float(row[i_ga]) if i_ga is not None else 0.0) + (_br_float(row[i_gna]) if i_gna is not None else 0.0)
        if oil == 0.0 and gas == 0.0:
            continue
        acc = out[ym][campo]
        acc[0] += oil
        acc[1] += gas
    return {ym: {c: v for c, v in fields.items()} for ym, fields in out.items()}


def aggregate(concessions: dict[str, dict[str, float]], parts: list[dict[str, dict[str, list[float]]]]) -> dict:
    """Combine monthly field production parts with working-interest table into daily rates per producer + Brazil total."""
    combined: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    for part in parts:
        for ym, fields in part.items():
            for campo, (oil, gas) in fields.items():
                acc = combined[ym][campo]
                acc[0] += oil
                acc[1] += gas

    if not combined:
        raise SourceError(SOURCE, "ANP sem dados de produção / ANP production empty")

    all_yms = sorted(combined)
    latest_ym = all_yms[-1]

    # ym -> producer -> [oil_m3, gas_mm3]
    prod_monthly: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    mkt_monthly: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])

    for ym in all_yms:
        for campo, (oil, gas) in combined[ym].items():
            mkt_monthly[ym][0] += oil
            mkt_monthly[ym][1] += gas
            holders = concessions.get(campo)
            if not holders:
                continue
            for pid, frac in holders.items():
                acc = prod_monthly[pid][ym]
                acc[0] += oil * frac
                acc[1] += gas * frac

    def _rates(ym: str, oil_m3: float, gas_mm3: float) -> tuple[float, float, float]:
        days = calendar.monthrange(int(ym[:4]), int(ym[4:6]))[1]
        oil_kbd = oil_m3 * BBL_PER_M3 / days / 1000.0
        gas_mmcmd = gas_mm3 / days / 1000.0
        total_kboed = (oil_m3 + gas_mm3) * BBL_PER_M3 / days / 1000.0
        return round(oil_kbd, 2), round(gas_mmcmd, 3), round(total_kboed, 2)

    groups_out: dict[str, dict] = {}
    for pid in PRODUCERS:
        pts = []
        for ym in all_yms:
            vals = prod_monthly.get(pid, {}).get(ym)
            if not vals or (vals[0] == 0.0 and vals[1] == 0.0):
                continue
            oil_kbd, gas_mmcmd, total_kboed = _rates(ym, vals[0], vals[1])
            _, _, mkt_kboed = _rates(ym, mkt_monthly[ym][0], mkt_monthly[ym][1])
            share = round(total_kboed / mkt_kboed * 100.0, 2) if mkt_kboed > 0 else None
            pts.append({
                "date": f"{ym[:4]}-{ym[4:6]}-01",
                "ym": ym,
                "oil_kbd": oil_kbd,
                "gas_mmcmd": gas_mmcmd,
                "total_kboed": total_kboed,
                "brazil_share": share,
            })
        groups_out[pid] = {"points": pts}

    mkt_pts = []
    for ym in all_yms:
        oil_kbd, gas_mmcmd, total_kboed = _rates(ym, mkt_monthly[ym][0], mkt_monthly[ym][1])
        mkt_pts.append({
            "date": f"{ym[:4]}-{ym[4:6]}-01",
            "ym": ym,
            "oil_kbd": oil_kbd,
            "gas_mmcmd": gas_mmcmd,
            "total_kboed": total_kboed,
        })

    return {
        "as_of": f"{latest_ym[:4]}-{latest_ym[4:6]}-01",
        "market": mkt_pts,
        "groups": groups_out,
    }


def _discover_csv_urls(min_year: int) -> list[str]:
    """Discover recent offshore (/pm/) and onshore (/pt/) production CSV URLs from ANP's FDP index page."""
    html = get_bytes(PAGE, SOURCE, timeout=30).decode("utf-8", "replace")
    links = list(dict.fromkeys(re.findall(r'href=["\']([^"\']+\.csv)["\']', html, re.I)))
    want_years = {str(y) for y in range(min_year, date.today().year + 1)}
    picked = []
    for url in links:
        if "/arquivos-producao-de-petroleo-e-gas-natural-nacional/" not in url:
            continue
        if "/pm/" not in url and "/pt/" not in url:
            continue
        if any(y in url for y in want_years):
            picked.append(url)
    return picked


def _fetch_live() -> dict:
    min_year = date.today().year - 2  # last 3 calendar years (e.g. 2024-2026)
    concessions = parse_concessionarios(get_bytes(CONC_URL, SOURCE, timeout=30))
    urls = _discover_csv_urls(min_year)
    if not urls:
        raise SourceError(SOURCE, "nenhum CSV de produção encontrado na página ANP / no production CSV links found")
    parts = []
    errors = []
    for url in urls:
        try:
            parts.append(parse_production_csv(get_bytes(url, SOURCE, timeout=60)))
        except SourceError as e:
            errors.append(f"{url.rsplit('/', 1)[-1]}: {e}")
    if not parts:
        raise SourceError(SOURCE, "; ".join(errors) or "falha ao baixar CSVs da ANP")
    out = aggregate(concessions, parts)
    out["files_loaded"] = len(parts)
    out["errors"] = errors
    return out


def load(refresh: bool = False) -> tuple[dict, str | None, bool]:
    """Cached monthly ANP E&P production KPIs: (data, ingested_at, stale)."""
    return cached("skpi:anp_prod:v1", 0 if refresh else TTL, _fetch_live)
