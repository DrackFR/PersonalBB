from _isolation import TMP as _TMP  # noqa: F401  (pins temp state/data dirs before personalbb_worker is imported)

import json
import re
import unittest
from datetime import datetime, timezone
from pathlib import Path

from personalbb_worker.net import SourceError
from personalbb_worker.sources import regfeeds_apac as M
from personalbb_worker.sources import regulatory_feeds as R
from personalbb_worker.sources import research_feeds as rf

FIX = Path(__file__).resolve().parent / "fixtures" / "regs"
NOW = datetime(2026, 12, 3, 6, 30, tzinfo=timezone.utc)
ALL = [*M.FEEDS, *M.MAS_FEEDS]  # MAS_FEEDS: defined and tested, not registered until MAS answers live
FEED = {f["id"]: f for f in ALL}
OPEN_LICENCES = {R.PD, R.OGL, R.EUREUSE, R.GOVBR, R.BRPUB, R.CCBY}
LICENCES = OPEN_LICENCES | {R.CANADA, R.COPY, R.VIA_G}


def load(feed_id: str, ext: str) -> str:
    return rf.decode((FIX / f"{feed_id}.{ext}").read_bytes())


FIXTURES = {"hkma_consult": "xml", "hkma_press": "xml", "sfc_consult": "xml", "sfc_circulars": "xml", "asic_mr": "json",
            "asic_docs": "json", "apra_news": "html", "rba_mr": "xml", "jfsa_en": "xml", "rbi_notif": "xml", "rbnz_news": "xml",
            "bcbs_pubs": "html", "cpmi_pubs": "html", "fsb_all": "xml", "iosco_mr": "xml", "ifrs_news": "json",
            "ifrs_comment": "html", "imf_press": "xml"}


def direct(feed_id: str, text: str) -> list[dict]:
    """The module's own parser, deduped and sorted like regulatory_feeds.parse (which EndToEndTest runs through the
    assembled registry), so these tests do not depend on the other region modules."""
    f = FEED[feed_id]
    rows, seen = [], set()
    for r in M.PARSERS[f["parser"]](f, text, NOW):
        if r and r["key"] not in seen:
            seen.add(r["key"])
            rows.append(r)
    rows.sort(key=lambda r: r["published_at"] or "", reverse=True)
    return rows[:f["cap"]]


def rows_of(feed_id: str, ext: str) -> list[dict]:
    return direct(feed_id, load(feed_id, ext))


def by_title(rows: list[dict], start: str) -> dict:
    for r in rows:
        if r["title"].startswith(start):
            return r
    raise AssertionError(f"no row titled {start!r} in {[r['title'] for r in rows]}")


class RegistryShapeTest(unittest.TestCase):
    def test_every_feed_is_well_formed(self):
        ids = [f["id"] for f in ALL]
        self.assertEqual(len(ids), len(set(ids)), "duplicate ids")
        mirror_urls = {rf.FEED_BY_ID[m]["url"] for m in R.MIRRORS if m in rf.FEED_BY_ID}
        known = {**R.BASE_PARSERS, **M.PARSERS}
        for f in ALL:
            with self.subTest(feed=f["id"]):
                self.assertRegex(f["id"], r"^[a-z0-9_]+$")
                self.assertTrue(f["id"].startswith(f["regulator"].lower() + "_"), "id is prefixed by the regulator code")
                self.assertNotIn(f["id"], R.MIRRORS)
                self.assertTrue(f["url"].startswith("https://"))
                self.assertNotIn(f["url"], mirror_urls, "BI already polls this URL (mirror)")
                self.assertIn(f["jurisdiction"], R.JURISDICTIONS)
                self.assertIn(f["region"], ("APAC", "GLOBAL"))
                self.assertEqual(f["region"], R.JURISDICTIONS[f["jurisdiction"]][2])
                self.assertIn(f["parser"], known)
                self.assertIn(f["text"], R.TEXTS)
                self.assertTrue(f["type"] is None or f["type"] in R.TYPES)
                self.assertIn(f["licence"], LICENCES)
                if f["text"] == "show":
                    self.assertIn(f["licence"], OPEN_LICENCES, "text is shown only under a reuse licence")
                if f["licence"] == R.VIA_G:
                    self.assertEqual(f["text"], "none")
                self.assertGreaterEqual(f["poll"], 60)
                self.assertEqual(f["method"], "GET")
                self.assertTrue(f["regulator"] and f["publisher"] and f["name"])

    def test_parsers_are_prefixed_and_used(self):
        for name in M.PARSERS:
            self.assertTrue(name.startswith("ap_"), name)
        used = {f["parser"] for f in ALL}
        self.assertEqual(set(M.PARSERS) - used, set(), "a parser no feed uses")

    def test_core_feeds_per_jurisdiction(self):
        core: dict[str, int] = {}
        for f in M.FEEDS:
            if f["core"]:
                core[f["jurisdiction"]] = core.get(f["jurisdiction"], 0) + 1
        for j, n in core.items():
            self.assertLessEqual(n, 3, j)
        self.assertTrue({"HK", "AU", "IN", "JP", "GLOBAL"} <= set(core))

    def test_registry_assembles_with_this_module(self):
        for name, fn in M.PARSERS.items():
            self.assertIs(R.parsers()[name], fn)
        for f in M.FEEDS:
            self.assertIs(R.by_id(f["id"]), f)
        for f in M.MAS_FEEDS:
            self.assertIsNone(R.by_id(f["id"]), "MAS is registered only after a live fetch succeeds")

    def test_every_parser_has_a_fixture(self):
        for fid, ext in FIXTURES.items():
            self.assertTrue((FIX / f"{fid}.{ext}").is_file(), fid)
        for parser in M.PARSERS:
            if parser == "ap_mas":
                continue  # MAS answered an Akamai block page during the build: inline sample in MasTest
            with self.subTest(parser=parser):
                self.assertTrue(any(FEED[f]["parser"] == parser for f in FIXTURES), parser)


