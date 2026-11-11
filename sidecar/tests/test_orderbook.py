"""DOM / TAS (orderbook.py) and the Hyperliquid l2Book / recentTrades client: parsing, ladder figures (spread, totals,
bars, imbalance), the rolling tape (merge, gap flag), symbol resolution, the in-memory cache with its stale fallback,
and the deterministic DEMO3 fixtures. No network: post_json and the market lists are mocked (the shapes match one live
call each on 2026-11-11)."""

from _isolation import TMP as _TMP  # noqa: F401

import time
import unittest
from unittest import mock

from personalbb_worker import ai_exposure, app, config, orderbook as ob
from personalbb_worker.net import SourceError
from personalbb_worker.sources import hyperliquid as hl

BOOK = {"coin": "xyz:NVDA", "time": 1794431402448, "levels": [
    [{"px": "174.29", "sz": "459.584", "n": 4}, {"px": "174.3", "sz": "81.361", "n": 3}, {"px": "174.28", "sz": "19.431", "n": 3},
     {"px": "x", "sz": "1", "n": 1}, "junk"],
    [{"px": "174.31", "sz": "10", "n": 1}, {"px": "174.32", "sz": "919.168", "n": 9}, {"px": "174.33", "sz": "-1", "n": 1}]]}
TRADES = [{"coin": "BTC", "side": "B", "px": "74620.0", "sz": "0.00046", "time": 1794431399988, "hash": "0xh1", "tid": 11, "users": ["0xa", "0xb"]},
          {"coin": "BTC", "side": "A", "px": "74612.0", "sz": "0.00884", "time": 1794431399319, "hash": "0xh2", "tid": 12, "users": ["0xc", "0xd"]},
          {"coin": "BTC", "side": "X", "px": "1", "sz": "1", "time": 1, "tid": 13},
          {"coin": "BTC", "side": "B", "px": "1", "sz": "0", "time": 1, "tid": 14}, None]


def _tr(t, tid, side="buy", px=10.0, sz=1.0):
    return {"time": t, "px": px, "sz": sz, "side": side, "tid": tid}


def _markets(dex):
    rows = {"": [{"coin": "BTC", "dex": "", "symbol": "BTC", "delisted": False, "vol_usd": 9e9}],
            "xyz": [{"coin": "xyz:NVDA", "dex": "xyz", "symbol": "NVDA", "delisted": False, "vol_usd": 8e7},
                    {"coin": "xyz:OLD", "dex": "xyz", "symbol": "OLD", "delisted": True, "vol_usd": 0}],
            "flx": [{"coin": "flx:NVDA", "dex": "flx", "symbol": "NVDA", "delisted": False, "vol_usd": 1e6}]}[dex]
    return {"rows": rows, "ingested_at": "t", "stale": False, "age": 0, "error": None}


def _all():
    return [r for d in ("", "xyz", "flx") for r in _markets(d)["rows"]], {}, {}


class Base(unittest.TestCase):
    def setUp(self):
        ob._reset()
        hl._reset_live()
        hl._reset_budget()
        p = [mock.patch.object(config, "MODE", "live"), mock.patch.object(hl, "perp_dexs", return_value=["", "xyz", "flx"]),
             mock.patch.object(hl, "markets", side_effect=_markets), mock.patch.object(hl, "all_markets", side_effect=_all),
             mock.patch.object(hl, "candle_cap", return_value=hl.BUDGET)]
        for x in p:
            x.start()
            self.addCleanup(x.stop)


class ParseTest(unittest.TestCase):
    def test_parse_book_orders_sides_and_skips_bad_levels(self):
        b = hl.parse_book(BOOK, "xyz:NVDA")
        self.assertEqual(b["time"], 1794431402448)
        self.assertEqual([x["px"] for x in b["bids"]], [174.3, 174.29, 174.28])  # best (highest) first
        self.assertEqual([x["px"] for x in b["asks"]], [174.31, 174.32])        # negative size dropped
        self.assertEqual(b["bids"][0], {"px": 174.3, "sz": 81.361, "n": 3})

    def test_parse_book_null_is_an_unknown_coin_and_junk_is_a_source_error(self):
        with self.assertRaises(LookupError):
            hl.parse_book(None, "NOPE")
        with self.assertRaises(SourceError):
            hl.parse_book({"levels": [[]]}, "BTC")

    def test_parse_trades_maps_the_aggressor_and_drops_wallets(self):
        tr = hl.parse_trades(TRADES, "BTC")
        self.assertEqual([(x["side"], x["px"], x["tid"]) for x in tr], [("buy", 74620.0, 11), ("sell", 74612.0, 12)])
        self.assertEqual(set(tr[0]), {"time", "px", "sz", "side", "tid"})  # no users, no hash
        with self.assertRaises(LookupError):
            hl.parse_trades(None, "NOPE")


