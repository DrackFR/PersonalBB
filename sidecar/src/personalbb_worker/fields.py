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
    ("ECO_CONSENSUS_PIT", "Consenso antes da divulgação", "Pre-release consensus", "Macro", "unidade do indicador", "evento",
     "Brasil · EUA", "Focus (BCB) · TradingView · ForexFactory, capturados pelo CAL", "terceiros", "SURP",
     "Último consenso capturado ANTES do horário da divulgação (nunca sobrescrito depois), com fonte e hora da captura; "
     "histórico desde o início da captura, ou anterior quando vem de fonte datada (Focus por data da pesquisa; arquivo do TradingView, rotulado).",
     "Last consensus captured BEFORE the release time (never overwritten afterwards), with source and capture time; history from "
     "the capture start, or earlier when it comes from a dated source (Focus by survey date; TradingView archive, labelled)."),
    ("ECO_SURPRISE", "Surpresa macro (atual − consenso)", "Macro surprise (actual − consensus)", "Macro", "unidade do indicador",
     "evento", "Brasil · EUA", "calculado", "calculado", "SURP",
     "s = atual − consenso; padronizada z = s / desvio-padrão amostral das surpresas ANTERIORES do indicador (mín. 8; senão vazio).",
     "s = actual − consensus; standardised z = s / sample std of the indicator's EARLIER surprises (min. 8; else empty)."),
    ("ECO_SURPRISE_REACTION", "Reação dos ativos ao anúncio", "Asset reaction to the release", "Macro", "% / bp", "evento",
     "Brasil · EUA", "calculado sobre CHART (diário; intradiário recente)", "calculado", "SURP",
     "Do último fechamento antes da divulgação ao 1º (d0) e 2º (d1) fechamentos depois; intradiário +30/+60 min. Associação, sem causalidade.",
     "From the last close before the release to the 1st (d0) and 2nd (d1) closes after it; intraday +30/+60 min. Association, not causation."),
    ("RVOL_RANGE", "Volatilidade realizada por amplitude", "Range-based realised volatility", "Risco", "% a.a.", "D (janelas 10–252)",
     ALL, "calculado sobre CHART (OHLC ajustado)", "calculado", "VCON",
     "Parkinson, Garman–Klass, Rogers–Satchell (só o pregão) e Yang–Zhang (gap noturno + pregão, médias subtraídas) ao lado do "
     "fechamento a fechamento e da vol implícita; O/H/L ajustados pelo mesmo fator do fechamento. Hodges–Tompkins opcional "
     "(n = janelas sobrepostas da amostra).",
     "Parkinson, Garman–Klass, Rogers–Satchell (session only) and Yang–Zhang (overnight gap + session, means subtracted) next to "
     "close-to-close and implied vol; O/H/L adjusted by the close's factor. Optional Hodges–Tompkins (n = overlapping windows in the sample)."),
    ("DIST_MOMENTS", "Média, vol, assimetria e curtose com erros-padrão", "Mean, vol, skewness and kurtosis with standard errors",
     "Estatística", "unidade da série", "série", ALL, "calculado", "calculado", "SDIAG",
     "Momentos amostrais (G1, G2 em excesso) com erro-padrão teórico (normal) e por bootstrap iid; anualizados para retornos.",
     "Sample moments (G1, excess G2) with normal-theory and iid-bootstrap standard errors; annualised for returns."),
    ("NORMALITY_TESTS", "Testes de normalidade (Jarque–Bera, D'Agostino K²)", "Normality tests (Jarque–Bera, D'Agostino K²)",
     "Estatística", "estatística / p", "série", ALL, "calculado", "calculado", "SDIAG",
     "JB e K² com p de χ²(2); histograma contra a normal e gráfico Q–Q.", "JB and K² with χ²(2) p-values; histogram vs normal and Q–Q plot."),
    ("TAIL_RISK_HILL", "Caudas: VaR/ES empíricos e índice de Hill", "Tails: empirical VaR/ES and Hill index", "Estatística",
     "unidade da série / α", "série", ALL, "calculado", "calculado", "SDIAG",
     "VaR e ES a 1% e 5% nas duas caudas contra a normal; índice de cauda de Hill com o k usado e o gráfico de Hill.",
     "VaR and ES at 1% and 5% in both tails vs the normal; Hill tail index with the k used and the Hill plot."),
    ("HURST_EXPONENT", "Expoente de Hurst e razão de variâncias", "Hurst exponent and variance ratio", "Estatística", "0–1 / ×",
     "série", ALL, "calculado", "calculado", "SDIAG",
     "Hurst por R/S (com o viés de amostra pequena de Anis–Lloyd–Peters) e DFA, faixa nula por embaralhamento; razão de variâncias "
     "de Lo–MacKinlay (z robusto); ACF e Ljung–Box de x e x². Sobre retornos/diferenças, não sobre preços.",
     "Hurst by R/S (with the Anis–Lloyd–Peters small-sample bias) and DFA, shuffle null band; Lo–MacKinlay variance ratio "
     "(robust z); ACF and Ljung–Box of x and x². On returns/differences, not on prices."),
    # W5-4: analysis-pack extras (SDIAG, PAIR) and REG (OB-3.4/3.5/3.7)
    ("NORMALITY_SW_LF_AD", "Shapiro–Wilk, Lilliefors e Anderson–Darling", "Shapiro–Wilk, Lilliefors and Anderson–Darling",
     "Estatística", "estatística / p", "série", ALL, "calculado (pacote analysis)", "calculado", "SDIAG",
     "Com o pacote analysis: W de Shapiro–Wilk (n ≤ 5000), D de Lilliefors (p de Dallal–Wilkinson) e A² de Anderson–Darling "
     "com valores críticos; H0 = normalidade, decisão a 5%.",
     "With the analysis pack: Shapiro–Wilk W (n ≤ 5000), Lilliefors D (Dallal–Wilkinson p) and Anderson–Darling A² with "
     "critical values; H0 = normality, decision at 5%."),
    ("DIST_FITS", "Ajuste de distribuições (normal, t, skew-normal, Laplace)", "Distribution fits (normal, t, skew-normal, Laplace)",
     "Estatística", "parâmetros / AIC", "série", ALL, "calculado (pacote analysis)", "calculado", "SDIAG",
     "Máxima verossimilhança por família, ordenadas por AIC; VaR/ES implícitos do melhor ajuste ao lado dos empíricos.",
     "Maximum likelihood per family, ranked by AIC; the best fit's implied VaR/ES next to the empirical ones."),
    ("PAIR_JOHANSEN", "Cointegração de Johansen (traço e máximo autovalor)", "Johansen cointegration (trace and max-eigenvalue)",
     "Estatística", "estatística / posto", "par", ALL, "calculado (pacote analysis)", "calculado", "PAIR",
     "Sobre os logs da janela in-sample; defasagem por AIC/BIC do VAR; valores críticos de MacKinnon–Haug–Michelis (1999); "
     "vetor normalizado comparado ao beta de Engle–Granger.",
     "On in-sample log prices; lag by VAR AIC/BIC; MacKinnon–Haug–Michelis (1999) critical values; normalised vector "
     "compared with the Engle–Granger beta."),
    ("PAIR_GRANGER", "Causalidade de Granger (dois sentidos)", "Granger causality (both directions)", "Estatística",
     "F / p", "par", ALL, "calculado (pacote analysis)", "calculado", "PAIR",
     "Teste F sobre retornos logarítmicos, defasagens por AIC; precedência estatística, não causalidade econômica.",
     "F-test on log returns, lags by AIC; statistical precedence, not economic causation."),
    ("REG_OLS", "Regressão (OLS/GLSAR) com erros robustos", "Regression (OLS/GLSAR) with robust errors", "Estatística",
     "coef / t / p", "série", ALL, "calculado (pacote analysis)", "calculado", "REG",
     "Ativos, séries SERIES ou expressões CALC alinhados por data; erros não robustos, HC0/HC1/HC3 ou HAC (Newey–West); "
     "R², F, AIC/BIC; betas e t móveis.",
     "Securities, SERIES ids or CALC expressions aligned by date; nonrobust, HC0/HC1/HC3 or HAC (Newey–West) errors; "
     "R², F, AIC/BIC; rolling betas and t-stats."),
    ("REG_DIAGNOSTICS", "Diagnósticos da regressão (DW, BG, BP, White, JB, VIF)", "Regression diagnostics (DW, BG, BP, White, JB, VIF)",
     "Estatística", "estatística / p", "série", ALL, "calculado (pacote analysis)", "calculado", "REG",
     "Durbin–Watson, Breusch–Godfrey, Breusch–Pagan, White, Jarque–Bera dos resíduos, VIF e número de condição; H0 e "
     "decisão a 5%; aviso de regressão espúria em níveis.",
     "Durbin–Watson, Breusch–Godfrey, Breusch–Pagan, White, Jarque–Bera of the residuals, VIF and condition number; H0 "
     "and the 5% decision; spurious-regression warning on levels."),
    # W2-4: auctions (AUCT), US options and VIX futures (OPTUS, VXC)
    ("AUCT_BTC", "Bid-to-cover (leilão do Tesouro EUA)", "Bid-to-cover (US Treasury auction)", "Leilões", "×", "evento", "EUA",
     "FiscalData · TreasuryDirect", "fonte", "AUCT",
     "Publicado pelo Tesouro e recalculado: ofertado ÷ aceito, sem as adições do SOMA fora da oferta; ✓ quando batem (±0,005).",
     "Published by Treasury and recomputed: tendered ÷ accepted, without SOMA add-ons outside the offering; ✓ when they match (±0.005)."),
    ("AUCT_BIDDERS", "Indirect / direct / primary dealers (%)", "Indirect / direct / primary dealers (%)", "Leilões", "%", "evento", "EUA",
     "FiscalData · TreasuryDirect", "calculado", "AUCT",
     "Fatia de cada classe no total competitivo aceito (as três somam o competitivo, conferido). Tail não disponível: sem rendimento when-issued.",
     "Each class's share of the competitive award (the three add up to the competitive total, checked). No tail: no when-issued yield."),
    ("AUCT_MATURITY_US", "Vencimentos da dívida negociável dos EUA", "US marketable debt maturities", "Leilões", "US$ bi", "M", "EUA",
     "FiscalData MSPD (tabela 3)", "calculado", "AUCT MAT",
     "Valor em circulação por CUSIP somado por mês/ano de vencimento; confere com o subtotal 'a vencer' de cada classe.",
     "Outstanding by CUSIP summed by maturity month/year; checked against each class's 'unmatured' subtotal."),
    ("AUCT_BR", "Leilão do Tesouro Nacional: ofertado, aceito, taxas, financeiro", "Tesouro Nacional auction: offered, accepted, rates, volume",
     "Leilões", "unid. / % a.a. / R$ mi", "evento", "Brasil", "BCB Selic (leiloes_selic)", "fonte", "AUCT BR",
     "LTN, NTN-F, NTN-B, LFT: quantidade ofertada e aceita, taxa média e de corte, PU, financeiro. Sem bid-to-cover (Selic não publica a demanda).",
     "LTN, NTN-F, NTN-B, LFT: quantity offered and accepted, average and cut-off rate, PU, volume. No bid-to-cover (Selic publishes no bids)."),
    ("OPT_US_CHAIN", "Cadeia de opções EUA (Cboe, com atraso)", "US option chain (Cboe, delayed)", "Opções", "US$ / % / gregas", "≥15 min",
     "EUA", "Cboe (dados públicos com atraso; uso pessoal)", "fonte", "OPTUS",
     "Bid/ask, volume, OI, IV e gregas publicadas pela Cboe por série; P/C, movimento esperado (straddle ATM), skew 25Δ calculados.",
     "Bid/ask, volume, OI, IV and greeks published by Cboe per series; P/C, expected move (ATM straddle), 25Δ skew computed."),
    ("VX_CURVE", "Curva de futuros de VIX", "VIX futures curve", "Opções", "pontos de vol / %", "D", "EUA", "Cboe CFE (liquidação diária)",
     "fonte / calculado", "VXC",
     "Liquidações VX mensais; contango = M2/M1 − 1; VX30 interpolado; roll de 30 dias = VX30/VIX − 1 (supondo curva parada).",
     "Monthly VX settlements; contango = M2/M1 − 1; interpolated VX30; 30-day roll = VX30/VIX − 1 (assuming an unchanged curve)."),
    # W1: fundamental scores (SCORE), CFTC positioning (CFTC), aggregated options (OPTA), technical screen (TSCR)
    ("PIOTROSKI_F", "Piotroski F (testes aprovados entre os calculáveis)", "Piotroski F (tests passed among computable)",
     "Fundamentos", "0–9", "anual", f"{BR} · {US}", "calculado sobre CVM DFP · SEC XBRL (10-K)", "calculado", "SCORE · SCREEN",
     "9 testes binários (Piotroski 2000) sobre ROA, CFO, ΔROA, accruals, Δalavancagem, Δliquidez, emissão de ações, Δmargem bruta "
     "e Δgiro, com ativo do início do ano; mostrado como k/n — teste sem dado fica fora de n, nunca conta como reprovado. "
     "Financeiras: não aplicável. SCREEN: piotroski e piotroski_max (n).",
     "9 binary tests (Piotroski 2000) on ROA, CFO, ΔROA, accruals, Δleverage, Δliquidity, equity issuance, Δgross margin and "
     "Δturnover, scaled by beginning-of-year assets; shown as k/n — a test without data is left out of n, never counted as "
     "failed. Financials: not applicable. SCREEN: piotroski and piotroski_max (n)."),
    ("ALTMAN_Z", "Altman Z (Z, Z', Z'' ou Z''-EMS conforme setor/mercado)", "Altman Z (Z, Z', Z'' or Z''-EMS by sector/market)",
     "Fundamentos", "pontos", "anual", f"{BR} · {US}", "calculado sobre CVM DFP · SEC XBRL · preços", "calculado", "SCORE · SCREEN",
     "B3: Z''-EMS (3,25 + Z'', PL contábil; seguro > 5,85, aflição < 4,35); EUA: Z (1968, valor de mercado) para indústria "
     "(SIC 2000–3999), Z'' para as demais; variante e zonas mostradas. Termo ausente = sem total. Financeiras: não aplicável. "
     "SCREEN: altman_z = Z''-EMS.",
     "B3: Z''-EMS (3.25 + Z'', book equity; safe > 5.85, distress < 4.35); US: Z (1968, market value) for manufacturers "
     "(SIC 2000–3999), Z'' otherwise; variant and zones shown. A missing term means no total. Financials: not applicable. "
     "SCREEN: altman_z = Z''-EMS."),
    ("BENEISH_M", "Beneish M (8 variáveis)", "Beneish M (8-variable)", "Fundamentos", "pontos", "anual", f"{BR} · {US}",
     "calculado sobre CVM DFP · SEC XBRL (10-K)", "calculado", "SCORE · SCREEN",
     "M = −4,84 + 0,920·DSRI + 0,528·GMI + 0,404·AQI + 0,892·SGI + 0,115·DEPI − 0,172·SGAI + 4,679·TATA − 0,327·LVGI; "
     "sinal quando M > −1,78 (beneish_flag = 1 no SCREEN) — indício, não prova. TATA pela forma do fluxo de caixa; índice "
     "ausente = sem total (nunca 1,0 neutro). Financeiras: não aplicável.",
     "M = −4.84 + 0.920·DSRI + 0.528·GMI + 0.404·AQI + 0.892·SGI + 0.115·DEPI − 0.172·SGAI + 4.679·TATA − 0.327·LVGI; "
     "flag when M > −1.78 (beneish_flag = 1 in SCREEN) — a warning sign, not proof. TATA in its cash-flow form; a missing "
     "index means no total (never a neutral 1.0). Financials: not applicable."),
    ("COT_NET_PCT_OI", "Posição líquida CFTC (% do OI)", "CFTC net position (% of OI)", "Posicionamento", "contratos / %",
     "semanal (terça, publicado sexta)", "Global", "CFTC Commitments of Traders (futuros)", "fonte / calculado", "CFTC",
     "Comprado − vendido por classe (especuladores, gestores, hedgers; relatórios legacy, disaggregated e TFF), em contratos "
     "e em % do open interest, com a variação semanal.",
     "Long − short per trader class (speculators, asset managers, hedgers; legacy, disaggregated and TFF reports), in "
     "contracts and as % of open interest, with the weekly change."),
    ("COT_INDEX", "Índice COT e percentil", "COT index and percentile", "Posicionamento", "0–100",
     "semanal (terça, publicado sexta)", "Global", "calculado sobre CFTC COT", "calculado", "CFTC",
     "Índice COT = 100 × (x − mín) / (máx − mín) na janela (1, 3 ou 5 anos); percentil por posto médio na mesma janela. "
     "Menos de 26 semanas = vazio; menos de 90% das semanas = parcial. Extremos ≤ 15 ou ≥ 85.",
     "COT index = 100 × (x − min) / (max − min) over the window (1, 3 or 5 years); mid-rank percentile over the same window. "
     "Under 26 weeks = empty; under 90% of the weeks = partial. Extremes ≤ 15 or ≥ 85."),
    ("OPT_PCR", "Razão put/call (volume, OI, nocional)", "Put/call ratio (volume, OI, notional)", "Opções", "×", "D (fim do dia)", BR,
     "calculado sobre brapi Pro (cadeias B3)", "calculado", "OPTA",
     "Puts ÷ calls por volume do pregão, open interest e prêmio negociado; só séries listadas pela brapi (negociadas nos "
     "últimos 10 pregões), com a fatia do OI coberta.",
     "Puts ÷ calls by session volume, open interest and premium traded; only the series brapi lists (traded in the last "
     "10 sessions), with the share of OI covered."),
    ("OPT_MAX_PAIN", "Max pain", "Max pain", "Opções", "moeda", "D (fim do dia)", BR, "calculado sobre brapi Pro (cadeias B3)",
     "calculado", "OPTA",
     "Strike listado que minimiza o valor pago aos titulares no vencimento (OI de hoje mantido até o vencimento), por vencimento.",
     "Listed strike that minimises what holders are paid at expiry (today's OI held to expiry), per expiry."),
    ("OPT_GEX", "Exposição gama (GEX) e gamma flip", "Gamma exposure (GEX) and gamma flip", "Opções", "R$ por 1%", "D (fim do dia)", BR,
     "calculado sobre brapi Pro (cadeias B3)", "calculado", "OPTA",
     "Γ × OI × multiplicador × S² × 1% por série (Black-Scholes, DU/252); sinal pela hipótese escolhida sobre os dealers "
     "(a, b ou desconhecida — nunca inferida); flip = spot onde o GEX líquido troca de sinal (sticky strike).",
     "Γ × OI × multiplier × S² × 1% per series (Black-Scholes, DU/252); sign from the chosen dealer hypothesis (a, b or "
     "unknown — never inferred); flip = spot where net GEX changes sign (sticky strike)."),
    ("OPT_STRAT_POP", "Probabilidade de lucro de estratégia de opções", "Option strategy probability of profit", "Opções", "%",
     "D (fim do dia)", f"{BR} · {US}", "calculado sobre brapi Pro (B3) / Cboe (EUA)", "calculado", "OSTR",
     "Lognormal no 1º vencimento com σ = IV ATM (ou vol histórica de 63 pregões, ou informada) e deriva neutra ao risco ou "
     "zero; massa entre os breakevens com P&L positivo; IV fixa por perna (sticky strike).",
     "Lognormal at the first expiry with σ = ATM IV (or 63-session historical vol, or typed) and risk-neutral or zero drift; "
     "mass between the breakevens where P&L is positive; fixed IV per leg (sticky strike)."),
    ("OPT_EARN_IMPLIED_MOVE", "Movimento implícito em resultados", "Earnings implied move", "Opções", "%", "D (fim do dia)",
     f"{BR} · {US}", "calculado sobre brapi Pro / Cboe + ERN", "calculado", "ERNM",
     "Straddle ATM do 1º vencimento após o dia de reação ÷ spot; vol do evento por variância total entre dois vencimentos; "
     "comparado aos movimentos fechamento→fechamento dos últimos N resultados.",
     "ATM straddle of the first expiry after the reaction session ÷ spot; event vol from the total variance of two expiries; "
     "compared with the close→close moves after the last N results."),
    ("TECH_CONDITIONS", "Condições técnicas (cruzamentos, máximas/mínimas, RSI, volume, gaps)",
     "Technical conditions (crosses, highs/lows, RSI, volume, gaps)", "Técnico", "verdadeiro / falso / indeterminado", "D",
     ALL, "calculado sobre CHART (barras ajustadas por desdobramentos)", "calculado", "TSCR · SALT",
     "Preço ou média cruzou outra média (MMn/MMEn), nova máxima/mínima de N pregões, RSI saiu de sobrevendido/sobrecomprado, "
     "volume ≥ x × média (ou z-score), gap ≥ p%; em qualquer data-base, sem olhar à frente. Histórico curto ou dado ausente = "
     "indeterminado com o motivo, nunca falso.",
     "Price or an average crossed another average (SMAn/EMAn), new N-session high/low, RSI left oversold/overbought, volume "
     "≥ x × average (or z-score), gap ≥ p%; at any as-of date, without look-ahead. Short history or missing data = undecided "
     "with the reason, never false."),
    ("TECH_STUDIES", "Estudos técnicos do gráfico (34: médias, bandas, SAR, Supertrend, pivôs, osciladores, volume)",
     "Chart technical studies (34: averages, bands, SAR, Supertrend, pivots, oscillators, volume)", "Técnico", "por estudo",
     "D / intraday", ALL, "calculado sobre CHART (registro studyregistry.ts = techind.STUDIES, /api/studies)", "calculado",
     "CHART",
     "Keltner, Donchian, Supertrend, SAR parabólico, KAMA, pivôs clássicos/Fibonacci, CCI, Williams %R, MFI, CMF, A/D, "
     "Chaikin, Aroon, Vortex, TRIX, KST, StochRSI, ROC, PPO e os 13 originais; cada um pela definição original, com "
     "parâmetros, limites e aquecimento no registro. Aquecimento, amplitude zero ou volume ausente = vazio, nunca zero.",
     "Keltner, Donchian, Supertrend, parabolic SAR, KAMA, classic/Fibonacci pivots, CCI, Williams %R, MFI, CMF, A/D, "
     "Chaikin, Aroon, Vortex, TRIX, KST, StochRSI, ROC, PPO and the original 13; each by its original definition, with "
     "parameters, bounds and warm-up in the registry. Warm-up, zero range or missing volume = empty, never zero."),
    # W5-1: DCF Monte Carlo (DCFMC)
    ("DCF_MC_DIST", "Valor DCF por ação: distribuição Monte Carlo (P5–P95, mediana)",
     "DCF per-share value: Monte Carlo distribution (P5–P95, median)", "Valuation", "moeda por ação", "sob demanda",
     f"{BR} · {US}", "calculado sobre o DCF (dcf.calc)", "calculado", "DCFMC",
     "n sorteios do FCFF do DCF com crescimento, margem EBIT, capex/receita, WACC e g incertos (independentes; σ do "
     "histórico da empresa ou padrão declarado); sorteios com WACC ≤ g + 0,5 pp ou valor não finito são rejeitados e "
     "contados. Sem valor no DCF (ações ou WACC ausentes, cobertura na data incompleta) = sem distribuição, nunca "
     "zero; sem preço = distribuição sem a probabilidade.",
     "n draws of the DCF's FCFF with uncertain growth, EBIT margin, capex/revenue, WACC and g (independent; σ from the "
     "company's history or a stated default); draws with WACC ≤ g + 0.5 pp or a non-finite value are rejected and "
     "counted. No DCF value (missing shares or WACC, incomplete as-of coverage) = no distribution, never zero; no "
     "price = a distribution without the probability."),
    ("DCF_MC_PROB", "Probabilidade de valor DCF > preço", "P(DCF value > price)", "Valuation", "%", "sob demanda",
     f"{BR} · {US}", "calculado sobre o DCF (dcf.calc)", "calculado", "DCFMC",
     "Fração dos sorteios válidos do DCFMC com valor por ação acima do preço usado pelo DCF; tornado = valor com cada "
     "premissa no seu P10 e P90, as demais no caso base.",
     "Share of DCFMC's valid draws with a per-share value above the price the DCF used; tornado = value with each "
     "driver at its P10 and P90, the others at base."),
    # W5-2: SEC XBRL frames screen (XSCR)
    ("XBRL_FRAMES_SCREEN", "Triagem por frames XBRL da SEC (receita, margens, ROE, ROA, dívida/PL, FCF, crescimento)",
     "SEC XBRL frames screen (revenue, margins, ROE, ROA, debt/equity, FCF, growth)", "Fundamentos", "por métrica",
     "A / T (período-calendário)", US, "SEC EDGAR — XBRL frames (us-gaap)", "fonte / calculado", "XSCR",
     "Um fato por empresa para o período-calendário (CY2024, CY2024Q3; saldos no instante do fim do período), escolhido "
     "pela SEC entre os registros que mais se aproximam do período (±30 dias): o exercício fiscal pode diferir. "
     "Conceitos sinônimos por prioridade, conceito usado mostrado; razões com denominador ausente, zero ou negativo, ou "
     "com datas de fim a mais de 45 dias uma da outra = vazio; crescimento só com o mesmo conceito nos dois anos; empresa "
     "sem o fato fica fora da condição e é contada como faltante, nunca zero.",
     "One fact per filer for the calendar period (CY2024, CY2024Q3; balances at the period-end instant), picked by the "
     "SEC among the filings closest to it (±30 days): fiscal years may differ. Synonym concepts by priority, the concept "
     "used shown; ratios with a missing, zero or negative denominator, or inputs ending more than 45 days apart = empty; "
     "growth only with the same concept in both years; a company without the fact is left out of the condition and "
     "counted as missing, never zero."),
]

UNIT_EN = {"pct": "%", "money": "money", "multiple": "×", "x": "×", "price": "money", "count": "count", "text": "text", "pp": "p.p."}


def _fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).casefold()


def _f(fid, pt, en, cat, unit, freq, markets, source, kind, fn, dpt="", den=""):
    return {"id": fid, "name": pt, "name_en": en, "category": cat, "unit": unit, "freq": freq, "markets": markets,
            "source": source, "kind": kind, "function": fn, "definition": dpt, "definition_en": den}


def catalogue() -> list[dict]:
    from . import comps, focus, monitorfields, ratios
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
    for key, pt, en, kind, group in monitorfields.V2:
        unit = {"debt_to_equity": "%", "treasury_rate": "% a.a.", "debenture_rate": "conforme indexador"}.get(key)
        source = {"debenture_rate": "ANBIMA", "treasury_rate": "brapi / STN", "next_earnings": "brapi / CVM"}.get(key, "brapi")
        out.append(_f(f"W_{key.upper()}", pt, en, group, unit or UNIT_EN.get(kind, kind), "sob demanda", BR,
                      source, "calculado" if key in ("control_type", "insider_net") else "fonte", "W"))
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