class EndToEndTest(unittest.TestCase):
    def test_regulatory_feeds_parse_on_every_fixture(self):
        """regulatory_feeds.parse (registry lookup, HTML guard, dedupe, sort, cap) gives the parser's rows."""
        for fid, ext in FIXTURES.items():
            with self.subTest(feed=fid):
                rows = R.parse(FEED[fid], load(fid, ext), NOW)
                self.assertGreater(len(rows), 0)
                self.assertEqual([r["key"] for r in rows], [r["key"] for r in rows_of(fid, ext)])
                for r in rows:
                    self.assertTrue(r["title"] and r["url"].startswith("https://"))
                    self.assertEqual(r["feed"], fid)
                    self.assertTrue(r["type"] is None or r["type"] in R.TYPES)
                    for k in ("comment_close", "effective_on"):
                        self.assertTrue(r[k] is None or re.fullmatch(r"\d{4}-\d{2}-\d{2}", r[k]))
                    if fid != "ifrs_comment":
                        self.assertRegex(r["published_at"] or "", r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2}Z)?$")  # a bare day when the source gives no time
                    if FEED[fid]["text"] != "show":
                        self.assertIsNone(r["abstract"])


class HelperTest(unittest.TestCase):
    def test_deadline_in(self):
        self.assertEqual(M.deadline_in("Technical amendment issued for comment by 14 January\n2027."), "2027-01-14")
        self.assertEqual(M.deadline_in("Comments due by 26 January 2027"), "2027-01-26")
        self.assertEqual(M.deadline_in("Interested parties should send their responses to the FSB by 5pm on 30 June 2026."), "2026-06-30")
        self.assertEqual(M.deadline_in("The consultation closes on Friday, 13 February 2027."), "2027-02-13")
        self.assertEqual(M.deadline_in("Submissions close on March 3, 2027"), "2027-03-03")
        self.assertIsNone(M.deadline_in("The Committee published a report on 30 June 2026."))
        self.assertIsNone(M.deadline_in(None))

    def test_effective_in(self):
        self.assertEqual(M.effective_in("These directions shall come into effect from July 1, 2027, or on such earlier date"), "2027-07-01")
        self.assertEqual(M.effective_in("Guidelines on Licensing for Payment Service Providers [PS-G01] (w.e.f 30 November 2026)"), "2026-11-30")
        self.assertIsNone(M.effective_in("These Directions shall come into force with immediate effect."))

    def test_consult_type(self):
        self.assertEqual(M.consult_type("SFC consults on enhancements to the retail fund code"), "consultation")
        self.assertEqual(M.consult_type("SFC concludes consultation on misleading names"), "final")
        self.assertEqual(M.consult_type("SFC to proceed with enhancements to Hong Kong's retail fund regime code", conclusions=True), "final")
        self.assertIsNone(M.consult_type("ASIC proceeds with civil penalty action against a lender"))
        self.assertEqual(M.consult_type("Exposure Draft: Nature-related Disclosures"), "consultation")
        self.assertIsNone(M.consult_type("ASIC sues Hannover Life"))

    def test_sydney_offset(self):
        self.assertEqual(M._asic_time("2026-12-03T16:35:00Z"), "2026-12-03T05:35:00Z")  # AEDT +11
        self.assertEqual(M._asic_time("2026-07-01T09:00:00Z"), "2026-06-30T23:00:00Z")  # AEST +10
        self.assertEqual(M._asic_time("2025-11-07T03:02:18Z", utc=True), "2025-11-07T03:02:18Z")
        self.assertIsNone(M._asic_time("0001-01-01T00:00:00Z"))

    def test_rbi_dates_are_india_time(self):
        self.assertEqual(rf.iso(rf.parse_date(M._rbi_date("Fri, 27 Nov 2026 20:45:00"))), "2026-11-27T15:15:00Z")
        self.assertEqual(M._rbi_date("Fri, 27 Nov 2026 20:45:00 GMT"), "Fri, 27 Nov 2026 20:45:00 GMT")


