"""FCTR: tercile legs, quality (ROE) and cap-weighted market in the factor panel, stats/correlations, regressor
choice, loadings that recover known betas, and the handler end to end with a security (offline, FACT's fixtures)."""

from _isolation import TMP as _TMP  # noqa: F401

import random
import unittest
from unittest import mock

from personalbb_worker import brfactors as B
from personalbb_worker import factors as F
from personalbb_worker import quantdata, store
from test_factors import _offline, _reset_pit, _universe_data


def _pts(rets_next: dict[str, float], extra=None):
    """Two-month points: every stock flat in Jan, the given return in Feb."""
    pts = {}
    for t, r in rets_next.items():
        pts[t] = {"2024-01": {"tr": 1.0, "close": 1.0, "date": "2024-01-31", "n": 200, "vol": 0.2},
                  "2024-02": {"tr": 1.0 + r, "close": 1.0, "date": "2024-02-29", "n": 200, "vol": 0.2}}
    return pts


class PureTest(unittest.TestCase):
    def test_terciles_vs_30pct(self):
        sig = {f"S{i}": float(i) for i in range(30)}
        ret = {f"S{i}": i / 100 for i in range(30)}
        t30, _ = F.long_short(sig, ret, True)               # 9 vs 9: mean(21..29) − mean(0..8) = 0.21
        t3, _ = F.long_short(sig, ret, True, 1 / 3)          # 10 vs 10: mean(20..29) − mean(0..9) = 0.20
        self.assertAlmostEqual(t30, 0.21)
        self.assertAlmostEqual(t3, 0.20)

    def test_quality_and_cap_weighted(self):
        months = ["2024-01", "2024-02"]
        rets = {f"S{i}": (0.02 if i >= 20 else 0.0) for i in range(30)}
        pts = _pts(rets)
        # ROE = ep / bp: high for S20..S29 (who then earn 2%); positive book for all
        fund = {t: {"2024-01": {"mcap": 1e9 * (1 + i), "bp": 0.5, "ep": 0.5 * (0.30 if i >= 20 else 0.05)}}
                for i, t in enumerate(sorted(rets, key=lambda x: int(x[1:])))}
        row = F.factor_returns(pts, {}, {}, months, fund, frac=1 / 3)[0]
        self.assertAlmostEqual(row["QUAL"], 0.02)            # high ROE minus low ROE
        self.assertEqual(row["n_QUAL"], 30)
        w = {t: fund[t]["2024-01"]["mcap"] for t in rets}
        cw = sum(w[t] * rets[t] for t in rets) / sum(w.values())
        self.assertAlmostEqual(row["CW"], cw)
        # negative book: no ROE for that stock
        fund["S0"]["2024-01"]["bp"] = -0.1
        self.assertEqual(F.factor_returns(pts, {}, {}, months, fund)[0]["n_QUAL"], 29)

    def test_stats_cum_and_drawdown(self):
        rows = [{"month": f"2020-{m:02d}", "date": f"2020-{m:02d}-28", "MKT": x, "MOM": None} for m, x in
                zip(range(1, 7), [0.1, -0.2, 0.05, 0.0, 0.1, -0.05])]
        cum, dd = B.cumulative(rows)
        self.assertAlmostEqual(cum["MKT"][1], 1.1 * 0.8)
        self.assertAlmostEqual(dd["MKT"][1], 0.8 - 1)
        self.assertEqual(cum["WML"], [None] * 6)
        st = {s["id"]: s for s in B.stats(rows)}
        self.assertEqual(st["MKT"]["n"], 6)
        self.assertIsNotNone(st["MKT"]["p"])
        self.assertTrue(0 < st["MKT"]["p"] <= 1)
        self.assertIsNone(st["WML"]["mean"])

    def test_loadings_recover_betas_and_drop_short_factor(self):
        rng = random.Random(5)
        rows, y = [], {}
        for k in range(80):
            m = F.month_add("2015-01", k)
            r = {"month": m, "MKT": rng.gauss(0.005, 0.05), "SMB": rng.gauss(0, 0.03), "VALUE": rng.gauss(0, 0.03),
                 "MOM": rng.gauss(0, 0.04), "LOWVOL": rng.gauss(0, 0.03), "QUAL": rng.gauss(0, 0.02) if k > 70 else None}
            rows.append(r)
            y[m] = 0.001 + 1.2 * r["MKT"] + 0.5 * r["SMB"] - 0.3 * r["MOM"] + rng.gauss(0, 0.002)
        regs, dropped = B.choose_regressors(y, rows, ["MKT", "SMB", "HML", "WML", "LOWVOL", "QUAL"])
        self.assertEqual(dropped, ["QUAL"])                  # only 9 months of quality: dropped
        lo = B.loadings(y, rows, regs)
        c = {x["factor"]: x for x in lo["coef"]}
        self.assertAlmostEqual(c["MKT"]["beta"], 1.2, delta=0.02)
        self.assertAlmostEqual(c["SMB"]["beta"], 0.5, delta=0.03)
        self.assertAlmostEqual(c["WML"]["beta"], -0.3, delta=0.03)
        self.assertAlmostEqual(c["ALPHA"]["beta"], 0.012, delta=0.005)    # annualised
        self.assertLess(c["MKT"]["p"], 1e-6)
        self.assertGreater(lo["r2"], 0.95)
        self.assertEqual(len(lo["rolling"]), 80 - B.ROLL + 1)
        self.assertEqual(lo["rolling"][-1]["month"], rows[-1]["month"])
        short = B.loadings({m: v for m, v in list(y.items())[:10]}, rows, ["MKT"])
        self.assertIn("reason", short)


