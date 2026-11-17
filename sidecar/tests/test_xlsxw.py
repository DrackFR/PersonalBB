import _isolation  # noqa: F401

# xlsxw: the stdlib XLSX writer — package members, well-formed XML, escaping, style dedup, A1 helpers, determinism and
# the checks that keep Excel from "repairing" a file (sheet names, control characters, NaN).

import io
import unittest
import zipfile
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone

from personalbb_worker import xlsxw
from personalbb_worker.xlsxw import Formula, Style, Workbook

NS = {"m": xlsxw.NS_MAIN}
WHEN = datetime(2026, 11, 17, 12, 0, 0, tzinfo=timezone.utc)


def sample(inline: bool = False) -> Workbook:
    wb = Workbook(title="Test <&> \"book\"", created=WHEN, inline_strings=inline)
    a = wb.add_sheet("Inputs", tab_color="FFC000")
    a.set(1, 1, "Rate", Style(bold=True))
    a.set(1, 2, 0.08, Style(num_fmt="0.00%", fill="FFFF99", color="0000FF"))
    a.set(2, 1, "a < b & c > d \"q\" 'x'\nsecond line")
    a.set(2, 2, True)
    a.set(3, 2, 1234567, Style(num_fmt="#,##0"))
    a.set(4, 2, date(2026, 1, 1), Style(num_fmt="yyyy-mm-dd"))
    a.width(1, 30)
    a.freeze(2, 2)
    a.merge(6, 1, 6, 3)
    b = wb.add_sheet("Free cash flow")
    b.set(1, 1, Formula("=Inputs!B1*2"))
    b.set(1, 2, Formula('IF(Inputs!B2,"yes","no")'))
    b.set(2, 1, " padded ")
    wb.define_name("Rate", "Inputs!$B$1")
    wb.define_name("Local", "'Free cash flow'!$A$1", sheet="Free cash flow")
    return wb


