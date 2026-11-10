"""PLAN (Monte Carlo retirement/goal planning) and CIX (custom basket indices): reproducibility, closed-form checks,
index math on synthetic prices for every weighting method, saved plans/indices round trip. No network."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import customindex as cix
from personalbb_worker import plan


# ---------------------------------------------------------------- PLAN

def _p(**kw):
    p = {"W0": 100_000.0, "C": 2_000.0, "cg": 0.0, "D": 0.0, "T": 0.0, "Rm": 240, "M": 480, "N": 300, "seed": 7}
    p.update(kw)
    return p


def _flat(mu=0.05, infl=0.004, M=480):
    return plan.Sampler("PARAM", mu=mu, vol=0.0, infl_path=[infl] * M)


class PlanClosedForm(unittest.TestCase):
    def test_deterministic_accumulation(self):
        r = plan.simulate(_p(), _flat())
        g = 1.05 ** (1 / 12)
        wr = 100_000 * g ** 240 + 2_000 * sum(g ** (239 - m) for m in range(240))
        for q in plan.PCTS:
            self.assertAlmostEqual(r["at_retirement"][f"p{q}"], wr, delta=1e-6 * wr)
        # year 20 of the fan = wealth at retirement; nominal = real × (1.004)^240
        self.assertAlmostEqual(r["fan_real"]["p50"][20], wr, delta=1e-6 * wr)
        self.assertAlmostEqual(r["fan_nominal"]["p50"][20], wr * 1.004 ** 240, delta=1e-6 * wr * 3)

    def test_contribution_growth(self):
        r = plan.simulate(_p(cg=0.03, Rm=60, M=60), _flat(M=60))
        g = 1.05 ** (1 / 12)
        wr = 100_000 * g ** 60 + 2_000 * sum(1.03 ** (m // 12) * g ** (59 - m) for m in range(60))
        self.assertAlmostEqual(r["at_retirement"]["p50"], wr, delta=1e-6 * wr)

    def test_swr_zero_return(self):
        # no real return: a constant withdrawal lasts K months when it is W/K a month → SWR = 12/K a year
        r = plan.simulate(_p(Rm=120, M=480, C=0.0), _flat(mu=0.0))
        self.assertAlmostEqual(r["swr"]["p50"], 12 / 360, places=12)
        self.assertAlmostEqual(r["income_sustainable"]["p50"], 100_000 / 360, places=6)

    def test_swr_annuity(self):
        r = plan.simulate(_p(Rm=0, M=360, C=0.0), _flat(mu=0.04, M=360))
        g = 1.04 ** (1 / 12)
        annuity = sum(g ** -j for j in range(1, 361))
        self.assertAlmostEqual(r["swr"]["p90"], 12 / annuity, places=12)

    def test_required_contribution_and_success(self):
        T = 1_500_000.0
        r = plan.simulate(_p(T=T), _flat())
        g = 1.05 ** (1 / 12)
        need = (T - 100_000 * g ** 240) / sum(g ** (239 - m) for m in range(240))
        self.assertAlmostEqual(r["required_contribution"]["p90"], need, delta=1e-6 * need)
        self.assertEqual(r["success"], 0.0)          # 2 000/month is not enough
        r2 = plan.simulate(_p(T=T, C=need + 1), _flat())
        self.assertEqual(r2["success"], 1.0)

    def test_income_target_ruin(self):
        r = plan.simulate(_p(D=8_000.0), _flat())
        self.assertEqual(r["success_income"], 0.0)
        self.assertEqual(r["ruin_prob"], 1.0)
        self.assertIsNotNone(r["ruin_month_p50"])
        self.assertLessEqual(r["ruin_month_p50"], 480)
        self.assertEqual(r["fan_real"]["p50"][-1], 0.0)

    def test_years_to_target(self):
        T = 500_000.0
        r = plan.simulate(_p(T=T), _flat())
        g, W, m = 1.05 ** (1 / 12), 100_000.0, 0
        while W < T:
            W = W * g + 2_000
            m += 1
        self.assertAlmostEqual(r["years_to_target"]["p50"], m / 12)
        self.assertEqual(r["years_to_target"]["prob"], 1.0)


class PlanMonteCarlo(unittest.TestCase):
    def test_reproducible(self):
        s = plan.Sampler("PARAM", mu=0.05, vol=0.15, infl_path=[0.004] * 480)
        a = plan.simulate(_p(T=1e6, D=5_000.0), s)
        b = plan.simulate(_p(T=1e6, D=5_000.0), s)
        self.assertEqual(a, b)
        c = plan.simulate(_p(T=1e6, D=5_000.0, seed=8), s)
        self.assertNotEqual(a["fan_real"]["p50"], c["fan_real"]["p50"])

    def test_lognormal_median(self):
        s = plan.Sampler("PARAM", mu=0.06, vol=0.20, infl_path=[0.0] * 120)
        r = plan.simulate(_p(C=0.0, Rm=120, M=120, N=4000, seed=3), s)
        expect = 100_000 * math.exp(10 * (math.log(1.06) - 0.02))
        self.assertAlmostEqual(r["end_real"]["p50"] / expect, 1.0, delta=0.04)
        fan = r["fan_real"]
        for y in range(1, 11):
            self.assertLessEqual(fan["p5"][y], fan["p25"][y])
            self.assertLessEqual(fan["p25"][y], fan["p50"][y])
            self.assertLessEqual(fan["p75"][y], fan["p95"][y])

    def test_sensitivity_monotone(self):
        s = plan.Sampler("PARAM", mu=0.04, vol=0.12, infl_path=[0.004] * 480)
        r = plan.simulate(_p(T=1.2e6, D=6_000.0, N=600), s)
        g = r["sensitivity"]["grid"]
        self.assertEqual(r["sensitivity"]["metric"], "success")
        for i in range(len(g)):
            for k in range(len(g[i]) - 1):
                self.assertLessEqual(g[i][k], g[i][k + 1])          # higher return → no worse
        for k in range(len(g[0])):
            for i in range(len(g) - 1):
                self.assertLessEqual(g[i][k], g[i + 1][k])          # more contribution → no worse
        self.assertAlmostEqual(g[2][2], r["success"], delta=1e-12)   # same paths (N ≤ SENS_PATHS)
        seq = r["sequence"]
        self.assertLess(seq["bottom"]["swr_p50"], seq["top"]["swr_p50"])

    def test_bootstrap_joint(self):
        real = [0.004] * 50
        ipca = [0.003] * 50
        s = plan.Sampler("BOOT", real=real, ipca=ipca, block=12)
        r = plan.simulate(_p(Rm=60, M=120), s)
        self.assertAlmostEqual(r["fan_nominal"]["p50"][10] / r["fan_real"]["p50"][10], 1.003 ** 120, places=9)
        idx = s._blocks(__import__("random").Random(1), 100, 7)
        self.assertTrue(all(0 <= k < 7 for k in idx))
        self.assertEqual(len(idx), 100)
        self.assertEqual([(b - a) % 7 for a, b in zip(idx[:11], idx[1:12])][:11].count(1) >= 6, True)

    def test_month_returns(self):
        r = plan.month_returns(["2024-01-02", "2024-01-31", "2024-02-15", "2024-02-29", "2024-03-05"],
                               [100, 110, 90, 121, 130], until="2024-03")
        self.assertEqual(list(r), ["2024-02"])
        self.assertAlmostEqual(r["2024-02"], 0.1)
        self.assertEqual(plan.add_months("2024-11", 3), "2025-02")

    def test_run_param_fixed_no_network(self):
        out = plan.run({"model": "PARAM", "mu": "4", "vol": "0", "infl": "FIXED", "infl_rate": "5", "wealth": "200000",
                        "contrib": "1000", "age": 40, "retire_age": 60, "end_age": 90, "income": "5000", "paths": 100})
        self.assertEqual(out["inputs"]["M"], 600)
        self.assertEqual(out["inputs"]["Rm"], 240)
        self.assertEqual(out["ages"][0], 40)
        self.assertAlmostEqual(out["fan_nominal"]["p50"][1] / out["fan_real"]["p50"][1], 1.05, places=9)
        self.assertIn(out["success"], (0.0, 1.0))

    def test_focus_path(self):
        fake = {"rows": [{"key": "IPCA", "cells": {"2026": {"now": 4.5}, "2027": {"now": 4.0}, "2028": {"now": 3.5}}}]}
        with mock.patch("personalbb_worker.focus.h_summary", return_value=fake):
            path, by = plan.focus_path(36, "2026-11")
        self.assertAlmostEqual((1 + path[0]) ** 12, 1.045)        # Dec 2026
        self.assertAlmostEqual((1 + path[1]) ** 12, 1.04)         # Jan 2027
        self.assertAlmostEqual((1 + path[-1]) ** 12, 1.035)       # 2029 carries the last year
        self.assertEqual(by["2027"], 0.04)

    def test_parse_errors(self):
        self.assertRaises(ValueError, plan.parse, {"model": "XYZ"})
        self.assertRaises(ValueError, plan.parse, {"age": 50, "end_age": 40})
        self.assertRaises(ValueError, plan.parse, {"model": "MIX", "mix": "FOO.CIX:100"})
        self.assertRaises(ValueError, plan.parse, {"contrib": "abc"})


class PlanPersistence(unittest.TestCase):
    def test_round_trip(self):
        params = {"model": "PARAM", "mu": 4, "vol": 10, "wealth": 1000, "contrib": 100}
        a = plan.h_save({"name": "Aposentadoria", "params": params, "summary": {"success": 0.8, "x": "no"}})
        self.assertEqual(a["version"], 1)
        b = plan.h_save({"name": "Aposentadoria", "params": {**params, "contrib": 200}, "base_version": 1})
        self.assertEqual(b["version"], 2)
        with self.assertRaisesRegex(ValueError, "conflito"):
            plan.h_save({"name": "Aposentadoria", "params": params, "base_version": 1})
        got = plan.h_saved({"name": "Aposentadoria"})["plan"]
        self.assertEqual(got["payload"]["contrib"], 200)
        self.assertEqual(got["schema"], plan.SCHEMA)
        self.assertEqual(plan.h_saved({"name": "Aposentadoria", "version": "1"})["plan"]["summary"], {"success": 0.8, "x": None})
        lst = plan.h_saved({})["plans"]
        row = next(r for r in lst if r["name"] == "Aposentadoria")
        self.assertEqual(row["versions"], 2)
        self.assertEqual(len(plan.h_saved({"name": "Aposentadoria", "versions": "1"})["versions"]), 2)
        self.assertEqual(plan.h_delete({"name": "Aposentadoria"})["deleted_versions"], 2)
        self.assertRaises(LookupError, plan.h_saved, {"name": "Aposentadoria"})
        self.assertRaises(ValueError, plan.h_save, {"name": "x", "params": {"model": "BAD"}})


# ---------------------------------------------------------------- CIX

def _days(start="2019-01-01", end="2023-12-29"):
    d, out = date.fromisoformat(start), []
    while d <= date.fromisoformat(end):
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


DAYS = _days()


def _series(rets, p0=10.0, days=DAYS, name=None):
    v, out = p0, []
    for i in range(len(days)):
        if i:
            v *= 1 + rets(i)
        out.append(v)
    return {"dates": list(days), "tr": out, "close": list(out), "name": name, "currency": "BRL"}


def _alt(a, drift=0.0, phase=0):
    return lambda i: drift + (a if (i + phase) % 2 else -a)


def _def(**kw):
    body = {"members": ["A", "B"], "method": "EQUAL", "rebal": "M", "start": "2021-01-04", "cost": 0, "base": 1000}
    body.update(kw)
    return cix.parse_def(body)


CDI = {d: 0.0004 for d in DAYS}


class CixWeights(unittest.TestCase):
    def test_cap_weights(self):
        w = cix.cap_weights({"a": 0.7, "b": 0.2, "c": 0.1}, 0.5)
        self.assertAlmostEqual(w["a"], 0.5)
        self.assertAlmostEqual(w["b"], 0.5 * 2 / 3)
        self.assertAlmostEqual(w["c"], 0.5 / 3)
        w = cix.cap_weights({"a": 0.6, "b": 0.35, "c": 0.05}, 0.4)   # second round: b goes over after a is capped
        self.assertAlmostEqual(w["a"], 0.4)
        self.assertAlmostEqual(w["b"], 0.4)
        self.assertAlmostEqual(w["c"], 0.2)
        self.assertEqual(cix.cap_weights({"a": 1, "b": 1, "c": 1}, 0.2), {"a": 1 / 3, "b": 1 / 3, "c": 1 / 3})

    def test_rank_weights(self):
        w = cix.rank_weights({"a": 0.3, "b": 0.1, "c": 0.2}, 0)
        self.assertEqual(w, {"a": 3 / 6, "c": 2 / 6, "b": 1 / 6})
        self.assertEqual(cix.rank_weights({"a": 0.3, "b": 0.1, "c": 0.2}, 1), {"a": 1.0})


class CixIndex(unittest.TestCase):
    def test_equal_identical_members(self):
        s = _series(lambda i: 0.0003 * (1 + (i % 5)))
        r = cix.compute(_def(cost=5), {"A": s, "B": dict(s)}, CDI)
        i0 = DAYS.index(r["base_date"])
        for k in (0, 100, len(r["levels"]) - 1):
            self.assertAlmostEqual(r["levels"][k], 1000 * s["tr"][i0 + k] / s["tr"][i0], delta=1e-6)
        self.assertAlmostEqual(r["turnover"]["annual"], 0.0, places=12)    # identical members never drift apart

    def test_equal_first_period_and_rebalance(self):
        A, B = _series(lambda i: 0.001), _series(lambda i: 0.0)
        r = cix.compute(_def(), {"A": A, "B": B}, CDI)
        h = r["weights_history"]
        self.assertEqual(h[0]["weights"], {"A": 0.5, "B": 0.5})
        i0, i1 = DAYS.index(h[0]["date"]), DAYS.index(h[1]["date"])
        expect = 1000 * (0.5 * A["tr"][i1] / A["tr"][i0] + 0.5)
        self.assertAlmostEqual(r["levels"][i1 - i0], expect, places=9)
        self.assertGreater(h[1]["turnover"], 0)
        self.assertEqual(r["stats"]["periods"], 252)
        self.assertIn("sharpe", r["stats"])
        self.assertTrue(r["monthly"])

    def test_contributions_add_up(self):
        A, B, C = _series(_alt(0.01, 0.0006)), _series(_alt(0.02, -0.0002, 1)), _series(lambda i: 0.0003)
        r = cix.compute(_def(members=["A", "B", "C"], cost=25, rebal="Q"), {"A": A, "B": B, "C": C}, CDI)
        total = r["levels"][-1] / 1000 - 1
        self.assertAlmostEqual(sum(m["contribution"] for m in r["members"]), total + r["turnover"]["costs"], places=9)
        self.assertGreater(r["turnover"]["costs"], 0)

    def test_price_weighted(self):
        A, B = _series(lambda i: 0.0, p0=30.0), _series(lambda i: 0.0, p0=10.0)
        r = cix.compute(_def(method="PRICE"), {"A": A, "B": B}, CDI)
        w = r["weights_history"][0]["weights"]
        self.assertAlmostEqual(w["A"], 0.75)
        self.assertAlmostEqual(w["B"], 0.25)

    def test_market_cap_and_capped(self):
        A, B, C = (_series(lambda i: 0.0) for _ in range(3))
        caps = {"A": 600.0, "B": 300.0, "C": None}
        r = cix.compute(_def(members=["A", "B", "C"], method="CAP"), {"A": A, "B": B, "C": C}, CDI,
                        cap_of=lambda t, d: caps[t])
        w = r["weights_history"][0]["weights"]
        self.assertAlmostEqual(w["A"], 600 / 1350)             # C gets the mean of the others (450)
        self.assertAlmostEqual(w["C"], 450 / 1350)
        self.assertTrue(any("sem valor de mercado" in n for n in r["notes"]))
        r = cix.compute(_def(members=["A", "B"], method="CAPPED", max=55), {"A": A, "B": B}, CDI,
                        cap_of=lambda t, d: {"A": 900.0, "B": 100.0}[t])
        w = r["weights_history"][0]["weights"]
        self.assertAlmostEqual(w["A"], 0.55)
        self.assertAlmostEqual(w["B"], 0.45)

    def test_inverse_vol_and_risk_parity(self):
        A, B = _series(_alt(0.01)), _series(_alt(0.02, phase=1))
        r = cix.compute(_def(method="INVVOL"), {"A": A, "B": B}, CDI)
        w = r["weights_history"][0]["weights"]
        self.assertAlmostEqual(w["A"], 2 / 3, places=2)
        self.assertAlmostEqual(w["B"], 1 / 3, places=2)
        # Two assets: risk parity = inverse volatility whatever the correlation (here zero: ++-- against +-+-).
        B0 = _series(lambda i: 0.02 if i % 4 in (0, 1) else -0.02)
        r = cix.compute(_def(method="RP"), {"A": A, "B": B0}, CDI)
        w = r["weights_history"][0]["weights"]
        self.assertAlmostEqual(w["A"], 2 / 3, places=2)
        self.assertAlmostEqual(w["B"], 1 / 3, places=2)
        self.assertFalse(any("não convergiu" in n for n in r["notes"]))

    def test_risk_parity_undefined_on_a_zero_variance_mix(self):
        # A and B perfectly anti-correlated: ⅔A + ⅓B has zero variance, risk shares are 0/0 and the iteration diverges
        # (it used to stop silently after 20 000 sweeps near inverse vol). Each rebalance is equal weight, with a note.
        A, B = _series(_alt(0.01)), _series(_alt(0.02, phase=1))
        r = cix.compute(_def(method="RP", rebal="A"), {"A": A, "B": B}, CDI)
        for h in r["weights_history"]:
            self.assertEqual(h["weights"], {"A": 0.5, "B": 0.5})
        flagged = [n for n in r["notes"] if "paridade de risco não convergiu" in n and n.endswith("(pesos iguais)")]
        self.assertEqual(len(flagged), len(r["weights_history"]))

    def test_risk_parity_not_converging_is_equal_weight_with_a_note(self):
        from personalbb_worker import optimiser as O
        data = {"A": _series(_alt(0.01)), "B": _series(lambda i: 0.02 if i % 4 in (0, 1) else -0.02),
                "C": _series(lambda i: 0.015 * ((i % 3) - 1) + 0.004 * ((i % 7) - 3))}
        d = _def(members=["A", "B", "C"], method="RP")
        ok = cix.compute(d, data, CDI)
        self.assertFalse(any("não convergiu" in n for n in ok["notes"]))
        self.assertNotAlmostEqual(ok["weights_history"][0]["weights"]["A"], 1 / 3, places=3)
        with mock.patch.object(O, "RP_MAX_ITER", 1):
            bad = cix.compute(d, data, CDI)
        for h in bad["weights_history"]:
            for x in h["weights"].values():
                self.assertAlmostEqual(x, 1 / 3, places=12)
        flagged = [n for n in bad["notes"] if "paridade de risco não convergiu" in n]
        self.assertTrue(flagged)
        self.assertTrue(all(n.endswith("(pesos iguais)") for n in flagged))

    def test_min_variance(self):
        # perfectly anti-correlated: zero variance at w_A = σ_B / (σ_A + σ_B) = 2/3
        A, B = _series(_alt(0.01)), _series(_alt(0.02, phase=1))
        r = cix.compute(_def(method="MINVAR"), {"A": A, "B": B}, CDI)
        w = r["weights_history"][0]["weights"]
        self.assertAlmostEqual(w["A"], 2 / 3, places=3)
        r = cix.compute(_def(method="MINVAR", max=60), {"A": A, "B": B}, CDI)
        self.assertAlmostEqual(r["weights_history"][0]["weights"]["A"], 0.6, places=6)

    def test_factor_scores(self):
        A, B, C = _series(lambda i: 0.001), _series(lambda i: 0.0005), _series(lambda i: -0.0005)
        r = cix.compute(_def(members=["A", "B", "C"], method="MOM"), {"A": A, "B": B, "C": C}, CDI)
        w = r["weights_history"][0]["weights"]
        self.assertAlmostEqual(w["A"], 3 / 6)
        self.assertAlmostEqual(w["B"], 2 / 6)
        self.assertAlmostEqual(w["C"], 1 / 6)
        A, B = _series(_alt(0.02)), _series(_alt(0.005))
        r = cix.compute(_def(method="LOWVOL", top=1), {"A": A, "B": B}, CDI)
        self.assertEqual(r["weights_history"][0]["weights"], {"B": 1.0})

    def test_fixed_weights_and_late_member(self):
        A = _series(lambda i: 0.0)
        late_days = [d for d in DAYS if d >= "2022-01-03"]
        B = _series(lambda i: 0.0, days=late_days)
        r = cix.compute(_def(method="FIXED", weights="A:30,B:70"), {"A": A, "B": B}, CDI)
        h = r["weights_history"]
        self.assertEqual(h[0]["weights"], {"A": 1.0})                     # B not priced yet: renormalised
        later = next(x for x in h if x["date"] >= "2022-01-31")
        self.assertAlmostEqual(later["weights"]["A"], 0.3)
        self.assertAlmostEqual(later["weights"]["B"], 0.7)
        self.assertTrue(any("depois da data-base" in n for n in r["notes"]))

    def test_benchmark_and_stats(self):
        A, B = _series(_alt(0.01, 0.0005)), _series(_alt(0.01, 0.0004))
        bench = {"id": "X", "label": "X", "dates": DAYS, "values": A["tr"]}
        r = cix.compute(_def(), {"A": A, "B": B}, CDI, bench)
        self.assertEqual(len(r["bench"]), len(r["levels"]))
        self.assertAlmostEqual(r["bench"][0], 1000)
        self.assertIn("beta", r["stats"])
        self.assertIsNotNone(r["bench_stats"])
        self.assertEqual(len(r["cdi"]), len(r["levels"]))
        r = cix.compute(_def(), {"A": A, "B": B}, CDI, {"id": "CDI"})
        self.assertEqual(r["bench_label"], "CDI")

    def test_parse_def(self):
        self.assertRaises(ValueError, cix.parse_def, {"members": ["X.CIX"]})
        self.assertRaises(ValueError, cix.parse_def, {"members": ["A"], "method": "NOPE"})
        self.assertRaises(ValueError, cix.parse_def, {"method": "FIXED", "members": ["A"]})
        d = cix.parse_def({"method": "FIXED", "weights": {"A": 1, "B": 3}})
        self.assertEqual(d["members"], ["A", "B"])
        self.assertEqual(cix.parse_def({"members": "a b", "method": "capped"})["max"], 0.2)
        self.assertRaises(ValueError, cix.parse_def, {"members": ["A"], "name": "bad name!"})


class CixPersistence(unittest.TestCase):
    def test_round_trip_and_series(self):
        defn = {"members": ["A", "B"], "method": "EQUAL", "rebal": "M", "start": "2021-01-04", "cost": 0}
        a = cix.h_save({"name": "bancos", "definition": defn})
        self.assertEqual((a["name"], a["version"]), ("BANCOS", 1))
        cix.h_save({"name": "BANCOS", "definition": {**defn, "method": "INVVOL"}, "base_version": 1})
        got = cix.h_saved({"name": "bancos"})["index"]
        self.assertEqual(got["payload"]["method"], "INVVOL")
        self.assertEqual(got["version"], 2)
        self.assertIn("BANCOS", [r["name"] for r in cix.h_saved({})["indices"]])
        data = {"A": _series(lambda i: 0.001), "B": _series(lambda i: 0.0)}

        def fake_run(d):
            return cix.compute(d, data, CDI)
        with mock.patch.object(cix, "run", side_effect=fake_run):
            p = cix.prices("BANCOS")
            self.assertEqual(p["security"]["ticker"], "BANCOS.CIX")
            self.assertAlmostEqual(p["bars"][0]["close"], 1000)
            rec = cix.record("BANCOS")
            self.assertEqual(len(rec["dates"]), len(rec["closes"]))
            from personalbb_worker.sources import cix as src
            s = src.series("bancos", 50)
            self.assertEqual(s["id"], "CIX:BANCOS")
            self.assertEqual(len(s["obs"]), len(p["bars"]))
            self.assertEqual(src.search("banc")[0]["id"], "CIX:BANCOS")
        from personalbb_worker.sources import cix as src
        self.assertTrue(src.series("NOPE")["error"])
        self.assertEqual(cix.h_delete({"name": "BANCOS"})["deleted_versions"], 2)
        self.assertRaises(LookupError, cix.h_saved, {"name": "BANCOS"})


if __name__ == "__main__":
    unittest.main()
