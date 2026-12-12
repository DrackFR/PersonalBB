"""BI VIEW: the AI analyst view of an industry (sectorai.py). The model is always mocked."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import json
import re
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import ai, aibudget, bi, bi_feed, bi_keydata, config, dockpi as D, sectorai as S, store
from personalbb_worker import bi_taxonomy as tax

NODE = next(n for n, v in tax.NODES.items() if v["br"] and n not in tax.CHILDREN)   # a leaf with B3 members


def inputs():
    """A small, hand-made input set."""
    return S.build(NODE, "en",
                   [{"id": "X:1", "node": NODE, "name": "Série", "name_en": "Series", "unit": "%", "unit_en": "%", "value": 4.53, "date": "2026-11-30",
                     "chg": 0.25, "chg_kind": "p.p.", "period": "MoM", "z": 1.7, "yoy": None, "src": "SGS"}],
                   [{"key": "h1", "title": "Sales rose 1.743,5 thousand units", "url": "https://x/1", "publisher": "Pub", "feed": "pub", "published_at": "2026-12-01T10:00:00Z",
                     "summary": "The association said so."}],
                   [{"id": "AAAA3", "name": "A", "market": "BR", "mcap_usd": 2e9, "pe": 8.4, "ev_ebitda": 5.0, "pb": 1.2, "dy": 6.0, "roe": 15.0}],
                   [{"key": "pe", "pt": "P/L", "en": "P/E", "value": 8.4, "companies": 1, "hist_n": 30, "hist_from": "2026-10-01", "hist_median": 10.0,
                     "hist_min": 8.0, "hist_max": 12.0, "pct": 0.1, "stance": "cheap", "higher_is_cheaper": False}],
                   [], [{"date": "2026-12-20", "kind": "earnings", "title": "AAAA3 A: resultado", "title_en": "AAAA3 A: earnings", "source": "TradingView Screener", "url": None}],
                   [], {})


def answer(**over):
    a = {"thesis": [{"text": "Demand is firming.", "ids": ["K1", "H1"]}],
         "drivers": [{"text": "Rates up.", "direction": "up", "ids": ["K1"]}],
         "risks": [{"text": "Sales of 1,743.5 thousand units may not last.", "ids": ["H1"]}],   # US notation of the input's 1.743,5
         "catalysts": [{"text": "Earnings.", "date": "2026-12-20", "ids": ["E1"]}],
         "watch": [{"indicator": "The series", "why": "demand gauge", "ids": ["K1"]}],
         "valuation": {"stance": "cheap", "text": "Below its own history.", "ids": ["M1"]},
         "sentiment": {"score": 64, "ids": ["K1", "H1"]}}
    a.update(over)
    return a


def message(ans: dict, cost=0.0021) -> dict:
    return {"content": [{"type": "text", "text": json.dumps(ans)}], "model": "claude-haiku-5-5", "stop_reason": "end_turn", "_cost": cost}


class Base(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'sectorai:%' OR k LIKE 'dockpi:%'")
        store.db().commit()
        S._running.clear()
        p = mock.patch.object(config, "MODE", "live")
        p.start()
        self.addCleanup(p.stop)


class Check(Base):
    def test_inputs_numbered_with_their_lines(self):
        d = inputs()
        self.assertEqual([x["id"] for x in d["inputs"]], ["K1", "H1", "C1", "M1", "E1"])
        self.assertEqual(d["counts"], {"K": 1, "H": 1, "C": 1, "M": 1, "P": 0, "E": 1, "D": 0})
        self.assertIn("latest 4.53 % on 2026-11-30", d["inputs"][0]["text"])
        self.assertIn("terminal's reading: cheap", d["inputs"][3]["text"])
        self.assertEqual(d["data"]["companies"][0]["ref"], "C1")
        self.assertFalse(d["personal"])

    def test_good_answer_kept_whole(self):
        v, drops = S.verify(answer(), inputs()["inputs"])
        self.assertEqual(drops, {})
        self.assertEqual([len(v[k]) for k in ("thesis", "drivers", "risks", "catalysts", "watch")], [1, 1, 1, 1, 1])
        self.assertEqual(v["catalysts"][0]["date"], "2026-12-20")
        self.assertEqual(v["valuation"]["stance"], "cheap")
        self.assertEqual(v["sentiment"], {"score": 64, "ids": ["K1", "H1"]})

    def test_bad_items_dropped_and_counted(self):
        bad = answer(
            thesis=[{"text": "Cites nothing real.", "ids": ["H9"]}, {"text": "No citation.", "ids": []}, {"text": "Fine [K1].", "ids": ["[k1]"]}],
            drivers=[{"text": "Output up 9.9%.", "direction": "up", "ids": ["K1"]},                 # a number no input states
                     {"text": "Change of 0.25 p.p.", "direction": "sideways", "ids": ["K1"]}],      # stated: kept, direction folded to flat
            catalysts=[{"text": "Earnings.", "date": "2026-12-21", "ids": ["E1"]}, {"text": "Undated.", "date": None, "ids": ["H1"]}],
            watch=[{"indicator": "A headline", "why": "x", "ids": ["H1"]}],
            valuation={"stance": "expensive", "text": "Rich.", "ids": ["M1"]},
            sentiment={"score": 140, "ids": ["K1"]})
        v, drops = S.verify(bad, inputs()["inputs"])
        self.assertEqual(drops, {"unknown_id": 1, "no_id": 1, "number": 1, "date": 1, "kind": 1, "stance": 1, "range": 1})
        self.assertEqual([t["text"] for t in v["thesis"]], ["Fine [K1]."])
        self.assertEqual(v["drivers"], [{"text": "Change of 0.25 p.p.", "ids": ["K1"], "direction": "flat"}])
        self.assertEqual(v["catalysts"], [{"text": "Undated.", "ids": ["H1"], "date": None}])
        self.assertEqual((v["watch"], v["valuation"], v["sentiment"]), ([], None, None))

    def test_valuation_must_cite_m_and_limits(self):
        v, drops = S.verify(answer(valuation={"stance": "cheap", "text": "x", "ids": ["K1"]},
                                   risks=[{"text": f"Risk {c}.", "ids": ["H1"]} for c in "abcdefg"]), inputs()["inputs"])
        self.assertIsNone(v["valuation"])
        self.assertEqual(len(v["risks"]), 5)
        self.assertEqual(drops, {"kind": 1, "extra": 2})

    def test_no_multiples_allows_insufficient_without_ids(self):
        d = S.build(NODE, "pt", [], [{"key": "h", "title": "T", "url": "u", "publisher": "P", "feed": "f", "published_at": None, "summary": None}], [], [], [], [], [], {})
        v, drops = S.verify({"valuation": {"stance": "insufficient_history", "text": "Sem histórico.", "ids": []}}, d["inputs"])
        self.assertEqual(v["valuation"]["stance"], "insufficient_history")
        self.assertEqual(drops, {})
        v, drops = S.verify({"valuation": {"stance": "cheap", "text": "Barato.", "ids": []}}, d["inputs"])
        self.assertIsNone(v["valuation"])

    def test_numbers(self):
        allowed = S._allowed(["H1"], {x["id"]: x for x in inputs()["inputs"]})
        self.assertTrue(S.numbers_ok("1.743,5 and 1,743.5 and [K1] and C12", allowed))
        self.assertFalse(S.numbers_ok("about 1.7 thousand", allowed))


class Multiples(Base):
    def test_reading_against_own_history(self):
        hist = [10.0 + i * 0.1 for i in range(30)]
        self.assertEqual(S.reading(9.0, hist, False)[0], "cheap")
        self.assertEqual(S.reading(20.0, hist, False)[0], "expensive")
        self.assertEqual(S.reading(11.5, hist, False)[0], "in_line")
        self.assertEqual(S.reading(20.0, hist, True)[0], "cheap")         # a high dividend yield is cheap
        self.assertEqual(S.reading(9.0, hist[:S.MIN_HIST - 1], False), ("insufficient_history", None))

    def test_history_is_recorded_once_a_day(self):
        rows = [{"pe": 8.0, "ev_ebitda": 5.0, "pb": -1.0, "dy": 3.0}, {"pe": 10.0, "ev_ebitda": None, "pb": 2.0, "dy": 5.0}]
        med = S.medians(rows)
        self.assertEqual((med["pe"]["value"], med["pb"]["value"], med["pb"]["n"]), (9.0, 2.0, 1))   # negative P/B left out
        S.record_history(NODE, med, "2026-12-01")
        S.record_history(NODE, S.medians([{"pe": 12.0}]), "2026-12-01")
        h = S.record_history(NODE, med, "2026-12-02")
        self.assertEqual(sorted(h), ["2026-12-01", "2026-12-02"])
        self.assertEqual(h["2026-12-01"]["pe"], 12.0)
        rows = S.multiple_rows(med, h, "2026-12-02")
        pe = rows[0]
        self.assertEqual((pe["value"], pe["hist_n"], pe["hist_from"], pe["stance"]), (9.0, 1, "2026-12-01", "insufficient_history"))


class Generate(Base):
    def setUp(self):
        super().setUp()
        for target, kw in ((ai, {"_key": mock.DEFAULT, "require_consent": mock.DEFAULT}), (S, {"assemble": mock.DEFAULT})):
            p = mock.patch.multiple(target, **kw)
            m = p.start()
            self.addCleanup(p.stop)
            if target is S:
                m["assemble"].side_effect = lambda node, lang: inputs()
            else:
                m["_key"].return_value = "k"

    def test_one_checked_call_then_cache_then_refresh(self):
        bad = answer(drivers=[{"text": "Up 9.9%.", "direction": "up", "ids": ["K1"]}, {"text": "Rates up.", "direction": "up", "ids": ["K1"]}])
        with mock.patch.object(ai, "call", return_value=message(bad)) as call:
            r = S.h_generate({"lang": "en"}, NODE.upper())
            again = S.h_generate({"lang": "en"}, NODE)
            self.assertEqual(call.call_count, 1)
            fresh = S.h_generate({"lang": "en", "refresh": 1}, NODE)
            self.assertEqual(call.call_count, 2)
        feature, req = call.call_args[0][:2]
        self.assertEqual(feature, "sector_view")
        self.assertEqual(req["model"], ai.cheapest_model())
        self.assertEqual(req["output_config"]["format"]["type"], "json_schema")
        self.assertIn("[M1] median P/E of 1 companies today 8.4", req["messages"][0]["content"])
        self.assertIn("English", req["system"][0]["text"])
        self.assertEqual((r["cached"], again["cached"], fresh["cached"]), (False, True, False))
        self.assertEqual((r["dropped"], r["drops"]), (1, {"number": 1}))
        self.assertEqual(r["kept"], 7)
        self.assertEqual((r["model"], r["cost"]), ("claude-haiku-5-5", 0.0021))
        self.assertEqual([x["id"] for x in r["inputs"]], ["K1", "H1", "C1", "M1", "E1"])
        self.assertTrue(r["at"])
        stored = json.loads(store.kv_get(S.view_key(NODE, "en")))
        self.assertEqual(stored["view"]["drivers"][0]["text"], "Rates up.")
        self.assertIsNone(store.kv_get(S.view_key(NODE, "pt")))              # cached per language

    def test_estimate_spends_nothing(self):
        with mock.patch.object(ai, "call") as call, mock.patch.object(aibudget, "reserve") as res:
            e = S.h_generate({"estimate": 1, "lang": "pt"}, NODE)
        self.assertEqual((call.call_count, res.call_count), (0, 0))
        self.assertEqual(e["model"], ai.cheapest_model())
        self.assertGreater(e["tokens_est"], 100)
        self.assertGreater(e["usd_max"], 0)
        self.assertNotIn("disabled", e)
        self.assertIsNone(store.kv_get(S.view_key(NODE, "pt")))
        with mock.patch.object(ai, "_key", side_effect=ValueError("sem chave")), mock.patch.object(ai, "call") as call:
            e = S.h_generate({"estimate": 1}, NODE)
        self.assertEqual((call.call_count, e["disabled"]), (0, "sem chave"))

    def test_disabled_without_key_or_consent(self):
        with mock.patch.object(ai, "_key", side_effect=ValueError("sem chave")), mock.patch.object(ai, "call") as call:
            self.assertEqual(S.h_generate({}, NODE), {"disabled": "sem chave"})
        with mock.patch.object(ai, "require_consent", side_effect=ai.ConsentRequired()), mock.patch.object(ai, "call") as call2:
            self.assertIn("Anthropic", S.h_generate({}, NODE)["disabled"])
        self.assertEqual((call.call_count, call2.call_count), (0, 0))

    def test_invalid_or_refused_answer_stores_nothing(self):
        with mock.patch.object(ai, "call", return_value={"content": [{"type": "text", "text": "not json"}], "_cost": 0.001}):
            with self.assertRaises(ValueError):
                S.h_generate({}, NODE)
        with mock.patch.object(ai, "call", return_value={"content": [], "stop_reason": "refusal", "_cost": 0.001}):
            with self.assertRaises(ValueError):
                S.h_generate({}, NODE)
        self.assertIsNone(store.kv_get(S.view_key(NODE, "pt")))
        self.assertEqual(S._running, {})

    def test_get_never_calls_the_model_and_shows_the_cache(self):
        with mock.patch.object(ai, "call") as call:
            g = S.h_view({"lang": "en"}, NODE)
        self.assertEqual(call.call_count, 0)
        self.assertIsNone(g["view"])
        self.assertEqual(g["ai"]["state"], "missing")
        with mock.patch.object(ai, "call", return_value=message(answer())):
            S.h_generate({"lang": "en"}, NODE)
        with mock.patch.object(ai, "call") as call:
            g = S.h_view({"lang": "en"}, NODE)
        self.assertEqual(call.call_count, 0)
        self.assertEqual((g["ai"]["state"], g["view"]["kept"], g["view"]["dropped"]), ("ready", 7, 0))
        self.assertEqual(g["data"]["multiples"][0]["ref"], "M1")
        with mock.patch.object(ai, "_key", side_effect=ValueError("sem chave")):
            g = S.h_view({}, NODE)
        self.assertEqual(g["ai"]["state"], "disabled")
        self.assertTrue(g["data"]["companies"])                              # the data panel stays
        json.dumps(g)


class Assemble(Base):
    def test_live_inputs_with_kpis_and_history(self):
        tk = tax.NODES[NODE]["br"][0]
        text = "A companhia encerrou o trimestre com 1.743 lojas em 15 estados, após abrir 40 lojas no período."
        facts, _ = D.verify({"kpis": [{"key": "units", "label": "Lojas", "value": 1743, "unit": "lojas", "period": "2026-Q3", "basis": "stock", "scope": None,
                                       "quote": "encerrou o trimestre com 1.743 lojas em 15 estados"}]}, text)
        rec = {"v": D.V, "ticker": tk, "name": f"{tk} SA", "url": f"https://www.rad.cvm.gov.br/doc?{tk}", "title": "Release", "date": "2026-11-05", "kind": "release",
               "source": "CVM", "facts": facts, "period": "2026-Q3", "model": "m", "cost": 0.001, "at": "2026-11-06T10:00:00Z", "kept": 1, "dropped": 0}
        D._put(D.doc_key(rec["url"]), rec)
        D._index_add(tk, rec["url"])
        peers = {"rows": [{"id": tk, "name": "Co", "market": "BR", "mcap_usd": 1e9, "pe": 9.0, "ev_ebitda": 6.0, "pb": 1.5, "dy": 4.0, "roe": 12.0,
                           "next_earnings": (date.today() + timedelta(days=5)).isoformat(), "ex_dividend": None, "quoted_at": "2026-12-11T20:00:00Z"}], "errors": {}}
        item = {"key": "k1", "title": "Headline", "url": "https://x", "publisher": "Pub", "feed": "pub", "published_at": "2026-12-10T00:00:00Z", "summary": "Lead."}
        with mock.patch.object(bi, "peers", return_value=peers), mock.patch.object(bi, "_cal_rows", return_value=[]), \
                mock.patch.object(S, "_deal_rows", return_value=[]), mock.patch.object(bi_keydata, "cached", return_value=None), \
                mock.patch.object(bi_keydata, "refresh_later") as later, mock.patch.object(bi_feed, "query", return_value={"items": [item]}), \
                mock.patch.object(ai, "call") as call:
            d = S.assemble(NODE, "pt")
        self.assertEqual(call.call_count, 0)
        self.assertTrue(later.called or not tax.headline_series(NODE))
        self.assertEqual(d["counts"]["C"], 1)
        self.assertEqual(d["counts"]["E"], 1)
        self.assertEqual(d["counts"]["M"], 4)
        self.assertTrue(d["personal"])
        p = next(x for x in d["inputs"] if x["kind"] == "P")
        self.assertIn("1.743 lojas", p["text"])
        self.assertEqual(d["data"]["kpis"][0]["value"], 1743)
        self.assertEqual(json.loads(store.kv_get(S.mult_key(NODE)))[date.today().isoformat()]["pe"], 9.0)
        self.assertTrue(all(m["stance"] == "insufficient_history" for m in d["data"]["multiples"]))


class Fixtures(Base):
    def test_no_network_no_model_same_check(self):
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(ai, "call") as call, mock.patch.object(bi, "peers") as peers, \
                mock.patch.object(S, "_deal_rows") as deals, mock.patch.object(bi, "_cal_rows") as cal, \
                mock.patch.object(ai, "_key", side_effect=ValueError("sem chave")):
            g = S.h_view({}, NODE)
            e = S.h_generate({"estimate": 1}, NODE)
            r = S.h_generate({}, NODE)
            g2 = S.h_view({}, NODE)
        self.assertEqual((call.call_count, peers.call_count, deals.call_count, cal.call_count), (0, 0, 0, 0))
        self.assertTrue(g["fixture"])
        self.assertEqual(g["ai"]["state"], "missing")
        self.assertEqual(e["usd_max"], 0.0)
        self.assertEqual({k for k, n in g["counts"].items() if n}, {"K", "H", "C", "M", "P", "E"})
        self.assertTrue(g["data"]["kpi_table"]["keys"])
        stance = {m["key"]: m["stance"] for m in g["data"]["multiples"]}
        self.assertEqual(stance, {"pe": "cheap", "ev_ebitda": "in_line", "pb": "expensive", "dy": "insufficient_history"})
        self.assertEqual(r["drops"], {"unknown_id": 1, "number": 1, "no_id": 1, "date": 1})
        self.assertEqual(r["view"]["valuation"]["stance"], "cheap")
        self.assertEqual(len(r["view"]["watch"]), 2)
        self.assertEqual((r["cost"], r["model"]), (0.0, "fixture"))
        self.assertEqual(g2["view"]["kept"], r["kept"])
        json.dumps(g2)


class Routes(Base):
    def test_patterns_and_unknown_node(self):
        self.assertEqual(re.match(S.ROUTES_GET[0][0], f"/api/sectorai/{NODE}").group(1), NODE)
        self.assertEqual(re.match(S.ROUTES_POST[0][0], "/api/sectorai/semis").group(1), "semis")
        self.assertIsNone(re.match(S.ROUTES_GET[0][0], "/api/sectorai/../x"))
        with self.assertRaises(LookupError):
            S.h_view({}, "no_such_node")
        with self.assertRaises(LookupError):
            S.h_generate({}, "no_such_node")


if __name__ == "__main__":
    unittest.main()
