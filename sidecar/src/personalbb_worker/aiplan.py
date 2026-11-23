"""AIPLAN: short task planner and recoverable step executor for ASK (PBB-05/06/07/08). Guide: docs/ai-flows.md.

Pure service functions — no HTTP routes of its own (ROUTES_GET / ROUTES_POST stay empty), so it adds no exposure
surface: every data step goes through ai.api_get, i.e. through ai_exposure's policy and redaction, exactly like the
model's own api_get tool.

  build_plan(prompt, …)           intent (company_analysis / start_of_day / thesis_review / macro_monitor / custom),
                                  assets, horizon, currency, goal, material clarifications, a short plan of data steps
                                  with availability (capabilities.resolve_availability), expected panels and an
                                  estimated model cost.
  RecoverableExecutor             runs the deterministic data steps: step cache keyed by (route, allow_portfolio),
                                  max_calls, max_retries (transient failures only), budget cap, cancellation check
                                  (admission.current_token()) before each step; failures and cancellation never crash
                                  the run — completed steps stay in plan_state["completed"], the rest in
                                  plan_state["failed"]; retry_failed(plan_state) re-runs only those.
  company_analysis_blocks(t)      PBB-05: profile, financials, peers, valuation, scores, docs & news, uncertainties.
  start_of_day_blocks()           PBB-06: personal (HOME + ARGOS) only with the opt-in; otherwise public overview only.
  verify_followup_route(route)    PBB-06: a follow-up fact check keeps the same allow_portfolio boundary.
  thesis_review_blocks(id)        PBB-07: calculable invalidation / textual evidence / AI interpretation kept apart;
                                  any change to the thesis needs thesis.apply_review(..., confirm=True).

Permission boundary: allow_portfolio comes from ai.settings() (capabilities.effective_allow_portfolio); an explicit
argument can only narrow it (False), never widen it. Missing data stays missing (None) — never 0.
"""

import json
import math
import re
import time
import unicodedata
from urllib.parse import parse_qsl, urlencode

from . import admission, ai, capabilities

ROUTES_GET: list = []   # deliberately none: aiplan is called in process (ai.py, tests), never over HTTP
ROUTES_POST: list = []

INTENTS = ("company_analysis", "start_of_day", "thesis_review", "macro_monitor", "custom")
GOALS = ("overview", "valuation", "fundamentals", "performance", "comparison", "risk", "news")
MAX_CALLS = 12
MAX_RETRIES = 1
# Rough model-side cost of one data step (the model reads the result, writes a short note) and of the synthesis.
STEP_IN_TOKENS, STEP_OUT_TOKENS = 6_000, 400
SYNTH_IN_TOKENS, SYNTH_OUT_TOKENS = 4_000, 1_200


def _t(pt: str, en: str) -> dict:
    return {"pt": pt, "en": en}


def _fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).casefold()


def _allow(allow_portfolio: bool | None) -> bool:
    """The user's setting; an explicit value only narrows it (never grants True when the setting is off)."""
    return capabilities.effective_allow_portfolio(allow_portfolio)


# ------------------------------------------------------------------ prompt parsing

_B3 = re.compile(r"\b([A-Z]{4}\d{1,2}F?)\b")
_SUFFIXED = re.compile(r"\b([A-Z0-9][A-Z0-9\-]{0,11}\.(?:US|CRYPTO|SA))\b", re.I)
_DOLLAR = re.compile(r"\$([A-Z]{1,5})\b")
_THESIS_ID = re.compile(r"(?:tese|thesis)\s*#?\s*(\d{1,7})\b|#(\d{1,7})\b", re.I)
_HORIZON = re.compile(r"\b(\d{1,3})\s*(d|dias?|days?|m|mes|meses|months?|a|anos?|y|yrs?|years?)\b")
_YTD = re.compile(r"\b(ytd|no ano|year to date|desde janeiro)\b")


def _market(t: str) -> str:
    if t.endswith(".US"):
        return "US"
    if t.endswith(".CRYPTO"):
        return "CRYPTO"
    return "BR"


def extract_tickers(prompt: str, ctx: dict | None = None) -> list[str]:
    """Candidate securities: B3 codes (PETR4), suffixed (AAPL.US, BTC-USD.CRYPTO), $AAPL (→ AAPL.US), then ctx."""
    text = prompt or ""
    found: list[str] = []
    for m in _SUFFIXED.finditer(text):
        t = m.group(1).upper()
        found.append(t[:-3] if t.endswith(".SA") else t)
    for m in _B3.finditer(text):
        found.append(m.group(1))
    for m in _DOLLAR.finditer(text):
        found.append(m.group(1) + ".US")
    ctx = ctx or {}
    for k in ("ticker", "security", "sec"):
        if isinstance(ctx.get(k), str) and ctx[k].strip():
            found.append(ctx[k].strip().upper())
    for t in ctx.get("tickers") or []:
        if isinstance(t, str) and t.strip():
            found.append(t.strip().upper())
    out = [t for t in dict.fromkeys(found) if re.fullmatch(r"[A-Z0-9][A-Z0-9.\-^]{0,24}", t)]
    return out[:8]


def extract_horizon(prompt: str, ctx: dict | None = None) -> dict | None:
    """{label, days} from '1 ano', '6 meses', '90 dias', '3y', 'YTD' (or ctx['horizon']), else None."""
    raw = str((ctx or {}).get("horizon") or "")
    for text in (raw, prompt or ""):
        f = _fold(text)
        if _YTD.search(f):
            return {"label": "YTD", "days": None}
        m = _HORIZON.search(f)
        if m:
            n, u = int(m.group(1)), m.group(2)
            if not n:
                continue
            if u.startswith("d"):
                return {"label": f"{n}D", "days": n}
            if u in ("m", "mes", "meses") or u.startswith("month"):
                return {"label": f"{n}M", "days": n * 30}
            return {"label": f"{n}Y", "days": n * 365}
    return None


def extract_currency(prompt: str, ctx: dict | None = None) -> str | None:
    c = str((ctx or {}).get("currency") or "").strip().upper()
    if c in ("BRL", "USD"):
        return c
    f = _fold(prompt or "")
    if re.search(r"\b(usd|dolar|dolares|dollars?|us\$)", f) or "US$" in (prompt or ""):
        return "USD"
    if re.search(r"\b(brl|reais|real)\b", f) or "R$" in (prompt or ""):
        return "BRL"
    return None


