from _isolation import TMP as _TMP  # noqa: F401  (pins temp state/data dirs before personalbb_worker is imported)

import re
import unittest
from datetime import datetime, timezone
from pathlib import Path

from personalbb_worker.net import SourceError
from personalbb_worker.sources import regfeeds_eu as M
from personalbb_worker.sources import regulatory_feeds as R
from personalbb_worker.sources import research_feeds as rf

FIX = Path(__file__).resolve().parent / "fixtures" / "regs"
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
FEED = {f["id"]: f for f in M.FEEDS}
OPEN_LICENCES = {R.OGL, R.EUREUSE}
LICENCES = OPEN_LICENCES | {R.COPY}

# Trimmed real bodies, fetched through the worker on 2026-12-03 (2-5 items each).
FIXTURES = {"ec_finance": "xml", "ec_hys": "json", "fisma_news": "xml", "fisma_consult": "xml", "eurlex_proposals": "xml",
            "eurlex_ojl": "xml", "eba_news": "xml", "eba_consult": "html", "esma_consult": "html", "eiopa_pubs": "xml",
            "ssm_pubs": "xml", "srb_news": "xml", "ep_econ": "xml", "council_press": "xml", "fca_pubs": "xml",
            "fca_news": "xml", "pra_pubs": "xml", "hmt_consult": "json", "ofsi_news": "json", "cma_finance": "json",
            "finma_news": "xml"}
UNDATED = {"eurlex_proposals"}   # the EUR-Lex proposals feed has no pubDate: first_seen dates its rows


def load(feed_id: str, ext: str) -> str:
    return rf.decode((FIX / f"{feed_id}.{ext}").read_bytes())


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


def rows_of(feed_id: str) -> list[dict]:
    return direct(feed_id, load(feed_id, FIXTURES[feed_id]))


def by_title(rows: list[dict], start: str) -> dict:
    for r in rows:
        if r["title"].startswith(start):
            return r
    raise AssertionError(f"no row titled {start!r} in {[r['title'] for r in rows]}")


class RegistryShapeTest(unittest.TestCase):
    def test_every_feed_is_well_formed(self):
        ids = [f["id"] for f in M.FEEDS]
        self.assertEqual(len(ids), len(set(ids)), "duplicate ids")
        mirror_urls = {rf.FEED_BY_ID[m]["url"] for m in R.MIRRORS if m in rf.FEED_BY_ID}
        known = {**R.BASE_PARSERS, **M.PARSERS}
        for f in M.FEEDS:
            with self.subTest(feed=f["id"]):
                self.assertRegex(f["id"], r"^[a-z0-9_]+$")
                self.assertTrue(f["id"].startswith(f["regulator"].lower() + "_"), "id is prefixed by the regulator code")
                self.assertNotIn(f["id"], R.MIRRORS)
                self.assertNotIn(f["id"], rf.FEED_BY_ID, "same id as a BI feed")
                self.assertTrue(f["url"].startswith("https://"))
                self.assertNotIn(f["url"], mirror_urls, "BI already polls this URL (mirror)")
                self.assertIn(f["jurisdiction"], ("EU", "UK", "CH"))
                self.assertIn(f["jurisdiction"], R.JURISDICTIONS)
                self.assertEqual(f["region"], R.JURISDICTIONS[f["jurisdiction"]][2])
                self.assertIn(f["region"], ("EU", "UK"))
                self.assertIn(f["parser"], known)
                self.assertIn(f["text"], R.TEXTS)
                self.assertTrue(f["type"] is None or f["type"] in R.TYPES)
                self.assertIn(f["licence"], LICENCES)
                if f["text"] == "show":
                    self.assertIn(f["licence"], OPEN_LICENCES, "text is shown only under a reuse licence")
                self.assertGreaterEqual(f["poll"], 60)
                self.assertEqual(f["method"], "GET")
                self.assertTrue(f["regulator"] and f["publisher"] and f["name"])
                self.assertIn(f["lang"], ("en",))

    def test_no_url_is_polled_by_bi(self):
        """Not the same URL as any BI feed (mirrors or not), so an item is never fetched by both screens."""
        bi_urls = {f["url"] for f in rf.FEEDS}
        for f in M.FEEDS:
            self.assertNotIn(f["url"], bi_urls, f["id"])

    def test_parsers_are_prefixed_and_used(self):
        for name in M.PARSERS:
            self.assertTrue(name.startswith("eu_"), name)
        used = {f["parser"] for f in M.FEEDS}
        self.assertEqual(set(M.PARSERS) - used, set(), "a parser no feed uses")

    def test_core_feeds_per_jurisdiction(self):
        core: dict[str, int] = {}
        for f in M.FEEDS:
            if f["core"]:
                core[f["jurisdiction"]] = core.get(f["jurisdiction"], 0) + 1
        for j, n in core.items():
            self.assertLessEqual(n, 3, j)
        self.assertEqual(set(core), {"EU", "UK", "CH"})

    def test_registry_assembles_with_this_module(self):
        for name, fn in M.PARSERS.items():
            self.assertIs(R.parsers()[name], fn)
        for fid in FEED:
            self.assertIs(R.by_id(fid), FEED[fid])

    def test_every_parser_has_a_fixture(self):
        for fid, ext in FIXTURES.items():
            path = FIX / f"{fid}.{ext}"
            self.assertTrue(path.is_file(), fid)
            self.assertLessEqual(path.stat().st_size, 40_000, fid)
        for parser in M.PARSERS:
            with self.subTest(parser=parser):
                self.assertTrue(any(FEED[f]["parser"] == parser for f in FIXTURES), parser)