class ErrorTest(unittest.TestCase):
    HTML = "<!DOCTYPE html><html><head><title>Maintenance</title></head><body>Sorry, this service is currently unavailable.</body></html>"

    def test_html_instead_of_a_feed_raises(self):
        for fid in ("hkma_circulars", "sfc_press", "jfsa_en", "rbi_notif", "fsb_all", "imf_press"):
            with self.subTest(feed=fid), self.assertRaises(SourceError):
                direct(fid, self.HTML)

    def test_json_parsers_refuse_html_and_wrong_shapes(self):
        for fid in ("mas_consult", "asic_mr", "ifrs_news"):
            with self.subTest(feed=fid), self.assertRaises(SourceError):
                direct(fid, self.HTML)
        with self.assertRaises(SourceError):
            direct("mas_news", '{"error": "x"}')
        with self.assertRaises(SourceError):
            direct("ifrs_news", '{"items": []}')

    def test_html_lists_without_their_markup_raise(self):
        for fid in ("bcbs_pubs", "apra_news", "ifrs_comment"):
            with self.subTest(feed=fid), self.assertRaises(SourceError):
                direct(fid, self.HTML)


class MasTest(unittest.TestCase):
    """MAS's search API sat behind an Akamai block page ("Maintenance", 200) for the whole build session, so this
    sample is written from the field names the source survey recorded, not recorded from a live answer."""
    SAMPLE = {"responseHeader": {"status": 0}, "response": {"numFound": 431, "start": 0, "docs": [
        {"document_title_string_s": "Consultation Paper on Capital Treatment for Securitisation and Infrastructure Investments for Insurers",
         "page_url_s": "/regulation/consultations/2026/consultation-paper-on-capital-treatment-for-securitisation",
         "document_shortsummary_t": ["MAS seeks feedback on the capital treatment of securitisation exposures for insurers."],
         "mas_date_tdt": "2026-11-05T16:00:00Z", "mas_contenttype_s": "Consultations", "mas_consultationstatus_s": "Open",
         "masconsultation_closingdate_tdt": "2026-12-17T16:00:00Z", "masconsultation_consultationnumber_t": ["P012 - 2026"],
         "mas_sector_sm": ["Insurance"], "mas_focus_areas_sm": ["Capital"]},
        {"document_title_string_s": "Consultation Paper on Quantum-Safe Migration Guidance and Timelines for the Financial Sector",
         "page_url_s": "https://www.mas.gov.sg/regulation/consultations/2026/quantum-safe-migration", "mas_date_tdt": "2026-03-02T00:00:00Z",
         "mas_contenttype_s": "Consultations", "mas_consultationstatus_s": "Responded",
         "masconsultation_closingdate_tdt": "2026-04-02T00:00:00Z", "masconsultation_responsedate_tdt": "2026-10-20T16:00:00Z"},
        {"document_title_string_s": "Guidelines on Licensing for Payment Service Providers [PS-G01] (w.e.f 30 November 2026)",
         "page_url_s": "/regulation/guidelines/ps-g01-guidelines-on-licensing", "mas_date_tdt": "2026-11-30T00:00:00Z",
         "mas_contenttype_s": "Guidelines", "mas_sector_sm": ["Payments"]},
        {"document_title_string_s": "Regulation", "page_url_s": "/regulation", "mas_date_tdt": "2026-11-30T00:00:00Z",
         "mas_contenttype_s": "Pages"},
    ]}}

    def test_consultations_and_regulation(self):
        rows = direct("mas_consult", json.dumps(self.SAMPLE))
        self.assertEqual(len(rows), 3, "a 'Pages' entry is skipped")
        cp = by_title(rows, "Consultation Paper on Capital Treatment")
        self.assertEqual(cp["comment_close"], "2026-12-18", "midnight SGT stored as 16:00Z the day before")
        self.assertEqual(cp["type"], "consultation")
        self.assertEqual(cp["ref"], "P012 - 2026")
        self.assertEqual(cp["url"], "https://www.mas.gov.sg/regulation/consultations/2026/consultation-paper-on-capital-treatment-for-securitisation")
        self.assertEqual(cp["published_at"], "2026-11-06")  # 16:00Z = midnight in Singapore: the SGT day
        self.assertEqual(cp["extra"]["status"], "Open")
        self.assertIn("Insurance", cp["extra"]["topics"])
        self.assertTrue(cp["summary"].startswith("MAS seeks feedback"))
        done = by_title(rows, "Consultation Paper on Quantum-Safe")
        self.assertEqual(done["comment_close"], "2026-04-02")
        self.assertEqual(done["extra"]["response_date"], "2026-10-21")
        g = by_title(rows, "Guidelines on Licensing")
        self.assertEqual((g["type"], g["ref"], g["effective_on"]), ("guidance", "PS-G01", "2026-11-30"))
        self.assertIsNone(g["abstract"], "MAS terms: no stored text")


