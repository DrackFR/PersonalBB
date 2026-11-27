"""ANATEL (Agência Nacional de Telecomunicações): monthly mobile (SMP) & fixed broadband (SCM) accesses.

Open data ZIPs (HTTP Range supported):
  - https://www.anatel.gov.br/dadosabertos/paineis_de_dados/acessos/acessos_telefonia_movel.zip (~3.27 GB total)
  - https://www.anatel.gov.br/dadosabertos/paineis_de_dados/acessos/acessos_banda_larga_fixa.zip (~1.07 GB total)

Using HTTP Range requests against each archive's ZIP/ZIP64 Central Directory, we download ONLY the compact
recent `*_Colunas.csv` pivoted-month files for the last 3 years (~3-4 MB compressed per mobile semester,
~13-14 MB compressed per broadband year) instead of gigabytes of historical microdata.

Checked live on 2026-11-26: UTF-8-sig, `;`-separated, columns include `CNPJ`, `Grupo Econômico`, `Empresa`,
`Modalidade de Cobrança`, `Tecnologia Geração` (mobile), `Meio de Acesso` (broadband), and `YYYY-MM` month columns.
"""

from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from datetime import date

from .. import ziprange
from ..kvcache import cached
from ..net import SourceError

SOURCE = "ANATEL"
MOBILE_URL = "https://www.anatel.gov.br/dadosabertos/paineis_de_dados/acessos/acessos_telefonia_movel.zip"
BROADBAND_URL = "https://www.anatel.gov.br/dadosabertos/paineis_de_dados/acessos/acessos_banda_larga_fixa.zip"
PAGE = "https://www.gov.br/anatel/pt-br/dados/dados-abertos"
TTL = 86400  # 24 h

# Explicit reviewable Grupo Econômico / CNPJ -> ticker/peer mapping.
# Verified live against Acessos_Telefonia_Movel_2026_2S_Colunas.csv and Acessos_Banda_Larga_Fixa_2026_Colunas.csv.
CARRIERS: dict[str, dict] = {
    "VIVT3": {
        "name": "Vivo (Telefônica Brasil)",
        "is_peer": False,
        "groups": ["TELEFONICA"],
        "cnpjs": ["02558157000162", "03199519000139"],
    },
    "TIMS3": {
        "name": "TIM Brasil (Telecom Italia)",
        "is_peer": False,
        "groups": ["TELECOM ITALIA"],
        "cnpjs": ["02421421000111"],
    },
    "CLARO": {
        "name": "Claro Brasil (Telecom Américas, peer)",
        "is_peer": True,
        "groups": ["TELECOM AMERICAS"],
        "cnpjs": ["40432544000147", "66970229000167"],
    },
    "BRIT3": {
        "name": "Brisanet",
        "is_peer": False,
        "groups": ["BRISANET"],
        "cnpjs": ["04601397000128", "44250088000175"],
    },
    "DESK3": {
        "name": "Desktop",
        "is_peer": False,
        "groups": ["DESKTOP"],
        "cnpjs": ["08170849000115"],
    },
    "FIQE3": {
        "name": "Unifique",
        "is_peer": False,
        "groups": ["UNIFIQUE"],
        "cnpjs": ["02255187000108", "82855164000165"],
    },
}

GROUP_TO_CARRIER: dict[str, str] = {
    g.upper(): cid for cid, info in CARRIERS.items() for g in info["groups"]
}
CNPJ_TO_CARRIER: dict[str, str] = {
    c: cid for cid, info in CARRIERS.items() for c in info["cnpjs"]
}

_MONTH_COL = re.compile(r"^\d{4}-\d{2}$")
_MOBILE_MEMBER = re.compile(r"^Acessos_Telefonia_Movel_(\d{4})_[12]S_Colunas\.csv$", re.I)
_BB_MEMBER = re.compile(r"^Acessos_Banda_Larga_Fixa_(\d{4})_Colunas\.csv$", re.I)


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1", "replace")


def _match_carrier(group_name: str, cnpj: str) -> str | None:
    cid = GROUP_TO_CARRIER.get(group_name.strip().upper())
    if cid:
        return cid
    clean = re.sub(r"\D", "", cnpj or "")
    return CNPJ_TO_CARRIER.get(clean)


