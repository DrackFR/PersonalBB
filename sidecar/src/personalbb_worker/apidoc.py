"""API: reference of the worker's own local HTTP API, introspected at run time.

Routes come from app.ROUTES_GET / app.ROUTES_POST (every feature module adds its own) plus the POST routes
handled inline in app.Handler.do_POST. For each: method, regex, a readable path template whose parameters are
named after the handler's arguments, the handler and its docstring (for a lambda, the expression it runs and
the docstring of the function it calls), and the query/body fields read in the handler's source — inferred from
the code: `q.get("x")`, `q["x"]`, `helper(q, "x", …)` and, two levels deep, the helpers the handler passes `q` /
`body` to; a "q: name= description; …" paragraph in the docstring documents the query fields.
Handlers without a docstring (most Etapa 2–4 routes) get a bilingual summary and parameter notes from ROUTE_DOCS
(end of this module), so every route added in Etapas 2–5 shows what it does and what it reads; `coverage` lists what is
still undocumented. Etapa 5 modules document themselves through their handlers' docstrings.
"""

import inspect
import re
import sys

from . import __version__, config

EXAMPLE = {"ticker": "PETR4", "sid": "SGS:432", "region": "BR", "cid": "brapi", "pid": "1", "sha": "0" * 64, "kind": "html",
           "fmt": "json", "name": "x", "symbol": "PETR4", "scope": "D", "icao24": "e40087", "mmsi": "710000000",
           "conv_id": "0123456789abcdef", "panel_id": "0123456789abcdef", "draft_id": "89abcdef01234567",
           "note_id": "0123456789abcdef", "report_id": "0123456789abcdef",
           "column_id": "0123456789abcdef", "schedule_id": "0123456789abcdef", "debate_id": "0123456789abcdef",
           "pair": "USDBRL", "ccy": "BRL", "nid": "banks", "fid": "fed_press", "key": "0123456789abcdef0123"}


def _split_groups(pattern: str) -> list[tuple[int, int, str]]:
    """(start, end, body) of each capturing group in a regex (escapes and [...] classes respected)."""
    out, stack, i, n = [], [], 0, len(pattern)
    in_class = False
    while i < n:
        c = pattern[i]
        if c == "\\":
            i += 2
            continue
        if in_class:
            in_class = c != "]"
        elif c == "[":
            in_class = True
        elif c == "(":
            stack.append((i, pattern.startswith("(?", i)))
        elif c == ")" and stack:
            start, non_capturing = stack.pop()
            if not non_capturing and not stack:
                out.append((start, i + 1, pattern[start + 1:i]))
        i += 1
    return out


def _fits(body: str, sample: str) -> bool:
    try:
        return re.fullmatch(body, sample) is not None
    except re.error:
        return False


def template(pattern: str, names: list[str]) -> tuple[str, str]:
    """('^/api/fin/([A-Za-z0-9.\\-]+)$', ['ticker']) -> ('/api/fin/{ticker}', '/api/fin/PETR4')."""
    p = pattern[1:] if pattern.startswith("^") else pattern
    p = p[:-1] if p.endswith("$") else p
    groups = _split_groups(p)
    tpl, ex, last = [], [], 0
    for k, (a, b, body) in enumerate(groups):
        name = names[k] if k < len(names) else f"p{k + 1}"
        lit = re.sub(r"\\(.)", r"\1", p[last:a])
        alt = body.split("|")[0] if re.fullmatch(r"[\w.|-]+", body) else None  # literal choice like (comunicado|ata)
        sample = next((s for s in (EXAMPLE.get(name), alt, "PETR4", "HGLG11", "SOJA", "1", "x", "a1", "00000000000191") if s and _fits(body, s)), name)
        tpl += [lit, "{" + name + "}"]
        ex += [lit, sample]
        last = b
    tail = re.sub(r"\\(.)", r"\1", p[last:])
    return "".join(tpl) + tail, "".join(ex) + tail


def _lambda_expr(fn) -> str | None:
    try:
        src = inspect.getsource(fn)
    except (OSError, TypeError):
        return None
    m = re.search(r"lambda\b[^:]*:\s*", src)
    if not m:
        return None
    expr, depth = [], 0
    for ch in src[m.end():]:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth < 0:
                break
        elif ch in ",\n" and depth == 0:
            break
        expr.append(ch)
    return "".join(expr).strip() or None


def _resolve(fn, dotted: str):
    obj = getattr(fn, "__globals__", {}).get(dotted.split(".")[0])
    for part in dotted.split(".")[1:]:
        obj = getattr(obj, part, None)
    return obj if callable(obj) else None


def _fields(src: str, var: str) -> list[str]:
    found = (re.findall(rf'\b{var}\.get\(\s*["\']([A-Za-z_][\w]*)["\']', src)
             + re.findall(rf'\b{var}\[["\']([A-Za-z_][\w]*)["\']\]', src)
             + re.findall(rf'\b[A-Za-z_][\w.]*\(\s*{var}\s*,\s*["\']([A-Za-z_][\w]*)["\']', src))  # _int(q, "years", …)
    return list(dict.fromkeys(found))


_NOT_HELPERS = {"dict", "list", "len", "str", "int", "float", "bool", "isinstance", "print", "sorted", "set", "tuple",
                "any", "all", "json.dumps"}