_INTENT_WORDS = {
    "thesis_review": ("tese", "teses", "thesis", "theses", "invalidac", "invalidat"),
    "start_of_day": ("inicio do dia", "comeco do dia", "bom dia", "start of day", "morning", "manha", "abertura",
                     "o que mudou", "what changed", "overnight", "resumo do dia", "daily brief", "hoje no mercado",
                     "pre-market", "pre mercado"),
    "company_analysis": ("analis", "empresa", "companhia", "valuation", "dcf", "fundament", "analy", "company",
                         "balanco", "resultado", "earnings", "peers", "pares", "comparav"),
    "macro_monitor": ("macro", "juros", "inflacao", "copom", "selic", "fed ", "fomc", "cambio", "curva", "rates",
                      "inflation", "yield", "pib", "gdp", "payroll", "focus"),
}
_GOAL_WORDS = (
    ("comparison", ("compar", " vs ", " x ", "versus", "melhor que", "better than", "outperform", "contra ")),
    ("performance", ("desempenho", "performance", "retorno", "return", "rendeu", "rentabilidade", "subiu", "caiu")),
    ("valuation", ("valuation", "dcf", "preco justo", "fair value", "valor intrinseco", "intrinsic", "barata", "cara",
                   "cheap", "expensive", "wacc", "multiplo", "multiple")),
    ("fundamentals", ("fundament", "balanco", "resultado", "margem", "margin", "divida", "debt", "piotroski", "altman")),
    ("risk", ("risco", "risk", "volatil", "drawdown")),
    ("news", ("noticia", "news", "fato relevante", "filing")),
)


def classify_intent(prompt: str, ctx: dict | None = None, tickers: list[str] | None = None) -> str:
    f = " " + _fold(prompt or "") + " "
    hint = str((ctx or {}).get("flow") or "")
    if hint in INTENTS:
        return hint
    hits = {k: any(w in f for w in ws) for k, ws in _INTENT_WORDS.items()}
    if hits["thesis_review"] or (ctx or {}).get("thesis_id"):
        return "thesis_review"
    if hits["start_of_day"]:
        return "start_of_day"
    if hits["company_analysis"] or (tickers and not hits["macro_monitor"]):
        return "company_analysis"
    if hits["macro_monitor"]:
        return "macro_monitor"
    return "custom"


def detect_goal(prompt: str, tickers: list[str]) -> str | None:
    f = " " + _fold(prompt or "") + " "
    for goal, words in _GOAL_WORDS:
        if any(w in f for w in words):
            if goal == "comparison" and len(tickers) < 2 and " vs " not in f and "compar" not in f:
                continue
            return goal
    return "comparison" if len(tickers) >= 2 else None


def _clarifications(intent: str, tickers: list[str], horizon, currency, goal, prompt: str, allow: bool,
                    thesis_id, matched_caps: int) -> list[dict]:
    """Only questions whose answer materially changes the result."""
    out = []
    if intent == "company_analysis" and not tickers:
        out.append({"field": "ticker", "question": _t("Qual empresa ou ativo devo analisar (ex.: PETR4, AAPL.US)?",
                                                      "Which company or security should I analyse (e.g. PETR4, AAPL.US)?")})
    if goal in ("performance", "comparison") and not horizon:
        out.append({"field": "horizon", "question": _t("Em qual horizonte comparo o desempenho (ex.: 1 ano, 3 anos, YTD)? "
                                                       "O resultado muda com a janela.",
                                                       "Over which horizon should I compare performance (e.g. 1 year, "
                                                       "3 years, YTD)? The result depends on the window.")})
    markets = {_market(t) for t in tickers}
    if {"BR", "US"} <= markets and not currency and goal in ("performance", "comparison", "valuation"):
        out.append({"field": "currency", "question": _t("Os ativos estão em moedas diferentes (BRL e USD): comparo em "
                                                        "reais, em dólares ou cada um na sua moeda?",
                                                        "The securities trade in different currencies (BRL and USD): "
                                                        "compare in reais, in dollars or each in its own currency?")})
    if intent == "thesis_review" and allow and not thesis_id:
        out.append({"field": "thesis_id", "question": _t("Qual tese devo revisar (número da tese no TESE)?",
                                                         "Which thesis should I review (its number in TESE)?")})
    if intent == "custom" and not tickers and not matched_caps:
        out.append({"field": "goal", "question": _t("Qual é o objetivo: analisar uma empresa, revisar o dia, revisar uma "
                                                    "tese ou acompanhar a macro?",
                                                    "What is the goal: analyse a company, review the day, review a "
                                                    "thesis or monitor macro?")})
    return out


# ------------------------------------------------------------------ flow templates

def _step(sid, block, cap_id, route, pt, en, *, required=False, command=None, personal=False) -> dict:
    return {"id": sid, "block": block, "capability_id": cap_id, "route": route, "title": _t(pt, en),
            "required": required, "command": command, "personal": personal}


def company_steps(t: str) -> list[dict]:
    return [
        _step("profile", "profile", "cap.company.desc", f"/api/security/{t}", "Perfil e cadastro", "Profile and registry",
              required=True, command="DESC"),
        _step("financials", "financials", "cap.company.fin", f"/api/fin/{t}", "Demonstrações financeiras",
              "Financial statements", command="FIN"),
        _step("peers", "peers", "cap.company.comps", f"/api/comps/{t}", "Pares e múltiplos", "Peers and multiples",
              command="COMP"),
        _step("dcf", "valuation", "cap.company.dcf", f"/api/dcf/{t}", "Valuation (DCF)", "Valuation (DCF)", command="DCF"),
        _step("wacc", "valuation", "cap.company.wacc", f"/api/wacc/{t}", "Custo de capital (WACC)", "Cost of capital (WACC)",
              command="WACC"),
        _step("scores", "scores", "cap.company.score", f"/api/fscore/{t}?years=1", "Scores fundamentalistas",
              "Fundamental scores", command="SCORE"),
        _step("docs", "docs_news", "cap.company.docs", f"/api/docs/{t}", "Documentos (CVM/SEC)", "Filings (CVM/SEC)",
              command="DOCS"),
        _step("nsig", "docs_news", "cap.company.nsig", f"/api/nsig/{t}", "Sinais de notícias", "News signals",
              command="NSIG"),
    ]


def start_of_day_steps(allow: bool, tickers: list[str] | None = None) -> list[dict]:
    steps = []
    if allow:
        steps += [_step("home", "portfolio", "cap.start.home", "/api/home", "Carteira, alertas e agenda (HOME)",
                        "Portfolio, alerts and calendar (HOME)", required=True, command="HOME", personal=True),
                  _step("argos", "theses", "cap.portfolio.argos", "/api/argos?evidence=0", "Teses que pedem atenção (ARGOS)",
                        "Theses needing attention (ARGOS)", command="ARGOS", personal=True)]
    steps += [_step("gmm", "markets", "cap.start.gmm", "/api/gmm", "Mercados globais (GMM)", "Global markets (GMM)",
                    required=not allow, command="GMM"),
              _step("wei", "markets", "cap.start.wei", "/api/wei", "Índices mundiais (WEI)", "World indices (WEI)",
                    command="WEI")]
    if not allow:
        steps += [_step("calendar", "calendar", "cap.start.calendar", "/api/calendar", "Agenda econômica (CAL)",
                        "Economic calendar (CAL)", command="CAL"),
                  _step("news", "news", "cap.company.news", "/api/news?limit=40", "Notícias do mercado", "Market news",
                        command="NEWS")]
    for t in (tickers or [])[:3]:
        steps.append(_step(f"news_{t}", "news", "cap.company.news", f"/api/news?ticker={t}&limit=20",
                           f"Notícias de {t}", f"News on {t}", command="NEWS"))
    return steps


