from _isolation import TMP as _TMP  # noqa: F401

import io
import os
import shutil
import sqlite3
import time
import unittest
import zipfile
from unittest import mock

from personalbb_worker import config, net, thirteenf
from personalbb_worker.net import SourceError
from personalbb_worker.sources import edgar13f as src

AAPL, MSFT, OLDCO = "037833100", "594918104", "123456789"

LISTING = """
<table><tr><td><a href="/files/datastandardsinnovation/data/form-13f-data-sets/01jun2026-31aug2026_form13f.zip" download>2026 June July August 13F</a></td></tr>
<tr><td><a href='/files/structureddata/data/form-13f-data-sets/01dec2025-28feb2026_form13f.zip'>x</a></td></tr>
<tr><td><a href="/files/structureddata/data/form-13f-data-sets/01mar2026-31may2026_form13f.zip" download>2026 Mar</a></td></tr>
<tr><td><a href="/files/structureddata/data/form-13f-data-sets/01mar2026-31may2026_form13f.zip">dup</a></td></tr>
<tr><td><a href="/files/structureddata/data/form-13f-data-sets/2023q4_form13f.zip">2023 Q4</a></td></tr>
<tr><td><a href="/files/other/readme.zip">no</a> <a href="/files/data/fails-deliver-data/cnsfails202610a.zip">ftd</a></td></tr></table>
"""
FTD_LISTING = """<a href="/files/data/fails-deliver-data/cnsfails202609a.zip">a</a>
<a href="/files/data/fails-deliver-data/cnsfails202610a.zip">b</a><a href="/files/data/fails-deliver-data/cnsfails202609b.zip">c</a>
<a href="/files/data/frequently-requested-foia-document-fails-deliver-data/cnsp_sec_fails_2004q3.zip">old</a>"""
FTD_TXT = ("SETTLEMENT DATE|CUSIP|SYMBOL|QUANTITY (FAILS)|DESCRIPTION|PRICE\n"
           "20261001|037833100|AAPL|1234|APPLE INC|250.10\n"
           "20261002|594918104|MSFT|99|MICROSOFT CORP|410.00\n"
           "20260901|123456789|OLDC|5|OLD CO|1.00\n"
           "20261005|123456789|NEWC|5|OLD CO RENAMED|1.20\n"
           "bad|line\n"
           "Trailer record count  4\n"
           "Trailer total quantity of shares 1343\n")


def sub(acc, cik, form, filed, period):
    return {"ACCESSION_NUMBER": acc, "FILING_DATE": filed, "SUBMISSIONTYPE": form, "CIK": cik, "PERIODOFREPORT": period}


def cover(acc, name, amend="N", atype=""):
    return {"ACCESSION_NUMBER": acc, "REPORTCALENDARORQUARTER": "", "ISAMENDMENT": amend, "AMENDMENTNO": "1" if atype else "",
            "AMENDMENTTYPE": atype, "FILINGMANAGER_NAME": name, "REPORTTYPE": "13F HOLDINGS REPORT"}


def info(acc, cusip, value, shares, kind="SH", putcall="", issuer=None):
    issuer = issuer or {AAPL: "APPLE INC", MSFT: "MICROSOFT CORP"}.get(cusip, "ISSUER")
    return {"ACCESSION_NUMBER": acc, "INFOTABLE_SK": 1, "NAMEOFISSUER": issuer, "TITLEOFCLASS": "COM", "CUSIP": cusip,
            "FIGI": "", "VALUE": value, "SSHPRNAMT": shares, "SSHPRNAMTTYPE": kind, "PUTCALL": putcall,
            "INVESTMENTDISCRETION": "SOLE", "OTHERMANAGER": "", "VOTING_AUTH_SOLE": shares, "VOTING_AUTH_SHARED": 0,
            "VOTING_AUTH_NONE": 0}