def _helper_fields(fn, src: str, var: str, depth: int = 2, seen: set | None = None) -> list[str]:
    """Fields read by the helpers the handler passes `var` to as their first argument (two levels deep)."""
    seen = seen if seen is not None else {id(fn)}
    out: list[str] = []
    for name in dict.fromkeys(re.findall(rf'\b([A-Za-z_][\w.]*)\(\s*{var}\s*[,)]', src)):
        if name in _NOT_HELPERS or name.endswith(".get"):
            continue
        h = _resolve(fn, name)
        if h is None or id(h) in seen:
            continue
        seen.add(id(h))
        try:
            hsrc = inspect.getsource(h)
            first = next(iter(inspect.signature(h).parameters), None)
        except (OSError, TypeError, ValueError):
            continue
        if not first:
            continue
        out += _fields(hsrc, first)
        if depth > 1:
            out += _helper_fields(h, hsrc, first, depth - 1, seen)
    return list(dict.fromkeys(out))


def _doc_params(doc: str | None, var: str = "q") -> dict[str, str]:
    """{name: description} from a docstring paragraph "q: name= description; other= …" (or "body: …")."""
    out: dict[str, str] = {}
    for para in (doc or "").split("\n\n"):
        para = " ".join(para.split())
        m = re.match(rf"(?:.*?\s)?{var}:\s+(?=[A-Za-z_]\w*=)", para)
        if not m:
            continue
        parts = re.split(r"(?:^|[;,]\s*)([A-Za-z_]\w*)=\s*", para[m.end():])
        for k in range(1, len(parts) - 1, 2):
            out.setdefault(parts[k], parts[k + 1].strip().rstrip(".;"))
    return out


def _first_para(doc: str | None) -> str | None:
    return doc.strip().split("\n\n", 1)[0].replace("\n", " ") if doc else None


def describe(method: str, pattern: str, fn, origin: str = "routes") -> dict:
    try:
        params = list(inspect.signature(fn).parameters)
    except (TypeError, ValueError):
        params = []
    path_names = params[1:] if method == "GET" or origin == "routes" else params
    tpl, example = template(pattern, path_names)
    module = (getattr(fn, "__module__", "") or "").rsplit(".", 1)[-1]
    is_lambda = getattr(fn, "__name__", "") == "<lambda>"
    expr = _lambda_expr(fn) if is_lambda else None
    target = None
    if expr and (m := re.match(r"([A-Za-z_][\w.]*)\(", expr)):
        target = _resolve(fn, m.group(1))
    doc = inspect.getdoc(target if is_lambda else fn) if (target or not is_lambda) else None
    try:
        src = expr if is_lambda else inspect.getsource(fn)
    except (OSError, TypeError):
        src = ""
    var = "q" if method == "GET" else "body"
    first = var if is_lambda or not params else params[0]
    fields = _fields(src or "", first) + _helper_fields(fn, src or "", first)
    return _documented({"method": method, "pattern": pattern, "path": tpl, "example_path": example, "path_params": path_names,
                        "query": list(dict.fromkeys(fields)) if method == "GET" else [],
                        "body": list(dict.fromkeys(fields)) if method == "POST" else [],
                        "module": module, "handler": "<lambda>" if is_lambda else getattr(fn, "__qualname__", str(fn)),
                        "calls": expr, "doc": doc, "summary": _first_para(doc), "origin": origin})


def _documented(it: dict) -> dict:
    """Summary, parameter notes and the doc text: the handler's docstring first, ROUTE_DOCS for what it lacks."""
    var = "q" if it["method"] == "GET" else "body"
    names = it["query"] if it["method"] == "GET" else it["body"]
    pdoc = _doc_params(it["doc"], var)
    meta = ROUTE_DOCS.get(f"{it['method']} {it['path']}")
    own = it["summary"]
    if own and re.match(r"(q|body):\s", own):  # a docstring that only lists the parameters
        own = None
    summary = own or (meta[0] if meta else None)
    extra = {k: v for k, v in (meta[1] if meta else {}).items() if k not in pdoc}
    for k in list(pdoc) + list(extra):
        if k not in names:
            names.append(k)
    parts = ([summary] if summary and not own else []) + ([it["doc"]] if it["doc"] else []) + \
        ([f"{var}: " + "; ".join(f"{k}= {v}" for k, v in extra.items())] if extra else [])
    it.update(summary=summary, doc="\n\n".join(parts) or None, params_doc={**pdoc, **extra},
              doc_source="docstring" if own else "apidoc" if summary else None)
    return it


