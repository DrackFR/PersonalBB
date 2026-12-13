"""SWPC: swap / OIS / inflation-swap curves and swaption vols from DTCC SDR prints — pure math, the reduction of a
synthetic file (rows shaped like dtcc_sdr.rows()), kv storage with a mocked download, and the routes in fixtures mode."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import json
import math
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, store
from personalbb_worker import swapcurves as W

SESSION = date(2026, 12, 11)


def row(i, *, fisn="NA/Swap OIS USD", under="USD-SOFR", c1="USD", n1="100,000,000", fix1="0.0445", eff="2026-12-15",
        exp="2036-12-15", exec_="2026-12-11T15:00:00Z", action="NEWT", event="TRAD", und_mat="", strike="", prem="",
        premccy="", package="FALSE", orig=""):
    return {"id": str(i), "orig": orig or str(i), "action": action, "event": event, "event_ts": exec_, "cleared": "Y",
            "exec": exec_, "eff": eff, "exp": exp, "und_mat": und_mat, "mic": "BILT", "pb": "", "block": "", "lnofs": "",
            "n1": n1, "n2": n1, "c1": c1, "c2": c1, "fxrate": "", "fix1": fix1, "fix2": "", "prem": prem, "premccy": premccy,
            "price": "", "spr1": "", "spr2": "", "sn1": "", "sn2": "", "strike": strike, "opa": "", "opt": "", "und_id": "",
            "und_name": "", "package": package, "upi": "", "fisn": fisn, "under": under}


class PureTest(unittest.TestCase):
    def test_tenor_matching(self):
        self.assertEqual(W.tenor_of(3653), "10Y")
        self.assertEqual(W.tenor_of(731), "2Y")
        self.assertEqual(W.tenor_of(91), "3M")
        self.assertEqual(W.tenor_of(31), "1M")
        self.assertIsNone(W.tenor_of(500))
        self.assertEqual(W.start_of(366), "1Y")
        self.assertIsNone(W.start_of(200))

    def test_summarize_drops_outliers_and_uses_the_last_prints(self):
        pts = [(f"2026-12-11T{10 + i:02d}:00:00Z", 4.40 + 0.01 * i, 10.0) for i in range(10)]
        pts.append(("2026-12-11T21:00:00Z", 453.0, 5.0))      # fat finger: out of range
        pts.append(("2026-12-11T21:30:00Z", 3.09, 5.0))       # off-market package leg
        pts.append(("2026-12-11T22:00:00Z", 0.0, 5.0))        # placeholder
        s = W.summarize(pts)
        self.assertEqual(s["n"], 10)
        self.assertEqual(s["dropped"], 1)
        self.assertAlmostEqual(s["rate"], 4.46)              # median of the last 7: 4.43 … 4.49
        self.assertAlmostEqual(s["median"], 4.445)
        self.assertEqual(s["last_ts"], "2026-12-11T19:00:00Z")
        self.assertIsNone(W.summarize([]))

    def test_bootstrap_reprices_the_par_rates(self):
        par = [(0.25, 4.30), (0.5, 4.45), (1, 4.66), (2, 4.61), (3, 4.53), (5, 4.45), (10, 4.50), (30, 4.62)]
        c = W.bootstrap(par, W.A360)
        for t, r in par:
            if t >= 1:
                f, a = W.forward_swap(c, 0, t, W.A360)
                self.assertAlmostEqual(f * 100, r, places=6)
            else:
                self.assertAlmostEqual(c.df(t), 1 / (1 + r / 100 * W.A360 * t), places=12)
        self.assertEqual(c.last, 30)
        self.assertIsNone(c.df(31))
        z = W.bootstrap([(1, 14.0), (2, 14.2)], "bd")
        self.assertAlmostEqual(z.df(2), 1.142 ** -2)

    def test_implied_vol_round_trip(self):
        for kind in ("P", "R", "S"):
            for k in (0.040, 0.045, 0.050):
                price = W.bachelier(0.045, k, 0.0095 * math.sqrt(2), kind)
                self.assertAlmostEqual(W.implied_normal_vol(price, 0.045, k, 2, kind), 0.0095, places=8)
        self.assertIsNone(W.implied_normal_vol(0.0001, 0.05, 0.04, 1, "P"))  # below intrinsic

    def test_realised_vol(self):
        vals = [4.0 + (0.01 if i % 2 else -0.01) for i in range(30)]
        v = W.realised_normal_vol(vals, 21)
        self.assertAlmostEqual(v, math.sqrt(sum(((2 if i % 2 else -2) - 0) ** 2 for i in range(21)) / 20 * 252), delta=1.0)
        self.assertIsNone(W.realised_normal_vol([4.0, 4.1], 21))


class ReduceTest(unittest.TestCase):
    def raw(self):
        rows = []
        i = 0
        par = {"1Y": ("2027-12-15", 4.66), "2Y": ("2028-12-15", 4.61), "5Y": ("2031-12-15", 4.45),
               "10Y": ("2036-12-15", 4.50), "30Y": ("2056-12-15", 4.62)}
        for ten, (exp, r) in par.items():
            for j in range(5):
                i += 1
                rows.append(row(i, fix1=str(round(r / 100 + 0.00001 * j, 6)), exp=exp, exec_=f"2026-12-11T1{j}:00:00Z"))
        i += 1
        rows.append(row(i, fix1="0.0453", exp="2036-12-15", event="COMP"))          # compression: left out
        i += 1
        rows.append(row(i, fix1="0.0446", eff="2027-12-15", exp="2032-12-15"))      # 1Y forward x 5Y
        i += 1
        rows.append(row(i, fix1="0.02162", fisn="NA/Swap Infl Zero Cpn USD", under="USA-CPI-U", exp="2031-12-15"))
        i += 1
        rows.append(row(i, fix1="0.0", fisn="NA/Swap Infl Zero Cpn USD", under="USA-CPI-U", exp="2034-12-15"))
        i += 1
        rows.append(row(i, action="CORR", orig="1", fix1="0.04661", exp="2027-12-15"))  # correction of trade 1
        # one receiver ("P") swaption 1y x 10y at the forward, priced at 95 bp normal vol
        c = W.bootstrap([(1, 4.66), (2, 4.61), (5, 4.45), (10, 4.50), (30, 4.62)], W.A360)
        s, e = (date(2027, 12, 11) - SESSION).days / 365.25, (date(2037, 12, 15) - SESSION).days / 365.25
        f, a = W.forward_swap(c, s, e, W.A360)
        t = (date(2027, 12, 11) - SESSION).days / 365.0
        prem = W.bachelier(f, f, 0.0095 * math.sqrt(t), "R") * a * 1e8
        i += 1
        rows.append(row(i, fisn="NA/O P Epn OIS USD", under="NA/Swap OIS USD", fix1="", eff="2026-12-11", exp="2027-12-11",
                        und_mat="2037-12-15", strike=str(round(f, 8)), prem=f"{prem:,.2f}", premccy="USD"))
        # a package straddle reported as twin Call / P rows, each with the whole premium
        straddle = W.bachelier(f, f, 0.0095 * math.sqrt(t), "S") * a * 1e8
        for kind in ("Call", "P"):
            i += 1
            rows.append(row(i, fisn=f"NA/O {kind} Epn OIS USD", under="NA/Swap OIS USD", fix1="", eff="2026-12-11",
                            exp="2027-12-11", und_mat="2037-12-15", strike=str(round(f, 8)), prem=f"{straddle:,.2f}",
                            premccy="USD", package="TRUE", exec_="2026-12-11T16:00:30Z"))
        return rows

    def test_reduce_session(self):
        r = W.reduce_session(self.raw(), SESSION)
        usd = r["curves"]["USD-SOFR"]
        self.assertEqual(set(usd), {"1Y", "2Y", "5Y", "10Y", "30Y"})
        self.assertEqual(usd["10Y"]["n"], 5)                   # the compression is not a print
        self.assertAlmostEqual(usd["1Y"]["lo"], 4.661)          # trade 1 corrected from 4.66 to 4.661
        self.assertEqual(r["forwards"]["USD-SOFR"]["1Yx5Y"]["rate"], 4.46)
        self.assertEqual(r["inflation"]["USD-CPI"], {"5Y": r["inflation"]["USD-CPI"]["5Y"]})  # the 0.0 print is dropped
        vols = r["swaptions"]
        self.assertEqual(len(vols), 2)                         # the receiver and the twin pair as one straddle
        self.assertEqual(sorted(v["kind"] for v in vols), ["R", "S"])
        for v in vols:
            self.assertAlmostEqual(v["vol_bp"], 95.0, delta=1.0)  # curve from the filtered prints
            self.assertLess(abs(v["mny_bp"]), 1.0)
        g = W.vol_grid(vols, "USD")
        self.assertAlmostEqual(g["vol"][3][3], 95.0, delta=1.0)  # 1Y x 10Y
        self.assertEqual(g["n"][3][3], 2)
        cube = W.vol_cube(vols, "USD")
        self.assertEqual(cube[0]["expiry"], "1Y")
        self.assertAlmostEqual(cube[0]["vols"][W.MONEYNESS.index(0)], 95.0, delta=1.0)

    def test_storage_compact_full_and_prune(self):
        raw = self.raw()
        with mock.patch.object(config, "MODE", "live"), \
             mock.patch.object(W.S, "fetch", return_value=b"zip") as fetch, \
             mock.patch.object(W.S, "rows", return_value=iter(raw)), \
             mock.patch.object(W, "KEEP_FULL", 1):
            full = W.session(SESSION)
            self.assertEqual(fetch.call_count, 1)
            self.assertIn("swaptions", full)
            comp = json.loads(store.kv_get(W.KV + SESSION.isoformat()))
            self.assertEqual(comp["curves"]["USD-SOFR"]["10Y"]["n"], 5)
            self.assertNotIn("swaptions", comp)
            self.assertEqual(W.session_rates(SESSION)["curves"]["USD-SOFR"]["2Y"]["rate"], full["curves"]["USD-SOFR"]["2Y"]["rate"])
            self.assertEqual(fetch.call_count, 1)              # served from kv
            store.kv_set(W.KV_FULL + "2026-12-01", json.dumps({**full, "date": "2026-12-01"}))
            W._prune_full()
            self.assertIsNone(store.kv_get(W.KV_FULL + "2026-12-01"))
            self.assertIsNotNone(store.kv_get(W.KV_FULL + SESSION.isoformat()))
        for k in (W.KV + SESSION.isoformat(), W.KV_FULL + SESSION.isoformat()):
            conn = store.db()
            conn.execute("DELETE FROM kv WHERE k = ?", (k,))
            conn.commit()

    def test_missing_file_is_remembered_for_old_days(self):
        old = date(2026, 11, 26)
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(W.S, "fetch", return_value=None):
            self.assertIsNone(W.session(old))
            self.assertTrue(W._missing(old))
        conn = store.db()
        conn.execute("DELETE FROM kv WHERE k = ?", (W.KV_MISS + old.isoformat(),))
        conn.commit()


class RoutesTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(config, "MODE", "fixtures")
        p.start()
        self.addCleanup(p.stop)

    def test_matrix(self):
        r = W.h_matrix({})
        self.assertTrue(r["fixture"])
        ids = [x["id"] for x in r["rows"]]
        self.assertIn("USD-SOFR", ids)
        usd = next(x for x in r["rows"] if x["id"] == "USD-SOFR")
        self.assertEqual(len(usd["rates"]), len(W.MATRIX_TENORS))
        self.assertIn("1W", usd["chg"])
        ois = W.h_matrix({"kind": "ois", "ccy": "EUR"})
        self.assertEqual([x["id"] for x in ois["rows"]], ["EUR-ESTR"])
        with self.assertRaises(ValueError):
            W.h_matrix({"kind": "x"})

    def test_curve(self):
        r = W.h_curve({"id": "usd-sofr"})
        self.assertEqual(r["id"], "USD-SOFR")
        self.assertTrue(r["curve"])
        self.assertEqual(r["forward_par"]["rows"][0]["start"], "0")
        ten10 = next(x for x in r["curve"] if x["years"] == 10)
        self.assertGreater(ten10["dv01_per_mm"], 700)
        self.assertEqual(r["forward_traded"]["rows"][0]["start"], "1Y")
        with self.assertRaises(ValueError):
            W.h_curve({"id": "XXX"})

    def test_history_inflation_vol_policy(self):
        h = W.h_history({"id": "EUR-ESTR", "tenor": "2Y,10Y", "sessions": "10"})
        self.assertEqual(len(h["series"]["10Y"]), 10)
        self.assertEqual(h["pending"], 0)
        i = W.h_inflation({})
        usd = next(x for x in i["rows"] if x["id"] == "USD-CPI")
        self.assertIsNotNone(usd["fwd5y5y"])
        v = W.h_vol({"ccy": "USD"})
        self.assertTrue(any(x is not None for row_ in v["atm"]["vol"] for x in row_))
        self.assertTrue(v["cube"]["rows"])
        self.assertIsNone(v["move"])
        with self.assertRaises(ValueError):
            W.h_vol({"ccy": "BRL"})
        p = W.h_policy({})
        sofr = next(x for x in p["rows"] if x["id"] == "USD-SOFR")
        self.assertIsNotNone(sofr["on_rate"])
        self.assertIsNotNone(sofr["path"][0]["vs_on_bp"])


if __name__ == "__main__":
    unittest.main()
