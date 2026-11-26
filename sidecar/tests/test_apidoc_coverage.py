"""APIDOC: parameter inference through helpers and docstrings, ROUTE_DOCS fallbacks, and coverage of every route
added in Etapas 2–5 (summary present; Etapa 5 modules checked before they are wired)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest

from personalbb_worker import apidoc, brfactors, seasstats

ETAPA_2_4 = {"drawings", "paper", "salt", "garch", "regimes", "quotes", "curveanalytics", "ai", "cycles", "inflation",
             "credit", "usdmon", "flow", "liquidity", "regimemap", "volcones", "exposure", "scenarios", "anomalies",
             "corrmap", "drawsignal", "rrg", "risk", "curves"}


def _years(q):
    return int(q.get("years") or 5)


def _outer(q):
    return _years(q) + int(q.get("n") or 1)


def handler(q, ticker):
    k = _int(q, "k", 4)  # noqa: F821 — never called, only introspected
    return _outer(q), k


class InferenceTest(unittest.TestCase):
    def test_fields_and_helpers(self):
        it = apidoc.describe("GET", r"^/api/x/([A-Z]+)$", handler)
        self.assertEqual(it["path"], "/api/x/{ticker}")
        self.assertEqual(set(it["query"]), {"k", "n", "years"})        # helper(q, "k"), two levels of helpers

    def test_doc_params(self):
        doc = "Summary line.\n\nq: years= 1–30 (default 10); n= universe size, 40–150; mode= TODAY|PIT"
        self.assertEqual(apidoc._doc_params(doc), {"years": "1–30 (default 10)", "n": "universe size, 40–150", "mode": "TODAY|PIT"})
        self.assertEqual(apidoc._doc_params("IV surface. q: n= (expiries), weekly=1, min_du=3"),
                         {"n": "(expiries)", "weekly": "1", "min_du": "3"})
        self.assertEqual(apidoc._doc_params("no parameters here"), {})

    def test_route_docs_fill_missing_docstring(self):
        def bare(q):
            return q.get("years")
        it = apidoc.describe("GET", r"^/api/credit$", bare)          # path known to ROUTE_DOCS, no docstring
        self.assertTrue(it["summary"].startswith("CRED"))
        self.assertEqual(it["doc_source"], "apidoc")
        it = apidoc.describe("GET", r"^/api/garch/([A-Za-z0-9._^=\-]+)$", lambda q, ticker: None)
        self.assertIn("years", it["query"])                            # documented parameter added to the list
        self.assertIn("years", it["params_doc"])

    def test_docstring_wins(self):
        def documented(q):
            """Own summary.

            q: years= mine"""
            return q
        it = apidoc.describe("GET", r"^/api/credit$", documented)
        self.assertEqual(it["summary"], "Own summary.")
        self.assertEqual(it["params_doc"]["years"], "mine")
        self.assertEqual(it["doc_source"], "docstring")


class CoverageTest(unittest.TestCase):
    def test_every_etapa_2_4_route_documented(self):
        r = apidoc.routes()
        missing = [f"{x['method']} {x['path']}" for x in r["routes"] if x["module"] in ETAPA_2_4 and not x["summary"]]
        self.assertEqual(missing, [])
        self.assertEqual(r["coverage"]["total"], r["count"])

    def test_route_docs_keys_exist(self):
        paths = {f"{x['method']} {x['path']}" for x in apidoc.routes()["routes"]}
        self.assertEqual(sorted(k for k in apidoc.ROUTE_DOCS if k not in paths), [])

    def test_new_modules_self_documented(self):
        self.assertEqual(apidoc.audit([brfactors, seasstats]), [])
        it = apidoc.describe("GET", brfactors.ROUTES_GET[0][0], brfactors.ROUTES_GET[0][1])
        self.assertTrue({"window", "n", "mode", "split", "ticker", "mkt", "value"} <= set(it["query"]))
        it = apidoc.describe("GET", seasstats.ROUTES_GET[0][0], seasstats.ROUTES_GET[0][1])
        self.assertEqual(it["path"], "/api/seas/sig/{ticker}")
        self.assertEqual(set(it["query"]), {"years", "adj"})


if __name__ == "__main__":
    unittest.main()
