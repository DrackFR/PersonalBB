"""AIOD (aiod.py): the automated security summary — move words, number formats, session phase and the pre-market gate,
the ex-self peer rule, dividends, the B3 lending wording, assembly with stubbed sources (no network) and the AI
paragraph's gate."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import ai, ai_exposure, aiod as A, store

UTC = timezone.utc


def bars(n: int = 300, end: str = "2026-12-02", start_px: float = 100.0, step: float = 0.001, last: float | None = None):
    """n weekday closes ending on `end`, rising by `step` a day; `last` overrides the final close."""
    out, d, px = [], date.fromisoformat(end), start_px
    days = []
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    for i, x in enumerate(reversed(days)):
        px *= 1 + step + (0.012 if i % 2 else -0.012)          # σ ≈ 1.2% a day
        out.append({"date": x.isoformat(), "close": round(px, 4), "volume": 1e6})
    if last is not None:
        out[-1]["close"] = last
    return out


class Words(unittest.TestCase):
    def test_floors_and_ladder(self):
        self.assertEqual(A.level(0.002, "1d"), 0)                  # under the 0.25% floor: little changed
        self.assertEqual(A.level(0.01, "1d", 0.015), 1)            # z = 0.66
        self.assertEqual(A.level(0.025, "1d", 0.015), 2)           # z = 1.65
        self.assertEqual(A.level(0.04, "1d", 0.015), 3)
        self.assertEqual(A.level(0.08, "1d", 0.015), 4)
        self.assertEqual(A.level(0.007, "5d"), 0)                  # 5d floor 0.75%
        self.assertEqual(A.level(0.02, "52w"), 0)                  # 52w floor 3%
        self.assertEqual(A.level(-0.04, "1d", 0.015), 3)
        self.assertEqual(A.verb(0.01, 1, "en"), "rose")
        self.assertEqual(A.verb(0.01, 1, "en", 1), "gained")       # synonyms rotate per sentence
        self.assertEqual(A.verb(-0.01, 2, "en", 1), "slid")
        self.assertEqual(A.verb(0.09, 4, "en"), "surged")
        self.assertEqual(A.verb(-0.09, 4, "pt"), "desabou")
        self.assertEqual(A.verb(0.01, 1, "pt", 0, plural=True), "subiram")
        self.assertEqual(A.little("pt", True), "ficaram praticamente estáveis")

    def test_numbers(self):
        self.assertEqual(A.money(190.69, "USD", "en"), "$190.69")
        self.assertEqual(A.money(1190.69, "USD", "pt"), "US$ 1.190,69")
        self.assertEqual(A.money(41.81, "BRL", "pt"), "R$ 41,81")
        self.assertEqual(A.fpct(-0.0123, "pt"), "1,2%")
        self.assertEqual(A.fpct(0.27, "en"), "27%")                 # no decimals from 10% up
        self.assertEqual(A.fnum(176680, 0, "pt"), "176.680")
        self.assertEqual(A.days_phrase(2.3, "en"), "two days")
        self.assertEqual(A.days_phrase(1.2, "en"), "one day")
        self.assertEqual(A.days_phrase(0.3, "pt"), "menos de um dia")
        self.assertEqual(A.days_phrase(12.4, "pt"), "12 dias")
        self.assertEqual(A.days_phrase(5.3, "pt"), "cinco dias")
        self.assertEqual(A.fdate("2027-01-28", "en"), "Jan 28, 2027")
        self.assertEqual(A.fdate("2027-01-28", "pt"), "28/01/2027")

    def test_names(self):
        self.assertEqual(A.short_name("Apple Inc.", "AAPL.US"), "Apple")
        self.assertEqual(A.short_name("Microsoft Corporation", "MSFT.US"), "Microsoft")
        self.assertEqual(A.short_name("Petróleo Brasileiro S.A. - Petrobras", "PETR4"), "Petrobras")
        self.assertEqual(A.short_name("VALE S.A.", "VALE3"), "Vale")
        self.assertEqual(A.short_name("PETROBRAS", "PETR4"), "Petrobras")
        self.assertEqual(A.short_name("Demo Corp. (fictional)", "DEMO.US"), "Demo")
        self.assertEqual(A.short_name(None, "AAPL.US"), "AAPL")


class Phase(unittest.TestCase):
    def test_nyse_windows(self):
        at = lambda h, m=0, d=3: A.phase("US", datetime(2026, 12, d, h, m, tzinfo=UTC))["phase"]  # noqa: E731 (EST = UTC-5)
        self.assertEqual(at(5, 36), "closed")     # 00:36 ET: yesterday's pre-market values must not show
        self.assertEqual(at(13, 6), "pre")        # 08:06 ET
        self.assertEqual(at(15, 0), "open")
        self.assertEqual(at(21, 30), "after")     # 16:30 ET
        self.assertEqual(at(2, 0, 4), "closed")   # 21:00 ET the day before
        self.assertEqual(at(13, 6, 5), "closed")  # Saturday

    def test_b3(self):
        self.assertEqual(A.phase("B3", datetime(2026, 12, 3, 12, tzinfo=UTC))["phase"], "closed")   # 09:00 BRT
        self.assertEqual(A.phase("B3", datetime(2026, 12, 3, 14, tzinfo=UTC))["phase"], "open")
        self.assertEqual(A.phase("B3", datetime(2026, 12, 3, 22, tzinfo=UTC))["phase"], "closed")   # no after-hours line

    def test_extended_only_inside_the_window(self):
        tv = {"premarket_close": 191.02, "premarket_change": 0.17, "premarket_volume": 176680}
        self.assertIsNone(A.extended({"phase": "closed"}, tv))
        x = A.extended({"phase": "pre"}, tv)
        self.assertAlmostEqual(x["change"], 0.0017)
        self.assertIsNone(A.extended({"phase": "pre"}, {**tv, "premarket_volume": 0}))
        self.assertIsNone(A.extended({"phase": "after"}, tv))      # after hours read the post-market columns

    def test_reference_session(self):
        b = bars(10, end="2026-12-03")
        pre = A.ref_session(b, {"phase": "pre", "today": "2026-12-03", "started": False})
        self.assertEqual(pre["date"], "2026-12-02")                 # a bar of today before the open is ignored
        self.assertFalse(pre["is_today"])
        q = {"price": 50.0, "change_pct": 1.0, "time": "2026-12-03T15:00:00Z", "source": "brapi"}
        live = A.ref_session(b, {"phase": "open", "today": "2026-12-03", "started": True}, q)
        self.assertTrue(live["intraday"])
        self.assertEqual(live["close"], 50.0)


class Groups(unittest.TestCase):
    def test_ex_self_for_a_mega_cap(self):
        ms = [{"id": "AAPL.US", "weight": 0.0802, "ret": -0.0007}, {"id": "DELL.US", "weight": 0.008, "ret": 0.01},
              {"id": "HPQ.US", "weight": 0.006, "ret": 0.02}, {"id": "WDC.US", "weight": 0.004, "ret": -0.01}]
        g = A.group_move({"index": "SPX", "sub": "Tech HW", "members": ms}, "AAPL.US")
        self.assertTrue(g["ex_self"])
        self.assertAlmostEqual(g["self_share"], 0.0802 / 0.0982)
        self.assertEqual(g["n"], 3)
        self.assertAlmostEqual(g["r1"], (0.008 * 0.01 + 0.006 * 0.02 - 0.004 * 0.01) / 0.018)
        g2 = A.group_move({"index": "SPX", "sub": "Tech HW", "members": ms}, "DELL.US")
        self.assertFalse(g2["ex_self"])
        self.assertIsNone(A.group_move({"index": "SPX", "sub": "x", "members": ms[:1]}, "AAPL.US"))

    def test_group_horizons_need_coverage(self):
        ms = [{"id": "A", "weight": 0.6}, {"id": "B", "weight": 0.4}]
        h = A.group_horizons(ms, {"A": {"5d": 0.01, "30d": None, "52w": 0.2}, "B": {"5d": 0.03, "30d": 0.1, "52w": None}})
        self.assertAlmostEqual(h["5d"], 0.018)
        self.assertIsNone(h["30d"])            # only 40% of the weight has a value
        self.assertAlmostEqual(h["52w"], 0.2)


class Dividends(unittest.TestCase):
    def test_trailing_sum(self):
        divs = [{"ex_date": "2026-12-07", "rate": 1.2, "label": "DIVIDENDO"},     # future ex-date: not yet
                {"ex_date": "2026-08-21", "rate": 0.2, "label": "JCP"},
                {"ex_date": "2026-05-10", "rate": 0.5, "label": "DIVIDENDO"},
                {"ex_date": "2026-04-01", "rate": 10, "label": "BONIFICACAO"},     # not cash
                {"ex_date": "2025-11-01", "rate": 0.3, "label": "DIVIDENDO"}]     # older than 365 days
        total, covered = A.trailing_dividends(divs, "2026-12-02")
        self.assertAlmostEqual(total, 0.7)
        self.assertTrue(covered)
        self.assertEqual(A.trailing_dividends([], "2026-12-02"), (0, False))


def deps(market: str, now: datetime, **over):
    b = bars(300, end="2026-12-02", start_px=150 if market == "US" else 30, last=None)
    b[-1]["close"] = round(b[-2]["close"] * 1.0001, 4)        # little changed on the day
    ib = bars(300, end="2026-12-02", start_px=5000, step=0.0004)
    ib[-1]["close"] = round(ib[-2]["close"] * 0.998, 4)       # index −0.2%
    t = "AAPL.US" if market == "US" else "PETR4"
    ms = ([{"id": t, "ticker": "AAPL", "weight": 0.08, "ret": 0.0001}, {"id": "DELL.US", "ticker": "DELL", "weight": 0.01, "ret": 0.0004},
           {"id": "HPQ.US", "ticker": "HPQ", "weight": 0.008, "ret": -0.0002}] if market == "US" else
          [{"id": t, "ticker": t, "weight": 0.18, "ret": 0.0005}, {"id": "PRIO3", "ticker": "PRIO3", "weight": 0.3, "ret": -0.01},
           {"id": "PETR3", "ticker": "PETR3", "weight": 0.5, "ret": -0.006}])
    d = {
        "now": lambda: now,
        "prices": lambda tk: {"bars": b, "dividends": [{"ex_date": "2026-11-12", "rate": 0.26, "label": "CASH"},
                                                        {"ex_date": "2026-08-10", "rate": 0.26, "label": "CASH"},
                                                        {"ex_date": "2026-05-11", "rate": 0.26, "label": "CASH"},
                                                        {"ex_date": "2026-02-09", "rate": 0.26, "label": "CASH"}], "sources": ["Yahoo"]},
        "quote": lambda tk: {"price": None, "name": "PETRÓLEO BRASILEIRO S.A. - PETROBRAS", "trade_name": "PETROBRAS"},
        "summary": lambda tk, today: {"name": "Apple Inc." if market == "US" else "Petróleo Brasileiro S.A. - Petrobras", "source": "Yahoo",
                                      "as_of": "2026-12-03T05:00:00Z", "dividend_rate": 1.08, "dividend_yield": None, "trailing_div_rate": None,
                                      "float_shares": 14.5e9, "short_pct_float": 0.0099, "next": {"date": "2027-01-28", "estimated": False},
                                      "coverage": {"buy": 26, "hold": 12, "sell": 6, "target_mean": 200.0, "price": None},
                                      "forward_eps": 10.0, "forward_pe_provider": 30.0},
        "lending": lambda tk, m: ({"market": "US", "source": "FINRA", "latest": {"date": "2026-11-13", "days_to_cover": 2.4, "short_qty": 1.16e8},
                                   "history": [{"date": "2024-11-15", "days_to_cover": 0.8}, {"date": "2025-06-13", "days_to_cover": 2.5},
                                               {"date": "2026-11-13", "days_to_cover": 2.4}]} if m == "US" else
                                  {"market": "BR", "source": "B3", "local_since": "2026-11-03",
                                   "latest": {"date": "2026-12-02", "days_to_cover": 5.31, "pct_free_float": 0.0605, "chg": 0.216, "chg_since": "2026-11-03"}}),
        "group": lambda tk, m: {"index": "SPX" if m == "US" else "IBRA", "sub": "Technology Hardware, Storage & Peripherals" if m == "US" else "Petróleo, Gás e Biocombustíveis",
                                "asof": "x", "source": "TV", "index_ret": -0.002, "members": ms},
        "perf": lambda m, ids: {i: {"5d": 0.01, "30d": 0.03, "52w": 0.27} for i in ids},
        "extended": lambda tk: {"premarket_close": 191.02, "premarket_change": 0.17, "premarket_volume": 176680},
        "bench": lambda m: ib,
        "news": lambda tk, m: [{"key": "k1", "title": "Apple target raised on India growth", "publisher": "Wire", "url": "https://x/1", "tickers": [tk]}],
    }
    d.update(over)
    return d


class Build(unittest.TestCase):
    def test_us_in_pre_market(self):
        out = A.build("AAPL.US", deps("US", datetime(2026, 12, 3, 13, 6, tzinfo=UTC)))
        en, pt = out["render"]["en"], out["render"]["pt"]
        self.assertEqual(out["label"], "AAPL US Equity")
        self.assertEqual(out["phase"], "pre")
        self.assertEqual(en["headline"], "Apple Stock Was Little Changed")
        lead = A.plain(en["lead"])
        self.assertTrue(lead.startswith("Apple Inc. was little changed at $"), lead)
        self.assertIn("in the previous session as its peers in the S&P 500 Technology Hardware, Storage & Peripherals group", lead)
        sess = [A.plain(p) for p in en["session"]]
        self.assertEqual(sess[0], "In pre-market trading, the stock rose 0.2% to $191.02 in trading of 176,680 shares.")
        self.assertIn("while the S&P 500 lost 0.2%", sess[1])
        ins = [A.plain(p) for p in en["insights"]]
        self.assertTrue(any(x.startswith("Stock ") and "in the past 52 weeks. Its peers in the S&P 500 Technology Hardware, "
                            "Storage & Peripherals group" in x and x.endswith(" 27%.") for x in ins), ins)
        self.assertIn("Short interest was equal to two days of average trading volume. In the previous two years, the short-interest "
                      "ratio ranged from 0.8 days to 2.5 days. Shares sold short amount to 0.8% of float.", ins)
        self.assertTrue(any("times its estimated earnings per share for the coming year" in x for x in ins))
        self.assertTrue(any(x.startswith("The company's dividend yield is ") and "indicated annual rate" in x for x in ins))
        # links run real functions on the security
        cmds = {r.get("cmd") for p in en["insights"] for r in p if r.get("cmd")}
        self.assertLessEqual({"AAPL.US CHART 1Y", "AAPL.US EE", "AAPL.US DIV", "AAPL.US SI", "AAPL.US ERN", "AAPL.US ANR"}, cmds)
        self.assertEqual(pt["headline"], "Ação da Apple fecha praticamente estável")
        self.assertIn("No pré-mercado, a ação sobe 0,2%, a US$ 191,02, com 176.680 ações negociadas.", [A.plain(p) for p in pt["session"]])
        self.assertIn("O short interest equivalia a dois dias", pt["text"])
        self.assertEqual(out["related"][0]["title"], "Apple target raised on India growth")
        self.assertEqual(out["errors"], [])

    def test_calm_week_and_month_share_one_clause(self):
        out = A.build("AAPL.US", deps("US", datetime(2026, 12, 3, 13, 6, tzinfo=UTC)))
        self.assertIn("The shares were little changed in the past 5 and 30 days.", out["render"]["en"]["text"])
        self.assertIn("As ações ficaram praticamente estáveis nos últimos 5 e 30 dias.", out["render"]["pt"]["text"])

    def test_open_session_speaks_in_the_present(self):
        b = bars(300, end="2026-12-03")
        b[-1]["close"] = round(b[-2]["close"] * 1.031, 4)
        out = A.build("AAPL.US", deps("US", datetime(2026, 12, 3, 15, tzinfo=UTC), prices=lambda tk: {"bars": b, "dividends": [], "sources": ["Y"]}))
        self.assertEqual(out["phase"], "open")
        self.assertEqual(out["render"]["en"]["headline"], "Apple Stock Is Up 3.1% Today")
        self.assertEqual(out["render"]["pt"]["headline"], "Ação da Apple sobe 3,1% hoje")
        self.assertIn("Apple Inc. is up 3.1% at $", A.plain(out["render"]["en"]["lead"]))
        self.assertIn(" today", A.plain(out["render"]["en"]["lead"]))

    def test_us_after_midnight_has_no_pre_market_line(self):
        called = []
        d = deps("US", datetime(2026, 12, 3, 5, 36, tzinfo=UTC), extended=lambda tk: called.append(tk) or {"premarket_close": 1, "premarket_change": 1, "premarket_volume": 9})
        out = A.build("AAPL.US", d)
        self.assertEqual(called, [])                                 # not even asked outside the window
        self.assertNotIn("pre-market", out["render"]["en"]["text"])

    def test_missing_parts_drop_their_sentences(self):
        def boom(*a):
            raise RuntimeError("down")
        out = A.build("AAPL.US", deps("US", datetime(2026, 12, 3, 5, 36, tzinfo=UTC), summary=boom, lending=boom, group=boom))
        en = out["render"]["en"]
        self.assertNotIn("times its estimated", en["text"])
        self.assertNotIn("Short interest", en["text"])
        self.assertNotIn("Analysts", en["text"])
        self.assertNotIn(" 0.0%", en["text"])
        last = out["facts"]["ref"]["close"]
        self.assertIn(f"The company's dividend yield is {A.fpct(1.04 / last, 'en', 1)} on a trailing 12-month basis.", en["text"])  # no indicated rate
        self.assertEqual(A.plain(en["session"][0]), "The S&P 500 lost 0.2% in the previous session.")
        self.assertEqual({e["part"] for e in out["errors"]}, {"summary", "lending", "group"})
        self.assertEqual(en["headline"], "AAPL Stock Was Little Changed")

    def test_b3_lending_wording(self):
        out = A.build("PETR4", deps("B3", datetime(2026, 12, 3, 12, tzinfo=UTC)))
        pt, en = out["render"]["pt"], out["render"]["en"]
        self.assertEqual(out["label"], "PETR4 BZ Equity")
        self.assertEqual(pt["headline"], "Ação da Petrobras fecha praticamente estável")
        self.assertIn("As ações emprestadas (aluguel) equivaliam a cinco dias do volume médio negociado. Desde 03/11/2026, o saldo "
                      "emprestado subiu 22%. O saldo emprestado soma 6,0% do free float.", [A.plain(p) for p in pt["insights"]])
        self.assertIn("Shares on loan were equal to five days", en["text"])
        self.assertNotIn("two years", en["text"])
        self.assertIn("IBrA Petróleo, Gás e Biocombustíveis subsector", en["text"])
        self.assertIn("o Ibovespa perdeu 0,2%", pt["text"])
        self.assertFalse(out["facts"]["group"]["ex_self"])          # 18% of its subsector

    def test_other_asset_classes_refused(self):
        with self.assertRaises(LookupError):
            A.build("BTC-USD.CRYPTO", deps("US", datetime(2026, 12, 3, 13, tzinfo=UTC)))

    def test_fixture_demo_is_offline_and_labelled(self):
        out = A.build("DEMO.US")
        self.assertTrue(out["fixture"])
        self.assertEqual(out["phase"], "pre")
        self.assertIn("In pre-market trading", out["render"]["en"]["text"])
        self.assertEqual(out["sources"][0]["source"], "FIXTURE (sintético)")
        b3 = A.build("DEMO3")
        self.assertIn("Ação da Demonstração", b3["render"]["pt"]["headline"])


class Routes(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'aiod:%'")
        self.d = A.build("AAPL.US", deps("US", datetime(2026, 12, 3, 13, 6, tzinfo=UTC)))
        p = mock.patch.object(A, "cached", return_value=self.d)
        p.start()
        self.addCleanup(p.stop)

    def test_get_carries_both_renders_and_no_ai_without_a_key(self):
        with mock.patch.object(A.ai, "_key", side_effect=ValueError("sem chave de teste")):
            out = A.h_aiod({}, "AAPL.US")
        self.assertEqual(set(out["render"]), {"pt", "en"})
        self.assertEqual(out["ai_note"], {"pt": None, "en": None})
        self.assertFalse(out["ai_key"])

    def test_ai_disabled_without_key_or_consent(self):
        with mock.patch.object(A.ai, "call") as call:
            with mock.patch.object(A.ai, "_key", side_effect=ValueError("sem chave de teste")):
                self.assertIn("disabled", A.h_aiod_ai({"ticker": "AAPL.US"}))
            with mock.patch.object(A.ai, "_key", return_value="k"), mock.patch.object(A.ai, "require_consent", side_effect=ai.ConsentRequired()):
                self.assertIn("disabled", A.h_aiod_ai({"ticker": "AAPL.US"}))
            call.assert_not_called()
        with self.assertRaises(ValueError):
            A.h_aiod_ai({"ticker": "AAPL US; drop"})

    def test_ai_paragraph_cites_known_facts_and_is_cached(self):
        msg = {"content": [{"type": "text", "text": json.dumps({"paragraph": [{"text": "Apple held steady.", "cites": ["F1", "F99"]},
                                                                            {"text": "No source.", "cites": []}]})}],
               "stop_reason": "end_turn", "_cost": 0.001}
        with mock.patch.object(A.ai, "_key", return_value="k"), mock.patch.object(A.ai, "require_consent"), \
                mock.patch.object(A.ai, "call", return_value=msg) as call:
            out = A.h_aiod_ai({"ticker": "AAPL.US", "lang": "en"})
            self.assertEqual(call.call_args.args[0], "aiod_note")
            self.assertEqual(out["paragraph"][0]["cites"], ["F1"])
            self.assertTrue(out["paragraph"][1]["unsupported"])
            again = A.h_aiod_ai({"ticker": "AAPL.US", "lang": "en"})
            self.assertTrue(again["cached"])
            self.assertEqual(call.call_count, 1)
        with mock.patch.object(A.ai, "_key", return_value="k"):
            self.assertIsNotNone(A.h_aiod({}, "AAPL.US")["ai_note"]["en"])
            with ai_exposure.model_call(allow_personal=True):
                self.assertIsNotNone(A.h_aiod({}, "AAPL.US")["ai_note"]["en"])
            with ai_exposure.model_call(allow_personal=False):   # the user's AI paragraphs are personal
                self.assertEqual(A.h_aiod({}, "AAPL.US")["ai_note"], {"pt": None, "en": None})

class News(unittest.TestCase):
    def test_stories_about_the_security_come_first(self):
        """brapi tags a story with every ticker it mentions: an Nvidia story tagged VALE3 ranks after Vale's own."""
        items = [
            {"title": "Huang admite desvio de chips da Nvidia", "tickers": ["NVDC34", "VALE3"], "importance": 5, "published_at": "2026-12-02T09:00:00Z", "source": "brapi"},
            {"title": "Vale descarta IPO da unidade de metais", "tickers": ["VALE3"], "importance": 3, "published_at": "2026-12-01T18:00:00Z", "source": "brapi"},
            {"title": "Leilão de baterias tem 6 mil projetos", "tickers": ["CMIG3", "VALE3"], "importance": 4, "published_at": "2026-12-01T19:00:00Z", "source": "brapi"},
            {"title": "Mineradora mantém guidance", "tickers": ["VALE3", "RIOT34"], "importance": 2, "published_at": "2026-11-30T10:00:00Z", "source": "brapi"},
        ]
        got = [s["title"] for s in A.pick_news(items, 3, root="VALE3")]
        self.assertEqual(got[:2], ["Vale descarta IPO da unidade de metais", "Mineradora mantém guidance"])
        self.assertTrue(A.about({"source": "brapi", "title": "What Is Apple (AAPL) Planning", "tickers": []}, "AAPL"))
        self.assertTrue(A.about({"source": "firs", "title": "Readers respond", "tickers": ["X"]}, "AAPL"))
        self.assertTrue(A.about({"source": "brapi", "title": "Petrobras quer pagar dividendo extra", "tickers": ["BRKM3", "PETR4"]}, "PETR"))
        self.assertFalse(A.about({"source": "brapi", "title": "Primeiro leilão de baterias", "tickers": ["CMIG3", "PETR4"]}, "PETR"))
        self.assertEqual((A._root("PETR4"), A._root("AAPL.US"), A._root("BPAC11")), ("PETR", "AAPL", "BPAC"))
        # Yahoo's per-ticker feed mixes in other companies' stories: untagged rows are related reading only
        self.assertFalse(A.about({"source": "yahoo_rss", "title": "Tesla deliveries beat", "tickers": []}, "AAPL"))
        self.assertTrue(A.about({"source": "yahoo_rss", "title": "Tesla deliveries beat", "tickers": ["AAPL.US"]}, "AAPL"))

    def test_untagged_yahoo_ranks_after_tagged_stories(self):
        items = [
            {"title": "Tesla deliveries beat", "source": "yahoo_rss", "tickers": [], "rank": {"score": 5.0}, "published_at": "2026-12-02T12:00:00Z"},
            {"title": "Apple opens a new store", "source": "yahoo_rss", "tickers": ["AAPL.US"], "rank": {"score": 1.0}, "published_at": "2026-11-30T12:00:00Z"},
        ]
        self.assertEqual([s["title"] for s in A.pick_news(items, 2, root="AAPL.US")], ["Apple opens a new store", "Tesla deliveries beat"])

    def test_low_brapi_importance_does_not_beat_the_rank_score(self):
        """brapi importance 1-2 is a tie-breaker after the First Word rank score; importance >= 3 still comes first."""
        items = [
            {"title": "Petrobras importance 2", "source": "brapi", "tickers": ["PETR4"], "importance": 2, "published_at": "2026-12-02T12:00:00Z"},
            {"title": "Petrobras ranked story", "source": "firs", "tickers": ["PETR4"], "rank": {"score": 4.0}, "published_at": "2026-12-01T12:00:00Z"},
            {"title": "Petrobras importance 3", "source": "brapi", "tickers": ["PETR4"], "importance": 3, "published_at": "2026-11-30T12:00:00Z"},
        ]
        self.assertEqual([s["title"] for s in A.pick_news(items, 3, root="PETR4")],
                         ["Petrobras importance 3", "Petrobras ranked story", "Petrobras importance 2"])


