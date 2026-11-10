"""OPTA: put/call ratios, OI by strike and its change, max pain, GEX under each dealer hypothesis, gamma flip,
liquidity filters — on hand-built chains, plus the route end to end on brapi payloads shaped like the recorded ones
(test_options.py: PETR4, 2026-10-27; no token in them) and offline on the DEMO3 fixture chain.
"""

from _isolation import TMP as _TMP  # noqa: F401

import copy
import json
import math
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, optagg, options
from personalbb_worker.sources import brapi_options as src

TD = "2026-10-27"


def ser(side, strike, oi, *, quote_date=TD, volume=None, fin=None, average=None, close=None, bid=None, ask=None,
        oi_change=None, iv=0.30, iv_reason=None, du=21, symbol=None, iv_brapi=None, t_brapi=None, expiry="2026-11-20",
        price_basis="close", oi_date="2026-10-26"):
    """An options.enrich-shaped series (only the fields OPTA reads)."""
    return {"symbol": symbol or f"X{side[0].upper()}{strike:g}", "side": side, "strike": float(strike),
            "expiration": expiry, "style": None, "du": du, "t": du / 252, "inferred": [], "open_interest": oi,
            "oi_date": oi_date, "oi_change": oi_change, "volume": volume, "trades": None,
            "financial_volume": fin, "average": average, "close": close, "bid": bid, "ask": ask,
            "quote_date": quote_date, "last_trade": None, "price_used": close, "price_basis": price_basis,
            "iv": iv, "iv_reason": None if iv else (iv_reason or "no_price"), "iv_brapi": iv_brapi,
            "t_brapi": t_brapi, "price_source_brapi": "close" if iv_brapi else None, "gamma_brapi": None}


def P(**kw):
    p = optagg.params({})
    p.update(kw)
    return p


def rows_of(series, p=None, trade_date=TD, prev=None):
    du = optagg._du_cache()
    p = p or P()
    return [optagg.contract_row(s, trade_date=trade_date, du=du, prev=(prev or {}).get(s["symbol"]), p=p) for s in series]


# ------------------------------------------------------------------ pure aggregates

class MaxPainTest(unittest.TestCase):
    def test_hand_built_chain(self):
        rows = rows_of([ser("call", 10, 100), ser("call", 12, 300),
                        ser("put", 8, 200), ser("put", 10, 100), ser("put", 12, 50)])
        mp = optagg.max_pain(rows, 1.0, spot=10.4)
        # P=8: puts 100*2 + 50*4 = 400; P=10: puts 50*2 = 100; P=12: calls 100*2 = 200
        self.assertEqual([(c["strike"], c["total"]) for c in mp["curve"]], [(8.0, 400.0), (10.0, 100.0), (12.0, 200.0)])
        self.assertEqual(mp["strike"], 10.0)
        self.assertEqual(mp["pain"], 100.0)
        self.assertAlmostEqual(mp["distance"], 10 / 10.4 - 1)
        self.assertEqual(optagg.max_pain(rows, 100.0)["pain"], 10000.0)   # x multiplier = R$

    def test_unknown_oi_is_left_out_not_zero(self):
        rows = rows_of([ser("call", 10, None), ser("put", 12, 10)])
        mp = optagg.max_pain([r for r in rows if r["oi"] is not None])
        self.assertEqual([c["strike"] for c in mp["curve"]], [12.0])
        self.assertIsNone(optagg.max_pain(rows_of([ser("call", 10, None)]))["strike"])


class PcrTest(unittest.TestCase):
    def test_volume_oi_notional(self):
        rows = rows_of([
            ser("call", 10, 300, volume=1000, fin=2000.0, average=2.0),
            ser("put", 10, 400, volume=500, fin=1500.0, average=3.0),
            ser("put", 9, 200, volume=9999, fin=5000.0, average=0.5, quote_date="2026-10-22"),  # no trade on the session
        ])
        stale = rows[2]
        self.assertEqual((stale["vol_session"], stale["notional"]), (0.0, 0.0))  # known zero on the session
        self.assertEqual(stale["age_du"], 3)  # 22 Thu -> 23, 26, 27: three sessions without a trade
        r = optagg.pcr(rows)
        self.assertEqual(r["volume"], 0.5)
        self.assertEqual(r["oi"], 2.0)
        self.assertEqual(r["notional"], 0.75)
        self.assertEqual(r["notional_estimated"], 0)

    def test_notional_estimated_and_zero_calls(self):
        rows = rows_of([ser("call", 10, 0, volume=0, fin=None, average=None),
                        ser("put", 10, 50, volume=100, fin=None, average=1.5)])
        r = optagg.pcr(rows)
        self.assertEqual(r["put_notional"], 150.0)
        self.assertEqual(r["notional_estimated"], 1)
        self.assertIsNone(r["volume"])        # call volume 0: ratio undefined, not infinite nor zero
        self.assertIsNone(r["oi"])
        self.assertIn("volume", r["reasons"])

    def test_unknown_session_volume_is_none(self):
        rows = rows_of([ser("call", 10, 10, volume=5, quote_date=None)])
        self.assertIsNone(rows[0]["vol_session"])
        self.assertEqual(optagg.pcr(rows)["volume_missing"], 1)


