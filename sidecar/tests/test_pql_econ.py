from _isolation import TMP as _TMP  # noqa: F401
# pql economics: the eco universe and the eco_* / series_* items, answered by the worker's real /api/xl handlers
# (SURP's store seeded by test_xl_econ.Seeded; CAL and the series mocked). No network.

import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

LIB = Path(__file__).resolve().parents[1] / "src" / "personalbb_worker" / "pbq" / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

import pql  # noqa: E402
from pql import catalog, model  # noqa: E402

from personalbb_worker import app, xl, xl_econ  # noqa: E402
from test_pql import FakeTransport  # noqa: E402
from test_xl_econ import SEC, TODAY, Seeded, monthly  # noqa: E402

ROUTES = {"/api/xl/bdp": xl.h_bdp, "/api/xl/bdh": xl.h_bdh, "/api/xl/bds": xl.h_bds}


def worker(path, q):
    try:
        return ROUTES[path](q)
    except (LookupError, ValueError) as e:  # what app.py answers with HTTP 400
        raise pql.PQLError(f"HTTP 400 on {path}: {e}", 400, path, {"error": str(e)}) from None


def svc():
    return pql.Service(transport=FakeTransport(worker), max_workers=2)


class CatalogueTest(unittest.TestCase):
    def test_items_and_universe(self):
        items = catalog.items()
        eco = {n for n, i in items.items() if i["category"] == "economics"}
        self.assertEqual({items[n]["source"]["point"]["field"] for n in eco}, set(xl_econ.FIELDS))
        self.assertEqual({n for n in eco if items[n].get("history")},
                         {"eco_survey", "eco_actual", "eco_prior", "eco_revised", "eco_surprise", "eco_surprise_z"})
        meta = {n: i["source"]["point"]["field"] for n, i in items.items() if i["category"] == "series_meta"}
        self.assertEqual(meta, {"series_title": "NAME", "series_source": "SERIES_SOURCE", "series_unit": "UNIT",
                                "series_frequency": "SERIES_FREQ", "series_seasonal_adj": "SERIES_SA",
                                "series_last_date": "PX_DATE", "series_last_update": "SERIES_LAST_UPDATE",
                                "series_fetched_at": "SERIES_FETCHED_AT", "series_next_release": "SERIES_NEXT_RELEASE"})
        self.assertIn("eco", catalog.universes())
        self.assertIn("eco", dir(svc().univ))
        hits = {h["name"] for h in pql.search("surpresa")}
        self.assertTrue({"eco_surprise", "eco_surprise_z"} <= hits)
        self.assertIn("series_seasonal_adj", {h["name"] for h in pql.search("seasonal adjustment")})
        self.assertIn("Kind: point (accepts dates= for a history)", catalog.help_text("eco_surprise"))

    def test_universe_forms(self):
        pq = svc()
        u = pq.univ.eco(["br:ipca", "ECO:US:CPI"])
        self.assertEqual((u.ids, repr(u)), (["ECO:BR:IPCA", "ECO:US:CPI"], "eco(['ECO:BR:IPCA', 'ECO:US:CPI'])"))
        self.assertEqual(pq.univ.eco("BR:IPCA, US:CPI").ids, u.ids)
        r = pq.univ.eco("br", relevance=3)
        self.assertEqual((repr(r), r.query), ("eco('BR', relevance=3)",
                                              {"sec": "ECO:BR", "fld": "ECO_INDICATORS", "fmt": "json", "relevance": 3}))
        self.assertEqual(pq.univ.eco().query["sec"], "ECO:ALL")
        for bad in (lambda: pq.univ.eco(["IPCA"]), lambda: pq.univ.eco("BR", relevance=5)):
            with self.assertRaises(pql.QueryError):
                bad()
        req = pq.parse("get(eco_actual, eco_surprise) for(eco('US', relevance=2))")
        self.assertIsInstance(req.universe, model.RouteUniverse)
        self.assertEqual(req.universe.query["sec"], "ECO:US")
        again = pq.parse(f"get(eco_actual) for({pq.univ.eco(['BR:IPCA'])!r})")
        self.assertEqual(again.universe.ids, ["ECO:BR:IPCA"])


