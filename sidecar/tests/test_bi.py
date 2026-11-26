"""BI: feed dialects (real excerpts), classification, ranking, key data rules, taxonomy shape, store round trip (offline)."""

import json
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import _isolation  # noqa: F401  (temp state/data dirs before importing the worker)

from personalbb_worker import ai, ai_exposure, bi, bi_feed, bi_keydata, bi_rank, config, store
from personalbb_worker import bi_taxonomy as tax
from personalbb_worker.net import SourceError
from personalbb_worker.sources import research_feeds as rf
from personalbb_worker.sources import tradingview_scanner as tvs

FIX = json.loads((Path(__file__).parent / "fixtures" / "bi_feeds.json").read_text("utf-8"))["feeds"]
NOW = datetime(2026, 11, 25, 20, 0, tzinfo=timezone.utc)


def parse(fid):
    return rf.parse(rf.FEED_BY_ID[fid], FIX[fid], NOW)


class ParserTest(unittest.TestCase):
    def test_cdata_dates_and_links(self):
        r = parse("fed_press")[0]
        self.assertEqual(r["published_at"], "2026-11-24T19:00:00Z")
        self.assertEqual(r["url"], "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261124a.htm")
        self.assertIn("Board's discount rate", r["title"])
        self.assertIsNone(r["summary"])  # the lead only repeats the title

    def test_html_titles_and_odd_dates(self):
        r = parse("cms")[0]
        self.assertEqual(r["title"], "CMS Announces Lower Negotiated Prices for 13 High-Cost Drugs")
        self.assertEqual(r["published_at"], "2026-11-23T21:33:00Z")
        self.assertTrue(r["url"].startswith("https://www.cms.gov/newsroom/"), r["url"])  # the feed's own <link> is broken
        f = parse("fierce_net")[0]
        self.assertNotIn("<", f["title"])
        self.assertEqual((f["published_at"], f["authors"]), ("2026-11-24T22:14:00Z", ["Elizabeth Coyne"]))
        self.assertEqual(parse("taxfound")[0]["published_at"][:10], "2026-11-25")

    def test_relative_links(self):
        self.assertEqual(parse("eia_press")[0]["url"], "https://www.eia.gov/pressroom/releases/press594.php")

    def test_rdf_with_prefix_and_authors(self):
        rows = parse("nep_mac")
        self.assertEqual(len(rows), 3)
        by = {r["title"]: r for r in rows}
        self.assertEqual(by["The Paradox of Inequality"]["authors"], ["Oded Galor", "Luca Pensieroso", "Daniel C. Wainstock"])
        self.assertIsNone(by["The Paradox of Inequality"]["published_at"])  # "2026-10" is not a date
        norway = next(r for t, r in by.items() if "Norway" in t)
        self.assertEqual(norway["authors"][0], "Lucy Yasmin Brown")  # "Brown, Lucy Yasmin"
        self.assertEqual(norway["published_at"], "2026-11-04T00:00:00Z")
        self.assertEqual(parse("bis_wp")[0]["authors"][0], "Christiane Baumeister")

    def test_nber_authors_in_title(self):
        r = parse("nber")[0]
        self.assertEqual(r["title"], "Designing Low Emission Zones: Theory and Evidence")
        self.assertIn("Juan-Pablo Montero", r["authors"])
        self.assertIsNone(r["published_at"])

    def test_govbr_keeps_news_only(self):
        rows = parse("govbr_fazenda")
        self.assertTrue(rows)
        self.assertTrue(all("/noticias/" in r["url"] or r["doc"] == "pdf" for r in rows))
        self.assertFalse(any(r["url"].endswith(".pdf/view") and r["doc"] != "pdf" for r in rows))

    def test_atom_gnews_json(self):
        self.assertEqual(parse("bcb_rpm")[0]["title"], "Relatório de Política Monetária: setembro/2026")
        a = parse("arxiv_qfin")[0]
        self.assertTrue(a["url"].startswith("https://arxiv.org/abs/"))
        self.assertEqual(a["doc"], "pdf")
        self.assertEqual({r["title"] for r in parse("iea_news")}, {"World Energy Outlook 2026", "Energy Efficiency 2026"})
        self.assertFalse(any(r["published_at"] > "2026-11-26" for r in parse("wb_news")))  # a wrong date in the future is dropped
        fr = parse("fedreg")[0]
        self.assertEqual(fr["doc"], "pdf")
        self.assertTrue(fr["media"].startswith("https://"))

    def test_future_items_only_for_calendar_feeds(self):
        rows = parse("boc_cal")
        self.assertTrue(rows and all(r["future"] for r in rows))

    def test_html_instead_of_feed(self):
        with self.assertRaises(SourceError):
            rf.parse(rf.FEED_BY_ID["fed_press"], "<!DOCTYPE html><html><body>blocked</body></html>", NOW)
        with self.assertRaises(SourceError):
            rf.parse(rf.FEED_BY_ID["wb_news"], "<html>", NOW)

    def test_podcast(self):
        eps = rf.parse_podcast(rf.PODCAST_BY_ID["bi_ficc"], FIX["podcast_bi_ficc"], now=NOW)
        self.assertEqual(len(eps), 2)
        self.assertTrue(eps[0]["url"].startswith("https://"))
        self.assertGreater(eps[0]["duration_s"], 60)
        self.assertEqual([rf.duration_s(x) for x in ("1234", "20:34", "1:02:03", "x")], [1234, 1234, 3723, None])

    def test_canonical_url(self):
        self.assertEqual(rf.canonical("http://A.com/x/?utm_source=rss&id=3#frag"), "https://a.com/x?id=3")
        self.assertEqual(rf.canonical("javascript:alert(1)"), "")
        self.assertEqual(rf.item_key("https://a.com/x"), rf.item_key("http://a.com/x/?utm_medium=feed"))

    def test_registry_shape(self):
        self.assertEqual(len({f["id"] for f in rf.FEEDS}), len(rf.FEEDS))
        self.assertGreaterEqual(len(rf.FEEDS), 120)
        self.assertGreaterEqual(len(rf.CORE), 20)
        kinds = {k[0] for k in tax.KINDS}
        for f in rf.FEEDS:
            self.assertTrue(set(f["nodes"]) <= set(tax.NODES), f["id"])
            self.assertTrue(set(f["regions"]) <= {r[0] for r in tax.REGIONS}, f["id"])
            self.assertTrue(set(f["coverages"]) <= {c[0] for c in tax.COVERAGES}, f["id"])
            self.assertIn(f["kind"], kinds)
            self.assertIn(f["parser"], {*rf.PARSERS, "local"})
            self.assertTrue(f["licence"] and (f["url"].startswith("https://") or f["parser"] == "local"), f["id"])
        for p in rf.PODCASTS:
            self.assertTrue(set(p["nodes"]) <= set(tax.NODES) and p["url"].startswith("https://"), p["id"])


