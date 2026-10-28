"""WIRP: 25 bp bracket split, DI1 bootstrap of the Copom path, fed funds futures path (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, ratepath, store


def _vertex(r0: float, meetings: list[int], rates: list[float], du: int) -> float:
    """Exact DI1 rate at `du` for a CDI that steps to rates[k] at meetings[k] (fractions)."""
    lf, prev_du, prev_r = 0.0, 0, r0
    for m, r in zip(meetings, rates):
        if m >= du:
            break
        lf += math.log1p(prev_r) * (m - prev_du) / 252
        prev_du, prev_r = m, r
    lf += math.log1p(prev_r) * (du - prev_du) / 252
    return math.expm1(lf * 252 / du)


class BracketTest(unittest.TestCase):
    def test_split(self):
        b = ratepath.bracket(-37)
        self.assertEqual((b["lo"], b["hi"]), (-50, -25))
        self.assertAlmostEqual(b["p_hi"], 0.52)
        self.assertAlmostEqual(b["p_lo"], 0.48)

    def test_on_grid_and_positive(self):
        b = ratepath.bracket(-25.0000000001)
        self.assertEqual((b["lo"], b["p_lo"]), (-25, 1))
        b = ratepath.bracket(6.0)
        self.assertEqual((b["lo"], b["hi"]), (0, 25))
        self.assertAlmostEqual(b["p_hi"], 0.24)


class CopomPathTest(unittest.TestCase):
    R0 = 0.1365
    MEETINGS = [6, 30, 63, 96]
    PATH = [0.1340, 0.1315, 0.1290, 0.1290]

    def test_single_meetings_recovered(self):
        vs = [(d, _vertex(self.R0, self.MEETINGS, self.PATH, d)) for d in (4, 23, 45, 83, 120)]
        out = ratepath.copom_path(self.R0, vs, self.MEETINGS)
        for got, want in zip(out, self.PATH):
            self.assertFalse(got["grouped"])
            self.assertAlmostEqual(got["rate"], want, places=10)
        self.assertEqual([o["vertex_du"] for o in out], [23, 45, 83, 120])

    def test_grouped_meetings_equal_steps(self):
        path = [0.1340, 0.1315, 0.1290]
        meetings = [6, 30, 63]
        vs = [(4, self.R0), (100, _vertex(self.R0, meetings, path, 100))]
        out = ratepath.copom_path(self.R0, vs, meetings)
        self.assertTrue(all(o["grouped"] for o in out))
        for got, want in zip(out, path):
            self.assertAlmostEqual(got["rate"], want, places=9)

    def test_min_span_and_missing_tail(self):
        vs = [(d, _vertex(self.R0, self.MEETINGS[:2], self.PATH[:2], d)) for d in (8, 45)]
        out = ratepath.copom_path(self.R0, vs, self.MEETINGS[:2])  # 8 DU is too close to the 6 DU meeting
        self.assertTrue(out[0]["grouped"])
        self.assertEqual(ratepath.copom_path(self.R0, [(4, self.R0)], [6])[0]["rate"], None)

    def test_liquid_filter(self):
        rows = [{"du": 1, "volume": 1000}, {"du": 2, "volume": 10}, {"du": 3, "volume": None}]
        self.assertEqual([r["du"] for r in ratepath.liquid(rows)], [1])
        self.assertEqual(len(ratepath.liquid([{"du": 1}, {"du": 2}])), 2)  # volume unknown: keep all

    def test_br_path_with_focus(self):
        session, today = date(2026, 10, 27), date(2026, 10, 28)
        cals = [{"year": 2026, "meetings": [["2026-01-27", "2026-01-28"], ["2026-03-17", "2026-03-18"], ["2026-04-28", "2026-04-29"],
                                            ["2026-06-16", "2026-06-17"], ["2026-08-04", "2026-08-05"], ["2026-09-15", "2026-09-16"],
                                            ["2026-11-03", "2026-11-04"], ["2026-12-08", "2026-12-09"]]}]
        # effective dates 05/11 (6 DU) and 10/12 (30 DU) after the 27/10 session
        path = [0.1340, 0.1315]
        rows = [{"symbol": s, "expiry": e, "du": d, "rate": _vertex(0.1365, [6, 30], path, d), "volume": 1e5}
                for s, e, d in (("DI1X26", "2026-11-03", 4), ("DI1Z26", "2026-12-01", 23), ("DI1F27", "2027-01-04", 45))]
        out = ratepath.br_path(session, rows, 13.65, 13.75, cals, [{"meeting": "R7/2026", "median": 13.5, "resp": 120}], today)
        m = out["meetings"]
        self.assertEqual([x["key"] for x in m], ["R7/2026", "R8/2026"])
        self.assertEqual([x["du"] for x in m], [6, 30])
        self.assertAlmostEqual(m[0]["delta_bp"], -25, places=6)
        self.assertAlmostEqual(m[0]["selic"], 13.50, places=6)    # CDI 13.40 + 0.10 spread
        self.assertAlmostEqual(m[0]["vs_focus_bp"], 0, places=4)
        self.assertAlmostEqual(m[1]["cum_bp"], -50, places=6)
        self.assertEqual(m[0]["vertex"], "DI1Z26")
        self.assertIsNone(m[1]["focus"])


class FedPathTest(unittest.TestCase):
    def _avg(self):
        # EFFR 3.88 → 3.63 after 28/10, → 3.38 after 09/12, hold on 27/01
        return {(2026, 10): (28 * 3.88 + 3 * 3.63) / 31, (2026, 11): 3.63, (2026, 12): (9 * 3.63 + 22 * 3.38) / 31,
                (2027, 1): 3.38, (2027, 2): 3.38}

    def test_path_recovered(self):
        meetings = [date(2026, 10, 28), date(2026, 12, 9), date(2027, 1, 27)]
        out = ratepath.fed_path(date(2026, 10, 28), 3.88, self._avg(), meetings)
        self.assertEqual([o["method"] for o in out], ["next", "same", "next"])
        self.assertEqual([o["contract"] for o in out], ["ZQX26.CBT", "ZQZ26.CBT", "ZQG27.CBT"])
        for o, want in zip(out, [-25, -25, 0]):
            self.assertAlmostEqual(o["delta_bp"], want, places=6)
        self.assertAlmostEqual(out[-1]["cum_bp"], -50, places=6)
        self.assertTrue(out[0]["today"])

    def test_past_meeting_this_month_uses_effr(self):
        out = ratepath.fed_path(date(2026, 10, 30), 3.63, self._avg(), [date(2026, 10, 28), date(2026, 12, 9)])
        self.assertEqual(len(out), 1)
        self.assertAlmostEqual(out[0]["delta_bp"], -25, places=6)

    def test_h_us_with_mocked_sources(self):
        today = date.today()
        months = ratepath._months(today, 4)
        results = [{"symbol": ratepath.zq_symbol(y, m), "regularMarketPrice": 96.12 - 0.1 * i, "regularMarketPreviousClose": 96.12 - 0.1 * i,
                    "regularMarketVolume": 100} for i, (y, m) in enumerate(months)]
        conn = store.db()
        conn.execute("DELETE FROM kv WHERE k LIKE 'wirp:%' OR k='cal:fomc'")
        conn.commit()
        fred_vals = {"DFF": {"date": today.isoformat(), "value": 3.88}, "DFEDTARU": {"date": today.isoformat(), "value": 4.0},
                     "DFEDTARL": {"date": today.isoformat(), "value": 3.75}}
        y, m = months[2]
        meeting = {"start": date(y, m, 9).isoformat(), "end": date(y, m, 10).isoformat(), "sep": True}
        with mock.patch.object(config, "BRAPI_TOKEN", "test"), mock.patch.object(config, "FRED_API_KEY", "test"), \
                mock.patch.object(ratepath, "get_json", return_value={"results": results}), \
                mock.patch.object(ratepath.fed, "meetings", return_value=[meeting]), \
                mock.patch.object(ratepath, "_fred_last", side_effect=lambda s: fred_vals[s]):
            out = ratepath.h_wirp({}, "us")
        self.assertEqual(out["anchor"], "EFFR (FRED DFF)")
        self.assertEqual(len(out["contracts"]), 4)
        self.assertEqual(out["target"], {"lo": 3.75, "hi": 4.0, "date": today.isoformat()})
        self.assertEqual(len(out["meetings"]), 1)
        mt = out["meetings"][0]
        self.assertTrue(mt["sep"])
        self.assertEqual(mt["method"], "same")
        self.assertAlmostEqual(mt["implied_mid"], 3.875 + mt["cum_bp"] / 100)

    def test_us_needs_token(self):
        with mock.patch.object(config, "BRAPI_TOKEN", ""):
            with self.assertRaises(LookupError):
                ratepath.h_wirp({}, "US")
        with self.assertRaises(ValueError):
            ratepath.h_wirp({}, "EU")


if __name__ == "__main__":
    unittest.main()
