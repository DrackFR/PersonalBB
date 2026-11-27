"""DG-7 QuantLib pricers (pack "pricing"): CDSW, bond theoretical value, SWPM, OVML exotics.

Reference values: Haug, "The Complete Guide to Option Pricing Formulas" (barrier, cash-or-nothing, geometric Asian —
the same tables QuantLib's own test-suite uses), Hull (American put S=K=50, r=10 %, σ=40 %, 5 months ≈ 4.28; CDS
example: λ=2 %, R=40 %, r=5 %, annual premiums, mid-period defaults → 124 bp), Black-Scholes closed form, and the
app's own DU/252 engine (bonds.py) and DI1 interpolation (futures.interp_flat_forward). Pack tests skip without it."""

import _isolation  # noqa: F401  (must precede personalbb_worker imports)

import math
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import app, bonds, calendar_br, futures, packs, pricing, qlcore

HAVE = qlcore.have(qlcore.PRICING)
REF = date(2026, 11, 26)
DI_PTS = [(21, 0.149), (252, 0.142), (504, 0.135), (1008, 0.132), (2016, 0.134)]


def _ncdf(x):
    return 0.5 * math.erfc(-x / math.sqrt(2))


def bs(call, s, k, t, r, q, v):
    d1 = (math.log(s / k) + (r - q + v * v / 2) * t) / (v * math.sqrt(t))
    d2 = d1 - v * math.sqrt(t)
    if call:
        return s * math.exp(-q * t) * _ncdf(d1) - k * math.exp(-r * t) * _ncdf(d2)
    return k * math.exp(-r * t) * _ncdf(-d2) - s * math.exp(-q * t) * _ncdf(-d1)


class Guards(unittest.TestCase):
    def test_routes_registered(self):
        pats = {p for p, *_ in app.ROUTES_GET}
        for p in (r"^/api/cdsw$", r"^/api/qlbond$", r"^/api/swpm$", r"^/api/ovx$"):
            self.assertIn(p, pats)

    def test_pack_missing_is_424(self):
        with mock.patch.object(qlcore, "have", return_value=False), mock.patch.object(qlcore, "_known", return_value=False):
            for h, q in ((pricing.h_cdsw, {"spread_bp": "100", "curve": "flat", "rate": "4"}),
                         (pricing.h_swpm, {"type": "sofr", "curve": "flat", "rate": "4"}),
                         (pricing.h_ovx, {"spot": "100", "strike": "100", "vol": "20", "years": "1"}),
                         (pricing.h_qlbond, {"maturity": "2030-01-01", "curve": "flat", "curve_rate": "13"})):
                with self.assertRaises(packs.PackMissing) as cm:
                    h(q)
                self.assertEqual(cm.exception.status, 424)
                self.assertEqual(cm.exception.payload["pack"], "pricing")

    def test_known_pack_uses_packs_require(self):
        with mock.patch.object(qlcore, "_known", return_value=True), \
                mock.patch.object(packs, "require", side_effect=packs.PackMissing("pricing", {}, "x")) as req:
            with self.assertRaises(packs.PackMissing):
                qlcore.need("pricing")
            req.assert_called_once_with("pricing")


