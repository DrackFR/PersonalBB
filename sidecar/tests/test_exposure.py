"""EXPO: classification, aggregation, concentration, weighted beta and the handler on mocked holdings (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import exposure, fx, ledger, sectorgroups, stats_api
from personalbb_worker.exposure import aggregate, classify, concentration, weighted


def _bdays(start: date, n: int) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _closes(dates, rets, p0):
    out, p = {dates[0]: p0}, p0
    for d, r in zip(dates[1:], rets):
        p *= 1 + r
        out[d] = p
    return out


class PureTest(unittest.TestCase):
    def test_classify(self):
        g = lambda i: {"id": i, "pt": i, "en": i}
        self.assertEqual(classify("PETR4", "BRL", g("x"), None), {"asset_class": "br_eq", "ccy": "BRL"})
        self.assertEqual(classify("HGLG11", "BRL", g("fii"), None), {"asset_class": "fii", "ccy": "BRL"})
        self.assertEqual(classify("BOVA11", "BRL", g("fund"), None), {"asset_class": "fund", "ccy": "BRL"})
        self.assertEqual(classify("AAPL34", "BRL", g("bdr"), None), {"asset_class": "bdr", "ccy": "USD"})   # economic exposure
        self.assertEqual(classify("AAPL.US", "USD", g("us"), "US"), {"asset_class": "us_eq", "ccy": "USD"})
        self.assertEqual(classify("BTC-USD.CRYPTO", "USD", g("cry"), "CRYPTO"), {"asset_class": "crypto", "ccy": "CRYPTO"})
        self.assertEqual(classify("BRENT.CMD", "USD", g("cmd"), "CMDTY")["asset_class"], "macro")

    def test_aggregate(self):
        rows = [{"ticker": "A", "mv": 60.0, "k": "x"}, {"ticker": "B", "mv": 30.0, "k": "y"}, {"ticker": "C", "mv": 10.0, "k": "x"},
                {"ticker": "D", "mv": 5.0, "k": None}]
        b = aggregate(rows, lambda r: r["k"], lambda k, r: (k.upper(), k))
        self.assertEqual([x["id"] for x in b], ["x", "y"])
        self.assertAlmostEqual(b[0]["mv"], 70.0)
        self.assertEqual(b[0]["tickers"], ["A", "C"])
        self.assertAlmostEqual(b[0]["weight"], 70 / 105)       # of the whole book (D has no bucket but counts)
        self.assertEqual(b[0]["pt"], "X")

    def test_concentration_and_weighted(self):
        c = concentration([0.5, 0.25, 0.25])
        self.assertAlmostEqual(c["hhi"], 0.375)
        self.assertAlmostEqual(c["effective_n"], 1 / 0.375)
        self.assertAlmostEqual(c["top1"], 0.5)
        self.assertAlmostEqual(c["top5"], 1.0)
        v, cov = weighted([(0.5, 1.2), (0.3, None), (0.2, 0.7)])
        self.assertAlmostEqual(cov, 0.7)
        self.assertAlmostEqual(v, (0.5 * 1.2 + 0.2 * 0.7) / 0.7)
        self.assertEqual(weighted([(1.0, None)]), (None, 0))


class HandlerTest(unittest.TestCase):
    def test_expo(self):
        dates = _bdays(date.today() - timedelta(days=500), 330)
        rng = random.Random(7)
        rb = [rng.gauss(0, 0.01) for _ in dates[1:]]
        series = {"^BVSP": _closes(dates, rb, 100_000.0),
                  "AAAA3": _closes(dates, [2 * r for r in rb], 10.0),      # β = 2 exactly
                  "FIII11": _closes(dates, [rng.gauss(0, 0.005) for _ in dates[1:]], 100.0),
                  "SPY.US": _closes(dates, [rng.gauss(0, 0.01) for _ in dates[1:]], 400.0)}
        pos = {"positions": [{"ticker": "AAAA3", "qty": 100, "currency": "BRL"}, {"ticker": "FIII11", "qty": 10, "currency": "BRL"},
                             {"ticker": "SPY.US", "qty": 2, "currency": "USD"}, {"ticker": "EUR1", "qty": 1, "currency": "EUR"}]}
        ptax = {"obs": [{"date": d, "value": 5.0} for d in dates]}
        groups = {"AAAA3": {"id": "Financeiro", "pt": "Financeiro", "en": "Financials"},
                  "FIII11": {"id": "fii", "pt": "Fundos imobiliários", "en": "Real estate funds"},
                  "SPY.US": {"id": "us", "pt": "Ações EUA", "en": "US equities"}}
        with mock.patch.object(ledger, "positions", return_value=pos), \
                mock.patch.object(stats_api, "closes", side_effect=lambda t: (series[t], "test")), \
                mock.patch.object(fx, "series", return_value=ptax), \
                mock.patch.object(sectorgroups, "group_of", side_effect=lambda ts: {t: groups[t] for t in ts}):
            r = exposure.h_expo({"states": "0"})
        self.assertEqual(r["excluded"], ["EUR1"])
        h = {x["ticker"]: x for x in r["holdings"]}
        self.assertAlmostEqual(h["SPY.US"]["price"], series["SPY.US"][dates[-1]] * 5.0)
        self.assertAlmostEqual(sum(x["weight"] for x in r["holdings"]), 1.0)
        self.assertAlmostEqual(h["AAAA3"]["beta"], 2.0, places=6)
        self.assertEqual(h["SPY.US"]["ccy"], "USD")
        self.assertEqual({b["id"] for b in r["by_class"]}, {"br_eq", "fii", "us_eq"})
        usd = next(b for b in r["by_currency"] if b["id"] == "USD")
        self.assertAlmostEqual(usd["mv"], h["SPY.US"]["mv"])
        self.assertAlmostEqual(r["beta"]["coverage"], 1.0)
        self.assertEqual(r["by_regime"], [])
        self.assertFalse(r["factors"]["available"])            # no FACT panel cached, not computed on request
        self.assertIsNotNone(r["fx_note"])

    def test_empty(self):
        with mock.patch.object(ledger, "positions", return_value={"positions": []}):
            self.assertTrue(exposure.h_expo({})["empty"])


if __name__ == "__main__":
    unittest.main()
