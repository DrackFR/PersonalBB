"""ERA (era.py): month helpers, the phase known at each month, per-phase portfolios, the walk-forward back-test (no
look-ahead, it rotates with the cycle) and the assembled payload with the sources stubbed."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import contextlib
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import apidoc, app, era as E

passthrough = mock.patch.object(E, "cached", side_effect=lambda key, ttl, fetch: (fetch(), "2026-11-06T12:00:00+00:00", False))


def mlist(start, n):
    out, m = [], start
    for _ in range(n):
        out.append(m)
        m = E._next_month(m)
    return out


class Era(unittest.TestCase):
    def test_month_helpers(self):
        self.assertEqual(E._next_month("2025-12"), "2026-01")
        self.assertEqual(E._next_month("2026-01", -2), "2025-11")
        me = E.month_ends(["2026-01-05", "2026-01-30", "2026-02-27", "2026-04-30"], [10, 11, 12.1, 13])
        self.assertEqual(me, {"2026-01": 11, "2026-02": 12.1, "2026-04": 13})
        r = E.monthly_returns(me)
        self.assertAlmostEqual(r["2026-02"], 0.1)
        self.assertNotIn("2026-04", r)                 # March is missing: no return across the gap
        self.assertEqual(E.known_phase({"2026-01": "expansion"}, "2026-03"), "expansion")
        self.assertIsNone(E.known_phase({"2026-01": "expansion"}, "2026-02"))

    def test_portfolios_sum_to_one_under_the_cap(self):
        import random
        rnd = random.Random(1)
        cols = [[rnd.gauss(0.01 * (i + 1), 0.04) for _ in range(60)] for i in range(4)]
        ps = E.portfolios(["A", "B", "C", "D"], cols, 0.05, 0.4)
        for k in ("MAXSHARPE", "MINVAR", "RP", "EW"):
            w = ps[k]["weights"]
            self.assertAlmostEqual(sum(w.values()), 1.0, places=6)
            if k != "RP":
                self.assertLessEqual(max(w.values()), 0.4 + 1e-6)

    def test_portfolios_risk_parity_not_converging_is_omitted(self):
        import random
        from personalbb_worker import optimiser as O
        rnd = random.Random(1)
        cols = [[rnd.gauss(0.01 * (i + 1), 0.04) + 0.02 * (i % 2) * rnd.gauss(0, 1) for _ in range(60)] for i in range(4)]
        ok = E.portfolios(["A", "B", "C", "D"], cols, 0.05, 0.4)
        notes: list[str] = []
        with mock.patch.object(O, "RP_MAX_ITER", 1):
            bad = E.portfolios(["A", "B", "C", "D"], cols, 0.05, 0.4, "LW", notes, "fase expansion")
        self.assertEqual(list(bad), ["MAXSHARPE", "MINVAR", "RP", "EW"])
        self.assertIsNone(bad["RP"]["weights"])                       # no stand-in under the RP name
        self.assertIsNone(bad["RP"]["sharpe"])
        self.assertIn("risk parity did not converge", bad["RP"]["error"])
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].startswith("fase expansion: paridade de risco omitida — paridade de risco não convergiu"))
        for k in ("MAXSHARPE", "MINVAR", "EW"):
            self.assertEqual(bad[k], ok[k])
        self.assertNotIn("error", ok["RP"])
        with mock.patch.object(O, "risk_parity", side_effect=ZeroDivisionError("bug")):
            with self.assertRaises(ZeroDivisionError):
                E.portfolios(["A", "B", "C", "D"], cols, 0.05, 0.4)

    def _world(self, n=96):
        months = mlist("2017-01", n)
        phases = {}
        for i, m in enumerate(mlist("2016-11", n + 2)):     # blocks of 6 months: expansion, recession, …
            phases[m] = "expansion" if (i // 6) % 2 == 0 else "recession"
        import random
        rnd = random.Random(7)
        R = {"EQ": [], "GOLD": []}
        for m in months:
            ph = E.known_phase(phases, m)
            R["EQ"].append((0.03 if ph == "expansion" else -0.03) + rnd.gauss(0, 0.01))
            R["GOLD"].append((-0.01 if ph == "expansion" else 0.02) + rnd.gauss(0, 0.01))
        return months, phases, R, [0.005] * n

    def test_walk_forward_uses_the_phase_and_no_future(self):
        months, phases, R, cdi = self._world()
        bt = E.walk_forward(months, R, cdi, phases, ["EQ", "GOLD"], 1.0, "SAMPLE", cost_bps=0)
        self.assertGreater(bt["stats"]["era"]["total"], bt["stats"]["static"]["total"])   # it rotates with the cycle
        self.assertEqual(len(bt["curves"]["era"]), len(months) - E.ERA_WARMUP)
        # changing the last month's returns cannot change any earlier month's result (no look-ahead)
        R2 = {k: v[:-1] + [v[-1] * 5] for k, v in R.items()}
        bt2 = E.walk_forward(months, R2, cdi, phases, ["EQ", "GOLD"], 1.0, "SAMPLE", cost_bps=0)
        self.assertEqual(bt["curves"]["era"][:-1], bt2["curves"]["era"][:-1])

    def _h_era(self, *patches):
        months, phases, R, _ = self._world(110)
        # daily-ish series: one point on the 28th of each month, plus the current (partial) month
        def series(t):
            v, ds, tr = 100.0, [], []
            for i, m in enumerate(months):
                v *= 1 + R["EQ" if t == "BOVA11" else "GOLD"][i]
                ds.append(f"{m}-28"); tr.append(v)
            return {"dates": ds + [date.today().isoformat()], "tr": tr + [v * 1.5], "name": t}
        data = {t: series(t) for t in ("BOVA11", "GOLD.CMD")}
        rates = {f"{m}-15": 0.0004 for m in mlist("2016-11", 140)}
        with passthrough, mock.patch.object(E, "cycle_history", return_value=(phases, {"series": "FRED:X", "source": "s"})),                 mock.patch("personalbb_worker.quantdata.load", return_value=(data, {"SHORT3": "sem dados"}, [])),                 mock.patch("personalbb_worker.quantdata.cdi_rates", return_value=rates), contextlib.ExitStack() as st:
            for p in patches:
                st.enter_context(p)
            return E.h_era({"tickers": "BOVA11,GOLD.CMD,SHORT3", "max": "100", "cov": "SAMPLE"})

    def test_h_era_payload(self):
        d = self._h_era()
        self.assertEqual([a["ticker"] for a in d["assets"]], ["BOVA11", "GOLD.CMD"])
        self.assertIn("SHORT3", d["excluded"])
        self.assertLess(d["until"], date.today().isoformat()[:7])        # the month in progress is left out
        self.assertIn(d["recommended"]["phase"], E.PHASE_ORDER)
        self.assertEqual(set(d["by_phase"]), set(E.PHASE_ORDER))
        self.assertIsNone(d["by_phase"]["recovery"]["portfolios"])       # a phase never seen: no portfolio, not zeros
        self.assertEqual(d["by_phase"]["recovery"]["n"], 0)
        self.assertFalse(any("paridade de risco" in n for n in d["notes"]))

    def test_h_era_risk_parity_not_converging(self):
        # RP is a display column in ERA: the payload still builds, RP carries the reason, the notes say where.
        ok = self._h_era()
        fail = ArithmeticError("paridade de risco não convergiu (1 iterações) / risk parity did not converge (1 sweeps)")
        d = self._h_era(mock.patch("personalbb_worker.optimiser.risk_parity", side_effect=fail))
        seen = [ph for ph in E.PHASE_ORDER if d["by_phase"][ph]["portfolios"]]
        self.assertTrue(seen)
        for ph in seen:
            self.assertIsNone(d["by_phase"][ph]["portfolios"]["RP"]["weights"])
            self.assertEqual(d["by_phase"][ph]["portfolios"]["RP"]["error"], str(fail))
            self.assertIn(f"fase {ph}: paridade de risco omitida — {fail}", d["notes"])
            self.assertEqual(d["by_phase"][ph]["portfolios"]["MAXSHARPE"], ok["by_phase"][ph]["portfolios"]["MAXSHARPE"])
        self.assertIn(f"todos os meses: paridade de risco omitida — {fail}", d["notes"])
        self.assertIsNone(d["all_months"]["RP"]["weights"])
        self.assertEqual(d["recommended"], ok["recommended"])
        self.assertEqual(d["backtest"], ok["backtest"])

    def test_h_era_validation(self):
        with self.assertRaises(ValueError):
            E.h_era({"country": "XXX"})
        with self.assertRaises(ValueError):
            E.h_era({"cov": "nope"})
        with self.assertRaises(ValueError):
            E.h_era({"tickers": ",".join(f"T{i}" for i in range(20))})


class Wiring(unittest.TestCase):
    def test_route_documented_and_mounted(self):
        self.assertEqual(apidoc.audit([E]), [])
        self.assertIn(r"^/api/era$", {p for p, _ in app.ROUTES_GET})


if __name__ == "__main__":
    unittest.main()
