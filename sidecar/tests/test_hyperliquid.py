"""Hyperliquid info API client: request shapes, parsing, caching, stale fallback and the request-weight budget
(no network: post_json is mocked; the shapes match one live call each on 2026-10-30)."""

from _isolation import TMP as _TMP  # noqa: F401

import time
import unittest
from unittest import mock

from personalbb_worker import store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import hyperliquid as hl

DEXS = [None, {"name": "xyz", "fullName": "XYZ", "deployer": "0x0"}, {"name": "para", "fullName": "Para"}]
META_XYZ = [{"universe": [{"name": "xyz:NVDA", "szDecimals": 3, "maxLeverage": 20},
                          {"name": "xyz:OLD", "isDelisted": True, "maxLeverage": 5},
                          {"name": "xyz:BAD"}]},
            [{"markPx": "209.03", "oraclePx": "209.06", "prevDayPx": "213.45", "funding": "-0.0000034268",
              "openInterest": "354974.224", "dayNtlVlm": "83685143.01", "premium": "-0.0001", "midPx": "209.0"},
             {"markPx": "10", "oraclePx": "10", "prevDayPx": "10", "funding": "0", "openInterest": "0", "dayNtlVlm": "0"},
             {"markPx": None, "oraclePx": "x", "prevDayPx": "nan", "funding": None, "openInterest": None, "dayNtlVlm": None}]]
CANDLES = [{"t": 1793246400000, "T": 1793249999999, "s": "xyz:NVDA", "i": "1h", "o": "213.2", "c": "213.73", "h": "213.8", "l": "213.0", "v": "10", "n": 5},
           {"t": 1793242800000, "T": 1793246399999, "s": "xyz:NVDA", "i": "1h", "o": "213.0", "c": "213.2", "h": "213.3", "l": "212.9", "v": "9", "n": 4},
           {"t": 1793250000000, "c": "0"}, {"t": "x", "c": "1"}, "junk"]


def _clear():
    conn = store.db()
    conn.execute("DELETE FROM kv WHERE k LIKE 'hl:%'")
    conn.commit()
    hl._reset_budget()


class ParseTest(unittest.TestCase):
    def test_parse_dexs(self):
        self.assertEqual(hl.parse_dexs(DEXS), ["", "xyz", "para"])
        self.assertEqual(hl.parse_dexs(None), [""])

    def test_parse_markets(self):
        rows = hl.parse_markets("xyz", META_XYZ)
        nvda, old, bad = rows
        self.assertEqual((nvda["coin"], nvda["symbol"], nvda["dex"]), ("xyz:NVDA", "NVDA", "xyz"))
        self.assertAlmostEqual(nvda["mark"], 209.03)
        self.assertAlmostEqual(nvda["prev"], 213.45)
        self.assertAlmostEqual(nvda["funding_1h"], -0.0000034268)  # Hyperliquid's hourly rate, kept as is
        self.assertAlmostEqual(nvda["oi_usd"], 354974.224 * 209.03)
        self.assertAlmostEqual(nvda["vol_usd"], 83685143.01)
        self.assertTrue(old["delisted"])
        self.assertEqual((bad["mark"], bad["oracle"], bad["prev"], bad["oi_usd"]), (None, None, None, None))  # never 0 or NaN
        with self.assertRaises(SourceError):
            hl.parse_markets("xyz", {"error": "x"})

    def test_parse_candles(self):
        bars = hl.parse_candles(CANDLES)
        self.assertEqual(bars, [[1793242800000, 213.2], [1793246400000, 213.73]])  # sorted, zero/malformed bars dropped
        self.assertEqual(hl.day(1793232000000), "2026-10-29")
        self.assertEqual(hl.candle_weight("1d"), 20 + 7)
        self.assertEqual(hl.candle_weight("1h"), 21)


