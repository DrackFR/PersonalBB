"""Tesouro Nacional auction results (AUCT BR), keyless, from the BCB's Selic open data (Olinda OData, ODbL).

Service leiloes_selic/v1, function leiloesTitulosPublicos — every public-securities auction settled in Selic since
2007-11-12 ("Ofpub — Oferta Pública"), checked live on 2026-11-10. The function must be called with all eight
parameter aliases in the path (unbound ones are ignored); a call naming only the two dates is refused with HTTP 400.
One row per (auction, maturity):

  dataMovimento, dataLiquidacao, edital, tipoPublico (TodoMercado | SomenteDealerApto), prazo (calendar days),
  codigoTitulo (Selic code: 100000 LTN, 950199 NTN-F, 760199 NTN-B, 210100 LFT), dataVencimento,
  tipoOferta (Venda = Treasury sells/issues; Compra = buyback; Troca = exchange), ofertante (Tesouro Nacional | Banco
  Central), quantidadeOfertada / quantidadeAceita (units, first round), …SegundaRodada (dealers' second round),
  cotacaoMedia / cotacaoCorte (PU, R$), taxaMedia / taxaCorte (% a.a.; LFT: spread over Selic), financeiro (R$ millions,
  both rounds), quantidadeLiquidada.

A maturity offered with nothing accepted comes back with rates, PUs and financeiro = 0: those are "no award", never
zero rates (rates become None). Selic does not publish the quantity BID, so there is no Brazilian bid-to-cover here:
accepted ÷ offered is shown under that name and only that name.

Tesouro Transparente's own dataset "Leilões de títulos" (CKAN) and apiapex.tesouro.gov.br were both HTTP 503 on
2026-11-10, so they are not used.
"""

import math
import urllib.parse
from datetime import date

from .. import config
from ..kvcache import cached
from ..net import SourceError, get_json

SOURCE = "BCB Selic (leilões)"
BASE = "https://olinda.bcb.gov.br/olinda/servico/leiloes_selic/versao/v1/odata"
PAGE = "https://dadosabertos.bcb.gov.br/dataset/leiloes-selic"
PARAMS = ("dataMovimentoInicio", "dataMovimentoFim", "dataLiquidacao", "codigoTitulo", "dataVencimento", "edital",
          "tipoPublico", "tipoOferta")
TTL_CURRENT = 2 * 3600       # the current year: results appear the afternoon of the auction
TTL_PAST = 7 * 24 * 3600     # closed years do not change
TITLES = {"100000": "LTN", "950199": "NTN-F", "760199": "NTN-B", "210100": "LFT"}
OFFER = {"Venda": "sale", "Compra": "buyback", "Troca": "exchange"}


def _num(v) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def title_of(code: str | None) -> str:
    return TITLES.get(str(code or ""), f"Selic {code}")


def parse(row: dict) -> dict:
    off, acc = _num(row.get("quantidadeOfertada")), _num(row.get("quantidadeAceita"))
    off2, acc2 = _num(row.get("quantidadeOfertadaSegundaRodada")), _num(row.get("quantidadeAceitaSegundaRodada"))
    fin = _num(row.get("financeiro"))
    awarded = bool(acc) or bool(acc2)
    pos = lambda v: v if awarded and v is not None and v != 0 else None  # 0 = nothing accepted, not a 0% rate
    return {
        "id": row.get("id"), "date": (row.get("dataMovimento") or "")[:10] or None,
        "settle": (row.get("dataLiquidacao") or "")[:10] or None, "notice": row.get("edital"),
        "audience": row.get("tipoPublico"), "days": row.get("prazo"), "code": row.get("codigoTitulo"),
        "title": title_of(row.get("codigoTitulo")), "maturity": (row.get("dataVencimento") or "")[:10] or None,
        "offer": OFFER.get(row.get("tipoOferta"), row.get("tipoOferta")), "issuer": row.get("ofertante"),
        "offered": off, "accepted": acc, "offered_2": off2, "accepted_2": acc2,
        "accept_ratio": None if not off or acc is None else acc / off,
        "pu_avg": pos(_num(row.get("cotacaoMedia"))), "pu_cut": pos(_num(row.get("cotacaoCorte"))),
        "rate_avg": pos(_num(row.get("taxaMedia"))), "rate_cut": pos(_num(row.get("taxaCorte"))),
        "financial_mm": fin, "awarded": awarded,
    }


def _url(start: str, end: str) -> str:
    path = "leiloesTitulosPublicos(" + ",".join(f"{p}=@{p}" for p in PARAMS) + ")"
    q = urllib.parse.urlencode({"@dataMovimentoInicio": f"'{start}'", "@dataMovimentoFim": f"'{end}'", "$format": "json"},
                               quote_via=urllib.parse.quote, safe="@'$")
    return f"{BASE}/{path}?{q}"


def year(y: int) -> tuple[list[dict], str | None, bool]:
    """All auctions of one calendar year (current year up to today), parsed."""
    if config.MODE == "fixtures":
        raise LookupError("AUCT: modo fixtures não tem leilões do Tesouro (fonte online) / AUCT: fixtures mode has no Treasury auctions (online source)")
    today = date.today()
    end = min(date(y, 12, 31), today).isoformat()

    def fetch():
        d = get_json(_url(f"{y}-01-01", end), SOURCE, timeout=90)
        if not isinstance(d, dict) or not isinstance(d.get("value"), list):
            raise SourceError(SOURCE, "resposta inesperada do serviço leiloes_selic / unexpected response from the leiloes_selic service")
        return [parse(r) for r in d["value"]]
    return cached(f"auct:br:{y}", TTL_CURRENT if y >= today.year else TTL_PAST, fetch)
