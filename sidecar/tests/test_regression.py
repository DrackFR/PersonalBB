"""REG (regression.py, OB-3.4): alignment/resampling (stdlib, always run) and the regression itself (analysis pack).

Reference values, none of them taken from statsmodels:
  * NIST StRD Longley, certified values (https://www.itl.nist.gov/div898/strd/lls/data/Longley.shtml, file
    https://www.itl.nist.gov/div898/strd/lls/data/LINKS/DATA/Longley.dat; Longley 1967, JASA 62, 819-841): tolerance
    1e-6 relative (the certified values have 15 digits; the ill-conditioned design still gives >= 8 correct digits in
    double precision, so 1e-6 leaves two digits of margin).
  * a 5-point regression solved in closed form on paper (docstring of TestHandComputed);
  * Durbin-Watson, VIF, Breusch-Pagan, Breusch-Godfrey, Jarque-Bera, HC0/HC1/HC3, Newey-West and the rolling fit
    recomputed here with plain numpy / math from their textbook definitions (tolerance 1e-8 relative: same arithmetic,
    different order of operations).
"""

from _isolation import TMP as _TMP  # noqa: F401

import datetime
import math
import random
import unittest
from unittest import mock

from personalbb_worker import packs, regression

HAVE = packs.available("analysis")

# NIST StRD Longley: y, x1..x6 (16 rows)
LONGLEY = [
    (60323, 83.0, 234289, 2356, 1590, 107608, 1947), (61122, 88.5, 259426, 2325, 1456, 108632, 1948),
    (60171, 88.2, 258054, 3682, 1616, 109773, 1949), (61187, 89.5, 284599, 3351, 1650, 110929, 1950),
    (63221, 96.2, 328975, 2099, 3099, 112075, 1951), (63639, 98.1, 346999, 1932, 3594, 113270, 1952),
    (64989, 99.0, 365385, 1870, 3547, 115094, 1953), (63761, 100.0, 363112, 3578, 3350, 116219, 1954),
    (66019, 101.2, 397469, 2904, 3048, 117388, 1955), (67857, 104.6, 419180, 2822, 2857, 118734, 1956),
    (68169, 108.4, 442769, 2936, 2798, 120445, 1957), (66513, 110.8, 444546, 4681, 2637, 121950, 1958),
    (68655, 112.6, 482704, 3813, 2552, 123366, 1959), (69564, 114.2, 502601, 3931, 2514, 125368, 1960),
    (69331, 115.7, 518173, 4806, 2572, 127852, 1961), (70551, 116.9, 554894, 4007, 2827, 130081, 1962)]
# certified (estimate, standard deviation of estimate) for B0..B6
CERT = [(-3482258.63459582, 890420.383607373), (15.0618722713733, 84.9149257747669),
        (-0.358191792925910E-01, 0.334910077722432E-01), (-2.02022980381683, 0.488399681651699),
        (-1.03322686717359, 0.214274163161675), (-0.511041056535807E-01, 0.226073200069370),
        (1829.15146461355, 455.478499142212)]
CERT_SD, CERT_R2, CERT_F = 304.854073561965, 0.995479004577296, 330.285339234588


def rel(a, b):
    return abs(a - b) / abs(b)


def dates(n):
    d0 = datetime.date(2000, 1, 1)
    return [(d0 + datetime.timedelta(days=i)).isoformat() for i in range(n)]


