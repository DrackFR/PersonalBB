"""ERNM: reaction-session alignment for after-close vs before-open releases, the implied move on a hand-built chain,
the event-vol decomposition, stats / hit ratio, and the route end to end with ERN mocked (DEMO3 fixture chain, bars
built by hand) — missing data stays null."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import math
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, earnmove, events, fixtures, options

#           Thu 05      Fri 06      Mon 09      Tue 10      Wed 11
DATES = ["2026-11-05", "2026-11-06", "2026-11-09", "2026-11-10", "2026-11-11"]
OPENS = [10.0, 10.1, 11.0, 10.8, 10.0]
CLOSES = [10.0, 10.2, 10.9, 10.5, 10.4]


class AlignTest(unittest.TestCase):
    def test_after_close_reacts_next_session(self):
        a = earnmove.align(DATES, OPENS, CLOSES, "2026-11-06", "amc")   # Friday evening
        self.assertEqual((a["base_date"], a["day0"]), ("2026-11-06", "2026-11-09"))
        self.assertAlmostEqual(a["move"], 10.9 / 10.2 - 1)
        self.assertAlmostEqual(a["gap"], 11.0 / 10.2 - 1)

    def test_before_open_reacts_same_session(self):
        a = earnmove.align(DATES, OPENS, CLOSES, "2026-11-06", "bmo")
        self.assertEqual((a["base_date"], a["day0"]), ("2026-11-05", "2026-11-06"))
        self.assertAlmostEqual(a["move"], 10.2 / 10.0 - 1)
        self.assertAlmostEqual(a["gap"], 10.1 / 10.0 - 1)
        d = earnmove.align(DATES, OPENS, CLOSES, "2026-11-06", "dmh")
        self.assertEqual((d["base_date"], d["day0"]), ("2026-11-05", "2026-11-06"))

    def test_weekend_release(self):
        # filed on Saturday: after close -> base Friday, day 0 Monday; before open -> the same
        for tm in ("amc", "bmo"):
            a = earnmove.align(DATES, OPENS, CLOSES, "2026-11-07", tm)
            self.assertEqual((a["base_date"], a["day0"]), ("2026-11-06", "2026-11-09"), tm)

    def test_missing_sessions_are_null(self):
        a = earnmove.align(DATES, OPENS, CLOSES, "2026-11-11", "amc")
        self.assertIsNone(a["move"])
        self.assertEqual(a["note"]["pt"], "dia 0 ainda não negociado")
        self.assertEqual(a["note"]["en"], "day 0 not traded yet")
        a = earnmove.align(DATES, OPENS, CLOSES, "2026-11-05", "bmo")
        self.assertIsNone(a["move"])
        a = earnmove.align(DATES, [None] * 5, CLOSES, "2026-11-06", "amc")
        self.assertIsNone(a["gap"])
        self.assertIsNotNone(a["move"])
        hole = ["2026-10-01", "2026-11-09"]
        a = earnmove.align(hole, [1, 1], [1, 2], "2026-10-01", "amc")
        self.assertIsNone(a["move"])
        self.assertIn("lacuna", a["note"]["pt"])

    def test_reaction_day_upcoming(self):
        # Friday after the close -> Monday; B3 holiday 2026-11-20 (Consciência Negra) is skipped
        self.assertEqual(earnmove.reaction_day("BR", date(2026, 11, 6), "amc"), (date(2026, 11, 6), date(2026, 11, 9)))
        self.assertEqual(earnmove.reaction_day("BR", date(2026, 11, 19), "amc"), (date(2026, 11, 19), date(2026, 11, 23)))
        self.assertEqual(earnmove.reaction_day("BR", date(2026, 11, 9), "bmo"), (date(2026, 11, 6), date(2026, 11, 9)))
        # US: Thanksgiving 2026-11-26
        self.assertEqual(earnmove.reaction_day("US", date(2026, 11, 25), "amc"), (date(2026, 11, 25), date(2026, 11, 27)))


def row(side, K, px, expiry="2026-12-18", iv=0.3):
    return {"symbol": f"{side}{K}", "side": side, "strike": float(K), "expiry": expiry, "price_used": px,
            "price_basis": "close" if px is not None else None, "iv": iv if px is not None else None,
            "iv_source": "own", "bid": None, "ask": None, "quote_date": "2026-11-10", "oi": 100.0, "vol_session": 10.0,
            "age_du": 0, "spread_pct": 0.05}


class ImpliedMoveTest(unittest.TestCase):
    def test_hand_built_chain(self):
        rows = [row("call", 95, 7.0), row("put", 95, 2.0), row("call", 100, 4.0), row("put", 100, 3.5),
                row("call", 105, 1.8), row("put", 105, None), row("call", 110, 0.5)]
        st = earnmove.straddle(rows, "2026-12-18", 101.0)
        self.assertEqual(st["atm_strike"], 100.0)
        self.assertAlmostEqual(st["straddle"], 7.5)
        self.assertAlmostEqual(st["implied_move"], 7.5 / 101)
        # 105 has no put price: the interpolation brackets need both sides -> [100, ?] has no upper -> none
        self.assertIsNone(st["straddle_interp"])
        rows[5] = row("put", 105, 6.0)
        st = earnmove.straddle(rows, "2026-12-18", 101.0)
        self.assertEqual(st["interp_strikes"], [100.0, 105.0])
        self.assertAlmostEqual(st["straddle_interp"], 7.5 + (7.8 - 7.5) * 1 / 5)
        self.assertAlmostEqual(st["implied_move_interp"], st["straddle_interp"] / 101)

    def test_no_priced_pair_is_null(self):
        st = earnmove.straddle([row("call", 100, 4.0), row("put", 100, None)], "2026-12-18", 100.0)
        self.assertIsNone(st["straddle"])
        self.assertIsNone(st["implied_move"])
        self.assertIsNotNone(st["reason"])

    def test_event_vol(self):
        d = 1 / 252
        # pre/post: base 30% to the pre-event expiry, 40% to the post-event one (T1 = 20 sessions)
        T1 = 20 / 252
        ev = earnmove.event_vol(0.30, 5 / 252, 0.40, T1, True)
        var = 0.40 ** 2 * T1 - 0.30 ** 2 * (T1 - d)
        self.assertAlmostEqual(ev["sigma_event"], math.sqrt(var))
        self.assertAlmostEqual(ev["expected_abs_move"], math.sqrt(var) * math.sqrt(2 / math.pi))
        # two post: build IVs from a known base 25% and event sd 5%
        b, se = 0.25, 0.05
        T1, T2 = 10 / 252, 30 / 252
        s1 = math.sqrt((b * b * (T1 - d) + se * se) / T1)
        s2 = math.sqrt((b * b * (T2 - d) + se * se) / T2)
        ev = earnmove.event_vol(s1, T1, s2, T2, False)
        self.assertAlmostEqual(ev["base_vol"], b)
        self.assertAlmostEqual(ev["sigma_event"], se)
        # an inverted curve that prices no jump -> null with a reason, never zero
        ev = earnmove.event_vol(0.40, T1, 0.30, T1 * 3, True)
        self.assertIsNone(ev["sigma_event"])
        self.assertIsNotNone(ev["reason"])
        self.assertIsNone(earnmove.event_vol(None, T1, 0.3, T2, False)["sigma_event"])

    def test_stats_and_hit_ratio(self):
        moves = [0.05, -0.02, 0.08, -0.10, 0.01]
        st = earnmove.move_stats(moves)
        self.assertAlmostEqual(st["mean_abs"], 0.052)
        self.assertAlmostEqual(st["median_abs"], 0.05)
        self.assertAlmostEqual(st["p90_abs"], 0.08 + (0.10 - 0.08) * 0.6)
        self.assertAlmostEqual(st["up"], 0.6)
        c = earnmove.compare(moves, 0.06, 0.03)
        self.assertAlmostEqual(c["hit_ratio"], 2 / 5)
        self.assertAlmostEqual(c["ratio"], 0.06 / 0.052)
        self.assertAlmostEqual(c["hit_ratio_event"], 3 / 5)
        c = earnmove.compare(moves, None)
        self.assertIsNone(c["hit_ratio"])
        self.assertIsNone(earnmove.move_stats([])["mean_abs"])


class HistoryTest(unittest.TestCase):
    BARS = [(d, o, None, None, c) for d, o, c in zip(DATES, OPENS, CLOSES)]

    def test_per_release_timing_and_alt(self):
        rel = [{"release": "2026-11-06", "kind": "ITR", "timing": "amc"}, {"release": "2026-11-11", "kind": "ITR"}]
        h = earnmove.history_moves(self.BARS, rel, "amc", "BR", 8, date(2026, 11, 12), implied=0.05)
        self.assertEqual([x["release"] for x in h], ["2026-11-11", "2026-11-06"])
        last = h[1]
        self.assertAlmostEqual(last["move"], 10.9 / 10.2 - 1)
        self.assertAlmostEqual(last["move_alt"], 10.2 / 10.0 - 1)   # the before-open reading
        self.assertTrue(last["exceeded"])
        self.assertIsNone(h[0]["move"])          # day 0 not traded yet
        self.assertIsNone(h[0]["exceeded"])
        us = earnmove.history_moves(self.BARS, [{"release": "2026-11-06", "timing": "bmo"}], None, "US", 8,
                                    date(2026, 11, 12))
        self.assertEqual(us[0]["day0"], "2026-11-06")
        self.assertNotIn("move_alt", us[0])


class RouteTest(unittest.TestCase):
    """ERN mocked, DEMO3 fixture chain, hand-built bars."""

    def setUp(self):
        # Keep the November expiry between the option quotes and the fixed earnings date.
        clock = self.enterContext(mock.patch.object(fixtures, "date", wraps=date))
        clock.today.return_value = date(2026, 11, 13)
        fx = options.fixture_market()
        self.today = date.fromisoformat(fx["date"])
        self.exps = fx["expirations"]
        ern = {"ticker": "DEMO3", "market": "BR", "name": "Demo", "errors": [],
               "upcoming": [{"kind": "ITR", "date": "2026-11-25", "status": "oficial", "period": "3T26",
                             "source": "Calendário 2026 v1", "overdue": False},
                            {"kind": "CALL", "date": "2026-11-26", "status": "oficial"}],
               "history": [{"release": "2026-11-06", "kind": "ITR", "timing": "amc"}]}
        bars = [(d, o, None, None, c) for d, o, c in zip(DATES[:4], OPENS, CLOSES)]
        self._p = [mock.patch.object(config, "MODE", "fixtures"),
                   mock.patch.object(events, "h_ern_ticker", lambda q, t: ern),
                   mock.patch.object(earnmove, "_today", lambda: self.today),
                   mock.patch("personalbb_worker.volcones.ohlc_bars", lambda t: (bars, "FIXTURE (sintético)"))]
        for p in self._p:
            p.start()

    def tearDown(self):
        for p in self._p:
            p.stop()

    def test_end_to_end(self):
        v = earnmove.h_ernm({}, "DEMO3")
        nx = v["next"]
        self.assertEqual((nx["date"], nx["kind"], nx["confirmed"], nx["timing"]), ("2026-11-25", "ITR", True, "amc"))
        self.assertEqual(nx["reaction_day"], "2026-11-26")
        st = v["chain"]["straddle"]
        post = [e for e in self.exps if e > "2026-11-26"][0]
        self.assertEqual(st["expiry"], post)
        self.assertAlmostEqual(st["implied_move"], st["straddle"] / v["chain"]["spot"])
        self.assertEqual(v["event_vol"]["method"], "pre_post")
        self.assertEqual(len(v["history"]), 1)
        self.assertAlmostEqual(v["compare"]["hit_ratio"], 0.0 if abs(10.9 / 10.2 - 1) <= st["implied_move"] else 1.0)
        self.assertEqual(v["stats"]["close"]["n"], 1)
        json.dumps(v, allow_nan=False)

    def test_no_next_date_is_said(self):
        with mock.patch.object(events, "h_ern_ticker", lambda q, t: {"market": "BR", "upcoming": [], "history": []}):
            v = earnmove.h_ernm({}, "DEMO3")
        self.assertIsNone(v["next"])
        self.assertIsNone(v["chain"])
        self.assertTrue(any("date=" in e for e in v["errors"]))

    def test_override_date_and_timing(self):
        v = earnmove.h_ernm({"date": "2026-11-27", "timing": "bmo"}, "DEMO3")
        self.assertEqual(v["next"]["status"], "informada")
        self.assertEqual(v["next"]["reaction_day"], "2026-11-27")
        self.assertEqual(v["next"]["base_day"], "2026-11-26")
        with self.assertRaises(ValueError):
            earnmove.h_ernm({"timing": "noon"}, "DEMO3")

    def test_chain_after_the_base_session_is_post_event(self):
        """Before-the-open release on the chain session itself: base = the session before, day 0 = the chain session,
        so the quotes already price the results -> implied move and event vol null with the reason."""
        v = earnmove.h_ernm({"date": self.today.isoformat(), "timing": "bmo"}, "DEMO3")
        self.assertEqual(v["next"]["reaction_day"], self.today.isoformat())
        self.assertTrue(v["chain"]["post_event"])
        st = v["chain"]["straddle"]
        self.assertIsNone(st["straddle"])
        self.assertIsNone(st["implied_move"])
        self.assertIn("já está nos preços", st["reason"]["pt"])
        self.assertIsNone(v["event_vol"]["expected_abs_move"])
        self.assertIsNone(v["compare"]["implied"])
        self.assertIsNone(v["compare"]["hit_ratio"])
        # after the close on the chain session: base = that session, the chain predates the news
        w = earnmove.h_ernm({"date": self.today.isoformat(), "timing": "amc"}, "DEMO3")
        self.assertFalse(w["chain"]["post_event"])
        self.assertIsNotNone(w["chain"]["straddle"]["implied_move"])

    def test_no_expiry_after_event_keeps_history(self):
        v = earnmove.h_ernm({"date": "2027-06-01"}, "DEMO3")
        self.assertIsNone(v["chain"])
        self.assertIsNone(v["compare"]["implied"])
        self.assertIsNone(v["compare"]["hit_ratio"])
        self.assertEqual(v["stats"]["close"]["n"], 1)
        self.assertTrue(any("vencimento" in e for e in v["errors"]))


if __name__ == "__main__":
    unittest.main()
