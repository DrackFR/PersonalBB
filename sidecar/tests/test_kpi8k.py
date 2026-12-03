"""ALTD kpi8k: 8-K item 2.02 listing, filing index, sentence splitting and the per-ticker KPI extractors, on sentences
and table rows copied from real releases (WING, SBUX, WMT, CMG, MCD). No network."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import config
from personalbb_worker.sources import kpi8k as K


def p(text, h=None):
    b = {"text": text}
    if h:
        b["h"] = True
    return b


def t(*rows):
    return {"text": " ".join(" ".join(r) for r in rows), "rows": [list(r) for r in rows]}


def kv(rows):
    return {r["kpi"]: r["value"] for r in rows}


# Wingstop Q3 2026 (EX-99.1 of 2026-10-28): highlights, outlook (must not match), key metrics table, unit count
WING_2026Q3 = [
    p("Wingstop Inc. Reports Fiscal Third Quarter 2026 Financial Results", h=True),
    p("▪System-wide sales of $1.4 billion increased 6.0% vs. Q3 2025"),
    p("▪Domestic same store sales decreased 5.4% vs. Q3 2025"),
    p("As of September 26, 2026, there were 3,331 Wingstop restaurants system-wide."),
    p("•A decline of approximately 6.5% to 7% in domestic same store sales growth;"),
    t(["Number of system-wide restaurants open at end of period", "3,331", "2,932"],
      ["System-wide sales (in millions)", "$ 1,437", "$ 1,356"],
      ["Domestic same store sales growth", "(5.4) %", "(5.6) %"]),
]
# Wingstop Q2 2024 (2024-07-31): the comps figure is in a heading
WING_2024Q2 = [
    p("Domestic Same Store Sales Increased 28.7%, Driven by Transaction Growth", h=True),
    p("▪System-wide sales increased 45.2% to $1.2 billion"),
    p("As of June 29, 2024, there were 2,352 Wingstop restaurants system-wide."),
]
# Wingstop Q4 2024 (2025-02-19): the quarter's bullets come before the full year's
WING_2024Q4 = [
    p("▪System-wide sales increased 27.6% to $1.2 billion"),
    p("▪Domestic same store sales increased 10.1%"),
    p("Fiscal Year 2024 Highlights", h=True),
    p("▪System-wide sales increased 36.8% to $4.8 billion"),
    p("▪Domestic same store sales increased 19.9%"),
]

# Starbucks Q4 FY2026 (2026-10-29): only the quarter's highlights count, not the full year's below them
SBUX_FY26Q4 = [
    p("Starbucks Reports Q4 and Full Fiscal Year 2026 Results", h=True),
    p("Global Q4 Comparable Coffeehouse Sales Up 7.2%"),
    p("Q4 Fiscal Year 2026 Highlights", h=True),
    p("•Global comparable coffeehouse sales increased 7.2%, primarily driven by a 5.2% increase in average ticket and a "
      "1.8% increase in comparable transactions"),
    p("◦North America comparable coffeehouse sales increased 7.9%, primarily driven by a 5.0% increase in average ticket "
      "and a 2.7% increase in comparable transactions; U.S. comparable coffeehouse sales increased 7.7%, primarily "
      "driven by a 5.2% increase in average ticket and a 2.4% increase in comparable transactions"),
    p("◦International comparable coffeehouse sales increased 0.9%, primarily driven by a 3.7% increase in average "
      "ticket, partially offset by a 2.8% decline in comparable transactions"),
    p("•Consolidated net revenues decreased 4% to $9.1 billion, including on a constant currency basis"),
    p("Full Fiscal Year 2026 Highlights", h=True),
    p("•Global comparable coffeehouse sales increased 6.2%, primarily driven by a 3.2% increase in comparable "
      "transactions and a 3.0% increase in average ticket"),
    p("◦North America comparable coffeehouse sales increased 6.6%, primarily driven by a 3.6% increase in comparable "
      "transactions and a 3.0% increase in average ticket; U.S. comparable coffeehouse sales increased 6.5%, primarily "
      "driven by a 3.4% increase in comparable transactions and a 3.0% increase in average ticket"),
]
# Starbucks Q4 FY2024 (2024-10-30) and Q2 FY2025 (2025-04-29): "North America and U.S.", "were flat"
SBUX_FY24Q4 = [
    p("Q4 Fiscal Year 2024 Highlights", h=True),
    p("•Global comparable store sales declined 7%, driven by an 8% decline in comparable transactions, partially offset "
      "by a 2% increase in average ticket"),
    p("◦North America and U.S. comparable store sales declined 6%, driven by a 10% decline in comparable transactions, "
      "partially offset by a 4% increase in average ticket"),
    p("◦International comparable store sales declined 9%, driven by a 5% decline in average ticket and a 4% decline in "
      "comparable transactions; China comparable store sales declined 14%, driven by an 8% decline in average ticket "
      "and a 6% decline in comparable transactions"),
]
SBUX_FY25Q2 = [
    p("Q2 Fiscal Year 2025 Highlights", h=True),
    p("•Global comparable store sales declined 1%, driven by a 2% decline in comparable transactions, partially offset "
      "by a 1% increase in average ticket"),
    p("◦International comparable store sales increased 2%, driven by a 3% increase in comparable transactions, "
      "partially offset by a 1% decline in average ticket; China comparable store sales were flat, driven by a 4% "
      "increase in comparable transactions, offset by a 4% decline in average ticket"),
    p("Q2 North America Segment Results", h=True),
    t(["Change in Comparable Store Sales (1)", "(1)%", "(3)%"]),
]

# Walmart Q3 FY27 (2026-11-19): segment table (footnote digit glued to the label) and the comparable sales table
WMT_FY27Q3 = [
    t(["Walmart U.S.", "Q3 FY27", "Q3 FY26", "Change"],
      ["Net sales", "$125.0", "$120.7", "$4.3", "3.6%"],
      ["Comp sales (ex. fuel)2", "2.9%", "4.5%", "NP", "NP"]),
    t(["Sam’s Club U.S.", "Q3 FY27", "Q3 FY26", "Change"],
      ["Comp sales (ex. fuel)1", "4.9%", "3.8%", "NP", "NP"]),
    t(["With Fuel", "Without Fuel", "Fuel Impact"],
      ["13 Weeks Ended", "13 Weeks Ended", "13 Weeks Ended", "13 Weeks Ended", "13 Weeks Ended", "13 Weeks Ended"],
      ["10/30/2026", "10/31/2025", "10/30/2026", "10/31/2025", "10/30/2026", "10/31/2025"],
      ["Walmart U.S.", "3.4%", "4.6%", "2.9%", "4.5%", "0.5%", "0.1%"],
      ["Sam’s Club U.S.", "9.7%", "2.6%", "4.9%", "3.8%", "4.8%", "(1.2%)"]),
]
# Walmart Q4 FY26 (2026-02-19): quarter and full-year columns; the year before had a 14-week fourth quarter
WMT_FY26Q4 = [
    t(["Walmart U.S.", "Q4 FY26", "Q4 FY25", "Change", "FY26", "FY25", "Change"],
      ["Net sales", "$129.2", "$123.5", "$5.7", "4.6%", "$483.0", "$462.4", "$20.6", "4.4%"],
      ["Comp sales (ex. fuel)2", "4.6%", "4.6%", "NP", "NP", "4.6%", "4.5%", "NP", "NP"]),
    t(["Sam’s Club U.S.", "Q4 FY26", "Q4 FY25", "Change", "FY26", "FY25", "Change"],
      ["Comp sales (ex. fuel)1", "4.0%", "6.8%", "NP", "NP", "5.1%", "5.9%", "NP", "NP"]),
    t(["With Fuel", "Without Fuel", "Fuel Impact"],
      ["13 Weeks Ended", "14 Weeks Ended1", "13 Weeks Ended", "14 Weeks Ended1", "13 Weeks Ended", "14 Weeks Ended1"],
      ["1/30/2026", "1/31/2025", "1/30/2026", "1/31/2025", "1/30/2026", "1/31/2025"],
      ["Walmart U.S.", "4.6%", "4.6%", "4.6%", "4.6%", "0.0%", "0.0%"],
      ["Sam’s Club U.S.", "2.8%", "5.3%", "4.0%", "6.8%", "(1.2%)", "(1.5%)"]),
]
# the same layout one year earlier (constructed): this year's column is the 14-week one
WMT_FY25Q4_LAYOUT = [
    t(["Walmart U.S.", "Q4 FY25", "Q4 FY24", "Change"], ["Comp sales (ex. fuel)2", "4.6%", "4.0%", "NP", "NP"]),
    t(["With Fuel", "Without Fuel", "Fuel Impact"], ["14 Weeks Ended1", "13 Weeks Ended"], ["1/31/2025", "1/26/2024"]),
]

# Chipotle Q3 2026 (2026-10-28)
CMG_2026Q3 = [
    p("COMPARABLE RESTAURANT SALES INCREASE 2.1% AS CHIPOTLE DELIVERS A THIRD CONSECUTIVE QUARTER OF POSITIVE "
      "TRANSACTION GROWTH"),
    p("•Comparable restaurant sales increased 2.1%"),
    p("Total revenue in the third quarter of 2026 was $3.3 billion, an increase of 9.6% compared to the third quarter "
      "of 2025. The increase was driven by new restaurant openings and, to a lesser extent, comparable restaurant "
      "sales. Comparable restaurant sales increased 2.1%, including a 1.3% increase in average check and a 0.8% "
      "increase in transactions."),
    p("•Full year comparable restaurant sales growth in the low single digit range"),
]

# McDonald's Q3 2026 (2026-11-04): bullets, then the COMPARABLE SALES table (bare numbers in the middle rows)
MCD_2026Q3_BULLETS = [
    p("•Global Systemwide sales* increased 4% to over $38 billion for the quarter"),
    p("Third quarter financial performance:"),
    p("•Global comparable sales increased 1.5%:"),
    p("•U.S. decreased 0.2%"),
    p("•International Operated Markets increased 1.4%"),
    p("•International Developmental Licensed Markets increased 4.2%"),
    p("•Consolidated revenues increased 1% (1% in constant currencies)."),
]
MCD_2026Q3_TABLE = [
    p("COMPARABLE SALES"),
    p("Increase/(Decrease)", h=True),
    p("Quarters Ended September 30,"),
    t(["2026", "2025"], ["U.S.", "(0.2)%", "2.4%"], ["International Operated Markets", "1.4", "4.3"],
      ["International Developmental Licensed Markets", "4.2", "4.7"], ["Total Company", "1.5%", "3.6%"]),
    p("•U.S.: Comparable sales declined slightly as negative comparable guest counts were largely offset by positive "
      "check growth."),
]

INDEX_HTML = """
<table class="tableFile" summary="Document Format Files">
 <tr><th scope="col">Seq</th><th scope="col">Description</th><th scope="col">Document</th><th scope="col">Type</th><th scope="col">Size</th></tr>
 <tr><td scope="row">1</td><td scope="row">8-K</td>
  <td scope="row"><a href="/ix?doc=/Archives/edgar/data/1636222/000162828026067723/wing-20261027.htm">wing-20261027.htm</a> &nbsp;&nbsp;<span style="color: green">iXBRL</span></td>
  <td scope="row">8-K</td><td scope="row">43769</td></tr>
 <tr class="evenRow"><td scope="row">2</td><td scope="row">EX-99.1</td>
  <td scope="row"><a href="/Archives/edgar/data/1636222/000162828026067723/a991wingearningsreleasedra.htm">a991wingearningsreleasedra.htm</a></td>
  <td scope="row">EX-99.1</td><td scope="row">193104</td></tr>
 <tr><td scope="row">6</td><td scope="row"></td>
  <td scope="row"><a href="/Archives/edgar/data/1636222/000162828026067723/image_0.jpg">image_0.jpg</a></td>
  <td scope="row">GRAPHIC</td><td scope="row">36956</td></tr>
 <tr class="evenRow"><td scope="row">&nbsp;</td><td scope="row">Complete submission text file</td>
  <td scope="row"><a href="/Archives/edgar/data/1636222/000162828026067723/0001628280-26-067723.txt">0001628280-26-067723.txt</a></td>
  <td scope="row">&nbsp;</td><td scope="row">428979</td></tr>
