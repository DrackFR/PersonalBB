from _isolation import TMP as _TMP  # noqa: F401  (must come before personalbb_worker)

# ECST (wes.py, wes_trees.py): tree integrity, period/transform helpers, the table for FRED, University of Michigan
# (All Respondents reproducing the March/April 2025 readings, and a demographic breakdown), OECD + IMF for a generic
# country, search and the UMICH series route. Every provider call is patched: no network.

import json
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import ai_exposure, apidoc, config, ecst, store, wes
from personalbb_worker import wes_trees as T
from personalbb_worker.net import SourceError
from personalbb_worker.sources import fred, umich

NOW = "2026-12-03T10:00:00+00:00"
# Real March/April 2025 values of the reference screen (archive column -> (Mar, Apr)).
REF = {"ics_all": (57.0, 52.2), "icc_all": (63.8, 59.8), "ice_all": (52.6, 47.3), "pago_r_all": (74, 71), "pexp_r_all": (86, 78),
       "ptrd_r_all": (76, 71), "pago5_r_all": (100, 98), "pexp5_r_all": (103, 100), "ptrd5_r_all": (101, 100),
       "inex_r_all": (130, 128), "rinc_r_all": (49, 46), "pinc2_mean_all": (36.5, 37.3), "pinc_mean_all": (25.0, 23.9),
       "pjob_mean_all": (23.1, 21.1), "pago_f_all": (20, 19), "ics_inc31": (51.5, 49.5)}
TICKERS = {"UMICH:ICS": "ics_all", "UMICH:ICC": "icc_all", "UMICH:ICE": "ice_all", "UMICH:PAGO_R": "pago_r_all",
           "UMICH:PEXP_R": "pexp_r_all", "UMICH:PTRD_R": "ptrd_r_all", "UMICH:PAGO5_R": "pago5_r_all",
           "UMICH:PEXP5_R": "pexp5_r_all", "UMICH:PTRD5_R": "ptrd5_r_all", "UMICH:INEX_R": "inex_r_all",
           "UMICH:RINC_R": "rinc_r_all", "UMICH:PINC2_MEAN": "pinc2_mean_all", "UMICH:PINC_MEAN": "pinc_mean_all",
           "UMICH:PJOB_MEAN": "pjob_mean_all"}


def archive_cols():
    return {c: [("2025-02-01", v[0] - 1), ("2025-03-01", v[0]), ("2025-04-01", v[1])] for c, v in REF.items()}


def clear_cache():
    store.db().execute("DELETE FROM kv WHERE k LIKE 'wes:%'")
    store.db().commit()


def months(n_back: int, last: date) -> list[str]:
    out, y, m = [], last.year, last.month
    for _ in range(n_back):
        out.append(f"{y}-{m:02d}-01")
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return sorted(out)


def by_ticker(res):
    return {r["ticker"]: r for r in res["rows"] if r["kind"] == "series" and not r.get("component") and r.get("group") in (None, "all")}


