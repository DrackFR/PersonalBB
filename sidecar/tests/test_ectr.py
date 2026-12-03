from _isolation import TMP as _TMP  # noqa: F401  (must come before personalbb_worker)

"""ECTR (trade): OECD TiVA / BIMTS / IMTS, IMF IMTS, Census and Comex Stat parsing, the value-added Sankey (nodes,
links, top N + Other, EU27 node, sector split formula), Latest totals, history ranking, concentration (HHI) and the
background "loading" answer. No network: every payload is inline, shaped like the live answers of 2026-12-03."""

import io
import json
import threading
import unittest
import zipfile
from unittest import mock
from xml.sax.saxutils import escape

from personalbb_worker import ai_exposure, config, ectr, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import census_trade, imf_imts, oecd_tiva as tiva

HEAD = "DATAFLOW,MEASURE,IMPORTING_AREA,VALUE_ADDED_SOURCE_AREA,EXPORTING_AREA,EXPORTING_ACTIVITY,UNIT_MEASURE,FREQ,TIME_PERIOD,OBS_VALUE,UNIT_MULT"
DF = "OECD.STI.PIE:DSD_TIVA_IMGRVA@DF_IMGRVA(1.2)"


def _imgrva(rows, year=2024, importer="USA", va="CHN"):
    return (HEAD + "\n" + "\n".join(f"{DF},IMGRVA,{importer},{va},{e},{k},USD,A,{year},{v},6" for e, k, v in rows)).encode()


# China's value added in US imports (USD mn) — a small cube with the live cube's shape
CUBE = [("CHN", "C26", 100), ("CHN", "C27", 50), ("CHN", "C13T15", 40), ("CHN", "G", 70), ("MEX", "C29", 30), ("MEX", "C26", 20),
        ("VNM", "C26", 15), ("DEU", "C29", 10), ("FRA", "C29", 6), ("KOR", "C26", 8), ("JPN", "C28", 6),
        ("W", "C26", 9999), ("EU27_2020", "C29", 16)]  # aggregates must never be added to their members
AREAS = {"W": "World", "OECD": "OECD", "WXOECD": "Non-OECD economies", "USA": "United States", "CHN": "China (People’s Republic of)",
         "MEX": "Mexico", "VNM": "Viet Nam", "DEU": "Germany", "FRA": "France", "KOR": "Korea", "JPN": "Japan",
         "EU27_2020": "European Union (27 countries from 01/02/2020)"}
STRUCT = {"data": {
    "dataflows": [{"id": "DSD_TIVA_IMGRVA@DF_IMGRVA", "version": "1.2",
                   "name": "Trade in Value Added (TiVA) 2026 edition: Origin of value added in gross imports"}],
    "codelists": [{"id": "CL_AREA", "codes": [{"id": c, "name": n, **({"parent": "WXOECD"} if c in ("CHN", "VNM") else {})}
                                              for c, n in AREAS.items()]},
                  {"id": "CL_ACTIVITY_ISIC4", "codes": [{"id": k, "name": f"Activity {k}"} for k in ["_T", "C", "C26_27"] + tiva.LEAVES]}],
    "contentConstraints": [
        {"id": "CR_A", "type": "Actual", "cubeRegions": [{"keyValues": [
            {"id": "TIME_PERIOD", "timeRange": {"startPeriod": {"period": "1995-01-01T00:00:00"}, "endPeriod": {"period": "2024-12-31T00:00:00"}}}]}]},
        {"id": "CR", "type": "Allowed", "cubeRegions": [{"keyValues": [
            {"id": "IMPORTING_AREA", "values": list(AREAS)},
            {"id": "EXPORTING_ACTIVITY", "values": ["_T", "C", "C26_27"] + tiva.LEAVES}]}]}]}}
YEARS_CSV = _imgrva([("W", "_T", 1), ("W", "_T", 2)], 2023).replace(b"USD,A,2023,2,6", b"USD,A,2024,2,6")


def fake_oecd(calls):
    def get(url, source, timeout=60, headers=None):
        calls.append((url, headers or {}))
        if "/dataflow/" in url:
            return json.dumps(STRUCT).encode()
        if "IMGRVA.USA.CHN.W._T.USD.A" in url:
            return YEARS_CSV
        if "/IMGRVA.USA.CHN.." in url:
            return _imgrva(CUBE)
        raise SourceError("OECD", "not found", 404)
    return get


def _clear():
    store.db().execute("DELETE FROM kv WHERE k LIKE 'ectr:%'")
    store.db().commit()
    ectr._jobs.clear()


class Base(unittest.TestCase):
    def setUp(self):
        _clear()
        self.p = [mock.patch.object(config, "MODE", "live"), mock.patch.object(ectr, "WAIT", 30.0)]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        _clear()


# ------------------------------------------------------------------ pure helpers

