"""TOP / FIRS / NSE helpers (newspages.py): sections, coverage rank, clusters, search terms, editions, Yahoo and EDGAR
parsers, English topics, the stored international stories and the NSE "bi" source with its outlet filter (offline)."""

import _isolation  # noqa: F401  (temp state/data dirs before importing the worker)

import json
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from personalbb_worker import bi_feed, newsfeed, newspages, nse, store
from personalbb_worker.sources import research_feeds as rf

FIX = Path(__file__).parent / "fixtures"

# The shape of EDGAR's "getcurrent" Atom feed (two entries; a 2.02 earnings 8-K and a 5.02 officer change).
ATOM_8K = """<?xml version="1.0" encoding="ISO-8859-1" ?>
<feed xmlns="http://www.w3.org/2005/Atom">
<title>Latest Filings - Thu, 26 Nov 2026 10:05:12 EST</title>
<entry>
<title>8-K - Example Corp (0000320193) (Filer)</title>
<link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/320193/000032019326000101/0000320193-26-000101-index.htm"/>
<summary type="html"> &lt;b&gt;Filed:&lt;/b&gt; 2026-11-26 &lt;b&gt;AccNo:&lt;/b&gt; 0000320193-26-000101 &lt;b&gt;Size:&lt;/b&gt; 1 MB
&lt;br&gt;Item 2.02: Results of Operations and Financial Condition
&lt;br&gt;Item 9.01: Financial Statements and Exhibits</summary>
<updated>2026-11-26T10:01:07-05:00</updated>
<category scheme="https://www.sec.gov/" label="form type" term="8-K"/>
<id>urn:tag:sec.gov,2008:accession-number=0000320193-26-000101</id>
</entry>
<entry>
<title>8-K/A - No Ticker Holdings LLC (0001999999) (Filer)</title>
<link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/1999999/000199999926000002/0001999999-26-000002-index.htm"/>
<summary type="html">&lt;br&gt;Item 5.02: Departure of Directors or Certain Officers</summary>
<updated>2026-11-26T09:58:00-05:00</updated>
<id>urn:tag:sec.gov,2008:accession-number=0001999999-26-000002</id>
</entry>
</feed>"""


def story(key, title, publisher="CNBC", **kw):
    base = {"key": key, "source": "w_cnbc_top", "publisher": publisher, "code": publisher[:4].upper(), "group": "press", "kind": "imprensa",
            "category": None, "title": title, "url": f"https://example.com/{key}", "summary": kw.pop("summary", None), "published_at": None,
            "collected_at": None, "latest": None, "topics": [], "cats": [], "tickers": [], "others": [], "outlets": 1, "alert": False,
            "regions": ["NA"], "lang": "en", "macro": False, "doc": None, "authors": []}
    base.update(kw)
    return base


