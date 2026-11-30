"""CAPS: semantic capability catalogue, request-time availability resolver and intent retriever (PBB-02/03/04/18).

Guide: docs/capabilities.md. Stdlib only. Nothing here registers routes or decides privacy on its own: it reads the
registries that already exist —

  app.ROUTES_GET / apidoc     every GET route, its path template, parameters and summary (auto-discovery)
  ai_exposure                 the privacy class of each route (route_class, PUBLIC_WHEN), read at call time
  contracts.CONTRACTS         contract tag / version of contracted routes
  connectors.CONNECTORS       connector ids, which ones need a key (only presence is ever checked, never the value)
  sources_inventory.INVENTORY delay kind of each source (delayed_data notes)
  packs                       optional-library packs (missing_pack)
  net.STATS                   circuit breaker / consecutive failures per source (source_down)
  fields.catalogue()          FLDS data dictionary, used as extra retrieval text

ENRICHED holds hand-written metadata for the priority flows (company analysis, start of day, thesis & portfolio,
quant & temporal); every other GET route is listed as coverage_status "auto_discovered" from apidoc, so the whole API
stays discoverable with its coverage declared. check_catalogue_freshness() reports drift between ENRICHED and the
registries (route gone, privacy class or contract changed, unknown connector / source / pack).

Permission boundary: resolve_availability() and retrieve() read ai.settings()["allow_portfolio"] themselves; an explicit
argument can only NARROW it (False), never widen it. The HTTP routes never take it from the request.
"""

import re
import threading
import unicodedata

from . import ai_exposure, sources_inventory

PUBLIC, PERSONAL, NEVER = ai_exposure.PUBLIC, ai_exposure.PERSONAL, ai_exposure.NEVER

FLOWS = ("company", "start_of_day", "portfolio", "quant")
TEMPORALITY = ("point_in_time", "current_snapshot", "in_sample_descriptive", "out_of_sample_test",
               "approximate_reconstructed")
COVERAGE = ("enriched", "auto_discovered")
RETURN_BASIS = ("total_return", "price_only", "twr", "mwr", "n/a")
MARKETS = ("BR", "US", "GLOBAL", "CRYPTO")

# Availability states (PBB-03). "available" is the absence of any blocking / partial issue.
STATES = ("available", "missing_key", "missing_permission", "provider_plan", "source_down", "delayed_data",
          "short_history", "missing_pack", "unsupported")
_SEVERITY_ORDER = ("unsupported", "missing_permission", "missing_pack", "missing_key", "provider_plan", "source_down",
                   "short_history", "delayed_data")

MISSING_IS_NOT_ZERO = {
    "pt": "Dado ausente é ausente (null), nunca zero: uma parte bloqueada não entra como 0 em nenhuma conta.",
    "en": "Missing data is missing (null), never zero: a blocked part never enters any calculation as 0."}


def _t(pt: str, en: str) -> dict:
    return {"pt": pt, "en": en}


def _in(name: str, required: bool, typ: str, pt: str, en: str) -> dict:
    return {"name": name, "required": required, "type": typ, "description": _t(pt, en)}


TICKER = _in("ticker", True, "ticker", "Ativo: PETR4, AAPL.US, BTC-USD.CRYPTO", "Security: PETR4, AAPL.US, BTC-USD.CRYPTO")
TICKERS = _in("tickers", False, "list", "Lista de ativos separados por vírgula", "Comma-separated list of securities")
REGION = _in("region", True, "enum", "Região: BR, US (EU quando houver)", "Region: BR, US (EU where available)")
YEARS = _in("years", False, "int", "Janela em anos", "Window in years")
PERIOD = _in("period", False, "enum", "Período: 1M, 3M, YTD, 1Y, 3Y, 5Y, MAX", "Period: 1M, 3M, YTD, 1Y, 3Y, 5Y, MAX")


def _key(connector: str, pt: str, en: str, *, markets=None, essential: bool = True) -> dict:
    """A connector key the capability needs (presence only). essential=False: only `unlocks` is lost without it."""
    return {"connector": connector, "markets": list(markets) if markets else None, "essential": essential,
            "unlocks": _t(pt, en)}


def _plan(connector: str, pt: str, en: str, *, markets=None, essential: bool = True, intraday_only: bool = False) -> dict:
    """A feature that needs a paid provider plan (brapi Pro, the user's FactSet licence…)."""
    return {"connector": connector, "markets": list(markets) if markets else None, "essential": essential,
            "intraday_only": intraday_only, "feature": _t(pt, en)}


def _hist(days: int, pt: str, en: str, *, connector: str | None = None, markets=None) -> dict:
    """History limit: with `connector`, only while that connector has no key (keyless tier); else always (local)."""
    return {"days": days, "connector": connector, "markets": list(markets) if markets else None, "detail": _t(pt, en)}


def _pack(pack: str, pt: str, en: str, *, essential: bool = True) -> dict:
    return {"pack": pack, "essential": essential, "unlocks": _t(pt, en)}


def _alt(to: str, when, pt: str, en: str) -> dict:
    """An alternative offered when one of the `when` states hits; `difference` says what is NOT the same."""
    return {"to": to, "when": list(when), "difference": _t(pt, en)}


_PTAX_DIFF = ("PTAX é a taxa de fechamento (fixing) do BCB, publicada uma vez por dia — não é preço intradiário nem "
              "cotação ao vivo; não serve para timing dentro do pregão.",
              "PTAX is the BCB closing fixing, published once a day — not an intraday price or a live quote; it does "
              "not serve for timing within the session.")
_PROXY_DIFF = ("Um ETF (BOVA11, IVVB11, EWZ…) é um proxy, não o ativo/índice original: taxa de administração, erro de "
               "rastreamento, horário de negociação e moeda podem diferir.",
               "An ETF (BOVA11, IVVB11, EWZ…) is a proxy, not the original asset/index: fees, tracking error, trading "
               "hours and currency may differ.")
_DAILY_DIFF = ("Fechamento diário, não intradiário: mostra o último pregão encerrado, não o movimento do dia.",
               "Daily close, not intraday: shows the last completed session, not today's move.")


def _cap(id, flow, command, route, template, *, problem, inputs=(), markets=(), frequency="on_demand", units="n/a",
         return_basis="n/a", temporality="current_snapshot", outputs=(), connectors=(), packs=(), sources=(),
         limitations=None, examples=(), keywords=(), declared_privacy=PUBLIC, declared_contract=None, keys=(),
         plans=(), history=(), pack_rules=(), intraday=False, delay_note=None, alternatives=(),
         temporality_modes=(), aliases=(), primary=None, public_variant=None, fields_fn=None) -> dict:
    return {"id": id, "flow": flow, "command": command, "aliases": list(aliases), "route_pattern": route,
            "route_template": template, "problem": problem, "inputs": list(inputs), "markets": list(markets),
            "frequency": frequency, "units": units, "return_basis": return_basis, "temporality": temporality,
            "temporality_modes": list(temporality_modes), "outputs": list(outputs),
            "dependencies": {"connectors": list(connectors), "packs": list(packs), "sources": list(sources)},
            "limitations": limitations or _t("—", "—"), "examples": list(examples), "keywords": list(keywords),
            "declared_privacy": declared_privacy, "declared_contract": declared_contract,
            "requires": {"keys": list(keys), "plans": list(plans), "history": list(history), "packs": list(pack_rules),
                         "intraday": intraday,
                         "primary": dict(primary) if primary else {c: None for c in connectors[:1]}},
            "delay_note": delay_note, "alternatives": list(alternatives), "public_variant": public_variant,
            "fields_function": fields_fn or command}


# ------------------------------------------------------------------ the enriched catalogue