class BookViewTest(unittest.TestCase):
    def test_spread_totals_bars_and_imbalance(self):
        v = ob.book_view(hl.parse_book(BOOK))
        self.assertEqual((v["best_bid"], v["best_ask"]), (174.3, 174.31))
        self.assertAlmostEqual(v["spread"], 0.01)
        self.assertAlmostEqual(v["spread_bps"], 0.01 / 174.305 * 1e4)
        self.assertAlmostEqual(v["bid_total"], 81.361 + 459.584 + 19.431)
        self.assertAlmostEqual(v["ask_total"], 929.168)
        self.assertEqual(v["max_size"], 919.168)
        self.assertAlmostEqual(v["asks"][1]["pct"], 100.0)              # the wall is the full bar
        self.assertAlmostEqual(v["bids"][1]["pct"], 459.584 / 919.168 * 100)
        self.assertAlmostEqual(v["bids"][2]["cum"], v["bid_total"])
        self.assertAlmostEqual(v["imbalance"], (v["bid_total"] - v["ask_total"]) / (v["bid_total"] + v["ask_total"]))
        self.assertEqual((v["px_decimals"], v["sz_decimals"]), (2, 3))
        self.assertFalse(v["crossed"])

    def test_depth_cut_and_empty_book(self):
        v = ob.book_view(hl.parse_book(BOOK), depth=1)
        self.assertEqual((len(v["bids"]), len(v["asks"])), (1, 1))
        self.assertAlmostEqual(v["max_size"], 81.361)
        e = ob.book_view({"bids": [], "asks": []})
        self.assertIsNone(e["spread"])
        self.assertIsNone(e["imbalance"])
        self.assertEqual(e["max_size"], 0)

    def test_decimals(self):
        self.assertEqual(ob.decimals([74619.0, 74618.0]), 0)
        self.assertEqual(ob.decimals([196.7, 196.75]), 2)
        self.assertEqual(ob.decimals([]), 0)


