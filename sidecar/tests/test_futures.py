"""FUT: B3 futures calendar, DI1 maths, curve, roll and the brapi futures source.

No network: RECORDED is a trimmed, sanitized copy of live brapi responses
(GET /api/v2/futures/term-structure?asset=DI1|WIN|DOL and /historical?symbol=DI1F27,
session 2026-10-27); the request token is not part of any response body."""

from _isolation import TMP as _TMP  # noqa: F401

import copy
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, futures as F
from personalbb_worker.net import SourceError
from personalbb_worker.sources import brapi_futures as B

TS = 1793059200  # 2026-10-27 00:00 UTC


def _di(sym, exp, lt, hi, lo, avg, close, settle, rate, osc, trades, vol, fin):
    return {"symbol": sym, "underlyingAsset": "DI1", "assetDescription": "Taxa Média de Depósitos Interfinanceiros de Um Dia",
            "segment": "financial", "quotationType": "rate", "expirationDate": exp, "firstTradeDate": "2015-12-28",
            "lastTradeDate": lt, "contractMultiplier": 1, "allocationRoundLot": 1, "tradingCurrency": "BRL",
            "deliveryType": "Financial", "exerciseType": "Rate", "isin": "BRBMEFD1I000", "cficCode": "FFNCSX",
            "date": TS, "open": None, "high": hi, "low": lo, "average": avg, "close": close, "settlement": settle,
            "settlementRate": rate, "referencePrice": None, "oscillationPct": osc, "trades": trades, "volume": vol,
            "financialVolume": fin}