class HongKongTest(unittest.TestCase):
    def test_hkma_consultations(self):
        rows = rows_of("hkma_consult", "xml")
        self.assertEqual(len(rows), 4)
        r = rows[0]
        self.assertEqual(r["title"], 'Consultation on Revised SPM Module IC-1 "Risk Management Framework"')
        self.assertEqual(r["extra"]["enclosures"], ["SPM IC-1 Risk Management Framework (Consultation)"])
        self.assertEqual(r["ref"], "BRDR 20261127-3")
        self.assertEqual(r["doc_url"], "https://brdr.hkma.gov.hk/eng/doc-ldg/docId/getPdf/20261127-3-EN/20261127-3-EN.pdf")
        self.assertEqual(r["published_at"], "2026-11-27")  # 27 Nov 2026 00:00 +0800: the day alone
        self.assertEqual(r["type"], "consultation")
        self.assertEqual(by_title(rows, "Join consultation conclusions")["type"], "final")

    def test_hkma_press_denies_market_operations(self):
        titles = [r["title"] for r in rows_of("hkma_press", "xml")]
        self.assertEqual(len(titles), 2)
        self.assertIn("Launch of CMU Digital Asset Platform", titles)
        self.assertFalse(any(re.search(r"tender|Exchange Fund", t, re.I) for t in titles))

    def test_sfc(self):
        rows = rows_of("sfc_consult", "xml")
        self.assertEqual([r["ref"] for r in rows], ["26PR187", "26PR165", "26PR161"])
        self.assertTrue(all(r["type"] == "final" for r in rows), "conclusions and 'to proceed'")
        self.assertEqual(rows[0]["extra"]["text_api"], "https://apps.sfc.hk/edistributionWeb/api/news/content?refNo=26PR187&lang=EN")
        self.assertEqual(rows[0]["published_at"], "2026-11-06T09:01:47Z")
        circ = rows_of("sfc_circulars", "xml")
        self.assertEqual(circ[0]["title"], "Circular to Licensed Corporations, SFC-licensed Virtual Asset Service Providers and Associated "
                                           "Entities - Anti-Money Laundering / Counter-Financing of Terrorism — Webinar Materials")
        self.assertEqual(circ[0]["type"], "guidance")
        self.assertEqual(circ[0]["extra"]["text_api"], "https://apps.sfc.hk/edistributionWeb/api/circular/content?refNo=26EC81&lang=EN")
        self.assertIn("(1) FATF Statement", circ[1]["title"])


