"""BTST eligibility (docs/backtest-eligibility.md): minimum sessions for the optimised methods at the boundary, the
calendar-day window, entry on the rebalance day for late listings, and no look-ahead through the handler (offline,
fixed clock)."""

from _isolation import TMP as _TMP  # noqa: F401

import copy
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import backtest as B
from personalbb_worker import quantdata

TODAY = date(2026, 11, 9)
# floor(0.8 × lookback × 252/365): sessions of the asset dated in [rebalance day − lookback, rebalance day).
NEED = {"6M": 100, "1Y": 201, "2Y": 403, "3Y": 604}


def _clock(today: date = TODAY):
    class _Date(date):
        @classmethod
        def today(cls):
            return cls(today.year, today.month, today.day)
    return mock.patch.object(B, "date", _Date)


def _bdays(start: date, n: int) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _series(ticker: str, dates: list[str], rng: random.Random, sd: float = 0.01) -> dict:
    tr, p = [10.0], 10.0
    for _ in dates[1:]:
        p *= 1 + rng.gauss(0.0003, sd)
        tr.append(p)
    return {"ticker": ticker, "kind": "br", "currency": "BRL", "dates": list(dates), "close": list(tr), "tr": tr,
            "divs": [], "sources": ["test"], "notes": []}


def _month_ends(dates: list[str]) -> list[int]:
    """Calendar indices of the last session of each month (the final session excluded, as in backtest.schedule)."""
    return [i for i in range(len(dates) - 1) if dates[i][:7] != dates[i + 1][:7]]


class MinimumObservationsTest(unittest.TestCase):
    """optimised_weights: the asset counts only with NEED[lookback] sessions strictly before the rebalance day."""

    def setUp(self):
        self.rng = random.Random(21)
        self.dates = _bdays(date(2016, 1, 4), 1500)
        self.d = 1400                                     # rebalance day index; sessions after it exist and must not count
        self.day = self.dates[self.d]
        self.cdi = {x: 0.0003 for x in self.dates}

    def _weights(self, new_dates: list[str], lb_key: str = "1Y") -> tuple[dict, str | None]:
        data = {"OLD3": _series("OLD3", self.dates, self.rng, 0.012),
                "NEW3": _series("NEW3", new_dates, self.rng, 0.01)}
        # RP gives every asset in the optimisation a positive weight: in the result ⇔ eligible.
        return B.optimised_weights("RP", data, ["OLD3", "NEW3"], self.day, B.LOOKBACK[lb_key], self.cdi, 1.0, 0.0, "SAMPLE")

    def test_need_matches_the_documented_formula(self):
        self.assertEqual(set(NEED), set(B.LOOKBACK))
        for k, lb in B.LOOKBACK.items():
            self.assertEqual(NEED[k], int(0.8 * lb * 252 / 365))

    def test_just_before_and_just_after_the_minimum(self):
        for k, need in NEED.items():
            with self.subTest(lookback=k):
                w, why = self._weights(self.dates[self.d - need:], k)          # exactly `need` sessions before the day
                self.assertIn("NEW3", w)
                self.assertIsNone(why)
                self.assertAlmostEqual(sum(w.values()), 1.0, places=9)
                w, why = self._weights(self.dates[self.d - need + 1:], k)      # one short
                self.assertEqual(w, {"OLD3": 1.0})
                self.assertIsNone(why)

    def test_rebalance_day_close_does_not_count(self):
        # NEED − 1 sessions before the day + the rebalance day's own close (+ later ones) = NEED closes ≤ day: not enough.
        new = self.dates[self.d - NEED["1Y"] + 1:]
        self.assertEqual(sum(1 for x in new if x <= self.day), NEED["1Y"])
        w, _ = self._weights(new)
        self.assertNotIn("NEW3", w)

    def test_window_bounds_are_calendar_days_start_inclusive(self):
        since = (date.fromisoformat(self.day) - timedelta(days=365)).isoformat()
        while since not in self.dates:                                        # move the day until day − 365 is a session
            self.d += 1
            self.day = self.dates[self.d]
            since = (date.fromisoformat(self.day) - timedelta(days=365)).isoformat()
        k = self.dates.index(since)
        recent = self.dates[self.d - NEED["1Y"] + 1:self.d]                 # NEED − 1 sessions right before the day
        w, _ = self._weights([since] + recent)                               # + one close dated exactly day − 365: counts
        self.assertIn("NEW3", w)
        w, _ = self._weights([self.dates[k - 1]] + recent)                   # + one close a session earlier: outside
        self.assertNotIn("NEW3", w)

    def test_sessions_not_calendar_span(self):
        # Listed for years but trading every other session (≈130 closes in the year): excluded although its history
        # covers the whole window; a listing of exactly NEED consecutive sessions (≈280 calendar days) is enough.
        sparse = self.dates[: self.d + 50: 2]
        self.assertLess(sum(1 for x in sparse if (date.fromisoformat(self.day) - timedelta(days=365)).isoformat() <= x < self.day),
                        NEED["1Y"])
        w, _ = self._weights(sparse)
        self.assertNotIn("NEW3", w)
        w, _ = self._weights(self.dates[self.d - NEED["1Y"]:])
        self.assertIn("NEW3", w)
        span = (date.fromisoformat(self.day) - date.fromisoformat(self.dates[self.d - NEED["1Y"]])).days
        self.assertLess(span, 0.8 * 365)                                     # fewer calendar days than "80% of a year"


