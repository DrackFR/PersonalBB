import _isolation  # noqa: F401  (must come first: pins state/data dirs to a temp folder)

"""pql (pbq/lib/pql): catalogue, parser, request building, fetch/batching, calculations, errors. No network: a fake
transport answers like the worker routes. pandas-dependent tests are skipped when pandas is not importable."""

import ast
import json
import re
import sys
import threading
import unittest
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / "src" / "personalbb_worker" / "pbq" / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

import pql  # noqa: E402
from pql import calc, catalog, dates, fetch, model, parser  # noqa: E402

try:
    import pandas  # noqa: F401
    HAVE_PANDAS = True
except ImportError:
    HAVE_PANDAS = False

TODAY = date(2026, 12, 2)


class FakeTransport:
    """Answers GET calls from a handler function; records every call."""

    def __init__(self, handler):
        self.handler, self.calls, self.timeout = handler, [], 5
        self._lock = threading.Lock()

    def get(self, path, query=None, timeout=None):
        with self._lock:
            self.calls.append((path, dict(query or {})))
        return self.handler(path, dict(query or {}))


def err(status, msg, path="/x"):
    return pql.PQLError(f"HTTP {status} on {path}: {msg}", status, path, {"error": msg})


PRICES = {"AAA3": [("2026-11-26", 10.0), ("2026-11-27", 11.0), ("2026-11-30", 12.0)],
          "BBB4": [("2026-11-26", 20.0), ("2026-11-30", 18.0)]}
POINT = {"AAA3": {"PX_LAST": 12.0, "RAT_V2": 8.0, "RAT_V1": 2e10, "NAME": "Aaa SA"},
         "BBB4": {"PX_LAST": 18.0, "RAT_V2": 12.0, "RAT_V1": 5e9, "NAME": "Bbb SA"},
         "CCC3": {"PX_LAST": 30.0, "RAT_V2": 10.0, "RAT_V1": 1e11, "NAME": "Ccc SA"},
         "SGS:432": {"PX_LAST": 15.0}}


def worker(path, q):
    """A small fake of the worker routes pql uses."""
    if path == "/api/xl/bdp":
        sec, flds = q["sec"], q["fld"].split(",")
        if sec not in POINT:
            if len(flds) == 1:
                raise err(400, f"sem preços para {sec}", path)
            return {"sec": sec, "values": {f: None for f in flds}, "errors": {f: f"no data for {sec}" for f in flds}}
        vals = {f: POINT[sec].get(f) for f in flds}
        errs = {f: "not available" for f in flds if f not in POINT[sec]}
        return {"sec": sec, "kind": "br", "fields": flds, "values": vals, "errors": errs, "params": {}}
    if path == "/api/xl/bdh":
        sec = q["sec"]
        if sec.startswith("PTAX:"):
            rate = {"PTAX:USD": 5.0, "PTAX:EUR": 6.0}[sec]
            return {"columns": ["date", "PX_LAST"], "rows": [["2026-11-20", rate], ["2026-11-27", rate * 1.1]]}
        if sec not in PRICES:
            raise err(400, f"sem preços para {sec}", path)
        flds = q["fld"].split(",")
        rows = [[d, *[v if f == "PX_LAST" else v * 100 for f in flds]] for d, v in PRICES[sec]
                if q["start"] <= d <= q["end"]]
        return {"columns": ["date", *flds], "rows": rows, "start": q["start"], "end": q["end"], "sec": sec}
    if path == "/api/xl/bds":
        if q.get("fld") == "DI1_CURVE":
            return {"columns": ["symbol", "expiry", "du", "years", "rate", "chg_bp", "forward", "date"],
                    "rows": [["DI1F27", "2027-01-04", 21, 0.08, 13.7, None, 13.7, "2026-12-02"],
                             ["DI1F28", "2028-01-03", 270, 1.07, 13.2, 2.0, 12.9, "2026-12-02"]], "source": "B3"}
        if q.get("fld") == "DVD_HIST":
            return {"columns": ["cum_date", "ex_date", "pay_date", "approved", "amount", "type"],
                    "rows": [["2026-04-27", "2026-04-28", "2026-05-19", None, 1.0, "DIVIDENDO"],
                             ["2025-11-25", "2025-11-26", "2025-12-18", None, 0.5, "JCP"]],
                    "source": "brapi", "ingested_at": "2026-12-01T10:00:00+00:00"}
    if path.startswith("/api/members/"):
        if path.endswith("/IBOV"):
            return {"index": "IBOV", "date": "2026-12-01", "source": "B3 — carteira do dia",
                    "rows": [{"ticker": "AAA3", "weight": 0.5, "sector": "Energia", "subsector": "x"},
                             {"ticker": "BBB4", "weight": 0.3, "sector": "Energia", "subsector": "y"},
                             {"ticker": "CCC3", "weight": 0.2, "sector": "Bancos", "subsector": "z"}]}
        raise err(400, "índice desconhecido", path)
    if path == "/api/tesouro":
        return {"titles": [{"symbol": "tesouro-prefixado-01012029", "kind": "LTN", "indexer": "prefixado",
                            "buy_rate": 13.2, "maturity": "2029-01-01"},
                           {"symbol": "tesouro-ipca-15052035", "kind": "NTN-B-P", "indexer": "ipca", "buy_rate": 7.1,
                            "maturity": "2035-05-15"}], "source": "Tesouro Transparente", "stale": False}
    if path == "/api/tesouro/history":
        return {"points": [{"date": "2026-11-27", "buy_rate": 13.0}, {"date": "2026-11-30", "buy_rate": 13.1},
                           {"date": "2025-01-01", "buy_rate": 9.9}], "source": "Tesouro Transparente"}
    if path.startswith("/api/security/"):
        t = path.rsplit("/", 1)[1]
        sectors = {"AAA3": "Energia", "BBB4": "Energia", "CCC3": "Bancos"}
        if t not in sectors:
            raise err(404, "ticker desconhecido", path)
        return {"security": {"ticker": t, "cnpj": "00"}, "company": {"sector": sectors[t]}}
    if path.startswith("/api/fflow/fund/"):
        return {"name": "Fundo X", "months": [{"period": "2026-10", "pl": 100.0, "ret": 0.01},
                                              {"period": "2026-11", "pl": 110.0, "ret": 0.02}]}
    if path.startswith("/api/deb/"):
        return {"terms": {"issuer": "Emissora", "rate": 6.5}, "anbima": [{"date": "2026-11-27", "rate": 7.0},
                                                                         {"date": "2026-11-30", "rate": 7.2}],
                "trades": [{"date": "2026-11-27", "avg": 1010.0}]}
    if path == "/api/ledger":
        return {"positions": [{"ticker": "AAA3", "qty": 10}, {"ticker": "ZZZ3", "qty": 0}]}
    raise err(404, "rota desconhecida", path)


