import _isolation  # noqa: F401  (must come first: pins state/data dirs to a temp folder)

"""SRCH / COMB (fisearch): query words, filters, Tesouro rows, suggestions, comparables and differential statistics.
No network: SND, ANBIMA and the sector table are replaced by small fixtures."""

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import fisearch as fs

TODAY = date(2026, 12, 1)


def snd_row(code, issuer, cnpj, index, indexer, maturity, outstanding, incent=False, active=True, isin=None):
    return {"code": code, "issuer": issuer, "cnpj": cnpj, "index": index, "indexer": indexer, "maturity": maturity,
            "outstanding": outstanding, "incentivized": incent, "active": active, "isin": isin}


ROWS = [
    snd_row("ALFA17", "ALFA ENERGIA S/A", "11111111000111", "IPCA", "IPCA + 6%", "2031-12-15", 2e9, True, isin="BRALFADBS011"),
    snd_row("ALFA27", "ALFA ENERGIA S/A", "11111111000111", "IPCA", "IPCA + 6,5%", "2036-06-15", 1e9, True),
    snd_row("BETA12", "BETA SANEAMENTO S/A", "22222222000122", "IPCA", "IPCA + 5,8%", "2032-03-15", 8e8, True),
    snd_row("GAMA21", "GAMA LOGISTICA S/A", "33333333000133", "IPCA", "IPCA + 7%", "2031-06-15", 3e8),
    snd_row("DELT11", "DELTA TELECOM S/A", "44444444000144", "DI", "DI + 1,4%", "2029-12-15", 6e8),
    snd_row("VELH10", "VELHA S/A", "55555555000155", "IPCA", "IPCA + 4%", "2020-01-15", 1e8, active=False),
]
ANB = {"ALFA17": {"rate": 7.1, "pu": 1010.0, "pct_par": 99.0, "duration": 4.5 * 252, "index_label": "IPCA + 6,0000%", "date": "2026-11-30"},
       "ALFA27": {"rate": 7.4, "pu": 990.0, "pct_par": 97.0, "duration": 7.0 * 252, "index_label": "IPCA + 6,5000%", "date": "2026-11-30"},
       "BETA12": {"rate": 6.9, "pu": 1020.0, "pct_par": 101.0, "duration": 4.2 * 252, "index_label": "IPCA + 5,8000%", "date": "2026-11-30"},
       "DELT11": {"rate": 1.5, "pu": 1001.0, "pct_par": 100.1, "duration": 2.5 * 252, "index_label": "DI + 1,4000%", "date": "2026-11-30"}}
SECTORS = {"11111111000111": "Energia Elétrica", "22222222000122": "Saneamento, Serv. Água e Gás", "44444444000144": "Telecomunicações"}


class QueryTest(unittest.TestCase):
    def test_parse_query_words(self):
        self.assertEqual(fs.parse_query("ipca 5-10a incentivada setor:energia alfa"),
                         {"index": "IPCA", "years": (5.0, 10.0), "incent": True, "sector": "energia", "q": "alfa"})
        self.assertEqual(fs.parse_query("di 3 anos anbima tesouro todas saldo>500")["years"], (2.0, 4.0))
        f = fs.parse_query('PRÉ 10y setor:"energia eletrica" BRALFADBS011')
        self.assertEqual((f["index"], f["years"], f["sector"], f["q"]), ("PRE", (9.0, 11.0), "energia eletrica", "BRALFADBS011"))
        self.assertEqual(fs.parse_query(""), {})
        self.assertEqual(fs.parse_query("saldo>500")["min_out"], 500.0)

    def test_kind_of_label(self):
        self.assertEqual([fs.kind_of_label(x) for x in ("IPCA + 6%", "DI + 1,4%", "105% do DI", "PRÉ", "IGP-M", "", "x")],
                         ["ipca", "di_spread", "di_pct", "pre", "igpm", None, None])