class _Handler(unittest.TestCase):
    def setUp(self):
        self.dates = _bdays(TODAY - timedelta(days=6 * 365), 1500)
        self.cdi = {x: 0.0003 for x in self.dates}

    def run_btst(self, data: dict, q: dict, cdi: dict | None = None) -> tuple[dict, dict[int, dict[str, float]]]:
        """(response, targets by calendar index) of one offline h_btst run with the clock pinned to TODAY."""
        with _clock(), mock.patch.object(quantdata, "load", return_value=(data, {}, [])), \
                mock.patch.object(quantdata, "cdi_rates", return_value=cdi or self.cdi), \
                mock.patch.object(quantdata, "series", side_effect=LookupError("offline")), \
                mock.patch.object(B, "simulate", wraps=B.simulate) as sim:
            r = B.h_btst({"period": "5Y", "bench": "CDI", **q})
        return r, sim.call_args.args[2]

    def base_data(self, seed: int, new_from: int | None = None) -> dict:
        rng = random.Random(seed)
        data = {"AAA3": _series("AAA3", self.dates, rng, 0.012), "BBB3": _series("BBB3", self.dates, rng, 0.02)}
        if new_from is not None:
            data["NEW3"] = _series("NEW3", self.dates[new_from:], rng, 0.01)
        return data


class LateListingTest(_Handler):
    """A late listing enters at a scheduled rebalance, never between two; the rebalance day's close is the trade."""

    def setUp(self):
        super().setUp()
        self.r = next(i for i in _month_ends(self.dates) if i >= 1300)          # a monthly rebalance day R
        self.r2 = next(i for i in _month_ends(self.dates) if i > self.r)        # the next one

    def test_optimised_enters_at_first_rebalance_with_the_minimum(self):
        need = NEED["1Y"]
        q = {"tickers": "AAA3,BBB3,NEW3", "method": "RP", "rebal": "M"}
        # Just after the minimum: NEED sessions strictly before R → in at R.
        _, tg = self.run_btst(self.base_data(3, self.r - need), q)
        self.assertIn(self.r, tg)
        self.assertIn("NEW3", tg[self.r])
        self.assertFalse(any("NEW3" in w for i, w in tg.items() if i < self.r))
        # Just before: its NEED-th session is R itself → out at R, in at the next rebalance (no entry in between).
        _, tg = self.run_btst(self.base_data(3, self.r - need + 1), q)
        self.assertNotIn("NEW3", tg[self.r])
        self.assertEqual({"AAA3", "BBB3"}, set(tg[self.r]))                    # renormalised over the eligible assets
        self.assertAlmostEqual(sum(tg[self.r].values()), 1.0, places=9)
        self.assertFalse(any(self.r < i < self.r2 for i in tg))
        self.assertIn("NEW3", tg[self.r2])

    def test_fixed_weights_enter_on_their_first_close(self):
        q = {"tickers": "AAA3,BBB3,NEW3", "method": "EW", "rebal": "M"}
        _, tg = self.run_btst(self.base_data(4, self.r), q)                    # first close on R: bought at that close
        self.assertEqual(tg[self.r], {"AAA3": 1 / 3, "BBB3": 1 / 3, "NEW3": 1 / 3})
        _, tg = self.run_btst(self.base_data(4, self.r + 1), q)                # first close the session after R
        self.assertEqual(tg[self.r], {"AAA3": 0.5, "BBB3": 0.5})
        self.assertIn("NEW3", tg[self.r2])

    def test_no_eligible_asset_delays_the_start(self):
        # Only one ticker, listed inside the period: the back-test starts at the first rebalance with its 201 sessions.
        rng = random.Random(5)
        start = 800
        data = {"NEW3": _series("NEW3", self.dates[start:], rng)}
        data["AAA3"] = _series("AAA3", self.dates, rng)                        # calendar only, not in the tickers
        r, tg = self.run_btst(data, {"tickers": "NEW3", "method": "MINVAR", "rebal": "M"})
        first = min(tg)
        self.assertEqual(tg[first], {"NEW3": 1.0})
        nth = self.dates[start + NEED["1Y"] - 1]
        self.assertEqual(self.dates[first], next(self.dates[i] for i in _month_ends(self.dates) if self.dates[i] > nth))
        self.assertEqual(r["dates"][0], self.dates[first])


