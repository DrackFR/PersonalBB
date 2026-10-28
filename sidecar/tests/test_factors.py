"""FACT: long–short legs, factor signs on constructed data, OLS, month handling and the handler (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import factors as F
from personalbb_worker import quantdata, store


def _bdays(start: date, end: date) -> list[str]:
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


class PureTest(unittest.TestCase):
    def test_month_add(self):
        self.assertEqual(F.month_add("2024-01", -1), "2023-12")
        self.assertEqual(F.month_add("2024-11", 14), "2026-01")
        self.assertEqual(F.month_add("2024-03", -12), "2023-03")

    def test_long_short_legs(self):
        sig = {f"S{i}": float(i) for i in range(30)}
        ret = {f"S{i}": i / 100 for i in range(30)}
        hi, n = F.long_short(sig, ret, True)          # top 9 minus bottom 9
        self.assertEqual(n, 30)
        self.assertAlmostEqual(hi, (sum(range(21, 30)) - sum(range(9))) / 9 / 100)
        lo, _ = F.long_short(sig, ret, False)
        self.assertAlmostEqual(lo, -hi)
        self.assertEqual(F.long_short({"A": 1.0}, {"A": 0.1}, True), (None, 1))

    def test_ols_recovers_exact_betas(self):
        rng = random.Random(1)
        X = [[1.0, rng.gauss(0, 0.05), rng.gauss(0, 0.03)] for _ in range(60)]
        y = [0.002 + 0.9 * r[1] - 0.4 * r[2] for r in X]
        reg = F.ols(y, X)
        for b, ref in zip(reg["beta"], (0.002, 0.9, -0.4)):
            self.assertAlmostEqual(b, ref, places=10)
        self.assertAlmostEqual(reg["r2"], 1.0, places=10)
        y = [v + rng.gauss(0, 0.01) for v in y]
        reg = F.ols(y, X)
        self.assertGreater(reg["t"][1], 5)
        self.assertLess(reg["r2"], 1)

    def test_summary(self):
        s = F.summary([0.01, -0.02, 0.03, 0.0])
        self.assertAlmostEqual(s["ann"], 0.005 * 12)
        self.assertEqual(s["hit"], 0.5)
        self.assertAlmostEqual(s["cum"], 1.01 * 0.98 * 1.03 - 1)


def _universe_data(n=45, months_back=40, seed=3):
    """Stocks whose monthly drift persists (momentum), with volatility ∝ index and size ∝ index."""
    rng = random.Random(seed)
    end = date.today().replace(day=1) - timedelta(days=1)
    dates = _bdays(end - timedelta(days=31 * months_back), date.today())
    data, uni = {}, []
    for k in range(n):
        drift = (k - n / 2) * 0.00004                  # persistent winners/losers → positive MOM
        vol = 0.005 + 0.0004 * k                       # high k = high vol and (below) big
        tr, p = [], 10.0
        for _ in dates:
            p *= 1 + drift + rng.gauss(0, vol)
            tr.append(p)
        t = f"S{k:02d}3"
        data[t] = {"ticker": t, "kind": "br", "currency": "BRL", "dates": dates, "close": tr, "tr": tr, "divs": [],
                   "sources": ["test"], "notes": []}
        uni.append({"ticker": t, "name": t, "market_cap": 1e9 * (k + 1), "traded": 1e7 * (n - k), "sector": None})
    ibov = [100_000 * (1.004 ** (i / 21)) for i in range(len(dates))]
    bvsp = {"ticker": "^BVSP", "kind": "index", "currency": "BRL", "dates": dates, "close": ibov, "tr": ibov, "divs": [],
            "sources": ["test"], "notes": []}
    return dates, data, uni, bvsp


class HandlerTest(unittest.TestCase):
    def test_fact_end_to_end(self):
        dates, data, uni, bvsp = _universe_data()
        store.db().execute("DELETE FROM kv WHERE k LIKE 'fact:%'")
        store.db().commit()
        hold = {"weights": {"S403": 0.6, "S053": 0.4}, "values": {}, "excluded": [], "errors": {}}

        def load(tickers, fx="BRL"):
            return {t: data[t] for t in tickers if t in data}, {}, []
        with mock.patch.object(quantdata, "universe", return_value=uni) as u, \
                mock.patch.object(quantdata, "load", side_effect=load), \
                mock.patch.object(quantdata, "series", return_value=bvsp), \
                mock.patch.object(quantdata, "cdi_rates", return_value={d: 0.0004 for d in dates}), \
                mock.patch.object(quantdata, "ledger_weights", return_value=hold):
            r = F.h_fact({"n": "45", "window": "5Y"})
            again = F.h_fact({"n": "45", "window": "5Y"})
            self.assertEqual(u.call_count, 1)                          # the panel is cached
        self.assertEqual(again["months"], r["months"])
        st = {s["id"]: s for s in r["stats"]}
        self.assertGreater(st["MOM"]["ann"], 0)                       # persistent drifts → winners keep winning
        self.assertLess(st["LOWVOL"]["ann"], 0)                       # here the low-vol stocks are the low-drift ones
        self.assertEqual(r["factors"], ["MKT", "MOM", "LOWVOL", "SMB"])
        self.assertEqual(len(r["cum"]["MOM"]), r["months"])
        self.assertAlmostEqual(r["corr"][0][0], 1.0)
        self.assertIn("HML", "HML " + r["value_note"])
        ex = r["exposures"]
        self.assertGreaterEqual(ex["n_months"], 12)
        self.assertEqual([c["factor"] for c in ex["coef"]], ["ALPHA", "MKT", "MOM", "LOWVOL", "SMB"])
        self.assertIsNotNone(ex["r2"])
        # The first ranked month needs 12 months of history for momentum: MOM starts later than LOWVOL.
        first = {f: next(row["month"] for row in r["rows"] if row.get(f) is not None) for f in ("MOM", "LOWVOL")}
        self.assertGreater(first["MOM"], first["LOWVOL"])

    def test_size_uses_close_ratio_point_in_time(self):
        months = ["2024-01", "2024-02"]
        pts = {f"S{i}": {"2024-01": {"tr": 1.0, "close": 1.0 + i, "n": 200, "vol": 0.2},
                         "2024-02": {"tr": 1.0 + (0.01 if i < 10 else 0.0), "close": 1.0, "n": 200, "vol": 0.2}}
               for i in range(30)}
        # Same market cap today and same close today: size at m = close_m only → S0..S8 smallest.
        rows = F.factor_returns(pts, {t: 1e9 for t in pts}, {t: 1.0 for t in pts}, months)
        self.assertAlmostEqual(rows[0]["SMB"], 0.01)
        self.assertIsNone(rows[0]["MOM"])                              # no 12-month history


if __name__ == "__main__":
    unittest.main()
