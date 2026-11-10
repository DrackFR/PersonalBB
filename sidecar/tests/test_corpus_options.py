from _isolation import TMP as _TMP  # noqa: F401

# Financial corpus (C10), options: corpus/options.json. Published values (Haug, Hull) plus a grid checked against an
# independent textbook Black-Scholes-Merton implementation written below (statistics.NormalDist, not the product's
# erfc-based helpers).

import itertools
import math
import unittest
from datetime import date
from statistics import NormalDist

from corpus import check, load
from personalbb_worker import options

CASES = load("options")
N = NormalDist()


def ref(S, K, T, r, sigma, kind, q=0.0) -> dict:
    """Textbook BSM (Hull ch. 15/19, Haug 1.1-1.2): price and greeks, theta per year."""
    st = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + sigma * sigma / 2) * T) / st
    d2 = d1 - st
    eq, er = math.exp(-q * T), math.exp(-r * T)
    pdf = math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi)
    gamma = eq * pdf / (S * st)
    vega = S * eq * pdf * math.sqrt(T)
    if kind == "call":
        price = S * eq * N.cdf(d1) - K * er * N.cdf(d2)
        delta = eq * N.cdf(d1)
        theta = -S * eq * pdf * sigma / (2 * math.sqrt(T)) - r * K * er * N.cdf(d2) + q * S * eq * N.cdf(d1)
        rho = K * T * er * N.cdf(d2)
    else:
        price = K * er * N.cdf(-d2) - S * eq * N.cdf(-d1)
        delta = eq * (N.cdf(d1) - 1)
        theta = -S * eq * pdf * sigma / (2 * math.sqrt(T)) + r * K * er * N.cdf(-d2) - q * S * eq * N.cdf(-d1)
        rho = -K * T * er * N.cdf(-d2)
    return {"price": price, "delta": delta, "gamma": gamma, "vega": vega, "theta": theta, "rho": rho}


def grid():
    g = CASES["OPT-GRID"]["inputs"]
    for S, K, T, r, sigma, q, kind in itertools.product(g["S"], g["K"], g["T"], g["r"], g["sigma"], g["q"], g["kind"]):
        yield S, K, T, r, sigma, q, kind


class PublishedValuesTest(unittest.TestCase):
    def test_haug_black_scholes_and_merton(self):
        for c in (CASES["OPT-HAUG-BS"], CASES["OPT-HAUG-MERTON"]):
            i = c["inputs"]
            got = options.bs_price(i["S"], i["K"], i["T"], i["r"], i["sigma"], i["kind"], i["q"])
            check(self, got, c["expected"]["price"], c)
            # the published figure also agrees with the independent reference (sanity of the recalled value)
            check(self, ref(i["S"], i["K"], i["T"], i["r"], i["sigma"], i["kind"], i["q"])["price"], c["expected"]["price"], c,
                  msg="reference")

    def test_hull_call_and_put(self):
        c = CASES["OPT-HULL-PRICE"]
        i = c["inputs"]
        for kind, key in (("call", "call"), ("put", "put")):
            got = options.bs_price(i["S"], i["K"], i["T"], i["r"], i["sigma"], kind, i["q"])
            check(self, got, c["expected"][key], c, msg=kind)

    def test_hull_greeks(self):
        c = CASES["OPT-HULL-GREEKS"]
        i = c["inputs"]
        g = options.greeks(i["S"], i["K"], i["T"], i["r"], i["sigma"], i["kind"], i["q"])
        g["price"] = options.bs_price(i["S"], i["K"], i["T"], i["r"], i["sigma"], i["kind"], i["q"])
        for k, want in c["expected"].items():
            check(self, g[k], want, c, metric=k)
        # unit conventions documented by options.greeks
        self.assertAlmostEqual(g["theta_du"], g["theta"] / 252, delta=1e-15)
        self.assertAlmostEqual(g["vega_pp"], g["vega"] / 100, delta=1e-15)
        self.assertAlmostEqual(g["rho_pp"], g["rho"] / 100, delta=1e-15)


class GridTest(unittest.TestCase):
    def test_prices_and_greeks_against_reference(self):
        c = CASES["OPT-GRID"]
        n = 0
        for S, K, T, r, sigma, q, kind in grid():
            want = ref(S, K, T, r, sigma, kind, q)
            got = options.greeks(S, K, T, r, sigma, kind, q)
            got["price"] = options.bs_price(S, K, T, r, sigma, kind, q)
            for k, w in want.items():
                check(self, got[k], w, c, msg=(S, T, r, sigma, q, kind, k))
            n += 1
        self.assertEqual(n, 3 * 3 * 2 * 2 * 2 * 2)

    def test_put_call_parity(self):
        case = CASES["OPT-PARITY"]
        for S, K, T, r, sigma, q, kind in grid():
            if kind == "put":
                continue
            c = options.bs_price(S, K, T, r, sigma, "call", q)
            p = options.bs_price(S, K, T, r, sigma, "put", q)
            check(self, c - p, S * math.exp(-q * T) - K * math.exp(-r * T), case, msg=(S, T, r, sigma, q))
            dc = options.greeks(S, K, T, r, sigma, "call", q)["delta"]
            dp = options.greeks(S, K, T, r, sigma, "put", q)["delta"]
            self.assertLessEqual(abs(dc - dp - math.exp(-q * T)), 1e-12)             # delta parity


class ImpliedVolTest(unittest.TestCase):
    def test_round_trip(self):
        c = CASES["OPT-IV-ROUNDTRIP"]
        i, min_vega = c["inputs"], c["tolerance"]["min_vega"]
        checked = 0
        for sigma, S, T, kind in itertools.product(i["sigma"], i["S"], i["T"], i["kind"]):
            want = ref(S, i["K"], T, i["r"], sigma, kind, i["q"])
            if want["vega"] < min_vega:
                continue
            got, why = options.implied_vol(want["price"], S, i["K"], T, i["r"], kind, i["q"])
            self.assertIsNone(why, (sigma, S, T, kind))
            check(self, got, sigma, c, msg=(sigma, S, T, kind))
            checked += 1
        self.assertGreaterEqual(checked, 40)

    def test_refusals(self):
        c = CASES["OPT-IV-REFUSALS"]
        for x in c["inputs"]["cases"]:
            check(self, options.implied_vol(x["price"], x["S"], x["K"], x["T"], x["r"], x["kind"]), (None, x["reason"]), c, msg=x)


class TimeAndRateTest(unittest.TestCase):
    def test_du_year_fraction_and_continuous_rate(self):
        c = CASES["OPT-DU-TIME"]
        i, e = c["inputs"], c["expected"]
        du, T = options.year_fraction(date.fromisoformat(i["settle"]), date.fromisoformat(i["expiry"]))
        check(self, du, e["du"], c, msg="du")
        check(self, T, e["T"], c, msg="T")
        check(self, options.cont_rate(i["annual"]), e["r_cont"], c, msg="r_cont")
        self.assertAlmostEqual(math.exp(e["r_cont"]), 1 + i["annual"], delta=1e-12)   # the hand value is ln(1.1365)


if __name__ == "__main__":
    unittest.main()
