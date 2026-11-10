from _isolation import TMP as _TMP  # noqa: F401

# DCFMC: Monte Carlo on the DCF — parity with the engine, reproducibility, closed-form draws, rejections, tornado,
# missing data, RIM refusal, sigma from history vs default. Synthetic bases, no network.

import random
import statistics
import time
import unittest
from unittest import mock
from datetime import date

from personalbb_worker import dcf, dcfmc
from test_dcf import toy_base, AT_BASE


def varied_base() -> dict:
    """Toy base whose annual growth / margin / capex vary, so the history gives a sigma."""
    b = toy_base()
    rev = 1000.0
    growth = [0, 0.02, 0.10, 0.04, 0.12, 0.05, 0.08]
    for i, p in enumerate(b["annual"]):
        rev *= 1 + growth[i]
        p.update(revenue=rev, ebit=(0.17 + 0.012 * (i % 4)) * rev, capex=(0.05 + 0.01 * (i % 3)) * rev, da=0.05 * rev,
                 nwc=0.10 * rev, ebt=0.16 * rev, tax_exp=0.16 * rev * 0.3, ni=0.1 * rev, ni_total=0.1 * rev)
    dcf.derive(b["annual"], None)
    b["balance"]["nwc"] = b["annual"][-1]["nwc"]
    return b


def calc_out(base=None, A=None, px=10.0, today=AT_BASE) -> dict:
    a = dcf.parse_assumptions(A or {"wacc": "10", "g": "3", "base": "fy"})
    return dcf.evaluate(base or toy_base(), a, None, {"price": px, "source": "toy"} if px else None, today=today)


def direct_ps(base: dict, **A) -> float:
    """Engine value with WACC / g overridden. The default growth path fades towards g, so it is pinned to the base
    case's path: the Monte Carlo moves g in the terminal value only (documented)."""
    path = ";".join(repr(x) for x in calc_out(base)["drivers_used"]["growth"])
    a = dcf.parse_assumptions({"wacc": "10", "g": "3", "base": "fy", "growth": path, **{k: str(v) for k, v in A.items()}})
    return dcf.evaluate(base, a, None, {"price": 10.0}, today=AT_BASE)["valuation"]["per_share"]


def hist_of(base: dict) -> list[dict]:
    return calc_out(base)["history"]


class ParityTest(unittest.TestCase):
    def test_zero_perturbation_reproduces_engine(self):
        for A in ({"wacc": "10", "g": "3", "base": "fy"}, {"wacc": "12", "g": "4", "base": "fy", "tv": "exit", "exit": "8"},
                  {"wacc": "9", "g": "2.5", "base": "fy", "mid": "0", "years": "7", "scenario": "bull"}):
            for today in (AT_BASE, date(2026, 6, 30)):
                out = calc_out(A=A, today=today)
                v, why = dcfmc.Base(out).value()
                self.assertIsNone(why)
                eng = out["valuation"]["per_share"]
                self.assertLess(abs(v - eng), 1e-9 * abs(eng))

    def test_zero_sd_is_a_point(self):
        out = calc_out()
        r = dcfmc.simulate(out, 200, 1, {k: 0.0 for k in dcfmc.SD_DEFAULT})
        self.assertTrue(r["available"])
        self.assertEqual(r["n_valid"], 200)
        eng = out["valuation"]["per_share"]
        for p in r["percentiles"].values():
            self.assertAlmostEqual(p, eng, delta=1e-9 * abs(eng))
        self.assertAlmostEqual(r["stats"]["sd"], 0.0, delta=1e-6)


