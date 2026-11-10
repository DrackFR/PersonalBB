"""TSCR technical screen: every condition on synthetic series with a known event day, as-of without look-ahead,
insufficient history -> null (never false), volume average without the current bar, AND/OR, parsing, the universe run
and the SALT hook. Prices are injected (no network, no worker)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import techind
from personalbb_worker import techscreen as S


def _days(n: int, start: date = date(2024, 1, 1)) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def bars(closes, volumes=None, opens=None, highs=None, lows=None, adj=None, start=date(2024, 1, 1),
         sources=None) -> list[dict]:
    ds = _days(len(closes), start)
    out = []
    for i, c in enumerate(closes):
        out.append({"date": ds[i], "close": c,
                    "open": opens[i] if opens else c,
                    "high": highs[i] if highs else (None if c is None else c * 1.01),
                    "low": lows[i] if lows else (None if c is None else c * 0.99),
                    "volume": volumes[i] if volumes else 1000,
                    "adj_close": adj[i] if adj else c})
        if sources:
            out[-1]["source"] = sources[i]
    return out


def one(b, token, logic="and", asof=None):
    conds = S.parse_conds(token)
    r = S.screen_bars(b, conds, logic, asof)
    return r, r["conds"][0] if "conds" in r else None


class ParseTest(unittest.TestCase):
    def test_defaults_presets_and_canonical_ids(self):
        self.assertEqual(S.parse_cond("xa")["id"], "XA:CLOSE:SMA200:1")
        self.assertEqual(S.parse_cond("XA:SMA200:5")["id"], "XA:CLOSE:SMA200:5")  # one series = price vs it
        self.assertEqual(S.parse_cond("XA:SMA50:SMA200")["id"], "XA:SMA50:SMA200:1")
        self.assertEqual(S.parse_cond("MA200")["id"], "XA:CLOSE:SMA200:5")
        self.assertEqual(S.parse_cond("HIGH:52W")["id"], "HIGH:252:CLOSE:1")
        self.assertEqual(S.parse_cond("VOL:20:2.5")["id"], "VOL:20:2.5:1")
        self.assertEqual(S.parse_cond("rsiup")["params"], {"n": 14, "level": 30, "within": 5})
        self.assertEqual(S.parse_cond("GAPDN::3")["id"], "GAPDN:2:3")  # an empty slot keeps the default

    def test_need(self):
        self.assertEqual(S.parse_cond("XA:CLOSE:SMA200:1")["need"], 201)
        self.assertEqual(S.parse_cond("XA:SMA50:EMA200:5")["need"], 205)
        self.assertEqual(S.parse_cond("HIGH:252:CLOSE:1")["need"], 252)
        self.assertEqual(S.parse_cond("RSIUP:14:30:1")["need"], 16)
        self.assertEqual(S.parse_cond("VOL:20:2:1")["need"], 21)
        self.assertEqual(S.parse_cond("ABOVE:CLOSE:SMA50")["need"], 50)

    def test_errors_are_bilingual_value_errors(self):
        for bad in ("NOPE", "XA:CLOSE:CLOSE", "XA:SMA1", "XA:SMA500", "HIGH:3", "VOL:20:0.5", "RSIUP:14:30:0",
                    "HIGH:20:OPEN", "HIGH:20.5", "GAPUP:2:1:9", "VOL:20:abc"):
            with self.assertRaises(ValueError, msg=bad) as cm:
                S.parse_cond(bad)
            self.assertIn(" / ", str(cm.exception))
        with self.assertRaises(ValueError):
            S.parse_conds("")
        with self.assertRaises(ValueError):
            S.parse_conds(",".join(f"VOL:{n}" for n in range(20, 30)))  # more than MAX_CONDS
        with self.assertRaises(ValueError):
            S.parse_logic("xor")

    def test_spec_text_round_trip(self):
        self.assertEqual(S.clean_spec("or ma200  volx"), "OR XA:CLOSE:SMA200:5 VOL:20:2:1")
        self.assertEqual(S.clean_spec("RSI"), "AND RSIUP:14:30:5")
        logic, conds = S.parse_spec(S.clean_spec("OR MA200 VOLX"))
        self.assertEqual((logic, [c["id"] for c in conds]), ("or", ["XA:CLOSE:SMA200:5", "VOL:20:2:1"]))
        with self.assertRaises(ValueError):
            S.clean_spec("x" * 500)
        with self.assertRaises(ValueError):
            S.clean_spec(None)

    def test_duplicates_collapse(self):
        self.assertEqual(len(S.parse_conds("MA200, XA:CLOSE:SMA200:5")), 1)


class CrossTest(unittest.TestCase):
    def test_price_crosses_above_sma_on_the_known_day(self):
        b = bars([10] * 10 + [9] * 5 + [12, 12.5, 13])
        r, c = one(b, "XA:CLOSE:SMA5:1", asof=b[15]["date"])
        self.assertIs(c["matched"], True)
        self.assertEqual(c["date"], b[15]["date"])
        vals = {v["en"]: v["v"] for v in c["values"]}
        self.assertEqual(vals["Price"], 12)
        self.assertAlmostEqual(vals["SMA5"], (9 * 4 + 12) / 5)
        self.assertEqual((vals["prev Price"], vals["prev SMA5"]), (9, 9))  # touching counts as "was not above"
        # the next session: no new cross on that bar, but within 3 sessions it is found, dated the event day
        r, c = one(b, "XA:CLOSE:SMA5:1", asof=b[16]["date"])
        self.assertIs(c["matched"], False)
        r, c = one(b, "XA:CLOSE:SMA5:3", asof=b[17]["date"])
        self.assertIs(c["matched"], True)
        self.assertEqual(c["date"], b[15]["date"])
        self.assertEqual(r["date"], b[15]["date"])
        self.assertEqual(r["bar_date"], b[17]["date"])

    def test_crossed_below(self):
        b = bars([10] * 10 + [11] * 5 + [8])
        _, c = one(b, "XB:CLOSE:SMA5:1")
        self.assertIs(c["matched"], True)
        self.assertEqual(c["date"], b[-1]["date"])
        _, c = one(b, "XA:CLOSE:SMA5:1")
        self.assertIs(c["matched"], False)

    def test_golden_and_death_cross(self):
        closes = [20 - i * 0.5 for i in range(20)] + [10 + i * 1.0 for i in range(1, 15)]
        f = techind.sma(closes, 3), techind.sma(closes, 8)
        day = next(i for i in range(1, len(closes)) if None not in (f[0][i - 1], f[1][i - 1])
                   and f[0][i - 1] <= f[1][i - 1] and f[0][i] > f[1][i])
        b = bars(closes)
        _, c = one(b, "XA:SMA3:SMA8:30")
        self.assertIs(c["matched"], True)
        self.assertEqual(c["date"], b[day]["date"])
        _, c = one(b, "XA:SMA3:SMA8:1", asof=b[day]["date"])
        self.assertIs(c["matched"], True)
        _, c = one(b, "XB:SMA3:SMA8:20")
        self.assertIs(c["matched"], False)
        _, c = one(b, "XB:SMA3:SMA8:30")
        self.assertIsNone(c["matched"])  # the window reaches the 8-session warm-up: undecidable, not "no"

    def test_ema_line(self):
        b = bars([10] * 10 + [9] * 5 + [12])
        _, c = one(b, "XA:CLOSE:EMA5:1")
        self.assertIs(c["matched"], True)

    def test_above_below_state(self):
        b = bars([10] * 9 + [11])
        _, c = one(b, "ABOVE:CLOSE:SMA5")
        self.assertIs(c["matched"], True)
        self.assertAlmostEqual({v["en"]: v["v"] for v in c["values"]}["Distance"], 11 / 10.2 - 1)
        _, c = one(b, "BELOW:CLOSE:SMA5")
        self.assertIs(c["matched"], False)
        r, _ = one(b, "ABOVE:CLOSE:SMA5")
        self.assertEqual(r["date"], b[-1]["date"])  # a state "happens" on the as-of session


class HoldsTest(unittest.TestCase):
    def test_reversed_cross_is_still_a_match_but_flagged(self):
        # crossed above the SMA5 at t−3, back below at t−1: the event happened (match, dated) but no longer holds
        b = bars([10] * 10 + [9] * 5 + [12, 12, 8, 8])
        r, c = one(b, "XA:CLOSE:SMA5:5")
        self.assertIs(c["matched"], True)
        self.assertEqual(c["date"], b[15]["date"])
        self.assertIs(c["holds"], False)
        self.assertTrue(r["reverted"])
        r, c = one(b, "XA:CLOSE:SMA5:5", asof=b[16]["date"])
        self.assertIs(c["holds"], True)
        self.assertFalse(r["reverted"])

    def test_rsi_back_under_the_level_is_flagged(self):
        closes = [100 - i for i in range(21)] + [86, 80, 75]
        b = bars(closes)
        _, c = one(b, "RSIUP:14:30:5")
        self.assertIs(c["matched"], True)
        self.assertIs(c["holds"], False)

    def test_not_applicable_is_none(self):
        _, c = one(bars([10] * 30 + [11]), "HIGH:20:CLOSE:1")
        self.assertIsNone(c["holds"])

    def test_reverted_note_in_a_run(self):
        b = bars([10] * 10 + [9] * 5 + [12, 12, 8, 8])
        d = S.run(S.parse_conds("XA:CLOSE:SMA5:5"), "and", tickers_raw="AAAA3", prices_fn=_fake_prices({"AAAA3": b}))
        self.assertTrue(d["rows"][0]["reverted"])
        self.assertTrue(any("reversed" in n["en"] for n in d["notes"]))


class HighLowTest(unittest.TestCase):
    def test_new_close_high_is_strict(self):
        b = bars([10] * 30 + [11])
        _, c = one(b, "HIGH:20:CLOSE:1")
        self.assertIs(c["matched"], True)
        self.assertEqual({v["en"]: v["v"] for v in c["values"]}["prior 19 max"], 10)
        _, c = one(bars([10] * 31), "HIGH:20:CLOSE:1")
        self.assertIs(c["matched"], False)  # equal to the previous high is not a breakout

    def test_old_high_outside_the_window_does_not_block(self):
        b = bars([15] + [10] * 25 + [11])
        _, c = one(b, "HIGH:20:CLOSE:1")
        self.assertIs(c["matched"], True)
        _, c = one(b, "HIGH:30:CLOSE:1")
        self.assertIs(c["matched"], None)  # 27 bars for a 30-session window: unknown, not "no"

    def test_intraday_high_basis(self):
        closes = [10] * 25 + [10.05]
        highs = [10.5] * 25 + [10.6]
        b = bars(closes, highs=highs)
        _, c = one(b, "HIGH:20:HIGH:1")
        self.assertIs(c["matched"], True)
        b = bars(closes, highs=[10.5] * 25 + [10.4])
        _, c = one(b, "HIGH:20:HIGH:1")
        self.assertIs(c["matched"], False)
        _, c = one(b, "HIGH:20:CLOSE:1")
        self.assertIs(c["matched"], True)  # close 10.05 above the previous closes

    def test_new_low(self):
        b = bars([10] * 25 + [9.5], lows=[9.8] * 25 + [9.7])
        _, c = one(b, "LOW:20:CLOSE:1")
        self.assertIs(c["matched"], True)
        _, c = one(b, "LOW:20:LOW:1")
        self.assertIs(c["matched"], True)
        _, c = one(b, "HIGH:20:CLOSE:1")
        self.assertIs(c["matched"], False)


class RsiTest(unittest.TestCase):
    def test_exit_oversold_on_the_known_day(self):
        closes = [100 - i for i in range(21)] + [86, 85.5, 85.8]  # 20 losses of 1, then +6: RSI from 0 to ≈ 31.6
        r = techind.rsi(closes, 14)
        self.assertLess(r[20], 30)
        self.assertGreaterEqual(r[21], 30)
        b = bars(closes)
        _, c = one(b, "RSIUP:14:30:1", asof=b[21]["date"])
        self.assertIs(c["matched"], True)
        self.assertEqual(c["date"], b[21]["date"])
        _, c = one(b, "RSIUP:14:30:5")
        self.assertIs(c["matched"], True)
        self.assertEqual(c["date"], b[21]["date"])
        _, c = one(b, "RSIUP:14:30:1")
        self.assertIs(c["matched"], False)

    def test_exit_overbought(self):
        closes = [50 + i for i in range(21)] + [64]
        b = bars(closes)
        _, c = one(b, "RSIDN:14:70:1")
        self.assertIs(c["matched"], True)
        _, c = one(b, "RSIUP:14:30:1")
        self.assertIs(c["matched"], False)


class VolumeTest(unittest.TestCase):
    def test_average_excludes_the_current_bar(self):
        b = bars([10] * 21, volumes=[100] * 20 + [300])
        _, c = one(b, "VOL:20:2.9:1")
        self.assertIs(c["matched"], True)  # 300 / 100 = 3; with today in the average it would be 300 / 110 ≈ 2.73
        vals = {v["en"]: v["v"] for v in c["values"]}
        self.assertEqual((vals["prior 20 avg"], vals["× avg"]), (100, 3))
        _, c = one(b, "VOL:20:3.1:1")
        self.assertIs(c["matched"], False)

    def test_zscore(self):
        vols = [100, 120] * 10 + [200]
        b = bars([10] * 21, volumes=vols)
        _, c = one(b, "VOLZ:20:2:1")
        self.assertIs(c["matched"], True)
        self.assertAlmostEqual({v["en"]: v["v"] for v in c["values"]}["z"], (200 - 110) / 10)
        _, c = one(bars([10] * 21, volumes=[100] * 20 + [500]), "VOLZ:20:2:1")
        self.assertIsNone(c["matched"])  # no variation in the window: z undefined, not "no"
        self.assertEqual(c["missing"], ["no volume variation"])
        self.assertIn("zero σ", c["reason"]["en"])
        self.assertNotIn("missing data", c["reason"]["en"])  # nothing is missing

    def test_zero_average_is_not_missing_data(self):
        _, c = one(bars([10] * 21, volumes=[0] * 20 + [5000]), "VOL:20:2:1")
        self.assertIsNone(c["matched"])
        self.assertEqual(c["missing"], ["zero average volume"])
        self.assertIn("zero average volume", c["reason"]["en"])
        self.assertNotIn("missing data", c["reason"]["en"])

    def test_ratio_at_the_threshold_is_not_decided_by_float_noise(self):
        # mean of twenty 0.1 is 0.10000000000000002, so 0.3 / mean = 2.999999999999999 without rounding
        _, c = one(bars([10] * 21, volumes=[0.1] * 20 + [0.3]), "VOL:20:3:1")
        self.assertIs(c["matched"], True)

    def test_mixed_sources_are_never_averaged(self):
        # 20 COTAHIST bars at R$ 30 m/day (1 m shares at R$ 30), then today's brapi bar at 2 m shares: truly 2× normal,
        # but R$ and shares are different units -> null with the reason, never a ratio of 0.067
        cot, bra = "B3 COTAHIST (manual)", "brapi"
        b = bars([30] * 21, volumes=[30e6] * 20 + [2e6], sources=[cot] * 20 + [bra])
        for tok in ("VOL:20:2:1", "VOLZ:20:2:1"):
            _, c = one(b, tok)
            self.assertIsNone(c["matched"], tok)
            self.assertEqual(c["missing"], ["mixed volume sources"])
            self.assertIn("different sources", c["reason"]["en"])
            vals = {v["en"]: v["v"] for v in c["values"]}
            self.assertIsNone(vals["prior 20 avg"])  # no cross-unit average is shown either
        # the reverse (brapi history, a COTAHIST bar today) would inflate the ratio ~30×: null as well
        b = bars([30] * 21, volumes=[1e6] * 20 + [30e6], sources=[bra] * 20 + [cot])
        _, c = one(b, "VOL:20:2:1")
        self.assertIsNone(c["matched"])
        # once the window is all one source the ratio is computed again
        b = bars([30] * 42, volumes=[30e6] * 20 + [1e6] * 21 + [2e6], sources=[cot] * 20 + [bra] * 22)
        _, c = one(b, "VOL:20:2:1")
        self.assertIs(c["matched"], True)
        self.assertEqual({v["en"]: v["v"] for v in c["values"]}["× avg"], 2)
        # a source change outside the window does not matter
        _, c = one(b, "VOL:20:2:1", asof=b[40]["date"])
        self.assertIs(c["matched"], False)

    def test_mixed_sources_in_a_run_are_noted(self):
        cot, bra = "B3 COTAHIST (manual)", "brapi"
        b = bars([30] * 21, volumes=[30e6] * 20 + [2e6], sources=[cot] * 20 + [bra])
        d = S.run(S.parse_conds("VOLX"), "and", tickers_raw="AAAA3", prices_fn=_fake_prices({"AAAA3": b}))
        self.assertIsNone(d["rows"][0]["matched"])
        self.assertTrue(any("different sources" in n["en"] for n in d["notes"]))

    def test_missing_volume_is_null_with_the_field_named(self):
        b = bars([10] * 21, volumes=[100] * 20 + [None])
        r, c = one(b, "VOL:20:2:1")
        self.assertIsNone(c["matched"])
        self.assertIn("Volume", c["missing"])
        self.assertFalse(c["short_history"])
        self.assertIn("missing data", c["reason"]["en"])
        self.assertIsNone(r["matched"])


class GapTest(unittest.TestCase):
    def test_gap_up_and_down(self):
        b = bars([10] * 5 + [10.5], opens=[10] * 5 + [10.3])
        _, c = one(b, "GAPUP:2:1")
        self.assertIs(c["matched"], True)
        self.assertAlmostEqual({v["en"]: v["v"] for v in c["values"]}["Gap"], 0.03)
        _, c = one(b, "GAPUP:5:1")
        self.assertIs(c["matched"], False)
        b = bars([10] * 5 + [9.6], opens=[10] * 5 + [9.7])
        _, c = one(b, "GAPDN:2:1")
        self.assertIs(c["matched"], True)

    def test_gap_exactly_at_the_threshold_counts_both_ways(self):
        # 10.2 / 10 − 1 = 0.020000000000000018 and 9.8 / 10 − 1 = −0.019999999999999907: both are exactly 2 %
        _, c = one(bars([10] * 5 + [10.3], opens=[10] * 5 + [10.2]), "GAPUP:2:1")
        self.assertIs(c["matched"], True)
        _, c = one(bars([10] * 5 + [9.7], opens=[10] * 5 + [9.8]), "GAPDN:2:1")
        self.assertIs(c["matched"], True)
        _, c = one(bars([10] * 5 + [9.7], opens=[10] * 5 + [9.81]), "GAPDN:2:1")
        self.assertIs(c["matched"], False)

    def test_ex_dividend_drop_is_not_a_gap(self):
        # 0.50 dividend: the previous close restated to today's basis is 9.50, the open 9.60 is +1.05 %, not −4 %
        b = bars([10] * 5 + [9.6], opens=[10] * 5 + [9.6], adj=[9.5] * 5 + [9.6])
        _, c = one(b, "GAPDN:2:1")
        self.assertIs(c["matched"], False)
        self.assertAlmostEqual({v["en"]: v["v"] for v in c["values"]}["prev close"], 9.5)

    def test_missing_open_is_null(self):
        b = bars([10] * 5 + [10.5], opens=[10] * 5 + [None])
        _, c = one(b, "GAPUP:2:1")
        self.assertIsNone(c["matched"])
        self.assertIn("Open", c["missing"])


def _us_split(ratio: float = 10.0, n_before: int = 260, n_after: int = 5, mark: bool = True) -> list[dict]:
    """A US (Tiingo) history with a ratio:1 split on bar n_before: closes and volumes as traded, split_adj = the later
    splits (markets.prices' shape), adj_close in today's shares (Tiingo's adjClose). The underlying value drifts up
    0.1 % a session, so in today's shares nothing happens on the split day."""
    out, ds = [], _days(n_before + n_after)
    for i, d in enumerate(ds):
        k = ratio if i < n_before else 1.0
        today = 100.0 * 1.001 ** i                    # in today's shares
        b = {"date": d, "open": today * k, "high": today * k * 1.005, "low": today * k * 0.995, "close": today * k,
             "volume": (1000.0 + 50.0 * (i % 7)) / k, "adj_close": today, "source": "Tiingo"}
        if k != 1.0 and mark:
            b["split_adj"] = k
        out.append(b)
    return out


class SplitTest(unittest.TestCase):
    """A US split is a change of units, not a price move: no crash, new low, cross or volume spike (F-W1 #1)."""

    TOKENS = ("LOW:252:CLOSE:1", "LOW:252:LOW:1", "XB:CLOSE:SMA200:1", "XB:CLOSE:EMA50:1", "RSIDN:14:70:1",
              "VOL:20:2:1", "VOLZ:20:2:1", "GAPDN:2:1", "BELOW:CLOSE:SMA200")

    def test_us_split_day_fires_nothing(self):
        b = _us_split()
        split_day = b[260]["date"]
        for tok in self.TOKENS:
            with self.subTest(tok=tok):
                _, c = one(b, tok, asof=split_day)
                self.assertIs(c["matched"], False, c)
        r, c = one(b, "ABOVE:CLOSE:SMA200", asof=split_day)
        self.assertIs(c["matched"], True)
        self.assertAlmostEqual(r["close"], 100.0 * 1.001 ** 260)       # in today's shares
        vals = {v["en"]: v["v"] for v in c["values"]}
        self.assertLess(abs(vals["SMA200"] / r["close"] - 1), 0.15, vals)   # no ×10 pre-split closes left in the SMA

    def test_as_traded_bars_without_split_adj_would_fire(self):
        # Control: the same history without split_adj (what the screen read before the fix) shows the false signals.
        b = _us_split(mark=False)
        split_day = b[260]["date"]
        for tok in ("LOW:252:CLOSE:1", "XB:CLOSE:SMA200:1", "VOL:20:2:1"):
            with self.subTest(tok=tok):
                _, c = one(b, tok, asof=split_day)
                self.assertIs(c["matched"], True)

    def test_split_factor_rule(self):
        self.assertEqual(S.split_factor({"close": 400.0, "split_adj": 4.0}), 4.0)
        self.assertEqual(S.split_factor({"close": 10.0, "close_raw": 40.0, "split_adj": 4.0}), 1.0)  # B3, restated
        self.assertEqual(S.split_factor({"close": 10.0}), 1.0)
        for bad in (None, 0, -2.0, float("nan"), True, "4"):
            self.assertEqual(S.split_factor({"close": 10.0, "split_adj": bad}), 1.0)
        p = S.Packed([{"date": "2024-01-02", "open": 400.0, "high": 404.0, "low": 396.0, "close": 400.0,
                       "volume": 250.0, "adj_close": 99.0, "split_adj": 4.0, "source": "Tiingo"},
                      {"date": "2024-01-03", "close": None, "volume": None, "split_adj": 4.0, "source": "Tiingo"}])
        self.assertEqual([p.cols[k][0] for k in ("open", "high", "low", "close", "volume", "adj_close")],
                         [100.0, 101.0, 99.0, 100.0, 1000.0, 99.0])
        self.assertTrue(all(x != x for x in (p.cols["close"][1], p.cols["volume"][1])))   # missing stays missing
        self.assertEqual(p.split_bars, 2)

    def test_salt_rule_on_a_us_split_does_not_fire(self):
        rule = {"ticker": "NVDA.US", "words": "OR LOW:252:CLOSE:1 XB:CLOSE:SMA200:1 VOL:20:2:1"}
        b = _us_split(n_after=1)                         # the split session is today's bar
        hit, value, _, detail = S.evaluate_rule(rule, b[-1]["date"], _fake_prices({"NVDA.US": b}))
        self.assertFalse(hit)
        self.assertIs(detail["matched"], False)
        self.assertAlmostEqual(value, 100.0 * 1.001 ** 260)
        raw = _us_split(n_after=1, mark=False)           # control: as-traded bars alone would alert
        hit, *_ = S.evaluate_rule(rule, raw[-1]["date"], _fake_prices({"NVDA.US": raw}))
        self.assertTrue(hit)


class AsOfAndHistoryTest(unittest.TestCase):
    def test_asof_uses_only_data_up_to_it(self):
        base = [10] * 10 + [9] * 5 + [12]
        later = [30, 1, 50, 0.5]  # wild bars after the as-of date
        b1, b2 = bars(base), bars(base + later)
        asof = b1[-1]["date"]
        r1 = S.screen_bars(b1, S.parse_conds("XA:CLOSE:SMA5:1,VOL:5:2:1,RSIUP:3:30:1"), "or")
        r2 = S.screen_bars(b2, S.parse_conds("XA:CLOSE:SMA5:1,VOL:5:2:1,RSIUP:3:30:1"), "or", asof)
        self.assertEqual(r1, r2)
        self.assertEqual(r2["bar_date"], asof)
        # an as-of date between sessions (a weekend) takes the last session before it
        sat = (date.fromisoformat(asof) + timedelta(days=(5 - date.fromisoformat(asof).weekday()) % 7 or 7)).isoformat()
        r3 = S.screen_bars(bars(base + later[:0]), S.parse_conds("XA:CLOSE:SMA5:1"), "and", sat)
        self.assertEqual(r3["bar_date"], asof)

    def test_asof_before_the_event_does_not_see_it(self):
        b = bars([10] * 10 + [9] * 5 + [12])
        r, c = one(b, "XA:CLOSE:SMA5:5", asof=b[14]["date"])
        self.assertIs(c["matched"], False)
        r, c = one(b, "XA:CLOSE:SMA5:5")
        self.assertIs(c["matched"], True)

    def test_asof_before_any_bar(self):
        r, _ = one(bars([10] * 5), "MA200", asof="2000-01-01")
        self.assertIn("error", r)

    def test_insufficient_history_is_null_never_false(self):
        b = bars([10 + (i % 3) for i in range(62)])
        r, c = one(b, "XA:CLOSE:SMA200:1")
        self.assertIsNone(c["matched"])
        self.assertTrue(c["short_history"])
        self.assertIn("62", c["reason"]["en"])
        self.assertIn("201", c["reason"]["en"])
        self.assertIsNone(r["matched"])
        r, c = one(b, "HIGH:252:CLOSE:1")
        self.assertIsNone(c["matched"])

    def test_short_history_but_event_found_is_true(self):
        # a 10-session window reaching before the first bar: the hit inside it still decides
        b = bars([10] * 6 + [9] * 5 + [12])
        _, c = one(b, "XA:CLOSE:SMA5:20")
        self.assertIs(c["matched"], True)

    def test_missing_close_bars_are_not_sessions_but_flag_the_result(self):
        # as on CHART (which drops bars without a close before its studies) the bar is not a session; inside the
        # look-back it makes the result partial and is named, never silent
        b = bars([10] * 10 + [9] * 5 + [None, 12])
        r, c = one(b, "XA:CLOSE:SMA5:1")
        self.assertEqual(r["sessions"], 16)
        self.assertIs(c["matched"], True)
        self.assertTrue(r["partial"])
        self.assertEqual(r["gaps"], [b[15]["date"]])
        self.assertIn(f"close {b[15]['date']}", r["missing"])
        # outside the look-back it changes nothing
        b = bars([10, None] + [10] * 8 + [9] * 5 + [12])
        r, _ = one(b, "XA:CLOSE:SMA5:1")
        self.assertFalse(r["partial"])
        self.assertEqual(r["gaps"], [])
        # a later missing close is not read on an earlier as-of date
        b = bars([10] * 10 + [9] * 5 + [12, None])
        r, _ = one(b, "XA:CLOSE:SMA5:1", asof=b[15]["date"])
        self.assertEqual(r["gaps"], [])


class LogicTest(unittest.TestCase):
    def test_kleene_tables(self):
        T, F, N = ({"matched": True}, {"matched": False}, {"matched": None})
        self.assertIs(S.combine([T, T], "and"), True)
        self.assertIs(S.combine([T, F], "and"), False)
        self.assertIs(S.combine([N, F], "and"), False)
        self.assertIsNone(S.combine([T, N], "and"))
        self.assertIs(S.combine([F, T], "or"), True)
        self.assertIs(S.combine([N, T], "or"), True)
        self.assertIs(S.combine([F, F], "or"), False)
        self.assertIsNone(S.combine([F, N], "or"))

    def test_and_or_on_bars_with_partial_flag(self):
        b = bars([10] * 10 + [9] * 5 + [12], volumes=[100] * 15 + [400])
        r = S.screen_bars(b, S.parse_conds("XA:CLOSE:SMA5:1,VOL:5:3:1"), "and")
        self.assertIs(r["matched"], True)
        self.assertEqual(r["date"], b[-1]["date"])
        self.assertFalse(r["partial"])
        r = S.screen_bars(b, S.parse_conds("XA:CLOSE:SMA5:1,VOL:5:5:1"), "and")
        self.assertIs(r["matched"], False)
        r = S.screen_bars(b, S.parse_conds("XA:CLOSE:SMA5:1,MA200"), "and")
        self.assertIsNone(r["matched"])
        r = S.screen_bars(b, S.parse_conds("XA:CLOSE:SMA5:1,MA200"), "or")
        self.assertIs(r["matched"], True)
        self.assertTrue(r["partial"])
        self.assertIn("SMA200", r["missing"])

    def test_combined_date_is_the_latest_event(self):
        b = bars([10] * 10 + [9] * 5 + [12, 12.2], volumes=[100] * 16 + [400])
        r = S.screen_bars(b, S.parse_conds("XA:CLOSE:SMA5:3,VOL:5:3:1"), "and")
        self.assertIs(r["matched"], True)
        self.assertEqual(r["date"], b[-1]["date"])
        self.assertEqual(r["conds"][0]["date"], b[15]["date"])


def _fake_prices(table):
    def fn(t):
        if t not in table:
            raise LookupError(f"{t}: sem preços")
        return {"security": {"ticker": t, "name": f"{t} SA"}, "bars": table[t], "sources": ["test"], "errors": []}
    return fn


class RunTest(unittest.TestCase):
    def setUp(self):
        cross = bars([10] * 10 + [9] * 5 + [12])
        flat = bars([10] * 16)
        old = bars([10] * 10 + [9] * 4 + [12])  # one session behind the others
        short = bars([10, 11])
        self.table = {"AAAA3": cross, "BBBB4": flat, "CCCC3": old, "DDDD3": short, "EEEE3": cross}

    def test_universe_rows_order_session_and_stale(self):
        d = S.run(S.parse_conds("XA:CLOSE:SMA5:1"), "and", tickers_raw="BBBB4,AAAA3,CCCC3,DDDD3,ZZZZ3,EEEE3",
                  prices_fn=_fake_prices(self.table))
        self.assertEqual([r["ticker"] for r in d["rows"]], ["AAAA3", "EEEE3", "CCCC3", "DDDD3", "BBBB4", "ZZZZ3"])
        by = {r["ticker"]: r for r in d["rows"]}
        self.assertEqual(d["session"], self.table["AAAA3"][-1]["date"])
        self.assertTrue(by["CCCC3"]["stale"])
        self.assertFalse(by["AAAA3"]["stale"])
        self.assertIs(by["CCCC3"]["matched"], True)  # evaluated on its own last bar, flagged stale
        self.assertIsNone(by["DDDD3"]["matched"])
        self.assertIn("error", by["ZZZZ3"])
        self.assertEqual(d["counts"], {"matched": 3, "unknown": 1, "no": 1, "errors": 1, "total": 6})
        self.assertEqual(d["universe"]["kind"], "list")
        self.assertFalse(d["universe"]["truncated"])
        self.assertTrue(d["assumptions"])
        self.assertIn("test", d["source"])
        self.assertEqual(d["spec"], "AND XA:CLOSE:SMA5:1")
        self.assertTrue(any("stale" in n["en"] or "without a bar" in n["en"] for n in d["notes"]))

    def test_truncation_is_reported(self):
        with mock.patch.object(S, "MAX_TICKERS", 2):
            d = S.run(S.parse_conds("VOLX"), "and", tickers_raw="AAAA3,BBBB4,CCCC3", prices_fn=_fake_prices(self.table))
        self.assertTrue(d["universe"]["truncated"])
        self.assertEqual((d["universe"]["requested"], d["universe"]["count"]), (3, 2))
        self.assertTrue(any("truncated" in n["en"] for n in d["notes"]))

    def test_index_universe(self):
        memb = {"index": "IBOV", "name": "Ibovespa", "date": "2026-11-09", "source": "B3", "stale": False,
                "rows": [{"ticker": "AAAA3"}, {"ticker": "BBBB4"}]}
        with mock.patch("personalbb_worker.members.members", return_value=memb):
            d = S.run(S.parse_conds("XA:CLOSE:SMA5:1"), "or", index="ibov", prices_fn=_fake_prices(self.table))
        self.assertEqual(d["universe"]["kind"], "index")
        self.assertEqual(d["universe"]["code"], "IBOV")
        self.assertEqual(d["universe"]["portfolio_date"], "2026-11-09")
        self.assertEqual(d["counts"]["total"], 2)
        with self.assertRaises(ValueError):
            S.run(S.parse_conds("VOLX"), "and", index="NOPE", prices_fn=_fake_prices(self.table))
        with self.assertRaises(ValueError):
            S.run(S.parse_conds("VOLX"), "and", prices_fn=_fake_prices(self.table))

    def test_handler_validation_and_memo(self):
        with self.assertRaises(ValueError):
            S.h_tscr({"conds": "MA200", "tickers": "AAAA3", "asof": "10/11/2026"})
        with self.assertRaises(ValueError):
            S.h_tscr({"conds": "MA200", "tickers": "AAAA3", "logic": "nand"})
        self.assertIsNone(S._asof("2999-01-01"))  # a future date = the latest session
        self.assertEqual(S._asof("2024-03-01"), "2024-03-01")
        calls = []

        def counting(t):
            calls.append(t)
            return _fake_prices(self.table)(t)
        S._memo.clear()
        with mock.patch.object(S, "_prices", counting):
            S.h_tscr({"conds": "XA:CLOSE:SMA5:1", "tickers": "AAAA3"})
            S.h_tscr({"conds": "VOL:5:2:1", "tickers": "AAAA3"})
            S.h_tscr({"conds": "MA200,GOLDEN", "tickers": "AAAA3", "asof": "2024-01-10"})
            self.assertEqual(calls, ["AAAA3"])  # memoised per ticker, whatever the conditions and the as-of date
            S.h_tscr({"conds": "VOL:5:2:1", "tickers": "AAAA3", "refresh": "1"})
            self.assertEqual(calls, ["AAAA3", "AAAA3"])
        S._memo.clear()

    def test_whole_history_is_loaded_like_chart(self):
        seen = []

        def h_prices(q, ticker):
            seen.append((dict(q), ticker))
            return {"security": {"ticker": ticker}, "bars": self.table["AAAA3"], "sources": ["test"]}
        with mock.patch("personalbb_worker.app.h_prices", h_prices):
            S._prices("AAAA3")
        self.assertEqual(seen, [({}, "AAAA3")])  # no years trim: the payload CHART gets from /api/prices/<id>

    def test_ema_does_not_depend_on_the_asof_date_or_the_conditions(self):
        # the EMA is seeded on the first stored bar: its value on a past session is the full-series value there,
        # whether the screen runs as of that session or later, alone or with deeper conditions
        closes = [10 + ((i * 7) % 11) * 0.3 for i in range(120)]
        b = bars(closes)
        full = techind.ema(closes, 21)
        i = 90
        for asof, token in ((b[i]["date"], "ABOVE:CLOSE:EMA21"), (b[i]["date"], "ABOVE:CLOSE:EMA21,HIGH:100")):
            r = S.screen_bars(b, S.parse_conds(token), "and", asof)
            self.assertEqual({v["en"]: v["v"] for v in r["conds"][0]["values"]}["EMA21"], full[i])

    def test_memo_is_bounded_by_bars(self):
        S._memo.clear()
        with mock.patch.object(S, "MEMO_MAX_BARS", 40), \
                mock.patch.object(S, "_prices", lambda t: _fake_prices(self.table)(t)):
            S.load("AAAA3")  # 16 bars
            S.load("BBBB4")  # 16
            S.load("EEEE3")  # 16 -> 48 > 40: the oldest goes
        self.assertEqual(set(S._memo), {"BBBB4", "EEEE3"})
        S._memo.clear()

    def test_raw_cotahist_units_ingested_at_and_warnings(self):
        b = [dict(x, ingested_at="2024-01-22T20:00:00+00:00") for x in self.table["AAAA3"]]
        b2 = [dict(x, ingested_at="2024-01-22T21:00:00+00:00") for x in self.table["EEEE3"]]

        def fn(t):
            return {"security": {"ticker": t}, "bars": b if t == "AAAA3" else b2, "sources": ["test"], "errors": [],
                    "cotahist_units": "raw" if t == "AAAA3" else "current",
                    "stale_reason": "brapi: falha ao atualizar" if t == "EEEE3" else None}
        d = S.run(S.parse_conds("XA:CLOSE:SMA5:1"), "and", tickers_raw="AAAA3,EEEE3", prices_fn=fn)
        by = {r["ticker"]: r for r in d["rows"]}
        self.assertTrue(by["AAAA3"]["raw_units"])
        self.assertFalse(by["EEEE3"]["raw_units"])
        self.assertTrue(any("not restated for splits" in n["en"] for n in d["notes"]))
        self.assertEqual(d["ingested_at"], "2024-01-22T20:00:00+00:00")  # the oldest of the names' newest fetch
        self.assertEqual(by["EEEE3"]["warnings"], ["brapi: falha ao atualizar"])
        self.assertTrue(d["stale"])

    def test_catalogue_route(self):
        d = S.h_conditions({})
        self.assertEqual(d["headline"], ["MA200", "BRK52", "RSI", "VOLX"])
        keys = {p["key"] for p in d["presets"]}
        self.assertTrue(set(d["headline"]) <= keys)
        for c in d["conditions"]:  # every code parses with its defaults
            self.assertEqual(S.parse_cond(c["code"])["code"], c["code"])
        self.assertEqual({p for p, _ in S.ROUTES_GET}, {r"^/api/tscr$", r"^/api/tscr/conditions$"})


class SaltHookTest(unittest.TestCase):
    def test_fires_on_the_event_session_only(self):
        b = bars([10] * 10 + [9] * 5 + [12])
        today = b[-1]["date"]
        fn = _fake_prices({"AAAA3": b})
        hit, value, msg, detail = S.evaluate_rule({"ticker": "AAAA3", "words": "XA:CLOSE:SMA5:3"}, today, fn)
        self.assertTrue(hit)
        self.assertEqual(value, 12)
        self.assertIn("AAAA3", msg)
        self.assertEqual(detail["spec"], "AND XA:CLOSE:SMA5:3")
        self.assertEqual(detail["date"], today)
        # the same rule a day later: still true within 3 sessions, but the event was yesterday -> no alert
        b2 = bars([10] * 10 + [9] * 5 + [12, 12.5])
        hit, *_ = S.evaluate_rule({"ticker": "AAAA3", "words": "XA:CLOSE:SMA5:3"}, b2[-1]["date"], _fake_prices({"AAAA3": b2}))
        self.assertFalse(hit)
        # stale data (the last bar is not today's) never fires
        hit, *_ = S.evaluate_rule({"ticker": "AAAA3", "words": "XA:CLOSE:SMA5:3"}, "2099-01-01", fn)
        self.assertFalse(hit)

    def test_default_path_reads_fresh_bars_not_the_screen_memo(self):
        old = bars([10] * 16)
        new = bars([10] * 10 + [9] * 5 + [12])
        S._memo.clear()
        S._memo["AAAA3"] = (9e18, S._slim({"bars": old}))
        with mock.patch.object(S, "_prices", lambda t: {"security": {"ticker": t}, "bars": new, "sources": ["test"]}):
            hit, _, _, detail = S.evaluate_rule({"ticker": "AAAA3", "words": "XA:CLOSE:SMA5:1"}, new[-1]["date"])
        S._memo.clear()
        self.assertTrue(hit)
        self.assertIn("message_en", detail)

    def test_state_rule_and_errors(self):
        b = bars([10] * 9 + [11])
        hit, *_ = S.evaluate_rule({"ticker": "AAAA3", "words": "ABOVE:CLOSE:SMA5"}, b[-1]["date"], _fake_prices({"AAAA3": b}))
        self.assertTrue(hit)
        with self.assertRaises(ValueError):
            S.evaluate_rule({"ticker": "AAAA3", "words": "NOPE"}, None, _fake_prices({"AAAA3": b}))
        with self.assertRaises(LookupError):
            S.evaluate_rule({"ticker": "AAAA3", "words": "MA200"}, None, _fake_prices({"AAAA3": []}))


if __name__ == "__main__":
    unittest.main()
