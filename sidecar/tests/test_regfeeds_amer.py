from _isolation import TMP as _TMP  # noqa: F401  (pins temp state/data dirs before personalbb_worker is imported)

import json
import re
import unittest
from datetime import datetime, timezone
from pathlib import Path

from personalbb_worker.net import SourceError
from personalbb_worker.sources import regfeeds_amer as M
from personalbb_worker.sources import regulatory_feeds as R
from personalbb_worker.sources import research_feeds as rf

FIX = Path(__file__).resolve().parent / "fixtures" / "regs"
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
FEED = {f["id"]: f for f in M.FEEDS}

# Trimmed real bodies, fetched through regulatory_feeds.download on 2026-12-03 (2-5 items each; GovDelivery e-mails
# without their inline styles and images; OSFI staff e-mail addresses replaced).
FIXTURES = {"fedreg_sec": "json", "fedreg_comments": "json", "fedreg_sro": "json", "sec_rulemaking": "html",
            "fed_sr_letters": "xml", "occ_bulletins": "xml", "fdic_fils": "xml", "ust_press": "xml", "ofac_actions": "xml",
            "cftc_enforcement": "xml", "finra_notices": "xml", "finra_news": "xml", "osfi_news": "xml", "fin_canada": "xml",
            "cgaz_p1": "xml", "dof_shcp_disp": "json", "dof_shcp_res": "json", "dof_banxico": "json"}


def load(feed_id: str) -> str:
    return rf.decode((FIX / f"{feed_id}.{FIXTURES[feed_id]}").read_bytes())


def direct(feed_id: str, text: str | None = None, feed: dict | None = None) -> list[dict]:
    """The feed's parser on its fixture, deduped and sorted like regulatory_feeds.parse (EndToEndTest runs the
    assembled registry), so these tests do not depend on the other region modules."""
    f = feed or FEED[feed_id]
    fn = {**R.BASE_PARSERS, **M.PARSERS}[f["parser"]]
    rows, seen = [], set()
    for r in fn(f, load(feed_id) if text is None else text, NOW):
        if r and r["key"] not in seen:
            seen.add(r["key"])
            rows.append(r)
    rows.sort(key=lambda r: r["published_at"] or "", reverse=True)
    return rows[:f["cap"]]


def by_title(rows: list[dict], start: str) -> dict:
    for r in rows:
        if r["title"].startswith(start):
            return r
    raise AssertionError(f"no row titled {start!r} in {[r['title'] for r in rows]}")


def titles(rows: list[dict]) -> list[str]:
    return [r["title"] for r in rows]


