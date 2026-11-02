"""ACM term premia file (sources/nyfed.py): the minimal OLE2 + BIFF8 reader on a real Excel 97 workbook written by
xlwt (embedded below) and on a hand-built compound file whose small stream lives in the mini stream (RK, MULRK, FORMULA,
LABEL and a shared-string table split by CONTINUE with a width change), the .xlsx path, format changes refused, and
fixtures / live provenance — offline."""

import _isolation  # noqa: F401

import base64
import io
import math
import struct
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest import mock

from personalbb_worker import config
from personalbb_worker.net import SourceError
from personalbb_worker.sources import nyfed as N

# ACM-shaped workbook ("ACM Monthly", "ACM Daily": DATE + ACMY/ACMTP/ACMRNY 01–10, dates formatted DD-MMM-YYYY), written
# with xlwt 1.3.0 and checked cell by cell against xlrd 2.0.2. Daily rows k = 0, 1, 2 (28–30 Oct 2026):
# ACMYnn = 3.5 + 0.1 n + 0.01 k, ACMTPnn = 0.05 n − 0.2 + 0.01 k, ACMRNYnn = ACMYnn − ACMTPnn.
XLS = zlib.decompress(base64.b64decode(
    "eNrtmFtoFFcYx78ze5ndbLK3bBKT1U1QausNd7O5ImZNjc2DbIhWsLZCG2tQMWQl+pL2IbZpHgsFH4ptX6SWUgq2fekFFRUfWlBMSaCFlmLSQP"
    "vgg4gtFqrZfue/M9+saQoG0mBkzzL/+f/OmXObc5nZ+X48MnXmi7ppmhM6yEWzeT95i+IUH34bwsTp+by29tnHR74UllXw+3ggvR46X3Hd1GOo"
    "x3uaDPrcfYWV6Fc+9tMx6skN9jcsYXgWbehTug1blZvnnkEf8BGkWrQrCn0VWgn9DNdegG5DzNvQrXztlHqRxjM969usefyCsRppQVZFXyHPT4"
    "hJURV9p+fxyDuqcK2HOoeO9A0ss4SEu5zOEg9pd/9g/5DmMH1EAaKurk3ZbHbTPg5TFOPxPkt/5huI/rAX9uWGUvzSxivi+L8ejjf/I97Hozg3"
    "/pThJjpJ+VeUns1jvB46PTolQJ3bsw3Z3OCJwwPDYxShSuzefkR39R0ZGL5PW1QHR9XzwWV0de7ZwRsAJ+9LpmzTaJu0bZps02ybFtu02qbNNu"
    "2WSSVNmD29yZS4RnFpcU3imsW1iGsV1yau3XappA9udw+337GNjk07tsmxzY5tcWyrY9sc2y42lSzTdxMbaPihDbQC20o560EKwUewuYR5+O5/"
    "cmcie6A38zJiTuKhWXi0PqWHkfL0hs7BmYNIMaB6gNbDb4C+iVLj8HXQGK98Pq/trbLMc6O45i2kruV60giTmaeL/DPsx27t+joxNpNZx/5c9/"
    "RrsXM/Zs7Qap4nBzm//o3SRrVRvXdah28y9llZm/Av0Np/bcg+I2y1PW+9P4ToAZXBRqAF0ndHCRnWvSqQi8kl5GZyC3mYPEJeJq+QyWQK+Zh8"
    "Qn4mv1AZU5lQgCkgVM5ULlTBVCEUZAoKhZhCQmGmsFAEP5ui7KNClXpVCsWYYkJVTFVC1UzVQjVMNUIrmFYI1TLVCtUx1QnFmeJCK5lWCq1iWi"
    "WUYEpYo6jmjOJFuoy4KP02ocfrQ4/u5TXoXWjcS1Y/I3QU/hT0PHQGGjC1fssvIRH6GXobaiBXDXQDNAN9HnoI+jr0ZlGNptepd3NR7Xu9ThtG"
    "pCUJ6jCi9CUW17aiV9ylWNHu0oourejHdkXfmFyuK1r3y5inX4W/CxPo18coeRx6D1qPErqhOei70EvQ36Eh9Osa+nITehdqoj1x6Gbo9kILC3"
    "cJOrIo/XLN0y8X+vUD+vUpSp6E/g1dgxJ2Qo9D34dehd6CVqJf4+jLDPQeNID21EPT0G7oS9AcdHRxdmCabwcuhSULynrFdFkPJo/1wDOt7zoP"
    "+JgtfSZ5YsNuXs45OsH/KHfQIJ+HaHhB86eaPMouSz1iHvt7oQ57ufYh3ioPoB1HFzx/+YVFFffnkTOGF28JLbT+2YW083+u/x/yku9/"

))

