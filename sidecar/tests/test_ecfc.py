from _isolation import TMP as _TMP  # noqa: F401  (must come before personalbb_worker)

"""ECFC (economic forecasts): source parsers (Philadelphia Fed SPF / Livingston, ECB SPF and staff projections, OECD
Economic Outlook, EC AMECO, recession models and markets), the providers, the composite (definitions, exclusions,
actual / estimate / forecast cells) and the three routes.

No network: every source call is patched; samples mirror the published files (column names and codes as checked live on
2026-12-03)."""

import io
import json
import unittest
import zipfile
from datetime import date
from unittest import mock

from personalbb_worker import config, ecfc, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import ameco, bcb, bcb_olinda, ecb_spf, fred, imfweo, kalshi, oecd_eo, polymarket_gamma, recession, spf_philly

TODAY = date(2026, 12, 3)
ING = "2026-12-03T10:00:00+00:00"


def _blocked(*a, **k):
    raise SourceError("TEST", "rede bloqueada no teste / network blocked in tests")


class Offline(unittest.TestCase):
    """Every network entry point the ECFC code can reach raises; tests patch what they need on top."""

    def setUp(self):
        targets = [(spf_philly, "get_bytes"), (ecb_spf, "get_bytes"), (oecd_eo, "get_bytes"), (ameco, "cached_file"),
                   (recession, "get_bytes"), (fred, "public_many"), (fred, "meta_many"), (bcb, "series"), (bcb_olinda, "focus"),
                   (polymarket_gamma, "search"), (kalshi, "series_events"), (ecfc, "get_json"), (imfweo, "get_json")]
        for mod, name in targets:
            p = mock.patch.object(mod, name, side_effect=_blocked)
            p.start()
            self.addCleanup(p.stop)
        store.db().execute("DELETE FROM kv WHERE k LIKE 'ecfc:%'")
        store.db().commit()


def _sheet(header: list, rows: list) -> dict:
    cells = {(0, c): h for c, h in enumerate(header)}
    for r, row in enumerate(rows, 1):
        for c, v in enumerate(row):
            if v is not None:
                cells[(r, c)] = v
    return cells


# ------------------------------------------------------------------ source parsers

class SpfPhillyTest(unittest.TestCase):
    def test_parse_levels_and_growth(self):
        lv = {"RGDP": _sheet(["YEAR", "QUARTER", "RGDP1", "RGDP2", "RGDP3", "RGDPA", "RGDPB"],
                             [[2004.0, 4.0, 1.0, 2.0, 3.0, 4.0, 5.0], [2026.0, 4.0, 24000.0, 24100.0, 24200.0, 24300.0, 24800.0]]),
              "CPI": _sheet(["YEAR", "QUARTER", "CPI2", "CPIA", "CPIB"], [[2026.0, 4.0, 3.2, 3.1, "#N/A"]])}
        out = spf_philly.parse_spf(lv, ("RGDP", "CPI", "UNEMP"))
        self.assertEqual(out["RGDP"]["2026Q4"], {"1": 24000.0, "2": 24100.0, "3": 24200.0, "A": 24300.0, "B": 24800.0})
        self.assertNotIn("2004Q4", out["RGDP"])  # before FIRST_YEAR
        self.assertEqual(out["CPI"]["2026Q4"], {"2": 3.2, "A": 3.1})  # text cells are not numbers
        gr = {"RGDP": _sheet(["YEAR", "QUARTER", "DRGDP2", "DRGDP3"], [[2026.0, 4.0, 2.1, 1.9]])}
        self.assertEqual(spf_philly.parse_spf(gr, ("RGDP",))["RGDP"]["2026Q4"], {"2": 2.1, "3": 1.9})
        with self.assertRaises(SourceError):
            spf_philly.parse_spf({"OTHER": _sheet(["A"], [[1.0]])}, ("RGDP",))

    def test_prob_livingston_and_dates(self):
        pr = {"RECESS": _sheet(["YEAR", "QUARTER", "RECESS1", "RECESS2", "RECESS5"], [[2026.0, 4.0, 11.5, 17.4, 21.8]])}
        self.assertEqual(spf_philly.parse_prob(pr), {"2026Q4": {"1": 11.5, "2": 17.4, "5": 21.8}})
        serial = float((date(2026, 6, 1) - date(1899, 12, 30)).days)
        liv = {"RGDPX": _sheet(["DATE", "RGDPX_BY", "RGDPX_ZY", "RGDPX_1Y"], [[serial, 23000.0, 23500.0, 24000.0]])}
        self.assertEqual(spf_philly.parse_livingston(liv)["RGDPX"]["2026-06-01"], {"BY": 23000.0, "ZY": 23500.0, "1Y": 24000.0})
        self.assertEqual(spf_philly.excel_day(serial), "2026-06-01")
        self.assertIsNone(spf_philly.excel_day("x"))
        self.assertEqual(spf_philly.latest_round({"RGDP": {"2026Q3": {}, "2026Q4": {}}, "CPI": {"2025Q4": {}}}), "2026Q4")
        self.assertEqual(spf_philly.round_date("2026Q4"), "2026-11-15")

    def test_sheets_rejects_non_xlsx(self):
        with mock.patch.object(spf_philly, "get_bytes", return_value=b"<html>"):
            with self.assertRaises(SourceError):
                spf_philly._sheets("https://example.invalid/x.xlsx")


