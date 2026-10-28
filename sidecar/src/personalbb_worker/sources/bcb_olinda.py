"""BCB Olinda OData services (open data, ODbL, no key): PTAX fixings and Focus market expectations.

PTAX: every bulletin of the day (Abertura ≈10h, Intermediário ≈11h/12h/13h and Fechamento ≈13h10 BRT, the
mean of the four consultations — Circular 3.506). Rates are BRL per unit of currency; paridades are
against the US dollar.
Focus: daily statistics of the market survey, released weekly (Monday morning) with data up to the
previous Friday. baseCalculo 0 = answers given in the last 30 days, 1 = last 5 business days.
"""

import urllib.parse
from datetime import date

from ..net import get_json

BASE = "https://olinda.bcb.gov.br/olinda/servico"
SOURCE_PTAX = "BCB PTAX"
SOURCE_FOCUS = "BCB Focus"
URL_PTAX = "https://dadosabertos.bcb.gov.br/dataset/taxas-de-cambio-todos-os-boletins-diarios"
URL_FOCUS = "https://dadosabertos.bcb.gov.br/dataset/expectativas-mercado"

# PTAX/v1/odata/Moedas: the only currencies with a PTAX fixing.
PTAX_CCYS = {"USD": "Dólar dos EUA", "EUR": "Euro", "GBP": "Libra esterlina", "JPY": "Iene", "CHF": "Franco suíço",
             "CAD": "Dólar canadense", "AUD": "Dólar australiano", "DKK": "Coroa dinamarquesa",
             "NOK": "Coroa norueguesa", "SEK": "Coroa sueca"}
BULLETIN = {"Abertura": "OPEN", "Intermediário": "MID", "Fechamento": "CLOSE"}


def _get(service: str, path: str, params: dict, source: str) -> list[dict]:
    q = urllib.parse.urlencode({**params, "$format": "json"}, quote_via=urllib.parse.quote, safe="@'(),$")
    return get_json(f"{BASE}/{service}/versao/v1/odata/{path}?{q}", source, timeout=90)["value"]


def bulletin(r: dict) -> dict:
    ts = r["dataHoraCotacao"]  # "2026-10-27 13:05:26.521898", Brasília time
    return {"date": ts[:10], "time": ts[11:16], "type": BULLETIN.get(r.get("tipoBoletim"), r.get("tipoBoletim") or "CLOSE"),
            "bid": r.get("cotacaoCompra"), "ask": r.get("cotacaoVenda"),
            "par_bid": r.get("paridadeCompra"), "par_ask": r.get("paridadeVenda")}


def ptax(ccy: str, start: date, end: date, closing_only: bool = False) -> list[dict]:
    """All bulletins (or closings only) of one currency between two dates, oldest first."""
    params = {"@moeda": f"'{ccy}'", "@dataInicial": f"'{start:%m-%d-%Y}'", "@dataFinalCotacao": f"'{end:%m-%d-%Y}'"}
    if closing_only:
        params["$filter"] = "tipoBoletim eq 'Fechamento'"
    rows = _get("PTAX", "CotacaoMoedaPeriodo(moeda=@moeda,dataInicial=@dataInicial,dataFinalCotacao=@dataFinalCotacao)",
                params, SOURCE_PTAX)
    return sorted((bulletin(r) for r in rows), key=lambda b: (b["date"], b["time"], b["type"] == "CLOSE"))


def focus(entity: str, filt: str, select: str | None = None, orderby: str | None = None) -> list[dict]:
    """Rows of a Focus entity (ExpectativasMercadoAnuais, ExpectativasMercadoSelic, …) matching an OData filter."""
    params = {"$filter": filt}
    if select:
        params["$select"] = select
    if orderby:
        params["$orderby"] = orderby
    return _get("Expectativas", entity, params, SOURCE_FOCUS)
