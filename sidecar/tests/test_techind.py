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
    if fn in _STUDY_CASES:
        return _STUDY_CASES[fn](args, h, lo, c, v)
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
        # walk / holed: the original series; volgap: prices without volume and closes without high/low (review fix).
        self.assertEqual(set(self.golden["series"]), {"walk", "holed", "volgap"})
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


# ------------------------------------------------------------------ study library (OB-3.1) and registry (OB-3.2)

# PREV / pivot starts of the golden generator (first = 1: first period complete; 2: the previous period given).
_PREV = {"high": 31.5, "low": 28.25, "close": 30}


def _pivot_start(first):
    return {"prev": _PREV} if first == 2 else {"first_complete": True} if first == 1 else {}


def _pivots_case(a, h, lo, c, v):
    g = int(a["group"])
    keys = [i // g for i in range(len(c))] if g else None
    return T.pivots(h, lo, c, keys, bool(a["fib"]), **_pivot_start(a.get("first", 0)))


# golden fn -> (args, high, low, close, volume) -> {output: series}; TS argument names mapped to the Python ones.
_STUDY_CASES = {
    "typical_price": lambda a, h, lo, c, v: {"v": T.typical_price(h, lo, c)},
    "keltner": lambda a, h, lo, c, v: T.keltner(h, lo, c, a["n"], a["atrN"], a["k"]),
    "donchian": lambda a, h, lo, c, v: T.donchian(h, lo, a["n"]),
    "envelope": lambda a, h, lo, c, v: T.envelope(c, a["n"], a["pct"]),
    "supertrend": lambda a, h, lo, c, v: T.supertrend(h, lo, c, a["n"], a["mult"]),
    "psar": lambda a, h, lo, c, v: T.psar(h, lo, a["step"], a["max"]),
    "cci": lambda a, h, lo, c, v: {"v": T.cci(h, lo, c, a["n"], a["c"])},
    "williams_r": lambda a, h, lo, c, v: {"v": T.williams_r(h, lo, c, a["n"])},
    "mfi": lambda a, h, lo, c, v: {"v": T.mfi(h, lo, c, v, a["n"])},
    "cmf": lambda a, h, lo, c, v: {"v": T.cmf(h, lo, c, v, a["n"])},
    "acc_dist": lambda a, h, lo, c, v: {"v": T.acc_dist(h, lo, c, v)},
    "chaikin_osc": lambda a, h, lo, c, v: {"v": T.chaikin_osc(h, lo, c, v, a["fast"], a["slow"])},
    "aroon": lambda a, h, lo, c, v: T.aroon(h, lo, a["n"]),
    "vortex": lambda a, h, lo, c, v: T.vortex(h, lo, c, a["n"]),
    "roc": lambda a, h, lo, c, v: {"v": T.roc(c, a["n"])},
    "trix": lambda a, h, lo, c, v: T.trix(c, a["n"], a["sig"]),
    "kst": lambda a, h, lo, c, v: T.kst(c, a["r1"], a["r2"], a["r3"], a["r4"], a["s1"], a["s2"], a["s3"], a["s4"], a["sig"]),
    "stoch_rsi": lambda a, h, lo, c, v: T.stoch_rsi(c, a["rsiN"], a["n"], a["k"], a["d"]),
    "kama": lambda a, h, lo, c, v: {"v": T.kama(c, a["n"], a["fast"], a["slow"])},
    "ppo": lambda a, h, lo, c, v: T.ppo(c, a["fast"], a["slow"], a["sig"]),
    "pivots": _pivots_case,
}

REGISTRY = DESKTOP / "src" / "functions" / "studyregistry.ts"


class StudyLibraryGoldenTest(unittest.TestCase):
    """The study library's golden cases are present (the parity itself runs in GoldenParityTest.test_parity)."""

    @classmethod
    def setUpClass(cls):
        cls.golden = json.loads(GOLDEN.read_text(encoding="utf-8"))

    def test_every_study_function_has_golden_cases_on_both_series(self):
        for name, s in self.golden["series"].items():
            fns = {c["fn"] for c in s["cases"]}
            self.assertLessEqual(set(_STUDY_CASES), fns, f"{name}: study functions without golden cases")
            self.assertTrue(fns <= set(_STUDY_CASES) | {"sma", "ema", "rsi", "stdev", "bollinger", "macd", "true_range",
                                                         "atr", "rolling_max", "rolling_min", "vol_avg_prev",
                                                         "vol_ratio", "vol_zscore"}, f"{name}: unknown golden fn")


class StudyRegistryTest(unittest.TestCase):
    """techind.STUDIES (the worker's registry) = studyCatalogue() of studyregistry.ts, exported in the golden fixture."""

    @classmethod
    def setUpClass(cls):
        cls.golden = json.loads(GOLDEN.read_text(encoding="utf-8"))

    def test_fixture_is_from_the_current_registry(self):
        src = REGISTRY.read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(self.golden["studies_source"]["file"], "apps/desktop/src/functions/studyregistry.ts")
        self.assertEqual(hashlib.sha256(src).hexdigest(), self.golden["studies_source"]["sha256"],
                         "studyregistry.ts changed since the golden fixture was generated: in apps/desktop run "
                         "'node --experimental-strip-types --no-warnings tests/indicator-golden.test.ts --write', "
                         "mirror the change in techind.STUDIES and re-run this test")

    def test_same_studies_field_by_field(self):
        want = self.golden["studies"]
        self.assertEqual([s["id"] for s in T.STUDIES], [s["id"] for s in want])
        for py, ts in zip(T.STUDIES, want):
            sid = ts["id"]
            for key in ("label", "label_en", "group", "pane", "needs_volume", "builtin", "warmup", "py", "pt", "en", "ref",
                        "algo"):
                self.assertEqual(py[key], ts[key], f"{sid}.{key}")
            self.assertEqual(py["levels"], ts["levels"], f"{sid}.levels")
            self.assertEqual(py["outputs"], [o["key"] for o in ts["outputs"]], f"{sid}.outputs")
            self.assertEqual(py["output_info"], ts["outputs"], f"{sid}.output_info")
            self.assertEqual(py["params"], [{k: p[k] for k in ("key", "default", "min", "max", "int", "pt", "en")}
                                            for p in ts["params"]], f"{sid}.params")

    def test_run_study_matches_run_study_of_the_registry(self):
        """run_study() = runStudy() of studyregistry.ts for every study the worker computes, at the defaults and with
        other parameters / pivot starts, on all three golden series (outputs under the registry's keys)."""
        tol = self.golden["tolerance"]
        ran = set()
        for name, s in self.golden["series"].items():
            b = s["inputs"]
            keys = [i // 5 for i in range(len(b["close"]))]
            for r in s["runs"]:
                got = T.run_study(r["id"], b, r["params"], keys, **({"prev": _PREV} if r["first"] == 2 else
                                                                       {"first_complete": r["first"] == 1}))
                self.assertEqual(set(got), set(r["out"]), f"{name} {r['id']}: output keys")
                for key, want in r["out"].items():
                    for i, (g, w) in enumerate(zip(got[key], want)):
                        where = f"{name} run {r['id']}{r['params']}.{key}[{i}]"
                        if w is None:
                            self.assertIsNone(g, where)
                        else:
                            self.assertIsNotNone(g, where)
                            self.assertLessEqual(abs(g - w), tol * max(1.0, abs(w)), f"{where}: {g} != {w}")
                ran.add(r["id"])
        self.assertEqual(ran, {s["id"] for s in T.STUDIES if s["py"]})

    def test_run_study_edges(self):
        self.assertIsNone(T.run_study("ADX", {"high": [1], "low": [1], "close": [1]}))  # no worker twin (py None)
        with self.assertRaises(KeyError):
            T.run_study("NOPE", {"close": [1]})
        out = T.run_study("CMF", {"high": [12, 13], "low": [10, 11], "close": [11, 12]}, {"n": 1})
        self.assertEqual(out, {"cmf": [None, None]})  # no volume: None, never 0
        self.assertEqual(T.run_study("ROC", {"close": [100, 110]}, {"n": 1}), {"roc": [None, 10.0]})  # close-only

    def test_pivot_periods_match_the_typescript(self):
        for case in self.golden["pivot_periods"]:
            got = T.pivot_periods(case["times"], case["session"])
            self.assertEqual(got, {"unit": case["unit"], "keys": case["keys"]}, case["times"][:2])

    def test_registry_functions_exist(self):
        for s in T.STUDIES:
            if s["py"]:
                self.assertTrue(callable(getattr(T, s["py"], None)), f"{s['id']}: techind.{s['py']} missing")

    def test_study_params_clamps_like_the_typescript(self):
        self.assertEqual(T.study_params("CCI", {"n": 0, "c": 5, "x": 3}), {"n": 2, "c": 1})
        self.assertEqual(T.study_params("CCI", {"n": 20.6}), {"n": 21, "c": 0.015})
        self.assertEqual(T.study_params("CCI", {"n": float("nan")}), {"n": 20, "c": 0.015})
        with self.assertRaises(KeyError):
            T.study_params("NOPE")

    def test_route(self):
        d = T.h_studies({})
        self.assertIs(d["studies"], T.STUDIES)
        self.assertTrue(d["source"] and d["assumptions"])
        self.assertEqual([p for p, _ in T.ROUTES_GET], [r"^/api/studies$"])


def _near(test, got, want):
    test.assertEqual(len(got), len(want))
    for i, (g, w) in enumerate(zip(got, want)):
        if w is None:
            test.assertIsNone(g, f"[{i}]")
        else:
            test.assertIsNotNone(g, f"[{i}]")
            test.assertLessEqual(abs(g - w), 1e-9 * max(1.0, abs(w)), f"[{i}] {g} != {w}")


class StudyHandValuesTest(unittest.TestCase):
    """The hand-computed cases of apps/desktop/tests/studies.test.ts, in Python."""

    def test_channels(self):
        d = T.donchian([3, 5, 4, 6], [1, 2, 1, 3], 2)
        _near(self, d["upper"], [None, 5, 5, 6])
        _near(self, d["mid"], [None, 3, 3, 3.5])
        k = T.keltner([11] * 4, [9] * 4, [10] * 4, 3, 2, 2)
        _near(self, k["upper"], [None, None, 14, 14])
        _near(self, k["lower"], [None, None, 6, 6])

    def test_williams_and_cci(self):
        _near(self, T.williams_r([10, 12, 11], [8, 9, 9], [9, 11, 10], 3), [None, None, -50])
        _near(self, T.williams_r([5] * 3, [5] * 3, [5] * 3, 2), [None, None, None])
        x = [1, 2, 3, 4]
        _near(self, T.cci(x, x, x, 3), [None, None, 100, 100])
        g = [0.1] * 5
        _near(self, T.cci(g, g, g, 3), [None] * 5)

    def test_volume_studies_and_missing_volume(self):
        c = [10, 11, 10.5, 12]
        _near(self, T.mfi(c, c, c, [100, 200, 300, 400], 2), [None, None, 100 * 2200 / 5350, 100 * 4800 / 7950])
        _near(self, T.mfi(c, c, c, None, 2), [None] * 4)
        _near(self, T.mfi(c, c, c, [0, 0, 0, 0], 2), [None] * 4)
        h, lo, cl, v = [12, 12], [10, 10], [12, 10], [100, 300]
        _near(self, T.cmf(h, lo, cl, v, 2), [None, -0.5])
        _near(self, T.acc_dist(h, lo, cl, v), [100, -200])
        _near(self, T.cmf([12, 11], [10, 11], [12, 11], [100, 300], 2), [None, 0.25])
        _near(self, T.acc_dist([12, 11, 13], [10, 11, 11], [12, 11, 11], [100, None, 50]), [100, None, 50])
        _near(self, T.chaikin_osc([12, 12, 12], [10, 10, 10], [12, 10, 12], [100, 300, 150], 1, 2), [None, -150, 0])

    def test_aroon_vortex_roc_trix_kst(self):
        a = T.aroon([1, 3, 2, 4], [1, 0, 1, 2], 2)
        _near(self, a["up"], [None, None, 50, 100])
        _near(self, a["down"], [None, None, 50, 0])
        vx = T.vortex([10, 12, 11], [8, 9, 9], [9, 11, 10], 2)
        _near(self, vx["plus"], [None, None, 1.2])
        _near(self, vx["minus"], [None, None, 0.8])
        _near(self, T.roc([100, 110, 99], 1), [None, 10, -10])
        _near(self, T.roc([0, 5, 6], 1), [None, None, 20])
        _near(self, T.trix([100, 110, 99], 1, 1)["trix"], [None, 10, -10])
        _near(self, T.kst([100, 110, 99], 1, 1, 1, 1, 1, 1, 1, 1, 1)["kst"], [None, 100, -100])

    def test_stoch_rsi_kama_ppo(self):
        _near(self, T.stoch_rsi([1, 2, 3, 2, 3], 2, 2, 1, 1)["k"], [None, None, None, 0, 100])
        _near(self, T.kama([10, 11, 12, 12], 2, 2, 30), [None, None, 103 / 9, 947 / 81])
        _near(self, T.kama([10, 12, 10], 2, 2, 30), [None, None, 12 - 8 / 961])
        p = T.ppo([1, 2, 3, 4, 5, 6], 2, 3, 2)
        _near(self, p["ppo"], [None, None, 25, 50 / 3, 12.5, 10])
        _near(self, p["signal"], [None, None, None, 125 / 6, 275 / 18, 635 / 54])

    def test_supertrend_and_psar(self):
        s = T.supertrend([10, 12, 13, 11], [8, 10, 11, 8], [9, 11.5, 12, 8.5], 1, 1)
        _near(self, s["line"], [11, 8, 10, 13.5])
        _near(self, s["trend"], [-1, 1, 1, -1])
        _near(self, s["up"], [None, 8, 10, None])
        p = T.psar([10, 11, 12, 11.5, 11], [9, 9.5, 10.5, 9, 10])
        _near(self, p["sar"], [None, 9, 9.04, 12, 12])
        _near(self, p["trend"], [None, 1, 1, -1, -1])
        _near(self, T.psar([10, 11, None, 12, 13], [9, 10, None, 11, 12])["sar"], [None, 9, None, None, 11])

    def test_pivots(self):
        h, lo, c = [10, 12, 11, 13, 14, 15], [8, 9, 9, 10, 12, 13], [9, 11, 10, 12, 13, 14]
        p = T.pivots(h, lo, c, [0, 0, 1, 1, 2, 2])
        _near(self, p["p"], [None] * 4 + [34 / 3] * 2)
        _near(self, p["r3"], [None] * 4 + [53 / 3] * 2)
        _near(self, p["s3"], [None] * 4 + [17 / 3] * 2)
        f = T.pivots(h, lo, c, [0, 0, 1, 1, 2, 2], fib=True)
        _near(self, f["r1"], [None] * 4 + [34 / 3 + 0.382 * 4] * 2)
        _near(self, T.pivots([1, 2, 3], [1, 2, 3], [1, 2, 3])["p"], [None, None, 2])


class ReviewFixesTest(unittest.TestCase):
    """The review-fix cases of apps/desktop/tests/studies.test.ts, in Python."""

    def test_psar_step_above_max_is_cut(self):
        h, lo = [10, 11, 12, 11.5, 11], [9, 9.5, 10.5, 9, 10]
        _near(self, T.psar(h, lo, 0.3, 0.05)["sar"][:3], [None, 9, 9.1])
        _near(self, T.psar(h, lo, 0.3, 0.05)["sar"], T.psar(h, lo, 0.05, 0.05)["sar"])

    def test_psar_af_schedule_reaches_the_cap(self):
        n = 30
        h = [10 + i for i in range(n)]
        lo = [x - 1 for x in h]
        want = [None, 9]
        for i in range(1, n - 1):
            want.append(want[i] + min(0.02 * i, 0.2) * (h[i] - want[i]))
        p = T.psar(h, lo)
        _near(self, p["sar"], want)
        i = n - 2
        self.assertAlmostEqual((p["sar"][i + 1] - p["sar"][i]) / (h[i] - p["sar"][i]), 0.2, places=12)

    def test_pivots_start(self):
        h, lo, c, k = [10, 12, 11, 13, 14, 15], [8, 9, 9, 10, 12, 13], [9, 11, 10, 12, 13, 14], [0, 0, 1, 1, 2, 2]
        _near(self, T.pivots(h, lo, c, k, first_complete=True)["p"], [None, None, 31 / 3, 31 / 3, 34 / 3, 34 / 3])
        _near(self, T.pivots(h, lo, c, k, prev={"high": 9, "low": 7, "close": 8})["p"],
              [8, 8, 31 / 3, 31 / 3, 34 / 3, 34 / 3])
        _near(self, T.pivots(h, lo, c, k, prev={"high": 9, "low": math.nan, "close": 8})["p"],
              [None, None, None, None, 34 / 3, 34 / 3])

    def test_intraday_two_sessions(self):
        t0 = 1767621600
        times = [t0 + (0 if i < 6 else 86400) + (i % 6) * 300 for i in range(12)]
        session = ["2026-01-05" if x < t0 + 86400 else "2026-01-06" for x in times]
        bars = {"high": [101, 105, 102, 103, 104, 101, 100, 101, 102, 103, 104, 105],
                "low": [99, 98, 95, 97, 98, 99, 98, 99, 100, 101, 102, 103],
                "close": [100, 102, 96, 99, 103, 100, 99, 100, 101, 102, 103, 104]}
        keys = T.pivot_keys(times, session)
        self.assertEqual(keys, session)
        out = T.run_study("PIVOT", bars, keys=keys, first_complete=True)
        _near(self, out["p"], [None] * 6 + [100] * 6)
        _near(self, out["r1"], [None] * 6 + [105] * 6)
        self.assertEqual(T.run_study("PIVOT", bars, keys=keys)["p"], [None] * 12)

    def test_pivot_periods(self):
        self.assertEqual(T.pivot_periods(["2025-12-15", "2025-12-22", "2025-12-29", "2026-01-05"]),
                         {"unit": "year", "keys": ["2025", "2025", "2026", "2026"]})
        t30 = [1767621600 + i * 1800 for i in range(4)]
        self.assertEqual(T.pivot_periods(t30, ["2026-01-07", "2026-01-07", "2026-01-11", "2026-01-12"]),
                         {"unit": "week", "keys": ["2026-01-05", "2026-01-05", "2026-01-05", "2026-01-12"]})
        self.assertEqual(T.pivot_keys(t30), [20458] * 4)
        self.assertEqual(T.pivot_keys([86400 * 3 + 86100 + 300 * k for k in range(3)]), [3, 4, 4])
        self.assertEqual(T.pivot_periods([]), {"unit": "bar", "keys": []})

    def test_cci_mfi_cmf_distinct_hlc(self):
        h, lo, c, v = [12, 13, 14, 13], [10, 11, 11, 10], [11, 12, 13, 11], [100, 200, 300, 400]
        _near(self, T.cci(h, lo, c, 3), [None, None, 87.5, -100])
        _near(self, T.mfi(h, lo, c, v, 2), [None, None, 100, 45.6])
        _near(self, T.cmf(h, lo, c, v, 2), [None, 0, 0.2, -1 / 21])

    def test_kama_flat_window(self):
        k = T.kama([10, 11, 13, 13, 13], 2, 2, 30)
        k3 = 107 / 9 + (4 / 9) * (13 - 107 / 9)
        _near(self, k[2:], [107 / 9, k3, k3 + (2 / 31) ** 2 * (13 - k3)])


if __name__ == "__main__":
    unittest.main()