class OiTest(unittest.TestCase):
    def test_by_strike_concentration_and_walls(self):
        rows = rows_of([ser("call", k, oi) for k, oi in ((10, 100), (11, 50), (12, 400))] +
                       [ser("put", k, oi) for k, oi in ((8, 300), (9, 20), (10, 10), (11, 5), (13, 15))])
        st = optagg.oi_by_strike(rows)
        self.assertEqual([s["strike"] for s in st], [8, 9, 10, 11, 12, 13])
        ten = next(s for s in st if s["strike"] == 10)
        self.assertEqual((ten["call_oi"], ten["put_oi"], ten["total_oi"]), (100, 10, 110))
        c = optagg.concentration(st)
        total = 900
        self.assertAlmostEqual(c["share"], (400 + 300 + 110 + 55 + 20) / total)  # top 5 of 6 strikes
        self.assertEqual(c["top"][0]["strike"], 12)
        self.assertEqual((c["call_oi_wall"], c["put_oi_wall"]), (12, 8))

    def test_oi_change_sources(self):
        series = [ser("call", 10, 100, oi_change=20, symbol="A"), ser("put", 10, 80, oi_change=None, symbol="B"),
                  ser("put", 9, 50, oi_change=None, symbol="C")]
        rows = rows_of(series, prev={"B": {"date": "2026-10-26", "oi": 100}})
        a, b, c = rows
        self.assertEqual((a["oi_chg"], a["oi_chg_src"]), (20, "brapi"))
        self.assertEqual((b["oi_chg"], b["oi_chg_src"], b["oi_prev_date"]), (-20, "captura", "2026-10-26"))
        self.assertIsNone(c["oi_chg"])       # no brapi change and no earlier capture: unknown, never 0
        ch = optagg.oi_change(rows)
        self.assertEqual((ch["call"], ch["put"], ch["total"], ch["n_known"], ch["n_missing"]), (20, -20, 0, 2, 1))
        self.assertEqual(ch["sources"], ["brapi", "captura"])
        self.assertAlmostEqual(ch["oi_share"], 180 / 230)
        self.assertEqual(ch["by_source"]["brapi"]["total"], 20)
        self.assertEqual(ch["by_source"]["captura"]["prev_dates"], ["2026-10-26"])
        none = optagg.oi_change(rows_of([ser("call", 10, 100)]))
        self.assertIsNone(none["total"])
        self.assertIn("sem histórico de OI", none["reason"])

    def test_capture_window_is_one_session(self):
        # A capture three sessions back spans an unknown window: refused, not a multi-session change.
        old = rows_of([ser("put", 10, 80, symbol="B")], prev={"B": {"date": "2026-10-22", "oi": 100}})[0]
        self.assertIsNone(old["oi_chg"])
        self.assertEqual(old["oi_chg_note"], "old_capture")
        # brapi's OI still dated before the previous capture's session: the same OI compared with itself -> refused.
        lag = rows_of([ser("put", 10, 80, symbol="B", oi_date="2026-10-23")],
                      prev={"B": {"date": "2026-10-26", "oi": 80}})[0]
        self.assertIsNone(lag["oi_chg"])           # not a false 0
        self.assertEqual(lag["oi_chg_note"], "oi_not_advanced")
        ch = optagg.oi_change([old, lag])
        self.assertIsNone(ch["total"])
        self.assertEqual(ch["rejected"], {"old_capture": 1, "oi_not_advanced": 1})
        self.assertIn("recusadas", ch["reason"])

    def test_oi_totals_unknown_not_zero(self):
        rows = rows_of([ser("call", 10, None), ser("put", 9, None)])
        cov = optagg.oi_coverage(rows, rows)
        self.assertEqual((cov["oi_total"], cov["oi_used"], cov["share"], cov["n_no_oi"]), (None, None, None, 2))
        liq = optagg.liquidity(rows, None)
        self.assertIsNone(liq["oi_total"])
        self.assertIsNone(liq["traded_session"]["oi"])
        self.assertEqual(liq["age_over_cut"]["oi"], None)      # no series in the bucket, but no OI known at all
        known = rows_of([ser("call", 10, 100)])
        self.assertEqual(optagg.oi_coverage(known, [])["oi_used"], 0.0)   # OI known, none used: a real 0


