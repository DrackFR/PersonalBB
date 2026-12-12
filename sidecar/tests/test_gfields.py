import _isolation  # noqa: F401

import re
import statistics
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from personalbb_worker import config, gfields

GFKIT = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "src" / "functions" / "gfkit.ts"


def days(n, start=date(2023, 1, 2)):
    return [(start + timedelta(days=i)).isoformat() for i in range(n)]


class PureTest(unittest.TestCase):
    def test_keys_and_aliases(self):
        self.assertEqual(gfields.key_of("P/E"), "pe")
        self.assertEqual(gfields.key_of("EV/EBITDA"), "evebitda")
        self.assertEqual(gfields.key_of("ROE"), "roe")
        with self.assertRaises(ValueError):
            gfields.key_of("nope")
        self.assertEqual(gfields.clip_years("3Y"), 3)
        self.assertEqual((gfields.clip_years(None), gfields.clip_years(99), gfields.clip_years(0)), (5, 15, 5))

    def test_ui_field_list_is_the_workers(self):
        block = GFKIT.read_text(encoding="utf-8").split("FIELDS", 1)[1].split("\n];", 1)[0]
        self.assertEqual(sorted(re.findall(r'\[\s*"([a-z_]+)",', block)), sorted(gfields.FIELDS))

    def test_bands(self):
        stats, levels = gfields.bands([{"v": v} for v in (5.0, 7.0, None, 6.0, 3.0, 6.0)])
        std = statistics.stdev([5.0, 7.0, 6.0, 3.0, 6.0])
        self.assertAlmostEqual(stats["mean"], 5.4)
        self.assertAlmostEqual(levels["p2"], 5.4 + 2 * std)
        self.assertAlmostEqual(levels["m1"], 5.4 - std)
        self.assertAlmostEqual(stats["percentile"], 80.0)
        # no value at the latest observation: no percentile now
        stats, _ = gfields.bands([{"v": 1.0}, {"v": 2.0}, {"v": None}])
        self.assertIsNone(stats["current"])
        self.assertIsNone(stats["percentile"])

    def test_restate_and_dividend_yield(self):
        dates = days(400)
        # a 2:1 split on session 300: earlier closes halve, a dividend paid before it halves too
        closes = [20.0] * 300 + [10.0] * 100
        px = gfields.restate(closes, {300: 2.0})
        self.assertEqual(px, [10.0] * 400)
        ys = gfields.dividend_yield(dates, px, {100: 1.0, 350: 0.5}, {300: 2.0})
        self.assertIsNone(ys[364])                      # less than a year of history
        self.assertAlmostEqual(ys[365], 1.0 / 10.0)     # 1.0 old share = 0.5 today, + 0.5 = 1.0 / 10
        self.assertAlmostEqual(ys[399], 1.0 / 10.0)     # the first one is still inside 365 days
        long = days(800)
        ys = gfields.dividend_yield(long, [10.0] * 800, {100: 1.0}, {})
        self.assertAlmostEqual(ys[464], 0.1)
        self.assertEqual(ys[465], 0.0)                  # left the window

    def test_step_and_align(self):
        periods = [{"t": "2023-03-31", "available": "2023-05-10", "v": 1.0, "slot": "2023Q1"},
                   {"t": "2023-06-30", "available": None, "v": 2.0, "slot": "2023Q2"}]
        got = gfields.step_daily(["2023-05-09", "2023-05-10", "2023-09-27", "2023-09-28", "2025-03-01"], periods)
        self.assertEqual(got, [None, 1.0, 1.0, 2.0, None])  # filed date, end + 90, stale
        a = {"daily": False, "points": periods}
        b = {"daily": False, "points": [{"t": "2023-07-31", "v": 9.0, "slot": "2023Q2"}]}
        self.assertEqual(gfields.align(a, b), (["2023-06-30"], [2.0], [9.0]))
        d = {"daily": True, "points": [{"t": "2023-05-10", "v": 3.0}]}
        self.assertEqual(gfields.align(d, a), (["2023-05-10"], [3.0], [1.0]))
        self.assertEqual(gfields.align(a, d), (["2023-05-10"], [1.0], [3.0]))

    def test_ratio_spread_and_change(self):
        r = gfields.ratio_spread([4.0, 4.0, None], [2.0, -1.0, 2.0], True)
        self.assertEqual(r, {"ratio": [2.0, None, None], "spread": [2.0, 5.0, None]})
        self.assertIsNone(gfields.ratio_spread([1.0], [1.0], False)["spread"])
        self.assertEqual(gfields.rebase_change([None, -2.0, 1.0], "x"), ([None, 0.0, 1.5], "pct"))
        self.assertEqual(gfields.rebase_change([0.0, 1.0], "x"), ([None, None], "pct"))
        change, kind = gfields.rebase_change([0.10, 0.12], "pct")
        self.assertEqual(kind, "pp")
        self.assertAlmostEqual(change[1], 0.02)

    def test_parse_items(self):
        self.assertEqual(gfields.parse_items("petr4:P/E, vale3, petr4:pe"), [("PETR4", "pe"), ("VALE3", "price")])
        for bad in ("", ",".join(f"T{i}" for i in range(9)), "PETR4:nope"):
            with self.assertRaises(ValueError):
                gfields.parse_items(bad)