class TestAlignment(unittest.TestCase):
    def test_split_top_keeps_calc_commas(self):
        self.assertEqual(regression._split_top("SGS:4390,ACC(SGS:433,12), PETR4"), ["SGS:4390", "ACC(SGS:433,12)", "PETR4"])

    def test_resample_last_month_and_week(self):
        d = ["2024-01-02", "2024-01-31", "2024-02-01", "2024-02-29"]
        k, ds, vs = regression.resample_last(d, [1, 2, 3, 4], "M")
        self.assertEqual((k, ds, vs), (["2024-01", "2024-02"], ["2024-01-31", "2024-02-29"], [2, 4]))
        k, ds, vs = regression.resample_last(["2024-01-01", "2024-01-05", "2024-01-08"], [1, 2, 3], "W")
        self.assertEqual(vs, [2, 3])     # Mon 1 and Fri 5 Jan are ISO week 1; Mon 8 Jan is week 2

    def test_inner_join_reports_dropped(self):
        a = {"name": "a", "keys": ["d1", "d2", "d3"], "dates": ["d1", "d2", "d3"], "values": [1, 2, 3]}
        b = {"name": "b", "keys": ["d2", "d3", "d4", "d5"], "dates": ["d2", "d3", "d4", "d5"], "values": [20, 30, 40, 50]}
        r = regression.align([a, b])
        self.assertEqual(r["cols"], [[2, 3], [20, 30]])
        self.assertEqual([s["dropped"] for s in r["align"]["series"]], [1, 2])

    def test_monthly_series_joins_month_end_close_by_period(self):
        a = {"name": "sgs", "keys": ["2024-01", "2024-02"], "dates": ["2024-01-01", "2024-02-01"], "values": [5, 6]}
        k, ds, vs = regression.resample_last(["2024-01-15", "2024-01-31", "2024-02-29"], [10, 11, 12], "M")
        b = {"name": "px", "keys": k, "dates": ds, "values": vs}
        self.assertEqual(regression.align([a, b])["cols"], [[5, 6], [11, 12]])

    def test_transforms(self):
        d, v = regression._transform(["a", "b", "c"], [1.0, 2.0, 4.0], "RET")
        self.assertEqual(d, ["b", "c"])
        self.assertAlmostEqual(v[0], math.log(2), 15)
        self.assertEqual(regression._transform(["a", "b", "c"], [1.0, 2.0, 4.0], "DIFF")[1], [1.0, 2.0])
        self.assertEqual(regression._transform(["a", "b", "c"], [1.0, 2.0, 4.0], "PCT")[1], [1.0, 1.0])
        with self.assertRaises(ValueError):
            regression._transform(["a", "b"], [1.0, -1.0], "RET")

    def test_without_pack_answers_424(self):
        with mock.patch.object(packs, "require", side_effect=packs.PackMissing("analysis")):
            with self.assertRaises(packs.PackMissing) as cm:
                regression.h_reg({"y": "SGS:433", "x": "SGS:4390"})
        self.assertEqual(cm.exception.status, 424)


@unittest.skipUnless(HAVE, "analysis pack not installed")
class TestLongley(unittest.TestCase):
    def test_certified_values(self):
        y = [r[0] for r in LONGLEY]
        X = [r[1:] for r in LONGLEY]
        out = regression.analyze(dates(16), y, X, ["x1", "x2", "x3", "x4", "x5", "x6"])
        for c, (est, sd) in zip(out["coefs"], CERT):
            self.assertLess(rel(c["coef"], est), 1e-6, c["name"])
            self.assertLess(rel(c["se"], sd), 1e-6, c["name"])
        self.assertLess(rel(out["fit"]["resid_sd"], CERT_SD), 1e-6)
        self.assertLess(rel(out["fit"]["r2"], CERT_R2), 1e-6)
        self.assertLess(rel(out["fit"]["f"], CERT_F), 1e-6)
        self.assertEqual(out["fit"]["df_resid"], 9)
        self.assertLess(rel(out["coefs"][3]["t"], CERT[3][0] / CERT[3][1]), 1e-6)   # t = estimate / sd of estimate
        codes = {w["code"] for w in out["warnings"]}
        self.assertIn("vif_high", codes)      # Longley is the textbook collinear example
        self.assertIn("cond_high", codes)