class EcbTest(unittest.TestCase):
    ROWS = [{"FCT_TOPIC": "RGDP", "FCT_BREAKDOWN": "POINT", "FCT_HORIZON": "2027", "TIME_PERIOD": "2026-Q4", "OBS_VALUE": "1.2"},
            {"FCT_TOPIC": "RGDP", "FCT_BREAKDOWN": "POINT", "FCT_HORIZON": "2027", "TIME_PERIOD": "2026-Q3", "OBS_VALUE": "1.1"},
            {"FCT_TOPIC": "HICP", "FCT_BREAKDOWN": "POINT", "FCT_HORIZON": "P21M", "TIME_PERIOD": "2028-Q2", "OBS_VALUE": "2.0"},
            {"FCT_TOPIC": "HICP", "FCT_BREAKDOWN": "TN1_0", "FCT_HORIZON": "2027", "TIME_PERIOD": "2026-Q4", "OBS_VALUE": "0.7"},
            {"FCT_TOPIC": "XYZ", "FCT_BREAKDOWN": "POINT", "FCT_HORIZON": "2027", "TIME_PERIOD": "2026-Q4", "OBS_VALUE": "9"}]

    def test_spf_points_and_latest_round(self):
        pts = ecb_spf.parse_spf_points(self.ROWS)
        self.assertEqual(pts["RGDP"]["2027"], {"2026Q4": 1.2, "2026Q3": 1.1})
        self.assertNotIn("XYZ", pts)
        # the rolling P21M horizon carries the target quarter (2028Q2), not the round
        self.assertEqual(ecb_spf.latest_spf_round(pts), "2026Q4")
        self.assertEqual(ecb_spf.round_date("2026Q4"), "2026-10-28")

    def test_bins(self):
        self.assertTrue(ecb_spf.negative_bin("TN1_0"))
        self.assertTrue(ecb_spf.negative_bin("FN1_0TN0_6"))
        self.assertTrue(ecb_spf.negative_bin("FN0_5TN0_1"))
        self.assertFalse(ecb_spf.negative_bin("F0_0T0_4"))
        self.assertFalse(ecb_spf.negative_bin("F4_0"))
        rows = [{"FCT_BREAKDOWN": b, "TIME_PERIOD": "2026-Q4", "OBS_VALUE": v} for b, v in
                (("TN1_0", "0.70"), ("FN1_0TN0_6", "0.81"), ("FN0_5TN0_1", "2.54"), ("F0_0T0_4", "7.58"), ("POINT", "1.2"))]
        bins = ecb_spf.parse_bins(rows)
        self.assertEqual(bins["round"], "2026Q4")
        self.assertAlmostEqual(ecb_spf.prob_negative(bins), 4.05, places=6)
        self.assertIsNone(ecb_spf.prob_negative({"bins": {}}))
        with self.assertRaises(ValueError):
            ecb_spf.spf_bins("RGDP", "P21M")

    def test_mpd(self):
        rows = [{"PD_SEAS_EX": "S26", "PD_ITEM": "YER", "TIME_PERIOD": "2026", "OBS_VALUE": "1.2", "SERIES_DENOM": "A"},
                {"PD_SEAS_EX": "S26", "PD_ITEM": "YER", "TIME_PERIOD": "2026", "OBS_VALUE": "999", "SERIES_DENOM": "E"},
                {"PD_SEAS_EX": "G26", "PD_ITEM": "HIC", "TIME_PERIOD": "2026", "OBS_VALUE": "2.1", "SERIES_DENOM": "A"},
                {"PD_SEAS_EX": "XX", "PD_ITEM": "HIC", "TIME_PERIOD": "2026", "OBS_VALUE": "2.1", "SERIES_DENOM": "A"}]
        ann = ecb_spf.parse_mpd_annual(rows)
        self.assertEqual(ann, {"S26": {"YER": {"2026": 1.2}}, "G26": {"HIC": {"2026": 2.1}}})
        self.assertEqual(ecb_spf.latest_exercise(ann), "S26")
        self.assertEqual(ecb_spf.mpd_date("A25"), "2025-12-12")
        self.assertIsNone(ecb_spf.mpd_date("Z25"))
        q = ecb_spf.parse_mpd_quarterly([{"PD_ITEM": "YER", "TIME_PERIOD": "2026-Q4", "OBS_VALUE": "0.3", "SERIES_DENOM": "P", "OBS_STATUS": "F"}])
        self.assertEqual(q["YER"], {"denom": "P", "values": {"2026Q4": 0.3}, "status": {"2026Q4": "F"}})

    def test_csv_guard(self):
        with mock.patch.object(ecb_spf, "get_bytes", return_value=b"<html>error</html>"):
            with self.assertRaises(SourceError):
                ecb_spf._csv("https://example.invalid")
        body = ("KEY,FREQ,REF_AREA,FCT_TOPIC,FCT_BREAKDOWN,FCT_HORIZON,SURVEY_FREQ,FCT_SOURCE,TIME_PERIOD,OBS_VALUE\n"
                "SPF.Q.U2.RGDP.POINT.2027.Q.AVG,Q,U2,RGDP,POINT,2027,Q,AVG,2026-Q4,1.2\n").encode()
        with mock.patch.object(ecb_spf, "get_bytes", return_value=body):
            self.assertEqual(ecb_spf.parse_spf_points(ecb_spf._csv("https://example.invalid"))["RGDP"]["2027"], {"2026Q4": 1.2})


class OecdEoTest(unittest.TestCase):
    CSV = ("DATAFLOW,REF_AREA,MEASURE,FREQ,TIME_PERIOD,OBS_VALUE,OBS_STATUS\n"
           "OECD.ECO.MAD:DSD_EO@DF_EO(1.5),JPN,GDPV_ANNPCT,A,2026,0.7,\n"
           "OECD.ECO.MAD:DSD_EO@DF_EO(1.5),JPN,GDPV,Q,2026-Q3,560000,\n"
           "OECD.ECO.MAD:DSD_EO@DF_EO(1.5),JPN,UNR,Q,2026-Q4,2.7,\n"
           "OECD.ECO.MAD:DSD_EO@DF_EO(1.5),JPN,UNR,M,2026-11,2.6,\n"
           "OECD.ECO.MAD:DSD_EO@DF_EO(1.5),JPN,IRL,A,2026,NaN,\n")
    COV = ("STRUCTURE,STRUCTURE_ID,STRUCTURE_NAME,ACTION,REF_AREA,Reference area,MEASURE,Measure,FREQ,Frequency of observation,TIME_PERIOD,"
           "Time period,OBS_VALUE\n"
           "DATAFLOW,OECD.ECO.MAD:DSD_EO@DF_EO(1.5),Economic Outlook 119,I,USA,United States,GDPV_ANNPCT,growth,A,Annual,2026,,1.95\n"
           "DATAFLOW,OECD.ECO.MAD:DSD_EO@DF_EO(1.5),Economic Outlook 119,I,EA17,Euro area,GDPV_ANNPCT,growth,A,Annual,2026,,1.0\n")

    def test_parse(self):
        d = oecd_eo.parse(self.CSV)
        self.assertEqual(d["version"], "1.5")
        jp = d["areas"]["JPN"]
        self.assertEqual(jp["GDPV_ANNPCT"]["A"], {"2026": 0.7})
        self.assertEqual(jp["GDPV"]["Q"], {"2026Q3": 560000.0})
        self.assertEqual(jp["UNR"], {"Q": {"2026Q4": 2.7}})  # monthly rows ignored
        self.assertNotIn("IRL", jp)  # NaN is not a value
        with self.assertRaises(SourceError):
            oecd_eo.parse("DATAFLOW,REF_AREA\n")

    def test_coverage_and_edition(self):
        cov = oecd_eo.parse_coverage(self.COV)
        self.assertEqual((cov["edition"], cov["number"], cov["version"], cov["areas"]), ("Economic Outlook 119", 119, "1.5", ["EA17", "USA"]))
        self.assertEqual(oecd_eo.edition_month(119), "2026-06")
        self.assertEqual(oecd_eo.edition_month(120), "2026-12")
        self.assertEqual(oecd_eo.edition_month(121), "2027-06")
        self.assertIsNone(oecd_eo.edition_month(None))
        with self.assertRaises(ValueError):
            oecd_eo.area("JPN;DROP")


class AmecoTest(unittest.TestCase):
    def _zip(self) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            info = zipfile.ZipInfo("AMECO1.TXT", date_time=(2026, 11, 27, 10, 0, 0))
            z.writestr(info, "CODE;COUNTRY;SUB-CHAPTER;TITLE;UNIT;2013;2025;2026;\n"
                             "JPN.1.1.0.0.OVGD;Japan;x;GDP;bn;90;100;101;\n"
                             "JPN.1.0.0.0.ZUTN;Japan;x;Unemployment;%;4;2.5;NA;\n"
                             "JPN.1.0.0.0.XXXX;Japan;x;Other;%;1;1;1;\n"
                             "ROM.1.0.319.0.UDGG;Romania;x;Debt;%;30;55;59;\n")
        return buf.getvalue()

    def test_parse(self):
        d = ameco.parse(self._zip(), 2014)
        self.assertEqual(d["built"], "2026-11-27")
        self.assertEqual(d["countries"]["JPN"]["OVGD"], {"2025": 100.0, "2026": 101.0})  # 2013 < first year
        self.assertEqual(d["countries"]["JPN"]["ZUTN"], {"2025": 2.5})  # NA is missing, not zero
        self.assertNotIn("XXXX", d["countries"]["JPN"])
        self.assertEqual(d["countries"]["ROM"]["UDGG"]["2026"], 59.0)
        with self.assertRaises(SourceError):
            ameco.parse(b"not a zip", 2014)

    def test_season(self):
        self.assertEqual(ameco.season("2026-11-27"), "Autumn 2026")
        self.assertEqual(ameco.season("2026-05-15"), "Spring 2026")
        self.assertEqual(ameco.season("2027-02-10"), "Autumn 2026")
        self.assertIsNone(ameco.season(None))