@unittest.skipUnless(HAVE, "pack 'pricing' (QuantLib) not installed")
class Curves(unittest.TestCase):
    def test_di_curve_is_the_apps_flat_forward(self):
        h, info = qlcore.br_curve_from_points(REF, DI_PTS)
        for du in (10, 100, 252, 400, 700, 1500, 2016):
            d = calendar_br.add_business_days(REF, du)
            self.assertAlmostEqual(h.discount(qlcore.qdate(d)) ** (-252 / du) - 1, futures.interp_flat_forward(DI_PTS, du), 12)
        self.assertEqual(info["points"], 5)
        self.assertIn("DU/252", info["day_count"])

    def test_bespoke_calendar_matches_calendar_br(self):
        cal = qlcore.br_calendar()
        for d in (date(2026, 12, 25), date(2027, 2, 8), date(2027, 2, 9), date(2027, 4, 21), date(2027, 11, 20),
                  date(2027, 3, 26), date(2027, 6, 1)):
            self.assertEqual(cal.isBusinessDay(qlcore.qdate(d)), calendar_br.is_business_day(d), d)
        self.assertEqual(qlcore.bus252().dayCount(qlcore.qdate(REF), qlcore.qdate(date(2028, 1, 3))),
                         calendar_br.business_days(REF, date(2028, 1, 3)))

    def test_us_par_bootstrap_reprices_par_bonds(self):
        ref = date(2026, 11, 30)
        pts = [(0.5, 0.042), (1, 0.040), (2, 0.038), (5, 0.039), (10, 0.042), (30, 0.046)]
        h, info = qlcore.us_curve_from_par(ref, pts)
        Q = qlcore.ql()
        cal = Q.UnitedStates(Q.UnitedStates.GovernmentBond)
        qref = qlcore.ref_date(ref)
        for years, y in pts:
            mat = cal.advance(qref, Q.Period(int(years * 12), Q.Months))
            sched = Q.Schedule(qref, mat, Q.Period(Q.Semiannual), cal, Q.Unadjusted, Q.Unadjusted,
                               Q.DateGeneration.Backward, False)
            b = Q.FixedRateBond(0, 100.0, sched, [y], Q.ActualActual(Q.ActualActual.ISMA), Q.Unadjusted)
            b.setPricingEngine(Q.DiscountingBondEngine(h))
            self.assertAlmostEqual(b.cleanPrice(), 100.0, 6)
        self.assertEqual(info["points"], 6)


    def test_cmt_short_tenors_and_pricing_on_a_later_day(self):
        """CMT has 1M, 1.5M, 2M… (one pillar each), and the curve is dated the last CMT day while pricing is today."""
        pts = [(1 / 12, 0.043), (1.5 / 12, 0.0432), (2 / 12, 0.0433), (0.25, 0.0435), (4 / 12, 0.0436), (0.5, 0.044),
               (1, 0.042), (2, 0.040), (5, 0.041), (10, 0.044), (30, 0.047)]
        h, info = qlcore.us_curve_from_par(date(2026, 11, 25), pts)
        self.assertEqual(info["points"], 11)
        from personalbb_worker import qlcds
        r = qlcds.price(spread_bp=150, trade=REF, disc=h, curve_info=info)  # REF = 26 Nov
        self.assertGreater(r["upfront_pct"], 1)
        later = qlcore.anchored(h, REF)
        Q = qlcore.ql()
        d = qlcore.qdate(date(2031, 11, 26))
        self.assertAlmostEqual(later.discount(d), h.discount(d) / h.discount(qlcore.qdate(REF)), 12)

    def test_anchored_di_keeps_flat_forward_nodes(self):
        h, _ = qlcore.br_curve_from_points(REF, DI_PTS)
        st = calendar_br.add_business_days(REF, 3)
        a = qlcore.anchored(h, st)
        self.assertEqual(a.referenceDate(), qlcore.qdate(st))
        for du in (252, 504, 1008):
            d = qlcore.qdate(calendar_br.add_business_days(REF, du))
            self.assertAlmostEqual(a.discount(d), h.discount(d) / h.discount(qlcore.qdate(st)), 12)


