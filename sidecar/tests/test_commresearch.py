"""CRR / FMV / CPLY: returns, index contributions, seasonality, supply parsers and fixtures routes (offline)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)
import json
import re
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import commexp, commresearch as c, config
from personalbb_worker.net import SourceError
from personalbb_worker.sources import commsupply


class Returns(unittest.TestCase):
    def test_windows_use_the_last_close_at_or_before_their_start(self):
        bars = [["2025-12-31", 80.0], ["2026-11-06", 90.0], ["2026-12-04", 100.0], ["2026-12-10", 110.0], ["2026-12-11", 121.0]]
        r = c.returns(bars, date(2026, 12, 12))
        self.assertEqual((r["last"], r["date"]), (121.0, "2026-12-11"))
        self.assertAlmostEqual(r["r1d"], 0.1)
        self.assertAlmostEqual(r["r1w"], 0.21)
        self.assertAlmostEqual(r["r1m"], 121 / 90 - 1, places=6)
        self.assertAlmostEqual(r["ytd"], 121 / 80 - 1, places=6)
        self.assertIsNone(r["r1y"])

    def test_a_dead_series_has_no_returns(self):
        r = c.returns([["2026-01-02", 1.0], ["2026-01-05", 2.0]], date(2026, 12, 12))
        self.assertIsNone(r["r1d"])
        self.assertIsNone(c.returns([], date(2026, 12, 12))["last"])

    def test_movers_drift_weights_and_skip_missing_series(self):
        weights = [("A", 50.0, "A", False), ("B", 50.0, "B", False), ("C", 10.0, "C", False)]
        h = {"A": [["2026-01-02", 100.0], ["2026-12-10", 200.0], ["2026-12-11", 220.0]],
             "B": [["2026-01-02", 100.0], ["2026-12-10", 100.0], ["2026-12-11", 90.0]]}
        got = c.movers(h, "r1d", date(2026, 12, 12), weights)
        by = {r["name"]: r for r in got["rows"]}
        self.assertAlmostEqual(by["A"]["weight"], 2 / 3, places=5)  # A doubled since January
        self.assertAlmostEqual(by["A"]["contribution"], 2 / 3 * 0.1, places=5)
        self.assertIsNone(by["C"]["contribution"])
        self.assertAlmostEqual(got["sum"], 2 / 3 * 0.1 - 1 / 3 * 0.1, places=5)
        self.assertEqual(got["rows"][-1]["name"], "C")

    def test_target_weights_add_to_a_hundred(self):
        self.assertAlmostEqual(sum(w for _, w, _, _ in c.BCOM_TARGETS_2026), 100.0, places=2)

    def test_seasonality_leaves_the_running_month_out(self):
        monthly = [["2024-12-01", 100.0], ["2025-01-01", 110.0], ["2025-12-01", 100.0], ["2026-01-01", 90.0], ["2026-12-01", 500.0]]
        got = c.seasonality(monthly, date(2026, 12, 12))
        jan = got[0]
        self.assertEqual((jan["n"], jan["up"]), (2, 0.5))
        self.assertAlmostEqual(jan["mean"], 0.0)
        self.assertEqual(got[11]["n"], 0)


class Supply(unittest.TestCase):
    def test_usgs_world_shares(self):
        head = "MCS chapter,Section,Commodity,Country,Statistics,Statistics_detail,Unit,Year,Value\n"
        row = "X,World Mine Production and Reserves,{},{},Production,{},kt,{},{}\n"
        text = head + "".join(row.format("Copper", *x) for x in (
            ("Chile", "Mine production", 2025, '"5,000"'), ("Peru", "Mine production", 2025, "W"),
            ("World total (rounded)", "Mine production: rounded", 2025, '"20,000"'), ("Chile", "Refinery production", 2025, "9")))
        got = commsupply.parse_usgs(text)["COBRE"][0]
        self.assertEqual((got["year"], got["world"], got["rows"]), ("2025", 20000.0, [{"country": "Chile", "value": 5000.0, "share": 0.25}]))
        with self.assertRaises(SourceError):
            commsupply.parse_usgs(head)

    def test_owid_skips_regions_and_takes_the_latest_year(self):
        text = "entity,code,year,x\nBrazil,BRA,2024,10\nBrazil,BRA,2025,30\nAsia,,2025,999\nWorld,OWID_WRL,2025,120\n"
        got = commsupply.parse_owid(text)
        self.assertEqual((got["year"], got["rows"]), ("2025", [{"country": "Brazil", "value": 30.0, "share": 0.25}]))

    def test_psd_takes_the_latest_marketing_year_not_in_the_future(self):
        lines = ["Commodity_Code,Country_Name,Market_Year,Attribute_ID,Value,Unit_Description",
                 "0711100,Brazil,2026,028,60,(1000 60 KG BAGS)", "0711100,Vietnam,2026,028,40,(1000 60 KG BAGS)",
                 "0711100,Brazil,2027,028,999,(1000 60 KG BAGS)", "0111000,Brazil,2026,028,5,(1000 MT)"]
        got = commsupply.parse_psd(lines, "0711100", 2026)
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]["year"], got[0]["unit"], got[0]["rows"][0]), ("2026/27", "1000 60 KG BAGS", {"country": "Brazil", "value": 60.0, "share": 0.6}))

    def test_lme_table(self):
        html = '<tr><td >11. December 2026</td> <td >3,495.00</td></tr><tr><td >10. December 2026</td><td >3,550.00</td></tr>'
        self.assertEqual(commsupply.parse_lme(html), [["2026-12-10", 3550.0], ["2026-12-11", 3495.0]])
        with self.assertRaises(SourceError):
            commsupply.parse_lme("<html/>")


class Routes(unittest.TestCase):
    def test_fixtures_answer_without_network(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            r = c.h_returns({})
            self.assertGreater(len(r["rows"]), 25)
            self.assertTrue(all(x["r1d"] is not None for x in r["rows"]))
            m = c.h_movers({})["periods"]["ytd"]
            self.assertEqual(len(m["rows"]), len(c.BCOM_TARGETS_2026))
            p = c.h_playbook({}, "soja")
            self.assertEqual((p["key"], len(p["seasonality"])), ("SOJA", 12))
            json.dumps([r, m, p])
        with self.assertRaises(LookupError):
            c.h_playbook({}, "UNOBTAINIUM")
        for path in ("/api/commresearch/returns", "/api/commresearch/movers", "/api/commresearch/playbook/SOJA"):
            self.assertTrue(any(re.match(p, path) for p, _ in c.ROUTES_GET), path)

    def test_every_agex_commodity_has_a_playbook(self):
        self.assertEqual(sorted(set(commexp.COMMODITIES) - set(c.PLAYBOOK_PRICE)), [])


if __name__ == "__main__":
    unittest.main()
