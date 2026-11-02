"""NEFIN: parsing NEFIN-USP's factor file (documented layout, variants, format changes), provenance and fixtures,
the statistics / period table / rolling windows, the daily regression recovering known betas with Newey–West errors,
return alignment, the LEDGER bases (current weights, realised TWR) and the handler end to end (offline)."""

import _isolation  # noqa: F401

import math
import random
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from personalbb_worker import config, ledger, nefin as N, performance, quantdata, totalreturn
from personalbb_worker.calendar_br import is_business_day
from personalbb_worker.net import SourceError
from personalbb_worker.sources import nefin as S

# The layout the `nefin` package (PyPI 0.1.0) documents for risk-factors/nefin_factors.csv.
CSV = b'''"","Date","Rm_minus_Rf","SMB","HML","WML","IML","Risk_Free"
"1",2001-01-02,0.00660063299326548,0.115836998553672,0.0601153507912085,-0.00491699156244864,0.00787837722397337,0.000578516538294771
"2",2001-01-03,0.0624274996096267,0.0383097794477492,0.00844817019052758,-0.03709321416758,0.018070335041524,0.00057714347804283
'''


def business_days(n: int, end: date = date(2026, 10, 30)) -> list[str]:
    out, d = [], end
    while len(out) < n:
        if is_business_day(d):
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return out[::-1]


def table(n: int, seed: int = 7, end: date = date(2026, 10, 30)) -> dict:
    rng = random.Random(seed)
    t = {"dates": business_days(n, end)}
    for f, sd in zip(S.FACTORS, (0.014, 0.006, 0.006, 0.007, 0.005)):
        t[f] = [rng.gauss(0.0002, sd) for _ in range(n)]
    t["RF"] = [0.0004] * n
    return t


class ParseTest(unittest.TestCase):
    def test_documented_layout(self):
        d = S.parse(CSV)
        self.assertEqual(d["dates"], ["2001-01-02", "2001-01-03"])
        self.assertAlmostEqual(d["SMB"][0], 0.115836998553672)
        self.assertAlmostEqual(d["MKT"][1], 0.0624274996096267)
        self.assertAlmostEqual(d["RF"][1], 0.00057714347804283)
        self.assertEqual(set(d), {"dates", *S.SERIES})

    def test_semicolons_decimal_commas_missing_values_and_repeats(self):
        raw = ("Date;Rm_minus_Rf;SMB;HML;WML;IML;Risk_Free\n"
               "03/01/2001;0,01;0,02;;0,04;0,05;0,0005\n"
               "02/01/2001;0,1;0,2;0,3;0,4;0,5;0,0006\n"
               "\n"
               "03/01/2001;0,011;0,02;NA;0,04;0,05;0,0005\n").encode("latin-1")
        d = S.parse(raw)
        self.assertEqual(d["dates"], ["2001-01-02", "2001-01-03"])   # sorted
        self.assertAlmostEqual(d["MKT"][1], 0.011)                     # a repeated date keeps its last row
        self.assertIsNone(d["HML"][1])

    def test_format_changes_fail_loudly(self):
        with self.assertRaisesRegex(SourceError, "Date"):
            S.parse(b"Data,Rm_minus_Rf\n2001-01-02,0.1\n")
        with self.assertRaisesRegex(SourceError, "IML"):
            S.parse(b"Date,Rm_minus_Rf,SMB,HML,WML,Risk_Free\n2001-01-02,0.1,0.1,0.1,0.1,0.0005\n")
        with self.assertRaisesRegex(SourceError, "escala"):        # percent instead of fractions
            S.parse(b"Date,Rm_minus_Rf,SMB,HML,WML,IML,Risk_Free\n2001-01-02,1,1,1,1,1,0.06\n")
        with self.assertRaisesRegex(SourceError, "vazio"):
            S.parse(b"Date,Rm_minus_Rf,SMB,HML,WML,IML,Risk_Free\n")
        with self.assertRaises(SourceError):
            S.parse(b"Date,Rm_minus_Rf,SMB,HML,WML,IML,Risk_Free\n2001-01-02,abc,1,1,1,1,0.0005\n")