class TreeTest(unittest.TestCase):
    def test_integrity(self):
        for c in ("US", "BR", "DE", "EA", "JP"):
            nodes = list(T.walk(T.tree(c)))
            ids = [n["id"] for n, _ in nodes]
            self.assertEqual(len(ids), len(set(ids)), c)
            for n, _ in nodes:
                if "series" in n:
                    s = n["series"]
                    self.assertTrue({"source", "id", "ticker", "unit", "unit_pt", "chg", "freq", "sa"} <= set(s), n["id"])
                    self.assertIn(s["source"], T.SOURCES)
                    self.assertIn(s["freq"], ("D", "W", "M", "Q", "A"))
                    self.assertIn(s["chg"], ("pct", "pp"))
                    self.assertNotIn("{C}", s["ticker"], n["id"])
                    self.assertEqual(len(n["label"]), 2)
                else:
                    self.assertEqual(n["count"], sum(1 for x in wes._leaves(n)), n["id"])
                    self.assertTrue(n.get("children") or n.get("unavailable"), n["id"])

    def test_us_consumer_node(self):
        node, path = T.find("US", "surveys.consumer")
        self.assertEqual(node["label"][1], "Consumer Confidence")
        self.assertEqual(path, (["Pesquisas e indicadores cíclicos", "Surveys/Cyclical Indicators"],))
        self.assertEqual(node["default_source"], T.UMICH)
        self.assertEqual(node["breakdowns"], ["all", "region", "age", "income", "gender", "education"])
        stats = {n["series"]["id"] for n in wes._leaves(node) if n["series"]["source"] == T.UMICH and not n["series"].get("memo")}
        self.assertEqual(stats, {v[1] for v in umich.VARS.values()})       # every survey variable
        party, _ = T.find("US", "surveys.consumer.party")
        self.assertTrue(party["unavailable"])

    def test_country_codes(self):
        self.assertEqual(T.resolve("usa"), "US")
        self.assertEqual(T.resolve("Brasil"), "BR")
        self.assertEqual(T.resolve("EA20"), "EA")
        self.assertEqual(T.resolve(None), "US")
        with self.assertRaises(ValueError):
            T.resolve("XX")
        weo = {n["series"]["ticker"] for n in wes._leaves({"children": T.tree("EA")}) if n["series"]["source"] == T.IMF}
        self.assertIn("IMF:NGDP_RPCH.EURO", weo)
        self.assertIn("WB:SP.POP.TOTL.EMU", {n["series"]["ticker"] for n in wes._leaves({"children": T.tree("EA")})})

    def test_tree_route_strips_components(self):
        out = wes.h_tree({"country": "US"})
        self.assertEqual(out["default_node"], "key")
        self.assertEqual({s["id"] for s in out["sources"]}, {"fred", "umich", "oecd", "imf"})
        leaf = next(n for n, _ in T.walk(out["tree"]) if n["id"] == "surveys.consumer.indicators.finances.pago_r")
        self.assertEqual(leaf["series"]["components"], len(umich.VARS["pago"][5]))
        self.assertEqual(leaf["series"]["ticker"], "UMICH:PAGO_R")
        countries = wes.h_countries({})
        self.assertEqual(countries["default"], "US")
        self.assertEqual(next(c for c in countries["countries"] if c["code"] == "BR")["sources"][:2], ["sgs", "ipea"])

    def test_oecd_groups(self):
        self.assertEqual(wes.oecd_groups("US"), {"CLI": "USA.M.CCICP+BCICP.IX._Z.AA.IX._Z.H"})
        g = wes.oecd_groups("DE")
        self.assertEqual(g["CLI"], "DEU.M.LI+CCICP+BCICP.IX._Z.AA.IX._Z.H")
        self.assertEqual(g["CPI"], "DEU.M.N.CPI.PA+IX._T+_TXCP01_NRG.N.GY+_Z")
        self.assertEqual(g["QNA"], "Q.Y.DEU.S1.S1.B1GQ._Z._Z._Z.PC.L.G1+GY.T0102")
        self.assertTrue(wes.oecd_groups("EA")["CLI"].startswith("EA20."))


