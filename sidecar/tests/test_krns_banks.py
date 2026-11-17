"""KRNS policy listener — the Bank of England and the Bank of Japan (sources/boe.py, sources/boj.py, their wiring in
krns.py and krnsx.py): feed classification, page and PDF text, statement lists, market series and the lexicon on real
BoE / BoJ wording. All offline: the fixtures are small cuts of the real pages (fetched 2026-11-17), the network stubbed."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import krns as K, krnsx as X
from personalbb_worker.net import SourceError
from personalbb_worker.sources import boe, boj

passthrough_k = mock.patch.object(K, "cached", side_effect=lambda key, ttl, fetch: (fetch(), "2026-11-17T12:00:00+00:00", False))
passthrough_x = mock.patch.object(X, "cached", side_effect=lambda key, ttl, fetch: (fetch(), "2026-11-17T12:00:00+00:00", False))

# ------------------------------------------------------------------ fixtures (cut from the real pages)

BOE_NEWS = """<rss xmlns:a10="http://www.w3.org/2005/Atom" version="2.0"><channel><title>News</title>
<item><guid isPermaLink="false">{0B2D}</guid><link>https://www.bankofengland.co.uk/news/2026/november/the-boe-monetary-authority-of-singapore-and-bank-of-thailand-media-release</link><title>The Bank of England, the Monetary Authority of Singapore, and the Bank of Thailand: Project Meridian FX APAC</title><description>Joint media release</description><pubDate>Fri, 13 Nov 2026 09:00:00 Z</pubDate></item>
<item><guid isPermaLink="false">{E89A}</guid><link>https://www.bankofengland.co.uk/monetary-policy-summary-and-minutes/2026/november-2026</link><title>Bank rate increased to 4% - November 2026 Monetary Policy Summary and Minutes</title><description>The Bank of England’s Monetary Policy Committee is responsible for making decisions about Bank Rate.</description><pubDate>Thu, 05 Nov 2026 12:00:00 Z</pubDate></item>
<item><guid isPermaLink="false">{F1}</guid><link>https://www.bankofengland.co.uk/news/2026/september/statement-announcing-governors-interview</link><title>Announcement of the publication of the Governor's interview transcript</title><description>x</description><pubDate>Thu, 10 Sep 2026 09:00:00 Z</pubDate></item>
<item><guid isPermaLink="false">{F2}</guid><link>https://www.bankofengland.co.uk/monetary-policy-report/2026/november-2026</link><title>Monetary Policy Report - November 2026</title><description>x</description><pubDate>Thu, 05 Nov 2026 12:00:00 Z</pubDate></item>
</channel></rss>"""
BOE_SPEECHES = """<rss version="2.0"><channel><title>Speeches</title>
<item><guid isPermaLink="false">{8946}</guid><link>https://www.bankofengland.co.uk/speech/2026/november/huw-pill-speech-at-the-institute-of-international-monetary-research</link><title>Huw Pill: Speech at the Institute of International Monetary Research, London, (to be released on early w/c 16 November 2026)</title><description>Text to be released on early w/c 16 November 2026</description><pubDate>Mon, 16 Nov 2026 09:00:00 Z</pubDate></item>
<item><guid isPermaLink="false">{2BBF}</guid><link>https://www.bankofengland.co.uk/speech/2026/november/clare-lombardelli-speech-at-the-bank-watchers-conference</link><title>The low-gear labour market − speech by Clare Lombardelli</title><description>Given at the Bank Watchers' Conference</description><pubDate>Tue, 10 Nov 2026 12:30:00 Z</pubDate></item>
</channel></rss>"""
BOE_MPS = """<html><head><title>Bank rate increased to 4% - November 2026 Monetary Policy Summary and Minutes | Bank of England – the UK&#39;s central bank</title></head>
<body><main class="main" id="main-content" role="main"><nav>Home Monetary policy</nav>
<div class="col9"><div class="published-date">
    Published on
        05 November 2026
