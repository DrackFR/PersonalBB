"""RMS-2a research search (rmssearch.py): query parser, FTS5 vs the Python engine, synonyms (built-in and the user's),
every filter, facets, match counts, excerpts with highlight offsets, trends (zero-filled), after_id / ids_only and
speed on 5,000 documents. Offline: no prices, no network."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import random
import time
import unittest
from unittest import mock

from personalbb_worker import rms, rmssearch as rs, store


def _no_prices(_t):
    return {"bars": []}


def reset():
    conn = rms.db()
    with conn:
        for t in ("rms_doc", "rms_doc_ticker", "rms_doc_version", "rms_attachment", "rms_comment"):
            conn.execute(f"DELETE FROM {t}")
        if rms.fts_available():
            conn.execute("DELETE FROM rms_fts")
        conn.execute("DELETE FROM kv WHERE k=?", (rs.KV_SYNONYMS,))


def mkdoc(**kw) -> int:
    kw.setdefault("title", "Untitled")
    return rms.create_doc(kw, prices_fn=_no_prices)["id"]


def attach(doc_id: int, name: str, text: str) -> None:
    conn = rms.db()
    with conn:
        conn.execute("INSERT INTO rms_attachment (doc_id, name, mime, size, sha256, text, created_at) "
                     "VALUES (?,?,?,?,?,?,?)", (doc_id, name, "text/plain", len(text), "0" * 64, text,
                                                "2026-01-01T00:00:00Z"))
    rms.reindex(doc_id)


def comment(doc_id: int, body: str) -> None:
    conn = rms.db()
    with conn:
        conn.execute("INSERT INTO rms_comment (doc_id, author, body, created_at, updated_at) VALUES (?,?,?,?,?)",
                     (doc_id, "me", body, "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"))


def ids(res) -> set:
    return {d["id"] for d in res["docs"]}


def run(q="", **kw):
    p = {"q": q, "limit": "500", **kw}
    return rs.search(p)


class Corpus(unittest.TestCase):
    def setUp(self):
        reset()
        D = {}
        D["rklb"] = mkdoc(title="Rocket Lab Corp: Thesis Note", body="Supply chain constraints ease; growth in launch "
                          "cadence. AI tools in design.", tickers=["RKLB"], tags=["space"], owner="Ana Lima",
                          team="BUYSIDE EQ", doc_type="thesis", doc_date="2026-06-10", template="tpl_thesis")
        D["nvda"] = mkdoc(title="NVDA earnings", body="Hyperscalers raise cloud capex; data center revenue up. "
                          "Inteligência artificial demand strong.", tickers=["NVDA"], tags=["ai"], doc_type="earnings",
                          owner="Bruno", team="TECH", doc_date="2026-05-02")
        D["vale"] = mkdoc(title="Vale: minério de ferro", body="A cadeia de suprimentos da China segue fraca. "
                          "Crescimento lento.", tickers=["VALE3"], tags=["mining"], owner="Ana Lima", team="BR EQ",
                          doc_date="2026-04-15", community="LatAm")
        D["petr"] = mkdoc(title="Petrobras dividendos", body="Proventos e JCP elevados; dívida líquida estável.",
                          tickers=["PETR4"], doc_type="rec_update", doc_date="2025-12-20", topics=["capital return"],
                          source="import")
        D["msft"] = mkdoc(title="Microsoft Price Update (Onenote)", body="Azure reaccelerates; machine learning "
                          "workloads.", tickers=["MSFT"], doc_type="price_update", doc_date="2026-03-01")
        D["ulta"] = mkdoc(title="Ulta Beauty: Earnings", body="Margins compressed; guidance cut. Supplier issues.",
                          tickers=["ULTA"], doc_type="earnings", status="draft", doc_date="2026-02-11")
        D["arch"] = mkdoc(title="Archived note", body="growth growth", status="archived", doc_date="2026-01-05")
        D["hyp"] = mkdoc(title="Hyperscaler capex primer", body="hyperscaler hyperscalers datacenter",
                         tickers=["MSFT", "AMZN", "GOOGL"], tags=["ai", "cloud"], doc_date="2026-06-20")
        D["side"] = mkdoc(title="Supply side", body="A chain reaction in the supply of chips.", doc_date="2026-01-20")
        D["llm"] = mkdoc(title="LLM pricing", body="Large-language-model prices fall; pricing power holds.",
                         doc_date="2025-11-03")
        self.D = D


class ParserTest(unittest.TestCase):
    def p(self, q):
        return rs.show(rs.parse(q))

    def test_precedence_and_grouping(self):
        self.assertEqual(self.p("a b or c"), "(a AND b) OR c")
        self.assertEqual(self.p("a or b c"), "a OR (b AND c)")
        self.assertEqual(self.p("a OR b AND c"), "a OR (b AND c)")
        self.assertEqual(self.p("not a b"), "NOT a AND b")
        self.assertEqual(self.p("(a or b) c"), "(a OR b) AND c")
        self.assertEqual(self.p("-(a or b) c"), "NOT (a OR b) AND c")
        self.assertEqual(self.p("a And b Or c"), "(a AND b) OR c")
        self.assertEqual(self.p("a && b || !c"), "(a AND b) OR NOT c")
        self.assertEqual(self.p("not not a"), "a")

    def test_quotes_negation_prefix(self):
        self.assertEqual(self.p('"supply chain" growth'), '"supply chain" AND growth')
        self.assertEqual(self.p('"supply chain'), '"supply chain"')  # unterminated quote
        self.assertEqual(self.p("a -b"), "a AND NOT b")
        self.assertEqual(self.p('-"data center" x'), 'NOT "data center" AND x')
        self.assertEqual(self.p("hyper*"), "hyper*")
        self.assertEqual(self.p('"supply ch*"'), '"supply ch"*')
        self.assertEqual(self.p("e-commerce"), '"e commerce"')
        self.assertEqual(self.p("Inteligência"), "inteligencia")
        self.assertEqual(self.p('"and" or "not"'), "and OR not")  # quoted operators are words

    def test_field_filters(self):
        self.assertEqual(self.p('ticker:nvda tag:AI owner:"Ana Lima"'), 'ticker:nvda AND tag:AI AND owner:"Ana Lima"')
        t = rs.parse("ticker:nvda")
        self.assertEqual((t.kind, t.field, t.value), ("field", "ticker", "NVDA"))
        self.assertEqual(self.p("type:earn* -team:x topic:capex"), "type:earn* AND NOT team:x AND topic:capex")
        self.assertEqual(self.p("ticker: ai"), "ai")  # empty value dropped
        self.assertEqual(self.p("http://x.com"), '"http x com"')  # unknown field = text

    def test_adjacency_marks(self):
        n = rs.parse("supply chain and growth")
        self.assertEqual(n.op, "and")
        self.assertEqual(n.adj, [False, True, False])

    def test_garbage_never_raises(self):
        for q in ["", "(((", ")))", "and or not", '"', "-", "a ) ( b", "* ** ***", "NOT", "ticker:", "((a or) and)",
                  "a" * 5000, "\x00\x01\x02", "(" * 500 + "x", "not " * 600 + "x", "🙂 emoji 🚀", 'x:"', "OR OR a",
                  "a NOT", "-(", "!!", "&&||", ":::", '""""', "type:", "-\"\"", "a* * b*", "(a b" * 200]:
            rs.show(rs.parse(q))
        self.assertIsNone(rs.parse("(( ) and or )"))


