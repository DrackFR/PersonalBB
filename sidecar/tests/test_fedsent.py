from _isolation import TMP as _TMP  # noqa: F401  (must come before personalbb_worker)

"""FEDS / BECO: the hawkish-dovish lexicon, the federalreserve.gov list and page parsers, the index assembly, the
background download and the hub (network patched: every page comes from FAKE below, trimmed from real answers)."""

import json
import threading
import time
import types
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, fedsent, store
from personalbb_worker import fedsent_lexicon as lex
from personalbb_worker.net import SourceError
from personalbb_worker.sources import fedfeeds

TODAY = date(2026, 12, 3)
RECESSION_HELPER = fedsent._recession_helper  # the real one (BecoTest patches it)
B = "https://www.federalreserve.gov"

CAL_PAGE = """<h4><a id="1">2026 FOMC Meetings</a></h4>
<div class="row fomc-meeting"><div class="fomc-meeting__month col-xs-5"><strong>October</strong></div>
<div class="fomc-meeting__date col-xs-4">27-28</div><div class="col-xs-12"><strong>Statement:</strong><br>
<a href="/monetarypolicy/files/monetary20261028a1.pdf">PDF</a> | <a href="/newsevents/pressreleases/monetary20261028a.htm">HTML</a><br>
<a href="/newsevents/pressreleases/monetary20261028a1.htm">Implementation Note</a></div>
<div class="col-xs-12 col-md-4 col-lg-4 fomc-meeting__minutes"><strong>Minutes:</strong><br>
<a href="/monetarypolicy/files/fomcminutes20261028.pdf">PDF</a> | <a href="/monetarypolicy/fomcminutes20261028.htm">HTML</a>
<br> (Released November 18, 2026)</div></div>
<div class="row fomc-meeting"><div class="fomc-meeting__month col-xs-5"><strong>September</strong></div>
<div class="fomc-meeting__date col-xs-4">15-16*</div><div class="col-xs-12"><strong>Statement:</strong><br>
<a href="/newsevents/pressreleases/monetary20260916a.htm">HTML</a><br>
<a href="/newsevents/pressreleases/monetary20260916b.htm">Statement on Longer-Run Goals and Monetary Policy Strategy</a></div>
<div class="fomc-meeting__minutes"><a href="/monetarypolicy/fomcminutes20260916.htm">HTML</a><br> (Released October 07, 2026)</div></div>
<h4><a id="2">2025 FOMC Meetings</a></h4>
<div class="row fomc-meeting"><div class="fomc-meeting__month"><strong>December</strong></div><div class="fomc-meeting__date">9-10</div>
<a href="/newsevents/pressreleases/monetary20251210a.htm">HTML</a>
<a href="/monetarypolicy/fomcminutes20251210.htm">HTML</a></div>
"""
HIST_2020 = """<p><a href="/newsevents/pressreleases/monetary20200129a.htm">Statement</a></p>
<p>Minutes (Released February 19, 2020):<br><a href="/monetarypolicy/fomcminutes20200129.htm">HTML</a></p>
<p><a href="/newsevents/pressreleases/monetary20200331a.htm">Press Release</a></p>
<p><a href="/newsevents/pressreleases/monetary20200827a.htm">Statement on Longer-Run Goals and Monetary Policy Strategy</a></p>"""
RSS_MONETARY = ("﻿<?xml version=\"1.0\" encoding=\"utf-8\" ?>\n<rss version=\"2.0\"><channel><title>FRB: Press Release - Monetary Policy</title>"
                "<item><title>Federal Reserve issues FOMC statement</title><link><![CDATA[https://www.federalreserve.gov/newsevents/pressreleases/monetary20261202a.htm]]></link>"
                "<pubDate><![CDATA[Wed, 02 Dec 2026 19:00:00 GMT]]></pubDate></item>"
                "<item><title>Minutes of the Federal Open Market Committee, October 27-28, 2026</title>"
                "<link><![CDATA[https://www.federalreserve.gov/newsevents/pressreleases/monetary20261118a.htm]]></link>"
                "<pubDate><![CDATA[Wed, 18 Nov 2026 19:00:00 GMT]]></pubDate></item>"
                "<item><title>Minutes of the Board&#39;s discount rate meetings on October 19 and October 28, 2026</title>"
                "<link><![CDATA[https://www.federalreserve.gov/newsevents/pressreleases/monetary20261124a.htm]]></link>"
                "<pubDate><![CDATA[Tue, 24 Nov 2026 19:00:00 GMT]]></pubDate></item></channel></rss>")
RSS_SPEECHES = ("<?xml version=\"1.0\"?><rss version=\"2.0\"><channel><title>FRB: Speeches</title>"
                "<item><title>Cook, The U.S. Economy in Global Context</title><link><![CDATA[https://www.federalreserve.gov/newsevents/speech/cook20261201a.htm]]></link>"
                "<pubDate><![CDATA[Tue, 01 Dec 2026 17:15:00 GMT]]></pubDate></item></channel></rss>")
RSS_TESTIMONY = "<?xml version=\"1.0\"?><rss version=\"2.0\"><channel><title>FRB: Testimony</title></channel></rss>"
ARCH_SPEECHES = "﻿\n" + json.dumps([
    {"d": "11/20/2026 12:15:00 PM", "t": "The U.S. Economy in Global Context", "s": "Governor Lisa D. Cook", "lo": "Santiago, Chile",
     "l": "/newsevents/speech/cook20261120a.htm"},
    {"d": "11/25/2026 7:25:00 AM", "t": "Modernizing Banking Supervision", "s": "Vice Chair for Supervision Michelle W. Bowman",
     "lo": "Bras&iacute;lia, Brazil", "l": "/newsevents/speech/bowman20261125a.htm"},
    {"d": "3/1/2018 9:00:00 AM", "t": "Old", "s": "Chairman Jerome H. Powell", "lo": "", "l": "/newsevents/speech/powell20180301a.htm"},
    {"updateDate": "Last update: November 25, 2026"},
])
ARCH_TESTIMONY = json.dumps([
    {"d": "7/14/2026 8:30:00 AM", "t": "Semiannual Monetary Policy Report to the Congress", "s": "Chairman Kevin Warsh",
     "lo": "Before the Committee on Financial Services", "l": "/newsevents/testimony/warsh20260714a.htm"}])


