"""Carbon: ICAP prices, the voluntary-registry workbook and tokens (sources/carbonfeeds.py) and the CARX routes."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import io
import socket
import unittest
import zipfile
from unittest import mock

from personalbb_worker import carbonmarket as M
from personalbb_worker import config, net
from personalbb_worker.sources import carbonfeeds as C

NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'


def _cell(ref, value):
    if isinstance(value, str):
        return f'<c r="{ref}" t="str"><v>{value}</v></c>'
    return f'<c r="{ref}"><v>{value}</v></c>'


def _book(rows) -> bytes:
    xml = "".join(f'<row r="{i}">' + "".join(_cell(f"{chr(65 + j)}{i}", v) for j, v in enumerate(r) if v is not None) + "</row>"
                  for i, r in enumerate(rows, 1))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {NS} xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                                      '<sheets><sheet name="PROJECTS" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                                 '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", f"<sst {NS}/>")
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {NS}><sheetData>{xml}</sheetData></worksheet>")
    return buf.getvalue()


HEADER = ["Project ID", "Project Name", "Voluntary Registry", "Voluntary Status", "Scope", "Type", "Country",
          "Total Credits Issued", "Total Credits Retired", "Total Credits Remaining", "2024", "2025"]


class Vrod(unittest.TestCase):
    def test_aggregates_by_registry_country_and_year(self):
        rows = [[None] * 10 + ["Credits issued by issuance year", None], [None] * 12, HEADER,
                ["VCS1", "Forest A", "VCS", "Registered", "Forestry", "REDD+", "Brazil", 100, 40, 60, 70, 30],
                ["GS2", "Stoves", "GOLD", "Registered", "Household", "Cookstoves", "Kenya", 50, 10, 40, None, 50]]
        got = C.parse_vrod(_book(rows))
        self.assertEqual((got["projects"], got["brazil_total"]), (2, 1))
        self.assertEqual([(r["name"], r["issued"]) for r in got["registry"]], [("VCS", 100.0), ("GOLD", 50.0)])
        self.assertEqual(got["issued_by_year"], {"2024": 70, "2025": 80})

    def test_sheet_without_header_is_an_error(self):
        with self.assertRaises(net.SourceError):
            C.parse_vrod(_book([["nothing"]]))

    def test_newest_link_of_the_page(self):
        page = ('<a href="/sites/Voluntary-Registry-Offsets-Database--v2025-12.xlsx">old</a>'
                '<a href="/sites/Voluntary-Registry-Offsets-Database--v2026-10.xlsx">new</a>')
        self.assertIn("v2026-10", C.latest_link(page))
        with self.assertRaises(net.SourceError):
            C.latest_link("<html/>")


class Icap(unittest.TestCase):
    def test_newest_market_wins_and_downloads_are_dropped(self):
        got = C.parse_icap([
            {"id": 1, "name": "EU ETS", "currency": ["EUR"], "values": {"primary": {"2026-01-01": [70, 65, 65]},
                                                                        "secondary": {"2026-02-01": [80, 75, 75]}}},
            {"id": 2, "name": "EU ETS (download)", "values": {"primary": {"2026-02-01": [1, 1, 1]}}},
            {"id": 3, "name": "No price", "values": {}}])
        self.assertEqual([(r["name"], r["market"], r["points"][-1]) for r in got], [("EU ETS", "secondary", ["2026-02-01", 75, 80, 75])])
        with self.assertRaises(net.SourceError):
            C.parse_icap([])

    def test_change_over_a_year(self):
        row = M.market_row({"id": 1, "name": "x", "currency": "EUR", "market": "secondary",
                            "points": [["2025-01-01", 50, None, 50], ["2026-01-02", 60, None, 60]]})
        self.assertAlmostEqual(row["y_pct"], 20.0)


class Routes(unittest.TestCase):
    def test_markets_and_voluntary_offline(self):
        with mock.patch.object(config, "MODE", "fixtures"), \
                mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used")):
            markets, voluntary = M.h_markets({}), M.h_voluntary({})
        self.assertTrue(markets["rows"] and markets["fixture"])
        self.assertTrue(voluntary["registry"] and voluntary["tokens"])


if __name__ == "__main__":
    unittest.main()