RECORDED = {
    "DI1": {"asset": "DI1", "requestedAt": "2026-10-28T01:38:22.230Z", "took": 1, "contracts": [
        _di("DI1X26", "2026-11-03", "2026-10-30", 13.651, 13.646, 13.647, 13.65, 99797.16, 13.646, 0.03, 421, 244179, 24368365862.42),
        _di("DI1Z26", "2026-12-01", "2026-11-30", 13.62, 13.574, 13.595, 13.602, 98842.7, 13.603, -0.08, 4056, 574424, 56777977945.28),
        _di("DI1F27", "2027-01-04", "2026-12-30", 13.717, 13.617, 13.657, 13.642, 97739.64, 13.659, -0.39, 46112, 1403966, 137223461277.27),
        _di("DI1J27", "2027-04-01", "2027-03-31", 14.035, 13.82, 13.889, 13.865, 94732.22, 13.869, -1.3, 28340, 1009542, 95628837809.15),
        _di("DI1F28", "2028-01-03", "2027-12-30", 14.81, 14.245, 14.425, 14.36, 85399.89, 14.381, -3.14, 119069, 1425695, 121698968712.42),
        _di("DI1F29", "2029-01-02", "2028-12-28", 15.17, 14.585, 14.79, 14.74, 74289.66, 14.76, -3.17, 139933, 1156642, 85877763813.49),
        _di("DI1F31", "2031-01-02", "2030-12-30", 15.22, 14.705, 14.913, 14.85, 56196.16, 14.91, -2.8, 136919, 826940, 46465462487.79),
        _di("DI1F37", "2037-01-02", "2036-12-30", 15.165, 14.67, 14.813, 14.76, 24722.97, 14.809, -2.4, 20985, 111647, 2759198197.63),
    ]},
    "WIN": {"asset": "WIN", "requestedAt": "2026-10-28T01:38:23.000Z", "took": 1, "contracts": [
        {"symbol": "WINZ26", "underlyingAsset": "WIN", "assetDescription": "Minicontrato de Ibovespa", "segment": "financial",
         "quotationType": "price", "expirationDate": "2026-12-16", "firstTradeDate": "2024-12-16", "lastTradeDate": "2026-12-16",
         "contractMultiplier": 0.2, "allocationRoundLot": 1, "tradingCurrency": "BRL", "deliveryType": "Financial",
         "exerciseType": "Price", "isin": "BRBMEFWIN3R6", "cficCode": "FFICSX", "date": TS, "open": None, "high": 181185,
         "low": 177395, "average": 178944, "close": 178400, "settlement": 178210, "settlementRate": None,
         "referencePrice": None, "oscillationPct": 0.21, "trades": 7284623, "volume": 20510495, "financialVolume": 734048041779},
    ]},
    "DOL": {"asset": "DOL", "requestedAt": "2026-10-28T01:38:24.000Z", "took": 1, "contracts": [
        {"symbol": "DOLX26", "underlyingAsset": "DOL", "assetDescription": "Dólar Comercial", "segment": "financial",
         "quotationType": "price", "expirationDate": "2026-11-03", "firstTradeDate": "2025-10-13", "lastTradeDate": "2026-10-30",
         "contractMultiplier": 50, "allocationRoundLot": 1, "tradingCurrency": "BRL", "deliveryType": "Financial",
         "exerciseType": "Price", "isin": "BRBMEFDOL892", "cficCode": "FFCCSX", "date": TS, "open": None, "high": 5417.5,
         "low": 5311, "average": 5346.843, "close": 5356.5, "settlement": 5350.365, "settlementRate": None,
         "referencePrice": None, "oscillationPct": -1.22, "trades": 41018, "volume": 471745, "financialVolume": 126117336250},
    ]},
}
RECORDED_HISTORY = {"requestedAt": "2026-10-28T01:38:30.000Z", "took": 2, "future": {
    **{k: v for k, v in RECORDED["DI1"]["contracts"][2].items()
       if k not in ("date", "open", "high", "low", "average", "close", "settlement", "settlementRate", "referencePrice",
                    "oscillationPct", "trades", "volume", "financialVolume")},
    "history": [  # newest first, as brapi sends it
        {"date": 1793059200, "open": None, "high": 13.717, "low": 13.617, "average": 13.657, "close": 13.642,
         "settlement": 97739.64, "settlementRate": 13.659, "referencePrice": None, "oscillationPct": -0.39,
         "trades": 46112, "volume": 1403966, "financialVolume": 137223461277.27},
        {"date": 1792972800, "open": None, "high": 14.02, "low": 13.682, "average": 13.789, "close": 13.723,
         "settlement": 97684.35, "settlementRate": 13.695, "referencePrice": None, "oscillationPct": 1.92,
         "trades": 72756, "volume": 2605990, "financialVolume": 254525845889.67},
        {"date": 1792713600, "open": None, "high": 13.508, "low": 13.463, "average": 13.478, "close": 13.475,
         "settlement": 97671.01, "settlementRate": 13.468, "referencePrice": None, "oscillationPct": -0.15,
         "trades": 10718, "volume": 1147568, "financialVolume": 112082250000},
    ]}}


def clear_cache():
    conn = B._db()
    conn.execute("DELETE FROM brapi_fut_snapshot")
    conn.execute("DELETE FROM brapi_fut_bar")
    conn.commit()


class CodesTest(unittest.TestCase):
    def test_month_codes_round_trip(self):
        self.assertEqual("".join(F.month_code(m) for m in range(1, 13)), "FGHJKMNQUVXZ")
        for m in range(1, 13):
            self.assertEqual(F.code_month(F.month_code(m)), m)
        self.assertRaises(ValueError, F.code_month, "A")
        self.assertRaises(ValueError, F.month_code, 13)

    def test_symbols(self):
        self.assertEqual(F.symbol("DI1", 2027, 1), "DI1F27")
        self.assertEqual(F.symbol("win", 2026, 12), "WINZ26")
        self.assertEqual(F.parse_symbol("di1f27"), ("DI1", 2027, 1))
        self.assertEqual(F.parse_symbol("WDOX26"), ("WDO", 2026, 11))
        for bad in ("DI1", "DI1A27", "DI1F2", "PETR4"):
            self.assertRaises(ValueError, F.parse_symbol, bad)


