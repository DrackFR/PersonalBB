"""Paper trading: fills at the worker's last price (never the client's), average-cost long/short accounting, reset."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest

from personalbb_worker import paper


class Prices:
    """prices_fn stand-in: a few daily bars ending at .last."""

    def __init__(self, last=10.0):
        self.last = last

    def __call__(self, ticker):
        bars = [{"date": "2026-10-27", "close": 9.0}, {"date": "2026-10-28", "close": None},
                {"date": "2026-10-29", "close": self.last}]
        return {"security": {"ticker": ticker.upper()}, "bars": bars, "sources": ["test"]}


def fills(*legs):
    return [{"side": s, "qty": q, "price": p} for s, q, p in legs]


class PositionTest(unittest.TestCase):
    def test_long_average_and_realized(self):
        p = paper.position(fills(("buy", 100, 10), ("buy", 100, 12)))
        self.assertEqual((p["qty"], p["avg"], p["realized"]), (200, 11, 0))
        p = paper.position(fills(("buy", 100, 10), ("buy", 100, 12), ("sell", 50, 15)))
        self.assertEqual((p["qty"], p["avg"], p["realized"]), (150, 11, 200))   # 50 × (15 − 11); avg unchanged

    def test_short_and_cover(self):
        p = paper.position(fills(("sell", 10, 20), ("sell", 10, 22)))
        self.assertEqual((p["qty"], p["avg"]), (-20, 21))
        p = paper.position(fills(("sell", 10, 20), ("sell", 10, 22), ("buy", 20, 18)))
        self.assertEqual((p["qty"], p["avg"], p["realized"]), (0, None, 60))   # 20 × (21 − 18)

    def test_cross_zero_opens_remainder_at_fill(self):
        p = paper.position(fills(("buy", 10, 10), ("sell", 15, 12)))
        self.assertEqual((p["qty"], p["avg"], p["realized"]), (-5, 12, 20))    # closes 10 (+2 each), short 5 @ 12
        p = paper.position(fills(("buy", 10, 10), ("sell", 15, 12), ("buy", 5, 13)))
        self.assertEqual((p["qty"], p["avg"], p["realized"]), (0, None, 15))   # short 5 @ 12 covered @ 13: −5

    def test_flat(self):
        self.assertEqual(paper.position([]), {"qty": 0, "avg": None, "realized": 0})


class OrdersTest(unittest.TestCase):
    def setUp(self):
        paper.reset({})

    def test_fill_at_worker_last_price_ignores_client_price(self):
        px = Prices(last=10.0)
        r = paper.place({"ticker": "petr4", "side": "buy", "qty": 100, "price": 1.0}, px)
        self.assertEqual(r["fill"]["price"], 10.0)
        self.assertEqual(r["fill"]["date"], "2026-10-29")
        self.assertEqual(r["fill"]["source"], "test")
        self.assertTrue(r["fill"]["ts"])
        self.assertEqual(r["order"]["ticker"], "PETR4")
        self.assertEqual(r["order"]["mode"], "live")
        px.last = 10.5
        s = paper.state("PETR4", px)
        self.assertEqual(s["position"]["qty"], 100)
        self.assertEqual(s["last"], 10.5)
        self.assertAlmostEqual(s["upnl"], 50.0)
        self.assertTrue(s["simulated"])
        paper.place({"ticker": "PETR4", "side": "sell", "qty": 100}, px)
        s = paper.state("PETR4", px)
        self.assertEqual((s["position"]["qty"], s["upnl"]), (0, 0.0))
        self.assertAlmostEqual(s["position"]["realized"], 50.0)
        self.assertEqual(len(s["orders"]), 2)

    def test_validation(self):
        px = Prices()
        for body in ({"ticker": "PETR4", "side": "hold", "qty": 1}, {"ticker": "PETR4", "side": "buy", "qty": 0},
                     {"ticker": "PETR4", "side": "buy", "qty": "x"}, {"ticker": "PETR4", "side": "buy", "qty": float("nan")},
                     {"ticker": "", "side": "buy", "qty": 1}, {"ticker": "PE TR4", "side": "buy", "qty": 1},
                     {"ticker": "PETR4", "side": "buy", "qty": 1, "mode": "replay"}, "x"):
            with self.assertRaises(ValueError, msg=body):
                paper.place(body, px)
        with self.assertRaises(LookupError):
            paper.place({"ticker": "PETR4", "side": "buy", "qty": 1}, lambda t: {"bars": [], "sources": []})
        self.assertEqual(paper.state("PETR4", px)["orders"], [])

    def test_state_without_price_still_shows_log(self):
        paper.place({"ticker": "VALE3", "side": "sell", "qty": 5}, Prices(last=60))

        def broken(t):
            raise LookupError("offline")
        s = paper.state("VALE3", broken)
        self.assertEqual(s["position"]["qty"], -5)
        self.assertIsNone(s["last"])
        self.assertIsNone(s["upnl"])
        self.assertIn("offline", s["error"])

    def test_alias_and_canonical_share_one_log_even_without_a_price(self):
        # BTC.CR routes to BTC-USD.CRYPTO: the order is stored under the routed id, and a later state() whose price
        # lookup fails still finds it under the alias; reset by the alias deletes it.
        r = paper.place({"ticker": "BTC.CR", "side": "buy", "qty": 1}, Prices(last=100))
        self.assertEqual(r["ticker"], "BTC-USD.CRYPTO")

        def broken(t):
            raise LookupError("offline")
        s = paper.state("btc.cr", broken)
        self.assertEqual(s["ticker"], "BTC-USD.CRYPTO")
        self.assertEqual(s["position"]["qty"], 1)
        self.assertEqual(len(paper.state("BTC-USD.CRYPTO", broken)["orders"]), 1)
        self.assertEqual(paper.reset({"ticker": "BTC.CR"})["deleted"], 1)

    def test_reset_one_or_all_and_summary(self):
        px = Prices()
        paper.place({"ticker": "PETR4", "side": "buy", "qty": 1}, px)
        paper.place({"ticker": "VALE3", "side": "buy", "qty": 2}, px)
        self.assertEqual([p["ticker"] for p in paper.summary()["positions"]], ["PETR4", "VALE3"])
        self.assertEqual(paper.reset({"ticker": "petr4"})["deleted"], 1)
        self.assertEqual([p["ticker"] for p in paper.summary()["positions"]], ["VALE3"])
        self.assertEqual(paper.reset({})["deleted"], 1)
        self.assertEqual(paper.summary()["positions"], [])

    def test_routes_wired(self):
        from personalbb_worker import app
        self.assertIn((r"^/api/paper$", paper.h_get), app.ROUTES_GET)
        self.assertIn((r"^/api/paper/orders$", paper.place), app.ROUTES_POST)


if __name__ == "__main__":
    unittest.main()