class RecessionSourceTest(unittest.TestCase):
    def test_probit(self):
        # NY Fed allmonth.xls: October 2026 spread 0.981 → 12.4158 % for October 2027
        self.assertAlmostEqual(recession.probit(0.981), 12.4158, places=2)
        self.assertGreater(recession.probit(-1.0), 50.0)

    def test_latest_prob(self):
        rows = [{"date": "2026-10-01", "spread": 0.981, "prob": 20.0, "nber": 0.0}, {"date": "2027-10-01", "spread": None, "prob": 12.4158, "nber": None},
                {"date": "2027-11-01", "spread": None, "prob": None, "nber": None}]
        self.assertEqual(recession.latest_prob(rows), {"target": "2027-10-01", "value": 12.4158, "spread_month": "2026-10-01", "spread": 0.981})
        self.assertIsNone(recession.latest_prob([]))

    def test_allmonth_guard(self):
        with self.assertRaises(SourceError):
            recession.parse_allmonth(b"<html>")

    def test_pick_market(self):
        ev = [{"question": "Japan recession in 2026?", "kind": "binary", "outcomes": [{"price": 0.115}], "close_time": "2027-05-01T00:00:00Z",
               "url": "u1", "venue": "polymarket"},
              {"question": "Japan recession in 2027?", "kind": "binary", "outcomes": [{"price": 0.2}], "close_time": "2028-05-01", "url": "u2"},
              {"question": "Japan election winner?", "kind": "binary", "outcomes": [{"price": 0.5}], "close_time": "2027-01-01"},
              {"question": "US recession by end of 2027?", "kind": "binary", "outcomes": [{"price": 0.35}], "close_time": "2027-12-31"},
              {"question": "Japan recession in 2025?", "kind": "binary", "outcomes": [{"price": 0.01}], "close_time": "2026-05-01"}]
        hit = recession.pick_market(ev, "JPN", TODAY)
        self.assertEqual((hit["value"], hit["question"]), (20.0, "Japan recession in 2027?"))  # nearest to 12 months ahead, still open
        self.assertEqual(recession.pick_market(ev, "USA", TODAY)["value"], 35.0)
        self.assertIsNone(recession.pick_market(ev, "BRA", TODAY))
        self.assertIsNone(recession.pick_market(ev, "XXX", TODAY))

    def test_country_patterns(self):
        def ev(q):
            return [{"question": q, "kind": "binary", "outcomes": [{"price": 0.3}], "close_time": "2027-12-31"}]
        for q, iso3 in (("Will the U.S. enter a recession in 2027?", "USA"), ("U.S. recession in 2027?", "USA"), ("US recession in 2026?", "USA"),
                        ("Will America enter a recession?", "USA"), ("U.K. recession in 2027?", "GBR"), ("UK recession in 2027?", "GBR")):
            self.assertIsNotNone(recession.pick_market(ev(q), iso3, TODAY), q)
        for q, iso3 in (("Latin America recession 2027?", "USA"), ("Will South America enter a recession?", "USA"),
                        ("Ukraine recession in 2027?", "GBR"), ("Australia recession in 2027?", "USA")):
            self.assertIsNone(recession.pick_market(ev(q), iso3, TODAY), q)

    def test_kalshi_pick(self):
        ev = [{"url": "https://kalshi.com/markets/kxwrecss", "outcomes": [
            {"id": "KXWRECSS-26-PRC", "name": "China", "price": 0.0255, "close_time": "2027-12-31T00:00:00Z"},
            {"id": "KXWRECSS-26-IN", "name": "India", "price": 0.007, "close_time": "2027-12-31"}]}]
        hit = recession.kalshi_pick(ev, "CHN")
        self.assertEqual((hit["value"], hit["year"], hit["question"], hit["venue"]), (2.55, "2026", "China: recession in 2026", "kalshi"))
        self.assertIsNone(recession.kalshi_pick(ev, "BRA"))

    def test_market_swallows_errors(self):
        with mock.patch.object(polymarket_gamma, "search", side_effect=_blocked), mock.patch.object(kalshi, "series_events", side_effect=_blocked):
            self.assertIsNone(recession.market("JPN"))


# ------------------------------------------------------------------ ECFC pure helpers

def box(pid, kind="official", as_of="2026-10", **_):
    return ecfc.new_box(pid, pid.upper(), kind, as_of)


