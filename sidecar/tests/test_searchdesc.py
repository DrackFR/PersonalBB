"""Search dropdown descriptions (searchdesc.describe) and their use in /api/search, offline."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import app, config, store
from personalbb_worker.searchdesc import describe


class B3SuffixTest(unittest.TestCase):
    def test_share_classes(self):
        for tk, kind in (("PETR3", "Ação ON"), ("PETR4", "Ação PN"), ("USIM5", "Ação PNA"), ("USIM6", "Ação PNB"),
                         ("ELET7", "Ação PNC"), ("ABCD8", "Ação PND")):
            d = describe(tk, "Empresa", "EQ")
            self.assertEqual((d["market"], d["kind"]), ("B3", kind), tk)
        self.assertEqual(describe("PETR4", "Petrobras", "EQ")["desc"], "Petrobras · ação preferencial (PN) · B3")
        self.assertEqual(describe("PETR4", "Petrobras", "EQ")["desc_en"], "Petrobras · preferred share (PN) · B3")

    def test_rights_receipts_and_odd_lot(self):
        self.assertEqual(describe("ABCD1")["kind"], "Direito ON")
        self.assertEqual(describe("ABCD10")["kind"], "Recibo PN")
        d = describe("PETR4F", "Petrobras", "EQ")
        self.assertEqual(d["kind"], "Ação PN fr.")
        self.assertIn("fracionário", d["desc"])

    def test_bdr(self):
        self.assertEqual(describe("AAPL34", "Apple")["kind"], "BDR")
        self.assertEqual(describe("MSFT34")["desc"], "BDR (recibo de ação estrangeira) · B3")  # no name: capitalised
        self.assertEqual(describe("IVVB39")["kind"], "BDR ETF")
        for tk in ("A1MD34", "M1TA34", "U1BE34"):  # BDR roots with the digit in the 2nd position
            self.assertEqual((describe(tk, "X")["market"], describe(tk, "X")["kind"]), ("B3", "BDR"), tk)
        self.assertEqual(describe("A1MD3", "X")["kind"], "")  # that root shape is a BDR form only

    def test_code_11(self):
        self.assertEqual(describe("TAEE11", "Taesa", "EQ")["kind"], "Unit")  # CVM company with an 11 code
        self.assertEqual(describe("HGLG11", "CSHG Logística FII")["kind"], "FII")
        self.assertEqual(describe("XPML11", "XP Malls Fundo de Investimento Imobiliário")["kind"], "FII")
        self.assertEqual(describe("BOVA11", "iShares Ibovespa Fundo de Índice")["kind"], "ETF")
        self.assertEqual(describe("XYZW11", "Fundo X", "ETF")["kind"], "ETF")  # class column wins
        self.assertEqual(describe("RZAG11", "Riza Fiagro")["kind"], "Fiagro")
        # No name and no class: say it is ambiguous instead of guessing.
        self.assertEqual(describe("XXXX11")["kind"], "Unit/ETF/FII")
        self.assertTrue(describe("BOVA11", "iShares Ibovespa Fundo de Índice")["desc"].startswith("iShares"))

    def test_options(self):
        self.assertEqual(describe("PETRK220")["kind"], "Opção de compra")
        self.assertEqual(describe("PETRX30")["kind"], "Opção de venda")
        self.assertIn("PETR", describe("PETRK220")["desc"])


class OtherMarketsTest(unittest.TestCase):
    def test_suffixes(self):
        self.assertEqual(describe("AAPL.US", "Apple Inc.")["desc"], "Apple Inc. · ação · EUA")
        self.assertEqual(describe("AAPL.US", "Apple Inc.")["market"], "US")
        self.assertEqual(describe("SPY.US", "SPDR S&P 500 ETF Trust")["kind"], "ETF")
        d = describe("BTC-USD.CRYPTO", "Bitcoin (cripto, USD)")
        self.assertEqual((d["market"], d["desc"]), ("Cripto", "Bitcoin · criptoativo em USD"))
        self.assertEqual(describe("CDI.IDX", "CDI acumulado (base 100) (índice)")["market"], "Índice")
        self.assertEqual(describe("CDI.IDX", "CDI acumulado (base 100) (índice)")["desc"],
                         "CDI acumulado (base 100) · índice / taxa")
        self.assertEqual(describe("BRENT.CMD", "Petróleo Brent (commodity)")["market"], "Commodity")
        self.assertEqual(describe("USDBRL.FX", "Dólar")["market"], "Moeda")

    def test_unknown_shape_invents_nothing(self):
        self.assertEqual(describe("XYZ", None), {"market": "", "kind": "", "kind_en": "", "desc": "", "desc_en": ""})
        self.assertEqual(describe("XYZ", "Algo")["desc"], "Algo")


class SearchEndpointTest(unittest.TestCase):
    def setUp(self):
        conn = store.db()
        conn.execute("DELETE FROM security WHERE ticker IN ('ZZZT3','ZZZT4','ZZZT11')")
        for tk in ("ZZZT3", "ZZZT4", "ZZZT11"):
            conn.execute("INSERT INTO security (id, ticker, name, class, source, ingested_at) VALUES (?,?,?,?,?,?)",
                         (f"BR:{tk}", tk, "Zeta Teste", "EQ", "test", "2026-10-31T00:00:00Z"))
        conn.commit()

    def test_items_enriched(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            items = {x["ticker"]: x for x in app.h_search({"q": "zzzt"})["items"]}
        self.assertEqual(items["ZZZT4"]["kind"], "Ação PN")
        self.assertEqual(items["ZZZT11"]["kind"], "Unit")
        self.assertEqual(items["ZZZT3"]["desc"], "Zeta Teste · ação ordinária (ON) · B3")
        self.assertEqual(items["ZZZT3"]["market"], "B3")
        self.assertNotIn("class", items["ZZZT3"])

    def test_suffix_route_enriched(self):
        item = app.h_search({"q": "brent.cmd"})["items"][0]
        self.assertEqual((item["ticker"], item["market"]), ("BRENT.CMD", "Commodity"))

    def test_fixture_ticker(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            demo = app.h_search({"q": "DEMO"})["items"][0]
        self.assertEqual((demo["ticker"], demo["kind"], demo["market"]), ("DEMO3", "Ação ON", "B3"))


if __name__ == "__main__":
    unittest.main()