def svc(handler=worker, **kw):
    return pql.Service(transport=FakeTransport(handler), max_workers=kw.pop("max_workers", 4), **kw)


# ------------------------------------------------------------------ catalogue

class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.cat = catalog.load()

    def pair(self, v, where):
        self.assertIsInstance(v, list, where)
        self.assertEqual(len(v), 2, where)
        self.assertTrue(all(isinstance(x, str) and x.strip() for x in v), where)

    def test_schema(self):
        for top in ("items", "functions", "universes"):
            names = [e["name"] for e in self.cat[top]]
            self.assertEqual(len(names), len(set(names)), f"duplicate names in {top}")
            for e in self.cat[top]:
                self.assertRegex(e["name"], r"^[a-z][a-z0-9_]*$")
                self.pair(e["title"], e["name"])
                self.pair(e["description"], e["name"])
                self.assertTrue(e.get("example"), e["name"])
                if top != "items":
                    self.assertTrue(e.get("signature"), e["name"])
        cats = {c["id"] for c in self.cat["categories"]}
        for e in self.cat["items"]:
            self.assertIn(e["kind"], catalog.KINDS)
            self.assertIn(e["category"], cats, e["name"])
            src = e["source"]
            self.assertTrue(set(src) <= {"point", "history"} and src, e["name"])
            self.assertEqual(e["kind"], "point" if "point" in src else "series", e["name"])
            for mode, spec in src.items():
                self.assertIn(spec["adapter"], catalog.ADAPTERS, e["name"])
                if spec["adapter"] in ("bdp", "bdh", "bds"):
                    self.assertTrue(spec.get("field"), e["name"])
                else:
                    self.assertTrue(spec.get("path", "").startswith("/api/"), e["name"])
                    self.assertIsInstance(spec.get("value"), str, e["name"])  # "" means the full JSON payload
                if mode == "history" and spec["adapter"] in ("bds", "json"):
                    self.assertTrue(spec.get("date"), e["name"])
            pnames = [p["name"] for p in e["params"]]
            self.assertEqual(len(pnames), len(set(pnames)), e["name"])
            for p in e["params"]:
                self.assertIn("default", p, e["name"])
                self.pair(p["description"], f"{e['name']}.{p['name']}")
            if "history" in src:
                self.assertIn("dates", pnames, e["name"])
            if e.get("money"):
                self.assertIn("currency", pnames, e["name"])
            # every placeholder in a path/query is a parameter or {id}
            for spec in src.values():
                text = json.dumps({k: spec.get(k) for k in ("path", "query")})
                for ph in re.findall(r"\{(\w+)\}", text):
                    self.assertTrue(ph == "id" or ph in pnames, f"{e['name']}: {{{ph}}}")
        names = set(catalog.items())
        self.assertFalse(names & set(catalog.functions()), "an item and a function share a name")

    def test_functions_match_code(self):
        self.assertEqual(set(catalog.functions()), set(calc.PUBLIC) | {"range"})

    def test_items_map_to_registered_routes_and_fields(self):
        from personalbb_worker import app, comps, members, ratios, totalreturn, xl
        patterns = [re.compile(p) for p, _ in app.ROUTES_GET]
        samples = {"id": "PETR4", "index": "IBOV"}
        by_id, _ = xl._index()
        for e in catalog.load()["items"]:
            for mode, spec in e["source"].items():
                ad = spec["adapter"]
                if ad in ("bdp", "bdh", "bds"):
                    f = by_id.get(spec["field"])
                    self.assertIsNotNone(f, f"{e['name']}: {spec['field']} is not an xl field")
                    self.assertTrue(f[ad], f"{e['name']}: {spec['field']} does not apply in {ad}")
                    path = f"/api/xl/{ad}"
                else:
                    sid = {"/api/fflow/fund/{id}": "00000000000000", "/api/deb/{id}": "PETR16"}.get(spec["path"], "PETR4")
                    path = re.sub(r"\{(\w+)\}", lambda m: sid if m.group(1) == "id" else samples[m.group(1)], spec["path"])
                self.assertTrue(any(p.match(path) for p in patterns), f"{e['name']}: no worker route for {path}")
                if spec.get("query", {}).get("fld") and spec.get("path", "").startswith("/api/chart/hist/"):
                    from personalbb_worker import chartfields
                    self.assertIn(spec["query"]["fld"], chartfields.FIELDS, e["name"])
                elif spec.get("query", {}).get("fld"):
                    self.assertTrue(by_id[spec["query"]["fld"]]["bds"], e["name"])
        items = catalog.items()
        self.assertEqual(items["tot_return"]["params"][0]["values"], list(totalreturn.PERIODS))
        self.assertEqual(items["index_weight"]["params"][0]["values"], list(members.INDEXES))
        rat_codes = {f"RAT_{c.upper()}" for c, *_ in ratios.ROWS}
        comp_codes = {f"COMP_{k.upper()}" for k, *_ in comps.METRICS}
        for e in items.values():
            fld = e["source"].get("point", {}).get("field", "")
            if fld.startswith("RAT_"):
                self.assertIn(fld, rat_codes)
            if fld.startswith("COMP_"):
                self.assertIn(fld, comp_codes)

    def test_xl_table_columns(self):
        """Columns the catalogue reads from xl tables exist in the worker's table builders (source text)."""
        src = (LIB.parents[1] / "xl.py").read_text(encoding="utf-8")
        for e in catalog.items().values():
            spec = e["source"].get("point") or e["source"].get("history")
            if spec.get("columns") or spec["adapter"] == "bds":
                for col in [spec["value"], spec.get("date"), *spec.get("extra", []), spec.get("id")]:
                    if col:
                        self.assertIn(f'"{col}"', src, f"{e['name']}: column {col}")

    def test_library_is_standalone(self):
        """No personalbb_worker import, no top-level third-party import."""
        stdlib = set(getattr(sys, "stdlib_module_names", ())) | {"__future__"}
        for f in (LIB / "pql").glob("*.py"):
            text = f.read_text(encoding="utf-8")
            self.assertNotIn("personalbb_worker", text, f.name)
            self.assertNotIn("eval(", text.replace("evaluate(", ""), f.name)
            self.assertNotIn("exec(", text, f.name)
            for node in ast.parse(text).body:
                if isinstance(node, ast.Import):
                    for a in node.names:
                        self.assertIn(a.name.split(".")[0], stdlib, f"{f.name}: {a.name}")
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    self.assertIn(node.module.split(".")[0], stdlib, f"{f.name}: {node.module}")

    def test_help_search_describe(self):
        self.assertIn("px_last", catalog.help_text("px_last"))
        self.assertIn("Último preço", catalog.help_text("px_last", "pt"))
        self.assertIn("rolling(x, window=20", catalog.help_text("rolling"))
        hits = {h["name"] for h in pql.search("dividend")}
        self.assertTrue({"dividends", "dvd_yield_12m"} <= hits)
        self.assertIn("dividends", {h["name"] for h in pql.search("proventos")})
        with self.assertRaises(KeyError):
            catalog.help_text("nope")
        pq = svc()
        self.assertIn("px_last", dir(pq.data))
        self.assertIn("rolling", dir(pq.func))
        self.assertIn("px_last", pq.data.px_last.__doc__)
        with self.assertRaises(AttributeError):
            pq.data.px_lst  # noqa: B018