class TapeTest(unittest.TestCase):
    def test_merge_dedupes_and_keeps_newest_first(self):
        tape = ob.merge([], [_tr(3, 3), _tr(2, 2), _tr(1, 1)])
        self.assertEqual([x["tid"] for x in tape], [3, 2, 1])
        self.assertNotIn("gap_before", tape[-1])  # the first batch starts the tape: nothing to be missing from
        tape = ob.merge(tape, [_tr(5, 5), _tr(4, 4), _tr(3, 3)])
        self.assertEqual([x["tid"] for x in tape], [5, 4, 3, 2, 1])
        self.assertIs(ob.merge(tape, [_tr(5, 5)]), tape)  # nothing new: same tape

    def test_a_full_batch_without_overlap_flags_a_gap(self):
        tape = ob.merge([], [_tr(1, 1)])
        batch = [_tr(100 - i, 100 - i) for i in range(ob.FULL_PAGE)]
        tape = ob.merge(tape, batch)
        self.assertTrue(tape[ob.FULL_PAGE - 1]["gap_before"])
        self.assertEqual(sum(1 for x in tape if x.get("gap_before")), 1)
        self.assertNotIn("gap_before", batch[-1])  # the caller's batch is not modified

    def test_tape_is_capped(self):
        tape = []
        for k in range(ob.TAPE_MAX // 5 + 10):
            tape = ob.merge(tape, [_tr(k * 10 + i, k * 10 + i) for i in range(5, 0, -1)])
        self.assertEqual(len(tape), ob.TAPE_MAX)
        self.assertEqual(tape[0]["time"], max(x["time"] for x in tape))

    def test_tape_view_counts_sides(self):
        v = ob.tape_view([_tr(3, 3, "buy", 10.5, 2), _tr(2, 2, "sell", 10.25, 3), _tr(1, 1, "buy", 10.0, 1)], 2, "Hyperliquid")
        self.assertEqual((v["last"], v["last_side"], v["shown"]), (10.5, "buy", 2))
        self.assertEqual((v["buy_size"], v["sell_size"], v["buys"], v["sells"]), (2, 3, 1, 1))
        self.assertEqual(v["trades"][0]["venue"], "Hyperliquid")
        self.assertEqual(v["px_decimals"], 2)


class ResolveTest(Base):
    def test_forms(self):
        self.assertEqual(ob.resolve("HL-BTC.PERP")["coin"], "BTC")
        self.assertEqual(ob.resolve("btc")["coin"], "BTC")
        self.assertEqual(ob.resolve("BTC-USD.CRYPTO")["coin"], "BTC")
        self.assertEqual(ob.resolve("BTC-USD")["coin"], "BTC")
        self.assertEqual(ob.resolve("XYZ-NVDA.PERP")["coin"], "xyz:NVDA")
        self.assertEqual(ob.resolve("FLX-NVDA.PERP")["coin"], "flx:NVDA")
        self.assertEqual(ob.resolve("NVDA.PERP")["coin"], "xyz:NVDA")  # not on the main DEX: the most traded listing

    def test_refusals(self):
        for s in ("PM-ANT.PERP", "XYZ-OLD.PERP", "PETR4", "HL-NVDA.PERP"):
            with self.subTest(s=s), self.assertRaises(LookupError):
                ob.resolve(s)
        with self.assertRaises(ValueError):
            ob.resolve(" ")

    def test_fixtures_mode_serves_only_the_demo(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            with self.assertRaises(LookupError) as cm:
                ob.dom("HL-BTC.PERP")
            self.assertIn("DEMO3", str(cm.exception))
            self.assertTrue(ob.dom("DEMO3")["fixture"])


class LiveTest(Base):
    def test_dom_requests_l2book_once_per_ttl_and_labels_the_venue(self):
        with mock.patch.object(hl, "post_json", return_value=BOOK) as post:
            d = ob.dom("XYZ-NVDA.PERP")
            ob.dom("XYZ-NVDA.PERP")
        self.assertEqual(post.call_count, 1)
        self.assertEqual(post.call_args[0][1], {"type": "l2Book", "coin": "xyz:NVDA"})
        self.assertEqual((d["venue"], d["dex"], d["coin"], d["fixture"], d["stale"]), ("Hyperliquid", "xyz", "xyz:NVDA", False, False))
        self.assertTrue(d["hip3"])
        self.assertEqual(d["perp_id"], "XYZ-NVDA.PERP")
        self.assertEqual(hl.spent(), hl.W_BOOK)

    def test_grouping_is_its_own_request(self):
        with mock.patch.object(hl, "post_json", return_value=BOOK) as post:
            ob.dom("BTC", sig=3)
        self.assertEqual(post.call_args[0][1], {"type": "l2Book", "coin": "BTC", "nSigFigs": 3})
        with self.assertRaises(ValueError):
            ob.dom("BTC", sig=7)

    def test_failed_refresh_serves_the_copy_in_memory_flagged_stale(self):
        with mock.patch.object(hl, "post_json", return_value=BOOK):
            ob.dom("BTC")
        with mock.patch.object(hl, "post_json", side_effect=SourceError("Hyperliquid", "HTTP 500")), \
                mock.patch.object(hl.time, "time", return_value=time.time() + 5):
            d = ob.dom("BTC")
        self.assertTrue(d["stale"])
        self.assertIn("500", d["error"])
        hl._reset_live()
        with mock.patch.object(hl, "post_json", side_effect=SourceError("Hyperliquid", "HTTP 500")), self.assertRaises(SourceError):
            ob.dom("BTC")

    def test_spent_budget_refuses_without_a_copy(self):
        with mock.patch.object(hl, "candle_cap", return_value=0), mock.patch.object(hl, "post_json") as post, \
                self.assertRaises(hl.Busy):
            ob.dom("BTC")
        post.assert_not_called()

    def test_tas_builds_a_rolling_tape(self):
        with mock.patch.object(hl, "post_json", return_value=TRADES):
            d = ob.tas("HL-BTC.PERP")
        self.assertEqual((d["prints"], d["last"], d["last_side"]), (2, 74620.0, "buy"))
        self.assertEqual(d["trades"][1]["side"], "sell")
        self.assertNotIn("users", d["trades"][0])
        later = [{**TRADES[0], "tid": 21, "time": TRADES[0]["time"] + 500, "px": "74625.0"}] + TRADES[:2]
        hl._reset_live()
        with mock.patch.object(hl, "post_json", return_value=later):
            d = ob.tas("BTC")  # same coin, another spelling: same tape
        self.assertEqual(d["prints"], 3)
        self.assertEqual(d["last"], 74625.0)
        self.assertEqual(ob.tas("BTC", limit=1)["shown"], 1)


class FixtureTest(unittest.TestCase):
    def test_book_is_deterministic_per_second_and_well_formed(self):
        a, b = ob.fixture_book(1_800_000_000, 24.5), ob.fixture_book(1_800_000_000, 24.5)
        self.assertEqual(a, b)
        self.assertNotEqual(a, ob.fixture_book(1_800_000_001, 24.5))
        v = ob.book_view(a)
        self.assertEqual((len(v["bids"]), len(v["asks"])), (ob.DEPTH_MAX, ob.DEPTH_MAX))
        self.assertAlmostEqual(v["spread"], 0.01)
        self.assertTrue(all(x["px"] > y["px"] for x, y in zip(v["bids"], v["bids"][1:])))
        self.assertTrue(all(x["px"] < y["px"] for x, y in zip(v["asks"], v["asks"][1:])))
        self.assertAlmostEqual(max(x["pct"] for x in v["bids"] + v["asks"]), 100.0)

    def test_book_changes_gradually(self):
        s = next(x for x in range(1_800_000_000, 1_800_000_100) if ob._fix_bid(x, 24.5) == ob._fix_bid(x + 1, 24.5))
        a, b = ob.fixture_book(s, 24.5), ob.fixture_book(s + 1, 24.5)
        same = sum(x == y for x, y in zip(a["bids"] + a["asks"], b["bids"] + b["asks"]))
        self.assertGreater(same, ob.DEPTH_MAX)  # most levels keep their size from one second to the next
        c = ob.fixture_book(s + 6, 24.5)  # every level's period is at most 7 s: within 6 s some sizes have moved
        sizes = lambda bk: {(x["px"], k): x["sz"] for k in ("bids", "asks") for x in bk[k]}
        sa, sc = sizes(a), sizes(c)
        self.assertTrue(any(sa[k] != sc[k] for k in sa.keys() & sc.keys()))

    def test_tape_is_deterministic_newest_first_and_on_the_book(self):
        t = ob.fixture_trades(1_800_000_000, 50, 24.5)
        self.assertEqual(t, ob.fixture_trades(1_800_000_000, 50, 24.5))
        self.assertEqual(len(t), 50)
        self.assertTrue(all(x["time"] >= y["time"] for x, y in zip(t, t[1:])))
        self.assertEqual({x["side"] for x in t}, {"buy", "sell"})
        self.assertTrue(all(x["time"] <= 1_800_000_000_999 for x in t))
        # each print sits on the touch of its second's book: buys at the ask, sells at the bid
        x = t[0]
        bid = ob._fix_bid(x["time"] // 1000, 24.5)
        self.assertAlmostEqual(x["px"], round(bid + ob.FIX_TICK, 2) if x["side"] == "buy" else bid)

    def test_demo_routes_are_labelled_fixture(self):
        d = ob.h_dom({"depth": "5"}, "demo3")
        self.assertEqual((d["symbol"], d["venue"], d["fixture"], len(d["bids"])), ("DEMO3", "FIXTURE", True, 5))
        self.assertTrue(d["source"].startswith("FIXTURE"))
        t = ob.h_tas({"limit": "30"}, "DEMO3")
        self.assertEqual((t["fixture"], t["shown"], t["trades"][0]["venue"]), (True, 30, "FIXTURE"))
        with self.assertRaises(ValueError):
            ob.h_tas({"limit": "x"}, "DEMO3")


class RegistryTest(unittest.TestCase):
    def test_routes_are_registered_and_public(self):
        pats = {p for p, _ in ob.ROUTES_GET}
        self.assertIn("orderbook", app.ROUTE_MODULES)
        for p in pats:
            self.assertEqual(ai_exposure.route_class(p), ai_exposure.PUBLIC)
        self.assertIsNotNone(app._match("GET", app.ROUTES_GET, "/api/dom/HL-BTC.PERP"))
        self.assertIsNotNone(app._match("GET", app.ROUTES_GET, "/api/tas/XYZ-NVDA.PERP"))


if __name__ == "__main__":
    unittest.main()