def latest_set():
    q2, q1 = "30-JUN-2026", "31-MAR-2026"
    subs = [sub("A-2", 1, "13F-HR", "10-AUG-2026", q2), sub("B-2", 2, "13F-HR", "05-AUG-2026", q2),
            sub("B-2A", 2, "13F-HR/A", "20-AUG-2026", q2), sub("C-2", 3, "13F-HR", "01-AUG-2026", q2),
            sub("C-2A", 3, "13F-HR/A", "15-AUG-2026", q2), sub("D-2", 4, "13F-NT", "01-AUG-2026", q2),
            sub("E-1L", 5, "13F-HR", "01-JUN-2026", q1), sub("F-2", 6, "13F-HR", "11-AUG-2026", q2)]
    covers = [cover("A-2", "ALFA CAPITAL"), cover("B-2", "BETA ADVISORS"), cover("B-2A", "BETA ADVISORS", "Y", "RESTATEMENT"),
              cover("C-2", "GAMA FUNDS"), cover("C-2A", "GAMA FUNDS", "Y", "NEW HOLDINGS"), cover("D-2", "DELTA NOTICE"),
              cover("E-1L", "EPSILON LATE"), cover("F-2", "FI PARTNERS")]
    rows = [info("A-2", AAPL, 15000, 60, issuer="APPLEINC"), info("A-2", AAPL, 10000, 40),  # split rows; odd spelling first
            info("A-2", AAPL, 2000, 10, putcall="Put"), info("A-2", AAPL, 500, 5, putcall="Call"),
            info("B-2", AAPL, 250000, 1000), info("B-2A", AAPL, 200000, 800),  # restatement: 800 replaces 1000
            info("C-2", AAPL, 75000, 300), info("C-2A", MSFT, 80000, 200, issuer="MICROSOFT CORP"),  # new holdings: adds
            info("E-1L", AAPL, 999999, 9999), info("F-2", MSFT, 40000, 100, issuer="MICROSOFT CORP"),
            info("A-2", MSFT, 5000, 50, kind="PRN"),
            info("A-2", AAPL, 2500, 10)]  # the same filing again, not contiguous: re-aggregated
    return {"SUBMISSION.tsv": subs, "COVERPAGE.tsv": covers, "INFOTABLE.tsv": rows}


def previous_set():
    q1 = "31-MAR-2026"
    subs = [sub("A-1", 1, "13F-HR", "10-MAY-2026", q1), sub("B-1", 2, "13F-HR", "11-MAY-2026", q1),
            sub("F-1", 6, "13F-HR", "12-MAY-2026", q1)]
    covers = [cover("A-1", "ALFA CAPITAL"), cover("B-1", "BETA ADVISORS"), cover("F-1", "FI PARTNERS")]
    rows = [info("A-1", AAPL, 20000, 80, issuer="APPLE INC"), info("B-1", MSFT, 1000, 10),
            info("F-1", AAPL, 50000, 200, issuer="APPLE INC")]
    return {"SUBMISSION.tsv": subs, "COVERPAGE.tsv": covers, "INFOTABLE.tsv": rows}


def write_zip(name, tables):
    folder = thirteenf.zip_folder()
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    p.write_bytes(thirteenf.make_zip(tables))
    return p


FTD_MAP = {AAPL: {"symbol": "AAPL", "description": "APPLE INC", "date": "2026-10-01"},
           MSFT: {"symbol": "MSFT", "description": "MICROSOFT", "date": "2026-10-02"}}


def build_test_base(with_previous=True):
    zips = [(write_zip("t_latest_form13f.zip", latest_set()), {"name": "t_latest_form13f.zip", "label": "L"})]
    if with_previous:
        zips.append((write_zip("t_prev_form13f.zip", previous_set()), {"name": "t_prev_form13f.zip", "label": "P"}))
    return thirteenf.build_from(zips, FTD_MAP)


class NoNet:
    """Fails the test on any network use."""

    def __enter__(self):
        self.p = [mock.patch.object(net, "_send", side_effect=AssertionError("network used")),
                  mock.patch("urllib.request.urlopen", side_effect=AssertionError("network used"))]
        for p in self.p:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self.p:
            p.stop()