class HandlerTest(unittest.TestCase):
    def setUp(self):
        _reset_pit()
        store.db().execute("DELETE FROM kv WHERE k LIKE 'fact:%'")
        store.db().commit()

    def test_fctr_end_to_end_with_security(self):
        dates, data, uni, bvsp = _universe_data()
        hold = {"weights": {}, "values": {}, "excluded": [], "errors": {}}
        patches = _offline(data, uni, bvsp, dates, hold)
        for p in patches:
            p.start()
        try:
            r = B.h_fctr({"n": "45", "window": "5Y", "ticker": "S403"})
            fact = F.h_fact({"n": "45", "window": "5Y"})     # same cached panel, FACT's 30% legs
            self.assertEqual(quantdata.universe.call_count, 1)
            r30 = B.h_fctr({"n": "45", "window": "5Y", "split": "30"})
        finally:
            for p in patches:
                p.stop()
        self.assertEqual(r["split"], "T3")
        self.assertEqual(r["factors"], ["MKT", "MKTCW", "SMB", "HML", "EP", "WML", "LOWVOL", "QUAL"])
        st = {s["id"]: s for s in r["stats"]}
        self.assertGreater(st["WML"]["ann"], 0)               # persistent drifts → winners keep winning
        self.assertEqual(st["HML"]["n"], 0)                   # no CVM data offline: no value or quality
        self.assertEqual(st["QUAL"]["n"], 0)
        self.assertGreater(st["MKTCW"]["n"], 12)
        self.assertEqual(len(r["cum"]["WML"]), r["months"])
        self.assertEqual(len(r["corr"]), 8)
        self.assertAlmostEqual(r["corr"][0][0], 1.0)
        # FACT and FCTR(split=30) share the panel: identical momentum series
        wml30 = [x for x in r30["returns"]["WML"] if x is not None]
        mom = [row["MOM"] for row in fact["rows"] if row.get("MOM") is not None]
        self.assertEqual(wml30, mom)
        self.assertNotEqual(r["returns"]["WML"], r30["returns"]["WML"])
        lo = r["loadings"]
        self.assertNotIn("error", lo)
        self.assertEqual(lo["ticker"], "S403")
        self.assertIn("HML", lo["dropped"])
        self.assertIn("QUAL", lo["dropped"])
        self.assertEqual(lo["regressors"][0], "MKT")
        self.assertGreaterEqual(lo["n_months"], B.MIN_MONTHS)
        self.assertTrue(any("sobrevivência" in x["pt"] for x in r["limits"]))

    def test_bad_params(self):
        for q in ({"window": "3Y"}, {"mode": "X"}, {"split": "Q5"}, {"mkt": "SPX"}, {"value": "PE"}):
            with self.assertRaises(ValueError):
                B.h_fctr(q)

    def test_unknown_ticker_does_not_sink_panel(self):
        dates, data, uni, bvsp = _universe_data()
        hold = {"weights": {}, "values": {}, "excluded": [], "errors": {}}
        patches = _offline(data, uni, bvsp, dates, hold)
        for p in patches:
            p.start()
        try:
            B.h_fctr({"n": "45", "window": "5Y"})             # panel cached first
            with mock.patch.object(quantdata, "load", return_value=({}, {"ZZZZ3": "sem dados"}, [])):
                r = B.h_fctr({"n": "45", "window": "5Y", "ticker": "zzzz3"})
        finally:
            for p in patches:
                p.stop()
        self.assertEqual(r["loadings"], {"ticker": "ZZZZ3", "error": "sem dados"})
        self.assertGreater(r["months"], 12)


if __name__ == "__main__":
    unittest.main()