def statement_page(body: str, day: str = "October 28, 2026") -> str:
    # trimmed from monetary20261028a.htm: an unclosed <p class="releaseTime">, the share menu, the media line
    return f"""<html><body><div id="content"><div id="article">
<div class="heading col-xs-12 col-sm-8 col-md-8"><p class="article__time">{day}</p>
<h3 class="title">Federal Reserve issues FOMC statement</h3><p class="releaseTime">For release at 2:00 p.m. EDT
<ul class="list-unstyled"><li class="share btn-group"><a class='dropdown-toggle shareLink' href="#">Share</a>
<ul class="dropdown-menu shareDL__dropdown"><li class='shareDL__item'><a href="https://twitter.com/share?url=x">t</a></li></ul></li></ul></div>
<div class="col-xs-12 col-sm-8 col-md-8">{body}
<p>For media inquiries, please email <a href="/cdn-cgi/l/email-protection#0"><span class="__cf_email__">[email&#160;protected]</span></a> or call 202-452-2955.</p>
<p><a href="/newsevents/pressreleases/monetary20261028a1.htm">Implementation Note issued October 28, 2026</a></p>
</div></div><div class="row"><div id="lastUpdate" class="lastUpdate">Last Update: October 28, 2026</div></div></div></body></html>"""


MINUTES_PAGE = """<div id="content"><div id="article" class="col-xs-12 col-sm-8 col-md-9">
<h3>Minutes of the Federal Open Market Committee</h3>
<!-- Article Area -->
<p><strong>October 27&ndash;28, 2026</strong><br />A joint meeting of the Federal Open Market Committee was held.</p>
<p><strong>Staff Review of the Economic Situation</strong><br />
The information available at the time of the meeting indicated that inflation remained elevated.<a href="#fn2"><sup>2</sup></a></p>
<p><strong>Voting for this action: </strong>Kevin Warsh, John C. Williams.</p>
<p><strong>Voting against this action: </strong>Lisa D. Cook and Beth M. Hammack, who preferred to raise the target range for the federal funds rate by 1/4 percentage point at this meeting.</p>
<p><strong>Attendance</strong><br />Jerome H. Powell, Chair</p>
<p>Laura Lipscomb, Special Adviser to the Board</p>
<hr align="left" size="1" width="33%" />
<p><a name="fn1"></a>1. Footnote text. <a href="#f1">Return to text</a></p>
</div></div><div class='lastUpdate' id="lastUpdate">Last Update: November 18, 2026</div>"""

SPEECH_PAGE = """<div id="article"><div class="heading col-xs-12 col-sm-8 col-md-8">
<p class='article__time'>November 20, 2026</p><h3 class='title'><em>The U.S. Economy in Global Context</em></h3>
<p class="speaker"><a href="/aboutthefed/bios/board/cook.htm">Governor Lisa D. Cook</a></p>
<p class='location'>At the XXIX Annual Conference of the Central Bank of Chile, Santiago, Chile</p></div>
<div class="col-xs-12 col-sm-8 col-md-8"><p>Watch Live</p>
<p>Inflation has been above our 2 percent goal for more than five years.<a href="#fn1" title="footnote 1"><sup>1</sup></a> Upside risks to inflation have increased.</p>
<h4>The labor market</h4>
<p>The labor market remains tight. In my view it would be premature to cut rates.</p>
<hr align="left" size="1" width="33%" />
<p><a name="fn1"></a>1. The views expressed here are my own; rate cuts are not discussed. <a href="#f1">Return to text</a></p>
</div></div><div id="lastUpdate">Last Update</div>"""

QUIET_SPEECH = """<div id="article"><p class="speaker">Vice Chair for Supervision Michelle W. Bowman</p>
<div><p>Thank you for the opportunity to speak about banking supervision and the payment system.</p></div></div>
<div id="lastUpdate"></div>"""

FAKE = {
    fedfeeds.CALENDAR: CAL_PAGE,
    fedfeeds.HISTORICAL.format(year=2020): HIST_2020,
    fedfeeds.FEEDS["monetary"]: RSS_MONETARY,
    fedfeeds.FEEDS["speech"]: RSS_SPEECHES,
    fedfeeds.FEEDS["testimony"]: RSS_TESTIMONY,
    fedfeeds.ARCHIVES["speech"]: ARCH_SPEECHES,
    fedfeeds.ARCHIVES["testimony"]: ARCH_TESTIMONY,
    f"{B}/newsevents/pressreleases/monetary20261028a.htm": statement_page(
        "<p>The Committee decided to maintain the target range for the federal funds rate at 3-3/4 to 4 percent.</p>"
        "<p>Economic activity is expanding at a strong pace. Inflation remains elevated.</p>"),
    f"{B}/newsevents/pressreleases/monetary20261202a.htm": statement_page(
        "<p>Job gains have slowed, and the unemployment rate has edged up. Inflation has eased.</p>"
        "<p>The Committee decided to lower the target range for the federal funds rate by 1/4 percentage point.</p>",
        "December 2, 2026"),
    f"{B}/newsevents/pressreleases/monetary20260916a.htm": statement_page(
        "<p>Inflation has moved up and remains elevated. Upside risks to inflation have increased.</p>", "September 16, 2026"),
    f"{B}/newsevents/pressreleases/monetary20251210a.htm": statement_page(
        "<p>Downside risks to employment rose. The Committee decided to lower the target range for the federal funds rate.</p>",
        "December 10, 2025"),
    f"{B}/monetarypolicy/fomcminutes20261028.htm": MINUTES_PAGE,
    f"{B}/monetarypolicy/fomcminutes20260916.htm": MINUTES_PAGE,
    f"{B}/monetarypolicy/fomcminutes20251210.htm": MINUTES_PAGE,
    f"{B}/newsevents/speech/cook20261120a.htm": SPEECH_PAGE,
    f"{B}/newsevents/speech/cook20261201a.htm": SPEECH_PAGE,
    f"{B}/newsevents/speech/bowman20261125a.htm": QUIET_SPEECH,
    f"{B}/newsevents/testimony/warsh20260714a.htm": SPEECH_PAGE.replace("Governor Lisa D. Cook", "Chairman Kevin Warsh"),
}