def thesis_steps(tid: int) -> list[dict]:
    return [
        _step("tese", "thesis", "cap.portfolio.tese", f"/api/tese/{tid}", "Tese e preço atual (TESE)",
              "Thesis and current price (TESE)", required=True, command="TESE", personal=True),
        _step("argos_signals", "signals", "cap.portfolio.argos", "/api/argos?evidence=0", "Sinais determinísticos (ARGOS)",
              "Deterministic signals (ARGOS)", command="ARGOS", personal=True),
        _step("argos_check", "ai", "cap.portfolio.argos", f"/api/argos/{tid}", "Última checagem por IA (ARGOS)",
              "Latest AI check (ARGOS)", command="ARGOS", personal=True),
        _step("deci", "decisions", "cap.portfolio.deci", f"/api/deci?thesis={tid}&prices=0", "Decisões ligadas (DECI)",
              "Linked decisions (DECI)", command="DECI", personal=True),
    ]


def thesis_evidence_steps(t: str) -> list[dict]:
    return [_step("docs", "evidence", "cap.company.docs", f"/api/docs/{t}", "Documentos (CVM/SEC)", "Filings (CVM/SEC)",
                  command="DOCS"),
            _step("news", "evidence", "cap.company.news", f"/api/news?ticker={t}&limit=30", "Notícias", "News",
                  command="NEWS")]


def macro_steps(region: str = "BR") -> list[dict]:
    r = region if region in ("BR", "US") else "BR"
    return [_step("gmm", "markets", "cap.start.gmm", "/api/gmm", "Mercados globais (GMM)", "Global markets (GMM)",
                  command="GMM"),
            _step("macro", "macro", "cap.start.macro", f"/api/macro/{r}", f"Indicadores macro {r}", f"Macro indicators {r}",
                  required=True, command="MACRO"),
            _step("curve", "rates", "cap.start.curve", f"/api/curve/{r}", f"Curva de juros {r}", f"Yield curve {r}",
                  command="CURVE"),
            _step("wirp", "rates", "cap.start.wirp", f"/api/wirp/{r}", "Juros implícitos (WIRP)", "Implied rates (WIRP)",
                  command="WIRP"),
            _step("calendar", "calendar", "cap.start.calendar", "/api/calendar", "Agenda econômica (CAL)",
                  "Economic calendar (CAL)", command="CAL"),
            _step("surprise", "macro", "cap.quant.surp", "/api/surprise/overview", "Surpresas macro (SURP)",
                  "Macro surprises (SURP)", command="SURP")]


def _route_template_fill(template: str, ticker: str | None, region: str) -> str | None:
    if "{ticker}" in template:
        return template.replace("{ticker}", ticker) if ticker else None
    if "{region}" in template:
        return template.replace("{region}", region)
    if "{" in template:
        return None
    return template


def _panel(command: str | None, ticker: str | None, group: str | None, label: dict) -> dict | None:
    if not command:
        return None
    cmd = f"{ticker} {command}" if ticker and group else command
    return {"command": cmd, "group": group, "label": label}


def expected_panels(intent: str, ticker: str | None, allow: bool) -> list[dict]:
    if intent == "company_analysis" and ticker:
        return [p for p in (_panel(c, ticker, "A", lbl) for c, lbl in (
            ("DESC", _t("Perfil", "Profile")), ("FIN", _t("Financeiro", "Financials")), ("COMP", _t("Pares", "Peers")),
            ("DCF", _t("Valuation", "Valuation")), ("SCORE", _t("Scores", "Scores")), ("DOCS", _t("Documentos", "Filings"))))
            if p]
    if intent == "start_of_day":
        cmds = ([("HOME", _t("Início", "Home")), ("ARGOS", _t("Teses", "Theses"))] if allow else []) + \
               [("GMM", _t("Mercados", "Markets")), ("WEI", _t("Índices", "Indices")), ("CAL", _t("Agenda", "Calendar")),
                ("NEWS", _t("Notícias", "News"))]
        return [_panel(c, None, None, lbl) for c, lbl in cmds]
    if intent == "thesis_review" and allow:
        out = [_panel("TESE", None, None, _t("Teses", "Theses")), _panel("ARGOS", None, None, _t("Monitor de teses",
                                                                                                "Thesis monitor")),
               _panel("DECI", None, None, _t("Decisões", "Decisions"))]
        if ticker:
            out.append(_panel("DOCS", ticker, "A", _t("Documentos", "Filings")))
        return out
    if intent == "macro_monitor":
        return [_panel(c, None, None, lbl) for c, lbl in (("GMM", _t("Mercados", "Markets")),
                                                          ("CAL", _t("Agenda", "Calendar")),
                                                          ("SURP", _t("Surpresas", "Surprises")))]
    return []


def _price_per_m(model: str | None = None) -> tuple[float, float]:
    m = model or ai.settings().get("model")
    pin, pout, _ = ai.PRICES.get(m) or ai.PRICES[max(ai.PRICES, key=lambda k: ai.PRICES[k][0])]
    return pin, pout


def estimate_cost(n_steps: int, model: str | None = None) -> float:
    """US$ estimate of the model side of a plan: each data step read and noted, plus one synthesis. An estimate."""
    pin, pout = _price_per_m(model)
    usd = (n_steps * (STEP_IN_TOKENS * pin + STEP_OUT_TOKENS * pout) + SYNTH_IN_TOKENS * pin + SYNTH_OUT_TOKENS * pout) / 1e6
    return round(usd, 4)


_OBJECTIVES = {
    "company_analysis": ("Analisar {a}: perfil, financeiro, pares, valuation, scores, documentos e notícias, com as "
                         "incertezas explícitas.", "Analyse {a}: profile, financials, peers, valuation, scores, filings "
                         "and news, with explicit uncertainties."),
    "start_of_day": ("Revisão de início do dia: {p}mercados, agenda e notícias.",
                     "Start-of-day review: {p}markets, calendar and news."),
    "thesis_review": ("Revisar a tese {a}: invalidação calculável, evidência textual e interpretação por IA, separadas; "
                      "mudanças só com sua confirmação.", "Review thesis {a}: calculable invalidation, textual evidence "
                      "and AI interpretation, kept apart; changes only with your confirmation."),
    "macro_monitor": ("Acompanhar a macro: mercados, indicadores, juros, agenda e surpresas.",
                      "Monitor macro: markets, indicators, rates, calendar and surprises."),
    "custom": ("Responder: {q}", "Answer: {q}"),
}