class EndToEndTest(unittest.TestCase):
    def test_regulatory_feeds_parse_on_every_fixture(self):
        """regulatory_feeds.parse (registry lookup, dedupe, sort, cap) gives the parser's rows."""
        for fid in FIXTURES:
            with self.subTest(feed=fid):
                rows = R.parse(FEED[fid], load(fid, FIXTURES[fid]), NOW)
                self.assertGreater(len(rows), 0)
                self.assertEqual([r["key"] for r in rows], [r["key"] for r in rows_of(fid)])
                for r in rows:
                    self.assertTrue(r["title"] and r["url"].startswith("https://"))
                    self.assertNotIn("​", r["title"])
                    self.assertNotRegex(r["url"], r"^https://[^/]+//")
                    self.assertEqual(r["feed"], fid)
                    self.assertTrue(r["type"] is None or r["type"] in R.TYPES)
                    for k in ("comment_close", "effective_on"):
                        self.assertTrue(r[k] is None or re.fullmatch(r"\d{4}-\d{2}-\d{2}", r[k]))
                    if fid in UNDATED:
                        self.assertIsNone(r["published_at"])
                    else:
                        self.assertRegex(r["published_at"] or "", r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2}Z)?$")  # a bare day when the source gives no time
                    if FEED[fid]["text"] != "show":
                        self.assertIsNone(r["abstract"])