class TaxonomyTest(unittest.TestCase):
    def test_shape(self):
        for nid, v in tax.NODES.items():
            self.assertRegex(nid, r"^[a-z0-9_]+$")
            self.assertTrue(v["parent"] is None or v["parent"] in tax.NODES, nid)
            for s in v["series"]:
                self.assertIn(s, tax.SERIES, nid)
            for t in v["br"]:
                self.assertRegex(t, r"^[A-Z0-9]{4}\d{1,2}$")
            for t in v["us"]:
                self.assertRegex(t, r"^[A-Z]{1,5}$")
        aliases = [a for v in tax.NODES.values() for a in v["aliases"]]
        self.assertEqual(sorted(a for a in set(aliases) if aliases.count(a) > 1), [], "aliases clash")
        self.assertEqual(set(tax.CHILDREN["eq"]), {"comm", "disc", "stap", "energy", "fin", "hc", "indu", "mat", "re", "tech", "util"})

    def test_series(self):
        for sid, s in tax.SERIES.items():
            self.assertIn(s["freq"], "DWMQA")
            self.assertIn(s["kind"], ("pct", "pp", "diff"))
            self.assertIn(s["good"], ("up", "down", "none"))
            self.assertTrue(s["pt"] and s["en"] and s["unit"], sid)
            self.assertIn(sid.split(":")[0], tax.PUBLIC_PREFIXES)
            self.assertIn(sid, tax.SERIES_NODE, "every series belongs to a node")
            self.assertNotEqual(sid, "YF:^MOVE")  # resolves to another index
        for d in tax.SPOTLIGHTS.values():
            self.assertTrue(all(i in tax.SERIES for i in d["ids"]))
        for t in tax.THEMES:
            self.assertTrue(all(i in tax.SERIES for i in t["series"]), t["id"])
            tax.words_rx(t["words"])
        self.assertTrue(all(i in tax.SERIES for g in tax.SURVEYS for i in g[2]) and all(i in tax.SERIES for i in tax.HOME_SERIES))

    def test_words(self):
        rx = tax.words_rx(["ev", "net.zero", "credito* de carbono"])
        self.assertTrue(rx.search("new ev plant") and rx.search("net-zero goal") and rx.search("creditos de carbono"))
        for bad in ("evento", "nivel", "every"):
            self.assertIsNone(rx.search(bad))

    def test_resolve(self):
        for q, want in (("BANCOS", "banks"), ("banks", "banks"), ("PETR4", "ioil"), ("NVDA", "semis"), ("JPM US", "banks"), ("Semicondutores", "semis"), ("ESG", "esg"), ("tech", "tech")):
            self.assertEqual(bi.resolve(q)[0], want, q)
        node, choices = bi.resolve("oleo")
        self.assertIsNone(node)
        self.assertIn("cong", choices)
        self.assertEqual(bi.resolve("zzzz"), (None, []))

    def test_headline_series_mix_children(self):
        ids = tax.headline_series("energy", 12)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("YF:XLE", ids)