class GexTest(unittest.TestCase):
    S, R = 100.0, math.log(1.1365)

    def chain(self):
        return [ser("call", 105, 1000), ser("put", 95, 3000)]

    def test_sign_under_each_convention(self):
        out = {}
        for conv in optagg.SIGNS:
            rows = rows_of(self.chain())
            out[conv] = (optagg.gex(rows, self.S, self.R, 1.0, conv), rows)
        ga, ra = out["a"]
        call, put = ra
        g_call = options.greeks(self.S, 105, 21 / 252, self.R, 0.30, "call")["gamma"]
        self.assertAlmostEqual(call["gamma"], g_call)
        self.assertAlmostEqual(call["gex"], g_call * 1000 * 1.0 * self.S ** 2 * 0.01)   # Γ × OI × mult × S² × 1%
        self.assertGreater(call["gex"], 0)
        self.assertLess(put["gex"], 0)
        self.assertAlmostEqual(ga["net"], ga["call"] + ga["put"])
        gb, rb = out["b"]
        self.assertLess(rb[0]["gex"], 0)
        self.assertGreater(rb[1]["gex"], 0)
        self.assertAlmostEqual(gb["net"], -ga["net"])
        gu, ru = out["unknown"]
        self.assertIsNone(gu["net"])
        self.assertIsNone(gu["flip"])
        self.assertGreater(ru[1]["gex"], 0)           # unsigned
        self.assertAlmostEqual(gu["gross"], ga["gross"])
        self.assertAlmostEqual(gu["gross"], abs(ga["call"]) + abs(ga["put"]))
        self.assertEqual((ga["call_wall"], ga["put_wall"]), (105.0, 95.0))

    def test_gamma_flip_on_synthetic_chain(self):
        # Puts concentrated below the spot, calls above: under a, net GEX is negative low and positive high.
        series = [ser("put", k, 5000) for k in (80, 85, 90, 95)] + [ser("call", k, 5000) for k in (105, 110, 115, 120)]
        rows = rows_of(series)
        g = optagg.gex(rows, self.S, self.R, 1.0, "a", span=0.3)
        f = g["flip"]
        self.assertIsNotNone(f["level"])
        self.assertTrue(85 < f["level"] < 115, f["level"])
        self.assertLess(f["net"][0], 0)
        self.assertGreater(f["net"][-1], 0)
        # Re-evaluating at the level found gives ~0 net GEX (relative to the gross).
        net = sum(optagg._sign(r["side"], "a") * optagg.dollar_gamma(optagg._gamma_at(r, f["level"], self.R, 0.0),
                                                                      r["oi"], 1.0, f["level"]) for r in rows)
        gross = sum(optagg.dollar_gamma(optagg._gamma_at(r, f["level"], self.R, 0.0), r["oi"], 1.0, f["level"]) for r in rows)
        self.assertLess(abs(net) / gross, 0.01)
        # The inverse hypothesis mirrors the curve: same level, opposite sides.
        fb = optagg.gex(rows_of(series), self.S, self.R, 1.0, "b", span=0.3)["flip"]
        self.assertAlmostEqual(fb["level"], f["level"])
        self.assertGreater(fb["net"][0], 0)

    def test_no_flip_in_range_is_reported(self):
        rows = rows_of([ser("call", 100, 1000)])
        f = optagg.gex(rows, self.S, self.R, 1.0, "a", span=0.1)["flip"]
        self.assertIsNone(f["level"])
        self.assertIn("sem troca de sinal", f["reason"])

    def test_no_flip_from_gamma_underflow(self):
        # Short-dated, low-vol puts: net GEX is <= 0 everywhere and exactly 0 far from the strikes; 0 -> negative is no flip.
        rows = rows_of([ser("put", k, 1000, du=1, iv=0.15) for k in (92, 96, 100)])
        f = optagg.gex(rows, 100.0, self.R, 1.0, "a", span=0.5)["flip"]
        self.assertTrue(any(x == 0 for x in f["net"]))
        self.assertTrue(all(x <= 0 for x in f["net"]))
        self.assertEqual(f["crossings"], [])
        self.assertIsNone(f["level"])

    def test_missing_iv_excluded_and_counted(self):
        rows = rows_of([ser("call", 105, 1000), ser("put", 95, 400, iv=None, iv_reason="below_intrinsic"),
                        ser("put", 90, 100, iv=None, iv_reason="no_price")])
        g = optagg.gex(rows, self.S, self.R, 1.0, "a")
        self.assertEqual(g["excluded"], {"below_intrinsic": 1, "no_price": 1})
        self.assertEqual(g["excluded_oi"], 500)
        self.assertEqual(g["oi_used"], 1000)
        self.assertEqual(g["n_used"], 1)
        self.assertIsNone(rows[1]["gex"])             # not 0
        self.assertIn("no_gamma", rows[1]["flags"])
        self.assertEqual([s["strike"] for s in g["strikes"]], [105.0])
        # No rate: every series is out, with the reason; the PCR on the same rows is unaffected.
        g2 = optagg.gex(rows_of([ser("call", 105, 1000)]), self.S, None, 1.0, "a")
        self.assertEqual(g2["excluded"], {"no_rate": 1})
        for k in ("net", "call", "put", "gross", "call_gross", "put_gross", "call_wall", "put_wall", "flip"):
            self.assertIsNone(g2[k], k)               # nothing computed is never 0
        self.assertIn("nenhuma série com gama", g2["reason"])
        self.assertIsNone(optagg.gex(rows_of([ser("put", 95, 10)]), None, self.R, 1.0, "b")["net"])  # no spot
        self.assertEqual(optagg.pcr(rows)["put_oi"], 500)

    def test_closed_form_gamma_and_gex(self):
        # S = K = 100, T = 21/252, sigma = 0.3, r = q = 0: d1 = sigma sqrt(T) / 2, gamma = phi(d1) / (S sigma sqrt(T)).
        T = 21 / 252
        d1 = 0.3 * math.sqrt(T) / 2
        gamma = math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi) / (100 * 0.3 * math.sqrt(T))
        self.assertAlmostEqual(gamma, 0.046023, places=6)
        rows = rows_of([ser("call", 100, 2000)])
        g = optagg.gex(rows, 100.0, 0.0, 1.0, "a")
        self.assertAlmostEqual(rows[0]["gamma"], gamma, places=9)
        self.assertAlmostEqual(g["net"], gamma * 2000 * 100 ** 2 * 0.01, places=6)   # R$ 9 204.5 per 1% move
        self.assertAlmostEqual(g["net"], 9204.54, delta=0.05)
        # Contracts of 100 shares scale every R$ figure by 100 (GEX and max pain), not the gamma.
        rows100 = rows_of([ser("call", 100, 2000)])
        g100 = optagg.gex(rows100, 100.0, 0.0, 100.0, "a")
        self.assertAlmostEqual(rows100[0]["gamma"], gamma, places=9)
        self.assertAlmostEqual(g100["net"], 100 * g["net"], places=3)
        self.assertAlmostEqual(g100["flip"]["net"][60], 100 * g["flip"]["net"][60], places=3)

    def test_stale_close_iv_dropped_by_default_and_reported(self):
        series = [ser("call", 105, 1000, price_basis="close"), ser("put", 95, 3000, price_basis="mid", quote_date="2026-10-26"),
                  ser("put", 90, 500, price_basis="close_stale", quote_date="2026-10-15")]
        rows = rows_of(series)
        self.assertEqual([r["iv_basis"] for r in rows], ["close", "mid", "close_stale"])
        g = optagg.gex(rows, self.S, self.R, 1.0, "a")
        self.assertEqual(g["excluded"], {"stale_iv": 1})
        self.assertEqual(g["excluded_oi"], 500)
        self.assertIsNone(rows[2]["gex"])
        self.assertIn("stale_iv", rows[2]["flags"])
        self.assertEqual(set(g["iv_basis"]), {"close", "mid"})
        self.assertAlmostEqual(sum(b["gross_share"] for b in g["iv_basis"].values()), 1.0)
        self.assertEqual(g["iv_basis"]["mid"]["oi"], 3000)
        keep = optagg.gex(rows_of(series), self.S, self.R, 1.0, "a", stale_iv="keep")
        self.assertEqual(keep["excluded"], {})
        self.assertEqual(keep["iv_basis"]["close_stale"]["oi"], 500)
        self.assertGreater(keep["iv_basis"]["close_stale"]["gross_share"], 0)
        with self.assertRaises(ValueError):
            optagg.params({"stale_iv": "maybe"})

    def test_brapi_iv_rescaled_to_business_day_clock(self):
        # brapi: sigma on calendar days/365. 3 DU vs 3 calendar days (27 -> 30 Oct): same total variance on DU/252.
        s = ser("call", 52.86, 161800, du=3, iv=None, iv_brapi=0.44776404, t_brapi=0.008219178, expiry="2026-10-30")
        r = rows_of([s], P(iv="brapi"))[0]
        self.assertAlmostEqual(r["iv"], 0.44776404 * math.sqrt(0.008219178 / (3 / 252)))
        self.assertEqual(r["t_brapi_src"], "brapi")
        # Gamma with the rescaled IV on DU/252 = gamma with brapi's IV on calendar/365 (same d1 at S = K, r = 0).
        g_ours = optagg._gamma_at(r, 52.86, 0.0, 0.0)
        g_cal = options.greeks(52.86, 52.86, 0.008219178, 0.0, 0.44776404, "call")["gamma"]
        self.assertAlmostEqual(g_ours / g_cal, 1.0, places=6)
        # Without brapi's T: calendar days / 365 from the chain session.
        s2 = dict(s, t_brapi=None)
        r2 = rows_of([s2], P(iv="brapi"))[0]
        self.assertEqual(r2["t_brapi_src"], "calc")
        self.assertAlmostEqual(r2["t_brapi"], 3 / 365)