# ------------------------------------------------------------------ dates

class DatesTest(unittest.TestCase):
    def test_relative(self):
        self.assertEqual(dates.resolve("-90d", TODAY), date(2026, 9, 3))
        self.assertEqual(dates.resolve("0d", TODAY), TODAY)
        self.assertEqual(dates.resolve("-1y", TODAY), date(2025, 12, 2))
        self.assertEqual(dates.resolve("-2w", TODAY), date(2026, 11, 18))
        self.assertEqual(dates.resolve("-3m", date(2026, 5, 31)), date(2026, 2, 28))
        self.assertEqual(dates.resolve("2024-01-31"), date(2024, 1, 31))
        self.assertEqual(dates.month_end("2024-02"), "2024-02-29")
        self.assertEqual(dates.month_end("2026-12"), "2026-12-31")

    def test_range(self):
        r = dates.DateRange("-1y", "0d")
        self.assertEqual(r.resolve(TODAY), (date(2025, 12, 2), TODAY))
        self.assertEqual(repr(r), "range(-1y, 0d)")
        with self.assertRaises(pql.QueryError):
            dates.DateRange("0d", "-1y").resolve(TODAY)
        for bad in ("yesterday", "2024-13-01", "-5x", "12"):
            with self.assertRaises(pql.QueryError, msg=bad):
                dates.parse_date(bad)


# ------------------------------------------------------------------ parser

class ParserTest(unittest.TestCase):
    def setUp(self):
        self.pq = svc()

    def p(self, text):
        return self.pq.parse(text)

    def test_basic(self):
        r = self.p("get(px_last, pe_ratio) for(members('IBOV')) with(dates=range(-1y, 0d), fill=prev)")
        self.assertEqual([lbl for lbl, _ in r.items], ["px_last", "pe_ratio"])
        self.assertIsInstance(r.universe, model.RouteUniverse)
        self.assertEqual(r.universe.path, "/api/members/IBOV")
        self.assertEqual(r.with_params["fill"], "prev")
        self.assertEqual(r.with_params["dates"], dates.DateRange("-1y", "0d"))
        self.assertEqual(repr(r), "get(px_last, pe_ratio) for(members('IBOV')) with(dates=range(-1y, 0d), fill='prev')")

    def test_clause_order_labels_and_literals(self):
        r = self.p("""for(['PETR4', "VALE3"]) get(Preco=px_last, 'P/L'=pe_ratio(period=quarterly), px_last)""")
        self.assertEqual([lbl for lbl, _ in r.items], ["Preco", "P/L", "px_last"])
        self.assertEqual(r.universe.ids, ["PETR4", "VALE3"])
        self.assertEqual(r.items[1][1].params, {"period": "quarterly"})
        r = self.p("get(px_last) for('PETR4')")
        self.assertEqual(r.universe.ids, ["PETR4"])
        r = self.p("get(x=px_last(dates=range(2024-01-02, -5d))) for(list([PETR4]))")
        self.assertEqual(r.items[0][1].params["dates"], dates.DateRange("2024-01-02", "-5d"))
        r = self.p(r"get(px_last) for(['A\'B'])")
        self.assertEqual(r.universe.ids, ["A'B"])

    def test_expressions_and_precedence(self):
        e = parser.parse_expr(self.pq, "px_last - 2 * pe_ratio ^ 2 / 4")
        self.assertEqual(repr(e), "px_last - ((2 * (pe_ratio ** 2)) / 4)")
        e = parser.parse_expr(self.pq, "-(px_last + 1)")
        self.assertEqual(repr(e), "-1 * (px_last + 1)")
        e = parser.parse_expr(self.pq, "market_cap > 1e10 and not pe_ratio < 5 | roe >= 0.1")
        self.assertEqual(repr(e), "((market_cap > 10000000000.0) & ~(pe_ratio < 5)) | (roe >= 0.1)")
        e = parser.parse_expr(self.pq, "rolling(px_last(dates=-90d), 20, zscore)")
        self.assertEqual(repr(e), "rolling(px_last(dates=range(-90d, 0d)), 20, 'zscore')")
        e = parser.parse_expr(self.pq, "groupavg(pe_ratio, sector) / 2 + 3 - 1")
        self.assertEqual(repr(e), "((groupavg(pe_ratio, sector) / 2) + 3) - 1")
        self.assertEqual(parser.parse_expr(self.pq, "2 * 3 + 1").value, 7)
        self.assertEqual(parser.parse_expr(self.pq, ".5").value, 0.5)
        e = parser.parse_expr(self.pq, "rank(dvd_yield_12m, ascending=false)")
        self.assertEqual(e.kwargs, {"ascending": False})

    def test_round_trip(self):
        for text in ["get(px_last, 'P/E'=pe_ratio(period='quarterly'), z=rolling(px_last(dates=range(-90d, 0d)), 20, "
                     "'zscore'), r=rank(dvd_yield_12m, ascending=false)) for(filter(members('IBOV'), "
                     "(market_cap > 1e10) & ~(pe_ratio < 5))) with(currency='USD', fill='prev')",
                     "get(px_last(dates=range(2024-01-02, 0d)) - 2 * px_last) for(union(list(['A', 'B']), "
                     "tesouro(indexer='ipca'))) with(dates=-30d)",
                     "get(deb_rate) for(debentures('PETR4', index='IPCA', all=true))"]:
            r = self.p(text)
            self.assertEqual(repr(self.p(repr(r))), repr(r))

    def test_universes(self):
        u = self.p("get(px_last) for(filter(members(IBOV), market_cap > 1e10))").universe
        self.assertIsInstance(u, model.Filtered)
        u = self.p("get(px_last) for(union(members('IBOV'), ['AAPL.US']))").universe
        self.assertEqual(u.op, "union")
        u = self.p("get(td_buy_rate) for(tesouro(indexer='ipca'))").universe
        self.assertEqual(u.where, {"kind": None, "indexer": "ipca"})
        u = self.p("get(di1_rate) for(curve('DI1'))").universe
        self.assertEqual(u.query, {"fld": "DI1_CURVE", "fmt": "json"})
        u = self.p("get(fund_aum) for(funds(['11.111.111/0001-11']))").universe
        self.assertEqual(u.ids, ["11111111000111"])

    def test_errors_with_position(self):
        cases = [
            ("get(px_lst) for('A')", "unknown name 'px_lst'", 4, "px_last"),
            ("get(px_last)", "missing for(...)", 12, None),
            ("for('A')", "missing get(...)", 8, None),
            ("get(px_last) for('A)", "unterminated string", 17, None),
            ("get(px_last) for('A') $", "unexpected character", 22, None),
            ("get(px_last for('A')", "expected ')', found 'for'", 12, None),
            ("get(1 < px_last < 3) for('A')", "chained comparisons", 16, None),
            ("get(px_last('x')) for('A')", "named parameters only", 4, None),
            ("get(px_last(fill=sometimes)) for('A')", "fill must be one of", 4, None),
            ("get(pe_ratio(dates=-1y)) for('A')", "has no history", 4, None),
            ("get(px_last) for('A') with(window=3Y)", "unknown with() parameter", 22, None),
            ("get(px_last) for(nowhere('A'))", "unknown universe", 17, None),
            ("get(rolling) for('A')", "is a function", 4, None),
            ("get(rolling(px_last, foo=1)) for('A')", "no argument 'foo'", 4, None),
            ("get(px_last) get(px_last) for('A')", "appears twice", 13, None),
            ("get() for('A')", "get() is empty", 4, None),
            ("get(px_last / 0 + 1/0) for('A')", "division by zero", 19, None),
            ("get(5) for('A')", "takes data items", 4, None),
        ]
        for text, msg, pos, hint in cases:
            with self.assertRaises(pql.QueryError, msg=text) as cm:
                self.p(text)
            self.assertIn(msg, str(cm.exception), text)
            self.assertEqual(cm.exception.pos, pos, f"{text}: {cm.exception}")
            self.assertIn("^", str(cm.exception))
            if hint:
                self.assertIn(hint, str(cm.exception))
        with self.assertRaises(pql.QueryError):
            self.p("")