class HelpersTest(unittest.TestCase):
    def test_periods_and_quarters(self):
        self.assertEqual(ecfc.qshift("2026Q4", 1), "2027Q1")
        self.assertEqual(ecfc.qshift("2026Q1", -5), "2024Q4")
        self.assertEqual(ecfc.period_end("2026Q1"), date(2026, 3, 31))
        self.assertEqual(ecfc.period_end("2026Q4"), date(2026, 12, 31))
        self.assertEqual(ecfc.period_end("2025"), date(2025, 12, 31))
        self.assertEqual(ecfc.qlabel("2026Q4"), "Q4 26")
        self.assertEqual(ecfc.date_kind("2025", 75, TODAY), "actual")
        self.assertEqual(ecfc.date_kind("2026", 75, TODAY), "forecast")
        self.assertEqual(ecfc.date_kind("2026", 75, date(2027, 1, 10)), "estimate")
        self.assertEqual(ecfc.date_kind("2026Q3", 45, date(2026, 11, 1)), "estimate")
        self.assertEqual(ecfc.date_kind("2026Q3", 45, TODAY), "actual")
        self.assertEqual(ecfc.date_kind("2026Q4", 45, TODAY), "forecast")

    def test_periods_aggregation(self):
        monthly = [(f"{y}-{m:02d}-01", float(m)) for y in (2025, 2026) for m in range(1, 13) if not (y == 2026 and m > 10)]
        a = ecfc.periods(monthly, "A", "avg", 12)
        self.assertEqual(a, {"2025": 6.5})  # 2026 incomplete
        self.assertEqual(ecfc.periods(monthly, "A", "eop", 12), {"2025": 12.0})
        q = ecfc.periods(monthly, "Q", "avg", 12)
        self.assertEqual((q["2025Q1"], q["2026Q3"]), (2.0, 8.0))
        self.assertNotIn("2026Q4", q)
        daily = [("2025-12-30", 4.5), ("2026-01-05", 4.25), ("2026-11-30", 3.75)]
        self.assertEqual(ecfc.periods(daily, "A", "eop", None), {"2025": 4.5})  # 2026 not over

    def test_chain_yoy(self):
        lv = {f"{y}Q{q}": 100.0 for y in (2025, 2026) for q in range(1, 5) if (y, q) <= (2026, 3)}
        out = ecfc.chain_yoy(lv, {"2026Q4": 4.0, "2027Q1": 4.0}, ["2026Q4", "2027Q1"])
        self.assertAlmostEqual(out["2026Q4"], (1.04 ** 0.25 - 1) * 100, places=9)
        self.assertAlmostEqual(out["2027Q1"], (1.04 ** 0.5 - 1) * 100, places=9)
        self.assertAlmostEqual(ecfc.qoq_from_saar(ecfc.saar_from_qoq(0.5)), 0.5)

    def test_resolve_and_fx(self):
        self.assertEqual(ecfc.resolve("EA")["iso3"], "EMU")
        self.assertEqual(ecfc.resolve("euro area")["oecd"], "EA17")
        jp = ecfc.resolve("JPN")
        self.assertEqual((jp["iso3"], jp["iso2"], jp["ccy"]), ("JPN", "JP", "JPY"))
        self.assertEqual(ecfc.resolve("Japan")["iso3"], "JPN")
        self.assertEqual(ecfc.resolve("ROU")["ameco"], ("ROM",))
        for bad in ("", "Atlantis"):
            with self.assertRaises(ValueError):
                ecfc.resolve(bad)
        self.assertEqual(ecfc.fx_pair("JPY"), "USDJPY")
        self.assertEqual(ecfc.fx_pair("EUR"), "EURUSD")
        self.assertIsNone(ecfc.fx_pair("USD"))
        self.assertAlmostEqual(ecfc.to_pair("EUR", 0.8), 1.25)
        self.assertEqual(ecfc.to_pair("JPY", 150.0), 150.0)
        self.assertIsNone(ecfc.to_pair("JPY", None))

    def test_canon(self):
        self.assertEqual(ecfc.canon("cpi", "A", "BRA"), "decdec")
        self.assertEqual(ecfc.canon("core", "A", "BRA"), "avg")
        self.assertEqual(ecfc.canon("cpi", "A", "USA"), "avg")
        self.assertEqual(ecfc.canon("policy", "A", "USA"), "eop")
        self.assertEqual(ecfc.canon("gdp", "Q", "USA"), "saar")
        self.assertEqual(ecfc.canon("gdp", "Q", "DEU"), "qoq")
        self.assertEqual(ecfc.canon("gdp", "Q", "BRA"), "yoy")

    def test_misc(self):
        self.assertEqual(ecfc.focus_ref("4/2026"), "2026Q4")
        self.assertEqual(ecfc.focus_ref("2027"), "2027")
        self.assertIsNone(ecfc.focus_ref("x"))
        self.assertEqual(ecfc.weo_month("World Economic Outlook (October 2026)"), "2026-10")
        self.assertIsNone(ecfc.weo_month(None))
        self.assertEqual(ecfc.exercise_name("S26"), "September 2026")
        rows = [{"Indicador": "Selic", "tipoCalculo": t} for t in "CL"] + [{"Indicador": "IPCA", "tipoCalculo": t} for t in "CML"]
        self.assertEqual(ecfc.top5_ranking(rows), {"Selic": "C", "IPCA": "M"})
        b = box("x")
        for bad in (None, True, "n/a", float("nan")):
            ecfc.put(b, "A", "gdp", "2026", "avg", bad)
        self.assertEqual(b["A"], {})  # missing never becomes zero


class CompositeTest(unittest.TestCase):
    def boxes(self):
        imf, oecd, spf, liv, fed = box("imf"), box("oecd", as_of="2026-06"), box("spf", "private", "2026-11-15"), box("liv", "private", "2026-06-01"), box("fed")
        ecfc.put(imf, "A", "cpi", "2027", "avg", 2.0)
        ecfc.put(oecd, "A", "cpi", "2027", "avg", 2.4)
        ecfc.put(spf, "A", "cpi", "2027", "q4q4", 3.0)
        ecfc.put(liv, "A", "cpi", "2027", "avg", 2.2)
        ecfc.put(fed, "A", "cpi", "2027", "q4q4", 2.5, "pce")
        for b, v in ((imf, 2.9), (oecd, 2.7)):
            ecfc.put(b, "A", "gdp", "2024", "avg", v)
        return {b["id"]: b for b in (imf, oecd, spf, liv, fed)}

    def test_median_and_exclusions(self):
        c = ecfc.build_cell("cpi", "2027", "A", "forecast", self.boxes(), "composite", "all", "avg", set())
        self.assertEqual((c["value"], c["n"], c["min"], c["max"]), (2.2, 3, 2.0, 2.4))
        self.assertEqual(c["contributors"], {"imf": 2.0, "oecd": 2.4, "liv": 2.2})
        self.assertEqual(c["excluded"], {"spf": {"value": 3.0, "why": "basis:q4q4"}, "fed": {"value": 2.5, "why": "pce"}})
        p = ecfc.build_cell("cpi", "2027", "A", "forecast", self.boxes(), "composite", "private", "avg", set())
        self.assertEqual((p["value"], p["n"]), (2.2, 1))
        o = ecfc.build_cell("cpi", "2027", "A", "forecast", self.boxes(), "composite", "official", "avg", set())
        self.assertEqual((o["value"], o["n"]), (2.2, 2))
        one = ecfc.build_cell("cpi", "2027", "A", "forecast", self.boxes(), "spf", "all", "avg", set())
        self.assertEqual((one["value"], one["n"]), (3.0, 1))  # a single contributor shows its own definition, labelled
        self.assertIn(["outra definição: 4º tri sobre 4º tri", "another definition: Q4 over Q4"], one["notes"])
        none = ecfc.build_cell("cpi", "2028", "A", "forecast", self.boxes(), "composite", "all", "avg", set())
        self.assertIsNone(none["value"])
        self.assertEqual(none["n"], 0)
        self.assertIn("why", none)

    def test_actual_cells(self):
        bx = self.boxes()
        c = ecfc.build_cell("gdp", "2024", "A", "actual", bx, "composite", "all", "avg", set())
        self.assertEqual((c["value"], c["kind"], c["source"]), (2.7, "actual", "oecd"))  # full precision before the IMF's rounded values
        del bx["oecd"]
        c = ecfc.build_cell("gdp", "2024", "A", "actual", bx, "composite", "all", "avg", set())
        self.assertEqual((c["value"], c["source"]), (2.9, "imf"))
        nat = ecfc.new_box("nat", "National data", "actual", TODAY.isoformat())
        ecfc.put(nat, "A", "gdp", "2024", "avg", 2.8)
        c = ecfc.build_cell("gdp", "2024", "A", "actual", {"nat": nat, **bx}, "composite", "all", "avg", set())
        self.assertEqual((c["value"], c["source"]), (2.8, "nat"))
        # a value published before the period was over is a forecast, not an actual: shown as an estimate
        early = box("imf", as_of="2026-10")
        ecfc.put(early, "A", "gdp", "2026", "avg", 2.0)
        c = ecfc.build_cell("gdp", "2026", "A", "actual", {"imf": early}, "composite", "all", "avg", set())
        self.assertEqual((c["value"], c["kind"], c["n"]), (2.0, "estimate", 1))
        # nothing at all: stays an actual cell without a value, with the reason
        c = ecfc.build_cell("gdp", "2019", "A", "actual", {"imf": early}, "composite", "all", "avg", set())
        self.assertEqual((c["value"], c["kind"]), (None, "actual"))
        self.assertEqual(c["why"][1], "no published value in the sources used")

    def test_year_end_proxy_and_technical(self):
        oecd = box("oecd", as_of="2026-06")
        ecfc.put(oecd, "A", "policy", "2027", "q4", 2.0)
        ecfc.put(oecd, "A", "fx", "2027", "q4", 150.0, "technical")
        focus = box("focus", "private", "2026-11-27")
        ecfc.put(focus, "A", "policy", "2027", "eop", 2.5)
        c = ecfc.build_cell("policy", "2027", "A", "forecast", {"oecd": oecd, "focus": focus}, "composite", "all", "eop", {"q4"})
        self.assertEqual((c["value"], c["n"]), (2.25, 2))
        self.assertIn(["outra definição: média do 4º tri", "another definition: Q4 average"], c["notes"])
        fx = ecfc.build_cell("fx", "2027", "A", "forecast", {"oecd": oecd}, "composite", "all", "eop", {"q4"})
        self.assertIsNone(fx["value"])
        self.assertEqual(fx["excluded"]["oecd"]["why"], "technical")

    def test_compose_columns_and_rows(self):
        c = ecfc.resolve("USA")
        imf = box("imf")
        for y in range(2018, 2030):
            ecfc.put(imf, "A", "gdp", str(y), "avg", 2.0)
        ecfc.put(imf, "A", "cpi", "2027", "avg", 2.1)
        oecd = box("oecd", as_of="2026-06")
        ecfc.put(oecd, "A", "gdp_cons", "2027", "avg", 1.5)
        g = ecfc.compose(c, {"imf": imf, "oecd": oecd}, "A", "composite", "all", TODAY)
        self.assertEqual([x["label"] for x in g["columns"]], [str(y) for y in range(2018, 2030)])
        self.assertEqual([x["kind"] for x in g["columns"]][7:9], ["actual", "forecast"])
        act = g["sections"][0]
        self.assertEqual([r["id"] for r in act["rows"]], ["gdp", "gdp_cons"])
        self.assertTrue(act["rows"][0]["expandable"])
        self.assertEqual(act["rows"][1]["parent"], "gdp")
        omitted = {r["id"] for r in g["omitted_rows"]}
        self.assertIn("ip", omitted)
        self.assertNotIn("fx", omitted)  # the United States has no FX row at all
        q = ecfc.compose(c, {"imf": imf}, "Q", "composite", "all", TODAY)
        self.assertEqual(q["columns"][0]["label"], "Q4 25")
        self.assertEqual(len(q["columns"]), 10)
        self.assertEqual(q["sections"], [])


