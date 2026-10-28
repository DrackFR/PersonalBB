"""CROSS: PTAX/ECB parsing, cross-rate maths, fixing-date choice, cache/stale policy and FX history.

No network: RECORDED_PTAX are rows of BCB Olinda PTAX CotacaoMoedaPeriodo (2026-10-26/27, as returned in
"value"); RECORDED_ECB is a trimmed SDMX-JSON answer of EXR D.BRL+USD.EUR.SP00.A (2026-10-23..27)."""

from _isolation import TMP as _TMP  # noqa: F401

import copy
import json
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import config, fx, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import bcb_olinda as O, ecb


def _p(ts, kind, bid, ask, pb=1.0, pa=1.0):
    return {"paridadeCompra": pb, "paridadeVenda": pa, "cotacaoCompra": bid, "cotacaoVenda": ask, "dataHoraCotacao": ts, "tipoBoletim": kind}


RECORDED_PTAX = {
    "USD": [_p("2026-10-26 13:09:51.106105", "Fechamento", 5.4998, 5.5007),
            _p("2026-10-27 10:02:19.872077", "Abertura", 5.339, 5.3396),
            _p("2026-10-27 11:02:17.880132", "Intermediário", 5.3174, 5.318),
            _p("2026-10-27 12:04:11.87351", "Intermediário", 5.3401, 5.3407),
            _p("2026-10-27 13:05:26.513631", "Intermediário", 5.3395, 5.3401),
            _p("2026-10-27 13:05:26.521898", "Fechamento", 5.334, 5.3346)],
    "EUR": [_p("2026-10-26 13:09:51.106105", "Fechamento", 6.1471, 6.1487, 1.1177, 1.1178),
            _p("2026-10-27 10:02:19.872077", "Abertura", 5.9535, 5.9553, 1.1151, 1.1153),
            _p("2026-10-27 13:05:26.513631", "Intermediário", 5.9498, 5.951, 1.1143, 1.1144),
            _p("2026-10-27 13:05:26.521898", "Fechamento", 5.9437, 5.9449, 1.1143, 1.1144)],
}
RECORDED_ECB = {"dataSets": [{"series": {
    "0:0:0:0:0": {"observations": {"0": [5.6485, 0, 0, None, None], "1": [6.2523, 0, 0, None, None], "2": [5.9624, 0, 0, None, None]}},
    "0:1:0:0:0": {"observations": {"0": [1.1193, 0, 0, None, None], "1": [1.1188, 0, 0, None, None], "2": [1.115, 0, 0, None, None]}}}}],
    "structure": {"dimensions": {
        "series": [{"id": "FREQ", "values": [{"id": "D", "name": "Daily"}]},
                   {"id": "CURRENCY", "values": [{"id": "BRL", "name": "Brazilian real"}, {"id": "USD", "name": "US dollar"}]},
                   {"id": "CURRENCY_DENOM", "values": [{"id": "EUR", "name": "Euro"}]},
                   {"id": "EXR_TYPE", "values": [{"id": "SP00", "name": "Spot"}]},
                   {"id": "EXR_SUFFIX", "values": [{"id": "A", "name": "Average"}]}],
        "observation": [{"id": "TIME_PERIOD", "values": [{"id": "2026-10-23"}, {"id": "2026-10-26"}, {"id": "2026-10-27"}]}]}}}


def _olinda(service, path, params, source):
    return copy.deepcopy(RECORDED_PTAX[params["@moeda"].strip("'")])


def _clear():
    store.db().execute("DELETE FROM kv WHERE k LIKE 'ptax:%' OR k LIKE 'ecb:%' OR k LIKE 'fxh:%'")
    store.db().execute("DELETE FROM macro_obs WHERE series LIKE 'PTAX:%' OR series LIKE 'ECB:%'")
    store.db().commit()


def _expire(key):
    c = json.loads(store.kv_get(key))
    store.kv_set(key, json.dumps({**c, "epoch": 0}))


class MathTest(unittest.TestCase):
    def test_cross_is_consistent(self):
        v = {"BRL": 1.0, "USD": 5.3346, "EUR": 5.9449, "JPY": 0.03379}
        ccys = list(v)
        m = fx.cross(v, ccys)
        for i in range(4):
            self.assertEqual(m[i][i], 1.0)
            for j in range(4):
                self.assertAlmostEqual(m[i][j] * m[j][i], 1.0)
                for k in range(4):
                    self.assertAlmostEqual(m[i][j] * m[j][k], m[i][k])
        self.assertAlmostEqual(m[1][0], 5.3346)  # 1 USD = 5.3346 BRL (row in column)
        self.assertIsNone(fx.cross({"BRL": 1.0}, ["BRL", "USD"])[0][1])

    def test_fixing_dates_need_coverage(self):
        by = {"2026-10-27": {"BRL": 1, "USD": 5, "EUR": 6}, "2026-10-28": {"BRL": 1, "USD": 5},  # partial day
              "2026-10-26": {"BRL": 1, "USD": 5, "EUR": 6}}
        self.assertEqual(fx.fixing_dates(by, 3), ["2026-10-27", "2026-10-26"])
        self.assertEqual(fx.fixing_dates(by, 2), ["2026-10-28", "2026-10-27", "2026-10-26"])

    def test_sides(self):
        b = {"bid": 5.0, "ask": 5.2}
        self.assertEqual((fx.side_value(b, "ask"), fx.side_value(b, "bid")), (5.2, 5.0))
        self.assertAlmostEqual(fx.side_value(b, "mid"), 5.1)

    def test_bulletin_parse(self):
        b = O.bulletin(RECORDED_PTAX["EUR"][-1])
        self.assertEqual(b, {"date": "2026-10-27", "time": "13:05", "type": "CLOSE", "bid": 5.9437, "ask": 5.9449,
                             "par_bid": 1.1143, "par_ask": 1.1144})
        self.assertEqual(O.bulletin(RECORDED_PTAX["USD"][1])["type"], "OPEN")

    def test_ecb_parse(self):
        rates, names = ecb.parse(RECORDED_ECB)
        self.assertEqual(rates["BRL"], {"2026-10-23": 5.6485, "2026-10-26": 6.2523, "2026-10-27": 5.9624})
        self.assertEqual(names["USD"], "US dollar")