class RegistryShapeTest(unittest.TestCase):
    def test_every_feed_is_well_formed(self):
        ids = [f["id"] for f in M.FEEDS]
        self.assertEqual(len(ids), len(set(ids)), "duplicate ids")
        bi_urls = {f["url"] for f in rf.FEED_BY_ID.values()}
        known = {**R.BASE_PARSERS, **M.PARSERS}
        for f in M.FEEDS:
            with self.subTest(feed=f["id"]):
                self.assertRegex(f["id"], r"^[a-z0-9_]+$")
                self.assertNotIn(f["id"], R.MIRRORS)
                self.assertNotIn(f["id"], rf.FEED_BY_ID, "same id as a BI feed")
                self.assertTrue(f["url"].startswith("https://"))
                self.assertNotIn(f["url"], bi_urls, "BI already polls this URL (mirror)")
                self.assertIn(f["jurisdiction"], ("US", "CA", "MX"))
                self.assertEqual(f["region"], "AMER")
                self.assertEqual(R.JURISDICTIONS[f["jurisdiction"]][2], "AMER")
                self.assertIn(f["parser"], known)
                self.assertIn(f["text"], R.TEXTS)
                self.assertTrue(f["type"] is None or f["type"] in R.TYPES)
                self.assertGreaterEqual(f["poll"], 60)
                self.assertTrue(f["regulator"] and f["publisher"] and f["name"])
                self.assertEqual(f["lang"], "es" if f["jurisdiction"] == "MX" else "en")
                self.assertEqual(f["method"], "GET")

    def test_licences_follow_the_jurisdiction(self):
        for f in M.FEEDS:
            with self.subTest(feed=f["id"]):
                if f["regulator"] == "FINRA":
                    self.assertEqual((f["licence"], f["text"]), (R.COPY, "none"), "FINRA terms refuse bulk copying")
                elif f["jurisdiction"] == "US":
                    self.assertEqual((f["licence"], f["text"]), (R.PD, "show"), "US federal works are public domain")
                elif f["jurisdiction"] == "CA":
                    self.assertEqual(f["licence"], R.CANADA)
                    self.assertIn(f["text"], ("brief", "none"))
                else:
                    self.assertEqual((f["licence"], f["text"]), (R.COPY, "none"))

    def test_one_to_three_core_feeds_per_jurisdiction(self):
        for j in ("US", "CA", "MX"):
            core = [f["id"] for f in M.FEEDS if f["jurisdiction"] == j and f["core"]]
            self.assertTrue(1 <= len(core) <= 3, (j, core))

    def test_own_parsers_are_prefixed_and_used(self):
        used = {f["parser"] for f in M.FEEDS}
        for name in M.PARSERS:
            self.assertTrue(name.startswith("us_"), name)
            self.assertIn(name, used, f"{name} is not used by any feed")
            self.assertNotIn(name, R.BASE_PARSERS)

    def test_federal_register_queries(self):
        fr = [f for f in M.FEEDS if f["parser"] == "us_fedreg"]
        self.assertGreaterEqual(len(fr), 15)
        for f in fr:
            with self.subTest(feed=f["id"]):
                self.assertTrue(f["url"].startswith(M.FR_API + "?"))
                self.assertIn("order=newest", f["url"])
                for field in M.FR_FIELDS:
                    self.assertIn(f"fields%5B%5D={field}&", f["url"] + "&")
                per_page = int(re.search(r"per_page=(\d+)", f["url"])[1])
                self.assertGreaterEqual(f["cap"], per_page, "the cap keeps every row of a page")
        for f in fr:
            slugs = re.findall(r"conditions%5Bagencies%5D%5B%5D=([\w-]+)", f["url"])
            if len(slugs) == 1:   # per-agency feed: its regulator is the agency's code
                self.assertEqual(f["regulator"], M.FR_AGENCIES[slugs[0]][0], f["id"])
        comments = FEED["fedreg_comments"]
        self.assertIn("{today}", comments["url"])
        self.assertIn("conditions%5Bcomment_date%5D%5Bgte%5D=2026-12-03", R.url_of(comments, NOW))
        self.assertEqual(set(re.findall(r"conditions%5Bagencies%5D%5B%5D=([\w-]+)", comments["url"])), set(M._FINANCE_SLUGS))
        self.assertIn("Self-Regulatory+Organizations", FEED["fedreg_sro"]["url"])

    def test_fixtures_are_small(self):
        for fid, ext in FIXTURES.items():
            with self.subTest(feed=fid):
                self.assertIn(fid, FEED)
                self.assertLessEqual((FIX / f"{fid}.{ext}").stat().st_size, 40 * 1024)


