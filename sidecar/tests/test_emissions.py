"""EMIS, EMNA and EMIT: the grapher CSV, parents of US facilities and the routes (emissions.py, sources/ghgrp.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import socket
import unittest
from unittest import mock

from personalbb_worker import config, emissions as E, net
from personalbb_worker.sources import ghgrp as G


class Parsers(unittest.TestCase):
    def test_owid_csv_from_1990_without_blank_codes(self):
        data = b"Entity,Code,Year,Waste,Transport\nBrazil,BRA,1989,1,2\nBrazil,BRA,1990,3,\nSomewhere,,1990,1,1\n"
        got = E.parse_owid(data)
        self.assertEqual(got["columns"], ["Waste", "Transport"])
        self.assertEqual(got["rows"], {"BRA": {1990: [3.0, None]}})
        with self.assertRaises(net.SourceError):
            E.parse_owid(b"a,b,c\n")

    def test_total_row_needs_a_value_and_never_invents_one(self):
        table = {"names": {"BRA": "Brazil"}, "rows": {"BRA": {2023: [2e9], 2024: [None]}}}
        got = E.total_row("BRA", table, {2023: [4e10]})
        self.assertEqual((got["year"], got["mt"], got["share"], got["y_pct"]), (2023, 2000.0, 5.0, None))
        self.assertIsNone(E.total_row("XXX", table, {}))

    def test_parents_and_shares(self):
        self.assertEqual(G.parents_of("A INC (60%); B LP (40%)"), [("A INC", 0.6), ("B LP", 0.4)])
        self.assertEqual(G.parents_of("SOLO"), [("SOLO", 1.0)])

    def test_company_names_match_through_suffixes_but_not_other_companies(self):
        self.assertTrue(E.matches("EXXON MOBIL CORP", "EXXONMOBIL HOLDINGS CORP"))
        self.assertTrue(E.matches("THE SOUTHERN CO", "SOUTHERN CO/THE"))
        self.assertTrue(E.matches("Duke Energy Corp", "DUKE ENERGY CORP"))
        self.assertFalse(E.matches("SOUTHERN COPPER CORP", "SOUTHERN CO/THE"))
        self.assertFalse(E.matches("", "X"))

    def test_security_ids(self):
        self.assertEqual(E.security_id("petr4.sa"), ("PETR4", "PETR4"))
        self.assertEqual(E.security_id("XOM.US"), ("XOM", "XOM.US"))
        self.assertEqual(E.security_id("XOM US"), ("XOM", "XOM.US"))

    def test_parent_totals_are_weighted_by_ownership(self):
        data = {"facilities": G._fixture()["facilities"]}
        rows = {r["name"]: r for r in E.by_parent(data["facilities"])}
        self.assertEqual(rows["EXEMPLO POWER LLC"]["co2e_t"], 2_400_000)
        self.assertEqual(rows["OUTRO PARTNER LP"]["co2e_t"], 1_600_000)


class Routes(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(config, "MODE", "fixtures"),
                  mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used"))):
            p.start()
            self.addCleanup(p.stop)

    def test_regions_of_the_world_and_of_a_country(self):
        got = E.h_regions({})
        self.assertEqual(got["code"], "OWID_WRL")
        self.assertTrue(got["regions"] and got["countries"] and got["sectors"])
        self.assertEqual(E.h_regions({"code": "bra"})["selected"]["code"], "BRA")
        with self.assertRaises(ValueError):
            E.h_regions({"code": "../x"})

    def test_companies_search_and_one_ticker(self):
        self.assertTrue(E.h_emit({})["parents"])
        got = E.h_emit({"q": "steel"})
        self.assertEqual([p["name"] for p in got["parents"]], ["EXEMPLO STEEL INC"])
        with mock.patch.object(E.secmaster, "ids_for", return_value={"name": "Exemplo Energy Corp"}):
            mine = E.h_emit_ticker({}, "EXM US")
        self.assertEqual((mine["ticker"], mine["n_facilities"], mine["co2e_t"]), ("EXM", 1, 12_000_000))
        with mock.patch.object(E.secmaster, "ids_for", return_value={}):
            with self.assertRaises(ValueError):
                E.h_emit_ticker({}, "NOPE")

    def test_north_america(self):
        got = E.h_na({})
        self.assertEqual([c["code"] for c in got["countries"]], ["USA", "CAN", "MEX"])
        self.assertTrue(got["us"]["parents"])


if __name__ == "__main__":
    unittest.main()
