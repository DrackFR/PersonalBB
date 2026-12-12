"""Connector registry for the SOURCES panel: what each provider covers, which
secret it needs, its current status and a live test.

Adding a provider = one adapter module in sources/ + one entry here.
"""

import urllib.parse

from . import config, secrets, store
from .net import STATS, SourceError, get_json

CONNECTORS = [
    {"id": "cvm", "name": "CVM Dados Abertos", "region": "BR", "kinds": "cadastro, DFP/ITR, documentos",
     "source": "CVM", "secret": None, "licence": "ODbL", "url": "https://dados.cvm.gov.br/"},
    {"id": "bcb", "name": "Banco Central SGS", "region": "BR", "kinds": "macro (Selic, IPCA, câmbio…)",
     "source": "BCB SGS", "secret": None, "licence": "dados abertos", "url": "https://www3.bcb.gov.br/sgspub/"},
    {"id": "news", "name": "Notícias Brasil", "region": "BR", "kinds": "IBGE, BCB, CVM + 11 veículos (RSS): filtro de tema, temas, tickers, agrupamento",
     "source": "news", "secret": None, "licence": "só título, link e lead (≤300 caracteres); uso pessoal", "url": "https://www.bcb.gov.br/acessoinformacao/rss"},
    {"id": "brapi", "name": "brapi", "region": "BR", "kinds": "cotações, histórico, proventos, fundamentos (Pro)",
     "source": "brapi", "secret": "BRAPI_TOKEN", "required": False, "licence": "termos brapi",
     "url": "https://brapi.dev/dashboard", "hint": "token do painel brapi"},
    {"id": "b3", "name": "B3 COTAHIST (manual)", "region": "BR", "kinds": "histórico diário completo",
     "source": "B3 COTAHIST (manual)", "secret": None, "licence": "download manual — sem coleta automática",
     "url": "https://www.b3.com.br/pt_br/market-data-e-indices/servicos-de-dados/market-data/historico/mercado-a-vista/cotacoes-historicas/"},
    {"id": "fred", "name": "FRED (St. Louis Fed)", "region": "US", "kinds": "macro EUA",
     "source": "FRED", "secret": "FRED_API_KEY", "required": True, "licence": "termos FRED",
     "url": "https://fred.stlouisfed.org/docs/api/api_key.html", "hint": "chave de 32 caracteres"},
    {"id": "edgar", "name": "SEC EDGAR", "region": "US", "kinds": "lista de tickers, perfil, 10-K/10-Q (XBRL), documentos",
     "source": "SEC EDGAR", "secret": "SEC_USER_AGENT", "required": True, "licence": "domínio público",
     "url": "https://www.sec.gov/os/webmaster-faq#developers",
     "hint": "seu nome e e-mail, ex.: Maria Silva maria@exemplo.com (exigido pela SEC no User-Agent)", "plain": True},
    {"id": "tiingo", "name": "Tiingo", "region": "US", "kinds": "preços diários EUA (ajustados), dividendos",
     "source": "Tiingo", "secret": "TIINGO_API_KEY", "required": True, "licence": "uso pessoal (plano gratuito)",
     "url": "https://www.tiingo.com/account/api/token", "hint": "token da conta Tiingo"},
    {"id": "finnhub", "name": "Finnhub", "region": "US", "kinds": "cotação ao vivo EUA, perfil, múltiplos, consenso de analistas, notícias",
     "source": "Finnhub", "secret": "FINNHUB_API_KEY", "required": True, "licence": "termos Finnhub (plano gratuito: uso pessoal)",
     "url": "https://finnhub.io/dashboard", "hint": "chave da conta Finnhub"},
    {"id": "coingecko", "name": "CoinGecko", "region": "CRYPTO", "kinds": "perfil de moedas, cap. de mercado, monitor cripto, dominância",
     "source": "CoinGecko", "secret": "COINGECKO_API_KEY", "required": False, "licence": "atribuição 'Data by CoinGecko' no plano gratuito",
     "url": "https://www.coingecko.com/en/developers/dashboard", "hint": "chave Demo ou Pro (opcional; sem chave o limite é baixo)"},
    {"id": "coinbase", "name": "Coinbase Exchange", "region": "CRYPTO", "kinds": "candles diários (USD/EUR/GBP)",
     "source": "Coinbase", "secret": None, "licence": "dados públicos de mercado", "url": "https://docs.cdp.coinbase.com/exchange/"},
    {"id": "binance", "name": "Binance", "region": "CRYPTO", "kinds": "candles diários (BRL/USDT…)",
     "source": "Binance", "secret": None, "licence": "dados públicos de mercado", "url": "https://developers.binance.com/"},
    {"id": "kraken", "name": "Kraken", "region": "CRYPTO",
     "kinds": "candles diários (USD/EUR/GBP/USDT/CAD/JPY/CHF/AUD; últimos 720 dias), ticker 24 h — reserva de Coinbase/Binance",
     "source": "Kraken", "secret": None, "licence": "dados públicos de mercado (REST pública, ~1 req/s)",
     "url": "https://docs.kraken.com/api/docs/rest-api/get-ohlc-data"},
    {"id": "yahoo", "name": "Yahoo Finance (não oficial)", "region": "GLOBAL",
     "kinds": "preços diários de qualquer bolsa (<símbolo>.YF: SAP.DE, ^N225, 7203.T, EURUSD=X, ES=F), proventos e "
              "desdobramentos, séries YF:, busca de símbolos; reserva de preços EUA",
     "source": "Yahoo Finance", "secret": None,
     "licence": "API não oficial e sem garantia — termos do Yahoo restringem uso automatizado; só uso pessoal",
     "url": "https://finance.yahoo.com/"},
    {"id": "polygon", "name": "Polygon.io (Massive)", "region": "US",
     "kinds": "preços diários EUA (brutos), dividendos e desdobramentos — reserva do Tiingo",
     "source": "Polygon", "secret": "POLYGON_API_KEY", "required": True,
     "licence": "termos Massive/Polygon (plano gratuito: 5 req/min, ~2 anos de histórico, fim do dia)",
     "url": "https://massive.com/dashboard/api-keys", "hint": "chave da API Massive (antigo Polygon.io)"},
    {"id": "alpaca", "name": "Alpaca Market Data", "region": "US",
     "kinds": "compra / venda de ações EUA no cabeçalho (feed IEX do plano gratuito, não o NBBO consolidado)",
     "source": "Alpaca", "secret": "ALPACA_API_KEY_ID", "required": True,
     "licence": "termos Alpaca Market Data (plano Basic gratuito: feed IEX, 200 req/min; uso pessoal)",
     "url": "https://app.alpaca.markets/paper/dashboard/overview", "hint": "API Key ID (conta gratuita → API Keys)",
     "extra": [{"secret": "ALPACA_API_SECRET_KEY", "hint": "API Secret Key (mostrada uma vez ao gerar a chave)"}]},
    {"id": "defillama", "name": "DefiLlama", "region": "CRYPTO",
     "kinds": "DeFi: TVL total e por rede, protocolos, stablecoins (lastro, BRL), volume de DEX, taxas/receita, pools de rendimento",
     "source": "DefiLlama", "secret": None, "licence": "API pública gratuita (dados abertos DefiLlama); pontes e categorias só no plano Pro",
     "url": "https://api-docs.defillama.com/"},
    {"id": "altme", "name": "alternative.me Fear & Greed", "region": "CRYPTO",
     "kinds": "índice Medo & Ganância cripto (diário, desde 2018)", "source": "alternative.me", "secret": None,
     "licence": "API gratuita; atribuição à alternative.me junto aos dados", "url": "https://alternative.me/crypto/fear-and-greed-index/"},
    {"id": "kalshi", "name": "Kalshi", "region": "US",
     "kinds": "mercados de previsão: Fed/FOMC, CPI, PIB, emprego, Copom, política, cripto — probabilidades, livro, histórico (PRED, somente leitura)",
     "source": "Kalshi", "secret": None, "licence": "API pública de dados de mercado (negociação só para residentes dos EUA)",
     "url": "https://docs.kalshi.com/api-reference"},
    {"id": "polymarket", "name": "Polymarket (previsões)", "region": "GLOBAL",
     "kinds": "mercados de previsão: Fed, inflação, Brasil, política, geopolítica, cripto — probabilidades, livro, histórico (PRED, somente leitura)",
     "source": "Polymarket", "secret": None, "licence": "API pública Gamma/CLOB (negociação restrita em algumas jurisdições)",
     "url": "https://docs.polymarket.com/"},
    {"id": "forexfactory", "name": "ForexFactory (não oficial)", "region": "GLOBAL",
     "kinds": "calendário econômico semanal (G10 + China): horário, impacto, projeção e anterior — conferência e reserva do CAL GLOBAL",
     "source": "ForexFactory", "secret": None,
     "licence": "feed não oficial (nfs.faireconomy.media) — uso pessoal, não distribuir; limite rígido de requisições (cache de 1 h, sem polling)",
     "url": "https://www.forexfactory.com/calendar"},
    {"id": "tradingview", "name": "TradingView (não oficial)", "region": "GLOBAL",
     "kinds": "calendário econômico de ~27 países (atual, projeção, anterior) no CAL; screener de ações de ~40 mercados (GEQS)",
     "source": "TradingView", "secret": None,
     "licence": "endpoints não oficiais (economic-calendar / scanner.tradingview.com) — uso pessoal, não distribuir",
     "url": "https://www.tradingview.com/screener/"},
    {"id": "pmperps", "name": "Polymarket Perps", "region": "GLOBAL", "kinds": "perpétuos: pré-IPO (Anthropic), ações, índices, commodities, cripto — mark, oráculo, funding, contratos em aberto, candles",
     "source": "Polymarket Perps", "secret": None, "licence": "API pública de dados de mercado (negociação restrita em algumas regiões)",
     "url": "https://polymarket.com/perps"},
    {"id": "hyperliquid", "name": "Hyperliquid", "region": "GLOBAL", "kinds": "perpétuos: DEX principal (cripto) e DEXes HIP-3 (ações, índices, pré-IPO) — mark, oráculo, funding, candles",
     "source": "Hyperliquid", "secret": None, "licence": "API pública (info), limite de 1200 de peso por minuto",
     "url": "https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint"},
    {"id": "b3bdi", "name": "B3 Boletim Diário", "region": "BR", "kinds": "aluguel de ações (SI), cadastro de instrumentos, renda fixa (DEB/RELS)",
     "source": "B3 BDI", "secret": None, "licence": "dados públicos B3; uso pessoal", "url": "https://www.b3.com.br/pt_br/market-data-e-indices/servicos-de-dados/market-data/consultas/boletim-diario/"},
    {"id": "anbima", "name": "ANBIMA debêntures", "region": "BR", "kinds": "taxas e PU indicativos diários (DEB; 5 dias úteis, histórico local)",
     "source": "ANBIMA", "secret": None, "licence": "dados públicos ANBIMA", "url": "https://www.anbima.com.br/pt_br/informar/taxas-de-debentures.htm"},
    {"id": "snd", "name": "debentures.com.br (SND)", "region": "BR", "kinds": "características das emissões de debêntures (DEB)",
     "source": "debentures.com.br", "secret": None, "licence": "dados públicos SND", "url": "https://www.debentures.com.br/"},
    {"id": "cboe", "name": "Cboe índices de volatilidade", "region": "US", "kinds": "VIX, VXEWZ, VXAPL… histórico diário (HIVG)",
     "source": "Cboe", "secret": None, "licence": "dados públicos Cboe; uso pessoal", "url": "https://www.cboe.com/tradable_products/vix/vix_historical_data/"},
    {"id": "finra", "name": "FINRA short interest", "region": "US", "kinds": "posição vendida quinzenal EUA (SI)",
     "source": "FINRA", "secret": None, "licence": "termos FINRA (dados públicos)", "url": "https://developer.finra.org/"},
    {"id": "adsblol", "name": "adsb.lol", "region": "GLOBAL", "kinds": "aeronaves ADS-B/MLAT (AIR)", "source": "adsb.lol",
     "secret": None, "licence": "ODbL 1.0", "url": "https://api.adsb.lol/docs"},
    {"id": "aisstream", "name": "AISStream", "region": "GLOBAL", "kinds": "posições AIS ao vivo (SHIP: portos BR)",
     "source": "AISStream", "secret": "AISSTREAM_API_KEY", "required": True, "licence": "termos AISStream (grátis, sem garantia)",
     "url": "https://aisstream.io/authenticate", "hint": "chave da conta AISStream (login GitHub)"},
    {"id": "opensky", "name": "OpenSky Network", "region": "GLOBAL", "kinds": "aeronaves (AIR OPENSKY; exige acordo por escrito)",
     "source": "OpenSky", "secret": "OPENSKY_PERMISSION", "required": True, "plain": True, "licence": "termos OpenSky",
     "url": "https://opensky-network.org/about/terms-of-use", "hint": "referência da permissão (quem concedeu, data)",
     "extra": [{"secret": "OPENSKY_CLIENT_ID", "plain": True, "hint": "client id (opcional: conta OpenSky → Account → API client)"},
               {"secret": "OPENSKY_CLIENT_SECRET", "hint": "client secret (opcional)"}]},
    # Ported from FinceptTerminal (2026-11): SERIES/ECON/CALC prefixes through globalseries.py; test() via sources/<module>.py
    {"id": "worldbank", "module": "worldbank", "name": "Banco Mundial (WDI)", "region": "MACRO",
     "kinds": "indicadores de desenvolvimento por país (~1 500, anuais): PIB, inflação, desemprego, comércio, dívida… (SERIES WB:)",
     "source": "World Bank", "secret": None, "licence": "CC BY 4.0 (termos de uso de dados do Banco Mundial)",
     "url": "https://datacatalog.worldbank.org/public-licenses"},
    {"id": "dbnomics", "module": "dbnomics", "name": "DBnomics", "region": "MACRO",
     "kinds": "agregador de ~90 provedores: FMI (IFS, WEO), OCDE, Eurostat, BCE, BIS, OIT, AMECO, institutos nacionais (SERIES DBN:)",
     "source": "DBnomics", "secret": None,
     "licence": "dados sob a licença de cada provedor original (citar a fonte); plataforma DBnomics/CEPREMAP",
     "url": "https://db.nomics.world/"},
    {"id": "eurostat", "module": "eurostat", "name": "Eurostat", "region": "MACRO",
     "kinds": "estatísticas da UE e zona do euro: inflação (HICP), PIB, desemprego, juros, câmbio, dívida pública (SERIES ESTAT:)",
     "source": "Eurostat", "secret": None, "licence": "reutilização livre com citação da fonte (Decisão 2011/833/UE)",
     "url": "https://ec.europa.eu/eurostat/web/user-guides/data-browser/api-data-access"},
    {"id": "oecd", "module": "oecd", "name": "OCDE (SDMX)", "region": "MACRO",
     "kinds": "indicadores antecedentes (CLI), inflação, PIB trimestral, desemprego, juros, Economic Outlook (SERIES OECD:)",
     "source": "OECD", "secret": None, "licence": "termos OCDE (CC BY 4.0 na maioria dos dados); limite ≈20 consultas/min e 60/h",
     "url": "https://data-explorer.oecd.org/"},
    {"id": "bis", "module": "bis", "name": "BIS (Banco de Compensações Internacionais)", "region": "MACRO",
     "kinds": "juros básicos de ~40 bancos centrais, preços de imóveis, hiato crédito/PIB, crédito total, câmbio efetivo, liquidez global (SERIES BIS:)",
     "source": "BIS", "secret": None, "licence": "termos de uso BIS (reutilização com citação da fonte)",
     "url": "https://data.bis.org/"},
    {"id": "bls", "module": "bls", "name": "BLS (Bureau of Labor Statistics)", "region": "US",
     "kinds": "inflação (CPI/PPI), emprego (payroll, desemprego, JOLTS), salários (ECI, AHE), produtividade — SERIES BLS:<id>",
     "source": "BLS", "secret": "BLS_API_KEY", "required": False, "licence": "domínio público (governo dos EUA)",
     "url": "https://data.bls.gov/registrationEngine/",
     "hint": "chave da API v2 (opcional; sem chave: 25 consultas/dia, 10 anos por consulta, sem nomes de séries)"},
    {"id": "bea", "module": "bea", "name": "BEA (Bureau of Economic Analysis)", "region": "US",
     "kinds": "contas nacionais NIPA: PIB, deflator, PCE e núcleo, renda e poupança pessoal — SERIES BEA:NIPA.<tabela>.<série>",
     "source": "BEA", "secret": "BEA_API_KEY", "required": True, "licence": "domínio público (governo dos EUA); termos da API BEA",
     "url": "https://apps.bea.gov/api/signup/", "hint": "UserID de 36 caracteres (chega por e-mail; ative pelo link)"},
    {"id": "eia", "module": "eia", "name": "EIA (Energy Information Administration)", "region": "US",
     "kinds": "petróleo WTI/Brent, Henry Hub, estoques semanais, gasolina/diesel no varejo, eletricidade — SERIES EIA:<apelido>",
     "source": "EIA", "secret": "EIA_API_KEY", "required": True, "licence": "domínio público (governo dos EUA)",
     "url": "https://www.eia.gov/opendata/register.php", "hint": "chave da API (40 caracteres, por e-mail)"},
    {"id": "fiscaldata", "module": "fiscaldata", "name": "US Treasury FiscalData", "region": "US",
     "kinds": "dívida pública (debt to the penny), caixa do Tesouro (TGA), juro médio da dívida, receitas/despesas/déficit (MTS) — SERIES FISCAL:",
     "source": "FiscalData", "secret": None, "licence": "domínio público (governo dos EUA)",
     "url": "https://fiscaldata.treasury.gov/api-documentation/"},
    {"id": "cftc", "module": "cftc", "name": "CFTC Commitments of Traders", "region": "US",
     "kinds": "posições semanais em futuros (COT legado, desagregado, TFF): especuladores, managed money, leveraged funds, OI — SERIES CFTC:",
     "source": "CFTC", "secret": None, "licence": "domínio público (governo dos EUA)", "url": "https://publicreporting.cftc.gov/"},
    {"id": "factset", "name": "FactSet (Overview Report Builder)", "region": "GLOBAL",
     "kinds": "destaques financeiros anuais (realizado + consenso de estimativas) B3 e EUA: FH, colunas futuras do COMP, consenso no EST, semente do DCF",
     "source": "FactSet", "secret": "FACTSET_API_KEY", "required": True,
     "licence": "licença FactSet do usuário (uso pessoal); dados nunca gravados, fora da IA e das exportações — "
                "exceção decidida pelo usuário: o 'Consenso' semeado no DCF vira premissa do usuário (docs/sources.md)",
     "url": "https://developer.factset.com/authentication", "hint": "chave da API (developer.factset.com → API Authentication)",
     "extra": [{"secret": "FACTSET_USERNAME_SERIAL", "plain": True, "hint": "usuário-serial, ex.: EMPRESA-123456"}]},
    {"id": "finra_trace_api", "module": "finra_trace", "name": "FINRA TRACE Query API", "region": "US",
     "kinds": "amplitude de corporativos, agências e 144A; agregados diários de Treasuries (TRACE)",
     "source": "FINRA TRACE API", "secret": "FINRA_API_KEY", "required": True,
     "licence": "termos FINRA Fixed Income (uso pessoal não comercial)",
     "url": "https://developer.finra.org/specific-terms-fixed-income-data", "hint": "Client ID no FINRA API Console",
     "extra": [{"secret": "FINRA_API_SECRET", "hint": "Client secret no FINRA API Console"}]},
    {"id": "openfigi", "module": "openfigi", "name": "OpenFIGI", "region": "GLOBAL",
     "kinds": "IDS: ISIN / ticker → FIGI (composto, classe), listagens por bolsa",
     "source": "OpenFIGI", "secret": "OPENFIGI_API_KEY", "required": False, "licence": "FIGI: padrão aberto (MIT); termos OpenFIGI",
     "url": "https://www.openfigi.com/api", "hint": "chave da API (opcional; sem chave: 25 consultas/min, 10 itens por consulta)"},
    {"id": "transparencia", "module": "transparencia", "name": "Portal da Transparência (CGU)", "region": "BR",
     "kinds": "GOVC: contratos federais e pagamentos a fornecedores por CNPJ",
     "source": "Portal da Transparência", "secret": "PORTAL_TRANSPARENCIA_KEY", "required": True,
     "licence": "dados abertos do governo federal (CGU)",
     "url": "https://portaldatransparencia.gov.br/api-de-dados/cadastrar-email", "hint": "chave da API de dados (e-mail, grátis)"},
    {"id": "anthropic", "name": "Anthropic (Claude)", "region": "GLOBAL", "kinds": "IA: ASK, resumos de documentos e notícias, perguntas a filings, SQL em linguagem natural",
     "source": "Anthropic", "secret": "ANTHROPIC_API_KEY", "required": True, "licence": "termos comerciais Anthropic (pago por uso; o worker limita o gasto diário)",
     "url": "https://console.anthropic.com/settings/keys", "hint": "chave da API (sk-ant-…)"},
    {"id": "openai", "name": "OpenAI (GPT)", "region": "GLOBAL", "kinds": "IA: o segundo provedor do ASK e das demais funções de IA (escolha em Conectar IA); sem busca na web",
     "source": "OpenAI", "secret": "OPENAI_API_KEY", "required": True, "licence": "termos comerciais OpenAI (pago por uso; o worker limita o gasto diário)",
     "url": "https://platform.openai.com/api-keys", "hint": "chave da API (sk-…)"},
    {"id": "mt5", "name": "MetaTrader 5 (sua corretora)", "region": "BR",
     "kinds": "B3 em tempo real: cotação, livro de ofertas (DOM), negócios (TAS) e barras intraday longas (CHART) — abra o "
              "MetaTrader 5 da sua corretora e faça login; o PersonalBB só lê cotações (nunca ordens, posições ou conta). "
              "Precisa do pacote “realtime” (SOURCES → Packs)",
     "source": "MT5", "secret": None, "licence": "dados de mercado da sua corretora: uso pessoal, não distribuir",
     "url": "https://www.metatrader5.com/pt"},
    {"id": "gdelt", "module": "gdelt", "name": "GDELT DOC 2.0", "region": "GLOBAL",
     "kinds": "volume e tom de notícias globais desde 2017 (timelinevol / timelinetone) e cobertura global no NEWS / NSIG (só títulos e links)",
     "source": "GDELT", "secret": None, "licence": "dados abertos GDELT — apenas títulos, links, volume e tom (sem texto completo); uso pessoal",
     "url": "https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/"},
    {"id": "deribit", "module": "deribit", "name": "Deribit (opções e vol cripto)", "region": "CRYPTO",
     "kinds": "cadeias de opções BTC/ETH (mark_iv, OI), índice DVOL 30d, vol histórica, curva de futuros e basis (DVOL / IVS)",
     "source": "Deribit", "secret": None, "licence": "API pública de dados de mercado Deribit (somente leitura)",
     "url": "https://docs.deribit.com/"},
    {"id": "wikimedia", "module": "wikimedia", "name": "Wikimedia Pageviews", "region": "GLOBAL",
     "kinds": "visualizações diárias de artigos da Wikipédia por empresa — proxy de atenção pública (ATTN / NSIG)",
     "source": "Wikimedia", "secret": None, "licence": "CC0 1.0 (Wikimedia Pageviews REST API)",
     "url": "https://pageviews.wmcloud.org/"},
    {"id": "stocktwits", "module": "stocktwits", "name": "StockTwits", "region": "US",
     "kinds": "rótulos Bullish/Bearish e contagem de mensagens por símbolo (só o universo público) — NTRD Sentimento/Volume social",
     "source": "StockTwits", "secret": None, "licence": "API pública sem chave; uso pessoal, só id/hora/rótulo guardados (sem texto nem usuário)",
     "url": "https://api.stocktwits.com/developers/docs"},
    {"id": "apewisdom", "module": "apewisdom", "name": "ApeWisdom", "region": "US",
     "kinds": "menções de ações em fóruns (Reddit e outros) por 24 h e ranking — NTRD Velocidade social",
     "source": "ApeWisdom", "secret": None, "licence": "API pública sem chave; uso pessoal",
     "url": "https://apewisdom.io/api/"},
    {"id": "regs", "module": "regulatory_feeds", "name": "Reguladores e governos (REGS)", "region": "GLOBAL",
     "kinds": "normas, consultas públicas, orientações e sanções de reguladores, bancos centrais, legislativos e organismos "
              "internacionais (CVM, BCB/CMN, SUSEP, SEC, CFTC, Federal Register, ESMA, EBA, FCA, PRA, HKMA, ASIC, BIS, FSB…) "
              "por RSS e APIs públicas — REGS",
     "source": "Regulatory feeds", "secret": None,
     "licence": "publicações oficiais: título, link e resumo, uso pessoal; texto oficial só onde a licença permite (domínio público, OGL, reuso UE, CC BY, atos oficiais)",
     "url": "https://www.federalregister.gov/developers/documentation/api/v1"},
]