class PeriodTest(unittest.TestCase):
    def test_ordinals(self):
        k = wes.ordinal("2025-04-01", "M")
        self.assertEqual(wes.period_key(k, "M"), "2025-04")
        self.assertEqual(wes.period_key(wes.ordinal("2025-08-15", "Q"), "Q"), "2025-Q3")
        self.assertEqual(wes.period_label(k, "M"), ["abr 2025", "Apr 2025"])
        self.assertEqual(wes.to_column(wes.ordinal("2025-04-01", "Q"), "Q", "M"), wes.ordinal("2025-06-01", "M"))
        self.assertEqual(wes.to_column(2025, "A", "M"), wes.ordinal("2025-12-01", "M"))
        self.assertEqual(wes.to_column(2025, "A", "Q"), wes.ordinal("2025-10-01", "Q"))
        self.assertEqual(wes.period_end(wes.ordinal("2024-02-01", "M"), "M"), date(2024, 2, 29))

    def test_parse_period(self):
        self.assertEqual(wes.parse_period("2025-03", "M"), wes.ordinal("2025-03-01", "M"))
        self.assertEqual(wes.parse_period("2025", "M"), wes.ordinal("2025-01-01", "M"))
        self.assertEqual(wes.parse_period("2025", "M", end=True), wes.ordinal("2025-12-01", "M"))
        self.assertEqual(wes.parse_period("2025-Q2", "M", end=True), wes.ordinal("2025-06-01", "M"))
        self.assertEqual(wes.parse_period("2025Q1", "Q"), wes.parse_period("2025-Q1", "Q"))      # the UI's tails accept it
        self.assertEqual(wes.parse_period("2025q4", "M", end=True), wes.ordinal("2025-12-01", "M"))
        self.assertEqual(wes.parse_period("2025-05", "Q"), wes.ordinal("2025-04-01", "Q"))
        self.assertIsNone(wes.parse_period("", "M"))
        for bad in ("2025-13", "abc", "25-01", "2025Q5"):
            with self.assertRaises(ValueError):
                wes.parse_period(bad, "M")

    def test_aggregate(self):
        today = date(2026, 12, 3)
        daily = [("2026-11-02", 1.0), ("2026-11-03", 3.0), ("2026-12-01", 5.0), ("2026-12-02", 7.0)]
        vals, flags = wes.aggregate(daily, "D", "M", today)
        self.assertEqual(vals[wes.ordinal("2026-11-01", "M")], 2.0)
        self.assertEqual(vals[wes.ordinal("2026-12-01", "M")], 6.0)
        self.assertEqual(flags, {wes.ordinal("2026-12-01", "M"): "partial"})
        monthly = [("2026-07-01", 1.0), ("2026-08-01", 2.0), ("2026-09-01", 3.0), ("2026-10-01", 4.0)]
        vals, _ = wes.aggregate(monthly, "M", "Q", today)
        self.assertEqual(vals, {wes.ordinal("2026-07-01", "Q"): 2.0})        # Q4 has one month: empty, not partial
        vals, _ = wes.aggregate([("2026-04-01", 9.0)], "Q", "Q", today)
        self.assertEqual(vals, {wes.ordinal("2026-04-01", "Q"): 9.0})
        self.assertEqual(wes.effective("Q", "M"), "Q")
        self.assertEqual(wes.effective("D", "M"), "M")

    def test_aggregate_unpublished_month(self):
        # US BLS never published October 2025: Q4 2025 and 2025 are averaged over the months that exist and flagged.
        today = date(2026, 12, 3)
        ms = [m for m in months(24, date(2026, 10, 1)) if m != "2025-10-01"]
        obs = [(d, float(int(d[5:7]))) for d in ms]
        q4, y25 = wes.ordinal("2025-10-01", "Q"), wes.ordinal("2025-01-01", "A")
        vals, flags = wes.aggregate(obs, "M", "Q", today)
        self.assertEqual((vals[q4], flags[q4]), (11.5, "gap"))
        self.assertEqual(flags, {q4: "gap"})          # Q4 2024 (Nov, Dec: the series starts there) stays empty
        self.assertNotIn(wes.ordinal("2024-10-01", "Q"), vals)
        vals, flags = wes.aggregate(obs, "M", "A", today)
        self.assertEqual(vals[y25], round(sum(m for m in range(1, 13) if m != 10) / 11, 6))
        self.assertEqual(flags, {y25: "gap"})
        self.assertNotIn(wes.ordinal("2026-01-01", "A"), vals)                              # running year: still empty
        # publication lag (nothing after the short quarter) or two months missing: still empty
        vals, flags = wes.aggregate([("2026-07-01", 1.0), ("2026-08-01", 2.0)], "M", "Q", today)
        self.assertEqual((vals, flags), ({}, {}))
        two = [("2025-10-01", 1.0), ("2026-01-01", 2.0), ("2026-02-01", 2.0), ("2026-03-01", 2.0)]
        vals, _ = wes.aggregate(two, "M", "Q", today)
        self.assertNotIn(q4, vals)
        self.assertIn("gap", [m["mark"] for m in wes.LEGEND])

    def test_transform(self):
        v = {10: 100.0, 11: 110.0, 23: 121.0}
        self.assertEqual(wes.transform(v, "mom", "pct", "M"), {11: 10.0})
        self.assertEqual(set(wes.transform(v, "yoy", "pct", "M")), {23})
        self.assertAlmostEqual(wes.transform(v, "yoy", "pct", "M")[23], 10.0)
        self.assertAlmostEqual(wes.transform(v, "ann", "pct", "M")[11], (1.1 ** 12 - 1) * 100, places=4)
        self.assertEqual(wes.transform(v, "diff", "pct", "M"), {11: 10.0})
        rates = {1: 4.0, 2: 4.25}
        self.assertEqual(wes.transform(rates, "mom", "pp", "M"), {2: 0.25})
        self.assertEqual(wes.transform(rates, "ann", "pp", "M"), {})          # no annualised rate change
        self.assertEqual(wes.transform({1: -5.0, 2: 5.0}, "mom", "pct", "M"), {})  # % change of a negative base
        self.assertEqual(wes.shown_unit(["%", "%"], "yoy", "pp"), ["p.p.", "pp"])
        self.assertEqual(wes.shown_unit(["Índice", "Index"], "yoy", "pct"), ["%", "%"])
        self.assertEqual(wes.shown_unit(["US$ mi", "US$ mn"], "diff", "pp"), ["Δ US$ mi", "Δ US$ mn"])

    def test_parse_oecd(self):
        msg = {"data": {"dataSets": [{"series": {"0:0": {"observations": {"0": [101.5], "1": [102.0], "2": [None]}},
                                                 "0:1": {"observations": {"1": ["98.4"]}}}}],
                        "structure": {"dimensions": {
                            "series": [{"id": "REF_AREA", "values": [{"id": "DEU"}]}, {"id": "MEASURE", "values": [{"id": "LI"}, {"id": "CCICP"}]}],
                            "observation": [{"id": "TIME_PERIOD", "values": [{"id": "2026-09"}, {"id": "2026-08"}, {"id": "2026-10"}]}]}}}}
        out = wes.parse_oecd(msg)
        self.assertEqual(out["DEU.LI"], [["2026-08-01", 102.0], ["2026-09-01", 101.5]])
        self.assertEqual(out["DEU.CCICP"], [["2026-08-01", 98.4]])

    def test_repeated_series_keys_are_merged(self):
        # The OECD's SDMX-JSON repeats a series key once per chunk of observations; json.loads alone keeps the last.
        raw = ('{"data": {"dataSets": [{"series": {"0:0": {"attributes": [0], "observations": {"0": [1.0]}},'
               ' "0:0": {"attributes": [0], "observations": {"1": [2.0]}}, "0:0": {"observations": {"2": [3.0]}}}}],'
               ' "structure": {"dimensions": {"series": [{"id": "REF_AREA", "values": [{"id": "USA"}]},'
               ' {"id": "MEASURE", "values": [{"id": "LI"}]}], "observation": [{"id": "TIME_PERIOD",'
               ' "values": [{"id": "2026-07"}, {"id": "2026-08"}, {"id": "2026-09"}]}]}}}}').encode()
        out = wes.parse_oecd(wes.load_sdmx_json(raw))
        self.assertEqual(out["USA.LI"], [["2026-07-01", 1.0], ["2026-08-01", 2.0], ["2026-09-01", 3.0]])