class TopicsAndSectionsTest(unittest.TestCase):
    def test_english_topics(self):
        self.assertIn("juros", newsfeed.topics_of("Fed signals rate cuts as inflation cools"))
        self.assertIn("inflacao", newsfeed.topics_of("Fed signals rate cuts as inflation cools"))
        self.assertIn("negocios", newsfeed.topics_of("Altria considering takeover bid for Imperial Brands"))
        self.assertEqual(newsfeed.topics_of("Recipe: the perfect roast for the holidays"), [])

    def test_words_inside_portuguese_words_do_not_count(self):
        # the old substring rules put "europeu", "banco central" and "seculo" in Regulation / Finance / Markets
        self.assertNotIn("regulacao", newsfeed.topics_of("O seculo europeu"))
        self.assertNotIn("financeiro", newsfeed.topics_of("Banco Central mantem a Selic"))

    def test_strongest_section_first(self):
        cats = newspages.categories("Altria considering takeover bid for Imperial Brands", "The tobacco maker said shares rose.")
        self.assertEqual(cats[0], "deals")
        self.assertEqual(newspages.categories("Global stocks climb after volatile US trading over AI risks", None)[0], "markets")
        self.assertEqual(newspages.categories("Nvidia unveils new AI chips for data centers", None)[0], "tech")
        self.assertEqual(newspages.categories("Anything at all", None, kind="sport"), ["sports"])

    def test_solar_storm_is_not_esg(self):
        self.assertNotIn("esg", newspages.categories("Tempestade solar pode atingir a Terra nesta noite", None))
        self.assertIn("esg", newspages.categories("Gambia signs four solar PPAs totalling 232 MW", None))

    def test_rank_parts(self):
        now = time.time()
        iso = datetime.fromtimestamp(now - 3600, timezone.utc).isoformat()
        one = story("a", "Fed holds rates", latest=iso, topics=["juros"])
        many = story("b", "Fed holds rates", latest=iso, topics=["juros"], outlets=4, alert=True, group="official")
        off = story("c", "A recipe", latest=iso)
        r1, r2, r3 = newspages.rank(one, now), newspages.rank(many, now), newspages.rank(off, now)
        self.assertGreater(r2["score"], r1["score"])
        self.assertEqual(r2["parts"]["outlets"], 4.0)
        self.assertEqual(r2["parts"]["alert"], 4.0)
        self.assertEqual(r3["parts"]["scope"], -1.5)
        self.assertAlmostEqual(sum(r1["parts"].values()), r1["score"], places=2)

    def test_collapse_one_row_per_event(self):
        a = story("a", "Altria weighs bid", publisher="The Guardian", published_at="2026-11-26T10:00:00Z", latest="2026-11-26T10:00:00Z", tickers=["MO.US"])
        b = story("b", "Altria weighs bid for Imperial", publisher="Financial Times", published_at="2026-11-26T11:00:00Z", latest="2026-11-26T11:00:00Z", summary="lead")
        c = story("c", "Other story")
        out = newspages.collapse([a, b, c], {"a": "a", "b": "a"})
        self.assertEqual(len(out), 2)
        lead = next(s for s in out if s["key"] == "a")
        self.assertEqual(lead["outlets"], 2)
        self.assertEqual(lead["others"][0]["publisher"], "Financial Times")
        self.assertEqual(lead["latest"], "2026-11-26T11:00:00Z")
        self.assertEqual(lead["summary"], "lead")

    def test_collapse_folds_the_same_headline_left_in_two_rows(self):
        # one feed publishing a story twice under two links (seen live in TOP), plus a copy from another outlet
        a = story("a", "Julius Meinl Coffee Group completes acquisition", publisher="Reuters")
        b = story("b", "Julius Meinl Coffee Group completes acquisition", publisher="Reuters")
        c = story("c", "Julius Meinl coffee group completes acquisition.", publisher="Bloomberg")
        d = story("d", "Other story entirely, not the same")
        out = newspages.collapse([a, b, c, d], {})
        self.assertEqual([s["key"] for s in out], ["a", "d"])
        self.assertEqual(out[0]["outlets"], 2)
        self.assertEqual([o["publisher"] for o in out[0]["others"]], ["Bloomberg"])

    def test_search_terms_tickers_and_publishers(self):
        items = [story("a", "Petrobras raises dividends", tickers=["PETR4"]), story("b", "Petrobras cuts diesel price", tickers=["PETR3"], publisher="Valor"),
                 story("c", "Ibovespa sobe com Petrobras", publisher="InfoMoney")]
        self.assertEqual([s["key"] for s in newspages.searched(items, "petrobras;dividend|diesel")], ["a", "b"])
        self.assertEqual([s["key"] for s in newspages.searched(items, "petrobras;-diesel")], ["a", "c"])
        self.assertEqual([s["key"] for s in newspages.searched(items, ticker="PETR4")], ["a"])
        self.assertEqual([s["key"] for s in newspages.searched(items, only="valor|infomoney")], ["b", "c"])
        self.assertTrue(newspages.ticker_match(["AAPL.US"], "AAPL"))
        self.assertFalse(newspages.ticker_match(["PETR3"], "PETR4"))

    def test_editions(self):
        self.assertTrue(newspages.in_edition(story("a", "Bitcoin falls", regions=["GLOBAL"]), "CRYPTO"))
        self.assertTrue(newspages.in_edition(story("a", "x", regions=["LATAM"]), "NA"))
        self.assertFalse(newspages.in_edition(story("a", "x", regions=["EMEA"]), "APAC"))

    def test_opinions_mixed_by_publisher(self):
        items = [story(str(i), "p", publisher="NBER") for i in range(5)] + [story("x", "q", publisher="BIS")]
        self.assertEqual([s["publisher"] for s in newspages.mix_opinions(items, 2)][:3], ["NBER", "NBER", "BIS"])

    def test_result_themes_skip_query_words(self):
        titles = ["Oil prices rise on Iran supply fears", "Iran supply fears lift crude", "Crude oil slips as Iran talks resume", "Oil refinery outage in Texas"]
        terms = [x["term"] for x in newspages.result_themes(titles, "oil")]
        self.assertIn("iran", " ".join(terms))
        self.assertFalse(any(t.split()[0] == "oil" for t in terms))

    def test_english_filter_of_pr_newswire(self):
        self.assertTrue(newspages._english("Acme Bank Reports Third Quarter Results"))
        self.assertFalse(newspages._english("Acme Bank presenta resultados del tercer trimestre con una mejora"))