@unittest.skipUnless(HAVE, "analysis pack not installed")
class TestHandComputed(unittest.TestCase):
    """x = 1..5, y = 1 + 2x + e with e = (1, -2, 0, 2, -1). e sums to 0 and sum(x e) = 1 - 4 + 0 + 8 - 5 = 0, so e IS the
    OLS residual and the fit is b0 = 1, b1 = 2 exactly. SSR = 10, s^2 = 10/(5-2) = 10/3, Sxx = 10, xbar = 3:
    se(b1) = sqrt(s^2/Sxx) = sqrt(1/3); se(b0) = sqrt(s^2 (1/5 + xbar^2/Sxx)) = sqrt(11/3); Syy = 4*10 + 10 = 50, so
    R^2 = 0.8, adj R^2 = 1 - 0.2*4/3, F = R^2/(1-R^2)*3 = 12, t(b1) = 2/sqrt(1/3) = 2 sqrt(3). Durbin-Watson =
    sum((e_t - e_{t-1})^2)/sum(e^2) = (9+4+4+9)/10 = 2.6."""

    def setUp(self):
        e = [1, -2, 0, 2, -1]
        self.x = [1, 2, 3, 4, 5]
        self.y = [1 + 2 * x + ei for x, ei in zip(self.x, e)]
        self.out = regression.analyze(dates(5), self.y, [[v] for v in self.x], ["x"], bg=1)

    def test_closed_form(self):
        c = {r["name"]: r for r in self.out["coefs"]}
        self.assertAlmostEqual(c["const"]["coef"], 1.0, 9)
        self.assertAlmostEqual(c["x"]["coef"], 2.0, 9)
        self.assertAlmostEqual(c["x"]["se"], math.sqrt(1 / 3), 9)
        self.assertAlmostEqual(c["const"]["se"], math.sqrt(11 / 3), 9)
        self.assertAlmostEqual(c["x"]["t"], 2 * math.sqrt(3), 9)
        f = self.out["fit"]
        self.assertAlmostEqual(f["r2"], 0.8, 9)
        self.assertAlmostEqual(f["r2_adj"], 1 - 0.2 * 4 / 3, 9)
        self.assertAlmostEqual(f["f"], 12.0, 8)
        self.assertEqual((f["n"], f["df_resid"]), (5, 3))
        self.assertAlmostEqual(f["resid_sd"], math.sqrt(10 / 3), 9)
        # 95 % CI half-width = t(0.975; 3) * se, t(0.975; 3) = 3.182446305 (standard table value)
        self.assertAlmostEqual(c["x"]["ci_hi"] - c["x"]["coef"], 3.182446305 * math.sqrt(1 / 3), 7)

    def test_durbin_watson_by_hand(self):
        self.assertAlmostEqual(self.out["diagnostics"]["dw"]["stat"], 2.6, 9)

    def test_residual_series(self):
        self.assertEqual([round(v, 9) for v in self.out["series"]["resid"]], [1, -2, 0, 2, -1])