class AustraliaTest(unittest.TestCase):
    def test_asic_media_releases(self):
        rows = rows_of("asic_mr", "json")
        self.assertEqual(len(rows), 3)
        r = rows[0]
        self.assertEqual(r["ref"], "26-307MR")
        self.assertEqual(r["title"], "ASIC permanently bans Queensland-based former adviser Colin Kruger from providing financial services")
        self.assertEqual(r["published_at"], "2026-12-03T05:35:00Z", "Sydney wall clock labelled Z")
        self.assertEqual(r["type"], "enforcement")
        self.assertTrue(r["url"].startswith("https://asic.gov.au/about-asic/news-centre/find-a-media-release/2026-releases/26-307mr-"))
        self.assertEqual(r["extra"]["topics"], ["bannings and alerts"])
        self.assertIsNone(by_title(rows, "ASIC welcomes appointment")["type"], "mixed function: the classifier decides")

    def test_asic_documents(self):
        rows = rows_of("asic_docs", "json")
        self.assertEqual(len(rows), 4, "the form is skipped")
        cp = by_title(rows, "CP 392")
        self.assertEqual((cp["type"], cp["ref"], cp["comment_close"]), ("consultation", "CP-392", "2026-11-27"))
        self.assertEqual(cp["published_at"], "2026-10-11T22:59:19Z", "dated by page creation, not by the deadline")
        self.assertEqual(by_title(rows, "CS 76")["comment_close"], "2027-01-22")
        rep = by_title(rows, "REP 849")
        self.assertEqual((rep["type"], rep["published_at"], rep["comment_close"]), ("report", "2026-12-01T22:00:00Z", None))
        inst = by_title(rows, "ASIC Corporations (Annual and Half-year Reporting) Instrument 2026/468")
        self.assertEqual(inst["title"], "ASIC Corporations (Annual and Half-year Reporting) Instrument 2026/468", "(PDF … KB) cut")
        self.assertEqual((inst["type"], inst["published_at"]), ("final", "2026-09-17"))
        self.assertEqual(FEED["asic_docs"]["licence"], R.CCBY)

    def test_apra(self):
        rows = rows_of("apra_news", "html")
        self.assertEqual(len(rows), 4, "the statistics release is denied")
        self.assertFalse(any("statistics" in r["title"].lower() for r in rows))
        c = by_title(rows, "APRA consults on new reporting standard")
        self.assertEqual((c["type"], c["published_at"]), ("consultation", "2026-12-03"))
        self.assertTrue(c["summary"].startswith("APRA has released a consultation package"))
        self.assertEqual(c["extra"]["industry"], ["All industries"])
        self.assertEqual(by_title(rows, "APRA Letter to Industry")["type"], "guidance")
        self.assertTrue(c["url"].startswith("https://www.apra.gov.au/news-and-publications/"))

    def test_rba(self):
        (r,) = rows_of("rba_mr", "xml")
        self.assertEqual(r["ref"], "2026-31")
        self.assertTrue(r["summary"].startswith("The RBA has today designated"))
        self.assertEqual(r["published_at"], "2026-11-05T23:45:00Z")
        self.assertEqual(r["url"], "https://www.rba.gov.au/media-releases/2026/mr-26-31.html")


class JapanIndiaNzTest(unittest.TestCase):
    def test_jfsa(self):
        rows = rows_of("jfsa_en", "xml")
        self.assertEqual(len(rows), 10)
        r = rows[0]
        self.assertEqual((r["title"], r["cats"], r["type"]), ("FSA Weekly Review No.713 November 30, 2026", ["Publication"], "report"))
        self.assertEqual(r["published_at"], "2026-11-30T08:12:00Z")  # 17:12 JST
        self.assertEqual(by_title(rows, "Press Conference by KATAYAMA")["type"], "speech")
        self.assertEqual(by_title(rows, "Updated:Speeches")["type"], "speech")
        self.assertFalse(any(re.match(r"(Publication|International|Others|Securities|Press Conferences),", r["title"]) for r in rows))

    def test_rbi(self):
        rows = rows_of("rbi_notif", "xml")
        self.assertEqual(len(rows), 3)
        kyc = by_title(rows, "Reserve Bank of India (Payment Banks - Know Your Customer) Amendment Directions, 2026")
        self.assertEqual(kyc["ref"], "RBI/2026-27/316")
        self.assertEqual(kyc["effective_on"], "2027-07-01")
        self.assertEqual(kyc["published_at"], "2026-11-27T15:15:00Z", "20:45 IST")
        self.assertEqual(kyc["extra"]["circular_no"], "DoR.AML.REC.No.266/14-01-001/2026-27")
        self.assertTrue(kyc["summary"].startswith("The Reserve Bank has issued instructions"))
        self.assertEqual(kyc["type"], "final")
        self.assertFalse(kyc["significant"])
        self.assertIsNone(kyc["abstract"], "text 'brief': the notification text is not stored")
        ap = by_title(rows, "Compliance with Hon")
        self.assertEqual(ap["extra"]["circular_no"], "A.P. (DIR Series) Circular No. 29")

    def test_rbnz(self):
        rows = rows_of("rbnz_news", "xml")
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["published_at"], "2026-11-25")  # 25 Nov 00:00 +1300: the day alone
        self.assertTrue(rows[0]["summary"].startswith("New Zealand needs"))


