import _isolation  # noqa: F401

import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import app, pfp


def day(i):
    return (date(2025, 1, 6) + timedelta(days=i)).isoformat()


def bars(*prices):
    """Each price is a close, or (high, low, close)."""
    out = []
    for i, p in enumerate(prices):
        h, lo, c = p if isinstance(p, tuple) else (p, p, p)
        out.append({"date": day(i), "high": h, "low": lo, "close": c})
    return out


def shape(cols):
    return [(c["kind"], c["bottom"], c["top"]) for c in cols]


class Columns(unittest.TestCase):
    def test_rise_and_small_pullback(self):
        cols = pfp.build(bars(10, 11.2, 13.9, 15, 13, 14.5), 1, 3)  # 13 is two boxes back: no O column
        self.assertEqual(shape(cols), [("X", 10, 15)])
        self.assertEqual((cols[0]["boxes"], cols[0]["start"], cols[0]["end"]), (6, day(1), day(3)))

    def test_three_box_reversal_both_ways(self):
        cols = pfp.build(bars(10, 15, 12, 9.5, 12.4, 13), 1, 3)
        self.assertEqual(shape(cols), [("X", 10, 15), ("O", 10, 14), ("X", 11, 13)])
        self.assertEqual(shape(pfp.build(bars(10, 15, 14), 1, 1)), [("X", 10, 15), ("O", 14, 14)])

    def test_first_column_down(self):
        self.assertEqual(shape(pfp.build(bars(10, 9.5, 8), 1, 3)), [("O", 8, 10)])
        self.assertEqual(pfp.build(bars(10, 10.5, 9.5), 1, 3), [])
        self.assertEqual(pfp.build([], 1, 3), [])

    def test_high_low_precedence(self):
        # the last bar both extends the X column (high 13) and falls far enough to reverse (low 9): it only continues
        b = bars((10, 10, 10), (12, 10, 12), (13, 9, 9.5))
        self.assertEqual(shape(pfp.build(b, 1, 3, "hl")), [("X", 10, 13)])
        self.assertEqual(shape(pfp.build(b, 1, 3, "close")), [("X", 10, 12)])
        # without a continuation the low reverses
        b = bars((10, 10, 10), (12, 10, 12), (12.5, 9, 12))
        self.assertEqual(shape(pfp.build(b, 1, 3, "hl")), [("X", 10, 12), ("O", 9, 11)])

    def test_percentage_boxes(self):
        step = 1.1
        cols = pfp.build(bars(100, step ** 52, step ** 48.9), {"pct": 10}, 3)
        self.assertEqual([c["kind"] for c in cols], ["X", "O"])
        x, o = cols
        self.assertAlmostEqual(x["top"] / x["bottom"], step ** (x["boxes"] - 1), places=6)
        self.assertAlmostEqual(x["top"], step ** 52, places=4)
        self.assertAlmostEqual(o["top"], step ** 51, places=4)
        self.assertAlmostEqual(o["bottom"], step ** 49, places=4)

    def test_traditional_table(self):
        g = pfp._Traditional()
        for p, size in ((0.1, 0.0625), (0.5, 0.125), (3, 0.25), (10, 0.5), (50, 1), (150, 2), (300, 4), (700, 5),
                        (5000, 50), (30000, 500)):
            k = g.floor(p)
            self.assertLessEqual(g.price(k), p)
            self.assertAlmostEqual(g.price(k + 1) - g.price(k), size, msg=p)
            self.assertEqual(g.floor(g.price(k)), k)
        self.assertEqual(shape(pfp.build(bars(19, 22), "traditional", 3)), [("X", 19, 22)])

    def test_nice_step_and_atr(self):
        self.assertEqual([pfp.nice_step(x) for x in (0.93, 1.3, 2.4, 3.2, 4.1, 0.0213, 730)],
                         [1, 1, 2.5, 2.5, 5, 0.02, 1000])
        self.assertAlmostEqual(pfp.atr(bars((11, 9, 10), (13, 11, 12), (12, 10, 11))), 2.5)
        self.assertIsNone(pfp.atr(bars(10)))