def _inline_posts(app) -> list[dict]:
    """POST routes matched directly in Handler.do_POST (not in ROUTES_POST)."""
    try:
        src = inspect.getsource(app.Handler.do_POST)
    except (OSError, TypeError):
        return []
    out = []
    for m in re.finditer(r'if path == "([^"]+)":\s*\n\s*return self\._run\(lambda: ([^\n]+)\)\s*\n', src):
        out.append((re.escape(m.group(1)).join("^$"), m.group(2)))
    for m in re.finditer(r're\.match\(r"([^"]+)", path\)\s*\n\s*if m:\s*\n\s*return self\._run\(lambda: ([^\n]+)\)\s*\n', src):
        out.append((m.group(1), m.group(2)))
    items = []
    for pattern, expr in out:
        expr = expr.strip()
        tpl, example = template(pattern, ["id"])
        target = None
        if mm := re.match(r"([A-Za-z_][\w.]*)\(", expr):
            obj = sys.modules.get(app.__name__)
            for part in mm.group(1).split("."):
                obj = getattr(obj, part, None)
            target = obj if callable(obj) else None
        doc = inspect.getdoc(target) if target else None
        items.append(_documented({"method": "POST", "pattern": pattern, "path": tpl, "example_path": example,
                                  "path_params": ["id"] if "(" in pattern else [],
                                  "query": [], "body": ["(arquivo binário / raw file body)"] if "import" in pattern else [],
                                  "module": "app", "handler": "Handler.do_POST", "calls": expr, "doc": doc,
                                  "summary": _first_para(doc), "origin": "inline"}))
    return items


def routes() -> dict:
    from . import app  # lazy: app imports this module's siblings
    items = [describe("GET", p, fn) for p, fn in app.ROUTES_GET] + _inline_posts(app) + [describe("POST", p, fn) for p, fn in app.ROUTES_POST]
    modules = {}
    for it in items:
        mod = sys.modules.get(f"personalbb_worker.{it['module']}") or sys.modules.get(f"personalbb_worker.sources.{it['module']}")
        modules.setdefault(it["module"], _first_para(getattr(mod, "__doc__", None)))
    origins = sorted(getattr(app, "ALLOWED_ORIGINS", []))
    undocumented = [f"{it['method']} {it['path']}" for it in items if not it["summary"]]
    return {
        "version": __version__, "base_url": f"http://{config.HOST}:{config.PORT}", "count": len(items), "routes": items,
        "coverage": {"documented": len(items) - len(undocumented), "total": len(items), "undocumented": undocumented},
        "modules": [{"name": k, "doc": v} for k, v in sorted(modules.items())],
        "allowed_origins": origins,
        "security": {
            "bind": config.HOST,
            "auth": "nenhuma — qualquer processo local pode chamar a API / none — any local process can call the API",
            "get": ("GET não confere a origem; páginas de outros sites conseguem disparar um GET mas não ler a resposta "
                    "(CORS só é concedido às origens permitidas). / GET does not check the origin; pages on other sites can "
                    "fire a GET but cannot read the response (CORS is only granted to the allowed origins)."),
            "post": ("POST com cabeçalho Origin fora da lista recebe 403; sem Origin (curl, Python, scripts locais) é aceito. "
                     "/ A POST whose Origin header is not in the list gets 403; without Origin (curl, Python, local scripts) it is accepted."),
            "host": ("Cabeçalho Host diferente de 127.0.0.1, localhost ou ::1 recebe 403 (proteção contra DNS rebinding). "
                     "/ A Host header other than 127.0.0.1, localhost or ::1 gets 403 (DNS-rebinding protection)."),
            "secrets": ("Chaves de conectores nunca saem pela API: SOURCES informa só presença e origem. "
                        "/ Connector keys never leave through the API: SOURCES reports presence and origin only."),
        },
        "errors": {"400": "parâmetro inválido / invalid parameter (ValueError, KeyError, LookupError)",
                   "403": "origem não permitida (POST) / origin not allowed (POST)", "404": "rota inexistente / no such route",
                   "500": "erro interno / internal error", "502": "falha na fonte externa / upstream source failed",
                   "shape": '{"error": "...", "source"?: "...", "status"?: 429}'},
    }


def audit(modules) -> list[dict]:
    """Routes of feature modules (wired into app or not) without a summary: [{module, method, path, handler, query,
    body}] — for checking new modules before they are wired."""
    out = []
    for mod in modules:
        for method, lst in (("GET", getattr(mod, "ROUTES_GET", [])), ("POST", getattr(mod, "ROUTES_POST", []))):
            for p, fn in lst:
                it = describe(method, p, fn)
                if not it["summary"]:
                    out.append({"module": mod.__name__.rsplit(".", 1)[-1], "method": method, "path": it["path"],
                                "handler": it["handler"], "query": it["query"], "body": it["body"]})
    return out


def h_routes(q):
    """Every route of this local API with its handler, docstring and inferred parameters (this page)."""
    return routes()


ROUTES_GET = [(r"^/api/_routes$", h_routes)]
ROUTES_POST: list = []


# ---------------------------------------------------------------- route notes for handlers without a docstring
# "METHOD /path/{template}": (summary "pt / en", {query or body field: "pt / en"}). A docstring in the handler always
# wins; these fill what it lacks (Etapas 2–4 routes; Etapa 5 modules carry their own docstrings).