class SearchTest(Corpus):
    def test_fts_and_python_engines_agree(self):
        if not rms.fts_available():
            self.skipTest("SQLite sem FTS5 / no FTS5")
        queries = ["ai", "AI or growth", "supply chain", '"supply chain"', "supply -chain", "hyper*", "gr*",
                   "hyperscaler and not microsoft", "ticker:MSFT growth", "tag:ai or proventos", "type:earnings",
                   "-type:earnings", "not ai", '"cadeia de suprimentos"', "CRESCIMENTO", "inteligencia", "dívida",
                   "divida liquida", "(ai or growth) and -ticker:nvda", "owner:ana", 'team:"buyside eq" or '
                   "community:latam", "rmsx", '"supply ch*"', "petr4", "chips chain", "large language model",
                   "e-commerce or llm", "-(ai or growth)", "ticker:MS*", "tag:a* -ai"]
        for syn in ("1", "0"):
            for q in queries:
                with self.subTest(q=q, syn=syn):
                    a = rs.search({"q": q, "synonyms": syn, "ids_only": "1"})
                    with mock.patch.object(rms, "fts_available", return_value=False):
                        b = rs.search({"q": q, "synonyms": syn, "ids_only": "1"})
                    self.assertEqual(a["engine"], "fts5")
                    self.assertEqual(b["engine"], "like")
                    self.assertEqual(set(a["ids"]), set(b["ids"]))

    def test_random_input_is_safe_and_engines_agree(self):
        rnd = random.Random(7)
        alphabet = list('()"-*:!&| ') + ["ai", "growth", "supply", "chain", "tag", "ticker", "or", "and", "not", "é",
                                         "MSFT", "x"]
        for _ in range(250):
            q = "".join(rnd.choice(alphabet) for _ in range(rnd.randint(1, 14)))
            a = rs.search({"q": q, "synonyms": "0", "ids_only": "1"})
            if rms.fts_available():
                self.assertEqual(a["engine"], "fts5", q)
                with mock.patch.object(rms, "fts_available", return_value=False):
                    b = rs.search({"q": q, "synonyms": "0", "ids_only": "1"})
                self.assertEqual(set(a["ids"]), set(b["ids"]), q)

    def test_match_error_falls_back_to_python(self):
        if not rms.fts_available():
            self.skipTest("SQLite sem FTS5 / no FTS5")
        with mock.patch.object(rs, "_fts_leaf", return_value=")"):
            r = run("growth or ai")
        self.assertEqual(r["query"]["engine"], "like")
        self.assertIn("fallback", r["query"])
        self.assertEqual(ids(r), ids(run("growth or ai")))

    def test_works_without_fts5(self):
        with mock.patch.object(rms, "fts_available", return_value=False):
            r = run("supply chain", details="1")
        self.assertEqual(r["query"]["engine"], "like")
        self.assertIn(self.D["vale"], ids(r))
        self.assertTrue(all(d["score"] == d["matches"] for d in r["docs"]))

    def test_basic_results_and_default_status(self):
        r = run("growth")
        self.assertNotIn(self.D["arch"], ids(r))  # archived left out by default
        self.assertIn(self.D["rklb"], ids(r))
        self.assertIn(self.D["vale"], ids(r))  # crescimento (synonym)
        d = next(x for x in r["docs"] if x["id"] == self.D["rklb"])
        for k in ("title", "doc_type", "tickers", "tags", "status", "doc_date", "matches", "score", "industry",
                  "sector", "n_comments", "n_attachments"):
            self.assertIn(k, d)
        self.assertEqual(run("growth", status="archived")["total"], 1)
        self.assertIn(self.D["arch"], ids(run("growth", status="all")))
        with self.assertRaises(ValueError):
            run("growth", status="bogus")

    def test_empty_query_lists_everything_newest_first(self):
        r = run("")
        self.assertEqual(r["total"], 9)
        dates = [d["doc_date"] for d in r["docs"]]
        self.assertEqual(dates, sorted(dates, reverse=True))
        self.assertIsNone(r["docs"][0]["score"])

    def test_field_filters_in_query(self):
        self.assertEqual(ids(run("ticker:msft")), {self.D["msft"], self.D["hyp"]})
        self.assertEqual(ids(run("ticker:MSFT growth", synonyms="0")), set())
        self.assertEqual(ids(run("type:earnings")), {self.D["nvda"], self.D["ulta"]})
        self.assertEqual(ids(run("type:resultado")), {self.D["nvda"], self.D["ulta"]})  # label pt
        self.assertEqual(ids(run("owner:ana")), {self.D["rklb"], self.D["vale"]})
        self.assertEqual(ids(run("tag:cloud or proventos", synonyms="0")), {self.D["hyp"], self.D["petr"]})
        self.assertEqual(ids(run("topic:capital*")), {self.D["petr"]})
        self.assertNotIn(self.D["nvda"], ids(run("(ai or growth) -ticker:nvda")))
        self.assertEqual(ids(run("community:latam")), {self.D["vale"]})
        self.assertEqual(ids(run("template:tpl_thesis")), {self.D["rklb"]})

    def test_sort_and_pagination(self):
        full = run("ai or growth", sort="matches")
        self.assertEqual([d["matches"] for d in full["docs"]], sorted((d["matches"] for d in full["docs"]), reverse=True))
        p1 = run("ai or growth", sort="date", limit="2")
        p2 = run("ai or growth", sort="date", limit="2", offset="2")
        self.assertEqual(p1["total"], full["total"])
        self.assertEqual(len(p1["docs"]), 2)
        self.assertFalse(ids(p1) & ids(p2))
        self.assertEqual(p1["facets"], full["facets"])  # facets over the whole result
        rel = run("hyperscaler")
        self.assertEqual(rel["docs"][0]["id"], self.D["hyp"])  # title hit ranks first (bm25, title weighted)
        with self.assertRaises(ValueError):
            run("ai", sort="bogus")
        with self.assertRaises(ValueError):
            rs.h_search({"q": "ai", "limit": "abc"})

    def test_after_id_and_ids_only(self):
        r = rs.search({"q": "", "after_id": str(self.D["msft"]), "ids_only": "1"})
        self.assertEqual(set(r), {"ids", "total", "engine"})
        self.assertTrue(r["ids"] and all(i > self.D["msft"] for i in r["ids"]))
        self.assertEqual(r["total"], len(r["ids"]))
        self.assertEqual(set(rs.search({"q": "ai", "ids_only": True})["ids"]), ids(run("ai")))


