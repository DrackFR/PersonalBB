"""Tests for personalbb_worker.estimates (stdlib unittest only).

Actuals are inserted straight into fundamental_fact under a fake CVM code, so
nothing is downloaded. The DEMO3 test uses the offline fixtures.
"""

from _isolation import TMP as _TMP  # noqa: F401  (must precede package import)

import re  # noqa: E402
import unittest  # noqa: E402
from datetime import date, timedelta  # noqa: E402

from personalbb_worker import estimates, fixtures, store  # noqa: E402

CD = "999001"
TK = "TEST3"
TODAY = date.today()
Y = TODAY.year - 2  # all dates used below (up to Y+1) are safely in the past
FY = TODAY.year - 1  # fixture (DEMO3) fiscal year


def _clear():
    conn = estimates._db()
    conn.execute("DELETE FROM estimate")
    conn.execute("DELETE FROM fundamental_fact WHERE cd_cvm=?", (CD,))
    conn.execute("DELETE FROM security WHERE ticker=?", (TK,))
    conn.execute("INSERT INTO security(id, ticker, name, cd_cvm, source, ingested_at) VALUES (?,?,?,?,?,?)",
                 (f"BR:{TK}", TK, "Teste S.A.", CD, "test", "2024-01-01T00:00:00Z"))
    conn.commit()


def _fact(doc, stmt, dt_refer, code, value, ini, fim, available_at, versao=1, escala="MIL", label="x"):
    conn = store.db()
    conn.execute(
        "INSERT INTO fundamental_fact VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (CD, doc, stmt, dt_refer, versao, "ÚLTIMO", ini, fim, code, label, value, escala, "REAL",
         available_at, f"CVM {doc}", "2024-01-01T00:00:00Z"))
    conn.commit()


def _add(metric="receita", period=str(Y), value=100.0, as_of=None, source="manual", **kw):
    return estimates.add({"ticker": TK, "metric": metric, "period": period, "value": value,
                          "as_of": as_of or f"{Y}-06-01", "source": source, **kw})["id"]


def _row(rows, metric, period, source="manual"):
    hit = [r for r in rows if (r["metric"], r["period"], r["source"]) == (metric, period, source)]
    assert len(hit) == 1, hit
    return hit[0]


class ChainTest(unittest.TestCase):
    def setUp(self):
        _clear()

    def test_add_revise_remove_chain(self):
        a = _add(value=100.0)
        b = estimates.revise(a, 110.0, f"{Y}-07-01", "guidance up")["id"]
        cur = estimates.current(TK)
        self.assertEqual(len(cur), 1)
        self.assertEqual(cur[0]["id"], b)
        self.assertEqual(cur[0]["value"], 110.0)
        self.assertEqual(cur[0]["prev_value"], 100.0)
        self.assertEqual(cur[0]["revisions"], 1)
        # the original row is untouched (append-only)
        self.assertEqual(store.one("SELECT value FROM estimate WHERE id=?", (a,))["value"], 100.0)
        # revising a superseded row is refused; only the head can move
        with self.assertRaises(ValueError):
            estimates.revise(a, 120.0)
        tomb = estimates.remove(b)["id"]
        self.assertEqual(estimates.current(TK), [])
        row = store.one("SELECT * FROM estimate WHERE id=?", (tomb,))
        self.assertEqual((row["deleted"], row["supersedes_id"]), (1, b))
        hist = estimates.history(TK, "receita", str(Y))
        self.assertEqual([h["id"] for h in hist], [a, b, tomb])
        self.assertTrue(all(h["chain"] == a for h in hist))
        with self.assertRaises(ValueError):
            estimates.remove(b)
        with self.assertRaises(ValueError):
            estimates.revise(tomb, 1.0)

    def test_revision_cannot_predate_previous(self):
        a = _add(as_of=f"{Y}-06-01")
        with self.assertRaises(ValueError):
            estimates.revise(a, 1.0, f"{Y}-05-01")

    def test_current_picks_latest_per_source(self):
        _add(value=100.0, as_of=f"{Y}-03-01")
        _add(value=105.0, as_of=f"{Y}-05-01")  # independent re-entry, later as_of wins
        _add(value=90.0, as_of=f"{Y}-04-01", source="Corretora X")
        _add(metric="ebit", value=20.0)
        cur = estimates.current(TK)
        self.assertEqual(len(cur), 3)
        self.assertEqual(_row(cur, "receita", str(Y))["value"], 105.0)
        self.assertEqual(_row(cur, "receita", str(Y), "Corretora X")["value"], 90.0)
        self.assertEqual(_row(cur, "ebit", str(Y))["value"], 20.0)

    def test_validation(self):
        bad = [
            {"metric": "ebitdaa"},
            {"period": "26"}, {"period": "2026Q5"}, {"period": "2026-Q1"}, {"period": "1800"},
            {"value": "abc"}, {"value": float("nan")}, {"value": float("inf")}, {"value": None},
            {"ticker": ""}, {"ticker": "   "},
            {"as_of": "01/02/2026"}, {"as_of": (TODAY + timedelta(days=2)).isoformat()},
        ]
        for patch in bad:
            body = {"ticker": TK, "metric": "receita", "period": "2026", "value": 1.0, **patch}
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                estimates.add(body)
        # normalisation: lowercase quarter and metric case
        i = estimates.add({"ticker": "test3", "metric": "LPA", "period": "2026q3", "value": "1.5"})["id"]
        row = store.one("SELECT * FROM estimate WHERE id=?", (i,))
        self.assertEqual((row["ticker"], row["metric"], row["period"], row["as_of"], row["source"]),
                         (TK, "lpa", "2026Q3", TODAY.isoformat(), "manual"))


