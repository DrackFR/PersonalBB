"""Research lab: data quality, physical activity, portfolio stress and reconciliation."""

from functools import wraps

from .lab_data_common import finite
from .lab_data_events import copom, score_sources
from .lab_data_physical import corridors, oil, physical_exposure
from .lab_data_portfolio import choices, fund_pressure
from .lab_data_reconcile import reconcile


def _guarded(run):
    """Same contract as run; arithmetic overflow and NaN/inf become short pt-BR ValueErrors."""
    @wraps(run)
    def call(data):
        if not isinstance(data, dict):
            raise ValueError("Entrada: informe um objeto JSON")
        try:
            result = run(data)
        except (OverflowError, ZeroDivisionError) as exc:
            raise ValueError("Valores fora da escala numérica. Confira unidades e magnitudes") from exc
        return finite(result)
    return call


def _tool(title, description, example, run):
    return {"title": title, "description": description, "example": example, "run": _guarded(run)}


def import_data(tool_id, params):
    from .lab_data_imports import load
    return load(tool_id, params)


def _transaction(i, kind, ticker="", qty=0, price=0, amount=0):
    return dict(id=i, date="2026-01-05", account="A", currency="BRL", kind=kind, ticker=ticker,
                qty=qty, price=price, amount=amount)


TOOLS = {
    "04": _tool("Valor incremental dos sinais",
                "Cada id liga uma previsão à sua referência e aos sinais. Use o primeiro resultado, horários ISO com fuso "
                "e pesos congelados. Previsão = baseline + soma de value × weight. Custo por observação.",
                dict(kpi="Receita consolidada", unit="R$ milhões",
                     observations=[dict(id="A1", company="EXEMPLO", period="2026T1",
                                        cutoff="2026-04-15T18:00Z", scheduled="2026-05-05T18:00Z",
                                        baseline=100, baseline_at="2026-04-10T16:00Z",
                                        own=105, own_at="2026-04-09T18:00Z",
                                        consensus=103, consensus_at="2026-04-13T18:00Z",
                                        actual=107, released="2026-05-05T18:30Z")],
                     signals=[dict(id="A1", source="índice setorial", value=8, weight=0.5, cost=2,
                                   available="2026-04-11T12:00Z", received="2026-04-11T12:01Z"),
                              dict(id="A1", source="tráfego", value=2, weight=1, cost=3,
                                   available="2026-04-12T12:00Z", received="2026-04-13T12:00Z")]), score_sources),
    "07": _tool("Corredores de carga",
                "Importe CSV SIADE original, com data da primeira captura em rail_known. Filtre por railway, cargo, "
                "origin e destination. Compare toneladas e TKU em tabelas separadas. Datas until são exclusivas.",
                dict(asof="2026-04-30", rail_known="2026-03-14", railway="", cargo="", origin="", destination="",
                     antt_csv="", rail=[dict(Mes_Ano="01/2026", Ferrovia="F1", Mercadoria_ANTT="Soja",
                                            Estacao_Origem="A", UF_Origem="MT", Estacao_Destino="B", UF_Destino="SP",
                                            TU="1.000", TKU="750.000")],
                     ownership=[{"asset":"F1", "company":"EXEMPLO", "from":"2025-01-01", "until":"",
                                 "known":"2025-01-02", "evidence":"Contrato ilustrativo", "confirmed":True}],
                     corridors=[{"asset":"F1", "corridor":"Sul", "cargo":"Soja", "destination":"B/SP",
                                 "from":"2025-01-01", "until":"", "known":"2025-01-02", "evidence":"Trajeto documentado"}],
                     port_t=[dict(month="2026-01", corridor="Sul", asset="P1", cargo="Soja", value=880,
                                  known="2026-02-16", source="ANTAQ · exemplo")],
                     export_t=[dict(month="2026-01", corridor="Sul", asset="Alfândega", cargo="Soja",
                                    value=775, known="2026-02-10", source="Comex · exemplo")],
                     reported_tku=[dict(month="2026-01", corridor="Sul", asset="F1", cargo="Soja",
                                        value=740000, known="2026-02-06", source="RI · exemplo")]), corridors),
    "13": _tool("Atribuição das decisões",
                "Reconstrua patrimônio da política, da decisão e da execução. Fluxos externos por sessão, "
                "pesos e juros em fração, preços sem reinvestimento e dividendos por ação. Vendas usam qty negativa.",
                dict(currency="BRL",
                     sessions=[dict(date="2026-01-05", flow=1000, cash_return=0),
                               dict(date="2026-01-06", flow=0, cash_return=0.001)],
                     prices=[dict(date="2026-01-05", ticker="ABC3", close=10, dividend=0),
                             dict(date="2026-01-06", ticker="ABC3", close=12, dividend=0.4)],
                     policy=[dict(date="2026-01-05", known="2026-01-03", ticker="ABC3", weight=0.60)],
                     orders=[dict(id="1", ticker="ABC3", decision="2026-01-05", decision_price=10,
                                  fill="2026-01-06", fill_price=11, qty=80, filled_qty=75, fees=2)],
                     proxies=[{"ticker":"ABC3","proxy":"ETF","from":"2025-01-01","until":"2026-01-01",
                               "known":"2024-12-20","source":"política v1","ratio":1}]), choices),
    "15": _tool("Choques em ativos físicos",
                "Especifique participações, exposição, interrupção, substituição e dependência em frações. "
                "Use service para elos sobrepostos, deixe dependency vazia se incerta. until exclui a data final.",
                dict(date="2026-01-05", asof="2026-01-06",
                     links=[{"company":"EXEMPLO","asset":"Terminal","service":"Embarques","stake":0.8,
                             "exposure":0.4,"dependency":0.7,"substitute":0.2,"confirmed":True,
                             "from":"2025-01-01","until":"","known":"2025-01-02","evidence":"RI · ilustrativo",
                             "lat":-23.9,"lon":-46.3},
                            {"company":"EXEMPLO","asset":"Pátio","service":"Embarques","stake":1,
                             "exposure":0.4,"dependency":None,"substitute":0.5,"confirmed":True,
                             "from":"2025-01-01","until":"","known":"2025-01-02","evidence":"Contrato ilustrativo"}],
                     shocks=[dict(asset="Terminal", outage=0.4), dict(asset="Pátio", outage=0.8)]), physical_exposure),
    "17": _tool("Laboratório do Copom",
                "Use horários reais de publicação, sessões completas e cotações ISO com fuso. Taxas em % "
                "e reações em pontos-base. Uma série por vértice, setor ou par. Informe notícias concorrentes.",
                dict(minutes=30,
                     meetings=[dict(id="A", published="2026-01-14T18:35-03:00", decision_pct=12.25,
                                    implied_pct=12.10, implied_at="2026-01-14T17:55-03:00", source="BCB · exemplo",
                                    previous="Manter a taxa em 12%.", text="Elevar a taxa para 12,25%.")],
                     sessions=[dict(calendar="DI", open="2026-01-14T09:00-03:00", close="2026-01-14T18:00-03:00"),
                               dict(calendar="DI", open="2026-01-15T09:00-03:00", close="2026-01-15T18:00-03:00")],
                     quotes=[dict(instrument="DI 1A", calendar="DI", type="rate_pct",
                                  at="2026-01-14T17:59-03:00", value=12.5),
                             dict(instrument="DI 1A", calendar="DI", type="rate_pct",
                                  at="2026-01-15T09:01-03:00", value=12.6)],
                     news=[dict(at="2026-01-15T10:00-03:00", title="Indicador externo")]), copom),
    "19": _tool("Resgate simultâneo de fundos",
                "Informe PL, caixa, posição e volume diário em moeda, resgate em fração. Marque cotas com "
                "is_fund, posições inferidas com inferred. Sem caixa conhecido o cenário usa o limite superior.",
                dict(asof="2026-03-01",
                     funds=[dict(fund="FIC", nav=100, cash=0, redemption=0.25, date="2026-01-31", known="2026-02-20"),
                            dict(fund="F1", nav=200, cash=20, redemption=0.10, date="2026-01-31", known="2026-02-22")],
                     holdings=[dict(fund="FIC", asset="F1", is_fund=True, value=100, inferred=False),
                               dict(fund="F1", asset="ABC3", is_fund=False, value=180, inferred=False)],
                     volume=[dict(asset="ABC3", adv=100, known="2026-02-28")]), fund_pressure),
    "23": _tool("Produção por participação vigente",
                "Produção mensal por campo. Óleo com condensado em m³, gás em milhares de m³. Participação "
                "em fração, until exclusiva. Em anp_csv, cole o CSV por poço e preencha file_known.",
                dict(company="PETR4", asof="2026-09-30", structure_date="2026-09-30",
                     anp_csv="", file_known="2026-08-30",
                     production=[dict(month="2026-01", field="A", oil_m3=31000, gas_mm3=0,
                                      known="2026-02-28", offline_days=1, capacity_boe_day=8000),
                                 dict(month="2026-07", field="A", oil_m3=31000, gas_mm3=0,
                                      known="2026-08-30", offline_days=0, capacity_boe_day=8000)],
                     stakes=[{"company":"PETR4","field":"A","from":"2025-01-01","until":"2026-07-01",
                              "known":"2025-01-01","stake":1,"operator":True,"source":"cessão ilustrativa"},
                             {"company":"PETR4","field":"A","from":"2026-07-01","until":"",
                              "known":"2026-06-29","stake":0.5,"operator":False,"source":"cessão ilustrativa"}],
                     reports=[dict(company="PETR4", month="2026-07", attributable_boe_day=3100,
                                   known="2026-08-01", source="RI · ilustrativo")]), oil),
    "28": _tool("Conciliação de custódia",
                "Somente leitura. Use statement ou substitua por PDF textual ou extrato delimitado por ;. "
                "Configure a ordem das colunas. IDs estáveis por conta e moeda. Informe taxas em separado.",
                dict(columns="id date account currency kind ticker qty price amount", statement_text="", pdf_base64="",
                     statement=[_transaction("1","DEPOSIT", amount=500), _transaction("2","BUY","ABC3",10,12)],
                     ledger=[_transaction("1","DEPOSIT", amount=500), _transaction("2","BUY","ABC3",10,11.5)]),
                reconcile),
}