def fake_get(url, source, timeout=60, headers=None):
    if url not in FAKE:
        raise SourceError(source, "HTTP 404")
    v = FAKE[url]
    return v.encode("utf-8") if isinstance(v, str) else v


def clear_kv():
    store.db().execute("DELETE FROM kv WHERE k LIKE 'fedsent:%' OR k LIKE 'beco:%'")
    store.db().commit()


class _Sync:
    """threading.Thread stand-in that runs the target at start() (the backfill readers, deterministic in tests)."""

    def __init__(self, target=None, name=None, daemon=None, args=()):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


# only fedsent's own threads run inline (a global threading.Thread patch would also run net's flusher loop inline)
SYNC_THREADING = types.SimpleNamespace(Thread=_Sync, Lock=threading.Lock, Event=threading.Event)


# ------------------------------------------------------------------ lexicon

class LexiconTest(unittest.TestCase):
    def score(self, text):
        return lex.score_sentence(text)

    def sides(self, text):
        return [(m["polarity"], m["weight"]) for m in self.score(text)["matches"]]

    def test_pairs_follow_the_topic(self):
        self.assertEqual(self.sides("Inflation remains elevated."), [("hawk", 1.0)])
        self.assertEqual(self.sides("The unemployment rate has edged up."), [("dove", 1.0)])
        self.assertEqual(self.sides("Unemployment remains low."), [("hawk", 1.0)])
        self.assertEqual(self.sides("Job gains have slowed."), [("dove", 1.0)])
        self.assertEqual(self.sides("Rising unemployment worries me."), [("dove", 1.0)])

    def test_negation_flips_and_goal_clauses_do_not(self):
        r = self.score("Inflation has not come down.")
        self.assertEqual((r["matches"][0]["polarity"], r["matches"][0]["negated"]), ("hawk", True))
        self.assertEqual(self.sides("Inflation is no longer elevated."), [("dove", 1.0)])
        self.assertEqual(self.sides("Inflation has yet to come down."), [("hawk", 1.0)])
        self.assertEqual(self.sides("There has been a lack of further progress toward the Committee’s 2 percent inflation objective."),
                         [("hawk", 1.0)])
        self.assertEqual(self.sides("It is important to ensure that those inflationary pressures do not intensify."), [("hawk", 1.0)])
        self.assertEqual(self.sides("We must make sure that inflation expectations do not become unanchored."), [("hawk", 1.5)])
        self.assertEqual(self.sides("They judged that policy was not sufficiently restrictive."), [("hawk", 1.5)])

    def test_intensity(self):
        self.assertEqual(self.sides("Inflation remains somewhat elevated."), [("hawk", 0.5)])
        self.assertEqual(self.sides("Inflation moved a little higher."), [("hawk", 0.5)])
        self.assertEqual(self.sides("Prices rose sharply."), [("hawk", 1.5)])

    def test_phrases_longest_wins_and_policy_moves(self):
        r = self.score("It would not be appropriate to reduce the target range until inflation is on track.")
        self.assertEqual([m["rule"] for m in r["matches"]][0], "premature_ease")
        self.assertEqual(r["matches"][0]["polarity"], "hawk")
        self.assertEqual(self.sides("The Committee decided to lower the target range for the federal funds rate."), [("dove", 2.0)])
        self.assertEqual(self.sides("Two members preferred to raise the target range for the federal funds rate."), [("hawk", 2.0)])
        self.assertEqual(self.sides("The Committee will continue reducing its holdings of Treasury securities."), [("hawk", 1.0)])
        self.assertEqual(self.sides("The Committee decided to slow the pace of decline of its securities holdings."), [("dove", 1.0)])
        self.assertEqual(self.sides("Financial conditions are too accommodative."), [("hawk", 1.5)])
        self.assertEqual(self.sides("Keeping policy overly restrictive could hurt."), [("dove", 1.5)])
        # "balance sheet runoff" after "pace of" is the slowing step, not the runoff itself (review finding 25)
        self.assertEqual(self.sides("It may soon be appropriate to slow the pace of balance sheet runoff."), [("dove", 1.0)])
        self.assertEqual(self.sides("Participants discussed the appropriate time to slow the pace of balance sheet runoff."),
                         [("dove", 1.0)])

    def test_standing_guidance_of_2022_and_2024(self):
        # verbatim statement wording: the 2024 hold guidance is hawkish, not "reduce the target range"; the 2022 hikes count
        r = self.score("The Committee does not expect it will be appropriate to reduce the target range until it has gained "
                       "greater confidence that inflation is moving sustainably toward 2 percent.")
        self.assertEqual([(m["rule"], m["polarity"], m["negated"]) for m in r["matches"]], [("premature_ease", "hawk", False)])
        self.assertEqual(self.sides("Rate cuts would be premature."), [("hawk", 2.0)])
        r = self.score("The Committee anticipates that ongoing increases in the target range will be appropriate.")
        self.assertEqual([(m["rule"], m["polarity"]) for m in r["matches"]], [("firming_more", "hawk")])

    def test_emphatic_negators_do_not_flip(self):
        for t in ("We will not hesitate to raise rates further if inflation stays elevated.",
                  "I would not rule out further rate increases.",
                  "There is no doubt that inflation remains too high.",
                  "I have little doubt that the labor market remains tight.",
                  "Not only has inflation remained high, it has broadened."):
            ms = self.score(t)["matches"]
            self.assertTrue(ms, t)
            self.assertEqual({(m["polarity"], m["negated"]) for m in ms}, {("hawk", False)}, t)
        r = self.score("We are not going to raise rates.")  # a real negation still flips
        self.assertEqual((r["matches"][0]["polarity"], r["matches"][0]["negated"]), ("dove", True))

    def test_a_new_clause_after_a_comma_ends_the_subject(self):
        r = self.score("The unemployment rate remained at 4.1 percent, and higher tariffs are pushing up prices.")
        self.assertFalse([m for m in r["matches"] if m["topic"] == "labor"])
        r = self.score("Inflation remains elevated, reflecting supply and demand imbalances related to the pandemic, "
                       "higher food and energy prices, and broader price pressures.")
        self.assertFalse([m for m in r["matches"] if m["topic"] == "growth"])
        self.assertIn(("inflation:up", "higher"), [(m["rule"], m["cue"]) for m in r["matches"] if m["kind"] == "pair"])
        r = self.score("Job gains, as reported by the BLS, have slowed.")   # an aside closed before the verb
        self.assertEqual([(m["rule"], m["polarity"]) for m in r["matches"]], [("labor:down", "dove")])

    def test_false_friends_are_ignored(self):
        for t in ("Productivity growth is strong.", "Asset prices rose sharply.", "Uncertainty remains elevated.",
                  "Business activity was supported by less restrictive regulations.", "When will the surge start, and when will it taper?",
                  "Firms invested in high-tech equipment.", "Revenue growth was below expectations."):
            self.assertEqual(self.score(t)["matches"], [], t)

    def test_contrast_coordination_and_modifiers_of_the_next_subject(self):
        self.assertEqual(self.sides("Inflation has eased over the past year but remains somewhat elevated."), [("dove", 1.0), ("hawk", 0.5)])
        self.assertEqual(self.sides("Growth and inflation have moderated."), [("dove", 1.0), ("dove", 1.0)])
        self.assertEqual(self.sides("Inflation is low, but uncertainty remains elevated."), [("dove", 1.0)])
        self.assertEqual(self.sides("The economy is strong, with low unemployment, solid consumer spending."),
                         [("hawk", 1.0), ("hawk", 1.0), ("hawk", 1.0)])

    def test_offsets_point_into_the_normalised_text(self):
        r = self.score("Voting against were Cook and Hammack, who preferred to raise the target range — and inflation remains elevated.")
        for m in r["matches"]:
            self.assertEqual(r["text"][m["start"]:m["end"]], m["text"])

    def test_document_scores(self):
        blocks = [{"text": "Staff Review", "h": True},
                  {"text": "Inflation remains elevated. Upside risks to inflation have increased. Job gains have slowed.", "h": False}]
        r = lex.score_blocks(blocks)
        self.assertEqual((r["hawk"], r["dove"]), (3.0, 1.0))
        self.assertEqual(r["score"], 0.5)                     # (3 − 1) / (3 + 1)
        self.assertEqual(r["words"], 13)                      # the heading is not counted
        self.assertAlmostEqual(r["net_per_1000"], 2 * 1000 / 13, places=3)
        self.assertEqual(r["sentences"][0], {"i": 0, "text": "Staff Review", "h": True, "hawk": 0.0, "dove": 0.0, "score": None, "matches": []})
        self.assertEqual(r["top_phrases"][0], {"text": "upside risks to inflation", "polarity": "hawk", "weight": 2.0, "n": 1})
        self.assertEqual(r["topics"]["inflation"]["score"], 1.0)
        self.assertEqual(r["topics"]["labor"]["score"], -1.0)
        self.assertIsNone(r["topics"]["balance_sheet"]["score"])
        empty = lex.score_text("Thank you for having me.")
        self.assertIsNone(empty["score"])
        self.assertEqual(empty["net_per_1000"], 0.0)

    def test_sentences(self):
        self.assertEqual(lex.split_sentences("The U.S. economy grew. Mr. Powell spoke in Sept. last year. “Prices rose.” Next."),
                         ["The U.S. economy grew.", "Mr. Powell spoke in Sept. last year.", '"Prices rose."', "Next."])

    def test_describe_lists_every_rule(self):
        d = lex.describe()
        self.assertEqual(d["version"], lex.VERSION)
        self.assertEqual(len(d["phrases"]), len(lex.PHRASES))
        self.assertTrue(all(p["polarity"] in ("hawk", "dove") for p in d["phrases"]))