class ExpiryTest(unittest.TestCase):
    def test_first_business_day_rule(self):
        self.assertEqual(F.expiry_for("DI1F27"), date(2027, 1, 4))   # Jan 1 holiday, then weekend
        self.assertEqual(F.expiry_for("DI1X26"), date(2026, 11, 3))  # Nov 1 Sunday, Nov 2 Finados
        self.assertEqual(F.expiry_for("DOLZ26"), date(2026, 12, 1))
        self.assertEqual(F.expiry_for("DI1F29"), date(2029, 1, 2))

    def test_wednesday_closest_to_15th(self):
        self.assertEqual(F.expiry_for("WINZ26"), date(2026, 12, 16))  # 15th is a Tuesday
        self.assertEqual(F.expiry_for("WING27"), date(2027, 2, 17))   # 15th is a Monday
        self.assertEqual(F.expiry_for("INDJ27"), date(2027, 4, 14))   # 15th is a Thursday
        self.assertEqual(F.expiry_for("WINV28"), date(2028, 10, 18))  # 15th is a Sunday -> +3
        for y in range(2025, 2035):
            for m in F.EVEN_MONTHS:
                d = F.wednesday_near_15(y, m)
                self.assertLessEqual(abs((d - date(y, m, 15)).days), 3)

    def test_holiday_wednesday_moves_to_next_business_day(self):
        # Oct 15 2033 is a Saturday -> nearest Wednesday is Oct 12 (Nossa Senhora Aparecida)
        self.assertEqual(F.expiry_for("WINV33"), date(2033, 10, 13))

    def test_last_trade(self):
        self.assertEqual(F.last_trade_for("DI1X26"), date(2026, 10, 30))
        self.assertEqual(F.last_trade_for("WINZ26"), date(2026, 12, 16))
        self.assertEqual(F.last_trade_for("DI1F28"), date(2027, 12, 30))  # no session on Dec 31
        self.assertEqual(F.last_trade_for("DI1F29"), date(2028, 12, 28))  # Dec 29 = last business day of 2028

    def test_recorded_contracts_match_rules(self):
        for root, payload in RECORDED.items():
            for c in B.parse_term_structure(payload):
                self.assertEqual(F.expiry_for(c["symbol"]).isoformat(), c["expiry"], c["symbol"])
                self.assertEqual(F.last_trade_for(c["symbol"]).isoformat(), c["last_trade"], c["symbol"])

    def test_unknown_root_has_no_rule(self):
        self.assertIsNone(F.expiry("BGI", 2027, 1))
        self.assertIsNone(F.describe_rule("BGI"))

    def test_du(self):
        self.assertEqual(F.du(date(2026, 10, 27), date(2026, 11, 3)), 4)
        self.assertEqual(F.du(date(2026, 10, 27), date(2027, 1, 4)), 45)