class SurpriseTest(unittest.TestCase):
    def setUp(self):
        _clear()
        avail = f"{Y + 1}-03-10T18:00:00"
        ye = f"{Y}-12-31"
        _fact("DFP", "DRE", ye, "3.01", 1_000_000, f"{Y}-01-01", ye, avail)            # MIL -> R$ 1 bi
        _fact("DFP", "DRE", ye, "3.05", 200_000, f"{Y}-01-01", ye, avail)
        _fact("DFP", "DRE", ye, "3.11", 150_000, f"{Y}-01-01", ye, avail)
        _fact("DFP", "DRE", ye, "3.99.01.01", 1.25, f"{Y}-01-01", ye, avail, label="ON")  # per share, no scaling
        _fact("DFP", "BPP", ye, "2.01.04", 300_000, None, ye, avail)
        _fact("DFP", "BPP", ye, "2.02.01", 500_000, None, ye, avail)
        _fact("DFP", "BPA", ye, "1.01.01", 100_000, None, ye, avail)
        _fact("DFP", "BPA", ye, "1.01.02", 50_000, None, ye, avail)
        # restated DFP (v2), filed later: the surprise uses the first-filed value
        _fact("DFP", "DRE", ye, "3.01", 990_000, f"{Y}-01-01", ye, f"{Y + 1}-05-01", versao=2)
        # ITRs in unit scale, each with only ONE of the 3-month / year-to-date columns (as in
        # databases loaded before the dt_ini key fix, or filings that omit one); both shapes must work.
        _fact("ITR", "DRE", f"{Y}-03-31", "3.01", 200_000_000, f"{Y}-01-01", f"{Y}-03-31", f"{Y}-05-10", escala="UNIDADE")
        _fact("ITR", "DRE", f"{Y}-06-30", "3.01", 480_000_000, f"{Y}-01-01", f"{Y}-06-30", f"{Y}-08-10", escala="UNIDADE")
        _fact("ITR", "DRE", f"{Y}-09-30", "3.01", 260_000_000, f"{Y}-07-01", f"{Y}-09-30", f"{Y}-11-05", escala="UNIDADE")

    def test_annual_scale_and_point_in_time(self):
        early = _add(value=900_000_000, as_of=f"{Y}-06-01")
        estimates.revise(early, 950_000_000, f"{Y + 1}-02-01")
        # entered after publication: must NOT be used
        estimates.add({"ticker": TK, "metric": "receita", "period": str(Y), "value": 1e9, "source": "manual",
                       "as_of": f"{Y + 1}-03-10"})
        s = _row(estimates.surprise(TK), "receita", str(Y))
        self.assertEqual(s["actual"], 1_000_000_000.0)          # MIL scaled to R$
        self.assertEqual(s["restated_value"], 990_000_000.0)
        self.assertEqual(s["estimate"], 950_000_000)
        self.assertEqual(s["estimate_as_of"], f"{Y + 1}-02-01")
        self.assertAlmostEqual(s["surprise_abs"], 50_000_000)
        self.assertAlmostEqual(s["surprise_pct"], 50 / 950)

    def test_only_post_publication_estimate_gives_no_surprise(self):
        _add(metric="ebit", value=1.0, as_of=f"{Y + 1}-04-01")
        s = _row(estimates.surprise(TK), "ebit", str(Y))
        self.assertEqual(s["actual"], 200_000_000.0)
        self.assertIsNone(s["estimate"])
        self.assertIsNone(s["surprise_abs"])
        self.assertTrue(s["reason"])

    def test_removed_chain_is_ignored(self):
        a = _add(metric="lucro_liq", value=100e6)
        estimates.remove(a)
        s = _row(estimates.surprise(TK), "lucro_liq", str(Y))
        self.assertIsNone(s["estimate"])

    def test_lpa_unscaled_and_net_debt(self):
        _add(metric="lpa", value=1.0)
        _add(metric="div_liq", value=600e6)
        rows = estimates.surprise(TK)
        lpa = _row(rows, "lpa", str(Y))
        self.assertEqual(lpa["actual"], 1.25)
        self.assertAlmostEqual(lpa["surprise_pct"], 0.25)
        self.assertEqual(_row(rows, "div_liq", str(Y))["actual"], 650_000_000.0)

    def test_quarter_vs_annual(self):
        _add(period=f"{Y}Q3", value=250e6, as_of=f"{Y}-10-01")
        _add(period=f"{Y}Q4", value=250e6, as_of=f"{Y}-12-01")
        _add(period=f"{Y}Q2", value=300e6, as_of=f"{Y}-07-01")
        _add(period=f"{Y}Q1", metric="ebit", value=1.0)  # no ITR ebit loaded -> no surprise row
        _add(value=1e9)
        rows = estimates.surprise(TK)
        q3 = _row(rows, "receita", f"{Y}Q3")
        self.assertEqual(q3["actual"], 260_000_000.0)          # 3-month column, UNIDADE not scaled
        self.assertEqual(q3["doc"], "ITR")
        self.assertFalse(q3["derived"])
        self.assertAlmostEqual(q3["surprise_abs"], 10e6)
        q2 = _row(rows, "receita", f"{Y}Q2")                    # 6M YTD - Q1
        self.assertTrue(q2["derived"])
        self.assertEqual(q2["actual"], 280_000_000.0)
        self.assertEqual(q2["available_at"], f"{Y}-08-10")
        q4 = _row(rows, "receita", f"{Y}Q4")                    # DFP annual - (6M YTD + Q3)
        self.assertTrue(q4["derived"])
        self.assertEqual(q4["actual"], 1_000_000_000.0 - 740_000_000.0)
        self.assertEqual(q4["available_at"], f"{Y + 1}-03-10T18:00:00")
        self.assertEqual(_row(rows, "receita", str(Y))["actual"], 1_000_000_000.0)
        self.assertFalse([r for r in rows if r["metric"] == "ebit" and "Q" in r["period"]])

    def test_quarter_point_in_time_uses_quarter_release(self):
        # as_of after the Q3 ITR release but before the DFP: valid for the annual, not for Q3
        _add(period=f"{Y}Q3", value=250e6, as_of=f"{Y}-11-20")
        _add(value=1e9, as_of=f"{Y}-11-20")
        rows = estimates.surprise(TK)
        self.assertIsNone(_row(rows, "receita", f"{Y}Q3")["estimate"])
        self.assertEqual(_row(rows, "receita", str(Y))["estimate"], 1e9)

    def test_unavailable_metric_and_unreported_period(self):
        _add(metric="ebitda", value=1.0)
        _add(period=str(TODAY.year + 1), value=1.0)
        self.assertEqual(estimates.surprise(TK), [])


