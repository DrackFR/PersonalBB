"""MUNI: state ratings wikitext parsing, composite / split rules and the supply view (fixtures)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import io
import socket
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from personalbb_worker import config, muni
from personalbb_worker.sources import muni_debt as md
from personalbb_worker.sources import us_state_ratings as sr

WIKI = (Path(__file__).parent / "fixtures" / "bonds" / "state_ratings.wiki").read_text(encoding="utf-8")


class Ratings(unittest.TestCase):
    def test_parse_wikitext(self):
        rows = sr.parse(WIKI)
        states = [r["state"] for r in rows]
        self.assertEqual(states[:3], ["Alabama", "Alaska", "Arizona"])
        self.assertEqual(len(states), len(set(states)))
        al = rows[0]
        self.assertEqual((al["sp"], al["moodys"], al["fitch"], al["fitch_date"]), ("AA", "Aa1", "AA+", "2022-05-10"))
        self.assertEqual((al["sp_notch"], al["moodys_notch"], al["fitch_notch"]), (2, 1, 1))
        ar = next(r for r in rows if r["state"] == "Arkansas")
        self.assertIsNone(ar["fitch"])                                   # {{n/a}}
        wy = next(r for r in rows if r["state"] == "Wyoming")
        self.assertIsNone(wy["moodys"])
        with self.assertRaises(Exception):
            sr.parse("no table here")

    def test_view(self):
        rows = sr.parse(WIKI)
        v = muni.ratings_view(rows)
        self.assertEqual(v["rows"][0]["rank"], 1)
        comp = [r["composite"] for r in v["rows"] if r["composite"] is not None]
        self.assertEqual(comp, sorted(comp))
        ak = next(r for r in v["rows"] if r["state"] == "Alaska")
        self.assertTrue(ak["split"])                                     # AA / Aa2 / A+: 2 notches apart
        self.assertEqual(muni.label_of(1.4), "AA+")
        self.assertIsNone(muni.label_of(None))
        self.assertEqual(muni.ratings_view(rows, "ala")["count"], 2)     # Alabama, Alaska
        self.assertEqual(v["recent_actions"][0]["agency"], "Fitch")


class Headlines(unittest.TestCase):
    def test_parse(self):
        got = muni.headline_action("Moody's upgrades Sample County general obligation bonds to Aa1")
        self.assertEqual((got["agencies"], got["action"], got["rating"]), (["Moody's"], "upgrade", "Aa1"))
        got = muni.headline_action("Fitch and S&P affirm school district bond rating at AA-")
        self.assertEqual((got["agencies"], got["action"], got["rating"]), (["S&P", "Fitch"], "affirm", "AA-"))
        self.assertIsNone(muni.headline_action("Sample city council meets on Tuesday"))
        self.assertIsNone(muni.headline_action("Fitch upgrades Acme Corp shares"))        # nothing municipal
        rows = muni.headline_rows([{"date": "2026-12-01", "title": "S&P downgrades city water bonds"},
                                   {"date": "2026-12-03", "title": "Moody's upgrades county bonds"},
                                   {"date": "2026-12-03", "title": "Moody's upgrades county bonds!"}])
        self.assertEqual([r["date"] for r in rows], ["2026-12-03", "2026-12-01"])
        self.assertIn('"Cook County"', muni.actions_query("Cook County"))


class Registers(unittest.TestCase):
    def test_debtwatch_issue_and_calendar(self):
        row = md.parse_issue({"CDIACNumber": "2026-1", "SoldStatus": "Proposed", "Issuer": "A", "SaleDate": "2026-12-22T00:00:00",
                              "PrincipalAmount": 10.0, "SaleTypeCompOrNeg": "Competitive", "LeadUnderwriter": "(none)"})
        self.assertEqual((row["status"], row["sale_date"], row["underwriter"]), ("proposed", "2026-12-22", None))
        past = {**row, "id": "2", "sale_date": "2026-12-01"}
        far = {**row, "id": "3", "sale_date": "2027-03-02", "principal": 5.0, "sale_type": "Negotiated"}
        v = muni.calendar_view([row, past, far], date(2026, 12, 12))
        self.assertEqual([r["id"] for r in v["upcoming"]], ["2026-1", "3"])
        self.assertEqual([r["id"] for r in v["pending"]], ["2"])
        self.assertEqual(v["weeks"][0], {"week": "2026-12-21", "deals": 1, "principal": 10.0, "competitive": 10.0})
        self.assertEqual((v["total_30d"], v["deals_30d"]), (10.0, 1))

    def test_texas_new_york_and_terms(self):
        rows = md.parse_tx([{"governmentname": "A ISD", "issuancename": "S1", "pledgetype": "GO", "totalprincipaloutstanding": "10"},
                            {"governmentname": "A ISD", "issuancename": "S1", "pledgetype": "GO", "totalprincipaloutstanding": "5"},
                            {"governmentname": "A ISD", "issuancename": "S2", "pledgetype": "GO"}])
        self.assertEqual([(r["issue"], r["outstanding"]) for r in rows], [("S1", 15.0), ("S2", None)])
        ny = md.parse_ny([{"authority_name": "D", "cusip_number": "89602R MT9", "total_amount": "1", "statement_url": {"url": "u"}}])
        self.assertEqual((ny[0]["cusip"], ny[0]["statement"]), ("89602RMT9", "u"))
        self.assertEqual(md.clean("O'Brien; DROP %"), "O''Brien DROP")

    def test_nport_and_yield(self):
        xml = b"""<?xml version="1.0"?><edgarSubmission xmlns="http://www.sec.gov/edgar/nport"><formData>
          <genInfo><repPdDate>2026-08-31</repPdDate></genInfo><invstOrSecs>
          <invstOrSec><name>State of Sample</name><title>Sample GO 5%</title><cusip>13063DGA0</cusip><balance>1000000</balance>
            <units>PA</units><valUSD>1100000</valUSD><debtSec><maturityDt>2036-08-31</maturityDt><couponKind>Fixed</couponKind>
            <annualizedRt>5.0</annualizedRt><isDefault>N</isDefault></debtSec></invstOrSec>
          <invstOrSec><name>Cash fund</name><cusip>000000000</cusip><balance>1</balance></invstOrSec>
          </invstOrSecs></formData></edgarSubmission>"""
        report, hold = md.parse_nport_xml(io.BytesIO(xml))
        self.assertEqual((report, len(hold)), ("2026-08-31", 1))
        h = hold[0]
        self.assertEqual((h["cusip"], h["par"], round(h["price"], 6), h["coupon"], h["maturity"]), ("13063DGA0", 1e6, 110.0, 5.0, "2036-08-31"))
        y = md.ytm(100.0, 5.0, "2036-08-31", date(2026, 8, 31))
        self.assertAlmostEqual(y, 5.0, places=4)
        self.assertLess(md.ytm(110.0, 5.0, "2036-08-31", date(2026, 8, 31)), 5.0)
        self.assertIsNone(md.ytm(None, 5.0, "2036-08-31", date(2026, 8, 31)))
        rows = muni.fund_matches([{"symbol": "MUB", "report": report, "holdings": hold},
                                  {"symbol": "VTEB", "report": report, "holdings": hold}], "13063d", date(2026, 12, 1))
        self.assertEqual((rows[0]["funds"], rows[0]["held_par"]), (["MUB", "VTEB"], 2e6))
        self.assertEqual(muni.fund_matches([{"symbol": "MUB", "report": report, "holdings": hold}], "sample go", date(2026, 12, 1))[0]["cusip"], "13063DGA0")

    def test_series_and_filing_lookup(self):
        got = md.series_of({"fields": ["cik", "seriesId", "classId", "symbol"], "data": [[1100663, "S000019052", "C1", "MUB"]]}, {"MUB"})
        self.assertEqual(got, {"MUB": (1100663, "S000019052")})
        atom = b"""<feed xmlns="http://www.w3.org/2005/Atom">
          <entry><content type="text/xml"><accession-number>0001-26-1</accession-number><filing-date>2026-07-25</filing-date></content></entry>
          <entry><content type="text/xml"><accession-number>0001-26-2</accession-number><filing-date>2026-10-28</filing-date></content></entry></feed>"""
        self.assertEqual(md.latest_filing(atom), ("0001-26-2", "2026-10-28"))


class Routes(unittest.TestCase):
    def test_new_fixture_routes(self):
        with mock.patch.object(config, "MODE", "fixtures"), \
                mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used")):
            a = muni.h_actions({})
            self.assertEqual([h["action"] for h in a["headlines"]].count("upgrade"), 1)
            self.assertEqual(len(a["headlines"]), 2)
            self.assertTrue(a["events"] and a["fixture"])
            c = muni.h_calendar({})
            self.assertTrue(c["upcoming"] and c["sold"] and c["weeks"])
            s = muni.h_search({"q": "sample"})
            self.assertTrue(s["ca"]["rows"] and s["tx"]["rows"] and s["ny"]["rows"])
            self.assertTrue(muni.h_search({"q": "california"})["funds"]["rows"])
            with self.assertRaises(ValueError):
                muni.h_search({"q": "ab"})

    def test_fixture_routes(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            r = muni.h_ratings({})
            self.assertTrue(r["fixture"])
            self.assertIn("Texas", r["aaa_all"])
            s = muni.h_supply({})
            self.assertIsNotNone(s["outstanding_bn"])
            self.assertEqual(len(s["holders"]), len(muni.HOLDERS) + 1)
            total_share = sum(h["share"] for h in s["holders"] if h["share"] is not None)
            self.assertAlmostEqual(total_share, 100.0, places=6)
            self.assertTrue(s["history"]["net_issuance_bn"])


if __name__ == "__main__":
    unittest.main()