HEADS = ["DATE"] + [f"{p}{n:02d}" for p in ("ACMY", "ACMTP", "ACMRNY") for n in range(1, 11)]


def rec(rtype: int, data: bytes) -> bytes:
    return struct.pack("<HH", rtype, len(data)) + data


def rk_int(v: int) -> int:
    return ((v << 2) | 2) & 0xFFFFFFFF


def biff(heads: list[str], split_at: int) -> bytes:
    """Workbook stream: globals (BOUNDSHEET, SST split into a CONTINUE that switches to 16-bit chars) + one sheet."""
    strings = b"".join(struct.pack("<HB", len(h), 0) + h.encode("latin-1") for h in heads[:-1])
    last = heads[-1]
    sst = struct.pack("<II", len(heads), len(heads)) + strings + struct.pack("<HB", len(last), 0) + last[:split_at].encode("latin-1")
    cont = b"\x01" + last[split_at:].encode("utf-16-le")
    sheet_name = b"ACM Daily"
    bound_len = 4 + 6 + 2 + len(sheet_name)
    globals_ = rec(0x0809, b"\0" * 16) + rec(0x0022, struct.pack("<H", 0))
    pos = len(globals_) + bound_len + 4 + len(sst) + 4 + len(cont) + 4
    globals_ += rec(0x0085, struct.pack("<IBB", pos, 0, 0) + struct.pack("<BB", len(sheet_name), 0) + sheet_name)
    globals_ += rec(0x00FC, sst) + rec(0x003C, cont) + rec(0x000A, b"")
    assert len(globals_) == pos
    cells = b"".join(rec(0x00FD, struct.pack("<HHHI", 0, c, 0, c)) for c in range(len(heads)))
    cells += rec(0x0203, struct.pack("<HHHd", 1, 0, 0, 46325.0))  # 2026-10-30
    vals = [struct.pack("<HI", 0, rk_int(4)) for _ in range(10)]  # ACMY01–10 = 4 (integer RK)
    cells += rec(0x00BD, struct.pack("<HH", 1, 1) + b"".join(vals) + struct.pack("<H", 10))
    for c in range(11, 21):  # ACMTP: 0.25 as an RK double ÷ 100 (25 / 100) except one FORMULA with a cached number
        if c == 20:
            cells += rec(0x0006, struct.pack("<HHHd", 1, c, 0, 0.75) + b"\0" * 6)
        else:
            cells += rec(0x027E, struct.pack("<HHHI", 1, c, 0, rk_int(25) | 1))
    for c in range(21, 31):
        cells += rec(0x0203, struct.pack("<HHHd", 1, c, 0, 3.25))
    cells += rec(0x0204, struct.pack("<HHH", 2, 0, 0) + struct.pack("<HB", 4, 0) + b"note")
    return globals_ + rec(0x0809, b"\0" * 16) + cells + rec(0x000A, b"")


