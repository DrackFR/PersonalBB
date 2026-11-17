"""OSTR: payoff and breakevens of every template by hand, PoP of a spread vs the closed-form lognormal, calendar valuation
at the short expiry, missing data -> null, automatic leg selection with liquidity filters, and the route end to end on
the DEMO3 fixture chain (B3 path) and on a Cboe-shaped payload (US path, no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import contextlib
import json
import math
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, fixtures, optagg, options, optstrat
from personalbb_worker.calendar_br import business_days

SETTLE = date(2026, 11, 10)
EXP = "2026-12-18"
EXP2 = "2027-01-15"


def L(kind, qty, K, premium, iv=0.30, expiry=EXP):
    return {"kind": kind, "qty": qty, "strike": float(K), "expiry": expiry, "premium": premium, "iv": iv}


def run(legs, spot=100.0, r=0.10, sigma=0.30, drift="rn", **kw):
    return optstrat.analyse(legs, spot=spot, r=r, q=0.0, settle=SETTLE, market="BR", sigma=sigma, drift=drift, **kw)


def hand_payoff(legs, S):
    return sum(x["qty"] * (optstrat.intrinsic(x["kind"], x["strike"], S) - x["premium"]) for x in legs)


def N(x):
    return 0.5 * math.erfc(-x / math.sqrt(2))


class TemplatePayoffTest(unittest.TestCase):
    """(legs, net premium, breakevens, max profit, max loss) worked out on paper."""

    CASES = {
        "bull_call": ([L("call", 1, 95, 6), L("call", -1, 105, 2)], 4, [99], 6, -4),
        "bear_put": ([L("put", 1, 105, 6), L("put", -1, 95, 2)], 4, [101], 6, -4),
        "bear_call": ([L("call", -1, 100, 5), L("call", 1, 110, 1)], -4, [104], 4, -6),
        "bull_put": ([L("put", -1, 100, 5), L("put", 1, 90, 1)], -4, [96], 4, -6),
        "straddle": ([L("call", 1, 100, 5), L("put", 1, 100, 4)], 9, [91, 109], None, -9),
        "strangle": ([L("put", 1, 95, 2), L("call", 1, 105, 3)], 5, [90, 110], None, -5),
        "iron_condor": ([L("put", -1, 95, 3), L("put", 1, 90, 1), L("call", -1, 105, 3), L("call", 1, 110, 1)],
                        -4, [91, 109], 4, -1),
        "iron_butterfly": ([L("call", -1, 100, 5), L("put", -1, 100, 5), L("put", 1, 90, 1), L("call", 1, 110, 1)],
                           -8, [92, 108], 8, -2),
        "butterfly_call": ([L("call", 1, 90, 11), L("call", -2, 100, 5), L("call", 1, 110, 1)], 2, [92, 108], 8, -2),
        "butterfly_put": ([L("put", 1, 90, 1), L("put", -2, 100, 5), L("put", 1, 110, 11)], 2, [92, 108], 8, -2),
        "short_straddle": ([L("call", -1, 100, 5), L("put", -1, 100, 4)], -9, [91, 109], 9, None),
    }

    def test_each_template(self):
        for name, (legs, net, bes, mx, mn) in self.CASES.items():
            with self.subTest(name):
                a = run(legs)
                m = a["metrics"]
                self.assertAlmostEqual(m["net_premium"], net)
                self.assertEqual(len(m["breakevens"]), len(bes))
                for got, want in zip(m["breakevens"], bes):
                    self.assertAlmostEqual(got, want, places=6)
                self.assertEqual(m["extremes_basis"], "exact")
                if mx is None:
                    self.assertIsNone(m["max_profit"])
                    self.assertTrue(m["unbounded_profit"])
                else:
                    self.assertAlmostEqual(m["max_profit"], mx, places=9)
                if mn is None:
                    self.assertIsNone(m["max_loss"])
                    self.assertTrue(m["unbounded_loss"])
                else:
                    self.assertAlmostEqual(m["max_loss"], mn, places=9)
                exp = next(c for c in a["curves"] if c["key"] == "expiry")
                for S, v in zip(a["grid"], exp["pnl"]):
                    self.assertAlmostEqual(v, hand_payoff(legs, S), places=9)

    def test_curve_dates_and_today_is_model_value(self):
        legs = self.CASES["bull_call"][0]
        a = run(legs)
        self.assertEqual([c["key"] for c in a["curves"]], ["today", "mid", "pre", "expiry"])
        pre = next(c for c in a["curves"] if c["key"] == "pre")
        self.assertEqual(pre["du_left"], 1)
        self.assertEqual(pre["date"], "2026-12-17")
        today = a["curves"][0]
        T = business_days(SETTLE, date.fromisoformat(EXP)) / 252
        i = a["grid"].index(100.0)
        want = options.bs_price(100, 95, T, 0.10, 0.30, "call") - 6 - (options.bs_price(100, 105, T, 0.10, 0.30, "call") - 2)
        self.assertAlmostEqual(today["pnl"][i], want, places=9)

    def test_fees_and_scale(self):
        legs = self.CASES["bull_call"][0]
        a = run(legs, fee_rate=0.001340, scale=100)
        fee = (6 + 2) * 0.001340
        self.assertAlmostEqual(a["metrics"]["fees"], fee)
        self.assertAlmostEqual(a["metrics"]["breakevens"][0], 99 + fee, places=6)
        self.assertAlmostEqual(a["totals"]["max_loss"], (-4 - fee) * 100)


class PopTest(unittest.TestCase):
    def test_spread_pop_and_expectation_vs_closed_form(self):
        legs = TemplatePayoffTest.CASES["bull_call"][0]
        S, r, sig = 100.0, 0.10, 0.30
        T = business_days(SETTLE, date.fromisoformat(EXP)) / 252
        for drift, mu in (("rn", math.log1p(0.10)), ("zero", 0.0)):
            with self.subTest(drift):
                a = run(legs, r=math.log1p(0.10), sigma=sig, drift=drift)
                d2 = (math.log(S / 99) + (mu - 0.5 * sig * sig) * T) / (sig * math.sqrt(T))
                self.assertAlmostEqual(a["pop"]["pop"], N(d2), places=10)
                F = S * math.exp(mu * T)
                sd = sig * math.sqrt(T)

                def ec(K):
                    d1 = (math.log(F / K) + 0.5 * sd * sd) / sd
                    return F * N(d1) - K * N(d1 - sd)
                want = ec(95) - ec(105) - 4
                self.assertAlmostEqual(a["pop"]["expected_pnl"], want, places=10)
                self.assertEqual(a["pop"]["expected_basis"], "closed_form")
                quad = optstrat.expected_pnl(lambda x: hand_payoff(legs, x), S, mu, sig, T)
                self.assertAlmostEqual(quad, want, delta=1e-4)   # the quadrature used for calendars agrees
                self.assertAlmostEqual(optstrat.closed_form_expected(legs, S, mu, sig, T), want, places=10)
                lo, hi = a["pop"]["range_1sd"]
                self.assertAlmostEqual(math.log(hi / lo), 2 * sd)

    def test_condor_pop_is_mass_between_breakevens(self):
        legs = TemplatePayoffTest.CASES["iron_condor"][0]
        a = run(legs, r=0.05, sigma=0.25)
        T = a["pop"]["t"]
        mu = 0.05
        sd = 0.25 * math.sqrt(T)

        def p_above(K):   # independent N(d2) = P(S_T > K) under the lognormal
            return N((math.log(100 / K) + (mu - 0.5 * 0.25 ** 2) * T) / sd)
        self.assertAlmostEqual(a["pop"]["pop"], p_above(91) - p_above(109), places=10)

    def test_zero_cost_spread_plateau(self):
        """P&L exactly 0 over [0, 100] (typed zero premiums): the plateau's edge is the breakeven, PoP = P(S_T > 100)."""
        legs = [L("call", 1, 100, 0.0), L("call", -1, 105, 0.0)]
        r, sig = 0.10, 0.30
        a = run(legs, r=r, sigma=sig)
        self.assertEqual(a["metrics"]["breakevens"], [100.0])
        T = a["pop"]["t"]
        want = N((math.log(100 / 100) + (r - 0.5 * sig * sig) * T) / (sig * math.sqrt(T)))
        self.assertAlmostEqual(a["pop"]["pop"], want, places=10)
        self.assertLess(a["pop"]["pop"], 0.6)

    def test_credit_equal_to_width_plateau(self):
        """Credit = width: max loss exactly 0 below the long strike (float noise included); PoP = P(S_T > 95)."""
        legs = [L("put", -1, 100, 5.7), L("put", 1, 95, 0.7)]
        a = run(legs, r=0.05, sigma=0.25)
        self.assertEqual(len(a["metrics"]["breakevens"]), 1)
        self.assertAlmostEqual(a["metrics"]["breakevens"][0], 95.0, places=6)
        self.assertAlmostEqual(a["metrics"]["max_loss"], 0.0, places=9)
        T = a["pop"]["t"]
        want = N((math.log(100 / 95) + (0.05 - 0.5 * 0.25 ** 2) * T) / (0.25 * math.sqrt(T)))
        self.assertAlmostEqual(a["pop"]["pop"], want, places=10)

    def test_breakevens_zero_runs(self):
        xs = [0, 1, 2, 3, 4, 5]
        self.assertEqual(optstrat.breakevens(xs, [-1, 0, 0, 1, 1, 1]), [1, 2])
        self.assertEqual(optstrat.breakevens(xs, [0, 0, 0, 1, 1, 1]), [2])
        self.assertEqual(optstrat.breakevens(xs, [1, 1, 0, 0, 0, 0]), [2])
        self.assertEqual(optstrat.breakevens(xs, [-1, 0, 1, 1, 1, 1]), [1])
        self.assertEqual(optstrat.breakevens(xs, [-1, -1, 1, 1, -1, -1]), [1.5, 3.5])
        self.assertEqual(optstrat.breakevens(xs, [0, 0, 0, 0, 0, 0]), [])

    def test_no_vol_or_rate_gives_null_with_reason(self):
        legs = TemplatePayoffTest.CASES["bull_call"][0]
        a = run(legs, sigma=None)
        self.assertIsNone(a["pop"]["pop"])
        self.assertIn("volatilidade", a["pop"]["reason"]["pt"])
        self.assertIn("volatility", a["pop"]["reason"]["en"])
        a = run(legs, r=None, drift="rn")
        self.assertIsNone(a["pop"]["pop"])
        self.assertIsNone(a["greeks"])
        # expiry payoff needs no IV nor rate for single-expiry legs
        self.assertEqual(a["metrics"]["breakevens"], [99])
        self.assertIsNone(a["curves"][0]["pnl"])
        a = run(legs, r=None, drift="zero")
        self.assertIsNotNone(a["pop"]["pop"])


