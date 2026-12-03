"""Ready-made ASK workflows (W5-3): fixed research scripts shipped with the terminal, listed next to the user's own
workflows (aiworkflows.py) and run the same way — parameters ($TICKER…) filled in, then the steps sent in order as
questions of one ASK conversation.

They are product text, not user data: never stored in ai_workflow, never synced, not editable in place (the UI's
"Editar" opens a copy in the editor, saved as a new workflow of the user's). Each one exists in Portuguese and
English; both go through aiworkflows.clean_workflow, so a broken definition fails the tests, not a run.

The steps name the routes they need (/api/…), so the assistant goes straight to the right data, and repeat the
terminal's rules where they matter: missing data is not zero, options analytics state liquidity, quote age and the
GEX dealer-sign assumption, a DCF without a number says why.

builtin-company, builtin-start-of-day and builtin-thesis-review are the reference flows of aiplan.py (PBB-05/06/07,
docs/ai-flows.md). Every workflow names public routes only, except those in REQUIRES_PORTFOLIO (the thesis review),
which read personal data and run only with the ASK → Ajustes portfolio opt-in (listing() marks them).
"""

PREFIX = "builtin-"

_ROUTE_TOOLS = ["api_get", "show_chart", "show_table"]

# id -> {"pt": spec, "en": spec}; a spec as aiworkflows.clean_workflow takes it.
BUILTIN: dict[str, dict[str, dict]] = {
    "builtin-company": {
        "pt": {
            "title": "Analisar empresa",
            "description": "Perfil, scores, financeiro e pares, valuation (DCF, WACC, football field e Monte Carlo), "
                           "documentos e notícias de um ativo, com as incertezas explícitas e uma área de trabalho "
                           "ligada no fim.",
            "params": [{"name": "TICKER", "type": "ticker", "label": "Ativo", "default": "WEGE3"}],
            "steps": [
                {"prompt": "Perfil de $TICKER: o que a empresa faz, setor, preço atual e desempenho em 1 ano, e os "
                           "múltiplos principais (use /api/security/$TICKER e /api/prices/$TICKER?years=1). Mostre o "
                           "preço de 1 ano num gráfico. Para cada número diga a rota de onde veio e a data do dado.",
                 "tools": _ROUTE_TOOLS},
                {"prompt": "Scores fundamentalistas de $TICKER (SCORE): Piotroski F, Altman Z e Beneish M do último "
                           "exercício com os componentes que mais pesaram (/api/fscore/$TICKER?years=1, com todos os "
                           "testes) e a tendência dos totais nos anteriores (/api/fscore/$TICKER?years=4, use só os "
                           "totais: o detalhe vem cortado). Liste os campos faltantes (dado ausente não é zero), diga "
                           "quando um score não se aplica ao setor e cite o exercício de cada número.",
                 "tools": ["api_get", "show_table"]},
                {"prompt": "Financeiro e pares de $TICKER: demonstrações (FIN, /api/fin/$TICKER) — receita, lucro, "
                           "margens e dívida líquida dos últimos exercícios, com o período e a moeda de cada número — e "
                           "os pares (COMP, /api/comps/$TICKER): múltiplos de $TICKER contra a mediana dos pares. Dado "
                           "ausente não é zero.", "tools": ["api_get", "show_table"]},
                {"prompt": "Valuation de $TICKER: DCF (/api/dcf/$TICKER: valor por ação, upside e premissas; se não "
                           "houver número, diga por quê), custo de capital (/api/wacc/$TICKER, com as entradas e "
                           "fontes), football field (/api/ffld/$TICKER) e a distribuição do DCF por Monte Carlo "
                           "(/api/dcfmc/$TICKER): faixas, mediana, P(valor > preço) e as premissas que mais pesam. "
                           "Diga a data-base (asof) de cada valor.", "tools": _ROUTE_TOOLS},
                {"prompt": "Documentos e notícias de $TICKER: últimos documentos CVM/SEC (DOCS, /api/docs/$TICKER) com "
                           "data e tipo, e os sinais de notícias (NSIG, /api/nsig/$TICKER): a cobertura está acelerando "
                           "contra os 28 dias anteriores? Quais eventos tiveram várias fontes e como preço e volume "
                           "reagiram?", "tools": ["api_get", "show_table"]},
                {"prompt": "Síntese de $TICKER a partir das etapas anteriores: pontos fortes, riscos e o que o valuation "
                           "implica contra o preço, cada número com a rota e a data. Depois uma seção 'Incertezas': o "
                           "que faltou, veio parcial ou desatualizado (dado ausente não entra como zero). Por fim crie "
                           "a área de trabalho com open_workspace: '$TICKER DESC', '$TICKER FIN', '$TICKER COMP', "
                           "'$TICKER DCF', '$TICKER SCORE' e '$TICKER DOCS', todos no grupo A.",
                 "tools": ["open_workspace", "show_table"]},
            ],
        },
        "en": {
            "title": "Analyse a company",
            "description": "Profile, scores, financials and peers, valuation (DCF, WACC, football field and Monte "
                           "Carlo), filings and news of one security, with explicit uncertainties and a linked "
                           "workspace at the end.",
            "params": [{"name": "TICKER", "type": "ticker", "label": "Security", "default": "WEGE3"}],
            "steps": [
                {"prompt": "Profile of $TICKER: what the company does, sector, current price and 1-year performance, "
                           "and the main multiples (use /api/security/$TICKER and /api/prices/$TICKER?years=1). Show "
                           "the 1-year price in a chart. For every number say which route it came from and its date.",
                 "tools": _ROUTE_TOOLS},
                {"prompt": "Fundamental scores of $TICKER (SCORE): Piotroski F, Altman Z and Beneish M for the latest "
                           "fiscal year with the components that weighed most (/api/fscore/$TICKER?years=1, every test "
                           "included) and the trend of the totals in the earlier years (/api/fscore/$TICKER?years=4, use "
                           "the totals only: the detail comes cut). List missing fields (missing data is not zero), say "
                           "when a score does not apply to the sector and cite the fiscal year of each number.",
                 "tools": ["api_get", "show_table"]},
                {"prompt": "Financials and peers of $TICKER: statements (FIN, /api/fin/$TICKER) — revenue, earnings, "
                           "margins and net debt for the latest fiscal years, with each number's period and currency — "
                           "and peers (COMP, /api/comps/$TICKER): $TICKER's multiples against the peer median. Missing "
                           "data is not zero.", "tools": ["api_get", "show_table"]},
                {"prompt": "Valuation of $TICKER: DCF (/api/dcf/$TICKER: value per share, upside and assumptions; if "
                           "there is no number, say why), cost of capital (/api/wacc/$TICKER, with its inputs and "
                           "sources), football field (/api/ffld/$TICKER) and the Monte Carlo distribution of the DCF "
                           "(/api/dcfmc/$TICKER): ranges, median, P(value > price) and the assumptions that weigh most. "
                           "State the as-of date of each value.", "tools": _ROUTE_TOOLS},
                {"prompt": "Filings and news on $TICKER: latest CVM/SEC filings (DOCS, /api/docs/$TICKER) with date "
                           "and type, and the news signals (NSIG, /api/nsig/$TICKER): is coverage accelerating against "
                           "the previous 28 days? Which events had several sources, and how did price and volume react?",
                 "tools": ["api_get", "show_table"]},
                {"prompt": "Synthesis for $TICKER from the previous steps: strengths, risks and what the valuation "
                           "implies against the price, each number with its route and date. Then an 'Uncertainties' "
                           "section: what was missing, partial or stale (missing data never counts as zero). Finally "
                           "create the workspace with open_workspace: '$TICKER DESC', '$TICKER FIN', '$TICKER COMP', "
                           "'$TICKER DCF', '$TICKER SCORE' and '$TICKER DOCS', all in group A.",
                 "tools": ["open_workspace", "show_table"]},
            ],
        },
    },
    "builtin-start-of-day": {
        "pt": {
            "title": "Revisão do início do dia",
            "description": "Mercados, agenda e notícias com dados públicos; carteira, alertas e teses só com o acesso "
                           "à carteira ativo em ASK → Ajustes.",
            "params": [],
            "steps": [
                {"prompt": "Visão de mercado (GMM, /api/gmm, e WEI, /api/wei): principais movimentos de bolsas, juros, "
                           "câmbio e commodities, com a data e a hora de cada cotação e o atraso declarado (não é tempo "
                           "real quando a fonte diz que não é).", "tools": _ROUTE_TOOLS},
                {"prompt": "Agenda econômica (CAL, /api/calendar): os eventos de hoje e de amanhã com horário, "
                           "consenso e anterior quando houver.", "tools": ["api_get", "show_table"]},
                {"prompt": "Notícias (/api/news?limit=40): as manchetes mais relevantes para o mercado hoje, com fonte "
                           "e horário.", "tools": ["api_get", "show_table"]},
                {"prompt": "Parte pessoal: só se o acesso à carteira estiver ativo em ASK → Ajustes, leia os painéis "
                           "HOME e ARGOS (carteira, alertas, agenda dos seus ativos e teses que pedem atenção). Se "
                           "estiver desligado, não tente lê-los: diga que a revisão pessoal exige ativar essa opção e "
                           "siga só com os dados públicos. Termine com 3 a 5 pontos de atenção do dia e sugira abrir "
                           "GMM, CAL e NEWS.", "tools": ["api_get", "suggest_command"]},
            ],
        },
        "en": {
            "title": "Start-of-day review",
            "description": "Markets, calendar and news from public data; portfolio, alerts and theses only with "
                           "portfolio access turned on in ASK → Settings.",
            "params": [],
            "steps": [
                {"prompt": "Market overview (GMM, /api/gmm, and WEI, /api/wei): the main moves in equities, rates, FX "
                           "and commodities, with each quote's date and time and the stated delay (not real time when "
                           "the source says it is not).", "tools": _ROUTE_TOOLS},
                {"prompt": "Economic calendar (CAL, /api/calendar): today's and tomorrow's events with time, "
                           "consensus and prior where available.", "tools": ["api_get", "show_table"]},
                {"prompt": "News (/api/news?limit=40): the headlines that matter most for the market today, with "
                           "source and time.", "tools": ["api_get", "show_table"]},
                {"prompt": "Personal part: only if portfolio access is on in ASK → Settings, read the HOME and ARGOS "
                           "panels (portfolio, alerts, your securities' calendar and theses needing attention). If it "
                           "is off, do not try to read them: say the personal review needs that option and carry on "
                           "with public data only. End with 3 to 5 points to watch today and suggest opening GMM, CAL "
                           "and NEWS.", "tools": ["api_get", "suggest_command"]},
            ],
        },
    },
    "builtin-thesis-review": {
        "pt": {
            "title": "Revisar tese",
            "description": "Invalidação calculável, evidência textual e interpretação por IA de uma tese, separadas; "
                           "nada muda na tese sem a sua confirmação. Exige o acesso à carteira em ASK → Ajustes.",
            "params": [{"name": "THESIS", "type": "number", "label": "Tese (nº)", "default": "1"}],
            "steps": [
                {"prompt": "Parte 1 — invalidação calculável da tese $THESIS (/api/tese/$THESIS e as decisões ligadas "
                           "em /api/deci?thesis=$THESIS&prices=0): último fechamento contra o nível de invalidação e o "
                           "alvo (pelo lado da tese), dias até o horizonte e catalisadores vencidos. Só números com a "
                           "rota e a data; sem preço diga 'desconhecido' (nunca zero). Sem IA nesta parte: só as contas.",
                 "tools": ["api_get", "show_table"]},
                {"prompt": "Parte 2 — evidência textual: documentos (/api/docs/<ticker da tese>) e notícias "
                           "(/api/news?ticker=<ticker da tese>) desde a última atualização da tese, cada item com "
                           "título, data e fonte. A condição de invalidação escrita na tese é evidência textual, não "
                           "conta.", "tools": ["api_get", "show_table"]},
                {"prompt": "Parte 3 — interpretação por IA, separada e rotulada como tal: a última checagem do ARGOS "
                           "(/api/argos/$THESIS) e a sua leitura das partes 1 e 2. Se fizer sentido, proponha (sem "
                           "aplicar) uma mudança: status, alvo, invalidação ou convicção, com o motivo. Nada é alterado "
                           "sem a confirmação explícita do usuário no TESE. Sugira abrir TESE e ARGOS.",
                 "tools": ["api_get", "suggest_command"]},
            ],
        },
        "en": {
            "title": "Review a thesis",
            "description": "Calculable invalidation, textual evidence and AI interpretation of one thesis, kept apart; "
                           "nothing changes in the thesis without your confirmation. Needs portfolio access in ASK → "
                           "Settings.",
            "params": [{"name": "THESIS", "type": "number", "label": "Thesis (no.)", "default": "1"}],
            "steps": [
                {"prompt": "Part 1 — calculable invalidation of thesis $THESIS (/api/tese/$THESIS and the linked "
                           "decisions at /api/deci?thesis=$THESIS&prices=0): last close against the invalidation level "
                           "and the target (by the thesis side), days to the horizon and overdue catalysts. Numbers "
                           "only, with route and date; without a price say 'unknown' (never zero). No AI in this part: "
                           "arithmetic only.", "tools": ["api_get", "show_table"]},
                {"prompt": "Part 2 — textual evidence: filings (/api/docs/<thesis ticker>) and news "
                           "(/api/news?ticker=<thesis ticker>) since the thesis was last updated, each item with title, "
                           "date and source. The invalidation condition written in the thesis is textual evidence, not "
                           "arithmetic.", "tools": ["api_get", "show_table"]},
                {"prompt": "Part 3 — AI interpretation, kept apart and labelled as such: the latest ARGOS check "
                           "(/api/argos/$THESIS) and your reading of parts 1 and 2. If it makes sense, propose (without "
                           "applying) a change: status, target, invalidation or conviction, with the reason. Nothing "
                           "changes without the user's explicit confirmation in TESE. Suggest opening TESE and ARGOS.",
                 "tools": ["api_get", "suggest_command"]},
            ],
        },
    },
    "builtin-earnings-options": {
        "pt": {
            "title": "Resultado e opções",
            "description": "Movimento implícito para o próximo resultado contra os movimentos passados, posicionamento "
                           "em opções e uma estrutura de exemplo.",
            "params": [{"name": "TICKER", "type": "ticker", "label": "Ativo", "default": "PETR4"}],
            "steps": [
                {"prompt": "Movimento implícito de $TICKER para o próximo resultado (ERNM, /api/ernm/$TICKER): straddle "
                           "do vencimento mais próximo depois da data contra os movimentos pós-resultado passados. Diga "
                           "a data usada e a idade das cotações.", "tools": _ROUTE_TOOLS},
                {"prompt": "Posicionamento em opções de $TICKER (OPTA, /api/opta/$TICKER): put/call, OI por strike, max "
                           "pain e GEX com a hipótese de sinal dos dealers, a liquidez e a idade das cotações.",
                 "tools": ["api_get", "show_table"]},
                {"prompt": "Monte uma estrutura de exemplo para $TICKER no OSTR (/api/ostr/$TICKER?template=straddle e "
                           "?template=iron_condor): prêmio, perdas e ganhos máximos, pontos de equilíbrio e a probabilidade de "
                           "lucro com as premissas declaradas. Compare com o movimento implícito e o histórico. É "
                           "análise, não recomendação.", "tools": _ROUTE_TOOLS},
            ],
        },
        "en": {
            "title": "Earnings and options",
            "description": "Implied move into the next release against past moves, options positioning and an example "
                           "structure.",
            "params": [{"name": "TICKER", "type": "ticker", "label": "Security", "default": "PETR4"}],
            "steps": [
                {"prompt": "Implied move of $TICKER into the next release (ERNM, /api/ernm/$TICKER): the straddle of the "
                           "first expiry after the date against past post-earnings moves. State the date used and the "
                           "quote age.", "tools": _ROUTE_TOOLS},
                {"prompt": "Options positioning on $TICKER (OPTA, /api/opta/$TICKER): put/call, OI by strike, max pain and "
                           "GEX with the dealer-sign assumption, liquidity and quote age.",
                 "tools": ["api_get", "show_table"]},
                {"prompt": "Build an example structure for $TICKER in OSTR (/api/ostr/$TICKER?template=straddle and "
                           "?template=iron_condor): premium, maximum loss and gain, break-evens and the probability of profit "
                           "under the stated assumptions. Compare with the implied and historical moves. This is "
                           "analysis, not a recommendation.", "tools": _ROUTE_TOOLS},
            ],
        },
    },
    "builtin-macro-positioning": {
        "pt": {
            "title": "Macro: surpresas, posicionamento e leilões",
            "description": "Surpresas macro recentes e a reação dos ativos, extremos de posicionamento na CFTC e os "
                           "últimos leilões do Tesouro (EUA e Brasil).",
            "params": [],
            "steps": [
                {"prompt": "Surpresas macro dos últimos 30 dias (SURP, /api/surprise/overview): quais indicadores vieram "
                           "acima ou abaixo do consenso capturado antes da divulgação, o z de cada surpresa e como os "
                           "ativos reagiram.", "tools": _ROUTE_TOOLS},
                {"prompt": "Posicionamento na CFTC (/api/cftc/screen): quais contratos estão em extremos de especuladores "
                           "e de gestores contra a própria história, e as maiores variações da semana. Diga a data do "
                           "relatório.", "tools": ["api_get", "show_table"]},
                {"prompt": "Leilões do Tesouro: EUA (/api/auct/us) com bid-to-cover, máxima contra mediana e divisão dos "
                           "compradores, e Brasil (/api/auct/br) com ofertado × aceito e taxas. O que sugerem sobre a "
                           "demanda por títulos?", "tools": _ROUTE_TOOLS},
            ],
        },
        "en": {
            "title": "Macro: surprises, positioning and auctions",
            "description": "Recent macro surprises and the market reaction, CFTC positioning extremes and the latest "
                           "Treasury auctions (US and Brazil).",
            "params": [],
            "steps": [
                {"prompt": "Macro surprises of the last 30 days (SURP, /api/surprise/overview): which indicators came in "
                           "above or below the consensus captured before the release, each surprise's z and how assets "
                           "reacted.", "tools": _ROUTE_TOOLS},
                {"prompt": "CFTC positioning (/api/cftc/screen): which contracts are at speculator and asset-manager "
                           "extremes against their own history, and the week's largest changes. State the report "
                           "date.", "tools": ["api_get", "show_table"]},
                {"prompt": "Treasury auctions: US (/api/auct/us) with bid-to-cover, high vs median and the bidder split, "
                           "and Brazil (/api/auct/br) with offered vs accepted and rates. What do they suggest about "
                           "demand for government bonds?", "tools": _ROUTE_TOOLS},
            ],
        },
    },
    "builtin-tech-screen": {
        "pt": {
            "title": "Triagem técnica",
            "description": "Triagem técnica de um índice ou lista (médias, máximas, IFR, volume) e um olhar nos "
                           "primeiros resultados.",
            "params": [{"name": "UNIVERSE", "type": "text", "label": "Índice (IBOV, IBRA, SMLL…)", "default": "IBOV"}],
            "steps": [
                {"prompt": "Leia as condições disponíveis em /api/tscr/conditions e rode a triagem técnica em /api/tscr "
                           "com universe=$UNIVERSE, conds= (os códigos das condições) e logic=or para: rompimento de "
                           "máxima de 52 semanas, preço que cruzou a média de 200 dias e volume anormal. Mostre os "
                           "resultados numa tabela com a data de referência e qual condição cada ativo atendeu.",
                 "tools": ["api_get", "show_table"]},
                {"prompt": "Para os 3 primeiros da triagem, mostre a vol (/api/vols/<ticker>) e o desempenho em 1 ano, e "
                           "sugira abrir o CHART de cada um.", "tools": ["api_get", "show_table", "suggest_command"]},
            ],
        },
        "en": {
            "title": "Technical screen",
            "description": "Technical screen of an index or list (moving averages, highs, RSI, volume) and a look at "
                           "the top results.",
            "params": [{"name": "UNIVERSE", "type": "text", "label": "Index (IBOV, IBRA, SMLL…)", "default": "IBOV"}],
            "steps": [
                {"prompt": "Read the available conditions at /api/tscr/conditions and run the technical screen at "
                           "/api/tscr with universe=$UNIVERSE, conds= (the condition codes) and logic=or for: 52-week "
                           "high breakout, price crossing the 200-day average and abnormal volume. Show the results "
                           "in a table with the as-of date and which condition each name met.",
                 "tools": ["api_get", "show_table"]},
                {"prompt": "For the top 3 of the screen, show the vol (/api/vols/<ticker>) and the 1-year performance, "
                           "and suggest opening each one's CHART.", "tools": ["api_get", "show_table", "suggest_command"]},
            ],
        },
    },
    "builtin-us-fundamental-screen": {
        "pt": {
            "title": "Triagem fundamentalista EUA (XBRL)",
            "description": "Empresas americanas por dados XBRL da SEC num período: receita, margens, ROE e crescimento.",
            "params": [{"name": "PERIOD", "type": "text", "label": "Período (CY2025, CY2025Q2…)", "default": "CY2025"}],
            "steps": [
                {"prompt": "Leia as métricas em /api/xscr/concepts e rode a triagem /api/xscr para o período $PERIOD: "
                           "receita acima de 10 bilhões de dólares e margem líquida acima de 20%, ordenada por ROE. "
                           "Mostre uma tabela e diga quantas empresas ficaram de fora por falta de dado (não contam "
                           "como zero) e a ressalva de calendário × exercício fiscal.", "tools": ["api_get", "show_table"]},
            ],
        },
        "en": {
            "title": "US fundamental screen (XBRL)",
            "description": "US companies by SEC XBRL data for one period: revenue, margins, ROE and growth.",
            "params": [{"name": "PERIOD", "type": "text", "label": "Period (CY2025, CY2025Q2…)", "default": "CY2025"}],
            "steps": [
                {"prompt": "Read the metrics at /api/xscr/concepts and run the screen /api/xscr for period $PERIOD: "
                           "revenue above 10 billion dollars and net margin above 20%, sorted by ROE. Show a table and "
                           "say how many companies were left out for missing data (they do not count as zero) and the "
                           "calendar vs fiscal-year caveat.", "tools": ["api_get", "show_table"]},
            ],
        },
    },
}


