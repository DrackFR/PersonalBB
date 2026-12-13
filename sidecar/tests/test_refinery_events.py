"""REFO incidents (sources/refinery_events.py): reading the NRC and EIA workbooks, matching reports to refineries and
the /api/doe/outages route in fixtures mode."""

import _isolation  # noqa: F401  (must come first)

import io
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path
from unittest import mock
from xml.sax.saxutils import escape

from personalbb_worker import config, energystats
from personalbb_worker.sources import refinery_events as R


def workbook(sheets: dict[str, list[list]]) -> bytes:
    """A minimal xlsx with inline strings."""
    buf = io.BytesIO()
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook xmlns="{main}" xmlns:r="{rel}"><sheets>' + "".join(
            f'<sheet name="{n}" sheetId="{i}" r:id="rId{i}"/>' for i, n in enumerate(sheets, 1)) + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(sheets) + 1))
                   + "</Relationships>")
        for i, rows in enumerate(sheets.values(), 1):
            body = "".join(f'<row r="{r}">' + "".join(
                f'<c r="{chr(65 + c)}{r}" t="inlineStr"><is><t>{escape(str(v))}</t></is></c>'
                for c, v in enumerate(row) if v is not None) + "</row>" for r, row in enumerate(rows, 1))
            z.writestr(f"xl/worksheets/sheet{i}.xml", f'<worksheet xmlns="{main}"><sheetData>{body}</sheetData></worksheet>')
    return buf.getvalue()


NRC = {
    "CALLS": [["SEQNOS", "RESPONSIBLE_COMPANY"], ["100001", "SAMPLE REFINING CO"], ["100002", "CARGILL"], ["100003", "ACME BARGES"],
              ["100004", "SAMPLE REFINING CO"]],
    "INCIDENT_COMMONS": [["SEQNOS", "DESCRIPTION_OF_INCIDENT", "TYPE_OF_INCIDENT", "INCIDENT_CAUSE", "INCIDENT_DATE_TIME",
                          "LOCATION_ADDRESS", "LOCATION_NEAREST_CITY", "LOCATION_STATE"],
                         ["100001", "FIRE AT THE REFINERY FCCU", "FIXED", "EQUIPMENT FAILURE", "11/02/2026 15:26", None, "PORT TOWN", "TX"],
                         ["100002", "AMMONIA AT THE REFINERY", "FIXED", "UNKNOWN", "11/03/2026 10:00", None, "DECATUR", "IL"],
                         ["100003", "SHEEN ON THE RIVER", "VESSEL", "UNKNOWN", "11/04/2026 10:00", None, "PORT TOWN", "TX"],
                         ["100004", "THIS IS AN UPDATE TO NRC REPORT 100001 - REFINERY COKER UPSET", "FIXED", "UNKNOWN",
                          "11/05/2026 10:00", None, "PORT TOWN", "TX"]],
    "INCIDENT_DETAILS": [["SEQNOS", "FIRE_INVOLVED"], ["100001", "Y"]],
    "INCIDENTS": [["SEQNOS", "TYPE_OF_FIXED_OBJECT"], ["100001", "REFINERY"]],
}
CAP_HEADER = ["CORPORATION", "COMPANY_NAME", "STATE_NAME", "SITE", "PADD", "PRODUCT", "SUPPLY", "QUANTITY"]
ATM = "Atmospheric Crude Distillation Capacity (barrels per calendar day)"
STREAM = "Downstream Charge Capacity, Current Year (barrels per stream day)"
CAP = {"data": [CAP_HEADER,
                ["SAMPLE", "SAMPLE REFINING CO", "Texas", "PORT TOWN EAST", "3", "OPERATING CAPACITY", ATM, "100000"],
                ["SAMPLE", "SAMPLE REFINING CO", "Texas", "PORT TOWN WEST", "3", "OPERATING CAPACITY", ATM, "50000"],
                ["SAMPLE", "SAMPLE REFINING CO", "Texas", "PORT TOWN EAST", "3", "CAT CRACKING: FRESH FEED", STREAM, "40000"],
                ["OTHER", "OTHER OIL CO", "Texas", "BAYSIDE", "3", "OPERATING CAPACITY", ATM, "9000"]]}


