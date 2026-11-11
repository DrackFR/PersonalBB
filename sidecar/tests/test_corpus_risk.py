from _isolation import TMP as _TMP  # noqa: F401

# Financial corpus (C10), VaR / ES: corpus/risk.json. Ladder cases by hand; parametric from table quantiles;
# the portfolio case recomputed by an independent implementation below (historical simulation + variance-covariance).

import math
import random
import unittest
from datetime import date, timedelta
from fractions import Fraction

from corpus import check, load
from personalbb_worker import risk

CASES = load("risk")


class HistoricalTest(unittest.TestCase):
    def test_ladder(self):
        c = CASES["VAR-HIST-LADDER"]
        rets = [-k / 1000 for k in range(1, 101)]
        random.Random(7).shuffle(rets)
        for conf in c["inputs"]["conf"]:
            e = c["expected"][str(conf)]
            self.assertEqual(risk.tail_k(len(rets), conf), e["k"], conf)
            var, es = risk.hist_var_es(rets, conf)
            check(self, var, e["var"], c, msg=("var", conf))
            check(self, es, e["es"], c, msg=("es", conf))
        self.assertGreater(100 * (1 - 0.95), 5)            # the float noise the k guard exists for
        # k from exact rational arithmetic (no float, no guard): ceil(n (1 - c)) for sizes around the corpus cases
        for n in (1, 19, 20, 21, 79, 99, 100, 101, 250, 252, 1000):
            for conf in ("0.9", "0.95", "0.975", "0.99"):
                self.assertEqual(risk.tail_k(n, float(conf)), max(1, math.ceil(n * (1 - Fraction(conf)))), (n, conf))

    def test_fractional_k_rounds_up(self):
        c = CASES["VAR-HIST-FRACTIONAL-K"]
        rets = [-k / 1000 for k in range(1, 251)]
        e = c["expected"]
        self.assertEqual(risk.tail_k(250, c["inputs"]["conf"]), e["k"])
        var, es = risk.hist_var_es(rets, c["inputs"]["conf"])
        check(self, var, e["var"], c, msg="var")
        check(self, es, e["es"], c, msg="es")


class ParametricTest(unittest.TestCase):
    def test_normal_var_es(self):
        c = CASES["VAR-PARAM"]
        sigma = c["inputs"]["sigma"]
        for conf in c["inputs"]["conf"]:
            e = c["expected"][str(conf)]
            var, es = risk.param_var_es(sigma, conf)
            check(self, var, e["var"], c, msg=("var", conf))
            check(self, es, e["es"], c, msg=("es", conf))
            self.assertGreater(es, var)


def _paths(n: int) -> tuple[list[str], dict[str, dict[str, float]]]:
    d, dates = date(2024, 1, 1), []
    while len(dates) < n:
        if d.weekday() < 5:
            dates.append(d.isoformat())
        d += timedelta(days=1)
    a, b, ca, cb = 20.0, 50.0, {}, {}
    for t, x in enumerate(dates):
        if t:
            a *= 1 + 0.02 * math.sin(1.3 * t) + 0.004 * math.cos(0.7 * t)
            b *= 1 + 0.015 * math.cos(0.9 * t + 0.4) - 0.006 * math.sin(2.1 * t)
        ca[x], cb[x] = a, b
    return dates, {"AAA3": ca, "BBB3": cb}


class PortfolioTest(unittest.TestCase):
    def test_analyse_against_independent_implementation(self):
        c = CASES["VAR-PORTFOLIO"]
        i = c["inputs"]
        dates, closes = _paths(i["days"])
        holdings = [{**h, "currency": "BRL"} for h in i["holdings"]]
        out = risk.analyse(holdings, closes, None, conf=i["conf"], horizon=i["horizon"], since="")

        # reference: constant weights from the last close
        mv = {h["ticker"]: h["qty"] * closes[h["ticker"]][dates[-1]] for h in holdings}
        total = sum(mv.values())
        w = {t: v / total for t, v in mv.items()}
        r = {t: [closes[t][b] / closes[t][a] - 1 for a, b in zip(dates, dates[1:])] for t in closes}
        port = [sum(w[t] * r[t][k] for t in w) for k in range(len(dates) - 1)]
        n = len(port)
        k = math.ceil(n * (1 - Fraction(str(i["conf"]))))        # exact rational arithmetic: 79 x 1/20 = 3.95 -> 4
        self.assertEqual(k, 4)
        worst = sorted(port)[:k]
        h = math.sqrt(i["horizon"])
        mean = {t: sum(x) / n for t, x in r.items()}
        cov = {(s, t): sum((r[s][j] - mean[s]) * (r[t][j] - mean[t]) for j in range(n)) / (n - 1) for s in r for t in r}
        sigma = math.sqrt(sum(w[s] * w[t] * cov[(s, t)] for s in w for t in w))
        z = 1.6448536269514722
        phi = math.exp(-z * z / 2) / math.sqrt(2 * math.pi)
        want = {"var_hist": -worst[-1] * h, "es_hist": -sum(worst) / k * h, "var_param": z * sigma * h,
                "es_param": sigma * phi / (1 - i["conf"]) * h, "vol": sigma * math.sqrt(252)}
        m = out["metrics"]
        for key, val in want.items():
            # rel tolerance x max(1, |value|): VaR fractions are < 1, so these compare at 1e-10 absolute
            check(self, m[key], val, c, msg=key)
        check(self, m["var_hist_brl"] / total, want["var_hist"], c, msg="var_hist_brl / value")
        self.assertEqual(out["n_obs"], n)
        # Euler components add up to sigma; historical ES contributions add up to the ES
        shares = sum(p["risk_share"] for p in out["positions"])
        self.assertAlmostEqual(shares, 1.0, delta=1e-12)
        es_brl = sum(p["es_contrib_brl"] for p in out["positions"])
        self.assertLessEqual(abs(es_brl - m["es_hist_brl"]), 1e-9 * m["es_hist_brl"])
        # the 1-day row of the table is the 10-day row / sqrt(10)
        one = next(x for x in out["var_table"] if x["conf"] == i["conf"] and x["horizon"] == 1)
        check(self, one["hist_var"] * h, m["var_hist"], c, msg="sqrt(h) scaling")


if __name__ == "__main__":
    unittest.main()