@unittest.skipUnless(HAVE, "pack 'pricing' (QuantLib) not installed")
class CDS(unittest.TestCase):
    def setUp(self):
        from personalbb_worker import qlcds
        self.m = qlcds

    def test_hull_textbook_midpoint(self):
        """Hull, Options Futures and Other Derivatives, CDS valuation example: default probability 2 % a year
        conditional on survival (S(t) = 0.98^t), R = 40 %, r = 5 % continuous, annual premiums, defaults mid-year → 124 bp
        (0.0511 / 4.1130)."""
        Q = qlcore.ql()
        td = qlcore.ref_date(date(2027, 1, 4))
        h = Q.DefaultProbabilityTermStructureHandle(Q.FlatHazardRate(td, Q.QuoteHandle(Q.SimpleQuote(-math.log(0.98))), Q.Actual365Fixed()))
        disc = Q.YieldTermStructureHandle(Q.FlatForward(td, 0.05, Q.Actual365Fixed(), Q.Continuous))
        sched = Q.Schedule(td, td + Q.Period(5, Q.Years), Q.Period(Q.Annual), Q.NullCalendar(), Q.Unadjusted,
                           Q.Unadjusted, Q.DateGeneration.Forward, False)
        cds = Q.CreditDefaultSwap(Q.Protection.Buyer, 1.0, 0.01, sched, Q.Unadjusted, Q.Actual365Fixed(), True, True)
        cds.setPricingEngine(Q.MidPointCdsEngine(h, 0.40, disc))
        self.assertAlmostEqual(cds.fairSpread(), 0.0511 / 4.1130, 4)

    def test_par_coupon_gives_zero_upfront_and_triangle(self):
        r = self.m.price(spread_bp=100, coupon_bp=100, trade=REF)
        self.assertLess(abs(r["upfront_pct"]), 0.01)  # < 1 bp of notional
        self.assertAlmostEqual(r["hazard_rate"], 0.01 / 0.6, delta=0.0003)  # credit triangle λ ≈ s / (1 − R)
        self.assertAlmostEqual(r["clean_price"], 100 - r["upfront_pct"], 10)
        self.assertGreater(r["cs01"], 0)  # protection buyer gains when spreads widen
        self.assertTrue(r["curve"] and r["assumptions"] and r["inputs"]["recovery"] == 0.4)

    def test_spread_upfront_round_trip(self):
        a = self.m.price(spread_bp=500, coupon_bp=100, trade=REF)
        b = self.m.price(upfront_pct=a["upfront_pct"], coupon_bp=100, trade=REF)
        self.assertAlmostEqual(b["quoted_spread_bp"], 500, 4)
        self.assertAlmostEqual(b["upfront_pct"], a["upfront_pct"], 8)
        self.assertGreater(a["upfront_pct"], 14)  # (500 − 100) bp × risky duration ≈ 4
        self.assertLess(a["upfront_pct"], 17)

    def test_against_stdlib_legs(self):
        """Flat hazard λ and flat continuous rate: protection ≈ (1−R)·∫λe^{−(λ+r)t}dt, premium ≈ c·Σ τ·DF·S (+accrual)."""
        Q = qlcore.ql()
        r = self.m.price(spread_bp=250, coupon_bp=100, trade=REF, notional=1.0)
        lam = r["hazard_rate"]
        disc, _ = qlcore.flat_curve(REF, 0.04, "USD")
        rc = -math.log(disc.discount(1.0))
        T = Q.Actual365Fixed().yearFraction(qlcore.qdate(REF), qlcore.qdate(date.fromisoformat(r["maturity"])))
        prot = 0.6 * lam / (lam + rc) * (1 - math.exp(-(lam + rc) * T))
        rpv = r["rpv01"] * 1e4  # per unit coupon
        self.assertAlmostEqual(r["pv_at_coupon"], prot - 0.01 * rpv, delta=0.002)


