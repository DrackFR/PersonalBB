"""BTST: cost model, simulation, schedule, metrics, no look-ahead in optimised and screen weights, handler (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import backtest as B
from personalbb_worker import pitshares, quantdata

TODAY = date(2026, 11, 9)   # the handler's clock in these tests (h_btst dates the period from date.today())


def _clock(today: date = TODAY):
    """Pin backtest.date.today() so the handler tests do not depend on the day they run."""
    class _Date(date):
        @classmethod
        def today(cls):
            return cls(today.year, today.month, today.day)
    return mock.patch.object(B, "date", _Date)


def _bdays(start: date, n: int) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _series(ticker, dates, rets, p0=10.0, divs=None):
    tr, p = [p0], p0
    for r in rets:
        p *= 1 + r
        tr.append(p)
    return {"ticker": ticker, "kind": "br", "currency": "BRL", "dates": list(dates), "close": list(tr), "tr": tr,
            "divs": divs or [], "sources": ["test"], "notes": []}


class EngineTest(unittest.TestCase):
    def test_trade_cost_fixed_point(self):
        post, traded = B.trade(100.0, {}, {"A": 1.0}, 10)          # buy everything from cash at 10 bps
        self.assertAlmostEqual(post, 100 / 1.001, places=10)
        self.assertAlmostEqual(traded, post, places=10)
        post, traded = B.trade(100.0, {"A": 60.0, "B": 40.0}, {"A": 0.5, "B": 0.5}, 0)
        self.assertEqual((post, traded), (100.0, 20.0))

    def test_schedule_month_ends(self):
        dates = ["2024-01-30", "2024-01-31", "2024-02-01", "2024-02-29", "2024-03-01", "2024-03-28", "2024-04-01"]
        self.assertEqual(B.schedule(dates, 0, "M"), [0, 1, 3, 5])
        self.assertEqual(B.schedule(dates, 0, "Q"), [0, 5])
        self.assertEqual(B.period_key("2024-11-05", "Q"), "2024Q3")

    def test_simulate_rebalanced_two_assets(self):
        # A doubles on day 1, B flat; monthly rebalance back to 50/50 on day 2 with no costs.
        dates = ["2024-01-30", "2024-01-31", "2024-02-01", "2024-02-02"]
        px = {"A": [1.0, 2.0, 2.0, 4.0], "B": [1.0, 1.0, 1.0, 1.0]}
        sim = B.simulate(dates, px, {0: {"A": 0.5, "B": 0.5}, 1: {"A": 0.5, "B": 0.5}}, 0, 100.0)
        self.assertEqual(sim["values"][:2], [100.0, 150.0])
        self.assertAlmostEqual(sim["values"][3], 75 * 2 + 75)          # rebalanced at 150: A doubles again
        self.assertAlmostEqual(sim["log"][1]["turnover"], (2 / 3 - 0.5))
        sim = B.simulate(dates, px, {0: {"A": 0.5, "B": 0.5}}, 0, 100.0)  # buy and hold
        self.assertAlmostEqual(sim["values"][3], 200 + 50)
        self.assertEqual(sim["log"][0]["turnover"], 1.0)              # initial purchase: cash → stocks

    def test_metrics(self):
        dates = _bdays(date(2020, 1, 1), 300)
        span = (date.fromisoformat(dates[-1]) - date(2020, 1, 1)).days
        values = [100 * (1.21 ** (((date.fromisoformat(d) - date(2020, 1, 1)).days) / span)) for d in dates]
        values[150] *= 0.9
        m, dd = B.metrics(values, dates, [1.0] * len(dates))
        self.assertAlmostEqual((1 + m["cagr"]) ** (span / 365.25), 1.21, places=9)
        self.assertLess(min(dd), -0.09)
        self.assertAlmostEqual(m["max_drawdown"], min(dd))
        ys = B.yearly(dates, {"p": values})
        self.assertEqual([y["year"] for y in ys], [2020, 2021])
        self.assertAlmostEqual((1 + ys[0]["p"]) * (1 + ys[1]["p"]), values[-1] / values[0])

    def test_parse_weights(self):
        self.assertEqual(B.parse_weights("petr4:40, VALE3:60"), {"PETR4": 0.4, "VALE3": 0.6})
        with self.assertRaises(ValueError):
            B.parse_weights("PETR4")


class NoLookAheadTest(unittest.TestCase):
    def setUp(self):
        rng = random.Random(2)
        self.dates = _bdays(date(2019, 1, 1), 700)
        self.data = {t: _series(t, self.dates, [rng.gauss(0.0004, 0.01 + 0.004 * k) for _ in self.dates[1:]])
                     for k, t in enumerate(("AAA3", "BBB3", "CCC3", "DDD3"))}

    def test_optimised_weights_ignore_the_future(self):
        day = self.dates[400]
        cdi = {d: 0.0004 for d in self.dates}
        before = {m: B.optimised_weights(m, self.data, list(self.data), day, 365, cdi, 0.6, 0.0, "SAMPLE")[0]
                  for m in B.OPTIMISED}
        # Rewrite everything from the rebalance day on: weights must not move.
        for s in self.data.values():
            for i in range(400, len(s["tr"])):
                s["tr"][i] = s["tr"][399] * (3.0 if s["ticker"] == "DDD3" else 0.2)
        after = {m: B.optimised_weights(m, self.data, list(self.data), day, 365, cdi, 0.6, 0.0, "SAMPLE")[0]
                 for m in B.OPTIMISED}
        for m in B.OPTIMISED:
            for t in before[m]:
                self.assertAlmostEqual(before[m][t], after[m][t], places=12)
            self.assertAlmostEqual(sum(before[m].values()), 1, places=9)

    def test_dy_screen_uses_only_past_dividends(self):
        day = self.dates[500]
        self.data["AAA3"]["divs"] = [[self.dates[450], 0.5]]           # paid before the signal: counts
        self.data["BBB3"]["divs"] = [[day, 5.0], [self.dates[600], 9.0]]  # ex on the rebalance day or later: ignored
        self.data["CCC3"]["divs"] = [[self.dates[200], 3.0]]           # more than a year before: ignored
        w, pick = B.screen_weights("DY", self.data, day, 1)
        self.assertEqual(list(w), ["AAA3"])
        self.assertAlmostEqual(pick[0]["score"], 0.5 / self.data["AAA3"]["close"][499])

    def test_momentum_skips_last_month(self):
        day = self.dates[500]
        w, pick = B.screen_weights("MOM", self.data, day, 4)
        d0 = date.fromisoformat(day)
        s = self.data["AAA3"]
        a = max(i for i, d in enumerate(s["dates"]) if d <= (d0 - timedelta(days=365)).isoformat())
        b = max(i for i, d in enumerate(s["dates"]) if d <= (d0 - timedelta(days=30)).isoformat())
        score = next(p["score"] for p in pick if p["ticker"] == "AAA3")
        self.assertAlmostEqual(score, s["tr"][b] / s["tr"][a] - 1)


def _pit_company(cd: str, ticker: str, shares: float, book: float, ni: float, received: str, dt_refer: str = "2019-12-31"):
    pitshares.db().execute("INSERT OR REPLACE INTO pit_listing VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                           (f"C{cd}", cd, int(dt_refer[:4]), "ON", "", ticker, "2000-01-01", None, None, None, ticker))
    pitshares.store_shares([{"cd_cvm": cd, "cnpj": f"C{cd}", "doc": "DFP", "dt_refer": dt_refer, "versao": 1, "dt_receb": received,
                             "qt_on": shares, "qt_pn": 0.0, "qt_total": shares, "tes_on": 0.0, "tes_pn": 0.0, "tes_total": 0.0}])
    pitshares.db().execute("INSERT OR REPLACE INTO pit_fund VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                           (cd, "DFP", dt_refer, 1, received, "con", book, book, ni, ni, f"{dt_refer[:4]}-01-01", "t"))


def _reset_pit():
    conn = pitshares.db()
    for t in ("pit_shares", "pit_fund", "pit_company", "pit_listing", "pit_loaded"):
        conn.execute(f"DELETE FROM {t}")
    conn.commit()
    pitshares._bump()


class FundamentalScreenTest(unittest.TestCase):
    def setUp(self):
        _reset_pit()
        rng = random.Random(4)
        self.dates = _bdays(date(2019, 1, 1), 600)
        self.data = {t: _series(t, self.dates, [rng.gauss(0.0003, 0.01) for _ in self.dates[1:]], p0=10.0)
                     for t in ("AAA3", "BBB3", "CCC3", "DDD3")}
        # Same price path scale; B/P: CCC3 > BBB3 > AAA3; DDD3 has negative book; EP: AAA3 best.
        _pit_company("11", "AAA3", 1e6, 2e6, 3e6, "2020-03-10")
        _pit_company("12", "BBB3", 1e6, 6e6, 1e6, "2020-03-10")
        _pit_company("13", "CCC3", 1e6, 9e6, -1e6, "2020-03-10")
        _pit_company("14", "DDD3", 1e6, -5e6, 2e6, "2020-03-10")
        pitshares.db().commit()
        pitshares._bump()

    def test_value_and_ep_rank_on_received_figures(self):
        book = pitshares.pit()
        day = next(d for d in self.dates if d >= "2020-06-01")
        v = B.fundamental_scorer("VALUE", self.data, book, {})
        w, pick = B.screen_weights("VALUE", self.data, day, 2, None, v)
        self.assertEqual([p["ticker"] for p in pick], ["CCC3", "BBB3"])          # DDD3 (negative book) never scores
        j = self.dates.index(day) - 1
        self.assertAlmostEqual(pick[0]["score"], 9e6 / (1e6 * self.data["CCC3"]["close"][j]))
        e = B.fundamental_scorer("EP", self.data, book, {})
        _, pick = B.screen_weights("EP", self.data, day, 4, None, e)
        self.assertEqual([p["ticker"] for p in pick], ["AAA3", "DDD3", "BBB3"])  # CCC3 loss excluded
        _, pick = B.screen_weights("EP", self.data, day, 4, {"BBB3", "CCC3"}, e)
        self.assertEqual([p["ticker"] for p in pick], ["BBB3"])                  # the universe on that date only
        early = next(d for d in self.dates if d >= "2020-03-10")                 # received that day: usable from the next
        self.assertEqual(B.screen_weights("VALUE", self.data, early, 2, None, v)[0], {})

    def test_value_handler(self):
        uni = [{"ticker": t, "traded": 1e7, "market_cap": 1e9} for t in self.data]
        dates = _bdays(TODAY - timedelta(days=3 * 365), 760)
        rng = random.Random(5)
        data = {t: _series(t, dates, [rng.gauss(0.0003, 0.01) for _ in dates[1:]]) for t in self.data}
        for cd, t, bk in (("11", "AAA3", 2e6), ("12", "BBB3", 6e6), ("13", "CCC3", 9e6), ("14", "DDD3", 4e6)):
            _pit_company(cd, t, 1e6, bk, 1e6, (TODAY - timedelta(days=3 * 365)).isoformat(),
                         dt_refer=(TODAY - timedelta(days=3 * 365 + 60)).isoformat())
        for y in range(TODAY.year - 3, TODAY.year + 1):
            for cd, t in (("11", "AAA3"), ("12", "BBB3"), ("13", "CCC3"), ("14", "DDD3")):
                _pit_company(cd, t, 1e6, 5e6, 1e6, f"{y}-03-01", dt_refer=f"{y - 1}-12-31")
        pitshares.db().commit()
        pitshares._bump()
        with _clock(), mock.patch.object(quantdata, "universe", return_value=uni), \
                mock.patch.object(quantdata, "class_tickers", return_value=[]), \
                mock.patch.object(quantdata, "load", return_value=(data, {}, [])), \
                mock.patch.object(quantdata, "cdi_rates", return_value={d: 0.0003 for d in dates}), \
                mock.patch.object(pitshares, "ensure", return_value=[]), \
                mock.patch("personalbb_worker.factors._events", side_effect=lambda ts: {t: [] for t in ts}):
            r = B.h_btst({"method": "VALUE", "period": "3Y", "bench": "CDI", "n": "3", "rebal": "A"})
        self.assertEqual(r["method"], "VALUE")
        self.assertEqual(r["umode"], "TODAY")
        self.assertTrue(r["rebalances"])
        self.assertTrue(all(row["n"] == 3 for row in r["rebalances"]))
        self.assertTrue(any("VALUE/EP" in b for b in r["biases"]))


class HandlerTest(unittest.TestCase):
    def test_equal_weight_vs_cdi_with_costs(self):
        dates = _bdays(TODAY - timedelta(days=4 * 365), 1000)
        rng = random.Random(8)
        data = {"AAA3": _series("AAA3", dates, [rng.gauss(0.0005, 0.012) for _ in dates[1:]]),
                "BBB3": _series("BBB3", dates[100:], [rng.gauss(0.0003, 0.015) for _ in dates[101:]])}
        cdi = {d: 0.0004 for d in dates}
        with _clock(), mock.patch.object(quantdata, "load", return_value=(data, {}, [])), \
                mock.patch.object(quantdata, "cdi_rates", return_value=cdi):
            r = B.h_btst({"tickers": "AAA3,BBB3", "method": "EW", "period": "3Y", "bench": "CDI", "cost": "10", "rebal": "Q"})
        self.assertEqual(r["bench_label"], "CDI")
        self.assertAlmostEqual(r["port"][0], 1 / 1.001, places=9)        # 10 bps on the initial purchase
        self.assertGreater(r["metrics"]["costs"], 100.0)
        self.assertEqual(r["rebalances"][0]["turnover"], 1.0)
        self.assertTrue(all(row["n"] == 2 for row in r["rebalances"]))  # BBB3 already trades at the 3Y start
        self.assertEqual(len(r["dates"]), len(r["port"]))
        self.assertAlmostEqual(r["cdi"][-1], 1.0004 ** (len(r["dates"]) - 1), places=9)
        self.assertTrue(any("sobrevivência" in b for b in r["biases"]))

    def test_late_listing_enters_later_and_minvar(self):
        # docs/backtest-eligibility.md: with the 1Y lookback an optimised method needs floor(0.8 × 365 × 252/365) = 201
        # sessions of the asset dated before the rebalance day, so a late listing enters at the first scheduled
        # rebalance strictly after its 201st session — a count of sessions, not of calendar days. On this weekday-only
        # calendar the 201st session is 280 calendar days after the listing and the entry month end 281–313 days after
        # it, so the old "more than 290 calendar days" bound held or failed depending on date.today().
        dates = _bdays(TODAY - timedelta(days=6 * 365), 1500)
        rng = random.Random(9)
        data = {"AAA3": _series("AAA3", dates, [rng.gauss(0.0005, 0.012) for _ in dates[1:]]),
                "BBB3": _series("BBB3", dates, [rng.gauss(0.0003, 0.02) for _ in dates[1:]]),
                "NEW3": _series("NEW3", dates[1200:], [rng.gauss(0.0003, 0.01) for _ in dates[1201:]])}
        with _clock(), mock.patch.object(quantdata, "load", return_value=(data, {}, [])), \
                mock.patch.object(quantdata, "cdi_rates", return_value={d: 0.0003 for d in dates}), \
                mock.patch.object(quantdata, "series", side_effect=LookupError("offline")):
            r = B.h_btst({"tickers": "AAA3,BBB3,NEW3", "method": "MINVAR", "period": "5Y", "max": "100"})
        first_new = next(row["date"] for row in r["rebalances"] if "NEW3" in row["top"])
        nth = dates[1200 + 201 - 1]                                        # NEW3's 201st session: 2026-03-24
        month_ends = [d for d, nxt in zip(dates, dates[1:]) if d[:7] != nxt[:7]]
        self.assertEqual(nth, "2026-03-24")
        self.assertEqual(first_new, next(d for d in month_ends if d > nth))
        self.assertEqual(first_new, "2026-03-31")
        self.assertGreaterEqual(dates.index(first_new) - 1200, 201)       # sessions of NEW3 before its entry
        self.assertTrue(any(row["date"] < first_new and row["date"] >= dates[1200] for row in r["rebalances"]))
        self.assertIsNone(r["bench"])
        self.assertTrue(any("^BVSP" in n for n in r["notes"]))
        self.assertTrue(all(row["fallback"] is None for row in r["rebalances"]))   # normal case: optimised everywhere
        self.assertFalse(any("sem a otimização" in n for n in r["notes"]))
        self.assertEqual(r["metrics"]["fallback_share"], 0.0)
        self.assertTrue(all(row["dropped"] == [] for row in r["rebalances"]))

    def test_maxsharpe_without_excess_return_falls_back_to_equal_weight(self):
        # Three assets lose ~0.1%/day for the first 2.5 years, then gain ~0.25%/day; CDI 0.03%/day. With the 1Y
        # lookback the early rebalances have no attainable return above the CDI (max Sharpe undefined): they must hold
        # equal weights and say so; the later ones optimise normally. Before the fix this request either raised or
        # optimised a meaningless negative Sharpe.
        dates = _bdays(TODAY - timedelta(days=4 * 365), 1050)
        rng = random.Random(11)
        cut = 650
        drift = [(-0.001 if i < cut else 0.0025) for i in range(1, len(dates))]
        data = {t: _series(t, dates, [m + rng.gauss(0, 0.004 + 0.003 * k) for m in drift])
                for k, t in enumerate(("AAA3", "BBB3", "CCC3"))}
        with _clock(), mock.patch.object(quantdata, "load", return_value=(data, {}, [])), \
                mock.patch.object(quantdata, "cdi_rates", return_value={d: 0.0003 for d in dates}):
            r = B.h_btst({"tickers": "AAA3,BBB3,CCC3", "method": "MAXSHARPE", "period": "3Y", "bench": "CDI",
                          "rebal": "Q", "max": "100"})
        rows = r["rebalances"]
        fell = [row for row in rows if row["fallback"]]
        self.assertTrue(fell)
        self.assertTrue(any(row["fallback"] is None for row in rows))
        self.assertTrue(all(row["fallback"] == B.FB_NO_EXCESS for row in fell))
        self.assertTrue(all(row["date"] < dates[cut + 200] for row in fell))       # only while the window is bearish
        for row in fell:                                                            # equal weight of the eligible set
            self.assertEqual(row["n"], 3)
            self.assertEqual(sorted(row["top"].split(", ")), ["AAA3 33%", "BBB3 33%", "CCC3 33%"])
        note = next(n for n in r["notes"] if "sem a otimização MAXSHARPE" in n)
        self.assertTrue(note.startswith(f"{len(fell)} de {len(rows)} rebalanceamento(s)"))
        self.assertIn(f"{len(fell)}× {B.FB_NO_EXCESS}", note)
        self.assertIn(f"primeiro: {fell[0]['date']}", note)
        share = r["metrics"]["fallback_share"]
        self.assertAlmostEqual(share, len(fell) / len(rows))
        self.assertEqual(share > B.FALLBACK_BIAS, any(b.startswith("Rótulo MAXSHARPE") for b in r["biases"]))
        self.assertTrue(any(b.startswith("Rótulo MAXSHARPE") for b in r["biases"]))   # here most quarters fell back

    def test_flat_asset_flagged_per_rebalance(self):
        dates = _bdays(TODAY - timedelta(days=4 * 365), 1050)
        rng = random.Random(12)
        data = {t: _series(t, dates, [rng.gauss(0.0004, 0.01 + 0.004 * k) for _ in dates[1:]])
                for k, t in enumerate(("AAA3", "BBB3"))}
        data["FLAT3"] = _series("FLAT3", dates, [0.0] * (len(dates) - 1))
        with _clock(), mock.patch.object(quantdata, "load", return_value=(data, {}, [])),                 mock.patch.object(quantdata, "cdi_rates", return_value={d: 0.0003 for d in dates}):
            r = B.h_btst({"tickers": "AAA3,BBB3,FLAT3", "method": "RP", "period": "3Y", "bench": "CDI", "rebal": "Q",
                          "cov": "LW"})
        rows = r["rebalances"]
        self.assertTrue(all(row["dropped"] == ["FLAT3"] and row["fallback"] is None for row in rows))
        self.assertTrue(all("FLAT3" not in row["top"] for row in rows))
        self.assertEqual(r["metrics"]["fallback_share"], 0.0)
        self.assertTrue(any(n.startswith(f"{len(rows)} rebalanceamento(s) com ativo(s) fora") and "FLAT3" in n
                            for n in r["notes"]))


class OptimiserFallbackTest(unittest.TestCase):
    """optimised_weights: a rebalance without an optimised answer holds equal weight of its eligible set, flagged."""

    def setUp(self):
        rng = random.Random(3)
        self.dates = _bdays(date(2019, 1, 1), 500)
        self.day = self.dates[400]
        self.data = {t: _series(t, self.dates, [rng.gauss(0.001, 0.01 + 0.004 * k) for _ in self.dates[1:]])
                     for k, t in enumerate(("AAA3", "BBB3", "CCC3"))}
        self.cdi = {d: 0.0002 for d in self.dates}

    def run_(self, method, data=None, cdi=None):
        return B.optimised_weights(method, data or self.data, list(data or self.data), self.day, 365,
                                   cdi or self.cdi, 1.0, 0.0, "SAMPLE")

    def assert_ew(self, w, names=("AAA3", "BBB3", "CCC3")):
        self.assertEqual(sorted(w), sorted(names))
        for x in w.values():
            self.assertAlmostEqual(x, 1 / len(names), places=15)

    def test_normal_case_matches_the_solver(self):
        from personalbb_worker import optimiser as O
        w, why = self.run_("MAXSHARPE")
        self.assertIsNone(why)
        since = (date.fromisoformat(self.day) - timedelta(days=365)).isoformat()
        series = {t: B._window(s["dates"], s["tr"], self.day, since) for t, s in self.data.items()}
        _, rets = O.align(series, since)
        mu, cv, _ = O.estimate([rets[t] for t in series], "SAMPLE")
        lo, hi = O.bounds(3, 1.0, 0.0)
        ref = O.max_sharpe(mu, cv, 0.0002 * 252, lo, hi, O.frontier(mu, cv, lo, hi, 8))
        self.assertEqual(w, {t: x for t, x in zip(series, ref) if x > 1e-9})
        for m in ("MINVAR", "RP"):
            self.assertIsNone(self.run_(m)[1])

    def test_no_return_above_rf_is_undefined_for_maxsharpe_only(self):
        rich = {d: 0.01 for d in self.dates}                     # CDI 1%/day: nothing beats it
        w, why = self.run_("MAXSHARPE", cdi=rich)
        self.assertEqual(why, B.FB_NO_EXCESS)
        self.assert_ew(w)
        for m in ("MINVAR", "RP"):                               # they do not use rf: still optimised
            self.assertIsNone(self.run_(m, cdi=rich)[1])

    def test_solver_arithmetic_error_falls_back_for_every_method(self):
        from personalbb_worker import optimiser as O
        fail = mock.Mock(side_effect=ArithmeticError("otimizador não convergiu"))
        for m, target in (("MINVAR", "min_variance"), ("RP", "risk_parity"), ("MAXSHARPE", "frontier")):
            with mock.patch.object(O, target, fail):
                w, why = self.run_(m)
            self.assertEqual(why, f"{B.FB_SOLVER}: otimizador não convergiu (pesos iguais)", m)
            self.assert_ew(w)

    def test_risk_parity_not_converging_falls_back_flagged(self):
        # The real solver, not a mock: one coordinate sweep leaves the risk shares unequal → ArithmeticError → EW.
        from personalbb_worker import optimiser as O
        w0, why0 = self.run_("RP")
        self.assertIsNone(why0)
        with mock.patch.object(O, "RP_MAX_ITER", 1):
            w, why = self.run_("RP")
        self.assertTrue(why.startswith(f"{B.FB_SOLVER}: paridade de risco não convergiu (1 iterações"), why)
        self.assertTrue(why.endswith("(pesos iguais)"))
        self.assert_ew(w)
        self.assertNotEqual(w, w0)

    def test_other_arithmetic_errors_propagate(self):
        # Only a plain ArithmeticError is a solver outcome; its subclasses are bugs and must surface.
        from personalbb_worker import optimiser as O
        for m, target in (("MINVAR", "min_variance"), ("RP", "risk_parity"), ("MAXSHARPE", "frontier")):
            with mock.patch.object(O, target, side_effect=ZeroDivisionError("bug")),                     self.assertRaises(ZeroDivisionError, msg=m):
                self.run_(m)

    def test_rf_window_has_no_look_ahead(self):
        # Asset means ≈ 0.1%/day. A CDI of 0.01%/day before the rebalance day: max Sharpe is defined. From the day on
        # the CDI jumps to 100%/day; including the day (d <= day) or later dates would make every asset lose to rf.
        low_then_high = {d: (0.0001 if d < self.day else 1.0) for d in self.dates}
        w, why = self.run_("MAXSHARPE", cdi=low_then_high)
        self.assertIsNone(why)
        self.assertEqual(w, self.run_("MAXSHARPE", cdi={d: 0.0001 for d in self.dates})[0])
        # The reverse: a high CDI in the window decides, a low one afterwards does not rescue it.
        high_then_low = {d: (0.01 if d < self.day else 0.0) for d in self.dates}
        self.assertEqual(self.run_("MAXSHARPE", cdi=high_then_low)[1], B.FB_NO_EXCESS)

    def _with(self, ticker, rets):
        data = dict(self.data)
        data[ticker] = _series(ticker, self.dates, rets)
        return data

    def test_zero_variance_asset_is_dropped_not_the_portfolio(self):
        data = self._with("FLAT3", [0.0] * (len(self.dates) - 1))      # suspended: price never moves
        for cov in ("SAMPLE", "LW"):                                     # LW shrinkage would make it look positive
            for m in B.OPTIMISED:                                        # RP used to raise ValueError (request failed)
                info = {}
                w, why = B.optimised_weights(m, data, list(data), self.day, 365, self.cdi, 0.3 if m == "MINVAR" else 1.0,
                                             0.0, cov, info)
                ref = B.optimised_weights(m, self.data, list(self.data), self.day, 365, self.cdi,
                                          0.3 if m == "MINVAR" else 1.0, 0.0, cov)
                self.assertEqual(info["dropped"], ["FLAT3"], (m, cov))
                self.assertNotIn("FLAT3", w)
                self.assertIsNone(why)
                self.assertEqual(w, ref[0], (m, cov))                    # = the solver on the other assets

    def test_near_zero_variance_is_dropped_low_vol_is_kept(self):
        one_move = [0.0] * (len(self.dates) - 1)
        one_move[300] = 0.001                                            # a single ±0.1% print in the window
        data = self._with("STALE3", one_move)
        info = {}
        w, why = B.optimised_weights("RP", data, list(data), self.day, 365, self.cdi, 1.0, 0.0, "SAMPLE", info)
        self.assertEqual((info["dropped"], why), (["STALE3"], None))
        self.assertNotIn("STALE3", w)
        rng = random.Random(7)                                           # a genuine low-vol asset: 1/10 of the vols
        data = self._with("LOWV3", [rng.gauss(0.0003, 0.0012) for _ in self.dates[1:]])
        info = {}
        w, why = B.optimised_weights("RP", data, list(data), self.day, 365, self.cdi, 1.0, 0.0, "LW", info)
        self.assertEqual((info["dropped"], why), ([], None))
        self.assertGreater(w["LOWV3"], max(v for t, v in w.items() if t != "LOWV3"))

    def test_every_asset_flat_is_degenerate(self):
        data = {t: _series(t, self.dates, [0.0] * (len(self.dates) - 1)) for t in ("AAA3", "BBB3")}
        for m in B.OPTIMISED:
            w, why = B.optimised_weights(m, data, list(data), self.day, 365, self.cdi, 1.0, 0.0, "LW")
            self.assertEqual(why, B.FB_DEGENERATE, m)
            self.assertEqual(w, {"AAA3": 0.5, "BBB3": 0.5})

if __name__ == "__main__":
    unittest.main()
