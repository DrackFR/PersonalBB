"""Eurostat (JSON-stat 2.0), OECD and BIS (SDMX-JSON 1.0) SERIES providers: period mapping, parsing, case restoration,
trimming, key validation, error paths and search.

No network: every payload below is a trimmed copy of a real answer recorded on 2026-11-09 from
ec.europa.eu/eurostat/api/dissemination, sdmx.oecd.org/public/rest and stats.bis.org/api/v1."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from personalbb_worker import store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import bis, eurostat, oecd, sdmx

# ------------------------------------------------------------------ recorded payloads

ESTAT_HICP = {
    "version": "2.0", "class": "dataset", "source": "ESTAT", "updated": "2026-11-04T11:00:00+0100",
    "label": "Harmonised index of consumer prices (HICP) - ECOICOP ver.2 - indices and rates of change, monthly data",
    "value": {"0": 1.7, "1": 1.9, "2": 2.6}, "status": {"2": "e"},
    "id": ["freq", "unit", "coicop18", "geo", "time"], "size": [1, 1, 1, 1, 3],
    "dimension": {
        "freq": {"label": "Time frequency", "category": {"index": {"M": 0}, "label": {"M": "Monthly"}}},
        "unit": {"label": "Unit of measure", "category": {"index": {"RCH_A": 0}, "label": {"RCH_A": "Annual rate of change"}}},
        "coicop18": {"label": "COICOP 2018", "category": {"index": {"TOTAL": 0}, "label": {"TOTAL": "Total"}}},
        "geo": {"label": "Geopolitical entity (reporting)", "category": {"index": {"EA": 0}, "label": {"EA": "Euro area (EA11-1999, …, EA21-2026)"}}},
        "time": {"label": "Time", "category": {"index": {"2026-01": 0, "2026-02": 1, "2026-03": 2},
                                               "label": {"2026-01": "2026-01", "2026-02": "2026-02", "2026-03": "2026-03"}}}},
}
# ert_bil_eur_d: calendar days in the time dimension, values only on TARGET days (index 0 = a holiday).
ESTAT_FX = {
    "version": "2.0", "class": "dataset", "label": "Euro/ECU exchange rates - daily data",
    "value": {"1": 1.1267, "2": 1.1224}, "id": ["freq", "statinfo", "unit", "currency", "time"], "size": [1, 1, 1, 1, 3],
    "dimension": {
        "freq": {"category": {"index": {"D": 0}, "label": {"D": "Daily"}}},
        "statinfo": {"category": {"index": {"AVG": 0}, "label": {"AVG": "Average"}}},
        "unit": {"category": {"index": {"NAC": 0}, "label": {"NAC": "National currency"}}},
        "currency": {"category": {"index": {"USD": 0}, "label": {"USD": "US dollar"}}},
        "time": {"category": {"index": {"2026-11-03": 0, "2026-11-04": 1, "2026-11-05": 2}}}},
}
ESTAT_DSD = (b'<?xml version="1.0" encoding="UTF-8"?><m:Structure xmlns:m="http://www.sdmx.org/resources/sdmxml/schemas/'
             b'v2_1/message" xmlns:s="http://www.sdmx.org/resources/sdmxml/schemas/v2_1/structure"><m:Structures>'
             b'<s:DataStructures><s:DataStructure id="PRC_HICP_MINR"><s:DataStructureComponents><s:DimensionList>'
             b'<s:Dimension id="freq" position="1"/><s:Dimension id="unit" position="2"/>'
             b'<s:Dimension id="coicop18" position="3"/><s:Dimension id="geo" position="4"/>'
             b'<s:TimeDimension id="TIME_PERIOD" position="5"/></s:DimensionList></s:DataStructureComponents>'
             b'</s:DataStructure></s:DataStructures></m:Structures></m:Structure>')
ESTAT_TOC = (
    '"title"\t"code"\t"type"\t"last update of data"\t"last table structure change"\t"data start"\t"data end"\t"values"\n'
    '"Database by themes"\t"data"\t"folder"\t" "\t" "\t" "\t" "\t\n'
    '"    Harmonised index of consumer prices (HICP) - ECOICOP ver.2 - indices and rates of change, monthly data"'
    '\t"prc_hicp_minr"\t"dataset"\t"04.11.2026"\t"04.11.2026"\t"1996-01"\t"2026-10"\t22481679\n'
    '"        Harmonised index of consumer prices (HICP) - ECOICOP ver.2 - indices and rates of change, monthly data"'
    '\t"prc_hicp_minr"\t"dataset"\t"04.11.2026"\t"04.11.2026"\t"1996-01"\t"2026-10"\t22481679\n'
    '"    HICP - monthly data (annual rate of change)"\t"prc_hicp_manr"\t"dataset"\t"06.02.2026"\t"06.02.2026"'
    '\t"1997-01"\t"2025-12"\t3511040\n'
    '"    Unemployment by sex and age - monthly data"\t"une_rt_m"\t"dataset"\t"05.11.2026"\t"05.11.2026"'
    '\t"1983-01"\t"2026-09"\t1200000\n')

OECD_CPI = {"data": {"dataSets": [{"series": {"0:0:0:0:0:0:0:0": {"attributes": [None, None, 0], "observations": {
    "0": [2.386431], "1": [2.677081], "2": [2.735085], "3": [3.012677]}}}}],
    "structure": {"name": "Consumer price indices (CPIs, HICPs), COICOP 1999", "dimensions": {"series": [
        {"id": "REF_AREA", "values": [{"id": "USA", "name": "United States"}]},
        {"id": "FREQ", "values": [{"id": "M", "name": "Monthly"}]},
        {"id": "METHODOLOGY", "values": [{"id": "N", "name": "National"}]},
        {"id": "MEASURE", "values": [{"id": "CPI", "name": "Consumer price index"}]},
        {"id": "UNIT_MEASURE", "values": [{"id": "PA", "name": "Percent per annum"}]},
        {"id": "EXPENDITURE", "values": [{"id": "_T", "name": "Total"}]},
        {"id": "ADJUSTMENT", "values": [{"id": "N", "name": "Neither seasonally adjusted nor calendar adjusted"}]},
        {"id": "TRANSFORMATION", "values": [{"id": "GY", "name": "Growth rate, over 1 year"}]}],
        # The OECD lists time periods out of order (and skips months it did not publish).
        "observation": [{"id": "TIME_PERIOD", "values": [{"id": "2026-01"}, {"id": "2025-12"}, {"id": "2025-11"},
                                                         {"id": "2025-09"}]}]},
        "attributes": {"series": [{"id": "BASE_PER", "values": []}, {"id": "DURABILITY", "values": []},
                                  {"id": "DECIMALS", "values": [{"id": "2", "name": "Two"}]}]}}}}
OECD_QNA = {"data": {"dataSets": [{"series": {"0:0:0:0:0:0:0:0:0:0:0:0:0": {"attributes": [0, None, 0, 0, 0],
                                                                            "observations": {"0": [24611077]}}}}],
    "structure": {"name": "Quarterly National Accounts (for 'Developer API')", "dimensions": {"series": [
        {"id": "FREQ", "values": [{"id": "Q", "name": "Quarterly"}]},
        {"id": "ADJUSTMENT", "values": [{"id": "Y", "name": "Calendar and seasonally adjusted"}]},
        {"id": "REF_AREA", "values": [{"id": "USA", "name": "United States"}]},
        {"id": "SECTOR", "values": [{"id": "S1", "name": "Total economy"}]},
        {"id": "COUNTERPART_SECTOR", "values": [{"id": "S1", "name": "Total economy"}]},
        {"id": "TRANSACTION", "values": [{"id": "B1GQ", "name": "Gross domestic product"}]},
        {"id": "INSTR_ASSET", "values": [{"id": "_Z", "name": "Not applicable"}]},
        {"id": "ACTIVITY", "values": [{"id": "_Z", "name": "Not applicable"}]},
        {"id": "EXPENDITURE", "values": [{"id": "_Z", "name": "Not applicable"}]},
        {"id": "UNIT_MEASURE", "values": [{"id": "XDC", "name": "National currency"}]},
        {"id": "PRICE_BASE", "values": [{"id": "L", "name": "Chain linked volume"}]},
        {"id": "TRANSFORMATION", "values": [{"id": "LA", "name": "Annual levels"}]},
        {"id": "TABLE_IDENTIFIER", "values": [{"id": "T0102", "name": "Table 0102 - GDP identity from the expenditure side"}]}],
        "observation": [{"id": "TIME_PERIOD", "values": [{"id": "2026-Q3"}]}]},
        "attributes": {"series": [{"id": "REF_YEAR_PRICE", "values": [{"id": "2017", "name": "2017"}]},
                                  {"id": "BASE_PER", "values": [{"id": "2019-Q4", "name": "2019-Q4"}]},
                                  {"id": "DECIMALS", "values": [{"id": "1", "name": "One"}]},
                                  {"id": "UNIT_MULT", "values": [{"id": "6", "name": "Millions"}, {"id": "0", "name": "Units"}]},
                                  {"id": "CURRENCY", "values": [{"id": "USD", "name": "US dollar"}, {"id": "_Z", "name": "Not applicable"}]}]}}}}
OECD_FLOWS = [
    {"id": "DSD_PRICES@DF_PRICES_ALL", "version": "1.0", "agencyID": "OECD.SDD.TPS", "name": "Consumer price indices (CPIs, HICPs), COICOP 1999"},
    {"id": "DSD_STES@DF_CLI", "version": "4.1", "agencyID": "OECD.SDD.STES", "name": "Composite leading indicators"},
    {"id": "DSD_FUA_CLIM@DF_DROUGHT", "version": "1.6", "agencyID": "OECD.CFE.EDS", "name": "Drought - Cities and FUAs"},
    {"id": "DSD_REG_CLIM@DF_DROUGHT", "version": "2.5", "agencyID": "OECD.CFE.EDS", "name": "Drought - Regions"},
    {"id": "SEEA_AEA_A", "version": "1.4", "agencyID": "ESTAT", "name": "Air Emissions Accounts"},
]
OECD_DSD_DROUGHT = {"data": {"dataflows": [{"id": "DSD_REG_CLIM@DF_DROUGHT"}], "dataStructures": [{"id": "DSD_REG_CLIM",
    "dataStructureComponents": {"dimensionList": {"dimensions": [
        {"id": "MEASURE", "position": 1}, {"id": "REF_AREA", "position": 0}, {"id": "FREQ", "position": 2}],
        "timeDimensions": [{"id": "TIME_PERIOD", "position": 3}]}}}]}}

BIS_POL = {"data": {"dataSets": [{"series": {"0:0": {"attributes": [None, 0, 0, 0, None, 0], "observations": {
    "0": ["3.875"], "1": ["3.875"], "2": ["NaN"]}}}}],
    "structure": {"name": "Central bank policy rates", "dimensions": {"series": [
        {"id": "FREQ", "values": [{"id": "D", "name": "Daily"}]},
        {"id": "REF_AREA", "values": [{"id": "US", "name": "United States"}]}],
        "observation": [{"id": "TIME_PERIOD", "values": [{"id": "2026-10-01"}, {"id": "2026-10-02"}, {"id": "2026-10-03"}]}]},
        "attributes": {"series": [
            {"id": "TIME_FORMAT", "values": []},
            {"id": "COMPILATION", "values": [{"id": "x", "name": "From 19 Dec 1985 onwards: mid-point of the Federal Reserve target rate"}]},
            {"id": "DECIMALS", "values": [{"id": "4", "name": "Four"}]},
            {"id": "SOURCE_REF", "values": [{"id": "US Federal Reserve System", "name": "US Federal Reserve System"}]},
            {"id": "SUPP_INFO_BREAKS", "values": []},
            {"id": "TITLE", "values": [{"id": " Central bank policy rates - United States - Daily - End of period",
                                        "name": " Central bank policy rates - United States - Daily - End of period"}]}]}}}}
BIS_SPP = {"data": {"dataSets": [{"series": {"0:0:0:0": {"attributes": [None, None, None], "observations": {
    "0": ["159.6266"], "1": ["159.0326"]}}}}],
    "structure": {"name": "Selected residential property prices", "dimensions": {"series": [
        {"id": "FREQ", "values": [{"id": "Q", "name": "Quarterly"}]},
        {"id": "REF_AREA", "values": [{"id": "US", "name": "United States"}]},
        {"id": "VALUE", "values": [{"id": "R", "name": "Real"}, {"id": "N", "name": "Nominal"}]},
        {"id": "UNIT_MEASURE", "values": [{"id": "628", "name": "Index, 2010 = 100"}, {"id": "771", "name": "Year-on-year changes, in per cent"}]}],
        "observation": [{"id": "TIME_PERIOD", "values": [{"id": "2024-Q1"}, {"id": "2024-Q2"}]}]},
        "attributes": {"series": [{"id": "BREAKS", "values": []}, {"id": "COVERAGE", "values": []}, {"id": "TITLE_TS", "values": []}]}}}}
BIS_FLOWS = {"data": {"dataflows": [
    {"id": "WS_CBPOL", "version": "1.0", "agencyID": "BIS", "name": "Central bank policy rates"},
    {"id": "WS_SPP", "version": "1.0", "agencyID": "BIS", "name": "Selected residential property prices"},
    {"id": "WS_CREDIT_GAP", "version": "1.0", "agencyID": "BIS", "name": "Credit-to-GDP gaps"}]}}


def _bis_dsd(*ids):
    return {"data": {"dataStructures": [{"dataStructureComponents": {"dimensionList": {"dimensions": [
        {"id": d, "position": i + 1} for i, d in enumerate(ids)]}}}]}}


def _http(source, status, detail=None):
    e = SourceError(source, f"HTTP {status}", status)
    e.detail = detail
    return e


def _clear_cache():
    conn = store.db()
    conn.execute("DELETE FROM kv WHERE k LIKE 'estat:%' OR k LIKE 'oecd:%' OR k LIKE 'bis:%'")
    conn.commit()


class Fake:
    """get_bytes stand-in: answers by the first URL fragment that matches, records every URL."""

    def __init__(self, routes):
        self.routes, self.urls, self.headers = routes, [], []

    def __call__(self, url, source, timeout=60, headers=None):
        self.urls.append(url)
        self.headers.append(headers or {})
        for frag, ans in self.routes:
            if frag in url:
                if isinstance(ans, Exception):
                    raise ans
                return ans if isinstance(ans, bytes) else json.dumps(ans).encode("utf-8")
        raise AssertionError(f"unexpected URL {url}")


# ------------------------------------------------------------------ shared helpers

class PeriodTests(unittest.TestCase):
    def test_period_formats(self):
        cases = {"2025-Q3": ("2025-07-01", "Q"), "2025-Q1": ("2025-01-01", "Q"), "2025-M07": ("2025-07-01", "M"),
                 "2025-07": ("2025-07-01", "M"), "2025-W12": ("2025-03-17", "W"), "2025": ("2025-12-31", "A"),
                 "2025-03-14": ("2025-03-14", "D"), "2026-01-01T00:00:00": ("2026-01-01", "D"),
                 "2025-S2": ("2025-07-01", "Q"), "2025-H1": ("2025-01-01", "Q"), "2025-D032": ("2025-02-01", "D")}
        for p, want in cases.items():
            self.assertEqual(sdmx.period_date(p), want, p)
        for bad in ("2025-13", "2025-Q5", "2025-02-30", "Q3 2025", "", None):
            self.assertIsNone(sdmx.period_date(bad), bad)

    def test_freq_codes(self):
        self.assertEqual([sdmx.freq_of(c) for c in "DBWMQSA"], ["D", "D", "W", "M", "Q", "Q", "A"])
        self.assertIsNone(sdmx.freq_of("X"))
        self.assertEqual(sdmx.ttl("D"), 6 * 3600)
        self.assertEqual(sdmx.ttl("M"), 12 * 3600)
        self.assertEqual(sdmx.ttl("A"), 7 * 86400)

    def test_trim_and_start(self):
        today = date(2026, 11, 9)
        monthly = [{"date": f"{y}-06-01", "value": float(y)} for y in range(2026, 2009, -1)]
        kept = sdmx.trim(monthly + [monthly[0]], 3, "M", today)
        self.assertEqual([o["date"] for o in kept], ["2024-06-01", "2025-06-01", "2026-06-01"])  # ascending, de-duplicated
        annual = [{"date": f"{y}-12-31", "value": 1.0} for y in range(1990, 2026)]
        self.assertEqual(sdmx.trim(annual, 3, "A", today)[0]["date"], "2011-12-31")  # annual keeps at least 15 years
        self.assertEqual(len(sdmx.trim(annual, 30, "A", today)), 30)
        self.assertEqual(sdmx.start_year(5, "M", today), 2021)
        self.assertEqual(sdmx.start_year(5, "A", today), 2011)
        self.assertEqual(sdmx.start_year(5, None, today), 2011)

    def test_to_float_and_key_split(self):
        self.assertEqual([sdmx.to_float(v) for v in ("3.875", 2, "NaN", None, "", "x")], [3.875, 2.0, None, None, None, None])
        self.assertEqual(sdmx.split_key("WS_CBPOL.D.BR", "BIS"), ["WS_CBPOL", "D", "BR"])
        with self.assertRaisesRegex(ValueError, "dimensão vazia"):
            sdmx.split_key("WS_SPP.Q..R", "BIS")
        with self.assertRaisesRegex(ValueError, "caractere inválido"):
            sdmx.split_key("WS_SPP.Q.US+BR", "BIS")

    def test_jsonstat_strides_sparse(self):
        d = {"label": "t", "id": ["geo", "time"], "size": [2, 3], "value": {"0": 1, "2": 3, "4": 5},
             "dimension": {"geo": {"category": {"index": ["DE", "FR"], "label": {"DE": "Germany", "FR": "France"}}},
                           "time": {"category": {"index": {"2024": 0, "2025": 1, "2026": 2}}}}}
        title, groups = sdmx.jsonstat_series(d)
        self.assertEqual(title, "t")
        by_geo = {g["dims"]["geo"][0]: g["obs"] for g in groups}
        self.assertEqual(by_geo, {"DE": [("2024", 1), ("2026", 3)], "FR": [("2025", 5)]})
        self.assertEqual(groups[0]["dims"]["geo"], ("DE", "Germany"))

    def test_sdmx_unit_and_label(self):
        s = sdmx.sdmx_series(OECD_QNA)[0]
        self.assertEqual(sdmx.sdmx_unit(s), "National currency (USD), milhões")
        self.assertEqual(sdmx.sdmx_label(s), "Quarterly National Accounts (for 'Developer API') — Calendar and seasonally "
                         "adjusted · United States · Total economy · Total economy · Gross domestic product · "
                         "Chain linked volume · Annual levels · Table 0102 - GDP identity from the expenditure side")
        self.assertEqual(sdmx.structure_dims(OECD_DSD_DROUGHT), ["REF_AREA", "MEASURE", "FREQ"])


# ------------------------------------------------------------------ Eurostat

class EurostatTests(unittest.TestCase):
    def setUp(self):
        _clear_cache()

    def test_series_restores_case_and_maps_months(self):
        fake = Fake([("/data/prc_hicp_minr/M.RCH_A.TOTAL.EA?", ESTAT_HICP)])
        with mock.patch.object(eurostat, "get_bytes", fake):
            s = eurostat.series("PRC_HICP_MINR.M.RCH_A.TOTAL.EA", 50)
            again = eurostat.series("PRC_HICP_MINR.M.RCH_A.TOTAL.EA", 50)
        self.assertEqual(len(fake.urls), 1)  # second call served by the cache
        self.assertIn(f"format=JSON&startPeriod={date.today().year - 50}", fake.urls[0])
        self.assertEqual(s["id"], "ESTAT:PRC_HICP_MINR.M.RCH_A.TOTAL.EA")
        self.assertEqual(set(s), {"id", "label", "unit", "freq", "obs", "source", "url", "ingested_at", "stale", "error"})
        self.assertEqual(s["freq"], "M")
        self.assertEqual(s["unit"], "% a/a")
        self.assertEqual(s["obs"], [{"date": "2026-01-01", "value": 1.7}, {"date": "2026-02-01", "value": 1.9},
                                    {"date": "2026-03-01", "value": 2.6}])
        self.assertTrue(s["label"].startswith("Harmonised index of consumer prices"))
        self.assertIn("Euro area", s["label"])
        self.assertEqual(s["url"], "https://ec.europa.eu/eurostat/databrowser/view/prc_hicp_minr/default/table?lang=en")
        self.assertEqual((s["source"], s["stale"], s["error"]), ("Eurostat", False, None))
        self.assertEqual(again["obs"], s["obs"])

    def test_daily_skips_days_without_value(self):
        with mock.patch.object(eurostat, "get_bytes", Fake([("/data/ert_bil_eur_d/D.AVG.NAC.USD?", ESTAT_FX)])):
            s = eurostat.series("ERT_BIL_EUR_D.D.AVG.NAC.USD", 50)
        self.assertEqual((s["freq"], s["unit"]), ("D", "USD por EUR"))
        self.assertEqual(s["obs"], [{"date": "2026-11-04", "value": 1.1267}, {"date": "2026-11-05", "value": 1.1224}])

    def test_errors(self):
        nf = _http("Eurostat", 404, "[{'status': 404, 'id': 100, 'label': 'ERR_NOT_FOUND_2: DATA_SET:NOSUCH is not available.'}]")
        bad = _http("Eurostat", 400, "[{'status': 400, 'id': 150, 'label': 'INVALID_QUERY_DIMENSION_VALUE: The following "
                                     "values for dimension are not allowed: GEO=ZZ.'}]")
        nb = _http("Eurostat", 400, "[{'status': 400, 'id': 140, 'label': 'INVALID_QUERY_NB_FILTERS: Incorrect number of filters'}]")
        fake = Fake([("/data/nosuch/", nf), ("/data/prc_hicp_minr/M.RCH_A.TOTAL.ZZ?", bad),
                     ("/data/prc_hicp_minr/M.RCH_A.TOTAL?", nb), ("/datastructure/ESTAT/PRC_HICP_MINR", ESTAT_DSD)])
        with mock.patch.object(eurostat, "get_bytes", fake):
            with self.assertRaisesRegex(LookupError, "nosuch não existe"):
                eurostat.series("NOSUCH.M.X", 5)
            with self.assertRaisesRegex(LookupError, "GEO=ZZ"):
                eurostat.series("PRC_HICP_MINR.M.RCH_A.TOTAL.ZZ", 5)
            with self.assertRaisesRegex(LookupError, r"ESTAT:PRC_HICP_MINR\.<FREQ>\.<UNIT>\.<COICOP18>\.<GEO>"):
                eurostat.series("PRC_HICP_MINR.M.RCH_A.TOTAL", 5)
            with self.assertRaisesRegex(ValueError, r"informe a chave .*<COICOP18>\.<GEO>"):
                eurostat.series("PRC_HICP_MINR", 5)
        self.assertIn("/datastructure/ESTAT/PRC_HICP_MINR?references=none", fake.urls[-1])

    def test_network_failure_serves_stale_copy(self):
        with mock.patch.object(eurostat, "get_bytes", Fake([("/data/", ESTAT_HICP)])):
            eurostat.series("PRC_HICP_MINR.M.RCH_A.TOTAL.EA", 50)
        key = f"estat:prc_hicp_minr.M.RCH_A.TOTAL.EA:{date.today().year - 50}"
        rec = json.loads(store.kv_get(key))
        rec["epoch"] = time.time() - 10 * 86400
        store.kv_set(key, json.dumps(rec))
        with mock.patch.object(eurostat, "get_bytes", Fake([("/data/", SourceError("Eurostat", "network error"))])):
            s = eurostat.series("PRC_HICP_MINR.M.RCH_A.TOTAL.EA", 50)
        self.assertTrue(s["stale"])
        self.assertEqual(len(s["obs"]), 3)

    def test_toc_search(self):
        rows = eurostat.parse_toc(ESTAT_TOC)
        self.assertEqual([r["code"] for r in rows], ["prc_hicp_minr", "prc_hicp_manr", "une_rt_m"])  # duplicates dropped
        self.assertEqual((rows[0]["freq"], rows[0]["updated"], rows[0]["id"]), ("M", "2026-11-04", "ESTAT:PRC_HICP_MINR"))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "toc.txt"
            p.write_text(ESTAT_TOC, "utf-8")
            with mock.patch.object(eurostat, "cached_file", return_value=(p, {"fetched_epoch": 1.0})):
                hits = eurostat.search("hicp")
                self.assertEqual(eurostat.search("  "), [])
                self.assertEqual(len(eurostat.search("desemprego zona")), 1)  # curated only
        self.assertEqual([h["code"] for h in hits[-2:]], ["prc_hicp_minr", "prc_hicp_manr"])  # still updated first
        self.assertTrue(all(set(h) == {"id", "code", "name", "source", "freq", "unit", "updated", "active"} for h in hits))
        curated = [h for h in hits if "." in h["code"]]
        self.assertTrue(curated and curated[0]["id"].startswith("ESTAT:PRC_HICP_MINR."))

    def test_examples_shape(self):
        self.assertTrue(3 <= len(eurostat.EXAMPLES) <= 6)
        for sid, pt, en in eurostat.EXAMPLES + oecd.EXAMPLES + bis.EXAMPLES:
            self.assertRegex(sid, r"^[A-Z]+:[A-Z0-9_.\-]+$")
            self.assertEqual(sid, sid.upper())
            self.assertTrue(pt and en)


# ------------------------------------------------------------------ OECD

class OecdTests(unittest.TestCase):
    def setUp(self):
        _clear_cache()
        oecd._cat_mem.update(epoch=None)
        self._sleep = mock.patch.dict(oecd.net.MIN_INTERVAL, {"OECD": 0})
        self._sleep.start()

    def tearDown(self):
        self._sleep.stop()

    def _catalogue(self):
        tmp = Path(tempfile.mkdtemp(dir=_TMP))
        p = tmp / "dataflows.json"
        p.write_text(json.dumps({"data": {"dataflows": OECD_FLOWS}}), "utf-8")
        return mock.patch.object(oecd, "cached_file", return_value=(p, {"fetched_epoch": time.time()}))

    def test_alias_series_sorts_and_builds_url(self):
        fake = Fake([("/data/OECD.SDD.TPS,DSD_PRICES@DF_PRICES_ALL,/USA.M.N.CPI.PA._T.N.GY?", OECD_CPI)])
        with mock.patch.object(oecd, "get_bytes", fake):
            s = oecd.series("CPI.USA.M.N.CPI.PA._T.N.GY", 50)
        self.assertIn(f"startPeriod={date.today().year - 50}&format=jsondata", fake.urls[0])
        self.assertEqual(s["id"], "OECD:CPI.USA.M.N.CPI.PA._T.N.GY")
        self.assertEqual(s["freq"], "M")
        self.assertEqual([o["date"] for o in s["obs"]], ["2025-09-01", "2025-11-01", "2025-12-01", "2026-01-01"])
        self.assertEqual(s["obs"][-1]["value"], 2.386431)
        self.assertEqual(s["unit"], "Percent per annum")
        self.assertIn("United States", s["label"])
        self.assertNotIn("Monthly", s["label"])
        self.assertIn("df%5Bid%5D=DSD_PRICES%40DF_PRICES_ALL", s["url"])
        self.assertIn("dq=USA.M.N.CPI.PA._T.N.GY", s["url"])

    def test_quarterly_units_and_multiplier(self):
        with mock.patch.object(oecd, "get_bytes", Fake([("DSD_NAMAIN1@DF_QNA,/Q.Y.USA.", OECD_QNA)])):
            s = oecd.series("QNA.Q.Y.USA.S1.S1.B1GQ._Z._Z._Z.XDC.L.LA.T0102", 50)
        self.assertEqual(s["obs"], [{"date": "2026-07-01", "value": 24611077.0}])
        self.assertEqual((s["freq"], s["unit"]), ("Q", "National currency (USD), milhões"))

    def test_key_validation_never_calls_the_api(self):
        fake = Fake([])
        with mock.patch.object(oecd, "get_bytes", fake):
            with self.assertRaisesRegex(ValueError, r"OECD:CLI\.<REF_AREA>\.<FREQ>\.<MEASURE>"):
                oecd.series("CLI.USA.M.LI", 5)
            with self.assertRaisesRegex(ValueError, "informe a chave"):
                oecd.series("CLI", 5)
        self.assertEqual(fake.urls, [])

    def test_catalogue_tokens_and_generic_flow(self):
        idx = oecd.index_flows(OECD_FLOWS)
        self.assertEqual(idx["by_id"]["DSD_PRICES@DF_PRICES_ALL"]["token"], "DF_PRICES_ALL")
        self.assertEqual(idx["by_id"]["DSD_REG_CLIM@DF_DROUGHT"]["token"], "DSD_REG_CLIM.DF_DROUGHT")  # DF part not unique
        self.assertNotIn("DF_DROUGHT", idx["by_df"])
        data = {"data": {"dataSets": [{"series": {"0:0:0": {"observations": {"0": [12.5], "1": [13.0]}}}}],
                         "structure": {"name": "Drought - Regions", "dimensions": {"series": [
                             {"id": "REF_AREA", "values": [{"id": "BRA", "name": "Brazil"}]},
                             {"id": "MEASURE", "values": [{"id": "SPEI", "name": "Drought index"}]},
                             {"id": "FREQ", "values": [{"id": "A", "name": "Annual"}]}],
                             "observation": [{"id": "TIME_PERIOD", "values": [{"id": "2020"}, {"id": "2021"}]}]}}}}
        fake = Fake([("/dataflow/OECD.CFE.EDS/DSD_REG_CLIM@DF_DROUGHT/latest?references=datastructure", OECD_DSD_DROUGHT),
                     ("/data/OECD.CFE.EDS,DSD_REG_CLIM@DF_DROUGHT,/BRA.SPEI.A?", data)])
        with self._catalogue(), mock.patch.object(oecd, "get_bytes", fake):
            s = oecd.series("DSD_REG_CLIM.DF_DROUGHT.BRA.SPEI.A", 50)
            with self.assertRaisesRegex(LookupError, "fluxo NOPE desconhecido"):
                oecd.series("NOPE.USA.M", 5)
            hits = oecd.search("drought")
            self.assertEqual(oecd.search(""), [])
        self.assertEqual(s["id"], "OECD:DSD_REG_CLIM.DF_DROUGHT.BRA.SPEI.A")
        self.assertEqual(s["obs"], [{"date": "2020-12-31", "value": 12.5}, {"date": "2021-12-31", "value": 13.0}])
        self.assertEqual({h["id"] for h in hits}, {"OECD:DSD_FUA_CLIM.DF_DROUGHT", "OECD:DSD_REG_CLIM.DF_DROUGHT"})
        self.assertEqual(fake.headers[0]["Accept"], oecd.STRUCT_ACCEPT)

    def test_search_curated_and_alias(self):
        with self._catalogue():
            hits = oecd.search("cli")
            english = [h["id"] for h in oecd.search("leading indicators")]
        self.assertEqual(english, ["OECD:CLI", "OECD:DF_CLI"])  # aliases also match the flow's English name
        ids = [h["id"] for h in hits]
        self.assertEqual(ids[0], "OECD:CLI.USA.M.LI.IX._Z.AA.IX._Z.H")
        self.assertIn("OECD:CLI", ids)
        self.assertIn("OECD:DF_CLI", ids)

    def test_errors(self):
        fake = Fake([("/USA.M.LI.IX._Z.AA.IX._Z.X?", _http("OECD", 404)), ("/USA.M.LI.IX._Z.AA.IX._Z.Y?", _http("OECD", 429))])
        with mock.patch.object(oecd, "get_bytes", fake):
            with self.assertRaisesRegex(LookupError, "sem dados"):
                oecd.series("CLI.USA.M.LI.IX._Z.AA.IX._Z.X", 5)
            with self.assertRaisesRegex(SourceError, "limite de consultas"):
                oecd.series("CLI.USA.M.LI.IX._Z.AA.IX._Z.Y", 5)


# ------------------------------------------------------------------ BIS

class BisTests(unittest.TestCase):
    def setUp(self):
        _clear_cache()

    def _fake(self, *extra):
        return Fake([*extra, ("/dataflow/BIS/all/latest", BIS_FLOWS),
                     ("/dataflow/BIS/WS_CBPOL/latest", _bis_dsd("FREQ", "REF_AREA")),
                     ("/dataflow/BIS/WS_SPP/latest", _bis_dsd("FREQ", "REF_AREA", "VALUE", "UNIT_MEASURE"))])

    def test_policy_rate_daily(self):
        fake = self._fake(("/data/WS_CBPOL/D.US/all?", BIS_POL))
        with mock.patch.object(bis, "get_bytes", fake):
            s = bis.series("CBPOL.D.US", 50)  # 'WS_' may be left out
        data_url = next(u for u in fake.urls if "/data/" in u)
        self.assertTrue(data_url.endswith(f"/data/WS_CBPOL/D.US/all?startPeriod={date.today().year - 50}"))
        self.assertEqual(fake.headers[fake.urls.index(data_url)], bis.DATA_ACCEPT)
        self.assertEqual(s["id"], "BIS:CBPOL.D.US")
        self.assertEqual(s["obs"], [{"date": "2026-10-01", "value": 3.875}, {"date": "2026-10-02", "value": 3.875},
                                    {"date": "2026-10-03", "value": None}])
        self.assertEqual((s["freq"], s["unit"]), ("D", "% a.a."))
        self.assertEqual(s["label"], "Central bank policy rates - United States - Daily - End of period")
        self.assertEqual(s["url"], "https://data.bis.org/topics/CBPOL/BIS,WS_CBPOL,1.0/D.US")

    def test_property_prices_quarterly(self):
        with mock.patch.object(bis, "get_bytes", self._fake(("/data/WS_SPP/Q.US.R.628/all?", BIS_SPP))):
            s = bis.series("WS_SPP.Q.US.R.628", 50)
        self.assertEqual(s["obs"], [{"date": "2024-01-01", "value": 159.6266}, {"date": "2024-04-01", "value": 159.0326}])
        self.assertEqual((s["freq"], s["unit"]), ("Q", "Index, 2010 = 100"))
        self.assertEqual(s["label"], "Selected residential property prices — United States · Real")

    def test_key_checked_before_data_request(self):
        fake = self._fake()
        with mock.patch.object(bis, "get_bytes", fake):
            with self.assertRaisesRegex(ValueError, r"a chave tem 3 dimensões.*BIS:WS_CBPOL\.<FREQ>\.<REF_AREA>"):
                bis.series("WS_CBPOL.D.US.X", 5)  # the API would ignore this key and send the whole flow
            with self.assertRaisesRegex(LookupError, "fluxo WS_NOPE desconhecido"):
                bis.series("WS_NOPE.D.US", 5)
        self.assertFalse(any("/data/" in u for u in fake.urls))

    def test_errors_and_search(self):
        with mock.patch.object(bis, "get_bytes", self._fake(("/data/WS_CBPOL/D.ZZ/", _http("BIS", 404)))):
            with self.assertRaisesRegex(LookupError, "sem dados para WS_CBPOL D.ZZ"):
                bis.series("WS_CBPOL.D.ZZ", 5)
            hits = bis.search("credit gdp")
            self.assertEqual(bis.search(""), [])
        ids = [h["id"] for h in hits]
        self.assertEqual(ids[-1], "BIS:WS_CREDIT_GAP")
        self.assertIn("BIS:WS_CREDIT_GAP.Q.BR.P.A.C", ids)

    def test_test_message(self):
        with mock.patch.object(bis, "get_bytes", Fake([("/data/WS_CBPOL/M.US/all?lastNObservations=1", BIS_POL)])):
            self.assertEqual(bis.test(), "juro básico EUA 3.875 % em 2026-10")
        with mock.patch.object(bis, "get_bytes", Fake([("/data/", _http("BIS", 503))])):
            with self.assertRaises(SourceError):
                bis.test()


if __name__ == "__main__":
    unittest.main()