class ModelCall(unittest.TestCase):
    """A model call without the opt-in (history-free) reaches AIOD's worker threads, builds and caches apart from the
    user's summary, and never carries personal-scope Data Wire rows."""

    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'aiod:%'")

    def test_parts_see_the_callers_context(self):
        with ai_exposure.model_call(allow_personal=False):
            res, errs = A._gather({"a": ai_exposure.history_free}, 5)
        self.assertEqual((res, errs), ({"a": True}, {}))
        res, _ = A._gather({"a": ai_exposure.history_free}, 5)
        self.assertEqual(res, {"a": False})

    def test_cache_keys_apart(self):
        calls = []

        def fake(t, deps=None, deadline=None):
            calls.append(ai_exposure.history_free())
            return {"ticker": t, "errors": [], "who": "free" if ai_exposure.history_free() else "user"}
        with mock.patch.object(A, "build", side_effect=fake):
            self.assertEqual(A.cached("KEYS3")["who"], "user")
            with ai_exposure.model_call(allow_personal=False):
                self.assertEqual(A.cached("KEYS3")["who"], "free")
            with ai_exposure.model_call(allow_personal=True):
                self.assertEqual(A.cached("KEYS3")["who"], "user")
        self.assertEqual(calls, [False, True])

    def test_news_drops_personal_rows(self):
        from personalbb_worker import newspages
        rows = [{"title": "Public row", "source": "datawire", "tickers": ["XYZ.US"], "scope": "public"},
                {"title": "Personal row", "source": "datawire", "tickers": ["XYZ.US"], "scope": "personal"}]
        with mock.patch.object(newspages, "h_firs", return_value={"items": rows}):
            self.assertEqual({s["title"] for s in A._news("XYZ.US", "US")}, {"Public row", "Personal row"})
            with ai_exposure.model_call(allow_personal=False):
                self.assertEqual([s["title"] for s in A._news("XYZ.US", "US")], ["Public row"])

class PartialCache(unittest.TestCase):
    def _age_record(self, key: str, seconds: float):
        rec = json.loads(store.kv_get(key))
        rec["epoch"] -= seconds
        rec["ingested_at"] = (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat(timespec="seconds")
        store.kv_set(key, json.dumps(rec))

    def test_a_summary_with_failed_parts_is_rebuilt_sooner(self):
        calls = []

        def fake(t, deps=None, deadline=None):
            calls.append(t)
            return {"ticker": t, "errors": [{"part": "news"}] if len(calls) == 1 else []}
        with mock.patch.object(A, "build", side_effect=fake):
            self.assertTrue(A.cached("PARTL3")["errors"])
            self.assertEqual(len(calls), 1)                      # fresh: served from the cache
            A.cached("PARTL3")
            self.assertEqual(len(calls), 1)
            self._age_record("aiod:v1:PARTL3", A.PARTIAL_TTL + 5)
            self.assertEqual(A.cached("PARTL3")["errors"], [])   # partial and older than PARTIAL_TTL: rebuilt
            self.assertEqual(len(calls), 2)
            self._age_record("aiod:v1:PARTL3", A.PARTIAL_TTL + 5)
            A.cached("PARTL3")                                   # complete: kept for the full TTL
            self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