class DrawTest(unittest.TestCase):
    def test_seed_reproducible_and_different(self):
        out = calc_out()
        a, b, c = dcfmc.simulate(out, 300, 7), dcfmc.simulate(out, 300, 7), dcfmc.simulate(out, 300, 8)
        self.assertEqual(a["percentiles"], b["percentiles"])
        self.assertEqual(a["histogram"], b["histogram"])
        self.assertNotEqual(a["percentiles"], c["percentiles"])

    def test_only_wacc_varies_matches_direct_evaluation(self):
        out = calc_out()
        n, seed = 400, 11
        r = dcfmc.simulate(out, n, seed, {"growth": 0.0, "margin": 0.0, "capex": 0.0, "wacc": 0.8, "g": 0.0})
        rng = random.Random(seed)   # same stream: growth, margin, capex, wacc, g per iteration
        direct = []
        for _ in range(n):
            for _ in range(3):
                rng.gauss(0, 0)
            dw = rng.gauss(0, 0.8)
            rng.gauss(0, 0)
            direct.append(direct_ps(toy_base(), wacc=10.0 + dw))
        xs = sorted(direct)
        self.assertAlmostEqual(r["stats"]["mean"], statistics.fmean(direct), places=6)
        self.assertAlmostEqual(r["stats"]["sd"], statistics.stdev(direct), places=6)
        for p in (5, 50, 95):
            self.assertAlmostEqual(r["percentiles"][f"p{p}"], dcfmc.percentile(xs, p), places=6)

    def test_only_terminal_g_varies(self):
        out = calc_out()
        r = dcfmc.simulate(out, 300, 5, {"growth": 0.0, "margin": 0.0, "capex": 0.0, "wacc": 0.0, "g": 0.5})
        rng = random.Random(5)
        direct = []
        for _ in range(300):
            for _ in range(4):
                rng.gauss(0, 1)
            direct.append(direct_ps(toy_base(), g=3.0 + rng.gauss(0, 0.5)))
        self.assertAlmostEqual(r["stats"]["mean"], statistics.fmean(direct), places=6)

    def test_percentile_closed_form_and_histogram_counts(self):
        xs = [1.0, 2.0, 3.0, 4.0, 5.0]
        self.assertEqual(dcfmc.percentile(xs, 50), 3.0)
        self.assertEqual(dcfmc.percentile(xs, 0), 1.0)
        self.assertEqual(dcfmc.percentile(xs, 100), 5.0)
        self.assertAlmostEqual(dcfmc.percentile(xs, 25), 2.0)
        r = dcfmc.simulate(calc_out(), 500, 3)
        h = r["histogram"]
        self.assertEqual(len(h["counts"]), dcfmc.BINS)
        self.assertEqual(sum(h["counts"]) + h["under"] + h["over"], r["n_valid"])
        self.assertTrue(0 <= r["prob_above_price"] <= 1)
        self.assertEqual(r["upside_percentiles"]["p50"], (r["percentiles"]["p50"] / 10.0 - 1) * 100)

    def test_prob_above_price_consistent_with_price(self):
        self.assertEqual(dcfmc.simulate(calc_out(px=1.0), 200, 2)["prob_above_price"], 1.0)
        self.assertEqual(dcfmc.simulate(calc_out(px=1e6), 200, 2)["prob_above_price"], 0.0)


