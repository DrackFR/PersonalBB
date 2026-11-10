"""FLDS: data dictionary of every field the terminal shows — what it is, unit, frequency, markets,
source, whether it is provided by the source, computed in-house or third-party, and where to see it.

Security and portfolio fields are described here; macro series and fundamentals are read from the
modules that own them (bcb.CATALOG, fred.CATALOG, ecst.BR_PANEL, focus.INDICATORS, comps.METRICS,
ratios.ROWS), so the dictionary follows those catalogues when they change.
"""

import unicodedata

BR, US, CR, ALL = "B3", "EUA", "Cripto", "B3 · EUA · Cripto"

# (id, pt, en, category, unit, freq, markets, source, kind, function, definition pt, definition en)
STATIC = [
    ("PX_LAST", "Último preço / fechamento", "Last price / close", "Preço", "moeda", "D / intradiário", ALL,
     "COTAHIST (importado) · brapi · Tiingo · Finnhub · Coinbase/Binance", "fonte", "CHART",
     "Fechamento diário; COTAHIST importado tem prioridade sobre a brapi nas datas em comum.",
     "Daily close; imported COTAHIST wins over brapi on overlapping dates."),
    ("PX_OHLC", "Abertura, máxima, mínima", "Open, high, low", "Preço", "moeda", "D", ALL, "mesmas do PX_LAST", "fonte", "CHART CANDLE",
     "Barras diárias completas.", "Full daily bars."),
    ("PX_VOLUME", "Volume", "Volume", "Preço", "ações / contratos", "D", ALL, "mesmas do PX_LAST", "fonte", "CHART",
     "Quantidade negociada no dia.", "Quantity traded in the day."),
    ("PX_INTRADAY", "Barras intradiárias", "Intraday bars", "Preço", "moeda", "1m–90m", ALL, "brapi Pro · Coinbase/Binance",
     "fonte", "CHART 5MIN", "Barras de 1 a 90 minutos (brapi Pro para B3).", "1- to 90-minute bars (brapi Pro for B3)."),
    ("PX_ADJ", "Preço ajustado por proventos", "Dividend-adjusted price", "Preço", "moeda", "D", BR, "calculado sobre brapi",
     "calculado", "CHART ADJ", "Fator 1 − D/P aplicado às datas até a data-com.", "Factor 1 − D/P applied up to the cum date."),
    ("DVD_CASH", "Proventos em dinheiro", "Cash distributions", "Proventos", "moeda por ação", "evento", f"{BR} · {US}",
     "brapi (dividendos, JCP, rendimentos) · Tiingo divCash", "fonte", "DIV",
     "Valor bruto por ação atual; JCP antes do IR de 15%.", "Gross amount per current share; JCP before 15% tax."),
    ("DVD_SPLIT", "Desdobramentos, grupamentos, bonificações", "Splits, reverse splits, bonuses", "Proventos", "fator",
     "evento", f"{BR} · {US}", "brapi stockDividends · Tiingo splitFactor", "fonte", "DIV",
     "Fator = ações novas por ação antiga, na última data-com.", "Factor = new shares per old share, on the last cum date."),
    ("TOT_RETURN", "Retorno total", "Total return", "Retorno", "%", "período", ALL, "calculado", "calculado", "TRA",
     "Proventos reinvestidos no fechamento da data ex: r = s·(P+D)/P₋₁ − 1.", "Proceeds reinvested at the ex-date close: r = s·(P+D)/P₋₁ − 1."),
    ("PX_RETURN", "Retorno de preço", "Price return", "Retorno", "%", "período", ALL, "calculado", "calculado", "TRA PR",
     "Variação do preço ajustado por desdobramentos, sem proventos.", "Split-adjusted price change, without proceeds."),
    ("DVD_CONTRIB", "Contribuição dos proventos", "Proceeds contribution", "Retorno", "p.p.", "período", f"{BR} · {US}",
     "calculado", "calculado", "TRA", "Retorno total − retorno de preço.", "Total return − price return."),
    ("DY_12M", "Dividend yield 12 meses", "12-month dividend yield", "Proventos", "%", "D", f"{BR} · {US}", "calculado",
     "calculado", "TRA", "Proventos pagos nos últimos 12 meses (em ações atuais) ÷ último preço.",
     "Proceeds over the last 12 months (in current shares) ÷ last price."),
    ("VOLATILITY", "Volatilidade anualizada", "Annualised volatility", "Risco", "%", "período", ALL, "calculado", "calculado",
     "TRA · HP · PERF", "Desvio-padrão dos retornos diários × √252 (√365 em cripto).", "Std. dev. of daily returns × √252 (√365 for crypto)."),
    ("MAX_DRAWDOWN", "Queda máxima", "Maximum drawdown", "Risco", "%", "período", ALL, "calculado", "calculado", "TRA · PERF",
     "Maior queda do pico ao vale no período.", "Largest peak-to-trough fall in the period."),
    ("BETA", "Beta", "Beta", "Risco", "×", "D/S/M", ALL, "calculado", "calculado", "BETA",
     "Regressão dos retornos contra o benchmark (Ibovespa, SPY ou BTC); também alfa, R² e correlação.",
     "Regression of returns on the benchmark (Ibovespa, SPY or BTC); also alpha, R² and correlation."),
    ("CORR", "Correlação", "Correlation", "Risco", "−1 a 1", "D/S/M", ALL, "calculado", "calculado", "CORR",
     "Matriz de correlação de retornos entre até 20 ativos.", "Return correlation matrix for up to 20 securities."),
    ("HIST_PX", "Histórico de preços e retornos", "Price and return history", "Preço", "moeda / %", "D/S/M", ALL, "calculado",
     "calculado", "HP", "Tabela de fechamentos com variação por período.", "Table of closes with period change."),
    ("FIN_STMT", "Demonstrações como arquivadas", "Statements as filed", "Fundamentos", "moeda", "trimestral/anual",
     f"{BR} · {US}", "CVM DFP/ITR · SEC EDGAR XBRL", "fonte", "FIN",
     "DRE, balanço e fluxo de caixa nas linhas originais do arquivamento; 4T derivado = anual − 9M.",
     "Income statement, balance sheet and cash flow in the filing's own lines; derived Q4 = annual − 9M."),
    ("PORT_TWR", "Retorno ponderado pelo tempo (TWR)", "Time-weighted return (TWR)", "Carteira", "%", "D", BR,
     "LEDGER + preços", "calculado", "PERF", "Encadeamento diário com aportes no início do dia: r = V/(V₋₁+F) − 1.",
     "Daily chain-linking with flows at the start of day: r = V/(V₋₁+F) − 1."),
    ("PORT_MWR", "Retorno ponderado pelo dinheiro (TIR)", "Money-weighted return (IRR)", "Carteira", "% a.a.", "—", BR,
     "LEDGER", "calculado", "PORT · PERF", "XIRR dos fluxos do ledger e do valor atual.", "XIRR of ledger flows and current value."),
    ("PORT_PCT_CDI", "% do CDI", "% of CDI", "Carteira", "%", "período", BR, "LEDGER + BCB SGS 12", "calculado", "PERF",
     "TWR da carteira ÷ CDI acumulado no mesmo período.", "Portfolio TWR ÷ compounded CDI over the same period."),
    ("PORT_AVG_COST", "Preço médio", "Average cost", "Carteira", "moeda", "—", BR, "LEDGER", "calculado", "PORT",
     "Custo médio ponderado (visão fiscal, IN RFB 1585 art. 58).", "Weighted average cost (Brazilian tax view)."),
    ("PORT_VAR", "VaR (histórico e paramétrico)", "Value at risk (historical and parametric)", "Carteira", "R$ / %", "D", ALL,
     "LEDGER + preços", "calculado", "RISK", "Perda que não é superada com 95% ou 99% de confiança em 1 ou 10 dias, com os pesos de hoje.",
     "Loss not exceeded at 95% or 99% confidence over 1 or 10 days, at today's weights."),
    ("PORT_ES", "Expected shortfall", "Expected shortfall", "Carteira", "R$ / %", "D", ALL, "LEDGER + preços", "calculado", "RISK",
     "Perda média nos piores casos além do VaR.", "Average loss in the cases beyond VaR."),
    ("PORT_STRESS", "Estresse histórico e choques", "Historical stress and shocks", "Carteira", "R$ / %", "evento", ALL, "LEDGER + preços",
     "calculado", "RISK", "Carteira atual reaplicada a crises (2008, Joesley, COVID) e choques no Ibovespa/dólar.",
     "Current holdings replayed through crises (2008, Joesley Day, COVID) and Ibovespa/dollar shocks."),
    ("PORT_BRINSON", "Atribuição Brinson (alocação, seleção, interação)", "Brinson attribution (allocation, selection, interaction)",
     "Carteira", "p.p.", "período", BR, "LEDGER + carteira teórica B3", "calculado", "ATTR",
     "Retorno ativo vs Ibovespa decomposto por setor (Brinson–Fachler, ligado por Cariño).",
     "Active return vs Ibovespa split by sector (Brinson–Fachler, Cariño-linked)."),
    ("IDX_LEVEL", "Nível de índices mundiais", "World index levels", "Mercado", "pontos", "intradiário (atraso)", "Global",
     "brapi", "fonte", "WEI", "Índices por região, juros, VIX, moedas, commodities e bitcoin com %1D/%1M/%YTD/%1A.",
     "Indices by region, rates, VIX, currencies, commodities and bitcoin with %1D/%1M/%YTD/%1Y."),
    ("MOVERS", "Maiores altas, baixas e mais negociados", "Gainers, losers, most traded", "Mercado", "%", "intradiário (atraso)",
     f"{BR} · {CR}", "brapi · CoinGecko", "fonte", "MOST", "Ranking do dia só entre papéis líquidos.", "Day ranking among liquid names only."),
    ("IDX_WEIGHT", "Peso no índice (carteira teórica)", "Index weight (theoretical portfolio)", "Mercado", "%", "D", BR,
     "B3 (carteira teórica)", "fonte", "MEMB", "Composição e pesos do Ibovespa, IBrX, SMLL e outros índices da B3.",
     "Members and weights of Ibovespa, IBrX, SMLL and other B3 indices."),
    ("HOLDER_PCT", "Participação de acionistas (ON/PN/total)", "Shareholder stakes (common/preferred/total)", "Propriedade", "%",
     "anual (FRE)", f"{BR} · {US}", "CVM FRE · SEC 13D/13G", "fonte", "HDS",
     "Controladores e acionistas relevantes; nos EUA só participações acima de 5%.", "Controllers and major holders; US: stakes above 5% only."),
    ("FREE_FLOAT", "Free float", "Free float", "Propriedade", "%", "anual (FRE)", BR, "CVM FRE", "fonte", "HDS",
     "Ações em circulação por classe (ON/PN) e total.", "Outstanding shares by class and total."),
    ("WACC", "Custo de capital (Ke, Kd, WACC)", "Cost of capital (Ke, Kd, WACC)", "Fundamentos", "% a.a.", "—", f"{BR} · {US}",
     "DI1/NTN-B · Treasury · BETA · FIN", "calculado", "WACC", "CAPM com rf da curva, beta vs Ibovespa/SPY, prêmio de risco editável; nominal e real.",
     "CAPM with the curve's risk-free rate, beta vs Ibovespa/SPY, editable equity premium; nominal and real."),
    ("FILING_ALERT", "Alertas de fatos relevantes / 8-K", "Material fact / 8-K alerts", "Mercado", "evento", "evento", f"{BR} · {US}",
     "CVM IPE · SEC EDGAR", "fonte", "ALRT", "Novos documentos dos tickers das suas listas W (CVM com dias de atraso).",
     "New filings for the tickers in your W lists (CVM data lags by days)."),
    ("INSIDER_TX", "Negociações de insiders", "Insider transactions", "Propriedade", "ações / moeda", "evento",
     f"{BR} · {US}", "brapi Pro (CVM, Res. 44) · SEC EDGAR Form 4", "fonte", "INS",
     "B3: movimentações mensais por cargo (sem nomes); EUA: cada Form 4/4A por pessoa, códigos P/S contam como "
     "compra/venda. Saldo mensal, por cargo e razão compra/venda calculados aqui.",
     "B3: monthly movements by role (no names); US: each Form 4/4A per person, codes P/S count as buy/sell. "
     "Monthly net, per-role summary and buy/sell ratio computed in-house."),
    ("INST_HOLDERS_13F", "Detentores institucionais (13F)", "Institutional holders (13F)", "Propriedade", "US$ / ações",
     "trimestral (até 45 dias)", US, "SEC Form 13F data sets", "fonte", "HDSI",
     "Gestoras com mais de US$100 mi: ações e valor declarados, % do total declarado, variação no trimestre; opções à parte.",
     "Managers over US$100M: reported shares and value, % of the reported total, quarter-over-quarter change; options apart."),
]