@unittest.skipUnless(HAVE, "pack 'pricing' (QuantLib) not installed")
class Bonds(unittest.TestCase):
    def setUp(self):
        from personalbb_worker import qlbonds
        self.m = qlbonds

    def test_tesouro_on_flat_di_matches_du252_engine(self):
        st = date(2026, 11, 27)
        h, info = qlcore.flat_curve(st, 0.135, "BRL")
        for kind, mat in (("LTN", date(2029, 1, 1)), ("NTN-F", date(2035, 1, 1))):
            r = self.m.tesouro(kind, mat, st, h, info, rate=0.14)
            self.assertAlmostEqual(r["theoretical_pu"], bonds.price(kind, mat, 0.135, st)["pu"], 5)
            self.assertAlmostEqual(r["curve_rate"], 0.135, 9)
            self.assertAlmostEqual(r["z_spread_bp"], (1.14 / 1.135 - 1) * 1e4, 4)
            self.assertAlmostEqual(r["dv01"], bonds.price(kind, mat, 0.135, st)["dv01"], 4)
            self.assertIn("não é BVAL", r["label"]["pt"])

    def test_debentures_at_issue_spread_price_at_par(self):
        h, info = qlcore.br_curve_from_points(REF, DI_PTS)
        mat = date(2031, 11, 26)
        a = self.m.debenture("DI+", mat, REF, h, info, issue_spread=0.015, market_spread=0.015, accrual_start=REF)
        self.assertAlmostEqual(a["price_pct"], 100.0, 8)
        b = self.m.debenture("%CDI", mat, REF, h, info, pct_cdi=1.0, market_spread=0.0, accrual_start=REF)
        self.assertAlmostEqual(b["price_pct"], 100.0, 8)
        c = self.m.debenture("IPCA+", mat, REF, h, info, coupon_real=0.07, real_rate=0.07, market_spread=0.0,
                             accrual_start=REF)
        self.assertAlmostEqual(c["price_pct"], 100.0, 8)
        d = self.m.debenture("DI+", mat, REF, h, info, issue_spread=0.015, price_pct=a["price_pct"] + 1, accrual_start=REF)
        self.assertLess(d["spread_bp"], 150)  # a richer price means a tighter spread
        e = self.m.debenture("%CDI", mat, REF, h, info, pct_cdi=1.10, market_spread=0.0, accrual_start=REF)
        self.assertGreater(e["price_pct"], 100)
        self.assertEqual(len(a["flows"]), 10)

    def test_us_par_bond_and_callable(self):
        st = date(2026, 11, 30)
        h, info = qlcore.flat_curve(st, 0.05, "USD")
        r = self.m.us_bond(coupon=0.05, maturity=date(2031, 11, 28), settle=st, h=h, curve_info=info, ytm=0.05,
                           issue=date(2025, 11, 28))
        self.assertAlmostEqual(r["clean_price"], 100.0, 1)
        self.assertAlmostEqual(r["ytm"], 0.05, 8)
        # z-spread: the semi-annual spread over a 5 % annual curve that reprices the bond ≈ 5 % − 2·(√1.05 − 1)
        self.assertAlmostEqual(r["z_spread_bp"], (0.05 - 2 * (math.sqrt(1.05) - 1)) * 1e4, delta=1.0)
        far = self.m.us_bond(coupon=0.06, maturity=date(2036, 11, 28), settle=st, h=h, curve_info=info, price=101,
                             calls="2031-11-28:200")
        self.assertAlmostEqual(far["oas_bp"], far["z_spread_bp"], delta=3.0)  # a worthless call: OAS ≈ Z
        near = self.m.us_bond(coupon=0.06, maturity=date(2036, 11, 28), settle=st, h=h, curve_info=info, price=101,
                              calls="2028-11-28:100,2031-11-28:100")
        self.assertLess(near["oas_bp"], near["z_spread_bp"])
        self.assertGreater(near["option_value"], 0)


