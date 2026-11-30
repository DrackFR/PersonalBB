"""CRED (credit.py) and the YIELDS spreads block (curves.yield_spreads): stats, Brazilian debenture aggregation and
the handlers on mocked sources (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import config, credit as C, curves as K, debentures, store


def daily(n: int, start=date(2024, 1, 1), f=lambda i: float(i)) -> list[tuple[str, float]]:
    return [((start + timedelta(days=i)).isoformat(), f(i)) for i in range(n)]


class StatsTest(unittest.TestCase):
    def test_percentile_and_quantile(self):
        self.assertEqual(C.percentile_of([1, 2, 3, 4], 3), 75.0)
        self.assertIsNone(C.percentile_of([], 1))
        self.assertAlmostEqual(C.quantile([1, 2, 3, 4], 0.5), 2.5)
        self.assertAlmostEqual(C.quantile([10.0], 0.25), 10.0)
        self.assertIsNone(C.quantile([], 0.5))

    def test_series_stats_changes_and_z(self):
        pts = daily(400)                     # value = day index
        s = C.series_stats(pts)
        self.assertEqual(s["last"], 399)
        self.assertEqual(s["d1W"], 7)
        self.assertEqual(s["d1M"], 30)
        self.assertEqual(s["d1Y"], 365)
        self.assertEqual(s["percentile"], 100.0)
        self.assertGreater(s["z"], 1.6)
        self.assertEqual(s["first"], "2024-01-01")
        self.assertEqual(C.series_stats(pts, 100.0)["d1W"], 700)

    def test_series_stats_short_and_empty(self):
        s = C.series_stats(daily(3))
        self.assertIsNone(s["d1Y"])           # nothing a year back: no change, never a partial one
        e = C.series_stats([])
        self.assertIsNone(e["last"])
        self.assertIn("percentile", e)
        self.assertIn("d1M", e)

    def test_align_diff(self):
        a = [("2026-01-01", 5.0), ("2026-01-02", 6.0), ("2026-01-03", 7.0)]
        b = [("2026-01-01", 1.0), ("2026-01-03", 2.0)]
        self.assertEqual(C.align_diff(a, b), [("2026-01-01", 4.0), ("2026-01-03", 5.0)])


class BrazilTest(unittest.TestCase):
    def test_label_kind(self):
        self.assertEqual(C.label_kind("DI + 1,25%"), "di_plus")
        self.assertEqual(C.label_kind("106,99% do DI"), "pct_di")
        self.assertEqual(C.label_kind("IPCA + 6,3%"), "ipca")
        self.assertEqual(C.label_kind("PREFIXADO 13,9%"), "pre")
        self.assertEqual(C.label_kind("IGP-M"), "other")
        self.assertEqual(C.label_kind(None), "other")

    def test_snd_kind(self):
        self.assertEqual(C.snd_kind({"index": "DI", "pct_index": 100.0, "rate": 1.2}), "di_plus")
        self.assertEqual(C.snd_kind({"index": "DI", "pct_index": 100.0, "rate": 0.0}), "pct_di")
        self.assertEqual(C.snd_kind({"index": "DI", "pct_index": 108.0, "rate": None}), "pct_di")
        self.assertEqual(C.snd_kind({"index": "IPCA", "rate": 6.0}), "ipca")
        self.assertEqual(C.snd_kind({"index": "PRÉ", "rate": 13.0}), "pre")
        self.assertEqual(C.snd_kind({"index": "DOLAR"}), "other")

    def test_day_stats_buckets_and_ntnb(self):
        rows = [{"index_label": "DI + 1%", "rate": r, "duration": d} for r, d in ((0.5, 100), (1.0, 600), (2.0, 1200))]
        rows += [{"index_label": "IPCA + 6%", "rate": 7.0, "ntnb_ref": "2035-05-15"},
                 {"index_label": "IPCA + 6%", "rate": 8.0, "ntnb_ref": "2099-01-01"},
                 {"index_label": "105% do DI", "rate": 105.0}]
        s = C.anbima_day_stats(rows)
        self.assertEqual(s["di_plus"]["median"], 1.0)
        self.assertEqual(s["di_plus"]["n"], 3)
        self.assertEqual(s["pct_di"]["median"], 105.0)
        self.assertEqual(s["ipca"]["median"], 7.5)
        b = C.duration_buckets(rows)
        self.assertEqual([x["n"] for x in b], [1, 1, 1])
        self.assertEqual(b[2]["median"], 2.0)
        sp = C.ntnb_spreads(rows, {"2035-05-15": 6.5})
        self.assertEqual(len(sp), 1)                       # no NTN-B of that maturity → left out
        self.assertAlmostEqual(sp[0], 50.0)

    def test_issuance(self):
        today = date(2026, 10, 31)
        recs = [{"issue_date": "2026-03-01", "index": "DI", "pct_index": 100.0, "rate": 1.5, "issue_size": 100.0},
                {"issue_date": "2026-05-01", "index": "DI", "pct_index": 100.0, "rate": 2.5, "issue_size": 300.0},
                {"issue_date": "2026-06-01", "index": "IPCA", "rate": 7.0, "issue_size": 600.0},
                {"issue_date": "2025-12-01", "index": "DI", "pct_index": 110.0, "rate": None, "issue_size": 50.0},
                {"issue_date": "2010-01-01", "index": "DI", "pct_index": 100.0, "rate": 1.0, "issue_size": 1.0},
                {"issue_date": None, "index": "DI"}]
        r = {x["period"]: x for x in C.issuance(recs, today)["rows"]}
        self.assertNotIn("2010", r)
        y = r["2026"]
        self.assertEqual(y["n"], 3)
        self.assertTrue(y["ytd"])
        self.assertAlmostEqual(y["share_di"], 200 / 3)
        self.assertAlmostEqual(y["share_di_vol"], 40.0)
        self.assertEqual(y["di_spread_median"], 2.0)
        self.assertEqual(r["12M"]["n"], 4)
        self.assertEqual(r["2025"]["count"]["pct_di"], 1)

    def test_br_block_fixtures(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            self.assertFalse(C.br_block()["available"])

    def test_br_block_reads_stored_history(self):
        debentures._db()
        conn = store.db()
        conn.execute("DELETE FROM anbima_deb")
        for d, rate in (("2026-10-29", 1.0), ("2026-10-30", 1.2)):
            conn.execute("INSERT INTO anbima_deb (code, date, name, index_label, rate, duration, source, ingested_at) "
                         "VALUES (?,?,?,?,?,?,?,?)", ("XPTO11", d, "XPTO SA", "DI + 1%", rate, 300.0, "ANBIMA", "x"))
        conn.commit()
        with mock.patch.object(config, "BRAPI_TOKEN", None), \
                mock.patch.object(config, "MODE", "live"), mock.patch.object(debentures, "anbima_days", return_value=({}, [])), \
                mock.patch.object(C, "_td_ntnb", return_value=({}, None)), \
                mock.patch.object(debentures, "snd", side_effect=LookupError("offline")):
            b = C.br_block()
        self.assertTrue(b["available"])
        self.assertEqual(b["date"], "2026-10-30")
        self.assertEqual([h["di_plus"]["median"] for h in b["history"]], [1.0, 1.2])
        self.assertEqual(b["widest"][0]["cmd"], "DEB XPTO11")
        self.assertIsNone(b["issuance"])
        self.assertTrue(any("SND" in e for e in b["errors"]))


def fake_fred(values: dict):
    def series(sid, years=5):
        return {"obs": [{"date": d, "value": v} for d, v in values.get(sid, [])], "ingested_at": "2026-10-31T00:00:00+00:00",
                "stale": False, "error": None}
    return series


class HandlerTest(unittest.TestCase):
    def test_us_block_bp_and_derived(self):
        vals = {sid: daily(40, f=lambda i: 3.0 + i / 100) for sid, *_ in C.US_OAS + C.US_LONG}
        vals["BAMLC0A0CM"] = daily(40, f=lambda i: 1.0)
        with mock.patch.object(C.fred, "series", side_effect=fake_fred(vals)):
            us = C.us_block(3)
        rows = {r["id"]: r for r in us["rows"]}
        self.assertAlmostEqual(rows["BAMLH0A0HYM2"]["last"], 339.0)      # % → bp
        self.assertAlmostEqual(rows["HY-IG"]["last"], 239.0)
        self.assertEqual(rows["BAMLH0A0HYM2"]["cmd"], "SERIES FRED:BAMLH0A0HYM2")
        self.assertEqual(len(us["history"]["HY-IG"]), 40)
        self.assertEqual(us["ice_first"], "2024-01-01")

    def test_h_credit_years_validation(self):
        with self.assertRaises(ValueError):
            C.h_credit({"years": "x"})

    def test_yield_spreads(self):
        vals = {"T10Y2Y": daily(10, f=lambda i: 0.30 + i / 100), "DFII10": daily(10, f=lambda i: 2.0)}
        hist = [{"date": "2026-10-29", "rates": [14.0, 14.1, 14.2, 13.9, 13.8, 13.7, 13.9], "n": 9},
                {"date": "2026-10-30", "rates": [14.0, 14.1, 14.0, 13.8, 13.7, 13.5, None], "n": 9}]
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(C.fred, "series", side_effect=fake_fred(vals)), \
                mock.patch("personalbb_worker.curveanalytics._stored_di_bars", return_value=[]), \
                mock.patch("personalbb_worker.curveanalytics.history", return_value=hist), \
                mock.patch.object(K, "date") as d:
            d.today.return_value = date(2026, 10, 31)
            d.fromisoformat = date.fromisoformat
            r = K.yield_spreads(10)
        rows = {x["id"]: x for x in r["rows"]}
        self.assertAlmostEqual(rows["T10Y2Y"]["last"], 39.0)              # % → bp
        self.assertEqual(rows["DFII10"]["unit"], "%")
        self.assertIsNone(rows["T10YIE"]["last"])                         # no data → blank, not invented
        self.assertAlmostEqual(rows["DI1Y5Y"]["last"], -50.0)             # 5A − 1A = 13.5 − 14.0
        self.assertEqual(rows["DI2Y10Y"]["n"], 1)                         # 10A missing on the last session
        self.assertEqual(rows["DI1Y5Y"]["cmd"], "CURVE BR")

    def test_di_spread_points(self):
        hist = [{"date": "2026-10-30", "rates": [None, None, 14.0, 13.8, None, 13.5, 13.0]}]
        self.assertEqual(K.di_spread_points(hist, "1A", "5A"), [("2026-10-30", -50.0)])
        self.assertAlmostEqual(K.di_spread_points(hist, "2A", "10A")[0][1], -80.0)


if __name__ == "__main__":
    unittest.main()