class HelpersTest(unittest.TestCase):
    def test_fr_type(self):
        cases = [
            ("Proposed Rule", "Proposed rule.", "proposal"),
            ("Proposed Rule", "Advance notice of proposed rulemaking.", "proposal"),
            ("Proposed Rule", "Notice of proposed rulemaking; extension of comment period.", "proposal"),
            ("Proposed Rule", "Joint request for comment.", "consultation"),
            ("Proposed Rule", "Concept release; request for comments.", "consultation"),
            ("Proposed Rule", "Proposed withdrawal of final rules.", "notice"),
            ("Proposed Rule", "Publication of list of rules scheduled for review.", "notice"),
            ("Proposed Rule", "Notice of public hearing.", "notice"),
            ("Rule", "Final rule.", "final"),
            ("Rule", "Final rule; interpretation; guidance", "final"),
            ("Rule", "Final rules and official interpretations.", "final"),
            ("Rule", "Interim final rule; request for comments.", "final"),
            ("Rule", "Interpretive rule.", "guidance"),
            ("Rule", "Policy statement.", "guidance"),
            ("Rule", "Order.", "decision"),
            ("Rule", "Notification of inflation adjustments.", "notice"),
            ("Notice", "Request for information and comment.", "consultation"),
            ("Notice", "Proposed interagency guidance and request for comment; extension of comment period.", "consultation"),
            ("Notice", "Notice.", "notice"),
            ("Notice", "Order.", "decision"),
        ]
        for doc_type, action, want in cases:
            with self.subTest(action=action):
                self.assertEqual(M._fr_type(doc_type, action, "Some title"), want)
        self.assertEqual(M._fr_type("Notice", "", "Order Granting Exemptive Relief"), "decision")
        self.assertEqual(M._fr_type("Notice", "x" * 300, "Request for Information on Payments"), "consultation")

    def test_fr_ref(self):
        self.assertEqual(M._fr_ref(["Release No. 34-106950", "File No. S7-2026-40"], []), "File No. S7-2026-40")
        self.assertEqual(M._fr_ref(["Release No. 34-105781", "File Number S7-2026-23"], []), "File No. S7-2026-23")
        self.assertEqual(M._fr_ref(["Docket ID OCC-2024-0012", "Docket No. R-1837"], ["1557-AF22"]), "Docket ID OCC-2024-0012")
        self.assertEqual(M._fr_ref(["Release Nos. 33-11431", "34-105923"], []), "Release No. 33-11431")
        self.assertEqual(M._fr_ref(["Release Nos. 33-11417", "34-105504"], ["3235-AN77"]), "RIN 3235-AN77")
        self.assertEqual(M._fr_ref(["REG-119986-25"], ["1545-BS05"]), "REG-119986-25")
        self.assertEqual(M._fr_ref([], ["3064-ZA56"]), "RIN 3064-ZA56")
        self.assertIsNone(M._fr_ref([], []))

    def test_deadline(self):
        self.assertEqual(M.deadline("Comments must be received by January 25, 2027.", "2026-11-24"), "2027-01-25")
        self.assertEqual(M.deadline("Comments should be received on or before Dec. 4, 2026.", "2026-10-20"), "2026-12-04")
        self.assertEqual(M.deadline("The comment period now closes on February 3, 2027."), "2027-02-03")
        self.assertIsNone(M.deadline("Comments were due by November 16, 2026.", "2026-11-20"), "a date before publication")
        self.assertIsNone(M.deadline("will extend, until December 16, the comment period", "2026-11-13"), "no year")
        self.assertIsNone(M.deadline("The rule takes effect on January 1, 2027.", "2026-11-13"), "not a comment deadline")

    def test_newsfeed_text(self):
        raw = "<![CDATA[<head><title>x</title></head><p>One</p><!-- hidden --><script>var a;</script><div>Two &amp; three</div>]]>"
        self.assertEqual(M.newsfeed_text(raw), "One Two & three")
        self.assertEqual(M.newsfeed_text(None), "")

    def test_fr_url_keeps_placeholders(self):
        u = M.fr_url(["securities-and-exchange-commission"], ["RULE"], ("conditions[comment_date][gte]", "{today}"), per_page=7)
        self.assertIn("per_page=7&order=newest", u)
        self.assertIn("conditions%5Bagencies%5D%5B%5D=securities-and-exchange-commission", u)
        self.assertIn("conditions%5Btype%5D%5B%5D=RULE", u)
        self.assertIn("conditions%5Bcomment_date%5D%5Bgte%5D={today}", u)

    def test_errors(self):
        html = "<!DOCTYPE html><html><head><title>Request Rejected</title></head><body>Blocked</body></html>"
        for fid in ("fed_sr_letters", "occ_bulletins", "finra_notices", "osfi_news", "fin_canada", "cgaz_p1"):
            with self.subTest(feed=fid):
                with self.assertRaises(SourceError):
                    direct(fid, html)
        with self.assertRaises(SourceError):
            direct("sec_rulemaking", html)
        with self.assertRaises(SourceError):
            direct("fedreg_sec", "<html><body>captcha</body></html>")
        with self.assertRaises(SourceError):
            direct("fedreg_sec", "[]")
        with self.assertRaises(SourceError):
            direct("dof_banxico", "<html></html>")
        self.assertEqual(direct("dof_banxico", '{"messageCode": 200, "Notas": []}'), [])
        self.assertEqual(direct("fedreg_sec", '{"count": 0, "results": []}'), [])