# ------------------------------------------------------------------ federalreserve.gov parsers

class FeedsParseTest(unittest.TestCase):
    def test_calendar_page(self):
        rows = {r["url"]: r for r in fedfeeds.parse_fomc_page(CAL_PAGE)}
        st = rows[f"{B}/newsevents/pressreleases/monetary20261028a.htm"]
        self.assertEqual((st["kind"], st["date"], st["speaker"]), ("statement", "2026-10-28", "FOMC"))
        mi = rows[f"{B}/monetarypolicy/fomcminutes20261028.htm"]
        self.assertEqual((mi["kind"], mi["date"], mi["meeting"]), ("minutes", "2026-11-18", "2026-10-28"))
        self.assertEqual(rows[f"{B}/monetarypolicy/fomcminutes20260916.htm"]["date"], "2026-10-07")
        self.assertNotIn(f"{B}/newsevents/pressreleases/monetary20260916b.htm", rows)  # longer-run goals: not a statement
        est = rows[f"{B}/monetarypolicy/fomcminutes20251210.htm"]  # no "Released" note: meeting + 21 days, flagged
        self.assertEqual((est["date"], est.get("date_estimated")), ("2025-12-31", True))

    def test_historical_page_keeps_only_statements(self):
        rows = fedfeeds.parse_fomc_page(HIST_2020, historical=True)
        self.assertEqual(sorted((r["kind"], r["date"]) for r in rows), [("minutes", "2020-02-19"), ("statement", "2020-01-29")])

    def test_rss(self):
        items = fedfeeds.parse_rss(RSS_MONETARY.encode("utf-8"))
        self.assertEqual(len(items), 3)
        self.assertEqual(items[2]["title"], "Minutes of the Board's discount rate meetings on October 19 and October 28, 2026")
        fomc = fedfeeds.rss_fomc(items)
        self.assertEqual([(r["kind"], r["date"]) for r in fomc], [("statement", "2026-12-02"), ("minutes", "2026-11-18")])
        self.assertEqual(fomc[1]["url"], f"{B}/monetarypolicy/fomcminutes20261028.htm")
        with self.assertRaises(SourceError):
            fedfeeds.parse_rss(b"<html>blocked</html>")

    def test_archive_and_speakers(self):
        rows = fedfeeds.parse_archive(ARCH_SPEECHES.encode("utf-8"), "speech", since_year=2019)
        self.assertEqual(len(rows), 2)  # the 2018 item and the updateDate record are left out
        bow = next(r for r in rows if "bowman" in r["url"])
        self.assertEqual((bow["speaker"], bow["role"], bow["location"], bow["date"]),
                         ("Michelle W. Bowman", "Vice Chair for Supervision", "Brasília, Brazil", "2026-11-25"))
        self.assertEqual(fedfeeds.split_speaker("Randall D. Guynn, Director, Division of Supervision and Regulation"),
                         ("Randall D. Guynn", "Director, Division of Supervision and Regulation"))
        self.assertEqual(fedfeeds.split_speaker("Chairman Kevin Warsh"), ("Kevin Warsh", "Chairman"))
        # a longer title is stripped whole, so one official stays one row (review finding 28)
        self.assertEqual(fedfeeds.split_speaker("Chair Pro Tempore Jerome H. Powell"), ("Jerome H. Powell", "Chair Pro Tempore"))
        self.assertEqual(fedfeeds.split_speaker("Vice Chairman for Supervision and Chair of the Financial Stability Board Randal K. Quarles"),
                         ("Randal K. Quarles", "Vice Chairman for Supervision and Chair of the Financial Stability Board"))
        talks = fedfeeds.rss_talks(fedfeeds.parse_rss(RSS_SPEECHES), "speech", {"cook": "Lisa D. Cook"})
        self.assertEqual((talks[0]["speaker"], talks[0]["title"], talks[0]["date"]), ("Lisa D. Cook", "The U.S. Economy in Global Context", "2026-12-01"))
        with self.assertRaises(SourceError):
            fedfeeds.parse_archive(b"not json", "speech")

    def test_minutes_title_and_urls(self):
        self.assertEqual(fedfeeds.minutes_meeting("Minutes of the Federal Open Market Committee, October 27-28, 2026"), "2026-10-28")
        self.assertEqual(fedfeeds.minutes_meeting("Minutes of the Federal Open Market Committee, April 30-May 1, 2024"), "2024-05-01")
        self.assertEqual(fedfeeds.check_url("http://www.federalreserve.gov/newsevents/speech/cook20261120a.htm?x=1#top"),
                         f"{B}/newsevents/speech/cook20261120a.htm")
        self.assertEqual(fedfeeds.check_url("/monetarypolicy/fomcminutes20261028.htm"), f"{B}/monetarypolicy/fomcminutes20261028.htm")
        for bad in ("https://evil.example.com/newsevents/speech/cook20261120a.htm", f"{B}/monetarypolicy/fomccalendars.htm",
                    f"{B}/newsevents/speech/../../etc.htm", ""):
            with self.assertRaises(ValueError):
                fedfeeds.check_url(bad)

    def test_statement_page(self):
        d = fedfeeds.parse_document(FAKE[f"{B}/newsevents/pressreleases/monetary20261028a.htm"])
        self.assertEqual((d["title"], d["date_text"]), ("Federal Reserve issues FOMC statement", "October 28, 2026"))
        self.assertEqual([b["text"] for b in d["blocks"]], [
            "The Committee decided to maintain the target range for the federal funds rate at 3-3/4 to 4 percent.",
            "Economic activity is expanding at a strong pace. Inflation remains elevated."])

    def test_minutes_page(self):
        d = fedfeeds.parse_document(MINUTES_PAGE)
        self.assertEqual(d["title"], "Minutes of the Federal Open Market Committee")
        self.assertEqual([(b["text"][:40], b["h"]) for b in d["blocks"]], [
            ("October 27–28, 2026", True), ("A joint meeting of the Federal Open Mark", False),
            ("Staff Review of the Economic Situation", True), ("The information available at the time of", False),
            ("Voting for this action: Kevin Warsh, Joh", False), ("Voting against this action: Lisa D. Cook", False)])
        self.assertTrue(d["blocks"][3]["text"].endswith("remained elevated."))  # footnote marker dropped

    def test_speech_page(self):
        d = fedfeeds.parse_document(SPEECH_PAGE)
        self.assertEqual((d["title"], d["speaker_raw"]), ("The U.S. Economy in Global Context", "Governor Lisa D. Cook"))
        self.assertTrue(d["location"].startswith("At the XXIX Annual Conference"))
        texts = [b["text"] for b in d["blocks"]]
        self.assertEqual(texts[1], "The labor market")
        self.assertNotIn("Watch Live", texts)
        self.assertFalse(any("views expressed" in t for t in texts))  # footnotes after the rule are cut


