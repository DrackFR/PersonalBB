"""OPT: Black-Scholes / IV / greeks on DU/252, B3 code rules, strategies, brapi options parser.

No network: brapi calls go through a fake `_get` fed with responses recorded from
brapi Pro on 2026-10-27 (PETR4, trimmed to a few series; no token in them).
"""

from _isolation import TMP as _TMP  # noqa: F401

import json
import math
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, options
from personalbb_worker.sources import brapi_options as src
from personalbb_worker.sources.brapi_pro import TokenMissing

# ------------------------------------------------------------------ recorded responses (sanitized)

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
  "strike": 52.86, "allocationRoundLot": 100, "expirationDate": "2026-10-30", "firstTradeDate": "2026-09-14",
  "lastTradeDate": "2026-10-27", "date": "2026-10-27", "model": "cox-ross-rubinstein", "priceSource": "close",
  "underlyingPrice": 52.79, "optionPrice": 0.85, "riskFreeRate": 0.1375, "dividendYield": 0,
  "timeToExpirationYears": 0.008219178, "impliedVolatility": 0.44776404, "delta": 0.50314516, "gamma": 0.18623765,
  "theta": -63.93487, "vega": 1.9053286, "rho": 0.21262941, "confidence": "low", "nullReason": null,
  "openInterest": 161800, "openInterestChange": 85800, "openInterestDate": "2026-10-26"},
 {"symbol": "PETRV528W5", "underlyingSymbol": "PETR4", "side": "put", "market": "equity", "optionStyle": "european",
  "strike": 52.86, "allocationRoundLot": 100, "expirationDate": "2026-10-30", "firstTradeDate": "2026-10-05",
  "lastTradeDate": "2026-10-27", "date": "2026-10-27", "model": "black-scholes-merton", "priceSource": "close",
  "underlyingPrice": 52.79, "optionPrice": 0.67, "riskFreeRate": 0.1375, "dividendYield": 0,
  "timeToExpirationYears": 0.008219178, "impliedVolatility": 0.34818894, "delta": -0.49616772, "gamma": 0.23939176,
  "theta": -36.746502, "vega": 1.9092196, "rho": -0.22078927, "confidence": "low", "nullReason": null,
  "openInterest": 1412500, "openInterestChange": 45600, "openInterestDate": "2026-10-26"}],