class Reading(unittest.TestCase):
    def test_dates_units_and_kinds(self):
        self.assertEqual(R.when("11/02/2026 15:26"), ("2026-11-02", "15:26"))
        self.assertEqual(R.when("46000.5")[1], "12:00")
        self.assertEqual(R.when("?"), (None, None))
        self.assertEqual(R.unit_of("Leak on the FCCU, gas to the flare"), "fcc")
        self.assertEqual(R.unit_of("released to a flare"), "flare")
        self.assertIsNone(R.unit_of("sheen on the river"))
        self.assertEqual(R.kind_of("fire on the unit", False), "fire")
        self.assertEqual(R.kind_of("there was no fire, the unit shut down", False), "shutdown")
        self.assertEqual(R.kind_of("compressor tripped", False), "upset")
        self.assertEqual(R.kind_of("during start-up", False), "maintenance")
        self.assertFalse(R.is_refinery("CARGILL", "at the refinery", "REFINERY"))
        self.assertFalse(R.is_refinery("ACME", "hydrogen cyanide refining column", ""))

    def test_workbooks_match_reports_to_refineries(self):
        with tempfile.TemporaryDirectory() as d:
            nrc, cap = Path(d) / "nrc.xlsx", Path(d) / "cap.xlsx"
            nrc.write_bytes(workbook(NRC))
            cap.write_bytes(workbook(CAP))
            reports, refineries = R.parse_nrc(nrc), R.parse_refcap(cap)
        self.assertEqual([r["id"] for r in reports], ["100004"])  # 1 replaced by 4; 2 is a food plant; 3 names no refinery
        sample = next(r for r in refineries if r["site"] == "PORT TOWN")
        self.assertEqual(sample["units"]["OPERATING CAPACITY"], 150000.0)
        got = R.enrich(reports, refineries)[0]
        self.assertEqual(got["refinery"], "SAMPLE REFINING CO — PORT TOWN")
        self.assertEqual((got["unit"], got["unit_cap"], got["crude_bpd"]), ("coker", None, 150000.0))
        self.assertEqual(R.unit_capacity(sample, "fcc"), (40000.0, "b/d"))

    def test_a_company_word_does_not_beat_another_refinery_town(self):
        refineries = [{"company": "SAMPLE REFINING CO", "corp": "SAMPLE", "site": s, "state": "TX", "padd": "3", "units": {}}
                      for s in ("GALENA",)] + [{"company": "OTHER", "corp": "OTHER", "site": "PORT TOWN", "state": "TX",
                                                 "padd": "3", "units": {}}]
        row = {"company": "SAMPLE", "city": "PORT TOWN", "state": "TX", "address": None, "description": ""}
        self.assertEqual(R.match_refinery(row, refineries)["company"], "OTHER")


class Offline(unittest.TestCase):
    def row(self, day, kind="fire", unit="coker", text="FIRE ON THE COKER", rid="1"):
        return {"id": rid, "date": day, "time": "10:00", "state": "TX", "padd": "3", "refinery": "SAMPLE CO \u2014 PORT TOWN",
                "unit": unit, "kind": kind, "description": text, "unit_cap": 40000.0, "unit_measure": "b/d", "crude_bpd": 100000.0}

    def test_reports_of_one_event_are_one_incident_counted_while_open(self):
        rows = [self.row("2026-12-01"), self.row("2026-12-03", "upset", text="SMOKE", rid="2")]
        got = R.incidents(rows, [], date(2026, 12, 10))
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]["reports"], got[0]["status"], got[0]["offline_bpd"]), (2, "open", 40000.0))
        old = R.incidents(rows, [], date(2027, 2, 1))[0]
        self.assertEqual((old["status"], old["offline_bpd"]), ("unknown", None))
        summary = R.offline_summary(got)
        self.assertEqual((summary["secondary_bpd"], summary["crude_bpd"], summary["by_padd"]), (40000.0, 0.0, {"3": 40000.0}))

    def test_a_fire_without_a_unit_is_listed_with_no_volume(self):
        got = R.incidents([self.row("2026-12-01", unit="flare"), self.row("2026-12-01", "upset", "flare", rid="2")], [], date(2026, 12, 5))
        self.assertEqual([(i["unit"], i["kind"], i["offline_bpd"], i["status"]) for i in got], [(None, "fire", None, "open")])

    def test_a_later_start_up_report_ends_the_incident(self):
        rows = [self.row("2026-11-01"), self.row("2026-11-21", "maintenance", text="FLARING DURING START-UP OF THE COKER", rid="9")]
        got = R.incidents(rows, [], date(2026, 12, 10))[0]
        self.assertEqual((got["status"], got["return_date"], got["days_out"]), ("back", "2026-11-21", 20))
        self.assertEqual(got["lost_barrels"], 800000.0)
        self.assertIsNone(got["offline_bpd"])

    def test_headlines_give_the_return_or_the_expected_one(self):
        self.assertEqual(R.headline_timing("Coker expected to restart in two weeks at Port Town refinery")["days"], 14)
        self.assertFalse(R.headline_timing("Refinery expected to restart unit in January")["restarted"])
        self.assertTrue(R.headline_timing("Port Town refinery restarts coker")["restarted"])
        heads = [{"date": "2026-11-05", "title": "Port Town refinery coker restart expected in December", "domain": "x.com", "url": "u"},
                 {"date": "2026-11-05", "title": "Port Town football team restarts season", "domain": "y.com"}]
        got = R.incidents([self.row("2026-11-01")], heads, date(2026, 12, 10))[0]
        self.assertEqual((got["status"], got["offline_bpd"], got["url"]), ("expected", 40000.0, "u"))
        heads.append({"date": "2026-11-20", "title": "Port Town refinery restarts coker after fire", "domain": "x.com"})
        got = R.incidents([self.row("2026-11-01")], heads, date(2026, 12, 10))[0]
        self.assertEqual((got["status"], got["days_out"]), ("back", 19))