class ParsersTest(unittest.TestCase):
    def test_yahoo_symbols(self):
        self.assertEqual(newspages.yahoo_symbol("AAPL.US"), "AAPL")
        self.assertEqual(newspages.yahoo_symbol("BRK.B.US"), "BRK-B")
        self.assertEqual(newspages.yahoo_symbol("PETR4"), "PETR4.SA")
        self.assertEqual(newspages.yahoo_symbol("BTC-USD.CRYPTO"), "BTC-USD")
        self.assertIsNone(newspages.yahoo_symbol("not a ticker"))

    def test_yahoo_rss(self):
        rows = newspages.parse_yahoo((FIX / "newspages_yahoo_aapl.xml").read_text("utf-8"))
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(r["url"].startswith("http") and r["title"] and r["at"] for r in rows))
        self.assertEqual(rows[0]["publisher"], "247wallst.com")
        self.assertTrue(rows[0]["at"].startswith("2026-11-26T15:03"))

    def test_edgar_8k(self):
        rows = newspages.parse_8k(ATOM_8K, {320193: "AAPL"})
        self.assertEqual(len(rows), 2)
        a = rows[0]
        self.assertEqual((a["form"], a["company"], a["cik"], a["ticker"]), ("8-K", "Example Corp", 320193, "AAPL.US"))
        self.assertEqual(a["what"], "Results of Operations and Financial Condition")
        self.assertEqual(a["accession"], "0000320193-26-000101")
        self.assertEqual(rows[1]["form"], "8-K/A")
        self.assertIsNone(rows[1]["ticker"])


def _rss(items):
    body = "".join(f"<item><title>{t}</title><link>{u}</link><description>{d}</description><pubDate>{p}</pubDate></item>" for t, u, d, p in items)
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>{body}</channel></rss>'