class ParsingTests(unittest.TestCase):
    def test_sec_date(self):
        self.assertEqual(src.sec_date("30-JUN-2026"), "2026-06-30")
        self.assertEqual(src.sec_date("03-jan-2023"), "2023-01-03")
        self.assertEqual(src.sec_date("2026-06-30"), "2026-06-30")
        self.assertIsNone(src.sec_date(""))
        self.assertIsNone(src.sec_date("31-FEB-2026"))

    def test_listing(self):
        sets = src.parse_listing(LISTING)
        self.assertEqual([s["name"] for s in sets], ["01jun2026-31aug2026_form13f.zip", "01mar2026-31may2026_form13f.zip",
                                                     "01dec2025-28feb2026_form13f.zip", "2023q4_form13f.zip"])
        self.assertEqual(sets[0]["url"], "https://www.sec.gov/files/datastandardsinnovation/data/form-13f-data-sets/"
                                         "01jun2026-31aug2026_form13f.zip")
        self.assertEqual((sets[0]["start"], sets[0]["end"]), ("2026-06-01", "2026-08-31"))
        self.assertEqual((sets[3]["start"], sets[3]["end"], sets[3]["label"]), ("2023-10-01", "2023-12-31", "2023 Q4"))

    def test_ftd_listing_and_file(self):
        items = src.parse_ftd_listing(FTD_LISTING)
        self.assertEqual([i["name"] for i in items], ["cnsfails202610a.zip", "cnsfails202609b.zip", "cnsfails202609a.zip"])
        m = src.parse_ftd(FTD_TXT)
        self.assertEqual(set(m), {AAPL, MSFT, OLDCO})
        self.assertEqual(m[OLDCO]["symbol"], "NEWC")  # latest settlement date wins
        self.assertEqual(m[AAPL]["description"], "APPLE INC")
        older = {OLDCO: {"symbol": "XXXX", "description": "", "date": "2026-01-01"}}
        self.assertEqual(src.merge_ftd([m, older])[OLDCO]["symbol"], "NEWC")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("cnsfails202610a.txt", FTD_TXT.encode("latin-1"))
        p = thirteenf.zip_folder() / "ftdtest.zip"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(buf.getvalue())
        self.assertEqual(src.read_ftd_zip(p)[AAPL]["symbol"], "AAPL")
        p.unlink()

    def test_symbol_key_and_us_symbol(self):
        self.assertEqual(src.symbol_key("BRK.B"), "BRKB")
        self.assertEqual(src.symbol_key("brk-b.US"), "BRKB")
        self.assertEqual(thirteenf.us_symbol("AAPL.US"), "AAPL")
        self.assertEqual(thirteenf.us_symbol("aapl us"), "AAPL")
        for bad in ("PETR4", "VALE3.SA", "BTC.CRYPTO"):
            with self.assertRaises(ValueError):
                thirteenf.us_symbol(bad)


class BuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = build_test_base()

    def test_holders_ranking_amendments_options(self):
        with NoNet():
            d = thirteenf.h_holders({}, "AAPL.US")
        self.assertEqual(d["cusip"], AAPL)
        self.assertEqual(d["period"], "2026-06-30")
        self.assertEqual(d["previous_period"], "2026-03-31")
        by = {r["cik"]: r for r in d["rows"]}
        self.assertEqual(set(by), {1, 2, 3})  # D notice, E late (older period), F has no AAPL now
        self.assertEqual(by[2]["shares"], 800)  # RESTATEMENT replaced the original
        self.assertEqual(by[2]["value_usd"], 200000)
        self.assertTrue(by[2]["amended"])
        self.assertEqual(by[1]["shares"], 110)  # 60 + 40 split rows + 10 non-contiguous row; options excluded
        self.assertEqual(by[1]["value_usd"], 27500)
        self.assertEqual(by[1]["put_value_usd"], 2000)
        self.assertEqual(by[1]["call_value_usd"], 500)
        self.assertEqual(by[1]["change_shares"], 30)  # 110 vs 80
        self.assertEqual(by[1]["change"], "up")
        self.assertEqual(by[2]["change"], "new")  # B filed last quarter without AAPL
        self.assertEqual(by[3]["change"], "no_prev_filing")
        self.assertEqual([r["cik"] for r in d["rows"]], [2, 3, 1])  # by value
        total = 200000 + 75000 + 27500
        self.assertEqual(d["total_value_usd"], total)
        self.assertAlmostEqual(by[2]["pct_of_reported"], 200000 / total)
        self.assertEqual([x["cik"] for x in d["exits"]], [6])  # F filed this quarter without AAPL
        self.assertEqual(d["options"]["put_holders"], 1)
        self.assertEqual(d["issuer"], "APPLE INC")  # the most common spelling, not the first seen

    def test_manager_portfolio_and_search(self):
        with NoNet():
            m = thirteenf.h_manager({}, "3")
            self.assertEqual(m["period"], "2026-06-30")
            self.assertEqual({r["ticker"] for r in m["rows"]}, {"AAPL", "MSFT"})  # NEW HOLDINGS added MSFT
            self.assertEqual(m["rows"][0]["ticker"], "MSFT")
            self.assertEqual(len(m["filings"]), 2)
            a = thirteenf.h_manager({}, "1")
            msft = next(r for r in a["rows"] if r["cusip"] == MSFT)
            self.assertEqual((msft["shares"], msft["prn"], msft["value_usd"]), (0, 50, 5000))  # PRN: value, not shares
            self.assertEqual(a["previous_period"], "2026-03-31")
            f = thirteenf.h_manager({}, "6")
            self.assertEqual([x["cusip"] for x in f["sold_out"]], [AAPL])
            with self.assertRaises(LookupError):
                thirteenf.manager(4)  # 13F-NT only
            with self.assertRaises(LookupError):
                thirteenf.manager(424242)
            s = thirteenf.h_managers({"q": "beta"})
            self.assertEqual([r["cik"] for r in s["rows"]], [2])
            top = thirteenf.h_managers({})
            self.assertEqual(top["rows"][0]["cik"], 2)
            self.assertEqual(thirteenf.h_managers({"q": "6"})["rows"][0]["manager"], "FI PARTNERS")

    def test_cusip_override_and_unknown(self):
        with NoNet():
            d = thirteenf.holders("ANYTHING", cusip=MSFT)
            self.assertEqual({r["cik"] for r in d["rows"]}, {1, 3, 6})  # A: convertible (PRN) counts by value
            self.assertEqual(d["cusip_from"], "manual")
            with self.assertRaises(LookupError):
                thirteenf.holders("ZZZZ")
            with self.assertRaises(ValueError):
                thirteenf.holders("X", cusip="bad")
            with self.assertRaises(ValueError):
                thirteenf.h_holders({}, "PETR4")

    def test_status_ready(self):
        s = thirteenf.h_status({})
        self.assertEqual(s["state"], "ready")
        self.assertEqual(s["base"]["latest_period"], "2026-06-30")
        self.assertEqual(len(s["base"]["datasets"]), 2)


class UnitsAndNoPrevious(unittest.TestCase):
    def tearDown(self):
        build_test_base()  # leave the shared base as BuildTests expects it

    def test_value_in_thousands_before_2023(self):
        tables = {"SUBMISSION.tsv": [sub("O-1", 7, "13F-HR", "14-NOV-2022", "30-SEP-2022"),
                                     sub("N-1", 8, "13F-HR", "03-JAN-2023", "30-SEP-2022")],
                  "COVERPAGE.tsv": [cover("O-1", "OLD UNITS"), cover("N-1", "NEW UNITS")],
                  "INFOTABLE.tsv": [info("O-1", AAPL, 150, 1000), info("N-1", AAPL, 150000, 1000)]}
        thirteenf.build_from([(write_zip("t_old_form13f.zip", tables), {"name": "t_old_form13f.zip"})], FTD_MAP)
        d = thirteenf.holders("AAPL")
        self.assertEqual({r["cik"]: r["value_usd"] for r in d["rows"]}, {7: 150000, 8: 150000})
        self.assertIsNone(d["previous_period"])
        self.assertIsNone(d["rows"][0]["change"])

    def test_without_previous(self):
        build_test_base(with_previous=False)
        d = thirteenf.holders("AAPL.US")
        self.assertIsNone(d["previous_period"])
        self.assertEqual(d["exits"], [])


