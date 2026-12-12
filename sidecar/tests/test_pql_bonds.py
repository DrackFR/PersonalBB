import _isolation  # noqa: F401  (must come first: pins state/data dirs to a temp folder)

"""pql.bonds (indexer labels, reference NTN-B, spread, pair matrix with coverage, list building) and bond
identification in pql.lists (ISIN -> debenture code, Tesouro symbols, FIGI/CUSIP). No network: a fake transport."""

import sys
import threading
import unittest
from datetime import date, timedelta
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / "src" / "personalbb_worker" / "pbq" / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

import pql  # noqa: E402
from pql import bonds, lists  # noqa: E402

try:
    import ipywidgets  # noqa: F401
    HAVE_WIDGETS = True
except ImportError:
    HAVE_WIDGETS = False


def days(n, start="2026-01-05"):
    d0 = date.fromisoformat(start)
    return [(d0 + timedelta(days=i)).isoformat() for i in range(n)]


class FakeTransport:
    def __init__(self, handler):
        self.handler, self.calls, self.timeout = handler, [], 5
        self._lock = threading.Lock()

    def get(self, path, query=None, timeout=None):
        with self._lock:
            self.calls.append((path, dict(query or {})))
        return self.handler(path, dict(query or {}))


def worker(path, q):
    if path == "/api/deb":
        rows = [{"code": "PETR17", "issuer": "PETROBRAS", "isin": "BRPETRDBS0B4", "maturity": "2029-09-15",
                 "index": "IPCA", "indexer": "IPCA + 3,6%", "outstanding": 2e9, "anbima_rate": 7.2, "anbima_label": "IPCA + 3,6%"},
                {"code": "VALE38", "issuer": "VALE", "isin": "BRVALEDBS028", "maturity": "2040-01-15", "index": "DI",
                 "indexer": "DI + 1,2%", "outstanding": 5e9, "anbima_rate": 1.3, "anbima_label": "DI + 1,2%"},
                {"code": "XPTO11", "issuer": "XPTO", "maturity": "2027-01-15", "index": "DI", "indexer": "105% DI",
                 "outstanding": 1e8, "anbima_rate": None}]
        term = (q.get("q") or "").upper()
        if term.startswith("BR"):
            rows = [r for r in rows if r.get("isin") == term]
        return {"rows": rows}
    if path == "/api/tesouro":
        return {"titles": [{"symbol": "tesouro-ipca-15052035", "name": "Tesouro IPCA+ 2035", "indexer": "ipca"},
                           {"symbol": "tesouro-prefixado-01012029", "name": "Tesouro Prefixado 2029", "indexer": "prefixado"}]}
    if path == "/api/tesouro/history":
        if q.get("title") == "tesouro-ipca-com-juros-semestrais-15082030":
            return {"name": "Tesouro IPCA+ com Juros Semestrais 2030", "points": [{"date": "2026-11-30", "buy_rate": 7.0}]}
        return {"points": []}
    if path.startswith("/api/deb/"):
        code = path.rsplit("/", 1)[1]
        if code in ("PETR17", "VALE38"):
            return {"terms": {"issuer": {"PETR17": "PETROBRAS", "VALE38": "VALE"}[code]}, "anbima": [], "trades": []}
        raise pql.PQLError(f"HTTP 404 on {path}: não encontrado", 404, path, {"error": f"{code}: não encontrado"})
    raise pql.PQLError(f"HTTP 404 on {path}", 404, path, {"error": "rota desconhecida"})


def svc():
    t = FakeTransport(worker)
    return pql.Service(transport=t, max_workers=2), t


