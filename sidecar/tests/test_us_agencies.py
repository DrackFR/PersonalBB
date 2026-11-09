"""US agency series (sources/bls, bea, eia, fiscaldata, cftc): payload parsing, period → date mapping, missing-key
errors, trimming and catalogue search — offline, on snippets of real responses recorded in Nov 2026."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
import urllib.parse
from datetime import date
from unittest import mock

from personalbb_worker import config, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import bea, bls, cftc, eia, fiscaldata

Y = date.today().year


def no_keys(case: unittest.TestCase) -> None:
    """Start every test without keys (a key saved in this computer's Credential Manager must not leak in); tests that
    need one patch it on top, and clear the series cache."""
    for name in ("BLS_API_KEY", "BEA_API_KEY", "EIA_API_KEY"):
        p = mock.patch.object(config, name, "", create=True)
        p.start()
        case.addCleanup(p.stop)
    clear_cache()


def clear_cache():
    conn = store.db()
    conn.execute("DELETE FROM kv WHERE k LIKE 'bls:%' OR k LIKE 'bea:%' OR k LIKE 'eia:%' OR k LIKE 'fiscal:%' OR k LIKE 'cftc:%'")
    conn.commit()


def query(url: str) -> dict:
    return {k: v[0] if len(v) == 1 else v for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).items()}


# ------------------------------------------------------------------ BLS

def bls_payload(rows, sid="CUUR0000SA0", message=(), status="REQUEST_SUCCEEDED", catalog=None):
    s = {"seriesID": sid, "data": rows}
    if catalog:
        s["catalog"] = catalog
    return {"status": status, "responseTime": 16, "message": list(message), "Results": {"series": [s]}}


def bls_row(year, period, value, name="x"):
    return {"year": str(year), "period": period, "periodName": name, "value": value, "footnotes": [{}]}


# api.bls.gov v2, CUUR0000SA0 (newest first), with the Oct 2025 shutdown gap ("-") and a quarterly ECI series.
CPI_ROWS = [bls_row(Y, "M09", "336.940"), bls_row(Y, "M08", "334.980"), bls_row(Y - 1, "M11", "324.122"),
            {"year": str(Y - 1), "period": "M10", "periodName": "October", "value": "-",
             "footnotes": [{"code": "X", "text": "Data unavailable due to the 2025 lapse in appropriations"}]},
            bls_row(Y - 1, "M09", "324.800"), bls_row(Y - 3, "M13", "304.702", "Annual"), bls_row(Y - 3, "M01", "299.170")]
ECI_ROWS = [bls_row(Y, "Q03", "3.4"), bls_row(Y, "Q02", "3.4"), bls_row(Y - 1, "Q05", "3.5"), bls_row(Y - 1, "Q04", "3.4")]


class BlsTest(unittest.TestCase):
    def setUp(self):
        no_keys(self)

    def test_period_mapping(self):
        self.assertEqual(bls.period_date("2024", "M01"), ("2024-01-01", "M"))
        self.assertEqual(bls.period_date("2024", "M13"), ("2024-12-31", "avg"))
        self.assertEqual(bls.period_date("2024", "Q03"), ("2024-07-01", "Q"))
        self.assertEqual(bls.period_date("2024", "Q05"), ("2024-12-31", "avg"))
        self.assertEqual(bls.period_date("2024", "S01"), ("2024-01-01", "S"))
        self.assertEqual(bls.period_date("2024", "S02"), ("2024-07-01", "S"))
        self.assertEqual(bls.period_date("2024", "S03"), ("2024-12-31", "avg"))
        self.assertEqual(bls.period_date("2024", "A01"), ("2024-12-31", "A"))
        self.assertIsNone(bls.period_date("2024", "M14"))
        self.assertIsNone(bls.period_date("2024", "XX"))

    def test_parse_drops_annual_averages_and_keeps_gaps(self):
        freq, obs = bls.parse(CPI_ROWS)
        self.assertEqual(freq, "M")
        self.assertEqual([o["date"] for o in obs], sorted(o["date"] for o in obs))
        self.assertNotIn(f"{Y - 3}-12-31", [o["date"] for o in obs])
        self.assertIsNone(next(o for o in obs if o["date"] == f"{Y - 1}-10-01")["value"])
        self.assertEqual(obs[-1], {"date": f"{Y}-09-01", "value": 336.94})
        freq, obs = bls.parse(ECI_ROWS)
        self.assertEqual((freq, [o["date"] for o in obs]), ("Q", [f"{Y - 1}-10-01", f"{Y}-04-01", f"{Y}-07-01"]))
        # A series with only annual averages becomes an annual series.
        freq, obs = bls.parse([bls_row(2023, "M13", "1.5"), bls_row(2024, "M13", "2.5")])
        self.assertEqual((freq, obs[-1]), ("A", {"date": "2024-12-31", "value": 2.5}))
        # Semiannual series: Jan/Jul, reported as "Q".
        freq, obs = bls.parse([bls_row(2024, "S02", "10"), bls_row(2024, "S01", "9"), bls_row(2024, "S03", "9.5")])
        self.assertEqual((freq, [o["date"] for o in obs]), ("Q", ["2024-01-01", "2024-07-01"]))

    def test_series_keyless_contract_and_trim(self):
        calls = []

        def fake(url, body, source, **kw):
            calls.append(body)
            return bls_payload(CPI_ROWS)

        with mock.patch.object(bls, "post_json", fake):
            s = bls.series("CUUR0000SA0", 2)
        self.assertEqual(set(s), {"id", "label", "unit", "freq", "obs", "source", "url", "ingested_at", "stale", "error"})
        self.assertEqual((s["id"], s["freq"], s["unit"], s["source"]), ("BLS:CUUR0000SA0", "M", "1982-84=100", "BLS"))
        self.assertTrue(s["label"].startswith("CPI-U"))
        self.assertEqual(s["url"], "https://data.bls.gov/timeseries/CUUR0000SA0")
        self.assertFalse(s["stale"])
        self.assertIsNone(s["error"])
        self.assertTrue(all(o["date"] >= f"{Y - 3}" for o in s["obs"]))
        self.assertNotIn(f"{Y - 3}-01-01", [o["date"] for o in s["obs"]])  # older than 2 years: trimmed
        self.assertEqual(calls, [{"seriesid": ["CUUR0000SA0"], "startyear": str(Y - 9), "endyear": str(Y)}])

    def test_long_windows_are_chunked_and_key_adds_catalog(self):
        calls = []

        def fake(url, body, source, **kw):
            calls.append(body)
            return bls_payload(CPI_ROWS if len(calls) == 1 else [bls_row(Y - 15, "M06", "250.0")],
                               catalog={"series_title": "All items in U.S. city average"})

        with mock.patch.object(bls, "post_json", fake):
            bls.series("CUUR0000SA0", 15)
        self.assertEqual([(c["startyear"], c["endyear"]) for c in calls], [(str(Y - 9), str(Y)), (str(Y - 19), str(Y - 10))])
        calls.clear()
        with mock.patch.object(config, "BLS_API_KEY", "secret-bls", create=True), mock.patch.object(bls, "post_json", fake):
            s = bls.series("CUUR0000SA0", 15)
            s2 = bls.series("CUUR0000SA1", 5)
        self.assertEqual(calls[0]["registrationkey"], "secret-bls")
        self.assertTrue(calls[0]["catalog"])
        self.assertEqual((calls[0]["startyear"], calls[0]["endyear"]), (str(Y - 19), str(Y)))
        self.assertTrue(s["label"].startswith("CPI-U"))  # curated name wins
        self.assertEqual(s2["label"], "All items in U.S. city average")  # catalogue title for the rest

    def test_errors(self):
        bad = bls_payload([], sid="BOGUS123", message=["Invalid Series for Series BOGUS123"])
        with mock.patch.object(bls, "post_json", return_value=bad), self.assertRaises(LookupError):
            bls.series("BOGUS123", 5)
        limit = {"status": "REQUEST_NOT_PROCESSED", "message": ["Request could not be serviced, as the daily threshold "
                                                                "for total number of requests allocated to the user has been reached."], "Results": {}}
        with mock.patch.object(bls, "post_json", return_value=limit), self.assertRaises(SourceError) as cm:
            bls.series("CUSR0000SA0", 5)
        self.assertIn("limite diário", str(cm.exception))
        badkey = {"status": "REQUEST_NOT_PROCESSED", "message": ["The key provided by the User is invalid."], "Results": {}}
        with mock.patch.object(config, "BLS_API_KEY", "secret-bls", create=True), \
                mock.patch.object(bls, "post_json", return_value=badkey), self.assertRaises(SourceError) as cm:
            bls.series("CUSR0000SA0", 5)
        self.assertNotIn("secret-bls", str(cm.exception))

    def test_search_and_test(self):
        ids = [r["id"] for r in bls.search("desemprego")]
        self.assertIn("BLS:LNS14000000", ids)
        self.assertEqual(set(bls.search("payroll")[0]), {"id", "code", "name", "source", "freq", "unit", "updated", "active"})
        self.assertEqual(bls.search("zzzz"), [])
        self.assertEqual(bls.search("  "), [])
        with mock.patch.object(bls, "post_json", return_value=bls_payload(CPI_ROWS)):
            self.assertIn("CPI-U 336.94", bls.test())

    def test_examples_and_ids(self):
        for ex in bls.EXAMPLES + bea.EXAMPLES + eia.EXAMPLES + fiscaldata.EXAMPLES + cftc.EXAMPLES:
            self.assertRegex(ex[0], r"^[A-Z]+:[A-Z0-9_.\-]+$")
            self.assertEqual(len(ex), 3)
        for mod in (bls, bea, eia, fiscaldata, cftc):
            self.assertEqual(mod.PREFIX, mod.EXAMPLES[0][0].split(":")[0])
            self.assertEqual(mod.KEY_REQUIRED, mod in (bea, eia))
            if mod.KEY:
                self.assertIn(mod.KEY, config.SECRET_NAMES)
        for alias in eia.ALIASES:  # CALC-safe
            self.assertRegex(alias, r"^[A-Z0-9_.]+$")


# ------------------------------------------------------------------ BEA

def bea_row(tp, value, line="1", code="A191RL", desc="Gross domestic product", unit="Percent change, annual rate", mult="0",
            table="T10101"):
    return {"TableName": table, "SeriesCode": code, "LineNumber": line, "LineDescription": desc, "TimePeriod": tp,
            "METRIC_NAME": "Fisher Quantity Index", "CL_UNIT": unit, "UNIT_MULT": mult, "DataValue": value, "NoteRef": table}


T10101 = {"BEAAPI": {"Request": {"RequestParam": [{"ParameterName": "USERID", "ParameterValue": "secret-bea"}]},
                     "Results": {"Statistic": "NIPA Table", "UTCProductionTime": "2026-10-30T12:31:05.123",
                                 "Data": [bea_row(f"{Y}Q2", "3.8"), bea_row(f"{Y}Q3", "2.9"), bea_row(f"{Y - 1}Q4", "2.4"),
                                          bea_row(f"{Y}Q3", "1.2", line="2", code="DPCERL", desc="Personal consumption expenditures"),
                                          bea_row(f"{Y - 9}Q1", "(NA)")]}}}
T20600 = {"BEAAPI": {"Results": {"Data": [
    bea_row(f"{Y}M08", "26,312,404", code="A065RC", desc="Personal income", unit="Level", mult="6", table="T20600"),
    bea_row(f"{Y}M07", "26,201,117", code="A065RC", desc="Personal income", unit="Level", mult="6", table="T20600"),
    bea_row(f"{Y}M08", "4.6", line="34", code="A072RC", desc="Personal saving as a percentage of disposable personal income",
            unit="Percent", table="T20600")]}}}


class BeaTest(unittest.TestCase):
    def setUp(self):
        no_keys(self)

    def test_code_and_periods(self):
        self.assertEqual(bea.parse_code("NIPA.T10101.A191RL.Q"), ("NIPA", "T10101", "A191RL", "Q"))
        self.assertEqual(bea.parse_code("nipa.t20804.dpccrg"), ("NIPA", "T20804", "DPCCRG", "M"))
        self.assertEqual(bea.parse_code("NIPA.T10101.1"), ("NIPA", "T10101", "1", "Q"))
        self.assertEqual(bea.parse_code("NIUNDERLYINGDETAIL.U20405.1.A")[0], "NIUnderlyingDetail")
        for bad in ("ITA.T1.1", "NIPA.T10101", "NIPA.T10101.1.W", "GDP"):
            with self.assertRaises(LookupError):
                bea.parse_code(bad)
        self.assertEqual(bea.period_date("2024Q3"), "2024-07-01")
        self.assertEqual(bea.period_date("2024M07"), "2024-07-01")
        self.assertEqual(bea.period_date("2024"), "2024-12-31")
        self.assertIsNone(bea.period_date("2024Q5"))

    def test_parse_by_line_and_series_code(self):
        rows = T10101["BEAAPI"]["Results"]["Data"]
        first, obs = bea.parse(rows, "A191RL")
        self.assertEqual(first["LineNumber"], "1")
        self.assertEqual(obs[-1], {"date": f"{Y}-07-01", "value": 2.9})
        self.assertIsNone(obs[0]["value"])  # (NA)
        _, obs2 = bea.parse(rows, "2")
        self.assertEqual(obs2, [{"date": f"{Y}-07-01", "value": 1.2}])
        _, obs3 = bea.parse(T20600["BEAAPI"]["Results"]["Data"], "A065RC")
        self.assertEqual(obs3[-1]["value"], 26312404.0)

    def test_missing_key(self):
        with self.assertRaises(SourceError) as cm:
            bea.series("NIPA.T10101.A191RL.Q", 5)
        self.assertEqual(str(cm.exception), "BEA: sem chave — cadastre BEA_API_KEY em SOURCES")
        with self.assertRaises(SourceError):
            bea.test()

    def test_series_with_key(self):
        urls = []

        def fake(url, source, **kw):
            urls.append(url)
            return T20600 if "T20600" in url else T10101

        with mock.patch.object(config, "BEA_API_KEY", "secret-bea", create=True), mock.patch.object(bea, "get_json", fake):
            s = bea.series("NIPA.T10101.A191RL.Q", 3)
            inc = bea.series("NIPA.T20600.A065RC.M", 3)
            raw = bea.series("NIPA.T20600.34", 3)
        q = query(urls[0])
        self.assertEqual((q["method"], q["DataSetName"], q["TableName"], q["Frequency"]), ("GetData", "NIPA", "T10101", "Q"))
        self.assertEqual(q["Year"].split(",")[0], str(Y - 3))
        self.assertEqual((s["id"], s["freq"], s["unit"]), ("BEA:NIPA.T10101.A191RL.Q", "Q", "% a.a."))
        self.assertEqual(s["obs"][-1], {"date": f"{Y}-07-01", "value": 2.9})
        self.assertNotIn(f"{Y - 9}-01-01", [o["date"] for o in s["obs"]])  # trimmed
        self.assertEqual((inc["freq"], inc["unit"]), ("M", "US$ mi a.a."))
        self.assertEqual((raw["label"], raw["unit"]), ("Personal saving as a percentage of disposable personal income — T20600", "Percent"))

    def test_api_errors_never_echo_the_key(self):
        bad_key = {"BEAAPI": {"Request": {"RequestParam": [{"ParameterName": "USERID", "ParameterValue": "secret-bea"}]},
                              "Error": {"APIErrorCode": "3", "APIErrorDescription": "The UserID provided is not valid."}}}
        bad_table = {"BEAAPI": {"Results": {"Error": {"APIErrorCode": "1", "APIErrorDescription":
                                                      "Error retrieving NIPA data: invalid TableName T99999."}}}}
        with mock.patch.object(config, "BEA_API_KEY", "secret-bea", create=True):
            with mock.patch.object(bea, "get_json", return_value=bad_key), self.assertRaises(SourceError) as cm:
                bea.series("NIPA.T10101.1.Q", 5)
            self.assertNotIn("secret-bea", str(cm.exception))
            with mock.patch.object(bea, "get_json", return_value=bad_table), self.assertRaises(LookupError):
                bea.series("NIPA.T99999.1.Q", 5)
            with mock.patch.object(bea, "get_json", return_value=T10101), self.assertRaises(LookupError):
                bea.series("NIPA.T10101.ZZZ.Q", 5)

    def test_search(self):
        self.assertIn("BEA:NIPA.T20600.A072RC.M", [r["id"] for r in bea.search("poupança")])
        tables = {"BEAAPI": {"Results": {"ParamValue": [
            {"TableName": "T20100", "Description": "Table 2.1. Personal Income and Its Disposition (A) (Q)"},
            {"TableName": "T20600", "Description": "Table 2.6. Personal Income and Its Disposition, Monthly (M)"}]}}}
        with mock.patch.object(config, "BEA_API_KEY", "secret-bea", create=True), mock.patch.object(bea, "get_json", return_value=tables):
            ids = [r["id"] for r in bea.search("personal income")]
        self.assertIn("BEA:NIPA.T20600.A065RC.M", ids)
        self.assertIn("BEA:NIPA.T20100.1.Q", ids)
        self.assertIn("BEA:NIPA.T20600.1.M", ids)
        with mock.patch.object(config, "BEA_API_KEY", "secret-bea", create=True), mock.patch.object(bea, "get_json", return_value=T10101):
            self.assertEqual(bea.test(), f"PIB real {Y}T3: 2.9% a.a.")


# ------------------------------------------------------------------ EIA

def wti_row(period, value):
    return {"period": period, "duoarea": "YCUOK", "area-name": "NA", "product": "EPCWTI", "product-name": "WTI Crude Oil",
            "process": "PF4", "process-name": "Spot Price FOB", "series": "RWTC",
            "series-description": "Cushing, OK WTI Spot Price FOB (Dollars per Barrel)", "value": value, "units": "$/BBL"}


WTI = {"response": {"total": "10286", "dateFormat": "YYYY-MM-DD", "frequency": "daily",
                    "data": [wti_row(f"{Y}-11-03", "99.64"), wti_row(f"{Y}-11-02", "100.06"), wti_row(f"{Y - 8}-01-02", "60.37")]},
       "request": {"command": "/v2/petroleum/pri/spt/data/"}, "apiVersion": "2.1.14"}
ELEC = {"response": {"frequency": "monthly", "data": [
    {"period": f"{Y}-08", "stateid": "US", "stateDescription": "U.S. Total", "sectorid": "ALL", "sectorName": "all sectors",
     "price": "14.12", "price-units": "cents per kilowatt-hour"},
    {"period": f"{Y}-07", "stateid": "US", "stateDescription": "U.S. Total", "sectorid": "ALL", "sectorName": "all sectors",
     "price": "13.98", "price-units": "cents per kilowatt-hour"}]}}


class EiaTest(unittest.TestCase):
    def setUp(self):
        no_keys(self)

    def test_periods(self):
        self.assertEqual(eia.period_date("2024-01-05", "W"), "2024-01-05")
        self.assertEqual(eia.period_date("2024-07", "M"), "2024-07-01")
        self.assertEqual(eia.period_date("2024-Q3", "Q"), "2024-07-01")
        self.assertEqual(eia.period_date("2024", "A"), "2024-12-31")
        self.assertIsNone(eia.period_date("July 2024", "M"))

    def test_missing_key_and_bad_codes(self):
        with self.assertRaises(SourceError) as cm:
            eia.series("WTI", 5)
        self.assertEqual(str(cm.exception), "EIA: sem chave — cadastre EIA_API_KEY em SOURCES")
        with self.assertRaises(LookupError):
            eia.series("FOO", 5)  # neither an alias nor an APIv1 id

    def test_alias_series(self):
        urls = []

        def fake(url, source, **kw):
            urls.append(url)
            return ELEC if "electricity" in url else WTI

        with mock.patch.object(config, "EIA_API_KEY", "secret-eia", create=True), mock.patch.object(eia, "get_json", fake):
            s = eia.series("WTI", 5)
            e = eia.series("ELECPRICE", 5)
        q = query(urls[0])
        self.assertTrue(urls[0].startswith("https://api.eia.gov/v2/petroleum/pri/spt/data/?"))
        self.assertEqual((q["frequency"], q["data[0]"], q["facets[series][]"], q["sort[0][direction]"]), ("daily", "value", "RWTC", "desc"))
        self.assertTrue(q["start"].startswith(str(Y - 5)))
        self.assertEqual((s["id"], s["freq"], s["unit"]), ("EIA:WTI", "D", "US$/barril"))
        self.assertEqual(s["obs"], [{"date": f"{Y}-11-02", "value": 100.06}, {"date": f"{Y}-11-03", "value": 99.64}])  # trimmed, ascending
        self.assertIn("RWTC", s["url"])
        q = query(urls[1])
        self.assertEqual((q["data[0]"], q["facets[stateid][]"], q["facets[sectorid][]"], q["frequency"]), ("price", "US", "ALL", "monthly"))
        self.assertEqual((e["freq"], e["obs"][-1]), ("M", {"date": f"{Y}-08-01", "value": 14.12}))

    def test_v1_series_and_errors(self):
        with mock.patch.object(config, "EIA_API_KEY", "secret-eia", create=True):
            with mock.patch.object(eia, "get_json", return_value=WTI) as g:
                s = eia.series("PET.RWTC.D", 5)
            self.assertIn("/v2/seriesid/PET.RWTC.D?", g.call_args[0][0])
            self.assertEqual((s["label"], s["unit"], s["freq"]), ("Cushing, OK WTI Spot Price FOB (Dollars per Barrel)", "$/BBL", "D"))
            self.assertIn("s=RWTC&f=D", s["url"])
            with mock.patch.object(eia, "get_json", side_effect=SourceError("EIA", "HTTP 404", 404)), self.assertRaises(LookupError):
                eia.series("PET.BOGUS.D", 5)
            with mock.patch.object(eia, "get_json", side_effect=SourceError("EIA", "HTTP 403", 403)), self.assertRaises(SourceError) as cm:
                eia.series("PET.OTHER.D", 5)
            self.assertNotIn("secret-eia", str(cm.exception))
            with mock.patch.object(eia, "get_json", return_value={"response": {"data": []}}), self.assertRaises(LookupError):
                eia.series("BRENT", 5)
            with mock.patch.object(eia, "get_json", return_value=WTI):
                self.assertEqual(eia.test(), f"WTI US$ 99.64/barril em {Y}-11-03")

    def test_search(self):
        self.assertIn("EIA:GASOLINE", [r["id"] for r in eia.search("gasolina")])
        self.assertEqual([r["id"] for r in eia.search("henry hub")], ["EIA:HENRYHUB"])
        self.assertEqual(eia.search("zzzz"), [])


# ------------------------------------------------------------------ FiscalData

def page(rows, pages=1):
    return {"data": rows, "meta": {"count": len(rows), "total-count": len(rows), "total-pages": pages}, "links": {}}


DEBT_ROWS = [{"record_date": f"{Y}-11-04", "tot_pub_debt_out_amt": "40550230047609.15"},
             {"record_date": f"{Y}-11-05", "tot_pub_debt_out_amt": "40556120784983.65"},
             {"record_date": f"{Y - 9}-11-05", "tot_pub_debt_out_amt": "20000000000000.00"}]
TGA_ROWS = [  # the three DTS layouts
    {"record_date": "2020-06-30", "account_type": "Federal Reserve Account", "close_today_bal": "1722032", "open_today_bal": "1644690"},
    {"record_date": "2020-06-30", "account_type": "Supplementary Financing Program Account", "close_today_bal": "0", "open_today_bal": "0"},
    {"record_date": "2021-12-30", "account_type": "Treasury General Account (TGA)", "close_today_bal": "284174", "open_today_bal": "283995"},
    {"record_date": "2026-11-05", "account_type": "Treasury General Account (TGA) Opening Balance", "close_today_bal": "null", "open_today_bal": "936248"},
    {"record_date": "2026-11-05", "account_type": "Total TGA Deposits (Table II)", "close_today_bal": "null", "open_today_bal": "300916"},
    {"record_date": "2026-11-05", "account_type": "Treasury General Account (TGA) Closing Balance", "close_today_bal": "null", "open_today_bal": "922752"},
]
RATE_ROWS = [{"record_date": "2026-10-31", "security_desc": "Treasury Bills", "avg_interest_rate_amt": "4.014"},
             {"record_date": "2026-10-31", "security_desc": "Total Interest-bearing Debt", "avg_interest_rate_amt": "3.580"},
             {"record_date": "2026-09-30", "security_desc": "Treasury Bills", "avg_interest_rate_amt": "3.870"}]
MTS_ROWS = [  # report of Sep 2026 lists Sep 2025 (previous FY, lower line) and Sep 2026; report of Aug 2026
    {"record_date": "2026-09-30", "classification_desc": "September", "record_type_cd": "MTH", "line_code_nbr": "130",
     "current_month_dfct_sur_amt": "-171000000000.00"},
    {"record_date": "2026-09-30", "classification_desc": "September", "record_type_cd": "MTH", "line_code_nbr": "270",
     "current_month_dfct_sur_amt": "26900347102.02"},
    {"record_date": "2026-09-30", "classification_desc": "August", "record_type_cd": "MTH", "line_code_nbr": "260",
     "current_month_dfct_sur_amt": "166778812054.25"},
    {"record_date": "2026-08-31", "classification_desc": "August", "record_type_cd": "MTH", "line_code_nbr": "260",
     "current_month_dfct_sur_amt": "166000000000.00"},
]


class FiscalTest(unittest.TestCase):
    def setUp(self):
        no_keys(self)

    def test_parsers(self):
        self.assertEqual(fiscaldata.parse_debt(DEBT_ROWS[:2], "tot_pub_debt_out_amt")[-1],
                         {"date": f"{Y}-11-05", "value": 40556.12078498365})
        self.assertEqual(fiscaldata.parse_tga(TGA_ROWS), [{"date": "2020-06-30", "value": 1722.032},
                                                          {"date": "2021-12-30", "value": 284.174},
                                                          {"date": "2026-11-05", "value": 922.752}])
        self.assertEqual(fiscaldata.parse_rate(RATE_ROWS, "Treasury Bills"), [{"date": "2026-09-01", "value": 3.87},
                                                                              {"date": "2026-10-01", "value": 4.014}])
        mts = fiscaldata.parse_mts(MTS_ROWS, "current_month_dfct_sur_amt")
        self.assertEqual(mts, [{"date": "2026-08-01", "value": 166.0}, {"date": "2026-09-01", "value": 26.90034710202}])

    def test_rolling12(self):
        obs = [{"date": f"2025-{m:02d}-01", "value": 1.0} for m in range(1, 13)] + [{"date": "2026-01-01", "value": 2.0}]
        self.assertEqual(fiscaldata.rolling12(obs), [{"date": "2025-12-01", "value": 12.0}, {"date": "2026-01-01", "value": 13.0}])
        gap = obs[:5] + obs[6:]  # June missing: no complete window
        self.assertEqual(fiscaldata.rolling12(gap), [])

    def test_series_and_paging(self):
        urls = []

        def fake(url, source, **kw):
            urls.append(url)
            n = int(query(url)["page[number]"])
            return page(DEBT_ROWS[:2] if n == 1 else DEBT_ROWS[2:], pages=2)

        with mock.patch.object(fiscaldata, "get_json", fake):
            s = fiscaldata.series("DEBT", 5)
        self.assertEqual(len(urls), 2)
        q = query(urls[0])
        self.assertTrue(urls[0].startswith(f"{fiscaldata.API}/v2/accounting/od/debt_to_penny?"))
        self.assertEqual((q["fields"], q["sort"]), ("record_date,tot_pub_debt_out_amt", "record_date"))
        self.assertTrue(q["filter"].startswith(f"record_date:gte:{Y - 5}"))
        self.assertEqual((s["id"], s["freq"], s["unit"], s["source"]), ("FISCAL:DEBT", "D", "US$ bi", "FiscalData"))
        self.assertEqual([o["date"] for o in s["obs"]], [f"{Y}-11-04", f"{Y}-11-05"])  # the 9-year-old row is trimmed
        self.assertEqual(s["url"], "https://fiscaldata.treasury.gov/datasets/debt-to-the-penny/")
        with mock.patch.object(fiscaldata, "get_json", return_value=page(MTS_ROWS)) as g:
            m = fiscaldata.series("MTS_DEFICIT", 5)
        self.assertIn("record_type_cd:eq:MTH", query(g.call_args[0][0])["filter"])
        self.assertEqual(m["freq"], "M")
        with self.assertRaises(LookupError):
            fiscaldata.series("NOPE", 5)
        with mock.patch.object(fiscaldata, "get_json", return_value={"error": "Invalid filter", "message": "bad"}), \
                self.assertRaises(SourceError):
            fiscaldata.series("TGA", 5)

    def test_search_and_test(self):
        ids = [r["id"] for r in fiscaldata.search("divida")]
        self.assertIn("FISCAL:DEBT", ids)
        self.assertEqual([r["id"] for r in fiscaldata.search("tga")], ["FISCAL:TGA"])
        with mock.patch.object(fiscaldata, "get_json", return_value=page(DEBT_ROWS[1:2])):
            self.assertEqual(fiscaldata.test(), f"dívida pública total US$ 40.556 tri em {Y}-11-05")


# ------------------------------------------------------------------ CFTC

BRL_LEGACY = {  # 6dca-aqww, BRAZILIAN REAL, report of 3 Nov 2026 (subset of the 190 fields)
    "id": "261103102741F", "market_and_exchange_names": "BRAZILIAN REAL - CHICAGO MERCANTILE EXCHANGE",
    "report_date_as_yyyy_mm_dd": "2026-11-03T00:00:00.000", "contract_market_name": "BRAZILIAN REAL",
    "cftc_contract_market_code": "102741", "commodity_name": "BRAZILIAN REAL", "open_interest_all": "173606",
    "noncomm_positions_long_all": "95388", "noncomm_positions_short_all": "49355", "noncomm_postions_spread_all": "4019",
    "comm_positions_long_all": "47370", "comm_positions_short_all": "100150", "nonrept_positions_long_all": "26829",
    "nonrept_positions_short_all": "20082", "change_in_open_interest_all": "4868", "change_in_noncomm_long_all": "-211",
    "change_in_noncomm_short_all": "-13358", "change_in_noncomm_spead_all": "-4877", "pct_of_oi_noncomm_long_all": "54.9",
    "pct_of_oi_noncomm_short_all": "28.4", "pct_of_oi_noncomm_spread": "2.3", "traders_tot_all": "124",
    "traders_noncomm_long_all": "51", "traders_noncomm_short_all": "24", "traders_noncomm_spread_all": "15",
    "contract_units": "(CONTRACTS OF BRL 100,000)"}
BRL_TFF = {  # gpe5-46if, same week
    "market_and_exchange_names": "BRAZILIAN REAL - CHICAGO MERCANTILE EXCHANGE", "report_date_as_yyyy_mm_dd": "2026-11-03T00:00:00.000",
    "cftc_contract_market_code": "102741", "open_interest_all": "173606", "lev_money_positions_long": "53906",
    "lev_money_positions_short": "15293", "lev_money_positions_spread": "3517", "change_in_lev_money_long": "-7005",
    "change_in_lev_money_short": "-38018", "pct_of_oi_lev_money_long": "31.1", "traders_lev_money_long_all": "42",
    "traders_lev_money_spread": "11", "asset_mgr_positions_long": "53343", "asset_mgr_positions_short": "3464"}


def week(day, long_, short, oi="173606"):
    return {"report_date_as_yyyy_mm_dd": f"{day}T00:00:00.000", "market_and_exchange_names": "BRAZILIAN REAL - CHICAGO MERCANTILE EXCHANGE",
            "open_interest_all": oi, "noncomm_positions_long_all": long_, "noncomm_positions_short_all": short,
            "m_money_positions_long_all": long_, "m_money_positions_short_all": short}


class CftcTest(unittest.TestCase):
    def setUp(self):
        no_keys(self)

    def test_codes_and_measures(self):
        self.assertEqual(cftc.parse_code("102741"), ("102741", "NET_NONCOMM"))
        self.assertEqual(cftc.parse_code("13874a.net_lev"), ("13874A", "NET_LEV"))
        for bad in ("13874+.NET_MM", "1'; DROP", ""):
            with self.assertRaises(LookupError):
                cftc.parse_code(bad)
        self.assertEqual(cftc.parse_measure("OI")[:3], ("L", None, "oi"))
        self.assertEqual(cftc.parse_measure("NET_MM")[:3], ("D", "m_money", "net"))
        self.assertEqual(cftc.parse_measure("NET_LEV_PCT")[:3], ("T", "lev_money", "net_pct"))
        self.assertEqual(cftc.parse_measure("NONCOMM_SPREAD")[:3], ("L", "noncomm", "spread"))
        self.assertEqual(cftc.parse_measure("AM_LONG")[:3], ("T", "asset_mgr", "long"))
        for bad in ("COMM_SPREAD", "NET_FOO", "MM_MIDDLE", "LONG"):
            with self.assertRaises(LookupError):
                cftc.parse_measure(bad)

    def test_values(self):
        self.assertEqual(cftc.value(BRL_LEGACY, "L", "noncomm", "net"), 46033.0)
        self.assertEqual(cftc.value(BRL_LEGACY, "L", "noncomm", "spread"), 4019.0)
        self.assertEqual(cftc.value(BRL_LEGACY, "L", "comm", "net"), -52780.0)
        self.assertEqual(cftc.value(BRL_LEGACY, "L", None, "oi"), 173606.0)
        self.assertAlmostEqual(cftc.value(BRL_LEGACY, "L", "noncomm", "net_pct"), 26.5158, places=3)
        self.assertEqual(cftc.value(BRL_TFF, "T", "lev_money", "net"), 38613.0)
        self.assertIsNone(cftc.value({}, "L", "noncomm", "net"))

    def test_series(self):
        urls = []

        def fake(url, source, **kw):
            urls.append(url)
            return [week("2026-10-27", "95599", "62713"), week("2026-11-03", "95388", "49355"), week("2014-01-07", "1", "2")]

        with mock.patch.object(cftc, "get_json", fake):
            s = cftc.series("102741.NET_NONCOMM", 3)
            mm = cftc.series("102741.NET_MM", 3)
            d = cftc.series("102741", 3)
        q = query(urls[0])
        self.assertTrue(urls[0].startswith(f"{cftc.API}/6dca-aqww.json?"))
        self.assertIn("cftc_contract_market_code='102741'", q["$where"])
        self.assertIn("noncomm_postions_spread_all", q["$select"])
        self.assertEqual(len(urls), 2)  # NET_NONCOMM and the default measure share the cached legacy history
        self.assertTrue(urls[1].startswith(f"{cftc.API}/72hh-3qpy.json?"))
        self.assertEqual((s["id"], s["freq"], s["unit"], s["source"]), ("CFTC:102741.NET_NONCOMM", "W", "contratos", "CFTC"))
        self.assertEqual(s["obs"], [{"date": "2026-10-27", "value": 32886.0}, {"date": "2026-11-03", "value": 46033.0}])
        self.assertTrue(s["label"].startswith("BRAZILIAN REAL - CHICAGO MERCANTILE EXCHANGE — líquido"))
        self.assertEqual(mm["obs"][-1]["value"], 46033.0)
        self.assertEqual(d["id"], "CFTC:102741")
        with mock.patch.object(cftc, "get_json", return_value=[]), self.assertRaises(LookupError):
            cftc.series("102741.NET_LEV", 3)
        with mock.patch.object(cftc, "get_json", return_value={"message": "query error"}), self.assertRaises(SourceError):
            cftc.series("099741.OI", 3)

    def test_catalogue_search(self):
        legacy = [
            {"cftc_contract_market_code": "102741", "market_and_exchange_names": "BRAZILIAN REAL - CHICAGO MERCANTILE EXCHANGE",
             "commodity_name": "BRAZILIAN REAL", "contract_units": "(CONTRACTS OF BRL 100,000)", "last": "2026-11-03T00:00:00.000", "oi": "173606"},
            {"cftc_contract_market_code": "088691", "market_and_exchange_names": "GOLD - COMMODITY EXCHANGE INC.",
             "commodity_name": "GOLD", "contract_units": "(CONTRACTS OF 100 TROY OUNCES)", "last": "2026-11-03T00:00:00.000", "oi": "528004"},
            {"cftc_contract_market_code": "088695", "market_and_exchange_names": "MICRO GOLD - COMMODITY EXCHANGE INC.",
             "commodity_name": "GOLD", "contract_units": "", "last": "2026-11-03T00:00:00.000", "oi": "116156"},
            {"cftc_contract_market_code": "043602", "market_and_exchange_names": "UST 10Y NOTE - CHICAGO BOARD OF TRADE",
             "commodity_name": "10-YEAR U.S. TREASURY NOTES", "contract_units": "", "last": "2026-11-03T00:00:00.000", "oi": "6254472"},
            {"cftc_contract_market_code": "043602", "market_and_exchange_names": "10-YEAR U.S. TREASURY NOTES - CHICAGO BOARD OF TRADE",
             "commodity_name": "10-YEAR U.S. TREASURY NOTES", "contract_units": "", "last": "2022-01-04T00:00:00.000", "oi": "4000000"},
            {"cftc_contract_market_code": "13874+", "market_and_exchange_names": "S&P 500 Consolidated - CHICAGO MERCANTILE EXCHANGE",
             "commodity_name": "S&P 500", "contract_units": "", "last": "2026-11-03T00:00:00.000", "oi": "2624882"},
        ]

        def fake(url, source, **kw):
            if "6dca-aqww" in url:
                return legacy
            return [{"cftc_contract_market_code": "088691"}, {"cftc_contract_market_code": "088695"}] if "72hh" in url \
                else [{"cftc_contract_market_code": "102741"}, {"cftc_contract_market_code": "043602"}]

        with mock.patch.object(cftc, "get_json", fake) as g:
            gold = cftc.search("ouro")
            notes = cftc.search("10-YEAR")
            brl = cftc.search("BRAZILIAN REAL")
            self.assertEqual(cftc.search("S&P 500"), [])  # "13874+" cannot be an id
        self.assertEqual([r["id"] for r in gold], ["CFTC:088691.NET_NONCOMM", "CFTC:088691.NET_MM",
                                                   "CFTC:088695.NET_NONCOMM", "CFTC:088695.NET_MM"])
        self.assertEqual([r["id"] for r in notes], ["CFTC:043602.NET_NONCOMM", "CFTC:043602.NET_LEV"])
        self.assertEqual(notes[0]["name"], "UST 10Y NOTE - CHICAGO BOARD OF TRADE — líquido não comercial")  # latest name
        self.assertEqual(brl[0]["updated"], "2026-11-03")
        self.assertEqual(set(brl[0]), {"id", "code", "name", "source", "freq", "unit", "updated", "active"})

    def test_report(self):
        rep = cftc.build_report("102741", {"L": [BRL_LEGACY], "D": [], "T": [BRL_TFF]})
        self.assertEqual((rep["date"], rep["open_interest"], rep["units"]), ("2026-11-03", 173606.0, "(CONTRACTS OF BRL 100,000)"))
        self.assertEqual(set(rep["reports"]), {"legacy", "tff"})
        nc = rep["reports"]["legacy"]["classes"][0]
        self.assertEqual((nc["class"], nc["long"], nc["short"], nc["spread"], nc["net"], nc["chg_net"]),
                         ("noncomm", 95388.0, 49355.0, 4019.0, 46033.0, 13147.0))
        self.assertEqual((nc["chg_spread"], nc["pct_long"], nc["pct_spread"], nc["traders_spread"]), (-4877.0, 54.9, 2.3, 15.0))
        lev = next(c for c in rep["reports"]["tff"]["classes"] if c["class"] == "lev_money")
        self.assertEqual((lev["net"], lev["chg_net"], lev["traders_long"], lev["traders_spread"]), (38613.0, 31013.0, 42.0, 11.0))
        with self.assertRaises(LookupError):
            cftc.build_report("999999", {"L": [], "D": [], "T": []})
        with mock.patch.object(cftc, "get_json", side_effect=lambda url, source, **kw: [BRL_TFF] if "gpe5" in url else
                               [] if "72hh" in url else [BRL_LEGACY]):
            r = cftc.report("102741.NET_LEV")
            self.assertIn("+46.033 contratos", cftc.test())
        self.assertEqual((r["code"], r["source"], r["stale"]), ("102741", "CFTC", False))
        json.dumps(r)


if __name__ == "__main__":
    unittest.main()