class UmichTableTest(unittest.TestCase):
    def setUp(self):
        clear_cache()

    def run_table(self, **q):
        with mock.patch.object(umich, "archive", return_value=(archive_cols(), NOW, False)) as arch, \
                mock.patch.object(umich, "headline", return_value=({"ics_all": [("2025-04-01", 52.2)]}, NOW, False)):
            out = wes.h_table({"country": "US", "node": "surveys.consumer", **q})
        return out, arch

    def test_reference_readings(self):
        out, arch = self.run_table(**{"from": "2025-03", "to": "2025-04"})
        self.assertEqual(arch.call_args[0], ("M", 2020))
        self.assertEqual(out["periods"], ["2025-04", "2025-03"])
        self.assertEqual(out["period_labels"][0], ["abr 2025", "Apr 2025"])
        self.assertEqual(out["source"]["id"], "umich")
        self.assertEqual(out["frequency"]["id"], "M")
        self.assertEqual(out["transformation"]["adjustment"], "NSA")
        rows = by_ticker(out)
        for ticker, col in TICKERS.items():
            mar, apr = REF[col]
            self.assertEqual(rows[ticker]["values"], [apr, mar], ticker)
        self.assertFalse(rows["UMICH:ICS"]["magnitude_flag"])
        self.assertTrue(rows["UMICH:PAGO_R"]["magnitude_flag"])
        self.assertTrue(rows["UMICH:PINC2_MEAN"]["magnitude_flag"])
        self.assertEqual(rows["UMICH:PINC2_MEAN"]["decimals"], 1)
        self.assertNotIn("FRED:UMCSENT", rows)                      # "Other sources" hidden: default source is UMich
        sections = [r for r in out["rows"] if r["kind"] == "section"]
        self.assertEqual([s["label"][1] for s in sections if s["depth"] == 0],
                         ["Survey of Consumers Headline", "Survey Indicators", "Memo: Sentiment by Group",
                          "Political Party Identification"])
        party = next(s for s in sections if s["id"] == "surveys.consumer.party")
        self.assertTrue(party["unavailable"])
        comp = next(r for r in out["rows"] if r.get("ticker") == "UMICH:PAGO_F")
        self.assertTrue(comp["component"])
        self.assertEqual(comp["parent"], "surveys.consumer.indicators.finances.pago_r")
        self.assertEqual(comp["values"], [19, 20])
        # a variable without data in the fake archive stays empty with a reason, never 0
        self.assertEqual(rows["UMICH:PSSA_MEAN"]["values"], [None, None])
        self.assertTrue(rows["UMICH:PSSA_MEAN"]["note"])
        self.assertTrue(any("Surveys of Consumers, University of Michigan" in n[1] for n in out["notes"]))
        self.assertEqual([b["id"] for b in out["breakdowns"]], ["all", "region", "age", "income", "gender", "education"])

    def test_transform_and_components_off(self):
        out, _ = self.run_table(**{"from": "2025-03", "to": "2025-04", "tr": "mom", "components": "0"})
        rows = by_ticker(out)
        self.assertEqual(rows["UMICH:PAGO_R"]["values"], [-3, 1])               # % Bal: differences
        self.assertEqual(rows["UMICH:PAGO_R"]["unit"], ["p.p.", "pp"])
        self.assertAlmostEqual(rows["UMICH:ICS"]["values"][0], (52.2 / 57.0 - 1) * 100, places=4)
        self.assertFalse(any(r.get("component") for r in out["rows"]))

    def test_default_range_ends_at_latest(self):
        out, _ = self.run_table(components="0")
        self.assertEqual(out["to"], "2025-04")
        self.assertEqual(len(out["periods"]), 12)

    def test_all_sources_adds_fred(self):
        got = {"UMCSENT": [("2025-03-01", 57.0), ("2025-04-01", 52.2)], "MICH": [("2025-04-01", 6.5)]}
        with mock.patch.object(fred, "public_many", side_effect=lambda ids, start=None, ttl=0: ({i: got.get(i, []) for i in ids}, NOW, False)), \
                mock.patch.object(wes, "oecd_fetch", side_effect=SourceError("OECD", "down")):
            out, _ = self.run_table(**{"from": "2025-03", "to": "2025-04", "source": "all", "components": "0"})
        rows = by_ticker(out)
        self.assertEqual(rows["FRED:UMCSENT"]["values"], [52.2, 57.0])
        cci = rows["OECD:CLI.USA.M.CCICP.IX._Z.AA.IX._Z.H"]
        self.assertEqual(cci["values"], [None, None])
        self.assertIn("down", cci["error"])
        self.assertIn("oecd", out["errors"])

    def test_breakdown_age(self):
        sub = {"ics_all": [("2025-09-01", 48.1), ("2025-10-01", 48.0)], "ics_a1834": [("2025-10-01", 40.7)],
               "ics_a3554": [("2025-10-01", 47.8)], "ics_a5597": [("2025-10-01", 51.0)], "pago_r_all": [("2025-10-01", 62.0)],
               "pago_r_a1834": [("2025-10-01", 63.0)]}
        with mock.patch.object(umich, "subset", return_value=(sub, NOW, False)) as subset:
            out = wes.h_table({"country": "US", "node": "surveys.consumer", "breakdown": "age", "to": "2025-10"})
        self.assertEqual(subset.call_args[0][:2], ("age", "M"))
        ics = [r for r in out["rows"] if r["id"].startswith("surveys.consumer.headline.q11966.ics")]
        self.assertEqual([r["label"][1] for r in ics], ["Consumer Sentiment", "Age 18-34", "Age 35-54", "Age 55+"])
        self.assertEqual([r["values"][0] for r in ics], [48.0, 40.7, 47.8, 51.0])
        self.assertEqual(ics[1]["ticker"], "UMICH:ICS_A1834")
        self.assertEqual(ics[1]["parent"], ics[0]["id"])
        self.assertFalse(any("A3544" in (r.get("ticker") or "") for r in out["rows"]))  # quarterly-only band dropped
        self.assertFalse(any(r["id"].startswith("surveys.consumer.memo") for r in out["rows"]))
        self.assertEqual(out["breakdown"], "age")
        with self.assertRaises(ValueError):
            wes.h_table({"country": "US", "node": "labor", "breakdown": "age"})
        with self.assertRaises(ValueError):
            wes.h_table({"country": "US", "node": "surveys.consumer", "breakdown": "party"})

    def test_series_route(self):
        sub = {"pago_r_a1834": [("2025-09-01", 62.0), ("2025-10-01", 63.0)]}
        with mock.patch.object(umich, "subset", return_value=(sub, NOW, False)) as subset:
            out = wes.h_series({"ticker": "UMICH:PAGO_R_A1834", "years": "2"})
        self.assertEqual(subset.call_args[0][:2], ("age", "M"))
        self.assertEqual(out["obs"][-1], {"date": "2025-10-01", "value": 63.0})
        self.assertIn("Age 18-34", out["label"])
        self.assertEqual(out["unit"], "% Bal")
        with mock.patch.object(umich, "subset", return_value=({"ics_a3544": [("2025-04-01", 53.5)]}, NOW, False)) as subset:
            out = wes.h_series({"ticker": "UMICH:ICS_A3544"})
        self.assertEqual(subset.call_args[0][:2], ("age", "Q"))                # quarterly-only band
        self.assertEqual(out["freq"], "Q")
        with self.assertRaises(ValueError):
            wes.h_series({"ticker": "FRED:UNRATE"})


