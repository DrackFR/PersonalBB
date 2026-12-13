"""PGEO: the XBRL reader on a small hand-written filing (offline)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)
import json
import unittest
from unittest import mock

from personalbb_worker import config, secsegments as s


def _ctx(cid, year, **dims):
    members = "".join(f'<xbrldi:explicitMember dimension="{a.replace("__", ":")}">{m}</xbrldi:explicitMember>' for a, m in dims.items())
    return (f'<context id="{cid}"><entity><identifier scheme="x">1</identifier>' + (f"<segment>{members}</segment>" if members else "")
            + f'</entity><period><startDate>{year}-01-01</startDate><endDate>{year}-12-31</endDate></period></context>')


def _fact(cid, value, concept="Revenues"):
    return f'<us-gaap:{concept} contextRef="{cid}" unitRef="usd" decimals="-6">{value}</us-gaap:{concept}>'


GEO, PROD, SEG = "srt__StatementGeographicalAxis", "srt__ProductOrServiceAxis", "us-gaap__StatementBusinessSegmentsAxis"


def instance() -> bytes:
    contexts, facts = [], []

    def add(cid, value, year=2025, concept="Revenues", **dims):
        contexts.append(_ctx(cid, year, **dims))
        facts.append(_fact(cid, value, concept))

    add("t", 1000), add("t0", 900, 2024)
    add("us", 600, **{GEO: "country:US"}), add("us0", 500, 2024, **{GEO: "country:US"}), add("cn", 400, **{GEO: "country:CN"})
    add("a", 100, **{PROD: "co:AlphaMember"}), add("b", 250, **{PROD: "co:BetaMember"}), add("c", 650, **{PROD: "co:GammaMember"})
    add("ab", 350, **{PROD: "co:AlphaAndBetaMember"})
    add("s1", 1000, **{SEG: "co:OnlyMember", "us-gaap__ConsolidationItemsAxis": "us-gaap:OperatingSegmentsMember"})
    add("s1o", 120, concept="OperatingIncomeLoss", **{SEG: "co:OnlyMember", "us-gaap__ConsolidationItemsAxis": "us-gaap:OperatingSegmentsMember"})
    add("two", 7, **{GEO: "country:US", PROD: "co:AlphaMember"})  # two axes: not part of any view
    add("old", 5, 2020, **{GEO: "country:JP"})
    return ('<?xml version="1.0"?><xbrl xmlns="http://www.xbrl.org/2003/instance" xmlns:us-gaap="http://fasb.org/us-gaap/2025" '
            'xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:iso4217="http://www.xbrl.org/2003/iso4217">'
            + "".join(contexts) + '<unit id="usd"><measure>iso4217:USD</measure></unit>' + "".join(facts) + "</xbrl>").encode()


LABELS = (b'<linkbase xmlns="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink"><labelLink>'
          b'<loc xlink:href="co.xsd#co_AlphaMember" xlink:label="l1"/><label xlink:label="t1" '
          b'xlink:role="http://www.xbrl.org/2003/role/label">Alpha drug [Member]</label><labelArc xlink:from="l1" xlink:to="t1"/>'
          b"</labelLink></linkbase>")


class Reader(unittest.TestCase):
    def setUp(self):
        self.got = s.build(s.parse_instance(instance()), s.parse_labels(LABELS), "2025-12-31")

    def test_single_axis_views_with_shares_and_growth(self):
        geo = self.got["geography"]
        self.assertEqual([r["label"] for r in geo["rows"]], ["United States", "China"])
        self.assertEqual((geo["rows"][0]["share"], geo["rows"][0]["growth"]), (0.6, 0.2))
        self.assertIsNone(geo["rows"][1]["prior"])
        self.assertIsNone(geo["rows"][1]["growth"])
        self.assertEqual((self.got["revenue"], self.got["revenue_prior"], self.got["currency"]), (1000, 900, "USD"))

    def test_aggregate_members_are_left_out(self):
        products = self.got["products"]
        self.assertEqual(products["dropped"], ["Alpha And Beta"])
        self.assertEqual([r["label"] for r in products["rows"]], ["Gamma", "Beta", "Alpha drug"])
        self.assertFalse(products["overlapping"])

    def test_segments_keep_operating_income(self):
        self.assertEqual(self.got["segments"]["rows"][0]["operating_income"], 120)

    def test_unexplained_overlap_is_said_not_fixed(self):
        self.assertEqual(s.drop_aggregates({"a": 70.0, "b": 60.0}, 100.0), ([], True))
        self.assertEqual(s.drop_aggregates({"a": 40.0, "b": 50.0}, 100.0), ([], False))


class Route(unittest.TestCase):
    def test_tickers_and_files(self):
        self.assertEqual(s.sec_ticker("VALE3"), "VALE")
        self.assertIsNone(s.sec_ticker("WEGE3"))
        self.assertEqual(s.sec_ticker("AAPL.US"), "AAPL")
        self.assertEqual(s.filing_files(["a-20251231.htm", "a-20251231_htm.xml", "a-20251231_lab.xml", "R1.xml"]),
                         ("a-20251231_htm.xml", "a-20251231_lab.xml"))
        self.assertEqual(s.filing_files(["abc-20181231.xml", "abc-20181231_cal.xml"]), ("abc-20181231.xml", None))

    def test_b3_without_adr_and_fixtures(self):
        with mock.patch.object(config, "MODE", "live"):
            got = s.h_pgeo({}, "WEGE3")
        self.assertFalse(got["available"])
        with mock.patch.object(config, "MODE", "fixtures"):
            got = s.h_pgeo({}, "VALE3")
        self.assertTrue(got["available"] and got["fixture"])
        json.dumps(got)


if __name__ == "__main__":
    unittest.main()
