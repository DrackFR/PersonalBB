"""FactSet financial highlights: parsing, units, memory-only cache, no-store routes, ASK block, local-only key."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
from unittest import mock

from personalbb_worker import ai, docviewer, factset, store, vault
from personalbb_worker.net import SourceError


def _body(cols=(("Dec '26", "ESTIMATE"), ("Dec '25", "ACTUAL"), ("Dec '24", "ACTUAL"))):
    """A /financial-highlights answer shaped like FactSet's (newest column first)."""
    n = len(cols)
    head = {"cells": [None, *[c[0] for c in cols]], "rowType": "Header"}
    rows = [head,
            {"cells": ["Revenue", *[str(100 + i) for i in range(n)]], "rowMetadata": {"scale": {"value": 6}}},
            {"cells": ["Gross Margin (%)", *[30.0] * n]},
            {"cells": ["EBITDA", *[50.0 - i for i in range(n)]]},
            {"cells": ["EPS (Diluted)", *[2.5] * n], "rowMetadata": {"scale": {"value": 0}}},
            {"cells": ["Dividend Per Share", 1.0, None, 0.5][: n + 1]},
            {"cells": ["Total Liabilities", *[700.0] * n]},  # money with no scale flag
            {"cells": ["Current Ratio", *[1.5] * n]},
            {"cells": ["Days Sales Outstanding", *[36.0] * n]},
            {"cells": ["Tier 1 Ratio", *[14.7] * n]},
            {"cells": ["Revenue/EMPs", *[4_000_000.0] * n]},
            {"cells": ["Gross Margin (%)", *[99.0] * n]}]  # FactSet repeats margin rows: the first one wins
    return {"data": {"tables": {"main": {"data": {
        "columnMetadata": {str(i + 1): {"items": {"category": {"value": c[1]}}} for i, c in enumerate(cols)},
        "rows": rows,
        "tableMetadata": {"currencyCode": {"value": "BRL"}, "currencySymbol": {"value": "R$"},
                          "periodicity": {"value": "ANN"}, "sources": {"value": ["FactSet Fundamentals", "FactSet Estimates"]},
                          "notes": {"value": ["All figures based on Standardized GAAP/IFRS."]}}}}}},
        "meta": {"fsymId": "B6WRPM-R", "requestId": "PETR4-BR", "entityType": "PUBLIC_COMPANY", "industry": "OG"}}


def _keys(user="TEST-1", key="SECRETKEY123"):
    return mock.patch.object(factset.secrets, "get", side_effect=lambda n: {factset.USER: user, factset.KEY: key}.get(n, ""))


class Ids(unittest.TestCase):
    def test_mapping(self):
        self.assertEqual(factset.fs_id("petr4"), "PETR4-BR")
        self.assertEqual(factset.fs_id("TAEE11"), "TAEE11-BR")
        self.assertEqual(factset.fs_id("B3SA3"), "B3SA3-BR")  # a digit inside the root
        self.assertEqual(factset.fs_id("M1TA34"), "M1TA34-BR")
        self.assertEqual(factset.fs_id("AAPL.US"), "AAPL-US")
        self.assertEqual(factset.fs_id("nvda"), "NVDA-US")  # a bare US ticker, as W rows may carry it
        self.assertEqual(factset.fs_id("VOD-GB"), "VOD-GB")
        for bad in ("BTCUSD.CRYPTO", "SAP.DE.YF", ""):
            with self.assertRaises(LookupError):
                factset.fs_id(bad)


class Parse(unittest.TestCase):
    def test_periods_units_and_dedupe(self):
        d = factset.parse_highlights(_body())
        self.assertEqual([(p["fy"], p["kind"]) for p in d["periods"]], [(2024, "actual"), (2025, "actual"), (2026, "estimate")])
        rows = {r["key"]: r for r in d["rows"]}
        self.assertEqual(rows["revenue"]["values"], [102e6, 101e6, 100e6])  # millions -> units, oldest first
        self.assertEqual(rows["gross_margin_pct"]["unit"], "pct")
        self.assertAlmostEqual(rows["gross_margin_pct"]["values"][0], 0.30)  # first block, as a fraction
        self.assertEqual(rows["eps_diluted"]["unit"], "per_share")
        self.assertEqual(rows["eps_diluted"]["values"], [2.5, 2.5, 2.5])
        self.assertEqual(rows["dividend_per_share"]["values"], [0.5, None, 1.0])
        self.assertEqual(rows["total_liabilities"]["values"][0], 700e6)
        self.assertEqual(rows["current_ratio"]["unit"], "x")
        self.assertEqual(rows["days_sales_outstanding"]["unit"], "days")
        self.assertAlmostEqual(rows["tier_1_ratio"]["values"][0], 0.147)
        self.assertEqual(rows["revenue_emps"]["values"][0], 4_000_000.0)
        self.assertEqual(d["currency"], "BRL")
        self.assertFalse(d["no_coverage"])

    def test_no_coverage(self):
        d = factset.parse_highlights({"data": {"tables": {"main": {"data": {"rows": [],
                                     "tableMetadata": {"currencyCode": {"value": "@NA"}}}}}},
                                     "meta": {"fsymId": None, "noCoverage": True, "message": "not covered"}})
        self.assertTrue(d["no_coverage"])
        self.assertIsNone(d["currency"])
        self.assertEqual(d["rows"], [])