def build_plan(prompt: str, *, allow_portfolio: bool | None = None, lang: str = "pt", ctx: dict | None = None) -> dict:
    """A short plain-language plan for the prompt (no data is fetched; availability is resolved now)."""
    ctx = dict(ctx or {})
    allow = _allow(allow_portfolio)
    prompt = str(prompt or "")[:4000]
    tickers = extract_tickers(prompt, ctx)
    horizon = extract_horizon(prompt, ctx)
    currency = extract_currency(prompt, ctx)
    intent = classify_intent(prompt, ctx, tickers)
    goal = detect_goal(prompt, tickers) or ({"company_analysis": "overview", "start_of_day": "overview",
                                             "thesis_review": "risk", "macro_monitor": "overview"}.get(intent))
    m = _THESIS_ID.search(prompt or "")
    thesis_id = ctx.get("thesis_id") or (int(m.group(1) or m.group(2)) if m and intent == "thesis_review" else None)
    try:
        thesis_id = int(thesis_id) if thesis_id not in (None, "") else None
    except (TypeError, ValueError):
        thesis_id = None
    markets = sorted({_market(t) for t in tickers})
    market = markets[0] if len(markets) == 1 else None
    region = "US" if market == "US" or currency == "USD" else "BR"
    t0 = tickers[0] if tickers else None
    limitations: list[dict] = []
    retrieved = None
    if intent == "company_analysis":
        steps = company_steps(t0) if t0 else []
    elif intent == "start_of_day":
        steps = start_of_day_steps(allow, tickers)
        if not allow:
            limitations.append(_t("Modo público: carteira, alertas, teses e listas pessoais exigem ativar o acesso à "
                                  "carteira em ASK → Ajustes.", "Public mode: portfolio, alerts, theses and personal "
                                  "lists need portfolio access turned on in ASK → Settings."))
    elif intent == "thesis_review":
        steps = thesis_steps(thesis_id) if thesis_id else []
        if not allow:
            limitations.append(_t("Revisar uma tese lê dados pessoais: ative o acesso à carteira em ASK → Ajustes.",
                                  "Reviewing a thesis reads personal data: turn on portfolio access in ASK → Settings."))
    elif intent == "macro_monitor":
        steps = macro_steps(region)
    else:
        retrieved = capabilities.retrieve(prompt, allow_portfolio=allow, limit=6, market=market)
        steps = []
        for it in retrieved["selected"]:
            route = _route_template_fill(it["route_template"], t0, region)
            if not route:
                continue
            steps.append(_step(it["id"].split(".")[-1], "data", it["id"], route, it["problem"]["pt"][:80],
                               it["problem"]["en"][:80], command=it["command"],
                               personal=it["privacy_class"] == capabilities.PERSONAL))
        steps = steps[:6]
    cap_ids = list(dict.fromkeys(s["capability_id"] for s in steps if s["capability_id"]))
    avail = capabilities.resolve_availability(cap_ids, allow_portfolio=allow, market=market,
                                              horizon_days=(horizon or {}).get("days")) if cap_ids else \
        {"can_run": [], "partial": [], "blocked": [], "alternatives": []}
    state = {it["id"]: (bucket, it) for bucket in ("can_run", "partial", "blocked") for it in avail[bucket]}
    for s in steps:
        bucket, it = state.get(s["capability_id"], ("can_run", None))
        why = ai.route_allowed(s["route"], {}, allow)
        s["status"] = "blocked" if bucket == "blocked" or why else "pending"
        s["availability"] = it["status"] if it else "available"
        if why and bucket != "blocked":
            s["availability"] = "missing_permission"
        if bucket == "partial" and it:
            for iss in it["issues"]:
                if iss["severity"] == "partial":
                    limitations.append({"step": s["id"], **iss["detail"]})
    for it in avail.get("blocked", []):
        for iss in it["issues"]:
            if iss["severity"] == "block":
                limitations.append({"capability": it["id"], **iss["detail"]})
    clar = _clarifications(intent, tickers, horizon, currency, goal, prompt, allow, thesis_id,
                           len((retrieved or {}).get("selected") or []) if retrieved is not None else 1)
    runnable = [s for s in steps if s["status"] == "pending"]
    a = ", ".join(tickers) if intent != "thesis_review" else (f"#{thesis_id}" if thesis_id else "?")
    opt = _OBJECTIVES[intent]
    objective = {"pt": opt[0].format(a=a or "?", q=prompt[:160], p="carteira, alertas, teses, " if allow else ""),
                 "en": opt[1].format(a=a or "?", q=prompt[:160], p="portfolio, alerts, theses, " if allow else "")}
    sources = sorted({src for it in avail.get("can_run", []) + avail.get("partial", [])
                      for src in (capabilities.get(it["id"]) or {}).get("dependencies", {}).get("sources", [])})
    seen_lim, lims = set(), []
    for lim in limitations:
        key = json.dumps(lim, sort_keys=True, ensure_ascii=False)
        if key not in seen_lim:
            seen_lim.add(key)
            lims.append(lim)
    return {"flow": intent, "lang": "en" if str(lang or "").lower().startswith("en") else "pt", "objective": objective,
            "goal": goal, "assets": tickers, "markets": markets, "horizon": horizon, "currency": currency,
            "thesis_id": thesis_id, "allow_portfolio": allow, "personal_mode": allow and intent in ("start_of_day",
                                                                                                    "thesis_review"),
            "steps": steps, "needed_sources": sources,
            "availability": {k: [{"id": it["id"], "status": it["status"]} for it in avail.get(k, [])]
                             for k in ("can_run", "partial", "blocked")} | {"alternatives": avail.get("alternatives", [])},
            "expected_panels": expected_panels(intent, t0, allow), "limitations": lims, "clarifications_needed": clar,
            "estimated_cost_usd": estimate_cost(len(runnable)),
            "rules": {"missing_is_not_zero": capabilities.MISSING_IS_NOT_ZERO}}


# ------------------------------------------------------------------ recoverable executor

def canonical_route(route: str) -> str:
    """/api/x?b=2&a=1 → /api/x?a=1&b=2 (the cache key's route part)."""
    path, _, qs = str(route or "").partition("?")
    pairs = sorted(parse_qsl(qs, keep_blank_values=True))
    return path + ("?" + urlencode(pairs) if pairs else "")


def _transient(e: BaseException) -> bool:
    """Network-ish failures worth one more try; policy, validation and not-found errors are not."""
    if isinstance(e, (PermissionError, ValueError, LookupError, TypeError, KeyError, admission.Cancelled)):
        return False
    return isinstance(e, (OSError, TimeoutError, ConnectionError)) or type(e).__name__ in ("Busy", "HTTPError",
                                                                                           "URLError", "IncompleteRead")


