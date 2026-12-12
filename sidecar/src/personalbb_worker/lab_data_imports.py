"""Opt-in data loads for LAB. No provider keys or personal data are returned implicitly."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import urlparse

from . import config, net
from .lab_data_common import field, number
from .sources import anp_prod

_ANTT = ("https://dados.antt.gov.br/dataset/438a5184-09db-49a3-88c8-0bad418b4409/resource/"
         "c2854ec9-1cc5-4554-a1ae-96c5f37b5df6/download/producao_origem_destino_2026.csv")


def _security(p):
    s = field(p, "ticker").upper()
    if not re.fullmatch(r"[A-Z0-9.]{1,20}", s):
        raise ValueError("Confira o código do ativo")
    return s


def _forecast(p):
    from . import altd

    ticker = _security(p)
    res = altd.h_kpi({"kpi": p.get("kpi") or "revenue", "metric": p.get("metric") or None}, ticker)
    idle = res.get("open") or {}
    if idle.get("estimate_adj") is None:
        raise ValueError("ALTD sem estimativa em aberto. Configure uma métrica com série disponível.")
    seen = net.now_iso()
    uid = ticker + " " + idle["end"]
    # Zero y/y is the seasonal naïve forecast. Never infer historical consensus availability from today's series.
    return {"source_note": "ALTD · projeção atual. Referência = mesmo valor do ano anterior. "
                           "Preencha scheduled com a data prevista antes de congelar. Informe actual e released após a divulgação.",
            "source_fixture": bool(res.get("fixture") or res.get("synthetic")),
            "kpi": res["kpi"]["id"], "unit": "variação anual em fração",
            "observations": [dict(id=uid, company=ticker, period=idle["end"], cutoff=seen,
                                  scheduled=p.get("scheduled") or "", baseline=0, baseline_at=seen,
                                  own=None, own_at="", consensus=idle.get("consensus"), consensus_at=seen,
                                  actual=None, released="")],
            "signals": [dict(id=uid, source=res["metric"]["id"], value=idle["estimate_adj"], weight=1,
                             cost=0, available=seen, received=seen)]}


def _rail(p):
    if config.MODE == "fixtures":
        raise ValueError("SIADE requer modo conectado. Para teste, use o exemplo local.")
    net.MIN_INTERVAL.setdefault("ANTT SIADE", 1.0)
    raw = net.get_bytes(_ANTT, "ANTT SIADE", timeout=30)
    text = anp_prod._decode(raw)
    if not text.startswith("Mes_Ano;Ferrovia;Mercadoria_ANTT;"):
        raise ValueError("Arquivo ANTT em formato diferente do SIADE esperado")
    now = net.now_iso()[:10]
    return dict(asof=now, rail_known=now, antt_csv=text, rail=[], ownership=[], corridors=[],
                port_t=[], export_t=[], reported_tku=[], railway="", cargo="", origin="", destination="",
                source_note="SIADE 2026 · captura de hoje. Informe ligações comprovadas para comparar modais. " + _ANTT)


def _copom(p):
    from . import cbank

    n = field(p, "meeting")
    if not re.fullmatch(r"[1-9]\d{0,3}", n):
        raise ValueError("Número de reunião inválido")
    doc = cbank.h_copom_doc({}, "comunicado", n)
    try:
        old = cbank.h_copom_doc({}, "comunicado", str(int(n) - 1)) if int(n) > 1 else {}
    except (LookupError, net.SourceError):
        old = {}
    rate = re.search(r"(\d{1,2},\d{1,2})\s*%", doc["title"])
    change = float(rate[1].replace(",", ".")) if rate else None

    def full(d):
        return "\n".join(row["text"] for row in d.get("blocks", []))

    return dict(minutes=30, meetings=[dict(id=n, published="", publication_date=doc.get("published") or doc["date"],
                                           decision_pct=change, implied_pct=None, implied_at="", source=doc["url"],
                                           previous=full(old), text=full(doc))],
                sessions=[], quotes=[], news=[], source_note="BCB · confira a decisão. Preencha o horário oficial com "
                "fuso, a taxa implícita prévia, o calendário e as cotações. A fonte pode informar só a data.")


def _holdings(p):
    from . import cvmfunds

    ticker = _security(p)
    withdrawal = number(p, "redemption", 0.1, lo=0, hi=1)
    res = cvmfunds.holders(ticker, p.get("period") or None)
    now = net.now_iso()[:10]
    funds, holdings = [], []
    for item in res.get("holders", []):
        weight, value = item.get("pct_pl"), item.get("value")
        if not weight or not value or not 0 < weight <= 1 or value <= 0:
            continue
        key = item["cnpj"]
        funds.append(dict(fund=key, nav=value / weight, cash=None, redemption=withdrawal,
                          date=res["date"], known=(res.get("ingested_at") or now)[:10]))
        holdings.append(dict(fund=key, asset=ticker, is_fund=False, value=value, inferred=False))
    if not funds:
        raise ValueError("FHLD sem posição e PL utilizáveis. Carregue a competência no FHLD.")
    return dict(source_fixture=bool(res.get("fixture")), asof=now, funds=funds, holdings=holdings,
                volume=[], source_note="CVM CDA · recorte direto de um ativo. Caixa desconhecido. "
                "Preencha volume em reais e inclua fundos intermediários se houver cotas. Data de captura usada como disponibilidade.")


def _production(p):
    if config.MODE == "fixtures":
        raise ValueError("Importação ANP requer modo conectado. Use o exemplo local no modo de testes.")
    ticker = _security(p)
    if ticker not in anp_prod.PRODUCERS:
        raise ValueError("Use uma empresa com CNPJ no cadastro do SKPI ANP")
    today = datetime.now(timezone.utc).date()
    year = str(p.get("year") or today.year)
    if not year.isdigit() or len(year) != 4 or not today.year - 2 <= int(year) <= today.year:
        raise ValueError("O importador ANP aceita os últimos três anos. Para outros períodos, use CSV.")
    shares = anp_prod.parse_concessionarios(net.get_bytes(anp_prod.CONC_URL, anp_prod.SOURCE, timeout=30))
    current = {f: owners[ticker] for f, owners in shares.items() if ticker in owners}
    if not current:
        raise ValueError("Nenhum campo no cadastro atual")
    urls = sorted({u for u in anp_prod._discover_csv_urls(int(year)) if year in u
                   and urlparse(u).scheme == "https" and urlparse(u).netloc in ("www.gov.br", "gov.br")})
    if not urls or len(urls) > 8:
        raise ValueError("Confira os arquivos publicados pela ANP para o ano solicitado")
    data = {}
    for u in urls:
        part = anp_prod.parse_production_csv(net.get_bytes(u, anp_prod.SOURCE, timeout=60))
        for ym, fields in part.items():
            if not ym.startswith(year):
                continue
            for name, (oil, gas) in fields.items():
                if name not in current:
                    continue
                row = data.setdefault((ym, name), dict(field=name, month=ym[:4] + "-" + ym[4:], oil_m3=0, gas_mm3=0))
                row["oil_m3"] += oil
                row["gas_mm3"] += gas
    if not data:
        raise ValueError("Sem produção para os campos atuais no ano pedido")
    now = net.now_iso()[:10]
    stakes = [{"company": ticker, "field": f, "from": now, "until": "", "stake": weight, "operator": None,
               "known": now, "source": anp_prod.CONC_URL} for f, weight in current.items()]
    return dict(company=ticker, asof=now, structure_date=now, anp_csv="", file_known=now,
                production=[dict(known=now, **r) for r in data.values()], stakes=stakes, reports=[],
                source_note="ANP · apenas campos da estrutura atual. Uso comparável. Cadastre cessões e campos "
                "alienados antes de usar o histórico. Vigências anteriores continuam sem atribuição.")


def _ledger(p):
    from . import ledger

    if p.get("confirm_ledger") is not True:
        raise ValueError("Confirme a leitura do seu livro local")
    records = ledger.entries()
    reversed_ids = {x["reverses_id"] for x in records if x.get("reverses_id")}
    events = [dict(id=str(r["id"]), date=r["trade_date"], account=r["account"], ticker=r.get("ticker") or "",
                   currency=r["currency"], kind=r["kind"], qty=r["qty"], price=r["price"], amount=r["amount"])
              for r in records if r["kind"] != "REVERSAL" and r["id"] not in reversed_ids]
    return dict(ledger=events, statement=[], statement_text="", pdf_base64="",
                source_note="Lançamentos ativos do LEDGER. Relacione o id do extrato ao id local antes de conferir.")


_NAMES = {"04": "ALTD", "07": "ANTT SIADE", "17": "BCB Copom", "19": "CVM FHLD", "23": "ANP", "28": "LEDGER"}


def load(tool_id, params):
    sources = {"04": _forecast, "07": _rail, "17": _copom, "19": _holdings, "23": _production, "28": _ledger}
    if tool_id not in sources or not isinstance(params, dict):
        raise ValueError("Use uma fonte admitida e parâmetros de importação válidos")
    try:
        result = sources[tool_id](params)
    except net.SourceError:
        raise ValueError(f"{_NAMES[tool_id]}: fonte indisponível agora. Tente mais tarde ou cole o arquivo") from None
    except LookupError as exc:
        if isinstance(exc, (KeyError, IndexError)):
            # A missing key means the source changed shape; never fill the gap with an invented value.
            raise ValueError(f"{_NAMES[tool_id]}: resposta em formato inesperado. Nada foi importado") from None
        raise ValueError(f"{_NAMES[tool_id]}: dado não encontrado. Confira os parâmetros") from None
    except (TypeError, AttributeError):
        raise ValueError(f"{_NAMES[tool_id]}: resposta em formato inesperado. Nada foi importado") from None
    result["source_fixture"] = bool(result.get("source_fixture") or config.MODE == "fixtures")
    return result