ENRICHED: list[dict] = [
    # ---------------------------------------------------------------- company analysis
    _cap("cap.company.desc", "company", "DESC", r"^/api/security/([A-Za-z0-9._^=\-]+)$", "/api/security/{ticker}",
         problem=_t("Quem é a empresa ou o ativo: cadastro, nome, setor, código CVM, classe, moeda e bolsa.",
                    "Who the company or asset is: registry, name, sector, CVM code, class, currency and exchange."),
         inputs=[TICKER], markets=["BR", "US", "CRYPTO", "GLOBAL"], aliases=["DES"],
         outputs=["ticker", "name", "cd_cvm", "class", "currency", "mic", "sector"],
         connectors=["cvm", "edgar", "brapi", "coingecko"], sources=["cvm", "edgar", "brapi", "coingecko"],
         keys=[_key("edgar", "Perfil de empresas dos EUA (SEC EDGAR exige o User-Agent com contato)",
                    "US company profiles (SEC EDGAR requires the contact User-Agent)", markets=["US"], essential=False)],
         limitations=_t("Cadastro, não análise; empresas fora do cadastro CVM/SEC voltam 'não encontrado'.",
                        "Registry, not analysis; names outside the CVM/SEC registry come back 'not found'."),
         examples=["DESC PETR4", "GET /api/security/PETR4"],
         keywords=["empresa", "companhia", "cadastro", "perfil", "setor", "descricao", "quem e", "company", "profile",
                   "sector", "description", "ticker"]),
    _cap("cap.company.fin", "company", "FIN", r"^/api/fin/([A-Za-z0-9._^=\-]+)$", "/api/fin/{ticker}",
         problem=_t("Demonstrações financeiras como arquivadas (DRE, balanço, fluxo de caixa), trimestrais e anuais.",
                    "Financial statements as filed (income statement, balance sheet, cash flow), quarterly and annual."),
         inputs=[TICKER, _in("stmt", False, "enum", "DRE | BPA | BPP | DFC", "income | assets | liabilities | cash flow"),
                 _in("view", False, "enum", "trimestral ou anual", "quarterly or annual"), YEARS],
         markets=["BR", "US"], frequency="Q/A", units="BRL / local currency (filed units)", declared_contract="fin.v1",
         outputs=["columns", "rows", "restated", "derived_q4", "metadata"],
         connectors=["cvm", "edgar"], sources=["cvm", "edgar"],
         keys=[_key("edgar", "Demonstrações de empresas dos EUA (XBRL da SEC)", "US company statements (SEC XBRL)",
                    markets=["US"])],
         delay_note=_t("CVM: o arquivamento aparece quando a CVM republica seus arquivos (defasagem não medida).",
                       "CVM: a filing shows once CVM republishes its files (lag not measured)."),
         limitations=_t("Última versão arquivada (colunas reapresentadas marcadas); 4T derivado = anual − 9M. Para a "
                        "visão de uma data passada use DCF com asof.",
                        "Latest filed version (restated columns flagged); derived Q4 = annual − 9M. For the view as of a "
                        "past date use DCF with asof."),
         examples=["FIN PETR4", "GET /api/fin/PETR4?stmt=DRE&view=annual", "GET /api/fin/AAPL.US"],
         keywords=["balanco", "demonstracoes", "dre", "resultado", "resultados", "lucro", "receita", "fluxo de caixa",
                   "fundamentos", "trimestre", "statements", "income statement", "balance sheet", "cash flow",
                   "earnings", "revenue", "fundamentals", "exportadora"],
         alternatives=[_alt("cap.company.ee", ["missing_key", "source_down"],
                            "EE traz EPS reportado e consenso do Yahoo (não oficial), não as demonstrações arquivadas; "
                            "linhas ausentes ficam vazias, nunca zero.",
                            "EE gives reported EPS and Yahoo consensus (unofficial), not the filed statements; missing "
                            "lines stay empty, never zero.")]),
    _cap("cap.company.comps", "company", "COMP", r"^/api/comps/([A-Za-z0-9.]+)$", "/api/comps/{ticker}",
         problem=_t("Comparar a empresa com pares do setor: múltiplos (P/L, EV/EBITDA, P/VP), margens, ROE, dívida.",
                    "Compare the company with sector peers: multiples (P/E, EV/EBITDA, P/B), margins, ROE, leverage."),
         inputs=[TICKER, _in("peers", False, "list", "Pares explícitos", "Explicit peers"),
                 _in("n", False, "int", "Número de pares", "Number of peers")],
         markets=["BR"], frequency="D", units="ratio (×) / % / BRL",
         outputs=["rows", "median", "mean", "premium", "basis (provided|computed)"],
         connectors=["brapi", "factset"], sources=["brapi", "factset"],
         plans=[_plan("brapi", "Fundamentos e múltiplos da brapi (plano Pro)", "brapi fundamentals and multiples (Pro plan)"),
                _plan("factset", "Colunas futuras de consenso (licença FactSet do usuário; só exibição)",
                      "Forward consensus columns (the user's FactSet licence; display only)", essential=False)],
         keys=[_key("brapi", "Tabela de múltiplos (brapi Pro)", "Multiples table (brapi Pro)"),
               _key("factset", "Colunas de consenso futuro (FactSet)", "Forward consensus columns (FactSet)",
                    essential=False)],
         limitations=_t("Insumo ausente vira null, nunca 0; múltiplo com valor não positivo vira null.",
                        "A missing input gives null, never 0; a non-positive multiple becomes null."),
         examples=["COMP VALE3", "GET /api/comps/VALE3?n=8"],
         keywords=["pares", "comparaveis", "multiplos", "valuation", "p/l", "ev/ebitda", "setor", "exportadoras",
                   "peers", "comparables", "multiples", "screen", "relative value"]),
    _cap("cap.company.dcf", "company", "DCF", r"^/api/dcf/([A-Za-z0-9.\-]+)$", "/api/dcf/{ticker}",
         problem=_t("Valor intrínseco por fluxo de caixa descontado (FCFF ou lucro residual) com WACC e premissas.",
                    "Intrinsic value by discounted cash flow (FCFF or residual income) with WACC and assumptions."),
         inputs=[TICKER, _in("asof", False, "date", "Data de corte (ponto no tempo)", "Cut-off date (point in time)"),
                 _in("model", False, "enum", "fcff | ri", "fcff | ri")],
         markets=["BR", "US"], frequency="on_demand", units="BRL / local currency per share", declared_contract="dcf.v1",
         temporality_modes=[{"when": "asof=YYYY-MM-DD", "temporality": "point_in_time"}],
         outputs=["valuation.value_per_share", "upside", "wacc", "basis", "pit", "warnings"],
         connectors=["cvm", "edgar", "brapi", "bcb", "factset"], sources=["cvm", "edgar", "brapi", "bcb", "factset"],
         keys=[_key("edgar", "DCF de empresas dos EUA (XBRL da SEC)", "DCF of US companies (SEC XBRL)", markets=["US"]),
               _key("factset", "Semente de consenso FactSet", "FactSet consensus seed", essential=False)],
         limitations=_t("Sem asof é o retrato atual (últimos arquivamentos); premissas padrão são premissas, não fatos.",
                        "Without asof it is the current snapshot (latest filings); default assumptions are assumptions, "
                        "not facts."),
         examples=["DCF PETR4", "GET /api/dcf/PETR4"],
         keywords=["fluxo de caixa descontado", "valor intrinseco", "valuation", "preco justo", "fcff", "dcf",
                   "discounted cash flow", "intrinsic value", "fair value", "upside"]),
    _cap("cap.company.dcf_asof", "company", "DCF", r"^/api/dcf/([A-Za-z0-9.\-]+)$", "/api/dcf/{ticker}",
         problem=_t("DCF como era conhecível numa data passada: só arquivamentos recebidos até asof, preço e WACC daquela data.",
                    "DCF as it was knowable on a past date: only filings received by asof, that date's price and WACC."),
         inputs=[TICKER, _in("asof", True, "date", "Data de corte YYYY-MM-DD", "Cut-off date YYYY-MM-DD")],
         markets=["BR", "US"], units="BRL / local currency per share", temporality="point_in_time",
         declared_contract="dcf.v1", outputs=["pit.coverage", "pit.missing", "valuation", "hybrid"],
         connectors=["cvm", "edgar", "brapi", "bcb"], sources=["cvm", "edgar", "brapi", "bcb"],
         keys=[_key("edgar", "DCF ponto no tempo de empresas dos EUA", "Point-in-time DCF of US companies", markets=["US"])],
         limitations=_t("Insumo sem valor até asof nunca é trocado pelo de hoje: o resultado fica marcado 'hybrid' ou sem número.",
                        "An input with no value by asof is never replaced by today's: the result is flagged 'hybrid' or "
                        "has no number."),
         examples=["DCF PETR4 asof 2022-12-30", "GET /api/dcf/PETR4?asof=2022-12-30"],
         keywords=["ponto no tempo", "data passada", "sem look-ahead", "asof", "historico", "point in time",
                   "as of", "backtest valuation", "dcf"]),
    _cap("cap.company.wacc", "company", "WACC", r"^/api/wacc/([A-Za-z0-9.\-]+)$", "/api/wacc/{ticker}",
         problem=_t("Custo de capital (WACC): taxa livre de risco, beta, prêmio de risco, custo da dívida e estrutura.",
                    "Cost of capital (WACC): risk-free rate, beta, risk premium, cost of debt and capital structure."),
         inputs=[TICKER], markets=["BR", "US"], units="% a.a.", declared_contract="wacc.v1",
         outputs=["wacc", "ke", "kd", "inputs", "coverage"], connectors=["bcb", "brapi", "cvm", "fred"],
         sources=["bcb", "brapi", "cvm", "fred"],
         keys=[_key("fred", "Taxa livre de risco dos EUA (FRED)", "US risk-free rate (FRED)", markets=["US"], essential=False)],
         limitations=_t("Beta histórico e prêmio de risco padrão são estimativas.", "Historical beta and the default risk premium are estimates."),
         examples=["WACC PETR4", "GET /api/wacc/PETR4"],
         keywords=["custo de capital", "wacc", "beta", "juros", "premio de risco", "custo da divida", "cost of capital",
                   "discount rate", "valuation"]),
    _cap("cap.company.score", "company", "SCORE", r"^/api/fscore/([A-Za-z0-9.\-]+)$", "/api/fscore/{ticker}",
         problem=_t("Saúde contábil: Piotroski F, Altman Z (variante pelo setor) e Beneish M (manipulação de lucros).",
                    "Accounting health: Piotroski F, Altman Z (sector variant) and Beneish M (earnings manipulation)."),
         inputs=[TICKER, YEARS], markets=["BR", "US"], frequency="Q/A", units="points / ratio",
         outputs=["piotroski_f", "altman_z", "beneish_m", "status"], connectors=["cvm", "edgar"], sources=["cvm", "edgar"],
         keys=[_key("edgar", "Scores de empresas dos EUA", "Scores of US companies", markets=["US"])],
         limitations=_t("n/a para bancos e seguradoras; refresh e Z original da B3 disparam downloads (bloqueados para a IA).",
                        "n/a for banks and insurers; refresh and the original Z on B3 start downloads (refused for the AI)."),
         examples=["SCORE PETR4", "GET /api/fscore/PETR4"],
         keywords=["piotroski", "altman", "beneish", "qualidade", "falencia", "fraude", "saude financeira", "quality",
                   "distress", "manipulation", "risco", "accounting"]),
    _cap("cap.company.ffld", "company", "FFLD", r"^/api/ffld/([A-Za-z0-9.\-]+)$", "/api/ffld/{ticker}",
         problem=_t("Football field de valuation: faixas do DCF, múltiplos dos pares, preço-alvo dos analistas e 52 semanas.",
                    "Valuation football field: DCF ranges, peer multiples, analyst targets and the 52-week range."),
         inputs=[TICKER, _in("cases", False, "bool", "1 = inclui casos DCF salvos (pessoal)", "1 = adds saved DCF cases (personal)")],
         markets=["BR", "US"], units="BRL / local currency per share", declared_privacy=PERSONAL,
         public_variant=_t("Sem cases=1 o football field usa só dados públicos.", "Without cases=1 the football field uses public data only."),
         outputs=["bars", "price", "low", "high"], connectors=["cvm", "brapi", "yahoo"], sources=["cvm", "brapi", "yahoo"],
         plans=[_plan("brapi", "Faixa de múltiplos dos pares (brapi Pro)", "Peer-multiples band (brapi Pro)", markets=["BR"],
                      essential=False)],
         limitations=_t("Cada faixa vem de um método diferente; faixa ausente não aparece (não é zero).",
                        "Each band comes from a different method; a missing band is absent (not zero)."),
         examples=["FFLD PETR4", "GET /api/ffld/PETR4"],
         keywords=["football field", "faixas de valuation", "preco alvo", "valuation", "dcf", "multiplos",
                   "target range"]),
    _cap("cap.company.dcfmc", "company", "DCFMC", r"^/api/dcfmc/([A-Za-z0-9.\-]+)$", "/api/dcfmc/{ticker}",
         problem=_t("Incerteza do DCF: Monte Carlo do valor por ação (P5–P95, P(valor > preço)) e tornado de sensibilidade.",
                    "DCF uncertainty: Monte Carlo of value per share (P5–P95, P(value > price)) and a sensitivity tornado."),
         inputs=[TICKER, _in("n", False, "int", "Simulações", "Simulations"), _in("seed", False, "int", "Semente", "Seed")],
         markets=["BR", "US"], units="BRL / local currency per share",
         outputs=["percentiles", "prob_above_price", "tornado"], connectors=["cvm", "edgar", "brapi"],
         sources=["cvm", "edgar", "brapi"],
         keys=[_key("edgar", "Monte Carlo de empresas dos EUA", "Monte Carlo of US companies", markets=["US"])],
         limitations=_t("As distribuições das premissas são escolhas do modelo, não probabilidades observadas.",
                        "The assumption distributions are model choices, not observed probabilities."),
         examples=["DCFMC PETR4", "GET /api/dcfmc/PETR4?n=5000&seed=1"],
         keywords=["monte carlo", "sensibilidade", "incerteza", "tornado", "cenarios", "sensitivity", "uncertainty",
                   "valuation", "dcf"]),
    _cap("cap.company.docs", "company", "DOCS", r"^/api/docs/([A-Za-z0-9._^=\-]+)$", "/api/docs/{ticker}",
         problem=_t("Documentos arquivados: fatos relevantes, comunicados, ITR/DFP (CVM IPE) e 10-K/10-Q/8-K (SEC).",
                    "Filed documents: material facts, notices, ITR/DFP (CVM IPE) and 10-K/10-Q/8-K (SEC)."),
         inputs=[TICKER, YEARS], markets=["BR", "US"], frequency="event",
         outputs=["items (date, kind, title, url, sha256)"], connectors=["cvm", "edgar"], sources=["cvm", "edgar"],
         keys=[_key("edgar", "Documentos da SEC", "SEC documents", markets=["US"])],
         limitations=_t("Lista e metadados; o texto é lido sob demanda.", "List and metadata; the text is read on demand."),
         examples=["DOCS PETR4", "GET /api/docs/PETR4"],
         keywords=["documentos", "fato relevante", "comunicado", "arquivamentos", "filings", "10-k", "8-k", "ipe",
                   "documents", "disclosure"]),
    _cap("cap.company.news", "company", "NEWS", r"^/api/news$", "/api/news",
         problem=_t("Notícias recentes (IBGE, BCB, CVM e veículos) filtradas por ativo, tema ou região.",
                    "Recent news (IBGE, BCB, CVM and outlets) filtered by security, topic or region."),
         declared_privacy=PERSONAL,
         inputs=[_in("ticker", False, "ticker", "Ativo", "Security"), _in("topic", False, "text", "Tema", "Topic"),
                 _in("hours", False, "int", "Janela em horas", "Window in hours")],
         markets=["BR", "GLOBAL"], frequency="intraday", units="n/a",
         outputs=["items (title, link, lead, published_at, tickers, topics)"], connectors=["news"], sources=["news"],
         limitations=_t("Só título, link e lead (≤300 caracteres); uso pessoal.", "Title, link and lead only (≤300 characters); personal use."),
         examples=["NEWS PETR4", "GET /api/news?ticker=PETR4&hours=48"],
         keywords=["noticias", "manchetes", "imprensa", "fatos", "news", "headlines", "press"]),
    _cap("cap.company.nsig", "company", "NSIG", r"^/api/nsig/([A-Za-z0-9.\-^]+)$", "/api/nsig/{ticker}",
         problem=_t("Aceleração de cobertura de notícias de um ativo (z contra 28 dias) e notícias × retorno/volume.",
                    "News-coverage acceleration for a security (z vs 28 days) and news vs return/volume."),
         inputs=[TICKER, _in("days", False, "int", "Dias", "Days")], markets=["BR", "US"], frequency="D",
         units="z-score / count", outputs=["windows", "daily_counts", "events", "returns"],
         connectors=["news", "brapi"], sources=["news", "brapi"],
         limitations=_t("Descritivo: contagem de notícias não é sinal validado.", "Descriptive: news counts are not a validated signal."),
         examples=["NSIG PETR4", "GET /api/nsig/PETR4"],
         keywords=["sinal de noticias", "aceleracao", "cobertura", "buzz", "news signal", "attention", "noticias"]),
    _cap("cap.company.ee", "company", "EE", r"^/api/ee/([A-Za-z0-9.\-]+)$", "/api/ee/{ticker}",
         problem=_t("Resultados e estimativas: último e próximo balanço, consenso vs realizado (EPS), revisões.",
                    "Earnings & estimates: last and next report, consensus vs actual (EPS), revisions."),
         inputs=[TICKER], markets=["US", "BR", "GLOBAL"], frequency="Q/A", units="EPS (local currency) / %",
         outputs=["last", "next", "surprises", "estimates", "ltg", "targets"], connectors=["yahoo"], sources=["yahoo"],
         limitations=_t("Yahoo não oficial; a data do próximo balanço pode ser estimada (não confirmada).",
                        "Unofficial Yahoo; the next report date may be an estimate (not confirmed)."),
         examples=["EE AAPL.US", "GET /api/ee/AAPL.US"],
         keywords=["resultados", "balanco", "lucro por acao", "eps", "consenso", "estimativas", "surpresa",
                   "earnings", "estimates", "consensus", "surprise", "guidance"]),
    _cap("cap.company.analyst", "company", "ANR", r"^/api/analyst/([A-Za-z0-9.\-]+)$", "/api/analyst/{ticker}",
         problem=_t("Recomendações e preços-alvo dos analistas, mudanças de rating e revisões de EPS.",
                    "Analyst recommendations and price targets, rating changes and EPS revisions."),
         inputs=[TICKER], markets=["US", "BR", "GLOBAL"], frequency="D", units="local currency / count",
         outputs=["recommendation", "targets", "rating_changes", "eps_revisions"], connectors=["yahoo"], sources=["yahoo"],
         limitations=_t("Consenso de terceiros via Yahoo (não oficial).", "Third-party consensus via Yahoo (unofficial)."),
         examples=["ANR AAPL.US", "GET /api/analyst/AAPL.US"],
         keywords=["analistas", "recomendacao", "preco alvo", "rating", "compra", "venda", "analysts",
                   "recommendation", "price target", "upgrade", "downgrade"]),
    _cap("cap.company.prices", "company", "CHART", r"^/api/prices/([A-Za-z0-9._^=\-]+)$", "/api/prices/{ticker}",
         problem=_t("Histórico diário de preços (OHLC, volume) e fechamento ajustado por proventos.",
                    "Daily price history (OHLC, volume) and dividend-adjusted close."),
         inputs=[TICKER, YEARS], markets=["BR", "US", "CRYPTO", "GLOBAL"], aliases=["PRICES", "GP"], frequency="D",
         units="local currency", return_basis="price_only", declared_contract="prices.v1",
         outputs=["bars (date, open, high, low, close, adj_close, volume)", "dividends", "metadata"],
         connectors=["brapi", "tiingo", "yahoo", "coinbase", "binance"], sources=["brapi", "tiingo", "yahoo", "coinbase", "binance"],
         primary={"brapi": ["BR"]},
         keys=[_key("tiingo", "Preços EUA pela Tiingo (sem chave: reserva Yahoo)", "US prices via Tiingo (without a key: Yahoo fallback)",
                    markets=["US"], essential=False)],
         history=[_hist(90, "brapi sem token: ~3 meses de histórico na B3 (importe o COTAHIST para mais)",
                        "brapi without a token: ~3 months of B3 history (import COTAHIST for more)",
                        connector="brapi", markets=["BR"])],
         limitations=_t("Diário; adj_close ajusta proventos (não é retorno total — veja TRA).",
                        "Daily; adj_close adjusts for proceeds (not total return — see TRA)."),
         examples=["CHART PETR4", "GET /api/prices/PETR4?years=5"],
         keywords=["preco", "cotacao", "grafico", "historico", "fechamento", "price", "chart", "history", "close",
                   "ohlc", "dolar", "usdbrl"],
         alternatives=[_alt("cap.company.intraday", ["unsupported"],
                            "Barras intradiárias não são gravadas; B3 exige plano pago da brapi; volume EUA é só IEX.",
                            "Intraday bars are not stored; B3 needs a paid brapi plan; US volume is IEX only.")]),
    _cap("cap.company.intraday", "company", "CHART", r"^/api/bars/([A-Za-z0-9._^=\-]+)$", "/api/bars/{ticker}",
         problem=_t("Barras intradiárias (1 a 90 minutos) de ações B3, EUA e cripto.",
                    "Intraday bars (1 to 90 minutes) of B3 and US stocks and crypto."),
         inputs=[TICKER, _in("interval", False, "enum", "1m…90m", "1m…90m"), _in("range", False, "enum", "1d, 5d…", "1d, 5d…")],
         markets=["BR", "US", "CRYPTO", "GLOBAL"], aliases=["5MIN", "INTRADAY"], frequency="intraday", units="local currency",
         return_basis="price_only", intraday=True, outputs=["bars (time, open, high, low, close, volume)"],
         connectors=["brapi", "tiingo", "yahoo", "coinbase", "binance"], sources=["brapi", "tiingo", "yahoo", "coinbase", "binance"],
         primary={"brapi": ["BR"]},
         plans=[_plan("brapi", "Intradiário da B3 (plano pago da brapi)", "B3 intraday (paid brapi plan)", markets=["BR"])],
         keys=[_key("tiingo", "Intradiário EUA pela Tiingo IEX (reserva Yahoo)", "US intraday via Tiingo IEX (Yahoo fallback)",
                    markets=["US"], essential=False)],
         limitations=_t("Não gravado; índices, commodities e câmbio (macroseries) são recusados: use o diário.",
                        "Not stored; indices, commodities and FX (macroseries) are refused: use the daily chart."),
         examples=["CHART PETR4 5MIN", "GET /api/bars/PETR4?interval=5m&range=1d"],
         keywords=["intradiario", "minuto", "tempo real", "ao vivo", "intraday", "minute bars", "live", "realtime"],
         alternatives=[_alt("cap.company.prices", ["provider_plan", "missing_key", "source_down"], *_DAILY_DIFF),
                       _alt("cap.start.fx", ["unsupported"], *_PTAX_DIFF)]),
    _cap("cap.company.tr", "company", "TRA", r"^/api/tr/([A-Za-z0-9.\-^]+)$", "/api/tr/{ticker}",
         problem=_t("Retorno total (proventos reinvestidos) vs retorno de preço de um ativo, por período e ano.",
                    "Total return (proceeds reinvested) vs price return of one security, by period and year."),
         inputs=[TICKER, PERIOD], markets=["BR", "US", "CRYPTO", "GLOBAL"], frequency="D", units="%",
         return_basis="total_return", declared_contract="total_return.v1",
         outputs=["metrics (tr, pr, dy_12m, vol, max_drawdown)", "years", "dividends"], primary={"brapi": ["BR"]},
         connectors=["brapi", "tiingo", "yahoo"], sources=["brapi", "tiingo", "yahoo"],
         history=[_hist(90, "brapi sem token: ~3 meses na B3", "brapi without a token: ~3 months on B3", connector="brapi",
                        markets=["BR"])],
         limitations=_t("Proventos reinvestidos no fechamento da data ex; JCP bruto.", "Proceeds reinvested at the ex-date close; JCP gross."),
         examples=["TRA PETR4", "GET /api/tr/PETR4?period=5Y"],
         keywords=["retorno total", "dividendos", "proventos", "reinvestido", "dividend yield", "total return",
                   "dividends", "yield", "performance"]),
    _cap("cap.company.tra", "company", "TRA", r"^/api/tra$", "/api/tra",
         problem=_t("Retorno total de uma lista de ativos lado a lado (preço vs proventos).",
                    "Total return of a list of securities side by side (price vs proceeds)."),
         inputs=[_in("tickers", True, "list", "Ativos", "Securities"), PERIOD], markets=["BR", "US", "CRYPTO", "GLOBAL"],
         frequency="D", units="%", return_basis="total_return", declared_contract="tra.v1",
         outputs=["items", "metrics", "years"], primary={"brapi": ["BR"]}, connectors=["brapi", "tiingo", "yahoo"], sources=["brapi", "tiingo", "yahoo"],
         history=[_hist(90, "brapi sem token: ~3 meses na B3", "brapi without a token: ~3 months on B3", connector="brapi",
                        markets=["BR"])],
         examples=["TRA PETR4 VALE3 SUZB3", "GET /api/tra?tickers=PETR4,VALE3&period=3Y"],
         keywords=["retorno total", "comparar retornos", "dividendos", "total return", "compare returns"]),
    _cap("cap.company.em", "company", "EM", r"^/api/em/([A-Za-z0-9._\-]+)$", "/api/em/{ticker}",
         problem=_t("Matriz de resultados: uma linha (receita, lucro…) por trimestre fiscal × ano, com crescimento.",
                    "Earnings matrix: one figure (revenue, earnings…) by fiscal quarter × year, with growth."),
         inputs=[TICKER, _in("figure", False, "enum", "Linha", "Figure"), YEARS], markets=["BR", "US"], frequency="Q/A",
         units="BRL / local currency", outputs=["matrix", "growth", "multiples_inputs"], connectors=["cvm", "edgar"],
         sources=["cvm", "edgar"], keys=[_key("edgar", "Matriz de empresas dos EUA", "Matrix of US companies", markets=["US"])],
         examples=["EM PETR4", "GET /api/em/PETR4?figure=revenue"],
         keywords=["resultados trimestrais", "crescimento", "receita", "lucro", "sazonalidade", "earnings matrix",
                   "quarterly results", "growth", "resultados"]),

    # ---------------------------------------------------------------- start of day
    _cap("cap.start.home", "start_of_day", "HOME", r"^/api/home$", "/api/home",
         problem=_t("Tela de início do dia: P&L da carteira, alertas desde a última visita, agenda e balanços de hoje, notícias.",
                    "Start-of-day screen: portfolio P&L, alerts since the last visit, today's calendar and earnings, news."),
         inputs=[_in("sections", False, "list", "pnl, alerts, calendar, news", "pnl, alerts, calendar, news"),
                 _in("since", False, "datetime", "Desde quando", "Since when")],
         markets=["BR", "US", "GLOBAL"], frequency="D", units="BRL / count", declared_privacy=PERSONAL,
         outputs=["pnl", "alerts", "calendar", "news"], connectors=["brapi", "cvm", "news"], sources=["brapi", "cvm", "news"],
         limitations=_t("Agrega o que o worker já tem: não busca preços por conta própria.",
                        "Aggregates what the worker already holds: never fetches prices on its own."),
         examples=["HOME", "GET /api/home?sections=pnl,alerts"],
         keywords=["inicio do dia", "resumo", "bom dia", "painel", "minha carteira", "start of day", "morning",
                   "briefing", "dashboard", "acompanhamento"]),
    _cap("cap.start.monitor", "start_of_day", "W", r"^/api/monitor$", "/api/monitor",
         problem=_t("Monitor de listas de acompanhamento: preço, variação e campos escolhidos de cada ativo.",
                    "Watch-list monitor: price, change and chosen fields of each security."),
         inputs=[TICKERS, _in("fields", False, "list", "Campos", "Fields"),
                 _in("formulas", False, "list", "Colunas de fórmula salvas (pessoal)", "Saved formula columns (personal)")],
         markets=["BR", "US", "CRYPTO", "GLOBAL"], frequency="intraday", units="local currency / %",
         declared_privacy=PERSONAL, intraday=True,
         public_variant=_t("Sem formulas= as linhas do monitor usam só dados públicos.",
                           "Without formulas= the monitor rows use public data only."),
         outputs=["rows (ticker, last, chg, pct, fields…)"], connectors=["brapi", "tiingo", "finnhub"],
         sources=["brapi", "tiingo", "finnhub"],
         limitations=_t("Cotações atrasadas conforme a fonte.", "Quotes delayed per source."),
         examples=["W", "GET /api/monitor?tickers=PETR4,VALE3,SUZB3"],
         keywords=["monitor", "lista de acompanhamento", "watchlist", "acompanhamento", "minhas acoes", "watch list",
                   "exportadoras"]),
    _cap("cap.start.alerts", "start_of_day", "ALRT", r"^/api/alerts$", "/api/alerts",
         problem=_t("Alertas de arquivamentos (CVM IPE, SEC) dos ativos das listas W.",
                    "Filing alerts (CVM IPE, SEC) for the W-list securities."),
         inputs=[_in("since", False, "datetime", "Desde", "Since"), _in("unread", False, "bool", "Só não lidos", "Unread only")],
         markets=["BR", "US"], frequency="event", declared_privacy=PERSONAL,
         outputs=["items (ticker, kind, title, importance, first_seen)"], connectors=["cvm", "edgar"], sources=["cvm", "edgar"],
         keys=[_key("edgar", "Alertas de arquivamentos da SEC", "SEC filing alerts", markets=["US"], essential=False)],
         examples=["ALRT", "GET /api/alerts?unread=1"],
         keywords=["alertas", "fato relevante", "avisos", "alerts", "filings", "notifications", "acompanhamento"]),
    _cap("cap.start.salt", "start_of_day", "SALT", r"^/api/salt$", "/api/salt",
         problem=_t("Disparos recentes dos alertas de preço (inclusive os desenhados no gráfico).",
                    "Recent price-alert firings (chart-drawn alerts included)."),
         inputs=[_in("days", False, "int", "Dias", "Days")], markets=["BR", "US", "CRYPTO", "GLOBAL"], frequency="event",
         declared_privacy=PERSONAL, outputs=["items (ticker, level, fired_at, acked)"], connectors=["brapi"], sources=["brapi"],
         examples=["SALT", "GET /api/salt?days=7"],
         keywords=["alerta de preco", "gatilho", "disparos", "price alert", "trigger", "stop"]),
    _cap("cap.start.calendar", "start_of_day", "CAL", r"^/api/calendar$", "/api/calendar",
         problem=_t("Agenda econômica: divulgações (IPCA, payroll, Copom, FOMC…) com projeção, anterior e realizado.",
                    "Economic calendar: releases (CPI, payroll, Copom, FOMC…) with forecast, previous and actual."),
         inputs=[_in("from", False, "date", "De", "From"), _in("to", False, "date", "Até", "To"),
                 _in("region", False, "enum", "BR, US, GLOBAL", "BR, US, GLOBAL")],
         markets=["BR", "US", "GLOBAL"], frequency="event", units="as released",
         outputs=["events (time, country, name, impact, forecast, previous, actual)"],
         connectors=["tradingview", "forexfactory"], sources=["tradingview", "forexfactory", "ibge", "bcb_site"],
         limitations=_t("Feeds não oficiais; horários e projeções podem divergir da fonte oficial.",
                        "Unofficial feeds; times and forecasts may differ from the official source."),
         examples=["CAL", "GET /api/calendar?region=BR"],
         keywords=["agenda", "calendario economico", "divulgacoes", "copom", "fomc", "ipca", "payroll", "economic calendar",
                   "releases", "juros", "inflacao"]),
    _cap("cap.start.ern", "start_of_day", "ERN", r"^/api/ern$", "/api/ern",
         problem=_t("Calendário de resultados: próximas divulgações (ITR, DFP, teleconferências) de uma lista de ativos.",
                    "Earnings calendar: upcoming releases (ITR, DFP, calls) for a list of securities."),
         declared_privacy=PERSONAL,
         inputs=[TICKERS, _in("days", False, "int", "Dias à frente", "Days ahead")], markets=["BR", "US"], frequency="event",
         outputs=["items (ticker, date, kind, confirmed)"], connectors=["cvm", "edgar", "yahoo"], sources=["cvm", "edgar", "yahoo"],
         keys=[_key("edgar", "Datas de resultados dos EUA pela SEC", "US results dates from the SEC", markets=["US"], essential=False)],
         examples=["ERN PETR4 VALE3", "GET /api/ern?tickers=PETR4,VALE3&days=90"],
         keywords=["resultados", "calendario de resultados", "balancos", "temporada", "teleconferencia", "earnings calendar",
                   "earnings", "reporting dates"]),
    _cap("cap.start.gmm", "start_of_day", "GMM", r"^/api/gmm$", "/api/gmm",
         problem=_t("Maiores altas e quedas globais do dia/mês/ano em índices, ações, commodities, câmbio e cripto.",
                    "Largest global moves up and down over the day/month/year in indices, stocks, commodities, FX and crypto."),
         inputs=[_in("period", False, "enum", "1D, 1M, YTD, 1Y", "1D, 1M, YTD, 1Y")], markets=["GLOBAL", "BR", "US", "CRYPTO"],
         frequency="intraday", units="%", return_basis="price_only", intraday=True,
         outputs=["columns (indices, stocks, commodities, fx, crypto)"], connectors=["brapi", "hyperliquid"],
         sources=["brapi", "hyperliquid"],
         limitations=_t("Cotações atrasadas; uma coluna que falha fica de fora (anotada em notes).",
                        "Delayed quotes; a failing column is left out (noted in notes)."),
         examples=["GMM", "GET /api/gmm?period=1D"],
         keywords=["mercados globais", "maiores altas", "maiores quedas", "commodities", "dolar", "global movers",
                   "market moves", "macro"],
         alternatives=[_alt("cap.company.prices", ["source_down"], *_PROXY_DIFF)]),
    _cap("cap.start.wei", "start_of_day", "WEI", r"^/api/wei$", "/api/wei",
         problem=_t("Índices de ações do mundo: nível, variação do dia e do ano.",
                    "World equity indices: level, day and year-to-date change."),
         markets=["GLOBAL", "BR", "US"], frequency="intraday", units="index points / %", return_basis="price_only",
         intraday=True, outputs=["groups (index, last, chg, pct, ytd)"], connectors=["brapi"], sources=["brapi"],
         examples=["WEI", "GET /api/wei"],
         keywords=["indices mundiais", "bolsas", "ibovespa", "s&p", "world indices", "equity indices", "markets"],
         alternatives=[_alt("cap.company.prices", ["source_down"], *_PROXY_DIFF)]),
    _cap("cap.start.mkt", "start_of_day", "MKT", r"^/api/quotes$", "/api/quotes",
         problem=_t("Visão de mercado: índices, commodities, câmbio e leituras macro em uma tabela de cotações.",
                    "Market overview: indices, commodities, FX and macro readings in one quote table."),
         inputs=[_in("ids", False, "list", "USDBRL.FX, BOVA11, BTC-USD.CRYPTO…", "USDBRL.FX, BOVA11, BTC-USD.CRYPTO…")],
         markets=["GLOBAL", "BR", "US", "CRYPTO"], aliases=["COT"], frequency="intraday", units="local currency / %",
         return_basis="price_only", intraday=True, outputs=["rows (id, last, chg, pct, date, time, stale)"],
         connectors=["brapi", "tiingo", "finnhub", "coinbase"], sources=["brapi", "tiingo", "finnhub", "coinbase", "bcb_olinda"],
         delay_note=_t("Preço marcado com * não é cotação ao vivo; PTAX e spots EIA são valores únicos do dia.",
                       "A price marked * is not a live quote; PTAX and EIA spots are single daily values."),
         examples=["MKT", "GET /api/quotes?ids=USDBRL.FX,BOVA11"],
         keywords=["visao de mercado", "cotacoes", "dolar", "cambio", "ibovespa", "petroleo", "market overview", "quotes",
                   "fx", "commodities"],
         alternatives=[_alt("cap.start.fx", ["source_down", "delayed_data"], *_PTAX_DIFF),
                       _alt("cap.company.prices", ["source_down"], *_PROXY_DIFF)]),
    _cap("cap.start.macro", "start_of_day", "MACRO", r"^/api/macro/([A-Za-z]+)$", "/api/macro/{region}",
         problem=_t("Painel macro da região: Selic/Fed funds, inflação, câmbio, atividade, crédito.",
                    "Region macro panel: policy rate, inflation, FX, activity, credit."),
         inputs=[REGION], markets=["BR", "US"], frequency="D/M", units="% / index / BRL",
         outputs=["series (id, name, last, date, change)"], connectors=["bcb", "fred"], sources=["bcb", "fred"],
         keys=[_key("fred", "Painel macro dos EUA (FRED)", "US macro panel (FRED)", markets=["US"])],
         delay_note=_t("Séries mensais saem quando o instituto divulga.", "Monthly series arrive when the institute releases them."),
         examples=["MACRO BR", "GET /api/macro/BR"],
         keywords=["macro", "economia", "selic", "inflacao", "ipca", "juros", "cambio", "pib", "economy", "inflation",
                   "rates", "dolar"]),
    _cap("cap.start.curve", "start_of_day", "CURVE", r"^/api/curve/([A-Za-z]{2})$", "/api/curve/{region}",
         problem=_t("Curva de juros por vértice: DI/ETTJ no Brasil, Treasuries nos EUA, curva do euro.",
                    "Yield curve by tenor: DI/ETTJ in Brazil, Treasuries in the US, the euro curve."),
         inputs=[REGION], markets=["BR", "US", "GLOBAL"], aliases=["YIELDS"], frequency="D", units="% a.a.",
         outputs=["points (tenor, rate)", "date", "change"], connectors=["bcb", "brapi"], sources=["brapi", "ust", "ecb", "bcb"],
         history=[_hist(365, "Histórico local da curva DI ~1 ano (capturas locais)", "Local DI curve history ~1 year (local captures)",
                        markets=["BR"])],
         examples=["CURVE BR", "GET /api/curve/BR"],
         keywords=["curva de juros", "juros", "di1", "di futuro", "treasuries", "vertices", "yield curve", "rates",
                   "term structure", "ettj"]),
    _cap("cap.start.wirp", "start_of_day", "WIRP", r"^/api/wirp/([A-Za-z]{2})$", "/api/wirp/{region}",
         problem=_t("Trajetória de juros implícita no mercado para as próximas reuniões (Copom/FOMC).",
                    "Market-implied policy-rate path for the next meetings (Copom/FOMC)."),
         inputs=[REGION], markets=["BR", "US"], frequency="D", units="% a.a. / bps",
         outputs=["meetings (date, implied_rate, change_bps, probability)"], connectors=["brapi", "bcb"],
         sources=["brapi", "bcb", "bcb_site"],
         limitations=_t("Implícito na curva: inclui prêmio de risco, não é previsão do banco central.",
                        "Implied from the curve: includes term premium, not a central-bank forecast."),
         examples=["WIRP BR", "GET /api/wirp/BR"],
         keywords=["copom", "fomc", "juros implicitos", "politica monetaria", "selic", "juros", "rate path",
                   "implied rates", "monetary policy"]),
    _cap("cap.start.focus", "start_of_day", "FOCUS", r"^/api/focus/summary$", "/api/focus/summary",
         problem=_t("Expectativas do mercado (Focus/BCB): IPCA, Selic, câmbio e PIB por ano.",
                    "Market expectations (BCB Focus survey): IPCA, Selic, FX and GDP by year."),
         markets=["BR"], frequency="W", units="% / BRL", outputs=["indicators (median by year, change)"],
         connectors=["bcb"], sources=["bcb_olinda"],
         examples=["FOCUS", "GET /api/focus/summary"],
         keywords=["focus", "expectativas", "projecoes", "ipca", "selic", "cambio", "pib", "expectations", "forecasts",
                   "survey", "juros", "inflacao", "dolar"]),
    _cap("cap.start.fx", "start_of_day", "CROSS", r"^/api/fx/cross$", "/api/fx/cross",
         problem=_t("Câmbio: matriz de cruzamentos de moedas pelo fixing PTAX (BCB) ou BCE.",
                    "FX: currency cross matrix from the PTAX (BCB) or ECB fixing."),
         inputs=[_in("source", False, "enum", "PTAX | ECB", "PTAX | ECB"), _in("ccys", False, "list", "Moedas", "Currencies"),
                 _in("date", False, "date", "Data", "Date")],
         markets=["BR", "GLOBAL"], aliases=["FX", "PTAX"], frequency="D", units="currency per currency",
         outputs=["matrix", "rates", "date"], connectors=["bcb"], sources=["bcb_olinda", "ecb"],
         delay_note=_t("PTAX é fixing diário (~13h), não cotação intradiária.", "PTAX is a daily fixing (~1 pm), not an intraday quote."),
         examples=["CROSS", "GET /api/fx/cross?source=PTAX"],
         keywords=["dolar", "cambio", "ptax", "moedas", "usdbrl", "euro", "fx", "currency", "exchange rate", "dollar"]),

    # ---------------------------------------------------------------- thesis & portfolio
    _cap("cap.portfolio.tese", "portfolio", "TESE", r"^/api/tese$", "/api/tese",
         problem=_t("Teses de investimento: alvo, invalidação, horizonte, convicção, distância ao alvo e P&L.",
                    "Investment theses: target, invalidation, horizon, conviction, distance to target and P&L."),
         inputs=[_in("status", False, "enum", "ativa, realizada…", "active, realised…"), _in("ticker", False, "ticker", "Ativo", "Security")],
         markets=["BR", "US", "CRYPTO", "GLOBAL"], frequency="on_demand", units="% / local currency", declared_privacy=PERSONAL,
         outputs=["items (ticker, side, target, invalidation, horizon, conviction, pnl)"], connectors=["brapi"], sources=["brapi"],
         examples=["TESE", "GET /api/tese?status=ativa"],
         keywords=["tese", "teses", "invalidacao", "alvo", "conviccao", "thesis", "invalidation", "target", "conviction",
                   "minhas teses"]),
    _cap("cap.portfolio.deci", "portfolio", "DECI", r"^/api/deci$", "/api/deci",
         problem=_t("Diário de decisões: o que foi decidido, preço na decisão e agora, revisão e acerto.",
                    "Decision journal: what was decided, price at the decision and now, review and hit rate."),
         inputs=[_in("ticker", False, "ticker", "Ativo", "Security"), _in("thesis", False, "int", "Tese", "Thesis")],
         markets=["BR", "US", "CRYPTO", "GLOBAL"], declared_privacy=PERSONAL,
         outputs=["items (date, action, price_then, price_now, move, review)"], connectors=["brapi"], sources=["brapi"],
         examples=["DECI", "GET /api/deci?ticker=PETR4"],
         keywords=["decisoes", "diario", "journal", "decisions", "review", "tese"]),
    _cap("cap.portfolio.argos", "portfolio", "ARGOS", r"^/api/argos$", "/api/argos",
         problem=_t("Monitor de teses: sinais por tese aberta (preço vs invalidação, resultados, notícias, riscos).",
                    "Thesis monitor: signals per open thesis (price vs invalidation, results, news, risks)."),
         markets=["BR", "US", "GLOBAL"], frequency="D", declared_privacy=PERSONAL,
         outputs=["theses (signals, status, evidence)"], connectors=["brapi", "news", "cvm"], sources=["brapi", "news", "cvm"],
         examples=["ARGOS", "GET /api/argos"],
         keywords=["monitor de teses", "riscos a tese", "invalidacao", "sinais", "thesis monitor", "thesis risk",
                   "tese", "riscos"]),
    _cap("cap.portfolio.ledger", "portfolio", "LEDGER", r"^/api/ledger$", "/api/ledger",
         problem=_t("Carteira: lançamentos, posições, custo médio, P&L realizado e não realizado, proventos.",
                    "Portfolio: transactions, positions, average cost, realised and unrealised P&L, income."),
         markets=["BR", "US", "CRYPTO", "GLOBAL"], aliases=["PORT"], units="BRL", declared_privacy=PERSONAL,
         declared_contract="ledger.v1", outputs=["entries", "positions", "totals"], connectors=["brapi"], sources=["brapi"],
         examples=["PORT", "GET /api/ledger"],
         keywords=["carteira", "posicoes", "minha carteira", "lancamentos", "portfolio", "positions", "holdings", "pnl"]),
    _cap("cap.portfolio.perf", "portfolio", "PERF", r"^/api/perf$", "/api/perf",
         problem=_t("Desempenho da carteira: retorno ponderado pelo tempo (TWR) contra benchmarks.",
                    "Portfolio performance: time-weighted return (TWR) against benchmarks."),
         inputs=[_in("bench", False, "list", "Benchmarks", "Benchmarks"), PERIOD], markets=["BR"], frequency="D",
         units="%", return_basis="twr", declared_privacy=PERSONAL, declared_contract="perf.v1",
         outputs=["curve", "twr", "benchmarks", "basis"], connectors=["brapi", "bcb"], sources=["brapi", "bcb"],
         examples=["PERF", "GET /api/perf?bench=IBOV,CDI&period=1Y"],
         keywords=["desempenho", "rentabilidade", "twr", "benchmark", "cdi", "performance", "returns", "carteira"]),
    _cap("cap.portfolio.perf_stats", "portfolio", "PERF", r"^/api/perf/stats$", "/api/perf/stats",
         problem=_t("Estatísticas da carteira: Sharpe, Sortino, drawdown, beta, distribuição e Monte Carlo do TWR.",
                    "Portfolio statistics: Sharpe, Sortino, drawdown, beta, distribution and TWR Monte Carlo."),
         inputs=[_in("window", False, "int", "Janela", "Window"), PERIOD], markets=["BR"], units="% / ratio",
         return_basis="twr", temporality="in_sample_descriptive", declared_privacy=PERSONAL,
         declared_contract="perf_stats.v1", outputs=["metrics", "rolling", "simulation"], connectors=["brapi", "bcb"],
         sources=["brapi", "bcb"], examples=["PERF STATS", "GET /api/perf/stats"],
         keywords=["sharpe", "sortino", "drawdown", "estatisticas", "statistics", "risk adjusted", "carteira"]),
    _cap("cap.portfolio.risk", "portfolio", "RISK", r"^/api/risk$", "/api/risk",
         problem=_t("Risco da carteira: VaR e ES (histórico, paramétrico, GARCH), estresse e contribuição por ativo.",
                    "Portfolio risk: VaR and ES (historical, parametric, GARCH), stress and contribution per asset."),
         inputs=[_in("horizon", False, "int", "Horizonte (dias)", "Horizon (days)"), _in("conf", False, "float", "Confiança", "Confidence")],
         markets=["BR", "US", "CRYPTO", "GLOBAL"], units="% / BRL", temporality="in_sample_descriptive",
         declared_privacy=PERSONAL, declared_contract="risk.v1", outputs=["var", "es", "stress", "contributions"],
         connectors=["brapi"], sources=["brapi"],
         limitations=_t("Estimado na janela histórica; não é garantia de perda máxima.", "Estimated on the historical window; not a maximum-loss guarantee."),
         examples=["RISK", "GET /api/risk?horizon=1&conf=0.99"],
         keywords=["risco", "var", "expected shortfall", "estresse", "volatilidade", "risk", "stress", "drawdown",
                   "riscos", "carteira"]),
    _cap("cap.portfolio.expo", "portfolio", "EXPO", r"^/api/expo$", "/api/expo",
         problem=_t("Exposição da carteira: setores, moedas, fatores, concentração e sensibilidade a dólar e juros.",
                    "Portfolio exposure: sectors, currencies, factors, concentration and sensitivity to dollar and rates."),
         markets=["BR", "US", "GLOBAL"], units="% / beta", declared_privacy=PERSONAL,
         outputs=["by_sector", "by_currency", "concentration", "betas"], connectors=["brapi", "bcb"], sources=["brapi", "bcb"],
         examples=["EXPO", "GET /api/expo"],
         keywords=["exposicao", "concentracao", "setores", "moeda", "dolar", "juros", "exposure", "concentration",
                   "sectors", "carteira", "riscos"]),
    _cap("cap.portfolio.attr", "portfolio", "ATTR", r"^/api/attr$", "/api/attr",
         problem=_t("Atribuição Brinson–Fachler da carteira vs Ibovespa por setor (alocação, seleção, interação).",
                    "Brinson–Fachler attribution of the portfolio vs the Ibovespa by sector (allocation, selection, interaction)."),
         inputs=[PERIOD], markets=["BR"], units="p.p.", return_basis="total_return", temporality="approximate_reconstructed",
         declared_privacy=PERSONAL, outputs=["sectors (allocation, selection, interaction)", "active_return", "bench_gap"],
         connectors=["brapi"], sources=["brapi"],
         limitations=_t("Aproximado: benchmark reconstruído com a carteira teórica de hoje (sem rebalanceamentos), sem caixa "
                        "nem fluxos — pode diferir do TWR do PERF.",
                        "Approximate: benchmark reconstructed from today's theoretical portfolio (no rebalancing), no cash "
                        "or flows — can differ from PERF's TWR."),
         examples=["ATTR", "GET /api/attr?period=1Y"],
         keywords=["atribuicao", "brinson", "alocacao", "selecao", "attribution", "allocation", "selection", "carteira"]),

    # ---------------------------------------------------------------- quant & temporal
    _cap("cap.quant.regm", "quant", "REGM", r"^/api/regm/([A-Za-z0-9.\-^]+)$", "/api/regm/{ticker}",
         problem=_t("Regimes de mercado (HMM): alta, lateral, baixa, crash — probabilidade atual e histórico.",
                    "Market regimes (HMM): bull, sideways, bear, crash — current probability and history."),
         inputs=[TICKER, YEARS, _in("k", False, "int", "Número de estados", "Number of states")],
         markets=["BR", "US", "CRYPTO", "GLOBAL"], frequency="D/W", units="probability", temporality="in_sample_descriptive",
         outputs=["states", "current", "probabilities", "viterbi_path", "transition_matrix"], connectors=["brapi", "tiingo", "yahoo"],
         sources=["brapi", "tiingo", "yahoo"],
         limitations=_t("Ajustado na amostra inteira: descreve, não prevê (rótulos dentro da amostra).",
                        "Fitted on the whole sample: describes, does not forecast (in-sample labels)."),
         examples=["REGM IBOV", "GET /api/regm/PETR4?years=10&k=3"],
         keywords=["regime", "regimes", "hmm", "mercado em alta", "crash", "estado de mercado", "market regime", "bull", "bear"]),
    _cap("cap.quant.rmap", "quant", "RMAP", r"^/api/rmap$", "/api/rmap",
         problem=_t("Mapa de regimes de vários ativos: regime HMM e estado de volatilidade GARCH de cada um.",
                    "Regime map of many assets: HMM regime and GARCH volatility state of each."),
         inputs=[TICKERS, YEARS], markets=["BR", "US", "CRYPTO", "GLOBAL"], frequency="D", units="probability / %",
         temporality="in_sample_descriptive", outputs=["rows (regime, prob, vol_state, percentile)"],
         connectors=["brapi", "tiingo", "yahoo"], sources=["brapi", "tiingo", "yahoo"],
         limitations=_t("Modelos ajustados na amostra inteira: o mapa descreve, não prevê.", "Models fitted on the whole sample: the map describes, it does not forecast."),
         examples=["RMAP", "GET /api/rmap?tickers=PETR4,VALE3,USDBRL.FX"],
         keywords=["mapa de regimes", "volatilidade", "garch", "regime", "regime map", "vol state", "risco"]),
    _cap("cap.quant.rbt", "quant", "RBT", r"^/api/rbt/([A-Za-z0-9.\-^]+)$", "/api/rbt/{ticker}",
         problem=_t("Back-test de regra num ativo (médias, momentum, regime, alvo de vol) com divisão dentro × fora da amostra e walk-forward.",
                    "Rule back-test on one security (MAs, momentum, regime, vol target) with in-sample × out-of-sample split and walk-forward."),
         inputs=[TICKER, _in("split", False, "text", "Data ou % da divisão (padrão 70)", "Split date or % (default 70)"),
                 _in("wf", False, "bool", "Walk-forward", "Walk-forward"), YEARS],
         markets=["BR", "US", "CRYPTO", "GLOBAL"], frequency="D", units="% / ratio", return_basis="total_return",
         temporality="out_of_sample_test", outputs=["split.is", "split.oos", "walk_forward", "monte_carlo", "trades"],
         connectors=["brapi", "bcb"], sources=["brapi", "bcb"],
         limitations=_t("Só o segmento fora da amostra é teste; custos e CDI são premissas.", "Only the out-of-sample segment is a test; costs and CDI are assumptions."),
         examples=["RBT PETR4", "GET /api/rbt/PETR4?ma=50,200&split=70&wf=1"],
         keywords=["backtest", "regra", "media movel", "momentum", "fora da amostra", "walk forward", "estrategia",
                   "rule backtest", "out of sample", "strategy"]),
    _cap("cap.quant.btst", "quant", "BTST", r"^/api/btst$", "/api/btst",
         problem=_t("Back-test de carteira otimizada com rebalanceamento (pesos estimados só com dados passados).",
                    "Back-test of an optimised portfolio with rebalancing (weights estimated on past data only)."),
         inputs=[_in("tickers", False, "list", "Ativos explícitos (sem eles usa a carteira: pessoal)", "Explicit securities (without them uses the portfolio: personal)"),
                 _in("method", False, "enum", "Método", "Method"), _in("rebal", False, "enum", "Rebalanceamento", "Rebalancing")],
         markets=["BR", "US", "GLOBAL"], frequency="D", units="%", return_basis="total_return",
         temporality="out_of_sample_test", declared_privacy=PERSONAL,
         public_variant=_t("Com tickers explícitos roda só com dados públicos.", "With explicit tickers it runs on public data only."),
         outputs=["curve", "weights", "metrics", "bench"], connectors=["brapi", "bcb"], sources=["brapi", "bcb"],
         examples=["BTST PETR4 VALE3 ITUB4", "GET /api/btst?tickers=PETR4,VALE3,ITUB4&method=minvar"],
         keywords=["backtest de carteira", "otimizacao", "rebalanceamento", "portfolio backtest", "optimisation",
                   "rebalancing", "backtest"]),
    _cap("cap.quant.bench", "quant", "BENCH", r"^/api/bench$", "/api/bench",
         problem=_t("Bancada de fatores: IC de ranking, decaimento, quantis, giro, custos e sobreajuste (Sharpe deflacionado, PBO).",
                    "Factor-test bench: rank IC, decay, quantiles, turnover, costs and overfitting (deflated Sharpe, PBO)."),
         inputs=[_in("mode", False, "enum", "TODAY | PIT (universo ponto no tempo)", "TODAY | PIT (point-in-time universe)"),
                 _in("window", False, "enum", "5Y | 10Y | 15Y | MAX", "5Y | 10Y | 15Y | MAX")],
         markets=["BR"], frequency="M", units="IC / %", return_basis="total_return", temporality="out_of_sample_test",
         temporality_modes=[{"when": "mode=PIT", "temporality": "out_of_sample_test"},
                            {"when": "mode=TODAY", "temporality": "out_of_sample_test", "note": "survivorship bias"}],
         outputs=["signals (ic, decay, quantiles, turnover, net)", "overfit (psr, dsr, pbo)"], connectors=["brapi", "cvm"],
         sources=["brapi", "cvm"],
         limitations=_t("mode=TODAY usa a lista líquida de hoje (viés de sobrevivência); PIT inclui deslistadas.",
                        "mode=TODAY uses today's liquid list (survivorship bias); PIT includes delisted names."),
         examples=["BENCH", "GET /api/bench?mode=PIT&window=10Y"],
         keywords=["fatores", "fator", "ic", "momentum", "valor", "qualidade", "sobreajuste", "factor test", "overfitting",
                   "backtest"]),
    _cap("cap.quant.fact", "quant", "FACT", r"^/api/fact$", "/api/fact",
         problem=_t("Fatores da carteira e do mercado: exposição a momentum, valor, tamanho, baixa vol, qualidade.",
                    "Portfolio and market factors: exposure to momentum, value, size, low vol, quality."),
         inputs=[_in("mode", False, "enum", "TODAY | PIT", "TODAY | PIT")], markets=["BR"], frequency="M", units="% / beta",
         return_basis="total_return", temporality="in_sample_descriptive", declared_privacy=PERSONAL,
         outputs=["factors", "exposures", "returns"], connectors=["brapi", "cvm"], sources=["brapi", "cvm"],
         examples=["FACT", "GET /api/fact"],
         keywords=["fatores", "exposicao a fatores", "factor exposure", "factors", "carteira"]),
    _cap("cap.quant.vint", "quant", "VINT", r"^/api/vint$", "/api/vint",
         problem=_t("Histórico de revisões (vintages) de séries macro: o que se sabia e quando.",
                    "Revision history (vintages) of macro series: what was known, and when."),
         markets=["BR", "US", "GLOBAL"], frequency="event", units="as published", temporality="point_in_time",
         outputs=["series (id, vintages, first_seen)"], connectors=["fred", "bcb"], sources=["fred", "bcb"],
         examples=["VINT", "GET /api/vint"],
         keywords=["vintages", "revisoes", "ponto no tempo", "o que se sabia", "revisions", "point in time", "real time",
                   "inflacao", "pib"]),
    _cap("cap.quant.vint_asof", "quant", "VINT", r"^/api/vint/([A-Za-z0-9:%_.\-]+)/asof$", "/api/vint/{sid}/asof",
         problem=_t("Valor de uma série macro como publicado numa data passada (sem revisões posteriores).",
                    "A macro series as published on a past date (without later revisions)."),
         inputs=[_in("sid", True, "series", "FRED:GDPC1, SGS:433…", "FRED:GDPC1, SGS:433…"),
                 _in("date", True, "date", "Data da visão", "View date")],
         markets=["BR", "US", "GLOBAL"], frequency="event", units="as published", temporality="point_in_time",
         outputs=["points", "vintage_date"], connectors=["fred", "bcb"], sources=["fred", "bcb"],
         keys=[_key("fred", "Vintages ALFRED de séries FRED", "ALFRED vintages of FRED series", markets=["US"])],
         limitations=_t("Séries BR têm captura local: só a partir da primeira captura, datada pela hora da busca.",
                        "BR series are captured locally: only from the first capture, dated by fetch time."),
         examples=["VINT FRED:GDPC1", "GET /api/vint/FRED:GDPC1/asof?date=2020-06-30"],
         keywords=["as of", "vintage", "ponto no tempo", "valor publicado", "point in time", "first release"]),
    _cap("cap.quant.surp", "quant", "SURP", r"^/api/surprise/overview$", "/api/surprise/overview",
         problem=_t("Surpresas macro: realizado contra o consenso conhecido antes da divulgação.",
                    "Macro surprises: actual vs the consensus known before the release."),
         inputs=[_in("days", False, "int", "Dias", "Days")], markets=["BR", "US", "GLOBAL"], frequency="event",
         units="as released / z", temporality="point_in_time", outputs=["items (indicator, actual, consensus, surprise, z)"],
         connectors=["tradingview", "forexfactory", "bcb"], sources=["tradingview", "forexfactory", "bcb_olinda"],
         limitations=_t("Consenso capturado pelo próprio terminal antes da divulgação (cobertura começa na primeira captura).",
                        "Consensus captured by the terminal itself before the release (coverage starts at the first capture)."),
         examples=["SURP", "GET /api/surprise/overview?days=30"],
         keywords=["surpresa", "consenso", "divulgacao", "inflacao", "payroll", "surprise", "consensus", "macro surprise"]),
    _cap("cap.quant.reg", "quant", "REG", r"^/api/reg$", "/api/reg",
         problem=_t("Regressão de séries (ativos, SERIES, CALC) com diagnósticos: HAC, heterocedasticidade, autocorrelação, estabilidade.",
                    "Regression of series (securities, SERIES, CALC) with diagnostics: HAC, heteroskedasticity, autocorrelation, stability."),
         inputs=[_in("y", True, "series", "Dependente", "Dependent"), _in("x", True, "list", "Regressores", "Regressors"),
                 _in("freq", False, "enum", "D, W, M", "D, W, M")],
         markets=["BR", "US", "GLOBAL", "CRYPTO"], units="coefficient / p-value", temporality="in_sample_descriptive",
         outputs=["coefficients", "diagnostics", "rolling"], packs=["analysis"], connectors=["brapi", "bcb"], sources=["brapi", "bcb"],
         pack_rules=[_pack("analysis", "Regressão e diagnósticos (statsmodels)", "Regression and diagnostics (statsmodels)")],
         examples=["REG PETR4 ~ BRENT USDBRL", "GET /api/reg?y=PETR4&x=USDBRL.FX"],
         keywords=["regressao", "sensibilidade", "beta ao dolar", "beta a juros", "regression", "sensitivity", "ols",
                   "dolar", "juros", "exportadoras"]),
    _cap("cap.quant.sdiag", "quant", "SDIAG", r"^/api/mstats$", "/api/mstats",
         problem=_t("Diagnóstico estatístico de uma série: distribuição, normalidade, caudas, dependência e memória longa.",
                    "Statistical diagnosis of a series: distribution, normality, tails, dependence and long memory."),
         inputs=[_in("id", True, "series", "Ativo ou série", "Security or series"), YEARS],
         markets=["BR", "US", "GLOBAL", "CRYPTO"], units="statistic / p-value", temporality="in_sample_descriptive",
         outputs=["moments", "normality", "tails", "acf", "hurst"], packs=["analysis"], connectors=["brapi"], sources=["brapi"],
         pack_rules=[_pack("analysis", "Shapiro–Wilk e ajustes de distribuição (scipy)", "Shapiro–Wilk and distribution fits (scipy)",
                           essential=False)],
         examples=["SDIAG PETR4", "GET /api/mstats?id=PETR4&years=10"],
         keywords=["estatistica", "normalidade", "caudas", "distribuicao", "memoria longa", "statistics", "normality",
                   "fat tails", "distribution", "risco"]),
]

