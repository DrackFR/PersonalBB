"""Portal da Transparência (CGU) — API de dados: federal executive contracts with a supplier (contratos/cpf-cnpj) and
payments to it (despesas/documentos-por-favorecido, phase 3 = payment). Needs a free key (e-mail sign-up), sent in
the header `chave-api-dados`; secret PORTAL_TRANSPARENCIA_KEY. Limits: 90 requests a minute from 06:00 to 23:59,
300 at night; pages of 15 rows. The worker spaces calls by MIN_GAP seconds and reads at most MAX_PAGES pages."""

import re
import urllib.parse

from .. import net, secrets
from ..net import SourceError

SOURCE = "Portal da Transparência"
BASE = "https://api.portaldatransparencia.gov.br/api-de-dados"
SECRET = "PORTAL_TRANSPARENCIA_KEY"
MIN_GAP = 0.7
MAX_PAGES = 10
net.MIN_INTERVAL.setdefault(SOURCE, MIN_GAP)


def has_key() -> bool:
    return bool(secrets.get(SECRET))


def _get(path: str, params: dict):
    key = secrets.get(SECRET)
    if not key:
        raise SourceError(SOURCE, secrets.no_key_text(SECRET))
    url = f"{BASE}{path}?{urllib.parse.urlencode(params)}"
    return net.get_json(url, SOURCE, headers={"chave-api-dados": key, "Accept": "application/json"})


def _pages(path: str, params: dict, max_pages: int = MAX_PAGES) -> tuple[list[dict], bool]:
    """(rows, truncated)."""
    out = []
    for page in range(1, max_pages + 1):
        rows = _get(path, {**params, "pagina": page})
        if not isinstance(rows, list) or not rows:
            return out, False
        out += [r for r in rows if isinstance(r, dict)]
        if len(rows) < 15:
            return out, False
    return out, True


def _g(d, *path):
    for p in path:
        if not isinstance(d, dict):
            return None
        d = d.get(p)
    return d


def _num(x) -> float | None:
    if isinstance(x, (int, float)):
        return float(x)
    if isinstance(x, str) and x.strip():
        s = x.strip().replace("R$", "").strip()
        if "," in s:
            s = s.replace(".", "").replace(",", ".")
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _date(s) -> str | None:
    s = str(s or "").strip()
    if m := re.match(r"^(\d{2})/(\d{2})/(\d{4})", s):
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    return s[:10] or None


def contract_row(r: dict) -> dict:
    ug = r.get("unidadeGestora") or {}
    org = ug.get("orgaoMaximo") or ug.get("orgaoVinculado") or {}
    return {
        "source": "CGU", "id": r.get("id"), "number": r.get("numero"), "object": (r.get("objeto") or "").strip() or None,
        "agency": org.get("nome") or ug.get("nome"), "agency_code": org.get("sigla") or org.get("codigo"),
        "unit": ug.get("nome"), "sphere": "Federal", "uf": None,
        "signed": _date(r.get("dataAssinatura")), "start": _date(r.get("dataInicioVigencia")), "end": _date(r.get("dataFimVigencia")),
        "value": _num(r.get("valorFinalCompra")) or _num(r.get("valorInicialCompra")),
        "modality": _g(r, "compra", "modalidadeCompra") or r.get("modalidadeCompra"),
        "supplier": _g(r, "fornecedor", "nome"), "supplier_doc": re.sub(r"\D", "", str(_g(r, "fornecedor", "cnpjFormatado") or _g(r, "fornecedor", "cpfCnpj") or "")) or None,
        "url": f"https://portaldatransparencia.gov.br/contratos/{r.get('id')}" if r.get("id") else None,
    }


def contracts(cnpj14: str, max_pages: int = MAX_PAGES) -> tuple[list[dict], bool]:
    rows, more = _pages("/contratos/cpf-cnpj", {"cpfCnpj": cnpj14}, max_pages)
    return [contract_row(r) for r in rows], more


def payment_row(r: dict) -> dict:
    return {"source": "CGU", "date": _date(r.get("data")), "document": r.get("documento") or r.get("documentoResumido"),
            "value": _num(r.get("valor")), "agency": r.get("orgaoSuperior") or r.get("orgao") or _g(r, "orgao", "nome"),
            "unit": r.get("ug") or r.get("unidadeGestora"), "element": r.get("elemento") or r.get("elementoDespesa"),
            "phase": r.get("fase")}


def payments(cnpj14: str, year: int, max_pages: int = 5) -> tuple[list[dict], bool]:
    rows, more = _pages("/despesas/documentos-por-favorecido", {"codigoPessoa": cnpj14, "fase": 3, "ano": year}, max_pages)
    return [payment_row(r) for r in rows], more


def test() -> str:
    rows = _get("/contratos/cpf-cnpj", {"cpfCnpj": "33000167000101", "pagina": 1})
    return f"contratos federais da Petrobras (pág. 1): {len(rows) if isinstance(rows, list) else 0}"
