"""brapi v2 funds / ETFs (sources/brapi_funds2.py, funds2.py): normalisation, parameter validation, cache, fixtures,
the LEDGER look-through, FHLD / FFLOW <CNPJ> / MEMB brapi-first with their fallbacks, and the ASK classes.
Network is mocked; payloads are trimmed copies of live responses of a test key (BOVA11, PETR4, a fund by CNPJ;
2026-11-29) or built from brapi's OpenAPI schema."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import ai_exposure, brapifirst, config, cvmfunds, exposure, funds, funds2, members, risk, sectorgroups
from personalbb_worker.net import SourceError
from personalbb_worker.sources import brapi_funds2 as B2

HOLDERS = {
    "asset": {"symbol": "PETR4", "cnpj": None, "name": "PETROBRAS", "type": "security", "symbols": ["PETR4"]},
    "referenceDate": "2026-10-31", "previousReferenceDate": "2026-09-30",
    "summary": {"fundsCount": 317, "totalMarketValue": 8025625759.62, "totalQuantity": 152260022, "buyersCount": 84,
                "sellersCount": 107, "changeValue": 518915913.72},
    "funds": [{"symbol": "BOVA11", "cnpj": "10406511000161", "name": "ISHARES IBOVESPA", "assetType": "etf",
               "weightPercent": 9.7349, "marketValue": 1725247109.46, "quantity": 32730926, "netAssets": 17722231680.72,
               "change": {"status": "increased", "previousMarketValue": 1233134317.12, "previousQuantity": 25104526,
                          "changeValue": 401987544}, "return12mPercent": 12.8763,
               "positions": [{"symbol": "PETR4", "assetClass": "equity", "weightPercent": 9.7349}]},
              {"symbol": None, "cnpj": "08935128000159", "name": "GERACAO L. PAR FIF ACOES", "assetType": "fif",
               "weightPercent": 28.2624, "marketValue": 1634010000, "quantity": 31000000, "netAssets": 5781568892.94,
               "change": {"status": "new", "previousMarketValue": None, "previousQuantity": None, "changeValue": 52710000},
               "return12mPercent": 15.2061, "positions": []},
              {"symbol": None, "cnpj": "11111111000191", "name": "SAIU FIF", "assetType": "fif", "weightPercent": 0,
               "marketValue": 0, "quantity": 0, "netAssets": 1e8,
               "change": {"status": "exited", "previousMarketValue": 5e6, "previousQuantity": 1e5, "changeValue": -5e6},
               "return12mPercent": None, "positions": []}],
    "pagination": {"page": 1, "limit": 100, "totalItems": 3, "totalPages": 1, "hasNextPage": False},
    "requestedAt": "2026-11-30T00:50:21Z", "took": 9}

EXPOSURE = {
    "referenceDate": None, "totalValue": None,
    "inputs": [{"symbol": "BOVA11", "cnpj": "10406511000161", "kind": "localFund", "id": "10406511000161", "name": "ISHARES IBOVESPA",
                "weightPercent": 60.0, "value": None, "referenceDate": "2026-10-31", "resolvedPercent": 99.8491, "reason": None},
               {"symbol": "PETR4", "cnpj": None, "kind": "stock", "id": "PETR4", "name": "PETROBRAS", "weightPercent": 40.0,
                "value": None, "referenceDate": None, "resolvedPercent": 100, "reason": None}],
    "coverage": {"resolvedPercent": 99.9, "oldestReferenceDate": "2026-09-30",
                 "unresolved": [{"id": "62856891000130", "kind": "localFund", "symbol": None, "name": "MASTER DI", "reason": "confidential",
                                 "weightPercent": 0.1, "via": ["BOVA11"], "viaCount": 1}],
                 "otherUnresolved": {"count": 0, "weightPercent": 0}},
    "companies": [{"rank": 1, "id": "b3:PETR", "name": "PETROBRAS", "symbol": "PETR4", "b3Symbols": ["PETR3", "PETR4"],
                   "isin": "BRPETRACNPR6", "country": "BR", "sector": "Energy Minerals", "weightPercent": 50.0, "value": None,
                   "paths": [{"input": "PETR4", "via": [], "weightPercent": 40.0}, {"input": "BOVA11", "via": [], "weightPercent": 10.0}],
                   "pathsCount": 2},
                  {"rank": 2, "id": "b3:VALE", "name": "VALE", "symbol": "VALE3", "b3Symbols": ["VALE3"], "isin": None,
                   "country": "BR", "sector": "Non-Energy Minerals", "weightPercent": 6.0, "value": None,
                   "paths": [{"input": "BOVA11", "via": [], "weightPercent": 6.0}], "pathsCount": 1}],
    "totals": {"companiesCount": 80, "companiesWeightPercent": 99.0, "listedWeightPercent": 99.0,
               "otherCompaniesWeightPercent": 43.0, "notCompaniesWeightPercent": 1.0},
    "pagination": {"page": 1, "limit": 500, "totalItems": 2, "totalPages": 1, "hasNextPage": False},
    "countries": [{"country": "BR", "countryName": "Brasil", "weightPercent": 99.0}], "countryCoveragePercent": 100,
    "sectors": [{"sector": "Energy Minerals", "weightPercent": 52.0}], "sectorCoveragePercent": 98,
    "assetClasses": [{"assetClass": "equity", "weightPercent": 99.0, "value": None}, {"assetClass": "cash", "weightPercent": 1.0, "value": None}]}


def live(**kw):
    return mock.patch.multiple(config, MODE="live", BRAPI_TOKEN="tok", **kw)


class NormTest(unittest.TestCase):
    def test_percent_points_become_fractions_and_keys_snake_case(self):
        n = B2.norm({"weightPercent": 9.7349, "top10WeightPercent": 56.9, "referenceDate": "2026-10-31T03:00:00.000Z",
                     "b3Symbols": ["PETR3"], "nested": [{"resolvedPercent": 100, "marketValue": 1.5}], "returnDay": 0.0074,
                     "confidentialWeightPercent": None})
        self.assertAlmostEqual(n["weight"], 0.097349)
        self.assertAlmostEqual(n["top10_weight"], 0.569)
        self.assertEqual(n["reference_date"], "2026-10-31")
        self.assertEqual(n["b3_symbols"], ["PETR3"])
        self.assertEqual(n["nested"][0], {"resolved": 1.0, "market_value": 1.5})
        self.assertEqual(n["return_day"], 0.0074)          # already a fraction at brapi: unchanged
        self.assertIsNone(n["confidential_weight"])         # missing stays missing, never 0


class ValidateTest(unittest.TestCase):
    def test_parameters(self):
        p = B2.validate("holdings", {"symbols": "bova11, ivvb11", "view": "tree", "path": "sec:S000004424/42280262000105",
                                     "referenceDate": "2026-09", "assetClass": "equity,bdr", "limit": "50", "junk": "x"})
        self.assertEqual(p, {"symbols": "BOVA11,IVVB11", "view": "tree", "path": "sec:S000004424/42280262000105",
                             "referenceDate": "2026-09-30", "assetClass": "equity,bdr", "limit": 50})
        for bad in ({"symbols": "BOVA11", "view": "flat"}, {"symbols": "BOVA11", "limit": "501"}, {"symbols": "BOVA11", "assetClass": "stocks"},
                    {"symbols": "BOVA11", "referenceDate": "2026-02-31"}, {}, {"cnpjs": "123"}):
            with self.assertRaises(ValueError, msg=bad):
                B2.validate("holdings", bad)
        with self.assertRaises(ValueError):
            B2.validate("holdings_history", {"symbol": "BOVA11"})     # the asset is required too
        self.assertEqual(B2.validate("holders", {"cnpj": "08.935.128/0001-59", "scope": "all", "include": "movers,direct"}),
                         {"cnpj": "08935128000159", "scope": "all", "include": "movers,direct"})

    def test_screener_takes_fractions_and_sends_brapi_its_points(self):
        p = B2.validate("screener", {"assetType": "etf", "totalFeePercentMax": "0.005", "dividendYieldMin": "0.1",
                                     "changePercentMin": "-0.02", "sortBy": "totalFeePercent"})
        self.assertAlmostEqual(p["totalFeePercentMax"], 0.5)     # 0.5% a.a. in brapi's points
        self.assertAlmostEqual(p["changePercentMin"], -2.0)
        self.assertAlmostEqual(p["dividendYieldMin"], 0.1)       # fraction metric: unchanged
        with self.assertRaises(ValueError):
            B2.validate("screener", {"sortBy": "pvp"})

    def test_positions(self):
        self.assertEqual(B2.v_positions("positions", "petr4:3000; BOVA11:30%\n08.935.128/0001-59:1500.5"),
                         "PETR4:3000,BOVA11:30%,08935128000159:1500.5")
        for bad in ("PETR4", "PETR4:-1", "PETR4:abc", ",".join(f"A{i:03d}11:1" for i in range(201))):
            with self.assertRaises(ValueError):
                B2.v_positions("positions", bad)


class FetchTest(unittest.TestCase):
    def setUp(self):
        B2._db().execute("DELETE FROM brapi_funds2_cache")
        B2._db().commit()
        B2._private.clear()

    def test_cache_then_stale_copy_on_failure(self):
        with live(), mock.patch.object(B2, "_get", return_value=HOLDERS) as g:
            a = B2.fetch("holders", {"symbol": "PETR4"})
            b = B2.fetch("holders", {"symbol": "petr4"})
            self.assertEqual(g.call_count, 1)
        self.assertEqual(a["data"]["summary"]["funds_count"], 317)
        self.assertAlmostEqual(a["data"]["funds"][0]["weight"], 0.097349)
        self.assertFalse(b["stale"])
        with live(), mock.patch.object(B2, "_get", side_effect=SourceError(B2.SOURCE, "HTTP 503", 503)):
            c = B2.fetch("holders", {"symbol": "PETR4"}, force=True)
            self.assertTrue(c["stale"])
            with self.assertRaises(SourceError):
                B2.fetch("holders", {"symbol": "VALE3"})
        with mock.patch.multiple(config, MODE="live", BRAPI_TOKEN=""):
            with self.assertRaises(B2.TokenMissing):
                B2.fetch("crowding", {})

    def test_exposure_answers_are_never_written_to_disk(self):
        with live(), mock.patch.object(B2, "_get", return_value=EXPOSURE) as g:
            B2.fetch("exposure", {"positions": "BOVA11:60%,PETR4:40%"})
            B2.fetch("exposure", {"positions": "BOVA11:60%,PETR4:40%"})
            self.assertEqual(g.call_count, 1)                       # memory cache
            self.assertNotIn("token", g.call_args[0][1])          # the token is added by brapi_pro._get only
        n = B2._db().execute("SELECT COUNT(*) FROM brapi_funds2_cache WHERE endpoint='exposure'").fetchone()[0]
        self.assertEqual(n, 0)

    def test_fixtures_mode_never_touches_the_network(self):
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(B2, "_get") as g:
            for ep, q in (("holdings", {"symbols": "DEMB11"}), ("holdings", {"symbols": "DEMF11", "view": "tree"}),
                          ("exposure", {"positions": "DEMB11:50%,DEMO3:50%"}), ("holders", {"symbol": "DEMO3"}),
                          ("crowding", {}), ("crowding_history", {}), ("crowding_timeline", {}),
                          ("holdings_history", {"symbol": "DEMB11", "asset": "DEMO3"}), ("index_composition", {"symbols": "IBOV"}),
                          ("screener", {}), ("screener", {"assetType": "unlisted"}), ("list", {"symbols": "DEMI11"}),
                          ("indicators", {"symbols": "DEMI11"}), ("nav_history", {"symbols": "DEMI11"}), ("dividends", {"symbols": "DEMI11"})):
                r = B2.fetch(ep, q)
                self.assertTrue(r["fixture"], ep)
                self.assertTrue(r["data"], ep)
            g.assert_not_called()


class FhldTest(unittest.TestCase):
    def setUp(self):
        B2._db().execute("DELETE FROM brapi_funds2_cache")
        B2._db().commit()

    def test_brapi_holders_in_fhld_shape(self):
        with live(), mock.patch.object(B2, "_get", return_value=HOLDERS):
            d = funds2.fhld_brapi("PETR4", period="2026-10")
        self.assertEqual((d["code"], d["period"], d["prev_period"]), ("PETR4", "2026-10", "2026-09"))
        self.assertEqual(d["summary"]["holders"], 317)                       # brapi's total, not the fetched rows
        self.assertEqual([r["status"] for r in d["holders"]], ["up", "new", "exited"])
        self.assertEqual(d["holders"][0]["cnpj"], "10.406.511/0001-61")
        self.assertAlmostEqual(d["holders"][0]["pct_pl"], 0.097349)
        self.assertEqual(d["holders"][1]["chg_qty"], 31000000)                # new position: all of it is a buy
        self.assertEqual(d["holders"][2]["sell_value"], 5e6)
        self.assertEqual(d["shorts"], [])

    def test_route_falls_back_to_cvm(self):
        cvm = {"query": "PETR4", "holders": [{"cnpj": "x"}], "source": "CVM — CDA"}
        with live(), mock.patch.object(funds2, "fhld_brapi", side_effect=SourceError(B2.SOURCE, "HTTP 429", 429)), \
                mock.patch.object(cvmfunds, "holders", return_value=cvm) as h:
            d = cvmfunds.h_fhld({}, "PETR4")
        self.assertEqual(d["source_used"], "fallback")
        self.assertIn("429", d["brapi_error"])
        h.assert_called_once()
        with live(), mock.patch.object(funds2, "fhld_brapi") as b, mock.patch.object(cvmfunds, "holders", return_value=cvm):
            d = cvmfunds.h_fhld({"months": "13"}, "PETR4")          # HIST: CVM only, brapi not asked
            b.assert_not_called()
        self.assertEqual(d["source_used"], "fallback")
        with live(), mock.patch.object(B2, "_get") as g, mock.patch.object(cvmfunds, "holders", return_value=cvm):
            cvmfunds.h_fhld({}, "BRPETRACNPR6")                       # an ISIN goes to CVM without a brapi call
            g.assert_not_called()


class FlowTest(unittest.TestCase):
    def test_monthly_flows_and_returns_from_nav_history(self):
        hist = []
        for m, quota in ((9, 100.0), (10, 102.0), (11, 103.02)):
            for day in (1, 15, 28):
                hist.append({"symbol": None, "cnpj": "08935128000159", "date": f"2026-{m:02d}-{day:02d}T00:00:00.000Z",
                             "classOrSeries": None, "navPerShare": quota, "equity": 1e9 + m, "dailyApplications": 10.0,
                             "dailyRedemptions": 4.0, "totalInvestors": 20})
        reg = {"funds": [{"symbol": None, "cnpj": "08935128000159", "name": "GERACAO L. PAR FIF", "assetType": "fif",
                          "cvmClassType": "Classes de Cotas de Fundos FIF", "cvmClassification": "Ações",
                          "anbimaClassification": "Ações Livre", "managerName": "GESTORA", "managerCnpj": "09630188000126",
                          "administratorName": "ADM", "administratorCnpj": "27652684000162", "status": "Em Funcionamento Normal"}]}

        def fake(path, params, source):
            return {"history": hist, "pagination": {"hasNextPage": False}} if "nav/history" in path else reg
        with live(), mock.patch.object(B2, "_get", side_effect=fake):
            d = funds2.fund_flow_brapi("08.935.128/0001-59", force=True, today=date(2026, 11, 20))
        self.assertEqual([m["period"] for m in d["months"]], ["2026-09", "2026-10", "2026-11"])
        self.assertTrue(d["months"][-1]["partial"])                            # the month in progress
        self.assertEqual(d["last_month"], "2026-10")
        self.assertAlmostEqual(d["months"][0]["net"], 18.0)
        self.assertAlmostEqual(d["months"][1]["ret"], 0.02)
        self.assertEqual(d["windows"]["1"]["months"], 1)
        self.assertAlmostEqual(d["windows"]["1"]["ret"], 0.02)
        self.assertEqual(d["registry"]["classe"], "ACOES")
        self.assertTrue(d["registry"]["fic"])
        self.assertEqual(d["registry"]["gestor_doc"], "09.630.188/0001-26")


def _book(rows):
    priced = [dict(r) for r in rows]
    value = sum(r["mv"] for r in priced)
    for r in priced:
        r["weight"] = r["mv"] / value
    return {"empty": False, "priced": priced, "closes": {}, "value": value, "unpriced": ["12345678000190"], "errors": {},
            "excluded": [], "fx_note": None}


class LookThroughTest(unittest.TestCase):
    ROWS = [{"ticker": "BOVA11", "currency": "BRL", "qty": 100, "price": 150.0, "price_date": "2026-11-27", "mv": 15000.0},
            {"ticker": "PETR4", "currency": "BRL", "qty": 250, "price": 40.0, "price_date": "2026-11-27", "mv": 10000.0},
            {"ticker": "AAPL.US", "currency": "USD", "qty": 5, "price": 1000.0, "price_date": "2026-11-27", "mv": 5000.0}]
    GROUPS = {"BOVA11": {"id": "fund", "pt": "ETFs e fundos", "en": "ETFs and funds"},
              "PETR4": {"id": "energy", "pt": "Petróleo", "en": "Oil"}, "AAPL.US": {"id": "us", "pt": "EUA", "en": "US"}}

    def patches(self):
        held = [{"ticker": r["ticker"], "currency": r["currency"], "qty": r["qty"]} for r in self.ROWS] + \
            [{"ticker": "12345678000190", "currency": "BRL", "qty": 1000.0}]
        return [mock.patch.object(exposure, "load_book", return_value=_book(self.ROWS)),
                mock.patch.object(risk, "_holdings", return_value=(held, [])),
                mock.patch.object(sectorgroups, "group_of", return_value=self.GROUPS),
                mock.patch.object(funds2, "_cnpj_nav", return_value=(10.0, "2026-11-26", "brapi"))]

    def test_brapi_look_through_scaled_to_the_portfolio(self):
        sent = []

        def fake(path, params, source):
            sent.append(params)
            return EXPOSURE
        ps = self.patches()
        for p in ps:
            p.start()
        try:
            with live(), mock.patch.object(B2, "_get", side_effect=fake):
                B2._private.clear()
                d = funds2.lookthrough({"scope": "portfolio"})
        finally:
            for p in ps:
                p.stop()
        self.assertEqual(d["source_used"], "brapi")
        self.assertEqual(d["value"], 40000.0)                                  # 30 000 EXPO book + 1 000 × 10 (fund by CNPJ)
        pos = sent[0]["positions"]
        self.assertTrue(all(x.endswith("%") for x in pos.split(",")), pos)     # weights only, never money
        self.assertNotIn("AAPL", pos)                                          # US stock: a local line
        self.assertIn("12345678000190:", pos)
        share = 35000.0 / 40000.0                                              # BOVA11 + PETR4 + the CNPJ fund
        petr = next(c for c in d["companies"] if c["symbol"] == "PETR4")
        self.assertAlmostEqual(petr["weight"], 0.5 * share)
        self.assertAlmostEqual(petr["direct_weight"], 0.4 * share)
        self.assertAlmostEqual(petr["indirect_weight"], 0.1 * share)
        self.assertEqual(petr["via_inputs"], ["BOVA11"])
        self.assertIn(petr, d["overlap"])
        aapl = next(c for c in d["companies"] if c["symbol"] == "AAPL.US")
        self.assertAlmostEqual(aapl["weight"], 5000 / 40000)
        self.assertNotIn(next(c for c in d["companies"] if c["symbol"] == "VALE3"), d["overlap"])
        self.assertAlmostEqual(d["concentration"]["top1"], 0.5 * share)
        self.assertAlmostEqual(d["coverage"]["resolved"], 0.999 * share + (1 - share))
        eq = next(b for b in d["by_class"] if b["id"] == "equity")
        self.assertAlmostEqual(eq["weight"], 0.99 * share + 5000 / 40000)     # brapi equities + the US stock
        self.assertAlmostEqual(next(b for b in d["by_country"] if b["id"] == "US")["weight"], 5000 / 40000)

    def test_fallback_without_brapi_keeps_direct_positions(self):
        ps = self.patches()
        for p in ps:
            p.start()
        try:
            with mock.patch.multiple(config, MODE="live", BRAPI_TOKEN=""):
                d = funds2.lookthrough({"scope": "portfolio"})
        finally:
            for p in ps:
                p.stop()
        self.assertEqual(d["source_used"], "fallback")
        self.assertIn("token", d["brapi_error"])
        names = {c["symbol"] for c in d["companies"]}
        self.assertIn("PETR4", names)
        self.assertNotIn("BOVA11", names)                                      # a fund with no CDA rows: unresolved
        self.assertTrue(any(u["symbol"] == "BOVA11" for u in d["coverage"]["unresolved"]))

    def test_empty_ledger(self):
        with mock.patch.object(exposure, "load_book", return_value={"empty": True, "excluded": []}):
            self.assertTrue(funds2.lookthrough({})["empty"])


class MembersTest(unittest.TestCase):
    COMP = {"indexes": [{"symbol": "IBOV", "name": "Ibovespa", "approximated": True,
                         "trackingFund": {"symbol": "BOVA11", "cnpj": "10406511000161", "name": "ISHARES IBOVESPA"},
                         "referenceDate": "2026-10-31", "holdingsCount": 2,
                         "holdings": [{"rank": 1, "symbol": "PETR4", "name": "PETROBRAS", "assetClass": "equity", "country": "BR",
                                       "sector": "Energy Minerals", "weightPercent": 60.0},
                                      {"rank": 2, "symbol": "VALE3", "name": "VALE", "assetClass": "equity", "country": "BR",
                                       "sector": "Non-Energy Minerals", "weightPercent": 40.0}],
                         "summary": {}, "pagination": {"hasNextPage": False}}]}

    def test_brapi_answers_when_b3_fails_with_the_same_shape(self):
        B2._db().execute("DELETE FROM brapi_funds2_cache")
        with live(), mock.patch.object(members, "get_json", side_effect=SourceError("B3", "HTTP 503", 503)), \
                mock.patch.object(B2, "_get", return_value=self.COMP):
            d = members.members("IBXL")
        self.assertEqual(d["source_used"], "fallback")
        self.assertEqual([r["ticker"] for r in d["rows"]], ["PETR4", "VALE3"])
        self.assertAlmostEqual(d["rows"][0]["weight"], 0.6)
        self.assertTrue(d["approximated"])
        for k in ("index", "name", "date", "count", "rows", "sectors", "total_weight", "top10_weight", "hhi", "source", "basis"):
            self.assertIn(k, d)

    def test_source_brapi_asks_brapi_first(self):
        B2._db().execute("DELETE FROM brapi_funds2_cache")
        with live(), mock.patch.object(members, "get_json") as b3, mock.patch.object(B2, "_get", return_value=self.COMP):
            d = members.members("IBOV", source="brapi")
            b3.assert_not_called()
        self.assertEqual(d["source_used"], "brapi")


class FundCnpjTest(unittest.TestCase):
    def test_fund_by_cnpj_and_funds_list_types(self):
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(B2, "_get") as g:
            d = funds.h_fund({}, "00000000000191")
            self.assertTrue(d["fixture"])
            self.assertIsNotNone(d["registry"]["cnpj"])
            lst = funds.h_funds_list({"type": "etf"})
            self.assertTrue(lst["server_side"])
            g.assert_not_called()
        with self.assertRaises(ValueError):
            funds.h_funds_list({"type": "fii"})


class ExposureClassTest(unittest.TestCase):
    def test_explicit_form_public_ledger_form_personal(self):
        pat = r"^/api/fundsv2/holdings$"
        self.assertIsNone(ai_exposure.route_reason(pat, {"symbols": "BOVA11"}, False))
        self.assertIsNotNone(ai_exposure.route_reason(pat, {"scope": "portfolio"}, False))
        self.assertIsNotNone(ai_exposure.route_reason(pat, {"symbols": "PORT"}, False))
        self.assertIsNone(ai_exposure.route_reason(pat, {"scope": "portfolio"}, True))
        self.assertIsNotNone(ai_exposure.route_reason(r"^/api/fundsv2/lookthrough$", {}, False))
        self.assertIsNone(ai_exposure.route_reason(r"^/api/fundsv2/exposure$", {"positions": "PETR4:10%"}, False))
        self.assertIsNotNone(ai_exposure.route_reason(r"^/api/fundsv2/holders$", {"scope": "portfolio"}, False))
        self.assertIsNone(ai_exposure.route_reason(r"^/api/fundsv2/holders$", {"symbol": "PETR4", "scope": "all"}, False))
        self.assertEqual(ai_exposure.table_class("brapi_funds2_cache"), ai_exposure.PUBLIC)

    def test_portfolio_scope_reads_fund_tickers_and_cnpjs(self):
        with mock.patch.object(brapifirst, "portfolio_tickers", return_value=["PETR4", "BOVA11", "12345678000190", "AAPL.US"]), \
                mock.patch.object(config, "MODE", "fixtures"):
            r = funds2.generic("holdings", {"scope": "portfolio"})
        self.assertEqual(r["scope"], "portfolio")
        self.assertEqual(r["params"]["symbols"], "BOVA11")
        self.assertEqual(r["params"]["cnpjs"], "12345678000190")


if __name__ == "__main__":
    unittest.main()
