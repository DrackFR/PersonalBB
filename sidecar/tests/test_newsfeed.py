"""News pipeline: RSS parsing, topics, ticker tagging and story clustering (offline)."""

import unittest
from datetime import datetime, timedelta, timezone

import _isolation  # noqa: F401  (temp state/data dirs before importing the worker)

from personalbb_worker import newsfeed, store


def _rfc822(days_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%a, %d %b %Y %H:%M:%S +0000")


RSS = f"""<?xml version="1.0" encoding="UTF-8"?><rss><channel>
<item><title><![CDATA[Petrobras (PETR4) anuncia dividendos de R$ 10 bi]]></title>
<link>https://www.infomoney.com.br/mercados/petrobras-dividendos/</link><guid isPermaLink="false">https://www.infomoney.com.br/?p=1</guid>
<pubDate>{_rfc822(0.1)}</pubDate><category><![CDATA[Mercados]]></category>
<description><![CDATA[<figure><img src="x.jpg" alt="a &quot;quoted&quot; > caption"></figure><p>A estatal aprovou o pagamento&nbsp;de proventos.</p>
<p>The post Petrobras anuncia appeared first on InfoMoney.</p>]]></description></item>
<item><title>Matéria antiga</title><link>https://www.infomoney.com.br/old/</link><pubDate>{_rfc822(30)}</pubDate></item>
<item><title>Sem link</title></item>
</channel></rss>"""


class ParseTest(unittest.TestCase):
    def test_press_rss(self):
        rows = newsfeed.parse_press("infomoney", RSS)
        self.assertEqual(len(rows), 1)  # old item (>10 days) and item without link are dropped
        r = rows[0]
        self.assertEqual(r["title"], "Petrobras (PETR4) anuncia dividendos de R$ 10 bi")
        self.assertEqual(r["key"], "infomoney:https://www.infomoney.com.br/?p=1")
        self.assertEqual(r["category"], "Mercados")
        self.assertEqual(r["summary"], "A estatal aprovou o pagamento de proventos.")
        self.assertTrue(r["published_at"].endswith("Z"))

    def test_dates(self):
        self.assertEqual(newsfeed.rss_date("2026-10-26T18:16:27"), "2026-10-26T21:16:27Z")  # Exame: Brasília time without zone
        self.assertEqual(newsfeed.rss_date("Mon, 26 Oct 2026 18:16:27 -0300"), "2026-10-26T21:16:27Z")
        future = (datetime.now(timezone.utc) + timedelta(hours=2)).strftime("%a, %d %b %Y %H:%M:%S +0000")
        self.assertIsNone(newsfeed.rss_date(future))
        self.assertIsNone(newsfeed.rss_date("not a date"))

    def test_lead_truncation(self):
        text = "palavra " * 80
        out = newsfeed.lead(text.strip())
        self.assertTrue(out.endswith("…") and len(out) <= 301)


class TopicTest(unittest.TestCase):
    def test_topics(self):
        self.assertIn("inflacao", newsfeed.topics_of("IPCA-15 fica em 0,32% em outubro"))
        self.assertIn("juros", newsfeed.topics_of("Copom mantém Selic em 13,75%"))
        self.assertIn("mercados", newsfeed.topics_of("Ouro sobe e supera US$ 4 mil por onça"))
        self.assertNotIn("mercados", newsfeed.topics_of("Harry Kane ganha a Bola de Ouro"))
        self.assertNotIn("mercados", newsfeed.topics_of("Bolsa Família tem novo calendário"))
        self.assertIn("mercados", newsfeed.topics_of("Bolsas sobem com dados dos EUA"))


class TickerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        conn = store.db()
        # Only these issuers: other modules share the test database and may add, e.g., ITUB3 for the same company.
        conn.execute("DELETE FROM security WHERE cd_cvm IN ('9512','4170','19348','5410') OR substr(ticker,1,4) IN ('PETR','VALE','ITUB','WEGE')")
        conn.executemany("INSERT OR REPLACE INTO security(id, ticker, name, cd_cvm, source, ingested_at) VALUES (?,?,?,?,?,?)", [
            ("BR:PETR4", "PETR4", "PETROBRAS", "9512", "t", "t"), ("BR:PETR3", "PETR3", "PETROBRAS", "9512", "t", "t"),
            ("BR:VALE3", "VALE3", "VALE", "4170", "t", "t"), ("BR:ITUB4", "ITUB4", "ITAUUNIBANCO", "19348", "t", "t"),
            ("BR:WEGE3", "WEGE3", "WEG", "5410", "t", "t")])
        conn.executemany("INSERT OR REPLACE INTO company(cd_cvm, name, trade_name, source, ingested_at) VALUES (?,?,?,?,?)", [
            ("9512", "PETRÓLEO BRASILEIRO S.A. - PETROBRAS", "PETROBRAS", "t", "t"), ("4170", "VALE S.A.", "VALE", "t", "t"),
            ("19348", "ITAÚ UNIBANCO HOLDING S.A.", "ITAUUNIBANCO", "t", "t"), ("5410", "WEG S.A.", "WEG", "t", "t")])
        conn.commit()
        newsfeed._dict_cache["dict"] = None

    def test_tagging(self):
        d = newsfeed.ticker_dict()
        self.assertEqual(newsfeed.tickers_of("Petrobras eleva produção no pré-sal", d), ["PETR3", "PETR4"])
        self.assertEqual(newsfeed.tickers_of("Lucro do Itaú Unibanco supera estimativas", d), ["ITUB4"])  # extra alias
        self.assertEqual(newsfeed.tickers_of("VALE3 sobe 2%", d), ["VALE3"])           # explicit code
        self.assertEqual(newsfeed.tickers_of("Vale a pena investir em CDB?", d), [])   # 'VALE' is ambiguous: alias stop-list
        self.assertEqual(newsfeed.tickers_of("WEG anuncia aquisição", d), ["WEGE3"])   # short name in capitals counts
        self.assertEqual(newsfeed.tickers_of("Weg de bicicleta", d), [])              # …but not in mixed case


class ClusterTest(unittest.TestCase):
    def test_same_story(self):
        titles = ["Copom mantém Selic em 13,75% e sinaliza cautela", "Copom mantém a Selic em 13,75%, diz BC",
                  "Ibovespa sobe com exterior", "Dólar cai a R$ 5,30", "Petrobras anuncia dividendos",
                  "Vale divulga produção do 3º trimestre", "Inflação nos EUA desacelera"]
        refs = [{"key": str(i), "cluster": str(i), "words": newsfeed.title_words(t), "tickers": [], "at": 1000.0} for i, t in enumerate(titles)]
        same = newsfeed.story_matcher([r["words"] for r in refs])
        self.assertTrue(same(refs[0], refs[1]))
        self.assertFalse(same(refs[0], refs[2]))
        far = {**refs[1], "at": 1000.0 + 30 * 3600}
        self.assertFalse(same(refs[0], far))  # more than 24 h apart


class FeedFilterTest(unittest.TestCase):
    def setUp(self):
        # Only this class's stories: other modules (newssignals, home) leave their own news_item rows in the shared database.
        newsfeed._db().execute("DELETE FROM news_item")
        newsfeed._db().commit()

    def test_choices_do_not_shrink_with_filters(self):
        conn = newsfeed._db()
        now = datetime.now(timezone.utc)
        rows = [("infomoney:a", "infomoney", "Copom mantém Selic", '["juros"]'), ("valor:b", "valor", "IPCA desacelera", '["inflacao"]'),
                ("bcb_notas:c", "bcb_notas", "Reservas sobem", '["cambio"]')]
        for i, (key, src, title, topics) in enumerate(rows):
            when = (now - timedelta(minutes=10 + i)).isoformat()
            conn.execute("INSERT OR REPLACE INTO news_item VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                         (key, src, None, title, "https://x/" + key, None, when, when, topics, "[]", key, None))
        conn.commit()
        everything = {t["id"] for t in newsfeed.feed()["topics"]}
        self.assertTrue({"juros", "inflacao", "cambio"} <= everything)
        f = newsfeed.feed(topic="juros")
        self.assertEqual([g["title"] for g in f["groups"]], ["Copom mantém Selic"])
        self.assertEqual({t["id"] for t in f["topics"]}, everything)                # topic choices unchanged
        self.assertEqual({t["id"] for t in newsfeed.feed(kind="oficial")["topics"]}, everything)
        self.assertEqual(newsfeed.feed(publisher="Valor")["topics"], newsfeed.feed()["topics"])

    def test_publisher_case_insensitive(self):
        # The UI stores the outlet upper-cased in the command tail (P:VALOR, P:G1, P:MONEY_TIMES).
        self.test_choices_do_not_shrink_with_filters()
        for name in ("Valor", "VALOR", "valor"):
            self.assertEqual([g["title"] for g in newsfeed.feed(publisher=name)["groups"]], ["IPCA desacelera"], name)

    def test_several_topics_and_outlets(self):
        # NEWS Opções picks several topics / outlets at once: a story matching any of them is kept.
        self.test_choices_do_not_shrink_with_filters()
        titles = lambda **kw: sorted(g["title"] for g in newsfeed.feed(**kw)["groups"])  # noqa: E731
        self.assertEqual(titles(topic="juros,inflacao"), ["Copom mantém Selic", "IPCA desacelera"])
        self.assertEqual(titles(publisher="VALOR,INFOMONEY"), ["Copom mantém Selic", "IPCA desacelera"])
        self.assertEqual(titles(topic="juros,inflacao", publisher="VALOR"), ["IPCA desacelera"])


if __name__ == "__main__":
    unittest.main()