</table>
"""


class TextHelpers(unittest.TestCase):
    def test_sentences_keep_decimals_and_abbreviations(self):
        s = K.sentences(CMG_2026Q3[2]["text"])
        self.assertEqual(len(s), 3)
        self.assertTrue(s[0].endswith("third quarter of 2025."))
        self.assertTrue(s[2].startswith("Comparable restaurant sales increased 2.1%, including a 1.3% increase"))
        self.assertEqual(K.sentences("Domestic same store sales decreased 5.4% vs. Q3 2025. U.S. sales rose. Next one."),
                         ["Domestic same store sales decreased 5.4% vs. Q3 2025.", "U.S. sales rose.", "Next one."])

    def test_pct_cells(self):
        self.assertAlmostEqual(K.pct_cell("(5.4) %"), -0.054)
        self.assertAlmostEqual(K.pct_cell("2.9%"), 0.029)
        self.assertAlmostEqual(K.pct_cell("(1.2%)"), -0.012)
        self.assertAlmostEqual(K.pct_cell("-0.3%"), -0.003)
        self.assertAlmostEqual(K.pct_cell("3.4%2"), 0.034)
        self.assertIsNone(K.pct_cell("NP"))
        self.assertIsNone(K.pct_cell("$1,437"))
        self.assertIsNone(K.pct_cell("1.4"))
        self.assertAlmostEqual(K.pct_cell("1.4", loose=True), 0.014)
        self.assertAlmostEqual(K.pct_cell("(0.2)%", loose=True), -0.002)
        self.assertEqual(K.count_cell("3,331"), 3331.0)
        self.assertIsNone(K.count_cell("$ 1,437"))

    def test_signed_and_clean(self):
        self.assertAlmostEqual(K.signed("decreased", "5.4"), -0.054)
        self.assertAlmostEqual(K.signed("declined", "14"), -0.14)
        self.assertAlmostEqual(K.signed("increased", "2.1"), 0.021)
        self.assertEqual(K.signed("were flat", None), 0.0)
        self.assertIsNone(K.signed("increased", None))
        self.assertEqual(K.clean("•Comparable restaurant sales increased 2.1%"), "Comparable restaurant sales increased 2.1%")
        self.assertEqual(K.clean("◦North  America"), "North America")


class Wingstop(unittest.TestCase):
    def test_q3_2026(self):
        rows = K.extract("WING", WING_2026Q3)
        got = kv(rows)
        self.assertAlmostEqual(got["sws_growth"], 0.060)
        self.assertAlmostEqual(got["sss_dom"], -0.054)  # not the -6.5 % to -7 % of the outlook
        self.assertEqual(got["units"], 3331.0)
        sss = next(r for r in rows if r["kpi"] == "sss_dom")
        self.assertEqual(sss["sentence"], "Domestic same store sales decreased 5.4% vs. Q3 2025")
        self.assertEqual(sss["extractor"], "wing/1")
        self.assertEqual(sss["unit"], "pct")

    def test_table_fallback(self):
        rows = K.extract("WING", [WING_2026Q3[-1]])
        got = kv(rows)
        self.assertAlmostEqual(got["sss_dom"], -0.054)
        self.assertEqual(got["units"], 3331.0)
        self.assertNotIn("sws_growth", got)
        self.assertEqual({r["how"] for r in rows}, {"table"})

    def test_older_formats(self):
        got = kv(K.extract("WING", WING_2024Q2))
        self.assertAlmostEqual(got["sws_growth"], 0.452)
        self.assertAlmostEqual(got["sss_dom"], 0.287)
        self.assertEqual(got["units"], 2352.0)
        got = kv(K.extract("WING", WING_2024Q4))
        self.assertAlmostEqual(got["sws_growth"], 0.276)  # the quarter, not the year's 36.8 %
        self.assertAlmostEqual(got["sss_dom"], 0.101)


class Starbucks(unittest.TestCase):
    def test_fy26_q4_quarter_section_only(self):
        rows = K.extract("SBUX", SBUX_FY26Q4)
        got = kv(rows)
        self.assertAlmostEqual(got["comps_global"], 0.072)
        self.assertAlmostEqual(got["comps_na"], 0.079)
        self.assertAlmostEqual(got["comps_us"], 0.077)
        self.assertAlmostEqual(got["comps_intl"], 0.009)
        self.assertNotIn("comps_china", got)
        us = next(r for r in rows if r["kpi"] == "comps_us")
        self.assertTrue(us["sentence"].startswith("U.S. comparable coffeehouse sales increased 7.7%"))

    def test_combined_region_and_flat(self):
        got = kv(K.extract("SBUX", SBUX_FY24Q4))
        self.assertAlmostEqual(got["comps_global"], -0.07)
        self.assertAlmostEqual(got["comps_na"], -0.06)
        self.assertAlmostEqual(got["comps_us"], -0.06)
        self.assertAlmostEqual(got["comps_intl"], -0.09)
        self.assertAlmostEqual(got["comps_china"], -0.14)
        got = kv(K.extract("SBUX", SBUX_FY25Q2))
        self.assertEqual(got["comps_china"], 0.0)
        self.assertAlmostEqual(got["comps_intl"], 0.02)
        self.assertAlmostEqual(got["comps_global"], -0.01)


class Walmart(unittest.TestCase):
    def test_fy27_q3(self):
        rows = K.extract("WMT", WMT_FY27Q3)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kpi"], "comps_us_exfuel")
        self.assertAlmostEqual(rows[0]["value"], 0.029)  # not Sam's Club's 4.9 %
        self.assertIn("13 weeks ended 2026-10-30", rows[0]["sentence"])

    def test_fy26_q4_quarter_column_and_weeks(self):
        rows = K.extract("WMT", WMT_FY26Q4)
        self.assertAlmostEqual(rows[0]["value"], 0.046)  # the quarter, not the year's columns
        self.assertIn("13 weeks ended 2026-01-30", rows[0]["sentence"])
        rows = K.extract("WMT", WMT_FY25Q4_LAYOUT)
        self.assertIn("14 weeks ended 2025-01-31", rows[0]["sentence"])

    def test_comparable_sales_table_fallback(self):
        rows = K.extract("WMT", [WMT_FY27Q3[2]])
        self.assertAlmostEqual(rows[0]["value"], 0.029)  # "Without Fuel", this year


class ChipotleMcDonalds(unittest.TestCase):
    def test_cmg(self):
        rows = K.extract("CMG", CMG_2026Q3)
        self.assertEqual(kv(rows), {"comps": 0.021})
        self.assertEqual(rows[0]["sentence"], "Comparable restaurant sales increased 2.1%")

    def test_mcd_table(self):
        rows = K.extract("MCD", MCD_2026Q3_BULLETS + MCD_2026Q3_TABLE)
        got = kv(rows)
        self.assertAlmostEqual(got["comps_global"], 0.015)
        self.assertAlmostEqual(got["comps_us"], -0.002)
        self.assertAlmostEqual(got["comps_iom"], 0.014)
        self.assertAlmostEqual(got["comps_idl"], 0.042)
        self.assertEqual({r["how"] for r in rows}, {"table"})

    def test_mcd_bullets_without_table(self):
        got = kv(K.extract("MCD", MCD_2026Q3_BULLETS))
        self.assertEqual(set(got), {"comps_global", "comps_us", "comps_iom", "comps_idl"})
        self.assertAlmostEqual(got["comps_us"], -0.002)
        self.assertAlmostEqual(got["comps_idl"], 0.042)


class Generic(unittest.TestCase):
    def test_generic_rule(self):
        blocks = [p("Net sales increased 5% to $2.1 billion."),
                  p("Comparable store sales increased 3.1%, driven by traffic. Same-store sales were flat in Canada.")]
        rows = K.extract("ZZZ", blocks)
        self.assertEqual(kv(rows), {"comps": 0.031})
        self.assertEqual(rows[0]["extractor"], "generic/1")
        self.assertEqual(kv(K.extract("ZZZ", [p("Same-store sales were flat for the quarter.")])), {"comps": 0.0})
        self.assertEqual(K.extract("ZZZ", [p("We expect comparable sales growth in the low single digits.")]), [])
        self.assertEqual(K.parse("ZZZ", blocks), rows)  # the contract's pure parse() is extract()

    def test_ids(self):
        self.assertEqual(K.kpis_for_symbol("wing"), ("sws_growth", "sss_dom", "units"))
        self.assertEqual(K.kpis_for_symbol("NFLX"), ("comps",))
        self.assertEqual(K.extractor_id("SBUX"), "sbux/1")
        self.assertEqual(K.extractor_id("NFLX"), "generic/1")


class Filings(unittest.TestCase):
    def test_index_and_exhibit(self):
        docs = K.parse_index(INDEX_HTML)
        self.assertEqual([d["type"] for d in docs], ["8-K", "EX-99.1", "GRAPHIC", ""])
        self.assertEqual(docs[0]["href"], "https://www.sec.gov/Archives/edgar/data/1636222/000162828026067723/wing-20261027.htm")
        ex = K.pick_exhibit(docs)
        self.assertEqual(ex["href"], "https://www.sec.gov/Archives/edgar/data/1636222/000162828026067723/"
                                     "a991wingearningsreleasedra.htm")
        alt = [{"type": "EX-99.2", "description": "Supplemental", "document": "s.htm", "href": "x"},
               {"type": "EX-99.3", "description": "Press release", "document": "pr.htm", "href": "y"}]
        self.assertEqual(K.pick_exhibit(alt)["href"], "y")
        self.assertIsNone(K.pick_exhibit([{"type": "EX-99.1", "description": "", "document": "a.jpg", "href": "z"}]))

    def test_earnings_8ks(self):
        cols = {"accessionNumber": ["0001628280-26-067723", "0001628280-26-060000", "0001628280-26-050000",
                                    "0001628280-26-040000"],
                "form": ["8-K", "8-K", "10-Q", "8-K/A"], "filingDate": ["2026-10-28", "2026-09-01", "2026-07-30", "2026-08-01"],
                "acceptanceDateTime": ["2026-10-28T11:37:17.000Z", "2026-09-01T20:30:00.000Z", "2026-07-30T21:00:00.000Z",
                                       "2026-08-01T12:00:00.000Z"],
                "items": ["2.02,9.01", "5.07", "", "2.02"], "primaryDocument": ["wing-20261027.htm", "a.htm", "q.htm", "b.htm"],
                "reportDate": ["2026-10-27", "", "", ""]}
        rows = K.earnings_8ks(K.parse_filings(cols))
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["accession"], rows[0]["release"], rows[0]["time"], rows[0]["timing"]),
                         ("0001628280-26-067723", "2026-10-28", "07:37", "bmo"))
        self.assertEqual(K.earnings_8ks(K.parse_filings(cols), since="2026-11-01"), [])

    def test_accession_checked(self):
        with self.assertRaises(ValueError):
            K.exhibit(1636222, "../etc")


class Canary(unittest.TestCase):
    def test_validate_newest(self):
        ok = {"accession": "a", "rows": [{"kpi": "sws_growth", "value": 0.06}, {"kpi": "sss_dom", "value": -0.054}]}
        self.assertIn("sss_dom -5.4%", K.validate_newest("WING", ok))
        with self.assertRaises(AssertionError):
            K.validate_newest("WING", {"accession": "a", "rows": [{"kpi": "sws_growth", "value": 0.06}]})


class Fixtures(unittest.TestCase):
    def test_no_network_in_fixtures_mode(self):
        with mock.patch.object(config, "MODE", "fixtures"), \
                mock.patch("personalbb_worker.net.get_bytes", side_effect=AssertionError("network")):
            rel = K.releases(1636222, "2025-01-01")
            self.assertTrue(rel and all(r["fixture"] for r in rel))
            self.assertTrue(all(r["release"] >= "2025-01-01" for r in rel))
            got = K.release_kpis("WING", 1636222, rel[-1]["accession"])
            self.assertTrue(got["fixture"])
            self.assertEqual(got["rows"], [])


if __name__ == "__main__":
    unittest.main()
