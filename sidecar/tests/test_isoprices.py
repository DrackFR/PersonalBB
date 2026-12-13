"""Hourly day-ahead prices: each operator's file format (sources/isoprices.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import io
import socket
import unittest
import zipfile
from unittest import mock

from personalbb_worker import config, net
from personalbb_worker.sources import isoprices as I


def _zip(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("a.csv", text)
    return buf.getvalue()


class Parsers(unittest.TestCase):
    def test_caiso_keeps_the_lmp_of_the_hubs(self):
        got = I.parse_caiso(_zip("NODE,LMP_TYPE,OPR_HR,MW\nTH_NP15_GEN-APND,LMP,1,40\nTH_NP15_GEN-APND,MCC,1,9\nOTHER,LMP,1,1\n"))
        self.assertEqual(list(got), ["NP15"])
        self.assertEqual(got["NP15"][:2], [40.0, None])

    def test_caiso_refusal_is_an_error(self):
        with self.assertRaises(net.SourceError):
            I.parse_caiso(b"not a zip")

    def test_miso_reads_hour_columns(self):
        data = b"title\nNode,Type,Value,HE 1,HE 2\nILLINOIS.HUB,Hub,LMP,20.5,21\nILLINOIS.HUB,Hub,MLC,1,1\n"
        self.assertEqual(I.parse_miso(data)["ILLINOIS"][:3], [20.5, 21.0, None])

    def test_isone_folds_the_repeated_hour(self):
        data = b'"D","11/01/2026","02","4000",".H.INTERNAL_HUB","HUB","10"\n"D","11/01/2026","02X","4000",".H.INTERNAL_HUB","HUB","20"\n'
        self.assertEqual(I.parse_isone(data)["MASSHUB"][1], 15.0)

    def test_nyiso_stamp_is_the_hour_beginning(self):
        data = b'"Time Stamp","Name","PTID","LBMP ($/MWHr)"\n"12/10/2026 00:00","N.Y.C.","1","55"\n'
        self.assertEqual(I.parse_nyiso(data)["NYC"][0], 55.0)

    def test_pjm_hubs(self):
        got = I.parse_pjm({"items": [{"pnode_name": "WESTERN HUB", "total_lmp_da": 31.0, "datetime_beginning_ept": "2026-12-10T13:00:00"}]})
        self.assertEqual(got["WESTERN"][13], 31.0)

    def test_europe_averages_quarter_hours_in_cet(self):
        start = 1796770800  # 2026-12-09 00:00 CET
        got = I.parse_europe({"unix_seconds": [start, start + 900, start + 3600], "price": [10, 30, 50]}, "2026-12-09")
        self.assertEqual(got[:2], [20.0, 50.0])


class Days(unittest.TestCase):
    def test_pjm_without_a_key_says_so_and_fetches_nothing(self):
        with mock.patch.object(I.secrets, "get", return_value=None), \
                mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used")):
            with self.assertRaises(I.NoKey):
                I.fetch_day("PJM", "2026-12-10")

    def test_fixtures_day_is_deterministic(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            a, b = I.day("MISO", "2026-12-10"), I.day("MISO", "2026-12-10")
        self.assertEqual(a[0], b[0])
        self.assertTrue(all(len(v) == 24 for v in a[0].values()))


if __name__ == "__main__":
    unittest.main()
