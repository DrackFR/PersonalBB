"""techind: the worker's indicator port against the TypeScript golden vectors (decision D3 parity contract) and a few
hand-computed values."""

from _isolation import TMP as _TMP  # noqa: F401

import hashlib
import json
import math
import unittest
from pathlib import Path

from personalbb_worker import techind as T

DESKTOP = Path(__file__).resolve().parents[2] / "apps" / "desktop"
GOLDEN = DESKTOP / "tests" / "fixtures" / "indicator-golden.json"
INDICATORS = DESKTOP / "src" / "functions" / "indicators.ts"


def _run(fn: str, args: dict, b: dict) -> dict:
    c, h, lo, v = b["close"], b["high"], b["low"], b["volume"]
    if fn in ("sma", "ema", "rsi", "stdev"):
        return {"v": getattr(T, fn)(c, args["n"])}
    if fn == "bollinger":
        return T.bollinger(c, args["n"], args["k"])
    if fn == "macd":
        return T.macd(c, args["fast"], args["slow"], args["sig"])
    if fn == "true_range":
        return {"v": T.true_range(h, lo, c)}
    if fn == "atr":
        return {"v": T.atr(h, lo, c, args["n"])}
    if fn == "rolling_max":
        return {"close": T.rolling_max(c, args["n"]), "high": T.rolling_max(h, args["n"])}
    if fn == "rolling_min":
        return {"close": T.rolling_min(c, args["n"]), "low": T.rolling_min(lo, args["n"])}
    if fn in ("vol_avg_prev", "vol_ratio", "vol_zscore"):
        return {"v": getattr(T, fn)(v, args["n"])}
    raise AssertionError(f"golden case {fn} has no Python counterpart")


class GoldenParityTest(unittest.TestCase):
    """Every case of the fixture, every output, to 1e-9 (relative above 1), None for None."""

    @classmethod
    def setUpClass(cls):
        cls.golden = json.loads(GOLDEN.read_text(encoding="utf-8"))

    def test_fixture_is_from_the_current_indicators_ts(self):
        """The fixture records the SHA-256 of indicators.ts (LF line ends) it was generated from: a change to the
        TypeScript without regenerating it fails here, so the parity contract cannot drift silently."""
        src = INDICATORS.read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(self.golden["source"]["file"], "apps/desktop/src/functions/indicators.ts")
        self.assertEqual(hashlib.sha256(src).hexdigest(), self.golden["source"]["sha256"],
                         "indicators.ts changed since the golden fixture was generated: in apps/desktop run "
                         "'node --experimental-strip-types --no-warnings tests/indicator-golden.test.ts --write', "
                         "port the change to techind.py and re-run this test")

    def test_fixture_covers_both_series(self):
        self.assertEqual(set(self.golden["series"]), {"walk", "holed"})
        self.assertGreaterEqual(sum(len(s["cases"]) for s in self.golden["series"].values()), 40)

    def test_parity(self):
        tol = self.golden["tolerance"]
        checked = 0
        for name, s in self.golden["series"].items():
            for case in s["cases"]:
                got = _run(case["fn"], case["args"], s["inputs"])
                for key, want in case["out"].items():
                    out = got[key]
                    self.assertEqual(len(out), len(want), f"{name} {case['fn']}.{key}: length")
                    for i, (g, w) in enumerate(zip(out, want)):
                        where = f"{name} {case['fn']}{case['args']}.{key}[{i}]"
                        if w is None:
                            self.assertIsNone(g, f"{where}: expected None, got {g}")
                        else:
                            self.assertIsNotNone(g, f"{where}: expected {w}, got None")
                            self.assertLessEqual(abs(g - w), tol * max(1.0, abs(w)), f"{where}: {g} != {w}")
                        checked += 1
        self.assertGreater(checked, 10_000)


class HandValuesTest(unittest.TestCase):
    """The hand-computed cases of apps/desktop/tests/indicators.test.ts, in Python."""

    def test_sma_and_gaps(self):
        self.assertEqual(T.sma([1, 2, 3, 4, 5], 3), [None, None, 2, 3, 4])
        self.assertEqual(T.sma([1, None, 3, 4, 5], 2), [None, None, None, 3.5, 4.5])

    def test_ema_seed_and_leading_nulls(self):
        self.assertEqual(T.ema([2, 4, 6, 8, 12], 3), [None, None, 4, 6, 9])
        self.assertEqual(T.ema([None, None, 2, 4, 6, 8, 12], 3), [None, None, None, None, 4, 6, 9])

    def test_population_stdev_and_bollinger(self):
        self.assertEqual(T.stdev([2, 4, 4, 4, 5, 5, 7, 9], 8)[7], 2)
        b = T.bollinger([2, 4, 4, 4, 5, 5, 7, 9], 8, 2)
        self.assertEqual((b["mid"][7], b["upper"][7], b["lower"][7]), (5, 9, 1))
        self.assertIsNone(b["upper"][6])

    def test_rsi_extremes(self):
        self.assertEqual(T.rsi([1, 2, 3, 4, 5, 6], 3)[3:], [100, 100, 100])
        self.assertEqual(T.rsi([5, 5, 5, 5, 5], 3)[3:], [50, 50])
        self.assertEqual(T.rsi([1, 2, 3], 3), [None, None, None])

    def test_true_range_first_bar(self):
        self.assertEqual(T.true_range([10, 12], [8, 11], [9, 11.5]), [2, 3])

    def test_rolling_extremes_include_the_bar(self):
        self.assertEqual(T.rolling_max([1, 3, 2, 5], 2), [None, 3, 3, 5])
        self.assertEqual(T.rolling_min([1, 3, None, 5], 2), [None, 1, None, None])

    def test_volume_average_excludes_the_current_bar(self):
        v = [10, 10, 10, 40]
        self.assertEqual(T.vol_avg_prev(v, 3), [None, None, None, 10])
        self.assertEqual(T.vol_ratio(v, 3)[3], 4)
        self.assertIsNone(T.vol_zscore(v, 3)[3])  # the 3 previous bars do not vary: no sigma
        z = T.vol_zscore([10, 20, 30, 40], 3)[3]
        self.assertAlmostEqual(z, (40 - 20) / math.sqrt(200 / 3), places=12)

    def test_is_num(self):
        self.assertTrue(T.is_num(0))
        self.assertFalse(T.is_num(float("nan")))
        self.assertFalse(T.is_num(None))
        self.assertFalse(T.is_num(True))


if __name__ == "__main__":
    unittest.main()
