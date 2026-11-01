"""VTGT: EWMA/GARCH σ, inverse-vol / risk-parity / scale weights, target scaling with caps, lots, risk contributions and
the no-look-ahead monthly back-test (offline, synthetic series; GARCH fits stubbed or on simulated data)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import corrmap, vtgt

COV3 = [[0.04, 0.006, 0.002], [0.006, 0.09, 0.012], [0.002, 0.012, 0.0225]]  # σ = 20%, 30%, 15%


def business_days(n: int, start=date(2015, 1, 5)) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def levels(rets: list[float], dates: list[str], p0=50.0) -> dict[str, float]:
    out, p = {dates[0]: p0}, p0
    for d, r in zip(dates[1:], rets):
        p *= 1 + r
        out[d] = p
    return out


def regime_returns(n: int, seed: int, vols=(0.10, 0.40), every=250, rho_with=None, rho=0.0) -> list[float]:
    """Daily simple returns whose annual vol switches between two levels every `every` sessions."""
    rng = random.Random(seed)
    out = []
    for t in range(n):
        s = vols[(t // every) % 2] / math.sqrt(252)
        z = rng.gauss(0, 1)
        if rho_with is not None:
            z = rho * rho_with[t] + math.sqrt(1 - rho * rho) * z
        out.append(s * z)
    return out


class VolTest(unittest.TestCase):
    def test_ewma_recursion(self):
        r = [0.01, -0.02, 0.015, 0.0, 0.03]
        out = vtgt.ewma_next(r, lam=0.94, seed=3)
        h = (0.01 ** 2 + 0.02 ** 2 + 0.015 ** 2) / 3
        for x, got in zip(r, out):
            h = 0.94 * h + 0.06 * x * x
            self.assertAlmostEqual(got, h, places=15)

    def test_ewma_tracks_vol_level(self):
        rng = random.Random(1)
        r = [rng.gauss(0, 0.02) for _ in range(3000)]
        self.assertAlmostEqual(math.sqrt(vtgt.ewma_next(r)[-1]), 0.02, delta=0.006)

    def test_garch_path_has_no_look_ahead(self):
        from personalbb_worker import garch
        rng = random.Random(4)
        rd = business_days(1400)
        h, rets = 1e-4, []
        for _ in rd:
            x = math.sqrt(h) * rng.gauss(0, 1)
            rets.append(x)
            h = 2e-6 + 0.08 * x * x + 0.9 * h
        calls = []

        def fit(window):
            calls.append(len(window))
            return garch.fit(window)
        p1 = vtgt.garch_path("SIM1", rd, rets, since="2018-01-01", fit_fn=fit)
        self.assertTrue(p1)
        self.assertTrue(all(d >= "2018-01-01" for d in p1))
        # perturbing the last return changes nothing before it (same-year params come from the previous 31 Dec)
        rets2 = rets[:-1] + [rets[-1] * 5]
        p2 = vtgt.garch_path("SIM2", rd, rets2, since="2018-01-01", fit_fn=garch.fit)
        for d in p1:
            if d < rd[-1]:
                self.assertAlmostEqual(p1[d], p2[d], places=12, msg=d)
        self.assertNotAlmostEqual(p1[rd[-1]], p2[rd[-1]], places=6)
        # fits are cached per (ticker, cut-off): a second run fits nothing
        calls.clear()
        vtgt.garch_path("SIM1", rd, rets, since="2018-01-01", fit_fn=fit)
        self.assertEqual(calls, [])


class WeightsTest(unittest.TestCase):
    def test_inverse_vol(self):
        w = vtgt.inv_vol([0.2, 0.3, 0.15])
        self.assertAlmostEqual(sum(w), 1)
        self.assertAlmostEqual(w[0] * 0.2, w[1] * 0.3, places=12)

    def test_erc_equal_contributions(self):
        w, it = vtgt.erc(COV3)
        self.assertAlmostEqual(sum(w), 1, places=12)
        _, shares = vtgt.contributions(w, COV3)
        for s in shares:
            self.assertAlmostEqual(s, 1 / 3, places=7)
        self.assertLess(it, 2000)

    def test_erc_diagonal_is_inverse_vol(self):
        cov = [[0.04, 0, 0], [0, 0.09, 0], [0, 0, 0.0225]]
        w, _ = vtgt.erc(cov)
        for a, b in zip(w, vtgt.inv_vol([0.2, 0.3, 0.15])):
            self.assertAlmostEqual(a, b, places=8)

    def test_target_scaling_hits_target(self):
        shape = vtgt.inv_vol([0.2, 0.3, 0.15])
        w, info = vtgt.target_weights(shape, COV3, 0.10, 1.0, 1.0)
        self.assertAlmostEqual(vtgt.port_vol(w, COV3), 0.10, places=10)
        self.assertFalse(info["lev_bound"])
        self.assertLess(sum(w), 1)
        for a, b in zip(w, shape):            # same shape
            self.assertAlmostEqual(a / sum(w), b, places=10)

    def test_leverage_cap_binds(self):
        w, info = vtgt.target_weights([1, 1, 1], COV3, 0.40, 1.0, 1.5)
        self.assertTrue(info["lev_bound"])
        self.assertTrue(info["below_target"])
        self.assertAlmostEqual(sum(w), 1.5, places=10)
        self.assertLess(vtgt.port_vol(w, COV3), 0.40)

    def test_max_weight_cap_redistributes_and_keeps_target(self):
        shape = vtgt.inv_vol([0.2, 0.3, 0.15])        # the 15% vol name would get the largest weight
        w, info = vtgt.target_weights(shape, COV3, 0.15, 0.40, 2.0)
        self.assertLessEqual(max(w), 0.40 + 1e-12)
        self.assertIn(2, info["capped"])
        self.assertAlmostEqual(vtgt.port_vol(w, COV3), 0.15, places=9)

    def test_contributions_add_up(self):
        sigma, shares = vtgt.contributions([0.3, 0.2, 0.5], COV3)
        self.assertAlmostEqual(sum(shares), 1, places=12)
        self.assertAlmostEqual(sigma, vtgt.port_vol([0.3, 0.2, 0.5], COV3), places=12)

    def test_round_lots(self):
        q = vtgt.round_lots([0.5, 0.3, 0.2], 100_000, [37.0, 410.0, 61_000.0], [100, 1, 0])
        self.assertEqual(q[0], 1300)             # 50k / 37 = 1351.4 → 1300 (lot 100, down)
        self.assertEqual(q[1], 73)               # 30k / 410 = 73.2 → 73
        self.assertAlmostEqual(q[2], 20_000 / 61_000, places=5)

    def test_lots(self):
        self.assertEqual(vtgt.lot_for("PETR4", None, "auto", None), 100)
        self.assertEqual(vtgt.lot_for("TAEE11", None, "auto", "na"), 100)
        self.assertEqual(vtgt.lot_for("HGLG11", None, "auto", "fii"), 1)
        self.assertEqual(vtgt.lot_for("BOVA11", None, "auto", "fund"), 1)
        self.assertEqual(vtgt.lot_for("AAPL34", None, "auto", None), 1)
        self.assertEqual(vtgt.lot_for("PETR4", None, "1", None), 1)
        self.assertEqual(vtgt.lot_for("PETR4", None, "frac", None), 0)
        self.assertEqual(vtgt.lot_for("AAPL.US", "US", "100", None), 1)
        self.assertEqual(vtgt.lot_for("BTC-USD.CRYPTO", "CRYPTO", "auto", None), 0)

    def test_entries_and_typed_weights(self):
        e = vtgt.parse_entries("petr4:30, VALE3 ivvb11:10,PETR4")
        self.assertEqual(e, [("PETR4", 30.0), ("VALE3", None), ("IVVB11", 10.0)])
        self.assertEqual([round(x, 10) for x in vtgt.typed_weights(e)], [0.3, 0.6, 0.1])
        self.assertEqual(vtgt.typed_weights([("A", None), ("B", None)]), [0.5, 0.5])
        with self.assertRaises(ValueError):
            vtgt.typed_weights([("A", 70.0), ("B", 40.0), ("C", None)])
        with self.assertRaises(ValueError):
            vtgt.parse_entries("PETR4:abc")


class BacktestTest(unittest.TestCase):
    def setUp(self):
        n = 252 * 6
        self.dates = business_days(n + 1)
        a = regime_returns(n, 1)
        b = regime_returns(n, 2, vols=(0.20, 0.20))
        c = regime_returns(n, 3, vols=(0.30, 0.12), every=300, rho_with=[x / (0.1 / math.sqrt(252)) for x in a][:n], rho=0.0)
        self.closes = {"AAA": levels(a, self.dates), "BBB": levels(b, self.dates), "CCC": levels(c, self.dates)}
        self.assets = [{"ticker": t, "currency": "BRL", "w0": 1 / 3, "qty_now": None, "lot": 0, "price_native": None}
                       for t in ("AAA", "BBB", "CCC")]

    def run_(self, closes=None, method="ivol", model="ewma", **kw):
        return vtgt.analyse(self.assets, closes or self.closes, target=kw.get("target", 0.12), model=model, method=method,
                            max_w=kw.get("max_w", 1.0), lev=kw.get("lev", 2.0), capital=100_000, window_days=365,
                            bt_years=kw.get("bt", 4), today=date.fromisoformat(self.dates[-1]),
                            sigma_fn=kw.get("sigma_fn"), path_fn=kw.get("path_fn"))

    def test_vol_targeting_stabilises_realised_vol(self):
        res = self.run_()
        bt = res["backtest"]
        self.assertNotIn("error", bt)
        vt, base = bt["stats"]["vt"], bt["stats"]["base"]
        self.assertLess(vt["mad_pp"], base["mad_pp"])           # monthly realised vol nearer the target
        self.assertGreater(vt["on_target"], base["on_target"])
        self.assertAlmostEqual(vt["vol"], 0.12, delta=0.03)
        self.assertGreaterEqual(bt["rebalances"], 40)
        self.assertEqual(len(bt["dates"]), len(bt["eq_vt"]))
        self.assertTrue(all(0 < e[1] <= 2.0 + 1e-9 for e in bt["exposure"]))

    def test_backtest_has_no_look_ahead(self):
        res = self.run_()
        bt = res["backtest"]
        cut = bt["exposure"][len(bt["exposure"]) // 2][0]
        # wreck every price after the cut-off: weights decided at or before it must not move
        changed = {t: {d: (v * (3 if d > cut else 1)) for d, v in c.items()} for t, c in self.closes.items()}
        changed["AAA"] = {d: (v * (1.5 if d > cut and int(d[-2:]) % 2 else 1)) for d, v in changed["AAA"].items()}
        bt2 = self.run_(closes=changed)["backtest"]
        before = [e for e in bt["exposure"] if e[0] <= cut]
        self.assertEqual(before, [e for e in bt2["exposure"] if e[0] <= cut])
        i = bt["dates"].index(cut)
        self.assertEqual(bt["eq_vt"][:i + 1], bt2["eq_vt"][:i + 1])

    def test_risk_parity_and_scale_paths(self):
        rp = self.run_(method="rp")
        self.assertAlmostEqual(rp["portfolio"]["vol_target_weights"], 12.0, places=6)
        shares = [a["rc_after"] for a in rp["assets"]]   # fractional lots: after-rounding ≈ target weights
        for s in shares:
            self.assertAlmostEqual(s, 1 / 3, delta=1e-3)
        sc = self.run_(method="scale")
        w = [a["w_target"] for a in sc["assets"]]
        self.assertAlmostEqual(w[0], w[1], places=12)        # equal current weights keep their shape
        self.assertIn("note", sc["backtest"])

    def test_current_snapshot(self):
        res = self.run_(target=0.10, lev=1.0)
        p = res["portfolio"]
        self.assertAlmostEqual(p["exposure_before"], 1.0)
        self.assertAlmostEqual(sum(a["rc_before"] for a in res["assets"]), 1.0, places=9)
        self.assertAlmostEqual(p["cash_residual"], 100_000 - p["invested_after"], places=6)
        self.assertEqual(set(res["comparison"]), {"ivol", "rp", "scale"})
        self.assertEqual(len(res["corr"]["matrix"]), 3)
        self.assertTrue(all(a["sigma_model"] == "ewma" for a in res["assets"]))

    def test_garch_model_uses_sigma_and_path_functions(self):
        seen = []

        def sigma_fn(t, closes):
            seen.append(t)
            if t == "CCC":
                raise ValueError("histórico curto para GARCH")
            return 0.01

        def path_fn(t, rd, rets, since):
            return {d: 0.012 for d in rd if d >= since}
        res = self.run_(model="garch", sigma_fn=sigma_fn, path_fn=path_fn)
        self.assertEqual(seen, ["AAA", "BBB", "CCC"])
        by = {a["ticker"]: a for a in res["assets"]}
        self.assertAlmostEqual(by["AAA"]["sigma"], 1.0 * math.sqrt(252), places=6)
        self.assertEqual(by["CCC"]["sigma_model"], "ewma")
        self.assertEqual(res["fallback"][0]["ticker"], "CCC")
        self.assertEqual(res["backtest"]["model"], "garch")

    def test_short_common_history(self):
        short = {t: {d: v for d, v in c.items() if d >= self.dates[-40]} for t, c in self.closes.items()}
        with self.assertRaises(ValueError):
            self.run_(closes=short)


class HandlerTest(unittest.TestCase):
    def setUp(self):
        n = 252 * 3
        self.dates = business_days(n + 1, start=date.today() - timedelta(days=round(n * 7 / 5) + 3))
        self.closes = {"PETR4": levels(regime_returns(n, 11), self.dates, 38.0),
                       "VALE3": levels(regime_returns(n, 12, vols=(0.25, 0.25)), self.dates, 60.0)}

    def load(self, tickers, fn=None, workers=4):
        return ({t: self.closes[t] for t in tickers if t in self.closes},
                {t: "sem preços" for t in tickers if t not in self.closes}, {t: "TEST" for t in tickers if t in self.closes})

    def test_list_mode(self):
        with mock.patch.object(corrmap, "load_closes", self.load):
            res = vtgt.h_vtgt({"tickers": "PETR4:60,VALE3,XXXX3", "model": "ewma", "bt": "2", "capital": "50000"})
            self.assertEqual(res["mode"], "list")
            self.assertEqual(res["errors"], {"XXXX3": "sem preços"})
            self.assertEqual([a["ticker"] for a in res["assets"]], ["PETR4", "VALE3"])
            self.assertAlmostEqual(res["assets"][0]["w_now"], 0.6)
            self.assertTrue(all(a["lot"] == 100 and a["qty"] % 100 == 0 for a in res["assets"]))
            self.assertFalse(res["cached"])
            again = vtgt.h_vtgt({"tickers": "PETR4:60,VALE3,XXXX3", "model": "ewma", "bt": "2", "capital": "50000"})
            self.assertTrue(again["cached"])
            self.assertEqual(again["portfolio"], res["portfolio"])

    def test_validation(self):
        for q in ({"target": "0"}, {"method": "x"}, {"model": "y"}, {"lot": "7"}, {"window": "9Y"}, {"lev": "9"}):
            with self.assertRaises(ValueError):
                vtgt.h_vtgt({"tickers": "PETR4", **q})
        with self.assertRaises(ValueError):
            vtgt.h_vtgt({"tickers": "IBOV.IDX"})

    def test_empty_portfolio(self):
        from personalbb_worker import ledger
        with mock.patch.object(ledger, "positions", lambda: {"positions": []}):
            self.assertEqual(vtgt.h_vtgt({})["empty"], True)


if __name__ == "__main__":
    unittest.main()