def parse_colunas_csv(raw: bytes, kind: str) -> tuple[dict[str, dict[str, list[int]]], dict[str, list[int]]]:
    """Parse one ANATEL `*_Colunas.csv` file.

    kind == "mobile":    buckets = [total, postpaid, g5]
    kind == "broadband": buckets = [total, fiber, 0]
    Returns (carrier_monthly, market_monthly) keyed by 'YYYY-MM'.
    """
    reader = csv.reader(io.StringIO(_decode(raw)), delimiter=";")
    header = [h.strip() for h in next(reader, [])]
    low = [h.lower() for h in header]
    if "grupo econômico" not in low and "grupo economico" not in low:
        raise SourceError(SOURCE, f"formato ANATEL ({kind}) mudou: sem coluna Grupo Econômico")

    i_grp = low.index("grupo econômico") if "grupo econômico" in low else low.index("grupo economico")
    i_cnpj = low.index("cnpj") if "cnpj" in low else None
    i_mod = low.index("modalidade de cobrança") if "modalidade de cobrança" in low else None
    i_gen = low.index("tecnologia geração") if "tecnologia geração" in low else None
    i_meio = low.index("meio de acesso") if "meio de acesso" in low else None

    month_cols = [(i, h) for i, h in enumerate(header) if _MONTH_COL.match(h)]
    if not month_cols:
        raise SourceError(SOURCE, f"formato ANATEL ({kind}) mudou: sem colunas YYYY-MM")
    top = max([i_grp] + [i for i, _ in month_cols])

    carriers: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0, 0]))
    market: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])

    for row in reader:
        if len(row) <= top:
            continue
        grp = row[i_grp]
        cnpj = row[i_cnpj] if (i_cnpj is not None and i_cnpj < len(row)) else ""
        cid = _match_carrier(grp, cnpj)

        if kind == "mobile":
            mod = row[i_mod].strip().lower() if (i_mod is not None and i_mod < len(row)) else ""
            gen = row[i_gen].strip().upper() if (i_gen is not None and i_gen < len(row)) else ""
            is_flag1 = mod.startswith("pós") or mod.startswith("pos")
            is_flag2 = gen == "5G"
        else:
            meio = row[i_meio].strip().lower() if (i_meio is not None and i_meio < len(row)) else ""
            is_flag1 = "fibra" in meio
            is_flag2 = False

        for idx, ym in month_cols:
            val_s = row[idx].strip()
            if not val_s or val_s == "0":
                continue
            try:
                v = int(val_s)
            except ValueError:
                continue
            if v <= 0:
                continue
            m = market[ym]
            m[0] += v
            if is_flag1:
                m[1] += v
            if is_flag2:
                m[2] += v
            if cid:
                c = carriers[cid][ym]
                c[0] += v
                if is_flag1:
                    c[1] += v
                if is_flag2:
                    c[2] += v

    return carriers, market