_BY_ID = {c["id"]: c for c in ENRICHED}

# The privacy class each route of this module needs in ai_exposure.ROUTES (for the lead integrator, and checked by the
# tests once wired): the catalogue and the public retriever never reveal key or account state; the check route does.
EXPOSURE = {r"^/api/capabilities$": PUBLIC, r"^/api/capabilities/retrieve$": PUBLIC, r"^/api/capabilities/check$": NEVER}


# ------------------------------------------------------------------ registries (lazy: app imports this module)

def _app_routes() -> list:
    from . import app
    return app.ROUTES_GET


def _contracts_by_pattern() -> dict:
    from . import contracts
    return {p: c for c in contracts.CONTRACTS for p in c.routes}


def _connectors() -> dict:
    from . import connectors
    return {c["id"]: c for c in connectors.CONNECTORS}


def _pack_ids() -> set:
    from . import packs
    try:
        return set(packs.manifest()["packs"])
    except Exception:
        return set()


def _materialise(spec: dict, contracts_by: dict) -> dict:
    """A public catalogue record: privacy and contract read from the registries now; internal hints dropped."""
    pattern = spec["route_pattern"]
    c = contracts_by.get(pattern)
    out = {k: v for k, v in spec.items() if k not in ("declared_privacy", "declared_contract", "fields_function")}
    out.update(contract_tag=c.tag if c else None, contract_version=c.version if c else None, coverage_status="enriched",
               privacy_class=ai_exposure.route_class(pattern), public_when=pattern in ai_exposure.PUBLIC_WHEN,
               side_effect_queries=pattern in ai_exposure.SIDE_EFFECT_WHEN)
    return out


