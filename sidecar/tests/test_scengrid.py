"""SCEN grid (scengrid.py): historical windows, proxies before the price history, factor shocks, Port / Bmrk / Diff."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
from contextlib import ExitStack
from unittest import mock

import pa_fixture as fx
from personalbb_worker import scengrid as sg


class PureTest(unittest.TestCase):
    def test_window_return_and_gap(self):
        lv = {"2020-01-02": 100.0, "2020-01-10": 90.0}
        self.assertAlmostEqual(sg.window_return(lv, "2020-01-03", "2020-01-12"), -0.10)
        self.assertIsNone(sg.window_return(lv, "2019-12-01", "2020-01-10"))   # nothing within 7 days of the start
        self.assertIsNone(sg.window_return(None, "2020-01-02", "2020-01-10"))

    def test_proxy(self):
        self.assertAlmostEqual(sg.proxy_return("br_eq", 1.2, 0.1, 0.0, -0.3, 0.2, None), 0.7 ** 1.2 * 1.2 ** 0.1 - 1)
        self.assertAlmostEqual(sg.proxy_return("br_eq", None, 0.0, 0.0, -0.3, None, None), -0.3)   # β = 1: the index
        self.assertAlmostEqual(sg.proxy_return("foreign", None, 1.0, 1.0, None, 0.25, -0.4), 0.6 * 1.25 - 1)
        self.assertAlmostEqual(sg.proxy_return("foreign", None, 0.0, 2.0, None, 0.0, -0.4), 0.6 ** 2 - 1)
        self.assertIsNone(sg.proxy_return("br_eq", 1.0, 0, 0, None, 0.1, 0.1))
        # small move: ≈ β·R; a large fall with a high β stays above −100% (linear would give −168%)
        self.assertAlmostEqual(sg.proxy_return("br_eq", 1.5, 0.0, 0.0, -0.01, None, None), -0.015, places=3)
        r = sg.proxy_return("br_eq", 2.8, 0.0, 0.0, -0.6, None, None)
        self.assertGreater(r, -1.0)
        self.assertAlmostEqual(r, 0.4 ** 2.8 - 1)

    def test_conditional_shocks(self):
        F = [[0.04, 0.02], [0.02, 0.09]]
        f = sg.conditional_shocks(F, ["A", "B"], {"A": -10}, True)
        self.assertAlmostEqual(f[0], -0.10)
        self.assertAlmostEqual(f[1], 0.02 / 0.04 * -0.10)
        self.assertEqual(sg.conditional_shocks(F, ["A", "B"], {"A": -10}, False)[1], 0.0)

    def test_parse_custom(self):
        c = sg._parse_custom(json.dumps([{"name": "Juros +", "shocks": {"mkt": -5, "usd": ""}}, {"shocks": {}}]))
        self.assertEqual(len(c), 1)
        self.assertEqual(c[0]["shocks"], {"MKT": -5.0})
        with self.assertRaises(ValueError):
            sg._parse_custom("{bad")


class HandlerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        m, d = fx.model()
        cls.a, cls.b = d["dates"][200], d["dates"][260]
        cls.lib = sg.LIBRARY + [("INWIN", "Janela de teste", "Test window", cls.a, cls.b, "global")]
        bench = d["bench"]
        cls.longs = {"ibov": {"2008-05-20": 70000.0, "2008-10-27": 35000.0, **bench},
                     "usd": {"2008-05-20": 1.65, "2008-10-27": 2.20, **d["usd"]},
                     "spx": {"2008-05-20": 1420.0, "2008-10-27": 850.0, **d["spx"]}}

    def _run(self, **q):
        with ExitStack() as st:
            fx.patched(st)
            st.enter_context(mock.patch.object(sg, "LIBRARY", self.lib))
            st.enter_context(mock.patch.object(sg, "_series_long", return_value=self.longs))
            return sg.h_scengrid(q)

    def test_historical_window_in_the_price_history(self):
        r = self._run(scen="INWIN")
        _, d = fx.model()
        pf = fx.portfolio()
        want = sum(w * sg.window_return(pf["closes"][t], self.a, self.b) for t, w in pf["weights"].items())
        cell = r["total"]["cells"]["INWIN"]
        self.assertAlmostEqual(cell["port"], want, places=12)
        self.assertAlmostEqual(cell["diff"], cell["port"] - cell["bench"], places=12)
        self.assertAlmostEqual(r["pnl"]["INWIN"], cell["port"] * 1_000_000.0, places=6)
        self.assertEqual(r["proxied"], [])
        members = [t for c in r["classes"] for t in c["members"]]
        self.assertEqual(sorted(members), sorted(r_["ticker"] for r_ in r["securities"]))

    def test_before_the_history_uses_flagged_proxies(self):
        r = self._run(scen="GFC08")
        self.assertIn(fx.FOREIGN, r["proxied"])
        sec = {x["ticker"]: x for x in r["securities"]}
        c = sec[fx.FOREIGN]["cells"]["GFC08"]
        self.assertTrue(c["proxy"])
        self.assertLess(r["total"]["cells"]["GFC08"]["port"], 0.0)
        meta = {s["id"]: s for s in r["scenarios"]}["GFC08"]
        self.assertAlmostEqual(meta["ibov"], -0.5)

    def test_factor_shock(self):
        r = self._run(scen="C_MKT10", custom=json.dumps([{"id": "MYS", "name": "Dólar", "shocks": {"USD": 10}, "propagate": False}]))
        ids = [s["id"] for s in r["scenarios"]]
        self.assertEqual(ids, ["MYS", "C_MKT10"])
        mkt = {s["id"]: s for s in r["scenarios"]}["C_MKT10"]
        self.assertAlmostEqual(mkt["factor_moves"]["MKT"], -0.10)
        mys = {s["id"]: s for s in r["scenarios"]}["MYS"]
        self.assertEqual(set(mys["factor_moves"]), {"USD"})
        self.assertLess(r["total"]["cells"]["C_MKT10"]["bench"], 0.0)

    def test_groupings(self):
        r = self._run(scen="INWIN", group="ccy")
        self.assertEqual({c["id"] for c in r["classes"]}, {"BRL", "USD"})
        with self.assertRaises(ValueError):
            self._run(group="x")


if __name__ == "__main__":
    unittest.main()
