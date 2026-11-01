"""VCON volatility cones, RMAP regime map and RISK's conditional GARCH VaR (offline, simulated series)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import garch, regimemap, regimes, risk, volcones


def _bdays(start: date, n: int) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _prices(n: int, sd: float, seed: int = 1, start=date(2018, 1, 1)) -> dict[str, float]:
    rng = random.Random(seed)
    ds = _bdays(start, n)
    p, out = 100.0, {}
    for d in ds:
        out[d] = p
        p *= math.exp(rng.gauss(0, sd))
    return out


class ConeTest(unittest.TestCase):
    def test_rolling_vol_matches_direct(self):
        rng = random.Random(4)
        rets = [rng.gauss(0, 0.01) for _ in range(1300)]
        rv = volcones.rolling_vol(rets, 21)
        self.assertIsNone(rv[19])
        for i in (20, 600, 1299):
            w = rets[i - 20:i + 1]
            m = sum(w) / 21
            want = math.sqrt(sum((x - m) ** 2 for x in w) / 20 * 252) * 100
            self.assertAlmostEqual(rv[i], want, places=8)

    def test_cone_quantiles_ordered_and_level(self):
        cl = _prices(1300, 0.01)
        ds = sorted(cl)
        c = volcones.cone(ds, [cl[d] for d in ds])
        self.assertEqual([w["window"] for w in c["windows"]], list(volcones.WINDOWS))
        for w in c["windows"]:
            self.assertTrue(w["available"])
            qs = [w[k] for k, _ in volcones.QS]
            self.assertEqual(qs, sorted(qs))
            self.assertTrue(w["min"] <= w["now"] <= w["max"])
            self.assertTrue(0 < w["percentile"] <= 100)
            self.assertAlmostEqual(w["p50"], 0.01 * math.sqrt(252) * 100, delta=3.0)   # true σ ≈ 15.9%
        # the cone narrows with the window: long windows average out the sampling noise
        spread = {w["window"]: w["p90"] - w["p10"] for w in c["windows"]}
        self.assertGreater(spread[10], spread[252])
        self.assertEqual(len(c["series"]["21"]), len(c["dates"]))

    def test_long_window_unavailable_on_short_history(self):
        cl = _prices(150, 0.01)
        ds = sorted(cl)
        c = volcones.cone(ds, [cl[d] for d in ds])
        by = {w["window"]: w for w in c["windows"]}
        self.assertTrue(by[126]["available"])
        self.assertFalse(by[252]["available"])
        with self.assertRaises(ValueError):
            volcones.cone(ds[:30], [cl[d] for d in ds[:30]])

    def test_crypto_annualisation_and_cache(self):
        self.assertEqual(volcones.per_year("BTC-USD.CRYPTO"), 365)
        self.assertEqual(volcones.per_year("PETR4"), 252)
        cl = _prices(800, 0.02, seed=9, start=date.today() - timedelta(days=1200))
        calls = []

        def fn(t):
            calls.append(t)
            return cl, "test"
        a = volcones.vcon_for("XPTO3", 3, fn)
        b = volcones.vcon_for("XPTO3", 3, fn)
        self.assertFalse(a["cached"])
        self.assertTrue(b["cached"])
        self.assertEqual(a["windows"], b["windows"])
        with self.assertRaises(ValueError):
            volcones._years({"years": "40"})

    def test_implied_points_b3_and_us(self):
        with mock.patch("personalbb_worker.ivhist.b3_points", return_value=[]):
            pts, notes = volcones.implied_points("XPTO3")
        self.assertEqual(pts, [])
        self.assertTrue(notes)
        fake = {"symbol": "VIX", "points": [("2026-10-30", 0.18)], "source": "Cboe", "ingested_at": None, "stale": False}
        with mock.patch("personalbb_worker.ivhist.cboe_series", side_effect=lambda s: fake | {"symbol": s}):
            pts, _ = volcones.implied_points("SPY.US")
        self.assertEqual([p["index"] for p in pts], ["VIX9D", "VIX", "VIX3M"])
        self.assertAlmostEqual(pts[1]["iv"], 18.0)
        self.assertEqual(pts[2]["sessions"], 63)
        with mock.patch("personalbb_worker.ivhist.cboe_series", side_effect=lambda s: fake | {"symbol": s}), \
                mock.patch("personalbb_worker.ivhist.b3_points", return_value=[]):
            pts, _ = volcones.implied_points("BOVA11")
        self.assertEqual([(p["index"], p["proxy"]) for p in pts], [("VXEWZ", True)])


class RegimeMapTest(unittest.TestCase):
    def test_runs(self):
        path = [["2026-01-01", 0, .9], ["2026-01-02", 0, .8], ["2026-01-05", 2, .7], ["2026-01-06", 2, .6], ["2026-01-07", 0, .9]]
        self.assertEqual(regimemap.runs(path, "2026-01-02"),
                         [["2026-01-02", "2026-01-02", 0], ["2026-01-05", "2026-01-06", 2], ["2026-01-07", "2026-01-07", 0]])

    def test_parse_tickers(self):
        self.assertEqual(regimemap.parse_tickers("petr4, VALE3;petr4 spy.us"), ["PETR4", "VALE3", "SPY.US"])

    def test_handler_rows_and_errors(self):
        start = date.today() - timedelta(days=4 * 365)
        rng = random.Random(2)
        ds = _bdays(start, 1000)
        rets = [rng.gauss(0.0005, 0.008) for _ in range(500)] + [rng.gauss(-0.002, 0.03) for _ in range(499)]
        cl, p = {}, 100.0
        cl[ds[0]] = p
        for d, r in zip(ds[1:], rets):
            p *= math.exp(r)
            cl[d] = p

        def closes(t, years):
            if t == "BAD3":
                raise LookupError("sem preços")
            return cl, "test", "Teste"
        with mock.patch.object(regimes, "_closes", side_effect=closes), \
                mock.patch("personalbb_worker.stats_api.closes", side_effect=lambda t: (cl, "test")):
            out = regimemap.h_rmap({"tickers": "AAAA3,BAD3", "k": "3", "years": "5", "span": "6M"})
        self.assertFalse(out["default_basket"])
        good, bad = out["rows"]
        self.assertEqual(bad, {"ticker": "BAD3", "error": "sem preços"})
        self.assertEqual(good["ticker"], "AAAA3")
        self.assertEqual(len(good["states"]), 3)
        self.assertTrue(0 < good["regime"]["prob"] <= 1)
        self.assertGreater(good["regime"]["days"], 0)
        self.assertTrue(good["lane"] and good["lane"][0][0] >= out["since"])
        self.assertIn(good["vol"]["state"], (0, 1, 2))
        self.assertGreater(good["vol"]["now"], 0)
        # the high-vol second half: the current GARCH state is above calm
        self.assertGreaterEqual(good["vol"]["state"], 1)
        with self.assertRaises(ValueError):
            regimemap.h_rmap({"span": "9Y"})


class GarchVarTest(unittest.TestCase):
    def _setup(self, n=700):
        dates = _bdays(date.today() - timedelta(days=int(n * 1.5)), n)
        rng = random.Random(7)
        common = [rng.gauss(0, 0.01) for _ in dates[1:]]
        mk = lambda sd, k: risk_closes(dates, [c * 0.7 + rng.gauss(0, sd) for c in common])
        return dates, {"AAAA3": mk(0.01, 1), "BBBB3": mk(0.02, 2)}

    def test_against_constant_sigma(self):
        dates, closes = self._setup()
        holdings = [{"ticker": "AAAA3", "qty": 100, "currency": "BRL"}, {"ticker": "BBBB3", "qty": 300, "currency": "BRL"}]
        since = dates[-260]
        res = risk.analyse(holdings, closes, None, 0.95, 1, since)
        # constant σ = window sample σ for every date: the GARCH section collapses to the plain parametric VaR
        flat = lambda t, c: {"by_date": {}, "next": _sd(t, closes, since), "mu": 0.0, "persistence": 0.9, "method": "qmle", "n": 0}
        g = risk.garch_var(res, closes, since, sigmas_fn=lambda t, c: flat(t, c) | {"mu": _mean(t, closes, since)})
        r95 = next(r for r in g["var_table"] if r["conf"] == 0.95)
        self.assertAlmostEqual(r95["param_var"], res["metrics"]["var_param"], places=10)
        self.assertAlmostEqual(sum(p["risk_share"] for p in g["positions"]), 1.0, places=9)
        self.assertEqual(sorted(g["corr"]["tickers"]), ["AAAA3", "BBBB3"])

    def test_real_fit_and_fallback(self):
        dates, closes = self._setup()
        closes["CCCC3"] = {d: c for d, c in list(closes["AAAA3"].items())[-100:]}
        holdings = [{"ticker": t, "qty": 100, "currency": "BRL"} for t in ("AAAA3", "BBBB3", "CCCC3")]
        since = dates[-90]
        res = risk.analyse(holdings, closes, None, 0.99, 1, since)
        g = risk.garch_var(res, closes, since)
        by = {p["ticker"]: p for p in g["positions"]}
        self.assertEqual(by["CCCC3"]["method"], "sample")
        self.assertEqual([f["ticker"] for f in g["fallback"]], ["CCCC3"])
        self.assertNotEqual(by["AAAA3"]["method"], "sample")
        r = {x["conf"]: x for x in g["var_table"]}
        self.assertGreater(r[0.99]["fhs_var"], r[0.95]["fhs_var"])
        self.assertGreaterEqual(r[0.99]["fhs_es"], r[0.99]["fhs_var"])
        self.assertAlmostEqual(r[0.95]["param_var_brl"], r[0.95]["param_var"] * res["value_modelled"])


def risk_closes(dates, rets):
    out, p = {dates[0]: 50.0}, 50.0
    for d, r in zip(dates[1:], rets):
        p *= 1 + r
        out[d] = p
    return out


def _rets(t, closes, since):
    _, r = risk.align({t: closes[t]}, since)
    return r[t]


def _mean(t, closes, since):
    r = _rets(t, closes, since)
    return sum(r) / len(r)


def _sd(t, closes, since):
    r = _rets(t, closes, since)
    m = sum(r) / len(r)
    return math.sqrt(sum((x - m) ** 2 for x in r) / (len(r) - 1))


if __name__ == "__main__":
    unittest.main()