def members(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {i.filename: z.read(i) for i in z.infolist()}


class A1Test(unittest.TestCase):
    def test_columns(self):
        for n, s in ((1, "A"), (26, "Z"), (27, "AA"), (52, "AZ"), (53, "BA"), (702, "ZZ"), (703, "AAA"), (16384, "XFD")):
            self.assertEqual(xlsxw.col_letter(n), s)
            self.assertEqual(xlsxw.col_index(s), n)
        for bad in (0, 16385, -1):
            with self.assertRaises(ValueError):
                xlsxw.col_letter(bad)
        with self.assertRaises(ValueError):
            xlsxw.col_index("XFE")

    def test_cells_and_ranges(self):
        self.assertEqual(xlsxw.cell(7, 3), "C7")
        self.assertEqual(xlsxw.cell(7, 3, True, True), "$C$7")
        self.assertEqual(xlsxw.cell(7, 3, abs_col=True), "$C7")
        self.assertEqual(xlsxw.parse_cell("$C$7"), (7, 3))
        self.assertEqual(xlsxw.parse_cell("aa10"), (10, 27))
        self.assertEqual(xlsxw.rng(1, 1, 3, 2), "A1:B3")
        self.assertEqual(xlsxw.rng(1, 1, 3, 2, absolute=True), "$A$1:$B$3")
        self.assertEqual(xlsxw.ref("Free cash flow", 7, 3), "'Free cash flow'!C7")
        self.assertEqual(xlsxw.ref("FCF", 7, 3, True, True), "FCF!$C$7")
        self.assertEqual(xlsxw.quote_sheet("AB12"), "'AB12'")  # looks like a cell: quoted
        self.assertEqual(xlsxw.quote_sheet("O'Brien"), "'O''Brien'")
        for bad in ("", "C", "7", "C0", "C1048577", "C7:D8"):
            with self.assertRaises(ValueError):
                xlsxw.parse_cell(bad)
        self.assertEqual(xlsxw.excel_date(date(1900, 3, 1)), 61)
        self.assertEqual(xlsxw.excel_date(date(2026, 1, 1)), 46023)


class PackageTest(unittest.TestCase):
    def test_members_and_wellformed(self):
        m = members(sample().save())
        self.assertEqual(list(m)[:7], ["[Content_Types].xml", "_rels/.rels", "docProps/app.xml", "docProps/core.xml",
                                       "xl/workbook.xml", "xl/_rels/workbook.xml.rels", "xl/styles.xml"])
        self.assertIn("xl/worksheets/sheet1.xml", m)
        self.assertIn("xl/worksheets/sheet2.xml", m)
        self.assertIn("xl/sharedStrings.xml", m)
        for name, body in m.items():
            ET.fromstring(body)  # raises on malformed XML
        ct = m["[Content_Types].xml"].decode()
        for part in ("/xl/workbook.xml", "/xl/worksheets/sheet1.xml", "/xl/worksheets/sheet2.xml", "/xl/styles.xml",
                     "/xl/sharedStrings.xml", "/docProps/core.xml", "/docProps/app.xml"):
            self.assertIn(f'PartName="{part}"', ct)
        rels = ET.fromstring(m["xl/_rels/workbook.xml.rels"])
        targets = {r.get("Target") for r in rels}
        self.assertTrue({"worksheets/sheet1.xml", "worksheets/sheet2.xml", "styles.xml", "sharedStrings.xml"} <= targets)

    def test_workbook_parts(self):
        m = members(sample().save())
        wbx = ET.fromstring(m["xl/workbook.xml"])
        self.assertEqual([s.get("name") for s in wbx.find("m:sheets", NS)], ["Inputs", "Free cash flow"])
        self.assertEqual(wbx.find("m:calcPr", NS).get("fullCalcOnLoad"), "1")
        names = {n.get("name"): (n.text, n.get("localSheetId")) for n in wbx.find("m:definedNames", NS)}
        self.assertEqual(names["Rate"], ("Inputs!$B$1", None))
        self.assertEqual(names["Local"], ("'Free cash flow'!$A$1", "1"))
        core = m["docProps/core.xml"].decode()
        self.assertIn("Test &lt;&amp;&gt; \"book\"", core)
        self.assertIn("2026-11-17T12:00:00Z", core)
        s1 = ET.fromstring(m["xl/worksheets/sheet1.xml"])
        self.assertEqual(s1.find("m:sheetPr/m:tabColor", NS).get("rgb"), "FFFFC000")
        pane = s1.find("m:sheetViews/m:sheetView/m:pane", NS)
        self.assertEqual((pane.get("xSplit"), pane.get("ySplit"), pane.get("state"), pane.get("topLeftCell")), ("1", "1", "frozen", "B2"))
        self.assertEqual(s1.find("m:mergeCells/m:mergeCell", NS).get("ref"), "A6:C6")
        self.assertEqual(s1.find("m:cols/m:col", NS).get("width"), "30.0")
        self.assertEqual(s1.find("m:dimension", NS).get("ref"), "A1:B4")

    def test_cells_and_escaping(self):
        m = members(sample().save())
        sst = [si.find("m:t", NS).text for si in ET.fromstring(m["xl/sharedStrings.xml"])]
        self.assertIn("a < b & c > d \"q\" 'x'\nsecond line", sst)
        self.assertIn(" padded ", sst)
        s1 = ET.fromstring(m["xl/worksheets/sheet1.xml"])
        c = {e.get("r"): e for e in s1.iter(f"{{{xlsxw.NS_MAIN}}}c")}
        self.assertEqual(c["B1"].find("m:v", NS).text, "0.08")
        self.assertEqual((c["B2"].get("t"), c["B2"].find("m:v", NS).text), ("b", "1"))
        self.assertEqual(c["B3"].find("m:v", NS).text, "1234567")
        self.assertEqual(c["B4"].find("m:v", NS).text, "46023")
        self.assertEqual(sst[int(c["A2"].find("m:v", NS).text)], "a < b & c > d \"q\" 'x'\nsecond line")
        s2 = ET.fromstring(m["xl/worksheets/sheet2.xml"])
        f = [e.find("m:f", NS) for e in s2.iter(f"{{{xlsxw.NS_MAIN}}}c")]
        self.assertEqual(f[0].text, "Inputs!B1*2")  # stored without "=" and without a cached value
        self.assertEqual(f[1].text, 'IF(Inputs!B2,"yes","no")')
        self.assertIsNone(next(s2.iter(f"{{{xlsxw.NS_MAIN}}}c")).find("m:v", NS))
        self.assertIn(b"&lt; b &amp; c &gt;", m["xl/sharedStrings.xml"])

    def test_inline_strings(self):
        m = members(sample(inline=True).save())
        self.assertNotIn("xl/sharedStrings.xml", m)
        self.assertNotIn("sharedStrings", m["[Content_Types].xml"].decode())
        s1 = ET.fromstring(m["xl/worksheets/sheet1.xml"])
        c = {e.get("r"): e for e in s1.iter(f"{{{xlsxw.NS_MAIN}}}c")}
        self.assertEqual(c["A1"].get("t"), "inlineStr")
        self.assertEqual(c["A1"].find("m:is/m:t", NS).text, "Rate")

    def test_styles(self):
        wb = Workbook(created=WHEN)
        s = wb.add_sheet("S")
        a = Style(num_fmt="0.00%", fill="FFFF99", color="0000FF")
        s.set(1, 1, 1.0, a)
        s.set(1, 2, 2.0, Style(num_fmt="0.00%", fill="FFFF99", color="#0000ff"))  # same style, other spelling of colour
        s.set(1, 3, 3.0, a.but(bold=True))
        s.set(1, 4, 4.0, Style(num_fmt='0.00"x"'))
        s.set(1, 5, 5.0)
        m = members(wb.save())
        sh = {e.get("r"): e.get("s") for e in ET.fromstring(m["xl/worksheets/sheet1.xml"]).iter(f"{{{xlsxw.NS_MAIN}}}c")}
        self.assertEqual(sh["A1"], sh["B1"])
        self.assertNotEqual(sh["A1"], sh["C1"])
        self.assertIsNone(sh["E1"])  # default style: no s attribute
        st = ET.fromstring(m["xl/styles.xml"])
        xfs = st.find("m:cellXfs", NS)
        self.assertEqual(int(xfs.get("count")), len(xfs))
        xa = xfs[int(sh["A1"])]
        self.assertEqual(xa.get("numFmtId"), "10")  # built-in 0.00%
        fill = st.find("m:fills", NS)[int(xa.get("fillId"))]
        self.assertEqual(fill.find("m:patternFill/m:fgColor", NS).get("rgb"), "FFFFFF99")
        font = st.find("m:fonts", NS)[int(xa.get("fontId"))]
        self.assertEqual(font.find("m:color", NS).get("rgb"), "FF0000FF")
        self.assertIsNotNone(st.find("m:fonts", NS)[int(xfs[int(sh["C1"])].get("fontId"))].find("m:b", NS))
        custom = {n.get("formatCode"): n.get("numFmtId") for n in st.find("m:numFmts", NS)}
        self.assertEqual(custom['0.00"x"'], xfs[int(sh["D1"])].get("numFmtId"))
        self.assertGreaterEqual(int(custom['0.00"x"']), 164)
        fills = st.find("m:fills", NS)
        self.assertEqual(fills[0].find("m:patternFill", NS).get("patternType"), "none")
        self.assertEqual(fills[1].find("m:patternFill", NS).get("patternType"), "gray125")
        for bad in (Style(fill="red"), Style(halign="middle"), Style(border="dotted")):
            with self.assertRaises(ValueError):
                s.set(2, 1, 1, bad)

    def test_deterministic(self):
        self.assertEqual(sample().save(), sample().save())
        with zipfile.ZipFile(io.BytesIO(sample().save())) as z:
            self.assertTrue(all(i.date_time == (1980, 1, 1, 0, 0, 0) for i in z.infolist()))


class ChecksTest(unittest.TestCase):
    def test_bad_sheet_names(self):
        wb = Workbook()
        for bad in ("", "x" * 32, "a/b", "a\\b", "a?", "a*", "a:b", "[a]", "'a", "a'", "History", "tab\x01"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                wb.add_sheet(bad)
        wb.add_sheet("Sheet")
        with self.assertRaises(ValueError):
            wb.add_sheet("SHEET")  # unique ignoring case
        wb.add_sheet("x" * 31)

    def test_bad_values(self):
        wb = Workbook()
        s = wb.add_sheet("S")
        for bad in ("nul\x00", "bell\x07", "esc\x1b", "￾", "x" * 32768):
            with self.assertRaises(ValueError):
                s.set(1, 1, bad)
        for bad in (float("nan"), float("inf"), -float("inf")):
            with self.assertRaises(ValueError):
                s.set(1, 1, bad)
        with self.assertRaises(TypeError):
            s.set(1, 1, [1, 2])
        with self.assertRaises(ValueError):
            Formula("=")
        with self.assertRaises(ValueError):
            s.set(0, 1, 1)
        s.set(1, 1, "tab\tand\r\nnewline ok")
        s.merge(1, 1, 2, 2)
        with self.assertRaises(ValueError):
            s.merge(2, 2, 3, 3)  # overlaps
        with self.assertRaises(ValueError):
            s.merge(1, 1, 1, 1)
        for bad in ("A1", "1abc", "has space", "TRUE", "R"):
            with self.assertRaises(ValueError):
                wb.define_name(bad, "S!$A$1")
        wb.define_name("ok_name", "S!$A$1")
        with self.assertRaises(ValueError):
            wb.define_name("OK_NAME", "S!$A$2")
        with self.assertRaises(ValueError):
            Workbook().save()  # no sheets


if __name__ == "__main__":
    unittest.main()