_YEARS = "janela em anos / window in years"
_REFRESH = "1 ignora o cache / 1 bypasses the cache"
ROUTE_DOCS: dict[str, tuple[str, dict[str, str]]] = {
    # Etapa 2 — charts: drawings, paper trading, drawn alerts (SALT)
    "GET /api/drawings/{ticker}": (
        "Desenhos do CHART salvos para o ativo / Saved CHART drawings for the security",
        {"scope": "D (diário/semanal/mensal, padrão) ou I (intradiário) / D (daily/weekly/monthly, default) or I (intraday)"}),
    "POST /api/drawings/{ticker}": (
        "Grava (substitui) os desenhos do CHART do ativo; lista vazia apaga / Saves (replaces) the security's CHART "
        "drawings; an empty list deletes them",
        {"scope": "D, I ou D:<CAMPO> / D, I or D:<FIELD>", "items": "[{id, type, p: [{t, v}] (1–3 pontos / points), color, text, w, dash, sd, fill, ext}]"}),
    "GET /api/paper": (
        "Paper trading: sem ticker, o resumo das posições simuladas; com ticker, ordens, posição e P&L ao último preço "
        "(atrasado) / Paper trading: without a ticker, the summary of the simulated positions; with one, its orders, "
        "position and P&L at the (delayed) last price",
        {"ticker": "ativo / security"}),
    "GET /api/salt": (
        "SALT: disparos recentes dos alertas de preço (inclusive os desenhados no CHART) / SALT: recent price-alert "
        "firings (CHART-drawn alerts included)",
        {"days": "dias para trás (padrão 14) / days back (default 14)", "limit": "máximo de linhas (padrão 300) / max rows (default 300)",
         "unacked": "1 = só os não reconhecidos / 1 = unacknowledged only"}),
    "POST /api/salt/ack": ("SALT: marca disparos como reconhecidos / SALT: acknowledges firings", {"ids": "[id, …]"}),
    # Etapa 3 — quant phase 1
    "GET /api/garch/{ticker}": (
        "GARCH(1,1) por quase-máxima verossimilhança gaussiana dos retornos log diários: vol condicional, σ∞, meia-vida, "
        "previsão 1–30 pregões, percentil e vol realizada / GARCH(1,1) by Gaussian QMLE on daily log returns: "
        "conditional vol, σ∞, half-life, 1–30 session forecast, percentile and realised vol",
        {"years": f"{_YEARS} 1–30 (padrão / default 10)"}),
    "GET /api/vols/{ticker}": (
        "VOLS (Vol State): Calmo / Transição / Estresse pela vol GARCH contra os percentis 50/85 da própria história, "
        "dispersão de fase, matriz de transição e linha do tempo / VOLS: Calm / Transition / Stress from the GARCH vol "
        "vs its own 50th/85th percentiles, phase space, transition matrix and timeline",
        {"years": f"{_YEARS} 1–30 (padrão / default 10)"}),
    "GET /api/regm/{ticker}": (
        "REGM: regimes HMM gaussianos (alta, lateral, baixa, crash) dos retornos diários ou semanais — estados, "
        "probabilidades filtradas, durações e transições (ajuste na amostra toda) / REGM: Gaussian HMM regimes (bull, "
        "sideways, bear, crash) of daily or weekly returns — states, filtered probabilities, durations and transitions "
        "(full-sample fit)",
        {"years": f"{_YEARS} 1–30 (padrão / default 10)", "k": "estados 2–5 (padrão 4) / states 2–5 (default 4)",
         "freq": "D (padrão / default) | W"}),
    "GET /api/curve/br/analytics": (
        "CURVE BR: regime da curva DI (inclinação, achatamento, paralelo, barriga), PU, DV01 e risco por vértice, modelo "
        "/ CURVE BR: DI curve regime (slope, flattening, parallel, belly), PU, DV01 and risk by vertex, model",
        {"refresh": _REFRESH}),
    "GET /api/quotes": (
        "Tabela de cotações multiativos (FX, ETFs, commodities, índices): último, variações e fonte por id / Multi-asset "
        "quote table (FX, ETFs, commodities, indices): last, changes and source per id",
        {"ids": "ids separados por vírgula (até 40); vazio = seções padrão / comma-separated ids (up to 40); empty = default sections",
         "defaults": "1 = só as seções padrão, sem cotar / 1 = default sections only, no quotes"}),
    "GET /api/ai/status": (
        "ASK: configurações, modelos, presença da chave (nunca o valor), uso/custo do dia por recurso e a política de "
        "custo (teto, gasto, reservado agora, limites por chamada, data da tabela de preços) / ASK: settings, "
        "models, key presence (never the value), today's usage/cost by feature and the cost policy (ceiling, spent, "
        "reserved now, per-call limits, price-table date)", {}),
    "GET /api/ai/conv": ("ASK: as 50 conversas mais recentes / ASK: the 50 most recent conversations", {}),
    "GET /api/ai/conv/{conv_id}": ("ASK: uma conversa com a transcrição / ASK: one conversation with its transcript", {}),
    "POST /api/ai/settings": (
        "ASK: grava as configurações (modelo, esforço, teto de custo diário, limites por chamada e por pergunta…) / "
        "ASK: saves the settings (model, effort, daily cost ceiling, per-call and per-question limits…)", {}),
    "POST /api/ai/conv/{conv_id}/delete": ("ASK: apaga uma conversa / ASK: deletes a conversation", {}),
    "POST /api/ai/consent": (
        "ASK: registra (accept: true) ou retira (accept: false) o consentimento para enviar dados à Anthropic; sem ele "
        "nenhuma chamada de modelo é feita / ASK: records (accept: true) or withdraws (accept: false) consent to send "
        "data to Anthropic; without it no model call is made", {}),
    # Etapa 4 — portfolio, macro, risk
    "GET /api/cycl": (
        "CYCL: quadrante do ciclo (Recuperação, Expansão, Desaceleração, Recessão) por país — CLI da OCDE (FRED) e "
        "IBC-Br (BCB) — com o caminho recente / CYCL: business-cycle quadrant (Recovery, Expansion, Slowdown, "
        "Contraction) by country — OECD CLI (FRED) and IBC-Br (BCB) — with the recent path",
        {"trail": "meses de caminho 1–36 (padrão 12) / months of path 1–36 (default 12)"}),
    "GET /api/infl": (
        "INFL: IPCA por grupos, núcleos e difusão (BCB SGS), expectativas e CPI dos EUA / INFL: IPCA by group, cores and "
        "diffusion (BCB SGS), expectations and US CPI",
        {"months": "janela 12–60 meses (padrão 24) / window 12–60 months (default 24)"}),
    "GET /api/credit": (
        "CRED: spreads de crédito HY/IG (OAS ICE BofA via FRED) e de debêntures × DI, com percentis, z e histórico / "
        "CRED: HY/IG credit spreads (ICE BofA OAS via FRED) and debentures vs DI, with percentiles, z and history", {}),
    "GET /api/usdmon": (
        "USD: monitor do dólar — DXY, PTAX, cupom cambial (DDI) e fluxo cambial (BCB) / USD: dollar monitor — DXY, PTAX, "
        "FX coupon (DDI) and FX flow (BCB)", {}),
    "GET /api/curve/{region}": (
        "CURVE: curva de juros BR (DI/ETTJ), US (Treasuries) ou EU por vértice / CURVE: BR (DI/ETTJ), US (Treasuries) or "
        "EU yield curve by tenor", {"issuers": "EU: emissores (lista) / EU: issuers (list)"}),
    "GET /api/yields": (
        "YIELDS: tabela de juros soberanos por país e vértice com variações / YIELDS: sovereign yields by country and "
        "tenor with changes", {}),
    "GET /api/yields/spreads": (
        "Spreads da curva dos Treasuries (2s10s, 3m10y) e juros reais (TIPS), com histórico, percentil e z / Treasury "
        "curve spreads (2s10s, 3m10y) and real yields (TIPS), with history, percentile and z", {}),
    "GET /api/liq/market": (
        "LIQ: totais oficiais da B3 (Boletim Diário): volume financeiro médio por mês, últimos pregões e médias "
        "dia/mês/ano / LIQ: B3 official totals (daily bulletin): average traded value by month, latest sessions and "
        "day/month/year averages", {"refresh": _REFRESH}),
    "GET /api/liq/global": (
        "LIQ: liquidez global — balanço do Fed, RRP, TGA, liquidez líquida, M2 dos EUA e M2/M4 do Brasil / LIQ: global "
        "liquidity — Fed balance sheet, RRP, TGA, net liquidity, US M2 and Brazil M2/M4",
        {"years": f"{_YEARS} 1–30 (padrão / default 10)"}),
    "GET /api/liq/stock/{ticker}": (
        "LIQ: volume financeiro diário do ativo, ADTV 20/60, percentil do ADTV20 e volume relativo / LIQ: the security's "
        "daily traded value, ADTV 20/60, ADTV20 percentile and relative volume",
        {"years": f"{_YEARS} 1–20 (padrão / default 2)"}),
    "GET /api/liq/holdings": (
        "LIQ: dias para liquidar cada posição do LEDGER (ou de uma lista) e perfil de liquidação / LIQ: days to liquidate "
        "each LEDGER position (or a typed list) and the liquidation profile",
        {"part": "fração do ADTV20 vendida por pregão 0,01–1 (padrão 0,2) / share of ADTV20 sold per session "
                 "0.01–1 (default 0.2)"}),
    "GET /api/flow": (
        "FLOW: participação dos investidores na B3 (Boletim Diário; saldo por tipo, estrangeiro) e fluxo cambial "
        "contratado (BCB SGS 13961/13967/13970) / FLOW: investor participation on B3 (daily bulletin; net by type, "
        "foreign) and contracted FX flow (BCB SGS 13961/13967/13970)", {"refresh": _REFRESH}),
    "GET /api/vcon/{ticker}": (
        "VCON: cones de volatilidade realizada (mínimo, percentis, máximo e atual por janela) com a vol implícita das "
        "opções quando houver / VCON: realised-volatility cones (min, percentiles, max and current per window) with the "
        "options' implied vol when available; estimadores por amplitude e comparação / range-based estimators and "
        "comparison", {"years": f"{_YEARS} 1–20 (padrão / default 5)",
                       "est": "cc (padrão / default) | parkinson | gk | rs | yz",
                       "ht": "1 = Hodges–Tompkins (só cc / cc only)",
                       "rv": "janela da série comparativa / comparison-series window 10|21|42|63|126|252 (21)"}),
    "GET /api/mstats": (
        "SDIAG: diagnóstico estatístico de uma série — distribuição, normalidade (Jarque–Bera, D'Agostino), caudas "
        "(VaR/ES, Hill), autocorrelação (Ljung–Box de x e x²), Hurst (R/S, DFA) e razão de variâncias / SDIAG: "
        "statistical diagnostics of a series — distribution, normality, tails, autocorrelation, Hurst, variance ratio",
        {"id": "ativo ou id do SERIES / security or SERIES id (PETR4, SGS:433)",
         "expr": "expressão do CALC / CALC expression (YOY(SGS:433))",
         "tr": "RET | PCT | DIFF | LEVEL | AUTO (padrão: RET para ativos, AUTO para séries / default: RET for "
               "securities, AUTO for series)",
         "years": f"{_YEARS} 1–40 (padrão / default 5 | 15)", "k": "k do Hill ≥ 5 / Hill k ≥ 5 (padrão 5% de n)"}),
    "GET /api/rmap": (
        "RMAP: mapa de regimes HMM de vários ativos (cesta padrão ou tickers) ao longo do período / RMAP: HMM regime map "
        "of several assets (default basket or tickers) over the span",
        {"tickers": "lista separada por vírgula (até 24); vazio = cesta padrão / comma list (up to 24); empty = default basket",
         "years": f"{_YEARS} 1–30 (padrão / default 10)", "k": "estados 2–5 (padrão 4) / states 2–5 (default 4)",
         "freq": "D (padrão / default) | W", "span": "3M | 6M | 12M (padrão / default) | 24M | 60M"}),
    "GET /api/expo": (
        "EXPO: exposição da carteira do LEDGER por setor, moeda, classe de ativo, beta de mercado e, sob pedido, fatores "
        "e regime / estado de vol / EXPO: LEDGER portfolio exposure by sector, currency, asset class, market beta and, "
        "on request, factors and regime / vol state",
        {"factors": "1 = inclui exposições a fatores (painel do FACT) / 1 = include factor exposures (FACT panel)",
         "states": "1 = inclui regime HMM e estado de vol por posição / 1 = include HMM regime and vol state per holding"}),
    "GET /api/scen": (
        "SCEN: choques em Ibovespa, dólar, DI 1 ano, Brent e S&P 500 → P&L estimado da carteira do LEDGER pelos betas "
        "dos fatores / SCEN: shocks to Ibovespa, USD, 1-year DI, Brent and S&P 500 → estimated LEDGER P&L through factor betas",
        {"window": "1Y | 2Y (padrão / default) | 3Y", "freq": "D | W (padrão / default)",
         "factors": "IBOV,USD,DI,BRENT,SPX (padrão: todos / default: all)", "ibov": "choque em % / shock in %",
         "usd": "choque em % / shock in %", "di": "choque em pontos-base / shock in basis points",
         "brent": "choque em % / shock in %", "spx": "choque em % / shock in %"}),
    "GET /api/rrg": (
        "RRG: gráfico de rotação relativa (RS-Ratio × RS-Momentum) dos ativos contra um índice, com cauda / RRG: "
        "relative rotation graph (RS-Ratio × RS-Momentum) of the securities against a benchmark, with tails",
        {"tickers": "lista separada por vírgula (até 30) / comma list (up to 30)", "bench": "índice (padrão ^BVSP) / benchmark (default ^BVSP)",
         "freq": "W (padrão / default) | D", "window": "5–52 (padrão / default 14)", "tail": "1–26 pontos (padrão 8) / points (default 8)",
         "universe": "top = acrescenta as ações mais negociadas / top = add the most traded stocks",
         "n": "3–30 com universe=top (padrão 15) / with universe=top (default 15)"}),
    "GET /api/corm": (
        "CORM: matriz de correlação de Pearson dos retornos, ordenada por agrupamento hierárquico / CORM: Pearson "
        "correlation matrix of returns, ordered by hierarchical clustering",
        {"tickers": "2–40 ids separados por vírgula / 2–40 comma-separated ids", "period": "6M | 1Y (padrão / default) | 2Y | 3Y | 5Y",
         "freq": "D (padrão / default) | W | M", "method": "average (padrão / default) | single | complete"}),
    "GET /api/anom": (
        "ANOM: movimentos anormais do último pregão — retorno em desvios (z), volume relativo, gap e salto de vol — numa "
        "lista e/ou nas ações mais negociadas / ANOM: abnormal moves on the last session — z-scored return, relative "
        "volume, gap and vol jump — over a list and/or the most traded stocks",
        {"tickers": "lista (até 80) / list (up to 80)", "top": "N mais negociadas (padrão 40 sem tickers) / N most traded (default 40 without tickers)",
         "z": "limiar |z| (padrão 2,5) / |z| threshold (default 2.5)", "relvol": "volume ÷ ADTV20 (padrão 2) / (default 2)",
         "gap": "|gap| em % (padrão 2) / |gap| in % (default 2)", "jump": "σ5 ÷ σ60 (padrão 2) / (default 2)", "refresh": _REFRESH}),
    "GET /api/draw": (
        "DRAW: probabilidade de estresse (queda ≥ dd% em h pregões) a partir de vol, regime, curva, spreads e momentum, "
        "com o histórico do sinal / DRAW: stress probability (a drop ≥ dd% within h sessions) from vol, regime, curve, "
        "spreads and momentum, with the signal's history",
        {"ticker": "padrão ^BVSP / default ^BVSP", "years": f"{_YEARS} 3–30 (padrão / default 10)",
         "h": "horizonte 5–252 pregões (padrão 63) / horizon 5–252 sessions (default 63)",
         "dd": "queda em % 1–50 (padrão 10) / drop in % 1–50 (default 10)"}),
    "GET /api/draw/{ticker}": (
        "DRAW para um ativo (ver /api/draw) / DRAW for one security (see /api/draw)",
        {"years": f"{_YEARS} 3–30 (padrão / default 10)", "h": "horizonte 5–252 pregões (padrão 63) / horizon (default 63)",
         "dd": "queda em % 1–50 (padrão 10) / drop in % (default 10)"}),
    "GET /api/risk": (
        "RISK: VaR e ES da carteira do LEDGER (histórico, paramétrico e GARCH condicional), estresses e correlações / "
        "RISK: LEDGER portfolio VaR and ES (historical, parametric and conditional GARCH), stresses and correlations",
        {"conf": "confiança 50–99,9 (padrão 95) / confidence 50–99.9 (default 95)",
         "horizon": "pregões 1–250 (padrão 1) / sessions 1–250 (default 1)", "window": "6M | 1Y (padrão / default) | 2Y | 3Y | 5Y"}),
    # Roadmap waves 1–2 routes without a docstring (W5-3: ASK route catalogue and MCP descriptions)
    "GET /api/cftc/screen": (
        "CFTC: posicionamento COT de um universo fixo de futuros — líquido, % do OI, variação semanal, índice COT e "
        "percentil contra a própria história por classe (especuladores, gestores, hedgers) / CFTC: COT positioning of a "
        "fixed futures universe — net, % of OI, weekly change, COT index and percentile vs its own history per class "
        "(speculators, asset managers, hedgers)",
        {"window": "1Y | 3Y (padrão / default) | 5Y", "cls": "SPEC (padrão / default) | AM | HEDGE | NONCOMM | COMM | "
         "NONREPT | MM | PM | SWAP | LEV | DEALER | OTHER", "lo": "extremo inferior, 0 ≤ lo < 50 (padrão 15) / low extreme, 0 ≤ lo < 50 (default 15)",
         "hi": "extremo superior, 50 < hi ≤ 100 (padrão 85) / high extreme, 50 < hi ≤ 100 (default 85)",
         "rank": "pctile (padrão / default) | index", "basis": "net (padrão / default) | pct_oi (% do OI / % of OI)"}),
    "GET /api/cftc/contract/{code}": (
        "CFTC: histórico semanal de um contrato por classe de operador (líquido, % do OI, índice COT rolante) / CFTC: "
        "weekly history of one contract per trader class (net, % of OI, rolling COT index)", {}),
    "GET /api/cftc/cot": (
        "COTR: todos os contratos do último relatório COT legado (só futuros) com o líquido de especuladores, "
        "comerciais e varejo, categoria e contratos em aberto / COTR: every contract of the latest legacy COT report "
        "(futures only) with the speculators', commercials' and retail net, category and open interest", {}),
    "GET /api/cftc/cot/{code}": (
        "COTR: um contrato — comprado, vendido, spread, líquido e variação semanal por classe, contratos em aberto e "
        "52 semanas de líquido ('+' do código escrito como '_') / COTR: one contract — long, short, spread, net and "
        "weekly change per class, open interest and 52 weeks of net ('+' in the code written as '_')", {}),
    "GET /api/fscore/{ticker}/summary": (
        "SCORE resumido: Piotroski F, Altman Z e Beneish M do último exercício, com status (ok, faltando, n/a) / SCORE "
        "summary: latest fiscal year's Piotroski F, Altman Z and Beneish M with their status (ok, missing, n/a)", {}),
    "GET /api/fscore/{ticker}": (
        "SCORE: Piotroski F, Altman Z (variante pelo setor; n/a para bancos e seguradoras) e Beneish M por exercício, "
        "cada componente com os dados usados e os campos faltantes (dado ausente nunca vira zero) / SCORE: Piotroski F, "
        "Altman Z (variant by sector; n/a for banks and insurers) and Beneish M per fiscal year, each component with "
        "its inputs and missing fields (missing data never becomes zero)",
        {"variant": "auto (padrão / default) | z | zp | zpp | ems", "years": "exercícios 1–10 / fiscal years 1–10",
         "refresh": _REFRESH}),
    "GET /api/ffld/{ticker}": (
        "FFLD: football field de valuation — faixas do DCF, múltiplos dos pares, mínima/máxima de 52 semanas e "
        "histórica, estimativas / FFLD: valuation football field — DCF ranges, peer multiples, 52-week and historical "
        "price ranges, estimates",
        {"n": "pares 3–30 (padrão 8) / peers 3–30 (default 8)", "peers": "lista de pares / peer list",
         "cases": "1 inclui os casos DCF salvos (dado pessoal) / 1 adds the saved DCF cases (personal data)",
         "refresh": _REFRESH}),
    "GET /api/nsig": (
        "NSIG: ranking de aceleração de notícias por ativo (z contra 28 dias), eventos com várias fontes e temas "
        "repetidos / NSIG: news-coverage acceleration ranking per security (z vs 28 days), multi-source events and "
        "repeated themes",
        {"window": "6 | 12 | 24 (padrão) horas / hours (default 24)", "min_sources": "fontes por evento 2–10 / outlets per event 2–10",
         "hours": "janela de eventos 6–336 h (padrão 72) / events window 6–336 h (default 72)", "prices": "0 omite preço e volume / 0 skips "
         "price and volume", "tickers": "restringe a uma lista (dado pessoal) / restricts to a list (personal data)"}),
    "GET /api/nsig/{ticker}": (
        "NSIG de um ativo: cobertura em 3 janelas, contagens diárias e horárias, notícias × retorno × volume relativo / "
        "NSIG for one security: coverage in 3 windows, daily and hourly counts, news × return × relative volume",
        {"days": "dias de histórico 7–60 (padrão 60) / days of history 7–60 (default 60)", "min_sources": "fontes por evento 2–10 / outlets per event",
         "prices": "0 omite preço e volume / 0 skips price and volume"}),
    "GET /api/surprise/overview": (
        "SURP: surpresas macro recentes — realizado contra o consenso conhecido antes da divulgação (Focus, CAL), z da "
        "surpresa / SURP: recent macro surprises — actual vs the consensus known before the release (Focus, CAL), "
        "surprise z", {"days": "dias para trás 1–400 (padrão 30) / days back 1–400 (default 30)"}),
    "GET /api/surprise/history": (
        "SURP: histórico de realizado × consenso de um indicador / SURP: actual vs consensus history of one indicator",
        {"ind": "indicador, ex.: BR:IPCA / indicator, e.g. BR:IPCA"}),
    "GET /api/surprise/reaction": (
        "SURP: reação dos ativos em torno das divulgações de um indicador (d0/d1 e intradiário) contra a surpresa / "
        "SURP: asset reaction around an indicator's releases (d0/d1 and intraday) vs the surprise",
        {"ind": "indicador / indicator", "assets": "até 8 ativos separados por vírgula / up to 8 comma-separated assets",
         "intraday": "0 omite +30/+60 min / 0 skips +30/+60 min"}),
    # W5-1 / W5-2 routes and a TSCR parameter the docstring parser misses (W5-3 review)
    "GET /api/dcfmc/{ticker}": (
        "DCFMC: Monte Carlo do DCF — distribuição do valor por ação (P5–P95, P(valor > preço)) variando crescimento, "
        "margem, capex, WACC e g, com tornado; sorteios rejeitados contados; sem valor no DCF = sem distribuição / "
        "DCFMC: DCF Monte Carlo — per-share value distribution (P5–P95, P(value > price)) varying growth, margin, capex, "
        "WACC and g, with a tornado; rejected draws counted; no DCF value = no distribution",
        {"n": "sorteios 100–20000 (padrão 2000) / draws 100–20000 (default 2000)",
         "seed": "semente (padrão 7) / seed (default 7)",
         "sd_growth": "σ do crescimento em pp (padrão: histórico ou 3) / growth σ in pp (default: history or 3)",
         "sd_margin": "σ da margem EBIT em pp (histórico ou 2) / EBIT margin σ in pp (history or 2)",
         "sd_capex": "σ log do capex/receita (histórico ou 0,25) / log σ of capex/revenue (history or 0.25)",
         "sd_wacc": "σ do WACC em pp (padrão 1) / WACC σ in pp (default 1)",
         "sd_g": "σ do g terminal em pp (padrão 0,5) / terminal g σ in pp (default 0.5)",
         "a": "premissas do DCF em JSON, como em /api/dcf/{ticker}/calc / DCF assumptions as JSON, as in "
              "/api/dcf/{ticker}/calc",
         "refresh": _REFRESH}),
    "GET /api/xscr": (
        "XSCR: triagem de empresas americanas por frames XBRL da SEC num período-calendário (receita, margens, ROE, "
        "ROA, dívida/PL, FCF, crescimento); empresa sem o fato fica fora e é contada, nunca vira zero / XSCR: screen "
        "of US filers by SEC XBRL frames for one calendar period (revenue, margins, ROE, ROA, debt/equity, FCF, "
        "growth); a company without the fact is left out and counted, never zero",
        {"period": "CY2024 (ano) ou CY2024Q3 (trimestre) / CY2024 (year) or CY2024Q3 (quarter)",
         "where": "até 8 condições métrica>valor separadas por ; (ex.: revenue>10e9;net_margin>0.2 — razões em "
                  "decimal) / up to 8 metric>value conditions separated by ; (e.g. revenue>10e9;net_margin>0.2 — "
                  "ratios as decimals)",
         "sort": "métrica de ordenação (lista em /api/xscr/concepts) / sort metric (list at /api/xscr/concepts)",
         "dir": "desc (padrão / default) | asc", "limit": "linhas 1–500 (padrão 100) / rows 1–500 (default 100)",
         "show": "métricas extras nas colunas, separadas por vírgula / extra metric columns, comma separated",
         "tickers": "restringe a uma lista (dado pessoal) / restricts to a list (personal data)",
         "refresh": "1 baixa os frames de novo / 1 downloads the frames again"}),
    "GET /api/xscr/concepts": (
        "XSCR: catálogo de métricas (conceitos us-gaap por prioridade, unidade, duração ou instante, derivadas e suas "
        "fórmulas) / XSCR: metric catalogue (us-gaap concepts by priority, unit, duration or instant, derived metrics "
        "and their formulas)", {}),
    "GET /api/tscr": (
        "TSCR: triagem por condições técnicas / TSCR: technical-condition screen",
        {"universe": "código de índice da B3 (IBOV, IBRA, SMLL…) quando não há tickers= / B3 index code (IBOV, "
                     "IBRA, SMLL…) when tickers= is not given"}),
}