class CalendarTest(unittest.TestCase):
    def test_long_leg_valued_with_own_iv_at_short_expiry(self):
        legs = [L("call", -1, 100, 3.0, iv=0.30, expiry=EXP), L("call", 1, 100, 5.0, iv=0.35, expiry=EXP2)]
        r = 0.10
        a = run(legs, r=r)
        exp = next(c for c in a["curves"] if c["key"] == "expiry")
        self.assertEqual(exp["date"], EXP)
        T_rem = business_days(date.fromisoformat(EXP), date.fromisoformat(EXP2)) / 252
        for S in (90.0, 100.0, 112.5):
            want = -(max(0.0, S - 100) - 3.0) + (options.bs_price(S, 100, T_rem, r, 0.35, "call") - 5.0)
            got = optstrat.pnl_at(legs, S, date.fromisoformat(EXP), r, 0.0, business_days)
            self.assertAlmostEqual(got, want, places=10)
        i = a["grid"].index(100.0)
        self.assertAlmostEqual(exp["pnl"][i], 3.0 - 5.0 + options.bs_price(100, 100, T_rem, r, 0.35, "call"), places=10)
        m = a["metrics"]
        self.assertEqual(m["extremes_basis"], "grid")
        self.assertFalse(m["unbounded_profit"] or m["unbounded_loss"])
        self.assertEqual(len(m["breakevens"]), 2)
        self.assertAlmostEqual(m["max_loss"], -2.0, places=2)  # both legs worthless as S -> 0: lose the debit
        self.assertFalse(a["single_expiry"])

    def test_calendar_pop_and_expectation_vs_monte_carlo(self):
        """Calendar PoP / expected P&L (grid breakevens + quadrature) against a seeded Monte Carlo of S_T and a hand
        valuation at the short expiry (short leg intrinsic, long leg BS with its own IV)."""
        import random
        legs = [L("call", -1, 100, 3.0, iv=0.30, expiry=EXP), L("call", 1, 100, 5.0, iv=0.35, expiry=EXP2)]
        r, sig = 0.10, 0.30
        a = run(legs, r=r, sigma=sig)
        T = a["pop"]["t"]
        T_rem = business_days(date.fromisoformat(EXP), date.fromisoformat(EXP2)) / 252

        def pnl(S):
            return -(max(0.0, S - 100) - 3.0) + (options.bs_price(S, 100, T_rem, r, 0.35, "call") - 5.0)
        rng = random.Random(20261110)
        n, wins, tot = 100_000, 0, 0.0
        m, sd = (r - 0.5 * sig * sig) * T, sig * math.sqrt(T)
        for _ in range(n // 2):
            z = rng.gauss(0.0, 1.0)
            for zz in (z, -z):   # antithetic pairs
                v = pnl(100 * math.exp(m + sd * zz))
                wins += v > 0
                tot += v
        self.assertAlmostEqual(a["pop"]["pop"], wins / n, delta=0.006)        # ~4 standard errors
        self.assertAlmostEqual(a["pop"]["expected_pnl"], tot / n, delta=0.02)
        self.assertEqual(a["pop"]["expected_basis"], "quadrature")

    def test_calendar_without_far_iv_is_null(self):
        legs = [L("call", -1, 100, 3.0, expiry=EXP), L("call", 1, 100, 5.0, iv=None, expiry=EXP2)]
        a = run(legs)
        self.assertTrue(all(c["pnl"] is None for c in a["curves"]))
        self.assertIsNone(a["metrics"]["max_loss"])
        self.assertIsNone(a["pop"]["pop"])
        self.assertIsNotNone(a["metrics"]["reason"])


class MissingDataTest(unittest.TestCase):
    def test_missing_premium_never_zero(self):
        legs = [L("call", 1, 95, None), L("call", -1, 105, 2)]
        a = run(legs)
        self.assertIsNone(a["metrics"]["net_premium"])
        self.assertIsNone(a["metrics"]["fees"])
        self.assertTrue(all(c["pnl"] is None for c in a["curves"]))
        self.assertIsNone(a["pop"]["pop"])
        self.assertIsNone(a["totals"]["max_loss"])

    def test_priced_leg_flags(self):
        row = {"symbol": "X", "side": "call", "strike": 10.0, "expiry": EXP, "price_used": None, "price_basis": None,
               "iv": None, "iv_source": None, "bid": None, "ask": None, "mid": None, "oi": None, "vol_session": None,
               "age_du": 9, "spread_pct": None, "quote_date": "2026-10-28", "delta": None, "style": None}
        leg = optstrat.priced_leg("call", 1, row, mode="auto")
        self.assertIsNone(leg["premium"])
        self.assertIsNone(leg["iv"])
        self.assertEqual(set(leg["flags"]), {"no_price", "no_iv", "idle", "no_oi"})
        leg = optstrat.priced_leg("call", -1, {**row, "bid": 0.5, "ask": 0.7}, mode="cross")
        self.assertEqual((leg["premium"], leg["price_basis"]), (0.5, "bid"))
        leg = optstrat.priced_leg("call", 1, {**row, "bid": 0.5}, mode="cross")
        self.assertIsNone(leg["premium"])   # no ask: a long leg cannot be bought at the cross

    def test_user_premium_backs_out_iv(self):
        T = business_days(SETTLE, date.fromisoformat(EXP)) / 252
        px = options.bs_price(100, 100, T, 0.1, 0.42, "put")
        leg = optstrat.priced_leg("put", 1, None, mode="auto", user={"strike": 100, "expiry": EXP, "premium": px},
                                  spot=100, r=0.1, settle=SETTLE, sessions=business_days)
        self.assertAlmostEqual(leg["iv"], 0.42, places=6)
        self.assertEqual(leg["iv_source"], "inverted_user_premium")
        self.assertIn("not_in_chain", leg["flags"])


def cand(side, K, delta, iv=0.3, oi=1000.0, age=0, price=1.0, expiry=EXP, vol=100.0):
    return {"symbol": f"{side[0]}{K}", "side": side, "strike": float(K), "expiry": expiry, "style": None, "lot": 100,
            "close": price, "bid": price - 0.05 if price else None, "ask": price + 0.05 if price else None,
            "mid": price, "price_used": price, "price_basis": "close" if price else None, "quote_date": "2026-11-10",
            "iv": iv, "iv_source": "own" if iv else None, "iv_reason": None if iv else "no_price", "delta": delta,
            "oi": oi, "vol_session": vol, "age_du": age, "spread_pct": 0.05, "du": 27, "trade_date": "2026-11-10",
            "market": "BR"}


class SelectionTest(unittest.TestCase):
    def setUp(self):
        self.rows = [cand("put", 80, -0.05), cand("put", 85, -0.10), cand("put", 90, -0.21), cand("put", 95, -0.35),
                     cand("put", 100, -0.5), cand("call", 100, 0.5), cand("call", 105, 0.33), cand("call", 110, 0.19),
                     cand("call", 115, 0.09), cand("call", 120, 0.04),
                     cand("call", 125, 0.02, oi=None), cand("put", 75, -0.02, iv=None, price=None),
                     cand("call", 130, 0.01, age=12)]
        self.p = optstrat.params({})

    def test_filters(self):
        p = optstrat.params({"min_oi": "1"})
        ok, dropped = optstrat.eligible(self.rows, p)
        self.assertEqual(dropped, {"no_price": 1, "low_oi": 1, "stale": 1})
        self.assertEqual(len(ok), 10)
        ok, dropped = optstrat.eligible(self.rows, optstrat.params({"max_age": "off"}))
        self.assertEqual(dropped, {"no_price": 1})

    def test_iron_condor_by_delta_and_wings(self):
        ok, _ = optstrat.eligible(self.rows, self.p)
        sl = optstrat.select_legs("iron_condor", "long", ok, [EXP], 100.0, self.p)
        got = sorted((x["kind"], x["qty"], x["row"]["strike"]) for x in sl["legs"])
        # |delta| 0.20 -> put 90 (0.21), call 110 (0.19); wings 5% of spot = 5 beyond
        self.assertEqual(got, [("call", -1, 110.0), ("call", 1, 115.0), ("put", -1, 90.0), ("put", 1, 85.0)])
        sl = optstrat.select_legs("iron_condor", "short", ok, [EXP], 100.0, optstrat.params({"delta": "0.10", "wing": "0.10"}))
        got = sorted((x["kind"], x["qty"], x["row"]["strike"]) for x in sl["legs"])
        # |delta| 0.10 -> put 85, call 115 (0.09); wings 10%: put 75 has no price -> 80; call 125 (OI unknown, no
        # min_oi) ; dir=short flips every quantity
        self.assertEqual(got, [("call", -1, 125.0), ("call", 1, 115.0), ("put", -1, 80.0), ("put", 1, 85.0)])

    def test_straddle_atm_and_otm_strangle(self):
        ok, _ = optstrat.eligible(self.rows, self.p)
        sl = optstrat.select_legs("straddle", "long", ok, [EXP], 101.0, self.p)
        self.assertEqual({(x["kind"], x["row"]["strike"]) for x in sl["legs"]}, {("call", 100.0), ("put", 100.0)})
        sl = optstrat.select_legs("strangle", "long", ok, [EXP], 100.0, optstrat.params({"sel": "otm", "otm": "0.10"}))
        self.assertEqual({(x["kind"], x["row"]["strike"]) for x in sl["legs"]}, {("call", 110.0), ("put", 90.0)})

    def test_no_eligible_wing_is_an_error(self):
        ok, _ = optstrat.eligible(self.rows, self.p)
        with self.assertRaises(LookupError):
            optstrat.select_legs("bull_call", "long", ok, [EXP], 100.0, optstrat.params({"sel": "otm", "otm": "0.25"}))

    def test_default_body_moves_to_a_strike_that_has_a_wing(self):
        # two sessions before expiry only the strikes around the spot still have a price: the 0.20-delta put is the
        # lowest one listed, so the default body moves up one strike (and says so) instead of failing on the wing
        rows = [cand("put", 95, -0.11), cand("put", 100, -0.37), cand("put", 105, -0.73),
                cand("call", 95, 0.90), cand("call", 100, 0.63), cand("call", 105, 0.26), cand("call", 110, 0.05)]
        sl = optstrat.select_legs("iron_condor", "long", rows, [EXP], 101.0, self.p)
        got = sorted((x["kind"], x["qty"], x["row"]["strike"]) for x in sl["legs"])
        self.assertEqual(got, [("call", -1, 105.0), ("call", 1, 110.0), ("put", -1, 100.0), ("put", 1, 95.0)])
        self.assertEqual(len(sl["notes"]), 1)
        self.assertIn("95", sl["notes"][0]["en"])
        # butterfly: the body needs a strike on both sides
        sl = optstrat.select_legs("butterfly_put", "long", rows[:3], [EXP], 94.0, self.p)
        self.assertEqual([x["row"]["strike"] for x in sl["legs"]], [95.0, 100.0, 105.0])
        # a chain with room keeps the plain pick and adds no note
        ok, _ = optstrat.eligible(self.rows, self.p)
        self.assertEqual(optstrat.select_legs("iron_condor", "long", ok, [EXP], 100.0, self.p)["notes"], [])
        # a strike the user asked for is not moved: the missing wing stays an error
        with self.assertRaises(LookupError):
            optstrat.select_legs("iron_condor", "long", rows, [EXP], 101.0, optstrat.params({"delta": "0.11"}))
        # and with no strike that has room there is nothing to move to
        with self.assertRaises(LookupError):
            optstrat.select_legs("bull_put", "long", rows[:1], [EXP], 101.0, self.p)

    def test_calendar_needs_second_expiry(self):
        rows = self.rows + [cand("call", 100, 0.52, expiry=EXP2), cand("call", 105, 0.40, expiry=EXP2)]
        ok, _ = optstrat.eligible(rows, self.p)
        sl = optstrat.select_legs("calendar_call", "long", ok, [EXP, EXP2], 100.0, self.p)
        self.assertEqual([(x["qty"], x["row"]["expiry"], x["row"]["strike"]) for x in sl["legs"]],
                         [(-1, EXP, 100.0), (1, EXP2, 100.0)])


class ContractTest(unittest.TestCase):
    def test_b3_multiplier_sets_the_size_unit(self):
        one = optstrat.br_contract({"multiplier": 1.0, "check": "confirmed", "ratio": 1.0, "n": 5}, [100])
        self.assertEqual((one["size_default"], one["multiplier"]), (100.0, 1.0))
        self.assertIn("opções", one["size_unit"]["pt"])
        hundred = optstrat.br_contract({"multiplier": 100.0, "check": "detected_100", "ratio": 100.2, "n": 5}, [100])
        # contracts of 100 shares: default size 1 contract -> scale 100 shares, not 100 lots x 100
        self.assertEqual(hundred["size_default"] * hundred["multiplier"], 100.0)
        self.assertIn("contracts", hundred["size_unit"]["en"])


class HistVolTest(unittest.TestCase):
    def test_hist_vol(self):
        closes = [100 * math.exp(0.01 * (1 if i % 2 else -1)) for i in range(70)]
        v = optstrat.hist_vol(closes)
        rets = [math.log(closes[i] / closes[i - 1]) for i in range(len(closes) - 63, len(closes))]
        m = sum(rets) / 63
        self.assertAlmostEqual(v, math.sqrt(sum((x - m) ** 2 for x in rets) / 62 * 252))
        self.assertIsNone(optstrat.hist_vol(closes[:30]))


class FixtureRouteTest(unittest.TestCase):
    """B3 path end to end on the DEMO3 synthetic chain (no network)."""

    def setUp(self):
        self.p = mock.patch.object(config, "MODE", "fixtures")
        self.p.start()

    def tearDown(self):
        self.p.stop()

    @staticmethod
    def pinned(day):
        """The fixture bars (and so the chain's session, spot and expiries) are generated up to date.today()."""
        class Pinned(date):
            @classmethod
            def today(cls):
                return day
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(fixtures, "date", Pinned))
        stack.enter_context(mock.patch.object(optagg, "_today", lambda: day))
        return stack

    def test_every_template(self):
        self.every_template()

    def test_every_template_around_a_monthly_expiry(self):
        # 2026-11-19 is the November B3 expiry (the third Friday, the 20th, is a holiday). Mid-cycle; two and one
        # sessions before it (far strikes have no price left: on 2026-11-17 the 0.20-delta put of the iron condor was
        # the lowest strike listed and the screen failed for want of a wing); the expiry day and the days after it
        # (the chain rolls to December); and the same around the December expiry.
        cases = {"2026-11-10": "2026-11-19", "2026-11-17": "2026-11-19", "2026-11-18": "2026-11-19",
                 "2026-11-19": "2026-12-18", "2026-11-20": "2026-12-18", "2026-11-23": "2026-12-18",
                 "2026-12-17": "2026-12-18", "2026-12-18": "2027-01-15", "2026-12-21": "2027-01-15"}
        for day, first in cases.items():
            with self.subTest(day), self.pinned(date.fromisoformat(day)):
                self.assertEqual(options.fixture_market()["expirations"][0], first)
                self.every_template(first)
        with self.pinned(date(2026, 11, 17)):
            v = optstrat.h_ostr({"template": "iron_condor"}, "DEMO3")
            self.assertEqual(v["settle"], "2026-11-17")
            ks = [x["strike"] for x in v["legs"]]
            self.assertEqual(len(set(ks)), 4)
            self.assertEqual(ks, sorted(ks))
            self.assertTrue(v["selection"]["notes"])     # the put body was moved, and the screen says so

    def every_template(self, first=None):
        for tpl in optstrat.TEMPLATES:
            with self.subTest(tpl):
                v = optstrat.h_ostr({"template": tpl}, "DEMO3")
                if first:
                    self.assertEqual(v["expiries"][0], first)
                self.assertEqual(v["market"], "BR")
                self.assertTrue(v["legs"])
                self.assertTrue(all(x["premium"] is not None and x["iv"] for x in v["legs"]))
                self.assertIsNotNone(v["pop"]["pop"])
                self.assertEqual(v["contract"]["size"], 100.0)
                self.assertEqual(v["contract"]["scale"], 100.0)
                self.assertIn("FIXTURE", v["source"])
                self.assertEqual(len(v["expiries"]), 2 if optstrat.TEMPLATES[tpl]["two"] else 1)
                json.dumps(v, allow_nan=False)   # the HTTP layer serialises it as is

    def test_edited_legs_and_hv_mode_fallback(self):
        v = optstrat.h_ostr({"template": "straddle"}, "DEMO3")
        legs = [{"kind": x["kind"], "qty": x["qty"] * 2, "strike": x["strike"], "expiry": x["expiry"]} for x in v["legs"]]
        legs[0]["premium"] = 0.77
        w = optstrat.h_ostr({"legs": json.dumps(legs), "vol": "0.4", "drift": "zero", "fees": "b3"}, "DEMO3")
        self.assertEqual(w["template"], "custom")
        self.assertEqual(w["selection"]["method"], "user")
        self.assertEqual(w["legs"][0]["premium"], 0.77)
        self.assertEqual(w["legs"][0]["price_basis"], "user")
        self.assertEqual(w["pop"]["sigma"], 0.4)
        self.assertGreater(w["metrics"]["fees"], 0)
        self.assertIn("B3", w["fees"]["source"])

    def test_edited_legs_on_three_expiries_keep_their_quotes(self):
        fx = options.fixture_market()
        exps = fx["expirations"][:3]
        self.assertEqual(len(exps), 3)
        legs = [{"kind": "call", "qty": q, "strike": 17.0, "expiry": e} for q, e in zip((-1, 2, -1), exps)]
        v = optstrat.h_ostr({"legs": json.dumps(legs)}, "DEMO3")
        self.assertEqual(sorted(v["expiries"]), exps)
        for x in v["legs"]:
            self.assertNotIn("not_in_chain", x["flags"], x["expiry"])
            self.assertIsNotNone(x["symbol"])

    def test_bad_params(self):
        for q in ({"template": "nope"}, {"drift": "up"}, {"price": "last"}, {"legs": "[{"}, {"template": "custom"}):
            with self.subTest(q), self.assertRaises(ValueError):
                optstrat.h_ostr(q, "DEMO3")