class RequestsTest(Seeded):
    def test_point_items_through_the_worker(self):
        pq, d = svc(), svc().data
        with mock.patch.object(xl_econ, "calendar", side_effect=AssertionError("the store answers")):
            res = pq.execute(pql.Request(pq.univ.eco([SEC]), {
                "date": d.eco_release_date(), "survey": d.eco_survey(), "actual": d.eco_actual(), "s": d.eco_surprise(),
                "z": d.eco_surprise_z(), "name": d.eco_name(lang="en"), "next": d.eco_next_date(), "ns": d.eco_next_survey(),
                "old": d.eco_actual(asof=self.days[10].isoformat())}))
        row = {k: res[k].rows()[0][k] for k in ("date", "survey", "actual", "s", "z", "name", "next", "ns", "old")}
        self.assertEqual((row["date"], row["name"], row["next"]), (self.days[-1].isoformat(), "XL test", self.next_day.isoformat()))
        self.assertAlmostEqual(row["survey"], 0.41)
        self.assertAlmostEqual(row["actual"], 0.46)
        self.assertAlmostEqual(row["s"], 0.05)
        self.assertAlmostEqual(row["ns"], 0.47)
        self.assertAlmostEqual(row["old"], 0.37)
        self.assertGreater(row["z"], 0)
        self.assertEqual(res.errors, {})
        # the fields that share a query travel together: plain, lang=en and asof=… are three calls
        self.assertEqual(len([c for c in pq.transport.calls if c[0] == "/api/xl/bdp"]), 3)

    def test_history_and_universe_by_country(self):
        pq = svc()
        with mock.patch.object(xl_econ, "calendar", side_effect=AssertionError("the store answers")):
            res = pq.execute("get(s=eco_surprise(dates=range(-100d, 0d)), a=eco_actual(dates=range(-100d, 0d))) for(eco(['BR:XLT']))")
            self.assertEqual([r["DATE"] for r in res["s"].rows()], [x.isoformat() for x in self.days[-3:]])
            self.assertAlmostEqual(res["a"].rows()[-1]["a"], 0.46)
            self.assertEqual(len([c for c in pq.transport.calls if c[0] == "/api/xl/bdh"]), 1)
            listed = pq.execute("get(eco_relevance) for(eco('BR', relevance=3))")
        self.assertIn(SEC, listed.ids)
        self.assertIn("ECO:BR:IPCA", listed.ids)
        self.assertNotIn("ECO:BR:PMS", listed.ids)  # relevance 2
        self.assertEqual(next(r for r in listed[0].rows() if r["ID"] == SEC)["eco_relevance"], 3)

    def test_unknown_indicator_is_a_per_id_error(self):
        pq = svc()
        with mock.patch.object(xl_econ, "calendar", return_value={"events": []}):
            res = pq.execute(pql.Request(pq.univ.eco([SEC, "BR:NADA"]), [pq.data.eco_actual()]))
        self.assertEqual([r["eco_actual"] is None for r in res[0].rows()], [False, True])
        self.assertIn("ECO:BR:NADA", res[0].errors)

    def test_series_metadata(self):
        pq, d = svc(), svc().data
        nxt = TODAY + timedelta(days=6)
        cal = {"events": [{"id": "x", "key": "IPCA", "country": "BR", "date": nxt.isoformat(), "at": None, "kind": "release",
                           "title": ["IPCA", "IPCA"], "importance": 3}]}
        with mock.patch.object(app, "_series", return_value=monthly()), mock.patch.object(xl_econ, "calendar", return_value=cal):
            res = pq.execute(pql.Request(pq.univ.series(["SGS:433"]), [
                d.series_title(), d.series_source(), d.series_unit(), d.series_frequency(), d.series_seasonal_adj(),
                d.series_last_date(), d.series_last_update(), d.series_next_release()]))
        got = {r.name: r.rows()[0][r.name] for r in res}
        self.assertEqual(got, {"series_title": "IPCA mensal", "series_source": "BCB SGS", "series_unit": "% a.m.",
                               "series_frequency": "M", "series_seasonal_adj": None, "series_last_date": "2026-08-01",
                               "series_last_update": None, "series_next_release": nxt.isoformat()})
        self.assertEqual(len(pq.transport.calls), 1)  # eight fields, one BDP call


if __name__ == "__main__":
    unittest.main()