class NoSideEffects(unittest.TestCase):
    def test_get_routes_before_build(self):
        missing = config.DATA_DIR / "sec13f_missing"
        with NoNet(), mock.patch.object(thirteenf, "db_path", return_value=missing / "x.sqlite"),                 mock.patch.dict(thirteenf._job, {"state": "idle"}, clear=True):
            s = thirteenf.h_status({})
            self.assertEqual(s["state"], "not_built")
            self.assertEqual(s["download"]["approx_bytes"], src.APPROX_ZIP_BYTES)
            self.assertEqual(thirteenf.h_holders({}, "AAPL.US")["state"], "not_built")
            self.assertEqual(thirteenf.h_manager({}, "1067983")["state"], "not_built")
            self.assertEqual(thirteenf.h_managers({"q": "berk"})["state"], "not_built")
        self.assertFalse(missing.exists())

    def test_get_routes_do_not_write(self):
        build_test_base()
        p = thirteenf.db_path()
        before = (p.stat().st_mtime_ns, p.stat().st_size)
        files = sorted(x.name for x in p.parent.iterdir())
        with NoNet():
            for path, fn, args in ((None, thirteenf.h_status, ()), (None, thirteenf.h_holders, ("AAPL.US",)),
                                   (None, thirteenf.h_manager, ("1",)), (None, thirteenf.h_managers, ())):
                fn({}, *args)
        self.assertEqual((p.stat().st_mtime_ns, p.stat().st_size), before)
        self.assertEqual(sorted(x.name for x in p.parent.iterdir()), files)

    def test_routes_shape(self):
        import re
        for pat, fn in thirteenf.ROUTES_GET + thirteenf.ROUTES_POST:
            self.assertTrue(fn.__doc__ and "\n\n" in fn.__doc__, fn.__name__)
        self.assertTrue(re.match(thirteenf.ROUTES_GET[1][0], "/api/13f/holders/BRK.B.US"))
        self.assertTrue(re.match(thirteenf.ROUTES_GET[2][0], "/api/13f/manager/1067983"))


class FixturesMode(unittest.TestCase):
    def test_build_job_offline(self):
        with NoNet(), mock.patch.object(config, "MODE", "fixtures"):
            self.assertIn("fixture", thirteenf.db_path().name)
            r = thirteenf.h_build({})
            self.assertTrue(r["started"])
            again = thirteenf.h_build({})  # one job at a time (it may already be done on a fast machine)
            self.assertIn("state", again)
            for _ in range(200):
                if thirteenf.job()["state"] != "running":
                    break
                time.sleep(0.05)
            self.assertEqual(thirteenf.job()["state"], "done", thirteenf.job())
            s = thirteenf.status()
            self.assertEqual(s["state"], "ready")
            self.assertTrue(s["base"]["fixture"])
            d = thirteenf.holders("DEMO.US")
            self.assertTrue(d["fixture"])
            self.assertIn("FIXTURE", d["source"])
            self.assertTrue(d["rows"])
            self.assertTrue(all("FIXTURE" in r["manager"] for r in d["rows"]))
            self.assertEqual(d["previous_period"], "2026-03-31")
            self.assertTrue(d["options"]["put_value_usd"] > 0)
            m = thirteenf.manager(9000001)
            self.assertTrue(m["rows"])
        self.assertNotIn("fixture", thirteenf.db_path().name)


def build_tables(latest, previous=None):
    zips = [(write_zip("t_latest_form13f.zip", latest), {"name": "t_latest_form13f.zip", "label": "L"})]
    if previous is not None:
        zips.append((write_zip("t_prev_form13f.zip", previous), {"name": "t_prev_form13f.zip", "label": "P"}))
    return thirteenf.build_from(zips, FTD_MAP)


def leftovers():
    p = thirteenf.db_path()
    return sorted(x.name for x in p.parent.glob(p.name + ".*.building"))


