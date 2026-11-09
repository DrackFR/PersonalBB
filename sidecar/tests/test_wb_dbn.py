"""World Bank (WB:) and DBnomics (DBN:) SERIES providers: parsing, id round trips, case restoration, trimming and
error paths. No network: the payloads below are trimmed copies of real answers from api.worldbank.org/v2 and
api.db.nomics.world/v22 (November 2026), served by a fake get_json patched into each module."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
import urllib.parse
from datetime import date
from unittest import mock

from personalbb_worker import store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import dbnomics as dbn
from personalbb_worker.sources import worldbank as wb

Y = date.today().year

# ------------------------------------------------------------------ World Bank payloads

WB_COUNTRIES = [{"page": 1, "pages": 1, "per_page": "500", "total": 4}, [
    {"id": "BRA", "iso2Code": "BR", "name": "Brazil", "region": {"id": "LCN", "iso2code": "ZJ", "value": "Latin America & Caribbean "}},
    {"id": "USA", "iso2Code": "US", "name": "United States", "region": {"id": "NAC", "iso2code": "XU", "value": "North America"}},
    {"id": "PER", "iso2Code": "PE", "name": "Peru", "region": {"id": "LCN", "iso2code": "ZJ", "value": "Latin America & Caribbean "}},
    {"id": "WLD", "iso2Code": "1W", "name": "World", "region": {"id": "NA", "iso2code": "NA", "value": "Aggregates"}},
]]
WB_CATALOG = [{"page": 1, "pages": 1, "per_page": "5000", "total": 4}, [
    {"id": "NY.GDP.PCAP.KD.ZG", "name": "GDP per capita growth (annual %)", "unit": "", "sourceNote": "…",
     "topics": [{"id": "3", "value": "Economy & Growth"}]},
    {"id": "NY.GDP.MKTP.KD.ZG", "name": "GDP growth (annual %)", "unit": "", "sourceNote": "…",
     "topics": [{"id": "3", "value": "Economy & Growth"}]},
    {"id": "per_allsp.adq_pop_tot", "name": "Adequacy of social protection and labor programs (% of total welfare of beneficiary households)",
     "unit": "", "sourceNote": "…", "topics": [{"id": "10", "value": "Social Protection & Labor"}]},
    {"id": "SL.UEM.TOTL.ZS", "name": "Unemployment, total (% of total labor force) (modeled ILO estimate)", "unit": "",
     "sourceNote": "…", "topics": [{"id": "10", "value": "Social Protection & Labor"}]},
]]


def _wb_row(year, value, ind="NY.GDP.MKTP.KD.ZG", name="GDP growth (annual %)"):
    return {"indicator": {"id": ind, "value": name}, "country": {"id": "BR", "value": "Brazil"}, "countryiso3code": "BRA",
            "date": str(year), "value": value, "unit": "", "obs_status": "", "decimal": 1}


# 1960..last year, newest first as the API sends them; the current year is still empty.
WB_GDP = [{"page": 1, "pages": 1, "per_page": 20000, "total": 66, "sourceid": "2", "lastupdated": "2026-10-08"},
          [_wb_row(Y, None)] + [_wb_row(y, round(2 + (y % 7) / 10, 2)) for y in range(Y - 1, 1959, -1)]]
WB_INVALID = [{"message": [{"id": "120", "key": "Invalid value", "value": "The provided parameter value is not valid"}]}]


class FakeWB:
    def __init__(self):
        self.urls = []

    def __call__(self, url, source, timeout=30, headers=None):
        self.urls.append(url)
        path = urllib.parse.urlparse(url).path
        if path.endswith("/v2/country"):
            return WB_COUNTRIES
        if path.endswith("/source/2/indicator"):
            return WB_CATALOG
        if path.endswith("/country/BRA/indicator/NY.GDP.MKTP.KD.ZG"):
            return WB_GDP
        if "/indicator/" in path:
            return WB_INVALID
        raise AssertionError(url)


def _clear_kv():
    store.db().execute("DELETE FROM kv WHERE k LIKE 'wb:%' OR k LIKE 'dbn:%'")
    store.db().commit()


class WorldBankTest(unittest.TestCase):
    def setUp(self):
        _clear_kv()
        self.fake = FakeWB()
        p = mock.patch.object(wb, "get_json", self.fake)
        p.start()
        self.addCleanup(p.stop)

    def test_series_shape_and_annual_trim(self):
        s = wb.series("NY.GDP.MKTP.KD.ZG.BRA", 5)
        self.assertEqual(set(s), {"id", "label", "unit", "freq", "obs", "source", "url", "ingested_at", "stale", "error"})
        self.assertEqual(s["id"], "WB:NY.GDP.MKTP.KD.ZG.BRA")
        self.assertEqual((s["label"], s["unit"], s["freq"], s["source"]), ("GDP growth (annual %) — Brazil", "annual %", "A", "World Bank WDI"))
        self.assertEqual(s["url"], "https://data.worldbank.org/indicator/NY.GDP.MKTP.KD.ZG?locations=BR")
        dates = [o["date"] for o in s["obs"]]
        self.assertEqual(dates, sorted(dates))
        self.assertEqual(dates[-1], f"{Y - 1}-12-31")  # the empty current year is dropped
        self.assertEqual(len(dates), 15)  # annual: at least 15 years even when 5 were asked
        self.assertEqual(len(wb.series("NY.GDP.MKTP.KD.ZG.BRA", 30)["obs"]), 30)
        self.assertFalse(s["stale"])
        self.assertIsNone(s["error"])

    def test_iso2_and_cache(self):
        s = wb.series("NY.GDP.MKTP.KD.ZG.BR", 5)
        self.assertEqual(s["id"], "WB:NY.GDP.MKTP.KD.ZG.BR")  # id as received
        n = len(self.fake.urls)
        wb.series("NY.GDP.MKTP.KD.ZG.BRA", 5)  # same cache entry: no new request
        self.assertEqual(len(self.fake.urls), n)

    def test_errors(self):
        with self.assertRaises(ValueError):
            wb.series("NYGDP", 5)
        with self.assertRaises(LookupError) as e:
            wb.series("NY.GDP.MKTP.KD.ZG.XXX", 5)
        self.assertIn("XXX", str(e.exception))
        with self.assertRaises(LookupError) as e:
            wb.series("NY.FOO.BAR.BRA", 5)  # the API's HTTP 200 + message answer
        self.assertIn("NY.FOO.BAR", str(e.exception))

    def test_stale_copy_when_refresh_fails(self):
        wb.series("NY.GDP.MKTP.KD.ZG.BRA", 5)
        rec = json.loads(store.kv_get("wb:NY.GDP.MKTP.KD.ZG.BRA"))
        rec["epoch"] = 0
        store.kv_set("wb:NY.GDP.MKTP.KD.ZG.BRA", json.dumps(rec))

        def down(url, *a, **k):
            if "/indicator/" in url:
                raise SourceError("World Bank", "HTTP 503", 503)
            return self.fake(url, *a, **k)

        with mock.patch.object(wb, "get_json", down):
            s = wb.series("NY.GDP.MKTP.KD.ZG.BRA", 5)
        self.assertTrue(s["stale"])
        self.assertEqual(len(s["obs"]), 15)

    def test_parse_periods(self):
        p = wb.parse([{"indicator": {"id": "X", "value": "X (index)"}, "country": {"value": "Brazil"}, "countryiso3code": "BRA",
                       "date": d, "value": v} for d, v in (("2025Q2", 2.0), ("2025Q1", 1.0), ("2024Q4", None))])
        self.assertEqual((p["freq"], p["obs"]), ("Q", [["2025-01-01", 1.0], ["2025-04-01", 2.0]]))
        self.assertEqual(wb._date("2025M03"), ("M", "2025-03-01"))
        self.assertEqual(wb.unit_of("Unemployment, total (% of total labor force) (modeled ILO estimate)"), "% of total labor force")
        self.assertEqual(wb.unit_of("Population, total"), "")

    def test_search_default_country_and_round_trip(self):
        rows = wb.search("gdp growth")
        self.assertEqual([r["id"] for r in rows], ["WB:NY.GDP.MKTP.KD.ZG.BRA", "WB:NY.GDP.PCAP.KD.ZG.BRA"])  # popular first
        r = rows[0]
        self.assertEqual(set(r), {"id", "code", "name", "source", "freq", "unit", "updated", "active"})
        self.assertEqual((r["name"], r["unit"], r["freq"]), ("GDP growth (annual %) — Brazil", "annual %", "A"))
        self.assertEqual(wb.series(r["code"].upper(), 5)["id"], r["id"])

    def test_search_country_terms_and_lowercase_codes(self):
        self.assertTrue(all(r["id"].endswith(".USA") for r in wb.search("gdp growth USA")))
        self.assertTrue(all(r["id"].endswith(".PER") for r in wb.search("peru unemployment")))
        self.assertEqual(wb.search("gdp per capita")[0]["id"], "WB:NY.GDP.PCAP.KD.ZG.BRA")  # 'per' is not Peru
        social = wb.search("adequacy social protection")[0]
        self.assertEqual(social["id"], "WB:PER_ALLSP.ADQ_POP_TOT.BRA")  # upper-case-safe
        self.assertRegex(social["id"], r"^[A-Z]+:[A-Z0-9_.\-]+$")
        self.assertEqual(wb.real_indicator("PER_ALLSP.ADQ_POP_TOT"), "per_allsp.adq_pop_tot")
        self.assertEqual(wb.search("   "), [])

    def test_test_message(self):
        with mock.patch.object(wb, "get_json", return_value=[{"page": 1}, [_wb_row(Y - 1, 2.2857)]]):
            self.assertEqual(wb.test(), f"PIB real do Brasil 2.29% em {Y - 1} (WDI)")


# ------------------------------------------------------------------ DBnomics payloads

PROVIDERS = {"providers": {"docs": [
    {"code": "Eurostat", "name": "Eurostat", "region": "EU", "terms_of_use": "https://ec.europa.eu/eurostat/about/policies/copyright"},
    {"code": "IMF", "name": "International Monetary Fund", "region": "World"},
    {"code": "OECD", "name": "Organisation for Economic Co-operation and Development", "region": "World"},
]}}
# Eurostat keeps an old upper-case EI_BSCO_M next to the live ei_bsco_m.
SEARCH_EI = {"results": {"docs": [
    {"code": "EI_BSCO_M", "provider_code": "Eurostat", "indexed_at": "2025-03-22T20:06:50.867Z", "nb_matching_series": 816},
    {"code": "ei_bsco_m", "provider_code": "Eurostat", "indexed_at": "2026-01-22T22:10:23.499Z", "nb_matching_series": 816},
], "num_found": 2}}
EI_DATASET = {"name": "Consumers confidence indicator and survey results - monthly data",
              "dimensions_labels": {"freq": "Time frequency", "geo": "Geopolitical entity (reporting)", "indic": "Economic indicator",
                                    "s_adj": "Seasonal adjustment", "unit": "Unit of measure"},
              "dimensions_values_labels": {"unit": {"BAL": "Balance"}, "geo": {"EA20": "Euro area – 20 countries (2023-2025)"}}}


def _months(n, last=(2025, 12)):
    y, m = last
    out = []
    for _ in range(n):
        out.append((y, m))
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return out[::-1]


EI_MONTHS = _months(12 * 25)
EI_SERIES = {"provider": {"code": "Eurostat", "name": "Eurostat"}, "dataset": EI_DATASET, "series": {"docs": [{
    "@frequency": "monthly", "dataset_code": "ei_bsco_m", "series_code": "M.BS-CSMCI.SA.BAL.EA20",
    "series_name": "Monthly – Consumer confidence indicator – Seasonally adjusted data, not calendar adjusted data – Balance – Euro area – 20 countries (2023-2025)",
    "dimensions": {"freq": "M", "geo": "EA20", "indic": "BS-CSMCI", "s_adj": "SA", "unit": "BAL"},
    "indexed_at": "2026-01-22T22:10:23.499Z",
    "period": [f"{y}-{m:02d}" for y, m in EI_MONTHS], "period_start_day": [f"{y}-{m:02d}-01" for y, m in EI_MONTHS],
    "value": [-13.1 if i % 5 else "NA" for i in range(len(EI_MONTHS) - 1)] + ["NA"]}]}}
WEO_SERIES = {"provider": {"code": "IMF", "name": "International Monetary Fund"},
              "dataset": {"name": "World Economic Outlook by countries", "dimensions_labels": {"unit": "Unit"},
                          "dimensions_values_labels": {"unit": [["pcent_change", "Percent change"]]}},
              "series": {"docs": [{"@frequency": "annual", "dataset_code": "WEO:2025-04", "series_code": "BRA.NGDP_RPCH.pcent_change",
                                   "series_name": "Brazil – Gross domestic product, constant prices (NGDP_RPCH) – Percent change",
                                   "dimensions": {"unit": "pcent_change", "weo-country": "BRA", "weo-subject": "NGDP_RPCH"},
                                   "period": [str(y) for y in range(1980, 2031)], "period_start_day": [f"{y}-01-01" for y in range(1980, 2031)],
                                   "value": [2.0] * 51}]}}
WEO_LIST = {"series": {"docs": [{"series_code": "BRA.NGDP_RPCH.pcent_change", "series_name": "Brazil – GDP – Percent change"}]}}
SEARCH_CPI = {"results": {"docs": [
    {"code": "DSD_STES_REVISIONS@DF_STES_REVISIONS", "provider_code": "OECD", "indexed_at": "2016-06-10T20:51:10.314Z", "nb_matching_series": 306},
    {"code": "DSD_KEI@DF_KEI", "provider_code": "OECD", "name": "Key short-term economic indicators",
     "indexed_at": "2026-06-16T14:03:11.104Z", "nb_matching_series": 9},
    {"code": "NOTHING", "provider_code": "OECD", "indexed_at": "2026-06-16T14:03:11.104Z", "nb_matching_series": 0},
]}}
KEI_LIST = {"series": {"docs": [
    {"series_code": "BRA.M.CP.GR._Z._Z.GY", "series_name": "Brazil – Monthly – Consumer prices (CP) – Growth rate – Not applicable",
     "dimensions": {"REF_AREA": "BRA", "FREQ": "M"}, "indexed_at": "2026-06-16T14:03:11.104Z"},
    {"series_code": "BRA.A.CP.IX._Z._Z._Z", "series_name": "Brazil – Annual – Consumer prices (CP) – Index",
     "dimensions": {"REF_AREA": "BRA", "FREQ": "A"}, "indexed_at": "2026-06-16T14:03:11.104Z"},
    {"series_code": "BRA.M.UNEMP", "series_name": "Brazil – Monthly – Unemployment rate", "dimensions": {"FREQ": "M"}},
]}}
STES_LIST = {"series": {"docs": [{"series_code": "BRA.M.CP.IX._Z.200101",
                                  "series_name": "Brazil – Monthly – Consumer prices – Index – Not applicable – January 2001"}]}}


def _404(msg="not found"):
    return SourceError("DBnomics", "HTTP 404", 404)


class FakeDBN:
    """Routes by path; anything unknown is a 404 like the real API."""

    def __init__(self):
        self.urls = []

    def __call__(self, url, source, timeout=30, headers=None):
        self.urls.append(url)
        u = urllib.parse.urlparse(url)
        path, q = urllib.parse.unquote(u.path).removeprefix("/v22/"), dict(urllib.parse.parse_qsl(u.query))
        if path == "providers":
            return PROVIDERS
        if path == "search":
            if ":" in q["q"]:
                raise SourceError("DBnomics", "HTTP 400", 400)
            return {"EI_BSCO_M": SEARCH_EI, "consumer prices brazil": SEARCH_CPI}.get(q["q"], {"results": {"docs": []}})
        if path == "series/Eurostat/ei_bsco_m/M.BS-CSMCI.SA.BAL.EA20":
            return EI_SERIES
        if path == "series/IMF/WEO:latest" and q.get("limit") == "1":
            return {"series": {"docs": [{}]}}
        if path == "series/IMF/weo:latest":
            raise SourceError("DBnomics", "HTTP 400", 400)
        if path == "series/IMF/WEO:latest" and q.get("q"):
            return WEO_LIST
        if path == "series/IMF/WEO:latest/BRA.NGDP_RPCH.pcent_change":
            return WEO_SERIES
        if path == "series/OECD/DSD_KEI@DF_KEI" and q.get("q"):
            return KEI_LIST
        if path == "series/OECD/DSD_STES_REVISIONS@DF_STES_REVISIONS" and q.get("q"):
            return STES_LIST
        raise _404()


class DBnomicsTest(unittest.TestCase):
    def setUp(self):
        _clear_kv()
        self.fake = FakeDBN()
        p = mock.patch.object(dbn, "get_json", self.fake)
        p.start()
        self.addCleanup(p.stop)

    def test_ids_encode_decode(self):
        self.assertEqual(dbn.make_id("OECD", "DSD_KEI@DF_KEI", "BRA.M.CP.GR._Z._Z.GY"), "DBN:OECD.DSD_KEI_X40_DF_KEI.BRA.M.CP.GR._Z._Z.GY")
        sid = dbn.make_id("IMF", "WEO:latest", "BRA.NGDP_RPCH.pcent_change")
        self.assertEqual(sid, "DBN:IMF.WEO_X3A_LATEST.BRA.NGDP_RPCH.PCENT_CHANGE")
        self.assertEqual(dbn.split(sid.split(":", 1)[1]), ("IMF", "WEO:LATEST", "BRA.NGDP_RPCH.PCENT_CHANGE"))
        self.assertEqual(dbn.dec("A_X2E_B_X2F_C_XC3__XA9_"), "A.B/Cé")  # '.' inside a dataset, '/', UTF-8 bytes
        self.assertEqual(dbn.dec("PCPI_X41_"), "PCPI_X41_")  # an escape of a letter is literal text
        eu = dbn.make_id("Eurostat", "ei_bsco_m", "M.BS-CSMCI.SA.BAL.EA20")
        self.assertEqual(eu, "DBN:EUROSTAT.EI_BSCO_M.M.BS-CSMCI.SA.BAL.EA20")
        calc = dbn.calc_id(eu)
        self.assertRegex(calc.split(":", 1)[1], r"^[A-Z0-9_.]+$")  # CALC alphabet
        self.assertEqual(dbn.split(calc.split(":", 1)[1]), dbn.split(eu.split(":", 1)[1]))
        for bad in ("ECB", "ECB.EXR", "ECB..X"):
            with self.assertRaises(ValueError):
                dbn.split(bad)

    def test_series_case_restoration_and_shape(self):
        s = dbn.series("EUROSTAT.EI_BSCO_M.M.BS-CSMCI.SA.BAL.EA20", 5)
        self.assertEqual(set(s), {"id", "label", "unit", "freq", "obs", "source", "url", "ingested_at", "stale", "error"})
        self.assertEqual(s["id"], "DBN:EUROSTAT.EI_BSCO_M.M.BS-CSMCI.SA.BAL.EA20")
        self.assertEqual((s["freq"], s["unit"], s["source"]), ("M", "Balance", "DBnomics · Eurostat (ei_bsco_m)"))  # newest dataset wins
        self.assertEqual(s["url"], "https://db.nomics.world/Eurostat/ei_bsco_m/M.BS-CSMCI.SA.BAL.EA20")
        self.assertTrue(s["label"].startswith("Monthly – Consumer confidence"))
        dates = [o["date"] for o in s["obs"]]
        self.assertEqual(dates[-1], "2025-11-01")  # the trailing NA is dropped
        self.assertTrue(all(d.endswith("-01") for d in dates))
        self.assertIn(None, [o["value"] for o in s["obs"]])  # NA inside the window → None
        self.assertGreaterEqual(dates[0], f"{Y - 5}")
        self.assertEqual(store.kv_get("dbn:freq:dbn:EUROSTAT/EI_BSCO_M/M.BS-CSMCI.SA.BAL.EA20"), "M")
        # The calc-safe spelling reads the same cached series.
        n = len(self.fake.urls)
        s2 = dbn.series(dbn.calc_id(s["id"]).split(":", 1)[1], 5)
        self.assertEqual((len(self.fake.urls), s2["obs"]), (n, s["obs"]))

    def test_weo_latest_alias_and_lowercase_series(self):
        s = dbn.series("IMF.WEO_X3A_LATEST.BRA.NGDP_RPCH.PCENT_CHANGE", 5)
        self.assertEqual((s["freq"], s["unit"]), ("A", "Percent change"))
        self.assertEqual(s["url"], "https://db.nomics.world/IMF/WEO:latest/BRA.NGDP_RPCH.pcent_change")
        dates = [o["date"] for o in s["obs"]]
        self.assertTrue(all(d.endswith("-12-31") for d in dates))
        self.assertEqual(dates[-1], "2030-12-31")  # projections kept
        self.assertEqual(json.loads(store.kv_get("dbn:real:IMF/WEO:LATEST/BRA.NGDP_RPCH.PCENT_CHANGE")),
                         ["IMF", "WEO:latest", "BRA.NGDP_RPCH.pcent_change"])

    def test_errors(self):
        with self.assertRaises(LookupError):
            dbn.series("NOPE.X.Y", 5)
        with self.assertRaises(LookupError):
            dbn.series("EUROSTAT.NO_SUCH_DATASET.M.X", 5)
        with self.assertRaises(LookupError):
            dbn.series("EUROSTAT.EI_BSCO_M.M.NO.SUCH", 5)

    def test_parse_frequencies(self):
        doc = {"series": {"docs": [{"@frequency": "quarterly", "series_code": "Q.X", "series_name": "  Quarterly  X ",
                                    "period": ["2025-Q1", "2025-Q2"], "value": [1, "NA"]}]}}
        p = dbn.parse(doc)
        self.assertEqual((p["freq"], p["obs"], p["label"]), ("Q", [["2025-01-01", 1.0]], "Quarterly X"))
        self.assertEqual(dbn.period_start("2025-W02"), "2025-01-06")
        self.assertEqual(dbn.period_start("2025-S2"), "2025-07-01")
        self.assertEqual(dbn._freq({"dimensions": {"FREQ": "D"}}), "D")
        self.assertEqual(len(dbn.trim([[f"{y}-12-31", 1.0] for y in range(1990, Y)], "A", 3)), 15)

    def test_search_ids_round_trip(self):
        rows = dbn.search("consumer prices brazil")
        ids = [r["id"] for r in rows]
        # KEI (fresh) before the dataset not indexed for years; the unemployment row fails the all-terms filter.
        self.assertEqual(ids, ["DBN:OECD.DSD_KEI_X40_DF_KEI.BRA.A.CP.IX._Z._Z._Z",
                               "DBN:OECD.DSD_STES_REVISIONS_X40_DF_STES_REVISIONS.BRA.M.CP.IX._Z.200101",
                               "DBN:OECD.DSD_KEI_X40_DF_KEI.BRA.M.CP.GR._Z._Z.GY"])
        r = rows[0]
        self.assertEqual(set(r), {"id", "code", "name", "source", "freq", "unit", "updated", "active"})
        self.assertEqual((r["freq"], r["updated"], r["source"]), ("A", "2026-06-16", "DBnomics · OECD DSD_KEI@DF_KEI"))
        for x in rows:
            self.assertRegex(x["id"], r"^[A-Z]+:[A-Z0-9_.\-]+$")
        # Remembered: series() goes straight to the real codes, without the provider list or a dataset search.
        self.assertEqual(dbn.resolve(rows[2]["code"]), ("OECD", "DSD_KEI@DF_KEI", "BRA.M.CP.GR._Z._Z.GY"))
        self.assertEqual(dbn.search(""), [])

    def test_test_message(self):
        with mock.patch.object(dbn, "get_json", return_value={"series": {"docs": [{"period": ["2026-10"], "value": [1.1202]}]}}):
            self.assertIn("1.1202 em 2026-10", dbn.test())
        with mock.patch.object(dbn, "get_json", return_value={"series": {"docs": []}}):
            with self.assertRaises(SourceError):
                dbn.test()


if __name__ == "__main__":
    unittest.main()