class FilterTest(unittest.TestCase):
    def test_stale_quote_filter_and_liquidity(self):
        series = [ser("call", 10, 100, quote_date=TD), ser("call", 11, 200, quote_date="2026-10-22"),  # 3 DU
                  ser("put", 9, 300, quote_date="2026-10-15")]                                          # 8 DU
        rows = rows_of(series, P(max_age=5))
        self.assertEqual([r["age_du"] for r in rows], [0, 3, 8])
        self.assertEqual([r["included"] for r in rows], [True, True, False])
        self.assertIn("stale", rows[2]["flags"])
        used = [r for r in rows if r["included"]]
        cov = optagg.oi_coverage(rows, used)
        self.assertEqual((cov["oi_used"], cov["oi_total"]), (300, 600))
        self.assertAlmostEqual(cov["share"], 0.5)
        liq = optagg.liquidity(rows, 5)
        self.assertEqual(liq["age_over_cut"]["oi"], 300)
        self.assertEqual(liq["age_1_to_cut"]["oi"], 200)
        self.assertAlmostEqual(liq["traded_session"]["share"], 100 / 600)
        # Without max_age nothing is dropped, but the age is still flagged.
        rows2 = rows_of(series)
        self.assertTrue(all(r["included"] for r in rows2))
        self.assertIn("no_trade_session", rows2[2]["flags"])

    def test_min_oi_and_book_flags(self):
        rows = rows_of([ser("call", 10, 50, bid=1.0, ask=1.1), ser("call", 11, 500, bid=0.5, ask=1.0),
                        ser("put", 9, None, bid=None, ask=0.4)], P(min_oi=100))
        self.assertEqual([r["included"] for r in rows], [False, True, False])
        self.assertIn("low_oi", rows[0]["flags"])
        self.assertIn("wide_spread", rows[1]["flags"])       # (1.0 - 0.5) / 0.75 = 67%
        self.assertAlmostEqual(rows[1]["spread_pct"], 0.5 / 0.75)
        self.assertIn("no_book", rows[2]["flags"])
        self.assertIn("no_oi", rows[2]["flags"])

    def test_params(self):
        with self.assertRaises(ValueError):
            optagg.params({"sign": "dealer"})
        with self.assertRaises(ValueError):
            optagg.params({"max_age": "-1"})
        with self.assertRaises(ValueError):
            optagg.params({"span": "0.9"})
        self.assertEqual(optagg.params({"expiry": "all", "n": "3"})["n"], 3)


