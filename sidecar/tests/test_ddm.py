"""DDM: hand-computed three-stage values, implied rates, defaults and warnings (offline)."""

import _isolation  # noqa: F401

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import ddm, fixtures

TODAY = date(2026, 12, 12)


def yearly(amounts: dict) -> list[dict]:
    return [{"ex_date": f"{y}-05-10", "rate": r} for y, r in amounts.items()]


class MathTest(unittest.TestCase):
    def test_collapses_to_gordon(self):
        res = ddm.value(2.0, 0.04, 5, 5, 0.04, 0.10)
        self.assertAlmostEqual(res["value"], 2.0 * 1.04 / (0.10 - 0.04), places=9)
        self.assertAlmostEqual(ddm.value(2.0, 0.50, 0, 0, 0.04, 0.10)["value"], 2.08 / 0.06, places=9)

    def test_two_explicit_years_by_hand(self):
        res = ddm.value(1.0, 0.10, 2, 0, 0.05, 0.12)
        d1, d2 = 1.1, 1.21
        pv = d1 / 1.12 + d2 / 1.12 ** 2
        tv = d2 * 1.05 / 0.07  # 18.15
        self.assertAlmostEqual(res["pv_explicit"], pv)
        self.assertAlmostEqual(res["terminal_value"], 18.15)
        self.assertAlmostEqual(res["pv_terminal"], tv / 1.12 ** 2)
        self.assertAlmostEqual(res["value"], pv + tv / 1.12 ** 2)

    def test_transition_fades_linearly(self):
        gs = [g for _, g in ddm.growth_path(0.10, 1, 3, 0.02)]
        for got, want in zip(gs, [0.10, 0.08, 0.06, 0.04]):
            self.assertAlmostEqual(got, want)

    def test_implied_rates_round_trip(self):
        price = ddm.value(1.5, 0.08, 5, 5, 0.04, 0.13)["value"]
        self.assertAlmostEqual(ddm.implied_growth(price, 1.5, 5, 5, 0.04, 0.13), 0.08, places=7)
        self.assertAlmostEqual(ddm.implied_ke(price, 1.5, 0.08, 5, 5, 0.04), 0.13, places=7)
        self.assertIsNone(ddm.implied_growth(price, 1.5, 0, 0, 0.04, 0.13))

    def test_diverging_terminal_has_no_value(self):
        self.assertIsNone(ddm.value(1.0, 0.05, 5, 5, 0.10, 0.10))


class HistoryTest(unittest.TestCase):
    def test_annual_totals_gaps_and_partial_first_year(self):
        items = yearly({2021: 1.0, 2022: 1.1, 2024: 1.3, 2026: 9.0})
        h = ddm.annual_totals(items, TODAY)
        self.assertEqual([(x["year"], x["total"]) for x in h],
                         [(2021, 1.0), (2022, 1.1), (2023, 0.0), (2024, 1.3), (2025, 0.0)])
        self.assertEqual(ddm.annual_totals(items, TODAY, "2021-07-01")[0]["year"], 2022)
        self.assertIsNone(ddm.history_growth(h))  # nothing paid in the last complete year

    def test_cagr(self):
        g = ddm.history_growth(ddm.annual_totals(yearly({2023: 1.0, 2024: 1.0, 2025: 1.21}), TODAY))
        self.assertAlmostEqual(g["cagr"], 0.10)

    def test_us_amounts_restated_for_splits(self):
        bars = [{"date": "2024-01-02", "split_adj": 4.0}, {"date": "2025-01-02"}]
        out = ddm.split_restated([{"ex_date": "2024-01-02", "rate": 2.0}, {"ex_date": "2025-01-02", "rate": 0.6}], bars)
        self.assertEqual([x["rate"] for x in out], [0.5, 0.6])


class ModelTest(unittest.TestCase):
    ITEMS = yearly({2022: 1.0, 2023: 1.05, 2024: 1.1025, 2025: 1.157625, 2026: 1.2})

    def run_model(self, q=None, items=None, price=20.0):
        return ddm.model(self.ITEMS if items is None else items, price, TODAY, "BR", q, (12.0, "test"), (4.0, "test"))

    def test_defaults_from_data(self):
        out = self.run_model()
        a = out["assumptions"]
        self.assertAlmostEqual(a["d0"]["value"], 1.2)
        self.assertAlmostEqual(a["g1"]["value"], 5.0)
        want = ddm.value(1.2, 0.05, 5, 5, 0.04, 0.12)["value"]
        self.assertAlmostEqual(out["result"]["value"], want)
        self.assertAlmostEqual(out["result"]["upside"], want / 20 - 1)
        self.assertAlmostEqual(out["sensitivity"]["values"][2][2], want)
        self.assertEqual(len(out["path"]), 10)
        self.assertEqual(out["warnings"], [])

    def test_overrides_and_bad_parameters(self):
        out = self.run_model({"g1": "4", "gt": "4", "ke": "10", "d0": "2"})
        self.assertAlmostEqual(out["result"]["value"], 2 * 1.04 / 0.06)
        self.assertTrue(out["assumptions"]["ke"]["edited"])
        for bad in ({"ke": "nan"}, {"n1": "2.5"}, {"n2": "99"}, {"d0": "x"}):
            with self.assertRaises(ValueError):
                self.run_model(bad)

    def test_growth_is_capped(self):
        out = self.run_model(items=yearly({2023: 1.0, 2024: 2.0, 2025: 4.0, 2026: 4.0}))
        self.assertEqual(out["assumptions"]["g1"]["value"], ddm.GROWTH_CAP[1])
        self.assertIn("irregular", [w["code"] for w in out["warnings"]])

    def test_no_dividends_is_null_with_reason(self):
        out = self.run_model(items=[])
        self.assertIsNone(out["result"]["value"])
        self.assertIsNone(out["assumptions"]["d0"]["value"])
        self.assertEqual(out["reasons"]["value"]["code"], "no_dividends")
        self.assertEqual({w["code"] for w in out["warnings"]}, {"no_dividends", "short_history"})
        self.assertEqual(out["path"], [])

    def test_growth_at_or_above_discount_rate(self):
        out = self.run_model({"gt": "12", "g1": "15"})
        self.assertIsNone(out["result"]["value"])
        self.assertEqual(out["reasons"]["value"]["code"], "gt_ke")
        self.assertTrue({"g1_ke", "gt_ke"} <= {w["code"] for w in out["warnings"]})

    def test_no_price(self):
        out = self.run_model(price=None)
        self.assertIsNotNone(out["result"]["value"])
        self.assertIsNone(out["result"]["upside"])
        self.assertIsNone(out["result"]["implied_ke"])
        self.assertIn("price", out["reasons"])


class RouteTest(unittest.TestCase):
    def test_fixtures_ticker(self):
        with mock.patch.object(ddm.config, "MODE", "fixtures"):
            out = ddm.h_ddm({}, "demo3")
        self.assertEqual(out["source"], fixtures.SOURCE)
        self.assertAlmostEqual(out["ttm"], ddm.trailing(fixtures.dividends(), date.today()))
        self.assertEqual(out["price_date"], fixtures.bars()[-1]["date"])
        self.assertEqual(out["assumptions"]["ke"]["value"], ddm.KE_FALLBACK["BR"])
        self.assertIn("short_history", [w["code"] for w in out["warnings"]])


if __name__ == "__main__":
    unittest.main()