class DI1MathTest(unittest.TestCase):
    def test_pu_rate_round_trip(self):
        for rate in (0.02, 0.1365, 0.25):
            for days in (1, 21, 252, 2520):
                self.assertAlmostEqual(F.rate_from_pu(F.pu_from_rate(rate, days), days), rate, places=12)
        self.assertAlmostEqual(F.pu_from_rate(0.10, 252), 100000 / 1.1)
        self.assertRaises(ValueError, F.rate_from_pu, 99000, 0)

    def test_recorded_settlements_consistent_with_formula(self):
        """brapi's PU and settlement rate agree with PU = 100000/(1+i)^(DU/252), DU from the session date."""
        for c in B.parse_term_structure(RECORDED["DI1"]):
            days = F.du(date(2026, 10, 27), date.fromisoformat(c["expiry"]))
            # the rate is published with 3 decimals in % -> ±0.5e-5 as a fraction
            self.assertLess(abs(F.rate_from_pu(c["settle"], days) - c["settle_rate"]), 0.6e-5, c["symbol"])

    def test_dv01_vs_finite_difference(self):
        for rate, days in ((0.1365, 4), (0.1438, 296), (0.148, 2560)):
            h = 1e-6
            fd = (F.pu_from_rate(rate - h, days) - F.pu_from_rate(rate + h, days)) / (2 * h) * 1e-4
            self.assertAlmostEqual(F.dv01(rate, days) / fd, 1.0, places=7)
        self.assertAlmostEqual(F.dv01(0.12, 252, multiplier=2), 2 * F.dv01(0.12, 252))

    def test_forward_rate(self):
        f = F.forward_rate(21, 0.10, 42, 0.12)
        self.assertAlmostEqual(1.10 ** (21 / 252) * (1 + f) ** (21 / 252), 1.12 ** (42 / 252), places=12)
        self.assertAlmostEqual(F.forward_rate(10, 0.13, 300, 0.13), 0.13, places=12)  # flat curve
        self.assertGreater(f, 0.12)  # upward-sloping curve -> forward above the long rate
        self.assertRaises(ValueError, F.forward_rate, 42, 0.1, 21, 0.1)

    def test_flat_forward_interpolation(self):
        vs = [(21, 0.10), (63, 0.12), (252, 0.13)]
        self.assertEqual(F.interp_flat_forward(vs, 5), 0.10)          # flat before the first vertex
        for d, r in vs:
            self.assertAlmostEqual(F.interp_flat_forward(vs, d), r, places=12)
        self.assertIsNone(F.interp_flat_forward(vs, 300))             # no extrapolation
        self.assertIsNone(F.interp_flat_forward([], 10))
        # Between vertices the forward is constant: factor(42)/factor(21) == factor(63)/factor(42)
        fac = lambda d: (1 + F.interp_flat_forward(vs, d)) ** (d / 252)  # noqa: E731
        self.assertAlmostEqual(fac(42) / fac(21), fac(63) / fac(42), places=12)
        r42 = F.interp_flat_forward(vs, 42)
        self.assertTrue(0.10 < r42 < 0.12)

    def test_curve_from_recorded(self):
        b = F.board("DI1", B.parse_term_structure(RECORDED["DI1"]))
        cv = b["curve"]
        self.assertEqual([v["symbol"] for v in cv["vertices"]], [c["symbol"] for c in RECORDED["DI1"]["contracts"]])
        v0, v1 = cv["vertices"][:2]
        self.assertEqual(v0["forward"], v0["rate"])
        self.assertAlmostEqual(v1["forward"], F.forward_rate(v0["du"], v0["rate"], v1["du"], v1["rate"]))
        self.assertEqual(cv["grid"][-1]["du"], cv["vertices"][-1]["du"])
        self.assertAlmostEqual(cv["grid"][-1]["rate"], cv["vertices"][-1]["rate"])
        row = b["rows"][2]
        self.assertEqual((row["symbol"], row["du"]), ("DI1F27", 45))
        self.assertAlmostEqual(row["dv01"], F.dv01(0.13659, 45))
        self.assertTrue(all(r["expiry_rule_ok"] for r in b["rows"]))


class RollTest(unittest.TestCase):
    CHAIN = [{"symbol": s, "last_trade": F.last_trade_for(s).isoformat()} for s in ("WINV26", "WINZ26", "WING27", "WINJ27")]

    def test_generic_and_roll_date(self):
        g = F.generic(self.CHAIN, date(2026, 10, 27), 3)
        self.assertEqual(g["symbol"], "WINZ26")
        self.assertEqual(g["roll_last"], "2026-12-11")   # 3 sessions before the Dec 16 expiry
        self.assertEqual(g["roll_date"], "2026-12-14")
        self.assertEqual(F.generic(self.CHAIN, date(2026, 12, 11), 3)["symbol"], "WINZ26")
        self.assertEqual(F.generic(self.CHAIN, date(2026, 12, 14), 3)["symbol"], "WING27")
        self.assertEqual(F.generic(self.CHAIN, date(2026, 12, 14), 0)["symbol"], "WINZ26")
        self.assertEqual(F.generic(self.CHAIN, date(2026, 10, 27), 3, n=2)["symbol"], "WING27")
        self.assertIsNone(F.generic(self.CHAIN, date(2027, 4, 14), 3))

    def test_stitch_segments(self):
        sessions = [date(2026, 12, 10), date(2026, 12, 11), date(2026, 12, 14), date(2026, 12, 15)]
        bars = {s: [{"date": d.isoformat(), "settle": float(i)} for d in sessions] for i, s in
                enumerate(("WINZ26", "WING27"))}
        out, segs = F.stitch(self.CHAIN, bars, sessions, 3)
        self.assertEqual([b["contract"] for b in out], ["WINZ26", "WINZ26", "WING27", "WING27"])
        self.assertEqual(segs, [{"symbol": "WINZ26", "from": "2026-12-10", "to": "2026-12-11"},
                                {"symbol": "WING27", "from": "2026-12-14", "to": "2026-12-15"}])

    def test_rule_chain(self):
        syms = [c["symbol"] for c in F.rule_chain("WIN", date(2026, 1, 1), date(2026, 12, 31))]
        self.assertEqual(syms[:6], ["WING26", "WINJ26", "WINM26", "WINQ26", "WINV26", "WINZ26"])
        self.assertRaises(LookupError, F.rule_chain, "BGI", date(2026, 1, 1), date(2026, 12, 31))


