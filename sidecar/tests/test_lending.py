"""SI: B3 BDI lending tables + FINRA short interest parsing, storage and the assembled view (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import lending
from personalbb_worker.sources import b3_bdi, finra

T = "2026-10-26T00:00:00"
T2 = "2026-10-27T00:00:00"


def _open_row(day, market, qty, avg, bal, tk="PETR4"):
    # BTBLendingOpenPosition column order as served by arquivos.b3.com.br/bdi (2026-10-28)
    cols = ["RptDt", "DtRef", "TckrSymb", "ISIN", "Company", "Type", "Market", "StockBalance", "AvgPric", "Balance"]
    return dict(zip(cols, [day, day, tk, "BRPETRACNPR6", "PETROLEO BRASILEIRO S.A. PETROBRAS", "PN      N2", market, qty, avg, bal]))


def _loan_row(day, market, contracts, qty, rates, value, tk="PETR4"):
    cols = ["RptDt", "DtRef", "TckrSymb", "ISIN", "Company", "Market", "QtyCtrctsDay", "ValCtrctsDay", "DnrMinRate",
            "DnrAvrgRate", "DnrMaxRate", "TkrMinRate", "TkrAvrgRate", "TkrMaxRate", "BRLValue", "Dnr", "Tkr"]
    return dict(zip(cols, [day, day, tk, "BRPETRACNPR6", "PETROBRAS", market, contracts, qty, *rates, *rates, value, None, None]))


OPEN = [
    _open_row(T, "Neg. Eletrônica D+1", 80_000_000, 55.1, 4.4e9),
    _open_row(T, "Registro", 120_000_000, 53.9, 6.5e9),
    _open_row(T, "Total", 200_000_000, None, 10.9e9),
    _open_row(T2, "Neg. Eletrônica D+0", 300_000, 54.3, 1.7e7),
    _open_row(T2, "Neg. Eletrônica D+1", 86_000_000, 55.2, 4.7e9),
    _open_row(T2, "Registro", 124_000_000, 53.9, 6.7e9),
    _open_row(T2, "Total", 210_300_000, None, 11.4e9),
    _open_row(T2, "Total", 5, None, 50.0, tk="PETR4F"),  # the API filter is per code; never mix codes
]
LOANS = [
    _loan_row(T2, "Registro", 372, 12_000_000, (0.0003, 0.0004, 0.0052), 6.0e8),
    _loan_row(T2, "Neg. Eletrônica D+0", 0, 0, (0.0003, 0.0004, 0.0052), 0),
    _loan_row(T2, "Neg. Eletrônica D+1", 187, 9_000_000, (0.0003, 0.0004, 0.0052), 4.6e8),
]


class ParseTest(unittest.TestCase):
    def test_market_keys(self):
        self.assertEqual(lending.market_key("Neg. Eletrônica D+1"), "D+1")
        self.assertEqual(lending.market_key("Neg. Eletrônica D+0"), "D+0")
        self.assertEqual(lending.market_key("Registro"), "REG")
        self.assertEqual(lending.market_key("Total"), "TOTAL")

    def test_open_and_loans(self):
        o = lending.parse_open(OPEN, "PETR4")
        self.assertEqual(len(o), 7)
        self.assertEqual(o[0]["kind"], "PN N2")
        loans = lending.parse_loans(LOANS, "PETR4")
        self.assertEqual(len(loans), 1)
        x = loans[0]
        self.assertEqual(x["contracts"], 559)
        self.assertEqual(x["qty"], 21_000_000)
        self.assertAlmostEqual(x["tkr_avg"], 0.0004)
        self.assertAlmostEqual(x["tkr_max"], 0.0052)
        h = lending.merge_history(o, loans)
        self.assertEqual([r["date"] for r in h], ["2026-10-26", "2026-10-27"])
        self.assertEqual(h[-1]["qty"], 210_300_000)
        self.assertEqual(set(h[-1]["markets"]), {"D+0", "D+1", "REG"})
        self.assertEqual(h[-1]["new_qty"], 21_000_000)
        self.assertIsNone(h[0].get("tkr_avg"))

    def test_total_missing_sums_markets(self):
        o = lending.parse_open([r for r in OPEN if r["Market"] != "Total"], "PETR4")
        h = lending.merge_history(o, [])
        self.assertEqual(h[0]["qty"], 200_000_000)

    def test_bdi_parse(self):
        payload = {"table": {"columns": [{"name": "RptDt", "friendlyNamePt": "Data"}, {"name": "TckrSymb", "friendlyNamePt": "Código"}],
                             "values": [[T, "PETR4"], [T2, "VALE3"]], "pageCount": 1}, "status": 4, "lastUpdateDate": "2026-10-27T02:42:48"}
        p = b3_bdi.parse(payload)
        self.assertEqual(p["rows"][1], {"RptDt": T2, "TckrSymb": "VALE3"})
        self.assertEqual(p["page_count"], 1)
        self.assertEqual(b3_bdi.day(T2), "2026-10-27")


class ViewTest(unittest.TestCase):
    def test_br_view_saves_and_merges(self):
        def table(name, d0, d1, code=None, **kw):
            rows = OPEN if name == lending.OPEN else LOANS
            return {"rows": rows, "source": b3_bdi.SOURCE, "ingested_at": "2026-10-28T10:00:00+00:00", "stale": False,
                    "error": None, "truncated": False}
        with mock.patch.object(b3_bdi, "workday", return_value="2026-10-27"), \
             mock.patch.object(b3_bdi, "table", side_effect=table), \
             mock.patch.object(lending, "_free_float", return_value={"qty": 4.41e9, "class": "PN"}), \
             mock.patch.object(lending, "_class_shares", return_value={"qty": 5.4465e9}), \
             mock.patch.object(lending, "_adv", return_value=50e6):
            d = lending.br_lending("PETR4")
        lat = d["latest"]
        self.assertEqual(lat["qty"], 210_300_000)
        self.assertAlmostEqual(lat["pct_free_float"], 210_300_000 / 4.41e9)
        self.assertAlmostEqual(lat["days_to_cover"], 210_300_000 / 50e6)
        self.assertAlmostEqual(lat["tkr_avg"], 0.0004)
        self.assertEqual(lat["chg_since"], "2026-10-26")
        self.assertAlmostEqual(lat["chg"], 210_300_000 / 200_000_000 - 1)
        self.assertEqual(d["name"], "PETROLEO BRASILEIRO S.A. PETROBRAS")
        # stored locally: a later failure still serves the accumulated history
        with mock.patch.object(b3_bdi, "workday", return_value="2026-10-27"), \
             mock.patch.object(b3_bdi, "table", side_effect=lending.SourceError("B3 BDI", "down")), \
             mock.patch.object(lending, "_free_float", return_value=None), \
             mock.patch.object(lending, "_class_shares", return_value=None), \
             mock.patch.object(lending, "_adv", return_value=None):
            d2 = lending.br_lending("PETR4")
        self.assertEqual(len(d2["history"]), 2)
        self.assertTrue(d2["errors"])


class FinraTest(unittest.TestCase):
    def test_parse(self):
        raw = [{"settlementDate": "2026-10-15", "symbolCode": "AAPL", "issueName": "Apple Inc. Common Stock",
                "marketClassCode": "NNM", "currentShortPositionQuantity": 131591865, "previousShortPositionQuantity": 120763539,
                "changePreviousNumber": 10828326, "changePercent": 8.97, "averageDailyVolumeQuantity": 35498663,
                "daysToCoverQuantity": 3.71, "revisionFlag": None, "stockSplitFlag": None},
               {"settlementDate": "2026-09-30", "symbolCode": "AAPL", "currentShortPositionQuantity": 120763539,
                "changePercent": -1.5, "revisionFlag": "R"}]
        rows = finra.parse(raw)
        self.assertEqual([r["date"] for r in rows], ["2026-09-30", "2026-10-15"])
        self.assertAlmostEqual(rows[1]["change_pct"], 0.0897)
        self.assertTrue(rows[0]["revised"])
        self.assertEqual(rows[1]["days_to_cover"], 3.71)


if __name__ == "__main__":
    unittest.main()