class HelperTest(unittest.TestCase):
    def test_brussels_midnight(self):
        # The European Parliament and the press corner write a day as Brussels midnight in GMT.
        self.assertEqual(M.brussels_midnight("Tue, 01 Dec 2026 23:00:00 GMT"), "2026-12-02T00:00:00+01:00")
        self.assertEqual(M.brussels_midnight("Thu, 16 Jul 2026 22:00:00 GMT"), "2026-07-17T00:00:00+02:00")
        self.assertEqual(R.day_only(M.brussels_midnight("Thu, 16 Jul 2026 22:00:00 GMT")), "2026-07-17")
        for keep in ("Tue, 01 Dec 2026 15:26:55 GMT", "Thu, 16 Jul 2026 23:00:00 GMT", "", "not a date"):
            self.assertEqual(M.brussels_midnight(keep), keep)
        self.assertIn("2026-12-02", [r["published_at"] for r in rows_of("ep_econ")])  # 'Tue, 01 Dec 2026 23:00:00 GMT'
        self.assertEqual([r["published_at"] for r in rows_of("ec_finance")].count("2026-07-17"), 2)  # two at 22:00 GMT

    def test_deadline(self):
        self.assertEqual(M.deadline("Share your views by 20 January 2027.", "2026-11-01"), "2027-01-20")
        self.assertEqual(M.deadline("The consultation will close on Friday 26 February 2027."), "2027-02-26")
        self.assertEqual(M.deadline("The deadline for comments is 4 January 2027."), "2027-01-04")
        self.assertEqual(M.deadline("The consultation will go on until 15 January 2027."), "2027-01-15")
        self.assertEqual(M.deadline("The consultation runs from 4 November 2026 to 15 January 2027."), "2027-01-15")
        self.assertEqual(M.deadline("Responses are requested by January 22, 2027"), "2027-01-22")
        self.assertIsNone(M.deadline("We published the feedback on 3 March 2026."))
        # outside the plausible window of the publication date: an old date quoted in the text
        self.assertIsNone(M.deadline("Comments received by 1 March 2019 were considered.", "Wed, 02 Dec 2026 09:00:00 GMT"))

    def test_effective(self):
        self.assertEqual(M.effective("The rules enter into force on 1 July 2027.", "2026-12-01"), "2027-07-01")
        self.assertEqual(M.effective("The guidelines will apply from 30 January 2027."), "2027-01-30")
        self.assertEqual(M.effective("These changes come into effect on 2 June 2027."), "2027-06-02")
        self.assertIsNone(M.effective("The rules were consulted on in 2026."))

    def test_wall_clock_summer_time(self):
        self.assertEqual(M.wall_clock(2026, 12, 2, 9, 35), "2026-12-02T09:35:00+00:00")
        self.assertEqual(M.wall_clock(2026, 7, 1, 9, 0, base=1), "2026-07-01T09:00:00+02:00")
        self.assertEqual(M.wall_clock(2026, 1, 15, base=1), "2026-01-15T00:00:00+01:00")
        # 2026: summer time from Sunday 29 March to Sunday 25 October
        self.assertEqual(M.wall_clock(2026, 3, 28)[-6:], "+00:00")
        self.assertEqual(M.wall_clock(2026, 3, 29)[-6:], "+01:00")
        self.assertEqual(M.wall_clock(2026, 10, 24)[-6:], "+01:00")
        self.assertEqual(M.wall_clock(2026, 10, 25)[-6:], "+00:00")

    def test_uk_date(self):
        self.assertEqual(M._uk_date("Wednesday, December 2, 2026 - 09:35"), "2026-12-02T09:35:00+00:00")
        self.assertEqual(M._uk_date("Monday, June 1, 2026 - 10:00"), "2026-06-01T10:00:00+01:00")
        self.assertEqual(M._uk_date("Tue, 01 Dec 2026 10:00:00 GMT"), "Tue, 01 Dec 2026 10:00:00 GMT")
        self.assertEqual(M._uk_date(""), "")

    def test_link(self):
        self.assertEqual(M._link(" https://www.bankingsupervision.europa.eu//ecb/pub/pdf/x.en.pdf "),
                         "https://www.bankingsupervision.europa.eu/ecb/pub/pdf/x.en.pdf")
        self.assertEqual(M._link("https://eur-lex.europa.eu/./legal-content/EN/TXT/?uri=CELEX:32026R2625"),
                         "https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:32026R2625")
        self.assertEqual(M._link("https://ec.europa.eu/commission/presscorner/detail/en/IP_26_1637"),
                         "https://ec.europa.eu/commission/presscorner/detail/en/ip_26_1637")

    def test_hys_type(self):
        self.assertEqual(M._hys_type("PLANNING_WORKFLOW", "REG_DEL"), "consultation")
        self.assertEqual(M._hys_type("OPC_LAUNCHED", "PROP_REG"), "consultation")
        self.assertEqual(M._hys_type("ISC_WORKFLOW", "REG_IMPL"), "proposal")
        self.assertEqual(M._hys_type("ADOPTION_WORKFLOW", "PROP_DIR"), "proposal")
        self.assertEqual(M._hys_type("ADOPTION_WORKFLOW", "REG_DEL"), "final")
        self.assertEqual(M._hys_type("ADOPTION_WORKFLOW", "COMMUNIC"), "report")
        self.assertEqual(M._hys_type("INIT_PLANNED", "COMMUNIC"), "notice")
        self.assertIsNone(M._hys_type("", ""))