class Fake:
    """A Company with given series: what pair() and returns() do with them."""

    def __init__(self, ticker, series, record=None):
        self.ticker, self._series, self._record = ticker, series, record

    def series(self, field, mgf_keys=None):
        if field not in self._series:
            raise LookupError(f"{self.ticker}: no {field}")
        unit, daily, values, currency = self._series[field]
        return {"ticker": self.ticker, "field": field, "pt": field, "en": field, "unit": unit, "daily": daily,
                "points": [{"t": d, "v": v} for d, v in zip(days(len(values)), values)], "currency": currency,
                "source": "x", "warnings": []}

    def record(self):
        return self._record


class ComposeTest(unittest.TestCase):
    def test_pair_of_two_currencies_has_no_spread(self):
        a = Fake("AAA", {"price": ("price", True, [10.0, 12.0], "BRL")})
        b = Fake("BBB.US", {"price": ("price", True, [5.0, 4.0], "USD")})
        out = gfields.pair("AAA", "price", "BBB.US", years=1, companies=(a, b))
        self.assertEqual(out["ratio"], [2.0, 3.0])
        self.assertIsNone(out["spread"])
        self.assertIsNone(out["spread_stats"])
        self.assertEqual(len(out["warnings"]), 1)
        self.assertAlmostEqual(out["ratio_stats"]["mean"], 2.5)
        with self.assertRaises(ValueError):
            gfields.pair("AAA", "price")

    def test_graph_keeps_the_fields_it_has(self):
        c = Fake("AAA", {"pe": ("x", True, [8.0, 10.0], "BRL")})
        out = gfields.graph("AAA", ["pe", "roe"], company=c)
        pe, roe = out["series"]
        self.assertEqual(pe["stats"]["current"], 10.0)
        self.assertEqual((roe["points"], "roe" in roe["error"]), ([], True))
        with self.assertRaises(LookupError):
            gfields.graph("AAA", ["roe"], company=c)

    def test_returns_start_together(self):
        rec = {"dates": days(4), "closes": [10.0, 10.0, 10.0, 11.0], "divs": {2: 1.0}, "splits": {}, "sources": ["s"]}
        late = Fake("LATE", {"pe": ("x", True, [None, 5.0, 6.0, 7.5], "BRL")})
        cos = {"AAA": Fake("AAA", {}, rec), "LATE": late}
        out = gfields.returns([("AAA", "price"), ("LATE", "pe"), ("LATE", "roe")], company=cos.__getitem__)
        self.assertEqual(out["start"], days(4)[1])
        price, pe = out["items"]
        self.assertAlmostEqual(price["last"], 1.1 * 1.1 - 1)  # +10% dividend, then +10% price
        self.assertAlmostEqual(pe["last"], 0.5)
        self.assertEqual([e["field"] for e in out["errors"]], ["roe"])


class FixturesTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(config, "MODE", "fixtures")
        p.start()
        self.addCleanup(p.stop)

    def test_demo_company_answers(self):
        out = gfields.graph("DEMO3", ["price", "pe", "roe"], years=5)
        by = {s["field"]: s for s in out["series"]}
        self.assertFalse(by["price"].get("error"))
        self.assertTrue(by["price"]["points"])
        self.assertIsNotNone(by["price"]["stats"]["mean"])
        self.assertTrue(by["pe"]["points"] or by["pe"]["error"])
        self.assertTrue(by["roe"]["points"] or by["roe"]["error"])

    def test_demo_returns_and_routes(self):
        self.assertEqual(gfields.h_gret({"items": "DEMO3", "years": "1"})["items"][0]["ticker"], "DEMO3")
        self.assertEqual({f["key"] for f in gfields.h_catalogue({})["fields"]}, set(gfields.FIELDS))
        pair = gfields.h_pair({"field": "price", "field2": "pe"}, "DEMO3")
        self.assertTrue(pair["dates"])
        self.assertIsNone(pair["spread"])

    def test_another_ticker_is_refused(self):
        with self.assertRaises((LookupError, ValueError, RuntimeError, OSError)):
            gfields.graph("PETR4", ["pe"])


if __name__ == "__main__":
    unittest.main()
