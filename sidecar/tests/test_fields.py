"""FLDS data dictionary: catalogue built from the owning modules, unique ids, accent-free search."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest

from personalbb_worker import fields


class FieldsTest(unittest.TestCase):
    def test_catalogue_is_complete_and_unique(self):
        items = fields.catalogue()
        ids = [it["id"] for it in items]
        self.assertEqual(len(ids), len(set(ids)))
        for want in ("TOT_RETURN", "SGS:432", "FRED:DGS10", "FOCUS:IPCA", "RAT_R1", "COMP_PE"):
            self.assertIn(want, ids)
        self.assertTrue(all(it["function"] for it in items))

    def test_search_ignores_accents_and_case(self):
        r = fields.h_fields({"q": "cambio"})
        self.assertIn("FOCUS:CAMBIO", [it["id"] for it in r["items"]])
        self.assertIn("DY_12M", [it["id"] for it in fields.h_fields({"q": "dividendo"})["items"]])
        r = fields.h_fields({"q": "liquida divida"})
        self.assertTrue(r["items"])
        self.assertLess(len(r["items"]), r["total"])

    def test_category_filter(self):
        r = fields.h_fields({"cat": "Carteira"})
        self.assertTrue(r["items"])
        self.assertTrue(all(it["category"] == "Carteira" for it in r["items"]))


if __name__ == "__main__":
    unittest.main()