def _split_summary(s: str | None) -> dict:
    s = (s or "").strip()
    if " / " in s:
        pt, en = s.split(" / ", 1)
        return _t(pt.strip(), en.strip())
    return _t(s, s)


def _slug(template: str) -> str:
    parts = [re.sub(r"[^a-z0-9]+", "_", p.strip("{}").lower()).strip("_") for p in template.split("/") if p and p != "api"]
    return "cap.auto." + (".".join(p for p in parts if p) or "root")


_auto_lock = threading.Lock()
_auto_cache: dict = {}


def _auto_discovered(contracts_by: dict) -> list[dict]:
    """One record per GET route no enriched capability claims, built from apidoc (cached per route list)."""
    from . import apidoc
    routes = _app_routes()
    key = tuple(p for p, _ in routes)
    with _auto_lock:
        if _auto_cache.get("key") == key:
            return _auto_cache["items"]
    claimed = {c["route_pattern"] for c in ENRICHED}
    items, seen = [], set()
    for pattern, fn in routes:
        if pattern in claimed or pattern in seen:
            continue
        seen.add(pattern)
        try:
            d = apidoc.describe("GET", pattern, fn)
        except Exception:
            d = {"path": pattern, "path_params": [], "query": [], "summary": None, "module": ""}
        cid, n = _slug(d["path"]), 2
        while any(it["id"] == cid for it in items):
            cid = f"{_slug(d['path'])}.{n}"
            n += 1
        c = contracts_by.get(pattern)
        inputs = ([{"name": p, "required": True, "type": "path", "description": _t("parâmetro do caminho", "path parameter")}
                   for p in d.get("path_params") or []]
                  + [{"name": q, "required": False, "type": "query", "description": _split_summary((d.get("params_doc") or {}).get(q))}
                     for q in d.get("query") or []])
        words = [w for w in re.split(r"[^a-z0-9]+", (d["path"] + " " + (d.get("module") or "")).lower()) if w and w != "api"]
        items.append({"id": cid, "flow": None, "command": None, "aliases": [], "route_pattern": pattern,
                      "route_template": d["path"], "problem": _split_summary(d.get("summary")), "inputs": inputs,
                      "markets": [], "frequency": None, "units": None, "return_basis": None, "temporality": None,
                      "temporality_modes": [], "outputs": [], "dependencies": {"connectors": [], "packs": [], "sources": []},
                      "limitations": _t("Metadados semânticos não declarados (descoberto automaticamente).",
                                        "Semantic metadata not declared (auto-discovered)."),
                      "examples": [f"GET {d.get('example_path') or d['path']}"], "keywords": list(dict.fromkeys(words)),
                      "requires": {"keys": [], "plans": [], "history": [], "packs": [], "intraday": None, "primary": []},
                      "delay_note": None, "alternatives": [], "public_variant": None,
                      "contract_tag": c.tag if c else None, "contract_version": c.version if c else None,
                      "coverage_status": "auto_discovered", "privacy_class": ai_exposure.route_class(pattern),
                      "public_when": pattern in ai_exposure.PUBLIC_WHEN,
                      "side_effect_queries": pattern in ai_exposure.SIDE_EFFECT_WHEN, "module": d.get("module")})
    with _auto_lock:
        _auto_cache.update(key=key, items=items)
    return items