class ClientTest(unittest.TestCase):
    def setUp(self):
        _clear()

    def test_request_shapes(self):
        with mock.patch.object(hl, "post_json", side_effect=[DEXS, META_XYZ, CANDLES]) as pj:
            self.assertEqual(hl.perp_dexs(), ["", "xyz", "para"])
            hl.markets("xyz")
            hl.candles("xyz:NVDA", "1h")
        bodies = [c.args[1] for c in pj.call_args_list]
        self.assertEqual(bodies[0], {"type": "perpDexs"})
        self.assertEqual(bodies[1], {"type": "metaAndAssetCtxs", "dex": "xyz"})
        req = bodies[2]["req"]
        self.assertEqual((bodies[2]["type"], req["coin"], req["interval"]), ("candleSnapshot", "xyz:NVDA", "1h"))
        self.assertEqual(req["endTime"] - req["startTime"], hl.CANDLE_SPAN["1h"] * 1000)
        self.assertTrue(all(c.args[0] == hl.INFO_URL and c.args[2] == hl.SOURCE for c in pj.call_args_list))

    def test_markets_cached_and_stale_fallback(self):
        with mock.patch.object(hl, "post_json", return_value=META_XYZ) as pj:
            a = hl.markets("xyz")
            b = hl.markets("xyz")
        self.assertEqual(pj.call_count, 1)
        self.assertEqual(a["rows"], b["rows"])
        self.assertFalse(b["stale"])
        # Expired: the refresh fails, the older copy is served flagged stale.
        conn = store.db()
        conn.execute("UPDATE kv SET v = replace(v, '\"ttl\": 40', '\"ttl\": 0') WHERE k = 'hl:mkts:xyz'")
        conn.commit()
        with mock.patch.object(hl, "post_json", side_effect=SourceError("Hyperliquid", "HTTP 429")):
            c = hl.markets("xyz")
            self.assertTrue(c["stale"])
            self.assertEqual(len(c["rows"]), 3)
            with self.assertRaises(SourceError):
                hl.markets("para")  # nothing cached

    def test_dead_dex_cached_longer(self):
        dead = [{"universe": [{"name": "km:US500", "isDelisted": True}]}, [{"markPx": "1", "dayNtlVlm": "0"}]]
        with mock.patch.object(hl, "post_json", return_value=dead):
            hl.markets("km")
        import json
        self.assertEqual(json.loads(store.kv_get("hl:mkts:km"))["ttl"], hl.DEAD_TTL)

    def test_all_markets_isolates_failures(self):
        def post(url, body, source, timeout=0):
            if body["type"] == "perpDexs":
                return DEXS
            if body["dex"] == "para":
                raise SourceError("Hyperliquid", "HTTP 500")
            return META_XYZ if body["dex"] == "xyz" else [{"universe": [{"name": "BTC"}]}, [{"markPx": "78000", "prevDayPx": "79000", "dayNtlVlm": "1e9"}]]
        with mock.patch.object(hl, "post_json", side_effect=post):
            rows, errors, asof = hl.all_markets()
        self.assertEqual({r["coin"] for r in rows}, {"BTC", "xyz:NVDA", "xyz:OLD", "xyz:BAD"})
        self.assertEqual(set(errors), {"para"})
        self.assertEqual(set(asof), {"", "xyz"})

    def test_budget(self):
        # The module never spends more than BUDGET per minute; candles stop earlier (CANDLE_BUDGET).
        with mock.patch.object(hl, "post_json", return_value=CANDLES) as pj:
            got = [hl.candles(f"C{i}", "1d") for i in range(60)]
        n = sum(1 for g in got if g)
        self.assertEqual(pj.call_count, n)
        self.assertEqual(n, int(hl.candle_cap() // hl.candle_weight("1d")))
        self.assertLessEqual(hl.spent(), hl.candle_cap())
        self.assertIsNone(got[-1])  # no cached copy, no budget: nothing (the caller leaves the tile out)
        # Market snapshots still fit (they may use up to BUDGET).
        with mock.patch.object(hl, "post_json", return_value=META_XYZ):
            self.assertTrue(hl.markets("xyz")["rows"])
        hl._reset_budget()
        self.assertEqual(hl.spent(), 0)

    def test_candles_cache_and_stale(self):
        with mock.patch.object(hl, "post_json", return_value=CANDLES) as pj:
            a = hl.candles("xyz:NVDA", "1h")
            b = hl.candles("xyz:NVDA", "1h")
        self.assertEqual(pj.call_count, 1)
        self.assertEqual(a["bars"], b["bars"])
        conn = store.db()
        conn.execute("UPDATE kv SET v = replace(v, '\"ttl\": 600', '\"ttl\": 0') WHERE k = 'hl:c:1h:xyz:NVDA'")
        conn.commit()
        with mock.patch.object(hl, "post_json", side_effect=SourceError("Hyperliquid", "HTTP 429")):
            c = hl.candles("xyz:NVDA", "1h")
        self.assertTrue(c["stale"])
        self.assertEqual(c["bars"], a["bars"])
        with mock.patch.object(hl, "post_json", side_effect=AssertionError("no fetch")):
            self.assertTrue(hl.candles("xyz:NVDA", "1h", fetch=False)["stale"])
            self.assertIsNone(hl.candles("xyz:AAPL", "1h", fetch=False))

    def test_old_stale_copy_refused_and_stale_reported(self):
        with mock.patch.object(hl, "post_json", return_value=META_XYZ):
            hl.markets("xyz")
        conn = store.db()
        conn.execute("UPDATE kv SET v = replace(v, '\"ttl\": 40', '\"ttl\": 0') WHERE k = 'hl:mkts:xyz'")
        conn.commit()
        down = SourceError("Hyperliquid", "HTTP 429")

        def post(url, body, source, timeout=0):
            if body["type"] == "perpDexs":
                return DEXS
            if body["dex"] == "xyz":
                raise down
            return [{"universe": [{"name": "BTC"}]}, [{"markPx": "78000", "prevDayPx": "79000", "dayNtlVlm": "1e9"}]]
        with mock.patch.object(hl, "post_json", side_effect=post):
            rows, errors, asof = hl.all_markets()
        self.assertIn("xyz:NVDA", {r["coin"] for r in rows})  # a recent stale copy keeps its rows …
        self.assertIn("xyz", errors)                          # … and is reported, never shown as live
        self.assertIn("atualização falhou", errors["xyz"])
        self.assertIn("HTTP 429", errors["xyz"])
        # Older than STALE_MAX: not served at all.
        import json
        raw = json.loads(store.kv_get("hl:mkts:xyz"))
        raw["epoch"] -= hl.STALE_MAX + 1
        store.kv_set("hl:mkts:xyz", json.dumps(raw))
        with mock.patch.object(hl, "post_json", side_effect=down):
            with self.assertRaises(SourceError):
                hl.markets("xyz")

    def test_malformed_dex_isolated(self):
        bad = [{"universe": ["junk", None, {"name": "abc:X"}]}, [{"markPx": "1"}, {"markPx": "2"}, {"markPx": "3", "dayNtlVlm": "1"}]]
        self.assertEqual([r["coin"] for r in hl.parse_markets("abc", bad)], ["abc:X"])  # non-dict entries skipped

        def post(url, body, source, timeout=0):
            if body["type"] == "perpDexs":
                return DEXS
            if body["dex"] == "para":
                raise AttributeError("'str' object has no attribute 'get'")  # anything unexpected
            return META_XYZ if body["dex"] == "xyz" else [{"universe": [{"name": "BTC"}]}, [{"markPx": "78000", "dayNtlVlm": "1e9"}]]
        with mock.patch.object(hl, "post_json", side_effect=post):
            rows, errors, _ = hl.all_markets()
        self.assertEqual(set(errors), {"para"})
        self.assertIn("BTC", {r["coin"] for r in rows})

    def test_candles_leave_room_for_a_market_refresh(self):
        with mock.patch.object(hl, "post_json", return_value=DEXS):
            dexs = hl.perp_dexs()
        self.assertEqual(hl.candle_cap(), min(hl.CANDLE_BUDGET, hl.BUDGET - (len(dexs) + 1) * hl.W_INFO))
        live = hl._get_kv("hl:dexs")
        live["data"] = [""] + [f"d{i}" for i in range(10)]  # 11 DEXes, as on 2026-10-30
        store.kv_set("hl:dexs", __import__("json").dumps(live))
        self.assertEqual(hl.candle_cap(), 900 - 12 * 20)
        with mock.patch.object(hl, "post_json", return_value=CANDLES):
            for i in range(60):
                hl.candles(f"C{i}", "1d")
        self.assertLessEqual(hl.spent(), hl.candle_cap())
        # After a candle-heavy minute every DEX still refreshes within BUDGET.
        with mock.patch.object(hl, "post_json", return_value=META_XYZ):
            for d in live["data"]:
                hl.markets(d)
        self.assertLessEqual(hl.spent(), hl.BUDGET)

    def test_budget_window_slides(self):
        hl._spent.append((time.time() - 61, hl.BUDGET))  # spent more than a minute ago: free again
        with mock.patch.object(hl, "post_json", return_value=DEXS):
            self.assertEqual(hl.perp_dexs(), ["", "xyz", "para"])


if __name__ == "__main__":
    unittest.main()
