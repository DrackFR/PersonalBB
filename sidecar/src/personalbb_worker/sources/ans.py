"""ANS (Agência Nacional de Saúde Suplementar): monthly health-plan beneficiaries by operator.

Open data CSV:
  https://dadosabertos.ans.gov.br/FTP/PDA/beneficiarios_vinculos_tipo_contratacao_vda/Beneficiarios_operadora_e_carteira.csv

Checked live on 2026-11-26: 58.7 MB single CSV, UTF-8-sig, `;`-separated, updated through 2026-09.
Columns: CD_OPERADORA;GR_MODALIDADE;COBERTURA;VIGENCIA_PLANO;GR_CONTRATACAO;TIPO_FINANCIAMENTO;MES;ID_CMPT;NR_BENEF
Operator codes (REGISTRO_OPERADORA) verified live against Relatorio_cadop.csv on 2026-11-26.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import date

from ..kvcache import cached
from ..net import SourceError, get_bytes

SOURCE = "ANS"
URL = ("https://dadosabertos.ans.gov.br/FTP/PDA/beneficiarios_vinculos_tipo_contratacao_vda/"
       "Beneficiarios_operadora_e_carteira.csv")
CADOP_URL = "https://dadosabertos.ans.gov.br/FTP/PDA/operadoras_de_plano_de_saude_ativas/Relatorio_cadop.csv"
PAGE = "https://dadosabertos.ans.gov.br/FTP/PDA/beneficiarios_vinculos_tipo_contratacao_vda/"
TTL = 86400  # 24 h

# Explicit reviewable ANS REGISTRO_OPERADORA -> listed group / peer mapping.
# Verified live against Relatorio_cadop.csv on 2026-11-26.
OPERATORS: dict[str, dict] = {
    "HAPV3": {
        "name": "Hapvida NotreDame Intermédica",
        "is_peer": False,
        "entities": [
            {"code": "368253", "cnpj": "63554067000198", "name": "Hapvida Assistência Médica S.A."},
            {"code": "359017", "cnpj": "44649812000138", "name": "Notre Dame Intermédica Saúde S.A."},
            {"code": "348520", "cnpj": "62550256000120", "name": "Notre Dame Intermédica Minas Gerais Saúde S.A."},
            {"code": "340782", "cnpj": "76882612000117", "name": "Clinipam Clínica Paranaense de Assistência Médica Ltda"},
            {"code": "392804", "cnpj": "00773639000100", "name": "Centro Clínico Gaúcho Ltda"},
            {"code": "350249", "cnpj": "02668512000156", "name": "H.B. Saúde S/A"},
        ],
    },
    "RDOR3": {
        "name": "Rede D'Or (SulAmérica Saúde)",
        "is_peer": False,
        "entities": [
            {"code": "006246", "cnpj": "01685053000156", "name": "Sul América Companhia de Seguro Saúde"},
            {"code": "416428", "cnpj": "02866602000151", "name": "Sul América Paraná Clínicas Serviços de Saúde S.A."},
            {"code": "417815", "cnpj": "11973134000105", "name": "Sul América Odontológico S/A"},
        ],
    },
    "PSSA3": {
        "name": "Porto Saúde (Porto Seguro)",
        "is_peer": False,
        "entities": [
            {"code": "000582", "cnpj": "04540010000170", "name": "Porto Seguro - Seguro Saúde S/A"},
            {"code": "417491", "cnpj": "11565995000154", "name": "Portomed - Porto Seguro Serviços de Saúde Ltda"},
            {"code": "418625", "cnpj": "13991711000117", "name": "Porto Seguro Serviços Odontológicos Ltda"},
        ],
    },
    "BRADESCO_SAUDE": {
        "name": "Bradesco Saúde (peer)",
        "is_peer": True,
        "entities": [
            {"code": "005711", "cnpj": "92693118000160", "name": "Bradesco Saúde S.A."},
            {"code": "421715", "cnpj": "15011651000154", "name": "Bradesco Saúde - Operadora de Planos S/A"},
        ],
    },
    "AMIL": {
        "name": "Amil Assistência Médica (peer)",
        "is_peer": True,
        "entities": [
            {"code": "326305", "cnpj": "29309127000179", "name": "Amil Assistência Médica Internacional S.A."},
        ],
    },
    "PREVENT_SENIOR": {
        "name": "Prevent Senior (peer)",
        "is_peer": True,
        "entities": [
            {"code": "302147", "cnpj": "00461479000163", "name": "Prevent Senior Private Operadora de Saúde Ltda"},
            {"code": "413267", "cnpj": "04234059000103", "name": "Prevent Senior Corporate Operadora de Saúde Ltda"},
        ],
    },
}

CODE_TO_GROUP: dict[str, str] = {
    e["code"].lstrip("0") or "0": gid for gid, info in OPERATORS.items() for e in info["entities"]
}


def parse_csv(raw: bytes, min_ym: str = "202101") -> dict:
    """Parse ANS Beneficiarios_operadora_e_carteira.csv into monthly beneficiary totals (in thousands)."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1", "replace")

    reader = csv.reader(io.StringIO(text), delimiter=";")
    header = [h.strip().strip('"').upper() for h in next(reader, [])]
    req = ("CD_OPERADORA", "COBERTURA", "MES", "NR_BENEF")
    if any(c not in header for c in req):
        raise SourceError(SOURCE, "formato do arquivo ANS mudou: faltam colunas / ANS CSV columns missing")

    i_op = header.index("CD_OPERADORA")
    i_cob = header.index("COBERTURA")
    i_mes = header.index("MES")
    i_n = header.index("NR_BENEF")
    i_cmpt = header.index("ID_CMPT") if "ID_CMPT" in header else None
    top = max(i_op, i_cob, i_mes, i_n)

    # group -> ym -> [medical, dental]
    monthly: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    market: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    cmpt = None
    rows_read = 0

    for row in reader:
        if len(row) <= top:
            continue
        ym = row[i_mes].strip().strip('"')
        if len(ym) != 6 or not ym.isdigit() or ym < min_ym:
            continue
        try:
            n = int(row[i_n].strip().strip('"'))
        except ValueError:
            continue
        rows_read += 1
        if cmpt is None and i_cmpt is not None and len(row) > i_cmpt:
            cmpt = row[i_cmpt].strip().strip('"') or None

        cob = row[i_cob].strip().strip('"').lower()
        is_dental = "odont" in cob
        idx = 1 if is_dental else 0
        market[ym][idx] += n

        code = row[i_op].strip().strip('"').lstrip("0") or "0"
        gid = CODE_TO_GROUP.get(code)
        if gid:
            monthly[gid][ym][idx] += n

    if not market:
        raise SourceError(SOURCE, "arquivo ANS sem observações no período / ANS file has no rows in period")

    all_yms = sorted(market)
    latest_ym = all_yms[-1]

    groups_out: dict[str, dict] = {}
    for gid in OPERATORS:
        pts = []
        for ym in all_yms:
            vals = monthly.get(gid, {}).get(ym)
            if not vals:
                continue
            med, dent = vals
            mkt_med = market[ym][0]
            share = (med / mkt_med * 100.0) if (mkt_med > 0 and med > 0) else None
            pts.append({
                "date": f"{ym[:4]}-{ym[4:6]}-01",
                "ym": ym,
                "medical_k": round(med / 1e3, 2),
                "dental_k": round(dent / 1e3, 2),
                "total_k": round((med + dent) / 1e3, 2),
                "medical_share": round(share, 2) if share is not None else None,
            })
        groups_out[gid] = {"points": pts}

    mkt_pts = [
        {
            "date": f"{ym[:4]}-{ym[4:6]}-01",
            "ym": ym,
            "medical_k": round(med / 1e3, 2),
            "dental_k": round(dent / 1e3, 2),
            "total_k": round((med + dent) / 1e3, 2),
        }
        for ym, (med, dent) in sorted(market.items())
    ]

    return {
        "as_of": f"{latest_ym[:4]}-{latest_ym[4:6]}-01",
        "snapshot_cmpt": cmpt,
        "rows_read": rows_read,
        "market": mkt_pts,
        "groups": groups_out,
    }


def _fetch_live() -> dict:
    raw = get_bytes(URL, SOURCE, timeout=180)
    min_ym = f"{date.today().year - 4}01"
    return parse_csv(raw, min_ym=min_ym)


def load(refresh: bool = False) -> tuple[dict, str | None, bool]:
    """Cached monthly ANS beneficiary KPIs: (data, ingested_at, stale)."""
    return cached("skpi:ans:v1", 0 if refresh else TTL, _fetch_live)
