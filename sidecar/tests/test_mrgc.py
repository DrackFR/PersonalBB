import _isolation  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import mrgc

# Acquirer: price 20, 100 shares, NI 200 (EPS 2.00). Target: price 10, 50 shares, NI 60. Premium 20% → offer 12,
# equity value 600.
ACQ = {"currency": "BRL", "price": 20.0, "shares": 100.0, "revenue": 2000.0, "ebitda": 400.0, "net_income": 200.0,
       "net_debt": 300.0, "cash": 500.0}
TGT = {"currency": "BRL", "price": 10.0, "shares": 50.0, "revenue": 600.0, "ebitda": 120.0, "net_income": 60.0,
       "net_debt": 100.0, "cash": 40.0}


def a(**q):
    base = {"premium": "20", "fees": "0", "tax": "34", "kd": "10", "phase": "100"}
    base.update({k: str(v) for k, v in q.items()})
    return mrgc.assumptions(base)


class DealTest(unittest.TestCase):
    def test_all_stock(self):
        r = mrgc.simulate(ACQ, TGT, a(stock=100))
        self.assertEqual(r["offer_price"], 12.0)
        self.assertEqual(r["equity_value"], 600.0)
        self.assertEqual(r["enterprise_value"], 700.0)
        self.assertEqual(r["new_shares"], 30.0)                      # 600 / 20
        self.assertAlmostEqual(r["exchange_ratio"], 0.6)             # 12 / 20
        self.assertAlmostEqual(r["ownership_target"], 30 / 130 * 100)
        self.assertEqual(r["new_debt"], 0.0)
        self.assertEqual(r["eps_before"], 2.0)
        self.assertAlmostEqual(r["eps_after"], 2.0)                  # 260 / 130
        self.assertAlmostEqual(r["accretion_pct"], 0.0)
        self.assertAlmostEqual(r["multiples_paid"]["ev_ebitda"], 700 / 120)
        self.assertAlmostEqual(r["multiples_paid"]["pe"], 10.0)
        self.assertAlmostEqual(r["multiples_acquirer"]["pe"], 10.0)
        self.assertEqual(r["net_debt_pf"], 400.0)
        self.assertAlmostEqual(r["leverage_pf"], 400 / 520)

    def test_all_cash_from_debt(self):
        r = mrgc.simulate(ACQ, TGT, a(stock=0))
        self.assertEqual((r["new_debt"], r["cash_used"], r["new_shares"]), (600.0, 0.0, 0.0))
        self.assertAlmostEqual(r["net_income_pf"], 220.4)            # 260 - 600×10%×0.66
        self.assertAlmostEqual(r["eps_after"], 2.204)
        self.assertAlmostEqual(r["accretion_pct"], 10.2)
        self.assertAlmostEqual(r["accretion_ps"], 0.204)
        self.assertEqual(r["exchange_ratio"], 0.0)
        self.assertEqual(r["ownership_target"], 0.0)
        self.assertEqual(r["sources_total"], r["uses_total"])

    def test_cash_on_hand_fees_and_refinancing(self):
        r = mrgc.simulate(ACQ, TGT, a(stock=50, cash=50, fees=2, refinance=1, cash_rate=8, target_kd=12))
        self.assertEqual((r["fees"], r["refinanced"], r["cash_used"], r["new_debt"]), (12.0, 100.0, 412.0, 0.0))
        self.assertAlmostEqual(r["net_income_pf"], 260 + 0.66 * (-0.08 * 412 + 0.12 * 100))
        self.assertEqual(r["net_debt_pf"], 300 + 100 + 412 - 100)
        self.assertEqual(r["sources_total"], r["uses_total"])
        self.assertFalse(r["cash_short"])

    def test_breakeven_synergies_round_trip(self):
        for q in ({"stock": 50, "premium": 150}, {"stock": 0, "kd": 30, "phase": 40, "fees": 3, "refinance": 1}):
            r = mrgc.simulate(ACQ, TGT, a(**q))
            self.assertLess(r["accretion_pct"], 0)
            again = mrgc.simulate(ACQ, TGT, a(**q, synergies=r["breakeven_synergies"]))
            self.assertAlmostEqual(again["accretion_pct"], 0.0, places=9)
        r = mrgc.simulate(ACQ, TGT, a(phase=0))
        self.assertIsNone(r["breakeven_synergies"])
        self.assertIn("breakeven_synergies", r["reasons"])

    def test_fx_conversion(self):
        tgt = {**TGT, "currency": "USD"}
        r = mrgc.simulate(ACQ, tgt, a(stock=100, fx=5))
        self.assertEqual(r["offer_price"], 12.0)                     # target currency
        self.assertEqual(r["offer_price_acquirer"], 60.0)
        self.assertEqual(r["equity_value"], 3000.0)
        self.assertEqual(r["new_shares"], 150.0)
        self.assertAlmostEqual(r["exchange_ratio"], 3.0)
        self.assertAlmostEqual(r["eps_after"], (200 + 300) / 250)
        self.assertAlmostEqual(r["multiples_paid"]["pe"], 10.0)      # currency-free
        none = mrgc.simulate(ACQ, tgt, a())
        self.assertIsNone(none["equity_value"])
        self.assertIsNone(none["accretion_pct"])
        self.assertIn("fx", none["reasons"]["equity_value"][1])

    def test_missing_input_is_null_with_a_reason(self):
        r = mrgc.simulate(ACQ, {**TGT, "net_income": None}, a())
        self.assertEqual(r["equity_value"], 600.0)
        for k in ("net_income_pf", "eps_after", "accretion_pct", "breakeven_synergies"):
            self.assertIsNone(r[k])
            self.assertIn(k, r["reasons"])
        self.assertIsNone(r["multiples_paid"]["pe"])
        self.assertTrue(all(v is None for row in r["sensitivity_premium_stock"]["cells"] for v in row))
        r = mrgc.simulate(ACQ, {**TGT, "net_debt": None}, a())
        self.assertIsNone(r["enterprise_value"])
        self.assertIsNone(r["leverage_pf"])
        self.assertIsNotNone(r["accretion_pct"])                     # existing debt stays: EPS does not need it
        r = mrgc.simulate({**ACQ, "net_income": -10.0}, TGT, a())
        self.assertIsNone(r["accretion_pct"])
        self.assertIsNotNone(r["accretion_ps"])

    def test_sensitivities_reproduce_the_base_case(self):
        x = a(stock=50, synergies=10)
        r = mrgc.simulate(ACQ, TGT, x)
        for name, rv, cv in (("sensitivity_premium_stock", 20, 50), ("sensitivity_synergies_kd", 10, 10)):
            g = r[name]
            self.assertAlmostEqual(g["cells"][g["rows"].index(rv)][g["cols"].index(cv)], r["accretion_pct"])