class ParserTest(unittest.TestCase):
    def test_term_structure(self):
        cs = B.parse_term_structure(RECORDED["DI1"])
        c = cs[2]
        self.assertEqual((c["symbol"], c["root"], c["quotation_type"], c["date"]), ("DI1F27", "DI1", "rate", "2026-10-27"))
        self.assertAlmostEqual(c["settle_rate"], 0.13659)     # % a.a. -> fraction
        self.assertAlmostEqual(c["close"], 0.13642)
        self.assertEqual(c["settle"], 97739.64)               # PU stays in reais
        self.assertIsNone(c["open_interest"])                  # not provided by brapi
        w = B.parse_term_structure(RECORDED["WIN"])[0]
        self.assertEqual((w["close"], w["settle"], w["multiplier"], w["settle_rate"]), (178400, 178210, 0.2, None))

    def test_history_ascending(self):
        spec, bars = B.parse_history(RECORDED_HISTORY)
        self.assertEqual(spec["symbol"], "DI1F27")
        self.assertEqual([b["date"] for b in bars], ["2026-10-23", "2026-10-26", "2026-10-27"])
        self.assertAlmostEqual(bars[-1]["settle_rate"], 0.13659)

    def test_missing_values_are_none(self):
        c = B.parse_contract({"symbol": "BGIX26", "quotationType": "price", "close": None, "settlement": "x"})
        self.assertIsNone(c["close"])
        self.assertIsNone(c["settle"])
        self.assertIsNone(c["date"])