class RejectionTest(unittest.TestCase):
    def test_counts_wacc_le_g_never_clamped(self):
        out = calc_out(A={"wacc": "3.6", "g": "3", "base": "fy"})   # base is 0.1 pp above g + 0.5: many draws fail the rule
        r = dcfmc.simulate(out, 400, 4)
        self.assertTrue(r["available"])
        self.assertEqual(r["n_valid"] + r["n_rejected"], 400)
        self.assertGreater(r["rejections"]["wacc_le_g"]["count"], 100)   # ~46%
        self.assertEqual(sum(v["count"] for v in r["rejections"].values()), r["n_rejected"])
        self.assertEqual(r["n"], 400)

    def test_unreliable_flag(self):
        # symmetric shocks never reject more than half of the draws of a valid base: lower the threshold to see the flag
        out = calc_out(A={"wacc": "3.6", "g": "3", "base": "fy"})
        with mock.patch.object(dcfmc, "UNRELIABLE_BELOW", 0.9):
            r = dcfmc.simulate(out, 200, 4)
        self.assertFalse(r["reliable"])
        self.assertIn("não confiável", r["warnings"][0][0])
        self.assertTrue(dcfmc.simulate(out, 200, 4)["reliable"])   # ~54% valid is still above the 50% line
        # a base that is itself rejected (WACC <= g + 0.5) has no value at all: no distribution
        dead = dcfmc.simulate(calc_out(A={"wacc": "3.0", "g": "3", "base": "fy"}), 200, 4)
        self.assertFalse(dead["available"])

    def test_direct_rule(self):
        b = dcfmc.Base(calc_out())
        self.assertEqual(b.value(dw=-(10.0 - 3.0 - 0.5))[1], "wacc_le_g")          # WACC = g + 0.5 exactly -> rejected
        self.assertIsNone(b.value(dw=-(10.0 - 3.0 - 0.5) + 0.01)[1])
        self.assertEqual(b.value(dw=-10.0)[1], "wacc_nonpositive")
        self.assertEqual(b.value(dg=-200.0)[1], "revenue_nonpositive")


class TornadoTest(unittest.TestCase):
    def test_ends_equal_direct_single_driver_evaluation_and_sorted(self):
        base = varied_base()
        r = dcfmc.simulate(calc_out(base), 300, 7)
        t = r["tornado"]
        self.assertEqual({x["key"] for x in t}, set(dcfmc.SD_DEFAULT))
        sw = [x["swing"] for x in t]
        self.assertEqual(sw, sorted(sw, reverse=True))
        z, sd = dcfmc.Z90, {x["key"]: x["sd"] for x in t}
        for key in ("wacc", "g"):   # engine evaluation with the shifted scalar
            row = next(x for x in t if x["key"] == key)
            base0 = {"wacc": 10.0, "g": 3.0}[key]
            self.assertAlmostEqual(row["p10"]["per_share"], direct_ps(base, **{key: base0 - z * sd[key]}), places=9)
            self.assertAlmostEqual(row["p90"]["per_share"], direct_ps(base, **{key: base0 + z * sd[key]}), places=9)
        for key in ("growth", "margin"):   # the engine's own additive scenario shift on the whole path
            row = next(x for x in t if x["key"] == key)
            for end, sign in ((row["p10"], -1), (row["p90"], 1)):
                a = dcf.parse_assumptions({"wacc": "10", "g": "3", "base": "fy", "scenario": "bull"})
                a["shifts"] = {"bull": {"growth": None, "margin": None, key: sign * z * sd[key]}}   # None drops the default shift
                v = dcf.evaluate(base, a, None, {"price": 10.0}, today=AT_BASE)["valuation"]["per_share"]
                self.assertAlmostEqual(end["per_share"], v, places=9)
        # bigger stated uncertainty -> bigger swing for that driver
        r2 = dcfmc.simulate(calc_out(base), 300, 7, {"wacc": 3.0})
        self.assertGreater(next(x for x in r2["tornado"] if x["key"] == "wacc")["swing"],
                           next(x for x in t if x["key"] == "wacc")["swing"])

    def test_capex_factor_direction(self):
        b = dcfmc.Base(calc_out())
        self.assertLess(b.value(fc=1.5)[0], b.value()[0])
        self.assertGreater(b.value(fc=0.5)[0], b.value()[0])

    def test_exit_method_has_no_g_driver(self):
        r = dcfmc.simulate(calc_out(A={"wacc": "10", "g": "3", "base": "fy", "tv": "exit", "exit": "8"}), 200, 7)
        self.assertNotIn("g", {x["key"] for x in r["tornado"]})
        self.assertFalse(next(d for d in r["drivers"] if d["key"] == "g")["active"])