# ------------------------------------------------------------------ request building

class RequestTest(unittest.TestCase):
    def setUp(self):
        self.pq = svc()

    def test_binding_precedence(self):
        d = self.pq.data
        req = pql.Request(["A"], {"a": d.px_last(fill="na"), "b": d.px_last(), "c": d.pe_ratio()},
                          with_params={"fill": "prev", "dates": "-30d", "period": "quarterly"})
        a, b, c = (e.bind(req.with_params) for _, e in req.items)
        self.assertEqual(a.params["fill"], "na")  # the item's own value wins
        self.assertEqual(b.params["fill"], "prev")
        self.assertEqual(b.params["dates"], dates.DateRange("-30d", "0d"))
        self.assertEqual(b.mode(), "series")
        self.assertEqual(c.params, {"period": "quarterly"})
        self.assertEqual(c.mode(), "point")
        self.assertEqual(d.tot_return_index().bind({}).params["dates"], dates.DateRange("-1y", "0d"))
        self.assertEqual(d.tot_return_index().bind({}).mode(), "series")

    def test_labels_and_validation(self):
        d = self.pq.data
        req = pql.Request("A, B", [d.px_last(), d.px_last(dates="-5d")])
        self.assertEqual([lbl for lbl, _ in req.items], ["px_last", "px_last_2"])
        self.assertEqual(req.universe.ids, ["A", "B"])
        with self.assertRaises(pql.QueryError):
            pql.Request([], d.px_last())
        with self.assertRaises(pql.QueryError):
            pql.Request(["A"], [])
        with self.assertRaises(pql.QueryError):
            d.px_last(nope=1)
        with self.assertRaises(pql.QueryError):
            d.pe_ratio(period="monthly")
        with self.assertRaises(pql.QueryError):
            pql.Request(["A"], d.px_last(), with_params={"bogus": 1})
        with self.assertRaises(TypeError):
            bool(d.px_last() > 1)
        with self.assertRaises(pql.QueryError):
            self.pq.func.rolling(d.px_last(), 20, d.px_last())


# ------------------------------------------------------------------ fetch (no pandas)

