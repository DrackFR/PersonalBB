"""TEV (tev.py): active-risk report of a portfolio vs a B3 index on the PBB-BR1 model, offline on a synthetic market."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from contextlib import ExitStack

import pa_fixture as fx
from personalbb_worker import tev


class TevHandlerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fx.model()

    def _run(self, **q):
        with ExitStack() as st:
            fx.patched(st)
            return tev.h_tev(q)

    def test_report_adds_up(self):
        r = self._run()
        s = r["summary"]
        self.assertGreater(s["te"], 0.0)
        self.assertAlmostEqual(s["factor_share"] + s["spec_share"], 1.0, places=9)
        self.assertAlmostEqual(sum(x["ctev"] for x in r["securities"]), 1.0, places=9)
        self.assertAlmostEqual(sum(c["ctev"] for c in r["classes"]), 1.0, places=9)
        self.assertAlmostEqual(sum(g["ctev"] for g in r["groups"]), s["factor_share"], places=9)
        self.assertAlmostEqual(sum(f["ctev"] for f in r["factors"]), s["factor_share"], places=9)
        self.assertEqual(r["bench"]["code"], "IBOV")
        self.assertEqual(r["bench"]["included"], 30)
        self.assertEqual(r["portfolio"]["n"], 7)
        self.assertEqual(r["portfolio"]["excluded"], [])
        # active weights: portfolio minus benchmark, over the union
        self.assertAlmostEqual(sum(x["active"] for x in r["securities"]), 0.0, places=9)

    def test_foreign_holding_through_observed_factors(self):
        r = self._run()
        sec = {x["ticker"]: x for x in r["securities"]}
        f = sec[fx.FOREIGN]
        self.assertEqual(f["kind"], "foreign")
        self.assertFalse(f["in_model"])
        self.assertGreater(f["ctev"], 0.0)

    def test_history_and_change(self):
        r = self._run()
        self.assertGreaterEqual(len(r["history"]), 5)
        self.assertEqual(r["history"][-1]["date"], r["as_of"])
        self.assertAlmostEqual(r["history"][-1]["te"], r["summary"]["te"], places=12)
        ch = r["change"]
        self.assertIsNotNone(ch)
        self.assertAlmostEqual(ch["te_to"], r["summary"]["te"], places=12)
        self.assertAlmostEqual(ch["holdings_effect"] + ch["model_effect"], ch["delta"], places=12)
        frm = r["history"][0]["date"]
        r2 = self._run(**{"from": frm})
        self.assertEqual(r2["change"]["from"], frm)

    def test_groupings(self):
        for g in tev.GROUPINGS:
            r = self._run(group=g)
            self.assertAlmostEqual(sum(c["ctev"] for c in r["classes"]), 1.0, places=9)
        r = self._run(group="ccy")
        self.assertEqual({c["id"] for c in r["classes"]}, {"BRL", "USD"})
        with self.assertRaises(ValueError):
            self._run(group="nope")

    def test_riskmodel_route(self):
        with ExitStack() as st:
            fx.patched(st)
            r = tev.h_riskmodel({"series": "MKT,MOM"})
        K = len(r["factors"])
        self.assertEqual(len(r["corr"]), K)
        for i in range(K):
            self.assertAlmostEqual(r["corr"][i][i], 1.0, places=9)
        self.assertEqual(set(r["series"]), {"MKT", "MOM"})
        self.assertGreater(r["factors"][0]["vol"], 0.0)


if __name__ == "__main__":
    unittest.main()
