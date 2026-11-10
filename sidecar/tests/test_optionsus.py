"""OPTUS / VXC (W2-4 / OB-1.7): Cboe delayed US option chains (same shape as the brapi chain) and the VX futures
curve. Fixtures in data_w2/ are trimmed copies of real Cboe responses captured on 2026-11-10."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

from personalbb_worker import ivhist, optionsus
from personalbb_worker.sources import brapi_options, cboe

DATA = Path(__file__).resolve().parent / "data_w2"


def raw(name, sym):
    p = cboe.parse_chain(json.loads((DATA / name).read_text("utf-8")))
    return {**p, "cboe_symbol": sym, "source": "Cboe", "ingested_at": "2026-11-10T05:04:00+00:00", "stale": False}


class Symbols(unittest.TestCase):
    def test_cboe_symbol(self):
        self.assertEqual(cboe.cboe_symbol("spy"), "SPY")
        self.assertEqual(cboe.cboe_symbol("SPX"), "_SPX")
        self.assertEqual(cboe.cboe_symbol("^VIX"), "_VIX")
        self.assertEqual(cboe.cboe_symbol("_NDX"), "_NDX")
        self.assertEqual(cboe.cboe_symbol("AAPL.US"), "AAPL")
        with self.assertRaises(ValueError):
            cboe.cboe_symbol("../x")

    def test_occ(self):
        self.assertEqual(cboe.parse_occ("B1SPY261113C00710000"),
                         {"root": "B1SPY", "expiration": "2026-11-13", "side": "call", "strike": 710.0})
        self.assertEqual(cboe.parse_occ("SPXW261120P07550000")["strike"], 7550.0)
        self.assertIsNone(cboe.parse_occ("SPY26112"))


class Chain(unittest.TestCase):
    def test_parse_spy(self):
        r = raw("cboe_spy.json", "SPY")
        self.assertEqual((r["underlying"], r["index"], r["session"], r["timestamp"]), ("SPY", False, "2026-11-09", "2026-11-10 02:59:06"))
        s = next(x for x in r["series"] if x["symbol"] == "SPY261120C00750000")
        self.assertEqual((s["side"], s["strike"], s["expiration"], s["style"]), ("call", 750.0, "2026-11-20", "american"))
        self.assertEqual((s["bid"], s["ask"], s["iv_cboe"], s["open_interest"]), (11.15, 11.28, 0.1728, 13853.0))
        empty = next(x for x in r["series"] if x["root"] == "B1SPY" and not x["bid"])
        self.assertIsNone(empty["bid"])      # 0 = no quote
        self.assertIsNone(empty["iv_cboe"])  # 0 = no IV

    def test_spx_is_an_index(self):
        r = raw("cboe_spx.json", "_SPX")
        self.assertEqual(r["underlying"], "SPX")  # data.symbol is "^SPX"
        self.assertTrue(r["index"])
        self.assertTrue(all(s["style"] == "european" for s in r["series"]))

    def test_same_shape_as_brapi_chain(self):
        brapi_keys = set(brapi_options.parse_series({"symbol": "PETRA1"}))
        r = raw("cboe_spy.json", "SPY")
        with mock.patch.object(cboe, "raw_chain", return_value=r):
            ch = cboe.chain("SPY", "2026-11-20", root="SPY")
            ex = cboe.expirations("SPY")
        self.assertTrue(brapi_keys <= set(ch["series"][0]), brapi_keys - set(ch["series"][0]))
        self.assertEqual(set(ch) - {"series"}, {"underlying", "expiration", "date", "source", "ingested_at", "stale", "error"})
        self.assertEqual(ch["date"], "2026-11-09")
        self.assertTrue(all(s["root"] == "SPY" for s in ch["series"]))
        self.assertEqual(ex["expirations"], ["2026-11-20", "2026-12-18"])

    def test_view(self):
        r = raw("cboe_spy.json", "SPY")
        with mock.patch.object(cboe, "raw_chain", return_value=r):
            v = optionsus.chain_view("SPY", {})
        self.assertEqual((v["expiry"], v["root"], v["days"], v["monthly"]), ("2026-11-20", "SPY", 11, True))
        self.assertEqual(v["roots"].keys(), {"SPY", "B1SPY"})
        self.assertTrue(any("B1SPY" in n for n in v["notes"]))
        a = v["agg"]
        self.assertEqual(a["atm_strike"], 753.0)  # spot 752.69
        self.assertAlmostEqual(a["pc_oi"], a["put_oi"] / a["call_oi"])
        self.assertIsNotNone(a["atm_iv"])
        self.assertAlmostEqual(a["expected_move_pct"], a["straddle"] / 752.69)
        self.assertGreater(a["skew25"], 0)  # equity put skew
        self.assertTrue(v["delayed"])
        self.assertIn("personal", v["notes"][0])
        with mock.patch.object(cboe, "raw_chain", return_value=r):
            self.assertEqual(optionsus.chain_view("SPY", {"expiry": "2026-12"})["expiry"], "2026-12-18")
            with self.assertRaises(LookupError):
                optionsus.chain_view("SPY", {"expiry": "2027-05"})
            with self.assertRaises(LookupError):
                optionsus.chain_view("SPY", {"root": "XYZ"})

    def test_smile_band_and_quoted_only(self):
        rows = [{"strike": k, "call": {"iv_cboe": 7.0 if k == 400 else 0.2, "bid": 1.0, "open_interest": 5.0},
                 "put": {"iv_cboe": 0.25, "bid": None, "open_interest": 9.0}} for k in (400, 95, 105)]
        sm = optionsus.smile(rows, 100.0)
        self.assertEqual([x["strike"] for x in sm], [95, 105])  # 400 is outside ±30% (its IV of 700% would wreck the axis)
        self.assertIsNone(sm[0]["iv_otm"])   # OTM put below spot has no bid
        self.assertEqual(sm[1]["iv_otm"], 0.2)
        self.assertEqual((sm[0]["oi_call"], sm[0]["oi_put"]), (5.0, 9.0))

    def test_delta_interpolation(self):
        ss = [{"side": "put", "delta_cboe": -0.20, "iv_cboe": 0.22}, {"side": "put", "delta_cboe": -0.30, "iv_cboe": 0.20}]
        self.assertAlmostEqual(optionsus.delta_iv(ss, "put", 0.25), 0.21)
        self.assertIsNone(optionsus.delta_iv(ss, "call", 0.25))

    def test_age(self):
        now = datetime(2026, 11, 10, 3, 9, 6, tzinfo=timezone.utc)
        self.assertEqual(optionsus._age_min("2026-11-10 02:59:06", now), 10.0)
        self.assertIsNone(optionsus._age_min(None, now))

    def test_fixtures_mode_is_refused(self):
        with mock.patch.object(cboe.config, "MODE", "fixtures"):
            with self.assertRaises(LookupError):
                cboe.raw_chain("SPY")


class VX(unittest.TestCase):
    def test_expiries(self):
        self.assertEqual(cboe.vx_expiry(2026, 11), date(2026, 11, 18))  # file VX_2026-11-18.csv exists
        self.assertEqual(cboe.vx_expiry(2026, 12), date(2026, 12, 16))
        self.assertEqual(cboe.vx_expiry(2027, 1), date(2027, 1, 20))
        self.assertEqual(cboe.vx_expiry(2027, 4), date(2027, 4, 21))
        # April 2022's third Friday was Good Friday: 30 days before Thursday 14 April = Tuesday 15 March 2022
        self.assertEqual(cboe.vx_expiry(2022, 3), date(2022, 3, 15))
        self.assertEqual(cboe.vx_expiries(date(2026, 11, 1), date(2027, 1, 31)),
                         [date(2026, 11, 18), date(2026, 12, 16), date(2027, 1, 20)])

    def test_parse_csv(self):
        rows = cboe.parse_vx((DATA / "vx_nov.csv").read_text("utf-8"))
        self.assertEqual(rows[0], {"date": "2026-02-23", "settle": 22.775, "open": None, "high": 21.0, "low": None,
                                   "close": None, "volume": 0.0, "oi": 0.0})
        self.assertEqual((rows[-1]["date"], rows[-1]["settle"], rows[-1]["oi"]), ("2026-11-06", 23.6945, 130551.0))
        with self.assertRaises(cboe.SourceError):
            cboe.parse_vx("a,b\n1,2\n")

    def test_vx30(self):
        self.assertAlmostEqual(optionsus.vx30(23.6945, 12, 22.1837, 40), 23.6945 + (22.1837 - 23.6945) * 18 / 28)
        self.assertEqual(optionsus.vx30(20.0, 33, 21.0, 61), 20.0)  # front already past 30 days
        self.assertEqual(optionsus.contract_label("2026-11-18"), "X26")

    def test_view(self):
        files = {"2026-11-18": "vx_nov.csv", "2026-12-16": "vx_dec.csv"}

        def contract(e, today=None):
            f = files.get(e.isoformat())
            if not f:
                return None
            return {"expiry": e.isoformat(), "rows": cboe.parse_vx((DATA / f).read_text("utf-8")),
                    "ingested_at": "2026-11-10T05:00:00+00:00", "stale": False}
        vix = {"symbol": "VIX", "points": [("2026-11-05", 0.2818), ("2026-11-06", 0.2564)], "source": "Cboe (VIX)",
               "ingested_at": None, "stale": False}
        with mock.patch.object(cboe, "vx_contract", side_effect=contract), mock.patch.object(ivhist, "cboe_series", return_value=vix):
            v = optionsus.vx_view({"months": "3"}, today=date(2026, 11, 10))
        self.assertEqual((v["as_of"], v["as_of_age_days"], v["vix"]), ("2026-11-06", 4, 25.64))
        self.assertEqual([c["contract"] for c in v["curve"]], ["X26", "Z26"])
        m = v["metrics"]
        self.assertEqual(m["state"], "backwardation")
        self.assertAlmostEqual(m["contango_pct"], (22.1837 / 23.6945 - 1) * 100)
        self.assertAlmostEqual(m["front_premium_pct"], (23.6945 / 25.64 - 1) * 100)
        self.assertEqual(m["bdays_m1"], 8)  # 9–13 and 16–18 November
        self.assertAlmostEqual(m["roll_per_day"], (23.6945 - 25.64) / 8)
        self.assertEqual(v["history"][-1]["date"], "2026-11-06")
        self.assertAlmostEqual(v["history"][-1]["spread"], 22.1837 - 23.6945)
        self.assertEqual(v["history"][-1]["vix"], 25.64)
        self.assertTrue(v["missing"])  # contracts the stub has no file for


if __name__ == "__main__":
    unittest.main()