class PreviousQuarterRules(unittest.TestCase):
    """manager(): partial NEW HOLDINGS-only periods and non-adjacent quarters are not a 'previous quarter'; options-only
    holdings last quarter make a position 'new' (as holders() says)."""

    def tearDown(self):
        build_test_base()

    def test_prev_quarter(self):
        self.assertEqual(thirteenf._prev_quarter("2026-06-30"), "2026-03")
        self.assertEqual(thirteenf._prev_quarter("2026-03-31"), "2025-12")
        self.assertEqual(thirteenf._prev_quarter("2026-12-31"), "2026-09")
        self.assertEqual(thirteenf._prev_quarter("2026-05-15"), "2026-03")  # off-cycle date: its quarter's predecessor

    def latest_with_partial(self):
        t = latest_set()  # A (CIK 1) amends its Q1 report in July; the Q1 original is only in the previous set
        t["SUBMISSION.tsv"] += [sub("A-1A", 1, "13F-HR/A", "20-JUL-2026", "31-MAR-2026"),
                                sub("G-1A", 7, "13F-HR/A", "21-JUL-2026", "31-MAR-2026"),  # only an amendment
                                sub("H-2", 8, "13F-HR", "09-AUG-2026", "30-JUN-2026"),
                                sub("H-0", 8, "13F-HR", "02-AUG-2026", "31-DEC-2025")]  # late Q4 original: a gap
        t["COVERPAGE.tsv"] += [cover("A-1A", "ALFA CAPITAL", "Y", "NEW HOLDINGS"), cover("G-1A", "GAMA ONLY AMEND", "Y", "NEW HOLDINGS"),
                               cover("H-2", "HOTEL GAP"), cover("H-0", "HOTEL GAP")]
        t["INFOTABLE.tsv"] += [info("A-1A", OLDCO, 3000, 30), info("G-1A", AAPL, 100, 1),
                               info("H-2", AAPL, 1000, 10), info("H-0", AAPL, 900, 9), info("H-0", MSFT, 500, 5)]
        return t

    def test_partial_amendment_period_is_not_previous(self):
        build_tables(self.latest_with_partial())  # without the previous set
        with NoNet():
            m = thirteenf.manager(1)
            self.assertEqual(m["periods"], ["2026-06-30"])  # the Q1 fragment is not a portfolio
            self.assertIsNone(m["previous_period"])
            self.assertTrue(all(r["change"] is None and r["change_shares"] is None for r in m["rows"]))
            self.assertEqual(m["sold_out"], [])
            self.assertEqual(thirteenf.manager(1, period="2026-03-31")["period"], "2026-06-30")
            self.assertIsNone(thirteenf.holders("AAPL")["previous_period"])  # the two views agree
            with self.assertRaisesRegex(LookupError, "NEW HOLDINGS"):
                thirteenf.manager(7)
            h = thirteenf.manager(8)  # Q2 and a late Q4: not adjacent, so no "previous"
            self.assertEqual(h["periods"], ["2026-06-30", "2025-12-31"])
            self.assertIsNone(h["previous_period"])
            self.assertEqual(h["sold_out"], [])
            self.assertIsNone(h["rows"][0]["change"])
            self.assertEqual(thirteenf.manager(8, period="2025-12-31")["period"], "2025-12-31")
        build_tables(self.latest_with_partial(), previous_set())  # with the original, Q1 is complete again
        m = thirteenf.manager(1)
        self.assertEqual(m["previous_period"], "2026-03-31")
        self.assertIn(OLDCO, [x["cusip"] for x in m["sold_out"]])  # the amendment added to the original
        self.assertEqual(next(r for r in m["rows"] if r["cusip"] == AAPL)["change"], "up")

    def test_options_only_last_quarter_is_new(self):
        q1, q2 = "31-MAR-2026", "30-JUN-2026"
        prev = {"SUBMISSION.tsv": [sub("A-1", 1, "13F-HR", "10-MAY-2026", q1)], "COVERPAGE.tsv": [cover("A-1", "ALFA CAPITAL")],
                "INFOTABLE.tsv": [info("A-1", AAPL, 20000, 80), info("A-1", MSFT, 3000, 10, putcall="Put")]}
        cur = {"SUBMISSION.tsv": [sub("A-2", 1, "13F-HR", "10-AUG-2026", q2)], "COVERPAGE.tsv": [cover("A-2", "ALFA CAPITAL")],
               "INFOTABLE.tsv": [info("A-2", AAPL, 20000, 80), info("A-2", MSFT, 40000, 100)]}
        build_tables(cur, prev)
        with NoNet():
            row = next(r for r in thirteenf.manager(1)["rows"] if r["cusip"] == MSFT)
            self.assertEqual((row["change"], row["prev_shares"], row["change_shares"]), ("new", 0, 100))
            h = thirteenf.holders("MSFT")
            self.assertEqual(h["rows"][0]["change"], "new")