class MultiplierTest(unittest.TestCase):
    def test_contract_size_from_data(self):
        one = [{"financial_volume": 318931, "volume": 292000, "average": 1.09}]
        self.assertEqual(optagg.contract_multiplier(one)["check"], "confirmed")
        self.assertEqual(optagg.contract_multiplier(one)["multiplier"], 1.0)
        hundred = [{"financial_volume": 318931 * 100, "volume": 292000, "average": 1.09}]
        self.assertEqual(optagg.contract_multiplier(hundred)["multiplier"], 100.0)
        self.assertEqual(optagg.contract_multiplier([{"volume": 10}])["check"], "unavailable")


# ------------------------------------------------------------------ route, brapi-shaped payloads

CHAIN = json.loads("""{"underlying": "PETR4", "expirationDate": "2026-10-30", "date": "2026-10-27", "tradedOnly": true,
"series": [
 {"symbol": "PETRJ488W5", "underlyingSymbol": "PETR4", "side": "call", "market": "equity", "optionStyle": "american",
  "strike": 48.86, "allocationRoundLot": 100, "expirationDate": "2026-10-30", "firstTradeDate": "2026-09-17",
  "lastTradeDate": "2026-10-22", "openInterest": 37800, "openInterestChange": 0, "openInterestDate": "2026-10-26",
  "date": 1792638000, "open": 9.4, "high": 9.4, "low": 9.4, "average": 9.4, "close": 9.4, "referencePrice": null,
  "bid": 0.01, "ask": 0, "trades": 1, "volume": 900, "financialVolume": 8460},
 {"symbol": "PETRJ528W5", "underlyingSymbol": "PETR4", "side": "call", "market": "equity", "optionStyle": "american",
  "strike": 52.86, "allocationRoundLot": 100, "expirationDate": "2026-10-30", "firstTradeDate": "2026-09-14",
  "lastTradeDate": "2026-10-27", "openInterest": 161800, "openInterestChange": 85800, "openInterestDate": "2026-10-26",
  "date": 1793070000, "open": 1.4, "high": 1.49, "low": 0.74, "average": 1.09, "close": 0.85, "referencePrice": null,
  "bid": 0.76, "ask": 1.5, "trades": 78, "volume": 292000, "financialVolume": 318931},
 {"symbol": "PETRV528W5", "underlyingSymbol": "PETR4", "side": "put", "market": "equity", "optionStyle": "european",
  "strike": 52.86, "allocationRoundLot": 100, "expirationDate": "2026-10-30", "firstTradeDate": "2026-10-05",
  "lastTradeDate": "2026-10-27", "openInterest": 1412500, "openInterestChange": 45600, "openInterestDate": "2026-10-26",
  "date": 1793070000, "open": 0.77, "high": 0.93, "low": 0.55, "average": 0.7, "close": 0.67, "referencePrice": null,
  "bid": 0.5, "ask": 0.88, "trades": 187, "volume": 755900, "financialVolume": 529722},
 {"symbol": "PETRJ538W5", "underlyingSymbol": "PETR4", "side": "call", "market": "equity", "optionStyle": "american",
  "strike": 53.86, "allocationRoundLot": 100, "expirationDate": "2026-10-30", "firstTradeDate": "2026-09-15",
  "lastTradeDate": "2026-10-27", "openInterest": 256500, "openInterestChange": 127400, "openInterestDate": "2026-10-26",
  "date": 1793070000, "open": 0.86, "high": 0.95, "low": 0.39, "average": 0.69, "close": 0.4, "referencePrice": null,
  "bid": 0.4, "ask": 1.4, "trades": 100, "volume": 443100, "financialVolume": 307476},
 {"symbol": "PETRV568W5", "underlyingSymbol": "PETR4", "side": "put", "market": "equity", "optionStyle": "european",
  "strike": 56.86, "allocationRoundLot": 100, "expirationDate": "2026-10-30", "firstTradeDate": "2026-10-09",
  "lastTradeDate": "2026-10-27", "openInterest": 3289600, "openInterestChange": -44600, "openInterestDate": "2026-10-26",
  "date": 1793070000, "open": 1.93, "high": 3.98, "low": 1.93, "average": 3.43, "close": 3.8, "referencePrice": null,
  "bid": 3.4, "ask": 0, "trades": 62, "volume": 49300, "financialVolume": 169236}],
"requestedAt": "2026-10-28T01:37:58.751Z", "took": 2}""")

