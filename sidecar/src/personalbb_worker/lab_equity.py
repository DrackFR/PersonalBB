"""Equity/credit research tools. Examples are invented and contain no user inputs."""
from datetime import date

from .calendar_br import business_days
from .lab_equity_credit import covenants, credit
from .lab_equity_events import guidance, mergers, offerings, revisions
from .lab_equity_imports import import_data
from .lab_equity_valuation import operating_bridge, peers

__all__ = ["TOOLS", "import_data"]


def _tool(title, description, run, **example):
    return {"title": title, "description": description, "example": example, "run": run}


def _peer(ticker, date, price, eps, cap, segment="Indústria", member=True):
    return dict(ticker=ticker, date=date, price=price, eps=eps, shares=cap/price, member=member,
                segment=segment, exposure="Brasil", source="Painel sintético "+date)


def _model(date, revenue, ebit, growth):
    return dict(date=date, source="DRE ilustrativa "+date, reported_revenue=revenue, reported_ebit=ebit, shares=10,
                debt=30, wacc=.12, g=.03, tax=.30, nwc=.10, da=.04, capex=.05, growth=growth)


def _segment(date, segment, volume, price, margin, mix=1):
    return dict(date=date, segment=segment, volume=volume, unit_price=price, margin=margin, mix=mix,
                fx=1, acquired_sales=0, source="Nota segmentada "+date)


def _clause(date, limit, text):
    return dict(id="DEMO-D1", date=date, effective=date, formula="net_debt_ebitda", limit=limit, frequency="trimestral",
                guarantee="Fiança", exceptions="Sem carência", required="leasing", confirmed=True,
                source="Escritura de exemplo "+date, quote=text)


def _offer(key, date, kind):
    return dict(id=key, ticker=key, date=date, type=kind, event="file", low=10, high=13, managers="Coordenador A",
                source="Aviso fictício "+key)


def _bond(code, spread):
    return dict(id=code, quote_date="2026-01-05", quote=99, spread_start_bp=spread, spread_end_bp=spread+30,
                indexer="pré", option="sem opção", face=100, coupon_rate=.12, accrual_start="2026-01-05",
                source="Simulação")


def _flows(code):
    """Pré debenture, 12% a.a. DU/252, 25% amortised in July and the rest at maturity (coupons to 6 decimals)."""
    out, balance, previous = [], 100.0, date(2026, 1, 5)
    for when, principal in ((date(2026, 7, 6), 25), (date(2027, 1, 5), 75)):
        coupon = round(balance*(1.12**(business_days(previous, when)/252)-1), 6)
        out.append(dict(id=code, date=when.isoformat(), coupon=coupon, principal=principal, loss=0))
        balance, previous = balance-principal, when
    return out