BRAPI_DISCOVERY = (
    ("TKRS", "/api/brapi/tickers", "Cadastro, renomes, cobertura e busca por setor", "Ticker registry, renames, coverage and sector search",
     "search sortBy sector subsector type subType"),
    ("BFLD", "/api/brapi/dictionary", "Dicionário de campos, definições e unidades", "Field dictionary, definitions and units", ""),
    ("SEGM", "/api/revenue-sources", "Receitas por segmento e atividade", "Revenue breakdown by segment and activity", "tickers scope"),
    ("OWNN", "/api/company/ownership-network", "Rede societária, acionistas e controle", "Ownership network, shareholders and control", "ticker"),
    ("FDMT", "/api/company/fundamentals", "Fundamentos, múltiplos e estatísticas", "Fundamentals, multiples and statistics", "tickers scope"),
    ("LOOK", "/api/fundsv2/lookthrough", "Exposição indireta da carteira por fundos", "Portfolio look-through and indirect fund exposure", ""),
    ("FCOMP", "/api/fundsv2/holdings", "Composição de fundos e ETFs", "Fund and ETF holdings composition", "symbols cnpjs month scope"),
    ("CROWD", "/api/fundsv2/crowding", "Concentração, compras e posições dos fundos", "Fund crowding, purchases and holdings", "month region scope"),
    ("ICOMP", "/api/fundsv2/indexes/composition", "Composição, pesos e constituintes de índices", "Index composition, weights and constituents", "symbols scope"),
    ("FSCR", "/api/fundsv2/screener", "Busca e filtros de fundos", "Investment fund screener and filters", "search"),
    ("FUTOPT", "/api/fut-options/expirations", "Opções sobre futuros, vencimentos, strikes e posições", "Futures options, expirations, strikes and positions", ""),
    ("BRMFX", "/api/brapi/macro", "Macroeconomia, câmbio e cripto", "Macroeconomics, foreign exchange and crypto", "q"),
    ("BRMFX", "/api/brapi/currency", "Cotações de câmbio e moedas", "Foreign exchange and currency quotes", ""),
    ("BRMFX", "/api/brapi/crypto", "Cotações de criptomoedas", "Cryptocurrency quotes", ""),
    ("NEWS", "/api/news", "Notícias por importância, sentimento e evento", "News filtered by importance, sentiment and event", "tickers scope minImportance sentiment eventTypes from to cursor"),
    ("ERN", "/api/ern", "Resultados por situação, data estimada ou confirmada", "Earnings calendar by status and estimated or confirmed date", "symbols scope status dateStatus types updatedSince from to"),
    ("INS", "/api/insiders/{ticker}", "Negociações de insiders por período, cargo e operação", "Insider transactions by date, role and operation", "scope"),
    ("EQS", "/api/stocks/screener", "Filtro de ações por setor, crescimento e valuation", "Equity screener by sector, growth and valuation", "scope sector subsector trailingPEMin trailingPEMax revenueGrowthMin"),
    ("TD", "/api/tesouro/list", "Títulos do Tesouro por tipo, vencimento e indexador", "Treasury bonds by type, maturity and indexer", ""),
    ("DEB", "/api/debentures/list", "Debêntures por emissor, indexador e situação", "Debentures by issuer, indexer and status", "search cnpjs index status"),
    ("FIIS", "/api/v2/fii/list", "Fundos imobiliários por segmento e categoria", "Real estate funds by segment and category", "scope"),
)