class GlobalTest(unittest.TestCase):
    def test_bcbs(self):
        rows = rows_of("bcbs_pubs", "html")
        self.assertEqual(len(rows), 4)
        ta = by_title(rows, "Various technical amendments")
        self.assertEqual((ta["type"], ta["comment_close"], ta["published_at"]), ("consultation", "2027-01-14", "2026-11-30"))
        self.assertEqual(ta["extra"]["topics"], ["Liquidity risk"])
        self.assertEqual(ta["url"], "https://www.bis.org/publications/various-technical-amendments")
        std = by_title(rows, "Risk weight for the Inter-American")
        self.assertEqual((std["type"], std["significant"]), ("final", True))
        self.assertEqual(by_title(rows, "Principles for the sound management of third-party risk")["type"], "guidance")

    def test_cpmi(self):
        rows = rows_of("cpmi_pubs", "html")
        self.assertEqual(by_title(rows, "Enhancing cross-border payments")["ref"], "CPMI Briefs No 13")
        self.assertEqual(by_title(rows, "Cyber resilience toolkit")["type"], "consultation")
        self.assertEqual(by_title(rows, "FMIs’ management of general business risks")["type"], "final")

    def test_fsb_and_iosco(self):
        rows = rows_of("fsb_all", "xml")
        self.assertEqual(by_title(rows, "FSB publishes 2026 G-SIB list")["ref"], "18/2026")
        self.assertTrue(by_title(rows, "OTC Derivatives")["summary"].startswith("Final implementation progress report"))
        io = rows_of("iosco_mr", "xml")
        self.assertEqual(len(io), 3)
        self.assertEqual(io[0]["doc"], "pdf")
        self.assertEqual(io[0]["url"], "https://www.iosco.org/news/pdf/IOSCONEWS810.pdf")

    def test_ifrs(self):
        rows = rows_of("ifrs_news", "json")
        self.assertEqual(len(rows), 3, "Meeting and Update tiles are dropped")
        a = by_title(rows, "IASB extends consolidation exception")
        self.assertEqual((a["type"], a["extra"]["board"]), ("final", "IASB"))
        self.assertEqual(a["url"], "https://www.ifrs.org/news-and-events/news/2026/11/iasb-extends-consolidation-exception-for-eligible-smes")
        c = by_title(rows, "ISSB consults")
        self.assertEqual((c["type"], c["extra"]["board"], c["published_at"]), ("consultation", "ISSB", "2026-10-22"))
        tiles = rows_of("ifrs_comment", "html")
        self.assertEqual([(t["title"], t["comment_close"]) for t in tiles],
                         [("Request for Information: Post-implementation Review of IFRS 9—Hedge Accounting", "2027-01-26"),
                          ("Exposure Draft: Nature-related Disclosures", "2027-02-19")])
        self.assertTrue(all(t["type"] == "consultation" and t["published_at"] is None for t in tiles))
        self.assertTrue(tiles[1]["url"].startswith("https://www.ifrs.org/projects/work-plan/"))

    def test_imf_titles_via_google_news(self):
        rows = rows_of("imf_press", "xml")
        self.assertEqual(len(rows), 4)
        self.assertFalse(any(r["title"].endswith("| IMF") for r in rows))
        self.assertEqual(by_title(rows, "IMF Executive Board Concludes the 2026 Article IV Consultation with Sri Lanka")["type"], "decision")
        self.assertEqual(by_title(rows, "IMF Staff Concludes Visit to Uzbekistan")["type"], "press")
        self.assertEqual(FEED["imf_press"]["licence"], R.VIA_G)
        self.assertTrue(all(r["summary"] is None and r["abstract"] is None for r in rows))


if __name__ == "__main__":
    unittest.main()
