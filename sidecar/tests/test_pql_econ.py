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

from personalbb_worker import ai_exposure, app, config, xl, xl_econ, xl_econ_datasets  # noqa: E402
from test_pql import FakeTransport  # noqa: E402
from test_xl_econ import SEC, TODAY, Seeded, monthly  # noqa: E402

def worker(path, q):
    try:
        handler, args = app._match("GET", app.ROUTES_GET, path)
        return handler(q, *args)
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
            listed = pq.execute("get(eco_relevance) for(eco('BR', relevance=4))")
        self.assertIn(SEC, listed.ids)
        self.assertIn("ECO:BR:IPCA", listed.ids)
        self.assertNotIn("ECO:BR:PMS", listed.ids)  # relevance 3
        self.assertEqual(next(r for r in listed[0].rows() if r["ID"] == SEC)["eco_relevance"], 4)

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


class DatasetTest(unittest.TestCase):
    def bds(self, field, **q):
        out = xl.h_bds({"fld": field, "fmt": "json", **q})
        return out, [dict(zip(out["columns"], r)) for r in out["rows"]]

    def test_catalogue_and_base_routes(self):
        pq = svc()
        found = {h["name"] for h in pql.search("estatísticas mundiais")}
        self.assertIn("eco_wes_table", found)
        fields = xl.h_flds({"fmt": "json", "q": "eco_wes"})["items"]
        self.assertIn("ECO_WES_TABLE", {f["id"] for f in fields if f["bds"]})
        for field, item in xl_econ_datasets.datasets().items():
            path = item["source"]["point"]["path"]
            with self.subTest(field=field):
                hit = app._match("GET", app.ROUTES_GET, path)
                self.assertIsNotNone(hit)
                self.assertNotIn("backfill", item["source"]["point"].get("query", {}))
        req = pq.parse("get(eco_wma_datasets, eco_calendar_presets, eco_wes_tree(country='BR')) for('ECO')")
        out = pq.execute(req)
        self.assertIn("BR.IPCA", {r["id"] for r in out[0].rows()[0]["eco_wma_datasets"]["datasets"]})
        self.assertIn("market_moving", {r["id"] for r in out[1].rows()[0]["eco_calendar_presets"]["presets"]})
        tree = out[2].rows()[0]["eco_wes_tree"]
        self.assertEqual(tree["country"], "BR")
        _, flat = self.bds("ECO_WES_TREE", country="BR")
        self.assertTrue(any(row.get("ticker") == "SGS:433" for row in flat))
        self.assertIn(tree["default_node"], {row["id"] for row in flat})

    def test_fixture_forecast_and_wes_in_both_clients(self):
        pq = svc()
        with mock.patch.object(config, "MODE", "fixtures"):
            out = pq.execute(pql.Request("ECO", {
                "forecast": pq.data.eco_ecfc(country="BR"),
                "wes": pq.data.eco_wes_table(country="US", start="2025-01", end="2025-03"),
            }))
            grid = out["forecast"].rows()[0]["forecast"]
            wes = out["wes"].rows()[0]["wes"]
            table, rows = self.bds("ECO_ECFC", country="BR")
            _, stats = self.bds("ECO_WES_TABLE", country="US", start="2025-01", end="2025-03")
        self.assertTrue(grid["fixture"] and wes["fixture"] and table["fixture"])
        self.assertTrue(rows and stats)
        self.assertEqual({r["period"] for r in rows}, {c["key"] for c in grid["columns"]})
        self.assertEqual({r["period"] for r in stats}, set(wes["periods"]))
        self.assertTrue(any(isinstance(r["value"], (int, float)) for r in rows))
        self.assertTrue(any(isinstance(r["value"], (int, float)) for r in stats))
        self.assertEqual(next(q for path, q in pq.transport.calls if path == "/api/econ/wes/table")["from"], "2025-01")

    def test_bds_values_preserve_zero_and_pass_only_declared_parameters(self):
        handler = mock.Mock(return_value={
            "status": "ok", "source": "test source", "unit": "pp", "periods": ["2026-01-01"],
            "total": {"id": "ALL", "label": ["Total", "Total"], "values": [0]},
            "nodes": [{"id": "FOOD", "label": ["Alimentos", "Food"], "values": [None], "parent": "ALL"}],
        })
        with mock.patch.object(app, "ROUTES_GET", [(r"^/api/econ/wma$", handler)]):
            out, rows = self.bds("ECO_WMA", ds="BR.IPCA", start="2026-01-01", backfill="1")
            raw = xl.h_bds({"fld": "ECO_WMA", "ds": "BR.IPCA", "hdr": "0", "view": "nodes"})
            self.assertEqual(handler.call_args_list[0].args, ({"ds": "BR.IPCA", "from": "2026-01-01"},))
        self.assertEqual(out["source"], "test source")
        self.assertEqual([(r["id"], r["value"], r["headline"]) for r in rows], [("ALL", 0, True), ("FOOD", None, False)])
        self.assertIn('["Alimentos","Food"]', raw.body.decode("utf-8"))
        with self.assertRaisesRegex(xl.XLError, "view must be one of"):
            self.bds("ECO_WMA", view="other")

    def test_pending_and_private_spend(self):
        handler = mock.Mock(return_value={"status": "loading", "retry_ms": 1500})
        with mock.patch.object(app, "ROUTES_GET", [(r"^/api/econ/trade/va$", handler)]):
            pq = svc()
            out = pq.execute(pql.Request("ECO", [pq.data.eco_trade_va()]))
            self.assertEqual(out[0].rows()[0]["eco_trade_va"]["retry_ms"], 1500)
            self.assertIn(b"PBRefresh", xl.h_bds({"fld": "ECO_TRADE_VA"}).body)
        pattern = r"^/api/xl/bds$"
        with mock.patch("importlib.util.find_spec", return_value=object()):
            self.assertIsNotNone(ai_exposure.route_reason(pattern, {"fld": " eco wma; ", "ds": " us.spend "}, False))
            self.assertIsNone(ai_exposure.route_reason(pattern, {"fld": "ECO_WMA", "ds": "US.SPEND"}, True))
            self.assertIsNone(ai_exposure.route_reason(pattern, {"fld": "ECO_WMA", "ds": "BR.IPCA"}, False))
            self.assertIsNone(ai_exposure.route_reason(pattern, {"fld": "INDX_MEMBERS"}, False))

    def test_calendar_values_are_cells_and_do_not_mutate_route_responses(self):
        payload = {"events": [{"id": "release", "relevance": 4, "survey": {"value": 0, "source": "Focus"},
                               "actual": {"value": 0.25, "unit": "%"}, "prior": None}]}
        with mock.patch.object(app, "ROUTES_GET", [(r"^/api/calendar$", lambda q: payload)]):
            _, rows = self.bds("ECO_EVENTS")
        self.assertEqual((rows[0]["survey"], rows[0]["survey_source"], rows[0]["actual"], rows[0]["prior"]),
                         (0, "Focus", 0.25, None))
        self.assertEqual(payload["events"][0]["actual"], {"value": 0.25, "unit": "%"})

    def test_trade_matrix_and_partial_fed_backfill(self):
        routes = [
            (r"^/api/econ/trade/vasectors$", lambda q: {
                "status": "ok", "matrix": {"rows": [{"code": "FOOD"}], "cols": [{"code": "METL"}], "values": [[0]]},
            }),
            (r"^/api/econ/fedsent$", lambda q: {
                "status": "loading", "index": [{"date": "2025-01-02", "rolling": 0.25}], "documents": [],
            }),
        ]
        with mock.patch.object(app, "ROUTES_GET", routes):
            _, matrix = self.bds("ECO_TRADE_VASECTORS", view="matrix")
            out, index = self.bds("ECO_FEDSENT")
            pending = xl.h_bds({"fld": "ECO_FEDSENT", "view": "documents"})
        self.assertEqual(matrix, [{"value_added_industry": "FOOD", "exporting_industry": "METL", "value": 0}])
        self.assertEqual((out["status"], index[0]["rolling"]), ("loading", 0.25))
        self.assertIn(b"PBRefresh", pending.body)


if __name__ == "__main__":
    unittest.main()