class SynonymTest(Corpus):
    def test_builtin_groups(self):
        self.assertGreaterEqual(len(rs.BUILTIN_SYNONYMS), 40)
        seen = {}
        for g in rs.BUILTIN_SYNONYMS:
            for m in g:
                k = rs._key(m)
                self.assertTrue(k, m)
                self.assertNotIn(k, seen, f"{m!r} is in two groups: {seen.get(k)} / {g[0]}")
                seen[k] = g[0]
        flat = {rs._key(m) for g in rs.BUILTIN_SYNONYMS for m in g}
        for k in ("inteligencia artificial", "cadeia de suprimentos", "crescimento", "margem", "projecao", "recompra",
                  "jcp", "lucro", "investimento", "alavancagem", "m a", "regulacao", "selic", "ipca", "cambio"):
            self.assertIn(k, flat)

    def test_expansion_and_counter(self):
        r = run("ai")
        self.assertTrue({self.D["nvda"], self.D["msft"], self.D["llm"]} <= ids(r))  # IA / machine learning / LLM
        q = r["query"]
        self.assertEqual(q["terms"], ["ai"])
        self.assertEqual(q["synonyms"][0]["term"], "ai")
        self.assertIn("inteligência artificial", q["synonyms"][0]["adds"])
        self.assertEqual(q["n_synonyms"], sum(len(s["adds"]) for s in q["synonyms"]))
        off = run("ai", synonyms="0")
        self.assertEqual(off["query"]["n_synonyms"], 0)
        self.assertEqual(ids(off), {self.D["rklb"], self.D["nvda"], self.D["hyp"]})  # literal "ai" (text or tag)
        self.assertEqual(ids(run("ai", syn_off="AI")), ids(off))
        big = run("supply chain or growth or ai or hyperscaler")
        self.assertGreaterEqual(big["query"]["n_synonyms"], 30)
        self.assertEqual(big["query"]["terms"], ["supply chain", "growth", "ai", "hyperscaler"])

    def test_adjacent_words_phrase_and_negation(self):
        r = run("supply chain")
        self.assertTrue({self.D["rklb"], self.D["vale"], self.D["ulta"], self.D["side"]} <= ids(r))
        quoted = run('"supply chain"')
        self.assertIn(self.D["vale"], ids(quoted))
        self.assertNotIn(self.D["side"], ids(quoted))  # words apart: not the phrase
        neg = run("-ai")
        self.assertIn(self.D["msft"], ids(neg))  # synonyms never expand under NOT
        self.assertNotIn(self.D["nvda"], ids(neg))
        pre = run("hyper*")
        self.assertEqual(pre["query"]["n_synonyms"], 0)

    def test_user_groups(self):
        z = mkdoc(title="Padrão listrado", body="O padrão listrado volta.", doc_date="2026-05-05")
        self.assertEqual(rs.h_synonyms({})["user"], [])
        out = rs.h_post({"op": "synonyms", "groups": [["zebra", "listrado"], ["solo"], "kiwi, quiui"]})
        self.assertEqual(out["user"], [["zebra", "listrado"], ["kiwi", "quiui"]])
        self.assertEqual(json.loads(store.kv_get(rs.KV_SYNONYMS)), out["user"])
        self.assertEqual(rs.h_synonyms({})["user"], out["user"])
        self.assertIn(z, ids(run("zebra")))
        rs.h_post({"op": "synonyms", "groups": [["ai", "zebra"]]})  # merged into the built-in ai group
        r = run("zebra")
        self.assertTrue({self.D["msft"], self.D["nvda"]} <= ids(r))
        self.assertNotIn(z, ids(r))  # the old user group is gone
        with self.assertRaises(ValueError):
            rs.h_post({"op": "synonyms", "groups": "zebra"})
        with self.assertRaises(ValueError):
            rs.h_post({"op": "synonyms"})
        with self.assertRaises(ValueError):
            rs.h_post({"op": "bogus"})
        self.assertEqual(rs.h_post({"op": "search", "q": "zebra", "ids_only": True})["total"], r["total"])