class Taxonomy(unittest.TestCase):
    def test_leaves_groups_sections_and_aggregates_are_consistent(self):
        self.assertEqual(len(tiva.LEAVES), 50)
        self.assertEqual(len(tiva.GOODS), 27)
        self.assertEqual(sorted(ectr.GROUP_OF), sorted(tiva.LEAVES))  # each leaf in exactly one display group
        self.assertEqual(sum(len(g[3]) for g in ectr.GROUPS), 50)
        self.assertEqual(sorted(tiva.SECTION_OF), sorted(tiva.LEAVES))
        for agg, leaves in tiva.AGG.items():
            self.assertTrue(set(leaves) <= set(tiva.LEAVES), agg)
        self.assertEqual(tiva.leaves_of("C26_27"), ["C26", "C27"])
        self.assertEqual(tiva.AGG["INFO"], ["C26", "J58T60", "J61", "J62_63"])
        self.assertEqual({ectr.broad_of(k) for k in tiva.GOODS}, {"AGR", "MIN", "MAN"})
        self.assertEqual(set(ectr.LEAF_SHORT), set(tiva.LEAVES))
        with self.assertRaises(KeyError):
            tiva.leaves_of("NOPE")

    def test_csv_parsing_scales_units_and_refuses_other_formats(self):
        head, rows = tiva.parse_csv(b"\xef\xbb\xbfREF_AREA,TIME_PERIOD,OBS_VALUE,UNIT_MULT\nUSA,2026-09,209.115,9\nBRA,2026-09,,9\n")
        got = list(tiva.rows_by(head, rows, ["REF_AREA"]))
        self.assertEqual(got[0][0], ("USA",))
        self.assertAlmostEqual(got[0][2], 209115.0)  # billions → millions
        self.assertIsNone(got[1][2])  # empty is missing, never zero
        self.assertEqual(list(tiva.rows_by([], [], ["REF_AREA"])), [])  # 404 = empty answer
        with self.assertRaises(SourceError):
            tiva.parse_csv(b"<html>maintenance</html>")
        with self.assertRaises(SourceError):
            list(tiva.rows_by(head, rows, ["COUNTERPART_AREA"]))

    def test_concentration_hhi_and_bands(self):
        c = ectr.concentration({"A": 50, "B": 30, "C": 20, "D": 0, "E": None})
        self.assertAlmostEqual(c["hhi"], 3800)
        self.assertEqual(c["n"], 3)
        self.assertAlmostEqual(c["top3"], 100)
        self.assertEqual(ectr.hhi_band(750)["code"], "unconcentrated")
        self.assertEqual(ectr.hhi_band(1500)["code"], "moderate")
        self.assertEqual(ectr.hhi_band(3800)["code"], "high")
        self.assertIsNone(ectr.concentration({})["hhi"])

    def test_totals_block_mom_on_adjusted_yoy_and_ytd_on_unadjusted(self):
        sa_x = {"2026-08": 200.0, "2026-09": 210.0}
        sa_m = {"2026-08": 300.0, "2026-09": 330.0}
        n_x = {"2025-01": 90.0, "2025-02": 100.0, "2026-01": 99.0, "2026-02": 110.0, "2025-09": 180.0, "2026-09": 216.0}
        n_m = {"2025-01": 100.0, "2025-02": 100.0, "2026-01": 120.0, "2026-02": 130.0, "2025-09": 250.0, "2026-09": 300.0}
        t = ectr.totals_block(sa_x, sa_m, n_x, n_m)
        self.assertEqual(t["period"], "2026-09")
        self.assertTrue(t["adjusted"])
        self.assertEqual(t["exports"]["mom_pct"], 5.0)
        self.assertEqual(t["exports"]["yoy_pct"], 20.0)
        self.assertIsNone(t["exports"]["ytd"])  # 2026-03..08 missing: no YTD rather than a partial sum
        self.assertEqual(t["balance"]["value"], -120.0)
        self.assertEqual(t["balance"]["yoy_change"], (216.0 - 300.0) - (180.0 - 250.0))  # not adjusted, same month
        feb = ectr.totals_block({}, {}, {"2025-01": 90.0, "2025-02": 100.0, "2026-01": 99.0, "2026-02": 110.0},
                                {"2025-01": 100.0, "2025-02": 100.0, "2026-01": 120.0, "2026-02": 130.0})
        self.assertFalse(feb["adjusted"])
        self.assertEqual(feb["exports"]["ytd"], 209.0)
        self.assertEqual(feb["exports"]["ytd_prior"], 190.0)
        self.assertEqual(feb["balance"]["ytd"], 209.0 - 250.0)
        self.assertIsNone(ectr.totals_block({}, {}, {}, {}))

    def test_area_and_parameter_parsing(self):
        self.assertEqual(ectr.area_label("USA"), ("US", "EUA"))
        self.assertEqual(ectr.area_label("EU27_2020"), ("EU27", "UE27"))
        self.assertEqual(ectr.area_label("DEU")[1], "Alemanha")
        self.assertEqual(ectr.iso3_of("br", "USA"), "BRA")
        self.assertEqual(ectr.iso3_of(None, "USA"), "USA")
        with self.assertRaises(ValueError):
            ectr.iso3_of("Atlantis", "USA")
        p = ectr.va_params({"importer": "us", "va": "cn", "cols": "imp,exp,va"})
        self.assertEqual((p["importer"], p["va"], p["exporter"], p["cols"]), ("USA", "CHN", "ALL", ["va", "exp", "imp"]))
        for bad in ({"cols": "va"}, {"cols": "va,zzz"}, {"top": "0"}, {"top": "99"}, {"industry": "C26;DROP"}):
            with self.assertRaises(ValueError, msg=bad):
                ectr.va_params(bad)
        # publisher spellings dsetgeo does not know still get a code; unknown names stay None (row keeps its name)
        self.assertEqual(ectr._iso_of_name("Democratic Republic of Congo"), "COD")
        self.assertEqual(ectr._iso_of_name("Cote D'Ivore"), "CIV")
        self.assertEqual(ectr._iso_of_name("Mexico"), "MEX")
        self.assertIsNone(ectr._iso_of_name("Atlantis"))


# ------------------------------------------------------------------ Value Added – Flows