class FilterTest(unittest.TestCase):
    def run_f(self, text, **kw):
        f = fs.parse_query(text)
        f.update(kw)
        return [r["code"] for r in fs.filter_rows(ROWS, f, ANB, SECTORS, today=TODAY)]

    def test_filters(self):
        self.assertEqual(self.run_f(""), ["ALFA17", "ALFA27", "BETA12", "DELT11", "GAMA21"])  # rated first, then size
        self.assertEqual(self.run_f("ipca 4-6a"), ["ALFA17", "BETA12", "GAMA21"])
        self.assertEqual(self.run_f("ipca incentivada setor:saneamento"), ["BETA12"])
        self.assertEqual(self.run_f("di"), ["DELT11"])
        self.assertEqual(self.run_f("anbima saldo>900"), ["ALFA17", "ALFA27"])
        self.assertEqual(self.run_f("alfa"), ["ALFA17", "ALFA27"])
        self.assertEqual(self.run_f("BRALFADBS011"), ["ALFA17"])
        self.assertEqual(self.run_f("22.222.222/0001-22"), ["BETA12"])
        self.assertIn("VELH10", self.run_f("todas"))
        self.assertEqual(self.run_f("alfa", ), self.run_f("ALFA"))
        self.assertEqual(self.run_f("BETA12 ALFA27, BRALFADBS011"), ["ALFA17", "ALFA27", "BETA12"])  # a dropped list

    def test_row_shape(self):
        r = fs.filter_rows(ROWS, {"q": "ALFA17"}, ANB, SECTORS, today=TODAY)[0]
        self.assertEqual((r["kind"], r["sector"], r["rate_kind"], r["duration"], r["rate"]), ("DEB", "Energia Elétrica", "ipca", 4.5, 7.1))
        self.assertAlmostEqual(r["years"], 5.04, places=2)
        self.assertEqual(r["indexer"], "IPCA + 6,0000%")

    def test_ticker_matches_issuer_cnpj(self):
        rows = fs.filter_rows(ROWS, {"q": "ALFA3"}, ANB, SECTORS, today=TODAY, cnpj_of_ticker="11111111000111")
        self.assertEqual([r["code"] for r in rows], ["ALFA17", "ALFA27"])

    def test_tesouro_rows(self):
        titles = [{"symbol": "tesouro-ipca-15052035", "name": "Tesouro IPCA+ 2035", "indexer": "ipca", "maturity": "2035-05-15", "buy_rate": 7.0},
                  {"symbol": "tesouro-prefixado-01012029", "name": "Tesouro Prefixado 2029", "indexer": "prefixado", "maturity": "2029-01-01"}]
        self.assertEqual([r["code"] for r in fs.tesouro_rows(titles, {"index": "IPCA"}, TODAY)], ["tesouro-ipca-15052035"])
        self.assertEqual([r["code"] for r in fs.tesouro_rows(titles, {"years": (1, 3)}, TODAY)], ["tesouro-prefixado-01012029"])

    def test_search_route_and_notes(self):
        with mock.patch.object(fs.deb, "snd", return_value=(ROWS, {"fetched_at": "t"})), \
             mock.patch.object(fs.deb, "anbima_latest", return_value=(ANB, "2026-11-30", [])), \
             mock.patch.object(fs, "_sectors_by_cnpj", return_value=SECTORS):
            d = fs.h_srch({"q": "ipca", "ymin": "4", "ymax": "6", "incent": "1"})
        self.assertEqual([r["code"] for r in d["rows"]], ["ALFA17", "BETA12"])
        self.assertEqual(d["filters"]["years"], [4.0, 6.0])
        self.assertTrue(any("Rating" in n for n in d["notes"]))
        self.assertEqual(d["anbima_date"], "2026-11-30")


class SuggestTest(unittest.TestCase):
    def test_suggestions_keep_the_head_of_the_query(self):
        with mock.patch.object(fs.deb, "snd", return_value=(ROWS, {})), \
             mock.patch.object(fs, "_sectors_by_cnpj", return_value=SECTORS):
            s = fs.suggest("ipca inc")["suggestions"]
            self.assertEqual(s[0], {"value": "ipca incentivada", "label": "Incentivada (Lei 12.431)", "kind": "flag"})
            s = fs.suggest("ipca energ")["suggestions"]
            self.assertIn('ipca setor:"energia elétrica"', [x["value"] for x in s])
            s = fs.suggest("al")["suggestions"]
            self.assertTrue(any(x["kind"] == "issuer" for x in s))
            self.assertTrue(any(x["value"] == "ALFA17" for x in s))
            self.assertEqual(len(fs.suggest("")["suggestions"]), 8)


class CombTest(unittest.TestCase):
    def test_diff_stats(self):
        a = [("d1", 7.0), ("d2", 7.2), ("d3", 7.4), ("d4", 7.9)]
        b = [("d1", 6.0), ("d2", 6.1), ("d4", 6.0)]
        s = fs.diff_stats(a, b, window=60)
        self.assertEqual((s["n"], s["first"]), (3, "d1"))
        self.assertAlmostEqual(s["last"], 1.9)
        self.assertAlmostEqual(s["mean"], (1.0 + 1.1 + 1.9) / 3)
        self.assertAlmostEqual(s["min"], 1.0)
        self.assertIsNotNone(s["z"])
        self.assertEqual(fs.diff_stats(a, [], 10)["n"], 0)
        self.assertEqual(fs.diff_stats(a, b, window=2)["n"], 2)

    def test_comparables_same_kind_similar_duration_sector_first(self):
        rows = fs.filter_rows(ROWS, {}, ANB, {**SECTORS, "33333333000133": "Energia Elétrica"}, today=TODAY)
        target = next(r for r in rows if r["code"] == "ALFA17")
        got = fs.comparables(target, rows, n=5)
        # ALFA27 is the same issuer, DELT11 another indexer, GAMA21 has no ANBIMA rate: only BETA12 qualifies
        self.assertEqual([r["code"] for r in got], ["BETA12"])
        self.assertFalse(got[0]["same_sector"])

    def test_comb(self):
        hist = {"ALFA17": [("2026-11-%02d" % d, 7.0 + d / 100) for d in range(1, 31)],
                "BETA12": [("2026-11-%02d" % d, 6.9) for d in range(1, 31)],
                "ALFA27": [("2026-11-%02d" % d, 7.4) for d in range(20, 31)]}
        with mock.patch.object(fs.deb, "snd", return_value=(ROWS, {"fetched_at": "t"})), \
             mock.patch.object(fs.deb, "anbima_latest", return_value=(ANB, "2026-11-30", [])), \
             mock.patch.object(fs, "_sectors_by_cnpj", return_value=SECTORS), \
             mock.patch.object(fs, "_history", side_effect=lambda codes: {c: hist.get(c, []) for c in codes}):
            d = fs.h_comb({"window": "20"}, "alfa17")
            with self.assertRaises(LookupError):
                fs.comb("NADA11")
        self.assertEqual(d["code"], "ALFA17")
        self.assertEqual([r["code"] for r in d["issuer"]], ["ALFA27"])
        self.assertEqual([r["code"] for r in d["comparables"]], ["BETA12"])
        c = d["comparables"][0]
        self.assertAlmostEqual(c["diff"], 7.1 - 6.9)
        self.assertEqual(c["hist"]["n"], 20)
        self.assertEqual(d["issuer"][0]["hist"]["n"], 11)
        self.assertEqual(d["target"]["history_days"], 30)


if __name__ == "__main__":
    unittest.main()