@unittest.skipUnless(HAVE, "analysis pack not installed")
class TestDiagnosticsByHand(unittest.TestCase):
    def setUp(self):
        import numpy as np
        self.np = np
        rnd = random.Random(20261110)
        n = 60
        self.n = n
        self.x1 = [rnd.gauss(0, 1) for _ in range(n)]
        self.x2 = [0.8 * a + 0.6 * rnd.gauss(0, 1) for a in self.x1]
        e = [rnd.gauss(0, math.exp(1.2 * a)) for a in self.x1]            # heteroskedastic in x1
        for i in range(1, n):
            e[i] += 0.4 * e[i - 1]                                    # AR(1)
        self.y = [1 + 0.5 * a - 0.3 * b + ei for a, b, ei in zip(self.x1, self.x2, e)]
        self.X = np.column_stack([np.ones(n), self.x1, self.x2])
        self.b = np.linalg.lstsq(self.X, np.array(self.y), rcond=None)[0]
        self.e = np.array(self.y) - self.X @ self.b

    def run_reg(self, **kw):
        return regression.analyze(dates(self.n), self.y, list(zip(self.x1, self.x2)), ["x1", "x2"], **kw)

    def test_vif_two_regressors(self):
        r = self.np.corrcoef(self.x1, self.x2)[0, 1]
        want = 1 / (1 - r * r)                       # with 2 regressors, R^2_j of x_j on the other is r^2
        for v in self.run_reg()["vif"]:
            self.assertLess(rel(v["vif"], want), 1e-9)

    def test_breusch_pagan_is_n_r2_of_aux(self):
        np = self.np
        e2 = self.e ** 2
        g = np.linalg.lstsq(self.X, e2, rcond=None)[0]
        r2 = 1 - ((e2 - self.X @ g) ** 2).sum() / ((e2 - e2.mean()) ** 2).sum()
        lm = self.n * r2
        out = self.run_reg()["diagnostics"]["bp"]
        self.assertLess(rel(out["stat"], lm), 1e-8)
        self.assertEqual(out["df"], 2)
        self.assertLess(rel(out["p"], math.exp(-lm / 2)), 1e-8)   # chi2(2) survival function is exp(-x/2)

    def test_breusch_godfrey_lag1_by_hand(self):
        np = self.np
        lag = np.concatenate([[0.0], self.e[:-1]])      # pre-sample residual set to 0 (Breusch-Godfrey's convention)
        Z = np.column_stack([self.X, lag])
        g = np.linalg.lstsq(Z, self.e, rcond=None)[0]
        r2 = 1 - ((self.e - Z @ g) ** 2).sum() / ((self.e - self.e.mean()) ** 2).sum()
        lm = self.n * r2
        out = self.run_reg(bg=1)["diagnostics"]["bg"]
        self.assertLess(rel(out["stat"], lm), 1e-8)
        self.assertLess(rel(out["p"], math.erfc(math.sqrt(lm / 2))), 1e-8)   # chi2(1) sf = erfc(sqrt(x/2))

    def test_jarque_bera_formula(self):
        e, n = self.e, self.n
        m2, m3, m4 = (e ** 2).mean(), (e ** 3).mean(), (e ** 4).mean()
        jb = n / 6 * (m3 ** 2 / m2 ** 3 + (m4 / m2 ** 2 - 3) ** 2 / 4)
        out = self.run_reg()["diagnostics"]["jb"]
        self.assertLess(rel(out["stat"], jb), 1e-8)
        self.assertLess(rel(out["p"], math.exp(-jb / 2)), 1e-8)

    def test_hc_sandwiches_by_hand(self):
        np = self.np
        XtXi = np.linalg.inv(self.X.T @ self.X)
        V0 = XtXi @ (self.X.T * self.e ** 2) @ self.X @ XtXi
        for c, s in zip(self.run_reg(cov="HC0")["coefs"], np.sqrt(np.diag(V0))):
            self.assertLess(rel(c["se"], s), 1e-8)
        for c, s in zip(self.run_reg(cov="HC1")["coefs"], np.sqrt(np.diag(V0) * self.n / (self.n - 3))):
            self.assertLess(rel(c["se"], s), 1e-8)
        h = np.einsum("ij,jk,ik->i", self.X, XtXi, self.X)
        V3 = XtXi @ (self.X.T * (self.e / (1 - h)) ** 2) @ self.X @ XtXi
        for c, s in zip(self.run_reg(cov="HC3")["coefs"], np.sqrt(np.diag(V3))):
            self.assertLess(rel(c["se"], s), 1e-8)

    def test_newey_west_by_hand(self):
        """HAC = (X'X)^-1 [sum e^2 xx' + sum_l w_l sum_t e_t e_{t-l} (x_t x_{t-l}' + x_{t-l} x_t')] (X'X)^-1, w_l = 1 - l/(L+1)."""
        np = self.np
        L = 3
        X, e = self.X, self.e
        S = (X.T * e ** 2) @ X
        for l in range(1, L + 1):
            G = (X[l:].T * (e[l:] * e[:-l])) @ X[:-l]
            S += (1 - l / (L + 1)) * (G + G.T)
        XtXi = np.linalg.inv(X.T @ X)
        V = XtXi @ S @ XtXi
        out = self.run_reg(cov="HAC", lags=L)
        for c, s in zip(out["coefs"], np.sqrt(np.diag(V))):
            self.assertLess(rel(c["se"], s), 1e-8)
        self.assertEqual(out["lags"], L)
        # lags = 0 collapses to HC0
        z = self.run_reg(cov="HAC", lags=0)["coefs"]
        h0 = self.run_reg(cov="HC0")["coefs"]
        for a, b in zip(z, h0):
            self.assertLess(rel(a["se"], b["se"]), 1e-9)

    def test_rolling_last_window_equals_ols_on_window(self):
        np = self.np
        w = 25
        out = self.run_reg(roll=w)
        Xw, yw = self.X[-w:], np.array(self.y)[-w:]
        g = np.linalg.lstsq(Xw, yw, rcond=None)[0]
        ew = yw - Xw @ g
        se = np.sqrt(np.diag((ew ** 2).sum() / (w - 3) * np.linalg.inv(Xw.T @ Xw)))
        for s, b, sd in zip(out["rolling"]["series"], g, se):
            self.assertLess(rel(s["beta"][-1], b), 1e-8)
            self.assertLess(rel(s["t"][-1], b / sd), 1e-8)
        self.assertEqual(len(out["rolling"]["dates"]), self.n - w + 1)

    def test_robust_cov_silences_the_nonrobust_warning(self):
        self.assertIn("hetero_nonrobust", {w["code"] for w in self.run_reg()["warnings"]})
        self.assertNotIn("hetero_nonrobust", {w["code"] for w in self.run_reg(cov="HC3")["warnings"]})

    def test_no_const_is_uncentered(self):
        np = self.np
        out = regression.analyze(dates(self.n), self.y, list(zip(self.x1, self.x2)), ["x1", "x2"], const=False)
        Xn, yv = self.X[:, 1:], np.array(self.y)
        e = yv - Xn @ np.linalg.lstsq(Xn, yv, rcond=None)[0]
        self.assertLess(rel(out["fit"]["r2"], 1 - (e ** 2).sum() / (yv ** 2).sum()), 1e-9)   # uncentred R^2
        self.assertTrue(out["fit"]["r2_uncentered"])
        self.assertEqual([c["name"] for c in out["coefs"]], ["x1", "x2"])