class FilterFacetTest(Corpus):
    """The security-cache rows use made-up tickers (ZQ…) so rows other test modules leave in the shared test database
    cannot change the result; the brapi asset list row is put back as it was."""

    def setUp(self):
        super().setUp()
        conn = rms.db()
        from personalbb_worker.sources import brapi_pro
        brapi_pro._db()
        self.prev_list = conn.execute("SELECT * FROM brapi_pro_list WHERE k='stocks'").fetchone()
        self.prev_list = tuple(self.prev_list) if self.prev_list else None
        stocks = [{"stock": "ZQPE4", "sector": "Energy Minerals", "subsector": "Integrated Oil"}]
        if self.prev_list:
            stocks += [s for s in json.loads(self.prev_list[1]) if s.get("stock") != "ZQPE4"]
        with conn:
            conn.execute("INSERT OR REPLACE INTO security (id, ticker, cd_cvm, source, ingested_at) "
                         "VALUES ('BR:ZQVA3', 'ZQVA3', '99901', 'rms-test', '2026-01-01')")
            conn.execute("INSERT OR REPLACE INTO company (cd_cvm, name, sector, source, ingested_at) "
                         "VALUES ('99901', 'VALE TESTE', 'Mineração', 'rms-test', '2026-01-01')")
            conn.execute("INSERT OR REPLACE INTO brapi_pro_list VALUES ('stocks', ?, ?, 'brapi-test', '2026-01-01')",
                         (json.dumps(stocks), 12345.0 + random.random()))
            conn.execute("INSERT OR REPLACE INTO brapi_pro_quote VALUES ('ZQRK', 'summaryProfile', ?, 1.0, 'brapi-test', "
                         "'2026-01-01')", (json.dumps({"summaryProfile": {"sector": "Industrials",
                                                                          "industry": "Aerospace & Defense"}}),))
        self.Z = {t: mkdoc(title=f"{t} note", body="cache test", tickers=[t], doc_date="2026-08-01")
                  for t in ("ZQVA3", "ZQPE4", "ZQRK", "ZQNONE")}

    def tearDown(self):
        conn = rms.db()
        with conn:
            conn.execute("DELETE FROM security WHERE id='BR:ZQVA3' AND source='rms-test'")
            conn.execute("DELETE FROM company WHERE cd_cvm='99901' AND source='rms-test'")
            conn.execute("DELETE FROM brapi_pro_quote WHERE ticker='ZQRK' AND source='brapi-test'")
            conn.execute("DELETE FROM brapi_pro_list WHERE k='stocks'")
            if self.prev_list:
                conn.execute("INSERT INTO brapi_pro_list VALUES (?,?,?,?,?)", self.prev_list)

    def test_list_filters(self):
        D = self.D
        self.assertEqual(ids(run(tickers="MSFT")), {D["msft"], D["hyp"]})
        self.assertEqual(ids(run(tickers="MSFT,AMZN", match="all")), {D["hyp"]})
        self.assertEqual(ids(run(tickers="MSFT,AMZN", match="any")), {D["msft"], D["hyp"]})
        self.assertEqual(ids(run(tickers="PETR4.SA")), {D["petr"]})
        self.assertEqual(ids(run(tickers=["NVDA", "ULTA"])), {D["nvda"], D["ulta"]})
        self.assertEqual(ids(run(types="earnings")), {D["nvda"], D["ulta"]})
        self.assertEqual(ids(run(types="earnings", status="published")), {D["nvda"]})
        self.assertEqual(ids(run(teams="buyside eq")), {D["rklb"]})
        self.assertEqual(ids(run(owners="ana lima")), {D["rklb"], D["vale"]})
        self.assertEqual(ids(run(tags="ai")), {D["nvda"], D["hyp"]})
        self.assertEqual(ids(run(communities="LATAM")), {D["vale"]})
        self.assertEqual(ids(run(topics="capital return")), {D["petr"]})
        self.assertEqual(ids(run(templates="tpl_thesis")), {D["rklb"]})
        self.assertEqual(ids(run(sources="import")), {D["petr"]})
        self.assertEqual(ids(run("growth", tickers="RKLB")), {D["rklb"]})

    def test_dates(self):
        D = self.D
        self.assertEqual(ids(run(**{"from": "2026-04-01", "to": "2026-05-31"})), {D["nvda"], D["vale"]})
        self.assertEqual(ids(run(**{"from": "2026-04", "to": "2026-05"})), {D["nvda"], D["vale"]})
        self.assertEqual(ids(run(to="2025")), {D["petr"], D["llm"]})
        with self.assertRaises(ValueError):
            run(**{"from": "2026-13-01"})

    def test_annotations(self):
        D = self.D
        comment(D["nvda"], "check the capex number")
        attach(D["msft"], "azure.txt", "Azure AI capacity doubles")
        self.assertEqual(ids(run(annotations="comments")), {D["nvda"]})
        self.assertEqual(ids(run(annotations="attachments")), {D["msft"]})
        self.assertEqual(ids(run(annotations="annotated")), {D["nvda"], D["msft"]})
        self.assertNotIn(D["nvda"], ids(run(annotations="none")))
        self.assertEqual(run(annotations="any")["total"], run()["total"])
        self.assertEqual(ids(run("capacity")), {D["msft"]})  # attachment text is searched
        d = next(x for x in run(tickers="NVDA")["docs"])
        self.assertEqual((d["n_comments"], d["n_attachments"]), (1, 0))
        with self.assertRaises(ValueError):
            run(annotations="bogus")

    def test_industry_and_sector_from_the_security_cache(self):
        Z = self.Z
        mine = {"tickers": "ZQVA3,ZQPE4,ZQRK,ZQNONE"}
        self.assertEqual(ids(run(sectors="mineracao", **mine)), {Z["ZQVA3"]})  # CVM register, accents ignored
        self.assertEqual(ids(run(industries="integrated oil", **mine)), {Z["ZQPE4"]})  # brapi asset list
        self.assertEqual(ids(run(industries="Aerospace & Defense", **mine)), {Z["ZQRK"]})  # brapi quote profile
        r = run(**mine)
        d = {x["id"]: x for x in r["docs"]}
        self.assertEqual((d[Z["ZQPE4"]]["sector"], d[Z["ZQPE4"]]["industry"]), ("Energy Minerals", "Integrated Oil"))
        self.assertEqual((d[Z["ZQVA3"]]["sector"], d[Z["ZQVA3"]]["industry"]), ("Mineração", None))
        self.assertEqual(d[Z["ZQRK"]]["industry"], "Aerospace & Defense")
        self.assertIsNone(d[Z["ZQNONE"]]["sector"])
        self.assertEqual(r["facets"]["sector"], {"Energy Minerals": 1, "Mineração": 1, "Industrials": 1})
        self.assertEqual(r["facets"]["industry"], {"Integrated Oil": 1, "Aerospace & Defense": 1})
        self.assertEqual(rs.security_info(["ZQPE4.SA", "ZQNONE"]),
                         {"ZQPE4.SA": {"sector": "Energy Minerals", "industry": "Integrated Oil", "source": "brapi-test"}})

    def test_facets(self):
        r = run()
        f = r["facets"]
        self.assertEqual(set(f), set(rs.FACETS))
        self.assertEqual(f["type"]["earnings"], 2)
        self.assertEqual(f["owner"]["Ana Lima"], 2)
        self.assertEqual(f["tag"]["ai"], 2)
        self.assertEqual(f["ticker"]["MSFT"], 2)
        self.assertEqual(f["community"], {"LatAm": 1})
        self.assertEqual(f["template"], {"tpl_thesis": 1})
        self.assertEqual(f["topic"], {"capital return": 1})
        self.assertEqual(f["source"]["import"], 1)
        f2 = run(types="earnings")["facets"]
        self.assertEqual(f2["type"], {"earnings": 2})
        self.assertEqual(sum(f2["ticker"].values()), 2)