class StoredStoriesTest(unittest.TestCase):
    """International items stored in bi_item come back as TOP stories, FIRS desks and NSE hits."""

    @classmethod
    def setUpClass(cls):
        conn = bi_feed._db()  # the shared test database may hold other modules' research items (test_bi)
        conn.execute("DELETE FROM bi_item")
        conn.commit()
        bi_feed._touch()
        now = datetime.now(timezone.utc)
        rfc = lambda h: (now - timedelta(hours=h)).strftime("%a, %d %b %Y %H:%M:%S +0000")  # noqa: E731
        feed = newspages.WORLD_BY_ID["w_cnbc_top"]
        text = _rss([("Altria considering takeover bid for Imperial Brands", "https://www.cnbc.com/2026/11/26/altria-bid.html", "The Marlboro maker is weighing an offer.", rfc(2)),
                     ("Fed officials signal more rate cuts as inflation cools", "https://www.cnbc.com/2026/11/26/fed-cuts.html", "Two officials said policy can ease.", rfc(5)),
                     ("Bitcoin falls below $80,000 as crypto selloff deepens", "https://www.cnbc.com/2026/11/26/bitcoin.html", "", rfc(0.5))])
        rows = rf.parse(feed, text, now)
        bi_feed.save_rows(feed, rows, None)
        op = newspages.WORLD_BY_ID["w_projsyn"]
        bi_feed.save_rows(op, rf.parse(op, _rss([("The case for a weaker dollar", "https://www.project-syndicate.org/commentary/dollar", "An essay.", rfc(30))]), now), None)

    def setUp(self):
        newspages._mem.clear()
        self.nf = mock.patch.object(newsfeed, "feed", return_value={"groups": []})
        self.nf.start()
        self.ens = mock.patch.object(newspages, "ensure")
        self.ens.start()

    def tearDown(self):
        self.nf.stop()
        self.ens.stop()

    def test_top_has_ranked_stories_sections_and_opinion(self):
        d = newspages.h_top({"edition": "ALL", "hours": "72"})
        titles = {s["title"]: s for s in d["stories"]}
        self.assertIn("Altria considering takeover bid for Imperial Brands", titles)
        self.assertEqual(titles["Altria considering takeover bid for Imperial Brands"]["cats"][0], "deals")
        self.assertTrue(all("score" in s["rank"] for s in d["stories"]))
        self.assertEqual([s["title"] for s in d["opinion"]], ["The case for a weaker dollar"])
        self.assertEqual(d["opinion"][0]["group"], "opinion")
        self.assertEqual(newspages.h_top({"edition": "CRYPTO", "hours": "72"})["total"], 1)
        with self.assertRaises(ValueError):
            newspages.h_top({"edition": "MARS"})

    def test_top_search_and_window(self):
        d = newspages.h_top({"edition": "ALL", "hours": "72", "q": "fed;rate"})
        self.assertEqual([s["title"][:3] for s in d["stories"]], ["Fed"])
        self.assertEqual([s["title"][:7] for s in newspages.h_top({"edition": "ALL", "hours": "1"})["stories"]], ["Bitcoin"])

    def test_firs_desks(self):
        live = newspages.h_firs({"desk": "live"})
        self.assertGreaterEqual(live["total"], 2)
        insight = newspages.h_firs({"desk": "insight"})
        self.assertEqual([s["title"] for s in insight["items"]], ["The case for a weaker dollar"])
        with self.assertRaises(ValueError):
            newspages.h_firs({"desk": "lunch"})

    def test_sources_switch(self):
        newspages.set_enabled("w_bbc_sport", True)
        self.assertTrue(any(f["id"] == "w_bbc_sport" for f in newspages.world_enabled()))
        newspages.set_enabled("w_bbc_sport", False)
        self.assertFalse(any(f["id"] == "w_bbc_sport" for f in newspages.world_enabled()))
        with self.assertRaises(LookupError):
            newspages.set_enabled("nope", True)

    def test_nse_indexes_bi_items_with_their_outlet(self):
        nse.refresh(force=True)
        d = nse.search("takeover", ["bi"], auto_refresh=False)
        self.assertEqual(d["total"], 1)
        hit = d["items"][0]
        self.assertEqual((hit["publisher"], hit["code"]), ("CNBC", "CNBC"))
        self.assertTrue(hit["story_key"])
        self.assertEqual(nse.search("takeover", ["bi"], auto_refresh=False, outlets=["cnbc"])["total"], 1)
        self.assertEqual(nse.search("takeover", ["bi"], auto_refresh=False, outlets=["Valor"])["total"], 0)
        f = newspages.h_nse_facets({"q": "fed", "source": "bi"})
        self.assertEqual(f["outlets"], [{"publisher": "CNBC", "n": 1}])


if __name__ == "__main__":
    unittest.main()