def _kind(e: BaseException) -> str:
    if isinstance(e, PermissionError):
        return "permission"
    if isinstance(e, LookupError):
        return "not_found"
    if isinstance(e, ValueError):
        return "invalid"
    return "transient" if _transient(e) else "error"


def _get_path(data, path: str):
    cur = data
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit():
            i = int(part)
            cur = cur[i] if i < len(cur) else None
        else:
            return None
        if cur is None:
            return None
    return cur


def _number(x) -> float | None:
    if x is None or isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x) if math.isfinite(float(x)) else None
    return None


def step_meta(data, route: str) -> dict:
    """asof / source / currency / unit / stale / partial of a step result (contract metadata first)."""
    d = data if isinstance(data, dict) else {}
    md = d.get("metadata") if isinstance(d.get("metadata"), dict) else {}
    meta = d.get("meta") if isinstance(d.get("meta"), dict) else {}
    sec = d.get("security") if isinstance(d.get("security"), dict) else {}
    pit = d.get("pit") if isinstance(d.get("pit"), dict) else {}
    asof = (md.get("asof") or d.get("asof") or d.get("as_of") or pit.get("asof") or d.get("last_date")
            or d.get("today") or d.get("date") or d.get("computed_at") or d.get("built_at"))
    srcs = d.get("sources")
    source = d.get("source") or meta.get("source") or sec.get("source") or \
        (", ".join(str(s) for s in srcs[:4]) if isinstance(srcs, list) and srcs else None)
    if not source and isinstance(md.get("usage"), dict):
        lic = md["usage"].get("licences") or []
        source = ", ".join(str(x.get("source")) for x in lic[:4] if isinstance(x, dict) and x.get("source")) or None
    return {"asof": str(asof)[:25] if asof else None, "source": str(source)[:120] if source else None,
            "currency": md.get("currency") or d.get("currency") or sec.get("currency"), "unit": md.get("unit"),
            "stale": bool(md.get("stale") or d.get("stale")), "stale_reason": md.get("stale_reason"),
            "partial": bool(md.get("partial") or d.get("partial")), "partial_reason": md.get("partial_reason"),
            "route": route}


def fact(label: str, value, *, unit: str | None, currency: str | None, asof: str | None, source: str | None,
         route: str) -> dict | None:
    """A numerical summary with its provenance; None when the value is missing (never coerced to 0)."""
    v = _number(value)
    if v is None:
        return None
    return {"label": label, "value": v, "unit": unit, "currency": currency, "asof": asof, "source": source, "route": route}


# label, candidate paths, unit (None = the step's metadata unit; "{cur}/share" uses the currency), expected?
FACT_SPECS: dict[str, list[tuple]] = {
    "dcf": [("value_per_share", ("valuation.per_share", "per_share"), "{cur}/share", True),
            ("upside", ("valuation.upside", "upside"), "ratio", False),
            ("price", ("valuation.price", "price"), "{cur}/share", False)],
    "wacc": [("wacc", ("wacc", "result.wacc", "wacc.value"), "% a.a.", False),
             ("cost_of_equity", ("ke", "result.ke"), "% a.a.", False)],
    "scores": [("piotroski_f", ("years.0.piotroski.score", "piotroski"), "points (0–9)", True),
               ("altman_z", ("years.0.altman.z", "altman_z"), "z", True),
               ("beneish_m", ("years.0.beneish.m", "beneish_m"), "m", True)],
    "profile": [("price", ("price", "last", "quote.price"), "{cur}/share", False)],
}
_COUNT_SPECS = {"docs": ("filings_count", ("items", "filings", "docs")), "nsig": ("news_count", ("items", "events", "news")),
                "news": ("news_count", ("items",)), "peers": ("peers_count", ("peers", "items", "rows")),
                "deci": ("decisions_count", ("decisions", "items")), "calendar": ("events_count", ("items", "events"))}


def extract_facts(step_id: str, data, meta: dict) -> tuple[list[dict], list[str]]:
    """(facts, missing labels) of one step: numbers with value/unit/currency/asof/source/route."""
    facts, missing = [], []
    base = step_id.split("_")[0] if step_id.startswith("news_") else step_id
    cur = meta.get("currency")
    for label, paths, unit, expected in FACT_SPECS.get(base, []):
        val = next((v for v in (_number(_get_path(data, p)) for p in paths) if v is not None), None)
        u = (unit or meta.get("unit"))
        if u and "{cur}" in u:
            u = u.replace("{cur}", cur) if cur else "price"
        f = fact(label, val, unit=u, currency=cur if u and "share" in u else None, asof=meta["asof"],
                 source=meta["source"], route=meta["route"])
        if f:
            facts.append(f)
        elif expected:
            missing.append(label)
    if base in _COUNT_SPECS:
        label, keys = _COUNT_SPECS[base]
        lst = next((data.get(k) for k in keys if isinstance(data, dict) and isinstance(data.get(k), list)), None)
        if lst is not None:
            facts.append(fact(label, len(lst), unit="count", currency=None, asof=meta["asof"], source=meta["source"],
                              route=meta["route"]))
    return facts, missing


def new_plan_state(steps: list[dict] | None = None) -> dict:
    return {"steps": {s["id"]: dict(s) for s in steps or []}, "order": [s["id"] for s in steps or []],
            "completed": {}, "failed": {}, "cancelled": False, "stopped": None, "calls": 0, "cache_hits": 0,
            "estimated_cost_usd": 0.0}