class MatchesExcerptsTest(unittest.TestCase):
    def setUp(self):
        reset()

    def test_matches_count(self):
        i = mkdoc(title="AI note", body="AI and ai: artificial intelligence. Supply chain, supply chains; the supply "
                  "of chain.", doc_date="2026-03-03")
        attach(i, "ml.txt", "machine learning everywhere")
        for engine in ("fts5", "like"):
            with self.subTest(engine=engine), mock.patch.object(
                    rms, "fts_available", return_value=(engine == "fts5" and rms.fts_available())):
                self.assertEqual(run("ai")["docs"][0]["matches"], 5)  # title 1, body 3 (phrase once), attachment 1
                self.assertEqual(run("supply chain")["docs"][0]["matches"], 4)  # phrase, phrase, supply, chain
                self.assertEqual(run('"supply chain"')["docs"][0]["matches"], 2)
                self.assertEqual(run("ai", synonyms="0")["docs"][0]["matches"], 3)
                self.assertEqual(run("suppl*", synonyms="0")["docs"][0]["matches"], 3)
                self.assertEqual(run("ai -zzz")["docs"][0]["matches"], 5)

    def test_excerpts_offsets(self):
        filler = " ".join(["lorem ipsum dolor sit amet"] * 30)
        body = (f"🚀 Rocket **Lab** sees *growth* in launches. {filler} The [supply chain](http://x.y) is tight; "
                f"inteligência artificial helps. {filler} Crescimento again.")
        i = mkdoc(title="Rocket", body=body, doc_date="2026-03-03")
        attach(i, "call.txt", "Transcript: management discussed growth targets and AI.")
        r = run("growth or ai or supply chain", details="1")
        ex = r["docs"][0]["excerpts"]
        self.assertTrue(1 <= len(ex) <= 3)
        terms = {rs._key(t) for g in rs.BUILTIN_SYNONYMS for t in g}
        for e in ex:
            self.assertLessEqual(len(e["text"]), rs.EXCERPT_CHARS + 2)
            self.assertNotIn("**", e["text"])
            self.assertNotIn("http", e["text"])
            u16 = e["text"].encode("utf-16-le")
            self.assertTrue(e["hl"])
            for s, t in e["hl"]:
                hit = u16[2 * s:2 * t].decode("utf-16-le")
                self.assertIn(rs._key(hit), terms, hit)
        self.assertEqual(ex[0]["source"], "body")
        self.assertTrue(ex[0]["text"].startswith("🚀"))
        # body hits first; the attachment is used when the body has fewer than three passages
        r2 = run("management", details="1")
        e2 = r2["docs"][0]["excerpts"]
        self.assertEqual((e2[0]["source"], e2[0]["name"]), ("attachment", "call.txt"))
        self.assertNotIn("excerpts", run("growth")["docs"][0])