@unittest.skipUnless(HAVE, "analysis pack not installed")
class TestGlsarAndRoute(unittest.TestCase):
    def test_glsar_recovers_ar1_coefficient(self):
        """y = 2 + 1.5 x + u, u_t = 0.7 u_{t-1} + eps, n = 600, seeded: rho-hat within 0.1 of 0.7 (its s.e. is about
        1/sqrt(600) = 0.04), slope within 0.15 of 1.5; OLS Durbin-Watson near 2(1 - 0.7) = 0.6."""
        rnd = random.Random(5)
        n = 600
        x = [rnd.gauss(0, 1) for _ in range(n)]
        u = [0.0]
        for _ in range(n - 1):
            u.append(0.7 * u[-1] + rnd.gauss(0, 1))
        y = [2 + 1.5 * a + b for a, b in zip(x, u)]
        g = regression.analyze(dates(n), y, [[v] for v in x], ["x"], method="GLSAR")
        o = regression.analyze(dates(n), y, [[v] for v in x], ["x"])
        self.assertLess(abs(g["rho"] - 0.7), 0.1)
        self.assertLess(abs(g["coefs"][1]["coef"] - 1.5), 0.15)
        self.assertLess(abs(o["diagnostics"]["dw"]["stat"] - 0.6), 0.15)
        self.assertIn("autocorr_nonrobust", {w["code"] for w in o["warnings"]})
        self.assertNotIn("autocorr_nonrobust", {w["code"] for w in g["warnings"]})

    def test_route_resamples_aligns_and_reports(self):
        """Monthly SERIES y (level) and a daily price x with freq=M and tr=LEVEL,RET: x is resampled to the month's
        last close and turned into log returns. y_t = 3 + 0.5 RET(x)_t exactly, so slope 0.5, intercept 3."""
        rnd = random.Random(3)
        px, d, v = [], [], 100.0
        day = datetime.date(2020, 1, 1)
        while day < datetime.date(2022, 1, 1):
            if day.weekday() < 5:
                v *= math.exp(rnd.gauss(0, 0.01))
                px.append(v)
                d.append(day.isoformat())
            day += datetime.timedelta(days=1)
        keys, _, mv = regression.resample_last(d, px, "M")
        rets = [math.log(b / a) for a, b in zip(mv, mv[1:])]
        yv = [50.0] + [3 + 0.5 * r for r in rets]       # 24 monthly levels; the first has no return and drops out
        ydates = [k + "-01" for k in keys]

        def fake_load(tok, years):
            if tok == "SGS:1":
                return {"kind": "series", "id": "SGS:1", "label": "y", "unit": "", "source": "t", "dates": ydates, "values": yv}
            return {"kind": "security", "id": "PX", "label": "px", "unit": "", "source": "t", "dates": d, "values": px}
        with mock.patch.object(regression, "_load", fake_load):
            out = regression.h_reg({"y": "SGS:1", "x": "PX", "freq": "M", "tr": "LEVEL,RET"})
        c = {r["name"]: r for r in out["coefs"]}
        self.assertAlmostEqual(c["PX"]["coef"], 0.5, 6)
        self.assertAlmostEqual(c["const"]["coef"], 3.0, 6)
        self.assertEqual(out["align"]["n"], 23)       # 24 joined months, the first has no return
        self.assertEqual([s["dropped"] for s in out["align"]["series"]], [0, 0])
        self.assertEqual(out["align"]["span_dropped"], 0)
        self.assertEqual(out["inputs"][1]["tr"], "RET")

    def test_levels_of_random_walks_warn_spurious(self):
        rnd = random.Random(1)
        a, b = [0.0], [0.0]
        for _ in range(299):
            a.append(a[-1] + rnd.gauss(0, 1))
            b.append(b[-1] + rnd.gauss(0, 1))
        ds = [f"{2000 + i // 12}-{1 + i % 12:02d}-15" for i in range(300)]

        def fake_load(tok, years):
            return {"kind": "series", "id": tok, "label": tok, "unit": "", "source": "t", "dates": ds,
                    "values": a if tok == "SGS:1" else b}
        with mock.patch.object(regression, "_load", fake_load):
            out = regression.h_reg({"y": "SGS:1", "x": "SGS:2"})
            out2 = regression.h_reg({"y": "SGS:1", "x": "SGS:2", "tr": "DIFF"})
        self.assertIn("spurious_levels", {w["code"] for w in out["warnings"]})
        self.assertNotIn("spurious_levels", {w["code"] for w in out2["warnings"]})

    def test_bad_arguments(self):
        for q in ({"y": "SGS:1"}, {"y": "SGS:1", "x": "SGS:2", "cov": "HC9"}, {"y": "SGS:1", "x": "SGS:2", "tr": "FOO"}):
            with self.assertRaises(ValueError):
                regression.h_reg(q)


