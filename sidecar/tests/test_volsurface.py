"""IVS: smile filters, IV choice, ATM / 25-delta / term structure, parity forward, grid, DI1 rate and the assembled
surface on a synthetic chain (no network: brapi sources and the DI1 curve are patched)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import options, volsurface as vs
from personalbb_worker.calendar_br import business_days
from personalbb_worker.sources.brapi_pro import TokenMissing

TD = "2026-10-30"           # chain session (Friday)
E1, E2 = "2026-11-19", "2026-12-18"   # B3 monthly expiries
SPOT = 50.0


def smile_vol(K, S, i):
    m = math.log(K / S)
    return 0.30 + 0.6 * m * m - 0.10 * m + 0.02 * i


def series(expiry, i, r, *, bad=True):
    """BS-priced chain at a known smile; plus deliberately bad quotes when bad=True."""
    du, T = options.year_fraction(date.fromisoformat(TD), date.fromisoformat(expiry))
    out = []
    for side in ("call", "put"):
        letter = (options.CALL_LETTERS if side == "call" else options.PUT_LETTERS)[int(expiry[5:7]) - 1]
        for K in [40 + j for j in range(21)]:
            px = round(options.bs_price(SPOT, K, T, r, smile_vol(K, SPOT, i), side), 4)
            out.append({"symbol": f"ABCD{letter}{K}", "side": side, "strike": float(K), "expiration": expiry,
                        "style": "european", "close": px, "bid": round(px * 0.99, 4), "ask": round(px * 1.01, 4),
                        "quote_date": TD, "volume": 100.0, "trades": 3, "open_interest": 1000.0, "lot": 100})
    if bad:
        out += [
            {"symbol": "ABCDXCROSS", "side": "call", "strike": 51.5, "expiration": expiry, "close": None, "bid": 2.0,
             "ask": 1.5, "quote_date": TD},                                    # crossed book
            {"symbol": "ABCDXSTALE", "side": "call", "strike": 52.5, "expiration": expiry, "close": 1.0, "bid": None,
             "ask": None, "quote_date": "2026-10-20"},                         # older last trade
            {"symbol": "ABCDXNONE", "side": "put", "strike": 47.5, "expiration": expiry, "close": None, "bid": None,
             "ask": 0.4, "quote_date": None},                                  # one-sided book, no trade
            {"symbol": "ABCDXTICK", "side": "call", "strike": 80.0, "expiration": expiry, "close": 0.01, "bid": 0.01,
             "ask": 0.02, "quote_date": TD},                                   # deep-OTM tick
        ]
    return out


class PureTest(unittest.TestCase):
    def test_quality_reasons(self):
        base = {"side": "call", "price_used": 1.0, "price_basis": "close", "bid": 0.95, "ask": 1.05}
        self.assertIsNone(vs.quality(base, 0.05, 0.5, False))
        self.assertEqual(vs.quality({**base, "side": None}, 0.05, 0.5, False), "no_side")
        self.assertEqual(vs.quality({**base, "bid": 1.2, "ask": 1.1}, 0.05, 0.5, False), "crossed")
        self.assertEqual(vs.quality({**base, "price_used": None}, 0.05, 0.5, False), "no_quote")
        self.assertEqual(vs.quality({**base, "price_basis": "close_stale"}, 0.05, 0.5, False), "stale")
        self.assertIsNone(vs.quality({**base, "price_basis": "close_stale"}, 0.05, 0.5, True))
        self.assertEqual(vs.quality({**base, "price_used": 0.03}, 0.05, 0.5, False), "below_min_price")
        wide = {**base, "price_basis": "mid", "bid": 0.5, "ask": 1.5}
        self.assertEqual(vs.quality(wide, 0.05, 0.5, False), "wide_spread")
        self.assertIsNone(vs.quality(wide, 0.05, 0, False))  # 0 disables the spread filter

    def test_pick_iv_modes(self):
        s = {"iv": 0.31, "iv_brapi": 0.33}
        self.assertEqual(vs.pick_iv(s, "auto")[:2], (0.33, "source"))
        self.assertEqual(vs.pick_iv(s, "own")[:2], (0.31, "bs"))
        self.assertEqual(vs.pick_iv({"iv": 0.31, "iv_brapi": None}, "auto")[:2], (0.31, "bs"))
        self.assertEqual(vs.pick_iv({"iv": 0.31, "iv_brapi": 9.0}, "auto")[:2], (0.31, "bs"))   # insane source IV
        self.assertEqual(vs.pick_iv({"iv": 0.31, "iv_brapi": None}, "source"), (None, None, "no_source_iv"))
        self.assertEqual(vs.pick_iv({"iv": None, "iv_reason": "below_intrinsic"}, "own"), (None, None, "below_intrinsic"))

    def test_interp_no_extrapolation(self):
        self.assertAlmostEqual(vs.interp([0, 1, 2], [1, 3, 5], 1.5), 4.0)
        self.assertIsNone(vs.interp([0, 1], [1, 2], 1.01))
        self.assertIsNone(vs.interp([], [], 0))

    def test_atm_and_extrapolation_flag(self):
        sm = [{"k": -0.1, "iv": 0.40}, {"k": 0.1, "iv": 0.30}]
        self.assertEqual(vs.atm_from_smile(sm), {"iv": 0.35, "extrapolated": False})
        self.assertEqual(vs.atm_from_smile([{"k": 0.03, "iv": 0.3}]), {"iv": 0.3, "extrapolated": True})
        self.assertIsNone(vs.atm_from_smile([{"k": 0.2, "iv": 0.3}]))

    def test_call_delta_and_skew(self):
        self.assertAlmostEqual(vs.call_delta(100, 100, 1.0, 0.0, 0.2), 0.5 * math.erfc(-0.1 / math.sqrt(2)), places=12)
        self.assertIsNone(vs.call_delta(100, 100, 0.0, 0.0, 0.2))
        sm = [{"delta_call": d, "iv": iv} for d, iv in [(0.9, 0.40), (0.75, 0.36), (0.5, 0.32), (0.25, 0.30), (0.1, 0.31)]]
        st = vs.skew_stats(sm, 0.32)
        self.assertAlmostEqual(st["rr25"], 0.30 - 0.36)
        self.assertAlmostEqual(st["bf25"], 0.33 - 0.32)
        self.assertIsNone(vs.skew_stats(sm[:3], 0.32)["rr25"])   # no 25Δ call quoted: no extrapolation

    def test_term_structure_forward_vol_and_calendar_flag(self):
        ts = vs.term_structure([{"expiry": "a", "du": 21, "t": 21 / 252, "atm_iv": 0.30},
                                {"expiry": "b", "du": 42, "t": 42 / 252, "atm_iv": 0.32},
                                {"expiry": "c", "du": 63, "t": 63 / 252, "atm_iv": 0.20}])
        w1, w2 = 0.09 * 21 / 252, 0.1024 * 42 / 252
        self.assertAlmostEqual(ts[1]["fwd_vol"], math.sqrt((w2 - w1) / (21 / 252)))
        self.assertTrue(ts[2]["calendar_arb"])
        self.assertIsNone(ts[2]["fwd_vol"])

    def test_parity_forward(self):
        r, T, F = 0.12, 0.1, 51.2
        ser = []
        for K in (48.0, 50.0, 52.0, 54.0):
            c = options.bs_price(F, K, T, 0.0, 0.3, "call") * math.exp(-r * T)   # Black-76 on F
            p = options.bs_price(F, K, T, 0.0, 0.3, "put") * math.exp(-r * T)
            ser += [{"side": "call", "strike": K, "price_used": c, "price_basis": "close"},
                    {"side": "put", "strike": K, "price_used": p, "price_basis": "mid"}]
        ser.append({"side": "call", "strike": 51.0, "price_used": 9.9, "price_basis": "close_stale"})  # ignored
        par = vs.parity_forward(ser, 50.0, T, r)
        self.assertAlmostEqual(par["forward"], F, places=8)
        self.assertAlmostEqual(par["q_implied"], r - math.log(F / 50.0) / T, places=8)
        self.assertEqual(par["strikes"], [50.0, 52.0, 54.0])

    def test_grid_nodes_and_rows(self):
        nodes = vs.grid_nodes(0.1)
        self.assertEqual(nodes[0], 0.9)
        self.assertEqual(nodes[-1], 1.1)
        rows = vs.surface_grid([{"expiry": "x", "du": 1, "t": 0.1,
                                 "smile": [{"k": math.log(0.95), "iv": 0.4}, {"k": math.log(1.05), "iv": 0.3}]}], nodes)
        iv = dict(zip(nodes, rows[0]["iv"]))
        self.assertIsNone(iv[0.9])
        self.assertIsNone(iv[1.1])
        self.assertAlmostEqual(iv[1.0], 0.35, places=2)

    def test_params_validation(self):
        self.assertEqual(vs.params({})["n"], vs.N_DEFAULT)
        for bad in ({"n": "0"}, {"n": "99"}, {"iv": "x"}, {"fwd": "x"}, {"span": "2"}, {"min_price": "abc"}):
            with self.assertRaises(ValueError):
                vs.params(bad)


class RatesTest(unittest.TestCase):
    def test_di_curve_per_expiry(self):
        verts = [(10, 0.14), (40, 0.145), (100, 0.15)]
        with mock.patch.object(vs, "di_vertices", return_value=(verts, {"source": "test"})):
            rt = vs.Rates(None, date.fromisoformat(TD), False, TD, [])
        self.assertEqual(rt.kind, "di1")
        self.assertAlmostEqual(rt.at(5)["annual"], 0.14)
        self.assertAlmostEqual(rt.at(40)["annual"], 0.145)
        a = rt.at(70)["annual"]
        self.assertTrue(0.145 < a < 0.15)
        self.assertAlmostEqual(rt.at(70)["r_cont"], math.log1p(a))

    def test_fallback_to_cdi_without_token(self):
        errors = []
        curve = {"points": [("2026-10-29", 0.1365)], "series": "SGS:4389", "source": "BCB", "stale": False}
        with mock.patch.object(vs, "di_vertices", side_effect=TokenMissing("sem token")), \
                mock.patch.object(options, "rate_curve", return_value=curve):
            rt = vs.Rates(None, date.fromisoformat(TD), False, TD, errors)
        self.assertEqual(rt.kind, "cdi")
        self.assertAlmostEqual(rt.at(30)["annual"], 0.1365)
        self.assertTrue(errors and errors[0].startswith("DI1:"))

    def test_di_vertices_from_term_structure(self):
        from personalbb_worker.sources import brapi_futures
        ts = {"contracts": brapi_futures.fixture_term_structure("DI1", date(2026, 10, 30)), "source": "fixture DI1",
              "ingested_at": None, "stale": False}
        with mock.patch.object(brapi_futures, "term_structure", return_value=ts):
            verts, meta = vs.di_vertices(date(2026, 10, 30))
        self.assertGreater(len(verts), 3)
        self.assertEqual([d for d, _ in verts], sorted(d for d, _ in verts))
        self.assertTrue(all(0 < r < 1 for _, r in verts))   # annual decimal, not %
        self.assertEqual(meta["source"], "fixture DI1")

    def test_override(self):
        rt = vs.Rates("12", date.fromisoformat(TD), False, TD, [])
        self.assertEqual(rt.kind, "override")
        self.assertAlmostEqual(rt.at(10)["annual"], 0.12)


class SurfaceTest(unittest.TestCase):
    def _run(self, q=None, analytics=None):
        verts = [(5, 0.14), (60, 0.142), (200, 0.145)]

        def chain(u, e, on=None, force=False):
            du = business_days(date.fromisoformat(TD), date.fromisoformat(e))
            r = math.log1p(vs.futures.interp_flat_forward(verts, du))   # each expiry priced at its own DI rate
            return {"underlying": u, "expiration": e, "date": TD, "series": series(e, [E1, E2].index(e), r),
                    "source": "brapi Pro (opções)", "ingested_at": "2026-10-30T21:00:00+00:00", "stale": False, "error": None}

        with mock.patch.object(vs.src, "expirations", return_value={"expirations": [E1, "2026-11-27", E2], "error": None}),                 mock.patch.object(vs.src, "chain", side_effect=chain),                 mock.patch.object(vs.src, "analytics", return_value=analytics or {"rows": {}, "error": None}),                 mock.patch.object(vs, "di_vertices", return_value=(verts, {"source": "B3 DI1 (test)", "session": TD})),                 mock.patch.object(vs, "_today", return_value=date(2026, 10, 30)):
            return vs.surface("ABCD4", {"spot": str(SPOT), **(q or {})})

    def test_recovers_known_smile_and_filters(self):
        d = self._run()
        self.assertEqual([e["expiry"] for e in d["expiries"]], [E1, E2])   # weekly 2026-11-27 skipped by default
        self.assertEqual(d["rates"]["kind"], "di1")
        ex = d["expiries"][0]
        for k in ("crossed", "stale", "no_quote", "below_min_price"):
            self.assertGreaterEqual(ex["excluded"].get(k, 0), 1, k)
        self.assertNotIn("ABCDXCROSS", [x["symbol"] for x in ex["smile"]])
        for i, e in enumerate(d["expiries"]):
            self.assertGreater(e["n_smile"], 10)
            for x in e["smile"]:
                self.assertAlmostEqual(x["iv"], smile_vol(x["strike"], SPOT, i), delta=2e-3)
                self.assertEqual(x["origin"], "bs")
                self.assertEqual(x["side"], "call" if x["strike"] >= e["forward"] else "put")   # OTM side only
            self.assertAlmostEqual(e["atm_iv"], smile_vol(e["forward"], SPOT, i), delta=5e-3)
            self.assertLess(e["rr25"], 0)   # negative skew in the synthetic smile
            self.assertAlmostEqual(e["parity"]["ratio_to_model"], 1.0, delta=2e-3)   # q = 0 chain
        t1, t2 = d["term"]
        self.assertGreater(t2["atm_iv"], t1["atm_iv"])
        self.assertIsNotNone(t2["fwd_vol"])
        self.assertEqual(len(d["grid"]["rows"]), 2)
        self.assertTrue(any(v is None for v in d["grid"]["rows"][0]["iv"]))  # outside quoted range: empty

    def test_source_iv_used_in_auto(self):
        an = {"rows": {}, "error": None}
        for e in (E1, E2):
            for x in series(e, 0, 0.13, bad=False):
                an["rows"][(x["symbol"], x["strike"])] = {"iv": 0.5}
        d = self._run(analytics=an)
        own = self._run({"iv": "own"}, analytics=an)
        par = self._run({"fwd": "parity"}, analytics=an)
        self.assertTrue(all(x["origin"] == "source" and x["iv"] == 0.5 for x in d["expiries"][0]["smile"]))
        self.assertTrue(all(x["origin"] == "bs" for x in own["expiries"][0]["smile"]))
        self.assertTrue(all(x["origin"] == "bs" for x in par["expiries"][0]["smile"]))   # parity: always our own IV
        self.assertEqual(par["expiries"][0]["fwd_used"], "parity")

    def test_us_rejected(self):
        with self.assertRaises(LookupError):
            vs.surface("AAPL.US", {})

    def test_fixture_demo(self):
        d = vs.surface("DEMO3", {})
        self.assertTrue(d["fixture"])
        self.assertEqual(d["rates"]["kind"], "fixture")
        self.assertGreaterEqual(len(d["expiries"]), 2)
        e = d["expiries"][0]
        # options.fixture_market prices with 0.30 + 0.8 m^2 - 0.06 m (+0.01 per expiry): ATM ≈ 0.30
        self.assertAlmostEqual(e["atm_iv"], 0.30, delta=0.01)


if __name__ == "__main__":
    unittest.main()