class IndexerTest(unittest.TestCase):
    def test_labels(self):
        cases = {"IPCA + 6,5%": "ipca", "IPCA": "ipca", "DI + 1,2%": "di_spread", "CDI + 0,9%": "di_spread",
                 "105% do DI": "di_pct", "100% DI": "di_pct", "IGP-M + 5%": "igpm", "12,5% a.a. (pré)": "pre",
                 "PRÉ": "pre", "": None, None: None, "XYZ": None}
        for label, want in cases.items():
            with self.subTest(label):
                self.assertEqual(bonds.indexer(label), want)

    def test_ntnb_symbols_and_tesouro(self):
        self.assertEqual(bonds.ntnb_symbols("2035-05-15"),
                         ["tesouro-ipca-com-juros-semestrais-15052035", "tesouro-ipca-15052035"])
        self.assertEqual(bonds.ntnb_symbols(None), [])
        self.assertTrue(bonds.is_tesouro("TESOURO-IPCA-15052035"))
        self.assertFalse(bonds.is_tesouro("PETR17"))
        self.assertEqual(set(bonds.METRICS), {"rate", "spread", "price", "pct_par", "duration", "trade"})


class SpreadAndPairsTest(unittest.TestCase):
    def test_spread_by_indexer(self):
        rate = [("2026-01-05", 7.0), ("2026-01-06", 7.2)]
        ntnb = [("2026-01-02", 6.0), ("2026-01-06", 6.1)]
        self.assertEqual([round(v, 6) for _, v in bonds.spread(rate, "ipca", ntnb)], [1.0, 1.1])
        self.assertEqual(bonds.spread(rate, "di_spread"), rate)
        self.assertEqual(bonds.spread(rate, "di_pct", ntnb), [])
        self.assertEqual(bonds.spread(rate, "ipca"), [])

    def test_diff_and_coverage(self):
        a = list(zip(days(10), range(10)))
        b = list(zip(days(10)[5:], [1.0] * 5))
        d = bonds.diff(a, b)
        self.assertEqual(d[0], (days(10)[5], 4.0))
        self.assertEqual(len(d), 5)
        cov = bonds.coverage(a, b)
        self.assertEqual((cov["a"], cov["b"], cov["common"], cov["first"]), (10, 5, 5, days(10)[5]))
        self.assertEqual(bonds.coverage(a, b, window=3)["common"], 3)

    def test_pair_matrix_diff_and_z_with_coverage(self):
        n = 40
        a = list(zip(days(n), [7.0 + 0.01 * i for i in range(n)]))
        b = list(zip(days(n), [6.0] * (n - 1) + [5.0]))
        c = list(zip(days(n)[-5:], [5.0] * 5))  # only 5 dates: no z against anyone
        m = bonds.pair_matrix({"A": a, "B": b, "C": c, "D": []}, window=30, mode="diff")
        self.assertEqual(m["ids"], ["A", "B", "C", "D"])
        self.assertAlmostEqual(m["values"][0][1], a[-1][1] - 5.0)
        self.assertAlmostEqual(m["values"][1][0], -m["values"][0][1])
        self.assertIsNone(m["values"][0][0])
        self.assertIsNone(m["values"][0][3])
        self.assertEqual(m["coverage"][0][1], 30)
        self.assertEqual(m["coverage"][0][2], 5)
        self.assertIn("D: sem dados / no data", m["notes"])
        z = bonds.pair_matrix({"A": a, "B": b, "C": c}, window=30, mode="z", min_obs=20)
        self.assertGreater(z["values"][0][1], 3)
        self.assertAlmostEqual(z["values"][1][0], -z["values"][0][1])
        self.assertIsNone(z["values"][0][2])  # 5 common dates < 20
        self.assertTrue(any(note.startswith("2 pares") for note in z["notes"]), z["notes"])


