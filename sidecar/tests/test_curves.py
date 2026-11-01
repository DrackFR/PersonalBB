"""CURVE / YIELDS: file parsers (Treasury, MoF, BoE, ECB YC), comparisons, breakeven and the BR curve.

No network: CSV snippets are trimmed copies of the official files (2026-10); the BR curve runs on session B's
fixture DI1 term structure and fixture Tesouro titles (fixtures mode)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import config, curves as K, futures, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import brapi_futures as B, ecb, jgb_boe, ust

UST_NOMINAL = ('Date,"1 Mo","1.5 Month","2 Mo","3 Mo","4 Mo","6 Mo","1 Yr","2 Yr","3 Yr","5 Yr","7 Yr","10 Yr","20 Yr","30 Yr"\n'
               "10/27/2026,4.10,4.11,4.18,4.22,4.31,4.34,4.50,4.70,4.80,4.82,4.91,4.99,5.34,5.30\n"
               "10/26/2026,4.11,4.13,4.18,4.22,4.32,4.35,4.47,4.68,4.79,4.84,4.91,5.00,5.35,5.31\n"
               "09/25/2026,4.04,4.14,4.20,4.24,4.32,4.33,4.50,4.81,4.94,4.98,5.06,5.17,5.54,5.49\n")
UST_REAL = 'Date,"5 YR","7 YR","10 YR","20 YR","30 YR"\n10/27/2026,2.37,2.50,2.64,2.91,3.05\n'
UST_2025 = ('Date,"1 Mo","2 Mo","3 Mo","4 Mo","6 Mo","1 Yr","2 Yr","3 Yr","5 Yr","7 Yr","10 Yr","20 Yr","30 Yr"\n'
            "10/27/2025,3.09,3.10,3.89,3.88,3.73,3.59,3.48,3.50,3.61,3.81,4.01,4.55,4.57\n")
MOF = ("Interest Rate (October 2026),,,,,,,,,,,,,,,(Unit : %)\nDate,1Y,2Y,3Y,4Y,5Y,6Y,7Y,8Y,9Y,10Y,15Y,20Y,25Y,30Y,40Y\n"
       "2026/10/1,1.668,1.939,2.077,2.274,2.407,2.534,2.657,2.82,2.952,3.092,3.62,3.91,4.154,4.122,4.125\n"
       "2026/10/27,1.6,1.888,2.0,2.2,2.3,2.4,2.5,2.6,2.7,2.829,3.4,3.7,3.9,3.95,4.0\n,,,,,,,,,,,,,,,\n"
       '"  If you cannot download the latest csv data, please clear the browser\'s cache and download again.",,,,,,,,,,,,,,,\n')
BOE = "DATE,IUDSNZC,IUDMNZC\n22 Oct 2026,4.9294,5.312\n23 Oct 2026,4.9613,5.3475\n"
ECB_YC = {"dataSets": [{"series": {"0:0:0:0:0:0:0": {"observations": {"0": [3.3694, 0, 0, None, None], "1": [3.3735, 0, 0, None, None]}},
                                   "0:0:0:0:0:0:1": {"observations": {"0": [3.0253, 0, 0, None, None], "1": [3.0254, 0, 0, None, None]}}}}],
          "structure": {"dimensions": {
              "series": [{"id": "FREQ", "values": [{"id": "B"}]}, {"id": "REF_AREA", "values": [{"id": "U2"}]}, {"id": "CURRENCY", "values": [{"id": "EUR"}]},
                         {"id": "PROVIDER_FM", "values": [{"id": "4F"}]}, {"id": "INSTRUMENT_FM", "values": [{"id": "G_N_A"}]},
                         {"id": "PROVIDER_FM_ID", "values": [{"id": "SV_C_YM"}]},
                         {"id": "DATA_TYPE_FM", "values": [{"id": "SR_10Y", "name": "10-year"}, {"id": "SR_2Y", "name": "2-year"}]}],
              "observation": [{"id": "TIME_PERIOD", "values": [{"id": "2026-10-23"}, {"id": "2026-10-26"}]}]}}}


class ParseTest(unittest.TestCase):
    def test_treasury_csv(self):
        p = ust.parse(UST_NOMINAL)
        self.assertEqual(p["tenors"][1], ["1.5 Month", 0.125])
        self.assertEqual(p["tenors"][-1], ["30 Yr", 30.0])
        self.assertEqual(list(p["rows"])[0], "2026-09-25")  # sorted ascending
        self.assertEqual(p["rows"]["2026-10-27"][11], 4.99)
        self.assertEqual(ust.tenor_years("10 YR"), 10.0)

    def test_mof_and_boe(self):
        j = jgb_boe.parse_mof(MOF)
        self.assertEqual(j["tenors"][9], ["10Y", 10.0])
        self.assertEqual(list(j["rows"]), ["2026-10-01", "2026-10-27"])
        b = jgb_boe.parse_boe(BOE)
        self.assertEqual(b["tenors"], [["IUDSNZC", 5.0], ["IUDMNZC", 10.0]])
        self.assertEqual(b["rows"]["2026-10-23"], [4.9613, 5.3475])

    def test_ecb_yield_curve(self):
        with mock.patch.object(ecb, "_get", return_value=ECB_YC):
            yc = ecb.yield_curve(date(2026, 10, 1))
        self.assertEqual(yc["10Y"], {"2026-10-23": 3.3694, "2026-10-26": 3.3735})
        self.assertEqual(set(yc), {"10Y", "2Y"})


class MathTest(unittest.TestCase):
    def test_compare_table_and_breakeven(self):
        n = ust.parse(UST_NOMINAL)
        r = ust.parse(UST_REAL)
        t = K.compare_table(n["tenors"], n["rows"], r)
        self.assertEqual((t["date"], t["compare"]["1D"], t["compare"]["1M"]), ("2026-10-27", "2026-10-26", "2026-09-25"))
        ten = next(x for x in t["tenors"] if x["tenor"] == "10 Yr")
        self.assertAlmostEqual(ten["d1D"], -1.0)
        self.assertAlmostEqual(ten["d1M"], -18.0)
        self.assertIsNone(ten["d1Y"])  # no row a year back in this snippet
        self.assertAlmostEqual(ten["bei"], 4.99 - 2.64)
        self.assertNotIn("bei", next(x for x in t["tenors"] if x["tenor"] == "2 Yr"))
        self.assertAlmostEqual(K.breakeven(14.88, 8.03), (1.1488 / 1.0803 - 1) * 100)

    def test_us_years_with_different_tenors(self):
        tables = {("nominal", date.today().year): ust.parse(UST_NOMINAL), ("nominal", date.today().year - 1): ust.parse(UST_2025),
                  ("real", date.today().year): ust.parse(UST_REAL), ("real", date.today().year - 1): ust.parse(UST_REAL)}
        store.db().execute("DELETE FROM kv WHERE k LIKE 'curve:%'")
        store.db().commit()
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(ust, "year", side_effect=lambda k, y: tables[(k, y)]):
            m, _, _ = K._ust_merged("nominal")
        self.assertEqual(len(m["tenors"]), 14)
        self.assertIsNone(m["rows"]["2025-10-27"][1])  # 2025 had no 1.5-month bill
        self.assertEqual(m["rows"]["2025-10-27"][2], 3.10)


class FixtureTest(unittest.TestCase):
    def setUp(self):
        self._p = mock.patch.object(config, "MODE", "fixtures")
        self._p.start()

    def tearDown(self):
        self._p.stop()

    def test_br_curve(self):
        c = K.h_curve({}, "br")
        self.assertTrue(c["fixture"])
        self.assertTrue(c["di"])
        self.assertEqual([r["du"] for r in c["di"]], sorted(r["du"] for r in c["di"]))
        reals = [r for r in c["titles"] if r["kind"] in ("NTN-B", "NTN-B-P")]
        for r in reals:
            if r["beyond_di"]:
                self.assertIsNone(r.get("bei"))
            elif r["di"] is not None:
                self.assertAlmostEqual(r["bei"], K.breakeven(r["di"], r["rate"]))
        self.assertTrue(all("spread_bp" in r for r in c["titles"] if r["kind"] in ("LTN", "NTN-F")))

    def test_yields_and_validation(self):
        y = K.h_yields({})
        self.assertEqual([r["country"] for r in y["rows"]], ["US", "EU", "BR"])
        self.assertTrue(y["fixture"])
        self.assertIsNotNone(y["rows"][-1]["y2"])
        self.assertRaises(ValueError, K.h_curve, {}, "JP")
        self.assertTrue(K.h_curve({}, "US")["tenors"])


class DiGapTest(unittest.TestCase):
    """DI1 settlements were last stored three sessions ago: CURVE BR's Δ bp and YIELDS' BR Δ 1D must compare the
    latest session with the one right before (backfilled from the contract history) or stay blank."""

    def setUp(self):
        s = date(2041, 10, 28)
        while not futures.is_trading_day(s):
            s += timedelta(days=1)
        self.session, self.prev, self.old = s, futures.add_trading_days(s, -1), futures.add_trading_days(s, -3)
        y = s.year
        self.syms = [futures.symbol("DI1", y + 1, 7)] + [futures.symbol("DI1", y + k, 1) for k in (2, 3, 5, 6, 10, 11)]
        conn = B._db()
        conn.execute(f"DELETE FROM brapi_fut_bar WHERE symbol IN ({','.join('?' * len(self.syms))})", self.syms)
        conn.commit()
        self.ts = {"contracts": [{"symbol": sym, "root": "DI1", "quotation_type": "rate", "expiry": futures.expiry_for(sym).isoformat(),
                                  "date": s.isoformat(), "settle_rate": 0.14, "settle": None} for sym in self.syms],
                   "source": B.SOURCE, "stale": False}

    def _store(self, day, rate=0.13, syms=None):
        for sym in syms or self.syms:
            B._put_bars(sym, "DI1", "rate", [{"date": day.isoformat(), "settle_rate": rate}], "test")

    def _backfill(self, sym, *a, **k):
        self._store(self.prev, 0.139, [sym])
        return {}

    def _run(self, history):
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "BRAPI_TOKEN", "test"), \
                mock.patch.object(B, "term_structure", return_value=self.ts), \
                mock.patch.object(K.brapi_tesouro, "titles", return_value={"titles": [], "base_date": None}), \
                mock.patch.object(B, "history", side_effect=history) as h:
            return K.br_curve(), K._br_row(), h

    def test_gap_is_backfilled(self):
        self._store(self.old)
        c, row, h = self._run(self._backfill)
        self.assertEqual(sorted({x.args[0] for x in h.call_args_list}), sorted(self.syms))
        for r in c["di"]:
            self.assertAlmostEqual(r["chg_bp"], 10.0, places=6)  # 13.9 % → 14 %, not 13 % → 14 % (+100 bp)
            self.assertEqual(r["chg_from"], self.prev.isoformat())
        self.assertIsNone(c["chg_note"])
        self.assertAlmostEqual(row["d2_1d"], 10.0, places=6)
        self.assertAlmostEqual(row["d10_1d"], 10.0, places=6)
        self.assertEqual(row["note"], "")

    def test_gap_without_history_is_blank(self):
        self._store(self.old)
        c, row, h = self._run(SourceError("brapi", "HTTP 500"))
        self.assertEqual({x.args[0] for x in h.call_args_list}, set(self.syms))  # br_curve twice: _br_row rebuilds it
        self.assertTrue(all(r["chg_bp"] is None and r["chg_from"] is None for r in c["di"]))
        self.assertIn(self.session.isoformat(), c["chg_note"]["en"])
        self.assertIsNotNone(row["y10"])
        self.assertEqual((row["d2_1d"], row["d10_1d"]), (None, None))  # never the 3-session +100 bp
        self.assertIn("Δ 1D em branco", row["note"])

    def test_partial_gap_uses_the_consecutive_vertices(self):
        # Every vertex but one away from 2 and 10 years has the previous session: only that one is fetched (and
        # fails), it alone is blank, and YIELDS still has both changes.
        self._store(self.old)
        self._store(self.prev, 0.139, self.syms[:3] + self.syms[4:])
        c, row, h = self._run(SourceError("brapi", "HTTP 500"))
        self.assertEqual({x.args[0] for x in h.call_args_list}, {self.syms[3]})
        self.assertEqual([r["symbol"] for r in c["di"] if r["chg_bp"] is None], [self.syms[3]])
        self.assertAlmostEqual(row["d2_1d"], 10.0, places=6)
        self.assertAlmostEqual(row["d10_1d"], 10.0, places=6)

    def test_consecutive_sessions_need_no_history(self):
        self._store(self.prev, 0.139)
        c, row, h = self._run(AssertionError("nothing to backfill"))
        self.assertEqual(h.call_count, 0)
        self.assertTrue(all(r["chg_bp"] is not None for r in c["di"]))
        self.assertAlmostEqual(row["d10_1d"], 10.0, places=6)


class JgbMonthBoundaryTest(unittest.TestCase):
    """YIELDS JP on the first business day of a month: MoF's month file has a single date, so the 1-day change
    comes from the last date of the historical file (only when it is the previous month)."""

    TENORS = [["1Y", 1.0], ["2Y", 2.0], ["5Y", 5.0], ["10Y", 10.0], ["30Y", 30.0]]
    HIST = "Interest Rate,,,,,(Unit : %)\nDate,1Y,2Y,5Y,10Y,30Y\n2026/10/29,1.7,1.95,2.40,3.06,4.10\n2026/10/30,1.7,1.96,2.42,3.08,4.12\n"

    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'curve:%' OR k LIKE 'gmm:%'")
        store.db().commit()

    def _jp(self, rows, hist):
        from personalbb_worker import gmm
        fail = SourceError("x", "offline")
        get = {"side_effect": hist} if isinstance(hist, Exception) else {"return_value": hist.encode()}
        with mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(K, "us_curve", side_effect=fail), mock.patch.object(K, "eu_curve", side_effect=fail), \
                mock.patch.object(jgb_boe, "gilts", side_effect=fail), mock.patch.object(K, "_br_row", side_effect=fail), \
                mock.patch.object(jgb_boe, "jgb", return_value={"tenors": self.TENORS, "rows": rows}), \
                mock.patch.object(gmm, "get_bytes", **get):
            y = K.h_yields({})
        return next(r for r in y["rows"] if r["country"] == "JP")

    def test_first_business_day_uses_previous_month_close(self):
        r = self._jp({"2026-11-02": [1.7, 1.90, 2.45, 3.10, 4.15]}, self.HIST)
        self.assertAlmostEqual(r["d2_1d"], -6.0)
        self.assertAlmostEqual(r["d10_1d"], 2.0)
        self.assertEqual(r["date"], "2026-11-02")

    def test_historical_file_behind_or_down_gives_no_change(self):
        r = self._jp({"2026-11-02": [1.7, 1.90, 2.45, 3.10, 4.15]}, self.HIST.replace("2026/10/", "2026/9/"))
        self.assertEqual((r["d2_1d"], r["d10_1d"]), (None, None))  # never a September → November move as 1 day
        self.assertIn("2026-11-02", r["note"])
        store.db().execute("DELETE FROM kv WHERE k LIKE 'gmm:%'")
        store.db().commit()
        r = self._jp({"2026-11-02": [1.7, 1.90, 2.45, 3.10, 4.15]}, SourceError("MoF", "HTTP 503"))
        self.assertEqual((r["y10"], r["d10_1d"]), (3.10, None))  # the row stays, its 1D is blank
        self.assertIn("Δ 1D em branco", r["note"])


if __name__ == "__main__":
    unittest.main()