class FetchTest(unittest.TestCase):
    def test_bdp_batches_fields_per_id(self):
        pq = svc()
        d = pq.data
        res = pq.execute(pql.Request(["AAA3", "BBB4"], {"p": d.px_last(), "pe": d.pe_ratio(), "n": d.name()}), TODAY)
        calls = pq.transport.calls
        # one call per id for the fields sharing a query (PX_LAST, NAME); pe_ratio carries doc=DFP: its own call
        self.assertEqual(sorted((c[1]["sec"], c[1]["fld"], c[1].get("doc")) for c in calls),
                         [("AAA3", "PX_LAST,NAME", None), ("AAA3", "RAT_V2", "DFP"),
                          ("BBB4", "PX_LAST,NAME", None), ("BBB4", "RAT_V2", "DFP")])
        self.assertEqual(res["p"].rows(), [{"ID": "AAA3", "p": 12.0}, {"ID": "BBB4", "p": 18.0}])
        self.assertEqual(res["pe"].kind, "point")

    def test_bdp_query_groups(self):
        pq = svc()
        d = pq.data
        pq.execute(pql.Request(["AAA3"], [d.pe_ratio(), d.roe(), d.roe(period="quarterly")]), TODAY)
        flds = sorted((c[1]["fld"], c[1].get("doc")) for c in pq.transport.calls)
        self.assertEqual(flds, [("RAT_R1", "ITR"), ("RAT_V2,RAT_R1", "DFP")])

    def test_bdh_and_dedup(self):
        pq = svc()
        d = pq.data
        res = pq.execute(pql.Request(["AAA3", "BBB4"], [d.px_last(dates="-10d"), d.px_open(dates="-10d"),
                                                        d.px_last(dates="-10d", fill="prev")]), TODAY)
        bdh = [c for c in pq.transport.calls if c[0] == "/api/xl/bdh"]
        self.assertEqual(len(bdh), 2)
        self.assertEqual(bdh[0][1]["fld"], "PX_LAST,PX_OPEN")
        self.assertEqual(bdh[0][1]["start"], "2026-11-22")
        self.assertEqual(res[0].rows()[:2], [{"ID": "AAA3", "DATE": "2026-11-26", "px_last": 10.0},
                                             {"ID": "AAA3", "DATE": "2026-11-27", "px_last": 11.0}])
        self.assertEqual(res[1].rows()[0]["px_open"], 1000.0)
        # fill=prev: BBB4 gets 2026-11-27 with its 11-26 value
        bbb = [r for r in res[2].rows() if r["ID"] == "BBB4"]
        self.assertEqual([(r["DATE"], r["px_last_2"]) for r in bbb],
                         [("2026-11-26", 20.0), ("2026-11-27", 20.0), ("2026-11-30", 18.0)])
        self.assertEqual(len([r for r in res[0].rows() if r["ID"] == "BBB4"]), 2)

    def test_partial_failures(self):
        pq = svc()
        d = pq.data
        res = pq.execute(pql.Request(["AAA3", "NOPE3"], {"p": d.px_last(), "h": d.px_last(dates="-10d"),
                                                         "pe": d.pe_ratio(), "s": d.sector()}), TODAY)
        self.assertEqual(res["p"].rows(), [{"ID": "AAA3", "p": 12.0}, {"ID": "NOPE3", "p": None}])
        self.assertIn("NOPE3", res["p"].errors)
        self.assertIn("NOPE3", res["h"].errors)
        self.assertIn("sem preços", res["h"].errors["NOPE3"])
        self.assertEqual(res["s"].errors, {"NOPE3": "ticker desconhecido"})
        self.assertEqual(res["s"].rows()[0], {"ID": "AAA3", "s": "Energia"})
        self.assertEqual(set(res.errors), {"p", "h", "pe", "s"})

    def test_field_level_error(self):
        pq = svc()
        res = pq.execute(pql.Request(["AAA3"], [pq.data.px_last(), pq.data.roe()]), TODAY)
        self.assertEqual(res[1].errors, {"AAA3": "not available"})
        self.assertEqual(res[0].errors, {})

    def test_worker_not_running_aborts(self):
        def down(path, q):
            raise pql.WorkerNotRunning("not running", None, path)
        with self.assertRaises(pql.WorkerNotRunning):
            svc(down).execute(pql.Request(["AAA3", "BBB4"], pql.Service(transport=FakeTransport(down)).data.px_last()))
        with self.assertRaises(pql.WorkerNotRunning):
            svc(down).execute("get(px_last) for(members('IBOV'))")

    def test_table_json_and_universes(self):
        pq = svc()
        d = pq.data
        res = pq.execute(pql.Request(pq.univ.members("IBOV"), [d.index_weight(), d.b3_sector()]), TODAY)
        self.assertEqual(res.ids, ["AAA3", "BBB4", "CCC3"])
        self.assertEqual(res[0].rows()[0], {"ID": "AAA3", "index_weight": 0.5})
        members_calls = [c for c in pq.transport.calls if c[0] == "/api/members/IBOV"]
        self.assertEqual(len(members_calls), 2)  # universe + one shared table call for both items
        res = pq.execute("get(index_weight(index=IDIV)) for(['AAA3'])", TODAY)
        self.assertIn("índice desconhecido", res[0].errors["AAA3"])
        res = pq.execute("get(td_buy_rate, h=td_buy_rate(dates=range(-30d, 0d))) for(tesouro(indexer=prefixado))",
                         TODAY)
        self.assertEqual(res.ids, ["tesouro-prefixado-01012029"])
        self.assertEqual(res[0].rows(), [{"ID": "tesouro-prefixado-01012029", "td_buy_rate": 13.2}])
        self.assertEqual([r["h"] for r in res[1].rows()], [13.0, 13.1])  # out-of-window point dropped
        hist = [c for c in pq.transport.calls if c[0] == "/api/tesouro/history"][0][1]
        self.assertEqual(hist, {"title": "tesouro-prefixado-01012029", "start": "2026-11-02", "end": "2026-12-02"})
        self.assertEqual(res[0].meta["source"], "Tesouro Transparente")
        res = pq.execute("get(di1_rate, di1_chg_bp) for(curve(DI1))", TODAY)
        self.assertEqual(res.ids, ["DI1F27", "DI1F28"])
        self.assertEqual(res[0].rows()[1], {"ID": "DI1F28", "di1_rate": 13.2})
        self.assertEqual(res[0].meta["source"], "B3")
        res = pq.execute("get(px_last) for(portfolio())", TODAY)
        self.assertEqual(res.ids, ["AAA3"])

    def test_bds_json_series_and_months(self):
        pq = svc()
        res = pq.execute("get(dividends(dates=range(-2y, 0d))) for(['AAA3'])", TODAY)
        self.assertEqual(res[0].rows()[0], {"ID": "AAA3", "DATE": "2025-11-26", "dividends": 0.5, "type": "JCP",
                                            "pay_date": "2025-12-18", "cum_date": "2025-11-25"})
        call = [c for c in pq.transport.calls if c[0] == "/api/xl/bds"][0][1]
        self.assertEqual((call["start"], call["end"]), ("2024-12-02", "2026-12-02"))
        self.assertEqual(res[0].meta["ingested_at"], "2026-12-01T10:00:00+00:00")
        res = pq.execute("get(fund_aum, fund_name) for(funds(['11111111000111']))", TODAY)
        self.assertEqual(res[0].rows(), [{"ID": "11111111000111", "DATE": "2026-10-31", "fund_aum": 100.0},
                                         {"ID": "11111111000111", "DATE": "2026-11-30", "fund_aum": 110.0}])
        self.assertEqual(res[1].rows(), [{"ID": "11111111000111", "fund_name": "Fundo X"}])
        res = pq.execute("get(deb_rate, h=deb_rate(dates=-30d), deb_issuer, t=deb_trade_price) for(['ABCD11'])", TODAY)
        self.assertEqual(res[0].rows(), [{"ID": "ABCD11", "deb_rate": 7.2}])
        self.assertEqual([r["h"] for r in res[1].rows()], [7.0, 7.2])
        self.assertEqual(res[2].rows(), [{"ID": "ABCD11", "deb_issuer": "Emissora"}])
        deb_calls = [c for c in pq.transport.calls if c[0] == "/api/deb/ABCD11"]
        self.assertEqual(sorted(c[1].get("days", "-") for c in deb_calls), ["-", "91"])  # point+history share a call

    def test_client_side_per(self):
        pq = svc()
        res = pq.execute("get(td_buy_rate(dates=range(-30d, 0d), per=W)) for(['t1'])", TODAY)
        self.assertEqual(res[0].rows(), [{"ID": "t1", "DATE": "2026-11-27", "td_buy_rate": 13.0},
                                         {"ID": "t1", "DATE": "2026-11-30", "td_buy_rate": 13.1}])
        res = pq.execute("get(td_buy_rate(dates=range(-30d, 0d), per=M)) for(['t1'])", TODAY)
        self.assertEqual(res[0].rows(), [{"ID": "t1", "DATE": "2026-11-30", "td_buy_rate": 13.1}])

    def test_currency_conversion(self):
        pq = svc()
        res = pq.execute("get(px_last(dates=range(-10d, 0d)), p=px_last, pe_ratio) for(['AAA3']) with(currency=USD)",
                         TODAY)
        # USD = BRL / PTAX of the date (last fixing on or before it): 11-26 → 5.0, 11-27 and later → 5.5
        self.assertEqual([round(r["px_last"], 6) for r in res[0].rows()], [2.0, round(11 / 5.5, 6), round(12 / 5.5, 6)])
        self.assertAlmostEqual(res["p"].rows()[0]["p"], 12 / 5.5)
        self.assertEqual(res[2].rows()[0]["pe_ratio"], 8.0)  # not money: unchanged
        res = pq.execute("get(p=px_last) for(['AAA3']) with(currency=EUR)", TODAY)
        self.assertAlmostEqual(res[0].rows()[0]["p"], 12 / 6.6)
        res = pq.execute("get(p=px_last) for(['SGS:432']) with(currency=USD)", TODAY)
        self.assertIn("currency of SGS:432 unknown", res[0].errors["SGS:432"])

    def test_threads_bounded_and_rows_without_pandas(self):
        pq = svc(max_workers=1)
        res = pq.execute("get(px_last) for(['AAA3', 'BBB4', 'CCC3'])", TODAY)
        self.assertEqual(len(res[0]), 3)
        self.assertEqual([r["ID"] for r in res[0]], ["AAA3", "BBB4", "CCC3"])

    def test_dig(self):
        d = {"a": [{"b": 1}, {"b": 2}]}
        self.assertEqual(fetch.dig(d, "a.-1.b"), 2)
        self.assertEqual(fetch.dig(d, "a.5.b"), None)
        self.assertEqual(fetch.dig(d, "x.y"), None)


