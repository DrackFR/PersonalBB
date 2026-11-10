"""PRED: Kalshi and Polymarket prediction markets — parsing into the unified model, ladder distributions, the FOMC /
Copom / CPI odds and the routes (no network: get_json is mocked with trimmed payloads recorded from one live call of
each endpoint on 2026-11-09)."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
from unittest import mock

from personalbb_worker import predmkt as P
from personalbb_worker import store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import kalshi as ks
from personalbb_worker.sources import polymarket_gamma as pg


def kmkt(ticker, sub, bid, ask, last, prev="0.5000", strike="custom", floor=None, vol="100.00", vol24="10.00", status="active",
         close="2026-12-09T18:59:00Z"):
    return {"ticker": ticker, "yes_sub_title": sub, "title": f"{sub}?", "status": status, "strike_type": strike, "floor_strike": floor,
            "yes_bid_dollars": bid, "yes_ask_dollars": ask, "last_price_dollars": last, "previous_price_dollars": prev,
            "volume_fp": vol, "volume_24h_fp": vol24, "open_interest_fp": "50.00", "close_time": close,
            "rules_primary": f"If {sub}, resolves Yes.", "rules_secondary": "Expires after the statement."}


K_DECISION = {"events": [
    {"event_ticker": "KXFEDDECISION-26DEC", "series_ticker": "KXFEDDECISION", "title": "Fed decision in Dec 2026?",
     "sub_title": "On Dec 9, 2026", "category": "Economics", "mutually_exclusive": True,
     "settlement_sources": [{"name": "Federal Reserve", "url": "https://www.federalreserve.gov"}],
     "markets": [kmkt("KXFEDDECISION-26DEC-C26", "Cut >25bps", "0.0000", "0.0100", "0.0100"),
                 kmkt("KXFEDDECISION-26DEC-C25", "Cut 25bps", "0.0000", "0.0200", "0.0100"),
                 kmkt("KXFEDDECISION-26DEC-H0", "Fed maintains rate", "0.1800", "0.2000", "0.1800", prev="0.2200"),
                 kmkt("KXFEDDECISION-26DEC-H25", "Hike 25bps", "0.8000", "0.8100", "0.8100", prev="0.7700", vol24="5000.00"),
                 kmkt("KXFEDDECISION-26DEC-H26", "Hike >25bps", "0.0100", "0.0200", "0.0100"),
                 kmkt("KXFEDDECISION-26DEC-X", "Settled", "0.0000", "0.0000", "0.0000", status="settled")]}],
    "cursor": ""}
K_LADDER = {"events": [
    {"event_ticker": "KXFED-26DEC", "series_ticker": "KXFED", "title": "Fed funds rate after Dec 2026 meeting?",
     "sub_title": "On Dec 9, 2026", "category": "Economics", "mutually_exclusive": False, "strike_date": "2026-12-09T19:00:00Z",
     "markets": [kmkt("KXFED-26DEC-T3.75", "Above 3.75%", "0.9800", "1.0000", "0.9800", strike="greater", floor=3.75),
                 kmkt("KXFED-26DEC-T4.00", "Above 4.00%", "0.7900", "0.8000", "0.7900", strike="greater", floor=4),
                 kmkt("KXFED-26DEC-T4.25", "Above 4.25%", "0.0100", "0.0200", "0.0100", strike="greater", floor=4.25),
                 # a stale quote above the previous strike: the distribution must stay non-negative
                 kmkt("KXFED-26DEC-T4.50", "Above 4.50%", "0.0000", "0.4000", "0.0300", strike="greater", floor=4.5)]}]}
K_BRAZIL = {"events": [
    {"event_ticker": "KXCBDECISIONBRAZIL-26DEC09", "series_ticker": "KXCBDECISIONBRAZIL", "title": "Central Bank of Brazil rate decision in December",
     "sub_title": "Dec 9, 2026 meeting", "category": "Economics", "mutually_exclusive": True,
     "markets": [kmkt("KXCBDECISIONBRAZIL-26DEC09-C25P", "Cut more than 25bps", "0.0100", "0.0400", "0.0600", close="2026-12-09T21:29:00Z"),
                 kmkt("KXCBDECISIONBRAZIL-26DEC09-C25", "Cut 1-25bps", "0.0500", "0.1000", "0.1100", close="2026-12-09T21:29:00Z"),
                 kmkt("KXCBDECISIONBRAZIL-26DEC09-HOLD", "Maintain current rate", "0.8600", "0.9200", "0.9000", close="2026-12-09T21:29:00Z")]}]}
K_CANDLES = {"candlesticks": [
    {"end_period_ts": 1793656800, "price": {"close_dollars": "0.7300", "previous_dollars": "0.7300"},
     "yes_bid": {"close_dollars": "0.7200"}, "yes_ask": {"close_dollars": "0.7300"}, "volume_fp": "75.68"},
    {"end_period_ts": 1793703600, "price": {"previous_dollars": "0.7100"}, "yes_bid": {"close_dollars": "0.7100"},
     "yes_ask": {"close_dollars": "0.7200"}, "volume_fp": "0.00"},
    {"end_period_ts": 1793660400, "price": {}, "yes_bid": {}, "yes_ask": {}}]}
K_BOOK = {"orderbook_fp": {"yes_dollars": [["0.7900", "61712.28"], ["0.8000", "348.00"], ["0.7100", "1014.70"]],
                           "no_dollars": [["0.1800", "53525.00"], ["0.1900", "24853.99"], ["0.1000", "0"]]}}
K_SERIES = {"series": [{"ticker": "KXBRAZILINF", "title": "Brazil inflation", "category": "Economics", "frequency": "monthly"},
                       {"ticker": "BRAZILX", "title": "Brazil bans X", "category": "Politics", "frequency": "one_off"},
                       {"ticker": "KXCPI", "title": "CPI", "category": "Economics", "frequency": "monthly"}]}
K_BRINF = {"events": [{"event_ticker": "KXBRAZILINF-26OCT", "series_ticker": "KXBRAZILINF", "title": "Brazil inflation rate in October",
                       "category": "Economics", "mutually_exclusive": False,
                       "markets": [kmkt("KXBRAZILINF-26OCT-T4.80", "Above 4.80%", "0.3600", "0.4100", "0.3800", strike="greater", floor=4.8)]}]}


def pmkt(mid, title, prices, tokens=("111", "222"), closed=False, outcomes='["Yes", "No"]', bid=None, ask=None, chg=None):
    return {"id": mid, "question": f"Will {title}?", "groupItemTitle": title, "outcomes": outcomes, "outcomePrices": prices,
            "clobTokenIds": json.dumps(list(tokens)), "bestBid": bid, "bestAsk": ask, "lastTradePrice": bid,
            "oneDayPriceChange": chg, "volumeNum": 1000.0, "volume24hr": 100.0, "liquidityNum": 50.0,
            "endDate": "2026-12-09T23:59:00Z", "active": True, "closed": closed,
            "description": "The FED interest rates are defined by the upper bound."}


P_FED = {"id": "770450", "slug": "fed-decision-in-december", "title": "Fed Decision in December?", "negRisk": True,
         "description": "The FED interest rates are defined by the upper bound.", "endDate": "2026-12-10T04:59:00Z",
         "volume": 17580146.0, "volume24hr": 881068.98, "liquidity": 2533162.75, "openInterest": 2085681.6, "restricted": True,
         "tags": [{"slug": "fed", "label": "Fed"}, {"slug": "fed-rates", "label": "Fed Rates"}],
         "markets": [pmkt("1", "50+ bps decrease", '["0.0045", "0.9955"]', ("301", "901")),
                     pmkt("2", "25 bps decrease", '["0.0065", "0.9935"]', ("302", "902")),
                     pmkt("3", "No change", '["0.185", "0.815"]', ("303", "903"), bid=0.18, ask=0.19, chg=-0.03),
                     pmkt("4", "25 bps increase", '["0.805", "0.195"]', ("444", "904"), bid=0.8, ask=0.81, chg=0.04),
                     pmkt("5", "50+ bps increase", '["0.0055", "0.9945"]', ("305", "905")),
                     pmkt("6", "Old bucket", '["0.5", "0.5"]', closed=True)]}
P_HIKE = {"id": "1034268", "slug": "another-fed-rate-hike-in-2026", "title": "Another Fed rate hike in 2026?", "negRisk": False,
          "volume": 5e6, "volume24hr": 101859.0, "liquidity": 1e5, "tags": [{"slug": "fed-rates", "label": "Fed Rates"}],
          "markets": [pmkt("10", "Another hike", '["0.815", "0.185"]', ("555", "955"), bid=0.81, ask=0.82, chg=0.06)]}
P_GAME = {"id": "9", "slug": "bills-vs-vikings", "title": "Bills vs. Vikings", "negRisk": False, "volume24hr": 5.0,
          "tags": [{"slug": "sports", "label": "Sports"}],
          "markets": [pmkt("90", "Bills vs. Vikings", '["0.5", "0.5"]', ("777", "888"), outcomes='["Bills", "Vikings"]')]}
P_COPOM = {"id": "1045439", "slug": "bank-of-brazil-decision-in-december", "title": "Bank of Brazil decision in December?", "negRisk": True,
           "volume24hr": 3978.0, "tags": [{"slug": "brazil", "label": "Brazil"}],
           "description": "Banco Central do Brasil Selic decision.",
           "markets": [pmkt("20", "No Change", '["0.885", "0.115"]', ("701", "71")), pmkt("21", "25 bps decrease", '["0.0715", "0.9285"]', ("702", "72"))]}
P_CPI = {"id": "7", "slug": "october-inflation-us-annual", "title": "October Inflation US - Annual", "negRisk": True, "volume24hr": 9046.0,
         "tags": [{"slug": "inflation", "label": "Inflation"}],
         "markets": [pmkt("70", "3.7%", '["0.55", "0.45"]', ("771", "1")), pmkt("71", "3.8%", '["0.40", "0.60"]', ("772", "2"))]}
P_HIST = {"history": [{"t": 1793656822, "p": 0.0035}, {"t": 1793660422, "p": 0.004}, {"t": 1, "p": None}]}
P_BOOK = {"market": "0xb9", "asset_id": "444", "bids": [{"price": "0.001", "size": "2780437.3"}, {"price": "0.004", "size": "89926.16"}],
          "asks": [{"price": "0.999", "size": "21017940.49"}, {"price": "0.005", "size": "1200"}, {"price": "0.006", "size": "0"}]}


def fake_get(url, source, timeout=30, headers=None):
    if url.startswith(ks.BASE):
        if "/candlesticks" in url:
            return K_CANDLES
        if "/orderbook" in url:
            return K_BOOK
        if url.startswith(f"{ks.BASE}/series?") or url == f"{ks.BASE}/series":
            return K_SERIES
        if "/events/KXFEDDECISION-26DEC" in url:
            e = K_DECISION["events"][0]
            return {"event": {k: v for k, v in e.items() if k != "markets"}, "markets": e["markets"]}
        if "series_ticker=KXFEDDECISION" in url:
            return K_DECISION
        if "series_ticker=KXFED&" in url:
            return K_LADDER
        if "series_ticker=KXCBDECISIONBRAZIL" in url:
            return K_BRAZIL
        if "series_ticker=KXCPIYOY&" in url:
            return K_LADDER                                          # any strike ladder will do
        if "series_ticker=KXBRAZILINF" in url:
            return K_BRINF
        if "/events?" in url:
            return {"events": [], "cursor": ""}
    if url.startswith(pg.GAMMA):
        if "/public-search?" in url:
            return {"events": [P_COPOM, P_GAME, P_FED], "pagination": {"hasMore": False}}
        if "/events/770450" in url:
            return P_FED
        if "tag_slug=fed-rates" in url:
            return [P_FED, P_HIKE]
        if "tag_slug=inflation" in url:
            return [P_CPI, {**P_CPI, "id": "8", "title": "Japan Core CPI YoY in 2026"}]
        if "tag_slug=brazil" in url:
            return [P_COPOM]
        if "/events?" in url:
            return [P_FED, P_GAME, P_HIKE]
    if url.startswith(pg.CLOB):
        if "/prices-history?" in url:
            return P_HIST
        if "/book?" in url:
            return P_BOOK
    raise AssertionError(url)


def _clear():
    conn = store.db()
    conn.execute("DELETE FROM kv WHERE k LIKE 'pred:%'")
    conn.commit()


class Base(unittest.TestCase):
    def setUp(self):
        _clear()
        self.calls = []

        def rec(url, *a, **k):
            self.calls.append(url)
            return fake_get(url, *a, **k)
        self.p = [mock.patch.object(ks, "get_json", side_effect=rec), mock.patch.object(pg, "get_json", side_effect=rec)]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()
        _clear()


class KalshiParseTest(Base):
    def test_event_unified(self):
        r = ks.event(K_DECISION["events"][0])
        self.assertEqual(r["venue"], "kalshi")
        self.assertEqual(r["kind"], "exclusive")
        self.assertEqual(len(r["outcomes"]), 5)                      # the settled market is dropped
        h25 = next(o for o in r["outcomes"] if o["id"].endswith("H25"))
        self.assertAlmostEqual(h25["price"], 0.805)                  # bid/ask midpoint (spread ≤ 10 c)
        self.assertAlmostEqual(h25["change24"], 0.04)                # last − last a day ago
        self.assertIn("resolves Yes", h25["rules"])
        self.assertEqual(r["url"], "https://kalshi.com/markets/kxfeddecision")
        self.assertEqual(r["volume_unit"], "contracts")
        self.assertAlmostEqual(r["volume24"], 5040.0)

    def test_price_rule(self):
        self.assertAlmostEqual(ks._price(0.10, 0.40, 0.30), 0.30)    # wide spread → last trade
        self.assertAlmostEqual(ks._price(0.10, 0.12, 0.30), 0.11)
        self.assertAlmostEqual(ks._price(None, None, 0.2), 0.2)
        self.assertIsNone(ks._price(None, None, None))
        o = ks.market(kmkt("X", "x", "0.0000", "0.0000", "0.0000"))
        self.assertIsNone(o["ask"])

    def test_ladder_kind(self):
        self.assertEqual(ks.event(K_LADDER["events"][0])["kind"], "ladder")

    def test_book_from_no_bids(self):
        ob, _, _ = ks.book("KXFEDDECISION-26DEC-H25")
        self.assertEqual(ob["bids"][0], [0.8, 348.0])                # best bid first
        self.assertEqual(ob["asks"][0], [0.81, 24853.99])            # 1 − best NO bid
        self.assertEqual(len(ob["asks"]), 2)                         # zero size dropped

    def test_history_falls_back_to_mid(self):
        pts, _, _ = ks.history("KXFEDDECISION", "KXFEDDECISION-26DEC-H25", "1W")
        self.assertEqual(pts, [[1793656800, 0.73], [1793703600, 0.715]])
        self.assertIn("period_interval=60", self.calls[-1])


class PolymarketParseTest(Base):
    def test_exclusive_event(self):
        r = pg.event(P_FED)
        self.assertEqual(r["kind"], "exclusive")
        self.assertEqual(len(r["outcomes"]), 5)                      # closed market dropped
        o = next(o for o in r["outcomes"] if o["name"] == "25 bps increase")
        self.assertEqual((o["price"], o["bid"], o["ask"], o["token"], o["change24"]), (0.805, 0.8, 0.81, "444", 0.04))
        self.assertIsNone(o["rules"])                                # same text as the event's
        self.assertEqual(r["url"], "https://polymarket.com/event/fed-decision-in-december")
        self.assertTrue(r["restricted"])
        self.assertEqual(r["category"], "Fed")

    def test_binary_and_named(self):
        b = pg.event(P_HIKE)
        self.assertEqual((b["kind"], b["outcomes"][0]["name"], b["outcomes"][0]["price"]), ("binary", "Yes", 0.815))
        g = pg.event(P_GAME)
        self.assertEqual(g["kind"], "exclusive")
        self.assertEqual([o["name"] for o in g["outcomes"]], ["Bills", "Vikings"])
        self.assertEqual(g["outcomes"][1]["token"], "888")

    def test_bad_lists(self):
        self.assertEqual(pg._jl("not json"), [])
        self.assertEqual(pg._jl(None), [])
        self.assertEqual(pg.event({"id": 1, "markets": [{"outcomePrices": "x"}]})["outcomes"], [])

    def test_book_and_history(self):
        ob, _, _ = pg.book("444")
        self.assertEqual(ob["bids"][0], [0.004, 89926.16])
        self.assertEqual(ob["asks"], [[0.005, 1200.0], [0.999, 21017940.49]])
        pts, _, _ = pg.history("444", "1W")
        self.assertEqual(pts, [[1793656822, 0.0035], [1793660422, 0.004]])
        self.assertIn("interval=1w", self.calls[-1])


class ModelTest(unittest.TestCase):
    def test_ladder_distribution(self):
        outs = ks.event(K_LADDER["events"][0])["outcomes"]
        d = P.ladder_distribution(outs)
        ps = {b["label"]: b["p"] for b in d["buckets"]}
        self.assertAlmostEqual(sum(ps.values()), 1.0, places=3)
        self.assertTrue(all(p >= 0 for p in ps.values()))
        self.assertEqual(d["median"], "4–4.25")
        self.assertEqual(d["mode"], "4–4.25")
        self.assertTrue(4.0 < d["mean"] < 4.25)
        self.assertIsNone(P.ladder_distribution(outs[:1]))

    def test_decision_keys(self):
        cases = {"Cut >25bps": "cut50", "Cut 25bps": "cut25", "Fed maintains rate": "hold", "Hike 25bps": "hike25",
                 "Hike >25bps": "hike50", "50+ bps decrease": "cut50", "25 bps decrease": "cut25", "No change": "hold",
                 "No Change": "hold", "25 bps increase": "hike25", "50+ bps increase": "hike50", "Cut more than 25bps": "cut50",
                 "Cut 1-25bps": "cut25", "Maintain current rate": "hold", "Hike more than 25bps": "hike50", "Other": None}
        for name, key in cases.items():
            self.assertEqual(P.decision_key(name), key, name)

    def test_lead(self):
        self.assertEqual(P.lead(ks.event(K_DECISION["events"][0]))["name"], "Hike 25bps")
        self.assertEqual(P.lead(ks.event(K_LADDER["events"][0]))["name"], "Above 4.00%")   # nearest 50%
        self.assertIsNone(P.lead({"outcomes": []}))

    def test_terms(self):
        self.assertEqual(P._terms("Inflação Brasil"), [["inflacao", "inflation"], ["brasil", "brazil"]])
        self.assertEqual(P._english("inflação brasil"), "inflation brazil")


class RoutesTest(Base):
    def test_markets_fed(self):
        r = P.h_markets({"cat": "fed"})
        ids = [x["id"] for x in r["rows"]]
        self.assertIn("KXFEDDECISION-26DEC", ids)
        self.assertIn("770450", ids)
        self.assertEqual(ids[0], "770450")                           # by 24 h volume
        k = next(x for x in r["rows"] if x["id"] == "KXFEDDECISION-26DEC")
        self.assertEqual((k["lead"], k["prob"], k["n_outcomes"]), ("Hike 25bps", 0.805, 5))
        self.assertNotIn("outcomes", k)
        self.assertEqual(r["errors"], {})
        self.assertIn("FED", r["categories"])

    def test_markets_venue_and_aliases(self):
        r = P.h_markets({"cat": "BR", "venue": "kalshi"})
        self.assertEqual(r["category"], "BRASIL")
        self.assertTrue(all(x["venue"] == "kalshi" for x in r["rows"]))
        self.assertFalse(any(u.startswith(pg.GAMMA) for u in self.calls))
        with self.assertRaises(ValueError):
            P.h_markets({"cat": "NOPE"})
        with self.assertRaises(ValueError):
            P.h_markets({"venue": "betfair"})

    def test_search(self):
        r = P.h_markets({"q": "inflação brasil"})
        ids = [x["id"] for x in r["rows"]]
        self.assertIn("KXBRAZILINF-26OCT", ids)                      # Kalshi via the series catalogue
        self.assertNotIn("9", ids)                                   # Polymarket hits must hold every word
        r = P.h_markets({"q": "selic"})
        self.assertEqual([x["id"] for x in r["rows"]], ["1045439"])  # found through the event's rules text
        self.assertEqual(P.kalshi_search_series("brasil"), ["KXBRAZILINF", "BRAZILX"])   # KX* first

    def test_both_down(self):
        boom = mock.patch.object(ks, "get_json", side_effect=SourceError("Kalshi", "HTTP 503"))
        boom2 = mock.patch.object(pg, "get_json", side_effect=SourceError("Polymarket", "HTTP 503"))
        with boom, boom2, self.assertRaises(SourceError):
            P.h_markets({"cat": "FED"})

    def test_one_down(self):
        with mock.patch.object(pg, "get_json", side_effect=SourceError("Polymarket", "HTTP 503")):
            r = P.h_markets({"cat": "FED"})
        self.assertIn("Polymarket", r["errors"])
        self.assertTrue(r["rows"])

    def test_detail_kalshi(self):
        d = P.h_event({"range": "1W"}, "kalshi", "KXFEDDECISION-26DEC")
        self.assertEqual(d["lead"], "KXFEDDECISION-26DEC-H25")
        self.assertEqual(d["outcomes"][0]["id"], "KXFEDDECISION-26DEC-H25")      # by probability
        self.assertEqual(d["outcomes"][0]["hist_key"], "KXFEDDECISION|KXFEDDECISION-26DEC-H25")
        self.assertEqual(len(d["history"]), 4)
        self.assertEqual(d["book"]["asks"][0], [0.81, 24853.99])
        self.assertIsNone(d["distribution"])
        d = P.h_event({"outcome": "KXFEDDECISION-26DEC-C26"}, "kalshi", "KXFEDDECISION-26DEC")
        self.assertEqual(d["selected"], "KXFEDDECISION-26DEC-C26")
        self.assertEqual(d["history"][0]["id"], "KXFEDDECISION-26DEC-C26")
        with self.assertRaises(ValueError):
            P.h_event({"range": "5Y"}, "kalshi", "KXFEDDECISION-26DEC")

    def test_detail_polymarket(self):
        d = P.h_event({}, "polymarket", "770450")
        self.assertEqual(d["selected"], "4")
        self.assertEqual(d["book"]["bids"][0], [0.004, 89926.16])
        self.assertEqual(d["history"][0]["points"][-1], [1793660422, 0.004])
        self.assertIn("upper bound", d["rules"])

    def test_history_book_routes(self):
        h = P.h_history({"venue": "kalshi", "key": "KXFEDDECISION|KXFEDDECISION-26DEC-H25", "range": "1M"})
        self.assertEqual(len(h["points"]), 2)
        b = P.h_book({"venue": "polymarket", "key": "444"})
        self.assertEqual(b["unit"], "shares")
        for bad in ({"venue": "kalshi", "key": "nopipe"}, {"venue": "polymarket", "key": "abc"}, {"key": "1"}):
            with self.assertRaises(ValueError):
                P.h_history(bad)
        with self.assertRaises(ValueError):
            P.h_book({"venue": "kalshi", "key": "a/b"})

    def test_fomc(self):
        f = P.h_fomc({})
        m = f["meetings"][0]
        self.assertEqual((m["meeting"], m["date"]), ("2026-12", "2026-12-09"))
        self.assertAlmostEqual(m["kalshi"]["probs"]["hike25"], 0.805)
        self.assertAlmostEqual(m["polymarket"]["probs"]["hold"], 0.185)
        self.assertEqual(m["kalshi_rate"]["median"], "4–4.25")
        self.assertAlmostEqual(sum(m["blend"].values()), 1.0, places=3)
        self.assertTrue(10 < m["kalshi"]["exp_bps"] < 25)
        self.assertEqual(len(f["meetings"]), 1)                     # "Another Fed rate hike" is not a meeting

    def test_copom_and_cpi(self):
        c = P.h_copom({})
        m = c["meetings"][0]
        self.assertEqual(m["meeting"], "2026-12")
        self.assertAlmostEqual(m["kalshi"]["probs"]["cut50"], 0.025)
        self.assertAlmostEqual(m["polymarket"]["probs"]["hold"], 0.885)
        c = P.h_cpi({})
        self.assertEqual([x["series"] for x in c["kalshi"]], ["KXCPIYOY"])
        self.assertEqual(c["kalshi"][0]["median"], "4–4.25")
        self.assertEqual([x["question"] for x in c["polymarket"]], ["October Inflation US - Annual"])   # not Japan
        self.assertEqual(c["polymarket"][0]["buckets"][0], {"label": "3.7%", "p": 0.55})

    def test_meeting_key_from_title(self):
        self.assertEqual(P._meeting_key({"question": "Fed Decision in December?", "close_time": "2027-01-01T04:59:00Z"}), "2026-12")
        self.assertEqual(P._meeting_key({"question": "x", "close_time": "2027-01-27T18:59:00Z"}), "2027-01")
        self.assertIsNone(P._meeting_key({"question": "x"}))

    def test_cache(self):
        P.h_markets({"cat": "FED"})
        n = len(self.calls)
        P.h_markets({"cat": "FED"})
        self.assertEqual(len(self.calls), n)                         # served from the kv cache


if __name__ == "__main__":
    unittest.main()