class Analysis(unittest.TestCase):
    def test_double_top_breakout(self):
        out = pfp.analyse(bars(10, 15, 11, 15, 12, 16), 1, 3)
        self.assertEqual([c["kind"] for c in out["columns"]], ["X", "O", "X", "O", "X"])
        self.assertEqual([(s["type"], s["column"], s["price"], s["date"]) for s in out["signals"]],
                         [("triple_top", 4, 16, day(5))])
        out = pfp.analyse(bars(10, 14, 11, 15, 12), 1, 3)
        self.assertEqual([(s["type"], s["column"], s["price"], s["date"]) for s in out["signals"]],
                         [("double_top", 2, 15, day(3))])
        self.assertEqual(out["current"]["column"], 3)

    def test_double_bottom_objective_and_lines(self):
        out = pfp.analyse(bars(20, 15, 19, 14), 1, 3)  # O 15-20, X 16-19, O 14-18
        self.assertEqual([(s["type"], s["column"], s["price"]) for s in out["signals"]], [("double_bottom", 2, 14)])
        goal = out["objective"]  # 18 − 5 boxes × 3
        self.assertEqual((goal["boxes"], goal["price"], goal["final"], goal["direction"]), (5, 3, False, "down"))
        lines = {ln["type"]: ln for ln in out["lines"]}
        self.assertEqual((lines["bullish_support"]["column"], lines["bullish_support"]["price"]), (2, 13))
        res = lines["bearish_resistance"]
        self.assertEqual((res["column"], res["price"], res["broken"]), (1, 20, None))

    def test_up_objective_and_broken_line(self):
        out = pfp.analyse(bars(10, 14, 11, 15, 12), 1, 3)
        self.assertEqual(out["objective"]["price"], 12 + 4 * 3)  # X column 12-15: bottom 12, 4 boxes
        self.assertTrue(out["objective"]["final"])
        out = pfp.analyse(bars(10, 14, 6), 1, 3)
        sup = [ln for ln in out["lines"] if ln["type"] == "bullish_support"][0]
        self.assertEqual((sup["column"], sup["price"], sup["broken"]), (1, 5, None))

    def test_box_too_small(self):
        with self.assertRaises(ValueError):
            pfp.analyse(bars(10, 1000), 0.01, 3)


class Route(unittest.TestCase):
    def test_parameters(self):
        self.assertEqual(pfp.params({}), {"mode": "atr", "size": None, "pct": None, "reversal": 3, "method": "close",
                                          "period": "1Y"})
        self.assertEqual(pfp.params({"box": "0,5", "period": "5y", "method": "HL"})["size"], 0.5)
        self.assertEqual(pfp.params({"pct": "2"})["mode"], "percent")
        self.assertEqual(pfp.params({"box": "traditional"})["mode"], "traditional")
        for bad in ({"box": "x"}, {"box": "-1"}, {"box": "nan"}, {"pct": "0"}, {"pct": "1", "box": "2"},
                    {"reversal": "0"}, {"reversal": "2.5"}, {"method": "open"}, {"period": "3Y"}):
            with self.assertRaises(ValueError, msg=bad) as e:
                pfp.params(bad)
            self.assertIn(" / ", str(e.exception))

    def test_fixture_ticker(self):
        with mock.patch.object(pfp, "date", wraps=date) as d:
            d.today.return_value = date.fromisoformat(app.fixtures.bars()[-1]["date"])
            out = pfp.h_pfp({"period": "5Y"}, "DEMO3")
            trad = pfp.h_pfp({"box": "traditional", "method": "hl"}, "DEMO3")
        self.assertTrue(out["columns"])
        self.assertEqual(out["box"]["size"], pfp.nice_step(out["box"]["atr"]))
        self.assertLess(trad["bars"], out["bars"])
        self.assertEqual(out["current"]["column"], len(out["columns"]) - 1)

    def test_split_units_and_empty(self):
        px = {"bars": [{"date": date.today().isoformat(), "high": 40, "low": 20, "close": 30, "split_adj": 2.0}]}
        self.assertEqual(pfp.today_units(px["bars"])[0]["close"], 15)
        with mock.patch.object(app, "h_prices", return_value={"bars": []}), self.assertRaises(LookupError):
            pfp.h_pfp({}, "XXXX3")


if __name__ == "__main__":
    unittest.main()