class SourceCacheTest(unittest.TestCase):
    def setUp(self):
        self._p = [mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "BRAPI_TOKEN", "tok-test")]
        for p in self._p:
            p.start()
        clear_cache()

    def tearDown(self):
        for p in self._p:
            p.stop()

    def test_term_structure_cached_with_provenance(self):
        with mock.patch.object(B, "_get", return_value=copy.deepcopy(RECORDED["DI1"])) as g:
            a = B.term_structure("di1")
            b = B.term_structure("DI1")
        self.assertEqual(g.call_count, 1)
        self.assertEqual(g.call_args[0][:2], ("v2/futures/term-structure", {"asset": "DI1"}))
        self.assertEqual((a["source"], b["stale"]), (B.SOURCE, False))
        self.assertTrue(a["ingested_at"])
        bars = B.stored_bars("DI1F27")
        self.assertEqual(len(bars), 1)
        self.assertEqual((bars[0]["source"], bars[0]["date"]), (B.SOURCE, "2026-10-27"))
        self.assertTrue(bars[0]["ingested_at"])

    def test_stale_on_failure_and_404(self):
        with mock.patch.object(B, "_get", return_value=copy.deepcopy(RECORDED["WIN"])):
            B.term_structure("WIN")
        with mock.patch.object(B, "_now", return_value=B._now() + B.TTL + 1), \
                mock.patch.object(B, "_get", side_effect=SourceError(B.SOURCE, "HTTP 500", 500)):
            r = B.term_structure("WIN")
        self.assertTrue(r["stale"])
        self.assertEqual(r["contracts"][0]["symbol"], "WINZ26")
        with mock.patch.object(B, "_get", side_effect=SourceError(B.SOURCE, "HTTP 404", 404)):
            self.assertRaises(LookupError, B.history, "DI1F20")

    def test_token_rules(self):
        with mock.patch.object(config, "BRAPI_TOKEN", ""):
            self.assertRaises(B.TokenMissing, B.term_structure, "DI1")
            with mock.patch.object(B, "_get", return_value=copy.deepcopy(RECORDED["WIN"])) as g:
                B.term_structure("WIN")  # WIN/WDO work without a token
            self.assertEqual(g.call_count, 1)

    def test_history_merges_stored_bars_and_previous_session(self):
        with mock.patch.object(B, "_get", return_value=copy.deepcopy(RECORDED_HISTORY)):
            h = F.contract_history("DI1F27")
        self.assertEqual(len(h["bars"]), 3)
        last = h["bars"][-1]
        self.assertEqual((last["du"], last["pu"]), (45, 97739.64))
        self.assertAlmostEqual(last["dv01"], F.dv01(0.13659, 45))
        # Δ bp on the board comes from the stored previous session
        with mock.patch.object(B, "_get", return_value=copy.deepcopy(RECORDED["DI1"])):
            out = F.h_fut({}, "DI1")
        row = next(r for r in out["rows"] if r["symbol"] == "DI1F27")
        self.assertAlmostEqual(row["chg_bp"], (0.13659 - 0.13695) * 1e4)
        self.assertEqual(out["generic"]["c1"]["symbol"], "DI1X26")


class FixturesTest(unittest.TestCase):
    def setUp(self):
        self._p = mock.patch.object(config, "MODE", "fixtures")
        self._p.start()

    def tearDown(self):
        self._p.stop()

    def test_deterministic_synthetic_contracts(self):
        on = date(2026, 10, 27)
        a = B.term_structure("DI1", asof=on)
        self.assertEqual(a, B.term_structure("DI1", asof=on))
        self.assertTrue(a["source"].startswith("FIXTURE"))
        b = F.board("DI1", a["contracts"])
        for r in b["rows"]:
            self.assertLess(abs(F.pu_from_rate(r["rate"], r["du"]) - r["pu"]), 0.006, r["symbol"])  # PU to cents
            self.assertTrue(r["expiry_rule_ok"])
        for root in ("DOL", "WIN"):
            self.assertTrue(B.term_structure(root, asof=on)["contracts"])
        self.assertRaises(LookupError, B.term_structure, "BGI")

    def test_fixture_history_ends_on_curve(self):
        on = date(2026, 10, 27)
        ts = {c["symbol"]: c for c in B.fixture_term_structure("DI1", on)}
        spec, bars = B.fixture_history("DI1F28", on)
        self.assertEqual(bars[-1]["date"], "2026-10-27")
        self.assertEqual(bars[-1]["settle"], ts["DI1F28"]["settle"])
        self.assertEqual(spec["expiry"], "2028-01-03")

    def test_routes(self):
        out = F.h_fut({}, "DI1")
        self.assertTrue(out["fixture"])
        self.assertTrue(out["curve"]["vertices"])
        self.assertIn("limits", out)
        self.assertEqual(F.h_fut({}, "DI1F28")["focus"], "DI1F28")
        g = F.h_fut_history({"contract": "C1"}, "WIN")
        self.assertTrue(g["generic"])
        self.assertGreater(len(g["segments"]), 3)
        self.assertEqual(len({b["date"] for b in g["bars"]}), len(g["bars"]))
        self.assertRaises(ValueError, F.h_fut_history, {"contract": "DOLX26"}, "WIN")
        self.assertRaises(ValueError, F.h_fut, {}, "DI-1")
        self.assertTrue(F.h_fut_specs({}, "DOL")["contracts"])


if __name__ == "__main__":
    unittest.main()