class Turnarounds(unittest.TestCase):
    MINE = [{"company": "SAMPLE REFINING CO", "corp": "SAMPLE HOLDINGS", "site": site, "state": state, "padd": "3",
             "units": {"OPERATING CAPACITY": 150000.0, "CAT HYDROCRACKING, GAS OIL": 30000.0}}
            for site, state in (("MARTINEZ", "CA"), ("TOLEDO", "OH"))]

    def test_timing_units_and_status(self):
        said = ["We completed the Martinez turnaround in the first quarter.",
                "We elected to move the scheduled Martinez second quarter hydrocracker turnaround to the end of the third quarter.",
                "We plan to push the planned Toledo turnaround into 2027 and expect it to take 40 days.",
                "Turnaround costs are expensed as incurred.",
                "The weather was bad in the first quarter."]
        got = R.turnaround_rows(said, self.MINE, "Sample Holdings Inc. (SMPL)", "2026-08-01")
        self.assertEqual([(r["refinery"].split(" \u2014 ")[1], r["status"], r["window"]) for r in got],
                         [("MARTINEZ", "completed", "2026-Q1"), ("MARTINEZ", "moved", "2026-Q3"), ("TOLEDO", "moved", "2027")])
        self.assertEqual((got[1]["capacity_bpd"], got[1]["start"], got[1]["end"]), (30000.0, "2026-07-01", "2026-09-30"))
        self.assertEqual(got[2]["days"], 40)

    def test_another_company_refinery_is_not_matched(self):
        got = R.turnaround_rows(["A turnaround of the Toledo hydrocracker is planned for Q2 2027."], self.MINE, "Other Corp", "2026-08-01")
        self.assertEqual((got[0]["refinery"], got[0]["capacity_bpd"], got[0]["window"]), (None, None, "2027-Q2"))


class Route(unittest.TestCase):
    def test_fixture_route(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            got = energystats.h_outages({"days": "90"})
        self.assertTrue(got["fixture"])
        self.assertEqual(len(got["rows"]), 2)
        self.assertEqual(got["rows"][0]["unit"], "fcc")
        self.assertEqual(got["rows"][0]["unit_cap"], 80000.0)
        self.assertEqual(got["refineries"][0]["fires"], 1)
        self.assertEqual(got["capacity_year"], date.today().year)
        self.assertTrue(got["incidents"])
        self.assertEqual(got["turnarounds"][0]["ticker"], "SMPL")
        self.assertTrue(got["turnarounds"][0]["refinery"].endswith("PORT ARTHUR"))
        self.assertGreaterEqual(got["offline"]["units"], 0)
        with mock.patch.object(config, "MODE", "fixtures"), self.assertRaises(ValueError):
            energystats.h_outages({"days": "x"})


if __name__ == "__main__":
    unittest.main()