class TrendsTest(Corpus):
    def test_month_buckets_zero_filled(self):
        r = rs.trends({"q": "", "to": "2026-06-30", "span": "6"})
        self.assertEqual([b["period"] for b in r["buckets"]],
                         ["2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06"])
        self.assertEqual([b["n"] for b in r["buckets"]], [1, 1, 1, 1, 1, 2])
        self.assertEqual(r["in_span"], 7)
        self.assertEqual(r["total"], 9)
        self.assertEqual(r["by_ticker"][0], {"ticker": "MSFT", "n": 2})
        self.assertIn({"tag": "ai", "n": 2}, r["by_tag"])
        self.assertEqual(r["by_type"][0]["doc_type"], "note")
        self.assertIn({"owner": "Ana Lima", "n": 2}, r["by_owner"])
        default = rs.trends({"q": "growth", "to": "2026-06-30"})
        self.assertEqual(len(default["buckets"]), 24)
        self.assertEqual(default["buckets"][-1]["period"], "2026-06")

    def test_terms_and_details(self):
        r = rs.h_trends({"q": "growth or ai", "to": "2026-06-30", "span": "12", "details": "1"})
        terms = {t["term"]: t["n"] for t in r["terms"]}
        self.assertEqual(set(terms), {"growth", "ai"})
        self.assertEqual(terms["ai"], len(ids(run("ai"))))
        self.assertEqual(sum(len(b.get("docs", [])) for b in r["buckets"]), r["in_span"])

    def test_quarter_and_week(self):
        q = rs.trends({"by": "quarter", "span": "4", "to": "2026-06-30"})
        self.assertEqual([b["period"] for b in q["buckets"]], ["2025-Q3", "2025-Q4", "2026-Q1", "2026-Q2"])
        self.assertEqual([b["n"] for b in q["buckets"]], [0, 2, 3, 4])
        w = rs.trends({"by": "week", "span": "10", "to": "2026-06-24"})
        self.assertEqual(len(w["buckets"]), 10)
        self.assertEqual(w["buckets"][-1]["period"], "2026-W26")
        self.assertTrue(all(rs.date.fromisoformat(b["start"]).weekday() == 0 for b in w["buckets"]))
        self.assertEqual(sum(b["n"] for b in w["buckets"]), 3)  # 05-02 (W18), 06-10, 06-20
        with self.assertRaises(ValueError):
            rs.trends({"by": "day"})


