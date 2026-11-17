"""MNEME (analogues.py): the feature kernels, the distance and the spaced selection, forward statistics and the
payload — offline, on synthetic series (loaders stubbed, no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import random
import re
import statistics
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import analogues as A


def synth(n=900, seed=3, ticker="TEST3", start="2020-01-02"):
    rnd = random.Random(seed)
    d0 = date.fromisoformat(start)
    dates, close, opens, vol = [], [], [], []
    c = 50.0
    k = 0
    while len(dates) < n:
        day = d0 + timedelta(days=k)
        k += 1
        if day.weekday() >= 5:
            continue
        prev = c
        c = max(1.0, c * math.exp(rnd.gauss(0.0003, 0.02)))
        dates.append(day.isoformat())
        opens.append(prev * (1 + rnd.gauss(0, 0.005)))
        close.append(c)
        vol.append(1e6 * math.exp(rnd.gauss(0, 0.3)))
    return {"ticker": ticker, "name": ticker, "dates": dates, "close": close, "open": opens, "volume": vol,
            "dividends": [], "source": "synthetic",
            "events": {"RES": [{"date": dates[i], "timing": "bmo", "subject": f"ITR {i}", "link": "https://example.org/x"}
                               for i in range(70, n, 63)],
                       "FR": [], "DIV": None}}


def opt(**kw):
    o = A.options({})
    o.update(kw)
    return o


class Kernels(unittest.TestCase):
    def test_pct_change_and_gap(self):
        c = [10.0, 11.0, 12.1, 0.0, 5.0]
        p = A.pct_change(c, 1)
        self.assertIsNone(p[0])
        self.assertAlmostEqual(p[1], 10.0)
        self.assertAlmostEqual(p[2], 10.0)
        self.assertIsNone(A.pct_change(c, 1)[4])                      # base 0 → None, never a number
        g = A.gap_pct([None, 10.5, None, 1.0, 1.0], c)
        self.assertIsNone(g[0])
        self.assertAlmostEqual(g[1], 5.0)
        self.assertIsNone(g[2])                                       # no open

    def test_dist_high_matches_brute_force(self):
        rnd = random.Random(1)
        c = [50 + rnd.gauss(0, 5) for _ in range(400)]
        got = A.dist_high(c, 30)
        for i, v in enumerate(got):
            if i < 29:
                self.assertIsNone(v)
            else:
                self.assertAlmostEqual(v, (c[i] / max(c[i - 29:i + 1]) - 1) * 100)
                self.assertLessEqual(v, 1e-12)

    def test_realised_vol(self):
        rnd = random.Random(2)
        c = [100.0]
        for _ in range(60):
            c.append(c[-1] * math.exp(rnd.gauss(0, 0.01)))
        rv = A.realised_vol(c, 20)
        self.assertIsNone(rv[19])
        lr = [math.log(c[i] / c[i - 1]) for i in range(1, len(c))]
        self.assertAlmostEqual(rv[30], statistics.stdev(lr[10:30]) * math.sqrt(252) * 100)

    def test_trailing_rank_and_percentile(self):
        x = [float(i) for i in range(10)]
        r = A.trailing_rank(x, 4, 2)
        self.assertIsNone(r[0])
        self.assertEqual(r[1], 100.0)
        self.assertEqual(r[9], 100.0)                                 # rising series: always the top
        self.assertEqual(A.trailing_rank([3.0, 2.0, 1.0], 3, 1), [100.0, 50.0, 100.0 / 3])
        self.assertEqual(A.percentile_of([1.0, None, 3.0, 2.0], 3, 2.0), 100.0 * 2 / 3)
        self.assertIsNone(A.percentile_of([1.0], 0, None))

    def test_volume_ratio(self):
        v = [100.0] * 20 + [200.0, None]
        r = A.volume_ratio(v, 20, 10)
        self.assertAlmostEqual(r[20], math.log(2))
        self.assertIsNone(r[21])                                      # no volume today
        self.assertIsNone(A.volume_ratio([None] * 25, 20)[22])

    def test_scale_and_z(self):
        m, sd = A.scale([1.0, 2.0, 3.0, None], 3, 3)
        self.assertEqual((m, sd), (2.0, 1.0))
        self.assertEqual(A.scale([1.0, 1.0, 1.0], 2, 3), (None, None))   # no variation: undefined
        self.assertEqual(A.zcol([1.0, None, 3.0], 2.0, 1.0), [-1.0, None, 1.0])
        self.assertEqual(A.zcol([1.0], None, None), [None])

    def test_distances(self):
        zs = [[0.0, 1.0, None, 3.0], [0.0, 0.0, 0.0, 0.0]]
        flags = [[1, 0, 1, 1]]
        # hard: different flags excluded; missing feature excluded
        d = A.distances(zs, [0.0, 0.0], flags, [1], "hard")
        self.assertEqual(d[0], 0.0)
        self.assertIsNone(d[1])
        self.assertIsNone(d[2])
        self.assertAlmostEqual(d[3], math.sqrt(9 / 2))
        # soft: a differing flag adds the penalty
        d = A.distances(zs, [0.0, 0.0], flags, [1], "soft", 4.0)
        self.assertAlmostEqual(d[1], math.sqrt((1 + 4) / 2))
        # off, and a feature missing today is dropped
        d = A.distances(zs, [None, 0.0], flags, [], "off")
        self.assertEqual(d, [0.0, 0.0, 0.0, 0.0])
        # unknown flag (None) makes the row not comparable unless off
        self.assertIsNone(A.distances(zs, [0.0, 0.0], [[None, 0, 1, 1]], [1], "soft")[0])
        self.assertEqual(A.distances(zs, [None, None], flags, [1], "hard"), [None] * 4)

    def test_pick_spaced(self):
        dist = [0.1, 0.2, 0.3, 0.4, 0.5, None]
        group = [0, 0, 1, 0, 0, 0]
        pos = [10, 12, 11, 30, 40, 50]
        self.assertEqual(A.pick_spaced(dist, group, pos, 10, 5), [0, 2, 3, 4])   # 12 is within 5 of 10 (same group)
        self.assertEqual(A.pick_spaced(dist, group, pos, 2, 5), [0, 2])
        self.assertEqual(A.pick_spaced([0.1, 0.1], [0, 0], [5, 9], 5, 1), [1, 0])  # tie → the more recent first

    def test_forward_and_summary(self):
        c = [100.0, 110.0, 121.0, 133.1]
        self.assertEqual([round(x, 6) for x in A.forward(c, [0, 1], 1)], [10.0, 10.0])
        self.assertIsNone(A.forward(c, [2], 2)[0])                    # past the end
        self.assertIsNone(A.forward(c, [1], 1, 0, last=1)[0])         # past the setup day
        self.assertAlmostEqual(A.forward(c, [1], 1, lag=1)[0], 21.0)  # from the close before
        s = dict(zip(A.SUMMARY_KEYS, A.summary([-2.0, 1.0, 3.0, 6.0])))
        self.assertEqual(s["n"], 4)
        self.assertEqual(s["mean"], 2.0)
        self.assertEqual(s["median"], 2.0)
        self.assertEqual(s["hit"], 0.75)
        self.assertEqual((s["worst"], s["best"]), (-2.0, 6.0))
        self.assertEqual((s["q25"], s["q75"]), (0.25, 3.75))
        self.assertAlmostEqual(s["se"], statistics.stdev([-2.0, 1.0, 3.0, 6.0]) / 2)
        self.assertEqual(A.summary([]), [0] + [None] * 9)

    def test_path_bands_flags_thin_day0(self):
        b = A.path_bands([[0.0, 1.0, None], [0.0, 3.0, None]])
        self.assertEqual(b[1], [2.0, 1.5, 2.0, 2.5, 2])
        self.assertEqual(b[2], [None, None, None, None, 0])
        self.assertEqual(A.event_flags(4, [1, 3, 9]), [0, 1, 0, 1])
        self.assertEqual(A.event_flags(2, None), [None, None])
        self.assertEqual(A.thin([1, 3, 30, 31, 60], 21), [1, 30, 60])
        ds = ["2026-01-05", "2026-01-06", "2026-01-07"]
        self.assertEqual(A.day0_index(ds, "2026-01-05", "amc"), 1)    # after the close → next session
        self.assertEqual(A.day0_index(ds, "2026-01-05", "bmo"), 0)
        self.assertEqual(A.day0_index(ds, "2026-01-04", "amc"), 0)    # a weekend date → the next session
        self.assertIsNone(A.day0_index(ds, "2026-01-07", "amc"))


class Analyse(unittest.TestCase):
    def test_similar_mode_shape_spacing_and_exclusion(self):
        s = synth()
        o = opt(k=15, spacing=21)
        r = A.analyse(s, [], o)
        t = len(s["dates"]) - 1
        self.assertEqual(r["setup"]["date"], s["dates"][t])
        r1 = next(f for f in r["setup"]["features"] if f["id"] == "r1")
        self.assertAlmostEqual(r1["value"], round((s["close"][t] / s["close"][t - 1] - 1) * 100, 4))
        self.assertTrue(0 <= r1["pct"] <= 100)
        self.assertLessEqual(len(r["analogues"]), 15)
        idx = sorted(s["dates"].index(a["date"]) for a in r["analogues"])
        self.assertTrue(all(b - a >= 21 for a, b in zip(idx, idx[1:])))      # no overlap
        self.assertTrue(all(i <= t - 21 for i in idx))                        # not the same episode
        ds = [a["distance"] for a in r["analogues"]]
        self.assertEqual(ds, sorted(ds))
        self.assertEqual([row["h"] for row in r["table"]], list(A.HORIZONS))
        for row in r["table"]:
            self.assertEqual(row["n"], len(r["analogues"]))                   # spacing ≥ h: every outcome known
            self.assertGreater(row["u_n"], 500)
            self.assertIn(row["strength"], ("weak", "very_weak"))
        self.assertEqual(len(r["path"]["mean"]), 22)
        self.assertEqual(r["path"]["mean"][0], 0.0)

    def test_today_on_an_event_day_matches_event_days_only(self):
        s = synth()
        t = len(s["dates"]) - 1
        s["events"]["RES"].append({"date": s["dates"][t], "timing": "bmo", "subject": "today", "link": None})
        r = A.analyse(s, [], opt(k=20, spacing=21))
        res_on = next(e for e in r["setup"]["events"] if e["type"] == "RES")
        self.assertTrue(res_on["on"])
        self.assertIn("RES", r["matched_events"])
        self.assertNotIn("DIV", r["matched_events"])                         # unknown list: dropped, not zero
        self.assertTrue(r["analogues"])
        self.assertTrue(all(a["events"] == ["RES"] for a in r["analogues"]))
        self.assertTrue(all(a["links"] == ["https://example.org/x"] for a in r["analogues"]))
        soft = A.analyse(s, [], opt(k=20, spacing=21, events="soft"))
        self.assertEqual(len(soft["analogues"]), 20)

    def test_no_look_ahead_after_asof(self):
        s = synth()
        asof = s["dates"][700]
        base = A.analyse(A._cut(s, asof), [], opt(k=10), full_subject=s)
        s2 = {**s, "close": s["close"][:701] + [x * 3 for x in s["close"][701:]]}
        other = A.analyse(A._cut(s2, asof), [], opt(k=10), full_subject=s2)
        self.assertEqual(base["analogues"], other["analogues"])
        self.assertEqual([{k: v for k, v in r.items() if k != "realised"} for r in base["table"]],
                         [{k: v for k, v in r.items() if k != "realised"} for r in other["table"]])
        self.assertIsNotNone(base["table"][0]["realised"])
        self.assertNotEqual(base["table"][0]["realised"], other["table"][0]["realised"])

    def test_event_mode_and_peers(self):
        s = synth()
        peer = synth(seed=9, ticker="PEER3")
        peer["events"] = {"RES": None, "FR": None, "DIV": None}
        r = A.analyse(s, [peer], opt(mode="event", type="RES", spacing=21, entry="prev", lag=1))
        n_events = len([i for i in range(70, len(s["dates"]), 63)])
        self.assertEqual(len(r["analogues"]), n_events)
        self.assertEqual([a["date"] for a in r["analogues"]], sorted((a["date"] for a in r["analogues"]), reverse=True))
        self.assertEqual(r["peers_without_events"], ["PEER3"])
        self.assertTrue(r["analogues"][0]["distance"] is None or r["analogues"][0]["distance"] >= 0)
        self.assertNotEqual(r["path"]["mean"][0], 0.0)                     # entry=prev: day 0's reaction included
        sim = A.analyse(s, [synth(seed=9, ticker="PEER3")], opt(k=30, events="off"))
        self.assertIn("PEER3", {a["ticker"] for a in sim["analogues"]})


class Route(unittest.TestCase):
    def test_options(self):
        o = A.options({})
        self.assertEqual((o["mode"], o["k"], o["spacing"], o["years"], o["events"]), ("similar", 20, 21, 10, "hard"))
        self.assertEqual(A.options({"features": "vol,r1"})["features"], ["r1", "vol"])
        for bad in ({"mode": "x"}, {"mode": "event"}, {"k": "2"}, {"features": "foo"}, {"peers": "A,B,C,D,E,F"},
                    {"asof": "2026-13-01"}, {"entry": "prev"}, {"events": "maybe"}, {"timing": "x"}):
            with self.assertRaises(ValueError, msg=bad):
                A.options(bad)

    def test_handler_with_stubbed_loaders(self):
        s = synth()
        prices = {k: s[k] for k in ("ticker", "name", "dates", "close", "open", "volume", "dividends", "source")}

        def lp(t, years):
            return {**prices, "ticker": t}

        def le(t, divs, since, until):
            return dict(s["events"]), ["FR: stub note"]
        with mock.patch.object(A, "load_prices", lp), mock.patch.object(A, "load_events", le):
            r = A.h_analogues({"k": "10", "peers": "PEER3"}, "test3")
            self.assertEqual(r["ticker"], "TEST3")
            self.assertEqual(r["peers"], ["PEER3"])
            self.assertEqual(len(r["analogues"]), 10)
            self.assertTrue(any("stub note" in n["en"] for n in r["notes"]))
            e = A.h_analogues({"mode": "event", "type": "RES", "asof": s["dates"][600]}, "TEST3")
            self.assertEqual(e["setup"]["date"], s["dates"][600])
            self.assertTrue(all(a["date"] <= s["dates"][600] for a in e["analogues"]))
            self.assertIn("realised", e["table"][0])
        rx = re.compile(A.ROUTES_GET[0][0])
        self.assertTrue(rx.match("/api/analogues/PETR4"))
        self.assertTrue(rx.match("/api/analogues/AAPL.US"))
        self.assertFalse(rx.match("/api/analogues/"))


if __name__ == "__main__":
    unittest.main()
