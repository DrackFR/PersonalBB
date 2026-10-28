"""SWAP: B3 TaxaSwap fixed-width parsing, nested ZIP, tenor interpolation, session lookup, DI1 fallback (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import io
import math
import unittest
import zipfile
from datetime import date
from unittest import mock

from personalbb_worker import config, store, swaps
from personalbb_worker.net import SourceError


def _line(seq: int, day: str, code: str, desc: str, dc: int, du: int, rate: float, kind: str = "M") -> str:
    """One TaxaSwap.txt record in B3's layout (72 columns)."""
    sign = "-" if rate < 0 else "+"
    return (f"{seq:06d}00101{day}T1{code:<5}{desc:<15}{dc:05d}{du:05d}{sign}{round(abs(rate) * 1e7):014d}{kind}{dc:05d}")


def _file(day: str, pre: list[tuple[int, int, float]], dic: list[tuple[int, int, float]] = ()) -> str:
    lines = [_line(1, day, "010", "LTN", 69, 45, 13.5591)]
    lines += [_line(i + 2, day, "PRE", "DIxPRE", dc, du, r, "F" if i == 0 else "M") for i, (dc, du, r) in enumerate(pre)]
    lines += [_line(i + 100, day, "DIC", "DI X IPCA", dc, du, r) for i, (dc, du, r) in enumerate(dic)]
    return "\r\n".join(lines) + "\r\n"


def _zip(text: str | None) -> bytes:
    """Outer ZIP holding TSaammdd.ex_: a self-extracting archive (here: a fake exe stub + a ZIP)."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        if text is not None:
            inner = io.BytesIO()
            with zipfile.ZipFile(inner, "w", zipfile.ZIP_DEFLATED) as zi:
                zi.writestr("TaxaSwap.txt", text.encode("latin-1"))
            z.writestr("TS261027.ex_", b"MZ" + b"\0" * 64 + inner.getvalue())
    return out.getvalue()


PRE = [(1, 1, 13.65), (30, 20, 13.604), (90, 60, 13.698), (360, 247, 14.282), (720, 493, 14.709)]
DIC = [(30, 20, 9.39), (360, 247, 9.0), (720, 493, 7.76)]


class ParseTest(unittest.TestCase):
    def test_fixed_width(self):
        p = swaps.parse_taxaswap(_file("20261027", PRE, DIC))
        self.assertEqual(p["date"], "2026-10-27")
        self.assertEqual(p["curves"]["PRE"][1], [30, 20, 13.604])
        self.assertEqual(len(p["curves"]["DIC"]), 3)
        neg = swaps.parse_taxaswap(_line(1, "20261027", "PRE", "DIxPRE", 30, 20, -0.5))
        self.assertAlmostEqual(neg["curves"]["PRE"][0][2], -0.5)

    def test_nested_zip_and_empty(self):
        self.assertIn("DIxPRE", swaps.unzip_taxaswap(_zip(_file("20261027", PRE))))
        self.assertIsNone(swaps.unzip_taxaswap(_zip(None)))  # B3's 22-byte empty ZIP

    def test_rate_at(self):
        pts = [list(p) for p in PRE]
        self.assertEqual(swaps.rate_at(pts, 90), (13.698, 60, False))
        r, du, interp = swaps.rate_at(pts, 180)
        self.assertTrue(interp)
        self.assertAlmostEqual(du, 60 + (247 - 60) * 90 / 270)
        l1, l2 = math.log1p(0.13698) * 60 / 252, math.log1p(0.14282) * 247 / 252
        want = math.expm1((l1 + (l2 - l1) * (du - 60) / 187) * 252 / du) * 100
        self.assertAlmostEqual(r, want)
        self.assertTrue(13.698 < r < 14.282)
        self.assertEqual(swaps.rate_at(pts, 5000)[0], None)

    def test_table_changes_and_breakeven(self):
        now = swaps.parse_taxaswap(_file("20261027", PRE, DIC))
        old = swaps.parse_taxaswap(_file("20261026", [(dc, du, r - 0.40) for dc, du, r in PRE]))
        rows = {r["tenor"]: r for r in swaps.table(now, {"1D": old, "1W": None})}
        self.assertAlmostEqual(rows["1A"]["d1D"], 40)
        self.assertIsNone(rows["1A"]["d1W"])
        self.assertAlmostEqual(rows["1A"]["bei"], (1.14282 / 1.09 - 1) * 100)
        self.assertNotIn("10A", rows)  # beyond the last vertex: no extrapolation


class SessionTest(unittest.TestCase):
    def setUp(self):
        conn = store.db()
        conn.execute("DELETE FROM kv WHERE k LIKE 'swap:%'")
        conn.commit()

    def test_latest_skips_unpublished_and_caches(self):
        blobs = {"261028": _zip(None), "261027": _zip(_file("20261027", PRE))}
        get = mock.Mock(side_effect=lambda url, *a, **k: blobs[url.split("TS")[1][:6]])
        with mock.patch.object(swaps, "get_bytes", get):
            f = swaps.latest(date(2026, 10, 28))
            self.assertEqual(f["date"], "2026-10-27")
            swaps.latest(date(2026, 10, 28))  # 28/10 remembered as missing, 27/10 from kv
        self.assertEqual(get.call_count, 2)

    def test_strict_comparison_does_not_skip_failures(self):
        def get(url, *a, **k):
            if "261026" in url:
                raise SourceError("B3", "network error")
            return _zip(_file("20" + url.split("TS")[1][:6], PRE))
        with mock.patch.object(swaps, "get_bytes", side_effect=get):
            out = swaps.br_b3(date(2026, 10, 27))
        self.assertEqual(out["date"], "2026-10-27")
        self.assertIsNone(out["compare"]["1D"])          # not silently replaced by 23/10
        self.assertIn("1D", out["compare_errors"])
        self.assertEqual(out["compare"]["1W"], "2026-10-20")


class FallbackTest(unittest.TestCase):
    def test_fixtures_mode_falls_back_to_di1(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            out = swaps.h_swap({})
        self.assertIn("B3", out["errors"])
        self.assertEqual(out["br"]["method"], "di1")
        self.assertTrue(out["br"]["tenors"])
        self.assertTrue(out["us"]["fixture"])
        self.assertIsNone(out["us"]["sofr"])


if __name__ == "__main__":
    unittest.main()