# ------------------------------------------------------------------ providers

def _qobs(start_year, values):
    return [(f"{start_year + i // 4}-{(i % 4) * 3 + 1:02d}-01", v) for i, v in enumerate(values)]


class ProvidersTest(Offline):
    def test_spf(self):
        lv = {"RGDP": {"2026Q4": {"1": 24000.0, "2": 24100.0, "A": 24300.0, "B": 24800.0}},
              "CPI": {"2026Q4": {"2": 3.2, "3": 2.8, "A": 3.1, "B": 2.6}}, "UNEMP": {"2026Q4": {"2": 4.3, "A": 4.25}},
              "HOUSING": {"2026Q4": {"2": 1.29, "A": 1.36}}}
        gr = {"RGDP": {"2026Q4": {"2": 2.0, "3": 1.8}}}
        fred_obs = {"GDPC1": _qobs(2025, [23600.0, 23650.0, 23750.0, 23800.0, 23900.0, 23950.0, 24000.0]),
                    "CPIAUCSL": [(f"{2025 + (m - 1) // 12}-{(m - 1) % 12 + 1:02d}-01", 300.0 + m) for m in range(1, 22)]}
        with mock.patch.object(spf_philly, "spf_levels", return_value=(lv, ING, False)), \
                mock.patch.object(spf_philly, "spf_growth", return_value=(gr, ING, False)), \
                mock.patch.object(ecfc, "us_fred", return_value=(fred_obs, ING, False)):
            b = ecfc.p_spf(ecfc.resolve("USA"))
            self.assertEqual((b["kind"], b["edition"], b["as_of"]), ("private", "2026 Q4", "2026-11-15"))
            (basis, v, fl), = b["A"]["gdp"]["2026"]
            self.assertEqual((basis, fl), ("avg", ("derived",)))
            self.assertAlmostEqual(v, (24300 / 23700 - 1) * 100)  # survey-year level over FRED's 2025 average
            self.assertAlmostEqual(b["A"]["gdp"]["2027"][0][1], (24800 / 24300 - 1) * 100)
            self.assertEqual(b["A"]["cpi"]["2026"], [("q4q4", 3.1, ())])
            self.assertEqual(b["A"]["housing"]["2026"], [("avg", 1.36, ())])
            self.assertEqual(b["Q"]["gdp"]["2026Q4"][0], ("saar", 2.0, ()))
            self.assertEqual(b["Q"]["gdp"]["2027Q1"][0], ("saar", 1.8, ()))
            self.assertEqual(b["Q"]["unemp"]["2026Q4"], [("qavg", 4.3, ())])
            self.assertIn("2026Q4", b["Q"]["cpi"])  # derived y/y from FRED CPI levels plus the survey's q/q
        # FRED's level no longer matches the survey's known quarter (base-year change): no growth for the survey year
        bad = {"GDPC1": _qobs(2025, [30000.0] * 7)}
        with mock.patch.object(spf_philly, "spf_levels", return_value=(lv, ING, False)), \
                mock.patch.object(spf_philly, "spf_growth", return_value=(gr, ING, False)), \
                mock.patch.object(ecfc, "us_fred", return_value=(bad, ING, False)):
            b = ecfc.p_spf(ecfc.resolve("USA"))
            self.assertNotIn("2026", b["A"]["gdp"])
            self.assertIn("2027", b["A"]["gdp"])
        # FRED levels revised up 0.4% after the survey (annual update): the base is put back in the survey's vintage
        revised = {"GDPC1": [(d, v * 1.004) for d, v in fred_obs["GDPC1"]]}
        with mock.patch.object(spf_philly, "spf_levels", return_value=(lv, ING, False)), \
                mock.patch.object(spf_philly, "spf_growth", return_value=(gr, ING, False)), \
                mock.patch.object(ecfc, "us_fred", return_value=(revised, ING, False)):
            b = ecfc.p_spf(ecfc.resolve("USA"))
            self.assertAlmostEqual(b["A"]["gdp"]["2026"][0][1], (24300 / 23700 - 1) * 100)
        self.assertIsNone(ecfc.p_spf(ecfc.resolve("JPN")))

    def test_focus(self):
        annual = [{"Indicador": i, "IndicadorDetalhe": None, "Data": "2026-11-27", "DataReferencia": y, "Mediana": v, "numeroRespondentes": 100}
                  for i, y, v in (("IPCA", "2026", 5.17), ("PIB Total", "2027", 0.9), ("Taxa de desocupação", "2026", 5.2),
                                  ("Dívida bruta do governo geral", "2026", 83.6), ("Conta corrente", "2026", -60.0), ("Selic", "2026", 13.75))]
        quarterly = [{"Indicador": "IPCA", "Data": "2026-11-27", "DataReferencia": "4/2026", "Mediana": 1.0},
                     {"Indicador": "PIB Total", "Data": "2026-11-27", "DataReferencia": "4/2026", "Mediana": 1.5}]

        def latest(entity, extra, select):
            return ({"ExpectativasMercadoAnuais": annual, "ExpectativasMercadoTrimestrais": quarterly}[entity], ING, False)
        actual = {"2026Q1": 1.0, "2026Q2": 1.0, "2026Q3": 1.0}
        with mock.patch.object(ecfc, "_focus_latest", side_effect=latest), \
                mock.patch.object(ecfc, "_weo", return_value=({"BRA": {"2026": 2500.0}}, ING, False)), \
                mock.patch.object(ecfc, "_ipca_quarters", return_value=actual), \
                mock.patch.object(ecfc, "date", wraps=date) as d:
            d.today.return_value = TODAY
            b = ecfc.p_focus(ecfc.resolve("BRA"))
        self.assertEqual(b["A"]["cpi"]["2026"], [("decdec", 5.17, ())])
        self.assertEqual(b["A"]["unemp"]["2026"], [("q4", 5.2, ())])
        self.assertEqual(b["A"]["debt"]["2026"], [("ann", 83.6, ("dbgg",))])
        self.assertEqual(b["A"]["ca"]["2026"], [("ann", -2.4, ("derived",))])
        self.assertEqual(b["A"]["policy"]["2026"], [("eop", 13.75, ())])
        self.assertEqual(b["Q"]["gdp"]["2026Q4"], [("yoy", 1.5, ())])
        (basis, v, fl), = b["Q"]["cpi"]["2026Q4"]
        self.assertEqual((basis, fl), ("yoy", ("derived",)))
        self.assertAlmostEqual(v, (1.01 ** 4 - 1) * 100)
        self.assertIsNone(ecfc.p_focus(ecfc.resolve("USA")))

    def test_ecb_oecd_ec_imf(self):
        mpd = {"exercises": {"S26": {"YER": {"2026": 1.2}, "STN": {"2026": 2.1}, "HEF": {"2026": 2.4}}}, "latest": "S26",
               "quarterly": {"YER": {"denom": "P", "values": {"2026Q4": 0.3}, "status": {}}}}
        with mock.patch.object(ecb_spf, "mpd", return_value=(mpd, ING, False)):
            b = ecfc.p_ecb(ecfc.resolve("EMU"))
            self.assertEqual((b["edition"], b["as_of"]), ("S26", "2026-09-10"))
            self.assertEqual(b["A"]["gdp"]["2026"], [("avg", 1.2, ())])
            self.assertEqual(b["A"]["r3m"]["2026"], [("avg", 2.1, ("mkt",))])
            self.assertEqual(b["Q"]["gdp"]["2026Q4"][0], ("qoq", 0.3, ()))
            self.assertIsNone(ecfc.p_ecb(ecfc.resolve("DEU")))
        cov = {"edition": "Economic Outlook 119", "number": 119, "version": "1.5", "areas": ["JPN"]}
        area = {"GDPV_ANNPCT": {"A": {"2026": 0.7}}, "GDPV": {"Q": {"2026Q1": 100.0, "2026Q2": 100.5}},
                "CPI_YTYPCT": {"A": {"2026": 1.8}}, "IRCB": {"A": {"2026": 0.9}, "Q": {"2026Q4": 1.0}},
                "EXCHUD": {"A": {"2026": 150.0}, "Q": {"2026Q4": 152.0}}, "_version": "1.5"}
        with mock.patch.object(oecd_eo, "coverage", return_value=(cov, ING, False)), mock.patch.object(oecd_eo, "area", return_value=(area, ING, False)):
            b = ecfc.p_oecd(ecfc.resolve("JPN"))
            self.assertEqual((b["name"], b["as_of"]), ("OECD Economic Outlook 119", "2026-06"))
            self.assertEqual(b["A"]["policy"]["2026"], [("q4", 1.0, ())])
            self.assertEqual(b["A"]["fx"]["2026"], [("q4", 152.0, ("technical",))])
            self.assertAlmostEqual(dict((k, v) for k, v, _ in b["Q"]["gdp"]["2026Q2"])["qoq"], 0.5)
            self.assertIsNone(ecfc.p_oecd(ecfc.resolve("BRA")))  # not in this edition's coverage
        am = {"built": "2026-11-27", "countries": {"JPN": {"OVGD": {"2025": 100.0, "2026": 101.0}, "ZCPIN": {"2025": 100.0, "2026": 102.0},
                                                           "ZCPIH": {"2025": 100.0, "2026": 105.0}, "ZUTN": {"2026": 2.5}},
                                                   "DEU": {"ZCPIN": {"2025": 100.0, "2026": 102.0}, "ZCPIH": {"2025": 100.0, "2026": 103.0}}}}
        with mock.patch.object(ameco, "load", return_value=(am, ING, False)):
            b = ecfc.p_ec(ecfc.resolve("JPN"))
            self.assertEqual(b["edition"], "Autumn 2026")
            self.assertAlmostEqual(b["A"]["gdp"]["2026"][0][1], 1.0)
            self.assertAlmostEqual(b["A"]["cpi"]["2026"][0][1], 2.0)  # national CPI outside the EU
            self.assertAlmostEqual(ecfc.p_ec(ecfc.resolve("DEU"))["A"]["cpi"]["2026"][0][1], 3.0)  # HICP in the EU
            self.assertIsNone(ecfc.p_ec(ecfc.resolve("CHN")))

        def weo(ind):
            return ({"IND": {"2026": 6.5}, "EURO": {"2026": 1.1}}, ING, False)
        with mock.patch.object(ecfc, "_weo", side_effect=weo), mock.patch.object(imfweo, "edition", return_value="World Economic Outlook (October 2026)"):
            b = ecfc.p_imf(ecfc.resolve("IND"))
            self.assertEqual(b["as_of"], "2026-10")
            self.assertEqual(b["A"]["gdp"]["2026"], [("avg", 6.5, ("fy",))])
            self.assertEqual(ecfc.p_imf(ecfc.resolve("EMU"))["A"]["gdp"]["2026"], [("avg", 1.1, ())])

    def test_gather_isolates_failures(self):
        def ok(c):
            b = box("imf")
            ecfc.put(b, "A", "gdp", "2026", "avg", 1.0)
            return b

        def boom(c):
            raise SourceError("OECD", "HTTP 429")
        with mock.patch.dict(ecfc.PROVIDERS, {"imf": ok, "oecd": boom, "ec": lambda c: None}, clear=True):
            boxes, errors = ecfc.gather(ecfc.resolve("JPN"))
        self.assertEqual(list(boxes), ["imf"])
        self.assertIn("429", errors["oecd"])