class RecoverableExecutor:
    """Runs data steps through ai.api_get with a cache, limits, retries and cancellation (see module doc).

    fetch(route, allow_portfolio) -> data replaces ai.api_get (tests); the ai_exposure check (ai.route_allowed) runs
    before every call either way, so a stand-in can never widen what a step may read."""

    def __init__(self, *, allow_portfolio: bool | None = None, max_calls: int = MAX_CALLS, max_retries: int = MAX_RETRIES,
                 budget_cap_usd: float | None = None, fetch=None, model: str | None = None, retry_delay: float = 0.0):
        self.allow_portfolio = _allow(allow_portfolio)
        self.max_calls = max(0, int(max_calls))
        self.max_retries = max(0, int(max_retries))
        self.budget_cap_usd = None if budget_cap_usd is None else max(0.0, float(budget_cap_usd))
        self._fetch = fetch or (lambda route, allow: ai.api_get(route, allow, contract=True, how="lenient"))
        self.model = model
        self.retry_delay = max(0.0, float(retry_delay))
        self.step_cache: dict[str, dict] = {}
        self.calls = 0
        self.spent_usd = 0.0

    # -- helpers
    def cache_key(self, route: str) -> str:
        return json.dumps([canonical_route(route), self.allow_portfolio])

    def _step_cost(self, chars: int | None = None) -> float:
        pin, pout = _price_per_m(self.model)
        tin = STEP_IN_TOKENS if chars is None else min(chars, ai.TOOL_RESULT_CHARS) / 4
        return (tin * pin + STEP_OUT_TOKENS * pout) / 1e6

    def _fail(self, state: dict, step: dict, kind: str, error: str, attempts: int = 0, transient: bool = False):
        state["failed"][step["id"]] = {"id": step["id"], "route": step["route"], "block": step.get("block"),
                                       "required": bool(step.get("required")), "kind": kind, "error": str(error)[:300],
                                       "transient": transient, "attempts": attempts}

    # -- running
    def run(self, steps: list[dict], plan_state: dict | None = None) -> dict:
        state = plan_state or new_plan_state()
        for s in steps:
            if s["id"] not in state["steps"]:
                state["steps"][s["id"]] = dict(s)
                state["order"].append(s["id"])
        for s in steps:
            if s["id"] in state["completed"]:
                continue
            self.run_step(s, state)
        state["estimated_cost_usd"] = round(self.spent_usd, 6)
        return state

    def run_step(self, step: dict, state: dict) -> dict | None:
        sid, route = step["id"], step["route"]
        state["failed"].pop(sid, None)
        if state.get("cancelled") or admission.current_token().cancelled:
            state["cancelled"], state["stopped"] = True, "cancelled"
            self._fail(state, step, "cancelled", "cancelado / cancelled")
            return None
        key = self.cache_key(route)
        if key in self.step_cache:
            hit = self.step_cache[key]
            entry = {**hit, "id": sid, "block": step.get("block"), "capability_id": step.get("capability_id"),
                     "from_cache": True}
            state["completed"][sid] = entry
            state["cache_hits"] += 1
            return entry
        why = ai.route_allowed(route, {}, self.allow_portfolio)
        if why:
            self._fail(state, step, "permission", why)
            return None
        attempts = 0
        while True:
            if self.calls >= self.max_calls:
                state["stopped"] = "max_calls"
                self._fail(state, step, "max_calls", f"limite de {self.max_calls} chamadas / limit of {self.max_calls} calls",
                           attempts, transient=True)
                return None
            if self.budget_cap_usd is not None and self.spent_usd + self._step_cost() > self.budget_cap_usd:
                state["stopped"] = "budget"
                self._fail(state, step, "budget", f"teto de US$ {self.budget_cap_usd:g} / cap of US$ {self.budget_cap_usd:g}",
                           attempts, transient=True)
                return None
            if admission.current_token().cancelled:
                state["cancelled"], state["stopped"] = True, "cancelled"
                self._fail(state, step, "cancelled", "cancelado / cancelled", attempts)
                return None
            attempts += 1
            self.calls += 1
            state["calls"] = state.get("calls", 0) + 1
            t0 = time.monotonic()
            try:
                data = self._fetch(route, self.allow_portfolio)
            except admission.Cancelled as e:
                state["cancelled"], state["stopped"] = True, "cancelled"
                self._fail(state, step, "cancelled", e.reason, attempts)
                return None
            except Exception as e:  # noqa: BLE001 — one failing step never stops the run
                if _transient(e) and attempts <= self.max_retries:
                    if self.retry_delay:
                        time.sleep(self.retry_delay)
                    continue
                self._fail(state, step, _kind(e), f"{type(e).__name__}: {e}", attempts, transient=_transient(e))
                return None
            break
        try:
            chars = len(ai.compact(data))
        except Exception:  # noqa: BLE001
            chars = None
        self.spent_usd += self._step_cost(chars)
        meta = step_meta(data, route)
        facts, missing = extract_facts(sid, data, meta)
        entry = {"id": sid, "block": step.get("block"), "capability_id": step.get("capability_id"), "route": route,
                 "data": data, "meta": meta, "facts": facts, "missing": missing, "attempts": attempts,
                 "ms": int((time.monotonic() - t0) * 1000), "from_cache": False}
        self.step_cache[key] = {k: v for k, v in entry.items() if k not in ("id", "block", "capability_id")}
        state["completed"][sid] = entry
        return entry

    def retry_failed(self, plan_state: dict, *, reset_limits: bool = True) -> dict:
        """Re-run ONLY the failed steps (completed ones are kept as they are). reset_limits: the call counter starts
        again (the user asked for the retry); the budget already spent still counts."""
        if reset_limits:
            self.calls = 0
        plan_state["cancelled"], plan_state["stopped"] = False, None
        failed_ids = [sid for sid in plan_state["order"] if sid in plan_state["failed"]]
        for sid in failed_ids:
            self.run_step(plan_state["steps"][sid], plan_state)
        plan_state["estimated_cost_usd"] = round(self.spent_usd, 6)
        return plan_state


def retry_failed(plan_state: dict, executor: RecoverableExecutor) -> dict:
    return executor.retry_failed(plan_state)


# ------------------------------------------------------------------ block assembly

def _blocks(state: dict, names: list[str], labels: dict[str, dict]) -> dict:
    out = {}
    for b in names:
        ids = [sid for sid in state["order"] if state["steps"][sid].get("block") == b]
        done = [state["completed"][i] for i in ids if i in state["completed"]]
        failed = [state["failed"][i] for i in ids if i in state["failed"]]
        status = "ok" if ids and not failed else ("failed" if not done else "partial")
        if not ids:
            status = "not_run"
        out[b] = {"title": labels.get(b) or _t(b, b), "status": status, "steps": ids,
                  "facts": [f for e in done for f in e["facts"]],
                  "data": {e["id"]: e["data"] for e in done},
                  "sources": [{"route": e["route"], "asof": e["meta"]["asof"], "source": e["meta"]["source"],
                               "stale": e["meta"]["stale"], "partial": e["meta"]["partial"]} for e in done],
                  "errors": [{"step": f["id"], "kind": f["kind"], "error": f["error"]} for f in failed]}
    return out


def _uncertainties(state: dict, blocks: dict) -> list[dict]:
    out = []
    for f in state["failed"].values():
        out.append({"kind": "missing", "block": f.get("block"), "step": f["id"], "route": f["route"], "reason": f["kind"],
                    "detail": _t(f"Bloco sem dado ({f['kind']}): não entra como zero.",
                                 f"Block without data ({f['kind']}): it does not count as zero.")})
    for e in state["completed"].values():
        m = e["meta"]
        if m["partial"]:
            out.append({"kind": "partial", "block": e.get("block"), "step": e["id"], "route": e["route"],
                        "reason": m.get("partial_reason")})
        if m["stale"]:
            out.append({"kind": "stale", "block": e.get("block"), "step": e["id"], "route": e["route"],
                        "reason": m.get("stale_reason")})
        if not m["asof"]:
            out.append({"kind": "undated", "block": e.get("block"), "step": e["id"], "route": e["route"],
                        "reason": "sem data de referência / no as-of date"})
        for lbl in e.get("missing") or []:
            out.append({"kind": "missing_field", "block": e.get("block"), "step": e["id"], "route": e["route"],
                        "field": lbl, "reason": "campo ausente (não é zero) / missing field (not zero)"})
    return out


