"""CYCL (cycles.py) and INFL (inflation.py): pure helpers offline — phases, momentum, run lengths, HP filter, compounding,
YoY, breakeven pairs — and the assembled payloads with the sources stubbed."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import math
import random
import unittest
from unittest import mock

from personalbb_worker import cycles as C
from personalbb_worker import inflation as I


def months(start_y, start_m, n):
    out, y, m = [], start_y, start_m
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}-01")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def dense_hp(y, lam):
    n = len(y)
    A = [[0.0] * n for _ in range(n)]
    for i in range(n):
        A[i][i] = 1.0
    for r in range(n - 2):  # D row r: [1, -2, 1] at r, r+1, r+2 → A += λ D'D
        d = {r: 1.0, r + 1: -2.0, r + 2: 1.0}
        for i, a in d.items():
            for j, b in d.items():
                A[i][j] += lam * a * b
    b = list(y)
    for k in range(n):  # Gaussian elimination with partial pivoting
        p = max(range(k, n), key=lambda i: abs(A[i][k]))
        A[k], A[p], b[k], b[p] = A[p], A[k], b[p], b[k]
        for i in range(k + 1, n):
            f = A[i][k] / A[k][k]
            for j in range(k, n):
                A[i][j] -= f * A[k][j]
            b[i] -= f * b[k]
    x = [0.0] * n
    for k in range(n - 1, -1, -1):
        x[k] = (b[k] - sum(A[k][j] * x[j] for j in range(k + 1, n))) / A[k][k]
    return x


class CyclesTest(unittest.TestCase):
    def test_phase_quadrants(self):
        self.assertEqual(C.phase(1, 0.5), "expansion")
        self.assertEqual(C.phase(1, -0.5), "slowdown")
        self.assertEqual(C.phase(-1, -0.5), "recession")
        self.assertEqual(C.phase(-1, 0.5), "recovery")
        self.assertEqual(C.phase(0, 0), "expansion")

    def test_points_momentum_by_calendar_month(self):
        ds = months(2024, 1, 10)
        obs = [(d, 100 + i * 0.1) for i, d in enumerate(ds)]
        pts = C.points(obs)
        self.assertEqual(len(pts), 4)  # the first 6 months have no t−6
        d, lvl, x, y = pts[0]
        self.assertEqual(d, "2024-07-01")
        self.assertAlmostEqual(x, 0.6)
        self.assertAlmostEqual(y, 0.6)
        # a missing month 6 months back leaves no point (never a longer window)
        gap = [o for o in obs if o[0] != "2024-02-01"]
        self.assertNotIn("2024-08-01", [p[0] for p in C.points(gap)])

    def test_run_length(self):
        self.assertEqual(C.run_length(["recovery", "expansion", "expansion", "slowdown", "slowdown", "slowdown"]), (3, "expansion"))
        self.assertEqual(C.run_length(["expansion"] * 4), (4, None))
        self.assertEqual(C.run_length([]), (0, None))

    def test_hp_matches_dense_solve(self):
        rng = random.Random(3)
        for n in (3, 4, 5, 12, 40):
            y = [math.sin(i / 5) + rng.gauss(0, 0.2) for i in range(n)]
            for lam in (1.0, 1600.0, C.HP_LAMBDA):
                a, b = C.hp_trend(y, lam), dense_hp(y, lam)
                for u, v in zip(a, b):
                    self.assertAlmostEqual(u, v, places=6)

    def test_hp_keeps_a_line(self):
        y = [2 + 0.3 * i for i in range(30)]
        for u, v in zip(C.hp_trend(y), y):
            self.assertAlmostEqual(u, v, places=6)

    def test_one_sided_gap_uses_only_past(self):
        ds = months(2010, 1, 60)
        vals = [100 * math.exp(0.002 * i + 0.01 * math.sin(i / 4)) for i in range(60)]
        full = C.one_sided_gap(list(zip(ds, vals)))
        cut = C.one_sided_gap(list(zip(ds[:50], vals[:50])))
        self.assertEqual(full[: len(cut)], cut)  # adding later data never revises earlier real-time gaps
        self.assertEqual(full[0][0], ds[C.HP_MIN - 1])

    def test_summarise(self):
        ds = months(2020, 1, 30)
        obs = [(d, 100 + math.sin(i / 3)) for i, d in enumerate(ds)]
        s = C.summarise(C.points(obs), trail=12)
        self.assertEqual(len(s["trail"]), 13)
        self.assertEqual(s["date"], ds[-1])
        self.assertEqual(s["phase"], C.phase(s["x"], s["y"]))
        self.assertGreaterEqual(s["months"], 1)
        self.assertIsNone(C.summarise([], 12))

    def test_build_with_stubbed_sources(self):
        ds = months(2012, 1, 170)

        def fake_fred(sid, years):
            k = sum(map(ord, sid)) % 7
            return {"obs": [{"date": d, "value": 100 + math.sin((i + k) / 9)} for i, d in enumerate(ds)],
                    "ingested_at": "2026-10-31T00:00:00+00:00", "stale": False, "error": None}

        def fake_bcb(code, years):
            return {"obs": [{"date": d, "value": 100 * math.exp(0.002 * i + 0.02 * math.sin(i / 7))} for i, d in enumerate(ds)],
                    "ingested_at": "2026-10-31T00:00:00+00:00", "stale": False, "error": None}

        with mock.patch.object(C.fred, "series", fake_fred), mock.patch.object(C.bcb, "series", fake_bcb):
            d = C.build(12)
        codes = [r["code"] for r in d["countries"]]
        self.assertIn("USA", codes)
        self.assertIn("BRA-IBC", codes)
        self.assertEqual(len(codes), len(C.COUNTRIES) + 1)
        self.assertEqual(d["asof"], ds[-1])
        for r in d["countries"]:
            self.assertIn(r["phase"], C.PHASES)
            self.assertEqual(len(r["trail"]), 13)

    def test_build_reports_missing_country(self):
        def fake_fred(sid, years):
            if sid.startswith("CHN"):
                return {"obs": [], "ingested_at": None, "stale": True, "error": "HTTP 500"}
            return {"obs": [{"date": d, "value": 100.0} for d in months(2020, 1, 20)], "ingested_at": None, "stale": False, "error": None}

        with mock.patch.object(C.fred, "series", fake_fred), \
                mock.patch.object(C.bcb, "series", side_effect=C.SourceError("BCB SGS", "down")):
            d = C.build(6)
        self.assertNotIn("CHN", [r["code"] for r in d["countries"]])
        txt = " ".join(n["pt"] for n in d["notes"])
        self.assertIn("China", txt)
        self.assertIn("IBC-Br", txt)


class InflationTest(unittest.TestCase):
    def test_compounding(self):
        m = {f"2025-{k:02d}": 0.5 for k in range(1, 13)}
        self.assertAlmostEqual(I.acc(m, "2025-12"), (1.005 ** 12 - 1) * 100)
        self.assertIsNone(I.acc(m, "2026-01"))  # 2026-01 missing → no 12-month figure
        self.assertAlmostEqual(I.ytd(m, "2025-03"), (1.005 ** 3 - 1) * 100)
        self.assertEqual(I.prev_ym("2025-01", 1), "2024-12")
        self.assertEqual(I.prev_ym("2025-03", 15), "2023-12")

    def test_yoy_mom(self):
        idx = {f"{y}-{m:02d}": 100 * 1.002 ** ((y - 2024) * 12 + m) for y in (2024, 2025) for m in range(1, 13)}
        y = I.yoy(idx)
        self.assertEqual(y[0][0], "2025-01")
        self.assertAlmostEqual(y[0][1], (1.002 ** 12 - 1) * 100)
        self.assertAlmostEqual(I.mom(idx)[-1][1], 0.2)

    def test_interp_no_extrapolation(self):
        pts = [(100, 10.0), (300, 12.0)]
        self.assertAlmostEqual(I.interp(pts, 200), 11.0)
        self.assertIsNone(I.interp(pts, 50))
        self.assertIsNone(I.interp(pts, 301))
        self.assertAlmostEqual(I.interp(pts, 300), 12.0)

    def test_bei_pairs(self):
        titles = [{"symbol": "LTN27", "kind": "LTN", "du": 250, "rate": 14.0, "maturity": "2027-01-01"},
                  {"symbol": "F35", "kind": "NTN-F", "du": 2250, "rate": 13.0, "maturity": "2035-01-01"},
                  {"symbol": "B30", "kind": "NTN-B-P", "du": 1000, "rate": 7.0, "maturity": "2030-05-15", "di": 13.5, "bei": 6.07},
                  {"symbol": "B50", "kind": "NTN-B", "du": 6000, "rate": 6.5, "maturity": "2050-08-15", "di": None, "bei": None}]
        rows = I.bei_pairs(titles)
        self.assertEqual([r["symbol"] for r in rows], ["B30", "B50"])
        pre = 14.0 + (13.0 - 14.0) * (1000 - 250) / 2000
        self.assertAlmostEqual(rows[0]["pre_td"], pre)
        self.assertAlmostEqual(rows[0]["bei_td"], ((1 + pre / 100) / 1.07 - 1) * 100)
        self.assertEqual(rows[0]["bei_di"], 6.07)
        self.assertIsNone(rows[1]["bei_td"])  # beyond the prefixado range: no extrapolation

    def test_build_with_stubbed_sources(self):
        ms = months(2018, 1, 105)

        def fake_bcb(code, years):
            v = 0.4 if code != I.DIFFUSION else 55.0
            obs = [{"date": d, "value": v} for d in ms]
            if code == "1642":
                obs = obs[:-1]  # one group without the last print
            return {"obs": obs, "ingested_at": "2026-10-31T00:00:00+00:00", "stale": False, "error": None}

        def fake_fred(sid, years):
            return {"obs": [{"date": d, "value": 300 * 1.003 ** i} for i, d in enumerate(ms)], "ingested_at": None,
                    "stale": False, "error": None}

        w = {"weights": {g[1]: 100 / len(I.GROUPS) for g in I.GROUPS}, "period": ms[-1][:7], "stale": False}
        with mock.patch.object(I.bcb, "series", fake_bcb), mock.patch.object(I.fred, "series", fake_fred), \
                mock.patch.object(I, "_weights", return_value=w), mock.patch.object(I.time, "sleep"):
            d = I.build(24)
        self.assertEqual(d["last"], ms[-1][:7])
        self.assertEqual(len(d["window"]), 24)
        self.assertAlmostEqual(d["headline"]["acc12"], (1.004 ** 12 - 1) * 100)
        g = {x["code"]: x for x in d["groups"]}
        self.assertAlmostEqual(g["1635"]["contrib"], (100 / 9) * 0.4 / 100)
        self.assertIsNone(g["1642"]["m"])
        self.assertIsNone(g["1642"]["contrib"])
        self.assertTrue(any("Despesas pessoais" in n["pt"] for n in d["notes"]))
        med5 = next(c for c in d["cores"] if c["key"] == "MED5")
        self.assertAlmostEqual(med5["m"], 0.4)
        self.assertAlmostEqual(d["us"][0]["yoy"], (1.003 ** 12 - 1) * 100)
        self.assertAlmostEqual(d["diffusion"]["avg12"], 55.0)

    def test_weights_missing_leaves_contrib_blank(self):
        ms = months(2020, 1, 40)
        ok = lambda code, years: {"obs": [{"date": d, "value": 0.3} for d in ms], "ingested_at": None, "stale": False, "error": None}
        with mock.patch.object(I.bcb, "series", ok), mock.patch.object(I.fred, "series", ok), \
                mock.patch.object(I, "_weights", side_effect=I.SourceError("IBGE SIDRA", "HTTP 500")):
            d = I.build(12)
        self.assertTrue(all(g["contrib"] is None and g["weight"] is None for g in d["groups"]))
        self.assertTrue(any("SIDRA" in n["pt"] for n in d["notes"]))

    def test_bei_unavailable_is_honest(self):
        from personalbb_worker import curves
        with mock.patch.object(curves, "br_curve", side_effect=LookupError("BRAPI_TOKEN não configurado")):
            d = I.h_bei({})
        self.assertFalse(d["available"])
        self.assertEqual(d["rows"], [])


if __name__ == "__main__":
    unittest.main()