def _apply_brapi_discovery(items):
    # Copy records here because auto-discovered records are shared across requests.
    by_route = {}
    for item in items:
        by_route.setdefault(item["route_template"], []).append(item)
    for command, route, pt, en, params in BRAPI_DISCOVERY:
        for item in by_route.get(route, []):
            item["command"] = command
            item["keywords"] = list(dict.fromkeys([*item["keywords"], command, pt, en, *params.split()]))
            if item["coverage_status"] == "auto_discovered":
                item["problem"] = _t(pt, en)
            existing = {value["name"] for value in item["inputs"]}
            item["inputs"] = [*item["inputs"], *(
                _in(name, False, "query", name, name) for name in params.split() if name not in existing)]
    return items


def catalogue(*, include_auto: bool = True) -> list[dict]:
    """Every capability: the enriched ones first (FLOWS order), then one auto-discovered record per remaining GET route."""
    contracts_by = _contracts_by_pattern()
    out = [_materialise(c, contracts_by) for c in ENRICHED]
    return _apply_brapi_discovery(out + ([dict(c) for c in _auto_discovered(contracts_by)] if include_auto else []))


def get(cap_id: str) -> dict | None:
    return next((c for c in catalogue() if c["id"] == cap_id), None)


def check_catalogue_freshness() -> list[str]:
    """Drift between ENRICHED and the registries; [] when the catalogue is current."""
    problems: list[str] = []
    patterns = {p for p, _ in _app_routes()}
    contracts_by = _contracts_by_pattern()
    conns, pack_ids, inventory = _connectors(), _pack_ids(), sources_inventory.INVENTORY
    seen = set()
    for c in ENRICHED:
        cid, p = c["id"], c["route_pattern"]
        if cid in seen:
            problems.append(f"{cid}: id duplicado / duplicate id")
        seen.add(cid)
        if c["flow"] not in FLOWS:
            problems.append(f"{cid}: flow {c['flow']!r} fora de {FLOWS}")
        if p not in patterns:
            problems.append(f"{cid}: rota {p} não está em app.ROUTES_GET / route not in app.ROUTES_GET")
        live = ai_exposure.route_class(p)
        if live != c["declared_privacy"]:
            problems.append(f"{cid}: privacidade declarada {c['declared_privacy']} ≠ ai_exposure {live} / privacy drift")
        k = contracts_by.get(p)
        if (k.tag if k else None) != c["declared_contract"]:
            problems.append(f"{cid}: contrato declarado {c['declared_contract']} ≠ contracts {k.tag if k else None} / contract drift")
        if c["temporality"] not in TEMPORALITY:
            problems.append(f"{cid}: temporality {c['temporality']!r} desconhecida / unknown")
        if c["return_basis"] not in RETURN_BASIS:
            problems.append(f"{cid}: return_basis {c['return_basis']!r} desconhecida / unknown")
        for m in c["markets"]:
            if m not in MARKETS:
                problems.append(f"{cid}: mercado {m!r} desconhecido / unknown market")
        req = c["requires"]
        for cn in set(c["dependencies"]["connectors"]) | {r["connector"] for r in req["keys"] + req["plans"]} | \
                {h["connector"] for h in req["history"] if h["connector"]} | set(req["primary"]):
            if cn not in conns:
                problems.append(f"{cid}: conector {cn!r} não existe em connectors.CONNECTORS")
        for r in req["keys"]:
            if r["connector"] in conns and not conns[r["connector"]].get("secret"):
                problems.append(f"{cid}: conector {r['connector']!r} não usa chave / takes no key")
        for s in c["dependencies"]["sources"]:
            if s not in inventory:
                problems.append(f"{cid}: fonte {s!r} não está em sources_inventory.INVENTORY")
        for pk in set(c["dependencies"]["packs"]) | {r["pack"] for r in req["packs"]}:
            if pack_ids and pk not in pack_ids:
                problems.append(f"{cid}: pack {pk!r} não está em packs.json")
        for a in c["alternatives"]:
            if a["to"] not in _BY_ID:
                problems.append(f"{cid}: alternativa {a['to']!r} não é capacidade enriquecida")
            if not (a.get("difference") or {}).get("pt") or not (a.get("difference") or {}).get("en"):
                problems.append(f"{cid}: alternativa {a['to']!r} sem difference pt/en")
        for k2 in ("problem", "limitations"):
            if not c[k2].get("pt") or not c[k2].get("en"):
                problems.append(f"{cid}: {k2} sem pt/en")
        if not c["keywords"]:
            problems.append(f"{cid}: sem keywords")
    return problems