def cfb(stream: bytes, name: str = "Workbook") -> bytes:
    """Version-3 compound file (512-byte sectors) holding `stream` (< 4096 bytes) in the mini stream."""
    ss, end, free = 512, 0xFFFFFFFE, 0xFFFFFFFF
    mini = stream + b"\0" * (-len(stream) % 64)
    n_mini_sectors = len(mini) // 64
    data_sectors = (len(mini) + ss - 1) // ss
    fat = [0xFFFFFFFD, end, end] + [3 + k + 1 for k in range(data_sectors - 1)] + [end]
    fat += [free] * (ss // 4 - len(fat))
    minifat = list(range(1, n_mini_sectors)) + [end]
    minifat += [free] * (ss // 4 - len(minifat))

    def entry(nm: str, kind: int, start: int, size: int, child: int = free) -> bytes:
        raw = nm.encode("utf-16-le") + b"\0\0"
        e = raw.ljust(64, b"\0") + struct.pack("<HBB", len(raw), kind, 1) + struct.pack("<III", free, free, child)
        return e.ljust(0x74, b"\0") + struct.pack("<II", start, size) + b"\0" * 4

    directory = entry("Root Entry", 5, 3, len(mini), 1) + entry(name, 2, 0, len(stream))
    directory = directory.ljust(ss, b"\0")
    header = N.CFB_MAGIC + b"\0" * 16 + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + b"\0" * 6
    header += struct.pack("<IIIIIIIII", 0, 1, 1, 0, 4096, 2, 1, end, 0)
    header += struct.pack("<109I", 0, *([free] * 108))
    body = struct.pack(f"<{ss // 4}I", *fat) + directory + struct.pack(f"<{ss // 4}I", *minifat) + mini.ljust(data_sectors * ss, b"\0")
    return header + body


def xlsx(rows: list[list]) -> bytes:
    shared = [h for h in rows[0]]
    sheet = []
    for r, row in enumerate(rows):
        cells = []
        for c, v in enumerate(row):
            ref = (chr(65 + c) if c < 26 else "A" + chr(65 + c - 26)) + str(r + 1)
            cells.append(f'<c r="{ref}" t="s"><v>{shared.index(v)}</v></c>' if isinstance(v, str) else f'<c r="{ref}"><v>{v}</v></c>')
        sheet.append(f'<row r="{r + 1}">{"".join(cells)}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rns = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns} {rns}><sheets><sheet name="ACM Daily" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", f'<sst {ns}>' + "".join(f"<si><t>{s}</t></si>" for s in shared) + "</sst>")
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {ns}><sheetData>{"".join(sheet)}</sheetData></worksheet>')
    return buf.getvalue()


class AcmFileTest(unittest.TestCase):
    def test_real_xls_written_by_xlwt(self):
        t = N.parse(XLS)
        self.assertEqual(t["dates"], ["2026-10-28", "2026-10-29", "2026-10-30"])  # the daily sheet, not the monthly one
        for k in range(3):
            for n in N.MATURITIES:
                self.assertAlmostEqual(t["Y"][n][k], 3.5 + 0.1 * n + 0.01 * k)
                self.assertAlmostEqual(t["TP"][n][k], 0.05 * n - 0.2 + 0.01 * k)
                self.assertAlmostEqual(t["RNY"][n][k], t["Y"][n][k] - t["TP"][n][k])

    def test_mini_stream_and_record_types(self):
        stream = biff(HEADS, split_at=4)  # "ACMRNY10" breaks after "ACMR"; the rest comes as 16-bit chars
        self.assertLess(len(stream), 4096)
        sheets, date1904 = N.biff_sheets(N.cfb_stream(cfb(stream), ("Workbook",)))
        self.assertFalse(date1904)
        cells = sheets["ACM Daily"]
        self.assertEqual([cells[(0, c)] for c in range(len(HEADS))], HEADS)
        self.assertEqual(cells[(2, 0)], "note")
        t = N.parse(cfb(stream))
        self.assertEqual(t["dates"], ["2026-10-30"])
        self.assertEqual(t["Y"][1], [4.0])
        self.assertAlmostEqual(t["TP"][9][0], 0.25)
        self.assertEqual(t["TP"][10], [0.75])
        self.assertEqual(t["RNY"][10], [3.25])

    def test_rk_decoding(self):
        self.assertEqual(N._rk(rk_int(-3)), -3.0)
        self.assertEqual(N._rk(rk_int(1234) | 1), 12.34)
        hi = struct.unpack("<Q", struct.pack("<d", 2.5))[0] >> 32
        self.assertEqual(N._rk(hi), 2.5)

    def test_xlsx(self):
        rows = [HEADS, [46325] + [1.5] * 30]
        t = N.parse(xlsx(rows))
        self.assertEqual(t["dates"], ["2026-10-30"])
        self.assertEqual(t["TP"][10], [1.5])

    def test_format_changes_are_refused(self):
        with self.assertRaises(SourceError):
            N.parse(b"DATE,ACMTP10\n2026-10-30,1\n")
        with self.assertRaises(SourceError):
            N.parse(cfb(biff([h for h in HEADS if h != "ACMRNY05"], split_at=2)))
        with self.assertRaises(SourceError):
            N.parse(cfb(biff(["DATE", "X", "Y"], split_at=1)))
        with self.assertRaises(SourceError):
            N.parse(N.CFB_MAGIC + b"\0" * 100)

    def test_provenance(self):
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(N, "cached_file") as cf:
            out = N.acm()
        cf.assert_not_called()
        self.assertTrue(out["fixture"])
        self.assertTrue(all(math.isfinite(x) for x in out["TP"][10]))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "ACMTermPremium.xls"
            p.write_bytes(XLS)
            meta = {"fetched_at": "2026-11-02T00:00:00+00:00", "stale": False}
            with mock.patch.object(config, "MODE", "live"), mock.patch.object(N, "cached_file", return_value=(p, meta)):
                out = N.acm()
        self.assertFalse(out["fixture"])
        self.assertEqual(out["meta"]["source"], N.SOURCE)
        self.assertEqual(len(out["dates"]), 3)


if __name__ == "__main__":
    unittest.main()
