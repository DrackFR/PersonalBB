"""API: reference of the worker's own local HTTP API, introspected at run time.

Routes come from app.ROUTES_GET / app.ROUTES_POST (every feature module adds its own) plus the POST routes
handled inline in app.Handler.do_POST. For each: method, regex, a readable path template whose parameters are
named after the handler's arguments, the handler and its docstring (for a lambda, the expression it runs and
the docstring of the function it calls), and the query/body fields read in the handler's own source — that
last part is inferred from the code, so fields parsed further down (in helpers) can be missing.
"""

import inspect
import re
import sys

from . import __version__, config

EXAMPLE = {"ticker": "PETR4", "sid": "SGS:432", "region": "BR", "cid": "brapi", "pid": "1", "sha": "0" * 64, "kind": "html",
           "fmt": "json", "name": "x", "symbol": "PETR4", "scope": "D", "icao24": "e40087", "mmsi": "710000000",
           "conv_id": "0123456789abcdef"}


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
        sample = next((s for s in (EXAMPLE.get(name), alt, "PETR4", "1", "x", "a1") if s and _fits(body, s)), name)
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
    found = re.findall(rf'\b{var}\.get\(\s*"([A-Za-z_][\w]*)"', src) + re.findall(rf'\b{var}\["([A-Za-z_][\w]*)"\]', src)
    return list(dict.fromkeys(found))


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
    return {"method": method, "pattern": pattern, "path": tpl, "example_path": example, "path_params": path_names,
            "query": _fields(src or "", "q") if method == "GET" else [],
            "body": _fields(src or "", "body") if method == "POST" else [],
            "module": module, "handler": "<lambda>" if is_lambda else getattr(fn, "__qualname__", str(fn)),
            "calls": expr, "doc": doc, "summary": _first_para(doc), "origin": origin}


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
        items.append({"method": "POST", "pattern": pattern, "path": tpl, "example_path": example, "path_params": ["id"] if "(" in pattern else [],
                      "query": [], "body": ["(arquivo binário / raw file body)"] if "import" in pattern else [],
                      "module": "app", "handler": "Handler.do_POST", "calls": expr, "doc": doc, "summary": _first_para(doc), "origin": "inline"})
    return items


def routes() -> dict:
    from . import app  # lazy: app imports this module's siblings
    items = [describe("GET", p, fn) for p, fn in app.ROUTES_GET] + _inline_posts(app) + [describe("POST", p, fn) for p, fn in app.ROUTES_POST]
    modules = {}
    for it in items:
        mod = sys.modules.get(f"personalbb_worker.{it['module']}") or sys.modules.get(f"personalbb_worker.sources.{it['module']}")
        modules.setdefault(it["module"], _first_para(getattr(mod, "__doc__", None)))
    origins = sorted(getattr(app, "ALLOWED_ORIGINS", []))
    return {
        "version": __version__, "base_url": f"http://{config.HOST}:{config.PORT}", "count": len(items), "routes": items,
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


def h_routes(q):
    """Every route of this local API with its handler, docstring and inferred parameters (this page)."""
    return routes()


ROUTES_GET = [(r"^/api/_routes$", h_routes)]
ROUTES_POST: list = []