class ValueAddedFlows(Base):
    def test_sankey_from_the_imgrva_cube(self):
        calls = []
        with mock.patch.object(tiva, "get_bytes", fake_oecd(calls)):
            r = ectr.h_va({"importer": "USA", "va": "CHN", "top": "3"})
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["title"], "Value Added From China Embedded in US's Imports of All Goods")
        self.assertEqual(r["year"], 2024)
        self.assertEqual(r["years_available"], [2023, 2024])
        self.assertEqual(r["total"], 285.0)  # goods only (G left out), aggregates W / EU27_2020 never added
        nodes = {n["id"]: n for n in r["nodes"]}
        self.assertEqual(nodes["exp:CHN"]["value"], 190.0)
        self.assertEqual(nodes["exp:EU27_2020"]["value"], 16.0)  # DEU + FRA as one node
        self.assertEqual(nodes["exp:EU27_2020"]["members"], ["DEU", "FRA"])
        self.assertEqual(nodes["exp:OTHER"]["value"], 29.0)  # VNM + KOR + JPN
        self.assertNotIn("exp:VNM", nodes)
        self.assertEqual(nodes["ind:ELEC"]["value"], 193.0)
        self.assertEqual(nodes["ind:OTHER"]["label"], "Other Small Value Goods")
        self.assertEqual(nodes["ind:OTHER"]["value"], 6.0)
        self.assertEqual([n["code"] for n in r["nodes"] if n["col"] == "exp"], ["CHN", "MEX", "OTHER", "EU27_2020"])  # by value
        # every column sums to the total, every inner node passes on what it receives
        for col in ("va", "exp", "ind", "imp"):
            self.assertAlmostEqual(sum(n["value"] for n in r["nodes"] if n["col"] == col), 285.0, places=6)
        for nid, n in nodes.items():
            if n["col"] in ("exp", "ind"):
                inflow = sum(lk["value"] for lk in r["links"] if lk["target"] == nid)
                outflow = sum(lk["value"] for lk in r["links"] if lk["source"] == nid)
                self.assertAlmostEqual(inflow, outflow, places=6)
                self.assertAlmostEqual(inflow, n["value"], places=6)
        self.assertIn("PersonalBB", r["source"])
        self.assertIn("OECD TiVA", r["source"])
        url, headers = next(c for c in calls if "/IMGRVA.USA.CHN.." in c[0])
        self.assertTrue(url.startswith("https://sdmx.oecd.org/sti-public/rest/data/OECD.STI.PIE,DSD_TIVA_IMGRVA@DF_IMGRVA,/"))
        self.assertIn("startPeriod=2024&endPeriod=2024", url)
        self.assertIn("csv", headers.get("Accept", ""))
        # a second view of the same cube is served from the kv cache (no new data call)
        n_before = len(calls)
        with mock.patch.object(tiva, "get_bytes", fake_oecd(calls)):
            r2 = ectr.h_va({"importer": "USA", "va": "CHN", "top": "5", "eu": "0"})
        self.assertEqual(len(calls), n_before)
        self.assertIn("exp:DEU", {n["id"] for n in r2["nodes"]})

    def test_unknown_codes_and_years_are_400_not_502(self):
        with mock.patch.object(tiva, "get_bytes", fake_oecd([])):
            with self.assertRaises(ValueError):
                ectr.h_va({"importer": "XXX"})
            with self.assertRaises(ValueError):
                ectr.h_va({"year": "2019"})
            with self.assertRaises(ValueError):
                ectr.h_va({"va": "ALL", "exporter": "ALL"})
            with self.assertRaises(ValueError):
                ectr.h_va({"industry": "Z99"})

    def test_value_added_sector_split_formula(self):
        """VA(c,s,e,k,i) = EXGRVA(c,s,e,k) × IMGRVA(i,c,e,k) / EXGRVA(c,_T,e,k); Other uses each exporter's section mix."""
        i26, i29 = tiva.LEAVES.index("C26"), tiva.LEAVES.index("C29")
        cube = {"leaves": tiva.LEAVES, "areas": {"MEX": [None] * 50, "VNM": [None] * 50}}
        cube["areas"]["MEX"][i29] = 100.0
        cube["areas"]["VNM"][i26] = 40.0
        sp = [0.0] * 50
        sp[i26], sp[i29] = 30.0, 10.0  # China's C26 and C29 value added in Mexico's C29 exports to the world
        sec = [0.0] * 50
        sec[i26] = 1.0  # Viet Nam's manufacturing exports: all of China's VA from C26
        st = tiva.parse_structure(STRUCT)
        with mock.patch.object(tiva, "structure", return_value=(st, "2026-12-03T00:00:00+00:00", False)), \
                mock.patch.object(tiva, "years", return_value=[2024]), \
                mock.patch.object(tiva, "cube", return_value=(cube, "2026-12-03T00:00:00+00:00", False)), \
                mock.patch.object(tiva, "split", return_value=({"areas": {"MEX": {"C29": sp}}}, "2026-12-03T00:00:00+00:00", False)) as split, \
                mock.patch.object(tiva, "split_sections", return_value=({"areas": {"VNM": {"C": sec}}}, "2026-12-03T00:00:00+00:00", False)):
            r = ectr.h_va({"importer": "USA", "va": "CHN", "top": "1", "cols": "va,vasec,vaind,exp,ind,imp"})
        self.assertEqual(split.call_args[0][1], ["MEX"])
        nodes = {n["id"]: n["value"] for n in r["nodes"]}
        self.assertEqual(r["total"], 140.0)
        self.assertEqual(nodes["vaind:ELEC"], 75.0 + 40.0)  # 100 × 30/40 from MEX + all of VNM ("Other")
        self.assertEqual(nodes["vaind:OTHER"], 25.0)  # 100 × 10/40 (TRAN, outside the top 1)
        self.assertEqual(nodes["vasec:MAN"], 140.0)
        self.assertTrue(any("approxim" in n for n in r["notes"]))
        # a value-added industry group node carries its TiVA leaves (ELEC is not a TiVA code: the UI maps the leaves)
        by_id = {n["id"]: n for n in r["nodes"]}
        self.assertEqual(by_id["vaind:ELEC"]["leaves"], [k for k in tiva.LEAVES if ectr.GROUP_OF.get(k) == "ELEC"])
        self.assertNotIn("leaves", by_id["vaind:OTHER"])

    def _eu_cube(self, **q):
        i29 = tiva.LEAVES.index("C29")
        cube = {"leaves": tiva.LEAVES, "areas": {a: [None] * 50 for a in ("DEU", "FRA", "ITA", "CHN", "EU27_2020")}}
        for a, v in (("DEU", 100.0), ("FRA", 5.0), ("ITA", 3.0), ("CHN", 7.0), ("EU27_2020", 50.0)):
            cube["areas"][a][i29] = v
        st = tiva.parse_structure(STRUCT)
        with mock.patch.object(tiva, "structure", return_value=(st, "2026-12-03T00:00:00+00:00", False)), \
                mock.patch.object(tiva, "years", return_value=[2024]), \
                mock.patch.object(tiva, "cube", return_value=(cube, "2026-12-03T00:00:00+00:00", False)):
            return ectr.h_va({"importer": "USA", "industry": "C29", **q})

    def test_chosen_eu_country_keeps_its_own_node(self):
        # the value-added country's direct exports are not merged into the EU27 node
        r = self._eu_cube(va="DEU")
        nodes = {n["id"]: n for n in r["nodes"]}
        self.assertEqual(nodes["exp:DEU"]["value"], 100.0)
        self.assertEqual(nodes["exp:EU27_2020"]["value"], 8.0)
        self.assertEqual(nodes["exp:EU27_2020"]["members"], ["FRA", "ITA"])
        self.assertEqual(nodes["exp:EU27_2020"]["label"], "EU27 (other members)")
        # nor the exporter's own domestic value added
        r = self._eu_cube(va="ALL", exporter="DEU")
        nodes = {n["id"]: n for n in r["nodes"]}
        self.assertEqual(nodes["va:DEU"]["value"], 100.0)
        self.assertEqual(nodes["va:EU27_2020"]["members"], ["FRA", "ITA"])
        # with no EU country chosen, the EU27 node keeps every member and its plain name
        r = self._eu_cube(va="CHN")
        nodes = {n["id"]: n for n in r["nodes"]}
        self.assertEqual(nodes["exp:EU27_2020"]["members"], ["DEU", "FRA", "ITA"])
        self.assertEqual(nodes["exp:EU27_2020"]["label"], "EU27")
        self.assertNotIn("rest", nodes["exp:EU27_2020"])

    def test_eu27_other_members_use_their_own_mix_and_gross_exports(self):
        """'EU27 (other members)' must not take the EU27_2020 aggregate's mix or MAINLV figures: they include the kept
        member (here the value-added country's own direct exports)."""
        i29 = tiva.LEAVES.index("C29")
        cube = {"leaves": tiva.LEAVES, "areas": {a: [None] * 50 for a in ("DEU", "FRA", "ITA", "CHN", "EU27_2020")}}
        for a, v in (("DEU", 100.0), ("FRA", 5.0), ("ITA", 3.0), ("CHN", 7.0), ("EU27_2020", 50.0)):
            cube["areas"][a][i29] = v

        def one(leaf):
            row = [0.0] * 50
            row[tiva.LEAVES.index(leaf)] = 1.0
            return {"C29": row}
        sp = {"areas": {"DEU": one("C29"), "CHN": one("C29"), "FRA": one("C26"), "ITA": one("C28"), "EU27_2020": one("C20")}}
        ml = {"EXGR": {"EU27_2020": {"_T": 600.0}, "DEU": {"_T": 400.0}, "FRA": {"_T": 120.0}, "ITA": {"_T": 80.0},
                       "CHN": {"_T": 70.0}},
              "EXGR_DVA": {"EU27_2020": {"_T": 500.0}, "DEU": {"_T": 300.0}, "FRA": {"_T": 90.0}, "ITA": {"_T": 60.0},
                           "CHN": {"_T": 63.0}}}
        st = tiva.parse_structure(STRUCT)
        ts = "2026-12-03T00:00:00+00:00"
        with mock.patch.object(tiva, "structure", return_value=(st, ts, False)), \
                mock.patch.object(tiva, "years", return_value=[2024]), \
                mock.patch.object(tiva, "cube", return_value=(cube, ts, False)), \
                mock.patch.object(tiva, "split", return_value=(sp, ts, False)) as split, \
                mock.patch.object(tiva, "mainlv", return_value=(ml, ts, False)) as mainlv:
            r = ectr.h_vasectors({"importer": "USA", "va": "DEU", "industry": "ALL"})
        # each remaining member's own leaf mix, weighed by its flow: no EU27_2020 request, no C20
        self.assertNotIn("EU27_2020", split.call_args[0][1])
        self.assertTrue({"FRA", "ITA"} <= set(split.call_args[0][1]))
        by_s = {x["code"]: x["value"] for x in r["by_sector"]}
        self.assertEqual(by_s, {"C29": 107.0, "C26": 5.0, "C28": 3.0})
        self.assertFalse(any("EU27's extra-EU exports" in n for n in r["notes"]))
        # gross exports, DVA and FVA of FRA + ITA, not of the whole EU27 (which holds Germany's 400)
        self.assertNotIn("EU27_2020", mainlv.call_args[0][1])
        rows = {x["code"]: x for x in r["by_exporter"]}
        eu = rows["EU27_2020"]
        self.assertEqual(eu["label"], "EU27 (other members)")
        self.assertEqual((eu["value"], eu["gross_exports"], eu["va_content_pct"]), (8.0, 200.0, 4.0))
        self.assertEqual((eu["dva"], eu["dva_pct"], eu["fva"], eu["fva_pct"]), (150.0, 75.0, 50.0, 25.0))
        self.assertEqual(rows["DEU"]["gross_exports"], 400.0)
        # the Sankey node is flagged: no area code stands for it (EU27_2020 would bring Germany back)
        r = self._eu_cube(va="DEU")
        self.assertTrue({n["id"]: n for n in r["nodes"]}["exp:EU27_2020"]["rest"])

    def test_aggregate_exporter_mix_is_labelled_an_approximation(self):
        i29 = tiva.LEAVES.index("C29")
        cube = {"leaves": tiva.LEAVES, "areas": {"OECD": [None] * 50}}
        cube["areas"]["OECD"][i29] = 100.0
        sp = [0.0] * 50
        sp[i29] = 1.0
        st = tiva.parse_structure(STRUCT)
        with mock.patch.object(tiva, "structure", return_value=(st, "2026-12-03T00:00:00+00:00", False)), \
                mock.patch.object(tiva, "years", return_value=[2024]), \
                mock.patch.object(tiva, "cube", return_value=(cube, "2026-12-03T00:00:00+00:00", False)), \
                mock.patch.object(tiva, "split", return_value=({"areas": {"OECD": {"C29": sp}}}, "2026-12-03T00:00:00+00:00", False)):
            r = ectr.h_va({"importer": "USA", "va": "CHN", "exporter": "OECD", "cols": "va,vasec,exp,imp"})
        self.assertEqual(r["total"], 100.0)
        self.assertTrue(any("aggregate exporter (OECD)" in n and "approximation" in n for n in r["notes"]))

    def test_va_sector_needs_one_source_country(self):
        st = tiva.parse_structure(STRUCT)
        with mock.patch.object(tiva, "structure", return_value=(st, "x", False)), mock.patch.object(tiva, "years", return_value=[2024]):
            with self.assertRaises(ValueError):
                ectr.h_va({"va": "ALL", "exporter": "MEX", "va_sector": "C"})


