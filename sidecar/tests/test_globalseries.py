"""globalseries: prefix registry behind SERIES/ECON/CALC for the connectors ported from FinceptTerminal.

No network: provider modules are replaced by fakes; a separate check imports every real provider module and
verifies it honours the contract (constants, callables, example ids in the SERIES/CALC alphabet)."""

from _isolation import TMP as _TMP  # noqa: F401

import importlib
import re
import types
import unittest
from unittest import mock

from personalbb_worker import app, config, ecst, globalseries
from personalbb_worker.net import SourceError

# what /api/series/<id> accepts after upper-casing; the UI %-encodes, so Yahoo's ^ and = also arrive intact
ROUTE_ID = re.compile(r"^[A-Z]+:[A-Z0-9_.\-^=]+$")


def _fake(prefix, key=None, required=True, rows=None, boom=None):
    m = types.SimpleNamespace(SOURCE=f"Fake {prefix}", PREFIX=prefix, KEY=key, KEY_REQUIRED=required,
                              EXAMPLES=[(f"{prefix}:X1", "ex pt", "ex en")])
    m.series = lambda code, years: {"id": f"{prefix}:{code}", "label": "fake", "unit": "", "freq": "M",
                                    "obs": [{"date": "2026-01-01", "value": 1.0}], "source": m.SOURCE, "url": "",
                                    "ingested_at": "2026-11-09T00:00:00+00:00", "stale": False, "error": None}

    def search(text, limit=12):
        if boom:
            raise boom
        return rows or []
    m.search = search
    return m


class RegistryTest(unittest.TestCase):
    def setUp(self):
        self.fakes = {"WB": _fake("WB", rows=[{"id": "WB:A.BRA", "code": "A.BRA", "name": "a"}]),
                      "DBN": _fake("DBN", boom=SourceError("DBnomics", "HTTP 503")),
                      "BEA": _fake("BEA", key="BEA_API_KEY", rows=[{"id": "BEA:X", "code": "X", "name": "x"}]),
                      "BLS": _fake("BLS", key="BLS_API_KEY", required=False, rows=[{"id": "BLS:Y", "code": "Y", "name": "y"}])}
        self.p = mock.patch.object(globalseries, "PROVIDERS", {k: k.lower() for k in self.fakes})
        self.m = mock.patch.object(globalseries, "module", side_effect=lambda p: self.fakes[p.upper()])
        self.p.start()
        self.m.start()
        self.addCleanup(self.p.stop)
        self.addCleanup(self.m.stop)

    def test_series_dispatch_through_ecst_and_app(self):
        s = ecst.series("WB", "NY.GDP.MKTP.KD.ZG.BRA", 5)
        self.assertEqual(s["id"], "WB:NY.GDP.MKTP.KD.ZG.BRA")
        with mock.patch.object(config, "MODE", "live"):
            self.assertEqual(app._series("DBN:IMF.IFS.M.BR.PCPI_IX", 5)["source"], "Fake DBN")
        self.assertRaisesRegex(ValueError, "WB:", ecst.series, "NOPE", "1", 5)
        self.assertRaisesRegex(ValueError, "código", globalseries.series, "WB", "", 5)

    def test_search_skips_keyless_required_and_reports_errors(self):
        with mock.patch.object(config, "BEA_API_KEY", ""), mock.patch.object(config, "BLS_API_KEY", ""):
            rows, errors = globalseries.search("gdp")
        ids = [r["id"] for r in rows]
        self.assertIn("WB:A.BRA", ids)
        self.assertIn("BLS:Y", ids)        # key optional -> still searched
        self.assertNotIn("BEA:X", ids)     # key required and missing -> skipped silently
        self.assertEqual(list(errors), ["Fake DBN"])
        self.assertIn("503", errors["Fake DBN"])
        with mock.patch.object(config, "BEA_API_KEY", "k"):
            self.assertIn("BEA:X", [r["id"] for r in globalseries.search("gdp")[0]])

    def test_catalogue(self):
        with mock.patch.object(config, "BEA_API_KEY", ""):
            cat = {c["prefix"]: c for c in globalseries.h_catalogue({})["providers"]}
        self.assertTrue(cat["BEA"]["key_required"])
        self.assertFalse(cat["BEA"]["key_set"])
        self.assertFalse(cat["BLS"]["key_required"])
        self.assertEqual(cat["WB"]["examples"][0]["id"], "WB:X1")

    def test_ecst_search_merges_global_rows(self):
        with mock.patch.object(ecst, "sgs_search", return_value=[]), mock.patch.object(ecst, "ipea_search", return_value=[]), \
                mock.patch.object(ecst, "fred_search", return_value=[]), mock.patch.object(config, "BEA_API_KEY", ""):
            r = ecst.search("zzz")
        self.assertIn("WB:A.BRA", [x["id"] for x in r["results"]])
        self.assertIn("Fake DBN", r["errors"])


class ContractTest(unittest.TestCase):
    """Every real provider module honours the contract (runs only for modules present in this checkout)."""

    def test_modules(self):
        for prefix, name in globalseries.PROVIDERS.items():
            with self.subTest(prefix=prefix):
                try:
                    m = importlib.import_module(f"personalbb_worker.sources.{name}")
                except ModuleNotFoundError:
                    continue  # provider not in this checkout
                self.assertEqual(m.PREFIX, prefix)
                self.assertTrue(m.SOURCE)
                self.assertTrue(callable(m.series))
                self.assertTrue(callable(m.test))
                key = getattr(m, "KEY", None)
                if key:
                    self.assertIn(key, config.SECRET_NAMES)
                self.assertTrue(m.EXAMPLES)
                for ex in ([] if getattr(m, "USER_DEFINED", False) else m.EXAMPLES):
                    self.assertTrue(ROUTE_ID.match(ex[0].upper()), ex[0])
                    self.assertTrue(ex[0].upper().startswith(prefix + ":"), ex[0])


if __name__ == "__main__":
    unittest.main()
