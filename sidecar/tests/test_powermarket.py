"""ELXN: PLD averages, spark spreads and the routes (powermarket.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import socket
import unittest
from unittest import mock

from personalbb_worker import config, powermarket as E


class Spreads(unittest.TestCase):
    def test_daily_average_of_the_published_hours(self):
        hours = {"2026-12-01": {"SE": [100.0, 200.0, None], "S": [None, None]}}
        self.assertEqual(E.daily_average(hours), {"SE": {"2026-12-01": 150.0}})

    def test_brazil_spark_only_for_reviewed_gas_plants(self):
        plants = {"47": ["TERMORIO", "SE", 180.0], "96": ["TERMOPE", "NE", 0.0], "1": ["ANGRA 1", "SE", 30.0]}
        pld = {"SE": {"2026-11-30": 100.0, "2026-12-01": 200.0, "2026-12-02": 220.0}}
        rows = {r["code"]: r for r in E.br_spark(plants, pld)}
        self.assertEqual(set(rows), {"47", "96"})           # nuclear is not a gas plant
        self.assertEqual(rows["47"]["spark"], 40.0)
        self.assertEqual(rows["47"]["spark_month"], 30.0)   # December only
        self.assertAlmostEqual(rows["47"]["days_above"], 2 / 3 * 100)
        self.assertIsNone(rows["96"]["cvu"])                # CVU 0 = not declared
        self.assertIsNone(rows["96"]["spark"])

    def test_us_spark_uses_the_last_gas_price_on_or_before_the_day(self):
        hubs = {"PJM_WEST": {"2026-12-07": [60.0, 61, 59, 1], "2026-11-01": [40.0, 41, 39, 1]}}
        got = E.us_spark(hubs, {"2026-12-04": 3.0}, 7.0)
        self.assertEqual([(r["id"], r["last"], r["date"]) for r in got], [("PJM_WEST", 39.0, "2026-12-07")])

    def test_german_clean_spark(self):
        got = E.eu_spark({"2026-12-02": 120.0, "2026-11-01": 90.0}, {"2026-12-01": 30.0}, {"2026-11-30": 70.0})
        self.assertEqual(list(got), ["2026-12-02"])
        self.assertAlmostEqual(got["2026-12-02"], 120 - 60 - 0.404 * 70)

    def test_lcoe_in_dollars_per_mwh(self):
        chart = {"columns": ["Solar photovoltaic", "Hydropower"], "rows": {"OWID_WRL": {2010: [0.4, None], 2025: [0.04, 0.06]}}}
        got = E.lcoe_rows(chart)["series"]
        self.assertEqual([(s["name"], s["last"]) for s in got], [("Solar photovoltaic", 40.0), ("Hydropower", 60.0)])
        self.assertAlmostEqual(got[0]["change_pct"], -90.0)


class Routes(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(config, "MODE", "fixtures"),
                  mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used"))):
            p.start()
            self.addCleanup(p.stop)

    def test_every_route_answers(self):
        br = E.h_br({})
        self.assertEqual([p["id"] for p in br["prices"]], ["SE", "S", "NE", "N"])
        self.assertEqual(len(br["system"]), 4)
        self.assertIsNotNone(br["system"][0]["ear"])
        spark = E.h_spark({})
        self.assertTrue(spark["br"]["rows"] and spark["us"] and spark["eu"])
        self.assertEqual(spark["heat_rate"], 7.0)
        self.assertTrue(E.h_us({})["rows"])
        out = E.h_outages({})
        self.assertEqual(out["nuclear"]["offline"], 1)
        self.assertEqual(out["br"]["total"], 1)
        self.assertEqual(E.h_lcoe({})["aeo"]["entry_year"], 2030)

    def test_parameters(self):
        self.assertEqual(E.h_spark({"hr": "10"})["heat_rate"], 10.0)
        for bad in ({"hr": "x"}, {"hr": "99"}):
            with self.assertRaises(ValueError):
                E.h_spark(bad)
        with self.assertRaises(ValueError):
            E.h_br({"months": "x"})


class HourlyVolatilityAndCost(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(config, "MODE", "fixtures"),
                  mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used"))):
            p.start()
            self.addCleanup(p.stop)

    def test_day_stats_of_peak_and_extremes(self):
        hours = [10.0] * 6 + [30.0] * 16 + [10.0, None]  # on-peak: hour ending 7 to 22
        got = E.day_stats(hours)
        self.assertEqual((got["peak"], got["off_peak"], got["min_hour"], got["max_hour"]), (30.0, 10.0, 1, 7))
        self.assertIsNone(E.day_stats([None] * 24)["avg"])

    def test_volatility_skips_prices_at_or_below_zero(self):
        obs = {f"2026-01-{d:02d}": v for d, v in enumerate((10, 11, -5, 12, 12), 1)}
        self.assertEqual([d for d, _ in E.returns(obs)], ["2026-01-02", "2026-01-05"])
        block = E.vol_block(obs)
        self.assertEqual((block["vol30"], block["percentile"], block["n"]), (None, None, 2))

    def test_lcoe_parts_add_up(self):
        self.assertAlmostEqual(E.crf(0.0, 20), 0.05)
        got = E.lcoe(E.TECHS["ccgt"], 0.06, 30, 3.0, 50.0)
        self.assertAlmostEqual(got["lcoe"], sum(got[k] for k in ("capital", "fixed", "variable", "fuel", "carbon")), places=1)
        self.assertAlmostEqual(got["fuel"], 18.3)
        captured = E.lcoe(E.TECHS["ccgt_ccs"], 0.06, 30, 3.0, 100.0)
        self.assertLess(captured["carbon"], got["carbon"])

    def test_iso_route_and_bad_arguments(self):
        got = E.h_iso({"op": "miso"})
        self.assertEqual([g["op"] for g in got["groups"]], ["MISO"])
        self.assertEqual(len(got["groups"][0]["hubs"][0]["hours"]), 24)
        for bad in ({"op": "zzz"}, {"day": "yesterday"}, {"day": "1999-01-01"}):
            with self.assertRaises(ValueError):
                E.h_iso(bad)

    def test_volatility_and_calculator_routes(self):
        self.assertTrue(E.h_vol({})["rows"])
        base = E.h_lcoecalc({})
        edited = E.h_lcoecalc({"tech": "solar", "capex": "2930", "co2": "0"})
        solar = lambda r: next(x for x in r["rows"] if x["id"] == "solar")
        self.assertGreater(solar(edited)["lcoe"], solar(base)["lcoe"])
        with self.assertRaises(ValueError):
            E.h_lcoecalc({"wacc": "99"})


if __name__ == "__main__":
    unittest.main()