class ListBuildingTest(unittest.TestCase):
    def test_search_pick_and_tesouro(self):
        pq, t = svc()
        rows = bonds.search(pq, "PETR4", index="IPCA", all=True)
        self.assertEqual(t.calls[-1], ("/api/deb", {"q": "PETR4", "index": "IPCA", "all": "1"}))
        self.assertEqual(len(rows), 3)
        today = date(2026, 12, 1)
        self.assertEqual([r["code"] for r in bonds.pick(rows, years=(1, 5), today=today)], ["PETR17"])
        self.assertEqual([r["code"] for r in bonds.pick(rows, with_rate=True, today=today)], ["VALE38", "PETR17"])
        self.assertEqual([r["code"] for r in bonds.pick(rows, kinds={"di_spread", "di_pct"}, limit=1)], ["VALE38"])
        self.assertAlmostEqual(bonds.years_to("2027-12-01", today), 365 / 365.25)
        self.assertEqual([r["symbol"] for r in bonds.tesouro(pq, "ipca")], ["tesouro-ipca-15052035"])


class IdentifyBondsTest(unittest.TestCase):
    def test_codes_isins_tesouro_and_unsupported_ids(self):
        pq, _ = svc()
        ids = ["PETR17", "BRVALEDBS028", "ZZZZ99", "tesouro-ipca-15052035", "tesouro-ipca-com-juros-semestrais-15082030",
               "tesouro-ipca-15052099", "BBG000BLNNH6", "037833100"]
        rows = {r["id"]: r for r in lists.identify(pq, ids, "bond")}
        self.assertEqual([r["id"] for r in lists.identify(pq, ids, "bond")], ids)
        self.assertEqual((rows["PETR17"]["ok"], rows["PETR17"]["name"], rows["PETR17"]["code"]), (True, "PETROBRAS", "PETR17"))
        self.assertEqual((rows["BRVALEDBS028"]["ok"], rows["BRVALEDBS028"]["code"]), (True, "VALE38"))
        self.assertIn("VALE38", rows["BRVALEDBS028"]["note"])
        self.assertFalse(rows["ZZZZ99"]["ok"])
        self.assertIn("não encontrado", rows["ZZZZ99"]["note"])
        self.assertEqual(rows["tesouro-ipca-15052035"]["name"], "Tesouro IPCA+ 2035")
        off = rows["tesouro-ipca-com-juros-semestrais-15082030"]
        self.assertTrue(off["ok"])
        self.assertIn("histórico", off["note"])
        self.assertFalse(rows["tesouro-ipca-15052099"]["ok"])
        for i in ("BBG000BLNNH6", "037833100"):
            self.assertFalse(rows[i]["ok"])
            self.assertIn("FIGI/CUSIP", rows[i]["note"])
        self.assertEqual(lists.kind_of("TESOURO-IPCA-15052035"), "tesouro")
        self.assertTrue(lists.summary(list(rows.values())).startswith("4 identificados · 4 não encontrados"))

    @unittest.skipUnless(HAVE_WIDGETS, "ipywidgets not importable")
    def test_list_field_codes_resolve_isins(self):
        pq, _ = svc()
        f = pql.ui.ListField("Bonds", kind="bond", identify=pq, value="PETR17\nBRVALEDBS028\nZZZZ99\nVALE38")
        self.assertEqual(f.codes, ["PETR17", "VALE38"])  # ISIN resolved, unknown dropped, repeat removed
        self.assertEqual(f.unknown, ["ZZZZ99"])
        g = pql.ui.ListField("Bonds", kind="bond", value="A1B2\nC3D4")
        self.assertEqual(g.codes, ["A1B2", "C3D4"])

    @unittest.skipUnless(HAVE_WIDGETS, "ipywidgets not importable")
    def test_matrix_update_changes_format_and_redraws(self):
        seen = []
        m = pql.ui.Matrix(([[None, 1.5], [-1.5, None]], ["A", "B"], ["A", "B"]), fmt="num2", heat=3)
        m.on_cell(lambda a, b, v: seen.append((a, b, v)))
        m.select("A", "B")
        m.update(([[None, 2.0], [-2.0, None]], ["A", "B"], ["A", "B"]), fmt="z", title="z-score")
        self.assertEqual(seen, [("A", "B", 1.5), ("A", "B", 2.0)])
        self.assertEqual((m.fmt, m.title), ("z", "z-score"))
        self.assertIn("z-score", m.html.value)


if __name__ == "__main__":
    unittest.main()