_A, _B = "2025-03-10", "2026-03-10"
TOOLS = {
    "05": _tool("Metas da administração", "Use uma série por id. Faixas na unidade declarada. Informe low e high ou "
                "um trecho como ‘entre 8 e 10%’. Confira o perímetro antes de marcar comparable.", guidance,
                as_of="2026-03-10", events=[
                    dict(id="meta1", date="2025-01-15", event="issue", ticker="DEMO3", metric="Margem EBIT", period="2025",
                         unit="%", speaker="Diretora financeira", segment="Consolidado", thesis="Expansão de margem",
                         source="RI, p. 4", quote="Projetamos margem EBIT entre 8 e 10%."),
                    dict(id="meta1", date="2025-06-10", event="revise", low=7, high=9, speaker="CEO",
                         source="Call, minuto 3", quote="Revemos a meta para 7% a 9%."),
                    dict(id="meta1", date="2026-03-03", event="actual", speaker="Diretora financeira", actual=6.8,
                         comparable=True, source="DFP, p. 2", quote="Margem EBIT realizada de 6,8%.")]),
    "09": _tool("Revisões pareadas", "Mesmo período, linha, unidade e horizonte. Registre estimate, withdraw e actual "
                "na primeira data conhecida. A divulgação encerra a janela de previsões.", revisions,
                start="2025-06-30", as_of="2026-03-10", ticker="DEMO3", period="2025", metric="receita",
                horizon="exercício de 2025", segment="consolidado", unit="BRL milhões", events=[
                    dict(date="2025-05-02", house="A", analyst="1", event="estimate", value=115, source="Nota A1"),
                    dict(date="2025-05-02", house="B", analyst="2", event="estimate", value=85, source="Nota B1"),
                    dict(date="2025-10-20", house="B", analyst="2", event="withdraw", source="Retirada B"),
                    dict(date="2025-12-08", house="A", analyst="1", event="estimate", value=112, source="Nota A2"),
                    dict(date="2026-03-02", event="actual", value=109, source="Primeira DFP")]),
    "12": _tool("Pares e mudança de estilo", "Importe duas fotos com preço, LPA e ações na mesma escala. Marque as "
                "saídas com member=false. Corte de valor em fração e tamanho em valor de mercado.", peers,
                ticker="DEMO3", start=_A, as_of=_B, small_cap=200, large_cap=1000, value_yield=.10, observations=[
                    _peer("DEMO3", _A, 20, 1.8, 850), _peer("B", _A, 10, 1, 100), _peer("C", _A, 20, 1, 550),
                    _peer("DEMO3", _B, 25, 3, 1062.5), _peer("B", _B, 10, 1, 100, "Comércio"),
                    _peer("C", _B, 20, 1, 550, member=False), _peer("D", _B, 10, -1, 350)]),
    "14": _tool("Ponte operacional e preço implícito", "Combine volumes, preços, mix, câmbio, margem e perímetro. "
                "Informe receitas e ações na mesma escala, taxas em fração e valor de mercado por ação.", operating_bridge,
                ticker="DEMO3", start=_A, as_of=_B, market_price=18, unit="BRL milhões / milhões de ações",
                years=5, consensus_revenue=160, consensus_date="2026-03-09", grid=[{"growth": g} for g in (0, .05, .1)],
                models=[_model(_A, 140, 24, .04), _model(_B, 161, 29.25, .06)], segments=[
                    _segment(_A, "A", 10, 10, .20), _segment(_A, "B", 5, 8, .10),
                    _segment(_B, "A", 11, 10, .21, 1.05), _segment(_B, "B", 5, 9, .11)]),
    "16": _tool("Folga contratual e refinanciamento", "Registre a escritura e aditivos por data. Confirme o texto "
                "e a fórmula. Ajustes obrigatórios separados por vírgula. Variação de EBITDA e rolagem em fração, CDI e "
                "prêmio em pontos-base. Valores financeiros na mesma unidade. O índice publicado vai na linha de financials.", covenants,
                issuer="DEMO3", as_of="2026-05-15", tested="2026-03-31", ebitda_shock=-.15, cdi_bp=75, refi_bp=60,
                refinance=.8, clauses=[_clause("2024-03-10", 3, "Dívida líquida sobre EBITDA ajustado até 3,0x."),
                                       _clause("2026-02-10", 3.1, "Aditivo eleva o limite para 3,1x.")],
                financials=[dict(date="2026-05-10", tested="2026-03-31", ebitda=95, cash=25, debt=300,
                                 interest=34, floating=180, published_ratio=2.75, published_id="DEMO-D1",
                                 source="ITR de exemplo")],
                adjustments=[dict(date="2026-05-10", tested="2026-03-31", code="leasing", field="ebitda", value=5,
                                  source="Nota 8")],
                maturities=[dict(date="2026-03-10", due="2026-12-31", amount=100, source="Escritura D1")]),
    "20": _tool("Fusões e ofertas de aquisição", "Contraprestação por ação-alvo em moeda única. Documente dividendos "
                "líquidos de ajustes. Use cenários datados após os termos vigentes. Fatos e hipóteses ficam separados.", mergers,
                target="ALVO3", buyer="COMP3", currency="BRL", as_of="2026-03-31", quote_date="2026-03-30",
                target_price=14, buyer_price=20, events=[
                    dict(date="2026-01-10", event="announce", cash=4, ratio=.5, adjustment=-.2, dividend=.5,
                         expected_date="2026-07-01", source="RI §1", quote="R$ 4 e meia ação, sujeitos a ajuste."),
                    dict(date="2026-03-25", event="approval", source="Ata §2", quote="Assembleia aprova a operação.")],
                scenarios=[dict(date="2026-03-31", case="close", resolution="2026-07-01", buyer_price=21, note="Sem atraso"),
                           dict(date="2026-03-31", case="delay", resolution="2026-09-01", buyer_price=19, note="Nova condição"),
                           dict(date="2026-03-31", case="break", resolution="2026-06-01", break_price=10, note="Sem operação")]),
    "21": _tool("Coortes de ofertas e IPOs", "Ano do protocolo. Informe oferta, estreia, retirada e preços ajustados "
                "com o mesmo benchmark por sessão. O retorno de estreia usa o preço sem ajuste.", offerings,
                as_of="2026-06-30", year=2026, events=[
                    _offer("A", "2026-01-10", "IPO"), _offer("B", "2026-01-15", "follow_on"),
                    dict(id="B", date="2026-01-28", event="withdraw", source="Comunicado B"),
                    dict(id="A", date="2026-02-02", event="price", price=12, extra_shares=10000, lockup_days=180,
                         source="Anúncio A"),
                    dict(id="A", date="2026-02-04", event="debut", close=13, adjusted_close=12.5, benchmark=100, source="Bolsa")],
                prices=[dict(id="A", session=1, date="2026-02-05", adjusted_close=13.25, benchmark=102, source="Série ajustada"),
                        dict(id="A", session=2, date="2026-02-06", adjusted_close=13.15, benchmark=103, source="Série ajustada")]),
    "22": _tool("Atribuição de retorno de crédito", "Curvas zero anuais em fração, DU/252 e spreads em pontos-base. "
                "Fluxos já projetados no cenário do indexador e das opções, por unidade. Caixa sem reinvestimento. "
                "Com face, coupon_rate e accrual_start, os juros de um título pré são reconstruídos e conferidos.", credit,
                start="2026-01-05", as_of="2026-07-06", reference="A", tenor_tolerance_du=42, duration_tolerance=.25,
                curve_source="Curvas hipotéticas", curve=[dict(du=0, start_rate=.09, end_rate=.095),
                                                          dict(du=300, start_rate=.1, end_rate=.105)],
                instruments=[_bond("A", 150), _bond("B", 190)], cashflows=_flows("A")+_flows("B")),
}
