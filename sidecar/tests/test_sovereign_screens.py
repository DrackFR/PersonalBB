"""Sovereign ratings (ESMA), sovereign CDS (DTCC), sovereign risk and the world bond / emerging market screens."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import io
import math
import unittest
import zipfile
from unittest import mock

from personalbb_worker import config, sovratings, sovrisk, worldmkts
from personalbb_worker.sources import esma_ratings as E, sdr_sovcds as sdr


class Fixtures(unittest.TestCase):
    def setUp(self):
        self.mode = config.MODE
        config.MODE = "fixtures"

    def tearDown(self):
        config.MODE = self.mode


class Esma(unittest.TestCase):
    def test_agency_and_parsing(self):
        self.assertEqual(E.agency("Fitch Ratings Ireland Limited"), ("FITCH", "Fitch"))
        p = E.parse_parent({"id": "1", "craName": "Moody's Deutschland GmbH", "ratingValueLabel": "Ba1", "ratingStatusLabel": "None",
                            "countryCode": "BR", "timeHorizonType": "L"})
        self.assertEqual((p["agency"], p["value"], p["status"]), ("MOODYS", "Ba1", None))
        a = E.parse_action({"parent_id": "1", "actionsActionType": "UP", "actionsDefaultFlag": "No",
                            "actionsPressReleases": '<x name="fileName">release.pdf</x>'})
        self.assertEqual(a["documents"], ["release.pdf"])
        self.assertFalse(a["default"])

    def test_issuer_query_keeps_only_words(self):
        self.assertIn("issuerName:*petroleo*brasileiro*", E.issuer_query(["petroleo", "brasileiro."]))
        with self.assertRaises(ValueError):
            E.issuer_query(["*"])


class Ratings(Fixtures):
    def test_notch_and_change(self):
        self.assertIsNone(sovratings.notch("NR"))
        self.assertGreater(sovratings.change_of("BB-", "BB"), 0)  # an upgrade is positive
        self.assertIsNone(sovratings.change_of(None, "BB"))

    def test_history_trends_and_changes(self):
        d = sovratings.h_history({"country": "BR"})
        self.assertEqual(d["country"], "BR")
        self.assertTrue(d["fixture"])
        self.assertEqual({r["agency"] for r in d["ratings"]}, {"SP", "MOODYS", "FITCH"})
        self.assertEqual([a["date"] for a in d["actions"]], sorted((a["date"] for a in d["actions"]), reverse=True))
        self.assertIn("label_pt", d["actions"][0])
        with self.assertRaises(ValueError):
            sovratings.h_history({})
        c = sovratings.h_changes({"days": "30", "set": "all"})
        self.assertEqual((c["days"], c["set"]), (30, "all"))
        with self.assertRaises(ValueError):
            sovratings.h_changes({"set": "x"})
        t = sovratings.h_trends({"agency": "fitch"})
        self.assertEqual(t["agency"], "FITCH")
        self.assertIn("note_pt", t)
        for row in t["matrix"]:
            self.assertAlmostEqual(sum(row["to"].values()), 100, delta=0.5)


HEADER = ("Action type,Event type,UPI FISN,UPI Underlier Name,Underlying Asset Name,Underlier ID-Leg 1,Notional amount-Leg 1,"
          "Expiration Date,Fixed rate-Leg 1,Other payment type,Other payment amount,Spread-Leg 1,Spread notation-Leg 1,Price,"
          "Notional currency-Leg 1")
ROW = ('NEWT,TRAD,NA/Swap CDS Sov SN,Federative Republic of Brazil,,US105756BR00,"5,000,000+",2031-12-20,0.01,UFRO,'
       '"200,000",,,,USD')


class Cds(Fixtures):
    def test_parse_one_trade(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("day.csv", f"{HEADER}\n{ROW}\n{ROW.replace('NEWT', 'MODI')}\n")
        got = sdr.parse(buf.getvalue(), "2026-12-11")
        self.assertEqual(len(got), 1)  # a modification is not a new trade
        t = got[0]
        self.assertEqual((t["seniority"], t["notional"], t["capped"], t["upfront"]), ("senior", 5e6, True, 0.04))
        matched, unmatched = sdr.assign(got)
        self.assertEqual((matched[0]["country"], unmatched), ("BR", 0))

    def test_spread_from_upfront_and_default_probability(self):
        coupon, years, rec = 0.01, 5.0, 0.25
        upfront = (0.02 - coupon) * sovrisk.annuity(0.02, years, rec)
        t = {"coupon": coupon, "years": years, "upfront": upfront, "spread_bp": None, "price": None}
        self.assertAlmostEqual(sovrisk.implied_spread(t, rec, 200), 200, delta=1)
        self.assertEqual(sovrisk.default_probability(100, 5, 0.40), round((1 - math.exp(-100 / 10000 / 0.6 * 5)) * 100, 2))
        self.assertIsNone(sovrisk.default_probability(None, 5, 0.40))
        self.assertIsNone(sovrisk.median([]))

    def test_routes(self):
        board = sovrisk.h_sovcds({})
        br = next(r for r in board["rows"] if r["code"] == "BR")
        self.assertIsNotNone(br["spread_bp"])
        h = sovrisk.h_history({"country": "BR", "days": "30"})
        self.assertEqual(h["country"], "BR")
        self.assertTrue(h["series"])
        risk = sovrisk.h_risk({"set": "em"})
        self.assertTrue(all(r["em"] for r in risk["rows"]))
        self.assertNotIn("XM", [r["code"] for r in risk["rows"]])
        with self.assertRaises(ValueError):
            sovrisk.h_risk({"set": "zz"})


class Markets(Fixtures):
    def test_benchmark_tenor_and_missing_price(self):
        quotes = {"TVC:US05Y": {"close": 4}, "TVC:BR05Y": {"close": 10, "price_52_week_low": 8},
                  "TVC:BR02Y": {"close": 9}, "TVC:BR10Y": {"close": 11}}
        with mock.patch.object(worldmkts, "quotes", return_value=(quotes, None, False)):
            row, = worldmkts.h_worldyields({"set": "em", "tenor": ["05Y"]})["rows"]
            self.assertEqual((row["symbol"], row["y"], row["low"]), ("TVC:BR05Y", 10, 8))
            self.assertEqual((row["vs_us_bp"], row["slope_bp"]), (600, 200))
            self.assertIsNone(row["price"])
            with self.assertRaises(ValueError):
                worldmkts.h_worldyields({"tenor": "99Y"})

    def test_credit_monitor(self):
        data = worldmkts.h_bondindices({"mode": ["ficm"]})
        self.assertTrue(data["fixture"])
        self.assertEqual({r["group"] for r in data["rows"]}, {"ig", "hy", "em"})
        self.assertEqual(data["rows"][0]["points"][0][1], 100)
        funds = worldmkts.h_bondindices({"mode": "ETF"})["rows"]
        self.assertEqual({r["symbol"] for r in funds}, {"AMEX:LQD", "AMEX:HYG", "NASDAQ:EMB"})


    def test_pure(self):
        self.assertEqual(worldmkts.bp_change(11.0, 10.0), 100.0)  # 10% -> 11%
        self.assertIsNone(worldmkts.bp_change(5, None))
        q = worldmkts.fx_quote({"close": 5.0, "change": 25.0, "Perf.1M": None, "Perf.YTD": 0, "Perf.Y": -20.0})
        self.assertEqual((q["d1_pct"], q["y1_pct"], q["m1_pct"]), (-20.0, 25.0, None))
        self.assertEqual(worldmkts.region_of("BR"), "latam")
        self.assertIsNone(worldmkts.region_of("US"))

    def test_regions_are_medians_and_skip_blanks(self):
        def row(code, pct):
            return {"code": code, "equity": None if pct is None else {"d1_pct": pct}, "fx": None, "y10": None}

        out = worldmkts.region_rows([row("BR", 1.0), row("MX", 3.0), row("AR", None), row("US", 9.0)])
        self.assertEqual([r["region"] for r in out], ["latam"])
        self.assertEqual((out[0]["n"], out[0]["equity"]["d1_pct"], out[0]["fx"]["d1_pct"]), (3, 2.0, None))

    def test_routes(self):
        y = worldmkts.h_worldyields({"set": "em"})
        self.assertTrue(y["rows"] and all(r["em"] for r in y["rows"]))
        c = worldmkts.h_worldcurve({"country": "BR"})
        self.assertEqual(c["country"], "BR")
        self.assertTrue(c["points"])
        self.assertTrue(worldmkts.h_indexfutures({})["rows"])
        ice = worldmkts.h_bondindices({})
        self.assertTrue(ice["indices"] and ice["etfs"])
        m = worldmkts.h_emmonitor({})
        self.assertEqual(m["set"], "em")
        self.assertEqual({r["region"] for r in m["regions"]}, {"latam", "asia", "emea"})
        with mock.patch.object(worldmkts.eqrp, "countries_table", return_value=({"rows": []}, {})):
            v = worldmkts.h_emvalue({"set": "all"})
        self.assertTrue(v["rows"])
        stocks = worldmkts.h_emstocks({"country": "IN"})
        self.assertEqual(stocks["country"], "IN")
        with self.assertRaises(ValueError):
            worldmkts.h_emstocks({"country": "US"})


if __name__ == "__main__":
    unittest.main()