# ------------------------------------------------------------------ recession

class RecessionTest(Offline):
    def test_us(self):
        rows = [{"date": "2026-10-01", "spread": 0.981, "prob": 20.0, "nber": 0.0}, {"date": "2027-10-01", "spread": None, "prob": 12.4158, "nber": None}]
        with mock.patch.object(recession, "nyfed_model", return_value=(rows, ING, False)), \
                mock.patch.object(spf_philly, "spf_prob", return_value=({"2026Q4": {"1": 11.5, "5": 21.8}}, ING, False)), \
                mock.patch.object(recession, "market", return_value=None):
            r = ecfc.recession_prob(ecfc.resolve("USA"))
        self.assertEqual((r["value"], r["kind"], r["horizon"], r["as_of"]), (12.42, "model", "2027-10", "2026-10"))
        self.assertEqual(r["alternatives"][0]["value"], 21.8)
        self.assertEqual(r["alternatives"][0]["horizon"], "2027Q4")

    def test_euro_area(self):
        pts = {"RGDP": {"2027": {"2026Q4": 1.2}}}
        bins = {"round": "2026Q4", "bins": {"TN1_0": 0.7, "FN1_0TN0_6": 0.81, "FN0_5TN0_1": 2.54, "F0_0T0_4": 7.58}}
        with mock.patch.object(ecb_spf, "spf_points", return_value=(pts, ING, False)), \
                mock.patch.object(ecb_spf, "spf_bins", return_value=(bins, ING, False)) as sb:
            r = ecfc.recession_prob(ecfc.resolve("EMU"))
        sb.assert_called_with("RGDP", "2027")
        self.assertEqual((r["value"], r["kind"], r["horizon"]), (4.05, "survey", "2027"))

    def test_market_model_and_none(self):
        mk = {"value": 11.5, "question": "Japan recession in 2026?", "close": "2027-05-01", "url": "u", "venue": "polymarket"}
        with mock.patch.object(recession, "market", return_value=mk):
            r = ecfc.recession_prob(ecfc.resolve("JPN"))
        self.assertEqual((r["value"], r["kind"], r["source"], r["horizon"], r["close"]), (11.5, "market", "Polymarket", "2026", "2027-05-01"))
        obs = {"IRLTLT01DEM156N": [("2026-09-01", 2.9), ("2026-10-01", 3.0)], "IR3TIB01DEM156N": [("2026-09-01", 2.1), ("2026-10-01", 2.0)]}
        with mock.patch.object(recession, "market", return_value=None), \
                mock.patch.object(ecfc, "mei_rates", return_value=(obs, ING, False, list(obs))), \
                mock.patch.object(ecfc, "date", wraps=date) as d:
            d.today.return_value = TODAY
            r = ecfc.recession_prob(ecfc.resolve("DEU"))
        self.assertEqual((r["kind"], r["horizon"], r["spread"]), ("model", "2027-10", 1.0))
        self.assertAlmostEqual(r["value"], round(recession.probit(1.0), 2))
        self.assertIn("NY Fed", r["definition"][1])
        with mock.patch.object(recession, "market", return_value=None), \
                mock.patch.object(ecfc, "mei_rates", return_value=({}, None, False, [])):
            r = ecfc.recession_prob(ecfc.resolve("BRA"))
        self.assertIsNone(r["value"])
        self.assertTrue(r["why"][1])

    def test_model_ignores_an_old_spread(self):
        # Russia-shaped: the 10y MEI copy on FRED stops in 2018-06, the 3m one in 2022-02 → no "current" probability
        obs = {"IRLTLT01RUM156N": [(f"2018-0{m}-01", 7.5) for m in range(1, 7)],
               "IR3TIB01RUM156N": [(f"{y}-0{m}-01", 7.0) for y in (2018, 2019, 2020, 2021) for m in range(1, 10)] + [("2022-02-01", 9.0)]}
        with mock.patch.object(recession, "market", return_value=None), \
                mock.patch.object(ecfc, "mei_rates", return_value=(obs, ING, False, list(obs))), \
                mock.patch.object(ecfc, "date", wraps=date) as d:
            d.today.return_value = TODAY
            r = ecfc.recession_prob(ecfc.resolve("RUS"))
        self.assertIsNone(r["value"])
        self.assertEqual(r["as_of"], "2018-06")
        self.assertIn("2018-06", r["why"][1])


