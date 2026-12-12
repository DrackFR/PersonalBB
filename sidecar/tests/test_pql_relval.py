import _isolation  # noqa: F401  (must come first: pins state/data dirs to a temp folder)

"""pql.relval (z-scores, sector aggregates, weighted z, days outside a band) and the valuation-history catalogue items
(/api/chart/hist with fld and tenor). No network: a fake transport answers like the worker."""

import math
import sys
import threading
import unittest
from datetime import date, timedelta
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / "src" / "personalbb_worker" / "pbq" / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

import pql  # noqa: E402
from pql import catalog, relval  # noqa: E402

TODAY = date(2026, 12, 2)


def days(n, start="2026-01-01"):
    d0 = date.fromisoformat(start)
    return [(d0 + timedelta(days=i)).isoformat() for i in range(n)]


class SeriesTest(unittest.TestCase):
    def test_series_accepts_pairs_dicts_and_drops_empties(self):
        self.assertEqual(relval.series([("2026-01-02", 2), ("2026-01-01", "1"), ("2026-01-03", None),
                                        ("2026-01-04", float("nan"))]),
                         [("2026-01-01", 1.0), ("2026-01-02", 2.0)])
        self.assertEqual(relval.series({"2026-01-02T00:00:00": 5}), [("2026-01-02", 5.0)])
        self.assertEqual(relval.series(None), [])

    def test_align_and_ratio_forward_fill_with_gap_limit(self):
        a = [("2026-01-01", 10), ("2026-01-02", 12), ("2026-01-20", 14)]
        b = [("2026-01-01", 5), ("2026-01-05", 0)]
        self.assertEqual(relval.align(a, b), [("2026-01-01", 10.0, 5.0), ("2026-01-02", 12.0, 5.0)])
        self.assertEqual(relval.ratio(a, b), [("2026-01-01", 2.0), ("2026-01-02", 2.4)])
        self.assertEqual(len(relval.align(a, b, max_gap=None)), 3)  # 01-20 picks b = 0 …
        self.assertEqual(len(relval.ratio(a, b, max_gap=None)), 2)  # … which ratio leaves out

    def test_stats_and_zscore(self):
        st = relval.stats([1, 2, 3, 4, 10])
        self.assertAlmostEqual(st["mean"], 4.0)
        self.assertAlmostEqual(st["std"], math.sqrt(sum((x - 4) ** 2 for x in [1, 2, 3, 4, 10]) / 4))
        self.assertAlmostEqual(st["z"], 6 / st["std"])
        self.assertEqual(st["pct"], 100.0)
        self.assertIsNone(relval.stats([])["z"])
        pts = list(zip(days(30), [10.0] * 29 + [13.0]))
        z = relval.zscore(pts, window=30)
        self.assertGreater(z["z"], 4)
        self.assertEqual((z["start"], z["date"], z["n"]), (days(30)[0], days(30)[-1], 30))
        self.assertIsNone(relval.zscore(pts, window=10)["z"])  # fewer than min_obs
        self.assertIsNotNone(relval.zscore(pts, window=10, min_obs=5)["z"])
        early = relval.zscore(pts, window=30, end=days(30)[-2])
        self.assertIsNone(early["z"])  # 29 equal values: std 0
        self.assertEqual(early["date"], days(30)[-2])

    def test_rolling_z_matches_a_direct_computation(self):
        vals = [10, 11, 9, 12, 13, 12, 14, 15, 13, 16, 18, 17]
        pts = list(zip(days(len(vals)), vals))
        got = dict(relval.rolling_z(pts, 5, min_obs=3))
        for i in range(2, len(vals)):
            w = vals[max(0, i - 4): i + 1]
            st = relval.stats(w)
            self.assertAlmostEqual(got[days(len(vals))[i]], st["z"], places=9)
        self.assertNotIn(days(len(vals))[1], got)

    def test_bands(self):
        pts = list(zip(days(10), [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]))
        b = relval.bands(pts, 5)
        self.assertEqual(b[0]["date"], days(10)[4])
        last = b[-1]
        self.assertAlmostEqual(last["mean"], 8.0)
        self.assertAlmostEqual(last["up2"] - last["mean"], 2 * last["std"])
        self.assertAlmostEqual(last["mean"] - last["dn1"], last["std"])

    def test_days_outside_counts_and_streak(self):
        vals = [10.0] * 20 + [10.5, 9.5] * 5 + [14, 15, 16]
        pts = list(zip(days(len(vals)), vals))
        out = relval.days_outside(pts, window=len(vals), k=1.5)
        self.assertEqual((out["side"], out["streak"]), (1, 3))
        self.assertEqual(out["days"], 3)
        self.assertTrue(out["lower"] < 10 < out["upper"])
        flat = relval.days_outside(list(zip(days(5), [1.0] * 5)), k=1)
        self.assertEqual((flat["days"], flat["streak"], flat["side"]), (0, 0, 0))

    def test_weighted_z_rescales_missing_components(self):
        self.assertAlmostEqual(relval.weighted_z({"own": 1.0, "sec": -2.0, "idx": 3.0}, {"own": 1, "sec": 1, "idx": 2}),
                               (1 - 2 + 6) / 4)
        self.assertAlmostEqual(relval.weighted_z({"own": 1.0, "sec": None, "idx": 3.0}, {"own": 1, "sec": 5, "idx": 1}), 2.0)
        self.assertAlmostEqual(relval.weighted_z({"own": 1.0, "sec": 9.0}, {"own": 1, "sec": 0}), 1.0)
        self.assertIsNone(relval.weighted_z({"own": None}, {"own": 1}))

    def test_cap_weighted_is_the_multiple_of_the_sum(self):
        # A: cap 100, P/E 10 (earnings 10); B: cap 300, P/E 30 (earnings 10) -> aggregate 400 / 20 = 20
        d = days(3)
        pe = {"A": [(d[0], 10), (d[1], 10), (d[2], -5)], "B": [(d[0], 30), (d[2], 30)]}
        cap = {"A": [(d[0], 100), (d[1], 100), (d[2], 100)], "B": [(d[0], 300), (d[1], 300), (d[2], 300)]}
        agg = relval.cap_weighted(pe, cap, detail=True)
        self.assertEqual(agg[0], (d[0], 20.0, 2))
        self.assertEqual(agg[1], (d[1], 20.0, 2))  # B forward-filled
        self.assertEqual(agg[2], (d[2], 30.0, 1))  # negative P/E of A left out
        self.assertEqual(relval.cap_weighted(pe, cap, min_members=2), [(d[0], 20.0), (d[1], 20.0)])
        self.assertEqual(relval.cap_weighted({"A": pe["A"]}, {}), [])

    def test_pandas_series_input(self):
        try:
            import pandas as pd
        except ImportError:
            self.skipTest("pandas not importable")
        s = pd.Series([1.0, 2.0, None], index=pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-03"]))
        self.assertEqual(relval.series(s), [("2026-01-01", 1.0), ("2026-01-02", 2.0)])


# ------------------------------------------------------------------ catalogue items on /api/chart/hist

class FakeTransport:
    def __init__(self, handler):
        self.handler, self.calls, self.timeout = handler, [], 5
        self._lock = threading.Lock()

    def get(self, path, query=None, timeout=None):
        with self._lock:
            self.calls.append((path, dict(query or {})))
        return self.handler(path, dict(query or {}))


HIST = {
    ("AAA3", "BE051"): [("2026-11-26", 8.0), ("2026-11-27", 8.2), ("2026-11-30", 8.4)],
    ("AAA3", "BEST_EV_TO_EBITDA"): [("2026-11-27", 5.0), ("2026-11-30", 5.1)],
    ("AAA3", "CUR_MKT_CAP"): [("2026-11-27", 2e10), ("2026-11-30", 2.1e10)],
    ("IBOV", "PE_RATIO"): [("2026-11-27", 9.0), ("2026-11-30", 9.1)],
}


def worker(path, q):
    if path.startswith("/api/chart/hist/"):
        sid, fld = path.rsplit("/", 1)[1], q.get("fld")
        pts = HIST.get((sid, fld))
        if pts is None:
            raise pql.PQLError(f"HTTP 404 on {path}: sem dados", 404, path, {"error": "sem dados"})
        start = q.get("start") or "0000"
        out = {"points": [{"date": d, "value": v} for d, v in pts if d >= start], "source": "brapi Pro + modelo",
               "pit": True, "tenor": q.get("tenor") or None}
        if fld in ("BE051", "BEST_EV_TO_EBITDA"):
            out["method"] = "modelo implícito"
        return out
    raise pql.PQLError(f"HTTP 404 on {path}: rota desconhecida", 404, path, {"error": "rota desconhecida"})


class ValuationItemsTest(unittest.TestCase):
    def svc(self):
        t = FakeTransport(worker)
        return pql.Service(transport=t, max_workers=2), t

    def test_items_exist_with_tenor_and_history(self):
        items = catalog.items()
        for name, fld, fwd in (("pe_fwd", "BE051", True), ("ps_fwd", "BE055", True),
                               ("ev_ebitda_fwd", "BEST_EV_TO_EBITDA", True), ("pb_fwd", "BEST_PX_BPS", True),
                               ("eps_fwd", "BE008", True), ("pe_ttm", "PE_RATIO", False), ("pb_mrq", "PX_TO_BOOK_RATIO", False),
                               ("ps_ttm", "PX_TO_SALES_RATIO", False), ("ev_ebitda_ttm", "EV_TO_T12M_EBITDA", False),
                               ("mkt_cap_daily", "CUR_MKT_CAP", False)):
            with self.subTest(name):
                e = items[name]
                self.assertEqual(e["source"]["history"]["query"]["fld"], fld)
                self.assertEqual(e["source"]["point"]["path"], "/api/chart/hist/{id}")
                self.assertEqual("tenor" in {p["name"] for p in e["params"]}, fwd)

    def test_point_is_the_latest_value_and_tenor_is_sent(self):
        pq, t = self.svc()
        res = pq.execute(pql.Request(["AAA3"], {"pe": pq.data.pe_fwd(tenor="2FY")}), TODAY)
        self.assertEqual(res["pe"].rows(), [{"ID": "AAA3", "pe": 8.4}])
        path, q = t.calls[0]
        self.assertEqual(path, "/api/chart/hist/AAA3")
        self.assertEqual((q["fld"], q["tenor"]), ("BE051", "2FY"))
        meta = res["pe"].meta
        self.assertEqual(meta.get("method"), "modelo implícito")
        self.assertTrue(meta.get("pit"))

    def test_history_with_start_and_window(self):
        pq, t = self.svc()
        res = pq.execute(pql.Request(["AAA3", "IBOV"], {
            "ev": pq.data.ev_ebitda_fwd(dates=pq.func.range("-5d", "0d")),
            "pe": pq.data.pe_ttm(dates=pq.func.range("-5d", "0d")),
        }), TODAY)
        ev = res["ev"].rows()
        self.assertEqual([(r["ID"], r["DATE"], r["ev"]) for r in ev], [("AAA3", "2026-11-27", 5.0), ("AAA3", "2026-11-30", 5.1)])
        self.assertIn("IBOV", res["ev"].errors)
        self.assertEqual([r["pe"] for r in res["pe"].rows() if r["ID"] == "IBOV"], [9.0, 9.1])
        starts = {q.get("start") for p, q in t.calls}
        self.assertEqual(starts, {"2026-11-27"})
        self.assertTrue(all(q.get("tenor") == "1BF" for p, q in t.calls if q["fld"] == "BEST_EV_TO_EBITDA"))

    def test_text_query(self):
        pq, _ = self.svc()
        res = pq.execute("get(pe_fwd, mkt_cap_daily) for(['AAA3'])", TODAY)
        self.assertEqual(res[0].rows(), [{"ID": "AAA3", "pe_fwd": 8.4}])
        self.assertEqual(res[1].rows(), [{"ID": "AAA3", "mkt_cap_daily": 2.1e10}])


if __name__ == "__main__":
    unittest.main()