ANALYTICS = json.loads("""{"underlying": "PETR4", "expirationDate": "2026-10-30", "date": "2026-10-27", "analytics": [
 {"symbol": "PETRJ528W5", "underlyingSymbol": "PETR4", "side": "call", "market": "equity", "optionStyle": "american",
  "strike": 52.86, "allocationRoundLot": 100, "expirationDate": "2026-10-30", "date": "2026-10-27",
  "model": "cox-ross-rubinstein", "priceSource": "close", "underlyingPrice": 52.79, "optionPrice": 0.85,
  "riskFreeRate": 0.1375, "dividendYield": 0, "timeToExpirationYears": 0.008219178, "impliedVolatility": 0.44776404,
  "delta": 0.50314516, "gamma": 0.18623765, "theta": -63.93487, "vega": 1.9053286, "rho": 0.21262941,
  "confidence": "low", "nullReason": null, "openInterest": 161800},
 {"symbol": "PETRV528W5", "underlyingSymbol": "PETR4", "side": "put", "market": "equity", "optionStyle": "european",
  "strike": 52.86, "allocationRoundLot": 100, "expirationDate": "2026-10-30", "date": "2026-10-27",
  "model": "black-scholes-merton", "priceSource": "close", "underlyingPrice": 52.79, "optionPrice": 0.67,
  "riskFreeRate": 0.1375, "dividendYield": 0, "timeToExpirationYears": 0.008219178, "impliedVolatility": 0.34818894,
  "delta": -0.49616772, "gamma": 0.23939176, "theta": -36.746502, "vega": 1.9092196, "rho": -0.22078927,
  "confidence": "low", "nullReason": null, "openInterest": 1412500}],
"requestedAt": "2026-10-28T01:37:59.572Z", "took": 44}""")

EXPIRATIONS = {"underlying": "PETR4", "tradedOnly": True, "expirations": ["2026-10-30", "2026-11-06", "2026-11-19"]}


def clear_cache():
    conn = src._db()
    conn.execute("DELETE FROM brapi_opt_raw")
    conn.execute("DELETE FROM brapi_opt_capture")
    conn.commit()


class _Live(unittest.TestCase):
    """Live mode with a fake token; brapi answers from payloads shaped like the recorded ones."""

    chain = CHAIN

    def setUp(self):
        self.calls = []

        def fake_get(path, params, source):
            self.calls.append((path, params.get("expirationDate")))
            if path == "v2/options/expirations":
                return copy.deepcopy(EXPIRATIONS)
            body = copy.deepcopy(self.chain if path == "v2/options/chain" else ANALYTICS)
            body["expirationDate"] = params.get("expirationDate")
            for s in body.get("series") or body.get("analytics") or []:
                s["expirationDate"] = params.get("expirationDate")
            return body

        self.curve = {"points": [("2026-10-26", 0.1365)], "series": "SGS:4389", "source": "BCB SGS (teste)",
                      "ingested_at": None, "stale": False}
        self._p = [mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "BRAPI_TOKEN", "tok-test"),
                   mock.patch.object(src, "_get", fake_get), mock.patch.object(options, "rate_curve", lambda: self.curve),
                   mock.patch.object(optagg, "_today", lambda: date(2026, 10, 27))]
        for p in self._p:
            p.start()
        clear_cache()

    def tearDown(self):
        for p in self._p:
            p.stop()