class RoutesTest(unittest.TestCase):
    def setUp(self):
        _clear()

    def _route(self, routes, path):
        for pattern, fn in routes:
            m = re.match(pattern, path)
            if m:
                return fn, m.groups()
        raise AssertionError(f"no route {path}")

    def test_routes_and_fixture_ticker(self):
        fn, g = self._route(estimates.ROUTES_POST, "/api/estimates")
        i = fn({"ticker": fixtures.TICKER, "metric": "receita", "period": str(FY), "value": 120e6,
                "as_of": f"{FY}-06-01"}, *g)["id"]
        fn, g = self._route(estimates.ROUTES_POST, f"/api/estimates/{i}/revise")
        j = fn({"value": 124e6, "as_of": f"{FY}-08-01"}, *g)["id"]
        fn, g = self._route(estimates.ROUTES_GET, f"/api/estimates/{fixtures.TICKER}")
        d = fn({}, *g)
        self.assertTrue(d["fixture"])
        self.assertEqual(d["current"][0]["id"], j)
        s = _row(d["surprise"], "receita", str(FY))
        self.assertEqual(s["actual"], 125_400_000.0)  # fixture DRE 3.01 in MIL
        self.assertEqual(s["estimate"], 124e6)
        fn, g = self._route(estimates.ROUTES_GET, f"/api/estimates/{fixtures.TICKER}/history")
        self.assertEqual(len(fn({"metric": "receita", "period": str(FY)}, *g)["items"]), 2)
        fn, g = self._route(estimates.ROUTES_POST, f"/api/estimates/{j}/remove")
        fn({}, *g)
        self.assertEqual(self._route(estimates.ROUTES_GET, f"/api/estimates/{fixtures.TICKER}")[0]({}, fixtures.TICKER)["current"], [])


if __name__ == "__main__":
    unittest.main()