# Ready-made workflows that read personal data (theses, decisions, ARGOS checks): every route they name is personal or
# public, they only run with the ASK → Ajustes portfolio opt-in, and the listing says so (requires_portfolio). The
# others name public routes only (test_askflows) — a personal part, like the start-of-day's HOME/ARGOS, is described
# as conditional in the text and never named as a route, and ai_exposure refuses it anyway when the opt-in is off.
REQUIRES_PORTFOLIO = frozenset({"builtin-thesis-review"})

# RMS research workflows (rmsask.py, docs/rms.md): thesis review over UD_BUYSIDE_EQ_THESIS, ideas of a stage, what
# changed in the research on a ticker — all read the user's research, so they need the portfolio opt-in too.
from . import rmsask as _rmsask  # noqa: E402
BUILTIN.update(_rmsask.WORKFLOWS)
REQUIRES_PORTFOLIO = REQUIRES_PORTFOLIO | frozenset(_rmsask.WORKFLOWS)

# The aiplan.py flow each reference workflow mirrors (docs/ai-flows.md).
FLOW_OF = {"builtin-company": "company_analysis", "builtin-start-of-day": "start_of_day",
           "builtin-thesis-review": "thesis_review"}


def _lang(lang) -> str:
    return "en" if str(lang or "").lower().startswith("en") else "pt"