class ErrorTest(unittest.TestCase):
    HTML = "<!DOCTYPE html><html><head><title>Access denied</title></head><body><p>Blocked</p></body></html>"

    def test_html_instead_of_a_feed_raises(self):
        for fid in ("ec_finance", "fisma_news", "eurlex_ojl", "eba_news", "srb_news", "ep_econ", "council_press",
                    "fca_pubs", "pra_pubs", "finma_news"):
            with self.subTest(feed=fid):
                with self.assertRaises(SourceError):
                    R.parse(FEED[fid], self.HTML, NOW)

    def test_json_parsers_refuse_html_and_wrong_shapes(self):
        for fid in ("ec_hys", "hmt_consult", "cma_finance"):
            with self.subTest(feed=fid):
                with self.assertRaises(SourceError):
                    M.PARSERS[FEED[fid]["parser"]](FEED[fid], self.HTML, NOW)
                with self.assertRaises(SourceError):
                    M.PARSERS[FEED[fid]["parser"]](FEED[fid], '{"error": "rate limited"}', NOW)
                with self.assertRaises(SourceError):
                    M.PARSERS[FEED[fid]["parser"]](FEED[fid], "[]", NOW)

    def test_html_lists_without_their_markup_raise(self):
        for fid in ("eba_consult", "esma_consult"):
            with self.subTest(feed=fid):
                with self.assertRaises(SourceError):
                    R.parse(FEED[fid], self.HTML, NOW)

    def test_empty_feed_gives_no_rows(self):
        empty = '<?xml version="1.0"?><rss version="2.0"><channel><title>x</title></channel></rss>'
        self.assertEqual(R.parse(FEED["eba_news"], empty, NOW), [])
        self.assertEqual(R.parse(FEED["hmt_consult"], '{"results": [], "total": 0}', NOW), [])


class CommissionTest(unittest.TestCase):
    def test_press_corner(self):
        rows = rows_of("ec_finance")
        self.assertEqual(len(rows), 4)
        r = by_title(rows, "Commission sets up new EU Sanctions Office")
        self.assertEqual(r["ref"], "IP/26/2499")
        self.assertEqual(r["url"], "https://ec.europa.eu/commission/presscorner/detail/en/ip_26_2499")
        self.assertEqual(r["published_at"], "2026-11-18T11:36:36Z")
        self.assertEqual(r["extra"]["policy_areas"], ["FINSTAB"])
        self.assertTrue(r["summary"].startswith("Today, the Commission has created the EU Sanctions Office"))
        self.assertEqual(by_title(rows, "Questions and answers on the 21st package")["ref"], "QANDA/26/1686")
        self.assertEqual(by_title(rows, "Factsheet - A stronger Europe")["ref"], "FS/26/1672")
        for r in rows:
            self.assertFalse(r["summary"].startswith("European Commission"), r["summary"])
            self.assertEqual(r["feed"], "ec_finance")

    def test_have_your_say(self):
        rows = rows_of("ec_hys")
        self.assertEqual(len(rows), 5)
        r = by_title(rows, "Corporate sustainability reporting – limited assurance standards")
        self.assertEqual(r["type"], "consultation")
        self.assertEqual(r["comment_close"], "2027-01-18")
        self.assertEqual(r["ref"], "Ares(2026)9141299")
        self.assertEqual(r["url"], "https://ec.europa.eu/info/law/better-regulation/have-your-say/initiatives/19393_en")
        self.assertEqual(r["published_at"], "2026-11-12T10:34:00Z")
        self.assertEqual(r["summary"], "Delegated regulation · Call for evidence · feedback open 2026-11-12 – 2027-01-18")
        self.assertEqual(r["extra"]["feedback"], "OPEN")
        self.assertEqual(r["cats"], ["Banking and financial services"])
        self.assertFalse(r["significant"])
        draft = by_title(rows, "Regulatory technical standards on margin requirements")
        self.assertEqual((draft["type"], draft["comment_close"]), ("proposal", "2026-11-26"))
        planned = by_title(rows, "Savings and Investments Union - Mid-Term Review")
        self.assertEqual((planned["type"], planned["comment_close"]), ("notice", None))
        prop = by_title(rows, "EU financial system – rules on settlement finality")
        self.assertEqual((prop["type"], prop["ref"], prop["comment_close"]), ("proposal", "COM(2025)941", "2026-04-06"))
        self.assertTrue(prop["significant"])
        # two current statuses: the latest (Commission adoption of a communication) wins
        srmr = by_title(rows, "Banking Union – review of the bank crisis management")
        self.assertEqual((srmr["type"], srmr["comment_close"]), ("report", None))
        self.assertEqual(srmr["published_at"], "2026-03-06T09:24:10Z")
        self.assertEqual(srmr["extra"]["stage"], "ADOPTION_WORKFLOW")

    def test_dg_fisma(self):
        news = rows_of("fisma_news")
        self.assertEqual(len(news), 3)
        sp = by_title(news, "Speech by John Berrigan")
        self.assertEqual(sp["type"], "speech")
        self.assertEqual(sp["published_at"], "2026-05-13")
        self.assertEqual(sp["extra"]["node"], 1862)
        self.assertIn("EU banking union", sp["cats"])
        self.assertEqual(by_title(news, "Commission outlines measures")["url"],
                         "https://ec.europa.eu/commission/presscorner/detail/en/ip_26_1637")
        consult = rows_of("fisma_consult")
        self.assertEqual([r["type"] for r in consult], ["consultation", "consultation"])
        self.assertEqual(by_title(consult, "Targeted consultation on the review of MiCA")["extra"]["node"], 1849)

    def test_eurlex_official_journal(self):
        rows = rows_of("eurlex_ojl")
        self.assertEqual(len(rows), 2, "corrigendum, untranslated item and CFSP decision dropped")
        ecb = by_title(rows, "Decision (EU) 2026/2659 of the European Central Bank")
        self.assertEqual((ecb["type"], ecb["ref"]), ("final", "Decision (EU) 2026/2659"))
        self.assertEqual(ecb["extra"]["celex"], "32026D2659")
        self.assertEqual(ecb["extra"]["cellar"], "f1b91aca-edf0-11f1-a9c0-01aa75ed71a1")
        self.assertEqual(ecb["summary"], "Author: European Central Bank")
        self.assertIn("CELEX%3A32026D2659", ecb["url"])
        self.assertIn("/PDF", ecb["doc_url"])
        reg = by_title(rows, "Commission Implementing Regulation (EU) 2026/2625")
        self.assertEqual(reg["ref"], "Implementing Regulation (EU) 2026/2625")
        self.assertEqual(reg["published_at"], "2026-12-01")
        for r in rows:
            self.assertNotRegex(r["extra"]["celex"] or "", r"R\(\d+\)$")

    def test_eurlex_proposals(self):
        rows = rows_of("eurlex_proposals")
        self.assertEqual(sorted(r["ref"] for r in rows), ["COM(2026) 1052", "COM(2026) 610"], "the energy proposal is dropped")
        for r in rows:
            self.assertEqual(r["type"], "proposal")
            self.assertIsNone(r["published_at"])
            self.assertTrue(r["summary"].startswith("Author: European Commission"))