# ------------------------------------------------------------------ routes

CY = date.today().year  # the routes use today's date: their fakes and checks are relative to it
NEXT = str(CY + 1)


def _fake_providers():
    def imf(c):
        b = ecfc.new_box("imf", "IMF World Economic Outlook", "official", "2026-10", "World Economic Outlook (October 2026)")
        b["ingested_at"] = ING
        for y in range(CY - 10, CY + 6):
            ecfc.put(b, "A", "gdp", str(y), "avg", 1.0)
            ecfc.put(b, "A", "cpi", str(y), "avg", 2.0)
        return b

    def spf(c):
        if c["iso3"] != "USA":
            return None
        b = ecfc.new_box("spf", "Philadelphia Fed SPF 2026 Q4 (median)", "private", "2026-11-15", "2026 Q4")
        b["ingested_at"] = ING
        ecfc.put(b, "A", "gdp", NEXT, "avg", 2.0)
        ecfc.put(b, "A", "cpi", NEXT, "q4q4", 2.6)
        ecfc.put(b, "Q", "gdp", ecfc.qshift(ecfc.qkey(date.today()), 1), "saar", 1.8)
        return b
    return {"imf": imf, "spf": spf}


class RoutesTest(Offline):
    def setUp(self):
        super().setUp()
        for p in (mock.patch.dict(ecfc.PROVIDERS, _fake_providers(), clear=True),
                  mock.patch.object(ecfc, "recession_prob", return_value={"value": 12.4, "kind": "model", "horizon": "2027-10", "source": "NY Fed yield-curve model",
                                                                         "definition": ["x", "x"]})):
            p.start()
            self.addCleanup(p.stop)

    def test_grid(self):
        r = ecfc.h_ecfc({"country": "USA"})
        for k in ("country", "freq", "kind", "contributor", "contributors", "columns", "sections", "recession", "notes", "sources",
                  "ingested_at", "stale", "omitted_rows", "source"):
            self.assertIn(k, r)
        self.assertEqual(r["country"], {"iso3": "USA", "iso2": "US", "name": ["Estados Unidos", "United States"]})
        self.assertEqual([x["id"] for x in r["contributors"]], ["imf", "spf"])
        self.assertTrue(r["source"].startswith("Calculado pelo PersonalBB"))
        gdp = r["sections"][0]["rows"][0]
        cell = gdp["cells"][[c["key"] for c in r["columns"]].index(NEXT)]
        self.assertEqual((cell["n"], cell["contributors"]), (2, {"imf": 1.0, "spf": 2.0}))
        self.assertEqual(cell["value"], 1.5)
        cpi = r["sections"][1]["rows"][0]
        cell = cpi["cells"][[c["key"] for c in r["columns"]].index(NEXT)]
        self.assertEqual(cell["excluded"]["spf"]["why"], "basis:q4q4")
        self.assertEqual(json.loads(json.dumps(r)), r)  # JSON-ready

    def test_kind_contributor_freq(self):
        r = ecfc.h_ecfc({"country": "USA", "kind": "private"})
        cell = r["sections"][0]["rows"][0]["cells"][[c["key"] for c in r["columns"]].index(NEXT)]
        self.assertEqual(cell["contributors"], {"spf": 2.0})
        r = ecfc.h_ecfc({"country": "USA", "contributor": "imf"})
        self.assertEqual(r["contributor"], "imf")
        with self.assertRaises(LookupError):
            ecfc.h_ecfc({"country": "JPN", "contributor": "spf"})
        q = ecfc.h_ecfc({"country": "USA", "freq": "Q"})
        self.assertEqual(q["sections"][0]["rows"][0]["label"], ["PIB real (t/t % anualizado)", "Real GDP (QoQ% SAAR)"])
        for bad in ({"freq": "M"}, {"kind": "mixed"}, {"contributor": "acme"}, {"country": "Atlantis"}):
            with self.assertRaises(ValueError):
                ecfc.h_ecfc({"country": "USA", **bad})

    def test_failed_contributor_is_not_no_coverage(self):
        def boom(c):
            raise SourceError("OECD", "HTTP 429")
        with mock.patch.dict(ecfc.PROVIDERS, {"oecd": boom}):
            with self.assertRaises(SourceError) as cm:
                ecfc.h_ecfc({"country": "JPN", "contributor": "oecd"})
        self.assertIn("429", str(cm.exception))
        self.assertNotIsInstance(cm.exception, LookupError)

    def test_evolution_keeps_the_rows_definition(self):
        lv = {"RGDP": {"2026Q4": {"A": 24300.0, "B": 24800.0}}, "CPI": {"2026Q4": {"A": 3.1, "B": 2.6}},
              "UNEMP": {"2026Q4": {"A": 4.25, "B": 4.3}}}
        liv = {"CPI": {"2026-12-15": {"BY": 300.0, "ZY": 309.0, "1Y": 316.0}}}
        with mock.patch.object(spf_philly, "spf_levels", return_value=(lv, ING, False)), \
                mock.patch.object(spf_philly, "livingston", return_value=(liv, ING, False)):
            left = {}
            out = ecfc.evolution(ecfc.resolve("USA"), "cpi", ["2026", "2027"], {}, left)
            self.assertNotIn("spf", out)  # SPF CPI is Q4/Q4, the row is the annual average
            self.assertEqual(left, {"spf": "basis:q4q4"})
            self.assertTrue(out["liv"]["2026"])
            out = ecfc.evolution(ecfc.resolve("USA"), "unemp", ["2026", "2027"], {})
            self.assertEqual(out["spf"]["2026"], [("2026-11-15", 4.25)])
            r = ecfc.h_history({"country": "USA", "row": "cpi"})
        self.assertNotIn("spf", {f["id"] for f in r["forecasts"]})
        self.assertEqual(r["left_out"], {"spf": "basis:q4q4"})
        self.assertTrue(any("left out of the chart" in n[1] and "Q4 over Q4" in n[1] for n in r["notes"]))
        # one contributor: the grid shows its own value with a definition note, so the chart keeps its path
        rnd = f"{CY}Q4"
        lv = {"RGDP": {rnd: {"A": 24300.0, "B": 24800.0}}, "CPI": {rnd: {"A": 3.1, "B": 2.6}}}
        with mock.patch.object(spf_philly, "spf_levels", return_value=(lv, ING, False)), \
                mock.patch.object(spf_philly, "livingston", return_value=(liv, ING, False)):
            one = ecfc.h_history({"country": "USA", "row": "cpi", "contributor": "spf"})
        day = spf_philly.round_date(rnd)
        self.assertEqual({(f["id"], f["target"]): f["points"] for f in one["forecasts"]},
                         {("spf", str(CY)): [{"date": day, "value": 3.1}], ("spf", NEXT): [{"date": day, "value": 2.6}]})
        self.assertEqual(one["left_out"], {})
        self.assertIn(["Philadelphia Fed SPF (median): outra definição: 4º tri sobre 4º tri",
                       "Philadelphia Fed SPF (median): another definition: Q4 over Q4"], one["notes"])
        with mock.patch.object(ecfc, "_focus_hist", return_value=[["2026-11-27", 83.6]]):
            left = {}
            out = ecfc.evolution(ecfc.resolve("BRA"), "debt", ["2026"], {}, left)
            self.assertEqual((out, left), ({}, {"focus": "dbgg"}))  # BCB concept, not the IMF's
            left, other = {}, {}
            out = ecfc.evolution(ecfc.resolve("BRA"), "unemp", ["2026"], {}, left, "focus", other)
            self.assertEqual((set(out), left, other), ({"focus"}, {"top5": "basis:q4"}, {"focus": "basis:q4"}))
            left = {}
            out = ecfc.evolution(ecfc.resolve("BRA"), "unemp", ["2026"], {}, left)
            self.assertEqual(left, {"focus": "basis:q4", "top5": "basis:q4"})
            self.assertIn("focus", ecfc.evolution(ecfc.resolve("BRA"), "gdp", ["2026"], {}))

    def test_no_source(self):
        with mock.patch.dict(ecfc.PROVIDERS, {"imf": lambda c: None}, clear=True):
            with self.assertRaises(SourceError):
                ecfc.h_ecfc({"country": "USA"})

    def test_vintages_kept_once(self):
        ecfc.h_ecfc({"country": "USA"})
        snaps = ecfc.stored_vintages("imf", "USA")
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]["values"]["gdp"][NEXT], 1.0)
        ecfc.h_ecfc({"country": "USA"})
        self.assertEqual(len(ecfc.stored_vintages("imf", "USA")), 1)

    def test_history(self):
        with mock.patch.object(ecfc, "evolution", return_value={"spf": {"2027": [("2026-08-15", 1.9), ("2026-11-15", 2.0)]}, "imf": {"2027": []}}):
            r = ecfc.h_history({"country": "USA", "row": "gdp"})
        self.assertEqual(r["row"], "gdp")
        self.assertTrue(r["actual"])
        self.assertEqual(r["actual"][-1]["source"], "imf")
        self.assertEqual(r["forecasts"], [{"id": "spf", "name": "Philadelphia Fed SPF (median)", "kind": "private", "target": "2027",
                                           "points": [{"date": "2026-08-15", "value": 1.9}, {"date": "2026-11-15", "value": 2.0}]}])
        with self.assertRaises(ValueError):
            ecfc.h_history({"country": "USA", "row": "nope"})

    def test_countries(self):
        weo = ({"USA": {}, "JPN": {}, "EURO": {}, "WEOWORLD": {}, "ADVEC": {}}, ING, False)
        cov = ({"edition": "Economic Outlook 119", "number": 119, "version": "1.5", "areas": ["USA", "JPN", "EA17", "OECD"]}, ING, False)
        am = ({"built": "2026-11-27", "countries": {"JPN": {}, "EA21": {}, "ROM": {}, "EU27": {}}}, ING, False)
        with mock.patch.object(ecfc, "_weo", return_value=weo), mock.patch.object(oecd_eo, "coverage", return_value=cov), \
                mock.patch.object(ameco, "load", return_value=am), mock.patch.object(ecfc.ecst, "countries", return_value={}):
            r = ecfc.h_countries({})
        by = {c["iso3"]: c for c in r["countries"]}
        self.assertEqual(r["countries"][0]["iso3"], "EMU")  # groups first
        self.assertEqual(by["EMU"]["contributors"], ["imf", "oecd", "ec", "ecb", "ecbspf"])
        self.assertEqual(by["USA"]["contributors"], ["imf", "oecd", "fed", "spf", "liv"])
        self.assertEqual((by["USA"]["official"], by["USA"]["private"]), (3, 2))
        self.assertEqual(by["BRA"]["contributors"], ["focus", "top5"])
        self.assertEqual(by["ROU"]["contributors"], ["ec"])
        self.assertTrue(by["JPN"]["quarterly"])
        self.assertNotIn("ADVEC", by)
        self.assertEqual(set(r["contributors"]), set(ecfc.CONTRIBUTORS))

    def test_fixtures_mode(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            r = ecfc.h_ecfc({"country": "BRA"})
            self.assertTrue(r["fixture"])
            self.assertTrue(r["sections"])
            h = ecfc.h_history({"country": "BRA", "row": "cpi"})
            self.assertTrue(h["fixture"])
            c = ecfc.h_countries({})
            self.assertTrue(any(x["iso3"] == "BRA" for x in c["countries"]))

    def test_routes_registered(self):
        import re as _re
        pats = [p for p, _ in ecfc.ROUTES_GET]
        for path in ("/api/econ/ecfc", "/api/econ/ecfc/countries", "/api/econ/ecfc/history"):
            self.assertEqual(sum(bool(_re.match(p, path)) for p in pats), 1, path)
        for _, h in ecfc.ROUTES_GET:
            self.assertIn("q:", h.__doc__)


if __name__ == "__main__":
    unittest.main()