class HandlerLookAheadTest(_Handler):
    """Changing or adding data dated after a rebalance day R cannot change any decision taken on or before R."""

    def setUp(self):
        super().setUp()
        self.r = next(i for i in _month_ends(self.dates) if i >= 1100)
        self.day = self.dates[self.r]

    def _perturbed(self, data: dict, from_index: int, seed: int) -> dict:
        """Every close from calendar index `from_index` on rewritten as another random walk (other drift and vol),
        plus a listing after R."""
        rng = random.Random(seed)
        out = copy.deepcopy(data)
        first = self.dates[from_index]
        for s in out.values():
            p = None
            for k, x in enumerate(s["dates"]):
                if x >= first:
                    p = (p if p is not None else s["tr"][k]) * (1 + rng.gauss(-0.001, 0.03))
                    s["tr"][k] = s["close"][k] = p
        out["FUT3"] = _series("FUT3", self.dates[self.r + 1:], rng, 0.002)       # low vol: the optimisers would want it
        return out

    def _same_decisions_until_r(self, a: dict, b: dict, ra: dict, rb: dict, check_values: bool):
        past = [i for i in a if i <= self.r]
        self.assertGreater(len(past), 12)
        self.assertEqual(past, [i for i in b if i <= self.r])
        for i in past:
            self.assertEqual(set(a[i]), set(b[i]), self.dates[i])
            for t in a[i]:
                self.assertAlmostEqual(a[i][t], b[i][t], places=12, msg=f"{self.dates[i]} {t}")
        if check_values:
            k = ra["dates"].index(self.day)
            self.assertEqual(ra["dates"][: k + 1], rb["dates"][: k + 1])
            for x, y in zip(ra["port"][: k + 1], rb["port"][: k + 1]):
                self.assertAlmostEqual(x, y, places=12)

    def test_future_prices_listings_and_rates_do_not_change_past_decisions(self):
        base = self.base_data(11, 900)
        cdi_b = {x: (0.0003 if x <= self.day else 0.002) for x in self.dates}
        for method in B.OPTIMISED + ("EW",):
            with self.subTest(method=method):
                q = {"tickers": "AAA3,BBB3,NEW3,FUT3", "method": method, "rebal": "M", "max": "100"}
                ra, a = self.run_btst(copy.deepcopy(base), q)
                rb, b = self.run_btst(self._perturbed(base, self.r + 1, 12), q, cdi_b)
                self._same_decisions_until_r(a, b, ra, rb, check_values=True)
                self.assertTrue(any(a[i] != b[i] for i in a if i > self.r))   # the perturbation does bite afterwards

    def test_rebalance_day_close_does_not_change_that_days_targets(self):
        base = self.base_data(13, 900)
        for method in B.OPTIMISED:
            with self.subTest(method=method):
                q = {"tickers": "AAA3,BBB3,NEW3", "method": method, "rebal": "M", "max": "100"}
                _, a = self.run_btst(copy.deepcopy(base), q)
                _, b = self.run_btst(self._perturbed(base, self.r, 14), q)    # R's own close rewritten too
                self._same_decisions_until_r(a, b, None, None, check_values=False)

    def test_appending_later_sessions_does_not_change_past_decisions(self):
        full = self.base_data(15, 900)
        cut = self.dates[self.r + 25]                                          # R stays a month end of the short run
        short = copy.deepcopy(full)
        for s in short.values():
            k = sum(1 for x in s["dates"] if x <= cut)
            s["dates"], s["tr"], s["close"] = s["dates"][:k], s["tr"][:k], s["close"][:k]
        for method in B.OPTIMISED:
            with self.subTest(method=method):
                q = {"tickers": "AAA3,BBB3,NEW3", "method": method, "rebal": "M", "max": "100"}
                ra, a = self.run_btst(short, q)
                rb, b = self.run_btst(copy.deepcopy(full), q)
                self._same_decisions_until_r(a, b, ra, rb, check_values=True)


if __name__ == "__main__":
    unittest.main()