UNIT_EN = {"pct": "%", "money": "money", "multiple": "×", "x": "×", "price": "money", "count": "count", "text": "text", "pp": "p.p."}


def _fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).casefold()


def _f(fid, pt, en, cat, unit, freq, markets, source, kind, fn, dpt="", den=""):
    return {"id": fid, "name": pt, "name_en": en, "category": cat, "unit": unit, "freq": freq, "markets": markets,
            "source": source, "kind": kind, "function": fn, "definition": dpt, "definition_en": den}


def catalogue() -> list[dict]:
    from . import comps, focus, ratios
    from . import ecst
    from .sources import bcb, fred
    out = [_f(*row) for row in STATIC]
    for key, pt, en, unit in ratios.ROWS:
        out.append(_f(f"RAT_{key.upper()}", pt, en, "Fundamentos", UNIT_EN.get(unit, unit), "trimestral", f"{BR} · {US}",
                      "calculado sobre CVM / SEC", "calculado", "FIN RAT",
                      "Índice calculado das demonstrações arquivadas (fluxos anualizados).", "Ratio computed from filed statements (flows annualised)."))
    for key, pt, en, kind in comps.METRICS:
        third = "terceiros" in pt
        out.append(_f(f"COMP_{key.upper()}", pt, en, "Múltiplos", UNIT_EN.get(kind, kind), "diário", BR, "brapi Pro",
                      "terceiros" if third else "fonte / calculado", "COMP",
                      "Consenso de terceiros repassado pela brapi." if third else "Da brapi; calculado aqui quando só os insumos existem (itálico em COMP).",
                      "Third-party consensus passed through by brapi." if third else "From brapi; computed here when only the inputs exist (italics in COMP)."))
    seen = set()
    for code, (name, unit, freq) in bcb.CATALOG.items():
        sid = f"SGS:{code}"
        seen.add(sid)
        out.append(_f(sid, name, name, "Macro Brasil", unit, freq, "Brasil", "BCB SGS", "fonte", f"SERIES {sid}"))
    for cat, sid, pt, en, _ in ecst.BR_PANEL:
        if sid in seen:
            continue
        seen.add(sid)
        out.append(_f(sid, pt, en, "Macro Brasil", "", "", "Brasil", sid.split(":")[0], "fonte", f"SERIES {sid}",
                      cat.split("|")[0], cat.split("|")[-1]))
    for sid, (name, unit) in fred.CATALOG.items():
        out.append(_f(f"FRED:{sid}", name, name, "Macro EUA", unit, "", "EUA", "FRED (St. Louis Fed)", "fonte", f"SERIES FRED:{sid}"))
    for key, _name, _x, pt, en, unit, *_ in focus.INDICATORS:
        out.append(_f(f"FOCUS:{key}", pt, en, "Expectativas", unit, "semanal", "Brasil", "BCB Focus (mediana)", "terceiros", "FOCUS",
                      "Mediana das projeções do mercado no relatório Focus.", "Median of market forecasts in the Focus survey."))
    return out


def h_fields(q):
    items = catalogue()
    cats: dict[str, int] = {}
    for it in items:
        cats[it["category"]] = cats.get(it["category"], 0) + 1
    words = _fold(q.get("q") or "").split()
    cat = q.get("cat") or ""
    if cat:
        items = [it for it in items if it["category"] == cat]
    if words:
        hay = lambda it: _fold(" ".join(str(it[k]) for k in ("id", "name", "name_en", "definition", "definition_en", "source", "function")))
        # Loose stem so Portuguese and English forms meet ("dividendo" finds "dividend yield").
        hit = lambda w, h: w in h or (len(w) > 5 and w[:-2] in h)
        items = [it for it in items if all(hit(w, hay(it)) for w in words)]
    return {"items": items, "total": sum(cats.values()), "categories": [{"key": k, "count": n} for k, n in cats.items()]}


ROUTES_GET = [(r"^/api/fields$", h_fields)]