class ParameterTest(unittest.TestCase):
    def test_defaults(self):
        x = mrgc.assumptions({})
        self.assertEqual((x["premium"], x["stock"], x["cash"], x["debt"]), (30, 50, 0, 50))
        self.assertEqual((x["tax"], x["kd"], x["synergies"], x["refinance"]), (34, mrgc.KD["BR"], 0, False))
        self.assertEqual(mrgc.assumptions({}, "US", "US")["tax"], 21)

    def test_validation(self):
        for q in ({"stock": "120"}, {"stock": "60", "debt": "60"}, {"stock": "80", "cash": "40"}, {"premium": "abc"},
                  {"kd": "nan"}, {"tax": "90"}, {"refinance": "yes"}, {"fx": "-1"}, {"fees": "-2"}):
            with self.assertRaises(ValueError, msg=str(q)):
                mrgc.assumptions(q)
        with self.assertRaises(ValueError):
            mrgc.h_mrgc({}, "DEMO3", "demo3")


class FixturesRouteTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(mrgc.config, "MODE", "fixtures")
        p.start()
        self.addCleanup(p.stop)

    def test_route_overrides_and_fx(self):
        out = mrgc.h_mrgc({}, "demo3", "DEMO4")
        self.assertIsNotNone(out["result"]["accretion_pct"])
        out = mrgc.h_mrgc({"t_net_income": "500000000"}, "DEMO3", "DEMOUS")
        self.assertEqual(out["fx"]["rate"], 5.0)
        self.assertEqual(out["target"]["net_income"], 500e6)
        self.assertEqual(out["target"]["overridden"], ["net_income"])
        with self.assertRaises(LookupError):
            mrgc.h_mrgc({}, "DEMO3", "PETR4")
        with self.assertRaises(ValueError):
            mrgc.h_mrgc({"a_price": "0"}, "DEMO3", "DEMO4")


if __name__ == "__main__":
    unittest.main()