class FederalRegisterTest(unittest.TestCase):
    def test_sec_rules_and_proposals(self):
        rows = direct("fedreg_sec")
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows, sorted(rows, key=lambda r: r["published_at"], reverse=True))
        cat = by_title(rows, "Restructuring the Governance and Funding Model of the Consolidated Audit Trail")
        self.assertEqual(cat["regulator"], "SEC")
        self.assertEqual(cat["jurisdiction"], "US")
        self.assertEqual(cat["type"], "proposal")
        self.assertEqual(cat["ref"], "File No. S7-2026-40")
        self.assertEqual(cat["comment_close"], "2027-01-25")
        self.assertIsNone(cat["effective_on"], "the FR copies the publication date into effective_on of proposals")
        self.assertTrue(cat["significant"])
        self.assertEqual(cat["published_at"][:10], "2026-11-24")
        self.assertTrue(cat["url"].startswith("https://www.federalregister.gov/documents/2026/11/24/2026-23951/"))
        self.assertEqual(cat["doc_url"], "https://www.govinfo.gov/content/pkg/FR-2026-11-24/html/2026-23951.htm")
        self.assertTrue(cat["abstract"].startswith("Although the consolidated audit trail"))
        self.assertTrue(cat["summary"].startswith("Although the consolidated audit trail"))
        self.assertLessEqual(len(cat["summary"]), 300)
        self.assertEqual(cat["extra"]["document_number"], "2026-23951")
        self.assertEqual(cat["extra"]["agencies"], ["SEC"])
        self.assertEqual(cat["extra"]["via"], "Federal Register")
        self.assertTrue(cat["extra"]["pdf"].startswith("https://www.govinfo.gov/"))
        self.assertIn("File No. S7-2026-40", cat["extra"]["docket_ids"])

        joint = by_title(rows, "Form PF; Reporting Requirements for All Filers and Large Hedge Fund Advisers")
        self.assertEqual(joint["regulator"], "CFTC", "the first agency in the document's own order")
        self.assertEqual(joint["extra"]["agencies"], ["CFTC", "SEC"])
        self.assertEqual(joint["type"], "final")
        self.assertEqual(joint["effective_on"], "2026-09-03")
        self.assertEqual(joint["ref"], "File No. S7-22-22")

        deleg = by_title(rows, "Modernization of Delegations of Authority")
        self.assertEqual((deleg["type"], deleg["effective_on"], deleg["ref"]), ("final", "2026-07-26", "Release No. 33-11431"))
        self.assertIsNone(deleg["comment_close"])

        fdta = by_title(rows, "Financial Data Transparency Act Joint Data Standards")
        self.assertEqual(fdta["regulator"], "OCC", "Treasury yields to the bureau named with it")
        self.assertNotIn("UST", fdta["extra"]["agencies"])
        self.assertIn("SEC", fdta["extra"]["agencies"])
        self.assertTrue(fdta["significant"])
        self.assertEqual(fdta["effective_on"], "2026-10-01")

        corr = by_title(rows, "Interval Fund Modernization")
        self.assertEqual((corr["type"], corr["comment_close"]), ("proposal", "2026-12-04"))

    def test_open_comment_periods(self):
        rows = direct("fedreg_comments")
        self.assertEqual(len(rows), 4)
        self.assertFalse([t for t in titles(rows) if "Information Collection" in t], "Paperwork Reduction Act notices are dropped")
        rfi = by_title(rows, "Request for Information Regarding Information Technology Exams")
        self.assertEqual((rfi["regulator"], rfi["type"], rfi["ref"], rfi["comment_close"]),
                         ("FDIC", "consultation", "RIN 3064-ZA56", "2027-01-15"))
        cdd = by_title(rows, "Customer Due Diligence Requirements")
        self.assertEqual((cdd["regulator"], cdd["type"], cdd["comment_close"]), ("FINCEN", "proposal", "2027-01-19"))
        tprm = by_title(rows, "Proposed Third-Party Risk Management Guidance")
        self.assertEqual((tprm["regulator"], tprm["type"], tprm["ref"]), ("OCC", "consultation", "Docket ID OCC-2026-0793"))
        outbound = by_title(rows, "Outbound Investment Security Program Regulations")
        self.assertEqual((outbound["regulator"], outbound["ref"]), ("UST", "Docket No. TREAS-DO-2026-0595"))
        for r in rows:
            self.assertGreater(r["comment_close"], "2026-12-03")

    def test_treasury_feed_keeps_only_treasury_offices(self):
        rows = direct("fedreg_comments", feed=FEED["fedreg_ust"])
        self.assertEqual(titles(rows), ["Outbound Investment Security Program Regulations"])
        self.assertEqual(rows[0]["regulator"], "UST")

    def test_sro_filings(self):
        rows = direct("fedreg_sro")
        self.assertEqual(len(rows), 4)
        self.assertFalse([t for t in titles(rows) if "Fee Schedule" in t], "fee filings are denied")
        nyse = by_title(rows, "Self-Regulatory Organizations; NYSE Texas, Inc.")
        self.assertEqual((nyse["regulator"], nyse["type"], nyse["ref"]), ("SEC", "notice", "File No. SR-NYSETEX-2026-42"))
        self.assertEqual(nyse["extra"]["sro"], "NYSE Texas, Inc.")
        self.assertNotIn("action", nyse["extra"], "the FR puts a sentence of the body in `action` of SRO notices")
        finra = [r for r in rows if r["extra"].get("sro") == "Financial Industry Regulatory Authority, Inc."]
        self.assertEqual(len(finra), 2)
        self.assertEqual({r["regulator"] for r in finra}, {"FINRA"})
        self.assertEqual(sorted(r["type"] for r in finra), ["decision", "notice"])
        order = by_title(rows, "Order Granting Exemptive Relief")
        self.assertEqual((order["regulator"], order["type"], order["ref"]), ("SEC", "decision", "File No. 4-698"))
        self.assertNotIn("sro", order["extra"])