def cboe_payload(q: float = 0.0) -> dict:
    pl = {"timestamp": "2026-11-10 21:04:32", "symbol": "XYZ", "data": {
        "symbol": "XYZ", "current_price": 100.0, "close": 100.0, "bid": 99.9, "ask": 100.1,
        "last_trade_time": "2026-11-10T16:00:00", "iv30": 30.0, "options": []}}
    T = optstrat.us_sessions(date(2026, 11, 10), date(2026, 12, 18)) / 252
    for k in (90, 95, 100, 105, 110):
        for cp in ("C", "P"):
            px = options.bs_price(100.0, k, T, math.log1p(0.04), 0.25, "call" if cp == "C" else "put", q)
            pl["data"]["options"].append({
                "option": f"XYZ261218{cp}{k * 1000:08d}", "bid": round(px - 0.05, 2), "ask": round(px + 0.05, 2),
                "iv": 0.26, "open_interest": 500, "volume": 20, "delta": 0.5, "last_trade_price": round(px, 2),
                "last_trade_time": "2026-11-10T15:59:00", "prev_day_close": None})
    return pl


CBOE_PAYLOAD = cboe_payload()


class UsRouteTest(unittest.TestCase):
    """US path on a Cboe-shaped payload: own IV from the mid, 100-share contracts, NYSE sessions."""

    def test_straddle_us(self):
        from personalbb_worker.sources import cboe
        raw = {**cboe.parse_chain(CBOE_PAYLOAD), "cboe_symbol": "XYZ", "source": "Cboe", "ingested_at": "t",
               "stale": False}
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(cboe, "raw_chain", lambda s: raw):
            v = optstrat.h_ostr({"template": "straddle", "r": "0.04"}, "XYZ.US")
        self.assertEqual(v["market"], "US")
        self.assertEqual(v["currency"], "US$")
        self.assertEqual(v["contract"]["multiplier"], 100.0)
        self.assertEqual(v["contract"]["check"], "assumed_occ_standard")   # Cboe has no multiplier field
        self.assertIn("ASSUM", v["contract"]["basis"]["pt"])
        self.assertEqual(v["contract"]["scale"], 100.0)
        self.assertEqual({x["strike"] for x in v["legs"]}, {100.0})
        for x in v["legs"]:
            self.assertEqual(x["iv_source"], "own")
            self.assertAlmostEqual(x["iv"], 0.25, delta=0.01)
        self.assertEqual(v["expiries"], ["2026-12-18"])

    def test_us_dividend_yield_used_in_inversion(self):
        """Chain priced with q = 3%: the own IV must be backed out with the same q, so today's curve starts at ~0."""
        from personalbb_worker.sources import cboe
        raw = {**cboe.parse_chain(cboe_payload(q=0.03)), "cboe_symbol": "XYZ", "source": "Cboe", "ingested_at": "t",
               "stale": False}
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(cboe, "raw_chain", lambda s: raw):
            v = optstrat.h_ostr({"template": "straddle", "r": "0.04", "q": "0.03", "price": "mid"}, "XYZ.US")
        for x in v["legs"]:
            self.assertEqual(x["iv_source"], "own")
            self.assertAlmostEqual(x["iv"], 0.25, delta=0.002)
        today = next(c for c in v["curves"] if c["key"] == "today")
        self.assertAlmostEqual(today["pnl"][v["grid"].index(100.0)], 0.0, delta=0.01)

    def test_cboe_iv_rescaled_to_sessions(self):
        from personalbb_worker.sources import cboe
        pl = cboe_payload()
        for o in pl["data"]["options"]:
            if o["option"] == "XYZ261218C00090000":   # bid/ask under intrinsic: our inversion fails
                o.update(bid=5.0, ask=5.1)
        raw = {**cboe.parse_chain(pl), "cboe_symbol": "XYZ", "source": "Cboe", "ingested_at": "t", "stale": False}
        p = optstrat.params({"r": "0.04"})
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(cboe, "raw_chain", lambda s: raw):
            d = optstrat.load_chains("XYZ.US", p)
        row = next(x for x in d["rows"] if x["side"] == "call" and x["strike"] == 90.0)
        settle, exp = date(2026, 11, 10), date(2026, 12, 18)
        T = optstrat.us_sessions(settle, exp) / 252
        self.assertEqual(row["iv_source"], "cboe_rescaled")
        self.assertAlmostEqual(row["iv"], 0.26 * math.sqrt(((exp - settle).days / 365) / T), places=12)
        self.assertAlmostEqual(row["iv"] ** 2 * T, 0.26 ** 2 * (exp - settle).days / 365, places=12)  # same variance


if __name__ == "__main__":
    unittest.main()