def merge_datasets(
    mob_parts: list[tuple[dict, dict]],
    bb_parts: list[tuple[dict, dict]],
) -> dict:
    """Combine multiple parsed mobile & broadband parts into one unified monthly structure."""
    mob_c: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0, 0]))
    mob_m: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    for c_map, m_map in mob_parts:
        for ym, vals in m_map.items():
            mob_m[ym] = list(vals)
        for cid, months in c_map.items():
            for ym, vals in months.items():
                mob_c[cid][ym] = list(vals)

    bb_c: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0, 0]))
    bb_m: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    for c_map, m_map in bb_parts:
        for ym, vals in m_map.items():
            bb_m[ym] = list(vals)
        for cid, months in c_map.items():
            for ym, vals in months.items():
                bb_c[cid][ym] = list(vals)

    all_yms = sorted(set(mob_m) | set(bb_m))
    if not all_yms:
        raise SourceError(SOURCE, "ANATEL sem observações / ANATEL returned no observations")
    latest_ym = all_yms[-1]

    groups_out: dict[str, dict] = {}
    for cid in CARRIERS:
        pts = []
        for ym in all_yms:
            mv = mob_c.get(cid, {}).get(ym)
            bv = bb_c.get(cid, {}).get(ym)
            if not mv and not bv:
                continue
            mkt_m = mob_m.get(ym, [0, 0, 0])[0]
            mkt_b = bb_m.get(ym, [0, 0, 0])[0]
            mob_tot = mv[0] if mv else 0
            bb_tot = bv[0] if bv else 0
            pts.append({
                "date": f"{ym}-01",
                "ym": ym.replace("-", ""),
                "mobile_k": round(mob_tot / 1e3, 2) if mv else None,
                "postpaid_share": round(mv[1] / mob_tot * 100.0, 2) if (mv and mob_tot > 0) else None,
                "g5_share": round(mv[2] / mob_tot * 100.0, 2) if (mv and mob_tot > 0) else None,
                "mobile_share": round(mob_tot / mkt_m * 100.0, 2) if (mv and mkt_m > 0 and mob_tot > 0) else None,
                "broadband_k": round(bb_tot / 1e3, 2) if bv else None,
                "fiber_share": round(bv[1] / bb_tot * 100.0, 2) if (bv and bb_tot > 0) else None,
                "broadband_share": round(bb_tot / mkt_b * 100.0, 2) if (bv and mkt_b > 0 and bb_tot > 0) else None,
            })
        groups_out[cid] = {"points": pts}

    mkt_pts = []
    for ym in all_yms:
        mv = mob_m.get(ym)
        bv = bb_m.get(ym)
        mkt_pts.append({
            "date": f"{ym}-01",
            "ym": ym.replace("-", ""),
            "mobile_k": round(mv[0] / 1e3, 2) if mv else None,
            "postpaid_share": round(mv[1] / mv[0] * 100.0, 2) if (mv and mv[0] > 0) else None,
            "g5_share": round(mv[2] / mv[0] * 100.0, 2) if (mv and mv[0] > 0) else None,
            "broadband_k": round(bv[0] / 1e3, 2) if bv else None,
            "fiber_share": round(bv[1] / bv[0] * 100.0, 2) if (bv and bv[0] > 0) else None,
        })

    return {
        "as_of": f"{latest_ym}-01",
        "market": mkt_pts,
        "groups": groups_out,
    }


def _fetch_live() -> dict:
    min_year = date.today().year - 2  # last 3 calendar years (e.g. 2024-2026)
    mob_parts = []
    bb_parts = []
    errors = []

    try:
        _, lm_m, entries_m = ziprange.zip_entries(MOBILE_URL, SOURCE, timeout=25)
        want_m = sorted(
            (name, ent) for name, ent in entries_m.items()
            if (m := _MOBILE_MEMBER.match(name)) and int(m.group(1)) >= min_year
        )
        for name, ent in want_m:
            raw = ziprange.zip_member_bytes(MOBILE_URL, SOURCE, ent, timeout=120)
            mob_parts.append(parse_colunas_csv(raw, "mobile"))
    except SourceError as e:
        lm_m = None
        errors.append(f"mobile: {e}")

    try:
        _, lm_b, entries_b = ziprange.zip_entries(BROADBAND_URL, SOURCE, timeout=25)
        want_b = sorted(
            (name, ent) for name, ent in entries_b.items()
            if (m := _BB_MEMBER.match(name)) and int(m.group(1)) >= min_year
        )
        for name, ent in want_b:
            raw = ziprange.zip_member_bytes(BROADBAND_URL, SOURCE, ent, timeout=120)
            bb_parts.append(parse_colunas_csv(raw, "broadband"))
    except SourceError as e:
        lm_b = None
        errors.append(f"broadband: {e}")

    if not mob_parts and not bb_parts:
        raise SourceError(SOURCE, "; ".join(errors) or "sem dados ANATEL / no ANATEL data")

    out = merge_datasets(mob_parts, bb_parts)
    out["last_modified"] = lm_m or lm_b
    out["errors"] = errors
    return out


def load(refresh: bool = False) -> tuple[dict, str | None, bool]:
    """Cached monthly ANATEL telecom KPIs: (data, ingested_at, stale)."""
    return cached("skpi:anatel:v1", 0 if refresh else TTL, _fetch_live)