def _flow_allow(allow_portfolio: bool | None, executor: "RecoverableExecutor | None") -> bool:
    """The flow's boundary: the setting, narrowed by the argument and by a caller executor's own boundary."""
    allow = _allow(allow_portfolio)
    return allow and (executor is None or executor.allow_portfolio)


def _run(executor, steps, allow, plan_state):
    ex = executor or RecoverableExecutor(allow_portfolio=allow)
    if executor is not None and ex.allow_portfolio and not allow:
        # a caller-provided executor never widens the boundary of this flow: run with a narrowed twin sharing limits
        narrowed = RecoverableExecutor(allow_portfolio=False, max_calls=ex.max_calls, max_retries=ex.max_retries,
                                       budget_cap_usd=ex.budget_cap_usd, fetch=ex._fetch, model=ex.model)
        narrowed.calls, narrowed.spent_usd, narrowed.step_cache = ex.calls, ex.spent_usd, ex.step_cache  # keys carry allow
        state = narrowed.run(steps, plan_state)
        ex.calls, ex.spent_usd = narrowed.calls, narrowed.spent_usd
        return ex, state
    return ex, ex.run(steps, plan_state)


COMPANY_BLOCKS = ("profile", "financials", "peers", "valuation", "scores", "docs_news")
COMPANY_LABELS = {"profile": _t("Perfil", "Profile"), "financials": _t("Financeiro", "Financials"),
                  "peers": _t("Pares", "Peers"), "valuation": _t("Valuation", "Valuation"),
                  "scores": _t("Scores", "Scores"), "docs_news": _t("Documentos e notícias", "Filings and news")}


def company_analysis_blocks(ticker: str, *, allow_portfolio: bool | None = None,
                            executor: RecoverableExecutor | None = None, plan_state: dict | None = None) -> dict:
    """PBB-05: the company analysis, block by block; a failed block leaves the analysis partial, never empty."""
    t = str(ticker or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-^]{0,24}", t):
        raise ValueError("ticker inválido / invalid ticker")
    allow = _flow_allow(allow_portfolio, executor)
    steps = company_steps(t)
    ex, state = _run(executor, steps, allow, plan_state)
    blocks = _blocks(state, list(COMPANY_BLOCKS), COMPANY_LABELS)
    failed_blocks = [b for b, v in blocks.items() if v["status"] in ("failed", "partial")]
    uncert = _uncertainties(state, blocks)
    return {"flow": "company_analysis", "ticker": t, "allow_portfolio": ex.allow_portfolio, "blocks": blocks,
            "uncertainties": uncert, "partial": bool(failed_blocks or state["cancelled"]), "failed_blocks": failed_blocks,
            "cancelled": state["cancelled"], "stopped": state["stopped"], "plan_state": state,
            "workspace": {"name": f"{t} — análise / analysis"[:40], "layout": "auto",
                          "panels": [{"command": p["command"], "group": p["group"]}
                                     for p in expected_panels("company_analysis", t, allow)]},
            "rules": {"missing_is_not_zero": capabilities.MISSING_IS_NOT_ZERO}}


PERSONAL_NOTE = _t("Modo público: carteira, alertas, teses e listas pessoais não foram lidos. Para incluí-los, ative o "
                   "acesso à carteira em ASK → Ajustes.",
                   "Public mode: portfolio, alerts, theses and personal lists were not read. To include them, turn on "
                   "portfolio access in ASK → Settings.")


def _attention(state: dict) -> list[dict]:
    """Items needing attention from HOME + ARGOS results (personal mode only)."""
    items = []
    argos = (state["completed"].get("argos") or {}).get("data") or {}
    for th in argos.get("theses") or []:
        if th.get("level") in ("alert", "watch"):
            items.append({"kind": "thesis", "id": th.get("id"), "ticker": th.get("ticker"), "title": th.get("title"),
                          "level": th.get("level"), "signals": [s.get("id") for s in th.get("signals") or []],
                          "route": "/api/argos"})
    home = (state["completed"].get("home") or {}).get("data") or {}

    def sect(d, k):
        return d.get(k) if isinstance(d, dict) and isinstance(d.get(k), dict) else {}

    alerts = sect(home, "alerts")  # home.alerts_since: SALT triggers fired + ALRT filings first seen since the last visit
    for a in (alerts.get("triggers") or [])[:10]:
        if isinstance(a, dict):
            items.append({"kind": "alert", "ticker": a.get("ticker"), "message": a.get("message"), "at": a.get("at"),
                          "route": "/api/home"})
    for f in (alerts.get("filings") or [])[:10]:
        if isinstance(f, dict) and f.get("importance") == "high":
            items.append({"kind": "filing", "ticker": f.get("ticker"), "message": f.get("subject"),
                          "at": f.get("delivered"), "route": "/api/home"})
    cal = sect(home, "calendar")  # home.calendar: econ (today's events) + earnings (watch list and holdings)
    for c in (sect(cal, "earnings").get("items") or [])[:10]:
        if isinstance(c, dict):
            items.append({"kind": "earnings", "ticker": c.get("ticker"), "date": c.get("date"), "held": c.get("held"),
                          "route": "/api/home"})
    for c in (sect(cal, "econ").get("items") or [])[:10]:
        if isinstance(c, dict) and (c.get("importance") or 0) >= 3:
            items.append({"kind": "economic_event", "title": c.get("title"), "country": c.get("country"),
                          "at": c.get("at"), "route": "/api/home"})
    return items


def start_of_day_blocks(*, allow_portfolio: bool | None = None, tickers: list[str] | None = None,
                        executor: RecoverableExecutor | None = None, plan_state: dict | None = None) -> dict:
    """PBB-06: with the opt-in, HOME + ARGOS + markets; without it, ONLY public routes (never /api/home, /api/argos,
    /api/ledger, watch lists or theses) and personal_mode False with the note."""
    allow = _flow_allow(allow_portfolio, executor)
    tks = [t for t in (str(x or "").strip().upper() for x in tickers or []) if re.fullmatch(r"[A-Z0-9][A-Z0-9.\-^]{0,24}", t)]
    steps = start_of_day_steps(allow, tks)
    ex, state = _run(executor, steps, allow, plan_state)
    names = list(dict.fromkeys(s["block"] for s in steps))
    labels = {"portfolio": _t("Carteira e alertas", "Portfolio and alerts"), "theses": _t("Teses", "Theses"),
              "markets": _t("Mercados", "Markets"), "calendar": _t("Agenda", "Calendar"), "news": _t("Notícias", "News")}
    blocks = _blocks(state, names, labels)
    out = {"flow": "start_of_day", "personal_mode": allow, "allow_portfolio": allow, "blocks": blocks,
           "attention": _attention(state) if allow else [], "uncertainties": _uncertainties(state, blocks),
           "partial": bool(state["failed"]), "failed_blocks": [b for b, v in blocks.items() if v["status"] != "ok"],
           "cancelled": state["cancelled"], "stopped": state["stopped"], "plan_state": state,
           "workspace": {"name": "Início do dia / Start of day", "layout": "auto",
                         "panels": [{"command": p["command"], "group": p["group"]}
                                    for p in expected_panels("start_of_day", None, allow)]}}
    if not allow:
        out["note"] = PERSONAL_NOTE
    return out