class AgencyListsTest(unittest.TestCase):
    def test_sec_rulemaking_table(self):
        rows = direct("sec_rulemaking")
        self.assertEqual(len(rows), 4)
        proxy = by_title(rows, "Supplement to Commission Guidance Regarding Proxy Voting")
        self.assertEqual(proxy["type"], "guidance")
        self.assertEqual(proxy["ref"], "Release No. IA-7041")
        self.assertEqual(proxy["url"], "https://www.sec.gov/rules-regulations/2026/12/ia-7041?release=IA-7041")
        self.assertEqual(proxy["published_at"], "2026-12-02T17:41:48Z")
        self.assertEqual(proxy["extra"]["division"], "Investment Management")
        self.assertEqual(proxy["extra"]["status"], "Interpretive Release")
        cat = by_title(rows, "Restructuring the Governance")
        self.assertEqual((cat["type"], cat["ref"]), ("proposal", "File No. S7-2026-40"))
        self.assertEqual(cat["url"], "https://www.sec.gov/rules-regulations/2026/11/s7-2026-40?release=34-106950")
        comp = by_title(rows, "Executive Compensation Disclosure Reform")
        self.assertEqual(comp["extra"]["releases"], ["33-11455", "34-106873", "IC-36385"])
        self.assertEqual(comp["summary"], "Proposed Rule · 33-11455, 34-106873, IC-36385 · Corporation Finance")
        quorum = by_title(rows, "Commission Quorum Requirement")
        self.assertEqual((quorum["type"], quorum["ref"]), ("final", "Release No. 34-106537"))

    def test_fed_sr_letters(self):
        rows = direct("fed_sr_letters")
        self.assertEqual(len(rows), 2, "the 2023 letter is older than the backfill window")
        sr = rows[0]
        self.assertEqual(sr["title"], "SR 26-10: Joint Statement of Supervisory Policy for Bank Secrecy Act Reporting in "
                                      "Response to a Service Disruption")
        self.assertEqual((sr["ref"], sr["type"]), ("SR 26-10", "guidance"))
        self.assertEqual(sr["url"], "https://www.federalreserve.gov/supervisionreg/srletters/SR2610.htm")
        self.assertEqual(sr["extra"]["series"], "SR Letters")
        self.assertEqual(rows[1]["ref"], "SR 26-8")

    def test_occ_bulletins(self):
        rows = direct("occ_bulletins")
        self.assertEqual(len(rows), 3)
        vc = by_title(rows, "Bank Activities: National Bank Investment in Venture Capital Funds")
        self.assertEqual(vc["ref"], "OCC Bulletin 2026-62")
        self.assertIn("Interpretive Letter 1199", vc["summary"])
        self.assertIn("national bank’s investment", vc["summary"], "Windows-1252 body decoded")
        tprm = by_title(rows, "Third-Party Risk Management")
        self.assertIn("Third Party Risk Management", tprm["extra"]["topics"])
        self.assertEqual(tprm["ref"], "OCC Bulletin 2026-57")

    def test_fdic_fils(self):
        rows = direct("fdic_fils")
        self.assertEqual(len(rows), 3)
        rfi = by_title(rows, "Request for Information Regarding Information Technology Exams")
        self.assertEqual(rfi["url"], "https://www.fdic.gov/news/financial-institution-letters/2026/"
                                     "request-information-regarding-information-technology-exams")
        self.assertTrue(rfi["extra"]["bulletin"].startswith("https://content.govdelivery.com/accounts/USFDIC/bulletins/"))
        self.assertTrue(rfi["summary"].startswith("The Federal Deposit Insurance Corporation today issued a request"))
        press = by_title(rows, "FDIC-Insured Institutions Reported Return on Assets")
        self.assertTrue(press["url"].startswith("https://content.govdelivery.com/accounts/USFDIC/bulletins/"),
                        "cross-posted press releases keep the bulletin link")
        ext = by_title(rows, "Extension of Comment Period for Proposed Third-Party Risk Management Guidance")
        self.assertEqual(ext["comment_close"], "2026-12-16")
        for r in rows:
            self.assertFalse(r["title"].startswith(("Financial Institution Letter", "Press Release")))
            self.assertNotRegex(r["summary"], r"Having trouble viewing|To update your preferences|Statement of Applicability")

    def test_treasury_press(self):
        rows = direct("ust_press")
        self.assertEqual(len(rows), 3)
        for r in rows:
            self.assertTrue(r["url"].startswith("https://content.govdelivery.com/accounts/USTREAS/bulletins/"))
        borrow = by_title(rows, "Treasury Announces Marketable Borrowing Estimates")
        self.assertIn("$618 billion in privately-held", borrow["summary"])
        self.assertTrue(by_title(rows, "READOUT:")["summary"].startswith("LONDON – Today, Secretary of the Treasury"))

    def test_ofac_actions(self):
        rows = direct("ofac_actions")
        self.assertEqual(len(rows), 3)
        self.assertFalse([t for t in titles(rows) if t.startswith("URL Correction")])
        sdn = by_title(rows, "OFAC SDN List Update: Iran-related Designation")
        self.assertEqual(sdn["type"], "enforcement")
        self.assertEqual(sdn["doc_url"], "https://ofac.treasury.gov/recent-actions/2026-12-02")
        self.assertTrue(sdn["url"].startswith("https://content.govdelivery.com/accounts/USTREAS/bulletins/"))
        self.assertTrue(sdn["summary"].startswith("Update to OFAC's list of Specially Designated Nationals"))
        self.assertEqual(by_title(rows, "Issuance of Amended Iran-related General License")["type"], "guidance")
        self.assertEqual(by_title(rows, "Settlement Agreement between")["type"], "enforcement")

    def test_finra_notices(self):
        rows = direct("finra_notices")
        self.assertEqual(len(rows), 3, "election notices are denied")
        rn = by_title(rows, "Regulatory Notice 26-25: Starting on December 6, 2026")
        self.assertEqual((rn["ref"], rn["type"]), ("Regulatory Notice 26-25", "guidance"))
        self.assertEqual(rn["url"], "https://www.finra.org/rules-guidance/notices/26-25")
        self.assertEqual(rn["published_at"][:10], "2026-11-30")
        self.assertFalse(rn["summary"].startswith("Summary"))
        info = by_title(rows, "Information Notice 11/25/26: FINRA is making available")
        self.assertEqual((info["ref"], info["type"]), (None, "notice"))