class ClassifyTest(unittest.TestCase):
    def item(self, feed, title, summary=""):
        return bi_rank.classify(rf.FEED_BY_ID[feed], {"title": title, "summary": summary, "cats": []})

    def test_defaults_and_words(self):
        c = self.item("liberty", "As Corporate Bond Markets Grow, Is Bank Lending Shrinking?", "Banks and deposits.")
        self.assertEqual(c["nodes"][0], "econ_us")
        self.assertIn("banks", c["nodes"])
        self.assertIn("credit", c["coverages"])

    def test_word_boundaries(self):
        c = self.item("eixos", "Evento discute gastos e nível de empowerment no setor")
        self.assertEqual(c["nodes"], ["energy"])

    def test_country_nodes_only_from_macro_publishers(self):
        self.assertNotIn("econ_cn", self.item("gmk", "Iron ore futures in China hit a four-year low")["nodes"])
        c = self.item("bis_wp", "Monetary policy in China")
        self.assertIn("econ_cn", c["nodes"])
        self.assertEqual(c["regions"], ["APAC"])

    def test_regions(self):
        self.assertEqual(self.item("pvmag", "Italy awards 16 GWh of battery storage")["regions"], ["EMEA"])
        r = self.item("wto", "Latin American exports slow")["regions"]
        self.assertIn("LATAM", r)
        self.assertNotIn("NA", r)

    def test_tickers_and_themes(self):
        c = self.item("retaildive", "Walmart and $AMZN expand drone delivery", "Best Buy follows.")
        self.assertTrue({"WMT.US", "AMZN.US", "BBY.US"} <= set(c["tickers"]))
        self.assertIn("company", c["coverages"])
        self.assertIn("solar", self.item("pvmag", "Perovskite solar cell record")["themes"])

    def test_score_and_diversify(self):
        base = {"kind": "analysis", "nodes": ["banks"], "lang": "en", "feed": "x", "publisher": "X"}
        fresh = bi_rank.score({**base, "published_at": "2026-11-25T19:00:00Z"}, NOW, {"banks"}, "en")
        old = bi_rank.score({**base, "published_at": "2026-11-15T19:00:00Z"}, NOW, {"banks"}, "pt")
        self.assertGreater(fresh["score"], old["score"])
        self.assertEqual(fresh["parts"]["lang"], 0.5)
        undated = bi_rank.score({**base, "published_at": None, "collected_at": "2026-11-25T19:59:00Z"}, NOW, None, outlets=9)
        self.assertLess(undated["parts"]["recency"], fresh["parts"]["recency"])
        self.assertEqual(undated["parts"]["outlets"], 3.0)
        items = [{"feed": "a", "publisher": "A", "key": i} for i in range(5)] + [{"feed": "b", "publisher": "B", "key": 9}]
        self.assertEqual([i["key"] for i in bi_rank.diversify(items, 3, 2)], [0, 1, 9])