def _find(cid: str) -> dict:
    c = next((c for c in CONNECTORS if c["id"] == cid), None)
    if not c:
        raise LookupError(f"conector desconhecido: {cid} / unknown connector: {cid}")
    return c


# Connectors the user switched off in SOURCES (the card toggle): a JSON list of ids in kv. A disabled connector's
# source refuses every network call in net._send (SourceError "desativado"); its key and caches stay untouched.
_OFF_KEY = "settings:connectors_off"


def disabled() -> set[str]:
    import json
    try:
        return {x for x in json.loads(store.kv_get(_OFF_KEY) or "[]") if isinstance(x, str)}
    except ValueError:
        return set()


def disabled_sources() -> frozenset[str]:
    """Source names (as passed to net) of the disabled connectors."""
    off = disabled()
    return frozenset(c["source"] for c in CONNECTORS if c["id"] in off)


def set_enabled(cid: str, enabled: bool) -> dict:
    import json
    from . import net
    _find(cid)
    off = disabled()
    off.discard(cid) if enabled else off.add(cid)
    store.kv_set(_OFF_KEY, json.dumps(sorted(off)))
    net.reset_disabled()
    return {"id": cid, "enabled": enabled}


def status() -> list[dict]:
    out = []
    off = disabled()
    for c in CONNECTORS:
        origin = None
        if c["secret"]:
            _, origin = secrets.lookup(c["secret"])
        st = STATS.get(c["source"], {})
        if c["id"] in off:
            state = "off"
        elif c["id"] == "b3":
            n = store.one("SELECT COUNT(*) AS n FROM price_bar WHERE source=?", (c["source"],))["n"]
            state = "ok" if n else "manual"
            st = {**st, "rows": n}
        elif c["secret"] and c.get("required") and not origin:
            state = "needs_key"
        elif st.get("last_failed") or (st.get("last_error_at") and (not st.get("last_ok") or st["last_error_at"] > st["last_ok"])):
            state = "error"
        elif st.get("last_ok"):
            state = "ok"
        else:
            state = "idle"
        extra = [{**x, "key_origin": secrets.lookup(x["secret"])[1]} for x in c.get("extra", [])]
        out.append({**c, "extra": extra, "key_origin": origin, "state": state, "stats": st, "enabled": c["id"] not in off})
    return out


