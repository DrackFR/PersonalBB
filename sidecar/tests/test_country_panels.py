"""FCI, CLI and surveys, ifo, Damodaran premiums, COUN and EMRV (fcicli.py, sources/ifo.py, sources/damodaran_erp.py,
eqrp.py, countrypanel.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, countrypanel, countryref, eqrp, fcicli, macrofetch
from personalbb_worker.net import SourceError
from personalbb_worker.sources import damodaran_erp, ifo


class Fixtures(unittest.TestCase):
    def setUp(self):
        for patch in (mock.patch.object(config, "MODE", "fixtures"),
                      mock.patch.object(macrofetch, "_today", lambda: date(2030, 6, 30))):
            patch.start()
            self.addCleanup(patch.stop)


class Conditions(unittest.TestCase):
    def test_stats_of_a_series(self):
        obs = [["2030-01-01", 1.0], ["2030-03-01", 3.0], ["2030-04-01", 2.0], ["2030-06-01", 2.5]]
        self.assertEqual(fcicli.stats(obs), {"last": 2.5, "last_date": "2030-06-01", "chg_3m": -0.5, "percentile": 75.0})
        self.assertEqual(fcicli.stats([]), {"last": None, "last_date": None, "chg_3m": None, "percentile": None})

    def test_thinning_keeps_the_latest_point(self):
        obs = [[str(i), i] for i in range(1000)]
        out = fcicli.thin(obs, 100)
        self.assertLessEqual(len(out), 100)
        self.assertEqual(out[-1], obs[-1])

    def test_cycle_phases(self):
        self.assertEqual([fcicli.phase(101, 1), fcicli.phase(101, -1), fcicli.phase(99, -1), fcicli.phase(99, 1),
                          fcicli.phase(None, 1)], ["expansion", "downturn", "slowdown", "recovery", None])

    def test_parsers(self):
        ciss = fcicli.parse_ciss("KEY,TIME_PERIOD,OBS_VALUE\nX,2030-01-03,0.2\nX,2030-01-02,0.1\nX,2030-01-04,\n")
        self.assertEqual(ciss, [["2030-01-02", 0.1], ["2030-01-03", 0.2]])
        oecd = fcicli.parse_oecd("REF_AREA,TIME_PERIOD,OBS_VALUE\nBRA,2030-02,99.5\nBRA,2030-01,99.1\nUSA,2030-01,x\n")
        self.assertEqual(oecd, {"BRA": [["2030-01-01", 99.1], ["2030-02-01", 99.5]]})

    def test_ifo_cells(self):
        cells = {(0, 0): "Month/year", (2, 0): "02/2030", (2, 1): 90.04, (2, 2): 88.0, (2, 3): 92.0,
                 (1, 0): "01/2030", (1, 1): 89.0, (1, 2): 87.0, (1, 3): "n/a", (3, 0): "03/2030"}
        rows = ifo.parse_cells(cells)
        self.assertEqual([r["month"] for r in rows], ["2030-01", "2030-02"])  # oldest first, empty month left out
        self.assertIsNone(rows[0]["expectations"])
        self.assertEqual(rows[1]["climate"], 90.0)


class ConditionRoutes(Fixtures):
    def test_routes_in_fixtures_mode(self):
        fci = fcicli.h_fci({})
        self.assertEqual(len(fci["series"]), len(fcicli.FCI_SERIES) + 1)
        self.assertTrue(all(r["last"] is not None for r in fci["series"]))
        cli = fcicli.h_cli({})
        self.assertEqual(len(cli["rows"]), len(fcicli.CLI_AREAS))
        surveys = fcicli.h_surveys({})
        self.assertTrue(surveys["rows"])
        self.assertIn("S&P Global", surveys["note"])


def country_cells() -> dict:
    cells = {(0, 0): "Premium for a mature equity market", (0, 1): 0.0423, (1, 0): "Implied risk premium for the US",
             (1, 1): 0.0446}
    for c, name in enumerate(("Country", "Region", "Moody's rating", "Rating-based Default Spread",
                              "Total Equity Risk Premium", "Country Risk Premium", "Sovereign CDS, net of Swiss CDS")):
        cells[(3, c)] = name
    for i in range(22):
        row = 4 + i
        for c, v in enumerate((f"Country {i}", "Region", "Baa1", 0.015, 0.065, 0.022, "NA")):
            cells[(row, c)] = v
    return cells


class Premiums(unittest.TestCase):
    def test_country_table_is_read_by_column_name(self):
        out = damodaran_erp.parse_country(country_cells())
        self.assertEqual((out["mature_erp"], out["us_erp"], len(out["rows"])), (4.23, 4.46, 22))
        row = out["rows"][0]
        self.assertEqual((row["erp"], row["crp"], row["default_spread"], row["cds"]), (6.5, 2.2, 1.5, None))

    def test_a_changed_sheet_is_an_error(self):
        self.assertRaises(SourceError, damodaran_erp.parse_country, {(0, 0): "nothing"})

    def test_history_page(self):
        rows = "".join(f"<tr><td>{1990 + i}</td><td>5.00%</td><td>2.00%</td><td>1,000</td><td>4.00%</td><td>{3 + i / 100:.2f}%</td></tr>"
                       for i in range(31))
        page = ("<table><tr><td>Year</td><td>Earnings Yield</td><td>Dividend Yield</td><td>S&amp;P 500</td>"
                "<td>T.Bond Rate</td><td>Implied ERP (FCFE)</td></tr>" + rows + "</table>")
        out = damodaran_erp.parse_history(page)
        self.assertEqual((out[0]["year"], out[0]["erp"], out[0]["sp500"], out[-1]["year"]), (1990, 3.0, 1000.0, 2020))

    def test_summary_of_the_implied_premium(self):
        history = [{"year": 2000, "erp": 2.0}, {"year": 2001, "erp": 6.0}, {"year": 2002, "erp": None},
                   {"year": 2003, "erp": 4.0}]
        self.assertEqual(eqrp.summary(history), {"year": 2003, "erp": 4.0, "since": 2000, "mean": 4.0, "percentile": 66.7})
        self.assertIsNone(eqrp.summary([])["erp"])


class CountryRoutes(Fixtures):
    def test_premium_route(self):
        out = eqrp.h_eqrp({})
        self.assertTrue(out["implied"] and out["countries"] and out["fixture"])
        self.assertIsNotNone(out["summary"]["percentile"])

    def test_country_panel(self):
        out = countrypanel.h_country({}, "br")
        self.assertEqual((out["code"], out["iso3"]), ("BR", "BRA"))
        self.assertEqual(out["macro"]["forecast_from"], 2030)
        self.assertEqual(len(out["macro"]["rows"]), len(countrypanel.MACRO))
        self.assertEqual(out["real_rate"], macrofetch.real_rate(out["rate"], out["cpi"]))
        self.assertRaises(ValueError, countrypanel.h_country, {}, "zz")

    def test_comparison_sets(self):
        em = countrypanel.h_compare({})
        dm = countrypanel.h_compare({"set": "dm"})
        self.assertTrue(all(countryref.COUNTRIES[r["code"]]["em"] for r in em["rows"]))
        self.assertFalse(any(countryref.COUNTRIES[r["code"]]["em"] for r in dm["rows"]))
        self.assertEqual(len(countrypanel.h_compare({"set": "all"})["rows"]), len(em["rows"]) + len(dm["rows"]))
        self.assertRaises(ValueError, countrypanel.h_compare, {"set": "x"})
        self.assertIn("countries", countrypanel.h_list({}))


if __name__ == "__main__":
    unittest.main()