class RouteTest(_Live):
    def test_single_expiry_end_to_end(self):
        v = optagg.h_opta({"expiry": "2026-10-30"}, "petr4")
        self.assertEqual((v["underlying"], v["spot"], v["trade_date"], v["selected"]),
                         ("PETR4", 52.79, "2026-10-27", ["2026-10-30"]))
        self.assertEqual(v["contract"]["check"], "confirmed")
        self.assertEqual(v["contract"]["multiplier"], 1.0)
        self.assertEqual(v["asof"]["oi_date"], "2026-10-26")
        self.assertEqual(v["chain_age"]["du"], 0)
        calls_oi, puts_oi = 37800 + 161800 + 256500, 1412500 + 3289600
        self.assertAlmostEqual(v["pcr"]["oi"], puts_oi / calls_oi)
        # Volume PCR on the chain session: PETRJ488W5 last traded 2026-10-22, so its 900 do not count.
        self.assertAlmostEqual(v["pcr"]["volume"], (755900 + 49300) / (292000 + 443100))
        self.assertAlmostEqual(v["pcr"]["notional"], (529722 + 169236) / (318931 + 307476))
        self.assertEqual(v["oi"]["change"]["total"], 0 + 85800 + 45600 + 127400 - 44600)
        self.assertEqual(v["oi"]["change"]["sources"], ["brapi"])
        blk = v["expiries"][0]
        self.assertEqual(blk["du"], 3)
        self.assertIn(blk["max_pain"]["strike"], (48.86, 52.86, 53.86, 56.86))
        self.assertEqual(blk["coverage"]["share"], 1.0)
        stale = next(c for c in v["contracts"] if c["symbol"] == "PETRJ488W5")
        self.assertEqual(stale["age_du"], 3)
        self.assertIn("no_trade_session", stale["flags"])
        self.assertIn("no_book", stale["flags"])        # ask 0 = empty side
        g = v["gex"]
        self.assertEqual(g["hypothesis"]["code"], "a")
        self.assertGreater(g["n_used"], 0)
        for c in v["contracts"]:
            if c["gex"] is not None:
                self.assertEqual(c["gex"] > 0, c["side"] == "call")
            else:
                self.assertTrue({"no_gamma", "stale_iv"} & set(c["flags"]), c["flags"])
        self.assertEqual(sum(g["excluded"].values()) + g["n_used"], 5)
        self.assertLessEqual(g["coverage"]["share"], 1.0)
        atm = next(c for c in v["contracts"] if c["symbol"] == "PETRJ528W5")
        self.assertEqual(atm["gamma_brapi"], 0.18623765)  # cross-check carried, not used
        self.assertTrue(v["caveat"]["pt"].startswith("Contratos em aberto, sozinhos, não revelam"))
        # The view stored its captures like OPT does (OI history for later sessions).
        self.assertEqual(len(src.captures("PETRJ528W5", "2026-10-30")), 1)
        self.assertEqual(v["capture"]["saved"], 5)
        self.assertEqual(v["rate"]["series"], "SGS:4389")
        self.assertNotIn("last_trade", atm)
        self.assertEqual(atm["last_trading_day"], "2026-10-27")   # brapi lastTradeDate: last eligible day, not quote age
        # PETRJ488W5 did not trade on the session and has no two-sided book: its IV comes from an older close.
        # Its IV (~330%, the 22 Oct close of 9.40 against today's 52.79) is left out of GEX and counted with its OI.
        self.assertEqual(stale["iv_basis"], "close_stale")
        self.assertGreater(stale["iv"], 2.0)
        self.assertIn("stale_iv", stale["flags"])
        self.assertIsNone(stale["gex"])
        self.assertEqual(g["excluded"].get("stale_iv"), 1)
        self.assertNotIn("close_stale", g["iv_basis"])
        kept = optagg.h_opta({"expiry": "2026-10-30", "stale_iv": "keep"}, "PETR4")
        self.assertEqual(kept["gex"]["iv_basis"]["close_stale"]["oi"], 37800)

    def test_brapi_iv_mode_matches_brapi_gamma(self):
        v = optagg.h_opta({"expiry": "2026-10-30", "iv": "brapi"}, "PETR4")
        atm = next(c for c in v["contracts"] if c["symbol"] == "PETRJ528W5")
        self.assertEqual(atm["t_brapi"], 0.008219178)
        # brapi: CRR on calendar/365 with its own rate; ours: BS on DU/252 with the rescaled IV -> within 0.5%.
        self.assertAlmostEqual(atm["gamma"] / atm["gamma_brapi"], 1.0, delta=0.005)
        self.assertEqual(v["gex"]["iv_mode"], "brapi")

    def test_what_if_inputs_are_not_captured(self):
        v = optagg.h_opta({"expiry": "2026-10-30", "r": "0.1365", "spot": "50"}, "PETR4")
        self.assertEqual(v["capture"]["saved"], 0)
        self.assertIn("hipotéticos", v["capture"]["reason"])
        self.assertEqual(src.captures("PETRJ528W5", "2026-10-30"), [])

    def test_no_rate_never_overwrites_stored_iv(self):
        optagg.h_opta({"expiry": "2026-10-30"}, "PETR4")
        before = src.captures("PETRV528W5", "2026-10-30")[0]
        self.assertIsNotNone(before["iv"])
        src._db().execute("DELETE FROM brapi_opt_capture WHERE symbol='PETRJ538W5'")
        src._db().commit()
        self.curve = {"points": [], "series": None, "source": None, "ingested_at": None, "stale": True}  # SGS down
        v = optagg.h_opta({"expiry": "2026-10-30"}, "PETR4")
        self.assertIsNone(v["rate"])
        self.assertIsNone(v["gex"]["net"])
        self.assertEqual(v["gex"]["excluded"], {"no_rate": 5})
        self.assertEqual(v["capture"]["saved"], 1)                 # only the series missing from the session
        after = src.captures("PETRV528W5", "2026-10-30")[0]
        self.assertEqual(after["iv"], before["iv"])
        self.assertIsNone(src.captures("PETRJ538W5", "2026-10-30")[0]["iv"])

    def test_stale_filter_and_unknown_sign_through_route(self):
        v = optagg.h_opta({"expiry": "2026-10-30", "max_age": "2", "sign": "unknown"}, "PETR4")
        self.assertEqual(v["filters_excluded"], {"stale": 1})
        self.assertAlmostEqual(v["coverage"]["share"], 1 - 37800 / (37800 + 161800 + 256500 + 1412500 + 3289600))
        self.assertTrue(v["partial"])
        self.assertIsNone(v["gex"]["net"])
        self.assertIsNone(v["gex"]["flip"])
        self.assertGreater(v["gex"]["gross"], 0)
        self.assertEqual(v["liquidity"]["stale_du"], 2)
        self.assertEqual(v["liquidity"]["age_over_cut"]["oi"], 37800)

    def test_all_expiries(self):
        v = optagg.h_opta({"expiry": "all", "n": "2"}, "PETR4")
        self.assertEqual(v["selected"], ["2026-10-30", "2026-11-06"])
        self.assertEqual(len(v["expiries"]), 2)
        self.assertAlmostEqual(v["coverage"]["oi_total"], 2 * (37800 + 161800 + 256500 + 1412500 + 3289600))
        mono = optagg.h_opta({"expiry": "all", "weekly": "0"}, "PETR4")
        self.assertEqual(mono["selected"], ["2026-11-19"])  # third Friday (20th = holiday) only

    def test_rejects_non_b3(self):
        with self.assertRaises(LookupError):
            optagg.h_opta({}, "AAPL.US")