def set_key(cid: str, value: str, name: str | None = None) -> dict:
    """Store the connector's key (or one of its extra secrets, by name) in the Credential Manager."""
    c = _find(cid)
    if not c["secret"]:
        raise ValueError(f"{c['name']} não usa chave / {c['name']} does not use a key")
    allowed = [c["secret"]] + [x["secret"] for x in c.get("extra", [])]
    name = name or c["secret"]
    if name not in allowed:
        raise ValueError(f"{c['name']} não usa {name} / {c['name']} does not use {name}")
    value = (value or "").strip()
    if c["id"] == "edgar" and value and "@" not in value:
        raise ValueError("a SEC exige um contato com e-mail, ex.: 'Maria Silva maria@exemplo.com' / the SEC requires a contact with an email, e.g. 'Maria Silva maria@example.com'")
    secrets.put(name, value)
    return {"ok": True, "key_origin": secrets.lookup(name)[1]}


def test(cid: str) -> dict:
    """Make one small live request to the provider."""
    c = _find(cid)
    try:
        if cid == "cvm":
            from .sources import cvm
            msg = f"cadastro: {cvm.load_cadastro()['fetched_at']}"
        elif cid == "bcb":
            d = get_json("https://api.bcb.gov.br/dados/serie/bcdata.sgs.432/dados/ultimos/1?formato=json", c["source"])
            msg = f"Selic meta {d[-1]['valor']} em {d[-1]['data']}"
        elif cid == "brapi":
            params = {"range": "1d", "interval": "1d"}
            if config.BRAPI_TOKEN:
                params["token"] = config.BRAPI_TOKEN
            d = get_json(f"https://brapi.dev/api/quote/PETR4?{urllib.parse.urlencode(params)}", c["source"])
            r = (d.get("results") or [{}])[0]
            msg = f"PETR4 {r.get('regularMarketPrice')} ({'com token' if config.BRAPI_TOKEN else 'sem token'})"
            if config.BRAPI_TOKEN:
                long = get_json("https://brapi.dev/api/quote/PETR4?" + urllib.parse.urlencode(
                    {"range": "1y", "interval": "1d", "token": config.BRAPI_TOKEN}), c["source"])
                n = len(((long.get("results") or [{}])[0].get("historicalDataPrice")) or [])
                msg += f" · histórico 1 ano: {n} pregões"
        elif cid == "b3":
            msg = "fonte manual — use IMPORT"
        elif cid == "news":
            from . import newsfeed
            r = newsfeed.poll(force=True)
            ok = sum(1 for v in r.get("sources", {}).values() if v)
            msg = (f"{r['polled']} fontes consultadas, {ok} com itens · {r['new']} novas · {r['clustered']} agrupadas · "
                   f"{r['off_topic']} fora do tema" + (f" · falhas: {'; '.join(r['notes'])}" if r.get("notes") else ""))
        elif cid == "fred":
            if not config.FRED_API_KEY:
                raise SourceError("FRED", secrets.no_key_text("FRED_API_KEY"))
            d = get_json("https://api.stlouisfed.org/fred/series/observations?" + urllib.parse.urlencode(
                {"series_id": "DGS10", "api_key": config.FRED_API_KEY, "file_type": "json", "sort_order": "desc", "limit": 1}), "FRED")
            o = d["observations"][0]
            msg = f"DGS10 {o['value']} em {o['date']}"
        elif cid == "edgar":
            from .sources import edgar
            meta = edgar.load_tickers()
            n = store.one("SELECT COUNT(*) AS n FROM us_security")["n"]
            msg = f"{n} tickers EUA (lista de {meta['fetched_at'][:10]})"
        elif cid == "tiingo":
            from .sources import tiingo
            msg = tiingo.test()
        elif cid == "finnhub":
            from .sources import finnhub
            msg = finnhub.test()
        elif cid == "coingecko":
            from .sources import coingecko
            msg = coingecko.test()
        elif cid == "coinbase":
            d = get_json("https://api.exchange.coinbase.com/products/BTC-USD/ticker", "Coinbase")
            msg = f"BTC-USD {d.get('price')}"
        elif cid == "binance":
            d = get_json("https://api.binance.com/api/v3/ticker/price?symbol=BTCBRL", "Binance")
            msg = f"BTC-BRL {d.get('price')}"
        elif cid == "defillama":
            from .sources import defillama
            h = defillama.parse_history(defillama.fetch_total_history())
            msg = f"TVL DeFi US$ {h[-1][1] / 1e9:.1f} bi em {h[-1][0]}"
        elif cid == "altme":
            from .sources import altme
            d = altme.parse(altme.fetch(1))["history"][-1]
            msg = f"Medo & Ganância {d[1]} em {d[0]}"
        elif cid == "kalshi":
            from .sources import kalshi
            ev = kalshi.series_events("KXFEDDECISION")[0]
            msg = f"{len(ev)} eventos abertos na série KXFEDDECISION (FOMC)"
        elif cid == "polymarket":
            from .sources import polymarket_gamma
            ev = polymarket_gamma.top_events("fed-rates", 5)[0]
            msg = f"{len(ev)} eventos em fed-rates"
        elif cid == "forexfactory":
            from . import canaries
            msg = canaries.run_forexfactory()
        elif cid == "tradingview":
            from . import canaries
            cal = canaries.run_tradingview_cal()
            scan = canaries.run_tradingview_scan()
            msg = f"calendário: {cal} · screener: {scan}"
        elif cid == "kraken":
            from .sources import kraken
            msg = kraken.test()
        elif cid == "yahoo":
            from . import canaries
            from .sources import yahoo
            msg = f"{yahoo.test()} · {canaries.run_yahoo_qs()}"
        elif cid == "b3bdi":
            from .sources import b3_bdi
            day = b3_bdi.workday()
            out = b3_bdi.table("InstrumentsEquities", day, code="PETR4", max_pages=1)
            msg = f"PETR4 em {day} ({len(out.get('columns') or [])} colunas)"
        elif cid == "anbima":
            from . import canaries
            msg = canaries.run_anbima()
        elif cid == "snd":
            from . import canaries
            msg = canaries.run_snd()
        elif cid == "cboe":
            from . import canaries
            msg = canaries.run_cboe()
        elif cid == "finra":
            from . import canaries
            msg = canaries.run_finra()
        elif cid == "pmperps":
            from . import canaries
            msg = canaries.run_pmperps()
        elif cid == "hyperliquid":
            from . import canaries
            msg = canaries.run_hyperliquid()
        elif cid == "polygon":
            from .sources import polygon
            msg = polygon.test()
        elif cid == "alpaca":
            from .sources import alpaca
            msg = alpaca.test()
        elif cid == "adsblol":
            from . import aircraft
            r = aircraft.region({"bbox": "-24,-47.25,-23,-46"})
            msg = f"{r.get('count', 0)} aeronaves na área de São Paulo" + (" (cache/limite de ritmo)" if r.get("paced") else "")
        elif cid == "aisstream":
            import time
            from . import vessels
            if not vessels.status()["key"]:
                raise SourceError("AISStream", secrets.no_key_text("AISSTREAM_API_KEY"))
            vessels.vessels({"bbox": "SANTOS"})
            time.sleep(4)
            st = vessels.status()
            if st.get("last_error") and not st["connected"]:
                raise SourceError("AISStream", st["last_error"])
            msg = f"{'conectado' if st['connected'] else 'conectando'} · {st['messages']} mensagens · {st['tracked']} navios"
        elif cid == "anthropic":
            from . import ai
            try:
                msg = ai.ping()
            except ValueError as e:
                raise SourceError("Anthropic", str(e)) from None
        elif cid == "openai":
            from . import ai
            try:
                msg = ai.ping("openai")
            except ValueError as e:
                raise SourceError("OpenAI", str(e)) from None
        elif cid == "factset":
            from . import factset
            msg = factset.test()
        elif cid == "opensky":
            from . import aircraft
            r = aircraft.region({"bbox": "-24,-47.25,-23,-46", "src": "opensky"})
            if r.get("permission_required"):
                raise SourceError("OpenSky", "registre a referência da permissão por escrito antes de usar / record the written permission reference before using")
            msg = f"{r.get('count', 0)} aeronaves na área de São Paulo"
        elif cid == "mt5":
            from . import mt5feed
            st = mt5feed.status()
            if not st["available"]:
                raise SourceError("MT5", st["message"] or st["state"])
            msg = f"conectado ao MetaTrader 5 ({st['broker'] or 'corretora'}), só leitura de cotações"
        elif c.get("module"):  # connectors ported from FinceptTerminal: sources/<module>.py has test()
            import importlib
            if c.get("required") and c["secret"] and not secrets.lookup(c["secret"])[1]:
                raise SourceError(c["source"], secrets.no_key_text(c["secret"]) if secrets.isolated()
                                   else f"sem chave — cadastre {c['secret']} aqui / no key; add {c['secret']} here")
            msg = importlib.import_module(f".sources.{c['module']}", __package__).test()
        else:
            msg = "sem teste"
        return {"ok": True, "message": msg}
    except (SourceError, AssertionError, ValueError, KeyError) as e:
        if not isinstance(e, SourceError):
            from . import net
            net.record_error(c["source"], str(e))
        return {"ok": False, "message": str(e)}