class TestWork2(unittest.TestCase):
    """Review fixes: calendars, ids (stdlib parts run without the pack)."""

    def test_transform_joined_does_not_difference_across_a_missing_month(self):
        keys = ["2024-01", "2024-02", "2024-04", "2024-05"]
        ds = [k + "-28" for k in keys]
        d, cols, span = regression.transform_joined(keys, ds, [[1.0, 2.0, 4.0, 8.0]], ["DIFF"], "M")
        self.assertEqual((d, cols, span), (["2024-02-28", "2024-05-28"], [[1.0, 4.0]], 1))   # Feb-Jan = 1, May-Apr = 4; Apr-Feb dropped
        # no freq: differences over the joined common dates (same horizon for every variable)
        self.assertEqual(regression.transform_joined(keys, ds, [[1.0, 2.0, 4.0, 8.0]], ["DIFF"], None)[1], [[1.0, 2.0, 4.0]])

    def test_dedupe_keeps_last_and_counts(self):
        self.assertEqual(regression.dedupe(["2024-01-02", "2024-01-01", "2024-01-02"], [1, 2, 3]), (["2024-01-01", "2024-01-02"], [2, 3], 1))

    def test_id_forms_go_to_the_loader_and_expressions_to_calc(self):
        from personalbb_worker import forecast, memorystats
        seen = []

        def li(sid, yrs):
            seen.append(("id", sid))
            return {"kind": "security", "id": sid, "label": sid, "dates": [], "values": []}

        def ex(q):
            seen.append(("expr", q["expr"]))
            return {"kind": "expr", "id": q["expr"], "label": q["expr"], "dates": [], "values": []}
        with mock.patch.object(forecast, "load_input", li), mock.patch.object(memorystats, "load", ex):
            for tok in ("USDBRL=X", "^BVSP", "IDX_BVSP.YF", "SGS:433", "BRK-B", "PETR4-VALE3", "petr4"):
                regression._load(tok, None)
            for tok in ("SGS:433-SGS:432", "ACC(SGS:433,12)", "PETR4 - VALE3", "SGS:433+SGS:432"):
                regression._load(tok, None)
        self.assertEqual([k for k, _ in seen], ["id"] * 7 + ["expr"] * 4)
        self.assertEqual(seen[0][1], "USDBRL=X")
        self.assertEqual(seen[2][1], "IDX_BVSP.YF")
        self.assertEqual(seen[6][1], "PETR4")