# ------------------------------------------------------------------ PBB-03 availability

def effective_allow_portfolio(allow_portfolio: bool | None = None) -> bool:
    """The user's ASK → Ajustes setting; an explicit argument can only narrow it (False), never widen it."""
    from . import ai
    try:
        setting = bool(ai.settings().get("allow_portfolio"))
    except Exception:
        setting = False  # fail closed
    return setting if allow_portfolio is None else (bool(allow_portfolio) and setting)


def _has_key(connector: str, conns: dict) -> bool:
    """Whether the connector's key is present (origin only: the value is never read into the result)."""
    from . import secrets
    name = (conns.get(connector) or {}).get("secret")
    if not name:
        return True
    try:
        return secrets.lookup(name)[1] is not None
    except Exception:
        return False


def _source_state(connector: str, conns: dict) -> str | None:
    """'disabled' | 'circuit_open' | 'failing' | None for a connector, from connectors.disabled() and net.STATS."""
    from . import connectors, net
    try:
        if connector in connectors.disabled():
            return "disabled"
    except Exception:
        pass
    src = (conns.get(connector) or {}).get("source")
    st = net.STATS.get(src) or {} if src else {}
    if st.get("circuit") == "open":
        return "circuit_open"
    if (st.get("failures_in_row") or 0) >= net.BREAKER_THRESHOLD:
        return "failing"
    return None


def _market_ok(rule_markets, market) -> bool:
    return not rule_markets or market is None or market in rule_markets


def _issue(reason: str, severity: str, pt: str, en: str, **kw) -> dict:
    return {"reason": reason, "severity": severity, "detail": _t(pt, en), **kw}


def _assess(cap: dict, *, allow: bool, market, horizon_days, need_intraday: bool, check_local: bool, conns: dict) -> list[dict]:
    issues: list[dict] = []
    req = cap["requires"]
    cls = cap["privacy_class"]
    # permission (ai_exposure is the only authority)
    if cls is None:
        issues.append(_issue("missing_permission", "block", "Rota sem classificação de privacidade: bloqueada para a IA.",
                             "Route without a privacy class: refused for the AI."))
    elif cls == NEVER:
        issues.append(_issue("missing_permission", "block", "Rota nunca disponível para a IA (segredos, conta, diagnóstico).",
                             "Route never available to the AI (secrets, account, diagnostics)."))
    elif cls == PERSONAL and not allow:
        if cap["public_when"]:
            pv = cap.get("public_variant") or _t("Há uma variante só com dados públicos.", "A public-data-only variant exists.")
            issues.append(_issue("missing_permission", "partial",
                                 "A parte pessoal exige ativar 'allow_portfolio' em ASK → Ajustes. " + pv["pt"],
                                 "The personal part needs 'allow_portfolio' in ASK → Settings. " + pv["en"]))
        else:
            issues.append(_issue("missing_permission", "block",
                                 "Dados pessoais (carteira, teses, alertas…): ative 'allow_portfolio' em ASK → Ajustes.",
                                 "Personal data (portfolio, theses, alerts…): turn on 'allow_portfolio' in ASK → Settings."))
    # market / intraday
    if market and cap["markets"] and market not in cap["markets"] and "GLOBAL" not in cap["markets"]:
        issues.append(_issue("unsupported", "block", f"Mercado {market} não coberto (cobre {', '.join(cap['markets'])}).",
                             f"Market {market} not covered (covers {', '.join(cap['markets'])})."))
    if need_intraday and req.get("intraday") is False:
        issues.append(_issue("unsupported", "block", "Não há dado intradiário nesta função (frequência "
                             f"{cap['frequency']}).", f"No intraday data in this function (frequency {cap['frequency']})."))
    # delayed data (static: sources_inventory + the capability's own note)
    delayed = []
    for s in cap["dependencies"]["sources"]:
        kind = ((sources_inventory.INVENTORY.get(s) or {}).get("delay") or {}).get("kind")
        if kind in ("delayed", "eod", "scheduled", "irregular"):
            delayed.append(f"{s}:{kind}")
    if delayed or cap.get("delay_note"):
        note = cap.get("delay_note") or _t("", "")
        issues.append(_issue("delayed_data", "partial" if need_intraday else "note",
                             ("Dados atrasados/fim do dia: " + ", ".join(delayed) + ". " + note["pt"]).strip(),
                             ("Delayed / end-of-day data: " + ", ".join(delayed) + ". " + note["en"]).strip(),
                             sources=delayed))
    if check_local:
        keyed = {}
        for r in req["keys"]:
            if not _market_ok(r["markets"], market):
                continue
            has = keyed.setdefault(r["connector"], _has_key(r["connector"], conns))
            if not has:
                blocking = r["essential"] and (market is not None or not r["markets"])
                issues.append(_issue("missing_key", "block" if blocking else "partial",
                                     f"Sem chave do conector {r['connector']}: falta — {r['unlocks']['pt']}.",
                                     f"No key for connector {r['connector']}: missing — {r['unlocks']['en']}.",
                                     connector=r["connector"], unlocks=r["unlocks"]))
        for r in req["plans"]:
            if not _market_ok(r["markets"], market) or (r["intraday_only"] and not need_intraday):
                continue
            has = keyed.setdefault(r["connector"], _has_key(r["connector"], conns))
            blocking = r["essential"] and (market is not None or not r["markets"])
            if not has:
                if not any(i["reason"] == "missing_key" and i.get("connector") == r["connector"] for i in issues):
                    issues.append(_issue("missing_key", "block" if blocking else "partial",
                                         f"Sem chave do conector {r['connector']} (plano pago): falta — {r['feature']['pt']}.",
                                         f"No key for connector {r['connector']} (paid plan): missing — {r['feature']['en']}.",
                                         connector=r["connector"], unlocks=r["feature"]))
            else:
                issues.append(_issue("provider_plan", "partial",
                                     f"Exige plano pago de {r['connector']} — {r['feature']['pt']}; o plano não é verificável "
                                     "localmente (sem plano a parte volta vazia, nunca zero).",
                                     f"Needs a paid {r['connector']} plan — {r['feature']['en']}; the plan cannot be checked "
                                     "locally (without it the part comes back empty, never zero).",
                                     connector=r["connector"], unlocks=r["feature"]))
        for h in req["history"]:
            if not horizon_days or horizon_days <= h["days"] or not _market_ok(h["markets"], market):
                continue
            if h["connector"] and keyed.setdefault(h["connector"], _has_key(h["connector"], conns)):
                continue
            issues.append(_issue("short_history", "partial",
                                 f"Horizonte pedido {horizon_days} dias > ~{h['days']} disponíveis: {h['detail']['pt']}.",
                                 f"Requested horizon {horizon_days} days > ~{h['days']} available: {h['detail']['en']}.",
                                 available_days=h["days"], connector=h["connector"]))
        if req["packs"]:
            from . import packs
            for r in req["packs"]:
                try:
                    ok = packs.available(r["pack"])
                except Exception:
                    ok = False
                if not ok:
                    issues.append(_issue("missing_pack", "block" if r["essential"] else "partial",
                                         f"Pacote '{r['pack']}' não instalado (SOURCES → Packs): {r['unlocks']['pt']}.",
                                         f"Pack '{r['pack']}' not installed (SOURCES → Packs): {r['unlocks']['en']}.",
                                         pack=r["pack"], unlocks=r["unlocks"]))
        primary = req.get("primary") or {}
        for cn in cap["dependencies"]["connectors"]:
            state = _source_state(cn, conns)
            if state:
                blocking = cn in primary and (not primary[cn] or (market is not None and market in primary[cn]))
                issues.append(_issue("source_down", "block" if blocking else "partial",
                                     f"Fonte {cn} indisponível ({state}); tente mais tarde.",
                                     f"Source {cn} unavailable ({state}); try again later.", connector=cn, state=state))
    return issues


def _status(issues: list[dict]) -> tuple[str, str]:
    """(bucket, primary reason) from the issues."""
    for sev, bucket in (("block", "blocked"), ("partial", "partial")):
        hits = [i["reason"] for i in issues if i["severity"] == sev]
        if hits:
            return bucket, min(hits, key=_SEVERITY_ORDER.index)
    return "can_run", "available"


def _brief(cap: dict) -> dict:
    return {"id": cap["id"], "command": cap["command"], "route_template": cap["route_template"],
            "coverage_status": cap["coverage_status"], "privacy_class": cap["privacy_class"],
            "temporality": cap["temporality"]}


def resolve_availability(cap_ids: list[str] | None = None, *, allow_portfolio: bool | None = None,
                         market: str | None = None, horizon_days: int | None = None, need_intraday: bool = False,
                         check_local: bool = True) -> dict:
    """Request-time availability of capabilities (default: every enriched one).

    allow_portfolio: None = the user's setting (ai.settings()); an explicit value only narrows it. check_local=False skips
    everything that reads this computer's state (keys, plans, packs, source health) — for public callers."""
    allow = effective_allow_portfolio(allow_portfolio)
    market = (market or "").strip().upper() or None
    try:
        horizon_days = int(horizon_days) if horizon_days not in (None, "") else None
    except (TypeError, ValueError):
        raise ValueError("horizon_days: inteiro / integer") from None
    cat = [c for c in catalogue() if c.get("privacy_class") not in (ai_exposure.NEVER, None)]
    by_id = {c["id"]: c for c in cat}
    ids = list(dict.fromkeys(cap_ids)) if cap_ids else [c["id"] for c in cat if c["coverage_status"] == "enriched"]
    conns = _connectors()
    out = {"can_run": [], "partial": [], "blocked": [], "alternatives": []}
    assessed: dict[tuple, tuple] = {}

    def assess(cid, intraday):
        if (cid, intraday) not in assessed:
            issues = _assess(by_id[cid], allow=allow, market=market, horizon_days=horizon_days,
                             need_intraday=intraday, check_local=check_local, conns=conns)
            assessed[cid, intraday] = (_status(issues), issues)
        return assessed[cid, intraday]

    for cid in ids:
        cap = by_id.get(cid)
        if cap is None:
            out["blocked"].append({"id": cid, "command": None, "route_template": None, "coverage_status": None,
                                   "privacy_class": None, "temporality": None, "status": "unsupported",
                                   "issues": [_issue("unsupported", "block", "Capacidade desconhecida.", "Unknown capability.")]})
            continue
        (bucket, status), issues = assess(cid, need_intraday)
        item = {**_brief(cap), "status": status, "issues": issues}
        if bucket == "partial":
            item["missing_parts_rule"] = MISSING_IS_NOT_ZERO
        out[bucket].append(item)
        if bucket == "can_run":
            continue
        reasons = {i["reason"] for i in issues if i["severity"] != "note"}
        for alt in cap.get("alternatives") or []:
            if not reasons & set(alt["when"]) or alt["to"] not in by_id or alt["to"] == cid:
                continue
            # An alternative is judged without the intraday requirement: dropping it is what its `difference` discloses.
            (abucket, astatus), _ = assess(alt["to"], False)
            if abucket == "blocked":
                continue
            out["alternatives"].append({"for": cid, "to": alt["to"], "command": by_id[alt["to"]]["command"],
                                        "route_template": by_id[alt["to"]]["route_template"], "status": astatus,
                                        "because": sorted(reasons & set(alt["when"])), "difference": alt["difference"]})
    return {**out, "allow_portfolio": allow, "market": market, "horizon_days": horizon_days,
            "need_intraday": need_intraday, "local_checks": "done" if check_local else "skipped",
            "rules": {"missing_is_not_zero": MISSING_IS_NOT_ZERO}}


# ------------------------------------------------------------------ PBB-04 retrieval

def _fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).casefold()


def _norm(tok: str) -> str:
    return tok[:-1] if len(tok) > 4 and tok.endswith("s") and not tok.endswith("ss") else tok


def _tokens(text: str) -> list[str]:
    return [_norm(t) for t in re.findall(r"[a-z0-9][a-z0-9/&\-]*", _fold(text)) if t]


