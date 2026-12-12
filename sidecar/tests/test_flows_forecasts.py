"""WFII, SURV and CPFC: TIC tables, survey forecasts, commodity forecasts (sources/tic.py, wfii.py, survfc.py,
sources/wbcmo.py, cpfc.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, cpfc, macrofetch, survfc, wfii
from personalbb_worker.net import SourceError
from personalbb_worker.sources import tic, wbcmo


class Fixtures(unittest.TestCase):
    def setUp(self):
        for patch in (mock.patch.object(config, "MODE", "fixtures"),
                      mock.patch.object(macrofetch, "_today", lambda: date(2030, 6, 30))):
            patch.start()
            self.addCleanup(patch.stop)


HOLDERS = ("MAJOR FOREIGN HOLDERS OF TREASURY SECURITIES\n\nCountry\t2030-02\t2030-01\n"
           + "".join(f"Country {i}\t{100 + i}\t{90 + i}\n" for i in range(12))
           + "All Other\t\t\nGrand Total\t9,000\t8,900\nOf Which: Foreign Official\t3,000\t3,100\nNotes: x\nLast\t1\t1\n")


def flows_text() -> str:
    lines = ["title", "country\tcountry_code\tdate\tfor_lt_total_pos\tfor_lt_total_net"]
    for i in range(22):
        for month in ("2030-01", "2030-02"):
            lines.append(f"Country {i}\t{i}\t{month}\t{1000 + i}\t{i if month == '2030-02' else ''}")
    return "\n".join(lines)


class Tic(unittest.TestCase):
    def test_holders_table(self):
        out = tic.parse_holders(HOLDERS)
        self.assertEqual(out["months"], ["2030-02", "2030-01"])
        self.assertEqual(len(out["rows"]), 12)
        self.assertEqual((out["total"], out["official"]), ([9000.0, 8900.0], [3000.0, 3100.0]))
        self.assertRaises(SourceError, tic.parse_holders, "nothing")

    def test_flow_table_keeps_the_last_months_and_blanks(self):
        out = tic.parse_flows(flows_text(), keep=1)
        self.assertEqual(out["fields"], ["total_pos", "total_net"])
        self.assertEqual(out["months"], ["2030-02"])
        self.assertEqual(out["countries"]["Country 3"], {"2030-02": [1003.0, 3.0]})
        both = tic.parse_flows(flows_text())
        self.assertIsNone(both["countries"]["Country 3"]["2030-01"][1])


class Flows(Fixtures):
    def test_views(self):
        out = wfii.h_wfii({})
        holders = out["holders"]
        first = holders["rows"][0]
        self.assertEqual(first["chg_1m"], 1.0)
        self.assertEqual(first["chg_12m"], 12.0)
        inflows = out["inflows"]
        self.assertEqual(inflows["assets"], ["treas", "agcy", "corp", "eqty"])
        self.assertNotIn("Grand Total", [r["country"] for r in inflows["rows"]])
        self.assertEqual(inflows["total"]["country"], "Grand Total")
        self.assertEqual(out["outflows"]["assets"], ["govt_bond", "corp_bond", "eqty"])

    def test_country_history_and_unknown_country(self):
        out = wfii.h_country({"name": "brazil"})
        self.assertEqual(out["country"], "Brazil")
        months = [r[0] for r in out["inflows"]["rows"]]
        self.assertEqual(months, sorted(months))
        self.assertEqual(out["treasury_holdings"], sorted(out["treasury_holdings"]))
        self.assertRaises(LookupError, wfii.h_country, {"name": "Narnia"})
        self.assertRaises(ValueError, wfii.h_country, {})


class Surveys(unittest.TestCase):
    def test_us_growth_is_computed_from_levels_only_from_next_year(self):
        levels = {"RGDP": {"2030-4": {"A": 100.0, "B": 102.0, "C": 104.04}},
                  "CPI": {"2030-4": {"A": 2.5, "B": 2.2}}}
        with mock.patch.object(survfc.spf_philly, "latest_round", return_value="2030-4"):
            out = survfc.from_spf_us(levels)
        gdp = out[("US", "gdp")][0]
        self.assertEqual(gdp["values"], {"2031": 2.0, "2032": 2.0})
        self.assertEqual(gdp["computed"], ["2031", "2032"])
        self.assertEqual(out[("US", "inflation")][0]["values"], {"2030": 2.5, "2031": 2.2})

    def test_fomc_longer_run(self):
        sep = {"table": {"years": ["2030", "Longer run"], "variables": [{"name": "Federal funds rate", "median": [3.5, 3.0]},
                                                                        {"name": "Other", "median": [1, 1]}]}}
        out = survfc.from_sep(sep, "2030-06-17")
        self.assertEqual(out[("US", "rate")][0]["values"], {"2030": 3.5, "LT": 3.0})
        self.assertEqual(len(out), 1)
        self.assertEqual(survfc.from_sep({"table": None}, "x"), {})

    def test_focus_and_weo(self):
        out = survfc.from_focus({"date": "2030-06-20", "rows": [{"key": "SELIC", "cells": {"2030": {"now": 12.0},
                                                                                        "2031": {"now": None}}}]})
        self.assertEqual(out[("BR", "rate")][0]["values"], {"2030": 12.0})
        weo = survfc.from_weo({"NGDP_RPCH": {"BRA": {"2030": 2.123}, "EURO": {"2030": 1.0}}}, ["2030", "2031"])
        self.assertEqual(weo[("BR", "gdp")][0]["values"], {"2030": 2.12})
        self.assertIn(("XM", "gdp"), weo)


class SurveyRoute(Fixtures):
    def test_route(self):
        out = survfc.h_surv({})
        self.assertEqual([a["code"] for a in out["areas"]], ["US", "XM", "BR"])
        self.assertEqual(out["years"][0], "2030")
        self.assertTrue(out["areas"][0]["variables"])


def cmo_runs(rows: int = 32) -> list:
    """Positioned text in the layout of the forecast PDF: header, group headings, then name, unit and ten numbers."""
    runs = [(1, 700, 75, "Commodity"), (1, 700, 212, "Unit")]
    heads = ["2030", "2031", "2032f", "2033f", "2034f", "2032f", "2033f", "2034f", "2032f", "2033f"]
    runs += [(1, 700, 260 + 30 * i, h) for i, h in enumerate(heads)]
    runs.append((1, 690, 75, "Energy"))
    y = 680
    for n in range(rows):
        name = "Crude oil, Brent" if n == 0 else f"Thing {chr(65 + n % 26)}{n // 26}x"
        unit = "$/bbl" if n == 0 else "$/mt"
        cells = ["80.0", "1,234", "90.0", "…", "70.0", "5.0", "-4.0", "-3.0", "85.0", "..."]
        runs += [(1, y, 75, f"   {name}"), (1, y, 212, unit)] + [(1, y, 260 + 30 * i, c) for i, c in enumerate(cells)]
        y -= 10
    runs.append((1, y, 75, "October 2031 forecasts"))
    runs.append((1, y - 10, 75, "April 2031 forecasts (prices)"))
    return runs


class CommodityOutlook(unittest.TestCase):
    def test_rows_are_read_by_position(self):
        out = wbcmo.parse_runs(cmo_runs())
        self.assertEqual(out["years"], ["2030", "2031", "2032", "2033", "2034"])
        self.assertEqual(out["prev_years"], ["2032", "2033"])
        self.assertEqual(out["previous"], "April 2031")
        brent = next(r for r in out["rows"] if r["name"] == "Crude oil, Brent")
        self.assertEqual((brent["unit"], brent["group"], brent["kind"]), ("$/bbl", "Energy", "price"))
        self.assertEqual(brent["values"], {"2030": 80.0, "2031": 1234.0, "2032": 90.0, "2033": None, "2034": 70.0})
        self.assertEqual(brent["prev"], {"2032": 85.0, "2033": None})

    def test_an_unknown_layout_is_an_error(self):
        self.assertRaises(SourceError, wbcmo.parse_runs, [(1, 1, 1, "nothing")])
        self.assertRaises(SourceError, wbcmo.parse_runs, cmo_runs(5))

    def test_latest_link(self):
        page = ('<a href="https://thedocs.worldbank.org/x/CMO-April-2030-Forecasts.pdf">a</a>'
                '<a href="https://thedocs.worldbank.org/y/CMO-October-2030-Forecasts.pdf">b</a>')
        self.assertEqual(wbcmo.latest_link(page),
                         ("https://thedocs.worldbank.org/y/CMO-October-2030-Forecasts.pdf", "October 2030"))
        self.assertIsNone(wbcmo.latest_link("<html></html>"))

    def test_annual_averages_need_all_twelve_months(self):
        months = {f"2030-{m:02d}": float(m) for m in range(1, 13)}
        months["2031-01"] = 5.0
        out = cpfc.annual_steo({"forecast_from": "2030-07", "series": {"BREPUUS": months}})
        self.assertEqual(out[0]["values"], {"2030": 6.5})
        self.assertEqual(out[0]["forecast"], ["2030"])
        self.assertEqual(cpfc.annual_steo({"series": {}}), [])

    def test_latest_price_uses_the_pink_sheet_names_and_drops_stopped_series(self):
        rows = [{"name": "Natural gas, United States", "kind": "price"}, {"name": "Shrimp", "kind": "price"},
                {"name": "Energy", "kind": "index"}]
        pink = {"Natural gas, US": {"obs": {"2030-05": 3.251}}, "Shrimps, Mexican": {"obs": {"2027-10": 9.0}},
                "Energy": {"obs": {"2030-05": 1.0}}}
        out = cpfc.latest_prices(rows, pink)
        self.assertEqual(out[0]["last"], {"month": "2030-05", "value": 3.25})
        self.assertIsNone(out[1]["last"])
        self.assertIsNone(out[2]["last"])


class CommodityRoute(Fixtures):
    def test_route(self):
        out = cpfc.h_cpfc({})
        self.assertTrue(out["fixture"])
        brent = next(r for r in out["wb"]["rows"] if r["name"] == "Crude oil, Brent")
        self.assertEqual(brent["last"], {"month": "2030-05", "value": 81.5})
        self.assertEqual([r["id"] for r in out["steo"]["rows"]], ["BREPUUS", "WTIPUUS", "NGHHUUS"])


if __name__ == "__main__":
    unittest.main()