class FredTableTest(unittest.TestCase):
    def setUp(self):
        clear_cache()

    def test_labor_yoy(self):
        last = date(2026, 10, 1)
        ms = months(30, last)
        weeks = [(date(2026, 10, 3) - timedelta(days=7 * i)).isoformat() for i in range(60)]
        got = {"PAYEMS": [(d, 150000.0 + 100 * i) for i, d in enumerate(ms)],
               "UNRATE": [(d, 4.0 + 0.1 * i) for i, d in enumerate(ms)],
               "ICSA": [(d, 220000.0) for d in sorted(weeks)],
               "ECIALLCIV": [("2025-07-01", 160.0), ("2026-07-01", 165.0)]}
        calls = []

        def fake(ids, start=None, ttl=0):
            calls.append((list(ids), start))
            return {i: got.get(i, []) for i in ids}, NOW, False

        with mock.patch.object(fred, "public_many", side_effect=fake):
            out = wes.h_table({"country": "US", "node": "labor", "tr": "yoy"})
        self.assertTrue(all(len(ids) <= fred.MAX_IDS and start.endswith("0-01-01") for ids, start in calls))
        self.assertEqual(out["source"]["id"], "fred")
        self.assertEqual(out["to"], "2026-10")
        rows = by_ticker(out)
        pay = rows["FRED:PAYEMS"]
        self.assertAlmostEqual(pay["values"][0], ((150000 + 2900) / (150000 + 1700) - 1) * 100, places=4)
        self.assertEqual(pay["unit"], ["%", "%"])
        self.assertAlmostEqual(rows["FRED:UNRATE"]["values"][0], 1.2, places=6)        # difference, pp
        self.assertEqual(rows["FRED:UNRATE"]["unit"], ["p.p.", "pp"])
        self.assertEqual(rows["FRED:ICSA"]["freq"], "M")                               # weekly averaged
        self.assertAlmostEqual(rows["FRED:ICSA"]["values"][0], 0.0)
        eci = rows["FRED:ECIALLCIV"]
        self.assertEqual(eci["freq"], "Q")                                             # quarterly at the quarter's last month
        self.assertAlmostEqual(eci["values"][out["periods"].index("2026-09")], 3.125, places=4)
        self.assertIsNone(eci["values"][0])
        empty = rows["FRED:JTSJOL"]
        self.assertEqual(empty["values"], [None] * 12)
        self.assertTrue(empty["note"])
        self.assertTrue(any("média" in n[0] for n in out["notes"]))

    def test_fred_failure_is_reported(self):
        with mock.patch.object(fred, "public_many", side_effect=SourceError("FRED", "HTTP 503")):
            out = wes.h_table({"country": "US", "node": "key"})
        self.assertIn("fred", out["errors"])
        self.assertTrue(all(r["values"] == [None] * len(out["periods"]) for r in out["rows"] if r["kind"] == "series"))

    def test_unexpected_job_failure_is_per_source(self):
        # Backstop: an exception other than SourceError in one provider's job fills that job's rows with the error.
        with mock.patch.object(fred, "public_many", side_effect=RuntimeError("boom")):
            out = wes.h_table({"country": "US", "node": "key"})
        self.assertIn("boom", out["errors"]["fred"])
        self.assertTrue(all("boom" in r["error"] for r in out["rows"] if r["kind"] == "series" and r["source"] == "fred"))

    def test_bad_parameters(self):
        for q in ({"tr": "log"}, {"freq": "W"}, {"node": "nope"}, {"node": "labor", "source": "umich"}, {"source": "xyz"},
                  {"from": "2026-05", "to": "2026-01"}):
            with mock.patch.object(fred, "public_many", return_value=({}, NOW, False)):
                with self.assertRaises((ValueError, LookupError), msg=q):
                    wes.h_table({"country": "US", **q})


