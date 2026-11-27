"""CONAB (Companhia Nacional de Abastecimento): Brazilian grain crop estimates (safras) by crop and crop-year.

Open data file:
  https://portaldeinformacoes.conab.gov.br/downloads/arquivos/SerieHistoricaGraos.txt (~2.7 MB, UTF-8, `;`-separated)

Checked live on 2026-11-26: 28,447 rows, 18 crops (`SOJA`, `MILHO`, `ALGODAO EM PLUMA`, `TRIGO`, `ARROZ`, `FEIJAO`, ...),
crop years `1976/77` through `2025/26`.
Columns: ano_agricola;dsc_safra_previsao;uf;produto;id_produto;area_plantada_mil_ha;producao_mil_t;produtividade_mil_ha_mil_t
Provides Brazil macro crop-volume / area / yield context for listed Brazilian agribusiness equities (SLCE3, AGRO3, TTEN3, SMTO3).
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict

from ..kvcache import cached
from ..net import SourceError, get_bytes

SOURCE = "CONAB Safras"
URL = "https://portaldeinformacoes.conab.gov.br/downloads/arquivos/SerieHistoricaGraos.txt"
PAGE = "https://www.gov.br/conab/pt-br/atuacao/informacoes-agropecuarias/safras/series-historicas"
TTL = 7 * 86400  # 7 days (CONAB publishes monthly crop surveys; historical file updates monthly)

# Canonical crop keys -> (exact CONAB `produto` value, PT label, EN label)
CROPS: dict[str, tuple[str, str, str]] = {
    "SOJA": ("SOJA", "Soja", "Soybeans"),
    "MILHO": ("MILHO", "Milho (total)", "Corn (total)"),
    "ALGODAO": ("ALGODAO EM PLUMA", "Algodão em pluma", "Cotton lint"),
    "TRIGO": ("TRIGO", "Trigo", "Wheat"),
    "ARROZ": ("ARROZ", "Arroz", "Rice"),
}

PRODUCT_TO_KEY: dict[str, str] = {v[0]: k for k, v in CROPS.items()}

# Explicit reviewable agro ticker -> primary Brazilian CONAB crop context mapping.
TICKER_CROPS: dict[str, dict] = {
    "SLCE3": {
        "name": "SLC Agrícola (contexto safras Brasil: soja, milho, algodão)",
        "cnpj": "89096457000155",
        "crops": ["SOJA", "ALGODAO", "MILHO"],
    },
    "AGRO3": {
        "name": "BrasilAgro (contexto safras Brasil: soja, milho)",
        "cnpj": "07628528000159",
        "crops": ["SOJA", "MILHO"],
    },
    "TTEN3": {
        "name": "3tentos (contexto safras Brasil: soja, milho, trigo)",
        "cnpj": "94813102000170",
        "crops": ["SOJA", "MILHO", "TRIGO"],
    },
    "SMTO3": {
        "name": "São Martinho (contexto milho 2ª/total e soja Brasil)",
        "cnpj": "51466860000156",
        "crops": ["MILHO", "SOJA"],
    },
}


def _num(s: str) -> float:
    s = (s or "").strip()
    if not s:
        return 0.0
    if "," in s and "." not in s:
        s = s.replace(",", ".")
    elif "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def _safra_date(ano_agricola: str) -> str | None:
    """Convert '2025/26' or '2025' -> harvest year ISO date '2026-06-01' (or '2025-06-01')."""
    s = (ano_agricola or "").strip()
    if "/" in s:
        a, b = s.split("/", 1)
        if a.isdigit() and len(a) == 4:
            y = int(a) + 1
            return f"{y:04d}-06-01"
    if s.isdigit() and len(s) == 4:
        return f"{int(s):04d}-06-01"
    return None


def parse_txt(raw: bytes, min_year: int = 2010) -> dict:
    """Parse CONAB SerieHistoricaGraos.txt into national crop-year series."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1", "replace")

    reader = csv.reader(io.StringIO(text), delimiter=";")
    header = [h.strip().lower() for h in next(reader, [])]
    req = ("ano_agricola", "produto", "area_plantada_mil_ha", "producao_mil_t")
    if any(c not in header for c in req):
        raise SourceError(SOURCE, "formato CONAB mudou: faltam colunas / CONAB columns missing")

    i_ano = header.index("ano_agricola")
    i_saf = header.index("dsc_safra_previsao") if "dsc_safra_previsao" in header else None
    i_prod = header.index("produto")
    i_area = header.index("area_plantada_mil_ha")
    i_vol = header.index("producao_mil_t")
    top = max(i_ano, i_prod, i_area, i_vol)

    # crop_key -> ano_agricola -> [area_mil_ha, prod_mil_t]
    agg: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    rows_read = 0

    for row in reader:
        if len(row) <= top:
            continue
        prod_name = row[i_prod].strip().upper()
        ckey = PRODUCT_TO_KEY.get(prod_name)
        if not ckey:
            continue
        if i_saf is not None and i_saf < len(row):
            saf = row[i_saf].strip().upper()
            if "TOTAL" in saf:
                continue
        ano = row[i_ano].strip()
        iso = _safra_date(ano)
        if not iso or int(iso[:4]) < min_year:
            continue
        area = _num(row[i_area])
        vol = _num(row[i_vol])
        if area == 0.0 and vol == 0.0:
            continue
        rows_read += 1
        acc = agg[ckey][ano]
        acc[0] += area
        acc[1] += vol

    if not agg:
        raise SourceError(SOURCE, "CONAB sem observações / CONAB returned no observations")

    crops_out: dict[str, dict] = {}
    latest_iso = ""
    latest_safra = ""
    for ckey, (_raw_name, pt, en) in CROPS.items():
        pts = []
        for ano, (area_k_ha, prod_k_t) in sorted(agg.get(ckey, {}).items()):
            iso = _safra_date(ano)
            if not iso:
                continue
            if iso > latest_iso:
                latest_iso = iso
                latest_safra = ano
            # prod_k_t in thousand tonnes -> Mt = prod_k_t / 1000
            # area_k_ha in thousand ha -> Mha = area_k_ha / 1000
            # yield in kg/ha = (prod_k_t * 1000 t * 1000 kg/t) / (area_k_ha * 1000 ha) = prod_k_t / area_k_ha * 1000
            yld = (prod_k_t / area_k_ha * 1000.0) if area_k_ha > 0 else None
            pts.append({
                "date": iso,
                "safra": ano,
                "production_mt": round(prod_k_t / 1000.0, 2),
                "area_mha": round(area_k_ha / 1000.0, 2),
                "yield_kgha": round(yld, 1) if yld is not None else None,
            })
        crops_out[ckey] = {"label": [pt, en], "points": pts}

    return {
        "as_of": latest_iso or None,
        "latest_safra": latest_safra or None,
        "rows_read": rows_read,
        "crops": crops_out,
    }


def _fetch_live() -> dict:
    raw = get_bytes(URL, SOURCE, timeout=60)
    return parse_txt(raw)


def load(refresh: bool = False) -> tuple[dict, str | None, bool]:
    """Cached CONAB crop-year estimates: (data, ingested_at, stale)."""
    return cached("skpi:conab:v1", 0 if refresh else TTL, _fetch_live)