class CaptureFallbackTest(_Live):
    chain = copy.deepcopy(CHAIN)
    for _s in chain["series"]:
        _s["openInterestChange"] = None

    def test_oi_change_from_earlier_capture_or_none(self):
        v = optagg.h_opta({"expiry": "2026-10-30"}, "PETR4")
        self.assertIsNone(v["oi"]["change"]["total"])
        self.assertIn("sem histórico de OI", v["oi"]["change"]["reason"])
        src.save_capture([{"underlying": "PETR4", "expiration": "2026-10-30", "trade_date": "2026-10-26",
                           "symbol": "PETRV528W5", "side": "put", "strike": 52.86, "open_interest": 1400000,
                           "source": src.SOURCE, "ingested_at": "2026-10-26T22:00:00Z"}])
        v = optagg.h_opta({"expiry": "2026-10-30"}, "PETR4")
        ch = v["oi"]["change"]
        self.assertEqual((ch["total"], ch["n_known"], ch["sources"]), (12500, 1, ["captura"]))
        row = next(c for c in v["contracts"] if c["symbol"] == "PETRV528W5")
        self.assertEqual((row["oi_chg"], row["oi_prev_date"]), (12500, "2026-10-26"))
        other = next(c for c in v["contracts"] if c["symbol"] == "PETRJ528W5")
        self.assertIsNone(other["oi_chg"])


class FixtureModeTest(unittest.TestCase):
    def setUp(self):
        def boom(*a, **k):
            raise AssertionError("network in fixtures mode")
        self._p = [mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(src, "_get", boom)]
        for p in self._p:
            p.start()

    def tearDown(self):
        for p in self._p:
            p.stop()

    def test_demo3_offline(self):
        v = optagg.h_opta({"expiry": "all"}, "DEMO3")
        self.assertTrue(v["fixture"])
        self.assertEqual(len(v["selected"]), 3)
        self.assertIsNotNone(v["gex"]["net"])
        self.assertIsNotNone(v["pcr"]["oi"])
        self.assertIsNone(v["oi"]["change"]["total"])        # synthetic chain has no OI history
        self.assertEqual(v["contract"]["check"], "unavailable")
        for b in v["expiries"]:
            self.assertIsNotNone(b["max_pain"]["strike"])
        json.dumps(v)                                        # serialisable as the HTTP layer sends it
        with self.assertRaises(LookupError):
            optagg.h_opta({}, "PETR4")


if __name__ == "__main__":
    unittest.main()
