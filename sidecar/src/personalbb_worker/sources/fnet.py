"""B3 Fundos.NET (fnet): the documents a listed fund files (FII management reports, material facts, notices).

Keyless public endpoints, the ones the fnet web page itself calls:

  GET /fnet/publico/pesquisarGerenciadorDocumentosDados?d=0&s=0&l=N&o[0][dataEntrega]=desc&tipoFundo=1&cnpjFundo=…
      -> {"recordsTotal", "data": [{id, categoriaDocumento, tipoDocumento, especieDocumento, dataReferencia
      ("dd/mm/yyyy" or "mm/yyyy"), dataEntrega ("dd/mm/yyyy HH:MM"), status ("AC" current, others replaced or
      cancelled), descricaoFundo, nomePregao}]}
  GET /fnet/publico/downloadDocumento?id=N
      -> the file itself (PDF for reports and notices, XML for the structured informes); some answers come as the
      file in base64 between quotes (unwrap).

Checked live on 2026-12-12 with one fund. One request per fund and listing.
"""

import base64
import binascii
import urllib.parse

from ..net import SourceError, get_json

SOURCE = "B3 Fundos.NET"
HOST = "fnet.bmfbovespa.com.br"
BASE = f"https://{HOST}/fnet/publico/"
LIST_LIMIT = 100
TIMEOUT = 60


def list_url(cnpj: str, limit: int = LIST_LIMIT) -> str:
    q = {"d": 0, "s": 0, "l": limit, "o[0][dataEntrega]": "desc", "tipoFundo": 1, "cnpjFundo": cnpj,
         "idCategoriaDocumento": 0, "idTipoDocumento": 0, "idEspecieDocumento": 0}
    return f"{BASE}pesquisarGerenciadorDocumentosDados?{urllib.parse.urlencode(q)}"


def document_url(doc_id: int) -> str:
    return f"{BASE}downloadDocumento?id={int(doc_id)}"


def _date(s: str | None) -> str | None:
    """'10/12/2026 21:27' -> '2026-12-10 21:27'; '30/11/2026' -> '2026-11-30'; '10/2026' -> '2026-10'."""
    day, _, hour = (s or "").strip().partition(" ")
    parts = day.split("/")
    if not all(p.isdigit() for p in parts) or len(parts) not in (2, 3) or len(parts[-1]) != 4:
        return None
    iso = "-".join(p.zfill(2) for p in reversed(parts))
    return f"{iso} {hour}" if hour else iso


def parse_listing(payload) -> list[dict]:
    """Current documents of a listing answer, newest delivery first. SourceError when the shape changed."""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise SourceError(SOURCE, "formato da lista do fnet mudou (sem 'data') / fnet list format changed (no 'data')")
    out = []
    for r in payload["data"]:
        if not isinstance(r, dict) or not isinstance(r.get("id"), int) or r.get("status", "AC") != "AC":
            continue
        out.append({"id": r["id"], "category": (r.get("categoriaDocumento") or "").strip(),
                    "type": (r.get("tipoDocumento") or "").strip(), "species": (r.get("especieDocumento") or "").strip(),
                    "reference": _date(r.get("dataReferencia")), "delivered": _date(r.get("dataEntrega")),
                    "fund": (r.get("descricaoFundo") or "").strip() or None, "url": document_url(r["id"])})
    out.sort(key=lambda d: d["delivered"] or "", reverse=True)
    return out


def listing(cnpj: str) -> list[dict]:
    digits = "".join(c for c in str(cnpj or "") if c.isdigit())
    if len(digits) != 14:
        raise ValueError("CNPJ inválido / invalid CNPJ")
    return parse_listing(get_json(list_url(digits), SOURCE, timeout=TIMEOUT))


def unwrap(data: bytes) -> bytes:
    """The file of a download answer: fnet sometimes sends it base64-encoded between quotes."""
    body = data.strip()
    if len(body) < 8 or body[:1] != b'"' or body[-1:] != b'"':
        return data
    try:
        return base64.b64decode(body[1:-1], validate=True)
    except (binascii.Error, ValueError):
        return data
