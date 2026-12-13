"""MUNI: state ratings wikitext parsing, composite / split rules and the supply view (fixtures)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import io
import socket
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from personalbb_worker import config, muni
from personalbb_worker.net import SourceError
from personalbb_worker.sources import muni_offers as mo
from personalbb_worker.net import SourceError
from personalbb_worker.sources import muni_calendars as mc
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


class RatingChanges(unittest.TestCase):
    def sale(self, day, **kw):
        return {"Issuer": "Sample USD", "DebtType": "General Obligation Bond", "SourceofRepayment": "Property Tax Revenues",
                "EnhancementType": "None", "IssueName": "GO Bonds", "SaleDate": f"{day}T00:00:00", "CDIACNumber": day, **kw}

    def test_underlying_rating_only(self):
        self.assertEqual(md.underlying("AA/A+", "Insurance", "S&P"), "A+")
        self.assertIsNone(md.underlying("AA", "Insurance", "S&P"))  # the insurer's rating only
        self.assertIsNone(md.underlying("AA+", "Letter of Credit", "S&P"))
        self.assertIsNone(md.underlying("A-1+", None, "S&P"))
        self.assertIsNone(md.underlying("Baa1/Baa2", "None", "Moody's"))
        self.assertEqual(md.underlying("Aa1 (Series A-T only)", None, "Moody's"), "Aa1")

    def test_changes_between_sales(self):
        records = [self.sale("2022-03-01", SPRating="A+", MoodysRating="A1"),
                   self.sale("2023-03-01", SPRating="AA/A+", EnhancementType="Insurance"),  # same underlying
                   self.sale("2024-03-01", SPRating="AA-", MoodysRating="A2"),
                   self.sale("2025-03-01", SPRating="BBB", IssueName="GO Bonds, School Facilities Improvement District No. 2"),
                   self.sale("2025-04-01", SPRating="A", DebtType="Conduit Revenue Bond")]
        got = md.rating_changes(records)
        self.assertEqual([(r["agency"], r["from"], r["to"], r["action"], r["notches"], r["from_date"], r["to_date"]) for r in got],
                         [("S&P", "A+", "AA-", "upgrade", 1, "2023-03-01", "2024-03-01"),
                          ("Moody's", "A1", "A2", "downgrade", 1, "2022-03-01", "2024-03-01")])

    def test_view_of_the_actions_route(self):
        with mock.patch.object(config, "MODE", "fixtures"), \
                mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used")):
            got = muni.h_actions({"view": "changes"})
            self.assertEqual((got["rows"][0]["agency"], got["rows"][0]["action"]), ("Moody's", "upgrade"))
            self.assertEqual(got["year"], [{"agency": "Moody's", "upgrades": 1, "downgrades": 0}])
            self.assertEqual(muni.h_actions({"view": "changes", "q": "nowhere"})["total"], 0)


def offer_row(state, description, coupon, maturity, mark, ytm, wcy, to, price, sp="", qty="45"):
    cells = [state, "", sp, f"{qty}&nbsp;", "", f'<a href="/fmsbonds/bondorder.do?brokerageId=10&amp;bondInventoryId=1">{description}</a>',
             coupon, maturity, mark, ytm, wcy, to, price]
    return "<tr>\n" + "".join(f'<td align="center" nowrap>\n\t{c}\n</td>' for c in cells) + "</tr>"


class Offers(unittest.TestCase):
    PAGE = ("<table><tr><td>State</td><td>Moody</td></tr><tr height='13'><td></td></tr>"
            + offer_row("FL", "CYPRESS MILL CDD FL SPECIAL", "4.500", "12/15/2030", "", "4.500", "4.500", "", "99.999")
            + offer_row("TX", "PRINCETON TX SPL ASSMNT REV", "5.000", "09/01/2041", "", "4.800", "4.000", "C", "102.000", sp="AA")
            + offer_row("FL", "CAPITAL PROJS FL FIN AUTH", "6.000", "07/01/2061", "AMT", "5.681", "5.350", "C", "104.805")
            + "</table>")

    def test_parse_the_printable_list(self):
        rows = mo.parse(self.PAGE)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1], {"state": "TX", "moodys": None, "sp": "AA", "qty": 45.0, "description": "PRINCETON TX SPL ASSMNT REV",
                                   "coupon": 5.0, "maturity": "2041-09-01", "mark": None, "ytm": 4.8, "wcy": 4.0, "to": "C", "price": 102.0})
        with self.assertRaises(SourceError):
            mo.parse("<html>blocked</html>")

    def test_view_filters_and_computed_yields(self):
        rows = mo.parse(self.PAGE)
        v = muni.offers_view(rows, date(2026, 12, 12))
        first, amt = v["rows"][0], v["rows"][2]
        self.assertEqual(first["tey"], round(4.5 / 0.63, 3))
        self.assertEqual(first["current_yield"], round(4.5 / 99.999 * 100, 3))
        self.assertIsNone(amt["tey"])  # AMT bonds have no taxable equivalent
        self.assertEqual([b["band"] for b in v["bands"]], ["0-5", "10-20", "30+"])
        fl = muni.offers_view(rows, date(2026, 12, 12), state="fl", term="capital")
        self.assertEqual((len(fl["rows"]), fl["total"], fl["states"]), (1, 3, ["FL", "TX"]))

    def test_route_in_fixtures(self):
        with mock.patch.object(config, "MODE", "fixtures"), \
                mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used")):
            out = muni.h_offers({"state": "FL"})
        self.assertTrue(out["rows"] and out["fixture"])
        self.assertTrue(all(r["state"] == "FL" for r in out["rows"]))


class Calendars(unittest.TestCase):
    def test_ehlers_cards(self):
        page = ('<h2>Upcoming Client Sale Dates</h2><span class="bond-card__tag-label">City of Sample, Minnesota</span>'
                '<h3 class="bond-card__title">$16,955,000.00 General Obligation Bonds, Series 2027A</h3><strong>Sale Date &amp; Time</strong>'
                '<div>December 14 2026, 10:00 AM CT</div><a href="https://x/pos1.pdf">POS</a><h2>Client Bond Issuance Results</h2>'
                '<span class="bond-card__tag-label">City of Old, Wisconsin</span><h3 class="bond-card__title">$1.00 Notes</h3>')
        got = mc.parse_ehlers(page)
        self.assertEqual([(r["state"], r["issuer"], r["issue"], r["principal"], r["sale_date"], r["url"]) for r in got],
                         [("MN", "City of Sample", "General Obligation Bonds, Series 2027A", 16955000.0, "2026-12-14", "https://x/pos1.pdf")])
        with self.assertRaises(SourceError):
            mc.parse_ehlers("<html></html>")

    def test_fiscal_advisors_blocks(self):
        page = ('<h1>Bond &amp; Note Sales</h1><div class="result"><h3>Sample - Town of, New York</h3><span><strong>Type of Issue:</strong> Bond Anticipation Notes</span>'
                '<span><strong>Amount:</strong> $0</span><span><strong>Sale/Pricing Date:</strong> February 11, 2027</span>'
                '<table><tr><th>Sale Method</th><td>Competitive</td></tr></table><a href="/assets/a-NOS.pdf">NOS</a></div>')
        r = mc.parse_fiscal(page)[0]
        self.assertEqual((r["state"], r["principal"], r["sale_date"], r["sale_type"]), ("NY", None, "2027-02-11", "Competitive"))
        self.assertEqual(r["url"], "https://www.fiscaladvisors.com/assets/a-NOS.pdf")

    def test_philadelphia_table(self):
        page = ('<h3>Upcoming sales</h3><table><tr><th>Issue name</th></tr><tr><td>Water Bonds</td><td>$500,000,000</td>'
                '<td>New money</td><td>January 2027</td></tr><tr><td>Lease Bonds</td><td>$35,000,000</td><td>New money</td><td>TBD</td></tr></table>')
        self.assertEqual([(r["issue"], r["principal"], r["sale_date"], r["sale_month"]) for r in mc.parse_phila(page)],
                         [("Water Bonds", 500e6, None, "2027-01"), ("Lease Bonds", 35e6, None, None)])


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
            self.assertEqual({r["state"] for r in c["upcoming"]}, {"CA", "NY", "MN"})
            self.assertEqual([x["ok"] for x in c["coverage"]], [True] * 4)
            self.assertEqual(c["undated"][0]["state"], "PA")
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
