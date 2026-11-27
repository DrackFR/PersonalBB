"""ANAC (Agência Nacional de Aviação Civil): monthly airline traffic — RPK, ASK, load factor, passengers, departures.

Open data CSV:
  https://sistemas.anac.gov.br/dadosabertos/Voos%20e%20opera%C3%A7%C3%B5es%20a%C3%A9reas/
  Dados%20Estat%C3%ADsticos%20do%20Transporte%20A%C3%A9reo/Dados_Estatisticos.csv

Checked live on 2026-11-26: 362 MB, UTF-8-sig, `;`-separated, sorted chronologically by (ANO, MES), HTTP Range supported.
Line 0 is `Atualizado em: YYYY-MM-DD`; line 1 is the header (`EMPRESA_SIGLA`, `ANO`, `MES`, `NATUREZA`, `GRUPO_DE_VOO`,
`PASSAGEIROS_PAGOS`, `ASK`, `RPK`, `DECOLAGENS`, ...).
We binary-search `ANO` via ~12 tiny Range requests to stream only the last 4 years (~70-85 MB instead of 362 MB),
reducing to a compact monthly table cached in sqlite kv for 24 hours.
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

SOURCE = "ANAC"
URL = ("https://sistemas.anac.gov.br/dadosabertos/Voos%20e%20opera%C3%A7%C3%B5es%20a%C3%A9reas/"
       "Dados%20Estat%C3%ADsticos%20do%20Transporte%20A%C3%A9reo/Dados_Estatisticos.csv")
PAGE = ("https://www.gov.br/anac/pt-br/acesso-a-informacao/dados-abertos/areas-de-atuacao/"
        "voos-e-operacoes-aereas/dados-estatisticos-do-transporte-aereo")
TTL = 86400  # 24 h

# Explicit reviewable ICAO carrier code (EMPRESA_SIGLA) -> ticker/peer mapping.
AIRLINES: dict[str, dict] = {
    "AZUL4": {
        "name": "Azul Linhas Aéreas Brasileiras",
        "is_peer": False,
        "icao": ["AZU"],
        "cnpj": "09296295000160",
    },
    "GOLL4": {
        "name": "Gol Linhas Aéreas",
        "is_peer": False,
        "icao": ["GLO"],
        "cnpj": "07575651000159",
    },
    "LATAM": {
        "name": "LATAM Airlines Brasil (TAM, peer)",
        "is_peer": True,
        "icao": ["TAM"],
        "cnpj": "02012862000160",
    },
}

ICAO_TO_GROUP: dict[str, str] = {
    code: gid for gid, info in AIRLINES.items() for code in info["icao"]
}

_ROW_YM_RE = re.compile(r'^"[^"]*";"[^"]*";"[^"]*";"(\d{4})";"(\d{1,2})"')


def _num(s: str) -> float:
    s = (s or "").strip()
    if not s:
        return 0.0
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def _extract_row_ym(line: str) -> str | None:
    m = _ROW_YM_RE.match(line.strip())
    if not m:
        return None
    return f"{m.group(1)}{int(m.group(2)):02d}"


def parse_csv(text: str, header_line: str | None = None, min_year: int = 2022, updated: str | None = None) -> dict:
    """Parse ANAC Dados_Estatisticos CSV text (full file or tail slice with explicit header_line)."""
    stream = io.StringIO(text)
    if header_line is None:
        first = stream.readline().lstrip("\ufeff").strip()
        if first.lower().startswith("atualizado em:"):
            updated = updated or first.split(":", 1)[1].strip()[:10]
            header_line = stream.readline()
        else:
            header_line = first
    header = [h.strip().strip('"').upper() for h in next(csv.reader([header_line], delimiter=";"), [])]
    req = ("EMPRESA_SIGLA", "ANO", "MES", "NATUREZA", "PASSAGEIROS_PAGOS", "ASK", "RPK", "DECOLAGENS")
    if any(c not in header for c in req):
        raise SourceError(SOURCE, "formato do Dados_Estatisticos.csv mudou: faltam colunas / ANAC CSV columns missing")

    at = {c: header.index(c) for c in req}
    i_sig, i_ano, i_mes, i_nat = at["EMPRESA_SIGLA"], at["ANO"], at["MES"], at["NATUREZA"]
    i_pax, i_ask, i_rpk, i_dep = at["PASSAGEIROS_PAGOS"], at["ASK"], at["RPK"], at["DECOLAGENS"]
    top = max(at.values())

    # group -> ym -> [rpk, ask, pax, departures, dom_rpk, dom_ask]
    monthly: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]))
    dom_market: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])  # [rpk, ask, pax, dep]
    rows_read = 0

    for row in csv.reader(stream, delimiter=";"):
        if len(row) <= top:
            continue
        ano_s = row[i_ano].strip()
        mes_s = row[i_mes].strip()
        if not ano_s.isdigit() or not mes_s.isdigit():
            continue
        ano, mes = int(ano_s), int(mes_s)
        if ano < min_year or not (1 <= mes <= 12):
            continue
        rows_read += 1
        ym = f"{ano:04d}{mes:02d}"
        rpk = _num(row[i_rpk])
        ask = _num(row[i_ask])
        pax = _num(row[i_pax])
        dep = _num(row[i_dep])
        is_dom = row[i_nat].strip().upper().startswith("DOM")

        if is_dom:
            m = dom_market[ym]
            m[0] += rpk
            m[1] += ask
            m[2] += pax
            m[3] += dep

        gid = ICAO_TO_GROUP.get(row[i_sig].strip().upper())
        if gid:
            a = monthly[gid][ym]
            a[0] += rpk
            a[1] += ask
            a[2] += pax
            a[3] += dep
            if is_dom:
                a[4] += rpk
                a[5] += ask

    if not dom_market:
        raise SourceError(SOURCE, "Dados_Estatisticos.csv sem observações no período / no rows in period")

    all_yms = sorted(dom_market)
    latest_ym = all_yms[-1]

    groups_out: dict[str, dict] = {}
    for gid in AIRLINES:
        pts = []
        for ym in all_yms:
            vals = monthly.get(gid, {}).get(ym)
            if not vals:
                continue
            rpk, ask, pax, dep, dom_rpk, _dom_ask = vals
            mkt_dom_rpk = dom_market[ym][0]
            lf = (rpk / ask * 100.0) if ask > 0 else None
            share = (dom_rpk / mkt_dom_rpk * 100.0) if (mkt_dom_rpk > 0 and dom_rpk > 0) else None
            pts.append({
                "date": f"{ym[:4]}-{ym[4:6]}-01",
                "ym": ym,
                "rpk_m": round(rpk / 1e6, 2),
                "ask_m": round(ask / 1e6, 2),
                "load_factor": round(lf, 2) if lf is not None else None,
                "passengers_k": round(pax / 1e3, 2),
                "departures": int(round(dep)),
                "dom_rpk_share": round(share, 2) if share is not None else None,
            })
        groups_out[gid] = {"points": pts}

    mkt_pts = []
    for ym in all_yms:
        rpk, ask, pax, dep = dom_market[ym]
        mkt_pts.append({
            "date": f"{ym[:4]}-{ym[4:6]}-01",
            "ym": ym,
            "rpk_m": round(rpk / 1e6, 2),
            "ask_m": round(ask / 1e6, 2),
            "load_factor": round(rpk / ask * 100.0, 2) if ask > 0 else None,
            "passengers_k": round(pax / 1e3, 2),
            "departures": int(round(dep)),
        })

    return {
        "as_of": f"{latest_ym[:4]}-{latest_ym[4:6]}-01",
        "updated": updated,
        "rows_read": rows_read,
        "market_domestic": mkt_pts,
        "groups": groups_out,
    }


def _fetch_live() -> dict:
    size, lm, ranges = ziprange.head_info(URL, SOURCE, timeout=20)
    if size <= 1024:
        raise SourceError(SOURCE, "Dados_Estatisticos.csv vazio / empty file")
    head_bytes = ziprange.get_range(URL, SOURCE, 0, min(size - 1, 4095), timeout=20)
    head_lines = head_bytes.decode("utf-8-sig", "replace").splitlines()
    updated = None
    if head_lines and head_lines[0].lower().startswith("atualizado em:"):
        updated = head_lines[0].split(":", 1)[1].strip()[:10]
        header_line = head_lines[1] if len(head_lines) > 1 else ""
    else:
        header_line = head_lines[0] if head_lines else ""

    min_year = date.today().year - 3
    if ranges and size > 10 * 1024 * 1024:
        offset = ziprange.find_sorted_csv_offset(
            URL, SOURCE, size, f"{min_year}01", _extract_row_ym, start_offset=1024, timeout=20
        )
        raw_tail = ziprange.get_range(URL, SOURCE, offset, size - 1, timeout=180)
        # Drop partial first line when starting mid-file
        nl = raw_tail.find(b"\n")
        body = raw_tail[nl + 1:] if nl >= 0 else raw_tail
        parsed = parse_csv(body.decode("utf-8", "replace"), header_line=header_line, min_year=min_year, updated=updated)
    else:
        raw_all = ziprange.get_range(URL, SOURCE, 0, size - 1, timeout=180)
        parsed = parse_csv(raw_all.decode("utf-8-sig", "replace"), min_year=min_year, updated=updated)
    parsed["last_modified"] = lm
    return parsed


def load(refresh: bool = False) -> tuple[dict, str | None, bool]:
    """Cached monthly ANAC airline KPIs: (data, ingested_at, stale)."""
    return cached("skpi:anac:v1", 0 if refresh else TTL, _fetch_live)
