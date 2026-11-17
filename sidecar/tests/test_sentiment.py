"""PHEME (sentiment.py): what the lexicon scores and what it deliberately does not, the pure kernels, the archive that
outlives the feed, and the routes — offline, prices stubbed."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import math
import re
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import newsfeed, sentiment as S, store

TODAY = "2026-11-17"


def sc(title, summary=None):
    return S.score_item(title, summary)


class Lexicon(unittest.TestCase):
    def test_positive_and_negative_headlines(self):
        self.assertGreater(sc("Petrobras dispara após lucro recorde")["score"], 0.6)
        self.assertGreater(sc("Vale sobe com forte demanda da China")["score"], 0.3)
        self.assertLess(sc("Ações da Americanas despencam após rombo")["score"], -0.6)
        self.assertLess(sc("Empresa pede recuperação judicial")["score"], -0.6)
        self.assertGreater(sc("Itaú supera expectativas no 3T")["score"], 0.4)
        self.assertLess(sc("Banco rebaixa recomendação e ação cai")["score"], -0.5)

    def test_english(self):
        self.assertGreater(sc("Embraer shares surge after it beats estimates")["score"], 0.6)
        self.assertLess(sc("Petrobras stock plunges on fraud probe")["score"], -0.7)
        self.assertLess(sc("Company doesn't improve margins")["score"], 0)  # n't → not

    def test_score_is_bounded_and_squashed(self):
        self.assertAlmostEqual(S.squash(1.0), 1 / 3, places=6)
        self.assertAlmostEqual(S.squash(2.0), 2 / math.sqrt(12), places=6)
        self.assertEqual(S.squash(0.0), 0.0)
        many = sc(" ".join(["dispara"] * 30))["score"]
        self.assertLess(many, 1.0)
        self.assertGreater(many, 0.99)

    def test_longest_phrase_wins_and_tokens_are_used_once(self):
        r = sc("Recuperação judicial da empresa")
        self.assertEqual([h["term"] for h in r["hits"]], ["recuperacao judicial"])
        self.assertEqual(r["hits"][0]["c"], -3.0)
        self.assertEqual([h["term"] for h in sc("Recuperação das vendas")["hits"]], ["recuperacao"])
        self.assertEqual([h["term"] for h in sc("Analista eleva preço-alvo da Weg")["hits"]], ["eleva preco alvo"])

    def test_negation(self):
        plain, neg = sc("Ação sobe")["raw"], sc("Ação não sobe")["raw"]
        self.assertAlmostEqual(neg, plain * S.NEG_FACTOR)
        self.assertTrue(sc("Ação não sobe")["hits"][0]["neg"])
        self.assertGreater(sc("Balanço sem prejuízo")["score"], 0)
        self.assertLess(sc("Ação não sobe")["score"], 0)
        # Portuguese "no" (= "in the") is not a negator
        self.assertLess(sc("Petrobras cai no pregão")["score"], 0)
        self.assertFalse(sc("No mercado, ações caem")["hits"][0]["neg"])
        # a negator 4 tokens away is too far
        self.assertFalse(sc("Não é verdade que a ação sobe")["hits"][0]["neg"])

    def test_boosters_and_dampers(self):
        base = sc("Ibovespa tem alta")["raw"]
        self.assertAlmostEqual(sc("Ibovespa tem forte alta")["raw"], base * S.BOOST)
        self.assertAlmostEqual(sc("Ibovespa tem alta expressiva")["raw"], base * S.BOOST)
        self.assertAlmostEqual(sc("Ibovespa tem leve alta")["raw"], base * S.DAMP)
        self.assertAlmostEqual(sc("Stock rises slightly")["raw"], sc("Stock rises")["raw"] * S.DAMP)
        self.assertEqual(sc("Ibovespa tem forte alta")["hits"][0]["deg"], 1)

    def test_inverse_subjects_flip_moves_only(self):
        self.assertGreater(sc("Selic cai")["score"], 0)
        self.assertGreater(sc("Queda da inflação anima a bolsa")["score"], 0)
        self.assertLess(sc("Inflação sobe")["score"], 0)
        self.assertLess(sc("Dívida da empresa cresce")["score"], 0)
        self.assertTrue(sc("Selic cai")["hits"][0]["flip"])
        self.assertGreater(sc("Rates fall")["score"], 0)
        # a non-move term never flips
        self.assertLess(sc("Prejuízo com juros")["score"], 0)
        self.assertFalse(sc("Prejuízo com juros")["hits"][0]["flip"])
        # the subject is too far away
        self.assertLess(sc("Juros futuros fecham estáveis e Ibovespa cai")["score"], 0)

    def test_deliberately_unscored(self):
        for w in S.UNSCORED:
            self.assertEqual(sc(w)["hits"], [], w)
        for h in ("Petrobras divulga lucro de R$ 30 bilhões no trimestre", "Vale aprova dividendos de R$ 2 por ação",
                  "Empresa anuncia aquisição de rival", "Dólar fecha a R$ 5,40", "Itaú: resultado do 3T sai na terça",
                  "Company reports quarterly profit", "Aumento de capital da Oi", "Ações de bancos: o que esperar"):
            r = sc(h)
            self.assertEqual(r["score"], 0.0, h)
            self.assertEqual(r["hits"], [], h)
        for w in S.UNSCORED:  # the lexicon itself never carries them
            self.assertNotIn((w,), S.LEX)

    def test_summary_weighs_half(self):
        only_title = sc("Ação sobe")["raw"]
        only_lead = sc("Notícia", "Ação sobe")["raw"]
        self.assertAlmostEqual(only_lead, only_title * S.SUMMARY_WEIGHT)
        self.assertEqual(sc("Notícia", "Ação sobe")["hits"][0]["in"], "lead")
        both = sc("Ação sobe", "Mas o lucro cai")
        self.assertAlmostEqual(both["raw"], 1.5 - 0.5 * 1.5)
        self.assertGreater(both["pos"], 0)
        self.assertLess(both["neg"], 0)

    def test_lexicon_data_is_clean(self):
        for table in (S.POSITIVE, S.MOVES_UP):
            self.assertTrue(all(0 < w <= 3 for w in table.values()))
        for table in (S.NEGATIVE, S.MOVES_DOWN):
            self.assertTrue(all(-3 <= w < 0 for w in table.values()))
        keys = [k for t in (S.POSITIVE, S.NEGATIVE, S.MOVES_UP, S.MOVES_DOWN) for k in t]
        self.assertEqual(len(keys), len(set(keys)), "a term in two tables")
        for k in keys:  # folded, lower case, single spaces: the form tokenize() produces
            self.assertEqual(" ".join(S.tokenize(k)), k)
        self.assertLessEqual(S.MAX_PHRASE, 4)

    def test_tokenize(self):
        self.assertEqual(S.tokenize("Preço-alvo da AÇÃO não sobe!"), ["preco", "alvo", "da", "acao", "nao", "sobe"])
        self.assertEqual(S.tokenize("It doesn’t rise"), ["it", "does", "not", "rise"])


class Kernels(unittest.TestCase):
    def test_daily_aggregate(self):
        sums, cnt, npos, nneg = S.daily_aggregate([0, 0, 2, 5, -1], [0.5, -0.3, 0.05, 0.9, 0.9], 3)
        self.assertEqual(cnt, [2, 0, 1])
        self.assertAlmostEqual(sums[0], 0.2)
        self.assertEqual(npos, [1, 0, 0])
        self.assertEqual(nneg, [1, 0, 0])

    def test_rolling_level_and_change(self):
        sums = [1.0, 0.0, 1.0, 1.0, -1.0, 0.0]
        cnt = [2, 0, 1, 1, 1, 0]
        lv = S.rolling_level(sums, cnt, 3, min_n=3)
        self.assertEqual(lv[:2], [None, None])
        self.assertAlmostEqual(lv[2], 2 / 3)
        self.assertIsNone(lv[3])  # 2 items only
        self.assertAlmostEqual(lv[4], 1 / 3)
        self.assertIsNone(lv[5])
        ch = S.window_change([0.1, None, 0.3, 0.5], 2)
        self.assertEqual(ch[:2], [None, None])
        self.assertAlmostEqual(ch[2], 0.2)
        self.assertIsNone(ch[3])

    def test_pearson(self):
        r, n = S.pearson([1, 2, 3, None, 4], [2, 4, 6, 1, 8])
        self.assertAlmostEqual(r, 1.0)
        self.assertEqual(n, 4)
        r, n = S.pearson([1, 2, 3], [3, 2, 1])
        self.assertAlmostEqual(r, -1.0)
        self.assertEqual(S.pearson([1, 2], [1, 2]), (None, 2))
        self.assertEqual(S.pearson([1, 1, 1], [1, 2, 3])[0], None)


# ------------------------------------------------------------------ archive and routes

def put(key, title, at, tickers, summary=None, off=None, source="infomoney"):
    conn = newsfeed._db()
    conn.execute("INSERT OR REPLACE INTO news_item VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                 (key, source, None, title, f"https://x.test/{key}", summary, at, at, "[]", json.dumps(tickers), key, off))
    conn.commit()


def day_iso(d: date, hour=13) -> str:
    return f"{d.isoformat()}T{hour:02d}:00:00Z"


class Bars:
    """prices_fn stand-in: weekday bars with returns alternating by a fixed pattern."""

    def __init__(self, start: date, end: date):
        self.start, self.end = start, end

    def rets(self):
        out, d, k = {}, self.start, 0
        while d <= self.end:
            if d.weekday() < 5:
                out[d.isoformat()] = 0.01 * (1 if (k * 7) % 3 else -1) * (1 + (k % 4) / 4)
                k += 1
            d += timedelta(days=1)
        return out

    def __call__(self, ticker):
        px, bars = 10.0, []
        for ds, r in self.rets().items():
            px *= 1 + r
            bars.append({"date": ds, "close": px, "adj_close": px, "volume": 1e6})
        return {"bars": bars, "sources": ["test"]}


class Archive(unittest.TestCase):
    def setUp(self):
        conn = store.db()
        newsfeed._db()
        S._db()
        for tbl in ("news_item", "news_source_state", "sentiment_item", "sentiment_tag"):
            conn.execute(f"DELETE FROM {tbl}")
        conn.commit()
        S._last_sync["at"] = 0.0
        p = mock.patch.object(S, "_today", return_value=TODAY)
        p.start()
        self.addCleanup(p.stop)

    def test_sync_scores_tags_and_outlives_the_feed(self):
        put("a", "Petrobras dispara", "2026-11-10T14:00:00Z", ["PETR4", "PETR3"])
        put("b", "Vale cai", "2026-11-10T02:00:00Z", ["VALE3"])  # 23:00 on the 9th in Brasília
        put("c", "IPCA sobe", "2026-11-10T14:00:00Z", [])                       # no ticker: not archived
        put("d", "Petrobras sobe", "2026-11-10T14:00:00Z", ["PETR4"], off="esporte")  # off topic: not archived
        self.assertEqual(S.sync(force=True)["scored"], 2)
        rows = {r["key"]: r for r in store.rows("SELECT * FROM sentiment_item")}
        self.assertEqual(set(rows), {"a", "b"})
        self.assertEqual(rows["b"]["day"], "2026-11-09")
        self.assertEqual(rows["a"]["lex"], S.LEX_VERSION)
        self.assertEqual(json.loads(rows["a"]["hits"])[0]["term"], "dispara")
        self.assertEqual({(r["code"], r["key"]) for r in store.rows("SELECT * FROM sentiment_tag")}, {("PETR", "a"), ("VALE", "b")})
        self.assertEqual(S.sync()["skipped"], True)  # throttled
        self.assertEqual(S.sync(force=True)["scored"], 0)  # nothing changed
        # the feed rotates the item out: the archive keeps it
        store.db().execute("DELETE FROM news_item WHERE key = 'a'")
        store.db().commit()
        S.sync(force=True)
        self.assertEqual(len(S.load_items("PETR", "2026-01-01")), 1)
        # the feed retags an item and later calls another off topic
        put("b", "Vale cai", "2026-11-10T02:00:00Z", ["VALE3", "CSNA3"])
        S.sync(force=True)
        self.assertEqual(len(S.load_items("CSNA", "2026-01-01")), 1)
        put("b", "Vale cai", "2026-11-10T02:00:00Z", ["VALE3"], off="publicidade")
        self.assertEqual(S.sync(force=True)["removed"], 1)
        self.assertEqual(S.load_items("VALE", "2026-01-01"), [])

    def test_rescore_after_lexicon_change(self):
        put("a", "Petrobras dispara", "2026-11-10T14:00:00Z", ["PETR4"])
        S.sync(force=True)
        store.db().execute("UPDATE sentiment_item SET lex = 'old', score = 0")
        store.db().execute("DELETE FROM news_item")
        store.db().commit()
        self.assertEqual(S.sync(force=True)["scored"], 1)
        r = store.rows("SELECT score, lex FROM sentiment_item")[0]
        self.assertEqual(r["lex"], S.LEX_VERSION)
        self.assertGreater(r["score"], 0.5)

    def test_disabled_source_is_left_out_on_read(self):
        put("a", "Petrobras dispara", "2026-11-10T14:00:00Z", ["PETR4"], source="valor")
        S.sync(force=True)
        newsfeed.set_enabled("valor", False)
        self.assertEqual(S.load_items("PETR", "2026-01-01"), [])

    def test_detail_series_levels_and_history(self):
        t0 = date(2026, 10, 1)
        for i in range(48):  # 2026-10-01 … 2026-11-17: two items a day, positive in October, negative in November
            d = t0 + timedelta(days=i)
            word = "sobe" if d.month == 10 else "cai"
            put(f"k{i}a", f"Petrobras {word}", day_iso(d), ["PETR4"])
            put(f"k{i}b", "Petrobras divulga resultado", day_iso(d, 15), ["PETR3"])
        put("other", "Vale dispara", day_iso(t0 - timedelta(days=5)), ["VALE3"])  # starts the archive on 09-26
        S.sync(force=True)
        d = S.detail("PETR4", days=30, today=TODAY)
        self.assertEqual(d["code"], "PETR")
        self.assertEqual(d["tickers"], ["PETR3", "PETR4"])
        h = d["history"]
        self.assertEqual(h["archive_first_day"], "2026-09-26")
        self.assertEqual(h["archive_days"], 53)
        self.assertEqual(h["ticker_days"], 48)
        self.assertEqual(h["ticker_items"], 96)
        s = d["series"]
        self.assertEqual(len(s["dates"]), 30)
        self.assertEqual(s["dates"][-1], TODAY)
        self.assertEqual(s["n"][-1], 2)
        self.assertAlmostEqual(s["mean"][-1], S.squash(-1.5) / 2, places=3)
        self.assertEqual(s["neg"][-1], 0.5)
        self.assertEqual(s["pos"][-1], 0.0)
        nb = d["now"]
        self.assertAlmostEqual(nb["level7"], S.squash(-1.5) / 2, places=3)
        self.assertEqual(nb["n7"], 14)
        self.assertEqual(nb["n30"], 60)
        # the previous 30-day window would start on 09-19, before the archive (09-26): no change, not zero
        self.assertIsNone(nb["change30"])
        self.assertIsNotNone(nb["level30"])
        # 1–7 Nov (all negative) against 25–31 Oct (all positive)
        self.assertLess(s["chg7"][s["dates"].index("2026-11-07")], -0.4)
        self.assertIsNone(d["relation"])  # no bars given
        self.assertEqual(len(d["items"]), S.ITEMS_SHOWN)
        self.assertEqual(d["items"][0]["day"], TODAY)
        self.assertEqual(d["items"][0]["publisher"], "InfoMoney")
        # an archive day before the ticker's first item counts 0, not None; a level needs a full window inside the archive
        d90 = S.detail("PETR4", days=90, today=TODAY)
        self.assertEqual(d90["series"]["dates"][0], "2026-09-26")  # never before the archive
        self.assertEqual(d90["series"]["n"][0], 0)
        self.assertIsNone(d90["series"]["mean"][0])
        self.assertIsNone(d90["series"]["roll30"][0])

    def test_detail_without_archive(self):
        d = S.detail("PETR4", today=TODAY)
        self.assertTrue(d["empty"])
        self.assertIsNone(d["history"]["archive_first_day"])
        self.assertIsNone(d["now"]["level7"])

    def test_relation_with_price(self):
        start, end = date(2026, 8, 1), date.fromisoformat(TODAY)
        bars = Bars(start, end)
        for ds, r in bars.rets().items():  # the day's headline follows the day's move: same-day r high, next-day low
            put(f"n{ds}", "Petrobras sobe" if r > 0 else "Petrobras cai", f"{ds}T20:00:00Z", ["PETR4"])
        S.sync(force=True)
        with mock.patch.object(S, "_today", return_value=TODAY):
            out = S.h_sentiment_ticker({"days": "60"}, "PETR4", prices_fn=bars)
        rel = out["relation"]
        self.assertEqual(rel["same_day"]["status"], "ok")
        self.assertGreater(rel["same_day"]["r"], 0.9)
        self.assertTrue(rel["same_day"]["beyond_band"])
        self.assertGreaterEqual(rel["same_day"]["n"], S.MIN_PAIRS)
        self.assertAlmostEqual(rel["same_day"]["band"], round(2 / math.sqrt(rel["same_day"]["n"]), 3))
        # the first session has no return (same day) and the last no next session: one pair lost on each side
        self.assertEqual(rel["next_day"]["n"], rel["same_day"]["n"])
        self.assertLess(abs(rel["next_day"]["r"]), rel["same_day"]["r"])
        s = out["series"]
        self.assertEqual(len(s["close"]), 60)
        self.assertTrue(any(c is not None for c in s["close"]))
        self.assertIsNone(s["close"][s["dates"].index("2026-11-15")])  # a Sunday: no session, no invented close
        self.assertEqual(out["price_source"], "test")
        self.assertIn("rule", out)

    def test_relation_needs_pairs_and_prices_may_fail(self):
        put("a", "Petrobras sobe", "2026-11-16T14:00:00Z", ["PETR4"])
        S.sync(force=True)
        out = S.h_sentiment_ticker({}, "PETR4", prices_fn=Bars(date(2026, 11, 1), date.fromisoformat(TODAY)))
        self.assertEqual(out["relation"]["same_day"]["status"], "insufficient")
        self.assertIsNone(out["relation"]["same_day"]["r"])

        def boom(t):
            raise RuntimeError("brapi down")
        out = S.h_sentiment_ticker({}, "PETR4", prices_fn=boom)
        self.assertIn("brapi down", out["price_error"])
        self.assertEqual(out["series"]["n"][-2], 1)  # the lexicon series stands without prices
        self.assertIsNone(out["relation"])

    def test_table_route(self):
        for i in range(10):
            d = date.fromisoformat(TODAY) - timedelta(days=i)
            put(f"p{i}", "Petrobras sobe", day_iso(d), ["PETR4"])
        S.sync(force=True)
        out = S.h_sentiment({"tickers": "petr4, vale3,PETR4"})
        self.assertEqual([r["ticker"] for r in out["rows"]], ["PETR4", "VALE3"])
        p, v = out["rows"]
        self.assertAlmostEqual(p["level7"], S.squash(1.5), places=3)
        self.assertEqual(p["n7"], 7)
        self.assertEqual(p["pos7"], 1.0)
        self.assertEqual(p["last"]["title"], "Petrobras sobe")
        self.assertEqual(p["ticker_days"], 10)
        self.assertIsNone(v["level7"])
        self.assertEqual(v["n7"], 0)
        self.assertIsNone(v["last"])
        self.assertEqual(out["history"]["archive_days"], 10)
        with self.assertRaises(ValueError):
            S.h_sentiment({})
        with self.assertRaises(ValueError):
            S.h_sentiment_ticker({"days": "5"}, "PETR4")

    def test_routes(self):
        pats = [re.compile(p) for p, _ in S.ROUTES_GET]
        self.assertTrue(pats[0].match("/api/sentiment"))
        m = pats[1].match("/api/sentiment/PETR4")
        self.assertEqual(m.group(1), "PETR4")


if __name__ == "__main__":
    unittest.main()