class KeyDataTest(unittest.TestCase):
    def test_change_rules(self):
        self.assertAlmostEqual(bi_keydata.change_of(110, 100, "pct")[0], 10)
        self.assertEqual(bi_keydata.change_of(5.0, 4.5, "pp"), (0.5, "pp"))
        self.assertEqual(bi_keydata.change_of(150, 100, "diff"), (50, "abs"))
        self.assertEqual(bi_keydata.change_of(-5, 10, "pct"), (-15, "abs"))   # sign change
        self.assertEqual(bi_keydata.change_of(5, 0, "pct"), (5, "abs"))       # zero base
        self.assertGreater(bi_keydata.change_of(-90, -100, "pct")[0], 0)      # a smaller negative is a rise

    def test_headlines(self):
        h = bi_keydata.headline
        self.assertEqual(h("US retail sales", 748220.0, "US$ m", 1.24, "pct", "MoM", "en"), "US retail sales Rises 1.2% to 748,220 US$ m MoM")
        self.assertEqual(h("Inadimplência", 4.98, "%", -0.07, "pp", "MoM", "pt"), "Inadimplência cai 0,07 p.p., para 4,98% (no mês)")
        self.assertEqual(h("Selic", 13.75, "% a.a.", 0.0, "pp", "DoD", "pt"), "Selic fica estável em 13,75% a.a. (no dia)")
        self.assertEqual(h("Index", 136.3, "index", 0.04, "pct", "MoM", "en"), "Index Unchanged at 136.3 MoM")
        self.assertNotIn("%", h("Payrolls", 159293, "k", 119.0, "abs", "MoM", "en"))

    def test_reduce_and_row(self):
        obs = [{"date": f"{2020 + i // 12}-{i % 12 + 1:02d}-01", "value": 100 + i + (i % 3)} for i in range(40)]
        rec = bi_keydata.reduce("SGS:1378", {"obs": obs, "source": "BCB SGS", "ingested_at": "x"}, tax.SERIES["SGS:1378"])
        self.assertEqual((rec["date"], rec["prev_date"]), (obs[-1]["date"], obs[-2]["date"]))
        self.assertIsNotNone(rec["z"])
        self.assertIsNotNone(rec["yoy"])
        self.assertEqual(len(rec["spark"]), 40)
        row = bi_keydata.kd_row("SGS:1378", rec)
        self.assertEqual((row["period"], row["node"]), ("MoM", "autos"))
        self.assertTrue(row["headline_pt"].startswith("Vendas de autoveículos"))
        empty = bi_keydata.kd_row("SGS:1378", {"id": "SGS:1378", "error": "HTTP 500", "epoch": 0})
        self.assertEqual((empty["value"], empty["error"]), (None, "HTTP 500"))
        with self.assertRaises(SourceError):
            bi_keydata.reduce("SGS:1378", {"obs": [], "source": "x"}, tax.SERIES["SGS:1378"])

    def test_zscore(self):
        self.assertGreater(bi_keydata.zscore([100 + (i % 2) for i in range(30)] + [110], "diff"), 3)
        self.assertIsNone(bi_keydata.zscore([1, 1, 1], "diff"))
        self.assertIsNone(bi_keydata.zscore([5] * 40, "diff"))  # no variation: no z

    def test_crack(self):
        data = {"FRED:DGASNYH": 2.0, "FRED:DHOILNYH": 3.0, "FRED:DCOILWTICO": 80.0}
        with mock.patch.object(bi_keydata, "fetch", side_effect=lambda i, y: {"obs": [{"date": "2026-11-24", "value": data[i]}], "source": "FRED"}):
            s = bi_keydata._crack(1)
        self.assertEqual(s["obs"][0]["value"], round((2 * 2 * 42 + 3 * 42) / 3 - 80, 4))

    def test_mix_limits_daily(self):
        rows = [{"freq": "D", "id": i} for i in range(5)] + [{"freq": "M", "id": 9}, {"freq": "M", "id": 8}]
        self.assertEqual([r["id"] for r in bi_keydata.mix(rows, 4)], [0, 1, 9, 8])

    def test_pick_spotlight(self):
        recs = {"SGS:21082": {"date": "2026-11-01", "z": 0.2}, "FRED:IPG3344S": {"date": "2026-10-01", "z": 2.4}, "FRED:BAMLH0A0HYM2": {"date": "2026-06-01", "z": 9.0}}
        self.assertEqual(bi_keydata.pick_spotlight(None, recs, date(2026, 11, 25)), ("semis", 2.4))  # the stale daily one is out
        self.assertEqual(bi_keydata.pick_spotlight("banks", recs, date(2026, 11, 25))[0], "banks")
        self.assertIsNone(bi_keydata.pick_spotlight("advertising", {}, date(2026, 11, 25))[0])

    def test_failed_refresh_keeps_values(self):
        store.db()
        ok = {"obs": [{"date": "2026-10-01", "value": 1.0}, {"date": "2026-11-01", "value": 2.0}], "source": "s"}
        with mock.patch.object(bi_keydata, "fetch", return_value=ok):
            bi_keydata.refresh("SGS:1455")
        with mock.patch.object(bi_keydata, "fetch", side_effect=SourceError("BCB SGS", "HTTP 500")):
            r = bi_keydata.refresh("SGS:1455")
        self.assertEqual((r["value"], r["stale"]), (2.0, True))
        self.assertIn("500", r["error"])

    def test_private_ids_refused(self):
        with self.assertRaises(ValueError):
            bi.h_keydata({"ids": "CIX:MINE"})