@unittest.skipUnless(HAVE, "pack 'pricing' (QuantLib) not installed")
class Swaps(unittest.TestCase):
    def setUp(self):
        from personalbb_worker import qlswaps
        self.m = qlswaps

    def test_di_pre(self):
        h, info = qlcore.br_curve_from_points(REF, DI_PTS)
        mat = calendar_br.add_business_days(REF, 504)
        par = self.m.di_pre(notional=1e7, maturity=mat, h=h, curve_info=info, ref=REF, points=DI_PTS)
        self.assertAlmostEqual(par["par_rate"], 0.135, 10)
        self.assertAlmostEqual(par["pv"], 0.0, 4)
        off = self.m.di_pre(notional=1e7, maturity=mat, h=h, curve_info=info, ref=REF, fixed=0.13, points=DI_PTS)
        self.assertAlmostEqual(off["pv"], 1e7 * (1 - (1.13 / 1.135) ** 2), 4)
        rec = self.m.di_pre(notional=1e7, maturity=mat, h=h, curve_info=info, ref=REF, fixed=0.13, side="receive",
                            points=DI_PTS)
        self.assertAlmostEqual(rec["pv"], -off["pv"], 6)
        self.assertGreater(off["dv01"], 0)

    def test_sofr_ois_par_and_analytic(self):
        h, info = qlcore.flat_curve(REF, 0.04, "USD")
        r = self.m.sofr_ois(notional=1e7, tenor_years=5, h=h, curve_info=info, ref=REF)
        self.assertAlmostEqual(r["pv"], 0.0, 3)
        self.assertAlmostEqual(r["par_rate"], r["analytic_par_rate"], 9)
        self.assertGreater(r["dv01"], 4000)  # ≈ 1e7 × 4.5 × 1e-4
        self.assertLess(r["dv01"], 5000)
        low = self.m.sofr_ois(notional=1e7, tenor_years=5, h=h, curve_info=info, ref=REF, fixed=0.035)
        self.assertGreater(low["pv"], 0)  # paying 3.5 % fixed when par is 3.95 %
        self.assertEqual(sum(1 for c in low["cashflows"] if c["leg"] == "fixed"), 5)


@unittest.skipUnless(HAVE, "pack 'pricing' (QuantLib) not installed")
class Options(unittest.TestCase):
    def setUp(self):
        from personalbb_worker import qlopts
        self.p = lambda **k: qlopts.price(ref=REF, **k)

    def test_haug_barriers(self):
        for bt, h, want in (("downout", 95, 9.0246), ("upout", 105, 2.6789), ("downin", 95, 7.7627)):
            r = self.p(style="barrier", call=True, spot=100, strike=90, years=0.5, r=0.08, q=0.04, vol=0.25,
                       barrier=h, barrier_type=bt, rebate=3, day_count="act360")
            self.assertAlmostEqual(r["npv"], want, 4)

    def test_haug_cash_or_nothing_and_geometric_asian(self):
        r = self.p(style="digital", call=False, spot=100, strike=80, years=0.75, r=0.06, q=0.06, vol=0.35,
                   digital="cash", cash=10, day_count="act360")
        self.assertAlmostEqual(r["npv"], 2.6710, 4)
        r = self.p(style="asian", call=False, spot=80, strike=85, years=0.25, r=0.05, q=-0.03, vol=0.2,
                   average="geometric", day_count="act360")
        self.assertAlmostEqual(r["npv"], 4.6922, 4)

    def test_european_matches_closed_form(self):
        r = self.p(style="european", call=True, spot=100, strike=100, years=1, r=0.05, q=0.01, vol=0.2)
        t = r["years"]
        self.assertAlmostEqual(r["npv"], bs(True, 100, 100, t, 0.05, 0.01, 0.2), 10)
        d1 = (math.log(1) + (0.05 - 0.01 + 0.02) * t) / (0.2 * math.sqrt(t))
        self.assertAlmostEqual(r["greeks"]["delta"], math.exp(-0.01 * t) * _ncdf(d1), 10)
        self.assertEqual(r["greeks_bumped"], [])

    def test_hull_american_put(self):
        r = self.p(style="american", call=False, spot=50, strike=50, years=5 / 12, r=0.10, q=0.0, vol=0.40)
        self.assertAlmostEqual(r["npv"], 4.28, delta=0.02)
        self.assertAlmostEqual(r["npv"], r["compare"]["baw"], delta=0.02)
        self.assertGreater(r["compare"]["early_exercise_premium"], 0)
        for g in ("delta", "gamma", "vega", "theta", "rho"):
            self.assertIsNotNone(r["greeks"][g], g)

    def test_arithmetic_asian_below_european(self):
        a = self.p(style="asian", call=True, spot=100, strike=100, years=1, r=0.05, q=0.0, vol=0.2, fixings=12)
        e = self.p(style="european", call=True, spot=100, strike=100, years=1, r=0.05, q=0.0, vol=0.2)
        self.assertLess(a["npv"], e["npv"])
        self.assertGreater(a["npv"], 0.4 * e["npv"])


