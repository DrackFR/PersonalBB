"""OBT: calendars and the model-priced roll engine on synthetic prices (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import unittest
from datetime import date, timedelta

from personalbb_worker import options
from personalbb_worker import optbacktest as ob
from personalbb_worker.calendar_br import is_business_day


def b3_days(start: date, n: int) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if is_business_day(d):
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


class CalendarTest(unittest.TestCase):
    def test_us_third_friday_and_weekdays(self):
        self.assertEqual(ob.us_third_friday(2026, 10), date(2026, 10, 16))
        self.assertEqual(ob.us_third_friday(2026, 11), date(2026, 11, 20))
        self.assertEqual(ob.weekdays_between(date(2026, 10, 16), date(2026, 11, 20)), 25)
        self.assertEqual(ob.weekdays_between(date(2026, 10, 17), date(2026, 10, 19)), 0)

    def test_next_expiry_b3_holiday_and_min_du(self):
        exp, ses = ob.make_calendar("BR")
        # Nov 2026: third Friday is the 20th (national holiday) -> Thursday 19th; from the 16th it is < 5 DU away
        self.assertEqual(exp(2026, 11), date(2026, 11, 19))
        self.assertEqual(ob.next_expiry(date(2026, 10, 16), exp, ses), date(2026, 11, 19))
        self.assertEqual(ob.next_expiry(date(2026, 11, 16), exp, ses), date(2026, 12, 18))

    def test_realised_and_step_lookup(self):
        closes = [100 * math.exp(0.01 * (i % 2)) for i in range(30)]
        self.assertIsNone(ob.realised_at(closes, 5, 21))
        self.assertGreater(ob.realised_at(closes, 25, 21), 0)
        f = ob.step_lookup([("2026-01-02", 0.2), ("2026-01-10", 0.3)], max_gap_days=7)
        self.assertIsNone(f("2026-01-01"))
        self.assertEqual(f("2026-01-05"), 0.2)
        self.assertIsNone(f("2026-01-20"))
        self.assertEqual(f("2026-01-12"), 0.3)


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.dates = b3_days(date(2025, 1, 2), 260)

    def test_flat_market_covered_call_earns_premium_and_rate(self):
        closes = [50.0] * len(self.dates)
        sim = ob.simulate(self.dates, closes, "covered_call", otm=0.05, sigma_at=lambda i: 0.30,
                          rate_at=lambda iso: 0.10, market="BR", cost_bps=0.0)
        done = [r for r in sim["rolls"] if not r.get("open")]
        self.assertGreaterEqual(len(done), 11)
        self.assertTrue(all(not r["itm"] for r in done))           # flat price never reaches a 5% OTM strike
        self.assertTrue(all(r["premium"] > 0 for r in done))
        self.assertTrue(all(abs(r["qty"]) > 0 for r in done))
        first = done[0]
        T = first["du"] / 252
        prem = options.bs_price(50.0, 52.5, T, options.cont_rate(0.10), 0.30, "call")
        self.assertAlmostEqual(first["premium"], prem * 1.0, places=9)  # 1 share per unit at the start
        self.assertGreater(sim["nav"][-1], 100.0)
        self.assertEqual(sim["bench"][-1], 100.0)

    def test_straddle_loses_in_flat_market_and_short_put_is_cash_secured(self):
        closes = [50.0] * len(self.dates)
        st = ob.simulate(self.dates, closes, "straddle", otm=0.0, sigma_at=lambda i: 0.25,
                         rate_at=lambda iso: 0.0, cost_bps=0.0)
        self.assertLess(st["nav"][-1], 80.0)
        sp = ob.simulate(self.dates, closes, "short_put", otm=0.05, sigma_at=lambda i: 0.25,
                         rate_at=lambda iso: 0.0, cost_bps=0.0)
        r0 = sp["rolls"][0]
        self.assertAlmostEqual(-r0["qty"] * r0["strikes"][0], r0["nav_start"])  # puts covered by cash
        self.assertGreater(sp["nav"][-1], 100.0)

    def test_crash_hits_covered_call_without_leverage(self):
        closes = [50.0] * 60 + [25.0] * (len(self.dates) - 60)
        sim = ob.simulate(self.dates, closes, "covered_call", otm=0.05, sigma_at=lambda i: 0.30,
                          rate_at=lambda iso: 0.0, cost_bps=0.0)
        self.assertGreater(min(sim["nav"]), 0)
        self.assertLess(sim["nav"][-1], 70)  # owns the stock: the crash comes through, cushioned by premiums
        self.assertGreater(sim["nav"][-1], 50)

    def test_protective_put_floors_the_loss(self):
        closes = [50.0] * 30 + [20.0] * (len(self.dates) - 30)
        sim = ob.simulate(self.dates, closes, "protective_put", otm=0.05, sigma_at=lambda i: 0.30,
                          rate_at=lambda iso: 0.0, cost_bps=0.0)
        self.assertGreater(sim["nav"][-1], 75)  # ~5% floor less the monthly put premiums, vs -60% for the stock
        self.assertEqual(sim["bench"][-1], 40.0)

    def test_costs_reduce_nav(self):
        closes = [50.0 + (i % 5) for i in range(len(self.dates))]
        a = ob.simulate(self.dates, closes, "covered_call", otm=0.05, sigma_at=lambda i: 0.3, rate_at=lambda iso: 0.1, cost_bps=0)
        b = ob.simulate(self.dates, closes, "covered_call", otm=0.05, sigma_at=lambda i: 0.3, rate_at=lambda iso: 0.1, cost_bps=25)
        self.assertLess(b["nav"][-1], a["nav"][-1])

    def test_stats(self):
        s = ob.stats([100, 110, 99, 121], ["2025-01-01", "2025-06-01", "2025-12-01", "2026-01-01"], [100, 101, 102, 103])
        self.assertAlmostEqual(s["total"], 0.21)
        self.assertAlmostEqual(s["max_drawdown"], 99 / 110 - 1)
        self.assertIn("sharpe", s)

    def test_bad_strategy(self):
        with self.assertRaises(ValueError):
            ob.simulate(self.dates, [1.0] * len(self.dates), "iron_condor", otm=0, sigma_at=lambda i: 0.2,
                        rate_at=lambda iso: 0.0)


# ------------------------------------------------------------------ market mode (real B3 premiums)

def ser(symbol, side, K, close, on, volume=1000, bid=None, ask=None, oi=None, trades=5):
    return {"symbol": symbol, "side": side, "strike": K, "close": close, "quote_date": on, "volume": volume,
            "trades": trades, "bid": bid, "ask": ask, "open_interest": oi}


class SelectionTest(unittest.TestCase):
    ON = "2024-01-19"

    def chain(self):
        on = self.ON
        return [ser("C100", "call", 100, 3.0, on), ser("C104", "call", 104, 1.2, on, volume=500),
                ser("C105", "call", 105, 0.9, "2024-01-17"),          # stale quote: not liquid today
                ser("C106", "call", 106, 0.7, on, volume=0, trades=0),  # no volume today
                ser("C1045", "call", 104, 1.25, on, volume=9000),       # same strike, more volume
                ser("P95", "put", 95, 0.8, on)]

    def test_closest_liquid_strike_ties_to_volume(self):
        pick = ob.select_series(self.chain(), "call", 105.0, 100.0, self.ON, tol=0.03)
        self.assertEqual(pick["symbol"], "C1045")  # 104 is the nearest liquid strike; tie broken by volume
        self.assertEqual((pick["price"], pick["basis"]), (1.25, "close"))

    def test_tolerance_and_side(self):
        self.assertIsNone(ob.select_series(self.chain(), "call", 112.0, 100.0, self.ON, tol=0.03))
        self.assertEqual(ob.select_series(self.chain(), "put", 95.0, 100.0, self.ON)["symbol"], "P95")
        self.assertIsNone(ob.select_series(self.chain(), "put", 95.0, 100.0, "2024-01-22"))  # nothing traded that day

    def test_sanity_rejects_junk_print(self):
        junk = [ser("CJUNK", "call", 90, 0.01, self.ON)]  # 10 in the money for 0.01
        self.assertIsNone(ob.select_series(junk, "call", 90.0, 100.0, self.ON, tol=0.2))

    def test_open_interest_with_book_uses_mid(self):
        s = ser("C101", "call", 101, None, self.ON, volume=0, trades=0, bid=2.0, ask=2.2, oi=300)
        self.assertEqual(ob.liquid_price(s, self.ON), (2.1, "mid"))
        s["open_interest"] = 0
        self.assertEqual(ob.liquid_price(s, self.ON), (None, None))

    def test_delta_target(self):
        T, r = 20 / 252, options.cont_rate(0.10)
        chain = [ser(f"C{k}", "call", k, options.bs_price(100, k, T, r, 0.3, "call"), self.ON) for k in (95, 100, 105, 110)]
        pick = ob.select_series(chain, "call", 0, 100.0, self.ON, delta=0.30, T=T, r=r)
        want = min((95, 100, 105, 110), key=lambda k: abs(options.greeks(100, k, T, r, 0.3, "call")["delta"] - 0.30))
        self.assertEqual(pick["strike"], want)
        self.assertAlmostEqual(pick["iv"], 0.3, places=6)

    def test_strike_for_delta_round_trip(self):
        T, r = 30 / 252, 0.1
        for kind, dlt in (("call", 0.25), ("put", 0.30)):
            K = ob.strike_for_delta(50.0, T, r, 0.35, dlt, kind)
            self.assertAlmostEqual(abs(options.greeks(50.0, K, T, r, 0.35, kind)["delta"]), dlt, places=6)

    def test_execution_cost(self):
        s = {"close": 1.89, "bid": 1.80, "ask": 2.25, "quote_date": self.ON}
        self.assertAlmostEqual(ob.execution_cost(s, self.ON, sell=True), 0.09)    # close - bid
        self.assertAlmostEqual(ob.execution_cost(s, self.ON, sell=False), 0.225)  # ask - close, capped at half spread
        self.assertAlmostEqual(ob.execution_cost({**s, "bid": 1.89}, self.ON, sell=True), 0.005)  # at least half a tick
        self.assertIsNone(ob.execution_cost({**s, "bid": None}, self.ON, sell=True))
        self.assertIsNone(ob.execution_cost(s, "2024-01-22", sell=True))  # book of another session
        self.assertIsNone(ob.execution_cost({**s, "bid": 0.01, "ask": 5.0}, self.ON, sell=True))  # wider than the price


class FakePricer:
    """Every leg from the 'market' at 2% of spot and a listed strike, marked at 0.5 two sessions later;
    every `miss_every`-th roll finds nothing (the engine then prices it by the model)."""

    def __init__(self, dates, miss_every=0):
        self.dates, self.n, self.miss_every = dates, 0, miss_every

    def resolve(self, on, S, legs, expiry, T, r, sigma):
        self.n += 1
        if self.miss_every and self.n % self.miss_every == 0:
            return legs
        i = self.dates.index(on)
        for leg in legs:
            leg.update(K=round(leg["K"], 0), entry=0.02 * S, src="market", symbol="X", half_spread=0.001,
                       marks={self.dates[i + 2]: 0.5} if i + 2 < len(self.dates) else {})
        return legs


class MarketEngineTest(unittest.TestCase):
    def setUp(self):
        self.dates = b3_days(date(2025, 1, 2), 130)
        self.closes = [50.0] * len(self.dates)
        self.kw = dict(otm=0.05, sigma_at=lambda i: 0.30, rate_at=lambda iso: 0.0, market="BR", cost_bps=0.0)

    def test_market_entries_marks_and_share(self):
        sim = ob.simulate(self.dates, self.closes, "covered_call", pricer=FakePricer(self.dates), **self.kw)
        r0 = sim["rolls"][0]
        self.assertEqual(r0["priced"], "market")
        self.assertAlmostEqual(r0["premium"], 1.0)  # 2% of 50 for one share
        self.assertEqual(r0["strikes"], [52.0])     # the listed strike replaces 52.5
        self.assertEqual(sim["pricing"]["market_share"], 1.0)
        self.assertGreater(sim["pricing"]["marks_market"], 0)
        # r = 0, flat price, no costs: on the mark day NAV = 50 + 1.0 premium − 0.5 (the short call's market mark)
        self.assertAlmostEqual(sim["nav"][2] / 100 * 50.0, 50.5, places=9)
        self.assertAlmostEqual(sim["nav"][0] / 100 * 50.0, 50.0, places=9)  # opened at the entry price

    def test_fallback_counted(self):
        sim = ob.simulate(self.dates, self.closes, "covered_call", pricer=FakePricer(self.dates, miss_every=2), **self.kw)
        pr = sim["pricing"]
        self.assertGreater(pr["legs_model"], 0)
        self.assertGreater(pr["legs_market"], 0)
        self.assertAlmostEqual(pr["market_share"] + pr["model_share"], 1.0)
        self.assertEqual({r["priced"] for r in sim["rolls"]}, {"market", "model"})

    def test_b3_fees_spread_and_exercise(self):
        closes = [50.0 + 0.3 * i for i in range(len(self.dates))]  # steady rise: calls end in the money
        zero = {**ob.B3_FEES, "opt": 0, "exercise": 0, "half_spread": 0, "tick": 0}
        base = ob.simulate(self.dates, closes, "covered_call", fees=zero, **self.kw)
        fee = ob.simulate(self.dates, closes, "covered_call", fees=ob.B3_FEES, **self.kw)
        self.assertLess(fee["nav"][-1], base["nav"][-1])
        c = fee["pricing"]["costs_pct"]
        self.assertGreater(c["fees"], 0)
        self.assertGreater(c["spread"], 0)
        self.assertGreater(c["exercise"], 0)
        self.assertTrue(any(r["itm"] for r in fee["rolls"] if not r.get("open")))
        # first roll: the premium fee is 0.134% of the premium, the default execution cost 2.5% of it
        r0 = fee["rolls"][0]
        self.assertAlmostEqual(ob.B3_OPT_FEE, 0.00134)
        one = ob.simulate(self.dates[:3], closes[:3], "covered_call", fees=ob.B3_FEES, **self.kw)
        self.assertAlmostEqual(one["pricing"]["costs_pct"]["fees"] * 50.0, 0.00134 * r0["premium"], places=12)
        self.assertAlmostEqual(one["pricing"]["costs_pct"]["spread"] * 50.0, 0.025 * r0["premium"], places=12)

    def test_legacy_costs_unchanged_without_fees(self):
        a = ob.simulate(self.dates, self.closes, "covered_call", **{**self.kw, "cost_bps": 10.0})
        self.assertAlmostEqual(a["pricing"]["costs_pct"]["spread"], 0.0)
        self.assertGreater(a["pricing"]["costs_pct"]["fees"], 0.0)
        self.assertEqual(a["pricing"]["market_share"], 0.0)


class FakeHist:
    """Stands in for sources.brapi_options_hist: one chain per roll date, per-series history, a request budget."""
    BudgetExceeded = type("BudgetExceeded", (LookupError,), {})

    def __init__(self, dates, nominal_factor=1.0, budget=99):
        self.dates, self.k, self.calls, self.left = dates, nominal_factor, [], budget

    def _spend(self):
        if self.left <= 0:
            raise self.BudgetExceeded("orçamento")
        self.left -= 1

    def chain(self, u, exp, on, budget=None):
        self._spend()
        self.calls.append(("chain", exp, on))
        return {"series": [ser(f"C{k}", "call", k * self.k, 1.0 * self.k, on, bid=0.95 * self.k, ask=1.1 * self.k)
                           for k in (50, 52, 55)] + [ser("P47", "put", 47.5 * self.k, 0.6 * self.k, on)]}

    def series_history(self, symbol, exp, start, end, strike=None, budget=None):
        self._spend()
        self.calls.append(("hist", symbol, start))
        i = self.dates.index(start)
        bars = [{"date": start, "close": 1.0 * self.k, "underlying_price": 50.0 * self.k}]
        if i + 1 < len(self.dates):
            bars.append({"date": self.dates[i + 1], "close": 0.8 * self.k, "underlying_price": 50.0 * self.k})
        return {"bars": bars}


class MarketPricerTest(unittest.TestCase):
    def setUp(self):
        self.dates = b3_days(date(2025, 1, 2), 70)
        self.adj = {d: 40.0 for d in self.dates}   # adjusted closes 20% below nominal (dividends)
        self.raw = {d: 50.0 for d in self.dates}
        self.kw = dict(otm=0.05, sigma_at=lambda i: 0.30, rate_at=lambda iso: 0.10, market="BR", cost_bps=0.0)

    def test_listed_series_mapped_to_adjusted_scale(self):
        fh = FakeHist(self.dates)
        mp = ob.MarketPricer("VALE3", self.adj.get, self.raw.get, hist=fh)
        sim = ob.simulate(self.dates, [40.0] * len(self.dates), "covered_call", pricer=mp, **self.kw)
        leg = sim["rolls"][0]["legs"][0]
        # target 52.5 nominal -> listed 52 (closest within 3%); adjusted/nominal factor 40/50 = 0.8
        self.assertEqual((leg["symbol"], leg["strike_nominal"]), ("C52", 52))
        self.assertAlmostEqual(leg["K"], 52 * 0.8)
        self.assertAlmostEqual(leg["entry"], 1.0 * 0.8)
        self.assertAlmostEqual(leg["half_spread"], (1.0 - 0.95) * 0.8)  # seller: close − bid
        self.assertEqual(sim["pricing"]["market_share"], 1.0)
        self.assertEqual(sim["pricing"]["marks_market"], len(sim["rolls"]))  # one traded mark per roll
        self.assertIsNotNone(leg["iv_entry"])
        self.assertEqual([c[0] for c in fh.calls[:2]], ["chain", "hist"])

    def test_split_after_the_date_is_reanchored(self):
        fh = FakeHist(self.dates, nominal_factor=2.0)  # listed strikes/prices from before a 2:1 split
        mp = ob.MarketPricer("VALE3", self.adj.get, self.raw.get, hist=fh)  # stored closes are split-adjusted
        sim = ob.simulate(self.dates, [40.0] * len(self.dates), "covered_call", pricer=mp, **self.kw)
        leg = sim["rolls"][0]["legs"][0]
        self.assertEqual(leg["strike_nominal"], 104)  # 52 × 2, after re-anchoring on brapi's underlying price
        self.assertAlmostEqual(leg["K"], 104 * 40 / 100)
        self.assertAlmostEqual(mp.ratio, 2.0)
        self.assertEqual(sim["pricing"]["market_share"], 1.0)

    def test_budget_exhaustion_falls_back_to_model(self):
        fh = FakeHist(self.dates, budget=3)
        mp = ob.MarketPricer("VALE3", self.adj.get, self.raw.get, hist=fh)
        sim = ob.simulate(self.dates, [40.0] * len(self.dates), "covered_call", pricer=mp, **self.kw)
        pr = sim["pricing"]
        self.assertEqual(pr["legs_market"], 2)  # roll 1: chain + history; roll 2: chain, history refused (still a traded entry)
        self.assertGreater(pr["legs_model"], 0)
        self.assertIn("orçamento/token", mp.reasons)
        self.assertEqual(sim["rolls"][-1]["priced"], "model")

    def test_before_archive_and_missing_nominal(self):
        leg = lambda: [{"kind": "call", "K": 42.0, "qty": -1}]  # noqa: E731
        mp = ob.MarketPricer("VALE3", self.adj.get, {}.get, hist=FakeHist(self.dates))
        self.assertEqual(mp.resolve(self.dates[0], 40.0, leg(), date(2025, 2, 21), 0.08, 0.1, 0.3)[0]["reason"], "sem preço nominal")
        mp = ob.MarketPricer("VALE3", self.adj.get, self.raw.get, hist=FakeHist(self.dates), first_listed="2026-01-01")
        self.assertEqual(mp.resolve(self.dates[0], 40.0, leg(), date(2025, 2, 21), 0.08, 0.1, 0.3)[0]["reason"],
                         "antes do arquivo brapi")

    def test_straddle_put_follows_call_strike(self):
        fh = FakeHist(self.dates)
        base_chain = fh.chain

        def chain(u, exp, on, budget=None):
            c = base_chain(u, exp, on)
            c["series"] += [ser("P50", "put", 50, 1.4, on), ser("P51", "put", 51, 1.9, on, volume=99999)]
            return c
        fh.chain = chain
        mp = ob.MarketPricer("VALE3", self.adj.get, self.raw.get, hist=fh)
        sim = ob.simulate(self.dates, [40.0] * len(self.dates), "straddle", pricer=mp, **{**self.kw, "otm": 0.0})
        self.assertEqual([lg["strike_nominal"] for lg in sim["rolls"][0]["legs"]], [50, 50])


class RunMarketModeTest(unittest.TestCase):
    """run() wiring with prices, nominal closes and the brapi archive mocked."""

    def test_run_market_vs_model(self):
        from unittest import mock
        from personalbb_worker import stats_api
        from personalbb_worker.sources import brapi_options_hist as H
        today = date.today()
        dates = [d for d in b3_days(today - timedelta(days=500), 330) if d < today.isoformat()]
        adj = {d: 40.0 + 0.01 * i for i, d in enumerate(dates)}
        raw = {d: v * 1.25 for d, v in adj.items()}

        def chain(u, exp, on, budget=None):
            S = raw[on]
            return {"series": [ser(f"C{k}", "call", round(S * k / 100, 2), round(S * 0.02, 2), on) for k in range(98, 110)]}

        def hist_(symbol, exp, start, end, strike=None, budget=None):
            return {"bars": [{"date": start, "close": 1.0, "underlying_price": raw[start]}]}
        listed = sorted({options.b3_expiry(y, m).isoformat() for y in range(today.year - 2, today.year + 2) for m in range(1, 13)})
        with mock.patch.object(stats_api, "closes", lambda t: (adj, "test")), \
                mock.patch.object(ob, "nominal_closes", lambda t: raw), \
                mock.patch.object(H, "expirations", lambda u, budget=None: listed), \
                mock.patch.object(H, "chain", chain), mock.patch.object(H, "series_history", hist_):
            d = ob.run("VALE3", "covered_call", "1Y", mode="market", r_override="0.10")
            m = ob.run("VALE3", "covered_call", "1Y", mode="model", r_override="0.10")
            with self.assertRaises(ValueError):
                ob.run("VALE3", mode="quotes", r_override="0.10")
            with self.assertRaises(LookupError):
                ob.run("AAPL.US", mode="market", r_override="0.10")
        self.assertEqual(d["mode"], "market")
        self.assertEqual(d["pricing"]["market_share"], 1.0)
        self.assertFalse(d["model_priced"])
        self.assertIn("strategy", d["model_compare"])
        self.assertEqual(len(d["model_compare"]["nav"]), len(d["nav"]))
        self.assertTrue(d["notes"][0].startswith("PREÇOS DE MERCADO"))
        self.assertEqual(d["params"]["fees"], "b3")
        self.assertEqual(m["mode"], "model")
        self.assertTrue(m["model_priced"])
        self.assertIsNone(m["model_compare"])
        self.assertTrue(m["notes"][0].startswith("PRECIFICADO POR MODELO"))


if __name__ == "__main__":
    unittest.main()