def _iso(days=0.0):
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _row(fid, title, days=0.1, **kw):
    f = rf.FEED_BY_ID[fid]
    url = "https://x.com/" + "-".join(title.lower().split())
    return {"key": rf.item_key(url), "feed": fid, "kind": f["kind"], "title": title, "url": url, "summary": None, "authors": [],
            "published_at": _iso(days), "lang": f["lang"], "doc": None, "media": None, "future": False, "cats": [], **kw}


class StoreTest(unittest.TestCase):
    def setUp(self):
        conn = bi_feed._db()
        conn.execute("DELETE FROM bi_item")
        conn.execute("DELETE FROM bi_feed_state")
        conn.execute("DELETE FROM kv WHERE k='bi:prefs'")
        conn.commit()
        bi_feed._touch()

    def save(self, fid, *rows):
        return bi_feed.save_rows(rf.FEED_BY_ID[fid], list(rows), None)

    def test_round_trip_and_filters(self):
        self.assertEqual(self.save("bankingdive", _row("bankingdive", "Regional bank deposits fall", authors=["Ana Souza"])), 1)
        self.assertEqual(self.save("bankingdive", _row("bankingdive", "Regional bank deposits fall", authors=["Ana Souza"])), 0)  # same link: not twice
        self.save("teletime", _row("teletime", "Anatel aprova leilão do 6G", 0.2))
        self.save("bis_wp", _row("bis_wp", "Monetary policy in China", 3))
        q = bi_feed.query(node="fin")
        self.assertEqual([i["title"] for i in q["items"]], ["Regional bank deposits fall"])
        self.assertEqual(q["facets"]["regions"]["BR"], 0)
        self.assertEqual(bi_feed.query(region="BR")["total"], 1)
        self.assertEqual(bi_feed.query(author="ana souza")["total"], 1)
        self.assertEqual(bi_feed.query(q="anatel;leilao")["total"], 1)  # accents ignored, AND
        self.assertEqual(bi_feed.query(kind="paper")["items"][0]["code"], "BIS")
        self.assertEqual(set(bi_feed.query(view="best")["items"][0]["why"]["parts"]), {"kind", "recency", "outlets", "node", "lang"})
        self.assertEqual(bi_feed.counts30()["eq"], 2)
        item = bi_feed.query(node="banks")["items"][0]
        for k in ("key", "feed", "publisher", "code", "kind", "title", "url", "summary", "authors", "published_at", "lang", "nodes", "regions", "coverages", "themes", "tickers", "doc",
                  "media", "saved", "why"):
            self.assertIn(k, item)

    def test_bnef_group(self):
        self.save("pvmag", _row("pvmag", "Solar module prices fall"))
        self.save("bankingdive", _row("bankingdive", "Bank merger closes"))
        self.save("eetimes", _row("eetimes", "Battery storage chips for the grid"))
        self.assertEqual({i["feed"] for i in bi_feed.query(group="bnef")["items"]}, {"pvmag", "eetimes"})

    def test_disabled_feed_is_not_listed(self):
        self.save("pvmag", _row("pvmag", "Solar module prices fall"))
        bi_feed.set_enabled("pvmag", False)
        self.assertEqual(bi_feed.query()["total"], 0)
        self.assertNotIn("pvmag", {f["id"] for f in bi_feed.due_feeds()})
        with self.assertRaises(LookupError):
            bi_feed.set_enabled("nope", True)

    def test_clusters(self):
        t = [{"key": "a", "title": "Medicare sets 2028 prices for 13 drugs under negotiation law", "tickers": [], "at": 1000.0},
             {"key": "b", "title": "Medicare sets 2028 prices for 13 drugs under Biden-era law", "tickers": [], "at": 2000.0},
             {"key": "c", "title": "Copper hits a record on mine outage in Chile", "tickers": [], "at": 1500.0}]
        got = bi_feed.clusters(t)
        self.assertEqual((got["b"], got["c"]), ("a", "c"))

    def test_undated_items_do_not_lead(self):
        self.save("nber", _row("nber", "A working paper on banks", published_at=None))
        self.save("bankingdive", _row("bankingdive", "Bank news of today", 0.5))
        items = bi_feed.query()["items"]
        self.assertEqual([i["feed"] for i in items], ["bankingdive", "nber"])
        self.assertIsNone(items[1]["published_at"])

    def test_backoff_and_due(self):
        f = rf.FEED_BY_ID["fed_press"]
        self.assertEqual([bi_feed.interval_s(f, {"fails": n}) for n in (0, 1, 9)], [3600, 7200, 6 * 3600])
        self.assertEqual(bi_feed.interval_s(rf.FEED_BY_ID["nber"], {"fails": 3}), 720 * 60)  # never below its own interval
        self.assertNotIn("fed_press", {x["id"] for x in bi_feed.due_feeds({"fed_press": {"enabled": 1, "last_polled_at": 1000.0, "fails": 0}}, now=1100.0)})

    def test_poll_records_errors_and_keeps_others(self):
        feeds = [rf.FEED_BY_ID["fed_press"], rf.FEED_BY_ID["bis_wp"]]

        def fetch(feed, etag=None, modified=None):
            if feed["id"] == "bis_wp":
                raise SourceError("Feed: BIS", "HTTP 503", 503)
            return [_row("fed_press", "Fed statement on bank capital rules")], {"etag": "E1", "modified": None}

        live = mock.patch.multiple(config, MODE="live")
        on = mock.patch.object(bi_feed, "connector_off", return_value=False)
        with live, on, mock.patch.object(rf, "fetch", side_effect=fetch):
            out = bi_feed.poll(feeds, 2)
        self.assertEqual((out["polled"], out["new"], list(out["errors"])), (2, 1, ["bis_wp"]))
        st = bi_feed.state()
        self.assertEqual((st["fed_press"]["etag"], st["fed_press"]["fails"], st["bis_wp"]["fails"]), ("E1", 0, 1))
        m = bi_feed.meta("banks", bi_feed.query()["items"])
        self.assertEqual(m["feeds"]["failed"], 1)
        self.assertEqual(m["status"]["state"], "collecting")
        with live, on, mock.patch.object(rf, "fetch", return_value=(None, {"etag": "E1", "modified": None})):  # 304: nothing new, not an error
            bi_feed.poll(feeds[:1], 1)
        s = bi_feed.state()["fed_press"]
        self.assertEqual((s["etag"], s["last_error"], s["last_count"]), ("E1", None, 1))

    def test_model_call_without_permission_sees_no_choices(self):
        self.save("pvmag", _row("pvmag", "Solar module prices fall"))
        key = bi_feed.query()["items"][0]["key"]
        bi.h_my_save({"save": key})
        bi_feed.set_enabled("pvmag", False)
        with ai_exposure.model_call(False):
            items = bi_feed.query()["items"]
            self.assertEqual([(i["key"], i["saved"]) for i in items], [(key, False)])
            with self.assertRaises(PermissionError):
                bi_feed.query(view="saved")
        self.assertEqual(bi_feed.query()["total"], 0)

    def test_prune(self):
        self.save("bankingdive", _row("bankingdive", "Old bank story", 90))
        self.save("nber", _row("nber", "Old paper about banks", 200))
        store.db().execute("UPDATE bi_item SET collected_at='2020-01-01T00:00:00+00:00'")
        store.db().commit()
        bi_feed.prune()
        self.assertEqual([r["feed"] for r in store.rows("SELECT feed FROM bi_item")], ["nber"])

    def test_my_bi(self):
        self.save("bankingdive", _row("bankingdive", "Regional bank deposits fall"))
        key = bi_feed.query()["items"][0]["key"]
        out = bi.h_my_save({"pins": [{"kind": "node", "id": "banks"}, {"kind": "series", "id": "SGS:21082"}], "save": key, "prefs": {"node": "fin", "refresh_min": 10}})
        self.assertEqual([p["id"] for p in out["pins"]], ["banks", "SGS:21082"])
        self.assertTrue(out["saved"][0]["saved"])
        self.assertTrue(bi_feed.query()["items"][0]["saved"])
        store.db().execute("DELETE FROM bi_item")  # the store forgets it: the saved snapshot stays
        store.db().commit()
        self.assertEqual(bi_feed.query(view="saved")["items"][0]["title"], "Regional bank deposits fall")
        self.assertEqual(bi.h_my_save({"unsave": key})["saved"], [])
        for bad in ({}, {"pins": [{"kind": "series", "id": "CIX:X"}]}, {"pins": [{"kind": "node", "id": "nope"}]}, {"prefs": {"foo": 1}}, {"prefs": {"refresh_min": 0}}):
            with self.assertRaises(ValueError):
                bi.h_my_save(bad)
        with self.assertRaises(LookupError):
            bi.h_my_save({"save": "missing"})

    def test_home_never_waits(self):
        with mock.patch.object(bi_keydata, "fetch", side_effect=AssertionError("home must not fetch")), mock.patch.object(bi_keydata, "refresh_later", return_value=False), \
                mock.patch.object(bi_keydata, "_build_later"), mock.patch.object(bi_feed, "kick_if_empty", return_value=True) as kick:
            h = bi.h_home({"node": "telecom", "lang": "pt"})
        kick.assert_called_once()
        self.assertEqual((h["featured"], h["best"], h["meta"]["status"]["state"]), ([], [], "empty"))
        self.assertEqual(h["node"]["id"], "telecom")

    def test_first_run_starts_a_job(self):
        with mock.patch.multiple(config, MODE="live"), mock.patch.object(bi_feed, "connector_off", return_value=False), \
                mock.patch.object(bi_feed, "_start_job", return_value=True) as start, mock.patch.object(bi_feed, "_kicked_at", 0.0):
            self.assertTrue(bi_feed.kick_if_empty())
        self.assertEqual(start.call_args[0][1:], ("first", len(rf.FEEDS)))

    def test_routes_without_data(self):
        with mock.patch.object(bi_feed, "kick_if_empty", return_value=False):
            self.assertEqual(bi.h_search({})["nodes"], [])
            self.assertIn("SGS:21082", [s["id"] for s in bi.h_search({"q": "inadimplencia", "limit": "20"})["series"]])
            self.assertEqual(len(bi.h_taxonomy({})["nodes"]), len(tax.NODES))
            self.assertIn("companies", bi.h_node({}, "banks")["pages"])
            self.assertTrue(bi.h_directory({})["no_feed"])
            self.assertEqual(len(bi.h_coverage({})["rows"]), 17)
            self.assertEqual(len(bi.h_feeds({})["feeds"]), len(rf.FEEDS))
            with self.assertRaises(LookupError):
                bi.h_home({"node": "nope"})
            with self.assertRaises(ValueError):
                bi.h_research({"view": "most_read"})

    def test_brief_without_key(self):
        with mock.patch.object(ai, "_key", side_effect=ValueError("sem chave / no key")):
            self.assertEqual(bi.h_brief({"node": "banks"}), {"disabled": "sem chave / no key"})

    def test_brief_prompt_has_only_public_text(self):
        self.save("bankingdive", _row("bankingdive", "Regional bank deposits fall", summary="Deposits fell 2%."))
        sent = {}

        def call(feature, req, ref=None, **kw):
            sent.update(feature=feature, req=req)
            return {"content": [{"type": "text", "text": "Deposits fell [1]."}], "model": "m", "_cost": 0.001}

        with mock.patch.object(ai, "_key", return_value="k"), mock.patch.object(ai, "require_consent"), mock.patch.object(ai, "call", side_effect=call):
            out = bi.h_brief({"node": "banks", "lang": "en"})
            again = bi.h_brief({"node": "banks", "lang": "en"})
        self.assertEqual((out["markdown"], out["items"][0]["n"], again["cached"]), ("Deposits fell [1].", 1, True))
        self.assertIn("[1] ", sent["req"]["messages"][0]["content"])


