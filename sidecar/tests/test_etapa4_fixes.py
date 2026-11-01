"""Regression tests for the Etapa 4 review fixes (offline: synthetic series, mocked sources)."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import math
import random
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import anomalies as A
from personalbb_worker import drawsignal as D
from personalbb_worker import flow
from personalbb_worker import inflation as I
from personalbb_worker import risk
from personalbb_worker import usdmon as U
from personalbb_worker.stats import aligned_returns, corr_matrix, regress


def weekdays(start: date, end: date) -> list[str]:
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


class UsdFlowTest(unittest.TestCase):
    def test_12m_is_a_true_365_day_sum(self):
        # 1.0 per weekday up to Friday 2026-11-06: the calendar-month rolling sum (Dec-2025 … Nov 1–6) covers ~11.2
        # months; the headline must be the 365-day sum, like FLOW's last12m
        pts = [(d, 1.0) for d in weekdays(date(2024, 1, 1), date(2026, 11, 6))]
        roll = U.rolling_sum(U.aggregate(pts, "M"))
        self.assertEqual(roll[-1], ("2026-11", 245.0))
        self.assertEqual(U.trailing_sum(pts, 365), 261.0)
        data = {c: (pts, {"ingested_at": None}) for c, *_ in U.FLOW}
        f = U.flow_block(data, date(2024, 1, 1))
        self.assertEqual(f["sum12m"]["total"]["value"], 261.0)
        self.assertEqual(f["sum12m"]["total"]["to"], "2026-11-06")
        self.assertEqual(f["sum12m"]["total"]["history"][-1], ["2026-11", 245.0])   # chart history unchanged

    def test_window_not_covered_gives_none(self):
        pts = [(d, 1.0) for d in weekdays(date(2026, 3, 2), date(2026, 11, 6))]
        self.assertIsNone(U.trailing_sum(pts, 365, cut=date(2026, 3, 2)))

    def test_partial_first_month_and_week_dropped(self):
        pts = [(d, 1.0) for d in weekdays(date(2020, 11, 16), date(2022, 3, 4))]
        data = {c: (pts, {"ingested_at": None}) for c, *_ in U.FLOW}
        f = U.flow_block(data, date(2020, 11, 16))
        self.assertEqual(f["monthly"]["total"][0][0], "2020-12")          # Nov-2020 held only half a month
        self.assertEqual(f["sum12m"]["total"]["history"][0][0], "2021-11")
        self.assertEqual(f["weekly"]["total"][0][0], "2020-11-20")       # 16 Nov is a Monday: that week is whole
        f2 = U.flow_block(data, date(2020, 11, 17))                       # Tuesday cut: that week goes too
        self.assertEqual(f2["weekly"]["total"][0][0], "2020-11-27")
        self.assertEqual(U.full_start(date(2020, 12, 1), "M"), "2020-12-01")
        self.assertEqual(U.full_start(date(2020, 12, 2), "M"), "2021-01-01")

    def test_flow_full_periods(self):
        obs = [(d, 1.0) for d in weekdays(date(2020, 11, 16), date(2021, 2, 26))]
        w, m = flow.full_periods(obs, date(2020, 11, 16))
        self.assertEqual(flow.resample(m, "M")[0][0], "2020-12")
        self.assertEqual(w[0][0], "2020-11-16")
        _, m1 = flow.full_periods(obs, date(2020, 11, 1))
        self.assertEqual(flow.resample(m1, "M")[0][0], "2020-11")       # cut on the 1st: the month is whole


class InflationWeightsTest(unittest.TestCase):
    def _months(self, n):
        out, y, m = [], 2018, 1
        for _ in range(n):
            out.append(f"{y:04d}-{m:02d}-01")
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        return out

    def _build(self, weights):
        ms = self._months(40)
        ok = lambda code, years: {"obs": [{"date": d, "value": 0.3} for d in ms], "ingested_at": None, "stale": False, "error": None}
        with mock.patch.object(I.bcb, "series", ok), mock.patch.object(I.fred, "series", ok), \
                mock.patch.object(I, "_weights", return_value=weights) as w:
            d = I.build(12)
        return d, w, ms[-1][:7]

    def test_weights_of_another_month_are_not_used(self):
        last = self._months(40)[-1][:7]
        d, w, _ = self._build({"weights": {g[1]: 10.0 for g in I.GROUPS}, "period": I.prev_ym(last), "stale": False})
        w.assert_called_once_with(last)
        self.assertTrue(all(g["contrib"] is None and g["weight"] is None for g in d["groups"]))
        self.assertIsNone(d["weights_period"])
        self.assertTrue(any("ainda não disponíveis" in n["pt"] and last in n["en"] for n in d["notes"]))

    def test_weights_of_the_same_month(self):
        last = self._months(40)[-1][:7]
        d, _, _ = self._build({"weights": {g[1]: 10.0 for g in I.GROUPS}, "period": last, "stale": False})
        self.assertEqual(d["weights_period"], last)
        self.assertAlmostEqual(d["groups"][0]["contrib"], 10.0 * 0.3 / 100)

    def test_url_per_period(self):
        with mock.patch.object(I, "get_json", return_value=[{"V": "Valor"}]) as gj:
            with self.assertRaises(I.SourceError):
                I._weights("2026-10")        # SIDRA answers only the header row before the release
        self.assertIn("/p/202610/", gj.call_args[0][0])


class DrawFixTest(unittest.TestCase):
    def test_is_br(self):
        for t in ("^GSPC", "^IXIC", "^DJI"):
            self.assertFalse(D._is_br(t), t)
        for t in ("^BVSP", "^IFIX", "IBOV", "PETR4"):
            self.assertTrue(D._is_br(t), t)

    def test_eval_only_on_core_dates(self):
        n = 700
        ds = weekdays(date(2018, 1, 1), date(2021, 12, 31))[:n]
        rng = random.Random(9)
        cs, p = [100.0], 100.0
        for _ in range(n - 1):
            p *= math.exp(rng.gauss(0.0003, 0.012))
            cs.append(p)
        garch = {"dates": ds[1:], "vol": [20 + 10 * math.sin(i / 40) for i in range(n - 1)], "now": 25.0,
                 "as_of": ds[-1], "percentile": 60.0, "source": "test"}
        hmm = ([0.9 if i % 50 < 10 else 0.05 for i in range(n - 1)], {"current": "alta"})
        out = D.build("X", ds, cs, garch, hmm, "sem chave", None, horizon=20, dd=5.0)
        ch = out["components_history"]
        core = [i for i in range(n) if all(ch[k][i] is not None for k in ("vol", "hmm", "momentum"))]
        with_fdd = [i for i in core if out["history"][i][3] is not None]
        self.assertEqual(out["eval"]["n"], len(with_fdd))
        self.assertEqual(out["eval_start"], ds[core[0]])
        self.assertLess(out["first_score"], out["eval_start"])        # the HMM-only start is not evaluated
        self.assertEqual(out["eval_core"], ["vol", "hmm", "momentum"])


class AnomProvisionalTest(unittest.TestCase):
    def bars(self, last_date: str, ingested=None, n=90):
        ds = weekdays(date(2026, 1, 5), date(2026, 12, 31))[:n - 1] + [last_date]
        out = []
        for i, d in enumerate(ds):
            out.append({"date": d, "open": 10.0, "close": 10.0 * (1.001 ** (i % 7)), "volume": 6e6 if i == n - 1 else 1e6,
                        "ingested_at": ingested})
        return out

    def test_intraday_bar_gets_no_volume_flag(self):
        today = datetime.now(timezone(timedelta(hours=-3))).date().isoformat()
        rows = A.scan(["LIVE3"], lambda t: {"security": {"ticker": t}, "bars": self.bars(today), "sources": ["brapi"]})
        r = rows[0]
        self.assertTrue(r["provisional"])
        self.assertGreater(r["relvol"], 2)
        f = A.flag(r, A.DEFAULTS)
        self.assertNotIn("volume", f["flags"])
        self.assertLess(f["score"], 0.03)                              # relvol left out of the rank magnitude

    def test_closed_bar_keeps_volume_flag(self):
        rows = A.scan(["OLD3"], lambda t: {"security": {"ticker": t}, "bars": self.bars("2026-05-04"), "sources": ["brapi"]})
        self.assertFalse(rows[0]["provisional"])
        self.assertIn("volume", A.flag(rows[0], A.DEFAULTS)["flags"])


class RiskSpanTest(unittest.TestCase):
    def test_span_sigma(self):
        own = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08"]
        by = {d: 0.01 for d in own}
        s, m = risk.span_sigma(own, by, "2026-01-05", "2026-01-07")   # the other market was closed on 01-06
        self.assertEqual(m, 2)
        self.assertAlmostEqual(s, 0.01 * math.sqrt(2))
        s1, m1 = risk.span_sigma(own, by, "2026-01-07", "2026-01-08")
        self.assertEqual((m1, round(s1, 12)), (1, 0.01))
        self.assertEqual(risk.span_sigma(own, by, "2026-02-01", "2026-02-02"), (0.0, 0))

    def test_gap_returns_standardised_by_spanned_sessions(self):
        days = weekdays(date(2025, 1, 6), date(2026, 6, 30))
        rng = random.Random(4)
        br = {d: 0.0 for d in days if d[5:] not in ("03-04", "04-21", "06-19")}       # B3-only holidays
        us = {d: 0.0 for d in days if d[5:] not in ("07-04", "01-20")}
        pa = pb = 100.0
        for d in days:
            pa *= 1 + rng.gauss(0, 0.01)
            pb *= 1 + rng.gauss(0, 0.01)
            if d in br:
                br[d] = pa
            if d in us:
                us[d] = pb
        closes = {"AAAA3": br, "SPY.US": us}
        since = days[-260]
        res = risk.analyse([{"ticker": "AAAA3", "qty": 10, "currency": "BRL"}, {"ticker": "SPY.US", "qty": 10, "currency": "BRL"}],
                           closes, None, 0.95, 1, since)
        seen = []

        def sig(t, c):
            ds = sorted(c)
            return {"by_date": {d: 0.01 for d in ds[1:]}, "next": 0.01, "mu": 0.0, "persistence": 0.9, "method": "qmle", "n": len(ds)}
        real = risk.span_sigma
        with mock.patch.object(risk, "span_sigma", side_effect=lambda *a: seen.append(real(*a)) or seen[-1]):
            g = risk.garch_var(res, closes, since, sigmas_fn=sig)
        self.assertIn(2, {m for _, m in seen})                            # a US return spanning a B3 holiday
        self.assertTrue(all(m >= 1 for _, m in seen))
        self.assertEqual(g["n_obs"], len(seen) // 2)


class CorrIntervalsTest(unittest.TestCase):
    def test_pairs_use_common_closes(self):
        days = weekdays(date(2025, 1, 6), date(2026, 6, 30))
        rng = random.Random(11)
        a, b, pa, pb = {}, {}, 100.0, 100.0
        for i, d in enumerate(days):
            x = rng.gauss(0, 0.01)
            pa *= 1 + x
            pb *= 1 + x + rng.gauss(0, 0.002)
            a[d] = pa
            if i % 9 != 4:      # B misses every 9th session (another market's holiday)
                b[d] = pb
        m = corr_matrix({"A": a, "B": b}, "D", "2000-01-01")
        xy = aligned_returns(a, b, "D", "2000-01-01")
        self.assertAlmostEqual(m["matrix"][0][1], regress(xy, 252)["corr"], places=12)
        self.assertEqual(m["obs"][0][1], len(xy))
        self.assertEqual(m["matrix"][1][0], m["matrix"][0][1])
        self.assertGreater(m["matrix"][0][1], 0.97)                         # same intervals: the common shock shows
        self.assertEqual(m["matrix"][0][0], 1.0)


if __name__ == "__main__":
    unittest.main()