@unittest.skipIf(HAVE_PANDAS, "pandas is installed")
class NoPandasTest(unittest.TestCase):
    def test_clear_errors(self):
        pq = svc()
        res = pq.execute("get(px_last) for(['AAA3'])", TODAY)
        self.assertEqual(res[0].rows(), [{"ID": "AAA3", "px_last": 12.0}])
        with self.assertRaises(pql.PandasMissing):
            res[0].df()
        with self.assertRaises(pql.PandasMissing):
            pq.execute("get(zscore(px_last)) for(['AAA3'])", TODAY)


# ------------------------------------------------------------------ calculations (pandas)

@unittest.skipUnless(HAVE_PANDAS, "pandas is not installed")
class CalcTest(unittest.TestCase):
    def setUp(self):
        self.pq = svc()

    def run_(self, text):
        return self.pq.execute(text, TODAY)

    def val(self, res, i=0):
        return {(r["ID"], r.get("DATE")): r[res[i].name] for r in res[i].rows()}

    def test_reducers(self):
        r = self.run_("get(a=avg(h), m=median(h), s=std(h), lo=min(h), hi=max(h), n=count(h), f=first(h), l=last(h), "
                      "pc=pct_chg(h), nc=net_chg(h), su=sum(h)) for(['AAA3', 'BBB4']) "
                      "with(dates=range(-10d, 0d))".replace("(h)", "(px_last)"))
        g = {res.name: {x["ID"]: x[res.name] for x in res.rows()} for res in r}
        self.assertEqual(g["a"], {"AAA3": 11.0, "BBB4": 19.0})
        self.assertEqual(g["m"], {"AAA3": 11.0, "BBB4": 19.0})
        self.assertAlmostEqual(g["s"]["AAA3"], 1.0)
        self.assertAlmostEqual(g["s"]["BBB4"], 2 ** 0.5)
        self.assertEqual((g["lo"], g["hi"]), ({"AAA3": 10.0, "BBB4": 18.0}, {"AAA3": 12.0, "BBB4": 20.0}))
        self.assertEqual(g["n"], {"AAA3": 3, "BBB4": 2})
        self.assertEqual((g["f"], g["l"]), ({"AAA3": 10.0, "BBB4": 20.0}, {"AAA3": 12.0, "BBB4": 18.0}))
        self.assertAlmostEqual(g["pc"]["AAA3"], 20.0)
        self.assertAlmostEqual(g["pc"]["BBB4"], -10.0)
        self.assertEqual(g["nc"], {"AAA3": 2.0, "BBB4": -2.0})
        self.assertEqual(g["su"], {"AAA3": 33.0, "BBB4": 38.0})
        self.assertTrue(all(x.kind == "point" for x in r))
        r = self.run_("get(avg(pe_ratio), median(pe_ratio)) for(['AAA3', 'BBB4', 'CCC3'])")
        self.assertEqual(r[0].rows(), [{"ID": "(all)", "avg(pe_ratio)": 10.0}])
        self.assertEqual(r[1].rows(), [{"ID": "(all)", "median(pe_ratio)": 10.0}])

    def test_series_functions(self):
        r = self.run_("get(d=diff(px_last), p=pct_diff(px_last), s=shift(px_last), r=rolling(px_last, 2, mean), "
                      "z=rolling(px_last, 2, zscore), zz=zscore(px_last)) for(['AAA3']) with(dates=range(-10d, 0d))")
        v = {x.name: [row[x.name] for row in x.rows()] for x in r}
        self.assertEqual(v["d"], [None, 1.0, 1.0])
        self.assertAlmostEqual(v["p"][1], 10.0)
        self.assertAlmostEqual(v["p"][2], (12 / 11 - 1) * 100)
        self.assertEqual(v["s"], [None, 10.0, 11.0])
        self.assertEqual(v["r"], [None, 10.5, 11.5])
        self.assertAlmostEqual(v["z"][1], (11 - 10.5) / (0.5 ** 0.5))
        self.assertEqual([round(x, 6) for x in v["zz"]], [-1.0, 0.0, 1.0])
        self.assertEqual(r[0].kind, "series")
        r = self.run_("get(diff(px_last(dates=range(-10d, 0d)), 2)) for(['AAA3'])")
        self.assertEqual([x[r[0].name] for x in r[0].rows()], [None, None, 2.0])
        with self.assertRaises(pql.QueryError):
            self.run_("get(diff(px_last)) for(['AAA3'])")
        with self.assertRaises(pql.QueryError):
            self.run_("get(rolling(px_last(dates=-10d), 2, 'variance')) for(['AAA3'])")

    def test_cross_section(self):
        r = self.run_("get(z=zscore(pe_ratio), r=rank(pe_ratio), rd=rank(pe_ratio, ascending=false), c=cut(pe_ratio, 3), "
                      "g=groupavg(pe_ratio, sector), gs=group(pe_ratio, sector, 'sum'), gc=groupcount(pe_ratio, sector))"
                      " for(['AAA3', 'BBB4', 'CCC3'])")
        g = {x.name: {row["ID"]: row[x.name] for row in x.rows()} for x in r}
        self.assertEqual({k: round(v, 6) for k, v in g["z"].items()}, {"AAA3": -1.0, "BBB4": 1.0, "CCC3": 0.0})
        self.assertEqual(g["r"], {"AAA3": 1.0, "BBB4": 3.0, "CCC3": 2.0})
        self.assertEqual(g["rd"], {"AAA3": 3.0, "BBB4": 1.0, "CCC3": 2.0})
        self.assertEqual(g["c"], {"AAA3": 1.0, "BBB4": 3.0, "CCC3": 2.0})
        self.assertEqual(g["g"], {"AAA3": 10.0, "BBB4": 10.0, "CCC3": 10.0})  # Energia (8+12)/2, Bancos 10
        self.assertEqual(g["gs"], {"AAA3": 20.0, "BBB4": 20.0, "CCC3": 10.0})
        self.assertEqual(g["gc"], {"AAA3": 2, "BBB4": 2, "CCC3": 1})
        r = self.run_("get(rank(px_last), cut(px_last, 2)) for(['AAA3', 'BBB4']) with(dates=range(-10d, 0d))")
        on_26 = {row["ID"]: row[r[0].name] for row in r[0].rows() if row["DATE"] == "2026-11-26"}
        self.assertEqual(on_26, {"AAA3": 1.0, "BBB4": 2.0})
        cut_30 = {row["ID"]: row[r[1].name] for row in r[1].rows() if row["DATE"] == "2026-11-30"}
        self.assertEqual(cut_30, {"AAA3": 1.0, "BBB4": 2.0})

    def test_group_series(self):
        r = self.run_("get(groupavg(px_last, sector)) for(['AAA3', 'BBB4', 'CCC3']) with(dates=range(-10d, 0d))")
        rows = {(x["ID"], x["DATE"]): x[r[0].name] for x in r[0].rows()}
        self.assertEqual(rows[("AAA3", "2026-11-26")], 15.0)  # Energia on 11-26: (10 + 20) / 2
        self.assertEqual(rows[("AAA3", "2026-11-27")], 11.0)  # only AAA3 has 11-27
        self.assertIn("CCC3", r[0].errors)  # no history for CCC3 in the fake

    def test_arithmetic_and_broadcast(self):
        r = self.run_("get(x=px_last / pe_ratio, y=px_last(dates=range(-10d, 0d)) - px_last, k=2 * pe_ratio + 1, "
                      "q=pe_ratio / 0) for(['AAA3', 'BBB4'])")
        g = {x.name: {(row["ID"], row.get("DATE")): row[x.name] for row in x.rows()} for x in r}
        self.assertEqual(g["x"], {("AAA3", None): 1.5, ("BBB4", None): 1.5})
        self.assertEqual(g["y"][("AAA3", "2026-11-26")], -2.0)
        self.assertEqual(g["y"][("BBB4", "2026-11-26")], 2.0)
        self.assertEqual(g["k"], {("AAA3", None): 17.0, ("BBB4", None): 25.0})
        self.assertEqual(g["q"], {("AAA3", None): None, ("BBB4", None): None})  # ±inf -> empty
        r = self.run_("get(c=pe_ratio > 9, both=(pe_ratio > 9) & (px_last < 20)) for(['AAA3', 'BBB4', 'NOPE3'])")
        g = {x.name: {row["ID"]: row[x.name] for row in x.rows()} for x in r}
        self.assertEqual(g["c"], {"AAA3": False, "BBB4": True, "NOPE3": None})
        self.assertEqual(g["both"], {"AAA3": False, "BBB4": True, "NOPE3": None})
        self.assertIn("NOPE3", r[0].errors)

    def test_filter_and_set_operations(self):
        pq = self.pq
        u = pq.univ.members("IBOV").filter(pq.data.market_cap() > 1e10)
        res = pq.execute(pql.Request(u, pq.data.px_last()), TODAY)
        self.assertEqual(res.ids, ["AAA3", "CCC3"])
        self.assertEqual(res.meta["filtered_out"], 1)
        res = pq.execute("get(px_last) for(filter(members(IBOV), market_cap > 1e10 and pe_ratio < 9))", TODAY)
        self.assertEqual(res.ids, ["AAA3"])
        u = (pq.univ.members("IBOV") - pq.univ.list(["BBB4"])) | pq.univ.list(["ZZZ3", "aaa3"])
        self.assertEqual(pq.execute(pql.Request(u, pq.data.px_last()), TODAY).ids, ["AAA3", "CCC3", "ZZZ3"])
        u = pq.univ.members("IBOV") & ["CCC3", "QQQ3"]
        self.assertEqual(pq.execute(pql.Request(u, pq.data.px_last()), TODAY).ids, ["CCC3"])
        with self.assertRaises(pql.QueryError):
            pq.execute(pql.Request(pq.univ.members("IBOV").filter(pq.data.px_last(dates="-5d") > 1),
                                   pq.data.px_last()), TODAY)

    def test_notebook_units(self):
        from unittest.mock import patch
        from pql.display import notebook_html

        with patch.dict(POINT["AAA3"], RAT_V1=569182000000.0, RAT_R1=0.264867):
            res = self.run_("get(cap=market_cap, profit=roe, pe_ratio) for(['AAA3','BBB4'])")
        frame = res.df()
        before = frame.to_csv()
        html = notebook_html(frame)
        self.assertIn("R$ 569,18 bi", html)
        self.assertIn("26,49%", html)
        self.assertIn("NaN", html)
        self.assertIn("8,00", html)
        self.assertIn("26,49%", notebook_html(res["profit"].df()))
        self.assertEqual(frame.to_csv(), before)
        self.assertEqual(frame.loc["AAA3", "profit"], 0.264867)
        self.assertNotIn("%</td>", notebook_html(frame * 100))
        with pandas.option_context("display.float_format", "{:.3f}".format):
            self.assertEqual(notebook_html(frame), frame._repr_html_())

    def test_notebook_currency_and_rates(self):
        from pql.display import notebook_html

        converted = self.run_("get(market_cap(currency='USD')) for(['AAA3'])")
        self.assertIn("US$ ", notebook_html(converted.df()))
        mixed = self.run_("get(market_cap) for(['AAA3', 'XYZ.US'])")
        self.assertNotIn("R$", notebook_html(mixed.df()))
        result = self.run_("get(px_last(dates=range(-10d,0d)), change=pct_chg(px_last(dates=range(-10d,0d))), "
                           "market_cap) for(['AAA3'])")
        html = notebook_html(result.df())
        self.assertIn("R$ 20,00 bi", html)
        self.assertIn(f"{result.df()['change'].iloc[0]:.2f}%".replace(".", ","), html)

    def test_notebook_html_registration(self):
        from unittest.mock import patch
        import pbqkernel
        try:
            from IPython.core.formatters import DisplayFormatter
        except ImportError:
            self.skipTest("needs IPython")
        formatter = DisplayFormatter()
        with patch("IPython.get_ipython") as shell, patch.object(pbqkernel, "setup_plotly"):
            shell.return_value.display_formatter = formatter
            pbqkernel.setup()
        frame = self.run_("get(market_cap) for(['AAA3'])").df()
        output, _ = formatter.format(frame)
        self.assertIn("R$ 20,00 bi", output["text/html"])
        self.assertNotIn("R$", output["text/plain"])

    def test_notebook_generic(self):
        from pql.display import notebook_html

        frame = pandas.DataFrame({"amount": [5.69182e11, 0.00000012], "text": ["<script>", "OK"]})
        html = notebook_html(frame)
        self.assertIn("569.182.000.000", html)
        self.assertIn("0,00000012", html)
        self.assertIn("&lt;script&gt;", html)

    def test_frames(self):
        r = self.run_("get(px_last(dates=range(-10d, 0d)), dividends(dates=-2y), pe_ratio, s=sector) "
                      "for(['AAA3', 'BBB4', 'CCC3'])")
        df = r[0].df()
        self.assertEqual(df.index.name, "ID")
        self.assertEqual(list(df.columns), ["DATE", "px_last"])
        self.assertEqual(str(df["DATE"].dtype)[:10], "datetime64")
        self.assertEqual(list(r[1].df().columns), ["DATE", "dividends", "type", "pay_date", "cum_date"])
        p = r[2].df()
        self.assertEqual(p.loc["CCC3", "pe_ratio"], 10.0)
        self.assertEqual(p.attrs["item"], "pe_ratio")
        c = pql.combined_df(r)
        self.assertEqual(list(c.columns), ["DATE", "px_last", "dividends", "pe_ratio", "s"])
        self.assertEqual(len(c.loc["AAA3"]), 5)  # 3 price dates + 2 dividend dates
        c = pql.combined_df(self.run_("get(px_last(dates=range(-10d, 0d)), pe_ratio) for(['AAA3', 'CCC3'])"))
        self.assertEqual(len(c.loc[["CCC3"]]), 1)  # no series row: one row with DATE = NaT and its point value
        self.assertTrue(c.loc[["CCC3"], "DATE"].isna().all())
        self.assertEqual(c.loc[["CCC3"], "pe_ratio"].iloc[0], 10.0)
        r = self.run_("get(px_last, pe_ratio) for(['AAA3', 'BBB4'])")
        c = r.df()
        self.assertEqual(list(c.columns), ["px_last", "pe_ratio"])
        self.assertEqual(c.loc["BBB4", "pe_ratio"], 12.0)