class BuildSafety(unittest.TestCase):
    """The swap and the failure paths: no orphan .building file, the old base still readable, no local path in the
    public job error, one job at a time."""

    @classmethod
    def setUpClass(cls):
        build_test_base()

    def tearDown(self):
        build_test_base()
        for name in leftovers():
            (thirteenf.db_path().parent / name).unlink()

    def assert_old_base(self):
        self.assertEqual(leftovers(), [])
        self.assertEqual(thirteenf.holders("AAPL")["previous_period"], "2026-03-31")

    def test_swap_retries_then_succeeds(self):
        real, calls = thirteenf.os.replace, []

        def flaky(a, b):
            calls.append(a)
            if len(calls) <= 2:
                raise PermissionError(13, "Access is denied", str(a))
            return real(a, b)
        with mock.patch.object(thirteenf.os, "replace", side_effect=flaky), mock.patch.object(thirteenf.time, "sleep"):
            build_test_base(with_previous=False)
        self.assertEqual(len(calls), 3)
        self.assertIsNone(thirteenf.holders("AAPL")["previous_period"])  # the new base is live
        self.assertEqual(leftovers(), [])

    def test_swap_failure_leaves_no_orphan(self):
        real = thirteenf.os.replace

        def locked(a, b):
            if str(a).endswith(".building"):
                raise PermissionError(13, "Access is denied", str(a))
            return real(a, b)
        with mock.patch.object(thirteenf.os, "replace", side_effect=locked), mock.patch.object(thirteenf.time, "sleep"):
            with self.assertRaises(PermissionError):
                build_test_base(with_previous=False)
        self.assert_old_base()

    def test_load_failure_leaves_no_orphan(self):
        with mock.patch.object(thirteenf, "_load_set", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                build_test_base(with_previous=False)
        self.assert_old_base()

    def test_sweep_orphans(self):
        d = thirteenf.db_path()
        old, fresh = d.with_name(d.name + ".99999.building"), d.with_name(d.name + ".99998.building")
        old.write_bytes(b"x" * 10)
        fresh.write_bytes(b"x")
        age = time.time() - thirteenf.ORPHAN_AGE - 60
        os.utime(old, (age, age))
        self.assertEqual(thirteenf.sweep_building(), [old.name])  # a fresh one may be another worker's build
        self.assertTrue(fresh.exists())
        fresh.unlink()
        old.write_bytes(b"x")
        os.utime(old, (age, age))
        build_test_base()  # every build sweeps first
        self.assertEqual(leftovers(), [])

    @unittest.skipUnless(os.name == "nt", "Windows: an open file cannot be unlinked")
    def test_sweep_keeps_a_build_in_progress(self):
        d = thirteenf.db_path()
        busy = d.with_name(d.name + ".88888.building")
        conn = sqlite3.connect(busy)
        try:
            conn.execute("CREATE TABLE t (x)")
            age = time.time() - thirteenf.ORPHAN_AGE - 60
            os.utime(busy, (age, age))
            self.assertEqual(thirteenf.sweep_building(), [])
            self.assertTrue(busy.exists())
        finally:
            conn.close()
        self.assertEqual(thirteenf.sweep_building(), [busy.name])

    def run_job(self, exc):
        self.assertTrue(thirteenf._job_lock.acquire(blocking=False))
        with mock.patch.object(thirteenf, "build", side_effect=exc), mock.patch("sys.stderr", io.StringIO()) as err, \
                mock.patch.dict(thirteenf._job, {"state": "running"}, clear=True):
            thirteenf.run_build()
            s = thirteenf.status()
        self.assertFalse(thirteenf._job_lock.locked())
        self.assertIn("Users", err.getvalue())  # the full text stays in the local log
        return s["job"]["error"]

    def test_job_error_has_no_local_path(self):
        e = self.run_job(PermissionError(13, "Access is denied", "C:\\Users\\x\\AppData\\a.building", None,
                                         "C:\\Users\\x\\AppData\\thirteenf.sqlite"))
        self.assertTrue(e.startswith("PermissionError"), e)
        self.assertIn("Access is denied", e)
        self.assertNotIn("Users", e)
        self.assertNotIn(":\\", e)
        e = self.run_job(RuntimeError("cannot open 'C:\\Users\\x\\AppData\\Local\\PersonalBB\\data\\z.zip' now"))
        self.assertNotIn("Users", e)
        self.assertIn("cannot open", e)
        e = self.run_job(ValueError("bad /home/x/.local/share/f and \\\\server\\Users\\x"))
        self.assertNotIn("Users", e)
        self.assertNotIn("/home/", e)

    def test_end_to_end_swap_failure_error(self):
        real = os.replace

        def locked(a, b):
            if str(a).endswith(".building"):
                raise PermissionError(13, "Access is denied", str(a), None, str(b))
            return real(a, b)
        self.assertTrue(thirteenf._job_lock.acquire(blocking=False))
        with NoNet(), mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(thirteenf.os, "replace", side_effect=locked), \
                mock.patch.object(thirteenf.time, "sleep"), mock.patch("sys.stderr", io.StringIO()), \
                mock.patch.dict(thirteenf._job, {"state": "running"}, clear=True):
            thirteenf.run_build()
            j = thirteenf.job()
            self.assertEqual(leftovers(), [])
        self.assertEqual(j["state"], "error")
        self.assertNotIn(str(config.DATA_DIR), j["error"])
        self.assertNotIn(":\\", j["error"])

    def test_one_job_at_a_time(self):
        self.assertTrue(thirteenf._job_lock.acquire(blocking=False))
        try:
            with mock.patch.object(thirteenf.threading, "Thread", side_effect=AssertionError("second job started")):
                r = thirteenf.start_build()
            self.assertFalse(r["started"])
        finally:
            thirteenf._job_lock.release()


class FakeResp:
    def __init__(self, data: bytes, length: int | None = None):
        self._b = io.BytesIO(data)
        self.headers = {"Content-Length": str(len(data) if length is None else length)}

    def read(self, n=-1):
        return self._b.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.folder = config.DATA_DIR / "dltest"
        shutil.rmtree(self.folder, ignore_errors=True)
        self.hdr = mock.patch.object(src.edgar, "_headers", return_value={"User-Agent": "test x@y.z"})
        self.hdr.start()

    def tearDown(self):
        self.hdr.stop()
        shutil.rmtree(self.folder, ignore_errors=True)

    def test_streaming_download(self):
        data = thirteenf.make_zip(latest_set())
        seen = []
        with mock.patch.object(net, "open_stream", return_value=FakeResp(data)):
            n = src.download("https://example.invalid/x.zip", self.folder / "x_form13f.zip",
                             progress=lambda d, t: seen.append((d, t)))
        self.assertEqual(n, len(data))
        self.assertEqual((self.folder / "x_form13f.zip").read_bytes(), data)
        self.assertTrue((self.folder / ("x_form13f.zip" + net.META_SUFFIX)).exists())
        self.assertEqual(seen[-1], (len(data), len(data)))
        self.assertFalse([p for p in self.folder.iterdir() if p.name.endswith(net.PART_SUFFIX)])

    def test_truncated_download_leaves_nothing(self):
        data = thirteenf.make_zip(latest_set())
        with mock.patch.object(net, "open_stream", return_value=FakeResp(data[:100], length=len(data))):
            with self.assertRaises(SourceError):
                src.download("https://example.invalid/x.zip", self.folder / "y_form13f.zip")
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_locked_zip_rename_is_a_source_error_without_path(self):
        data = thirteenf.make_zip(latest_set())
        err = PermissionError(13, "Access is denied", "C:\\Users\\x\\a.part", None, "C:\\Users\\x\\z_form13f.zip")
        with mock.patch.object(net, "open_stream", return_value=FakeResp(data)), \
                mock.patch.object(src.os, "replace", side_effect=err):
            with self.assertRaises(SourceError) as cm:
                src.download("https://example.invalid/x.zip", self.folder / "z_form13f.zip")
        self.assertIn("PermissionError", str(cm.exception))
        self.assertNotIn("Users", str(cm.exception))
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_build_skips_download_when_up_to_date(self):
        build_test_base()
        listing = [{"name": "t_latest_form13f.zip", "url": "u", "start": "", "end": "", "label": ""}]
        with mock.patch.object(src, "fetch_listing", return_value=listing), \
                mock.patch.object(thirteenf, "_read_meta", return_value={"latest_set": "t_latest_form13f.zip", "fixture": "0"}), \
                mock.patch.object(src, "download", side_effect=AssertionError("downloaded")):
            self.assertTrue(thirteenf.build()["up_to_date"])


if __name__ == "__main__":
    unittest.main()
