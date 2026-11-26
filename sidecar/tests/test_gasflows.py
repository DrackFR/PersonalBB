"""LINE: ENTSOG parsing, edge arithmetic (signs, missing legs, default day), storage twins, history, and the other page
sources (EIA bulk, Comtrade, Comex Stat by country, energy-charts, Elexon). No network: captured rows in fixtures/flows."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import re
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from personalbb_worker import flowpages, gasflows as G
from personalbb_worker import dsetgeo
from personalbb_worker.net import SourceError
from personalbb_worker.sources import comexdest, comtrade, eia_bulk, energycharts, entsog, estatgas

FIX = Path(__file__).parent / "fixtures" / "flows"


def _json(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


class EntsogTest(unittest.TestCase):
    def setUp(self):
        self.rows = entsog.parse(_json("entsog_day.json"))

    def test_parse_and_units(self):
        leg = self.rows["it-tso-0001itp-00093entry"]
        self.assertEqual(list(leg), ["2026-11-22"])
        self.assertAlmostEqual(entsog.mcm(leg["2026-11-22"][0]), 63.2, places=1)
        self.assertIn("Mazara", leg["2026-11-22"][2])
        self.assertIsNone(entsog.mcm(None))
        with self.assertRaises(SourceError):
            entsog.parse({"meta": {}})

    def test_latest_update_wins_and_null_is_absent(self):
        row = {"operatorKey": "IT-TSO-0001", "pointKey": "ITP-00093", "directionKey": "entry", "periodFrom": "2026-11-22T06:00:00+01:00", "flowStatus": "Provisional"}
        got = entsog.parse({"operationalData": [{**row, "value": 5, "lastUpdateDateTime": "2026-11-24T10:00:00"}, {**row, "value": 9, "lastUpdateDateTime": "2026-11-23T10:00:00"},
                                                {**row, "pointKey": "ITP-00074", "value": None, "lastUpdateDateTime": "x"}]})
        self.assertEqual(got["it-tso-0001itp-00093entry"]["2026-11-22"][0], 5.0)
        self.assertNotIn("it-tso-0001itp-00074entry", got)

    def test_the_same_physical_flow_is_published_by_several_operators(self):
        twins = [self.rows[x]["2026-11-22"][0] for x in ("de-tso-0009itp-00126entry", "de-tso-0009itp-00525entry", "de-tso-0005itp-00188entry")]
        self.assertLess(max(twins) / min(twins), 1.001)
        self.assertEqual(sum(x in flowpages.NORWAY for x in ("de-tso-0009itp-00126entry", "de-tso-0009itp-00525entry", "de-tso-0005itp-00188entry")), 1)

    def test_every_leg_of_the_pages_is_well_formed_and_unique_per_edge(self):
        seen = set()
        for defs, nodes in ((flowpages.REGIONAL_EDGES, flowpages.REGIONAL_NODES), (flowpages.HUB_EDGES, flowpages.HUB_NODES), (G.lng_defs()[1], G.lng_defs()[0])):
            for eid, a, b, legs, _ in defs:
                self.assertNotIn(eid, seen)
                seen.add(eid)
                self.assertTrue(a in nodes and b in nodes, eid)
                self.assertEqual(len(set(G.ids(legs))), len(legs), eid)
                for x in G.ids(legs):
                    self.assertRegex(x, entsog.LEG)
        for p in flowpages.PAGES:
            self.assertTrue(p in G.BUILD or p in G.TRADE, p)
        self.assertEqual({p for r in flowpages.TREE for g in r["groups"] for p in g["pages"]}, set(flowpages.PAGES))

    def test_flows_refuses_a_bad_leg(self):
        with self.assertRaises(ValueError):
            entsog.flows(["x' or 1"], date(2026, 11, 1), date(2026, 11, 2))


class EdgeTest(unittest.TestCase):
    ROWS = {"a": {"2026-11-20": [10e6 * entsog.GCV, True, "A"], "2026-11-21": [20e6 * entsog.GCV, False, "A"]},
            "b": {"2026-11-20": [4e6 * entsog.GCV, True, "B"]}}

    def test_sign_missing_and_silent(self):
        v, miss, silent = G.edge_day(["a", "-b"], self.ROWS, "2026-11-20")
        self.assertEqual((round(v, 6), miss, silent), (6.0, [], []))
        v, miss, silent = G.edge_day(["a", "-b", "c"], self.ROWS, "2026-11-21")
        self.assertEqual((round(v, 6), miss, silent), (20.0, ["b"], ["c"]))
        self.assertIsNone(G.edge_day(["c"], self.ROWS, "2026-11-21")[0])  # no data is never zero

    def test_default_day_needs_coverage(self):
        self.assertEqual(G.default_day(["a", "b"], self.ROWS), "2026-11-20")
        self.assertEqual(G.default_day(["a"], self.ROWS), "2026-11-21")
        self.assertIsNone(G.default_day(["c"], self.ROWS))

    def test_changed(self):
        self.assertTrue(G.changed(91.0, 72.4))
        self.assertFalse(G.changed(390.0, 381.0))  # 9 MCM but 2%
        self.assertFalse(G.changed(2.0, 1.0))      # 100% but 1 MCM
        self.assertFalse(G.changed(None, 1.0))

    def test_build_edges(self):
        e = G.build_edges([("E1", "X", "Y", ["a", "-b"], None)], self.ROWS, "2026-11-21")[0]
        self.assertTrue(e["partial"])
        self.assertEqual(e["missing"], ["b"])
        self.assertEqual([x["state"] for x in e["legs"]], ["ok", "missing"])
        self.assertEqual(e["spark"], [6.0, None])  # a day with a missing leg is a gap
        self.assertEqual(e["avg"], 6.0)

    def test_net_series_drops_incomplete_days_and_the_running_one(self):
        days = {"a": {f"2026-11-{d:02d}": 10.55e6 for d in range(1, 25)}, "b": {f"2026-11-{d:02d}": 10.55e6 for d in range(5, 24) if d != 10}}
        dates, vals, dropped, partial = G.net_series(["a", "-b"], days, "2026-11-24")
        self.assertEqual(vals[0], 1.0)                    # b not active yet
        self.assertEqual(dict(zip(dates, vals))["2026-11-06"], 0.0)
        self.assertNotIn("2026-11-10", dates)             # b active but missing
        self.assertNotIn("2026-11-24", dates)             # running day
        self.assertEqual((dropped, partial), (1, 0))
        tail = G.net_series(["a", "-b"], days)
        self.assertNotIn("2026-11-24", tail[0])           # b reported until yesterday: its silence today is missing, not zero
        loose = G.net_series(["a", "-b"], days, "2026-11-24", tolerance=0.5)
        self.assertEqual((loose[2], loose[3]), (0, 1))

    def test_page_and_fallback_day(self):
        legs = {x for e in flowpages.REGIONAL_EDGES for x in G.ids(e[3])}
        day = (date.today() - timedelta(days=1)).isoformat()
        prev = (date.today() - timedelta(days=2)).isoformat()
        rows = {x: {prev: [entsog.GCV * 1e6, True, x], day: [entsog.GCV * 1e6, False, x]} for x in legs}
        with mock.patch.object(G, "_window", return_value=(rows, "2026-11-25T10:00:00+00:00", False)):
            p = G.h_page({}, "eugas")
        self.assertEqual(p["date"], day)
        self.assertEqual(len(p["edges"]), len(flowpages.REGIONAL_EDGES))
        self.assertEqual(next(e for e in p["edges"] if e["id"] == "EGTNAITA")["value"], 2.0)
        self.assertEqual(p["where"], [["EMEA", "EMEA"], ["Gás natural", "Natural Gas"]])

    def test_errors(self):
        with self.assertRaises(LookupError):
            G.h_page({}, "NOPE")
        with self.assertRaises(ValueError):
            G.h_page({"date": "2026-13-01"}, "EUGAS")
        with self.assertRaises(LookupError):
            G.h_history({"edge": "XXX"})
        with self.assertRaises(ValueError):
            G.h_history({"edge": "EGTNONWE", "years": "99"})
        for p, _ in G.ROUTES_GET:
            re.compile(p)

    def test_hourly_refuses_a_partial_sum(self):
        legs = G._edge_legs("EGTNAITA")[0]
        hours = {legs[0]: {"2026-11-25T05:00": 1e6 * entsog.GCV}}
        with mock.patch.object(G, "cached", return_value=(hours, "t", False)), \
                mock.patch.object(G, "_window", return_value=({legs[1]: {"2026-11-24": [5.0, True, "x"]}}, "t", False)):
            r = G.h_hourly({"edge": "EGTNAITA"})
        self.assertEqual((r["missing"], r["values"]), ([legs[1]], []))


class StorageTest(unittest.TestCase):
    def test_twins_count_once(self):
        rows = entsog.storage_rows(_json("entsog_day.json"))
        by = G.storage_country(rows)
        self.assertAlmostEqual(entsog.mcm(by["DE"]["entry"]), 6.87, places=1)  # Etzel ESE: GUD 6.87 and OGE 6.86 are one flow
        self.assertGreater(by["IT"]["entry"], 0)
        self.assertGreater(by["IT"]["exit"], 0)
        self.assertIn("NL", by)

    def test_eurostat_cells(self):
        d = {"id": ["stk_flow", "geo", "time"], "size": [2, 2, 2], "value": {"0": 1.0, "5": 7.0, "7": 9.0}, "updated": "2026-11-24",
             "dimension": {"stk_flow": {"category": {"index": {"STKOP_NAT": 0, "STKCL_NAT": 1}}}, "geo": {"category": {"index": {"EU27_2020": 0, "EL": 1}}}, "time": {"category": {"index": {"2026-08": 0, "2026-09": 1}}}}}
        self.assertEqual([k["geo"] for k, _ in estatgas.cells(d)], ["EU27_2020", "EU27_2020", "EL"])
        self.assertEqual(estatgas.parse_stocks(d)["geo"], {"GR": {"2026-09": 9.0}})
        with self.assertRaises(SourceError):
            estatgas.cells({})


class OtherSourcesTest(unittest.TestCase):
    def test_eia_bulk(self):
        with open(FIX / "eia_ng.txt", "rb") as f:
            d = eia_bulk.parse_ng(f, "202601")
        self.assertEqual(d["dest"]["JA"]["name"], "Japan")
        self.assertEqual(d["dest"]["JA"]["EVE"]["202608"], 32848)
        self.assertTrue(d["dest"]["JA"]["EVE_P"])
        self.assertIn("ETR", d["dest"]["MX"])
        self.assertEqual(d["totals"]["lng_exports"]["202608"], 514617)
        self.assertEqual(d["terms"]["YSPL"]["name"], "Sabine Pass, LA")
        self.assertIn("NL", d["terms"]["YSPL"]["dest"])
        self.assertEqual(d["imports"]["CA"]["name"], "Canada")
        self.assertEqual(d["storage"]["R48"]["obs"]["20261113"], 3882)
        self.assertIn("R33S", d["storage"])
        with self.assertRaises(SourceError):
            eia_bulk.parse_ng([])

    def test_eia_xls(self):
        sheets = {"Contents": {}, "Data 1": {(1, 0): "Sourcekey", (1, 1): "MCREXUS1", (2, 0): "Date", (2, 1): "U.S. Exports of  Crude Oil (Thousand Barrels)", (3, 0): 46249.0, (3, 1): 123744.0, (4, 0): 40000.0, (4, 1): 5.0}}
        with mock.patch.object(eia_bulk.nyfed, "cfb_stream", return_value=b""), mock.patch.object(eia_bulk.nyfed, "biff_sheets", return_value=(sheets, False)):
            got = eia_bulk.parse_xls(b"x", "2015")
        self.assertEqual(got, {"MCREXUS1": {"label": "U.S. Exports of Crude Oil (Thousand Barrels)", "obs": {"2026-08-15": 123744.0}}})
        with self.assertRaises(ValueError):
            eia_bulk.xls("../x")
        table = {"A": {"label": "U.S. Exports to Japan of Crude Oil (Thousand Barrels)", "obs": {"2026-08-15": 3.0}}, "B": {"label": "U.S. Imports from OPEC Countries of Crude Oil (Thousand Barrels)", "obs": {}}}
        self.assertEqual(G.crude_partners(table), {"Japan": {"key": "A", "obs": {"202608": 3.0}}})

    def test_month_edge(self):
        e = G.month_edge("E", "A", "B", {"202607": 310.0, "202608": 620.0}, G.bcfd, "202608")
        self.assertEqual((e["value"], e["prev"], e["changed"]), (0.02, 0.01, True))
        self.assertIsNone(G.month_edge("E", "A", "B", {"202608": 0}, G.bcfd, None))
        gone = G.month_edge("E", "A", "B", {"202607": 310.0}, G.bcfd, "202608")
        self.assertIsNone(gone["value"])  # not published for the month: null, not zero
        self.assertEqual(G._month_arg({"date": "2026-08"}), "202608")
        with self.assertRaises(ValueError):
            G._month_arg({"date": "2026-8"})

    def test_comtrade(self):
        rows = comtrade.parse(_json("comtrade.json"))
        t = G.trade_rows(rows)
        self.assertGreater(t[("SA", "JP")]["kg"], 1e9)
        self.assertIn(("W00", "JP"), t)
        with self.assertRaises(SourceError):
            comtrade.parse({"data": [{}] * 500})

    def test_comex_country(self):
        d = comexdest.parse(_json("comex_country.json"))
        self.assertEqual(d["China"]["2026-04"], [4784592863.0, 11523812206.0])
        with self.assertRaises(SourceError):
            comexdest.parse({"data": {"list": [{"year": "2026", "monthNumber": "04"}]}})

    def test_power(self):
        d = energycharts.parse_cbpf(_json("cbpf.json"))
        self.assertNotIn("sum", d)
        self.assertLess(d["Austria"]["last"], 0)
        e = energycharts.parse_interconnectors(_json("elexon.json"))
        self.assertTrue(all("daily" in x for x in e.values()))
        with self.assertRaises(SourceError):
            energycharts.parse_interconnectors({"data": []})
        day = {"unix_seconds": [1795561200 + 3600 * i for i in range(24)], "price": [100.0 + i for i in range(24)]}
        self.assertEqual(energycharts.parse_price(day), {"2026-11-25": 111.5})  # 23:00 UTC = the next CET day
        self.assertEqual([energycharts.cet_offset(x) for x in (1795561200, 1782000000)], [3600, 7200])

    def test_geo(self):
        self.assertEqual([dsetgeo.find(x) for x in ("Países Baixos (Holanda)", "Korea, South", "EL", "USA", "Burma", "Nowhere")], ["NL", "KR", "GR", "US", "MM", None])
        self.assertEqual(dsetgeo.BY_M49[699], "IN")
        self.assertEqual(dsetgeo.member(None, "European Union")["parent"], "EUR")


class SecurityTest(unittest.TestCase):
    def test_registers_only_when_macroseries_offers_it(self):
        got = {}
        with mock.patch.object(G.macroseries, "register_ext", lambda sid, spec, aliases=(): got.update({sid: (spec, aliases)}), create=True), mock.patch.object(G, "REGISTERED", set()):
            self.assertEqual(G.register_securities(), len(flowpages.REGIONAL_EDGES))
            self.assertEqual(G.sec_id("EGTPUKNL"), "EGTPUKNL.IDX")
        spec = got["EGTPUKNL.IDX"][0]
        self.assertEqual(spec["name_en"], "Gas: UK & NL Production > NW Europe")
        hist = {"dates": ["2026-11-23", "2026-11-24"], "values": [60.0, 61.0], "errors": [], "pending": [2021], "stale": False, "ingested_at": "t"}
        errors: list = []
        with mock.patch.object(G, "gas_history", return_value=hist):
            bars = spec["load"]("2026-11-24", errors, [])
        self.assertEqual([(b["date"], b["close"]) for b in bars], [("2026-11-24", 61.0)])
        self.assertTrue(errors)


if __name__ == "__main__":
    unittest.main()