class MemoryOnly(unittest.TestCase):
    def setUp(self):
        factset.clear()

    def _kv_rows(self):
        return store.one("SELECT COUNT(*) AS n FROM kv")["n"]

    def test_cache_in_memory_and_nothing_in_sqlite(self):
        before = self._kv_rows()
        with _keys(), mock.patch.object(factset, "get_json", return_value=_body()) as g:
            a = factset.highlights("PETR4", 2, 1)
            b = factset.highlights("PETR4", 2, 1)
        self.assertEqual(g.call_count, 1)
        self.assertEqual(a["rows"], b["rows"])
        self.assertTrue(a["ephemeral"])
        self.assertEqual(self._kv_rows(), before)  # never written to the sqlite kv cache
        hdr = g.call_args.kwargs["headers"]
        self.assertTrue(hdr["Authorization"].startswith("Basic "))
        self.assertNotIn("SECRETKEY123", g.call_args.args[0])  # the key never travels in the URL

    def test_cache_expires_and_is_bounded(self):
        with _keys(), mock.patch.object(factset, "get_json", return_value=_body()) as g, \
                mock.patch.object(factset, "TTL_S", 0):
            factset.highlights("PETR4", 2, 1)
            factset.highlights("PETR4", 2, 1)
        self.assertEqual(g.call_count, 2)
        with _keys(), mock.patch.object(factset, "get_json", return_value=_body()), \
                mock.patch.object(factset, "MAX_ENTRIES", 3):
            for t in ("AAAA3", "BBBB3", "CCCC3", "DDDD3", "EEEE3"):
                factset.highlights(t, 2, 1)
            self.assertLessEqual(len(factset._cache), 3)

    def test_missing_key(self):
        with _keys("", ""), self.assertRaises(SourceError):
            factset.highlights("PETR4")

    def test_http_errors_explained(self):
        for status, words in ((401, "IP"), (403, "licenciado"), (400, "identificador")):
            factset.clear()
            with _keys(), mock.patch.object(factset, "get_json", side_effect=SourceError("FactSet", f"HTTP {status}", status)):
                with self.assertRaises(SourceError) as cm:
                    factset.highlights("PETR4")
            self.assertIn(words, str(cm.exception))


class Derived(unittest.TestCase):
    def setUp(self):
        factset.clear()

    def test_consensus_maps_to_estimate_metrics(self):
        with _keys(), mock.patch.object(factset, "get_json", return_value=_body()):
            c = factset.consensus("PETR4")
        got = {(i["metric"], i["period"]): i for i in c["items"]}
        self.assertEqual(got[("receita", "2026")]["value"], 100e6)
        self.assertEqual(got[("receita", "2026")]["kind"], "estimate")
        self.assertEqual(got[("lpa", "2025")]["kind"], "actual")
        self.assertNotIn(("dps", "2025"), got)  # null cells are left out
        self.assertNotIn("ebit", {i["metric"] for i in c["items"]})  # row absent from the layout

    def test_forward_fy1_fy2_and_per_ticker_errors(self):
        two = _body((("Dec '27", "ESTIMATE"), ("Dec '26", "ESTIMATE"), ("Dec '25", "ACTUAL")))

        def fake(url, source, headers=None):
            if "XXXX3" in url:
                raise SourceError("FactSet", "HTTP 400", 400)
            return two
        with _keys(), mock.patch.object(factset, "get_json", side_effect=fake):
            f = factset.forward(["PETR4", "petr4", "XXXX3", "BTC.CRYPTO"])
        items = {i["ticker"]: i for i in f["items"]}
        self.assertEqual(list(items), ["PETR4", "XXXX3", "BTC.CRYPTO"])  # deduplicated, order kept
        self.assertEqual(items["PETR4"]["fy1"]["fy"], 2026)
        self.assertEqual(items["PETR4"]["fy2"]["fy"], 2027)
        self.assertEqual(items["PETR4"]["fy1"]["revenue"], 101e6)
        self.assertEqual(items["PETR4"]["fy1"]["eps_diluted"], 2.5)
        self.assertIn("identificador", items["XXXX3"]["error"])
        self.assertIn("error", items["BTC.CRYPTO"])


class Guards(unittest.TestCase):
    def test_routes_are_no_store_raw(self):
        factset.clear()
        with _keys(), mock.patch.object(factset, "get_json", return_value=_body()):
            out = factset.h_highlights({}, "PETR4")
        self.assertIsInstance(out, docviewer.Raw)
        self.assertIn("no-store", out.headers["Cache-Control"])
        self.assertEqual(json.loads(out.body)["fs_id"], "PETR4-BR")

    def test_ask_can_never_call_factset(self):
        for path in ("/api/factset/fh/PETR4", "/api/factset/consensus/PETR4", "/api/factset/forward", "/api/factset/status"):
            self.assertIsNotNone(ai.route_allowed(path, {}, True), path)
        with self.assertRaises(PermissionError):
            ai.api_get("/api/factset/fh/PETR4", True)

    def test_key_names_stay_local(self):
        self.assertTrue(factset.USER.startswith(vault.LOCAL_ONLY))
        self.assertTrue(factset.KEY.startswith(vault.LOCAL_ONLY))


if __name__ == "__main__":
    unittest.main()