# ------------------------------------------------------------------ background answers

class Background(Base):
    def test_loading_then_result_and_errors(self):
        gate = threading.Event()

        def slow():
            gate.wait(5)
            return {"status": "ok", "x": 1}
        first = ectr.answer("t|slow", slow, wait=0.05)
        self.assertEqual(first["status"], "loading")
        gate.set()
        self.assertEqual(ectr.answer("t|slow", slow, wait=5)["x"], 1)

        def broken():
            raise SourceError("OECD", "HTTP 503", 503)
        with self.assertRaises(SourceError) as cm:
            ectr.answer("t|broken", broken, wait=5)
        self.assertEqual(cm.exception.source, "OECD")
        calls = []
        with self.assertRaises(SourceError):  # not retried before RETRY_AFTER
            ectr.answer("t|broken", lambda: calls.append(1) or {}, wait=5)
        self.assertEqual(calls, [])

        def bad():
            raise ValueError("ano / year")
        with self.assertRaises(ValueError):
            ectr.answer("t|bad", bad, wait=5)

    def test_fixtures_mode_is_offline(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            with self.assertRaises(SourceError):
                ectr.h_va({})


# ------------------------------------------------------------------ IMF, Census, Comex Stat

IMF_CSV = (b"DATAFLOW,COUNTRY,INDICATOR,COUNTERPART_COUNTRY,FREQUENCY,TIME_PERIOD,OBS_VALUE,SCALE\n"
           b"IMF.STA:IMTS(1.0.0),USA,MG_CIF_USD,CHN,A,2023,427229201000,\n"
           b"IMF.STA:IMTS(1.0.0),USA,MG_CIF_USD,CHN,A,2024,438947386145,\n"
           b"IMF.STA:IMTS(1.0.0),USA,XG_FOB_USD,CHN,A,2024,143545739507,\n"
           b"IMF.STA:IMTS(1.0.0),USA,XG_FOB_USD,CHN,A,2023,147805636000,\n"
           b"IMF.STA:IMTS(1.0.0),USA,TBG_USD,CHN,A,2024,-295401646638,\n")


def _partners_csv(freq="A"):
    rows = []
    vals = {"G001": (2000, 3000, 1900, 2900), "MEX": (330, 500, 320, 480), "CAN": (350, 420, 340, 430), "CHN": (140, 440, 150, 430),
            "G998": (370, 600, 360, 580), "TX399": (1, 1, 1, 1)}
    for code, (x24, m24, x23, m23) in vals.items():
        for y, x, m in ((2024, x24, m24), (2023, x23, m23)):
            rows.append(f"IMF.STA:IMTS(1.0.0),USA,XG_FOB_USD,{code},{freq},{y},{x * 1e9:.0f},")
            rows.append(f"IMF.STA:IMTS(1.0.0),USA,MG_CIF_USD,{code},{freq},{y},{m * 1e9:.0f},")
    return ("DATAFLOW,COUNTRY,INDICATOR,COUNTERPART_COUNTRY,FREQUENCY,TIME_PERIOD,OBS_VALUE,SCALE\n" + "\n".join(rows)).encode()


class Imf(Base):
    def test_parse_and_pair_in_usd_million(self):
        rows = imf_imts.parse(IMF_CSV)
        self.assertEqual(rows[0][:4], ("USA", "MG_CIF_USD", "CHN", "2023"))
        self.assertEqual(imf_imts.period_key("2026-M07"), "2026-07")
        self.assertTrue(imf_imts.is_country("CHN"))
        self.assertFalse(imf_imts.is_country("G001"))
        with self.assertRaises(SourceError):
            imf_imts.parse(b"<html/>")
        with mock.patch.object(imf_imts, "get_bytes", return_value=IMF_CSV) as g:
            d, _, _ = imf_imts.pair("USA", "CHN", "A")
        self.assertAlmostEqual(d["MG_CIF_USD"]["2024"], 438947.386145)  # plain USD → USD million
        url = g.call_args[0][0]
        self.assertTrue(url.startswith("https://api.imf.org/external/sdmx/2.1/data/IMF.STA,IMTS/USA."))
        self.assertIn("detail=dataonly", url)

    def test_history_series_and_partner_ranking(self):
        def get(url, source, timeout=60, headers=None):
            return IMF_CSV if ".CHN.A" in url else _partners_csv()
        with mock.patch.object(imf_imts, "get_bytes", side_effect=get):
            r = ectr.h_history({"reporter": "USA", "partner": "CHN", "flow": "M"})
        self.assertEqual(r["series"][-1], {"period": "2024", "exports": 143545.74, "imports": 438947.386, "balance": -295401.647,
                                           "value": 438947.386})
        self.assertEqual(r["summary"]["yoy_pct"], 2.74)
        rk = r["ranking"]
        self.assertEqual(rk["years"], ["2023", "2024"])
        self.assertEqual([x["iso3"] for x in rk["rows"]], ["MEX", "CHN", "CAN"])  # imports 2024; groups G998/TX399 left out
        self.assertEqual(rk["rows"][0]["ranks"], [1, 1])
        self.assertEqual(rk["rows"][0]["shares"][-1], round(500 / 3000 * 100, 2))
        with self.assertRaises(ValueError):
            ectr.h_history({"flow": "Z"})


def _xlsx(rows) -> bytes:
    def ref(c, r):
        s = ""
        c += 1
        while c:
            c, rem = divmod(c - 1, 26)
            s = chr(65 + rem) + s
        return f"{s}{r}"
    body = []
    for r, row in enumerate(rows, 1):
        cells = "".join(f'<c r="{ref(c, r)}" t="inlineStr"><is><t>{escape(v)}</t></is></c>' if isinstance(v, str)
                        else f'<c r="{ref(c, r)}"><v>{v}</v></c>' for c, v in enumerate(row))
        body.append(f'<row r="{r}">{cells}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns} xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                                      '<sheets><sheet name="country" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                                 '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {ns}><sheetData>{"".join(body)}</sheetData></worksheet>')
    return buf.getvalue()


MONTHS = census_trade.MONTHS
CENSUS_HEAD = ["year", "CTY_CODE", "CTYNAME"] + [f"I{m}" for m in MONTHS] + ["IYR"] + [f"E{m}" for m in MONTHS] + ["EYR"]


def _census_rows():
    def row(year, code, name, imp, exp):
        return [str(year), code, name] + imp + [sum(imp)] + exp + [sum(exp)]
    full = [10.0] * 12
    part = [12.0, 12.0, 12.0] + [0.0] * 9  # 2026: Jan-Mar published, the rest written as 0
    return [CENSUS_HEAD,
            row(2025, "0015", "World, Not Seasonally Adjusted", [100.0] * 12, [60.0] * 12),
            row(2026, "0015", "World, Not Seasonally Adjusted", [110.0, 110.0, 110.0] + [0.0] * 9, [70.0, 70.0, 70.0] + [0.0] * 9),
            row(2025, "0003", "European Union", full, full),
            row(2026, "0003", "European Union", part, part),
            row(2025, "5700", "China", [30.0] * 12, [5.0] * 12),
            row(2026, "5700", "China", [25.0, 25.0, 24.0] + [0.0] * 9, [6.0, 6.0, 6.0] + [0.0] * 9),
            row(2025, "2010", "Mexico", [40.0] * 12, [20.0] * 12),
            row(2026, "2010", "Mexico", [45.0, 45.0, 50.0] + [0.0] * 9, [22.0, 22.0, 25.0] + [0.0] * 9)]


class CensusComex(Base):
    def test_census_workbook_drops_unpublished_zero_months(self):
        d = census_trade.parse(_xlsx(_census_rows()))
        self.assertEqual(d["latest"], "2026-03")
        cn = d["countries"]["5700"]
        self.assertEqual(cn["I"]["2026-03"], 24.0)
        self.assertNotIn("2026-04", cn["I"])  # a 0 written for an unpublished month is not data
        self.assertEqual(len(cn["I"]), 15)
        with self.assertRaises(SourceError):
            census_trade.parse(_xlsx([["foo", "bar"], [1.0, 2.0]]))

    def test_latest_usa_partners_from_census_and_totals_from_oecd(self):
        imts = ("DATAFLOW,REF_AREA,COUNTERPART_AREA,TRADE_FLOW,PRODUCT_TYPE,FREQ,UNIT_MEASURE,ADJUSTMENT,TRANSFORMATION,TIME_PERIOD,OBS_VALUE,OBS_STATUS,UNIT_MULT\n"
                + "\n".join(f"OECD.SDD.TPS:DSD_IMTS@DF_IMTS(1.0),USA,W,{f},C,M,USD_EXC,{a},N,{p},{v},A,9"
                            for f, a, p, v in [("X", "Y", "2026-02", 0.07), ("X", "Y", "2026-03", 0.0735), ("M", "Y", "2026-02", 0.11),
                                               ("M", "Y", "2026-03", 0.121), ("X", "N", "2026-03", 0.07), ("M", "N", "2026-03", 0.11),
                                               ("X", "N", "2025-03", 0.06), ("M", "N", "2025-03", 0.1)])).encode()
        with mock.patch.object(census_trade, "get_bytes", return_value=_xlsx(_census_rows())), \
                mock.patch.object(tiva, "get_bytes", return_value=imts):
            r = ectr.h_latest({"country": "US"})
        self.assertEqual(r["as_of"], {"totals": "2026-03", "partners": "2026-03"})
        t = r["totals"]
        self.assertTrue(t["adjusted"])
        self.assertEqual(t["exports"]["value"], 73.5)
        self.assertEqual(t["exports"]["mom_pct"], 5.0)
        self.assertEqual(t["imports"]["yoy_pct"], 10.0)
        rows = r["partners"]["rows"]
        self.assertEqual([x["iso3"] for x in rows], ["MEX", "CHN"])
        self.assertEqual(rows[0]["imports"], 50.0)
        self.assertEqual(rows[0]["share_imports"], round(50 / 110 * 100, 2))
        self.assertEqual(rows[1]["imports_yoy_pct"], -20.0)
        self.assertEqual(r["partners"]["groups"][0]["code"], "EU")
        self.assertEqual(r["errors"], [])

    def test_latest_brazil_from_comex_stat_when_oecd_has_nothing(self):
        def post(url, body, source, timeout=90, headers=None, idempotent=False):
            self.assertIn("language=en", url)
            self.assertEqual(body["details"], ["country"])
            if body["flow"] == "export":
                return {"data": {"list": [{"year": "2026", "monthNumber": "10", "country": "China", "metricFOB": "8585933742"},
                                          {"year": "2026", "monthNumber": "09", "country": "China", "metricFOB": "7837569678"},
                                          {"year": "2026", "monthNumber": "10", "country": "United States", "metricFOB": "4316036862"},
                                          {"year": "2026", "monthNumber": "09", "country": "United States", "metricFOB": "3509035033"}]}}
            return {"data": {"list": [{"year": "2026", "monthNumber": "10", "country": "China", "metricFOB": "7528300000"},
                                      {"year": "2026", "monthNumber": "09", "country": "China", "metricFOB": "7000000000"},
                                      {"year": "2026", "monthNumber": "10", "country": "United States", "metricFOB": "5104100000"},
                                      {"year": "2026", "monthNumber": "09", "country": "United States", "metricFOB": "5000000000"}]}}
        with mock.patch.object(ectr, "post_json", side_effect=post), \
                mock.patch.object(tiva, "get_bytes", side_effect=SourceError("OECD", "no records", 404)):
            r = ectr.h_latest({"country": "BRA"})
        self.assertEqual(r["partners"]["period"], "2026-10")
        self.assertEqual(r["partners"]["rows"][0]["iso3"], "CHN")
        self.assertEqual(r["partners"]["rows"][0]["exports"], 8585.9)
        self.assertFalse(r["totals"]["adjusted"])  # Comex Stat totals, not adjusted, said in the notes
        self.assertEqual(r["totals"]["exports"]["value"], round((8585933742 + 4316036862) / 1e6, 1))
        self.assertTrue(any("not seasonally adjusted" in n for n in r["notes"]))

    def test_brazil_in_january_still_has_year_ago_and_ytd(self):
        """In January the latest Comex Stat month is last December: the window must reach two calendar years back."""
        periods = []

        def post(url, body, source, timeout=90, headers=None, idempotent=False):
            periods.append((body["period"]["from"], body["period"]["to"]))
            rows = [{"year": str(y), "monthNumber": f"{m:02d}", "country": "China",
                     "metricFOB": str((200 if y == 2026 else 100) * 1_000_000)}
                    for y in (2025, 2026) for m in range(1, 13)
                    if f"{y}-{m:02d}" >= body["period"]["from"]]
            return {"data": {"list": rows}}

        class Jan(ectr.date):
            @classmethod
            def today(cls):
                return cls(2027, 1, 10)

        with mock.patch.object(ectr, "date", Jan), mock.patch.object(ectr, "post_json", side_effect=post), \
                mock.patch.object(tiva, "get_bytes", side_effect=SourceError("OECD", "no records", 404)):
            r = ectr.h_latest({"country": "BRA"})
        self.assertEqual(periods[0], ("2025-01", "2027-01"))
        self.assertEqual(r["partners"]["period"], "2026-12")
        row = r["partners"]["rows"][0]
        self.assertEqual(row["exports_yoy_pct"], 100.0)
        self.assertEqual(row["ytd_exports_pct"], 100.0)


# ------------------------------------------------------------------ concentration

BIMTS_HEAD = "DATAFLOW,REF_AREA,COUNTERPART_AREA,TRADE_FLOW,PRODUCT_TYPE,PRODUCT_CPA,PRODUCT_HS,FREQ,UNIT_MEASURE,ADJUSTMENT,TIME_PERIOD,OBS_VALUE,UNIT_MULT"
BIMTS_STRUCT = {"data": {"codelists": [
    {"id": "CL_PRODUCT_HS2017", "codes": [{"id": "_T", "name": "Total"}, {"id": "HS17_85", "name": "Electrical machinery and equipment; parts"},
                                          {"id": "HS17_95", "name": "Toys, games and sports requisites; parts"}, {"id": "HS17_0101", "name": "Horses"}]},
    {"id": "CL_AREA", "codes": [{"id": "MEX", "name": "Mexico"}, {"id": "CHN", "name": "China"}, {"id": "WXD", "name": "Rest of the world"}]}],
    "contentConstraints": [{"cubeRegions": [{"keyValues": [{"id": "TIME_PERIOD", "timeRange": {
        "startPeriod": {"period": "1995-01-01T00:00:00"}, "endPeriod": {"period": "2024-12-31T00:00:00"}}}]}]}]}}


def fake_bimts(url, source, timeout=60, headers=None):
    if "/dataflow/" in url:
        return json.dumps(BIMTS_STRUCT).encode()
    rows = [("MEX", "_T", 2024, 60), ("CHN", "_T", 2024, 30), ("CAN", "_T", 2024, 10), ("WXD", "_T", 2024, 5), ("W", "_T", 2024, 105),
            ("MEX", "_T", 2023, 50), ("CHN", "_T", 2023, 50),
            ("MEX", "HS17_85", 2024, 20), ("CHN", "HS17_85", 2024, 20), ("CHN", "HS17_95", 2024, 9), ("MEX", "HS17_95", 2024, 1)]
    if "._T.A." in url:
        rows = [r for r in rows if r[1] == "_T"]
    elif "endPeriod=2024" in url:
        rows = [r for r in rows if r[2] == 2024]
    return (BIMTS_HEAD + "\n" + "\n".join(f"OECD.SDD.TPS:DSD_BIMTS@DF_BIMTS_HS2017_2D(1.1),{e},USA,X,C,_Z,{hs},A,USD_EXC,B,{y},{v},6"
                                          for e, hs, y, v in rows)).encode()


class Concentration(Base):
    def test_partner_hhi_from_bimts_with_history(self):
        with mock.patch.object(tiva, "get_bytes", side_effect=fake_bimts) as g:
            r = ectr.h_concentration({"country": "USA", "flow": "M", "year": "2024"})
        self.assertEqual(r["source_id"], "bimts")
        self.assertEqual(r["total"], 100.0)  # W and WXD (rest of the world) left out
        self.assertEqual(r["hhi"], 4600.0)  # 60² + 30² + 10²
        self.assertEqual(r["hhi_band"]["code"], "high")
        self.assertEqual(r["top1"]["code"], "MEX")
        self.assertEqual(r["rows"][1]["cum_share"], 90.0)
        self.assertEqual([h["year"] for h in r["history"]], [2023, 2024])
        self.assertEqual(r["history"][0]["hhi"], 5000.0)
        self.assertTrue(any(".USA.X.C._Z._T.A.USD_EXC.B" in c[0][0] for c in g.call_args_list))  # imports = exporters' X to USA

    def test_product_view_chapter_shares_and_partner_hhi(self):
        with mock.patch.object(tiva, "get_bytes", side_effect=fake_bimts):
            r = ectr.h_concentration({"country": "USA", "flow": "M", "year": "2024", "by": "product"})
        self.assertEqual([x["code"] for x in r["rows"]], ["85", "95"])
        toys = r["rows"][1]
        self.assertEqual(toys["label"], "Toys, games and sports requisites")
        self.assertEqual(toys["top_partner"]["code"], "CHN")
        self.assertEqual(toys["top_partner"]["share"], 90.0)
        self.assertEqual(toys["partner_hhi"], 8200.0)
        self.assertEqual(r["hhi"], round((40 / 50 * 100) ** 2 + (10 / 50 * 100) ** 2))

    def test_years_outside_bimts_go_to_imf_or_fail_clearly(self):
        with mock.patch.object(tiva, "get_bytes", side_effect=fake_bimts):
            with self.assertRaises(ValueError):
                ectr.h_concentration({"country": "USA", "year": "2025", "source": "bimts"})
            with self.assertRaises(ValueError):
                ectr.h_concentration({"country": "USA", "year": "2025", "by": "product"})
        with mock.patch.object(tiva, "get_bytes", side_effect=fake_bimts), \
                mock.patch.object(imf_imts, "get_bytes", return_value=_partners_csv()):
            r = ectr.h_concentration({"country": "USA", "year": "2024", "source": "imf"})
        self.assertEqual(r["source_id"], "imf")
        self.assertEqual(r["n_partners"], 3)  # G001, G998, TX399 are groups
        self.assertEqual(r["top1"]["code"], "MEX")


# ------------------------------------------------------------------ wiring

class Wiring(unittest.TestCase):
    def test_routes_and_exposure(self):
        pats = [p for p, _ in ectr.ROUTES_GET]
        self.assertEqual(pats, [r"^/api/econ/trade/meta$", r"^/api/econ/trade/va$", r"^/api/econ/trade/vasectors$",
                                r"^/api/econ/trade/latest$", r"^/api/econ/trade/history$", r"^/api/econ/trade/concentration$"])
        for _, fn in ectr.ROUTES_GET:
            self.assertIn("q:", fn.__doc__ or "")
        classes = {p: ai_exposure.route_class(p) for p in pats}
        if any(c is None for c in classes.values()):
            self.skipTest("ai_exposure wiring for ectr not added yet (lead)")
        self.assertEqual(set(classes.values()), {ai_exposure.PUBLIC})
        self.assertEqual(ai_exposure.kv_class("ectr:tiva:v1.2:IMGRVA:USA:CHN:*:2024"), ai_exposure.PUBLIC)


if __name__ == "__main__":
    unittest.main()