# ------------------------------------------------------------------ assembly, backfill, routes

class FedsentRouteTest(unittest.TestCase):
    def setUp(self):
        clear_kv()
        fedsent._queue.clear()
        fedsent._queued.clear()
        fedsent._failed_at.clear()
        fedsent._workers[0] = 0
        fedsent._bf.update(state="idle", done=0, failed=0, started_at=None, ended_at=None, last_error=None)
        self.patches = [mock.patch.object(fedfeeds, "get_bytes", side_effect=fake_get), mock.patch.object(config, "MODE", "live"),
                        mock.patch.object(fedsent, "threading", SYNC_THREADING), mock.patch.object(fedsent, "BACKFILL_PAUSE", 0)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_catalogue_merges_calendar_feed_and_archive(self):
        rows, meta = fedfeeds.catalogue(date(2025, 1, 1), TODAY, today=TODAY)
        kinds = [(r["date"], r["kind"]) for r in rows]
        self.assertEqual(kinds[:3], [("2026-12-02", "statement"), ("2026-12-01", "speech"), ("2026-11-25", "speech")])
        self.assertIn(("2026-11-18", "minutes"), kinds)
        self.assertIn(("2026-07-14", "testimony"), kinds)
        self.assertEqual(meta["errors"], {})
        cook = next(r for r in rows if r["url"].endswith("cook20261201a.htm"))
        self.assertEqual(cook["speaker"], "Lisa D. Cook")  # full name from the archive's surname map
        # an older window reads the historical pages; a missing year is an error, not a crash
        rows, meta = fedfeeds.catalogue(date(2019, 1, 1), date(2020, 12, 31), ("statement", "minutes"), today=TODAY)
        self.assertEqual([r["date"] for r in rows], ["2020-02-19", "2020-01-29"])
        self.assertIn("FOMC 2019", meta["errors"])
        # speeches older than 7 years are listed too: from= accepts 2006 on (review finding 27)
        rows, meta = fedfeeds.catalogue(date(2018, 1, 1), date(2018, 12, 31), ("speech",), today=TODAY)
        self.assertEqual([(r["date"], r["speaker"]) for r in rows], [("2018-03-01", "Jerome H. Powell")])
        self.assertEqual(meta["errors"], {})

    def test_read_only_then_backfill(self):
        r = fedsent.h_fedsent({"from": "2025-06-01", "to": "2026-12-03"})
        self.assertEqual((r["status"], r["counts"]["scored"], r["index"]), ("partial", 0, []))
        self.assertEqual(r["pending"], r["counts"]["listed"])
        self.assertTrue(all(d["score"] is None and not d["scored"] for d in r["documents"]))  # missing never becomes zero
        r = fedsent.h_fedsent({"from": "2025-06-01", "to": "2026-12-03", "backfill": "1"})
        self.assertEqual(fedsent.backfill_state()["state"], "done")
        r = fedsent.h_fedsent({"from": "2025-06-01", "to": "2026-12-03"})
        self.assertEqual((r["status"], r["pending"]), ("ready", 0))
        docs = {d["url"]: d for d in r["documents"]}
        st = docs[f"{B}/newsevents/pressreleases/monetary20261202a.htm"]
        self.assertEqual((st["score"], st["hawk"], st["dove"], st["in_index"]), (-1.0, 0.0, 5.0, True))
        quiet = docs[f"{B}/newsevents/speech/bowman20261125a.htm"]
        self.assertEqual((quiet["score"], quiet["hits"], quiet["in_index"]), (None, 0, False))
        # the trimmed pages: 6 FOMC pages with 2 cues each (below min_hits=3) and the quiet supervision speech
        self.assertEqual((r["counts"]["no_signal"], r["counts"]["in_index"]), (7, 4))
        r = fedsent.h_fedsent({"from": "2025-06-01", "to": "2026-12-03", "min_hits": "1"})
        self.assertEqual((r["counts"]["no_signal"], r["counts"]["in_index"], r["min_hits"]), (1, 10, 1))
        self.assertEqual(r["lexicon_version"], lex.VERSION)
        # the index: oldest first, rolling mean over 90 days of every point up to that day
        pts = r["index"]
        self.assertEqual(pts, sorted(pts, key=lambda p: (p["date"], p["url"])))
        last = pts[-1]
        self.assertEqual((last["date"], last["kind"], last["score"]), ("2026-12-02", "statement", -1.0))
        window = [p["score"] for p in pts if "2026-09-03" < p["date"] <= "2026-12-02"]
        self.assertAlmostEqual(last["rolling"], sum(window) / len(window), places=3)
        # speakers: titles stripped, testimony included, FOMC documents not
        names = {s["speaker"]: s for s in r["by_speaker"]}
        self.assertEqual(set(names), {"Lisa D. Cook", "Kevin Warsh"})
        self.assertEqual(names["Lisa D. Cook"]["n"], 2)
        h = r["headline"]
        self.assertEqual(h["last_statement"]["date"], "2026-12-02")
        self.assertEqual(h["window_days"], 90)

    def test_kind_filter_and_validation(self):
        fedsent.h_fedsent({"from": "2025-06-01", "to": "2026-12-03", "backfill": "1"})
        r = fedsent.h_fedsent({"from": "2025-06-01", "to": "2026-12-03", "kind": "statement,minutes"})
        self.assertEqual({d["kind"] for d in r["documents"]}, {"statement", "minutes"})
        self.assertEqual(r["by_speaker"], [])
        for q in ({"kind": "tweets"}, {"from": "2026-12-01", "to": "2026-01-01"}, {"from": "2010-01-01", "to": "2026-12-01"},
                  {"window": "3"}, {"from": "yesterday"}):
            with self.assertRaises(ValueError, msg=str(q)):
                fedsent.h_fedsent(q)

    def test_failed_pages_are_counted_and_not_retried_at_once(self):
        FAKE_MISSING = f"{B}/newsevents/speech/nobody20261130a.htm"
        st = fedsent.start_backfill([FAKE_MISSING])
        self.assertEqual((st["failed"], st["state"]), (1, "done"))
        self.assertIn("404", st["last_error"])
        again = fedsent.start_backfill([FAKE_MISSING])
        self.assertEqual(again["queued"], 0)  # within BACKFILL_RETRY: not queued again

    def test_fixtures_mode_does_not_download(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            self.assertEqual(fedsent.start_backfill([f"{B}/newsevents/speech/cook20261120a.htm"]), {"state": "off"})

    def test_doc_route_and_lexicon_route(self):
        d = fedsent.h_fedsent_doc({"url": f"{B}/newsevents/speech/cook20261120a.htm"})
        self.assertEqual((d["kind"], d["date"], d["speaker"], d["role"]), ("speech", "2026-11-20", "Lisa D. Cook", "Governor"))
        self.assertGreater(d["hawk"], 0)
        for s in d["sentences"]:
            for m in s["matches"]:
                self.assertEqual(s["text"][m["start"]:m["end"]], m["text"])
        rules = {m["rule"] for s in d["sentences"] for m in s["matches"]}
        self.assertTrue({"infl_upside_risk", "premature_ease"} <= rules)
        mins = fedsent.h_fedsent_doc({"url": f"{B}/monetarypolicy/fomcminutes20261028.htm"})
        self.assertEqual((mins["kind"], mins["meeting"], mins["date"], mins["speaker"]), ("minutes", "2026-10-28", None, "FOMC"))
        with self.assertRaises(ValueError):
            fedsent.h_fedsent_doc({"url": "https://example.com/x.htm"})
        lx = fedsent.h_fedsent_lexicon({})
        self.assertEqual(lx["version"], lex.VERSION)
        self.assertIn("en", lx["method"])

    def test_new_lexicon_rescores_from_the_cached_text(self):
        fedsent.h_fedsent({"from": "2026-10-01", "to": "2026-12-03", "kind": "statement", "backfill": "1"})
        no_net = mock.patch.object(fedfeeds, "get_bytes", side_effect=AssertionError("no download for a rescore"))
        with mock.patch.object(lex, "VERSION", "feds-lex-test"), no_net:
            r = fedsent.build(date(2026, 10, 1), date(2026, 12, 3), ("statement",), today=TODAY)
        self.assertEqual(r["counts"]["scored"], r["counts"]["listed"])
        # past the request's budget the rest is scored by the readers from the cached text, never downloaded
        store.db().execute("DELETE FROM kv WHERE k LIKE 'fedsent:sum:%'")
        store.db().commit()
        with mock.patch.object(fedsent, "RESCORE_BUDGET", 0), no_net, \
                mock.patch.object(fedsent, "start_backfill", wraps=fedsent.start_backfill) as sb:
            r = fedsent.build(date(2026, 10, 1), date(2026, 12, 3), ("statement",), today=TODAY)
            self.assertEqual(r["counts"]["scored"], 0)
            self.assertEqual(sb.call_args.kwargs, {"download": False})
            r = fedsent.build(date(2026, 10, 1), date(2026, 12, 3), ("statement",), today=TODAY)
        self.assertEqual((r["status"], r["counts"]["scored"]), ("ready", r["counts"]["listed"]))
        # a page whose text is not cached is not queued without backfill=1
        with mock.patch.object(fedsent, "start_backfill") as sb:
            fedsent.build(date(2026, 11, 15), date(2026, 12, 3), ("speech",), today=TODAY)
        sb.assert_not_called()

    def test_hub_block_says_when_the_download_is_still_reading(self):
        # the headline is ready from the first documents while the readers go on: BECO must keep polling (finding 26)
        part = {"headline": {"value": 0.4}, "status": "loading", "pending": 70, "counts": {"scored": 3}, "ingested_at": None,
                "stale": False, "errors": {}}
        with mock.patch.object(fedsent, "build", return_value=part) as b:
            blk = fedsent._blk_fedsent(TODAY, True)
        self.assertEqual((blk["status"], blk["building"], blk["pending"]), ("ok", True, 70))
        # the hub reads enough for BECO's 12-month chart with a full 90-day rolling line (finding 29)
        self.assertEqual(b.call_args.args[0], TODAY - fedsent.timedelta(days=365 + fedsent.WINDOW))
        with mock.patch.object(fedsent, "build", return_value={**part, "status": "ready", "pending": 0}):
            self.assertFalse(fedsent._blk_fedsent(TODAY, True)["building"])

    def test_side_effect_query(self):
        self.assertTrue(fedsent.side_effect_query({"backfill": "1"}))
        self.assertFalse(fedsent.side_effect_query({"backfill": "0"}))
        self.assertFalse(fedsent.side_effect_query({}))


class PureIndexTest(unittest.TestCase):
    def test_rolling_and_headline(self):
        pts = [{"date": "2026-01-10", "score": 1.0, "kind": "statement", "speaker": "FOMC", "url": "a"},
               {"date": "2026-03-01", "score": 0.0, "kind": "speech", "speaker": "X", "url": "b"},
               {"date": "2026-06-01", "score": -1.0, "kind": "statement", "speaker": "FOMC", "url": "c"}]
        self.assertEqual(fedsent.rolling_at(pts, "2026-03-01", 90), (0.5, 2))
        self.assertEqual(fedsent.rolling_at(pts, "2026-06-01", 90), (-1.0, 1))
        self.assertEqual(fedsent.rolling_at(pts, "2025-01-01", 90), (None, 0))
        h = fedsent.headline(pts, date(2026, 6, 2), 90)  # 3 months earlier (2026-03-02): mean of 1.0 and 0.0
        self.assertEqual((h["value"], h["value_3m_ago"], h["change_3m"]), (-1.0, 0.5, -1.5))
        self.assertEqual(h["last_statement"]["url"], "c")
        h0 = fedsent.headline([], date(2026, 6, 2), 90)
        self.assertEqual((h0["value"], h0["change_3m"], h0["last"]), (None, None, None))


class BecoTest(unittest.TestCase):
    def setUp(self):
        self.p = [mock.patch.object(fedsent, "_blk_fedsent", lambda today, bf: {"status": "ok", "fn": "FEDS", "value": 0.4}),
                  mock.patch.object(fedsent, "_blk_nowcast_br", lambda: {"status": "ok", "fn": "NOWC", "mom": 0.3}),
                  mock.patch.object(fedsent, "_blk_nowcast_us", lambda today: {"status": "ok", "value": 3.1}),
                  mock.patch.object(fedsent, "_blk_calendar", lambda today, now: {"status": "ok", "events": []}),
                  mock.patch.object(fedsent, "_blk_surprises", lambda: {"status": "empty", "rows": []}),
                  mock.patch.object(fedsent, "_recession_helper", lambda: None)]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()

    def test_hub_blocks_and_directory(self):
        r = fedsent.h_beco({})
        self.assertEqual(r["fedsent"]["value"], 0.4)
        self.assertEqual([b.get("fn") for b in r["indicators"]], ["FEDS", "NOWC", None])
        self.assertNotIn("recession", r)
        fns = [d["fn"] for d in r["directory"]]
        for fn in ("WMA", "ECFC", "ECTR", "CAL", "ECST", "SURP", "WIRP", "NOWC", "FOCUS", "INFL", "CENB", "FEDS", "CALC", "VINT"):
            self.assertIn(fn, fns)
        self.assertTrue(all(len(d["title"]) == 2 and len(d["what"]) == 2 for d in r["directory"]))
        self.assertEqual(r["loading"], [])

    def test_slow_and_failing_blocks(self):
        gate = threading.Event()

        def slow():
            gate.wait(5)
            return {"status": "ok"}

        def boom():
            raise RuntimeError("upstream down")

        with mock.patch.object(fedsent, "HUB_BUDGET", 0.2), mock.patch.object(fedsent, "_blk_nowcast_br", slow), \
                mock.patch.object(fedsent, "_blk_surprises", boom):
            t0 = time.monotonic()
            r = fedsent.h_beco({})
            self.assertLess(time.monotonic() - t0, 2.0)
            gate.set()
        self.assertEqual(r["nowcast_br"]["status"], "loading")
        self.assertEqual(r["surprises"], {"status": "error", "error": "upstream down"})
        self.assertIn("nowcast_br", r["loading"])

    def test_recession_block_when_ecfc_exposes_it(self):
        asked = []

        def prob(country):
            asked.append(country)
            return {"value": 21.3, "unit": "%", "kind": "model", "source": "NY Fed yield-curve model"}

        with mock.patch.object(fedsent, "_recession_helper", lambda: prob):
            r = fedsent.h_beco({})
        rec = r["recession"]
        self.assertEqual((rec["value"], rec["country"], rec["fn"], rec["model"], rec["status"]), (21.3, "US", "ECFC", True, "ok"))
        self.assertEqual(asked, ["USA"])
        self.assertEqual(len(r["indicators"]), 4)
        with mock.patch.object(fedsent, "_recession_helper", lambda: (lambda c: None)):
            self.assertEqual(fedsent.h_beco({})["recession"]["status"], "empty")

    def test_recession_helper_reads_ecfc(self):
        from personalbb_worker import ecfc
        fake = {"value": 30.0, "kind": "market"}
        with mock.patch.object(ecfc, "recession_prob", lambda c: {**fake, "iso3": c["iso3"]}):
            fn = RECESSION_HELPER()
            self.assertEqual(fn("USA"), {**fake, "iso3": "USA"})


class BecoCalendarCacheTest(unittest.TestCase):
    """The calendar block keeps one kv row, not one per day (review finding 32)."""

    def setUp(self):
        clear_kv()

    def test_one_row_refetched_on_a_new_day(self):
        from personalbb_worker import econcal
        calls = []

        def cal(q):
            calls.append(q["from"])
            return {"events": [{"id": q["from"], "at": f"{q['from']}T13:30:00Z", "date": q["from"], "importance": 3}], "sources": {}}

        with mock.patch.object(econcal, "h_calendar", cal):
            a = fedsent._blk_calendar(date(2026, 12, 3), "2026-12-03T00:00:00Z")
            fedsent._blk_calendar(date(2026, 12, 3), "2026-12-03T00:00:00Z")      # same day: from the cache
            b = fedsent._blk_calendar(date(2026, 12, 4), "2026-12-04T00:00:00Z")  # next day: refetched at once
        self.assertEqual(calls, ["2026-12-03", "2026-12-04"])
        self.assertEqual(([e["id"] for e in a["events"]], [e["id"] for e in b["events"]]), (["2026-12-03"], ["2026-12-04"]))
        rows = [r[0] for r in store.db().execute("SELECT k FROM kv WHERE k LIKE 'beco:cal:%'")]
        self.assertEqual(rows, [fedsent.HUB_CAL_KEY])


class WiringTest(unittest.TestCase):
    """Runs once the lead has classified the routes and kv namespaces in ai_exposure (skipped before)."""

    def test_routes_and_kv_are_public(self):
        from personalbb_worker import ai_exposure, app
        if "fedsent" not in ai_exposure.ROUTES:
            self.skipTest("ai_exposure wiring for fedsent not added yet")
        patterns = {p for p, fn in app.ROUTES_GET if fn in (fedsent.h_fedsent, fedsent.h_fedsent_doc, fedsent.h_fedsent_lexicon, fedsent.h_beco)}
        self.assertEqual(patterns, {r"^/api/econ/fedsent$", r"^/api/econ/fedsent/doc$", r"^/api/econ/fedsent/lexicon$", r"^/api/econ/beco$"})
        for p in patterns:
            self.assertEqual(ai_exposure.ROUTES["fedsent"][p], ai_exposure.PUBLIC)
        self.assertEqual(ai_exposure.kv_class(fedfeeds.doc_key(f"{B}/newsevents/speech/cook20261120a.htm")), ai_exposure.PUBLIC)
        self.assertEqual(ai_exposure.kv_class("fedsent:sum:feds-lex-1:x"), ai_exposure.PUBLIC)
        self.assertEqual(ai_exposure.kv_class("beco:nowcast:br:v2"), ai_exposure.PUBLIC)


if __name__ == "__main__":
    unittest.main()
