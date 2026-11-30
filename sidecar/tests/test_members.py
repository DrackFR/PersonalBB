"""MEMB: B3 portfolio-of-the-day parsing, pagination, cache and the weights() helper (network mocked).
Rows mirror the live GetPortfolioDay payload (segment "2", 2026-10-28), trimmed."""

from _isolation import TMP as _TMP  # noqa: F401

import base64
import json
import unittest
from unittest import mock

from personalbb_worker import members, store
from personalbb_worker.net import SourceError

HEADER = {"date": "28/10/26", "text": "Quantidade Teórica Total", "part": "100,000", "partAcum": "100,000",
          "textReductor": "Redutor", "reductor": "13.999.429,66674930", "theoricalQty": "93.803.750.400"}
ROWS = [
    {"segment": "Bens Indls / Máqs e Equips", "cod": "WEGE3", "asset": "WEG", "type": "ON      NM", "part": "2,741",
     "partAcum": "2,741", "theoricalQty": "1.460.506.056"},
    {"segment": "Bens Indls / Mat Transporte", "cod": "EMBJ3", "asset": "EMBRAER", "type": "ON      NM", "part": "2,818",
     "partAcum": "2,937", "theoricalQty": "711.833.141"},
    {"segment": "Petróleo, Gás e Biocombustíveis / Petróleo, Gás e Biocombustíveis", "cod": "PETR4", "asset": "PETROBRAS",
     "type": "PN  ED  N2", "part": "7,512", "partAcum": "11,2", "theoricalQty": "4.410.957.710"},
    {"segment": "Bens Indls / Mat Transporte", "cod": "POMO4", "asset": "MARCOPOLO", "type": "PN      N2", "part": "0,119",
     "partAcum": "2,937", "theoricalQty": "728.945.103"},
]


def page(results, n=1, pages=1):
    return {"page": {"pageNumber": n, "pageSize": 120, "totalRecords": 4, "totalPages": pages}, "header": HEADER, "results": results}


def _query(url: str) -> dict:
    return json.loads(base64.b64decode(url.rsplit("/", 1)[1]))


class ParseTest(unittest.TestCase):
    def test_numbers_and_sorting(self):
        d = members.parse("IBOV", {"header": HEADER, "results": ROWS})
        self.assertEqual([r["ticker"] for r in d["rows"]], ["PETR4", "EMBJ3", "WEGE3", "POMO4"])
        petr = d["rows"][0]
        self.assertAlmostEqual(petr["weight"], 0.07512)
        self.assertEqual(petr["qty"], 4410957710)
        self.assertEqual(petr["type"], "PN ED N2")
        self.assertEqual(petr["rank"], 1)
        self.assertEqual(d["rows"][1]["sector"], "Bens Indls")
        self.assertEqual(d["rows"][1]["subsector"], "Mat Transporte")
        self.assertEqual(d["date"], "2026-10-28")
        self.assertAlmostEqual(d["reductor"], 13999429.6667493)
        self.assertEqual(d["total_qty"], 93803750400)
        bens = next(s for s in d["sectors"] if s["sector"] == "Bens Indls")
        self.assertEqual(bens["count"], 3)
        self.assertAlmostEqual(bens["weight"], 0.02741 + 0.02818 + 0.00119)

    def test_missing_weight_is_none_not_zero(self):
        d = members.parse("IBOV", {"header": HEADER, "results": [{**ROWS[0], "part": ""}]})
        self.assertIsNone(d["rows"][0]["weight"])

    def test_codes(self):
        self.assertEqual(members.code("ibrx100"), "IBXX")
        self.assertEqual(members.code("^IBOV"), "IBOV")
        self.assertEqual(members.code("smll"), "SMLL")
        with self.assertRaises(ValueError):
            members.code("XXXX")


class FetchTest(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'memb:%'")
        store.db().commit()

    def test_pages_cache_and_weights(self):
        calls = []

        def fake(url, source, *a, **k):
            q = _query(url)
            calls.append(q)
            self.assertEqual(q["segment"], "2")
            return page(ROWS[:2], 1, 2) if q["pageNumber"] == 1 else page(ROWS[2:], 2, 2)

        with mock.patch.object(members, "get_json", side_effect=fake):
            d = members.members("ibov")
            self.assertEqual(d["count"], 4)
            self.assertEqual(len(calls), 2)
            w = members.weights("IBOV")         # served from the kv cache
            self.assertEqual(len(calls), 2)
        self.assertAlmostEqual(w["PETR4"], 0.07512)
        self.assertEqual(d["index"], "IBOV")
        self.assertFalse(d["stale"])

    def test_stale_copy_when_b3_fails(self):
        with mock.patch.object(members, "get_json", return_value=page(ROWS)):
            members.members("SMLL")
        with mock.patch.object(members, "get_json", side_effect=SourceError("B3", "HTTP 503", 503)):
            d = members.members("SMLL", force=True)
        self.assertEqual(d["count"], 4)

    def test_empty_portfolio_is_an_error(self):
        # brapi (the second source since 2026-11-29) fails too: B3's error is the one raised
        with mock.patch.object(members, "get_json", return_value=page([])),                 mock.patch("personalbb_worker.funds2.index_members", side_effect=SourceError("brapi", "HTTP 503", 503)):
            with self.assertRaises(SourceError):
                members.members("IDIV")


if __name__ == "__main__":
    unittest.main()
