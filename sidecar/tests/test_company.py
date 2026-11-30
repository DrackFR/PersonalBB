"""company.py: FIN statements brapi-first (CVM fallback), HDS shareholders brapi-first (CVM FRE fallback), control
summary, revenue exposure of the portfolio, routes and their ASK classes. Network mocked; payloads are trimmed copies
of brapi v2 answers for the public test tickers (2026-11-29)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import ai_exposure as X, app, company, config, holders
from personalbb_worker.net import SourceError
from personalbb_worker.sources import brapi_stocks as bs

INC = [
    {"type": "yearly", "endDate": "2025-12-31", "consolidationType": "consolidated", "totalRevenue": 497549e6,
     "costOfRevenue": -260551e6, "grossProfit": 236998e6, "totalOperatingExpenses": -91370e6, "salesExpenses": -28954e6,
     "ebit": 145628e6, "financialResult": 4971e6, "incomeBeforeTax": 150599e6, "incomeTaxExpense": -39994e6,
     "netIncome": 110605e6, "netIncomeApplicableToCommonShares": 110129e6, "minorityInterest": 476e6,
     "basicEarningsPerCommonShare": 8.54, "basicEarningsPerPreferredShare": 8.54},
    {"type": "yearly", "endDate": "2024-12-31", "consolidationType": "consolidated", "totalRevenue": 490829e6,
     "ebit": 100e9, "netIncome": 36e9},
    {"type": "yearly", "endDate": "2024-12-31", "consolidationType": "individual", "totalRevenue": 1.0},
]
BANK_BAL = [{"type": "yearly", "endDate": "2025-12-31", "consolidationType": "consolidated", "totalAssets": 3066169e6,
             "totalCurrentAssets": None, "cash": 37144e6}]
SHARE = {
    "cnpj": "33000167000101", "companyName": "PETROLEO BRASILEIRO S.A. PETROBRAS",
    "filing": {"archiveYear": 2026, "referenceDate": "2026-12-31", "version": 13, "filedAt": "2026-11-19",
               "sourceUrl": "http://www.rad.cvm.gov.br/x"},
    "shareholders": [
        {"id": "cnpj:00383281", "kind": "government", "name": "BNDESPAR", "nationality": "Brasil", "isController": False,
         "commonShares": 0, "commonPercent": 0, "preferredShares": 900210496, "preferredPercent": 16.528,
         "totalShares": 900210496, "totalPercent": 6.984, "date": "2026-04-16"},
        {"id": "cnpj:00394460", "kind": "government", "name": "União Federal", "nationality": "Brasil",
         "isController": True, "inShareholderAgreement": False, "commonShares": 3740470811, "commonPercent": 50.26,
         "preferredShares": 0, "preferredPercent": 0, "totalShares": 3740470811, "totalPercent": 29.021, "date": "2026-04-16"},
        {"id": "name:GQG", "kind": "foreign", "name": "GQG Partners LLC", "nationality": "Estados Unidos",
         "isController": False, "commonShares": 371738996, "commonPercent": 4.995, "preferredShares": 347631965,
         "preferredPercent": 6.383, "totalShares": 719370961, "totalPercent": 5.581, "date": "2026-05-21"},
    ],
    "treasury": {"commonShares": 0, "commonPercent": 0, "preferredShares": 0, "preferredPercent": 0, "totalShares": 0, "totalPercent": 0},
    "others": {"commonShares": 3330000000, "commonPercent": 44.745, "preferredShares": 4198659418, "preferredPercent": 77.089,
               "totalShares": 7528659418, "totalPercent": 58.414},
    "freeFloat": {"commonShares": 3478479815, "commonPercent": 46.74, "preferredShares": 4410957710, "preferredPercent": 80.987,
                  "totalShares": 7889437525, "totalPercent": 61.212},
    "holderCounts": {"individuals": 1175160, "companies": 5987, "institutions": 2628},
    "ultimateControllers": [{"id": "cnpj:00394460", "kind": "government", "name": "União Federal"}],
    "chain": [{"level": 1, "owner": {"id": "cnpj:33657248", "kind": "government", "name": "BNDES", "totalPercent": 100,
                                     "isController": True},
               "owned": {"id": "cnpj:00383281", "name": "BNDESPAR"}},
              {"level": 2, "owner": {"id": "cnpj:00383281", "kind": "government", "name": "BNDESPAR (ciclo)", "totalPercent": 1},
               "owned": {"id": "cnpj:33657248", "name": "BNDES"}}],
    "stakes": [{"company": {"name": "BRASKEM S.A.", "symbol": "BRKM3"}, "totalPercent": 36.15, "isController": True}],
}
REV = [
    {"requestedSymbol": "PETR4", "symbol": "PETR4", "type": "company", "name": "PETROBRAS", "years": [
        {"fiscalYear": 2024, "activities": [{"activity": "oil_gas.upstream", "share": 1.0}]},
        {"fiscalYear": 2025, "status": "ok", "activities": [
            {"activity": "oil_gas.refining", "activityLabel": "Refino", "share": 0.5507},
            {"activity": "oil_gas.upstream", "activityLabel": "E&P", "share": 0.3903},
            {"activity": "oil_gas.gas_power", "activityLabel": "Gás e energia", "share": 0.0568},
            {"activity": "other", "activityLabel": "Outros", "share": 0.0022}]}]},
    {"requestedSymbol": "BOVA11", "symbol": "BOVA11", "type": "fund", "years": [],
     "lookThrough": {"referenceDate": "2026-10-31", "coverage": 0.8, "activities": [
         {"activity": "oil_gas.upstream", "activityLabel": "E&P", "weight": 0.5},
         {"activity": "financial.banks", "activityLabel": "Bancos", "weight": 0.3}]}},
    {"requestedSymbol": "XPTO3", "symbol": "XPTO3", "type": "company", "years": []},
]
BOOK = {"weights": {"PETR4": 0.5, "BOVA11": 0.3, "XPTO3": 0.2}, "mv": {}, "value": 1000.0, "covered_weight": 0.9,
        "excluded": ["AAPL.US"], "unpriced": [], "as_of": "2026-11-29"}


def series_of(data, ticker="PETR4"):
    return {"records": {ticker: {"ticker": ticker, "data": data, "source": "brapi v2", "ingested_at": "2026-11-29T00:00:00Z",
                                 "stale": False}}, "missing": [], "errors": [], "params": {}}


class _Live(unittest.TestCase):
    def setUp(self):
        self._p = [mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "BRAPI_TOKEN", "tok-test")]
        for p in self._p:
            p.start()

    def tearDown(self):
        for p in self._p:
            p.stop()


class StatementTest(_Live):
    def test_rows_codes_and_periods(self):
        d = company.statement_rows("DRE", INC, False, 4)
        self.assertEqual(d["columns"], ["FY 2025||2025-12-31", "FY 2024||2024-12-31"])
        by = {r["code"]: r for r in d["rows"]}
        self.assertEqual(by["3.01"]["values"]["FY 2024||2024-12-31"], 490829e6)  # consolidated wins over individual
        self.assertEqual(by["3.11.02"]["values"]["FY 2025||2025-12-31"], 476e6)
        self.assertEqual(by["3.99.01.01"]["unit"], "eps")
        self.assertIn("3.99", by)  # heading kept above lines that have values
        self.assertNotIn("3.99.02", by)  # heading without any filled line dropped
        self.assertNotIn("3.10", by)  # all-null lines dropped
        self.assertEqual(company.statement_rows("DRE", INC, True, 1)["columns"], ["4T25||2025-12-31"])
        self.assertEqual({r["code"] for r in company.statement_rows("BPP", [], False, 4)["rows"]}, set())

    def test_brapi_first_then_cvm_for_banks_and_pit(self):
        cvm = {"security": {"ticker": "X"}, "columns": ["FY 2025||2025-12-31"], "rows": [{"code": "1"}],
               "meta": {"fetched_at": "2026-11-01"}}
        with mock.patch.object(bs, "stock", return_value=series_of(INC)), \
                mock.patch.object(app, "h_fin", return_value=cvm) as fin:
            d = company.h_statements({"stmt": "DRE"}, "petr4")
            fin.assert_not_called()
        self.assertEqual((d["source_used"], d["source"], d["escala"]), ("brapi", "brapi v2", "UNIDADE"))
        self.assertNotIn("_newest", d)
        with mock.patch.object(bs, "stock", return_value=series_of(BANK_BAL, "ITUB4")), \
                mock.patch.object(app, "h_fin", return_value=cvm):
            d = company.h_statements({"stmt": "BPA"}, "ITUB4")
        self.assertEqual((d["source_used"], d["source"]), ("fallback", "CVM"))
        self.assertIn("inutilizável", d["brapi_error"])
        with mock.patch.object(bs, "stock", side_effect=AssertionError("no brapi for a past year")), \
                mock.patch.object(app, "h_fin", return_value=cvm) as fin:
            d = company.h_statements({"stmt": "DRE", "year": "2022"}, "PETR4")
            self.assertTrue(d["pit"])
            self.assertEqual(fin.call_args[0][0]["year"], "2022")
        with mock.patch.object(config, "BRAPI_TOKEN", ""), mock.patch.object(app, "h_fin", return_value=cvm):
            d = company.h_statements({"stmt": "DRE"}, "PETR4")
        self.assertEqual(d["source_used"], "fallback")
        self.assertIn("token", d["brapi_error"])

    def test_brapi_failure_falls_back(self):
        with mock.patch.object(bs, "stock", side_effect=SourceError("brapi v2", "HTTP 429", 429)), \
                mock.patch.object(app, "h_fin", return_value={"rows": [], "columns": []}):
            d = company.h_statements({"stmt": "DFC_MI"}, "PETR4")
        self.assertEqual(d["source_used"], "fallback")
        self.assertIn("429", d["brapi_error"])


class ShareholdersTest(_Live):
    def test_tree_summary_and_control(self):
        rows = company.shareholder_tree(SHARE)
        self.assertEqual([(r["depth"], r["name"]) for r in rows][:4],
                         [(0, "União Federal"), (0, "BNDESPAR"), (1, "BNDES"), (0, "GQG Partners LLC")])
        self.assertNotIn("BNDESPAR (ciclo)", [r["name"] for r in rows])  # a cross-holding cycle stops, never loops
        self.assertEqual(rows[-1]["kind"], "others")  # treasury with 0 shares left out
        uniao = rows[0]
        self.assertAlmostEqual(uniao["on_pct"], 0.5026)
        self.assertTrue(uniao["controller"])
        self.assertTrue(next(r for r in rows if r["name"].startswith("GQG"))["foreign"])
        s = company.shareholder_summary(rows, SHARE)
        self.assertAlmostEqual(s["controllers_total_pct"], 0.29021)
        self.assertAlmostEqual(s["free_float"]["total_pct"], 0.61212)
        self.assertEqual(s["free_float"]["holders_pf"], 1175160)
        self.assertTrue(s["capital"]["computed"])
        with mock.patch.object(bs, "shareholders", return_value=series_of(SHARE)):
            h = company.br_shareholders("PETR4")
        self.assertEqual((h["year"], h["version"], h["received"], h["share_class"]), (2026, 13, "2026-11-19", "PN"))
        c = company.control_of(h)
        self.assertEqual((c["control_type"], c["controllers"], c["ultimate"]), ("state", ["União Federal"], ["União Federal"]))

    def test_control_types(self):
        base = {"summary": {}, "source": "CVM"}
        mk = lambda **kw: {**base, "rows": [{"depth": 0, "kind": "holder", "name": "X", "total_pct": 0.6, **kw}]}
        self.assertEqual(company.control_of(mk(controller=False))["control_type"], "dispersed")
        self.assertEqual(company.control_of(mk(controller=True, foreign=True))["control_type"], "foreign")
        self.assertEqual(company.control_of(mk(controller=True, person="PF"))["control_type"], "person")
        self.assertEqual(company.control_of(mk(controller=True, person="PJ"))["control_type"], "company")
        st = company.control_of({**mk(controller=True, person="PJ"), "rows": [{"depth": 0, "kind": "holder", "controller": True,
                                                                               "name": "Governo do Estado de Minas Gerais"}]})
        self.assertEqual(st["control_type"], "state")
        self.assertTrue(st["state_heuristic"])  # CVM rows carry no holder kind: name rule

    def test_hds_brapi_first_and_fallback(self):
        cvm = {"ticker": "PETR4", "rows": [{"depth": 0}], "source": "CVM — Formulário de Referência (dados abertos)"}
        with mock.patch.object(company, "br_shareholders", return_value={"rows": [{"depth": 0}], "source": "brapi"}), \
                mock.patch.object(holders, "br_holders", return_value=cvm) as fre:
            d = holders.holders("PETR4")
            fre.assert_not_called()
        self.assertEqual(d["source_used"], "brapi")
        with mock.patch.object(company, "br_shareholders", side_effect=SourceError("brapi v2", "HTTP 403", 403)), \
                mock.patch.object(holders, "br_holders", return_value=cvm):
            d = holders.holders("PETR4")
        self.assertEqual((d["source_used"], d["source"]), ("fallback", cvm["source"]))
        self.assertIn("403", d["brapi_error"])
        with mock.patch.object(company, "br_shareholders", side_effect=AssertionError("a year is CVM only")), \
                mock.patch.object(holders, "br_holders", return_value=cvm) as fre:
            holders.holders("PETR4", 2024)
            fre.assert_called_once_with("PETR4", 2024)

    def test_control_route_portfolio_weights(self):
        hds = {"PETR4": {"ticker": "PETR4", "rows": [{"depth": 0, "kind": "holder", "controller": True, "name": "União Federal",
                                                      "holder_kind": "government"}], "summary": {}, "source": FRE_SRC},
               "BOVA11": None, "XPTO3": {"ticker": "XPTO3", "rows": [], "summary": {}, "source": FRE_SRC}}

        def fake(t):
            if hds[t] is None:
                raise LookupError("sem FRE")
            return hds[t]
        with mock.patch.object(company, "portfolio_book", return_value=BOOK), mock.patch.object(holders, "holders", side_effect=fake):
            d = company.h_control({"scope": "portfolio"})
        self.assertEqual(d["scope"], "portfolio")
        self.assertEqual([r["ticker"] for r in d["rows"]], ["PETR4", "XPTO3"])
        self.assertIn("BOVA11", d["errors"])
        by = {b["type"]: b for b in d["by_type"]}
        self.assertAlmostEqual(by["state"]["weight"], 0.5)
        self.assertAlmostEqual(by["dispersed"]["weight"], 0.2)


FRE_SRC = company.FRE_SOURCE


class RevenueTest(_Live):
    def test_portfolio_exposure(self):
        e = company.portfolio_exposure(REV, BOOK["weights"], 0)
        w = {a["activity"]: a["weight"] for a in e["activities"]}
        self.assertAlmostEqual(w["oil_gas.refining"], 0.5 * 0.5507 / 1.0)
        self.assertAlmostEqual(w["oil_gas.upstream"], 0.5 * 0.3903 + 0.3 * 0.5)  # company split + fund look-through
        self.assertAlmostEqual(w["financial.banks"], 0.3 * 0.3)
        self.assertAlmostEqual(e["covered_weight"], 0.5 + 0.3 * 0.8)
        self.assertAlmostEqual(e["uncovered_weight"], 1 - 0.74)
        self.assertEqual(next(h for h in e["holdings"] if h["ticker"] == "PETR4")["basis"]["year"], 2025)  # latest year
        self.assertFalse(next(h for h in e["holdings"] if h["ticker"] == "XPTO3")["covered"])
        top = {a["activity"]: a["weight"] for a in company.portfolio_exposure(REV, BOOK["weights"], 1)["activities"]}
        self.assertAlmostEqual(top["oil_gas"], 0.5 * (0.5507 + 0.3903 + 0.0568) + 0.15)
        self.assertEqual(company.activity_level("energy.electricity.generation", 2), "energy.electricity")

    def test_exposure_route(self):
        res = {"results": REV, "missing": [], "errors": [], "params": {}, "source": "brapi v2", "ingested_at": "t", "stale": False}
        with mock.patch.object(company, "portfolio_book", return_value=BOOK), \
                mock.patch.object(bs, "revenue_sources", return_value=res), \
                mock.patch.object(bs, "revenue_activities", return_value={"data": {"activities": [{"code": "oil_gas", "label": "Petróleo e gás"}]}}):
            d = company.h_revenue_exposure({"level": "1"})
        self.assertEqual(d["activities"][0]["label"], "Petróleo e gás")
        self.assertEqual(d["portfolio"]["excluded"], ["AAPL.US"])
        with self.assertRaises(ValueError):
            company.h_revenue_exposure({"level": "9"})


class RoutesTest(unittest.TestCase):
    def test_mounted_and_classified(self):
        pats = {p for p, _ in app.ROUTES_GET}
        for p, _ in company.ROUTES_GET:
            self.assertIn(p, pats)
            self.assertIsNotNone(X.route_class(p), p)

    def test_portfolio_queries_are_personal(self):
        for pat in (r"^/api/company/control$", r"^/api/company/fundamentals$", r"^/api/revenue-sources$"):
            self.assertIsNone(X.route_reason(pat, {"tickers": "PETR4", "symbols": "PETR4"}, False), pat)
            for q in ({"scope": "portfolio"}, {"tickers": "PORT"}, {"symbols": "carteira"}):
                self.assertIsNotNone(X.route_reason(pat, q, False), (pat, q))
                self.assertIsNone(X.route_reason(pat, q, True), (pat, q))
        self.assertIsNotNone(X.route_reason(r"^/api/revenue-sources/exposure$", {}, False))
        self.assertIsNone(X.route_reason(r"^/api/company/ownership-network$", {"symbol": "PETR4"}, False))

    def test_bad_input_is_value_error(self):
        with self.assertRaises(ValueError):
            company.h_v2({"symbols": "PETR4", "period": "monthly"}, "balance-sheet")
        with self.assertRaises(ValueError):
            company.h_network({"depth": "9"})
        with self.assertRaises(ValueError):
            company.h_revenue_compare({})
        with self.assertRaises(ValueError):
            company.brapi_statement("PETR4", {"stmt": "XYZ"})


if __name__ == "__main__":
    unittest.main()
