"""EIU country report: the forecast grid cut and median, the World Bank GEP parser, the narrative built only from the
report's numbers, and the route in fixtures mode (offline)."""

import _isolation  # noqa: F401  (pins temp dirs before personalbb_worker is imported)

import unittest
from unittest import mock

from personalbb_worker import config, countryreport as R
from personalbb_worker.net import SourceError


def grid():
    def cell(value, contributors=None, kind="forecast"):
        return {"value": value, "kind": kind, "contributors": contributors or {}}

    return {"columns": [{"key": k} for k in ("2025", "2026", "2027", "2028")],
            "sections": [{"rows": [
                {"id": "gdp", "label": "Real GDP", "unit": "% y/y", "digits": 1,
                 "cells": [cell(3.0, {"imf": 2.9}, "actual"), cell(2.0, {"imf": 2.0, "oecd": 1.8}),
                           cell(2.2, {"imf": 2.2}), cell(None)]},
                {"id": "retail", "label": "Retail sales", "unit": "%", "digits": 1, "cells": [cell(1.0)] * 4},
            ]}],
            "sources": {"imf": {"name": "IMF World Economic Outlook"}}}


class Parts(unittest.TestCase):
    def test_gep_parser_skips_missing_values(self):
        payload = [{"page": 1}, [{"date": "2027", "value": 2.19999}, {"date": "2028", "value": None}]]
        self.assertEqual(R.parse_gep(payload), {"2027": 2.2})
        with self.assertRaises(SourceError):
            R.parse_gep({"message": "x"})

    def test_grid_keeps_actuals_and_adds_world_bank_to_the_median(self):
        out = R.forecast_grid(grid(), {"2025": 9.9, "2026": 1.0, "2027": 3.0}, 2026)
        self.assertEqual(out["years"], ["2025", "2026", "2027", "2028"])
        self.assertEqual([r["id"] for r in out["rows"]], ["gdp"])  # rows outside the report are dropped
        a, b, c, d = out["rows"][0]["cells"]
        self.assertEqual((a["value"], a["kind"]), (3.0, "actual"))
        self.assertNotIn("wb", a["values"])  # no World Bank value on a year that already happened
        self.assertEqual(b["value"], 1.8)  # median of 2.0, 1.8, 1.0
        self.assertEqual(c["value"], 2.6)  # median of 2.2, 3.0
        self.assertIsNone(d["value"])  # nothing published: None, never zero
        self.assertEqual(out["contributors"]["wb"], "World Bank GEP")
        self.assertEqual(out["contributors"]["oecd"], "OECD Economic Outlook")

    def test_democracy_newest_year_of_one_country(self):
        data = (b"Entity,Code,Year,Electoral democracy index,World region according to OWID\n"
                b"Brazil,BRA,2025,0.784,South America\nBrazil,BRA,2024,0.799,South America\nChad,TCD,2025,,Africa\n")
        self.assertEqual(R.parse_democracy(data, "BRA"), (0.784, 2025))
        self.assertIsNone(R.parse_democracy(data, "TCD"))
        with self.assertRaises(SourceError):
            R.parse_democracy(b"<html>", "BRA")

    def test_empty_grid(self):
        self.assertEqual(R.forecast_grid(None, {}, 2026)["rows"], [])

    def test_narrative_uses_only_numbers_present(self):
        country = {"panel": {"target": {"mid": 3.0}}}
        look = {"years": [2025, 2026, 2027, 2028, 2029, 2030], "rows": []}
        self.assertEqual(R.narrative(country, 2026, look, {"rows": []}, {}, {}), [])
        look["rows"] = [{"id": "GGXWDG_NGDP", "values": [80, 82, 84, 86, 88, 90]},
                        {"id": "BCA_NGDPD", "values": [None, -2.5, None, None, None, None]}]
        g = R.forecast_grid(grid(), {}, 2026)
        text = R.narrative(country, 2026, look, g, {"SP": {"rating": "BB"}, "FITCH": None}, {"stability": (-0.5, 2024)})
        en = " ".join(s[1] for s in text)
        self.assertIn("accelerates from 1.9% in 2026 to 2.2% in 2027", en)
        self.assertIn("gross debt rises from 82.0% to 90.0% of GDP by 2030", en)
        self.assertIn("current account deficit of 2.5% of GDP", en)
        self.assertIn("S&P BB.", en)
        self.assertIn("below the world average", en)
        self.assertNotIn("Fitch", en)


class Route(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(config, "MODE", "fixtures")
        p.start()
        self.addCleanup(p.stop)

    def test_country_report(self):
        out = R.ROUTES_GET[0][1]({}, "BR")
        self.assertEqual(out["country"]["iso3"], "BRA")
        self.assertEqual([a["id"] for a in out["risk"]], [a[0] for a in R.AREAS])
        self.assertTrue(all(a["items"] for a in out["risk"]), out["errors"])
        self.assertTrue(out["outlook"]["rows"])
        self.assertEqual(len(out["outlook"]["years"]), 6)
        self.assertTrue(out["forecasts"]["rows"])
        self.assertTrue(out["narrative"])
        for key in ("source", "ingested_at", "stale"):
            self.assertIn(key, out)

    def test_world_is_refused(self):
        with self.assertRaises(ValueError):
            R.resolve("WLD")


if __name__ == "__main__":
    unittest.main()