class CanadaMexicoTest(unittest.TestCase):
    def test_osfi(self):
        rows = direct("osfi_news")
        self.assertEqual(len(rows), 2, "public-pension reports, the Chief Actuary and 'save the date' notes are dropped")
        news = by_title(rows, "OSFI launches its Competitive Prudential Initiative")
        self.assertTrue(news["url"].startswith("https://www.osfi-bsif.gc.ca/en/news/osfi-launches-its-competitive-prudential"))
        self.assertEqual(news["published_at"][:10], "2026-11-19")
        guide = by_title(rows, "Revised Guideline for the Preparation of Actuarial Reports")
        self.assertEqual(guide["type"], "guidance")
        self.assertIn("/guidance-topic/", guide["url"])
        self.assertNotIn("@", json.dumps(rows), "the staff e-mail addresses of the description are never stored")

    def test_finance_canada(self):
        rows = direct("fin_canada")
        self.assertEqual(len(rows), 3)
        self.assertFalse([t for t in titles(rows) if "will visit Luxembourg" in t], "media advisories are dropped")
        self.assertFalse([t for t in titles(rows) if "forestry" in t], "not a financial-policy item (allow regex)")
        bank = by_title(rows, "Canada takes next steps in implementing the Consumer-Driven Banking Framework")
        self.assertTrue(bank["url"].startswith("https://www.canada.ca/en/department-finance/news/2026/11/"))
        self.assertTrue(bank["summary"].startswith("The Government of Canada is strengthening"))
        self.assertTrue(by_title(rows, "Minister Champagne introduces legislation to implement Budget 2026"))
        for r in rows:
            self.assertNotIn("localhost", r["url"])

    def test_finance_canada_speech(self):
        atom = ('<?xml version="1.0" encoding="UTF-8"?><feed xmlns="http://www.w3.org/2005/Atom"><entry>'
                '<title>Speech by the Minister of Finance on the economic and fiscal update</title>'
                '<link href="http://localhost:8181/x" rel="self"/><link href="https://www.canada.ca/en/department-finance/news/'
                '2026/12/speech.html"/><id>https://www.canada.ca/x</id><published>2026-12-02T10:00:00-05:00</published>'
                '<summary>Fiscal update remarks.</summary><category term="Speeches"/></entry></feed>')
        rows = direct("fin_canada", atom)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["type"], "speech")
        self.assertEqual(rows[0]["url"], "https://www.canada.ca/en/department-finance/news/2026/12/speech.html")

    def test_canada_gazette(self):
        rows = direct("cgaz_p1")
        self.assertEqual(titles(rows), ["Canada Gazette, Part I, November 30, 2026, volume 160, extra number 9",
                                        "Canada Gazette, Part I, November 28, 2026, volume 160, number 48"],
                         "the quarterly index and issues older than 45 days are dropped")
        self.assertEqual([r["ref"] for r in rows], ["C. Gaz. I, vol. 160, extra no. 9", "C. Gaz. I, vol. 160, no. 48"])
        self.assertEqual({r["type"] for r in rows}, {"notice"})
        self.assertEqual(rows[1]["url"], "https://gazette.gc.ca/rp-pr/p1/2026/2026-11-28/html/index-eng.html")

    def test_dof_general_provisions(self):
        rows = direct("dof_shcp_disp")
        self.assertEqual(len(rows), 2, "INFONAVIT provisions are not a finance issuer")
        top = rows[0]
        self.assertEqual(top["title"], "Disposiciones de carácter general aplicables a las redes de medios de disposición.")
        self.assertEqual((top["regulator"], top["jurisdiction"], top["type"]), ("SHCP", "MX", "final"))
        self.assertEqual(top["published_at"][:10], "2026-12-02", "dd-mm-yyyy, not mm-dd")
        self.assertTrue(top["url"].startswith("https://dof.gob.mx/nota_detalle.php?codigo=5806331&fecha=02"))
        self.assertEqual(top["summary"], "DOF · Secretaría de Hacienda y Crédito Público")
        self.assertEqual(top["extra"]["issuer"], "SECRETARIA DE HACIENDA Y CREDITO PUBLICO")

    def test_dof_resolutions(self):
        rows = direct("dof_shcp_res")
        self.assertEqual(titles(rows), ["Cuarta Resolución de Modificaciones a la Resolución Miscelánea Fiscal para 2026."],
                         "taxpayer-list Oficios are denied, other ministries dropped")

    def test_dof_banxico(self):
        rows = direct("dof_banxico")
        self.assertEqual(len(rows), 2)
        c15 = rows[0]
        self.assertEqual((c15["regulator"], c15["ref"], c15["type"]), ("BANXICO", "Circular 15/2026", "final"))
        self.assertEqual(c15["summary"], "DOF · Banco de México")
        self.assertEqual(rows[1]["ref"], "Circular 14/2026")
        # the same notes through the general-provisions feed also keep SHCP's insurance circular
        both = direct("dof_banxico", feed=FEED["dof_shcp_disp"])
        self.assertEqual(by_title(both, "Circular Modificatoria 5/26")["ref"], "Circular Modificatoria 5/26")
        self.assertEqual(by_title(both, "Circular Modificatoria 5/26")["regulator"], "SHCP")
        self.assertEqual(len(both), 3)

    def test_dof_types(self):
        notes = [{"codNota": 1, "titulo": "Proyecto de Norma sobre seguros.", "fecha": "01-12-2026",
                  "codOrgaDos": "SECRETARIA DE HACIENDA Y CREDITO PUBLICO"},
                 {"codNota": 2, "titulo": "Aviso por el que se da a conocer la tasa.", "fecha": "30-11-2026",
                  "codOrgaDos": "BANCO DE MEXICO"},
                 {"codNota": 3, "titulo": "Sin fecha", "fecha": "", "codOrgaDos": "BANCO DE MEXICO"}]
        rows = direct("dof_shcp_disp", json.dumps({"Notas": notes}))
        self.assertEqual([r["type"] for r in rows], ["proposal", "notice"])


