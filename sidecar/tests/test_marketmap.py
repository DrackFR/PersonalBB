"""MMAP: sector normalisation, weighted aggregation, batched quotes and the two modes (network mocked)."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
import urllib.parse
from unittest import mock

from personalbb_worker import marketmap, store
from personalbb_worker.net import SourceError


def memb(rows, idx="IBOV"):
    return {"index": idx, "name": "Ibovespa", "date": "2026-10-29", "rows": rows, "ingested_at": "2026-10-29T12:00:00+00:00",
            "stale": False}


ROWS = [  # labels as the live B3 feed spells them (2026-10-29)
    {"ticker": "ITUB4", "name": "ITAUUNIBANCO", "weight": 0.08, "sector": "Financ e Outros", "subsector": "Interms Financs"},
    {"ticker": "B3SA3", "name": "B3", "weight": 0.02, "sector": "Financeiro e Outros", "subsector": "Serviços Financeiros Diversos"},
    {"ticker": "PETR4", "name": "PETROBRAS", "weight": 0.07, "sector": "Petróleo, Gás e Biocombustíveis", "subsector": None},
    {"ticker": "VIVT3", "name": "TELEF BRASIL", "weight": 0.01, "sector": "Telecomunicação", "subsector": None},
    {"ticker": "NEWS3", "name": "NOVA", "weight": 0.02, "sector": "Financ e Outros", "subsector": "Previd  Seguros"},
]


def brapi_payload(prices: dict):
    return {"results": [{"symbol": s, "regularMarketChangePercent": p, "regularMarketPrice": 10.0,
                         "regularMarketTime": f"2026-10-29T17:{i:02d}:00.000Z", "currency": "BRL"}
                        for i, (s, p) in enumerate(prices.items())]}


def fake_get_json(prices: dict, calls: list):
    def get(url, source, *a, **k):
        syms = urllib.parse.unquote(url.split("/api/quote/")[1].split("?")[0]).split(",")
        calls.append(syms)
        return brapi_payload({s: prices[s] for s in syms if s in prices})
    return get


class Base(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'mmap:%'")
        store.db().commit()


class SectorNamesTest(unittest.TestCase):
    def test_feed_spellings_fold_into_b3_sectors(self):
        self.assertEqual(marketmap.sector("Financ e Outros")[0], "fin")
        self.assertEqual(marketmap.sector("Financeiro e Outros")[0], "fin")
        self.assertEqual(marketmap.sector("Cons N  Básico")[0], "ncy")
        self.assertEqual(marketmap.sector("Cons N Ciclico")[0], "ncy")
        self.assertEqual(marketmap.sector("Tec.Informação")[:2], ("tec", "Tecnologia da Informação"))
        self.assertEqual(marketmap.sector("Comput e Equips")[0], "tec")
        self.assertEqual(marketmap.sector("Utilidade Públ")[2], "Utilities")

    def test_diversos_is_a_consumo_ciclico_subsector(self):
        # RENT3, COGN3, YDUQ3, VAMO3… come with just "Diversos": B3 files that under Consumo Cíclico, not as a 12th sector
        self.assertEqual(marketmap.sector("Diversos"), ("cyc", "Consumo Cíclico", "Consumer Cyclical"))
        self.assertEqual(marketmap.sector(" DIVERSOS ")[0], "cyc")
        self.assertEqual(marketmap.NARROW[marketmap._fold("Diversos")], "Diversos")
        self.assertNotIn("div", {cid for cid, *_ in marketmap._CANON})
        self.assertEqual(marketmap.sector("Outros")[:2], ("oth", "Outros"))

    def test_unknown_and_missing(self):
        sid, pt, en = marketmap.sector("Algo  Novo")
        self.assertEqual((pt, en), ("Algo Novo", "Algo Novo"))
        self.assertTrue(sid.startswith("x-"))
        self.assertEqual(marketmap.sector(None)[0], "na")
        self.assertEqual(marketmap.sector("  ")[0], "na")


class AggregateTest(unittest.TestCase):
    def test_weighted_return_skips_missing_quotes(self):
        groups = [
            {"id": "a", "name": "A", "members": [{"ticker": "X", "weight": 0.3, "ret": 0.01},
                                                 {"ticker": "Y", "weight": 0.1, "ret": -0.03},
                                                 {"ticker": "Z", "weight": 0.2, "ret": None}]},
            {"id": "b", "name": "B", "members": [{"ticker": "W", "weight": 0.4, "ret": 0.02}]},
        ]
        out, total = marketmap.aggregate(groups)
        a = next(g for g in out if g["id"] == "a")
        self.assertAlmostEqual(a["ret"], (0.3 * 0.01 + 0.1 * -0.03) / 0.4)
        self.assertAlmostEqual(a["weight"], 0.6)  # the unquoted member still takes its slice
        self.assertAlmostEqual(a["weight_quoted"], 0.4)  # … but not the averages' basis
        self.assertAlmostEqual(total["weight_quoted"], 0.8)
        self.assertAlmostEqual(total["weight"], 1.0)
        self.assertEqual((a["n"], a["n_quoted"]), (3, 2))
        self.assertEqual([m["ticker"] for m in a["members"]], ["X", "Z", "Y"])  # by weight
        self.assertEqual([g["id"] for g in out], ["a", "b"])
        self.assertAlmostEqual(total["ret"], (0.003 - 0.003 + 0.008) / 0.8)
        self.assertEqual((total["n"], total["n_quoted"]), (4, 3))

    def test_group_without_quotes_has_no_return(self):
        out, total = marketmap.aggregate([{"id": "a", "name": "A", "members": [{"ticker": "X", "weight": 0.5, "ret": None}]}])
        self.assertIsNone(out[0]["ret"])
        self.assertIsNone(total["ret"])
        self.assertEqual(total["n"], 1)

    def test_missing_weight_counts_as_zero(self):
        out, _ = marketmap.aggregate([{"id": "a", "name": "A", "members": [{"ticker": "X", "weight": None, "ret": 0.01},
                                                                          {"ticker": "Y", "weight": 0.2, "ret": 0.02}]}])
        self.assertAlmostEqual(out[0]["ret"], 0.02)
        self.assertAlmostEqual(out[0]["weight"], 0.2)


class QuotesTest(Base):
    def test_batches_of_twenty_and_cache(self):
        syms = [f"T{i:02d}3" for i in range(45)]
        calls = []
        with mock.patch.object(marketmap, "get_json", side_effect=fake_get_json({s: 1.0 for s in syms[:-1]}, calls)):
            q, errs = marketmap.quotes(syms)
            self.assertEqual([len(c) for c in calls], [20, 20, 5])
            self.assertEqual(len(q), 44)  # brapi left the last one out
            self.assertAlmostEqual(q["T003"]["ret"], 0.01)
            self.assertEqual(errs, [])
            marketmap.quotes(syms)  # within the TTL: no new request, even for the batch with a missing ticker
            self.assertEqual(len(calls), 3)

    def test_failed_batch_only_blanks_its_symbols(self):
        syms = [f"T{i:02d}3" for i in range(25)]
        ok = fake_get_json({s: -2.0 for s in syms}, [])

        def get(url, source, *a, **k):
            if "T203" in url:
                raise SourceError("brapi", "HTTP 500", 500)
            return ok(url, source)
        with mock.patch.object(marketmap, "get_json", side_effect=get):
            q, errs = marketmap.quotes(syms)
        self.assertEqual(len(q), 20)
        self.assertEqual(len(errs), 1)

    def test_all_batches_failing_raises(self):
        with mock.patch.object(marketmap, "get_json", side_effect=SourceError("brapi", "HTTP 401", 401)):
            with self.assertRaises(SourceError):
                marketmap.quotes(["PETR4"])

    def test_failed_batch_falls_back_to_its_last_copy_marked_stale(self):
        syms = [f"T{i:02d}3" for i in range(25)]
        with mock.patch.object(marketmap, "get_json", side_effect=fake_get_json({s: 1.0 for s in syms}, [])):
            marketmap.quotes(syms)  # both batches cached
        t0 = marketmap.time.time()
        ok = fake_get_json({s: -2.0 for s in syms}, [])

        def get(url, source, *a, **k):
            if "T003" in url:  # the first (heaviest) batch fails this time
                raise SourceError("brapi", "HTTP 429", 429)
            return ok(url, source)
        with mock.patch.object(marketmap, "get_json", side_effect=get), \
             mock.patch.object(marketmap.time, "time", return_value=t0 + 3 * 3600):  # any age will do
            q, errs = marketmap.quotes(syms)
        self.assertEqual(len(q), 25)  # nothing blanked
        self.assertEqual(errs, ["brapi: HTTP 429"])
        self.assertTrue(q["T003"]["stale"])
        self.assertAlmostEqual(q["T003"]["ret"], 0.01)  # the old copy, not invented
        self.assertTrue(q["T003"]["cached_at"].endswith("+00:00"))
        self.assertNotIn("stale", q["T203"])  # the batch that worked is fresh
        self.assertAlmostEqual(q["T203"]["ret"], -0.02)
        stale, since = marketmap._stale_info(q, syms)
        self.assertEqual(stale, syms[:20])
        self.assertEqual(since, q["T003"]["cached_at"])

    def test_every_batch_failing_with_old_copies_serves_them(self):
        with mock.patch.object(marketmap, "get_json", side_effect=fake_get_json({"PETR4": 1.5}, [])):
            marketmap.quotes(["PETR4"])
        t0 = marketmap.time.time()
        with mock.patch.object(marketmap, "get_json", side_effect=SourceError("brapi", "HTTP 503", 503)), \
             mock.patch.object(marketmap.time, "time", return_value=t0 + 120):
            q, errs = marketmap.quotes(["PETR4"])
        self.assertTrue(q["PETR4"]["stale"])
        self.assertEqual(len(errs), 1)
        stored = json.loads(store.kv_get(next(iter(store.db().execute("SELECT k FROM kv WHERE k LIKE 'mmap:q:%'")))[0]))
        self.assertNotIn("stale", stored["q"]["PETR4"])  # the flag is never written back into the cache


class SectorModeTest(Base):
    def test_grouping_returns_and_missing(self):
        prices = {"ITUB4": 1.0, "B3SA3": -2.0, "PETR4": 0.5, "VIVT3": 3.0}  # NEWS3 has no quote
        with mock.patch.object(marketmap.members, "members", return_value=memb(ROWS)), \
             mock.patch.object(marketmap, "get_json", side_effect=fake_get_json(prices, [])):
            d = marketmap.h_mmap({"mode": "sector", "index": "IBOV"})
        self.assertEqual(d["mode"], "sector")
        self.assertEqual([g["id"] for g in d["groups"]], ["fin", "oil", "com"])
        fin = d["groups"][0]
        self.assertEqual([m["ticker"] for m in fin["members"]], ["ITUB4", "B3SA3", "NEWS3"])
        self.assertAlmostEqual(fin["weight"], 0.12)
        self.assertAlmostEqual(fin["ret"], (0.08 * 0.01 + 0.02 * -0.02) / 0.10)
        self.assertEqual(fin["members"][2]["sub"], "Previd Seguros")
        com = d["groups"][2]
        self.assertEqual(com["members"][0]["sub"], "Telecomunicações")
        self.assertEqual(d["groups"][1]["members"][0]["sub"], "Petróleo, Gás e Biocombustíveis")
        self.assertEqual(d["missing"], ["NEWS3"])
        self.assertEqual(d["total"]["n"], 5)
        self.assertEqual(d["total"]["n_quoted"], 4)
        self.assertAlmostEqual(d["total"]["ret"], (0.0008 - 0.0004 + 0.00035 + 0.0003) / 0.18)
        self.assertEqual(d["asof"], "2026-10-29T17:03:00.000Z")
        self.assertEqual(d["asof_min"], "2026-10-29T17:00:00.000Z")  # brapi update stamps as a range, not just the newest
        self.assertTrue(any("not the last trade" in n["en"] for n in d["notes"]))
        self.assertTrue(any("NEWS3" in n["pt"] for n in d["notes"]))
        self.assertTrue(any("free-float" in n["en"] for n in d["notes"]))
        self.assertIn("IBOV", [i["code"] for i in d["indexes"]])
        self.assertEqual((d["stale_quotes"], d["quotes_cached_at"], d["errors"]), ([], None, []))
        self.assertAlmostEqual(d["total"]["weight_quoted"], 0.18)
        self.assertFalse(any(m["stale"] for g in d["groups"] for m in g["members"]))

    def test_diversos_rows_land_in_consumo_ciclico(self):
        rows = [{"ticker": "MGLU3", "name": "MAGAZ LUIZA", "weight": 0.01, "sector": "Consumo Cíclico", "subsector": "Comércio"},
                {"ticker": "RENT3", "name": "LOCALIZA", "weight": 0.03, "sector": "Diversos", "subsector": None},
                {"ticker": "COGN3", "name": "COGNA ON", "weight": 0.01, "sector": "Diversos", "subsector": ""}]
        prices = {"MGLU3": -1.0, "RENT3": -4.0, "COGN3": -2.0}
        with mock.patch.object(marketmap.members, "members", return_value=memb(rows)), \
             mock.patch.object(marketmap, "get_json", side_effect=fake_get_json(prices, [])):
            d = marketmap.h_mmap({"mode": "sector", "index": "IBOV"})
        self.assertEqual([g["id"] for g in d["groups"]], ["cyc"])  # one sector, not a separate "Diversos" wedge
        cyc = d["groups"][0]
        self.assertAlmostEqual(cyc["weight"], 0.05)
        self.assertAlmostEqual(cyc["ret"], (0.01 * -0.01 + 0.03 * -0.04 + 0.01 * -0.02) / 0.05)
        self.assertEqual({m["ticker"]: m["sub"] for m in cyc["members"]}, {"RENT3": "Diversos", "COGN3": "Diversos", "MGLU3": "Comércio"})

    def test_brapi_failure_serves_cached_batch_and_flags_it(self):
        rows = [{"ticker": f"A{i:02d}3", "name": f"A{i}", "weight": 0.04 - i * 0.001, "sector": "Financ e Outros", "subsector": "X"}
                for i in range(25)]
        prices = {r["ticker"]: 1.0 for r in rows}
        with mock.patch.object(marketmap.members, "members", return_value=memb(rows)), \
             mock.patch.object(marketmap, "get_json", side_effect=fake_get_json(prices, [])):
            marketmap.h_mmap({"mode": "sector", "index": "IBOV"})
        t0 = marketmap.time.time()
        ok = fake_get_json({s: -1.0 for s in prices}, [])

        def get(url, source, *a, **k):
            if "A003" in url:
                raise SourceError("brapi", "HTTP 500", 500)
            return ok(url, source)
        with mock.patch.object(marketmap.members, "members", return_value=memb(rows)), \
             mock.patch.object(marketmap, "get_json", side_effect=get), \
             mock.patch.object(marketmap.time, "time", return_value=t0 + 61):
            d = marketmap.h_mmap({"mode": "sector", "index": "IBOV"})
        ms = {m["ticker"]: m for g in d["groups"] for m in g["members"]}
        self.assertEqual(d["missing"], [])  # the heavy batch is not blanked …
        self.assertEqual(sorted(d["stale_quotes"]), sorted(r["ticker"] for r in rows[:20]))  # … but flagged
        self.assertTrue(ms["A003"]["stale"] and not ms["A243"]["stale"])
        self.assertAlmostEqual(ms["A003"]["ret"], 0.01)
        self.assertTrue(d["quotes_cached_at"])
        self.assertEqual(d["errors"], ["brapi: HTTP 500"])
        self.assertAlmostEqual(d["total"]["weight_quoted"], d["total"]["weight"])
        self.assertTrue(any("20" in n["pt"] and "cache" in n["pt"] for n in d["notes"]))

    def test_unknown_index_is_a_client_error(self):
        with self.assertRaises(ValueError):
            marketmap.h_mmap({"mode": "sector", "index": "NOPE"})

    def test_bad_mode(self):
        with self.assertRaises(ValueError):
            marketmap.h_mmap({"mode": "industry"})


class RegionModeTest(Base):
    def test_equal_weights_and_equity_groups_only(self):
        syms = [s for gid, _, _, items in marketmap.worldmarkets.GROUPS if gid in marketmap.EQUITY_GROUPS for s, *_ in items]
        prices = {s: 1.0 for s in syms}
        prices["^GDAXI"] = -1.0
        del prices["^N225"]
        with mock.patch.object(marketmap.config, "BRAPI_TOKEN", "x"), \
             mock.patch.object(marketmap, "get_json", side_effect=fake_get_json(prices, [])):
            d = marketmap.h_mmap({"mode": "region"})
        ids = {g["id"] for g in d["groups"]}
        self.assertEqual(ids, {"br", "am", "eu", "as"})
        allm = [m for g in d["groups"] for m in g["members"]]
        self.assertEqual(len(allm), len(syms))
        self.assertTrue(all(abs(m["weight"] - 1 / len(syms)) < 1e-12 for m in allm))
        eu = next(g for g in d["groups"] if g["id"] == "eu")
        self.assertAlmostEqual(eu["ret"], (6 * 0.01 - 0.01) / 7)
        self.assertEqual(d["missing"], ["^N225"])
        self.assertTrue(any("Equal weight" in n["en"] for n in d["notes"]))
        self.assertNotIn("CL=F", json.dumps(d))


if __name__ == "__main__":
    unittest.main()
