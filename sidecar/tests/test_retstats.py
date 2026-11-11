"""HRH / STAT (retstats.py): return distribution and return / risk statistics on simulated prices — offline."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import random
import re
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import retstats as rs


def _bdays(n: int, end: date | None = None) -> list[str]:
    out, d = [], end or date.today()
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return out[::-1]


def _prices(n: int, sd: float = 0.01, seed: int = 3, drift: float = 0.0003) -> list[float]:
    rng = random.Random(seed)
    p = [100.0]
    for _ in range(n - 1):
        p.append(p[-1] * math.exp(rng.gauss(drift, sd)))
    return p


class Returns(unittest.TestCase):
    def test_simple_log_and_horizon(self):
        ds = ["2026-01-02", "2026-01-05", "2026-01-06", "2026-01-07"]
        cs = [100.0, 110.0, 99.0, 99.0]
        d1, r1 = rs.returns(ds, cs)
        self.assertEqual(d1, ds[1:])
        for got, want in zip(r1, [0.1, -0.1, 0.0]):
            self.assertAlmostEqual(got, want)
        self.assertAlmostEqual(rs.returns(ds, cs, log=True)[1][0], math.log(1.1))
        d2, r2 = rs.returns(ds, cs, calc=2)                 # overlapping two-period returns
        self.assertEqual(d2, ds[2:])
        self.assertAlmostEqual(r2[0], -0.01)
        self.assertEqual(rs.returns(ds, [100.0, 0.0, 99.0, 99.0])[1], [0.0])   # a zero close drops its pairs

    def test_quantile_type7(self):
        srt = [1.0, 2.0, 3.0, 4.0]
        self.assertAlmostEqual(rs.quantile(srt, 0.5), 2.5)
        self.assertAlmostEqual(rs.quantile(srt, 0.0), 1.0)
        self.assertAlmostEqual(rs.quantile(srt, 1 / 3), 2.0)


class Distribution(unittest.TestCase):
    def setUp(self):
        self.ds = _bdays(600)
        self.cs = _prices(600)

    def test_normal_sample(self):
        d = rs.distribution(self.ds, self.cs, cl=0.95)
        self.assertEqual(d["n"], 599)
        st = d["stats"]
        self.assertAlmostEqual(st["sd"], 0.01, delta=0.0015)
        self.assertAlmostEqual(st["ann_vol"], st["sd"] * math.sqrt(252))
        self.assertLess(abs(st["kurt"]), 1.0)
        nm = d["normality"]
        self.assertGreater(nm["ad"]["p"], 0.01)              # gaussian log returns: A–D does not reject
        self.assertAlmostEqual(nm["ad"]["a2_star"], nm["ad"]["a2"] * (1 + 0.75 / 599 + 2.25 / 599 ** 2))
        self.assertGreaterEqual(nm["chi2"]["ndf"], 1)
        self.assertAlmostEqual(nm["chi2"]["cl"] + nm["chi2"]["p"], 1.0)
        self.assertEqual(sum(d["hist"]["counts"]), 599)
        self.assertEqual([t["k"] for t in d["tails"]], [1, 2, 3])
        self.assertAlmostEqual(d["tails"][0]["normal"], 0.3173, places=3)
        self.assertAlmostEqual(d["tails"][0]["share"], 0.317, delta=0.06)
        q = {x["q"]: x for x in d["quantiles"]}
        self.assertLess(q[0.01]["observed"], q[0.05]["observed"])
        self.assertLess(q[0.95]["observed"], q[0.99]["observed"])
        self.assertAlmostEqual(q[0.05]["normal"], st["mean"] - 1.6449 * st["sd"], places=5)
        s = d["sample"]
        self.assertEqual(s["up"] + s["down"] + s["flat"], 599)
        self.assertTrue(s["bins_auto"])
        self.assertEqual(st["best"]["value"], max(d["x"]))
        self.assertEqual(d["x"][d["dates"].index(st["worst"]["date"])], min(d["x"]))

    def test_fat_tails_rejected(self):
        rng = random.Random(9)
        x = [rng.gauss(0, 0.01) if rng.random() > 0.1 else rng.gauss(0, 0.06) for _ in range(800)]
        cs = [100.0]
        for v in x:
            cs.append(cs[-1] * math.exp(v))
        d = rs.distribution(_bdays(801), cs, log=True)
        self.assertLess(d["normality"]["ad"]["p"], 0.01)
        self.assertFalse(d["normality"]["normal_ad"])
        self.assertFalse(d["normality"]["normal_jb"])
        self.assertGreater(d["stats"]["kurt"], 3)

    def test_fixed_bins_and_latest(self):
        d = rs.distribution(self.ds, self.cs, bins=24, quote={"last": self.cs[-1], "prev": self.cs[-2], "time": None})
        self.assertEqual(len(d["hist"]["counts"]), 24)
        self.assertFalse(d["sample"]["bins_auto"])
        lt = d["latest"]
        x = d["x"]
        self.assertEqual(lt["value"], x[-1])
        self.assertAlmostEqual(lt["pct_rank"], sum(1 for v in x if v <= x[-1]) / len(x))
        if lt["direction"] == "up":
            self.assertEqual(lt["at_least"], sum(1 for v in x if v >= x[-1]))
        self.assertAlmostEqual(lt["z"], (x[-1] - d["stats"]["mean"]) / d["stats"]["sd"])
        self.assertEqual(lt["close"], self.cs[-1])

    def test_too_short(self):
        with self.assertRaises(ValueError):
            rs.distribution(_bdays(10), _prices(10))


class Risk(unittest.TestCase):
    def test_summary_drawdown_and_rolling(self):
        ds = _bdays(300)
        cs = _prices(300, seed=5)
        r = rs.risk_stats(ds, cs, rf={"zero": True}, window=30)
        self.assertAlmostEqual(r["risk"]["total"], cs[-1] / cs[0] - 1)
        self.assertAlmostEqual(r["risk"]["ann_vol"], r["dist"]["sd"] * math.sqrt(252))
        self.assertAlmostEqual(r["risk"]["ann_mean"], r["dist"]["mean"] * 252)
        self.assertIsNotNone(r["risk"]["sharpe"])
        peak = 0.0
        mdd = 0.0
        for v in cs:
            peak = max(peak, v)
            mdd = min(mdd, v / peak - 1)
        self.assertAlmostEqual(r["risk"]["max_drawdown"], mdd)
        self.assertAlmostEqual(r["drawdown"]["trough"]["value"], mdd)
        vol = r["rolling"]["vol"]
        self.assertEqual(len(vol), 299)
        self.assertTrue(all(v is None for v in vol[:29]) and vol[29] is not None)
        self.assertEqual(r["rolling"]["peak"]["value"], max(v for v in vol if v is not None))
        self.assertEqual(r["sessions"], 300)

    def test_missing_cdi_never_becomes_zero(self):
        ds = _bdays(120)
        cs = _prices(120)
        r = rs.risk_stats(ds, cs, rf={"id": "CDI.IDX", "error": "CDI sem dados"})
        self.assertIsNone(r["risk"]["sharpe"])
        self.assertIsNone(r["risk"]["sortino"])
        self.assertEqual(r["rf"]["note"], "CDI sem dados")
        cdi = {d: 100 * 1.0004 ** i for i, d in enumerate(ds)}
        r2 = rs.risk_stats(ds, cs, rf={"id": "CDI.IDX", "series": cdi})
        self.assertTrue(r2["rf"]["used"])
        self.assertIsNotNone(r2["risk"]["sharpe"])
        late = {d: v for d, v in cdi.items() if d >= ds[10]}            # CDI starting after the window: no ratio
        self.assertIsNone(rs.risk_stats(ds, cs, rf={"id": "CDI.IDX", "series": late})["risk"]["sharpe"])

    def test_benchmark_regression(self):
        ds = _bdays(200)
        bench = _prices(200, seed=11)
        br = [b / a - 1 for a, b in zip(bench, bench[1:])]
        sec = [100.0]
        for r in br:
            sec.append(sec[-1] * (1 + 0.0002 + 2 * r))                 # y = 0.0002 + 2x exactly
        r = rs.risk_stats(ds, sec, rf={"zero": True}, benches=[
            {"id": "B1", "label": "Bench", "dates": ds, "closes": bench},
            {"id": "B2", "label": "Missing", "error": "sem preços"}])
        b1, b2 = r["benchmarks"]
        self.assertAlmostEqual(b1["beta"], 2.0, places=6)
        self.assertAlmostEqual(b1["r2"], 1.0, places=6)
        self.assertAlmostEqual(b1["alpha"], 0.0002 * 252, places=6)
        self.assertEqual(b2["error"], "sem preços")
        self.assertNotIn("beta", b2)
        self.assertEqual(r["rolling"]["bench"][0]["id"], "B1")

    def test_ols_alpha_p(self):
        rng = random.Random(1)
        xs = [rng.gauss(0, 0.01) for _ in range(500)]
        ys = [x + rng.gauss(0, 0.01) for x in xs]
        o = rs.ols_alpha(xs, ys, 252)
        self.assertGreater(o["p_alpha"], 0.01)                          # no true alpha
        self.assertIsNone(rs.ols_alpha(xs[:5], ys[:5], 252))


class Handlers(unittest.TestCase):
    def _src(self, n=400):
        ds = _bdays(n)
        return {"id": "XPTO3", "name": "Xpto S.A.", "currency": "BRL", "dates": ds, "closes": _prices(n), "source": "test"}

    def test_hrh_and_retstat(self):
        src = self._src()
        rs._cache.clear()

        def fake_load(t):
            if t == "XPTO3":
                return src
            raise LookupError(f"{t}: sem preços")
        row = {"last": src["closes"][-1], "prev": src["closes"][-2], "date": src["dates"][-1], "time": None}
        with mock.patch.object(rs, "load", side_effect=fake_load), \
             mock.patch("personalbb_worker.quotes.row", return_value=row), \
             mock.patch("personalbb_worker.markets.route", return_value=None):
            h = rs.h_hrh({"period": "1Y"}, "xpto3")
            again = rs.h_hrh({"period": "1Y"}, "XPTO3")
            w = rs.h_hrh({"freq": "W", "period": "MAX", "bins": "12", "ret": "log", "cl": "0.99"}, "XPTO3")
            s = rs.h_retstat({"period": "1Y"}, "XPTO3")
        self.assertFalse(h["cached"])
        self.assertTrue(again["cached"])
        self.assertEqual(h["id"], "XPTO3")
        self.assertIsNotNone(h["latest"])
        self.assertEqual(w["freq"], "W")
        self.assertEqual(w["sample"]["bins"], 12)
        self.assertIsNone(w["latest"]["close"])                          # no quote outside daily 1-period returns
        self.assertEqual([b["id"] for b in s["benchmarks"]], ["IBOV.IDX", "SPY.US"])
        self.assertTrue(all("error" in b for b in s["benchmarks"]))     # no prices: listed with the reason
        self.assertIsNone(s["risk"]["sharpe"])                          # B3 without CDI
        self.assertEqual(s["rf"]["id"], "CDI.IDX")
        with self.assertRaises(ValueError):
            rs.h_hrh({"freq": "X"}, "XPTO3")
        with self.assertRaises(ValueError):
            rs.h_hrh({"cl": "0.5"}, "XPTO3")
        with self.assertRaises(ValueError):
            rs.h_retstat({"window": "3"}, "XPTO3")

    def test_routes_registered_and_public(self):
        from personalbb_worker import ai_exposure, app
        pats = {p for p, _ in app.ROUTES_GET}
        for p, _ in rs.ROUTES_GET:
            self.assertIn(p, pats)
            self.assertEqual(ai_exposure.ROUTES["retstats"][p], ai_exposure.PUBLIC)
        self.assertTrue(re.match(rs.ROUTES_GET[0][0], "/api/hrh/PETR4"))
        self.assertTrue(re.match(rs.ROUTES_GET[1][0], "/api/retstat/AAPL.US"))


if __name__ == "__main__":
    unittest.main()