</div></div>
<div class="content-block"><div class="page-content" id="content"><div id="output"><section class="page-section">
<h2>Monetary Policy Summary, November 2026</h2>
<p>At its meeting ending on 4 November 2026, the Monetary Policy Committee (MPC) voted by a majority of 8&ndash;1 to increase Bank Rate by 0.25 percentage points, to 4%.</p>
<p>However, the degree of inflationary pressure in the pipeline is now sufficient to warrant an increase in Bank Rate.</p>
</section><section class="page-section">
<h2>Minutes of the Monetary Policy Committee meeting ending on 4 November 2026</h2>
<p>21: The Chair invited the Committee to vote on the proposition that: Bank Rate should be increased by 0.25 percentage points, to 4%.</p>
</section></div></div></div>
<div class="col3"><div class="content-block"><ul class="list-links"><li>Monetary Policy Committee voting history: rate cuts ahead</li></ul></div></div>
<div class="container container-latest"><h2>Other Monetary Policy Committee news</h2></div>
</main></body></html>"""
BOE_SPEECH_PAGE = """<main class="main" id="main-content"><div class="hero-paragraph"><span class="hero">Navigation hero</span></div>
<div class="content-block"><div class="page-content" id="content"><div id="output"><section class="page-section"><h2>Speech</h2>
<p>A gradual and careful approach to the further withdrawal of monetary policy restraint remains appropriate.</p>
<figure class="image"><img alt="" src="data:image/png;base64,iVBORw0KGgo"></figure></section></div></div></div>
<div class="col3">Related: Bank Rate should be increased</div></main>"""
IADB_CSV = "DATE,IUDSNZC\n04 Nov 2026,4.7776\n05 Nov 2026,4.7566\n06 Nov 2026,4.7652\n13 Nov 2026,\n"

BOJ_RSS = """<?xml version="1.0" encoding="UTF-8" ?><rss version="2.0"><channel><title>Bank of Japan：RSS</title>
<item><title>Money Stock (Oct.)</title><description></description><pubDate>Wed, 11 Nov 2026 08:50:00 +0900</pubDate><link>http://www.boj.or.jp/en/statistics/money/ms/ms2610.pdf</link></item>
<item><title>Speech by Board Member TAKATA at a Meeting Held by the Tokushima Association of Corporate Executives (Economic Activity, Prices, and Monetary Policy in Japan)</title><description></description><pubDate>Mon, 16 Nov 2026 13:00:00 +0900</pubDate><link>http://www.boj.or.jp/en/about/press/koen_2026/ko261116a.htm</link></item>
<item><title>Summary of Opinions at the Monetary Policy Meeting on October 29 and 30, 2026</title><description></description><pubDate>Tue, 10 Nov 2026 08:50:00 +0900</pubDate><link>http://www.boj.or.jp/en/mopo/mpmsche_minu/opinion_2026/opi261030.pdf</link></item>
<item><title>Outlook for Economic Activity and Prices (October 2026, The Bank's View)</title><description></description><pubDate>Fri, 30 Oct 2026 13:00:00 +0900</pubDate><link>http://www.boj.or.jp/en/mopo/outlook/gor2610a.pdf</link></item>
<item><title>Statement on Monetary Policy</title><description></description><pubDate>Fri, 30 Oct 2026 13:00:00 +0900</pubDate><link>http://www.boj.or.jp/en/mopo/mpmdeci/mpr_2026/k261030a.pdf</link></item>
<item><title>(Reference) Decisions regarding a Change in the Pace of Sales of ETFs (October 2026)</title><description></description><pubDate>Fri, 30 Oct 2026 13:00:00 +0900</pubDate><link>http://www.boj.or.jp/en/mopo/mpmdeci/mpr_2026/k261030c.pdf</link></item>
</channel></rss>"""
BOJ_INDEX_2026 = """<!-- [START] LIST_1 --><tr>
	<td>Oct.&nbsp;30,&nbsp;2026</td>
	<td><a href="/en/mopo/mpmdeci/mpr_2026/k261030c.pdf">(Reference) Decisions regarding a Change in the Pace of Sales of ETFs (October 2026)&nbsp;[PDF&nbsp;187KB]</a></td>
</tr><tr>
	<td>Oct.&nbsp;30,&nbsp;2026</td>
	<td><a href="/en/mopo/mpmdeci/mpr_2026/k261030a.pdf">Statement on Monetary Policy&nbsp;[PDF&nbsp;172KB]</a></td>
</tr><tr>
	<td>Sept.&nbsp;18,&nbsp;2026</td>
	<td><a href="/en/mopo/mpmdeci/mpr_2026/k260918a.pdf">Change in the Guideline for Money Market Operations&nbsp;[PDF&nbsp;204KB]</a></td>
</tr><tr>
	<td>Mar.&nbsp;19,&nbsp;2026</td>
	<td><a href="/en/mopo/mpmdeci/state_2026/k260319a.htm">Statement on Monetary Policy&nbsp;</a></td>
</tr><!-- [END] LIST_1 -->"""
BOJ_INDEX_2024 = """<tr><td>Mar.&nbsp;19,&nbsp;2024</td>
	<td><a href="/en/mopo/mpmdeci/state_2024/k240319a.htm">Changes in the Monetary Policy Framework&nbsp;</a></td></tr>"""
BOJ_STATEMENT_PAGE = """<header>Menu: accommodative</header><main id="contents">       <h1>   Change in the Guideline for Money Market Operations </h1>
<p>December 19, 2025<br>Bank of Japan</p><p>PDF Version [PDF 223KB]</p>
<p>In view of these developments in economic activity and prices, the Bank judged it appropriate to adjust the degree of monetary accommodation from the perspective of sustainable and stable achievement of the price stability target of 2 percent.</p>
</main><footer>Copyright</footer>"""
BOJ_SPEECH_PAGE = """<main id="contents"><h1><span>[Speech]</span>Economic Activity, Prices, and Monetary Policy in Japan</h1>
<p>TAKATA Hajime Member of the Policy Board November 16, 2026</p><p><a href="/en/about/press/koen_2026/data/ko261116a1.pdf">Full Text [PDF 1,320KB]</a></p></main>"""
MOF_HIST = """Interest Rate,,,,,,,,,,,,,,,(Unit : %)
Date,1Y,2Y,3Y,4Y,5Y,6Y,7Y,8Y,9Y,10Y,15Y,20Y,25Y,30Y,40Y
1974/9/24,10.327,9.362,8.83,8.515,8.348,8.29,8.24,8.121,8.127,-,-,-,-,-,-
2026/10/29,1.677,1.901,2.016,2.171,2.285,2.37,2.479,2.621,2.744,2.876,3.397,3.701,3.988,3.956,3.984
2026/10/30,1.659,1.875,1.982,2.135,2.237,2.32,2.424,2.568,2.69,2.817,3.351,3.652,3.943,3.908,3.934
"""
MOF_MONTH = """Interest Rate (November 2026),,,,,,,,,,,,,,,(Unit : %)
Date,1Y,2Y,3Y,4Y,5Y,6Y,7Y,8Y,9Y,10Y,15Y,20Y,25Y,30Y,40Y
2026/11/2,1.671,1.88,1.982,2.136,2.243,2.326,2.429,2.569,2.692,2.817,3.362,3.669,3.972,3.94,3.96
2026/11/4,1.676,-,1.997,2.159,2.269,2.358,2.465,2.603,2.728,2.855,3.393,3.693,4.004,3.97,3.99
"""


def get_text(url, source):
    if "bankofengland" in url:
        return BOE_SPEECHES if "speeches" in url else BOE_NEWS
    if "boj.or.jp" in url:
        return BOJ_RSS
    return "<rss></rss>"


# ------------------------------------------------------------------ lexicon on real wording

class Lexicon(unittest.TestCase):
    def test_bank_of_england_wording(self):
        hike = K.score_text("At its meeting ending on 4 November 2026, the Monetary Policy Committee (MPC) voted by a majority of 8–1 "
                            "to increase Bank Rate by 0.25 percentage points, to 4%.", bank="BOE")
        self.assertEqual(hike["stance"], "hawkish")
        cut = K.score_text("At its meeting ending on 6 August 2025, the MPC voted by a majority of 5–4 to reduce Bank Rate by 0.25 "
                           "percentage points, to 4%.", bank="BOE")
        self.assertEqual(cut["stance"], "dovish")
        self.assertEqual(K.score_text("A gradual and careful approach to the further withdrawal of monetary policy restraint "
                                      "remains appropriate.", bank="BOE")["stance"], "dovish")
        self.assertEqual(K.score_text("Bank Rate should be increased by 0.25 percentage points, to 4%.", bank="BOE")["stance"], "hawkish")
        self.assertEqual(K.score_text("Monetary policy will need to remain restrictive for sufficiently long.", bank="BOE")["stance"], "hawkish")
        hold = K.score_text("The MPC voted to maintain Bank Rate at 3.75%.", bank="BOE")
        self.assertIsNone(hold["stance"])                 # a hold says nothing about the direction by itself
        qt = K.score_text("The Committee voted to reduce the stock of UK government bonds held for monetary policy purposes, including through gilt sales.")
        self.assertGreater(qt["hawk"], 0)
        self.assertIn("balance", qt["topics"])

    def test_bank_of_japan_wording(self):
        hike = K.score_text("In view of these developments in economic activity and prices, the Bank judged it appropriate to adjust "
                            "the degree of monetary accommodation from the perspective of sustainable and stable achievement of the "
                            "price stability target of 2 percent.", bank="BOJ")
        self.assertEqual(hike["stance"], "hawkish")
        guide = K.score_text("The Bank, in accordance with improvement in economic activity and prices, will continue to raise the "
                             "policy interest rate and adjust the degree of monetary accommodation.", bank="BOJ")
        self.assertEqual(guide["stance"], "hawkish")
        ycc = K.score_text("The Bank will patiently continue with monetary easing while nimbly responding to developments in economic "
                           "activity and prices as well as financial conditions.", bank="BOJ")
        self.assertEqual(ycc["stance"], "dovish")
        qqe = K.score_text("The Bank will continue with Quantitative and Qualitative Monetary Easing (QQE) with Yield Curve Control.", bank="BOJ")
        self.assertEqual(qqe["stance"], "dovish")
        self.assertEqual(K.score_text("The Bank will not hesitate to take additional easing measures if necessary.", bank="BOJ")["stance"], "dovish")
        exit_ = K.score_text("The Bank decided on terminating the Yield Curve Control and the negative interest rate policy.", bank="BOJ")
        self.assertEqual(exit_["stance"], "hawkish")
        taper = K.score_text("The Bank decided to reduce its purchase amount of Japanese government bonds.", bank="BOJ")
        self.assertEqual(taper["stance"], "hawkish")

    def test_neutral_rate_reads_by_where_the_bank_stands(self):
        s = "Tamura Naoki considered that the Bank should set the policy interest rate a little closer to the neutral rate."
        self.assertEqual(K.score_text(s, bank="BOJ")["stance"], "hawkish")     # the BoJ is below neutral: closer = higher
        self.assertEqual(K.score_text(s)["stance"], "dovish")                  # the shared lexicon (Fed, ECB…): toward neutral = lower
        takata = ("Takata Hajime considered that the Bank needs to step up the pace of bringing the policy interest rate closer to "
                  "the neutral interest rate.")
        self.assertEqual(K.score_text(takata, bank="BOJ")["stance"], "hawkish")
        self.assertIsNone(K.score_text(takata)["stance"])

    def test_new_cues_correct_a_missed_fed_cue(self):
        # The one Fed/ECB/Copom text of 54 read live on 2026-11-17 whose score moved (Waller, 10 Nov 2026): a missed hike cue.
        s = K.score_text("In that case, I believe a 50 basis point hike in the policy rate should be considered at the December meeting.")
        self.assertEqual(s["stance"], "hawkish")


# ------------------------------------------------------------------ sources

class BankOfEngland(unittest.TestCase):
    def test_page_parts(self):
        self.assertEqual(boe.page_title(BOE_MPS), "Bank rate increased to 4% - November 2026 Monetary Policy Summary and Minutes")
        self.assertEqual(boe.published(BOE_MPS), "2026-11-05")
        self.assertEqual(boe.decision("Bank Rate reduced to 4.5% - February 2025"), (-1, 4.5))
        self.assertEqual(boe.decision("Bank rate maintained at 3.75% - September 2026"), (0, 3.75))
        self.assertEqual(boe.decision("Monetary Policy Report - November 2026"), (None, None))
        self.assertEqual(boe.parse_mps(BOE_MPS, "u"), {"url": "u", "date": "2026-11-05", "title": boe.page_title(BOE_MPS), "dir": 1, "rate": 4.0})
        self.assertIsNone(boe.parse_mps("<html><title>Error</title></html>", "u"))

    def test_summary_and_minutes_are_read_apart(self):
        summary = K.article_text(BOE_MPS, "www.bankofengland.co.uk", "summary")
        minutes = K.article_text(BOE_MPS, "www.bankofengland.co.uk", "minutes")
        self.assertIn("to increase Bank Rate by 0.25", summary)
        self.assertNotIn("The Chair invited", summary)
        self.assertIn("The Chair invited", minutes)
        self.assertNotIn("voting history", summary + minutes)                 # the side column is not the article
        speech = K.article_text(BOE_SPEECH_PAGE, "www.bankofengland.co.uk")
        self.assertIn("withdrawal of monetary policy restraint", speech)
        self.assertNotIn("Navigation hero", speech)
        self.assertNotIn("Related", speech)
        self.assertNotIn("base64", speech)
        self.assertEqual(K.doc_section("https://www.bankofengland.co.uk/monetary-policy-summary-and-minutes/2026/november-2026#minutes"), "minutes")
        self.assertIsNone(K.doc_section("https://www.bankofengland.co.uk/speech/2026/november/x"))

    def test_uk_noon_in_utc_follows_summer_time(self):
        self.assertEqual(boe.uk_noon_utc("2026-11-05"), "12:00:00")
        self.assertEqual(boe.uk_noon_utc("2026-09-17"), "11:00:00")
        self.assertEqual(boe.uk_noon_utc("2026-03-28"), "12:00:00")           # BST starts on Sunday 29 March 2026
        self.assertEqual(boe.uk_noon_utc("2026-03-29"), "11:00:00")

    def test_feed_classes_and_speakers(self):
        c = lambda t, link="https://www.bankofengland.co.uk/news/x": boe.classify("boe_news", t, link)
        self.assertEqual(c("x", "https://www.bankofengland.co.uk/monetary-policy-summary-and-minutes/2026/november-2026"), ("statement", "MPC"))
        self.assertEqual(c("Monetary Policy Report", "https://www.bankofengland.co.uk/monetary-policy-report/2026/november-2026"), ("projections", "MPC"))
        self.assertEqual(c("Transcript of the Governor's pooled broadcast interview given on 17 September 2026"), ("interview", "Governor"))
        self.assertEqual(c("Announcement of the publication of the Governor's interview transcript"), (None, None))
        self.assertEqual(c("Bank of England announces new office space in Leeds"), (None, None))
        s = lambda t: boe.classify("boe_speech", t, "https://www.bankofengland.co.uk/speech/x")
        self.assertEqual(s("The low-gear labour market − speech by Clare Lombardelli"), ("speech", "Clare Lombardelli"))
        self.assertEqual(s("Central Bank independence in today’s world - Speech by Andrew Bailey"), ("speech", "Andrew Bailey"))
        self.assertEqual(s("Huw Pill: Speech at the Institute of International Monetary Research"), ("speech", "Huw Pill"))
        self.assertEqual(s("Financial innovation, dollar dominance and their UK monetary policy implications"), ("speech", None))

    def test_mps_page_404_is_no_announcement_other_errors_raise(self):
        with mock.patch.object(boe, "get_bytes", side_effect=SourceError("Bank of England", "HTTP 404", status=404)):
            self.assertIsNone(boe.mps_page(2026, 10))
        with mock.patch.object(boe, "get_bytes", side_effect=SourceError("Bank of England", "HTTP 503", status=503)), \
                self.assertRaises(SourceError):
            boe.mps_page(2026, 11)
        with mock.patch.object(boe, "get_bytes", return_value=BOE_MPS.encode()) as gb:
            self.assertEqual(boe.mps_page(2026, 11)["date"], "2026-11-05")
        self.assertEqual(gb.call_args[0][0], "https://www.bankofengland.co.uk/monetary-policy-summary-and-minutes/2026/november-2026")

    def test_gilt_points(self):
        with mock.patch.object(boe, "get_bytes", return_value=IADB_CSV.encode()) as gb:
            pts = boe.gilt_points(date(2026, 11, 1))
        self.assertEqual(pts, [["2026-11-04", 4.7776], ["2026-11-05", 4.7566], ["2026-11-06", 4.7652]])   # the blank day left out
        self.assertIn("SeriesCodes=IUDSNZC", gb.call_args[0][0])
        self.assertIn("Datefrom=01/Nov/2026", gb.call_args[0][0])
        with mock.patch.object(boe, "get_bytes", return_value=b"<!DOCTYPE html><title>Error</title>"), self.assertRaises(SourceError):
            boe.gilt_points(date(2026, 11, 1))


class BankOfJapan(unittest.TestCase):
    def test_feed_classes(self):
        c = boj.classify
        self.assertEqual(c("Statement on Monetary Policy", "x"), ("statement", "BoJ"))
        self.assertEqual(c("Change in the Guideline for Money Market Operations", "x"), ("statement", "BoJ"))
        self.assertEqual(c("Changes in the Monetary Policy Framework", "x"), ("statement", "BoJ"))
        self.assertEqual(c("Summary of Opinions at the Monetary Policy Meeting on October 29 and 30, 2026", "x"), ("minutes", "BoJ"))
        self.assertEqual(c("Minutes of the Monetary Policy Meeting on September 17 and 18, 2026", "x"), ("minutes", "BoJ"))
        self.assertEqual(c("Outlook for Economic Activity and Prices (October 2026, The Bank's View)", "x"), ("projections", "BoJ"))
        self.assertEqual(c("Outlook for Economic Activity and Prices (October 2026, full text)", "x"), (None, None))
        self.assertEqual(c("Speech by Board Member ASADA in Nagasaki (Economic Activity, Prices, and Monetary Policy in Japan)", "x"), ("speech", "Asada"))
        self.assertEqual(c("Remarks by Deputy Governor HIMINO at the Conference", "x"), ("speech", "Himino"))
        self.assertEqual(c("(Reference) Decisions regarding a Change in the Pace of Sales of ETFs (October 2026)", "x"), (None, None))
        self.assertEqual(c("Money Stock (Oct.)", "x"), (None, None))
        self.assertEqual(boj.https("http://www.boj.or.jp/en/mopo/mpmdeci/mpr_2026/k261030a.pdf"),
                         "https://www.boj.or.jp/en/mopo/mpmdeci/mpr_2026/k261030a.pdf")

    def test_statement_index(self):
        rows = boj.parse_statements(BOJ_INDEX_2026)
        self.assertEqual([(r["date"], r["title"]) for r in rows], [("2026-10-30", "Statement on Monetary Policy"),
                                                                   ("2026-09-18", "Change in the Guideline for Money Market Operations"),
                                                                   ("2026-03-19", "Statement on Monetary Policy")])
        self.assertEqual(rows[0]["url"], "https://www.boj.or.jp/en/mopo/mpmdeci/mpr_2026/k261030a.pdf")   # PDF only since April 2026
        self.assertTrue(rows[2]["url"].endswith("state_2026/k260319a.htm"))

    def test_page_text_and_full_text_pdf(self):
        text = K.article_text(BOJ_STATEMENT_PAGE, "www.boj.or.jp")
        self.assertIn("adjust the degree of monetary accommodation", text)
        self.assertNotIn("Menu", text)
        self.assertEqual(boj.full_text_pdf(BOJ_SPEECH_PAGE, "https://www.boj.or.jp/en/about/press/koen_2026/ko261116a.htm"),
                         "https://www.boj.or.jp/en/about/press/koen_2026/data/ko261116a1.pdf")
        self.assertIsNone(boj.full_text_pdf("<main id=\"contents\">no link</main>", "u"))

    def test_pdf_runs_joined_in_content_order(self):
        runs = [(1, 207.9, 91.9, "In view of "), (1, 207.9, 142.6, "the "), (1, 207.9, 159.6, "degree"),
                (1, 98.9, 91.9, "around 0. 1 percent , the trading v"), (1, 98.9, 200.0, "alue of exchange - traded funds ( ETFs )"),
                (2, 700.0, 70.0, "Next page.")]
        self.assertEqual(boj.join_runs(runs), "In view of the degree\naround 0.1 percent, the trading value of exchange-traded funds (ETFs)\nNext page.")
        self.assertEqual(boj.pdf_text(b"not a pdf"), "")

    def test_jgb_2y_merges_history_and_the_current_month(self):
        pts = boj.jgb_2y(MOF_HIST, MOF_MONTH, date(2026, 10, 1))
        self.assertEqual(pts, [["2026-10-29", 1.901], ["2026-10-30", 1.875], ["2026-11-02", 1.88]])   # "-" left out, not zero
        self.assertEqual(boj.jgb_2y(MOF_HIST, None, date(2026, 10, 30)), [["2026-10-30", 1.875]])


# ------------------------------------------------------------------ the listener

class Listener(unittest.TestCase):
    def test_feeds_keep_policy_items_and_read_the_right_text(self):
        texts = {
            "november-2026#minutes": "Bank Rate should be increased by 0.25 percentage points.",
            "november-2026": "The MPC voted to increase Bank Rate by 0.25 percentage points, to 4%.",
            "k261030a.pdf": "The Bank will continue to raise the policy interest rate and adjust the degree of monetary accommodation.",
        }
        fetched = []

        def doc_text(url, src):
            fetched.append(url)
            for k in sorted(texts, key=len, reverse=True):
                if url.endswith(k):
                    return texts[k]
            return None

        with passthrough_k, mock.patch.object(K, "_age_days", side_effect=lambda iso, now: 1.0), \
                mock.patch.object(K.newsfeed, "get_text", side_effect=get_text), mock.patch.object(K, "doc_text", side_effect=doc_text), \
                mock.patch.object(K.bcb_site, "statements", side_effect=SourceError("BCB", "offline")), \
                mock.patch.object(X, "archive"):
            d = K.h_listener({})
        boe_items = [x for x in d["items"] if x["bank"] == "BOE"]
        boj_items = [x for x in d["items"] if x["bank"] == "BOJ"]
        self.assertEqual(sorted(x["kind"] for x in boe_items), ["minutes", "projections", "speech", "speech", "statement"])
        st = next(x for x in boe_items if x["kind"] == "statement")
        mins = next(x for x in boe_items if x["kind"] == "minutes")
        self.assertEqual((st["stance"], st["basis"]), ("hawkish", "text"))
        self.assertEqual(mins["url"], st["url"] + "#minutes")
        self.assertNotEqual(mins["key"], st["key"])
        self.assertEqual(mins["stance"], "hawkish")
        self.assertEqual(st["key"], X.key_of(st["url"]))                       # the backfill's key for the same page
        pill = next(x for x in boe_items if x["speaker"] == "Huw Pill")
        self.assertEqual(pill["basis"], "summary")                             # announced, text not out: never fetched
        self.assertFalse(any("huw-pill" in u for u in fetched))
        self.assertEqual(sorted(x["kind"] for x in boj_items), ["minutes", "projections", "speech", "statement"])
        boj_st = next(x for x in boj_items if x["kind"] == "statement")
        self.assertTrue(boj_st["url"].startswith("https://www.boj.or.jp/"))
        self.assertEqual(boj_st["key"], X.key_of("https://www.boj.or.jp/en/mopo/mpmdeci/mpr_2026/k261030a.pdf"))
        self.assertEqual(boj_st["stance"], "hawkish")
        self.assertEqual({a["asset"]: a["dir"] for a in boj_st["impact"]["assets"]}["USDJPY"], "down")
        self.assertEqual(set(d["banks"]), {"FED", "ECB", "BCB", "BOE", "BOJ"})
        self.assertEqual(d["banks"]["BOE"]["stance"], "hawkish")
        self.assertIn(boe.NEWS_RSS, d["sources"])
        self.assertEqual(d["bank_names"]["BOJ"], ["BoJ", "BoJ"])

    def test_doc_text_boe_sections_and_boj_pdfs(self):
        base = "https://www.bankofengland.co.uk/monetary-policy-summary-and-minutes/2026/november-2026"
        with passthrough_k, mock.patch.object(K, "get_bytes", return_value=BOE_MPS.encode()) as gb:
            self.assertIn("warrant an increase in Bank Rate", K.doc_text(base, boe.SOURCE))
            self.assertIn("The Chair invited", K.doc_text(base + "#minutes", boe.SOURCE))
        self.assertEqual({c.args[0] for c in gb.call_args_list}, {base})       # the fragment never goes to the server
        pdf_url = "https://www.boj.or.jp/en/mopo/mpmdeci/mpr_2026/k261030a.pdf"
        with passthrough_k, mock.patch.object(K, "get_bytes", return_value=b"%PDF-1.7 ..."), \
                mock.patch.object(K.boj, "pdf_text", return_value="The Bank will continue to raise the policy interest rate.") as pt:
            self.assertEqual(K.doc_text(pdf_url, boj.SOURCE), "The Bank will continue to raise the policy interest rate.")
        pt.assert_called_once()
        speech = "https://www.boj.or.jp/en/about/press/koen_2026/ko261116a.htm"

        def get(url, source, timeout=40):
            return b"%PDF-1.7" if url.endswith(".pdf") else BOJ_SPEECH_PAGE.encode()
        with passthrough_k, mock.patch.object(K, "get_bytes", side_effect=get) as gb, \
                mock.patch.object(K.boj, "pdf_text", return_value="Full speech text."):
            self.assertEqual(K.doc_text(speech, boj.SOURCE), "Full speech text.")   # the abstract page → its full-text PDF
        self.assertEqual(gb.call_args_list[-1].args[0], "https://www.boj.or.jp/en/about/press/koen_2026/data/ko261116a1.pdf")
        with passthrough_k, mock.patch.object(K, "get_bytes", return_value=BOJ_STATEMENT_PAGE.encode()) as gb:
            self.assertIn("adjust the degree", K.doc_text("https://www.boj.or.jp/en/mopo/mpmdeci/state_2025/k251219a.htm", boj.SOURCE))
        self.assertEqual(gb.call_count, 1)                                     # a long page is the text: no PDF fetched


# ------------------------------------------------------------------ statement lists, backfill, market, tiles (krnsx)

class Extensions(unittest.TestCase):
    def setUp(self):
        X._db().execute("DELETE FROM krns_reading")
        X._db().commit()

    def test_boe_list_asks_each_month_and_skips_months_without_an_announcement(self):
        def page(y, m):
            if (y, m) == (2026, 11):
                return boe.parse_mps(BOE_MPS, boe.mps_url(2026, 11))
            if (y, m) == (2025, 8):
                return {"url": boe.mps_url(2025, 8), "date": "2025-08-07", "title": "Bank Rate reduced to 4% - August 2025", "dir": -1, "rate": 4.0}
            return None
        with passthrough_x, mock.patch.object(X.boe, "mps_page", side_effect=page) as mp, \
                mock.patch.object(X, "date", wraps=date) as d:
            d.today.return_value = date(2026, 11, 17)
            rows = X._list("BOE")
        self.assertEqual([(r["date"], r["published_at"]) for r in rows], [("2026-11-05", "2026-11-05T12:00:00Z"),
                                                                         ("2025-08-07", "2025-08-07T11:00:00Z")])
        self.assertEqual(rows[0]["key"], X.key_of(rows[0]["url"]))
        self.assertEqual((rows[0]["decision"], rows[0]["dir"], rows[0]["rate"]), (0, 1, 4.0))
        asked = {c.args for c in mp.call_args_list}
        self.assertIn((2026, 11), asked)
        self.assertNotIn((2026, 12), asked)                                    # a month still to come is not asked for
        self.assertEqual(len(asked), 11 + 12 * 3)

    def test_boe_list_failure_and_boj_list(self):
        with passthrough_x, mock.patch.object(X.boe, "mps_page", side_effect=SourceError("Bank of England", "HTTP 503")), \
                self.assertRaises(SourceError):
            X._list("BOE")

        def get(url, source, timeout=40):
            if "state_2026" in url:
                return BOJ_INDEX_2026.encode()
            if "state_2024" in url:
                return BOJ_INDEX_2024.encode()
            raise SourceError("Bank of Japan", "HTTP 404", status=404)
        with mock.patch.object(X, "get_bytes", side_effect=get):
            rows = X._list("BOJ")
        self.assertEqual([r["date"] for r in rows], ["2026-10-30", "2026-09-18", "2026-03-19", "2024-03-19"])
        self.assertEqual(rows[0]["published_at"], "2026-10-30T03:00:00Z")
        self.assertEqual(rows[-1]["title"], "Changes in the Monetary Policy Framework (2024-03-19)")

    def test_backfill_reads_with_the_banks_own_cues(self):
        sts = X.boj_statements([{"url": "https://www.boj.or.jp/en/mopo/mpmdeci/mpr_2026/k260918a.pdf", "date": "2026-09-18",
                                 "title": "Change in the Guideline for Money Market Operations"}])
        text = "Tamura Naoki considered that the Bank should set the policy interest rate a little closer to the neutral rate."
        with mock.patch.object(X, "statement_list", return_value=sts), mock.patch.object(X, "statement_text", return_value=text):
            r = X.backfill("BOJ", pause=0)
        self.assertEqual(r["read"], 1)
        self.assertEqual(X.readings("BOJ")[0]["stance"], "hawkish")
        rl = X.redline("The Bank will patiently continue with monetary easing.", text, "BOJ")
        self.assertEqual(next(c for c in rl["changes"] if c["new"])["tone_new"], "hawk")

    def test_market_series(self):
        with passthrough_x, mock.patch.object(X.boe, "gilt_points", return_value=[["2026-01-05", 4.1], ["2026-11-05", 4.75]]) as gp:
            m = X.market("BOE", date(2026, 6, 1))
        self.assertEqual(m["points"], [["2026-11-05", 4.75]])
        self.assertEqual(m["label"][1], "5-year gilt (zero coupon, BoE)")       # the tenor it is, said on screen
        self.assertTrue(m["note"])
        self.assertEqual(gp.call_args.args[0], X.GILT_FROM)
        with passthrough_x, mock.patch.object(X.boj, "get_bytes", side_effect=lambda url, src, timeout=0: (MOF_HIST if "all" in url else MOF_MONTH).encode()):
            j = X.market("BOJ", date(2026, 10, 30))
        self.assertEqual((j["points"], j["source"], j["error"]), ([["2026-10-30", 1.875], ["2026-11-02", 1.88]], "MoF Japan (JGB 2Y)", None))
        with passthrough_x, mock.patch.object(X.boj, "get_bytes", side_effect=SourceError("MoF Japan", "HTTP 503")):
            bad = X.market("BOJ", date(2026, 10, 30))
        self.assertEqual(bad["points"], [])
        self.assertIn("503", bad["error"])
        self.assertFalse(X.AFTER_CLOSE["BOE"] or X.AFTER_CLOSE["BOJ"])

    def test_tone_route_and_policy_tiles_cover_five_banks(self):
        listener = {"items": [], "stale": False, "banks": {
            "FED": {"score": 0.4, "stance": "hawkish", "n": 3, "last": "2026-10-28T18:00:00Z"},
            "ECB": {"score": None, "stance": None, "n": 0, "last": None}, "BCB": {"score": None, "stance": None, "n": 0, "last": None},
            "BOE": {"score": 0.6, "stance": "hawkish", "n": 2, "last": "2026-11-05T12:00:00Z"},
            "BOJ": {"score": -0.3, "stance": "dovish", "n": 1, "last": "2026-10-30T03:00:00Z"}}}
        with mock.patch.object(K, "h_listener", return_value=listener):
            tiles = {t["id"]: t for t in X.h_signals({"part": "policy"})["tiles"]}
        self.assertEqual(list(tiles)[-2:], ["tone:BOE", "tone:BOJ"])
        self.assertEqual((tiles["tone:BOE"]["value"], tiles["tone:BOE"]["dir"], tiles["tone:BOE"]["label"]), (0.6, "up", ["BoE (MPC)", "BoE (MPC)"]))
        self.assertEqual(tiles["tone:BOJ"]["open"], {"view": "policy", "bank": "BOJ"})
        with mock.patch.object(X, "_market_points", return_value=([], "MoF Japan (JGB 2Y)")):
            d = X.h_tone({"bank": "boj", "days": "90"})
        self.assertEqual((d["bank"], d["label"]), ("BOJ", ["BoJ", "BoJ"]))
        self.assertIsNone(d["reaction"])
        with self.assertRaises(ValueError):
            X.h_tone({"bank": "BOC"})


if __name__ == "__main__":
    unittest.main()