@unittest.skipUnless(HAVE, "analysis pack not installed")
class TestWork2Pack(unittest.TestCase):
    def setUp(self):
        rnd = random.Random(77)
        self.n = 80
        self.x = [rnd.gauss(0, 1) for _ in range(self.n)]
        self.y = [1 + 0.5 * a + rnd.gauss(0, 1) for a in self.x]

    def run_reg(self, **kw):
        return regression.analyze(dates(self.n), self.y, [[v] for v in self.x], ["x"], **kw)

    def test_hac_lags_at_or_above_n_minus_1_refused_and_high_lags_warn(self):
        for L in (self.n - 1, self.n, 500):
            with self.assertRaises(ValueError):
                self.run_reg(cov="HAC", lags=L)
        self.assertIn("hac_lags_high", {w["code"] for w in self.run_reg(cov="HAC", lags=30)["warnings"]})
        self.assertNotIn("hac_lags_high", {w["code"] for w in self.run_reg(cov="HAC", lags=4)["warnings"]})

    def test_route_refuses_big_lags(self):
        def fl(tok, years):
            return {"kind": "series", "id": tok, "label": tok, "unit": "", "source": "t", "dates": dates(self.n),
                    "values": self.y if tok == "SGS:1" else self.x}
        with mock.patch.object(regression, "_load", fl):
            with self.assertRaises(ValueError):
                regression.h_reg({"y": "SGS:1", "x": "SGS:2", "cov": "HAC", "lags": "90"})

    def test_same_asset_with_missing_days_gives_beta_one_r2_one(self):
        """Reviewer case: B is A with 5 percent of the days missing. Returns computed on each calendar would mismatch
        horizons (beta 0.9485); joining the levels first makes both returns span the same days: beta 1, R^2 1."""
        rnd = random.Random(8)
        d = dates(400)
        a, v = [], 100.0
        for _ in d:
            v *= math.exp(rnd.gauss(0, 0.01))
            a.append(v)
        miss = set(rnd.sample(range(400), 20))
        bd = [x for i, x in enumerate(d) if i not in miss]
        bv = [x for i, x in enumerate(a) if i not in miss]

        def fl(tok, years):
            return {"kind": "security", "id": tok, "label": tok, "unit": "", "source": "t", "dates": d if tok == "A" else bd,
                    "values": a if tok == "A" else bv}
        with mock.patch.object(regression, "_load", fl):
            out = regression.h_reg({"y": "A", "x": "B"})
        c = {r["name"]: r for r in out["coefs"]}
        self.assertAlmostEqual(c["B"]["coef"], 1.0, 9)
        self.assertAlmostEqual(out["fit"]["r2"], 1.0, 9)
        self.assertEqual(out["align"]["series"][0]["dropped"], 20)
        self.assertEqual(out["align"]["n"], 379)      # 380 common dates, one return lost

    def test_freq_m_missing_month_drops_row_and_counts(self):
        rnd = random.Random(9)
        months = [f"{2018 + i // 12}-{1 + i % 12:02d}" for i in range(48)]
        a = [100.0]
        for _ in range(47):
            a.append(a[-1] * math.exp(rnd.gauss(0, 0.03)))
        keep = [i for i in range(48) if i != 20]
        ds = [m + "-28" for m in months]

        def fl(tok, years):
            idx = range(48) if tok == "A" else keep
            return {"kind": "security", "id": tok, "label": tok, "unit": "", "source": "t", "dates": [ds[i] for i in idx], "values": [a[i] for i in idx]}
        with mock.patch.object(regression, "_load", fl):
            out = regression.h_reg({"y": "A", "x": "B", "freq": "M"})
        self.assertEqual(out["align"]["span_dropped"], 1)
        self.assertEqual(out["align"]["n"], 47 - 1 - 1)      # 47 joined months, first has no return, one row spans the gap
        self.assertAlmostEqual(out["coefs"][1]["coef"], 1.0, 9)
        self.assertIn("span_dropped", {w["code"] for w in out["warnings"]})

    def test_duplicates_reported_apart_from_join_drops(self):
        d = dates(60)
        rnd = random.Random(2)
        a = [rnd.gauss(0, 1) for _ in d]
        dd = d[:11] + [d[10]] + d[11:]

        def fl(tok, years):
            if tok == "SGS:1":
                return {"kind": "series", "id": tok, "label": tok, "unit": "", "source": "t", "dates": dd, "values": a[:11] + [a[10]] + a[11:]}
            return {"kind": "series", "id": tok, "label": tok, "unit": "", "source": "t", "dates": d, "values": [v + rnd.gauss(0, 1) for v in a]}
        with mock.patch.object(regression, "_load", fl):
            out = regression.h_reg({"y": "SGS:1", "x": "SGS:2"})
        self.assertEqual(out["align"]["duplicates"][0]["rows"], 1)
        self.assertEqual(out["align"]["series"][0]["dropped"], 0)
        self.assertIn("duplicates", {w["code"] for w in out["warnings"]})

    def test_partial_current_month_is_dropped_and_flagged(self):
        today = datetime.date.today()
        d = [(today - datetime.timedelta(days=i)).isoformat() for i in range(900, -1, -1)]
        rnd = random.Random(4)
        a, v = [], 100.0
        for _ in d:
            v *= math.exp(rnd.gauss(0, 0.01))
            a.append(v)
        b = [x * math.exp(rnd.gauss(0, 0.01)) for x in a]

        def fl(tok, years):
            return {"kind": "security", "id": tok, "label": tok, "unit": "", "source": "t", "dates": d, "values": a if tok == "A" else b}
        with mock.patch.object(regression, "_load", fl):
            out = regression.h_reg({"y": "A", "x": "B", "freq": "M"})
        self.assertEqual(out["align"]["partial_period"], ["A", "B"])
        self.assertLess(out["align"]["last"], today.isoformat()[:7] + "-01")

    def test_glsar_reports_transformed_vs_original_and_drops_ic(self):
        rnd = random.Random(5)
        n = 200
        x = [rnd.gauss(0, 1) for _ in range(n)]
        u = [0.0]
        for _ in range(n - 1):
            u.append(0.6 * u[-1] + rnd.gauss(0, 1))
        y = [2 + 1.5 * a + b for a, b in zip(x, u)]
        g = regression.analyze(dates(n), y, [[v] for v in x], ["x"], method="GLSAR")
        f = g["fit"]
        self.assertTrue(f["whitened"])
        self.assertEqual((f["n"], f["n_used"]), (n, n - 1))
        self.assertIsNone(f["aic"])
        self.assertIsNone(f["bic"])
        self.assertTrue(f["converged"])
        self.assertGreaterEqual(f["iterations"], 1)
        b0, b1 = g["coefs"][0]["coef"], g["coefs"][1]["coef"]
        e = [yi - b0 - b1 * xi for xi, yi in zip(x, y)]
        ssr = sum(w * w for w in e)
        my = sum(y) / n
        sst = sum((w - my) ** 2 for w in y)
        self.assertAlmostEqual(f["r2_original"], 1 - ssr / sst, 8)             # by hand from the returned coefficients
        self.assertAlmostEqual(f["resid_sd_original"], math.sqrt(ssr / (n - 2)), 8)
        self.assertIn("GLSAR", g["diagnostics"]["white"]["error"])

    def test_bg_rejection_warns_under_hc3_not_under_hac(self):
        rnd = random.Random(12)
        n = 200
        x = [rnd.gauss(0, 1) for _ in range(n)]
        u = [0.0]
        for _ in range(n - 1):
            u.append(0.7 * u[-1] + rnd.gauss(0, 1))
        y = [1 + a + b for a, b in zip(x, u)]
        for cov, want in (("nonrobust", True), ("HC3", True), ("HAC", False)):
            out = regression.analyze(dates(n), y, [[v] for v in x], ["x"], cov=cov)
            self.assertEqual("autocorr_nonrobust" in {w["code"] for w in out["warnings"]}, want, cov)

    def test_dw_is_reference_only(self):
        dw = self.run_reg()["diagnostics"]["dw"]
        self.assertTrue(dw["reference_only"])
        self.assertNotIn("reject", dw)

    def test_spurious_needs_y_and_x_i1_and_nonstationary_residuals(self):
        rnd = random.Random(21)
        n = 300
        rw = [0.0]
        for _ in range(n - 1):
            rw.append(rw[-1] + rnd.gauss(0, 1))
        wn = [rnd.gauss(0, 1) for _ in range(n)]
        co = [2 * v + rnd.gauss(0, 1) for v in rw]       # cointegrated with rw: stationary residuals
        ds = [f"{2000 + i // 12}-{1 + i % 12:02d}-15" for i in range(n)]

        def mk(yv):
            def fl(tok, years):
                return {"kind": "series", "id": tok, "label": tok, "unit": "", "source": "t", "dates": ds, "values": yv if tok == "SGS:1" else rw}
            return fl
        for yv in (wn, co):    # stationary y with an I(1) x, and cointegrated levels: neither is flagged
            with mock.patch.object(regression, "_load", mk(yv)):
                out = regression.h_reg({"y": "SGS:1", "x": "SGS:2"})
            self.assertNotIn("spurious_levels", {w["code"] for w in out["warnings"]})


if __name__ == "__main__":
    unittest.main()