class GenericCountryTest(unittest.TestCase):
    def setUp(self):
        clear_cache()

    def test_germany_key_quarterly(self):
        cli = [[f"2026-{m:02d}-01", 100.0 + m / 10] for m in range(1, 10)]
        gdp = [["2025-10-01", 0.3], ["2026-01-01", 0.2], ["2026-04-01", -0.1], ["2026-07-01", 0.4]]

        def fake_oecd(alias, key, start):
            data = {"CLI": {"DEU.M.LI.IX._Z.AA.IX._Z.H": cli},
                    "QNA": {"Q.Y.DEU.S1.S1.B1GQ._Z._Z._Z.PC.L.G1.T0102": gdp}}.get(alias, {})
            return data, NOW, False

        def fake_imf(code):
            return {"obs": [{"date": f"{y}-12-31", "value": 1.0 + y - 2024} for y in range(2024, 2029)], "ingested_at": NOW, "stale": False}

        with mock.patch.object(wes, "oecd_fetch", side_effect=fake_oecd) as of, \
                mock.patch.object(ecst, "imf_series", side_effect=fake_imf):
            out = wes.h_table({"country": "DEU", "node": "key", "freq": "Q", "to": "2026-Q4"})
        self.assertEqual(sorted(c[0][0] for c in of.call_args_list), ["CLI", "CPI", "FIN", "QNA", "UNE"])
        rows = by_ticker(out)
        self.assertEqual(out["periods"][:3], ["2026-Q4", "2026-Q3", "2026-Q2"])
        self.assertAlmostEqual(rows["OECD:CLI.DEU.M.LI.IX._Z.AA.IX._Z.H"]["values"][1], 100.8)
        self.assertEqual(rows["OECD:QNA.Q.Y.DEU.S1.S1.B1GQ._Z._Z._Z.PC.L.G1.T0102"]["values"][:2], [None, 0.4])
        weo = rows["IMF:NGDP_RPCH.DEU"]
        self.assertEqual(weo["values"][0], 3.0)                       # 2026 at Q4, a projection
        self.assertEqual(weo["flags"][0], "proj")
        self.assertIn("OECD has no data", rows["OECD:CPI.DEU.M.N.CPI.PA._T.N.GY"]["error"])

    def test_oecd_non_json_body_is_a_source_error(self):
        # A 200 HTML/XML error page or a truncated body: SourceError (kvcache serves the stale copy), not a table failure.
        key = wes.oecd_groups("DE")["CLI"]
        for body in (b"<html><body>Service unavailable</body></html>", b'{"data": {"dataSets": [', bytes([0xFF, 0xFE]) + b" junk"):
            clear_cache()
            with mock.patch.object(wes.net, "get_bytes", return_value=body):
                with self.assertRaises(SourceError, msg=body):
                    wes.oecd_fetch("CLI", key, 2020)
        stale = {"DEU.M.LI.IX._Z.AA.IX._Z.H": [["2026-09-01", 100.5]]}
        store.kv_set(f"wes:oecd:v2:CLI:{key}:2020", json.dumps({"epoch": 0, "ingested_at": NOW, "data": stale}))
        with mock.patch.object(wes.net, "get_bytes", return_value=b"<html/>"):
            self.assertEqual(wes.oecd_fetch("CLI", key, 2020), (stale, NOW, True))

        def fake_imf(code):
            return {"obs": [{"date": "2025-12-31", "value": 1.0}], "ingested_at": NOW, "stale": False}

        clear_cache()
        with mock.patch.object(wes.net, "get_bytes", return_value=b"<html/>"), \
                mock.patch.object(ecst, "imf_series", side_effect=fake_imf):
            out = wes.h_table({"country": "DEU", "node": "key", "freq": "Q", "to": "2026-Q4"})
        self.assertIn("SDMX-JSON", out["errors"]["oecd"])
        self.assertEqual(by_ticker(out)["IMF:NGDP_RPCH.DEU"]["values"][4], 1.0)        # the other sources still fill

    def test_weo_annual_default_includes_projections(self):
        def fake_imf(code):
            return {"obs": [{"date": f"{y}-12-31", "value": 2.0} for y in range(2018, 2032)], "ingested_at": NOW, "stale": False}

        with mock.patch.object(ecst, "imf_series", side_effect=fake_imf):
            out = wes.h_table({"country": "FR", "node": "weo"})
        y = date.today().year
        self.assertEqual(out["frequency"]["id"], "A")
        self.assertEqual(out["to"], str(y + 2))
        self.assertEqual(by_ticker(out)["IMF:LUR.FRA"]["flags"][:3], ["proj", "proj", "proj"])


class SearchTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(ecst, "search", return_value={"results": [], "errors": {}})
        self.econ = patcher.start()
        self.addCleanup(patcher.stop)

    def test_tree_hits(self):
        out = wes.h_search({"country": "US", "q": "consumer sentiment"})
        ids = [h["id"] for h in out["results"]]
        self.assertIn("surveys.consumer.headline.q11966.ics", ids)
        self.assertIsNone(out["econ"])                               # enough tree hits: no ECON search
        self.econ.assert_not_called()
        out = wes.h_search({"country": "US", "q": "UMICH:PAGO_R"})
        self.assertEqual(out["results"][0]["ticker"], "UMICH:PAGO_R")
        out = wes.h_search({"country": "BR", "q": "ipca serviços"})
        self.assertTrue(any(h["ticker"] == "SGS:10844" for h in out["results"]))

    def test_econ_fallback(self):
        self.econ.return_value = {"results": [{"id": "IPEA:X"}], "errors": {}}
        out = wes.h_search({"country": "US", "q": "zzz qqq"})
        self.econ.assert_called_once()
        self.assertEqual(out["results"], [])
        self.assertEqual(out["econ"]["results"], [{"id": "IPEA:X"}])
        with self.assertRaises(ValueError):
            wes.h_search({"country": "US", "q": "  "})