@unittest.skipUnless(HAVE, "pack 'pricing' (QuantLib) not installed")
class Routes(unittest.TestCase):
    def test_handlers_with_flat_curves(self):
        r = pricing.h_cdsw({"spread_bp": "150", "curve": "flat", "rate": "4", "trade": "2026-11-26"})
        self.assertEqual(r["curve"]["name"], "flat")
        self.assertAlmostEqual(r["quoted_spread_bp"], 150)
        r = pricing.h_qlbond({"market": "br", "kind": "LTN", "maturity": "2029-01-01", "curve": "flat", "curve_rate": "13.5",
                              "curve_date": "2026-11-27", "rate": "14"})
        self.assertAlmostEqual(r["theoretical_pu"], bonds.price("LTN", date(2029, 1, 1), 0.135, date(2026, 11, 27))["pu"], 5)
        self.assertAlmostEqual(r["market_rate"], 0.14, 12)
        self.assertAlmostEqual(r["z_spread_bp"], (1.14 / 1.135 - 1) * 1e4, 4)
        r = pricing.h_qlbond({"market": "br", "kind": "DI+", "maturity": "2031-11-26", "curve": "flat", "curve_rate": "13",
                              "curve_date": "2026-11-26", "issue_spread": "1.2", "spread": "1.2", "accrual_start": "2026-11-26"})
        self.assertAlmostEqual(r["price_pct"], 100.0, 6)
        r = pricing.h_qlbond({"market": "us", "coupon": "5", "maturity": "2031-11-28", "ytm": "5", "curve": "flat",
                              "curve_rate": "5", "curve_date": "2026-11-30"})
        self.assertAlmostEqual(r["ytm"], 0.05, 8)
        from personalbb_worker import qlswaps
        with mock.patch.object(qlswaps, "_b3_check", side_effect=AssertionError("no B3 download for a flat curve")):
            r = pricing.h_swpm({"type": "dipre", "curve": "flat", "rate": "13", "curve_date": "2026-11-26",
                                "maturity": "2028-11-27"})
        self.assertAlmostEqual(r["par_rate"], 0.13, 9)
        self.assertIsNone(r["check"])
        with mock.patch.object(qlcore, "_ust_live", side_effect=LookupError("offline in tests")):
            r = pricing.h_swpm({"type": "sofr", "curve": "flat", "rate": "4", "curve_date": "2026-11-26", "tenor": "3"})
        self.assertAlmostEqual(r["pv"], 0.0, 3)
        r = pricing.h_ovx({"style": "barrier", "type": "call", "spot": "100", "strike": "90", "years": "0.5", "r": "8",
                           "q": "4", "vol": "25", "barrier": "95", "barrier_type": "downout", "rebate": "3",
                           "day_count": "act360"})
        self.assertAlmostEqual(r["npv"], 9.0246, 4)
        with self.assertRaises(ValueError):
            pricing.h_ovx({"style": "barrier", "spot": "100", "strike": "90", "years": "0.5", "vol": "25",
                           "barrier_type": "sideways"})
        with self.assertRaises(ValueError):
            pricing.h_cdsw({"curve": "flat", "rate": "4"})  # neither spread nor upfront


if __name__ == "__main__":
    unittest.main()
