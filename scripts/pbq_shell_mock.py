"""Mock server for developing the PBQuant Desktop shell (sidecar/src/personalbb_worker/pbq/lib/pbquant_ext/static/).

Serves the shell like the Jupyter server extension does, with an in-memory fake of the worker routes of docs/pbquant.md
and small fakes of the Jupyter APIs the shell calls. Stdlib only; touches no file outside the static folder (read-only).

    python scripts/pbq_shell_mock.py                 # http://127.0.0.1:18143/pbquant/
    python scripts/pbq_shell_mock.py --port 18144 --delay 0.3 --empty --no-catalog

Routes:
  /pbquant/static/<file>        the shell's files
  /pbquant/pql/catalog.json     pbq/lib/pql/catalog.json when it exists, else a small sample (--no-catalog: 404)
  /pbquant/api/<rest>           fake worker /api/pbq/<rest> (projects, snapshots, examples, apps, status)
  /pbquant, /pbquant/<page>     index.html (sets the _xsrf cookie, as the real handler should)
  /api/kernels, /api/sessions   fake running kernels (DELETE /api/kernels/<id> removes one)
  /lab/api/settings/<plugin>    GET / PUT, kept in memory
  /lab/…, /voila/…              a placeholder page that names the path (stands in for JupyterLab / Voila); /lab/… also
                                exposes a fake window.jupyterapp and lists the Project-menu commands the shell registers
  /mock/down?on=1|0             make every /pbquant/api call answer 502 (the worker is down), to test error states
Non-GET requests need the X-XSRFToken header equal to the _xsrf cookie, like Jupyter.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import secrets
import struct
import threading
import time
import unicodedata
import zlib
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
PBQ = ROOT / "sidecar" / "src" / "personalbb_worker" / "pbq"
STATIC = PBQ / "lib" / "pbquant_ext" / "static"
CATALOG = PBQ / "lib" / "pql" / "catalog.json"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.()\-]{0,79}$")
DAY = 86400
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".json": "application/json; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png"}


# ---- sample data ----------------------------------------------------------------------------------------------------------
ASSETS = [("equity", "Ações", "Equity"), ("fixed_income", "Renda fixa", "Fixed Income"), ("funds", "Fundos", "Funds"),
          ("fx", "Câmbio", "FX"), ("macro", "Macro", "Macro"), ("portfolio", "Carteira", "Portfolio")]
FLOWS = [("security_selection", "Seleção de títulos", "Security Selection"),
         ("portfolio_construction", "Construção de carteira", "Portfolio Construction"),
         ("risk_management", "Gestão de risco", "Risk Management"), ("trade_execution", "Execução", "Trade Execution")]
EX = [  # id, asset, workflow, pt, en, level
    ("intro-equities", "equity", None, "Introdução a ações com o pql", "Intro to Equities with pql", "beginner"),
    ("intro-factors", "equity", None, "Introdução a fatores", "Intro to Factor Exposures", "beginner"),
    ("analyst-revisions", "equity", "security_selection", "Revisões de analistas", "Analyst Estimate Revisions", "intermediate"),
    ("dividend-screen", "equity", "security_selection", "Filtro de dividendos", "Dividend Screen", "beginner"),
    ("relative-value-pairs", "equity", "security_selection", "Valor relativo entre pares", "Equity Relative Value Pairs", "intermediate"),
    ("momentum-ranking", "equity", "security_selection", "Ranking de momentum", "Momentum Ranking", "intermediate"),
    ("earnings-drift", "equity", "security_selection", "Deriva pós-resultado", "Post-Earnings Drift", "advanced"),
    ("sector-rotation", "equity", "portfolio_construction", "Rotação setorial", "Sector Rotation", "intermediate"),
    ("index-replication", "equity", "portfolio_construction", "Replicação de índice", "Index Replication", "advanced"),
    ("drawdown-monitor", "equity", "risk_management", "Monitor de drawdown", "Drawdown Monitor", "beginner"),
    ("beta-exposure", "equity", "risk_management", "Exposição a beta", "Beta Exposure", "intermediate"),
    ("liquidity-cost", "equity", "trade_execution", "Custo de liquidez", "Liquidity Cost Estimator", "advanced"),
    ("intro-curves", "fixed_income", None, "Introdução às curvas de juros", "Intro to Yield Curves", "beginner"),
    ("di-curve-shape", "fixed_income", "security_selection", "Formato da curva DI", "DI Curve Shape", "intermediate"),
    ("tesouro-carry", "fixed_income", "security_selection", "Carrego do Tesouro Direto", "Tesouro Carry", "intermediate"),
    ("debenture-spreads", "fixed_income", "security_selection", "Spreads de debêntures", "Debenture Spread Heatmap", "intermediate"),
    ("bond-pair-rv", "fixed_income", "security_selection", "Valor relativo entre títulos", "Bond Pair Relative Value", "advanced"),
    ("duration-ladder", "fixed_income", "portfolio_construction", "Escada de duration", "Duration Ladder", "intermediate"),
    ("curve-scenarios", "fixed_income", "risk_management", "Cenários de curva", "Curve Scenarios", "advanced"),
    ("intro-funds", "funds", None, "Introdução a fundos", "Intro to Funds", "beginner"),
    ("fund-peer-compare", "funds", "security_selection", "Comparação com pares", "Fund Peer Comparison", "beginner"),
    ("fund-flows", "funds", "security_selection", "Captação de fundos", "Fund Flows", "intermediate"),
    ("fund-risk-return", "funds", "risk_management", "Risco e retorno de fundos", "Fund Risk and Return", "intermediate"),
    ("fund-portfolio", "funds", "portfolio_construction", "Carteira de fundos", "Fund of Funds Builder", "advanced"),
    ("intro-fx", "fx", None, "Introdução ao câmbio", "Intro to FX", "beginner"),
    ("ptax-vol-cone", "fx", "risk_management", "Cone de volatilidade da PTAX", "PTAX Volatility Cone", "intermediate"),
    ("carry-basket", "fx", "portfolio_construction", "Cesta de carry", "FX Carry Basket", "advanced"),
    ("fx-hedge-timing", "fx", "trade_execution", "Momento do hedge cambial", "FX Hedge Timing", "advanced"),
    ("intro-macro", "macro", None, "Introdução à macro com séries do BC", "Intro to Macro with Central Bank Series", "beginner"),
    ("focus-expectations", "macro", "security_selection", "Expectativas do Focus", "Focus Survey Expectations", "beginner"),
    ("inflation-surprise", "macro", "risk_management", "Surpresas de inflação", "Inflation Surprises", "intermediate"),
    ("selic-cycle", "macro", "portfolio_construction", "Ciclos da Selic", "Selic Cycles", "intermediate"),
    ("intro-portfolio", "portfolio", None, "Introdução à sua carteira", "Intro to Your Portfolio", "beginner"),
    ("portfolio-attribution", "portfolio", "risk_management", "Atribuição de desempenho", "Performance Attribution", "advanced"),
    ("rebalance-plan", "portfolio", "trade_execution", "Plano de rebalanceamento", "Rebalance Planner", "intermediate"),
    ("efficient-frontier", "portfolio", "portfolio_construction", "Fronteira eficiente", "Efficient Frontier", "advanced"),
]


def example(row):
    eid, asset, flow, pt, en, level = row
    return {
        "id": eid, "title": [pt, en], "asset_class": asset, "workflow": flow,
        "summary": [f"{pt}: um notebook pronto com dados do PersonalBB.", f"{en}: a ready-made notebook with PersonalBB data."],
        "description": [
            f"Este exemplo busca com o `pql` as séries necessárias para **{pt.lower()}** e calcula as métricas do estudo "
            "para cada título do universo escolhido.\n\nOs resultados são apresentados como:\n\n"
            "1. Um mapa de calor do plotly com o último valor de cada par.\n2. Um gráfico de linhas com a série histórica.\n"
            "3. Uma tabela ordenável com os números.\n\n### Dados\n\nCotações e fundamentos do worker local "
            "([como funciona](/pbquant/help/overview/how-it-works)). Nada de <script> aqui: o texto é escapado.",
            f"This example uses `pql` to fetch the series needed for **{en.lower()}** and computes the study's metrics "
            "for every security in the chosen universe.\n\nThe results are presented as:\n\n"
            "1. A plotly heatmap with the latest value for each pair.\n2. A line chart with the history.\n"
            "3. A sortable table with the numbers.\n\n### Data\n\nPrices and fundamentals from the local worker "
            "([how it works](/pbquant/help/overview/how-it-works)). No <script> here: the text is escaped."],
        "results": [["Mapa de calor do valor mais recente", "Heatmap of the latest value"],
                    ["Série histórica do par escolhido", "History of the chosen pair"]],
        "features": [["Caixa de títulos para definir o universo", "Securities box to set the universe"],
                     ["Escolha da métrica e da janela em dias", "Choice of metric and lookback window"],
                     ["Clique em uma célula do mapa para atualizar os gráficos", "Click a heatmap cell to update the charts"]],
        "notebook": f"{eid}.ipynb", "preview": "preview.png" if eid in ("bond-pair-rv", "debenture-spreads", "efficient-frontier") else None,
        "level": level,
    }


def png_preview(w=480, h=270) -> bytes:
    """A small heatmap-like PNG (red-yellow-green cells), built with zlib only."""
    rows = []
    for y in range(h):
        row = bytearray([0])
        for x in range(w):
            cx, cy = x // 30, y // 18
            v = math.sin(cx * 1.7 + cy * 0.9) * math.cos(cx * 0.4 - cy * 1.3)
            if cx == cy:
                r, g, b = 20, 20, 20
            else:
                t = (v + 1) / 2
                r, g, b = int(200 * (1 - t) + 40), int(60 + 150 * t), 50
            if x % 30 == 0 or y % 18 == 0:
                r, g, b = 0, 0, 0
            row += bytes((r, g, b))
        rows.append(bytes(row))
    raw = zlib.compress(b"".join(rows), 9)

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", raw) + chunk(b"IEND", b"")


SAMPLE_CATALOG = {
    "version": 1,
    "categories": [{"id": "prices", "label": ["Preços", "Prices"]}, {"id": "macro", "label": ["Macro", "Macro"]}],
    "items": [
        {"name": "px_last", "title": ["Último preço", "Last price"], "description": ["Último fechamento.", "Last close."], "category": "prices",
         "kind": "point", "params": [{"name": "dates", "default": None, "description": ["Janela da série", "Series window"]}], "example": "pq.data.px_last()"},
        {"name": "sgs", "title": ["Série do BC", "Central bank series"], "description": ["Série do SGS.", "SGS series."], "category": "macro",
         "kind": "series", "params": [], "example": "pq.data.px_last(dates=pq.func.range('-1y'))"},
    ],
    "functions": [{"name": "range", "title": ["Intervalo de datas", "Date range"], "description": ["Datas ISO ou relativas.", "ISO or relative dates."],
                   "signature": "range(start, end)", "example": "pq.func.range('-1y', '0d')"}],
    "universes": [{"name": "members", "title": ["Membros de índice", "Index members"], "description": ["Membros de um índice.", "Index members."],
                   "signature": "members(index)", "example": "pq.univ.members('IBOV')"}],
}


class Store:
    def __init__(self, empty=False):
        self.lock = threading.Lock()
        now = int(time.time())
        self.examples = [example(r) for r in EX]
        self.projects: dict[str, dict] = {}
        self.snaps: dict[str, list] = {}
        self.apps: list[dict] = []
        if empty:
            return
        P = [  # name, bytes, modified age (days), created age, origin, received, snapshots
            ("Exemplo - Valor relativo entre titulos", 164_000, 0.02, 3, "bond-pair-rv", False, 2),
            ("Carteira de dividendos", 2_400_000, 0.6, 40, None, False, 4),
            ("Curva DI - cenarios", 18_500_000, 1.2, 70, "curve-scenarios", False, 1),
            ("Backtest momentum IBOV (versao longa com nome bem comprido para truncar na lista)", 74_000_000, 3, 120, "momentum-ranking", False, 6),
            ("Fundos multimercado", 890_000, 6, 15, None, False, 0),
            ("Estudo Selic", 310_000, 9, 200, "selic-cycle", False, 0),
            ("Dados brutos B3", 300_000_000, 15, 300, None, False, 1),
            ("Rascunho", 12_000, 31, 31, None, False, 0),
            ("Atribuicao 2026", 5_600_000, 45, 90, "portfolio-attribution", False, 2),
            ("Hedge cambial", 1_050_000, 120, 400, "fx-hedge-timing", False, 0),
            ("PTAX vol (2)", 640_000, 200, 210, "ptax-vol-cone", False, 0),
            ("Modelo de credito do Joao", 3_300_000, 2, 2, None, True, 0),
            ("Screen de small caps", 450_000, 0.3, 0.3, None, True, 0),
        ]
        for name, nbytes, mod, cre, origin, recv, ns in P:
            pid = name
            self.projects[pid] = {"id": pid, "name": pid, "bytes": nbytes, "files": 2 + nbytes % 17, "modified": int(now - mod * DAY),
                                  "created": int(now - cre * DAY), "main": f"{slug(pid)}.ipynb" if pid != "Dados brutos B3" else None,
                                  "origin": {"example": origin} if origin else None, "published": None, "snapshots": 0, "received": recv}
            self.snaps[pid] = [{"id": f"2026{i:02d}01T120000Z-{secrets.token_hex(3)}", "label": ["", "antes da revisão", "versão do comitê", "pré-rebalanceamento", "", "ok"][i % 6],
                                "at": int(now - (mod + i * 2 + 0.5) * DAY), "bytes": int(nbytes * 0.6)} for i in range(ns)]
            self.projects[pid]["snapshots"] = ns
        for pid, title, desc, age in [("Carteira de dividendos", "Painel de dividendos", "Rendimento e pagamentos dos próximos 12 meses.", 1),
                                      ("Curva DI - cenarios", "Cenários da curva DI", "", 5),
                                      ("Atribuicao 2026", "Atribuição mensal", "Contribuição por ativo e por setor.", 40)]:
            aid = slug(title)
            self.apps.append({"id": aid, "title": title, "description": desc, "project": pid,
                              "notebook": self.projects[pid]["main"], "published_at": int(now - age * DAY)})
            self.projects[pid]["published"] = {"app_id": aid, "at": int(now - age * DAY)}

    # -- helpers
    def get(self, pid):
        if not isinstance(pid, str) or pid not in self.projects:
            raise LookupError(f"projeto não encontrado / project not found: {pid}")
        return self.projects[pid]

    def check_name(self, name):
        if not isinstance(name, str) or not NAME_RE.match(name) or name.endswith((".", " ")):
            raise ValueError("nome inválido / invalid name")
        if name.lower() in (p.lower() for p in self.projects):
            raise ValueError(f"já existe um projeto com esse nome / a project with that name exists: {name}")

    def free(self, base):
        n, name = 2, base
        while name.lower() in (p.lower() for p in self.projects):
            name, n = f"{base} ({n})", n + 1
        return name

    def new(self, name, origin=None, received=False, like=None):
        now = int(time.time())
        p = dict(like) if like else {"bytes": 4_200, "files": 1, "main": f"{slug(name)}.ipynb", "published": None}
        p.update({"id": name, "name": name, "modified": now, "created": now, "origin": origin, "received": received,
                  "snapshots": 0, "published": None})
        self.projects[name] = p
        self.snaps[name] = []
        return p

    # -- routes
    def route(self, method, rest, q, body):
        if method == "GET" and rest == "status":
            return {"pack": {"id": "pbquant", "state": "installed", "size_mb": 140, "requires": [{"id": "analysis", "state": "installed"}]},
                    "install_supported": True, "server": {"state": "up", "port": 18143, "pid": os.getpid(), "started_at": START,
                                                          "base": "http://127.0.0.1:18143", "cull_idle_timeout": 6 * 3600},
                    "work_dir": "C:\\Users\\demo\\AppData\\Local\\PersonalBB-Dev\\state\\test-shell\\pbquant\\work",
                    "counts": {"projects": len(self.projects), "apps": len(self.apps), "examples": len(self.examples)}}
        if method == "GET" and rest == "projects":
            return {"dir": "C:\\Users\\demo\\AppData\\Local\\PersonalBB-Dev\\state\\test-shell\\pbquant\\work\\projects",
                    "projects": sorted(self.projects.values(), key=lambda p: -p["modified"])}
        if method == "GET" and rest == "projects/snapshots":
            self.get((q.get("id") or [None])[0])
            return {"snapshots": self.snaps[q["id"][0]]}
        if method == "GET" and rest == "examples":
            return {"examples": self.examples, "asset_classes": [{"id": a, "label": [pt, en]} for a, pt, en in ASSETS],
                    "workflows": [{"id": a, "label": [pt, en]} for a, pt, en in FLOWS]}
        if method == "GET" and rest == "apps":
            return {"apps": self.apps}
        if method != "POST":
            raise LookupError(f"no route {rest}")
        b = body or {}
        if rest == "projects/new":
            self.check_name(b.get("name"))
            return {"project": self.new(b["name"])}
        if rest == "projects/rename":
            p = self.get(b.get("id"))
            self.check_name(b.get("name"))
            del self.projects[p["id"]]
            self.snaps[b["name"]] = self.snaps.pop(p["id"], [])
            for a in self.apps:
                if a["project"] == p["id"]:
                    a["project"] = b["name"]
            p.update(id=b["name"], name=b["name"], modified=int(time.time()))
            self.projects[p["id"]] = p
            return {"project": p}
        if rest == "projects/duplicate":
            p = self.get(b.get("id"))
            name = b.get("name")
            if name:
                self.check_name(name)
            else:
                name = self.free(p["id"])
            return {"project": self.new(name, p["origin"], like=p)}
        if rest == "projects/delete":
            p = self.get(b.get("id"))
            if b.get("confirm") is not True:
                raise ValueError("confirmação necessária / confirmation required")
            del self.projects[p["id"]]
            return {"deleted": p["id"], "trash": f"C:\\Users\\demo\\…\\pbquant\\meta\\trash\\{p['id']}-{utc()}"}
        if rest == "projects/snapshot":
            p = self.get(b.get("id"))
            s = {"id": f"{utc()}-{secrets.token_hex(3)}", "label": b.get("label") or "", "at": int(time.time()), "bytes": int(p["bytes"] * 0.6)}
            self.snaps[p["id"]].append(s)
            p["snapshots"] = len(self.snaps[p["id"]])
            return {"snapshot": s}
        if rest == "projects/revert":
            p = self.get(b.get("id"))
            if b.get("confirm") is not True:
                raise ValueError("confirmação necessária / confirmation required")
            if not any(s["id"] == b.get("snapshot") for s in self.snaps[p["id"]]):
                raise LookupError("snapshot não encontrado / snapshot not found")
            saved = {"id": f"{utc()}-{secrets.token_hex(3)}", "label": "antes de reverter / before revert", "at": int(time.time()), "bytes": p["bytes"]}
            self.snaps[p["id"]].append(saved)
            p.update(snapshots=len(self.snaps[p["id"]]), modified=int(time.time()))
            return {"project": p, "saved": saved}
        if rest == "projects/export":
            p = self.get(b.get("id"))
            return {"path": f"C:\\Users\\demo\\AppData\\Local\\PersonalBB-Dev\\state\\test-shell\\pbquant\\meta\\outbox\\{p['id']}-{utc()}.pbqz",
                    "bytes": int(p["bytes"] * 0.4)}
        if rest == "projects/import":
            path = b.get("path")
            if not isinstance(path, str) or not path.lower().endswith(".pbqz"):
                raise ValueError("o arquivo precisa ser .pbqz / the file must be a .pbqz")
            base = re.sub(r"[^A-Za-z0-9 _.()\-]", "", Path(path.replace("\\", "/")).stem)[:60].strip(" .") or "Projeto importado"
            p = self.new(self.free(base), received=True)
            p.update(bytes=780_000, files=5)
            return {"project": p}
        if rest == "projects/accept":
            p = self.get(b.get("id"))
            p["received"] = False
            return {"project": p}
        if rest == "examples/add":
            e = next((x for x in self.examples if x["id"] == b.get("id")), None)
            if not e:
                raise LookupError("exemplo não encontrado / example not found")
            title = e["title"][1] if b.get("lang") == "en" else e["title"][0]
            prefix = "Sample Notebook - " if b.get("lang") == "en" else "Exemplo - "
            name = self.free(re.sub(r"[^A-Za-z0-9 _.()\-]", "", deaccent(prefix + title))[:80].strip(" ."))
            p = self.new(name, {"example": e["id"]})
            p.update(bytes=160_000 + len(name) * 1000, files=3, main=e["notebook"])
            return {"project": p}
        if rest == "apps/publish":
            p = self.get(b.get("project"))
            if not p.get("main") and not b.get("notebook"):
                raise ValueError("o projeto não tem notebook / the project has no notebook")
            now = int(time.time())
            old = next((a for a in self.apps if a["project"] == p["id"]), None)
            aid = old["id"] if old else slug(b.get("title") or p["id"])
            app = {"id": aid, "title": b.get("title") or p["id"], "description": b.get("description") or "", "project": p["id"],
                   "notebook": b.get("notebook") or p["main"], "published_at": now}
            self.apps = [a for a in self.apps if a["id"] != aid] + [app]
            p["published"] = {"app_id": aid, "at": now}
            return {"app": app}
        if rest == "apps/unpublish":
            if b.get("confirm") is not True:
                raise ValueError("confirmação necessária / confirmation required")
            if not any(a["id"] == b.get("id") for a in self.apps):
                raise LookupError("app não encontrado / app not found")
            self.apps = [a for a in self.apps if a["id"] != b["id"]]
            for p in self.projects.values():
                if (p.get("published") or {}).get("app_id") == b["id"]:
                    p["published"] = None
            return {"unpublished": b["id"]}
        raise LookupError(f"no route {rest}")


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", deaccent(s).lower()).strip("-") or "x"


def deaccent(s):
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def utc():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


START = int(time.time())


class Handler(BaseHTTPRequestHandler):
    server_version = "pbq-shell-mock"

    def log_message(self, fmt, *args):
        if self.server.verbose:
            super().log_message(fmt, *args)

    # -- plumbing
    def send(self, code, body=b"", ctype="application/json; charset=utf-8", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def cookie(self, name):
        m = re.search(rf"(?:^|;\s*){name}=([^;]*)", self.headers.get("Cookie") or "")
        return unquote(m.group(1)) if m else None

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return None
        raw = self.rfile.read(n)
        try:
            return json.loads(raw)
        except ValueError:
            raise ValueError("JSON inválido / invalid JSON")

    def xsrf_ok(self):
        c = self.cookie("_xsrf")
        return bool(c) and self.headers.get("X-XSRFToken") == c

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_PUT(self):
        self.dispatch("PUT")

    def do_DELETE(self):
        self.dispatch("DELETE")

    # -- routing
    def dispatch(self, method):
        u = urlsplit(self.path)
        path, q = unquote(u.path), parse_qs(u.query)
        srv = self.server
        if srv.delay:
            time.sleep(srv.delay)
        if method not in ("GET", "HEAD") and not self.xsrf_ok():
            return self.send(403, {"message": "'_xsrf' argument missing from POST", "reason": None})
        try:
            if path.startswith("/pbquant/static/"):
                return self.static(path[len("/pbquant/static/"):])
            if path == "/pbquant/pql/catalog.json":
                if srv.no_catalog:
                    return self.send(404, {"error": "pql catalogue not found"})
                data = CATALOG.read_bytes() if CATALOG.is_file() else json.dumps(SAMPLE_CATALOG).encode()
                return self.send(200, data)
            if path.startswith("/pbquant/api/"):
                return self.api(method, path[len("/pbquant/api/"):], q)
            if path == "/pbquant" or path.startswith("/pbquant/"):
                cookie = self.cookie("_xsrf") or secrets.token_hex(16)
                return self.send(200, (STATIC / "index.html").read_bytes(), TYPES[".html"],
                                 {"Set-Cookie": f"_xsrf={cookie}; Path=/; SameSite=Lax"})
            if path == "/mock/down":
                srv.down = (q.get("on") or ["1"])[0] == "1"
                return self.send(200, {"down": srv.down})
            if path == "/api/kernels" and method == "GET":
                return self.send(200, [{k: v for k, v in kk.items() if k != "path"} for kk in srv.kernels])
            if path.startswith("/api/kernels/") and method == "DELETE":
                kid = path.rsplit("/", 1)[1]
                before = len(srv.kernels)
                srv.kernels[:] = [k for k in srv.kernels if k["id"] != kid]
                return self.send(204 if len(srv.kernels) < before else 404, b"" if len(srv.kernels) < before else {"message": "no such kernel"})
            if path == "/api/sessions" and method == "GET":
                return self.send(200, [{"id": "s-" + k["id"], "path": k["path"], "name": k["path"].rsplit("/", 1)[-1], "type": "notebook",
                                        "kernel": {k2: v for k2, v in k.items() if k2 != "path"}} for k in srv.kernels])
            if path.startswith("/lab/api/settings/"):
                plugin = path[len("/lab/api/settings/"):]
                if method == "PUT":
                    b = self.body() or {}
                    srv.settings[plugin] = b.get("raw", "{}")
                    print(f"[mock] settings PUT {plugin}: {srv.settings[plugin]!r}", flush=True)
                    return self.send(204, b"")
                raw = srv.settings.get(plugin, "{}")
                try:
                    settings = json.loads(raw)
                except ValueError:
                    settings = {}
                return self.send(200, {"id": plugin, "raw": raw, "settings": settings})
            if path.startswith(("/lab", "/voila")):
                return self.placeholder(path, u.query)
            if path in ("/", ""):
                return self.send(302, b"", headers={"Location": "/pbquant/"})
            return self.send(404, {"error": f"no route {path}"})
        except (ValueError, KeyError) as e:
            return self.send(400, {"error": str(e)})
        except LookupError as e:
            return self.send(404, {"error": str(e)})

    def static(self, rel):
        target = (STATIC / rel).resolve()
        if STATIC.resolve() not in target.parents or not target.is_file():
            return self.send(404, {"error": "not found"})
        return self.send(200, target.read_bytes(), TYPES.get(target.suffix, "application/octet-stream"))

    def api(self, method, rest, q):
        srv = self.server
        if srv.down:
            return self.send(502, {"error": "o worker do PersonalBB não respondeu / the PersonalBB worker did not answer"})
        if method == "GET" and rest == "examples/preview":
            e = next((x for x in srv.store.examples if x["id"] == (q.get("id") or [""])[0]), None)
            if not e or not e["preview"]:
                return self.send(404, {"error": "sem prévia / no preview"})
            return self.send(200, srv.png, "image/png")
        if method not in ("GET", "POST"):
            return self.send(405, {"error": "method not allowed"})
        body = self.body() if method == "POST" else None
        with srv.store.lock:
            out = srv.store.route(method, rest, q, body)
        return self.send(200, out)

    def placeholder(self, path, query):
        dark = "Light" not in self.server.settings.get("@jupyterlab/apputils-extension:themes", "") and "theme=light" not in query
        bg, fg = ("#111", "#ddd") if dark else ("#fff", "#222")
        html = (f"<!doctype html><meta charset=utf-8><title>mock</title><body style='margin:0;font:13px Segoe UI,Arial;background:{bg};color:{fg}'>"
                f"<div style='padding:24px'><b>Mock stand-in for JupyterLab / Voila</b><p>Path: <code>{escape(path)}</code></p>"
                f"<p>Query: <code>{escape(query)}</code></p><p>Theme setting: <code>{escape(self.server.settings.get('@jupyterlab/apputils-extension:themes', '(none)'))}</code></p></div>")
        if path.startswith("/lab/"):
            # A stand-in for window.jupyterapp (LabApp.expose_app_in_browser): a command registry, and the commands the
            # shell registers shown as a "Project" row of buttons, so the project window's menu can be tried here.
            html += ("<div style='padding:0 24px'><b>Project</b> <span id=menu></span></div><script>"
                     "const cmds=new Map();"
                     "function paint(){const m=document.getElementById('menu');m.textContent='';"
                     "for(const [id,o] of cmds){const b=document.createElement('button');b.textContent=o.label;b.title=id;"
                     "b.addEventListener('click',()=>o.execute());m.append(' ',b);}}"
                     "setTimeout(()=>{window.jupyterapp={commands:{hasCommand:(id)=>cmds.has(id),"
                     "addCommand(id,o){cmds.set(id,o);paint();return{dispose(){cmds.delete(id);paint();}};},"
                     "label:(id)=>(cmds.get(id)||{}).label||'',"
                     "execute:(id)=>cmds.has(id)?Promise.resolve(cmds.get(id).execute()):Promise.reject(new Error('unknown command '+id))}};},800);"
                     "</script>")
        return self.send(200, html, TYPES[".html"])


def escape(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("'", "&#39;").replace('"', "&quot;")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=18143)
    ap.add_argument("--delay", type=float, default=0.0, help="seconds added to every request (to see loading states)")
    ap.add_argument("--empty", action="store_true", help="start with no projects and no apps")
    ap.add_argument("--no-catalog", action="store_true", help="answer 404 for the pql catalogue")
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()
    if a.port in (1420, 18100):
        raise SystemExit("refusing the installed app's ports 1420 / 18100")
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    srv.store = Store(empty=a.empty)
    srv.delay, srv.no_catalog, srv.verbose, srv.down = a.delay, a.no_catalog, a.verbose, False
    srv.settings = {}
    srv.png = png_preview()
    now = time.time()
    srv.kernels = [] if a.empty else [
        {"id": "3f1c2a90-0000-4000-8000-000000000001", "name": "pbquant", "execution_state": "idle", "connections": 1,
         "last_activity": iso(now - 600), "path": "projects/Carteira de dividendos/carteira-de-dividendos.ipynb"},
        {"id": "3f1c2a90-0000-4000-8000-000000000002", "name": "pbquant", "execution_state": "busy", "connections": 1,
         "last_activity": iso(now - 5), "path": "projects/Exemplo - Valor relativo entre titulos/exemplo-valor-relativo-entre-titulos.ipynb"},
    ]
    print(f"PBQuant shell mock on http://127.0.0.1:{a.port}/pbquant/  (Ctrl+C to stop)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
