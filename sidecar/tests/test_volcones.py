"""VCON volatility cones, RMAP regime map and RISK's conditional GARCH VaR (offline, simulated series)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import random
import statistics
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



# ---------------------------------------------------------------- W2-3: range-based estimators

def _sim_bars(days: int, sd_day: float, sd_night: float, drift: float = 0.0, steps: int = 300, seed: int = 7,
              start=date(2016, 1, 4)):
    """Brownian bars: an overnight gap N(0, sd_night) then `steps` intraday increments with total sd sd_day and total
    drift `drift`; high/low are the extremes of the sampled path (so slightly inside the true continuous range)."""
    rng = random.Random(seed)
    ds = _bdays(start, days)
    s = sd_day / math.sqrt(steps)
    mu = drift / steps
    out, c = [], 100.0
    for d in ds:
        o = c * math.exp(rng.gauss(0, sd_night))
        x = h = lo = math.log(o)
        for _ in range(steps):
            x += mu + rng.gauss(0, s)
            h, lo = max(h, x), min(lo, x)
        c = math.exp(x)
        out.append((d, o, math.exp(h), math.exp(lo), c))
    return out


class RangeEstimatorTest(unittest.TestCase):
    BARS = [("2026-01-02", 97, 99, 96, 98.0),
            ("2026-01-05", 100.0, 110.0, 95.0, 105.0),
            ("2026-01-06", 104.0, 106.0, 101.0, 102.0),
            ("2026-01-07", 103.0, 104.5, 99.0, 100.0),
            ("2026-01-08", 99.0, 103.0, 98.5, 102.5)]

    def test_single_session_hand_computed(self):
        t = volcones.ohlc_terms(self.BARS[:2])
        self.assertEqual(t["valid"], [True])
        hl = math.log(110 / 95)
        self.assertAlmostEqual(t["hl2"][0], hl * hl)
        # Parkinson daily variance = ln(H/L)² / (4 ln 2) = 0.14660347² / 2.77258872 = 0.00775181…
        self.assertAlmostEqual(volcones._var_from_sums("parkinson", 1, {"hl2": t["hl2"][0]}), 0.0077518, places=6)
        u, d, c = math.log(1.10), math.log(0.95), math.log(1.05)
        self.assertAlmostEqual(t["rs"][0], u * (u - c) + d * (d - c))
        gk = 0.5 * hl * hl - (2 * math.log(2) - 1) * c * c
        self.assertAlmostEqual(volcones.range_vol(t, "gk", 252), math.sqrt(gk * 252) * 100)
        self.assertAlmostEqual(t["o"][0], math.log(100 / 98))

    def test_close_to_close_is_overnight_plus_intraday(self):
        t = volcones.ohlc_terms(self.BARS)
        rets = volcones.log_returns([b[4] for b in self.BARS])
        for r, o, c in zip(rets, t["o"], t["c"]):
            self.assertAlmostEqual(r, o + c, places=12)

    def test_yang_zhang_by_hand(self):
        t = volcones.ohlc_terms(self.BARS)
        m = 4
        k = 0.34 / (1.34 + (m + 1) / (m - 1))
        self.assertAlmostEqual(volcones.yz_k(m), k)
        self.assertAlmostEqual(k, 0.1130820, places=6)

        def svar(xs):   # sample variance, mean subtracted
            mu = sum(xs) / len(xs)
            return sum((x - mu) ** 2 for x in xs) / (len(xs) - 1)
        os_, cs, rs = [], [], []
        for (_, _, _, _, pc), (_, o, h, l, c) in zip(self.BARS, self.BARS[1:]):
            os_.append(math.log(o / pc))
            cs.append(math.log(c / o))
            rs.append(math.log(h / c) * math.log(h / o) + math.log(l / c) * math.log(l / o))
        want = svar(os_) + k * svar(cs) + (1 - k) * sum(rs) / m
        self.assertAlmostEqual(volcones.range_vol(t, "yz", 252), math.sqrt(want * 252) * 100, places=10)
        # the mean IS subtracted: a constant overnight gap adds nothing to the YZ variance
        shifted = [(d, o * 1.01 ** i, h * 1.01 ** i, l * 1.01 ** i, c * 1.01 ** i) for i, (d, o, h, l, c) in enumerate(self.BARS)]
        ts = volcones.ohlc_terms(shifted)
        self.assertAlmostEqual(volcones.range_vol(ts, "yz", 252), volcones.range_vol(t, "yz", 252), places=8)

    def test_rolling_matches_direct(self):
        bars = _sim_bars(260, 0.012, 0.006, steps=40, seed=3)
        t = volcones.ohlc_terms(bars)
        for est in volcones.RANGE_EST:
            rv = volcones.rolling_range(t, est, 21)
            self.assertIsNone(rv[19])
            for i in (20, 150, 258):
                sub = {k: (v[i - 20:i + 1] if isinstance(v, list) else v) for k, v in t.items()}
                self.assertAlmostEqual(rv[i], volcones.range_vol(sub, est, 252), places=8, msg=est)

    def test_simulated_levels(self):
        sd_d, sd_n = 0.012, 0.006
        bars = _sim_bars(1500, sd_d, sd_n, steps=300, seed=11)
        c = volcones.cones_all(bars)
        e = c["estimators"]
        total = math.sqrt((sd_d ** 2 + sd_n ** 2) * 252) * 100     # 21.3 %
        intraday = sd_d * math.sqrt(252) * 100                       # 19.0 %
        self.assertAlmostEqual(e["cc"]["full"], total, delta=0.05 * total)
        self.assertAlmostEqual(e["yz"]["full"], total, delta=0.05 * total)
        for est in ("parkinson", "gk", "rs"):   # intraday only, biased down a little by the sampled high/low
            self.assertLess(e[est]["full"], e["cc"]["full"], est)
            self.assertAlmostEqual(e[est]["full"], intraday, delta=0.07 * intraday, msg=est)
        # efficiency: YZ's 21-day values scatter less than close-to-close's around the same level
        cc21 = [x for x in e["cc"]["series"]["21"] if x is not None]
        yz21 = [x for x in e["yz"]["series"]["21"] if x is not None]
        self.assertLess(statistics.stdev(yz21), statistics.stdev(cc21))

    def test_rogers_satchell_is_drift_robust(self):
        # same shocks with and without a strong intraday trend (2 σ per session)
        flat = volcones.cones_all(_sim_bars(600, 0.01, 0.0, drift=0.0, steps=300, seed=5))["estimators"]
        trend = volcones.cones_all(_sim_bars(600, 0.01, 0.0, drift=0.02, steps=300, seed=5))["estimators"]
        self.assertAlmostEqual(trend["rs"]["full"], flat["rs"]["full"], delta=0.03 * flat["rs"]["full"])
        self.assertGreater(trend["parkinson"]["full"], 1.4 * flat["parkinson"]["full"])   # range inflated by the trend
        self.assertGreater(trend["gk"]["full"], 1.1 * flat["gk"]["full"])

    def test_bar_hygiene(self):
        bars = list(self.BARS) + [("2026-01-09", 102.0, None, 100.0, 101.0), ("2026-01-12", 101.0, 100.0, 99.0, 100.5)]
        t = volcones.ohlc_terms(bars)
        self.assertEqual(t["invalid"], 1)
        self.assertEqual(t["repaired"], 1)                       # high 100 < open 101: clipped to 101
        self.assertFalse(t["valid"][4])
        self.assertAlmostEqual(t["hl2"][5], math.log(101 / 99) ** 2)
        flat = [(d, c, c, c, c) for d, *_, c in bars[:5]]
        self.assertFalse(volcones.ohlc_terms(flat)["has_range"])
        # windows need ≥ 80 % valid sessions
        bars = _sim_bars(80, 0.01, 0.005, steps=20)
        holes = [(d, o, None if 30 <= i < 36 else h, l, c) for i, (d, o, h, l, c) in enumerate(bars)]
        rv = volcones.rolling_range(volcones.ohlc_terms(holes), "parkinson", 10)
        self.assertIsNone(rv[36])           # window 27..36 (returns) has 6 holes → 4 valid of 10
        self.assertIsNotNone(rv[60])

    def test_hodges_tompkins_uses_overlapping_window_count(self):
        # m = 1 / (1 − 21/100 + (21² − 1)/(3·100²)) = 1 / 0.8046667 → √m = 1.1147873
        self.assertAlmostEqual(volcones.ht_factor(21, 100), 1.1147873, places=6)
        self.assertIsNone(volcones.ht_factor(300, 100))
        cl = _prices(800, 0.01, seed=2)
        ds = sorted(cl)
        c = volcones.cone(ds, [cl[d] for d in ds])
        row = next(r for r in c["windows"] if r["window"] == 63)
        self.assertEqual(row["n"], 799 - 63 + 1)               # T − h + 1 overlapping windows, not len(series)
        adj = volcones.apply_ht(row)
        f = volcones.ht_factor(63, 799 - 63 + 1)
        self.assertAlmostEqual(adj["p50"], row["p50"] * f)
        self.assertAlmostEqual(adj["now"], row["now"] * f)
        self.assertEqual(adj["percentile"], row["percentile"])
        self.assertTrue(adj["ht_reliable"])
        self.assertFalse(volcones.apply_ht({**row, "window": 252, "n": 400})["ht_reliable"])

    def test_adjustment_and_large_moves(self):
        # proceeds: adj_close = close × 0.9 before the ex-date → O/H/L scaled alike, intrabar ratios unchanged
        raw = [{"date": "2026-02-02", "open": 10.0, "high": 10.5, "low": 9.8, "close": 10.2, "adj_close": 9.18},
               {"date": "2026-02-03", "open": 9.3, "high": 9.6, "low": 9.1, "close": 9.4, "adj_close": 9.4}]
        with mock.patch("personalbb_worker.app.h_prices", return_value={"bars": raw, "sources": ["test"]}):
            bars, src = volcones.ohlc_bars("XPTO3")
        self.assertEqual(src, "test")
        self.assertAlmostEqual(bars[0][1], 9.0)
        self.assertAlmostEqual(bars[0][2] / bars[0][3], 10.5 / 9.8)
        t = volcones.ohlc_terms(bars)
        self.assertAlmostEqual(t["o"][0], math.log(9.3 / 9.18))   # overnight against the ADJUSTED previous close
        # an unadjusted 2:1 split (mixed basis) is flagged
        ds = _bdays(date(2025, 1, 1), 3)
        self.assertEqual([m["date"] for m in volcones.large_moves(ds[1:], [0.01, math.log(0.5)])], [ds[2]])

    def test_handler_estimator_pick_and_fallback(self):
        bars = _sim_bars(700, 0.012, 0.006, steps=30, seed=21, start=date.today() - timedelta(days=1000))
        with mock.patch.object(volcones, "ohlc_bars", return_value=(bars, "test")), \
                mock.patch.object(volcones, "implied_points", return_value=([], ["sem IV"])):
            volcones._cache.clear()
            yz = volcones.h_vcon({"years": "3", "est": "yz", "ht": "1", "rv": "63"}, "XPTO3")
            cc = volcones.h_vcon({"years": "3", "ht": "1"}, "XPTO3")
            with self.assertRaises(ValueError):
                volcones.h_vcon({"est": "bogus"}, "XPTO3")
        self.assertEqual(yz["est"], "yz")
        self.assertFalse(yz["ht"])                      # HT is close-to-close only
        self.assertTrue(yz["notes"])
        self.assertTrue(yz["cached"] is False and cc["cached"] is True)
        self.assertEqual([c["est"] for c in yz["compare"]], list(volcones.ESTIMATORS))
        self.assertEqual(yz["compare_window"], 63)
        self.assertEqual(set(yz["compare_series"]), set(volcones.ESTIMATORS))
        self.assertTrue(cc["ht"])
        self.assertIn("ht", cc["windows"][0])
        flat = [(d, c, c, c, c) for d, *_, c in bars]
        with mock.patch.object(volcones, "ohlc_bars", return_value=(flat, "test")), \
                mock.patch.object(volcones, "implied_points", return_value=([], [])):
            volcones._cache.clear()
            out = volcones.h_vcon({"years": "3", "est": "gk"}, "MACRO")
        self.assertEqual(out["est"], "cc")
        self.assertEqual(out["est_requested"], "gk")
        self.assertIn("indisponível", out["notes"][0]["pt"])
        self.assertEqual(set(out["compare_series"]), {"cc"})


if __name__ == "__main__":
    unittest.main()
