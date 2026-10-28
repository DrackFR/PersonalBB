"""RELS: issuer matching, class kinds and the assembled BR / US views with mocked sources (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import debentures, movers, relsec
from personalbb_worker.markets import route

STOCKS = [
    {"ticker": "PETR4", "name": "PETROLEO BRASILEIRO S.A. PETROBRAS", "close": 52.55, "change_pct": -0.0045, "volume": 19391800},
    {"ticker": "PETR3", "name": "PETROLEO BRASILEIRO S.A. PETROBRAS", "close": 59.34, "change_pct": -0.005, "volume": 4917200},
    {"ticker": "PETR4F", "name": "PETROLEO BRASILEIRO S.A. PETROBRAS", "close": 52.57, "change_pct": -0.0066, "volume": 106959},
    {"ticker": "PRIO3", "name": "PRIO", "close": 40.0, "change_pct": 0.01, "volume": 1},
]
BDRS = [{"ticker": "AAPL34", "name": "AAPL34", "close": 92.82, "change_pct": -0.0017, "volume": 100124},
        {"ticker": "AAPL11", "name": "x", "close": 1.0, "change_pct": 0, "volume": 1},
        {"ticker": "AALL34", "name": "AALL34", "close": 1.0, "change_pct": 0, "volume": 1}]
REG = {"PETR3": {"TckrSymb": "PETR3", "ISIN": "BRPETRACNOR9", "SpcfctnCd": "ON      N2", "MktCptlstn": 7442231382, "CorpGovnLvlNm": "NIVEL 2"},
       "PETR4": {"TckrSymb": "PETR4", "ISIN": "BRPETRACNPR6", "SpcfctnCd": "PN      N2", "MktCptlstn": 5446501379, "CorpGovnLvlNm": "NIVEL 2"},
       "AAPL34": {"TckrSymb": "AAPL34", "ISIN": "BRAAPLBDR004", "SpcfctnCd": "DRN", "CrpnNm": "APPLE INC."}}


class PureTest(unittest.TestCase):
    def test_same_issuer(self):
        self.assertTrue(relsec.same_issuer("APPLE INC.", "Apple Inc."))
        self.assertTrue(relsec.same_issuer("ALPHABET INC.", "Alphabet Inc."))
        self.assertFalse(relsec.same_issuer("AMERICAN AIRLINES GROUP INC", "Apple Inc."))
        self.assertFalse(relsec.same_issuer(None, "Apple Inc."))

    def test_class_kind(self):
        self.assertEqual(relsec.class_kind("PETR4", "PN      N2"), "PN")
        self.assertEqual(relsec.class_kind("SANB11"), "UNIT")
        self.assertEqual(relsec.class_kind("BRKM5"), "PNA")
        self.assertEqual(relsec.class_kind("AAPL34", "DRN"), "BDR")


class ViewTest(unittest.TestCase):
    def test_br(self):
        quotes = {"PBR": {"ticker": "PBR.US", "last": 22.1, "r1d": -0.009}, "PBR-A": {"ticker": "PBR-A.US", "last": 19.64, "r1d": -0.006}}
        deb_rows = [{"code": "PETR17", "indexer": "IPCA + 3,6%", "maturity": "2029-09-15", "issue_date": "2019-08-15",
                     "outstanding": 2.2e9, "issue_size": 1.5e9, "incentivized": True, "series": "001", "issue_no": "007"}]
        with mock.patch.object(movers, "universe", return_value=STOCKS), \
             mock.patch.object(relsec, "_registry", side_effect=lambda t, e: REG.get(t)), \
             mock.patch.object(relsec, "_option_expiries", return_value=None), \
             mock.patch.object(relsec, "_us_quotes", return_value=quotes), \
             mock.patch.object(relsec, "_ptax", return_value=(5.342, "2026-10-28")), \
             mock.patch.object(relsec, "_sec", return_value={"name": "PETROBRAS - PETROLEO BRASILEIRO SA", "cik": 1119639}), \
             mock.patch.object(debentures, "cnpj_for", return_value=("33000167000101", "PETROBRAS")), \
             mock.patch.object(debentures, "anbima_latest", return_value=({"PETR17": {"rate": 7.22, "pu": 1346.5, "pct_par": 91.0,
                                                                                    "index_label": "IPCA + 3,6%"}}, "2026-10-27", [])), \
             mock.patch.object(debentures, "by_cnpj", return_value=deb_rows):
            d = relsec.br_rels("PETR4")
        self.assertEqual([c["ticker"] for c in d["classes"]], ["PETR3", "PETR4"])  # no fractional lot, no other root
        self.assertEqual(d["classes"][1]["kind"], "PN")
        self.assertEqual(d["classes"][1]["shares"], 5446501379)
        pbr = d["adrs"][0]
        self.assertEqual((pbr["symbol"], pbr["underlying_class"], pbr["ratio"]), ("PBR", "PETR3", 2))
        self.assertAlmostEqual(pbr["implied_brl"], 22.1 * 5.342 / 2)
        self.assertAlmostEqual(pbr["parity"], 22.1 * 5.342 / 2 / 59.34 - 1)
        self.assertEqual(d["debentures"][0]["rate"], 7.22)

    def test_us_bdrs_confirmed_by_name(self):
        with mock.patch.object(movers, "universe", return_value=BDRS), \
             mock.patch.object(relsec, "_registry", side_effect=lambda t, e: REG.get(t)), \
             mock.patch.object(relsec, "_sec", return_value={"name": "Apple Inc.", "cik": 320193}), \
             mock.patch.object(relsec, "_us_quotes", return_value={}):
            d = relsec.us_rels(route("AAPL.US"))
        self.assertEqual([b["ticker"] for b in d["bdrs"]], ["AAPL34"])  # AAPL11 is not a BDR code; AALL34 another root
        self.assertTrue(d["bdrs"][0]["confirmed"])


if __name__ == "__main__":
    unittest.main()