class RoutesTest(unittest.TestCase):
    def test_routes_and_docstrings(self):
        pats = {p: fn for p, fn in rs.ROUTES_GET}
        self.assertEqual(set(pats), {r"^/api/rms/search$", r"^/api/rms/trends$", r"^/api/rms/synonyms$"})
        for fn in pats.values():
            self.assertTrue(fn.__doc__ and fn.__doc__.strip())
        self.assertEqual([p for p, _ in rs.ROUTES_POST], [r"^/api/rms/search$"])
        from personalbb_worker import apidoc
        d = apidoc.describe("GET", r"^/api/rms/search$", rs.h_search)
        for name in ("q", "tickers", "match", "types", "annotations", "synonyms", "details", "sort", "after_id"):
            self.assertIn(name, d["query"])


class SpeedTest(unittest.TestCase):
    N = 5000

    def setUp(self):
        reset()
        rnd = random.Random(11)
        vocab = ("the company reported strong quarter revenue margin guidance demand pricing cost capex debt cash flow "
                 "market share customers product launch inventory backlog orders segment region management outlook "
                 "receita lucro margem crescimento cadeia de suprimentos dólar juros selic inflação consumo varejo "
                 "aço minério petróleo energia nuvem dados chips software cliente valuation múltiplo").split()
        hot = ["supply chain", "growth", "AI", "hyperscaler", "data center", "machine learning", "crescimento",
               "inteligência artificial", "suppliers"]
        tickers = [f"T{n:03d}" for n in range(300)]
        types = list(rms.DOC_TYPES)
        rows, fts = [], []
        now = "2026-01-01T00:00:00Z"
        for n in range(self.N):
            words = [rnd.choice(vocab) for _ in range(rnd.randint(120, 320))]
            for _ in range(rnd.randint(0, 3)):
                words.insert(rnd.randrange(len(words)), rnd.choice(hot))
            body = " ".join(words)
            title = f"Note {n} " + " ".join(rnd.choice(vocab) for _ in range(5))
            tk = rnd.sample(tickers, rnd.randint(1, 3))
            tags = rnd.sample(["ai", "cloud", "energy", "banks", "retail", "mining"], rnd.randint(0, 2))
            day = f"20{rnd.randint(24, 26)}-{rnd.randint(1, 12):02d}-{rnd.randint(1, 28):02d}"
            rows.append((title, body, rnd.choice(types), json.dumps(tk), json.dumps(tags), "[]",
                         rnd.choice(["BUYSIDE EQ", "TECH", "BR EQ"]), rnd.choice(["Ana", "Bruno", "Carla"]),
                         rnd.choice(["published", "published", "draft"]), day, now, now))
        conn = rms.db()
        with conn:
            for r in rows:
                c = conn.execute("INSERT INTO rms_doc (title, body, doc_type, tickers, tags, topics, team, owner, status, "
                                 "doc_date, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", r)
                tks = json.loads(r[3])
                conn.executemany("INSERT INTO rms_doc_ticker (doc_id, ticker, ord) VALUES (?,?,?)",
                                 [(c.lastrowid, t, k) for k, t in enumerate(tks)])
                if rms.fts_available():
                    fts.append((c.lastrowid, r[0], r[1], " ".join(tks), " ".join(json.loads(r[4])), "", f"{now}|0:0"))
            if fts:  # stamp as rms.reindex writes it (updated_at|attachments count:newest id), so no re-index is due
                conn.executemany("INSERT INTO rms_fts (rowid, title, body, tickers, tags, extra, stamp) "
                                 "VALUES (?,?,?,?,?,?,?)", fts)

    def tearDown(self):
        reset()

    def test_search_5000_docs(self):
        rs.search({"q": "warm up"})
        t0 = time.perf_counter()
        r = rs.search({"q": "supply chain or growth or ai or hyperscaler"})
        dt = time.perf_counter() - t0
        self.assertGreater(r["total"], 1000)
        self.assertEqual(len(r["docs"]), 100)
        self.assertGreaterEqual(r["query"]["n_synonyms"], 30)
        print(f"\n[rms search] {self.N} docs, {r['total']} hits, engine {r['query']['engine']}: {dt * 1000:.0f} ms")
        if rms.fts_available():
            self.assertLess(dt, 3.0)  # ~0.2 s on an idle dev PC; the gate runs beside other suites, so only a gross
            # regression (an O(n²) path, a lost index) fails here
        t0 = time.perf_counter()
        tr = rs.trends({"q": "supply chain or growth or ai or hyperscaler", "to": "2026-12-31"})
        print(f"[rms trends] {(time.perf_counter() - t0) * 1000:.0f} ms, {tr['in_span']} in span")
        self.assertEqual(len(tr["buckets"]), 24)


if __name__ == "__main__":
    unittest.main()