# ------------------------------------------------------------------ HTTP transport

class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/api/xl/bdp"):
            body, code = json.dumps({"error": "campo desconhecido: X"}).encode(), 400
        elif self.path.startswith("/api/members/IBOV"):
            body, code = json.dumps({"rows": [{"ticker": "AAA3"}]}).encode(), 200
        else:
            body, code = b"<html>", 200
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class TransportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_errors_and_json(self):
        t = pql.HttpTransport(self.url, timeout=5)
        self.assertEqual(t.get("/api/members/IBOV"), {"rows": [{"ticker": "AAA3"}]})
        with self.assertRaises(pql.PQLError) as cm:
            t.get("/api/xl/bdp", {"sec": "A", "fld": "X"})
        self.assertEqual(cm.exception.status, 400)
        self.assertIn("campo desconhecido", str(cm.exception))
        with self.assertRaises(pql.PQLError):
            t.get("/other")
        pq = pql.Service(url=self.url, timeout=5)
        res = pq.execute("get(px_last) for(members(IBOV))")
        self.assertEqual(res[0].errors, {"AAA3": "campo desconhecido: X"})

    def test_not_running(self):
        import socket
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        with self.assertRaises(pql.WorkerNotRunning):
            pql.HttpTransport(f"http://127.0.0.1:{port}", timeout=5).get("/api/health")

    def test_base_url(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"PERSONALBB_URL": "http://127.0.0.1:18141/"}, clear=False):
            self.assertEqual(pql.base_url(), "http://127.0.0.1:18141")
            self.assertEqual(pql.Service().transport.url, "http://127.0.0.1:18141")


if __name__ == "__main__":
    unittest.main()