class ProvenanceTest(unittest.TestCase):
    def test_live_file_with_attribution(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "nefin_factors.csv"
            p.write_bytes(CSV)
            meta = {"url": S.URL, "source": S.SOURCE, "fetched_at": "2026-10-30T10:00:00+00:00", "stale": True}
            with mock.patch.object(config, "MODE", "live"), mock.patch.object(S, "cached_file", return_value=(p, meta)) as cf:
                d = S.factors()
        cf.assert_called_once_with(S.URL, S.SOURCE, "nefin_factors.csv", S.TTL)
        self.assertEqual(d["attribution"], "Fonte: NEFIN-USP")
        self.assertEqual(d["meta"], {"source": "NEFIN-USP", "url": S.URL, "fetched_at": meta["fetched_at"], "stale": True})
        self.assertFalse(d["fixture"])
        self.assertEqual(len(d["dates"]), 2)

    def test_fixtures_mode_is_synthetic_and_labelled(self):
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(S, "cached_file") as cf:
            d = S.factors()
        cf.assert_not_called()
        self.assertTrue(d["fixture"])
        self.assertTrue(d["meta"]["source"].startswith("FIXTURE"))
        self.assertEqual(d["dates"][0], "2001-01-02")
        self.assertTrue(all(len(d[s]) == len(d["dates"]) for s in S.SERIES))
        self.assertEqual(S.synthetic(date(2020, 1, 31))["MKT"][:5], S.synthetic(date(2020, 1, 31))["MKT"][:5])


class PureTest(unittest.TestCase):
    def test_months_and_window(self):
        self.assertEqual(N.months_before(date(2026, 3, 31), 1), date(2026, 2, 28))
        self.assertEqual(N.months_before(date(2024, 3, 31), 1), date(2024, 2, 29))
        self.assertEqual(N.months_before(date(2026, 1, 15), 13), date(2024, 12, 15))
        dates = ["2020-12-30", "2020-12-31", "2021-01-04", "2021-06-30", "2021-12-30"]
        self.assertEqual(N.window_start(dates, "1Y"), 1)              # first date after 2020-12-30
        self.assertEqual(N.window_start(dates, "MAX"), 0)

    def test_growth_drawdown_and_stats(self):
        xs = [0.1, -0.2, None, 0.05]
        self.assertEqual(N.growth(xs), [1.1, 1.1 * 0.8, 1.1 * 0.8, 1.1 * 0.8 * 1.05])
        self.assertAlmostEqual(N.max_drawdown(xs), -0.2)
        self.assertAlmostEqual(N.compound(xs), 1.1 * 0.8 * 1.05 - 1)
        s = N.stats([0.01, -0.01, 0.02, 0.0])
        self.assertEqual(s["n"], 4)
        self.assertAlmostEqual(s["ann_mean"], 0.005 * 252)
        sd = math.sqrt(sum((x - 0.005) ** 2 for x in (0.01, -0.01, 0.02, 0.0)) / 3)
        self.assertAlmostEqual(s["vol"], sd * math.sqrt(252))
        self.assertAlmostEqual(s["t"], 0.005 / (sd / 2))
        self.assertAlmostEqual(s["hit"], 0.5)
        self.assertEqual(N.stats([0.01]), {"n": 1})

    def test_calendar_years_and_trailing(self):
        t = {"dates": ["2025-01-02", "2025-06-30", "2025-12-30", "2026-01-02", "2026-03-31"],
             **{s: [0.01, 0.02, -0.01, 0.03, 0.01] for s in S.SERIES}}
        years = N.calendar_years(t)
        self.assertEqual([y["year"] for y in years], ["2026", "2025"])
        self.assertAlmostEqual(years[1]["MKT"], 1.01 * 1.02 * 0.99 - 1, places=6)
        self.assertFalse(years[1]["partial"])
        self.assertTrue(years[0]["partial"])                            # 2026 only to March
        tr = {r["id"]: r for r in N.trailing(t)}
        self.assertAlmostEqual(tr["YTD"]["SMB"], 1.03 * 1.01 - 1, places=6)
        self.assertAlmostEqual(tr["12M"]["MKT"], 1.02 * 0.99 * 1.03 * 1.01 - 1, places=6)  # after 2025-03-31
        self.assertNotIn("3A", tr)                                        # not covered by the file
        self.assertAlmostEqual(tr["MAX"]["RF"], (1.01 * 1.02 * 0.99 * 1.03 * 1.01) ** (252 / 5) - 1, places=4)
        self.assertTrue(tr["MAX"]["ann"])

    def test_rolling_matches_brute_force(self):
        t = table(300)
        cols = {f: t[f] for f in S.FACTORS}
        cols["SMB"][10] = None
        r = N.rolling(t["dates"], cols, 63, max_points=50)
        self.assertEqual(r["dates"][-1], t["dates"][-1])
        self.assertLessEqual(len(r["dates"]), 51)
        i = t["dates"].index(r["dates"][0])
        self.assertEqual(i, 62)
        for f in ("MKT", "SMB"):
            win = [x for x in cols[f][i - 62:i + 1] if x is not None]
            m = sum(win) / len(win)
            self.assertAlmostEqual(r["ret"][f][0], N.compound(win), places=5)
            self.assertAlmostEqual(r["vol"][f][0], math.sqrt(sum((x - m) ** 2 for x in win) / (len(win) - 1) * 252), places=5)

    def test_aligned_returns_skip_gaps(self):
        pos = {d: i for i, d in enumerate(["2026-01-02", "2026-01-05", "2026-01-06", "2026-01-07"])}
        r = N.aligned_returns(["2026-01-02", "2026-01-05", "2026-01-07", "2026-01-08"], [10, 11, 12.1, 13], pos)
        self.assertEqual(set(r), {"2026-01-05"})                          # 01-05→01-07 spans 01-06; 01-08 unknown
        self.assertAlmostEqual(r["2026-01-05"], 0.1)


class RegressionTest(unittest.TestCase):
    def test_recovers_known_betas(self):
        t = table(1500, seed=3)
        rng = random.Random(11)
        true = {"MKT": 1.2, "SMB": 0.5, "HML": -0.3, "WML": 0.1, "IML": 0.0}
        alpha = 0.0002
        y = {d: t["RF"][i] + alpha + sum(b * t[f][i] for f, b in true.items()) + rng.gauss(0, 0.004)
             for i, d in enumerate(t["dates"])}
        out = N.regress(y, t, 0, N.MODELS["N5"], 252)
        self.assertEqual(out["n"], 1500)
        coef = {c["factor"]: c for c in out["coef"]}
        for f, b in true.items():
            self.assertAlmostEqual(coef[f]["beta"], b, delta=0.08)
        self.assertAlmostEqual(coef["ALPHA"]["beta"], alpha * 252, delta=0.05)
        self.assertAlmostEqual(out["alpha_ann"], coef["ALPHA"]["beta"])
        self.assertGreater(out["r2"], 0.9)
        self.assertGreater(coef["MKT"]["t_nw"], 20)
        self.assertLess(coef["MKT"]["p"], 1e-6)
        mean_mkt = sum(t["MKT"]) / 1500 * 252
        self.assertAlmostEqual(coef["MKT"]["contrib"], coef["MKT"]["beta"] * mean_mkt)
        self.assertEqual(out["nw_lags"], N.nw_lags(1500))
        self.assertEqual(len(out["chart"]["dates"]), len(out["chart"]["actual"]))
        pts = out["rolling"]["points"]
        self.assertEqual(pts[-1]["date"], t["dates"][-1])
        self.assertAlmostEqual(pts[-1]["MKT"], 1.2, delta=0.15)

    def test_newey_west_equals_white_without_lags(self):
        rng = random.Random(5)
        X = [[1.0, rng.gauss(0, 1)] for _ in range(200)]
        e = [rng.gauss(0, 1 + abs(x[1])) for x in X]
        from personalbb_worker.optimiser import inverse
        inv = inverse([[sum(r[i] * r[j] for r in X) for j in range(2)] for i in range(2)])
        se = N.newey_west(X, e, inv, 0)
        meat = [[sum(r[i] * r[j] * ei * ei for r, ei in zip(X, e)) for j in range(2)] for i in range(2)]
        v11 = sum(inv[1][a] * meat[a][b] * inv[b][1] for a in range(2) for b in range(2))
        self.assertAlmostEqual(se[1], math.sqrt(v11))

    def test_too_few_days_and_model_subset(self):
        t = table(100)
        y = {d: 0.001 for d in t["dates"][:30]}
        out = N.regress(y, t, 0, N.MODELS["CAPM"], 252)
        self.assertEqual(out["n"], 30)
        self.assertIn("mínimo", out["reason"]["pt"])
        self.assertNotIn("coef", out)


class LedgerBasesTest(unittest.TestCase):
    def test_current_weights_need_coverage(self):
        dates = business_days(4)
        pos = {d: i for i, d in enumerate(dates)}
        series = {"AAA3": {"dates": dates, "tr": [1, 1.1, 1.21, 1.331]},
                  "BBB3": {"dates": dates[:2] + dates[3:], "tr": [1, 1.0, 1.0]}}
        with mock.patch.object(quantdata, "ledger_weights", return_value={"weights": {"AAA3": 0.7, "BBB3": 0.3},
                                                                       "excluded": [], "errors": {}}), \
                mock.patch.object(quantdata, "load", return_value=(series, {}, [])):
            r, info = N.holdings_returns(pos)
        self.assertAlmostEqual(r[dates[1]], 0.7 * 0.1 + 0.3 * 0.0)
        self.assertNotIn(dates[2], r)                    # BBB3 (30%) has no return: 70% < 80% coverage
        self.assertNotIn(dates[3], r)                    # BBB3's return spans a gap: dropped, coverage too low again
        self.assertEqual(info["weights"], {"AAA3": 0.7, "BBB3": 0.3})
        with mock.patch.object(quantdata, "ledger_weights", return_value={"weights": {}, "excluded": ["X"], "errors": {}}):
            self.assertEqual(N.holdings_returns(pos), ({}, {"empty": True, "excluded": ["X"]}))

    def test_realised_twr(self):
        start = date.today() - timedelta(days=20)
        days = [d.isoformat() for d in performance.business_days(start, date.today())]
        closes = [10 * 1.01 ** i for i in range(len(days))]
        entries = [{"id": 1, "trade_date": days[0], "kind": "BUY", "ticker": "AAA3", "qty": 100, "price": 10,
                    "amount": -1000, "currency": "BRL"}]
        rec = {"dates": days, "closes": closes}
        with mock.patch.object(ledger, "_active", return_value=entries), \
                mock.patch.object(totalreturn, "record", return_value=rec):
            r, info = N.twr_returns({d: i for i, d in enumerate(days)})
        self.assertEqual(info["mode"], "carteira")
        self.assertEqual(len(r), len(days) - 1)
        self.assertTrue(all(abs(x - 0.01) < 1e-9 for x in r.values()))
        with mock.patch.object(ledger, "_active", return_value=[]):
            self.assertEqual(N.twr_returns({}), ({}, {"empty": True}))


class HandlerTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(config, "MODE", "fixtures")
        p.start()
        self.addCleanup(p.stop)

    def test_panel(self):
        d = N.h_nefin({"window": "3Y", "roll": "126"})
        self.assertTrue(d["fixture"])
        self.assertIn("NEFIN-USP", d["attribution"])
        self.assertEqual(d["factors"], ["MKT", "SMB", "HML", "WML", "IML"])
        self.assertLessEqual(len(d["chart"]["dates"]), N.CHART_POINTS + 1)
        self.assertEqual(d["chart"]["dates"][-1], d["until"])
        self.assertEqual(d["chart"]["dates"][0], d["since"])
        self.assertEqual(d["rolling"]["days"], 126)
        self.assertEqual(len(d["corr"]), 5)
        self.assertAlmostEqual(d["corr"][0][0], 1.0)
        self.assertEqual(d["years"][-1]["year"], "2001")                # the period table spans the whole file
        self.assertIn("MAX", [r["id"] for r in d["trailing"]])
        self.assertNotIn("regression", d)

    def test_regression_and_errors(self):
        tab = S.synthetic()
        y = {d: tab["RF"][i] + 0.9 * tab["MKT"][i] for i, d in enumerate(tab["dates"])}
        with mock.patch.object(N, "security_returns", return_value=(y, {"name": "Teste", "sources": ["x"]})):
            d = N.h_nefin({"ticker": "petr4", "model": "capm", "window": "1Y"})
        r = d["regression"]
        self.assertEqual((r["ticker"], r["model"], r["name"]), ("PETR4", "CAPM", "Teste"))
        self.assertAlmostEqual(r["coef"][1]["beta"], 0.9, places=6)
        self.assertEqual(r["regressors"], ["MKT"])
        with mock.patch.object(N, "security_returns", side_effect=LookupError("XYZ3: sem histórico")):
            self.assertEqual(N.h_nefin({"ticker": "XYZ3"})["regression"], {"ticker": "XYZ3", "error": "XYZ3: sem histórico"})
        with mock.patch.object(N, "holdings_returns", return_value=({}, {"empty": True, "excluded": []})):
            self.assertTrue(N.h_nefin({"ticker": "PORT"})["regression"]["empty"])
        for bad in ({"window": "2Y"}, {"model": "FF5"}, {"roll": "100"}, {"basis": "X"}):
            with self.assertRaises(ValueError):
                N.h_nefin(bad)


if __name__ == "__main__":
    unittest.main()