class EndToEndTest(unittest.TestCase):
    """regulatory_feeds.parse through the assembled registry: one feed per parser (own and base ones)."""

    E2E = ("fedreg_sec", "sec_rulemaking", "fed_sr_letters", "occ_bulletins", "finra_notices", "fdic_fils", "osfi_news",
           "fin_canada", "cgaz_p1", "dof_banxico", "cftc_enforcement", "finra_news")

    def test_registry_parse(self):
        self.assertEqual({FEED[f]["parser"] for f in self.E2E}, set(M.PARSERS) | {"rss"})
        for fid in self.E2E:
            with self.subTest(feed=fid):
                f = R.by_id(fid)
                self.assertIs(f, FEED[fid], "the registry serves this module's entry")
                rows = R.parse(f, load(fid), NOW)
                self.assertTrue(rows)
                self.assertEqual([r["key"] for r in rows], [r["key"] for r in direct(fid)])
                self.assertEqual(rows, sorted(rows, key=lambda r: r["published_at"] or "", reverse=True))
                for r in rows:
                    self.assertRegex(r["key"], r"^[0-9a-f]{20}$")
                    self.assertTrue(r["title"])
                    self.assertTrue(r["url"].startswith("https://"), r["url"])
                    self.assertTrue(r["published_at"])
                    self.assertTrue(r["type"] is None or r["type"] in R.TYPES)
                    if f["text"] != "show":
                        self.assertIsNone(r["abstract"])

    def test_base_rss_feeds(self):
        cftc = R.parse(R.by_id("cftc_enforcement"), load("cftc_enforcement"), NOW)
        self.assertEqual(len(cftc), 3)
        self.assertEqual({r["type"] for r in cftc}, {"enforcement"})
        finra = R.parse(R.by_id("finra_news"), load("finra_news"), NOW)
        webull = by_title(finra, "FINRA Fines Webull $4.2 Million")
        self.assertEqual(webull["published_at"][:10], "2026-11-05", "two-digit years")
        self.assertTrue(webull["url"].startswith("https://www.finra.org/media-center/newsreleases/2026/"))


if __name__ == "__main__":
    unittest.main()