_STOP = {_norm(w) for w in (
    "a o as os e de da do das dos em no na nos nas um uma uns umas para por com sem que ao aos se como mais menos "
    "monte montar mostre mostrar quero ver veja me minha meu minhas meus sobre entre ate desde qual quais isso esse "
    "essa este esta pelo pela pelos pelas sua seu suas seus the of and to for in on with my me i show build give "
    "what which is are an at by from about this that these those please").split()}
_POSSESSIVE = {"meu", "minha", "meus", "minhas", "my", "mine", "our", "nossa", "nosso"}

_SYN_RAW = {
    "dolar": "fx ptax usd cambio usdbrl cross moeda dollar currency",
    "dollar": "dolar fx ptax usd cambio currency",
    "cambio": "fx ptax usd dolar moeda currency cross",
    "fx": "cambio dolar ptax cross currency",
    "juros": "curva curve wirp swap macro di1 selic yield copom focus rates taxa",
    "juro": "curva curve wirp swap macro di1 selic yield copom focus rates",
    "rates": "juros curve wirp yield selic copom fomc",
    "taxa": "juros curve selic",
    "exportadoras": "screen comp comps fin fx commodities dolar setor peers exportadora",
    "exportadora": "screen comp comps fin fx commodities dolar setor peers",
    "exporters": "exportadora screen comp fin fx commodities",
    "resultados": "ern em ee fin clio earnings balanco lucro resultado",
    "resultado": "ern em ee fin clio earnings balanco lucro",
    "earnings": "resultado ern em ee fin eps balanco",
    "risco": "risk vol garch beta var drawdown estresse volatilidade",
    "riscos": "risk vol garch beta var drawdown estresse volatilidade risco",
    "risk": "risco var vol garch beta drawdown stress",
    "tese": "thesis argos decisoes deci invalidacao tese",
    "teses": "thesis argos decisoes deci invalidacao tese",
    "thesis": "tese argos deci invalidation",
    "valuation": "dcf wacc ffld comps multiplos valor intrinseco",
    "dividendos": "tra retorno total proventos dividend yield",
    "dividends": "tra total return proventos dividendos",
    "noticias": "news nsig manchetes",
    "news": "noticias nsig headlines",
    "carteira": "ledger port perf risk expo attr portfolio posicoes",
    "portfolio": "carteira ledger perf risk expo attr positions",
    "regime": "regm rmap hmm",
    "backtest": "rbt btst bench fora da amostra",
    "inflacao": "ipca focus surp vint macro inflation",
    "inflation": "inflacao ipca cpi focus surp macro",
    "acompanhamento": "monitor w alrt home watchlist alertas",
    "monitor": "w acompanhamento watchlist alrt",
    "watchlist": "w monitor acompanhamento",
    "empresas": "empresa company desc fin comp",
    "empresa": "company desc fin comp",
    "commodities": "gmm mkt petroleo commodities",
    "valor": "dcf valuation valor intrinseco",
}
_SYN = {_norm(k): [_norm(w) for w in v.split()] for k, v in _SYN_RAW.items()}

_W = {"command": 4.0, "keywords": 3.0, "problem": 1.5, "outputs": 1.0, "fields": 0.75, "examples": 0.5}

_index_lock = threading.Lock()
_index_cache: dict = {}


def _field_texts() -> dict[str, str]:
    """FLDS entries by the commands that show them (fields.catalogue(); '' on failure)."""
    from . import fields
    try:
        items = fields.catalogue()
    except Exception:
        return {}
    out: dict[str, list[str]] = {}
    for it in items:
        for fn in re.split(r"[\s·,]+", str(it.get("function") or "")):
            if fn:
                out.setdefault(fn.upper(), []).append(" ".join(str(it.get(k) or "") for k in
                                                               ("name", "name_en", "definition", "definition_en")))
    return {k: " ".join(v) for k, v in out.items()}


def _build_index(cat: list[dict]) -> dict:
    key = tuple(c["id"] for c in cat)
    with _index_lock:
        if _index_cache.get("key") == key:
            return _index_cache["index"]
    ftext = _field_texts()
    index = {}
    for c in cat:
        idx: dict[str, float] = {}

        def put(text, w):
            for tok in _tokens(text):
                if tok not in _STOP and idx.get(tok, 0) < w:
                    idx[tok] = w

        put(" ".join([c["command"] or ""] + c.get("aliases", [])), _W["command"])
        put(" ".join(c["keywords"]), _W["keywords"])
        put(c["problem"]["pt"] + " " + c["problem"]["en"], _W["problem"])
        put(" ".join(c["outputs"]), _W["outputs"])
        if c["coverage_status"] == "enriched":
            spec = _BY_ID.get(c["id"]) or {}
            put(ftext.get((spec.get("fields_function") or "").upper(), ""), _W["fields"])
        put(" ".join(c["examples"]), _W["examples"])
        phrases = [p for p in (_fold(k) for k in c["keywords"]) if " " in p]
        index[c["id"]] = (idx, phrases)
    with _index_lock:
        _index_cache.update(key=key, index=index)
    return index


def _concepts(query: str) -> tuple[list[str], bool]:
    toks = _tokens(query)
    personal_hint = any(t in _POSSESSIVE for t in toks)
    return list(dict.fromkeys(t for t in toks if t not in _STOP)), personal_hint


def _score(cid: str, cap: dict, index: dict, concepts: list[str], folded_q: str, personal_hint: bool) -> tuple[float, dict]:
    idx, phrases = index[cid]
    per: dict[str, float] = {}
    for c in concepts:
        best = idx.get(c, 0.0)
        for e in _SYN.get(c, ()):  # a synonym counts only where it names the function (command, keyword, problem)
            w = idx.get(e, 0.0)
            if w >= _W["problem"]:
                best = max(best, 0.6 * w)
        if not best and len(c) > 5:
            stem = c[:-2]
            best = 0.8 * max((w for t, w in idx.items() if t.startswith(stem) and w >= _W["problem"]), default=0.0)
        if best:
            per[c] = best
    score = sum(per.values()) + sum(4.0 for p in phrases if p in folded_q)
    if cap["coverage_status"] != "enriched":
        score *= 0.5
    if score and personal_hint and cap["privacy_class"] == PERSONAL:
        score += 1.0
    return round(score, 3), per


THRESHOLD = 1.5


def retrieve(query: str, *, allow_portfolio: bool | None = None, limit: int = 8, expand: bool = False,
             check_local: bool = True, market: str | None = None) -> dict:
    """Intent-based tool retrieval: a small focused set of runnable capabilities for a free-text question (PT or EN),
    plus the relevant ones that cannot run now and why. Deterministic, no embeddings."""
    limit = max(1, min(int(limit or 8), 40))
    cap_limit = limit * 3 if expand else limit
    cat = [c for c in catalogue() if c.get("privacy_class") not in (ai_exposure.NEVER, None)]
    by_id = {c["id"]: c for c in cat}
    index = _build_index(cat)
    concepts, personal_hint = _concepts(query or "")
    folded_q = " ".join(_fold(query or "").split())
    scored = []
    for c in cat:
        s, per = _score(c["id"], c, index, concepts, folded_q, personal_hint)
        if s >= THRESHOLD:
            scored.append((s, c["id"], per))
    scored.sort(key=lambda x: (-x[0], x[1]))
    matched_ids = [cid for _, cid, _ in scored]
    avail = resolve_availability(matched_ids, allow_portfolio=allow_portfolio, market=market,
                                 check_local=check_local) if matched_ids else \
        {"can_run": [], "partial": [], "blocked": [], "alternatives": [], "allow_portfolio": effective_allow_portfolio(allow_portfolio)}
    state = {it["id"]: (b, it) for b in ("can_run", "partial", "blocked") for it in avail[b]}
    meta = {cid: (s, per) for s, cid, per in scored}
    runnable = [cid for cid in matched_ids if state[cid][0] != "blocked"]
    # Greedy coverage: for each concept (query order) the runnable capability that answers THAT concept best, then the
    # rest by total score — so a question about dollar, rates and results gets one tool for each, not three rate tools.
    chosen: list[str] = []
    for c in concepts:
        cands = [cid for cid in runnable if c in meta[cid][1] and cid not in chosen]
        best = min(cands, key=lambda cid: (-meta[cid][1][c], -meta[cid][0], cid), default=None)
        if best and len(chosen) < cap_limit:
            chosen.append(best)
    for cid in runnable:
        if len(chosen) >= cap_limit:
            break
        if cid not in chosen:
            chosen.append(cid)
    chosen.sort(key=lambda cid: (-meta[cid][0], cid))

    def view(cid):
        cap, (bucket, it) = by_id[cid], state[cid]
        return {**_brief(cap), "score": meta[cid][0], "matched": sorted(meta[cid][1]), "status": it["status"],
                "bucket": bucket, "problem": cap["problem"], "example": (cap["examples"] or [None])[-1],
                "issues": [i for i in it["issues"] if i["severity"] != "note"],
                "notes": [i for i in it["issues"] if i["severity"] == "note"]}

    blocked = [cid for cid in matched_ids if state[cid][0] == "blocked"][:max(3, limit)]
    alts = [a for a in avail.get("alternatives", []) if a["for"] in set(blocked) | set(chosen)]
    return {"query": query, "concepts": concepts, "allow_portfolio": avail["allow_portfolio"],
            "selected": [view(cid) for cid in chosen],
            "unavailable": [{**view(cid), "alternatives": [a for a in alts if a["for"] == cid]} for cid in blocked],
            "can_expand": (not expand) and len(runnable) > len(chosen), "total_matches": len(matched_ids),
            "local_checks": "done" if check_local else "skipped", "rules": {"missing_is_not_zero": MISSING_IS_NOT_ZERO}}


# ------------------------------------------------------------------ HTTP

def _truthy(v) -> bool:
    return str(v or "").strip().lower() in ("1", "true", "yes", "sim", "on")


def h_capabilities(q):
    """CAPS: catálogo semântico das funções do terminal — problema, entradas, mercados, frequência, unidades, base de
    retorno, temporalidade, dependências, privacidade (lida de ai_exposure), limitações e exemplos; rotas sem metadados
    aparecem como auto_discovered / CAPS: semantic catalogue of the terminal's functions — problem, inputs, markets,
    frequency, units, return basis, temporality, dependencies, privacy (read from ai_exposure), limitations, examples;
    routes without metadata show as auto_discovered.

    q: flow= company | start_of_day | portfolio | quant; q= texto livre (filtra por relevância) / free text; coverage=
    enriched | auto_discovered"""
    allc = [c for c in catalogue() if c.get("privacy_class") not in (ai_exposure.NEVER, None)]
    items = list(allc)
    flow, cov, text = (q.get("flow") or "").strip(), (q.get("coverage") or "").strip(), (q.get("q") or "").strip()
    if flow:
        items = [c for c in items if c["flow"] == flow]
    if cov:
        if cov not in COVERAGE:
            raise ValueError(f"coverage ∈ {list(COVERAGE)}")
        items = [c for c in items if c["coverage_status"] == cov]
    if text:
        index = _build_index(allc)
        concepts, hint = _concepts(text)
        folded = " ".join(_fold(text).split())
        ranked = [(_score(c["id"], c, index, concepts, folded, hint)[0], c) for c in items]
        items = [c for s, c in sorted(ranked, key=lambda x: (-x[0], x[1]["id"])) if s >= THRESHOLD]
    problems = check_catalogue_freshness()
    return {"version": 1, "count": len(items), "items": items,
            "coverage": {"enriched": sum(c["coverage_status"] == "enriched" for c in allc),
                         "auto_discovered": sum(c["coverage_status"] == "auto_discovered" for c in allc), "total": len(allc)},
            "freshness": {"ok": not problems, "problems": problems},
            "vocabulary": {"flows": list(FLOWS), "temporality": list(TEMPORALITY), "return_basis": list(RETURN_BASIS),
                           "states": list(STATES), "markets": list(MARKETS)}}


def h_retrieve(q):
    """CAPS: funções relevantes para uma pergunta em linguagem natural (PT/EN), sem embeddings; público: não consulta
    chaves nem estado local e nunca usa dados pessoais / CAPS: functions relevant to a natural-language question (PT/EN),
    no embeddings; public: never checks keys or local state and never uses personal data.

    q: q= pergunta / question; limit= máximo (padrão 8) / max (default 8); expand= 1 amplia a lista / 1 widens the list"""
    try:
        limit = int(q.get("limit") or 8)
    except ValueError:
        raise ValueError("limit: inteiro / integer") from None
    return retrieve(q.get("q") or "", allow_portfolio=False, limit=limit, expand=_truthy(q.get("expand")),
                    check_local=False)


def h_check(q):
    """CAPS: disponibilidade agora (chaves presentes, planos, packs, saúde das fontes, permissão do ASK) — só para a UI,
    nunca para a IA / CAPS: availability now (keys present, plans, packs, source health, ASK permission) — UI only,
    never for the AI.

    q: ids= ids separados por vírgula (padrão: todos os enriquecidos) / comma-separated ids (default: every enriched
    one); market= BR | US | GLOBAL | CRYPTO; horizon_days= horizonte em dias / horizon in days; intraday= 1 exige intradiário / 1 needs intraday"""
    ids = [s.strip() for s in (q.get("ids") or "").split(",") if s.strip()] or None
    return resolve_availability(ids, allow_portfolio=None, market=q.get("market"), horizon_days=q.get("horizon_days"),
                                need_intraday=_truthy(q.get("intraday")))


ROUTES_GET = [
    (r"^/api/capabilities$", h_capabilities),
    (r"^/api/capabilities/retrieve$", h_retrieve),
    (r"^/api/capabilities/check$", h_check),
]
ROUTES_POST: list = []