class MissingTest(unittest.TestCase):
    def test_no_shares_no_number(self):
        out = dcf.evaluate(toy_base(shares=None), dcf.parse_assumptions({"wacc": "10", "g": "3", "base": "fy"}), None,
                           {"price": 10.0}, today=AT_BASE)
        r = dcfmc.simulate(out)
        self.assertFalse(r["available"])
        self.assertIsNone(r["value"])
        self.assertNotIn("percentiles", r)
        self.assertTrue(r["reasons"])

    def test_no_wacc_no_number(self):
        out = dcf.evaluate(toy_base(), dcf.parse_assumptions({"g": "3", "base": "fy"}), None, {"price": 10.0}, today=AT_BASE)
        r = dcfmc.simulate(out)
        self.assertFalse(r["available"])
        self.assertTrue(any("wacc" in x[0].lower() for x in r["reasons"]))

    def test_no_price_has_no_probability(self):
        out = calc_out(px=None)
        r = dcfmc.simulate(out, 200, 1)
        if out["valuation"]["per_share"] is None:
            self.assertFalse(r["available"])
        else:
            self.assertIsNone(r["prob_above_price"])
            self.assertIsNone(r["upside_percentiles"])

    def test_rim_refused_explicitly(self):
        out = dcf.evaluate(toy_base(financial=True), dcf.parse_assumptions({"ke": "12", "g": "4"}), None, {"price": 10.0},
                           today=AT_BASE)
        self.assertEqual(out["model"], "rim")
        r = dcfmc.simulate(out)
        self.assertFalse(r["available"])
        self.assertTrue(r["unsupported"])
        self.assertIsNone(r["value"])
        self.assertIn("não suporta", r["reasons"][0][0])


class SigmaTest(unittest.TestCase):
    def test_history_sigma_vs_default_flag(self):
        flat = dcfmc.estimate_sds(hist_of(toy_base()))
        self.assertEqual(flat["growth"]["source"], "default")   # constant 6% growth: no dispersion -> default, flagged
        self.assertEqual(flat["growth"]["sd"], dcfmc.SD_DEFAULT["growth"])
        var = dcfmc.estimate_sds(hist_of(varied_base()))
        self.assertEqual(var["growth"]["source"], "history")
        self.assertGreaterEqual(var["growth"]["n_hist"], dcfmc.MIN_HIST)
        self.assertGreater(var["growth"]["sd"], 0.0)
        self.assertEqual(var["wacc"]["source"], "default")
        short = dcfmc.estimate_sds(hist_of(varied_base())[:3])
        self.assertEqual(short["growth"]["source"], "default")

    def test_output_reports_sources_and_override(self):
        r = dcfmc.simulate(calc_out(varied_base()), 200, 7, {"wacc": 2.0})
        src = {d["key"]: d["source"] for d in r["drivers"]}
        self.assertEqual(src["wacc"], "user")
        self.assertEqual(src["growth"], "history")
        self.assertEqual(next(d for d in r["drivers"] if d["key"] == "wacc")["sd"], 2.0)
        self.assertTrue(r["independent"])
        self.assertTrue(r["method"])

    def test_parse_query(self):
        n, seed, sd, rest = dcfmc.parse_query({"n": "500", "seed": "3", "sd_wacc": "1,5", "wacc": "11"})
        self.assertEqual((n, seed, sd, rest), (500, 3, {"wacc": 1.5}, {"wacc": "11"}))
        for bad in ({"n": "10"}, {"n": "999999"}, {"sd_g": "-1"}, {"sd_growth": "abc"}):
            with self.assertRaises(ValueError):
                dcfmc.parse_query(bad)

    def test_performance_2000_draws(self):
        out = calc_out(varied_base())
        t0 = time.perf_counter()
        dcfmc.simulate(out, 2000, 7)
        self.assertLess(time.perf_counter() - t0, 2.0)