class PeerTest(unittest.TestCase):
    RAW = {"name": "PETR4", "description": "Petrobras", "close": 41.42, "currency": "BRL", "change": 2.15, "price_target_average": 60.48, "recommendation_mark": 1.09,
           "earnings_release_next_date": 1803470400, "ex_dividend_date_upcoming": 1796688000, "price_earnings_ttm": 3.8}

    def test_row(self):
        r = bi.peer_row(self.RAW, "BR", 94.6e9)
        self.assertEqual((r["id"], r["mcap_usd"], r["next_earnings"], r["ex_dividend"]), ("PETR4", 94.6e9, "2027-02-24", "2026-12-08"))
        self.assertAlmostEqual(r["upside"], (60.48 / 41.42 - 1) * 100)
        odd = bi.peer_row({**self.RAW, "price_target_average": 4000.0}, "US", None)  # another unit: not shown
        self.assertEqual((odd["id"], odd["target"], odd["upside"]), ("PETR4.US", None, None))

    def test_scan_merges_and_skips_classes(self):
        fixed = [{"symbol": "BMFBOVESPA:ITUB4", "name": "ITUB4"}]
        ind = [{"symbol": "BMFBOVESPA:ITUB3", "name": "ITUB3"}, {"symbol": "BMFBOVESPA:BNBR3", "name": "BNBR3"}, {"symbol": "BMFBOVESPA:BNBR4", "name": "BNBR4"}]

        def scan(market, cols, flt, *a, **kw):
            r = fixed if flt[0]["left"] == "name" else ind
            return len(r), [{**{c: None for c in cols}, **x} for x in r]

        with mock.patch.object(tvs, "scan", side_effect=scan):
            got = bi._scan_market("BR", ["ITUB4"], ["Major Banks"], 15)
        self.assertEqual([r["id"] for r in got], ["ITUB4", "BNBR3"])  # one class per company

    def test_median(self):
        self.assertEqual((bi.median([3, None, 1, 2]), bi.median([1, 2]), bi.median([None])), (2, 1.5, None))


if __name__ == "__main__":
    unittest.main()