def spec(wid: str, lang=None) -> dict | None:
    """The ready-made workflow `wid` in the language asked (Portuguese by default), or None."""
    b = BUILTIN.get(str(wid or ""))
    return b[_lang(lang)] if b else None


def requires_portfolio(wid: str) -> bool:
    return str(wid or "") in REQUIRES_PORTFOLIO


def blocked_reason(wid: str, allow_portfolio: bool | None = None) -> str | None:
    """None when the ready-made workflow may run now, else why not (bilingual). allow_portfolio: None = the user's
    ASK setting; an explicit value only narrows it."""
    if not requires_portfolio(wid):
        return None
    from .capabilities import effective_allow_portfolio
    if effective_allow_portfolio(allow_portfolio):
        return None
    return ("este workflow lê dados pessoais (teses, decisões): ative o acesso à carteira em ASK → Ajustes / this "
            "workflow reads personal data (theses, decisions): turn on portfolio access in ASK → Settings")


def listing(lang=None) -> list[dict]:
    """[{id, builtin: True, requires_portfolio, flow, title, description, params, steps}] in the language asked,
    validated."""
    from .aiworkflows import clean_workflow
    return [{"id": wid, "builtin": True, "requires_portfolio": wid in REQUIRES_PORTFOLIO, "flow": FLOW_OF.get(wid),
             **clean_workflow(b[_lang(lang)])} for wid, b in BUILTIN.items()]