def replay(out: dict, n: int, seed: int, sds: dict):
    """Independent replay of the draw stream (growth, margin, capex, wacc, g per iteration) through Base.value."""
    b = dcfmc.Base(out)
    rng = random.Random(seed)
    vals, rej = [], {}
    for _ in range(n):
        dg, dm = rng.gauss(0, sds["growth"]), rng.gauss(0, sds["margin"])
        fc = dcfmc.math.exp(rng.gauss(0, sds["capex"]))
        dw, dgt = rng.gauss(0, sds["wacc"]), rng.gauss(0, sds["g"])
        v, why = b.value(dg, dm, fc, dw, dgt)
        if why:
            rej[why] = rej.get(why, 0) + 1
        else:
            vals.append(v)
    return vals, rej


class ReviewFixesTest(unittest.TestCase):
    SDS = {"growth": 2.0, "margin": 1.0, "capex": 0.2, "wacc": 1.0, "g": 0.5}

    def test_intermediate_probability_matches_independent_count(self):
        base = varied_base()
        probe = dcfmc.simulate(calc_out(base), 400, 9, self.SDS)
        px = probe["percentiles"]["p50"]
        out = calc_out(base, px=px)
        r = dcfmc.simulate(out, 400, 9, self.SDS)
        vals, _ = replay(out, 400, 9, self.SDS)
        self.assertAlmostEqual(r["prob_above_price"], sum(1 for v in vals if v > px) / len(vals))
        self.assertTrue(0.2 < r["prob_above_price"] < 0.8)

    def test_histogram_edges_and_binning_independent(self):
        out = calc_out()
        r = dcfmc.simulate(out, 500, 3, self.SDS)
        vals, _ = replay(out, 500, 3, self.SDS)
        xs = sorted(vals)
        lo, hi = dcfmc.percentile(xs, 1), dcfmc.percentile(xs, 99)
        h = r["histogram"]
        self.assertAlmostEqual(h["edges"][0], lo)
        self.assertAlmostEqual(h["edges"][-1], hi)
        w = (hi - lo) / dcfmc.BINS
        exp = [0] * dcfmc.BINS
        for x in xs:
            if lo <= x <= hi:
                exp[min(dcfmc.BINS - 1, int((x - lo) / w))] += 1
        self.assertEqual(h["counts"], exp)
        self.assertEqual(h["under"], sum(1 for x in xs if x < lo))
        self.assertEqual(h["over"], sum(1 for x in xs if x > hi))
        point = dcfmc.simulate(out, 100, 1, {k: 0.0 for k in dcfmc.SD_DEFAULT})["histogram"]
        self.assertEqual(point["counts"], [100])

    def test_exact_rejection_counts(self):
        out = calc_out(A={"wacc": "3.6", "g": "3", "base": "fy"})
        sds = {"growth": 0.0, "margin": 0.0, "capex": 0.0, "wacc": 1.0, "g": 0.5}
        r = dcfmc.simulate(out, 300, 5, sds)
        vals, rej = replay(out, 300, 5, sds)
        self.assertEqual(r["n_valid"], len(vals))
        self.assertEqual({k: v["count"] for k, v in r["rejections"].items()}, rej)

    def test_rejection_banner_and_clean_case(self):
        out = calc_out(A={"wacc": "3.6", "g": "3", "base": "fy"})
        r = dcfmc.simulate(out, 400, 4)
        self.assertIn("truncada", r["rejection_warning"][0])
        self.assertIn("truncated", r["rejection_warning"][1])
        self.assertIsNone(dcfmc.simulate(calc_out(), 400, 4)["rejection_warning"])

    def test_pit_incomplete_is_unavailable(self):
        out = calc_out()
        out["pit"] = {"coverage": "incomplete", "missing": ["rf", "beta"]}
        r = dcfmc.simulate(out)
        self.assertFalse(r["available"])
        self.assertTrue(r["incomplete"])
        self.assertTrue(any("rf" in x[0] for x in r["reasons"]))

    def test_missing_price_keeps_distribution_without_probability(self):
        r = dcfmc.simulate(calc_out(px=None), 200, 1)
        self.assertTrue(r["available"])
        self.assertIsNone(r["prob_above_price"])
        self.assertTrue(any("Sem preço" in w[0] for w in r["warnings"]))

    def test_base_wacc_minus_g_refusal_has_its_own_reason(self):
        r = dcfmc.simulate(calc_out(A={"wacc": "3.4", "g": "3", "base": "fy"}))
        self.assertFalse(r["available"])
        self.assertIn("WACC", r["reasons"][0][0])
        self.assertNotIn("não bate", r["reasons"][0][0])

    def test_non_finite_n_seed_are_value_errors(self):
        for bad in ({"n": "inf"}, {"n": "1e400"}, {"n": "nan"}, {"seed": "inf"}, {"sd_wacc": "1e400"}):
            with self.assertRaises(ValueError):
                dcfmc.parse_query(bad)

    def test_history_sigma_clamped_and_flagged(self):
        b = toy_base()
        rev = 1000.0
        for i, g in enumerate([0, 1.0, -0.4, 0.9, -0.5, 1.2, 0.0]):
            rev *= 1 + g
            b["annual"][i].update(revenue=rev, ebit=0.2 * rev, capex=0.07 * rev, da=0.05 * rev, nwc=0.1 * rev,
                                  ebt=0.18 * rev, tax_exp=0.054 * rev, ni=0.12 * rev, ni_total=0.12 * rev)
        dcf.derive(b["annual"], None)
        b["balance"]["nwc"] = b["annual"][-1]["nwc"]
        sds = dcfmc.estimate_sds(hist_of(b))
        self.assertEqual(sds["growth"]["source"], "history_clamped")
        self.assertEqual(sds["growth"]["sd"], dcfmc.SD_MAX["growth"])
        self.assertGreater(sds["growth"]["raw_sd"], dcfmc.SD_MAX["growth"])
        r = dcfmc.simulate(calc_out(b), 200, 1)
        self.assertTrue(r["available"])
        self.assertTrue(any("limitado" in w[0] for w in r["warnings"]))
        self.assertEqual(next(d for d in r["drivers"] if d["key"] == "growth")["source"], "history_clamped")

    def test_default_reasons_are_pairs(self):
        d = dcfmc.estimate_sds(hist_of(toy_base()))["growth"]["why"]
        self.assertEqual(len(d), 2)

    def test_tornado_one_end_rejected_flagged_not_silently_last(self):
        out = calc_out(A={"wacc": "3.6", "g": "3", "base": "fy"})
        r = dcfmc.simulate(out, 200, 1)
        row = next(x for x in r["tornado"] if x["key"] == "wacc")
        self.assertTrue(row["one_end_rejected"])
        self.assertIsNone(row["swing"])
        self.assertGreater(row["swing_partial"], 0)
        order = [x["key"] for x in r["tornado"]]
        self.assertLess(order.index("wacc"), order.index("capex") if order.index("capex") > order.index("wacc") else 99)
        keys = [(x["swing"] if x["swing"] is not None else x["swing_partial"]) for x in r["tornado"]]
        self.assertEqual(keys, sorted(keys, reverse=True))

    def test_warnings_only_pairs(self):
        out = calc_out()
        out["warnings"] = [["a", "b"], ["only one"], ["x", "y", "z"], "str"]
        r = dcfmc.simulate(out, 100, 1)
        for w in r["warnings"]:
            self.assertEqual(len(w), 2)

    def test_route_passes_query_through_to_dcf_calc(self):
        seen = {}

        def fake(ticker, q=None, assumptions=True):
            seen["t"], seen["q"] = ticker, dict(q)
            return calc_out()
        with mock.patch.object(dcf, "calc", fake):
            r = dcfmc.h_dcfmc({"asof": "2025-12-31", "scenario": "bull", "a": '{"wacc": 11}', "n": "100", "seed": "2",
                               "sd_wacc": "2"}, "TOY3")
        self.assertEqual(seen["q"], {"asof": "2025-12-31", "scenario": "bull", "a": '{"wacc": 11}'})
        self.assertEqual((r["n"], r["seed"]), (100, 2))


if __name__ == "__main__":
    unittest.main()