"requestedAt": "2026-10-28T01:37:59.572Z", "took": 44}""")

EXPIRATIONS = {"underlying": "PETR4", "tradedOnly": True, "requestedAt": "2026-10-28T01:37:58.216Z", "took": 0,
               "expirations": ["2026-10-30", "2026-11-06", "2026-11-13", "2026-11-19", "2026-11-27", "2026-12-18"]}

_OPT = {"symbol": "PETRJ568W5", "underlyingSymbol": "PETR4", "side": "call", "market": "equity",
        "optionStyle": "american", "strike": 56.86, "allocationRoundLot": 100, "expirationDate": "2026-10-30",
        "firstTradeDate": "2026-09-16", "lastTradeDate": "2026-10-27"}
HISTORICAL = {"option": {**_OPT, "history": [
    {"date": 1792983600, "open": 0.38, "high": 0.38, "low": 0.1, "average": 0.18, "close": 0.28,
     "referencePrice": None, "bid": 0.17, "ask": 1.26, "trades": 125, "volume": 702300, "financialVolume": 130699},
    {"date": 1793070000, "open": 0.1, "high": 0.15, "low": 0.04, "average": 0.07, "close": 0.04,
     "referencePrice": None, "bid": 0.02, "ask": 0.07, "trades": 66, "volume": 772000, "financialVolume": 59889}]},
    "requestedAt": "2026-10-28T01:38:00.660Z", "took": 13}
ANALYTICS_HISTORY = {"option": {**_OPT, "analytics": [
    {"date": "2026-10-26", "model": "cox-ross-rubinstein", "priceSource": "close", "underlyingPrice": 53.88,
     "optionPrice": 0.28, "riskFreeRate": 0.1375, "dividendYield": 0, "timeToExpirationYears": 0.010958904,
     "impliedVolatility": 0.52748287, "delta": 0.17796841, "confidence": "low", "nullReason": None,
     "openInterest": 313600},
    {"date": "2026-10-27", "model": "cox-ross-rubinstein", "priceSource": "close", "underlyingPrice": 52.79,
     "optionPrice": 0.04, "riskFreeRate": 0.1375, "dividendYield": 0, "timeToExpirationYears": 0.008219178,
     "impliedVolatility": 0.4683662, "delta": 0.046590146, "confidence": "low", "nullReason": None,
     "openInterest": None}]}, "requestedAt": "2026-10-28T01:38:01.209Z", "took": 27}

RESPONSES = {"v2/options/expirations": EXPIRATIONS, "v2/options/chain": CHAIN, "v2/options/analytics": ANALYTICS,
             "v2/options/historical": HISTORICAL, "v2/options/analytics/history": ANALYTICS_HISTORY}


def clear_cache():
    conn = src._db()
    conn.execute("DELETE FROM brapi_opt_raw")
    conn.execute("DELETE FROM brapi_opt_capture")
    conn.commit()


# ------------------------------------------------------------------ math

class BlackScholesTest(unittest.TestCase):
    def test_hull_textbook_values(self):
        # Hull, Options Futures and Other Derivatives, example 15.6: S=42 K=40 r=10% sigma=20% T=0.5
        self.assertAlmostEqual(options.bs_price(42, 40, 0.5, 0.10, 0.20, "call"), 4.76, places=2)
        self.assertAlmostEqual(options.bs_price(42, 40, 0.5, 0.10, 0.20, "put"), 0.81, places=2)

    def test_put_call_parity(self):
        for S, K, T, r, s, q in [(42, 40, 0.5, 0.1, 0.2, 0.0), (52.79, 56.86, 3 / 252, 0.128, 0.45, 0.0),
                                 (100, 80, 2.0, 0.05, 0.6, 0.03)]:
            c = options.bs_price(S, K, T, r, s, "call", q)
            p = options.bs_price(S, K, T, r, s, "put", q)
            self.assertAlmostEqual(c - p, S * math.exp(-q * T) - K * math.exp(-r * T), places=10)

    def test_greeks_match_finite_differences(self):
        S, K, T, r, s, q = 50.0, 52.0, 40 / 252, 0.13, 0.35, 0.02
        h = 1e-4
        for kind in ("call", "put"):
            g = options.greeks(S, K, T, r, s, kind, q)
            V = lambda **kw: options.bs_price(kw.get("S", S), K, kw.get("T", T), kw.get("r", r),  # noqa: E731
                                              kw.get("s", s), kind, q)
            self.assertAlmostEqual(g["delta"], (V(S=S + h) - V(S=S - h)) / (2 * h), places=6)
            self.assertAlmostEqual(g["gamma"], (V(S=S + h) - 2 * V() + V(S=S - h)) / h ** 2, places=3)
            self.assertAlmostEqual(g["vega"], (V(s=s + h) - V(s=s - h)) / (2 * h), places=5)
            self.assertAlmostEqual(g["rho"], (V(r=r + h) - V(r=r - h)) / (2 * h), places=5)
            self.assertAlmostEqual(g["theta"], -(V(T=T + h) - V(T=T - h)) / (2 * h), places=4)
            self.assertAlmostEqual(g["theta_du"], g["theta"] / 252)
            self.assertAlmostEqual(g["vega_pp"], g["vega"] / 100)

    def test_implied_vol_round_trip(self):
        for kind in ("call", "put"):
            for K in (30, 45, 50, 55, 80):
                for sigma in (0.08, 0.3, 0.9, 2.5):
                    p = options.bs_price(50, K, 30 / 252, 0.13, sigma, kind)
                    iv, why = options.implied_vol(p, 50, K, 30 / 252, 0.13, kind)
                    floor = max(0.0, 50 - K * math.exp(-0.13 * 30 / 252)) if kind == "call" else \
                        max(0.0, K * math.exp(-0.13 * 30 / 252) - 50)
                    if p - floor < 1e-6:  # no time value left to invert
                        continue
                    self.assertIsNone(why, (kind, K, sigma))
                    self.assertAlmostEqual(iv, sigma, places=4, msg=(kind, K, sigma))

    def test_implied_vol_rejects_arbitrage_and_bad_input(self):
        # A deep ITM call under its discounted intrinsic (seen live on American calls).
        self.assertEqual(options.implied_vol(3.0, 52.79, 48.86, 3 / 252, 0.128, "call"), (None, "below_intrinsic"))
        self.assertEqual(options.implied_vol(60.0, 52.79, 48.86, 3 / 252, 0.128, "call")[1], "above_max")
        self.assertEqual(options.implied_vol(1.0, 50, 50, 0.0, 0.1, "call"), (None, "expired"))
        self.assertEqual(options.implied_vol(None, 50, 50, 0.1, 0.1, "put"), (None, "invalid_input"))

    def test_expired_and_zero_vol_are_intrinsic(self):
        self.assertEqual(options.bs_price(55, 50, 0, 0.1, 0.3, "call"), 5)
        self.assertEqual(options.bs_price(45, 50, 0, 0.1, 0.3, "put"), 5)
        self.assertEqual(options.greeks(50, 50, 0, 0.1, 0.3, "call"), {})


class TimeAndRateTest(unittest.TestCase):
    def test_du_252(self):
        du, T = options.year_fraction(date(2026, 10, 27), date(2026, 10, 30))
        self.assertEqual((du, T), (3, 3 / 252))
        # 2026-11-20 (Consciência Negra) is not a business day.
        self.assertEqual(options.year_fraction(date(2026, 11, 16), date(2026, 11, 23))[0], 4)
        self.assertEqual(options.year_fraction(date(2026, 10, 30), date(2026, 10, 30)), (0, 0.0))

    def test_rate_conversion_and_override(self):
        self.assertAlmostEqual(options.cont_rate(0.1365), math.log(1.1365))
        a = options.risk_free("13.65")
        b = options.risk_free("0.1365")
        self.assertTrue(a["override"])
        self.assertAlmostEqual(a["r_cont"], b["r_cont"])

    def test_rate_from_curve_picks_last_obs_on_or_before(self):
        curve = {"points": [("2026-10-20", 0.14), ("2026-10-23", 0.1365), ("2026-10-27", 0.13)],
                 "series": "SGS:4389", "source": "BCB SGS"}
        with mock.patch.object(config, "MODE", "live"):
            r = options.risk_free(None, "2026-10-25", curve)
        self.assertEqual((r["annual"], r["date"], r["series"]), (0.1365, "2026-10-23", "SGS:4389"))
        with mock.patch.object(config, "MODE", "live"), self.assertRaises(LookupError):
            options.risk_free(None, None, {"points": [], "series": None, "source": None})


class B3RulesTest(unittest.TestCase):
    def test_third_friday_with_holiday_shift(self):
        self.assertEqual(options.b3_expiry(2026, 12), date(2026, 12, 18))
        self.assertEqual(options.b3_expiry(2027, 1), date(2027, 1, 15))
        self.assertEqual(options.b3_expiry(2026, 11), date(2026, 11, 19))  # 20/11 holiday (listed by brapi as 19/11)
        self.assertEqual(options.b3_expiry(2028, 4), date(2028, 4, 20))    # 21/04 Tiradentes

    def test_infer_from_symbol(self):
        ref = date(2026, 10, 27)
        w = options.infer_from_symbol("PETRJ568W5", ref)
        self.assertEqual((w["side"], w["month"], w["weekly"], w["expiration"]), ("call", 10, True, "2026-10-30"))
        self.assertTrue(w["inferred"])
        p = options.infer_from_symbol("PETRX300", ref)
        self.assertEqual((p["side"], p["month"], p["expiration"]), ("put", 12, "2026-12-18"))
        nxt = options.infer_from_symbol("VALEA700", ref)  # January call -> next year
        self.assertEqual(nxt["expiration"], "2027-01-15")
        self.assertIsNone(options.infer_from_symbol("PETR4", ref))

    def test_enrich_marks_inferred_fields(self):
        s = src.parse_series({**CHAIN["series"][1], "side": None, "expirationDate": None})
        out = options.enrich(s, spot=52.79, settle=date(2026, 10, 27), trade_date="2026-10-27", r=0.128, q=0.0,
                             basis="auto", expiry="2026-10-30")
        self.assertEqual(out["inferred"], ["side", "expiration"])
        self.assertEqual((out["side"], out["expiration"]), ("call", "2026-10-30"))

    def test_pick_expiry(self):
        exps = EXPIRATIONS["expirations"]
        self.assertEqual(options.pick_expiry(exps, None, "2026-10-27"), "2026-11-19")  # next monthly, not the weekly
        self.assertEqual(options.pick_expiry(exps, "2026-11-06"), "2026-11-06")
        self.assertEqual(options.pick_expiry(exps, "2026-12"), "2026-12-18")
        with self.assertRaises(ValueError):
            options.pick_expiry(exps, "2030-01-17")


class StrategyTest(unittest.TestCase):
    LEGS = [{"kind": "call", "strike": 50, "qty": 1, "premium": 3.0, "expiry": "2026-12-18", "iv": 0.3},
            {"kind": "call", "strike": 55, "qty": -1, "premium": 1.0, "expiry": "2026-12-18", "iv": 0.3}]

    def test_bull_call_spread_payoff(self):
        f = lambda S: options.payoff_at_expiry(self.LEGS, S)  # noqa: E731
        self.assertAlmostEqual(f(40), -2.0)
        self.assertAlmostEqual(f(52), 0.0)
        self.assertAlmostEqual(f(60), 3.0)

    def test_strategy_summary(self):
        st = options.strategy(self.LEGS, 51.0, 0.12, date(2026, 10, 27))
        self.assertEqual(st["breakevens"], [52.0])
        self.assertAlmostEqual(st["max_profit"], 3.0)
        self.assertAlmostEqual(st["max_loss"], -2.0)
        self.assertFalse(st["unbounded_profit"] or st["unbounded_loss"])
        self.assertAlmostEqual(st["net_premium"], 2.0)
        i = st["grid"].index(51.0)
        self.assertAlmostEqual(st["pnl_expiry"][i], -1.0)
        # Before expiry the spread is worth more than intrinsic at the money.
        self.assertGreater(st["pnl_today"][i], st["pnl_expiry"][i])
        self.assertGreater(st["greeks"]["delta"], 0)

    def test_naked_short_call_is_unbounded(self):
        st = options.strategy([{"kind": "call", "strike": 50, "qty": -1, "premium": 2, "expiry": "2026-12-18"}],
                              50.0, 0.12, date(2026, 10, 27))
        self.assertTrue(st["unbounded_loss"])
        self.assertIsNone(st["max_loss"])
        self.assertTrue(st["legs"][0]["iv_assumed"])

    def test_route_validates_legs(self):
        with self.assertRaises(ValueError):
            options.h_strategy({"legs": "not json", "spot": "50", "r": "0.1"})
        with self.assertRaises(ValueError):
            options.h_strategy({"legs": json.dumps([{"kind": "call", "qty": 1, "premium": 1}]), "spot": "50", "r": "0.1"})
        out = options.h_strategy({"legs": json.dumps(self.LEGS), "spot": "51", "r": "0.12", "settle": "2026-10-27"})
        self.assertEqual(out["breakevens"], [52.0])
        self.assertTrue(out["rate"]["override"])


# ------------------------------------------------------------------ brapi parser + source

class ParserTest(unittest.TestCase):
    def test_chain_parser(self):
        ch = src.parse_chain(CHAIN)
        self.assertEqual((ch["underlying"], ch["expiration"], ch["date"]), ("PETR4", "2026-10-30", "2026-10-27"))
        by = {s["symbol"]: s for s in ch["series"]}
        stale = by["PETRJ488W5"]
        self.assertEqual(stale["quote_date"], "2026-10-22")    # unix seconds at 00:00 BRT
        self.assertEqual((stale["bid"], stale["ask"]), (0.01, None))  # ask 0 = no offer, not a zero price
        atm = by["PETRV528W5"]
        self.assertEqual((atm["side"], atm["style"], atm["strike"], atm["lot"]), ("put", "european", 52.86, 100))
        self.assertEqual((atm["close"], atm["open_interest"], atm["quote_date"]), (0.67, 1412500, "2026-10-27"))
        self.assertIsNone(atm["reference"])

    def test_analytics_and_history_parsers(self):
        an = src.parse_analytics(ANALYTICS)
        row = an["rows"][("PETRJ528W5", 52.86)]
        self.assertEqual((row["model"], row["underlying_price"], row["iv"]), ("cox-ross-rubinstein", 52.79, 0.44776404))
        h = src.parse_history(HISTORICAL, ANALYTICS_HISTORY)
        self.assertEqual(h["option"]["symbol"], "PETRJ568W5")
        self.assertEqual([b["date"] for b in h["bars"]], ["2026-10-26", "2026-10-27"])
        self.assertEqual((h["bars"][1]["close"], h["bars"][1]["underlying_price"]), (0.04, 52.79))

    def test_price_basis(self):
        s = {"bid": 0.76, "ask": 1.5, "close": 0.85, "quote_date": "2026-10-27"}
        self.assertEqual(options.pick_price(s, "2026-10-27"), (0.85, "close"))
        self.assertEqual(options.pick_price({**s, "quote_date": "2026-10-22"}, "2026-10-27"), (1.13, "mid"))
        self.assertEqual(options.pick_price({**s, "quote_date": "2026-10-22", "ask": None}, "2026-10-27"),
                         (0.85, "close_stale"))
        self.assertEqual(options.pick_price(s, "2026-10-27", "mid"), (1.13, "mid"))


class _Live(unittest.TestCase):
    """Live mode with a fake token; brapi answers from the recorded payloads."""

    def setUp(self):
        self.calls = []

        def fake_get(path, params, source):
            self.calls.append(path)
            return json.loads(json.dumps(RESPONSES[path]))

        self._p = [mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "BRAPI_TOKEN", "tok-test"),
                   mock.patch.object(src, "_get", fake_get)]
        for p in self._p:
            p.start()
        clear_cache()

    def tearDown(self):
        for p in self._p:
            p.stop()


class ChainViewTest(_Live):
    def test_chain_view_end_to_end(self):
        v = options.h_chain({"expiry": "2026-10-30", "r": "0.1365"}, "petr4")
        self.assertEqual((v["expiry"], v["trade_date"], v["settle"], v["du"]), ("2026-10-30", "2026-10-27", "2026-10-27", 3))
        self.assertEqual(v["spot"], 52.79)                     # brapi analytics underlyingPrice
        self.assertEqual(v["atm_strike"], 52.86)
        self.assertEqual([r["strike"] for r in v["rows"]], [48.86, 52.86, 53.86, 56.86])
        atm = next(r for r in v["rows"] if r["strike"] == 52.86)
        call, put = atm["call"], atm["put"]
        self.assertEqual((call["price_basis"], put["price_basis"]), ("close", "close"))
        self.assertIsNotNone(call["iv"])
        # Our IV reprices the premium exactly on DU/252 with r = ln(1.1365).
        self.assertAlmostEqual(options.bs_price(52.79, 52.86, 3 / 252, math.log(1.1365), call["iv"], "call"), 0.85, places=6)
        self.assertAlmostEqual(call["delta"], 0.5, delta=0.05)
        self.assertEqual(call["iv_brapi"], 0.44776404)          # cross-check carried, not mixed in
        deep = next(r for r in v["rows"] if r["strike"] == 48.86)["call"]
        self.assertTrue(deep["stale_quote"])
        self.assertEqual(deep["price_basis"], "close_stale")   # ask 0 -> no mid; last trade 2026-10-22
        self.assertIsNone(deep["ask"])
        self.assertEqual(v["styles"], {"american": 3, "european": 2})
        self.assertEqual(v["history"]["first_capture"], "2026-10-27")
        self.assertFalse(v["fixture"])

    def test_cache_and_capture_accumulate(self):
        options.h_chain({"expiry": "2026-10-30", "r": "0.1365"}, "PETR4")
        n = len(self.calls)
        options.h_chain({"expiry": "2026-10-30", "r": "0.1365"}, "PETR4")
        self.assertEqual(len(self.calls), n)  # served from the sqlite cache
        caps = src.captures("PETRJ528W5", "2026-10-30")
        self.assertEqual(len(caps), 1)        # one row per series per session (upsert)
        self.assertEqual((caps[0]["trade_date"], caps[0]["source"]), ("2026-10-27", src.SOURCE))
        self.assertIsNotNone(caps[0]["ingested_at"])
        self.assertIsNotNone(caps[0]["iv"])

    def test_option_history(self):
        h = options.h_history({"expiry": "2026-10-30", "r": "0.1365"}, "PETRJ568W5")
        self.assertEqual([b["date"] for b in h["bars"]], ["2026-10-26", "2026-10-27"])
        self.assertEqual(h["bars"][0]["du"], 4)
        for b in h["bars"]:
            self.assertIsNotNone(b["iv"])
            _, T = options.year_fraction(date.fromisoformat(b["date"]), date(2026, 10, 30))
            self.assertAlmostEqual(options.bs_price(b["underlying_price"], 56.86, T, math.log(1.1365), b["iv"], "call"),
                                   b["close"], places=6)
        self.assertEqual(h["inferred"], [])

    def test_history_infers_expiry_from_code(self):
        with mock.patch.object(options, "date", wraps=date) as d:
            d.today.return_value = date(2026, 10, 27)
            h = options.h_history({"r": "0.1365"}, "PETRJ568W5")
        self.assertEqual(h["inferred"], ["expiration"])
        self.assertEqual(h["expiry"], "2026-10-30")

    def test_token_missing(self):
        with mock.patch.object(config, "BRAPI_TOKEN", ""):
            with self.assertRaises(TokenMissing):
                src.expirations("VALE3")
            # brapi's token-free sample still goes through.
            self.assertEqual(src.expirations("PETR4")["expirations"][0], "2026-10-30")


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

    def test_demo3_chain_is_deterministic_and_offline(self):
        a = options.h_chain({}, "DEMO3")
        b = options.h_chain({}, "DEMO3")
        self.assertEqual(a["rows"], b["rows"])
        self.assertTrue(a["fixture"])
        self.assertEqual(len(a["expirations"]), 3)
        self.assertTrue(all(options.is_monthly(e) for e in a["expirations"]))
        atm = next(r for r in a["rows"] if r["strike"] == a["atm_strike"])
        self.assertIsNotNone(atm["call"]["iv"])
        self.assertAlmostEqual(atm["call"]["iv"], 0.30, delta=0.05)  # the synthetic smile's ATM vol
        with self.assertRaises(LookupError):
            options.h_chain({}, "PETR4")

    def test_demo3_history(self):
        a = options.h_chain({}, "DEMO3")
        sym = next(r["put"]["symbol"] for r in a["rows"] if r["strike"] == a["atm_strike"])
        h = options.h_history({"expiry": a["expiry"]}, sym)
        self.assertTrue(h["fixture"])
        self.assertGreater(len(h["bars"]), 5)
        self.assertAlmostEqual(h["bars"][-1]["iv"], 0.30, delta=0.02)


if __name__ == "__main__":
    unittest.main()