class SourceTest(unittest.TestCase):
    def setUp(self):
        self._p = mock.patch.object(config, "MODE", "live")
        self._p.start()
        _clear()

    def tearDown(self):
        self._p.stop()

    def test_ptax_matrix_and_fixings(self):
        with mock.patch.object(O, "_get", side_effect=_olinda) as g:
            r = fx.h_cross({"ccys": "BRL,USD,EUR"})
            fx.h_cross({"ccys": "BRL,USD,EUR"})
        self.assertEqual(g.call_count, 2)  # one per currency; the second request is served from the cache
        self.assertEqual((r["date"], r["prev_date"], r["pivot"], r["source_label"]), ("2026-10-27", "2026-10-26", "BRL", "BCB PTAX"))
        m = r["matrix"]
        self.assertAlmostEqual(m[1][0], 5.3346)
        self.assertAlmostEqual(m[2][1], 1.1144, places=3)  # EUR/USD cross ≈ BCB's own paridade
        usd = r["fixings"][0]
        self.assertAlmostEqual(usd["chg"], 5.3346 / 5.5007 - 1)
        self.assertEqual([b["type"] for b in usd["bulletins"]], ["OPEN", "MID", "MID", "MID", "CLOSE"])
        self.assertEqual((usd["time"], usd["par_ask"]), ("13:05", 1.0))
        self.assertTrue(r["ingested_at"])
        self.assertFalse(r["stale"])

    def test_bid_side_and_stale_fallback(self):
        with mock.patch.object(O, "_get", side_effect=_olinda):
            fx.h_cross({"ccys": "BRL,USD", "side": "bid"})
        _expire("ptax:USD:recent")
        with mock.patch.object(O, "_get", side_effect=SourceError(O.SOURCE_PTAX, "HTTP 503", 503)):
            r = fx.h_cross({"ccys": "BRL,USD", "side": "bid"})
        self.assertTrue(r["stale"])
        self.assertAlmostEqual(r["matrix"][1][0], 5.334)

    def test_ptax_failure_without_cache(self):
        with mock.patch.object(O, "_get", side_effect=SourceError(O.SOURCE_PTAX, "HTTP 503", 503)):
            with self.assertRaises(SourceError):
                fx.h_cross({"ccys": "BRL,USD,EUR"})

    def test_ecb_matrix(self):
        with mock.patch.object(ecb, "_get", return_value=copy.deepcopy(RECORDED_ECB)):
            r = fx.h_cross({"source": "ecb", "ccys": "EUR,USD,BRL"})
        self.assertEqual((r["date"], r["prev_date"], r["pivot"]), ("2026-10-27", "2026-10-26", "EUR"))
        self.assertAlmostEqual(r["matrix"][0][2], 5.9624)          # 1 EUR = 5.9624 BRL
        self.assertAlmostEqual(r["matrix"][1][2], 5.9624 / 1.115)  # USD/BRL via the euro, same 14:10 CET fixing
        brl = next(f for f in r["fixings"] if f["ccy"] == "BRL")
        self.assertEqual((brl["rate"], brl["name"]), (5.9624, "Real"))

    def test_ecb_empty_window(self):
        with mock.patch.object(ecb, "_get", return_value=None):
            self.assertEqual(ecb.rates(["USD"], date(2026, 12, 25), date(2026, 12, 25)), ({}, {}))

    def test_validation(self):
        self.assertRaises(ValueError, fx.h_cross, {"ccys": "BRL,CNY"})  # no PTAX for CNY
        self.assertRaises(ValueError, fx.h_cross, {"source": "FED"})
        self.assertRaises(ValueError, fx.h_cross, {"ccys": "USD"})
        self.assertRaises(ValueError, fx.h_cross, {"side": "last"})

    def test_history_cached_and_widened(self):
        d0 = date.today() - timedelta(days=40)
        rows = [_p(f"{(d0 + timedelta(days=i)).isoformat()} 13:05:26.5", "Fechamento", 5.9 + i / 1000, 5.91 + i / 1000, 1.1, 1.1)
                for i in range(30)]
        with mock.patch.object(O, "_get", return_value=rows) as g:
            s = fx.series("PTAX", "EUR", 1)
            fx.series("PTAX", "EUR", 1)
            self.assertEqual(g.call_count, 1)
            fx.series("PTAX", "EUR", 3)  # longer window than fetched -> refetch
            self.assertEqual(g.call_count, 2)
        self.assertEqual((s["id"], s["unit"], len(s["obs"])), ("PTAX:EUR", "R$/EUR", 30))
        self.assertAlmostEqual(s["obs"][-1]["value"], 5.939)
        self.assertIn("tipoBoletim eq 'Fechamento'", g.call_args[0][2]["$filter"])
        self.assertRaises(ValueError, fx.series, "PTAX", "CNY", 1)


class FixtureTest(unittest.TestCase):
    def test_fixture_matrix(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            a = fx.h_cross({})
            b = fx.h_cross({})
        self.assertTrue(a["fixture"])
        self.assertTrue(a["source_label"].startswith("FIXTURE"))
        self.assertEqual(a["matrix"], b["matrix"])
        self.assertEqual(len(a["matrix"]), len(fx.DEFAULT["PTAX"]))


if __name__ == "__main__":
    unittest.main()