class AgenciesTest(unittest.TestCase):
    def test_eba_news(self):
        rows = rows_of("eba_news")
        self.assertEqual(len(rows), 3)
        r = by_title(rows, "Latest EBA MREL dashboard")
        self.assertEqual(r["published_at"], "2026-12-02T09:20:28Z")
        self.assertTrue(r["abstract"] and len(r["abstract"]) > 300, "text 'show': the whole description is the abstract")
        self.assertLessEqual(len(r["summary"]), 300)

    def test_eba_consultations(self):
        rows = rows_of("eba_consult")
        self.assertEqual([r["ref"] for r in rows], ["EBA/CP/2026/19", "EBA/CP/2026/18", "EBA/CP/2026/17"])
        r = rows[0]
        self.assertEqual(r["type"], "consultation")
        self.assertEqual(r["comment_close"], "2027-01-04", "window across the turn of the year")
        self.assertEqual(r["extra"]["opens"], "2026-09-25")
        self.assertEqual(r["published_at"], "2026-09-25", "the Brussels day, not the evening before in UTC")
        self.assertTrue(r["url"].startswith("https://www.eba.europa.eu/publications-and-media/events/"))
        self.assertEqual(rows[1]["comment_close"], "2026-12-31")

    def test_esma_consultations(self):
        rows = rows_of("esma_consult")
        self.assertEqual(len(rows), 3)
        r = by_title(rows, "Call for evidence on the CCP collateral tokenisation")
        self.assertEqual(r["ref"], "ESMA91-1505572268-4934")
        self.assertEqual(r["comment_close"], "2027-01-15")
        self.assertEqual(r["type"], "consultation")
        self.assertTrue(r["doc_url"].startswith("https://www.esma.europa.eu/sites/default/files/") and r["doc_url"].endswith(".pdf"))
        self.assertEqual(r["extra"]["opens"], "2026-10-09")
        self.assertTrue(r["extra"]["respond"])
        self.assertEqual(r["cats"], ["CCP"])
        p = by_title(rows, "Consultation on the update to the Guidelines on disclosure")
        self.assertEqual((p["ref"], p["comment_close"]), ("ESMA32-753890202-3085", "2026-11-09"))
        for r in rows:
            self.assertFalse((r["summary"] or "").startswith("ESMA invites comments"))

    def test_eiopa_publications(self):
        rows = rows_of("eiopa_pubs")
        self.assertEqual(len(rows), 3, "minutes denied")
        rep = by_title(rows, "Report on the prudential treatment of adaptation measures")
        self.assertEqual(rep["type"], "report")
        self.assertEqual(rep["extra"]["content_type"], "Report")
        self.assertTrue(rep["url"].endswith("_en"))
        gl = by_title(rows, "Revised Guidelines on classification of own funds")
        self.assertEqual(gl["type"], "guidance")
        self.assertIsNone(gl["updated_at"])
        old = by_title(rows, "Guidelines on ancillary own funds")
        self.assertTrue(old["extra"].get("edited"))
        self.assertEqual(old["updated_at"], "2026-11-25T09:13:51Z")
        self.assertEqual(old["extra"]["node"], 484)

    def test_ssm_publications(self):
        rows = rows_of("ssm_pubs")
        self.assertEqual(len(rows), 2, "list of supervised entities denied")
        r = by_title(rows, "Supervisory priorities 2027-29")
        self.assertEqual(r["url"], "https://www.bankingsupervision.europa.eu/framework/supervisory-policy/html/"
                                   "ssm.supervisory_priorities202611.en.html")
        self.assertEqual(r["published_at"], "2026-11-19T09:00:00Z")
        self.assertIsNone(r["abstract"])

    def test_srb(self):
        rows = rows_of("srb_news")
        self.assertEqual(len(rows), 2, "vacancy without a lead and procurement notice dropped")
        self.assertEqual(by_title(rows, "Keynote speech by SRB Chair")["type"], "speech")
        self.assertIsNone(by_title(rows, "Crisis readiness and simplification")["type"])