class FixturesTest(unittest.TestCase):
    def test_fixture_table_is_synthetic_and_offline(self):
        with mock.patch.object(config, "MODE", "fixtures"), \
                mock.patch.object(fred, "public_many", side_effect=AssertionError("network")):
            out = wes.h_table({"country": "US", "node": "surveys.consumer", "components": "0"})
            again = wes.h_table({"country": "US", "node": "surveys.consumer", "components": "0"})
        self.assertTrue(out["fixture"])
        self.assertEqual(out["rows"], again["rows"])
        self.assertTrue(any(v is not None for v in by_ticker(out)["UMICH:ICS"]["values"]))


class ContractTest(unittest.TestCase):
    def test_self_documented(self):
        self.assertEqual(apidoc.audit([wes]), [])
        it = apidoc.describe("GET", r"^/api/econ/wes/table$", wes.h_table)
        self.assertTrue({"country", "node", "source", "breakdown", "tr", "from", "to", "freq"} <= set(it["params_doc"]))

    @unittest.skipUnless("wes" in ai_exposure.ROUTES, "ai_exposure wiring for wes is added by the lead")
    def test_ai_exposure_public(self):
        for pattern, _ in wes.ROUTES_GET:
            self.assertEqual(ai_exposure.ROUTES["wes"].get(pattern), ai_exposure.PUBLIC, pattern)
        self.assertEqual(ai_exposure.KV.get("wes"), ai_exposure.PUBLIC)


if __name__ == "__main__":
    unittest.main()
