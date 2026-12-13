"""PXAM: ANBIMA ms parsing, Nelson-Siegel fit, composite / confidence rules and the route in fixtures mode."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import math
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, pxam
from personalbb_worker.sources import anbima_tpf

SAMPLE = """ANBIMA - Associacao

Titulo@Data Referencia@Codigo SELIC@Data Base/Emissao@Data Vencimento@Tx. Compra@Tx. Venda@Tx. Indicativas@PU@Desvio padrao@Interv. Ind. Inf. (D0)@Interv. Ind. Sup. (D0)@Interv. Ind. Inf. (D+1)@Interv. Ind. Sup. (D+1)@Criterio
LTN@20261211@100000@20250110@20270401@13,6229@13,5902@13,6044@963,237029@0,00972763613372@13,4545@13,7829@13,4559@13,7808@Calculado
NTN-B@20261211@760199@20000715@20350515@7,3100@7,2900@7,3010@4210,987654@0,0030@6,8000@7,8000@6,7500@7,7500@Calculado
XYZ@20261211@1@x@y@1@1@1@1@1@1@1@1@1@x
"""


class Parse(unittest.TestCase):
    def test_parse_ms(self):
        rows = anbima_tpf.parse(SAMPLE)
        self.assertEqual(len(rows), 2)
        r = rows[0]
        self.assertEqual((r["kind"], r["date"], r["maturity"]), ("LTN", "2026-12-11", "2027-04-01"))
        self.assertAlmostEqual(r["bid_rate"], 13.6229)
        self.assertAlmostEqual(r["ask_rate"], 13.5902)
        self.assertAlmostEqual(r["rate"], 13.6044)
        self.assertAlmostEqual(r["pu"], 963.237029)
        self.assertAlmostEqual(r["high_d0"], 13.7829)
        self.assertEqual(r["criterion"], "Calculado")

    def test_fixture_rows(self):
        rows = anbima_tpf.fixture_rows(date(2026, 12, 11))
        self.assertEqual({r["kind"] for r in rows}, {"LTN", "NTN-F", "NTN-B", "LFT"})


class Math(unittest.TestCase):
    def test_ns_fit_recovers_curve(self):
        beta, lam = (12.0, 1.5, -2.0), 2.0
        pts = [(t, sum(b * f for b, f in zip(beta, pxam.ns_basis(t, lam)))) for t in (0.3, 0.8, 1.5, 3, 5, 8, 12)]
        fit = pxam.ns_fit(pts)
        self.assertEqual(fit["lambda"], 2.0)
        self.assertLess(fit["rmse"], 1e-9)
        self.assertAlmostEqual(pxam.ns_eval(fit, 4.0), sum(b * f for b, f in zip(beta, pxam.ns_basis(4.0, lam))), places=8)

    def test_small_samples(self):
        self.assertIsNone(pxam.ns_fit([(1, 10.0)]))
        lin = pxam.ns_fit([(1, 10.0), (3, 11.0)])
        self.assertEqual(lin["kind"], "linear")
        self.assertAlmostEqual(pxam.ns_eval(lin, 2), 10.5)
        self.assertIsNone(pxam.ns_eval(None, 1))

    def test_composite_and_confidence(self):
        self.assertEqual(pxam.composite([1.0, None, 3.0, 2.0]), 2.0)
        self.assertIsNone(pxam.composite([None]))
        self.assertEqual(pxam.confidence(30, 5), "alta")
        self.assertEqual(pxam.confidence(90, 20), "media")
        self.assertEqual(pxam.confidence(150, 5), "baixa")
        self.assertIsNone(pxam.confidence(None, None))
        self.assertIsNone(pxam.mid(1.0, None))


class Rows(unittest.TestCase):
    def test_tpf_rows(self):
        anb = anbima_tpf.fixture_rows(date(2026, 12, 11))
        ltn = next(r for r in anb if r["kind"] == "LTN")
        td = {("LTN", ltn["maturity"]): {"buy_rate": 13.5, "sell_rate": 13.7, "buy_price": 960.0, "sell_price": 958.0,
                                         "date": "2026-12-11", "name": "Tesouro Prefixado"}}
        rows, fits = pxam.tpf_rows(anb, td)
        self.assertEqual(len(rows), len(anb))
        r = next(x for x in rows if x["maturity"] == ltn["maturity"])
        self.assertAlmostEqual(r["td_buy_rate"], 13.5)
        self.assertEqual(r["sources_used"], 4)
        self.assertIsNotNone(r["composite_pu"])
        self.assertLess(r["bid_pu"], r["ask_pu"])                     # higher (buy) rate = lower price
        self.assertAlmostEqual(r["interval_bp"], (r["high_d0"] - r["low_d0"]) * 100)
        b = next(x for x in rows if x["kind"] == "NTN-B")
        self.assertIsNotNone(b["vna_implied"])
        # composite PU at the indicative rate equals ANBIMA's PU when the composite is the indicative rate
        self.assertAlmostEqual(pxam._price_at("NTN-B", date.fromisoformat(b["maturity"]), date(2026, 12, 11), b["rate"], b["vna_implied"]),
                               b["pu"], places=4)
        self.assertIn("pre", fits)

    def test_deb_rows_filter(self):
        anb, _ = pxam._deb_fixture()
        rows, fits = pxam.deb_rows(anb)
        self.assertEqual(len(rows), len(anb))
        self.assertTrue(all(r["family"] in ("di_spread", "ipca", "di_pct") for r in rows))
        pct = next(r for r in rows if r["family"] == "di_pct")
        self.assertIsNone(pct["composite_pu"])
        ipca, _ = pxam.deb_rows(anb, family="ipca")
        self.assertEqual(len(ipca), 4)
        one, _ = pxam.deb_rows(anb, q="bbbb")
        self.assertEqual([r["code"] for r in one], ["BBBB12"])


class Route(unittest.TestCase):
    def test_route_fixtures(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            r = pxam.h_pxam({})
            self.assertEqual(r["kind"], "TPF")
            self.assertTrue(r["fixture"])
            self.assertTrue(r["rows"])
            self.assertEqual(len(r["sources"]), 3)
            d = pxam.h_pxam({"kind": "DEB", "index": "ipca"})
            self.assertEqual(d["count"], 4)
            for bad in ({"kind": "X"}, {"kind": "DEB", "index": "abc"}):
                with self.assertRaises(ValueError):
                    pxam.h_pxam(bad)


if __name__ == "__main__":
    unittest.main()