def verify_followup_route(route: str, *, allow_portfolio: bool, executor: RecoverableExecutor | None = None) -> dict:
    """A follow-up fact check under the SAME boundary as the run it follows: allow_portfolio=False (a public-mode run)
    stays False even when the setting is on, so verifying a fact never reads personal data implicitly. With an
    executor (whose own boundary is narrowed the same way) the allowed route is also fetched."""
    allow = _flow_allow(bool(allow_portfolio), executor)
    why = ai.route_allowed(str(route or ""), {}, allow)
    out = {"route": route, "allow_portfolio": allow, "allowed": why is None, "reason": why}
    if why is None and executor is not None:
        step = _step("verify", "verify", None, route, "Verificação", "Verification")
        ex, state = _run(executor, [step], allow, None)
        e = state["completed"].get("verify")
        out.update(result=e, error=state["failed"].get("verify"))
    return out


THESIS_LABELS = {"thesis": _t("Tese", "Thesis"), "signals": _t("Sinais", "Signals"), "ai": _t("IA", "AI"),
                 "decisions": _t("Decisões", "Decisions"), "evidence": _t("Evidência textual", "Textual evidence")}


def _text_items(data, route: str, kind: str, limit: int = 12) -> list[dict]:
    d = data if isinstance(data, dict) else {}
    rows = next((d[k] for k in ("items", "filings", "docs", "news") if isinstance(d.get(k), list)), [])
    out = []
    for r in rows[:limit]:
        if not isinstance(r, dict):
            continue
        title = r.get("title") or r.get("subject") or r.get("headline") or r.get("category")
        if not title:
            continue
        out.append({"kind": kind, "title": str(title)[:300],
                    "date": str(r.get("date") or r.get("time") or r.get("delivered") or r.get("published") or "")[:25] or None,
                    "url": r.get("link") or r.get("url"), "source": r.get("src") or r.get("source") or r.get("publisher"),
                    "route": route})
    return out


def thesis_review_blocks(thesis_id: int, *, allow_portfolio: bool | None = None,
                         executor: RecoverableExecutor | None = None, plan_state: dict | None = None) -> dict:
    """PBB-07: the three parts kept apart — calculable_invalidation (deterministic, thesis.build_calculable_invalidation),
    textual_evidence (filings, news, the user's own invalidation text; with sources) and ai_interpretation (the stored
    ARGOS AI check, labelled; never mixed into the other two). Changing the thesis needs thesis.apply_review(...,
    confirm=True): requires_confirmation is always True. Without the opt-in nothing personal is read."""
    from . import thesis as thesis_mod
    try:
        tid = int(thesis_id)
    except (TypeError, ValueError):
        raise ValueError("id da tese inválido / invalid thesis id") from None
    allow = _flow_allow(allow_portfolio, executor)
    base = {"flow": "thesis_review", "thesis_id": tid, "allow_portfolio": allow, "requires_portfolio": True,
            "requires_confirmation": True}
    if not allow:
        return {**base, "blocked": True, "personal_mode": False, "blocks": {}, "calculable_invalidation": None,
                "textual_evidence": [], "ai_interpretation": None, "partial": True, "failed_blocks": [],
                "note": _t("Revisar uma tese lê dados pessoais (tese, decisões, checagens): ative o acesso à carteira "
                           "em ASK → Ajustes.", "Reviewing a thesis reads personal data (thesis, decisions, checks): "
                           "turn on portfolio access in ASK → Settings.")}
    ex, state = _run(executor, thesis_steps(tid), allow, plan_state)
    card = (state["completed"].get("tese") or {}).get("data")
    ticker = card.get("ticker") if isinstance(card, dict) else None
    if ticker:
        ex, state = _run(ex, thesis_evidence_steps(ticker), allow, state)
    blocks = _blocks(state, ["thesis", "signals", "ai", "decisions", "evidence"], THESIS_LABELS)
    calc = None
    if isinstance(card, dict):
        argos = (state["completed"].get("argos_signals") or {}).get("data") or {}
        row = next((r for r in argos.get("theses") or [] if isinstance(r, dict) and r.get("id") == tid), None)
        calc = thesis_mod.build_calculable_invalidation(card, None, (row or {}).get("signals"))
    textual: list[dict] = []
    if isinstance(card, dict) and card.get("inval_text"):
        textual.append({"kind": "user_condition", "title": card["inval_text"], "date": card.get("updated_at"),
                        "url": None, "source": "TESE", "route": f"/api/tese/{tid}"})
    for sid, kind in (("docs", "filing"), ("news", "news")):
        e = state["completed"].get(sid)
        if e:
            textual += _text_items(e["data"], e["route"], kind)
    chk = ((state["completed"].get("argos_check") or {}).get("data") or {}).get("check")
    ai_part = None
    if isinstance(chk, dict):
        ai_part = {"label": thesis_mod.AI_LABEL, "source": "ARGOS", "route": f"/api/argos/{tid}", "at": chk.get("at"),
                   "outdated": chk.get("outdated"), "model": chk.get("model"),
                   "content": {k: chk.get(k) for k in ("status", "invalidation_met", "summary", "points_for",
                                                       "points_against", "unknowns", "next_check") if k in chk}}
    sources = [{"route": e["route"], "asof": e["meta"]["asof"], "source": e["meta"]["source"]}
               for e in state["completed"].values()]
    return {**base, "blocked": False, "personal_mode": True, "ticker": ticker, "blocks": blocks,
            "calculable_invalidation": calc, "textual_evidence": textual, "ai_interpretation": ai_part,
            "sources": sources, "uncertainties": _uncertainties(state, blocks),
            "partial": bool(state["failed"]) or state["cancelled"],
            "failed_blocks": [b for b, v in blocks.items() if v["status"] in ("failed", "partial")],
            "cancelled": state["cancelled"], "stopped": state["stopped"], "plan_state": state,
            "save_route": f"/api/tese/{tid}/review", "apply_route_template": f"/api/tese/{tid}/review/{{review_id}}/apply",
            "workspace": {"name": f"Tese #{tid}", "layout": "auto",
                          "panels": [{"command": p["command"], "group": p["group"]}
                                     for p in expected_panels("thesis_review", ticker, allow)]}}
