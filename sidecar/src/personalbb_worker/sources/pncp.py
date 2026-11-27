"""PNCP — Portal Nacional de Contratações Públicas (keyless): contracts of every sphere (federal, state, municipal)
published under Lei 14.133/2021, found through the portal's search service (pncp.gov.br/api/search, the one its site
uses), which matches the supplier's CNPJ (fornecedor_ni). The documented consultation API (pncp.gov.br/api/consulta)
lists contracts only by date and buying agency, with no supplier filter, so it cannot answer "contracts of supplier X".

The search service is unofficial for automated use and sometimes resets connections: the worker spaces calls by
MIN_GAP seconds, reads at most MAX_PAGES pages and keeps rows whose fornecedor_ni starts with the CNPJ root asked for."""

import urllib.parse

from .. import net

SOURCE = "PNCP"
SEARCH = "https://pncp.gov.br/api/search/"
SITE = "https://pncp.gov.br/app"
MIN_GAP = 1.0
PAGE_SIZE = 100
MAX_PAGES = 5
net.MIN_INTERVAL.setdefault(SOURCE, MIN_GAP)


def row(it: dict) -> dict:
    v = it.get("valor_global")
    return {
        "source": "PNCP", "id": it.get("numero_controle_pncp") or it.get("id"), "number": it.get("title"),
        "object": (it.get("description") or "").strip() or None,
        "agency": it.get("orgao_nome"), "agency_code": it.get("orgao_cnpj"), "unit": it.get("unidade_nome"),
        "sphere": it.get("esfera_nome"), "uf": it.get("uf"), "city": it.get("municipio_nome"),
        "signed": (it.get("data_assinatura") or "")[:10] or None, "start": (it.get("data_inicio_vigencia") or "")[:10] or None,
        "end": (it.get("data_fim_vigencia") or "")[:10] or None,
        "value": float(v) if isinstance(v, (int, float)) else None, "modality": it.get("modalidade_licitacao_nome"),
        "kind": it.get("tipo_contrato_nome"), "cancelled": bool(it.get("cancelado")),
        "supplier": it.get("fornecedor_nome"), "supplier_doc": it.get("fornecedor_ni"),
        "url": f"{SITE}{it['item_url']}" if it.get("item_url") else None,
    }


def contracts(cnpj14: str, root: str | None = None, max_pages: int = MAX_PAGES) -> tuple[list[dict], bool, int | None]:
    """(rows of this supplier root, truncated, total hits reported by the search)."""
    root = root or cnpj14[:8]
    out, total = [], None
    for page in range(1, max_pages + 1):
        q = urllib.parse.urlencode({"q": cnpj14, "tipos_documento": "contrato", "ordenacao": "-data", "pagina": page,
                                    "tam_pagina": PAGE_SIZE})
        d = net.get_json(f"{SEARCH}?{q}", SOURCE, timeout=60)
        items = (d or {}).get("items") or []
        total = (d or {}).get("total", total)
        out += [row(it) for it in items if isinstance(it, dict) and str(it.get("fornecedor_ni") or "").startswith(root)]
        if len(items) < PAGE_SIZE:
            return out, False, total
    return out, True, total
