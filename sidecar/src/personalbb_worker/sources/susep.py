"""SUSEP SES (Sistema de Estatísticas da SUSEP): monthly premiums, claims & loss ratio by insurer and line.

Open data ZIP: https://www2.susep.gov.br/download/estatisticas/BaseCompleta.zip (~580 MB, HTTP Range supported).
Rather than downloading the full 580 MB archive, we read its Central Directory (64 KB) and fetch ONLY:
  - Ses_ramos.csv   (~4 KB compressed)   -> coramo;noramo
  - Ses_seguros.csv (~29.6 MB compressed)-> damesano;coenti;cogrupo;coramo;premio_direto;premio_de_seguros;
                                             premio_retido;premio_ganho;sinistro_direto;sinistro_retido;
                                             desp_com;...;sinistro_ocorrido;...

Checked live on 2026-11-26: Latin-1, `;`-separated, Brazilian decimal comma, values in BRL (converted to R$ millions).
Entity codes (coenti) are explicitly mapped to listed groups (BBSE3, PSSA3, CXSE3, IRBR3) and sector peers.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import date

from .. import ziprange
from ..kvcache import cached
from ..net import SourceError

SOURCE = "SUSEP SES"
URL = "https://www2.susep.gov.br/download/estatisticas/BaseCompleta.zip"
PAGE = "https://www2.susep.gov.br/menuestatistica/ses/principal.aspx"
TTL = 86400  # 24 h (SUSEP updates SES monthly/weekly)

# Explicit reviewable coenti (5-digit SUSEP entity code) -> ticker/peer mapping.
# Verified live against Ses_cias.csv and Ses_grupos_economicos.csv on 2026-11-26.
GROUPS: dict[str, dict] = {
    "BBSE3": {
        "name": "BB Seguridade (Brasilseg + Brasilprev risco)",
        "is_peer": False,
        "entities": [
            {"code": "06785", "name": "Brasilseg Companhia de Seguros"},
            {"code": "04707", "name": "Brasilprev Seguros e Previdência S/A"},
        ],
    },
    "PSSA3": {
        "name": "Porto Seguro (Porto + Azul + Itaú Auto/Res.)",
        "is_peer": False,
        "entities": [
            {"code": "05886", "name": "Porto Seguro Companhia de Seguros Gerais"},
            {"code": "05355", "name": "Azul Companhia de Seguros Gerais"},
            {"code": "06033", "name": "Porto Seguro Vida e Previdência S/A"},
            {"code": "03182", "name": "Itaú Seguros de Auto e Residência S.A."},
            {"code": "08044", "name": "Porto Seguro - Seguro Saúde S/A"},
        ],
    },
    "CXSE3": {
        "name": "Caixa Seguridade (Caixa Seg. + Vida/Prev. + XS3 + Youse)",
        "is_peer": False,
        "entities": [
            {"code": "05631", "name": "Caixa Seguradora S.A."},
            {"code": "08141", "name": "Caixa Vida e Previdência S.A."},
            {"code": "03476", "name": "XS3 Seguros S.A."},
            {"code": "01121", "name": "Youse Seguradora S.A."},
        ],
    },
    "IRBR3": {
        "name": "IRB(Re) (IRB Brasil Resseguros)",
        "is_peer": False,
        "entities": [
            {"code": "31623", "name": "IRB Brasil Resseguros S/A"},
            {"code": "02399", "name": "IRB (SEG) Corporate Seguradora S.A."},
            {"code": "03221", "name": "IRB Sociedade Seguradora de Propósito Específico S.A."},
            {"code": "03565", "name": "IRB (SEG) Vida e Previdência Seguradora S.A."},
        ],
    },
    "BRADESCO_SEG": {
        "name": "Bradesco Seguros (peer)",
        "is_peer": True,
        "entities": [
            {"code": "05444", "name": "Bradesco Seguros S.A."},
            {"code": "05312", "name": "Bradesco Auto/RE Companhia de Seguros"},
            {"code": "06866", "name": "Bradesco Vida e Previdência S.A."},
        ],
    },
    "ITAU_SEG": {
        "name": "Itaú Seguros (peer)",
        "is_peer": True,
        "entities": [
            {"code": "05321", "name": "Itaú Seguros S.A."},
        ],
    },
}

COENTI_TO_GROUP: dict[str, str] = {
    e["code"]: gid for gid, info in GROUPS.items() for e in info["entities"]
}


def _br_float(s: str) -> float:
    s = (s or "").strip()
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


def parse_ramos(raw: bytes) -> dict[str, str]:
    """Parse Ses_ramos.csv -> {coramo: clean label}."""
    out: dict[str, str] = {}
    reader = csv.reader(io.StringIO(_decode(raw)), delimiter=";")
    header = [h.strip().lower() for h in next(reader, [])]
    if "coramo" not in header or "noramo" not in header:
        return out
    ic, iname = header.index("coramo"), header.index("noramo")
    for row in reader:
        if len(row) <= max(ic, iname):
            continue
        code = row[ic].strip().zfill(4)
        label = row[iname].strip()
        if " - " in label:
            label = label.split(" - ", 1)[1].strip()
        if code:
            out[code] = label or code
    return out


def parse_cessoes(raw: bytes, min_ym: str = "202101") -> dict[str, dict[str, list[float]]]:
    """Parse Ses_Cessoes_Recebidas.csv (reinsurance assumed premiums & claims) -> {gid: {ym: [cessao, recuperacao]}}."""
    reader = csv.reader(io.StringIO(_decode(raw)), delimiter=";")
    header = [h.strip().lower() for h in next(reader, [])]
    req = ("coenti", "damesano", "cessao", "recuperacao")
    if any(c not in header for c in req):
        return {}
    i_ce, i_ym, i_ces, i_rec = (header.index(c) for c in req)
    top = max(i_ce, i_ym, i_ces, i_rec)
    out: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    for row in reader:
        if len(row) <= top:
            continue
        ym = row[i_ym].strip()
        if len(ym) != 6 or not ym.isdigit() or ym < min_ym:
            continue
        ce = row[i_ce].strip().zfill(5)
        gid = COENTI_TO_GROUP.get(ce)
        if not gid:
            continue
        acc = out[gid][ym]
        acc[0] += _br_float(row[i_ces])
        acc[1] += _br_float(row[i_rec])
    return {g: dict(m) for g, m in out.items()}


def parse_seguros(
    raw: bytes,
    ramos: dict[str, str] | None = None,
    min_ym: str = "202101",
    cessoes: dict[str, dict[str, list[float]]] | None = None,
) -> dict:
    """Reduce Ses_seguros.csv into monthly aggregates per mapped group + total market + top lines.

    Values returned in BRL millions (R$ mi); loss_ratio in % (sinistro / premio_ganho * 100).
    """
    ramos = ramos or {}
    text = _decode(raw)
    reader = csv.reader(io.StringIO(text), delimiter=";")
    header = [h.strip().lower() for h in next(reader, [])]
    req = ("damesano", "coenti", "coramo", "premio_direto", "premio_ganho")
    if any(c not in header for c in req):
        raise SourceError(SOURCE, "formato do Ses_seguros.csv mudou: faltam colunas / Ses_seguros.csv columns missing")

    at = {c: header.index(c) for c in header}
    i_ym = at["damesano"]
    i_ce = at["coenti"]
    i_rm = at["coramo"]
    i_pd = at["premio_direto"]
    i_pr = at.get("premio_retido")
    i_pg = at["premio_ganho"]
    i_so = at.get("sinistro_ocorrido")
    i_sr = at.get("sinistro_retido")
    i_sd = at.get("sinistro_direto")
    top_i = max(i for i in (i_ym, i_ce, i_rm, i_pd, i_pg, i_pr, i_so, i_sr, i_sd) if i is not None)

    # group -> ym -> [premio_direto, premio_ganho, sinistro_ocorrido, sinistro_retido, premio_retido]
    monthly: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0.0, 0.0, 0.0]))
    market: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])  # [pd, pg, so, sr]
    by_line: dict[str, dict[str, dict[str, list[float]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0.0]))
    )
    rows_read = 0

    for row in reader:
        if len(row) <= top_i:
            continue
        ym = row[i_ym].strip()
        if len(ym) != 6 or not ym.isdigit() or ym < min_ym:
            continue
        rows_read += 1
        pd = _br_float(row[i_pd])
        pg = _br_float(row[i_pg])
        pr = _br_float(row[i_pr]) if i_pr is not None else 0.0
        so = _br_float(row[i_so]) if i_so is not None else 0.0
        sr = _br_float(row[i_sr]) if i_sr is not None else 0.0
        sd = _br_float(row[i_sd]) if i_sd is not None else 0.0
        claim = so if so != 0.0 else (sr if sr != 0.0 else sd)

        m_acc = market[ym]
        m_acc[0] += pd
        m_acc[1] += pg
        m_acc[2] += claim
        m_acc[3] += sr

        ce = row[i_ce].strip().zfill(5)
        gid = COENTI_TO_GROUP.get(ce)
        if gid:
            acc = monthly[gid][ym]
            acc[0] += pd
            acc[1] += pg
            acc[2] += claim
            acc[3] += sr
            acc[4] += pr
            rm = row[i_rm].strip().zfill(4)
            l_acc = by_line[gid][ym][rm]
            l_acc[0] += pd
            l_acc[1] += pg
            l_acc[2] += claim

    if not market:
        raise SourceError(SOURCE, "Ses_seguros.csv sem observações no período / no rows in period")

    all_yms = sorted(set(market) | {ym for m in (cessoes or {}).values() for ym in m})
    latest_ym = all_yms[-1]
    last12 = set(all_yms[-12:])

    groups_out: dict[str, dict] = {}
    for gid in GROUPS:
        pts = []
        is_re = gid == "IRBR3"
        for ym in all_yms:
            vals = monthly.get(gid, {}).get(ym)
            ces = (cessoes or {}).get(gid, {}).get(ym)
            if not vals and not ces:
                continue
            pd, pg, claim, sr, pr = vals if vals else (0.0, 0.0, 0.0, 0.0, 0.0)
            mkt_pd = market.get(ym, [0.0])[0]
            if is_re and ces and (abs(ces[0]) > 0 or abs(ces[1]) > 0):
                # Reinsurers report assumed premiums/claims in Ses_Cessoes_Recebidas.csv
                prem_main = ces[0]
                pg_eff = ces[0]
                claim_eff = ces[1]
            else:
                prem_main = (pr if abs(pr) > abs(pd) else pd) if is_re else pd
                pg_eff = pg
                claim_eff = claim
            if prem_main == 0.0 and pg_eff == 0.0 and claim_eff == 0.0:
                continue
            lr = (claim_eff / pg_eff * 100.0) if pg_eff > 0 else None
            share = (pd / mkt_pd * 100.0) if (mkt_pd > 0 and not is_re and pd > 0) else None
            iso = f"{ym[:4]}-{ym[4:6]}-01"
            pts.append({
                "date": iso,
                "ym": ym,
                "premiums_m": round(prem_main / 1e6, 2),
                "earned_premiums_m": round(pg_eff / 1e6, 2),
                "claims_m": round(claim_eff / 1e6, 2),
                "loss_ratio": round(lr, 2) if lr is not None else None,
                "market_share": round(share, 2) if share is not None else None,
            })
        # Top lines over the last 12 months
        line_totals: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
        for ym in last12:
            for rm, (lpd, lpg, lcl) in by_line.get(gid, {}).get(ym, {}).items():
                lt = line_totals[rm]
                lt[0] += lpd
                lt[1] += lpg
                lt[2] += lcl
        top_lines = []
        for rm, (lpd, lpg, lcl) in sorted(line_totals.items(), key=lambda x: -abs(x[1][0] or x[1][1]))[:6]:
            if lpd == 0 and lpg == 0:
                continue
            top_lines.append({
                "code": rm,
                "name": ramos.get(rm, rm),
                "premiums_12m_m": round((lpd if lpd else lpg) / 1e6, 2),
                "loss_ratio_12m": round(lcl / lpg * 100.0, 2) if lpg > 0 else None,
            })
        groups_out[gid] = {"points": pts, "top_lines": top_lines}

    mkt_pts = []
    for ym in all_yms:
        pd, pg, claim, _ = market[ym]
        mkt_pts.append({
            "date": f"{ym[:4]}-{ym[4:6]}-01",
            "ym": ym,
            "premiums_m": round(pd / 1e6, 2),
            "earned_premiums_m": round(pg / 1e6, 2),
            "claims_m": round(claim / 1e6, 2),
            "loss_ratio": round(claim / pg * 100.0, 2) if pg > 0 else None,
        })

    return {
        "as_of": f"{latest_ym[:4]}-{latest_ym[4:6]}-01",
        "rows_read": rows_read,
        "market": mkt_pts,
        "groups": groups_out,
    }


def _fetch_live() -> dict:
    _, lm, entries = ziprange.zip_entries(URL, SOURCE, timeout=25)
    by_low = {k.lower(): v for k, v in entries.items()}
    if "ses_seguros.csv" not in by_low:
        raise SourceError(SOURCE, "BaseCompleta.zip sem Ses_seguros.csv / missing Ses_seguros.csv")
    ramos: dict[str, str] = {}
    if "ses_ramos.csv" in by_low:
        ramos = parse_ramos(ziprange.zip_member_bytes(URL, SOURCE, by_low["ses_ramos.csv"], timeout=30))
    raw = ziprange.zip_member_bytes(URL, SOURCE, by_low["ses_seguros.csv"], timeout=180)
    min_ym = f"{date.today().year - 4}01"
    cessoes: dict[str, dict[str, list[float]]] = {}
    if "ses_cessoes_recebidas.csv" in by_low:
        cessoes = parse_cessoes(
            ziprange.zip_member_bytes(URL, SOURCE, by_low["ses_cessoes_recebidas.csv"], timeout=60),
            min_ym=min_ym,
        )
    parsed = parse_seguros(raw, ramos=ramos, min_ym=min_ym, cessoes=cessoes)
    parsed["last_modified"] = lm
    return parsed


def load(refresh: bool = False) -> tuple[dict, str | None, bool]:
    """Cached monthly SUSEP SES reduction: (data, ingested_at, stale)."""
    key = "skpi:susep:v1"
    return cached(key, 0 if refresh else TTL, _fetch_live)
