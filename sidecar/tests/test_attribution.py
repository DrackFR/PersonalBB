"""ATTR: Brinson–Fachler effects add up to the active return, Cariño linking, split-restated holdings, handler (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import attribution, ledger, stats_api
from personalbb_worker.attribution import attribute, bf_day, holdings_by_day, link, sector_mix


class BrinsonTest(unittest.TestCase):
    def test_textbook_case(self):
        wp, rp = {"A": 0.6, "B": 0.4}, {"A": 0.10, "B": 0.02}
        wb, rb = {"A": 0.5, "B": 0.5}, {"A": 0.08, "B": 0.04}
        Rp, Rb, e = bf_day(wp, rp, wb, rb)
        self.assertAlmostEqual(Rp, 0.068)
        self.assertAlmostEqual(Rb, 0.06)
        for got, want in zip(e["A"], (0.002, 0.01, 0.002)):
            self.assertAlmostEqual(got, want)
        for got, want in zip(e["B"], (0.002, -0.01, 0.002)):
            self.assertAlmostEqual(got, want)
        self.assertAlmostEqual(sum(sum(x) for x in e.values()), Rp - Rb)

    def test_unheld_and_off_benchmark_sectors(self):
        wp, rp = {"A": 0.5, "FII": 0.5}, {"A": 0.05, "FII": 0.01}
        wb, rb = {"A": 0.7, "B": 0.3}, {"A": 0.04, "B": -0.02}
        Rp, Rb, e = bf_day(wp, rp, wb, rb)
        self.assertEqual(e["B"][1:], (0.0, 0.0))                     # not held: allocation only
        self.assertAlmostEqual(e["B"][0], -0.3 * (-0.02 - Rb))
        self.assertEqual(e["FII"][:2], (0.0, 0.0))                   # outside the index: interaction only
        self.assertAlmostEqual(e["FII"][2], 0.5 * (0.01 - Rb))
        self.assertAlmostEqual(sum(sum(x) for x in e.values()), Rp - Rb)

    def test_carino_link_adds_up(self):
        d1 = bf_day({"A": 0.6, "B": 0.4}, {"A": 0.10, "B": 0.02}, {"A": 0.5, "B": 0.5}, {"A": 0.08, "B": 0.04})
        d2 = bf_day({"A": 0.3, "B": 0.7}, {"A": -0.05, "B": 0.03}, {"A": 0.5, "B": 0.5}, {"A": -0.02, "B": 0.01})
        Rp, Rb, tot = link([d1, d2])
        self.assertAlmostEqual(Rp, 1.068 * (1 + 0.3 * -0.05 + 0.7 * 0.03) - 1)
        self.assertAlmostEqual(sum(sum(v) for v in tot.values()), Rp - Rb, places=12)
        one = link([d1])[2]
        self.assertAlmostEqual(one["A"][1], 0.01)                     # a single period is left unscaled

    def test_sector_mix(self):
        w, r = sector_mix({"X": 300, "Y": 100, "Z": 600}, {"X": 0.1, "Y": -0.1, "Z": 0.0}, lambda t: "S1" if t in "XY" else "S2")
        self.assertAlmostEqual(w["S1"], 0.4)
        self.assertAlmostEqual(r["S1"], (30 - 10) / 400)


class HoldingsTest(unittest.TestCase):
    def test_split_restates_earlier_trades(self):
        es = [{"id": 1, "trade_date": "2026-01-05", "kind": "BUY", "ticker": "AAAA3", "qty": 10, "price": 20},
              {"id": 2, "trade_date": "2026-01-07", "kind": "SPLIT", "ticker": "AAAA3", "qty": 0, "price": 2},
              {"id": 3, "trade_date": "2026-01-08", "kind": "SELL", "ticker": "AAAA3", "qty": 5, "price": 10},
              {"id": 4, "trade_date": "2026-01-03", "kind": "BUY", "ticker": "BBBB3", "qty": 1, "price": 1}]  # Saturday
        h = holdings_by_day(es, ["2026-01-02", "2026-01-05", "2026-01-07", "2026-01-08"])
        self.assertEqual(h[0], {})
        self.assertEqual(h[1], {"AAAA3": 20, "BBBB3": 1})            # 10 old shares = 20 current shares
        self.assertEqual(h[3]["AAAA3"], 15)


class AttributeTest(unittest.TestCase):
    days = ["2026-01-05", "2026-01-06", "2026-01-07"]
    closes = {"X": {"2026-01-05": 10, "2026-01-06": 11, "2026-01-07": 12.1},   # sector A
              "Y": {"2026-01-05": 20, "2026-01-06": 20, "2026-01-07": 22},     # sector B
              "P": {"2026-01-05": 50, "2026-01-06": 55, "2026-01-07": 55}}     # sector A, held
    sector = staticmethod(lambda t: {"X": "A", "P": "A", "Y": "B"}.get(t, "Outros"))

    def test_historical_weights_and_incomplete_fallback(self):
        hold = [{"P": 1}] * 3
        historical = {self.days[0]: {"X": 1.0}, self.days[1]: {"Y": 1.0}}
        result = attribute(self.days, hold, self.closes, {"X": 1.0}, self.sector, historical)
        self.assertAlmostEqual(result["bench_ret"], 1.1 * 1.1 - 1)
        self.assertAlmostEqual(result["totals"]["total"], result["active"])
        self.assertEqual(result["benchmark_reconstruction"]["mode"], "historical_constituents")
        self.assertFalse(result["benchmark_reconstruction"]["approximate"])
        fallback = attribute(self.days, hold, self.closes, {"X": 1.0}, self.sector, {self.days[0]: {"X": 1.0}})
        self.assertTrue(fallback["benchmark_reconstruction"]["rebalancing_omitted"])
        self.assertIsNone(fallback["benchmark_reconstruction"]["published_bench_ret"])

    def test_reconstructed_benchmark_and_sum(self):
        hold = [{"P": 1, "Y": 1}, {"P": 1, "Y": 1}, {"P": 1, "Y": 1}]
        # Today's weights of one X and one Y: 12.1 / 34.1 and 22 / 34.1 → constant-quantity index 30 → 31 → 34.1.
        r = attribute(self.days, hold, self.closes, {"X": 12.1 / 34.1, "Y": 22 / 34.1}, self.sector)
        self.assertAlmostEqual(r["bench_ret"], 34.1 / 30 - 1)
        self.assertAlmostEqual(r["port_ret"], 77 / 70 - 1)          # 50+20 → 55+20 → 55+22
        self.assertAlmostEqual(r["active"], r["port_ret"] - r["bench_ret"])
        self.assertAlmostEqual(r["totals"]["total"], r["active"], places=12)
        rows = {x["sector"]: x for x in r["rows"]}
        self.assertAlmostEqual(rows["A"]["rp"], 0.10)
        self.assertAlmostEqual(rows["A"]["rb"], 0.21)
        self.assertAlmostEqual(rows["B"]["wb"], (20 / 30 + 20 / 31) / 2)

    def test_without_benchmark_weights(self):
        r = attribute(self.days, [{"P": 2}] * 3, self.closes, None, self.sector)
        self.assertIsNone(r["bench_ret"])
        self.assertAlmostEqual(r["port_ret"], 0.10)
        self.assertIsNone(r["rows"][0]["allocation"])

    def test_security_effects_add_up_to_sectors_and_active(self):
        hold = [{"P": 1, "Y": 1}] * 3
        r = attribute(self.days, hold, self.closes, {"X": 12.1 / 34.1, "Y": 22 / 34.1}, self.sector)
        secs = {s["ticker"]: s for s in r["securities"]}
        self.assertEqual(set(secs), {"P", "X", "Y"})
        self.assertAlmostEqual(sum(s["total"] for s in secs.values()), r["active"], places=12)
        rows = {x["sector"]: x for x in r["rows"]}
        for sector, members in (("A", ("P", "X")), ("B", ("Y",))):
            self.assertAlmostEqual(sum(secs[t]["allocation"] for t in members), rows[sector]["allocation"], places=12)
            self.assertAlmostEqual(sum(secs[t]["selection"] for t in members),
                                   rows[sector]["selection"] + rows[sector]["interaction"], places=12)
        self.assertAlmostEqual(secs["X"]["wp"], 0.0)
        self.assertGreater(secs["P"]["wp"], 0.6)
        self.assertAlmostEqual(secs["P"]["ret"], 0.10)
        self.assertEqual(r["totals"]["currency"], 0.0)

    def test_currency_effect_for_foreign_holdings(self):
        # F: USD stock flat in dollars, the dollar +5% then +2% → the whole BRL gain is currency effect
        days = self.days
        local = {"F": {d: 100.0 for d in days}}
        brl = {"F": {days[0]: 500.0, days[1]: 525.0, days[2]: 535.5}}
        closes = {**self.closes, **brl}
        hold = [{"P": 1, "F": 1}] * 3
        sector = lambda t: "Exterior" if t == "F" else self.sector(t)
        r = attribute(days, hold, closes, {"X": 12.1 / 34.1, "Y": 22 / 34.1}, sector, local=local)
        self.assertGreater(r["totals"]["currency"], 0.0)
        self.assertAlmostEqual(r["totals"]["total"], r["active"], places=12)
        secs = {s["ticker"]: s for s in r["securities"]}
        self.assertAlmostEqual(secs["F"]["ret"], 535.5 / 500 - 1)
        self.assertAlmostEqual(secs["P"]["currency"], 0.0)
        self.assertAlmostEqual(sum(s["currency"] for s in secs.values()), r["totals"]["currency"], places=12)
        # portfolio return in BRL: (50+500) → (55+525) → (55+535.5)
        self.assertAlmostEqual(r["port_ret"], 590.5 / 550 - 1)


class HandlerTest(unittest.TestCase):
    def _series(self, start: date, growth: float, p0: float) -> dict[str, float]:
        out, d, p = {}, start, p0
        while d <= date.today():
            out[d.isoformat()] = p
            p *= 1 + growth
            d += timedelta(days=1)
        return out

    def setUp(self):
        start = date.today() - timedelta(days=60)
        self.series = {"^BVSP": self._series(start, 0.001, 100_000), "PPPP3": self._series(start, 0.002, 10),
                       "XXXX3": self._series(start, 0.001, 30), "YYYY3": self._series(start, 0.0, 40)}
        first = (date.today() - timedelta(days=40)).isoformat()
        self.entries = [{"id": 1, "trade_date": first, "kind": "BUY", "ticker": "PPPP3", "qty": 100, "price": 10, "amount": -1000,
                         "currency": "BRL"},
                        {"id": 2, "trade_date": first, "kind": "BUY", "ticker": "AAPL.US", "qty": 1, "price": 1, "amount": -1,
                         "currency": "USD"}]

    def _run(self, weights, **q):
        smap = ({"PPPP3": "Finance", "XXXX3": "Finance", "YYYY3": "Utilities"}, "test")
        wfn = (lambda: (weights, "test")) if weights else mock.Mock(side_effect=LookupError("offline"))
        with mock.patch.object(ledger, "_active", return_value=self.entries), \
                mock.patch.object(stats_api, "closes", side_effect=lambda t: (self.series[t], "test")), \
                mock.patch.object(attribution, "ibov_weights", wfn), \
                mock.patch.object(attribution, "_asset_classes", return_value={}), \
                mock.patch.object(attribution, "sector_map", return_value=smap):
            return attribution.h_attr({"period": "ALL", **q})

    def test_sectors(self):
        r = self._run({"XXXX3": 0.5, "YYYY3": 0.5})
        self.assertEqual(r["mode"], "sectors")
        self.assertEqual(r["excluded"], ["AAPL.US"])
        self.assertAlmostEqual(r["totals"]["total"], r["active"], places=12)
        self.assertEqual(r["holdings"], [{"ticker": "PPPP3", "sector": "Finance", "qty": 100}])
        span = (date.fromisoformat(r["until"]) - date.fromisoformat(r["since"])).days
        self.assertAlmostEqual(r["port_ret"], 1.002 ** span - 1, places=9)
        self.assertAlmostEqual(r["bench_published"], 1.001 ** span - 1, places=9)

    def test_total_only_fallback(self):
        r = self._run(None)
        self.assertEqual(r["mode"], "total")
        self.assertAlmostEqual(r["bench_ret"], r["bench_published"])
        self.assertAlmostEqual(r["active"], r["port_ret"] - r["bench_published"])
        self.assertTrue(any("indisponível" in n for n in r["notes"]))

    def test_multi_currency_brings_usd_holdings_in(self):
        start = date.today() - timedelta(days=60)
        self.series["AAPL.US"] = self._series(start, 0.0, 200)
        rates = self._series(start, 0.0005, 5.0)
        fx = {"USD": (sorted(rates), rates)}
        from personalbb_worker import portfx
        with mock.patch.object(portfx, "fx_series_loader", return_value=fx):
            r = self._run({"XXXX3": 0.5, "YYYY3": 0.5}, currency="multi")
        self.assertEqual(r["currency"], "multi")
        self.assertEqual(r["excluded"], [])
        secs = {s["ticker"]: s for s in r["securities"]}
        self.assertIn("AAPL.US", secs)
        self.assertEqual(secs["AAPL.US"]["sector"], attribution.FOREIGN)
        self.assertGreater(secs["AAPL.US"]["currency"], 0.0)
        self.assertAlmostEqual(secs["AAPL.US"]["selection"] + secs["AAPL.US"]["allocation"], 0.0, delta=0.01)
        self.assertAlmostEqual(r["totals"]["total"], r["active"], places=12)

    def test_other_benchmark_through_members(self):
        from personalbb_worker import members
        with mock.patch.object(members, "weights", return_value={"XXXX3": 3.0, "YYYY3": 1.0}):
            r = self._run({"XXXX3": 0.5, "YYYY3": 0.5}, bench="SMLL")
        self.assertEqual(r["bench"], "SMLL")
        self.assertEqual(r["mode"], "sectors")
        self.assertIsNone(r["bench_published"])          # no published series for SMLL here
        span = (date.fromisoformat(r["until"]) - date.fromisoformat(r["since"])).days
        # 75% XXXX3 (+0.1%/day), 25% YYYY3 (flat), by today's weights carried back
        self.assertGreater(r["bench_ret"], 0.0)
        self.assertLess(r["bench_ret"], 1.001 ** span - 1)
        with self.assertRaises(ValueError):
            self._run(None, bench="NOPE")


if __name__ == "__main__":
    unittest.main()