class ParliamentCouncilTest(unittest.TestCase):
    def test_ep_econ(self):
        rows = rows_of("ep_econ")
        self.assertEqual(len(rows), 2, "agenda and question to the ECB dropped")
        bri = by_title(rows, "Briefing - The economic and fiscal implications")
        self.assertEqual((bri["type"], bri["ref"]), ("report", "PE 795.841"))
        dr = by_title(rows, "DRAFT REPORT on Banking Union")
        self.assertEqual((dr["type"], dr["ref"]), ("report", "PE 798.614"), "own-initiative report, not legislation")
        self.assertEqual(dr["extra"]["ep_type"], "Draft report")
        self.assertNotIn("Source", dr["summary"])

    def test_council(self):
        rows = rows_of("council_press")
        self.assertEqual(len(rows), 2, "roadworthiness (off-topic) and media advisory (denied) dropped")
        sp = by_title(rows, "Speech by the President of the Eurogroup")
        self.assertEqual(sp["type"], "speech")
        self.assertIn("The euro", sp["extra"]["topics"])
        self.assertEqual(sp["published_at"], "2026-12-01T20:28:00Z")
        self.assertIsNone(sp["abstract"])


class UkTest(unittest.TestCase):
    def test_fca_publications(self):
        rows = rows_of("fca_pubs")
        self.assertEqual(len(rows), 3, "data pages dropped")
        ps = by_title(rows, "PS26/27")
        self.assertEqual((ps["type"], ps["ref"], ps["effective_on"]), ("final", "PS26/27", "2027-06-02"))
        self.assertEqual(ps["published_at"], "2026-12-02T09:35:00Z", "London wall clock, winter")
        self.assertTrue(ps["summary"].endswith("customer needs."), "standfirst only")
        self.assertEqual(ps["extra"]["category"], "Policy statements")
        dp = by_title(rows, "DP26/4")
        self.assertEqual((dp["type"], dp["ref"], dp["comment_close"]), ("consultation", "DP26/4", "2027-01-22"))
        cp = by_title(rows, "CP26/41")
        self.assertEqual((cp["type"], cp["ref"], cp["comment_close"]), ("consultation", "CP26/41", "2027-01-19"))

    def test_fca_news(self):
        rows = rows_of("fca_news")
        self.assertEqual(len(rows), 2, "firm administration notice denied")
        pr = by_title(rows, "Rapid growth exposes weaknesses")
        self.assertEqual(pr["comment_close"], "2027-01-26")
        self.assertEqual(pr["extra"]["category"], "Press Releases")
        self.assertEqual(by_title(rows, "The danger of waiting for certainty")["type"], "speech")

    def test_pra(self):
        rows = rows_of("pra_pubs")
        self.assertEqual(len(rows), 3, "Regulatory Digest denied")
        ps = by_title(rows, "PS22/26")
        self.assertEqual((ps["type"], ps["ref"]), ("final", "PS22/26"))
        self.assertEqual(ps["published_at"], "2026-12-01T10:00:00Z")
        cp = by_title(rows, "CP17/26 and GC26/9")
        self.assertEqual((cp["type"], cp["ref"]), ("consultation", "CP17/26"))
        self.assertEqual(cp["extra"]["refs"], ["CP17/26", "GC26/9"])
        self.assertEqual(by_title(rows, "Letter from David Bailey")["type"], "guidance")

    def test_hm_treasury_consultations(self):
        rows = rows_of("hmt_consult")
        self.assertEqual(len(rows), 3, "meeting minutes denied")
        out = by_title(rows, "IFRS 18 Exposure Draft")
        self.assertEqual((out["type"], out["comment_close"]), ("final", "2026-09-11"))
        self.assertEqual(out["extra"]["document_type"], "consultation_outcome")
        self.assertTrue(out["url"].startswith("https://www.gov.uk/government/consultations/"))
        self.assertTrue(out["abstract"] is None or isinstance(out["abstract"], str))
        op = by_title(rows, "Modernising taxation of foreign sovereign investments")
        self.assertEqual((op["type"], op["comment_close"]), ("consultation", "2027-01-20"))
        self.assertEqual(op["published_at"], "2026-10-28T13:32:00Z")
        pp = by_title(rows, "Clarifying limitation periods in the Consumer Credit Act 1974")
        self.assertEqual((pp["type"], pp["comment_close"]), (None, None))

    def test_ofsi(self):
        rows = rows_of("ofsi_news")
        self.assertEqual(len(rows), 1, "the 2025 news story is older than max_age_days")
        self.assertEqual(rows[0]["type"], "enforcement")
        self.assertEqual(FEED["ofsi_news"]["regulator"], "OFSI")
        old = R.parse(FEED["ofsi_news"], load("ofsi_news", "json"), datetime(2025, 6, 1, tzinfo=timezone.utc))
        self.assertIsNone(by_title(old, "Extreme Right Wing group sanctioned")["type"])

    def test_cma(self):
        rows = rows_of("cma_finance")
        self.assertEqual(len(rows), 3)
        m = by_title(rows, "The Brink’s Company / NCR Atleos Corporation merger inquiry")
        self.assertEqual(m["type"], "decision")
        self.assertEqual(m["extra"]["case_state"], "open")
        self.assertEqual(m["extra"]["opened"], "2026-05-20")
        self.assertEqual(m["updated_at"], "2026-11-26T14:00:42Z", "dated by its last update, after the opening")
        self.assertTrue(m["summary"].endswith("(case open)"))
        rb = by_title(rows, "Retail banking market investigation")
        self.assertEqual((rb["type"], rb["extra"]["case_state"], rb["extra"]["closed"]), ("report", "closed", "2017-02-02"))
        self.assertEqual(by_title(rows, "Referral of the proposed subsidy")["extra"]["case_type"], "sau-referral")


class SwitzerlandTest(unittest.TestCase):
    def test_finma(self):
        rows = rows_of("finma_news")
        self.assertEqual(len(rows), 3, "SECO sanctions notice dropped")
        self.assertEqual(by_title(rows, "FINMA Risk Monitor 2026 – a changing risk landscape")["type"], "speech")
        c = by_title(rows, "FINMA launches consultation on the partially revised Circular 2019/2")
        self.assertEqual((c["type"], c["ref"], c["comment_close"]), ("consultation", "FINMA Circular 2019/2", "2027-01-15"))
        self.assertEqual(c["published_at"], "2026-11-04T09:00:00Z")
        for r in rows:
            self.assertIsNone(r["abstract"], "text 'none'")
        self.assertEqual((FEED["finma_news"]["jurisdiction"], FEED["finma_news"]["region"]), ("CH", "EU"))


if __name__ == "__main__":
    unittest.main()
